#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import base64
import datetime
import hashlib
import json
import os
import re
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import loader, models
from webserver.base.auth_security import (
    LoginRateLimiter,
    PasswordVerifyResult,
    hash_password,
    verify_password,
)
from webserver.models import Reader


class PasswordHashTest(unittest.TestCase):
    def test_new_hash_is_self_describing_bcrypt(self):
        encoded = hash_password("secret123", rounds=4)
        self.assertTrue(encoded.startswith("bcrypt$4$"))
        result = verify_password("secret123", encoded, "__bcrypt__")
        self.assertTrue(result.ok)
        self.assertFalse(result.needs_upgrade)
        self.assertFalse(verify_password("wrong", encoded, "__bcrypt__").ok)

    def test_legacy_sha256_verifies_and_needs_upgrade(self):
        salt = "NaCl"
        p1 = hashlib.sha256(b"secret123").hexdigest()
        stored = hashlib.sha256((salt + p1).encode()).hexdigest()
        result = verify_password("secret123", stored, salt)
        self.assertEqual(result, PasswordVerifyResult(True, True))
        self.assertFalse(verify_password("bad", stored, salt).ok)

    def test_historical_bcrypt_upgrades_cost(self):
        import bcrypt

        old = bcrypt.hashpw(b"secret123", bcrypt.gensalt(rounds=4)).decode()
        with mock.patch("webserver.base.auth_security.password_rounds", return_value=12):
            result = verify_password("secret123", old, "__bcrypt__")
        self.assertTrue(result.ok)
        self.assertTrue(result.needs_upgrade)

    def test_corrupt_hash_fails_closed(self):
        for stored, salt in (("", "salt"), ("bcrypt$bad$x", "__bcrypt__"), ("bcrypt$04$!", "__bcrypt__"), ("not-a-bcrypt-hash", "__bcrypt__"), (None, None)):
            self.assertFalse(verify_password("secret123", stored, salt).ok)


class CookieSecretTest(unittest.TestCase):
    def test_default_secret_replaced_and_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = {"cookie_secret": "cookie_secret", "settings_path": tmp}
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MYBOOKS_COOKIE_SECRET", None)
                secret = loader.ensure_cookie_secret(settings)
            self.assertGreaterEqual(len(secret), 32)
            self.assertEqual(settings["cookie_secret"], secret)
            self.assertNotEqual(secret, "cookie_secret")
            with open(os.path.join(tmp, "cookie_secret.key"), encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), secret)
            restarted = {"cookie_secret": "cookie_secret", "settings_path": tmp}
            self.assertEqual(loader.ensure_cookie_secret(restarted), secret)

    def test_uuid1_secret_replaced_but_strong_existing_value_kept(self):
        import uuid

        with tempfile.TemporaryDirectory() as tmp:
            weak_uuid = str(uuid.uuid1())
            settings = {"cookie_secret": weak_uuid, "settings_path": tmp}
            with mock.patch.dict(os.environ, {}, clear=True):
                replaced = loader.ensure_cookie_secret(settings)
            self.assertNotEqual(replaced, weak_uuid)
            strong = "x" * 43
            settings = {"cookie_secret": strong, "settings_path": tmp}
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(loader.ensure_cookie_secret(settings), replaced)

    def test_environment_overrides_without_persisting(self):
        settings = {"cookie_secret": "cookie_secret", "settings_path": "/not-used"}
        with mock.patch.dict(os.environ, {"MYBOOKS_COOKIE_SECRET": "env-secret"}):
            self.assertEqual(loader.ensure_cookie_secret(settings, persist=False), "env-secret")


class RateLimiterTest(unittest.TestCase):
    def test_account_and_ip_limits_and_success_reset(self):
        now = [100.0]
        limiter = LoginRateLimiter(
            policies={"web": type("P", (), {"account_limit": 3, "ip_limit": 10, "window_seconds": 60, "lock_seconds": 120})()},
            clock=lambda: now[0],
        )
        self.assertFalse(limiter.record_failure("web", "alice", "1.1.1.1").blocked)
        self.assertFalse(limiter.record_failure("web", "alice", "1.1.1.1").blocked)
        blocked = limiter.record_failure("web", "alice", "1.1.1.1")
        self.assertTrue(blocked.blocked)
        self.assertGreater(blocked.retry_after, 0)
        self.assertTrue(limiter.check("web", "alice", "1.1.1.1").blocked)
        self.assertFalse(limiter.check("web", "bob", "2.2.2.2").blocked)
        limiter.record_success("web", "alice", "1.1.1.1")
        self.assertFalse(limiter.check("web", "alice", "1.1.1.1").blocked)

    def test_ip_limit_catches_username_rotation(self):
        limiter = LoginRateLimiter(
            policies={"web": type("P", (), {"account_limit": 100, "ip_limit": 2, "window_seconds": 60, "lock_seconds": 60})()},
            clock=lambda: 100.0,
        )
        limiter.record_failure("web", "a", "1.1.1.1")
        self.assertTrue(limiter.record_failure("web", "b", "1.1.1.1").blocked)
        self.assertTrue(limiter.check("web", "c", "1.1.1.1").blocked)

    def test_window_expires(self):
        now = [0.0]
        limiter = LoginRateLimiter(
            policies={"web": type("P", (), {"account_limit": 1, "ip_limit": 10, "window_seconds": 10, "lock_seconds": 5})()},
            clock=lambda: now[0],
        )
        self.assertTrue(limiter.record_failure("web", "a", "ip").blocked)
        now[0] = 6
        self.assertFalse(limiter.check("web", "a", "ip").blocked)
        now[0] = 11
        self.assertFalse(limiter.check("web", "a", "ip").blocked)


class ReaderAuthModelTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        models.Base.metadata.create_all(self.engine)
        models.bind_session(scoped_session(sessionmaker(bind=self.engine)))
        self.session = Reader._session()
        self.user = Reader(username="alice", email="alice@example.com", active=True, permission="")
        self.user.set_secure_password("secret123")
        self.session.add(self.user)
        self.session.commit()

    def tearDown(self):
        self.session.rollback()
        self.session.close()
        self.engine.dispose()

    def test_login_upgrade_persists_bcrypt(self):
        salt = "salt"
        p1 = hashlib.sha256(b"secret123").hexdigest()
        self.user.salt = salt
        self.user.password = hashlib.sha256((salt + p1).encode()).hexdigest()
        self.session.commit()
        verified = self.user.verify_password("secret123")
        self.assertTrue(verified.needs_upgrade)
        self.assertTrue(self.user.upgrade_password("secret123"))
        self.session.expire_all()
        user = self.session.get(Reader, self.user.id)
        self.assertTrue(user.password.startswith("bcrypt$"))
        self.assertFalse(user.verify_password("secret123").needs_upgrade)

    def test_reset_token_is_hashed_single_use_and_expiring(self):
        raw = self.user.issue_password_reset(ttl_minutes=30)
        self.assertNotIn(raw, self.user.reset_token_hash)
        self.assertEqual(self.user.reset_token_hash, Reader.hash_reset_token(raw))
        self.assertTrue(self.user.password_reset_valid(raw))
        self.assertFalse(self.user.password_reset_valid(raw + "x"))
        self.assertTrue(self.user.complete_password_reset(raw, "newpass456"))
        self.session.expire_all()
        self.assertFalse(self.user.password_reset_valid(raw))
        self.assertFalse(self.user.complete_password_reset(raw, "other789"))
        self.assertTrue(self.user.verify_password("newpass456").ok)
        self.assertEqual(self.user.auth_version, 1)

    def test_new_request_invalidates_old_token(self):
        old = self.user.issue_password_reset()
        new = self.user.issue_password_reset()
        self.assertFalse(self.user.password_reset_valid(old))
        self.assertTrue(self.user.password_reset_valid(new))

    def test_expired_token_rejected(self):
        raw = self.user.issue_password_reset()
        self.user.reset_expires_at = datetime.datetime.now() - datetime.timedelta(seconds=1)
        self.session.commit()
        self.assertFalse(self.user.complete_password_reset(raw, "newpass456"))
        self.assertTrue(self.user.verify_password("secret123").ok)

    def test_auth_version_increments_on_password_change(self):
        version = self.user.auth_version
        self.user.set_secure_password("newpass456")
        self.user.save()
        self.assertEqual(self.user.auth_version, version + 1)

    def test_active_code_uses_bcrypt_hash_not_constant_salt(self):
        import datetime as dt

        self.user.create_time = dt.datetime(2026, 1, 2, 3, 4, 5)
        code = self.user.get_active_code()
        p1 = hashlib.sha256(b"2026-01-02 03:04:05").hexdigest()
        time_only = hashlib.sha256(p1.encode()).hexdigest()
        self.assertNotEqual(code, time_only)
        self.assertEqual(code, self.user.get_active_code())


class ReaderAuthMigrationTest(unittest.TestCase):
    def test_missing_columns_and_index_added_idempotently(self):
        engine = create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE readers (id INTEGER PRIMARY KEY, username VARCHAR(200))"))
        models.ensure_new_tables(engine)
        columns = {c["name"] for c in inspect(engine).get_columns("readers")}
        expected = {"auth_version", "reset_token_hash", "reset_expires_at", "reset_used_at", "reset_requested_at"}
        self.assertTrue(expected.issubset(columns))
        models.ensure_new_tables(engine)
        indexes = inspect(engine).get_indexes("readers")
        self.assertTrue(any(i["name"] == "ix_readers_reset_token_hash" for i in indexes))
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO readers (username, auth_version) VALUES ('alice', 3)"))
            value = conn.execute(text("SELECT auth_version FROM readers")).scalar()
        self.assertEqual(value, 3)
        engine.dispose()


class FakeRequest:
    remote_ip = "127.0.0.1"
    headers = {}

    def __init__(self):
        self.cookies = {}


class FakeBase:
    def __init__(self, session):
        self.sqlite_session = session
        self.request = FakeRequest()
        self.cookies = {}
        self.cookies_cache = {}

    def set_secure_cookie(self, key, value, **kwargs):
        self.cookies[key] = value

    def get_secure_cookie(self, key):
        return self.cookies.get(key)


class AuthenticationEntryTest(unittest.TestCase):
    def setUp(self):
        models.bind_session(scoped_session(sessionmaker(bind=create_engine("sqlite://"))))
        engine = Reader._session().get_bind()
        models.Base.metadata.create_all(engine)
        self.session = Reader._session()
        self.user = Reader(username="alice", email="alice@example.com", active=True, permission="")
        self.user.set_secure_password("secret123")
        self.session.add(self.user)
        self.session.commit()
        from webserver.base.auth_security import login_rate_limiter

        login_rate_limiter.reset()
        self.limiter = login_rate_limiter

    def tearDown(self):
        self.session.close()
        self.limiter.reset()

    def _handler(self, cls):
        handler = cls.__new__(cls)
        handler.sqlite_session = self.session
        handler.request = FakeRequest()
        handler.cookies_cache = {}
        handler.written = None
        handler.finished = False
        handler.set_header = lambda *args: None
        handler.write = lambda data: setattr(handler, "written", data)
        handler.finish = lambda: setattr(handler, "finished", True)
        handler.set_status = lambda code: setattr(handler, "status", code)
        handler.clear_refresh_cookie = lambda: None
        handler.set_secure_cookie = lambda *args, **kwargs: None
        handler.add_msg = lambda *args: None
        return handler

    def test_web_login_rejects_unknown_user_with_same_error_and_migrates_hash(self):
        from webserver.handlers.user import SignIn

        handler = self._handler(SignIn)
        handler.get_argument = lambda name, default=None, strip=True: {"username": "missing", "password": "x"}.get(name, default)
        result = SignIn.post.__closure__[0].cell_contents(handler)
        self.assertEqual(result["err"], "params.invalid")

        salt = "salt"
        p1 = hashlib.sha256(b"secret123").hexdigest()
        self.user.salt = salt
        self.user.password = hashlib.sha256((salt + p1).encode()).hexdigest()
        self.session.commit()
        handler = self._handler(SignIn)
        values = {"username": "alice", "password": "secret123"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        with mock.patch.object(SignIn, "login_user") as login:
            result = SignIn.post.__closure__[0].cell_contents(handler)
        self.assertEqual(result["err"], "ok")
        login.assert_called_once()
        self.session.expire_all()
        self.assertTrue(self.session.get(Reader, self.user.id).password.startswith("bcrypt$"))

    def test_web_login_locks_after_failures(self):
        from webserver.handlers.user import SignIn
        from webserver.base.auth_security import POLICIES

        handler = self._handler(SignIn)
        values = {"username": "alice", "password": "wrong"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        for _ in range(POLICIES["web"].account_limit - 1):
            result = SignIn.post.__closure__[0].cell_contents(handler)
            self.assertEqual(result["err"], "params.invalid")
        result = SignIn.post.__closure__[0].cell_contents(handler)
        self.assertEqual(result["err"], "auth.rate_limited")
        self.assertGreater(result["retry_after"], 0)
        values["password"] = "secret123"
        result = SignIn.post.__closure__[0].cell_contents(handler)
        self.assertEqual(result["err"], "auth.rate_limited")

    def test_basic_auth_uses_rate_limit_and_upgrade(self):
        from webserver.handlers.base import BaseHandler

        handler = self._handler(BaseHandler)
        header = "Basic " + base64.b64encode(b"alice:secret123").decode()
        handler.request.headers = {"Authorization": header}
        handler.mark_invited = lambda: None
        with mock.patch.object(BaseHandler, "login_user") as login:
            self.assertTrue(handler.process_auth_header())
        login.assert_called_once()

    def test_webdav_authenticates_and_rejects_bad_password(self):
        from webserver.webdav.auth import MyBooksDomainController

        controller = MyBooksDomainController.__new__(MyBooksDomainController)
        controller.sqlite_session = lambda: self.session
        environ = {"REMOTE_ADDR": "127.0.0.1"}
        self.assertTrue(controller.basic_auth_user("books", "alice", "secret123", environ))
        self.assertFalse(controller.basic_auth_user("books", "alice", "bad", environ))

    def test_mcp_login_and_token_revocation(self):
        from webserver.mcp.mcp_service import MCPService

        service = MCPService.__new__(MCPService)
        service.base_handler = SimpleNamespace(sqlite_session=self.session, request=FakeRequest())
        service.authenticated_tokens = {}
        service.TOKEN_EXPIRE_HOURS = 24
        service.token = None
        import asyncio

        result = asyncio.run(service.login({"username": "alice", "password": "secret123"}))
        payload = json.loads(result[0].text)
        self.assertEqual(payload["status"], "success")
        token = payload["token"]
        self.assertIsNotNone(service._validate_token(token))
        bad = asyncio.run(service.login({"username": "alice", "password": "wrong"}))
        self.assertEqual(json.loads(bad[0].text)["status"], "error")
        self.assertIsNotNone(service._validate_token(token))
        self.user.increment_auth_version()
        self.user.save()
        self.assertIsNone(service._validate_token(token))

    def test_mcp_static_token_still_checks_user_state(self):
        from webserver.mcp.mcp_service import MCPService

        service = MCPService.__new__(MCPService)
        service.base_handler = SimpleNamespace(sqlite_session=self.session)
        service.authenticated_tokens = {"static-token": {"user_id": self.user.id, "username": "alice", "static": True, "expires_at": time.time() + 3600}}
        self.assertIsNotNone(service._validate_token("static-token"))
        self.user.active = False
        self.user.save()
        self.assertIsNone(service._validate_token("static-token"))

    def test_mcp_token_for_deleted_user_is_revoked_without_error(self):
        from webserver.mcp.mcp_service import MCPService

        service = MCPService.__new__(MCPService)
        service.base_handler = SimpleNamespace(sqlite_session=self.session)
        service.authenticated_tokens = {"deleted-token": {"user_id": 99999, "username": "gone", "auth_version": 0, "expires_at": time.time() + 3600}}
        self.assertIsNone(service._validate_token("deleted-token"))
        self.assertNotIn("deleted-token", service.authenticated_tokens)

    def test_reset_request_confirm_and_reuse(self):
        from webserver.handlers.user import UserReset, UserResetConfirm
        from webserver.services.mail import MailService

        handler = self._handler(UserReset)
        values = {"username": "alice", "email": "alice@example.com"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        sent = []
        with mock.patch.object(MailService, "do_send_mail", side_effect=lambda *args: sent.append(args)):
            result = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
        self.assertEqual(result["err"], "ok")
        self.assertEqual(len(sent), 1)
        body = sent[0][3]
        match = re.search(r"/reset-password\?token=([A-Za-z0-9_\-]+)", body)
        self.assertIsNotNone(match)
        token = match.group(1)
        self.assertNotIn(token, self.user.password)

        confirm = self._handler(UserResetConfirm)
        values = {"token": token, "password": "newpass456", "password2": "newpass456"}
        confirm.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        result = UserResetConfirm.post.__closure__[0].cell_contents(confirm)
        self.assertEqual(result["err"], "ok")
        self.assertTrue(self.user.verify_password("newpass456").ok)
        result = UserResetConfirm.post.__closure__[0].cell_contents(confirm)
        self.assertEqual(result["err"], "reset.token_invalid")

    def test_reset_unknown_account_same_response(self):
        from webserver.handlers.user import UserReset

        handler = self._handler(UserReset)
        values = {"username": "nobody", "email": "nobody@example.com"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        with mock.patch("webserver.handlers.user.verify_dummy_password"):
            result = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
        self.assertEqual(result["err"], "ok")
        self.assertEqual(result["msg"], UserReset.RESET_RESPONSE)

    def test_reset_mail_failure_clears_token_and_allows_retry(self):
        from webserver.handlers.user import UserReset
        from webserver.services.mail import MailService

        handler = self._handler(UserReset)
        values = {"username": "alice", "email": "alice@example.com"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        with mock.patch.object(MailService, "do_send_mail", side_effect=RuntimeError("smtp down")):
            result = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
        self.assertEqual(result["err"], "mail.send_failed")
        self.session.expire_all()
        self.assertFalse(self.user.reset_token_hash)
        self.assertIsNone(self.user.reset_requested_at)
        with mock.patch.object(MailService, "do_send_mail"):
            result = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
        self.assertEqual(result["err"], "ok")

    def test_stale_mail_failure_does_not_clear_newer_token(self):
        from webserver.handlers.user import UserReset
        from webserver.services.mail import MailService

        handler = self._handler(UserReset)
        values = {"username": "alice", "email": "alice@example.com"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        original_commit = self.session.commit
        calls = [0]

        def fail_first_commit():
            calls[0] += 1
            if calls[0] == 1:
                raise RuntimeError("commit lost")
            return original_commit()

        with mock.patch.object(MailService, "do_send_mail"):
            with mock.patch.object(self.session, "commit", side_effect=fail_first_commit):
                result = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
        self.assertEqual(result["err"], "db.error")

        raw_new = self.user.issue_password_reset()
        new_hash = self.user.reset_token_hash
        self.assertTrue(self.user.password_reset_valid(raw_new))
        self.assertFalse(self.user.revoke_password_reset(mark_used=False, expected_hash="stale-hash"))
        self.assertEqual(self.user.reset_token_hash, new_hash)
        self.assertTrue(self.user.password_reset_valid(raw_new))

    def test_reset_retry_interval_uses_uniform_response(self):
        from webserver.handlers.user import UserReset
        from webserver.services.mail import MailService

        handler = self._handler(UserReset)
        values = {"username": "alice", "email": "alice@example.com"}
        handler.get_argument = lambda name, default=None, strip=True: values.get(name, default)
        with mock.patch.object(MailService, "do_send_mail"):
            first = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
            second = asyncio.run(UserReset.post.__closure__[0].cell_contents(handler))
        self.assertEqual(first["err"], "ok")
        self.assertEqual(second["err"], "ok")
        self.assertEqual(second["msg"], UserReset.RESET_RESPONSE)


class SessionVersionTest(unittest.TestCase):
    def setUp(self):
        models.bind_session(scoped_session(sessionmaker(bind=create_engine("sqlite://"))))
        models.Base.metadata.create_all(Reader._session().get_bind())
        self.session = Reader._session()
        self.user = Reader(username="alice", active=True, permission="")
        self.user.set_secure_password("secret123")
        self.session.add(self.user)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def _handler(self):
        from webserver.handlers.base import BaseHandler

        handler = BaseHandler.__new__(BaseHandler)
        handler.sqlite_session = self.session
        handler.request = FakeRequest()
        handler.cookies_cache = {}
        return handler

    def test_refresh_token_contains_and_checks_auth_version(self):
        from webserver.handlers.base import BaseHandler

        handler = self._handler()
        token = handler._refresh_token_value(self.user)
        self.assertEqual(token.split(":")[1], "0")
        with mock.patch("tornado.web.RequestHandler.get_secure_cookie", return_value=token.encode()):
            self.assertIsNotNone(BaseHandler.user_from_refresh_cookie(handler))
        self.user.increment_auth_version()
        self.user.save()
        with mock.patch("tornado.web.RequestHandler.get_secure_cookie", return_value=token.encode()):
            self.assertIsNone(BaseHandler.user_from_refresh_cookie(handler))

    def test_cookie_session_rejected_after_password_change(self):
        handler = self._handler()
        values = {"user_id": str(self.user.id), "auth_version": "0", "lt": str(int(time.time()))}
        handler.get_secure_cookie = lambda key: values.get(key)
        self.assertEqual(handler.user_id(), self.user.id)
        self.user.set_secure_password("newpass456")
        self.user.save()
        self.assertIsNone(handler.user_id())

    def test_cookie_session_rejected_when_disabled_or_login_revoked(self):
        handler = self._handler()
        values = {"user_id": str(self.user.id), "auth_version": "0", "lt": str(int(time.time()))}
        handler.get_secure_cookie = lambda key: values.get(key)
        self.user.active = False
        self.user.save()
        self.assertIsNone(handler.user_id())
        self.user.active = True
        self.user.permission = "L"
        self.user.save()
        self.assertIsNone(handler.user_id())

    def test_admin_impersonation_requires_active_admin(self):
        from webserver.handlers.base import BaseHandler

        target = Reader(username="bob", active=True, permission="")
        target.set_secure_password("secret123")
        self.user.admin = True
        self.session.add(target)
        self.session.commit()
        handler = self._handler()
        handler.admin_user = None
        values = {
            "user_id": str(target.id),
            "auth_version": "0",
            "lt": str(int(time.time())),
            "admin_id": str(self.user.id),
            "admin_auth_version": "0",
        }
        handler.get_secure_cookie = lambda key: values.get(key)
        handler.current_user = handler.get_current_user()
        self.assertIsNotNone(handler.current_user)
        self.assertTrue(handler.is_admin())
        self.user.active = False
        self.session.commit()
        handler.admin_user = None
        handler.current_user = handler.get_current_user()
        self.assertFalse(handler.is_admin())

    def test_admin_update_increments_version_for_disable_and_login_revoke(self):
        from webserver.handlers.admin import AdminUsers

        target = Reader(username="bob", active=True, permission="")
        target.set_secure_password("secret123")
        self.session.add(target)
        self.session.commit()
        handler = AdminUsers.__new__(AdminUsers)
        handler.sqlite_session = self.session
        handler.request = FakeRequest()
        handler.admin_user = self.user
        handler.user_id = lambda: self.user.id
        original = AdminUsers.post.__closure__[0].cell_contents.__closure__[0].cell_contents

        handler.request.body = json.dumps({"id": target.id, "active": False}).encode()
        result = original(handler)
        self.assertEqual(result["err"], "ok")
        self.assertEqual(target.auth_version, 1)

        target.active = True
        target.auth_version = 0
        self.session.commit()
        handler.request.body = json.dumps({"id": target.id, "permission": "L"}).encode()
        result = original(handler)
        self.assertEqual(result["err"], "ok")
        self.assertEqual(target.auth_version, 1)

        handler.request.body = json.dumps({"id": target.id, "password": "newpass456"}).encode()
        result = original(handler)
        self.assertEqual(result["err"], "ok")
        self.assertEqual(target.auth_version, 2)
        self.assertTrue(target.verify_password("newpass456").ok)


if __name__ == "__main__":
    unittest.main()
