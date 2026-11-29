#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import models
from webserver.models import EmailImportItem
from webserver.handlers import email_import as handler_module


class FakeHandler(object):

    def __init__(self, login=True, admin=False, body=None, arguments=None):
        self.current_user = object() if login else None
        self.admin_user = object() if admin else None
        self.request = mock.Mock()
        self.request.headers = {"origin": "http://localhost"}
        self.request.body = json.dumps(body or {}).encode("utf-8")
        self.written = None
        self.arguments = dict(arguments or {})
        self.sqlite_session = None

    def set_header(self, *args, **kwargs):
        pass

    def write(self, rsp):
        self.written = rsp

    def finish(self):
        pass

    def get_argument(self, name, default=None):
        return self.arguments.get(name, default)


class FakeImapClient(object):

    def __init__(self, host, port, use_ssl=True, timeout=30):
        self.host = host
        self.port = port
        self.use_ssl = use_ssl

    def connect(self):
        pass

    def login(self, username, password):
        pass

    def select(self, folder):
        return 123

    def logout(self):
        pass


class RecordingImapClient(FakeImapClient):

    instances = []

    def __init__(self, host, port, use_ssl=True, timeout=30):
        FakeImapClient.__init__(self, host, port, use_ssl, timeout)
        self.login_args = None
        RecordingImapClient.instances.append(self)

    def login(self, username, password):
        self.login_args = (username, password)


def run(handler, func):
    asyncio.run(func(handler))
    return handler.written


class EmailImportHandlerPermissionTest(unittest.TestCase):

    def test_list_requires_login(self):
        handler = FakeHandler(login=False)
        rsp = run(handler, handler_module.EmailImportItems.get)
        self.assertEqual(rsp["err"], "user.need_login")

    def test_list_requires_admin(self):
        handler = FakeHandler(login=True, admin=False)
        rsp = run(handler, handler_module.EmailImportItems.get)
        self.assertEqual(rsp["err"], "permission.not_admin")

    def test_approve_requires_admin(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"action": "approve", "ids": [1]},
        )
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "permission.not_admin")

    def test_reject_requires_admin(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"action": "reject", "ids": [1]},
        )
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "permission.not_admin")

    def test_status_requires_admin(self):
        handler = FakeHandler(login=True, admin=False)
        rsp = run(handler, handler_module.EmailImportStatus.get)
        self.assertEqual(rsp["err"], "permission.not_admin")

    def test_check_requires_admin(self):
        handler = FakeHandler(login=True, admin=False)
        rsp = run(handler, handler_module.EmailImportCheck.post)
        self.assertEqual(rsp["err"], "permission.not_admin")

    def test_approve_requires_login(self):
        handler = FakeHandler(
            login=False,
            body={"action": "approve", "ids": [1]},
        )
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "user.need_login")

    def test_reject_requires_login(self):
        handler = FakeHandler(
            login=False,
            body={"action": "reject", "ids": [1]},
        )
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "user.need_login")

    def test_check_disabled(self):
        handler = FakeHandler(login=True, admin=True)
        original = handler_module.CONF.get("ENABLE_EMAIL_IMPORT")
        handler_module.CONF["ENABLE_EMAIL_IMPORT"] = False
        try:
            rsp = run(handler, handler_module.EmailImportCheck.post)
        finally:
            handler_module.CONF["ENABLE_EMAIL_IMPORT"] = original
        self.assertEqual(rsp["err"], "email_import.disabled")

    def test_test_endpoint_allows_normal_login(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={
                "imap_server": "imap.example.com",
                "imap_port": 993,
                "imap_ssl": True,
                "use_smtp_account": False,
                "username": "user@example.com",
                "password": "secret",
                "folder": "INBOX",
            },
        )
        with mock.patch.object(handler_module, "ImapClient", FakeImapClient):
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["uidvalidity"], 123)

    def test_test_endpoint_rejects_new_host_without_credentials(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"imap_server": "attacker.example.com"},
        )
        with mock.patch.object(handler_module, "ImapClient") as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "params.invalid")
        client_cls.assert_not_called()

    def test_test_endpoint_rejects_new_smtp_host_without_credentials(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"smtp_server": "attacker.example.com:465"},
        )
        with mock.patch.object(handler_module, "ImapClient") as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "params.invalid")
        client_cls.assert_not_called()

    def test_test_endpoint_requires_login(self):
        handler = FakeHandler(login=False, body={})
        rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "user.need_login")

    def test_test_endpoint_uses_saved_credentials_only_for_saved_target(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SSL": True,
            "EMAIL_IMPORT_USE_SMTP_ACCOUNT": True,
            "smtp_username": "saved@example.com",
            "smtp_password": "saved-secret",
        }
        handler = FakeHandler(
            login=True,
            admin=False,
            # 同时验证 scheme/端口被清洗后再与已保存目标比对。
            body={"imap_server": "imaps://imap.example.com:993"},
        )
        RecordingImapClient.instances = []
        with mock.patch.dict(handler_module.CONF, saved), mock.patch.object(
            handler_module, "ImapClient", RecordingImapClient
        ):
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "ok")
        client = RecordingImapClient.instances[0]
        self.assertEqual((client.host, client.port, client.use_ssl), ("imap.example.com", 993, True))
        self.assertEqual(client.login_args, ("saved@example.com", "saved-secret"))

    def test_test_endpoint_rejects_saved_host_with_different_port(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SSL": True,
            "EMAIL_IMPORT_USE_SMTP_ACCOUNT": True,
            "smtp_username": "saved@example.com",
            "smtp_password": "saved-secret",
        }
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"imap_server": "imap.example.com", "imap_port": 143},
        )
        with mock.patch.dict(handler_module.CONF, saved), mock.patch.object(
            handler_module, "ImapClient"
        ) as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "params.invalid")
        client_cls.assert_not_called()

    def test_test_endpoint_rejects_saved_host_with_different_ssl(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SSL": True,
            "EMAIL_IMPORT_USE_SMTP_ACCOUNT": True,
            "smtp_username": "saved@example.com",
            "smtp_password": "saved-secret",
        }
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"imap_server": "imap.example.com", "imap_ssl": False},
        )
        with mock.patch.dict(handler_module.CONF, saved), mock.patch.object(
            handler_module, "ImapClient"
        ) as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "params.invalid")
        client_cls.assert_not_called()


class EmailImportHandlerAdminTest(unittest.TestCase):

    def setUp(self):
        self.engine = create_engine("sqlite://")
        models.Base.metadata.create_all(self.engine)
        self.session = scoped_session(sessionmaker(bind=self.engine))
        self.session.add(EmailImportItem("u@example.com/INBOX", 1, 100, "hash-1"))
        self.session.commit()

    def tearDown(self):
        self.session.remove()

    def test_admin_can_list_items(self):
        handler = FakeHandler(login=True, admin=True, arguments={"page": 1, "page_size": 20})
        handler.sqlite_session = self.session
        rsp = run(handler, handler_module.EmailImportItems.get)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["total"], 1)
        self.assertEqual(rsp["items"][0]["status"], EmailImportItem.STATUS_PENDING)
        self.assertEqual(rsp["counts"][EmailImportItem.STATUS_PENDING], 1)

    def test_admin_status_success(self):
        item = self.session.query(EmailImportItem).one()
        item.size = 123
        self.session.commit()
        handler = FakeHandler(login=True, admin=True)
        handler.sqlite_session = self.session
        with mock.patch.dict(handler_module.CONF, {
            "ENABLE_EMAIL_IMPORT": "false",
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_USE_SMTP_ACCOUNT": True,
            "smtp_username": "u@example.com",
            "smtp_password": "secret",
        }):
            rsp = run(handler, handler_module.EmailImportStatus.get)

        self.assertEqual(rsp["err"], "ok")
        # 字符串 "false" 必须按 as_bool 解释，不能 bool("false") == True。
        self.assertFalse(rsp["enabled"])
        self.assertEqual(rsp["counts"][EmailImportItem.STATUS_PENDING], 1)
        self.assertEqual(rsp["quarantine_bytes"], 123)
        self.assertNotIn("password", rsp["config"])

    def test_action_params_are_validated(self):
        item = self.session.query(EmailImportItem).one()
        handler = FakeHandler(login=True, admin=True, body={"action": "nope", "ids": [item.id]})
        handler.sqlite_session = self.session
        self.assertEqual(
            run(handler, handler_module.EmailImportItems.post)["err"],
            "params.invalid",
        )

        handler = FakeHandler(login=True, admin=True, body={"action": "approve", "ids": []})
        handler.sqlite_session = self.session
        self.assertEqual(
            run(handler, handler_module.EmailImportItems.post)["err"],
            "params.invalid",
        )

        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": list(range(1, 102))},
        )
        handler.sqlite_session = self.session
        self.assertEqual(
            run(handler, handler_module.EmailImportItems.post)["err"],
            "params.invalid",
        )

    def test_admin_can_approve(self):
        item = self.session.query(EmailImportItem).one()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake") as wake:
            rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["count"], 1)
        wake.assert_called_once()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_APPROVED)

    def test_admin_can_retry_error(self):
        item = self.session.query(EmailImportItem).one()
        item.status = EmailImportItem.STATUS_ERROR
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake"):
            rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["count"], 1)
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_APPROVED)

    def test_approve_non_pending_count_zero(self):
        item = self.session.query(EmailImportItem).one()
        item.status = EmailImportItem.STATUS_REJECTED
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake"):
            rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "email_import.no_action")
        self.assertEqual(rsp["count"], 0)

    def test_admin_reject_deletes_file(self):
        item = self.session.query(EmailImportItem).one()
        tmpdir = tempfile.mkdtemp(prefix="email-import-handler-")
        original = handler_module.CONF.get("EMAIL_IMPORT_QUARANTINE_PATH")
        handler_module.CONF["EMAIL_IMPORT_QUARANTINE_PATH"] = tmpdir
        try:
            path = os.path.join(tmpdir, "x.epub")
            with open(path, "wb") as stream:
                stream.write(b"x")
            item.quarantine_path = path
            self.session.commit()

            handler = FakeHandler(
                login=True,
                admin=True,
                body={"action": "reject", "ids": [item.id]},
            )
            handler.sqlite_session = self.session
            rsp = run(handler, handler_module.EmailImportItems.post)
            self.assertEqual(rsp["err"], "ok")
            self.assertEqual(rsp["count"], 1)
            self.session.expire_all()
            self.assertEqual(item.status, EmailImportItem.STATUS_REJECTED)
            self.assertFalse(os.path.exists(path))
        finally:
            handler_module.CONF["EMAIL_IMPORT_QUARANTINE_PATH"] = original
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_reject_importing_is_not_allowed(self):
        item = self.session.query(EmailImportItem).one()
        item.status = EmailImportItem.STATUS_IMPORTING
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "reject", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "email_import.no_action")
        self.assertEqual(rsp["count"], 0)
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_IMPORTING)


if __name__ == "__main__":
    unittest.main()
