#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""MCP 上传同名合并所有权过滤与候选乱序回归测试。"""

import asyncio
import base64
import json
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import models
from webserver.mcp import mcp_service as mcp_module
from webserver.mcp.mcp_service import MCPService
from webserver.models import Item, Reader


class FakeUser:
    def __init__(self, uid=2, admin=False, can_edit=True, can_upload=True, active=True):
        self.id = uid
        self.admin = admin
        self._can_edit = can_edit
        self._can_upload = can_upload
        self.active = active

    def is_admin(self):
        return self.admin

    def can_edit(self):
        return self._can_edit

    def can_upload(self):
        return self._can_upload

    def is_active(self):
        return self.active

    def is_guest(self):
        return False

    def can_login(self):
        return True


class _Query:
    def __init__(self, get_result=None, rows=None):
        self.get_result = get_result
        self.rows = list(rows or [])

    def get(self, ident):
        return self.get_result

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self.rows


class FakeSession:
    def __init__(self, user, item_rows=()):
        self.user = user
        self.item_rows = list(item_rows)

    def query(self, model):
        if model is Reader:
            return _Query(get_result=self.user)
        return _Query(rows=self.item_rows)

    def add(self, obj):
        pass

    def commit(self):
        pass


class HybridSession:
    """Reader 查询走 fake，其余走真实 SQLite ORM，用于验证过滤谓词。"""

    def __init__(self, session, user):
        self.session = session
        self.user = user

    def query(self, model):
        if model is Reader:
            return _Query(get_result=self.user)
        return self.session.query(model)

    def add(self, obj):
        self.session.add(obj)

    def commit(self):
        self.session.commit()


class FakeMI:
    def __init__(self, title="T", authors=None, comments=None, author_sort=""):
        self.title = title
        self.authors = list(authors or ["A"])
        self.author_sort = author_sort
        self.comments = comments


class FakeBookMeta:
    def __init__(self, bid, authors, formats, book_type=0):
        self.id = bid
        self.authors = authors
        self.formats = formats
        self.book_type = book_type

    def get(self, key, default=None):
        values = {
            "id": self.id,
            "authors": self.authors,
            mcp_module.CALIBRE_COLUMN_BOOK_TYPE: self.book_type,
        }
        return values.get(key, default)


class FakeDB:
    def __init__(self, books=None, metas=None):
        self.books = list(books or [])
        self.metas = dict(metas or {})
        self.import_calls = []
        self.add_format_calls = []

    def books_with_same_title(self, mi):
        return list(self.books)

    def get_metadata(self, bid, index_is_id=True):
        return self.metas[bid]

    def import_book(self, mi, fpaths):
        self.import_calls.append((mi, list(fpaths)))
        return 99

    def add_format(self, bid, fmt, fpath, copy):
        self.add_format_calls.append((bid, fmt, fpath, copy))


class FakeBaseHandler:
    def __init__(self, user, db=None, item_rows=()):
        self.sqlite_session = FakeSession(user, item_rows)
        self.calibre_db = db if db is not None else FakeDB()

    def is_book_owner(self, bid, uid):
        return False

    def increase_history_count(self, name):
        pass


@contextmanager
def fake_calibre_metadata(meta):
    modules = {}
    for name in (
        "calibre",
        "calibre.ebooks",
        "calibre.ebooks.metadata",
        "calibre.ebooks.metadata.meta",
    ):
        modules[name] = types.ModuleType(name)
    modules["calibre.ebooks.metadata.meta"].get_metadata = mock.Mock(return_value=meta)
    with mock.patch.dict(sys.modules, modules):
        yield


def make_service(base_handler, user_info=None):
    svc = MCPService.__new__(MCPService)
    svc.token = None
    svc.need_login = False
    svc.base_handler = base_handler
    svc.authenticated_tokens = {}
    if user_info is None:
        user_info = {"user_id": 2, "username": "u"}
    svc._validate_token = lambda token: user_info
    return svc


def parse_result(content_list):
    return json.loads(content_list[0].text)


class TestMCPUploadSameTitleMerge(unittest.TestCase):
    def setUp(self):
        conf_patch = mock.patch.dict(mcp_module.CONF, {"auto_fill_meta": False})
        conf_patch.start()
        self.addCleanup(conf_patch.stop)

    def _upload(self, user, db, item_rows=(), meta=None, filename="new.epub", session=None):
        with tempfile.TemporaryDirectory() as upload_dir:
            handler = FakeBaseHandler(user, db=db, item_rows=item_rows)
            if session is not None:
                handler.sqlite_session = HybridSession(session, user)
            svc = make_service(handler)
            args = {
                "token": "tk",
                "filename": filename,
                "file_content": base64.b64encode(b"epubdata").decode("ascii"),
            }
            guest_patch = mock.patch(
                "webserver.services.book_access_service.BookAccessService.guest_upload_allowed",
                return_value=False,
            )
            with mock.patch.dict(mcp_module.CONF, {"upload_path": upload_dir}), \
                    fake_calibre_metadata(meta or FakeMI(title="T", authors=["A"], author_sort="A")), \
                    guest_patch:
                result = parse_result(asyncio.run(svc.upload_book(args)))
        return result, db

    def test_reordered_candidates_do_not_reset_same_title_target(self):
        user = FakeUser(uid=2, admin=False, can_edit=True)
        # 作者不匹配的候选排在前面：旧实现会先锁定 6 并因 continue 不再重置
        metas = {
            5: FakeBookMeta(5, ["A"], ["PDF"]),
            6: FakeBookMeta(6, ["B"], ["PDF"]),
        }
        db = FakeDB(books=[6, 5], metas=metas)
        result, db = self._upload(user, db, item_rows=[(5,), (6,)])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["book_id"], 5)
        self.assertEqual(db.import_calls, [])
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 5)

    def test_foreign_candidate_not_merged_or_leaked(self):
        user = FakeUser(uid=2, admin=False, can_edit=True)
        metas = {5: FakeBookMeta(5, ["A"], ["EPUB"])}
        db = FakeDB(books=[5], metas=metas)
        result, db = self._upload(user, db, item_rows=[])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["book_id"], 99)
        self.assertEqual(len(db.import_calls), 1)
        self.assertEqual(db.add_format_calls, [])

    def test_can_edit_false_never_merges(self):
        user = FakeUser(uid=2, admin=False, can_edit=False)
        metas = {5: FakeBookMeta(5, ["A"], ["PDF"])}
        db = FakeDB(books=[5], metas=metas)
        result, db = self._upload(user, db, item_rows=[(5,)])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["book_id"], 99)
        self.assertEqual(db.add_format_calls, [])

    def test_admin_can_merge_any_candidate(self):
        user = FakeUser(uid=1, admin=True, can_edit=True)
        metas = {5: FakeBookMeta(5, ["A"], ["PDF"])}
        db = FakeDB(books=[5], metas=metas)
        result, db = self._upload(user, db, item_rows=[])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["book_id"], 5)
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 5)

    def test_foreign_candidate_filter_uses_real_orm(self):
        engine = create_engine("sqlite://")
        session = scoped_session(sessionmaker(bind=engine, autoflush=True, autocommit=False))
        self.addCleanup(session.remove)
        models.bind_session(session)
        models.Base.metadata.create_all(engine)
        for bid, uid in [(5, 2), (6, 3)]:
            item = Item()
            item.book_id = bid
            item.collector_id = uid
            session.add(item)
        session.commit()
        user = FakeUser(uid=2, admin=False, can_edit=True)
        metas = {6: FakeBookMeta(6, ["A"], ["EPUB"])}
        db = FakeDB(books=[6], metas=metas)
        result, db = self._upload(user, db, session=session)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["book_id"], 99)
        self.assertEqual(len(db.import_calls), 1)
        self.assertEqual(db.add_format_calls, [])


if __name__ == "__main__":
    unittest.main()
