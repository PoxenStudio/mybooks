#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-5 audit B: hidden and missing books return identical errors for ISBN add / refer / cover."""

import asyncio
import json
import types
import unittest
from unittest import mock

from webserver.handlers import book as book_module
from webserver.handlers.book import BookAddByISBN, BookCover, BookRefer


class _User:
    def __init__(self, uid=2, admin=False, can_edit=True, can_upload=True, can_delete=False):
        self.id = uid
        self.admin = admin
        self._can_edit = can_edit
        self._can_upload = can_upload
        self._can_delete = can_delete

    def can_edit(self):
        return self._can_edit

    def can_upload(self):
        return self._can_upload

    def can_delete(self):
        return self._can_delete

    def can_read(self):
        return True

    def is_active(self):
        return True

    def is_guest(self):
        return False


class _FakeMetadata:
    def __init__(self, title="", authors=None):
        self.title = title
        self.authors = list(authors or [])
        self.author_sort = ""
        self.identifiers = {}
        self.comments = None
        self.tags = []
        self.publisher = ""
        self.cover_data = (None, None)
        self.cover_url = None
        self.website = None
        self.source = None
        self.provider_key = None
        self.provider_value = None
        self.rating = 0
        self.series = None
        self.language = ""
        self.pubdate = None
        self.title_sort = ""
        self.timestamp = None


def _api_handler(cls, user, **attrs):
    handler = cls.__new__(cls)
    handler.current_user = user
    handler.request = types.SimpleNamespace(headers={}, body=b"{}", method="POST", files={})
    handler.write = mock.Mock()
    handler.finish = mock.Mock()
    handler.set_header = mock.Mock()
    handler.set_cors_headers = lambda: None
    handler.get_argument = lambda name, default="": getattr(handler, "_args", {}).get(name, default)
    handler.get_arguments = lambda name: []
    handler.user_id = lambda: user.id
    handler.is_admin = lambda: user.admin
    handler.sqlite_session = mock.Mock()
    handler.calibre_db = mock.Mock()
    handler.calibre_db_cache = mock.Mock()
    for key, value in attrs.items():
        setattr(handler, key, value)
    return handler


def _invoke(handler, coro_func, *args):
    asyncio.run(coro_func(handler, *args))
    return handler.write.call_args[0][0]


class TestBookAddByISBN(unittest.TestCase):
    def _handler(self, existing=(), user=None, can_view=True, owner=True):
        user = user or _User(can_upload=True, can_edit=True)
        handler = _api_handler(BookAddByISBN, user)
        handler.find_phy_books_by_isbn = mock.Mock(return_value=set(existing))
        handler.can_view_book = (
            (lambda bid, permission=None: bool(can_view(bid)))
            if callable(can_view) else (lambda bid, permission=None: bool(can_view))
        )
        handler.is_book_owner = (
            (lambda bid, uid: bool(owner(bid, uid)))
            if callable(owner) else (lambda bid, uid: bool(owner))
        )
        return handler

    def _post(self, handler, body):
        handler.request.body = json.dumps(body).encode("utf-8")
        with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            return _invoke(handler, BookAddByISBN.post)

    def test_hidden_or_other_users_physical_book_is_indistinguishable_from_missing(self):
        hidden = self._handler(existing={7}, can_view=False, owner=True)
        hidden.sqlite_session.query = mock.Mock()
        rsp_hidden = self._post(hidden, {"isbn": "9787536692930"})
        self.assertEqual(rsp_hidden["err"], "book.notfound")
        self.assertNotIn("book_id", rsp_hidden)
        self.assertNotIn("count", rsp_hidden)
        hidden.sqlite_session.query.assert_not_called()
        hidden.calibre_db_cache.set_field.assert_not_called()

        missing = self._handler(existing=(), can_view=True)
        with mock.patch.object(book_module.utils, "run_in_threadpool", new=mock.AsyncMock(return_value=None)):
            rsp_missing = self._post(missing, {"isbn": "9787536692930"})
        self.assertEqual(rsp_hidden, rsp_missing)

        other_owner = self._handler(existing={7}, can_view=True, owner=False)
        other_owner.sqlite_session.query = mock.Mock()
        rsp_other = self._post(other_owner, {"isbn": "9787536692930"})
        self.assertEqual(rsp_other, rsp_missing)
        other_owner.sqlite_session.query.assert_not_called()
        other_owner.calibre_db_cache.set_field.assert_not_called()

        no_edit = self._handler(
            existing={7}, user=_User(can_upload=True, can_edit=False), can_view=True, owner=True
        )
        no_edit.sqlite_session.query = mock.Mock()
        rsp_no_edit = self._post(no_edit, {"isbn": "9787536692930"})
        self.assertEqual(rsp_no_edit, rsp_missing)
        no_edit.sqlite_session.query.assert_not_called()

    def test_owner_can_update_physical_count(self):
        handler = self._handler(existing={7}, can_view=True, owner=True)
        existing_item = types.SimpleNamespace(book_count=2)
        query = mock.Mock()
        query.filter.return_value = query
        query.first.return_value = existing_item
        handler.sqlite_session.query = mock.Mock(return_value=query)
        rsp = self._post(handler, {"isbn": "9787536692930"})
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["book_id"], 7)
        self.assertEqual(existing_item.book_count, 3)
        handler.calibre_db_cache.set_field.assert_any_call(
            book_module.CALIBRE_COLUMN_BOOK_TYPE, {7: book_module.BOOK_TYPE_PHYSICAL}
        )
        handler.calibre_db_cache.set_field.assert_any_call(
            book_module.CALIBRE_COLUMN_PHY_COUNT, {7: 3}
        )
        handler.sqlite_session.add.assert_called_once_with(existing_item)
        handler.sqlite_session.commit.assert_called_once()


class TestBookReferOrderingAndIdentifiers(unittest.TestCase):
    def _refer_handler(self, books, user=None, visible=None, owners=None):
        user = user or _User(can_edit=True)
        handler = _api_handler(BookRefer, user)
        handler.get_book = mock.Mock(
            side_effect=lambda bid, **kwargs: {"id": int(bid), "title": "T"} if int(bid) in books else None
        )
        handler.can_view_book = (
            (lambda bid, permission=None: int(bid) in visible)
            if visible is not None else (lambda bid, permission=None: True)
        )
        handler.is_book_owner = lambda bid, uid: int(bid) in (owners or set())
        handler.calibre_db.get_metadata = mock.Mock(return_value=_FakeMetadata("T", ["Author"]))
        return handler

    def test_hidden_and_missing_return_same_error_without_metadata_read(self):
        with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            hidden = self._refer_handler({2}, visible=set())
            rsp_hidden = _invoke(hidden, BookRefer.post, "2")
            missing = self._refer_handler(set())
            rsp_missing = _invoke(missing, BookRefer.post, "9")
        self.assertEqual(rsp_hidden, rsp_missing)
        self.assertEqual(rsp_hidden["err"], "params.book.invalid")
        hidden.calibre_db.get_metadata.assert_not_called()
        missing.calibre_db.get_metadata.assert_not_called()
        hidden.get_book.assert_not_called()

    def test_unauthorized_checks_before_metadata_read(self):
        with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
            not_owner = self._refer_handler({1}, visible={1}, owners=set())
            rsp = _invoke(not_owner, BookRefer.post, "1")
            self.assertEqual(rsp["err"], "user.no_permission")
            not_owner.calibre_db.get_metadata.assert_not_called()

            no_edit = self._refer_handler({1}, user=_User(can_edit=False), visible={1}, owners={1})
            rsp = _invoke(no_edit, BookRefer.post, "1")
            self.assertEqual(rsp["err"], "permission")
            no_edit.calibre_db.get_metadata.assert_not_called()

    def test_reset_book_meta_auth_before_file_parse(self):
        def make(books, visible, owners, can_edit=True):
            user = _User(can_edit=can_edit)
            handler = _api_handler(BookRefer, user)
            handler.get_book = mock.Mock(
                side_effect=lambda bid, **kwargs: {"id": int(bid), "fmt_txt": "/tmp/should-not-open.txt"}
                if int(bid) in books else None
            )
            handler.can_view_book = lambda bid, permission=None: int(bid) in visible
            handler.is_book_owner = lambda bid, uid: int(bid) in owners
            return handler

        with mock.patch("builtins.open", side_effect=AssertionError("must not read file")):
            with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                    mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
                hidden = make({7}, visible=set(), owners={7})
                rsp_hidden = BookRefer.reset_book_meta(hidden, 7)
                hidden.get_book.assert_not_called()

                missing = make(set(), visible={7}, owners={7})
                rsp_missing = BookRefer.reset_book_meta(missing, 7)
                missing.get_book.assert_called_once()

            not_owner = make({7}, visible={7}, owners=set())
            rsp_not_owner = BookRefer.reset_book_meta(not_owner, 7)
            not_owner.get_book.assert_called_once()

            no_edit = make({7}, visible={7}, owners={7}, can_edit=False)
            rsp_no_edit = BookRefer.reset_book_meta(no_edit, 7)
            no_edit.get_book.assert_called_once()

        self.assertEqual(rsp_hidden, rsp_missing)
        self.assertEqual(rsp_hidden["err"], "params.book.invalid")
        self.assertEqual(rsp_not_owner["err"], "user.no_permission")
        self.assertEqual(rsp_no_edit["err"], "user.no_permission")

    def test_book_cover_hidden_and_missing_no_metadata_read(self):
        for visible, books, expected in (
            (False, {7}, "params.book.invalid"),
            (True, set(), "params.book.invalid"),
            (True, {7}, "permission"),
        ):
            with self.subTest(visible=visible, books=books):
                handler = _api_handler(BookCover, _User(can_edit=True))
                handler.can_view_book = lambda bid, permission=None, _v=visible: _v
                handler.get_book = mock.Mock(
                    side_effect=lambda bid, **kwargs: {"id": int(bid)} if int(bid) in books else None
                )
                handler.is_book_owner = lambda bid, uid: False
                with mock.patch.object(book_module.BookAccessService, "share_read_granted", return_value=False), \
                        mock.patch.object(book_module.BookAccessService, "share_download_granted", return_value=False):
                    rsp = _invoke(handler, BookCover.post, "7")
                self.assertEqual(rsp["err"], expected)
                handler.calibre_db.get_metadata.assert_not_called()


if __name__ == "__main__":
    unittest.main()
