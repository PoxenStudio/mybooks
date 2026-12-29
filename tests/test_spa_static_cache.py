#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""SpaStaticHandler 缓存头：升级后不能继续命中旧 SPA HTML / 旧前端 chunk。"""

import os
import shutil
import tempfile
import unittest

from tornado import web
from tornado.testing import AsyncHTTPTestCase

from webserver.handlers.static_files import SpaStaticHandler


class TestSpaStaticHandlerCacheControl(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        for rel in ("index.html", "admin/settings/index.html", "_nuxt/entry-abc123.js", "logo/favicon.ico"):
            path = os.path.join(self.tmpdir, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("<!-- test -->" if rel.endswith(".html") else "test")
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return web.Application([
            (r"/(.*)", SpaStaticHandler, {"path": self.tmpdir, "default_filename": "index.html"}),
        ])

    def test_spa_html_revalidates(self):
        for path in ("/", "/admin/settings/", "/index.html"):
            resp = self.fetch(path)
            self.assertEqual(200, resp.code, path)
            self.assertEqual("no-cache", resp.headers.get("Cache-Control"), path)

    def test_missing_slash_redirect_still_revalidates(self):
        resp = self.fetch("/admin/settings")
        self.assertEqual(200, resp.code)
        self.assertEqual("no-cache", resp.headers.get("Cache-Control"))

    def test_hashed_nuxt_assets_stay_immutable(self):
        resp = self.fetch("/_nuxt/entry-abc123.js")
        self.assertEqual(200, resp.code)
        self.assertEqual(
            "public, max-age=31536000, immutable",
            resp.headers.get("Cache-Control"),
        )

    def test_other_assets_revalidate(self):
        resp = self.fetch("/logo/favicon.ico")
        self.assertEqual(200, resp.code)
        self.assertEqual("no-cache", resp.headers.get("Cache-Control"))


if __name__ == "__main__":
    unittest.main()
