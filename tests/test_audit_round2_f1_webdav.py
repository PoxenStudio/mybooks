#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Round-2 security fixes (F1): WebDAV sole visibility fail-closed, NULL
collector, admin parity, case-insensitive user lookup and listing filters."""

import types
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver import models
from webserver.models import Item, Reader
from webserver.webdav.dav_provider import MyBooksDavProvider, _AllHiddenIds


class _Tag:
    def __init__(self, name):
        self.name = name


class FakeCache:
    def __init__(
        self,
        metas,
        all_ids=(1, 2, 3, 4),
        categories=None,
        tags=None,
        authors=None,
        fail_ids=False,
        fail_categories=False,
    ):
        self.metas = dict(metas)
        self._ids = list(all_ids)
        self.categories = dict(categories or {})
        self.tags = dict(tags or {})
        self.authors = dict(authors or {})
        self.fail_ids = fail_ids
        self.fail_categories = fail_categories
        self.category_calls = []
        self.field_metadata = {"#category": {"name": "Category", "is_category": True}}

    def all_book_ids(self):
        if self.fail_ids:
            raise RuntimeError("all ids failed")
        return list(self._ids)

    def search(self, query, *args, **kwargs):
        return list(self._ids)

    def get_metadata(self, book_id, get_cover=False, **kwargs):
        return self.metas.get(book_id)

    def formats(self, book_id, verify_formats=False):
        return ["EPUB"] if book_id in self.metas else []

    def format_abspath(self, book_id, fmt):
        return "/tmp/book-%s.epub" % book_id

    @staticmethod
    def _collect(mapping, book_ids):
        names = set()
        for book_id in (mapping.keys() if book_ids is None else book_ids):
            names.update(mapping.get(book_id, ()))
        return [_Tag(n) for n in sorted(names)]

    def get_categories(self, book_ids=None, **kwargs):
        self.category_calls.append(book_ids)
        if self.fail_categories:
            raise RuntimeError("categories failed")
        return {
            "#category": self._collect(self.categories, book_ids),
            "tags": self._collect(self.tags, book_ids),
            "authors": self._collect(self.authors, book_ids),
        }

    def all_field_names(self, field):
        mapping = self.tags if field == "tags" else self.authors
        return frozenset(n for names in mapping.values() for n in names)


def _meta(title):
    return types.SimpleNamespace(title=title, authors=["Author"])


class TestWebDavRound2(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine, tables=[Reader.__table__, Item.__table__])
        self.session = sessionmaker(bind=engine)()
        for reader_id, name, admin in ((1, "alice", False), (2, "bob", False), (3, "admin", True)):
            reader = Reader()
            reader.id = reader_id
            reader.username = name
            reader.password = "x"
            reader.salt = "s"
            reader.admin = admin
            reader.active = True
            reader.permission = ""
            self.session.add(reader)
        for book_id, collector_id, sole in (
            (1, 1, False),   # public
            (2, 2, True),    # bob private
            (3, 1, True),    # alice private
            (4, None, True),  # stale/ownerless private
        ):
            item = Item()
            item.book_id = book_id
            item.collector_id = collector_id
            item.sole = sole
            self.session.add(item)
        self.session.commit()
        self.cache = FakeCache(
            {i: _meta("Book%d" % i) for i in (1, 2, 3, 4)},
            categories={1: ["CatPublic"], 2: ["CatSecret"], 3: ["CatAlice"], 4: ["CatStale"]},
            tags={1: ["shared"], 2: ["secret"], 3: ["aliceonly"], 4: ["staleonly"]},
            authors={1: ["Alice"], 2: ["Bob"], 3: ["Carol"], 4: ["Ghost"]},
        )
        self.provider = MyBooksDavProvider(self.cache, get_session_func=lambda: self.session)
        self.alice_env = {"wsgidav.auth.user_name": "alice", "wsgidav.provider": self.provider}
        self.bob_env = {"wsgidav.auth.user_name": "bob", "wsgidav.provider": self.provider}
        self.admin_env = {"wsgidav.auth.user_name": "admin", "wsgidav.provider": self.provider}

    def tearDown(self):
        self.session.close()

    def test_others_soled_includes_null_collector_and_own_is_visible(self):
        self.assertEqual(self.provider.others_soled_books_id(self.alice_env), {2, 4})
        self.assertEqual(self.provider.others_soled_books_id(self.bob_env), {3, 4})
        self.assertIsNone(self.provider._resolve_book(2, self.alice_env, "/最新/2.x"))
        self.assertIsNone(self.provider._resolve_book(4, self.alice_env, "/最新/4.x"))
        self.assertIsNotNone(self.provider._resolve_book(3, self.alice_env, "/最新/3.x"))
        self.assertIsNotNone(self.provider._resolve_book(1, self.alice_env, "/最新/1.x"))

    def test_admin_sees_all_consistent_with_base_handler(self):
        self.assertEqual(self.provider.others_soled_books_id(self.admin_env), set())
        for book_id in (2, 3, 4):
            self.assertIsNotNone(
                self.provider._resolve_book(book_id, self.admin_env, "/最新/%d.x" % book_id)
            )

    def test_case_insensitive_username_and_mybooks_user(self):
        self.assertEqual(
            self.provider.others_soled_books_id({"wsgidav.auth.user_name": "  ALICE "}),
            {2, 4},
        )
        self.assertEqual(
            self.provider.others_soled_books_id(
                {"mybooks.user": types.SimpleNamespace(id=1, is_admin=lambda: False)}
            ),
            {2, 4},
        )
        self.assertEqual(
            self.provider.others_soled_books_id(
                {"mybooks.user": types.SimpleNamespace(id=99, is_admin=lambda: True)}
            ),
            set(),
        )
        self.assertEqual(
            self.provider.others_soled_books_id(
                {"mybooks.user": types.SimpleNamespace(id=0, admin=True)}
            ),
            set(),
        )

    def test_unresolvable_user_fails_closed_to_all_sole_books(self):
        for env in ({}, {"wsgidav.auth.user_name": "nobody"}, {"wsgidav.auth.user_name": ""}):
            self.assertEqual(self.provider.others_soled_books_id(env), {2, 3, 4}, env)
            # public still accessible, any sole book blocked
            self.assertIsNotNone(self.provider._resolve_book(1, env, "/最新/1.x"))
            for book_id in (2, 3, 4):
                self.assertIsNone(self.provider._resolve_book(book_id, env, "/x"))

    def test_db_error_fails_closed(self):
        class FailingSession:
            def query(self, *args, **kwargs):
                raise RuntimeError("db down")

        provider = MyBooksDavProvider(self.cache, get_session_func=lambda: FailingSession())
        hidden = provider.others_soled_books_id(self.alice_env)
        # sole query failed -> enumerate fallback hides all existing books
        self.assertEqual(hidden, {1, 2, 3, 4})
        self.assertIsNone(provider._resolve_book(1, self.alice_env, "/x"))

        broken_cache = FakeCache({1: _meta("Book1")}, fail_ids=True)
        provider2 = MyBooksDavProvider(broken_cache, get_session_func=lambda: FailingSession())
        hidden2 = provider2.others_soled_books_id(self.alice_env)
        self.assertIsInstance(hidden2, _AllHiddenIds)
        self.assertTrue(hidden2)
        self.assertIn(1, hidden2)
        self.assertIsNone(provider2._resolve_book(1, self.alice_env, "/x"))

    def test_category_listing_filters_hidden_books(self):
        cat = self.provider.handle_category("/分类", self.alice_env, ["分类"])
        self.assertEqual([c.title for c in cat.fixed_children], ["CatAlice", "CatPublic"])
        self.assertEqual(self.cache.category_calls, [{1, 3}])

        admin_cat = self.provider.handle_category("/分类", self.admin_env, ["分类"])
        self.assertEqual(
            sorted(c.title for c in admin_cat.fixed_children),
            ["CatAlice", "CatPublic", "CatSecret", "CatStale"],
        )
        self.assertEqual(self.cache.category_calls, [{1, 3}, None])

    def test_tags_and_authors_listing_do_not_leak_private_names(self):
        tags = self.provider.handle_tags("/标签", self.alice_env, ["标签"])
        self.assertEqual(sorted(c.title for c in tags.fixed_children), ["aliceonly", "shared"])
        authors = self.provider.handle_authors("/作者", self.alice_env, ["作者"])
        self.assertEqual(sorted(c.title for c in authors.fixed_children), ["Alice", "Carol"])

        unknown = {"wsgidav.auth.user_name": "nobody", "wsgidav.provider": self.provider}
        tags_unknown = self.provider.handle_tags("/标签", unknown, ["标签"])
        self.assertEqual([c.title for c in tags_unknown.fixed_children], ["shared"])
        authors_unknown = self.provider.handle_authors("/作者", unknown, ["作者"])
        self.assertEqual([c.title for c in authors_unknown.fixed_children], ["Alice"])

        admin_tags = self.provider.handle_tags("/标签", self.admin_env, ["标签"])
        self.assertEqual(
            sorted(c.title for c in admin_tags.fixed_children),
            ["aliceonly", "secret", "shared", "staleonly"],
        )

    def test_listing_category_failure_fails_closed(self):
        self.cache.fail_categories = True
        tags = self.provider.handle_tags("/标签", self.alice_env, ["标签"])
        self.assertEqual(tags.fixed_children, [])
        authors = self.provider.handle_authors("/作者", self.alice_env, ["作者"])
        self.assertEqual(authors.fixed_children, [])
        cat = self.provider.handle_category("/分类", self.alice_env, ["分类"])
        self.assertEqual(cat.fixed_children, [])


if __name__ == "__main__":
    unittest.main()
