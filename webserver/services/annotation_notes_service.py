#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from webserver.services.sync_import_service import ID_PREFIX
from webserver.services.sync_service import MyReaderSyncService

BOOK_PAGE_DEFAULT = 100
BOOK_PAGE_MAX = 200
NOTE_PAGE_DEFAULT = 200
NOTE_PAGE_MAX = 500
EXPORT_MAX = 10000

NOTE_TYPES = ("annotation", "excerpt", "bookmark")
_CLOUD_HASH_RE = re.compile(r"^cloud-(\d+)-([A-Za-z0-9_.-]+)$")


def parse_ms(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
        if number <= 0:
            return 0
        return int(number * 1000) if number < 1_000_000_000_000 else int(number)
    text = str(value).strip()
    if not text:
        return 0
    try:
        number = float(text)
        if number <= 0:
            return 0
        return int(number * 1000) if number < 1_000_000_000_000 else int(number)
    except ValueError:
        pass
    normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        parsed = datetime.datetime.fromisoformat(normalized)
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.timestamp() * 1000)


def _quote_text(payload: Dict[str, Any]) -> str:
    ranges = payload.get("ranges")
    if isinstance(ranges, list):
        parts = [str(item.get("text")) for item in ranges if isinstance(item, dict) and item.get("text")]
        if parts:
            return "\n".join(parts)
    quote = payload.get("quote")
    if isinstance(quote, dict) and quote.get("text"):
        return str(quote.get("text"))
    for key in ("quoteText", "text"):
        if payload.get(key):
            return str(payload.get(key))
    return ""


def _note_text(payload: Dict[str, Any]) -> str:
    note = payload.get("note")
    if isinstance(note, str) and note:
        return note
    if note not in (None, "") and not isinstance(note, (dict, list)):
        return str(note)
    content = payload.get("content")
    if isinstance(content, str) and content:
        return content
    if content not in (None, "") and not isinstance(content, (dict, list)):
        return str(content)
    return ""


def _chapter_hint(payload: Dict[str, Any]) -> str:
    for key in ("chapterHint", "chapter", "chapterName"):
        value = payload.get(key)
        if value:
            return str(value)
    return ""


def _is_deleted_payload(payload: Dict[str, Any]) -> bool:
    return bool(payload.get("deleted_at") or payload.get("deletedAt") or payload.get("deleted"))


def normalize_note(row: Tuple[str, str, dict, int, Optional[int]]) -> Optional[Dict[str, Any]]:
    book_hash, record_id, payload, row_updated_at, row_deleted_at = row
    if row_deleted_at is not None or _is_deleted_payload(payload):
        return None
    note_id = str(payload.get("id") or record_id or "")
    note_type = str(payload.get("type") or "annotation").lower()
    if note_type not in NOTE_TYPES:
        note_type = "annotation"
    quote = _quote_text(payload)
    note = _note_text(payload)
    cfi = str(payload.get("cfi") or "") if isinstance(payload.get("cfi"), str) else ""
    if not quote and not note and not cfi and note_type != "bookmark":
        return None
    created_raw = payload.get("createdAt")
    if created_raw in (None, ""):
        created_raw = payload.get("created_at")
    created_at = parse_ms(created_raw)
    if not created_at:
        updated_raw = payload.get("updatedAt")
        if updated_raw in (None, ""):
            updated_raw = payload.get("updated_at")
        created_at = parse_ms(updated_raw) or int(row_updated_at or 0)
    updated_raw = payload.get("updated_at")
    if updated_raw in (None, ""):
        updated_raw = payload.get("updatedAt")
    updated_at = parse_ms(updated_raw) or created_at or int(row_updated_at or 0)
    return {
        "id": note_id,
        "type": note_type,
        "quote": quote,
        "note": note,
        "chapter_hint": _chapter_hint(payload),
        "color": str(payload.get("color") or ""),
        "style": str(payload.get("style") or ""),
        "source": str(payload.get("source") or ""),
        "from_weread": note_id.startswith(ID_PREFIX),
        "cfi": cfi,
        "has_cfi": bool(cfi),
        "created_at": created_at,
        "updated_at": updated_at,
        "_book_hash": book_hash,
        "_record_id": record_id,
    }


def collect_notes(db, uid: int, book_hash: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    rows = MyReaderSyncService.effective_note_rows(db, uid, book_hash)
    for row in rows:
        note = normalize_note(row)
        if note is None:
            continue
        grouped.setdefault(note["_book_hash"], []).append(note)
    return grouped


def _empty_counts() -> Dict[str, int]:
    return {key: 0 for key in NOTE_TYPES}


def _count_notes(notes: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = _empty_counts()
    for note in notes:
        counts[note["type"]] = counts.get(note["type"], 0) + 1
    return counts


def build_book_summaries(grouped: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    summaries = []
    for book_hash, notes in grouped.items():
        if not notes:
            continue
        latest_at = max(int(note["updated_at"] or 0) for note in notes)
        summaries.append(
            {
                "book_hash": book_hash,
                "total": len(notes),
                "counts": _count_notes(notes),
                "latest_at": latest_at,
            }
        )
    summaries.sort(key=lambda item: (-int(item["latest_at"] or 0), item["book_hash"]))
    return summaries


def parse_cloud_book_hash(book_hash: str) -> Tuple[Optional[int], str]:
    match = _CLOUD_HASH_RE.match(str(book_hash or ""))
    if not match:
        return None, ""
    return int(match.group(1)), match.group(2).upper()


def sync_books_map(db, uid: int) -> Dict[str, Dict[str, Any]]:
    pulled = MyReaderSyncService.pull(uid, 0, "books", own=1)
    result = {}
    for record in pulled.get("books") or []:
        if not isinstance(record, dict):
            continue
        if record.get("deleted_at") or record.get("deletedAt") or record.get("deleted"):
            continue
        key = str(record.get("book_hash") or record.get("bookHash") or "")
        if key:
            result[key] = record
    return result


def _book_author(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value if item)
    return str(value or "")


def enrich_book_summary(
    summary: Dict[str, Any],
    library_book: Optional[Dict[str, Any]],
    sync_book: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    book_hash = summary["book_hash"]
    parsed_book_id, parsed_format = parse_cloud_book_hash(book_hash)
    result = dict(summary)
    if library_book is not None:
        result.update(
            {
                "book_id": int(library_book.get("id") or parsed_book_id),
                "has_library_book": True,
                "title": str(library_book.get("title") or ""),
                "author": _book_author(library_book.get("authors")),
                "cover": str(library_book.get("cover") or ""),
                "thumb": str(library_book.get("thumb") or ""),
                "format": str(library_book.get("format") or parsed_format or ""),
            }
        )
        return result
    fallback = sync_book or {}
    result.update(
        {
            "book_id": None,
            "has_library_book": False,
            "title": str(fallback.get("title") or ""),
            "author": _book_author(fallback.get("author") or fallback.get("authors")),
            "cover": str(fallback.get("coverImageUrl") or fallback.get("cover") or ""),
            "thumb": "",
            "format": str(fallback.get("format") or parsed_format or ""),
        }
    )
    return result


def public_note(note: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": note["id"],
        "type": note["type"],
        "quote": note["quote"],
        "note": note["note"],
        "chapter_hint": note["chapter_hint"],
        "color": note["color"],
        "style": note["style"],
        "source": note["source"],
        "from_weread": note["from_weread"],
        "created_at": note["created_at"],
        "updated_at": note["updated_at"],
        "has_cfi": note["has_cfi"],
    }


def note_export_dict(note: Dict[str, Any]) -> Dict[str, Any]:
    item = public_note(note)
    item.pop("has_cfi", None)
    item["cfi"] = note["cfi"]
    return item


def list_notes(
    db,
    uid: int,
    book_hash: str,
    type_: str = "",
    limit: int = NOTE_PAGE_DEFAULT,
    offset: int = 0,
) -> Dict[str, Any]:
    grouped = collect_notes(db, uid, book_hash)
    notes = grouped.get(book_hash, [])
    counts = _count_notes(notes)
    imported_count = sum(1 for note in notes if note["from_weread"])
    filtered = [note for note in notes if not type_ or note["type"] == type_]
    filtered.sort(key=lambda item: (-int(item["created_at"] or 0), item["id"]))
    total = len(filtered)
    page = filtered[offset:offset + limit]
    return {
        "notes": [public_note(note) for note in page],
        "total": total,
        "has_more": offset + limit < total,
        "counts": counts,
        "imported_count": imported_count,
        "all_notes": notes,
    }


def _safe_title(title: str, book_hash: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f/\\\"'`<>|:*?]+", " ", str(title or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned[:80].strip(" .")
    return cleaned or book_hash


def export_filename(book: Dict[str, Any]) -> str:
    stem = _safe_title(book.get("title") or "", book.get("book_hash") or "annotations")
    return f"{stem}-批注笔记.json"


def ascii_export_filename(book_hash: str) -> str:
    return f"annotations-{book_hash}.json"


def build_json(book: Dict[str, Any], notes: List[Dict[str, Any]], exported_at: int) -> Dict[str, Any]:
    return {
        "schema_version": 1,
        "export_type": "mybooks.annotations",
        "book": {
            "book_hash": book.get("book_hash") or "",
            "book_id": book.get("book_id"),
            "title": book.get("title") or "",
            "author": book.get("author") or "",
            "format": book.get("format") or "",
        },
        "exported_at": exported_at,
        "counts": _count_notes(notes),
        "notes": [note_export_dict(note) for note in notes],
    }


def export_notes(
    db,
    uid: int,
    book_hash: str,
    fmt: str = "md",
    type_: str = "",
) -> Dict[str, Any]:
    grouped = collect_notes(db, uid, book_hash)
    notes = grouped.get(book_hash, [])
    if type_:
        notes = [note for note in notes if note["type"] == type_]
    if not notes:
        raise LookupError("annotations.no_notes")
    if len(notes) > EXPORT_MAX:
        raise OverflowError("annotations.too_many")
    notes = sorted(notes, key=lambda item: (int(item["created_at"] or 0), item["id"]))
    exported_at = int(datetime.datetime.now().timestamp() * 1000)
    return {"notes": notes, "exported_at": exported_at}
