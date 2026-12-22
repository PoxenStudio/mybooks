#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests: blocking email / metadata search operations run off the IOLoop.

邮件发送（注册激活/重发激活/密码重置）与 MCP 上传后的元数据自动补全都可能阻塞
（SMTP/DNS、联网搜索、AI 请求），必须下放后台线程/异步队列，不能冻住 Tornado ioloop。
"""

import asyncio
import inspect
import threading
import types
import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import models
from webserver.base.auth_security import login_rate_limiter
from webserver.handlers import user as user_module
from webserver.handlers.user import SignUp, UserReset, UserSendActive
from webserver.mcp import mcp_service as mcp_module
from webserver.mcp.mcp_service import MCPService
from webserver.models import Reader
from webserver.services.mail import MailService


def _unwrap(func, levels=1):
    for _ in range(levels):
        func = func.__closure__[0].cell_contents
    return func


class _FakeRequest:
    def __init__(self, body=b"{}"):
        self.body = body
        self.headers = {}
        self.remote_ip = "127.0.0.1"


class TestMailHandlersOffload(unittest.TestCase):
    def test_signup_handler_is_async_and_offloads_mail(self):
        original = _unwrap(SignUp.post, 1)
        self.assertTrue(inspect.iscoroutinefunction(original))

        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        self.addCleanup(session.close)
        patcher = mock.patch.object(
            Reader, "_session", classmethod(lambda cls: session)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        conf_patch = {
            "ALLOW_REGISTER": True,
            "ENABLE_AUTO_NEW_USER_APPROVAL": False,
            "site_title": "MyBooks",
            "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
            "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
            "smtp_username": "noreply@example.com",
        }
        values = {
            "email": "asyncmail@example.com",
            "nickname": "Async",
            "username": "asyncmail",
            "password": "secret123",
        }
        handler = SignUp.__new__(SignUp)
        handler.request = _FakeRequest()
        handler.sqlite_session = session
        handler.site_url = "http://books.example"
        handler.get_argument = lambda name, default=None, strip=True: values.get(
            name, default
        )
        called = []

        def fake_send(*args, **kwargs):
            called.append((threading.current_thread(), args))
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()

        with mock.patch.dict(user_module.CONF, conf_patch), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(MailService, "do_send_mail", side_effect=fake_send):
            result = asyncio.run(original(handler))
        self.assertEqual(result["err"], "ok")
        self.assertEqual(len(called), 1)
        self.assertIsNot(called[0][0], threading.current_thread())
        self.assertEqual(called[0][1][1], "asyncmail@example.com")
        self.assertIn("/api/active/asyncmail/", called[0][1][3])

    def test_send_active_handler_is_async_and_offloads_mail(self):
        original = _unwrap(UserSendActive.get, 2)
        self.assertTrue(inspect.iscoroutinefunction(original))
        handler = UserSendActive.__new__(UserSendActive)
        handler.current_user = types.SimpleNamespace(
            username="alice",
            email="alice@example.com",
            get_active_code=lambda: "code123",
        )
        handler.site_url = "http://books.example"
        called = []

        def fake_send(*args, **kwargs):
            called.append(threading.current_thread())
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()

        with mock.patch.dict(
            user_module.CONF,
            {
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(MailService, "do_send_mail", side_effect=fake_send):
            result = asyncio.run(original(handler))
        self.assertEqual(result["err"], "ok")
        self.assertEqual(len(called), 1)
        self.assertIsNot(called[0], threading.current_thread())

    def test_reset_handler_is_async_and_offloads_smtp(self):
        original = _unwrap(UserReset.post, 1)
        self.assertTrue(inspect.iscoroutinefunction(original))
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine, tables=[Reader.__table__])
        session = sessionmaker(bind=engine)()
        self.addCleanup(session.close)
        user = Reader(id=50, username="resetmailuser", email="reset@example.com",
                      active=True, permission="", admin=False)
        user.set_secure_password("secret123")
        session.add(user)
        session.commit()
        patcher = mock.patch.object(
            Reader, "_session", classmethod(lambda cls: session)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        handler = UserReset.__new__(UserReset)
        handler.sqlite_session = session
        handler.get_argument = lambda name, default=None, strip=True: {
            "username": "resetmailuser",
            "email": "reset@example.com",
        }.get(name, default)
        handler.get_site_url = lambda: "http://books.example"
        handler.request = types.SimpleNamespace(remote_ip="10.9.8.7")
        called = []

        def fake_send(*args, **kwargs):
            called.append(threading.current_thread())
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()

        with mock.patch.dict(
            user_module.CONF,
            {
                "RESET_MAIL_TITLE": "%(site_title)s reset",
                "RESET_MAIL_CONTENT": "link: %(reset_link)s",
                "smtp_username": "noreply@example.com",
                "site_title": "MyBooks",
            },
        ), mock.patch.object(MailService, "do_send_mail", side_effect=fake_send):
            result = asyncio.run(original(handler))
        self.assertEqual(result["err"], "ok")
        self.assertEqual(len(called), 1)
        self.assertIsNot(called[0], threading.current_thread())

    def test_send_active_email_uses_sync_do_send_mail(self):
        handler = SignUp.__new__(SignUp)
        handler.site_url = "http://books.example"
        user = types.SimpleNamespace(
            username="alice",
            email="alice@example.com",
            get_active_code=lambda: "code123",
        )
        conf_patch = {
            "site_title": "MyBooks",
            "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
            "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
            "smtp_username": "noreply@example.com",
        }
        with mock.patch.dict(user_module.CONF, conf_patch), \
                mock.patch.object(user_module, "MailService") as mail_cls:
            handler.send_active_email(user)
        mail_cls.return_value.do_send_mail.assert_called_once()
        mail_cls.return_value.send_mail.assert_not_called()
        args = mail_cls.return_value.do_send_mail.call_args[0]
        self.assertEqual(args[0], "noreply@example.com")
        self.assertEqual(args[1], "alice@example.com")

    def test_signup_mail_failure_rolls_back_user_and_allows_retry(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        self.addCleanup(session.close)
        patcher = mock.patch.object(
            Reader, "_session", classmethod(lambda cls: session)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        values = {
            "email": "alice@example.com",
            "nickname": "Alice",
            "username": "alice",
            "password": "secret123",
        }
        conf_patch = {
            "ALLOW_REGISTER": True,
            "ENABLE_AUTO_NEW_USER_APPROVAL": False,
            "site_title": "MyBooks",
            "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
            "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
            "smtp_username": "noreply@example.com",
        }

        def make_handler():
            handler = SignUp.__new__(SignUp)
            handler.request = _FakeRequest()
            handler.sqlite_session = session
            handler.site_url = "http://books.example"
            handler.get_argument = lambda name, default=None, strip=True: values.get(
                name, default
            )
            return handler

        with mock.patch.dict(user_module.CONF, conf_patch), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(
            MailService, "do_send_mail", side_effect=RuntimeError("smtp-secret")
        ), mock.patch.object(user_module.logging, "exception") as log_exc:
            result = asyncio.run(_unwrap(SignUp.post, 1)(make_handler()))
        self.assertEqual(result["err"], "email.server_error")
        self.assertTrue(result["msg"])
        self.assertNotIn("smtp-secret", result["msg"])
        self.assertNotIn("RuntimeError", result["msg"])
        log_exc.assert_called_once()
        session.expire_all()
        self.assertIsNone(
            session.query(Reader).filter(Reader.username == "alice").first()
        )
        session.expunge_all()

        with mock.patch.dict(user_module.CONF, conf_patch), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(MailService, "do_send_mail") as send:
            retry_result = asyncio.run(_unwrap(SignUp.post, 1)(make_handler()))
        self.assertEqual(retry_result["err"], "ok")
        send.assert_called_once()
        session.expire_all()
        self.assertIsNotNone(
            session.query(Reader).filter(Reader.username == "alice").first()
        )

    def test_resend_activation_failure_returns_generic_error(self):
        handler = UserSendActive.__new__(UserSendActive)
        handler.current_user = types.SimpleNamespace(
            username="alice",
            email="alice@example.com",
            get_active_code=lambda: "code123",
        )
        handler.site_url = "http://books.example"
        with mock.patch.dict(
            user_module.CONF,
            {
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(
            MailService, "do_send_mail", side_effect=RuntimeError("smtp-secret")
        ), mock.patch.object(user_module.logging, "exception") as log_exc:
            result = asyncio.run(_unwrap(UserSendActive.get, 2)(handler))
        self.assertEqual(result["err"], "email.server_error")
        self.assertTrue(result["msg"])
        self.assertNotIn("smtp-secret", result["msg"])
        self.assertNotIn("RuntimeError", result["msg"])
        log_exc.assert_called_once()


class TestConcurrentOffloadSessionSafety(unittest.TestCase):
    """并发请求在 await 窗口内使用/关闭共享 ScopedSession 时，卸载流程仍须正确。"""

    def setUp(self):
        self.engine = create_engine("sqlite://")
        models.Base.metadata.create_all(self.engine)
        self.ScopedSession = scoped_session(
            sessionmaker(bind=self.engine)
        )
        patcher = mock.patch.object(
            Reader, "_session", classmethod(lambda cls: self.ScopedSession)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        login_rate_limiter.reset()
        self.addCleanup(login_rate_limiter.reset)

    def _add_user(self):
        session = self.ScopedSession()
        user = Reader(
            username="alice",
            email="alice@example.com",
            active=True,
            permission="",
            admin=False,
        )
        user.set_secure_password("secret123")
        session.add(user)
        session.commit()
        return user

    def _fresh_session(self):
        session = sessionmaker(bind=self.engine)()
        self.addCleanup(session.close)
        return session

    @staticmethod
    def _close_shared_session_during_wait(scoped, handler):
        other_session = scoped()
        assert other_session is handler.sqlite_session
        # 模拟另一个请求提交并结束：commit 令已加载 ORM 对象 expire，
        # BaseHandler.on_finish() 的 close()+remove() 再使其 detached
        other_session.commit()
        other_session.close()
        scoped.remove()

    def test_reset_token_survives_other_request_closing_shared_session(self):
        self._add_user()
        handler = UserReset.__new__(UserReset)
        handler.sqlite_session = self.ScopedSession()
        handler.get_argument = lambda name, default=None, strip=True: {
            "username": "alice",
            "email": "alice@example.com",
        }.get(name, default)
        handler.get_site_url = lambda: "http://books.example"
        handler.request = types.SimpleNamespace(remote_ip="10.0.0.1")
        original = _unwrap(UserReset.post, 1)
        started = threading.Event()
        release = threading.Event()
        mail_bodies = []

        def fake_send(sender, to, subject, body, *args, **kwargs):
            mail_bodies.append(body)
            started.set()
            release.wait(5)

        async def scenario():
            task = asyncio.create_task(original(handler))
            while not started.is_set():
                await asyncio.sleep(0.01)
            self._close_shared_session_during_wait(self.ScopedSession, handler)
            release.set()
            return await task

        with mock.patch.dict(
            user_module.CONF,
            {
                "RESET_MAIL_TITLE": "%(site_title)s reset",
                "RESET_MAIL_CONTENT": "link: %(reset_link)s",
                "smtp_username": "noreply@example.com",
                "site_title": "MyBooks",
            },
        ), mock.patch.object(
            MailService, "do_send_mail", side_effect=fake_send
        ):
            result = asyncio.run(scenario())
        self.assertEqual(result["err"], "ok")
        self.assertEqual(len(mail_bodies), 1)
        user = self._fresh_session().query(Reader).filter(
            Reader.username == "alice"
        ).first()
        self.assertTrue(user.reset_token_hash)
        self.assertIsNotNone(user.reset_requested_at)

    def test_signup_failure_cleanup_survives_other_request_closing_shared_session(self):
        handler = SignUp.__new__(SignUp)
        handler.request = _FakeRequest()
        handler.sqlite_session = self.ScopedSession()
        handler.site_url = "http://books.example"
        values = {
            "email": "alice@example.com",
            "nickname": "Alice",
            "username": "alice",
            "password": "secret123",
        }
        handler.get_argument = lambda name, default=None, strip=True: values.get(
            name, default
        )
        original = _unwrap(SignUp.post, 1)
        started = threading.Event()
        release = threading.Event()

        def fake_send(payload):
            started.set()
            release.wait(5)
            raise RuntimeError("smtp-secret")

        async def scenario():
            task = asyncio.create_task(original(handler))
            while not started.is_set():
                await asyncio.sleep(0.01)
            self._close_shared_session_during_wait(self.ScopedSession, handler)
            release.set()
            return await task

        with mock.patch.dict(
            user_module.CONF,
            {
                "ALLOW_REGISTER": True,
                "ENABLE_AUTO_NEW_USER_APPROVAL": False,
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(
            user_module, "_send_mail_payload", side_effect=fake_send
        ), mock.patch.object(user_module.logging, "exception"):
            result = asyncio.run(scenario())
        self.assertEqual(result["err"], "email.server_error")
        self.assertNotIn("smtp-secret", result["msg"])
        user = self._fresh_session().query(Reader).filter(
            Reader.username == "alice"
        ).first()
        self.assertIsNone(user)

    def test_send_active_detached_user_still_returns_generic_error(self):
        user = self._add_user()
        handler = UserSendActive.__new__(UserSendActive)
        handler.current_user = user
        handler.sqlite_session = self.ScopedSession()
        handler.site_url = "http://books.example"
        original = _unwrap(UserSendActive.get, 2)
        started = threading.Event()
        release = threading.Event()

        def fake_send(*args, **kwargs):
            started.set()
            release.wait(5)
            raise RuntimeError("smtp-secret")

        async def scenario():
            task = asyncio.create_task(original(handler))
            while not started.is_set():
                if task.done():
                    return task.result()
                await asyncio.sleep(0.01)
            self._close_shared_session_during_wait(self.ScopedSession, handler)
            release.set()
            return await task

        with mock.patch.dict(
            user_module.CONF,
            {
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(
            MailService, "do_send_mail", side_effect=fake_send
        ), mock.patch.object(user_module.logging, "exception") as log_exc:
            result = asyncio.run(scenario())
        self.assertEqual(result["err"], "email.server_error")
        self.assertTrue(result["msg"])
        self.assertNotIn("DetachedInstanceError", result["msg"])
        self.assertNotIn("smtp-secret", result["msg"])
        log_exc.assert_called_once()

    def test_signup_failed_mail_keeps_user_activated_during_send(self):
        handler = SignUp.__new__(SignUp)
        handler.request = _FakeRequest()
        handler.sqlite_session = self.ScopedSession()
        handler.site_url = "http://books.example"
        values = {
            "email": "dave@example.com",
            "nickname": "Dave",
            "username": "dave",
            "password": "secret123",
        }
        handler.get_argument = lambda name, default=None, strip=True: values.get(
            name, default
        )
        original = _unwrap(SignUp.post, 1)
        started = threading.Event()
        release = threading.Event()

        def fake_send(payload):
            started.set()
            release.wait(5)
            raise RuntimeError("smtp-secret")

        async def scenario():
            task = asyncio.create_task(original(handler))
            while not started.is_set():
                if task.done():
                    return task.result()
                await asyncio.sleep(0.01)
            # 管理员在 SMTP 等待窗口内手动激活了刚注册的账号
            admin_session = self.ScopedSession()
            admin_session.query(Reader).filter(
                Reader.username == "dave"
            ).update({"active": True})
            admin_session.commit()
            admin_session.close()
            self.ScopedSession.remove()
            release.set()
            return await task

        with mock.patch.dict(
            user_module.CONF,
            {
                "ALLOW_REGISTER": True,
                "ENABLE_AUTO_NEW_USER_APPROVAL": False,
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(
            user_module, "_send_mail_payload", side_effect=fake_send
        ), mock.patch.object(user_module.logging, "exception"):
            result = asyncio.run(scenario())
        self.assertEqual(result["err"], "email.server_error")
        user = self._fresh_session().query(Reader).filter(
            Reader.username == "dave"
        ).first()
        self.assertIsNotNone(user)
        self.assertTrue(user.active)

    def test_signup_auto_approved_keeps_user_when_mail_fails(self):
        handler = SignUp.__new__(SignUp)
        handler.request = _FakeRequest()
        handler.sqlite_session = self.ScopedSession()
        handler.site_url = "http://books.example"
        values = {
            "email": "bob@example.com",
            "nickname": "Bob",
            "username": "bob",
            "password": "secret123",
        }
        handler.get_argument = lambda name, default=None, strip=True: values.get(
            name, default
        )
        with mock.patch.dict(
            user_module.CONF,
            {
                "ALLOW_REGISTER": True,
                "ENABLE_AUTO_NEW_USER_APPROVAL": True,
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(
            MailService, "do_send_mail", side_effect=RuntimeError("smtp down")
        ), mock.patch.object(user_module.logging, "exception"):
            result = asyncio.run(_unwrap(SignUp.post, 1)(handler))
        self.assertEqual(result["err"], "ok")
        user = self._fresh_session().query(Reader).filter(
            Reader.username == "bob"
        ).first()
        self.assertIsNotNone(user)
        self.assertTrue(user.active)

    def test_signup_failure_cleanup_error_still_generic(self):
        handler = SignUp.__new__(SignUp)
        handler.request = _FakeRequest()
        handler.sqlite_session = self.ScopedSession()
        handler.site_url = "http://books.example"
        values = {
            "email": "carol@example.com",
            "nickname": "Carol",
            "username": "carol",
            "password": "secret123",
        }
        handler.get_argument = lambda name, default=None, strip=True: values.get(
            name, default
        )

        def broken_factory():
            raise RuntimeError("db-secret")

        with mock.patch.dict(
            user_module.CONF,
            {
                "ALLOW_REGISTER": True,
                "ENABLE_AUTO_NEW_USER_APPROVAL": False,
                "site_title": "MyBooks",
                "SIGNUP_MAIL_TITLE": "%(site_title)s activation",
                "SIGNUP_MAIL_CONTENT": "Hi %(username)s: %(active_link)s",
                "smtp_username": "noreply@example.com",
            },
        ), mock.patch.object(
            user_module.feature_modules, "module_enabled", return_value=True
        ), mock.patch.object(
            MailService, "do_send_mail", side_effect=RuntimeError("smtp-secret")
        ), mock.patch.object(
            user_module, "_independent_session_factory", return_value=broken_factory
        ), mock.patch.object(user_module.logging, "exception"):
            result = asyncio.run(_unwrap(SignUp.post, 1)(handler))
        self.assertEqual(result["err"], "email.server_error")
        self.assertNotIn("smtp-secret", result["msg"])
        self.assertNotIn("db-secret", result["msg"])


class _FakeDB:
    def import_book(self, mi, fpaths):
        return 99


class _FakeSession:
    def __init__(self):
        self.added = []
        self.commits = 0

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.commits += 1


class _FakeHandler:
    def __init__(self):
        self.calibre_db = _FakeDB()
        self.sqlite_session = _FakeSession()
        self.history = []

    def increase_history_count(self, name):
        self.history.append(name)


class TestMCPAutoFillNonBlocking(unittest.TestCase):
    def _service(self):
        svc = MCPService.__new__(MCPService)
        svc.base_handler = _FakeHandler()
        return svc

    def test_add_new_book_uses_auto_fill_async_when_async_mode_enabled(self):
        svc = self._service()
        with mock.patch.dict(mcp_module.CONF, {"auto_fill_meta": True}), \
                mock.patch.object(mcp_module, "AutoFillService") as autofill_cls:
            instance = autofill_cls.return_value
            instance.async_mode.return_value = True
            book_id = asyncio.run(svc._add_new_book_via_mcp(object(), ["/tmp/a.epub"], 2))
        self.assertEqual(book_id, 99)
        instance.auto_fill.assert_not_called()
        instance.auto_fill_async.assert_called_once_with(99)
        self.assertEqual(svc.base_handler.history, ["upload_history"])
        self.assertEqual(svc.base_handler.sqlite_session.commits, 1)

    def test_add_new_book_offloads_to_threadpool_when_async_mode_disabled(self):
        svc = self._service()
        with mock.patch.dict(mcp_module.CONF, {"auto_fill_meta": True}), \
                mock.patch.object(mcp_module, "AutoFillService") as autofill_cls, \
                mock.patch.object(mcp_module.utils, "run_in_threadpool", new=mock.AsyncMock(return_value=True)) as run:
            instance = autofill_cls.return_value
            instance.async_mode.return_value = False
            book_id = asyncio.run(svc._add_new_book_via_mcp(object(), ["/tmp/a.epub"], 2))
        self.assertEqual(book_id, 99)
        instance.auto_fill_async.assert_not_called()
        run.assert_called_once_with(instance.auto_fill, 99)

    def test_add_new_book_skips_autofill_when_disabled(self):
        svc = self._service()
        with mock.patch.dict(mcp_module.CONF, {"auto_fill_meta": False}), \
                mock.patch.object(mcp_module, "AutoFillService") as autofill_cls:
            book_id = asyncio.run(svc._add_new_book_via_mcp(object(), ["/tmp/a.epub"], 2))
        self.assertEqual(book_id, 99)
        autofill_cls.assert_not_called()

    def test_auto_fill_failure_does_not_fail_upload(self):
        svc = self._service()
        with mock.patch.dict(mcp_module.CONF, {"auto_fill_meta": True}), \
                mock.patch.object(mcp_module, "AutoFillService") as autofill_cls:
            instance = autofill_cls.return_value
            instance.async_mode.return_value = True
            instance.auto_fill_async.side_effect = RuntimeError("queue down")
            book_id = asyncio.run(svc._add_new_book_via_mcp(object(), ["/tmp/a.epub"], 2))
        self.assertEqual(book_id, 99)


if __name__ == "__main__":
    unittest.main()
