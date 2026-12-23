#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-5 audit B: 简介清洗线性时间/边界限制回归。"""

import time
import unittest

from webserver.base.html_sanitize import (
    MAX_INPUT_LENGTH,
    MAX_NESTING_DEPTH,
    MAX_TAG_COUNT,
    sanitize_book_comments,
)


class TestLinearTimeSanitizer(unittest.TestCase):
    def test_20k_deep_nesting_completes_quickly_and_stays_safe(self):
        raw = "<div>" * 20000 + "x<script>alert(1)</script>" + "</div>" * 20000
        start = time.monotonic()
        out = sanitize_book_comments(raw)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 1.0)
        self.assertEqual(out, "<div>" * MAX_NESTING_DEPTH + "x" + "</div>" * MAX_NESTING_DEPTH)
        self.assertNotIn("script", out)
        self.assertNotIn("alert", out)

    def test_limits_are_bounded(self):
        self.assertLessEqual(MAX_INPUT_LENGTH, 512 * 1024)
        self.assertGreater(MAX_INPUT_LENGTH, 64 * 1024)
        self.assertEqual(MAX_NESTING_DEPTH, 200)
        self.assertGreater(MAX_TAG_COUNT, 20000)

    def test_excessive_tag_count_is_bounded_and_fast(self):
        raw = "<p>" * 60000 + "tail" + "</p>" * 60000
        start = time.monotonic()
        out = sanitize_book_comments(raw)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 1.0)
        self.assertIsInstance(out, str)
        self.assertLess(len(out), 10000)
        # 输出仍是完整/安全的标签序列，不会泄漏未闭合的 script 等
        self.assertNotIn("<script", out)

    def test_void_drop_tags_do_not_swallow_following_content(self):
        raw = (
            '<img src="x" onerror="alert(1)">'
            '<p>ok</p>'
            '<input value="1"><b>hi</b>'
            '<link rel="stylesheet" href="x"><span>end</span>'
        )
        self.assertEqual(sanitize_book_comments(raw), "<p>ok</p><b>hi</b><span>end</span>")

    def test_dangerous_and_unknown_semantics_preserved(self):
        raw = (
            '<p onclick="x">hi <a href="javascript:alert(1)">bad</a>'
            '<a href="https://e.com/x?a=1&amp;b=2" target="_blank">ok</a></p>'
            '<style>body{}</style><iframe src="x">inner</iframe>'
            '<custom><em>keep</em></custom>'
        )
        out = sanitize_book_comments(raw)
        self.assertEqual(
            out,
            '<p>hi <a>bad</a>'
            '<a href="https://e.com/x?a=1&amp;b=2" rel="noopener noreferrer nofollow">ok</a></p>'
            "<em>keep</em>",
        )

    def test_full_document_wrappers_preserve_inner_content(self):
        raw = (
            '<html><head><title>t</title></head>'
            '<body onload="evil()"><p onclick="x">Hello</p></body></html>'
        )
        out = sanitize_book_comments(raw)
        self.assertEqual(out, "t<p>Hello</p>")

    def test_standalone_frame_does_not_swallow_following_content(self):
        self.assertEqual(
            sanitize_book_comments('<frame src="x"><p>ok</p>'),
            "<p>ok</p>",
        )


if __name__ == "__main__":
    unittest.main()
