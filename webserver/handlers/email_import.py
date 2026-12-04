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
import ipaddress
import logging
import threading
from urllib.parse import urlsplit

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
    contains_control_chars,
    parse_server_address,
)

CONF = loader.get_settings()
MAX_ACTION_IDS = 100
PUBLIC_HOST_TIMEOUT_SECONDS = 5
TEST_TIMEOUT_SECONDS = 35
_TEST_SEMAPHORE = threading.BoundedSemaphore(2)


def _origin_parts(value):
    parsed = urlsplit(value)
    scheme = (parsed.scheme or "").lower()
    host = parsed.hostname.lower() if parsed.hostname else ""
    if not scheme or not host:
        raise ValueError("origin requires scheme and host")
    port = parsed.port
    if port is None and scheme == "https":
        port = 443
    elif port is None and scheme == "http":
        port = 80
    return scheme, host, port


def _same_origin(handler):
    """按完整 origin（scheme/host/port）拒绝浏览器跨站请求。

    非浏览器（无 Origin）不拦，保持 API 可用；请求侧 origin 用 set_hosts()
    算好的 site_url，兼容反向代理改写 Host。
    """
    headers = handler.request.headers
    origin = headers.get("Origin") or headers.get("origin")
    if not origin:
        return True
    if str(origin).strip().lower() == "null":
        return False
    expected = getattr(handler, "site_url", "") or ""
    if not expected:
        protocol = getattr(handler.request, "protocol", "http")
        expected = "%s://%s" % (protocol, handler.request.host)
    candidates = [expected]
    configured = (CONF.get("SITE_URL", "") or "").strip()
    if configured:
        candidates.append(configured)
    try:
        origin_parts = _origin_parts(origin)
        return any(origin_parts == _origin_parts(value) for value in candidates)
    except ValueError:
        return False


def _is_admin_request(handler):
    if getattr(handler, "admin_user", None):
        return True
    return bool(getattr(getattr(handler, "current_user", None), "admin", False))


_IPV6_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")


def _is_public_address(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    # is_global 覆盖私网/回环/链路本地/保留/未指定/CGNAT；
    # 组播地址的 is_global 为真，但绝不能作为连接目标。
    if ip.is_multicast or ip.is_reserved or not ip.is_global:
        return False
    # NAT64/SIIT/IPv4-compatible/site-local 的 is_global 可能为真，
    # 只信任 IPv6 全球单播 2000::/3。
    if ip.version == 6 and ip not in _IPV6_GLOBAL_UNICAST:
        return False
    return True


async def _is_public_host(host, resolver=None):
    """解析目标主机，任何解析结果落在内网/回环/保留段就拒绝。"""
    if resolver is None:
        resolver = asyncio.get_running_loop().getaddrinfo
    try:
        infos = await asyncio.wait_for(
            resolver(host, None), timeout=PUBLIC_HOST_TIMEOUT_SECONDS
        )
    except Exception:
        # DNS 解析的 UnicodeEncodeError 等也必须 fail closed，不能冒成 500。
        return False
    if not infos:
        return False
    return all(_is_public_address(info[4][0]) for info in infos)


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
        "sole": bool(item.sole),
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


def _quarantine_bytes():
    # 与容量拦截口径保持一致：按隔离区目录的实际占用统计（含终态行删除
    # 失败的残留和无 DB 引用的孤儿文件），否则会出现「队列说满了，状态页
    # 却显示 0B」的排查死角。
    return int(EmailImportService._quarantine_usage())


class EmailImportItems(BaseHandler):
    """GET 列表 / POST approve|reject|delete。"""

    @js
    @is_admin
    def get(self):
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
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
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return {"err": "params.invalid", "msg": _("参数错误")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数错误")}
        action = data.get("action")
        ids = data.get("ids")
        if action not in ("approve", "reject", "delete"):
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
            # 待审核页的勾选项：默认沿用旧行为（公开），管理员可勾选私藏；
            # 逐条落库，后续导入 worker 按此值决定新书是否 sole。
            sole = as_bool(data.get("sole"), False)
            approved = (
                self.sqlite_session.query(EmailImportItem)
                .filter(EmailImportItem.id.in_(clean_ids))
                .filter(EmailImportItem.status.in_([
                    EmailImportItem.STATUS_PENDING,
                    EmailImportItem.STATUS_ERROR,
                ]))
                # message 级 error 行没有隔离文件，批准只会反复 file_missing。
                .filter(EmailImportItem.attachment_hash != "")
                .update({
                    EmailImportItem.status: EmailImportItem.STATUS_APPROVED,
                    EmailImportItem.reason: "",
                    EmailImportItem.attempts: 0,
                    EmailImportItem.import_id: 0,
                    EmailImportItem.sole: sole,
                    EmailImportItem.updated_at: now,
                }, synchronize_session=False)
            )
            self.sqlite_session.commit()
            if not approved:
                return {"err": "email_import.no_action", "msg": _("没有可处理的记录"), "count": 0}
            EmailImportService.wake()
            return {"err": "ok", "msg": _("已加入导入队列"), "count": int(approved)}

        if action == "delete":
            rows = (
                self.sqlite_session.query(EmailImportItem)
                .filter(EmailImportItem.id.in_(clean_ids))
                .filter(EmailImportItem.status.in_(EmailImportItem.DELETABLE_STATUSES))
                .all()
            )
            deleted = 0
            delete_paths = []
            for row in rows:
                # 条件删除：并发的重试/审批把状态移出终态时不删，避免误删正在处理的记录。
                changed = (
                    self.sqlite_session.query(EmailImportItem)
                    .filter(EmailImportItem.id == row.id)
                    .filter(EmailImportItem.status.in_(EmailImportItem.DELETABLE_STATUSES))
                    .delete(synchronize_session=False)
                )
                if changed:
                    delete_paths.append(row.quarantine_path)
                    deleted += 1
            self.sqlite_session.commit()
            for path in delete_paths:
                EmailImportService.delete_quarantine_file(path)
            if not deleted:
                return {"err": "email_import.no_action", "msg": _("没有可处理的记录"), "count": 0}
            return {"err": "ok", "msg": _("已删除记录"), "count": deleted}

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
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        return {
            "err": "ok",
            "enabled": as_bool(CONF.get("ENABLE_EMAIL_IMPORT", False), False),
            "last_attempt_at": float(EmailImportService._last_attempt_at or 0),
            "last_poll_at": float(EmailImportService._last_poll_at or 0),
            "last_error": EmailImportService._last_error or "",
            "last_cycle": EmailImportService._last_cycle or {},
            "counts": _status_counts(self.sqlite_session),
            "quarantine_bytes": _quarantine_bytes(),
            "config": EmailImportService.public_config(),
        }


class EmailImportCheck(BaseHandler):
    @js
    @is_admin
    def post(self):
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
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


def _test_imap_connection(
    host, port, use_ssl, username, password, folder,
    require_public=False, starttls=False,
):
    client = ImapClient(
        host, port, use_ssl, timeout=15, starttls=starttls
    )
    # imaplib 的 socket timeout 是单次 recv 超时，慢速滴流服务器可以拖住线程；
    # 用看门狗在墙钟上限处强制断 socket，保证信号量最终能释放。
    watchdog = threading.Timer(40, client.abort)
    watchdog.daemon = True
    watchdog.start()
    try:
        client.connect()
        if require_public and not _is_public_address(client.peer_address()):
            # 防 DNS rebinding：连接建立后按真实 peer 再验一次。
            raise RuntimeError("目标解析到非公网地址")
        client.login(username, password)
        uidvalidity = client.select(folder)
        return {
            "err": "ok",
            "msg": _("连接成功"),
            "uidvalidity": int(uidvalidity or 0),
        }
    except Exception as err:
        logging.exception(
            "[EMAIL_IMPORT] test connection failed: host=%s port=%s ssl=%s "
            "starttls=%s user=%s folder=%s",
            host, port, use_ssl, starttls, username, folder,
        )
        message = html.escape(str(err)[:300]) or _("连接失败")
        return {"err": "email_import.test_failed", "msg": message}
    finally:
        watchdog.cancel()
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
        if not _same_origin(self):
            return {"err": "permission.cross_origin", "msg": _("跨域请求被拒绝")}
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数错误")}

        fallback_port = clamp_int(CONF.get("EMAIL_IMPORT_IMAP_PORT", 993), 993, 1, 65535)
        configured_host, configured_port = parse_server_address(
            CONF.get("EMAIL_IMPORT_IMAP_SERVER", ""), fallback_port
        )
        requested_host, requested_port = parse_server_address(
            _text(data.get("imap_server")), fallback_port
        )
        host = requested_host or configured_host
        if not host:
            return {"err": "params.invalid", "msg": _("请先填写 IMAP 服务器")}

        explicit_port = data.get("imap_port") if "imap_port" in data else None
        if explicit_port not in (None, ""):
            port = clamp_int(explicit_port, requested_port, 1, 65535)
        else:
            port = clamp_int(
                requested_port if requested_host else configured_port,
                fallback_port,
                1,
                65535,
            )

        saved_security = str(
            CONF.get("EMAIL_IMPORT_IMAP_SECURITY", "SSL") or "SSL"
        ).strip().upper()
        saved_starttls = saved_security == "TLS"
        saved_ssl = not saved_starttls
        requested_security = _text(data.get("imap_security")).strip().upper()
        if requested_security in ("SSL", "TLS"):
            use_ssl = requested_security == "SSL"
            starttls = requested_security == "TLS"
        elif "imap_ssl" in data:
            use_ssl = as_bool(data.get("imap_ssl"), saved_ssl)
            starttls = False
        elif "imap_starttls" in data:
            starttls = as_bool(data.get("imap_starttls"), saved_starttls)
            use_ssl = False if starttls else saved_ssl
        else:
            use_ssl = saved_ssl
            starttls = saved_starttls

        # 固定复用 SMTP 发件账号；只有目标与已保存 IMAP 配置一致时，
        # 才允许回退到服务端保存的 SMTP 凭据，避免把密码发给任意主机。
        username = _text(data.get("smtp_username"))
        password = _secret(data.get("smtp_password"))
        saved_user = _text(CONF.get("smtp_username", ""))
        saved_password = _secret(CONF.get("smtp_password", ""))

        if contains_control_chars(host):
            return {"err": "params.invalid", "msg": _("服务器地址包含非法字符")}
        target_is_saved = bool(configured_host) and all((
            host == configured_host,
            port == configured_port,
            use_ssl == saved_ssl,
            starttls == saved_starttls,
        ))
        if not username or not password:
            if not target_is_saved:
                return {
                    "err": "params.invalid",
                    "msg": _("指定其他服务器时，请同时填写 SMTP/IMAP 账号和密码"),
                }
            username = saved_user
            password = saved_password

        if not username or not password:
            return {
                "err": "params.invalid",
                "msg": _("请先填写 SMTP/IMAP 账号和密码"),
            }
        if contains_control_chars(username):
            return {"err": "params.invalid", "msg": _("用户名包含非法字符")}
        if contains_control_chars(password):
            return {"err": "params.invalid", "msg": _("密码包含非法字符")}

        # 已保存目标是管理员配置过的，允许内网；其他目标只允许非管理员测公网地址，
        # 防止任意登录用户把服务端当内网端口探针。
        require_public = not target_is_saved and not _is_admin_request(self)
        if require_public and not await _is_public_host(host):
            return {
                "err": "email_import.private_host",
                "msg": _("测试连接仅允许已保存的服务器或公网地址"),
            }

        folder = "INBOX"

        semaphore = _TEST_SEMAPHORE
        if not semaphore.acquire(blocking=False):
            return {
                "err": "email_import.test_busy",
                "msg": _("已有连接测试在进行，请稍后再试"),
            }
        loop = asyncio.get_running_loop()
        try:
            future = loop.run_in_executor(
                None,
                _test_imap_connection,
                host,
                port,
                use_ssl,
                username,
                password,
                folder,
                require_public,
                starttls,
            )
        except Exception:
            semaphore.release()
            raise
        # 超时只结束等待，不结束 executor 线程；信号量必须等线程真正退出再释放。
        future.add_done_callback(lambda _future: semaphore.release())
        try:
            return await asyncio.wait_for(
                asyncio.shield(future), timeout=TEST_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            return {"err": "email_import.test_failed", "msg": _("连接超时")}


def routes():
    return [
        (r"/api/admin/email-import", EmailImportItems),
        (r"/api/admin/email-import/status", EmailImportStatus),
        (r"/api/admin/email-import/check", EmailImportCheck),
        (r"/api/email-import/test", EmailImportTest),
    ]
