#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""mybooks.top 工具商店客户端 —— ToolboxStoreClient

`mybooks.top/toolbox/` 是一个纯静态文件服务（结构见 `poxenstudio/toolbox_store` 仓库），"检查更新"直接在这份
索引里按 `tool_id` 比对 `latest_revision`，不需要单独的查询接口；索引和文件默认从 mybooks.top
获取，请求失败时回退到 jsDelivr 镜像。

工具商店对所有部署始终开启，不再提供设置开关；旧配置里残留的
`ENABLE_TOOLBOX_STORE=False` 会被忽略。
"""
import hashlib
import logging
import os
import tempfile
import time
from urllib.parse import urlparse

import requests

from webserver.i18n import _
from webserver.version import VERSION

# 索引缓存 TTL（秒）：管理员打开 /admin/toolbox 时不必每次都请求外网
INDEX_CACHE_TTL = 60 * 60
ALLOWED_HOST = "mybooks.top"
STORE_BASE_URL = "https://mybooks.top/toolbox/"
MIRROR_BASE_URL = "https://gcore.jsdelivr.net/gh/PoxenStudio/mybooks_tools@main/"
INDEX_FILENAME = "fulllist.json"


def _is_allowed_url(url: str) -> bool:
    return isinstance(url, str) and (url.startswith(STORE_BASE_URL) or url.startswith(MIRROR_BASE_URL))


def _mirror_url(url: str) -> str:
    if url.startswith(STORE_BASE_URL):
        return MIRROR_BASE_URL + url[len(STORE_BASE_URL):]
    return url


def _store_url(url: str) -> str:
    if isinstance(url, str) and url.startswith(MIRROR_BASE_URL):
        return STORE_BASE_URL + url[len(MIRROR_BASE_URL):]
    return url


class ToolboxStoreError(Exception):
    """商店请求失败（网络错误、非 200、sha256 校验失败等），供上层 handler 捕获后转成友好错误。"""


class ToolboxStoreClient:
    # mybooks.top/toolbox/ 是静态文件服务，fulllist.json 就是完整商店索引，见
    # poxenstudio/toolbox_store 仓库的发布工具（生成 fulllist.json + logos/*.png）。
    INDEX_URL = STORE_BASE_URL + INDEX_FILENAME
    MIRROR_INDEX_URL = MIRROR_BASE_URL + INDEX_FILENAME
    INDEX_SOURCES = [INDEX_URL, MIRROR_INDEX_URL]

    def __init__(self):
        self.headers = {"MyBooks-Client": f"MyBooks/{VERSION}"}

    def get_index(self) -> list:
        """返回商店当前可安装的全部工具列表（`fulllist.json` 的 `tools` 数组）。

        条目的 `icon_url`/`download_url` 必须是 `mybooks.top/toolbox/` 或 jsDelivr 镜像下的地址，
        否则整条丢弃并记日志。
        """
        last_error = None
        for url in self.INDEX_SOURCES:
            try:
                logging.debug("[ToolboxStore] requesting index from %s", url)
                resp = requests.get(url, headers=self.headers, timeout=(5, 30), verify=True)
                resp.raise_for_status()
                payload = resp.json()
                tools = payload.get("tools") if isinstance(payload, dict) else None
                if not isinstance(tools, list):
                    raise ValueError("invalid toolbox index format")
                result = []
                for entry in tools:
                    if not isinstance(entry, dict):
                        continue
                    if not _is_allowed_url(entry.get("download_url")) or not _is_allowed_url(entry.get("icon_url")):
                        logging.warning(
                            "[ToolboxStore] 忽略 tool_id=%s：icon_url/download_url 不在 %s 域名下",
                            entry.get("tool_id"), ALLOWED_HOST,
                        )
                        continue
                    if url == self.MIRROR_INDEX_URL:
                        entry = dict(entry)
                        entry["icon_url"] = _mirror_url(entry["icon_url"])
                        entry["download_url"] = _mirror_url(entry["download_url"])
                    result.append(entry)
                return result
            except Exception as err:
                last_error = err
                logging.debug("[ToolboxStore] get_index failed from %s: %s", url, err)
        logging.warning("[ToolboxStore] get_index failed from all sources: %s", last_error)
        return []

    def download(self, download_url: str, expected_sha256: str) -> str:
        if not expected_sha256:
            raise ToolboxStoreError(_("商店索引缺少 sha256 校验码，拒绝安装"))
        store_url = _store_url(download_url)
        if not _is_allowed_url(store_url):
            raise ToolboxStoreError(_("下载地址不在 %s 域名下，已拒绝") % ALLOWED_HOST)

        suffix = os.path.splitext(urlparse(store_url).path)[1].lower()
        if suffix not in (".zip", ".7z"):
            suffix = ".zip"
        mirror_url = _mirror_url(store_url)
        if mirror_url == store_url:
            urls = [store_url]
        elif isinstance(download_url, str) and download_url.startswith(MIRROR_BASE_URL):
            urls = [mirror_url, store_url]
        else:
            urls = [store_url, mirror_url]
        fd, path = tempfile.mkstemp(prefix="mybooks_tool_store_", suffix=suffix)
        os.close(fd)
        try:
            last_error = None
            for url in urls:
                logging.debug("[ToolboxStore] downloading package from %s", url)
                try:
                    with open(path, "wb") as f:
                        with requests.get(
                            url, headers=self.headers, timeout=(5, 60), stream=True, verify=True
                        ) as resp:
                            resp.raise_for_status()
                            for chunk in resp.iter_content(chunk_size=8192):
                                if chunk:
                                    f.write(chunk)

                    actual = _sha256_of(path)
                    if actual.lower() != expected_sha256.lower():
                        raise ToolboxStoreError(_("下载文件的 sha256 校验失败，已拒绝安装"))
                    return path
                except Exception as err:
                    last_error = err
                    logging.debug("[ToolboxStore] download failed from %s: %s", url, err)

            raise ToolboxStoreError(_("下载失败：%s") % last_error) from last_error
        except Exception as err:
            _remove_quietly(path)
            logging.warning("[ToolboxStore] download failed: %s", err)
            if isinstance(err, ToolboxStoreError):
                raise
            raise ToolboxStoreError(_("下载失败：%s") % err) from err


def _sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _remove_quietly(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


_index_cache = {"tools": [], "ts": 0.0}


def get_cached_index(force: bool = False) -> list:
    """带 TTL 缓存的商店索引。"""
    now = time.time()
    if force or not _index_cache["tools"] or now - _index_cache["ts"] > INDEX_CACHE_TTL:
        _index_cache["tools"] = ToolboxStoreClient().get_index()
        _index_cache["ts"] = now
    return _index_cache["tools"]


def find_in_index(tool_id: str) -> dict:
    """从缓存索引里按 tool_id 查找一条记录，找不到返回空 dict。"""
    for entry in get_cached_index():
        if entry.get("tool_id") == tool_id:
            return entry
    return {}
