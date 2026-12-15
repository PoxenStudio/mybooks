# -*- coding: utf-8 -*-
"""shim 单测（离线，不需要 calibre 安装）。

A 区纯函数 + SortKey/SortKeyGenerator 语义 + 门面行为。
涉及真实 calibre-server 的冒烟见 test_shim_smoke.py（有夹具库才跑）。
"""
import datetime
import http.client
import io
import json
import os
import sqlite3
import sys
import threading
import urllib.error

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre.ebooks.metadata import authors_to_string, check_isbn, fmt_sidx  # noqa: E402
from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402
from calibre.library.comments import comments_to_html  # noqa: E402
from calibre.utils.date import as_utc, fromtimestamp, now, utcnow  # noqa: E402
from calibre.utils.filenames import ascii_filename, ascii_text  # noqa: E402
from calibre.utils.icu import sort_key  # noqa: E402
from calibre.utils.localization import get_udc, lang_as_iso639_1  # noqa: E402
from calibre.utils.xmlparse import prepare_string_for_xml  # noqa: E402
from calibre._shim.channel import (  # noqa: E402
    Channel, ChannelError, TAIL_FIELD_NAMES, calibre_exe, find_calibre_bin,
)
from calibre._shim.fieldmeta import FieldMetadata  # noqa: E402


# ---------- A 区纯函数 ----------

def test_fmt_sidx():
    assert fmt_sidx(1.0) == "1"
    assert fmt_sidx(3.5) == "3.50"
    assert fmt_sidx(None) == "1"  # 真值：None → '1'


def test_check_isbn():
    # 9787532746323 = 到灯塔去的 ISBN（真实有效）
    assert check_isbn("9787532746323") == "9787532746323"
    assert check_isbn("978-7-5327-4632-3") == "9787532746323"
    assert check_isbn("9787532746324") is None  # 校验位错
    assert check_isbn("") is None
    assert check_isbn(None) is None


def test_authors_to_string():
    assert authors_to_string(["甲", "乙"]) == "甲 & 乙"
    assert authors_to_string("甲") == "甲"
    assert authors_to_string([]) == ""
    assert authors_to_string(["A&B", "C"]) == "A&&B & C"


def test_prepare_string_for_xml():
    assert prepare_string_for_xml('a<b>&"c"') == "a&lt;b&gt;&amp;\"c\""
    assert prepare_string_for_xml('a"b', attribute=True) == 'a&quot;b'
    assert prepare_string_for_xml("a\x00b") == "ab"


def test_ascii_filename():
    assert ascii_filename("普通文件名") is not None  # 非 ASCII 折叠不抛错
    assert "/" not in ascii_filename("a/b\\c:d")
    assert ascii_filename("plain") == "plain"


def test_sort_key_basic():
    assert sort_key(None) == b""
    assert sort_key("abc") == b"abc"
    assert sort_key("ABC") == sort_key("abc")  # casefold
    assert isinstance(sort_key("到灯塔去"), bytes)


def test_date_utils():
    u = utcnow()
    assert u.tzinfo is not None
    assert now().tzinfo is not None
    ts = fromtimestamp(0)
    assert ts.utcoffset().total_seconds() == 0
    dt = as_utc(datetime.datetime(2020, 1, 2, 3, 4, 5))
    assert dt.year == 2020 and dt.tzinfo is not None


def test_lang_as_iso639_1():
    assert lang_as_iso639_1("zho") == "zh"
    assert lang_as_iso639_1("rus") == "ru"
    assert lang_as_iso639_1("en") == "en"
    assert lang_as_iso639_1("xx") == "xx"
    assert lang_as_iso639_1(None) is None


def test_get_udc():
    udc = get_udc()
    # 真值：decode(str/bytes) 都返回 ICU Any-Latin 转写（mybooks ascii_text 依赖）
    assert udc.decode("中文".encode("utf-8")) == "Zhong Wen "
    assert udc.decode("中文") == "Zhong Wen "


def test_comments_to_html():
    text = "第一段\n第二行\n\n第二段"
    html = comments_to_html(text)
    assert '<p class="description">第一段<br />第二行</p>' in html
    assert '<p class="description">第二段</p>' in html
    already = "<p>已有<b>HTML</b></p>"
    assert comments_to_html(already) == already  # 已是 HTML 原样透传
    assert comments_to_html("") == "<p></p>"
    assert comments_to_html("a & b") == '<p class="description">a &amp; b</p>'


def test_metadata_pojo():
    mi = Metadata("书名", ["作者"])
    assert mi.title == "书名"
    assert mi.authors == ["作者"]
    assert mi.publisher is None  # 宽容 __getattr__
    mi.rating = 8
    assert mi.rating == 8
    assert "书名" in str(mi)


# ---------- SortKey / SortKeyGenerator 语义（真值逆向） ----------

from calibre.library.caches import SortKey, SortKeyGenerator  # noqa: E402


class _FM(dict):
    def sortable_field_keys(self):
        return sorted(self)


@pytest.fixture
def fm():
    return _FM({
        "id": {"rec_index": 0, "datatype": "int"},
        "title": {"rec_index": 1, "datatype": "text"},
        "timestamp": {"rec_index": 3, "datatype": "datetime"},
        "rating": {"rec_index": 5, "datatype": "rating"},
        "series": {"rec_index": 8, "datatype": "text"},
        "series_index": {"rec_index": 10, "datatype": "float"},
    })


def _row(vals):
    row = [None] * 35
    row[0], row[1], row[3], row[5], row[8], row[10] = vals
    return row


def test_sort_key_generator_orders(fm):
    g_asc = SortKeyGenerator([("title", False)], fm, None, {})
    assert g_asc.orders == [-1]
    g_desc = SortKeyGenerator([("rating", True)], fm, None, {})
    assert g_desc.orders == [1]


def test_sort_key_generator_itervals(fm):
    g = SortKeyGenerator([("title", False)], fm, None, {})
    vals = tuple(g.itervals(_row((1, "书名", None, None, None, None))))
    assert vals == (sort_key("书名"),)  # text → icu bytes


def test_datetime_sentinel(fm):
    g = SortKeyGenerator([("timestamp", True)], fm, None, {})
    vals = tuple(g.itervals(_row((1, "t", None, None, None, None))))
    assert vals[0].year == 101  # UNDEFINED_DATE 哨兵
    dt = datetime.datetime(2020, 1, 1, 12, 30, 45,
                           tzinfo=datetime.timezone.utc)
    vals2 = tuple(g.itervals(_row((1, "t", "2020-01-01 12:30:45+00:00",
                                   None, None, None))))
    assert vals2[0] == dt.replace(microsecond=0)  # 秒级截断


def test_series_composite(fm):
    g = SortKeyGenerator([("series", False)], fm, None, {})
    no_series = tuple(g.itervals(_row((1, "t", None, None, None, None))))
    assert no_series == (("", 1),)
    has = tuple(g.itervals(_row((1, "t", None, None, "丛书", 2.0))))
    assert has == (("丛书", 2.0),)


def test_sort_key_compare_ties_stable(fm):
    """同秒并列 + 稳定序：真值场景（同秒入库的书按行序回退）。"""
    g = SortKeyGenerator([("timestamp", True)], fm, None, {})
    rows = [
        _row((1, "a", "2020-01-01 00:00:01+00:00", None, None, None)),
        _row((2, "b", "2020-01-01 00:00:01+00:00", None, None, None)),
        _row((3, "c", "2020-01-01 00:00:00+00:00", None, None, None)),
    ]
    out = sorted(rows, key=g)
    assert [r[0] for r in out] == [1, 2, 3]  # 同秒 1,2 稳定保持行序，00:00:00 在后


def test_sort_key_compare_desc_ties():
    """orders=+1 翻转 + 相等返回 0（稳定）。"""
    a = SortKey([1], (3,))
    b = SortKey([1], (7,))
    c = SortKey([1], (3,))
    assert b < a  # 降序：大值在前
    assert not (a < c) and not (c < a)  # 相等


# ---------- 字段布局回退 / 多值列 / ajax 分页（离线桩） ----------

class _FakeChannel(Channel):
    """离线桩：不碰文件系统 / calibre，只提供布局计算所需的 sql / prefs。"""

    def __init__(self, prefs=None, columns=(), has_pages=False):
        # 故意不调用 super().__init__：避免 calibre bin 探测与目录副作用
        self._prefs = dict(prefs) if prefs is not None else None
        # [(id, label, name, datatype, is_multiple, display-json, editable)]
        self._columns = list(columns)
        self._has_pages = has_pages
        self._db_labels_cache = None
        self._custom_cols = None
        self._custom_cols_key = None

    def field_meta_all(self):
        return dict(self._prefs or {})

    def db_mtime(self):
        return 1.0

    def sql(self, query, args=()):
        if query.startswith("SELECT label, id, datatype FROM custom_columns"):
            return [(col[1], col[0], col[3]) for col in self._columns]
        if query.startswith("SELECT label FROM custom_columns"):
            return [(col[1],) for col in self._columns]
        if "FROM custom_columns" in query:
            return list(self._columns)
        if "sqlite_master" in query:
            return []
        raise AssertionError("unexpected SQL: %s" % query)


def _ten_columns_with_series():
    cols = [(i + 1, "a%d" % i, "A%d" % i, "text", 0, "{}", 1)
            for i in range(9)]
    cols.append((10, "myseries", "My Series", "series", 0, "{}", 1))
    return cols


def test_field_map_fallback_dynamic_tail():
    """P1-1：无 prefs 时尾部 4 槽必须动态跟在自定义列之后（不能固定 31-34）。"""
    ch = _FakeChannel(columns=_ten_columns_with_series())
    fm = ch.custom_field_meta()
    fmap = ch.field_map()
    # 10 列：22..31，myseries_index=32；尾部 = 33..36
    assert fmap[1] == 22
    assert fmap[10] == 31
    assert fmap["10_index"] == fm["#myseries_index"]["rec_index"] == 32
    tails = {name: fmap[name] for name in TAIL_FIELD_NAMES}
    assert tails == {"ondevice": 33, "marked": 34,
                     "series_sort": 35, "in_tag_browser": 36}
    custom_recs = {m["rec_index"] for m in fm.values()}
    assert not (custom_recs & set(tails.values()))
    assert max(tails.values()) == max(custom_recs) + 4
    # FieldMetadata 尾部同样来自动态布局（不是 _std_fm_gen 的 31-34）
    meta = FieldMetadata(ch.effective_field_meta())
    assert [meta[n]["rec_index"] for n in TAIL_FIELD_NAMES] == [33, 34, 35, 36]
    assert meta["#myseries_index"]["rec_index"] == 32


def test_stale_prefs_falls_back_to_custom_columns():
    """P1-1 要求 4：prefs 与 custom_columns 不一致时整体弃用 prefs 布局。"""
    stale = {
        "id": {"rec_index": 0, "is_custom": False},
        "#old": {"rec_index": 22, "is_custom": True, "colnum": 99,
                 "datatype": "text", "is_multiple": {}},
        "ondevice": {"rec_index": 23, "is_custom": False},
    }
    ch = _FakeChannel(prefs=stale, columns=_ten_columns_with_series())
    assert not ch._prefs_layout_valid(stale)
    fm = ch.custom_field_meta()
    assert "#old" not in fm and "#myseries" in fm
    fmap = ch.field_map()
    assert 99 not in fmap  # 过期布局的 colnum 不得混入
    assert fmap["10_index"] == fm["#myseries_index"]["rec_index"]
    custom_recs = {m["rec_index"] for m in fm.values()}
    assert fmap["ondevice"] == max(custom_recs) + 1
    assert fmap["in_tag_browser"] == max(custom_recs) + 4


def test_stale_prefs_same_label_diff_colnum_falls_back():
    """同 label 但 colnum 不同（DB 列重建）也是 stale prefs，必须回退。"""
    stale = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 22, "is_custom": True, "colnum": 2,
                "datatype": "text", "is_multiple": {}},
    }
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    ch = _FakeChannel(prefs=stale, columns=cols)
    assert not ch._prefs_layout_valid(stale)
    fm = ch.custom_field_meta()
    assert fm["#a0"]["colnum"] == 1
    fmap = ch.field_map()
    assert 2 not in fmap
    assert fmap[1] == 22


def test_stale_prefs_same_colnum_diff_datatype_falls_back():
    """同 label/colnum 但 datatype 不同也是 stale prefs，必须回退。"""
    stale = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 22, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    cols = [(1, "a0", "A0", "int", 0, "{}", 1)]
    ch = _FakeChannel(prefs=stale, columns=cols)
    assert not ch._prefs_layout_valid(stale)
    assert ch.custom_field_meta()["#a0"]["datatype"] == "int"


def test_valid_prefs_layout_used_verbatim():
    """prefs 正常路径行为不变：rec_index 原样采用（含随意尾部槽位）。"""
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 22, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
        "ondevice": {"rec_index": 99, "is_custom": False},
    }
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    ch = _FakeChannel(prefs=prefs, columns=cols)
    assert ch._prefs_layout_valid(prefs)
    fmap = ch.field_map()
    assert fmap[1] == 22
    assert fmap["ondevice"] == 99
    assert ch.effective_field_meta() is not None
    assert ch.effective_field_meta()["ondevice"]["rec_index"] == 99


def test_valid_prefs_missing_tail_is_patched():
    """P2-4：prefs 有效但缺尾部 4 槽 → 用动态回退布局补齐，不与自定义列撞槽。"""
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 22, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    ch = _FakeChannel(prefs=prefs, columns=cols)
    fm = FieldMetadata(ch.effective_field_meta())
    tails = [fm[name]["rec_index"] for name in TAIL_FIELD_NAMES]
    assert tails == [23, 24, 25, 26]  # 自定义列 22 之后连续 4 槽
    fmap = ch.field_map()
    assert [fmap[name] for name in TAIL_FIELD_NAMES] == tails
    assert fmap[1] == 22


def test_valid_prefs_tail_conflict_replaced():
    """P2-4：prefs 尾部 rec 与自定义列撞槽 → 尾部整体后移（不覆盖列值）。"""
    cols = [(i + 1, "a%d" % i, "A%d" % i, "text", 0, "{}", 1)
            for i in range(10)]
    prefs = {"id": {"rec_index": 0, "is_custom": False}}
    for i, col in enumerate(cols):
        prefs["#a%d" % i] = {"rec_index": 22 + i, "is_custom": True,
                             "colnum": col[0], "datatype": "text",
                             "is_multiple": {}}
    # 自定义列占 22..31；prefs 尾部却写 31..34（31 撞槽）
    prefs["ondevice"] = {"rec_index": 31, "is_custom": False}
    prefs["marked"] = {"rec_index": 32, "is_custom": False}
    prefs["series_sort"] = {"rec_index": 33, "is_custom": False}
    prefs["in_tag_browser"] = {"rec_index": 34, "is_custom": False}
    ch = _FakeChannel(prefs=prefs, columns=cols)
    assert ch._prefs_layout_valid(prefs)
    fm = FieldMetadata(ch.effective_field_meta())
    tails = {name: fm[name]["rec_index"] for name in TAIL_FIELD_NAMES}
    custom_recs = {prefs["#a%d" % i]["rec_index"] for i in range(10)}
    assert not (custom_recs & set(tails.values()))
    assert sorted(tails.values()) == [32, 33, 34, 35]
    fmap = ch.field_map()
    assert [fmap[name] for name in TAIL_FIELD_NAMES] == \
        [tails[name] for name in TAIL_FIELD_NAMES]


def test_valid_prefs_duplicate_tail_recs_replaced():
    """四个尾部都存在但 rec 相同（无逐项修补触发）→ 全部换成连续尾槽。"""
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 22, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    for name in TAIL_FIELD_NAMES:
        prefs[name] = {"rec_index": 30, "is_custom": False}
    ch = _FakeChannel(prefs=prefs, columns=cols)
    assert ch._prefs_layout_valid(prefs)
    fm = FieldMetadata(ch.effective_field_meta())
    tails = [fm[name]["rec_index"] for name in TAIL_FIELD_NAMES]
    assert tails == [23, 24, 25, 26]
    assert len(set(tails)) == 4
    fmap = ch.field_map()
    assert [fmap[name] for name in TAIL_FIELD_NAMES] == tails
    assert fmap[1] == 22


def test_patch_prefs_tail_avoids_high_prefs_custom_rec():
    """P1-2：prefs 自定义列 rec=23（DB 回退重建为 22），tail 缺失/重复/冲突
    都不能占用 23，应从 occupied 之后（24..27）选 4 个连续槽。"""
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    base = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 23, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    variants = {
        "missing": {},
        "duplicate": {n: {"rec_index": 30, "is_custom": False}
                      for n in TAIL_FIELD_NAMES},
        "conflict": {
            "ondevice": {"rec_index": 23, "is_custom": False},
            "marked": {"rec_index": 24, "is_custom": False},
            "series_sort": {"rec_index": 25, "is_custom": False},
            "in_tag_browser": {"rec_index": 26, "is_custom": False},
        },
    }
    for kind, tails in variants.items():
        prefs = dict(base)
        prefs.update(tails)
        ch = _FakeChannel(prefs=prefs, columns=cols)
        assert ch._prefs_layout_valid(prefs), kind
        full, used = ch._prefs_layout()
        assert used, kind
        assert full["#a0"]["rec_index"] == 23, kind
        recs = [full[n]["rec_index"] for n in TAIL_FIELD_NAMES]
        assert len(set(recs)) == 4, kind
        assert 23 not in recs, kind
        assert sorted(recs) == [24, 25, 26, 27], kind
        fm = FieldMetadata(ch.effective_field_meta())
        assert [fm[n]["rec_index"] for n in TAIL_FIELD_NAMES] == recs
        fmap = ch.field_map()
        assert [fmap[n] for n in TAIL_FIELD_NAMES] == recs


def test_patch_prefs_tail_occupied_includes_standard_and_pages():
    """occupied 必须含标准字段/pages rec，tail 从最大非尾槽之后选。"""
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "pages": {"rec_index": 22, "is_custom": False, "kind": "field",
                  "datatype": "int", "is_multiple": {}},
        "#a0": {"rec_index": 23, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
        "languages": {"rec_index": 40, "is_custom": False},
    }
    ch = _FakeChannel(prefs=prefs, columns=cols, has_pages=True)
    full, used = ch._prefs_layout()
    assert used
    recs = [full[n]["rec_index"] for n in TAIL_FIELD_NAMES]
    assert len(set(recs)) == 4
    assert all(r > 40 for r in recs)
    assert not (set(recs) & {22, 23, 40})


def test_valid_prefs_missing_pages_added_rec22():
    """prefs 有效但缺 pages → 补标准 pages 元数据（rec 22）并进入 field_map。"""
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 23, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    ch = _FakeChannel(prefs=prefs, columns=cols, has_pages=True)
    full, used_prefs = ch._prefs_layout()
    assert used_prefs
    p = full["pages"]
    assert p["rec_index"] == 22
    assert p["kind"] == "field"
    assert p["datatype"] == "int"
    assert p["is_custom"] is False
    assert p["is_category"] is False
    assert p["is_editable"] is False
    assert p["is_multiple"] == {}
    assert p["label"] == "pages" and p["name"] == "Pages"
    assert p["table"] == "books_pages_link" and p["column"] == "value"
    assert p["display"] == {} and p["is_csp"] is False
    assert p["search_terms"] == ["pages"]
    fm = FieldMetadata(ch.effective_field_meta())
    assert fm["pages"]["rec_index"] == 22
    fmap = ch.field_map()
    assert fmap["pages"] == 22
    assert fmap[1] == 23


def test_valid_prefs_missing_pages_rec22_taken_by_custom():
    """rec 22 已被自定义列占用时 pages 用不冲突的空槽，不覆盖自定义列。"""
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "#a0": {"rec_index": 22, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    ch = _FakeChannel(prefs=prefs, columns=cols, has_pages=True)
    full, used_prefs = ch._prefs_layout()
    assert used_prefs
    pages_rec = full["pages"]["rec_index"]
    assert pages_rec != 22
    custom_recs = {full["#a0"]["rec_index"]}
    tail_recs = {full[n]["rec_index"] for n in TAIL_FIELD_NAMES}
    assert pages_rec not in custom_recs
    assert pages_rec not in tail_recs
    fm = FieldMetadata(ch.effective_field_meta())
    assert fm["pages"]["rec_index"] == pages_rec
    fmap = ch.field_map()
    assert fmap["pages"] == pages_rec
    assert fmap[1] == 22


def test_field_for_multi_value_keeps_pipe_in_values():
    """M1：多值自定义列 field_for/all_field_for 直接读链接表值（不回拆行内串）。

    真值：链接表值 `['a|b', 'c']` 的 field_for → ('a|b', 'c')；行内是
    "a|b|c"，从行串回拆会变 ('a','b','c')（错误）。
    """
    class _Ch:
        write_seq = 0

        def __init__(self):
            self.calls = []

        def db_mtime(self):
            return 1.0

        def field_map(self):
            return {"id": 0}

        def build_rows(self):
            row = [None] * 23
            row[0], row[22] = 1, "a|b|c"
            return [row]

        def _custom_col_values(self, colnum):
            self.calls.append(int(colnum))
            return {1: ["a|b", "c"]}

    ch = _Ch()
    cache = _make_cache(ch)
    cache._fm = FieldMetadata({
        "#mult": {"is_custom": True, "colnum": 7, "datatype": "text",
                  "rec_index": 22, "label": "mult",
                  "is_multiple": {"cache_to_list": "|", "ui_to_list": ",",
                                  "list_to_ui": ", "}},
    })
    assert cache.field_for("#mult", 1) == ("a|b", "c")
    assert cache.all_field_for("#mult") == {1: ("a|b", "c")}
    assert ch.calls.count(7) == 2
    # 无值 → 空 tuple
    ch2 = _Ch()
    ch2._custom_col_values = lambda colnum: {}
    cache2 = _make_cache(ch2)
    cache2._fm = cache._fm
    cache2._rows = [[1] + [None] * 22]
    cache2._rows_mtime, cache2._rows_seq = 1.0, 0
    assert cache2.field_for("#mult", 1) == ()


def test_pages_field_from_prefs():
    """P2-11：calibre 9.x 的 pages 标准字段进入 FieldMetadata/field_map。"""
    prefs = {
        "id": {"rec_index": 0, "is_custom": False},
        "pages": {"rec_index": 22, "is_custom": False, "kind": "field",
                  "datatype": "int", "is_multiple": {}},
        "#a0": {"rec_index": 23, "is_custom": True, "colnum": 1,
                "datatype": "text", "is_multiple": {}},
    }
    cols = [(1, "a0", "A0", "text", 0, "{}", 1)]
    ch = _FakeChannel(prefs=prefs, columns=cols, has_pages=True)
    fm = FieldMetadata(ch.effective_field_meta())
    assert "pages" in fm and fm["pages"]["rec_index"] == 22
    assert ch.field_map()["pages"] == 22
    # FieldMetadata.get('pages') 不 KeyError（field_for 的守卫依赖它）
    assert fm.get("pages") is not None
    # 无 prefs（9.x 升级库）时回退布局同样收录 pages
    ch2 = _FakeChannel(prefs=None, columns=[], has_pages=True)
    fm2 = FieldMetadata(ch2.effective_field_meta())
    assert "pages" in fm2 and fm2["pages"]["rec_index"] == 22
    assert ch2.field_map()["pages"] == 22
    # pages 占 22 → 首个自定义列从 23 开始，尾部从 27 开始
    fmap2 = ch2.field_map()
    assert [fmap2[n] for n in TAIL_FIELD_NAMES] == [23, 24, 25, 26]


def test_custom_col_values_scalar_and_list_shapes():
    """M6：多值列返回 {book: [values]}，单值列返回 {book: value}（不分配 list）。"""
    ch = object.__new__(Channel)
    ch.write_seq = 0
    ch.db_mtime = lambda: 1.0
    ch._custom_cols = {
        "single": {"colnum": 5, "datatype": "int", "is_multiple": False,
                   "normalized": False},
        "multi": {"colnum": 6, "datatype": "text", "is_multiple": True,
                  "normalized": True},
    }
    ch._custom_cols_key = 1.0
    sql_calls = []

    def sql(query, args=()):
        sql_calls.append(query)
        if query.startswith("PRAGMA table_info(custom_column_5)"):
            return [(0, "id"), (1, "book"), (2, "value")]
        if query.startswith("SELECT book, value FROM custom_column_5"):
            return [(1, 7), (2, 8)]
        if query.startswith("PRAGMA table_info(custom_column_6)"):
            return [(0, "id"), (1, "value")]
        if query.startswith("PRAGMA table_info(books_custom_column_6_link)"):
            return [(0, "id"), (1, "book"), (2, "value"), (3, "extra")]
        if "books_custom_column_6_link" in query:
            return [(1, "a|b", None), (1, "c", None), (2, "x", 3.5)]
        return []

    ch.sql = sql
    assert Channel._custom_col_values(ch, 5) == {1: 7, 2: 8}
    n5 = len(sql_calls)
    assert Channel._custom_col_values(ch, 5) == {1: 7, 2: 8}
    assert len(sql_calls) == n5
    assert Channel._custom_col_values(ch, 6) == {1: ["a|b", "c"], 2: ["x"]}
    # 缓存：同 (mtime, write_seq) 不重复查（SQL 次数不增加）
    n6 = len(sql_calls)
    assert Channel._custom_col_values(ch, 6) == {1: ["a|b", "c"], 2: ["x"]}
    assert len(sql_calls) == n6
    assert Channel._custom_col_extra(ch, 6) == {2: 3.5}
    assert len(sql_calls) == n6

    # sqlite3.Error（不只 OperationalError）降级空，不抛出
    ch2 = object.__new__(Channel)
    ch2.write_seq = 0
    ch2.db_mtime = lambda: 1.0
    ch2._custom_cols = {}
    ch2._custom_cols_key = 1.0

    def boom(query, args=()):
        raise sqlite3.DatabaseError("disk image is malformed")

    ch2.sql = boom
    assert Channel._custom_col_values(ch2, 9) == {}


def test_rating_to_stars():
    from calibre.ebooks.metadata import rating_to_stars

    assert rating_to_stars(None) == ""
    assert rating_to_stars(0) == ""
    assert rating_to_stars(8) == "\u2605" * 4
    assert rating_to_stars(7) == "\u2605" * 3
    assert rating_to_stars(7, allow_half_stars=True) == \
        "\u2605" * 3 + "\u2be8"  # 真值 7.6 半星字符 U+2BE8
    assert rating_to_stars(42) == "\u2605" * 5  # 上限 10


def test_custom_is_multiple_mapping():
    """P1-2：custom_columns 多值 → field_metadata.is_multiple 真值口径。"""
    f = Channel._custom_is_multiple
    assert f("text", False, {}) == {}
    assert f("text", True, {}) == {"cache_to_list": "|",
                                   "ui_to_list": ",",
                                   "list_to_ui": ", "}
    assert f("text", True, {"is_names": True}) == {
        "cache_to_list": "|", "ui_to_list": "&", "list_to_ui": " & "}
    assert f("composite", True, {}) == {"cache_to_list": ",",
                                        "ui_to_list": ",",
                                        "list_to_ui": ", "}


def _ajax_channel(tmp_path):
    return Channel(str(tmp_path / "lib"))


def test_ajax_search_page_failure_raises(monkeypatch, tmp_path):
    """P2-2：首页 1000 条、第二页 HTTPError 时必须抛 ChannelError。"""
    ch = _ajax_channel(tmp_path)
    calls = {"n": 0}

    def fake(path, timeout=20):
        calls["n"] += 1
        if calls["n"] == 1:
            return 200, json.dumps(
                {"book_ids": list(range(1000)), "total_num": 1500}
            ).encode("utf-8")
        raise urllib.error.HTTPError(
            "http://127.0.0.1", 500, "boom", None, None)

    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError) as ei:
        ch.ajax_search("title:x")
    msg = str(ei.value)
    assert "500" in msg
    assert "offset=1000" in msg


def test_ajax_search_non_200_raises(monkeypatch, tmp_path):
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        return 503, b""

    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError):
        ch.ajax_search("title:x")


def test_ajax_search_total_num_complete(monkeypatch, tmp_path):
    """有 total_num 时取满才结束（单页 3/3）。"""
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        assert "offset=0" in path and "num=1000" in path
        return 200, json.dumps(
            {"book_ids": [1, 2, 3], "total_num": 3}).encode("utf-8")

    monkeypatch.setattr(ch, "http_raw", fake)
    assert ch.ajax_search("x") == [1, 2, 3]


def test_ajax_search_early_empty_page_raises(monkeypatch, tmp_path):
    """total_num 声明 1500，第二页空 → 抛错（不死循环、不返回半截）。"""
    ch = _ajax_channel(tmp_path)
    calls = {"n": 0}

    def fake(path, timeout=20):
        calls["n"] += 1
        if calls["n"] == 1:
            return 200, json.dumps(
                {"book_ids": list(range(1000)), "total_num": 1500}
            ).encode("utf-8")
        return 200, json.dumps(
            {"book_ids": [], "total_num": 1500}).encode("utf-8")

    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError) as ei:
        ch.ajax_search("x")
    assert "提前结束" in str(ei.value)


def test_ajax_search_legacy_list_short_page(monkeypatch, tmp_path):
    """旧返回（裸 list）没有 total_num：本页不足 page_size 即结束。"""
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        return 200, json.dumps([7, 8, 9]).encode("utf-8")

    monkeypatch.setattr(ch, "http_raw", fake)
    assert ch.ajax_search("x") == [7, 8, 9]


def test_ajax_search_unmatchable_expression_is_empty(monkeypatch, tmp_path):
    """可解析但无匹配（foo:::bar）：真值 200 + 空结果（不报错）。"""
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        return 200, json.dumps(
            {"book_ids": [], "total_num": 0}).encode("utf-8")

    monkeypatch.setattr(ch, "http_raw", fake)
    assert ch.ajax_search("foo:::bar") == []


def test_ajax_search_syntax_error_raises(monkeypatch, tmp_path):
    """语法错误（`(` / `a and`）：真值 server HTTP 500 → ChannelError（P2-7）。"""
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        raise urllib.error.HTTPError(
            "http://127.0.0.1", 500, "ParseException", None, None)

    monkeypatch.setattr(ch, "http_raw", fake)
    for query in ("(", "a and"):
        with pytest.raises(ChannelError) as ei:
            ch.ajax_search(query)
        assert "500" in str(ei.value)


def test_ajax_search_connection_error_wrapped(monkeypatch, tmp_path):
    """urllib.error.URLError（连接失败）必须包成 ChannelError（P2-7）。"""
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError) as ei:
        ch.ajax_search("title:x")
    assert "连接失败" in str(ei.value)


def test_ajax_search_duplicate_ids_raise(monkeypatch, tmp_path):
    """服务器返回重复 id：ids[:total] 会静默少书 → 显式 ChannelError（P2-7）。"""
    ch = _ajax_channel(tmp_path)

    def fake(path, timeout=20):
        return 200, json.dumps(
            {"book_ids": [1, 1, 2], "total_num": 3}).encode("utf-8")

    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError) as ei:
        ch.ajax_search("x")
    assert "重复" in str(ei.value)


def test_ajax_search_retries_when_db_changes_mid_pagination(monkeypatch,
                                                            tmp_path):
    """分页期间 db_mtime 变化 → 整轮重拉；第二轮稳定后返回第二轮结果。"""
    ch = _ajax_channel(tmp_path)
    state = {"mtime": 1.0}
    calls = []

    def fake(path, timeout=20):
        calls.append(path)
        if len(calls) == 1:
            return 200, json.dumps(
                {"book_ids": [1, 2], "total_num": 3}).encode("utf-8")
        if len(calls) == 2:
            state["mtime"] = 2.0  # 第一轮翻页途中 DB 被写
            return 200, json.dumps(
                {"book_ids": [3], "total_num": 3}).encode("utf-8")
        if len(calls) == 3:
            return 200, json.dumps(
                {"book_ids": [11, 12], "total_num": 3}).encode("utf-8")
        if len(calls) == 4:
            return 200, json.dumps(
                {"book_ids": [13], "total_num": 3}).encode("utf-8")
        raise AssertionError("unexpected page request: %r" % (path,))

    ch.db_mtime = lambda: state["mtime"]
    monkeypatch.setattr(ch, "http_raw", fake)
    assert ch.ajax_search("x") == [11, 12, 13]
    assert len(calls) == 4
    assert "offset=0" in calls[0] and "offset=2" in calls[1]
    assert "offset=0" in calls[2] and "offset=2" in calls[3]


def test_ajax_search_stable_db_single_round(monkeypatch, tmp_path):
    """分页期间 DB 状态不变 → 只拉一轮。"""
    ch = _ajax_channel(tmp_path)
    calls = []

    def fake(path, timeout=20):
        calls.append(path)
        if "offset=0" in path:
            return 200, json.dumps(
                {"book_ids": [1, 2], "total_num": 3}).encode("utf-8")
        return 200, json.dumps(
            {"book_ids": [3], "total_num": 3}).encode("utf-8")

    ch.db_mtime = lambda: 7.0
    monkeypatch.setattr(ch, "http_raw", fake)
    assert ch.ajax_search("x") == [1, 2, 3]
    assert len(calls) == 2
    assert len([p for p in calls if "offset=0" in p]) == 1


def test_ajax_search_retries_mid_pagination_error_when_state_changes(
        monkeypatch, tmp_path):
    """P1-4：分页中途抛 ChannelError 且 (db_mtime, write_seq) 已变化 → 重试。"""
    ch = _ajax_channel(tmp_path)
    state = {"mtime": 1.0}
    calls = []

    def fake(path, timeout=20):
        calls.append(path)
        if len(calls) == 1:
            return 200, json.dumps(
                {"book_ids": [1, 2], "total_num": 3}).encode("utf-8")
        if len(calls) == 2:
            state["mtime"] = 2.0  # 分页跨过一次写库，第二页失败
            raise urllib.error.HTTPError(
                "http://127.0.0.1", 500, "boom", None, None)
        if "offset=0" in path:
            return 200, json.dumps(
                {"book_ids": [11, 12], "total_num": 3}).encode("utf-8")
        return 200, json.dumps(
            {"book_ids": [13], "total_num": 3}).encode("utf-8")

    ch.db_mtime = lambda: state["mtime"]
    monkeypatch.setattr(ch, "http_raw", fake)
    assert ch.ajax_search("x") == [11, 12, 13]
    assert len(calls) == 4
    assert "offset=0" in calls[2] and "offset=2" in calls[3]


def test_ajax_search_pagination_error_without_state_change_raises(
        monkeypatch, tmp_path):
    """P1-4：分页失败但 DB 状态未变 → 原样抛 ChannelError，不重试。"""
    ch = _ajax_channel(tmp_path)
    calls = []

    def fake(path, timeout=20):
        calls.append(path)
        if "offset=0" in path:
            return 200, json.dumps(
                {"book_ids": [1, 2], "total_num": 3}).encode("utf-8")
        raise urllib.error.HTTPError(
            "http://127.0.0.1", 500, "boom", None, None)

    ch.db_mtime = lambda: 7.0
    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError) as ei:
        ch.ajax_search("x")
    assert "HTTP 500" in str(ei.value)
    assert "offset=2" in str(ei.value)
    assert len(calls) == 2  # 只拉了一轮


def test_ajax_search_pagination_error_retry_exhausted_raises(
        monkeypatch, tmp_path):
    """两轮都因状态变化失败：重试次数用尽后原样抛，不死循环。"""
    ch = _ajax_channel(tmp_path)
    state = {"mtime": 1.0}
    calls = []

    def fake(path, timeout=20):
        calls.append(path)
        state["mtime"] += 1.0
        raise urllib.error.HTTPError(
            "http://127.0.0.1", 500, "boom", None, None)

    ch.db_mtime = lambda: state["mtime"]
    monkeypatch.setattr(ch, "http_raw", fake)
    with pytest.raises(ChannelError) as ei:
        ch.ajax_search("x")
    assert "HTTP 500" in str(ei.value)
    assert len(calls) == 2


# ---------- composite_values 缓存/失败/外部 server 恢复 ----------

def _comp_test_channel():
    ch = object.__new__(Channel)
    ch.library = os.path.join(os.environ.get("TEMP", "/tmp"), "shim-comp-fake")
    ch.write_seq = 0
    ch.db_mtime = lambda: 1.0
    ch._proc = None
    ch._external = False
    ch.port = 0
    ch._lock = threading.RLock()
    ch.bridge_available = True
    ch.bridge_version = 2
    return ch


def test_find_calibre_bin_relative_env_is_absolute(monkeypatch, tmp_path):
    """P2-5：相对 SHIM_CALIBRE_BIN 返回绝对目录；指向文件时取所在目录。"""
    rel = tmp_path / "calibre-bin"
    rel.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHIM_CALIBRE_BIN", "calibre-bin")
    assert find_calibre_bin() == str(rel)
    f = rel / "calibre-server.exe"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setenv("SHIM_CALIBRE_BIN",
                       os.path.join("calibre-bin", "calibre-server.exe"))
    assert find_calibre_bin() == str(rel)


def test_find_calibre_bin_explicit_relative_and_file_path(
        monkeypatch, tmp_path):
    """explicit/env 同样规范化：相对目录 → abspath；文件路径 → 所在目录。"""
    rel = tmp_path / "calibre-bin"
    rel.mkdir()
    f = rel / "calibre-server.exe"
    f.write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert find_calibre_bin("calibre-bin") == str(rel)
    assert find_calibre_bin(
        os.path.join("calibre-bin", "calibre-server.exe")) == str(rel)
    assert find_calibre_bin(str(f)) == str(rel)
    # 不存在但带扩展名的路径也按可执行文件处理（取所在目录）
    missing = os.path.join("missing-bin", "calibre-server.exe")
    assert find_calibre_bin(missing) == str(tmp_path / "missing-bin")


def test_calibre_exe_file_path_resolves_sibling_tool(tmp_path):
    """兼容传入可执行文件路径：取所在目录，找到同目录的 sibling 工具。"""
    bin_dir = tmp_path / "calibre-bin"
    bin_dir.mkdir()
    server = bin_dir / "calibre-server"
    server.write_text("x", encoding="utf-8")
    tool = bin_dir / "calibredb"
    tool.write_text("x", encoding="utf-8")
    assert calibre_exe(str(server), "calibredb") == str(tool)
    assert calibre_exe(str(server), "ebook-meta") == "ebook-meta"


def test_start_server_notes_write_only_when_spawned(monkeypatch):
    ch = object.__new__(Channel)
    ch.write_lock = threading.RLock()
    ch.write_seq = 0
    ch._spawned_server = False
    monkeypatch.setattr(
        ch, "_start_server",
        lambda timeout=90: (setattr(ch, "_spawned_server", True), True)[1])
    assert ch.start_server() is True
    assert ch.write_seq == 1

    ch2 = object.__new__(Channel)
    ch2.write_lock = threading.RLock()
    ch2.write_seq = 0
    ch2._spawned_server = False
    monkeypatch.setattr(
        ch2, "_start_server",
        lambda timeout=90: (setattr(ch2, "_spawned_server", False), True)[1])
    assert ch2.start_server() is True
    assert ch2.write_seq == 0


def test_composite_failure_preserves_partial_cached_ids():
    """server 停 + 部分缓存：显式 ids 返回已命中缓存子集，不丢已缓存值。"""
    ch = _comp_test_channel()
    lock = ch._comp_ensure()
    with lock:
        ch._comp_cache["comp"] = ((1.0, 0), {1: "A"}, False)
    warmed = []
    ch._warm_server_async = lambda: warmed.append(True)
    assert ch.composite_values(["comp"], book_ids=[1, 2]) == {
        "comp": {1: "A"}}
    assert warmed == [True]


def test_composite_failure_preserves_partial_cache_on_full_request():
    ch = _comp_test_channel()
    lock = ch._comp_ensure()
    with lock:
        ch._comp_cache["comp"] = ((1.0, 0), {1: "A"}, False)
    ch._warm_server_async = lambda: None
    assert ch.composite_values(["comp"]) == {"comp": {1: "A"}}


def test_composite_rpc_failure_preserves_partial_cached_ids():
    ch = _comp_test_channel()
    lock = ch._comp_ensure()
    with lock:
        ch._comp_cache["comp"] = ((1.0, 0), {1: "A"}, False)
    ch._server_up = lambda: True
    ch._warm_server_async = lambda: None

    def boom(cmd, args, timeout=120):
        raise ChannelError("composite RPC 500")

    ch.cdb_read_cmd = boom
    assert ch.composite_values(["comp"], book_ids=[1, 2]) == {
        "comp": {1: "A"}}
    assert "comp" in ch._comp_fail


@pytest.mark.parametrize(
    "ans", [[], {}, {"other": [[1, "x"]]}, {"comp": "not-a-list"},
            {"comp": None}, {"comp": {"1": "x"}}, {"comp": (1, "x")}])
def test_composite_bad_bridge_answer_is_failure(ans):
    ch = _comp_test_channel()
    ch._server_up = lambda: True
    calls = {"n": 0}

    def fake(cmd, args, timeout=120):
        calls["n"] += 1
        return ans

    ch.cdb_read_cmd = fake
    assert ch.composite_values(["comp"], book_ids=[1]) == {}
    assert "comp" in ch._comp_fail
    assert "comp" not in ch._comp_cache
    # 失败 TTL 内不再发 RPC
    assert ch.composite_values(["comp"], book_ids=[1]) == {}
    assert calls["n"] == 1


def test_comp_connection_error_classification():
    """P1-1a：只认真正连接异常类型；HTTP 5xx/响应体子串不算。"""
    assert Channel._comp_connection_error(ConnectionRefusedError("x"))
    assert Channel._comp_connection_error(TimeoutError("x"))
    assert Channel._comp_connection_error(urllib.error.URLError("refused"))
    assert Channel._comp_connection_error(http.client.RemoteDisconnected("x"))
    assert Channel._comp_connection_error(
        ChannelError("写端点连接失败 /cdb/cmd/x/0: Connection refused"))
    for exc in (
            ChannelError("写端点 HTTP 502 /x: bad gateway"),
            ChannelError("写端点 HTTP 503 /x: Service Unavailable"),
            ChannelError("写端点 HTTP 504 /x: Gateway Timeout"),
            ChannelError("写端点 HTTP 500 /x: 连接失败 connection refused"),
            ChannelError("calibre 写操作失败: 连接失败"),
            ChannelError("写端点返回非 JSON: 连接失败"),
            urllib.error.HTTPError("http://127.0.0.1", 503, "boom", None, None)):
        assert not Channel._comp_connection_error(exc), exc


def test_composite_external_connection_error_recovers():
    ch = _comp_test_channel()
    ch._external = True
    ch.bridge_available = True
    ch.bridge_version = 2
    ch._proc = type("_Proc", (), {"poll": lambda self: None})()
    warmed = []
    ch._warm_server_async = lambda: warmed.append(True)

    def fake(cmd, args, timeout=120):
        raise ChannelError(
            "写端点连接失败 /cdb/cmd/mybooks_composite_values/0: "
            "Connection refused")

    ch.cdb_read_cmd = fake
    assert ch.composite_values(["comp"], book_ids=[1]) == {}
    assert ch._external is False
    assert ch._proc is None
    assert ch.bridge_available is None
    assert ch.bridge_version == 0
    assert warmed == [True]
    assert "comp" in ch._comp_fail


def test_composite_external_port_alive_keeps_external_and_reprobes_bridge():
    """P1-1b：连接异常但端口仍可连 → 保持 external、重探 bridge、不 spawn。"""
    ch = _comp_test_channel()
    ch._external = True
    ch.port = 12345
    ch.bridge_available = True
    ch.bridge_version = 2
    proc = type("_Proc", (), {"poll": lambda self: None})()
    ch._proc = proc
    warmed = []
    ch._warm_server_async = lambda: warmed.append(True)
    probes = []
    ch._server_port_alive = lambda *a, **k: True

    def fake_probe():
        probes.append((ch.bridge_available, ch.bridge_version))
        ch.bridge_version = 2
        return True

    ch._probe_bridge = fake_probe

    def fake(cmd, args, timeout=120):
        raise urllib.error.URLError("connection reset")

    ch.cdb_read_cmd = fake
    assert ch.composite_values(["comp"], book_ids=[1]) == {}
    assert ch._external is True
    assert ch._proc is proc
    assert probes == [(None, 0)]  # 复位后重探一次
    assert ch.bridge_available is True
    assert ch.bridge_version == 2
    assert warmed == []
    assert "comp" in ch._comp_fail


def test_server_port_alive_tcp_probe():
    import socket

    ch = _comp_test_channel()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        ch.port = srv.getsockname()[1]
        ch.base_url = "http://127.0.0.1:%d" % ch.port
        assert ch._server_port_alive(timeout=0.5) is True
    finally:
        srv.close()
    assert ch._server_port_alive(timeout=0.2) is False


@pytest.mark.parametrize(
    "msg",
    ["写端点 HTTP 500 /cdb/cmd/mybooks_composite_values/0: boom",
     "写端点 HTTP 502 /cdb/cmd/mybooks_composite_values/0: bad gateway",
     "写端点 HTTP 503 /cdb/cmd/mybooks_composite_values/0: "
     "Service Unavailable",
     "写端点 HTTP 504 /cdb/cmd/mybooks_composite_values/0: Gateway Timeout",
     "写端点 HTTP 500 /cdb/cmd/mybooks_composite_values/0: "
     "连接失败 connection refused"])
def test_composite_external_http_error_does_not_clear_external(msg):
    ch = _comp_test_channel()
    ch._external = True
    ch.bridge_available = True
    ch.bridge_version = 2
    ch._proc = type("_Proc", (), {"poll": lambda self: None})()
    proc = ch._proc
    warmed = []
    ch._warm_server_async = lambda: warmed.append(True)

    def fake(cmd, args, timeout=120):
        raise ChannelError(msg)

    ch.cdb_read_cmd = fake
    assert ch.composite_values(["comp"], book_ids=[1]) == {}
    assert ch._external is True
    assert ch._proc is proc
    assert ch.bridge_available is True
    assert ch.bridge_version == 2
    assert warmed == []
    assert "comp" in ch._comp_fail


# ---------- PR50 round3：bridge 探测未知态 / external 恢复 / 写路径原始异常 ----------

@pytest.mark.parametrize("exc", [
    ConnectionResetError("reset by peer"),
    urllib.error.URLError("connection refused"),
    TimeoutError("timed out"),
    http.client.RemoteDisconnected("remote end closed"),
])
def test_probe_bridge_state_connection_errors_are_unknown(exc):
    """P1-2：连接异常/超时 → None（未知），不能当明确无 bridge。"""
    ch = _comp_test_channel()
    ch.bridge_version = 2

    def boom(*args, **kwargs):
        raise exc

    ch.cdb_read_cmd = boom
    assert ch._probe_bridge_state(timeout=3) is None


@pytest.mark.parametrize("exc", [
    ChannelError("写端点 HTTP 404 /cdb/cmd/mybooks_ping/0: not found"),
    ChannelError("calibre 写操作失败: boom"),
    urllib.error.HTTPError("http://127.0.0.1", 404, "not found", None, None),
])
def test_probe_bridge_state_missing_bridge_is_false(exc):
    ch = _comp_test_channel()
    ch.bridge_version = 2

    def boom(*args, **kwargs):
        raise exc

    ch.cdb_read_cmd = boom
    assert ch._probe_bridge_state(timeout=3) is False
    assert ch.bridge_version == 0


def test_probe_bridge_state_success_records_version():
    ch = _comp_test_channel()
    ch.bridge_version = 0
    ch.cdb_read_cmd = lambda *a, **k: {"bridge_version": 2}
    assert ch._probe_bridge_state(timeout=3) is True
    assert ch.bridge_version == 2


def test_probe_bridge_compat_preserves_legacy_override_and_none():
    """P1-2：覆盖 `_probe_bridge` 的测试替身保留 None/True/False 语义。"""
    ch = _comp_test_channel()
    ch._probe_bridge = lambda: None
    assert ch._probe_bridge_compat(timeout=3) is None
    ch._probe_bridge = lambda: True
    assert ch._probe_bridge_compat(timeout=3) is True
    ch._probe_bridge = lambda: False
    assert ch._probe_bridge_compat(timeout=3) is False


def test_probe_bridge_compat_no_timeout_state_stub():
    """兼容不接受 timeout 参数的无参 `_probe_bridge_state` 替身。"""
    ch = _comp_test_channel()
    ch._probe_bridge_state = lambda: None
    assert ch._probe_bridge_compat(timeout=3) is None
    ch._probe_bridge_state = lambda: False
    assert ch._probe_bridge_compat(timeout=3) is False


def test_recover_external_probe_none_stays_unknown_then_reprobes():
    """P1-2：探测未知保持 None（不是 False），后续可再探测恢复。"""
    ch = _comp_test_channel()
    ch._external = True
    ch.port = 12345
    ch.bridge_available = True
    ch.bridge_version = 2
    ch._server_port_alive = lambda *a, **k: True
    states = [None, True]
    calls = []

    def fake_probe(timeout=10):
        calls.append(timeout)
        state = states.pop(0)
        if state is True:
            ch.bridge_version = 2
        return state

    ch._probe_bridge_state = fake_probe
    assert ch._recover_external_connection(
        ConnectionResetError("reset")) is False
    assert ch._external is True
    assert ch.bridge_available is None
    assert ch.bridge_version == 0
    assert calls == [3]
    # 保持 None 后再次探测（is_server_running）会重试并恢复 True
    assert ch.is_server_running() is True
    assert calls == [3, 10]
    assert ch.bridge_available is True
    assert ch.bridge_version == 2


def test_recover_external_probe_false_sets_unavailable():
    ch = _comp_test_channel()
    ch._external = True
    ch.port = 12345
    ch.bridge_available = True
    ch.bridge_version = 2
    ch._server_port_alive = lambda *a, **k: True
    calls = []

    def fake_probe(timeout=10):
        calls.append(timeout)
        ch.bridge_version = 0
        return False

    ch._probe_bridge_state = fake_probe
    assert ch._recover_external_connection(
        TimeoutError("timed out")) is False
    assert ch._external is True
    assert ch.bridge_available is False
    assert ch.bridge_version == 0
    assert calls == [3]


def test_recover_external_probe_runs_outside_lock():
    """P1-2：HTTP 探测在锁外执行，不持 `_lock` 阻塞 start/stop。"""
    ch = _comp_test_channel()
    ch._external = True
    ch.port = 12345
    ch._server_port_alive = lambda *a, **k: True
    observed = []

    def fake_probe(timeout=10):
        acquired = []

        def other():
            ok = ch._lock.acquire(timeout=1.0)
            acquired.append(ok)
            if ok:
                ch._lock.release()

        t = threading.Thread(target=other)
        t.start()
        t.join(2.0)
        observed.append(acquired)
        ch.bridge_version = 2
        return True

    ch._probe_bridge_state = fake_probe
    assert ch._recover_external_connection(
        ConnectionResetError("reset")) is False
    assert observed == [[True]]
    assert ch.bridge_available is True
    assert ch.bridge_version == 2
    assert ch._external is True


class _RawErrorOpener:
    """第一次 open 抛原始 socket 异常，第二次返回 {}（或始终失败）。"""

    def __init__(self, exc, fail_always=False):
        self.exc = exc
        self.fail_always = fail_always
        self.calls = 0

    def open(self, req, timeout=None):
        self.calls += 1
        if self.fail_always or self.calls == 1:
            raise self.exc
        return io.BytesIO(b"{}")


def _write_post_test_channel(opener):
    ch = object.__new__(Channel)
    ch.write_lock = threading.RLock()
    ch.write_seq = 0
    ch._external = False
    ch.base_url = "http://127.0.0.1:1"
    ch.lib_name = "library"
    ch.bridge_available = True
    ch.bridge_version = 2
    ch._lock = threading.RLock()
    ch._http_opener = opener
    ch.ensure_server = lambda: None
    return ch


@pytest.mark.parametrize("exc_factory", [
    lambda: ConnectionResetError("reset by peer"),
    lambda: TimeoutError("timed out"),
    lambda: http.client.RemoteDisconnected("remote end closed"),
])
def test_write_post_raw_socket_errors_wrapped_as_channel_error(exc_factory):
    """P1-3：opener 抛原始 socket 异常 → 包装 ChannelError。"""
    exc = exc_factory()
    opener = _RawErrorOpener(exc, fail_always=True)
    ch = _write_post_test_channel(opener)
    recovered = []
    ch._recover_external_connection = lambda e: recovered.append(e)
    with pytest.raises(ChannelError) as ei:
        ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}})
    assert "写端点连接失败 /cdb/set-fields/27" in str(ei.value)
    assert recovered == []  # _external=False 不触发外部恢复
    assert opener.calls == 1


@pytest.mark.parametrize("exc_factory", [
    lambda: ConnectionResetError("reset by peer"),
    lambda: TimeoutError("timed out"),
    lambda: http.client.RemoteDisconnected("remote end closed"),
])
def test_write_post_raw_socket_errors_trigger_external_recovery(exc_factory):
    """P1-3：_external=True 时原始 socket 异常也触发外部恢复并重试。"""
    exc = exc_factory()
    opener = _RawErrorOpener(exc)
    ch = _write_post_test_channel(opener)
    ch._external = True
    recovered = []
    ch._recover_external_connection = lambda e: recovered.append(e)
    assert ch._write_post_unlocked(
        "/cdb/set-fields/27", {"changes": {}}) == {}
    assert recovered == [exc]
    assert opener.calls == 2


def test_write_post_external_recovery_retry_still_fails_wrapped():
    exc = ConnectionResetError("reset")
    opener = _RawErrorOpener(exc, fail_always=True)
    ch = _write_post_test_channel(opener)
    ch._external = True
    recovered = []
    ch._recover_external_connection = lambda e: recovered.append(e)
    with pytest.raises(ChannelError) as ei:
        ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}})
    assert "写端点连接失败" in str(ei.value)
    assert recovered == [exc]
    assert opener.calls == 2  # 原始异常 + 一次重试（_retry=False 不再恢复）


def test_write_post_external_raw_error_real_recovery_dead_port():
    """原始异常走真实 _recover_external_connection：端口死 → 清 external。"""
    opener = _RawErrorOpener(ConnectionResetError("reset"))
    ch = _write_post_test_channel(opener)
    ch._external = True
    ch._server_port_alive = lambda *a, **k: False
    assert ch._write_post_unlocked(
        "/cdb/set-fields/27", {"changes": {}}) == {}
    assert ch._external is False
    assert ch.bridge_available is None
    assert ch.bridge_version == 0
    assert opener.calls == 2


def _start_server_fake_channel(tmp_path, port=54321):
    ch = object.__new__(Channel)
    ch.library = str(tmp_path / "lib")
    os.makedirs(ch.library, exist_ok=True)
    ch.lib_name = "lib"
    ch._lock = threading.RLock()
    ch._spawned_server = False
    ch._proc = None
    ch._external = False
    bin_dir = tmp_path / "calibre-bin"
    bin_dir.mkdir()
    for name in ("calibre-server", "calibre-server.exe"):
        (bin_dir / name).write_text("x", encoding="utf-8")
    ch.calibre_bin = str(bin_dir)
    ch.port = port
    ch.base_url = "http://127.0.0.1:%d" % port
    ch._log_dir = str(tmp_path / ".shim-logs")
    ch._server_pid_path = str(tmp_path / ".shim-logs" / "pid")
    ch.bridge_available = None
    ch.bridge_version = 0
    ch.book_names_format = "utf8"
    ch._retried_conflict = False
    return ch


class _FakeServerProc:
    def __init__(self, pid=424242):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode


def _patch_start_server_spawn(monkeypatch, ch):
    """替换 spawn 相关副作用；返回记录到的 Popen 参数列表。"""
    import calibre._shim.channel as channel_mod

    spawns = []

    def fake_popen(args, **kwargs):
        spawns.append(list(args))
        return _FakeServerProc()

    monkeypatch.setattr(channel_mod, "_calibre_child_env", lambda: {})
    monkeypatch.setattr(channel_mod, "ensure_bridge_plugin", lambda: None)
    monkeypatch.setattr(channel_mod, "_assign_to_kill_on_close_job",
                        lambda proc: None)
    monkeypatch.setattr(channel_mod.subprocess, "Popen", fake_popen)
    ch._write_server_pid = lambda pid: None
    ch._wait_ready = lambda timeout=None: True
    return spawns


def _close_channel_log(ch):
    handle = getattr(ch, "_log_handle", None)
    if handle is not None:
        handle.close()
        ch._log_handle = None


@pytest.mark.parametrize("port_alive", [True, False])
def test_start_server_kills_stale_only_when_port_dead(monkeypatch, tmp_path,
                                                      port_alive):
    """P1-1d：端口上仍有存活 server 时 _start_server 不得先回收孤儿。"""
    import calibre._shim.channel as channel_mod

    ch = _start_server_fake_channel(tmp_path)
    killed = []
    spawns = []
    ch._kill_stale_server = lambda: killed.append(True)
    ch._server_port_alive = lambda *a, **k: port_alive
    ch.http_raw = lambda path, timeout=20: (_ for _ in ()).throw(
        urllib.error.URLError("connection refused"))
    monkeypatch.setattr(channel_mod, "_calibre_child_env", lambda: {})
    monkeypatch.setattr(channel_mod, "ensure_bridge_plugin", lambda: None)

    def fake_popen(*a, **k):
        spawns.append(True)
        raise OSError("spawn blocked in test")

    monkeypatch.setattr(channel_mod.subprocess, "Popen", fake_popen)
    with pytest.raises(ChannelError) as ei:
        ch._start_server(timeout=1)
    if port_alive:
        # 端口存活且无法确认书库归属：拒绝回收/启动，不误杀外部 server
        assert "拒绝回收" in str(ei.value)
        assert killed == []
        assert spawns == []
    else:
        assert "启动失败" in str(ei.value)
        assert killed == [True]
        assert spawns == [True]


def test_start_server_reuses_external_probe_none_stays_unknown(monkeypatch,
                                                               tmp_path):
    """P1-2：复用外部 server 时 bridge 探测未知保持 None，不永久禁用。"""
    ch = _start_server_fake_channel(tmp_path, port=54321)
    ch.bridge_available = True
    ch.bridge_version = 2
    killed = []
    ch._kill_stale_server = lambda: killed.append(True)
    ch._server_port_alive = lambda *a, **k: True
    ch._same_library = lambda name: True
    monkeypatch.delenv("SHIM_SERVER_PORT", raising=False)

    def fake_http(path, timeout=20):
        if path == "/ajax/library-info":
            return 200, json.dumps({"library_map": {"lib": "lib"}}).encode()
        raise AssertionError(path)

    ch.http_raw = fake_http
    probe_calls = []

    def fake_probe(timeout=10):
        probe_calls.append(timeout)
        return None

    ch._probe_bridge_state = fake_probe
    assert ch._start_server(timeout=1) is True
    assert killed == []
    assert ch._external is True
    assert ch._proc is None
    assert ch.bridge_available is None
    assert ch.bridge_version == 0
    assert ch.port == 54321
    assert probe_calls == [10]


@pytest.mark.parametrize("same_mode", ["false", "raises"])
def test_start_server_foreign_same_basename_switches_port_without_kill(
        monkeypatch, tmp_path, same_mode):
    """P1-1a：同名 basename 但 _same_library False/异常 → foreign，换端口不 kill。"""
    ch = _start_server_fake_channel(tmp_path, port=54321)
    new_port = 54322
    ch._pick_port = lambda: new_port
    killed = []
    ch._kill_stale_server = lambda: killed.append(True)
    ch._server_port_alive = lambda *a, **k: True
    monkeypatch.delenv("SHIM_SERVER_PORT", raising=False)

    if same_mode == "false":
        ch._same_library = lambda name: False
    else:
        def fail_same(name):
            raise RuntimeError("probe failed")
        ch._same_library = fail_same

    def fake_http(path, timeout=20):
        if path == "/ajax/library-info":
            return 200, json.dumps({"library_map": {"lib": "lib"}}).encode()
        raise AssertionError(path)

    ch.http_raw = fake_http
    spawns = _patch_start_server_spawn(monkeypatch, ch)
    try:
        assert ch._start_server(timeout=1) is True
    finally:
        _close_channel_log(ch)
    assert killed == []
    assert ch.port == new_port
    assert ch.base_url == "http://127.0.0.1:%d" % new_port
    assert ch._external is False
    assert ch._spawned_server is True
    assert len(spawns) == 1
    args = spawns[0]
    assert args[args.index("--port") + 1] == str(new_port)


def test_start_server_foreign_pinned_port_raises_without_kill(
        monkeypatch, tmp_path):
    """P1-1a：SHIM_SERVER_PORT 钉死且命中其它书库 → 报错、不改端口、不 kill。"""
    ch = _start_server_fake_channel(tmp_path, port=54321)
    killed = []
    ch._kill_stale_server = lambda: killed.append(True)
    ch._server_port_alive = lambda *a, **k: True
    ch._same_library = lambda name: False
    monkeypatch.setenv("SHIM_SERVER_PORT", "54321")

    def fake_http(path, timeout=20):
        if path == "/ajax/library-info":
            return 200, json.dumps({"library_map": {"lib": "lib"}}).encode()
        raise AssertionError(path)

    ch.http_raw = fake_http
    spawns = _patch_start_server_spawn(monkeypatch, ch)
    with pytest.raises(ChannelError) as ei:
        ch._start_server(timeout=1)
    assert "其它书库" in str(ei.value)
    assert ch.port == 54321
    assert ch._external is False
    assert killed == []
    assert spawns == []


@pytest.mark.parametrize("info_mode", ["error", "empty_map", "non_200"])
def test_start_server_unknown_owner_alive_port_raises_no_kill_no_spawn(
        monkeypatch, tmp_path, info_mode):
    """P1-1b/1c：library-info 失败/空 map 且旧端口存活 → 抛错、port 不变、未 kill。"""
    ch = _start_server_fake_channel(tmp_path, port=54321)
    killed = []
    ch._kill_stale_server = lambda: killed.append(True)
    ch._server_port_alive = lambda *a, **k: True
    monkeypatch.delenv("SHIM_SERVER_PORT", raising=False)
    spawns = _patch_start_server_spawn(monkeypatch, ch)

    def fake_http(path, timeout=20):
        if info_mode == "error":
            raise urllib.error.URLError("connection reset")
        if info_mode == "empty_map":
            return 200, json.dumps({"library_map": {}}).encode()
        return 503, b"service unavailable"

    ch.http_raw = fake_http
    with pytest.raises(ChannelError) as ei:
        ch._start_server(timeout=1)
    assert "无法确认" in str(ei.value)
    assert ch.port == 54321
    assert ch.base_url == "http://127.0.0.1:54321"
    assert ch._external is False
    assert killed == []
    assert spawns == []


def test_start_server_dead_port_reclaims_stale_before_spawn(monkeypatch,
                                                            tmp_path):
    """P1-1d：旧端口不可连 → 仍调用 stale kill 后 spawn。"""
    ch = _start_server_fake_channel(tmp_path, port=54321)
    killed = []
    ch._kill_stale_server = lambda: killed.append(True)
    ch._server_port_alive = lambda *a, **k: False
    monkeypatch.delenv("SHIM_SERVER_PORT", raising=False)
    ch.http_raw = lambda path, timeout=20: (_ for _ in ()).throw(
        urllib.error.URLError("connection refused"))
    spawns = _patch_start_server_spawn(monkeypatch, ch)
    try:
        assert ch._start_server(timeout=1) is True
    finally:
        _close_channel_log(ch)
    assert killed == [True]
    assert len(spawns) == 1
    assert ch.port == 54321
    assert ch._external is False


def test_start_server_port_dies_between_checks_kills_stale(monkeypatch,
                                                           tmp_path):
    """首次探测存活、复查时已不可连 → 回收孤儿后 spawn。"""
    ch = _start_server_fake_channel(tmp_path, port=54321)
    killed = []
    ch._kill_stale_server = lambda: killed.append(True)
    alive_calls = []

    def fake_alive(*args, **kwargs):
        alive_calls.append((args, kwargs))
        return len(alive_calls) == 1

    ch._server_port_alive = fake_alive
    monkeypatch.delenv("SHIM_SERVER_PORT", raising=False)
    ch.http_raw = lambda path, timeout=20: (_ for _ in ()).throw(
        urllib.error.URLError("connection refused"))
    spawns = _patch_start_server_spawn(monkeypatch, ch)
    try:
        assert ch._start_server(timeout=1) is True
    finally:
        _close_channel_log(ch)
    assert len(alive_calls) == 2
    assert killed == [True]
    assert len(spawns) == 1
    assert ch._external is False


@pytest.mark.parametrize("full_request", [False, True])
def test_composite_multichunk_failure_preserves_fetched_chunk(full_request):
    """P1-3：>2000 ids 两 chunk，第二 chunk 抛错时第一 chunk 不丢且非 full。"""
    ch = _comp_test_channel()
    ch._server_up = lambda: True
    ch._warm_server_async = lambda: None
    ids = list(range(1, 2501))
    if full_request:
        ch.sql = lambda query, args=(): [(i,) for i in ids]
    calls = []

    def fake(cmd, args, timeout=120):
        names, chunk = args
        calls.append(len(chunk) if chunk is not None else None)
        if len(calls) == 1:
            return {"comp": [[bid, "v%d" % bid] for bid in chunk]}
        raise ChannelError("composite RPC 500")

    ch.cdb_read_cmd = fake
    out = ch.composite_values(
        ["comp"], book_ids=None if full_request else ids)
    assert calls == [2000, 500]
    expected = {bid: "v%d" % bid for bid in range(1, 2001)}
    assert out == {"comp": expected}
    entry = ch._comp_cache["comp"]
    assert entry[0] == (1.0, 0)
    assert entry[1] == expected
    assert entry[2] is False  # 部分 chunk 不能标 full
    assert "comp" in ch._comp_fail


# ---------- P2-8 get_id_map / P2-6 Cache.search / P2-7 search_getting_ids ----------
# 真值对照（WSL calibre 7.6 实测）：
# - get_id_map 返回 {item_id: name}（不是 {book_id: value}）；title 特例是
#   {book_id: title}；formats/identifiers 恒 {}；其余字段 ValueError；未知 KeyError。
# - Cache.search(query, restriction, virtual_fields, book_ids) 用 AND 组合。
# - View.search_getting_ids 返回 list（data 行序），q 空 = restriction，全空=全部。

def _id_map_meta():
    return {
        "#comp": {"is_custom": True, "colnum": 1, "datatype": "composite",
                  "rec_index": 22, "is_multiple": {}, "label": "comp"},
        "#cseries": {"is_custom": True, "colnum": 2, "datatype": "series",
                     "rec_index": 23, "is_multiple": {}, "label": "cseries"},
        "#wc": {"is_custom": True, "colnum": 3, "datatype": "int",
                "rec_index": 24, "is_multiple": {}, "label": "wc"},
        "#mult": {"is_custom": True, "colnum": 4, "datatype": "text",
                  "rec_index": 25, "label": "mult",
                  "is_multiple": {"cache_to_list": "|", "ui_to_list": ",",
                                  "list_to_ui": ", "}},
        "#crating": {"is_custom": True, "colnum": 5, "datatype": "rating",
                     "rec_index": 26, "is_multiple": {}, "label": "crating"},
        "#cseries_index": {"is_custom": False, "colnum": None,
                           "datatype": "float", "rec_index": 27,
                           "label": "cseries_index"},
    }


class _MetaChannel:
    """假 Channel：get_id_map/search 所需的 sql/元数据面（不碰文件系统）。"""

    library = os.path.join(os.environ.get("TEMP", "/tmp"), "shim-fake-lib")

    def __init__(self, meta=None, sql_rows=None, tables=None, ajax_ids=None):
        self._meta = dict(meta or {})
        self._sql_rows = dict(sql_rows or {})
        self._tables = dict(tables or {})
        self._ajax_ids = list(ajax_ids or [])
        self.ajax_queries = []
        self.ensure_calls = 0
        self.write_seq = 0
        self.comp_values = {}

    def effective_field_meta(self):
        return dict(self._meta)

    def db_mtime(self):
        return 1.0

    def custom_field_meta(self):
        return {k: v for k, v in self._meta.items()
                if str(k).startswith("#") and v.get("colnum") is not None}

    def custom_col_tables(self, colnum):
        return self._tables.get(int(colnum), (False, True))

    def field_map(self):
        return {"id": 0}

    def sql(self, query, args=()):
        for prefix, rows in self._sql_rows.items():
            if query.startswith(prefix):
                return list(rows)
        return []

    def ensure_server(self):
        self.ensure_calls += 1

    def ajax_search(self, query):
        self.ajax_queries.append(query)
        return list(self._ajax_ids)

    def composite_values(self, names, book_ids=None):
        return {str(n): dict(self.comp_values) for n in names}


def _make_cache(ch):
    from calibre.db.cache import Cache

    cache = object.__new__(Cache)
    cache._ch = ch
    cache._fm = None
    cache._rows = None
    cache._rows_mtime = -1.0
    cache._rows_seq = -1
    return cache


def _id_map_sql():
    return {
        "SELECT id, title FROM books": [(1, "ProbeOne"), (2, "ProbeTwo")],
        "SELECT id, name FROM authors": [(5, "Jia")],
        "SELECT id, name FROM tags": [(6, "scifi")],
        "SELECT id, name FROM series": [(7, "StdSeries")],
        "SELECT id, name FROM publishers": [],
        "SELECT id, lang_code FROM languages": [(8, "zho")],
        "SELECT id, rating FROM ratings": [(9, 0), (10, 8)],
        "SELECT id, value FROM custom_column_2": [(11, "CS")],
        "SELECT id, value FROM custom_column_4": [(12, "jia"), (13, "yi")],
        "SELECT id, value FROM custom_column_5": [(14, 6), (15, 8)],
    }


def test_get_id_map_standard_fields():
    ch = _MetaChannel(_id_map_meta(), sql_rows=_id_map_sql(),
                      tables={2: (False, True), 3: (True, True),
                              4: (False, True)})
    cache = _make_cache(ch)
    # title 特例：{book_id: title}（scan_service.py:170 / books_with_same_title）
    assert cache.get_id_map("title") == {1: "ProbeOne", 2: "ProbeTwo"}
    # formats/identifiers 的 read_id_maps 为空 → 恒 {}
    assert cache.get_id_map("formats") == {}
    assert cache.get_id_map("identifiers") == {}
    # many-one/many-many：key 是 item id（不是 book id）
    assert cache.get_id_map("authors") == {5: "Jia"}
    assert cache.get_id_map("tags") == {6: "scifi"}
    assert 1 not in cache.get_id_map("tags")
    assert cache.get_id_map("series") == {7: "StdSeries"}
    assert cache.get_id_map("publisher") == {}
    assert cache.get_id_map("languages") == {8: "zho"}
    # RatingTable 剔除 rating=0
    assert cache.get_id_map("rating") == {10: 8}


def test_get_id_map_custom_columns():
    ch = _MetaChannel(_id_map_meta(), sql_rows=_id_map_sql(),
                      tables={2: (False, True), 3: (True, True),
                              4: (False, True), 5: (False, True)})
    cache = _make_cache(ch)
    assert cache.get_id_map("#cseries") == {11: "CS"}
    assert cache.get_id_map("#mult") == {12: "jia", 13: "yi"}
    # 自定义 rating 列（normalized → 链接型）也有 id_map（P2-1）
    assert cache.get_id_map("#crating") == {14: 6, 15: 8}


def test_get_id_map_errors():
    ch = _MetaChannel(_id_map_meta(), sql_rows=_id_map_sql(),
                      tables={2: (False, True), 3: (True, True),
                              4: (False, True), 5: (False, True)})
    cache = _make_cache(ch)
    for field in ("comments", "#comp", "#wc", "#cseries_index"):
        with pytest.raises(ValueError) as ei:
            cache.get_id_map(field)
        assert "is not a many-one or many-many field" in str(ei.value)
    # 真值异常分类（7.6 实测）：这些字段 KeyError（不是 ValueError，P2-3）
    for field in ("au_map", "id", "marked", "in_tag_browser", "series_sort"):
        with pytest.raises(KeyError):
            cache.get_id_map(field)
    with pytest.raises(KeyError):
        cache.get_id_map("nope")


def test_get_id_map_title_cached_by_write_seq():
    """title 映射按 (mtime, write_seq) 缓存，批量判重不重复全表扫描（P2-10）。"""
    ch = _MetaChannel(_id_map_meta(), sql_rows=_id_map_sql(),
                      tables={2: (False, True), 3: (True, True),
                              4: (False, True), 5: (False, True)})
    cache = _make_cache(ch)
    first = cache.get_id_map("title")
    assert first == {1: "ProbeOne", 2: "ProbeTwo"}
    first[1] = "mutated"  # 返回拷贝：外部不能污染缓存
    assert cache.get_id_map("title") == {1: "ProbeOne", 2: "ProbeTwo"}
    # 改动底层行但未递增 write_seq：仍命中缓存
    ch._sql_rows["SELECT id, title FROM books"] = [
        (1, "ProbeOne"), (2, "ProbeTwoX")]
    assert cache.get_id_map("title") == {1: "ProbeOne", 2: "ProbeTwo"}
    ch.write_seq += 1
    assert cache.get_id_map("title") == {1: "ProbeOne", 2: "ProbeTwoX"}


def test_author_pipe_normalized_for_comma_names():
    """作者名内逗号：DB 存 "Doe| Jane"，真值是 "Doe, Jane"（7.6 实测）。

    get_id_map/all_field_names/get_item_id 三处必须统一还原，否则
    mybooks 作者页（get_item_id）恒空、WebDAV 作者目录名带 "|"。
    """
    sql = dict(_id_map_sql())
    sql["SELECT id, name FROM authors"] = [(2, "Doe| Jane")]
    sql["SELECT name FROM authors"] = [("Doe| Jane",)]
    ch = _MetaChannel(_id_map_meta(), sql_rows=sql,
                      tables={2: (False, True), 3: (True, True),
                              4: (False, True), 5: (False, True)})
    cache = _make_cache(ch)
    assert cache.get_id_map("authors") == {2: "Doe, Jane"}
    assert cache.all_field_names("authors") == frozenset({"Doe, Jane"})
    assert cache.get_item_id("authors", "Doe, Jane") == 2
    assert cache.get_item_id("authors", "Doe| Jane") is None


def test_search_combines_query_and_restriction():
    ch = _MetaChannel(
        sql_rows={"SELECT id FROM books": [(1,), (2,), (3,)]},
        ajax_ids=[1, 2, 3])
    cache = _make_cache(ch)
    assert cache.search("tag:scifi", restriction="author:Jia") == {1, 2, 3}
    assert ch.ajax_queries[-1] == "(author:Jia) and (tag:scifi)"
    # query 空 → 只用 restriction
    assert cache.search("", restriction="tag:scifi") == {1, 2, 3}
    assert ch.ajax_queries[-1] == "tag:scifi"
    # 两者空 → 全部 id，且不触发服务器
    calls = len(ch.ajax_queries)
    assert cache.search("  ") == {1, 2, 3}
    assert len(ch.ajax_queries) == calls
    # book_ids 交集
    assert cache.search("tag:scifi", book_ids={2, 3}) == {2, 3}
    assert ch.ajax_queries[-1] == "tag:scifi"
    assert cache.search("tag:scifi", restriction="author:Jia",
                        book_ids={1}) == {1}
    assert ch.ajax_queries[-1] == "(author:Jia) and (tag:scifi)"
    assert cache.search("tag:scifi", book_ids={9}) == set()
    # virtual_fields 接受并忽略（shim 无 ondevice/marked 虚拟字段）
    assert cache.search("tag:scifi", virtual_fields={"ondevice": object()}) \
        == {1, 2, 3}
    assert isinstance(cache.search("tag:scifi"), set)


def test_search_empty_does_not_need_server():
    ch = _MetaChannel(sql_rows={"SELECT id FROM books": [(1,), (2,)]})
    cache = _make_cache(ch)
    assert cache.search("") == {1, 2}
    assert ch.ensure_calls == 0
    assert ch.ajax_queries == []


def test_search_getting_ids_row_order_and_list():
    """真值顺序是 View._map（默认 id 升序；db.sort() 后当前排序），非 data 行序。"""
    from calibre.db.legacy import LibraryDatabase

    calls = []

    def fake_search(query, restriction=""):
        calls.append((query, restriction))
        return {3, 1}

    class _Data:
        _rows = [[3], [1], [2]]

        def _ensure_rows(self):
            pass

    lib = object.__new__(LibraryDatabase)
    lib.channel = _MetaChannel()
    lib.channel.field_map = lambda: {"id": 0}
    lib.data = _Data()
    lib._cache = type("_C", (), {"search": staticmethod(fake_search)})()
    # restriction + query：委托 Cache.search，结果按当前行序（View._map）返回 list
    assert LibraryDatabase.search_getting_ids(
        lib, "tag:x", "author:Y") == [3, 1]
    assert calls == [("tag:x", "author:Y")]
    # q 与 restriction 都空 → 全部 id（当前行序），不触发搜索
    calls.clear()
    assert LibraryDatabase.search_getting_ids(lib, "", "") == [3, 1, 2]
    assert calls == []
    # 只有 restriction 时 q 传空串给 Cache.search（Cache 内部只用 restriction）
    assert LibraryDatabase.search_getting_ids(lib, "", "tag:y") == [3, 1]
    assert calls == [("", "tag:y")]
