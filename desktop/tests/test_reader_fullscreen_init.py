# -*- coding: utf-8 -*-
"""Checks for the desktop reader-window fullscreen shim.

The shim lives in ``desktop/src/reader-init.js`` and is embedded into the Tauri
shell by ``include_str!``. The wiring must use the all-frames variant: the
reader's own fullscreen shortcut is compiled out in the static MyReader build,
and the EPUB content lives in a child frame.
"""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent
READER_JS = DESKTOP / "src" / "reader-init.js"
MAIN_RS = DESKTOP / "src-tauri" / "src" / "main.rs"
NODE_HARNESS = HERE / "reader-init.test.cjs"


class ReaderFullscreenInitTest(unittest.TestCase):
    def test_script_is_embedded_and_injected_into_all_frames(self):
        self.assertTrue(READER_JS.is_file(), "desktop/src/reader-init.js is missing")
        self.assertGreater(READER_JS.stat().st_size, 0)
        source = MAIN_RS.read_text(encoding="utf-8")
        self.assertIn('include_str!("../../src/reader-init.js")', source)
        self.assertIn(".initialization_script_for_all_frames(READER_INIT_SCRIPT)", source)
        self.assertNotIn(".initialization_script(READER_INIT_SCRIPT)", source)

    def test_script_contract(self):
        source = READER_JS.read_text(encoding="utf-8")
        for needle in (
            "F11",
            "altKey",
            "requestFullscreen",
            "exitFullscreen",
            "isTrusted",
            "__MYBOOKS_READER_OWNS_FULLSCREEN__",
            "header-tools-end",
            "data-mybooks-fullscreen",
            "btn btn-ghost",
        ):
            self.assertIn(needle, source)

    def test_node_behavior(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        result = subprocess.run(
            [node, str(NODE_HARNESS), str(READER_JS)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("reader-init.test: ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
