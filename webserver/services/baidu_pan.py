#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""百度网盘导入：Cookie 分享适配层、OAuth 下载编排与后台任务服务。"""

import concurrent.futures
import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import traceback
import urllib.parse

import requests

from webserver import constants, loader
from webserver.i18n import _
from webserver.models import ScanFile
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.baidu_pan_open import (
    BaiduPanOpenClient,
    DownloadCancelled,
    app_dir,
    normalize_app_dir,
    transfer_root,
)
from webserver.services.netdisk_provider import NetdiskError, resolve_provider
from webserver.services.scan_service import ImportOptions, ScanService

CONF = loader.get_settings()

MEGA_BYTES = 1024 * 1024
GIGA_BYTES = 1024 * 1024 * 1024
PAN_HOST = "pan.baidu.com"

DOWNLOAD_WORKERS = 2
MAX_DEPTH = 20
MAX_DIRS = 500
TRANSFER_BATCH = 999
REQUEST_TIMEOUT = 30
DOWNLOAD_TIMEOUT = 300
DOWNLOAD_RETRY = 3
LIST_PAGE_SIZE = 100
IMPORT_START_TIMEOUT = 60
IMPORT_WAIT_TIMEOUT = 30 * 60
TRANSFER_VISIBLE_TIMEOUT = 60
TASK_TIMEOUT = 2 * 3600
STALE_TEMP_SECONDS = 24 * 3600
SHARE_SESSION_TTL = 10 * 60
SHARE_SESSION_LIMIT = 64

_UA = constants.CHROME_HEADERS["User-Agent"]
_PCS_UA = "netdisk"
_SURL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_PWD_RE = re.compile(r"^[A-Za-z0-9]{4}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_BDSTOKEN_RE = re.compile(r'"bdstoken"\s*:\s*"([0-9A-Za-z]+)"')
_BDSTOKEN_ALT_RE = re.compile(r"bdstoken=([0-9A-Za-z]+)")

ERRNO_CODES = {
    -9: "baidu_pan.password_wrong",
    -7: "baidu_pan.share_not_found",
    -8: "baidu_pan.share_expired",
    -19: "baidu_pan.risk_control",
    -62: "baidu_pan.risk_control",
    -32: "baidu_pan.cloud_no_space",
    130: "baidu_pan.too_many_files",
    132: "baidu_pan.risk_control",
    105: "baidu_pan.share_not_found",
    31041: "baidu_pan.login_failed",
    31042: "baidu_pan.login_failed",
    31326: "baidu_pan.download_failed",
    31360: "baidu_pan.download_failed",
}


BaiduPanError = NetdiskError
_Cancelled = DownloadCancelled


def _as_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _errno_of(data):
    try:
        value = data.get("errno")
        if value is None:
            value = data.get("error_code", 0)
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _raise_errno(data, default_code, default_msg=""):
    errno = _errno_of(data)
    if errno == 0:
        return data
    code = ERRNO_CODES.get(errno, default_code)
    msg = str(data.get("show_msg") or data.get("err_msg") or data.get("errmsg") or default_msg or code)
    logging.error("[BAIDU_PAN] errno=%s code=%s msg=%s", errno, code, msg)
    raise BaiduPanError(code, msg)


def parse_share_url(raw):
    text = (raw or "").strip()
    if not text:
        raise BaiduPanError("baidu_pan.invalid_url", _("请输入百度网盘分享链接"))
    if "://" not in text:
        text = "https://" + text
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        raise BaiduPanError("baidu_pan.invalid_url", _("链接格式不正确"))
    if (parsed.hostname or "").lower() != PAN_HOST or parsed.port:
        raise BaiduPanError("baidu_pan.invalid_url", _("只支持 pan.baidu.com 的分享链接"))

    query = urllib.parse.parse_qs(parsed.query)
    pwd = (query.get("pwd") or query.get("password") or [""])[0].strip()
    if not pwd and parsed.fragment:
        frag = parsed.fragment.strip()
        pwd = frag[4:].strip() if frag.lower().startswith("pwd=") else frag.strip()

    path = parsed.path or ""
    if path.startswith("/s/"):
        segment = path[3:].strip("/")
    elif path.rstrip("/") == "/share/init":
        segment = (query.get("surl") or [""])[0].strip()
    else:
        raise BaiduPanError("baidu_pan.invalid_url", _("链接不是百度网盘分享链接"))

    if not segment or not _SURL_RE.match(segment):
        raise BaiduPanError("baidu_pan.invalid_url", _("链接中的分享标识不合法"))
    shorturl = segment
    surl = segment[1:] if segment.startswith("1") else segment
    if not surl:
        raise BaiduPanError("baidu_pan.invalid_url", _("链接中的分享标识不合法"))
    if pwd and not _PWD_RE.match(pwd):
        raise BaiduPanError("baidu_pan.invalid_url", _("提取码应为 4 位字母或数字"))
    return surl, shorturl, pwd


def normalize_share_url(shorturl):
    return "https://pan.baidu.com/s/%s" % shorturl


def parse_cookie(raw):
    cookies = {}
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        if key:
            cookies[key] = value.strip()
    return cookies


def sanitize_component(name):
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _CONTROL_RE.sub("", name).strip().strip(".")
    if not name or name in (".", ".."):
        return "unnamed"
    base, ext = os.path.splitext(name)
    if len(name.encode("utf-8")) <= 200:
        return name
    keep = max(200 - len(ext.encode("utf-8")), 1)
    base = base.encode("utf-8")[:keep].decode("utf-8", "ignore")
    return base + ext


def relative_parts(remote_path):
    return [sanitize_component(p) for p in (remote_path or "").split("/") if p]


def is_ebook_file(name):
    if "." not in (name or ""):
        return False
    return name.rsplit(".", 1)[-1].lower() in constants.SUPPORTED_EBOOK_FORMATS


def normalize_share_dir(raw):
    path = (raw or "").strip() or "/"
    if not path.startswith("/"):
        path = "/" + path
    parts = [p for p in path.split("/") if p]
    if any(p in (".", "..") for p in parts) or len(path) > 1024:
        raise BaiduPanError("baidu_pan.invalid_dir", _("目录路径不合法"))
    return "/" + "/".join(parts)


def normalize_share_path(raw):
    text = (raw or "").strip()
    if not text.startswith("/") or len(text) > 1024:
        return ""
    parts = [p for p in text.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return ""
    return "/" + "/".join(parts)


def _config_int(key, default, minimum, maximum):
    try:
        value = int(CONF.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


_share_sessions = {}
_share_lock = threading.Lock()
_share_roots = {}
_share_roots_lock = threading.Lock()


def clear_share_sessions():
    with _share_lock:
        _share_sessions.clear()
    with _share_roots_lock:
        _share_roots.clear()


def _share_root_get(shareid):
    with _share_roots_lock:
        entry = _share_roots.get(str(shareid))
        if entry and entry["expires_at"] > time.time():
            return entry["prefix"]
    return None


def _share_root_put(shareid, prefix):
    with _share_roots_lock:
        if len(_share_roots) > SHARE_SESSION_LIMIT:
            _share_roots.clear()
        _share_roots[str(shareid)] = {
            "prefix": prefix,
            "expires_at": time.time() + SHARE_SESSION_TTL,
        }


def _share_cache_key(normalized, pwd):
    raw = "%s|%s" % (normalized, pwd or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _share_cache_get(key):
    now = time.time()
    with _share_lock:
        for stale in [k for k, v in _share_sessions.items() if v["expires_at"] <= now]:
            _share_sessions.pop(stale, None)
        entry = _share_sessions.get(key)
        return dict(entry) if entry else None


def _share_cache_put(key, shareid, uk, randsk, normalized):
    with _share_lock:
        _share_sessions[key] = {
            "shareid": shareid,
            "uk": uk,
            "randsk": randsk or "",
            "normalized": normalized,
            "expires_at": time.time() + SHARE_SESSION_TTL,
        }
        while len(_share_sessions) > SHARE_SESSION_LIMIT:
            oldest = min(_share_sessions, key=lambda k: _share_sessions[k]["expires_at"])
            _share_sessions.pop(oldest, None)


def apply_share_randsk(client, randsk):
    client.randsk = randsk or ""
    if client.randsk:
        client.session.cookies.set("BDCLND", client.randsk, domain=".baidu.com")


def resolve_share_session(client, url, pwd, check_login=False):
    surl, shorturl, url_pwd = parse_share_url(url)
    pwd = (pwd or "").strip() or url_pwd
    normalized = normalize_share_url(shorturl)
    key = _share_cache_key(normalized, pwd)
    cached = _share_cache_get(key)
    if cached:
        apply_share_randsk(client, cached["randsk"])
        logging.info("[BAIDU_PAN] share session cache hit shareid=%s", cached["shareid"])
        return normalized, {"shareid": cached["shareid"], "uk": cached["uk"]}
    if check_login:
        client.check_login()
    info = client.shorturl_info(shorturl)
    need_password = bool(info.get("need_password")) or bool(info.get("passcode"))
    randsk = ""
    if need_password:
        if not pwd:
            raise BaiduPanError("baidu_pan.password_required", _("该分享需要提取码"))
        randsk = client.verify(surl, pwd) or ""
    shareid = info.get("shareid")
    uk = info.get("uk")
    if not shareid or not uk:
        raise BaiduPanError("baidu_pan.share_not_found", _("无法获取分享信息"))
    _share_cache_put(key, shareid, uk, randsk, normalized)
    logging.info("[BAIDU_PAN] share session cached shareid=%s", shareid)
    return normalized, {"shareid": shareid, "uk": uk}


class BaiduPanClient(object):
    BASE = "https://pan.baidu.com"
    PCS = "https://pcs.baidu.com/rest/2.0/pcs"

    def __init__(self, cookie):
        self.cookies = parse_cookie(cookie)
        if not self.cookies.get("BDUSS") or not self.cookies.get("STOKEN"):
            raise BaiduPanError("baidu_pan.cookie_invalid", _("登录信息缺少 BDUSS 或 STOKEN"))
        self.timeout = REQUEST_TIMEOUT
        self._bdstoken = ""
        self.randsk = ""
        self.session = requests.Session()
        for key, value in self.cookies.items():
            if key.upper() == "BDCLND":
                continue
            self.session.cookies.set(key, value, domain=".baidu.com")
        self.session.headers.update({
            "User-Agent": _UA,
            "Referer": "https://pan.baidu.com/",
            "Accept": "application/json, text/plain, */*",
        })

    def _request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.timeout)
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as err:
            logging.error("[BAIDU_PAN] request error: %s %s: %s", method, url.split("?")[0], err)
            raise BaiduPanError("baidu_pan.login_failed", _("无法连接百度网盘，请检查网络后重试"))
        logging.debug("[BAIDU_PAN] %s %s -> %s", method, url.split("?")[0], resp.status_code)
        return resp

    def _json(self, method, url, default_code, **kwargs):
        resp = self._request(method, url, **kwargs)
        try:
            data = resp.json()
        except ValueError:
            logging.error("[BAIDU_PAN] non-json response from %s", url.split("?")[0])
            raise BaiduPanError(default_code, _("百度网盘返回了无法解析的内容"))
        return _raise_errno(data, default_code)

    def bdstoken(self):
        if self._bdstoken:
            return self._bdstoken
        try:
            resp = self._request("GET", self.BASE + "/disk/home")
            match = _BDSTOKEN_RE.search(resp.text) or _BDSTOKEN_ALT_RE.search(resp.text)
            if match:
                self._bdstoken = match.group(1)
        except BaiduPanError:
            pass
        return self._bdstoken

    def check_login(self):
        try:
            data = self._json(
                "GET", self.BASE + "/api/quota", "baidu_pan.login_failed",
                params={"checkfree": 1, "checkexpire": 1},
            )
        except BaiduPanError:
            logging.error("[BAIDU_PAN] login check failed, cookie may be expired")
            raise BaiduPanError("baidu_pan.login_failed", _("百度网盘登录信息已失效，请重新复制 BDUSS 与 STOKEN 后重试"))
        logging.debug("[BAIDU_PAN] login ok, used=%s", data.get("used"))
        return data

    def quota(self):
        data = self._json(
            "GET", self.PCS + "/quota", "baidu_pan.login_failed",
            params={"method": "info", "app_id": 778750},
            headers={"User-Agent": _PCS_UA},
        )
        return {"quota": int(data.get("quota") or 0), "used": int(data.get("used") or 0)}

    def shorturl_info(self, shorturl):
        resp = self._request(
            "GET", self.BASE + "/api/shorturlinfo",
            params={
                "shorturl": shorturl, "web": 1, "app_id": 250528,
                "channel": "chunlei", "clienttype": 0,
            },
        )
        try:
            payload = resp.json()
        except ValueError:
            raise BaiduPanError("baidu_pan.share_not_found", _("百度网盘返回了无法解析的内容"))
        if _errno_of(payload) == -9:
            payload["need_password"] = True
            return payload
        _raise_errno(payload, "baidu_pan.share_not_found")
        return payload

    def verify(self, surl, pwd):
        data = self._json(
            "POST", self.BASE + "/share/verify", "baidu_pan.password_wrong",
            params={
                "surl": surl, "t": int(time.time() * 1000), "channel": "chunlei",
                "web": 1, "app_id": 250528, "clienttype": 0,
            },
            data={"pwd": pwd},
        )
        randsk = data.get("randsk") or ""
        if randsk:
            self.randsk = randsk
            self.session.cookies.set("BDCLND", randsk, domain=".baidu.com")
        return randsk

    def _sekey(self):
        if not self.randsk:
            return ""
        return urllib.parse.unquote(self.randsk)

    def list_share(self, shareid, uk, dir_path="/", page=1, num=LIST_PAGE_SIZE):
        params = {
            "uk": uk, "shareid": shareid, "order": "other", "desc": 1,
            "showempty": 0, "web": 1, "page": page, "num": num, "dir": dir_path,
            "t": int(time.time() * 1000), "channel": "chunlei",
            "app_id": 250528, "clienttype": 0,
        }
        token = self.bdstoken()
        if token:
            params["bdstoken"] = token
        if dir_path in ("", "/"):
            params["root"] = 1
        if self.randsk:
            params["sekey"] = self._sekey()
        resp = self._request("GET", self.BASE + "/share/list", params=params)
        try:
            data = resp.json()
        except ValueError:
            raise BaiduPanError("baidu_pan.login_failed", _("百度网盘返回了无法解析的内容"))
        if _errno_of(data) == 2:
            logging.error("[BAIDU_PAN] share/list errno=2, cookie likely expired")
            raise BaiduPanError("baidu_pan.login_failed", _("百度返回“链接出错了”，请确认链接可在浏览器打开，并更新 Cookie 后重试"))
        _raise_errno(data, "baidu_pan.login_failed")
        return data.get("list") or []

    def transfer(self, shareid, from_uk, fs_ids, target_dir):
        params = {
            "shareid": shareid, "from": from_uk, "ondup": "newcopy", "async": 1,
            "channel": "chunlei", "web": 1, "app_id": 250528, "clienttype": 0,
        }
        if self.randsk:
            params["sekey"] = self._sekey()
        token = self.bdstoken()
        if token:
            params["bdstoken"] = token
        self._json(
            "POST", self.BASE + "/share/transfer", "baidu_pan.download_failed",
            params=params,
            data={"fsidlist": json.dumps([int(x) for x in fs_ids]), "path": target_dir},
        )
        logging.info("[BAIDU_PAN] transferred %d files to %s", len(fs_ids), target_dir)

    def remove(self, cloud_path):
        token = self.bdstoken()
        params = {"opera": "delete", "async": 1, "channel": "chunlei",
                  "web": 1, "app_id": 250528, "clienttype": 0}
        if token:
            params["bdstoken"] = token
        try:
            resp = self._request(
                "POST", self.BASE + "/api/filemanager", params=params,
                data={"filelist": json.dumps([cloud_path]), "async": 1},
            )
            if _errno_of(resp.json()) == 0:
                return True
        except Exception as err:
            logging.warning("[BAIDU_PAN] delete via filemanager failed: %s", err)
        try:
            self._request(
                "POST", self.PCS + "/file",
                params={"method": "delete", "path": cloud_path, "app_id": 778750},
                headers={"User-Agent": _PCS_UA},
            )
            return True
        except Exception as err:
            logging.warning("[BAIDU_PAN] delete via pcs failed: %s", err)
        return False


def list_share_entries(client, shareid, uk, path):
    items = []
    page = 1
    while True:
        batch = client.list_share(shareid, uk, path, page)
        items.extend(batch)
        if len(batch) < LIST_PAGE_SIZE:
            break
        page += 1
    return items


def enumerate_share(client, shareid, uk, recursive, roots=None):
    files = []
    queue = [(path, 0) for path in (roots or ["/"])]
    visited = 0
    truncated = False
    while queue:
        current, depth = queue.pop(0)
        visited += 1
        if visited > MAX_DIRS:
            truncated = True
            break
        for item in list_share_entries(client, shareid, uk, current):
            item_path = item.get("path") or ""
            if item.get("isdir"):
                if not recursive:
                    continue
                if depth >= MAX_DEPTH:
                    truncated = True
                    continue
                queue.append((item_path, depth + 1))
                continue
            name = item.get("server_filename") or os.path.basename(item_path)
            files.append({
                "path": item_path,
                "name": name,
                "size": int(item.get("size") or 0),
                "fs_id": item.get("fs_id"),
                "md5": item.get("md5") or "",
                "dir": item_path.rsplit("/", 1)[0] or "/",
            })
    logging.info("[BAIDU_PAN] enumerated %d files (dirs=%d, truncated=%s)", len(files), visited, truncated)
    return files, truncated


def verify_share_files(client, shareid, uk, picked):
    by_parent = {}
    for item in picked:
        by_parent.setdefault(item["dir"], []).append(item)
    verified = []
    for parent, group in by_parent.items():
        try:
            entries = list_share_entries(client, shareid, uk, parent)
        except NetdiskError as err:
            logging.warning("[BAIDU_PAN] verify share files failed parent=%s err=%s", parent, err)
            verified.extend(group)
            continue
        index = {entry.get("path"): entry for entry in entries}
        for item in group:
            meta = index.get(item["path"])
            if not meta or meta.get("isdir"):
                logging.warning("[BAIDU_PAN] selected share file missing path=%s", item["path"])
                continue
            item["name"] = meta.get("server_filename") or item["name"]
            item["size"] = int(meta.get("size") or item["size"])
            item["fs_id"] = int(meta.get("fs_id") or item["fs_id"])
            item["md5"] = meta.get("md5") or item["md5"]
            if not is_ebook_file(item["name"]):
                continue
            verified.append(item)
    return verified


def selected_share_files(client, shareid, uk, files, recursive):
    picked = []
    dirs = []
    seen = set()
    for raw in files or []:
        path = normalize_share_path(raw.get("path") or "")
        if not path or path in seen:
            continue
        seen.add(path)
        if _as_bool(raw.get("isdir")):
            dirs.append(path)
            continue
        name = str(raw.get("name") or os.path.basename(path))
        if not is_ebook_file(name):
            continue
        picked.append({
            "path": path,
            "name": name,
            "size": max(int(raw.get("size") or 0), 0),
            "fs_id": int(raw.get("fs_id") or 0),
            "md5": str(raw.get("md5") or ""),
            "dir": path.rsplit("/", 1)[0] or "/",
        })
    picked = verify_share_files(client, shareid, uk, picked)
    truncated = False
    if dirs:
        expanded, truncated = enumerate_share(client, shareid, uk, recursive, dirs)
        known = {item["path"] for item in picked}
        for item in expanded:
            if item["path"] in known:
                continue
            known.add(item["path"])
            picked.append(item)
    logging.info(
        "[BAIDU_PAN] share selection files=%d dirs=%d picked=%d recursive=%s",
        len(files or []), len(dirs), len(picked), bool(recursive),
    )
    return picked, truncated


def share_root_prefix(items):
    for item in items:
        parts = [p for p in (item.get("path") or "").split("/") if p]
        return parts[0] if len(parts) >= 2 else ""
    return ""


def detect_share_root(client, shareid, uk):
    prefix = _share_root_get(shareid)
    if prefix is not None:
        return prefix
    prefix = share_root_prefix(client.list_share(shareid, uk, "/", 1, LIST_PAGE_SIZE))
    _share_root_put(shareid, prefix)
    logging.info("[BAIDU_PAN] share root prefix=%s shareid=%s", prefix, shareid)
    return prefix


def share_breadcrumb(path, prefix):
    crumbs = [{"name": "/", "path": "/"}]
    parts = [p for p in path.split("/") if p]
    cursor = ""
    if prefix and parts and parts[0] == prefix:
        cursor = "/" + prefix
        parts = parts[1:]
    for part in parts:
        cursor += "/" + part
        crumbs.append({"name": part, "path": cursor})
    return crumbs


def browse_share(url, pwd, dir_path, page, num):
    client = BaiduPanClient(CONF.get("BAIDU_PAN_COOKIE", ""))
    _, info = resolve_share_session(client, url, pwd, check_login=True)
    shareid = info["shareid"]
    uk = info["uk"]
    path = normalize_share_dir(dir_path)
    if path == "/":
        items = client.list_share(shareid, uk, path, page, num)
        prefix = share_root_prefix(items)
        _share_root_put(shareid, prefix)
    else:
        prefix = detect_share_root(client, shareid, uk)
        if prefix and path == "/" + prefix:
            path = "/"
        items = client.list_share(shareid, uk, path, page, num)
    dirs = []
    ebooks = []
    for item in items:
        item_path = item.get("path") or ""
        name = item.get("server_filename") or os.path.basename(item_path)
        if item.get("isdir"):
            dirs.append({"name": name, "path": item_path})
        elif is_ebook_file(name):
            ebooks.append({
                "name": name,
                "path": item_path,
                "size": int(item.get("size") or 0),
                "fs_id": int(item.get("fs_id") or 0),
            })
    logging.info(
        "[BAIDU_PAN] browse share dir=%s page=%s prefix=%s dirs=%d ebooks=%d",
        path, page, prefix, len(dirs), len(ebooks),
    )
    return {
        "dir": path,
        "page": page,
        "num": num,
        "has_more": len(items) >= num,
        "breadcrumb": share_breadcrumb(path, prefix),
        "dirs": dirs,
        "ebooks": ebooks,
    }


def selected_netdisk_files(client, source, files):
    picked = []
    seen = set()
    for raw in files or []:
        path = normalize_app_dir(raw.get("path") or "")
        if path == source or path in seen:
            continue
        name = str(raw.get("name") or os.path.basename(path))
        if not is_ebook_file(name):
            continue
        seen.add(path)
        picked.append({
            "path": path,
            "name": name,
            "size": max(int(raw.get("size") or 0), 0),
            "fs_id": int(raw.get("fs_id") or 0),
            "md5": str(raw.get("md5") or ""),
        })
    missing = [item for item in picked if item["fs_id"] <= 0]
    if missing:
        by_parent = {}
        for item in missing:
            by_parent.setdefault(item["path"].rsplit("/", 1)[0] or "/", []).append(item)
        for parent, group in by_parent.items():
            try:
                items, _ = client.list_dir(parent, 1, LIST_PAGE_SIZE)
            except NetdiskError as err:
                logging.warning("[BAIDU_PAN] resolve fs_id failed parent=%s err=%s", parent, err)
                continue
            index = {item.get("path"): item for item in items}
            for item in group:
                meta = index.get(item["path"])
                if meta:
                    item["fs_id"] = int(meta.get("fs_id") or 0)
                    item["size"] = int(meta.get("size") or item["size"])
    return picked


def enumerate_netdisk(client, root, recursive):
    files = []
    queue = [(root, 0)]
    visited = 0
    truncated = False
    while queue:
        current, depth = queue.pop(0)
        visited += 1
        if visited > MAX_DIRS:
            truncated = True
            break
        page = 1
        while True:
            items, has_more = client.list_dir(current, page, LIST_PAGE_SIZE)
            for item in items:
                item_path = item.get("path") or ""
                if item.get("isdir"):
                    if not recursive:
                        continue
                    if depth >= MAX_DEPTH:
                        truncated = True
                        continue
                    queue.append((item_path, depth + 1))
                    continue
                name = item.get("server_filename") or os.path.basename(item_path)
                files.append({
                    "path": item_path,
                    "name": name,
                    "size": int(item.get("size") or 0),
                    "fs_id": item.get("fs_id"),
                    "md5": item.get("md5") or "",
                    "dir": item_path.rsplit("/", 1)[0] or "/",
                })
            if not has_more or not items:
                break
            page += 1
    logging.info("[BAIDU_PAN] enumerated %d files from %s (dirs=%d, truncated=%s)", len(files), root, visited, truncated)
    return files, truncated


def existing_remote_paths(session, source_type, source):
    rows = (
        session.query(ScanFile)
        .filter(ScanFile.import_type == constants.IMPORT_TYPE_BAIDU_PAN)
        .filter(ScanFile.status.in_([ScanFile.IMPORTED, ScanFile.EXIST]))
        .all()
    )
    paths = set()
    for row in rows:
        info = (row.data or {}).get("netdisk") or {}
        if info.get("source_type") != source_type:
            continue
        if source_type == "share" and info.get("share_url") != source:
            continue
        remote_path = info.get("remote_path")
        if remote_path:
            paths.add(remote_path)
    return paths


def summarize_files(source, files, truncated, existing, source_type):
    max_file_bytes = _config_int("BAIDU_PAN_MAX_FILE_MB", 20, 1, 4096) * MEGA_BYTES
    max_total_bytes = _config_int("BAIDU_PAN_MAX_TOTAL_MB", 100, 100, 102400) * MEGA_BYTES
    max_files = _config_int("BAIDU_PAN_MAX_FILES", 200, 1, 10000)

    ebooks = [f for f in files if is_ebook_file(f["name"])]
    oversized = [f for f in ebooks if f["size"] > max_file_bytes]
    supported = [f for f in ebooks if f["size"] <= max_file_bytes]
    if ebooks and not supported:
        raise BaiduPanError("baidu_pan.all_files_too_large", _("网盘中的电子书都超过了单文件大小限制"))
    if not supported:
        raise BaiduPanError("baidu_pan.empty", _("没有可导入的电子书"))
    candidates = [f for f in supported if f["path"] not in existing]
    total_bytes = sum(f["size"] for f in candidates)
    if len(candidates) > max_files:
        raise BaiduPanError("baidu_pan.too_many_files", _("文件数超过上限"))
    if total_bytes > max_total_bytes:
        raise BaiduPanError("baidu_pan.too_large", _("总大小超过上限"))
    return {
        "source": source,
        "source_type": source_type,
        "title": os.path.basename(source.rstrip("/")) or source,
        "total_files": len(files),
        "supported_files": len(candidates),
        "oversized_files": len(oversized),
        "already_imported": len(supported) - len(candidates),
        "total_bytes": total_bytes,
        "truncated": truncated,
        "candidates": candidates,
    }


def summarize_share(share_url, files, truncated, existing):
    return summarize_files(share_url, files, truncated, existing, "share")


def ensure_cloud_dirs(client, path):
    base = app_dir()
    if path != base and not path.startswith(base + "/"):
        raise BaiduPanError("baidu_pan.invalid_dir", _("转存目录必须在应用目录下"))
    current = base
    for part in [p for p in path[len(base):].split("/") if p]:
        current += "/" + part
        client.create_dir(current)
    logging.info("[BAIDU_PAN] ensured cloud dir %s", path)


class BaiduPanImportService(AsyncService):
    static_is_running = False
    static_cancel = False
    static_status = {}

    @staticmethod
    def is_running():
        return BaiduPanImportService.static_is_running

    @staticmethod
    def get_status():
        return dict(BaiduPanImportService.static_status)

    @staticmethod
    def request_cancel():
        if not BaiduPanImportService.static_is_running:
            return False
        BaiduPanImportService.static_cancel = True
        return True

    @staticmethod
    def _set_status(**kwargs):
        BaiduPanImportService.static_status.update(kwargs)

    def _task_dir(self, import_id):
        return os.path.join(CONF.get("upload_path", "/data/books/upload/"), "baidupan", str(import_id))

    def _next_import_id(self):
        candidate = int(time.time()) % 2147483647 or 1
        while self.session.query(ScanFile.id).filter(ScanFile.import_id == candidate).first():
            candidate = candidate + 1 if candidate < 2147483647 else 1
        return candidate

    def _resolve_share(self, client, share_url, pwd):
        normalized, info = resolve_share_session(client, share_url, pwd)
        return normalized, info

    def _enumerate_share(self, client, info, recursive):
        shareid = info.get("shareid")
        uk = info.get("uk")
        if not shareid or not uk:
            raise BaiduPanError("baidu_pan.share_not_found", _("无法获取分享信息"))
        return enumerate_share(client, shareid, uk, bool(recursive))

    def check(self, mode="share", provider=None, dir_path="", url="", pwd="", recursive=True, files=None):
        provider = resolve_provider(provider)
        if mode == "netdisk":
            client = BaiduPanOpenClient(provider)
            if not client.authorized():
                raise BaiduPanError("baidu_pan.oauth_missing", _("请先在系统设置中完成授权下载"))
            source = normalize_app_dir(dir_path)
            picked = selected_netdisk_files(client, source, files)
            if picked:
                all_files, truncated = picked, False
            else:
                all_files, truncated = enumerate_netdisk(client, source, bool(recursive))
            session = AsyncService().scoped_session()
            try:
                existing = existing_remote_paths(session, "netdisk", source)
            finally:
                session.close()
            plan = summarize_files(source, all_files, truncated, existing, "netdisk")
        else:
            client = BaiduPanClient(CONF.get("BAIDU_PAN_COOKIE", ""))
            client.check_login()
            normalized, info = self._resolve_share(client, url, pwd)
            picked, truncated = selected_share_files(
                client, info["shareid"], info["uk"], files, bool(recursive)
            )
            if picked:
                all_files = picked
            else:
                all_files, truncated = self._enumerate_share(client, info, recursive)
            session = AsyncService().scoped_session()
            try:
                existing = existing_remote_paths(session, "share", normalized)
            finally:
                session.close()
            plan = summarize_files(normalized, all_files, truncated, existing, "share")
        plan.pop("candidates", None)
        plan["mode"] = mode
        plan["provider"] = provider
        return plan

    def check_prerequisites(self, mode, provider):
        if not _as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False)):
            raise BaiduPanError("baidu_pan.disabled", _("请先在系统设置中启用网盘导入"))
        client = BaiduPanOpenClient(provider)
        if not client.authorized():
            raise BaiduPanError("baidu_pan.oauth_missing", _("请先在系统设置中完成授权下载"))
        if mode == "share":
            if not _as_bool(CONF.get("ENABLE_BAIDU_PAN_AUTO_TRANSFER", False)):
                raise BaiduPanError("baidu_pan.auto_transfer_disabled", _("请先在系统设置中开启自动转存"))
            if not (CONF.get("BAIDU_PAN_COOKIE") or "").strip():
                raise BaiduPanError("baidu_pan.cookie_missing", _("请先在系统设置中填写百度网盘登录信息"))
        return client

    def _blank_status(self, mode, provider):
        return {
            "mode": mode,
            "provider": provider,
            "stage": "checking",
            "message": _("正在校验"),
            "total_files": 0,
            "downloaded_files": 0,
            "skipped_files": 0,
            "oversized_files": 0,
            "failed_files": 0,
            "total_bytes": 0,
            "downloaded_bytes": 0,
            "import_total": 0,
            "import_processed": 0,
            "imported_books": 0,
            "exist_books": 0,
            "current_file": "",
            "percent": 0,
            "cancelled": False,
            "background_import": False,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
            "source": "",
            "background_task_id": 0,
            "import_id": 0,
        }

    @AsyncService.register_service
    def do_import(self, user_id, mode="share", provider=None, dir_path="", url="", pwd="", recursive=True, files=None):
        provider = resolve_provider(provider)
        with ScanService.task_claim_lock:
            if BaiduPanImportService.static_is_running:
                self.add_msg(user_id=user_id, status="error", msg=_("已有网盘导入任务正在运行"))
                return
            busy = ScanService.is_importing() or ScanService.is_bulk_deleting()
            if not busy:
                try:
                    from webserver.services.audios_import import AudioBookImporter
                    busy = AudioBookImporter.is_running()
                except Exception:
                    busy = False
            if busy:
                self.add_msg(user_id=user_id, status="error", msg=_("其它导入或删除任务正在运行，请稍后再试"))
                return
            BaiduPanImportService.static_is_running = True

        BaiduPanImportService.static_cancel = False
        BaiduPanImportService.static_status = self._blank_status(mode, provider)
        task_id = 0
        cookie_client = None
        oauth_client = None
        cloud_root = None
        local_root = None
        timed_out = False
        try:
            self.check_prerequisites(mode, provider)
            self.purge_stale_dirs()
            try:
                task = BackgroundService().update_task(
                    service_type=BackgroundTask.SERVICE_TYPE_BAIDU_PAN,
                    service_item=_("百度网盘导入"),
                    progress=0,
                    progress_data={"stage": "checking", "mode": mode},
                )
                task_id = task.id
            except Exception as err:
                logging.error("[BAIDU_PAN] failed to create background task: %s", err)
            BaiduPanImportService._set_status(background_task_id=task_id)

            oauth_client = BaiduPanOpenClient(provider)
            if mode == "netdisk":
                oauth_client.ensure_app_dir()
                source = normalize_app_dir(dir_path)
                picked = selected_netdisk_files(oauth_client, source, files)
                if picked:
                    files, truncated = picked, False
                else:
                    files, truncated = enumerate_netdisk(oauth_client, source, bool(recursive))
                source_type = "netdisk"
            else:
                cookie_client = BaiduPanClient(CONF.get("BAIDU_PAN_COOKIE", ""))
                cookie_client.check_login()
                source, info = self._resolve_share(cookie_client, url, pwd)
                picked, truncated = selected_share_files(
                    cookie_client, info["shareid"], info["uk"], files, bool(recursive)
                )
                if picked:
                    files = picked
                else:
                    files, truncated = self._enumerate_share(cookie_client, info, recursive)
                source_type = "share"

            import_id = self._next_import_id()
            BaiduPanImportService._set_status(source=source, import_id=import_id)
            self.session.rollback()
            existing = existing_remote_paths(self.session, source_type, source)
            plan = summarize_files(source, files, truncated, existing, source_type)
            candidates = plan["candidates"]
            BaiduPanImportService._set_status(
                stage="downloading",
                message="",
                total_files=len(candidates),
                oversized_files=plan["oversized_files"],
                skipped_files=plan["already_imported"],
                total_bytes=plan["total_bytes"],
                percent=0,
            )
            logging.info(
                "[BAIDU_PAN] import_id=%s mode=%s source=%s candidates=%d skipped=%d oversized=%d",
                import_id, mode, source, len(candidates), plan["already_imported"], plan["oversized_files"],
            )
            if not candidates:
                BaiduPanImportService._set_status(
                    stage="completed",
                    message=_("该来源的电子书都已导入过"),
                    percent=100,
                    finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                )
                self._finish_background(task_id)
                return

            self._check_disk_space(plan["total_bytes"])
            if source_type == "share":
                self._check_cloud_space(cookie_client, plan["total_bytes"])

            if source_type == "share":
                cloud_root = transfer_root() + "/" + str(import_id)
                oauth_client.ensure_app_dir()
                ensure_cloud_dirs(oauth_client, cloud_root)
                self._transfer_files(cookie_client, info, candidates, cloud_root, oauth_client)
                if BaiduPanImportService.static_cancel:
                    raise _Cancelled()
                self._wait_visible(oauth_client, cloud_root, candidates)

            local_root = self._task_dir(import_id)
            self._fetch_dlinks(oauth_client, candidates)
            downloaded = self._download_files(oauth_client, candidates, local_root)
            BaiduPanImportService._set_status(failed_files=len(candidates) - len(downloaded))
            if not downloaded:
                raise BaiduPanError("baidu_pan.download_failed", _("所有文件都下载失败"))
            if BaiduPanImportService.static_cancel:
                raise _Cancelled()

            BaiduPanImportService._set_status(
                stage="importing",
                message=_("正在导入图书"),
                import_total=len(downloaded),
                percent=100,
            )
            timed_out = self._run_scan_import(user_id, import_id, downloaded, cloud_root, source_type, source, task_id)
            if BaiduPanImportService.static_cancel:
                raise _Cancelled()
            if not timed_out:
                BaiduPanImportService._set_status(
                    stage="completed",
                    message=_("网盘导入完成"),
                    percent=100,
                    finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                )
                self._finish_background(task_id)
        except _Cancelled:
            logging.info("[BAIDU_PAN] cancelled by user")
            BaiduPanImportService._set_status(
                stage="cancelled",
                message=_("任务已取消"),
                cancelled=True,
                finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            )
            self._finish_background(task_id, error_message=_("任务已取消"))
        except NetdiskError as err:
            logging.error("[BAIDU_PAN] failed: %s code=%s", err, err.code)
            BaiduPanImportService._set_status(
                stage="failed",
                message=err.msg,
                error_code=err.code,
                finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            )
            self._finish_background(task_id, error_message=err.msg)
            self.add_msg(user_id=user_id, status="error", msg=_("网盘导入失败：%s") % err.msg)
        except Exception as err:
            logging.error("[BAIDU_PAN] unexpected failure: %s", err)
            logging.error(traceback.format_exc())
            BaiduPanImportService._set_status(
                stage="failed",
                message=str(err),
                finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            )
            self._finish_background(task_id, error_message=str(err))
        finally:
            stage = BaiduPanImportService.static_status.get("stage")
            keep_local = stage == "failed" and not BaiduPanImportService.static_status.get("background_import_done")
            self._cleanup(cookie_client, cloud_root, local_root, keep_local)
            logging.info("[BAIDU_PAN] task finished stage=%s keep_local=%s", stage, keep_local)
            BaiduPanImportService.static_is_running = False
            BaiduPanImportService.static_cancel = False

    def purge_stale_dirs(self):
        root = os.path.join(CONF.get("upload_path", "/data/books/upload/"), "baidupan")
        if not os.path.isdir(root):
            return
        cutoff = time.time() - STALE_TEMP_SECONDS
        for name in os.listdir(root):
            path = os.path.join(root, name)
            try:
                if os.path.getmtime(path) < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
                    logging.info("[BAIDU_PAN] removed stale temp dir %s", path)
            except OSError:
                continue

    def _finish_background(self, task_id, error_message=None):
        if not task_id:
            return
        try:
            BackgroundService().complete_task(task_id=task_id, error_message=error_message)
        except Exception as err:
            logging.warning("[BAIDU_PAN] complete task failed: %s", err)

    def _check_disk_space(self, total_bytes):
        root = CONF.get("upload_path", "/data/books/upload/")
        try:
            usage = shutil.disk_usage(root)
        except OSError as err:
            logging.warning("[BAIDU_PAN] disk usage check failed: %s", err)
            return
        if usage.free < total_bytes + GIGA_BYTES:
            logging.error("[BAIDU_PAN] local space insufficient free=%d need=%d", usage.free, total_bytes + GIGA_BYTES)
            raise BaiduPanError("baidu_pan.local_no_space", _("本地磁盘空间不足"))

    def _check_cloud_space(self, client, total_bytes):
        try:
            quota = client.quota()
        except NetdiskError as err:
            logging.warning("[BAIDU_PAN] quota check failed: %s", err)
            return
        free = int(quota.get("quota", 0)) - int(quota.get("used", 0))
        if free < total_bytes:
            logging.error("[BAIDU_PAN] cloud space insufficient free=%d need=%d", free, total_bytes)
            raise BaiduPanError("baidu_pan.cloud_no_space", _("网盘剩余空间不足"))

    def _transfer_files(self, client, info, candidates, cloud_root, dir_client=None):
        dir_client = dir_client or client
        groups = {}
        for item in candidates:
            groups.setdefault(item["dir"].strip("/"), []).append(item)
        for rel_dir, items in groups.items():
            target = cloud_root + ("/" + rel_dir if rel_dir else "")
            if rel_dir:
                ensure_cloud_dirs(dir_client, target)
            for start in range(0, len(items), TRANSFER_BATCH):
                if BaiduPanImportService.static_cancel:
                    raise _Cancelled()
                batch = items[start:start + TRANSFER_BATCH]
                client.transfer(info["shareid"], info["uk"], [x["fs_id"] for x in batch], target)
                for item in batch:
                    item["cloud_path"] = target + "/" + item["name"]
        logging.info("[BAIDU_PAN] transfer done groups=%d files=%d", len(groups), len(candidates))

    def _wait_visible(self, client, cloud_root, candidates):
        logging.info("[BAIDU_PAN] waiting transfer visible dir=%s files=%d", cloud_root, len(candidates))
        deadline = time.time() + TRANSFER_VISIBLE_TIMEOUT
        pending = list(candidates)
        while True:
            if BaiduPanImportService.static_cancel:
                raise _Cancelled()
            try:
                entries, _ = enumerate_netdisk(client, cloud_root, True)
            except NetdiskError as err:
                if err.code != "baidu_pan.app_dir_missing":
                    raise
                entries = []
            index = {(e["path"], e["size"]): e for e in entries}
            remains = []
            for item in pending:
                matched = index.get((cloud_root + item["path"], item["size"]))
                if matched:
                    item["cloud_fs_id"] = matched["fs_id"]
                else:
                    remains.append(item)
            pending = remains
            if not pending:
                logging.info("[BAIDU_PAN] transfer visible dir=%s", cloud_root)
                return
            if time.time() > deadline:
                logging.error("[BAIDU_PAN] transfer not visible dir=%s pending=%d", cloud_root, len(pending))
                raise BaiduPanError("baidu_pan.transfer_not_visible", _("转存后目录超时不可见"))
            time.sleep(2)

    def _fetch_dlinks(self, client, candidates):
        pending = [item for item in candidates if not item.get("dlink")]
        for start in range(0, len(pending), 100):
            if BaiduPanImportService.static_cancel:
                raise _Cancelled()
            batch = pending[start:start + 100]
            mapping = client.file_metas([item.get("cloud_fs_id") or item["fs_id"] for item in batch])
            for item in batch:
                fs_id = int(item.get("cloud_fs_id") or item["fs_id"] or 0)
                item["dlink"] = mapping.get(fs_id)
            missing = [item for item in batch if not item.get("dlink")]
            if missing:
                logging.warning(
                    "[BAIDU_PAN] missing dlink count=%d fs_ids=%s",
                    len(missing), [item.get("fs_id") for item in missing][:5],
                )

    def _download_files(self, client, candidates, local_root):
        done = []
        lock = threading.Lock()
        counter = {"files": 0, "bytes": 0}
        deadline = time.time() + TASK_TIMEOUT
        root_real = os.path.realpath(local_root)

        def cancel_cb():
            return BaiduPanImportService.static_cancel

        def download_one(item):
            parts = relative_parts(item["path"])
            local_path = os.path.join(local_root, *parts) if parts else os.path.join(local_root, item["name"])
            if os.path.commonpath([root_real, os.path.realpath(local_path)]) != root_real:
                raise BaiduPanError("baidu_pan.invalid_dir", _("文件名不合法"))
            last_error = None
            for attempt in range(1, DOWNLOAD_RETRY + 1):
                if cancel_cb():
                    raise _Cancelled()
                if time.time() > deadline:
                    raise BaiduPanError("baidu_pan.download_timeout", _("下载超时，请稍后重试"))
                try:
                    if not item.get("dlink"):
                        fs_id = int(item.get("cloud_fs_id") or item["fs_id"] or 0)
                        item["dlink"] = client.file_metas([fs_id]).get(fs_id)
                    client.download(
                        item["dlink"],
                        local_path,
                        lambda size: self._on_download_bytes(counter, lock, size),
                        cancel_cb,
                        int(item.get("size") or 0),
                    )
                    with lock:
                        counter["files"] += 1
                        done_count = counter["files"]
                    BaiduPanImportService._set_status(
                        downloaded_files=done_count,
                        current_file=item["name"],
                        percent=int(done_count * 100 / max(len(candidates), 1)),
                        message=_("正在下载 %(done)d/%(total)d") % {
                            "done": done_count, "total": len(candidates)
                        },
                    )
                    item["local_path"] = local_path
                    return item
                except (DownloadCancelled, _Cancelled):
                    raise _Cancelled()
                except NetdiskError as err:
                    last_error = err
                    if err.code == "baidu_pan.oauth_expired":
                        item["dlink"] = None
                        client.refresh()
                    logging.warning(
                        "[BAIDU_PAN] download failed (%s/%s) %s: %s",
                        attempt, DOWNLOAD_RETRY, item["name"], err,
                    )
                except Exception as err:
                    last_error = err
                    logging.warning(
                        "[BAIDU_PAN] download failed (%s/%s) %s: %s",
                        attempt, DOWNLOAD_RETRY, item["name"], err,
                    )
            logging.error("[BAIDU_PAN] give up downloading %s: %s", item["name"], last_error)
            return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
            futures = [pool.submit(download_one, item) for item in candidates]
            for future in concurrent.futures.as_completed(futures):
                try:
                    result = future.result()
                except _Cancelled:
                    BaiduPanImportService.static_cancel = True
                    result = None
                except NetdiskError:
                    BaiduPanImportService.static_cancel = True
                    for pending in futures:
                        pending.cancel()
                    raise
                if result:
                    done.append(result)
                if BaiduPanImportService.static_cancel:
                    for pending in futures:
                        pending.cancel()
                    break
        if BaiduPanImportService.static_cancel:
            raise _Cancelled()
        return done

    def _on_download_bytes(self, counter, lock, size):
        with lock:
            counter["bytes"] += size
            downloaded_bytes = counter["bytes"]
        BaiduPanImportService._set_status(downloaded_bytes=downloaded_bytes)

    def _run_scan_import(self, user_id, import_id, items, cloud_root, source_type, source, task_id):
        local_files = [item["local_path"] for item in items]
        start_ts = time.time()
        deadline = start_ts + IMPORT_WAIT_TIMEOUT
        ScanService().do_import(local_files, user_id, ImportOptions(import_id=import_id))
        started = False
        timed_out = False
        while True:
            time.sleep(1)
            if BaiduPanImportService.static_cancel:
                ScanService.cancel()
            running = ScanService.is_importing()
            if running and ScanService.importing_id() == import_id:
                started = True
            if not started:
                self.session.rollback()
                pending = (
                    self.session.query(ScanFile.id)
                    .filter(ScanFile.import_id == import_id)
                    .first()
                )
                if pending:
                    started = True
            if not started:
                if time.time() - start_ts > IMPORT_START_TIMEOUT:
                    raise BaiduPanError("baidu_pan.import_failed", _("图书入库未能启动，请稍后重试"))
                continue
            if not running:
                break
            if not timed_out and time.time() > deadline:
                timed_out = True
                logging.error("[BAIDU_PAN] import wait timeout import_id=%s, keep observing", import_id)
                BaiduPanImportService._set_status(
                    stage="failed",
                    message=_("入库等待超时，仍在后台继续"),
                    error_code="baidu_pan.import_timeout",
                    background_import=True,
                    finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                )
                self._finish_background(task_id, error_message=_("入库等待超时，仍在后台继续"))
        written = self._write_back_rows(import_id, source_type, source, items, cloud_root, task_id)
        if timed_out and written:
            BaiduPanImportService._set_status(background_import_done=True)
        if not written and not timed_out:
            raise BaiduPanError("baidu_pan.import_failed", _("入库完成但没有记录"))
        return timed_out

    def _write_back_rows(self, import_id, source_type, source, items, cloud_root, task_id):
        mapping = {os.path.abspath(item["local_path"]): item for item in items}
        imported = exist = 0
        self.session.rollback()
        rows = self.session.query(ScanFile).filter(ScanFile.import_id == import_id).all()
        if not rows:
            logging.warning("[BAIDU_PAN] no scanfiles rows for import_id=%s", import_id)
        for row in rows:
            item = mapping.get(os.path.abspath(row.path or ""))
            row.import_type = constants.IMPORT_TYPE_BAIDU_PAN
            row.path = source
            data = dict(row.data or {})
            data.pop("baidu_pan", None)
            if item:
                info = {
                    "provider": BaiduPanImportService.static_status.get("provider", "baidu"),
                    "source_type": source_type,
                    "path": source,
                    "share_url": source if source_type == "share" else "",
                    "remote_path": item["path"],
                    "remote_fs_id": item["fs_id"],
                    "remote_md5": item["md5"],
                    "size": item["size"],
                    "local_path": item["local_path"],
                    "import_id": import_id,
                    "background_task_id": task_id,
                    "download_mode": "oauth",
                }
                if source_type == "share" and cloud_root:
                    info["transfer_dir"] = cloud_root
                data["netdisk"] = info
                row.name = item["name"]
            else:
                data.setdefault("netdisk", {
                    "provider": BaiduPanImportService.static_status.get("provider", "baidu"),
                    "source_type": source_type,
                    "path": source,
                    "import_id": import_id,
                    "background_task_id": task_id,
                })
                if row.status in (ScanFile.NEW, ScanFile.READY):
                    row.status = ScanFile.MISSED
            row.data = data
            row.update_time = datetime.datetime.now()
            if row.status == ScanFile.IMPORTED:
                imported += 1
            elif row.status == ScanFile.EXIST:
                exist += 1
        try:
            self.session.commit()
        except Exception as err:
            logging.error("[BAIDU_PAN] write back rows failed: %s", err)
            self.session.rollback()
        BaiduPanImportService._set_status(imported_books=imported, exist_books=exist)
        logging.info("[BAIDU_PAN] write back import_id=%s rows=%d imported=%d exist=%d", import_id, len(rows), imported, exist)
        return len(rows)

    def _cleanup(self, cookie_client, cloud_root, local_root, keep_local=False):
        if cloud_root and cookie_client is not None:
            try:
                cookie_client.remove(cloud_root)
                logging.info("[BAIDU_PAN] removed cloud dir %s", cloud_root)
            except Exception as err:
                logging.warning("[BAIDU_PAN] cleanup cloud dir failed: %s", err)
        if local_root:
            if keep_local:
                logging.warning("[BAIDU_PAN] keep local temp for diagnosis: %s", local_root)
            else:
                shutil.rmtree(local_root, ignore_errors=True)
                logging.info("[BAIDU_PAN] removed local temp %s", local_root)
