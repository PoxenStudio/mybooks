# -*- coding: utf-8 -*-
"""shim 契约回归（离线，不需要 calibre 安装 / 不联网）。

覆盖四处与真 calibre 返回类型/语义不符或需要锁定的 API：
- `calibre.guess_type` 必须返回 `(mimetype, encoding)` 二元组
  （mybooks webserver/handlers/opds.py:315 取 `[0]` 作 acquisition link type）；
- 元数据插件必须具备 `cached_cover_url_is_reliable` / `get_cached_cover_url`
  （webserver/plugins/meta/calibre/api.py:126-127 按 flag 赋值，plugin.py:64
  无条件读取；flag 退回 False 会让 search_best 以 AttributeError 收场）；
- `identify()` 必须把 `allowed_plugins` 透传成 `--allowed-plugin`，否则任意源的
  结果会被调用方误标为 Google/Amazon；显式空集合 = 一个插件都不允许；
- `_html4_parse` 必须返回 lxml 元素（opds.py:235-237 直接放进 Atom feed）。
"""
import codecs
import importlib.util
import os
import subprocess
import sys
import types

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # desktop/
WORKTREE = os.path.dirname(REPO)
sys.path.insert(0, os.path.join(REPO, "shim"))
if WORKTREE not in sys.path:
    sys.path.append(WORKTREE)

from calibre import guess_type  # noqa: E402
from calibre.customize.ui import metadata_plugins  # noqa: E402
from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402
from calibre.ebooks.metadata.sources import identify as identify_mod  # noqa: E402
from calibre.ebooks.oeb.parse_utils import _html4_parse  # noqa: E402


# ---------- A. guess_type 返回二元组 ----------

def test_guess_type_returns_two_tuple():
    assert guess_type("a.epub") == ("application/epub+zip", None)
    assert guess_type("a.epub")[0] == "application/epub+zip"  # OPDS 用法
    mt, enc = guess_type("https://example.com/books/BOOK.EPUB?token=abc")
    assert mt == "application/epub+zip" and enc is None
    # 大写 scheme + query + fragment 由 Python 3.13 mimetypes 自行处理
    assert guess_type("HTTPS://example.com/A.EPUB?x=1#f") == (
        "application/epub+zip", None)
    assert guess_type("a.tar.gz") == ("application/x-tar", "gzip")
    assert guess_type("a.mobi")[0] == "application/x-mobipocket-ebook"
    assert guess_type("a.unknownext") == (None, None)
    assert guess_type("epub") == (None, None)  # 裸格式名 = 真值 (None, None)
    assert guess_type("a.") == (None, None)
    assert guess_type("") == (None, None)
    assert guess_type(None) == (None, None)


# ---------- B. 插件封面 API + 消费方回归 ----------

def test_all_identify_plugins_expose_cached_cover_url_api():
    plugins = metadata_plugins({"identify"})
    assert plugins
    for plugin in plugins:
        # 每个 identify 插件都有完整接口（不只挑 Amazon/Google 断言）
        assert isinstance(plugin.cached_cover_url_is_reliable, bool)
        assert callable(plugin.get_cached_cover_url)
        assert plugin.get_cached_cover_url({"isbn": "9787532746323"}) is None
        assert plugin.get_cached_cover_url() is None

    by_name = {p.name: p for p in plugins}
    # 真值：Source 基类默认 True（base.py:217），Google 覆写 False
    # （google.py:215）；shim 不缓存封面 URL，get_cached_cover_url 恒 None。
    assert by_name["Amazon.com"].cached_cover_url_is_reliable is True
    assert by_name["Google"].cached_cover_url_is_reliable is False
    assert "Google Books" not in by_name  # 真插件名 = "Google"


def test_search_best_survives_without_cached_cover_url(monkeypatch):
    """消费方级回归（P1）：真实走 mybooks 的 search_best 链路。

    api.py:126-127 仅在 amazon flag 为 True 时给 result.cover_url 赋值，
    plugin.py:64 却无条件读取。flag=False 时 shim Metadata 的 __getattr__
    抛 AttributeError，search_best 被 except 吞掉返回 None（自动元数据填充
    静默失效）——本测试在 flag 退回 False 时必然失败。
    """
    try:
        from webserver.plugins.meta.calibre import api as meta_api
        from webserver.plugins.meta.calibre.plugin import CalibreMetaPlugin
    except ModuleNotFoundError as exc:
        # 仅顶层 webserver 包不存在时 skip；webserver 内部模块缺失必须失败。
        missing_top = exc.name == "webserver"
        missing_pkg = importlib.util.find_spec("webserver") is None
        if missing_top or missing_pkg:
            pytest.skip("webserver 不可导入: %s" % exc)
        raise

    def fake_identify(cls, **kwargs):
        return [Metadata("到灯塔去", ["Unknown"])]

    monkeypatch.setattr(meta_api.CalibreMetadataApi, "_identify",
                        classmethod(fake_identify))
    plugin = CalibreMetaPlugin()
    monkeypatch.setattr(plugin, "_selected_sources",
                        lambda sources=None: ["amazon"])
    best = plugin.search_best(Metadata("到灯塔去"))
    assert best is not None
    assert best.cover_url is None
    assert best.cover_data is None


class _FakeProc:
    def __init__(self, returncode=0,
                 stdout=b"Title: Probe Book\nAuthor(s): A & B\n",
                 stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _install_fake_cli(monkeypatch, proc=None):
    """拦掉 fetch-ebook-metadata 子进程，返回捕获的 argv。"""
    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = list(args)
        calls["kwargs"] = kwargs
        return proc or _FakeProc()

    monkeypatch.setattr(identify_mod, "_fetch_bin",
                        lambda: "fetch-ebook-metadata")
    monkeypatch.setattr(identify_mod, "subprocess", types.SimpleNamespace(
        run=fake_run,
        DEVNULL=subprocess.DEVNULL,
        CREATE_NO_WINDOW=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ))
    from calibre._shim import channel

    monkeypatch.setattr(channel, "_calibre_child_env", lambda: {})
    return calls


class _CaptureLog:
    def __init__(self):
        self.infos = []
        self.warnings = []

    def info(self, *args, **kwargs):
        self.infos.append(args)

    def warning(self, *args, **kwargs):
        self.warnings.append(args)


def test_identify_forwards_allowed_plugins_and_identifiers(monkeypatch):
    calls = _install_fake_cli(monkeypatch)
    out = identify_mod.identify(
        identifiers={"isbn": "9781473517714", "asin": "B0082BAJA0"},
        allowed_plugins={"Amazon.com"}, timeout=5)
    args = calls["args"]
    assert args[0] == "fetch-ebook-metadata"
    assert "--allowed-plugin" in args
    assert args[args.index("--allowed-plugin") + 1] == "Amazon.com"
    assert "--identifier" in args
    assert args[args.index("--identifier") + 1] == "asin:B0082BAJA0"
    # isbn 走 --isbn，不再重复走 --identifier
    assert "--isbn" in args and "9781473517714" in args
    assert "isbn:9781473517714" not in args
    assert len(out) == 1 and out[0].title == "Probe Book"


def test_identify_allowed_plugins_none_and_single_str(monkeypatch):
    calls = _install_fake_cli(monkeypatch)
    # None：不过滤，不传 --allowed-plugin；空值 identifier 不传
    identify_mod.identify(title="X", allowed_plugins=None, timeout=5,
                          identifiers={"asin": ""})
    args = calls["args"]
    assert "--allowed-plugin" not in args
    assert "--identifier" not in args
    # 单个字符串也接受
    identify_mod.identify(title="X", allowed_plugins="Google", timeout=5)
    args = calls["args"]
    assert args[args.index("--allowed-plugin") + 1] == "Google"


def test_identify_empty_allowed_plugins_returns_without_spawn(monkeypatch):
    """显式空集合 = 一个插件都不允许（真 calibre 会过滤到 0 个插件）。"""
    calls = _install_fake_cli(monkeypatch)
    for empty in (set(), [], ["", "  "]):
        log = _CaptureLog()
        assert identify_mod.identify(
            title="X", allowed_plugins=empty, timeout=5, log=log) == []
        assert log.infos  # 记录跳过原因
    assert "args" not in calls  # 一次都没 spawn CLI


def test_identify_authors_use_authors_to_string_escaping(monkeypatch):
    calls = _install_fake_cli(monkeypatch)
    identify_mod.identify(title="X", authors=["A&B", 3, ""], timeout=5)
    args = calls["args"]
    # authors_to_string 把名字内的 & 转义为 &&（CLI 的 string_to_authors 还原）
    assert args[args.index("--authors") + 1] == "A&&B & 3"
    # 单个字符串按一个作者处理（同样做 & 转义）
    identify_mod.identify(title="X", authors="A&B", timeout=5)
    args = calls["args"]
    assert args[args.index("--authors") + 1] == "A&&B"


def test_identify_parses_escaped_authors_from_cli(monkeypatch):
    # CLI 输出是 authors_to_string 形态：&& 表示作者名内的字面 &
    stdout = b"Title: Probe Book\nAuthor(s): A && B & C\n"
    _install_fake_cli(monkeypatch, _FakeProc(stdout=stdout))
    out = identify_mod.identify(title="X", timeout=5)
    assert out and out[0].authors == ["A & B", "C"]

    stdout = b"Title: Probe Book\nAuthor(s): A & B\n"
    _install_fake_cli(monkeypatch, _FakeProc(stdout=stdout))
    out = identify_mod.identify(title="X", timeout=5)
    assert out and out[0].authors == ["A", "B"]


def test_identify_nonzero_exit_returns_empty_and_logs(monkeypatch):
    calls = _install_fake_cli(
        monkeypatch,
        _FakeProc(returncode=1, stdout=b"", stderr=b"mock stderr text"))
    log = _CaptureLog()
    assert identify_mod.identify(title="X", timeout=5, log=log) == []
    assert "args" in calls  # 确实 spawn 了
    assert log.warnings  # 失败路径有日志
    rendered = " ".join(str(a) for a in log.warnings[0])
    assert "mock stderr text" in rendered


# ---------- C. _html4_parse 返回 lxml 元素 ----------

def test_html4_parse_returns_lxml_element():
    from lxml import etree

    root = _html4_parse(b"<div><p>x &nbsp; y</p></div>")
    assert isinstance(root, etree._Element)
    assert root.tag == "div"
    assert not type(root).__module__.startswith("bs4")
    assert etree.tostring(root).startswith(b"<div")
    assert "x" in root.text_content()
    assert isinstance(_html4_parse("<div>t</div>"), etree._Element)
    # 无编码声明的 UTF-8 bytes 回退 UTF-8/replace（lxml 默认按 Latin-1）
    assert _html4_parse('<div>中文</div>'.encode("utf-8")).text_content() == "中文"
    # mybooks opds.py 的真实形态：etree.tostring(..., encoding="utf-8")
    opds_bytes = etree.tostring(
        etree.fromstring('<div><p>中文</p></div>'.encode("utf-8")),
        encoding="utf-8")
    assert _html4_parse(opds_bytes).text_content() == "中文"
    # 带 meta charset 声明的 GBK：交给 lxml 按声明解码
    gbk = ('<html><head><meta charset="gbk"></head><body>'
           '<div>中文</div></body></html>').encode("gbk")
    assert "中文" in _html4_parse(gbk).text_content()
    # http-equiv Content-Type 声明
    gbk_http = ('<html><head><meta http-equiv="Content-Type" '
                'content="text/html; charset=gbk"></head><body>'
                '<div>中文</div></body></html>').encode("gbk")
    assert "中文" in _html4_parse(gbk_http).text_content()
    # XML 声明：按声明编码解码成 str 后解析
    gbk_xml = ('<?xml version="1.0" encoding="gbk"?>'
               '<div>中文</div>').encode("gbk")
    assert "中文" in _html4_parse(gbk_xml).text_content()
    # UTF-8 BOM 声明
    bom_utf8 = codecs.BOM_UTF8 + '<div>中文</div>'.encode("utf-8")
    assert "中文" in _html4_parse(bom_utf8).text_content()
    # str 带 encoding 声明：lxml 拒收，去掉声明后按已解码文本解析
    assert _html4_parse(
        '<?xml version="1.0" encoding="gbk"?><div>中文</div>'
    ).text_content() == "中文"
    # 空/纯空白是有意偏离：真 7.6 抛 ParserError("Document is empty")，
    # shim 返回空 <div> 保持 opds 的 append 语义。
    for empty in ("", "   ", b""):
        div = _html4_parse(empty)
        assert isinstance(div, etree._Element)
        assert div.tag == "div"
        assert not div.text
        assert len(div) == 0


def test_html4_parse_ignores_fake_meta_charset_in_attributes_and_comments():
    from lxml import etree

    # 无声明 UTF-8：content 属性值里的伪 charset 不应触发解码路径
    desc = ('<meta name="description" content="foo charset=gbk">'
            '<div>中文</div>').encode("utf-8")
    root = _html4_parse(desc)
    assert isinstance(root, etree._Element)
    assert root.text_content() == "中文"
    # content 里有 charset 但不是 http-equiv=content-type，同样不认
    desc_no_equiv = ('<meta name="description" '
                     'content="text/html; charset=gbk">'
                     '<div>中文</div>').encode("utf-8")
    assert _html4_parse(desc_no_equiv).text_content() == "中文"
    # HTML 注释里的伪 meta 声明应被跳过
    commented = ('<!-- <meta charset="gbk"> --><div>中文</div>'
                 ).encode("utf-8")
    root = _html4_parse(commented)
    assert isinstance(root, etree._Element)
    assert root.text_content() == "中文"


def test_html4_parse_decodes_trailing_meta_charset():
    # meta 在片段尾部也要按声明显式解码（lxml 自身不会读尾部 meta）
    gbk_tail = ('<div>中文</div><meta charset="gbk">').encode("gbk")
    assert "中文" in _html4_parse(gbk_tail).text_content()
    gbk_tail_http = ('<div>中文</div>'
                     '<meta http-equiv="Content-Type" '
                     'content="text/html; charset=gbk">').encode("gbk")
    assert "中文" in _html4_parse(gbk_tail_http).text_content()


def test_html4_parse_bom_only_is_empty():
    from lxml import etree

    for bom in (codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE,
                codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE):
        div = _html4_parse(bom)
        assert isinstance(div, etree._Element)
        assert div.tag == "div"
        assert not div.text
        assert len(div) == 0


def test_html4_parse_serializes_inside_atom_content():
    from lxml import etree

    root = _html4_parse(
        b'<div xmlns="http://www.w3.org/1999/xhtml"><p>x</p></div>')
    # xmlns 原样保留（HTML 解析器按普通属性处理）
    assert root.get("xmlns") == "http://www.w3.org/1999/xhtml"
    # opds.py 的 E.content(extra, type="xhtml") 语义：append 后整体可序列化
    content = etree.SubElement(etree.Element("entry"), "content", type="xhtml")
    content.append(root)
    data = etree.tostring(content)
    assert b'type="xhtml"' in data
    assert b"<div" in data
    etree.fromstring(data)  # 序列化结果可被 XML 重解析
