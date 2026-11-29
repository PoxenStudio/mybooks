#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""邮箱收书：IMAP 轮询 + 待审核隔离区 + 审批后导入。

所有来信附件都进 email_import_items(status=pending)，管理员在
/admin/email-import 确认后才调用 ScanService.do_import 入库。
"""

import datetime
import imaplib
import logging
import os
import re
import threading
import time
import uuid

from webserver import loader
from webserver.i18n import _
from webserver.models import EmailImportItem, EmailImportState, Reader, ScanFile
from webserver.services import AsyncService
from webserver.services.email_import_lib import (
    as_bool,
    clamp_int,
    derive_imap_server,
    extract_attachments,
    is_auto_reply_or_dsn,
    is_within_dir,
    mailbox_key,
    normalize_ext_whitelist,
    parse_mail_bytes,
    parse_message_meta,
)

CONF = loader.get_settings()

MEGA_BYTES = 1024 * 1024
# 单封邮件原始数据硬上限：即使配置允许 5×100MB，也不把 500MB 原始邮件读进内存。
HARD_MAX_MESSAGE_BYTES = 256 * MEGA_BYTES
APPROVE_BATCH_SIZE = 20
IMPORT_START_GRACE_SECONDS = 120
IMPORT_RESULT_GRACE_SECONDS = 1800
STALE_IMPORTING_SECONDS = 24 * 3600


def _like_escape(value):
    """转义 LIKE 通配符；附件名由发件方控制，不能让它把查询退化成全表扫。"""
    return (value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def quarantine_root():
    # 独立持久目录：既不在 scan_upload_path（会被 inotify/全量扫描），
    # 也不在 upload_path（会被管理页「清理文件」整目录删除）。
    path = (CONF.get("EMAIL_IMPORT_QUARANTINE_PATH", "") or "").strip()
    if path:
        return os.path.realpath(path)
    base = CONF.get("upload_path") or "/data/books/upload/"
    return os.path.join(os.path.dirname(os.path.normpath(base)), "email_quarantine")


class ImapClient:
    """imaplib 的薄封装，方便单测注入 Fake。"""

    def __init__(self, host, port, use_ssl=True, timeout=30):
        self.host = host
        self.port = int(port)
        self.use_ssl = bool(use_ssl)
        self.timeout = timeout
        self.conn = None

    def connect(self):
        if self.use_ssl:
            self.conn = imaplib.IMAP4_SSL(self.host, self.port, timeout=self.timeout)
        else:
            self.conn = imaplib.IMAP4(self.host, self.port, timeout=self.timeout)

    def login(self, username, password):
        self.conn.login(username, password)

    def select(self, folder):
        typ, _data = self.conn.select(folder, readonly=False)
        if typ != "OK":
            raise RuntimeError("select %s failed: %s" % (folder, typ))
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
        if typ != "OK" or not data:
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
            raise RuntimeError("fetch uid=%s failed: %s" % (uid, typ))
        chunks = []
        for item in data:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                return item[1]
            if isinstance(item, bytes):
                chunks.append(item)
        if chunks:
            return b"".join(chunks)
        raise RuntimeError("fetch uid=%s returned no body" % uid)

    def mark_seen(self, uid):
        self.conn.uid("store", str(uid), "+FLAGS", "(\\Seen)")

    def move(self, uid, folder):
        try:
            # MOVE 到不存在的文件夹会失败；先尝试创建（已存在时服务器返回 NO，忽略）。
            self.conn.create(folder)
        except Exception:
            pass
        try:
            typ, _data = self.conn.uid("move", str(uid), folder)
            if typ == "OK":
                return True
        except Exception:
            pass
        try:
            typ, _data = self.conn.uid("copy", str(uid), folder)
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
    _force_poll = False

    @classmethod
    def wake(cls, force_poll=False):
        if force_poll:
            cls._force_poll = True
        cls._wake_event.set()

    @AsyncService.register_service(heavy=False)
    def run_forever(self):
        logging.info("[EMAIL_IMPORT] service started")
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
        force_poll = EmailImportService._force_poll
        EmailImportService._force_poll = False
        if not force_poll and now < EmailImportService._next_poll_at:
            return
        self._poll_once()

    def _config(self):
        use_smtp = as_bool(CONF.get("EMAIL_IMPORT_USE_SMTP_ACCOUNT", True), True)
        if use_smtp:
            username = CONF.get("smtp_username", "") or ""
            password = CONF.get("smtp_password", "") or ""
        else:
            username = CONF.get("EMAIL_IMPORT_USERNAME", "") or ""
            password = CONF.get("EMAIL_IMPORT_PASSWORD", "") or ""
        host = derive_imap_server(CONF.get("EMAIL_IMPORT_IMAP_SERVER", ""))
        if not host:
            host = derive_imap_server(CONF.get("smtp_server", ""))
        return {
            "host": host,
            "port": clamp_int(CONF.get("EMAIL_IMPORT_IMAP_PORT", 993), 993, 1, 65535),
            "ssl": as_bool(CONF.get("EMAIL_IMPORT_IMAP_SSL", True), True),
            "username": str(username).strip(),
            "password": str(password),
            "folder": str(CONF.get("EMAIL_IMPORT_FOLDER", "INBOX") or "INBOX").strip() or "INBOX",
            "ext": normalize_ext_whitelist(CONF.get("EMAIL_IMPORT_EXT_WHITELIST", [])),
            "max_size_mb": clamp_int(CONF.get("EMAIL_IMPORT_MAX_SIZE_MB", 50), 50, 1, 4096),
            "max_per_message": clamp_int(CONF.get("EMAIL_IMPORT_MAX_PER_MESSAGE", 3), 3, 1, 100),
            "max_per_cycle": clamp_int(CONF.get("EMAIL_IMPORT_MAX_PER_CYCLE", 20), 20, 1, 500),
            "max_pending": clamp_int(CONF.get("EMAIL_IMPORT_MAX_PENDING_ITEMS", 200), 200, 1, 10000),
            "max_quarantine_mb": clamp_int(CONF.get("EMAIL_IMPORT_MAX_QUARANTINE_MB", 2048), 2048, 1, 1048576),
            "retention_days": clamp_int(CONF.get("EMAIL_IMPORT_RETENTION_DAYS", 7), 7, 1, 365),
            "after_process": CONF.get("EMAIL_IMPORT_AFTER_PROCESS", "mark_read") or "mark_read",
            "move_folder": str(CONF.get("EMAIL_IMPORT_MOVE_FOLDER", "MyBooks-Processed") or "MyBooks-Processed"),
            "interval": clamp_int(CONF.get("EMAIL_IMPORT_POLL_INTERVAL", 300), 300, 60, 86400),
        }

    def _build_client(self, cfg):
        return ImapClient(cfg["host"], cfg["port"], cfg["ssl"])

    @staticmethod
    def public_config():
        """返回可安全下发给管理员状态页的配置摘要（不含密码）。"""
        cfg = EmailImportService()._config()
        return {
            "host": cfg["host"],
            "port": cfg["port"],
            "ssl": cfg["ssl"],
            "folder": cfg["folder"],
            "interval": cfg["interval"],
            "after_process": cfg["after_process"],
        }

    def _poll_once(self):
        cfg = self._config()
        EmailImportService._last_attempt_at = time.time()
        if not cfg["host"]:
            EmailImportService._last_error = _("未配置 IMAP 服务器")
            EmailImportService._poll_failures += 1
            self._schedule_next_poll(cfg, failed=True)
            return
        if not cfg["username"] or not cfg["password"]:
            EmailImportService._last_error = _("未配置 IMAP 用户名或密码")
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
            if new_count > 0:
                if as_bool(CONF.get("EMAIL_IMPORT_NOTIFY_ADMIN", True), True):
                    self._notify_admins(
                        _("邮箱收书：新增 %(count)d 个附件待审核") % {"count": new_count}
                    )
        except Exception as err:
            EmailImportService._last_error = str(err)[:500]
            EmailImportService._poll_failures += 1
            self._schedule_next_poll(cfg, failed=True)
            raise
        finally:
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
                new_count += result
                last_contiguous = max(last_contiguous, uid)
                EmailImportService._fail_counts.pop(
                    (mailbox, int(uidvalidity or 0), uid), None
                )
            except Exception as err:
                logging.exception("[EMAIL_IMPORT] message uid=%s failed", uid)
                key = (mailbox, int(uidvalidity or 0), uid)
                failures = EmailImportService._fail_counts.get(key, 0) + 1
                EmailImportService._fail_counts[key] = failures
                if failures >= 3:
                    self._record_parse_failure(mailbox, uidvalidity, uid, err)
                    last_contiguous = max(last_contiguous, uid)
                    EmailImportService._fail_counts.pop(key, None)
                else:
                    blocked = True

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

        max_message_bytes = cfg["max_size_mb"] * MEGA_BYTES * max(1, cfg["max_per_message"]) * 1.5
        max_message_bytes = int(min(max_message_bytes, HARD_MAX_MESSAGE_BYTES))
        message_size = client.fetch_size(uid)
        if message_size and message_size > max_message_bytes + 2 * MEGA_BYTES:
            logging.warning("[EMAIL_IMPORT] skip oversized message uid=%s size=%s", uid, message_size)
            self._record_message_error(
                mailbox, uidvalidity, uid,
                "message_too_large: %d bytes" % int(message_size),
                size=message_size,
            )
            self._apply_after_process(client, cfg, uid)
            return 0

        raw = client.fetch_message(uid)
        msg = parse_mail_bytes(raw)
        if is_auto_reply_or_dsn(msg):
            logging.info("[EMAIL_IMPORT] skip auto reply/DSN uid=%s", uid)
            self._apply_after_process(client, cfg, uid)
            return 0

        attachments = extract_attachments(
            msg,
            cfg["ext"],
            cfg["max_size_mb"] * MEGA_BYTES,
            cfg["max_per_message"],
        )
        meta = parse_message_meta(msg)
        added = 0
        for attachment in attachments:
            if self._attachment_duplicate(attachment["sha256"]):
                logging.info("[EMAIL_IMPORT] duplicate attachment skipped: %s", attachment["name"])
                continue
            if self._queue_full(cfg):
                logging.warning("[EMAIL_IMPORT] pending queue full, skip attachment: %s", attachment["name"])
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

        self._apply_after_process(client, cfg, uid)
        return added

    def _attachment_duplicate(self, attachment_hash):
        if not attachment_hash:
            return False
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
        return row is not None

    def _queue_full(self, cfg):
        pending = (
            self.session.query(EmailImportItem.id)
            .filter(EmailImportItem.status == EmailImportItem.STATUS_PENDING)
            .count()
        )
        if pending >= cfg["max_pending"]:
            return True
        rows = (
            self.session.query(EmailImportItem.quarantine_path)
            .filter(EmailImportItem.status.in_(EmailImportItem.ACTIVE_STATUSES))
            .all()
        )
        total = 0
        for (path,) in rows:
            if not path:
                continue
            try:
                if os.path.isfile(path):
                    total += os.path.getsize(path)
            except OSError:
                continue
        return total >= cfg["max_quarantine_mb"] * MEGA_BYTES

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
                return
            if action == "mark_read":
                client.mark_seen(uid)
                return
            # keep: 不动邮件
        except Exception as err:
            logging.warning("[EMAIL_IMPORT] after-process uid=%s failed: %s", uid, err)

    def _record_message_error(self, mailbox, uidvalidity, uid, reason, size=0):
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

        import_id = int(time.time() * 1000)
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
            self._start_import(paths, import_id)
        except Exception as err:
            logging.exception("[EMAIL_IMPORT] start import failed: %s", err)
            self.session.query(EmailImportItem).filter(
                EmailImportItem.import_id == import_id
            ).filter(
                EmailImportItem.status == EmailImportItem.STATUS_IMPORTING
            ).update({
                EmailImportItem.status: EmailImportItem.STATUS_APPROVED,
                EmailImportItem.import_id: 0,
                EmailImportItem.reason: "import_start_failed",
                EmailImportItem.updated_at: datetime.datetime.now(),
            }, synchronize_session=False)
            self.session.commit()
            return
        logging.info("[EMAIL_IMPORT] import started id=%s files=%d", import_id, len(paths))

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
        return ScanService.is_importing() or ScanService.is_bulk_deleting()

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

    def _start_import(self, paths, import_id):
        from webserver.services.scan_service import ImportOptions, ScanService
        options = ImportOptions(
            import_id=import_id,
            sole=as_bool(CONF.get("EMAIL_IMPORT_SOLE", False), False),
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
        if self._scan_is_busy():
            return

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
                    item.status = EmailImportItem.STATUS_ERROR
                    item.reason = "no_scanfile"
                    item.updated_at = now
                    continue
                if self._apply_scan_result(item, scan_row, now, delete_paths):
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
        known = set()
        for (path,) in self.session.query(EmailImportItem.quarantine_path).all():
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
        except Exception as err:
            logging.warning("[EMAIL_IMPORT] notify admins failed: %s", err)

    def _notify_queue_full(self):
        if not as_bool(CONF.get("EMAIL_IMPORT_NOTIFY_ADMIN", True), True):
            return
        now = time.time()
        if now - EmailImportService._queue_full_notified_at < 1800:
            return
        EmailImportService._queue_full_notified_at = now
        self._notify_admins(_("邮箱收书：待审队列已满，请及时处理或调大上限"))
