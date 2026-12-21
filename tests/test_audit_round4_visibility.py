#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-4 audit regressions: permission-specific share grants, shared sole book
reader/detail access, audio/BookRefer visibility, CORS Vary."""

import asyncio
import copy
import datetime
import os
import tempfile
import threading
import types
import unittest
import zipfile
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado import web

from webserver import models
from webserver.handlers import audio as audio_module
from webserver.handlers import book as book_module
from webserver.handlers import static_files as static_module
from webserver.handlers.audio import AudioBooks, AudioDetail, AudioFile
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import (
    BookDetail,
    BookDownload,
    BookRead,
    BookRefer,
    BookSendToDevice,
    BookSendToMail,
    TxtRead,
    _can_access_book,
    _can_view_book,
)
from webserver.handlers.static_files import EpubReader, ProgressHandler
from webserver.models import Item, Reader
from webserver.services.book_access_service import BookAccessService


def _book(bid, title, **extra):
    data = {
        "id": bid,
        "title": title,
        "rating": 0,
        "authors": ["Author"],
        "author_sort": "Author",
        "tags": [],
        "publisher": "",
        "comments": "",
        "languages": "Chinese",
        "isbn": "",
        "timestamp": datetime.datetime(2026, 1, 1, 12, 0, 0),
        "last_modified": datetime.datetime(2026, 1, 1, 12, 0, 0),
        "available_formats": [],
    }
    data.update(extra)
    return data


class FakeCalibreDB:
    field_metadata = {}

    def __init__(self, books):
        self.books = {int(k): copy.deepcopy(v) for k, v in books.items()}

    def get_data_as_dict(self, *args, **kwargs):
        ids = kwargs.get("ids")
        if ids is None:
            return [copy.deepcopy(b) for b in self.books.values()]
        result = []
        for raw in ids:
            book = self.books.get(int(raw))
            if book is not None:
                result.append(copy.deepcopy(book))
        return result

    def get_metadata(self, bid, index_is_id=True, **kwargs):
        data = self.books.get(int(bid))
        if not data:
            return None
        return types.SimpleNamespace(
            title=data.get("title"),
            authors=list(data.get("authors") or []),
            isbn=data.get("isbn", ""),
            publisher=data.get("publisher", ""),
        )


class _HandlerFixture(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)()
        self.addCleanup(self.session.close)

        self.admin = Reader(
            id=1, username="admin", password="x", salt="s", active=True, permission="", admin=True
        )
        self.alice = Reader(
            id=2, username="alice", password="x", salt="s", active=True, permission="", admin=False
        )
        self.bob = Reader(
            id=3, username="bob", password="x", salt="s", active=True, permission="", admin=False
        )
        self.session.add_all([self.admin, self.alice, self.bob])
        for book_id, collector_id, sole in (
            (1, self.alice.id, False),
            (2, self.bob.id, True),
            (3, self.alice.id, True),
            (4, None, True),
        ):
            item = Item()
            item.book_id = book_id
            item.collector_id = collector_id
            item.sole = sole
            self.session.add(item)
        self.session.commit()

        self.books = {
            1: _book(1, "Public Book"),
            2: _book(2, "Bob Secret", fmt_txt="/tmp/bob-secret.txt"),
            3: _book(3, "Alice Secret"),
            4: _book(4, "Stale Secret"),
        }
        self.module_patcher = mock.patch.object(
            book_module.feature_modules, "module_enabled", return_value=False
        )
        self.module_patcher.start()
        self.addCleanup(self.module_patcher.stop)

    def make_handler(self, cls, viewer=None, uid=None, admin=False, books=None):
        book_map = books if books is not None else self.books
        handler = cls.__new__(cls)
        handler.sqlite_session = self.session
        handler.current_user = viewer
        handler.admin_user = viewer if admin else None
        if uid is None:
            uid = viewer.id if viewer is not None else None
        handler.user_id = lambda: uid
        handler.db_lock = threading.RLock()
        handler.request = types.SimpleNamespace(
            path="/api/book/2", headers={}, method="GET", body=b"", files={}
        )
        handler.calibre_db = FakeCalibreDB(book_map)
        handler.calibre_db_cache = types.SimpleNamespace(
            all_book_ids=lambda: list(book_map.keys()),
            has_id=lambda bid: int(bid) in book_map,
        )
        handler.cdn_url = ""
        handler.api_url = ""
        handler.headers = {}
        handler.set_header = lambda k, v: handler.headers.__setitem__(k, v)
        handler.write = mock.Mock()
        handler.finish = mock.Mock()
        handler.set_cors_headers = lambda: None
        handler.get_argument = lambda name, default=None: {"track": "0"}.get(name, default)
        handler.redirect = mock.Mock()
        handler.run_calibre_read_async = self._run_calibre
        return handler

    @staticmethod
    async def _run_calibre(func, *args, **kwargs):
        return func(*args, **kwargs)


class TestSharePermissionMatrix(_HandlerFixture):
    def test_can_view_book_is_permission_aware_for_hidden_sole(self):
        handler = self.make_handler(BaseHandler, viewer=self.alice, uid=self.alice.id)
        with mock.patch.object(
            BookAccessService, "share_read_granted", side_effect=lambda h, bid: int(bid) == 2
        ), mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertTrue(handler.can_view_book(2, "read"))
            self.assertFalse(handler.can_view_book(2, "download"))
            self.assertTrue(handler.can_view_book(2, "any"))
            self.assertTrue(handler.can_view_book(2))
            self.assertTrue(_can_access_book(handler, 2, "read"))
            self.assertFalse(_can_access_book(handler, 2, "download"))
            self.assertTrue(_can_access_book(handler, 2, "any"))
            self.assertTrue(_can_view_book(handler, 2, "read"))
            self.assertFalse(_can_view_book(handler, 2, "download"))

        with mock.patch.object(
            BookAccessService, "share_read_granted", return_value=False
        ), mock.patch.object(
            BookAccessService, "share_download_granted", side_effect=lambda h, bid: int(bid) == 2
        ):
            self.assertTrue(handler.can_view_book(2, "download"))
            self.assertFalse(handler.can_view_book(2, "read"))
            self.assertTrue(handler.can_view_book(2, "any"))
            self.assertTrue(_can_access_book(handler, 2, "download"))
            self.assertFalse(_can_access_book(handler, 2, "read"))

        with mock.patch.object(
            BookAccessService, "share_read_granted", return_value=False
        ), mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            # public / own / admin remain visible regardless of permission
            for book_id in (1, 3):
                for permission in ("read", "download", "any", None):
                    self.assertTrue(handler.can_view_book(book_id, permission))
            self.assertFalse(handler.can_view_book(4, "read"))
            admin_handler = self.make_handler(
                BaseHandler, viewer=self.admin, uid=self.admin.id, admin=True
            )
            for book_id in (1, 2, 3, 4):
                for permission in ("read", "download", "any", None):
                    self.assertTrue(admin_handler.can_view_book(book_id, permission))

    def test_legacy_one_arg_can_view_book_checker_still_works(self):
        fake = types.SimpleNamespace(can_view_book=lambda bid: False, sqlite_session=object())
        with mock.patch.object(
            BookAccessService, "share_read_granted", side_effect=lambda h, bid: int(bid) == 2
        ), mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertFalse(_can_view_book(fake, 2, "read"))
            self.assertFalse(_can_view_book(fake, 2, "download"))
            self.assertTrue(_can_access_book(fake, 2, "read"))
            self.assertFalse(_can_access_book(fake, 2, "download"))


class TestShareEndpointPermissions(_HandlerFixture):
    def test_download_endpoint_rejects_read_only_share(self):
        BookDownload._download_cache.clear()
        h = types.SimpleNamespace()
        h.request = types.SimpleNamespace(method="GET")
        h.current_user = None
        h.is_opds = False
        h.sqlite_session = object()
        h.can_view_book = lambda bid: False
        h.get_book = mock.Mock(return_value={"id": 7, "title": "T", "fmt_epub": "/tmp/x.epub"})
        h._charge_download = mock.Mock()
        h.set_header = mock.Mock()
        h.DOWNLOAD_CACHE_TTL = 60
        h.DOWNLOAD_CACHE_MAX = 100

        with mock.patch.object(BookAccessService, "share_read_granted", return_value=True), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            with self.assertRaises(web.HTTPError) as ctx:
                BookDownload.parse_url_path(h, "7.epub")
            self.assertEqual(ctx.exception.status_code, 404)
            h.get_book.assert_not_called()
            h._charge_download.assert_not_called()

        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
            self.assertEqual(BookDownload.parse_url_path(h, "7.epub"), "/tmp/x.epub")
            h.get_book.assert_called_once()
            # 不存在的文件不触发中文计费钩子；只验证下载权限本身放行
            h._charge_download.assert_not_called()

    def test_send_to_mail_and_device_reject_read_only_share(self):
        for cls in (BookSendToMail, BookSendToDevice):
            with self.subTest(cls=cls.__name__):
                h = cls.__new__(cls)
                h.request = types.SimpleNamespace(headers={}, body=b"", method="POST")
                h.write = mock.Mock()
                h.finish = mock.Mock()
                h.set_header = mock.Mock()
                h.set_cors_headers = lambda: None
                h.current_user = None
                h.sqlite_session = object()
                h.can_view_book = lambda bid: False
                h.get_book = mock.Mock(return_value={"id": 7, "title": "T", "fmt_epub": "/tmp/x.epub"})
                with mock.patch.object(BookAccessService, "guest_push_allowed", return_value=True), \
                        mock.patch.object(BookAccessService, "share_read_granted", return_value=True), \
                        mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
                    asyncio.run(h.post("7"))
                self.assertEqual(h.write.call_args[0][0]["err"], "book.not_found")
                h.get_book.assert_called_once()
                h.write.reset_mock()
                with mock.patch.object(BookAccessService, "guest_push_allowed", return_value=True), \
                        mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                        mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                    asyncio.run(h.post("7"))
                self.assertEqual(h.write.call_args[0][0]["err"], "params.invalid")

    def test_txt_read_rejects_download_only_share_and_allows_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.txt")
            with open(path, "wb") as fp:
                fp.write(b"hello")
            h = TxtRead.__new__(TxtRead)
            h.request = types.SimpleNamespace(headers={})
            h.write = mock.Mock()
            h.finish = mock.Mock()
            h.set_header = mock.Mock()
            h.set_cors_headers = lambda: None
            h.get_argument = lambda name, default="": {"start": "0", "end": "-1"}.get(name, default)
            h.current_user = None
            h.sqlite_session = object()
            h.can_view_book = lambda bid: False
            h.get_book = mock.Mock(return_value={"id": 7, "fmt_txt": path})
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                asyncio.run(h.get("7"))
            self.assertEqual(h.write.call_args[0][0]["err"], "params.book.invalid")
            h.get_book.assert_not_called()

            h.write.reset_mock()
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=True), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
                asyncio.run(h.get("7"))
            self.assertEqual(h.write.call_args[0][0], {"err": "ok", "content": "hello"})
            h.get_book.assert_called_once()

    def test_epub_reader_uses_read_permission_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = os.path.join(tmp, "book.epub")
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr("OEBPS/ch1.xhtml", b"<html>ok</html>")
            handler = self.make_handler(EpubReader, viewer=None, uid=None)
            handler.get_book = mock.Mock(return_value={"fmt_epub": epub_path})
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=True), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
                handler.get("2", "OEBPS/ch1.xhtml")
            self.assertEqual(handler.write.call_args[0][0], b"<html>ok</html>")
            handler.get_book.assert_called_once_with("2", raise_exception=False, check_visibility=False)

            denied = self.make_handler(EpubReader, viewer=None, uid=None)
            denied.get_book = mock.Mock(return_value={"fmt_epub": epub_path})
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                with self.assertRaises(web.HTTPError) as ctx:
                    denied.get("2", "OEBPS/ch1.xhtml")
            self.assertEqual(ctx.exception.status_code, 404)
            denied.get_book.assert_not_called()

    def test_progress_handler_uses_read_permission_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            progress_path = os.path.join(tmp, "progress.log")
            with open(progress_path, "w", encoding="utf-8") as fp:
                fp.write("progress-ok")
            handler = self.make_handler(ProgressHandler, viewer=None, uid=None)
            handler.calibre_db_cache = types.SimpleNamespace(has_id=lambda bid: True)
            with mock.patch.object(static_module, "ConverterService") as converter_cls, \
                    mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=True), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
                converter_cls.return_value.get_path_progress.return_value = progress_path
                handler.get("2")
            self.assertEqual(handler.write.call_args[0][0], "progress-ok")

            denied = self.make_handler(ProgressHandler, viewer=None, uid=None)
            denied.calibre_db_cache = types.SimpleNamespace(has_id=lambda bid: True)
            with mock.patch.object(static_module, "ConverterService") as converter_cls, \
                    mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                converter_cls.return_value.get_path_progress.return_value = progress_path
                with self.assertRaises(web.HTTPError) as ctx:
                    denied.get("2")
            self.assertEqual(ctx.exception.status_code, 404)
            converter_cls.return_value.get_path_progress.assert_not_called()


class TestSharedSoleBookDetailAndRead(_HandlerFixture):
    def _read_grant(self):
        return mock.patch.object(
            BookAccessService, "share_read_granted", side_effect=lambda h, bid: int(bid) == 2
        )

    def _no_grants(self):
        return (
            mock.patch.object(BookAccessService, "share_read_granted", return_value=False),
            mock.patch.object(BookAccessService, "share_download_granted", return_value=False),
        )

    def test_detail_accessible_to_guest_and_other_user_with_read_grant(self):
        for viewer, uid in ((None, None), (self.alice, self.alice.id)):
            with self.subTest(viewer=viewer):
                handler = self.make_handler(BookDetail, viewer=viewer, uid=uid)
                with self._read_grant(), mock.patch.object(
                    BookAccessService, "share_download_granted", return_value=False
                ), mock.patch.object(book_module.AudioUtils, "get_audios", return_value={"count": 0}), \
                        mock.patch.object(book_module.ReadingStatsService, "get_book_format_stats", return_value=[]):
                    asyncio.run(handler.get("2"))
                rsp = handler.write.call_args[0][0]
                self.assertEqual(rsp["err"], "ok")
                self.assertEqual(rsp["book"]["id"], 2)
                self.assertEqual(rsp["book"]["title"], "Bob Secret")

    def test_detail_denied_without_grant(self):
        for viewer, uid in ((None, None), (self.alice, self.alice.id)):
            with self.subTest(viewer=viewer):
                handler = self.make_handler(BookDetail, viewer=viewer, uid=uid)
                no_read, no_download = self._no_grants()
                with no_read, no_download, mock.patch.object(
                    book_module.AudioUtils, "get_audios", return_value={"count": 0}
                ):
                    asyncio.run(handler.get("2"))
                rsp = handler.write.call_args[0][0]
                self.assertEqual(rsp["err"], "params.book.invalid")
                self.assertNotIn("book", rsp)

    def test_read_accessible_to_guest_and_other_user_with_read_grant(self):
        for viewer, uid in ((None, None), (self.alice, self.alice.id)):
            with self.subTest(viewer=viewer):
                handler = self.make_handler(BookRead, viewer=viewer, uid=uid)
                with self._read_grant(), mock.patch.object(
                    BookAccessService, "share_download_granted", return_value=False
                ), mock.patch.object(
                    BookAccessService, "guest_read_allowed", return_value=True
                ), mock.patch.object(
                    book_module.ReadingStatsService, "heartbeat"
                ):
                    asyncio.run(handler.get("2"))
                handler.redirect.assert_called_once_with("/book/2/readtxt")

    def test_read_denied_without_grant_or_with_download_only_grant(self):
        for viewer, uid in ((None, None), (self.alice, self.alice.id)):
            for read_allowed, download_allowed in ((False, False), (False, True)):
                with self.subTest(viewer=viewer, read=read_allowed, download=download_allowed):
                    handler = self.make_handler(BookRead, viewer=viewer, uid=uid)
                    calls = []

                    async def count_calibre(func, *args, **kwargs):
                        calls.append(args)
                        return func(*args, **kwargs)

                    handler.run_calibre_read_async = count_calibre
                    with mock.patch.object(
                        BookAccessService, "share_read_granted", return_value=read_allowed
                    ), mock.patch.object(
                        BookAccessService, "share_download_granted", return_value=download_allowed
                    ), mock.patch.object(
                        BookAccessService, "guest_read_allowed", return_value=True
                    ), mock.patch.object(
                        book_module.ReadingStatsService, "heartbeat"
                    ):
                        with self.assertRaises(web.HTTPError) as ctx:
                            asyncio.run(handler.get("2"))
                    self.assertEqual(ctx.exception.status_code, 404)
                    self.assertEqual(calls, [])
                    handler.redirect.assert_not_called()

    def test_listings_still_exclude_shared_hidden_sole_book(self):
        handler = self.make_handler(BaseHandler, viewer=None, uid=None)
        with self._read_grant(), mock.patch.object(
            BookAccessService, "share_download_granted", return_value=False
        ):
            listed = handler.get_books(ids=[1, 2])
            self.assertEqual([b["id"] for b in listed], [1])
            simple = handler.get_books_simple(ids=[2])
            # metadata simple path keeps share exception, full listing never does
            self.assertEqual([b["id"] for b in simple], [2])
            self.assertIsNotNone(handler.get_book(2, raise_exception=False, check_visibility=False))


class TestAudioAndReferVisibility(_HandlerFixture):
    def test_audio_detail_requires_read_grant_for_hidden_sole(self):
        with tempfile.TemporaryDirectory() as audio_root, mock.patch.object(
            audio_module, "AUDIO_OUTPUT_FOLDER", audio_root
        ), mock.patch.dict(audio_module.CONF, {audio_module.ENABLE_VIP_QUOTA_KEY: False}):
            handler = self.make_handler(AudioDetail, viewer=self.alice, uid=self.alice.id)
            with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                asyncio.run(handler.get(2))
            rsp = handler.write.call_args[0][0]
            self.assertEqual(rsp["err"], "params.book.invalid")

            handler.write.reset_mock()
            with mock.patch.object(
                BookAccessService, "share_read_granted", side_effect=lambda h, bid: int(bid) == 2
            ), mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
                asyncio.run(handler.get(2))
            rsp = handler.write.call_args[0][0]
            self.assertNotEqual(rsp.get("err"), "params.book.invalid")
            self.assertEqual(rsp.get("err"), "audio.not_found")

    def test_audio_file_checks_visibility_for_hidden_sole(self):
        with tempfile.TemporaryDirectory() as audio_root, mock.patch.object(
            audio_module, "AUDIO_OUTPUT_FOLDER", audio_root
        ):
            book_dir = os.path.join(audio_root, "2")
            os.makedirs(book_dir)
            with open(os.path.join(book_dir, "01.mp3"), "wb") as fp:
                fp.write(b"ID3MP3DATA")

            def make_audio_file_handler(uid, viewer):
                h = AudioFile.__new__(AudioFile)
                h.sqlite_session = self.session
                h.current_user = viewer
                h.admin_user = None
                h.user_id = lambda: uid
                h.get_current_user = lambda: viewer
                h.get_current_user_sync = lambda: viewer
                h.request = types.SimpleNamespace(headers={}, method="GET")
                h.write = mock.Mock()
                h.set_header = mock.Mock()
                h.set_status = mock.Mock()
                h.finish = mock.Mock()
                h.set_cors_headers = lambda: None
                return h

            denied = make_audio_file_handler(self.alice.id, self.alice)
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                with self.assertRaises(web.HTTPError) as ctx:
                    denied.get("2", "01.mp3")
            self.assertEqual(ctx.exception.status_code, 404)
            denied.write.assert_not_called()

            allowed = make_audio_file_handler(self.alice.id, self.alice)
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=False), \
                    mock.patch.object(BookAccessService, "share_read_granted", side_effect=lambda h, bid: int(bid) == 2), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
                allowed.get("2", "01.mp3")
            allowed.write.assert_called_once_with(b"ID3MP3DATA")

            guest = make_audio_file_handler(None, None)
            with mock.patch.object(BookAccessService, "guest_read_allowed", return_value=True), \
                    mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(BookAccessService, "share_download_granted", return_value=True):
                with self.assertRaises(web.HTTPError) as ctx:
                    guest.get("2", "01.mp3")
            self.assertEqual(ctx.exception.status_code, 404)

    def test_audio_books_listing_excludes_hidden_sole_and_counts(self):
        with tempfile.TemporaryDirectory() as audio_root, mock.patch.object(
            audio_module, "AUDIO_OUTPUT_FOLDER", audio_root
        ):
            for book_id in ("1", "2"):
                os.makedirs(os.path.join(audio_root, book_id))
                with open(os.path.join(audio_root, book_id, "01.mp3"), "wb") as fp:
                    fp.write(b"a")
            handler = self.make_handler(AudioBooks, viewer=self.alice, uid=self.alice.id)
            handler.get_argument_start = lambda: 0
            handler.get_argument = lambda name, default=None: default
            handler.write = mock.Mock()
            asyncio.run(handler.get())
            rsp = handler.write.call_args[0][0]
            self.assertEqual(rsp["err"], "ok")
            self.assertEqual(rsp["total"], 1)
            self.assertEqual([b["id"] for b in rsp["books"]], [1])

    def test_book_refer_checks_visibility_before_metadata_lookup(self):
        handler = self.make_handler(BookRefer, viewer=self.alice, uid=self.alice.id)
        handler.calibre_db = mock.Mock()
        handler.calibre_db.get_metadata.return_value = types.SimpleNamespace(
            title="Bob Secret", isbn="", publisher=""
        )
        handler._get_cached_books = lambda key: []
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            asyncio.run(handler.get("2"))
        rsp = handler.write.call_args[0][0]
        self.assertEqual(rsp["err"], "params.book.invalid")
        handler.calibre_db.get_metadata.assert_not_called()

        handler.write.reset_mock()
        with mock.patch.object(
            BookAccessService, "share_read_granted", side_effect=lambda h, bid: int(bid) == 2
        ), mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            asyncio.run(handler.get("2"))
        rsp = handler.write.call_args[0][0]
        self.assertEqual(rsp["err"], "ok")
        self.assertTrue(rsp["cached"])
        handler.calibre_db.get_metadata.assert_called_once_with(2, index_is_id=True)


class TestSaveBookMetaVisibility(_HandlerFixture):
    def test_save_book_meta_passes_check_visibility_to_get_book(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.get_book = mock.Mock(return_value=None)
        rsp = handler.save_book_meta(7, fmt="epub", check_visibility=False)
        self.assertEqual(rsp["err"], "book.not_found")
        handler.get_book.assert_called_once_with(
            7, raise_exception=False, check_visibility=False
        )

        handler.get_book.reset_mock()
        handler.save_book_meta(7)
        handler.get_book.assert_called_once_with(
            7, raise_exception=False, check_visibility=True
        )


if __name__ == "__main__":
    unittest.main()
