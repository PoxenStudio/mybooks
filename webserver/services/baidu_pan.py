#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""百度网盘分享链接导入：网页 Cookie 适配层与后台任务服务。"""

import concurrent.futures
import datetime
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
from webserver.services.scan_service import ImportOptions, ScanService

CONF = loader.get_settings()

MEGA_BYTES = 1024 * 1024
PAN_HOST = "pan.baidu.com"
CLOUD_IMPORT_ROOT = "/apps/mybooks-import"

DOWNLOAD_WORKERS = 2
MAX_DEPTH = 20
MAX_DIRS = 500
TRANSFER_BATCH = 999
REQUEST_TIMEOUT = 30
DOWNLOAD_TIMEOUT = 120
DOWNLOAD_RETRY = 3
LIST_PAGE_SIZE = 100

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


class BaiduPanError(Exception):
    def __init__(self, code, msg=""):
        self.code = code
        self.msg = msg or code
        super(BaiduPanError, self).__init__(self.msg)


class _Cancelled(Exception):
    pass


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
    msg = str(data.get("show_msg") or data.get("err_msg") or default_msg or code)
    logging.error("[BAIDU_PAN] errno=%s code=%s msg=%s", errno, code, msg)
    raise BaiduPanError(code, msg)


def parse_share_url(raw):
    """解析分享链接，返回 (surl, shorturl, pwd)。surl 不含前导 1，shorturl 为 /s/ 后的完整片段。"""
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


def _config_int(key, default, minimum, maximum):
    try:
        value = int(CONF.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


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
        return urllib.parse.quote(urllib.parse.unquote(self.randsk), safe="")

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
        if self.randsk:
            params["sekey"] = self._sekey()
        data = self._json("GET", self.BASE + "/share/list", "baidu_pan.login_failed", params=params)
        return data.get("list") or []

    def make_dir(self, cloud_path):
        current = ""
        for part in [p for p in cloud_path.split("/") if p]:
            current += "/" + part
            self._mkdir_one(current)

    def _mkdir_one(self, path):
        resp = self._request(
            "GET", self.PCS + "/file",
            params={"method": "mkdir", "path": path, "app_id": 778750},
            headers={"User-Agent": _PCS_UA},
        )
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        errno = _errno_of(payload)
        if errno in (0, -8, 4):
            return True
        token = self.bdstoken()
        if token:
            resp = self._request(
                "POST", self.BASE + "/api/create",
                params={"a": "commit", "bdstoken": token},
                data={"path": path, "isdir": 1, "block_list": "[]", "size": 0},
            )
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            if _errno_of(payload) in (0, -8):
                return True
        code = "baidu_pan.cloud_no_space" if errno == -32 else "baidu_pan.download_failed"
        raise BaiduPanError(code, _("创建网盘目录失败"))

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

    def download(self, cloud_path, local_path, progress_cb=None, cancel_cb=None):
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        part = local_path + ".part"
        offset = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"User-Agent": _PCS_UA}
        if offset:
            headers["Range"] = "bytes=%d-" % offset
        try:
            resp = self.session.get(
                self.PCS + "/file",
                params={"method": "download", "path": cloud_path, "app_id": 778750},
                headers=headers, stream=True,
                timeout=(self.timeout, DOWNLOAD_TIMEOUT), allow_redirects=True,
            )
        except requests.RequestException as err:
            logging.error("[BAIDU_PAN] download request failed: %s", err)
            raise BaiduPanError("baidu_pan.download_failed", _("下载失败，请检查网络"))
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code not in (200, 206) or "application/json" in content_type:
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            resp.close()
            _raise_errno(payload, "baidu_pan.download_failed")
            raise BaiduPanError("baidu_pan.download_failed", _("下载失败，请稍后重试"))
        if offset and resp.status_code != 206:
            offset = 0
        try:
            with open(part, "ab" if offset else "wb") as fh:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if cancel_cb and cancel_cb():
                        raise _Cancelled()
                    if not chunk:
                        continue
                    fh.write(chunk)
                    if progress_cb:
                        progress_cb(len(chunk))
        finally:
            resp.close()
        os.replace(part, local_path)
        return os.path.getsize(local_path)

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


def enumerate_share(client, shareid, uk, recursive):
    files = []
    queue = [("/", 0)]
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
            items = client.list_share(shareid, uk, current, page)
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
            if len(items) < LIST_PAGE_SIZE:
                break
            page += 1
    logging.info(
        "[BAIDU_PAN] enumerated %d files (dirs=%d, truncated=%s)", len(files), visited, truncated
    )
    return files, truncated


def existing_remote_paths(session, share_url):
    rows = (
        session.query(ScanFile)
        .filter(ScanFile.path == share_url)
        .filter(ScanFile.import_type == constants.IMPORT_TYPE_BAIDU_PAN)
        .filter(ScanFile.status.in_([ScanFile.IMPORTED, ScanFile.EXIST]))
        .all()
    )
    paths = set()
    for row in rows:
        info = (row.data or {}).get("baidu_pan") or {}
        remote_path = info.get("remote_path")
        if remote_path:
            paths.add(remote_path)
    return paths


def summarize_share(share_url, files, truncated, existing):
    max_file_bytes = _config_int("BAIDU_PAN_MAX_FILE_MB", 20, 1, 4096) * MEGA_BYTES
    max_total_bytes = _config_int("BAIDU_PAN_MAX_TOTAL_MB", 20480, 100, 102400) * MEGA_BYTES
    max_files = _config_int("BAIDU_PAN_MAX_FILES", 2000, 1, 10000)

    ebooks = [f for f in files if is_ebook_file(f["name"])]
    oversized = [f for f in ebooks if f["size"] > max_file_bytes]
    supported = [f for f in ebooks if f["size"] <= max_file_bytes]
    if ebooks and not supported:
        raise BaiduPanError("baidu_pan.all_files_too_large", _("分享中的电子书都超过了单文件大小限制"))
    if not supported:
        raise BaiduPanError("baidu_pan.empty", _("分享中没有可导入的电子书"))
    candidates = [f for f in supported if f["path"] not in existing]
    total_bytes = sum(f["size"] for f in candidates)
    if len(candidates) > max_files:
        raise BaiduPanError("baidu_pan.too_many_files", _("分享中的文件数超过上限"))
    if total_bytes > max_total_bytes:
        raise BaiduPanError("baidu_pan.too_large", _("分享总大小超过上限"))
    return {
        "url": share_url,
        "total_files": len(files),
        "supported_files": len(candidates),
        "oversized_files": len(oversized),
        "already_imported": len(supported) - len(candidates),
        "total_bytes": total_bytes,
        "truncated": truncated,
        "candidates": candidates,
    }


class BaiduPanImportService(AsyncService):
    static_is_running = False
    static_cancel = False
    static_task_id = 0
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

    @staticmethod
    def _task_dir(task_id):
        return os.path.join(CONF.get("upload_path", "/data/books/upload/"), "baidupan", str(task_id))

    def _next_import_id(self):
        candidate = int(time.time()) % 2147483647 or 1
        while self.session.query(ScanFile.id).filter(ScanFile.import_id == candidate).first():
            candidate = candidate + 1 if candidate < 2147483647 else 1
        return candidate

    def _resolve_share(self, client, share_url, pwd):
        surl, shorturl, url_pwd = parse_share_url(share_url)
        pwd = (pwd or "").strip() or url_pwd
        info = client.shorturl_info(shorturl)
        need_password = bool(info.get("need_password")) or bool(info.get("passcode"))
        if need_password:
            if not pwd:
                raise BaiduPanError("baidu_pan.password_required", _("该分享需要提取码"))
            client.verify(surl, pwd)
        return normalize_share_url(shorturl), info

    def _enumerate(self, client, info, recursive):
        shareid = info.get("shareid")
        uk = info.get("uk")
        if not shareid or not uk:
            raise BaiduPanError("baidu_pan.share_not_found", _("无法获取分享信息"))
        return enumerate_share(client, shareid, uk, bool(recursive))

    def check(self, share_url, pwd="", recursive=True):
        client = BaiduPanClient(CONF.get("BAIDU_PAN_COOKIE", ""))
        normalized, info = self._resolve_share(client, share_url, pwd)
        files, truncated = self._enumerate(client, info, recursive)
        session = AsyncService().scoped_session()
        try:
            existing = existing_remote_paths(session, normalized)
        finally:
            session.close()
        plan = summarize_share(normalized, files, truncated, existing)
        plan.pop("candidates", None)
        return plan

    @AsyncService.register_service
    def do_import(self, user_id, share_url, pwd="", recursive=True):
        with ScanService.task_claim_lock:
            if BaiduPanImportService.static_is_running:
                self.add_msg(user_id=user_id, status="error", msg=_("已有网盘导入任务正在运行"))
                return
            if ScanService.is_importing() or ScanService.is_bulk_deleting():
                self.add_msg(user_id=user_id, status="error", msg=_("其它导入或删除任务正在运行，请稍后再试"))
                return
            BaiduPanImportService.static_is_running = True

        BaiduPanImportService.static_cancel = False
        BaiduPanImportService.static_status = {
            "stage": "checking",
            "message": _("正在校验分享链接"),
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
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
            "share_url": "",
        }
        task_id = None
        client = None
        cloud_root = None
        local_root = None
        try:
            task = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_BAIDU_PAN,
                service_item=_("百度网盘导入"),
                progress=0,
                progress_data={"stage": "checking"},
            )
            task_id = task.id
        except Exception as err:
            logging.error("[BAIDU_PAN] failed to create background task: %s", err)

        try:
            client = BaiduPanClient(CONF.get("BAIDU_PAN_COOKIE", ""))
            normalized, info = self._resolve_share(client, share_url, pwd)
            import_id = self._next_import_id()
            BaiduPanImportService.static_task_id = import_id
            BaiduPanImportService._set_status(share_url=normalized)

            files, truncated = self._enumerate(client, info, recursive)
            self.session.rollback()
            existing = existing_remote_paths(self.session, normalized)
            plan = summarize_share(normalized, files, truncated, existing)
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
            if not candidates:
                BaiduPanImportService._set_status(
                    stage="completed",
                    message=_("该分享的电子书都已导入过"),
                    percent=100,
                    finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                )
                self._finish_background(task_id)
                return

            cloud_root = CLOUD_IMPORT_ROOT + "/" + str(import_id)
            client.make_dir(cloud_root)
            self._transfer_files(client, info, candidates, cloud_root)
            if BaiduPanImportService.static_cancel:
                raise _Cancelled()

            local_root = self._task_dir(import_id)
            downloaded = self._download_files(client, candidates, cloud_root, local_root)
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
            self._run_scan_import(user_id, import_id, normalized, downloaded)

            if BaiduPanImportService.static_cancel:
                raise _Cancelled()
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
        except BaiduPanError as err:
            logging.error("[BAIDU_PAN] failed: %s", err)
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
            if client is not None:
                self._cleanup(client, cloud_root, local_root)
            BaiduPanImportService.static_is_running = False
            BaiduPanImportService.static_cancel = False

    def _finish_background(self, task_id, error_message=None):
        if not task_id:
            return
        try:
            BackgroundService().complete_task(task_id=task_id, error_message=error_message)
        except Exception as err:
            logging.warning("[BAIDU_PAN] complete task failed: %s", err)

    def _transfer_files(self, client, info, candidates, cloud_root):
        groups = {}
        for item in candidates:
            groups.setdefault(item["dir"].strip("/"), []).append(item)
        for rel_dir, items in groups.items():
            target = cloud_root + ("/" + rel_dir if rel_dir else "")
            if rel_dir:
                client.make_dir(target)
            for start in range(0, len(items), TRANSFER_BATCH):
                if BaiduPanImportService.static_cancel:
                    raise _Cancelled()
                batch = items[start:start + TRANSFER_BATCH]
                client.transfer(info["shareid"], info["uk"], [x["fs_id"] for x in batch], target)
                for item in batch:
                    item["cloud_path"] = target + "/" + item["name"]

    def _download_files(self, client, candidates, cloud_root, local_root):
        done = []
        lock = threading.Lock()
        counter = {"files": 0, "bytes": 0}

        def cancel_cb():
            return BaiduPanImportService.static_cancel

        def download_one(item):
            parts = relative_parts(item["path"])
            local_path = os.path.join(local_root, *parts) if parts else os.path.join(local_root, item["name"])
            last_error = None
            for attempt in range(1, DOWNLOAD_RETRY + 1):
                if cancel_cb():
                    raise _Cancelled()
                try:
                    client.download(
                        item["cloud_path"],
                        local_path,
                        lambda size: self._on_download_bytes(counter, lock, size),
                        cancel_cb,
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
                except _Cancelled:
                    raise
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

    def _run_scan_import(self, user_id, import_id, share_url, items):
        local_files = [item["local_path"] for item in items]
        start_ts = time.time()
        ScanService().do_import(local_files, user_id, ImportOptions(import_id=import_id))
        started = False
        while True:
            time.sleep(1)
            if BaiduPanImportService.static_cancel:
                ScanService.cancel()
            running = ScanService.is_importing()
            if running and ScanService.importing_id() == import_id:
                started = True
            if started:
                if not running:
                    break
                continue
            if running:
                continue
            self.session.rollback()
            pending = (
                self.session.query(ScanFile.id)
                .filter(ScanFile.import_id == import_id)
                .first()
            )
            if pending:
                started = True
                continue
            if time.time() - start_ts > 60:
                raise BaiduPanError("baidu_pan.import_failed", _("图书入库未能启动，请稍后重试"))
        self._write_back_rows(import_id, share_url, items)

    def _write_back_rows(self, import_id, share_url, items):
        mapping = {os.path.abspath(item["local_path"]): item for item in items}
        imported = exist = 0
        self.session.rollback()
        rows = self.session.query(ScanFile).filter(ScanFile.import_id == import_id).all()
        if not rows:
            logging.warning("[BAIDU_PAN] no scanfiles rows for import_id=%s", import_id)
        for row in rows:
            item = mapping.get(os.path.abspath(row.path or ""))
            row.import_type = constants.IMPORT_TYPE_BAIDU_PAN
            row.path = share_url
            data = dict(row.data or {})
            if item:
                data["baidu_pan"] = {
                    "share_url": share_url,
                    "remote_path": item["path"],
                    "remote_fs_id": item["fs_id"],
                    "remote_md5": item["md5"],
                    "size": item["size"],
                    "local_path": item["local_path"],
                    "task_id": import_id,
                }
                row.name = item["name"]
            else:
                data.setdefault("baidu_pan", {"share_url": share_url, "task_id": import_id})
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

    def _cleanup(self, client, cloud_root, local_root):
        if cloud_root:
            try:
                client.remove(cloud_root)
            except Exception as err:
                logging.warning("[BAIDU_PAN] cleanup cloud dir failed: %s", err)
        if local_root:
            shutil.rmtree(local_root, ignore_errors=True)
