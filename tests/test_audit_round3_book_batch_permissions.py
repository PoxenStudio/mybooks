#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""第三轮审计：admin-only 批量写接口必须同时具备 can_edit() 权限位。"""

import asyncio
import json
import types
import unittest
from unittest import mock

from webserver.handlers import book as book_module
from webserver.handlers.book import (
    BookCatalogBatch,
    BookCategoryBatch,
    BookExchangeType,
    BookUpdateTags,
    BookWordCountBatch,
    ClearRareTags,
)


class _User:
    def __init__(self, can_edit=True, uid=2):
        self.id = uid
        self._can_edit = can_edit

    def can_edit(self):
        return self._can_edit


def make_handler(admin=False, can_edit=True, body=b"{}"):
    handler = types.SimpleNamespace()
    handler.request = types.SimpleNamespace(headers={}, files={}, body=body, method="POST")
    handler.current_user = _User(can_edit=can_edit)
    handler.admin = admin
    handler.is_admin = lambda: handler.admin
    handler.user_id = lambda: 2
    handler.write = mock.Mock()
    handler.finish = mock.Mock()
    handler.set_header = mock.Mock()
    handler.set_cors_headers = lambda: None
    handler.get_argument = lambda name, default="": default
    handler.get_arguments = lambda name: []
    handler.calibre_db_cache = mock.Mock()
    handler.calibre_db_cache.search.return_value = []
    handler.calibre_db_cache.all_book_ids.return_value = []
    handler.sqlite_session = mock.Mock()
    return handler


def invoke(handler, method, *args):
    asyncio.run(method(handler, *args))
    return handler.write.call_args[0][0]


class TestAdminBatchWritePermissions(unittest.TestCase):
    def test_non_admin_error_codes_preserved(self):
        cases = (
            (BookUpdateTags.post, "user.no_permission"),
            (BookWordCountBatch.post, "user.no_permission"),
            (BookCatalogBatch.post, "user.no_permission"),
            (BookCategoryBatch.post, "user.no_permission"),
            (ClearRareTags.post, "user.not_admin"),
            (BookExchangeType.post, "user.no_permission"),
        )
        for method, expected in cases:
            with self.subTest(method=method.__name__):
                handler = make_handler(admin=False, can_edit=True)
                rsp = invoke(handler, method)
                self.assertEqual(rsp["err"], expected)

    def test_admin_without_can_edit_denied_before_work(self):
        cases = (
            BookUpdateTags.post,
            BookWordCountBatch.post,
            BookCatalogBatch.post,
            BookCategoryBatch.post,
            ClearRareTags.post,
            BookExchangeType.post,
        )
        for method in cases:
            with self.subTest(method=method.__name__):
                handler = make_handler(admin=True, can_edit=False)
                with mock.patch.object(book_module, "AutoFillService") as autofill_cls, \
                        mock.patch.object(book_module, "WordCountService") as wc_cls, \
                        mock.patch.object(book_module, "CatalogExtractService") as cat_cls:
                    rsp = invoke(handler, method)
                self.assertEqual(rsp["err"], "user.no_permission")
                autofill_cls.assert_not_called()
                wc_cls.assert_not_called()
                cat_cls.assert_not_called()
                handler.calibre_db_cache.set_field.assert_not_called()
                handler.calibre_db_cache.all_book_ids.assert_not_called()
                handler.calibre_db_cache.search.assert_not_called()

    def test_admin_with_can_edit_passes_gate(self):
        # BookUpdateTags: search 无结果即返回 ok
        h = make_handler(admin=True, can_edit=True)
        h.get_argument = lambda name, default="": "t" if name == "tag" else default
        rsp = invoke(h, BookUpdateTags.post)
        self.assertEqual(rsp["err"], "ok")

        # BookWordCountBatch: mock service
        h = make_handler(admin=True, can_edit=True, body=json.dumps({"idlist": [1]}).encode())
        with mock.patch.object(book_module, "WordCountService") as svc_cls:
            svc_cls.return_value.is_running = False
            rsp = invoke(h, BookWordCountBatch.post)
        self.assertEqual(rsp["err"], "ok")
        svc_cls.return_value.count_batch.assert_called_once()

        # BookCatalogBatch: mock service
        h = make_handler(admin=True, can_edit=True, body=json.dumps({"idlist": [1]}).encode())
        with mock.patch.object(book_module, "CatalogExtractService") as svc_cls:
            svc_cls.return_value.status.return_value = {"is_running": False}
            rsp = invoke(h, BookCatalogBatch.post)
        self.assertEqual(rsp["err"], "ok")
        svc_cls.return_value.extract_batch.assert_called_once()

        # BookCategoryBatch: search 无结果即返回 ok
        h = make_handler(
            admin=True,
            can_edit=True,
            body=json.dumps({"category": "C", "tag": "t"}).encode(),
        )
        rsp = invoke(h, BookCategoryBatch.post)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["count"], 0)

        # ClearRareTags: 书量不足即返回 ok（不触碰 DB）
        h = make_handler(admin=True, can_edit=True)
        rsp = invoke(h, ClearRareTags.post)
        self.assertEqual(rsp["err"], "ok")

        # BookExchangeType: 缺 idlist -> params.invalid（证明已通过鉴权闸）
        h = make_handler(admin=True, can_edit=True, body=b"{}")
        rsp = invoke(h, BookExchangeType.post)
        self.assertEqual(rsp["err"], "params.invalid")


if __name__ == "__main__":
    unittest.main()
