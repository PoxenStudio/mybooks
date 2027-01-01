# -*- coding: utf-8 -*-
"""ToolboxStoreClient 单元测试（M5 milestone）。

覆盖 document/Toolbox_Dynamic_Design.md 3.4 / 3.4.1 节：
- 工具商店始终开启，旧配置里残留的 `ENABLE_TOOLBOX_STORE=False` 会被忽略。
- 走真实请求路径（用 mock 替身，不打真实网络，请求的是 mybooks.top/toolbox/ 静态文件服务
  的 fulllist.json），并且 sha256 校验失败时拒绝安装。
"""
import hashlib
import unittest
from unittest.mock import MagicMock, patch

from webserver.loader import get_settings
from webserver.services import toolbox_store
from webserver.services.toolbox_store import ToolboxStoreClient, ToolboxStoreError

CONF = get_settings()


class TestStoreEnabled(unittest.TestCase):
    """商店始终开启：走真实请求路径（mock 掉 requests）。"""

    VALID_ENTRY = {
        "tool_id": "demo_tool",
        "latest_revision": "0.2.0",
        "icon_url": "https://mybooks.top/toolbox/logos/demo_tool.png",
        "download_url": "https://mybooks.top/toolbox/files/favorite/demo_tool-0.2.0.zip",
    }

    @patch("requests.get")
    def test_get_index_returns_tools_list(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"tools": [self.VALID_ENTRY]}
        mock_get.return_value = mock_resp

        tools = ToolboxStoreClient().get_index()
        self.assertEqual(tools, [self.VALID_ENTRY])
        mock_get.assert_called_once()
        self.assertEqual(mock_get.call_args.args[0], ToolboxStoreClient.INDEX_URL)

    @patch("requests.get")
    def test_get_index_returns_empty_on_error(self, mock_get):
        mock_get.side_effect = Exception("network down")
        self.assertEqual(ToolboxStoreClient().get_index(), [])

    @patch("requests.get")
    def test_get_index_retries_mirror_after_store_error(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"tools": [self.VALID_ENTRY]}
        mock_get.side_effect = [Exception("store down"), mock_resp]

        self.assertEqual(
            ToolboxStoreClient().get_index(),
            [
                {
                    **self.VALID_ENTRY,
                    "icon_url": toolbox_store.MIRROR_BASE_URL + "logos/demo_tool.png",
                    "download_url": toolbox_store.MIRROR_BASE_URL
                    + "files/favorite/demo_tool-0.2.0.zip",
                }
            ],
        )
        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list],
            [ToolboxStoreClient.INDEX_URL, ToolboxStoreClient.MIRROR_INDEX_URL],
        )
        self.assertEqual(self.VALID_ENTRY["icon_url"], "https://mybooks.top/toolbox/logos/demo_tool.png")

    @patch("requests.get")
    def test_get_index_drops_entries_with_untrusted_host(self, mock_get):
        untrusted = dict(self.VALID_ENTRY, download_url="https://evil.example.com/demo_tool.zip")
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"tools": [untrusted, self.VALID_ENTRY]}
        mock_get.return_value = mock_resp

        tools = ToolboxStoreClient().get_index()
        self.assertEqual(tools, [self.VALID_ENTRY])

    @patch("requests.get")
    def test_get_index_drops_entries_with_untrusted_icon_host(self, mock_get):
        untrusted = dict(self.VALID_ENTRY, icon_url="https://evil.example.com/demo_tool.png")
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"tools": [untrusted]}
        mock_get.return_value = mock_resp

        self.assertEqual(ToolboxStoreClient().get_index(), [])

    def test_download_requires_sha256(self):
        with self.assertRaises(ToolboxStoreError):
            ToolboxStoreClient().download("https://mybooks.top/toolbox/files/favorite/demo.zip", "")

    def test_download_rejects_untrusted_host(self):
        with self.assertRaises(ToolboxStoreError):
            ToolboxStoreClient().download("https://evil.example.com/demo.zip", "0" * 64)

    @patch("requests.get")
    def test_download_verifies_sha256_and_returns_path(self, mock_get):
        content = b"fake zip bytes"
        expected_sha256 = hashlib.sha256(content).hexdigest()

        mock_resp = MagicMock()
        mock_resp.iter_content.return_value = [content]
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False
        mock_get.return_value = mock_resp

        path = ToolboxStoreClient().download("https://mybooks.top/toolbox/files/favorite/demo.zip", expected_sha256)
        try:
            with open(path, "rb") as f:
                self.assertEqual(f.read(), content)
            self.assertEqual(
                mock_get.call_args.args[0],
                "https://mybooks.top/toolbox/files/favorite/demo.zip",
            )
        finally:
            import os
            if os.path.exists(path):
                os.remove(path)

    @patch("requests.get")
    def test_download_retries_mirror_after_store_error(self, mock_get):
        content = b"fallback zip bytes"
        expected_sha256 = hashlib.sha256(content).hexdigest()
        fallback_resp = MagicMock()
        fallback_resp.iter_content.return_value = [content]
        fallback_resp.__enter__.return_value = fallback_resp
        fallback_resp.__exit__.return_value = False
        mock_get.side_effect = [Exception("store down"), fallback_resp]

        path = ToolboxStoreClient().download(
            "https://mybooks.top/toolbox/files/favorite/demo.zip", expected_sha256
        )
        try:
            with open(path, "rb") as f:
                self.assertEqual(f.read(), content)
            self.assertEqual(
                [call.args[0] for call in mock_get.call_args_list],
                [
                    "https://mybooks.top/toolbox/files/favorite/demo.zip",
                    toolbox_store.MIRROR_BASE_URL + "files/favorite/demo.zip",
                ],
            )
        finally:
            import os
            if os.path.exists(path):
                os.remove(path)

    @patch("requests.get")
    def test_download_accepts_mirrored_url_from_fallback_index(self, mock_get):
        content = b"mirror zip bytes"
        expected_sha256 = hashlib.sha256(content).hexdigest()
        index_resp = MagicMock()
        index_resp.json.return_value = {"tools": [self.VALID_ENTRY]}
        pkg_resp = MagicMock()
        pkg_resp.iter_content.return_value = [content]
        pkg_resp.__enter__.return_value = pkg_resp
        pkg_resp.__exit__.return_value = False
        mock_get.side_effect = [Exception("store down"), index_resp, pkg_resp]

        entry = ToolboxStoreClient().get_index()[0]
        path = ToolboxStoreClient().download(entry["download_url"], expected_sha256)
        try:
            with open(path, "rb") as f:
                self.assertEqual(f.read(), content)
            self.assertEqual(
                [call.args[0] for call in mock_get.call_args_list],
                [
                    ToolboxStoreClient.INDEX_URL,
                    ToolboxStoreClient.MIRROR_INDEX_URL,
                    toolbox_store.MIRROR_BASE_URL + "files/favorite/demo_tool-0.2.0.zip",
                ],
            )
        finally:
            import os
            if os.path.exists(path):
                os.remove(path)

    @patch("requests.get")
    def test_download_retries_mirror_after_store_checksum_mismatch(self, mock_get):
        content = b"mirror zip bytes"
        expected_sha256 = hashlib.sha256(content).hexdigest()
        stale_resp = MagicMock()
        stale_resp.iter_content.return_value = [b"stale zip bytes"]
        stale_resp.__enter__.return_value = stale_resp
        stale_resp.__exit__.return_value = False
        fresh_resp = MagicMock()
        fresh_resp.iter_content.return_value = [content]
        fresh_resp.__enter__.return_value = fresh_resp
        fresh_resp.__exit__.return_value = False
        mock_get.side_effect = [stale_resp, fresh_resp]

        path = ToolboxStoreClient().download(
            "https://mybooks.top/toolbox/files/favorite/demo.zip", expected_sha256
        )
        try:
            with open(path, "rb") as f:
                self.assertEqual(f.read(), content)
            self.assertEqual(
                [call.args[0] for call in mock_get.call_args_list],
                [
                    "https://mybooks.top/toolbox/files/favorite/demo.zip",
                    toolbox_store.MIRROR_BASE_URL + "files/favorite/demo.zip",
                ],
            )
        finally:
            import os
            if os.path.exists(path):
                os.remove(path)

    @patch("requests.get")
    def test_download_rejects_sha256_mismatch(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.iter_content.return_value = [b"fake zip bytes"]
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False
        mock_get.return_value = mock_resp

        with self.assertRaises(ToolboxStoreError):
            ToolboxStoreClient().download("https://mybooks.top/toolbox/files/favorite/demo.zip", "0" * 64)


class TestIndexCache(unittest.TestCase):
    """get_cached_index() / find_in_index() 的 TTL 缓存。"""

    def setUp(self):
        toolbox_store._index_cache = {"tools": [], "ts": 0.0}

    def tearDown(self):
        toolbox_store._index_cache = {"tools": [], "ts": 0.0}

    @patch.object(ToolboxStoreClient, "get_index")
    def test_cache_reused_within_ttl(self, mock_get_index):
        mock_get_index.return_value = [{"tool_id": "demo_tool"}]

        first = toolbox_store.get_cached_index()
        second = toolbox_store.get_cached_index()

        self.assertEqual(first, [{"tool_id": "demo_tool"}])
        self.assertEqual(second, first)
        mock_get_index.assert_called_once()

    @patch.object(ToolboxStoreClient, "get_index")
    def test_force_refresh_bypasses_cache(self, mock_get_index):
        mock_get_index.return_value = [{"tool_id": "demo_tool"}]
        toolbox_store.get_cached_index()
        toolbox_store.get_cached_index(force=True)
        self.assertEqual(mock_get_index.call_count, 2)

    @patch.object(ToolboxStoreClient, "get_index")
    def test_find_in_index_matches_tool_id(self, mock_get_index):
        mock_get_index.return_value = [
            {"tool_id": "demo_tool", "download_url": "https://x/demo.zip"},
            {"tool_id": "other_tool"},
        ]
        entry = toolbox_store.find_in_index("demo_tool")
        self.assertEqual(entry["download_url"], "https://x/demo.zip")
        self.assertEqual(toolbox_store.find_in_index("missing"), {})


class TestStoreAlwaysEnabled(unittest.TestCase):
    """商店始终开启：旧配置里残留的 ENABLE_TOOLBOX_STORE=False 不再生效。"""

    @patch("requests.get")
    def test_legacy_disabled_config_is_ignored(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"tools": [TestStoreEnabled.VALID_ENTRY]}
        mock_get.return_value = mock_resp
        old = CONF.get("ENABLE_TOOLBOX_STORE")
        had = "ENABLE_TOOLBOX_STORE" in CONF
        CONF["ENABLE_TOOLBOX_STORE"] = False
        try:
            tools = ToolboxStoreClient().get_index()
            self.assertEqual(tools[0]["icon_url"], "https://mybooks.top/toolbox/logos/demo_tool.png")
            mock_get.assert_called_once()
        finally:
            if had:
                CONF["ENABLE_TOOLBOX_STORE"] = old
            else:
                CONF.pop("ENABLE_TOOLBOX_STORE", None)


if __name__ == "__main__":
    unittest.main()
