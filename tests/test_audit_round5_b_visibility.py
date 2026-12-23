#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-5 audit B: 分类/标签/作者搜索按私藏可见性过滤回归。"""

import asyncio
import json
import sqlite3
import types
import unittest
import uuid
from unittest import mock

from webserver.constants import CALIBRE_COLUMN_CATEGORY
from webserver.handlers.book import AuthorSearch, BookCategories, TagSearch


class _SearchFixture(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript(
            """
            CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, value TEXT);
            CREATE TABLE books_custom_column_1_link (book INTEGER, value INTEGER);
            INSERT INTO custom_column_1 (id, value) VALUES (1, '科幻'), (2, '秘密分类');
            INSERT INTO books_custom_column_1_link (book, value) VALUES (1, 1), (2, 1), (3, 2);

            CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE books_tags_link (book INTEGER, tag INTEGER);
            INSERT INTO tags (id, name) VALUES (1, '公开标签'), (2, '秘密标签'), (3, '混合标签');
            INSERT INTO books_tags_link (book, tag) VALUES
                (1, 1), (2, 1), (3, 2), (1, 3), (3, 3);

            CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE books_authors_link (book INTEGER, author INTEGER);
            INSERT INTO authors (id, name) VALUES (1, 'Alice'), (2, 'Bob'), (3, 'Carol');
            INSERT INTO books_authors_link (book, author) VALUES
                (1, 1), (2, 1), (3, 2), (1, 3), (3, 3);
            """
        )
        self.version = uuid.uuid4().hex

    def _handler(self, hidden_ids, args=None):
        hidden_ids = list(hidden_ids or [])
        handler = types.SimpleNamespace()
        handler.calibre_db = types.SimpleNamespace(
            field_metadata={CALIBRE_COLUMN_CATEGORY: {"colnum": 1, "is_custom": True}}
        )
        handler.calibre_db_cache = types.SimpleNamespace(all_book_ids=lambda: [1, 2, 3])
        handler._existing_invisible_private_book_ids = lambda: set(hidden_ids)
        handler.library_version = lambda: self.version
        handler.current_user = None
        handler.request = types.SimpleNamespace(headers={}, method="GET")
        handler.write = mock.Mock()
        handler.finish = mock.Mock()
        handler.set_header = mock.Mock()
        handler.set_cors_headers = lambda: None
        values = dict(args or {})
        handler.get_argument = lambda name, default="": values.get(name, default)
        handler.get_arguments = lambda name: []

        async def run_sql(sql, params=None):
            cursor = self.conn.execute(sql, params or ())
            return cursor.fetchall()

        handler.run_calibre_sql = run_sql
        return handler

    @staticmethod
    def _invoke(handler, method):
        asyncio.run(method(handler))
        return handler.write.call_args[0][0]


class TestBookCategoriesVisibility(_SearchFixture):
    def test_hidden_private_books_excluded_from_counts_and_simple_list(self):
        handler = self._handler([3])
        rsp = self._invoke(handler, BookCategories.get)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["categories"], [{"name": "科幻", "count": 2}])

        simple_handler = self._handler([3], {"simple": "1"})
        rsp = self._invoke(simple_handler, BookCategories.get)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual([c["name"] for c in rsp["categories"]], ["科幻"])

    def test_admin_unfiltered_sees_all_and_cache_does_not_leak(self):
        admin_handler = self._handler([])
        rsp = self._invoke(admin_handler, BookCategories.get)
        self.assertEqual(
            {c["name"]: c["count"] for c in rsp["categories"]},
            {"科幻": 2, "秘密分类": 1},
        )
        # 相同 library_version 下不同可见性集合不能命中上一个用户的缓存
        hidden_handler = self._handler([1, 2])
        rsp_hidden = self._invoke(hidden_handler, BookCategories.get)
        self.assertEqual(rsp_hidden["categories"], [{"name": "秘密分类", "count": 1}])

    def test_visibility_failure_fails_closed(self):
        handler = self._handler([])
        handler._existing_invisible_private_book_ids = mock.Mock(side_effect=RuntimeError("db down"))
        rsp = self._invoke(handler, BookCategories.get)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["categories"], [])


class TestTagAndAuthorVisibility(_SearchFixture):
    def test_tag_search_excludes_hidden_only_tags_and_counts_hidden_books(self):
        handler = self._handler([3], {"q": "", "limit": "20"})
        rsp = self._invoke(handler, TagSearch.get)
        self.assertEqual(rsp["err"], "ok")
        by_name = {t["name"]: t["count"] for t in rsp["tags"]}
        self.assertEqual(by_name, {"公开标签": 2, "混合标签": 1})
        self.assertNotIn("秘密标签", by_name)

        admin_handler = self._handler([], {"q": "", "limit": "20"})
        rsp_all = self._invoke(admin_handler, TagSearch.get)
        by_name_all = {t["name"]: t["count"] for t in rsp_all["tags"]}
        self.assertEqual(by_name_all, {"公开标签": 2, "混合标签": 2, "秘密标签": 1})

    def test_author_search_excludes_hidden_only_authors_and_counts(self):
        handler = self._handler([3], {"q": "", "limit": "100"})
        rsp = self._invoke(handler, AuthorSearch.get)
        self.assertEqual(rsp["err"], "ok")
        by_name = {a["name"]: a["count"] for a in rsp["authors"]}
        self.assertEqual(by_name, {"Alice": 2, "Carol": 1})
        self.assertNotIn("Bob", by_name)

        admin_handler = self._handler([], {"q": "B", "limit": "100"})
        rsp_bob = self._invoke(admin_handler, AuthorSearch.get)
        self.assertEqual({a["name"]: a["count"] for a in rsp_bob["authors"]}, {"Bob": 1})

    def test_hide_all_visibility_sentinel_returns_empty(self):
        class HideAll(frozenset):
            HIDE_ALL = True

            def __contains__(self, item):
                return True

        for method, key in ((TagSearch.get, "tags"), (AuthorSearch.get, "authors")):
            handler = self._handler([])
            handler._existing_invisible_private_book_ids = lambda: HideAll()
            rsp = self._invoke(handler, method)
            self.assertEqual(rsp, {"err": "ok", key: []})

    def test_invalid_limit_returns_params_invalid_and_negative_is_clamped(self):
        for method, key in ((TagSearch.get, "tags"), (AuthorSearch.get, "authors")):
            handler = self._handler([], {"q": "", "limit": "abc"})
            rsp = self._invoke(handler, method)
            self.assertEqual(rsp["err"], "params.invalid")
            self.assertNotIn("traceback", json.dumps(rsp).lower())

            handler = self._handler([], {"q": "", "limit": "-1"})
            rsp = self._invoke(handler, method)
            self.assertEqual(rsp, {"err": "ok", key: []})


if __name__ == "__main__":
    unittest.main()
