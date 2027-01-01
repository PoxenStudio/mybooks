#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import json
import logging

from tornado import web

from webserver import loader
from webserver.base import anti_crawler, browser_fingerprint as fp_binding, captcha
from webserver.base.auth_security import audit_auth, login_rate_limiter
from webserver.handlers.base import BaseHandler
from webserver.i18n import _

CONF = loader.get_settings()

PROBE_MAX_BODY = 4096
WEBGL_MAX_LENGTH = 200
INT_MAX_VALUE = 100000
PROBE_LIMIT_PER_MINUTE = 60


def _probe_int(value, minimum=0, maximum=INT_MAX_VALUE):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < minimum or value > maximum:
        return None
    return value


def _probe_bool(value):
    return value if isinstance(value, bool) else None


def parse_probe_payload(body):
    """解析并校验探针请求体，非法返回 None。"""
    if not isinstance(body, (bytes, bytearray)) or len(body) > PROBE_MAX_BODY:
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    fp = fp_binding.normalize_fp(data.get("fp", ""))
    if not fp:
        return None
    fp_changed = data.get("fp_changed", False)
    if not isinstance(fp_changed, bool):
        return None
    raw_signals = data.get("signals")
    if raw_signals is None:
        raw_signals = {}
    if not isinstance(raw_signals, dict):
        return None
    signals = {}
    for key in ("webdriver", "has_chrome"):
        if key in raw_signals:
            value = _probe_bool(raw_signals.get(key))
            if value is None:
                return None
            signals[key] = value
    for key in ("plugins", "languages"):
        if key in raw_signals:
            value = _probe_int(raw_signals.get(key), 0, 1000)
            if value is None:
                return None
            signals[key] = value
    for key in ("outer_width", "outer_height"):
        if key in raw_signals:
            value = _probe_int(raw_signals.get(key), 0, 20000)
            if value is None:
                return None
            signals[key] = value
    if "webgl" in raw_signals:
        webgl = raw_signals.get("webgl")
        if webgl is not None:
            if not isinstance(webgl, str) or len(webgl) > WEBGL_MAX_LENGTH:
                return None
            signals["webgl"] = webgl
    return {"fp": fp, "fp_changed": fp_changed, "signals": signals}


class SecurityProbe(BaseHandler):
    def post(self):
        ip = self.request.remote_ip
        if not anti_crawler.probe_limiter().allow(ip, PROBE_LIMIT_PER_MINUTE, 60):
            logging.warning("SECURITY_PROBE_RATE_LIMITED ip=%s", ip)
            audit_auth("AUTH_RATE_LIMITED", "probe", "", ip, retry_after=60)
            self._json(429, {"err": "auth.rate_limited", "msg": _("请求过于频繁，请稍后重试")})
            return
        length = self.request.headers.get("Content-Length")
        if length:
            try:
                if int(length) > PROBE_MAX_BODY:
                    self._json(413, {"err": "params.invalid", "msg": _("参数无效")})
                    return
            except ValueError:
                self._json(400, {"err": "params.invalid", "msg": _("参数无效")})
                return
        payload = parse_probe_payload(self.request.body)
        if payload is None:
            logging.info("SECURITY_PROBE_INVALID ip=%s", ip)
            self._json(400, {"err": "params.invalid", "msg": _("参数无效")})
            return
        fp = payload["fp"]
        signals = payload["signals"]
        ua = self.request.headers.get("User-Agent", "")
        client_score, client_hits = anti_crawler.client_signal_score(signals, ua)
        server_score, server_hits = anti_crawler.collect_server_signals(
            self, self.request.path, count_rate=False
        )
        delta = client_score + server_score
        hits = client_hits + server_hits
        if payload["fp_changed"]:
            bind = fp_binding.read_bind(self)
            if bind and fp_binding.normalize_fp(bind.get("fp")) != fp:
                delta += 40
                hits.append("fp_changed_bind_mismatch")
        if delta > 0:
            try:
                total = anti_crawler.add_risk(ip, fp, delta)
            except Exception:
                logging.exception("SECURITY_PROBE record risk failed")
                total = -1
            logging.debug(
                "SECURITY_PROBE ip=%s fp_prefix=%s delta=%s total=%s hits=%s",
                ip,
                fp[:11],
                delta,
                total,
                ",".join(hits),
            )
            if anti_crawler.mode() == "monitor":
                audit_auth(
                    "SECURITY_RISK_HIT",
                    "security",
                    "",
                    ip,
                    path=self.request.path,
                    fp=fp[:11],
                    score=delta,
                    hits=",".join(hits),
                    action="probe",
                )
        else:
            logging.debug("SECURITY_PROBE ip=%s fp_prefix=%s clean", ip, fp[:11])
        self.write({"err": "ok"})

    def _json(self, status, payload):
        self.set_status(status)
        self.set_header("Content-Type", "application/json; charset=UTF-8")
        self.set_header("Cache-Control", "no-store")
        self.write(payload)


class SecurityConfig(BaseHandler):
    def get(self):
        self.set_header("Cache-Control", "no-store")
        self.write(
            {
                "err": "ok",
                "captcha": {
                    "enabled": captcha.is_enabled(),
                    "provider": captcha.provider_name(),
                },
            }
        )


class SecurityVerify(BaseHandler):
    def prepare(self):
        super().prepare()
        self.set_header("Cache-Control", "no-store")

    def post(self):
        ip = self.request.remote_ip
        err = captcha.verify_request(self, "security")
        if err:
            logging.info("SECURITY_VERIFY captcha failed ip=%s err=%s", ip, err.get("err"))
            self.write(err)
            return
        next_path = anti_crawler.decode_next_b64(self.get_argument("next_b64", ""))
        if not next_path:
            next_path = "/"
        user = self.current_user
        uid = int(user.id) if user is not None else 0
        if user is not None and fp_binding.binding_enabled():
            bind = fp_binding.read_bind(self) or {}
            scope = str(bind.get("scope") or "web")
            fp_binding.write_bind(
                self,
                user,
                getattr(user, "auth_version", 0),
                fp_binding.refresh_token_value(self),
                scope=scope,
            )
        fp_binding.issue_sec_pass(self, uid, anti_crawler.mode())
        logging.info(
            "SECURITY_VERIFY passed uid=%s ip=%s next=%s", uid, ip, next_path.split("?")[0]
        )
        self.write({"err": "ok", "next": next_path})


def routes():
    return [
        (r"/api/security/config", SecurityConfig),
        (r"/api/security/probe", SecurityProbe),
        (r"/api/security/verify", SecurityVerify),
    ]
