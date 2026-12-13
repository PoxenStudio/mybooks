#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""百度网盘分享链接导入接口。"""

import asyncio
import logging

import tornado.escape

from webserver import loader
from webserver.handlers.base import BaseHandler, js, is_admin
from webserver.handlers.email_import import _same_origin
from webserver.i18n import _
from webserver.services.audios_import import AudioBookImporter
from webserver.services.baidu_pan import (
    BaiduPanClient,
    BaiduPanError,
    BaiduPanImportService,
)
from webserver.services.email_import_lib import as_bool
from webserver.services.scan_service import ScanService

CONF = loader.get_settings()


def _disabled():
    return {"err": "baidu_pan.disabled", "msg": _("请先在系统设置中启用网盘导入")}


def _cookie_missing():
    return {"err": "baidu_pan.cookie_missing", "msg": _("请先在系统设置中填写百度网盘登录信息")}


def _busy_error():
    if BaiduPanImportService.is_running():
        return {"err": "baidu_pan.running", "msg": _("已有网盘导入任务正在运行")}
    if ScanService.is_importing() or ScanService.is_bulk_deleting() or AudioBookImporter.is_running():
        return {"err": "baidu_pan.busy", "msg": _("其它导入或删除任务正在运行，请稍后再试")}
    return None


def _payload(handler):
    try:
        data = tornado.escape.json_decode(handler.request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _share_args(data):
    url = str(data.get("url") or "").strip()
    pwd = str(data.get("pwd") or "").strip()
    recursive = as_bool(data.get("recursive"), True)
    if len(url) > 2048 or len(pwd) > 16:
        return None
    return url, pwd, recursive


class BaiduPanStatus(BaseHandler):
    @js
    @is_admin
    def get(self):
        running = BaiduPanImportService.is_running()
        task = BaiduPanImportService.get_status()
        if running and task.get("stage") == "importing":
            total = ScanService.total_files_in_task()
            counts = ScanService.status_count()
            processed = max(total - counts.get("ready", 0), 0)
            task["import_total"] = total
            task["import_processed"] = processed
            task["imported_books"] = counts.get("imported", 0)
            task["percent"] = int(processed * 100 / total) if total else 0
        return {
            "err": "ok",
            "enabled": as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False),
            "running": running,
            "task": task,
        }


class BaiduPanCheck(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        if not as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False):
            return _disabled()
        if not (CONF.get("BAIDU_PAN_COOKIE") or "").strip():
            return _cookie_missing()
        busy = _busy_error()
        if busy:
            return busy
        data = _payload(self)
        args = _share_args(data) if data is not None else None
        if not args:
            return {"err": "params.error", "msg": _("参数错误")}
        url, pwd, recursive = args
        service = BaiduPanImportService()
        loop = asyncio.get_running_loop()
        try:
            share = await loop.run_in_executor(None, service.check, url, pwd, recursive)
            return {"err": "ok", "msg": _("校验成功"), "share": share}
        except BaiduPanError as err:
            logging.warning("[BAIDU_PAN] check failed: %s", err)
            return {"err": err.code, "msg": err.msg}
        except Exception as err:
            logging.error("[BAIDU_PAN] check error: %s", err)
            return {"err": "baidu_pan.check_failed", "msg": _("校验分享失败，请稍后重试")}


class BaiduPanRun(BaseHandler):
    @js
    @is_admin
    def post(self):
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        if not as_bool(CONF.get("ENABLE_BAIDU_PAN_IMPORT", False), False):
            return _disabled()
        if not (CONF.get("BAIDU_PAN_COOKIE") or "").strip():
            return _cookie_missing()
        busy = _busy_error()
        if busy:
            return busy
        data = _payload(self)
        args = _share_args(data) if data is not None else None
        if not args:
            return {"err": "params.error", "msg": _("参数错误")}
        url, pwd, recursive = args
        BaiduPanImportService().do_import(self.user_id(), url, pwd, recursive)
        return {"err": "ok", "msg": _("网盘导入任务已启动")}


class BaiduPanCancel(BaseHandler):
    @js
    @is_admin
    def post(self):
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        if not BaiduPanImportService.request_cancel():
            return {"err": "baidu_pan.not_running", "msg": _("当前没有正在运行的网盘导入任务")}
        if ScanService.is_importing():
            ScanService.cancel()
        return {"err": "ok", "msg": _("正在取消网盘导入任务")}


def _test_login(cookie):
    client = BaiduPanClient(cookie)
    quota = client.quota()
    token = client.bdstoken()
    if not token:
        raise BaiduPanError("baidu_pan.login_failed", _("登录信息已失效，请重新登录百度网盘后更新"))
    return quota


class BaiduPanTestLogin(BaseHandler):
    @js
    @is_admin
    async def post(self):
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        data = _payload(self) or {}
        cookie = str(data.get("cookie") or "").strip() or str(CONF.get("BAIDU_PAN_COOKIE") or "").strip()
        if not cookie:
            return _cookie_missing()
        loop = asyncio.get_running_loop()
        try:
            account = await loop.run_in_executor(None, _test_login, cookie)
            return {"err": "ok", "msg": _("连接成功"), "account": account}
        except BaiduPanError as err:
            logging.warning("[BAIDU_PAN] test login failed: %s", err)
            return {"err": err.code, "msg": err.msg}
        except Exception as err:
            logging.error("[BAIDU_PAN] test login error: %s", err)
            return {"err": "baidu_pan.login_failed", "msg": _("连接失败，请检查登录信息")}


def routes():
    return [
        (r"/api/admin/baidu_pan/status", BaiduPanStatus),
        (r"/api/admin/baidu_pan/check", BaiduPanCheck),
        (r"/api/admin/baidu_pan/run", BaiduPanRun),
        (r"/api/admin/baidu_pan/cancel", BaiduPanCancel),
        (r"/api/admin/baidu_pan/test_login", BaiduPanTestLogin),
    ]
