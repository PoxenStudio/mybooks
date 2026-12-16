#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

from webserver import mybooks_flags
from webserver.constants import CALIBRE_COLUMN_MYBOOKS_FLAG


class FakeCache:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.writes = []

    def field_for(self, column, book_id):
        return self.values.get((column, book_id))

    def set_field(self, column, values):
        self.writes.append((column, dict(values)))
        for book_id, value in values.items():
            self.values[(column, book_id)] = value


def test_set_ai_analyzed_toggles_bit_zero():
    cache = FakeCache()
    assert mybooks_flags.set_ai_analyzed(cache, 7)
    assert mybooks_flags.is_ai_analyzed(cache, 7)
    assert cache.values[(CALIBRE_COLUMN_MYBOOKS_FLAG, 7)] == 1
    assert mybooks_flags.set_ai_analyzed(cache, 7, False)
    assert not mybooks_flags.is_ai_analyzed(cache, 7)
    assert cache.values[(CALIBRE_COLUMN_MYBOOKS_FLAG, 7)] == 0


def test_set_flag_keeps_other_bits():
    cache = FakeCache({(CALIBRE_COLUMN_MYBOOKS_FLAG, 3): 0b10})
    assert mybooks_flags.set_ai_analyzed(cache, 3)
    assert cache.values[(CALIBRE_COLUMN_MYBOOKS_FLAG, 3)] == 0b11
    assert mybooks_flags.set_ai_analyzed(cache, 3, False)
    assert cache.values[(CALIBRE_COLUMN_MYBOOKS_FLAG, 3)] == 0b10


def test_set_flag_skips_write_when_unchanged():
    cache = FakeCache()
    assert mybooks_flags.set_ai_analyzed(cache, 5, False)
    assert cache.writes == []


def test_set_flag_swallows_cache_errors():
    class BrokenCache:
        def field_for(self, column, book_id):
            raise RuntimeError("boom")

        def set_field(self, column, values):
            raise RuntimeError("boom")

    assert not mybooks_flags.set_ai_analyzed(BrokenCache(), 9)
    assert not mybooks_flags.is_ai_analyzed(BrokenCache(), 9)


def test_is_ai_analyzed_value_parses_raw_flags():
    assert not mybooks_flags.is_ai_analyzed_value(None)
    assert not mybooks_flags.is_ai_analyzed_value("")
    assert not mybooks_flags.is_ai_analyzed_value("bogus")
    assert not mybooks_flags.is_ai_analyzed_value(0b10)
    assert mybooks_flags.is_ai_analyzed_value(1)
    assert mybooks_flags.is_ai_analyzed_value("3")


def test_formatter_exposes_ai_enabled_from_flag_value():
    from webserver.base.formatter import SimpleBookFormatter

    book = {
        "id": 1,
        "title": "测试书",
        "authors": [],
        "tags": [],
        "rating": 0,
        "series_index": None,
        CALIBRE_COLUMN_MYBOOKS_FLAG: 1,
    }
    assert SimpleBookFormatter(book, "").format()["ai_enabled"] is True
    book.pop(CALIBRE_COLUMN_MYBOOKS_FLAG)
    assert SimpleBookFormatter(book, "").format()["ai_enabled"] is False
