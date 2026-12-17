# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.sources.identify：identify 桥。

路线定夺（spike-report §5）：主 = Google Books API clean-room 直连（Phase 2）；
兜底 = fetch-ebook-metadata.exe 桥（spike 实测 ISBN→Google 3.9s 可用）。

allowed_plugins 必须透传给 CLI（`--allowed-plugin`），否则任意源的结果都会被
调用方标成选定的 Google/Amazon；identifiers 里除 isbn 外也原样透传
（`--identifier type:value`），供 ASIN/Goodreads id 等查询使用。
"""
import subprocess

from .base import create_log


def _fetch_bin():
    from calibre._shim.channel import calibre_exe, find_calibre_bin

    return calibre_exe(find_calibre_bin(), "fetch-ebook-metadata")


def _allowed_plugin_args(allowed_plugins):
    """allowed_plugins（set/list/str）→ `--allowed-plugin <name>` 参数列表。

    返回 None 表示调用方显式给了集合但没有任何有效插件名（=一个插件都不
    允许：identify 直接返回 []、不 spawn CLI——真 calibre 空集合会过滤到 0 个
    插件）；返回 [] 仅表示 allowed_plugins is None（不过滤，CLI 默认全部插件）。
    """
    if allowed_plugins is None:
        return []
    if isinstance(allowed_plugins, str):
        allowed_plugins = [allowed_plugins]
    args = []
    for name in allowed_plugins:
        name = str(name or "").strip()
        if name:
            args += ["--allowed-plugin", name]
    return args or None


def _identifier_args(identifiers):
    """identifiers 里除 isbn（已走 `--isbn`）外的项 → `--identifier type:value`。

    CLI 的 `-I/--identifier` 可多次指定；空值不传（避免 `asin:` 这类无效项）。
    """
    args = []
    for key, value in (identifiers or {}).items():
        key = str(key or "").strip()
        if not key or key.lower() == "isbn":
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        args += ["--identifier", "%s:%s" % (key, value)]
    return args


def identify(log=None, abort=None, result=None, title=None, authors=None,
             identifiers={}, timeout=30, allowed_plugins=None, **kwargs):
    """返回 [Metadata]；经 fetch-ebook-metadata 桥取源（文本解析宽松）。"""
    from ..book.base import Metadata

    log = log or create_log()
    plugin_args = _allowed_plugin_args(allowed_plugins)
    if plugin_args is None:
        # 显式给了 allowed_plugins 但没有任何有效插件名：一个插件都不允许。
        log.info("identify 跳过：allowed_plugins=%r 未包含有效插件", allowed_plugins)
        return []
    args = [_fetch_bin(), "--timeout", str(timeout)]
    isbn = (identifiers or {}).get("isbn")
    if isbn:
        args += ["--isbn", str(isbn)]
    if title:
        args += ["--title", title]
    if authors:
        from calibre.ebooks.metadata import authors_to_string

        # authors_to_string 把作者名内的 & 转义成 &&（fetch-ebook-metadata 的
        # --authors 经 string_to_authors 还原），非 str 元素先 str 化。
        author_list = ([authors] if isinstance(authors, str)
                       else [str(a) for a in authors if a])
        author_str = authors_to_string(author_list)
        if author_str:
            args += ["--authors", author_str]
    args += plugin_args
    args += _identifier_args(identifiers)
    try:
        from calibre._shim.channel import _calibre_child_env

        p = subprocess.run(args, capture_output=True, timeout=timeout + 20,
                           stdin=subprocess.DEVNULL,
                           env=_calibre_child_env(),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = p.stdout.decode("utf-8", "replace")
    except Exception as e:
        log.warning("identify 桥失败: %s", e)
        return []
    if p.returncode != 0 or not out.strip():
        err = getattr(p, "stderr", None) or b""
        if isinstance(err, (bytes, bytearray)):
            err = err.decode("utf-8", "replace")
        log.warning("identify 桥退出码 %s: %s", p.returncode, str(err)[-1000:])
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
        from calibre.ebooks.metadata import string_to_authors

        # CLI 的 Author(s) 是 authors_to_string 形态：&& 表示字面 &。
        mi.authors = string_to_authors(fields["author(s)"])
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
