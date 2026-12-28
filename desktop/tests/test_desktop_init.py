# -*- coding: utf-8 -*-
"""Checks for the desktop main-window page shim (target=_blank / nav toolbar).

The shim lives in ``desktop/src/desktop-init.js`` and is embedded into the Tauri
shell by ``include_str!``. Backend raw assets (e.g. the admin books cover link
``/get/cover/<id>.jpg``) must open in a separate preview window instead of
replacing the main window, otherwise the user cannot get back.
"""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent
INIT_JS = DESKTOP / "src" / "desktop-init.js"
MAIN_RS = DESKTOP / "src-tauri" / "src" / "main.rs"
NODE_HARNESS = HERE / "desktop-init.test.cjs"


class DesktopInitTest(unittest.TestCase):
    def test_script_is_embedded_in_main_window(self):
        self.assertTrue(INIT_JS.is_file(), "desktop/src/desktop-init.js is missing")
        source = MAIN_RS.read_text(encoding="utf-8")
        self.assertIn('include_str!("../../src/desktop-init.js")', source)
        self.assertIn(".initialization_script(PAGE_INIT_SCRIPT)", source)

    def test_preview_window_wiring(self):
        source = MAIN_RS.read_text(encoding="utf-8")
        self.assertIn("fn is_preview_asset_path(", source)
        self.assertIn("fn is_preview_url(", source)
        self.assertIn("fn open_preview_window(", source)
        self.assertIn("fn handle_new_window(", source)
        self.assertIn("open_preview_window(&app, url)", source)
        script = INIT_JS.read_text(encoding="utf-8")
        for needle in ("previewAssetPath", "/get/", "/read/", "window.open = function"):
            self.assertIn(needle, script)

    def test_download_reveal_wiring(self):
        source = MAIN_RS.read_text(encoding="utf-8")
        self.assertIn("fn handle_download_event(", source)
        self.assertIn("fn reveal_downloaded_file(", source)
        self.assertIn("fn spawn_reveal(", source)
        self.assertIn("fn reveal_target(", source)
        wiring = ".on_download(|webview, event| handle_download_event(webview.label(), event))"
        # 主窗口、阅读窗口、预览窗口都挂统一下载完成回调
        self.assertGreaterEqual(source.count(wiring), 3)

    def test_node_behavior(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        result = subprocess.run(
            [node, str(NODE_HARNESS), str(INIT_JS)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("desktop-init.test: ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
