#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Security audit group B regressions for WebDAV direct private-book access."""

import types
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver import models
from webserver.models import Item, Reader
from webserver.webdav.dav_provider import MyBooksDavProvider


class FakeCache:
    def __init__(self, metas):
        self.metas = metas

    def get_metadata(self, book_id, get_cover=False, **kwargs):
        return self.metas.get(book_id)

    def formats(self, book_id, verify_formats=False):
        return ["EPUB"] if book_id in self.metas else []

    def format_abspath(self, book_id, fmt):
        return "/tmp/book-%s.epub" % book_id


def _meta(title="Title", authors=None):
    return types.SimpleNamespace(title=title, authors=authors or ["Author"])


class TestWebDavPrivateBookAccess(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(
            engine, tables=[Reader.__table__, Item.__table__]
        )
        self.session = sessionmaker(bind=engine)()
        for reader_id, name in ((1, "alice"), (2, "bob"), (3, "admin")):
            reader = Reader()
            reader.id = reader_id
            reader.username = name
            reader.password = "x"
            reader.salt = "s"
            reader.admin = name == "admin"
            reader.active = True
            reader.permission = ""
            self.session.add(reader)
        for book_id, collector_id, sole in (
            (1, 1, False),  # public
            (2, 2, True),   # bob private
            (3, 1, True),   # alice private
        ):
            item = Item()
            item.book_id = book_id
            item.collector_id = collector_id
            item.sole = sole
            self.session.add(item)
        self.session.commit()
        self.cache = FakeCache({1: _meta("Public"), 2: _meta("BobPrivate"), 3: _meta("AlicePrivate")})
        self.provider = MyBooksDavProvider(self.cache, get_session_func=lambda: self.session)
        self.alice_env = {"wsgidav.auth.user_name": "alice", "wsgidav.provider": self.provider}
        self.bob_env = {"wsgidav.auth.user_name": "bob", "wsgidav.provider": self.provider}
        self.admin_env = {"wsgidav.auth.user_name": "admin", "wsgidav.provider": self.provider}

    def tearDown(self):
        self.session.close()

    def test_others_soled_ids_for_current_user(self):
        self.assertEqual(self.provider.others_soled_books_id(self.alice_env), {2})
        self.assertEqual(self.provider.others_soled_books_id(self.bob_env), {3})

    def test_resolve_book_rejects_other_private_and_missing_metadata(self):
        self.assertIsNone(self.provider._resolve_book(2, self.alice_env, "/最新/2.BobPrivate.epub"))
        # two-argument helper shape also works
        self.assertIsNone(self.provider._resolve_book(2, self.alice_env))
        self.assertIsNone(self.provider._resolve_book(99, self.alice_env, "/最新/99.Missing.epub"))
        self.assertIsNone(self.provider._resolve_book(None, self.alice_env, "/最新/x.epub"))

    def test_resolve_book_allows_own_and_public(self):
        own = self.provider._resolve_book(3, self.alice_env, "/最新/3.AlicePrivate.epub")
        self.assertIsNotNone(own)
        self.assertEqual(own.id, 3)
        self.assertEqual(own.get_display_name(), "AlicePrivate.epub")

        public = self.provider._resolve_book(1, self.alice_env, "/最新/1.Public.epub")
        self.assertIsNotNone(public)
        self.assertEqual(public.id, 1)

        # Bob can read his own private book; Alice's private is hidden from him.
        self.assertIsNotNone(self.provider._resolve_book(2, self.bob_env, "/最新/2.BobPrivate.epub"))
        self.assertIsNone(self.provider._resolve_book(3, self.bob_env, "/最新/3.AlicePrivate.epub"))

    def test_direct_branches_enforce_private_visibility(self):
        calls = [
            ("handle_recent", "/最新/2.BobPrivate.epub", ["最新", "2.BobPrivate.epub"]),
            ("handle_favorite", "/我的收藏/2.BobPrivate.epub", ["我的收藏", "2.BobPrivate.epub"]),
            ("handle_wants", "/我的待读/2.BobPrivate.epub", ["我的待读", "2.BobPrivate.epub"]),
            ("handle_reading", "/我的在读/2.BobPrivate.epub", ["我的在读", "2.BobPrivate.epub"]),
            ("handle_read_done", "/我的已读/2.BobPrivate.epub", ["我的已读", "2.BobPrivate.epub"]),
            ("handle_category", "/分类/文学/2.BobPrivate.epub", ["分类", "文学", "2.BobPrivate.epub"]),
            ("handle_tags", "/标签/科幻/2.BobPrivate.epub", ["标签", "科幻", "2.BobPrivate.epub"]),
            ("handle_authors", "/作者/Bob/2.BobPrivate.epub", ["作者", "Bob", "2.BobPrivate.epub"]),
        ]
        for method_name, path, parts in calls:
            handler = getattr(self.provider, method_name)
            self.assertIsNone(handler(path, self.alice_env, parts), method_name)

            allowed_path = path.replace("2.BobPrivate", "1.Public")
            allowed_parts = [p.replace("2.BobPrivate", "1.Public") for p in parts]
            resource = handler(allowed_path, self.alice_env, allowed_parts)
            self.assertIsNotNone(resource, method_name)
            self.assertEqual(resource.id, 1, method_name)

            missing_path = path.replace("2.BobPrivate", "99.Missing")
            missing_parts = [p.replace("2.BobPrivate", "99.Missing") for p in parts]
            self.assertIsNone(handler(missing_path, self.alice_env, missing_parts), method_name)

    def test_get_resource_inst_direct_paths(self):
        self.assertIsNone(self.provider.get_resource_inst("/最新/2.BobPrivate.epub", self.alice_env))
        self.assertIsNone(self.provider.get_resource_inst("/分类/文学/2.BobPrivate.epub", self.alice_env))
        self.assertIsNone(self.provider.get_resource_inst("/标签/科幻/2.BobPrivate.epub", self.alice_env))
        self.assertIsNone(self.provider.get_resource_inst("/作者/Bob/2.BobPrivate.epub", self.alice_env))
        self.assertIsNotNone(self.provider.get_resource_inst("/最新/3.AlicePrivate.epub", self.alice_env))
        self.assertIsNotNone(self.provider.get_resource_inst("/最新/1.Public.epub", self.alice_env))

    def test_admin_sees_all_books_consistent_with_base_handler(self):
        self.assertEqual(self.provider.others_soled_books_id(self.admin_env), set())
        self.assertIsNotNone(
            self.provider._resolve_book(2, self.admin_env, "/最新/2.BobPrivate.epub")
        )


if __name__ == "__main__":
    unittest.main()
