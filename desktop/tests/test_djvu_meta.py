# -*- coding: utf-8 -*-
"""DjVu 内嵌元数据直读（backend 的 djvu_rs）与 get_file_type_metadata 集成。"""
import io
import os
import struct
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

djvu_rs = pytest.importorskip("djvu_rs")

from calibre._shim.djvu_meta import read_metadata  # noqa: E402
from calibre.customize.ui import get_file_type_metadata  # noqa: E402


def _make_djvu(width=60, height=80, dpi=100):
    """最小可渲染 DjVu（INFO 块；mybooks 插件测试同款构造）。"""
    info = (struct.pack(">HHBB", width, height, 26, 0)
            + struct.pack("<H", dpi) + bytes([22, 1]))
    body = b"DJVU" + b"INFO" + struct.pack(">I", len(info)) + info
    return b"AT&TFORM" + struct.pack(">I", len(body)) + body


def _sample_djvu():
    editor = djvu_rs.Editor.from_bytes(_make_djvu())
    editor.set_metadata({
        "title": "测试标题",
        "author": "张三 & 李四",
        "subject": "<p>第一段 &amp; <b>加粗</b></p><p>第二段</p>",
        "publisher": "某出版社",
        "year": "2021",
        "keywords": "历史, 扫描",
        "extra": [
            ("isbn", "9787111111115"),
            ("series", "丛书"),
            ("series_index", "2.5"),
            ("language", "zh"),
            ("identifier:douban", "123456"),
        ],
    })
    return editor.to_bytes()


def test_read_djvu_metadata():
    mi = read_metadata(io.BytesIO(_sample_djvu()))
    assert mi.title == "测试标题"
    assert mi.authors == ["张三", "李四"]
    assert mi.publisher == "某出版社"
    assert mi.tags == ["历史", "扫描"]
    # 与上游 mybooks djvu_meta 插件一致：subject 原样保留（HTML 由展示层处理）
    assert mi.comments == "<p>第一段 &amp; <b>加粗</b></p><p>第二段</p>"
    assert mi.pubdate is not None and mi.pubdate.year == 2021
    assert mi.series == "丛书" and mi.series_index == 2.5
    assert mi.languages == ["zho"]
    ids = mi.get_identifiers()
    assert ids["isbn"] == "9787111111115" and ids["douban"] == "123456"
    fmt, data = mi.cover_data
    assert fmt == "jpeg" and data.startswith(b"\xff\xd8")


def test_read_djvu_quick_skips_cover():
    mi = read_metadata(io.BytesIO(_sample_djvu()), quick=True)
    assert mi.title == "测试标题"
    assert not mi.cover_data[1]


def test_read_djvu_invalid_bytes():
    mi = read_metadata(io.BytesIO(b"not a djvu"))
    assert mi.is_null("title")


def test_get_file_type_metadata_djvu_path(tmp_path):
    path = tmp_path / "book.djvu"
    path.write_bytes(_sample_djvu())
    with open(path, "rb") as stream:
        mi = get_file_type_metadata(stream, "djvu")
    assert mi.title == "测试标题" and mi.authors == ["张三", "李四"]
    assert mi.cover_data[1].startswith(b"\xff\xd8")
