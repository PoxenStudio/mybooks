import tornado.escape

from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.services.epub_variant_service import EpubVariantService, VariantStore


class EpubVariantHandler(BaseHandler):
    def service(self) -> EpubVariantService:
        return EpubVariantService(self.sqlite_session, calibre_db=self.calibre_db)

    @js
    @is_admin
    def get(self, book_id):
        return {"err": "ok", "variant": self.service().get_state(int(book_id))}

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
            return {"err": "book.not_found", "msg": "书籍不存在"}
        task = self.service().create_task(
            int(book_id),
            data,
            source_path=book.get("fmt_epub"),
            source_title=book.get("title") or "",
            source_hash=f"cloud-{book_id}-epub",
        )
        return {"err": "ok", "task": task}

    @js
    @is_admin
    def delete(self, book_id):
        store = VariantStore()
        store.remove_book(int(book_id))
        return {"err": "ok"}


def routes():
    return [
        (r"/api/admin/book/([0-9]+)/epub-variant", EpubVariantHandler),
    ]
