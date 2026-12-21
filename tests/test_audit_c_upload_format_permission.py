#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""审计 C 组：上传 bid 追加格式前校验 can_edit + 所有者/管理员。"""

import asyncio
import types
import unittest
from unittest import mock

from webserver.handlers.book import BookUpload


class _User:
    def __init__(self, uid=2, can_edit=True):
        self.id = uid
        self._can_edit = can_edit

    def can_edit(self):
        return self._can_edit


def make_upload_handler(uid=2, can_edit=True, admin=False, owned_ids=()):
    handler = types.SimpleNamespace()
    handler.current_user = _User(uid, can_edit)
    handler.uid = uid
    handler.admin = admin
    handler.is_admin = lambda: handler.admin
    handler.user_id = lambda: handler.uid
    handler.is_book_owner = lambda bid, u=None: bid in handler.owned_ids and (u is None or u == handler.uid)
    handler.owned_ids = set(owned_ids)
    handler.calibre_db = mock.Mock()
    handler.calibre_db_cache = mock.Mock()
    handler.request = types.SimpleNamespace(headers={}, files={}, body=b"", method="POST")
    handler.write = mock.Mock()
    handler.finish = mock.Mock()
    handler.set_header = mock.Mock()
    handler.set_cors_headers = lambda: None
    handler.add_msg = mock.Mock()
    handler.is_guest = lambda: handler.current_user is None
    handler.get_argument = lambda name, default=None: default
    handler.get_arguments = lambda name: []
    return handler


class TestUploadBidAddFormat(unittest.TestCase):
    def test_add_format_to_existing_checks_can_edit_and_owner(self):
        async def run(can_edit, owner_ids, uid):
            h = make_upload_handler(uid=uid, can_edit=can_edit, owned_ids=owner_ids)
            h.get_book_async = mock.AsyncMock(return_value={"id": 5, "title": "T", "fmt_epub": "/x"})
            h.get_upload_file = mock.Mock(return_value=(None, None))
            return await BookUpload._add_format_to_existing_book(h, 5), h

        rsp, h = asyncio.run(run(can_edit=False, owner_ids=(5,), uid=2))
        self.assertEqual(rsp["err"], "user.no_permission")
        h.get_upload_file.assert_not_called()

        rsp, h = asyncio.run(run(can_edit=True, owner_ids=(), uid=2))
        self.assertEqual(rsp["err"], "user.no_permission")
        h.get_upload_file.assert_not_called()

        rsp, h = asyncio.run(run(can_edit=True, owner_ids=(5,), uid=2))
        self.assertEqual(rsp["err"], "params.filename")
        h.get_upload_file.assert_called_once()


if __name__ == "__main__":
    unittest.main()
