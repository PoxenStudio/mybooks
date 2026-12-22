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
