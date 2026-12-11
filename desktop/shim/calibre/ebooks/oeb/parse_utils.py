# -*- coding: utf-8 -*-
"""calibre.ebooks.oeb.parse_utils：_html4_parse（bs4 后端，容错解析）。"""
from bs4 import BeautifulSoup


def _html4_parse(data_or_string):
    raw = data_or_string
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    return BeautifulSoup(raw or "", "html.parser")
