#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests for review findings on the permission-issues branch."""

import asyncio
import threading
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado import web

from webserver import models
from webserver.handlers import base as base_module
from webserver.handlers import book as book_module
from webserver.handlers.base import BaseHandler, ListHandler
from webserver.handlers.book import BookDownload, BookRefer, TxtRead, _can_edit_book, _parse_positive_int_arg, _viewer_user_id
from webserver.handlers.booklist import BookListHandlerMixin
from webserver.handlers.static_files import EpubReader
from webserver.models import Item, Reader
from webserver.services.book_access_service import BookAccessService


class _User:
    def __init__(self, uid=2, admin=False, can_edit=True):
        self.id = uid
        self.admin = admin
        self._can_edit = can_edit

    def can_edit(self):
        return self._can_edit

    def is_admin(self):
        return self.admin

    def can_read(self):
        return True

    def is_active(self):
        return True


def _new_session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine, tables=[Reader.__table__, Item.__table__])
    return sessionmaker(bind=engine)()


def _add_reader(session, reader_id, username, admin=False, read_limit=0, limit_tags=""):
    reader = Reader()
    reader.id = reader_id
    reader.username = username
    reader.password = "x"
    reader.salt = "s"
    reader.admin = admin
    reader.active = True
    reader.permission = ""
    reader.read_limit = read_limit
    reader.limit_tags = limit_tags
    reader.limit_categories = ""
    session.add(reader)
    return reader


def _add_item(session, book_id, collector_id, sole):
    item = Item()
    item.book_id = book_id
    item.collector_id = collector_id
    item.sole = sole
    session.add(item)


class _FakeCalibre:
    field_metadata = {}

    def __init__(self, books):
        self.books = books

    def get_data_as_dict(self, *args, **kwargs):
        ids = kwargs.get("ids")
        if ids is None:
            return [dict(b) for b in self.books]
        wanted = {int(i) for i in ids}
        return [dict(b) for b in self.books if b["id"] in wanted]


def _make_base_handler(session, uid, viewer, admin=False, books=None, cls=BaseHandler):
    handler = cls.__new__(cls)
    handler.sqlite_session = session
    handler.current_user = viewer
    handler.admin_user = viewer if admin else None
    handler.user_id = lambda: uid
    handler.db_lock = threading.RLock()
    handler.request = types.SimpleNamespace(path="/api/book/1", headers={})
    handler.calibre_db = _FakeCalibre(books or [])
    handler.calibre_db_cache = types.SimpleNamespace(
        all_book_ids=lambda: [b["id"] for b in (books or [])],
        has_id=lambda bid: int(bid) in {b["id"] for b in (books or [])},
    )
    return handler


class TestReadRangeNotBypassedByVisibilityFlag(unittest.TestCase):
    def setUp(self):
        self.session = _new_session()
        self.alice = _add_reader(self.session, 2, "alice", read_limit=2, limit_tags="secret")
        self.admin = _add_reader(self.session, 1, "admin", admin=True)
        self.bob = _add_reader(self.session, 3, "bob")
        _add_item(self.session, 1, 2, False)
        _add_item(self.session, 2, 3, True)
        _add_item(self.session, 3, 2, True)
        _add_item(self.session, 4, None, True)
        self.session.commit()
        self.books = [
            {"id": 1, "title": "public", "tags": []},
            {"id": 2, "title": "bob-private", "tags": []},
            {"id": 3, "title": "alice-secret", "tags": ["secret"]},
            {"id": 4, "title": "stale-private", "tags": []},
        ]

    def tearDown(self):
        self.session.close()

    def test_full_merge_enforces_read_range_even_when_check_visibility_false(self):
        handler = _make_base_handler(self.session, 2, self.alice, books=self.books)
        with mock.patch.dict(base_module.CONF, {"ALLOW_READ_RANGE_SETTING": True}), \
                mock.patch.object(base_module.feature_modules, "module_enabled", return_value=False), \
                mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            merged = handler._merge_books_full([dict(b) for b in self.books], check_visibility=False)
        self.assertEqual([b["id"] for b in merged], [1, 2, 4])

    def test_simple_merge_skips_read_range_for_management_paths(self):
        handler = _make_base_handler(self.session, 2, self.alice, books=self.books)
        with mock.patch.dict(base_module.CONF, {"ALLOW_READ_RANGE_SETTING": True}), \
                mock.patch.object(base_module.feature_modules, "module_enabled", return_value=False), \
                mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            merged = handler._merge_books_simple([dict(b) for b in self.books], check_visibility=True)
        self.assertEqual([b["id"] for b in merged], [1, 3])

    def test_txt_read_rejects_out_of_reading_range_book(self):
        h = TxtRead.__new__(TxtRead)
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.get_argument = lambda name, default="": {"start": "0", "end": "-1"}.get(name, default)
        h.current_user = self.alice
        h.sqlite_session = self.session
        h.user_id = lambda: 2
        h.can_view_book = lambda bid, permission=None: True
        h.get_book = lambda bid, raise_exception=False: {
            "id": 7, "title": "T", "tags": ["secret"], "fmt_txt": "/nonexistent.txt"
        }
        with mock.patch.dict(base_module.CONF, {"ALLOW_READ_RANGE_SETTING": True}), \
                mock.patch.object(book_module.BookAccessService, "guest_read_allowed", return_value=True), \
                mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False):
            asyncio.run(TxtRead.get(h, "7"))
        self.assertEqual(h.write.call_args[0][0]["err"], "params.book.invalid")


class TestHiddenVsMissingUniformity(unittest.TestCase):
    def _refer_handler(self, can_view, has_id):
        h = BookRefer.__new__(BookRefer)
        h.request = types.SimpleNamespace(headers={}, body=b"")
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        h.current_user = _User(uid=2)
        h.user_id = lambda: 2
        h.is_admin = lambda: False
        h.sqlite_session = types.SimpleNamespace()
        h.can_view_book = lambda bid, permission=None: can_view(int(bid))
        h.calibre_db_cache = types.SimpleNamespace(has_id=lambda bid: has_id(int(bid)))
        h.calibre_db = mock.Mock()
        h.get_argument = lambda name, default="": {"title": "T", "isbn": "123"}.get(name, default)
        return h

    def test_book_refer_with_query_params_hides_existence(self):
        hidden = self._refer_handler(lambda bid: bid != 2, lambda bid: True)
        missing = self._refer_handler(lambda bid: bid != 2, lambda bid: bid != 99)
        with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            asyncio.run(BookRefer.get(hidden, "2"))
            asyncio.run(BookRefer.get(missing, "99"))
        rsp_hidden = hidden.write.call_args[0][0]
        rsp_missing = missing.write.call_args[0][0]
        self.assertEqual(rsp_hidden, rsp_missing)
        self.assertEqual(rsp_hidden["err"], "params.book.invalid")
        hidden.calibre_db.get_metadata.assert_not_called()
        missing.calibre_db.get_metadata.assert_not_called()

    def test_epub_reader_hidden_and_missing_same_404(self):
        def handler(can_view, has_id):
            h = EpubReader.__new__(EpubReader)
            h.request = types.SimpleNamespace(headers={})
            h.current_user = None
            h.sqlite_session = types.SimpleNamespace()
            h.can_view_book = lambda bid, permission=None: can_view(int(bid))
            h.calibre_db_cache = types.SimpleNamespace(has_id=lambda bid: has_id(int(bid)))
            return h

        hidden = handler(lambda bid: bid != 2, lambda bid: True)
        missing = handler(lambda bid: bid != 2, lambda bid: bid != 99)
        with self.assertRaises(web.HTTPError) as ctx_hidden:
            hidden.get("2", "OEBPS/ch1.xhtml")
        with self.assertRaises(web.HTTPError) as ctx_missing:
            missing.get("99", "OEBPS/ch1.xhtml")
        self.assertEqual(ctx_hidden.exception.status_code, 404)
        self.assertEqual(ctx_missing.exception.status_code, 404)

    def test_book_download_hidden_and_missing_same_404_reason(self):
        def handler(can_view, has_id):
            h = types.SimpleNamespace()
            h.request = types.SimpleNamespace(method="GET")
            h.current_user = None
            h.is_opds = False
            h.sqlite_session = types.SimpleNamespace()
            h.can_view_book = lambda bid: can_view(int(bid))
            h.calibre_db_cache = types.SimpleNamespace(has_id=lambda bid: has_id(int(bid)))
            h.get_argument = lambda name, default="": default
            h.get_book = mock.Mock()
            h._charge_download = mock.Mock()
            h.set_header = mock.Mock()
            return h

        hidden = handler(lambda bid: bid != 2, lambda bid: True)
        missing = handler(lambda bid: bid != 2, lambda bid: bid != 99)
        with mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            with self.assertRaises(web.HTTPError) as ctx_hidden:
                BookDownload.parse_url_path(hidden, "2.epub")
        with mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            with self.assertRaises(web.HTTPError) as ctx_missing:
                BookDownload.parse_url_path(missing, "99.epub")
        self.assertEqual(ctx_hidden.exception.status_code, 404)
        self.assertEqual(ctx_missing.exception.status_code, 404)
        self.assertEqual(ctx_hidden.exception.reason, ctx_missing.exception.reason)
        self.assertEqual(ctx_hidden.exception.reason, "书籍不存在")
        hidden.get_book.assert_not_called()
        missing.get_book.assert_not_called()


class TestAdminIdentityAndTokenOwner(unittest.TestCase):
    def test_stale_admin_cookie_without_current_user_is_not_admin(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.current_user = None
        handler.admin_user = object()
        self.assertFalse(handler._viewer_is_admin())

    def test_admin_user_applies_only_when_user_session_present(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.current_user = _User(uid=2, admin=False)
        handler.admin_user = object()
        self.assertTrue(handler._viewer_is_admin())

    def test_can_edit_book_uses_current_user_id_for_token_owner(self):
        handler = types.SimpleNamespace(
            current_user=_User(uid=2, can_edit=True),
            user_id=lambda: None,
            is_admin=lambda: False,
            is_book_owner=lambda bid, uid: bid == 5 and uid == 2,
        )
        self.assertTrue(_can_edit_book(handler, 5))
        self.assertFalse(_can_edit_book(handler, 6))

    def test_is_book_owner_never_matches_null_collector_for_token_user(self):
        session = _new_session()
        self.addCleanup(session.close)
        self.alice = _add_reader(session, 2, "alice")
        _add_item(session, 3, 2, False)
        _add_item(session, 4, None, True)
        session.commit()
        handler = BaseHandler.__new__(BaseHandler)
        handler.sqlite_session = session
        handler.current_user = self.alice
        handler.user_id = lambda: None
        self.assertTrue(handler.is_book_owner(3, None))
        self.assertFalse(handler.is_book_owner(4, None))

    def test_is_admin_consistent_with_viewer_state(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.current_user = None
        handler.admin_user = object()
        self.assertFalse(handler.is_admin())
        handler.current_user = _User(uid=2, admin=False)
        self.assertTrue(handler.is_admin())
        handler.admin_user = None
        self.assertFalse(handler.is_admin())
        handler.current_user = _User(uid=1, admin=True)
        self.assertTrue(handler.is_admin())

    def test_login_clears_admin_cookies_when_switching_user(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.user_id = lambda: 3
        handler.set_secure_cookie = mock.Mock()
        handler.clear_cookie = mock.Mock()
        handler.set_refresh_cookie = mock.Mock()
        handler.admin_user = object()
        user = types.SimpleNamespace(id=2, auth_version=0)
        handler.login_user(user, persist=False)
        cleared = [c.args[0] for c in handler.clear_cookie.call_args_list]
        self.assertIn("admin_id", cleared)
        self.assertIn("admin_auth_version", cleared)
        self.assertIsNone(handler.admin_user)

    def test_login_clears_admin_cookies_when_previous_session_invalid(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.user_id = lambda: None
        handler.cookies_cache = {"admin_id": b"old", "admin_auth_version": b"1"}
        handler.set_secure_cookie = mock.Mock()
        handler.clear_cookie = mock.Mock()
        handler.set_refresh_cookie = mock.Mock()
        handler.admin_user = object()
        user = types.SimpleNamespace(id=2, auth_version=0)
        handler.login_user(user, persist=False)
        cleared = [c.args[0] for c in handler.clear_cookie.call_args_list]
        self.assertIn("admin_id", cleared)
        self.assertIn("admin_auth_version", cleared)
        self.assertIsNone(handler.admin_user)

    def test_login_same_user_keeps_admin_owner_mode(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.user_id = lambda: 2
        handler.set_secure_cookie = mock.Mock()
        handler.clear_cookie = mock.Mock()
        handler.set_refresh_cookie = mock.Mock()
        marker = object()
        handler.admin_user = marker
        user = types.SimpleNamespace(id=2, auth_version=0)
        handler.login_user(user, persist=False)
        handler.clear_cookie.assert_not_called()
        self.assertIs(handler.admin_user, marker)

    def test_huge_int_id_rejected(self):
        for raw in (10**30, str(10**30), "9223372036854775808"):
            self.assertIsNone(_parse_positive_int_arg(raw))
        self.assertEqual(_parse_positive_int_arg("9223372036854775807"), 9223372036854775807)


class _ListHandlerForTest(BookListHandlerMixin, ListHandler):
    pass


class TestListVisibilityAndTotals(unittest.TestCase):
    def setUp(self):
        self.session = _new_session()
        self.alice = _add_reader(self.session, 2, "alice")
        self.bob = _add_reader(self.session, 3, "bob")
        self.admin = _add_reader(self.session, 1, "admin", admin=True)
        _add_item(self.session, 1, 2, False)
        _add_item(self.session, 2, 3, True)
        _add_item(self.session, 3, 2, True)
        _add_item(self.session, 4, None, True)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _list_handler(self, viewer, uid, admin=False):
        h = _ListHandlerForTest.__new__(_ListHandlerForTest)
        h.sqlite_session = self.session
        h.current_user = viewer
        h.admin_user = viewer if admin else None
        h.user_id = lambda: uid
        h.request = types.SimpleNamespace(path="/", headers={})
        return h

    def test_booklist_visible_ids_filters_hidden_private_books(self):
        alice = self._list_handler(self.alice, 2)
        self.assertEqual(alice._visible_book_ids([1, 2, 3, 4]), [1, 3])
        admin = self._list_handler(self.admin, 1, admin=True)
        self.assertEqual(admin._visible_book_ids([1, 2, 3, 4]), [1, 2, 3, 4])

    def test_get_book_list_hides_private_ids_before_total_and_paging(self):
        h = self._list_handler(self.alice, 2)
        h.get_argument = lambda name, default=None: "0" if name == "size" else (0 if name == "start" else default)
        books = [
            {"id": 1, "title": "public"},
            {"id": 2, "title": "bob-private"},
            {"id": 3, "title": "alice-private"},
            {"id": 4, "title": "stale-private"},
        ]
        seen_ids = []

        async def fake_books(ids=None, **kwargs):
            seen_ids.extend(ids)
            return [dict(b) for b in books if b["id"] in set(ids)]

        h.get_books_for_list_async = fake_books
        h.fmt = lambda b, **kwargs: b
        result = asyncio.run(h.get_book_list([], ids=[1, 2, 3, 4], title="t"))
        self.assertEqual(result["total"], 2)
        self.assertEqual(seen_ids, [1, 3])
        self.assertEqual([b["id"] for b in result["books"]], [1, 3])

    def test_viewer_user_id_prefers_current_user_for_token(self):
        h = BaseHandler.__new__(BaseHandler)
        h.current_user = _User(uid=7)
        h.user_id = lambda: None
        self.assertEqual(_viewer_user_id(h), 7)

    def test_download_read_range_rejects_out_of_range_book(self):
        handler = types.SimpleNamespace()
        handler.request = types.SimpleNamespace(method="GET")
        handler.current_user = _User(uid=2)
        handler.is_opds = False
        handler.sqlite_session = types.SimpleNamespace()
        handler.can_view_book = lambda bid: True
        handler.calibre_db_cache = types.SimpleNamespace(has_id=lambda bid: True)
        handler.get_argument = lambda name, default="": default
        handler.get_book = mock.Mock(return_value={"id": 2, "title": "T"})
        handler.is_book_visible = lambda book: False
        handler._charge_download = mock.Mock()
        handler.set_header = mock.Mock()
        with mock.patch.dict(book_module.CONF, {book_module.constants.ALLOW_READ_RANGE_SETTING: True}):
            with self.assertRaises(web.HTTPError) as ctx:
                BookDownload.parse_url_path(handler, "2.epub")
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.reason, "书籍不存在")
        handler._charge_download.assert_not_called()


class TestListSoleFiltering(unittest.TestCase):
    def setUp(self):
        self.session = _new_session()
        self.alice = _add_reader(self.session, 2, "alice")
        self.bob = _add_reader(self.session, 3, "bob")
        self.admin = _add_reader(self.session, 1, "admin", admin=True)
        _add_item(self.session, 1, 2, False)
        _add_item(self.session, 2, 3, True)
        _add_item(self.session, 3, 2, True)
        _add_item(self.session, 4, None, True)
        self.session.commit()
        self.books = [
            {"id": 1, "title": "public"},
            {"id": 2, "title": "bob-private"},
            {"id": 3, "title": "alice-private"},
            {"id": 4, "title": "stale-private"},
        ]

    def tearDown(self):
        self.session.close()

    def test_load_books_by_ids_hides_null_collector_sole_and_respects_viewer(self):
        alice = _make_base_handler(self.session, 2, self.alice, books=self.books, cls=ListHandler)
        alice.request = types.SimpleNamespace(path="/folder", headers={})
        self.assertEqual([b["id"] for b in alice.load_books_by_ids([1, 2, 3, 4])], [1, 3])

        admin = _make_base_handler(self.session, 1, self.admin, admin=True, books=self.books, cls=ListHandler)
        admin.request = types.SimpleNamespace(path="/folder", headers={})
        self.assertEqual([b["id"] for b in admin.load_books_by_ids([1, 2, 3, 4])], [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
