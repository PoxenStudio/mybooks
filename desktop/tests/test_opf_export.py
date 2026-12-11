# -*- coding: utf-8 -*-
"""metadata_to_opf：完整 OPF2 package（/get/opf 导出面）。"""
import os
import sys
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402
from calibre.ebooks.metadata.opf2 import metadata_to_opf  # noqa: E402

OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"


def _sample():
    mi = Metadata("OPF 标题 <&>", ["作者甲", "作者乙"])
    mi.author_sort = "Zuo Zhe Jia"
    mi.series = "OPF 系列"
    mi.series_index = 2.5
    mi.tags = ["标签一", "标签二"]
    mi.rating = 8
    mi.publisher = "OPF 出版社"
    mi.comments = "<p>简介</p>"
    mi.languages = ["zho"]
    mi.set("isbn", "9780000000002")
    mi.set_user_metadata("#category", {"datatype": "text", "is_multiple": False})
    mi.set("#category", "分类值")
    mi.cover = "cover.jpg"
    return mi


def test_full_package_document():
    data = metadata_to_opf(_sample())
    assert isinstance(data, bytes)
    root = ET.fromstring(data)
    assert root.tag == OPF + "package"
    assert root.get("unique-identifier") == "uuid_id"
    assert root.get("version") == "2.0"
    md = root.find(OPF + "metadata")
    assert md is not None
    assert md.findtext(DC + "title") == "OPF 标题 <&>"
    creators = md.findall(DC + "creator")
    assert [c.text for c in creators] == ["作者甲", "作者乙"]
    assert creators[0].get(OPF + "file-as") == "Zuo Zhe Jia"
    assert md.findtext(DC + "publisher") == "OPF 出版社"
    assert md.findtext(DC + "description") == "<p>简介</p>"
    assert [s.text for s in md.findall(DC + "subject")] == ["标签一", "标签二"]
    assert md.findtext(DC + "language") == "zho"
    identifiers = {i.get(OPF + "scheme"): i.text
                   for i in md.findall(DC + "identifier")}
    assert identifiers["ISBN"] == "9780000000002"
    assert identifiers["uuid"] and identifiers["calibre"]
    metas = {m.get("name"): m.get("content") for m in md.findall(OPF + "meta")}
    assert metas["calibre:series"] == "OPF 系列"
    assert metas["calibre:series_index"] == "2.5"
    assert metas["calibre:rating"] == "8"
    assert "calibre:user_metadata:#category" in metas
    guide = root.find(OPF + "guide")
    ref = guide.find(OPF + "reference")
    assert ref.get("type") == "cover"
    assert ref.get("href") == "cover.jpg"


def test_stream_and_element_forms():
    import io

    buf = io.BytesIO()
    got = metadata_to_opf(_sample(), stream=buf)
    assert got is buf and buf.getvalue().startswith(b"<?xml")

    el = metadata_to_opf(_sample(), as_string=False)
    assert el.tag == OPF + "package"
