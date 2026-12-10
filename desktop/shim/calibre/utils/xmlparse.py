# -*- coding: utf-8 -*-
"""prepare_string_for_xml：& < > 与非法控制字符转义（按 XML 属性/文本语义）。"""
import re

_CTRL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def prepare_string_for_xml(s, attribute=False):
    s = _CTRL.sub("", s or "")
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if attribute:
        s = s.replace('"', "&quot;")
    return s
