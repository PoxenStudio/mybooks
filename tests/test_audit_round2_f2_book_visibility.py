#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-2 security fixes (F2): book.py hidden-book visibility checks."""

import asyncio
import os
import tempfile
import types
import unittest
from unittest import mock

from tornado import web

from webserver.handlers import book as book_module
from webserver.handlers.book import (
    BookCover,
    BookDetail,
    BookDownload,
    BookFilePath,
    BookRead,
    BookSendToMail,
    BookTxtParser,
    TxtRead,
)


class _User:
    def __init__(self, uid=2, can_edit=True, admin=False, can_push=True, can_read=True, can_save=True):
        self.id = uid
        self._can_edit = can_edit
        self.admin = admin
        self._can_push = can_push
        self._can_read = can_read
        self._can_save = can_save

    def can_edit(self):
        return self._can_edit

    def can_push(self):
        return self._can_push

    def can_read(self):
        return self._can_read

    def can_save(self):
        return self._can_save

    def can_upload(self):
        return True

    def is_admin(self):
        return self.admin

    def is_active(self):
        return True

    def is_guest(self):
        return False


class TestBookVisibilityHelpers(unittest.TestCase):
    def test_can_view_false_blocks_before_format_checks_and_share_allows(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = os.path.join(tmp, "a.txt")
            with open(txt, "wb") as f:
                f.write(b"hello")
            h = TxtRead.__new__(TxtRead)
            h.request = types.SimpleNamespace(headers={})
            h.write = mock.Mock()
            h.finish = mock.Mock()
            h.set_header = mock.Mock()
            h.set_cors_headers = lambda: None
            h.get_argument = lambda name, default="": {"start": "0", "end": "-1"}.get(name, default)
            h.get_book = lambda bid, raise_exception=False: {"id": 7, "fmt_txt": txt}
            h.current_user = None
            h.sqlite_session = object()
            h.can_view_book = lambda bid: False
            with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False):
                asyncio.run(h.get("7"))
            rsp = h.write.call_args[0][0]
            self.assertEqual(rsp["err"], "params.book.invalid")
            with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=True):
                asyncio.run(h.get("7"))
            rsp = h.write.call_args[0][0]
            self.assertEqual(rsp, {"err": "ok", "content": "hello"})

    def test_txt_read_parser_visibility_before_format_error(self):
        h = TxtRead.__new__(TxtRead)
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.get_argument = lambda name, default="": {"start": "0", "end": "-1"}.get(name, default)
        h.get_book = lambda bid, raise_exception=False: {"id": 7, "fmt_txt": "/nonexistent/file.txt"}
        h.current_user = None
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False):
            asyncio.run(h.get("7"))
        self.assertEqual(h.write.call_args[0][0]["err"], "params.book.invalid")

        p = BookTxtParser.__new__(BookTxtParser)
        p.request = types.SimpleNamespace(headers={})
        p.write = mock.Mock()
        p.finish = mock.Mock()
        p.set_header = mock.Mock()
        p.set_cors_headers = lambda: None
        p.get_argument = lambda name, default="": {"id": "7", "test": "1"}.get(name, default)
        p.get_book = lambda bid, raise_exception=False: {"id": 7}
        p.current_user = None
        p.sqlite_session = object()
        p.can_view_book = lambda bid: False
        with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False):
            asyncio.run(p.get())
        self.assertEqual(p.write.call_args[0][0]["err"], "params.book.invalid")

    def test_filepath_visibility_before_format_validation(self):
        h = BookFilePath.__new__(BookFilePath)
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.get_argument = lambda name, default="": "badformat"
        h.current_user = None
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.get_book_async = mock.AsyncMock(return_value={"id": 7, "fmt_epub": "/tmp/x.epub"})
        with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False):
            asyncio.run(h.get("7"))
        self.assertEqual(h.write.call_args[0][0]["err"], "params.book.invalid")

        h.get_argument = lambda name, default="": "epub"
        with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=True):
            asyncio.run(h.get("7"))
        self.assertEqual(h.write.call_args[0][0], {"err": "ok", "data": {"path": "/tmp/x.epub"}})

    def test_book_download_visibility_checked_before_cache_and_format(self):
        h = types.SimpleNamespace()
        h.request = types.SimpleNamespace(method="GET")
        h.current_user = None
        h.is_opds = False
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.get_book = mock.Mock(return_value={"id": 7, "title": "T", "fmt_epub": "/tmp/x.epub"})
        h._charge_download = mock.Mock()
        h.set_header = mock.Mock()
        with mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            with self.assertRaises(web.HTTPError) as ctx:
                BookDownload.parse_url_path(h, "7.epub")
        self.assertEqual(ctx.exception.status_code, 404)
        h.get_book.assert_not_called()
        h._charge_download.assert_not_called()

    def test_book_download_share_download_grant_allows_visibility(self):
        BookDownload._download_cache.clear()
        h = types.SimpleNamespace()
        h.request = types.SimpleNamespace(method="GET")
        h.current_user = None
        h.is_opds = False
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.get_book = mock.Mock(return_value={"id": 7, "title": "T", "fmt_epub": "/tmp/nonexistent.epub"})
        h._charge_download = mock.Mock()
        h.set_header = mock.Mock()
        h.DOWNLOAD_CACHE_TTL = 60
        h.DOWNLOAD_CACHE_MAX = 100
        with mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=True):
            path = BookDownload.parse_url_path(h, "7.epub")
        self.assertEqual(path, "/tmp/nonexistent.epub")

    def test_send_to_mail_visibility_checked_before_body_or_format(self):
        h = BookSendToMail.__new__(BookSendToMail)
        h.request = types.SimpleNamespace(headers={}, body=b"")
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.current_user = None
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.get_book = lambda bid, raise_exception=False: {
            "id": 7, "title": "T", "fmt_epub": "/tmp/x.epub"
        }
        with mock.patch.object(book_module.BookAccessService, "guest_push_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            asyncio.run(h.post("7"))
        rsp = h.write.call_args[0][0]
        self.assertEqual(rsp["err"], "book.not_found")

    def test_book_read_hidden_returns_404(self):
        h = BookRead.__new__(BookRead)
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.current_user = None
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.redirect = mock.Mock()
        h.get_book_async = mock.AsyncMock(return_value={"id": 7, "title": "T"})
        with mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False):
            with self.assertRaises(web.HTTPError) as ctx:
                asyncio.run(h.get("7"))
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.reason, book_module._("书籍已不存在"))

    def test_book_detail_hidden_returns_book_invalid(self):
        h = BookDetail.__new__(BookDetail)
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.current_user = None
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.get_argument = lambda name, default=None: default
        h.get_book = lambda bid, fully=False, raise_exception=True: {"id": 7, "title": "T"}
        with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            asyncio.run(h.get("7"))
        rsp = h.write.call_args[0][0]
        self.assertEqual(rsp["err"], "params.book.invalid")
        self.assertNotIn("book", rsp)

    def test_book_cover_hidden_returns_book_invalid_before_permission(self):
        h = types.SimpleNamespace()
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.current_user = _User(uid=1, admin=True, can_edit=True)
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.calibre_db = mock.Mock()
        h.calibre_db.get_metadata.return_value = object()
        h.is_admin = lambda: True
        h.is_book_owner = lambda bid, uid=None: False
        h.user_id = lambda: 1
        asyncio.run(BookCover.post(h, "7"))
        rsp = h.write.call_args[0][0]
        self.assertEqual(rsp["err"], "params.book.invalid")


if __name__ == "__main__":
    unittest.main()
