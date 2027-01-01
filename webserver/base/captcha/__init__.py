#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""验证码服务：配置读取、provider 选择、统一校验与审计；挑战和票据为进程内存储。"""

import logging
import os

from webserver import loader
from webserver.base.auth_security import audit_auth, login_rate_limiter
from webserver.base.captcha import builtin, geetest, tencent
from webserver.i18n import _

CONF = loader.get_settings()

SCENES = ("sign_in", "sign_up", "reset_request", "reset_confirm", "wap_login", "security", "access")
PROVIDERS = ("builtin", "tencent", "geetest")
THEMES = ("light", "dark")

_ERROR_MESSAGES = {
    "captcha.disabled": "未启用人机验证",
    "captcha.required": "请填写验证码",
    "captcha.invalid": "验证码错误，请重试",
    "captcha.expired": "验证码已过期，请刷新后重试",
    "captcha.unavailable": "验证码服务暂不可用，请稍后重试",
    "auth.rate_limited": "尝试次数过多，请5分钟后再试",
}


def startup_check():
    missing = []
    for name in list(builtin.FONT_FILES) + ["OFL.txt"]:
        path = os.path.join(builtin.FONT_DIR, name)
        if not os.path.isfile(path) or not os.access(path, os.R_OK):
            missing.append(name)
    if missing:
        logging.error("Captcha assets missing or unreadable: %s dir=%s", ",".join(missing), builtin.FONT_DIR)
        return False
    logging.info("Captcha assets ready dir=%s", builtin.FONT_DIR)
    if is_enabled():
        provider = provider_name()
        if provider not in PROVIDERS:
            logging.warning("CAPTCHA_STARTUP provider unknown provider=%s", provider)
        elif provider != "builtin" and not _external_available(provider):
            logging.warning(
                "CAPTCHA_STARTUP provider unavailable provider=%s reason=config_missing fallback=builtin",
                provider,
            )
    return True


def is_enabled():
    return bool(CONF.get("ENABLE_CAPTCHA", False))


def provider_name():
    return str(CONF.get("CAPTCHA_PROVIDER", "builtin") or "builtin").strip()


def _external_available(provider):
    if provider == "tencent":
        return tencent.available()
    if provider == "geetest":
        return geetest.available()
    return False


def effective_provider():
    provider = provider_name()
    if provider == "builtin":
        return "builtin"
    if provider in ("tencent", "geetest"):
        return provider if _external_available(provider) else "builtin"
    return provider


def error_payload(err, msg=None):
    text = msg or _(_ERROR_MESSAGES.get(err, "验证码服务暂不可用，请稍后重试"))
    return {"err": err, "msg": text}


def provider_available():
    if not is_enabled():
        return False
    provider = provider_name()
    if provider == "builtin":
        return builtin.fonts_available()
    if provider in ("tencent", "geetest"):
        return _external_available(provider) or builtin.fonts_available()
    return False


def _issue_builtin(scene, theme):
    result = builtin.issue(scene, theme)
    if result.get("err") != "ok":
        logging.error("Builtin captcha issue failed scene=%s err=%s", scene, result.get("err"))
        return error_payload(result.get("err", "captcha.unavailable"))
    logging.info("CAPTCHA_ISSUED scene=%s provider=builtin id=%s", scene, result.get("id", "")[:8])
    return result


def issue(scene, theme="light"):
    if not is_enabled():
        logging.debug("Captcha issue skipped: disabled scene=%s", scene)
        return error_payload("captcha.disabled")
    provider = provider_name()
    if scene not in SCENES:
        return {"err": "params.invalid", "msg": _("参数无效")}
    if theme not in THEMES:
        theme = "light"
    if provider == "builtin":
        return _issue_builtin(scene, theme)
    if provider in ("tencent", "geetest"):
        module = tencent if provider == "tencent" else geetest
        try:
            config = module.issue_config()
        except Exception:
            logging.exception("Captcha issue config failed provider=%s", provider)
            config = None
        if not config:
            logging.warning(
                "CAPTCHA_FALLBACK scene=%s provider=%s reason=config_missing",
                scene,
                provider,
            )
            return _issue_builtin(scene, theme)
        logging.info("CAPTCHA_ISSUED scene=%s provider=%s", scene, provider)
        return {"err": "ok", "provider": provider, "config": config}
    logging.error("Unknown captcha provider configured: %s", provider)
    return error_payload("captcha.unavailable")


def issue_with_limit(handler, scene, theme="light"):
    ip = handler.request.remote_ip if getattr(handler, "request", None) else ""
    decision = login_rate_limiter.check("captcha", "", ip)
    if decision.blocked:
        audit_auth("AUTH_RATE_LIMITED", "captcha", "", ip, retry_after=decision.retry_after)
        logging.info(
            "CAPTCHA_ISSUE_RATE_LIMITED scene=%s ip=%s retry_after=%s",
            scene,
            ip,
            decision.retry_after,
        )
        payload = error_payload("auth.rate_limited")
        payload["retry_after"] = decision.retry_after
        return payload
    login_rate_limiter.record_failure("captcha", "", ip)
    logging.debug("CAPTCHA_ISSUE scene=%s theme=%s ip=%s", scene, theme, ip)
    return issue(scene, theme)


def _fail(err, handler, scene, provider, reason, username=""):
    ip = handler.request.remote_ip if getattr(handler, "request", None) else ""
    try:
        login_rate_limiter.record_failure("captcha", "", ip)
    except Exception:
        logging.exception("Record captcha failure rate limit failed")
    audit_auth(
        "CAPTCHA_FAILED",
        "captcha",
        username,
        ip,
        scene=scene,
        provider=provider,
        reason=reason,
    )
    logging.info(
        "CAPTCHA_FAILED scene=%s provider=%s reason=%s ip=%s", scene, provider, reason, ip
    )
    return error_payload(err)


def verify_request(handler, scene):
    """校验当前请求里的验证码；开启时失败返回错误响应，关闭或通过返回 None。"""
    if not is_enabled():
        return None
    provider = provider_name()
    ip = handler.request.remote_ip if getattr(handler, "request", None) else ""
    if scene not in SCENES:
        return error_payload("captcha.unavailable")
    if provider not in PROVIDERS:
        logging.error("Unknown captcha provider: %s", provider)
        return _fail("captcha.unavailable", handler, scene, provider, "unknown_provider")
    decision = login_rate_limiter.check("captcha", "", ip)
    if decision.blocked:
        audit_auth("AUTH_RATE_LIMITED", "captcha", "", ip, retry_after=decision.retry_after)
        logging.info(
            "CAPTCHA_VERIFY_RATE_LIMITED scene=%s provider=%s ip=%s retry_after=%s",
            scene,
            provider,
            ip,
            decision.retry_after,
        )
        payload = error_payload("auth.rate_limited")
        payload["retry_after"] = decision.retry_after
        return payload
    submitted = handler.get_argument("captcha_provider", "").strip()
    if submitted == "builtin":
        active_provider = "builtin"
    elif submitted == provider and provider in ("tencent", "geetest"):
        active_provider = provider
    else:
        logging.info(
            "Captcha provider mismatch scene=%s submitted=%s configured=%s",
            scene,
            submitted,
            provider,
        )
        return _fail("captcha.expired", handler, scene, provider, "provider_mismatch")
    try:
        if active_provider == "builtin":
            challenge_id = handler.get_argument("captcha_id", "").strip()
            code = handler.get_argument("captcha_code", "").strip()
            if not challenge_id or not code:
                err = "captcha.required"
            else:
                err = builtin.verify(scene, challenge_id, code)
        elif active_provider == "tencent":
            err = tencent.verify(handler, ip)
        else:
            err = geetest.verify(handler, ip)
    except Exception:
        logging.exception("Captcha verify error scene=%s provider=%s", scene, active_provider)
        err = "captcha.unavailable"
    if err:
        return _fail(err, handler, scene, active_provider, err.replace("captcha.", ""))
    audit_auth("CAPTCHA_PASSED", "captcha", "", ip, scene=scene, provider=active_provider)
    logging.info("CAPTCHA_PASSED scene=%s provider=%s ip=%s", scene, active_provider, ip)
    return None
