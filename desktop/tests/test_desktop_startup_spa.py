# -*- coding: utf-8 -*-
"""启动状态服务器复用真正 SPA（starting.vue）的单测。"""
import contextlib
import importlib.util
import os
import shutil
import sys
import tempfile
import types
from types import SimpleNamespace

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))

import desktop_env  # noqa: E402


def _find_upstream_startup_status():
    candidates = [
        os.environ.get("MYBOOKS_CLONE"),
        os.path.dirname(REPO),
        os.path.join(os.path.dirname(REPO), "mybooks源码", "mybooks-latest"),
        os.path.join(REPO, ".upstream", "mybooks"),
    ]
    for clone in candidates:
        if not clone:
            continue
        path = os.path.join(clone, "webserver", "startup_status.py")
        if os.path.isfile(path):
            return path
    return ""


UPSTREAM_STARTUP = _find_upstream_startup_status()


@contextlib.contextmanager
def _real_status_modules():
    """把真实 upstream startup_status 临时挂到 webserver 包下。"""
    web = types.ModuleType("webserver")
    web.__path__ = []
    status = types.ModuleType("webserver.startup_status")
    spec = importlib.util.spec_from_file_location(
        "webserver.startup_status", UPSTREAM_STARTUP)
    spec.loader.exec_module(status)
    web.startup_status = status
    saved = {name: sys.modules.get(name) for name in
             ("webserver", "webserver.startup_status")}
    sys.modules["webserver"] = web
    sys.modules["webserver.startup_status"] = status
    try:
        yield status
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module



def _fake_upstream(monkeypatch):
    """注入最小 webserver.startup_status，避免测试依赖上游克隆。"""
    class Handler:
        @staticmethod
        def _reply(handler, *args, **kwargs):
            handler.set_status(503)
            handler.write(b"fallback")

    web = types.ModuleType("webserver")
    web.__path__ = []
    status = types.ModuleType("webserver.startup_status")
    status._StartingPageHandler = Handler
    web.startup_status = status
    monkeypatch.setitem(sys.modules, "webserver", web)
    monkeypatch.setitem(sys.modules, "webserver.startup_status", status)
    return status, Handler


class FakeHandler:
    def __init__(self, path):
        self.request = SimpleNamespace(path=path)
        self.status = None
        self.headers = {}
        self.body = b""
        self.redirect_to = None

    def set_status(self, code):
        self.status = code

    def set_header(self, key, value):
        self.headers[key.lower()] = value

    def write(self, data):
        self.body += data

    def redirect(self, url, permanent=False):
        self.redirect_to = url
        self.status = 302


def _make_spa(root, marker):
    (root / "_nuxt").mkdir(parents=True)
    (root / "index.html").write_text("<html>%s</html>" % marker, encoding="utf-8")
    (root / "_nuxt" / "app.js").write_text("console.log(1)", encoding="utf-8")


def test_install_startup_spa_serves_spa(tmp_path, monkeypatch):
    spa = tmp_path / "dist"
    _make_spa(spa, "starting")
    status, Handler = _fake_upstream(monkeypatch)
    layout = SimpleNamespace(html_dir=str(spa))

    assert desktop_env.install_startup_spa(layout) is True
    assert status._mybooks_spa_dir == str(spa)

    h = FakeHandler("/")
    Handler.get(h)
    assert h.status == 302
    assert h.redirect_to == "/starting?next=%2F"

    h = FakeHandler("/starting")
    Handler.get(h)
    assert h.status == 200
    assert b"starting" in h.body
    assert h.headers["content-type"].startswith("text/html")

    h = FakeHandler("/_nuxt/app.js")
    Handler.get(h)
    assert h.status == 200
    assert h.body == b"console.log(1)"
    assert "javascript" in h.headers["content-type"]
    assert "immutable" in h.headers["cache-control"]

    h = FakeHandler("/missing.js")
    Handler.get(h)
    assert h.status == 404

    # 普通页面路径回退 index.html（等价 nginx try_files）
    h = FakeHandler("/book/1")
    Handler.get(h)
    assert h.status == 200
    assert b"starting" in h.body

    # 后端路径（OPDS/WebDAV 等）在启动期仍返回 503，客户端会按 Retry-After 重试
    for path in ("/opds", "/webdav", "/podcast", "/auth"):
        h = FakeHandler(path)
        Handler.get(h)
        assert h.status == 503, path
        assert h.body == b"fallback", path

    # 目录穿越不泄露文件；带/不带静态后缀的越界路径都 404
    (tmp_path / "secret.txt").write_text("SECRET", encoding="utf-8")
    for path in ("/../secret.txt", "/..%2fsecret.txt", "/../secret"):
        h = FakeHandler(path)
        Handler.get(h)
        assert h.status == 404, path
        assert b"SECRET" not in h.body, path
    if os.name == "nt":
        h = FakeHandler("/C:/Windows/win.ini")
        Handler.get(h)
        assert h.status == 404


def test_install_startup_spa_switches_dir(tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    _make_spa(first, "first")
    _make_spa(second, "second")
    status, Handler = _fake_upstream(monkeypatch)

    assert desktop_env.install_startup_spa(SimpleNamespace(html_dir=str(first)))
    assert desktop_env.install_startup_spa(SimpleNamespace(html_dir=str(second)))
    assert status._mybooks_spa_dir == str(second)

    h = FakeHandler("/starting")
    Handler.get(h)
    assert b"second" in h.body


def test_install_startup_spa_requires_built_nuxt(tmp_path):
    spa = tmp_path / "dist"
    spa.mkdir()
    (spa / "index.html").write_text("<html>placeholder</html>", encoding="utf-8")
    assert desktop_env.install_startup_spa(
        SimpleNamespace(html_dir=str(spa))) is False


def test_install_startup_spa_requires_index(tmp_path):
    spa = tmp_path / "dist"
    (spa / "_nuxt").mkdir(parents=True)
    assert desktop_env.install_startup_spa(
        SimpleNamespace(html_dir=str(spa))) is False


if UPSTREAM_STARTUP:
    from tornado import web
    from tornado.testing import AsyncHTTPTestCase

    class StartupSpaIntegrationTest(AsyncHTTPTestCase):
        """用真实 upstream StartupStatusServer 的 handler 跑一遍 HTTP。"""

        def get_app(self):
            spa = tempfile.mkdtemp(prefix="mb-startup-spa-")
            self.addCleanup(shutil.rmtree, spa, True)
            os.makedirs(os.path.join(spa, "_nuxt"))
            with open(os.path.join(spa, "index.html"), "w", encoding="utf-8") as f:
                f.write("<html>spa</html>")
            with open(os.path.join(spa, "_nuxt", "app.js"), "w", encoding="utf-8") as f:
                f.write("console.log(1)")
            with _real_status_modules() as status:
                assert desktop_env.install_startup_spa(
                    SimpleNamespace(html_dir=spa))
                return web.Application([
                    (r"/api/.*", status._StartingApiHandler),
                    (r"/.*", status._StartingPageHandler),
                ])

        def test_starting_serves_spa(self):
            rsp = self.fetch("/starting")
            assert rsp.code == 200
            assert b"spa" in rsp.body
            assert rsp.headers["Content-Type"].startswith("text/html")

        def test_root_redirects_to_starting(self):
            rsp = self.fetch("/", follow_redirects=False)
            assert rsp.code == 302
            assert rsp.headers["Location"] == "/starting?next=%2F"

        def test_nuxt_asset(self):
            rsp = self.fetch("/_nuxt/app.js")
            assert rsp.code == 200
            assert rsp.body == b"console.log(1)"
            assert "immutable" in rsp.headers.get("Cache-Control", "")

        def test_missing_asset_404(self):
            assert self.fetch("/missing.js").code == 404
