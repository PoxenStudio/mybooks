#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from tornado.httputil import HTTPHeaders

from webserver import models
from webserver.models import EmailImportItem
from webserver.handlers import email_import as handler_module


class FakeHandler(object):

    def __init__(self, login=True, admin=False, body=None, arguments=None):
        self.current_user = object() if login else None
        self.admin_user = object() if admin else None
        self.request = mock.Mock()
        self.request.host = "localhost:8888"
        self.request.headers = HTTPHeaders({"Origin": "http://localhost:8888"})
        self.site_url = "http://localhost:8888"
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

    def __init__(self, host, port, use_ssl=True, timeout=30, starttls=False):
        self.host = host
        self.port = port
        self.use_ssl = use_ssl
        self.starttls = starttls

    def connect(self):
        pass

    def login(self, username, password):
        pass

    def peer_address(self):
        return "93.184.216.34"

    def abort(self):
        pass

    def select(self, folder):
        return 123

    def logout(self):
        pass


class PrivatePeerImapClient(FakeImapClient):

    peer_calls = 0

    def peer_address(self):
        PrivatePeerImapClient.peer_calls += 1
        return "127.0.0.1"


class RecordingImapClient(FakeImapClient):

    instances = []

    def __init__(self, host, port, use_ssl=True, timeout=30, starttls=False):
        FakeImapClient.__init__(self, host, port, use_ssl, timeout, starttls)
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
                "smtp_username": "user@example.com",
                "smtp_password": "secret",
                "folder": "INBOX",
            },
        )
        with mock.patch.object(
            handler_module, "_is_public_host", mock.AsyncMock(return_value=True)
        ), mock.patch.object(handler_module, "ImapClient", FakeImapClient):
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["uidvalidity"], 123)

    def test_test_endpoint_imap_tls_uses_starttls_and_server_port(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={
                "imap_server": "imap.example.com:143",
                "imap_security": "TLS",
                "smtp_username": "user@example.com",
                "smtp_password": "secret",
            },
        )
        RecordingImapClient.instances = []
        with mock.patch.object(
            handler_module, "_is_public_host", mock.AsyncMock(return_value=True)
        ), mock.patch.object(handler_module, "ImapClient", RecordingImapClient):
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "ok")
        client = RecordingImapClient.instances[0]
        self.assertEqual((client.host, client.port), ("imap.example.com", 143))
        self.assertFalse(client.use_ssl)
        self.assertTrue(client.starttls)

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

    def test_test_endpoint_rejects_imap_command_injection(self):
        for field, value in (
            ("smtp_username", "user\r\nA1 DELETE Archive"),
            ("smtp_password", "secret\r\nA1 DELETE Archive"),
            ("imap_server", "imap.example.com\r\nA1 DELETE Archive"),
        ):
            body = {
                "imap_server": "imap.example.com",
                "imap_port": 993,
                "imap_ssl": True,
                "smtp_username": "user@example.com",
                "smtp_password": "secret",
            }
            body[field] = value
            handler = FakeHandler(login=True, admin=False, body=body)
            with mock.patch.object(handler_module, "_is_public_host", mock.AsyncMock(return_value=True)), \
                    mock.patch.object(handler_module, "ImapClient") as client_cls:
                rsp = run(handler, handler_module.EmailImportTest.post)
            self.assertEqual(rsp["err"], "params.invalid", field)
            client_cls.assert_not_called()

    def test_test_endpoint_requires_login(self):
        handler = FakeHandler(login=False, body={})
        rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "user.need_login")

    def test_cross_origin_request_is_rejected(self):
        handler = FakeHandler(login=True, admin=True)
        handler.request.headers = HTTPHeaders({"Origin": "http://evil.example"})
        rsp = run(handler, handler_module.EmailImportItems.get)
        self.assertEqual(rsp["err"], "permission.cross_origin")

    def test_same_host_different_port_or_scheme_is_rejected(self):
        handler = FakeHandler(login=True, admin=True)
        handler.request.headers = HTTPHeaders({"Origin": "http://localhost:9999"})
        self.assertEqual(
            run(handler, handler_module.EmailImportItems.get)["err"],
            "permission.cross_origin",
        )

        handler = FakeHandler(login=True, admin=True)
        handler.request.headers = HTTPHeaders({"Origin": "https://localhost:8888"})
        self.assertEqual(
            run(handler, handler_module.EmailImportItems.get)["err"],
            "permission.cross_origin",
        )

    def test_site_url_from_forwarded_headers_is_used_for_origin_check(self):
        handler = FakeHandler(login=True, admin=True)
        # 反代场景：请求 Host 是内网地址，但 set_hosts() 用 X-Forwarded-* 得到公网 origin。
        handler.site_url = "https://books.example.com"
        handler.request.headers = HTTPHeaders({"Origin": "https://books.example.com"})
        self.assertTrue(handler_module._same_origin(handler))

    def test_null_origin_or_malformed_site_url_is_rejected(self):
        handler = FakeHandler(login=True, admin=True)
        handler.request.headers = HTTPHeaders({"Origin": "null"})
        self.assertFalse(handler_module._same_origin(handler))

        handler = FakeHandler(login=True, admin=True)
        handler.site_url = "books.example.com"
        handler.request.headers = HTTPHeaders({"Origin": "books.example.com"})
        self.assertFalse(handler_module._same_origin(handler))

    def test_configured_site_url_is_accepted_when_proxy_headers_missing(self):
        handler = FakeHandler(login=True, admin=True)
        handler.site_url = "http://127.0.0.1:8080"
        handler.request.headers = HTTPHeaders({"Origin": "https://books.example.com"})
        with mock.patch.dict(
            handler_module.CONF, {"SITE_URL": "https://books.example.com"}
        ):
            self.assertTrue(handler_module._same_origin(handler))

    def test_cross_origin_post_is_rejected_without_side_effects(self):
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [1]},
        )
        handler.request.headers = HTTPHeaders({"Origin": "http://evil.example"})
        with mock.patch.object(handler_module.EmailImportService, "wake") as wake:
            rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "permission.cross_origin")
        wake.assert_not_called()

    def test_cross_origin_status_and_check_are_rejected(self):
        handler = FakeHandler(login=True, admin=True)
        handler.request.headers = HTTPHeaders({"Origin": "http://evil.example"})
        self.assertEqual(
            run(handler, handler_module.EmailImportStatus.get)["err"],
            "permission.cross_origin",
        )

        handler = FakeHandler(login=True, admin=True)
        handler.request.headers = HTTPHeaders({"Origin": "http://evil.example"})
        with mock.patch.object(handler_module.EmailImportService, "wake") as wake:
            rsp = run(handler, handler_module.EmailImportCheck.post)
        self.assertEqual(rsp["err"], "permission.cross_origin")
        wake.assert_not_called()

    def test_cross_origin_test_endpoint_is_rejected(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"imap_server": "imap.example.com"},
        )
        handler.request.headers = HTTPHeaders({"Origin": "http://evil.example"})
        with mock.patch.object(handler_module, "ImapClient") as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "permission.cross_origin")
        client_cls.assert_not_called()

    def test_test_endpoint_rejects_dns_rebinding_to_private_peer(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={
                # 字面公网 IP：只有 peer 复检会拒绝，host 本身是合法的。
                "imap_server": "93.184.216.34",
                "imap_port": 993,
                "imap_ssl": True,
                "smtp_username": "user@example.com",
                "smtp_password": "secret",
            },
        )
        PrivatePeerImapClient.peer_calls = 0
        with mock.patch.object(
            handler_module, "_is_public_host", mock.AsyncMock(return_value=True)
        ), mock.patch.object(handler_module, "ImapClient", PrivatePeerImapClient):
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "email_import.test_failed")
        self.assertIn("非公网", rsp["msg"])
        self.assertEqual(PrivatePeerImapClient.peer_calls, 1)

    def test_test_endpoint_rejects_private_host_for_normal_user(self):
        handler = FakeHandler(
            login=True,
            admin=False,
            body={
                "imap_server": "127.0.0.1",
                "imap_port": 993,
                "imap_ssl": True,
                "smtp_username": "user@example.com",
                "smtp_password": "secret",
            },
        )
        with mock.patch.object(handler_module, "ImapClient") as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "email_import.private_host")
        client_cls.assert_not_called()

    def test_test_endpoint_allows_private_host_for_admin(self):
        handler = FakeHandler(
            login=True,
            admin=True,
            body={
                "imap_server": "127.0.0.1",
                "imap_port": 993,
                "imap_ssl": True,
                "smtp_username": "user@example.com",
                "smtp_password": "secret",
            },
        )
        with mock.patch.object(handler_module, "ImapClient", FakeImapClient):
            rsp = run(handler, handler_module.EmailImportTest.post)
        self.assertEqual(rsp["err"], "ok")

    def test_test_endpoint_uses_saved_credentials_only_for_saved_target(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SECURITY": "SSL",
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

    def test_test_endpoint_rejects_saved_credentials_for_other_host(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SECURITY": "SSL",
            "smtp_username": "saved@example.com",
            "smtp_password": "saved-secret",
        }
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"imap_server": "attacker.example.com"},
        )
        with mock.patch.dict(handler_module.CONF, saved), mock.patch.object(
            handler_module, "ImapClient"
        ) as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "params.invalid")
        client_cls.assert_not_called()

    def test_test_endpoint_explicit_smtp_credentials_override_saved(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SECURITY": "SSL",
            "smtp_username": "saved@example.com",
            "smtp_password": "saved-secret",
        }
        handler = FakeHandler(
            login=True,
            admin=False,
            body={
                "imap_server": "imap.example.com",
                "smtp_username": "explicit@example.com",
                "smtp_password": "explicit-secret",
            },
        )
        RecordingImapClient.instances = []
        with mock.patch.dict(handler_module.CONF, saved), mock.patch.object(
            handler_module, "ImapClient", RecordingImapClient
        ):
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(
            RecordingImapClient.instances[0].login_args,
            ("explicit@example.com", "explicit-secret"),
        )

    def test_test_endpoint_requires_credentials_when_saved_smtp_empty(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SECURITY": "SSL",
            "smtp_username": "",
            "smtp_password": "",
        }
        handler = FakeHandler(
            login=True,
            admin=False,
            body={"imap_server": "imap.example.com"},
        )
        with mock.patch.dict(handler_module.CONF, saved), mock.patch.object(
            handler_module, "ImapClient"
        ) as client_cls:
            rsp = run(handler, handler_module.EmailImportTest.post)

        self.assertEqual(rsp["err"], "params.invalid")
        client_cls.assert_not_called()

    def test_test_endpoint_rejects_saved_host_with_different_port(self):
        saved = {
            "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
            "EMAIL_IMPORT_IMAP_PORT": 993,
            "EMAIL_IMPORT_IMAP_SECURITY": "SSL",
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
            "EMAIL_IMPORT_IMAP_SECURITY": "SSL",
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


class PublicHostTest(unittest.TestCase):

    def check(self, infos, expected):
        async def resolver(_host, _port):
            if isinstance(infos, Exception):
                raise infos
            return infos

        result = asyncio.run(handler_module._is_public_host("target", resolver))
        self.assertEqual(result, expected)

    @staticmethod
    def info(address):
        return (2, 1, 6, "", (address, 0))

    def test_public_ipv4_and_ipv6_are_allowed(self):
        self.check([self.info("93.184.216.34")], True)
        self.check([self.info("2606:2800:220:1:248:1893:25c8:1946")], True)

    def test_private_and_special_ranges_are_rejected(self):
        for address in (
            "127.0.0.1",
            "10.0.0.1",
            "192.168.1.1",
            "169.254.1.1",
            "224.0.0.1",
            "0.0.0.0",
            "::1",
            "::ffff:127.0.0.1",
            "::ffff:0:a00:1",
            "64:ff9b::a00:1",
            "fec0::1",
            "fc00::1",
            "2001:db8::1",
        ):
            self.check([self.info(address)], False)

    def test_mixed_public_and_private_is_rejected(self):
        self.check(
            [self.info("93.184.216.34"), self.info("10.0.0.1")],
            False,
        )

    def test_resolver_failure_is_rejected(self):
        self.check(OSError("dns failed"), False)
        self.check(UnicodeEncodeError("ascii", "x", 0, 1, "bad"), False)

    def test_empty_resolution_is_rejected(self):
        self.check([], False)

    def test_resolution_timeout_is_rejected(self):
        async def slow(_host, _port):
            await asyncio.sleep(1)
            return [self.info("93.184.216.34")]

        with mock.patch.object(handler_module, "PUBLIC_HOST_TIMEOUT_SECONDS", 0.05):
            self.assertFalse(asyncio.run(handler_module._is_public_host("x", slow)))

    def test_default_resolver_rejects_loopback(self):
        self.assertFalse(asyncio.run(handler_module._is_public_host("127.0.0.1")))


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

    def test_test_endpoint_semaphore_holds_until_timeout_worker_exits(self):
        gate = threading.Event()

        def slow_test(*_args):
            gate.wait(5)
            return {"err": "ok"}

        def make_handler():
            return FakeHandler(
                login=True,
                admin=True,
                body={
                    "imap_server": "127.0.0.1",
                    "imap_port": 993,
                    "imap_ssl": True,
                    "smtp_username": "user@example.com",
                    "smtp_password": "secret",
                },
            )

        async def scenario():
            try:
                with mock.patch.object(
                    handler_module, "_test_imap_connection", slow_test
                ), mock.patch.object(
                    handler_module, "TEST_TIMEOUT_SECONDS", 0.05
                ), mock.patch.object(
                    handler_module,
                    "_TEST_SEMAPHORE",
                    threading.BoundedSemaphore(2),
                ):
                    # 信号量容量是 2：占满两个超时线程后，第三个请求必须 busy。
                    handlers = [make_handler(), make_handler(), make_handler()]
                    await handler_module.EmailImportTest.post(handlers[0])
                    await handler_module.EmailImportTest.post(handlers[1])
                    await handler_module.EmailImportTest.post(handlers[2])
                    gate.set()
                    for _ in range(300):
                        if handler_module._TEST_SEMAPHORE._value >= 2:
                            break
                        await asyncio.sleep(0.01)
                    handlers.append(make_handler())
                    await handler_module.EmailImportTest.post(handlers[3])
                return [handler.written for handler in handlers]
            finally:
                gate.set()

        first, second, third, fourth = asyncio.run(scenario())
        self.assertEqual(first["err"], "email_import.test_failed")
        self.assertEqual(second["err"], "email_import.test_failed")
        self.assertEqual(third["err"], "email_import.test_busy")
        self.assertEqual(fourth["err"], "ok")

    def test_admin_status_success(self):
        item = self.session.query(EmailImportItem).one()
        item.size = 123
        self.session.commit()
        data_dir = tempfile.mkdtemp(prefix="email-import-handler-")
        inbox = os.path.join(data_dir, "inbox")
        item_dir = os.path.join(inbox, "abc")
        os.makedirs(item_dir)
        with open(os.path.join(item_dir, "book.part"), "wb") as stream:
            stream.write(b"x" * 123)
        handler = FakeHandler(login=True, admin=True)
        handler.sqlite_session = self.session
        try:
            with mock.patch.dict(handler_module.CONF, {
                "ENABLE_EMAIL_IMPORT": "false",
                "EMAIL_IMPORT_IMAP_SERVER": "imap.example.com",
                "EMAIL_IMPORT_IMAP_PORT": 993,
                "smtp_username": "u@example.com",
                "smtp_password": "secret",
                "upload_path": os.path.join(data_dir, "upload"),
            }):
                rsp = run(handler, handler_module.EmailImportStatus.get)
        finally:
            shutil.rmtree(data_dir, ignore_errors=True)

        self.assertEqual(rsp["err"], "ok")
        # 字符串 "false" 必须按 as_bool 解释，不能 bool("false") == True。
        self.assertFalse(rsp["enabled"])
        self.assertEqual(rsp["counts"][EmailImportItem.STATUS_PENDING], 1)
        # 状态页按隔离区目录实际占用统计，与容量拦截口径一致。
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

    def test_approve_sole_defaults_false_and_can_be_enabled(self):
        first = self.session.query(EmailImportItem).one()
        second = EmailImportItem(first.mailbox, 3, 100, "hash-2")
        self.session.add(second)
        self.session.commit()

        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [first.id]},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake"):
            run(handler, handler_module.EmailImportItems.post)

        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [second.id], "sole": "true"},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake"):
            run(handler, handler_module.EmailImportItems.post)

        self.session.expire_all()
        self.assertFalse(first.sole)
        self.assertTrue(second.sole)

    def test_approve_mixed_batch_only_counts_importable_rows(self):
        valid = self.session.query(EmailImportItem).one()
        broken = EmailImportItem(valid.mailbox, 2, 100, "", EmailImportItem.STATUS_ERROR)
        self.session.add(broken)
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [valid.id, broken.id]},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake") as wake:
            rsp = run(handler, handler_module.EmailImportItems.post)

        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["count"], 1)
        wake.assert_called_once()
        self.session.expire_all()
        self.assertEqual(valid.status, EmailImportItem.STATUS_APPROVED)
        self.assertEqual(broken.status, EmailImportItem.STATUS_ERROR)

    def test_approve_message_error_without_file_is_no_action(self):
        item = self.session.query(EmailImportItem).one()
        item.status = EmailImportItem.STATUS_ERROR
        item.attachment_hash = ""
        item.quarantine_path = ""
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "approve", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        with mock.patch.object(handler_module.EmailImportService, "wake") as wake:
            rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "email_import.no_action")
        wake.assert_not_called()
        self.session.expire_all()
        self.assertEqual(item.status, EmailImportItem.STATUS_ERROR)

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
        original = handler_module.CONF.get("upload_path")
        handler_module.CONF["upload_path"] = os.path.join(tmpdir, "upload")
        try:
            inbox = os.path.join(tmpdir, "inbox")
            os.makedirs(inbox, exist_ok=True)
            path = os.path.join(inbox, "x.epub")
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
            handler_module.CONF["upload_path"] = original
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


    def test_admin_delete_imported_record(self):
        item = self.session.query(EmailImportItem).one()
        item.status = EmailImportItem.STATUS_IMPORTED
        item.book_id = 9
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "delete", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual(rsp["count"], 1)
        self.assertEqual(self.session.query(EmailImportItem).count(), 0)

    def test_delete_importing_is_not_allowed(self):
        item = self.session.query(EmailImportItem).one()
        item.status = EmailImportItem.STATUS_IMPORTING
        self.session.commit()
        handler = FakeHandler(
            login=True,
            admin=True,
            body={"action": "delete", "ids": [item.id]},
        )
        handler.sqlite_session = self.session
        rsp = run(handler, handler_module.EmailImportItems.post)
        self.assertEqual(rsp["err"], "email_import.no_action")
        self.assertEqual(rsp["count"], 0)
        self.assertEqual(self.session.query(EmailImportItem).count(), 1)


if __name__ == "__main__":
    unittest.main()
