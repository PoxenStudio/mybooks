#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""极验 GeeTest v4 服务端校验封装。"""

import hashlib
import hmac
import json
import logging
import urllib.parse
import urllib.request

from webserver import loader
from webserver.base.captcha.store import TICKET_TTL_SECONDS, ticket_store

CONF = loader.get_settings()
ENDPOINT = "https://gcaptcha4.geetest.com/validate"
SDK_URL = "https://static.geetest.com/v4/gt4.js"
TIMEOUT_SECONDS = 5


def issue_config():
    captcha_id = str(CONF.get("GEETEST_CAPTCHA_ID", "") or "").strip()
    captcha_key = str(CONF.get("GEETEST_CAPTCHA_KEY", "") or "").strip()
    if not captcha_id or not captcha_key:
        return None
    return {"captchaId": captcha_id, "sdkUrl": SDK_URL}


def available():
    return issue_config() is not None


def verify(handler, ip):
    lot_number = handler.get_argument("captcha_lot_number", "").strip()
    captcha_output = handler.get_argument("captcha_output", "").strip()
    pass_token = handler.get_argument("captcha_pass_token", "").strip()
    gen_time = handler.get_argument("captcha_gen_time", "").strip()
    if not lot_number or not captcha_output or not pass_token or not gen_time:
        return "captcha.required"
    config = issue_config()
    if not config:
        logging.error("Geetest captcha key missing")
        return "captcha.unavailable"
    consume_key = hashlib.sha256((lot_number + pass_token).encode("utf-8")).hexdigest()
    try:
        if not ticket_store.consume(consume_key, ttl=TICKET_TTL_SECONDS):
            return "captcha.expired"
    except Exception:
        logging.exception("Geetest captcha consume store failed")
        return "captcha.unavailable"
    captcha_key = str(CONF.get("GEETEST_CAPTCHA_KEY", "")).strip()
    sign_token = hmac.new(
        captcha_key.encode("utf-8"), lot_number.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    params = urllib.parse.urlencode(
        {
            "lot_number": lot_number,
            "captcha_output": captcha_output,
            "pass_token": pass_token,
            "gen_time": gen_time,
            "sign_token": sign_token,
        }
    ).encode("utf-8")
    url = ENDPOINT + "?" + urllib.parse.urlencode({"captcha_id": config["captchaId"]})
    request = urllib.request.Request(
        url,
        data=params,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if response.status != 200:
                logging.warning("Geetest verify http status=%s", response.status)
                return "captcha.unavailable"
            body = response.read(65536)
    except Exception as exc:
        logging.warning("Geetest verify request failed: %s", exc)
        return "captcha.unavailable"
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        logging.warning("Geetest verify invalid json")
        return "captcha.unavailable"
    if not isinstance(data, dict):
        return "captcha.unavailable"
    if data.get("result") != "success":
        return "captcha.invalid"
    return None
