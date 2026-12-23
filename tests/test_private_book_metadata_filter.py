#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""私藏（sole）书元数据过滤回归：标签/作者/分类目录计数与 Podcast 目录/单书。"""

import asyncio
import copy
import datetime
import os
import sqlite3
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado import web

from webserver import models
from webserver.base import modules as feature_modules
from webserver.handlers import podcast as podcast_module
from webserver.handlers.base import BaseHandler, _AllBooksHidden
from webserver.handlers.podcast import (
    PodcastAll,
    PodcastAudioFile,
    PodcastAuthor,
    PodcastBook,
    PodcastCategory,
    PodcastTag,
    PodcastTokenBook,
)
from webserver.mcp.mcp_service import MCPService
from webserver.models import Item, Reader
from webserver.podcast import podcast_provider as podcast_provider_module
from webserver.podcast.podcast_provider import PodcastProvider, _aggregate_cache


# ---------------------------------------------------------------------------
# BaseHandler 标签/作者/分类目录计数
# ---------------------------------------------------------------------------

class _SQLiteConn:
    def __init__(self, conn):
        self.conn = conn

    def get(self, sql, params=None):
        return self.conn.execute(sql, params or ()).fetchall()


def _new_handler_session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(
        engine, tables=[Reader.__table__, Item.__table__]
    )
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


def _make_handler(session, uid, viewer=None, admin=False):
    handler = BaseHandler.__new__(BaseHandler)
    handler.sqlite_session = session
    handler.current_user = viewer
    handler.admin_user = viewer if admin else None
    handler.user_id = lambda: uid if not admin else (getattr(viewer, "id", uid) if viewer else uid)
    handler.db_lock = threading.RLock()
    return handler


class _CalibreTables:
    """Small sqlite db mimicking calibre's category link tables."""

    def __init__(self, book_ids=(1, 2)):
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        cur = self.conn.cursor()
        for table in ("authors", "publishers", "series"):
            cur.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY, name TEXT)" % table)
        cur.execute("CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT)")
        cur.execute("CREATE TABLE books (id INTEGER PRIMARY KEY)")
        cur.execute("CREATE TABLE books_tags_link (book INTEGER, tag INTEGER)")
        cur.execute("CREATE TABLE books_authors_link (book INTEGER, author INTEGER)")
        cur.execute("CREATE TABLE books_publishers_link (book INTEGER, publisher INTEGER)")
        cur.execute("CREATE TABLE books_series_link (book INTEGER, series INTEGER)")
        for book_id in book_ids:
            cur.execute("INSERT INTO books (id) VALUES (?)", (book_id,))
        cur.executemany(
            "INSERT INTO tags (id, name) VALUES (?, ?)", [(1, "shared"), (2, "secret")]
        )
        cur.execute("INSERT INTO books_tags_link VALUES (1, 1)")
        cur.execute("INSERT INTO books_tags_link VALUES (2, 1)")
        cur.execute("INSERT INTO books_tags_link VALUES (2, 2)")
        cur.executemany(
            "INSERT INTO authors (id, name) VALUES (?, ?)", [(1, "Alice"), (2, "Bob")]
        )
        cur.execute("INSERT INTO books_authors_link VALUES (1, 1)")
        cur.execute("INSERT INTO books_authors_link VALUES (2, 1)")
        cur.execute("INSERT INTO books_authors_link VALUES (2, 2)")
        cur.executemany(
            "INSERT INTO publishers (id, name) VALUES (?, ?)", [(1, "Pub"), (2, "SecretPub")]
        )
        cur.execute("INSERT INTO books_publishers_link VALUES (1, 1)")
        cur.execute("INSERT INTO books_publishers_link VALUES (2, 1)")
        cur.execute("INSERT INTO books_publishers_link VALUES (2, 2)")
        cur.executemany(
            "INSERT INTO series (id, name) VALUES (?, ?)", [(1, "S1"), (2, "SecretSeries")]
        )
        cur.execute("INSERT INTO books_series_link VALUES (1, 1)")
        cur.execute("INSERT INTO books_series_link VALUES (2, 1)")
        cur.execute("INSERT INTO books_series_link VALUES (2, 2)")
        self.conn.commit()

    def close(self):
        self.conn.close()


class _FakeCalibreCache:
    def __init__(self, all_ids, conn=None, search_result=()):
        self._all_ids = set(all_ids)
        self.backend = types.SimpleNamespace(conn=conn, dbpath="/nonexistent/calibre.db")
        self.fields = {}
        self._search_result = list(search_result)

    def all_book_ids(self):
        return list(self._all_ids)

    def search(self, query):
        return list(self._search_result)


class TestCategoryDirectoryCountsVisibility(unittest.TestCase):
    def setUp(self):
        self.session = _new_handler_session()
        self.alice = _add_reader(self.session, 2, "alice")
        self.bob = _add_reader(self.session, 3, "bob")
        self.admin = _add_reader(self.session, 1, "admin", admin=True)
        _add_item(self.session, 1, 2, False)  # public
        _add_item(self.session, 2, 3, True)   # bob private
        _add_item(self.session, 3, 2, True)   # alice private
        _add_item(self.session, 4, None, True)  # stale/ownerless private row
        self.session.commit()
        BaseHandler._catalog_cache.clear()
        BaseHandler._query_fallback_cache.clear()

    def tearDown(self):
        self.session.close()

    def test_all_tags_with_count_filters_private_books(self):
        calibre = _CalibreTables()
        self.addCleanup(calibre.close)
        conn = _SQLiteConn(calibre.conn)

        def handler_for(session, uid, viewer, admin=False):
            handler = _make_handler(session, uid, viewer, admin=admin)
            handler.calibre_db_cache = _FakeCalibreCache({1, 2}, conn=conn)
            return handler

        alice = handler_for(self.session, 2, self.alice)
        self.assertEqual(alice.all_tags_with_count(), {"shared": 1})

        bob = handler_for(self.session, 3, self.bob)
        self.assertEqual(bob.all_tags_with_count(), {"shared": 2, "secret": 1})

        guest = handler_for(self.session, None, None)
        self.assertEqual(guest.all_tags_with_count(), {"shared": 1})

        admin = handler_for(self.session, 1, self.admin, admin=True)
        self.assertEqual(admin.all_tags_with_count(), {"shared": 2, "secret": 1})

    def test_all_tags_with_count_async_filters_private_books(self):
        calibre = _CalibreTables()
        self.addCleanup(calibre.close)
        conn = _SQLiteConn(calibre.conn)
        alice = _make_handler(self.session, 2, self.alice)
        alice.calibre_db_cache = _FakeCalibreCache({1, 2}, conn=conn)

        async def run_calibre_sql(sql, params=None):
            if params is None:
                return conn.get(sql)
            return conn.get(sql, params)

        alice.run_calibre_sql = run_calibre_sql
        self.assertEqual(asyncio.run(alice.all_tags_with_count_async()), {"shared": 1})

    def test_category_with_count_filters_private_books(self):
        calibre = _CalibreTables()
        self.addCleanup(calibre.close)
        conn = _SQLiteConn(calibre.conn)

        def handler_for(session, uid, viewer, admin=False):
            handler = _make_handler(session, uid, viewer, admin=admin)
            handler.calibre_db_cache = _FakeCalibreCache({1, 2}, conn=conn)
            return handler

        alice = handler_for(self.session, 2, self.alice)
        self.assertEqual(
            alice.get_category_with_count("tag"),
            [{"id": 1, "name": "shared", "count": 1}],
        )
        for field in ("author", "publisher", "series"):
            items = alice.get_category_with_count(field)
            self.assertEqual(len(items), 1, field)
            self.assertEqual(items[0]["count"], 1, field)

        bob = handler_for(self.session, 3, self.bob)
        tag_items = bob.get_category_with_count("tag")
        counts = {item["name"]: item["count"] for item in tag_items}
        self.assertEqual(counts, {"shared": 2, "secret": 1})

        guest = handler_for(self.session, None, None)
        guest_items = guest.get_category_with_count("tag")
        self.assertEqual(
            {item["name"]: item["count"] for item in guest_items},
            {"shared": 1},
        )

        admin = handler_for(self.session, 1, self.admin, admin=True)
        admin_counts = {item["name"]: item["count"] for item in admin.get_category_with_count("tag")}
        self.assertEqual(admin_counts, {"shared": 2, "secret": 1})

    def test_category_with_count_async_filters_private_books(self):
        calibre = _CalibreTables()
        self.addCleanup(calibre.close)
        conn = _SQLiteConn(calibre.conn)
        alice = _make_handler(self.session, 2, self.alice)
        alice.calibre_db_cache = _FakeCalibreCache({1, 2}, conn=conn)

        async def run_calibre_async(func, *args, **kwargs):
            return func(*args, **kwargs)

        alice.run_calibre_async = run_calibre_async
        items = asyncio.run(alice.get_category_with_count_async("tag"))
        self.assertEqual(items, [{"id": 1, "name": "shared", "count": 1}])

    def test_visibility_failure_hides_all_categories(self):
        alice = _make_handler(self.session, 2, self.alice)
        alice.calibre_db_cache = _FakeCalibreCache({1, 2})
        alice._existing_invisible_private_book_ids = lambda: _AllBooksHidden()
        self.assertEqual(alice.all_tags_with_count(), {})
        self.assertEqual(alice.get_category_with_count("tag"), [])

    def test_existing_hidden_ids_include_null_collector(self):
        def handler_for(uid, viewer, admin=False):
            handler = _make_handler(self.session, uid, viewer, admin=admin)
            handler.calibre_db_cache = _FakeCalibreCache({1, 2, 3, 4})
            return handler

        self.assertEqual(
            handler_for(2, self.alice)._existing_invisible_private_book_ids(), {2, 4}
        )
        self.assertEqual(
            handler_for(3, self.bob)._existing_invisible_private_book_ids(), {3, 4}
        )
        self.assertEqual(
            handler_for(None, None)._existing_invisible_private_book_ids(), {2, 3, 4}
        )
        self.assertEqual(
            handler_for(1, self.admin, admin=True)._existing_invisible_private_book_ids(),
            set(),
        )


# ---------------------------------------------------------------------------
# Podcast 目录与单书可见性过滤
# ---------------------------------------------------------------------------

class _FakeMeta:
    def __init__(self, title):
        self.title = title
        self.authors = ["AuthorA"]
        self.tags = ["TagA"]
        self.comments = ""
        self.pubdate = datetime.datetime(2024, 1, 1)
        self.languages = ["Chinese"]

    def is_null(self, field):
        return field == "title" and not self.title

    def get(self, key, default=None):
        if key == "#category":
            return "CatA"
        return default


class _FakeCache:
    def __init__(self, metas):
        self.metas = metas

    def get_metadata(self, book_id, **kwargs):
        return self.metas.get(int(book_id))


def _session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _reader(session, reader_id, username, admin=False, **attrs):
    reader = Reader(
        id=reader_id,
        username=username,
        password="x",
        salt="s",
        active=True,
        permission="",
        admin=admin,
    )
    for key, val in attrs.items():
        setattr(reader, key, val)
    session.add(reader)
    return reader


def _item(session, book_id, collector_id, sole):
    item = Item()
    item.book_id = book_id
    item.collector_id = collector_id
    item.sole = sole
    session.add(item)
    return item


class _PodcastFixture(unittest.TestCase):
    def setUp(self):
        self.session = _session()
        self.addCleanup(self.session.close)
        self.admin = _reader(self.session, 1, "admin", admin=True, podcast_token="admin-tok", extra={})
        self.alice = _reader(self.session, 2, "alice", podcast_token="alice-tok", extra={})
        self.bob = _reader(self.session, 3, "bob", podcast_token="bob-tok", extra={})
        _item(self.session, 1, self.alice.id, False)
        _item(self.session, 2, self.bob.id, True)
        self.session.commit()

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.audio_root = self.tmp.name
        for book_id in ("1", "2"):
            book_dir = os.path.join(self.audio_root, book_id)
            os.makedirs(book_dir)
            with open(os.path.join(book_dir, "0001_ch.mp3"), "wb") as fp:
                fp.write(b"x" * 2048)

        self.patch_audio = mock.patch.object(
            podcast_module, "AUDIO_OUTPUT_FOLDER", self.audio_root
        )
        self.patch_audio.start()
        self.addCleanup(self.patch_audio.stop)
        self.patch_provider_audio = mock.patch.object(
            podcast_provider_module, "AUDIO_OUTPUT_FOLDER", self.audio_root
        )
        self.patch_provider_audio.start()
        self.addCleanup(self.patch_provider_audio.stop)

        self.cache = _FakeCache({1: _FakeMeta("Public Book"), 2: _FakeMeta("Bob Secret")})
        self.provider = PodcastProvider(self.cache, lambda: self.session)
        self.patch_provider = mock.patch.object(
            podcast_module, "_get_provider", return_value=self.provider
        )
        self.patch_provider.start()
        self.addCleanup(self.patch_provider.stop)

        self._saved_aggregate = copy.deepcopy(_aggregate_cache)
        self.addCleanup(_aggregate_cache.update, self._saved_aggregate)

    def _handler(self, cls, viewer=None, admin=False, uid=None):
        handler = cls.__new__(cls)
        handler.sqlite_session = self.session
        handler.current_user = viewer
        handler.admin_user = viewer if admin else None
        handler.user_id = lambda: uid if uid is not None else getattr(viewer, "id", None)
        handler.calibre_db_cache = types.SimpleNamespace(all_book_ids=lambda: [1, 2])
        handler.request = types.SimpleNamespace(headers={}, method="GET")
        handler.headers = {}
        handler.write = mock.Mock()
        handler.set_header = lambda key, value: handler.headers.__setitem__(key, value)
        handler.set_status = lambda status: None
        handler.check_podcast_enabled = lambda: None
        handler._get_full_site_url = lambda: "https://pod.example"
        handler._get_site_title = lambda: "MyBooks"
        handler.set_rss_headers = lambda: None
        handler.finish = mock.Mock()
        return handler


class TestPodcastProviderVisibility(_PodcastFixture):
    def test_hidden_sole_book_is_filtered_from_metadata_episodes_and_entries(self):
        hidden = {2}
        self.assertIsNone(self.provider.get_book_info(2, "https://pod.example", hidden_ids=hidden))
        self.assertEqual(self.provider.get_episodes(2, "https://pod.example", hidden_ids=hidden), [])
        entries = self.provider.get_catalog_entries(
            [1, 2], "https://pod.example", hidden_ids=hidden
        )
        self.assertEqual([e["id"] for e in entries], [1])
        with mock.patch.object(
            self.provider, "_get_audio_book_ids", return_value={1, 2}
        ):
            self.assertEqual(
                self.provider.get_all_audiobook_ids(hidden_ids=hidden), [1]
            )

    def test_aggregation_maps_filter_hidden_books(self):
        _aggregate_cache.update(
            {
                "timestamp": time.time() + 1000,
                "categories": {"CatA": [1, 2], "CatB": [2]},
                "tags": {"TagA": [1, 2], "TagB": [2]},
                "authors": {"AuthorA": [1, 2], "AuthorB": [2]},
            }
        )
        self.assertEqual(self.provider.get_categories(hidden_ids={2}), {"CatA": [1]})
        self.assertEqual(self.provider.get_tags(hidden_ids={2}), {"TagA": [1]})
        self.assertEqual(self.provider.get_authors(hidden_ids={2}), {"AuthorA": [1]})
        self.assertEqual(self.provider.get_categories(hidden_ids=_AllBooksHidden()), {})


class TestPodcastHandlerVisibility(_PodcastFixture):
    def test_podcast_book_hides_sole_books_for_guest_and_allows_admin(self):
        guest = self._handler(PodcastBook)
        guest.get("1")
        self.assertTrue(guest.write.called)
        guest.write.reset_mock()
        with self.assertRaises(web.HTTPError) as ctx:
            guest.get("2")
        self.assertEqual(ctx.exception.status_code, 404)
        guest.write.assert_not_called()

        admin = self._handler(PodcastBook, viewer=self.admin, admin=True)
        admin.get("2")
        self.assertTrue(admin.write.called)

    def test_podcast_all_filters_entries_by_viewer(self):
        with mock.patch.object(
            self.provider, "_get_audio_book_ids", return_value={1, 2}
        ):
            guest = self._handler(PodcastAll)
            guest.render_book_list = mock.Mock()
            guest.get()
            entries = guest.render_book_list.call_args[0][2]
            self.assertEqual([e["id"] for e in entries], [1])

            admin = self._handler(PodcastAll, viewer=self.admin, admin=True)
            admin.render_book_list = mock.Mock()
            admin.get()
            entries = admin.render_book_list.call_args[0][2]
            self.assertEqual(sorted(e["id"] for e in entries), [1, 2])

    def test_podcast_directories_hide_private_only_terms(self):
        _aggregate_cache.update(
            {
                "timestamp": time.time() + 1000,
                "categories": {"CatA": [1, 2], "CatB": [2]},
                "tags": {"TagA": [1, 2], "TagB": [2]},
                "authors": {"AuthorA": [1, 2], "AuthorB": [2]},
            }
        )
        for cls, name in (
            (PodcastCategory, "CatB"),
            (PodcastTag, "TagB"),
            (PodcastAuthor, "AuthorB"),
        ):
            handler = self._handler(cls)
            handler.render_book_list = mock.Mock()
            with self.subTest(cls=cls.__name__), self.assertRaises(web.HTTPError) as ctx:
                handler.get(name)
            self.assertEqual(ctx.exception.status_code, 404)
            handler.render_book_list.assert_not_called()

        admin = self._handler(PodcastCategory, viewer=self.admin, admin=True)
        admin.render_book_list = mock.Mock()
        admin.get("CatB")
        admin.render_book_list.assert_called_once()
        entries = admin.render_book_list.call_args[0][2]
        self.assertEqual([e["id"] for e in entries], [2])

    def test_podcast_token_book_uses_token_user_visibility(self):
        alice = self._handler(PodcastTokenBook)
        alice._get_user_by_token = lambda token: self.alice
        with self.assertRaises(web.HTTPError) as ctx:
            alice.get("alice-tok", "2")
        self.assertEqual(ctx.exception.status_code, 404)

        bob = self._handler(PodcastTokenBook)
        bob._get_user_by_token = lambda token: self.bob
        bob.get("bob-tok", "2")
        self.assertTrue(bob.write.called)

    def test_podcast_audio_file_visibility(self):
        alice = self._handler(PodcastAudioFile)
        alice._get_user_by_token = lambda token: self.alice
        with self.assertRaises(web.HTTPError) as ctx:
            alice.get("2", "alice-tok", "0001_ch.mp3")
        self.assertEqual(ctx.exception.status_code, 404)
        alice.write.assert_not_called()

        bob = self._handler(PodcastAudioFile)
        bob._get_user_by_token = lambda token: self.bob
        bob.get("2", "bob-tok", "0001_ch.mp3")
        bob.write.assert_called_once_with(b"x" * 2048)

        admin = self._handler(PodcastAudioFile)
        admin._get_user_by_token = lambda token: self.admin
        admin.get("2", "admin-tok", "0001_ch.mp3")
        self.assertTrue(admin.write.called)


class TestBaseHandlerCheckVisibility(unittest.TestCase):
    """真实 BaseHandler 的 check_visibility=False 逃生口（MCP 以 token 用户自校验）。"""

    def _handler(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.current_user = None
        handler.admin_user = None
        handler.user_id = lambda: None
        handler._build_custom_column_map = lambda: setattr(
            handler, "_custom_column_map", {}
        )

        class _FakeDB:
            field_metadata = {}

            def get_data_as_dict(self, ids=None, **kwargs):
                if kwargs:
                    raise TypeError(
                        "get_data_as_dict() got an unexpected keyword argument %r"
                        % sorted(kwargs)[0]
                    )
                books = [{"id": 2, "title": "Owner Secret"}]
                if ids is not None:
                    wanted = {int(bid) for bid in ids}
                    books = [b for b in books if b["id"] in wanted]
                return [dict(b) for b in books]

        handler.calibre_db = _FakeDB()

        def item_maps(ids):
            maps = {
                int(bid): {
                    "book_id": int(bid),
                    "sole": True,
                    "collector_id": 99,
                    "collector": {},
                }
                for bid in ids
            }
            return maps, {
                "book_id": None,
                "sole": False,
                "collector_id": None,
                "collector": {},
            }

        handler._item_maps = item_maps
        return handler

    def test_check_visibility_false_bypasses_sole_filter_and_mcp_helper_works(self):
        handler = self._handler()
        with mock.patch.object(feature_modules, "module_enabled", return_value=False):
            # 默认仍按旧逻辑把他人 sole 书过滤掉
            self.assertEqual(handler.get_books(ids=[2]), [])
            visible = handler.get_books(ids=[2], check_visibility=False)
            self.assertEqual([b["id"] for b in visible], [2])

            svc = MCPService.__new__(MCPService)
            svc.base_handler = handler
            got = svc._call_get_books_without_visibility([2])
            self.assertEqual([b["id"] for b in got], [2])

            simple = handler.get_books_simple(ids=[2], check_visibility=False)
            self.assertEqual([b["id"] for b in simple], [2])


if __name__ == "__main__":
    unittest.main()
