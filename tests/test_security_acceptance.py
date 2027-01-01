#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import hashlib
import hmac
import json
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest import mock

from webserver import loader
from webserver.base import anti_crawler, browser_fingerprint as fp_binding, captcha
from webserver.base.auth_security import login_rate_limiter
from webserver.base.captcha import builtin, geetest, tencent
from webserver.base.captcha.store import challenge_store, ticket_store
from webserver.handlers import security as security_module
from webserver.handlers import user as user_module
from webserver.handlers.security import SecurityVerify
from webserver.handlers.user import AccessCode, SignIn, SignUp, UserReset, UserResetConfirm
from webserver.handlers.wap import WapLogin


def _dict_setting(**values):
    return mock.patch.dict(loader.get_settings(), values)


def _unwrap(func, levels=1):
    for _ in range(levels):
        func = func.__closure__[0].cell_contents
    return func


class ArgHandler:
    def __init__(self, args, ip="1.2.3.4"):
        self.args = args
        self.request = SimpleNamespace(remote_ip=ip, path="/api/test", uri="/api/test", headers={})

    def get_argument(self, name, default=None, strip=True):
        value = self.args.get(name, default)
        return value.strip() if isinstance(value, str) and strip else value


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def read(self, limit=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ExternalCaptchaAcceptanceTest(unittest.TestCase):
    def setUp(self):
        ticket_store.clear()
        challenge_store.clear()

    def tearDown(self):
        ticket_store.clear()
        challenge_store.clear()

    def test_tencent_issue_config_and_verify_paths(self):
        secret = "tencent-secret"
        settings = dict(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="tencent",
            TENCENT_CAPTCHA_APP_ID="tencent-app",
            TENCENT_CAPTCHA_APP_SECRET_KEY=secret,
        )
        with _dict_setting(**settings):
            issued = captcha.issue("sign_in", "light")
            self.assertEqual(issued["err"], "ok")
            self.assertEqual(issued["config"]["appId"], "tencent-app")
            self.assertNotIn(secret, json.dumps(issued))
            self.assertNotIn("secret", json.dumps(issued["config"]).lower())

            missing = tencent.verify(ArgHandler({}), "1.2.3.4")
            self.assertEqual(missing, "captcha.required")

            handler = ArgHandler({"captcha_ticket": "t-1", "captcha_randstr": "r-1"})
            with mock.patch("urllib.request.urlopen", return_value=FakeResponse(200, b'{"response":"1"}')) as urlopen:
                self.assertIsNone(tencent.verify(handler, "1.2.3.4"))
                self.assertEqual(urlopen.call_count, 1)
            self.assertEqual(tencent.verify(handler, "1.2.3.4"), "captcha.expired")

            for body, expected in (
                (b'{"response":"0"}', "captcha.invalid"),
                (b"not-json", "captcha.unavailable"),
                (b"[]", "captcha.unavailable"),
            ):
                ticket_store.clear()
                handler = ArgHandler({"captcha_ticket": "t-2", "captcha_randstr": "r-2"})
                with mock.patch("urllib.request.urlopen", return_value=FakeResponse(200, body)):
                    self.assertEqual(tencent.verify(handler, "1.2.3.4"), expected)

            ticket_store.clear()
            handler = ArgHandler({"captcha_ticket": "t-3", "captcha_randstr": "r-3"})
            with mock.patch("urllib.request.urlopen", return_value=FakeResponse(500, b"{}")):
                self.assertEqual(tencent.verify(handler, "1.2.3.4"), "captcha.unavailable")

            ticket_store.clear()
            handler = ArgHandler({"captcha_ticket": "t-4", "captcha_randstr": "r-4"})
            with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timeout")):
                self.assertEqual(tencent.verify(handler, "1.2.3.4"), "captcha.unavailable")

        with _dict_setting(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="tencent",
            TENCENT_CAPTCHA_APP_ID="tencent-app",
            TENCENT_CAPTCHA_APP_SECRET_KEY="",
        ):
            handler = ArgHandler({"captcha_ticket": "t-5", "captcha_randstr": "r-5"})
            self.assertEqual(tencent.verify(handler, "1.2.3.4"), "captcha.unavailable")

        with _dict_setting(**settings):
            mismatch = ArgHandler({"captcha_provider": "geetest"})
            self.assertEqual(captcha.verify_request(mismatch, "sign_in")["err"], "captcha.expired")

    def test_external_provider_without_keys_falls_back_to_builtin(self):
        with _dict_setting(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="geetest",
            GEETEST_CAPTCHA_ID="",
            GEETEST_CAPTCHA_KEY="",
        ):
            self.assertTrue(captcha.provider_available())
            self.assertEqual(captcha.effective_provider(), "builtin")
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("7K2D")):
                issued = captcha.issue("sign_in", "light")
            self.assertEqual(issued["err"], "ok")
            self.assertEqual(issued["provider"], "builtin")
            handler = ArgHandler(
                {"captcha_provider": "builtin", "captcha_id": issued["id"], "captcha_code": "7k2d"}
            )
            with mock.patch.object(captcha, "audit_auth"):
                self.assertIsNone(captcha.verify_request(handler, "sign_in"))

        with _dict_setting(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="geetest",
            GEETEST_CAPTCHA_ID="geetest-id",
            GEETEST_CAPTCHA_KEY="geetest-secret",
        ):
            self.assertEqual(captcha.effective_provider(), "geetest")

    def test_geetest_issue_config_and_verify_paths(self):
        secret = "geetest-secret"
        settings = dict(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="geetest",
            GEETEST_CAPTCHA_ID="geetest-id",
            GEETEST_CAPTCHA_KEY=secret,
        )
        fields = {
            "captcha_lot_number": "lot-1",
            "captcha_output": "output-1",
            "captcha_pass_token": "pass-1",
            "captcha_gen_time": "1700000000",
        }
        with _dict_setting(**settings):
            issued = captcha.issue("sign_in", "light")
            self.assertEqual(issued["err"], "ok")
            self.assertEqual(issued["config"]["captchaId"], "geetest-id")
            self.assertIn("sdkUrl", issued["config"])
            self.assertNotIn(secret, json.dumps(issued))

            self.assertEqual(geetest.verify(ArgHandler({}), "1.2.3.4"), "captcha.required")

            handler = ArgHandler(fields)
            with mock.patch(
                "urllib.request.urlopen", return_value=FakeResponse(200, b'{"result":"success"}')
            ) as urlopen:
                self.assertIsNone(geetest.verify(handler, "1.2.3.4"))
                request = urlopen.call_args[0][0]
                self.assertIn("captcha_id=geetest-id", request.full_url)
                submitted = urllib.parse.parse_qs(request.data.decode("utf-8"))
                expected_sign = hmac.new(secret.encode("utf-8"), b"lot-1", hashlib.sha256).hexdigest()
                self.assertEqual(submitted["sign_token"][0], expected_sign)
            self.assertEqual(geetest.verify(handler, "1.2.3.4"), "captcha.expired")

            for body, expected in (
                (b'{"result":"fail"}', "captcha.invalid"),
                (b"not-json", "captcha.unavailable"),
                (b"[]", "captcha.unavailable"),
            ):
                ticket_store.clear()
                with mock.patch("urllib.request.urlopen", return_value=FakeResponse(200, body)):
                    self.assertEqual(geetest.verify(ArgHandler(fields), "1.2.3.4"), expected)

            ticket_store.clear()
            with mock.patch("urllib.request.urlopen", return_value=FakeResponse(500, b"{}")):
                self.assertEqual(geetest.verify(ArgHandler(fields), "1.2.3.4"), "captcha.unavailable")

            ticket_store.clear()
            with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timeout")):
                self.assertEqual(geetest.verify(ArgHandler(fields), "1.2.3.4"), "captcha.unavailable")

        with _dict_setting(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="geetest",
            GEETEST_CAPTCHA_ID="geetest-id",
            GEETEST_CAPTCHA_KEY="",
        ):
            self.assertEqual(geetest.verify(ArgHandler(fields), "1.2.3.4"), "captcha.unavailable")


class BuiltinAcceptanceTest(unittest.TestCase):
    def setUp(self):
        challenge_store.clear()
        login_rate_limiter.reset()
        builtin.reset_font_cache()

    def tearDown(self):
        challenge_store.clear()
        login_rate_limiter.reset()

    def test_builtin_wrong_missing_duplicate_and_scene_isolation(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("7K2D")):
                issued = captcha.issue("sign_in", "light")
            wrong = ArgHandler(
                {"captcha_provider": "builtin", "captcha_id": issued["id"], "captcha_code": "1111"}
            )
            self.assertEqual(captcha.verify_request(wrong, "sign_in")["err"], "captcha.invalid")
            reused = ArgHandler(
                {"captcha_provider": "builtin", "captcha_id": issued["id"], "captcha_code": "7K2D"}
            )
            self.assertEqual(captcha.verify_request(reused, "sign_in")["err"], "captcha.expired")

            with mock.patch.object(builtin.secrets, "choice", side_effect=list("9A3B")):
                issued = captcha.issue("reset_request", "dark")
            swapped = ArgHandler(
                {"captcha_provider": "builtin", "captcha_id": issued["id"], "captcha_code": "9A3B"}
            )
            self.assertEqual(captcha.verify_request(swapped, "reset_confirm")["err"], "captcha.expired")

            with mock.patch.object(builtin.secrets, "choice", side_effect=list("5C8E")):
                issued = captcha.issue("sign_in", "light")
            missing_code = ArgHandler(
                {"captcha_provider": "builtin", "captcha_id": issued["id"], "captcha_code": ""}
            )
            self.assertEqual(captcha.verify_request(missing_code, "sign_in")["err"], "captcha.required")

            with mock.patch.object(builtin.secrets, "choice", side_effect=list("6D4F")):
                issued = captcha.issue("sign_in", "light")
            ok = ArgHandler(
                {"captcha_provider": "builtin", "captcha_id": issued["id"], "captcha_code": "6d4f"}
            )
            self.assertIsNone(captcha.verify_request(ok, "sign_in"))

    def test_same_answer_render_varies_and_theme_differs(self):
        first = builtin.render_png("7K2D", "light")
        second = builtin.render_png("7K2D", "light")
        dark = builtin.render_png("7K2D", "dark")
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, dark)
        from io import BytesIO
        from PIL import Image

        self.assertEqual(Image.open(BytesIO(first)).size, (256, 96))

    def test_issue_rate_limit_rejects_after_threshold(self):
        handler = ArgHandler({}, ip="8.8.8.8")
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            for _ in range(30):
                login_rate_limiter.record_failure("captcha", "", "8.8.8.8")
            with mock.patch.object(captcha, "issue") as issue:
                result = captcha.issue_with_limit(handler, "sign_in", "light")
            self.assertEqual(result["err"], "auth.rate_limited")
            self.assertGreater(result["retry_after"], 0)
            issue.assert_not_called()


class SecurityVerifyAcceptanceTest(unittest.TestCase):
    def setUp(self):
        anti_crawler.reset_state()
        fp_binding.sec_pass_store().clear()

    def tearDown(self):
        anti_crawler.reset_state()
        fp_binding.sec_pass_store().clear()

    def _handler(self, args):
        handler = SecurityVerify.__new__(SecurityVerify)
        handler.request = SimpleNamespace(remote_ip="1.2.3.4", path="/api/security/verify", headers={})
        handler.current_user = None
        handler.get_argument = lambda name, default=None, strip=True: args.get(name, default)
        handler.written = None
        handler.write = lambda data: setattr(handler, "written", data)
        return handler

    def test_verify_failure_does_not_issue_sec_pass(self):
        handler = self._handler({})
        with mock.patch.object(captcha, "verify_request", return_value={"err": "captcha.invalid"}):
            with mock.patch.object(fp_binding, "issue_sec_pass") as issue:
                handler.post()
        self.assertEqual(handler.written["err"], "captcha.invalid")
        issue.assert_not_called()

    def test_config_reports_captcha_state(self):
        handler = security_module.SecurityConfig.__new__(security_module.SecurityConfig)
        handler.headers = {}
        handler.set_header = lambda key, value: handler.headers.__setitem__(key, value)
        handler.written = None
        handler.write = lambda data: setattr(handler, "written", data)
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            handler.get()
        self.assertEqual(handler.written["captcha"], {"enabled": True, "provider": "builtin"})
        self.assertEqual(handler.headers.get("Cache-Control"), "no-store")

    def test_verify_success_issues_sec_pass_and_sanitizes_next(self):
        valid_next = anti_crawler.encode_next_b64("/read/2?from=home")
        handler = self._handler({"next_b64": valid_next})
        with mock.patch.object(captcha, "verify_request", return_value=None):
            with mock.patch.object(anti_crawler, "mode", return_value="challenge"):
                with mock.patch.object(fp_binding, "issue_sec_pass") as issue:
                    handler.post()
        self.assertEqual(handler.written, {"err": "ok", "next": "/read/2?from=home"})
        issue.assert_called_once_with(handler, 0, "challenge")

        unsafe = self._handler({"next_b64": anti_crawler.encode_next_b64("https://evil.example/x")})
        with mock.patch.object(captcha, "verify_request", return_value=None):
            with mock.patch.object(anti_crawler, "mode", return_value="monitor"):
                with mock.patch.object(fp_binding, "issue_sec_pass"):
                    unsafe.post()
        self.assertEqual(unsafe.written["next"], "/")


class AuthEntryAcceptanceTest(unittest.TestCase):
    def setUp(self):
        login_rate_limiter.reset()

    def tearDown(self):
        login_rate_limiter.reset()

    def _handler(self, cls, args, session=None):
        handler = cls.__new__(cls)
        handler.request = SimpleNamespace(remote_ip="1.2.3.4", headers={}, body=b"{}")
        handler.sqlite_session = session or mock.MagicMock()
        handler.get_argument = lambda name, default=None, strip=True: args.get(name, default)
        handler.redirected = None
        handler.redirect = lambda url: setattr(handler, "redirected", url)
        handler.set_secure_cookie = lambda *args, **kwargs: None
        handler.clear_refresh_cookie = lambda: None
        return handler

    def test_signin_captcha_failure_stops_before_user_query(self):
        handler = self._handler(SignIn, {"username": "alice", "password": "secret123"})
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(user_module.captcha, "verify_request", return_value={"err": "captcha.invalid"}):
                result = _unwrap(SignIn.post)(handler)
        self.assertEqual(result["err"], "captcha.invalid")
        handler.sqlite_session.query.assert_not_called()

    def test_signup_captcha_failure_stops_before_user_query(self):
        handler = self._handler(
            SignUp,
            {"email": "a@example.com", "nickname": "A", "username": "alice", "password": "secret123"},
        )
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin", ALLOW_REGISTER=True):
            with mock.patch.object(user_module.feature_modules, "module_enabled", return_value=True):
                with mock.patch.object(
                    user_module.captcha, "verify_request", return_value={"err": "captcha.required"}
                ):
                    result = asyncio.run(_unwrap(SignUp.post)(handler))
        self.assertEqual(result["err"], "captcha.required")
        handler.sqlite_session.query.assert_not_called()

    def test_reset_request_captcha_failure_stops_before_user_query(self):
        handler = self._handler(UserReset, {"email": "a@example.com", "username": "alice"})
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(user_module.captcha, "verify_request", return_value={"err": "captcha.invalid"}):
                result = asyncio.run(_unwrap(UserReset.post)(handler))
        self.assertEqual(result["err"], "captcha.invalid")
        handler.sqlite_session.query.assert_not_called()

    def test_reset_confirm_captcha_failure_stops_before_token_lookup(self):
        handler = self._handler(
            UserResetConfirm,
            {"token": "tok", "password": "newpass123", "password2": "newpass123"},
        )
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(user_module.captcha, "verify_request", return_value={"err": "captcha.invalid"}):
                with mock.patch.object(user_module.Reader, "get_by_reset_token") as lookup:
                    result = _unwrap(UserResetConfirm.post)(handler)
        self.assertEqual(result["err"], "captcha.invalid")
        lookup.assert_not_called()

    def test_wap_captcha_failure_redirects_before_user_query(self):
        handler = self._handler(WapLogin, {"username": "alice", "password": "secret123"})
        handler._safe_next = lambda: "/wap"
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            from webserver.handlers import wap as wap_module

            with mock.patch.object(wap_module.captcha, "verify_request", return_value={"err": "captcha.invalid"}):
                handler.post()
        self.assertIn("err=captcha", handler.redirected)
        handler.sqlite_session.query.assert_not_called()

    def test_access_captcha_failure_stops_before_invite_check(self):
        handler = self._handler(AccessCode, {"invite_code": "open-sesame"})
        handler.mark_invited = mock.Mock()
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin", INVITE_CODE="open-sesame"):
            with mock.patch.object(
                user_module.captcha, "verify_request", return_value={"err": "captcha.invalid"}
            ) as verify:
                result = _unwrap(AccessCode.post)(handler)
        self.assertEqual(result["err"], "captcha.invalid")
        verify.assert_called_once_with(handler, "access")
        handler.mark_invited.assert_not_called()

    def test_access_form_submit_with_captcha(self):
        handler = self._handler(AccessCode, {"invite_code": "open-sesame"})
        handler.request.headers = {"Content-Type": "application/x-www-form-urlencoded"}
        handler.mark_invited = mock.Mock()
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin", INVITE_CODE="open-sesame"):
            with mock.patch.object(user_module.captcha, "verify_request", return_value=None):
                result = _unwrap(AccessCode.post)(handler)
        self.assertEqual(result["err"], "ok")
        handler.mark_invited.assert_called_once()


if __name__ == "__main__":
    unittest.main()
