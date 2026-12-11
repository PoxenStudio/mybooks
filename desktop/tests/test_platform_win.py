# -*- coding: utf-8 -*-
"""Windows 平台适配层单测：BookDownload 根目录限制 / getloadavg / getuid / pwd。

安全回归（2026-12-05 review P0）：旧实现全局 patch StaticFileHandler 放行
「盘符绝对路径」，导致 SPA catch-all 可用 `/C%3A/...` 读取任意文件。现在只包
BookDownload.initialize，root 固定为书库目录；这里用真实 HTTP 请求锁死行为。
"""
import os
import sys
import tempfile
import urllib.parse

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

from tornado import web  # noqa: E402
from tornado.testing import AsyncHTTPTestCase  # noqa: E402

from calibre._shim import platform_win  # noqa: E402

_WIN_ONLY = pytest.mark.skipif(os.name != "nt", reason="仅 Windows 缺失的 API 需要补丁")

_TMP_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmp")


def _mkdtemp(prefix):
    """本机 TEMP 可能指向不可写路径（Windows Python 会退回 cwd）；固定放 tests/.tmp。"""
    os.makedirs(_TMP_ROOT, exist_ok=True)
    return tempfile.mkdtemp(prefix=prefix, dir=_TMP_ROOT)


class _FakeBookDownload(web.StaticFileHandler):
    """模拟上游 BookDownload：initialize() 把 root 设成 POSIX 根 "/"。"""

    def initialize(self):
        self.root = "/"


@_WIN_ONLY
def test_install_idempotent():
    platform_win._INSTALLED = False
    applied = platform_win.install(_FakeBookDownload)
    assert "webserver.book_download" in applied
    assert "os.getloadavg" in applied
    assert "os.getuid" in applied
    assert platform_win.install(_FakeBookDownload) == []


@_WIN_ONLY
def test_getloadavg_shape():
    assert platform_win.install(_FakeBookDownload) is not None
    value = os.getloadavg()
    assert len(value) == 3
    assert all(isinstance(x, float) for x in value)


@_WIN_ONLY
def test_getuid():
    platform_win.install(_FakeBookDownload)
    assert os.getuid() == 0
    assert os.geteuid() == 0


def test_no_global_static_file_patch():
    """StaticFileHandler 必须保持 tornado 原样：SPA catch-all 不得被放行。"""
    platform_win.install(_FakeBookDownload)
    assert not getattr(web.StaticFileHandler, "_mybooks_win_path_patched", False)
    # 请求级行为见 BookDownloadRootTest.test_spa_route_denied_for_drive_path


class BookDownloadRootTest(AsyncHTTPTestCase):
    """真实 HTTP：BookDownload 只放行书库内文件，SPA 路由不放行任意盘符路径。"""

    def get_app(self):
        self.lib = _mkdtemp("mb-lib-")
        self.html = _mkdtemp("mb-html-")
        self.book = os.path.join(self.lib, "张三", "书.epub")
        os.makedirs(os.path.dirname(self.book), exist_ok=True)
        with open(self.book, "wb") as f:
            f.write(b"epub")
        self.outside = os.path.join(_mkdtemp("mb-out-"), "secret.txt")
        with open(self.outside, "wb") as f:
            f.write(b"secret")
        platform_win._INSTALLED = False
        platform_win._library_root = lambda: self.lib
        platform_win.install(_FakeBookDownload)
        return web.Application([
            (r"/get/(.*)", _FakeBookDownload),
            (r"/(.*)", web.StaticFileHandler, {"path": self.html,
                                               "default_filename": "index.html"}),
        ])

    def test_library_file_served(self):
        url = "/get/" + urllib.parse.quote(self.book.replace("\\", "/"), safe="")
        resp = self.fetch(url)
        assert resp.code == 200
        assert resp.body == b"epub"

    def test_outside_library_denied(self):
        url = "/get/" + urllib.parse.quote(self.outside.replace("\\", "/"), safe="")
        resp = self.fetch(url)
        assert resp.code == 403

    def test_spa_route_denied_for_drive_path(self):
        # 攻击向量：SPA catch-all 把 %3A 解码成 C:，旧全局 patch 会直接返回文件
        for path in ("/C%3A/Windows/win.ini",
                     "/%2F%2Fserver%2Fshare%2Ffile.txt"):
            resp = self.fetch(path)
            assert resp.code in (403, 404), (path, resp.code)
            assert b"secret" not in resp.body


@_WIN_ONLY
def test_pwd_module():
    import pwd

    entry = pwd.getpwuid(0)
    assert entry.pw_name
    assert entry.pw_uid == 0
    assert pwd.getpwnam("someone").pw_name == "someone"
