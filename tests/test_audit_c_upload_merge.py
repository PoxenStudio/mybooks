#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""上传同名合并所有权过滤回归测试。"""

import os
import tempfile
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import models
from webserver.base.meta_helper import author_keys, authors_compatible
from webserver.handlers import book as book_module
from webserver.handlers.book import _editable_merge_book_ids
from webserver.models import Item


class _User:
    def __init__(self, uid, can_edit=True):
        self.id = uid
        self._can_edit = can_edit

    def can_edit(self):
        return self._can_edit

    def can_upload(self):
        return True

    def can_read(self):
        return True

    def is_active(self):
        return True


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self.rows


class _FakeMeta:
    def __init__(self, book_id, authors, formats, book_type=0):
        self.book_id = book_id
        self.authors = authors
        self.formats = formats
        self.book_type = book_type

    def get(self, key, default=None):
        values = {
            "id": self.book_id,
            "authors": self.authors,
            book_module.CALIBRE_COLUMN_BOOK_TYPE: self.book_type,
        }
        return values.get(key, default)


class _FakeMI:
    def __init__(self, authors=("A",), title="T"):
        self.title = title
        self.authors = list(authors)


def make_upload_handler(uid=2, can_edit=True, admin=False, owned_ids=()):
    handler = types.SimpleNamespace()
    handler.current_user = _User(uid, can_edit)
    handler.uid = uid
    handler.admin = admin
    handler.sqlite_session = types.SimpleNamespace(
        query=lambda *args: _Query([(bid,) for bid in owned_ids])
    )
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


class TestEditableMergeBookIds(unittest.TestCase):
    def test_non_owner_only_own_books(self):
        h = make_upload_handler(uid=2, owned_ids=(5, 7))
        self.assertEqual(_editable_merge_book_ids(h), {5, 7})

    def test_no_can_edit_returns_empty(self):
        h = make_upload_handler(uid=2, can_edit=False, admin=True, owned_ids=(5,))
        self.assertEqual(_editable_merge_book_ids(h), set())

    def test_admin_can_edit_allows_all(self):
        h = make_upload_handler(uid=1, can_edit=True, admin=True, owned_ids=())
        self.assertIsNone(_editable_merge_book_ids(h))

    def test_guest_returns_empty(self):
        h = make_upload_handler(uid=0)
        h.current_user = None
        self.assertEqual(_editable_merge_book_ids(h), set())


class TestUploadSameTitleFilter(unittest.TestCase):
    def resolve(self, handler, books, metas, fmt="epub"):
        handler.calibre_db.books_with_same_title.return_value = books
        handler.calibre_db.get_metadata.side_effect = lambda bid, **kwargs: metas[bid]
        return book_module.BookUpload._resolve_same_title(handler, _FakeMI(), fmt)

    def test_other_owner_same_format_never_samebook(self):
        h = make_upload_handler(uid=2, owned_ids=(5,))
        metas = {6: _FakeMeta(6, ["A"], ["EPUB"])}
        self.assertEqual(self.resolve(h, [6], metas), ("new", True))

    def test_other_owner_same_author_different_format_not_merged(self):
        h = make_upload_handler(uid=2, owned_ids=())
        metas = {6: _FakeMeta(6, ["A"], ["PDF"])}
        self.assertEqual(self.resolve(h, [6], metas), ("new", True))

    def test_own_books_still_merge_or_samebook(self):
        h = make_upload_handler(uid=2, owned_ids=(5,))
        metas = {5: _FakeMeta(5, ["A"], ["PDF"])}
        self.assertEqual(self.resolve(h, [5], metas), ("existing", 5))
        metas = {5: _FakeMeta(5, ["A"], ["EPUB"])}
        self.assertEqual(self.resolve(h, [5], metas), ("samebook", {"err": "samebook", "msg": mock.ANY, "book_id": 5}))

    def test_mixed_candidates_ignore_foreign_target(self):
        h = make_upload_handler(uid=2, owned_ids=(5,))
        metas = {
            5: _FakeMeta(5, ["A"], ["PDF"]),
            6: _FakeMeta(6, ["A"], ["EPUB"]),
        }
        self.assertEqual(self.resolve(h, [6, 5], metas), ("existing", 5))

    def test_author_mismatch_after_match_does_not_reset_target(self):
        h = make_upload_handler(uid=2, owned_ids=(5, 6))
        metas = {
            5: _FakeMeta(5, ["A"], ["PDF"]),
            6: _FakeMeta(6, ["B"], ["PDF"]),
        }
        self.assertEqual(self.resolve(h, [5, 6], metas), ("existing", 5))

    def test_scanned_doc_candidate_count_uses_only_editable(self):
        h = make_upload_handler(uid=2, owned_ids=(5,))
        metas = {5: _FakeMeta(5, ["A"], ["PDF"]), 6: _FakeMeta(6, ["A"], ["PDF"])}
        # 另一个候选不可编辑，不应把 djvu 上传误判成「多个同名候选」而新建
        self.assertEqual(self.resolve(h, [6, 5], metas, fmt="djvu"), ("existing", 5))

    def test_no_can_edit_never_merges(self):
        h = make_upload_handler(uid=2, can_edit=False, owned_ids=(5,))
        metas = {5: _FakeMeta(5, ["A"], ["EPUB"])}
        self.assertEqual(self.resolve(h, [5], metas), ("new", True))

    def test_session_less_direct_call_keeps_legacy_behavior(self):
        h = types.SimpleNamespace(
            calibre_db=mock.Mock(),
            add_msg=mock.Mock(),
        )
        h.calibre_db.books_with_same_title.return_value = [7]
        h.calibre_db.get_metadata.side_effect = lambda bid, **kw: _FakeMeta(7, ["A"], ["PDF"])
        self.assertEqual(book_module.BookUpload._resolve_same_title(h, _FakeMI(), "epub"), ("existing", 7))


class TestUploadChunkOwnership(unittest.TestCase):
    def _run(self, owned_ids, books, metas):
        handler = types.SimpleNamespace()
        handler.current_user = _User(2)
        handler.sqlite_session = types.SimpleNamespace(
            query=lambda *args: _Query([(bid,) for bid in owned_ids])
        )
        handler.is_admin = lambda: False
        handler.user_id = lambda: 2
        handler.is_book_owner = lambda bid, u=None: bid in owned_ids
        handler._sanitize_uploaded_filename = lambda name: name
        handler.calibre_db = mock.Mock()
        handler.calibre_db.books_with_same_title.return_value = books
        handler.calibre_db.get_metadata.side_effect = lambda bid, **kw: metas[bid]
        handler.calibre_db_cache = mock.Mock()
        handler.add_msg = mock.Mock()
        handler._add_new_book = mock.Mock(return_value=42)
        with tempfile.TemporaryDirectory() as tmpdir:
            handler._safe_upload_path = lambda name: os.path.join(tmpdir, name)
            temp_dir = os.path.join(tmpdir, "chunks")
            os.makedirs(temp_dir)
            with open(os.path.join(temp_dir, "chunk_0"), "wb") as f:
                f.write(b"epubdata")
            with mock.patch.object(book_module, "validate_book_file"), \
                    mock.patch.object(book_module, "read_book_metadata",
                                      return_value=_FakeMI(authors=("A",), title="T")):
                rsp = book_module.BookUploadChunk._merge_chunks_and_import(
                    handler, "book.epub", "abc123", 1, temp_dir
                )
        return rsp, handler

    def test_foreign_candidate_not_merged_or_leaked(self):
        metas = {6: _FakeMeta(6, ["A"], ["EPUB"])}
        rsp, handler = self._run(owned_ids=(), books=[6], metas=metas)
        self.assertEqual(rsp, {"err": "ok", "book_id": 42})
        handler._add_new_book.assert_called_once()
        handler.calibre_db.add_format.assert_not_called()

    def test_owned_candidate_same_format_is_samebook(self):
        metas = {5: _FakeMeta(5, ["A"], ["EPUB"])}
        rsp, handler = self._run(owned_ids=(5,), books=[5], metas=metas)
        self.assertEqual(rsp["err"], "samebook")
        self.assertEqual(rsp["book_id"], 5)
        handler._add_new_book.assert_not_called()

    def test_author_mismatch_after_match_does_not_reset_target(self):
        metas = {
            5: _FakeMeta(5, ["A"], ["PDF"]),
            6: _FakeMeta(6, ["B"], ["PDF"]),
        }
        rsp, handler = self._run(owned_ids=(5, 6), books=[5, 6], metas=metas)
        self.assertEqual(rsp, {"err": "ok", "book_id": 5})
        handler.calibre_db.add_format.assert_called_once_with(5, "EPUB", mock.ANY, True)
        handler._add_new_book.assert_not_called()


class TestEditableMergeBookIdsORM(unittest.TestCase):
    """真实 ORM 查询：确认 collector_id 过滤谓词生效，而非依赖 fake query。"""

    def setUp(self):
        engine = create_engine("sqlite://")
        self.session = scoped_session(sessionmaker(bind=engine, autoflush=True, autocommit=False))
        models.bind_session(self.session)
        models.Base.metadata.create_all(engine)
        for bid, uid in [(5, 2), (6, 3), (7, 2)]:
            item = Item()
            item.book_id = bid
            item.collector_id = uid
            self.session.add(item)
        self.session.commit()
        self.addCleanup(self.session.remove)

    def test_only_current_users_items_returned(self):
        h = make_upload_handler(uid=2, owned_ids=())
        h.sqlite_session = self.session
        self.assertEqual(_editable_merge_book_ids(h), {5, 7})
        self.assertEqual(_editable_merge_book_ids(h, {6, 7}), {7})
        self.assertEqual(_editable_merge_book_ids(h, {6}), set())


class TestAuthorMatchHelpers(unittest.TestCase):
    def test_placeholder_authors_ignored(self):
        self.assertEqual(author_keys(None), set())
        self.assertEqual(author_keys("佚名"), set())
        self.assertEqual(author_keys("N/A"), set())
        self.assertEqual(author_keys(["Author A", "N/A"]), {"authora"})

    def test_name_normalization(self):
        self.assertEqual(author_keys("[美] 刘慈欣 著"), {"刘慈欣"})
        self.assertEqual(author_keys("［美］刘慈欣 著"), {"刘慈欣"})
        self.assertEqual(author_keys(["冯梦龙", "蔡元放"]), {"冯梦龙", "蔡元放"})

    def test_compatible_translated_name_variant(self):
        self.assertTrue(authors_compatible(author_keys("马尔克斯"), author_keys("加西亚马尔克斯")))
        self.assertTrue(authors_compatible(author_keys("冯梦龙"), author_keys("冯梦龙, 蔡元放")))

    def test_conflict_and_latin_substring_not_matched(self):
        self.assertFalse(authors_compatible(author_keys("Author A"), author_keys("Author B")))
        self.assertFalse(authors_compatible(author_keys("Smith"), author_keys("John Smith")))


if __name__ == "__main__":
    unittest.main()
