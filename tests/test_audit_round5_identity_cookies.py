#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-5 audit regressions: viewer identity for token/download auth and cookie hardening."""

import json
import threading
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver import models
from webserver.handlers.admin import AdminOwnerMode
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import _can_access_book
from webserver.models import Item, Reader
from webserver.services.book_access_service import BookAccessService
from webserver.services.book_share_service import GRANT_COOKIE, BookShareService


def _unwrap(func, levels=1):
    for _ in range(levels):
        func = func.__closure__[0].cell_contents
    return func


def _new_session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    return session


def _add_reader(session, reader_id, username, admin=False, extra=None):
    reader = Reader(
        id=reader_id,
        username=username,
        password="x",
        salt="s",
        active=True,
        permission="",
        admin=admin,
    )
    if extra is not None:
        reader.extra = extra
    session.add(reader)
    return reader


def _add_item(session, book_id, collector_id, sole):
    item = Item()
    item.book_id = book_id
    item.collector_id = collector_id
    item.sole = sole
    session.add(item)
    return item


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.session = _new_session()
        self.addCleanup(self.session.close)
        self.admin = _add_reader(self.session, 1, "admin", admin=True)
        self.alice = _add_reader(self.session, 2, "alice")
        self.bob = _add_reader(self.session, 3, "bob")
        for book_id, collector_id, sole in (
            (1, self.alice.id, False),
            (2, self.bob.id, True),
            (3, self.alice.id, True),
            (4, None, True),
        ):
            _add_item(self.session, book_id, collector_id, sole)
        self.session.commit()


class TestViewerIdentityTokenAuth(_Fixture):
    def _handler(self, viewer, admin=False, cookie_uid=None):
        handler = BaseHandler.__new__(BaseHandler)
        handler.sqlite_session = self.session
        handler.current_user = viewer
        handler.admin_user = viewer if admin else None
        handler.user_id = lambda: cookie_uid
        handler.db_lock = threading.RLock()
        return handler

    def test_owner_identified_by_current_user_without_cookie(self):
        owner = self._handler(self.alice, cookie_uid=None)
        self.assertEqual(owner._current_viewer_user_id(), self.alice.id)
        self.assertFalse(owner._is_sole_book_hidden(3))
        self.assertTrue(owner._is_sole_book_hidden(2))
        self.assertTrue(owner.can_view_book(3, "download"))
        with mock.patch.object(
            BookAccessService, "share_read_granted", return_value=False
        ), mock.patch.object(
            BookAccessService, "share_download_granted", return_value=False
        ):
            self.assertTrue(_can_access_book(owner, 3, "download"))
            self.assertFalse(_can_access_book(owner, 2, "download"))

    def test_admin_token_identity_sees_all_books(self):
        admin = self._handler(self.admin, admin=True, cookie_uid=None)
        self.assertEqual(admin._current_viewer_user_id(), self.admin.id)
        self.assertTrue(admin._viewer_is_admin())
        with mock.patch.object(
            BookAccessService, "share_read_granted", return_value=False
        ), mock.patch.object(
            BookAccessService, "share_download_granted", return_value=False
        ):
            for book_id in (1, 2, 3, 4):
                self.assertTrue(admin.can_view_book(book_id, "download"))
                self.assertTrue(_can_access_book(admin, book_id, "download"))

    def test_guests_still_cannot_see_sole_books(self):
        guest = self._handler(None, cookie_uid=None)
        self.assertIsNone(guest._current_viewer_user_id())
        with mock.patch.object(
            BookAccessService, "share_read_granted", return_value=False
        ), mock.patch.object(
            BookAccessService, "share_download_granted", return_value=False
        ):
            self.assertTrue(guest.can_view_book(1, "read"))
            for book_id in (2, 3, 4):
                self.assertFalse(guest.can_view_book(book_id, "read"))
                self.assertFalse(guest.can_view_book(book_id, "download"))

    def test_cookie_fallback_when_current_user_unresolved(self):
        handler = self._handler(None, cookie_uid=self.bob.id)
        self.assertEqual(handler._current_viewer_user_id(), self.bob.id)


class TestCookieFlags(unittest.TestCase):
    def test_mark_invited_sets_httponly_samesite(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.set_secure_cookie = mock.Mock()
        handler.mark_invited()
        args, kwargs = handler.set_secure_cookie.call_args
        self.assertEqual(args[0], "invited")
        self.assertTrue(kwargs.get("httponly"))
        self.assertEqual(kwargs.get("samesite"), "Lax")

    def test_share_grant_cookie_sets_httponly_samesite(self):
        class _CookieHandler:
            def __init__(self):
                self.cookies = {}
                self.kwargs = None

            def get_secure_cookie(self, key):
                return self.cookies.get(key)

            def set_secure_cookie(self, key, val, **kwargs):
                self.cookies[key] = val
                self.kwargs = kwargs

        share = types.SimpleNamespace(
            id=7, token="tok", password="", status="active", is_expired=lambda: False
        )
        handler = _CookieHandler()
        BookShareService.issue_grant(handler, share)
        self.assertTrue(handler.kwargs.get("httponly"))
        self.assertEqual(handler.kwargs.get("samesite"), "Lax")
        grants = json.loads(handler.cookies[GRANT_COOKIE])
        self.assertIn("7", grants)


class FakeRequest:
    def __init__(self, body=b"{}"):
        self.body = body
        self.headers = {}
        self.remote_ip = "127.0.0.1"
        self.cookies = {}


class TestAdminOwnerModeCookies(unittest.TestCase):
    def test_all_cookies_set_httponly_and_samesite_lax(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine, tables=[Reader.__table__])
        session = sessionmaker(bind=engine)()
        self.addCleanup(session.close)
        admin = Reader(username="admin", active=True, permission="", admin=True)
        admin.set_secure_password("secret123")
        target = Reader(username="bob", active=True, permission="")
        target.set_secure_password("secret123")
        session.add_all([admin, target])
        session.commit()

        handler = AdminOwnerMode.__new__(AdminOwnerMode)
        handler.request = FakeRequest()
        handler.sqlite_session = session
        handler.current_user = admin
        handler.set_secure_cookie = mock.Mock()
        handler.redirect = mock.Mock()
        handler.is_admin = lambda: True
        handler.get_argument = (
            lambda name, default=None, strip=True: str(target.id)
            if name == "user_id"
            else default
        )

        _unwrap(AdminOwnerMode.get, 1)(handler)

        calls = {call.args[0]: call for call in handler.set_secure_cookie.call_args_list}
        self.assertEqual(
            set(calls),
            {"admin_id", "admin_auth_version", "user_id", "auth_version", "lt"},
        )
        for name, call in calls.items():
            self.assertTrue(call.kwargs.get("httponly"), name)
            self.assertEqual(call.kwargs.get("samesite"), "Lax", name)
            self.assertIsInstance(call.args[1], str, name)
        handler.redirect.assert_called_once_with("/", 302)


if __name__ == "__main__":
    unittest.main()
