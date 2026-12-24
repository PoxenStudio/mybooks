#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""XSS 防护回归：模板自动转义、阅读页 CSP/nonce、js 错误不回显堆栈、
EPUB 成员响应安全头、TXT 纯文本输出，以及前端 v-html 落点移除。"""

import asyncio
import os
import sys
import tempfile
import threading
import types
import unittest
import zipfile
from unittest import mock

if not hasattr(sys, "extensions_location") and os.path.isdir("/usr/lib/calibre"):
    sys.path.insert(0, "/usr/lib/calibre")
    sys.resources_location = "/usr/share/calibre"
    sys.extensions_location = "/usr/lib/calibre/calibre/plugins"
    sys.executables_location = "/usr/bin"
    sys.system_plugins_location = None

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado import web

from webserver import models
from webserver.handlers import base as base_module
from webserver.handlers import static_files as sf
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import TxtRead
from webserver.models import Item, Reader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _FakeRequest:
    def __init__(self, headers=None, host="books.local", protocol="http"):
        self.headers = headers or {}
        self.host = host
        self.protocol = protocol


def _new_session():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine, tables=[Reader.__table__, Item.__table__])
    return sessionmaker(bind=engine)()


def _add_reader(session, reader_id, username, admin=False):
    reader = Reader()
    reader.id = reader_id
    reader.username = username
    reader.password = "x"
    reader.salt = "s"
    reader.admin = admin
    reader.active = True
    reader.permission = ""
    session.add(reader)
    return reader


def _viewer(reader_id, admin=False):
    return types.SimpleNamespace(
        id=reader_id,
        is_admin=lambda: admin,
        can_read=lambda: True,
        is_active=lambda: True,
    )


class TestJsExceptionHidesTraceback(unittest.TestCase):
    def _make_handler(self, headers=None):
        handler = BaseHandler.__new__(BaseHandler)
        handler.request = _FakeRequest(headers=headers)
        handler.site_url = "http://books.local"
        handler.rsp_headers = {}
        handler.rsp = None
        handler.set_header = lambda k, v: handler.rsp_headers.__setitem__(k, v)
        handler.write = lambda rsp: setattr(handler, "rsp", rsp)
        handler.finish = lambda: None
        return handler

    def test_unhandled_exception_hides_traceback(self):
        def boom(_handler):
            raise RuntimeError("super-secret-stack-detail")

        handler = self._make_handler()
        wrapped = base_module.js(boom)
        with mock.patch.object(base_module, "_", side_effect=lambda s: s), mock.patch.object(
            base_module.logging, "exception"
        ) as log_exc:
            asyncio.run(wrapped(handler))
        self.assertEqual(handler.rsp, {"err": "exception", "msg": "系统异常"})
        self.assertNotIn("RuntimeError", str(handler.rsp))
        self.assertNotIn("secret-stack", str(handler.rsp))
        log_exc.assert_called_once()

    def test_finish_still_writes_empty_body(self):
        handler = self._make_handler()

        def finished(_handler):
            raise web.Finish()

        asyncio.run(base_module.js(finished)(handler))
        self.assertEqual(handler.rsp, "")


class TestTemplateSecurity(unittest.TestCase):
    def tearDown(self):
        BaseHandler._path_to_env.clear()

    def test_template_loader_autoescapes(self):
        handler = BaseHandler.__new__(BaseHandler)
        env = handler.create_template_loader(os.path.join(ROOT, "webserver", "resources"))
        self.assertTrue(env.autoescape)
        rendered = env.from_string("{{ value }}").render(value="<img src=x onerror=1>")
        self.assertEqual(rendered, "&lt;img src=x onerror=1&gt;")

    def _make_html_handler(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.request = types.SimpleNamespace()
        handler.current_user = None
        handler.admin_user = None
        handler.calibre_db = mock.Mock()
        handler.cdn_url = ""
        handler.pop_messages = lambda: []
        handler.sqlite_session = mock.Mock()
        handler.sqlite_session.query.return_value.scalar.return_value = 0
        handler.headers = {}
        handler.set_header = lambda k, v: handler.headers.__setitem__(k, v)
        handler.write = lambda chunk: None
        return handler

    def test_reader_page_gets_nonce_csp(self):
        handler = self._make_html_handler()
        captured = {}

        def fake_render(template_name, **vals):
            captured.update(vals)
            captured["template"] = template_name
            return "rendered"

        handler.render_string = fake_render
        handler.html_page("book/epubjs.html", {"book": {"id": 1}})
        csp = handler.headers.get("Content-Security-Policy", "")
        nonce = captured.get("csp_nonce")
        self.assertTrue(nonce)
        self.assertIn("'nonce-%s'" % nonce, csp)
        self.assertIn("script-src 'self' 'nonce-", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("base-uri 'self'", csp)
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertEqual(handler.headers.get("X-Content-Type-Options"), "nosniff")

    def test_non_reader_page_has_no_reader_csp(self):
        handler = self._make_html_handler()
        handler.render_string = lambda template_name, **vals: "rendered"
        handler.html_page("index.html")
        self.assertNotIn("Content-Security-Policy", handler.headers)

    def test_epubjs_template_scripts_have_nonce(self):
        handler = BaseHandler.__new__(BaseHandler)
        resources = os.path.join(ROOT, "webserver", "resources")
        env = handler.create_template_loader(resources)
        html = env.get_template("book/epubjs.html").render(
            RES="",
            IMG="",
            epub_dir="/1",
            book={"id": 1, "timestamp": ""},
            csp_nonce="test-nonce-123",
            is_ready=True,
        )
        self.assertEqual(html.count('nonce="test-nonce-123"'), 4)
        self.assertNotIn("<script src=", html.replace('nonce="test-nonce-123" src=', ""))

    def test_frontend_xss_sinks_removed(self):
        readtxt = os.path.join(ROOT, "app", "src", "pages", "book", "_bid", "readtxt.vue")
        with open(readtxt, encoding="utf-8") as fp:
            readtxt_html = fp.read()
        self.assertNotIn("v-html", readtxt_html)

        layout = os.path.join(ROOT, "app", "src", "layouts", "default.vue")
        with open(layout, encoding="utf-8") as fp:
            layout_html = fp.read()
        self.assertNotIn("v-html", layout_html)

        plugin = os.path.join(ROOT, "app", "src", "plugins", "mybooks.js")
        with open(plugin, encoding="utf-8") as fp:
            plugin_js = fp.read()
        self.assertNotIn("<br/>", plugin_js)


class TestEpubReaderSecurity(unittest.TestCase):
    def setUp(self):
        self.session = _new_session()
        _add_reader(self.session, 2, "alice")
        item = Item()
        item.book_id = 1
        item.collector_id = 2
        item.sole = False
        self.session.add(item)
        self.session.commit()

        fd, self.epub_path = tempfile.mkstemp(suffix=".epub")
        os.close(fd)
        self.addCleanup(os.remove, self.epub_path)
        self.contents = {
            "OEBPS/ch1.xhtml": b"<html><body><script>alert(1)</script></body></html>",
            "OEBPS/style.css": b"body{color:red}",
            "OEBPS/pic.png": b"\x89PNG\r\n\x1a\n",
            "OEBPS/app.js": b"alert(1)",
            "OEBPS/unknown.xyz": b"data",
            "OEBPS/pic.svg": b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
            "OEBPS/content.opf": b"<package/>",
            "OEBPS/toc.ncx": b"<ncx/>",
            "OEBPS/extra.xml": b"<root/>",
        }
        with zipfile.ZipFile(self.epub_path, "w") as zf:
            for name, data in self.contents.items():
                zf.writestr(name, data)

    def tearDown(self):
        self.session.close()

    def _handler(self):
        handler = sf.EpubReader.__new__(sf.EpubReader)
        handler.sqlite_session = self.session
        handler.current_user = _viewer(2)
        handler.admin_user = None
        handler.user_id = lambda: 2
        handler.db_lock = threading.RLock()
        handler.headers = {}
        handler.written = []
        handler.set_header = lambda k, v: handler.headers.__setitem__(k, v)
        handler.write = lambda chunk: handler.written.append(chunk)
        handler.finish = lambda: None
        handler.get_book = mock.Mock(return_value={"fmt_epub": self.epub_path})
        return handler

    def test_member_content_type_allowlist_and_document_csp(self):
        expected_types = {
            "OEBPS/ch1.xhtml": "application/xhtml+xml; charset=utf-8",
            "OEBPS/style.css": "text/css; charset=utf-8",
            "OEBPS/pic.png": "image/png",
            "OEBPS/app.js": "application/octet-stream",
            "OEBPS/unknown.xyz": "application/octet-stream",
            "OEBPS/pic.svg": "image/svg+xml",
            "OEBPS/content.opf": "application/oebps-package+xml",
            "OEBPS/toc.ncx": "application/x-dtbncx+xml",
            "OEBPS/extra.xml": "application/xml; charset=utf-8",
        }
        document_members = {
            "OEBPS/ch1.xhtml", "OEBPS/pic.svg", "OEBPS/content.opf",
            "OEBPS/toc.ncx", "OEBPS/extra.xml",
        }
        for member, expected in expected_types.items():
            handler = self._handler()
            with mock.patch.object(sf.BookAccessService, "share_read_granted", return_value=False):
                handler.get("1", member)
            self.assertEqual(handler.headers["Content-Type"], expected, member)
            self.assertEqual(handler.headers["Content-Length"], str(len(self.contents[member])), member)
            self.assertEqual(handler.headers["X-Content-Type-Options"], "nosniff", member)
            self.assertEqual(handler.written[0], self.contents[member], member)
            if member in document_members:
                csp = handler.headers.get("Content-Security-Policy", "")
                self.assertIn("sandbox allow-same-origin", csp, member)
                self.assertIn("script-src 'none'", csp, member)
                self.assertIn("object-src 'none'", csp, member)
            else:
                self.assertNotIn("Content-Security-Policy", handler.headers, member)

    def test_missing_member_returns_404(self):
        handler = self._handler()
        with mock.patch.object(sf.BookAccessService, "share_read_granted", return_value=False):
            with self.assertRaises(web.HTTPError) as ctx:
                handler.get("1", "OEBPS/nope.xhtml")
        self.assertEqual(ctx.exception.status_code, 404)


class TestTxtReadPlainText(unittest.TestCase):
    def setUp(self):
        fd, self.txt_path = tempfile.mkstemp(suffix=".txt")
        self.raw = "第一章\n<b>正文</b> & <script>alert(1)</script>"
        with os.fdopen(fd, "wb") as f:
            f.write(self.raw.encode("utf-8"))
        self.addCleanup(os.remove, self.txt_path)

    def test_returns_plain_text_not_html(self):
        handler = TxtRead.__new__(TxtRead)
        handler.request = mock.Mock(headers={})
        handler.write = mock.Mock()
        handler.finish = mock.Mock()
        handler.set_header = mock.Mock()
        handler.get_argument = lambda name, default="": {
            "start": "0", "end": "-1"}.get(name, default)
        handler.get_book = lambda bid, raise_exception=False: {
            "id": 7, "title": "测试书", "fmt_txt": self.txt_path}
        handler.current_user = None

        with mock.patch("webserver.handlers.book.BookAccessService") as access:
            access.guest_read_allowed.return_value = True
            access.share_read_granted.return_value = True
            asyncio.run(handler.get("7"))
        rsp = handler.write.call_args[0][0]
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["content"], self.raw)
        self.assertNotIn("<br>", rsp["content"])
        self.assertNotIn("&lt;", rsp["content"])


if __name__ == "__main__":
    unittest.main()
