#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""
网盘 OAuth 客户端：列目录、取下载地址、下载，以及经 relay 的授权与刷新。
@author: PoxenStudio
"""

import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse

import requests

from webserver import constants, loader
from webserver.i18n import _
from webserver.services.email_import_lib import as_bool
from webserver.services.netdisk_provider import NetdiskError, resolve_provider
from webserver.version import VERSION

CONF = loader.get_settings()

XPAN_FILE = "https://pan.baidu.com/rest/2.0/xpan/file"
XPAN_MULTIMEDIA = "https://pan.baidu.com/rest/2.0/xpan/multimedia"

REQUEST_TIMEOUT = 30
DOWNLOAD_TIMEOUT = 300
LIST_PAGE_SIZE = 100
REFRESH_MARGIN = 300
CHUNK_THRESHOLD = 50 * 1024 * 1024
CHUNK_SIZE = 8 * 1024 * 1024
DEFAULT_APP_DIR = "/apps/MyBooks"
DEFAULT_TRANSFER_ROOT = "/apps/MyBooks/MyBooks-Import"
DEFAULT_RELAY_BASE = "https://mybooks.top"

TOKEN_KEYS = constants.BAIDU_PAN_CREDENTIAL_KEYS

_INSTANCE_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_TOKEN_ERRNOS = (-6, 110, 111, 31045, 31061)
_ERRNO_CODES = {
    -8: "baidu_pan.dir_exists",
    -9: "baidu_pan.app_dir_missing",
    -10: "baidu_pan.cloud_no_space",
    -32: "baidu_pan.cloud_no_space",
    31034: "baidu_pan.risk_control",
    31066: "baidu_pan.risk_control",
}

_RELAY_ERRORS = {
    "bind_code_invalid": "baidu_pan.bind_code_invalid",
    "refresh_invalid": "baidu_pan.oauth_expired",
    "rate_limited": "baidu_pan.relay_busy",
    "provider_unsupported": "netdisk.provider_unsupported",
    "baidu_unreachable": "baidu_pan.relay_unreachable",
    "instance_invalid": "baidu_pan.instance_invalid",
    "token_invalid": "bookbarn.token_invalid",
    "params_invalid": "baidu_pan.relay_error",
    "method_not_allowed": "baidu_pan.relay_error",
}

_refresh_lock = threading.Lock()


class _TokenExpired(Exception):
    pass


def app_dir():
    return str(CONF.get("BAIDU_PAN_APP_DIR") or DEFAULT_APP_DIR).strip().rstrip("/") or DEFAULT_APP_DIR


def transfer_root():
    return str(CONF.get("BAIDU_PAN_TRANSFER_ROOT") or DEFAULT_TRANSFER_ROOT).strip().rstrip("/") or DEFAULT_TRANSFER_ROOT


def relay_base():
    base = str(CONF.get("NETDISK_RELAY_BASE") or "").strip().rstrip("/")
    if not base.startswith("https://"):
        raise NetdiskError("baidu_pan.relay_unreachable", _("授权服务地址需为 HTTPS，请检查系统设置"))
    return base


def bookbarn_token():
    return str(CONF.get("BOOKBARN_TOKEN") or "").strip()


def bookbarn_ready():
    if not as_bool(CONF.get("ENABLE_BOOKBARN", False), False):
        return False
    return bool(bookbarn_token())


def normalize_app_dir(raw):
    text = urllib.parse.unquote(str(raw or "").strip()) or app_dir()
    parts = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or "\\" in part:
            raise NetdiskError("baidu_pan.invalid_dir", _("目录不合法"))
        parts.append(part)
    path = "/" + "/".join(parts)
    prefix = app_dir()
    if path != prefix and not path.startswith(prefix + "/"):
        raise NetdiskError("baidu_pan.invalid_dir", _("只能导入应用目录下的内容"))
    return path


def persist_credentials(values):
    from webserver.base.setting_saver import PERSISTABLE_KEYS
    from webserver.version import VERSION

    clean = {key: values[key] for key in TOKEN_KEYS if key in values}
    if not clean:
        return True
    payload = loader.SettingsLoader()
    payload.clear()
    for key, val in CONF.items():
        if key in PERSISTABLE_KEYS or key.startswith("SOCIAL_AUTH") or key in TOKEN_KEYS:
            payload[key] = val
    payload.update(clean)
    payload["installed"] = True
    payload["installed_version"] = VERSION
    try:
        payload.dumpfile()
    except Exception as err:
        logging.error("[BAIDU_PAN] persist credentials failed: %s", err)
        return False
    CONF.update(clean)
    logging.info("[BAIDU_PAN] credentials persisted keys=%s", sorted(clean.keys()))
    return True


def ensure_instance_id():
    value = str(CONF.get("BAIDU_PAN_INSTANCE_ID") or "").strip()
    if value and _INSTANCE_RE.match(value):
        return value
    value = secrets.token_urlsafe(24)[:24]
    if not persist_credentials({"BAIDU_PAN_INSTANCE_ID": value}):
        CONF["BAIDU_PAN_INSTANCE_ID"] = value
    return value


def client_headers():
    return {
        "MyBooks-Client": "MyBooks/%s" % VERSION,
        "Server": "https://mybooks.top",
    }


def relay_post(path, payload, timeout=REQUEST_TIMEOUT):
    url = relay_base() + path
    body = dict(payload)
    body.setdefault("token", bookbarn_token())
    try:
        resp = requests.post(url, json=body, headers=client_headers(), timeout=timeout)
    except requests.RequestException as err:
        logging.error("[BAIDU_PAN] relay unreachable %s: %s", path, err)
        raise NetdiskError("baidu_pan.relay_unreachable", _("授权服务不可达，请稍后重试"))
    try:
        body = resp.json()
    except ValueError:
        body = {}
    code = str(body.get("err") or "")
    if resp.status_code == 429 or code == "rate_limited":
        logging.warning("[BAIDU_PAN] relay rate limited %s", path)
        raise NetdiskError("baidu_pan.relay_busy", _("授权服务繁忙，请稍后重试"))
    if code != "ok":
        mapped = _RELAY_ERRORS.get(code, "baidu_pan.relay_error")
        logging.warning("[BAIDU_PAN] relay error %s code=%s mapped=%s", path, code or resp.status_code, mapped)
        raise NetdiskError(mapped, str(body.get("msg") or ""))
    data = body.get("data")
    return data if isinstance(data, dict) else {}


def authorize_url(provider=None):
    provider = resolve_provider(provider)
    instance = ensure_instance_id()
    query = urllib.parse.urlencode({
        "instance_id": instance,
        "provider": provider,
        "token": bookbarn_token(),
    })
    return "%s/nsauth/authorize?%s" % (relay_base(), query)


def exchange_bind_code(bind_code, provider=None):
    provider = resolve_provider(provider)
    instance = ensure_instance_id()
    data = relay_post("/nsauth/token", {"bind_code": bind_code, "instance_id": instance})
    values = {
        "BAIDU_PAN_ACCESS_TOKEN": str(data.get("access_token") or ""),
        "BAIDU_PAN_REFRESH_TOKEN": str(data.get("refresh_token") or ""),
        "BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT": _expires_at(data.get("expires_in")),
        "BAIDU_PAN_ACCOUNT": str(data.get("account") or ""),
        "BAIDU_PAN_INSTANCE_ID": instance,
    }
    if not values["BAIDU_PAN_ACCESS_TOKEN"]:
        raise NetdiskError("baidu_pan.relay_error", _("授权服务未返回 access_token"))
    if not persist_credentials(values):
        raise NetdiskError("baidu_pan.credentials_persist_failed", _("授权信息保存失败，请检查配置文件权限"))
    logging.info("[BAIDU_PAN] bind code exchanged provider=%s account=%s", provider, values["BAIDU_PAN_ACCOUNT"])
    return {"provider": provider, "account": values["BAIDU_PAN_ACCOUNT"], "expires_at": values["BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT"]}


def clear_credentials():
    saved = persist_credentials({
        "BAIDU_PAN_ACCESS_TOKEN": "",
        "BAIDU_PAN_REFRESH_TOKEN": "",
        "BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT": 0,
        "BAIDU_PAN_ACCOUNT": "",
    })
    if not saved:
        raise NetdiskError("baidu_pan.credentials_persist_failed", _("授权信息清除失败，请检查配置文件权限"))
    return True


def token_state():
    token = str(CONF.get("BAIDU_PAN_ACCESS_TOKEN") or "")
    refresh = str(CONF.get("BAIDU_PAN_REFRESH_TOKEN") or "")
    expires = _int(CONF.get("BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT"))
    return {
        "authorized": bool(token or refresh),
        "account": str(CONF.get("BAIDU_PAN_ACCOUNT") or ""),
        "token_expires_at": expires,
        "token_expires_text": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(expires)) if expires else "",
        "access_valid": bool(token) and (not expires or expires - time.time() > REFRESH_MARGIN),
    }


def _expires_at(expires_in):
    seconds = _int(expires_in)
    return int(time.time()) + seconds if seconds else 0


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class BaiduPanOpenClient(object):
    def __init__(self, provider=None):
        self.provider = resolve_provider(provider)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "pan.baidu.com", "Accept": "application/json, text/plain, */*"})
        self.access_token = str(CONF.get("BAIDU_PAN_ACCESS_TOKEN") or "")
        self.refresh_token = str(CONF.get("BAIDU_PAN_REFRESH_TOKEN") or "")
        self.expires_at = _int(CONF.get("BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT"))
        self.account = str(CONF.get("BAIDU_PAN_ACCOUNT") or "")

    def authorized(self):
        return bool(self.access_token or self.refresh_token)

    def ensure_token(self):
        if self.access_token and (not self.expires_at or self.expires_at - time.time() > REFRESH_MARGIN):
            return self.access_token
        return self.refresh()

    def refresh(self):
        with _refresh_lock:
            token = str(CONF.get("BAIDU_PAN_ACCESS_TOKEN") or "")
            expires = _int(CONF.get("BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT"))
            if token and (not expires or expires - time.time() > REFRESH_MARGIN):
                self.access_token, self.expires_at = token, expires
                return token
            refresh_token = str(CONF.get("BAIDU_PAN_REFRESH_TOKEN") or "")
            if not refresh_token:
                raise NetdiskError("baidu_pan.oauth_missing", _("请先在系统设置中完成授权下载"))
            instance = ensure_instance_id()
            logging.info("[BAIDU_PAN] refreshing access token provider=%s", self.provider)
            data = relay_post("/nsauth/refresh", {"refresh_token": refresh_token, "instance_id": instance})
            values = {
                "BAIDU_PAN_ACCESS_TOKEN": str(data.get("access_token") or ""),
                "BAIDU_PAN_REFRESH_TOKEN": str(data.get("refresh_token") or refresh_token),
                "BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT": _expires_at(data.get("expires_in")),
            }
            if not values["BAIDU_PAN_ACCESS_TOKEN"]:
                raise NetdiskError("baidu_pan.relay_error", _("授权服务未返回 access_token"))
            if data.get("account"):
                values["BAIDU_PAN_ACCOUNT"] = str(data["account"])
            if not persist_credentials(values):
                raise NetdiskError("baidu_pan.credentials_persist_failed", _("授权信息保存失败，请检查配置文件权限"))
            self.access_token = values["BAIDU_PAN_ACCESS_TOKEN"]
            self.refresh_token = values["BAIDU_PAN_REFRESH_TOKEN"]
            self.expires_at = values["BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT"]
            return self.access_token

    def ensure_app_dir(self):
        path = app_dir()
        try:
            self.list_dir(path, 1, 1)
            return path
        except NetdiskError as err:
            if err.code != "baidu_pan.app_dir_missing":
                raise
            logging.info("[BAIDU_PAN] app dir missing, creating %s", path)
        try:
            self.create_dir(path)
        except NetdiskError as err:
            logging.warning("[BAIDU_PAN] create app dir failed: %s", err)
        try:
            self.list_dir(path, 1, 1)
        except NetdiskError:
            raise NetdiskError("baidu_pan.app_dir_missing", _("应用目录不存在，请先在百度网盘网页端创建并上传电子书"))
        return path

    def list_dir(self, path, page=1, num=LIST_PAGE_SIZE):
        num = max(1, min(int(num or LIST_PAGE_SIZE), 2000))
        start = max(int(page or 1) - 1, 0) * num

        def call():
            data = self._json("GET", XPAN_FILE, {
                "method": "list", "access_token": self.ensure_token(), "dir": path,
                "start": start, "limit": num, "web": 1, "order": "name",
            })
            return data.get("list") or [], _int(data.get("has_more"))

        return self._with_retry(call)

    def create_dir(self, path):
        def call():
            return self._json("POST", XPAN_FILE, {
                "method": "create", "access_token": self.ensure_token(),
            }, data={"path": path, "isdir": 1, "rtype": 1})

        try:
            self._with_retry(call)
        except NetdiskError as err:
            if err.code == "baidu_pan.dir_exists":
                return False
            logging.error("[BAIDU_PAN] create dir failed path=%s err=%s", path, err)
            raise
        return True

    def file_metas(self, fs_ids):
        ids = [int(x) for x in fs_ids if x]
        if not ids:
            return {}

        def call():
            data = self._json("GET", XPAN_MULTIMEDIA, {
                "method": "filemetas", "access_token": self.ensure_token(),
                "fsids": json.dumps(ids), "dlink": 1, "thumb": 0,
            })
            return {_int(item.get("fs_id")): item.get("dlink") for item in (data.get("list") or [])}

        return self._with_retry(call)

    def download(self, dlink, local_path, progress_cb=None, cancel_cb=None, size=0):
        url = self._with_token(dlink)
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        if size > CHUNK_THRESHOLD:
            return self._download_chunked(url, local_path, size, progress_cb, cancel_cb)
        return self._download_stream(url, local_path, progress_cb, cancel_cb, None)

    def _download_chunked(self, url, local_path, size, progress_cb, cancel_cb):
        part = local_path + ".part"
        done = os.path.getsize(part) if os.path.exists(part) else 0
        with open(part, "ab" if done else "wb") as fh:
            while done < size:
                end = min(done + CHUNK_SIZE - 1, size - 1)
                resp = self._open_download(url, {"Range": "bytes=%d-%d" % (done, end)})
                try:
                    if resp.status_code != 206:
                        break
                    for chunk in resp.iter_content(chunk_size=256 * 1024):
                        if cancel_cb and cancel_cb():
                            raise DownloadCancelled()
                        if not chunk:
                            continue
                        fh.write(chunk)
                        if progress_cb:
                            progress_cb(len(chunk))
                finally:
                    resp.close()
                current = os.path.getsize(part)
                if current <= done:
                    break
                done = current
        if os.path.getsize(part) < size:
            return self._download_stream(url, local_path, progress_cb, cancel_cb, None)
        os.replace(part, local_path)
        return os.path.getsize(local_path)

    def _download_stream(self, url, local_path, progress_cb, cancel_cb, offset):
        part = local_path + ".part"
        if offset is None:
            offset = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {}
        if offset:
            headers["Range"] = "bytes=%d-" % offset
        resp = self._open_download(url, headers)
        try:
            if offset and resp.status_code != 206:
                offset = 0
            with open(part, "ab" if offset else "wb") as fh:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if cancel_cb and cancel_cb():
                        raise DownloadCancelled()
                    if not chunk:
                        continue
                    fh.write(chunk)
                    if progress_cb:
                        progress_cb(len(chunk))
        finally:
            resp.close()
        os.replace(part, local_path)
        return os.path.getsize(local_path)

    def _open_download(self, url, extra_headers):
        headers = {"User-Agent": "pan.baidu.com"}
        headers.update(extra_headers or {})
        try:
            resp = self.session.get(url, headers=headers, stream=True, timeout=(REQUEST_TIMEOUT, DOWNLOAD_TIMEOUT), allow_redirects=True)
        except requests.RequestException as err:
            logging.error("[BAIDU_PAN] download request failed: %s", err)
            raise NetdiskError("baidu_pan.download_failed", _("下载失败，请检查网络"))
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code not in (200, 206) or "application/json" in content_type:
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            resp.close()
            errno = _int(payload.get("errno") or payload.get("error_code"))
            if errno in _TOKEN_ERRNOS:
                raise NetdiskError("baidu_pan.oauth_expired", _("下载授权已失效"))
            raise NetdiskError("baidu_pan.download_failed", str(payload.get("show_msg") or _("下载失败，请稍后重试")))
        return resp

    def _with_token(self, url):
        if not url:
            raise NetdiskError("baidu_pan.download_failed", _("获取下载地址失败"))
        if "access_token=" in url:
            return url
        token = self.ensure_token()
        joiner = "&" if "?" in url else "?"
        return "%s%saccess_token=%s" % (url, joiner, urllib.parse.quote(token, safe=""))

    def _with_retry(self, call):
        try:
            return call()
        except _TokenExpired:
            logging.info("[BAIDU_PAN] access token rejected, refresh once")
            self.refresh()
            return call()

    def _json(self, method, url, params, data=None):
        try:
            resp = self.session.request(method, url, params=params, data=data, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as err:
            logging.error("[BAIDU_PAN] openapi request failed %s: %s", params.get("method"), err)
            raise NetdiskError("baidu_pan.login_failed", _("无法连接百度网盘，请检查网络后重试"))
        try:
            payload = resp.json()
        except ValueError:
            logging.error("[BAIDU_PAN] openapi non-json %s", params.get("method"))
            raise NetdiskError("baidu_pan.login_failed", _("百度网盘返回了无法解析的内容"))
        errno = _int(payload.get("errno") or payload.get("error_code"))
        if errno in _TOKEN_ERRNOS:
            raise _TokenExpired()
        if errno != 0:
            code = _ERRNO_CODES.get(errno, "baidu_pan.download_failed")
            logging.error("[BAIDU_PAN] openapi errno=%s code=%s", errno, code)
            raise NetdiskError(code, str(payload.get("show_msg") or payload.get("errmsg") or ""))
        return payload


class DownloadCancelled(Exception):
    pass
