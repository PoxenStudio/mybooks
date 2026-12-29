#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""设置 → 系统与性能 → 数据导出（xlsx / CSV zip）的离线单测。"""

import asyncio
import csv
import datetime
import io
import json
import os
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import models
from webserver.base import data_export
from webserver.handlers.admin import AdminDataExport, routes
from webserver.models import (
    Authors,
    BookAssociation,
    BookList,
    BookListBook,
    BookListLike,
    BookReadingStats,
    BookReview,
    BookShare,
    BookVisit,
    Device,
    ExpectedItem,
    Item,
    KoreaderPosition,
    ManualReadingLog,
    Memo,
    Message,
    Reader,
    ReaderLog,
    ReaderPaidBook,
    Reading,
    ReadingRecord,
    ReadingState,
    StickyItem,
)

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
TZ_UTC8 = datetime.timezone(datetime.timedelta(hours=8))
SECRETS = [
    "hash-secret-value",
    "guid-secret-value",
    "reset-secret-value",
    "podcast-secret-value",
    "share-secret-token",
    "share-secret-password",
    "ftp-secret-password",
]


class FakeCache:
    def all_book_ids(self):
        return {100, 101}


class FakeCalibreDB:
    """字段形状对齐真实 calibre 7.6 get_data_as_dict 探针结果。"""

    def __init__(self, tmpdir):
        self.epub_path = os.path.join(tmpdir, "book.epub")
        self.pdf_path = os.path.join(tmpdir, "book.pdf")
        with open(self.epub_path, "wb") as f:
            f.write(b"0123456789")
        with open(self.pdf_path, "wb") as f:
            f.write(b"x" * 20)
        self.field_metadata = {
            "title": {"is_custom": False},
            "#category": {"is_custom": True, "colnum": 1, "name": "Book Category", "label": "category", "datatype": "text"},
            "#word_count": {"is_custom": True, "colnum": 2, "name": "Word Count", "label": "word_count", "datatype": "int"},
            "#book_type": {"is_custom": True, "colnum": 3, "name": "Book Type", "label": "book_type", "datatype": "int"},
            "#shelf": {"is_custom": True, "colnum": 4, "name": "Bookshelf", "label": "shelf", "datatype": "text"},
            "#series_x": {"is_custom": True, "colnum": 5, "name": "系列", "label": "series_x", "datatype": "series"},
            "#series_x_index": {"is_custom": True, "colnum": None, "name": "系列", "label": "series_x", "datatype": "float"},
            "#when": {"is_custom": True, "colnum": 6, "name": "录入时间", "label": "when", "datatype": "datetime"},
            "#shelves": {
                "is_custom": True, "colnum": 7, "name": "书架", "label": "shelves", "datatype": "text",
                "is_multiple": {"cache_to_list": "|", "ui_to_list": ",", "list_to_ui": ", "},
            },
            "#read": {"is_custom": True, "colnum": 8, "name": "已读", "label": "read", "datatype": "bool"},
        }
        now = datetime.datetime(2026, 1, 2, 3, 4, 5)
        self.rows = [
            {
                "id": 100,
                "title": "测试 <书> & 名",
                "sort": "测试",
                "authors": ["作者A", "作者B"],
                "author_sort": "作者A",
                "series": "丛书一",
                "series_index": 2.0,
                "publisher": "出版社",
                "pubdate": datetime.datetime(2020, 5, 1, 0, 0, tzinfo=TZ_UTC8),
                "tags": ["奇幻", "冒险"],
                "languages": "zho",
                "rating": 8,
                "isbn": "9780000000001",
                "identifiers": "isbn:9780000000001,douban:123",
                "comments": "<p>第一段</p><p>第二段 &amp; 更多</p>",
                "formats": [self.epub_path, self.pdf_path],
                "available_formats": ["EPUB", "PDF"],
                "uuid": "uuid-100",
                "timestamp": now,
                "last_modified": now,
                1: "小说",
                2: 275188,
                3: 0,
                4: "Shelf A",
                5: "系列一",
                "5_index": 3.5,
                6: datetime.datetime(2024, 5, 5, 23, 8, 9, tzinfo=datetime.timezone.utc),
                7: "Shelf A|Shelf B",
                8: True,
            },
            {
                "id": 101,
                "title": "第二本",
                "sort": "第二本",
                "authors": ["作者C"],
                "author_sort": "作者C",
                "series": None,
                "series_index": 1.0,
                "publisher": "",
                "pubdate": datetime.datetime(101, 1, 1, 8, 0, tzinfo=TZ_UTC8),
                "tags": [],
                "languages": "",
                "rating": None,
                "isbn": "",
                "identifiers": None,
                "comments": None,
                "formats": [],
                "available_formats": [],
                "uuid": "uuid-101",
                "timestamp": now,
                "last_modified": now,
                1: None,
                2: 0,
                3: 1,
                4: None,
                5: None,
                6: None,
                7: None,
                8: False,
            },
        ]

    def get_data_as_dict(self, ids=None):
        if ids is None:
            return list(self.rows)
        wanted = set(ids)
        return [row for row in self.rows if row["id"] in wanted]


class ExportTestBase(unittest.TestCase):
    def setUp(self):
        tz_patcher = mock.patch.object(
            data_export.site_time, "get_tzinfo", return_value=TZ_UTC8
        )
        tz_patcher.start()
        self.addCleanup(tz_patcher.stop)
        server_tz_patcher = mock.patch.object(
            data_export, "_server_tzinfo", return_value=TZ_UTC8
        )
        server_tz_patcher.start()
        self.addCleanup(server_tz_patcher.stop)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        engine = create_engine("sqlite://")
        self.session = scoped_session(sessionmaker(bind=engine, autoflush=True, autocommit=False))
        models.bind_session(self.session)
        models.Base.metadata.create_all(engine)
        self._seed_session()
        self.calibre_db = FakeCalibreDB(self.tmpdir.name)
        self.calibre_data = data_export.collect_calibre_books(self.calibre_db, FakeCache())
        self.tables = data_export.collect_all_tables(self.session, self.calibre_data)

    def tearDown(self):
        self.session.remove()

    def _seed_session(self):
        now = datetime.datetime(2026, 6, 1, 12, 0, 0)  # 服务器本地 naive 时间
        utc_now = datetime.datetime(2026, 6, 1, 4, 0, 0)  # UTC naive（站点 UTC+8 → 12:00:00）
        alice = Reader()
        alice.id = 1
        alice.username = "alice"
        alice.name = "Alice"
        alice.email = "alice@example.com"
        alice.admin = True
        alice.active = True
        alice.permission = "D"
        alice.password = "hash-secret-value"
        alice.salt = "__bcrypt__"
        alice.guid = "guid-secret-value"
        alice.reset_token_hash = "reset-secret-value"
        alice.podcast_token = "podcast-secret-value"
        alice.create_time = now
        alice.update_time = now
        alice.access_time = now
        alice.total_reading_seconds = 7200
        alice.download_count = 3
        alice.push_count = 2
        alice.allow_statistic = True
        alice.show_home_recommendations = False
        alice.allow_review = True
        bob = Reader()
        bob.id = 2
        bob.username = "bob"
        bob.name = "Bob"
        bob.email = "bob@example.com"
        bob.admin = False
        bob.active = False
        bob.password = "hash-secret-value"
        bob.salt = "__bcrypt__"
        bob.create_time = now
        bob.update_time = now
        bob.access_time = now
        bob.total_reading_seconds = 0
        bob.download_count = 0
        bob.push_count = 0
        bob.allow_statistic = False
        bob.show_home_recommendations = True
        bob.allow_review = True
        self.session.add_all([alice, bob])
        self.session.flush()

        item = Item()
        item.book_id = 100
        item.collector_id = 1
        item.count_guest = 5
        item.count_visit = 7
        item.count_download = 9
        item.sole = True
        item.src_path = "/src/book.epub"
        item.create_time = now
        self.session.add(item)

        state = ReadingState(book_id=100, reader_id=1)
        state.favorite = 1
        state.favorite_date = now
        state.wants = 1
        state.wants_date = now
        state.read_state = 2
        state.read_date = now
        state.online_read = 1
        state.download = 1
        self.session.add(state)

        self.session.add(Reading(1, 100, Reading.ACTION_READ, Reading.PROTOCOL_APP, start_time=utc_now, duration=1800, date=now.date()))
        self.session.add(Reading(1, 100, Reading.ACTION_DOWNLOAD, Reading.PROTOCOL_WEB, start_time=utc_now, duration=0, date=now.date()))
        self.session.add(BookReadingStats(
            reader_id=1, book_id=100, format="epub", state=BookReadingStats.STATE_FINISHED,
            total_seconds=3600, progress_current=100, progress_total=200, progress_percent=50.5,
            start_time=utc_now, finish_time=utc_now, start_count=2, create_time=utc_now, update_time=utc_now,
        ))
        self.session.add(ManualReadingLog(
            reader_id=1, book_id=100, format="epub", date=now.date(), start_time="08:00",
            end_time="08:30", duration_seconds=1800, create_time=utc_now, update_time=utc_now,
        ))
        self.session.add(BookReview(
            reader_id=1, book_id=100, rating=9, comment="很好看", status=BookReview.STATUS_APPROVED,
            prev_status=None, create_time=now, update_time=now, deleted_at=None,
        ))
        booklist = BookList(reader_id=1, name="我的书单", description="desc", color="marine", is_public=True)
        booklist.is_sticky = True
        booklist.sticky_order = 1
        booklist.guest_read = True
        booklist.view_count = 11
        booklist.like_count = 1
        booklist.book_count = 1
        booklist.create_time = now
        booklist.update_time = now
        self.session.add(booklist)
        self.session.flush()
        self.session.add(BookListBook(booklist_id=booklist.id, book_id=100))
        self.session.add(BookListLike(booklist_id=booklist.id, reader_id=2))
        self.session.add(ExpectedItem(reader_id=2, title="求书", author="作者X", publisher="出版社Y"))
        memo = Memo(reader_id=1, memo="建议内容", memo_type=Memo.MEMO_TYPE_BOOK_REQUEST, stage=Memo.STAGE_NEW)
        memo.reply = "已处理"
        self.session.add(memo)
        self.session.add(Message(1, "info", "消息内容"))
        self.session.add(BookVisit(reader_id=1, book_id=100, visit_time=now))
        share = BookShare(
            book_id=100, token="share-secret-token", creator_id=1, password="share-secret-password",
            allow_read=True, allow_download=False,
            expire_time=now + datetime.timedelta(days=1), max_views=10,
        )
        share.view_count = 2
        self.session.add(share)
        self.session.add(Authors(name="作者A", sort="作者A", bio="作者简介", region="CN", avatar="http://a.png"))
        device = Device(
            reader_id=1, name="Kindle", device_type="ftp", ip="1.2.3.4", port=21, schema="http",
            mailbox=json.dumps({"username": "ftpuser", "password": "ftp-secret-password", "path": "/books"}),
        )
        device.create_time = now
        device.update_time = now
        self.session.add(device)
        self.session.add(KoreaderPosition(
            reader_id=1, book_id=100, format="epub", xpointer="/1/2", percent=42.5,
            client_updated_at=1700000000000, device_id="dev1", device_name="Kobo", update_time=utc_now,
        ))
        self.session.add(ReadingRecord(
            reader_id=1, book_hash="cloud-100-epub", book_id=100, kind=ReadingRecord.KIND_NOTES,
            record_id="n1", uid=1, payload={"text": "笔记"}, updated_at=1700000000000, deleted_at=0,
        ))
        paid = ReaderPaidBook(reader_id=1, book_id=100, order_id="order-1", price=100)
        paid.create_time = now
        self.session.add(paid)
        self.session.add(StickyItem(reader_id=1, item_type=0, value="作者A"))
        self.session.add(BookAssociation(
            link_id=1, book_id=100, related_book_id=101, category="续集", create_time=now,
        ))
        log = ReaderLog(reader_id=1, action=ReaderLog.ACTION_LOGIN, operator_id=1, revision="v1")
        log.set_extra("ip", "1.2.3.4")
        self.session.add(log)
        self.session.commit()

    def table(self, name):
        for table in self.tables:
            if table.name == name:
                return table
        self.fail("missing table %s" % name)

    def row_dict(self, table_name, predicate):
        table = self.table(table_name)
        for row in table.rows:
            values = dict(zip(table.headers, row))
            if predicate(values):
                return values
        self.fail("row not found in %s" % table_name)


class TestDataTables(ExportTestBase):
    def test_table_names_and_order(self):
        names = [table.name for table in self.tables]
        self.assertEqual(
            names,
            [
                "图书", "用户", "阅读状态", "阅读记录", "分格式阅读统计", "阅读时长补录",
                "书评", "书单", "书单条目", "书单点赞", "缺书登记", "网站留言", "站内消息",
                "书籍浏览记录", "分享链接", "作者信息", "阅读设备", "KOReader阅读进度",
                "阅读器同步记录", "付费记录", "置顶项目", "关联书籍", "读者日志",
            ],
        )

    def test_all_headers_unique_and_nonempty(self):
        for table in self.tables:
            self.assertTrue(table.headers, table.name)
            self.assertEqual(
                len(table.headers), len(set(table.headers)),
                "%s has duplicate headers: %s" % (table.name, table.headers),
            )
            for header in table.headers:
                self.assertTrue(isinstance(header, str) and header.strip(), table.name)

    def test_books_full_fields(self):
        table = self.table("图书")
        for header in ["书籍ID", "书名", "作者", "简介", "格式", "文件数", "文件总大小（字节）", "文件路径"]:
            self.assertIn(header, table.headers)
        for header in [
            "书籍分类", "正文字数", "书籍类型", "Bookshelf", "系列",
            "录入时间", "书架", "已读", "采集者", "访客计数", "私藏",
        ]:
            self.assertIn(header, table.headers)
        self.assertNotIn("系列_序号", table.headers)
        row = self.row_dict("图书", lambda r: r["书籍ID"] == 100)
        self.assertEqual("测试 <书> & 名", row["书名"])
        self.assertEqual("作者A, 作者B", row["作者"])
        self.assertEqual("丛书一", row["丛书"])
        self.assertEqual(2, row["丛书序号"])
        self.assertEqual("2020-05-01", row["出版日期"])
        self.assertEqual("isbn:9780000000001,douban:123", row["标识符"])
        self.assertEqual("第一段\n第二段 & 更多", row["简介"])
        self.assertEqual("EPUB/PDF", row["格式"])
        self.assertEqual(2, row["文件数"])
        self.assertEqual(30, row["文件总大小（字节）"])
        self.assertEqual(self.calibre_db.epub_path + "\n" + self.calibre_db.pdf_path, row["文件路径"])
        self.assertEqual("小说", row["书籍分类"])
        self.assertEqual(275188, row["正文字数"])
        self.assertEqual("电子书", row["书籍类型"])
        self.assertEqual("Shelf A", row["Bookshelf"])
        self.assertEqual("系列一 [3.5]", row["系列"])
        self.assertEqual("2024-05-06 07:08:09", row["录入时间"])
        self.assertEqual("Shelf A, Shelf B", row["书架"])
        self.assertEqual("是", row["已读"])
        self.assertEqual("alice", row["采集者"])
        self.assertEqual(5, row["访客计数"])
        self.assertEqual(7, row["阅读人数"])
        self.assertEqual(9, row["下载推送次数"])
        self.assertEqual("是", row["私藏"])
        self.assertEqual("/src/book.epub", row["源路径"])
        self.assertEqual("9780000000001", row["ISBN"])

        second = self.row_dict("图书", lambda r: r["书籍ID"] == 101)
        self.assertEqual("", second["丛书"])
        self.assertEqual("", second["丛书序号"])
        self.assertEqual("", second["出版日期"])  # calibre 101-01-01 哨兵 → 空
        self.assertEqual("实体书", second["书籍类型"])
        self.assertEqual("否", second["已读"])
        self.assertEqual("", second["录入时间"])
        self.assertEqual(0, second["文件数"])
        self.assertEqual(0, second["文件总大小（字节）"])
        self.assertEqual("", second["采集者"])
        self.assertEqual(0, second["访客计数"])

    def test_pubdate_keeps_calendar_date_in_other_site_timezones(self):
        """calibre 的 pubdate 已是本地 aware datetime，导出保留其日历日。"""
        timezones = [
            datetime.timezone.utc,
            datetime.timezone(datetime.timedelta(hours=-5)),
            datetime.timezone(datetime.timedelta(hours=9)),
        ]
        for tz in timezones:
            with mock.patch.object(data_export.site_time, "get_tzinfo", return_value=tz):
                tables = data_export.collect_all_tables(self.session, self.calibre_data)
            books = next(table for table in tables if table.name == "图书")
            rows = [dict(zip(books.headers, values)) for values in books.rows]
            first = next(row for row in rows if row["书籍ID"] == 100)
            second = next(row for row in rows if row["书籍ID"] == 101)
            self.assertEqual("2020-05-01", first["出版日期"], tz)
            self.assertEqual("", second["出版日期"], tz)

    def test_user_fields_and_no_secrets(self):
        row = self.row_dict("用户", lambda r: r["用户ID"] == 1)
        self.assertEqual("alice", row["用户名"])
        self.assertEqual("Alice", row["昵称"])
        self.assertEqual("alice@example.com", row["邮箱"])
        self.assertEqual("是", row["管理员"])
        self.assertEqual("启用", row["状态"])
        self.assertEqual(7200, row["累计阅读时长（秒）"])
        self.assertEqual(2.0, row["累计阅读时长（小时）"])
        self.assertEqual("是", row["采集阅读统计"])
        self.assertEqual("否", row["首页展示推荐"])
        self.assertEqual("是", row["允许书评"])
        bob = self.row_dict("用户", lambda r: r["用户ID"] == 2)
        self.assertEqual("已禁用", bob["状态"])
        self.assertEqual("否", bob["管理员"])
        self.assertEqual("否", bob["采集阅读统计"])

    def test_related_tables(self):
        state = self.row_dict("阅读状态", lambda r: r["书籍ID"] == 100)
        self.assertEqual("alice", state["用户名"])
        self.assertEqual("测试 <书> & 名", state["书名"])
        self.assertEqual("已读完", state["阅读状态"])
        self.assertEqual("是", state["收藏"])
        self.assertEqual("是", state["想读"])

        readings = self.table("阅读记录")
        self.assertEqual(2, len(readings.rows))
        read_row = self.row_dict("阅读记录", lambda r: r["行为"] == "阅读")
        self.assertEqual("App", read_row["入口"])
        self.assertEqual(1800, read_row["时长（秒）"])
        self.assertEqual("2026-06-01 12:00:00", read_row["开始时间"])
        download_row = self.row_dict("阅读记录", lambda r: r["行为"] == "下载")
        self.assertEqual("网页", download_row["入口"])
        self.assertEqual("2026-06-01 12:00:00", download_row["开始时间"])

        stats = self.row_dict("分格式阅读统计", lambda r: r["书籍ID"] == 100)
        self.assertEqual("已完成", stats["状态"])
        self.assertEqual(3600, stats["累计时长（秒）"])
        self.assertEqual(50.5, stats["进度百分比"])
        self.assertEqual("alice", stats["用户名"])
        self.assertEqual("2026-06-01 12:00:00", stats["开始时间"])
        self.assertEqual("2026-06-01 12:00:00", stats["完成时间"])

        manual = self.row_dict("阅读时长补录", lambda r: r["书籍ID"] == 100)
        self.assertEqual("08:00", manual["开始时间"])
        self.assertEqual(1800, manual["时长（秒）"])
        self.assertEqual("2026-06-01 12:00:00", manual["创建时间"])

        review = self.row_dict("书评", lambda r: r["书籍ID"] == 100)
        self.assertEqual(9, review["评分"])
        self.assertEqual("很好看", review["评论"])
        self.assertEqual("已通过", review["状态"])

        booklist = self.row_dict("书单", lambda r: r["名称"] == "我的书单")
        self.assertEqual("alice", booklist["用户名"])
        self.assertEqual("是", booklist["公开"])
        self.assertEqual(11, booklist["浏览次数"])

        item = self.row_dict("书单条目", lambda r: r["书单名称"] == "我的书单")
        self.assertEqual("测试 <书> & 名", item["书名"])

        like = self.row_dict("书单点赞", lambda r: r["书单名称"] == "我的书单")
        self.assertEqual("bob", like["用户名"])

        expected = self.row_dict("缺书登记", lambda r: r["书名"] == "求书")
        self.assertEqual("bob", expected["用户名"])
        self.assertEqual("求书", expected["书名"])

        memo = self.row_dict("网站留言", lambda r: r["内容"] == "建议内容")
        self.assertEqual("求书", memo["类型"])
        self.assertEqual("已处理", memo["回复"])
        self.assertEqual("待处理", memo["状态"])

        message = self.row_dict("站内消息", lambda r: r["标题"] is not None)
        self.assertEqual("消息内容", message["内容"])
        self.assertEqual("alice", message["用户名"])

        visit = self.row_dict("书籍浏览记录", lambda r: r["书籍ID"] == 100)
        self.assertEqual("alice", visit["用户名"])
        self.assertEqual("测试 <书> & 名", visit["书名"])

        share = self.row_dict("分享链接", lambda r: r["书籍ID"] == 100)
        self.assertEqual("alice", share["创建者"])
        self.assertEqual("有效", share["状态"])
        share_table = self.table("分享链接")
        self.assertFalse(any("token" in h.lower() or "password" in h.lower() or h == "密码" for h in share_table.headers))

        author = self.row_dict("作者信息", lambda r: r["姓名"] == "作者A")
        self.assertEqual("作者简介", author["简介"])

        device = self.row_dict("阅读设备", lambda r: r["名称"] == "Kindle")
        self.assertEqual("alice", device["用户名"])
        self.assertIn("***", device["邮箱/配置"])
        self.assertNotIn("ftp-secret-password", device["邮箱/配置"])

        koreader = self.row_dict("KOReader阅读进度", lambda r: r["书籍ID"] == 100)
        self.assertEqual(42.5, koreader["进度百分比"])
        self.assertEqual("Kobo", koreader["设备名称"])
        self.assertEqual("2023-11-15 06:13:20", koreader["客户端更新时间"])
        self.assertEqual("2026-06-01 12:00:00", koreader["更新时间"])
        self.assertIn("位置指针", koreader)

        sync = self.row_dict("阅读器同步记录", lambda r: r["书籍哈希"] == "cloud-100-epub")
        self.assertEqual("笔记", sync["类型"])
        self.assertEqual({"text": "笔记"}, json.loads(sync["内容"]))
        self.assertEqual("2023-11-15 06:13:20", sync["更新时间"])
        self.assertEqual("", sync["删除时间"])
        self.assertEqual(1, sync["数据UID"])

        paid = self.row_dict("付费记录", lambda r: r["订单ID"] == "order-1")
        self.assertEqual(100, paid["价格"])

        sticky = self.row_dict("置顶项目", lambda r: r["内容"] == "作者A")
        self.assertEqual("作者", sticky["类型"])

        assoc = self.row_dict("关联书籍", lambda r: r["书籍ID"] == 100)
        self.assertEqual(1, assoc["链接ID"])
        self.assertEqual("测试 <书> & 名", assoc["书名"])
        self.assertEqual(101, assoc["关联书籍ID"])
        self.assertEqual("第二本", assoc["关联书名"])
        self.assertEqual("续集", assoc["分类"])
        self.assertEqual("2026-06-01 12:00:00", assoc["创建时间"])

        log = self.row_dict("读者日志", lambda r: r["操作"] == "登录")
        self.assertEqual("alice", log["用户名"])
        self.assertEqual("alice", log["操作者"])
        self.assertEqual("v1", log["版本"])
        self.assertEqual({"ip": "1.2.3.4"}, json.loads(log["扩展信息"]))

    def test_server_local_and_utc_columns_unify_to_site_timezone(self):
        utc = datetime.timezone.utc
        with mock.patch.object(data_export.site_time, "get_tzinfo", return_value=utc):
            tables = data_export.collect_all_tables(self.session, self.calibre_data)
        by_name = {table.name: table for table in tables}
        user_header = by_name["用户"].headers
        alice = next(
            dict(zip(user_header, row)) for row in by_name["用户"].rows if row[0] == 1
        )
        self.assertEqual("2026-06-01 04:00:00", alice["注册时间"])
        reading_header = by_name["阅读记录"].headers
        reading = next(
            dict(zip(reading_header, row))
            for row in by_name["阅读记录"].rows
            if row[0] == 1
        )
        self.assertEqual("2026-06-01 04:00:00", reading["开始时间"])

    def test_no_sensitive_values_leak(self):
        all_text = []
        for table in self.tables:
            all_text.extend(str(h) for h in table.headers)
            for row in table.rows:
                all_text.extend(data_export._scalar_text(value) for value in row)
        blob = "\n".join(all_text)
        for secret in SECRETS:
            self.assertNotIn(secret, blob)

    def test_empty_library(self):
        class EmptyCache:
            def all_book_ids(self):
                return set()

        class EmptyDB:
            field_metadata = {}

            def get_data_as_dict(self, ids=None):
                return []

        data = data_export.collect_calibre_books(EmptyDB(), EmptyCache())
        self.assertEqual(data["headers"], data_export.BOOK_BASE_HEADERS)
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["book_titles"], {})
        tables = data_export.collect_all_tables(self.session, data)
        self.assertEqual(0, len(tables[0].rows))
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(data_export.build_xlsx(tables))))
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(data_export.build_csv_zip(tables))))


class TestHelpers(unittest.TestCase):
    def test_html_to_text_keeps_literal_angles(self):
        self.assertEqual("第一段\n第二段 & 更多", data_export.html_to_text("<p>第一段</p><p>第二段 &amp; 更多</p>"))
        self.assertEqual("1 < 2 > 0", data_export.html_to_text("1 < 2 > 0"))
        self.assertEqual("1 < 2 > 0", data_export.html_to_text("<p>1 < 2 &gt; 0</p>"))
        self.assertEqual("x<y", data_export.html_to_text("x<y"))
        self.assertEqual("a < b", data_export.html_to_text("a < b"))
        self.assertEqual("a\nb", data_export.html_to_text("a<br>b"))
        self.assertEqual("# 标题\n- 列表", data_export.html_to_text("# 标题\n- 列表"))
        self.assertEqual("", data_export.html_to_text(None))

    def test_ms_text(self):
        with mock.patch.object(data_export.site_time, "get_tzinfo", return_value=TZ_UTC8):
            self.assertEqual("", data_export._ms_text(None))
            self.assertEqual("", data_export._ms_text(0))
            self.assertEqual("", data_export._ms_text("0"))
            self.assertEqual("2023-11-15 06:13:20", data_export._ms_text(1700000000000))
            self.assertEqual("2023-11-15 06:13:20", data_export._ms_text("1700000000000"))

    def test_csv_cell_formula_and_truncation(self):
        self.assertEqual("'  =1+1", data_export._csv_cell_text("  =1+1"))
        self.assertEqual("'=SUM(A1)", data_export._csv_cell_text("=SUM(A1)"))
        self.assertEqual("-1.5", data_export._csv_cell_text(-1.5))
        self.assertEqual("xy", data_export._csv_cell_text("x\ud800y\uffff"))
        long_value = "a" * (data_export.MAX_CELL_LENGTH + 100)
        self.assertEqual(long_value, data_export._csv_cell_text(long_value))
        long_text = data_export._truncate_cell("a" * (data_export.MAX_CELL_LENGTH + 5))
        self.assertEqual(data_export.MAX_CELL_LENGTH, len(long_text))
        self.assertTrue(long_text.endswith("…"))

    def test_local_naive_time_converted_to_site_timezone(self):
        utc = datetime.timezone.utc
        with mock.patch.object(data_export.site_time, "get_tzinfo", return_value=utc), \
                mock.patch.object(data_export, "_server_tzinfo", return_value=TZ_UTC8):
            naive = datetime.datetime(2026, 6, 1, 12, 0, 0)
            self.assertEqual("2026-06-01 04:00:00", data_export._dt_text(naive))
            self.assertEqual("2026-05-31", data_export._date_text(datetime.datetime(2026, 6, 1, 7, 0, 0)))
            self.assertEqual(
                "2026-06-01 04:00:00",
                data_export._dt_text(datetime.datetime(2026, 6, 1, 4, 0, 0), utc_naive=True),
            )
            aware = datetime.datetime(2026, 6, 1, 4, 0, 0, tzinfo=TZ_UTC8)
            self.assertEqual("2026-05-31 20:00:00", data_export._dt_text(aware))

    def test_custom_multiple_column_uses_join_text(self):
        meta = {"colnum": 9, "datatype": "text", "is_multiple": {"cache_to_list": "|"}}
        self.assertEqual("B, A", data_export._custom_cell("#x", meta, {9: "B|A"}))
        self.assertEqual("A, B", data_export._custom_cell("#x", meta, {9: {"B", "A"}}))

    def test_device_mailbox_redaction_edges(self):
        device = SimpleNamespace(device_type="FTP", mailbox="{broken")
        text = data_export._device_mailbox_text(device)
        self.assertIn("已隐藏", text)
        self.assertNotIn("broken", text)
        device = SimpleNamespace(
            device_type="Ftp",
            mailbox=json.dumps({"username": "u", "password": "top-secret", "path": "/"}),
        )
        text = data_export._device_mailbox_text(device)
        self.assertIn("***", text)
        self.assertNotIn("top-secret", text)
        device = SimpleNamespace(device_type="ftp", mailbox="not-json-password")
        self.assertNotIn("password", data_export._device_mailbox_text(device))

    def test_custom_header_avoids_item_header_collision(self):
        used = set(data_export.BOOK_BASE_HEADERS) | set(data_export.ITEM_BOOK_HEADERS)
        header = data_export._custom_header("#collector", {"name": "采集者"}, used)
        self.assertEqual("采集者 (collector)", header)
        self.assertNotEqual("采集者", header)


class TestXlsxWriter(ExportTestBase):
    def test_xlsx_structure_and_cell_types(self):
        tables = self.tables + [
            data_export.ExportTable("a/b:c*?", ["x"], [[1]]),
            data_export.ExportTable("a/b:c*?", ["y"], []),
            data_export.ExportTable("特殊", ["值"], [
                ["a\x00b\x1fc"],
                ["<&>\"'"],
                ["=SUM(A1)"],
                ["x\ud800y\uffffz"],
            ]),
        ]
        content = data_export.build_xlsx(tables)
        self.assertTrue(content.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = zf.namelist()
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/styles.xml", names)
            sheet_files = [n for n in names if n.startswith("xl/worksheets/sheet")]
            self.assertEqual(len(sheet_files), len(tables))
            workbook = ET.fromstring(zf.read("xl/workbook.xml"))
            sheets = workbook.findall("m:sheets/m:sheet", NS)
            self.assertEqual(len(sheets), len(tables))
            sheet_names = [s.get("name") for s in sheets]
            self.assertIn("图书", sheet_names)
            start = len(self.tables)
            self.assertEqual(["a_b_c__", "a_b_c___2"], sheet_names[start:start + 2])
            for name in sheet_names:
                self.assertLessEqual(len(name), 31)

            book_xml = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            header_row = book_xml.find("m:sheetData/m:row[@r='1']", NS)
            headers = header_row.findall("m:c", NS)
            self.assertTrue(all(c.get("s") == "1" for c in headers))
            header_texts = [c.find("m:is/m:t", NS).text for c in headers]
            self.assertIn("书名", header_texts)
            self.assertIn("书籍分类", header_texts)
            self.assertIn("录入时间", header_texts)
            self.assertIn("采集者", header_texts)

            data_row = book_xml.find("m:sheetData/m:row[@r='2']", NS)
            cells = {c.get("r"): c for c in data_row.findall("m:c", NS)}
            col_of = {text: data_export._col_letter(i + 1) for i, text in enumerate(header_texts)}
            title_cell = cells[col_of["书名"] + "2"]
            self.assertEqual("inlineStr", title_cell.get("t"))
            self.assertEqual("测试 <书> & 名", title_cell.find("m:is/m:t", NS).text)
            size_cell = cells[col_of["文件总大小（字节）"] + "2"]
            self.assertIsNone(size_cell.get("t"))
            self.assertEqual("30", size_cell.find("m:v", NS).text)
            when_cell = cells[col_of["录入时间"] + "2"]
            self.assertEqual("2024-05-06 07:08:09", when_cell.find("m:is/m:t", NS).text)
            freeze = book_xml.find("m:sheetViews/m:sheetView/m:pane", NS)
            self.assertEqual("frozen", freeze.get("state"))
            self.assertIsNotNone(book_xml.find("m:autoFilter", NS))

            special_xml = ET.fromstring(zf.read("xl/worksheets/sheet%d.xml" % len(tables)))
            values = [
                "".join(t.text or "" for t in c.findall("m:is/m:t", NS))
                for c in special_xml.findall("m:sheetData/m:row/m:c", NS)
            ]
            self.assertEqual(["值", "abc", "<&>\"'", "=SUM(A1)", "xyz"], values)

    def test_xlsx_sheet_limit_truncation(self):
        with mock.patch.object(data_export, "MAX_XLSX_DATA_ROWS", 5):
            table = data_export.ExportTable("大表", ["值"], [[i] for i in range(6)])
            content = data_export.build_xlsx([table])
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            rows = sheet.findall("m:sheetData/m:row", NS)
            self.assertEqual(6, len(rows))  # 表头 1 + 截断后数据 4 + 说明行 1
            last = rows[-1].find("m:c/m:is/m:t", NS).text
            self.assertIn("已截断（原 6 行）", last)


class TestCsvWriter(unittest.TestCase):
    def setUp(self):
        tz_patcher = mock.patch.object(
            data_export.site_time, "get_tzinfo", return_value=TZ_UTC8
        )
        tz_patcher.start()
        self.addCleanup(tz_patcher.stop)
        server_tz_patcher = mock.patch.object(
            data_export, "_server_tzinfo", return_value=TZ_UTC8
        )
        server_tz_patcher.start()
        self.addCleanup(server_tz_patcher.stop)

    def test_csv_zip_members_bom_and_formula_guard(self):
        tables = [
            data_export.ExportTable("测试", ["列一", "列二", "列三"], [
                ["=SUM(A1)", "-1", "+cmd"],
                [123, -1.5, "多行\n文本"],
                [True, None, datetime.datetime(2026, 1, 2, 3, 4, 5)],
                ["  =1+1", "x\ud800y", "tail"],
            ]),
        ]
        content = data_export.build_csv_zip(tables)
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = zf.namelist()
            self.assertEqual(["测试.csv"], names)
            raw = zf.read("测试.csv")
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
            self.assertEqual(["列一", "列二", "列三"], rows[0])
            self.assertEqual(["'=SUM(A1)", "'-1", "'+cmd"], rows[1])
            self.assertEqual(["123", "-1.5", "多行\n文本"], rows[2])
            self.assertEqual(["是", "", "2026-01-02 03:04:05"], rows[3])
            self.assertEqual(["'  =1+1", "xy", "tail"], rows[4])

    def test_csv_keeps_long_cells(self):
        long_text = "长" * (data_export.MAX_CELL_LENGTH + 100)
        content = data_export.build_csv_zip([
            data_export.ExportTable("长文本", ["内容"], [[long_text]]),
        ])
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            raw = zf.read("长文本.csv")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        self.assertEqual(long_text, rows[1][0])


class FakeExportHandler:
    SUPPORTED_FORMATS = AdminDataExport.SUPPORTED_FORMATS
    calibre_db = None
    calibre_db_cache = None

    def _fail(self, status, err, msg):
        self.set_status(status)
        self.write({"err": err, "msg": msg})
        self.finish()

    def __init__(self, session, calibre_data, fmt="xlsx", logged_in=True, admin=True, fail=False):
        self.session = session
        self.calibre_data = calibre_data
        self._fmt = fmt
        self._fail_flag = fail
        self.current_user = SimpleNamespace(username="alice") if logged_in else None
        self._admin = admin
        self.headers = {}
        self.status = None
        self.written = None
        self.finished = False

    def is_admin(self):
        return self._admin

    def get_argument(self, name, default=None):
        if name == "format":
            return self._fmt
        return default

    async def run_calibre_read_async(self, func, *args, **kwargs):
        if self._fail_flag:
            raise RuntimeError("boom")
        return self.calibre_data

    async def run_sqlite_async(self, func, *args, **kwargs):
        return func(self.session, *args, **kwargs)

    def set_status(self, status):
        self.status = status

    def set_header(self, name, value):
        self.headers[name] = value

    def write(self, chunk):
        self.written = chunk

    def finish(self, chunk=None):
        if chunk is not None:
            self.written = chunk
        self.finished = True


class TestAdminDataExportHandler(ExportTestBase):
    def test_auth_and_format_checks(self):
        handler = FakeExportHandler(self.session, self.calibre_data, logged_in=False)
        asyncio.run(AdminDataExport.get(handler))
        self.assertEqual(401, handler.status)
        self.assertEqual("user.need_login", handler.written["err"])

        handler = FakeExportHandler(self.session, self.calibre_data, admin=False)
        asyncio.run(AdminDataExport.get(handler))
        self.assertEqual(403, handler.status)
        self.assertEqual("permission.not_admin", handler.written["err"])

        handler = FakeExportHandler(self.session, self.calibre_data, fmt="pdf")
        asyncio.run(AdminDataExport.get(handler))
        self.assertEqual(400, handler.status)
        self.assertEqual("params.error", handler.written["err"])

    def test_export_xlsx_and_csv(self):
        handler = FakeExportHandler(self.session, self.calibre_data, fmt="xlsx")
        asyncio.run(AdminDataExport.get(handler))
        self.assertTrue(handler.finished)
        self.assertIsNone(handler.status)
        self.assertIn("spreadsheetml", handler.headers["Content-Type"])
        self.assertIn('.xlsx"', handler.headers["Content-Disposition"])
        self.assertEqual("nosniff", handler.headers["X-Content-Type-Options"])
        with zipfile.ZipFile(io.BytesIO(handler.written)) as zf:
            self.assertIn("xl/workbook.xml", zf.namelist())

        handler = FakeExportHandler(self.session, self.calibre_data, fmt="csv")
        asyncio.run(AdminDataExport.get(handler))
        self.assertIn("application/zip", handler.headers["Content-Type"])
        self.assertIn('.zip"', handler.headers["Content-Disposition"])
        with zipfile.ZipFile(io.BytesIO(handler.written)) as zf:
            self.assertIn("图书.csv", zf.namelist())
            self.assertIn("用户.csv", zf.namelist())

    def test_export_failure_returns_500(self):
        handler = FakeExportHandler(self.session, self.calibre_data, fail=True)
        asyncio.run(AdminDataExport.get(handler))
        self.assertEqual(500, handler.status)
        self.assertEqual("exception", handler.written["err"])

    def test_concurrent_export_returns_busy_then_succeeds_after_release(self):
        self.assertTrue(AdminDataExport._export_lock.acquire(blocking=False))
        try:
            handler = FakeExportHandler(self.session, self.calibre_data, fmt="xlsx")
            asyncio.run(AdminDataExport.get(handler))
            self.assertEqual(409, handler.status)
            self.assertEqual("busy", handler.written["err"])
        finally:
            AdminDataExport._export_lock.release()
        handler = FakeExportHandler(self.session, self.calibre_data, fmt="xlsx")
        asyncio.run(AdminDataExport.get(handler))
        self.assertIsNone(handler.status)
        self.assertTrue(handler.finished)

    def test_route_registered(self):
        patterns = [pattern for pattern, _ in routes()]
        self.assertIn(r"/api/admin/export", patterns)


if __name__ == "__main__":
    unittest.main()
