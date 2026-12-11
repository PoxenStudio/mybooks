# -*- coding: utf-8 -*-
"""DjVu 内嵌元数据直读（backend 进程的 djvu_rs，绕过 frozen calibre 子进程）。

frozen calibre（9.6 / 7.6 portable）没有 djvu_rs，ebook-meta 读 DjVu 内嵌元数据
会失败，mybooks 的扫描版 djvu 因此只能按文件名编目。后端 venv 里有 djvu_rs
（mybooks requirements 钉了 >=0.37,<0.40），这里直接读 `Document.metadata()`
（INFO / XMP / ANTa 由 Rust 库解析）并渲染首页为 JPEG 封面，字段映射语义对齐
mybooks 自带的 djvu_meta 插件（标题/作者/简介/出版社/年份/关键词/ISBN/丛书/
语言/identifier:*）。纯 Python 侧只做命名与类型归一，不解析 DjVu 二进制。
"""
import datetime
import io
import os
import re

from ..ebooks.metadata import check_isbn, string_to_authors
from ..ebooks.metadata.book.base import Metadata
from ..utils.date import parse_date
from ..utils.localization import canonicalize_lang

COVER_MAX_HEIGHT = 1200
COVER_JPEG_QUALITY = 85
IDENTIFIER_PREFIX = "identifier:"
TAG_SPLIT_RE = re.compile(r"[,;，；]")


def _text(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _parse_pubdate(raw, year):
    for candidate, is_date in ((raw, True), (year, False)):
        candidate = _text(candidate)
        if not candidate:
            continue
        if is_date:
            parsed = parse_date(candidate, assume_utc=True)
            if parsed is not None:
                return parsed
            continue
        match = re.match(r"^\s*(\d{4})", candidate)
        if match:
            return datetime.datetime(int(match.group(1)), 1, 1,
                                     tzinfo=datetime.timezone.utc)
    return None


def _open_document(stream):
    import djvu_rs

    name = getattr(stream, "name", None)
    if isinstance(name, str) and os.path.isfile(name):
        return djvu_rs.Document.open(name)
    pos = None
    try:
        pos = stream.tell()
    except Exception:
        pos = None
    try:
        stream.seek(0)
        data = stream.read()
    finally:
        if pos is not None:
            try:
                stream.seek(pos)
            except Exception:
                pass
    return djvu_rs.Document.from_bytes(data)


def _render_cover(doc):
    from PIL import Image

    if doc.page_count() < 1:
        return None
    page = doc.page(0)
    dpi = page.dpi
    if page.height > COVER_MAX_HEIGHT:
        dpi = max(1, int(page.dpi * COVER_MAX_HEIGHT / page.height))
    img = page.render(dpi=dpi).to_pil()
    canvas = Image.new("RGB", img.size, "white")
    if img.mode in ("RGBA", "LA", "PA"):
        canvas.paste(img, mask=img.getchannel("A"))
    else:
        canvas.paste(img.convert("RGB"), (0, 0))
    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=COVER_JPEG_QUALITY)
    return ("jpeg", buf.getvalue())


def read_metadata(stream, quick=False):
    """读 DjVu 元数据；失败时返回空 Metadata（调用方按文件名编目兜底）。"""
    mi = Metadata(None, None)
    try:
        doc = _open_document(stream)
        meta = doc.metadata() or {}
    except Exception:
        return mi

    extra = {}
    for key, value in meta.get("extra") or []:
        extra.setdefault(key, value)

    title = _text(meta.get("title"))
    if title:
        mi.title = title
    authors = string_to_authors(_text(meta.get("author")) or "")
    if authors:
        mi.authors = authors
    # 与上游插件一致：subject 原样保留（可能是 HTML），不做纯文本化
    mi.comments = _text(meta.get("subject"))
    mi.publisher = _text(meta.get("publisher"))
    mi.tags = [t.strip() for t in TAG_SPLIT_RE.split(meta.get("keywords") or "")
               if t.strip()]

    pubdate = _parse_pubdate(extra.get("pubdate"), meta.get("year"))
    if pubdate is not None:
        mi.pubdate = pubdate

    identifiers = {}
    isbn = check_isbn(_text(extra.get("isbn")) or "")
    if isbn:
        identifiers["isbn"] = isbn
    for key, value in extra.items():
        if key.startswith(IDENTIFIER_PREFIX) and _text(value):
            identifiers[key[len(IDENTIFIER_PREFIX):]] = _text(value)
    if identifiers:
        mi.set_identifiers(identifiers)

    series = _text(extra.get("series"))
    if series:
        mi.series = series
        try:
            mi.series_index = float(extra.get("series_index") or 1)
        except (TypeError, ValueError):
            mi.series_index = 1.0
    languages = [canonicalize_lang(x.strip()) for x in
                 (extra.get("language") or "").split(",") if x.strip()]
    languages = [x for x in languages if x]
    if languages:
        mi.languages = languages

    if not quick:
        try:
            mi.cover_data = _render_cover(doc) or (None, None)
        except Exception:
            pass
    return mi
