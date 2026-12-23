#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书籍简介（Calibre comments）HTML 白名单清洗。

简介是富文本 HTML，前后端共用一个安全边界：写入（编辑/上传/刮削）和读取输出
都经同一白名单清洗。只保留基础排版标签，剔除脚本、样式、嵌入、表单、图片等
危险标签及全部属性；链接只允许 http/https，并强制附加 rel 防钓鱼/防 opener。

实现使用标准库流式 HTMLParser + 显式栈迭代清洗/序列化（不构建 DOM，也不做
unroll/unwrap 操作），对输入长度、标签数量、嵌套深度均设上限，避免超深嵌套或
超大输入造成 O(n²)/内存放大。清洗失败（解析异常/内存不足）时退化为整段 HTML
转义的纯文本。
"""

import html
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

# 保留的基础排版标签（小写）
ALLOWED_TAGS = frozenset((
    "p", "br", "div", "span",
    "strong", "b", "em", "i", "u", "s", "strike", "del", "ins",
    "sub", "sup", "small", "mark",
    "blockquote", "q", "cite",
    "ul", "ol", "li", "dl", "dt", "dd",
    "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption",
    "a", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "pre", "code", "kbd", "samp", "var",
))
# 允许白名单内的空元素：只输出起始标签（序列化为 <br/> / <hr/>），不压栈
_VOID_TAGS = frozenset(("br", "hr"))
# 危险标签里的空元素（无闭合标签）：只删除标签本身，不进入丢弃内容状态
_VOID_DROP_TAGS = frozenset((
    "area", "base", "embed", "img", "input", "link", "meta", "param", "source", "track", "wbr",
))

# 危险/非内容标签：整个节点连同内容一起删除
DROP_TAGS = frozenset((
    "script", "style", "iframe", "object", "embed", "applet",
    "svg", "math", "img", "picture", "source", "track",
    "form", "input", "button", "select", "option", "optgroup", "textarea", "label", "fieldset",
    "template", "slot", "portal",
    "link", "meta", "base", "frame", "frameset", "noframes", "noscript",
    "audio", "video", "canvas", "map", "area", "marquee",
    "title", "head", "html", "body",
))

_SAFE_LINK_SCHEMES = frozenset(("http", "https"))
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
# 嵌套深度上限：超过后展开包装标签（保留文字），DOM 深度因此有界。
MAX_NESTING_DEPTH = 200
# 单条简介原始 HTML 长度上限：超出部分直接截断后再清洗，避免超大输入消耗过多 CPU/内存。
MAX_INPUT_LENGTH = 512 * 1024
# 单条简介处理的标签数量上限：超过后停止解析并闭合已输出标签，避免海量标签拖垮清洗。
MAX_TAG_COUNT = 50000


class _SanitizerLimitReached(Exception):
    """达到标签数量上限：中止继续解析，按已输出内容安全收尾。"""


def _safe_href(href):
    """只接受无控制字符、带主机名的 http/https 绝对地址。"""
    if not isinstance(href, str):
        return None
    value = href.strip()
    if not value or _CONTROL_CHARS_RE.search(value):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme.lower() not in _SAFE_LINK_SCHEMES or not parsed.netloc:
        return None
    return value


class _BookCommentsSanitizer(HTMLParser):
    """流式白名单清洗器：O(n) 时间、O(depth) 额外栈空间（标签数有上限）。

    HTMLParser 在 convert_charrefs=True 下把字符实体解码进数据回调，输出时统一
    HTML 转义，因此已有实体不会被重复转义，裸 ``&``/``<`` 仍会被转义。
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._out = []
        self._open_stack = []      # [(name, emitted)]
        self._open_positions = {}  # name -> 栈内下标列表（O(1) 找最近同名开标签）
        self._drop_stack = []      # 正在丢弃内容的危险标签栈
        self._emit_depth = 0       # 已输出（保留）标签的嵌套深度
        self._tag_count = 0

    # 供外部读取/收尾 -----------------------------------------------------
    @property
    def output(self):
        return "".join(self._out)

    def close_open_tags(self):
        """在 EOF/达到上限时闭合所有已输出标签（丢弃未闭合的危险标签）。"""
        self._drop_stack = []
        while self._open_stack:
            name, emitted = self._open_stack.pop()
            positions = self._open_positions.get(name)
            if positions:
                positions.pop()
            if emitted:
                self._emit_depth = max(0, self._emit_depth - 1)
                self._out.append("</%s>" % name)

    # HTMLParser 回调 -----------------------------------------------------
    def handle_starttag(self, tag, attrs):
        name = (tag or "").lower()
        if not name:
            return
        self._tag_count += 1
        if self._tag_count > MAX_TAG_COUNT:
            raise _SanitizerLimitReached()
        if self._drop_stack:
            # 危险标签内部：只跟踪嵌套的同类危险标签，用于判断何时退出丢弃状态
            if name in DROP_TAGS and name not in _VOID_DROP_TAGS:
                self._drop_stack.append(name)
            return
        if name in DROP_TAGS:
            if name not in _VOID_DROP_TAGS:
                self._drop_stack.append(name)
            return

        emit = name in ALLOWED_TAGS and self._emit_depth < MAX_NESTING_DEPTH
        if emit and name in _VOID_TAGS:
            self._out.append("<%s/>" % name)
            return
        if emit:
            if name == "a":
                href = _safe_href(dict(attrs).get("href"))
                if href:
                    self._out.append(
                        '<a href="%s" rel="noopener noreferrer nofollow">'
                        % html.escape(href, quote=True)
                    )
                else:
                    self._out.append("<a>")
            else:
                self._out.append("<%s>" % name)
            self._emit_depth += 1
        index = len(self._open_stack)
        self._open_stack.append((name, emit))
        self._open_positions.setdefault(name, []).append(index)

    def handle_endtag(self, tag):
        name = (tag or "").lower()
        if not name:
            return
        if self._drop_stack:
            if name == self._drop_stack[-1]:
                self._drop_stack.pop()
            elif name in self._drop_stack:
                # 容错：隐式闭合中间未闭合的危险标签
                while self._drop_stack and self._drop_stack[-1] != name:
                    self._drop_stack.pop()
                if self._drop_stack:
                    self._drop_stack.pop()
            return
        positions = self._open_positions.get(name)
        if not positions:
            return
        # 找到最近同名开标签，把其后的未闭合标签一起闭合
        target_index = positions[-1]
        while len(self._open_stack) > target_index:
            popped_name, emitted = self._open_stack.pop()
            popped_positions = self._open_positions.get(popped_name)
            if popped_positions:
                popped_positions.pop()
            if emitted:
                self._emit_depth = max(0, self._emit_depth - 1)
                self._out.append("</%s>" % popped_name)

    def handle_data(self, data):
        if self._drop_stack or not data:
            return
        self._out.append(html.escape(data, quote=False))

    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass


def sanitize_book_comments(value):
    """按白名单清洗书籍简介 HTML，返回可安全用于 v-html 的字符串。

    - 保留基础排版标签与文本；纯文本/已有实体不会被重复转义。
    - 危险标签（script/style/iframe/svg/math/img/form/template 等）连同内容删除。
    - 移除所有属性（含 on* 事件）；a 仅保留 http/https href 并加固定 rel。
    - 非字符串/None 归一为字符串或空串。
    - 输入长度、标签数、嵌套深度都有上限；清洗失败时退化为整段 HTML 转义的纯文本。
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = str(value)
        except Exception:
            return ""
    if not value.strip():
        return ""
    if len(value) > MAX_INPUT_LENGTH:
        value = value[:MAX_INPUT_LENGTH]
    parser = None
    try:
        parser = _BookCommentsSanitizer()
        parser.feed(value)
        parser.close()
        parser.close_open_tags()
        return parser.output
    except _SanitizerLimitReached:
        if parser is not None:
            try:
                parser.close_open_tags()
                return parser.output
            except Exception:
                pass
        try:
            return html.escape(value, quote=False)
        except Exception:
            return ""
    except Exception as err:  # 解析异常/内存不足等兜底
        logging.warning("sanitize_book_comments failed (%s); fallback to escaped text", err)
        try:
            return html.escape(value, quote=False)
        except Exception:
            return ""
