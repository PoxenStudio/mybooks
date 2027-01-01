#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import datetime
import json
import logging
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from webserver import loader
from webserver.models import WereadBookBinding, WereadConnection
from webserver.services import sync_import_service
from webserver.services.sync_import_service import ID_PREFIX, SyncImportError
from webserver.services.weread import gateway, matcher, secret_box
from webserver.services.weread.gateway import WereadError

CONF = loader.get_settings()

WEREAD_GATEWAY_URL = gateway.WEREAD_GATEWAY_URL
WEREAD_SKILL_VERSION = gateway.WEREAD_SKILL_VERSION
HTTP_TIMEOUT = gateway.HTTP_TIMEOUT
HTTP_RETRIES = gateway.HTTP_RETRIES
PREVIEW_TTL_SECONDS = 900
MAX_NOTES_PER_BOOK = 4000
CFI_CHUNK_SIZE = 2000
PREVIEW_CONCURRENCY = 4
MAX_CANDIDATES = 5
NOTEBOOK_PAGE_MAX = 50
PREVIEW_MAX_SECONDS = 180
MAX_PREVIEWS_PER_USER = 4
MAX_PREVIEWS_TOTAL = 200

_WEREAD_BOOK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PREVIEW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_COLOR_MAP = {
    0: "yellow",
    1: "yellow",
    2: "blue",
    3: "green",
    4: "red",
    5: "purple",
    6: "orange",
}
_COLOR_NAMES = {"yellow", "blue", "green", "red", "purple", "orange"}

_sessions: Dict[str, Dict[str, Any]] = {}
_locks: Dict[int, asyncio.Lock] = {}
_cfi_semaphore: Optional[asyncio.Semaphore] = None


def _now_dt():
    return datetime.datetime.now()


def _dt_ms(value) -> int:
    if not value:
        return 0
    try:
        return int(value.timestamp() * 1000)
    except Exception:
        return 0


def _current_ms() -> int:
    return int(time.time() * 1000)


def _configured() -> bool:
    return bool(CONF.get("ENABLE_WEREAD_IMPORT", True))


def feature_enabled() -> bool:
    return _configured()


def reset_state() -> None:
    _sessions.clear()
    _locks.clear()


def get_user_lock(uid: int) -> asyncio.Lock:
    lock = _locks.get(int(uid))
    if lock is None:
        lock = asyncio.Lock()
        _locks[int(uid)] = lock
    return lock


def _cfi_gate() -> asyncio.Semaphore:
    global _cfi_semaphore
    if _cfi_semaphore is None:
        _cfi_semaphore = asyncio.Semaphore(PREVIEW_CONCURRENCY)
    return _cfi_semaphore


def validate_api_key_input(api_key: Any) -> str:
    if not isinstance(api_key, str):
        raise WereadError("weread.invalid_key", "API Key 格式不正确")
    cleaned = api_key.strip()
    if len(cleaned) < 8 or len(cleaned) > 512:
        raise WereadError("weread.invalid_key", "API Key 长度不正确")
    if any(ord(ch) < 32 or ord(ch) > 126 or ch.isspace() for ch in cleaned):
        raise WereadError("weread.invalid_key", "API Key 包含非法字符")
    return cleaned


def _connection_state(conn: Optional[WereadConnection]) -> str:
    if conn is None:
        return "none"
    if conn.last_error_code in ("weread.auth_failed",):
        return "invalid"
    return "connected"


def connection_payload(conn: Optional[WereadConnection]) -> Dict[str, Any]:
    return {
        "state": _connection_state(conn),
        "mask": conn.key_mask if conn else "",
        "connected_at": _dt_ms(conn.connected_at) if conn else 0,
        "last_verified_at": _dt_ms(conn.last_verified_at) if conn else 0,
        "last_error_code": (conn.last_error_code or "") if conn else "",
        "limits": {
            "max_notes_per_book": MAX_NOTES_PER_BOOK,
            "preview_ttl_seconds": PREVIEW_TTL_SECONDS,
        },
    }


def get_connection(db, uid: int) -> Optional[WereadConnection]:
    return db.query(WereadConnection).filter(WereadConnection.reader_id == uid).one_or_none()


def get_status(db, uid: int) -> Dict[str, Any]:
    return connection_payload(get_connection(db, uid))


def _load_api_key(db, uid: int) -> str:
    conn = get_connection(db, uid)
    if conn is None:
        raise WereadError("weread.not_configured", "请先填写并验证微信读书 API Key")
    try:
        return secret_box.decrypt(conn.key_ciphertext)
    except Exception as err:
        logging.error("[weread] decrypt api key failed uid=%s: %s", uid, err)
        raise WereadError("weread.not_configured", "已保存的 API Key 无法解密，请重新填写") from err


def _record_error(uid: int, code: str, db=None) -> None:
    db = db or WereadConnection._session()
    try:
        conn = get_connection(db, uid)
        if conn is None:
            return
        conn.last_error_code = (code or "")[:32]
        conn.update_time = _now_dt()
        db.commit()
    except Exception:
        db.rollback()
        logging.warning("[weread] record error code failed uid=%s code=%s", uid, code)


def _clear_error(uid: int, db=None) -> None:
    db = db or WereadConnection._session()
    try:
        conn = get_connection(db, uid)
        if conn is None or not conn.last_error_code:
            return
        conn.last_error_code = ""
        conn.update_time = _now_dt()
        db.commit()
    except Exception:
        db.rollback()
        logging.debug("[weread] clear error code failed uid=%s", uid)


async def connect_api_key(db, uid: int, api_key: Any) -> Dict[str, Any]:
    cleaned = validate_api_key_input(api_key)
    logging.info("[weread] connect start uid=%s", uid)
    try:
        await gateway.validate_api_key(cleaned)
    except WereadError as err:
        logging.warning("[weread] connect verify failed uid=%s code=%s", uid, err.code)
        raise
    try:
        ciphertext = secret_box.encrypt(cleaned)
    except Exception as err:
        logging.error("[weread] encrypt api key failed uid=%s: %s", uid, err)
        raise WereadError("weread.invalid_response", "API Key 保存失败，请稍后重试") from err
    now = _now_dt()
    try:
        conn = get_connection(db, uid)
        if conn is None:
            conn = WereadConnection(
                reader_id=uid,
                key_ciphertext=ciphertext,
                key_mask=secret_box.mask_key(cleaned),
                last_error_code="",
                connected_at=now,
                last_verified_at=now,
                create_time=now,
                update_time=now,
            )
            db.add(conn)
        else:
            conn.key_ciphertext = ciphertext
            conn.key_mask = secret_box.mask_key(cleaned)
            conn.last_error_code = ""
            conn.last_verified_at = now
            conn.update_time = now
        db.commit()
    except Exception:
        db.rollback()
        logging.exception("[weread] save connection failed uid=%s", uid)
        raise WereadError("weread.invalid_response", "API Key 保存失败，请稍后重试")
    logging.info("[weread] connect success uid=%s", uid)
    return connection_payload(get_connection(db, uid))


def disconnect(db, uid: int) -> None:
    db.query(WereadConnection).filter(WereadConnection.reader_id == uid).delete(synchronize_session=False)
    db.query(WereadBookBinding).filter(WereadBookBinding.reader_id == uid).delete(synchronize_session=False)
    db.commit()
    clear_user_sessions(uid)
    logging.info("[weread] disconnect uid=%s", uid)


def get_bindings(db, uid: int) -> Dict[str, WereadBookBinding]:
    rows = db.query(WereadBookBinding).filter(WereadBookBinding.reader_id == uid).all()
    return {str(row.weread_book_id): row for row in rows}


def get_binding(db, uid: int, weread_book_id: str) -> Optional[WereadBookBinding]:
    return (
        db.query(WereadBookBinding)
        .filter(
            WereadBookBinding.reader_id == uid,
            WereadBookBinding.weread_book_id == str(weread_book_id),
        )
        .one_or_none()
    )


def _upsert_binding(db, uid: int, weread_book_id: str, book_id: int, method: str, title: str = "") -> WereadBookBinding:
    now = _now_dt()
    binding = get_binding(db, uid, weread_book_id)
    if binding is None:
        binding = WereadBookBinding(
            reader_id=uid,
            weread_book_id=str(weread_book_id),
            book_id=int(book_id),
            method=method,
            weread_title=str(title or "")[:256],
            create_time=now,
            update_time=now,
        )
        db.add(binding)
    else:
        binding.book_id = int(book_id)
        binding.method = method
        if title:
            binding.weread_title = str(title)[:256]
        binding.update_time = now
    return binding


def save_manual_match(
    db,
    uid: int,
    weread_book_id: Any,
    book_id: Any,
    weread_title: str = "",
    local_book: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if not isinstance(weread_book_id, str) or not _WEREAD_BOOK_ID_RE.match(weread_book_id):
        raise WereadError("params.invalid", "非法的 weread_book_id 参数")
    if not isinstance(book_id, int) or book_id <= 0:
        raise WereadError("params.invalid", "非法的 book_id 参数")
    try:
        _upsert_binding(db, uid, weread_book_id, book_id, "manual", weread_title)
        db.commit()
    except Exception:
        db.rollback()
        logging.exception("[weread] save manual match failed uid=%s weread=%s book=%s", uid, weread_book_id, book_id)
        raise WereadError("weread.upstream_error", "保存匹配关系失败")
    logging.info("[weread] manual match saved uid=%s weread=%s book=%s", uid, weread_book_id, book_id)
    return {
        "status": "matched",
        "book_id": int(book_id),
        "book": local_book or {},
        "method": "binding",
        "confidence": 1.0,
        "reason": "",
        "candidates": [],
    }


def _normalize_notebook(item: Dict[str, Any]) -> Dict[str, Any]:
    book = item.get("book") if isinstance(item.get("book"), dict) else {}
    weread_id = item.get("bookId")
    if weread_id in (None, ""):
        weread_id = item.get("book_id") or item.get("bookid") or ""
    title = book.get("title") or item.get("title") or ""
    author = book.get("author") or item.get("author") or ""
    cover = book.get("cover") or item.get("cover") or ""
    if not (isinstance(cover, str) and cover.startswith(("http://", "https://"))):
        cover = ""
    isbn = book.get("isbn") or item.get("isbn") or ""
    sort_value = item.get("sort")
    try:
        sort_number = int(sort_value) if sort_value is not None else 0
    except (TypeError, ValueError):
        sort_number = 0
    return {
        "weread_book_id": str(weread_id),
        "title": str(title),
        "author": str(author),
        "cover": cover,
        "isbn": str(isbn),
        "note_count": int(item.get("noteCount") or 0),
        "review_count": int(item.get("reviewCount") or 0),
        "bookmark_count": int(item.get("bookmarkCount") or 0),
        "reading_progress": int(item.get("readingProgress") or 0),
        "marked_status": int(item.get("markedStatus") or 0),
        "sort": sort_number,
    }


async def list_notebooks(
    db,
    uid: int,
    count: int,
    last_sort: Optional[int],
    index: Dict[str, Any],
    hidden_ids: set,
) -> Dict[str, Any]:
    if count < 1 or count > NOTEBOOK_PAGE_MAX:
        raise WereadError("params.invalid", "count 参数超出范围")
    bindings = get_bindings(db, uid)
    api_key = _load_api_key(db, uid)
    logging.debug("[weread] notebooks start uid=%s count=%s last_sort=%s", uid, count, last_sort)
    try:
        page = await gateway.fetch_notebooks_page(api_key, count=count, last_sort=last_sort)
    except WereadError as err:
        if err.code in ("weread.auth_failed", "weread.rate_limited"):
            _record_error(uid, err.code)
        elif err.code == "weread.upstream_timeout":
            _record_error(uid, err.code)
        logging.warning("[weread] notebooks failed uid=%s code=%s", uid, err.code)
        raise
    _clear_error(uid)
    cursor = gateway.next_notebook_cursor(page["books"], last_sort)
    if page["has_more"]:
        if cursor is None or (last_sort is not None and cursor >= int(last_sort)):
            logging.warning("[weread] notebooks cursor stalled uid=%s last_sort=%s cursor=%s", uid, last_sort, cursor)
            raise WereadError("weread.cursor_stalled", "微信读书列表分页游标未前进")
    result_books = []
    stale_binding_ids = []
    for raw in page["books"]:
        if not isinstance(raw, dict):
            continue
        item = _normalize_notebook(raw)
        weread_id = item["weread_book_id"]
        binding = bindings.get(weread_id)
        bind_book_id = int(binding.book_id) if binding and binding.book_id else None
        item["match"] = matcher.match_book(
            item,
            index,
            hidden_ids=hidden_ids,
            binding_book_id=bind_book_id,
        )
        if binding is not None and item["match"].get("method") != "binding":
            stale_binding_ids.append(binding.id)
        result_books.append(item)
    if stale_binding_ids:
        try:
            db.query(WereadBookBinding).filter(
                WereadBookBinding.id.in_(stale_binding_ids)
            ).delete(synchronize_session=False)
            db.commit()
            logging.info("[weread] removed stale bindings uid=%s count=%d", uid, len(stale_binding_ids))
        except Exception:
            db.rollback()
            logging.warning("[weread] remove stale bindings failed uid=%s", uid)
    return {
        "books": result_books,
        "has_more": bool(page["has_more"]),
        "next_last_sort": int(cursor) if cursor is not None else 0,
        "total_book_count": page["total_book_count"],
        "total_note_count": page["total_note_count"],
        "notice": page["notice"],
    }


def list_library_books(
    query: str,
    limit: int,
    index: Dict[str, Any],
    hidden_ids: set,
) -> List[Dict[str, Any]]:
    if len(query) > 100:
        raise WereadError("params.invalid", "搜索关键词过长")
    limit = max(1, min(int(limit), 50))
    return matcher.search_library(index, hidden_ids, query, limit)


def _color_name(value: Any) -> str:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered.isdigit():
            value = int(lowered)
        elif lowered in _COLOR_NAMES:
            return lowered
        else:
            return "yellow"
    try:
        number = int(value)
    except (TypeError, ValueError):
        return "yellow"
    return _COLOR_MAP.get(number, "yellow")


def _timestamp_ms(value: Any) -> int:
    if value is None or value == "":
        return _current_ms()
    if isinstance(value, bool):
        return _current_ms()
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _current_ms()
    if number <= 0:
        return _current_ms()
    return int(number * 1000) if number < 1_000_000_000_000 else int(number)


def _range_key(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except TypeError:
        return str(value)


def _normalize_match_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def _chapter_map(chapters: Any) -> Dict[str, str]:
    result: Dict[str, str] = {}
    if not isinstance(chapters, list):
        return result
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        uid = chapter.get("chapterUid")
        if uid in (None, ""):
            uid = chapter.get("chapterId") or chapter.get("id")
        title = chapter.get("title") or chapter.get("chapterName") or ""
        if uid not in (None, ""):
            result[str(uid)] = str(title)
    return result


def merge_book_notes(bookmark_data: Dict[str, Any], review_data: Dict[str, Any]) -> Dict[str, Any]:
    chapters = _chapter_map(bookmark_data.get("chapters"))
    skipped_empty = 0
    highlights: List[Dict[str, Any]] = []
    for order, raw in enumerate(bookmark_data.get("updated") or []):
        if not isinstance(raw, dict):
            skipped_empty += 1
            continue
        if raw.get("type") == 0:
            skipped_empty += 1
            continue
        text = str(raw.get("markText") or raw.get("text") or "")
        if not text.strip():
            skipped_empty += 1
            continue
        bookmark_id = raw.get("bookmarkId")
        if bookmark_id in (None, ""):
            skipped_empty += 1
            continue
        chapter_uid = raw.get("chapterUid")
        chapter_key = "" if chapter_uid in (None, "") else str(chapter_uid)
        range_value = raw.get("range")
        entry = {
            "bookmarkId": str(bookmark_id),
            "chapterUid": chapter_key,
            "range": range_value,
            "text": text,
            "createdAt": _timestamp_ms(raw.get("createTime") or raw.get("createdAt")),
            "color": _color_name(raw.get("colorStyle") or raw.get("color")),
            "contextAbstract": "",
            "thoughts": [],
            "primary": False,
            "_order": order,
        }
        highlights.append(entry)
    primary_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for entry in highlights:
        key = (entry["chapterUid"], _range_key(entry["range"]))
        current = primary_by_key.get(key)
        if current is None or (entry["createdAt"], entry["_order"]) < (current["createdAt"], current["_order"]):
            primary_by_key[key] = entry
    for entry in highlights:
        key = (entry["chapterUid"], _range_key(entry["range"]))
        entry["primary"] = primary_by_key.get(key) is entry
        entry.pop("_order", None)

    review_anchors: List[Dict[str, Any]] = []
    for item in review_data.get("reviews") or []:
        if not isinstance(item, dict):
            skipped_empty += 1
            continue
        review = item.get("review") if isinstance(item.get("review"), dict) else item
        content = str(review.get("content") or "")
        abstract = str(review.get("abstract") or "")
        if not content.strip() and not abstract.strip():
            skipped_empty += 1
            continue
        review_id = review.get("reviewId")
        if review_id in (None, ""):
            review_id = review.get("review_id") or review.get("id")
        if review_id in (None, ""):
            skipped_empty += 1
            continue
        chapter_uid = review.get("chapterUid")
        chapter_key = "" if chapter_uid in (None, "") else str(chapter_uid)
        chapter_name = chapters.get(chapter_key) or review.get("chapterName") or ""
        context_abstract = str(review.get("contextAbstract") or "")
        created_at = _timestamp_ms(review.get("createTime") or review.get("createdAt"))
        linked = None
        if abstract.strip():
            review_range = review.get("range")
            if review_range not in (None, ""):
                linked = primary_by_key.get((chapter_key, _range_key(review_range)))
            if linked is None:
                target = _normalize_match_text(abstract)
                matches = [
                    entry
                    for entry in highlights
                    if entry["primary"]
                    and (not chapter_key or entry["chapterUid"] == chapter_key)
                    and _normalize_match_text(entry["text"]) == target
                ]
                unique_ids = {entry["bookmarkId"] for entry in matches}
                if len(unique_ids) == 1:
                    linked = matches[0]
        if linked is not None:
            if context_abstract and not linked.get("contextAbstract"):
                linked["contextAbstract"] = context_abstract
            if content.strip():
                linked["thoughts"].append((created_at, content))
            continue
        if abstract.strip():
            kind = "note"
        elif chapter_key or review.get("chapterIdx") not in (None, "") or review.get("chapterName"):
            kind = "chapter_comment"
        else:
            kind = "book_review"
        review_anchors.append(
            {
                "id": f"rv:{review_id}",
                "text": abstract,
                "chapterHint": str(chapter_name or ""),
                "contextAbstract": context_abstract,
                "range": review.get("range"),
                "note": content,
                "color": "yellow",
                "style": "highlight",
                "createdAt": created_at,
                "source": "wxread",
                "kind": kind,
            }
        )

    anchors: List[Dict[str, Any]] = []
    for entry in highlights:
        thoughts = sorted(entry["thoughts"], key=lambda item: item[0])
        note = "\n\n".join(text for _, text in thoughts if text)
        anchors.append(
            {
                "id": f"bm:{entry['bookmarkId']}",
                "text": entry["text"],
                "chapterHint": chapters.get(entry["chapterUid"], ""),
                "contextAbstract": entry.get("contextAbstract") or "",
                "range": entry.get("range"),
                "note": note,
                "color": entry["color"],
                "style": "highlight",
                "createdAt": entry["createdAt"],
                "source": "wxread",
                "kind": "note" if note else "highlight",
            }
        )
    anchors.extend(review_anchors)
    kinds = {"highlight": 0, "note": 0, "chapter_comment": 0, "book_review": 0}
    for anchor in anchors:
        kind = anchor.get("kind") or "highlight"
        kinds[kind] = kinds.get(kind, 0) + 1
    return {"anchors": anchors, "kinds": kinds, "skipped_empty": skipped_empty}


async def fetch_anchors(api_key: str, weread_book_id: str) -> Dict[str, Any]:
    bookmark_data = await gateway.fetch_bookmarklist(api_key, weread_book_id)
    review_data = await gateway.fetch_all_reviews(api_key, weread_book_id)
    merged = merge_book_notes(bookmark_data, review_data)
    merged["review_pages"] = review_data.get("pages", 0)
    merged["notice"] = bookmark_data.get("notice") or review_data.get("notice") or ""
    return merged


def _purge_sessions(now_ms: Optional[int] = None) -> None:
    now_ms = now_ms or _current_ms()
    expired = [key for key, value in _sessions.items() if int(value.get("expires_at") or 0) <= now_ms]
    for key in expired:
        _sessions.pop(key, None)


def _store_session(uid: int, session: Dict[str, Any]) -> None:
    _purge_sessions()
    user_keys = [key for key, value in _sessions.items() if value.get("uid") == uid]
    if len(user_keys) >= MAX_PREVIEWS_PER_USER:
        user_keys.sort(key=lambda key: _sessions[key].get("created_at") or 0)
        for key in user_keys[: len(user_keys) - MAX_PREVIEWS_PER_USER + 1]:
            _sessions.pop(key, None)
    while len(_sessions) >= MAX_PREVIEWS_TOTAL:
        oldest = min(_sessions, key=lambda key: _sessions[key].get("created_at") or 0)
        _sessions.pop(oldest, None)
    _sessions[session["preview_id"]] = session


def get_session(uid: int, preview_id: Any) -> Dict[str, Any]:
    if not isinstance(preview_id, str) or not _PREVIEW_ID_RE.match(preview_id):
        raise WereadError("weread.session_expired", "预览已过期，请重新生成预览")
    _purge_sessions()
    session = _sessions.get(preview_id)
    if session is None or session.get("uid") != uid:
        raise WereadError("weread.session_expired", "预览已过期，请重新生成预览")
    return session


def delete_session(preview_id: str) -> None:
    _sessions.pop(preview_id, None)


def clear_user_sessions(uid: int) -> None:
    for key in [key for key, value in _sessions.items() if value.get("uid") == uid]:
        _sessions.pop(key, None)


def _chunked(items: List[Any], size: int) -> List[List[Any]]:
    return [items[index:index + size] for index in range(0, len(items), size)]


def _compute_preview_stats(session: Dict[str, Any]) -> Dict[str, Any]:
    results_by_id = {item.get("id"): item for item in session.get("cfi_results") or []}
    counts = {"ok": 0, "reused": 0, "degraded": 0, "no_match": 0, "ambiguous": 0, "error": 0}
    kinds = {"highlight": 0, "note": 0, "chapter_comment": 0, "book_review": 0}
    items = []
    for anchor in session.get("anchors") or []:
        result = results_by_id.get(anchor["id"]) or {}
        status = result.get("status") or "error"
        cfi = result.get("cfi") or ""
        is_ok = status == "ok" and bool(cfi)
        if is_ok:
            counts["ok"] += 1
            if result.get("reused"):
                counts["reused"] += 1
            if result.get("degraded"):
                counts["degraded"] += 1
        elif status in ("no_match", "ambiguous"):
            counts[status] += 1
        else:
            counts["error"] += 1
        kind = anchor.get("kind") or "highlight"
        kinds[kind] = kinds.get(kind, 0) + 1
        items.append(
            {
                "id": anchor["id"],
                "kind": kind,
                "status": status,
                "reused": bool(result.get("reused")),
                "degraded": result.get("degraded") or "",
                "match_count": int(result.get("matchCount") or 0),
                "ambiguous_resolution": result.get("ambiguousResolution") or "",
                "error": result.get("error") or "",
                "text_preview": str(anchor.get("text") or "")[:80],
                "chapter_hint": anchor.get("chapterHint") or "",
            }
        )
    summary = {
        "total": len(session.get("anchors") or []),
        "ok": counts["ok"],
        "reused": counts["reused"],
        "degraded": counts["degraded"],
        "no_match": counts["no_match"],
        "ambiguous": counts["ambiguous"],
        "error": counts["error"],
        "skipped_empty": int(session.get("skipped_empty") or 0),
        "kinds": kinds,
    }
    return {"summary": summary, "items": items, "counts": counts, "results_by_id": results_by_id}


def preview_payload(session: Dict[str, Any]) -> Dict[str, Any]:
    computed = _compute_preview_stats(session)
    return {
        "err": "ok",
        "preview_id": session["preview_id"],
        "weread_book_id": session["weread_book_id"],
        "book_id": session["book_id"],
        "book_hash": session["book_hash"],
        "on_ambiguous": session["on_ambiguous"],
        "expires_at": session["expires_at"],
        "summary": computed["summary"],
        "items": computed["items"],
        "notice": session.get("notice") or "",
    }


def _binding_book_id(db, uid: int, weread_book_id: str) -> Optional[int]:
    binding = get_binding(db, uid, weread_book_id)
    return int(binding.book_id) if binding and binding.book_id else None


async def create_preview(
    db,
    uid: int,
    weread_book_id: str,
    book_id: int,
    book_hash: str,
    epub_path: str,
    on_ambiguous: str = "error",
) -> Dict[str, Any]:
    if not _WEREAD_BOOK_ID_RE.match(str(weread_book_id or "")):
        raise WereadError("params.invalid", "非法的 weread_book_id 参数")
    if not isinstance(book_id, int) or book_id <= 0:
        raise WereadError("params.invalid", "非法的 book_id 参数")
    if on_ambiguous not in ("error", "first_match"):
        raise WereadError("params.invalid", "非法的 on_ambiguous 参数")
    api_key = _load_api_key(db, uid)
    logging.info("[weread.import] preview start uid=%s weread=%s book=%s", uid, weread_book_id, book_id)

    async def _run():
        merged = await fetch_anchors(api_key, weread_book_id)
        anchors = merged["anchors"]
        if not anchors:
            raise WereadError("weread.no_item", "没有可导入的划线或想法")
        if len(anchors) > MAX_NOTES_PER_BOOK:
            raise WereadError("weread.too_many_notes", "该书笔记数量过多，暂不支持一次导入")
        results: List[Dict[str, Any]] = []
        for chunk in _chunked(anchors, CFI_CHUNK_SIZE):
            async with _cfi_gate():
                batch = await sync_import_service.preview(
                    uid,
                    book_hash,
                    epub_path,
                    chunk,
                    on_ambiguous=on_ambiguous,
                    force=False,
                )
            results.extend(batch)
        return merged, anchors, results

    started = time.monotonic()
    try:
        merged, anchors, results = await asyncio.wait_for(_run(), timeout=PREVIEW_MAX_SECONDS)
    except asyncio.TimeoutError as err:
        logging.warning("[weread.import] preview timeout uid=%s weread=%s", uid, weread_book_id)
        raise WereadError("weread.timeout", "处理超时，请稍后重试") from err
    except SyncImportError as err:
        logging.warning("[weread.import] preview cfi failed uid=%s weread=%s: %s", uid, weread_book_id, err)
        raise WereadError("sync.import.failed", f"批注定位失败：{err}") from err
    except WereadError as err:
        if err.code in ("weread.auth_failed", "weread.rate_limited", "weread.upstream_timeout"):
            _record_error(uid, err.code)
        logging.warning("[weread.import] preview failed uid=%s weread=%s code=%s", uid, weread_book_id, err.code)
        raise
    _clear_error(uid)
    now_ms = _current_ms()
    session = {
        "preview_id": secrets.token_urlsafe(12),
        "uid": uid,
        "weread_book_id": weread_book_id,
        "book_id": book_id,
        "book_hash": book_hash,
        "epub_path": epub_path,
        "anchors": anchors,
        "cfi_results": results,
        "on_ambiguous": on_ambiguous,
        "kinds": merged.get("kinds") or {},
        "skipped_empty": int(merged.get("skipped_empty") or 0),
        "notice": merged.get("notice") or "",
        "created_at": now_ms,
        "expires_at": now_ms + PREVIEW_TTL_SECONDS * 1000,
    }
    _store_session(uid, session)
    payload = preview_payload(session)
    elapsed = int((time.monotonic() - started) * 1000)
    logging.info(
        "[weread.import] preview done uid=%s weread=%s total=%d ok=%d no_match=%d ambiguous=%d error=%d elapsed_ms=%d",
        uid,
        weread_book_id,
        payload["summary"]["total"],
        payload["summary"]["ok"],
        payload["summary"]["no_match"],
        payload["summary"]["ambiguous"],
        payload["summary"]["error"],
        elapsed,
    )
    return payload


async def commit_session(db, uid: int, preview_id: str, session: Dict[str, Any]) -> Dict[str, Any]:
    computed = _compute_preview_stats(session)
    importable = []
    for anchor in session.get("anchors") or []:
        result = computed["results_by_id"].get(anchor["id"]) or {}
        if result.get("status") == "ok" and result.get("cfi"):
            importable.append(anchor)
    if not importable:
        delete_session(preview_id)
        raise WereadError("weread.nothing_to_import", "没有可导入的批注，请重新预览或调整歧义选项")
    try:
        pushed_result = await sync_import_service.commit(
            uid,
            session["book_hash"],
            session["anchors"],
            session["cfi_results"],
        )
    except Exception as err:
        logging.warning("[weread.import] commit failed uid=%s preview=%s: %s", uid, preview_id, err)
        raise WereadError("sync.failed", "保存批注失败，请稍后重试") from err
    pushed = len(pushed_result.get("notes") or []) if isinstance(pushed_result, dict) else 0
    try:
        binding = get_binding(db, uid, session["weread_book_id"])
        if binding is None:
            _upsert_binding(
                db,
                uid,
                session["weread_book_id"],
                session["book_id"],
                "saved",
                "",
            )
            db.commit()
    except Exception:
        db.rollback()
        logging.warning("[weread.import] save binding failed uid=%s weread=%s", uid, session["weread_book_id"])
    delete_session(preview_id)
    summary = computed["summary"]
    logging.info(
        "[weread.import] commit done uid=%s weread=%s book=%s imported=%d pushed=%d",
        uid,
        session["weread_book_id"],
        session["book_id"],
        summary["ok"],
        pushed,
    )
    return {
        "err": "ok",
        "preview_id": preview_id,
        "book_id": session["book_id"],
        "book_hash": session["book_hash"],
        "imported": summary["ok"],
        "reused": summary["reused"],
        "skipped": {
            "no_match": summary["no_match"],
            "ambiguous": summary["ambiguous"],
            "error": summary["error"],
            "skipped_empty": summary["skipped_empty"],
        },
        "pushed": pushed,
    }


async def clear_imported(db, uid: int, book_hash: str) -> Dict[str, Any]:
    logging.info("[weread.import] clear start uid=%s book_hash=%s", uid, book_hash)
    pushed = await sync_import_service.clear(uid, book_hash)
    cleared = len(pushed.get("notes") or []) if isinstance(pushed, dict) else 0
    logging.info("[weread.import] clear done uid=%s book_hash=%s cleared=%d", uid, book_hash, cleared)
    return {"err": "ok", "book_hash": book_hash, "cleared": cleared}


def resolve_preview_book_id(db, uid: int, weread_book_id: str, book_id: Any) -> Optional[int]:
    if book_id is not None:
        if not isinstance(book_id, int) or book_id <= 0:
            raise WereadError("params.invalid", "非法的 book_id 参数")
        return book_id
    return _binding_book_id(db, uid, weread_book_id)
