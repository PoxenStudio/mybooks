#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-2 security fixes (F1): ImageHandler visibility for /get/cover,
/get/thumb_* and /get/opf (owner/admin/public/other/guest/shared)."""

import asyncio
import threading
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado import web

from webserver import models
from webserver.models import Item, Reader
from webserver.handlers.static_files import ImageHandler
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


def _viewer(reader_id, admin=False):
    return types.SimpleNamespace(id=reader_id, is_admin=lambda: admin)


class TestImageHandlerVisibility(unittest.TestCase):
    def setUp(self):
        ImageHandler._cover_paths.clear()
        self.session = _new_session()
        self.alice = _add_reader(self.session, 2, "alice")
        self.bob = _add_reader(self.session, 3, "bob")
        self.admin = _add_reader(self.session, 1, "admin", admin=True)
        _add_item(self.session, 1, 2, False)  # public
        _add_item(self.session, 2, 3, True)   # bob private
        _add_item(self.session, 3, 2, True)   # alice private
        _add_item(self.session, 4, None, True)  # owner-less stale private
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _handler(self, uid, viewer, admin=False, has_id=True):
        handler = ImageHandler.__new__(ImageHandler)
        handler.sqlite_session = self.session
        handler.current_user = viewer
        handler.admin_user = viewer if admin else None
        handler.user_id = lambda: uid
        handler.db_lock = threading.RLock()
        handler.calibre_db = types.SimpleNamespace(has_id=lambda book_id: has_id)
        handler.calls = []

        async def fake_cover(book_id, **kwargs):
            handler.calls.append(("cover", book_id))
            return b"cover"

        async def fake_opf(book_id):
            handler.calls.append(("opf", book_id))
            return b"opf"

        handler.get_cover_async = fake_cover
        handler.get_metadata_as_opf_async = fake_opf
        return handler

    def _get(self, handler, fmt, book_id):
        return asyncio.run(handler.get_data_async(fmt, book_id))

    def _assert_allowed(self, handler, fmt, book_id):
        self.assertIsNotNone(self._get(handler, fmt, book_id))

    def _assert_404(self, handler, fmt, book_id):
        with self.assertRaises(web.HTTPError) as ctx:
            self._get(handler, fmt, book_id)
        self.assertEqual(ctx.exception.status_code, 404)

    def _patched_shares(self, read=False, download=False, shared_ids=None, enabled=True):
        return [
            mock.patch.object(BookAccessService, "share_read_granted", return_value=read),
            mock.patch.object(BookAccessService, "share_download_granted", return_value=download),
            mock.patch.object(BookAccessService, "share_link_enabled", return_value=enabled),
            mock.patch.object(BookShareService, "shared_book_ids", return_value=set(shared_ids or ())),
        ]

    def test_owner_admin_public_allowed_other_guest_404(self):
        alice = self._handler(2, _viewer(2))
        patches = self._patched_shares()
        with patches[0], patches[1], patches[2], patches[3]:
            self._assert_allowed(alice, "cover", 1)
            self._assert_allowed(alice, "thumb_240_320", 1)
            self._assert_allowed(alice, "opf", 1)
            self._assert_allowed(alice, "cover", 3)  # own private
            self._assert_allowed(alice, "opf", 3)
            self._assert_404(alice, "cover", 2)      # other's private
            self._assert_404(alice, "thumb_240_320", 2)
            self._assert_404(alice, "opf", 2)
            self._assert_404(alice, "cover", 4)      # NULL collector stale private
            self._assert_404(alice, "opf", 4)

        admin = self._handler(1, _viewer(1, admin=True), admin=True)
        with patches[0], patches[1], patches[2], patches[3]:
            for book_id in (1, 2, 3, 4):
                self._assert_allowed(admin, "cover", book_id)
                self._assert_allowed(admin, "opf", book_id)

        guest = self._handler(None, None)
        with patches[0], patches[1], patches[2], patches[3]:
            self._assert_allowed(guest, "cover", 1)
            self._assert_allowed(guest, "thumb_120_200", 1)
            for book_id in (2, 3, 4):
                self._assert_404(guest, "cover", book_id)
                self._assert_404(guest, "opf", book_id)

    def test_shared_book_cover_visible_before_password_but_opf_needs_grant(self):
        guest = self._handler(None, None)
        patches = self._patched_shares(shared_ids={2})
        with patches[0], patches[1], patches[2], patches[3]:
            self._assert_allowed(guest, "cover", 2)
            self._assert_allowed(guest, "thumb_240_320", 2)
            self._assert_404(guest, "opf", 2)
            # a shared book does not make other private books visible
            self._assert_404(guest, "cover", 3)

        patches = self._patched_shares(read=True, shared_ids={2})
        with patches[0], patches[1], patches[2], patches[3]:
            self._assert_allowed(guest, "opf", 2)
            self._assert_allowed(guest, "cover", 2)

    def test_missing_book_returns_404(self):
        alice = self._handler(2, _viewer(2), has_id=False)
        patches = self._patched_shares()
        with patches[0], patches[1], patches[2], patches[3]:
            self._assert_404(alice, "cover", 1)


if __name__ == "__main__":
    unittest.main()
