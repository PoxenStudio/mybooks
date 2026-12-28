#!/usr/bin/env python3

"""
百度网盘导入与授权接口。
@author: PoxenStudio
"""

import asyncio
import logging

import tornado.escape

from webserver import loader
from webserver.handlers.base import BaseHandler, js, is_admin
from webserver.handlers.email_import import _same_origin
from webserver.i18n import _
from webserver.services import baidu_pan_open
from webserver.services.audios_import import AudioBookImporter
from webserver.services.baidu_pan import (
    BaiduPanClient,
    BaiduPanError,
    BaiduPanImportService,
    browse_share,
    is_ebook_file,
    parse_share_url,
)
from webserver.services.baidu_pan_open import (
    BaiduPanOpenClient,
    app_dir,
    bookbarn_ready,
    normalize_app_dir,
    transfer_root,
)
from webserver.services.email_import_lib import as_bool
from webserver.services.netdisk_provider import NetdiskError, resolve_provider
from webserver.services.scan_service import ScanService

CONF = loader.get_settings()

BROWSE_MIN = 10
BROWSE_MAX = 200
BROWSE_DEFAULT = 50


def _ok(data=None, msg=""):
    return {"err": "ok", "msg": msg, "data": data}


def _err(code, msg):
    return {"err": code, "msg": msg, "data": None}


def _disabled():
    return _err("baidu_pan.disabled", _("请先在系统设置中启用网盘导入"))


def _not_authorized():
    return _err("baidu_pan.oauth_missing", _("请先在系统设置中完成授权下载"))


def _busy_error():
    if BaiduPanImportService.is_running():
        return _err("baidu_pan.running", _("已有网盘导入任务正在运行"))
    if ScanService.is_importing() or ScanService.is_bulk_deleting() or AudioBookImporter.is_running():
        return _err("baidu_pan.busy", _("其它导入或删除任务正在运行，请稍后再试"))
    return None


def _payload(handler):
    try:
        data = tornado.escape.json_decode(handler.request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _mode_of(data):
    mode = str((data or {}).get("mode") or "").strip().lower()
    return mode if mode in ("netdisk", "share") else None


def _share_args(data):
    url = str(data.get("url") or "").strip()
    pwd = str(data.get("pwd") or "").strip()
    recursive = as_bool(data.get("recursive"), True)
    if len(url) > 2048 or len(pwd) > 16:
        return None
    files = []
    raw_files = data.get("files")
    if raw_files is not None:
        if not isinstance(raw_files, list) or len(raw_files) > 2000:
            return None
        for item in raw_files:
            if not isinstance(item, dict):
                return None
            path = str(item.get("path") or "").strip()
            name = str(item.get("name") or "").strip()
            parts = [p for p in path.split("/") if p]
            if not path.startswith("/") or len(path) > 1024 or len(name) > 255:
                return None
            if not parts or any(p in (".", "..") for p in parts):
                return None
            try:
                fs_id = int(item.get("fs_id") or 0)
                size = int(item.get("size") or 0)
            except (TypeError, ValueError):
                return None
            files.append({
                "path": path,
                "name": name,
                "fs_id": fs_id,
                "size": max(size, 0),
                "isdir": as_bool(item.get("isdir"), False),
            })
    return url, pwd, recursive, files


def _netdisk_args(data):
    dir_path = str(data.get("dir") or "").strip()
    recursive = as_bool(data.get("recursive"), True)
    if len(dir_path) > 1024:
        return None
    files = []
    raw_files = data.get("files")
    if raw_files is not None:
        if not isinstance(raw_files, list) or len(raw_files) > 2000:
            return None
        for item in raw_files:
            if not isinstance(item, dict):
                return None
            path = str(item.get("path") or "").strip()
            name = str(item.get("name") or "").strip()
            if not path or len(path) > 1024 or len(name) > 255:
                return None
            try:
                fs_id = int(item.get("fs_id") or 0)
                size = int(item.get("size") or 0)
            except (TypeError, ValueError):
                return None
            files.append({
                "path": path,
                "name": name,
                "fs_id": fs_id,
                "size": max(size, 0),
                "md5": str(item.get("md5") or ""),
            })
    return dir_path, recursive, files


def _check_mode_ready(mode, provider, data):
    service = BaiduPanImportService()
    try:
        service.check_prerequisites(mode, provider)
    except NetdiskError as err:
        return _err(err.code, err.msg)
    if mode == "netdisk":
        args = _netdisk_args(data)
        if not args:
            return _err("params.error", _("参数错误"))
        try:
            normalize_app_dir(args[0])
        except NetdiskError as err:
            return _err(err.code, err.msg)
    else:
        args = _share_args(data)
        if not args:
            return _err("params.error", _("参数错误"))
        try:
            parse_share_url(args[0])
        except NetdiskError as err:
            return _err(err.code, err.msg)
    return None


def _status_payload():
    running = BaiduPanImportService.is_running()
    task = BaiduPanImportService.get_status()
    if running and task.get("stage") == "importing":
        task_import_id = task.get("import_id")
        if ScanService.is_importing() and (
            not task_import_id or ScanService.importing_id() == task_import_id
        ):
            counts, processed, total = ScanService.import_progress()
            task["import_total"] = total
            task["import_processed"] = processed
            task["imported_books"] = counts.get("imported", 0)
            task["percent"] = int(processed * 100 / total) if total else 0
    token = baidu_pan_open.token_state()
    return {
        "enabled": as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False),
        "auto_transfer": as_bool(CONF.get("ENABLE_BAIDU_PAN_AUTO_TRANSFER", False), False),
        "cookie_configured": bool((CONF.get("BAIDU_PAN_COOKIE") or "").strip()),
        "provider": resolve_provider(None),
        "running": running,
        "task": task,
        "authorized": token["authorized"],
        "account": token["account"],
        "token_expires_at": token["token_expires_at"],
        "app_dir": app_dir(),
        "transfer_root": transfer_root(),
    }


def _browse(provider, dir_path, page, num):
    client = BaiduPanOpenClient(provider)
    path = normalize_app_dir(dir_path)
    client.ensure_app_dir()
    items, has_more = client.list_dir(path, page, num)
    dirs = []
    ebooks = []
    for item in items:
        name = item.get("server_filename") or ""
        if item.get("isdir"):
            dirs.append({"name": name, "path": item.get("path") or ""})
        elif is_ebook_file(name):
            ebooks.append({
                "name": name,
                "path": item.get("path") or "",
                "size": int(item.get("size") or 0),
                "fs_id": int(item.get("fs_id") or 0),
            })
    root = app_dir()
    breadcrumb = [{"name": root.rsplit("/", 1)[-1] or root, "path": root}]
    if path != root:
        cursor = root
        for part in path[len(root) + 1:].split("/"):
            cursor = cursor + "/" + part
            breadcrumb.append({"name": part, "path": cursor})
    return {
        "dir": path,
        "page": page,
        "num": num,
        "has_more": bool(has_more),
        "breadcrumb": breadcrumb,
        "dirs": dirs,
        "ebooks": ebooks,
    }


class BaiduPanStatus(BaseHandler):
    @js
    @is_admin
    def get(self):
        try:
            return _ok(_status_payload())
        except NetdiskError as err:
            return _err(err.code, err.msg)


class BaiduPanAuthorizeStart(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        if not bookbarn_ready():
            return _err("bookbarn.token_required", _("请先启用书栈服务并获取有效的 Token，再发起网盘授权"))
        data = _payload(self) or {}
        loop = asyncio.get_running_loop()
        try:
            url = await loop.run_in_executor(None, baidu_pan_open.authorize_url, data.get("provider"))
            return _ok({"authorize_url": url})
        except NetdiskError as err:
            return _err(err.code, err.msg)


class BaiduPanAuthorizeExchange(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        if not bookbarn_ready():
            return _err("bookbarn.token_required", _("请先启用书栈服务并获取有效的 Token，再发起网盘授权"))
        data = _payload(self) or {}
        bind_code = str(data.get("bind_code") or "").strip()
        if not bind_code or len(bind_code) > 128:
            return _err("params.error", _("请填写绑定码"))
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(None, baidu_pan_open.exchange_bind_code, bind_code, data.get("provider"))
            return _ok(result, _("授权成功"))
        except NetdiskError as err:
            return _err(err.code, err.msg)


class BaiduPanAuthorizeRevoke(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, baidu_pan_open.clear_credentials)
            return _ok(None, _("已清除本地授权，请到百度账号「授权管理」中解除应用授权"))
        except NetdiskError as err:
            return _err(err.code, err.msg)


class BaiduPanBrowse(BaseHandler):
    @js
    @is_admin
    async def get(self):
        if not as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False):
            return _disabled()
        try:
            provider = resolve_provider(self.get_argument("provider", ""))
        except NetdiskError as err:
            return _err(err.code, err.msg)
        if not baidu_pan_open.token_state()["authorized"]:
            return _not_authorized()
        dir_path = self.get_argument("dir", "")
        try:
            page = max(int(self.get_argument("page", "1")), 1)
            num = int(self.get_argument("num", str(BROWSE_DEFAULT)))
        except ValueError:
            return _err("params.error", _("参数错误"))
        num = max(BROWSE_MIN, min(BROWSE_MAX, num))
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(None, _browse, provider, dir_path, page, num)
            return _ok(result)
        except NetdiskError as err:
            return _err(err.code, err.msg)
        except Exception as err:
            logging.error("[BAIDU_PAN] browse error: %s", err)
            return _err("baidu_pan.download_failed", _("读取网盘目录失败，请稍后重试"))


class BaiduPanBrowseShare(BaseHandler):
    @js
    @is_admin
    async def get(self):
        return await self._browse_share({
            "url": self.get_argument("url", ""),
            "pwd": self.get_argument("pwd", ""),
            "dir": self.get_argument("dir", ""),
            "page": self.get_argument("page", "1"),
            "num": self.get_argument("num", str(BROWSE_DEFAULT)),
            "provider": self.get_argument("provider", ""),
        })

    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        return await self._browse_share(_payload(self) or {})

    async def _browse_share(self, data):
        if not as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False):
            return _disabled()
        args = _share_args(data)
        if not args:
            return _err("params.error", _("参数错误"))
        try:
            provider = resolve_provider(data.get("provider"))
        except NetdiskError as err:
            return _err(err.code, err.msg)
        try:
            BaiduPanImportService().check_prerequisites("share", provider)
        except NetdiskError as err:
            return _err(err.code, err.msg)
        try:
            page = max(int(data.get("page") or 1), 1)
            num = int(data.get("num") or BROWSE_DEFAULT)
        except (TypeError, ValueError):
            return _err("params.error", _("参数错误"))
        num = max(BROWSE_MIN, min(BROWSE_MAX, num))
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(
                None, browse_share, args[0], args[1], str(data.get("dir") or ""), page, num
            )
            return _ok(result)
        except NetdiskError as err:
            return _err(err.code, err.msg)
        except Exception as err:
            logging.error("[BAIDU_PAN] browse share error: %s", err)
            return _err("baidu_pan.download_failed", _("读取分享目录失败，请稍后重试"))


class BaiduPanCheck(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        if not as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False):
            return _disabled()
        data = _payload(self)
        mode = _mode_of(data)
        if not mode:
            return _err("params.error", _("参数错误"))
        try:
            provider = resolve_provider((data or {}).get("provider"))
        except NetdiskError as err:
            return _err(err.code, err.msg)
        ready_error = _check_mode_ready(mode, provider, data)
        if ready_error:
            return ready_error
        busy = _busy_error()
        if busy:
            return busy
        service = BaiduPanImportService()
        loop = asyncio.get_running_loop()
        try:
            if mode == "netdisk":
                dir_path, recursive, files = _netdisk_args(data)
                plan = await loop.run_in_executor(
                    None, service.check, "netdisk", provider, dir_path, "", "", recursive, files
                )
            else:
                url, pwd, recursive, files = _share_args(data)
                plan = await loop.run_in_executor(
                    None, service.check, "share", provider, "", url, pwd, recursive, files
                )
            return _ok(plan, _("校验成功"))
        except NetdiskError as err:
            logging.warning("[BAIDU_PAN] check failed: %s", err)
            return _err(err.code, err.msg)
        except Exception as err:
            logging.error("[BAIDU_PAN] check error: %s", err)
            return _err("baidu_pan.check_failed", _("校验失败，请稍后重试"))


class BaiduPanRun(BaseHandler):
    @js
    @is_admin
    def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        if not as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False):
            return _disabled()
        data = _payload(self)
        mode = _mode_of(data)
        if not mode:
            return _err("params.error", _("参数错误"))
        try:
            provider = resolve_provider((data or {}).get("provider"))
        except NetdiskError as err:
            return _err(err.code, err.msg)
        ready_error = _check_mode_ready(mode, provider, data)
        if ready_error:
            return ready_error
        busy = _busy_error()
        if busy:
            return busy
        if mode == "netdisk":
            dir_path, recursive, files = _netdisk_args(data)
            BaiduPanImportService().do_import(
                self.user_id(), "netdisk", provider, dir_path, "", "", recursive, files
            )
        else:
            url, pwd, recursive, files = _share_args(data)
            BaiduPanImportService().do_import(
                self.user_id(), "share", provider, "", url, pwd, recursive, files
            )
        return _ok(None, _("网盘导入任务已启动"))


class BaiduPanCancel(BaseHandler):
    @js
    @is_admin
    def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        if not BaiduPanImportService.request_cancel():
            return _err("baidu_pan.not_running", _("当前没有正在运行的网盘导入任务"))
        if ScanService.is_importing():
            ScanService.cancel()
        return _ok(None, _("正在取消网盘导入任务"))


def _test_cookie(cookie):
    client = BaiduPanClient(cookie)
    quota = client.quota()
    token = client.bdstoken()
    if not token:
        raise BaiduPanError("baidu_pan.login_failed", _("登录信息已失效，请重新登录百度网盘后更新"))
    return quota


class BaiduPanTestCookie(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return _err("permission.cross_origin", _("跨域请求被拒绝"))
        data = _payload(self) or {}
        cookie = str(data.get("cookie") or "").strip() or str(CONF.get("BAIDU_PAN_COOKIE") or "").strip()
        if not cookie:
            return _err("baidu_pan.cookie_missing", _("请先在系统设置中填写百度网盘登录信息"))
        loop = asyncio.get_running_loop()
        try:
            account = await loop.run_in_executor(None, _test_cookie, cookie)
            return _ok(account, _("连接成功"))
        except NetdiskError as err:
            logging.warning("[BAIDU_PAN] test cookie failed: %s", err)
            return _err(err.code, err.msg)
        except Exception as err:
            logging.error("[BAIDU_PAN] test cookie error: %s", err)
            return _err("baidu_pan.login_failed", _("连接失败，请检查登录信息"))


def routes():
    return [
        (r"/api/admin/baidu_pan/status", BaiduPanStatus),
        (r"/api/admin/baidu_pan/authorize/start", BaiduPanAuthorizeStart),
        (r"/api/admin/baidu_pan/authorize/exchange", BaiduPanAuthorizeExchange),
        (r"/api/admin/baidu_pan/authorize/revoke", BaiduPanAuthorizeRevoke),
        (r"/api/admin/baidu_pan/browse", BaiduPanBrowse),
        (r"/api/admin/baidu_pan/browse_share", BaiduPanBrowseShare),
        (r"/api/admin/baidu_pan/check", BaiduPanCheck),
        (r"/api/admin/baidu_pan/run", BaiduPanRun),
        (r"/api/admin/baidu_pan/cancel", BaiduPanCancel),
        (r"/api/admin/baidu_pan/test_cookie", BaiduPanTestCookie),
        (r"/api/admin/baidu_pan/test_login", BaiduPanTestCookie),
    ]
