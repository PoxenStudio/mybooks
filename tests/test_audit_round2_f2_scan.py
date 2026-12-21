#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""第二轮安全审计 F2 组：批量上传/扫描同名合并所有权与替换限制。"""

import asyncio
import os
import shutil
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from unittest import mock

from webserver.handlers import book as book_module
from webserver.models import ScanFile
from webserver.services import scan_service as scan_module
from webserver.services.scan_service import ImportInternalOptions, ImportOptions, ScanService


class _User:
    def __init__(self, uid=2, can_edit=True, can_upload=True, admin=False):
        self.id = uid
        self._can_edit = can_edit
        self._can_upload = can_upload
        self.admin = admin

    def can_edit(self):
        return self._can_edit

    def can_upload(self):
        return self._can_upload

    def is_admin(self):
        return self.admin

    def is_guest(self):
        return False


class _QueryResult:
    def __init__(self, rows=None, get_result=None):
        self._rows = list(rows or [])
        self._get_result = get_result

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows

    def get(self, ident):
        return self._get_result


class FakeCalibreMeta:
    def __init__(self, bid, authors, formats, book_type=0):
        self.id = bid
        self.authors = list(authors)
        self.formats = list(formats)
        self.book_type = book_type

    def get(self, key, default=None):
        values = {
            "id": self.id,
            "authors": self.authors,
            scan_module.CALIBRE_COLUMN_BOOK_TYPE: self.book_type,
        }
        return values.get(key, default)


class FakeScanDB:
    def __init__(self, books=None, metas=None):
        self.books = list(books or [])
        self.metas = dict(metas or {})
        self.add_format_calls = []
        self.import_calls = []
        self.new_api = mock.Mock()

    def books_with_same_title(self, mi):
        return list(self.books)

    def get_metadata(self, bid, index_is_id=True, get_user_categories=False):
        return self.metas[bid]

    def import_book(self, mi, fpaths, **kwargs):
        self.import_calls.append((mi, list(fpaths), kwargs))
        return 99

    def add_format(self, bid, fmt, fpath, index_is_id=False, replace=True):
        self.add_format_calls.append((bid, fmt, fpath, replace))
        return True

    def format_abspath(self, bid, fmt, index_is_id=True):
        return os.path.join("/tmp", "%s.%s" % (bid, fmt.lower()))


class FakeImportMeta:
    def __init__(self, title="Same", authors=None, tags=None, publisher="", cover_data=(None, None)):
        self.title = title
        self.authors = list(authors or ["Author A"])
        self.tags = list(tags or [])
        self.publisher = publisher
        self.cover_data = cover_data
        self.languages = None
        self.author_sort = ""


@contextmanager
def fake_calibre_metadata():
    class Metadata:
        def __init__(self, title="", authors=None):
            self.title = title
            self.authors = list(authors or [])
            self.tags = []
            self.publisher = ""
            self.cover_data = (None, None)
            self.languages = None

    modules = {}
    for name in (
        "calibre",
        "calibre.ebooks",
        "calibre.ebooks.metadata",
        "calibre.ebooks.metadata.book",
        "calibre.ebooks.metadata.book.base",
    ):
        modules[name] = types.ModuleType(name)
    modules["calibre.ebooks.metadata.book.base"].Metadata = Metadata
    with mock.patch.dict(sys.modules, modules):
        yield


def make_row(fpath, hash_value="sha256:abc"):
    return types.SimpleNamespace(
        path=fpath,
        hash=hash_value,
        status=ScanFile.READY,
        title=None,
        author=None,
        publisher=None,
        tags=None,
        book_id=0,
        id=1,
    )


class ScanImportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="scan_r2_")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.fpath = os.path.join(self.tmpdir, "book.epub")
        with open(self.fpath, "wb") as f:
            f.write(b"not-a-real-epub")
        self.svc = ScanService()
        # AsyncService 是单例：其他测试可能把 _import_one_file 换成打桩函数并遗留在实例上
        self.svc.__dict__.pop("_import_one_file", None)
        ScanService.static_title_index = None
        ScanService.static_title_index_total = 0
        self._patch(mock.patch.object(scan_module, "EpubHelper"))
        scan_module.EpubHelper.extract_cover.return_value = None

    def _patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, db, mi, opts):
        self.svc.db = db
        row = make_row(self.fpath)
        staged = []
        with mock.patch.object(scan_module, "read_book_metadata", return_value=mi), \
                fake_calibre_metadata():
            new_id, status = self.svc._import_one_file(row, None, staged_ops=staged, opts=opts)
        return row, staged, new_id, status


class TestScanOwnershipMerge(ScanImportTestCase):
    def test_only_editable_candidates_are_merge_targets(self):
        db = FakeScanDB(
            books=[5, 6],
            metas={
                5: FakeCalibreMeta(5, ["Author A"], ["PDF"]),
                6: FakeCalibreMeta(6, ["Author A"], ["PDF"]),
            },
        )
        opts = ImportInternalOptions(user_id=2, editable_book_ids=frozenset({5}))
        row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(status, ScanFile.IMPORTED)
        self.assertEqual(row.book_id, 5)
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 5)
        self.assertEqual(db.import_calls, [])

    def test_empty_editable_set_never_merges_into_other_books(self):
        db = FakeScanDB(
            books=[5],
            metas={5: FakeCalibreMeta(5, ["Author A"], ["PDF"])},
        )
        opts = ImportInternalOptions(user_id=2, editable_book_ids=frozenset())
        row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(status, ScanFile.IMPORTED)
        self.assertEqual(len(db.import_calls), 1)
        self.assertEqual(db.add_format_calls, [])
        items = [obj for kind, obj in staged if kind == "save_item"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].collector_id, 2)

    def test_non_admin_allow_replace_false_keeps_existing_format(self):
        db = FakeScanDB(
            books=[5],
            metas={5: FakeCalibreMeta(5, ["Author A"], ["EPUB"])},
        )
        opts = ImportInternalOptions(
            user_id=2, editable_book_ids=frozenset({5}), allow_replace=False
        )
        with mock.patch.dict(scan_module.CONF, {"SCAN_REPLACE_SAME_TITLE": True}), \
                mock.patch.object(self.svc, "_scan_files_same_content", return_value=False) as same:
            row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(status, ScanFile.EXIST)
        self.assertEqual(row.book_id, 5)
        self.assertEqual(db.add_format_calls, [])
        same.assert_not_called()

    def test_admin_allow_replace_true_still_replaces(self):
        db = FakeScanDB(
            books=[5],
            metas={5: FakeCalibreMeta(5, ["Author A"], ["EPUB"])},
        )
        opts = ImportInternalOptions(
            user_id=1, editable_book_ids=None, allow_replace=True
        )
        with mock.patch.dict(scan_module.CONF, {"SCAN_REPLACE_SAME_TITLE": True}), \
                mock.patch.object(self.svc, "_scan_files_same_content", return_value=False):
            row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(status, ScanFile.IMPORTED)
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 5)

    def test_require_author_match_rejects_different_author(self):
        db = FakeScanDB(
            books=[5],
            metas={5: FakeCalibreMeta(5, ["Other Author"], ["PDF"])},
        )
        opts = ImportInternalOptions(
            user_id=2,
            editable_book_ids=frozenset({5}),
            require_author_match=True,
        )
        row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(db.add_format_calls, [])
        self.assertEqual(len(db.import_calls), 1)

    def test_require_author_match_accepts_same_author(self):
        db = FakeScanDB(
            books=[5],
            metas={5: FakeCalibreMeta(5, ["Author A"], ["PDF"])},
        )
        opts = ImportInternalOptions(
            user_id=2,
            editable_book_ids=frozenset({5}),
            require_author_match=True,
        )
        row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 5)

    def test_reordered_candidates_select_matching_author_deterministically(self):
        db = FakeScanDB(
            books=[5, 6],
            metas={
                5: FakeCalibreMeta(5, ["Author A"], ["PDF"]),
                6: FakeCalibreMeta(6, ["Other Author"], ["PDF"]),
            },
        )
        opts = ImportInternalOptions(
            user_id=2,
            editable_book_ids=frozenset({5, 6}),
            require_author_match=True,
        )
        row, staged, new_id, status = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 5)
        self.assertEqual(db.import_calls, [])

    def test_same_batch_new_book_is_merge_candidate(self):
        class GrowingScanDB(FakeScanDB):
            def __init__(self):
                super().__init__(books=[], metas={})
                self._next_id = 99

            def import_book(self, mi, fpaths, **kwargs):
                self.import_calls.append((mi, list(fpaths), kwargs))
                bid = self._next_id
                self._next_id += 1
                fmt = os.path.splitext(fpaths[0])[1].lstrip(".").upper()
                self.books.append(bid)
                self.metas[bid] = FakeCalibreMeta(bid, list(mi.authors), [fmt])
                return bid

        fpath2 = os.path.join(self.tmpdir, "book2.pdf")
        with open(fpath2, "wb") as f:
            f.write(b"pdf")
        db = GrowingScanDB()
        opts = ImportInternalOptions(
            user_id=2,
            editable_book_ids=frozenset(),
            allow_replace=False,
            require_author_match=True,
        )
        row1, staged1, new_id1, status1 = self._run(db, FakeImportMeta(), opts)
        self.assertEqual(status1, ScanFile.IMPORTED)
        self.assertEqual(row1.book_id, 99)
        row2 = make_row(fpath2, hash_value="sha256:def")
        staged2 = []
        with mock.patch.object(scan_module, "read_book_metadata", return_value=FakeImportMeta()), \
                fake_calibre_metadata():
            new_id2, status2 = self.svc._import_one_file(row2, None, staged_ops=staged2, opts=opts)
        self.assertEqual(status2, ScanFile.IMPORTED)
        self.assertEqual(row2.book_id, 99)
        self.assertEqual(len(db.import_calls), 1)
        self.assertEqual(len(db.add_format_calls), 1)
        self.assertEqual(db.add_format_calls[0][0], 99)
        self.assertEqual(db.add_format_calls[0][3], False)


class FakeBatchSession:
    def __init__(self, item_rows=()):
        self.item_rows = list(item_rows)

    def query(self, model):
        if model is ScanFile:
            return _QueryResult(rows=[])
        return _QueryResult(rows=self.item_rows)


def make_batch_handler(admin=False, owned=(5,), files=None):
    handler = types.SimpleNamespace()
    handler.current_user = _User(uid=2, can_edit=True, can_upload=True, admin=admin)
    handler.uid = 2
    handler.admin = admin
    handler.sqlite_session = FakeBatchSession([(bid,) for bid in owned])
    handler.is_admin = lambda: handler.admin
    handler.user_id = lambda: handler.uid
    handler.is_guest = lambda: False
    handler.request = types.SimpleNamespace(
        headers={},
        files={"ebooks": files if files is not None else [{"filename": "a.epub", "body": b"data"}]},
        body=b"",
        method="POST",
    )
    handler.get_argument = lambda name, default=None: default
    handler.get_arguments = lambda name: []
    handler._sanitize_relative_path = lambda rel_path: book_module.BookUploadBatch._sanitize_relative_path(rel_path)
    handler._remember_owner = lambda import_id, uid: book_module.BookUploadBatch._remember_owner(import_id, uid)
    handler.write = mock.Mock()
    handler.finish = mock.Mock()
    handler.set_header = mock.Mock()
    handler.set_cors_headers = lambda: None
    return handler


class TestBookUploadBatchOptions(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="batch_r2_")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)

    def _run(self, admin):
        handler = make_batch_handler(admin=admin)
        scan_cls = mock.MagicMock()
        scan_cls.is_importing.return_value = False
        scan_cls.is_bulk_deleting.return_value = False
        instance = scan_cls.return_value
        with mock.patch.dict(book_module.CONF, {"scan_upload_path": self.tmpdir}), \
                mock.patch.object(book_module, "ScanService", scan_cls), \
                mock.patch.object(book_module.BookAccessService, "guest_upload_allowed", return_value=False):
            asyncio.run(book_module.BookUploadBatch.post(handler))
        rsp = handler.write.call_args[0][0]
        self.assertEqual(rsp["err"], "ok")
        args = instance.do_import.call_args[0]
        options = args[2]
        return options

    def test_non_admin_batch_restricts_merge_and_replace(self):
        opts = self._run(admin=False)
        self.assertIsInstance(opts, ImportOptions)
        self.assertEqual(opts.editable_book_ids, frozenset({5}))
        self.assertFalse(opts.allow_replace)
        self.assertTrue(opts.require_author_match)

    def test_admin_batch_is_unrestricted_but_still_checks_author(self):
        opts = self._run(admin=True)
        self.assertIsNone(opts.editable_book_ids)
        self.assertTrue(opts.allow_replace)
        self.assertTrue(opts.require_author_match)


class TestBookUploadBatchStatus(unittest.TestCase):
    @staticmethod
    def _handler(admin=False, owned=(5,)):
        rows = [
            types.SimpleNamespace(id=1, path="/x/a.epub", name="a.epub", title="T", author="A", status=ScanFile.IMPORTED, book_id=5),
            types.SimpleNamespace(id=2, path="/x/b.epub", name="b.epub", title="T2", author="B", status=ScanFile.IMPORTED, book_id=6),
        ]

        class Session:
            def query(self, model):
                if model is ScanFile:
                    return _QueryResult(rows=rows)
                return _QueryResult(rows=[(bid,) for bid in owned])

        h = types.SimpleNamespace()
        h.current_user = _User(uid=2, admin=admin)
        h.uid = 2
        h.admin = admin
        h.sqlite_session = Session()
        h.is_admin = lambda: h.admin
        h.user_id = lambda: h.uid
        h.get_argument = lambda name, default=None: {"import_id": "777", "num": "10"}.get(name, default)
        h.request = types.SimpleNamespace(headers={})
        h.write = mock.Mock()
        h.finish = mock.Mock()
        h.set_header = mock.Mock()
        h.set_cors_headers = lambda: None
        return h

    def test_non_admin_does_not_see_unauthorized_book_ids(self):
        h = self._handler(admin=False, owned=(5,))
        book_module.BookUploadBatch._batch_owners[777] = 2
        self.addCleanup(book_module.BookUploadBatch._batch_owners.pop, 777, None)
        with mock.patch.object(book_module.ScanService, "is_importing", return_value=False):
            asyncio.run(book_module.BookUploadBatchStatus.get(h))
        rsp = h.write.call_args[0][0]
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual([it["book_id"] for it in rsp["items"]], [5, None])

    def test_admin_sees_all_book_ids(self):
        h = self._handler(admin=True, owned=())
        book_module.BookUploadBatch._batch_owners[777] = 2
        self.addCleanup(book_module.BookUploadBatch._batch_owners.pop, 777, None)
        with mock.patch.object(book_module.ScanService, "is_importing", return_value=False):
            asyncio.run(book_module.BookUploadBatchStatus.get(h))
        rsp = h.write.call_args[0][0]
        self.assertEqual([it["book_id"] for it in rsp["items"]], [5, 6])


if __name__ == "__main__":
    unittest.main()
