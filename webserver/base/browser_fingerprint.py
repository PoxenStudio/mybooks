#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""浏览器指纹与 Cookie 绑定；无服务端表，绑定保存在 Tornado signed cookie。"""

import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from urllib.parse import unquote

from webserver import loader
from webserver.base.auth_security import audit_auth
from webserver.base.bounded_store import BoundedTTLStore

CONF = loader.get_settings()

FP_COOKIE = "mb_fp"
BIND_COOKIE = "mb_fp_bind"
SEC_PASS_COOKIE = "sec_pass"
REFRESH_COOKIE = "rt"
BIND_SCOPE_VERSION = 1
FP_RE = re.compile(r"^v1:[0-9a-f]{32}$")
SEC_PASS_TTL_SECONDS = 1800

_sec_pass_store = BoundedTTLStore(max_size=5000, ttl_seconds=SEC_PASS_TTL_SECONDS)


def refresh_exit_days():
    try:
        return max(1, int(CONF.get("cookie_refresh_expire", 30 * 86400)) // 86400)
    except (TypeError, ValueError):
        return 30


def binding_enabled():
    return bool(
        CONF.get("ENABLE_ANTI_CRAWLER", False)
        and CONF.get("ANTI_CRAWLER_FINGERPRINT_BINDING", True)
    )


def normalize_fp(value):
    text = str(value or "").strip()
    if "%" in text:
        text = unquote(text)
    text = text.lower()
    return text if FP_RE.match(text) else ""


def _is_https(handler):
    try:
        return handler.request.protocol == "https"
    except Exception:
        return False


def _cookie_text(handler, name):
    try:
        raw = handler.get_secure_cookie(name)
    except Exception:
        return ""
    if not raw:
        return ""
    if isinstance(raw, bytes):
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return ""
    return str(raw)


def request_fp(handler):
    request = getattr(handler, "request", None)
    if request is not None:
        header_fp = normalize_fp(request.headers.get("X-MyBooks-FP", ""))
        if header_fp:
            return header_fp
    cookie_fp = getattr(request, "cookies", {}).get(FP_COOKIE) if request is not None else None
    if cookie_fp is not None:
        return normalize_fp(getattr(cookie_fp, "value", cookie_fp))
    return ""


def refresh_hash(token_value):
    return hashlib.sha256(str(token_value or "").encode("utf-8")).hexdigest()


def refresh_token_value(handler):
    return _cookie_text(handler, REFRESH_COOKIE)


def read_bind(handler):
    text = _cookie_text(handler, BIND_COOKIE)
    if not text:
        return None
    try:
        data = json.loads(text)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def write_bind(handler, user, auth_version, refresh_token="", scope="web"):
    if not binding_enabled():
        return False
    fp = request_fp(handler)
    if not fp:
        audit_auth(
            "SECURITY_FP_UNBOUND",
            "security",
            getattr(user, "username", ""),
            getattr(getattr(handler, "request", None), "remote_ip", ""),
            user_id=getattr(user, "id", ""),
            scope=scope,
        )
        logging.info("SECURITY_FP_UNBOUND user_id=%s scope=%s", getattr(user, "id", ""), scope)
        return False
    now = int(time.time())
    payload = {
        "v": BIND_SCOPE_VERSION,
        "uid": int(getattr(user, "id", 0) or 0),
        "scope": scope,
        "auth_version": int(auth_version or 0),
        "fp": fp,
        "refresh_hash": refresh_hash(refresh_token) if refresh_token else "",
        "iat": now,
        "exp": now + refresh_exit_days() * 86400,
    }
    handler.set_secure_cookie(
        BIND_COOKIE,
        json.dumps(payload, separators=(",", ":")),
        expires_days=refresh_exit_days(),
        httponly=True,
        secure=_is_https(handler),
        samesite="Lax",
    )
    logging.debug(
        "SECURITY_FP_BOUND user_id=%s scope=%s auth_version=%s fp_prefix=%s",
        payload["uid"],
        scope,
        payload["auth_version"],
        fp[:11],
    )
    return True


def clear_bind(handler):
    try:
        handler.clear_cookie(BIND_COOKIE)
    except Exception:
        logging.exception("Clear fingerprint bind cookie failed")


def clear_sec_pass(handler):
    try:
        handler.clear_cookie(SEC_PASS_COOKIE)
    except Exception:
        logging.exception("Clear sec_pass cookie failed")


def clear_security_cookies(handler):
    for name in (
        "user_id",
        "auth_version",
        "lt",
        REFRESH_COOKIE,
        "admin_id",
        "admin_auth_version",
        BIND_COOKIE,
        SEC_PASS_COOKIE,
    ):
        try:
            handler.clear_cookie(name)
        except Exception:
            logging.exception("Clear cookie failed name=%s", name)


def verify_binding(handler, user, for_refresh=False):
    """返回 (status, bind)。status 取值 disabled/ok/bind_missing/fp_missing/fp_mismatch/version_mismatch/refresh_mismatch。"""
    if not binding_enabled():
        return "disabled", None
    bind = read_bind(handler)
    if not bind:
        return "bind_missing", None
    try:
        bind_uid = int(bind.get("uid", 0) or 0)
        bind_version = int(bind.get("auth_version", -1))
    except (TypeError, ValueError):
        return "version_mismatch", bind
    if bind_uid != int(getattr(user, "id", 0) or 0):
        return "version_mismatch", bind
    if bind_version != int(getattr(user, "auth_version", 0) or 0):
        return "version_mismatch", bind
    if str(bind.get("scope") or "") not in ("web", "wap", "owner", "social"):
        return "version_mismatch", bind
    if bind.get("exp") and int(bind["exp"]) < int(time.time()):
        return "version_mismatch", bind
    fp = request_fp(handler)
    if not fp:
        return "fp_missing", bind
    if fp != normalize_fp(bind.get("fp")):
        return "fp_mismatch", bind
    if for_refresh:
        expected = str(bind.get("refresh_hash") or "")
        actual = refresh_hash(refresh_token_value(handler))
        if not expected or not hmac.compare_digest(expected, actual):
            return "refresh_mismatch", bind
    return "ok", bind


def binding_status_event(status):
    return {
        "bind_missing": "SECURITY_FP_BIND_MISSING",
        "fp_missing": "SECURITY_FP_MISSING",
        "fp_mismatch": "SECURITY_COOKIE_FP_MISMATCH",
        "refresh_mismatch": "SECURITY_COOKIE_FP_MISMATCH",
    }.get(status, "")


def audit_binding_status(status, handler, user=None, path="", for_refresh=False):
    event = binding_status_event(status)
    if not event:
        return
    ip = getattr(getattr(handler, "request", None), "remote_ip", "")
    fp = request_fp(handler)
    audit_auth(
        event,
        "security",
        getattr(user, "username", "") if user else "",
        ip,
        user_id=getattr(user, "id", "") if user else "",
        path=path,
        fp=fp[:11],
        refresh=for_refresh,
        status=status,
    )
    logging.info(
        "SECURITY_BINDING event=%s status=%s path=%s ip=%s fp_prefix=%s",
        event,
        status,
        path,
        ip,
        fp[:11],
    )


def issue_sec_pass(handler, uid, mode):
    fp = request_fp(handler)
    if not fp:
        return ""
    tid = secrets.token_urlsafe(16)
    now = int(time.time())
    _sec_pass_store.set(
        tid,
        {"uid": int(uid or 0), "fp": fp, "mode": str(mode or ""), "iat": now},
        ttl=SEC_PASS_TTL_SECONDS,
    )
    handler.set_secure_cookie(
        SEC_PASS_COOKIE,
        tid,
        expires_days=1,
        httponly=True,
        secure=_is_https(handler),
        samesite="Lax",
    )
    logging.info(
        "SECURITY_SEC_PASS issued uid=%s mode=%s fp_prefix=%s", int(uid or 0), mode, fp[:11]
    )
    return tid


def has_valid_sec_pass(handler, uid, mode):
    tid = _cookie_text(handler, SEC_PASS_COOKIE)
    if not tid:
        return False
    data = _sec_pass_store.get(tid)
    if not data:
        return False
    if int(data.get("uid", -1)) != int(uid or 0):
        return False
    if data.get("mode") != str(mode or ""):
        return False
    fp = request_fp(handler)
    if not fp or data.get("fp") != fp:
        return False
    return True


def sec_pass_store():
    return _sec_pass_store
