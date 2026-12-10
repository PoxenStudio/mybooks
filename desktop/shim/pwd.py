# -*- coding: utf-8 -*-
"""Windows 上的 pwd 兼容模块。

mybooks 的 webdav/dav_provider.py 顶部 `import pwd`，仅在新建同步目录后
用 pwd.getpwuid(os.getuid()) 拿属主名做 os.chown（POSIX 权限语义）。
Windows 没有 pwd/chown，这里提供只读占位实现：调用方在 chown 处本来就有
try/except，失败只记 warning，不影响 WebDAV 功能。
"""
import getpass
import os
from collections import namedtuple

struct_passwd = namedtuple(
    "struct_passwd",
    "pw_name pw_passwd pw_uid pw_gid pw_gecos pw_dir pw_shell",
)


def _entry(name, uid=0, gid=0):
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = ""
    return struct_passwd(name, "*", uid, gid, name, home, "")


def getpwuid(uid):
    try:
        name = getpass.getuser()
    except Exception:
        name = os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"
    return _entry(name, int(uid or 0), int(uid or 0))


def getpwnam(name):
    return _entry(name)


def getpwall():
    return [getpwuid(os.getuid() if hasattr(os, "getuid") else 0)]
