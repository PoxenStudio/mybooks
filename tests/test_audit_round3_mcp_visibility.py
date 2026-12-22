#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""第三轮审计：MCP token 用户的私藏（sole）可见性与元数据更新/下载/上传路径。"""

import asyncio
import base64
import copy
import datetime
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver import models
from webserver.mcp import mcp_service as mcp_module
from webserver.mcp.mcp_service import MCPService
from webserver.models import Item, Reader


class FakeMI:
    def __init__(self, title="T", authors=None, comments=None, tags=None):
        self.title = title
        self.authors = list(authors or ["A"])
        self.author_sort = ""
        self.comments = comments
        self.tags = list(tags or [])

    def set(self, key, val):
        setattr(self, key, val)


class FakeCalibreDB:
    def __init__(self, metadata=None, books=None):
        self.metadata = dict(metadata or {})
        self.books = dict(books or {})
        self.sort_calls = []
        self.set_metadata_calls = []
        self.add_format_calls = []

    def sort(self, **kwargs):
        self.sort_calls.append(kwargs)

    def get_metadata(self, bid, index_is_id=True, get_cover=False):
        return self.metadata.get(int(bid))

    def set_metadata(self, bid, mi, force_changes=False):
        self.set_metadata_calls.append((bid, mi, force_changes))

    def add_format(self, *args, **kwargs):
        self.add_format_calls.append((args, kwargs))

    def books_with_same_title(self, mi):
        return []

    def count(self):
        return len(self.books)

    def all_authors(self):
        authors = []
        for book in self.books.values():
            for author in book.get("authors") or []:
                if author not in authors:
                    authors.append(author)
        return authors


class FakeCache:
    def __init__(self, ids=None):
        self.ids = list(ids or [])
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return list(self.ids)

    def all_book_ids(self):
        return list(self.ids)


class FakeBaseHandler:
    def __init__(self, session, books, metadata=None, ids=None):
        self.sqlite_session = session
        self.books = dict(books)
        self.calibre_db = FakeCalibreDB(metadata=metadata, books=self.books)
        self.calibre_db_cache = FakeCache(ids=ids if ids is not None else list(books))
        self.cdn_url = ""
        self.get_book_calls = []
        self.get_books_calls = []
        self.save_meta_calls = []

    def get_book(self, book_id, fully=False, raise_exception=True, check_visibility=True):
        try:
            bid = int(book_id)
        except (TypeError, ValueError):
            if raise_exception:
                raise
            return None
        self.get_book_calls.append((bid, check_visibility))
        book = self.books.get(bid)
        return copy.deepcopy(book) if book is not None else None

    def get_books(self, ids=None, check_visibility=True, **kwargs):
        ids = list(ids or [])
        self.get_books_calls.append((ids, check_visibility))
        return [copy.deepcopy(self.books[i]) for i in ids if i in self.books]

    def is_book_owner(self, book_id, user_id):
        return (
            self.sqlite_session.query(Item)
            .filter(Item.book_id == int(book_id), Item.collector_id == int(user_id))
            .first()
            is not None
        )

    def save_book_meta(self, book_id, fmt=None, check_visibility=True):
        self.save_meta_calls.append((book_id, fmt, check_visibility))
        return {"err": "ok", "msg": "saved"}


def make_book(bid, title, **extra):
    data = {
        "id": bid,
        "title": title,
        "rating": 0,
        "authors": ["Author"],
        "tags": [],
        "publisher": "",
        "comments": "",
        "languages": "Chinese",
        "isbn": "",
        "last_modified": datetime.datetime(2026, 1, 1, 12, 0, 0),
    }
    data.update(extra)
    return data


def make_books():
    return {
        1: make_book(1, "Public Book"),
        2: make_book(2, "Owner Secret", fmt_epub="/nonexistent/owner-secret.epub"),
        3: make_book(3, "Null Secret"),
        4: make_book(4, "Other Secret"),
        5: make_book(5, "Open Book"),
    }


@contextmanager
def fake_calibre_metadata(meta=None):
    modules = {}
    for name in (
        "calibre",
        "calibre.ebooks",
        "calibre.ebooks.metadata",
        "calibre.ebooks.metadata.meta",
    ):
        modules[name] = types.ModuleType(name)
    modules["calibre.ebooks.metadata.meta"].get_metadata = mock.Mock(
        return_value=meta or FakeMI()
    )
    with mock.patch.dict(sys.modules, modules):
        yield


def parse_result(content_list):
    return json.loads(content_list[0].text)


class _MCPVisibilityTestCase(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)()
        self.addCleanup(self.session.close)

        self.admin = Reader(username="admin", active=True, permission="", admin=True)
        self.owner = Reader(username="owner", active=True, permission="", admin=False)
        self.other = Reader(username="other", active=True, permission="", admin=False)
        self.noedit = Reader(username="noedit", active=True, permission="E", admin=False)
        self.session.add_all([self.admin, self.owner, self.other, self.noedit])
        self.session.commit()

        rows = (
            (1, self.owner.id, False),
            (2, self.owner.id, True),
            (3, None, True),
            (4, self.other.id, True),
        )
        for book_id, collector_id, sole in rows:
            item = Item()
            item.book_id = book_id
            item.collector_id = collector_id
            item.sole = sole
            self.session.add(item)
        self.session.commit()

    def make_handler(self, books=None, metadata=None, ids=None):
        return FakeBaseHandler(
            self.session,
            books if books is not None else make_books(),
            metadata=metadata,
            ids=ids,
        )

    def make_service(self, handler, user):
        svc = MCPService.__new__(MCPService)
        svc.token = None
        svc.need_login = False
        svc.base_handler = handler
        svc.authenticated_tokens = {}
        user_info = {"user_id": user.id, "username": user.username}
        svc._validate_token = lambda token: user_info
        return svc, user_info


class TestMCPVisibilityHelpers(_MCPVisibilityTestCase):
    def test_missing_session_fails_closed_for_non_admin(self):
        svc = MCPService.__new__(MCPService)
        svc.base_handler = types.SimpleNamespace(sqlite_session=None)
        self.assertFalse(svc._user_can_view_book(1, self.other))
        self.assertTrue(svc._user_can_view_book(1, self.admin))
        self.assertIsNone(svc._fetch_book_for_mcp_user(1, None))

    def test_expired_unknown_book_and_null_collector(self):
        handler = self.make_handler()
        svc, _ = self.make_service(handler, self.other)
        self.assertFalse(svc._user_can_view_book(3, self.other))  # NULL collector
        self.assertFalse(svc._user_can_view_book(2, self.other))
        self.assertTrue(svc._user_can_view_book(4, self.other))
        self.assertTrue(svc._user_can_view_book(5, self.other))
        self.assertTrue(svc._user_can_view_book(3, self.admin))
        self.assertFalse(svc._user_can_view_book(None, self.other))
        self.assertFalse(svc._user_can_view_book("bad", self.other))

    def test_helper_passes_check_visibility_false(self):
        handler = self.make_handler()
        svc, _ = self.make_service(handler, self.owner)
        book = svc._fetch_book_for_mcp_user(2, self.owner)
        self.assertEqual(book["id"], 2)
        self.assertEqual(handler.get_book_calls[-1], (2, False))


class TestMCPListVisibility(_MCPVisibilityTestCase):
    def _list_ids(self, user):
        handler = self.make_handler(ids=[1, 2, 3, 4, 5])
        svc, _ = self.make_service(handler, user)
        rsp = parse_result(asyncio.run(svc.get_books({"token": "tk"})))
        return [b["id"] for b in rsp], handler

    def test_owner_sees_own_sole_but_not_other_or_null(self):
        ids, handler = self._list_ids(self.owner)
        self.assertEqual(set(ids), {1, 2, 5})
        self.assertEqual(handler.get_books_calls[-1][1], False)

    def test_other_sees_own_sole_but_not_owner_or_null(self):
        ids, _ = self._list_ids(self.other)
        self.assertEqual(set(ids), {1, 4, 5})

    def test_admin_sees_all_sole_books(self):
        ids, _ = self._list_ids(self.admin)
        self.assertEqual(set(ids), {1, 2, 3, 4, 5})

    def test_hidden_books_are_filtered_before_pagination(self):
        books = {book_id: make_book(book_id, "Visible %d" % book_id) for book_id in range(1, 16)}
        for book_id in (200, 201, 202):
            books[book_id] = make_book(book_id, "Hidden %d" % book_id)
            item = Item()
            item.book_id = book_id
            item.collector_id = self.owner.id
            item.sole = True
            self.session.add(item)
        self.session.commit()
        handler = self.make_handler(books=books, ids=list(books))
        svc, _ = self.make_service(handler, self.other)

        page1 = parse_result(asyncio.run(svc.get_books({"token": "tk", "page": 1, "page_size": 10})))
        self.assertEqual([b["id"] for b in page1], list(range(15, 5, -1)))
        page2 = parse_result(asyncio.run(svc.get_books({"token": "tk", "page": 2, "page_size": 10})))
        self.assertEqual([b["id"] for b in page2], [5, 4, 1])
        self.assertNotIn("Hidden", json.dumps(page1) + json.dumps(page2))


class TestMCPBooksCountVisibility(_MCPVisibilityTestCase):
    def _count(self, user):
        books = {
            1: make_book(1, "Public", authors=["Alice"]),
            2: make_book(2, "Owner", authors=["Bob"]),
            3: make_book(3, "Null", authors=["Null"]),
            4: make_book(4, "Other", authors=["Other"]),
            5: make_book(5, "Open", authors=["Carol"]),
        }
        handler = self.make_handler(books=books, ids=[1, 2, 3, 4, 5])
        svc, _ = self.make_service(handler, user)
        rsp = parse_result(asyncio.run(svc.get_books_count({"token": "tk"})))
        return rsp["data"]

    def test_owner_other_and_admin_counts_respect_visibility(self):
        self.assertEqual(self._count(self.owner), {"books": 3, "authors": 3})
        self.assertEqual(self._count(self.other), {"books": 3, "authors": 3})
        self.assertEqual(self._count(self.admin), {"books": 5, "authors": 5})

    def test_author_count_uses_bulk_sql_query_when_backend_available(self):
        import sqlite3

        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE books_authors_link (book INTEGER, author INTEGER)")
        conn.executemany(
            "INSERT INTO books_authors_link VALUES (?, ?)",
            [(1, 1), (2, 2), (3, 1), (4, 3), (5, 4)],
        )
        conn.commit()

        class WrappedConn:
            def get(self, sql, params=None):
                return conn.execute(sql, params or ()).fetchall()

        handler = self.make_handler()
        handler.calibre_db_cache.backend = types.SimpleNamespace(conn=WrappedConn())
        svc, _ = self.make_service(handler, self.other)
        rsp = parse_result(asyncio.run(svc.get_books_count({"token": "tk"})))
        # other 可见 {1,4,5}，作者 id {1,3,4} -> 3 人
        self.assertEqual(rsp["data"], {"books": 3, "authors": 3})


class TestMCPDownloadVisibility(_MCPVisibilityTestCase):
    def _download(self, user, book_id=2):
        handler = self.make_handler()
        svc, _ = self.make_service(handler, user)
        rsp = parse_result(
            asyncio.run(svc.download_book({"token": "tk", "book_id": book_id}))
        )
        return rsp, handler

    def test_other_cannot_download_owner_sole_book_without_title_leak(self):
        rsp, handler = self._download(self.other, 2)
        self.assertEqual(rsp["status"], "error")
        self.assertIn("Book not found", rsp["message"])
        self.assertNotIn("Owner Secret", json.dumps(rsp))
        self.assertEqual(handler.get_book_calls[-1], (2, False))

    def test_owner_and_admin_can_reach_owner_sole_book(self):
        for user in (self.owner, self.admin):
            with self.subTest(user=user.username):
                rsp, _ = self._download(user, 2)
                self.assertEqual(rsp["status"], "error")
                self.assertIn("Book file not found", rsp["message"])

    def test_null_collector_sole_hidden_from_non_admin(self):
        for user in (self.other, self.owner):
            with self.subTest(user=user.username):
                rsp, _ = self._download(user, 3)
                self.assertIn("Book not found", rsp["message"])
        rsp, _ = self._download(self.admin, 3)
        self.assertIn("No downloadable format", rsp["message"])


class TestMCPUpdateVisibility(_MCPVisibilityTestCase):
    def _update(self, user, book_id, **extra):
        metadata = {
            1: FakeMI("Public Book"),
            2: FakeMI("Owner Secret"),
        }
        handler = self.make_handler(metadata=metadata)
        svc, _ = self.make_service(handler, user)
        args = {"token": "tk", "book_id": book_id, "title": "Updated"}
        args.update(extra)
        rsp = parse_result(asyncio.run(svc.update_book_info(args)))
        return rsp, handler

    def test_other_cannot_update_owner_sole_or_learn_title(self):
        rsp, handler = self._update(self.other, 2)
        self.assertEqual(rsp["status"], "error")
        self.assertIn("Book not found", rsp["message"])
        self.assertNotIn("Owner Secret", json.dumps(rsp))
        self.assertEqual(handler.calibre_db.set_metadata_calls, [])

    def test_owner_and_admin_can_update_owner_sole_book(self):
        for user in (self.owner, self.admin):
            with self.subTest(user=user.username):
                rsp, handler = self._update(user, 2)
                self.assertEqual(rsp["status"], "success")
                self.assertEqual(handler.calibre_db.metadata[2].title, "Updated")
                self.assertEqual(len(handler.calibre_db.set_metadata_calls), 1)

    def test_visible_non_owned_book_denied_without_title(self):
        rsp, handler = self._update(self.other, 1)
        self.assertEqual(rsp["status"], "error")
        self.assertIn("Permission denied", rsp["message"])
        self.assertNotIn("Public Book", json.dumps(rsp))
        self.assertEqual(handler.calibre_db.set_metadata_calls, [])

    def test_user_without_can_edit_denied(self):
        rsp, handler = self._update(self.noedit, 1)
        self.assertEqual(rsp["status"], "error")
        self.assertIn("cannot edit", rsp["message"])
        self.assertEqual(handler.calibre_db.set_metadata_calls, [])


class TestMCPAutoFillVisibility(_MCPVisibilityTestCase):
    def test_title_listing_filters_hidden_sole_books(self):
        handler = self.make_handler(ids=[1, 2, 4])
        svc, _ = self.make_service(handler, self.other)
        rsp = parse_result(
            asyncio.run(svc.auto_fill_book_info({"token": "tk", "title": "Same"}))
        )
        self.assertEqual(rsp["status"], "multiple_found")
        self.assertEqual([b["id"] for b in rsp["books"]], [1, 4])
        self.assertEqual(rsp["total"], 2)
        self.assertNotIn("Owner Secret", json.dumps(rsp))
        self.assertIn("Other Secret", json.dumps(rsp))
        self.assertEqual(handler.get_book_calls[-1][1], False)

    def test_title_single_hidden_only_returns_not_found(self):
        handler = self.make_handler(ids=[2])
        svc, _ = self.make_service(handler, self.other)
        rsp = parse_result(
            asyncio.run(svc.auto_fill_book_info({"token": "tk", "title": "Query"}))
        )
        self.assertEqual(rsp["status"], "error")
        self.assertIn("No books found", rsp["message"])
        self.assertNotIn("Owner Secret", json.dumps(rsp))

    def test_autofill_loop_does_not_return_hidden_or_unauthorized_titles(self):
        handler = self.make_handler()
        svc, _ = self.make_service(handler, self.other)
        with mock.patch.object(mcp_module, "AutoFillService") as autofill_cls:
            rsp = parse_result(
                asyncio.run(
                    svc.auto_fill_book_info({"token": "tk", "book_ids": [1, 2]})
                )
            )
        autofill_cls.assert_called_once()
        by_id = {r["book_id"]: r for r in rsp["results"]}
        self.assertEqual(by_id[2]["status"], "error")
        self.assertIn("Book not found", by_id[2]["message"])
        self.assertNotIn("title", by_id[2])
        self.assertEqual(by_id[1]["status"], "error")
        self.assertIn("Permission denied", by_id[1]["message"])
        self.assertNotIn("title", by_id[1])
        payload = json.dumps(rsp)
        self.assertNotIn("Owner Secret", payload)
        self.assertNotIn("Public Book", payload)


class TestMCPUploadVisibility(_MCPVisibilityTestCase):
    def _upload(self, user, filename, book_id):
        guest_upload_patch = mock.patch(
            "webserver.services.book_access_service.BookAccessService.guest_upload_allowed",
            return_value=False,
        )
        with tempfile.TemporaryDirectory() as upload_dir, \
                mock.patch.dict(mcp_module.CONF, {"upload_path": upload_dir}), \
                fake_calibre_metadata(), guest_upload_patch:
            handler = self.make_handler()
            svc, _ = self.make_service(handler, user)
            args = {
                "token": "tk",
                "filename": filename,
                "file_content": base64.b64encode(b"ebook-bytes").decode("ascii"),
                "book_id": book_id,
            }
            rsp = parse_result(asyncio.run(svc.upload_book(args)))
            return rsp, handler, os.listdir(upload_dir)

    def test_other_cannot_target_owner_sole_book(self):
        rsp, handler, remaining = self._upload(self.other, "new.pdf", 2)
        self.assertEqual(rsp["status"], "error")
        self.assertIn("Book not found", rsp["message"])
        self.assertNotIn("Owner Secret", json.dumps(rsp))
        self.assertEqual(remaining, [])
        self.assertEqual(handler.calibre_db.add_format_calls, [])

    def test_other_cannot_target_visible_non_owned_book(self):
        rsp, handler, remaining = self._upload(self.other, "new.pdf", 1)
        self.assertEqual(rsp["status"], "error")
        self.assertIn("Permission denied", rsp["message"])
        self.assertNotIn("Public Book", json.dumps(rsp))
        self.assertEqual(remaining, [])
        self.assertEqual(handler.calibre_db.add_format_calls, [])

    def test_owner_can_add_format_to_own_sole_book(self):
        rsp, handler, remaining = self._upload(self.owner, "new.pdf", 2)
        self.assertEqual(rsp["status"], "success")
        self.assertEqual(len(handler.calibre_db.add_format_calls), 1)
        self.assertEqual(handler.calibre_db.add_format_calls[0][0][0:2], (2, "PDF"))
        self.assertEqual(remaining, [])
        self.assertEqual(len(handler.save_meta_calls), 1)
        self.assertEqual(handler.save_meta_calls[0], (2, "pdf", False))

    def test_add_format_helper_hides_other_sole_book(self):
        handler = self.make_handler()
        svc, user_info = self.make_service(handler, self.other)
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = os.path.join(tmp_dir, "x.pdf")
            with open(tmp_path, "wb") as fp:
                fp.write(b"pdf")
            rsp = parse_result(
                asyncio.run(
                    svc._add_format_to_existing_book(2, tmp_path, "pdf", user_info)
                )
            )
        self.assertEqual(rsp["status"], "error")
        self.assertIn("Book not found", rsp["message"])
        self.assertNotIn("Owner Secret", json.dumps(rsp))
        self.assertEqual(handler.calibre_db.add_format_calls, [])


class TestMCPReadingRangeVisibility(_MCPVisibilityTestCase):
    def _range_service(self, user, allowed_ids):
        handler = self.make_handler()
        handler.is_book_in_reading_range = (
            lambda book, u: int(book["id"]) in allowed_ids
        )
        svc, _ = self.make_service(handler, user)
        return svc, handler

    def test_get_books_and_fetch_apply_token_user_read_range(self):
        with mock.patch.dict(mcp_module.CONF, {"ALLOW_READ_RANGE_SETTING": True}):
            svc, handler = self._range_service(self.owner, {1, 5})

            rsp = parse_result(asyncio.run(svc.get_books({"token": "tk"})))
            self.assertEqual([b["id"] for b in rsp], [5, 1])

            self.assertIsNone(svc._fetch_book_for_mcp_user(2, self.owner))
            self.assertIsNotNone(svc._fetch_book_for_mcp_user(1, self.owner))

            download = parse_result(
                asyncio.run(svc.download_book({"token": "tk", "book_id": 2}))
            )
            self.assertIn("Book not found", download["message"])

            count = parse_result(
                asyncio.run(svc.get_books_count({"token": "tk"}))
            )
            self.assertEqual(count["data"], {"books": 2, "authors": 1})

            titles = parse_result(
                asyncio.run(svc.auto_fill_book_info({"token": "tk", "title": "Same"}))
            )
            self.assertEqual(titles["status"], "multiple_found")
            self.assertEqual([b["id"] for b in titles["books"]], [1, 5])
            self.assertEqual(titles["total"], 2)


if __name__ == "__main__":
    unittest.main()
