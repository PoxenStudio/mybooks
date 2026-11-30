#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import os
import shutil
import tempfile
import time
import unittest
from email.message import EmailMessage
from unittest import mock

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

from webserver import models
from webserver.models import EmailImportItem, EmailImportState, ScanFile
from webserver.services import email_import as service_module
from webserver.services.email_import import EmailImportService, ImapClient

CONF = service_module.CONF

_MISSING = object()

HAS_SCAN_SERVICE = False
if os.name == "posix":
    try:
        from webserver.services.scan_service import ImportOptions  # noqa: F401
        HAS_SCAN_SERVICE = True
    except Exception:
        HAS_SCAN_SERVICE = False


class FakeImap(object):

    def __init__(self, messages=None, uidvalidity=100):
        self.messages = dict(messages or {})
        self.uidvalidity = uidvalidity
        self.seen = []
        self.mark_seen_attempts = []
        self.moved = []
        self.fail_fetch = set()
        self.search_calls = []
        self.size_overrides = {}
        self.fetched = []
        self.fail_mark_seen = False
        self.fail_move = False
        self.fail_size = False

    def select(self, folder):
        return self.uidvalidity

    def search_uids(self, last_uid, limit):
        self.search_calls.append(last_uid)
        matched = [uid for uid in sorted(self.messages) if uid > last_uid]
        return matched[:limit]

    def fetch_size(self, uid):
        if self.fail_size:
            raise service_module.EmailImportFetchError("size NO")
        if uid in self.size_overrides:
            return self.size_overrides[uid]
        return len(self.messages.get(uid, b""))

    def fetch_message(self, uid):
        self.fetched.append(uid)
        if uid in self.fail_fetch:
            raise RuntimeError("boom")
        return self.messages[uid]

    def mark_seen(self, uid):
        self.mark_seen_attempts.append(uid)
        if self.fail_mark_seen:
            raise RuntimeError("mark seen failed")
        self.seen.append(uid)

    def move(self, uid, folder):
        self.moved.append((uid, folder))
        return not self.fail_move

    def logout(self):
        pass


def make_raw(attachments, subject="测试邮件", message_id="<m1@example.com>"):
    msg = EmailMessage()
    msg["From"] = "sender@example.com"
    msg["To"] = "books@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Mon, 01 Jan 2024 10:00:00 +0800"
    msg["Message-ID"] = message_id
    msg.set_content("hello")
    for name, data in attachments:
        msg.add_attachment(
            data,
            maintype="application",
            subtype="octet-stream",
            filename=name,
        )
    return msg.as_bytes()


class EmailImportServiceTest(unittest.TestCase):

    def setUp(self):
        # StaticPool + check_same_thread=False：真实 do_import 的 Phase2 worker 在
        # 另起线程里写同一个内存库。
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(self.engine)
        self.session = scoped_session(sessionmaker(bind=self.engine))
        self._orig_base_session = models.Base.__dict__.get("_session")
        self._orig_mixin_session = models.SQLAlchemyMixin.__dict__.get("_session")
        models.bind_session(self.session)

        self.svc = EmailImportService()
        self.svc.session = self.session
        self._reset_service_state()

        self.tmpdir = tempfile.mkdtemp(prefix="email-import-test-")
        self.scan_dir = tempfile.mkdtemp(prefix="email-import-scan-")
        self.outside_dir = tempfile.mkdtemp(prefix="email-import-outside-")
        self.data_dir = tempfile.mkdtemp(prefix="email-import-data-")
        conf_keys = [
            key for key in CONF.keys() if key.startswith("EMAIL_IMPORT_")
        ]
        conf_keys.extend([
            "ENABLE_EMAIL_IMPORT", "scan_upload_path", "upload_path",
            "smtp_username", "smtp_password", "smtp_server", "ADMIN_ID",
        ])
        self.original_conf = {}
        for key in conf_keys:
            self.original_conf[key] = (key in CONF, CONF.get(key))

        CONF["scan_upload_path"] = self.scan_dir
        CONF["upload_path"] = os.path.join(self.data_dir, "upload")
        CONF["EMAIL_IMPORT_IMAP_SERVER"] = "imap.example.com"
        CONF["EMAIL_IMPORT_EXT_WHITELIST"] = ["epub"]
        CONF["EMAIL_IMPORT_MAX_PENDING_ITEMS"] = 200
        CONF["EMAIL_IMPORT_MAX_QUARANTINE_MB"] = 2048
        CONF["EMAIL_IMPORT_AFTER_PROCESS"] = "mark_read"
        CONF["EMAIL_IMPORT_RETENTION_DAYS"] = 7
        CONF["ADMIN_ID"] = 1
        CONF["smtp_username"] = "sender@example.com"
        CONF["smtp_password"] = "secret"
        CONF["smtp_server"] = "smtp.example.com"

    def _reset_service_state(self):
        EmailImportService._last_attempt_at = 0.0
        EmailImportService._last_poll_at = 0.0
        EmailImportService._last_error = ""
        EmailImportService._last_cycle = {}
        EmailImportService._next_poll_at = 0.0
        EmailImportService._poll_failures = 0
        EmailImportService._fail_counts = {}
        EmailImportService._last_cleanup_at = 0.0
        EmailImportService._queue_full_notified_at = 0.0
        EmailImportService._unnotified_pending = 0
        EmailImportService._capacity_blocked = {}
        EmailImportService._force_poll = False
        EmailImportService._wake_event.clear()

    def tearDown(self):
        for key, (existed, value) in self.original_conf.items():
            if existed:
                CONF[key] = value
            else:
                CONF.pop(key, None)
        self.session.remove()
        if self._orig_base_session is None:
            try:
                del models.Base._session
            except AttributeError:
                pass
            try:
                del models.SQLAlchemyMixin._session
            except AttributeError:
                pass
        else:
            models.Base._session = self._orig_base_session
            models.SQLAlchemyMixin._session = self._orig_mixin_session
        self._reset_service_state()
        self.svc.session = None
        for attr in (
            "_start_import", "_scan_is_busy", "_reconcile_imports",
            "_process_approved", "_cleanup_expired", "_poll_once",
            "_build_client", "_poll_with_client",
        ):
            self.svc.__dict__.pop(attr, None)
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        shutil.rmtree(self.scan_dir, ignore_errors=True)
        shutil.rmtree(self.outside_dir, ignore_errors=True)
        shutil.rmtree(self.data_dir, ignore_errors=True)

    def _poll(self, fake):
        return self.svc._poll_with_client(fake, self.svc._config())

    def _items(self):
        self.session.expire_all()
        return self.session.query(EmailImportItem).order_by(EmailImportItem.id).all()

    def test_quarantine_root_is_fixed_under_data_dir(self):
        expected = os.path.realpath(os.path.join(self.data_dir, "inbox"))
        self.assertEqual(expected, service_module.quarantine_root())
        # 旧的自定义路径键必须被忽略，不能把文件写到任意位置。
        CONF["EMAIL_IMPORT_QUARANTINE_PATH"] = os.path.join(self.scan_dir, "bad-quarantine")
        try:
            self.assertEqual(expected, service_module.quarantine_root())
        finally:
            CONF.pop("EMAIL_IMPORT_QUARANTINE_PATH", None)

    def test_config_uses_smtp_account_and_fixed_security_defaults(self):
        CONF["EMAIL_IMPORT_IMAP_SERVER"] = "imap.example.com"
        cfg = self.svc._config()
        self.assertEqual(cfg["username"], "sender@example.com")
        self.assertEqual(cfg["password"], "secret")
        self.assertEqual(cfg["max_size_mb"], 100)
        self.assertEqual(cfg["max_per_message"], 50)
        self.assertEqual(cfg["max_per_cycle"], 20)
        self.assertEqual(cfg["max_pending"], 200)
        self.assertTrue(cfg["ssl"])
        self.assertFalse(cfg["starttls"])

    def test_config_imap_tls_uses_starttls_and_server_port(self):
        CONF["EMAIL_IMPORT_IMAP_SERVER"] = "imap.example.com:143"
        CONF["EMAIL_IMPORT_IMAP_SECURITY"] = "TLS"
        cfg = self.svc._config()
        self.assertEqual((cfg["host"], cfg["port"]), ("imap.example.com", 143))
        self.assertFalse(cfg["ssl"])
        self.assertTrue(cfg["starttls"])

    def test_config_does_not_fall_back_to_smtp_host(self):
        CONF["EMAIL_IMPORT_IMAP_SERVER"] = ""
        CONF["smtp_server"] = "smtp.example.com"
        self.assertEqual(self.svc._config()["host"], "")

    def test_migrate_legacy_quarantine_moves_files_and_paths(self):
        legacy = os.path.join(self.data_dir, "legacy-quarantine")
        item_dir = os.path.join(legacy, "abc")
        os.makedirs(item_dir)
        path = os.path.join(item_dir, "book.epub")
        with open(path, "wb") as stream:
            stream.write(b"book")
        item = EmailImportItem("legacy", 1, 100, "hash-legacy")
        item.quarantine_path = path
        self.session.add(item)
        self.session.commit()

        CONF["EMAIL_IMPORT_QUARANTINE_PATH"] = legacy
        try:
            self.svc._migrate_legacy_quarantine()
        finally:
            CONF.pop("EMAIL_IMPORT_QUARANTINE_PATH", None)

        self.session.expire_all()
        expected = os.path.join(service_module.quarantine_root(), "abc", "book.epub")
        self.assertEqual(item.quarantine_path, expected)
        self.assertTrue(os.path.isfile(expected))
        self.assertFalse(os.path.exists(legacy))

        # 幂等：再次调用不能把路径改坏。
        self.svc._migrate_legacy_quarantine()
        self.session.expire_all()
        self.assertEqual(item.quarantine_path, expected)

    def test_migrate_legacy_finds_default_dir_without_old_config_key(self):
        legacy = os.path.join(self.data_dir, "email_quarantine")
        item_dir = os.path.join(legacy, "abc")
        os.makedirs(item_dir)
        old_path = os.path.join(item_dir, "book.epub")
        with open(old_path, "wb") as stream:
            stream.write(b"book")
        item = EmailImportItem("legacy", 4, 100, "hash-legacy-4")
        item.quarantine_path = old_path
        self.session.add(item)
        self.session.commit()

        CONF.pop("EMAIL_IMPORT_QUARANTINE_PATH", None)
        self.svc._migrate_legacy_quarantine()

        self.session.expire_all()
        expected = os.path.join(service_module.quarantine_root(), "abc", "book.epub")
        self.assertEqual(item.quarantine_path, expected)
        self.assertTrue(os.path.isfile(expected))
        self.assertFalse(os.path.exists(legacy))

    def test_migrate_legacy_repairs_db_when_legacy_dir_already_gone(self):
        target_dir = os.path.join(service_module.quarantine_root(), "abc")
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, "book.epub")
        with open(path, "wb") as stream:
            stream.write(b"book")
        legacy = os.path.join(self.data_dir, "already-moved")
        item = EmailImportItem("legacy", 2, 100, "hash-legacy-2")
        item.quarantine_path = os.path.join(legacy, "abc", "book.epub")
        self.session.add(item)
        self.session.commit()

        CONF["EMAIL_IMPORT_QUARANTINE_PATH"] = legacy
        try:
            self.svc._migrate_legacy_quarantine()
        finally:
            CONF.pop("EMAIL_IMPORT_QUARANTINE_PATH", None)

        self.session.expire_all()
        self.assertEqual(item.quarantine_path, path)

    def test_migrate_legacy_keeps_dir_until_db_commit_succeeds(self):
        legacy = os.path.join(self.data_dir, "retry-legacy")
        item_dir = os.path.join(legacy, "abc")
        os.makedirs(item_dir)
        old_path = os.path.join(item_dir, "book.epub")
        with open(old_path, "wb") as stream:
            stream.write(b"book")
        item = EmailImportItem("legacy", 3, 100, "hash-legacy-3")
        item.quarantine_path = old_path
        self.session.add(item)
        self.session.commit()

        CONF["EMAIL_IMPORT_QUARANTINE_PATH"] = legacy
        try:
            with mock.patch.object(
                self.svc.session, "commit", side_effect=SQLAlchemyError("locked")
            ):
                self.svc._migrate_legacy_quarantine()

            self.session.rollback()
            self.session.expire_all()
            # 文件已搬走，但 DB 没修成功，旧目录必须保留给下次重试。
            new_path = os.path.join(service_module.quarantine_root(), "abc", "book.epub")
            self.assertTrue(os.path.isfile(new_path))
            self.assertTrue(os.path.isdir(legacy))
            self.assertNotEqual(item.quarantine_path, new_path)

            self.svc._migrate_legacy_quarantine()
        finally:
            CONF.pop("EMAIL_IMPORT_QUARANTINE_PATH", None)

        self.session.expire_all()
        self.assertEqual(item.quarantine_path, new_path)
        self.assertFalse(os.path.exists(legacy))

    def test_poll_notifies_pending_even_when_later_uid_raises(self):
        class FakeClient:
            def connect(self):
                pass

            def login(self, _username, _password):
                pass

            def logout(self):
                pass

        def fail_after_adding(_client, _cfg):
            EmailImportService._unnotified_pending = 2
            raise RuntimeError("later uid failed")

        self.svc._build_client = lambda _cfg: FakeClient()
        self.svc._poll_with_client = fail_after_adding
        with mock.patch.object(self.svc, "_notify_admins") as notify:
            with self.assertRaises(RuntimeError):
                self.svc._poll_once()

        notify.assert_called_once()
        self.assertIn("2", notify.call_args[0][0])
        self.assertEqual(EmailImportService._unnotified_pending, 0)

    def test_poll_quarantines_and_records(self):
        fake = FakeImap({1: make_raw([("三体.epub", b"PK-book")])})
        added = self._poll(fake)
        self.assertEqual(added, 1)

        items = self._items()
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.status, EmailImportItem.STATUS_PENDING)
        self.assertEqual(item.format, "epub")
        self.assertEqual(item.attachment_name, "三体.epub")
        self.assertTrue(os.path.isfile(item.quarantine_path))
        self.assertTrue(
            service_module.is_within_dir(
                service_module.quarantine_root(), item.quarantine_path
            )
        )
        self.assertEqual(fake.seen, [1])

        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)
        self.assertEqual(state.uidvalidity, 100)

    def test_attachment_saved_as_part_outside_scan_path(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        self._poll(fake)
        item = self._items()[0]
        self.assertTrue(item.quarantine_path.endswith(".part"))
        self.assertFalse(
            service_module.is_within_dir(
                CONF["scan_upload_path"], item.quarantine_path
            )
        )
        self.assertTrue(
            service_module.is_within_dir(
                service_module.quarantine_root(), item.quarantine_path
            )
        )

    @unittest.skipUnless(os.name == "posix", "POSIX permissions only")
    def test_quarantine_permissions_are_private(self):
        self._poll(FakeImap({1: make_raw([("a.epub", b"book")])}))
        item = self._items()[0]
        self.assertEqual(os.stat(item.quarantine_path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(item.quarantine_path)).st_mode & 0o777, 0o700)

    def test_duplicate_hash_is_skipped(self):
        raw = make_raw([("a.epub", b"same-book")])
        self._poll(FakeImap({1: raw}))
        fake = FakeImap({2: raw})
        added = self._poll(fake)
        self.assertEqual(added, 0)
        self.assertEqual(len(self._items()), 1)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 2)

    def test_error_hash_allows_resend_with_new_uid(self):
        raw = make_raw([("a.epub", b"same-book")])
        self._poll(FakeImap({1: raw}, uidvalidity=100))
        item = self._items()[0]
        item.status = EmailImportItem.STATUS_ERROR
        self.session.commit()

        added = self._poll(FakeImap({2: raw}, uidvalidity=100))
        self.assertEqual(added, 1)
        self.assertEqual(len(self._items()), 2)
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 2)

    def test_invalid_hash_allows_resend_with_new_uid(self):
        raw = make_raw([("a.epub", b"same-book")])
        self._poll(FakeImap({1: raw}, uidvalidity=100))
        item = self._items()[0]
        item.status = EmailImportItem.STATUS_INVALID
        self.session.commit()

        added = self._poll(FakeImap({2: raw}, uidvalidity=100))
        self.assertEqual(added, 1)
        self.assertEqual(len(self._items()), 2)
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 2)

    def test_error_hash_blocks_same_uid_retry(self):
        raw = make_raw([("a.epub", b"same-book")])
        self._poll(FakeImap({1: raw}, uidvalidity=100))
        item = self._items()[0]
        item.status = EmailImportItem.STATUS_ERROR
        state = self.session.query(EmailImportState).one()
        state.last_uid = 0
        self.session.commit()

        added = self._poll(FakeImap({1: raw}, uidvalidity=100))
        self.assertEqual(added, 0)
        self.assertEqual(len(self._items()), 1)
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 1)

    def test_rejected_and_expired_hashes_stay_deduped(self):
        raw = make_raw([("a.epub", b"same-book")])
        self._poll(FakeImap({1: raw}, uidvalidity=100))
        item = self._items()[0]
        for status in (
            EmailImportItem.STATUS_REJECTED,
            EmailImportItem.STATUS_EXPIRED,
        ):
            item.status = status
            self.session.commit()
            fake = FakeImap({2: raw}, uidvalidity=100)
            added = self._poll(fake)
            self.assertEqual(added, 0)
            self.assertEqual(len(self._items()), 1)

    def test_oversized_message_records_zero_size_error(self):
        CONF["EMAIL_IMPORT_MAX_SIZE_MB"] = 1
        CONF["EMAIL_IMPORT_MAX_PER_MESSAGE"] = 1
        fake = FakeImap({1: make_raw([("a.epub", b"tiny")])})
        fake.size_overrides[1] = 10 * 1024 * 1024
        added = self._poll(fake)

        self.assertEqual(added, 0)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, EmailImportItem.STATUS_ERROR)
        self.assertIn("message_too_large", items[0].reason)
        # message 级错误没有隔离文件，size 不能计入容量/展示。
        self.assertEqual(items[0].size, 0)
        self.assertEqual(fake.seen, [1])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

    def test_unknown_message_size_is_rejected_without_fetch(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        fake.size_overrides[1] = 0
        added = self._poll(fake)

        self.assertEqual(added, 0)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, EmailImportItem.STATUS_ERROR)
        self.assertIn("message_size_unknown", items[0].reason)
        self.assertEqual(items[0].size, 0)
        self.assertEqual(items[0].attachment_hash, "")
        self.assertEqual(fake.fetched, [])
        self.assertEqual(fake.seen, [1])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

    def test_attachment_larger_than_quarantine_is_skipped(self):
        CONF["EMAIL_IMPORT_MAX_QUARANTINE_MB"] = 1
        fake = FakeImap({1: make_raw([("big.epub", b"x" * (2 * 1024 * 1024))])})
        self.assertEqual(self._poll(fake), 0)

        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, EmailImportItem.STATUS_ERROR)
        self.assertIn("attachment_too_large_for_quarantine", items[0].reason)
        self.assertEqual(fake.seen, [1])
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 1)

    def test_queue_full_counts_incoming_attachment_bytes(self):
        CONF["EMAIL_IMPORT_MAX_QUARANTINE_MB"] = 1
        item = self._make_pending_item(content=b"x" * (700 * 1024), name="held.epub")
        self.assertTrue(
            self.svc._queue_full(
                self.svc._config(), extra_bytes=int(item.size or 700 * 1024)
            )
        )

    def test_incoming_attachment_counts_against_quarantine_limit(self):
        CONF["EMAIL_IMPORT_MAX_QUARANTINE_MB"] = 1
        big = b"x" * (700 * 1024)
        fake_one = FakeImap({1: make_raw([("a.epub", big)])})
        self.assertEqual(self._poll(fake_one), 1)

        fake_two = FakeImap({2: make_raw([("b.epub", b"y" * (700 * 1024))])})
        self.assertEqual(self._poll(fake_two), 0)
        self.assertEqual(len(self._items()), 1)
        self.assertEqual(fake_two.fetched, [2])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

        # 终态行删除失败时文件仍要占容量，不能立刻放行第二封。
        first = self._items()[0]
        first.status = EmailImportItem.STATUS_REJECTED
        self.session.commit()
        self.assertEqual(self._poll(fake_two), 0)
        self.assertEqual(len(self._items()), 1)
        # pending 数量释放会重试一次，但字节仍满会再次被挡。
        self.assertEqual(fake_two.fetched, [2, 2])

        # 真正删掉文件后容量恢复，第二封继续落库。
        os.remove(first.quarantine_path)
        self.assertEqual(self._poll(fake_two), 1)
        self.assertEqual(fake_two.fetched, [2, 2, 2])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 2)
        self.assertEqual(len(self._items()), 2)

    def test_oversized_attachment_records_message_error(self):
        """合法后缀但超过单附件上限：即使邮件被标已读，也要留下可见记录。"""
        CONF["EMAIL_IMPORT_MAX_SIZE_MB"] = 1
        fake = FakeImap({1: make_raw([("big.epub", b"x" * (2 * 1024 * 1024))])})
        self.assertEqual(self._poll(fake), 0)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, EmailImportItem.STATUS_ERROR)
        self.assertTrue(items[0].reason.startswith("attachments_skipped"))
        # 错误行带上发件人/主题，管理员能定位是哪封信。
        self.assertEqual(items[0].sender, "sender@example.com")
        self.assertEqual(items[0].subject, "测试邮件")
        self.assertEqual(fake.seen, [1])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

    def test_attachment_count_limit_records_message_error(self):
        CONF["EMAIL_IMPORT_MAX_PER_MESSAGE"] = 1
        fake = FakeImap({1: make_raw([("a.epub", b"a"), ("b.epub", b"b")])})
        self.assertEqual(self._poll(fake), 1)
        items = self._items()
        self.assertEqual(len(items), 2)
        statuses = sorted(item.status for item in items)
        self.assertEqual(statuses, [EmailImportItem.STATUS_ERROR, EmailImportItem.STATUS_PENDING])
        error_row = next(item for item in items if item.status == EmailImportItem.STATUS_ERROR)
        self.assertTrue(error_row.reason.startswith("attachments_skipped"))

    def test_quarantine_quota_skip_reason_wins_over_skipped(self):
        """整封因隔离区配额被丢时，reason 不能退化成「部分附件被跳过」。"""
        CONF["EMAIL_IMPORT_MAX_QUARANTINE_MB"] = 1
        fake = FakeImap({1: make_raw([("big.epub", b"x" * (2 * 1024 * 1024))])})
        self.assertEqual(self._poll(fake), 0)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].reason, "attachment_too_large_for_quarantine")

    def test_fetch_error_is_transient_and_not_counted_as_parse_failure(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        fake.fail_fetch.add(1)
        for _ in range(3):
            with self.assertRaises(RuntimeError):
                self._poll(fake)
        self.assertEqual(self._items(), [])
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 0)
        self.assertEqual(EmailImportService._fail_counts, {})

    def test_fetch_size_failure_is_skipped_after_three_attempts(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        fake.fail_size = True
        for _ in range(2):
            with self.assertRaises(service_module.EmailImportFetchError):
                self._poll(fake)
            self.assertEqual(self.session.query(EmailImportState).one().last_uid, 0)
        self.assertEqual(self._poll(fake), 0)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, EmailImportItem.STATUS_ERROR)
        self.assertIn("fetch_failed", items[0].reason)
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 1)
        self.assertEqual(fake.seen, [])

    def test_transient_storage_error_does_not_advance_cursor(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        with mock.patch.object(
            self.svc, "_save_attachment", side_effect=OSError("disk full")
        ):
            with self.assertRaises(OSError):
                self._poll(fake)

        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 0)
        self.assertEqual(fake.seen, [])

        self.assertEqual(self._poll(fake), 1)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)
        self.assertEqual(len(self._items()), 1)

    def test_database_error_does_not_advance_cursor(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        self._poll(fake)
        item = self._items()[0]
        os.remove(item.quarantine_path)
        self.session.query(EmailImportItem).delete()
        self.session.commit()
        state = self.session.query(EmailImportState).one()
        state.last_uid = 0
        self.session.commit()

        with mock.patch.object(
            self.svc.session, "commit", side_effect=SQLAlchemyError("db down")
        ):
            with self.assertRaises(SQLAlchemyError):
                self._poll(fake)

        self.session.expire_all()
        self.assertEqual(len(self._items()), 0)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 0)

    def test_state_commit_failure_keeps_attachment_and_replays_safely(self):
        mailbox = "imap.example.com:993/sender@example.com/INBOX"
        state = EmailImportState(mailbox, 100)
        self.session.add(state)
        self.session.commit()

        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        real_commit = self.svc.session.commit
        calls = {"n": 0}

        def flaky_commit():
            calls["n"] += 1
            if calls["n"] >= 2:
                raise SQLAlchemyError("cursor commit failed")
            return real_commit()

        with mock.patch.object(self.svc.session, "commit", side_effect=flaky_commit):
            with self.assertRaises(SQLAlchemyError):
                self._poll(fake)

        self.session.rollback()
        self.session.expire_all()
        self.assertEqual(len(self._items()), 1)
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 0)

        self.assertEqual(self._poll(fake), 0)
        self.assertEqual(len(self._items()), 1)
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 1)

    def test_after_process_failure_retries_before_advancing(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        fake.fail_mark_seen = True
        self.assertEqual(self._poll(fake), 1)
        self.assertEqual(self._poll(fake), 0)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 0)

        self.assertEqual(self._poll(fake), 0)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)
        self.assertEqual(len(self._items()), 1)
        self.assertEqual(fake.seen, [])
        self.assertEqual(fake.mark_seen_attempts, [1, 1, 1])

    def test_unsupported_extension_is_ignored(self):
        fake = FakeImap({1: make_raw([("tool.exe", b"MZ")])})
        added = self._poll(fake)
        self.assertEqual(added, 0)
        self.assertEqual(self._items(), [])
        self.assertEqual(fake.seen, [1])

    def test_dsn_is_skipped(self):
        raw = make_raw([])
        msg = EmailMessage()
        msg["From"] = "mailer-daemon@example.com"
        msg["Subject"] = "Undelivered"
        msg["Auto-Submitted"] = "auto-replied"
        msg.set_content("failed")
        fake = FakeImap({1: msg.as_bytes(), 2: raw})
        self._poll(fake)
        self.assertEqual(self._items(), [])
        self.assertEqual(fake.seen, [1, 2])

    def test_queue_full_blocks_cursor_until_space(self):
        CONF["EMAIL_IMPORT_MAX_PENDING_ITEMS"] = 1
        self._poll(FakeImap({1: make_raw([("a.epub", b"one")])}))
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

        fake = FakeImap({2: make_raw([("b.epub", b"two")])})
        added = self._poll(fake)
        self.assertEqual(added, 0)
        self.assertEqual(fake.seen, [])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

        for item in self._items():
            item.status = EmailImportItem.STATUS_REJECTED
        self.session.commit()
        added = self._poll(fake)
        self.assertEqual(added, 1)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 2)
        self.assertEqual(fake.seen, [2])

    def test_uidvalidity_reset_refetches_from_zero(self):
        self._poll(
            FakeImap({1: make_raw([("a.epub", b"book-a")])}, uidvalidity=100)
        )
        fake = FakeImap({
            1: make_raw([("a.epub", b"book-a")]),
            2: make_raw([("b.epub", b"book-b")]),
        }, uidvalidity=200)
        added = self._poll(fake)
        self.assertEqual(fake.search_calls, [0])
        self.assertEqual(added, 1)
        self.assertEqual(len(self._items()), 2)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.uidvalidity, 200)
        self.assertEqual(state.last_uid, 2)

    def test_parse_failure_becomes_error_row_after_retries(self):
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        with mock.patch.object(
            service_module, "parse_mail_bytes", side_effect=ValueError("bad mime")
        ):
            self.assertEqual(self._poll(fake), 0)
            self.assertEqual(self._items(), [])
            self.assertEqual(
                self.session.query(EmailImportState).one().last_uid, 0
            )
            self.assertEqual(self._poll(fake), 0)
            self.assertEqual(self._items(), [])
            self.assertEqual(
                self.session.query(EmailImportState).one().last_uid, 0
            )
            self.assertEqual(self._poll(fake), 0)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, EmailImportItem.STATUS_ERROR)
        self.assertIn("parse_failed", items[0].reason)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

    def _make_pending_item(self, content=b"book", name="manual.epub"):
        root = service_module.quarantine_root()
        os.makedirs(root, exist_ok=True)
        item_dir = tempfile.mkdtemp(dir=root)
        path = os.path.join(item_dir, name + ".part")
        with open(path, "wb") as stream:
            stream.write(content)
        item = EmailImportItem(
            "imap.example.com:993/u@example.com/INBOX",
            1,
            100,
            "hash-%s" % os.path.basename(item_dir),
        )
        item.attachment_name = name
        item.size = len(content)
        item.format = "epub"
        item.quarantine_path = path
        self.session.add(item)
        self.session.commit()
        return item

    def test_approve_then_reconcile_imported(self):
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_APPROVED
        self.session.commit()

        started = []
        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = lambda paths, import_id, sole: started.append((list(paths), import_id, sole))

        self.svc._process_approved()
        self.session.expire_all()
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0][0], [item.quarantine_path])
        import_id = started[0][1]
        self.assertFalse(started[0][2])
        self.assertGreater(import_id, 0)
        self.assertLess(import_id, 2 ** 31)
        self.assertEqual(item.status, EmailImportItem.STATUS_IMPORTING)
        self.assertEqual(item.import_id, import_id)
        self.assertFalse(item.quarantine_path.endswith(".part"))
        self.assertTrue(item.quarantine_path.endswith(".epub"))

        scan_row = ScanFile(item.quarantine_path, "hash-1", import_id)
        scan_row.status = ScanFile.IMPORTED
        scan_row.book_id = 42
        self.session.add(scan_row)
        self.session.commit()

        self.svc._reconcile_imports()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_IMPORTED)
        self.assertEqual(item.book_id, 42)
        self.assertFalse(os.path.exists(item.quarantine_path))

    def test_process_approved_imports_one_sole_group_per_cycle(self):
        first = self._make_pending_item(name="public.epub")
        second = self._make_pending_item(name="private.epub")
        first.status = EmailImportItem.STATUS_APPROVED
        second.status = EmailImportItem.STATUS_APPROVED
        first.sole = False
        second.sole = True
        self.session.commit()

        started = []
        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = lambda paths, import_id, sole: started.append(
            (list(paths), sole)
        )

        self.svc._process_approved()
        self.session.expire_all()
        # 按 id 先处理 public 组；private 行保持 approved 等下一轮。
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0][0], [first.quarantine_path])
        self.assertFalse(started[0][1])
        self.assertEqual(first.status, EmailImportItem.STATUS_IMPORTING)
        self.assertEqual(second.status, EmailImportItem.STATUS_APPROVED)

    def test_next_import_id_avoids_existing_and_fits_32bit(self):
        candidate = 1700000000
        row = ScanFile(os.path.join(self.tmpdir, "existing.epub"), "hash", candidate)
        row.status = ScanFile.IMPORTED
        other = EmailImportItem("m", 999, 1, "hash-existing")
        other.import_id = candidate
        self.session.add(row)
        self.session.add(other)
        self.session.commit()

        with mock.patch.object(service_module.time, "time", return_value=candidate):
            generated = self.svc._next_import_id()
        self.assertEqual(generated, candidate + 1)
        self.assertLess(generated, 2 ** 31)

        with mock.patch.object(service_module.time, "time", return_value=2147483648):
            wrapped = self.svc._next_import_id()
        self.assertGreater(wrapped, 0)
        self.assertLess(wrapped, 2 ** 31)

    def test_process_approved_adopts_existing_scan_result(self):
        item = self._make_pending_item()
        final_path = item.quarantine_path[:-len(".part")] + ".epub"
        scan_row = ScanFile(final_path, "hash-existing", 999)
        scan_row.status = ScanFile.IMPORTED
        scan_row.book_id = 55
        self.session.add(scan_row)
        item.status = EmailImportItem.STATUS_APPROVED
        self.session.commit()

        started = []
        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = lambda paths, import_id, sole: started.append(paths)
        self.svc._process_approved()
        self.session.expire_all()
        self.assertEqual(started, [])
        self.assertEqual(item.status, EmailImportItem.STATUS_IMPORTED)
        self.assertEqual(item.book_id, 55)
        self.assertFalse(os.path.exists(final_path))

    def test_reconcile_retry_exhausted(self):
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_IMPORTING
        item.import_id = 12345
        item.attempts = 5
        item.updated_at = datetime.datetime.now() - datetime.timedelta(seconds=200)
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._reconcile_imports()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)
        self.assertEqual(item.reason, "import_retry_exhausted")

    def test_book_id_missing_keeps_file(self):
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_IMPORTING
        item.import_id = 12345
        self.session.commit()
        scan_row = ScanFile(item.quarantine_path, "hash-1", 12345)
        scan_row.status = ScanFile.IMPORTED
        scan_row.book_id = 0
        self.session.add(scan_row)
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._reconcile_imports()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)
        self.assertEqual(item.reason, "book_id_missing")
        self.assertTrue(os.path.exists(item.quarantine_path))

    def test_byte_capacity_uses_actual_file_size(self):
        CONF["EMAIL_IMPORT_MAX_QUARANTINE_MB"] = 1
        item = self._make_pending_item(content=b"x" * (2 * 1024 * 1024))
        self.session.commit()
        fake = FakeImap({1: make_raw([("b.epub", b"small")])})
        added = self._poll(fake)
        self.assertEqual(added, 0)
        self.assertEqual(fake.seen, [])
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 0)

        os.remove(item.quarantine_path)
        added = self._poll(fake)
        self.assertEqual(added, 1)
        state = self.session.query(EmailImportState).one()
        self.assertEqual(state.last_uid, 1)

    def test_quarantine_usage_counts_unreferenced_files(self):
        """容量按目录实际占用算：没有 DB 引用的残留文件也要占额度。"""
        root = service_module.quarantine_root()
        os.makedirs(root, exist_ok=True)
        stray_dir = tempfile.mkdtemp(dir=root)
        stray = os.path.join(stray_dir, "stray.bin")
        with open(stray, "wb") as stream:
            stream.write(b"x" * 1024)
        self.assertEqual(self.svc._quarantine_usage(), 1024)

    def test_cleanup_orphans_keeps_referenced_files(self):
        referenced = self._make_pending_item(name="referenced.epub")
        orphan_dir = tempfile.mkdtemp(dir=service_module.quarantine_root())
        orphan = os.path.join(orphan_dir, "orphan.part")
        with open(orphan, "wb") as stream:
            stream.write(b"orphan")
        old = time.time() - 2 * 24 * 3600
        os.utime(orphan, (old, old))
        os.utime(referenced.quarantine_path, (old, old))

        self.svc._cleanup_orphans()
        self.assertFalse(os.path.exists(orphan))
        self.assertTrue(os.path.exists(referenced.quarantine_path))

    def test_cleanup_orphans_retries_terminal_files(self):
        rejected = self._make_pending_item(name="rejected.epub")
        rejected.status = EmailImportItem.STATUS_REJECTED
        self.session.commit()
        old = time.time() - 2 * 24 * 3600
        os.utime(rejected.quarantine_path, (old, old))

        self.svc._cleanup_orphans()
        self.assertFalse(os.path.exists(rejected.quarantine_path))

    def test_cleanup_orphans_status_matrix(self):
        old = time.time() - 2 * 24 * 3600
        active_paths = []
        for status in EmailImportItem.ACTIVE_STATUSES:
            item = self._make_pending_item(name="active-%s.epub" % status)
            item.status = status
            self.session.commit()
            os.utime(item.quarantine_path, (old, old))
            active_paths.append(item.quarantine_path)
        terminal_paths = []
        for status in (
            EmailImportItem.STATUS_IMPORTED,
            EmailImportItem.STATUS_EXIST,
            EmailImportItem.STATUS_REJECTED,
            EmailImportItem.STATUS_EXPIRED,
        ):
            item = self._make_pending_item(name="terminal-%s.epub" % status)
            item.status = status
            self.session.commit()
            os.utime(item.quarantine_path, (old, old))
            terminal_paths.append(item.quarantine_path)

        young_dir = tempfile.mkdtemp(dir=service_module.quarantine_root())
        young = os.path.join(young_dir, "young.part")
        with open(young, "wb") as stream:
            stream.write(b"young")

        self.svc._cleanup_orphans()
        for path in active_paths:
            self.assertTrue(os.path.exists(path), path)
        for path in terminal_paths:
            self.assertFalse(os.path.exists(path), path)
        self.assertTrue(os.path.exists(young))

    def test_reconcile_reverts_when_import_not_started(self):
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_IMPORTING
        item.import_id = 12345
        item.updated_at = datetime.datetime.now() - datetime.timedelta(seconds=200)
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._reconcile_imports()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_APPROVED)
        self.assertEqual(item.import_id, 0)

    def test_reconcile_keeps_recent_importing(self):
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_IMPORTING
        item.import_id = 12345
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._reconcile_imports()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_IMPORTING)

    def test_cleanup_expired_deletes_file(self):
        item = self._make_pending_item()
        item.updated_at = datetime.datetime.now() - datetime.timedelta(days=8)
        self.session.commit()
        path = item.quarantine_path
        self.assertTrue(os.path.isfile(path))

        self.svc._cleanup_expired()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_EXPIRED)
        self.assertFalse(os.path.exists(path))

    def test_delete_quarantine_file_rejects_outside_path(self):
        outside = os.path.join(tempfile.gettempdir(), "outside-email-import.epub")
        with open(outside, "wb") as stream:
            stream.write(b"x")
        try:
            self.assertFalse(EmailImportService.delete_quarantine_file(outside))
            self.assertTrue(os.path.isfile(outside))
        finally:
            os.remove(outside)

    def test_move_failure_falls_back_to_mark_seen(self):
        CONF["EMAIL_IMPORT_AFTER_PROCESS"] = "move"
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        fake.fail_move = True
        self.assertEqual(self._poll(fake), 1)
        self.assertEqual(fake.moved[0][0], 1)
        self.assertEqual(fake.seen, [1])
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 1)

    def test_keep_strategy_does_not_touch_mail(self):
        CONF["EMAIL_IMPORT_AFTER_PROCESS"] = "keep"
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        self.assertEqual(self._poll(fake), 1)
        self.assertEqual(fake.seen, [])
        self.assertEqual(fake.moved, [])
        self.assertEqual(self.session.query(EmailImportState).one().last_uid, 1)

    def test_move_strategy_moves_message(self):
        CONF["EMAIL_IMPORT_AFTER_PROCESS"] = "move"
        fake = FakeImap({1: make_raw([("a.epub", b"book")])})
        self._poll(fake)
        self.assertEqual(fake.moved, [(1, "MyBooks-Processed")])
        self.assertEqual(fake.seen, [])

    def test_process_approved_ignores_pending(self):
        item = self._make_pending_item()
        started = []
        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = lambda paths, import_id, sole: started.append(paths)
        self.svc._process_approved()
        self.assertEqual(started, [])
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_PENDING)

    def test_tick_force_poll_overrides_backoff(self):
        calls = []
        self.svc._reconcile_imports = lambda: None
        self.svc._process_approved = lambda: None
        self.svc._cleanup_expired = lambda: None
        self.svc._poll_once = lambda: calls.append(1)
        CONF["ENABLE_EMAIL_IMPORT"] = True
        EmailImportService._next_poll_at = time.time() + 3600

        self.svc._tick()
        self.assertEqual(calls, [])

        EmailImportService.wake(force_poll=True)
        self.svc._tick()
        self.assertEqual(calls, [1])

    def test_approved_outside_quarantine_not_imported(self):
        outside = os.path.join(self.outside_dir, "evil.epub")
        with open(outside, "wb") as stream:
            stream.write(b"evil")
        item = EmailImportItem("u@example.com/INBOX", 2, 100, "outside-hash")
        item.status = EmailImportItem.STATUS_APPROVED
        item.quarantine_path = outside
        self.session.add(item)
        self.session.commit()

        started = []
        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = lambda paths, import_id, sole: started.append(paths)
        for _ in range(20):
            self.svc._process_approved()
        self.session.expire_all()
        self.assertEqual(started, [])
        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)
        self.assertEqual(item.reason, "file_missing")
        self.assertTrue(os.path.isfile(outside))

    def test_approved_missing_file_not_imported(self):
        item = self._make_pending_item()
        os.remove(item.quarantine_path)
        item.status = EmailImportItem.STATUS_APPROVED
        self.session.commit()

        started = []
        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = lambda paths, import_id, sole: started.append(paths)
        for _ in range(20):
            self.svc._process_approved()
        self.session.expire_all()
        self.assertEqual(started, [])
        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)
        self.assertEqual(item.reason, "file_missing")

    def test_reconcile_maps_exist_and_invalid(self):
        item_exist = self._make_pending_item(name="exist.epub")
        item_invalid = self._make_pending_item(name="invalid.epub")
        import_id = 777
        for item in (item_exist, item_invalid):
            item.status = EmailImportItem.STATUS_IMPORTING
            item.import_id = import_id
        self.session.commit()

        row_exist = ScanFile(item_exist.quarantine_path, "h1", import_id)
        row_exist.status = ScanFile.EXIST
        row_exist.book_id = 9
        row_invalid = ScanFile(item_invalid.quarantine_path, "h2", import_id)
        row_invalid.status = ScanFile.INVALID
        self.session.add(row_exist)
        self.session.add(row_invalid)
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._reconcile_imports()
        self.session.expire_all()
        self.assertEqual(item_exist.status, EmailImportItem.STATUS_EXIST)
        self.assertEqual(item_exist.book_id, 9)
        self.assertFalse(os.path.exists(item_exist.quarantine_path))
        self.assertEqual(item_invalid.status, EmailImportItem.STATUS_INVALID)
        self.assertTrue(os.path.exists(item_invalid.quarantine_path))

    def test_reconcile_reports_no_scanfile_for_other_paths(self):
        item = self._make_pending_item(name="no-scanfile.epub")
        item.status = EmailImportItem.STATUS_IMPORTING
        item.import_id = 777
        item.updated_at = datetime.datetime.now() - datetime.timedelta(minutes=10)
        other = ScanFile(os.path.join(self.tmpdir, "other.epub"), "hash-other", 777)
        other.status = ScanFile.IMPORTED
        other.book_id = 5
        self.session.add(other)
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._reconcile_imports()
        self.session.expire_all()

        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)
        self.assertEqual(item.reason, "no_scanfile")
        self.assertTrue(os.path.exists(item.quarantine_path))

    def test_cleanup_expired_skips_terminal_statuses(self):
        statuses = (
            EmailImportItem.STATUS_IMPORTED,
            EmailImportItem.STATUS_EXIST,
            EmailImportItem.STATUS_REJECTED,
            EmailImportItem.STATUS_EXPIRED,
        )
        old = datetime.datetime.now() - datetime.timedelta(days=8)
        for status in statuses:
            item = self._make_pending_item(name=status + ".epub")
            item.status = status
            item.updated_at = old
        self.session.commit()

        self.svc._cleanup_expired()
        self.session.expire_all()
        for item in self._items():
            self.assertIn(item.status, statuses)

    @unittest.skipUnless(HAS_SCAN_SERVICE, "scan_service/calibre unavailable")
    def test_scan_service_collects_upload_path_file(self):
        from webserver.services.scan_service import ScanService
        path = os.path.join(self.tmpdir, "outside-scan-root.epub")
        with open(path, "wb") as stream:
            stream.write(b"book")
        scan = ScanService()
        original = scan.__dict__.get("session", _MISSING)
        scan.session = self.session
        try:
            files, _visited, _dirs = scan._collect_files([path], use_snapshot=False)
        finally:
            if original is _MISSING:
                scan.__dict__.pop("session", None)
            else:
                scan.session = original
        self.assertIn(path, files)

    @unittest.skipUnless(HAS_SCAN_SERVICE, "scan_service/calibre unavailable")
    def test_start_import_wires_scan_service(self):
        from webserver.services import scan_service
        with mock.patch.object(scan_service.ScanService, "do_import") as do_import:
            self.svc._start_import(["/tmp/a.epub"], 12345, sole=True)
        self.assertTrue(do_import.called)
        args, _kwargs = do_import.call_args
        self.assertEqual(args[0], ["/tmp/a.epub"])
        self.assertEqual(args[1], 1)
        self.assertEqual(args[2].import_id, 12345)
        self.assertTrue(args[2].sole)

        with mock.patch.object(scan_service.ScanService, "do_import") as do_import:
            self.svc._start_import(["/tmp/b.epub"], 12346, sole=False)
        args, _kwargs = do_import.call_args
        self.assertFalse(args[2].sole)

    def test_import_start_failure_becomes_error_after_attempts(self):
        """导服务起不来时不能永远 approved<->importing 循环。"""
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_APPROVED
        item.attempts = 4  # claim 时再 +1，达到 5 次上限
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = mock.Mock(side_effect=RuntimeError("boom"))
        self.svc._process_approved()

        self.session.expire_all()
        item = self.session.query(EmailImportItem).one()
        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)
        self.assertEqual(item.reason, "import_start_failed")
        self.assertEqual(item.import_id, 0)

    def test_import_start_failure_keeps_retrying_below_attempt_limit(self):
        item = self._make_pending_item()
        item.status = EmailImportItem.STATUS_APPROVED
        item.attempts = 0
        self.session.commit()

        self.svc._scan_is_busy = lambda: False
        self.svc._start_import = mock.Mock(side_effect=RuntimeError("boom"))
        self.svc._process_approved()

        self.session.expire_all()
        item = self.session.query(EmailImportItem).one()
        self.assertEqual(item.status, EmailImportItem.STATUS_APPROVED)
        self.assertEqual(item.reason, "import_start_failed")
        self.assertEqual(item.import_id, 0)

    @unittest.skipUnless(HAS_SCAN_SERVICE, "scan_service/calibre unavailable")
    def test_real_do_import_closes_approval_loop(self):
        """approved → 真 do_import → ScanFile.import_id → 回写 imported → 删隔离文件。

        `_import_one_file` 打桩只替换 calibre 元数据/入库那一步（那部分由
        scan 套件覆盖），Phase1/Phase2、import_id 传递和邮件侧对账都跑真实实现。
        """
        from webserver.services import scan_service
        from webserver.services.async_service import AsyncService
        from webserver.services.scan_service import ScanService

        item = self._make_pending_item(content=b"fake-epub", name="loop.epub")
        item.status = EmailImportItem.STATUS_APPROVED
        self.session.commit()

        scan = ScanService()
        asc = AsyncService()
        original_scoped = asc.scoped_session
        original_db = getattr(asc, "db", None)
        original_import = scan.__dict__.get("_import_one_file")
        scan_state = {
            key: scan.__dict__.get(key, _MISSING)
            for key in ("session", "scoped_session", "db")
        }
        original_bulk_running = ScanService.static_bulk_delete.get("running")
        original_is_importing = ScanService.static_is_importing
        original_import_id = ScanService.static_import_id
        original_import_user_id = ScanService.static_import_user_id
        original_status_cnt = dict(ScanService.static_status_cnt)
        original_invalid_folder = set(ScanService.invalid_folder)
        ScanService.static_is_importing = False
        ScanService.static_bulk_delete["running"] = False

        def fake_import_one_file(row, session, staged_ops=None, opts=None):
            row.status = ScanFile.IMPORTED
            row.book_id = 77
            if staged_ops is None:
                scan.save_or_rollback(row, session)
            else:
                staged_ops.append(("save_row", row))
            return 77, ScanFile.IMPORTED

        scan._import_one_file = fake_import_one_file
        asc.db = mock.MagicMock()
        asc.scoped_session = self.session
        try:
            with mock.patch.object(
                scan_service.AsyncService, "async_mode", lambda self: False
            ), mock.patch.object(
                scan_service, "AutoFillService", mock.MagicMock()
            ), mock.patch.object(
                scan_service, "CatalogExtractService", mock.MagicMock()
            ), mock.patch.object(
                scan_service, "BackgroundService", mock.MagicMock()
            ):
                self.svc._process_approved()
                self.session.rollback()
                self.svc._reconcile_imports()
        finally:
            asc.scoped_session = original_scoped
            asc.db = original_db
            if original_import is None:
                scan.__dict__.pop("_import_one_file", None)
            else:
                scan._import_one_file = original_import
            for key, value in scan_state.items():
                if value is _MISSING:
                    scan.__dict__.pop(key, None)
                else:
                    setattr(scan, key, value)
            ScanService.static_is_importing = original_is_importing
            ScanService.static_import_id = original_import_id
            ScanService.static_import_user_id = original_import_user_id
            ScanService.static_status_cnt.clear()
            ScanService.static_status_cnt.update(original_status_cnt)
            ScanService.invalid_folder.clear()
            ScanService.invalid_folder.update(original_invalid_folder)
            ScanService.static_bulk_delete["running"] = original_bulk_running

        self.session.expire_all()
        rows = self.session.query(ScanFile).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].import_id, item.import_id)
        self.assertEqual(rows[0].status, ScanFile.IMPORTED)
        self.assertEqual(item.status, EmailImportItem.STATUS_IMPORTED)
        self.assertEqual(item.book_id, 77)
        self.assertFalse(os.path.exists(item.quarantine_path))


class FakeImapConn(object):

    def __init__(self, move_raises=False):
        self.calls = []
        self.move_raises = move_raises

    def response(self, key):
        return ("UIDVALIDITY", [b"42"])

    def select(self, folder, readonly=False):
        self.calls.append(("select", folder))
        return ("OK", [b"1"])

    def create(self, folder):
        self.calls.append(("create", folder))
        return ("OK", [])

    def uid(self, command, *args):
        self.calls.append((command, args))
        if command == "search":
            return ("OK", [b"1 5 9"])
        if command == "fetch":
            if args[-1] == "(RFC822.SIZE)":
                return ("OK", [b"5 (RFC822.SIZE 123)"])
            return ("OK", [(b"5 (BODY[] {4}", b"body")])
        if command == "move":
            if self.move_raises:
                import imaplib
                raise imaplib.IMAP4.error("MOVE unsupported")
            return ("OK", [])
        if command in ("copy", "store"):
            return ("OK", [])
        return ("OK", [])

    def logout(self):
        pass


class ImapClientProtocolTest(unittest.TestCase):

    def test_folder_with_spaces_is_quoted(self):
        self.assertEqual(service_module._imap_astring("My Books"), '"My Books"')
        self.assertEqual(service_module._imap_astring("Archive"), "Archive")
        self.assertEqual(service_module._imap_astring('a"b\\c'), '"a\\"b\\\\c"')
        self.assertEqual(service_module._imap_astring("收件箱"), "&ZTZO9nux-")
        self.assertEqual(service_module._imap_astring("A&B"), "A&-B")
        self.assertEqual(
            service_module._imap_astring("&V4NXPpCuTvY-"), "&V4NXPpCuTvY-"
        )
        with self.assertRaises(ValueError):
            service_module._imap_astring("INBOX\r\nA1 DELETE Archive")

    def test_folder_is_quoted_on_wire(self):
        client = ImapClient("imap.example.com", 993, True)
        conn = FakeImapConn()
        client.conn = conn

        client.select("My Books")
        self.assertIn(("select", '"My Books"'), conn.calls)
        client.select("收件箱")
        self.assertIn(("select", "&ZTZO9nux-"), conn.calls)
        self.assertTrue(client.move(5, "My Books"))
        self.assertIn(("create", '"My Books"'), conn.calls)
        self.assertIn(("move", ("5", '"My Books"')), conn.calls)

    def test_peer_address_reads_socket_peer(self):
        client = ImapClient("imap.example.com", 993, True)
        self.assertEqual(client.peer_address(), "")

        class Sock:
            def getpeername(self):
                return ("10.0.0.1", 993)

        client.conn = type("Conn", (), {"sock": Sock()})()
        self.assertEqual(client.peer_address(), "10.0.0.1")

    def test_login_rejects_control_chars_in_username(self):
        client = ImapClient("imap.example.com", 993, True)
        client.conn = FakeImapConn()
        with self.assertRaises(ValueError):
            client.login("user\r\nA1 DELETE Archive", "secret")

    def test_protocol_adapter(self):
        client = ImapClient("imap.example.com", 993, True)
        conn = FakeImapConn()
        client.conn = conn

        self.assertEqual(client._uidvalidity(), 42)
        self.assertEqual(client.search_uids(4, 10), [5, 9])
        self.assertEqual(conn.calls[-1][0], "search")
        self.assertEqual(client.fetch_size(5), 123)
        self.assertEqual(client.fetch_message(5), b"body")
        self.assertTrue(client.move(5, "Archive"))
        self.assertIn(("create", "Archive"), conn.calls)

    def test_move_fallback_to_copy(self):
        client = ImapClient("imap.example.com", 993, True)
        conn = FakeImapConn(move_raises=True)
        client.conn = conn

        self.assertTrue(client.move(5, "Archive"))
        commands = [call[0] for call in conn.calls]
        self.assertIn("copy", commands)
        self.assertIn("store", commands)


class EmailImportSchemaMigrationTest(unittest.TestCase):

    def test_ensure_new_tables_adds_sole_to_existing_table(self):
        engine = create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE email_import_items (id INTEGER PRIMARY KEY)"))
        models.ensure_new_tables(engine)
        with engine.connect() as conn:
            columns = [
                row[1]
                for row in conn.execute(
                    text("PRAGMA table_info(email_import_items)")
                ).fetchall()
            ]
            # 旧行迁移后按旧行为默认公开。
            conn.execute(text("INSERT INTO email_import_items (id) VALUES (1)"))
            sole = conn.execute(
                text("SELECT sole FROM email_import_items WHERE id=1")
            ).scalar()
        self.assertIn("sole", columns)
        self.assertEqual(sole, 0)

        # 幂等：列已存在时再次启动不能报错。
        models.ensure_new_tables(engine)


if __name__ == "__main__":
    unittest.main()
