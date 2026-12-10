# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.sources.base：create_log。"""
import logging


def create_log(log_file=None):
    log = logging.getLogger("calibre.metadata.sources")
    if not log.handlers:
        handler = logging.StreamHandler()
        log.addHandler(handler)
        log.setLevel(logging.INFO)
    return log
