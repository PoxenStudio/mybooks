#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""审计 C 组：book.py 写接口鉴权与 BookEdit 批量 ids 预校验回归测试。"""

import asyncio
import json
import sys
import types
import unittest
from contextlib import contextmanager
from unittest import mock

from webserver.handlers import book as book_module
from webserver.handlers.book import (
    BookAIFill,
    BookAddStamp,
    BookAssociationsSave,
    BookCategory,
    BookCatalog,
    BookConverter,
    BookCover,
    BookCropCover,
    BookEdit,
    BookLocation,
    BookRefer,
    BookSaveMeta,
    BookSperate,
    BookTags,
    BookToPDF,
    BookWordCount,
)


class _User:
    def __init__(self, can_edit=True, uid=2):
        self.id = uid
        self._can_edit = can_edit

    def can_edit(self):
        return self._can_edit

    def can_read(self):
        return True

    def is_active(self):
        return True


class _Meta:
    def __init__(self):
        self.title = "T"
        self.authors = ["A"]
        self.cover_data = (None, None)
        self.timestamp = None


def make_handler(book_ids=(), owner_ids=None, can_edit=True, admin=False, uid=2):
    handler = types.SimpleNamespace()
    handler.request = types.SimpleNamespace(headers={}, files={}, body=b"{}", method="POST")
    handler.current_user = _User(can_edit=can_edit, uid=uid)
    handler.admin = admin
    handler.uid = uid
    handler.book_ids = set(book_ids)
    handler.owner_ids = set(owner_ids or [])
    handler.is_admin = lambda: handler.admin
    handler.user_id = lambda: handler.uid
    handler.is_book_owner = lambda bid, u=None: bid in handler.owner_ids and (u is None or u == handler.uid)
    handler.write = mock.Mock()
    handler.finish = mock.Mock()
    handler.set_header = mock.Mock()
    handler.set_cors_headers = lambda: None
    handler.get_argument = lambda name, default="": default
    handler.get_arguments = lambda name: []
    handler.sqlite_session = mock.Mock()

    def get_book(bid, fully=False, raise_exception=True, **kwargs):
        try:
            bid = int(bid)
        except (TypeError, ValueError):
            return None
        return {"id": bid, "title": "T", "authors": ["A"], "isbn": "", "sole": False} if bid in handler.book_ids else None

    handler.get_book = get_book
    handler.get_book_async = mock.AsyncMock(side_effect=lambda bid, fully=False, raise_exception=True: get_book(bid, raise_exception=raise_exception))
    handler.calibre_db = mock.Mock()
    handler.calibre_db.get_metadata.return_value = _Meta()
    handler.calibre_db_cache = mock.Mock()
    return handler


@contextmanager
def fake_calibre_now():
    modules = {}
    for name in (
        "calibre",
        "calibre.utils",
        "calibre.utils.date",
        "calibre.ebooks",
        "calibre.ebooks.metadata",
        "calibre.ebooks.metadata.meta",
    ):
        modules[name] = types.ModuleType(name)
    modules["calibre.utils.date"].now = lambda: 123
    modules["calibre.ebooks.metadata.meta"].get_metadata = mock.Mock()
    with mock.patch.dict(sys.modules, modules):
        yield


def invoke(method, handler, *args):
    with fake_calibre_now():
        asyncio.run(method(handler, *args))
    return handler.write.call_args[0][0]


class TestBookWritePermissions(unittest.TestCase):
    def setUp(self):
        self.book_ids = {1}
        self.owner_ids = {1}

    def test_cover_denies_without_can_edit_or_ownership(self):
        cases = [
            dict(can_edit=False, admin=True, owner_ids={1}),
            dict(can_edit=True, admin=False, owner_ids=set()),
            dict(can_edit=False, admin=False, owner_ids=set()),
        ]
        for case in cases:
            with self.subTest(case=case):
                h = make_handler(book_ids=self.book_ids, **case)
                h.uid = 1
                h.is_book_owner = lambda bid, u=None, h=h: bid in h.owner_ids
                h.calibre_db.get_metadata.return_value = _Meta()
                with mock.patch.object(book_module.ImageGenerator, "generate_cover") as gen:
                    rsp = invoke(BookCover.post, h, "1")
                self.assertEqual(rsp["err"], "permission")
                h.calibre_db.set_metadata.assert_not_called()
                gen.assert_not_called()

    def test_cover_owner_with_can_edit_can_upload_cover(self):
        h = make_handler(book_ids=self.book_ids, owner_ids={1}, can_edit=True, uid=1)
        h.request.files = {"cover_data": [{"body": b"jpeg-bytes", "filename": "x.jpg", "content_type": "image/jpeg"}]}
        meta = _Meta()
        h.calibre_db.get_metadata.return_value = meta
        with fake_calibre_now():
            rsp = invoke(BookCover.post, h, "1")
        self.assertEqual(rsp["err"], "ok")
        h.calibre_db.set_metadata.assert_called_once()
        h.calibre_db_cache.set_field.assert_called_once()

    def test_cover_denied_before_default_cover_generation(self):
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=True, uid=2, admin=False)
        h.calibre_db.get_metadata.return_value = _Meta()
        with mock.patch.object(book_module.ImageGenerator, "generate_cover") as gen:
            rsp = invoke(BookCover.post, h, "1")
        self.assertIn(rsp["err"], ("permission", "user.no_permission"))
        gen.assert_not_called()
        h.calibre_db.set_metadata.assert_not_called()

    def test_single_book_write_handlers_require_can_edit_and_ownership(self):
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        # 1) BookTags
        with mock.patch.object(book_module, "BookBarnTags") as tags_cls:
            rsp = invoke(BookTags.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        tags_cls.assert_not_called()

        # 2) BookAIFill
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        with mock.patch.object(book_module, "AIFillInfoService") as ai_cls:
            rsp = invoke(BookAIFill.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        ai_cls.assert_not_called()

        # 3) BookCategory
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        rsp = invoke(BookCategory.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        h.calibre_db_cache.set_field.assert_not_called()

        # 4) BookLocation
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        rsp = invoke(BookLocation.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        h.calibre_db_cache.set_field.assert_not_called()

        # 5) BookCatalog
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        with mock.patch.object(book_module, "CatalogExtractService") as svc_cls:
            rsp = invoke(BookCatalog.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        svc_cls.assert_not_called()

        # 6) BookWordCount
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        with mock.patch.object(book_module, "WordCountService") as svc_cls:
            rsp = invoke(BookWordCount.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        svc_cls.assert_not_called()

        # 7) BookConverter
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        with mock.patch.object(book_module, "ConverterService") as svc_cls:
            rsp = invoke(BookConverter.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        svc_cls.assert_not_called()

        # 8) BookToPDF
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        with mock.patch.object(book_module, "ConverterService") as svc_cls:
            rsp = invoke(BookToPDF.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        svc_cls.assert_not_called()

        # 9) BookSaveMeta
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        h.save_book_meta = mock.Mock()
        rsp = invoke(BookSaveMeta.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        h.save_book_meta.assert_not_called()

        # 10) BookAddStamp
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        h.save_book_meta = mock.Mock()
        rsp = invoke(BookAddStamp.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        h.save_book_meta.assert_not_called()

        # 11) BookSperate
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        rsp = invoke(BookSperate.post, h, "1")
        self.assertEqual(rsp["err"], "permission")

        # 12) BookAssociationsSave
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        with mock.patch.object(book_module.book_association_service, "save") as save:
            rsp = invoke(BookAssociationsSave.post, h, "1")
        self.assertEqual(rsp["err"], "params.book.no_permission")
        save.assert_not_called()

    def test_owner_with_can_edit_still_allowed(self):
        h = make_handler(book_ids=self.book_ids, owner_ids={1}, can_edit=True, uid=1)
        h.save_book_meta = mock.Mock(return_value={"err": "ok", "msg": "saved"})
        rsp = invoke(BookSaveMeta.post, h, "1")
        self.assertEqual(rsp["err"], "ok")
        h.save_book_meta.assert_called_once_with(1, fmt=None)

        h = make_handler(book_ids=self.book_ids, owner_ids={1}, can_edit=True, uid=1)
        h.edit_book = mock.Mock(return_value=True)
        h.request.body = json.dumps({"title": "T2"}).encode()
        rsp = invoke(BookEdit.post, h, "1")
        self.assertEqual(rsp["err"], "ok")
        h.edit_book.assert_called_once()

    def test_crop_cover_requires_can_edit_and_validates_ids(self):
        h = make_handler(book_ids={1, 2}, owner_ids={1}, can_edit=False, uid=1, admin=True)
        h.request.body = json.dumps({"id": 1}).encode()
        rsp = invoke(BookCropCover.post, h)
        self.assertEqual(rsp["err"], "permission")
        h.calibre_db.set_metadata.assert_not_called()

        h = make_handler(book_ids={1}, owner_ids={1}, can_edit=True, uid=1)
        h.request.body = json.dumps({"id": "bad"}).encode()
        rsp = invoke(BookCropCover.post, h)
        self.assertEqual(rsp["err"], "params.invalid")

        h = make_handler(book_ids={1, 2}, owner_ids={1}, can_edit=True, uid=1)
        h.request.body = json.dumps({"ids": [1, 2]}).encode()
        h.calibre_db.cover.return_value = b"cover"
        with fake_calibre_now(), mock.patch.object(book_module.ImageHelper, "crop_white_borders", return_value=b"cropped"):
            rsp = invoke(BookCropCover.post, h)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["data"]["updated"], 1)

    def test_refer_post_requires_can_edit_and_ownership(self):
        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=False, uid=2, admin=False)
        rsp = invoke(BookRefer.post, h, "1")
        self.assertEqual(rsp["err"], "permission")

        h = make_handler(book_ids=self.book_ids, owner_ids=set(), can_edit=True, uid=2, admin=False)
        h.get_argument = lambda name, default="": default
        h.calibre_db.get_metadata.return_value = _Meta()
        rsp = invoke(BookRefer.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")


class TestBookEditBatchIds(unittest.TestCase):
    def make_edit_handler(self, books, owners, body, can_edit=True, admin=False, uid=2):
        h = make_handler(book_ids=books, owner_ids=owners, can_edit=can_edit, admin=admin, uid=uid)
        h.request.body = json.dumps(body).encode()
        h.edit_book = mock.Mock(return_value=True)
        return h

    def test_batch_rejects_any_unauthorized_target_before_editing(self):
        h = self.make_edit_handler({1, 2}, {1}, {"ids": [1, 2], "title": "X"})
        rsp = invoke(BookEdit.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        h.edit_book.assert_not_called()

    def test_batch_rejects_missing_target_before_editing(self):
        h = self.make_edit_handler({1}, {1}, {"ids": [1, 99], "title": "X"})
        rsp = invoke(BookEdit.post, h, "1")
        self.assertEqual(rsp["err"], "user.no_permission")
        h.edit_book.assert_not_called()

    def test_batch_rejects_invalid_ids(self):
        for ids in (["abc"], [1, "2x"], [True], [0], [-1], "1"):
            with self.subTest(ids=ids):
                h = self.make_edit_handler({1}, {1}, {"ids": ids, "title": "X"})
                rsp = invoke(BookEdit.post, h, "1")
                self.assertEqual(rsp["err"], "params.invalid")

    def test_batch_requires_can_edit(self):
        h = self.make_edit_handler({1, 2}, {1, 2}, {"ids": [1, 2], "title": "X"}, can_edit=False, admin=True)
        rsp = invoke(BookEdit.post, h, "1")
        self.assertEqual(rsp["err"], "permission")
        h.edit_book.assert_not_called()

    def test_batch_all_owned_edits_every_target(self):
        h = self.make_edit_handler({1, 2}, {1, 2}, {"ids": [1, 2], "title": "X"})
        rsp = invoke(BookEdit.post, h, "1")
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual([c.args[0] for c in h.edit_book.call_args_list], [1, 2])

    def test_single_book_path_preserved(self):
        h = self.make_edit_handler({1}, {1}, {"title": "X"})
        rsp = invoke(BookEdit.post, h, "1")
        self.assertEqual(rsp["err"], "ok")
        h.edit_book.assert_called_once()
        self.assertEqual(h.edit_book.call_args.args[0], 1)


if __name__ == "__main__":
    unittest.main()
