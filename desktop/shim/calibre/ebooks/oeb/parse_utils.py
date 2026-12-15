# -*- coding: utf-8 -*-
"""calibre.ebooks.oeb.parse_utils：_html4_parse（lxml.html 容错解析）。

真值：calibre 7.6 返回 lxml 元素（不是 BeautifulSoup 文档对象）。调用方
webserver/handlers/opds.py:235-237 在 XML 重解析失败时把它直接放进 Atom
feed（`E.content(extra, type="xhtml")`），必须是可 append/可序列化的 lxml 元素。

有意偏离真值（避免 opds 调用方中断）：
- 空/纯空白输入：真 7.6 抛 `lxml.etree.ParserError: Document is empty`；
  这里返回空 `<div>` 保持 append 语义；
- 保留输入里的 xmlns 属性（HTML 解析器按普通属性原样保留，不剥离）；
- bytes 直接交给 lxml.html.fromstring（由 lxml 嗅探声明编码，不再按
  UTF-8/replace 解码导致非 UTF-8 内容丢字）；str 保持原逻辑。
"""
import lxml.etree
import lxml.html


def _html4_parse(data_or_string):
    raw = data_or_string
    if isinstance(raw, bytes):
        if not raw.strip():
            return lxml.html.fromstring("<div></div>")
        try:
            # bytes 直接交给 lxml：保留其编码嗅探（meta charset 等声明），
            # 避免 UTF-8/replace 解码把 GBK 等非 UTF-8 文本吃掉。
            return lxml.html.fromstring(raw)
        except (lxml.etree.ParserError, ValueError):
            return lxml.html.fromstring("<div></div>")
    if not raw or not raw.strip():
        # lxml 对空文档抛 ParserError；给调用方一个空的 <div> 保持 append 语义。
        return lxml.html.fromstring("<div></div>")
    try:
        return lxml.html.fromstring(raw)
    except ValueError:
        # 带 encoding 声明的 Unicode 串 lxml 拒收 → 回退到 bytes 解析
        try:
            return lxml.html.fromstring(raw.encode("utf-8"))
        except (lxml.etree.ParserError, ValueError):
            return lxml.html.fromstring("<div></div>")
    except lxml.etree.ParserError:
        # 极端畸形输入同样退回空 <div>：真 7.6 在这里抛 ParserError，
        # opds 的 E.content 需要的是可 append 的元素。
        return lxml.html.fromstring("<div></div>")
