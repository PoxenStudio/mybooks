#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""审计 C 组：书籍简介（comments）存储型 XSS 白名单清洗回归测试。"""

import datetime
import os
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from unittest import mock

from webserver.base import book_files as book_files_module
from webserver.base.formatter import MCPBookFormatter, SimpleBookFormatter
from webserver.base.html_sanitize import sanitize_book_comments
from webserver.handlers import book as book_module
from webserver.handlers.book import BookEdit


@contextmanager
def patch_calibre_modules(extra_modules=None):
    """注入极简 calibre 模块，避免单测依赖本机 calibre 安装。"""
    modules = {}
    names = ("calibre", "calibre.utils", "calibre.utils.date", "calibre.ebooks",
             "calibre.ebooks.metadata", "calibre.ebooks.metadata.meta")
    for name in names:
        modules[name] = types.ModuleType(name)
    modules["calibre.utils.date"].now = lambda: datetime.datetime(2024, 1, 1)
    modules["calibre.ebooks.metadata.meta"].get_metadata = mock.Mock()
    if extra_modules:
        modules.update(extra_modules)
    with mock.patch.dict(sys.modules, modules):
        yield modules


class TestSanitizeBookComments(unittest.TestCase):
    def test_removes_dangerous_tags_and_content(self):
        samples = [
            "<script>alert(1)</script><p>ok</p>",
            "<style>body{display:none}</style><p>ok</p>",
            '<iframe src="https://evil">inner</iframe><p>ok</p>',
            '<svg onload="alert(1)"><circle/></svg><p>ok</p>',
            '<math><mi>x</mi></math><p>ok</p>',
            '<img src="x" onerror="alert(1)"><p>ok</p>',
            '<form action="/x"><input name="a"><button>go</button></form><p>ok</p>',
            '<template><script>alert(1)</script></template><p>ok</p>',
        ]
        for raw in samples:
            with self.subTest(raw=raw):
                out = sanitize_book_comments(raw)
                self.assertEqual(out, "<p>ok</p>")

    def test_strips_all_attributes_and_events(self):
        out = sanitize_book_comments('<p onclick="x" style="color:red" class="c">hi <b onmouseover="y">there</b></p>')
        self.assertEqual(out, "<p>hi <b>there</b></p>")
        for attr in ("onclick", "onmouseover", "style", "class"):
            self.assertNotIn(attr, out)

    def test_keeps_basic_formatting_tags(self):
        raw = (
            "<h2>标题</h2><p><strong>粗</strong><em>斜</em><b>b</b><i>i</i><u>u</u><s>s</s></p>"
            "<blockquote>引用</blockquote><ul><li>一</li></ul><ol><li>二</li></ol>"
            "<table><thead><tr><th>H</th></tr></thead><tbody><tr><td>D</td></tr></tbody></table>"
            "<p>a<br>b</p>"
        )
        self.assertEqual(sanitize_book_comments(raw), raw.replace("<br>", "<br/>"))

    def test_links_only_http_https_with_rel(self):
        raw = (
            '<a href="https://example.com/a?x=1&amp;y=2" onclick="evil()" target="_blank">good</a>'
            '<a href="http://example.com/b">ok</a>'
            '<a href="javascript:alert(1)">bad</a>'
            '<a href="data:text/html,x">data</a>'
            '<a href="mailto:a@b.c">mail</a>'
            '<a href="//evil.com/x">proto</a>'
            '<a href="java\nscript:alert(1)">ctrl</a>'
        )
        out = sanitize_book_comments(raw)
        self.assertIn('<a href="https://example.com/a?x=1&amp;y=2" rel="noopener noreferrer nofollow">good</a>', out)
        self.assertIn('<a href="http://example.com/b" rel="noopener noreferrer nofollow">ok</a>', out)
        for bad in ("javascript:", "data:", "mailto:", "//evil.com", "onclick", "target="):
            self.assertNotIn(bad, out)
        self.assertEqual(out.count("<a>"), 5)

    def test_plain_text_and_entities_not_double_escaped(self):
        self.assertEqual(sanitize_book_comments("<p>a &amp; b &lt; c</p>"), "<p>a &amp; b &lt; c</p>")
        self.assertEqual(sanitize_book_comments("plain &amp; text"), "plain &amp; text")
        self.assertEqual(sanitize_book_comments("a & b"), "a &amp; b")
        self.assertEqual(sanitize_book_comments("1 < 2"), "1 &lt; 2")

    def test_empty_and_none(self):
        self.assertEqual(sanitize_book_comments(None), "")
        self.assertEqual(sanitize_book_comments(""), "")
        self.assertEqual(sanitize_book_comments("   "), "")

    def test_comments_removed_and_unknown_tags_unwrapped(self):
        self.assertEqual(sanitize_book_comments("<!-- secret --><p>x</p>"), "<p>x</p>")
        self.assertEqual(sanitize_book_comments("<custom><b>y</b></custom>"), "<b>y</b>")


class TestSanitizeOnRead(unittest.TestCase):
    def _book(self, comments):
        return {
            "id": 1,
            "title": "T",
            "rating": 0,
            "authors": ["A"],
            "tags": [],
            "timestamp": datetime.datetime(2020, 1, 1),
            "pubdate": datetime.datetime(2020, 1, 1),
            "comments": comments,
        }

    def test_simple_formatter_sanitizes_stored_comments(self):
        raw = '<p>简介</p><script>alert(1)</script><img src=x onerror="alert(2)">'
        out = SimpleBookFormatter(self._book(raw), "").format()
        self.assertEqual(out["comments"], "<p>简介</p>")

    def test_mcp_formatter_sanitizes_stored_comments(self):
        raw = '<p onclick="x">简介</p><iframe src="x"></iframe>'
        out = MCPBookFormatter(self._book(raw), "").format()
        self.assertEqual(out["comments"], "<p>简介</p>")

    def test_strip_comments_truncation_stays_safe(self):
        raw = '<p>' + ("a" * 200) + '</p><script>alert(1)</script><img src=x onerror=y>'
        out = SimpleBookFormatter(self._book(raw), "").format(strip_comments=True)
        self.assertTrue(out["comments"].endswith("..."))
        for bad in ("<script", "<img", "onerror", "alert("):
            self.assertNotIn(bad, out["comments"])
        self.assertEqual(sanitize_book_comments(out["comments"]), out["comments"])

    def test_comments_disabled_not_included(self):
        out = SimpleBookFormatter(self._book("<script>x</script>"), "").format(include_comments=False)
        self.assertEqual(out["comments"], "")


class TestSanitizeOnWrite(unittest.TestCase):
    def test_book_edit_sanitizes_comments(self):
        class FakeMI:
            def __init__(self):
                self.title = "T"
                self.authors = []
                self.data = {}

            def set(self, key, value):
                self.data[key] = value
                setattr(self, key, value)

        mi = FakeMI()
        handler = types.SimpleNamespace()
        handler.KEYS = BookEdit.KEYS
        handler._is_html_content = lambda content: BookEdit._is_html_content(handler, content)
        handler.calibre_db = mock.Mock()
        handler.calibre_db.get_metadata.return_value = mi
        payload = '<p>简介</p><script>alert(1)</script><img src=x onerror=y><a href="javascript:x">bad</a>'
        with patch_calibre_modules(), \
                mock.patch.object(book_module.feature_modules, "module_enabled", return_value=True), \
                mock.patch.object(book_module.utils, "get_title_sort", return_value="T"):
            result = BookEdit.edit_book(handler, 5, {"comments": payload})
        self.assertTrue(result)
        saved = mi.data["comments"]
        self.assertEqual(saved, '<p>简介</p><a>bad</a>')
        handler.calibre_db.set_metadata.assert_called_once_with(5, mi, force_changes=True)

    def test_book_edit_plain_newlines_become_br(self):
        class FakeMI:
            def __init__(self):
                self.title = "T"
                self.authors = []
                self.data = {}

            def set(self, key, value):
                self.data[key] = value
                setattr(self, key, value)

        mi = FakeMI()
        handler = types.SimpleNamespace()
        handler.KEYS = BookEdit.KEYS
        handler._is_html_content = lambda content: BookEdit._is_html_content(handler, content)
        handler.calibre_db = mock.Mock()
        handler.calibre_db.get_metadata.return_value = mi
        with patch_calibre_modules(), \
                mock.patch.object(book_module.feature_modules, "module_enabled", return_value=True), \
                mock.patch.object(book_module.utils, "get_title_sort", return_value="T"):
            BookEdit.edit_book(handler, 5, {"comments": "line1\nline2"})
        self.assertEqual(mi.data["comments"], "line1<br/>line2")

    def test_read_book_metadata_sanitizes_uploaded_comments(self):
        class FakeMI:
            def __init__(self):
                self.title = "T"
                self.authors = ["A"]
                self.comments = '<p>x</p><script>alert(1)</script>'
                self.cover_data = (None, None)

        fd, path = tempfile.mkstemp(suffix=".epub")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with patch_calibre_modules() as mods:
            get_meta = mods["calibre.ebooks.metadata.meta"].get_metadata
            get_meta.return_value = FakeMI()
            with mock.patch.object(book_files_module.ImageHelper, "sanitize_cover_data", return_value=None):
                mi = book_files_module.read_book_metadata(path, "epub", "a.epub")
        self.assertEqual(mi.comments, "<p>x</p>")
        get_meta.assert_called_once()


if __name__ == "__main__":
    unittest.main()
