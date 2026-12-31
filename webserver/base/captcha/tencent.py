#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""腾讯云验证码（票据校验接口）服务端封装。"""

import hashlib
import json
import logging
import urllib.parse
import urllib.request

from webserver import loader
from webserver.base.captcha.store import TICKET_TTL_SECONDS, ticket_store

CONF = loader.get_settings()
ENDPOINT = "https://ssl.captcha.qq.com/ticket/verify"
TIMEOUT_SECONDS = 5


def issue_config():
    app_id = str(CONF.get("TENCENT_CAPTCHA_APP_ID", "") or "").strip()
    secret = str(CONF.get("TENCENT_CAPTCHA_APP_SECRET_KEY", "") or "").strip()
    if not app_id or not secret:
        return None
    return {"appId": app_id}


def available():
    return issue_config() is not None


def verify(handler, ip):
    ticket = handler.get_argument("captcha_ticket", "").strip()
    randstr = handler.get_argument("captcha_randstr", "").strip()
    if not ticket or not randstr:
        return "captcha.required"
    config = issue_config()
    if not config:
        logging.error("Tencent captcha secret missing")
        return "captcha.unavailable"
    consume_key = hashlib.sha256((ticket + randstr).encode("utf-8")).hexdigest()
    try:
        if not ticket_store.consume(consume_key, ttl=TICKET_TTL_SECONDS):
            return "captcha.expired"
    except Exception:
        logging.exception("Tencent captcha consume store failed")
        return "captcha.unavailable"
    payload = urllib.parse.urlencode(
        {
            "aid": config["appId"],
            "AppSecretKey": str(CONF.get("TENCENT_CAPTCHA_APP_SECRET_KEY", "")).strip(),
            "Ticket": ticket,
            "Randstr": randstr,
            "UserIP": ip or "",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        ENDPOINT,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if response.status != 200:
                logging.warning("Tencent captcha verify http status=%s", response.status)
                return "captcha.unavailable"
            body = response.read(65536)
    except Exception as exc:
        logging.warning("Tencent captcha verify request failed: %s", exc)
        return "captcha.unavailable"
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        logging.warning("Tencent captcha verify invalid json")
        return "captcha.unavailable"
    if not isinstance(data, dict):
        return "captcha.unavailable"
    if str(data.get("response", "")) != "1":
        return "captcha.invalid"
    return None
