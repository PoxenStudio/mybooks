#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import logging
import os
import re

import tornado.escape

from webserver.handlers.base import BaseHandler, auth, js, throttle
from webserver.i18n import _
from webserver.services import sync_import_service
from webserver.services.sync_service import MyReaderSyncService
from webserver.services.weread import import_service, matcher
from webserver.services.weread.gateway import WereadError

_WEREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PREVIEW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BOOK_HASH_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def _weread_error(err: WereadError):
    return {"err": err.code, "msg": err.message}


class WereadBaseHandler(BaseHandler):
    def _enabled(self) -> bool:
        return bool(import_service.feature_enabled() and MyReaderSyncService.is_enabled())

    def _gate(self):
        if not import_service.feature_enabled():
            return {"err": "weread.disabled", "msg": _("微信读书导入功能未启用")}
        if not MyReaderSyncService.is_enabled():
            return {"err": "sync.disabled", "msg": _("请先开启数据同步功能")}
        return None

    def _status_extras(self):
        return {
            "enabled": self._enabled(),
            "sync_enabled": MyReaderSyncService.is_enabled(),
            "weread_enabled": import_service.feature_enabled(),
        }

    def _json_body(self):
        try:
            payload = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return None, {"err": "params.invalid", "msg": _("请求体不是合法的 JSON")}
        if not isinstance(payload, dict):
            return None, {"err": "params.invalid", "msg": _("请求体格式错误")}
        return payload, None

    async def _library_index(self):
        version = self.library_version()
        index = matcher.get_cached_index(version)
        if index is not None:
            return index
        all_ids = await self.run_calibre_read_async(self.calibre_db_cache.all_book_ids)
        if not all_ids:
            records = []
        else:
            records = await self.run_calibre_read_async(self.calibre_db.get_data_as_dict, ids=list(all_ids))
        index = matcher.cache_index(version, records)
        logging.debug("[weread] library index rebuilt version=%s books=%d", version, len(records))
        return index

    async def _resolve_epub_book(self, book_id):
        if not isinstance(book_id, int) or book_id <= 0:
            return None, None, {"err": "params.invalid", "msg": _("非法的 book_id 参数")}
        book = await self.get_book_async(book_id, fully=False, raise_exception=False, check_visibility=True)
        if not book:
            return None, None, {"err": "params.book.invalid", "msg": _("书籍不存在或当前用户不可见")}
        if book_id in self._invisible_private_book_ids():
            return None, None, {"err": "params.book.invalid", "msg": _("书籍不存在或当前用户不可见")}
        formats_raw = await self.run_calibre_read_async(self.calibre_db.formats, book_id, index_is_id=True)
        formats = [item.strip().upper() for item in (formats_raw or "").split(",") if item.strip()]
        if "EPUB" not in formats:
            return None, None, {"err": "book.no_epub", "msg": _("该书没有 EPUB 格式，无法导入批注")}
        epub_path = await self.run_calibre_read_async(self.calibre_db.format_abspath, book_id, "EPUB", index_is_id=True)
        if not epub_path or not os.path.exists(epub_path):
            logging.error("[weread] epub listed but missing book=%s path=%s", book_id, epub_path)
            return None, None, {"err": "book.no_epub", "msg": _("找不到该书籍的 EPUB 文件")}
        return book, epub_path, None

    def _busy_response(self):
        return {"err": "weread.busy", "msg": _("当前有导入任务正在进行，请稍后重试")}


class WereadStatusHandler(WereadBaseHandler):
    @js
    @auth
    def get(self):
        payload = import_service.get_status(self.sqlite_session, self.current_user.id)
        return {"err": "ok", **self._status_extras(), **payload}


class WereadConnectHandler(WereadBaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @auth
    async def post(self):
        gate = self._gate()
        if gate:
            return gate
        payload, err = self._json_body()
        if err:
            return err
        try:
            status = await import_service.connect_api_key(
                self.sqlite_session,
                self.current_user.id,
                payload.get("api_key"),
            )
        except WereadError as exc:
            logging.warning("[weread] connect failed uid=%s code=%s", self.current_user.id, exc.code)
            return _weread_error(exc)
        return {"err": "ok", **self._status_extras(), **status}


class WereadDisconnectHandler(WereadBaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @auth
    async def post(self):
        gate = self._gate()
        if gate:
            return gate
        uid = self.current_user.id
        lock = import_service.get_user_lock(uid)
        if lock.locked():
            return self._busy_response()
        async with lock:
            import_service.disconnect(self.sqlite_session, uid)
            status = import_service.get_status(self.sqlite_session, uid)
        return {"err": "ok", **self._status_extras(), **status}


class WereadNotebooksHandler(WereadBaseHandler):
    @js
    @auth
    @throttle(per_user=True)
    async def get(self):
        gate = self._gate()
        if gate:
            return gate
        count_arg = self.get_argument("count", "20")
        try:
            count = int(count_arg)
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("非法的 count 参数")}
        last_sort = None
        last_sort_arg = self.get_argument("last_sort", None)
        if last_sort_arg not in (None, ""):
            try:
                last_sort = int(last_sort_arg)
            except (TypeError, ValueError):
                return {"err": "params.invalid", "msg": _("非法的 last_sort 参数")}
            if last_sort < 0:
                return {"err": "params.invalid", "msg": _("非法的 last_sort 参数")}
        uid = self.current_user.id
        try:
            index = await self._library_index()
            hidden = self._invisible_private_book_ids()
            data = await import_service.list_notebooks(
                self.sqlite_session,
                uid,
                count,
                last_sort,
                index,
                hidden,
            )
        except WereadError as exc:
            return _weread_error(exc)
        return {"err": "ok", **data}


class WereadLibraryBooksHandler(WereadBaseHandler):
    @js
    @auth
    @throttle(per_user=True)
    async def get(self):
        gate = self._gate()
        if gate:
            return gate
        query = (self.get_argument("query", "") or "").strip()
        try:
            limit = int(self.get_argument("limit", "20"))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("非法的 limit 参数")}
        try:
            index = await self._library_index()
            books = import_service.list_library_books(
                query,
                limit,
                index,
                self._invisible_private_book_ids(),
            )
        except WereadError as exc:
            return _weread_error(exc)
        return {"err": "ok", "books": books}


class WereadMatchHandler(WereadBaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @auth
    async def post(self):
        gate = self._gate()
        if gate:
            return gate
        payload, err = self._json_body()
        if err:
            return err
        weread_book_id = payload.get("weread_book_id")
        if not isinstance(weread_book_id, str) or not _WEREAD_ID_RE.match(weread_book_id):
            return {"err": "params.invalid", "msg": _("缺少或非法的 weread_book_id 参数")}
        book_id = payload.get("book_id")
        book, _, error = await self._resolve_epub_book(book_id)
        if error:
            return error
        weread_title = payload.get("weread_title") or ""
        if not isinstance(weread_title, str):
            weread_title = ""
        index = await self._library_index()
        entry = (index.get("by_id") or {}).get(int(book_id)) or {}
        local_book = {
            "book_id": int(book_id),
            "title": entry.get("title") or book.get("title") or "",
            "author": entry.get("author") or "",
            "formats": entry.get("formats") or ["EPUB"],
            "has_epub": True,
        }
        try:
            match = import_service.save_manual_match(
                self.sqlite_session,
                self.current_user.id,
                weread_book_id,
                book_id,
                weread_title[:256],
                local_book=local_book,
            )
        except WereadError as exc:
            return _weread_error(exc)
        return {"err": "ok", "weread_book_id": weread_book_id, "match": match}


class WereadPreviewHandler(WereadBaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @auth
    async def post(self):
        gate = self._gate()
        if gate:
            return gate
        payload, err = self._json_body()
        if err:
            return err
        weread_book_id = payload.get("weread_book_id")
        if not isinstance(weread_book_id, str) or not _WEREAD_ID_RE.match(weread_book_id):
            return {"err": "params.invalid", "msg": _("缺少或非法的 weread_book_id 参数")}
        on_ambiguous = payload.get("on_ambiguous") or "error"
        if on_ambiguous not in ("error", "first_match"):
            return {"err": "params.invalid", "msg": _("非法的 on_ambiguous 参数")}
        uid = self.current_user.id
        lock = import_service.get_user_lock(uid)
        if lock.locked():
            return self._busy_response()
        async with lock:
            try:
                book_id = import_service.resolve_preview_book_id(
                    self.sqlite_session,
                    uid,
                    weread_book_id,
                    payload.get("book_id"),
                )
            except WereadError as exc:
                return _weread_error(exc)
            if not book_id:
                return {"err": "weread.match_required", "msg": _("请先为这本书选择书库中的匹配书籍")}
            book, epub_path, error = await self._resolve_epub_book(book_id)
            if error:
                return error
            try:
                return await import_service.create_preview(
                    self.sqlite_session,
                    uid,
                    weread_book_id,
                    book_id,
                    sync_import_service.book_hash_for(book_id),
                    epub_path,
                    on_ambiguous,
                )
            except WereadError as exc:
                return _weread_error(exc)
            except Exception:
                logging.exception("[weread] preview unexpected failure uid=%s weread=%s", uid, weread_book_id)
                return {"err": "exception", "msg": _("预览失败，请稍后重试")}


class WereadImportHandler(WereadBaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @auth
    async def post(self):
        gate = self._gate()
        if gate:
            return gate
        payload, err = self._json_body()
        if err:
            return err
        preview_id = payload.get("preview_id")
        if not isinstance(preview_id, str) or not _PREVIEW_ID_RE.match(preview_id):
            return {"err": "params.invalid", "msg": _("缺少或非法的 preview_id 参数")}
        uid = self.current_user.id
        lock = import_service.get_user_lock(uid)
        if lock.locked():
            return self._busy_response()
        async with lock:
            try:
                session = import_service.get_session(uid, preview_id)
            except WereadError as exc:
                return _weread_error(exc)
            _book, epub_path, error = await self._resolve_epub_book(session["book_id"])
            if error:
                import_service.delete_session(preview_id)
                return error
            try:
                return await import_service.commit_session(self.sqlite_session, uid, preview_id, session)
            except WereadError as exc:
                return _weread_error(exc)
            except Exception:
                logging.exception("[weread] import unexpected failure uid=%s preview=%s", uid, preview_id)
                return {"err": "exception", "msg": _("导入失败，请稍后重试")}


class WereadClearHandler(WereadBaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @auth
    async def post(self):
        gate = self._gate()
        if gate:
            return gate
        payload, err = self._json_body()
        if err:
            return err
        book_hash = payload.get("book_hash")
        if not isinstance(book_hash, str) or not _BOOK_HASH_RE.match(book_hash):
            return {"err": "params.invalid", "msg": _("缺少或非法的 book_hash 参数")}
        uid = self.current_user.id
        lock = import_service.get_user_lock(uid)
        if lock.locked():
            return self._busy_response()
        async with lock:
            try:
                return await import_service.clear_imported(self.sqlite_session, uid, book_hash)
            except Exception:
                logging.exception("[weread] clear unexpected failure uid=%s book_hash=%s", uid, book_hash)
                return {"err": "exception", "msg": _("清除失败，请稍后重试")}


def routes():
    return [
        (r"/api/user/weread/status", WereadStatusHandler),
        (r"/api/user/weread/connect", WereadConnectHandler),
        (r"/api/user/weread/disconnect", WereadDisconnectHandler),
        (r"/api/user/weread/notebooks", WereadNotebooksHandler),
        (r"/api/user/weread/library-books", WereadLibraryBooksHandler),
        (r"/api/user/weread/match", WereadMatchHandler),
        (r"/api/user/weread/preview", WereadPreviewHandler),
        (r"/api/user/weread/import", WereadImportHandler),
        (r"/api/user/weread/clear", WereadClearHandler),
    ]
