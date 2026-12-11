# -*- coding: utf-8 -*-
"""calibre 顶层：mybooks 用到的 guess_type / prepare_string_for_xml / force_unicode。"""
from .utils.mimetype import guess_type
from .utils.xmlparse import prepare_string_for_xml
from . import gui2  # noqa: F401  （from calibre import gui2 的显式绑定）

__version__ = "7.6.0-shim"
__appname__ = "calibre"


def force_unicode(x, errors="replace"):
    """calibre.force_unicode：任意输入 → str（py3 下对齐 calibre 语义）。"""
    if isinstance(x, bytes):
        return x.decode("utf-8", errors)
    if isinstance(x, str):
        return x
    return str(x)
