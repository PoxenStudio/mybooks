#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-2 security fixes (F1): login cookie flags, fail-closed visibility,
simple-read visibility filtering, CSP blob/data allowances, server i18n."""

import asyncio
import threading
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver import models
from webserver.handlers.base import BaseHandler, _AllBooksHidden, is_hide_all_visibility
from webserver.models import Item, Reader
from webserver.services.book_access_service import BookAccessService
from webserver.services.book_share_service import BookShareService


def _new_session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine, tables=[Reader.__table__, Item.__table__])
    return sessionmaker(bind=engine)()


def _add_reader(session, reader_id, username, admin=False):
    reader = Reader()
    reader.id = reader_id
    reader.username = username
    reader.password = "x"
    reader.salt = "s"
    reader.admin = admin
    reader.active = True
    reader.permission = ""
    session.add(reader)
    return reader


def _add_item(session, book_id, collector_id, sole):
    item = Item()
    item.book_id = book_id
    item.collector_id = collector_id
    item.sole = sole
    session.add(item)
    return item


def _make_handler(session, uid, viewer=None, admin=False, books=None):
    handler = BaseHandler.__new__(BaseHandler)
    handler.sqlite_session = session
    handler.current_user = viewer
    handler.admin_user = viewer if admin else None
    handler.user_id = lambda: uid
    handler.db_lock = threading.RLock()
    handler.request = types.SimpleNamespace(path="/api/book/1")
    handler.calibre_db_cache = types.SimpleNamespace(all_book_ids=lambda: [])
    if books is not None:
        class _FakeCalibre:
            field_metadata = {}

            def __init__(self, items):
                self._books = items

            def get_data_as_dict(self, **kwargs):
                ids = kwargs.get("ids")
                if ids is None:
                    return [dict(b) for b in self._books]
                wanted = set(ids)
                return [dict(b) for b in self._books if b["id"] in wanted]

        handler.calibre_db = _FakeCalibre(books)
    return handler


class _FailingSession:
    def query(self, *args, **kwargs):
        raise RuntimeError("sqlite unavailable")


class _NonCollectionCache:
    def all_book_ids(self):
        return 12345


class TestLoginUserCookieFlags(unittest.TestCase):
    def test_login_user_sets_httponly_samesite_for_all_session_cookies(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.cookies_cache = {}
        handler.set_secure_cookie = mock.Mock()
        user = types.SimpleNamespace(id=5, auth_version=3)
        handler.login_user(user, persist=False)
        calls = {call.args[0]: call for call in handler.set_secure_cookie.call_args_list}
        self.assertEqual(set(calls), {"user_id", "auth_version", "lt", "rt"})
        for name, call in calls.items():
            self.assertIs(call.kwargs.get("httponly"), True, name)
            self.assertEqual(call.kwargs.get("samesite"), "Lax", name)


class TestVisibilityFailClosed(unittest.TestCase):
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

    def test_null_collector_private_row_hidden_for_non_admin(self):
        alice = _make_handler(self.session, 2, self.alice)
        self.assertEqual(alice._invisible_private_book_ids(), {2, 4})
        self.assertFalse(alice.can_view_book(4))
        bob = _make_handler(self.session, 3, self.bob)
        self.assertFalse(bob.can_view_book(4))
        guest = _make_handler(self.session, None, None)
        self.assertFalse(guest.can_view_book(4))
        admin = _make_handler(self.session, 1, self.admin, admin=True)
        self.assertTrue(admin.can_view_book(4))
        self.assertTrue(BaseHandler._is_private_item_hidden(True, None, 2, False))
        self.assertFalse(BaseHandler._is_private_item_hidden(True, 2, 2, False))
        self.assertTrue(BaseHandler._is_private_item_hidden(True, None, 3, False))
        self.assertTrue(BaseHandler._is_private_item_hidden(True, None, None, False))

    def test_session_none_fails_closed_for_non_admin(self):
        alice = _make_handler(None, 2, self.alice)
        alice.calibre_db_cache = types.SimpleNamespace(all_book_ids=lambda: [1, 2, 3, 4])
        self.assertEqual(alice._invisible_private_book_ids(), {1, 2, 3, 4})
        self.assertEqual(alice._existing_invisible_private_book_ids(), {1, 2, 3, 4})
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertTrue(alice._is_sole_book_hidden(1))
            self.assertFalse(alice.can_view_book(1))
        self.assertEqual(alice._visibility_cache_key(alice._invisible_private_book_ids())[:7], "hidden-")

        admin = _make_handler(None, 1, self.admin, admin=True)
        self.assertEqual(admin._invisible_private_book_ids(), set())
        self.assertFalse(admin._is_sole_book_hidden(2))
        self.assertTrue(admin.can_view_book(2))

    def test_query_exception_fails_closed(self):
        alice = _make_handler(_FailingSession(), 2, self.alice)
        alice.calibre_db_cache = types.SimpleNamespace(all_book_ids=lambda: [1, 2])
        with mock.patch("webserver.handlers.base.logging.exception"), \
                mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertEqual(alice._invisible_private_book_ids(), {1, 2})
            self.assertEqual(alice._existing_invisible_private_book_ids(), {1, 2})
            self.assertTrue(alice._is_sole_book_hidden(1))
            self.assertFalse(alice.can_view_book(1))

    def test_unenumerable_library_returns_hide_all_sentinel(self):
        alice = _make_handler(_FailingSession(), 2, self.alice)
        alice.calibre_db_cache = types.SimpleNamespace(all_book_ids=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        with mock.patch("webserver.handlers.base.logging.exception"):
            hidden = alice._invisible_private_book_ids()
        self.assertIsInstance(hidden, _AllBooksHidden)
        self.assertTrue(is_hide_all_visibility(hidden))
        self.assertTrue(bool(hidden))
        self.assertIn(999, hidden)
        self.assertEqual(alice._visibility_cache_key(hidden), "deny-all")
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertTrue(alice._is_sole_book_hidden(1))
            self.assertFalse(alice.can_view_book(1))

    def test_non_collection_all_book_ids_fails_closed(self):
        alice = _make_handler(_FailingSession(), 2, self.alice)
        alice.calibre_db_cache = _NonCollectionCache()
        with mock.patch("webserver.handlers.base.logging.exception"):
            hidden = alice._invisible_private_book_ids()
        self.assertTrue(is_hide_all_visibility(hidden))


class TestSimpleReadVisibility(unittest.TestCase):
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

    def test_merge_books_simple_filters_like_full(self):
        alice = _make_handler(self.session, 2, self.alice, books=self.books)
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            merged = alice._merge_books_simple([dict(b) for b in self.books])
        self.assertEqual([b["id"] for b in merged], [1, 3])

        bob = _make_handler(self.session, 3, self.bob, books=self.books)
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            merged = bob._merge_books_simple([dict(b) for b in self.books])
        self.assertEqual([b["id"] for b in merged], [1, 2])

        guest = _make_handler(self.session, None, None, books=self.books)
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            merged = guest._merge_books_simple([dict(b) for b in self.books])
        self.assertEqual([b["id"] for b in merged], [1])

        admin = _make_handler(self.session, 1, self.admin, admin=True, books=self.books)
        merged = admin._merge_books_simple([dict(b) for b in self.books])
        self.assertEqual([b["id"] for b in merged], [1, 2, 3, 4])

    def test_get_book_by_id_filters_other_private(self):
        alice = _make_handler(self.session, 2, self.alice, books=self.books)
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertIsNone(alice.get_book(2, raise_exception=False))
            self.assertIsNone(alice.get_book(4, raise_exception=False))
            own = alice.get_book(3, raise_exception=False)
            self.assertEqual(own["id"], 3)
            public = alice.get_book(1, raise_exception=False)
            self.assertEqual(public["id"], 1)

    def test_async_get_book_filters_other_private(self):
        alice = _make_handler(self.session, 2, self.alice, books=self.books)

        async def run_calibre(func, *args, **kwargs):
            return func(*args, **kwargs)

        alice.run_calibre_read_async = run_calibre
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertIsNone(
                asyncio.run(alice.get_book_async(2, raise_exception=False))
            )
            self.assertEqual(
                asyncio.run(alice.get_book_async(3, raise_exception=False))["id"], 3
            )

    def test_share_landing_and_grant_exceptions(self):
        guest = _make_handler(self.session, None, None, books=self.books)
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_link_enabled", return_value=False):
            self.assertIsNone(guest.get_book(2, raise_exception=False))
        guest.request.path = "/api/share/token123"
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_link_enabled", return_value=True), \
                mock.patch.object(BookShareService, "shared_book_ids", return_value={2}):
            self.assertEqual(guest.get_book(2, raise_exception=False)["id"], 2)
            self.assertIsNone(guest.get_book(3, raise_exception=False))

        alice = _make_handler(self.session, 2, self.alice, books=self.books)
        alice.request.path = "/api/book/2"
        with mock.patch.object(BookAccessService, "share_read_granted", side_effect=lambda h, b: b == 2), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertEqual(alice.get_book(2, raise_exception=False)["id"], 2)
            self.assertTrue(alice.can_view_book(2))
            self.assertIsNone(alice.get_book(4, raise_exception=False))

    def test_check_visibility_false_escape_hatch(self):
        guest = _make_handler(self.session, None, None, books=self.books)
        with mock.patch.object(BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(BookAccessService, "share_download_granted", return_value=False):
            self.assertEqual(
                guest.get_book(2, raise_exception=False, check_visibility=False)["id"], 2
            )


if __name__ == "__main__":
    unittest.main()
