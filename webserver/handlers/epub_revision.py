import tornado.escape

from webserver import loader
from webserver.epub_extension.errors import ExtensionError
from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.services.epub_revision_service import EpubRevisionService

CONF = loader.get_settings()


class EpubRevisionBase(BaseHandler):
    def service(self) -> EpubRevisionService:
        return EpubRevisionService(calibre_db=self.calibre_db)

    def operator_id(self) -> int:
        return int(getattr(self.current_user, "id", 0) or 0)

    def fail(self, exc: ExtensionError):
        self.set_status(exc.status if exc.status >= 400 else 400)
        return {"err": exc.code, "msg": exc.message}

    def check_book(self, book_id: int):
        book = self.get_book(int(book_id), raise_exception=False)
        if not book:
            self.set_status(404)
            return None, {"err": "book.not_found", "msg": "书籍不存在"}
        if not book.get("fmt_epub"):
            self.set_status(404)
            return None, {"err": "book.no_epub", "msg": "没有 EPUB 格式"}
        return book, None


class EpubRevisionHandler(EpubRevisionBase):
    @js
    @is_admin
    def get(self, book_id):
        return {"err": "ok", "revisions": self.service().list_logs(int(book_id))}

    @js
    @is_admin
    def post(self, book_id):
        book, error = self.check_book(int(book_id))
        if error:
            return error
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return {"err": "params.invalid", "msg": "请求体不是合法的 JSON"}
        rules = data.get("rules") if isinstance(data, dict) else data
        if not isinstance(rules, list) or not rules:
            return {"err": "params.invalid", "msg": "rules 必须是非空数组"}
        if len(rules) > int(CONF.get("EPUB_REVISION_MAX_RULES", 200)):
            return {"err": "revision.too_many_rules", "msg": "规则条数超过上限"}
        try:
            result = self.service().submit(
                int(book_id),
                rules,
                self.operator_id(),
                source_path=book.get("fmt_epub"),
            )
        except ExtensionError as exc:
            return self.fail(exc)
        return {"err": "ok", "task": result}


class EpubRevisionDetailHandler(EpubRevisionBase):
    @js
    @is_admin
    def get(self, book_id, revision_id):
        log = self.service().read_log(int(book_id), revision_id)
        if not log:
            self.set_status(404)
            return {"err": "revision.not_found", "msg": "修订记录不存在"}
        return {"err": "ok", "revision": log}


class EpubRevisionRollbackHandler(EpubRevisionBase):
    @js
    @is_admin
    def post(self, book_id, revision_id):
        try:
            result = self.service().submit_rollback(int(book_id), revision_id, self.operator_id())
        except ExtensionError as exc:
            return self.fail(exc)
        return {"err": "ok", "task": result}


def routes():
    return [
        (r"/api/admin/book/([0-9]+)/revisions", EpubRevisionHandler),
        (r"/api/admin/book/([0-9]+)/revisions/([A-Za-z0-9_-]+)/rollback", EpubRevisionRollbackHandler),
        (r"/api/admin/book/([0-9]+)/revisions/([A-Za-z0-9_-]+)$", EpubRevisionDetailHandler),
    ]
