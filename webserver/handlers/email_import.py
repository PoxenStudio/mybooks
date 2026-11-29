#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""邮箱收书：待审核列表、批准/拒绝、状态、测试连接。

权限约定（见项目 docs/ 下的邮箱收书计划，评审文档未随分支提交）：
- 列表/批准/拒绝/状态/立即检查：@is_admin，真正操作数据；
- 测试 IMAP 连接：@auth，与既有 AdminTestMail 同姿态（按用户拍板），
  但只有目标与已保存配置一致时才允许使用保存的凭据。
"""

import asyncio
import datetime
import html
import logging
import threading

import tornado.escape
from sqlalchemy import func

from webserver import loader
from webserver.handlers.base import BaseHandler, auth, js, is_admin
from webserver.i18n import _
from webserver.models import EmailImportItem
from webserver.services.email_import import EmailImportService, ImapClient
from webserver.services.email_import_lib import (
    as_bool,
    clamp_int,
    derive_imap_server,
)

CONF = loader.get_settings()
MAX_ACTION_IDS = 100
_TEST_SEMAPHORE = threading.BoundedSemaphore(2)


def _fmt_time(value):
    if not value:
        return ""
    try:
        return value.strftime("%Y-%m-%d %H:%M:%S")
    except (AttributeError, ValueError):
        return str(value)


def _serialize_item(item):
    return {
        "id": item.id,
        "sender": item.sender or "",
        "subject": item.subject or "",
        "attachment_name": item.attachment_name or "",
        "format": item.format or "",
        "size": int(item.size or 0),
        "status": item.status or "",
        "reason": item.reason or "",
        "book_id": int(item.book_id or 0),
        "import_id": int(item.import_id or 0),
        "received_at": _fmt_time(item.received_at),
        "created_at": _fmt_time(item.created_at),
        "updated_at": _fmt_time(item.updated_at),
    }


def _status_counts(session):
    counts = {status: 0 for status in EmailImportItem.ALL_STATUSES}
    rows = (
        session.query(EmailImportItem.status, func.count(EmailImportItem.id))
        .group_by(EmailImportItem.status)
        .all()
    )
    for status, count in rows:
        if status in counts:
            counts[status] = int(count or 0)
    return counts


def _active_bytes(session):
    rows = (
        session.query(EmailImportItem.size)
        .filter(EmailImportItem.status.in_(EmailImportItem.ACTIVE_STATUSES))
        .all()
    )
    return sum(int(row[0] or 0) for row in rows)


class EmailImportItems(BaseHandler):
    """GET 列表 / POST approve|reject。"""

    @js
    @is_admin
    def get(self):
        status = (self.get_argument("status", "") or "").strip()
        if status and status not in EmailImportItem.ALL_STATUSES:
            return {"err": "params.invalid", "msg": _("非法的 status 参数")}
        try:
            page = max(1, int(self.get_argument("page", 1)))
            page_size = min(100, max(1, int(self.get_argument("page_size", 20))))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("分页参数错误")}

        query = self.sqlite_session.query(EmailImportItem)
        if status:
            query = query.filter(EmailImportItem.status == status)
        total = query.count()
        rows = (
            query.order_by(EmailImportItem.created_at.desc(), EmailImportItem.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return {
            "err": "ok",
            "items": [_serialize_item(item) for item in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "counts": _status_counts(self.sqlite_session),
        }

    @js
    @is_admin
    def post(self):
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return {"err": "params.invalid", "msg": _("参数错误")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数错误")}
        action = data.get("action")
        ids = data.get("ids")
        if action not in ("approve", "reject"):
            return {"err": "params.invalid", "msg": _("参数错误")}
        if not isinstance(ids, list) or not ids:
            return {"err": "params.invalid", "msg": _("请选择要处理的记录")}
        if len(ids) > MAX_ACTION_IDS:
            return {"err": "params.invalid", "msg": _("一次最多处理 %(count)d 条") % {"count": MAX_ACTION_IDS}}
        clean_ids = []
        for value in ids:
            try:
                clean_ids.append(int(value))
            except (TypeError, ValueError):
                continue
        if not clean_ids:
            return {"err": "params.invalid", "msg": _("参数错误")}

        if action == "approve":
            now = datetime.datetime.now()
            approved = (
                self.sqlite_session.query(EmailImportItem)
                .filter(EmailImportItem.id.in_(clean_ids))
                .filter(EmailImportItem.status.in_([
                    EmailImportItem.STATUS_PENDING,
                    EmailImportItem.STATUS_ERROR,
                ]))
                .update({
                    EmailImportItem.status: EmailImportItem.STATUS_APPROVED,
                    EmailImportItem.reason: "",
                    EmailImportItem.attempts: 0,
                    EmailImportItem.import_id: 0,
                    EmailImportItem.updated_at: now,
                }, synchronize_session=False)
            )
            self.sqlite_session.commit()
            if not approved:
                return {"err": "email_import.no_action", "msg": _("没有可处理的记录"), "count": 0}
            EmailImportService.wake()
            return {"err": "ok", "msg": _("已加入导入队列"), "count": int(approved)}

        rows = (
            self.sqlite_session.query(EmailImportItem)
            .filter(EmailImportItem.id.in_(clean_ids))
            .filter(EmailImportItem.status.in_(EmailImportItem.REJECTABLE_STATUSES))
            .all()
        )
        now = datetime.datetime.now()
        rejected = 0
        reject_paths = []
        for row in rows:
            # 条件更新：避免与审批 worker 的 approved -> importing 迁移竞态。
            changed = (
                self.sqlite_session.query(EmailImportItem)
                .filter(EmailImportItem.id == row.id)
                .filter(EmailImportItem.status.in_(EmailImportItem.REJECTABLE_STATUSES))
                .update({
                    EmailImportItem.status: EmailImportItem.STATUS_REJECTED,
                    EmailImportItem.reason: "rejected_by_admin",
                    EmailImportItem.updated_at: now,
                }, synchronize_session=False)
            )
            if changed:
                reject_paths.append(row.quarantine_path)
                rejected += 1
        self.sqlite_session.commit()
        for path in reject_paths:
            EmailImportService.delete_quarantine_file(path)
        if not rejected:
            return {"err": "email_import.no_action", "msg": _("没有可处理的记录"), "count": 0}
        return {"err": "ok", "msg": _("已拒绝"), "count": rejected}


class EmailImportStatus(BaseHandler):
    @js
    @is_admin
    def get(self):
        return {
            "err": "ok",
            "enabled": as_bool(CONF.get("ENABLE_EMAIL_IMPORT", False), False),
            "last_attempt_at": float(EmailImportService._last_attempt_at or 0),
            "last_poll_at": float(EmailImportService._last_poll_at or 0),
            "last_error": EmailImportService._last_error or "",
            "last_cycle": EmailImportService._last_cycle or {},
            "counts": _status_counts(self.sqlite_session),
            "quarantine_bytes": _active_bytes(self.sqlite_session),
            "config": EmailImportService.public_config(),
        }


class EmailImportCheck(BaseHandler):
    @js
    @is_admin
    def post(self):
        if not as_bool(CONF.get("ENABLE_EMAIL_IMPORT", False), False):
            return {"err": "email_import.disabled", "msg": _("请先启用邮箱收书")}
        EmailImportService.wake(force_poll=True)
        return {"err": "ok", "msg": _("已触发立即检查")}


def _text(value, limit=512):
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if not isinstance(value, (str, int, float)):
        return ""
    return str(value).strip()[:limit]


def _secret(value, limit=4096):
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if not isinstance(value, (str, int, float)):
        return ""
    return str(value)[:limit]


def _test_imap_connection(host, port, use_ssl, username, password, folder):
    client = ImapClient(host, port, use_ssl, timeout=15)
    try:
        client.connect()
        client.login(username, password)
        uidvalidity = client.select(folder)
        return {
            "err": "ok",
            "msg": _("连接成功"),
            "uidvalidity": int(uidvalidity or 0),
        }
    except Exception as err:
        logging.warning("[EMAIL_IMPORT] test connection failed: %s", err)
        message = html.escape(str(err)[:300]) or _("连接失败")
        return {"err": "email_import.test_failed", "msg": message}
    finally:
        client.logout()


class EmailImportTest(BaseHandler):
    """测试 IMAP 连接。

    按用户拍板只要求登录（与 AdminTestMail 一致），不要求管理员；
    但只有目标 host/port/ssl 与已保存配置一致时才允许使用服务端保存的凭据，
    调用方指定其他服务器时必须显式提供账号密码，避免把保存的密码发给任意主机。
    """

    @js
    @auth
    async def post(self):
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数错误")}

        configured_host = derive_imap_server(CONF.get("EMAIL_IMPORT_IMAP_SERVER", ""))
        if not configured_host:
            configured_host = derive_imap_server(CONF.get("smtp_server", ""))
        requested_host = derive_imap_server(_text(data.get("imap_server")))
        if not requested_host:
            requested_host = derive_imap_server(_text(data.get("smtp_server")))
        host = requested_host or configured_host
        if not host:
            return {"err": "params.invalid", "msg": _("请先填写 IMAP 服务器")}

        saved_port = clamp_int(CONF.get("EMAIL_IMPORT_IMAP_PORT", 993), 993, 1, 65535)
        explicit_port = data.get("imap_port") if "imap_port" in data else None
        if explicit_port in (None, ""):
            port = saved_port
        else:
            port = clamp_int(explicit_port, saved_port, 1, 65535)

        saved_ssl = as_bool(CONF.get("EMAIL_IMPORT_IMAP_SSL", True), True)
        explicit_ssl = data.get("imap_ssl") if "imap_ssl" in data else None
        if explicit_ssl is None:
            use_ssl = saved_ssl
        else:
            use_ssl = as_bool(explicit_ssl, saved_ssl)

        use_smtp = as_bool(
            data.get("use_smtp_account"),
            as_bool(CONF.get("EMAIL_IMPORT_USE_SMTP_ACCOUNT", True), True),
        )
        if use_smtp:
            username = _text(data.get("smtp_username"))
            password = _secret(data.get("smtp_password"))
            saved_user = _text(CONF.get("smtp_username", ""))
            saved_password = _secret(CONF.get("smtp_password", ""))
        else:
            username = _text(data.get("username"))
            password = _secret(data.get("password"))
            saved_user = _text(CONF.get("EMAIL_IMPORT_USERNAME", ""))
            saved_password = _secret(CONF.get("EMAIL_IMPORT_PASSWORD", ""))

        target_is_saved = bool(configured_host and host == configured_host and port == saved_port and use_ssl == saved_ssl)
        if not username or not password:
            if not target_is_saved:
                return {
                    "err": "params.invalid",
                    "msg": _("指定其他服务器时，请同时填写 IMAP 账号和密码"),
                }
            username = saved_user
            password = saved_password

        if not username or not password:
            return {"err": "params.invalid", "msg": _("请先填写 IMAP 用户名和密码")}

        folder = _text(data.get("folder"))
        if not folder:
            folder = _text(CONF.get("EMAIL_IMPORT_FOLDER", "INBOX")) or "INBOX"

        if not _TEST_SEMAPHORE.acquire(blocking=False):
            return {
                "err": "email_import.test_busy",
                "msg": _("已有连接测试在进行，请稍后再试"),
            }
        try:
            loop = asyncio.get_running_loop()
            return await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    _test_imap_connection,
                    host,
                    port,
                    use_ssl,
                    username,
                    password,
                    folder,
                ),
                timeout=35,
            )
        except asyncio.TimeoutError:
            return {"err": "email_import.test_failed", "msg": _("连接超时")}
        finally:
            _TEST_SEMAPHORE.release()


def routes():
    return [
        (r"/api/admin/email-import", EmailImportItems),
        (r"/api/admin/email-import/status", EmailImportStatus),
        (r"/api/admin/email-import/check", EmailImportCheck),
        (r"/api/email-import/test", EmailImportTest),
    ]
