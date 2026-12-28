#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import html
import inspect
import logging
import re
import string
import threading
import time
from collections import OrderedDict

from sqlalchemy import text

from webserver import constants, loader, utils
from webserver.base import calibre_fast
from webserver.base.formatter import BookFormatter, SimpleBookFormatter, cover_stamp
from webserver.base.query_cache import VersionedCache
from webserver.constants import (
    ALLOW_READ_RANGE_SETTING,
    CALIBRE_COLUMN_CATEGORY,
    CALIBRE_COLUMN_TRANSLATORS,
)

CONF = loader.get_settings()

DIMENSION_LABELS = {
    "author": "同作者",
    "publisher": "同出版社",
    "category": "同分类",
    "tag": "同标签",
    "series": "同系列",
    "translator": "同译者",
    "keyword": "关键词",
}
DIMENSION_ORDER = ("author", "publisher", "category", "tag", "series", "translator", "keyword")
MAX_DIMENSION_NODES = 16
MAX_AUTHORS = 3
MAX_TAGS = 4
MAX_TRANSLATORS = 3
MAX_KEYWORDS = 6
MAX_TITLE_KEYWORDS = 2
MAX_COMMENT_KEYWORDS = 4
KEYWORD_COMMENT_LIMIT = 1200
INFO_COMMENT_LIMIT = 600
INDEX_TEXT_LIMIT = 4000
MAX_KEYWORD_TERMS = 500
MAX_VALUE_LENGTH = 200
MAX_PAGE_SIZE = 60
DEFAULT_PAGE_SIZE = 12
MAX_START = 10000

SKIP_NAMES = {"", "unknown", "未知", "佚名"}
STOPWORDS = frozenset({
    "的", "了", "是", "在", "和", "一个", "我们", "本书", "作者", "内容", "故事",
    "介绍", "一部", "作品", "读者", "阅读", "讲述", "描写", "通过", "以及", "时候",
    "东西", "问题", "方式", "过程", "这个", "那个", "这些", "那些", "自己", "他们",
    "她们", "它们", "我们", "你们", "什么", "怎么", "为什么", "关于", "对于", "由于",
    "因为", "所以", "但是", "然而", "而且", "并且", "或者", "如果", "虽然", "还是",
    "可以", "能够", "进行", "成为", "作为", "其中", "包括", "主要", "生活", "世界",
})
FORMAT_KEYWORDS = frozenset({
    "epub", "pdf", "azw3", "mobi", "azw", "cbz", "docx", "markdown",
})
EXTRACT_POS = ("n", "nr", "ns", "nt", "nz", "vn", "an", "eng", "l", "i")
_TITLE_NOISE_PATTERNS = (
    re.compile(r"第\s*[0-9一二三四五六七八九十百千]+\s*版"),
    re.compile(r"(修订|典藏|珍藏|插图|纪念|增订|新)版"),
    re.compile(r"全\s*[0-9一二三四五六七八九十百]+\s*册"),
    re.compile(r"(套装|合集|全集)"),
)
_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_WS_RE = re.compile(r"\s+")
_PUNCT_OR_DIGIT_RE = re.compile(r"^[\d\W_]+$", re.UNICODE)
_CJK_OR_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]{2,}")
_TITLE_BRACKETS_RE = re.compile(r"[《》〈〉「」『』【】\[\]()（）\"'“”‘’：:]")
_AD_BOILERPLATE_RE = re.compile(
    r"(?:[A-Za-z0-9]+\s*)?由\s*[^，。！？\s]{1,32}?\s*(?:整理制作|整理|制作|录入|排版)"
    r"[^。！？\n]{0,50}?(?:仅供个人阅读|仅供交流学习|勿作商业用途|禁止商业用途|请勿用于商业用途)"
    r"[^。！？\n]*[。！!]?",
    re.IGNORECASE,
)

_BOOK_IDS_CACHE = VersionedCache(ttl=30, max_items=256)
_KEYWORD_RESULT_CACHE = VersionedCache(ttl=30, max_items=256)
_KEYWORD_EXTRACT_CACHE = OrderedDict()
_KEYWORD_EXTRACT_LOCK = threading.Lock()
_KEYWORD_EXTRACT_MAX = 2048


class ExploreKeywordUnavailable(Exception):
    def __init__(self, keyword_status):
        super().__init__("keyword index unavailable")
        self.keyword_status = keyword_status


def _normalize_ws(value):
    return _WS_RE.sub(" ", value or "").strip()


def html_to_text(value):
    if not value:
        return ""
    raw = str(value)
    raw = _SCRIPT_RE.sub(" ", raw)
    raw = _TAG_RE.sub(" ", raw)
    raw = html.unescape(raw)
    return _normalize_ws(raw)


def clean_title(value):
    if not value:
        return ""
    title = html_to_text(value)
    title = _TITLE_BRACKETS_RE.sub(" ", title)
    for pattern in _TITLE_NOISE_PATTERNS:
        title = pattern.sub(" ", title)
    return _normalize_ws(title)


def strip_ad_text(value):
    if not value:
        return ""
    return _normalize_ws(_AD_BOILERPLATE_RE.sub(" ", value))


def is_valid_keyword(word):
    if not isinstance(word, str):
        return False
    word = word.strip()
    if len(word) < 2:
        return False
    lowered = word.lower()
    if lowered in STOPWORDS or lowered in FORMAT_KEYWORDS:
        return False
    if _PUNCT_OR_DIGIT_RE.match(word):
        return False
    return True


def _is_skip_name(value):
    if value is None:
        return True
    text_value = str(value).strip()
    return text_value.lower() in SKIP_NAMES


def _load_jieba(log_missing=True):
    try:
        import jieba
        import jieba.analyse  # noqa: F401
        return jieba
    except Exception as err:
        if log_missing:
            logging.warning("[book_explore] jieba unavailable: %s", err)
        return None


def _cache_stamp(value):
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


async def _await_read(handler, func, *args, **kwargs):
    runner = getattr(handler, "run_calibre_read_async", None)
    if callable(runner):
        return await runner(func, *args, **kwargs)
    result = func(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


async def _run_sql(handler, sql, params=None):
    runner = getattr(handler, "run_calibre_sql", None)
    if callable(runner):
        return await runner(sql, params)
    conn = handler.calibre_db_cache.backend.conn
    if params is None:
        return conn.get(sql)
    return conn.get(sql, params)


def _custom_column_map(handler):
    meta = None
    calibre_db = getattr(handler, "calibre_db", None)
    if calibre_db is not None:
        meta = getattr(calibre_db, "field_metadata", None)
    if meta is None:
        cache = getattr(handler, "calibre_db_cache", None)
        meta = getattr(cache, "field_metadata", None)
    if not meta:
        return {}
    result = {}
    for key, item in meta.items():
        if not isinstance(item, dict):
            continue
        if item.get("is_custom"):
            result[item.get("colnum")] = key
    return result


def _normalize_custom_columns(books, col_map):
    if not col_map:
        return books
    for book in books:
        for colnum, key in col_map.items():
            if colnum in book:
                book[key] = book.pop(colnum)
    return books


def _chunked(items, size=500):
    for start in range(0, len(items), size):
        yield items[start:start + size]


class BookExploreService:
    @classmethod
    def keyword_status(cls):
        from webserver.services.book_explore_index_service import BookExploreIndexService
        return BookExploreIndexService.get().keyword_status()

    @classmethod
    async def load_raw_books(cls, handler, ids):
        ids = list(ids)
        if not ids:
            return {}
        calibre_db = getattr(handler, "calibre_db", None)
        getter = getattr(calibre_db, "get_data_as_dict", None) if calibre_db is not None else None
        if not callable(getter):
            return {}
        kwargs = calibre_fast.list_kwargs()
        col_map = _custom_column_map(handler)
        result = {}
        for chunk in _chunked(ids):
            books = await _await_read(handler, getter, ids=list(chunk), **kwargs)
            _normalize_custom_columns(books or [], col_map)
            for book in books or []:
                if "id" in book:
                    result[book["id"]] = book
        return result

    @classmethod
    def build_dimensions(cls, book, keyword_status=None):
        nodes = []
        authors = []
        seen_authors = set()
        for author in book.get("authors") or []:
            if _is_skip_name(author):
                continue
            name = str(author).strip()
            if name in seen_authors:
                continue
            seen_authors.add(name)
            authors.append(name)
            if len(authors) >= MAX_AUTHORS:
                break
        for author in authors:
            nodes.append(cls._dimension_node("author", author))

        publisher = book.get("publisher")
        if not _is_skip_name(publisher):
            nodes.append(cls._dimension_node("publisher", str(publisher).strip()))

        category = book.get(CALIBRE_COLUMN_CATEGORY) or book.get(constants.COLUMN_CATEGORY)
        if not _is_skip_name(category):
            nodes.append(cls._dimension_node("category", str(category).strip()))

        tags = []
        for tag in book.get("tags") or []:
            if tag is None:
                continue
            value = str(tag).strip()
            if not value or value in tags:
                continue
            tags.append(value)
            if len(tags) >= MAX_TAGS:
                break
        for tag in tags:
            nodes.append(cls._dimension_node("tag", tag))

        series = book.get("series")
        if not _is_skip_name(series):
            nodes.append(cls._dimension_node("series", str(series).strip()))

        translators = []
        raw_translators = book.get(CALIBRE_COLUMN_TRANSLATORS)
        if isinstance(raw_translators, (list, tuple)):
            parts = [str(item) for item in raw_translators]
        else:
            parts = re.split(r"[,，]", str(raw_translators or ""))
        for part in parts:
            if _is_skip_name(part):
                continue
            name = str(part).strip()
            if name in translators:
                continue
            translators.append(name)
            if len(translators) >= MAX_TRANSLATORS:
                break
        for translator in translators:
            nodes.append(cls._dimension_node("translator", translator))

        if keyword_status and keyword_status.get("available"):
            for keyword in cls.extract_keywords(book):
                nodes.append(cls._dimension_node("keyword", keyword))

        return nodes[:MAX_DIMENSION_NODES]

    @staticmethod
    def _dimension_node(key, value):
        return {"key": key, "label": DIMENSION_LABELS[key], "value": value}

    @classmethod
    def extract_keywords(cls, book):
        book_id = book.get("id")
        stamp = _cache_stamp(book.get("last_modified"))
        cache_key = (book_id, stamp)
        with _KEYWORD_EXTRACT_LOCK:
            cached = _KEYWORD_EXTRACT_CACHE.get(cache_key)
            if cached is not None:
                _KEYWORD_EXTRACT_CACHE.move_to_end(cache_key)
                return list(cached)

        keywords = cls._extract_keywords_uncached(book)
        if book_id is not None:
            with _KEYWORD_EXTRACT_LOCK:
                _KEYWORD_EXTRACT_CACHE[cache_key] = tuple(keywords)
                _KEYWORD_EXTRACT_CACHE.move_to_end(cache_key)
                while len(_KEYWORD_EXTRACT_CACHE) > _KEYWORD_EXTRACT_MAX:
                    _KEYWORD_EXTRACT_CACHE.popitem(last=False)
        return keywords

    @classmethod
    def _extract_keywords_uncached(cls, book):
        jieba = _load_jieba()
        if jieba is None:
            return []
        title_raw = str(book.get("title") or "").strip()
        clean = clean_title(title_raw)
        authors = {
            str(author).strip().lower()
            for author in (book.get("authors") or [])
            if not _is_skip_name(author)
        }
        blocked = set(authors)
        if title_raw:
            blocked.add(title_raw.lower())
        if clean:
            blocked.add(clean.lower())

        def accept(word, target):
            if not is_valid_keyword(word):
                return False
            lowered = word.strip().lower()
            if lowered in blocked or lowered in target:
                return False
            return True

        title_terms = []

        def add_title(word):
            word = word.strip()
            if len(title_terms) >= MAX_TITLE_KEYWORDS:
                return
            if accept(word, {item.lower() for item in title_terms}):
                title_terms.append(word)

        if clean and len(clean) == 2:
            if is_valid_keyword(clean) and clean.lower() not in authors:
                title_terms.append(clean)
        if clean:
            try:
                tags = jieba.analyse.extract_tags(clean, topK=4, allowPOS=EXTRACT_POS)
            except Exception as err:
                logging.warning("[book_explore] title keyword extraction failed: %s", err)
                tags = []
            for word in tags:
                add_title(word)

        comment_text = strip_ad_text(html_to_text(book.get("comments") or ""))[:KEYWORD_COMMENT_LIMIT]
        comment_terms = []
        if comment_text:
            try:
                tags = jieba.analyse.extract_tags(comment_text, topK=12, allowPOS=EXTRACT_POS)
            except Exception as err:
                logging.warning("[book_explore] comment keyword extraction failed: %s", err)
                tags = []
            seen_comment = {item.lower() for item in title_terms}
            for word in tags:
                if len(comment_terms) >= MAX_COMMENT_KEYWORDS:
                    break
                if accept(word, seen_comment):
                    word = word.strip()
                    seen_comment.add(word.lower())
                    comment_terms.append(word)

        return (title_terms + comment_terms)[:MAX_KEYWORDS]

    @classmethod
    def format_root_book(cls, handler, book):
        cdn = getattr(handler, "cdn_url", "") or ""
        book_id = book.get("id")
        authors = list(book.get("authors") or [])
        ts = cover_stamp(book)
        return {
            "id": book_id,
            "title": book.get("title") or "",
            "author": ", ".join(authors),
            "authors": authors,
            "thumb": f"{cdn}/get/thumb_240_320/{book_id}.jpg?t={ts}&size=240x320",
            "img": f"{cdn}/get/cover/{book_id}.jpg?t={ts}",
        }

    @classmethod
    async def dimensions(cls, handler, book_id):
        books = await cls.load_raw_books(handler, [book_id])
        book = books.get(book_id)
        if not book:
            return None
        status = cls.keyword_status()
        dimensions = cls.build_dimensions(book, status)
        result = {
            "book": cls.format_root_book(handler, book),
            "dimensions": dimensions,
            "keyword_status": status,
        }
        logging.debug(
            "[book_explore] dimensions book_id=%s dims=%s keyword_state=%s available=%s",
            book_id, len(dimensions), status.get("state"), status.get("available"),
        )
        return result

    @classmethod
    def format_card(cls, handler, book):
        cdn = getattr(handler, "cdn_url", "") or ""
        formatted = SimpleBookFormatter(book, cdn).format(include_comments=False)
        formats = [str(fmt).upper() for fmt in (book.get("available_formats") or [])]
        return {
            "id": formatted.get("id"),
            "title": formatted.get("title") or "",
            "author": formatted.get("author") or "",
            "authors": formatted.get("authors") or [],
            "rating": formatted.get("rating"),
            "publisher": formatted.get("publisher"),
            "category": formatted.get("category") or "",
            "series": formatted.get("series"),
            "series_index": formatted.get("series_index"),
            "translators": formatted.get("translators") or [],
            "tags": formatted.get("tags") or [],
            "isbn": formatted.get("isbn"),
            "pubdate": formatted.get("pubdate"),
            "thumb": formatted.get("thumb"),
            "img": formatted.get("img"),
            "formats": formats,
        }

    @classmethod
    def parse_books_args(cls, dimension, value, start, size):
        if dimension not in DIMENSION_ORDER:
            raise ValueError("invalid dimension")
        value = (value or "").strip()
        if not value or len(value) > MAX_VALUE_LENGTH:
            raise ValueError("invalid value")
        try:
            start = int(start if start not in (None, "") else 0)
            size = int(size if size not in (None, "") else DEFAULT_PAGE_SIZE)
        except (TypeError, ValueError):
            raise ValueError("invalid pagination")
        if start < 0 or start > MAX_START:
            raise ValueError("invalid start")
        if size < 1 or size > MAX_PAGE_SIZE:
            raise ValueError("invalid size")
        return dimension, value, start, size

    @classmethod
    async def books(cls, handler, book_id, dimension, value, start, size):
        if dimension == "keyword":
            status = cls.keyword_status()
            if not status.get("available"):
                raise ExploreKeywordUnavailable(status)
            candidates = cls.search_keyword_ids(handler, value)
        else:
            candidates = await cls.query_dimension_ids(handler, dimension, value)

        filtered = [bid for bid in candidates if bid != book_id]
        hidden = handler._invisible_private_book_ids()
        if getattr(hidden, "HIDE_ALL", False):
            filtered = []
        elif hidden:
            filtered = [bid for bid in filtered if bid not in hidden]

        if filtered and CONF.get(ALLOW_READ_RANGE_SETTING, False):
            filtered = await cls._filter_reading_range(handler, filtered)

        total = len(filtered)
        page_ids = filtered[start:start + size]
        summaries = {}
        if page_ids:
            loader_fn = getattr(handler, "load_books_by_ids", None)
            if callable(loader_fn):
                rows = loader_fn(set(page_ids), max_count=0) or []
                summaries = {row["id"]: row for row in rows if "id" in row}
            else:
                logging.debug(
                    "[book_explore] books loader fallback handler=%s",
                    type(handler).__name__,
                )
                summaries = await cls.load_raw_books(handler, page_ids)
        books = []
        for bid in page_ids:
            row = summaries.get(bid)
            if row:
                books.append(cls.format_card(handler, row))

        logging.debug(
            "[book_explore] books book_id=%s dim=%s value_len=%s start=%s size=%s candidates=%s total=%s returned=%s",
            book_id, dimension, len(value), start, size, len(candidates), total, len(books),
        )
        return {
            "dimension": dimension,
            "value": value,
            "start": start,
            "size": size,
            "total": total,
            "has_more": start + size < total,
            "books": books,
        }

    @classmethod
    async def _filter_reading_range(cls, handler, ids):
        filtered = []
        for chunk in _chunked(ids):
            raw = await cls.load_raw_books(handler, chunk)
            for bid in chunk:
                book = raw.get(bid)
                if book and handler.is_book_visible(book):
                    filtered.append(bid)
        return filtered

    @classmethod
    async def query_dimension_ids(cls, handler, dimension, value):
        cache_version = cls._library_version(handler)
        cache_key = f"{dimension}:{value}"
        if cache_version is not None:
            cached = _BOOK_IDS_CACHE.get(cache_key, cache_version)
            if cached is not None:
                return list(cached)

        ids = await cls._fetch_dimension_ids(handler, dimension, value)
        if cache_version is not None:
            _BOOK_IDS_CACHE.put(cache_key, cache_version, tuple(ids))
        return ids

    @staticmethod
    def _library_version(handler):
        try:
            runner = getattr(handler, "library_version", None)
            if callable(runner):
                return runner()
            cache = getattr(handler, "calibre_db_cache", None)
            backend = getattr(cache, "backend", None)
            if backend is not None:
                from webserver.base.query_cache import library_version
                return library_version(backend)
        except Exception:
            logging.debug("[book_explore] library_version unavailable", exc_info=True)
        return None

    @classmethod
    async def _fetch_dimension_ids(cls, handler, dimension, value):
        if dimension == "author":
            sql = (
                "SELECT DISTINCT b.id FROM books b "
                "JOIN books_authors_link l ON l.book = b.id "
                "JOIN authors a ON a.id = l.author "
                "WHERE a.name = ? ORDER BY b.id DESC"
            )
            rows = await _run_sql(handler, sql, (value,))
            return [int(row[0]) for row in rows]
        if dimension == "publisher":
            sql = (
                "SELECT DISTINCT b.id FROM books b "
                "JOIN books_publishers_link l ON l.book = b.id "
                "JOIN publishers p ON p.id = l.publisher "
                "WHERE p.name = ? ORDER BY b.id DESC"
            )
            rows = await _run_sql(handler, sql, (value,))
            return [int(row[0]) for row in rows]
        if dimension == "tag":
            sql = (
                "SELECT DISTINCT b.id FROM books b "
                "JOIN books_tags_link l ON l.book = b.id "
                "JOIN tags t ON t.id = l.tag "
                "WHERE t.name = ? ORDER BY b.id DESC"
            )
            rows = await _run_sql(handler, sql, (value,))
            return [int(row[0]) for row in rows]
        if dimension == "series":
            sql = (
                "SELECT b.id FROM books b JOIN series s ON s.id = b.series "
                "WHERE s.name = ? ORDER BY b.id DESC"
            )
            rows = await _run_sql(handler, sql, (value,))
            return [int(row[0]) for row in rows]
        if dimension == "category":
            meta = cls._column_meta(handler, CALIBRE_COLUMN_CATEGORY)
            if not meta:
                return []
            colnum = int(meta["colnum"])
            table = f"custom_column_{colnum}"
            link_table = f"books_{table}_link"
            sql = (
                f"SELECT DISTINCT l.book FROM {link_table} l "
                f"JOIN {table} c ON c.id = l.value "
                "WHERE c.value = ? ORDER BY l.book DESC"
            )
            rows = await _run_sql(handler, sql, (value,))
            return [int(row[0]) for row in rows]
        if dimension == "translator":
            meta = cls._column_meta(handler, CALIBRE_COLUMN_TRANSLATORS)
            if not meta:
                return []
            colnum = int(meta["colnum"])
            table = f"custom_column_{colnum}"
            link_table = f"books_{table}_link"
            sql = (
                f"SELECT DISTINCT l.book, t.value FROM {table} t "
                f"JOIN {link_table} l ON t.id = l.value "
                "WHERE t.value LIKE ? ORDER BY l.book DESC"
            )
            rows = await _run_sql(handler, sql, (f"%{value}%",))
            ids = []
            for row in rows:
                names = [name.strip() for name in re.split(r"[,，]", str(row[1] or "")) if name.strip()]
                if value in names:
                    ids.append(int(row[0]))
            return ids
        return []

    @staticmethod
    def _column_meta(handler, key):
        meta_map = None
        calibre_db = getattr(handler, "calibre_db", None)
        if calibre_db is not None:
            meta_map = getattr(calibre_db, "field_metadata", None)
        if meta_map is None:
            cache = getattr(handler, "calibre_db_cache", None)
            meta_map = getattr(cache, "field_metadata", None)
        if not meta_map:
            return None
        meta = meta_map.get(key)
        if isinstance(meta, dict) and meta.get("colnum") is not None:
            return meta
        return None

    @classmethod
    def search_keyword_ids(cls, handler, value):
        from webserver.services.book_explore_index_service import BookExploreIndexService
        index_service = BookExploreIndexService.get()
        cache_version = (
            cls._library_version(handler),
            index_service.index_version,
        )
        cache_key = f"keyword:{value}"
        cached = _KEYWORD_RESULT_CACHE.get(cache_key, cache_version)
        if cached is not None:
            return list(cached)

        started = time.monotonic()
        query = cls._build_fts_query(value)
        session = getattr(handler, "sqlite_session", None)
        if session is None:
            raise RuntimeError("sqlite_session unavailable")
        sql = (
            "SELECT rowid AS book_id FROM book_explore_fts "
            "WHERE book_explore_fts MATCH :q "
            "ORDER BY bm25(book_explore_fts, 5.0, 2.0, 1.0), rowid DESC"
        )
        rows = session.execute(text(sql), {"q": query}).fetchall()
        ids = [int(row[0]) for row in rows]
        _KEYWORD_RESULT_CACHE.put(cache_key, cache_version, tuple(ids))
        logging.debug(
            "[book_explore] fts search value_len=%s terms=%s results=%s elapsed_ms=%s",
            len(value), query, len(ids), int((time.monotonic() - started) * 1000),
        )
        return ids

    @classmethod
    def _build_fts_query(cls, value):
        value = (value or "").strip()
        variants = [value]
        for profile in ("s2t", "t2s"):
            try:
                converted = utils.get_opencc(profile).convert(value)
            except Exception as err:
                logging.debug("[book_explore] opencc %s failed: %s", profile, err)
                continue
            if converted and converted not in variants:
                variants.append(converted)

        jieba = _load_jieba(log_missing=False)
        variant_queries = []
        for variant in variants:
            terms = []
            if jieba is not None:
                try:
                    cut_terms = jieba.cut_for_search(variant)
                except Exception as err:
                    logging.debug("[book_explore] cut_for_search failed: %s", err)
                    cut_terms = [variant]
            else:
                cut_terms = [variant]
            for term in cut_terms:
                term = str(term).strip()
                if not term:
                    continue
                if term.isascii():
                    term = term.lower()
                if not is_valid_keyword(term):
                    continue
                if term not in terms:
                    terms.append(term)
            if not terms:
                fallback = variant.strip()
                if fallback:
                    terms = [fallback]
            if not terms:
                continue
            quoted = " AND ".join(cls._fts_quote(term) for term in terms)
            variant_queries.append(f"({quoted})")
        if not variant_queries:
            return '""'
        return " OR ".join(variant_queries)

    @staticmethod
    def _fts_quote(term):
        return '"' + str(term).replace('"', '""') + '"'

    @classmethod
    def info(cls, handler, book_id):
        book = handler.get_book(book_id, fully=True, raise_exception=False, check_visibility=False)
        if not book:
            return None
        formatted = BookFormatter(handler, book).format(with_files=True)
        files = []
        for item in formatted.get("files") or []:
            files.append({
                "format": item.get("format"),
                "size": item.get("size") or 0,
            })
        comments = html_to_text(formatted.get("comments") or "")[:INFO_COMMENT_LIMIT]
        result = {
            "id": formatted.get("id"),
            "title": formatted.get("title") or "",
            "author": formatted.get("author") or "",
            "authors": formatted.get("authors") or [],
            "translators": formatted.get("translators") or [],
            "publisher": formatted.get("publisher"),
            "pubdate": formatted.get("pubdate"),
            "category": formatted.get("category") or "",
            "tags": formatted.get("tags") or [],
            "series": formatted.get("series"),
            "series_index": formatted.get("series_index"),
            "isbn": formatted.get("isbn"),
            "rating": formatted.get("rating"),
            "languages": formatted.get("languages"),
            "comments": comments,
            "thumb": formatted.get("thumb"),
            "files": files,
        }
        logging.debug("[book_explore] info book_id=%s files=%s", book_id, len(files))
        return {"book": result}

    @classmethod
    def tokenize_for_index(cls, text_value, limit=MAX_KEYWORD_TERMS):
        if not text_value:
            return []
        jieba = _load_jieba(log_missing=False)
        if jieba is not None:
            try:
                raw_terms = list(jieba.cut_for_search(text_value))
            except Exception as err:
                logging.debug("[book_explore] index cut_for_search failed: %s", err)
                raw_terms = _CJK_OR_WORD_RE.findall(text_value)
        else:
            raw_terms = _CJK_OR_WORD_RE.findall(text_value)
        terms = []
        seen = set()
        for term in raw_terms:
            term = str(term).strip()
            if not term:
                continue
            if term.isascii():
                term = term.lower()
            if not is_valid_keyword(term):
                continue
            if term in seen:
                continue
            seen.add(term)
            terms.append(term)
            if len(terms) >= limit:
                break
        return terms
