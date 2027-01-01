#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import base64
import io
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from tornado import web

from webserver import loader, models
from webserver.base import anti_crawler, browser_fingerprint as fp_binding, captcha
from webserver.base.auth_security import login_rate_limiter
from webserver.base.bounded_store import BoundedTTLStore, StoreFullError
from webserver.base.captcha import builtin
from webserver.base.captcha.store import challenge_store, ticket_store
from webserver.handlers import security as security_module
from webserver.handlers.base import BaseHandler
from webserver.models import Reader


def _dict_setting(**values):
    return mock.patch.dict(loader.get_settings(), values)


class ArgHandler:
    def __init__(self, args, ip="1.2.3.4", headers=None):
        self.args = args
        self.request = SimpleNamespace(
            remote_ip=ip,
            headers=headers or {},
            path="/api/test",
            uri="/api/test",
            cookies={},
        )

    def get_argument(self, name, default=None, strip=True):
        value = self.args.get(name, default)
        return value.strip() if isinstance(value, str) and strip else value


class GuardHandler(ArgHandler):
    def __init__(self, path="/api/books", ip="9.9.9.9", headers=None, current_user=None):
        super().__init__({}, ip=ip, headers=headers)
        self.request.path = path
        self.request.uri = path
        self.current_user = current_user
        self._device_auth = False
        self._login_via_token = False
        self.cookies = {}
        self.status = None
        self.headers = {}
        self.written = None
        self.redirected = None
        self.cleared = []

    def get_secure_cookie(self, name):
        return self.cookies.get(name)

    def set_secure_cookie(self, name, value, **kwargs):
        self.cookies[name] = value

    def clear_cookie(self, name, *args, **kwargs):
        self.cleared.append(name)
        self.cookies.pop(name, None)

    def set_status(self, status):
        self.status = status

    def set_header(self, name, value):
        self.headers[name] = value

    def write(self, data):
        self.written = data

    def redirect(self, url):
        self.redirected = url


class CaptchaBuiltinTest(unittest.TestCase):
    def setUp(self):
        challenge_store.clear()
        ticket_store.clear()
        login_rate_limiter.reset()
        builtin.reset_font_cache()

    def tearDown(self):
        challenge_store.clear()
        ticket_store.clear()
        login_rate_limiter.reset()
        builtin.reset_font_cache()

    def test_fonts_present_and_render_png(self):
        self.assertTrue(builtin.fonts_available())
        self.assertTrue(captcha.startup_check())
        self.assertTrue(os.access(os.path.join(builtin.FONT_DIR, "OFL.txt"), os.R_OK))
        png = builtin.render_png("7K2D", "light")
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        from PIL import Image

        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.size, (256, 96))
        dark = builtin.render_png("7K2D", "dark")
        self.assertNotEqual(png, dark)

    def test_issue_one_time_verification(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("7K2D")):
                result = captcha.issue("sign_in", "light")
            self.assertEqual(result["err"], "ok")
            self.assertEqual(result["provider"], "builtin")
            self.assertTrue(result["image"].startswith("data:image/png;base64,"))
            decoded = base64.b64decode(result["image"].split(",", 1)[1])
            self.assertTrue(decoded.startswith(b"\x89PNG"))
            challenge_id = result["id"]
            self.assertEqual(builtin.verify("sign_in", challenge_id, "XXXX"), "captcha.invalid")
            self.assertEqual(builtin.verify("sign_in", challenge_id, "7K2D"), "captcha.expired")
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("9ABC")):
                second = captcha.issue("reset_confirm", "dark")
            self.assertIsNone(builtin.verify("reset_confirm", second["id"], "9abc"))
            self.assertEqual(builtin.verify("reset_confirm", second["id"], "9ABC"), "captcha.expired")

    def test_challenge_ttl_expiry(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("3MNP")):
                result = captcha.issue("sign_in", "light")
            with mock.patch("webserver.base.captcha.builtin.time.time", return_value=time.time() + 3600):
                self.assertEqual(builtin.verify("sign_in", result["id"], "3MNP"), "captcha.expired")

    def test_scene_mismatch_consumes_challenge(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("5XYZ")):
                result = captcha.issue("sign_in", "light")
            self.assertEqual(builtin.verify("sign_up", result["id"], "5XYZ"), "captcha.expired")
            self.assertEqual(builtin.verify("sign_in", result["id"], "5XYZ"), "captcha.expired")

    def test_font_missing_fails_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(builtin, "FONT_DIR", tmp):
                builtin.reset_font_cache()
                with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
                    result = captcha.issue("sign_in", "light")
                self.assertEqual(result["err"], "captcha.unavailable")
                self.assertFalse(captcha.provider_available())


class CaptchaVerifyRequestTest(unittest.TestCase):
    def setUp(self):
        challenge_store.clear()
        login_rate_limiter.reset()
        builtin.reset_font_cache()

    def tearDown(self):
        challenge_store.clear()
        login_rate_limiter.reset()

    def test_disabled_skips_reads(self):
        handler = SimpleNamespace(request=SimpleNamespace(remote_ip="1.1.1.1"))
        with _dict_setting(ENABLE_CAPTCHA=False):
            self.assertIsNone(captcha.verify_request(handler, "sign_in"))
        from webserver.handlers.base import LOGIN_GATE_ALLOW_EXACT

        for path in ("/api/captcha/new", "/api/security/probe", "/api/security/verify"):
            self.assertIn(path, LOGIN_GATE_ALLOW_EXACT)

    def test_provider_mismatch_and_required(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            mismatch = ArgHandler({"captcha_provider": "tencent"})
            result = captcha.verify_request(mismatch, "sign_in")
            self.assertEqual(result["err"], "captcha.expired")
            missing = ArgHandler({"captcha_provider": "builtin"})
            result = captcha.verify_request(missing, "sign_in")
            self.assertEqual(result["err"], "captcha.required")

    def test_verify_success_and_failure_audit(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("7K2D")):
                issued = captcha.issue("sign_in", "light")
            wrong = ArgHandler(
                {
                    "captcha_provider": "builtin",
                    "captcha_id": issued["id"],
                    "captcha_code": "1111",
                }
            )
            with mock.patch.object(captcha, "audit_auth") as audit:
                result = captcha.verify_request(wrong, "sign_in")
            self.assertEqual(result["err"], "captcha.invalid")
            self.assertEqual(audit.call_args[0][0], "CAPTCHA_FAILED")
            with mock.patch.object(builtin.secrets, "choice", side_effect=list("7K2D")):
                issued = captcha.issue("sign_in", "light")
            right = ArgHandler(
                {
                    "captcha_provider": "builtin",
                    "captcha_id": issued["id"],
                    "captcha_code": "7k2d",
                }
            )
            with mock.patch.object(captcha, "audit_auth") as audit:
                self.assertIsNone(captcha.verify_request(right, "sign_in"))
            self.assertEqual(audit.call_args[0][0], "CAPTCHA_PASSED")

    def test_rate_limited_blocks_verify_before_provider(self):
        for _ in range(30):
            login_rate_limiter.record_failure("captcha", "", "1.2.3.4")
        handler = ArgHandler({"captcha_provider": "builtin"}, ip="1.2.3.4")
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(builtin, "verify") as verify:
                with mock.patch.object(captcha, "audit_auth") as audit:
                    result = captcha.verify_request(handler, "sign_in")
        self.assertEqual(result["err"], "auth.rate_limited")
        self.assertGreater(result["retry_after"], 0)
        verify.assert_not_called()
        self.assertEqual(audit.call_args[0][0], "AUTH_RATE_LIMITED")

    def test_issue_with_limit_shared_by_wap(self):
        for _ in range(30):
            login_rate_limiter.record_failure("captcha", "", "1.2.3.4")
        handler = ArgHandler({}, ip="1.2.3.4")
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="builtin"):
            with mock.patch.object(captcha, "issue") as issue:
                result = captcha.issue_with_limit(handler, "sign_in", "light")
            self.assertEqual(result["err"], "auth.rate_limited")
            issue.assert_not_called()
            from webserver.handlers.wap import WapLogin

            wap = WapLogin.__new__(WapLogin)
            wap.request = SimpleNamespace(remote_ip="1.2.3.4")
            ctx = wap._captcha_context()
            self.assertIn("尝试次数过多", ctx["message"])
            issue.assert_not_called()

    def test_unknown_provider_unavailable(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="unknown"):
            result = captcha.issue("sign_in", "light")
            self.assertEqual(result["err"], "captcha.unavailable")
            self.assertFalse(captcha.provider_available())

    def test_external_provider_config_public_only(self):
        with _dict_setting(
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="geetest",
            GEETEST_CAPTCHA_ID="public-id",
            GEETEST_CAPTCHA_KEY="secret-key",
        ):
            result = captcha.issue("sign_in", "light")
            self.assertEqual(result["err"], "ok")
            self.assertEqual(result["config"]["captchaId"], "public-id")
            self.assertNotIn("secret-key", json.dumps(result))
            self.assertNotIn("captcha_key", result["config"])

    def test_external_provider_missing_keys_falls_back_to_builtin(self):
        for provider in ("geetest", "tencent"):
            with self.subTest(provider=provider):
                settings = dict(
                    ENABLE_CAPTCHA=True,
                    CAPTCHA_PROVIDER=provider,
                    GEETEST_CAPTCHA_ID="",
                    GEETEST_CAPTCHA_KEY="",
                    TENCENT_CAPTCHA_APP_ID="",
                    TENCENT_CAPTCHA_APP_SECRET_KEY="",
                )
                with _dict_setting(**settings):
                    with self.assertLogs(level="WARNING") as logs:
                        self.assertTrue(captcha.startup_check())
                        with mock.patch.object(builtin.secrets, "choice", side_effect=list("7K2D")):
                            issued = captcha.issue("sign_in", "light")
                    self.assertTrue(any("CAPTCHA_STARTUP" in line for line in logs.output))
                    self.assertTrue(any("CAPTCHA_FALLBACK" in line for line in logs.output))
                    self.assertEqual(issued["err"], "ok")
                    self.assertEqual(issued["provider"], "builtin")
                    self.assertTrue(captcha.provider_available())
                    self.assertEqual(captcha.effective_provider(), "builtin")
                    handler = ArgHandler(
                        {
                            "captcha_provider": "builtin",
                            "captcha_id": issued["id"],
                            "captcha_code": "7k2d",
                        }
                    )
                    with mock.patch.object(captcha, "audit_auth"):
                        self.assertIsNone(captcha.verify_request(handler, "sign_in"))

    def test_external_provider_issue_error_falls_back_to_builtin(self):
        with _dict_setting(ENABLE_CAPTCHA=True, CAPTCHA_PROVIDER="geetest"):
            with _dict_setting(GEETEST_CAPTCHA_ID="id", GEETEST_CAPTCHA_KEY="key"):
                with mock.patch.object(captcha.geetest, "issue_config", side_effect=RuntimeError("boom")):
                    with mock.patch.object(builtin.secrets, "choice", side_effect=list("9ABC")):
                        issued = captcha.issue("sign_in", "light")
        self.assertEqual(issued["err"], "ok")
        self.assertEqual(issued["provider"], "builtin")


class BoundedStoreTest(unittest.TestCase):
    def test_ttl_and_capacity(self):
        now = [100.0]
        store = BoundedTTLStore(max_size=2, ttl_seconds=10, clock=lambda: now[0])
        store.set("a", 1)
        store.set("b", 2)
        store.set("c", 3)
        self.assertEqual(len(store), 2)
        self.assertIsNone(store.get("a"))
        self.assertEqual(store.get("b"), 2)
        self.assertEqual(store.get("c"), 3)
        now[0] = 120.0
        self.assertIsNone(store.get("b"))

    def test_consume_once_and_full(self):
        store = BoundedTTLStore(max_size=1, ttl_seconds=10)
        self.assertTrue(store.consume("k1"))
        self.assertFalse(store.consume("k1"))
        with self.assertRaises(StoreFullError):
            store.consume("k2")


class FingerprintBindingTest(unittest.TestCase):
    def setUp(self):
        fp_binding.sec_pass_store().clear()

    def tearDown(self):
        fp_binding.sec_pass_store().clear()

    def test_normalize_and_request_fp(self):
        valid = "v1:" + "a" * 32
        self.assertEqual(fp_binding.normalize_fp(valid.upper()), valid)
        self.assertEqual(fp_binding.normalize_fp("bad"), "")
        handler = GuardHandler(headers={"X-MyBooks-FP": valid})
        self.assertEqual(fp_binding.request_fp(handler), valid)
        handler.request.headers = {}
        handler.request.cookies = {"mb_fp": SimpleNamespace(value=valid)}
        self.assertEqual(fp_binding.request_fp(handler), valid)

    def test_bind_verify_and_refresh_hash(self):
        user = SimpleNamespace(id=7, username="alice", auth_version=3)
        fp = "v1:" + "b" * 32
        handler = GuardHandler(headers={"X-MyBooks-FP": fp})
        handler.request.path = "/api/user/info"
        handler.cookies = {"rt": "7:3:abcd"}
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_FINGERPRINT_BINDING=True):
            self.assertTrue(fp_binding.write_bind(handler, user, 3, "7:3:abcd"))
            bind = fp_binding.read_bind(handler)
            self.assertEqual(bind["uid"], 7)
            self.assertEqual(bind["auth_version"], 3)
            self.assertEqual(bind["refresh_hash"], fp_binding.refresh_hash("7:3:abcd"))
            self.assertEqual(fp_binding.verify_binding(handler, user), ("ok", bind))
            self.assertEqual(fp_binding.verify_binding(handler, user, True), ("ok", bind))
            status, _ = fp_binding.verify_binding(handler, user, False)
            self.assertEqual(status, "ok")
        handler.request.headers = {"X-MyBooks-FP": "v1:" + "c" * 32}
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_FINGERPRINT_BINDING=True):
            status, _ = fp_binding.verify_binding(handler, user)
            self.assertEqual(status, "fp_mismatch")
            status, _ = fp_binding.verify_binding(handler, SimpleNamespace(id=7, auth_version=4))
            self.assertEqual(status, "version_mismatch")
            handler.request.headers = {}
            status, _ = fp_binding.verify_binding(handler, user)
            self.assertEqual(status, "fp_missing")
        handler.cookies.pop("mb_fp_bind")
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_FINGERPRINT_BINDING=True):
            status, _ = fp_binding.verify_binding(handler, user, True)
            self.assertEqual(status, "bind_missing")

    def test_refresh_hash_mismatch_and_sec_pass(self):
        user = SimpleNamespace(id=7, username="alice", auth_version=3)
        fp = "v1:" + "d" * 32
        handler = GuardHandler(headers={"X-MyBooks-FP": fp})
        handler.cookies = {"rt": "7:3:token-a"}
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_FINGERPRINT_BINDING=True):
            fp_binding.write_bind(handler, user, 3, "7:3:token-a")
            self.assertEqual(fp_binding.verify_binding(handler, user, True)[0], "ok")
            handler.cookies["rt"] = "7:3:token-b"
            self.assertEqual(fp_binding.verify_binding(handler, user, True)[0], "refresh_mismatch")
            self.assertEqual(fp_binding.issue_sec_pass(handler, 7, "challenge") != "", True)
            self.assertTrue(fp_binding.has_valid_sec_pass(handler, 7, "challenge"))
            self.assertFalse(fp_binding.has_valid_sec_pass(handler, 8, "challenge"))
            self.assertFalse(fp_binding.has_valid_sec_pass(handler, 7, "block"))
            fp_binding.clear_sec_pass(handler)
            self.assertFalse(fp_binding.has_valid_sec_pass(handler, 7, "challenge"))

    def test_no_fp_unbound(self):
        user = SimpleNamespace(id=7, username="alice", auth_version=3)
        handler = GuardHandler(headers={})
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_FINGERPRINT_BINDING=True):
            with mock.patch.object(fp_binding, "audit_auth") as audit:
                self.assertFalse(fp_binding.write_bind(handler, user, 3, "tok"))
            self.assertEqual(audit.call_args[0][0], "SECURITY_FP_UNBOUND")


class RiskTableTest(unittest.TestCase):
    def test_score_cap_and_ttl(self):
        now = [100.0]
        table = anti_crawler.RiskTable(ttl_seconds=10, clock=lambda: now[0])
        self.assertEqual(table.add("1.1.1.1", "fp", 50), 50)
        self.assertEqual(table.add("1.1.1.1", "fp", 80), 100)
        self.assertEqual(table.score("1.1.1.1", "fp"), 100)
        self.assertEqual(table.score("1.1.1.1", "other"), 0)
        self.assertEqual(table.score("2.2.2.2", ""), 0)
        table.add("2.2.2.2", "", 40)
        self.assertEqual(table.score("2.2.2.2", "other"), 40)
        now[0] = 120.0
        self.assertEqual(table.score("1.1.1.1", "fp"), 0)
        self.assertEqual(table.score("2.2.2.2", "other"), 0)

    def test_eviction_keeps_high_risk_entries(self):
        table = anti_crawler.RiskTable(max_size=2, ttl_seconds=100)
        table.add("1.1.1.1", "a", 10)
        table.add("1.1.1.2", "b", 80)
        table.add("1.1.1.3", "c", 10, threshold=40)
        self.assertLessEqual(len(table), 2)
        self.assertEqual(table.score("1.1.1.2", "b"), 80)

    def test_capacity_raises_when_all_high_risk(self):
        table = anti_crawler.RiskTable(max_size=1, ttl_seconds=100)
        table.add("1.1.1.1", "a", 80)
        with self.assertRaises(anti_crawler.RiskCapacityError):
            table.add("1.1.1.2", "b", 10, threshold=40)

    def test_client_signal_score_and_next_validation(self):
        score, hits = anti_crawler.client_signal_score(
            {
                "webdriver": True,
                "has_chrome": False,
                "plugins": 0,
                "languages": 0,
                "webgl": "Google SwiftShader",
                "outer_width": 0,
                "outer_height": 0,
            },
            "Mozilla/5.0 Chrome/120 Windows NT 10.0",
        )
        self.assertEqual(score, 50 + 20 + 15 + 10 + 25 + 15)
        self.assertIn("webdriver", hits)
        self.assertEqual(anti_crawler.safe_relative_next("/read/1?a=1"), "/read/1?a=1")
        for bad in ("//evil.com", "https://evil.com", "/\\evil", "/a\nb", ""):
            self.assertEqual(anti_crawler.safe_relative_next(bad), "")
        encoded = anti_crawler.encode_next_b64("/read/1?next=中文")
        self.assertEqual(anti_crawler.decode_next_b64(encoded), "/read/1?next=中文")
        self.assertEqual(anti_crawler.decode_next_b64("not_base64!!"), "")

    def test_threshold_by_level(self):
        with _dict_setting(ANTI_CRAWLER_LEVEL="standard"):
            self.assertEqual(anti_crawler.threshold(), 60)
        with _dict_setting(ANTI_CRAWLER_LEVEL="strict"):
            self.assertEqual(anti_crawler.threshold(), 40)


class GuardTest(unittest.TestCase):
    def setUp(self):
        anti_crawler.reset_state()
        login_rate_limiter.reset()

    def tearDown(self):
        anti_crawler.reset_state()
        login_rate_limiter.reset()

    def _headless_headers(self):
        return {"User-Agent": "Mozilla/5.0 HeadlessChrome/120"}

    def test_disabled_allows(self):
        handler = GuardHandler(headers=self._headless_headers())
        with _dict_setting(ENABLE_ANTI_CRAWLER=False):
            self.assertFalse(anti_crawler.guard_api_request(handler))
            self.assertFalse(anti_crawler.guard_html_request(handler))

    def test_api_exemptions(self):
        for path in (
            "/api/captcha/new",
            "/api/security/config",
            "/api/security/probe",
            "/api/user/sign_in",
            "/api/admin/settings",
            "/get/cover/1",
        ):
            handler = GuardHandler(headers=self._headless_headers(), path=path)
            with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="block"):
                self.assertFalse(anti_crawler.guard_api_request(handler), path)
        device = GuardHandler(headers=self._headless_headers())
        device._device_auth = True
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="block"):
            self.assertFalse(anti_crawler.guard_api_request(device))

    def test_api_monitor_records_only(self):
        handler = GuardHandler(headers=self._headless_headers())
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="monitor"):
            self.assertFalse(anti_crawler.guard_api_request(handler))
        self.assertGreaterEqual(anti_crawler.risk_table().score("9.9.9.9", ""), 60)

    def test_api_block_writes_403(self):
        handler = GuardHandler(headers=self._headless_headers())
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="block"):
            with self.assertRaises(web.Finish):
                anti_crawler.guard_api_request(handler)
        self.assertEqual(handler.status, 403)
        self.assertEqual(handler.written["err"], "security.blocked")

    def test_api_challenge_and_sec_pass(self):
        handler = GuardHandler(headers=self._headless_headers())
        with _dict_setting(
            ENABLE_ANTI_CRAWLER=True,
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="builtin",
            ANTI_CRAWLER_MODE="challenge",
        ):
            with self.assertRaises(web.Finish):
                anti_crawler.guard_api_request(handler)
            self.assertEqual(handler.status, 403)
            self.assertEqual(handler.written["err"], "security.challenge")
        fp = "v1:" + "e" * 32
        fp_handler = GuardHandler(headers={"User-Agent": "Mozilla/5.0 HeadlessChrome/120", "X-MyBooks-FP": fp})
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="challenge"):
            fp_binding.issue_sec_pass(fp_handler, 0, "challenge")
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="challenge"):
            self.assertFalse(anti_crawler.guard_api_request(fp_handler))

    def test_api_challenge_unavailable_without_captcha(self):
        handler = GuardHandler(headers=self._headless_headers())
        with _dict_setting(
            ENABLE_ANTI_CRAWLER=True,
            ENABLE_CAPTCHA=False,
            ANTI_CRAWLER_MODE="challenge",
        ):
            with self.assertRaises(web.Finish):
                anti_crawler.guard_api_request(handler)
        self.assertEqual(handler.status, 403)
        self.assertEqual(handler.written["err"], "security.blocked")
        self.assertIn("检测到异常访问，请稍后重试", handler.written["msg"])

    def test_html_exempt_and_block_or_challenge(self):
        exempt = GuardHandler(path="/login", headers=self._headless_headers())
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="block"):
            self.assertFalse(anti_crawler.guard_html_request(exempt))
            self.assertFalse(anti_crawler.guard_html_request(GuardHandler(path="/static/app.js", headers=self._headless_headers())))
        blocked = GuardHandler(path="/", headers=self._headless_headers())
        with _dict_setting(ENABLE_ANTI_CRAWLER=True, ANTI_CRAWLER_MODE="block"):
            with self.assertRaises(web.Finish):
                anti_crawler.guard_html_request(blocked)
        self.assertEqual(blocked.status, 403)
        anti_crawler.reset_state()
        challenged = GuardHandler(path="/read/12", headers=self._headless_headers())
        with _dict_setting(
            ENABLE_ANTI_CRAWLER=True,
            ENABLE_CAPTCHA=True,
            CAPTCHA_PROVIDER="builtin",
            ANTI_CRAWLER_MODE="challenge",
        ):
            with self.assertRaises(web.Finish):
                anti_crawler.guard_html_request(challenged)
        self.assertTrue(challenged.redirected.startswith("/security/verify?next_b64="))
        anti_crawler.reset_state()
        unavailable = GuardHandler(path="/read/13", headers=self._headless_headers())
        with _dict_setting(
            ENABLE_ANTI_CRAWLER=True,
            ENABLE_CAPTCHA=False,
            ANTI_CRAWLER_MODE="challenge",
        ):
            with self.assertRaises(web.Finish):
                anti_crawler.guard_html_request(unavailable)
        self.assertEqual(unavailable.status, 403)
        self.assertIn("检测到异常访问，请稍后重试", unavailable.written)


class ProbePayloadTest(unittest.TestCase):
    def test_parse_valid_and_invalid(self):
        valid = {
            "fp": "v1:" + "f" * 32,
            "fp_changed": True,
            "signals": {
                "webdriver": False,
                "has_chrome": True,
                "plugins": 3,
                "languages": 2,
                "webgl": "Intel",
                "outer_width": 1200,
                "outer_height": 800,
                "extra": "ignored",
            },
        }
        parsed = security_module.parse_probe_payload(json.dumps(valid).encode())
        self.assertEqual(parsed["fp"], valid["fp"])
        self.assertEqual(parsed["signals"]["plugins"], 3)
        self.assertNotIn("extra", parsed["signals"])
        invalid_cases = [
            b"{",
            b"[]",
            b"x" * 5000,
            json.dumps({"fp": "bad"}).encode(),
            json.dumps({"fp": valid["fp"], "signals": {"plugins": "3"}}).encode(),
            json.dumps({"fp": valid["fp"], "signals": {"webgl": "x" * 201}}).encode(),
            json.dumps({"fp": valid["fp"], "signals": {"outer_width": -1}}).encode(),
            json.dumps({"fp": valid["fp"], "fp_changed": "yes"}).encode(),
        ]
        for body in invalid_cases:
            self.assertIsNone(security_module.parse_probe_payload(body))


class SingleLoginTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        models.Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.session = self.Session()
        self.user = Reader(username="alice", email="alice@example.com", active=True, permission="")
        self.user.set_secure_password("secret123")
        self.session.add(self.user)
        self.session.commit()
        self.user.auth_version = 0
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_bump_auth_version_atomic_returning(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.sqlite_session = self.session
        handler.request = SimpleNamespace(remote_ip="1.1.1.1")
        first = handler.bump_auth_version(self.user)
        self.assertEqual(first, 1)
        second = handler.bump_auth_version(self.user)
        self.assertEqual(second, 2)
        self.session.expire_all()
        self.assertEqual(self.session.get(Reader, self.user.id).auth_version, 2)

    def test_need_login_payload_reason(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.session_stale_reason = lambda: "session_replaced"
        payload = handler.need_login_payload()
        self.assertEqual(payload["err"], "user.need_login")
        self.assertEqual(payload["reason"], "session_replaced")
        self.assertIn("其他设备", payload["msg"])
        handler.session_stale_reason = lambda: None
        self.assertEqual(handler.need_login_payload(), {"err": "user.need_login", "msg": "请先登录"})

    def _login_handler(self, session):
        handler = BaseHandler.__new__(BaseHandler)
        handler.sqlite_session = session
        handler.request = SimpleNamespace(remote_ip="1.1.1.1")
        handler.cookies_cache = {}
        handler.user_id = lambda: None
        handler.set_secure_cookie = lambda name, value, **kwargs: handler.cookies_cache.__setitem__(name, value)
        handler.clear_cookie = lambda name, *args, **kwargs: handler.cookies_cache.pop(name, None)
        return handler

    def test_concurrent_bump_persist_keeps_latest_version(self):
        other = self.Session()
        try:
            user_a = self.session.get(Reader, self.user.id)
            user_b = other.get(Reader, self.user.id)
            handler_a = self._login_handler(self.session)
            handler_b = self._login_handler(other)
            with _dict_setting(ENABLE_SINGLE_LOGIN=True):
                version_a = handler_a.bump_auth_version(user_a)
                version_b = handler_b.bump_auth_version(user_b)
                self.assertEqual((version_a, version_b), (1, 2))
                handler_b.login_user(user_b, persist=True, new_version=version_b)
                handler_a.login_user(user_a, persist=True, new_version=version_a)
            fresh = self.Session()
            try:
                self.assertEqual(fresh.get(Reader, self.user.id).auth_version, 2)
            finally:
                fresh.close()
            self.assertEqual(handler_a.cookies_cache["auth_version"], "1")
            self.assertEqual(handler_b.cookies_cache["auth_version"], "2")
        finally:
            other.close()

    def test_establish_web_login_bumps_before_cookies(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.request = SimpleNamespace(remote_ip="1.1.1.1")
        handler.user_id = lambda: 5
        handler.bump_auth_version = mock.Mock(return_value=9)
        handler.login_user = mock.Mock()
        with _dict_setting(ENABLE_SINGLE_LOGIN=True):
            with mock.patch("webserver.handlers.base.audit_auth") as audit:
                self.assertTrue(handler.establish_web_login(self.user))
        handler.bump_auth_version.assert_called_once_with(self.user)
        handler.login_user.assert_called_once_with(
            self.user,
            persist=True,
            set_cookie=True,
            new_version=9,
            previous_uid=5,
            scope="web",
        )
        self.assertEqual(audit.call_args[0][0], "AUTH_LOGIN_REPLACED")

    def test_establish_web_login_failure_paths(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.request = SimpleNamespace(remote_ip="1.1.1.1")
        handler.user_id = lambda: None
        handler.login_user = mock.Mock()
        handler.clear_partial_session_cookies = mock.Mock()
        handler.bump_auth_version = mock.Mock(return_value=None)
        with _dict_setting(ENABLE_SINGLE_LOGIN=True):
            self.assertFalse(handler.establish_web_login(self.user))
        handler.login_user.assert_not_called()
        handler.bump_auth_version = mock.Mock(return_value=3)
        handler.login_user = mock.Mock(side_effect=RuntimeError("cookie write failed"))
        with _dict_setting(ENABLE_SINGLE_LOGIN=True):
            self.assertFalse(handler.establish_web_login(self.user))
        handler.clear_partial_session_cookies.assert_called_once()

    def test_disabled_single_login_does_not_bump(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.request = SimpleNamespace(remote_ip="1.1.1.1")
        handler.user_id = lambda: None
        handler.bump_auth_version = mock.Mock()
        handler.login_user = mock.Mock()
        with _dict_setting(ENABLE_SINGLE_LOGIN=False):
            self.assertTrue(handler.establish_web_login(self.user))
        handler.bump_auth_version.assert_not_called()
        self.assertIsNone(handler.login_user.call_args.kwargs["new_version"])

    def test_establish_web_login_issues_sec_pass_in_challenge_mode(self):
        handler = BaseHandler.__new__(BaseHandler)
        handler.request = SimpleNamespace(
            remote_ip="1.1.1.1",
            path="/api/user/sign_in",
            headers={"X-MyBooks-FP": "v1:" + "a" * 32},
        )
        handler.user_id = lambda: None
        handler.login_user = mock.Mock()
        with _dict_setting(
            ENABLE_ANTI_CRAWLER=True,
            ANTI_CRAWLER_MODE="challenge",
            ANTI_CRAWLER_FINGERPRINT_BINDING=True,
        ):
            with mock.patch.object(fp_binding, "issue_sec_pass") as issue:
                self.assertTrue(handler.establish_web_login(self.user, scope="web"))
        issue.assert_called_once_with(handler, self.user.id, "challenge")

        with _dict_setting(
            ENABLE_ANTI_CRAWLER=True,
            ANTI_CRAWLER_MODE="monitor",
            ANTI_CRAWLER_FINGERPRINT_BINDING=True,
        ):
            with mock.patch.object(fp_binding, "issue_sec_pass") as issue:
                self.assertTrue(handler.establish_web_login(self.user, scope="web"))
        issue.assert_not_called()


class SettingsKeysTest(unittest.TestCase):
    def test_security_defaults_and_admin_keys(self):
        from webserver import settings
        from webserver.base.setting_saver import ADMIN_SETTING_KEYS

        expected = {
            "ENABLE_CAPTCHA": False,
            "CAPTCHA_PROVIDER": "builtin",
            "TENCENT_CAPTCHA_APP_ID": "",
            "TENCENT_CAPTCHA_APP_SECRET_KEY": "",
            "GEETEST_CAPTCHA_ID": "",
            "GEETEST_CAPTCHA_KEY": "",
            "ENABLE_ANTI_CRAWLER": False,
            "ANTI_CRAWLER_MODE": "monitor",
            "ANTI_CRAWLER_LEVEL": "standard",
            "ANTI_CRAWLER_FINGERPRINT_BINDING": True,
            "ENABLE_SINGLE_LOGIN": False,
        }
        for key, value in expected.items():
            self.assertEqual(settings.settings[key], value)
            self.assertIn(key, ADMIN_SETTING_KEYS)

class SecurityVerifyNextTest(unittest.TestCase):
    def test_decode_next_used_by_verify(self):
        self.assertEqual(anti_crawler.decode_next_b64(anti_crawler.encode_next_b64("/books/1?x=1")), "/books/1?x=1")
        self.assertEqual(anti_crawler.decode_next_b64(""), "")
        self.assertEqual(anti_crawler.safe_relative_next("/security/verify?next_b64=abc"), "/security/verify?next_b64=abc")


if __name__ == "__main__":
    unittest.main()
