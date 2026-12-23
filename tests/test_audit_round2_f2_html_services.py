#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""第二轮安全审计 F2 组：简介清洗健壮性、列表截断优化、各写/读路径简介清洗。"""

import datetime
import html
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

from webserver.base import html_sanitize as sanitize_module
from webserver.base.formatter import (
    STRIP_COMMENTS_LENGTH,
    STRIP_COMMENTS_RAW_LIMIT,
    SimpleBookFormatter,
)
from webserver.base.html_sanitize import MAX_INPUT_LENGTH, sanitize_book_comments


class TestHtmlSanitizeHardening(unittest.TestCase):
    def test_deep_nesting_does_not_recurse_or_keep_scripts(self):
        raw = "<div>" * 2500 + "x<script>alert(1)</script>" + "</div>" * 2500
        out = sanitize_book_comments(raw)
        self.assertIsInstance(out, str)
        self.assertIn("x", out)
        self.assertNotIn("script", out)
        self.assertNotIn("alert", out)

    def test_fallback_escapes_plain_text_on_parser_failure(self):
        raw = '<p>ok</p><script>alert(1)</script>'
        with mock.patch.object(sanitize_module, "_BookCommentsSanitizer", side_effect=RecursionError("boom")):
            out = sanitize_book_comments(raw)
        self.assertEqual(out, html.escape(raw, quote=False))
        self.assertNotIn("<script>", out)

    def test_large_input_is_bounded_and_safe(self):
        raw = "<p>" + "a" * (MAX_INPUT_LENGTH + 1000) + "</p><script>alert(1)</script>"
        out = sanitize_book_comments(raw)
        self.assertLessEqual(len(out), MAX_INPUT_LENGTH + 16)
        self.assertNotIn("<script", out)
        self.assertIn("a", out)


class TestFormatterStripOptimization(unittest.TestCase):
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

    def test_strip_truncates_raw_before_sanitize(self):
        raw = "<p>" + "a" * 100000 + "</p><script>alert(1)</script>"
        calls = []

        def fake_sanitize(value):
            calls.append(value)
            return value

        book = self._book(raw)
        with mock.patch("webserver.base.formatter.sanitize_book_comments", side_effect=fake_sanitize):
            out = SimpleBookFormatter(book, "").format(strip_comments=True)
        self.assertEqual(len(calls), 2)
        self.assertLessEqual(len(calls[0]), STRIP_COMMENTS_RAW_LIMIT)
        self.assertLessEqual(len(calls[1]), STRIP_COMMENTS_LENGTH)
        self.assertTrue(out["comments"].endswith("..."))

    def test_real_strip_output_stays_safe(self):
        raw = "<p>" + ("a" * 300) + "</p><script>alert(1)</script><img src=x onerror=y>"
        out = SimpleBookFormatter(self._book(raw), "").format(strip_comments=True)["comments"]
        self.assertTrue(out.endswith("..."))
        for bad in ("<script", "<img", "onerror", "alert("):
            self.assertNotIn(bad, out)
        self.assertEqual(sanitize_book_comments(out), out)


def _fake_calibre_meta_modules(get_metadata):
    modules = {}
    for name in (
        "calibre",
        "calibre.ebooks",
        "calibre.ebooks.metadata",
        "calibre.ebooks.metadata.meta",
        "calibre.ebooks.metadata.book",
        "calibre.ebooks.metadata.book.base",
    ):
        modules[name] = types.ModuleType(name)
    modules["calibre.ebooks.metadata.meta"].get_metadata = get_metadata

    class Metadata:
        def __init__(self, title="", authors=None):
            self.title = title
            self.authors = list(authors or [])
            self.comments = None
            self.tags = []
            self.publisher = ""
            self.cover_data = (None, None)
            self.languages = None

    modules["calibre.ebooks.metadata.book.base"].Metadata = Metadata
    return modules


class _FakeMI:
    def __init__(self, title="T", authors=None, comments=None):
        self.title = title
        self.authors = list(authors or ["A"])
        self.author_sort = "A"
        self.comments = comments
        self.tags = []
        self.publisher = ""
        self.cover_data = (None, None)
        self.languages = None


class TestServiceSanitization(unittest.TestCase):
    def test_search_books_sanitizes_results(self):
        from webserver.services import book_search as bs_module
        from webserver.services.book_search import BookSearch

        class Plugin:
            name = "fake"

            def search(self, title=None, isbn=None, publisher=None):
                return [_FakeMI(
                    title="T", comments="<p>ok</p><script>x</script>",
                )]

        book = _FakeMI(title="T", comments="<p>ok</p><script>x</script>")
        plugin = Plugin()
        plugin.search = lambda *a, **k: [book]
        with mock.patch.dict(bs_module.CONF, {"META_SELECTED_SOURCES": ["fake"]}), \
                mock.patch.object(BookSearch, "_enabled_plugins", return_value=[plugin]):
            results = BookSearch.search_books(title="T")
        self.assertEqual(results[0].comments, "<p>ok</p>")

    def test_ai_fill_sanitizes_comments_before_set_metadata(self):
        from webserver.services.ai_fillinfo import AIFillInfoService

        class DB:
            def __init__(self):
                self.mi = types.SimpleNamespace(
                    tags=[], comments="", authors=[], pubdate=None, languages=None
                )
                self.saved = []

            def get_metadata(self, book_id, index_is_id=True):
                return self.mi

            def set_metadata(self, book_id, mi, ignore_errors=True, force_changes=False):
                self.saved.append((book_id, mi))

        svc = AIFillInfoService.__new__(AIFillInfoService)
        svc.db = DB()
        info = types.SimpleNamespace(
            tags=["tag"], summary="摘要", author_intro="",
            category="", authors=[], pubdate="",
            comments='<p>摘要</p><script>alert(1)</script>',
        )
        self.assertTrue(svc._apply_ai_info(5, info))
        self.assertEqual(svc.db.saved[0][1].comments, "<p>摘要</p>")

    def test_toolbox_import_file_sanitizes_comments(self):
        from webserver.toolbox.base_tool import BaseTool

        class Tool(BaseTool):
            service_item_name = "dummy"

        class DB:
            def __init__(self):
                self.calls = []

            def import_book(self, mi, fpaths):
                self.calls.append((mi, list(fpaths)))
                return 5

        fd, path = tempfile.mkstemp(suffix=".epub")
        os.close(fd)
        self.addCleanup(os.remove, path)
        mi = _FakeMI(title="T", authors=["A"], comments='<p>ok</p><script>alert(1)</script>')
        tool = Tool()
        tool.db = DB()
        mods = _fake_calibre_meta_modules(mock.Mock(return_value=mi))
        with mock.patch.dict(sys.modules, mods), \
                mock.patch("webserver.utils.get_title_sort", return_value="T"):
            book_id = tool.import_file(2, path, title="T", authors=["A"], delete_after_import=False)
        self.assertEqual(book_id, 5)
        self.assertEqual(tool.db.calls[0][0].comments, "<p>ok</p>")

    def test_bookbarn_process_one_book_sanitizes_comments(self):
        from webserver.services.book_barn import BookBarnService

        class DB:
            def __init__(self):
                self.import_calls = []

            def books_with_same_title(self, mi):
                return []

            def import_book(self, mi, fpaths):
                self.import_calls.append((mi, list(fpaths)))
                return 9

        fd, path = tempfile.mkstemp(suffix=".epub")
        os.close(fd)
        self.addCleanup(os.remove, path)
        mi = _FakeMI(title="T", authors=["A"], comments='<p>ok</p><script>x</script>')
        svc = BookBarnService.__new__(BookBarnService)
        svc.client = types.SimpleNamespace(download_file=mock.Mock(return_value=path))
        svc.token = "t"
        svc.db = DB()
        svc._record_item = mock.Mock()
        svc._notify = mock.Mock()
        book = {
            "id": "42", "downloadLink": "https://example.com/file.epub",
            "bookSize": 10, "autoScrape": 0,
        }
        mods = _fake_calibre_meta_modules(mock.Mock(return_value=mi))
        with mock.patch.dict(sys.modules, mods):
            ok = svc._process_one_book(book, [1])
        self.assertTrue(ok)
        self.assertEqual(svc.db.import_calls[0][0].comments, "<p>ok</p>")


if __name__ == "__main__":
    unittest.main()
