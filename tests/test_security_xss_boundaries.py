#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""XSS 边界清洗回归：OPDS 条目、外部元数据源、MCP 查询结果、BookRefer 展示与转换。"""

import asyncio
import datetime
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

if not hasattr(sys, "extensions_location") and os.path.isdir("/usr/lib/calibre"):
    sys.path.insert(0, "/usr/lib/calibre")
    sys.resources_location = "/usr/share/calibre"
    sys.extensions_location = "/usr/lib/calibre/calibre/plugins"
    sys.executables_location = "/usr/bin"
    sys.system_plugins_location = None

from lxml import etree

from webserver.handlers.opds import ACQUISITION_ENTRY
from webserver.handlers import static_files as sf
from webserver.mcp import mcp_service as mcp_module
from webserver.mcp.mcp_service import MCPService
from webserver.handlers.book import BookRefer
from webserver.services import book_search as book_search_module
from webserver.services.autofill import AutoFillService
from webserver.services.book_search import BookSearch
from webserver.toolbox.core_api import CalibreAPI


class FakeMeta:
    def __init__(self, title="T", authors=None, comments=None, isbn=None):
        self.title = title
        self.authors = list(authors or ["A"])
        self.comments = comments
        self.isbn = isbn
        self.cover_data = ("jpeg", b"cover")

    def get_identifiers(self):
        return {"isbn": self.isbn} if self.isbn else {}


class TestOpdsCommentsSanitized(unittest.TestCase):
    def test_acquisition_entry_sanitizes_comments(self):
        comments = (
            '<script>alert(1)</script>'
            '<p onclick="evil()">Safe <b>text</b>'
            '<a href="javascript:alert(1)">bad</a>'
            '<a href="https://example.com/ok">ok</a></p>'
            '<img src="x" onerror="alert(2)">'
        )
        item = [
            1, "Title", "Author", 0, "", "", 1.0, comments, "uuid-1", "EPUB",
        ]
        field_map = {
            "id": 0, "title": 1, "authors": 2, "rating": 3, "tags": 4,
            "series": 5, "series_index": 6, "comments": 7, "uuid": 8, "formats": 9,
        }
        db = types.SimpleNamespace(FIELD_MAP=field_map)
        updated = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        entry = ACQUISITION_ENTRY(item, db, updated, {}, [], "http://books.local")
        xml = etree.tostring(entry).decode("utf-8")
        self.assertNotIn("script", xml)
        self.assertNotIn("onclick", xml)
        self.assertNotIn("onerror", xml)
        self.assertNotIn("javascript:", xml)
        self.assertNotIn("<img", xml)
        self.assertIn("Safe", xml)
        self.assertIn("text", xml)
        self.assertIn("https://example.com/ok", xml)


class TestExternalMetadataCommentsSanitized(unittest.TestCase):
    def test_get_metadata_by_provider_sanitizes_comments(self):
        meta = FakeMeta(title="T", comments="<p>ok</p><script>alert(1)</script>", isbn="9787536692930")
        plugin = mock.Mock()
        plugin.get_metadata_by_provider.return_value = meta
        with mock.patch.object(BookSearch, "_find_plugin_by_provider_key", return_value=plugin), \
                mock.patch.object(book_search_module.ImageHelper, "sanitize_cover_data", return_value=("jpeg", b"cover")):
            result = BookSearch.get_metadata_by_provider("key", "value", FakeMeta())
        self.assertIs(result, meta)
        self.assertEqual(meta.comments, "<p>ok</p>")
        plugin.get_metadata_by_provider.assert_called_once()

    def test_find_physical_book_by_isbn_sanitizes_comments(self):
        meta = FakeMeta(
            title="实体书", authors=["A"], isbn="9787536692930",
            comments="<p>ok</p><script>alert(1)</script><img src=x onerror=y>",
        )
        with mock.patch.dict(book_search_module.CONF, {"META_SELECTED_SOURCES": []}), \
                mock.patch.object(book_search_module, "XhsdMetaPlugin") as xhsd_cls:
            xhsd_cls.return_value.search_by_isbn.return_value = meta
            result = BookSearch.find_physical_book_by_isbn("9787536692930")
        self.assertIs(result, meta)
        self.assertEqual(meta.comments, "<p>ok</p>")
        xhsd_cls.return_value.search_by_isbn.assert_called_once_with("9787536692930")

    def test_search_books_sanitizes_results(self):
        book = FakeMeta(title="T", comments="<p>ok</p><script>x</script>")

        class Plugin:
            name = "fake"

            def search(self, *args, **kwargs):
                return [book]

        plugin = Plugin()
        with mock.patch.dict(book_search_module.CONF, {"META_SELECTED_SOURCES": ["fake"]}), \
                mock.patch.object(BookSearch, "_enabled_plugins", return_value=[plugin]):
            results = BookSearch.search_books(title="T")
        self.assertEqual(results[0].comments, "<p>ok</p>")


class _FakeBook(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rating = kwargs.get("rating", 0)


class TestBookReferSanitized(unittest.TestCase):
    def test_format_refer_books_sanitizes_comments(self):
        handler = BookRefer.__new__(BookRefer)
        handler.meta_keys = ["id", "title", "comments", "pubdate", "rating"]
        book = _FakeBook(
            id=1,
            title="T",
            comments='<p>ok</p><script>alert(1)</script>',
            pubdate=None,
            rating=4,
        )
        books = handler._format_refer_books([book])
        self.assertEqual(books[0]["comments"], "<p>ok</p>")

    def test_convert_to_metadata_sanitizes_comments(self):
        class Metadata:
            def __init__(self, title=""):
                self.title = title
                self.comments = None

        modules = {
            "calibre": types.ModuleType("calibre"),
            "calibre.ebooks": types.ModuleType("calibre.ebooks"),
            "calibre.ebooks.metadata": types.ModuleType("calibre.ebooks.metadata"),
            "calibre.ebooks.metadata.book": types.ModuleType("calibre.ebooks.metadata.book"),
            "calibre.ebooks.metadata.book.base": types.ModuleType("calibre.ebooks.metadata.book.base"),
        }
        modules["calibre.ebooks.metadata.book.base"].Metadata = Metadata
        handler = BookRefer.__new__(BookRefer)
        with mock.patch.dict(sys.modules, modules):
            mi = handler._convert_to_metadata({
                "title": "T", "authors": ["A"],
                "comments": '<p>ok</p><script>alert(1)</script>',
            })
        self.assertEqual(mi.comments, "<p>ok</p>")


class TestMCPQuerySanitizesComments(unittest.TestCase):
    def test_query_book_metadata_sanitizes_comments(self):
        svc = MCPService.__new__(MCPService)
        svc._require_auth = lambda args: {"user_id": 1, "username": "u"}
        svc.base_handler = types.SimpleNamespace()
        raw_books = [{
            "title": "T",
            "authors": ["A"],
            "author_sort": "A",
            "publisher": "",
            "isbn": "",
            "isbn13": "",
            "comments": "<p>ok</p><script>alert(1)</script>",
            "tags": [],
            "rating": 0,
            "pubdate": "",
            "cover_url": "",
            "source": "",
            "provider_key": "",
            "provider_value": "",
        }]
        with mock.patch.object(mcp_module.BookSearch, "search_books", return_value=raw_books):
            rsp = asyncio.run(svc.query_book_metadata({"token": "tk", "title": "T"}))
        payload = json.loads(rsp[0].text)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["books"][0]["comments"], "<p>ok</p>")


class TestMCPUpdateSanitizesComments(unittest.TestCase):
    def test_update_book_info_sanitizes_comments(self):
        class FakeUser:
            id = 2

            @staticmethod
            def can_edit():
                return True

        class FakeMI:
            def __init__(self):
                self.comments = None

            def set(self, key, value):
                setattr(self, key, value)

        class FakeDB:
            def __init__(self):
                self.mi = FakeMI()
                self.saved = []

            def get_metadata(self, bid, index_is_id=True):
                return self.mi

            def set_metadata(self, bid, mi, force_changes=False):
                self.saved.append((bid, mi, force_changes))

        db = FakeDB()
        handler = types.SimpleNamespace(
            calibre_db=db,
            is_book_owner=lambda bid, uid: True,
        )
        svc = MCPService.__new__(MCPService)
        svc._require_auth = lambda args: {"user_id": 2, "username": "u"}
        svc._get_mcp_user = lambda info: FakeUser()
        svc._fetch_book_for_mcp_user = lambda bid, user, raise_exception=False: {"id": 1}
        svc.base_handler = handler
        rsp = asyncio.run(svc.update_book_info({
            "token": "tk", "book_id": 1,
            "comments": '<p>ok</p><script>alert(1)</script>',
        }))
        payload = json.loads(rsp[0].text)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(db.mi.comments, "<p>ok</p>")
        self.assertEqual(db.saved[0][1].comments, "<p>ok</p>")


class TestProgressHandlerPlainText(unittest.TestCase):
    def test_progress_log_served_as_inert_plain_text(self):
        fd, path = tempfile.mkstemp(suffix=".log")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("<script>alert(1)</script>\nnext")
        self.addCleanup(os.remove, path)

        handler = sf.ProgressHandler.__new__(sf.ProgressHandler)
        handler.current_user = types.SimpleNamespace(
            id=2, can_read=lambda: True, is_active=lambda: True,
        )
        handler.admin_user = None
        handler.sqlite_session = None
        handler.headers = {}
        handler.written = []
        handler.set_header = lambda k, v: handler.headers.__setitem__(k, v)
        handler.write = lambda chunk: handler.written.append(chunk)
        handler.get_book = lambda *a, **k: {"id": 1}
        handler.is_book_visible = lambda b: True
        with mock.patch.object(sf.BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(sf.ConverterService, "get_path_progress", return_value=path):
            handler.get("1")
        self.assertEqual(handler.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(handler.headers["Cache-Control"], "no-store")
        self.assertEqual(handler.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(handler.written[0], "<script>alert(1)</script>\nnext")


class TestAutofillAndCoreApiSanitized(unittest.TestCase):
    def test_autofill_refer_comments_sanitized(self):
        obj = types.SimpleNamespace(comments='<p>ok</p><script>x</script>')
        AutoFillService._sanitize_refer_comments(obj)
        self.assertEqual(obj.comments, "<p>ok</p>")
        data = {"comments": '<p>ok</p><img src=x onerror=y>'}
        AutoFillService._sanitize_refer_comments(data)
        self.assertEqual(data["comments"], "<p>ok</p>")

    def test_core_api_writes_sanitize_comments(self):
        class FakeDB:
            def __init__(self):
                self.set_calls = []
                self.import_calls = []

            def set_metadata(self, book_id, mi, force_changes=False):
                self.set_calls.append((book_id, mi))

            def import_book(self, mi, formats):
                self.import_calls.append(mi)
                return 7

        db = FakeDB()
        api = CalibreAPI(types.SimpleNamespace(db=db))
        mi = types.SimpleNamespace(comments='<p>ok</p><script>x</script>')
        api.set_metadata(1, mi)
        self.assertEqual(mi.comments, "<p>ok</p>")
        self.assertEqual(db.set_calls[0][1].comments, "<p>ok</p>")

        mi2 = types.SimpleNamespace(comments='<p>ok</p><img src=x onerror=y>')
        self.assertEqual(api.import_book(mi2, ["/tmp/a.epub"]), 7)
        self.assertEqual(mi2.comments, "<p>ok</p>")


if __name__ == "__main__":
    unittest.main()
