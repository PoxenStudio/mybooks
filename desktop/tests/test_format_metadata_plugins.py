# -*- coding: utf-8 -*-
"""D 区格式插件元数据：cbz/djvu/uvz 插件注册 + ebook-meta 桥 round-trip。

mybooks 的扫描版格式（cbz/djvu/uvz）走
`calibre.customize.ui.get_file_type_metadata(stream, fmt)`；桌面端把上游
`calibre/plugins` 构建出的 zip 注册到 calibre 配置（customize.py.json）后，
ebook-meta 子进程就能加载这些 MetadataReaderPlugin。本测试用合成 CBZ
（ComicInfo.xml + 一页图片）验证标题/作者/系列/标签/封面全链路。

依赖：本机 calibre bin（SHIM_CALIBRE_BIN / D:/download/calibre）+ 上游克隆的
calibre/plugins 源码（MYBOOKS_CLONE 指向克隆根；缺失自动 skip）。
"""
import io
import json
import os
import subprocess
import sys
import zipfile

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKSPACE = os.path.dirname(REPO)
sys.path.insert(0, os.path.join(REPO, "shim"))

_DEFAULT_CLONE = WORKSPACE if os.path.isdir(
    os.path.join(WORKSPACE, "webserver")) else os.path.join(
    WORKSPACE, "mybooks源码", "mybooks-latest")
CLONE = os.environ.get("MYBOOKS_CLONE", _DEFAULT_CLONE)
PLUGIN_SRC = os.path.join(CLONE, "calibre", "plugins")
CALIBRE_BIN = os.environ.get("SHIM_CALIBRE_BIN", r"D:\download\calibre")

pytestmark = pytest.mark.skipif(
    not os.path.isfile(os.path.join(PLUGIN_SRC, "build.py"))
    or not os.path.isfile(os.path.join(CALIBRE_BIN, "ebook-meta.exe")),
    reason="需要上游 calibre/plugins 源码与 calibre bin",
)


@pytest.fixture(scope="module")
def plugin_zips(tmp_path_factory):
    out = tmp_path_factory.mktemp("mybooks-calibre-plugins")
    proc = subprocess.run(
        [sys.executable, os.path.join(PLUGIN_SRC, "build.py"),
         "--out", str(out)],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    zips = sorted(p for p in out.iterdir() if p.suffix == ".zip")
    assert zips
    return str(out)


def _make_cbz(path):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (48, 64), (30, 120, 200)).save(buf, "JPEG")
    comic = """<?xml version="1.0" encoding="utf-8"?>
<ComicInfo xmlns:xsd="http://www.w3.org/2001/XMLSchema"
           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <Title>插件探针标题</Title><Series>插件探针系列</Series><Number>3</Number>
  <Writer>插件探针作者</Writer><Publisher>插件探针出版社</Publisher>
  <Genre>科幻,冒险</Genre><Summary>cbz 元数据插件探针</Summary>
  <Year>2024</Year><Month>3</Month><Day>2</Day><LanguageISO>zh</LanguageISO>
  <Pages><Page Image="0" Type="FrontCover" /></Pages>
</ComicInfo>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ComicInfo.xml", comic)
        zf.writestr("001.jpg", buf.getvalue())


def test_cbz_plugin_metadata(plugin_zips, tmp_path, monkeypatch):
    cfg = tmp_path / "calibre-config"
    cache = tmp_path / "calibre-cache"
    monkeypatch.setenv("SHIM_CALIBRE_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("SHIM_CALIBRE_CACHE_DIR", str(cache))
    monkeypatch.setenv("SHIM_CALIBRE_PLUGINS_DIR", plugin_zips)

    from calibre._shim.channel import ensure_metadata_plugins

    names = ensure_metadata_plugins()
    assert "cbz_meta_reader" in names
    cfg_file = cfg / "customize.py.json"
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    entry = data["plugins"]["cbz_meta_reader"]
    assert entry.endswith("cbz_meta_reader.zip")
    assert os.path.isfile(entry)

    # 幂等：重复调用不再重写配置
    stamp = cfg_file.stat().st_mtime_ns
    assert ensure_metadata_plugins() == names
    assert cfg_file.stat().st_mtime_ns == stamp

    cbz = tmp_path / "probe.cbz"
    _make_cbz(cbz)

    from calibre.customize.ui import get_file_type_metadata

    with open(cbz, "rb") as stream:
        mi = get_file_type_metadata(stream, "cbz")
    assert mi.title == "插件探针标题"
    assert mi.authors == ["插件探针作者"]
    assert mi.series == "插件探针系列"
    assert mi.series_index == 3.0
    assert mi.tags == ["科幻", "冒险"]
    assert mi.publisher == "插件探针出版社"
    assert "cbz 元数据插件探针" in (mi.comments or "")
    assert mi.cover_data and mi.cover_data[1]


def test_no_plugins_returns_empty(tmp_path, monkeypatch):
    """插件源为空时必须回空 Metadata（保留 mybooks 文件名编目兜底）。"""
    empty = tmp_path / "empty-plugins"
    empty.mkdir()
    monkeypatch.setenv("SHIM_CALIBRE_CONFIG_DIR", str(tmp_path / "cfg2"))
    monkeypatch.setenv("SHIM_CALIBRE_CACHE_DIR", str(tmp_path / "cache2"))
    monkeypatch.setenv("SHIM_CALIBRE_PLUGINS_DIR", str(empty))

    from calibre.customize.ui import get_file_type_metadata

    mi = get_file_type_metadata(io.BytesIO(b"not a real cbz"), "cbz")
    assert mi.title == "Unknown"
    assert not mi.series
    assert not mi.cover_data[1]
