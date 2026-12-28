#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import logging

from webserver.handlers.base import BaseHandler, is_admin, js, throttle
from webserver.handlers.book import _can_access_book
from webserver.i18n import _
from webserver.services.book_explore_index_service import (
    BookExploreIndexService,
    IndexMaintenanceError,
)
from webserver.services.book_explore_service import (
    BookExploreService,
    ExploreKeywordUnavailable,
)


class _ExploreBookHandler(BaseHandler):
    async def _check_book(self, book_id):
        if not _can_access_book(self, book_id, "any"):
            logging.debug("[book_explore] access denied book_id=%s", book_id)
            return False
        cache = getattr(self, "calibre_db_cache", None)
        if cache is not None and hasattr(cache, "has_id"):
            try:
                runner = getattr(self, "run_calibre_read_async", None)
                if callable(runner):
                    exists = await runner(cache.has_id, book_id)
                else:
                    exists = cache.has_id(book_id)
                if not exists:
                    logging.debug("[book_explore] book not found book_id=%s", book_id)
                return bool(exists)
            except Exception:
                logging.exception("[book_explore] exists check failed book_id=%s", book_id)
                return False
        raw = await BookExploreService.load_raw_books(self, [book_id])
        return book_id in raw


class BookExploreDimensions(_ExploreBookHandler):
    @js
    @throttle(per_user=True)
    async def get(self, id):
        try:
            book_id = int(id)
        except (TypeError, ValueError):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not await self._check_book(book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        try:
            result = await BookExploreService.dimensions(self, book_id)
        except Exception:
            logging.exception("[book_explore] dimensions failed book_id=%s", book_id)
            return {"err": "internal", "msg": _("服务内部错误，请稍后重试")}
        if result is None:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        return {"err": "ok", **result}


class BookExploreBooks(_ExploreBookHandler):
    @js
    @throttle(per_user=True)
    async def get(self, id):
        try:
            book_id = int(id)
        except (TypeError, ValueError):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        dimension = self.get_argument("dimension", "")
        value = self.get_argument("value", "")
        start = self.get_argument("start", "0")
        size = self.get_argument("size", "")
        try:
            dimension, value, start, size = BookExploreService.parse_books_args(
                dimension, value, start, size
            )
        except ValueError:
            return {"err": "params.invalid", "msg": _("参数错误")}
        if not await self._check_book(book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        try:
            result = await BookExploreService.books(
                self, book_id, dimension, value, start, size
            )
        except ExploreKeywordUnavailable as err:
            logging.debug(
                "[book_explore] keyword unavailable book_id=%s state=%s",
                book_id, err.keyword_status.get("state"),
            )
            return {
                "err": "explore.keyword_unavailable",
                "msg": _("关键词分词索引未就绪"),
                "keyword_status": err.keyword_status,
            }
        except Exception:
            logging.exception(
                "[book_explore] books failed book_id=%s dimension=%s", book_id, dimension
            )
            return {"err": "internal", "msg": _("服务内部错误，请稍后重试")}
        return {"err": "ok", **result}


class BookExploreInfo(_ExploreBookHandler):
    @js
    @throttle(per_user=True)
    async def get(self, id):
        try:
            book_id = int(id)
        except (TypeError, ValueError):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not await self._check_book(book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        try:
            result = BookExploreService.info(self, book_id)
        except Exception:
            logging.exception("[book_explore] info failed book_id=%s", book_id)
            return {"err": "internal", "msg": _("服务内部错误，请稍后重试")}
        if result is None:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        return {"err": "ok", **result}


class AdminBookExploreIndexStatus(BaseHandler):
    @js
    @throttle(per_user=True)
    @is_admin
    def get(self):
        status = BookExploreIndexService.get().admin_status()
        return {"err": "ok", **status}


class BookExploreIndexStatus(BaseHandler):
    @js
    @throttle(per_user=True)
    def get(self):
        status = BookExploreIndexService.get().public_status()
        return {"err": "ok", **status}


class AdminBookExploreIndexRebuild(BaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @is_admin
    def post(self):
        try:
            result = BookExploreIndexService.get().rebuild()
        except IndexMaintenanceError as err:
            logging.info("[book_explore_index] rebuild rejected err=%s msg=%s", err.err, err.msg)
            return {"err": err.err, "msg": _(err.msg)}
        except Exception:
            logging.exception("[book_explore_index] rebuild failed")
            return {"err": "internal", "msg": _("服务内部错误，请稍后重试")}
        return {"err": "ok", **result}


class AdminBookExploreIndexClear(BaseHandler):
    @throttle(per_user=True, write=True)
    @js
    @is_admin
    def post(self):
        try:
            result = BookExploreIndexService.get().clear()
        except IndexMaintenanceError as err:
            logging.info("[book_explore_index] clear rejected err=%s msg=%s", err.err, err.msg)
            return {"err": err.err, "msg": _(err.msg)}
        except Exception:
            logging.exception("[book_explore_index] clear failed")
            return {"err": "internal", "msg": _("服务内部错误，请稍后重试")}
        return {"err": "ok", **result}


def routes():
    return [
        (r"/api/book/([0-9]+)/explore/dimensions", BookExploreDimensions),
        (r"/api/book/([0-9]+)/explore/books", BookExploreBooks),
        (r"/api/book/([0-9]+)/explore/info", BookExploreInfo),
        (r"/api/admin/book-explore/index/status", AdminBookExploreIndexStatus),
        (r"/api/book-explore/index/status", BookExploreIndexStatus),
        (r"/api/admin/book-explore/index/rebuild", AdminBookExploreIndexRebuild),
        (r"/api/admin/book-explore/index/clear", AdminBookExploreIndexClear),
    ]
