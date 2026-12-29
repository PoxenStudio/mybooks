#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书库与用户数据导出（设置 → 系统与性能 → 数据导出）。

支持两种输出：
- xlsx：多工作表工作簿，每个工作表一张数据表，全部由标准库 zipfile + 最小 OOXML 生成；
- csv：每张数据表一个 UTF-8(BOM) CSV 文件，打包为 zip。

数据来源分两段：
- 图书部分必须在 calibre 工作线程里跑（collect_calibre_books）；
- 应用库部分（用户、阅读记录等）在读事务里查 SQLite/MySQL（collect_all_tables）。

导出内容不含密码、盐、重置令牌、分享 token / 密码、FTP 密码等凭据；
也不含系统内部/可重建表（扫描记录、邮件收书队列、已安装工具、MyNexus 缓存、
访客下载去重、reader.extra 与孤立的 items 统计行）。
时间统一换算到站点时区（UTC naive 列按 UTC，服务器本地 naive 列按进程本地时区）。
"""

import csv
import datetime
import html
import io
import json
import logging
import math
import os
import re
import zipfile
from html.parser import HTMLParser

from webserver import site_time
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

# MyBooks 内置 calibre 自定义列的展示名（field_metadata 里存的是英文 name）
CALIBRE_COLUMN_LABELS = {
    "#category": "书籍分类",
    "#folder": "书籍目录",
    "#book_type": "书籍类型",
    "#book_count": "实体书数量",
    "#ext_link": "外部链接",
    "#location": "实体书位置",
    "#dynamic_cover": "动态封面",
    "#translators": "译者",
    "#catalog": "书籍目录结构",
    "#word_count": "正文字数",
    "#mybooks_flag": "MyBooks标记",
}

BOOK_TYPE_LABELS = {0: "电子书", 1: "实体书"}
READ_STATE_LABELS = {0: "未读", 1: "在读", 2: "已读完"}
REVIEW_STATUS_LABELS = {
    "pending": "未审核",
    "approved": "已通过",
    "hidden": "已隐藏",
}
MEMO_TYPE_LABELS = {0: "建议", 1: "求书", 2: "求助"}
MEMO_STAGE_LABELS = {"new": "待处理", "suspend": "挂起", "done": "已完成"}
READING_ACTION_LABELS = {"read": "阅读", "download": "下载", "push": "推送"}
READING_PROTOCOL_LABELS = {
    "web": "网页",
    "app": "App",
    "opds": "OPDS",
    "webdav": "WebDAV",
    "device": "推送设备",
    "email": "邮件",
    "koreader": "KOReader",
}
READING_KIND_LABELS = {"books": "书籍", "configs": "阅读配置", "notes": "笔记"}
SHARE_STATUS_LABELS = {1: "有效", 0: "已取消"}
STICKY_TYPE_LABELS = {0: "作者", 1: "标签"}
READER_LOG_ACTION_LABELS = {
    1: "登录",
    2: "禁用账户",
    3: "启用账户",
    10: "修改到期时间",
    11: "修改配额",
    20: "合集下载",
    21: "合集下载开始",
    22: "合集下载完成",
    30: "购买",
}

ITEM_BOOK_HEADERS = [
    "采集者",
    "访客计数",
    "阅读人数",
    "下载推送次数",
    "私藏",
    "源路径",
    "入站时间",
]

BOOK_BASE_HEADERS = [
    "书籍ID",
    "书名",
    "书名排序",
    "作者",
    "作者排序",
    "丛书",
    "丛书序号",
    "出版社",
    "出版日期",
    "标签",
    "语言",
    "评分",
    "ISBN",
    "标识符",
    "简介",
    "格式",
    "文件数",
    "文件总大小（字节）",
    "文件路径",
    "UUID",
    "入库时间",
    "最后修改时间",
]


class ExportTable:
    """一张待导出的数据表：中文表名 + 中文表头 + 原始值行。"""

    def __init__(self, name, headers, rows):
        self.name = name
        self.headers = list(headers)
        self.rows = list(rows)


def _yesno(value, empty=""):
    if value is None:
        return empty
    return "是" if value else "否"


def _server_tzinfo():
    """服务器本地时区。生产返回 None（按进程本地时区解释 naive 时刻），测试可注入固定时区。"""
    return None


def _site_dt(value):
    """带 tzinfo 的时刻换算到站点时区。"""
    return value.astimezone(site_time.get_tzinfo())


def _local_to_site(value):
    """把 ``datetime.now()`` 写入的服务器本地 naive 时刻换算到站点时区。"""
    tz = site_time.get_tzinfo()
    server_tz = _server_tzinfo()
    if server_tz is not None:
        return value.replace(tzinfo=server_tz).astimezone(tz)
    # 无 tzinfo 的 astimezone 按进程本地时区解释 naive 时刻（与 datetime.now() 同源）
    return value.astimezone(tz)


def _date_text(value):
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = _local_to_site(value)
        else:
            value = _site_dt(value)
        return value.strftime("%Y-%m-%d")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    if value is None:
        return ""
    return str(value)


def _calendar_date_text(value):
    """纯日期语义的值（如 calibre 出版日期）：保留原日历日，不做时区换算。

    calibre 7.6 返回的 pubdate 已经是服务器本地时区的 aware datetime，UI 直接
    strftime("%Y-%m-%d")；再按 site_timezone 换算会让日期整体前后移一天。
    """
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.strftime("%Y-%m-%d")
    if value is None:
        return ""
    return str(value)


def _dt_text(value, utc_naive=False):
    """统一输出到站点时区。

    - 带 tzinfo 的时刻（calibre 内置/自定义 datetime 列）直接换算；
    - utc_naive=True 用于库里以 ``utcnow()`` 写入的 naive UTC 列
      （readings.start_time/update_time、book_reading_stats.*_time、
      manual_reading_logs.create_time/update_time、koreader_position.update_time）；
    - 其余 naive 时刻是 ``datetime.now()`` 写入的服务器本地时间，按进程本地时区换算到站点时区。
    """
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            value = _site_dt(value)
        elif utc_naive:
            value = value.replace(tzinfo=datetime.timezone.utc).astimezone(site_time.get_tzinfo())
        else:
            value = _local_to_site(value)
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return _date_text(value)


def _ms_text(value):
    """毫秒时间戳 -> 站点时区时间；0/空值表示未记录。"""
    if value in (None, ""):
        return ""
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return str(value)
    if ms <= 0:
        return ""
    try:
        return datetime.datetime.fromtimestamp(ms / 1000.0, site_time.get_tzinfo()).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except (ValueError, OSError, OverflowError):
        return str(value)


def _join_text(values, sep=", "):
    if values is None:
        return ""
    if isinstance(values, (list, tuple, set)):
        if isinstance(values, set):
            values = sorted(values, key=_scalar_text)
        return sep.join(_scalar_text(v) for v in values if v is not None and v != "")
    return str(values)


def _scalar_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (datetime.datetime, datetime.date)):
        return _dt_text(value)
    if isinstance(value, (list, tuple, set)):
        return _join_text(value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _number(value):
    """整数值的 float（如 calibre 默认 series_index=1.0）按整数展示。"""
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def _hours(seconds):
    try:
        return round((seconds or 0) / 3600.0, 2)
    except (TypeError, ValueError):
        return 0


_HTML_TAG_RE = re.compile(r"<[^>]+>")


class _HtmlTextExtractor(HTMLParser):
    _BLOCK_TAGS = frozenset({
        "br",
        "p",
        "div",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
    })

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag.lower() in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        self._parts.append(data)

    def get_text(self):
        lines = [line.strip() for line in "".join(self._parts).splitlines()]
        return "\n".join(line for line in lines if line).strip()


_NON_TAG_LT_RE = re.compile(r"<(?!/?[a-zA-Z][^<>]*>|!--)")


def html_to_text(value):
    """把简介 / 评论类 HTML 字段转成可读纯文本（保留段落换行）。

    用 HTMLParser 而不是裸正则：正文里的字面量比较符（如 ``1 < 2 > 0``）不会被当成标签吞掉；
    未闭合的 ``<letter``（如 ``x<y``）先转义成实体，避免被 HTMLParser 当成残缺标签丢掉后文。
    """
    if not value:
        return ""
    text = str(value)
    if "<" not in text and "&" not in text:
        return text
    text = _NON_TAG_LT_RE.sub("&lt;", text)
    parser = _HtmlTextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        return html.unescape(_HTML_TAG_RE.sub("", text))
    return parser.get_text()


# ---------------------------------------------------------------------------
# calibre 书库（在 calibre 工作线程里调用）
# ---------------------------------------------------------------------------

def _custom_columns(field_metadata):
    cols = []
    for key, meta in field_metadata.items():
        if not meta.get("is_custom"):
            continue
        if meta.get("colnum") is None:
            # 自定义 series 的 <name>_index 伪列没有 colnum，值随主列一起导出
            continue
        cols.append((key, meta))
    cols.sort(key=lambda item: item[1].get("colnum") or 0)
    return cols


def _custom_header(key, meta, used_headers):
    header = CALIBRE_COLUMN_LABELS.get(key)
    if not header:
        header = str(meta.get("name") or key.lstrip("#") or key).strip()
    if not header:
        header = key
    if header in used_headers:
        header = "%s (%s)" % (header, key.lstrip("#"))
    suffix = 2
    base = header
    while header in used_headers:
        header = "%s_%d" % (base, suffix)
        suffix += 1
    used_headers.add(header)
    return header


def _custom_cell(key, meta, row):
    colnum = meta.get("colnum")
    value = row.get(colnum)
    if value is None and key in row:
        value = row.get(key)
    if value is None:
        return ""
    datatype = meta.get("datatype")
    if datatype == "series":
        index = row.get("%s_index" % colnum)
        if index is None:
            index = row.get(key + "_index")
        if value and index not in (None, "", 1, 1.0):
            value = "%s [%s]" % (value, _number(index))
        return value
    if datatype == "comments" and isinstance(value, str):
        return html_to_text(value)
    if meta.get("is_multiple"):
        # calibre 对多值自定义列的原始值是用分隔符拼起来的字符串（默认 "|"）
        conf = meta.get("is_multiple")
        sep = conf.get("cache_to_list") if isinstance(conf, dict) else None
        if isinstance(value, str) and sep and sep in value:
            value = [part.strip() for part in value.split(sep) if part.strip()]
        if isinstance(value, (list, tuple, set)):
            return _join_text(value)
        return value
    if key == "#book_type":
        return BOOK_TYPE_LABELS.get(value, value)
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (datetime.datetime, datetime.date)):
        return _dt_text(value)
    return value


def _book_base_row(row):
    identifiers = row.get("identifiers")
    if isinstance(identifiers, dict):
        identifiers_text = "; ".join(
            "%s: %s" % (k, v) for k, v in identifiers.items()
        )
    elif identifiers is None:
        identifiers_text = ""
    else:
        identifiers_text = str(identifiers)
    isbn = row.get("isbn") or ""
    if not isbn and isinstance(identifiers, dict):
        isbn = identifiers.get("isbn", "") or identifiers.get("isbn13", "") or ""

    formats = row.get("available_formats")
    if isinstance(formats, (list, tuple)):
        formats_text = "/".join(str(f) for f in formats)
    elif formats:
        formats_text = str(formats)
    else:
        formats_text = ""

    paths = row.get("formats")
    if not isinstance(paths, (list, tuple)):
        paths = [paths] if isinstance(paths, str) and paths else []
    paths = [str(p) for p in paths if p]
    total_size = 0
    for path in paths:
        try:
            total_size += os.path.getsize(path)
        except OSError:
            pass
    if not formats_text and paths:
        formats_text = "/".join(
            os.path.splitext(path)[1].lstrip(".").upper() for path in paths
        )

    series = row.get("series") or ""
    series_index = _number(row.get("series_index")) if series else ""
    authors = row.get("authors")
    if isinstance(authors, (list, tuple)):
        authors_text = ", ".join(str(a) for a in authors)
    else:
        authors_text = "" if authors is None else str(authors)

    languages = row.get("languages")
    if isinstance(languages, (list, tuple)):
        languages_text = ", ".join(str(lang) for lang in languages)
    else:
        languages_text = "" if languages is None else str(languages)

    tags = row.get("tags")
    if isinstance(tags, (list, tuple)):
        tags_text = ", ".join(str(tag) for tag in tags)
    elif tags is None:
        tags_text = ""
    else:
        tags_text = str(tags)

    # calibre 用 101-01-01 表示「未设置出版日期」，不能当成真实日期导出
    pubdate = row.get("pubdate")
    if isinstance(pubdate, datetime.datetime) and pubdate.year <= 101:
        pubdate = None

    return [
        row.get("id", ""),
        row.get("title") or "",
        row.get("sort") or "",
        authors_text,
        row.get("author_sort") or "",
        series,
        series_index,
        row.get("publisher") or "",
        _calendar_date_text(pubdate),
        tags_text,
        languages_text,
        _number(row.get("rating")) if row.get("rating") is not None else "",
        str(isbn),
        identifiers_text,
        html_to_text(row.get("comments")),
        formats_text,
        len(paths),
        total_size,
        "\n".join(paths),
        row.get("uuid") or "",
        _dt_text(row.get("timestamp")),
        _dt_text(row.get("last_modified")),
    ]


def collect_calibre_books(db, cache):
    """读取 calibre 书库全部书目。

    返回 dict：headers（图书表表头，已含自定义列）、rows（与表头对齐，首列为书籍 ID）、
    book_titles（{book_id: 书名}，供其他表补书名）。
    """
    custom_cols = _custom_columns(db.field_metadata)
    headers = list(BOOK_BASE_HEADERS)
    used_headers = set(headers) | set(ITEM_BOOK_HEADERS)
    for key, meta in custom_cols:
        headers.append(_custom_header(key, meta, used_headers))

    # 传 set 而不是 list：未打 calibre_fast 补丁的原始 get_data_as_dict 里
    # `db_id not in ids` 对 list 是 O(n)，set 才能避开 O(n²)
    ids = set(cache.all_book_ids())
    data = db.get_data_as_dict(ids=ids) if ids else []
    data.sort(key=lambda row: row.get("id") or 0)
    rows = []
    titles = {}
    for row in data:
        book_id = row.get("id")
        if book_id is None:
            continue
        titles[book_id] = row.get("title") or ""
        values = _book_base_row(row)
        values.extend(_custom_cell(key, meta, row) for key, meta in custom_cols)
        rows.append(values)
    return {"headers": headers, "rows": rows, "book_titles": titles}


# ---------------------------------------------------------------------------
# 应用库（SQLite/MySQL，只读）
# ---------------------------------------------------------------------------

def _book_title(titles, book_id):
    return titles.get(book_id, "")


def _collect_books_table(calibre_data, session, reader_names):
    headers = list(calibre_data.get("headers") or BOOK_BASE_HEADERS) + ITEM_BOOK_HEADERS
    items = session.query(Item).all()
    item_map = {item.book_id: item for item in items}
    rows = []
    for row in calibre_data.get("rows") or []:
        book_id = row[0]
        item = item_map.get(book_id)
        if item is None:
            item_values = ["", 0, 0, 0, "", "", ""]
        else:
            item_values = [
                reader_names.get(item.collector_id, ""),
                item.count_guest or 0,
                item.count_visit or 0,
                item.count_download or 0,
                _yesno(item.sole, "否"),
                item.src_path or "",
                _dt_text(item.create_time),
            ]
        rows.append(list(row) + item_values)
    return ExportTable("图书", headers, rows)


def _build_users_table(readers):
    headers = [
        "用户ID",
        "用户名",
        "昵称",
        "邮箱",
        "管理员",
        "状态",
        "权限位",
        "注册时间",
        "更新时间",
        "最近访问时间",
        "VIP配额",
        "VIP到期时间",
        "阅读范围模式",
        "限制分类",
        "限制标签",
        "累计阅读时长（秒）",
        "累计阅读时长（小时）",
        "下载次数",
        "推送次数",
        "采集阅读统计",
        "首页展示推荐",
        "允许书评",
    ]
    rows = []
    for reader in readers:
        rows.append([
            reader.id,
            reader.username or "",
            reader.name or "",
            reader.email or "",
            _yesno(reader.admin, "否"),
            "启用" if reader.active else "已禁用",
            reader.permission or "",
            _dt_text(reader.create_time),
            _dt_text(reader.update_time),
            _dt_text(reader.access_time),
            reader.vipquota or 0,
            _dt_text(reader.vipexpire),
            reader.read_limit or 0,
            reader.limit_categories or "",
            reader.limit_tags or "",
            reader.total_reading_seconds or 0,
            _hours(reader.total_reading_seconds),
            reader.download_count or 0,
            reader.push_count or 0,
            _yesno(reader.allow_statistic),
            _yesno(reader.show_home_recommendations),
            _yesno(reader.allow_review),
        ])
    return ExportTable("用户", headers, rows)


def _build_reading_state_table(session, reader_names, book_titles):
    headers = [
        "用户ID",
        "用户名",
        "书籍ID",
        "书名",
        "收藏",
        "收藏时间",
        "想读",
        "想读时间",
        "阅读状态",
        "状态时间",
        "在线阅读",
        "已下载",
    ]
    rows = []
    for row in session.query(ReadingState).order_by(ReadingState.book_id, ReadingState.reader_id).all():
        rows.append([
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            _yesno(row.favorite, "否"),
            _dt_text(row.favorite_date),
            _yesno(row.wants, "否"),
            _dt_text(row.wants_date),
            READ_STATE_LABELS.get(row.read_state, row.read_state),
            _dt_text(row.read_date),
            _yesno(row.online_read, "否"),
            _yesno(row.download, "否"),
        ])
    return ExportTable("阅读状态", headers, rows)


def _build_readings_table(session, reader_names, book_titles):
    headers = [
        "记录ID",
        "用户ID",
        "用户名",
        "书籍ID",
        "书名",
        "行为",
        "入口",
        "日期",
        "开始时间",
        "时长（秒）",
        "更新时间",
    ]
    rows = []
    for row in session.query(Reading).order_by(Reading.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            READING_ACTION_LABELS.get(row.action, row.action),
            READING_PROTOCOL_LABELS.get(row.protocol, row.protocol),
            _date_text(row.date),
            _dt_text(row.start_time, utc_naive=True),
            row.duration or 0,
            _dt_text(row.update_time, utc_naive=True),
        ])
    return ExportTable("阅读记录", headers, rows)


def _build_book_reading_stats_table(session, reader_names, book_titles):
    headers = [
        "记录ID",
        "用户ID",
        "用户名",
        "书籍ID",
        "书名",
        "格式",
        "状态",
        "累计时长（秒）",
        "当前进度",
        "总进度",
        "进度百分比",
        "开始时间",
        "完成时间",
        "开始次数",
        "创建时间",
        "更新时间",
    ]
    rows = []
    for row in session.query(BookReadingStats).order_by(BookReadingStats.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.format or "",
            "已完成" if row.state == BookReadingStats.STATE_FINISHED else "在读",
            row.total_seconds or 0,
            row.progress_current,
            row.progress_total,
            row.progress_percent,
            _dt_text(row.start_time, utc_naive=True),
            _dt_text(row.finish_time, utc_naive=True),
            row.start_count or 0,
            _dt_text(row.create_time, utc_naive=True),
            _dt_text(row.update_time, utc_naive=True),
        ])
    return ExportTable("分格式阅读统计", headers, rows)


def _build_manual_reading_logs_table(session, reader_names, book_titles):
    headers = [
        "记录ID",
        "用户ID",
        "用户名",
        "书籍ID",
        "书名",
        "格式",
        "日期",
        "开始时间",
        "结束时间",
        "时长（秒）",
        "创建时间",
        "更新时间",
    ]
    rows = []
    for row in session.query(ManualReadingLog).order_by(ManualReadingLog.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.format or "",
            _date_text(row.date),
            row.start_time or "",
            row.end_time or "",
            row.duration_seconds or 0,
            _dt_text(row.create_time, utc_naive=True),
            _dt_text(row.update_time, utc_naive=True),
        ])
    return ExportTable("阅读时长补录", headers, rows)


def _build_book_reviews_table(session, reader_names, book_titles):
    headers = [
        "书评ID",
        "用户ID",
        "用户名",
        "书籍ID",
        "书名",
        "评分",
        "评论",
        "状态",
        "原状态",
        "创建时间",
        "更新时间",
        "删除时间",
    ]
    rows = []
    for row in session.query(BookReview).order_by(BookReview.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.rating,
            row.comment or "",
            REVIEW_STATUS_LABELS.get(row.status, row.status),
            REVIEW_STATUS_LABELS.get(row.prev_status, row.prev_status or ""),
            _dt_text(row.create_time),
            _dt_text(row.update_time),
            _dt_text(row.deleted_at),
        ])
    return ExportTable("书评", headers, rows)


def _build_booklists_table(session, reader_names):
    headers = [
        "书单ID",
        "用户ID",
        "用户名",
        "名称",
        "描述",
        "颜色",
        "公开",
        "置顶",
        "置顶排序",
        "访客可读",
        "浏览次数",
        "点赞数",
        "书籍数",
        "创建时间",
        "更新时间",
    ]
    rows = []
    for row in session.query(BookList).order_by(BookList.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.name or "",
            row.description or "",
            row.color or "",
            _yesno(row.is_public, "否"),
            _yesno(row.is_sticky, "否"),
            row.sticky_order if row.sticky_order is not None else "",
            _yesno(row.guest_read, "否"),
            row.view_count or 0,
            row.like_count or 0,
            row.book_count or 0,
            _dt_text(row.create_time),
            _dt_text(row.update_time),
        ])
    return ExportTable("书单", headers, rows)


def _build_booklist_books_table(session, booklist_names, book_titles):
    headers = ["记录ID", "书单ID", "书单名称", "书籍ID", "书名", "更新时间"]
    rows = []
    for row in session.query(BookListBook).order_by(BookListBook.id).all():
        rows.append([
            row.id,
            row.booklist_id,
            booklist_names.get(row.booklist_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            _dt_text(row.update_time),
        ])
    return ExportTable("书单条目", headers, rows)


def _build_booklist_likes_table(session, booklist_names, reader_names):
    headers = ["记录ID", "书单ID", "书单名称", "用户ID", "用户名", "创建时间"]
    rows = []
    for row in session.query(BookListLike).order_by(BookListLike.id).all():
        rows.append([
            row.id,
            row.booklist_id,
            booklist_names.get(row.booklist_id, ""),
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            _dt_text(row.create_time),
        ])
    return ExportTable("书单点赞", headers, rows)


def _build_expected_items_table(session, reader_names):
    headers = ["记录ID", "用户ID", "用户名", "书名", "作者", "出版社", "创建时间"]
    rows = []
    for row in session.query(ExpectedItem).order_by(ExpectedItem.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.title or "",
            row.author or "",
            row.publisher or "",
            _dt_text(row.create_time),
        ])
    return ExportTable("缺书登记", headers, rows)


def _build_memos_table(session, reader_names):
    headers = ["留言ID", "用户ID", "用户名", "类型", "内容", "回复", "状态", "创建时间", "更新时间"]
    rows = []
    for row in session.query(Memo).order_by(Memo.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            MEMO_TYPE_LABELS.get(row.memo_type, row.memo_type),
            row.memo or "",
            row.reply or "",
            MEMO_STAGE_LABELS.get(row.stage, row.stage),
            _dt_text(row.create_date),
            _dt_text(row.update_date),
        ])
    return ExportTable("网站留言", headers, rows)


def _message_content(data):
    if isinstance(data, dict):
        if "message" in data:
            return _scalar_text(data.get("message"))
        return json.dumps(data, ensure_ascii=False, sort_keys=True)
    return _scalar_text(data)


def _build_messages_table(session, reader_names):
    headers = ["消息ID", "用户ID", "用户名", "标题", "状态", "未读", "内容", "创建时间", "更新时间"]
    rows = []
    for row in session.query(Message).order_by(Message.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.title or "",
            row.status or "",
            _yesno(row.unread, "否"),
            _message_content(row.data),
            _dt_text(row.create_time),
            _dt_text(row.update_time),
        ])
    return ExportTable("站内消息", headers, rows)


def _build_book_visits_table(session, reader_names, book_titles):
    headers = ["用户ID", "用户名", "书籍ID", "书名", "浏览时间"]
    rows = []
    for row in session.query(BookVisit).order_by(BookVisit.visit_time).all():
        rows.append([
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            _dt_text(row.visit_time),
        ])
    return ExportTable("书籍浏览记录", headers, rows)


def _build_book_shares_table(session, reader_names, book_titles):
    headers = [
        "分享ID",
        "书籍ID",
        "书名",
        "创建者ID",
        "创建者",
        "允许阅读",
        "允许下载",
        "过期时间",
        "最大访问次数",
        "已访问次数",
        "状态",
        "创建时间",
        "更新时间",
    ]
    rows = []
    for row in session.query(BookShare).order_by(BookShare.id).all():
        rows.append([
            row.id,
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.creator_id,
            reader_names.get(row.creator_id, ""),
            _yesno(row.allow_read, "否"),
            _yesno(row.allow_download, "否"),
            _dt_text(row.expire_time),
            row.max_views or 0,
            row.view_count or 0,
            SHARE_STATUS_LABELS.get(row.status, row.status),
            _dt_text(row.create_time),
            _dt_text(row.update_time),
        ])
    return ExportTable("分享链接", headers, rows)


def _build_authors_table(session):
    headers = ["作者ID", "姓名", "排序", "外部作者ID", "简介", "地区", "头像", "创建时间"]
    rows = []
    for row in session.query(Authors).order_by(Authors.id).all():
        rows.append([
            row.id,
            row.name or "",
            row.sort or "",
            row.author_id or "",
            row.bio or "",
            row.region or "",
            row.avatar or "",
            _dt_text(row.create_time),
        ])
    return ExportTable("作者信息", headers, rows)


def _device_mailbox_text(device):
    mailbox = device.mailbox or ""
    if (device.device_type or "").strip().lower() != "ftp":
        return mailbox
    try:
        extra = json.loads(mailbox or "{}")
    except (TypeError, ValueError):
        # FTP 配置解析失败时不能把原始串（可能含 password）带出去
        return "（配置解析失败，已隐藏）"
    if isinstance(extra, dict):
        extra = dict(extra)
        if extra.get("password"):
            extra["password"] = "***"
        return json.dumps(extra, ensure_ascii=False, sort_keys=True)
    return "***"


def _build_devices_table(session, reader_names):
    headers = ["设备ID", "用户ID", "用户名", "名称", "类型", "IP", "端口", "协议", "邮箱/配置", "创建时间", "更新时间"]
    rows = []
    for row in session.query(Device).order_by(Device.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.name or "",
            row.device_type or "",
            row.ip or "",
            row.port or 0,
            row.schema or "",
            _device_mailbox_text(row),
            _dt_text(row.create_time),
            _dt_text(row.update_time),
        ])
    return ExportTable("阅读设备", headers, rows)


def _build_koreader_positions_table(session, reader_names, book_titles):
    headers = [
        "用户ID",
        "用户名",
        "书籍ID",
        "书名",
        "格式",
        "进度百分比",
        "位置指针",
        "设备ID",
        "设备名称",
        "客户端更新时间",
        "更新时间",
    ]
    rows = []
    for row in session.query(KoreaderPosition).order_by(KoreaderPosition.reader_id, KoreaderPosition.book_id).all():
        rows.append([
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.format or "",
            row.percent,
            row.xpointer or "",
            row.device_id or "",
            row.device_name or "",
            _ms_text(row.client_updated_at),
            _dt_text(row.update_time, utc_naive=True),
        ])
    return ExportTable("KOReader阅读进度", headers, rows)


def _build_reading_records_table(session, reader_names, book_titles):
    headers = [
        "同步记录ID",
        "用户ID",
        "用户名",
        "书籍哈希",
        "书籍ID",
        "书名",
        "类型",
        "记录标识",
        "数据UID",
        "更新时间",
        "删除时间",
        "内容",
    ]
    rows = []
    for row in session.query(ReadingRecord).order_by(ReadingRecord.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_hash or "",
            row.book_id,
            _book_title(book_titles, row.book_id),
            READING_KIND_LABELS.get(row.kind, row.kind),
            row.record_id or "",
            row.uid,
            _ms_text(row.updated_at),
            _ms_text(row.deleted_at),
            json.dumps(row.payload or {}, ensure_ascii=False, sort_keys=True),
        ])
    return ExportTable("阅读器同步记录", headers, rows)


def _build_paid_books_table(session, reader_names, book_titles):
    headers = ["记录ID", "用户ID", "用户名", "书籍ID", "书名", "订单ID", "价格", "创建时间"]
    rows = []
    for row in session.query(ReaderPaidBook).order_by(ReaderPaidBook.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.order_id or "",
            row.price or 0,
            _dt_text(row.create_time),
        ])
    return ExportTable("付费记录", headers, rows)


def _build_sticky_items_table(session, reader_names):
    headers = ["记录ID", "用户ID", "用户名", "类型", "内容", "创建时间"]
    rows = []
    for row in session.query(StickyItem).order_by(StickyItem.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            STICKY_TYPE_LABELS.get(row.item_type, row.item_type),
            row.value or "",
            _dt_text(row.create_time),
        ])
    return ExportTable("置顶项目", headers, rows)


def _build_book_associations_table(session, book_titles):
    headers = ["记录ID", "链接ID", "书籍ID", "书名", "关联书籍ID", "关联书名", "分类", "创建时间", "更新时间"]
    rows = []
    for row in session.query(BookAssociation).order_by(BookAssociation.id).all():
        rows.append([
            row.id,
            row.link_id,
            row.book_id,
            _book_title(book_titles, row.book_id),
            row.related_book_id,
            _book_title(book_titles, row.related_book_id),
            row.category or "",
            _dt_text(row.create_time),
            _dt_text(row.update_time),
        ])
    return ExportTable("关联书籍", headers, rows)


def _build_reader_logs_table(session, reader_names):
    headers = ["日志ID", "用户ID", "用户名", "操作", "操作者ID", "操作者", "版本", "扩展信息", "创建时间"]
    rows = []
    for row in session.query(ReaderLog).order_by(ReaderLog.id).all():
        rows.append([
            row.id,
            row.reader_id,
            reader_names.get(row.reader_id, ""),
            READER_LOG_ACTION_LABELS.get(row.action, row.action),
            row.operator_id,
            reader_names.get(row.operator_id, ""),
            row.revision or "",
            json.dumps(row.extra or {}, ensure_ascii=False, sort_keys=True),
            _dt_text(row.create_time),
        ])
    return ExportTable("读者日志", headers, rows)


def collect_all_tables(session, calibre_data=None):
    """把 calibre 书目与应用库数据组装成全部待导出表（按展示顺序）。"""
    calibre_data = calibre_data or {"headers": list(BOOK_BASE_HEADERS), "rows": [], "book_titles": {}}
    readers = session.query(Reader).order_by(Reader.id).all()
    reader_names = {reader.id: reader.username or "" for reader in readers}
    book_titles = calibre_data.get("book_titles") or {}

    booklists = session.query(BookList.id, BookList.name).all()
    booklist_names = {row_id: name or "" for row_id, name in booklists}

    return [
        _collect_books_table(calibre_data, session, reader_names),
        _build_users_table(readers),
        _build_reading_state_table(session, reader_names, book_titles),
        _build_readings_table(session, reader_names, book_titles),
        _build_book_reading_stats_table(session, reader_names, book_titles),
        _build_manual_reading_logs_table(session, reader_names, book_titles),
        _build_book_reviews_table(session, reader_names, book_titles),
        _build_booklists_table(session, reader_names),
        _build_booklist_books_table(session, booklist_names, book_titles),
        _build_booklist_likes_table(session, booklist_names, reader_names),
        _build_expected_items_table(session, reader_names),
        _build_memos_table(session, reader_names),
        _build_messages_table(session, reader_names),
        _build_book_visits_table(session, reader_names, book_titles),
        _build_book_shares_table(session, reader_names, book_titles),
        _build_authors_table(session),
        _build_devices_table(session, reader_names),
        _build_koreader_positions_table(session, reader_names, book_titles),
        _build_reading_records_table(session, reader_names, book_titles),
        _build_paid_books_table(session, reader_names, book_titles),
        _build_sticky_items_table(session, reader_names),
        _build_book_associations_table(session, book_titles),
        _build_reader_logs_table(session, reader_names),
    ]


# ---------------------------------------------------------------------------
# 输出：Excel（最小 OOXML 生成器，无第三方依赖）
# ---------------------------------------------------------------------------

_INVALID_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
MAX_CELL_LENGTH = 32767
MAX_XLSX_DATA_ROWS = 1048575
MAX_SHEET_NAME_LENGTH = 31


def _xml_escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _xml_attr(text):
    return _xml_escape(text).replace('"', "&quot;")


def _sanitize_text(value):
    """去掉 XML 非法控制字符、U+FFFE/U+FFFF 与孤立代理项（孤立代理项会让 UTF-8 编码直接抛错）。"""
    text = str(value)
    text = _SURROGATE_RE.sub("", text)
    text = _INVALID_XML_RE.sub("", text)
    return text


def _truncate_cell(text):
    if len(text) > MAX_CELL_LENGTH:
        return text[: MAX_CELL_LENGTH - 1] + "…"
    return text


def _xml_text(value):
    return _xml_escape(_truncate_cell(_sanitize_text(value)))


def _col_letter(index):
    """1 基列号 -> Excel 列字母（1 -> A, 27 -> AA）。"""
    letters = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _cjk_width(text):
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 0x2E7F else 1
    return width


def _sheet_name(name, used):
    clean = re.sub(r"[\[\]:*?/\\]", "_", _sanitize_text(name or ""))
    clean = clean.strip("'").strip()
    if not clean:
        clean = "Sheet"
    clean = clean[:MAX_SHEET_NAME_LENGTH].rstrip("'")
    base = clean
    suffix = 2
    while clean.lower() in used:
        tail = "_%d" % suffix
        clean = base[: MAX_SHEET_NAME_LENGTH - len(tail)] + tail
        suffix += 1
    used.add(clean.lower())
    return clean


def _column_widths(headers, rows):
    widths = []
    for idx, header in enumerate(headers):
        max_width = _cjk_width(_scalar_text(header))
        for row in rows[:300]:
            if idx < len(row):
                max_width = max(max_width, _cjk_width(_scalar_text(row[idx])))
        widths.append(min(60, max(8, max_width + 2)))
    return widths


def _xlsx_cell(ref, value):
    if value is None:
        return ""
    if isinstance(value, bool):
        value = "是" if value else "否"
    elif isinstance(value, int):
        return '<c r="%s"><v>%d</v></c>' % (ref, value)
    elif isinstance(value, float):
        if math.isfinite(value):
            return '<c r="%s"><v>%s</v></c>' % (ref, repr(value))
        value = str(value)
    elif isinstance(value, (datetime.datetime, datetime.date)):
        value = _dt_text(value)
    elif isinstance(value, (list, tuple, set, dict)):
        value = _scalar_text(value)
    else:
        value = str(value)
    if value == "":
        return ""
    return '<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, _xml_text(value))


def _sheet_xml(table, sheet_name):
    headers = table.headers
    rows = table.rows
    if len(rows) > MAX_XLSX_DATA_ROWS:
        note = "数据行数超过 Excel 单表上限，已截断（原 %d 行）" % len(rows)
        logging.warning("export sheet %s truncated from %d rows", sheet_name, len(rows))
        rows = list(rows[: MAX_XLSX_DATA_ROWS - 1])
        rows.append([note])
    widths = _column_widths(headers, rows)
    last_col = _col_letter(max(1, len(headers)))
    last_row = max(1, len(rows) + 1)
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        '<dimension ref="A1:%s%d"/>' % (last_col, last_row),
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>",
        '<sheetFormatPr defaultRowHeight="15"/>',
        "<cols>",
    ]
    for idx, width in enumerate(widths, start=1):
        parts.append('<col min="%d" max="%d" width="%.1f" customWidth="1"/>' % (idx, idx, width))
    parts.append("</cols><sheetData>")
    if headers:
        parts.append('<row r="1">')
        for idx, header in enumerate(headers, start=1):
            ref = "%s1" % _col_letter(idx)
            parts.append(
                '<c r="%s" s="1" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>'
                % (ref, _xml_text(_scalar_text(header)))
            )
        parts.append("</row>")
    for row_idx, row in enumerate(rows, start=2):
        parts.append('<row r="%d">' % row_idx)
        for col_idx, value in enumerate(row, start=1):
            cell = _xlsx_cell("%s%d" % (_col_letter(col_idx), row_idx), value)
            if cell:
                parts.append(cell)
        parts.append("</row>")
    parts.append("</sheetData>")
    if headers and rows:
        parts.append('<autoFilter ref="A1:%s%d"/>' % (_col_letter(len(headers)), len(rows) + 1))
    parts.append("</worksheet>")
    return "".join(parts)


def _content_types_xml(sheet_count):
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for idx in range(1, sheet_count + 1):
        parts.append(
            '<Override PartName="/xl/worksheets/sheet%d.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            % idx
        )
    parts.append(
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    )
    parts.append(
        '<Override PartName="/docProps/app.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
    )
    parts.append("</Types>")
    return "".join(parts)


def _root_rels_xml():
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" '
        'Target="docProps/app.xml"/>'
        "</Relationships>"
    )


def _workbook_xml(sheet_names):
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
        "<sheets>",
    ]
    for idx, name in enumerate(sheet_names, start=1):
        parts.append(
            '<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (_xml_attr(name), idx, idx)
        )
    parts.append("</sheets></workbook>")
    return "".join(parts)


def _workbook_rels_xml(sheet_count):
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for idx in range(1, sheet_count + 1):
        parts.append(
            '<Relationship Id="rId%d" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet%d.xml"/>' % (idx, idx)
        )
    parts.append(
        '<Relationship Id="rId%d" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>' % (sheet_count + 1)
    )
    parts.append("</Relationships>")
    return "".join(parts)


def _styles_xml():
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="2">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )


def _doc_props_xml(now):
    created = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<dc:creator>MyBooks</dc:creator>"
        "<cp:lastModifiedBy>MyBooks</cp:lastModifiedBy>"
        '<dcterms:created xsi:type="dcterms:W3CDTF">%s</dcterms:created>'
        '<dcterms:modified xsi:type="dcterms:W3CDTF">%s</dcterms:modified>'
        "</cp:coreProperties>" % (created, created)
    )
    app = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        "<Application>MyBooks</Application>"
        "</Properties>"
    )
    return core, app


def build_xlsx(tables):
    """把多张 ExportTable 写成 xlsx 工作簿字节。"""
    now = datetime.datetime.now(datetime.timezone.utc)
    used_names = set()
    sheet_names = [_sheet_name(table.name, used_names) for table in tables]
    if not tables:
        tables = [ExportTable("导出", ["内容"], [])]
        sheet_names = [_sheet_name("导出", used_names)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _content_types_xml(len(tables)))
        zf.writestr("_rels/.rels", _root_rels_xml())
        core, app = _doc_props_xml(now)
        zf.writestr("docProps/core.xml", core)
        zf.writestr("docProps/app.xml", app)
        zf.writestr("xl/workbook.xml", _workbook_xml(sheet_names))
        zf.writestr("xl/_rels/workbook.xml.rels", _workbook_rels_xml(len(tables)))
        zf.writestr("xl/styles.xml", _styles_xml())
        for idx, table in enumerate(tables, start=1):
            zf.writestr("xl/worksheets/sheet%d.xml" % idx, _sheet_xml(table, sheet_names[idx - 1]))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 输出：CSV（每表一个带 BOM 的 UTF-8 CSV，打包 zip）
# ---------------------------------------------------------------------------

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell_text(value):
    # 数字原样输出（负数不应被当作公式注入处理）
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    # CSV 没有 Excel 的 32767 字符单格上限，不截断（长笔记/同步 payload 需完整保留）
    text = _sanitize_text(_scalar_text(value))
    # 防 CSV 公式注入：Excel 会把 = + - @ 开头的文本单元格当公式执行（前导空白也一并处理）
    stripped = text.lstrip(" \t\r\n")
    if stripped and stripped[0] in _CSV_FORMULA_PREFIXES:
        text = "'" + text
    return text


def _csv_bytes(table):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([_csv_cell_text(header) for header in table.headers])
    for row in table.rows:
        writer.writerow([_csv_cell_text(value) for value in row])
    return buf.getvalue().encode("utf-8-sig")


def build_csv_zip(tables):
    """把多张 ExportTable 写成「每表一个 CSV」的 zip 字节。"""
    used_names = set()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for table in tables:
            name = _sheet_name(table.name, used_names)
            zf.writestr(name + ".csv", _csv_bytes(table))
    return buf.getvalue()
