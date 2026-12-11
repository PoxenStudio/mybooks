# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.sources.identify：identify 桥。

路线定夺（spike-report §5）：主 = Google Books API clean-room 直连（Phase 2）；
兜底 = fetch-ebook-metadata.exe 桥（spike 实测 ISBN→Google 3.9s 可用）。
"""
import re
import subprocess

from .base import create_log


def _fetch_bin():
    import os

    from ..._shim.channel import find_calibre_bin

    p = os.path.join(find_calibre_bin(), "fetch-ebook-metadata.exe")
    return p if os.path.exists(p) else "fetch-ebook-metadata"


def identify(log=None, abort=None, result=None, title=None, authors=None,
             identifiers={}, timeout=30, allowed_plugins=None, **kwargs):
    """返回 [Metadata]；经 fetch-ebook-metadata 桥取源（文本解析宽松）。"""
    from ..book.base import Metadata

    log = log or create_log()
    args = [_fetch_bin(), "--timeout", str(timeout)]
    isbn = (identifiers or {}).get("isbn")
    if isbn:
        args += ["--isbn", str(isbn)]
    if title:
        args += ["--title", title]
    if authors:
        args += ["--authors", " & ".join(authors)]
    try:
        from ..._shim.channel import _calibre_child_env

        p = subprocess.run(args, capture_output=True, timeout=timeout + 20,
                           stdin=subprocess.DEVNULL,
                           env=_calibre_child_env(),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = p.stdout.decode("utf-8", "replace")
    except Exception as e:
        log.warning("identify 桥失败: %s", e)
        return []
    if p.returncode != 0 or not out.strip():
        return []
    fields = {}
    for line in out.splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        k = k.strip().lower()
        if k in ("title", "author(s)", "publisher", "published",
                 "comments", "identifiers") and v.strip():
            fields[k] = v.strip()
    if not fields.get("title"):
        return []
    mi = Metadata(fields["title"])
    if fields.get("author(s)"):
        mi.authors = [a.strip() for a in re.split(r" & |,", fields["author(s)"])
                      if a.strip()]
    if fields.get("publisher"):
        mi.publisher = fields["publisher"]
    mi.comments = fields.get("comments")
    if fields.get("identifiers"):
        ident = {}
        for part in fields["identifiers"].split(","):
            if ":" in part:
                k, v = part.split(":", 1)
                ident[k.strip()] = v.strip()
        mi.identifiers = ident
    return [mi]
