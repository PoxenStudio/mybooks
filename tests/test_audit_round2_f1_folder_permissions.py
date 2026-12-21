#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-2 security fixes: folder writer permissions (can_edit + owner/admin)."""

import json
import threading
import types
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver import models
from webserver.constants import CALIBRE_COLUMN_FOLDER
from webserver.handlers.folder import BookFolder, BookFolderBatch, FolderRename
from webserver.models import Item, Reader


def _unwrap(func, levels=1):
    for _ in range(levels):
        func = func.__closure__[0].cell_contents
    return func


def _new_session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine, tables=[Reader.__table__, Item.__table__])
    return sessionmaker(bind=engine)()


def _add_reader(session, reader_id, username, admin=False, can_edit=True):
    reader = Reader()
    reader.id = reader_id
    reader.username = username
    reader.password = "x"
    reader.salt = "s"
    reader.admin = admin
    reader.active = True
    reader.permission = "" if can_edit else "E"
    session.add(reader)
    return reader


def _add_item(session, book_id, collector_id, sole):
    item = Item()
    item.book_id = book_id
    item.collector_id = collector_id
    item.sole = sole
    session.add(item)


def _populate_items(session):
    alice = _add_reader(session, 2, "alice")
    bob = _add_reader(session, 3, "bob")
    admin = _add_reader(session, 1, "admin", admin=True)
    _add_item(session, 1, 2, False)
    _add_item(session, 2, 3, True)
    _add_item(session, 3, 2, True)
    _add_item(session, 4, None, True)
    session.commit()
    return admin, alice, bob


class _FakeField:
    def __init__(self, table):
        self.table = table


class _FakeFolderCache:
    def __init__(self):
        table = types.SimpleNamespace(
            id_map={1: "Shared", 2: "Secret"},
            col_book_map={1: {1, 3}, 2: {2, 4}},
        )
        self.fields = {CALIBRE_COLUMN_FOLDER: _FakeField(table)}
        self.updated = []

    def all_book_ids(self):
        return [1, 2, 3, 4]

    def set_field(self, field, values):
        self.updated.append((field, values))


def _make_folder_handler(cls, session, uid, viewer, admin=False, cache=None):
    handler = cls.__new__(cls)
    handler.sqlite_session = session
    handler.current_user = viewer
    handler.admin_user = viewer if admin else None
    handler.user_id = lambda: uid
    handler.db_lock = threading.RLock()
    handler.calibre_db_cache = cache if cache is not None else _FakeFolderCache()
    handler.request = types.SimpleNamespace(body=b"{}")
    handler.get_book = lambda book_id, raise_exception=False: {"id": book_id}
    return handler


class TestFolderWritePermissions(unittest.TestCase):
    def setUp(self):
        self.session = _new_session()
        self.admin, self.alice, self.bob = _populate_items(self.session)
        self.cache = _FakeFolderCache()

    def tearDown(self):
        self.session.close()

    def test_book_folder_requires_can_edit_owner_or_admin(self):
        post = _unwrap(BookFolder.post, 2)
        no_edit = _add_reader(self.session, 5, "noedit", can_edit=False)
        self.session.commit()
        handler = _make_folder_handler(BookFolder, self.session, 5, no_edit, cache=self.cache)
        handler.request.body = json.dumps({"folder": "New"}).encode()
        self.assertEqual(post(handler, "1")["err"], "user.no_permission")

        # admin without can_edit must also be denied
        admin_no_edit = _add_reader(self.session, 6, "admin2", admin=True, can_edit=False)
        self.session.commit()
        handler = _make_folder_handler(
            BookFolder, self.session, 6, admin_no_edit, admin=True, cache=self.cache
        )
        handler.request.body = json.dumps({"folder": "New"}).encode()
        self.assertEqual(post(handler, "1")["err"], "user.no_permission")

        # owner with can_edit allowed
        handler = _make_folder_handler(BookFolder, self.session, 2, self.alice, cache=self.cache)
        handler.request.body = json.dumps({"folder": "New"}).encode()
        result = post(handler, "1")
        self.assertEqual(result["err"], "ok")
        self.assertTrue(self.cache.updated)

        # non-owner with can_edit denied
        handler = _make_folder_handler(BookFolder, self.session, 3, self.bob, cache=self.cache)
        handler.request.body = json.dumps({"folder": "New"}).encode()
        self.assertEqual(post(handler, "1")["err"], "user.no_permission")

    def test_batch_and_rename_require_can_edit(self):
        batch = _unwrap(BookFolderBatch.post, 2)
        admin_no_edit = _add_reader(self.session, 6, "admin2", admin=True, can_edit=False)
        self.session.commit()
        handler = _make_folder_handler(
            BookFolderBatch, self.session, 6, admin_no_edit, admin=True, cache=self.cache
        )
        handler.request.body = json.dumps({"ids": [1, 2], "folder": "New"}).encode()
        self.assertEqual(batch(handler)["err"], "user.no_permission")

        handler = _make_folder_handler(
            BookFolderBatch, self.session, 1, self.admin, admin=True, cache=self.cache
        )
        handler.request.body = json.dumps({"ids": [1, 2], "folder": "New"}).encode()
        self.assertEqual(batch(handler)["err"], "ok")

        rename = _unwrap(FolderRename.post, 2)
        handler = _make_folder_handler(
            FolderRename, self.session, 6, admin_no_edit, admin=True, cache=self.cache
        )
        self.assertEqual(rename(handler)["err"], "user.no_permission")


if __name__ == "__main__":
    unittest.main()
