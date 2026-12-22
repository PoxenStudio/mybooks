#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Security audit group B regressions for OPDS v1 private-book filtering."""

import binascii
import datetime
import os
import sys
import unittest
from unittest import mock

if not hasattr(sys, "extensions_location") and os.path.isdir("/usr/lib/calibre"):
    sys.path.insert(0, "/usr/lib/calibre")
    sys.resources_location = "/usr/share/calibre"
    sys.extensions_location = "/usr/lib/calibre/calibre/plugins"
    sys.executables_location = "/usr/bin"
    sys.system_plugins_location = None

from tornado import web

from webserver.handlers.opds import OpdsHandler


def _hex(value):
    return binascii.hexlify(value.encode("utf-8")).decode("ascii")


class _FakeFieldMetadata(dict):
    def is_ignorable_field(self, key):
        return False


class _FakeCalibreDB:
    def __init__(self, categories_full, categories_filtered, fail=False):
        self.categories_full = categories_full
        self.categories_filtered = categories_filtered
        self.calls = []
        self.fail = fail
        self.field_metadata = _FakeFieldMetadata({"tags": {"name": "Tags"}})

    def get_categories(self, sort="name", ids=None):
        # legacy calibre 7.6 签名：get_categories(sort='name', ids=None)
        self.calls.append({"sort": sort, "ids": ids})
        if self.fail:
            raise RuntimeError("categories failed")
        if ids is None:
            return self.categories_full
        return self.categories_filtered

    def last_modified(self):
        return datetime.datetime(2026, 1, 2)


class _FakeCache:
    def __init__(self, all_ids, fail=False):
        self._ids = set(all_ids)
        self.fail = fail

    def all_book_ids(self):
        if self.fail:
            raise RuntimeError("all ids failed")
        return list(self._ids)


def _handler(hidden_ids, categories_full, categories_filtered=None, cache_fail=False):
    handler = OpdsHandler.__new__(OpdsHandler)
    handler.calibre_db = _FakeCalibreDB(
        categories_full,
        categories_filtered if categories_filtered is not None else categories_full,
    )
    handler.calibre_db_cache = _FakeCache({1, 2}, fail=cache_fail)
    handler._invisible_private_book_ids = lambda: set(hidden_ids)
    handler.headers = {}
    handler.set_header = lambda k, v: handler.headers.__setitem__(k, v)
    return handler


class TestOpdsPrivateFiltering(unittest.TestCase):
    def test_visible_categories_filters_only_when_existing_private_books(self):
        full = {"tags": [1]}
        handler = _handler(set(), full)
        self.assertEqual(handler._visible_categories(), full)
        self.assertEqual(handler.calibre_db.calls, [{"sort": "name", "ids": None}])

        filtered = {"tags": []}
        handler = _handler({2}, full, filtered)
        self.assertEqual(handler._visible_categories(), filtered)
        self.assertEqual(handler.calibre_db.calls, [{"sort": "name", "ids": {1}}])

        # Stale Item row for a book absent from calibre must not trigger filtering.
        handler = _handler({99}, full, filtered)
        self.assertEqual(handler._visible_categories(), full)
        self.assertEqual(handler.calibre_db.calls, [{"sort": "name", "ids": None}])

        # All existing books hidden: return empty without querying categories.
        handler = _handler({1, 2}, full, filtered)
        self.assertEqual(handler._visible_categories(), {})
        self.assertEqual(handler.calibre_db.calls, [])

    def test_visible_categories_fail_closed(self):
        full = {"tags": [1]}
        # all_book_ids failure must not fall back to unfiltered get_categories()
        handler = _handler({2}, full, cache_fail=True)
        self.assertEqual(handler._visible_categories(), {})
        self.assertEqual(handler.calibre_db.calls, [])

        # category query failure must not fall back to unfiltered get_categories()
        handler = _handler({2}, {"tags": [1]}, {"tags": [1]})
        handler.calibre_db.fail = True
        self.assertEqual(handler._visible_categories(), {})

        # non-collection all_book_ids return is rejected fail-closed
        handler = _handler({2}, full)
        handler.calibre_db_cache.all_book_ids = lambda: 123
        self.assertEqual(handler._visible_categories(), {})
        self.assertEqual(handler.calibre_db.calls, [])

        # hide-all sentinel returns empty without querying full categories
        from webserver.handlers.base import _AllBooksHidden

        handler = _handler(set(), full)
        handler._invisible_private_book_ids = lambda: _AllBooksHidden()
        self.assertEqual(handler._visible_categories(), {})
        self.assertEqual(handler.calibre_db.calls, [])

    def test_opds_index_hides_private_only_category(self):
        full = {"tags": [1]}
        filtered = {"tags": []}
        with mock.patch("webserver.handlers.opds._", side_effect=lambda s: s):
            admin_handler = _handler(set(), full)
            admin_feed = admin_handler.opds().decode("utf-8")
            self.assertIn("Tags", admin_feed)

            alice_handler = _handler({2}, full, filtered)
            alice_feed = alice_handler.opds().decode("utf-8")
            self.assertNotIn("Tags", alice_feed)

    def test_navcatalog_category_and_group_use_visible_categories(self):
        full = {"tags": [1]}
        filtered = {}
        handler = _handler({2}, full, filtered)

        with self.assertRaises(web.HTTPError) as ctx:
            handler.get_opds_navcatalog("tags", "/opds/nav/x", "/opds")
        self.assertEqual(ctx.exception.status_code, 404)

        with self.assertRaises(web.HTTPError) as ctx:
            handler.opds_category_group(_hex("tags"), _hex("T"))
        self.assertEqual(ctx.exception.status_code, 404)

        with self.assertRaises(web.HTTPError) as ctx:
            handler.opds_category(_hex("tags"), _hex("I1:tags"))
        self.assertEqual(ctx.exception.status_code, 404)

    def test_all_soled_ids_uses_viewer_visibility_helper(self):
        handler = _handler({2, 3}, {"tags": [1]})
        self.assertEqual(handler.all_soled_ids(), {2, 3})


if __name__ == "__main__":
    unittest.main()
