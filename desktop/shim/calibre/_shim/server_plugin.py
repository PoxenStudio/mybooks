# -*- coding: utf-8 -*-
"""mybooks 桌面端的 calibre-server 用户插件（运行时打成 zip 注册到 calibre 配置）。

calibre-server 启动时 import `calibre.customize.ui`，其模块级 `initialize_plugins()`
会加载 `<config>/customize.py.json` 里 `plugins` 声明的用户插件（插件目录本身不被
扫描）。本文件被 zip 成 `mybooks_bridge.zip` 的 `__init__.py`，在**服务端子进程**
里执行，因此可以做两件 shim 主进程做不到的事：

1. **书库路径/文件名命名**：`calibre.db.backend.DB.construct_path_name` 默认用
   `ascii_filename` 把中文转写成拼音。mybooks 的 `BOOK_NAMES_FORMAT` 在 WSL 是
   进程内 monkeypatch（`bind_utf8_book_names`），对 server 子进程无效；这里按
   `MYBOOKS_BOOK_NAMES_FORMAT`（由 Channel 在 spawn 时注入）在服务器进程内应用
   同一语义：
   - `utf8`（默认）：保留 Unicode，按 UTF-8 4 字节预算截断（mybooks 口径）；
   - 其他值：stock 命名 + 首字母顶层目录（mybooks `bind_topdir_book_names`）。

2. **补充 stock HTTP API 没有的写操作**：向 `sys.modules` 注入
   `calibre.db.cli.cmd_mybooks_*` 模块，`/cdb/cmd/{name}/0` 端点通过
   `module_for_cmd()` 的 `import_module('calibre.db.cli.cmd_' + name)` 拿到它们
   （import 命中 sys.modules，无需改 calibre 代码）：
   - `mybooks_ping`：能力探测；
   - `mybooks_restore_book`：回收站恢复（Cache.move_book_from_trash）；
   - `mybooks_remove_permanent`：永久删除（Cache.remove_books(permanent=True)）；
   - `mybooks_remove_formats_db_only`：只删 DB 记录保留格式文件；
   - `mybooks_create_book_entry`：带 force_id 的建书目；
   - `mybooks_set_prefs`：在服务器进程内写 calibre prefs（DBPrefs 同时落
     metadata.db，进程内缓存即时生效）；
   - `mybooks_composite_values`：只读，批量取 composite 自定义列的渲染值
     （值只能由 calibre 模板引擎计算，shim 主进程没有模板引擎）。
     返回 {name: [[book_id, value], ...]}（list-of-pairs 避免 JSON int 键
     被序列化成字符串）。

只使用 calibre 的公开 API 与 Python 标准库；不复制 calibre 源码。
"""
import base64
import os
import sys
import types

from calibre.customize import Plugin

BRIDGE_VERSION = 2

# initialize() 里用 calibre 的真值集合覆盖；模块级默认值保证单测可直接 import。
WINDOWS_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + ["COM%d" % i for i in range(1, 10)]
    + ["LPT%d" % i for i in range(1, 10)]
)

# initialize() 里填充（stock 方法，用于 topdir 模式）
_ORIG_PATH_NAME = None


# ---------- 路径命名（mybooks BOOK_NAMES_FORMAT 语义） ----------

def _safe_component(text):
    """Windows 非法文件名字符替换；保留 Unicode（不转写）。

    calibre 的 WINDOWS_RESERVED_NAMES / 控制字符检查在真实文件系统上会直接
    失败（0x00-0x1F 在 NTFS 不允许），一并替换为下划线。
    """
    import re
    text = str(text or "")
    text = "".join(ch if ord(ch) >= 32 else "_" for ch in text)
    return re.sub(r'[\\/:*?"<>|]', "_", text)


def _utf8_path_name(self, book_id, title, author):
    suffix = " (%d)" % int(book_id)
    # mybooks utf8_construct_path_name 的口径：PATH_LIMIT 按 4 字节/字符折算
    budget = max(1, (self.PATH_LIMIT - len(suffix) // 2 - 2) // 4)
    author = _safe_component(author)[:budget]
    title = _safe_component(str(title).lstrip())[:budget].rstrip()
    if not title:
        title = "Unknown"[:budget]
    while author and author[-1] in (" ", "."):
        author = author[:-1]
    if not author:
        # mybooks 对空作者用「佚名」（未翻译 msgid，各语言下同字面量）
        author = "佚名"[:budget]
    if author.upper() in WINDOWS_RESERVED_NAMES:
        author += "w"
    return "%s/%s%s" % (author, title, suffix)


def _utf8_file_name(self, book_id, title, author, extlen):
    extlen = max(int(extlen), 14)  # ORIGINAL_EPUB
    # mybooks 原公式在 Windows（PATH_LIMIT=40）会算出 <5 并抛 ValueError；
    # 桌面端夹到 5，保持「UTF-8 命名可用」而不是让写入失败。
    budget = max(5, ((self.PATH_LIMIT - extlen - 2) // 2) // 4)
    author = _safe_component(author)[:budget]
    title = _safe_component(str(title).lstrip())[:budget].rstrip()
    if not title:
        title = "Unknown"[:budget]
    name = "%s - %s" % (title, author)
    while name.endswith("."):
        name = name[:-1]
    return name or "Unknown"


def _topdir_path_name(self, book_id, title, author):
    """mybooks bind_topdir_book_names：stock 路径前加首字母顶层目录。"""
    path = _ORIG_PATH_NAME(self, book_id, title, author)
    return path[0] + "/" + path


# ---------- /cdb/cmd/mybooks_* 命令实现 ----------
# 端点调用约定（calibre.srv.cdb）：implementation(db, notify_changes, *json_args)

def _ping(db, notify):
    return {"bridge_version": BRIDGE_VERSION}


def _restore_book(db, notify, book_id):
    from calibre.srv.changes import books_added
    book_id = int(book_id)
    db.move_book_from_trash(book_id)
    notify(books_added([book_id]))
    return {"book_id": book_id}


def _remove_permanent(db, notify, ids):
    from calibre.srv.changes import books_deleted
    ids = [int(x) for x in ids]
    db.remove_books(ids, permanent=True)
    notify(books_deleted(ids))
    return {"removed": ids}


def _remove_formats_db_only(db, notify, book_id, fmts):
    from calibre.srv.changes import formats_removed
    book_id = int(book_id)
    fmts = [str(x).upper() for x in fmts]
    db.remove_formats({book_id: fmts}, db_only=True)
    notify(formats_removed({book_id: fmts}))
    return {"book_id": book_id, "formats": fmts}


def _create_book_entry(db, notify, mi, cover_b64, add_duplicates, force_id):
    from calibre.srv.changes import books_added
    cover = base64.b64decode(cover_b64) if cover_b64 else None
    fid = None if force_id is None else int(force_id)
    book_id = db.create_book_entry(
        mi, cover=cover, add_duplicates=bool(add_duplicates), force_id=fid)
    if book_id is not None:
        notify(books_added([book_id]))
    return {"book_id": book_id}


def _set_prefs(db, notify, values):
    prefs = db.backend.prefs
    for key, value in values.items():
        prefs[key] = value
    return {"prefs": sorted(values)}


def _composite_values(db, notify, names, book_ids=None):
    """批量取 composite 自定义列在每个书上的渲染值（P2-3）。

    composite 值只能由 calibre 模板引擎算（shim 主进程没有引擎），所以在
    server 进程里调 Cache.composite_for(name, book_id)；未知列/无值按真值给
    ''。返回 {name: [[book_id, value], ...]}——list-of-pairs 而不是 dict，
    避免 JSON 把 int 键序列化成字符串。

    性能（M5）：book 外层、names 内层——每本书只取一次 get_metadata（模板
    求值的行上下文），再对每个 name 调 composite_for(mi=mi)；单列时直接
    composite_for(name, bid)。单本渲染异常只影响该值（''），不中断整批。
    """
    if book_ids is None:
        ids = sorted(int(x) for x in db.all_book_ids())
    else:
        ids = sorted({int(x) for x in book_ids})
    names = [str(n) for n in names]
    out = {name: [] for name in names}
    single = len(names) == 1
    for bid in ids:
        mi = None
        if not single:
            try:
                # 模板求值不需要用户分类；关掉可少一次 user_categories 计算
                # （大库 + 多列时的读路径成本，P2-3）
                mi = db.get_metadata(bid, get_cover=False,
                                     get_user_categories=False)
            except Exception:
                mi = None
        for name in names:
            try:
                if mi is not None:
                    value = db.composite_for(name, bid, mi=mi)
                else:
                    value = db.composite_for(name, bid)
            except Exception:
                value = ""
            out[name].append([bid, "" if value is None else value])
    return out


def _install_cmd(name, func, readonly=False):
    modname = "calibre.db.cli.cmd_" + name
    mod = types.ModuleType(modname)
    mod.readonly = readonly
    mod.version = 0
    mod.implementation = func
    sys.modules[modname] = mod


class MyBooksBridge(Plugin):
    name = "MyBooksBridge"
    description = "mybooks desktop bridge: UTF-8 path naming + extra cdb commands"
    author = "mybooks-desktop"
    version = (1, 0, 0)
    minimum_calibre_version = (5, 0, 0)
    supported_platforms = ["windows", "osx", "linux"]

    def initialize(self):
        global WINDOWS_RESERVED_NAMES, _ORIG_PATH_NAME
        from calibre.db import backend

        WINDOWS_RESERVED_NAMES = backend.WINDOWS_RESERVED_NAMES
        # initialize_plugins() 在 add_plugin/remove_plugin 后会再次调用本方法；
        # 若每次都重新捕获，topdir 模式第二次会把 _topdir_path_name 当 stock
        # 原始实现，导致无限递归。只捕获一次。
        if _ORIG_PATH_NAME is None:
            _ORIG_PATH_NAME = backend.DB.construct_path_name
        mode = (os.environ.get("MYBOOKS_BOOK_NAMES_FORMAT") or "utf8").strip().lower()
        if mode == "utf8":
            backend.DB.construct_path_name = _utf8_path_name
            backend.DB.construct_file_name = _utf8_file_name
        elif mode in ("default", "topdir", "stock"):
            backend.DB.construct_path_name = _topdir_path_name

        _install_cmd("mybooks_ping", _ping)
        _install_cmd("mybooks_restore_book", _restore_book)
        _install_cmd("mybooks_remove_permanent", _remove_permanent)
        _install_cmd("mybooks_remove_formats_db_only", _remove_formats_db_only)
        _install_cmd("mybooks_create_book_entry", _create_book_entry)
        _install_cmd("mybooks_set_prefs", _set_prefs)
        _install_cmd("mybooks_composite_values", _composite_values, readonly=True)
