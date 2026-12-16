#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Calibre 自定义列 #mybooks_flag 的位标记读写。

每位代表一种 MyBooks 书籍状态，当前第 0 位表示已有 AI 解析结果。
读写均走 calibre Cache 的 field_for / set_field，调用方负责线程池调度。
"""

import logging

from webserver.constants import CALIBRE_COLUMN_MYBOOKS_FLAG

FLAG_AI_ANALYZED = 1 << 0


def parse_flags(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def has_flag_value(value, bit):
    return bool(parse_flags(value) & bit)


def is_ai_analyzed_value(value):
    return has_flag_value(value, FLAG_AI_ANALYZED)


def _current(cache, book_id):
    return parse_flags(cache.field_for(CALIBRE_COLUMN_MYBOOKS_FLAG, book_id))


def has_flag(cache, book_id, bit):
    try:
        return has_flag_value(cache.field_for(CALIBRE_COLUMN_MYBOOKS_FLAG, book_id), bit)
    except Exception as e:
        logging.warning("[MyBooksFlag] read failed book=%s: %s", book_id, e)
        return False


def set_flag(cache, book_id, bit, enabled=True):
    try:
        current = _current(cache, book_id)
        value = current | bit if enabled else current & ~bit
        if value != current:
            cache.set_field(CALIBRE_COLUMN_MYBOOKS_FLAG, {book_id: value})
        return True
    except Exception as e:
        logging.warning("[MyBooksFlag] write failed book=%s: %s", book_id, e)
        return False


def is_ai_analyzed(cache, book_id):
    return has_flag(cache, book_id, FLAG_AI_ANALYZED)


def set_ai_analyzed(cache, book_id, enabled=True):
    return set_flag(cache, book_id, FLAG_AI_ANALYZED, enabled)
