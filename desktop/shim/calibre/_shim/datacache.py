# -*- coding: utf-8 -*-
"""calibre.data（ResultCache）读路径等价物。

真值语义（WSL 7.6）：
- iterall() 产出定长行元组（索引=FIELD_MAP rec_index）
- sanitize_sort_field_name：title→sort、authors→author_sort，其余原样返回
- books_added(tuple)：缓存失效钩子（admin 垃圾桶恢复用；shim 侧刷新行缓存）
"""
import threading

from .channel import get_channel


_SORT_ALIASES = {"title": "sort", "authors": "author_sort", "author": "author_sort"}


class DataCache:

    def __init__(self, channel):
        self._ch = channel
        self._rows = None
        self._rows_lock = threading.Lock()
        self._mtime = -1.0
        self._write_seq = -1

    # ---- 行缓存 ----

    def _ensure_rows(self):
        mtime = self._ch.db_mtime()
        seq = self._ch.write_seq
        if (self._rows is None or mtime != self._mtime
                or seq != self._write_seq):
            with self._rows_lock:
                mtime = self._ch.db_mtime()
                seq = self._ch.write_seq
                if (self._rows is None or mtime != self._mtime
                        or seq != self._write_seq):
                    self._rows = self._ch.build_rows()
                    self._mtime = mtime
                    self._write_seq = seq

    def invalidate(self):
        self._rows = None

    def iterall(self):
        self._ensure_rows()
        for row in self._rows:
            yield row

    def iterall_extra(self):
        yield from self.iterall()

    def row_for(self, book_id):
        fmap = self._ch.field_map()
        idx = fmap["id"]
        self._ensure_rows()
        for row in self._rows:
            if row[idx] == book_id:
                return row
        return None

    def books_added(self, ids):
        self.invalidate()

    def books_deleted(self, ids):
        self.invalidate()

    def _format_names(self):
        """{book: {FMT: name}}（gdad 批量用，按 mtime/write_seq 缓存）。"""
        self._ensure_rows()
        key = (self._mtime, self._write_seq)
        if getattr(self, "_fmt_key", None) != key:
            out = {}
            for book, fmt, name in self._ch.sql(
                    "SELECT book, format, name FROM data ORDER BY id"):
                out.setdefault(book, {})[fmt] = name
            self._fmt_names = out
            self._fmt_key = key
        return self._fmt_names

    # ---- 排序字段名 ----

    def sanitize_sort_field_name(self, field):
        return _SORT_ALIASES.get(field, field)

    # ---- 供 shim 内部使用 ----

    def _book_paths(self):
        return {bid: path for bid, path in self._ch.sql(
            "SELECT id, path FROM books")}
