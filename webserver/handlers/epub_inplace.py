import logging

import tornado.escape

from webserver import loader
from webserver.epub_extension.errors import ExtensionError
from webserver.handlers.base import is_admin, js
from webserver.handlers.epub_revision import EpubRevisionBase
from webserver.services.epub_inplace_service import EpubInplaceService
from webserver.services.epub_variant_service import EpubVariantService

CONF = loader.get_settings()
logger = logging.getLogger(__name__)


class EpubInplaceBase(EpubRevisionBase):
    def service(self) -> EpubInplaceService:
        return EpubInplaceService(calibre_db=self.calibre_db)

    def check_target(self, book_id: int):
        book = self.get_book(int(book_id), raise_exception=False)
        if not book:
            self.set_status(404)
            return None, {"err": "book.not_found", "msg": "书籍不存在"}
        if not book.get("fmt_epub"):
            self.set_status(400)
            return None, {"err": "inplace.no_target", "msg": "没有 EPUB 格式"}
        return book, None

    def body(self) -> dict:
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def enabled(self, service: EpubInplaceService):
        try:
            service.ensure_enabled()
        except ExtensionError as exc:
            return self.fail(exc)
        return None


class EpubAnnotationSourcesHandler(EpubInplaceBase):
    @js
    @is_admin
    def get(self, book_id):
        book, error = self.check_target(int(book_id))
        if error:
            return error
        service = self.service()
        denied = self.enabled(service)
        if denied:
            return denied
        try:
            data = service.annotation_sources(int(book_id), self.operator_id(), self.site_url)
        except ExtensionError as exc:
            return self.fail(exc)
        finally:
            service.close()
        return {"err": "ok", **data}


class EpubAnnotationMergeHandler(EpubInplaceBase):
    @js
    @is_admin
    def post(self, book_id):
        book, error = self.check_target(int(book_id))
        if error:
            return error
        service = EpubVariantService(calibre_db=self.calibre_db)
        try:
            result = service.create_annotation_merge_task(
                int(book_id),
                self.body(),
                source_path=book.get("fmt_epub"),
                source_title=book.get("title") or "",
                source_hash=f"cloud-{int(book_id)}-epub",
                operator_id=self.operator_id(),
            )
        except ExtensionError as exc:
            return self.fail(exc)
        finally:
            service.close()
        return {"err": "ok", "task": result}


class EpubBottlesHandler(EpubInplaceBase):
    @js
    @is_admin
    def get(self, book_id):
        book, error = self.check_target(int(book_id))
        if error:
            return error
        service = self.service()
        denied = self.enabled(service)
        if denied:
            return denied
        try:
            data = service.bottles(int(book_id), book.get("fmt_epub"))
        except ExtensionError as exc:
            return self.fail(exc)
        finally:
            service.close()
        return {"err": "ok", **data}

    @js
    @is_admin
    def post(self, book_id):
        book, error = self.check_target(int(book_id))
        if error:
            return error
        service = self.service()
        denied = self.enabled(service)
        if denied:
            return denied
        try:
            result = service.submit_bottle_write(
                int(book_id),
                self.body(),
                self.operator_id(),
                source_path=book.get("fmt_epub"),
            )
        except ExtensionError as exc:
            return self.fail(exc)
        finally:
            service.close()
        return {
            "err": "ok",
            "task": {"revisionId": result["revisionId"], "serviceTaskId": result["backgroundTaskId"]},
        }


def routes():
    return [
        (r"/api/admin/book/([0-9]+)/epub-annotations/sources", EpubAnnotationSourcesHandler),
        (r"/api/admin/book/([0-9]+)/epub-annotations/merge", EpubAnnotationMergeHandler),
        (r"/api/admin/book/([0-9]+)/epub-bottles$", EpubBottlesHandler),
    ]
