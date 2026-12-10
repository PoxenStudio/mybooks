# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.sources.covers：download_cover 桥（Phase 2 打磨）。"""
import subprocess


def download_cover(log, title=None, authors=None, identifiers={}, get_best_cover=False,
                   timeout=30, abort=None):
    """真 calibre 返回 (结果列表, 插画)——桌面端 Phase 2 落 Google Books 封面直连。
    现阶段走 fetch-ebook-metadata（不产封面）返回空集兜底。"""
    return [], []
