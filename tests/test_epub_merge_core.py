# -*- coding: utf-8 -*-
"""epub_merge 核心单元测试（standalone：epub_merge_lib 无 webserver 依赖，直接可测）。

运行：在本文件夹根目录执行 `python -m pytest tests/test_epub_merge_core.py -q`。
当前为 Phase A 范围：读取 / 定位 / 解码 / 分析 / ISBN / 简介组合。
"""
import io
import os
import re
import shutil
import struct
import sys
import tempfile
import tracemalloc
import unittest
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

TMP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TMP_ROOT, "webserver", "toolbox"))

import epub_merge_lib as lib  # noqa: E402


def _build_opf(title, authors, docs, ncx=True, publisher="测试社",
               languages=("zho",), identifiers=None, resources=None):
    """组装最小 OPF。docs: [(id, href, media-type)]；spine 顺序即 docs 顺序。
    resources: 仅进 manifest 不进 spine 的资源 [(id, href, media-type)]。"""
    manifest = []
    for iid, href, mt in docs:
        manifest.append(
            '<item id="%s" href="%s" media-type="%s"/>' % (iid, href, mt))
    for iid, href, mt in (resources or []):
        manifest.append(
            '<item id="%s" href="%s" media-type="%s"/>' % (iid, href, mt))
    if ncx:
        manifest.append(
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
    spine = "".join('<itemref idref="%s"/>' % iid for iid, _h, _m in docs)
    idents = ""
    for scheme, value in (identifiers or {}).items():
        idents += '<dc:identifier opf:scheme="%s">%s</dc:identifier>' % (scheme, value)
    authors_xml = "".join(
        '<dc:creator opf:role="aut">%s</dc:creator>' % a for a in authors)
    langs_xml = "".join("<dc:language>%s</dc:language>" % lang for lang in languages)
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid">'
        "<metadata>"
        '<dc:identifier id="uid">test-uid</dc:identifier>' + idents +
        "<dc:title>%s</dc:title>" % title + authors_xml +
        "<dc:publisher>%s</dc:publisher>" % publisher + langs_xml +
        "</metadata>"
        "<manifest>%s</manifest>" % "".join(manifest) +
        '<spine toc="ncx">%s</spine>' % spine +
        "</package>")


def _build_ncx(title, navpoints):
    """navpoints: [(play_order_src, label)]。"""
    items = "".join(
        '<navPoint id="np%d"><navLabel><text>%s</text></navLabel>'
        '<content src="%s"/></navPoint>' % (i, label, src)
        for i, (src, label) in enumerate(navpoints, 1))
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        "<head></head>"
        "<docTitle><text>%s</text></docTitle>" % title +
        "<navMap>%s</navMap></ncx>" % items)


def _make_epub(files: dict) -> bytes:
    """按 {zip名: bytes} 打包（mimetype 首项 STORED）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), files.get(
            "mimetype", b"application/epub+zip"), compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            if name != "mimetype":
                zf.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _make_min_epub(title="卷一", authors=("作者A",), n_docs=2, with_ncx=True,
                   publisher="测试社", identifiers=None, opf_dir="OEBPS",
                   mark=""):
    """构造最小合法 EPUB。mark 非空时写入正文/CSS 作区分标记。返回 bytes。"""
    container = (
        '<?xml version="1.0"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="%s/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>') % opf_dir
    docs = [("ch%d" % i, "ch%d.xhtml" % i, "application/xhtml+xml")
            for i in range(1, n_docs + 1)]
    opf = _build_opf(title, authors, docs, ncx=with_ncx, publisher=publisher,
                     identifiers=identifiers,
                     resources=[("css", "style.css", "text/css")])
    files = {
        "META-INF/container.xml": container.encode("utf-8"),
        "%s/content.opf" % opf_dir: opf.encode("utf-8"),
    }
    for i in range(1, n_docs + 1):
        files["%s/ch%d.xhtml" % (opf_dir, i)] = (
            "<html><body><p>第%d章正文%s</p></body></html>" % (i, mark)).encode("utf-8")
    css = "p { color: red; }" if not mark else "p.mark-%s { color: red; }" % mark
    files["%s/style.css" % opf_dir] = css.encode("utf-8")
    if with_ncx:
        nav = [("ch%d.xhtml" % i, "第%d章" % i) for i in range(1, n_docs + 1)]
        files["%s/toc.ncx" % opf_dir] = _build_ncx(title, nav).encode("utf-8")
    return _make_epub(files)


class TestZipReading(unittest.TestCase):
    def test_valid_reads_all(self):
        entries = lib._read_zip_entries(_make_min_epub())
        self.assertIn("mimetype", entries)
        self.assertIn("OEBPS/ch1.xhtml", entries)
        self.assertIn("OEBPS/style.css", entries)

    def test_bad_zip_raises(self):
        with self.assertRaises(ValueError):
            lib._read_zip_entries(b"not a zip at all")

    def test_traversal_entries_skipped(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", b"<container/>")
            zf.writestr("../../evil.txt", b"evil")
            zf.writestr("/abs.txt", b"abs")
        entries = lib._read_zip_entries(buf.getvalue())
        self.assertIn("META-INF/container.xml", entries)
        self.assertNotIn("../../evil.txt", entries)
        self.assertNotIn("/abs.txt", entries)

    def test_entries_limit(self):
        data = _make_min_epub(n_docs=3)
        with self.assertRaises(ValueError):
            lib._read_zip_entries(data, max_entries=3)

    def test_declared_total_limit(self):
        data = _make_min_epub()
        with self.assertRaises(ValueError):
            lib._read_zip_entries(data, max_total=10)

    def test_no_single_input_cap(self):
        # 需求：不设单本上限（50MB+ 合集常见），总量上限仍生效
        self.assertFalse(hasattr(lib, "_ZIP_MAX_SINGLE"))
        data = _make_min_epub()
        lib._read_zip_entries(data, max_total=10 * 1024 * 1024)

    def test_read_meta_entries_only_meta(self):
        files = {
            "META-INF/container.xml": (
                '<?xml version="1.0"?><container version="1.0" '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" '
                'media-type="application/oebps-package+xml"/></rootfiles></container>'
            ).encode(),
        }
        data = _make_min_epub()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for n in ("OEBPS/content.opf", "OEBPS/ch1.xhtml", "OEBPS/style.css",
                      "OEBPS/toc.ncx"):
                files[n] = zf.read(n)
        files["OEBPS/font.ttf"] = b"\x00" * 100
        packed = _make_epub(files)
        meta, names_view = lib._read_meta_entries(packed)
        # 仅 container/OPF/NCX 解压内容，正文与资源只占名字
        self.assertIn("META-INF/container.xml", meta)
        self.assertIn("OEBPS/content.opf", meta)
        self.assertIn("OEBPS/toc.ncx", meta)
        self.assertNotIn("OEBPS/ch1.xhtml", meta)
        self.assertNotIn("OEBPS/style.css", meta)
        self.assertNotIn("OEBPS/font.ttf", meta)
        self.assertEqual(names_view["OEBPS/ch1.xhtml"], b"")
        self.assertIn("OEBPS/font.ttf", names_view)


class TestLiteAnalyze(unittest.TestCase):
    def test_lite_matches_full(self):
        data = _make_min_epub(title="卷一", authors=("作者A",), n_docs=2,
                              identifiers={"ISBN": "978-7-123-45678-9"})
        full = lib.analyze_epub(data)
        lite = lib.analyze_epub(data, lite=True)
        for key in ("title", "authors", "publisher", "languages", "isbns",
                    "spine_count", "toc_count", "size", "warnings"):
            self.assertEqual(full[key], lite[key], key)

    def test_lite_bad_zip_raises(self):
        with self.assertRaises(ValueError):
            lib.analyze_epub(b"garbage", lite=True)

    def test_lite_missing_container_raises(self):
        with self.assertRaises(ValueError):
            lib.analyze_epub(_make_epub({"x.txt": b"hi"}), lite=True)


class TestSpineFinding(unittest.TestCase):
    def test_spine_order(self):
        entries = lib._read_zip_entries(_make_min_epub(n_docs=3))
        spine = lib._find_spine_entries(entries)
        self.assertEqual(spine, ["OEBPS/ch1.xhtml", "OEBPS/ch2.xhtml", "OEBPS/ch3.xhtml"])

    def test_dot_and_dotdot_hrefs(self):
        data = _make_min_epub(n_docs=1)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
        opf = opf.replace('href="ch1.xhtml"', 'href="./Text/../ch1.xhtml"')
        files = {}
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if not info.is_dir() and info.filename != "OEBPS/content.opf":
                    files[info.filename] = zf.read(info.filename)
        files["OEBPS/content.opf"] = opf.encode("utf-8")
        entries = lib._read_zip_entries(_make_epub(files))
        self.assertEqual(lib._find_spine_entries(entries), ["OEBPS/ch1.xhtml"])

    def test_case_insensitive_match(self):
        data = _make_min_epub(n_docs=1)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
        opf = opf.replace('href="ch1.xhtml"', 'href="CH1.XHTML"')
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            files = {info.filename: zf.read(info.filename)
                     for info in zf.infolist() if not info.is_dir()}
        files["OEBPS/content.opf"] = opf.encode("utf-8")
        entries = lib._read_zip_entries(_make_epub(files))
        self.assertEqual(lib._find_spine_entries(entries), ["OEBPS/ch1.xhtml"])

    def test_missing_container_returns_empty(self):
        self.assertEqual(lib._find_spine_entries({"a": b"b"}), [])


class TestDecode(unittest.TestCase):
    def test_utf8(self):
        self.assertEqual(lib._decode("中文".encode("utf-8")), "中文")

    def test_gb18030_fallback(self):
        self.assertEqual(lib._decode("中文".encode("gb18030")), "中文")

    def test_replace_fallback(self):
        text = lib._decode(b"\xff\xff abc")
        self.assertIn("abc", text)

    def _with_fake_detector(self, decode_with_report):
        """注入假检测器（含 `utils` 父包，`__import__` 先导父包才查得到子模块）。
        返回供 with 语句用的 patcher。

        两个包路径都要替换：`webserver.toolbox.utils.encoding_detect` 是生产路径
        （clone 里真实存在，只替换 `utils.encoding_detect` 会被真实模块抢先命中），
        `utils.encoding_detect` 是 standalone 单测路径。
        """
        import sys
        import types
        from unittest import mock

        def _pkg(name):
            mod = types.ModuleType(name)
            mod.__path__ = []
            return mod

        def _fake(name):
            mod = types.ModuleType(name)
            mod.decode_with_report = decode_with_report
            return mod

        return mock.patch.dict(sys.modules, {
            "utils": _pkg("utils"),
            "utils.encoding_detect": _fake("utils.encoding_detect"),
            "webserver.toolbox.utils": _pkg("webserver.toolbox.utils"),
            "webserver.toolbox.utils.encoding_detect":
                _fake("webserver.toolbox.utils.encoding_detect"),
        })

    def test_detector_preferred_when_clean(self):
        # 站内检测器可用且判干净时优先采用（防 Big5 被 gb18030 静默错译）；
        # 用假模块验证接线，不依赖检测器真实质量
        with self._with_fake_detector(
                lambda data: ("DETECTOR", {"encoding": "big5", "garbage": False,
                                           "unrecoverable": False})):
            self.assertEqual(lib._decode("中文".encode("big5")), "DETECTOR")

    def test_detector_garbage_falls_back(self):
        # 检测器判垃圾时回退逐编码试解，不采用其输出
        with self._with_fake_detector(
                lambda data: ("GARBAGE", {"garbage": True,
                                          "unrecoverable": False})):
            self.assertEqual(lib._decode("中文".encode("gb18030")), "中文")

    def test_detector_non_gb_big5_pick_ignored(self):
        # 检测器偶把纯 GB 长文本判为 euc_kr（干净高置信）：只采纳 GB/Big5 系
        # 结论，其余回退试解，避免简体章节被永久写成韩文乱码
        with self._with_fake_detector(
                lambda data: ("한글", {"encoding": "euc_kr", "garbage": False,
                                      "unrecoverable": False,
                                      "confidence": 1.0})):
            self.assertEqual(lib._decode("中文".encode("gb18030")), "中文")


class TestAnalyze(unittest.TestCase):
    def test_fields(self):
        data = _make_min_epub(
            title="卷一", authors=("作者A", "作者B"), n_docs=2,
            identifiers={"ISBN": "978-7-123-45678-9"})
        info = lib.analyze_epub(data)
        self.assertEqual(info["title"], "卷一")
        self.assertEqual(info["authors"], ["作者A", "作者B"])
        self.assertEqual(info["publisher"], "测试社")
        self.assertEqual(info["languages"], ["zho"])
        self.assertEqual(info["isbns"], ["978-7-123-45678-9"])
        self.assertEqual(info["spine_count"], 2)
        self.assertEqual(info["toc_count"], 2)
        self.assertEqual(info["size"], len(data))
        self.assertEqual(info["warnings"], [])

    def test_no_ncx_warning(self):
        info = lib.analyze_epub(_make_min_epub(with_ncx=False))
        self.assertEqual(info["toc_count"], 0)
        self.assertIn(lib.WARN_NO_NCX, info["warnings"])

    def test_empty_input_raises(self):
        with self.assertRaises(ValueError):
            lib.analyze_epub(b"")

    def test_missing_container_raises(self):
        with self.assertRaises(ValueError):
            lib.analyze_epub(_make_epub({"x.txt": b"hi"}))

    def test_creator_role_filter(self):
        docs = [("ch1", "ch1.xhtml", "application/xhtml+xml")]
        opf = _build_opf("卷", ["作者A"], docs, ncx=False)
        opf = opf.replace(
            '<dc:creator opf:role="aut">作者A</dc:creator>',
            '<dc:creator opf:role="aut">作者A</dc:creator>'
            '<dc:creator opf:role="ill">插画B</dc:creator>')
        self.assertEqual(lib._parse_opf_meta(opf)["authors"], ["作者A"])
        # 无 role 声明时降级全收；全非 aut 时同样降级全收
        no_role = re.sub(r' opf:role="aut"', "", opf)
        self.assertEqual(lib._parse_opf_meta(no_role)["authors"], ["作者A"])
        only_ill = _build_opf("卷", [], docs, ncx=False).replace(
            "</metadata>",
            '<dc:creator opf:role="ill">插画B</dc:creator></metadata>')
        self.assertEqual(lib._parse_opf_meta(only_ill)["authors"], ["插画B"])


class TestIsbn(unittest.TestCase):
    def test_valid_13(self):
        self.assertTrue(lib.is_valid_isbn("978-7-123-45678-9"))

    def test_valid_13_spaces(self):
        self.assertTrue(lib.is_valid_isbn("978 7 123 45678 9"))

    def test_valid_10(self):
        self.assertTrue(lib.is_valid_isbn("7-123-45678-1"))

    def test_invalid(self):
        self.assertFalse(lib.is_valid_isbn("abc"))
        self.assertFalse(lib.is_valid_isbn("12345"))
        self.assertFalse(lib.is_valid_isbn(""))


class TestComposeDescription(unittest.TestCase):
    def test_basic(self):
        html_out = lib.compose_description(
            [{"title": "A", "comments": "<p>简介A</p>"},
             {"title": "B", "comments": ""}],
            isbns=["9780000000001"])
        self.assertNotIn("合集", html_out)  # 合集标题不再写入简介（书名栏已有）
        self.assertIn("【A】", html_out)
        self.assertIn("<p>简介A</p>", html_out)
        self.assertIn("【B】", html_out)
        self.assertIn("暂无简介", html_out)
        self.assertNotIn("ISBN", html_out)

    def test_item_title_escaped(self):
        html_out = lib.compose_description(
            [{"title": "<script>&<b>", "comments": "x"}])
        self.assertIn("【&lt;script&gt;&amp;&lt;b&gt;】", html_out)
        self.assertNotIn("<script>", html_out)

    def test_plain_text_comments_br(self):
        html_out = lib.compose_description(
            [{"title": "A", "comments": "第一行\n第二行"}])
        self.assertIn("第一行<br />第二行", html_out)

    def test_isbn_tail_multi(self):
        html_out = lib.compose_description(
            [{"title": "A", "comments": "x"}],
            isbns=["9780000000001", "9780000000002"])
        self.assertIn("ISBN：9780000000001 / 9780000000002", html_out)


class TestMakeCoverGrid(unittest.TestCase):
    """make_cover_grid：2026-10-25 重做——统一列宽无缝拼图，不裁切不变形。"""

    @staticmethod
    def _jpg(w, h, color):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (w, h), color).save(buf, "JPEG")
        return buf.getvalue()

    def _colors(self, n):
        # 互异且远离白色的实心色，JPEG 重编码漂移不影响 seam 断言
        return [(20 + 20 * (i % 9), 250 - 25 * (i % 9), 15 + 15 * (i % 9))
                for i in range(n)]

    def setUp(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("PIL 不可用")
        self.Image = Image

    def test_nine_seamless_grid(self):
        colors = self._colors(9)
        im = self.Image.open(io.BytesIO(
            lib.make_cover_grid([self._jpg(600, 900, c) for c in colors])))
        self.assertEqual(im.size, (1080, 1620))  # 3 列×360，9 张 2:3 → 竖版画布
        px = im.load()

        def near(a, b):
            return all(abs(x - y) <= 24 for x, y in zip(a, b))

        def white(p):
            return all(ch > 245 for ch in p)

        self.assertTrue(near(px[180, 270], colors[0]))   # 图内取样：整图呈现
        self.assertTrue(near(px[900, 1350], colors[8]))
        for seam in ((360, 270), (720, 270), (180, 540), (540, 810)):
            self.assertFalse(white(px[seam]), "接缝 %s 出现白线" % (seam,))

    def test_single_keeps_ratio(self):
        im = self.Image.open(io.BytesIO(
            lib.make_cover_grid([self._jpg(600, 900, (10, 20, 30))])))
        self.assertEqual(im.size, (360, 540))  # 等比缩到列宽，无裁切无变形

    def test_small_cover_not_upscaled(self):
        raws = [self._jpg(300, 450, (10, 20, 30)),
                self._jpg(600, 900, (40, 50, 60))]
        im = self.Image.open(io.BytesIO(lib.make_cover_grid(raws)))
        self.assertEqual(im.size, (600, 450))  # 列宽取最小图宽，不放大小图

    def test_four_covers_two_by_two(self):
        im = self.Image.open(io.BytesIO(
            lib.make_cover_grid([self._jpg(600, 900, c) for c in self._colors(4)])))
        self.assertEqual(im.size, (720, 1080))

    def test_five_covers_last_row_centered(self):
        colors = self._colors(5)
        im = self.Image.open(io.BytesIO(
            lib.make_cover_grid([self._jpg(600, 900, c) for c in colors])))
        self.assertEqual(im.size, (1080, 1080))
        px = im.load()

        def near(a, b):
            return all(abs(x - y) <= 24 for x, y in zip(a, b))

        def white(p):
            return all(ch > 245 for ch in p)

        self.assertTrue(white(px[90, 810]))                   # 末行左侧空位
        self.assertTrue(near(px[270, 810], colors[3]))        # 末行居中排布
        self.assertTrue(white(px[990, 810]))                  # 末行右侧空位

    def test_more_than_nine_truncated(self):
        colors = self._colors(9)
        im = self.Image.open(io.BytesIO(lib.make_cover_grid(
            [self._jpg(600, 900, colors[i % 9]) for i in range(12)])))
        self.assertEqual(im.size, (1080, 1620))  # 只取前 9 张

    def test_empty_and_garbage(self):
        self.assertIsNone(lib.make_cover_grid([]))
        self.assertIsNone(lib.make_cover_grid([b"not-an-image"]))
        ok = self._jpg(600, 900, (10, 20, 30))
        im = self.Image.open(io.BytesIO(lib.make_cover_grid([ok, b"junk"])))
        self.assertEqual(im.size, (360, 540))  # 坏图剔除，不影响好图


class TestMerge(unittest.TestCase):
    def _merge_two(self, reverse=False, **kw):
        b1 = _make_min_epub(title="卷一", authors=("作者A",), n_docs=2)
        b2 = _make_min_epub(title="卷二", authors=("作者B",), n_docs=2)
        inputs = [{"data": b1, "title": "卷一"}, {"data": b2, "title": "卷二"}]
        if reverse:
            inputs = inputs[::-1]
        meta = {"title": "卷一，卷二合集", "authors": ["作者A", "作者B"],
                "languages": ["zho"], "tags": ["科幻"],
                "description": "<p><b>卷一，卷二合集</b></p>",
                "publisher": "测试社"}
        out = lib.merge_epubs(inputs, meta, kw.get("options"))
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            entries = {i.filename: zf.read(i.filename) for i in zf.infolist()}
        return out, entries

    def test_order_and_metadata(self):
        out, entries = self._merge_two(reverse=True)
        names = [n for n in entries if n.endswith(".xhtml")]
        # 输入顺序优先：卷二（b0）在前
        self.assertTrue(names[0].startswith("b0/"))
        div0 = entries["b0_divider.xhtml"].decode("utf-8")
        self.assertIn("卷二", div0)
        opf = entries["content.opf"].decode("utf-8")
        self.assertIn("<dc:title>卷一，卷二合集</dc:title>", opf)
        # round-trip：输出本身可被 analyze
        info = lib.analyze_epub(out)
        self.assertEqual(info["title"], "卷一，卷二合集")
        self.assertEqual(info["spine_count"], 6)  # 2+2 正文 + 2 分卷

    def test_no_divider(self):
        out, entries = self._merge_two(options={"divider": False})
        self.assertFalse([n for n in entries if "divider" in n])
        self.assertEqual(lib.analyze_epub(out)["spine_count"], 4)

    def test_resource_collision(self):
        b1 = _make_min_epub(title="卷一", n_docs=1, mark="A")
        b2 = _make_min_epub(title="卷二", n_docs=1, mark="B")
        out = lib.merge_epubs(
            [{"data": b1, "title": "卷一"}, {"data": b2, "title": "卷二"}],
            {"title": "合集", "authors": ["作者"]})
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            entries = {i.filename: zf.read(i.filename) for i in zf.infolist()}
        self.assertIn("mark-A", entries["b0/OEBPS/style.css"].decode("utf-8"))
        self.assertIn("mark-B", entries["b1/OEBPS/style.css"].decode("utf-8"))
        self.assertIn("第1章正文A", entries["b0/OEBPS/ch1.xhtml"].decode("utf-8"))
        self.assertIn("第1章正文B", entries["b1/OEBPS/ch1.xhtml"].decode("utf-8"))

    def _make_ref_book(self):
        container = (
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>')
        docs = [("ch1", "ch1.xhtml", "application/xhtml+xml"),
                ("ch2", "ch2.xhtml", "application/xhtml+xml")]
        opf = _build_opf("特殊", ["作者"], docs, ncx=False)
        doc1 = ('<html><body><p id="p1">段</p><a href="#p1">跳</a>'
                '<a href="ch2.xhtml#p2">去</a>'
                '<a href="https://example.com/x">外</a>'
                '<img src="/OEBPS/img.png"/></body></html>')
        doc2 = '<html><body><p id="p2">段二</p></body></html>'
        return _make_epub({
            "META-INF/container.xml": container.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": doc1.encode("utf-8"),
            "OEBPS/ch2.xhtml": doc2.encode("utf-8"),
            "OEBPS/img.png": b"\x89PNG-fake",
        })

    def _merge_ref(self, **kw):
        b1 = self._make_ref_book()
        b2 = _make_min_epub(title="卷二", n_docs=1)
        out = lib.merge_epubs(
            [{"data": b1, "title": "特殊"}, {"data": b2, "title": "卷二"}],
            {"title": "合集", "authors": ["作者"]}, kw.get("options"))
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            return {i.filename: zf.read(i.filename) for i in zf.infolist()}

    def test_ids_fragments_untouched(self):
        # id/name/#frag 不改名（各书分属不同文档，无跨书碰撞；改名反而单边
        # 破坏 <style> #id 选择器与脚本引用），文件部分映射照常
        entries = self._merge_ref()
        doc = entries["b0/OEBPS/ch1.xhtml"].decode("utf-8")
        self.assertIn('id="p1"', doc)
        self.assertIn('href="#p1"', doc)
        self.assertIn('href="ch2.xhtml#p2"', doc)

    def test_root_absolute_and_external(self):
        entries = self._merge_ref()
        doc = entries["b0/OEBPS/ch1.xhtml"].decode("utf-8")
        self.assertIn('src="img.png"', doc)
        self.assertIn('href="https://example.com/x"', doc)
        self.assertIn("b0/OEBPS/img.png", entries)

    def test_ncx_parents_playorder(self):
        _out, entries = self._merge_two()
        ncx = entries["toc.ncx"].decode("utf-8")
        orders = [int(x) for x in re.findall(r'playOrder="(\d+)"', ncx)]
        self.assertEqual(orders, [1, 2, 3, 4, 5, 6])
        self.assertIn("卷一", ncx)
        self.assertIn("卷二", ncx)

    def test_ncx_parent_points_to_divider(self):
        # 开分卷页时父节点 content 应指向分卷页（卷名页），而非首篇正文
        _out, entries = self._merge_two()
        root = ET.fromstring(entries["toc.ncx"])
        ns = "{http://www.daisy.org/z3986/2005/ncx/}"
        parents = root.find("%snavMap" % ns)
        srcs = [np.find(ns + "content").get("src") for np in parents]
        self.assertEqual(srcs, ["b0_divider.xhtml", "b1_divider.xhtml"])
        self.assertEqual(lib.validate_output(_out), [])

    def test_no_ncx_fallback(self):
        b1 = _make_min_epub(title="卷一", n_docs=1, with_ncx=False)
        b2 = _make_min_epub(title="卷二", n_docs=1, with_ncx=False)
        out = lib.merge_epubs(
            [{"data": b1, "title": "卷一"}, {"data": b2, "title": "卷二"}],
            {"title": "合集", "authors": ["作者"]})
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            ncx = zf.read("toc.ncx").decode("utf-8")
        self.assertIn("卷一", ncx)
        self.assertIn("卷二", ncx)

    def test_cover_embed(self):
        _out, entries = self._merge_two(
            options={"cover": {"data": b"\x89PNG-fake", "ext": "png"}})
        self.assertIn("cover.png", entries)
        opf = entries["content.opf"].decode("utf-8")
        self.assertIn('id="cover-image"', opf)
        # EPUB3 包：封面用 properties 标记，不再有 EPUB2 的 meta name=cover/guide
        self.assertIn('properties="cover-image"', opf)
        self.assertIn('version="3.0"', opf)
        self.assertIn("dcterms:modified", opf)
        self.assertNotIn("<guide>", opf)

    def test_empty_spine_raises(self):
        opf = _build_opf("空书", ["作者"], [], ncx=False)
        container = (
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>')
        bad = _make_epub({"META-INF/container.xml": container.encode(),
                          "OEBPS/content.opf": opf.encode()})
        good = _make_min_epub(title="卷二", n_docs=1)
        with self.assertRaises(ValueError):
            lib.merge_epubs([{"data": bad, "title": "空书"},
                             {"data": good, "title": "卷二"}],
                            {"title": "合集", "authors": ["作者"]})

    def test_input_count_bounds(self):
        good = _make_min_epub(title="卷", n_docs=1)
        with self.assertRaises(ValueError):
            lib.merge_epubs([{"data": good, "title": "卷"}],
                            {"title": "合集", "authors": []})
        many = [{"data": good, "title": "卷%d" % i}
                for i in range(lib.MERGE_MAX_BOOKS + 1)]
        with self.assertRaises(ValueError):
            lib.merge_epubs(many, {"title": "合集", "authors": []})
        # 恰好到上限不应报本数错（此处只看本数闸，构造的是极小书，
        # 会走到真正的合并流程并成功返回）
        at_limit = [{"data": good, "title": "卷%d" % i}
                    for i in range(lib.MERGE_MAX_BOOKS)]
        self.assertIsNotNone(
            lib.merge_epubs(at_limit, {"title": "合集", "authors": []}))

    def test_output_entries_guard(self):
        """输出条目闸：超限提前失败（防产出 ZIP64 巨型包）。

        阈值临时压到 8 条模拟大合集：单本小书出包约 5 条，两本即越界。
        """
        good = _make_min_epub(title="卷", n_docs=2)
        old = lib._MERGE_MAX_TOTAL_ENTRIES
        lib._MERGE_MAX_TOTAL_ENTRIES = 8
        try:
            with self.assertRaises(ValueError) as ctx:
                lib.merge_epubs(
                    [{"data": good, "title": "卷一"},
                     {"data": good, "title": "卷二"}],
                    {"title": "合集", "authors": ["作者"]})
            self.assertIn("条目过多", str(ctx.exception))
        finally:
            lib._MERGE_MAX_TOTAL_ENTRIES = old

    def test_meta_subjects_description(self):
        _out, entries = self._merge_two()
        opf = entries["content.opf"].decode("utf-8")
        self.assertIn("<dc:subject>科幻</dc:subject>", opf)
        m = re.search(r"<dc:description>(.*?)</dc:description>", opf)
        self.assertIsNotNone(m)
        self.assertNotIn("<p>", m.group(1))
        self.assertIn("卷一，卷二合集", m.group(1))

    def test_output_valid_zip(self):
        out, _entries = self._merge_two()
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            self.assertIsNone(zf.testzip())
            first = zf.infolist()[0]
            self.assertEqual(first.filename, "mimetype")
            self.assertEqual(first.compress_type, zipfile.ZIP_STORED)

    def test_source_ncx_excluded(self):
        _out, entries = self._merge_two()
        ncx_files = [n for n in entries if n.endswith(".ncx")]
        self.assertEqual(ncx_files, ["toc.ncx"])

    def test_roundtrip_toc_count(self):
        out, entries = self._merge_two()
        ncx = entries["toc.ncx"].decode("utf-8")
        expect = len(re.findall(r"<navPoint", ncx))
        self.assertGreater(expect, 0)
        self.assertEqual(lib.analyze_epub(out)["toc_count"], expect)

    def test_loose_skips_container_files(self):
        _out, entries = self._merge_two()
        self.assertFalse([n for n in entries if "/mimetype" in n])
        self.assertFalse([n for n in entries
                          if n.startswith("b") and "/META-INF/" in n])
        self.assertIn("META-INF/container.xml", entries)

    def test_opf_namespaces_and_spine_toc(self):
        # 回归：metadata 缺 xmlns:dc 会导致严格解析器读不到书名（EbookLib KeyError）
        _out, entries = self._merge_two()
        root = ET.fromstring(entries["content.opf"])
        ns = {"opf": "http://www.idpf.org/2007/opf",
              "dc": "http://purl.org/dc/elements/1.1/"}
        title = root.find("./opf:metadata/dc:title", ns)
        self.assertIsNotNone(title)
        self.assertEqual(title.text, "卷一，卷二合集")
        creators = root.findall("./opf:metadata/dc:creator", ns)
        self.assertEqual([c.text for c in creators], ["作者A", "作者B"])
        spine = root.find("./opf:spine", ns)
        toc_id = spine.get("toc")
        ncx_item = root.find("./opf:manifest/opf:item[@id='%s']" % toc_id, ns)
        self.assertIsNotNone(ncx_item)
        self.assertEqual(ncx_item.get("media-type"), "application/x-dtbncx+xml")

    def test_ncx_uid_and_playorder_unique(self):
        _out, entries = self._merge_two()
        root = ET.fromstring(entries["toc.ncx"])
        ns = {"ncx": "http://www.daisy.org/z3986/2005/ncx/"}
        uid = root.find("./ncx:head/ncx:meta[@name='dtb:uid']", ns)
        self.assertIsNotNone(uid)
        self.assertTrue(uid.get("content"))
        orders = [int(n.get("playOrder"))
                  for n in root.iter("{http://www.daisy.org/z3986/2005/ncx/}navPoint")]
        self.assertEqual(sorted(orders), list(range(1, len(orders) + 1)))

    def _repack(self, out, drop=None, patch_opf=None, patch_ncx=None):
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            items = [(i, zf.read(i.filename)) for i in zf.infolist()
                     if not i.is_dir() and i.filename != (drop or "\0")]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for i, data in items:
                if i.filename == "content.opf" and patch_opf:
                    data = patch_opf(data)
                if i.filename == "toc.ncx" and patch_ncx:
                    data = patch_ncx(data)
                info = zipfile.ZipInfo(i.filename)
                info.compress_type = i.compress_type
                zf.writestr(info, data)
        return buf.getvalue()

    def test_validate_ok(self):
        out, _entries = self._merge_two()
        self.assertEqual(lib.validate_output(out), [])

    def test_validate_bad_zip(self):
        with self.assertRaises(ValueError):
            lib.validate_output(b"nope")

    def test_validate_missing_file(self):
        out, _entries = self._merge_two()
        bad = self._repack(out, drop="b0/OEBPS/ch1.xhtml")
        with self.assertRaises(ValueError):
            lib.validate_output(bad)

    def test_validate_no_dc_namespace(self):
        # 回归：metadata 缺 xmlns:dc 即打不开，必须拦下
        out, _entries = self._merge_two()

        def _strip_ns(data):
            return data.replace(
                b'xmlns:dc="http://purl.org/dc/elements/1.1/"', b"")
        with self.assertRaises(ValueError):
            lib.validate_output(self._repack(out, patch_opf=_strip_ns))

    def test_validate_dup_playorder(self):
        out, _entries = self._merge_two()

        def _dup(data):
            return data.replace(b'playOrder="2"', b'playOrder="1"', 1)
        with self.assertRaises(ValueError):
            lib.validate_output(self._repack(out, patch_ncx=_dup))


class TestReviewFixes(unittest.TestCase):
    """2026-09-05 review 修复项的回归用例。"""

    CONTAINER = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>')

    def _pack(self, files: dict) -> bytes:
        files.setdefault("META-INF/container.xml", self.CONTAINER.encode("utf-8"))
        return _make_epub(files)

    def _merge_two_first(self, first_data: bytes, first_title="卷一") -> bytes:
        second = _make_min_epub(title="卷二", n_docs=1)
        return lib.merge_epubs(
            [{"data": first_data, "title": first_title},
             {"data": second, "title": "卷二"}],
            {"title": "合集", "authors": ["作者"]})

    def test_data_attrs_not_touched(self):
        # `\b` 挡不住 `data-id`/`data-src`（`-` 是非词字符），lookbehind 生效才行
        opf = _build_opf("卷", ["作者"],
                         [("ch1", "ch1.xhtml", "application/xhtml+xml")], ncx=False)
        doc = ('<html><body><p id="p1" data-id="p1" data-src="img.png">段</p>'
               '<a name="anchor">跳</a></body></html>')
        data = self._pack({
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": doc.encode("utf-8"),
        })
        out = self._merge_two_first(data)
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            doc_out = zf.read("b0/OEBPS/ch1.xhtml").decode("utf-8")
        # id/name 不改名（文档内作用域），data-* 照常不受影响
        self.assertIn('id="p1"', doc_out)
        self.assertIn('name="anchor"', doc_out)
        self.assertIn('data-id="p1"', doc_out)
        self.assertIn('data-src="img.png"', doc_out)

    def test_style_script_comment_cdata_untouched(self):
        # <style> #id 选择器、脚本内同文档引用、注释/CDATA 文本一律原样保留
        opf = _build_opf("卷", ["作者"],
                         [("ch1", "ch1.xhtml", "application/xhtml+xml")], ncx=False)
        doc = ('<html><head><style>#p1 { color: red; }</style></head><body>'
               '<p id="p1">段</p><a href="#p1">跳</a>'
               '<script>var u = "ch1.xhtml#p1";</script>'
               '<!-- href="/OEBPS/gone.xhtml" -->'
               '<p><![CDATA[href="/OEBPS/gone.xhtml"]]></p>'
               '</body></html>')
        data = self._pack({
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": doc.encode("utf-8"),
        })
        out = self._merge_two_first(data)
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            doc_out = zf.read("b0/OEBPS/ch1.xhtml").decode("utf-8")
        self.assertIn("#p1 { color: red; }", doc_out)
        self.assertIn('id="p1"', doc_out)
        self.assertIn('href="#p1"', doc_out)
        self.assertIn('var u = "ch1.xhtml#p1";', doc_out)
        self.assertIn('<!-- href="/OEBPS/gone.xhtml" -->', doc_out)
        self.assertIn('<![CDATA[href="/OEBPS/gone.xhtml"]]>', doc_out)

    def test_gbk_decl_normalized(self):
        # GBK 源文档按 utf-8 重编码后，XML 声明必须同步改写
        opf = _build_opf("卷", ["作者"],
                         [("ch1", "ch1.xhtml", "application/xhtml+xml")], ncx=False)
        doc = ('<?xml version="1.0" encoding="gb18030"?>'
               "<html><body><p>中文正文</p></body></html>")
        data = self._pack({
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": doc.encode("gb18030"),
        })
        out = self._merge_two_first(data)
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            doc_out = zf.read("b0/OEBPS/ch1.xhtml").decode("utf-8")
        self.assertIn('encoding="utf-8"', doc_out)
        self.assertIn("中文正文", doc_out)
        self.assertNotIn("gb18030", doc_out)

    def test_epub3_nav_skipped(self):
        opf = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package version="3.0" xmlns="http://www.idpf.org/2007/opf" '
            'unique-identifier="uid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:identifier id="uid">u</dc:identifier>'
            "<dc:title>卷</dc:title><dc:language>zho</dc:language></metadata>"
            "<manifest>"
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" '
            'properties="nav"/>'
            '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            '<spine><itemref idref="nav"/><itemref idref="ch1"/></spine></package>')
        data = self._pack({
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/nav.xhtml": "<html><body><ol><li>目录</li></ol></body></html>".encode("utf-8"),
            "OEBPS/ch1.xhtml": b"<html><body><p>body</p></body></html>",
        })
        out = self._merge_two_first(data)
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            entries = {i.filename: zf.read(i.filename) for i in zf.infolist()}
        # 源 nav 页不进包（ch1+分卷 ×2 = 4）；根目录生成合并目录 nav.xhtml
        self.assertNotIn("b0/OEBPS/nav.xhtml", entries)
        self.assertIn("nav.xhtml", entries)
        self.assertEqual(lib.analyze_epub(out)["spine_count"], 4)
        self.assertEqual(lib.validate_output(out), [])

    def test_hash_encoded_href(self):
        # 文件名里的 %23 应在切掉 fragment 之后再解码
        opf = _build_opf("卷", ["作者"],
                         [("ch1", "a%23b.xhtml", "application/xhtml+xml")], ncx=False)
        data = self._pack({
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/a#b.xhtml": "<html><body><p>哈</p></body></html>".encode("utf-8"),
        })
        self.assertEqual(
            lib._find_spine_entries(lib._read_zip_entries(data)),
            ["OEBPS/a#b.xhtml"])

    def test_ncx_content_extra_attrs(self):
        # <content> 带其他属性时目录条目不得丢失
        b1 = _make_min_epub(title="卷一", n_docs=1)
        with zipfile.ZipFile(io.BytesIO(b1)) as zf:
            files = {i.filename: zf.read(i.filename)
                     for i in zf.infolist() if not i.is_dir()}
        files["OEBPS/toc.ncx"] = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
            "<head></head><docTitle><text>卷一</text></docTitle><navMap>"
            '<navPoint id="np1" playOrder="1"><navLabel><text>第1章</text></navLabel>'
            '<content id="c1" src="ch1.xhtml"/></navPoint>'
            "</navMap></ncx>").encode("utf-8")
        b1 = _make_epub(files)
        out = self._merge_two_first(b1)
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            ncx = zf.read("toc.ncx").decode("utf-8")
        self.assertIn("第1章", ncx)

    def test_input_total_cap(self):
        b1 = _make_min_epub(title="卷一", n_docs=1)
        b2 = _make_min_epub(title="卷二", n_docs=1)
        old = lib.MERGE_MAX_INPUT_TOTAL
        lib.MERGE_MAX_INPUT_TOTAL = 10
        try:
            with self.assertRaises(ValueError):
                lib.merge_epubs(
                    [{"data": b1, "title": "卷一"}, {"data": b2, "title": "卷二"}],
                    {"title": "合集", "authors": ["作者"]})
        finally:
            lib.MERGE_MAX_INPUT_TOTAL = old


def _make_cover_book(items_xml, files, guide=""):
    """构造带封面线索的书。items_xml 为 manifest 内条目片段。"""
    container = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>')
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid">'
        "<metadata><dc:identifier id=\"uid\">u</dc:identifier>"
        "<dc:title>T</dc:title></metadata>"
        "<manifest>%s</manifest>"
        '<spine><itemref idref="ch1"/></spine>%s</package>') % (items_xml, guide)
    base = {"META-INF/container.xml": container.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": b"<html><body><p>x</p></body></html>"}
    base.update(files)
    return _make_epub(base)


class TestExtractCover(unittest.TestCase):
    X = ("<item id=\"ch1\" href=\"ch1.xhtml\" media-type=\"application/xhtml+xml\"/>"
         "<item id=\"a\" href=\"a.png\" media-type=\"image/png\"/>")

    def test_properties_wins(self):
        items = self.X + ("<item id=\"c\" href=\"cov.jpg\" media-type=\"image/jpeg\" "
                          "properties=\"cover-image\"/>")
        data = _make_cover_book(items, {"OEBPS/a.png": b"OTHER",
                                        "OEBPS/cov.jpg": b"COVER"})
        self.assertEqual(lib.extract_cover(data), (b"COVER", "jpg"))

    def test_id_fallback(self):
        items = self.X.replace(
            "<item id=\"a\"",
            "<item id=\"cover\"").replace("a.png", "cov.png")
        data = _make_cover_book(items, {"OEBPS/cov.png": b"COVER"})
        self.assertEqual(lib.extract_cover(data), (b"COVER", "png"))

    def test_guide_fallback(self):
        guide = ("<guide><reference type=\"cover\" title=\"Cover\" "
                 "href=\"g.jpeg\"/></guide>")
        data = _make_cover_book(self.X, {"OEBPS/a.png": b"OTHER",
                                         "OEBPS/g.jpeg": b"GUIDE"}, guide)
        self.assertEqual(lib.extract_cover(data), (b"GUIDE", "jpeg"))

    def test_first_image_fallback(self):
        data = _make_cover_book(self.X, {"OEBPS/a.png": b"OTHER"})
        self.assertEqual(lib.extract_cover(data), (b"OTHER", "png"))

    def test_none_and_broken(self):
        data = _make_cover_book(
            "<item id=\"ch1\" href=\"ch1.xhtml\" "
            "media-type=\"application/xhtml+xml\"/>", {})
        self.assertEqual(lib.extract_cover(data), (None, None))
        self.assertEqual(lib.extract_cover(b"garbage"), (None, None))


def _make_epub3(title="卷", n_docs=2, nav=True):
    """构造 EPUB3 书：nav 页带 properties="nav"，无 NCX。"""
    container = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>')
    docs = "".join('<item id="c%d" href="ch%d.xhtml" '
                   'media-type="application/xhtml+xml"/>' % (i, i)
                   for i in range(1, n_docs + 1))
    nav_item = ('<item id="nav" href="nav.xhtml" '
                'media-type="application/xhtml+xml" properties="nav"/>'
                if nav else "")
    spine = ("<itemref idref=\"nav\"/>" if nav else "") + "".join(
        '<itemref idref="c%d"/>' % i for i in range(1, n_docs + 1))
    opf = ('<?xml version="1.0" encoding="utf-8"?><package version="3.0" '
           'xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="uid">u</dc:identifier><dc:title>%s</dc:title>'
           '<dc:language>zho</dc:language></metadata><manifest>%s%s</manifest>'
           '<spine>%s</spine></package>') % (title, nav_item, docs, spine)
    lis = "".join('<li><a href="ch%d.xhtml">第%d章</a></li>' % (i, i)
                  for i in range(1, n_docs + 1))
    nav_doc = ('<html xmlns="http://www.w3.org/1999/xhtml" '
               'xmlns:epub="http://www.idpf.org/2007/ops"><body>'
               '<nav epub:type="toc"><ol>%s</ol></nav></body></html>') % lis
    files = {"META-INF/container.xml": container.encode("utf-8"),
             "OEBPS/content.opf": opf.encode("utf-8")}
    if nav:
        files["OEBPS/nav.xhtml"] = nav_doc.encode("utf-8")
    for i in range(1, n_docs + 1):
        files["OEBPS/ch%d.xhtml" % i] = (
            "<html><body><p>ch%d</p></body></html>" % i).encode("utf-8")
    return _make_epub(files)


def _merge_two_epubs(first, second, meta=None, options=None):
    return lib.merge_epubs(
        [{"data": first, "title": "卷一"}, {"data": second, "title": "卷二"}],
        meta or {"title": "合集", "authors": ["作者"]}, options)


def _zip_entries(data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {i.filename: zf.read(i.filename) for i in zf.infolist()}


class TestStreamingAndPaths(unittest.TestCase):
    """2026-09-08 深审第三轮：流式读写（内存口径）与路径输入。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="epub_merge_test_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, name, data):
        path = os.path.join(self.tmpdir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_out_path_matches_bytes(self):
        # out_path 模式与内存模式除随机 uid 外必须完全一致（仅落盘方式不同）
        b1 = _make_min_epub(title="卷一", n_docs=2)
        b2 = _make_min_epub(title="卷二", n_docs=2)
        inputs = [{"data": b1, "title": "卷一"}, {"data": b2, "title": "卷二"}]
        meta = {"title": "合集", "authors": ["作者"]}
        out_bytes = lib.merge_epubs(inputs, meta)
        out_file = os.path.join(self.tmpdir, "merged.epub")
        self.assertIsNone(lib.merge_epubs(inputs, meta, {"out_path": out_file}))
        with open(out_file, "rb") as f:
            from_file = f.read()
        entries_bytes = _zip_entries(out_bytes)
        entries_file = _zip_entries(from_file)
        self.assertEqual(sorted(entries_bytes), sorted(entries_file))
        for name in entries_bytes:
            if name in ("content.opf", "toc.ncx"):
                continue
            self.assertEqual(entries_bytes[name], entries_file[name], name)
        for name in ("content.opf", "toc.ncx"):
            self.assertEqual(
                re.sub(rb"epubmerge-[0-9a-f]+", b"UID", entries_bytes[name]),
                re.sub(rb"epubmerge-[0-9a-f]+", b"UID", entries_file[name]), name)
        self.assertEqual(lib.validate_output(out_file), [])

    def test_path_inputs(self):
        p1 = self._write("a.epub", _make_min_epub(title="卷一", n_docs=1))
        p2 = self._write("b.epub", _make_min_epub(title="卷二", n_docs=1))
        out = lib.merge_epubs(
            [{"path": p1, "title": "卷一"}, {"path": p2, "title": "卷二"}],
            {"title": "合集", "authors": ["作者"]})
        self.assertEqual(lib.analyze_epub(out)["title"], "合集")
        self.assertEqual(lib.validate_output(out), [])

    def test_path_input_total_cap(self):
        p1 = self._write("a.epub", _make_min_epub(title="卷一", n_docs=1))
        p2 = self._write("b.epub", _make_min_epub(title="卷二", n_docs=1))
        old = lib.MERGE_MAX_INPUT_TOTAL
        lib.MERGE_MAX_INPUT_TOTAL = 10
        try:
            with self.assertRaises(ValueError):
                lib.merge_epubs(
                    [{"path": p1, "title": "卷一"}, {"path": p2, "title": "卷二"}],
                    {"title": "合集", "authors": ["作者"]})
        finally:
            lib.MERGE_MAX_INPUT_TOTAL = old

    def test_missing_path_raises(self):
        with self.assertRaises(ValueError):
            lib.merge_epubs(
                [{"path": os.path.join(self.tmpdir, "nope.epub"), "title": "卷一"},
                 {"data": _make_min_epub(n_docs=1), "title": "卷二"}],
                {"title": "合集", "authors": ["作者"]})

    def test_zip_source_guards(self):
        data = _make_min_epub(n_docs=3)
        with lib._ZipSource(data) as src:
            self.assertIn("OEBPS/ch1.xhtml", src)
            self.assertIsNone(src.get("nope"))
            with self.assertRaises(KeyError):
                src["nope"]
            self.assertTrue(src.read("OEBPS/ch1.xhtml"))
            self.assertEqual(src.lower_map()["oebps/ch1.xhtml"], "OEBPS/ch1.xhtml")
        with self.assertRaises(ValueError):
            lib._ZipSource(data, max_entries=3)
        with self.assertRaises(ValueError):
            lib._ZipSource(data, max_total=10)
        with self.assertRaises(ValueError):
            lib._ZipSource(b"not a zip")

    def test_zip_source_skips_traversal(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", b"<container/>")
            zf.writestr("../../evil.txt", b"evil")
            zf.writestr("/abs.txt", b"abs")
        with lib._ZipSource(buf.getvalue()) as src:
            self.assertIn("META-INF/container.xml", src)
            self.assertNotIn("../../evil.txt", src)
            self.assertNotIn("/abs.txt", src)

    def test_analyze_path_matches_bytes(self):
        data = _make_min_epub(title="卷", n_docs=2)
        path = self._write("a.epub", data)
        for lite in (False, True):
            self.assertEqual(lib.analyze_epub(data, lite=lite),
                             lib.analyze_epub(path, lite=lite))
        with self.assertRaises(ValueError):
            lib.analyze_epub(os.path.join(self.tmpdir, "missing.epub"))

    def test_validate_output_path(self):
        out = _merge_two_epubs(_make_min_epub(title="卷一", n_docs=1),
                               _make_min_epub(title="卷二", n_docs=1))
        path = self._write("out.epub", out)
        self.assertEqual(lib.validate_output(path), [])


class TestTocFallbacks(unittest.TestCase):
    """目录兜底：NCX 扫描式配对 → EPUB3 nav → spine。"""

    def test_parse_ncx_pairs_order_tolerant(self):
        normal = ('<navMap><navPoint id="n1"><navLabel><text>第一章</text></navLabel>'
                  '<content src="ch1.xhtml"/></navPoint></navMap>')
        self.assertEqual(lib._parse_ncx_pairs(normal), [("第一章", "ch1.xhtml")])
        # content 在 navLabel 之前（非 DTD 顺序但现实存在）
        content_first = ('<navMap><navPoint id="n1"><content src="ch1.xhtml"/>'
                         '<navLabel><text>第一章</text></navLabel></navPoint></navMap>')
        self.assertEqual(lib._parse_ncx_pairs(content_first),
                         [("第一章", "ch1.xhtml")])
        # 没有 content 的 navPoint（纯分组标题）不得吞掉下一条目
        no_content = ('<navMap>'
                      '<navPoint id="n1"><navLabel><text>卷一</text></navLabel></navPoint>'
                      '<navPoint id="n2"><navLabel><text>第一章</text></navLabel>'
                      '<content src="ch1.xhtml"/></navPoint></navMap>')
        self.assertEqual(lib._parse_ncx_pairs(no_content), [("第一章", "ch1.xhtml")])

    def test_parse_ncx_pairs_nested_preorder(self):
        nested = ('<navMap><navPoint id="n1"><navLabel><text>卷一</text></navLabel>'
                  '<content src="ch1.xhtml"/>'
                  '<navPoint id="n1a"><navLabel><text>第一章</text></navLabel>'
                  '<content src="ch2.xhtml"/></navPoint></navPoint></navMap>')
        self.assertEqual(lib._parse_ncx_pairs(nested),
                         [("卷一", "ch1.xhtml"), ("第一章", "ch2.xhtml")])

    def test_parse_ncx_pairs_ignores_pagelist(self):
        ncx = ('<navMap><navPoint id="n1"><navLabel><text>第一章</text></navLabel>'
               '<content src="ch1.xhtml"/></navPoint></navMap>'
               '<pageList><pageTarget id="p1" type="normal" value="1">'
               '<navLabel><text>1</text></navLabel>'
               '<content src="ch1.xhtml#p1"/></pageTarget></pageList>')
        self.assertEqual(lib._parse_ncx_pairs(ncx), [("第一章", "ch1.xhtml")])

    def test_nav_fallback_labels(self):
        out = _merge_two_epubs(_make_epub3("卷A", 3), _make_epub3("卷B", 2))
        entries = _zip_entries(out)
        ncx = entries["toc.ncx"].decode("utf-8")
        labels = re.findall(r"<text>(.*?)</text>", ncx)
        for label in ("第1章", "第2章", "第3章"):
            self.assertIn(label, labels)
        srcs = re.findall(r'<content src="([^"]*)"', ncx)
        self.assertIn("b0/OEBPS/ch1.xhtml", srcs)
        self.assertIn("b1/OEBPS/ch2.xhtml", srcs)
        # nav 页本身不进包，但生成合并目录 nav.xhtml（根目录）
        self.assertNotIn("b0/OEBPS/nav.xhtml", entries)
        self.assertIn("nav.xhtml", entries)
        self.assertEqual(lib.validate_output(out), [])

    def test_nav_without_type_attribute(self):
        # 部分工具不写 epub:type="toc"，退回首个 <nav>
        data = _make_epub3("卷A", 2)
        entries = _zip_entries(data)
        entries["OEBPS/nav.xhtml"] = (
            '<html xmlns="http://www.w3.org/1999/xhtml"><body><nav><ol>'
            '<li><a href="ch1.xhtml">一</a></li>'
            '<li><a href="ch2.xhtml">二</a></li></ol></nav></body></html>'
        ).encode("utf-8")
        out = _merge_two_epubs(_make_epub(entries), _make_epub3("卷B", 1))
        labels = re.findall(r"<text>(.*?)</text>",
                            _zip_entries(out)["toc.ncx"].decode("utf-8"))
        self.assertIn("一", labels)
        self.assertIn("二", labels)

    def test_nav_pairs_landmarks_before_toc(self):
        # landmarks 的 `<a epub:type="toc">` 不得劫持 toc 块选择
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="landmarks"><ol>'
            '<li><a epub:type="toc" href="nav.xhtml#toc">目录</a></li>'
            '<li><a epub:type="bodymatter" href="ch1.xhtml">正文</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '<li><a href="ch2.xhtml">第二章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml"), ("第二章", "ch2.xhtml")])

    def test_nav_pairs_toc_before_landmarks(self):
        # toc 在 landmarks 之前同样只取 toc 块
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav>'
            '<nav epub:type="landmarks"><ol>'
            '<li><a epub:type="bodymatter" href="ch1.xhtml">正文</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_ignores_prefixed_type_attr(self):
        # data-type / xlink:type 等带前缀属性不是 epub:type，不得当作 toc
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav data-type="toc"><ol>'
            '<li><a href="fake.xhtml">伪目录</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_bare_type_attribute(self):
        # 兼容非规范工具写的裸 type="toc"（landmarks 里仍有 toc 链接）
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="landmarks"><ol>'
            '<li><a epub:type="toc" href="nav.xhtml#toc">目录</a></li>'
            '</ol></nav>'
            '<nav type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_ignores_type_text_in_other_attr(self):
        # 其它属性值里出现 type="toc" 文本，不是类型声明
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav aria-label=\'type="toc"\'><ol>'
            '<li><a href="fake.xhtml">伪目录</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_rejects_hyphenated_type_value(self):
        # 值必须按空白分词后整词等于 toc；toc-brief 不算
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="toc-brief"><ol>'
            '<li><a href="fake.xhtml">伪目录</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_accepts_multi_token_type_value(self):
        # epub:type 是空格分隔 token 列表，含 toc 即命中
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="overview toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch2.xhtml">第二章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_first_toc_wins(self):
        # 多个 toc nav 时按文档顺序取首个
        nav = (
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch2.xhtml">第二章</a></li>'
            '</ol></nav></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("第一章", "ch1.xhtml")])

    def test_nav_pairs_without_nav_wrapper(self):
        # 整篇没有 <nav>：退回全篇 <a href>（部分工具写成裸 <ol>）
        nav = ('<html><body><ol>'
               '<li><a href="ch1.xhtml">一</a></li>'
               '<li><a href="ch2.xhtml">二</a></li>'
               '</ol></body></html>')
        self.assertEqual(lib._parse_nav_pairs(nav),
                         [("一", "ch1.xhtml"), ("二", "ch2.xhtml")])

    def test_nav_landmarks_before_toc_end_to_end(self):
        data = _make_epub3("卷A", 2)
        entries = _zip_entries(data)
        entries["OEBPS/nav.xhtml"] = (
            '<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            '<nav epub:type="landmarks"><ol>'
            '<li><a epub:type="toc" href="nav.xhtml#toc">目录</a></li>'
            '<li><a epub:type="bodymatter" href="ch1.xhtml">正文</a></li>'
            '</ol></nav>'
            '<nav epub:type="toc"><ol>'
            '<li><a href="ch1.xhtml">第1章</a></li>'
            '<li><a href="ch2.xhtml">第2章</a></li>'
            '</ol></nav></body></html>'
        ).encode("utf-8")
        out = _merge_two_epubs(_make_epub(entries), _make_epub3("卷B", 1))
        labels = re.findall(r"<text>(.*?)</text>",
                            _zip_entries(out)["toc.ncx"].decode("utf-8"))
        self.assertIn("第1章", labels)
        self.assertIn("第2章", labels)
        self.assertNotIn("正文", labels)
        self.assertNotIn("目录", labels)
        self.assertEqual(lib.validate_output(out), [])

    def test_spine_fallback_when_no_toc(self):
        b1 = _make_min_epub(title="卷一", n_docs=2, with_ncx=False)
        b2 = _make_min_epub(title="卷二", n_docs=1, with_ncx=False)
        out = _merge_two_epubs(b1, b2)
        ncx = _zip_entries(out)["toc.ncx"].decode("utf-8")
        labels = re.findall(r"<text>(.*?)</text>", ncx)
        # spine 兜底：label 取文件名主干
        self.assertIn("ch1", labels)
        self.assertIn("ch2", labels)
        self.assertEqual(lib.validate_output(out), [])

    def test_ncx_reference_to_loose_file_kept(self):
        # 回归：NCX 引用 manifest 未列、靠散件兜底入包的文件时，目录项不得被丢
        container = (
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>')
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>卷一</dc:title>'
               '</metadata><manifest>'
               '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
               '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
               '</manifest><spine toc="ncx"><itemref idref="c1"/></spine></package>')
        data = _make_epub({
            "META-INF/container.xml": container.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/toc.ncx": _build_ncx("卷一", [("loose.xhtml", "散件章")]).encode("utf-8"),
            "OEBPS/ch1.xhtml": b"<html><body><p>ch1</p></body></html>",
            "OEBPS/loose.xhtml": b"<html><body><p>loose</p></body></html>",
        })
        out = _merge_two_epubs(data, _make_min_epub(title="卷二", n_docs=1))
        entries = _zip_entries(out)
        self.assertIn("b0/OEBPS/loose.xhtml", entries)
        out_ncx = entries["toc.ncx"].decode("utf-8")
        self.assertIn("散件章", out_ncx)
        self.assertIn('src="b0/OEBPS/loose.xhtml"', out_ncx)
        self.assertEqual(lib.validate_output(out), [])


class TestHrefEncoding(unittest.TestCase):
    """生成的 OPF/NCX 引用必须按 URI 规则转义（`#`/空格/非 ASCII/字面 %）。"""

    CONTAINER = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>')

    def _book(self, docs, title="卷", extra_files=None):
        """docs: [(zip 名, 内容 bytes)]，manifest href 按 URI 规则编码。"""
        items = "".join(
            '<item id="d%d" href="%s" media-type="application/xhtml+xml"/>'
            % (i, quote(name, safe="/")) for i, (name, _data) in enumerate(docs))
        spine = "".join('<itemref idref="d%d"/>' % i for i in range(len(docs)))
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>%s</dc:title>'
               '</metadata><manifest>%s</manifest><spine>%s</spine></package>'
               ) % (title, items, spine)
        files = {"META-INF/container.xml": self.CONTAINER.encode("utf-8"),
                 "OEBPS/content.opf": opf.encode("utf-8")}
        for name, data in docs:
            files["OEBPS/" + name] = data
        files.update(extra_files or {})
        return _make_epub(files)

    def test_hrefs_quoted_and_resolvable(self):
        names = ["a#b.xhtml", "my page.xhtml", "百分百.xhtml", "c%20d.xhtml"]
        doc = b"<html><body><p>x</p></body></html>"
        b1 = self._book([(n, doc) for n in names])
        b2 = self._book([(n, doc) for n in names], title="卷二")
        out = _merge_two_epubs(b1, b2)
        entries = _zip_entries(out)
        hrefs = re.findall(r'<item [^>]*href="([^"]*)"', entries["content.opf"].decode("utf-8"))
        for href in hrefs:
            self.assertNotIn("#", href)
            self.assertIn(unquote(href), entries)
        self.assertIn("b0/OEBPS/a%23b.xhtml", hrefs)
        self.assertIn("b0/OEBPS/my%20page.xhtml", hrefs)
        self.assertIn("b0/OEBPS/c%2520d.xhtml", hrefs)
        self.assertEqual(lib.validate_output(out), [])

    def test_ncx_src_hash_filename_keeps_fragment(self):
        # 文件名含 `#`（源 href 写作 %23）且带 fragment：路径与 fragment 分别编码
        ncx = ('<?xml version="1.0"?><ncx '
               'xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
               '<head></head><docTitle><text>T</text></docTitle><navMap>'
               '<navPoint id="n1" playOrder="1"><navLabel><text>第一章</text></navLabel>'
               '<content src="a%23b.xhtml#p1"/></navPoint></navMap></ncx>')
        items = ('<item id="d0" href="a%23b.xhtml" '
                 'media-type="application/xhtml+xml"/>'
                 '<item id="ncx" href="toc.ncx" '
                 'media-type="application/x-dtbncx+xml"/>')
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>T</dc:title>'
               '</metadata><manifest>%s</manifest>'
               '<spine toc="ncx"><itemref idref="d0"/></spine></package>') % items
        data = _make_epub({
            "META-INF/container.xml": self.CONTAINER.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/a#b.xhtml": b'<html><body><p id="p1">x</p></body></html>',
            "OEBPS/toc.ncx": ncx.encode("utf-8"),
        })
        out = _merge_two_epubs(data, self._book([("ch1.xhtml", b"<html/>")]))
        ncx_out = _zip_entries(out)["toc.ncx"].decode("utf-8")
        srcs = re.findall(r'<content src="([^"]*)"', ncx_out)
        self.assertIn("b0/OEBPS/a%23b.xhtml#p1", srcs)
        self.assertEqual(lib.validate_output(out), [])


class TestCssRewrite(unittest.TestCase):
    """CSS 内根绝对 url()/@import 改写（相对引用与无改写文件保持原字节）。"""

    CONTAINER = TestHrefEncoding.CONTAINER

    def _book(self, css_bytes):
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>T</dc:title>'
               '</metadata><manifest>'
               '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
               '<item id="css" href="style.css" media-type="text/css"/>'
               '<item id="css2" href="other.css" media-type="text/css"/>'
               '<item id="img" href="img.png" media-type="image/png"/>'
               '</manifest><spine><itemref idref="ch1"/></spine></package>')
        return _make_epub({
            "META-INF/container.xml": self.CONTAINER.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": b"<html><body><p>x</p></body></html>",
            "OEBPS/style.css": css_bytes,
            "OEBPS/other.css": b"body{margin:0}",
            "OEBPS/img.png": b"\x89PNG-fake",
        })

    def test_root_absolute_url_rewritten(self):
        css = '@charset "gb18030";\np { background: url(/OEBPS/img.png); }'
        out = _merge_two_epubs(self._book(css.encode("utf-8")),
                               self._book(b"p{color:red}"))
        css_out = _zip_entries(out)["b0/OEBPS/style.css"].decode("utf-8")
        self.assertIn("url(img.png)", css_out)
        self.assertNotIn("/OEBPS/", css_out)
        self.assertIn('@charset "utf-8";', css_out)
        self.assertEqual(lib.validate_output(out), [])

    def test_root_absolute_import_rewritten(self):
        css = '@import "/OEBPS/other.css";'
        out = _merge_two_epubs(self._book(css.encode("utf-8")),
                               self._book(b"p{color:red}"))
        css_out = _zip_entries(out)["b0/OEBPS/style.css"].decode("utf-8")
        self.assertIn('@import "other.css"', css_out)

    def test_relative_css_untouched(self):
        css = b"p { background: url(../img.png); }"
        out = _merge_two_epubs(self._book(css), self._book(b"p{color:red}"))
        self.assertEqual(_zip_entries(out)["b0/OEBPS/style.css"], css)


class TestLinkTocExclusion(unittest.TestCase):
    """无 nav 语义的链接列表目录页不计正文（文件名 + 链接密度双门槛）。"""

    CONTAINER = TestHrefEncoding.CONTAINER

    def _book(self, toc_name, n_links=6):
        links = "".join('<p><a href="ch%d.xhtml">第%d章</a></p>' % (i, i)
                        for i in range(1, n_links + 1))
        items = ('<item id="toc" href="%s" media-type="application/xhtml+xml"/>'
                 % quote(toc_name, safe="/"))
        items += "".join('<item id="c%d" href="ch%d.xhtml" '
                         'media-type="application/xhtml+xml"/>' % (i, i)
                         for i in range(1, n_links + 1))
        spine = '<itemref idref="toc"/>' + "".join(
            '<itemref idref="c%d"/>' % i for i in range(1, n_links + 1))
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>T</dc:title>'
               '</metadata><manifest>%s</manifest><spine>%s</spine></package>'
               ) % (items, spine)
        files = {"META-INF/container.xml": self.CONTAINER.encode("utf-8"),
                 "OEBPS/content.opf": opf.encode("utf-8"),
                 "OEBPS/" + toc_name: ("<html><body>%s</body></html>" % links).encode("utf-8")}
        for i in range(1, n_links + 1):
            files["OEBPS/ch%d.xhtml" % i] = (
                "<html><body><p>ch%d</p></body></html>" % i).encode("utf-8")
        return _make_epub(files)

    def test_link_toc_page_excluded(self):
        out = _merge_two_epubs(self._book("toc.xhtml"),
                               _make_min_epub(title="卷二", n_docs=1))
        entries = _zip_entries(out)
        self.assertFalse([n for n in entries if "toc.xhtml" in n])
        self.assertIn("b0/OEBPS/ch1.xhtml", entries)
        self.assertEqual(lib.validate_output(out), [])

    def test_non_toc_named_page_kept(self):
        # 名字不含 nav/toc 的页面即使链接密度高也不剔除（防误伤正文）
        out = _merge_two_epubs(self._book("index.xhtml"),
                               _make_min_epub(title="卷二", n_docs=1))
        self.assertIn("b0/OEBPS/index.xhtml", _zip_entries(out))

    def test_toc_named_page_without_links_kept(self):
        # 名字像目录但链接不足（<5）不剔除
        out = _merge_two_epubs(self._book("toc.xhtml", n_links=2),
                               _make_min_epub(title="卷二", n_docs=1))
        self.assertIn("b0/OEBPS/toc.xhtml", _zip_entries(out))


def _forge_central_dir_size(data: bytes, name: str, size: int) -> bytes:
    """改写中央目录里某条目的 uncompressed size（伪造 ZipBomb 用）。"""
    data = bytearray(data)
    idx = data.find(b"PK\x01\x02")
    while idx >= 0:
        n = struct.unpack_from("<H", data, idx + 28)[0]
        if bytes(data[idx + 46: idx + 46 + n]) == name.encode("utf-8"):
            struct.pack_into("<I", data, idx + 24, size)
            return bytes(data)
        idx = data.find(b"PK\x01\x02", idx + 4)
    raise AssertionError("central directory entry not found: %s" % name)


class TestBombAndHandleFixes(unittest.TestCase):
    """2026-09-08 第四轮：lite 路径 ZipBomb、句柄释放、UTF-16 解码。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="epub_merge_test_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_forged_central_dir_bomb_capped(self):
        # 伪造中央目录（声明 1KB、实际 64MB）：lite 路径不得一次性解压整条
        # （zipfile.read() 无参会按 MAX_N=2**31-1 一次性 decompress，旧实现
        # 实测 200MB 伪造包峰值 458MB）
        payload = b"\x00" * (64 * 1024 * 1024)
        packed = _make_epub({"META-INF/container.xml": payload})
        forged = _forge_central_dir_size(packed, "META-INF/container.xml", 1024)
        tracemalloc.start()
        try:
            with self.assertRaises(ValueError):
                lib.analyze_epub(forged, lite=True)
            _cur, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(
            peak, 32 * 1024 * 1024,
            "lite 路径一次性解压了伪造条目（峰值 %.1f MB）" % (peak / 1e6))

    def test_oversized_meta_entry_rejected(self):
        # 声明即超限的元数据条目直接拒绝（保留原语义）
        packed = _make_epub({"META-INF/container.xml": b"x" * (9 * 1024 * 1024)})
        with self.assertRaises(ValueError):
            lib._read_meta_entries(packed)

    def test_validate_output_releases_handle_on_error(self):
        # 失败路径必须释放句柄：异常回溯持有帧时，Windows 下文件会被锁住
        path = os.path.join(self.tmpdir, "not_epub.epub")
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("content.opf", b"<package/>")   # 缺 mimetype → 校验失败
        removed = False
        try:
            lib.validate_output(path)
        except ValueError:
            try:
                os.remove(path)          # 句柄未关则抛 WinError 32
                removed = True
            except OSError as err:
                self.fail("validate_output 失败后文件仍被占用：%s" % err)
        self.assertTrue(removed, "validate_output 未按预期失败")

    def test_utf16_decode(self):
        # 带 BOM：任意文本（UTF-32 BOM 以 UTF-16 BOM 开头，顺序不能错）
        self.assertEqual(lib._decode("中文正文".encode("utf-16")), "中文正文")
        self.assertEqual(lib._decode("中文正文".encode("utf-32")), "中文正文")
        # 无 BOM：按 `<` 的宽字符形态识别（XML/HTML 文本）
        doc = '<?xml version="1.0"?><html>中文</html>'
        self.assertEqual(lib._decode(doc.encode("utf-16-le")), doc)
        self.assertEqual(lib._decode(doc.encode("utf-16-be")), doc)


class TestCoverPathFix(unittest.TestCase):
    """extract_cover 支持路径（只解压封面条目，不读整本）。"""

    def test_extract_cover_path(self):
        container = (
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>')
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>T</dc:title>'
               '</metadata><manifest>'
               '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
               '<item id="c" href="cov.jpg" media-type="image/jpeg" '
               'properties="cover-image"/></manifest>'
               '<spine><itemref idref="ch1"/></spine></package>')
        data = _make_epub({
            "META-INF/container.xml": container.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": b"<html><body><p>x</p></body></html>",
            "OEBPS/cov.jpg": b"COVER",
        })
        tmp = tempfile.mkdtemp(prefix="epub_merge_test_")
        try:
            path = os.path.join(tmp, "a.epub")
            with open(path, "wb") as f:
                f.write(data)
            self.assertEqual(lib.extract_cover(path), (b"COVER", "jpg"))
            self.assertEqual(lib.extract_cover(data), (b"COVER", "jpg"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestEncryption(unittest.TestCase):
    """加密/DRM：正文加密拒绝、字体混淆剔除、rights.xml 拒绝。"""

    CONTAINER = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>')

    def _book(self, cipher_uris, resources=(), rights=False):
        items = ['<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>']
        for i, (name, mt) in enumerate(resources):
            items.append('<item id="r%d" href="%s" media-type="%s"/>' % (i, name, mt))
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>加密卷</dc:title>'
               '</metadata><manifest>%s</manifest>'
               '<spine><itemref idref="c1"/></spine></package>') % "".join(items)
        files = {
            "META-INF/container.xml": self.CONTAINER.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": b"<html><body><p>secret</p></body></html>",
        }
        for name, _mt in resources:
            files["OEBPS/" + name] = b"BINARY"
        if cipher_uris:
            refs = "".join(
                '<enc:EncryptedData><enc:CipherData>'
                '<enc:CipherReference URI="%s"/></enc:CipherData>'
                '</enc:EncryptedData>' % u for u in cipher_uris)
            files["META-INF/encryption.xml"] = (
                '<?xml version="1.0"?><encryption '
                'xmlns:enc="http://www.w3.org/2001/04/xmlenc#">%s</encryption>'
                % refs).encode("utf-8")
        if rights:
            files["META-INF/rights.xml"] = b"<rights/>"
        return _make_epub(files)

    def test_text_encryption_rejected(self):
        bad = self._book(["OEBPS/ch1.xhtml"])
        with self.assertRaises(ValueError):
            lib.analyze_epub(bad)
        with self.assertRaises(ValueError):
            lib.analyze_epub(bad, lite=True)
        good = _make_min_epub(title="卷二", n_docs=1)
        with self.assertRaises(ValueError):
            lib.merge_epubs([{"data": bad, "title": "加密卷"},
                             {"data": good, "title": "卷二"}],
                            {"title": "合集", "authors": ["作者"]})

    def test_rights_xml_rejected(self):
        with self.assertRaises(ValueError):
            lib.analyze_epub(self._book([], rights=True))

    def test_font_obfuscation_excluded(self):
        # 仅字体被混淆：preview 给告警码，merge 剔除字体、正文照常
        bad = self._book(["OEBPS/font.ttf"],
                         resources=[("font.ttf", "font/ttf")])
        info = lib.analyze_epub(bad, lite=True)
        self.assertIn(lib.WARN_ENCRYPTED_ASSETS, info["warnings"])
        good = _make_min_epub(title="卷二", n_docs=1)
        out = lib.merge_epubs([{"data": bad, "title": "加密卷"},
                               {"data": good, "title": "卷二"}],
                              {"title": "合集", "authors": ["作者"]})
        entries = _zip_entries(out)
        self.assertNotIn("b0/OEBPS/font.ttf", entries)
        self.assertIn("b0/OEBPS/ch1.xhtml", entries)
        self.assertEqual(lib.validate_output(out), [])


class TestReviewFixes2(unittest.TestCase):
    """目录层级 / nav 输出 / 别名去重 / 引用属性。"""

    CONTAINER = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>')

    def _book(self, docs, ncx=None, spine_refs=None, title="卷一"):
        items = "".join(
            '<item id="%s" href="%s" media-type="%s"/>' % (iid, href, mt)
            for iid, href, mt in docs)
        refs = "".join('<itemref idref="%s"/>' % i
                       for i in (spine_refs if spine_refs is not None
                                 else [i for i, _h, _m in docs]))
        ncx_item = ('<item id="ncx" href="toc.ncx" '
                    'media-type="application/x-dtbncx+xml"/>') if ncx else ""
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>%s</dc:title>'
               '</metadata><manifest>%s%s</manifest>'
               '<spine%s>%s</spine></package>'
               ) % (title, items, ncx_item, ' toc="ncx"' if ncx else "", refs)
        files = {"META-INF/container.xml": self.CONTAINER.encode("utf-8"),
                 "OEBPS/content.opf": opf.encode("utf-8")}
        for _iid, href, _mt in docs:
            files["OEBPS/" + href] = (
                "<html><body><p>%s</p></body></html>" % href).encode("utf-8")
        if ncx:
            files["OEBPS/toc.ncx"] = ncx.encode("utf-8")
        return _make_epub(files)

    def test_ncx_depth_preserved(self):
        docs = [("c1", "ch1.xhtml", "application/xhtml+xml"),
                ("c2", "ch2.xhtml", "application/xhtml+xml")]
        ncx = ('<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
               '<head></head><docTitle><text>卷一</text></docTitle><navMap>'
               '<navPoint id="n1"><navLabel><text>上卷</text></navLabel>'
               '<content src="ch1.xhtml"/>'
               '<navPoint id="n1a"><navLabel><text>第一章</text></navLabel>'
               '<content src="ch2.xhtml"/></navPoint>'
               '</navPoint></navMap></ncx>')
        data = self._book(docs, ncx=ncx)
        out = _merge_two_epubs(data, _make_min_epub(title="卷二", n_docs=1))
        root = ET.fromstring(_zip_entries(out)["toc.ncx"])
        ns = "{http://www.daisy.org/z3986/2005/ncx/}"
        book_parent = root.find("%snavMap/%snavPoint" % (ns, ns))
        # 源书父节点下第一级应保留“上卷”，其下再挂“第一章”
        nodes = book_parent.findall(ns + "navPoint")
        self.assertEqual(nodes[0].find(ns + "navLabel/%stext" % ns).text, "上卷")
        sub = nodes[0].findall(ns + "navPoint")
        self.assertEqual(sub[0].find(ns + "navLabel/%stext" % ns).text, "第一章")

    def test_nav_xhtml_generated(self):
        out = _merge_two_epubs(_make_min_epub(title="卷一", n_docs=1),
                               _make_min_epub(title="卷二", n_docs=1))
        entries = _zip_entries(out)
        self.assertIn("nav.xhtml", entries)
        nav = entries["nav.xhtml"].decode("utf-8")
        self.assertIn('epub:type="toc"', nav)
        self.assertIn("卷一", nav)
        self.assertIn('href="b0/OEBPS/ch1.xhtml"', nav)
        opf = entries["content.opf"].decode("utf-8")
        self.assertIn('properties="nav"', opf)
        self.assertEqual(lib.validate_output(out), [])

    def test_spine_alias_dedup(self):
        docs = [("c1", "ch1.xhtml", "application/xhtml+xml")]
        data = self._book(docs, spine_refs=["c1", "c1"])
        out = _merge_two_epubs(data, _make_min_epub(title="卷二", n_docs=1))
        entries = _zip_entries(out)
        opf = entries["content.opf"].decode("utf-8")
        self.assertEqual(opf.count('href="b0/OEBPS/ch1.xhtml"'), 1)
        # b0: 1 正文 + 1 分卷；b1: 1 正文 + 1 分卷
        self.assertEqual(lib.analyze_epub(out)["spine_count"], 4)

    def test_srcset_poster_data_rewritten(self):
        container = self.CONTAINER.encode("utf-8")
        opf = ('<?xml version="1.0"?><package version="2.0" '
               'xmlns="http://www.idpf.org/2007/opf" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:identifier id="u">u</dc:identifier><dc:title>卷一</dc:title>'
               '</metadata><manifest>'
               '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
               '<item id="a" href="a.png" media-type="image/png"/>'
               '<item id="p" href="p.jpg" media-type="image/jpeg"/>'
               '<item id="o" href="o.bin" media-type="application/octet-stream"/>'
               '</manifest><spine><itemref idref="c1"/></spine></package>')
        doc = ('<html><body><img srcset="/OEBPS/a.png 1x, b.png 2x"/>'
               '<video poster="/OEBPS/p.jpg"></video>'
               '<object data="/OEBPS/o.bin"></object></body></html>')
        packed = _make_epub({
            "META-INF/container.xml": container,
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": doc.encode("utf-8"),
            "OEBPS/a.png": b"PNG", "OEBPS/p.jpg": b"JPG", "OEBPS/o.bin": b"BIN",
        })
        out = _merge_two_epubs(packed, _make_min_epub(title="卷二", n_docs=1))
        out_doc = _zip_entries(out)["b0/OEBPS/ch1.xhtml"].decode("utf-8")
        self.assertIn('srcset="a.png 1x, b.png 2x"', out_doc)
        self.assertIn('poster="p.jpg"', out_doc)
        self.assertIn('data="o.bin"', out_doc)

    def test_srcset_with_data_uri_untouched(self):
        # data URI 负载自带逗号，不能按逗号切分候选（否则 base64 被改坏）；
        # 含 data: 的整组 srcset 保守跳过
        text = '<img srcset="data:image/png;base64,AAAA 1x, /OEBPS/a.png 2x"/>'
        out, _warns = lib._rewrite_doc_refs(
            text, "OEBPS", "b0/OEBPS", {"OEBPS/a.png": "b0/OEBPS/a.png"})
        self.assertEqual(out, text)


class TestProgressAndCancel(unittest.TestCase):
    def _books(self, n=3):
        return [_make_min_epub(title="卷%d" % i, n_docs=1) for i in range(1, n + 1)]

    def test_progress_callback_order(self):
        calls = []
        lib.merge_epubs(
            [{"data": b, "title": "卷%d" % i}
             for i, b in enumerate(self._books(), 1)],
            {"title": "合集", "authors": ["作者"]},
            {"progress_cb": lambda i, n: calls.append((i, n))})
        self.assertEqual(calls, [(1, 3), (2, 3), (3, 3)])

    def test_cancel_stops_between_books(self):
        class _Cancel:
            flag = False

            def is_set(self):
                return self.flag

        ev = _Cancel()

        def cb(i, _n):
            if i == 1:
                ev.flag = True

        with self.assertRaises(lib.MergeCancelled):
            lib.merge_epubs(
                [{"data": b, "title": "卷%d" % i}
                 for i, b in enumerate(self._books(), 1)],
                {"title": "合集", "authors": ["作者"]},
                {"progress_cb": cb, "cancel_event": ev})


class TestPureHelpers(unittest.TestCase):
    def test_ordered_unique(self):
        self.assertEqual(lib.ordered_unique(["a", " a ", None, "", "b", "a"]),
                         ["a", "b"])
        self.assertEqual(lib.ordered_unique(None), [])

    def test_default_merge_title(self):
        self.assertEqual(lib.default_merge_title(["A", "B"]), "A，B合集")
        self.assertEqual(len(lib.default_merge_title(["x" * 80, "y" * 80])), 100)

    def test_normalize_book_ids(self):
        self.assertEqual(lib.normalize_book_ids([3, "1"]), [3, 1])
        for bad in ([1], [1, 1, 2], [1, "x"], "1,2"):
            with self.assertRaises(ValueError):
                lib.normalize_book_ids(bad)
        # 本数上限边界：恰好 MERGE_MAX_BOOKS 通过，超一本报错
        at_limit = list(range(1, lib.MERGE_MAX_BOOKS + 1))
        self.assertEqual(len(lib.normalize_book_ids(at_limit)), lib.MERGE_MAX_BOOKS)
        with self.assertRaises(ValueError):
            lib.normalize_book_ids(at_limit + [lib.MERGE_MAX_BOOKS + 1])

    def test_coerce_bool(self):
        for v in ("false", "0", "no", "", False):
            self.assertFalse(lib.coerce_bool(v, False))
        for v in ("true", "1", "yes", True, 1):
            self.assertTrue(lib.coerce_bool(v, False))
        self.assertTrue(lib.coerce_bool(None, True))
        self.assertFalse(lib.coerce_bool(None, False))

    def test_clean_text_and_list(self):
        self.assertEqual(lib.clean_text(None), "")
        self.assertEqual(lib.clean_text("  abc  "), "abc")
        self.assertEqual(lib.clean_text("abcdef", 3), "abc")
        self.assertEqual(lib.clean_str_list([" a ", None, "", 3]), ["a", "3"])
        with self.assertRaises(ValueError):
            lib.clean_str_list("abc")


class TestHtmlBlock(unittest.TestCase):
    def test_plain_text_with_lt_escaped(self):
        out = lib.compose_description(
            [{"title": "卷一", "comments": "3 < 5"}])
        self.assertIn("3 &lt; 5", out)
        self.assertNotIn("3 < 5", out)

    def test_html_comments_kept(self):
        out = lib.compose_description(
            [{"title": "卷一", "comments": "<p>简介</p>"}])
        self.assertIn("<p>简介</p>", out)


class TestHtmlMediaTypeNormalize(unittest.TestCase):
    """2026-09-12 review 修复：text/html 内容文档出包归一 application/xhtml+xml。

    EPUB3 内容文档只允许 xhtml media-type（version=3.0 的包里保留 text/html
    会被 epubcheck 判违规）；归一只改 OPF 描述、不动文档字节，validate_output
    对 text/html 守门防回归。
    """

    def _html_mt_book(self, mark):
        """spine 两篇：ch1 标 text/html、ch2 标 xhtml；另附 manifest 未列的散件 stray.html。"""
        container = (
            '<?xml version="1.0"?>'
            '<container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>')
        docs = [("ch1", "ch1.xhtml", "text/html"),
                ("ch2", "ch2.xhtml", "application/xhtml+xml")]
        opf = _build_opf("%s卷" % mark, ("作者A",), docs, ncx=True)
        files = {
            "META-INF/container.xml": container.encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml":
                ('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                 '<p>%s-1</p></body></html>' % mark).encode("utf-8"),
            "OEBPS/ch2.xhtml":
                ('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                 '<p>%s-2</p></body></html>' % mark).encode("utf-8"),
            "OEBPS/stray.html":
                b'<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                b"<p>stray</p></body></html>",
        }
        files["OEBPS/toc.ncx"] = _build_ncx(
            "%s卷" % mark,
            [("ch1.xhtml", "第1章"), ("ch2.xhtml", "第2章")]).encode("utf-8")
        return _make_epub(files)

    def test_text_html_relabeled_and_bytes_kept(self):
        merged = lib.merge_epubs(
            [{"data": self._html_mt_book("甲"), "title": "甲卷"},
             {"data": _make_min_epub(title="乙卷", n_docs=1), "title": "乙卷"}],
            {"title": "合集", "authors": ["作者"]})
        root = ET.fromstring(zipfile.ZipFile(io.BytesIO(merged)).read("content.opf"))
        _OPF = "{http://www.idpf.org/2007/opf}"
        mts = {i.get("href"): i.get("media-type")
               for i in root.iter(_OPF + "item")}
        self.assertEqual(mts["b0/OEBPS/ch1.xhtml"], "application/xhtml+xml")
        self.assertEqual(mts["b0/OEBPS/ch2.xhtml"], "application/xhtml+xml")
        # 散件 stray.html：扩展名原样保留（引用不改名的无损前提），仅 media-type 归一
        self.assertEqual(mts["b0/OEBPS/stray.html"], "application/xhtml+xml")
        self.assertNotIn("text/html", set(mts.values()))
        # 文档字节不动（无损）
        self.assertEqual(
            zipfile.ZipFile(io.BytesIO(merged)).read("b0/OEBPS/ch1.xhtml"),
            ('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
             "<p>甲-1</p></body></html>").encode("utf-8"))
        # 出包守门通过
        lib.validate_output(merged)

    def test_relabeled_warning_logged(self):
        with self.assertLogs(level="WARNING") as cm:
            lib.merge_epubs(
                [{"data": self._html_mt_book("甲"), "title": "甲卷"},
                 {"data": _make_min_epub(title="乙卷", n_docs=1), "title": "乙卷"}],
                {"title": "合集", "authors": ["作者"]})
        self.assertTrue(any("text/html" in m for m in cm.output),
                        "未记录 text/html 改标告警：%s" % cm.output)

    def test_validate_output_rejects_text_html(self):
        opf = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package version="3.0" xmlns="http://www.idpf.org/2007/opf" '
            'unique-identifier="uid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:identifier id="uid">u</dc:identifier>'
            "<dc:title>t</dc:title>"
            '<meta property="dcterms:modified">2026-09-12T00:00:00Z</meta>'
            "</metadata>"
            '<manifest><item id="c1" href="ch1.xhtml" media-type="text/html"/></manifest>'
            "<spine><itemref idref=\"c1\"/></spine></package>")
        packed = _make_epub({
            "META-INF/container.xml":
                b'<?xml version="1.0"?>'
                b'<container version="1.0" '
                b'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                b'<rootfiles><rootfile full-path="content.opf" '
                b'media-type="application/oebps-package+xml"/></rootfiles></container>',
            "content.opf": opf.encode("utf-8"),
            "ch1.xhtml": b"<html><body><p>x</p></body></html>",
        })
        with self.assertRaises(ValueError) as ctx:
            lib.validate_output(packed)
        self.assertIn("text/html", str(ctx.exception))


class TestMergeMarkerAndDetection(unittest.TestCase):
    """合集 marker / 旧版识别 / analyze.merged 字段。"""

    def _merge_two(self):
        return lib.merge_epubs(
            [{"data": _make_min_epub(title="卷一", n_docs=1), "title": "卷一"},
             {"data": _make_min_epub(title="卷二", n_docs=1), "title": "卷二"}],
            {"title": "合集", "authors": []})

    def test_marker_roundtrip_and_lite(self):
        out = self._merge_two()
        full = lib.analyze_epub(out)
        lite = lib.analyze_epub(out, lite=True)
        expected = [{"title": "卷一", "prefix": "b0/"},
                    {"title": "卷二", "prefix": "b1/"}]
        self.assertEqual(full["merged"]["version"], lib.MERGE_MARKER_VERSION)
        self.assertEqual(full["merged"]["books"], expected)
        self.assertEqual(lite["merged"], full["merged"])

    def test_normal_book_has_no_merged(self):
        self.assertIsNone(lib.analyze_epub(_make_min_epub())["merged"])

    def test_marker_in_opf_and_validate(self):
        out = self._merge_two()
        entries = _zip_entries(out)
        opf = entries["content.opf"].decode("utf-8")
        self.assertIn('property="mybooks:merge"', opf)
        self.assertIn('prefix="%s"' % lib.MERGE_MARKER_PREFIX, opf)
        self.assertEqual(lib.validate_output(out), [])

    def test_marker_title_escaped(self):
        out = lib.merge_epubs(
            [{"data": _make_min_epub(title="安全标题", n_docs=1),
              "title": 'A & <B> "C"'},
             {"data": _make_min_epub(title="卷二", n_docs=1), "title": "卷二"}],
            {"title": "合集", "authors": []})
        merged = lib.analyze_epub(out)["merged"]
        self.assertEqual(merged["books"][0]["title"], 'A & <B> "C"')
        # 写 marker 时若不转义，OPF 会变成非法 XML；这里必须过守门
        self.assertEqual(lib.validate_output(out), [])

    def test_marker_control_chars_sanitized(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})

        def _patch_marker(raw):
            import json as _json
            payload = {"v": 1, "books": [
                {"title": "A\u0001X", "prefix": "b0/"},
                {"title": "B\ud800Y", "prefix": "b1/"},
            ]}
            text = raw.decode("utf-8")
            repl = ('<meta property="mybooks:merge">%s</meta>'
                    % _json.dumps(payload, ensure_ascii=True))
            text = re.sub(
                r'<meta property="mybooks:merge">.*?</meta>',
                lambda _m: repl, text, flags=re.S)
            return text.encode("utf-8")

        patched = _patch_zip_entry(coll, "content.opf", _patch_marker)
        merged = lib.analyze_epub(patched)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]], ["AX", "BY"])
        # 展开后再合并一次，确认脏字符没有破坏输出合法性
        out = lib.merge_epubs(
            [{"data": patched, "title": "AB合集"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        self.assertEqual(lib.validate_output(out), [])

    def test_marker_empty_titles_fallback(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})

        def _empty_titles(raw):
            import json as _json
            payload = {"v": 1, "books": [
                {"title": "", "prefix": "b0/"},
                {"title": "", "prefix": "b1/"},
            ]}
            text = raw.decode("utf-8")
            repl = ('<meta property="mybooks:merge">%s</meta>'
                    % _json.dumps(payload))
            text = re.sub(
                r'<meta property="mybooks:merge">.*?</meta>',
                lambda _m: repl, text, flags=re.S)
            return text.encode("utf-8")

        patched = _patch_zip_entry(coll, "content.opf", _empty_titles)
        merged = lib.analyze_epub(patched)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["分册1", "分册2"])

    def test_parse_marker_rejects_bad_payloads(self):
        self.assertIsNone(lib.parse_merge_marker("<package/>"))
        payloads = (
            "not-json",
            '{"v":2,"books":[]}',
            '{"v":1,"books":[{"title":"A","prefix":"../evil/"}]}',
            '{"v":1,"books":[{"title":"A","prefix":"b0/"}]}',
        )
        for payload in payloads:
            opf = '<meta property="mybooks:merge">%s</meta>' % payload
            self.assertIsNone(lib.parse_merge_marker(opf))


def _strip_merge_marker(data: bytes) -> bytes:
    """模拟旧版产物：移除 marker meta 与 package prefix 声明。"""
    entries = _zip_entries(data)
    opf = entries["content.opf"].decode("utf-8")
    opf = re.sub(r'<meta property="mybooks:merge">.*?</meta>', "",
                 opf, flags=re.S)
    opf = opf.replace(' prefix="mybooks: https://mybooks.top/ns/merge#"', "")
    entries["content.opf"] = opf.encode("utf-8")
    return _make_epub(entries)


def _patch_zip_entry(data: bytes, name: str, fn) -> bytes:
    entries = _zip_entries(data)
    entries[name] = fn(entries[name])
    return _make_epub(entries)


class TestLegacyMergedDetection(unittest.TestCase):
    """旧版产物（无 marker）：contributor + NCX + bN/ 前缀识别。"""

    def test_legacy_flat(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})
        merged = lib.analyze_epub(_strip_merge_marker(coll))["merged"]
        self.assertEqual(merged["version"], 0)
        self.assertEqual([b["title"] for b in merged["books"]], ["A", "B"])
        self.assertEqual([b["prefix"] for b in merged["books"]],
                         ["b0/", "b1/"])

    def test_legacy_nested_recursive(self):
        coll1 = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        nested = lib.merge_epubs(
            [{"data": coll1, "title": "ABC合集"},
             {"data": _make_min_epub(title="D", n_docs=1), "title": "D"}],
            {"title": "ABCD合集", "authors": []},
            {"expand_merged": False})
        merged = lib.analyze_epub(_strip_merge_marker(nested))["merged"]
        self.assertEqual(merged["version"], 0)
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["A", "B", "C", "D"])
        self.assertEqual([b["prefix"] for b in merged["books"]],
                         ["b0/b0/", "b0/b1/", "b0/b2/", "b1/"])

    def test_marker_nested_recurses(self):
        coll1 = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})
        nested = lib.merge_epubs(
            [{"data": coll1, "title": "AB合集"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "ABC合集", "authors": []},
            {"expand_merged": False})
        merged = lib.analyze_epub(nested)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["A", "B", "C"])

    def test_divider_off_legacy(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []},
            {"divider": False})
        merged = lib.analyze_epub(_strip_merge_marker(coll))["merged"]
        self.assertEqual([b["title"] for b in merged["books"]], ["A", "B"])

    def test_internal_b_folders_not_mistaken_for_nested(self):
        """正常书内部恰有 b0/、b1/ 子目录时，无分卷页证据不得递归拆书。"""
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=2), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=2), "title": "B"}],
            {"title": "AB合集", "authors": []})

        def _fake_nested(raw):
            text = raw.decode("utf-8")
            text = text.replace("b0/OEBPS/ch1.xhtml", "b0/b0/OEBPS/ch1.xhtml")
            text = text.replace("b0/OEBPS/ch2.xhtml", "b0/b1/OEBPS/ch2.xhtml")
            return text.encode("utf-8")

        patched = _patch_zip_entry(coll, "toc.ncx", _fake_nested)
        merged = lib.analyze_epub(patched)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["A", "B"])

    def test_marker_bad_prefix_falls_back_to_legacy(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})

        def _bad_prefix(raw):
            text = raw.decode("utf-8")
            return text.replace('"prefix":"b1/"', '"prefix":"b9/"').encode("utf-8")

        patched = _patch_zip_entry(coll, "content.opf", _bad_prefix)
        merged = lib.analyze_epub(patched)["merged"]
        # marker 校验失败 → 回退旧版识别（contributor + NCX），不是坏 marker
        self.assertEqual(merged["version"], 0)
        self.assertEqual([b["title"] for b in merged["books"]], ["A", "B"])

    def test_marker_overlapping_prefix_falls_back(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})

        def _overlap(raw):
            text = raw.decode("utf-8")
            return text.replace('"prefix":"b1/"', '"prefix":"b0/b0/"').encode("utf-8")

        patched = _patch_zip_entry(coll, "content.opf", _overlap)
        merged = lib.analyze_epub(patched)["merged"]
        self.assertEqual(merged["version"], 0)
        self.assertEqual([b["title"] for b in merged["books"]], ["A", "B"])

    def test_validate_leaves_requires_content(self):
        leaves = [{"title": "A", "prefix": "b0/"},
                  {"title": "B", "prefix": "b1/"}]
        # A 只拥有分卷页：坏结构，不得展开
        self.assertFalse(lib._validate_merge_leaves(
            leaves, ["b0_divider.xhtml", "b1_divider.xhtml",
                     "b1/OEBPS/ch1.xhtml"]))
        self.assertTrue(lib._validate_merge_leaves(
            leaves, ["b0_divider.xhtml", "b0/OEBPS/ch1.xhtml",
                     "b1_divider.xhtml", "b1/OEBPS/ch1.xhtml"]))

    def test_leaf_with_only_divider_not_expanded(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=2), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=2), "title": "B"}],
            {"title": "AB合集", "authors": []})
        entries = _zip_entries(coll)
        entries.pop("b0/OEBPS/ch1.xhtml")
        entries.pop("b0/OEBPS/ch2.xhtml")
        broken = _make_epub(entries)
        self.assertIsNone(lib.analyze_epub(broken)["merged"])
        out = lib.merge_epubs(
            [{"data": broken, "title": "AB合集"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "合集", "authors": []})
        marker = lib.parse_merge_marker(
            _zip_entries(out)["content.opf"].decode("utf-8"))
        self.assertEqual([b["title"] for b in marker["books"]],
                         ["AB合集", "C"])

    def test_legacy_end_to_end_expand(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})
        legacy = _strip_merge_marker(coll)
        out = lib.merge_epubs(
            [{"data": legacy, "title": "AB合集"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        merged = lib.analyze_epub(out)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["A", "B", "C"])
        # analyze 会递归识别嵌套结构；必须同时校验物理产物已按叶子拆分
        marker = lib.parse_merge_marker(
            _zip_entries(out)["content.opf"].decode("utf-8"))
        self.assertEqual([b["title"] for b in marker["books"]],
                         ["A", "B", "C"])
        spine = lib.analyze_epub(out)["spine_files"]
        for idx in range(3):
            self.assertIn("b%d_divider.xhtml" % idx, spine)
        self.assertEqual(lib.validate_output(out), [])

    def test_legacy_nested_divider_off_one_level(self):
        coll1 = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []},
            {"divider": False})
        nested = lib.merge_epubs(
            [{"data": coll1, "title": "AB合集"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "ABC合集", "authors": []},
            {"expand_merged": False, "divider": False})
        legacy = _strip_merge_marker(nested)
        merged = lib.analyze_epub(legacy)["merged"]
        # 无分卷页证据：只能确认外层两层，内层 AB 合集保持 1 卷
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["AB合集", "C"])

    def test_marker_without_ncx_expands(self):
        coll = lib.merge_epubs(
            [{"data": _make_min_epub(title="A", n_docs=1), "title": "A"},
             {"data": _make_min_epub(title="B", n_docs=1), "title": "B"}],
            {"title": "AB合集", "authors": []})
        entries = _zip_entries(coll)
        entries.pop("toc.ncx")
        opf = entries["content.opf"].decode("utf-8")
        opf = re.sub(r'<item id="ncx"[^>]*/>', "", opf)
        entries["content.opf"] = opf.encode("utf-8")
        no_ncx = _make_epub(entries)
        merged = lib.analyze_epub(no_ncx)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]], ["A", "B"])
        out = lib.merge_epubs(
            [{"data": no_ncx, "title": "AB合集"},
             {"data": _make_min_epub(title="C", n_docs=1), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        self.assertEqual(lib.validate_output(out), [])


class TestMergeExpand(unittest.TestCase):
    """合集自动展开为叶子卷。"""

    def _book(self, title, n_docs=2):
        return _make_min_epub(title=title, n_docs=n_docs, mark=title)

    def _three_plus_one_inputs(self):
        coll = lib.merge_epubs(
            [{"data": self._book("A"), "title": "A"},
             {"data": self._book("B"), "title": "B"},
             {"data": self._book("C"), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        return ([{"data": coll, "title": "ABC合集"},
                 {"data": self._book("D"), "title": "D"}],
                {"title": "ABCD合集", "authors": []})

    def _three_plus_one(self, **options):
        inputs, meta = self._three_plus_one_inputs()
        return lib.merge_epubs(inputs, meta, options or None)

    def test_expand_ignores_stale_merged_none(self):
        """调用方缓存的 merged=None 不可信：源文件可能已被替换成合集。"""
        inputs, _meta = self._three_plus_one_inputs()
        jobs = lib.expand_merge_inputs([
            {"data": inputs[0]["data"], "title": "ABC合集", "merged": None},
            {"data": inputs[1]["data"], "title": "D"},
        ])
        self.assertEqual(sum(len(job["segments"]) for job in jobs), 4)

    def test_three_plus_one(self):
        out = self._three_plus_one()
        info = lib.analyze_epub(out)
        self.assertEqual([b["title"] for b in info["merged"]["books"]],
                         ["A", "B", "C", "D"])
        self.assertEqual([b["prefix"] for b in info["merged"]["books"]],
                         ["b0/", "b1/", "b2/", "b3/"])
        self.assertEqual(len(info["spine_files"]), 4 + 8)
        entries = _zip_entries(out)
        for idx, title in enumerate(("A", "B", "C", "D")):
            divider = entries["b%d_divider.xhtml" % idx].decode("utf-8")
            self.assertIn("<h1>%s</h1>" % title, divider)
            self.assertIn("共4卷", divider)
        ncx = entries["toc.ncx"].decode("utf-8")
        labels = re.findall(
            r'<navPoint id="m\d+"[^>]*><navLabel><text>([^<]+)</text>',
            ncx)
        self.assertEqual(labels, ["A", "B", "C", "D"])
        self.assertNotIn("ABC合集", ncx)
        self.assertEqual(lib.validate_output(out), [])

    def test_toc_children_preserved(self):
        out = self._three_plus_one()
        ncx = _zip_entries(out)["toc.ncx"].decode("utf-8")
        self.assertEqual(ncx.count("第1章"), 4)
        self.assertEqual(ncx.count("第2章"), 4)
        # 不只看出现次数：确认章节挂在正确的卷节点下、路径前缀正确
        ns = {"ncx": "http://www.daisy.org/z3986/2005/ncx/"}
        root = ET.fromstring(ncx.encode("utf-8"))
        top = root.findall("./ncx:navMap/ncx:navPoint", ns)
        labels = [n.find("ncx:navLabel/ncx:text", ns).text for n in top]
        self.assertEqual(labels, ["A", "B", "C", "D"])
        for idx, node in enumerate(top):
            src = node.find("ncx:content", ns).get("src")
            self.assertEqual(src, "b%d_divider.xhtml" % idx)
            kids = node.findall("./ncx:navPoint", ns)
            self.assertEqual(
                [k.find("ncx:navLabel/ncx:text", ns).text for k in kids],
                ["第1章", "第2章"])
            for kid in kids:
                kid_src = kid.find("ncx:content", ns).get("src")
                self.assertTrue(kid_src.startswith("b%d/" % idx), kid_src)

    def test_resources_preserved(self):
        out = self._three_plus_one()
        entries = _zip_entries(out)
        for idx, title in enumerate(("A", "B", "C", "D")):
            self.assertIn("mark-%s" % title,
                          entries["b%d/OEBPS/style.css" % idx].decode("utf-8"))

    def test_expand_preserves_image_resource(self):
        docs = [("ch1", "ch1.xhtml", "application/xhtml+xml")]
        opf = _build_opf("A", ("作者A",), docs,
                         resources=[("img", "img.png", "image/png")])
        files = {
            "META-INF/container.xml": (
                '<?xml version="1.0"?>'
                '<container version="1.0" '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" '
                'media-type="application/oebps-package+xml"/></rootfiles>'
                '</container>').encode("utf-8"),
            "OEBPS/content.opf": opf.encode("utf-8"),
            "OEBPS/ch1.xhtml": (
                '<html><body><img src="img.png"/></body></html>'
            ).encode("utf-8"),
            "OEBPS/img.png": b"PNG-DATA",
            "OEBPS/toc.ncx": _build_ncx(
                "A", [("ch1.xhtml", "第1章")]).encode("utf-8"),
        }
        source = _make_epub(files)
        coll = lib.merge_epubs(
            [{"data": source, "title": "A"},
             {"data": self._book("B"), "title": "B"}],
            {"title": "AB合集", "authors": []})
        out = lib.merge_epubs(
            [{"data": coll, "title": "AB合集"},
             {"data": self._book("C"), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        entries = _zip_entries(out)
        self.assertEqual(entries["b0/OEBPS/img.png"], b"PNG-DATA")
        self.assertIn(b'src="img.png"', entries["b0/OEBPS/ch1.xhtml"])
        self.assertEqual(lib.validate_output(out), [])

    def test_content_file_named_like_divider_kept(self):
        """正文文件恰好叫 b1_divider.xhtml 时只能跳过本卷自己的分卷页。"""
        source = _make_min_epub(title="A", n_docs=1)
        entries = _zip_entries(source)
        entries["OEBPS/b1_divider.xhtml"] = entries.pop("OEBPS/ch1.xhtml")
        for name in ("OEBPS/content.opf", "OEBPS/toc.ncx"):
            entries[name] = entries[name].replace(
                b"ch1.xhtml", b"b1_divider.xhtml")
        source = _make_epub(entries)
        coll = lib.merge_epubs(
            [{"data": source, "title": "A"},
             {"data": self._book("B"), "title": "B"}],
            {"title": "AB合集", "authors": []})
        out = lib.merge_epubs(
            [{"data": coll, "title": "AB合集"},
             {"data": self._book("C"), "title": "C"}],
            {"title": "ABC合集", "authors": []})
        self.assertIn("b0/OEBPS/b1_divider.xhtml", _zip_entries(out))
        # 不只看 ZIP 里有没有：必须仍在 spine 阅读顺序里（A 卷内，B 卷之前）
        spine = lib.analyze_epub(out)["spine_files"]
        chapter = "b0/OEBPS/b1_divider.xhtml"
        self.assertIn(chapter, spine)
        self.assertLess(spine.index("b0_divider.xhtml"), spine.index(chapter))
        self.assertLess(spine.index(chapter), spine.index("b1_divider.xhtml"))
        self.assertEqual(lib.validate_output(out), [])

    def test_mixed_sources_order(self):
        coll_bc = lib.merge_epubs(
            [{"data": self._book("B"), "title": "B"},
             {"data": self._book("C"), "title": "C"}],
            {"title": "BC合集", "authors": []})
        coll_ef = lib.merge_epubs(
            [{"data": self._book("E"), "title": "E"},
             {"data": self._book("F"), "title": "F"}],
            {"title": "EF合集", "authors": []})
        out = lib.merge_epubs(
            [{"data": coll_bc, "title": "BC合集"},
             {"data": self._book("D"), "title": "D"},
             {"data": coll_ef, "title": "EF合集"}],
            {"title": "合集", "authors": []})
        merged = lib.analyze_epub(out)["merged"]
        self.assertEqual([b["title"] for b in merged["books"]],
                         ["B", "C", "D", "E", "F"])
        spine = lib.analyze_epub(out)["spine_files"]
        for idx in range(5):
            self.assertIn("b%d_divider.xhtml" % idx, spine)
        self.assertEqual([b["prefix"] for b in merged["books"]],
                         ["b0/", "b1/", "b2/", "b3/", "b4/"])

    def test_source_divider_off(self):
        coll = lib.merge_epubs(
            [{"data": self._book("A"), "title": "A"},
             {"data": self._book("B"), "title": "B"}],
            {"title": "AB合集", "authors": []},
            {"divider": False})
        out = lib.merge_epubs(
            [{"data": coll, "title": "AB合集"},
             {"data": self._book("C"), "title": "C"}],
            {"title": "ABC合集", "authors": []},
            {"divider": False})
        info = lib.analyze_epub(out)
        self.assertEqual([b["title"] for b in info["merged"]["books"]],
                         ["A", "B", "C"])
        self.assertFalse([n for n in info["spine_files"] if "divider" in n])

    def test_expand_disabled_keeps_nested(self):
        out = self._three_plus_one(expand_merged=False)
        # 物理结构仍是 2 卷（合集 + D）；analyze 会递归识别出内部 A/B/C，
        # 这是预览层的预期行为，不代表本次合并没有遵守 expand_merged=False
        entries = _zip_entries(out)
        marker = lib.parse_merge_marker(
            entries["content.opf"].decode("utf-8"))
        self.assertEqual([b["title"] for b in marker["books"]],
                         ["ABC合集", "D"])
        self.assertIn("b0/b0_divider.xhtml", lib.analyze_epub(out)["spine_files"])

    def test_expand_limit(self):
        coll = lib.merge_epubs(
            [{"data": self._book("A"), "title": "A"},
             {"data": self._book("B"), "title": "B"}],
            {"title": "AB合集", "authors": []})
        old_max = lib.MERGE_MAX_BOOKS
        lib.MERGE_MAX_BOOKS = 3
        try:
            with self.assertRaises(ValueError):
                lib.merge_epubs(
                    [{"data": coll, "title": "AB合集"},
                     {"data": self._book("C"), "title": "C"},
                     {"data": self._book("D"), "title": "D"}],
                    {"title": "合集", "authors": []})
        finally:
            lib.MERGE_MAX_BOOKS = old_max

    def test_progress_per_leaf(self):
        seen = []
        self._three_plus_one(
            progress_cb=lambda idx, total: seen.append((idx, total)))
        self.assertEqual(seen, [(1, 4), (2, 4), (3, 4), (4, 4)])

    def test_cancel_between_leaves(self):
        import threading
        cancel = threading.Event()

        def _progress(idx, _total):
            if idx == 2:
                cancel.set()

        with self.assertRaises(lib.MergeCancelled):
            self._three_plus_one(progress_cb=_progress,
                                 cancel_event=cancel)

    def test_out_path(self):
        inputs, meta = self._three_plus_one_inputs()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.epub")
            self.assertIsNone(lib.merge_epubs(
                inputs, meta, {"out_path": path}))
            info = lib.analyze_epub(path)
            self.assertEqual([b["title"] for b in info["merged"]["books"]],
                             ["A", "B", "C", "D"])
            lib.validate_output(path)

    def test_invalid_structure_falls_back_to_single(self):
        coll = lib.merge_epubs(
            [{"data": self._book("A"), "title": "A"},
             {"data": self._book("B"), "title": "B"}],
            {"title": "AB合集", "authors": []})
        entries = _zip_entries(coll)
        opf = entries["content.opf"].decode("utf-8")
        opf = re.sub(r'<meta property="mybooks:merge">.*?</meta>', "",
                     opf, flags=re.S)
        opf = re.sub(r"<dc:contributor>.*?</dc:contributor>", "", opf,
                     flags=re.S)
        entries["content.opf"] = opf.encode("utf-8")
        broken = _make_epub(entries)
        out = lib.merge_epubs(
            [{"data": broken, "title": "损坏合集"},
             {"data": self._book("C"), "title": "C"}],
            {"title": "合集", "authors": []})
        # 识别失败时按 1 本处理：物理产物 marker 只记 2 卷；
        # analyze 仍可能递归识别其内部结构（预览语义），这里校验物理结构
        marker = lib.parse_merge_marker(
            _zip_entries(out)["content.opf"].decode("utf-8"))
        self.assertEqual([b["title"] for b in marker["books"]],
                         ["损坏合集", "C"])

    def test_input_total_counts_unique_source(self):
        inputs, meta = self._three_plus_one_inputs()
        coll_size = len(inputs[0]["data"])
        unique = coll_size + len(inputs[1]["data"])
        doubled = coll_size * 2 + len(inputs[1]["data"])
        old = lib.MERGE_MAX_INPUT_TOTAL
        try:
            # 阈值设在 unique 与“按展开卷重复计”的 doubled 之间：
            # 若实现按 segment 重复累加，这个正常合集会被误拒
            lib.MERGE_MAX_INPUT_TOTAL = (unique + doubled) // 2
            out = lib.merge_epubs(inputs, meta)
            self.assertEqual(
                [b["title"] for b in lib.analyze_epub(out)["merged"]["books"]],
                ["A", "B", "C", "D"])
            lib.MERGE_MAX_INPUT_TOTAL = unique - 1
            with self.assertRaises(ValueError):
                lib.merge_epubs(inputs, meta)
        finally:
            lib.MERGE_MAX_INPUT_TOTAL = old

    def test_cancel_before_inspection(self):
        import threading
        cancel = threading.Event()
        cancel.set()
        inputs, _meta = self._three_plus_one_inputs()
        with self.assertRaises(lib.MergeCancelled):
            lib.expand_merge_inputs(
                [{"data": inputs[0]["data"], "title": "合集"}],
                cancel_event=cancel)


class TestDescriptionSplit(unittest.TestCase):
    """合集简介按【书名】拆回逐本块。"""

    def test_basic_split(self):
        text = lib.compose_description([
            {"title": "A", "comments": "<p>简介A</p>"},
            {"title": "B", "comments": "简介B"},
        ])
        blocks = lib.split_composed_description(text, ["A", "B"])
        self.assertEqual(blocks, ["<p>简介A</p>", "简介B"])

    def test_isbn_tail_stripped(self):
        isbns = ["978-7-123-45678-9", "978-7-123-45679-6"]
        text = lib.compose_description([
            {"title": "A", "comments": "简介A"},
            {"title": "B", "comments": "简介B"},
        ], isbns)
        blocks = lib.split_composed_description(text, ["A", "B"])
        self.assertNotIn("ISBN", blocks[-1])
        rebuilt = lib.compose_description([
            {"title": "A", "comments": blocks[0], "html": True},
            {"title": "B", "comments": blocks[1], "html": True},
        ], isbns)
        self.assertEqual(rebuilt.count("ISBN："), 1)

    def test_missing_title_returns_none(self):
        text = lib.compose_description([
            {"title": "A", "comments": "简介A"},
            {"title": "B", "comments": "简介B"},
        ])
        self.assertIsNone(lib.split_composed_description(text, ["A", "X"]))

    def test_plain_text_not_double_escaped(self):
        text = lib.compose_description([
            {"title": "A", "comments": "3 < 5 & 7 > 2"},
        ])
        blocks = lib.split_composed_description(text, ["A"])
        self.assertIn("&lt;", blocks[0])
        rebuilt = lib.compose_description([
            {"title": "A", "comments": blocks[0], "html": True},
        ])
        self.assertIn("3 &lt; 5 &amp; 7 &gt; 2", rebuilt)
        self.assertNotIn("&amp;lt;", rebuilt)

    def test_html_flag_keeps_markup(self):
        text = lib.compose_description([
            {"title": "A", "comments": "<p><b>加粗</b></p>"},
        ])
        blocks = lib.split_composed_description(text, ["A"])
        rebuilt = lib.compose_description([
            {"title": "A", "comments": blocks[0], "html": True},
        ])
        self.assertIn("<b>加粗</b>", rebuilt)

    def test_marker_with_paragraph_attributes(self):
        text = ('<p class="book">【A】</p>简介A'
                '<p class="book">【B】</p>简介B')
        self.assertEqual(
            lib.split_composed_description(text, ["A", "B"]),
            ["简介A", "简介B"])

    def test_isbn_tail_with_paragraph_attributes(self):
        text = ('<p>【A】</p>简介A<p>【B】</p>简介B'
                '<p class="isbn">ISBN：978-7-123-45678-9 / 978-7-123-45679-6</p>')
        blocks = lib.split_composed_description(text, ["A", "B"])
        self.assertEqual(blocks, ["简介A", "简介B"])

    def test_preamble_before_first_title_returns_none(self):
        text = "写在最前面的说明" + lib.compose_description([
            {"title": "A", "comments": "简介A"},
            {"title": "B", "comments": "简介B"},
        ])
        # 前言无处安放：整本回退，不能静默丢掉
        self.assertIsNone(lib.split_composed_description(text, ["A", "B"]))

    def test_duplicate_titles_split_in_order(self):
        text = lib.compose_description([
            {"title": "A", "comments": "第一段"},
            {"title": "A", "comments": "第二段"},
        ])
        self.assertEqual(
            lib.split_composed_description(text, ["A", "A"]),
            ["第一段", "第二段"])


class TestExpandPreviewBooks(unittest.TestCase):
    """preview 默认标题/简介按合集展开（纯函数）。"""

    def test_collection_titles_and_descriptions(self):
        comments = lib.compose_description([
            {"title": "A", "comments": "简介A"},
            {"title": "B", "comments": "简介B"},
            {"title": "C", "comments": "简介C"},
        ])
        books = [
            {"book_id": 1, "title": "ABC合集", "comments": comments,
             "merged": {"books": [{"title": "A"}, {"title": "B"},
                                  {"title": "C"}]}},
            {"book_id": 2, "title": "D", "comments": "简介D"},
        ]
        titles, items, sources, count = lib.expand_preview_books(books)
        self.assertEqual(titles, ["A", "B", "C", "D"])
        self.assertEqual(count, 4)
        self.assertEqual(sources[0]["books"], ["A", "B", "C"])
        rebuilt = lib.compose_description(items)
        # 每个展开卷的简介都必须保留，不能只验首尾
        for title in ("A", "B", "C"):
            self.assertIn("<p>【%s】</p>简介%s" % (title, title), rebuilt)
        self.assertIn("<p>【D】</p>简介D", rebuilt)
        self.assertNotIn("ABC合集", rebuilt)

    def test_unparseable_comments_fallback(self):
        books = [{
            "book_id": 1, "title": "ABC合集", "comments": "已改过的简介",
            "merged": {"books": [{"title": "A"}, {"title": "B"}]},
        }]
        titles, items, _sources, count = lib.expand_preview_books(books)
        self.assertEqual(titles, ["A", "B"])
        self.assertEqual(count, 2)
        self.assertEqual(items[0]["title"], "ABC合集")
        self.assertEqual(items[0]["comments"], "已改过的简介")


class TestNormalizeMergeItems(unittest.TestCase):
    """有序条目 `[{book_id, part}]` 归一化。"""

    def test_valid(self):
        items = lib.normalize_merge_items([
            {"book_id": "1", "part": "b0/"},
            {"book_id": 2},
            {"book_id": 3, "part": ""},
        ])
        self.assertEqual(items, [
            {"book_id": 1, "part": "b0/"},
            {"book_id": 2, "part": None},
            {"book_id": 3, "part": None},
        ])

    def test_same_book_multiple_parts_ok(self):
        items = lib.normalize_merge_items([
            {"book_id": 1, "part": "b1/"},
            {"book_id": 1, "part": "b0/"},
        ])
        self.assertEqual([it["part"] for it in items], ["b1/", "b0/"])

    def test_nested_prefix_ok(self):
        items = lib.normalize_merge_items([
            {"book_id": 1, "part": "b0/b1/"},
            {"book_id": 2},
        ])
        self.assertEqual(items[0]["part"], "b0/b1/")

    def test_part_case_normalized(self):
        # 旧产物的前缀可能是大写，归一化后统一小写（匹配全链路大小写不敏感）
        items = lib.normalize_merge_items([
            {"book_id": 1, "part": "B0/B1/"},
            {"book_id": 2},
        ])
        self.assertEqual(items[0]["part"], "b0/b1/")

    def test_preview_cap(self):
        items = [{"book_id": i} for i in range(lib.MERGE_MAX_BOOKS + 1)]
        with self.assertRaises(ValueError):
            lib.normalize_merge_items(items)
        self.assertEqual(
            len(lib.normalize_merge_items(
                items, max_books=lib.MERGE_PREVIEW_MAX_ITEMS)),
            lib.MERGE_MAX_BOOKS + 1)

    def test_invalid_part(self):
        for part in ("../b0/", "/b0/", "b0\\", "b0", "x0/", "b0//",
                     "b0/../b1/", 123):
            with self.assertRaises(ValueError, msg=part):
                lib.normalize_merge_items([
                    {"book_id": 1, "part": part},
                    {"book_id": 2},
                ])

    def test_duplicate_part(self):
        with self.assertRaises(ValueError):
            lib.normalize_merge_items([
                {"book_id": 1, "part": "b0/"},
                {"book_id": 1, "part": "b0/"},
            ])

    def test_mixed_whole_and_part(self):
        with self.assertRaises(ValueError):
            lib.normalize_merge_items([
                {"book_id": 1, "part": "b0/"},
                {"book_id": 1, "part": None},
            ])

    def test_length_and_type(self):
        with self.assertRaises(ValueError):
            lib.normalize_merge_items([{"book_id": 1}])
        with self.assertRaises(ValueError):
            lib.normalize_merge_items("not-a-list")
        with self.assertRaises(ValueError):
            lib.normalize_merge_items([{"book_id": "x"}, {"book_id": 2}])


class TestPartSelection(unittest.TestCase):
    """按显式 part 顺序/子集合并。"""

    def setUp(self):
        self.books = {}
        for title in ("A", "B", "C", "D"):
            self.books[title] = _make_min_epub(
                title=title, n_docs=2, mark=title)
        self.coll = lib.merge_epubs(
            [{"data": self.books[t], "title": t} for t in ("A", "B", "C")],
            {"title": "ABC合集", "authors": []})

    def _part(self, part):
        return {"data": self.coll, "title": "ABC合集", "part": part}

    def test_part_select_reorder(self):
        out = lib.merge_epubs(
            [self._part("b2/"), self._part("b0/"), self._part("b1/")],
            {"title": "合集", "authors": []})
        info = lib.analyze_epub(out)
        self.assertEqual([b["title"] for b in info["merged"]["books"]],
                         ["C", "A", "B"])
        entries = _zip_entries(out)
        for idx, title in enumerate(("C", "A", "B")):
            self.assertIn("mark-%s" % title,
                          entries["b%d/OEBPS/style.css" % idx].decode("utf-8"))
            self.assertIn("<h1>%s</h1>" % title,
                          entries["b%d_divider.xhtml" % idx].decode("utf-8"))
            self.assertIn("<p>第1章正文%s</p>" % title,
                          entries["b%d/OEBPS/ch1.xhtml" % idx].decode("utf-8"))
        self.assertEqual(lib.validate_output(out), [])

    def test_part_select_interleave(self):
        out = lib.merge_epubs(
            [self._part("b1/"), {"data": self.books["D"], "title": "D"},
             self._part("b2/")],
            {"title": "合集", "authors": []})
        self.assertEqual(
            [b["title"] for b in lib.analyze_epub(out)["merged"]["books"]],
            ["B", "D", "C"])
        self.assertEqual(lib.validate_output(out), [])

    def test_part_select_subset(self):
        out = lib.merge_epubs(
            [self._part("b0/"), self._part("b2/")],
            {"title": "合集", "authors": []})
        info = lib.analyze_epub(out)
        self.assertEqual([b["title"] for b in info["merged"]["books"]],
                         ["A", "C"])
        self.assertEqual([b["prefix"] for b in info["merged"]["books"]],
                         ["b0/", "b1/"])
        self.assertEqual(lib.validate_output(out), [])

    def test_part_prefix_not_found_raises(self):
        with self.assertRaises(ValueError):
            lib.merge_epubs(
                [self._part("b9/"), {"data": self.books["D"], "title": "D"}],
                {"title": "合集", "authors": []})

    def test_part_on_normal_book_raises(self):
        with self.assertRaises(ValueError):
            lib.merge_epubs(
                [{"data": self.books["D"], "title": "D", "part": "b0/"},
                 {"data": self.books["A"], "title": "A"}],
                {"title": "合集", "authors": []})

    def test_whole_and_part_same_source_rejected(self):
        # lib 直接调用也不得把同一源既整本又按子书重复出卷
        with self.assertRaises(ValueError):
            lib.merge_epubs(
                [{"data": self.coll, "title": "ABC合集"},
                 self._part("b0/"),
                 {"data": self.books["D"], "title": "D"}],
                {"title": "合集", "authors": []})

    def test_nested_part_prefix(self):
        ab = lib.merge_epubs(
            [{"data": self.books["A"], "title": "A"},
             {"data": self.books["B"], "title": "B"}],
            {"title": "AB合集", "authors": []})
        nested = lib.merge_epubs(
            [{"data": ab, "title": "AB合集"},
             {"data": self.books["C"], "title": "C"}],
            {"title": "嵌套合集", "authors": []},
            {"expand_merged": False})
        info = lib.analyze_epub(nested)["merged"]
        self.assertEqual([b["prefix"] for b in info["books"]],
                         ["b0/b0/", "b0/b1/", "b1/"])
        out = lib.merge_epubs(
            [{"data": nested, "title": "嵌套合集", "part": "b0/b1/"},
             {"data": nested, "title": "嵌套合集", "part": "b0/b0/"}],
            {"title": "合集", "authors": []})
        self.assertEqual(
            [b["title"] for b in lib.analyze_epub(out)["merged"]["books"]],
            ["B", "A"])
        entries = _zip_entries(out)
        self.assertIn("mark-B", entries["b0/OEBPS/style.css"].decode("utf-8"))
        self.assertIn("mark-A", entries["b1/OEBPS/style.css"].decode("utf-8"))
        self.assertEqual(lib.validate_output(out), [])

    def test_part_source_size_counted_once(self):
        unique = len(self.coll) + len(self.books["D"])
        doubled = len(self.coll) * 2 + len(self.books["D"])
        old = lib.MERGE_MAX_INPUT_TOTAL
        try:
            lib.MERGE_MAX_INPUT_TOTAL = (unique + doubled) // 2
            out = lib.merge_epubs(
                [self._part("b0/"), self._part("b1/"),
                 {"data": self.books["D"], "title": "D"}],
                {"title": "合集", "authors": []})
            self.assertEqual(
                [b["title"] for b in lib.analyze_epub(out)["merged"]["books"]],
                ["A", "B", "D"])
            lib.MERGE_MAX_INPUT_TOTAL = unique - 1
            with self.assertRaises(ValueError):
                lib.merge_epubs(
                    [self._part("b0/"), self._part("b1/"),
                     {"data": self.books["D"], "title": "D"}],
                    {"title": "合集", "authors": []})
        finally:
            lib.MERGE_MAX_INPUT_TOTAL = old

    def test_part_adjacent_jobs_coalesced(self):
        real = lib._ZipSource
        opens = []

        class CountingSource(real):
            def __init__(self, source, *args, **kwargs):
                opens.append(source)
                super().__init__(source, *args, **kwargs)

        lib._ZipSource = CountingSource
        try:
            lib.merge_epubs(
                [self._part("b0/"), self._part("b1/"),
                 {"data": self.books["D"], "title": "D"}],
                {"title": "合集", "authors": []})
        finally:
            lib._ZipSource = real
        # 识别一次（单次调用内缓存）+ 相邻 part 合并后只打开一次
        self.assertEqual(sum(1 for s in opens if s is self.coll), 2)

    def test_part_progress_and_cancel(self):
        import threading
        seen = []
        lib.merge_epubs(
            [self._part("b2/"), self._part("b0/"),
             {"data": self.books["D"], "title": "D"}],
            {"title": "合集", "authors": []},
            {"progress_cb": lambda idx, total: seen.append((idx, total))})
        self.assertEqual(seen, [(1, 3), (2, 3), (3, 3)])

        cancel = threading.Event()

        def _progress(idx, _total):
            if idx == 2:
                cancel.set()

        with self.assertRaises(lib.MergeCancelled):
            lib.merge_epubs(
                [self._part("b2/"), self._part("b0/"),
                 {"data": self.books["D"], "title": "D"}],
                {"title": "合集", "authors": []},
                {"progress_cb": _progress, "cancel_event": cancel})

    def test_part_output_marker(self):
        out = lib.merge_epubs(
            [self._part("b2/"), self._part("b0/"), self._part("b1/")],
            {"title": "合集", "authors": []})
        marker = lib.parse_merge_marker(
            _zip_entries(out)["content.opf"].decode("utf-8"))
        self.assertEqual([b["title"] for b in marker["books"]],
                         ["C", "A", "B"])
        self.assertEqual([b["prefix"] for b in marker["books"]],
                         ["b0/", "b1/", "b2/"])


class TestBuildItemsPreview(unittest.TestCase):
    """preview_items 的纯函数部分：按平铺顺序生成默认值/部分保留。"""

    def _books(self):
        comments = lib.compose_description([
            {"title": "A", "comments": "简介A"},
            {"title": "B", "comments": "简介B"},
            {"title": "C", "comments": "简介C"},
        ])
        return [
            {
                "book_id": 1, "title": "ABC合集", "comments": comments,
                "spine_count": 9, "warnings": [],
                "spine_files": [
                    "b0_divider.xhtml", "b0/OEBPS/ch1.xhtml",
                    "b0/OEBPS/ch2.xhtml", "b1_divider.xhtml",
                    "b1/OEBPS/ch1.xhtml", "b1/OEBPS/ch2.xhtml",
                    "b2_divider.xhtml", "b2/OEBPS/ch1.xhtml",
                    "b2/OEBPS/ch2.xhtml",
                ],
                "merged": {"books": [
                    {"title": "A", "prefix": "b0/"},
                    {"title": "B", "prefix": "b1/"},
                    {"title": "C", "prefix": "b2/"},
                ]},
            },
            {"book_id": 2, "title": "D", "comments": "简介D",
             "spine_count": 2, "warnings": []},
        ]

    def test_defaults_order(self):
        built = lib.build_items_preview(self._books(), [
            {"book_id": 1, "part": "b2/"},
            {"book_id": 2, "part": None},
            {"book_id": 1, "part": "b0/"},
        ])
        self.assertEqual(built["titles"], ["C", "D", "A"])
        self.assertEqual(
            [d["title"] for d in built["description_items"]],
            ["C", "D", "A"])
        self.assertEqual(built["expanded_count"], 3)
        self.assertIn("简介C", built["items"][0]["comments"])
        self.assertIn("简介A", built["items"][2]["comments"])
        self.assertEqual(built["items"][0]["spine_count"], 3)
        rebuilt = lib.compose_description(built["description_items"])
        self.assertIn("<p>【C】</p>", rebuilt)
        self.assertIn("简介C", rebuilt)

    def test_partial_sources(self):
        built = lib.build_items_preview(self._books(), [
            {"book_id": 1, "part": "b0/"},
            {"book_id": 1, "part": "b2/"},
        ])
        self.assertEqual(len(built["partial_sources"]), 1)
        self.assertEqual(built["partial_sources"][0]["selected"], 2)
        self.assertEqual(built["partial_sources"][0]["total"], 3)
        self.assertTrue(built["merged_sources"][0]["partial"])
        self.assertEqual(built["expanded_count"], 2)

    def test_whole_collection_counts_all(self):
        built = lib.build_items_preview(self._books(), [
            {"book_id": 1, "part": None},
            {"book_id": 2, "part": None},
        ])
        self.assertEqual(built["expanded_count"], 4)
        self.assertEqual(built["partial_sources"], [])
        # 整本合集在 items 视图里是 1 条（标题取合集自身），
        # 自动展开后前端会用 part 条目重算默认值
        self.assertEqual(built["titles"], ["ABC合集", "D"])

    def test_stale_part_error(self):
        built = lib.build_items_preview(self._books(), [
            {"book_id": 1, "part": "b9/"},
            {"book_id": 2, "part": None},
        ])
        self.assertTrue(built["items"][0]["error"])
        self.assertEqual(built["expanded_count"], 1)
        self.assertEqual(built["titles"], ["D"])

    def test_stale_part_not_counted_partial(self):
        built = lib.build_items_preview(self._books(), [
            {"book_id": 1, "part": "b0/"},
            {"book_id": 1, "part": "b1/"},
            {"book_id": 1, "part": "b9/"},
            {"book_id": 2, "part": None},
        ])
        self.assertEqual(len(built["partial_sources"]), 1)
        self.assertEqual(built["partial_sources"][0]["selected"], 2)
        self.assertEqual(built["partial_sources"][0]["total"], 3)

    def test_failed_source_omitted(self):
        # 源书解析失败（不在 books 里）：不产出子项，books 侧负责报错
        built = lib.build_items_preview(
            [self._books()[1]],
            [{"book_id": 1, "part": "b0/"}, {"book_id": 2, "part": None}])
        self.assertEqual(len(built["items"]), 1)
        self.assertEqual(built["titles"], ["D"])

    def test_unsplittable_comments_part_empty(self):
        books = self._books()
        books[0]["comments"] = "已改过的简介（无法按【书名】拆分）"
        built = lib.build_items_preview(books, [
            {"book_id": 1, "part": "b0/"},
            {"book_id": 2, "part": None},
        ])
        self.assertEqual(built["items"][0]["comments"], "")
        rebuilt = lib.compose_description(built["description_items"])
        self.assertIn("<p>【A】</p>暂无简介", rebuilt)


class TestPartialMergedGuard(unittest.TestCase):
    """delete_source 守卫：部分保留的合集。"""

    MERGED = {1: {"books": [
        {"title": "A", "prefix": "b0/"},
        {"title": "B", "prefix": "b1/"},
    ]}}

    def test_partial(self):
        self.assertEqual(lib.partial_merged_book_ids(
            self.MERGED, [{"book_id": 1, "part": "b0/"}]), [1])

    def test_all_parts_in_any_order(self):
        self.assertEqual(lib.partial_merged_book_ids(self.MERGED, [
            {"book_id": 1, "part": "b1/"},
            {"book_id": 1, "part": "b0/"},
        ]), [])

    def test_whole_item(self):
        self.assertEqual(lib.partial_merged_book_ids(
            self.MERGED, [{"book_id": 1, "part": None}]), [])

    def test_unselected_source_ignored(self):
        self.assertEqual(lib.partial_merged_book_ids(
            self.MERGED, [{"book_id": 2, "part": None}]), [])

    def test_stale_prefix_not_counted(self):
        self.assertEqual(lib.partial_merged_book_ids(self.MERGED, [
            {"book_id": 1, "part": "b0/"},
            {"book_id": 1, "part": "b9/"},
        ]), [1])

    def test_stale_before_valid_not_duplicated(self):
        # 失效前缀在前时，同一本书不能重复出现在返回列表里
        self.assertEqual(lib.partial_merged_book_ids(self.MERGED, [
            {"book_id": 1, "part": "b9/"},
            {"book_id": 1, "part": "b0/"},
        ]), [1])


if __name__ == "__main__":
    unittest.main()
