#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

import tornado.escape
import tornado.httpclient

from webserver import loader

CONF = loader.get_settings()

WEREAD_GATEWAY_URL = "https://i.weread.qq.com/api/agent/gateway"
WEREAD_SKILL_VERSION = "1.0.7"
HTTP_TIMEOUT = 30
HTTP_RETRIES = 2
REVIEW_PAGE_SIZE = 100
MAX_REVIEW_PAGES = 30
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

AUTH_ERRCODES = {401, 403, -2010}
RATE_ERRCODES = {429, -2009}
AUTH_HINTS = ("认证", "登录", "token", "apikey", "api key", "unauthorized", "forbidden")
RATE_HINTS = ("频率", "频繁", "rate limit", "too many")


class WereadError(Exception):
    def __init__(self, code: str, message: str = "", upstream_code: Any = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.upstream_code = upstream_code


def _error_summary(value: Any) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    return text.strip()[:160]


def _classify_error(errcode: Any, errmsg: str) -> WereadError:
    hint = (errmsg or "").lower()
    if errcode in AUTH_ERRCODES or any(word in hint for word in AUTH_HINTS):
        return WereadError("weread.auth_failed", errmsg or "微信读书 API Key 无效或已过期", errcode)
    if errcode in RATE_ERRCODES or any(word in hint for word in RATE_HINTS):
        return WereadError("weread.rate_limited", errmsg or "微信读书接口请求过于频繁，请稍后重试", errcode)
    return WereadError("weread.upstream_error", errmsg or "微信读书接口返回错误", errcode)


def _client():
    return tornado.httpclient.AsyncHTTPClient(force_instance=True)


async def call_gateway(
    api_key: str,
    api_name: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    timeout: int = HTTP_TIMEOUT,
    retries: int = HTTP_RETRIES,
) -> Dict[str, Any]:
    payload = {"api_name": api_name, "skill_version": WEREAD_SKILL_VERSION}
    for key, value in (params or {}).items():
        if value is not None:
            payload[key] = value
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body = tornado.escape.json_encode(payload)
    attempts = max(0, int(retries)) + 1
    last_timeout = False
    for attempt in range(attempts):
        logging.debug("[weread] gateway request api=%s attempt=%d payload_keys=%s", api_name, attempt + 1, sorted(payload.keys()))
        request = tornado.httpclient.HTTPRequest(
            WEREAD_GATEWAY_URL,
            method="POST",
            headers=headers,
            body=body,
            connect_timeout=10,
            request_timeout=timeout,
            validate_cert=True,
        )
        try:
            response = await _client().fetch(request, raise_error=False)
        except Exception as err:
            last_timeout = True
            if attempt + 1 >= attempts:
                logging.warning("[weread] gateway network failure api=%s retries=%d: %s", api_name, attempt, err)
                raise WereadError("weread.upstream_timeout", "微信读书接口请求超时") from err
            await asyncio.sleep(0.5 * (attempt + 1))
            continue
        status = response.code
        if status in (401, 403):
            raise WereadError("weread.auth_failed", "微信读书 API Key 无效或已过期", status)
        if status in (429, 502, 503, 504) and attempt + 1 < attempts:
            logging.debug("[weread] gateway retryable status api=%s code=%s", api_name, status)
            await asyncio.sleep(0.5 * (attempt + 1))
            continue
        if status == 429:
            raise WereadError("weread.rate_limited", "微信读书接口请求过于频繁，请稍后重试", status)
        if status >= 500:
            raise WereadError("weread.upstream_error", f"微信读书接口暂不可用（HTTP {status}）", status)
        if status >= 400:
            raise WereadError("weread.invalid_response", f"微信读书接口返回异常状态（HTTP {status}）", status)
        raw = response.body or b""
        if len(raw) > MAX_RESPONSE_BYTES:
            raise WereadError("weread.invalid_response", "微信读书接口响应过大")
        try:
            data = tornado.escape.json_decode(raw)
        except Exception as err:
            raise WereadError("weread.invalid_response", "微信读书接口响应不是合法 JSON") from err
        if not isinstance(data, dict):
            raise WereadError("weread.invalid_response", "微信读书接口响应格式异常")
        errcode = data.get("errcode", 0)
        if errcode not in (0, None):
            errmsg = _error_summary(data.get("errmsg") or data.get("msg") or "")
            logging.debug("[weread] gateway business error api=%s errcode=%s", api_name, errcode)
            raise _classify_error(errcode, errmsg)
        return data
    if last_timeout:
        raise WereadError("weread.upstream_timeout", "微信读书接口请求超时")
    raise WereadError("weread.upstream_error", "微信读书接口请求失败")


def _required_list(data: Dict[str, Any], key: str, api_name: str) -> List[Any]:
    value = data.get(key)
    if not isinstance(value, list):
        raise WereadError("weread.invalid_response", f"微信读书接口缺少 {key} 数据")
    return value


def _notice(data: Dict[str, Any]) -> str:
    info = data.get("upgrade_info")
    if not info:
        return ""
    if isinstance(info, dict):
        return _error_summary(info.get("msg") or info.get("message") or info.get("title") or "")
    return _error_summary(info)


async def fetch_notebooks_page(api_key: str, count: int = 20, last_sort: Any = None) -> Dict[str, Any]:
    params: Dict[str, Any] = {"count": count}
    if last_sort is not None:
        params["lastSort"] = last_sort
    data = await call_gateway(api_key, "/user/notebooks", params)
    books = _required_list(data, "books", "/user/notebooks")
    return {
        "books": books,
        "has_more": bool(data.get("hasMore")),
        "total_book_count": int(data.get("totalBookCount") or 0),
        "total_note_count": int(data.get("totalNoteCount") or 0),
        "notice": _notice(data),
    }


async def validate_api_key(api_key: str) -> Dict[str, Any]:
    data = await call_gateway(api_key, "/user/notebooks", {"count": 1})
    _required_list(data, "books", "/user/notebooks")
    return {"notice": _notice(data)}


def next_notebook_cursor(books: List[Dict[str, Any]], last_sort: Any) -> Any:
    if not books:
        return None
    last = books[-1]
    value = last.get("sort")
    if value is None:
        return None
    try:
        cursor = int(value)
    except (TypeError, ValueError):
        return None
    if last_sort is not None and cursor == int(last_sort):
        return None
    return cursor


async def fetch_all_notebooks(api_key: str, max_pages: int = 50) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    cursor = None
    seen = set()
    for _ in range(max_pages):
        page = await fetch_notebooks_page(api_key, count=50, last_sort=cursor)
        books = page["books"]
        items.extend(books)
        if not page["has_more"]:
            break
        next_cursor = next_notebook_cursor(books, cursor)
        if next_cursor is None or next_cursor in seen:
            raise WereadError("weread.cursor_stalled", "微信读书列表分页游标未前进")
        seen.add(next_cursor)
        cursor = next_cursor
    return items


async def fetch_bookmarklist(api_key: str, book_id: str) -> Dict[str, Any]:
    data = await call_gateway(api_key, "/book/bookmarklist", {"bookId": book_id})
    updated = _required_list(data, "updated", "/book/bookmarklist")
    chapters = data.get("chapters") if isinstance(data.get("chapters"), list) else []
    return {"updated": updated, "chapters": chapters, "book": data.get("book") or {}, "notice": _notice(data)}


async def fetch_all_reviews(api_key: str, book_id: str, page_size: int = REVIEW_PAGE_SIZE) -> Dict[str, Any]:
    reviews: List[Dict[str, Any]] = []
    synckey: Any = 0
    seen = set()
    pages = 0
    notice = ""
    while True:
        pages += 1
        if pages > MAX_REVIEW_PAGES:
            raise WereadError("weread.too_many_notes", "该书想法数量过多，暂不支持一次导入")
        data = await call_gateway(api_key, "/review/list/mine", {"bookid": book_id, "synckey": synckey, "count": page_size})
        batch = _required_list(data, "reviews", "/review/list/mine")
        reviews.extend(batch)
        notice = notice or _notice(data)
        has_more = bool(data.get("hasMore"))
        if not has_more:
            break
        next_key = data.get("synckey")
        if next_key in (None, 0, "0") or next_key == synckey or next_key in seen:
            raise WereadError("weread.cursor_stalled", "微信读书想法分页游标未前进")
        seen.add(synckey)
        synckey = next_key
    return {"reviews": reviews, "pages": pages, "notice": notice}
