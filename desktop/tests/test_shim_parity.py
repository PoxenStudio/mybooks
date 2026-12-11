# -*- coding: utf-8 -*-
"""shim 单测（离线，不需要 calibre 安装）。

A 区纯函数 + SortKey/SortKeyGenerator 语义 + 门面行为。
涉及真实 calibre-server 的冒烟见 test_shim_smoke.py（有夹具库才跑）。
"""
import datetime
import os
import sys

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
