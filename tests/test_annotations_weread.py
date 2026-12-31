#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from tests.test_main import TestWithUserLogin, get_db, setUpModule as init, main
from webserver.handlers.base import BaseHandler
from webserver.models import Item, ReadingRecord, WereadBookBinding, WereadConnection
from webserver.services import annotation_notes_service as notes_service
from webserver.services.sync_service import MyReaderSyncService
from webserver.services.weread import gateway, import_service, matcher, secret_box
from webserver.services.weread.gateway import WereadError

EPUB_BOOK_ID = 1
UNIQUE_TEXT = "他手里拿着两大块磁铁，从一座农舍走到另一座农舍"


def setUpModule():
    init()


class TestSecretBox(unittest.TestCase):
    def test_roundtrip_and_mask(self):
        master = b"x" * 32
        token = secret_box.encrypt("wrk-1234567890abcdef", master=master)
        self.assertNotIn("wrk-1234567890abcdef", token)
        self.assertEqual(secret_box.decrypt(token, master=master), "wrk-1234567890abcdef")
        self.assertEqual(secret_box.mask_key("wrk-1234567890abcdef"), "wrk-****cdef")
        self.assertEqual(secret_box.mask_key("short"), "*****")

    def test_tampered_ciphertext_fails(self):
        token = secret_box.encrypt("wrk-1234567890abcdef", master=b"x" * 32)
        raw = bytearray(__import__("base64").b64decode(token))
        raw[10] ^= 0xFF
        tampered = __import__("base64").b64encode(bytes(raw)).decode("ascii")
        with self.assertRaises(secret_box.SecretBoxError):
            secret_box.decrypt(tampered, master=b"x" * 32)


class TestWereadMatcher(unittest.TestCase):
    def setUp(self):
        records = [
            {
                "id": 1,
                "title": "百年孤独",
                "authors": ["加西亚·马尔克斯"],
                "identifiers": {"isbn": "9787544253994"},
                "available_formats": ["EPUB"],
            },
            {
                "id": 2,
                "title": "百年孤独",
                "authors": ["加西亚·马尔克斯"],
                "identifiers": "isbn:9780000000002",
                "available_formats": ["TXT"],
            },
            {
                "id": 3,
                "title": "界线游戏",
                "authors": ["测试作者"],
                "identifiers": {"weread": "CB_BOOK_3"},
                "available_formats": ["EPUB", "PDF"],
            },
            {
                "id": 4,
                "title": "界线游戏",
                "authors": ["测试作者"],
                "identifiers": {},
                "available_formats": ["EPUB"],
            },
            {
                "id": 5,
                "title": "重名之书",
                "authors": ["甲"],
                "identifiers": {},
                "available_formats": ["EPUB"],
            },
            {
                "id": 6,
                "title": "重名之书",
                "authors": ["乙"],
                "identifiers": {},
                "available_formats": ["EPUB"],
            },
        ]
        self.index = matcher.build_index(records)

    def test_binding_requires_visible_epub(self):
        result = matcher.match_book({"weread_book_id": "x", "title": "不相关"}, self.index, binding_book_id=1)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["method"], "binding")
        hidden_result = matcher.match_book({"weread_book_id": "x", "title": "不相关"}, self.index, {1}, binding_book_id=1)
        self.assertEqual(hidden_result["status"], "unmatched")

    def test_identifier_unique_with_epub(self):
        result = matcher.match_book(
            {"weread_book_id": "CB_BOOK_3", "title": "无关", "author": "无关"},
            self.index,
        )
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["book_id"], 3)
        self.assertEqual(result["method"], "identifier")
        self.assertEqual(result["book"]["title"], "界线游戏")
        self.assertEqual(result["book"]["formats"], ["EPUB", "PDF"])

    def test_isbn_matches_epub_not_txt(self):
        result = matcher.match_book(
            {"weread_book_id": "none", "isbn": "7544253996", "title": "无关"},
            self.index,
        )
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["book_id"], 1)
        self.assertEqual(result["method"], "isbn")
        invalid = matcher.match_book(
            {"weread_book_id": "none", "isbn": "7544253994", "title": "无关"},
            self.index,
        )
        self.assertEqual(invalid["status"], "unmatched")
        self.assertEqual(invalid["reason"], "no_candidate")
        self.assertEqual(matcher.normalize_isbn("9780000000001"), "")

    def test_title_only_is_ambiguous(self):
        result = matcher.match_book(
            {"weread_book_id": "none", "title": "界线游戏", "author": "未知"},
            self.index,
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["method"], "title")
        self.assertEqual(len(result["candidates"]), 2)

    def test_no_epub_result(self):
        index = matcher.build_index(
            [{"id": 9, "title": "只有文本", "authors": ["作者"], "identifiers": {}, "available_formats": ["TXT"]}]
        )
        result = matcher.match_book({"weread_book_id": "none", "title": "只有文本", "author": "作者"}, index)
        self.assertEqual(result["status"], "unmatched")
        self.assertEqual(result["reason"], "no_epub")

    def test_hidden_book_not_returned(self):
        result = matcher.match_book(
            {"weread_book_id": "none", "title": "重名之书", "author": "甲"},
            self.index,
            hidden_ids={5},
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual([item["book_id"] for item in result["candidates"]], [6])

    def test_search_library_filters_and_ranks(self):
        books = matcher.search_library(self.index, set(), "界线", 10)
        self.assertEqual({item["book_id"] for item in books}, {3, 4})
        hidden_books = matcher.search_library(self.index, {3, 4}, "界线", 10)
        self.assertEqual(hidden_books, [])

    def test_search_library_empty_query_sorts_by_updated_time(self):
        index = matcher.build_index(
            [
                {
                    "id": 10,
                    "title": "旧书",
                    "authors": ["甲"],
                    "available_formats": ["EPUB"],
                    "last_modified": datetime.datetime(2025, 1, 1),
                },
                {
                    "id": 11,
                    "title": "新书",
                    "authors": ["乙"],
                    "available_formats": ["EPUB"],
                    "last_modified": "2026-01-02T03:04:05Z",
                },
            ]
        )
        books = matcher.search_library(index, set(), "", 10)
        self.assertEqual([item["book_id"] for item in books], [11, 10])


class TestMergeBookNotes(unittest.TestCase):
    def test_merge_review_and_keep_unmerged_cases(self):
        bookmark_data = {
            "chapters": [{"chapterUid": 1, "title": "第一章"}],
            "updated": [
                {"bookmarkId": "b1", "chapterUid": 1, "range": [1, 2], "markText": "一句话", "createTime": 1700000000, "colorStyle": 4},
                {"bookmarkId": "b2", "chapterUid": 1, "range": [3, 4], "markText": "另一句", "createTime": 1700000001},
                {"bookmarkId": "b0", "chapterUid": 1, "range": [0, 0], "markText": "", "type": 1},
            ],
        }
        review_data = {
            "reviews": [
                {
                    "reviewId": "r1",
                    "chapterUid": 1,
                    "range": [1, 2],
                    "abstract": "一句话",
                    "content": "我的想法",
                    "contextAbstract": "一句话前后文",
                    "createTime": 1700000002,
                },
                {"reviewId": "r2", "chapterUid": 2, "abstract": "", "content": "章节评论", "createTime": 1700000003},
                {"reviewId": "r3", "abstract": "", "content": "整本书评论", "createTime": 1700000004},
                {"reviewId": "r4", "abstract": "", "content": "", "createTime": 1700000005},
            ]
        }
        merged = import_service.merge_book_notes(bookmark_data, review_data)
        kinds = {anchor["id"]: anchor["kind"] for anchor in merged["anchors"]}
        self.assertEqual(kinds["bm:b1"], "note")
        self.assertEqual(kinds["bm:b2"], "highlight")
        self.assertEqual(kinds["rv:r2"], "chapter_comment")
        self.assertEqual(kinds["rv:r3"], "book_review")
        self.assertEqual(merged["skipped_empty"], 2)
        by_id = {anchor["id"]: anchor for anchor in merged["anchors"]}
        self.assertEqual(by_id["bm:b1"]["note"], "我的想法")
        self.assertEqual(by_id["bm:b1"]["chapterHint"], "第一章")
        self.assertEqual(by_id["bm:b1"]["contextAbstract"], "一句话前后文")
        self.assertEqual(by_id["bm:b1"]["range"], [1, 2])
        self.assertEqual(by_id["bm:b2"]["contextAbstract"], "")
        self.assertEqual(by_id["bm:b1"]["color"], "red")
        self.assertEqual(by_id["bm:b1"]["createdAt"], 1700000000000)

    def test_duplicate_range_only_primary_gets_thought(self):
        bookmark_data = {
            "updated": [
                {"bookmarkId": "b1", "chapterUid": 1, "range": [1, 2], "markText": "同一句", "createTime": 2},
                {"bookmarkId": "b2", "chapterUid": 1, "range": [1, 2], "markText": "同一句", "createTime": 1},
            ]
        }
        review_data = {
            "reviews": [
                {"reviewId": "r1", "chapterUid": 1, "range": [1, 2], "abstract": "同一句", "content": "想法", "createTime": 3}
            ]
        }
        merged = import_service.merge_book_notes(bookmark_data, review_data)
        by_id = {anchor["id"]: anchor for anchor in merged["anchors"]}
        self.assertEqual(by_id["bm:b1"]["note"], "")
        self.assertEqual(by_id["bm:b2"]["note"], "想法")

    def test_chapter_title_prefers_chapter_map(self):
        bookmark_data = {
            "chapters": [{"chapterUid": 1, "title": "章节表标题"}],
            "updated": [],
        }
        review_data = {
            "reviews": [
                {
                    "reviewId": "r1",
                    "chapterUid": 1,
                    "chapterName": "想法简称",
                    "abstract": "",
                    "content": "章节想法",
                    "createTime": 10,
                }
            ]
        }
        merged = import_service.merge_book_notes(bookmark_data, review_data)
        anchor = merged["anchors"][0]
        self.assertEqual(anchor["chapterHint"], "章节表标题")
        self.assertEqual(anchor["contextAbstract"], "")
        self.assertIsNone(anchor["range"])

    def test_unlinked_review_keeps_context_and_range(self):
        bookmark_data = {"chapters": [], "updated": []}
        review_data = {
            "reviews": [
                {
                    "reviewId": "r9",
                    "chapterUid": 2,
                    "range": "3511-3543",
                    "abstract": "一句话",
                    "contextAbstract": "一句话前后文",
                    "content": "想法",
                    "createTime": 10,
                }
            ]
        }
        merged = import_service.merge_book_notes(bookmark_data, review_data)
        anchor = merged["anchors"][0]
        self.assertEqual(anchor["id"], "rv:r9")
        self.assertEqual(anchor["contextAbstract"], "一句话前后文")
        self.assertEqual(anchor["range"], "3511-3543")


class TestWereadGateway(unittest.TestCase):
    def test_rate_limit_after_retries_exhausted(self):
        response = SimpleNamespace(code=429, body=b"{}")

        async def fake_fetch(request, raise_error=False):
            return response

        client = SimpleNamespace(fetch=fake_fetch)
        with mock.patch.object(gateway, "_client", return_value=client), mock.patch.object(
            gateway.asyncio, "sleep", new=mock.AsyncMock()
        ):
            with self.assertRaises(WereadError) as ctx:
                asyncio.run(gateway.call_gateway("wrk-test", "/user/notebooks", retries=1))
        self.assertEqual(ctx.exception.code, "weread.rate_limited")


class TestAnnotationNotesService(unittest.TestCase):
    def test_normalize_variants_and_export(self):
        rows = [
            (
                "cloud-1-epub",
                "wxread-bm:1",
                {
                    "id": "wxread-bm:1",
                    "type": "excerpt",
                    "quote": {"text": "引用一"},
                    "note": "想法一",
                    "chapterHint": "第一章",
                    "color": "blue",
                    "updatedAt": "2026-01-02T03:04:05Z",
                    "createdAt": 1767323045,
                    "source": "wxread",
                },
                1,
                None,
            ),
            (
                "cloud-1-epub",
                "n2",
                {"id": "n2", "type": "bookmark", "text": "", "note": "", "created_at": 1767323045000, "deletedAt": 1},
                2,
                None,
            ),
            (
                "cloud-1-epub",
                "n3",
                {"id": "n3", "type": "annotation", "ranges": [{"text": "甲"}, {"text": "乙"}], "note": "", "updated_at": 1767323046000},
                3,
                None,
            ),
        ]
        notes = [notes_service.normalize_note(row) for row in rows]
        self.assertEqual(notes[0]["quote"], "引用一")
        self.assertEqual(notes[0]["created_at"], 1767323045000)
        self.assertEqual(notes[0]["from_weread"], True)
        self.assertIsNone(notes[1])
        self.assertEqual(notes[2]["quote"], "甲\n乙")
        self.assertEqual(notes[2]["created_at"], 1767323046000)
        self.assertEqual(notes[2]["updated_at"], 1767323046000)

    def test_json_builder_and_filenames(self):
        book = {"book_hash": "cloud-1-epub", "book_id": 1, "title": "界线游戏", "author": "作者", "format": "EPUB"}
        note = {
            "id": "wxread-bm:1",
            "type": "annotation",
            "quote": "原文",
            "note": "想法",
            "chapter_hint": "第一章",
            "color": "",
            "style": "highlight",
            "source": "wxread",
            "from_weread": True,
            "cfi": "epubcfi(/6/4)",
            "created_at": 1767323045000,
            "updated_at": 1767323045000,
            "has_cfi": True,
        }
        payload = notes_service.build_json(book, [note], 1767323045000)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["export_type"], "mybooks.annotations")
        self.assertEqual(payload["book"]["book_id"], 1)
        self.assertEqual(payload["counts"]["annotation"], 1)
        self.assertEqual(payload["notes"][0]["id"], "wxread-bm:1")
        self.assertEqual(payload["notes"][0]["cfi"], "epubcfi(/6/4)")
        self.assertNotIn("has_cfi", payload["notes"][0])
        self.assertEqual(notes_service.export_filename(book), "界线游戏-批注笔记.json")
        self.assertEqual(notes_service.ascii_export_filename("cloud-1-epub"), "annotations-cloud-1-epub.json")


class TestAnnotationsHandler(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        main.CONF["ENABLE_DATA_SYNC"] = True
        MyReaderSyncService._locks.clear()
        MyReaderSyncService._buffer._pending.clear()
        self.fake_user = SimpleNamespace(
            id=1,
            username="tester",
            name="tester",
            admin=False,
            is_admin=False,
            active=True,
            permission="",
        )
        self.user_patch = mock.patch.object(BaseHandler, "get_current_user", return_value=self.fake_user)
        self.user_patch.start()
        self.anti_crawler_patch = mock.patch("webserver.handlers.base.anti_crawler.guard_api_request")
        self.anti_crawler_patch.start()
        self.db = get_db()
        self.db.query(ReadingRecord).filter(ReadingRecord.reader_id == 1).delete(synchronize_session=False)
        self.db.query(WereadConnection).delete(synchronize_session=False)
        self.db.query(WereadBookBinding).delete(synchronize_session=False)
        import_service.reset_state()
        matcher.clear_cache()
        now = 1767323045000
        self.db.add_all(
            [
                ReadingRecord(
                    reader_id=1,
                    book_id=EPUB_BOOK_ID,
                    book_hash="cloud-1-epub",
                    kind="notes",
                    record_id="wxread-bm:1",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={
                        "id": "wxread-bm:1",
                        "type": "annotation",
                        "text": UNIQUE_TEXT,
                        "note": "测试想法",
                        "chapterHint": "第一章",
                        "createdAt": now,
                        "source": "wxread",
                    },
                ),
                ReadingRecord(
                    reader_id=1,
                    book_id=EPUB_BOOK_ID,
                    book_hash="cloud-1-epub",
                    kind="notes",
                    record_id="native-1",
                    uid=1,
                    updated_at=now + 1,
                    deleted_at=None,
                    payload={
                        "id": "native-1",
                        "type": "excerpt",
                        "text": "本地摘录",
                        "createdAt": now + 1,
                        "source": "",
                    },
                ),
            ]
        )
        self.db.commit()

    def tearDown(self):
        self.db.query(ReadingRecord).filter(ReadingRecord.reader_id == 1).delete(synchronize_session=False)
        self.db.query(WereadConnection).delete(synchronize_session=False)
        self.db.query(WereadBookBinding).delete(synchronize_session=False)
        self.db.commit()
        self.user_patch.stop()
        self.anti_crawler_patch.stop()
        super().tearDown()

    def test_books_and_notes_listing(self):
        books = self.json("/api/user/annotations/books")
        self.assertEqual(books["err"], "ok")
        self.assertEqual(books["total"], 1)
        book = books["books"][0]
        self.assertEqual(book["book_hash"], "cloud-1-epub")
        self.assertTrue(book["has_library_book"])
        self.assertEqual(book["book_id"], EPUB_BOOK_ID)
        self.assertEqual(book["total"], 2)
        self.assertEqual(book["counts"]["annotation"], 1)
        self.assertEqual(book["counts"]["excerpt"], 1)

        notes = self.json("/api/user/annotations/notes?book_hash=cloud-1-epub")
        self.assertEqual(notes["err"], "ok")
        self.assertEqual(notes["total"], 2)
        self.assertEqual(notes["imported_count"], 1)
        self.assertEqual(notes["book"]["book_id"], EPUB_BOOK_ID)
        self.assertEqual(notes["book"]["title"], "百年孤独")
        self.assertEqual(notes["limit"], 200)
        self.assertEqual(notes["offset"], 0)
        filtered = self.json("/api/user/annotations/notes?book_hash=cloud-1-epub&type=excerpt")
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["notes"][0]["id"], "native-1")

    def test_books_filter_untitled_and_search(self):
        now = 1767323046000
        self.db.add_all(
            [
                ReadingRecord(
                    reader_id=1,
                    book_id=-1496286458,
                    book_hash="8466032ca60d79d750961efbdbc2942f",
                    kind="notes",
                    record_id="anomaly-local",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={"id": "anomaly-local", "type": "excerpt", "text": "异常摘录", "createdAt": now},
                ),
                ReadingRecord(
                    reader_id=1,
                    book_id=999999,
                    book_hash="cloud-999999-epub",
                    kind="notes",
                    record_id="anomaly-cloud",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={"id": "anomaly-cloud", "type": "excerpt", "text": "异常云端摘录", "createdAt": now},
                ),
                ReadingRecord(
                    reader_id=1,
                    book_id=0,
                    book_hash="local-abc",
                    kind="books",
                    record_id="local-abc",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={"book_hash": "local-abc", "title": "本地有书名", "author": "本地作者", "updated_at": now},
                ),
                ReadingRecord(
                    reader_id=1,
                    book_id=0,
                    book_hash="local-abc",
                    kind="notes",
                    record_id="local-note",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={"id": "local-note", "type": "excerpt", "text": "本地摘录", "createdAt": now},
                ),
            ]
        )
        self.db.commit()

        books = self.json("/api/user/annotations/books")
        self.assertEqual(books["err"], "ok")
        self.assertEqual(books["total"], 2)
        hashes = {book["book_hash"] for book in books["books"]}
        self.assertEqual(hashes, {"cloud-1-epub", "local-abc"})
        local_book = next(book for book in books["books"] if book["book_hash"] == "local-abc")
        self.assertEqual(local_book["title"], "本地有书名")
        self.assertFalse(local_book["has_library_book"])

        filtered = self.json("/api/user/annotations/books?query=百年")
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["query"], "百年")
        self.assertEqual(filtered["books"][0]["book_hash"], "cloud-1-epub")
        none = self.json("/api/user/annotations/books?query=不存在的书")
        self.assertEqual(none["total"], 0)
        self.assertEqual(none["books"], [])
        bad_query = self.json("/api/user/annotations/books?query=" + "a" * 101)
        self.assertEqual(bad_query["err"], "params.invalid")

    def test_books_pagination(self):
        now = 1767323046100
        self.db.add_all(
            [
                ReadingRecord(
                    reader_id=1,
                    book_id=0,
                    book_hash="local-abc",
                    kind="books",
                    record_id="local-abc",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={"book_hash": "local-abc", "title": "第二本书", "updated_at": now},
                ),
                ReadingRecord(
                    reader_id=1,
                    book_id=0,
                    book_hash="local-abc",
                    kind="notes",
                    record_id="local-note",
                    uid=1,
                    updated_at=now,
                    deleted_at=None,
                    payload={"id": "local-note", "type": "excerpt", "text": "本地摘录", "createdAt": now},
                ),
            ]
        )
        self.db.commit()

        first = self.json("/api/user/annotations/books?limit=1&offset=0")
        self.assertEqual(first["total"], 2)
        self.assertTrue(first["has_more"])
        self.assertEqual(len(first["books"]), 1)
        self.assertEqual(first["books"][0]["book_hash"], "local-abc")
        second = self.json("/api/user/annotations/books?limit=1&offset=1")
        self.assertEqual(second["total"], 2)
        self.assertFalse(second["has_more"])
        self.assertEqual(second["books"][0]["book_hash"], "cloud-1-epub")
        filtered = self.json("/api/user/annotations/books?query=第二&limit=1&offset=0")
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["books"][0]["book_hash"], "local-abc")
        bad_limit = self.json("/api/user/annotations/books?limit=0")
        self.assertEqual(bad_limit["err"], "params.invalid")
        bad_offset = self.json("/api/user/annotations/books?offset=-1")
        self.assertEqual(bad_offset["err"], "params.invalid")

    def test_export_json_and_errors(self):
        res = self.fetch("/api/user/annotations/export?book_hash=cloud-1-epub&format=json")
        self.assertEqual(res.code, 200)
        self.assertEqual(res.headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(res.headers.get("Cache-Control"), "no-store")
        disposition = res.headers.get("Content-Disposition", "")
        self.assertIn("attachment", disposition)
        self.assertIn("filename*=UTF-8''", disposition)
        self.assertIn(".json", disposition)
        payload = json.loads(res.body.decode("utf-8"))
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["export_type"], "mybooks.annotations")
        self.assertEqual(payload["book"]["title"], "百年孤独")
        self.assertEqual(payload["counts"]["annotation"], 1)
        self.assertEqual(payload["counts"]["excerpt"], 1)
        self.assertTrue(any(note["note"] == "测试想法" for note in payload["notes"]))
        self.assertTrue(any(note["type"] == "excerpt" for note in payload["notes"]))

        legacy = self.json("/api/user/annotations/export?book_hash=cloud-1-epub&format=md")
        self.assertEqual(legacy["err"], "params.invalid")
        empty = self.json("/api/user/annotations/export?book_hash=cloud-1-epub&type=bookmark")
        self.assertEqual(empty["err"], "annotations.no_notes")
        bad = self.json("/api/user/annotations/export?book_hash=bad/hash")
        self.assertEqual(bad["err"], "params.invalid")

    def test_export_requires_login_json(self):
        with mock.patch("webserver.handlers.base.BaseHandler.current_user", new_callable=mock.PropertyMock) as current:
            current.return_value = None
            data = self.json("/api/user/annotations/export?book_hash=cloud-1-epub")
        self.assertEqual(data["err"], "user.need_login")

    def test_weread_input_validation(self):
        bad_preview = self.json(
            "/api/user/weread/import",
            method="POST",
            body=json.dumps({"preview_id": "a" * 65}),
        )
        self.assertEqual(bad_preview["err"], "params.invalid")
        bad_chars = self.json(
            "/api/user/weread/import",
            method="POST",
            body=json.dumps({"preview_id": "bad/id"}),
        )
        self.assertEqual(bad_chars["err"], "params.invalid")
        long_hash = self.json(
            "/api/user/weread/clear",
            method="POST",
            body=json.dumps({"book_hash": "a" * 65}),
        )
        self.assertEqual(long_hash["err"], "params.invalid")

    def test_weread_status_and_connect(self):
        status = self.json("/api/user/weread/status")
        self.assertEqual(status["err"], "ok")
        self.assertTrue(status["enabled"])
        self.assertEqual(status["state"], "none")
        bad = self.json("/api/user/weread/connect", method="POST", body=json.dumps({"api_key": "x"}))
        self.assertEqual(bad["err"], "weread.invalid_key")

        async def fake_validate(key):
            self.assertEqual(key, "wrk-1234567890abcdef")
            return {"notice": ""}

        with mock.patch.object(gateway, "validate_api_key", side_effect=fake_validate):
            rsp = self.json(
                "/api/user/weread/connect",
                method="POST",
                body=json.dumps({"api_key": "wrk-1234567890abcdef"}),
            )
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["state"], "connected")
        self.assertEqual(rsp["mask"], "wrk-****cdef")
        conn = self.db.query(WereadConnection).filter(WereadConnection.reader_id == 1).one()
        self.assertNotIn("wrk-1234567890abcdef", conn.key_ciphertext)
        self.assertEqual(secret_box.decrypt(conn.key_ciphertext), "wrk-1234567890abcdef")

    def test_weread_notebooks_matches_library_book(self):
        async def fake_validate(key):
            return {"notice": ""}

        with mock.patch.object(gateway, "validate_api_key", side_effect=fake_validate):
            self.json(
                "/api/user/weread/connect",
                method="POST",
                body=json.dumps({"api_key": "wrk-1234567890abcdef"}),
            )

        async def fake_page(key, count=20, last_sort=None):
            return {
                "books": [
                    {
                        "bookId": "WB_1",
                        "book": {"title": "百年孤独", "author": "加西亚·马尔克斯", "cover": "https://example.com/c.jpg"},
                        "noteCount": 1,
                        "reviewCount": 1,
                        "bookmarkCount": 1,
                        "readingProgress": 50,
                        "sort": 100,
                    }
                ],
                "has_more": False,
                "total_book_count": 1,
                "total_note_count": 2,
                "notice": "测试提示",
            }

        with mock.patch.object(gateway, "fetch_notebooks_page", side_effect=fake_page):
            rsp = self.json("/api/user/weread/notebooks?count=20")
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["total_book_count"], 1)
        self.assertEqual(rsp["notice"], "测试提示")
        book = rsp["books"][0]
        self.assertEqual(book["weread_book_id"], "WB_1")
        self.assertEqual(book["match"]["status"], "matched")
        self.assertEqual(book["match"]["book_id"], EPUB_BOOK_ID)
        self.assertEqual(book["match"]["book"]["title"], "百年孤独")

        with mock.patch.object(gateway, "fetch_notebooks_page", side_effect=WereadError("weread.auth_failed", "bad")):
            failed = self.json("/api/user/weread/notebooks?count=20")
        self.assertEqual(failed["err"], "weread.auth_failed")
        status = self.json("/api/user/weread/status")
        self.assertEqual(status["state"], "invalid")

    def test_weread_notebooks_cursor_progress_and_stall(self):
        async def fake_validate(key):
            return {"notice": ""}

        with mock.patch.object(gateway, "validate_api_key", side_effect=fake_validate):
            self.json(
                "/api/user/weread/connect",
                method="POST",
                body=json.dumps({"api_key": "wrk-1234567890abcdef"}),
            )

        async def fake_page(key, count=20, last_sort=None):
            if last_sort is None:
                return {
                    "books": [
                        {
                            "bookId": "WB_1",
                            "book": {"title": "界线游戏", "author": "中山七里"},
                            "sort": 1695130020,
                        }
                    ],
                    "has_more": True,
                    "total_book_count": 2,
                    "total_note_count": 3,
                    "notice": "",
                }
            if int(last_sort) == 1695130020:
                return {
                    "books": [
                        {
                            "bookId": "WB_2",
                            "book": {"title": "第二页书", "author": "作者"},
                            "sort": 1654134997,
                        }
                    ],
                    "has_more": False,
                    "total_book_count": 2,
                    "total_note_count": 3,
                    "notice": "",
                }
            return {
                "books": [
                    {
                        "bookId": "WB_3",
                        "book": {"title": "停滞页", "author": "作者"},
                        "sort": int(last_sort),
                    }
                ],
                "has_more": True,
                "total_book_count": 3,
                "total_note_count": 4,
                "notice": "",
            }

        with mock.patch.object(gateway, "fetch_notebooks_page", side_effect=fake_page):
            first = self.json("/api/user/weread/notebooks?count=20")
            self.assertEqual(first["err"], "ok")
            self.assertEqual(first["next_last_sort"], 1695130020)
            second = self.json("/api/user/weread/notebooks?count=20&last_sort=1695130020")
            self.assertEqual(second["err"], "ok")
            self.assertEqual(second["books"][0]["weread_book_id"], "WB_2")
            stalled = self.json("/api/user/weread/notebooks?count=20&last_sort=1654134997")
            self.assertEqual(stalled["err"], "weread.cursor_stalled")

    def test_weread_preview_and_import_and_clear(self):
        async def fake_validate(key):
            return {"notice": ""}

        with mock.patch.object(gateway, "validate_api_key", side_effect=fake_validate):
            self.json(
                "/api/user/weread/connect",
                method="POST",
                body=json.dumps({"api_key": "wrk-1234567890abcdef"}),
            )

        async def fake_anchors(key, book_id):
            return {
                "anchors": [
                    {
                        "id": "bm:1",
                        "text": UNIQUE_TEXT,
                        "chapterHint": "第一章",
                        "note": "导入想法",
                        "color": "yellow",
                        "style": "highlight",
                        "createdAt": 1767323045000,
                        "source": "wxread",
                        "kind": "note",
                    }
                ],
                "kinds": {"highlight": 0, "note": 1, "chapter_comment": 0, "book_review": 0},
                "skipped_empty": 0,
                "review_pages": 1,
                "notice": "",
            }

        book_stub = mock.AsyncMock(return_value={"id": EPUB_BOOK_ID, "title": "百年孤独"})
        with mock.patch.object(import_service, "fetch_anchors", side_effect=fake_anchors), mock.patch.object(
            BaseHandler, "get_book_async", new=book_stub
        ):
            preview = self.json(
                "/api/user/weread/preview",
                method="POST",
                body=json.dumps({"weread_book_id": "WB_1", "book_id": EPUB_BOOK_ID, "on_ambiguous": "error"}),
            )
            self.assertEqual(preview["err"], "ok", preview)
            self.assertEqual(preview["summary"]["ok"], 1)
            preview_id = preview["preview_id"]
            imported = self.json("/api/user/weread/import", method="POST", body=json.dumps({"preview_id": preview_id}))
        self.assertEqual(imported["err"], "ok", imported)
        self.assertEqual(imported["imported"], 1)
        self.assertGreaterEqual(imported["pushed"], 1)
        binding = self.db.query(WereadBookBinding).filter(WereadBookBinding.reader_id == 1).one_or_none()
        self.assertIsNotNone(binding)
        self.assertEqual(binding.method, "saved")

        notes = self.json("/api/user/annotations/notes?book_hash=cloud-1-epub")
        imported_notes = [note for note in notes["notes"] if note["from_weread"]]
        self.assertEqual(len(imported_notes), 1)
        self.assertEqual(imported_notes[0]["note"], "导入想法")

        cleared = self.json("/api/user/weread/clear", method="POST", body=json.dumps({"book_hash": "cloud-1-epub"}))
        self.assertEqual(cleared["err"], "ok")
        self.assertEqual(cleared["cleared"], 1)
        notes_after = self.json("/api/user/annotations/notes?book_hash=cloud-1-epub")
        self.assertEqual(notes_after["imported_count"], 0)
        self.assertEqual(notes_after["total"], 1)


if __name__ == "__main__":
    unittest.main()
