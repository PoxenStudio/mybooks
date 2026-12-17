# -*- coding: utf-8 -*-
"""calibre.ebooks.oeb.parse_utils：_html4_parse（lxml.html 容错解析）。

真值：calibre 7.6 返回 lxml 元素（不是 BeautifulSoup 文档对象）。调用方
webserver/handlers/opds.py:235-237 在 XML 重解析失败时把它直接放进 Atom
feed（`E.content(extra, type="xhtml")`），必须是可 append/可序列化的 lxml 元素。

有意偏离真值（避免 opds 调用方中断）：
- 空/纯空白输入：真 7.6 抛 `lxml.etree.ParserError: Document is empty`；
  这里返回空 `<div>` 保持 append 语义；
- 保留输入里的 xmlns 属性（HTML 解析器按普通属性原样保留，不剥离）；
- bytes 编码：支持 BOM、HTML `<meta charset=...>` / `http-equiv`
  Content-Type charset 声明与 XML `<?xml ... encoding=...?>` 声明
  （meta 解析跳过注释与属性值里的伪 charset，识别后显式按声明编码
  decode 成 str 再解析）；无任何声明时回退 UTF-8/replace 解码后再解析
  （lxml 的 HTML 解析器对无声明 bytes 默认按 Latin-1 处理，会把
  opds.py 传入的 `etree.tostring(..., encoding="utf-8")` 中文变乱码）。
"""
import codecs
import re

import lxml.etree
import lxml.html

_BOM_ENCODINGS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
_XML_ENCODING_RE = re.compile(
    br'^\s*<\?xml\s+[^>]*?\bencoding\s*=\s*["\']([A-Za-z0-9._:-]+)["\']',
    re.IGNORECASE)
_XML_DECL_RE = re.compile(r"^\s*<\?xml\s+[^>]*?\?>", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(br"<!--.*?-->", re.DOTALL)
_META_TAG_RE = re.compile(
    br"""<meta(?=[\s/>])(?:[^>"']|"[^"]*"|'[^']*')*>""", re.IGNORECASE)
_META_ATTR_RE = re.compile(
    br"""([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*"""
    br"""(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_META_CONTENT_CHARSET_RE = re.compile(
    br"""charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.IGNORECASE)


def _strip_xml_declaration(text):
    return _XML_DECL_RE.sub("", text, count=1)


def _parse_meta_attrs(tag):
    attrs = {}
    for match in _META_ATTR_RE.finditer(tag):
        name = match.group(1).lower()
        value = match.group(2)
        if value is None:
            value = match.group(3)
        if value is None:
            value = match.group(4) or b""
        attrs.setdefault(name, value)
    return attrs


def _detect_meta_charset(raw):
    """提取真正的 HTML meta charset 声明（跳过注释与属性值里的伪声明）。"""
    without_comments = _HTML_COMMENT_RE.sub(b"", raw)
    for match in _META_TAG_RE.finditer(without_comments):
        attrs = _parse_meta_attrs(match.group(0))
        value = attrs.get(b"charset")
        if value is not None:
            encoding = value.strip()
        else:
            http_equiv = attrs.get(b"http-equiv", b"").strip().lower()
            content = attrs.get(b"content", b"")
            if http_equiv != b"content-type" or not content:
                continue
            content_match = _META_CONTENT_CHARSET_RE.search(content)
            if content_match is None:
                continue
            encoding = content_match.group(1)
        encoding = encoding.decode("ascii", "ignore").strip()
        if encoding:
            return encoding
    return None


def _bytes_to_parse_input(raw):
    """返回交给 lxml 的输入：按 BOM/XML 声明/meta charset，默认 UTF-8。"""
    for bom, encoding in _BOM_ENCODINGS:
        if raw.startswith(bom):
            body = raw[len(bom):]
            if not body.strip():
                return ""
            try:
                return body.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                return body.decode("utf-8", "replace")
    match = _XML_ENCODING_RE.match(raw)
    if match is not None:
        encoding = match.group(1).decode("ascii")
        try:
            # XML 声明按声明编码解码成 str；lxml 拒收带 encoding 声明的
            # Unicode 串，已解码后声明不再适用，去掉声明再解析。
            return _strip_xml_declaration(raw.decode(encoding))
        except (LookupError, UnicodeDecodeError):
            pass
    encoding = _detect_meta_charset(raw)
    if encoding is not None:
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            pass
    return raw.decode("utf-8", "replace")


def _html4_parse(data_or_string):
    raw = data_or_string
    if isinstance(raw, bytes):
        if not raw.strip():
            return lxml.html.fromstring("<div></div>")
        raw = _bytes_to_parse_input(raw)
    elif not raw or not raw.strip():
        # lxml 对空文档抛 ParserError；给调用方一个空的 <div> 保持 append 语义。
        return lxml.html.fromstring("<div></div>")
    try:
        return lxml.html.fromstring(raw)
    except ValueError:
        # lxml 拒收带 encoding 声明的 Unicode 串；str 本身已是解码后的
        # Unicode，声明不再适用，去掉声明后按当前文本解析。
        if isinstance(raw, str):
            stripped = _strip_xml_declaration(raw)
            if stripped != raw:
                try:
                    return lxml.html.fromstring(stripped)
                except (lxml.etree.ParserError, ValueError):
                    pass
        return lxml.html.fromstring("<div></div>")
    except lxml.etree.ParserError:
        # 极端畸形输入同样退回空 <div>：真 7.6 在这里抛 ParserError，
        # opds 的 E.content 需要的是可 append 的元素。
        return lxml.html.fromstring("<div></div>")
