# -*- coding: utf-8 -*-
"""calibre.library.caches：SortKey / SortKeyGenerator（mybooks base.py 直接子类化）。

语义逆向自 WSL 7.6 探针（真值，勿凭直觉改）：
- SortKeyGenerator.__init__(fields, fm, db, db_prefs)；fields=[(field, order)]
  order=True→orders+1（降序翻转）、False→orders-1（升序直比）
- itervals(record) 按每字段的 rec_index 索引 record（OPDS 传的是 data.iterall()
  行元组；字段名键的 dict 会按 rec_index 撞 colnum 键——真 calibre 同病）
- text 值 → sort_key bytes（None→b''）；datetime None→101 年哨兵；rating/int 原样
- series 字段产出 (series, series_index) 复合元组
"""
import datetime
from threading import RLock

from ..utils.icu import sort_key

UNDEFINED_DATE = datetime.datetime(101, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)

_DATETIME_DATATYPES = {"datetime"}
_RAW_DATATYPES = {"int", "float", "rating", "bool"}
_COMPOSITE = {"series"}


class SortKey:

    __slots__ = ("orders", "values")

    def __init__(self, orders, values):
        self.orders = orders
        self.values = values

    def compare_to_other(self, other):
        for i, order in enumerate(self.orders):
            a = self.values[i] if i < len(self.values) else None
            b = other.values[i] if i < len(other.values) else None
            ans = _cmp(a, b)
            if ans == 0:
                continue
            return -ans if order == 1 else ans
        return 0

    def __lt__(self, other):
        return self.compare_to_other(other) < 0

    def __gt__(self, other):
        return self.compare_to_other(other) > 0

    def __eq__(self, other):
        try:
            return self.compare_to_other(other) == 0
        except Exception:
            return NotImplemented


def _cmp(a, b):
    # None 视为最小（真 calibre 7.6 在 None/int 混合时会 TypeError；
    # shim 侧选择容错——登记为已知差异，不改 mybooks 行为面）
    if a is None and b is None:
        return 0
    if a is None:
        return -1
    if b is None:
        return 1
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        a = tuple(a) if isinstance(a, (tuple, list)) else a
        b = tuple(b) if isinstance(b, (tuple, list)) else b
        a = (a,) if not isinstance(a, tuple) else a
        b = (b,) if not isinstance(b, tuple) else b
    try:
        return (a > b) - (a < b)
    except TypeError:
        return _cmp(str(a), str(b))


class SortKeyGenerator:

    def __init__(self, fields, fm, db, db_prefs):
        self.fields = list(fields or [])
        self.fm = fm
        self.db = db
        self.db_prefs = db_prefs
        self.orders = [1 if bool(order) else -1 for _, order in self.fields]
        self._specs = []
        for field, _order in self.fields:
            meta = fm[field] if field in fm else None
            rec = meta["rec_index"] if meta else None
            dtype = meta["datatype"] if meta else "text"
            self._specs.append((field, rec, dtype))

    def itervals(self, record):
        for field, rec, dtype in self._specs:
            if field in _COMPOSITE:
                yield self._series_value(record)
                continue
            if rec is None:
                yield None
                continue
            try:
                value = record[rec]
            except (KeyError, IndexError):
                # 真行为：dict 缺键直接 KeyError（mybooks 侧对自定义列排序
                # 在真 calibre 上同样炸——保持一致）
                raise
            if dtype in _DATETIME_DATATYPES:
                yield self._dt_value(value)
            elif dtype in _RAW_DATATYPES:
                yield value
            else:
                yield sort_key(value)

    def __call__(self, record):
        return SortKey(self.orders, tuple(self.itervals(record)))

    @staticmethod
    def _dt_value(value):
        if value is None:
            return UNDEFINED_DATE
        if isinstance(value, datetime.datetime):
            dt = value
        else:
            s = str(value).strip()
            try:
                dt = datetime.datetime.fromisoformat(s.replace(" ", "T", 1))
            except ValueError:
                return UNDEFINED_DATE
        # 真值：calibre 排序值按秒截断（同秒入库的书并列，稳定序回退到行序）
        return dt.replace(microsecond=0)

    def _series_value(self, record):
        meta = self.fm["series"]
        try:
            name = record[meta["rec_index"]]
        except (KeyError, IndexError):
            name = None
        if not name:
            return ("", 1)
        idx_meta = self.fm["series_index"]
        try:
            idx = record[idx_meta["rec_index"]]
        except (KeyError, IndexError):
            idx = 1
        return (name, idx or 1)


class CacheLock:
    """兼容占位：mybooks 未直接引用，防外部 import 报错。"""

    def __init__(self):
        self._lock = RLock()

    def __enter__(self):
        self._lock.acquire()
        return self

    def __exit__(self, *a):
        self._lock.release()
