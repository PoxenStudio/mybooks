# -*- coding: utf-8 -*-
"""API 面 review 回归：流写回、smart_update 封面/多值、Metadata 默认值、
can_set_metadata 矩阵。

流 round-trip 依赖本机 calibre bin 与 fixture epub（缺失自动 skip）。
"""
import io
import os
import shutil
import sys
import tempfile

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPIKE = os.path.join(os.path.dirname(REPO), "_spike-lib")
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre.customize.ui import can_set_metadata  # noqa: E402
from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402
from calibre.ebooks.metadata.meta import get_metadata, set_metadata  # noqa: E402

_CALIBRE_BIN = os.environ.get("SHIM_CALIBRE_BIN", r"C:\Program Files\Calibre2")
_BOOKS = os.environ.get("MYBOOKS_TEST_BOOKS") or os.path.join(_SPIKE, "fixture-books")
_FIXTURE = os.path.join(_BOOKS, "到灯塔去.epub")
_HAS_CALIBRE = os.path.isfile(os.path.join(_CALIBRE_BIN, "ebook-meta.exe"))
_HAS_FIXTURE = os.path.isfile(_FIXTURE)


def test_metadata_defaults():
    mi = Metadata("X")
    assert mi.authors == ["Unknown"]
    assert mi.author_sort == "Unknown"
    assert Metadata("X", []).authors == ["Unknown"]


def test_smart_update_copies_cover_and_replace_semantics():
    dst = Metadata("Old", ["A"])
    dst.tags = ["OldTag"]
    dst.user_metadata = {}
    src = Metadata("New", ["B"])
    src.tags = ["newtag"]
    src.cover_data = ("jpeg", b"x" * 2048)
    dst.smart_update(src)
    assert dst.title == "New"
    assert dst.authors == ["B"]
    assert dst.cover_data == src.cover_data
    assert dst.tags == ["OldTag", "newtag"]

    dst2 = Metadata("Old", ["A"])
    dst2.tags = ["OldTag"]
    dst2.smart_update(src, replace_metadata=True)
    assert dst2.tags == ["newtag"]
    assert dst2.cover_data == src.cover_data


def test_smart_update_user_metadata_merge():
    src = Metadata("New", ["B"])
    src.set_user_metadata("#category", {"datatype": "text", "is_multiple": True})
    src.set("#category", ["甲"])
    dst = Metadata("Old", ["A"])
    dst.set_user_metadata("#category", {"datatype": "text", "is_multiple": True})
    dst.set("#category", ["乙"])
    dst.smart_update(src)
    assert dst.get("#category") == ["乙", "甲"]
    dst.smart_update(src, replace_metadata=True)
    assert dst.get("#category") == ["甲"]


def test_can_set_metadata_matrix():
    for fmt in ("epub", "azw3", "mobi", "azw", "pdf", "fb2", "rtf", "odt",
                "htmlz", "docx", "pdb"):
        assert can_set_metadata(fmt) is True, fmt
    for fmt in ("txt", "cbz", "djvu", "uvz", "lit", "html"):
        assert can_set_metadata(fmt) is False, fmt


@pytest.mark.skipif(not (_HAS_CALIBRE and _HAS_FIXTURE),
                    reason="需要 calibre bin 与 fixture epub")
def test_set_metadata_stream_writes_back_to_real_file():
    tmp = tempfile.mkdtemp(prefix="stream-meta-")
    path = os.path.join(tmp, "book.epub")
    try:
        shutil.copyfile(_FIXTURE, path)
        with open(path, "rb") as f:
            mi = get_metadata(f, stream_type="epub")
        mi.title = "流写回标题"
        with open(path, "rb+") as f:
            set_metadata(f, mi, stream_type="epub")
        with open(path, "rb") as f:
            got = get_metadata(f, stream_type="epub")
        assert got.title == "流写回标题"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.mark.skipif(not (_HAS_CALIBRE and _HAS_FIXTURE),
                    reason="需要 calibre bin 与 fixture epub")
def test_get_metadata_restores_stream_position():
    tmp = tempfile.mkdtemp(prefix="pos-meta-")
    path = os.path.join(tmp, "book.epub")
    try:
        shutil.copyfile(_FIXTURE, path)
        with open(path, "rb") as f:
            f.seek(7)
            get_metadata(f, stream_type="epub")
            assert f.tell() == 7
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.mark.skipif(not (_HAS_CALIBRE and _HAS_FIXTURE),
                    reason="需要 calibre bin 与 fixture epub")
def test_set_metadata_bytesio_writes_back_buffer():
    with open(_FIXTURE, "rb") as f:
        data = f.read()
    stream = io.BytesIO(data)
    mi = get_metadata(io.BytesIO(data), stream_type="epub")
    mi.title = "BytesIO 写回"
    set_metadata(stream, mi, stream_type="epub")
    got = get_metadata(io.BytesIO(stream.getvalue()), stream_type="epub")
    assert got.title == "BytesIO 写回"
