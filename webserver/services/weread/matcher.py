#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import difflib
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from webserver.base.query_cache import VersionedCache

MAX_CANDIDATES = 5
_INDEX_CACHE = VersionedCache(ttl=300, max_items=2)
_CACHE_KEY = "library"

_RULE_RANK = {"identifier": 0, "isbn": 1, "title_author": 2, "title": 3, "title_similar": 4}
_RULE_CONFIDENCE = {"binding": 1.0, "identifier": 1.0, "isbn": 0.95, "title_author": 0.9, "title": 0.6}
_PUNCT_RE = re.compile(r"[\s\-_~!@#$%^&*()+=\[\]{}\\|;:'\",.<>/?，。！？、；：（）【】《》「」『』·—…]+")
_AUTHOR_SPLIT_RE = re.compile(r"[,，;；、/&]+")
_AUTHOR_BRACKET_RE = re.compile(r"^\s*[\[\(（【]\s*[^\]\)）】]{1,16}\s*[\]\)）】]\s*")


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower().strip()
    return _PUNCT_RE.sub("", text)


def title_keys(value: Any) -> Tuple[str, str]:
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    main = re.split(r"[:：]", text, maxsplit=1)[0]
    return normalize_text(text), normalize_text(main)


def normalize_authors(value: Any) -> Set[str]:
    raw_items = value if isinstance(value, (list, tuple)) else [value]
    result: Set[str] = set()
    for raw in raw_items:
        text = unicodedata.normalize("NFKC", str(raw or ""))
        for part in _AUTHOR_SPLIT_RE.split(text):
            cleaned = _AUTHOR_BRACKET_RE.sub("", part)
            norm = normalize_text(cleaned)
            if norm:
                result.add(norm)
    return result


def _record_updated_ms(record: Dict[str, Any]) -> int:
    for key in ("last_modified", "timestamp"):
        value = record.get(key)
        if isinstance(value, datetime.datetime):
            try:
                return int(value.timestamp() * 1000)
            except (OverflowError, OSError, ValueError):
                continue
        if isinstance(value, (int, float)):
            return int(value * 1000 if value < 1e12 else value)
        if isinstance(value, str) and value.strip():
            try:
                parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
                return int(parsed.timestamp() * 1000)
            except ValueError:
                continue
    return 0


def normalize_isbn(value: Any) -> str:
    raw = re.sub(r"[^0-9Xx]", "", str(value or "")).upper()
    if len(raw) == 10 and raw[:9].isdigit() and (raw[9].isdigit() or raw[9] == "X"):
        total10 = sum((10 - i) * (10 if ch == "X" else int(ch)) for i, ch in enumerate(raw))
        if total10 % 11 != 0:
            return ""
        body = "978" + raw[:9]
        total = sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(body))
        check = (10 - total % 10) % 10
        return body + str(check)
    if len(raw) == 13 and raw.isdigit():
        body = raw[:12]
        total = sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(body))
        check = (10 - total % 10) % 10
        if int(raw[12]) != check:
            return ""
        return raw
    return ""


def _parse_identifiers(raw: Any) -> Dict[str, str]:
    result: Dict[str, str] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            result[str(key).lower().strip()] = str(value or "").strip()
        return result
    for part in str(raw or "").split(","):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        result[key.strip().lower()] = value.strip()
    return result


def _record_formats(record: Dict[str, Any]) -> List[str]:
    formats = record.get("available_formats")
    if isinstance(formats, (list, tuple)):
        return sorted({str(item).strip().upper() for item in formats if str(item).strip()})
    raw_formats = record.get("formats")
    if isinstance(raw_formats, (list, tuple)):
        result = set()
        for item in raw_formats:
            suffix = str(item or "").rsplit(".", 1)[-1].strip().upper()
            if suffix:
                result.add(suffix)
        return sorted(result)
    text = str(raw_formats or "")
    return sorted({item.strip().upper() for item in text.split(",") if item.strip()})


def _build_entry(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        book_id = int(record.get("id"))
    except (TypeError, ValueError):
        return None
    identifiers = _parse_identifiers(record.get("identifiers"))
    isbns = set()
    for key in ("isbn", "isbn13"):
        normalized = normalize_isbn(identifiers.get(key))
        if normalized:
            isbns.add(normalized)
    normalized = normalize_isbn(record.get("isbn"))
    if normalized:
        isbns.add(normalized)
    formats = _record_formats(record)
    title_full, title_main = title_keys(record.get("title"))
    authors = record.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    title_raw = str(record.get("title") or "")
    author_raw = " / ".join(str(item) for item in authors if item)
    return {
        "book_id": book_id,
        "title": title_raw,
        "author": author_raw,
        "title_norm": title_full,
        "title_main_norm": title_main,
        "authors_norm": normalize_authors(authors),
        "isbns": isbns,
        "identifiers": identifiers,
        "formats": formats,
        "has_epub": "EPUB" in formats,
        "updated_ts": _record_updated_ms(record),
    }


def build_index(records: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    by_id: Dict[int, Dict[str, Any]] = {}
    by_weread: Dict[str, List[Dict[str, Any]]] = {}
    by_isbn: Dict[str, List[Dict[str, Any]]] = {}
    by_title: Dict[str, List[Dict[str, Any]]] = {}
    for record in records or []:
        entry = _build_entry(record)
        if not entry:
            continue
        entries.append(entry)
        by_id.setdefault(entry["book_id"], entry)
        for key in ("weread", "wechatreading"):
            value = str(entry["identifiers"].get(key) or "").strip()
            if value:
                by_weread.setdefault(value, []).append(entry)
        for isbn in entry["isbns"]:
            by_isbn.setdefault(isbn, []).append(entry)
        if entry["title_norm"]:
            by_title.setdefault(entry["title_norm"], []).append(entry)
    return {
        "entries": entries,
        "by_id": by_id,
        "by_weread": by_weread,
        "by_isbn": by_isbn,
        "by_title": by_title,
    }


def get_cached_index(version) -> Optional[Dict[str, Any]]:
    return _INDEX_CACHE.get(_CACHE_KEY, version)


def cache_index(version, records) -> Dict[str, Any]:
    index = build_index(records)
    _INDEX_CACHE.put(_CACHE_KEY, version, index)
    return index


def clear_cache():
    _INDEX_CACHE.clear()


def _candidate(entry: Dict[str, Any], reason: str, matched_wechat_isbn: str = "") -> Dict[str, Any]:
    return {
        "book_id": entry["book_id"],
        "title": entry["title"],
        "author": entry["author"],
        "formats": entry["formats"],
        "has_epub": entry["has_epub"],
        "match_reason": reason,
    }


def _visible(entries: Iterable[Dict[str, Any]], hidden_ids: Set[int]) -> List[Dict[str, Any]]:
    return [entry for entry in entries if entry["book_id"] not in hidden_ids]


def _book_summary(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "book_id": entry["book_id"],
        "title": entry["title"],
        "author": entry["author"],
        "formats": entry["formats"],
        "has_epub": entry["has_epub"],
    }


def _match_result(status: str, candidates: List[Dict[str, Any]], *, book_id=None, method="", confidence=0.0, reason="", book=None):
    return {
        "status": status,
        "book_id": book_id,
        "book": book or {},
        "method": method,
        "confidence": confidence,
        "reason": reason,
        "candidates": candidates[:MAX_CANDIDATES],
    }


def _rank_candidates(
    entries: Iterable[Dict[str, Any]],
    rule: str,
    wechat: Dict[str, Any],
    hidden_ids: Set[int],
) -> List[Dict[str, Any]]:
    wechat_title = title_keys(wechat.get("title"))[0]
    wechat_authors = normalize_authors([wechat.get("author") or ""])
    ranked = []
    for entry in entries:
        if entry["book_id"] in hidden_ids:
            continue
        similarity = difflib.SequenceMatcher(None, wechat_title, entry["title_norm"]).ratio() if wechat_title else 0.0
        overlap = len(wechat_authors & entry["authors_norm"])
        key = (_RULE_RANK.get(rule, 9), -similarity, -overlap, 0 if entry["has_epub"] else 1, entry["book_id"])
        ranked.append((key, entry))
    ranked.sort(key=lambda item: item[0])
    result = []
    for _, entry in ranked:
        result.append(_candidate(entry, rule))
    return result


def _decide_from_matches(
    matches: List[Dict[str, Any]],
    rule: str,
    wechat: Dict[str, Any],
    hidden_ids: Set[int],
    *,
    weak: bool = False,
) -> Optional[Dict[str, Any]]:
    visible = _visible(matches, hidden_ids)
    if not visible:
        return None
    unique_ids = {entry["book_id"] for entry in visible}
    if len(unique_ids) == 1:
        entry = visible[0]
        if not entry["has_epub"]:
            return _match_result(
                "unmatched",
                [_candidate(entry, rule)],
                reason="no_epub",
            )
        if weak:
            return _match_result(
                "ambiguous",
                [_candidate(entry, rule)],
                method=rule,
                reason="title_only",
            )
        return _match_result(
            "matched",
            [],
            book_id=entry["book_id"],
            book=_book_summary(entry),
            method=rule,
            confidence=_RULE_CONFIDENCE.get(rule, 0.5),
        )
    candidates = _rank_candidates(visible, rule, wechat, hidden_ids)
    if all(not item["has_epub"] for item in candidates):
        return _match_result("unmatched", candidates, method=rule, reason="no_epub")
    return _match_result("ambiguous", candidates, method=rule, reason="multiple")


def _similar_candidates(
    index: Dict[str, Any],
    wechat: Dict[str, Any],
    hidden_ids: Set[int],
) -> List[Dict[str, Any]]:
    target_full, target_main = title_keys(wechat.get("title"))
    wechat_authors = normalize_authors([wechat.get("author") or ""])
    if not target_full and not target_main:
        return []
    ranked = []
    for entry in index.get("entries") or []:
        if entry["book_id"] in hidden_ids:
            continue
        similarity = difflib.SequenceMatcher(None, target_full, entry["title_norm"]).ratio() if target_full else 0.0
        main_contains = bool(target_main and entry["title_main_norm"] and (target_main in entry["title_main_norm"] or entry["title_main_norm"] in target_main))
        if similarity < 0.45 and not main_contains and not (wechat_authors & entry["authors_norm"]):
            continue
        overlap = len(wechat_authors & entry["authors_norm"])
        ranked.append(((-similarity, -overlap, 0 if entry["has_epub"] else 1, entry["book_id"]), entry))
    ranked.sort(key=lambda item: item[0])
    return [_candidate(entry, "title_similar") for _, entry in ranked[:MAX_CANDIDATES]]


def match_book(
    wechat: Dict[str, Any],
    index: Dict[str, Any],
    hidden_ids: Optional[Set[int]] = None,
    binding_book_id: Optional[int] = None,
) -> Dict[str, Any]:
    hidden = hidden_ids if hidden_ids is not None else set()
    weread_id = str(wechat.get("weread_book_id") or wechat.get("bookId") or wechat.get("book_id") or "").strip()
    if binding_book_id:
        entry = (index.get("by_id") or {}).get(int(binding_book_id))
        if entry and entry["book_id"] not in hidden:
            if entry["has_epub"]:
                return _match_result(
                    "matched",
                    [],
                    book_id=entry["book_id"],
                    book=_book_summary(entry),
                    method="binding",
                    confidence=1.0,
                )
    if weread_id:
        result = _decide_from_matches(
            (index.get("by_weread") or {}).get(weread_id) or [],
            "identifier",
            wechat,
            hidden,
        )
        if result is not None:
            return result
    isbn = normalize_isbn(wechat.get("isbn"))
    if isbn:
        result = _decide_from_matches(
            (index.get("by_isbn") or {}).get(isbn) or [],
            "isbn",
            wechat,
            hidden,
        )
        if result is not None:
            return result
    title_full, title_main = title_keys(wechat.get("title"))
    title_matches = (index.get("by_title") or {}).get(title_full) or []
    if title_matches:
        wechat_authors = normalize_authors([wechat.get("author") or ""])
        strong = [entry for entry in title_matches if wechat_authors & entry["authors_norm"]]
        result = _decide_from_matches(strong, "title_author", wechat, hidden)
        if result is not None:
            return result
        weak = _decide_from_matches(title_matches, "title", wechat, hidden, weak=True)
        if weak is not None:
            return weak
    if title_main:
        main_matches = [
            entry for entry in (index.get("entries") or [])
            if entry["book_id"] not in hidden and entry["title_main_norm"] == title_main and entry["title_norm"] != title_full
        ]
        if main_matches:
            candidates = _rank_candidates(main_matches, "title", wechat, hidden)
            return _match_result("ambiguous", candidates, method="title", reason="subtitle")
    return _match_result("unmatched", _similar_candidates(index, wechat, hidden), reason="no_candidate")


def search_library(index: Dict[str, Any], hidden_ids: Set[int], query: str, limit: int = 20) -> List[Dict[str, Any]]:
    normalized_query = normalize_text(query)
    query_authors = normalize_authors([query]) if normalized_query else set()
    ranked = []
    for entry in index.get("entries") or []:
        if entry["book_id"] in hidden_ids or not entry["has_epub"]:
            continue
        if not normalized_query:
            key = (-entry.get("updated_ts", 0), -entry["book_id"])
        else:
            title_match = normalized_query in entry["title_norm"] or entry["title_norm"] in normalized_query
            author_match = bool(query_authors & entry["authors_norm"]) or any(a in entry["author"].lower() for a in query_authors)
            if not title_match and not author_match:
                continue
            similarity = difflib.SequenceMatcher(None, normalized_query, entry["title_norm"]).ratio()
            key = (0 if title_match else 1, -similarity, 0 if author_match else 1, -entry["book_id"])
        ranked.append((key, entry))
    ranked.sort(key=lambda item: item[0])
    return [
        {
            "book_id": entry["book_id"],
            "title": entry["title"],
            "author": entry["author"],
            "formats": entry["formats"],
            "has_epub": entry["has_epub"],
        }
        for _, entry in ranked[:limit]
    ]
