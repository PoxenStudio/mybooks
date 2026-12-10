# -*- coding: utf-8 -*-
"""calibre.db.backend：DB（PATH_LIMIT/WINDOWS_RESERVED_NAMES/prefs/conn）。

mybooks 用法（main.py / base.py）：
- DB(options.with_library) → .prefs["expire_old_trash_after"] 读写
- DB.PATH_LIMIT（Windows=239）、WINDOWS_RESERVED_NAMES（大写集合）
- cache.backend.conn.get(sql) → 裸 SQL 直查（tags/books_*_link/custom_column_N 等）
"""
from .._shim.channel import get_channel
from .._shim.prefs import PrefsFacade

WINDOWS_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + ["COM%d" % i for i in range(1, 10)]
    + ["LPT%d" % i for i in range(1, 10)]
)


class ConnBridge:
    """裸 SQL 只读桥（mybooks base.py 的 conn.get(sql) 契约）。"""

    def __init__(self, channel):
        self._ch = channel

    def get(self, sql, args=()):
        return self._ch.sql(sql, args)

    def get_create_sql(self, *a, **kw):  # pragma: no cover - 写路径 Phase 2
        raise NotImplementedError("shim Phase 2")


class DB:

    # 真值（7.6 backend.py:426）：Windows 40 / 其它 100；库路径上限 75
    PATH_LIMIT = 40
    WINDOWS_LIBRARY_PATH_LIMIT = 75

    def __init__(self, library_path, *args, **kwargs):
        self.channel = get_channel(library_path)
        self.library_path = self.channel.library
        self.prefs = PrefsFacade(self.channel)
        self._path_name_fn = self._default_path_name
        self._file_name_fn = self._default_file_name

    @property
    def dbpath(self):
        """metadata.db 绝对路径（mybooks base.library_version 的 stat 对象）。"""
        import os

        return os.path.join(self.library_path, "metadata.db")

    # mybooks main.py 启动期会做
    #   cache.backend.construct_path_name = utf8_construct_path_name   # utf8
    #   cache.backend.construct_path_name = new_construct_path_name    # topdir
    # （bind_utf8_book_names / bind_topdir_book_names）。用 property setter
    # 观察这次赋值，把模式记到 Channel；真正生效的命名由 calibre-server
    # 子进程里的 bridge 插件完成（见 _shim/server_plugin.py）。
    @property
    def construct_path_name(self):
        return self._path_name_fn

    @construct_path_name.setter
    def construct_path_name(self, fn):
        self._path_name_fn = fn
        name = getattr(fn, "__name__", "")
        self.channel.book_names_format = (
            "utf8" if name == "utf8_construct_path_name" else "default")

    @property
    def construct_file_name(self):
        return self._file_name_fn

    @construct_file_name.setter
    def construct_file_name(self, fn):
        self._file_name_fn = fn

    def _default_path_name(self, book_id, title, author):
        """默认书库目录名（calibre utf8 模式口径：保留 Unicode，仅替换非法字符）。"""
        def _safe(s):
            import re

            return re.sub(r'[\\/:*?"<>|]', "_", str(s))

        return "%s/%s (%d)" % (_safe(author), _safe(title), book_id)

    def _default_file_name(self, book_id, title, author, extlen=10):
        """默认书名文件名（title - author，utf8 口径）。"""
        def _safe(s):
            import re

            return re.sub(r'[\\/:*?"<>|]', "_", str(s))

        return "%s - %s" % (_safe(title), _safe(author))

    @property
    def conn(self):
        return ConnBridge(self.channel)

    @property
    def field_metadata(self):
        from .._shim.fieldmeta import FieldMetadata

        return FieldMetadata(self.channel.effective_field_meta())
