#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import datetime
import logging
import sqlite3
import threading
import time
import unittest
from unittest import mock

from sqlalchemy import create_engine, text
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

from webserver import loader
from webserver.handlers.book_explore import (
    AdminBookExploreIndexClear,
    AdminBookExploreIndexRebuild,
    AdminBookExploreIndexStatus,
    BookExploreBooks,
    BookExploreDimensions,
    BookExploreIndexStatus,
    BookExploreInfo,
)
from webserver.models import Base, BookExploreIndexMeta
from webserver.services.book_explore_index_service import (
    BookExploreIndexService,
    IndexMaintenanceError,
)
from webserver.services.book_explore_service import (
    BookExploreService,
    ExploreKeywordUnavailable,
)

CONF = loader.get_settings()


class FakeBackend:
    dbpath = "/tmp/mybooks-book-explore-test.db"


class FakeLibrary:
    backend = FakeBackend()
    field_metadata = {
        "title": {"is_custom": False},
        "#category": {"is_custom": True, "colnum": 1},
        "#catalog": {"is_custom": True, "colnum": 2},
        "#translators": {"is_custom": True, "colnum": 3},
    }

    def __init__(self, books=None):
        self.books = books or {}
        self.fail_ids = set()
        self.read_delay = 0.0
        self.delete_after_read_ids = set()

    def all_book_ids(self):
        return set(self.books.keys())

    def has_id(self, book_id):
        return book_id in self.books

    def all_field_for(self, field, ids):
        if field != "last_modified":
            return {}
        return {
            bid: self.books[bid].get("last_modified")
            for bid in ids
            if bid in self.books
        }

    def get_data_as_dict(self, ids=None, **kwargs):
        if self.read_delay:
            time.sleep(self.read_delay)
        result = []
        for bid in ids or []:
            if bid in self.fail_ids:
                raise RuntimeError("read failed at /Users/secret/library/book.db locked")
            if bid in self.books:
                result.append(dict(self.books[bid]))
        for bid in ids or []:
            if bid in self.delete_after_read_ids:
                self.books.pop(bid, None)
        return result

    def field_for(self, field, book_id):
        book = self.books.get(book_id) or {}
        return book.get(field)


def make_book(book_id, title="活着", authors=None, comments=None, **extra):
    if authors is None:
        authors = ["余华"]
    if comments is None:
        comments = "讲述了福贵悲惨的命运与人生故事，一部关于活着与命运的作品。"
    book = {
        "id": book_id,
        "title": title,
        "authors": list(authors),
        "rating": 8,
        "publisher": "作家出版社",
        "tags": ["小说"],
        "comments": comments,
        "last_modified": datetime.datetime(2025, 1, 1, 10, 0, 0),
        "available_formats": ["EPUB"],
        "#category": "文学",
        "#translators": "",
        "#catalog": "- 第一章 命运",
    }
    book.update(extra)
    return book


class FakeHandler:
    cdn_url = ""
    api_url = "http://localhost"

    def __init__(self, library, session, books=None):
        self.calibre_db = type(
            "DB",
            (),
            {
                "get_data_as_dict": staticmethod(library.get_data_as_dict),
                "field_metadata": library.field_metadata,
                "sizeof_format": lambda self_db, bid, fmt, index_is_id=True: 1024,
            },
        )()
        self.calibre_db_cache = library
        self.sqlite_session = session
        self.raw_books = {book_id: dict(book) for book_id, book in (books or library.books).items()}
        self.hidden = set()
        self.visible = True
        self.sql_rows = {}
        self.library_ver = 1
        self.current_user = None
        self.load_order = None

    def _invisible_private_book_ids(self):
        return self.hidden

    def library_version(self):
        return self.library_ver

    async def run_calibre_read_async(self, func, *args, **kwargs):
        return func(*args, **kwargs)

    async def run_calibre_sql(self, sql, params=None):
        if "books_authors_link" in sql:
            return self.sql_rows.get("author", [])
        if "books_publishers_link" in sql:
            return self.sql_rows.get("publisher", [])
        if "books_tags_link" in sql:
            return self.sql_rows.get("tag", [])
        if "JOIN series" in sql:
            return self.sql_rows.get("series", [])
        if "custom_column_1" in sql:
            return self.sql_rows.get("category", [])
        if "custom_column_3" in sql:
            return self.sql_rows.get("translator", [])
        return []

    def load_books_by_ids(self, ids, max_count=0):
        order = self.load_order if self.load_order is not None else list(ids)
        return [dict(self.raw_books[bid]) for bid in order if bid in ids and bid in self.raw_books]

    def is_book_visible(self, book):
        return self.visible

    def get_book(self, book_id, fully=True, raise_exception=False, check_visibility=False):
        book = self.raw_books.get(book_id)
        if not book:
            return None
        return dict(book)


class IndexHarness:
    def __init__(self, books=None):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = scoped_session(sessionmaker(bind=self.engine))
        self.library = FakeLibrary(books or {1: make_book(1)})
        self.service = BookExploreIndexService()
        self._old_instance = BookExploreIndexService._instance
        BookExploreIndexService._instance = self.service

    def init(self):
        self.service.init_app(self.Session, self.library)
        return self

    def wait_for(self, predicate, timeout=5.0, interval=0.02):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(interval)
        return predicate()

    def wait_ready(self, timeout=5.0):
        return self.wait_for(
            lambda: self.service.admin_status()["state"] == "ready",
            timeout=timeout,
        )

    def dispose(self):
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = False
        try:
            self.service.apply_settings()
        except Exception:
            pass
        worker = self.service._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=1.0)
        try:
            self.Session.remove()
            self.engine.dispose()
        except Exception:
            pass
        BookExploreIndexService._instance = self._old_instance


class TestKeywordRules(unittest.TestCase):
    def tearDown(self):
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = False

    def test_clean_title_removes_noise_keeps_subtitle(self):
        from webserver.services.book_explore_service import clean_title
        self.assertEqual("活着", clean_title("《活着》第2版 全3册 套装"))
        self.assertEqual("人类简史 从动物到上帝", clean_title("《人类简史》修订版：从动物到上帝 合集"))

    def test_public_keyword_filter_rules(self):
        from webserver.services.book_explore_service import is_valid_keyword
        self.assertFalse(is_valid_keyword("的"))
        self.assertFalse(is_valid_keyword("故事"))
        self.assertFalse(is_valid_keyword("1"))
        self.assertFalse(is_valid_keyword("《" * 2))
        for fmt in ("EPUB", "PDF", "AZW3", "MOBI", "AZW", "CBZ", "DOCX", "MARKDOWN"):
            self.assertFalse(is_valid_keyword(fmt))
            self.assertFalse(is_valid_keyword(fmt.lower()))
        self.assertTrue(is_valid_keyword("AI"))
        self.assertTrue(is_valid_keyword("活着"))

    def test_extract_keywords_excludes_ad_boilerplate_and_formats(self):
        from webserver.services.book_explore_service import strip_ad_text
        ad = "EPUB由LPPHHCF整理制作，仅供个人阅读，勿作商业用途。"
        book = make_book(
            9098,
            title="养老院护工日记",
            authors=["真山刚"],
            comments=f"<p>记录护工与老人的真实经历，关注养老院护理一线。</p><p>{ad}</p>",
        )
        keywords = BookExploreService.extract_keywords(book)
        lowered = {item.lower() for item in keywords}
        for blocked in ("epub", "pdf", "lpphhcf", "整理制作", "商业用途"):
            self.assertNotIn(blocked, lowered)
        self.assertIn("护工", keywords)
        self.assertEqual("正常简介。", strip_ad_text(f"正常简介。{ad}"))

    def test_tokenize_for_index_excludes_formats(self):
        tokens = BookExploreService.tokenize_for_index("EPUB PDF AZW3 MOBI AZW CBZ DOCX MARKDOWN 命运")
        self.assertEqual(["命运"], tokens)

    def test_extract_keywords_two_char_title_kept_and_dedup(self):
        book = make_book(
            1,
            title="活着",
            authors=["余华"],
            comments="<p>福贵的人生与命运。余华讲述了福贵、家珍和生活的故事。</p>",
        )
        keywords = BookExploreService.extract_keywords(book)
        self.assertIn("活着", keywords)
        self.assertNotIn("余华", keywords)
        self.assertLessEqual(len(keywords), 6)
        self.assertEqual(len(keywords), len(set(keywords)))

    def test_extract_keywords_no_title_for_single_char(self):
        book = make_book(2, title="书", authors=["某人"], comments="命运与人生")
        keywords = BookExploreService.extract_keywords(book)
        self.assertNotIn("书", keywords)
        self.assertNotIn("", keywords)

    def test_extract_keywords_jieba_missing_returns_empty(self):
        book = make_book(3)
        with mock.patch(
            "webserver.services.book_explore_service._load_jieba",
            return_value=None,
        ):
            self.assertEqual([], BookExploreService.extract_keywords(book))

    def test_build_dimensions_order_and_limits(self):
        book = make_book(
            1,
            authors=["余华", "余华", "Unknown", "莫言", "刘震云", "苏童"],
            publisher="作家出版社",
            tags=["小说", "文学", "中国", "当代", "长篇小说"],
            series="活着系列",
            **{"#translators": "张三, 李四, 王五, 赵六", "#category": "文学"},
        )
        with mock.patch.object(
            BookExploreService, "extract_keywords", return_value=["命运", "人生"]
        ):
            nodes = BookExploreService.build_dimensions(
                book, {"available": True, "state": "ready"}
            )
        keys = [node["key"] for node in nodes]
        self.assertEqual(
            keys,
            [
                "author", "author", "author",
                "publisher", "category",
                "tag", "tag", "tag", "tag",
                "series",
                "translator", "translator", "translator",
                "keyword", "keyword",
            ],
        )
        self.assertEqual("同作者", nodes[0]["label"])
        self.assertEqual(2, len([n for n in nodes if n["key"] == "keyword"]))

    def test_build_dimensions_no_keyword_when_unavailable(self):
        book = make_book(1)
        with mock.patch.object(
            BookExploreService, "extract_keywords", return_value=["命运"]
        ):
            nodes = BookExploreService.build_dimensions(
                book, {"available": False, "state": "disabled"}
            )
        self.assertFalse([n for n in nodes if n["key"] == "keyword"])

    def test_parse_books_args(self):
        self.assertEqual(
            ("author", "余华", 0, 12),
            BookExploreService.parse_books_args("author", "余华", "", ""),
        )
        for args in [
            ("unknown", "x", 0, 12),
            ("author", "", 0, 12),
            ("author", "x" * 201, 0, 12),
            ("author", "x", -1, 12),
            ("author", "x", 0, 61),
            ("author", "x", "bad", 12),
        ]:
            with self.assertRaises(ValueError):
                BookExploreService.parse_books_args(*args)

    def test_fts_quote_escapes_double_quotes(self):
        self.assertEqual('"a""b"', BookExploreService._fts_quote('a"b'))

    def test_build_fts_query_with_quotes_and_traditional(self):
        query = BookExploreService._build_fts_query('命運 "测试"')
        self.assertIn('"', query)
        self.assertIn("AND", query)


class TestExploreServiceQueries(unittest.TestCase):
    def setUp(self):
        from webserver.services import book_explore_service as service_module
        service_module._BOOK_IDS_CACHE.clear()
        service_module._KEYWORD_RESULT_CACHE.clear()
        service_module._KEYWORD_EXTRACT_CACHE.clear()
        self.harness = IndexHarness({1: make_book(1), 2: make_book(2, title="许三观卖血记")}).init()
        self.handler = FakeHandler(self.harness.library, self.harness.Session)

    def tearDown(self):
        self.harness.dispose()

    def test_dimensions_disabled_returns_placeholder_status(self):
        self.assertFalse(CONF.get("ENABLE_BOOK_EXPLORE_INDEX", False))
        result = asyncio.run(BookExploreService.dimensions(self.handler, 1))
        self.assertEqual("disabled", result["keyword_status"]["state"])
        self.assertFalse(result["keyword_status"]["available"])
        self.assertIsNone(result["keyword_status"]["eta_seconds"])
        self.assertFalse([d for d in result["dimensions"] if d["key"] == "keyword"])
        self.assertEqual(1, result["book"]["id"])

    def test_keyword_books_unavailable_raises(self):
        with self.assertRaises(ExploreKeywordUnavailable) as ctx:
            asyncio.run(BookExploreService.books(self.handler, 1, "keyword", "命运", 0, 12))
        self.assertEqual("disabled", ctx.exception.keyword_status["state"])

    def test_dimensions_ready_includes_keywords(self):
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        self.harness.init()
        self.assertTrue(self.harness.wait_ready())
        result = asyncio.run(BookExploreService.dimensions(self.handler, 1))
        self.assertTrue(result["keyword_status"]["available"])
        keys = [node["key"] for node in result["dimensions"]]
        self.assertIn("keyword", keys)
        self.assertEqual("ready", result["keyword_status"]["state"])

    def test_books_query_filters_anchor_hidden_and_paginates(self):
        books = {
            1: make_book(1),
            2: make_book(2, title="许三观卖血记"),
            3: make_book(3, title="兄弟"),
            4: make_book(4, title="第七天"),
        }
        self.harness.library.books = books
        self.handler.raw_books = books
        self.handler.hidden = {3}
        self.handler.sql_rows["author"] = [(2,), (3,), (4,), (1,)]
        self.handler.load_order = [4, 2]
        result = asyncio.run(BookExploreService.books(self.handler, 1, "author", "余华", 0, 1))
        self.assertEqual(2, result["total"])
        self.assertTrue(result["has_more"])
        self.assertEqual([2], [b["id"] for b in result["books"]])

    def test_explore_books_handler_exposes_card_loader(self):
        from webserver.handlers.base import BaseHandler
        self.assertIs(BookExploreBooks.load_books_by_ids, BaseHandler.load_books_by_ids)

    def test_books_uses_real_handler_loader(self):
        handler = self.handler
        handler.load_books_by_ids = BookExploreBooks.load_books_by_ids.__get__(
            handler, FakeHandler
        )
        handler.sql_rows["author"] = [(2,)]
        result = asyncio.run(BookExploreService.books(handler, 1, "author", "余华", 0, 12))
        self.assertEqual([2], [b["id"] for b in result["books"]])

    def test_books_without_handler_loader_falls_back_to_raw_books(self):
        self.handler.load_books_by_ids = None
        self.handler.sql_rows["author"] = [(2,)]
        result = asyncio.run(BookExploreService.books(self.handler, 1, "author", "余华", 0, 12))
        self.assertEqual([2], [b["id"] for b in result["books"]])

    def test_books_hide_all_returns_empty(self):
        class HideAll(set):
            HIDE_ALL = True
        self.handler.hidden = HideAll()
        self.handler.sql_rows["author"] = [(2,)]
        result = asyncio.run(BookExploreService.books(self.handler, 1, "author", "余华", 0, 12))
        self.assertEqual(0, result["total"])
        self.assertEqual([], result["books"])

    def test_books_translator_matches_comma_split_exactly(self):
        self.harness.library.books[2]["#translators"] = "张三,李四"
        self.handler.sql_rows["translator"] = [(2, "张三,李四"), (1, "张三丰")]
        result = asyncio.run(BookExploreService.books(self.handler, 1, "translator", "张三", 0, 12))
        self.assertEqual([2], [b["id"] for b in result["books"]])

    def test_keyword_books_returns_fts_match_excluding_anchor(self):
        self.harness.library.books[2]["comments"] = "这是命运与人生的故事，福贵与家珍。"
        self.harness.library.books[2]["last_modified"] = datetime.datetime(2025, 2, 1)
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        self.harness.init()
        self.assertTrue(self.harness.wait_ready())
        result = asyncio.run(BookExploreService.books(self.handler, 1, "keyword", "命运", 0, 12))
        self.assertEqual([2], [b["id"] for b in result["books"]])

    def test_info_strips_href_and_html(self):
        book = make_book(
            1,
            title="活着",
            comments="<p>一段<strong>简介</strong>&nbsp;内容</p>",
            available_formats=["EPUB", "MOBI"],
        )
        self.handler.raw_books[1] = book
        result = BookExploreService.info(self.handler, 1)
        self.assertEqual(2, len(result["book"]["files"]))
        for item in result["book"]["files"]:
            self.assertEqual({"format", "size"}, set(item.keys()))
            self.assertNotIn("href", item)
        self.assertEqual("一段 简介 内容", result["book"]["comments"])
        self.assertEqual("活着", result["book"]["title"])


class TestIndexService(unittest.TestCase):
    def setUp(self):
        self._orig_conf = CONF.get("ENABLE_BOOK_EXPLORE_INDEX", False)
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = False
        self.harness = None

    def tearDown(self):
        if self.harness is not None:
            self.harness.dispose()
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = self._orig_conf

    def test_status_disabled_shape(self):
        harness = self.harness = IndexHarness({1: make_book(1)}).init()
        status = harness.service.admin_status()
        self.assertFalse(status["enabled"])
        self.assertEqual("disabled", status["state"])
        self.assertEqual(0.0, status["progress"])
        self.assertIsNone(status["eta_seconds"])
        self.assertIsNone(status["rate"])
        keyword = harness.service.keyword_status()
        self.assertFalse(keyword["available"])
        self.assertEqual("disabled", keyword["state"])
        self.assertEqual(0, keyword["indexed"])
        self.assertEqual(0, keyword["total"])
        self.assertIsNone(keyword["eta_seconds"])

    def test_full_build_ready_and_eta_zero(self):
        books = {
            1: make_book(1),
            2: make_book(
                2,
                title="许三观卖血记",
                comments="许三观卖血的人生经历。",
                **{"#catalog": "- 第一章 卖血"},
            ),
        }
        harness = self.harness = IndexHarness(books)
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        status = harness.service.admin_status()
        self.assertEqual("ready", status["state"])
        self.assertEqual(2, status["total"])
        self.assertEqual(2, status["indexed"])
        self.assertEqual(0, status["pending"])
        self.assertEqual(100.0, status["progress"])
        self.assertEqual(0, status["eta_seconds"])
        keyword = harness.service.keyword_status()
        self.assertTrue(keyword["available"])
        self.assertEqual(0, keyword["eta_seconds"])
        rows = harness.Session.execute(
            text("SELECT rowid, title, comments FROM book_explore_fts")
        ).fetchall()
        self.assertEqual(2, len(rows))
        match = harness.Session.execute(
            text("SELECT rowid FROM book_explore_fts WHERE book_explore_fts MATCH :q"),
            {"q": '"命运"'},
        ).fetchall()
        self.assertEqual([1], [row[0] for row in match])

    def test_incremental_enqueue_updates_content_without_source_change(self):
        harness = self.harness = IndexHarness({1: make_book(1), 2: make_book(2)})
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        version_before = harness.service.index_version
        harness.library.books[2]["comments"] = "新增独角兽关键词用于验证增量索引。"
        harness.service.enqueue_book(2)
        self.assertTrue(
            harness.wait_for(
                lambda: harness.service.admin_status()["state"] == "ready"
                and harness.service.admin_status()["pending"] == 0,
                timeout=5.0,
            )
        )
        match = harness.Session.execute(
            text("SELECT rowid FROM book_explore_fts WHERE book_explore_fts MATCH :q"),
            {"q": '"独角兽"'},
        ).fetchall()
        self.assertEqual([2], [row[0] for row in match])
        self.assertEqual(version_before, harness.service.index_version)

    def test_incremental_failure_keeps_worker_and_recovers(self):
        harness = self.harness = IndexHarness({1: make_book(1), 2: make_book(2)})
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        harness.library.fail_ids.add(2)
        harness.service.enqueue_book(2)
        self.assertTrue(
            harness.wait_for(
                lambda: harness.service.admin_status()["state"] == "retrying"
                and harness.service.admin_status()["failed"] == 1,
                timeout=5.0,
            )
        )
        self.assertTrue(harness.service._worker is not None and harness.service._worker.is_alive())
        status = harness.service.admin_status()
        self.assertIn("read failed", status["last_error"])
        self.assertNotIn("/Users/secret", status["last_error"])
        harness.library.fail_ids.clear()
        harness.service.enqueue_book(2)
        self.assertTrue(
            harness.wait_for(
                lambda: harness.service.admin_status()["state"] == "ready"
                and harness.service.admin_status()["failed"] == 0
                and harness.service.admin_status()["pending"] == 0,
                timeout=5.0,
            )
        )

    def test_deletion_during_read_cleans_meta_and_fts(self):
        harness = self.harness = IndexHarness({1: make_book(1), 2: make_book(2)})
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        harness.library.books[2]["last_modified"] = datetime.datetime(2025, 2, 1)
        harness.library.delete_after_read_ids.add(2)
        with harness.service._lock:
            harness.service._needs_reconcile = True
            harness.service._cond.notify_all()
        self.assertTrue(
            harness.wait_for(
                lambda: (
                    lambda status: status["state"] == "ready"
                    and status["pending"] == 0
                    and status["total"] == 1
                    and status["indexed"] == 1
                )(harness.service.admin_status())
                and harness.Session.query(BookExploreIndexMeta).filter_by(book_id=2).count() == 0,
                timeout=5.0,
            )
        )
        status = harness.service.admin_status()
        self.assertEqual(1, status["total"])
        self.assertEqual(1, status["indexed"])
        meta_ids = [
            row[0]
            for row in harness.Session.query(BookExploreIndexMeta.book_id).order_by(
                BookExploreIndexMeta.book_id
            )
        ]
        self.assertEqual([1], meta_ids)
        fts_ids = harness.Session.execute(
            text("SELECT rowid FROM book_explore_fts ORDER BY rowid")
        ).fetchall()
        self.assertEqual([1], [row[0] for row in fts_ids])

    def test_remove_book_cleans_meta_and_fts(self):
        harness = self.harness = IndexHarness({1: make_book(1), 2: make_book(2)})
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        version_before = harness.service.index_version
        session = harness.Session()
        harness.service.remove_book(1, db=session)
        session.commit()
        self.assertEqual(
            0,
            harness.Session.query(BookExploreIndexMeta).filter_by(book_id=1).count(),
        )
        match = harness.Session.execute(
            text("SELECT rowid FROM book_explore_fts WHERE rowid = 1")
        ).fetchall()
        self.assertEqual([], match)
        self.assertEqual(version_before + 1, harness.service.index_version)

    def test_external_delete_reconciled(self):
        harness = self.harness = IndexHarness({1: make_book(1), 2: make_book(2)})
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        del harness.library.books[2]
        with harness.service._lock:
            harness.service._needs_reconcile = True
            harness.service._cond.notify_all()
        self.assertTrue(
            harness.wait_for(
                lambda: harness.service.admin_status()["total"] == 1
                and harness.service.admin_status()["indexed"] == 1
                and harness.service.admin_status()["state"] == "ready"
            )
        )
        self.assertEqual(
            0,
            harness.Session.query(BookExploreIndexMeta).filter_by(book_id=2).count(),
        )
        rows = harness.Session.execute(
            text("SELECT rowid FROM book_explore_fts WHERE rowid = 2")
        ).fetchall()
        self.assertEqual([], rows)

    def test_failure_degrades_to_retrying_then_recovers(self):
        harness = self.harness = IndexHarness({1: make_book(1), 2: make_book(2)})
        harness.library.fail_ids = {2}
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(
            harness.wait_for(lambda: harness.service.admin_status()["state"] == "retrying")
        )
        status = harness.service.admin_status()
        self.assertEqual(1, status["failed"])
        self.assertEqual("retrying", status["state"])
        self.assertNotIn("/Users/secret", status["last_error"])
        self.assertFalse(harness.service.keyword_status()["available"])
        harness.library.fail_ids.clear()
        with harness.service._lock:
            harness.service._needs_reconcile = True
            harness.service._cond.notify_all()
        self.assertTrue(harness.wait_ready(timeout=5.0))
        status = harness.service.admin_status()
        self.assertEqual(0, status["failed"])
        self.assertEqual(2, status["indexed"])

    def test_index_reads_fields_when_library_has_no_get_data_as_dict(self):
        harness = self.harness = IndexHarness({1: make_book(1, **{"#catalog": "- 第一章 命运"})})
        with mock.patch.object(FakeLibrary, "get_data_as_dict", None):
            CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
            harness.init()
            self.assertTrue(harness.wait_ready())
            status = harness.service.admin_status()
        self.assertEqual(0, status["failed"])
        self.assertEqual(1, status["indexed"])
        rows = harness.Session.execute(
            text("SELECT title, catalog, comments FROM book_explore_fts WHERE rowid = 1")
        ).fetchall()
        self.assertEqual(1, len(rows))
        self.assertIn("活着", rows[0][0])
        self.assertIn("命运", rows[0][1])
        self.assertIn("命运", rows[0][2])

    def test_rebuild_idempotent_and_clear_disables(self):
        books = {1: make_book(1), 2: make_book(2)}
        harness = self.harness = IndexHarness(books)
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        harness.init()
        self.assertTrue(harness.wait_ready())
        first = harness.service.rebuild()
        self.assertEqual("building", first["state"])
        self.assertFalse(first["available"])
        gen_after_first = harness.service._generation
        second = harness.service.rebuild()
        self.assertEqual("building", second["state"])
        self.assertEqual(gen_after_first, harness.service._generation)
        self.assertTrue(harness.wait_ready())
        self.assertEqual(
            2, harness.Session.query(BookExploreIndexMeta).count()
        )
        def fake_save(overrides):
            CONF.update(overrides)
            return {"err": "ok"}

        with mock.patch(
            "webserver.base.setting_saver.SettingsSaver.save_partial",
            side_effect=fake_save,
        ) as save_mock:
            cleared = harness.service.clear()
            save_mock.assert_called_once_with({"ENABLE_BOOK_EXPLORE_INDEX": False})
        self.assertEqual("disabled", cleared["state"])
        self.assertFalse(CONF["ENABLE_BOOK_EXPLORE_INDEX"])
        self.assertEqual(0, harness.Session.query(BookExploreIndexMeta).count())
        fts_count = harness.Session.execute(text("SELECT count(*) FROM book_explore_fts")).scalar()
        self.assertEqual(0, fts_count)
        self.assertEqual("disabled", harness.service.admin_status()["state"])

    def test_rebuild_requires_enabled_and_fts(self):
        harness = self.harness = IndexHarness({1: make_book(1)}).init()
        with self.assertRaises(IndexMaintenanceError) as ctx:
            harness.service.rebuild()
        self.assertEqual("params.invalid", ctx.exception.err)

    def test_eta_formula_and_sample_insufficient(self):
        service = BookExploreIndexService()
        old_instance = BookExploreIndexService._instance
        BookExploreIndexService._instance = service
        old_conf = CONF.get("ENABLE_BOOK_EXPLORE_INDEX", False)
        CONF["ENABLE_BOOK_EXPLORE_INDEX"] = True
        service._fts_available = True
        try:
            with service._lock:
                service._state = "building"
                service._total = 60
                service._indexed = 20
                service._pending_count = 40
                service._run_started_at = time.monotonic() - 5
                service._record_batch_sample_locked(10, 0.5)
                snapshot = service.admin_status()
            self.assertIsNone(snapshot["rate"])
            self.assertIsNone(snapshot["eta_seconds"])
            with service._lock:
                service._record_batch_sample_locked(10, 0.5)
                snapshot = service.admin_status()
            self.assertEqual(20.0, snapshot["rate"])
            self.assertEqual(2, snapshot["eta_seconds"])
            self.assertEqual(5, snapshot["elapsed_seconds"])
            with service._lock:
                service._batch_samples.clear()
                service._state = "ready"
                snapshot = service.admin_status()
            self.assertEqual(0, snapshot["eta_seconds"])
            self.assertIsNone(snapshot["rate"])
        finally:
            CONF["ENABLE_BOOK_EXPLORE_INDEX"] = old_conf
            BookExploreIndexService._instance = old_instance

    def test_build_task_progress_contains_eta_fields(self):
        service = BookExploreIndexService()
        service._full_task_id = 7
        snapshot = {
            "total": 10, "indexed": 4, "pending": 6, "failed": 0,
            "eta_seconds": 30, "elapsed_seconds": 12, "rate": 0.2,
        }
        with mock.patch(
            "webserver.services.book_explore_index_service.BackgroundService"
        ) as bg_cls:
            service._update_build_task(40, snapshot)
            bg_cls.return_value.update_progress.assert_called_once()
            kwargs = bg_cls.return_value.update_progress.call_args.kwargs
            self.assertEqual(7, kwargs["task_id"])
            self.assertEqual(40, kwargs["progress"])
            self.assertEqual(30, kwargs["progress_data"]["eta_seconds"])
            self.assertEqual(12, kwargs["progress_data"]["elapsed_seconds"])
            self.assertEqual(0.2, kwargs["progress_data"]["rate"])


class FakeHTTPHandler:
    def __init__(self, args=None, admin=True):
        self.request = mock.Mock()
        self.request.headers = {"origin": "http://localhost"}
        self.request.remote_ip = "127.0.0.1"
        self.current_user = object()
        self.admin_user = admin
        self.written = None
        self.status = None
        self.args = args or {}
        self.headers = {}

    async def _check_book(self, book_id):
        return True

    def get_argument(self, name, default=None):
        return self.args.get(name, default)

    def set_header(self, key, value):
        self.headers[key] = value

    def set_status(self, status):
        self.status = status

    def write(self, rsp):
        self.written = rsp

    def finish(self):
        pass

    def user_id(self):
        return 1

    def is_admin(self):
        return self.admin_user


class TestExploreHandlers(unittest.TestCase):
    def run_handler(self, fn, handler_args=(), handler_kwargs=None):
        kwargs = handler_kwargs or {}
        handler = FakeHTTPHandler(args=kwargs.get("args"), admin=kwargs.get("admin", True))
        with mock.patch("webserver.handlers.base.perf.lite_on", return_value=False):
            asyncio.run(fn(handler, *handler_args))
        return handler

    def test_dimensions_success_and_errors(self):
        data = {
            "book": {"id": 1, "title": "活着"},
            "dimensions": [{"key": "author", "label": "同作者", "value": "余华"}],
            "keyword_status": {"available": False, "state": "disabled"},
        }
        with mock.patch.object(
            BookExploreService, "dimensions", new=mock.AsyncMock(return_value=data)
        ):
            handler = self.run_handler(BookExploreDimensions.get, ("1",))
        self.assertEqual("ok", handler.written["err"])
        self.assertEqual(1, handler.written["book"]["id"])

        handler = self.run_handler(BookExploreDimensions.get, ("abc",))
        self.assertEqual("params.book.invalid", handler.written["err"])

        with mock.patch.object(
            BookExploreService, "dimensions", new=mock.AsyncMock(return_value=None)
        ):
            handler = self.run_handler(BookExploreDimensions.get, ("1",))
        self.assertEqual("params.book.invalid", handler.written["err"])

        with mock.patch.object(
            BookExploreService, "dimensions", new=mock.AsyncMock(side_effect=RuntimeError("x"))
        ):
            handler = self.run_handler(BookExploreDimensions.get, ("1",))
        self.assertEqual("internal", handler.written["err"])

    def test_dimensions_access_denied(self):
        async def deny(self, book_id):
            return False

        handler = FakeHTTPHandler()
        handler._check_book = deny.__get__(handler, FakeHTTPHandler)
        with mock.patch("webserver.handlers.base.perf.lite_on", return_value=False):
            asyncio.run(BookExploreDimensions.get(handler, "1"))
        self.assertEqual("params.book.invalid", handler.written["err"])

    def test_books_invalid_params_and_keyword_unavailable(self):
        handler = self.run_handler(BookExploreBooks.get, ("1",))
        self.assertEqual("params.invalid", handler.written["err"])
        status = {
            "available": False, "state": "building", "progress": 50.0,
            "indexed": 1, "total": 2, "eta_seconds": 30,
        }
        args = {"dimension": "keyword", "value": "命运", "start": "0", "size": "12"}
        handler_kwargs = {"args": args}
        with mock.patch.object(
            BookExploreService,
            "books",
            new=mock.AsyncMock(side_effect=ExploreKeywordUnavailable(status)),
        ):
            handler = self.run_handler(BookExploreBooks.get, ("1",), handler_kwargs)
        self.assertEqual("explore.keyword_unavailable", handler.written["err"])
        self.assertEqual(30, handler.written["keyword_status"]["eta_seconds"])

        with mock.patch.object(
            BookExploreService, "books", new=mock.AsyncMock(side_effect=RuntimeError("x"))
        ):
            handler = self.run_handler(BookExploreBooks.get, ("1",), handler_kwargs)
        self.assertEqual("internal", handler.written["err"])

    def test_books_success(self):
        payload = {
            "dimension": "author", "value": "余华", "start": 0, "size": 12,
            "total": 1, "has_more": False, "books": [{"id": 2}],
        }
        handler_kwargs = {
            "args": {"dimension": "author", "value": "余华", "start": "0", "size": "12"}
        }
        with mock.patch.object(
            BookExploreService, "books", new=mock.AsyncMock(return_value=payload)
        ):
            handler = self.run_handler(BookExploreBooks.get, ("1",), handler_kwargs)
        self.assertEqual("ok", handler.written["err"])
        self.assertEqual(1, handler.written["total"])

    def test_info_success_none_and_error(self):
        with mock.patch.object(
            BookExploreService, "info", return_value={"book": {"id": 1, "files": []}}
        ):
            handler = self.run_handler(BookExploreInfo.get, ("1",))
        self.assertEqual("ok", handler.written["err"])
        self.assertNotIn("href", handler.written["book"]["files"])

        with mock.patch.object(BookExploreService, "info", return_value=None):
            handler = self.run_handler(BookExploreInfo.get, ("1",))
        self.assertEqual("params.book.invalid", handler.written["err"])

        with mock.patch.object(BookExploreService, "info", side_effect=RuntimeError("x")):
            handler = self.run_handler(BookExploreInfo.get, ("1",))
        self.assertEqual("internal", handler.written["err"])

    def test_public_and_admin_status(self):
        fake_service = mock.Mock()
        fake_service.public_status.return_value = {
            "enabled": True, "state": "ready", "progress": 100.0,
            "eta_seconds": 0, "available": True,
        }
        fake_service.admin_status.return_value = {
            "enabled": True, "state": "ready", "total": 1, "indexed": 1,
            "pending": 0, "failed": 0, "progress": 100.0,
            "elapsed_seconds": 2, "eta_seconds": 0, "rate": None,
            "index_version": 0, "last_error": "", "updated_at": "x",
        }
        with mock.patch.object(BookExploreIndexService, "get", return_value=fake_service):
            handler = self.run_handler(BookExploreIndexStatus.get)
        self.assertEqual("ok", handler.written["err"])
        self.assertTrue(handler.written["available"])

        handler = self.run_handler(
            AdminBookExploreIndexStatus.get, (), {"admin": False}
        )
        self.assertEqual("permission.not_admin", handler.written["err"])
        with mock.patch.object(BookExploreIndexService, "get", return_value=fake_service):
            handler = self.run_handler(AdminBookExploreIndexStatus.get)
        self.assertEqual("ok", handler.written["err"])
        self.assertEqual(1, handler.written["total"])

    def test_rebuild_and_clear_error_mapping(self):
        fake_service = mock.Mock()
        fake_service.rebuild.return_value = {"state": "building", "available": False}
        fake_service.clear.side_effect = IndexMaintenanceError("busy", "服务繁忙，请稍后重试")
        with mock.patch.object(BookExploreIndexService, "get", return_value=fake_service):
            handler = self.run_handler(AdminBookExploreIndexRebuild.post)
            self.assertEqual("ok", handler.written["err"])
            self.assertEqual("building", handler.written["state"])
            handler = self.run_handler(AdminBookExploreIndexClear.post)
            self.assertEqual("busy", handler.written["err"])
            self.assertEqual("服务繁忙，请稍后重试", handler.written["msg"])


if __name__ == "__main__":
    unittest.main()
