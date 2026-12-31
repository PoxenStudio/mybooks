#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import json
import logging
import re
import time
import urllib.parse

import tornado.escape

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.services import annotation_notes_service as notes_service

_BOOK_HASH_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_QUERY_MAX_LENGTH = 100


def _parse_int(value, default, minimum, maximum):
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < minimum or number > maximum:
        return None
    return number


def _book_formats(book):
    formats = book.get("available_formats")
    if isinstance(formats, (list, tuple)):
        return sorted({str(item).strip().upper() for item in formats if str(item).strip()})
    result = set()
    for item in book.get("formats") or []:
        suffix = str(item or "").rsplit(".", 1)[-1].strip().upper()
        if suffix:
            result.add(suffix)
    return sorted(result)


async def load_visible_library_books(handler, ids):
    if not ids:
        return {}
    hidden = handler._invisible_private_book_ids()
    relevant = sorted({int(book_id) for book_id in ids if book_id not in hidden})
    if not relevant:
        return {}
    raw_books = await handler.run_calibre_read_async(handler.calibre_db.get_data_as_dict, ids=relevant)
    result = {}
    for book in raw_books or []:
        try:
            book_id = int(book.get("id"))
        except (TypeError, ValueError):
            continue
        if book_id in hidden:
            continue
        formats = _book_formats(book)
        result[book_id] = {
            "id": book_id,
            "title": str(book.get("title") or ""),
            "authors": book.get("authors") or [],
            "formats": formats,
            "format": ",".join(formats),
        }
    return result


def _apply_cover_urls(handler, library_books):
    timestamp = int(time.time())
    for book in library_books.values():
        book_id = book["id"]
        book["cover"] = f"{handler.cdn_url}/get/cover/{book_id}.jpg?t={timestamp}"
        book["thumb"] = f"{handler.cdn_url}/get/thumb_240_320/{book_id}.jpg?size=240x320"
    return library_books


async def build_annotation_book(handler, uid, book_hash, summary=None):
    summary = summary or {"book_hash": book_hash, "total": 0, "counts": {}, "latest_at": 0}
    parsed_id, _ = notes_service.parse_cloud_book_hash(book_hash)
    library_books = await load_visible_library_books(handler, [parsed_id] if parsed_id else [])
    _apply_cover_urls(handler, library_books)
    sync_book = notes_service.sync_books_map(handler.sqlite_session, uid).get(book_hash)
    return notes_service.enrich_book_summary(
        summary,
        library_books.get(parsed_id) if parsed_id else None,
        sync_book,
    )


class AnnotationsBooksHandler(BaseHandler):
    @js
    @auth
    async def get(self):
        limit = _parse_int(self.get_argument("limit", None), notes_service.BOOK_PAGE_DEFAULT, 1, notes_service.BOOK_PAGE_MAX)
        offset = _parse_int(self.get_argument("offset", None), 0, 0, 10_000_000)
        query = (self.get_argument("query", "") or "").strip()
        if limit is None:
            return {"err": "params.invalid", "msg": _("非法的 limit 参数")}
        if offset is None:
            return {"err": "params.invalid", "msg": _("非法的 offset 参数")}
        if len(query) > _QUERY_MAX_LENGTH:
            return {"err": "params.invalid", "msg": _("非法的 query 参数")}
        uid = self.current_user.id
        try:
            grouped = notes_service.collect_notes(self.sqlite_session, uid)
            summaries = notes_service.build_book_summaries(grouped)
            sync_books = notes_service.sync_books_map(self.sqlite_session, uid)
            library_ids = []
            for summary in summaries:
                book_id = notes_service.parse_cloud_book_hash(summary["book_hash"])[0]
                if book_id:
                    library_ids.append(book_id)
            library_books = await load_visible_library_books(self, library_ids)
            _apply_cover_urls(self, library_books)
            books = []
            for summary in summaries:
                parsed_id = notes_service.parse_cloud_book_hash(summary["book_hash"])[0]
                book = notes_service.enrich_book_summary(
                    summary,
                    library_books.get(parsed_id) if parsed_id else None,
                    sync_books.get(summary["book_hash"]),
                )
                if not str(book.get("title") or "").strip():
                    continue
                books.append(book)
            if query:
                needle = query.casefold()
                books = [book for book in books if needle in str(book.get("title") or "").casefold()]
            total = len(books)
            page = books[offset:offset + limit]
            logging.debug("[annotations] books uid=%s query=%r total=%d returned=%d", uid, query, total, len(page))
            return {
                "err": "ok",
                "total": total,
                "limit": limit,
                "offset": offset,
                "query": query,
                "has_more": offset + limit < total,
                "books": page,
            }
        except Exception:
            logging.exception("[annotations] load books failed uid=%s", uid)
            return {"err": "failed", "msg": _("加载批注笔记失败")}


class AnnotationsNotesHandler(BaseHandler):
    @js
    @auth
    async def get(self):
        book_hash = (self.get_argument("book_hash", None) or self.get_argument("book", None) or "").strip()
        if not _BOOK_HASH_RE.match(book_hash):
            return {"err": "params.invalid", "msg": _("缺少或非法的 book_hash 参数")}
        type_ = (self.get_argument("type", "") or "").strip()
        if type_ and type_ not in notes_service.NOTE_TYPES:
            return {"err": "params.invalid", "msg": _("非法的 type 参数")}
        limit = _parse_int(self.get_argument("limit", None), notes_service.NOTE_PAGE_DEFAULT, 1, notes_service.NOTE_PAGE_MAX)
        offset = _parse_int(self.get_argument("offset", None), 0, 0, 10_000_000)
        if limit is None or offset is None:
            return {"err": "params.invalid", "msg": _("非法的分页参数")}
        uid = self.current_user.id
        try:
            result = notes_service.list_notes(self.sqlite_session, uid, book_hash, type_, limit, offset)
            summary = {
                "book_hash": book_hash,
                "total": len(result["all_notes"]),
                "counts": result["counts"],
                "latest_at": max((int(item["updated_at"] or 0) for item in result["all_notes"]), default=0),
            }
            enriched = await build_annotation_book(self, uid, book_hash, summary)
            book = {
                key: enriched.get(key)
                for key in ("book_hash", "book_id", "has_library_book", "title", "author", "cover", "thumb", "format")
            }
            book["book_hash"] = book_hash
            logging.debug(
                "[annotations] notes uid=%s book_hash=%s total=%d returned=%d",
                uid,
                book_hash,
                result["total"],
                len(result["notes"]),
            )
            return {
                "err": "ok",
                "book": book,
                "total": result["total"],
                "limit": limit,
                "offset": offset,
                "has_more": result["has_more"],
                "counts": result["counts"],
                "imported_count": result["imported_count"],
                "notes": result["notes"],
            }
        except Exception:
            logging.exception("[annotations] load notes failed uid=%s book_hash=%s", uid, book_hash)
            return {"err": "failed", "msg": _("加载批注明细失败")}


class AnnotationsExportHandler(BaseHandler):
    def _write_json(self, payload):
        self.set_status(200)
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.set_header("Cache-Control", "no-store")
        self.write(tornado.escape.json_encode(payload))
        self.finish()

    async def get(self):
        try:
            user = self.current_user
            if not user:
                self._write_json({"err": "user.need_login", "msg": _("请先登录")})
                return
            book_hash = (self.get_argument("book_hash", None) or self.get_argument("book", None) or "").strip()
            if not _BOOK_HASH_RE.match(book_hash):
                self._write_json({"err": "params.invalid", "msg": _("缺少或非法的 book_hash 参数")})
                return
            fmt = (self.get_argument("format", "json") or "json").strip().lower()
            if fmt != "json":
                self._write_json({"err": "params.invalid", "msg": _("只支持 json 导出")})
                return
            type_ = (self.get_argument("type", "") or "").strip()
            if type_ and type_ not in notes_service.NOTE_TYPES:
                self._write_json({"err": "params.invalid", "msg": _("非法的 type 参数")})
                return
            uid = user.id
            grouped = notes_service.collect_notes(self.sqlite_session, uid, book_hash)
            all_notes = grouped.get(book_hash, [])
            if type_:
                all_notes = [note for note in all_notes if note["type"] == type_]
            if not all_notes:
                self._write_json({"err": "annotations.no_notes", "msg": _("没有可导出的批注")})
                return
            if len(all_notes) > notes_service.EXPORT_MAX:
                self._write_json({"err": "annotations.too_many", "msg": _("批注数量过多，请先按类型筛选后再导出")})
                return
            summary = {
                "book_hash": book_hash,
                "total": len(all_notes),
                "counts": {},
                "latest_at": 0,
            }
            book = await build_annotation_book(self, uid, book_hash, summary)
            exported_at = int(time.time() * 1000)
            notes_sorted = sorted(all_notes, key=lambda item: (int(item["created_at"] or 0), item["id"]))
            payload = notes_service.build_json(book, notes_sorted, exported_at)
            content = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            ascii_name = notes_service.ascii_export_filename(book_hash)
            utf8_name = notes_service.export_filename(book)
            encoded_name = urllib.parse.quote(utf8_name, safe="")
            self.set_header("Content-Type", "application/json; charset=utf-8")
            self.set_header("Content-Length", str(len(content)))
            self.set_header(
                "Content-Disposition",
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded_name}",
            )
            self.set_header("Cache-Control", "no-store")
            self.write(content)
            self.finish()
            logging.info("[annotations] export ok uid=%s book_hash=%s format=json count=%d", uid, book_hash, len(notes_sorted))
        except Exception:
            logging.exception("[annotations] export failed")
            if not self._finished:
                self._write_json({"err": "exception", "msg": _("导出批注失败")})


def routes():
    return [
        (r"/api/user/annotations/books", AnnotationsBooksHandler),
        (r"/api/user/annotations/notes", AnnotationsNotesHandler),
        (r"/api/user/annotations/export", AnnotationsExportHandler),
    ]
