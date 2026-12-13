#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""邮箱收书：IMAP 轮询 + 待审核隔离区 + 审批后导入。

所有来信附件都进 email_import_items(status=pending)，管理员在
/admin/email-import 确认后才调用 ScanService.do_import 入库。
"""

import base64
import datetime
import imaplib
import logging
import os
import re
import shutil
import socket
import threading
import time
import uuid

from webserver import loader
from webserver.i18n import _
from webserver.models import EmailImportItem, EmailImportState, Reader, ScanFile
from webserver.services import AsyncService
from webserver.services.email_import_lib import (
    MAX_ATTACHMENT_SIZE_MB,
    as_bool,
    clamp_int,
    contains_control_chars,
    extract_attachments,
    is_auto_reply_or_dsn,
    is_within_dir,
    mailbox_key,
    normalize_ext_whitelist,
    parse_mail_bytes,
    parse_message_meta,
    parse_server_address,
)

CONF = loader.get_settings()

MEGA_BYTES = 1024 * 1024
# 单封邮件原始数据硬上限：即使配置允许 5×100MB，也不把 500MB 原始邮件读进内存。
HARD_MAX_MESSAGE_BYTES = 256 * MEGA_BYTES
APPROVE_BATCH_SIZE = 20
IMPORT_START_GRACE_SECONDS = 120
IMPORT_RESULT_GRACE_SECONDS = 1800
STALE_IMPORTING_SECONDS = 24 * 3600


class EmailImportParseError(Exception):
    """只表示邮件内容解析失败；网络/磁盘/数据库异常必须走瞬态分支。"""


class EmailImportFetchError(Exception):
    """单封邮件的 FETCH 返回 NO/BAD：按 UID 重试有限次，避免永久卡住队列。"""


def _like_escape(value):
    """转义 LIKE 通配符；附件名由发件方控制，不能让它把查询退化成全表扫。"""
    return (value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _imap_utf7(value):
    """RFC 3501 modified UTF-7：非 ASCII 文件夹名不能直接交给 imaplib。"""
    out = []
    index = 0
    while index < len(value):
        char = value[index]
        if 0x20 <= ord(char) <= 0x7E:
            out.append("&-" if char == "&" else char)
            index += 1
            continue
        end = index
        while end < len(value) and not (0x20 <= ord(value[end]) <= 0x7E):
            end += 1
        raw = value[index:end].encode("utf-16-be")
        encoded = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        out.append("&%s-" % encoded)
        index = end
    return "".join(out)


def _imap_astring(value):
    """把邮箱名编码成 IMAP astring：RFC3501 modified UTF-7 + 必要引号。"""
    value = str(value or "")
    if contains_control_chars(value):
        raise ValueError("IMAP 名称包含控制字符")
    if any(ord(ch) > 0x7E for ch in value):
        value = _imap_utf7(value)
    elif "&" in value and not re.search(r"&[A-Za-z0-9+,]*-", value):
        # 纯 ASCII 里的字面 & 需要写成 &-；已经是 modified UTF-7 的
        # &....- 段（旧配置手工写法）原样保留，避免二次编码。
        value = _imap_utf7(value)
    specials = set('(){%*"\\] ')
    if value and not any(ch in specials for ch in value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _data_root():
    # /data/books/upload/ -> /data/books；上传目录可配置，取其父目录作为数据根。
    base = str(CONF.get("upload_path") or "").strip()
    if not base or not os.path.isabs(base):
        if base:
            logging.error("[EMAIL_IMPORT] upload_path is not absolute: %r", base)
        base = "/data/books/upload/"
    return os.path.dirname(os.path.normpath(base))


def quarantine_root():
    # 固定为数据目录下的 inbox，不开放自定义；默认配置下与 upload/scan
    # 目录同级（启动时会检查并告警异常重叠）。附件先落 .part，避免被扫描。
    return os.path.realpath(os.path.join(_data_root(), "inbox"))


class _TrackedIMAP4(imaplib.IMAP4):
    """在 imaplib 建立连接/读欢迎语之前就把 socket 暴露给 abort()。"""

    def __init__(self, *args, holder=None, **kwargs):
        self._holder = holder if holder is not None else {}
        imaplib.IMAP4.__init__(self, *args, **kwargs)

    def _create_socket(self, timeout):
        # 自己管理地址遍历和 connect：每个 socket 先登记到 holder，abort 才能
        # 在 DNS 多地址/N 次 connect 的重试过程中打断。
        limit = timeout or 30
        deadline = time.monotonic() + limit
        infos = socket.getaddrinfo(self.host, self.port, 0, socket.SOCK_STREAM)
        last_error = None
        for family, socktype, proto, _canonname, sockaddr in infos:
            if self._holder.get("aborted"):
                raise OSError("IMAP connect aborted")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("IMAP connect deadline exceeded")
            sock = socket.socket(family, socktype, proto)
            sock.settimeout(remaining)
            self._holder["sock"] = sock
            try:
                sock.connect(sockaddr)
                sock.settimeout(limit)
                return sock
            except OSError as err:
                last_error = err
                try:
                    sock.close()
                except OSError:
                    pass
                if self._holder.get("aborted"):
                    raise
        raise last_error or OSError("IMAP connect failed")


class _TrackedIMAP4SSL(imaplib.IMAP4_SSL):
    def __init__(self, *args, holder=None, **kwargs):
        self._holder = holder if holder is not None else {}
        imaplib.IMAP4_SSL.__init__(self, *args, **kwargs)

    def _create_socket(self, timeout):
        # 先建裸 socket 并登记，再显式握手；握手期间 abort 能关闭真正的 fd。
        sock = _TrackedIMAP4._create_socket(self, timeout)
        wrapped = self.ssl_context.wrap_socket(
            sock, server_hostname=self.host, do_handshake_on_connect=False
        )
        self._holder["sock"] = wrapped
        try:
            wrapped.do_handshake()
            wrapped.settimeout(timeout or 30)
            return wrapped
        except Exception:
            try:
                wrapped.close()
            except OSError:
                pass
            raise


class ImapClient:
    """imaplib 的薄封装，方便单测注入 Fake。"""

    def __init__(self, host, port, use_ssl=True, timeout=30, starttls=False):
        self.host = host
        self.port = int(port)
        self.use_ssl = bool(use_ssl)
        self.starttls = bool(starttls)
        self.timeout = timeout
        self.conn = None
        self._holder = {"sock": None}

    def connect(self):
        if self.use_ssl:
            self.conn = _TrackedIMAP4SSL(
                self.host, self.port, timeout=self.timeout, holder=self._holder
            )
        else:
            self.conn = _TrackedIMAP4(
                self.host, self.port, timeout=self.timeout, holder=self._holder
            )
            if self.starttls:
                # IMAP 的 TLS 对应 STARTTLS：先明文连 143，再升级加密。
                self.conn.starttls()
                self._holder["sock"] = getattr(self.conn, "sock", None)

    def login(self, username, password):
        if contains_control_chars(username):
            raise ValueError("IMAP 用户名包含控制字符")
        if contains_control_chars(password):
            raise ValueError("IMAP 密码包含控制字符")
        self.conn.login(username, password)
        # 126/163 等 Coremail 服务器登录后未收到 ID 会拒绝 SELECT INBOX。
        try:
            self.conn.xatom("ID", '("name" "MyBooks" "version" "1.0")')
        except Exception:
            pass

    def peer_address(self):
        """实际连上的对端地址；用于测试接口防 DNS rebinding。"""
        sock = getattr(self.conn, "sock", None)
        if sock is None:
            return ""
        try:
            return str(sock.getpeername()[0])
        except OSError:
            return ""

    def abort(self):
        """从其它线程强制中断阻塞中的 IMAP 读取。"""
        self._holder["aborted"] = True
        sock = getattr(self.conn, "sock", None) or self._holder.get("sock")
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def select(self, folder):
        typ, data = self.conn.select(_imap_astring(folder), readonly=False)
        if typ != "OK":
            detail = ""
            if data and data[0]:
                part = data[0]
                if isinstance(part, bytes):
                    part = part.decode("utf-8", "ignore")
                detail = ": %s" % str(part).strip()
            raise RuntimeError("select %s failed: %s%s" % (folder, typ, detail))
        return self._uidvalidity()

    def _uidvalidity(self):
        try:
            _typ, data = self.conn.response("UIDVALIDITY")
        except Exception:
            return 0
        if not data:
            return 0
        value = data[0]
        if isinstance(value, bytes):
            value = value.decode("ascii", "ignore")
        match = re.match(r"\s*(\d+)", str(value))
        return int(match.group(1)) if match else 0

    def search_uids(self, last_uid, limit):
        typ, data = self.conn.uid("search", None, "UID", "%d:*" % (int(last_uid) + 1))
        if typ != "OK" or not data or not data[0]:
            return []
        uids = []
        for token in data[0].split():
            if token.isdigit():
                uid = int(token)
                if uid > last_uid:
                    uids.append(uid)
        uids.sort()
        return uids[:max(1, int(limit))]

    def fetch_size(self, uid):
        typ, data = self.conn.uid("fetch", str(uid), "(RFC822.SIZE)")
        if typ != "OK":
            # 单封邮件的 NO/BAD 按 UID 有限重试；连接级异常仍走瞬态分支。
            raise EmailImportFetchError("fetch size uid=%s failed: %s" % (uid, typ))
        if not data:
            return 0
        for item in data:
            if isinstance(item, bytes):
                match = re.search(rb"RFC822\.SIZE\s+(\d+)", item)
                if match:
                    return int(match.group(1))
            if isinstance(item, tuple) and item and isinstance(item[0], bytes):
                match = re.search(rb"RFC822\.SIZE\s+(\d+)", item[0])
                if match:
                    return int(match.group(1))
        return 0

    def fetch_message(self, uid):
        typ, data = self.conn.uid("fetch", str(uid), "(BODY.PEEK[])")
        if typ != "OK" or not data:
            raise EmailImportFetchError("fetch uid=%s failed: %s" % (uid, typ))
        chunks = []
        for item in data:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                return item[1]
            if isinstance(item, bytes):
                chunks.append(item)
        if chunks:
            return b"".join(chunks)
        raise EmailImportFetchError("fetch uid=%s returned no body" % uid)

    def mark_seen(self, uid):
        typ, _data = self.conn.uid("store", str(uid), "+FLAGS", "(\\Seen)")
        if typ != "OK":
            raise RuntimeError("mark seen uid=%s failed: %s" % (uid, typ))

    def move(self, uid, folder):
        folder_arg = _imap_astring(folder)
        try:
            # MOVE 到不存在的文件夹会失败；先尝试创建（已存在时服务器返回 NO，忽略）。
            self.conn.create(folder_arg)
        except Exception:
            pass
        try:
            typ, _data = self.conn.uid("move", str(uid), folder_arg)
            if typ == "OK":
                return True
        except Exception:
            pass
        try:
            typ, _data = self.conn.uid("copy", str(uid), folder_arg)
            if typ != "OK":
                return False
            self.conn.uid("store", str(uid), "+FLAGS", "(\\Deleted)")
            try:
                # UIDPLUS 只清这一封；不支持时退回整箱 EXPUNGE 风险太高，宁可留着标记。
                self.conn.uid("expunge", str(uid))
            except Exception:
                pass
            return True
        except Exception:
            return False

    def logout(self):
        try:
            if self.conn is not None:
                self.conn.logout()
        except Exception:
            pass
        finally:
            self.conn = None


class EmailImportService(AsyncService):
    """常驻服务：轮询 IMAP、维护待审核队列、在管理员批准后触发导入。"""

    _wake_event = threading.Event()
    _last_attempt_at = 0.0
    _last_poll_at = 0.0
    _last_error = ""
    _last_cycle = {}
    _next_poll_at = 0.0
    _poll_failures = 0
    _fail_counts = {}
    _last_cleanup_at = 0.0
    _queue_full_notified_at = 0.0
    _unnotified_pending = 0
    _force_poll = False
    _force_lock = threading.Lock()
    # 因容量被拒的 UID -> 当时的用量；空间未释放前不重复下载同一封大邮件。
    _capacity_blocked = {}
    # 只允许真正的 server 启动路径执行旧隔离区搬迁；make_app() 也会被测试/工具
    # 调用并启动后台线程，不能在那种上下文里按被 patch 的路径动磁盘。
    _legacy_migration_enabled = False

    @classmethod
    def enable_legacy_migration(cls):
        cls._legacy_migration_enabled = True

    @classmethod
    def wake(cls, force_poll=False):
        if force_poll:
            with cls._force_lock:
                cls._force_poll = True
        cls._wake_event.set()

    @AsyncService.register_service(heavy=False)
    def run_forever(self):
        logging.info("[EMAIL_IMPORT] service started")
        try:
            root = quarantine_root()
            os.makedirs(root, mode=0o700, exist_ok=True)
            os.chmod(root, 0o700)
            logging.info("[EMAIL_IMPORT] quarantine root: %s", root)
            for key in ("scan_upload_path", "upload_path"):
                base = str(CONF.get(key) or "").strip()
                if base and is_within_dir(base, root):
                    logging.warning(
                        "[EMAIL_IMPORT] inbox %s is inside %s=%s; "
                        "directory cleanup/scan may affect it",
                        root,
                        key,
                        base,
                    )
        except OSError as err:
            logging.warning("[EMAIL_IMPORT] create inbox dir failed: %s", err)
        if EmailImportService._legacy_migration_enabled:
            self._migrate_legacy_quarantine()
        while True:
            try:
                self._tick()
            except Exception as err:
                logging.exception("[EMAIL_IMPORT] tick failed: %s", err)
                EmailImportService._last_error = str(err)[:500]
            finally:
                try:
                    # 结束本轮读事务，避免 30 秒 tick 之间一直持有 WAL 读快照。
                    self.session.rollback()
                except Exception:
                    pass
            EmailImportService._wake_event.wait(30)
            EmailImportService._wake_event.clear()

    def _legacy_quarantine_candidates(self):
        """旧隔离区候选：显式旧配置 + 旧版 upload_path 推导的两个位置。"""
        candidates = []
        configured = str(CONF.get("EMAIL_IMPORT_QUARANTINE_PATH") or "").strip()
        if configured:
            candidates.append(os.path.realpath(configured))
        data_root = _data_root()
        candidates.extend([
            os.path.realpath(os.path.join(data_root, "email_quarantine")),
            os.path.realpath(os.path.join(os.path.dirname(data_root), "email_quarantine")),
        ])
        return candidates

    def _migrate_legacy_quarantine(self):
        """把旧版可配置隔离区（默认 email_quarantine）并入固定 inbox。

        功能尚未发布，但本分支的预览/测试实例可能已有 pending 行。旧路径不在
        新 root 内会导致批准 file_missing、拒绝删不掉文件；启动时搬一次并改
        DB 路径，失败只告警，不阻断服务启动。DB 路径修复与旧目录是否存在解耦：
        即使文件已搬走、上次 commit 失败，只要 target 文件存在就继续修路径。
        """
        if self.session is None:
            return
        try:
            rows = self.session.query(EmailImportItem).all()
        except Exception as err:
            self.session.rollback()
            logging.warning("[EMAIL_IMPORT] load rows for legacy migration failed: %s", err)
            return
        target = quarantine_root()
        configured_value = str(CONF.get("EMAIL_IMPORT_QUARANTINE_PATH") or "").strip()
        configured = os.path.realpath(configured_value) if configured_value else ""

        candidates = []
        seen = set()
        for legacy in self._legacy_quarantine_candidates():
            if legacy in seen or legacy == target:
                continue
            seen.add(legacy)
            if is_within_dir(target, legacy) or is_within_dir(legacy, target):
                logging.warning(
                    "[EMAIL_IMPORT] skip legacy quarantine migration (overlap): %s -> %s",
                    legacy,
                    target,
                )
                continue

            def under_legacy(path):
                return path == legacy or path.startswith(legacy + os.sep)

            has_rows = any(under_legacy(row.quarantine_path or "") for row in rows)
            if legacy != configured and not has_rows:
                # 推导出来的旧目录没有对应记录时不动，避免误搬同名目录。
                continue
            candidates.append(legacy)

        moved = 0
        existing = []
        try:
            os.makedirs(target, mode=0o700, exist_ok=True)
            for legacy in candidates:
                if not os.path.isdir(legacy):
                    continue
                existing.append(legacy)
                for name in os.listdir(legacy):
                    src = os.path.join(legacy, name)
                    dst = os.path.join(target, name)
                    if os.path.exists(dst):
                        continue
                    try:
                        shutil.move(src, dst)
                        moved += 1
                    except OSError as err:
                        logging.warning(
                            "[EMAIL_IMPORT] migrate legacy file failed: %s -> %s: %s",
                            src,
                            dst,
                            err,
                        )
        except OSError as err:
            logging.warning("[EMAIL_IMPORT] migrate legacy quarantine failed: %s", err)

        updated = 0
        commit_ok = True
        try:
            for row in rows:
                path = row.quarantine_path or ""
                for legacy in candidates:
                    if path != legacy and not path.startswith(legacy + os.sep):
                        continue
                    new_path = target + path[len(legacy):]
                    if os.path.exists(new_path):
                        row.quarantine_path = new_path
                        updated += 1
                    break
            if updated:
                self.session.commit()
        except Exception as err:
            self.session.rollback()
            commit_ok = False
            logging.warning("[EMAIL_IMPORT] migrate legacy DB paths failed: %s", err)

        if moved or (updated and commit_ok):
            logging.info(
                "[EMAIL_IMPORT] migrated legacy quarantine: files=%d rows=%d target=%s",
                moved,
                updated if commit_ok else 0,
                target,
            )
        if commit_ok:
            for legacy in existing:
                try:
                    os.rmdir(legacy)
                except OSError:
                    pass

    def _tick(self):
        # 常驻 session 长期不释放；每轮先结束读事务，否则可能看不到
        # ScanService 线程新写入的 ScanFile 行。
        self.session.rollback()
        self._reconcile_imports()
        self._process_approved()

        now = time.time()
        if now - EmailImportService._last_cleanup_at >= 3600:
            EmailImportService._last_cleanup_at = now
            self._cleanup_expired()
            self._cleanup_orphans()

        if not as_bool(CONF.get("ENABLE_EMAIL_IMPORT", False), False):
            return
        # 读取+清零必须在同一把锁里，否则会吞掉读取与清零之间新来的「立即检查」。
        with EmailImportService._force_lock:
            force_poll = EmailImportService._force_poll
            EmailImportService._force_poll = False
        if not force_poll and now < EmailImportService._next_poll_at:
            return
        self._poll_once()

    def _config(self):
        # 固定复用 SMTP 发件账号，不再提供独立 IMAP 账号开关。
        username = CONF.get("smtp_username", "") or ""
        password = CONF.get("smtp_password", "") or ""
        fallback_port = clamp_int(CONF.get("EMAIL_IMPORT_IMAP_PORT", 993), 993, 1, 65535)
        host, port = parse_server_address(
            CONF.get("EMAIL_IMPORT_IMAP_SERVER", ""), fallback_port
        )
        security = str(CONF.get("EMAIL_IMPORT_IMAP_SECURITY", "SSL") or "SSL").strip().upper()
        starttls = security == "TLS"
        return {
            "host": host,
            "port": clamp_int(port, fallback_port, 1, 65535),
            "ssl": not starttls,
            "starttls": starttls,
            "username": str(username).strip(),
            "password": str(password),
            "folder": "INBOX",
            "ext": normalize_ext_whitelist(CONF.get("EMAIL_IMPORT_EXT_WHITELIST", [])),
            "max_size_mb": clamp_int(
                CONF.get("EMAIL_IMPORT_MAX_SIZE_MB", 100),
                100,
                1,
                MAX_ATTACHMENT_SIZE_MB,
            ),
            "max_per_message": clamp_int(CONF.get("EMAIL_IMPORT_MAX_PER_MESSAGE", 50), 50, 1, 100),
            "max_per_cycle": clamp_int(CONF.get("EMAIL_IMPORT_MAX_PER_CYCLE", 20), 20, 1, 500),
            "max_pending": clamp_int(CONF.get("EMAIL_IMPORT_MAX_PENDING_ITEMS", 200), 200, 1, 10000),
            "max_quarantine_mb": clamp_int(CONF.get("EMAIL_IMPORT_MAX_QUARANTINE_MB", 2048), 2048, 1, 1048576),
            "retention_days": clamp_int(CONF.get("EMAIL_IMPORT_RETENTION_DAYS", 7), 7, 1, 365),
            "after_process": CONF.get("EMAIL_IMPORT_AFTER_PROCESS", "mark_read") or "mark_read",
            "move_folder": str(CONF.get("EMAIL_IMPORT_MOVE_FOLDER", "MyBooks-Processed") or "MyBooks-Processed"),
            "interval": clamp_int(CONF.get("EMAIL_IMPORT_POLL_INTERVAL", 300), 300, 60, 86400),
        }

    def _build_client(self, cfg):
        return ImapClient(
            cfg["host"],
            cfg["port"],
            cfg["ssl"],
            starttls=cfg.get("starttls", False),
        )

    @staticmethod
    def public_config():
        """返回可安全下发给管理员状态页的配置摘要（不含密码）。"""
        cfg = EmailImportService()._config()
        return {
            "host": cfg["host"],
            "port": cfg["port"],
            "ssl": cfg["ssl"],
            "starttls": cfg["starttls"],
            "folder": cfg["folder"],
            "interval": cfg["interval"],
            "after_process": cfg["after_process"],
        }

    def _poll_once(self):
        cfg = self._config()
        EmailImportService._last_attempt_at = time.time()
        # 本轮新落库的待审附件计数：即使后续 UID 抛瞬态异常，也要在 finally
        # 里补发通知，避免“附件已入库但管理员没收到提醒”。
        EmailImportService._unnotified_pending = 0
        if not cfg["host"]:
            EmailImportService._last_error = _("未配置 IMAP 服务器")
            EmailImportService._poll_failures += 1
            self._schedule_next_poll(cfg, failed=True)
            return
        if not cfg["username"] or not cfg["password"]:
            EmailImportService._last_error = _(
                "请先在邮件服务中配置 SMTP/IMAP 账号"
            )
            EmailImportService._poll_failures += 1
            self._schedule_next_poll(cfg, failed=True)
            return

        client = self._build_client(cfg)
        try:
            client.connect()
            client.login(cfg["username"], cfg["password"])
            new_count = self._poll_with_client(client, cfg)
            EmailImportService._last_poll_at = time.time()
            EmailImportService._last_error = ""
            EmailImportService._last_cycle = {
                "time": EmailImportService._last_poll_at,
                "new_items": new_count,
            }
            EmailImportService._poll_failures = 0
            self._schedule_next_poll(cfg, failed=False)
        except Exception as err:
            EmailImportService._last_error = str(err)[:500]
            EmailImportService._poll_failures += 1
            self._schedule_next_poll(cfg, failed=True)
            raise
        finally:
            pending = EmailImportService._unnotified_pending
            EmailImportService._unnotified_pending = 0
            if pending > 0:
                self._notify_admins(
                    _("邮箱收书：新增 %(count)d 个附件待审核") % {"count": pending}
                )
            client.logout()

    def _schedule_next_poll(self, cfg, failed):
        now = time.time()
        interval = cfg["interval"]
        if failed:
            failures = min(EmailImportService._poll_failures, 4)
            delay = min(interval * (2 ** failures), 1800)
        else:
            delay = interval
        EmailImportService._next_poll_at = now + delay

    def _poll_with_client(self, client, cfg):
        uidvalidity = client.select(cfg["folder"])
        server = "%s:%s" % (cfg["host"], cfg["port"])
        mailbox = mailbox_key(server, cfg["username"], cfg["folder"])
        state = (
            self.session.query(EmailImportState)
            .filter(EmailImportState.mailbox == mailbox)
            .first()
        )
        if state is None:
            state = EmailImportState(mailbox, uidvalidity)
            self.session.add(state)
            self.session.commit()
        elif int(state.uidvalidity or 0) != int(uidvalidity or 0):
            logging.info(
                "[EMAIL_IMPORT] UIDVALIDITY changed for %s: %s -> %s",
                mailbox, state.uidvalidity, uidvalidity,
            )
            state.uidvalidity = int(uidvalidity or 0)
            state.last_uid = 0
            state.updated_at = datetime.datetime.now()
            # 旧 UID 的失败计数已经失去意义，清掉避免类级字典长期增长。
            for key in list(EmailImportService._fail_counts):
                if (len(key) == 3 and key[0] == mailbox) or (
                    len(key) == 4 and key[1] == mailbox
                ):
                    EmailImportService._fail_counts.pop(key, None)
            for key in list(EmailImportService._capacity_blocked):
                if key[0] == mailbox:
                    EmailImportService._capacity_blocked.pop(key, None)
            self.session.commit()

        last_uid = int(state.last_uid or 0)
        uids = client.search_uids(last_uid, cfg["max_per_cycle"])
        new_count = 0
        last_contiguous = last_uid
        blocked = False
        for uid in uids:
            if blocked:
                break
            try:
                result = self._process_message(client, cfg, mailbox, uidvalidity, uid)
                if result is None:
                    # 待审队列已满：本轮不推进游标，等管理员处理后再重试，
                    # 避免把未落库的附件永久跳过。
                    blocked = True
                    break
                added, action_ok = result
                new_count += added
                parse_key = (mailbox, int(uidvalidity or 0), uid)
                action_key = ("after",) + parse_key
                if action_ok:
                    last_contiguous = max(last_contiguous, uid)
                    EmailImportService._fail_counts.pop(parse_key, None)
                    EmailImportService._fail_counts.pop(action_key, None)
                else:
                    # 附件已落库，只是移动/标记已读失败：不推进游标，下轮
                    # 重新取同一封（hash 去重会跳过附件）并重试邮箱动作。
                    failures = EmailImportService._fail_counts.get(action_key, 0) + 1
                    EmailImportService._fail_counts[action_key] = failures
                    if failures >= 3:
                        logging.warning(
                            "[EMAIL_IMPORT] after-process kept failing uid=%s, advance cursor",
                            uid,
                        )
                        last_contiguous = max(last_contiguous, uid)
                        EmailImportService._fail_counts.pop(action_key, None)
                    else:
                        blocked = True
            except EmailImportFetchError as err:
                key = ("fetch", mailbox, int(uidvalidity or 0), uid)
                failures = EmailImportService._fail_counts.get(key, 0) + 1
                EmailImportService._fail_counts[key] = failures
                if failures >= 3:
                    logging.warning(
                        "[EMAIL_IMPORT] fetch kept failing uid=%s, skip message", uid
                    )
                    self._record_message_error(
                        mailbox, uidvalidity, uid, "fetch_failed: %s" % err
                    )
                    last_contiguous = max(last_contiguous, uid)
                    EmailImportService._fail_counts.pop(key, None)
                else:
                    logging.warning("[EMAIL_IMPORT] fetch failed uid=%s: %s", uid, err)
                    if last_contiguous > last_uid:
                        try:
                            state.last_uid = last_contiguous
                            state.updated_at = datetime.datetime.now()
                            self.session.commit()
                        except Exception:
                            self.session.rollback()
                    raise
            except EmailImportParseError as err:
                logging.exception("[EMAIL_IMPORT] message uid=%s parse failed", uid)
                key = (mailbox, int(uidvalidity or 0), uid)
                failures = EmailImportService._fail_counts.get(key, 0) + 1
                EmailImportService._fail_counts[key] = failures
                if failures >= 3:
                    self._record_parse_failure(mailbox, uidvalidity, uid, err)
                    last_contiguous = max(last_contiguous, uid)
                    EmailImportService._fail_counts.pop(key, None)
                else:
                    blocked = True
            except Exception:
                # 网络/磁盘/数据库错误：先保存本轮已成功的连续游标，再中止本轮。
                # 当前失败 UID 不在 last_contiguous 内，下轮会重试它。
                logging.exception("[EMAIL_IMPORT] message uid=%s failed transiently", uid)
                if last_contiguous > last_uid:
                    try:
                        state.last_uid = last_contiguous
                        state.updated_at = datetime.datetime.now()
                        self.session.commit()
                    except Exception:
                        self.session.rollback()
                raise

        if last_contiguous > last_uid:
            state.last_uid = last_contiguous
            state.updated_at = datetime.datetime.now()
            self.session.commit()
        return new_count

    def _process_message(self, client, cfg, mailbox, uidvalidity, uid):
        if self._queue_full(cfg):
            logging.warning("[EMAIL_IMPORT] pending queue full, pause before fetching uid=%s", uid)
            self._notify_queue_full()
            return None

        capacity_key = (mailbox, int(uidvalidity or 0), uid)
        blocked_info = EmailImportService._capacity_blocked.get(capacity_key)
        if blocked_info is not None:
            blocked_usage, blocked_limit, blocked_pending = blocked_info
            usage = self._quarantine_usage()
            limit = cfg["max_quarantine_mb"] * MEGA_BYTES
            pending = self._pending_count()
            still_blocked = all((
                usage >= blocked_usage,
                limit <= blocked_limit,
                pending >= blocked_pending,
            ))
            if still_blocked:
                # 空间/上限/待审数量都没释放前直接跳过，不重复下载同一封大邮件。
                self._notify_queue_full()
                return None
            EmailImportService._capacity_blocked.pop(capacity_key, None)

        max_message_bytes = cfg["max_size_mb"] * MEGA_BYTES * max(1, cfg["max_per_message"]) * 1.5
        max_message_bytes = int(min(max_message_bytes, HARD_MAX_MESSAGE_BYTES))
        message_size = client.fetch_size(uid)
        if not message_size:
            # 服务器没给 RFC822.SIZE 时不能直接 BODY.PEEK[] 整封读入内存；
            # 宁可落错误行让管理员看到，也不做无界读取。
            logging.warning("[EMAIL_IMPORT] message size unknown, skip uid=%s", uid)
            self._record_message_error(mailbox, uidvalidity, uid, "message_size_unknown")
            action_ok = self._apply_after_process(client, cfg, uid)
            return 0, action_ok
        if message_size > max_message_bytes + 2 * MEGA_BYTES:
            logging.warning("[EMAIL_IMPORT] skip oversized message uid=%s size=%s", uid, message_size)
            self._record_message_error(
                mailbox, uidvalidity, uid,
                "message_too_large: %d bytes" % int(message_size),
                size=message_size,
            )
            action_ok = self._apply_after_process(client, cfg, uid)
            return 0, action_ok

        raw = client.fetch_message(uid)
        if len(raw) > HARD_MAX_MESSAGE_BYTES:
            # 服务器谎报 SIZE 时的兜底：虽然已经读进内存，至少不再落盘/解析。
            logging.warning("[EMAIL_IMPORT] fetched message exceeds hard cap uid=%s", uid)
            self._record_message_error(
                mailbox, uidvalidity, uid,
                "message_too_large: %d bytes" % len(raw),
                size=len(raw),
            )
            action_ok = self._apply_after_process(client, cfg, uid)
            return 0, action_ok

        try:
            msg = parse_mail_bytes(raw)
            auto_reply = is_auto_reply_or_dsn(msg)
        except Exception as err:
            raise EmailImportParseError(str(err)) from err
        if auto_reply:
            logging.info("[EMAIL_IMPORT] skip auto reply/DSN uid=%s", uid)
            action_ok = self._apply_after_process(client, cfg, uid)
            return 0, action_ok

        skipped = []
        try:
            attachments = extract_attachments(
                msg,
                cfg["ext"],
                cfg["max_size_mb"] * MEGA_BYTES,
                cfg["max_per_message"],
                skipped,
            )
            meta = parse_message_meta(msg)
        except Exception as err:
            raise EmailImportParseError(str(err)) from err
        quarantine_limit = cfg["max_quarantine_mb"] * MEGA_BYTES
        if any(attachment["size"] > quarantine_limit for attachment in attachments):
            # 单个附件比隔离区总配额还大，等多久都放不下；落错误行并跳过整封，
            # 避免水位永久阻塞游标。整封丢弃优先于「部分附件被跳过」：每封信
            # 只能有一条 message 级 error 行，先记更严重的整封原因。
            self._record_message_error(
                mailbox,
                uidvalidity,
                uid,
                "attachment_too_large_for_quarantine",
                meta=meta,
            )
            action_ok = self._apply_after_process(client, cfg, uid)
            return 0, action_ok
        if skipped:
            # 合法后缀但超过单附件/单封数量上限、解码失败或 MIME 被截断：这些
            # 附件不会入待审，但邮件仍会被标已读/移动归档。落一条 message 级
            # 错误行，管理员至少能看到「有附件被跳过」，而不是以为附件凭空消失。
            size_skipped = sum(1 for entry in skipped if entry["reason"] == "size")
            count_skipped = sum(1 for entry in skipped if entry["reason"] == "count")
            unreadable = sum(1 for entry in skipped if entry["reason"] == "unreadable")
            truncated = any(entry["reason"] == "truncated" for entry in skipped)
            details = []
            if size_skipped:
                details.append("%d over %dMB" % (size_skipped, cfg["max_size_mb"]))
            if count_skipped:
                details.append(
                    "%d over %d per message" % (count_skipped, cfg["max_per_message"])
                )
            if unreadable:
                details.append("%d unreadable" % unreadable)
            if truncated:
                details.append("MIME parts truncated")
            if not details:
                details.append("%d skipped" % len(skipped))
            self._record_message_error(
                mailbox,
                uidvalidity,
                uid,
                "attachments_skipped: " + "; ".join(details),
                meta=meta,
            )

        added = 0
        for attachment in attachments:
            if self._attachment_duplicate(
                attachment["sha256"], mailbox, uidvalidity, uid
            ):
                logging.info("[EMAIL_IMPORT] duplicate attachment skipped: %s", attachment["name"])
                continue
            if self._queue_full(cfg, extra_bytes=attachment["size"]):
                logging.warning("[EMAIL_IMPORT] pending queue full, skip attachment: %s", attachment["name"])
                EmailImportService._capacity_blocked[capacity_key] = (
                    self._quarantine_usage(),
                    quarantine_limit,
                    self._pending_count(),
                )
                self._notify_queue_full()
                return None
            path = self._save_attachment(attachment)
            item = EmailImportItem(mailbox, uid, uidvalidity, attachment["sha256"])
            item.message_id = meta["message_id"]
            item.sender = meta["sender"]
            item.subject = meta["subject"]
            item.received_at = meta["received_at"]
            item.attachment_name = attachment["name"]
            item.size = attachment["size"]
            item.format = attachment["ext"]
            item.quarantine_path = path
            try:
                self.session.add(item)
                self.session.commit()
            except Exception:
                self.session.rollback()
                self.delete_quarantine_file(path)
                raise
            added += 1
            EmailImportService._unnotified_pending += 1

        EmailImportService._capacity_blocked.pop(capacity_key, None)
        action_ok = self._apply_after_process(client, cfg, uid)
        return added, action_ok

    def _attachment_duplicate(self, attachment_hash, mailbox, uidvalidity, uid):
        if not attachment_hash:
            return False
        # 成功/已审核过的附件全局去重；ERROR/INVALID 只对同一封信去重，
        # 这样管理员/发件人重发同一文件（新 UID）还能重新进入待审。
        statuses = (
            EmailImportItem.STATUS_PENDING,
            EmailImportItem.STATUS_APPROVED,
            EmailImportItem.STATUS_IMPORTING,
            EmailImportItem.STATUS_IMPORTED,
            EmailImportItem.STATUS_EXIST,
            EmailImportItem.STATUS_REJECTED,
            EmailImportItem.STATUS_EXPIRED,
        )
        row = (
            self.session.query(EmailImportItem.id)
            .filter(EmailImportItem.attachment_hash == attachment_hash)
            .filter(EmailImportItem.status.in_(statuses))
            .first()
        )
        if row is not None:
            return True
        row = (
            self.session.query(EmailImportItem.id)
            .filter(EmailImportItem.mailbox == mailbox)
            .filter(EmailImportItem.uidvalidity == int(uidvalidity or 0))
            .filter(EmailImportItem.uid == int(uid))
            .filter(EmailImportItem.attachment_hash == attachment_hash)
            .filter(EmailImportItem.status.in_((
                EmailImportItem.STATUS_ERROR,
                EmailImportItem.STATUS_INVALID,
            )))
            .first()
        )
        return row is not None

    def _pending_count(self):
        return (
            self.session.query(EmailImportItem.id)
            .filter(EmailImportItem.status == EmailImportItem.STATUS_PENDING)
            .count()
        )

    @staticmethod
    def _quarantine_usage():
        # 直接统计磁盘上的实际占用：隔离区固定为 <data>/inbox，文件数受容量/
        # 待审上限约束，walk 成本有界。不能按 DB 行逐条 stat——历史行永不删除，
        # 同一个 check 每封邮件/每个附件都跑一次，会随表增长无限变慢；而且
        # walk 天然包含「终态行删除失败但文件还在」的情况（那正是要占容量的）。
        root = quarantine_root()
        if not root or not os.path.isdir(root):
            return 0
        total = 0
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                try:
                    total += os.path.getsize(os.path.join(dirpath, name))
                except OSError:
                    continue
        return total

    def _queue_full(self, cfg, extra_bytes=0):
        pending = self._pending_count()
        if pending >= cfg["max_pending"]:
            return True
        total = self._quarantine_usage()
        limit = cfg["max_quarantine_mb"] * MEGA_BYTES
        if extra_bytes and total + max(0, int(extra_bytes)) > limit:
            # 新附件本身就会把容量顶穿时也不能落盘，否则上限形同虚设。
            return True
        return total >= limit

    def _save_attachment(self, attachment):
        root = quarantine_root()
        item_dir = os.path.join(root, uuid.uuid4().hex)
        os.makedirs(item_dir, mode=0o700, exist_ok=True)
        try:
            os.chmod(item_dir, 0o700)
        except OSError:
            pass
        path = os.path.join(item_dir, uuid.uuid4().hex + ".part")
        try:
            with open(path, "wb") as stream:
                stream.write(attachment["data"])
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path

    def _apply_after_process(self, client, cfg, uid):
        action = cfg["after_process"]
        try:
            if action == "move":
                if not client.move(uid, cfg["move_folder"]):
                    logging.warning("[EMAIL_IMPORT] move uid=%s failed, fallback to mark_read", uid)
                    client.mark_seen(uid)
                return True
            if action == "mark_read":
                client.mark_seen(uid)
                return True
            # keep: 不动邮件
            return True
        except Exception as err:
            logging.warning("[EMAIL_IMPORT] after-process uid=%s failed: %s", uid, err)
            return False

    def _record_message_error(self, mailbox, uidvalidity, uid, reason, size=0, meta=None):
        existing = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.mailbox == mailbox)
            .filter(EmailImportItem.uidvalidity == int(uidvalidity or 0))
            .filter(EmailImportItem.uid == int(uid))
            .filter(EmailImportItem.attachment_hash == "")
            .first()
        )
        if existing is not None:
            return
        item = EmailImportItem(mailbox, uid, uidvalidity, "", EmailImportItem.STATUS_ERROR)
        # message 级错误没有隔离文件，size 不参与容量统计；邮件原始大小已在 reason 里。
        item.size = 0
        item.reason = str(reason)[:1024]
        if meta:
            # 已经解析过邮件（超限/跳过附件）时把发件人/主题带上，否则待审页
            # 只显示一条无标题、无发件人的错误行，管理员无法定位是哪封信。
            item.message_id = str(meta.get("message_id") or "")[:512]
            item.sender = str(meta.get("sender") or "")[:512]
            item.subject = str(meta.get("subject") or "")[:1024]
            item.received_at = meta.get("received_at")
        self.session.add(item)
        self.session.commit()

    def _record_parse_failure(self, mailbox, uidvalidity, uid, err):
        self._record_message_error(
            mailbox, uidvalidity, uid, "parse_failed: %s" % err
        )

    def _process_approved(self):
        if self._scan_is_busy():
            return
        rows = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.status == EmailImportItem.STATUS_APPROVED)
            .order_by(EmailImportItem.id.asc())
            .limit(APPROVE_BATCH_SIZE)
            .all()
        )
        if not rows:
            return

        now = datetime.datetime.now()
        valid_rows = []
        for row in rows:
            if self._valid_quarantine_file(row.quarantine_path):
                valid_rows.append(row)
                continue
            attempts = int(row.attempts or 0) + 1
            if attempts < 20:
                # 卷未挂载/权限暂不可读属瞬态：先保留 approved 重试，避免审批永久丢失。
                self.session.query(EmailImportItem).filter(
                    EmailImportItem.id == row.id
                ).filter(
                    EmailImportItem.status == EmailImportItem.STATUS_APPROVED
                ).update({
                    EmailImportItem.attempts: attempts,
                    EmailImportItem.reason: "file_missing_retry",
                    EmailImportItem.updated_at: now,
                }, synchronize_session=False)
            else:
                self.session.query(EmailImportItem).filter(
                    EmailImportItem.id == row.id
                ).filter(
                    EmailImportItem.status == EmailImportItem.STATUS_APPROVED
                ).update({
                    EmailImportItem.status: EmailImportItem.STATUS_ERROR,
                    EmailImportItem.reason: "file_missing",
                    EmailImportItem.attempts: attempts,
                    EmailImportItem.size: 0,
                    EmailImportItem.updated_at: now,
                }, synchronize_session=False)
        self.session.commit()
        if not valid_rows:
            return

        # 一个 do_import 批次只能带一个 sole 选项；管理员可能分批用不同勾选状态
        # 批准，这里先导入最早一个可导入分组，其余保留 approved 下一轮再处理。
        group_sole = bool(valid_rows[0].sole)
        valid_rows = [row for row in valid_rows if bool(row.sole) == group_sole]

        import_id = self._next_import_id()
        now = datetime.datetime.now()
        # 条件更新：admin 可能在查询与领取之间把 approved 改成 rejected，
        # 只有仍是 approved 的行才允许进入 importing。
        claimed_count = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.id.in_([row.id for row in valid_rows]))
            .filter(EmailImportItem.status == EmailImportItem.STATUS_APPROVED)
            .update({
                EmailImportItem.status: EmailImportItem.STATUS_IMPORTING,
                EmailImportItem.import_id: import_id,
                EmailImportItem.attempts: EmailImportItem.attempts + 1,
                EmailImportItem.reason: "",
                EmailImportItem.updated_at: now,
            }, synchronize_session=False)
        )
        self.session.commit()
        if not claimed_count:
            return

        claimed_rows = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.id.in_([row.id for row in valid_rows]))
            .filter(EmailImportItem.import_id == import_id)
            .filter(EmailImportItem.status == EmailImportItem.STATUS_IMPORTING)
            .all()
        )
        paths = []
        materialize_failed = []
        adopted_delete = []
        for row in claimed_rows:
            final_path = self._materialize_quarantine_file(row)
            if not final_path:
                materialize_failed.append(row)
                continue
            existing = self._find_existing_scan_result(final_path)
            if existing is not None and self._apply_scan_result(
                row, existing, datetime.datetime.now(), adopted_delete
            ):
                self.session.commit()
                continue
            paths.append(final_path)
            # 每改一个就落库，缩小「已改名但 DB 仍是 .part」的崩溃窗口。
            self.session.commit()

        if materialize_failed:
            failed_ids = [row.id for row in materialize_failed]
            self.session.query(EmailImportItem).filter(
                EmailImportItem.id.in_(failed_ids)
            ).filter(
                EmailImportItem.status == EmailImportItem.STATUS_IMPORTING
            ).update({
                EmailImportItem.status: EmailImportItem.STATUS_ERROR,
                EmailImportItem.reason: "file_missing",
                EmailImportItem.size: 0,
                EmailImportItem.updated_at: datetime.datetime.now(),
            }, synchronize_session=False)
            self.session.commit()

        for path in adopted_delete:
            self.delete_quarantine_file(path)

        if not paths:
            return
        try:
            self._start_import(paths, import_id, sole=group_sole)
        except Exception as err:
            logging.exception("[EMAIL_IMPORT] start import failed: %s", err)
            now = datetime.datetime.now()
            self.session.query(EmailImportItem).filter(
                EmailImportItem.import_id == import_id
            ).filter(
                EmailImportItem.status == EmailImportItem.STATUS_IMPORTING
            ).update({
                EmailImportItem.status: EmailImportItem.STATUS_APPROVED,
                EmailImportItem.import_id: 0,
                EmailImportItem.reason: "import_start_failed",
                EmailImportItem.updated_at: now,
            }, synchronize_session=False)
            # 服务起不来时不能无限 approved<->importing 翻烧饼：attempts 在
            # claim 阶段已 +1，达到上限就转终态，让管理员看到明确失败。
            self.session.query(EmailImportItem).filter(
                EmailImportItem.id.in_([row.id for row in claimed_rows])
            ).filter(
                EmailImportItem.status == EmailImportItem.STATUS_APPROVED
            ).filter(
                EmailImportItem.attempts >= 5
            ).update({
                EmailImportItem.status: EmailImportItem.STATUS_ERROR,
                EmailImportItem.reason: "import_start_failed",
                EmailImportItem.updated_at: now,
            }, synchronize_session=False)
            self.session.commit()
            return
        logging.info("[EMAIL_IMPORT] import started id=%s files=%d", import_id, len(paths))

    def _next_import_id(self):
        """生成能塞进 32 位 INTEGER 的 import_id（ScanFile.import_id 是 Integer）。

        秒级时间戳在本世纪内都小于 2^31；同秒内重复时顺延，避免与既有批次撞号。
        """
        candidate = int(time.time()) % 2147483647 or 1
        while True:
            used = (
                self.session.query(ScanFile.id)
                .filter(ScanFile.import_id == candidate)
                .first()
            )
            if used is None:
                used = (
                    self.session.query(EmailImportItem.id)
                    .filter(EmailImportItem.import_id == candidate)
                    .first()
                )
            if used is None:
                return candidate
            candidate = candidate % 2147483647 + 1

    def _materialize_quarantine_file(self, row):
        """把隔离区的 .part 改名为带真实后缀的文件；改名失败返回空串。"""
        path = row.quarantine_path or ""
        if not path:
            return ""
        if not is_within_dir(quarantine_root(), path):
            return ""
        if not path.endswith(".part"):
            return path if os.path.isfile(path) else ""
        ext = (row.format or "").lower()
        if not ext or not re.fullmatch(r"[a-z0-9]{1,16}", ext):
            return ""
        final_path = path[:-len(".part")] + "." + ext
        if not os.path.isfile(path):
            # 崩溃窗口自愈：.part 已改名成功、DB 路径还停在 .part。
            if os.path.isfile(final_path):
                row.quarantine_path = final_path
                return final_path
            return ""
        try:
            os.replace(path, final_path)
        except OSError as err:
            logging.warning("[EMAIL_IMPORT] materialize failed: %s", err)
            return ""
        row.quarantine_path = final_path
        return final_path

    def _scan_is_busy(self):
        try:
            from webserver.services.scan_service import ScanService
        except Exception:
            return False
        if ScanService.is_importing() or ScanService.is_bulk_deleting():
            return True
        try:
            from webserver.services.baidu_pan import BaiduPanImportService
        except Exception:
            return False
        return BaiduPanImportService.is_running()

    def _admin_user_id(self):
        row = (
            self.session.query(Reader.id)
            .filter(Reader.admin)
            .order_by(Reader.id.asc())
            .first()
        )
        if row is not None and row[0]:
            return int(row[0])
        return clamp_int(CONF.get("ADMIN_ID", 1), 1, 1, 2147483647)

    def _start_import(self, paths, import_id, *, sole):
        from webserver.services.scan_service import ImportOptions, ScanService
        options = ImportOptions(
            import_id=import_id,
            sole=bool(sole),
        )
        ScanService().do_import(paths, self._admin_user_id(), options)

    def _find_existing_scan_result(self, path):
        """按隔离文件路径找已有 ScanFile 终态，跨 import_id 对账。

        同一路径可能已被上一轮导入/目录监控导入过；do_import 对已 IMPORTED
        的路径不会再建新行，只按 import_id 查会永远查不到，形成重试死循环。
        """
        if not path:
            return None
        terminal = (ScanFile.IMPORTED, ScanFile.EXIST, ScanFile.DROP, ScanFile.INVALID)
        row = (
            self.session.query(ScanFile)
            .filter(ScanFile.path == path)
            .filter(ScanFile.status.in_(terminal))
            .order_by(ScanFile.id.desc())
            .first()
        )
        if row is not None:
            return row

        base = os.path.basename(path)
        if not base:
            return None
        candidates = (
            self.session.query(ScanFile)
            .filter(ScanFile.path.like("%" + _like_escape(base), escape="\\"))
            .filter(ScanFile.status.in_(terminal))
            .order_by(ScanFile.id.desc())
            .all()
        )
        target = os.path.realpath(path)
        for candidate in candidates:
            if os.path.realpath(candidate.path or "") == target:
                return candidate
        return None

    def _apply_scan_result(self, item, scan_row, now, delete_paths):
        if scan_row is None:
            return False
        if scan_row.status == ScanFile.IMPORTED:
            book_id = int(scan_row.book_id or 0)
            if book_id <= 0:
                # calibre 返回 None 时 ScanService 仍可能标 IMPORTED；不能删唯一副本。
                item.status = EmailImportItem.STATUS_ERROR
                item.reason = "book_id_missing"
                item.updated_at = now
                return True
            item.status = EmailImportItem.STATUS_IMPORTED
            item.book_id = book_id
            item.reason = ""
            item.updated_at = now
            delete_paths.append(item.quarantine_path)
            return True
        if scan_row.status in (ScanFile.EXIST, ScanFile.DROP):
            item.status = EmailImportItem.STATUS_EXIST
            item.book_id = int(scan_row.book_id or 0)
            item.reason = "already_in_library"
            item.updated_at = now
            delete_paths.append(item.quarantine_path)
            return True
        if scan_row.status == ScanFile.INVALID:
            item.status = EmailImportItem.STATUS_INVALID
            item.reason = "invalid_book"
            item.updated_at = now
            return True
        return False

    def _reconcile_imports(self):
        rows = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.status == EmailImportItem.STATUS_IMPORTING)
            .order_by(EmailImportItem.id.asc())
            .all()
        )
        if not rows:
            return
        # IMPORTED 在 calibre 入库时已提交，不必等 auto_fill 结束才回写。
        busy = self._scan_is_busy()

        now = datetime.datetime.now()
        delete_paths = []
        remaining = []
        for row in rows:
            existing = self._find_existing_scan_result(row.quarantine_path)
            if existing is not None and self._apply_scan_result(row, existing, now, delete_paths):
                continue
            remaining.append(row)
        if len(remaining) != len(rows):
            self.session.commit()
            for path in delete_paths:
                self.delete_quarantine_file(path)
        rows = remaining
        if not rows:
            return

        grouped = {}
        for row in rows:
            grouped.setdefault(int(row.import_id or 0), []).append(row)

        for import_id, items in grouped.items():
            scan_rows = (
                self.session.query(ScanFile)
                .filter(ScanFile.import_id == int(import_id))
                .all()
            )
            if not scan_rows:
                if busy:
                    continue
                self._revert_not_started(items, now)
                continue
            by_path = {}
            for scan_row in scan_rows:
                by_path[os.path.realpath(scan_row.path or "")] = scan_row
            delete_paths = []
            for item in items:
                scan_row = by_path.get(os.path.realpath(item.quarantine_path or ""))
                if scan_row is None:
                    existing = self._find_existing_scan_result(item.quarantine_path)
                    if existing is not None and self._apply_scan_result(item, existing, now, delete_paths):
                        continue
                    if busy:
                        continue
                    started = item.updated_at or item.created_at or now
                    if (now - started).total_seconds() <= IMPORT_START_GRACE_SECONDS:
                        # 同批 ScanFile 可能还没落库/被别的 import_id 抢到，先等宽限期。
                        continue
                    item.status = EmailImportItem.STATUS_ERROR
                    item.reason = "no_scanfile"
                    item.updated_at = now
                    continue
                if self._apply_scan_result(item, scan_row, now, delete_paths):
                    continue
                if busy:
                    continue
                started = item.updated_at or item.created_at or now
                if (now - started).total_seconds() > IMPORT_RESULT_GRACE_SECONDS:
                    item.status = EmailImportItem.STATUS_ERROR
                    item.reason = "not_imported"
                    item.updated_at = now
            self.session.commit()
            for path in delete_paths:
                self.delete_quarantine_file(path)

    def _revert_not_started(self, items, now):
        for item in items:
            started = item.updated_at or item.created_at or now
            if (now - started).total_seconds() < IMPORT_START_GRACE_SECONDS:
                return
        for item in items:
            attempts = int(item.attempts or 0)
            item.import_id = 0
            if attempts >= 5:
                item.status = EmailImportItem.STATUS_ERROR
                item.reason = "import_retry_exhausted"
            else:
                item.status = EmailImportItem.STATUS_APPROVED
                item.reason = "import_not_started"
            item.updated_at = now
        self.session.commit()

    def _cleanup_orphans(self):
        """清理没有 DB 引用、且已超过 24 小时的隔离文件（崩溃/改名窗口遗留）。"""
        root = quarantine_root()
        if not root or not os.path.isdir(root):
            return
        # 只保护仍需要文件的 ACTIVE 记录；终态记录（rejected/expired/imported…）
        # 如果删除失败，其文件应按孤儿重试清理，不能永久占着隔离区。
        known = set()
        for (path,) in (
            self.session.query(EmailImportItem.quarantine_path)
            .filter(EmailImportItem.status.in_(EmailImportItem.ACTIVE_STATUSES))
            .all()
        ):
            if path:
                known.add(os.path.realpath(path))
        cutoff = time.time() - 24 * 3600
        removed = 0
        for dirpath, _dirnames, filenames in os.walk(root, topdown=False):
            for name in filenames:
                path = os.path.join(dirpath, name)
                try:
                    if os.path.getmtime(path) >= cutoff:
                        continue
                except OSError:
                    continue
                if os.path.realpath(path) in known:
                    continue
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    continue
            try:
                # 根目录本身不删：它带 0700 权限、由 run_forever 建立，
                # 删掉后下次 makedirs 只会按 umask 重建中间目录。
                if os.path.realpath(dirpath) != os.path.realpath(root):
                    os.rmdir(dirpath)
            except OSError:
                pass
        if removed:
            logging.warning("[EMAIL_IMPORT] removed %d orphan quarantine files", removed)

    def _cleanup_expired(self):
        cfg = self._config()
        now = datetime.datetime.now()
        cutoff = now - datetime.timedelta(days=cfg["retention_days"])
        expirable = (
            EmailImportItem.STATUS_PENDING,
            EmailImportItem.STATUS_APPROVED,
            EmailImportItem.STATUS_INVALID,
            EmailImportItem.STATUS_ERROR,
        )
        expired = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.status.in_(expirable))
            .filter(EmailImportItem.updated_at < cutoff)
            .all()
        )
        expired_count = 0
        expired_paths = []
        for item in expired:
            # 条件更新：防止 admin 在同一时刻批准（updated_at 已刷新）后被误过期。
            changed = (
                self.session.query(EmailImportItem)
                .filter(EmailImportItem.id == item.id)
                .filter(EmailImportItem.status.in_(expirable))
                .filter(EmailImportItem.updated_at < cutoff)
                .update({
                    EmailImportItem.status: EmailImportItem.STATUS_EXPIRED,
                    EmailImportItem.reason: "retention_expired",
                    EmailImportItem.updated_at: now,
                }, synchronize_session=False)
            )
            if changed:
                expired_paths.append(item.quarantine_path)
                expired_count += 1
        if expired_count:
            self.session.commit()
            for path in expired_paths:
                self.delete_quarantine_file(path)
            logging.info("[EMAIL_IMPORT] expired %d pending items", expired_count)

        stale_cutoff = now - datetime.timedelta(seconds=STALE_IMPORTING_SECONDS)
        stale = (
            self.session.query(EmailImportItem)
            .filter(EmailImportItem.status == EmailImportItem.STATUS_IMPORTING)
            .filter(EmailImportItem.updated_at < stale_cutoff)
            .all()
        )
        if stale and not self._scan_is_busy():
            stale_ids = [item.id for item in stale]
            self.session.query(EmailImportItem).filter(
                EmailImportItem.id.in_(stale_ids)
            ).filter(
                EmailImportItem.status == EmailImportItem.STATUS_IMPORTING
            ).filter(
                EmailImportItem.updated_at < stale_cutoff
            ).update({
                EmailImportItem.status: EmailImportItem.STATUS_ERROR,
                EmailImportItem.reason: "import_timeout",
                EmailImportItem.updated_at: now,
            }, synchronize_session=False)
            self.session.commit()

    def _valid_quarantine_file(self, path):
        if not path:
            return False
        if not is_within_dir(quarantine_root(), path):
            return False
        return os.path.isfile(path)

    @staticmethod
    def delete_quarantine_file(path):
        if not path:
            return False
        root = quarantine_root()
        if not is_within_dir(root, path):
            return False
        try:
            if os.path.isfile(path):
                os.remove(path)
            parent = os.path.dirname(path)
            if os.path.isdir(parent) and is_within_dir(root, parent):
                try:
                    os.rmdir(parent)
                except OSError:
                    pass
            return True
        except OSError as err:
            logging.warning("[EMAIL_IMPORT] delete quarantine file failed: %s", err)
            return False

    def _notify_admins(self, message):
        try:
            admins = self.session.query(Reader).filter(Reader.admin).all()
            for admin in admins:
                self.add_msg(admin.id, "info", message)
            return True
        except Exception as err:
            logging.warning("[EMAIL_IMPORT] notify admins failed: %s", err)
            return False

    def _notify_queue_full(self):
        now = time.time()
        if now - EmailImportService._queue_full_notified_at < 1800:
            return
        if self._notify_admins(_("邮箱收书：待审队列已满，请及时处理")):
            EmailImportService._queue_full_notified_at = now
