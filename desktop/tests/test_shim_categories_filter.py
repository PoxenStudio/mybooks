# -*- coding: utf-8 -*-
"""shim get_categories(book_ids=...) 按可见书过滤的离线回归。"""

import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre._shim.categories import get_categories  # noqa: E402
from calibre._shim.fieldmeta import FieldMetadata  # noqa: E402


_CATS_META = {
    "#comp": {
        "is_custom": True,
        "colnum": 1,
        "datatype": "composite",
        "rec_index": 22,
        "label": "comp",
        "is_category": False,
        "is_multiple": {"cache_to_list": ",", "ui_to_list": ",", "list_to_ui": ", "},
        "display": {"make_category": True},
    },
}


class _Channel:
    def sql(self, query, args=()):
        return []

    def composite_values(self, names, book_ids=None):
        return {"#comp": {1: "jia, yi", 2: "yi"}}


def test_get_categories_filters_books_and_counts():
    cats = get_categories(_Channel(), FieldMetadata(_CATS_META), book_ids={2})
    entries = cats["#comp"]
    assert [(e.name, e.count, e.id_set) for e in entries] == [("yi", 1, {2})]

    all_cats = get_categories(_Channel(), FieldMetadata(_CATS_META))
    assert [(e.name, e.count) for e in all_cats["#comp"]] == [
        ("jia", 1),
        ("yi", 2),
    ]

    empty = get_categories(_Channel(), FieldMetadata(_CATS_META), book_ids=set())
    assert empty["#comp"] == []


class _RatingAuthorChannel:
    def sql(self, query, args=()):
        if "FROM authors t" in query:
            return [(1, "Alice", "Alice", 2)]
        if "AVG(r.rating)" in query:
            return [(1, 3.0)]
        if "l.author, l.book, r.rating" in query:
            return [(1, 1, 8), (1, 2, 4)]
        if "SELECT author, book FROM books_authors_link" in query:
            return [(1, 1), (1, 2)]
        if "FROM ratings r" in query:
            return [(11, 8, 1), (12, 9, 1)]
        if "SELECT book FROM books_ratings_link WHERE rating=?" in query:
            return {11: [(1,)], 12: [(2,)]}[args[0]]
        return []

    def composite_values(self, names, book_ids=None):
        return {}


def test_rating_and_author_avg_filter_by_visible_books():
    fm = FieldMetadata({})
    full = get_categories(_RatingAuthorChannel(), fm)
    assert [
        (e.name, e.id, e.count, e.id_set) for e in full["rating"]
    ] == [("\u2605" * 4, 11, 2, {1, 2})]
    author = full["authors"][0]
    assert (author.name, author.count, author.id_set) == ("Alice", 2, {1, 2})
    assert author.avg_rating == 3.0

    filtered = get_categories(_RatingAuthorChannel(), fm, book_ids={2})
    assert [
        (e.name, e.id, e.count, e.id_set) for e in filtered["rating"]
    ] == [("\u2605" * 4, 12, 1, {2})]
    author = filtered["authors"][0]
    assert (author.name, author.count, author.id_set) == ("Alice", 1, {2})
    assert author.avg_rating == 2.0
