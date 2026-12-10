# -*- coding: utf-8 -*-
"""TXT→EPUB 集成测试：仅在有真实 calibre 的环境运行（CI 的 vendor 7.6）。

普通单测用假的 ebook-convert；这里验证 frozen/CI 环境下 calibre 子进程的
实际启动、配置目录和输出文件形状。
"""
import os
import sys
import types

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))

import desktop_audio  # noqa: E402

CALIBRE = (
    os.environ.get("SHIM_CALIBRE_BIN")
    or os.environ.get("MYBOOKS_CALIBRE_DIR")
    or ""
)
CONVERTER = os.path.join(CALIBRE, "ebook-convert.exe") if CALIBRE else ""

pytestmark = pytest.mark.skipif(
    not os.path.isfile(CONVERTER),
    reason="需要真实 calibre（SHIM_CALIBRE_BIN/MYBOOKS_CALIBRE_DIR）",
)


def test_txt_to_epub_with_real_calibre(tmp_path):
    txt = tmp_path / "book.txt"
    txt.write_text(
        "第一章 开始\n\n这是第一段。\n\n第二章 继续\n\n这是第二段。\n",
        encoding="utf-8",
    )
    layout = types.SimpleNamespace(
        data_dir=str(tmp_path / "data"), calibre_dir=CALIBRE)
    out = desktop_audio._reader_epub_path(
        layout, {"id": 101, "fmt_txt": str(txt)})
    assert os.path.isfile(out)
    assert os.path.getsize(out) > 0
    with open(out, "rb") as f:
        assert f.read(2) == b"PK"  # EPUB is a zip
