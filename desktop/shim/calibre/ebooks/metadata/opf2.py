# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.opf2：metadata_to_opf（干净房重写，OPF 2.0）。

对照 7.6 真值（opf2.py:1620 metadata_to_opf）：
- 返回**完整 package 文档**（metadata + guide），bytes；`as_string=False` 时返回元素；
- application_id / uuid / languages / book_producer 缺失时补默认值（真值会回写 mi）；
- creator 的 opf:file-as 取 mi.author_sort（calibre Metadata 默认 "Unknown"）；
- 标识符 scheme 大写；series/rating/timestamp/title_sort/user_categories 用
  calibre:* meta；user_metadata 逐列写 calibre:user_metadata:<#label> JSON；
- mi.cover 存在时 guide 里写 <reference type="cover" href="..."/>。

mybooks 消费点：handlers/static_files.py 的 /get/opf 导出（application/oebps-
package+xml）。不追求与 calibre 的 pretty-print 逐字节一致，元素集合/语义对齐。
"""
import datetime
import json
import uuid
from xml.sax.saxutils import escape as _text_escape

_OPF_NS = "http://www.idpf.org/2007/opf"
_DC_NS = "http://purl.org/dc/elements/1.1/"


def _esc_attr(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _iso(value):
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return str(value)


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def metadata_to_opf(mi, as_string=True, default_lang=None, stream=None):
    """Metadata → OPF 2.0 package 文档（bytes / XML 元素）。"""
    application_id = getattr(mi, "application_id", None)
    if not application_id:
        application_id = str(uuid.uuid4())
        try:
            mi.application_id = application_id
        except Exception:
            pass
    book_uuid = getattr(mi, "uuid", None)
    if not book_uuid:
        book_uuid = str(uuid.uuid4())
        try:
            mi.uuid = book_uuid
        except Exception:
            pass
    producer = getattr(mi, "book_producer", None) or \
        "mybooks-desktop (calibre shim)"
    try:
        mi.book_producer = producer
    except Exception:
        pass

    languages = list(getattr(mi, "languages", None) or [])
    if not languages:
        languages = [default_lang or _default_lang()]
        try:
            mi.languages = languages
        except Exception:
            pass

    lines = []

    def text_el(tag, value, attrs=None):
        a = "".join(' %s="%s"' % (k, _esc_attr(v))
                    for k, v in (attrs or {}).items())
        lines.append("        <%s%s>%s</%s>" % (
            tag, a, _text_escape(str(value)), tag))

    def meta(name, content):
        lines.append('        <meta name="calibre:%s" content="%s"/>'
                     % (name, _esc_attr(content)))

    text_el("dc:title", getattr(mi, "title", None) or "Unknown")
    author_sort = getattr(mi, "author_sort", None) or "Unknown"
    for author in (getattr(mi, "authors", None) or []):
        text_el("dc:creator", author,
                {"opf:file-as": author_sort, "opf:role": "aut"})
    text_el("dc:contributor", producer,
            {"opf:file-as": "calibre", "opf:role": "bkp"})

    pubdate = getattr(mi, "pubdate", None)
    if isinstance(pubdate, datetime.datetime):
        text_el("dc:date", _iso(pubdate))
    category = getattr(mi, "category", None)
    if category:
        text_el("dc:type", category)
    comments = getattr(mi, "comments", None)
    if comments:
        text_el("dc:description", comments)
    publisher = getattr(mi, "publisher", None)
    if publisher:
        text_el("dc:publisher", publisher)
    identifiers = getattr(mi, "get_identifiers", None)
    identifiers = identifiers() if callable(identifiers) else \
        (getattr(mi, "identifiers", None) or {})
    for key, val in identifiers.items():
        text_el("dc:identifier", val, {"opf:scheme": str(key).upper()})
    rights = getattr(mi, "rights", None)
    if rights:
        text_el("dc:rights", rights)
    for lang in languages:
        if lang and str(lang).lower() != "und":
            text_el("dc:language", lang)
    for tag in (getattr(mi, "tags", None) or []):
        text_el("dc:subject", tag)

    link_maps = getattr(mi, "link_maps", None)
    if link_maps:
        meta("link_maps", _json(link_maps))
    series = getattr(mi, "series", None)
    if series:
        meta("series", series)
    series_index = getattr(mi, "series_index", None)
    if series_index is not None:
        fmt_sidx = getattr(mi, "format_series_index", None)
        value = fmt_sidx() if callable(fmt_sidx) else series_index
        meta("series_index", value)
    rating = getattr(mi, "rating", None)
    if rating is not None:
        meta("rating", rating)
    timestamp = getattr(mi, "timestamp", None)
    if isinstance(timestamp, datetime.datetime):
        meta("timestamp", _iso(timestamp))
    publication_type = getattr(mi, "publication_type", None)
    if publication_type:
        meta("publication_type", publication_type)
    title_sort = getattr(mi, "title_sort", None)
    if title_sort:
        meta("title_sort", title_sort)
    user_categories = getattr(mi, "user_categories", None)
    if user_categories:
        meta("user_categories", _json(user_categories))

    get_all = getattr(mi, "get_all_user_metadata", None)
    user_metadata = get_all(False) if callable(get_all) else \
        (getattr(mi, "user_metadata", None) or {})
    for name, fm in user_metadata.items():
        lines.append('        <meta name="calibre:user_metadata:%s" '
                     'content="%s"/>' % (_esc_attr(name), _esc_attr(_json(fm))))
    for annotation in (getattr(mi, "all_annotations", None) or []):
        lines.append('        <meta name="calibre:annotation" content="%s"/>'
                     % _esc_attr(_json(annotation)))

    cover = getattr(mi, "cover", None)
    guide = "    <guide/>"
    if cover:
        guide = ("    <guide>\n"
                 '        <reference type="cover" title="Cover" href="%s"/>\n'
                 "    </guide>" % _esc_attr(cover))

    xml = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package xmlns="%s" unique-identifier="uuid_id" version="2.0">\n'
        '    <metadata xmlns:dc="%s" xmlns:opf="%s">\n'
        '        <dc:identifier opf:scheme="calibre" '
        'id="calibre_id">%s</dc:identifier>\n'
        '        <dc:identifier opf:scheme="uuid" '
        'id="uuid_id">%s</dc:identifier>\n'
        "%s\n"
        "    </metadata>\n"
        "%s\n"
        "</package>\n"
    ) % (_OPF_NS, _DC_NS, _OPF_NS,
         _text_escape(str(application_id)), _text_escape(str(book_uuid)),
         "\n".join(lines), guide)
    data = xml.encode("utf-8")

    if stream is not None:
        stream.write(data)
        return stream
    if as_string:
        return data
    try:
        from lxml import etree

        return etree.fromstring(data)
    except Exception:
        import xml.etree.ElementTree as ET

        return ET.fromstring(data)


def _default_lang():
    try:
        from ..utils.localization import get_lang

        return (get_lang() or "en").replace("_", "-").partition("-")[0]
    except Exception:
        return "en"
