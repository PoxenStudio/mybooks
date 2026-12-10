# -*- coding: utf-8 -*-
"""Windows 平台适配层（上游代码零修改）。

由桌面端启动器在导入 webserver 之后、启动应用之前调用 install()：

1. BookDownload 的静态文件根
   mybooks 的 `BookDownload.initialize` 把 `self.root` 设为 POSIX 根 "/"，而
   `parse_url_path()` 返回书库里的真实文件路径（Windows 盘符绝对路径）。tornado
   6.6 的 `_check_in_root` 会因盘符路径不在 "/" 下抛 403。

   适配层只包装 `BookDownload.initialize`：每次请求把 root 换成**当前书库目录**
   （运行时从 `options.with_library` / CONF 读取），随后 tornado 自己的
   `validate_absolute_path` 仍会做目录包含检查——只放行书库内文件。
   **绝不能全局 patch `StaticFileHandler`**：mybooks 的 SPA catch-all
   `(r"/(.*)", SpaStaticHandler)` 会把 `/C%3A/...` 解码成 `C:/...`，全局放行即
   任意文件读取（2026-12-05 review P0）。

2. os.getloadavg
   Windows 没有该函数，perf_monitor._system() 只捕获 OSError（AttributeError
   会冒到 /api/admin/perf），补一个显示用实现。

3. os.getuid/os.geteuid
   webdav/dav_provider.py 新建同步目录后尝试 pwd.getpwuid(os.getuid()) 再
   os.chown（POSIX 权限语义）。Windows 无此 syscall，补 0；chown 不存在时
   原代码的 try/except 会记 warning，不影响功能。`import pwd` 由 shim 根目录的
   pwd.py 提供（path-calibre 在 sys.path 中）。注意 dav_provider 的 try 块捕获
   的是 Exception；若上游改成只捕获 ImportError，需要复核。

注意：install() 必须在本进程 import webserver 之后调用；它不修改任何 mybooks
源码，只在类上包一层实例方法，因此对启动顺序无额外要求（with_library 是每次
请求时读取的）。
"""

import os
import threading

_LOCK = threading.Lock()
_INSTALLED = False


def _library_root() -> str:
    """当前书库目录（请求时解析；启动早期 options 尚未 parse 时回退 CONF）。"""
    raw = ""
    try:
        from tornado.options import options
        raw = getattr(options, "with_library", "") or ""
    except Exception:
        raw = ""
    if not raw:
        try:
            from webserver import loader
            raw = loader.get_settings().get("with_library") or ""
        except Exception:
            raw = ""
    if not raw:
        return ""
    try:
        return os.path.abspath(os.path.expanduser(raw))
    except (OSError, ValueError):
        return ""


def _patch_book_download_root(book_download_cls=None):
    """只对 BookDownload 生效：每次请求把静态根换成书库目录。"""
    if book_download_cls is None:
        try:
            from webserver.handlers.book import BookDownload as book_download_cls
        except Exception:
            return False
    if getattr(book_download_cls, "_mybooks_win_root_patched", False):
        return False

    orig_initialize = book_download_cls.initialize

    def initialize(self, *args, **kwargs):
        orig_initialize(self, *args, **kwargs)
        root = _library_root()
        if root:
            self.root = root

    book_download_cls.initialize = initialize
    book_download_cls._mybooks_win_root_patched = True
    return True


def _patch_getloadavg():
    if hasattr(os, "getloadavg"):
        return False

    def getloadavg():
        # Windows 无 load average；perf_monitor 仅展示用，给稳定的零值。
        return (0.0, 0.0, 0.0)

    os.getloadavg = getloadavg
    return True


def _patch_getuid():
    changed = False
    if not hasattr(os, "getuid"):
        os.getuid = lambda: 0
        changed = True
    if not hasattr(os, "geteuid"):
        os.geteuid = lambda: 0
        changed = True
    return changed


def install(book_download_cls=None):
    """幂等安装全部平台补丁；返回本次实际生效的补丁名列表。

    book_download_cls 仅供单测注入；生产/联调不传，自动 import 上游 BookDownload。
    上游不可导入时该项静默跳过（纯 shim 单测环境）。
    """
    global _INSTALLED
    with _LOCK:
        if _INSTALLED:
            return []
        applied = []
        if _patch_book_download_root(book_download_cls):
            applied.append("webserver.book_download")
        if _patch_getloadavg():
            applied.append("os.getloadavg")
        if _patch_getuid():
            applied.append("os.getuid")
        _INSTALLED = True
        return applied
