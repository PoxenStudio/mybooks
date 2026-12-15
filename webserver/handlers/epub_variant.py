import tornado.escape

from webserver.epub_extension.errors import ExtensionError
from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.services.epub_variant_service import EpubVariantService


class EpubVariantBase(BaseHandler):
    def service(self) -> EpubVariantService:
        return EpubVariantService(calibre_db=self.calibre_db)

    def operator_id(self) -> int:
        return int(getattr(self.current_user, "id", 0) or 0)

    def fail(self, exc: ExtensionError):
        self.set_status(exc.status if exc.status >= 400 else 400)
        return {"err": exc.code, "msg": exc.message}


class EpubVariantHandler(EpubVariantBase):
    @js
    @is_admin
    def get(self, book_id):
        state = self.service().current(int(book_id))
        if not state:
            self.set_status(404)
            return {"err": "variant.not_found", "msg": "没有派生任务"}
        return {"err": "ok", "variant": state}


class EpubVariantTaskHandler(EpubVariantBase):
    @js
    @is_admin
    def post(self, book_id):
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return {"err": "params.invalid", "msg": "请求体不是合法的 JSON"}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": "请求体必须是对象"}
        book = self.get_book(int(book_id), raise_exception=False)
        if not book:
            self.set_status(404)
            return {"err": "book.not_found", "msg": "书籍不存在"}
        try:
            task = self.service().create_task(
                int(book_id),
                data,
                source_path=book.get("fmt_epub"),
                source_title=book.get("title") or "",
                source_hash=f"cloud-{int(book_id)}-epub",
                operator_id=self.operator_id(),
            )
        except ExtensionError as exc:
            return self.fail(exc)
        return {"err": "ok", "task": task}


class EpubVariantCurrentActionHandler(EpubVariantBase):
    @js
    @is_admin
    def post(self, book_id, action):
        service = self.service()
        operator = self.operator_id()
        try:
            if action == "confirm":
                result = service.confirm(int(book_id), operator)
            elif action == "discard":
                result = service.discard(int(book_id), operator)
            else:
                result = service.cancel(int(book_id), operator)
        except ExtensionError as exc:
            return self.fail(exc)
        state = service.current(int(book_id)) or result
        return {"err": "ok", "variant": state}


def routes():
    return [
        (r"/api/admin/book/([0-9]+)/epub-variants", EpubVariantTaskHandler),
        (r"/api/admin/book/([0-9]+)/epub-variants/current", EpubVariantHandler),
        (r"/api/admin/book/([0-9]+)/epub-variants/current/(confirm|discard|cancel)", EpubVariantCurrentActionHandler),
    ]
