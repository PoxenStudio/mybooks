# -*- coding: utf-8 -*-
"""calibre.library.comments：comments_to_html（clean-room：纯文本/半结构化 → HTML）。

真值口径（7.6 实测）：
- 空输入 → '<p></p>'；
- 已含 HTML 标签 → 原样透传；
- 纯文本：空行分段，每段 '<p class="description">…</p>'，单换行 '<br />'，
  & 与 < 做 XML 转义。
"""
import html
import re

_TAG_RE = re.compile(r"<\s*[a-zA][^>]*>")


def comments_to_html(comments, orig=None):
    if not comments:
        return "<p></p>"
    c = str(comments)
    if _TAG_RE.search(c):
        return c  # 已含 HTML 标签：按真行为原样透传
    parts = re.split(r"\n\s*\n", c.strip())
    out = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        body = html.escape(part, quote=False).replace("\n", "<br />")
        out.append('<p class="description">%s</p>' % body)
    return "\n".join(out) if out else "<p></p>"
