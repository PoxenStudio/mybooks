#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""反爬信号评分与处置守卫；风险档案和 sec_pass 为进程内存储，多实例前需共享。"""

import base64
import binascii
import hmac
import logging
import re
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from tornado import web

from webserver import loader
from webserver.base import browser_fingerprint as fp_binding
from webserver.base.auth_security import audit_auth
from webserver.i18n import _

CONF = loader.get_settings()

RISK_TTL_SECONDS = 1800
RISK_MAX_SIZE = 10000
RISK_MAX_FPS_PER_IP = 64
LEVEL_THRESHOLDS = {"standard": 60, "strict": 40}
REQUEST_RATE_LIMIT = 120
REQUEST_RATE_WINDOW = 60
AUTOMATION_UA_RE = re.compile(
    r"(bot|spider|crawl|scrapy|headlesschrome|playwright|puppeteer|selenium|"
    r"phantomjs|python-requests|python-urllib|curl/|wget/|go-http-client|okhttp|httrack)",
    re.IGNORECASE,
)
BROWSER_UA_RE = re.compile(r"(mozilla/|chrome/|safari/|firefox/|edg/|trident/)", re.IGNORECASE)
DESKTOP_UA_RE = re.compile(r"(windows nt|macintosh|linux x86_64|x11; linux)", re.IGNORECASE)
BOOK_ID_PATH_RE = re.compile(r"^/(?:api/book/(\d+)(?:/read|/\w+)?|get/extract/(\d+))")
UNSAFE_NEXT_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

HTML_EXEMPT_EXACT = frozenset({
    "/login",
    "/logout",
    "/signup",
    "/reset-password",
    "/welcome",
    "/install",
    "/starting",
    "/security/verify",
})
HTML_EXEMPT_PREFIXES = (
    "/_nuxt/",
    "/static/",
    "/logo/",
    "/avatar/",
    "/favicon",
    "/manifest",
    "/robots.txt",
    "/sitemap",
    "/admin",
    "/security/verify/",
    "/api/",
    "/get/",
    "/wap",
    "/opds",
    "/books",
    "/podcast",
)
API_EXEMPT_PREFIXES = (
    "/api/captcha/",
    "/api/security/",
    "/api/admin/",
    "/api/done",
    "/api/access",
    "/api/user/sign_in",
    "/api/user/sign_up",
    "/api/user/reset",
    "/api/user/refresh",
    "/api/user/sign_out",
    "/api/active/",
    "/api/mcp/",
    "/api/favicon/",
    "/opds",
)
GET_MEDIA_PREFIXES = (
    "/get/cover",
    "/get/thumb",
    "/get/author/",
    "/get/pcover",
    "/get/tool/",
    "/get/progress/",
)


class RiskCapacityError(Exception):
    pass


class RiskTable:
    def __init__(
        self,
        max_size=RISK_MAX_SIZE,
        ttl_seconds=RISK_TTL_SECONDS,
        max_fps_per_ip=RISK_MAX_FPS_PER_IP,
        clock=None,
    ):
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self.max_fps_per_ip = max_fps_per_ip
        self.clock = clock or time.time
        self._items = {}
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._items.clear()

    def __len__(self):
        return len(self._items)

    def _purge(self, now):
        expired = [key for key, entry in self._items.items() if entry["expires_at"] <= now]
        for key in expired:
            self._items.pop(key, None)

    def _fps_for_ip(self, ip):
        return sum(1 for key in self._items if key[0] == ip and key[1])

    def _make_room(self, now, threshold):
        self._purge(now)
        if len(self._items) < self.max_size:
            return True
        candidates = [
            (key, entry)
            for key, entry in self._items.items()
            if entry["score"] < threshold
        ]
        if not candidates:
            logging.error(
                "ANTI_CRAWLER risk table full with high-risk entries size=%d", len(self._items)
            )
            return False
        candidates.sort(key=lambda item: (item[1]["score"], item[1]["updated_at"]))
        remove_count = max(1, self.max_size // 20)
        for key, _ in candidates[:remove_count]:
            self._items.pop(key, None)
        logging.warning(
            "ANTI_CRAWLER risk table evicted low-risk entries count=%d size=%d",
            remove_count,
            len(self._items),
        )
        return True

    def add(self, ip, fp, delta, threshold=40):
        now = self.clock()
        with self._lock:
            self._purge(now)
            key = (ip, fp or "")
            if fp and key not in self._items and self._fps_for_ip(ip) >= self.max_fps_per_ip:
                key = (ip, "")
            entry = self._items.get(key)
            if entry is None and len(self._items) >= self.max_size:
                if not self._make_room(now, threshold):
                    ip_key = (ip, "")
                    entry = self._items.get(ip_key)
                    if entry is None:
                        raise RiskCapacityError("risk table full")
                    key = ip_key
            if entry is None:
                entry = {"score": 0, "created_at": now, "updated_at": now}
                self._items[key] = entry
            entry["score"] = min(100, int(entry["score"]) + int(delta))
            entry["updated_at"] = now
            entry["expires_at"] = now + self.ttl_seconds
            return entry["score"]

    def score(self, ip, fp):
        now = self.clock()
        with self._lock:
            self._purge(now)
            total = 0
            keys = [(ip, "")] if not fp else [(ip, fp), (ip, "")]
            for key in dict.fromkeys(keys):
                entry = self._items.get(key)
                if entry:
                    total += int(entry["score"])
            return min(100, total)

    def snapshot(self):
        with self._lock:
            return {key: dict(value) for key, value in self._items.items()}


class WindowCounter:
    def __init__(self, window=60, max_keys=20000, clock=None):
        self.window = window
        self.max_keys = max_keys
        self.clock = clock or time.time
        self._data = {}
        self._marks = {}
        self._lock = threading.Lock()

    def record_and_count(self, key):
        now = self.clock()
        with self._lock:
            if len(self._data) >= self.max_keys and key not in self._data:
                self._evict(now)
            values = self._data.setdefault(key, deque())
            values.append(now)
            while values and now - values[0] > self.window:
                values.popleft()
            return len(values)

    def _evict(self, now):
        expired = [key for key, values in self._data.items() if not values or now - values[-1] > self.window]
        for key in expired:
            self._data.pop(key, None)
            self._marks.pop(key, None)
        if len(self._data) >= self.max_keys:
            oldest = sorted(self._data, key=lambda key: self._data[key][-1] if self._data[key] else 0)
            for key in oldest[: max(1, self.max_keys // 10)]:
                self._data.pop(key, None)
                self._marks.pop(key, None)

    def count(self, key):
        now = self.clock()
        with self._lock:
            values = self._data.get(key)
            if not values:
                return 0
            while values and now - values[0] > self.window:
                values.popleft()
            return len(values)

    def allow_once(self, key, limit, window=60):
        now = self.clock()
        with self._lock:
            last = self._marks.get(key)
            if last is not None and now - last < window:
                return False
            if last is not None and now - last >= window and len(self._marks) >= self.max_keys:
                self._marks.clear()
            self._marks[key] = now
            return True

    def allow(self, key, limit, window=60):
        now = self.clock()
        with self._lock:
            values = self._data.get(key)
            if values is None:
                if len(self._data) >= self.max_keys:
                    self._evict(now)
                values = deque()
                self._data[key] = values
            while values and now - values[0] > window:
                values.popleft()
            if len(values) >= limit:
                return False
            values.append(now)
            return True

    def reset(self):
        with self._lock:
            self._data.clear()
            self._marks.clear()


class SlidingRateLimiter(WindowCounter):
    pass


_risk_table = RiskTable()
_request_counter = WindowCounter(window=REQUEST_RATE_WINDOW)
_probe_limiter = WindowCounter(window=60)
_not_found_counter = WindowCounter(window=60)
_sequence_tracker = {}


def risk_table():
    return _risk_table


def request_counter():
    return _request_counter


def probe_limiter():
    return _probe_limiter


def reset_state():
    _risk_table.reset()
    _request_counter.reset()
    _probe_limiter.reset()
    _not_found_counter.reset()
    _sequence_tracker.clear()


def note_response_status(handler, status):
    if not enabled() or status != 404:
        return
    try:
        ip = handler.request.remote_ip
        fp = fp_binding.request_fp(handler)
        _not_found_counter.record_and_count(("ip", ip))
        if fp:
            _not_found_counter.record_and_count(("ipfp", ip, fp))
    except Exception:
        logging.exception("Record 404 signal failed")


def enabled():
    return bool(CONF.get("ENABLE_ANTI_CRAWLER", False))


def mode():
    value = str(CONF.get("ANTI_CRAWLER_MODE", "monitor") or "monitor").strip()
    return value if value in ("monitor", "challenge", "block") else "monitor"


def threshold():
    level = str(CONF.get("ANTI_CRAWLER_LEVEL", "standard") or "standard").strip()
    return LEVEL_THRESHOLDS.get(level, LEVEL_THRESHOLDS["standard"])


def _log_sampled(key, limit=20, window=60):
    return _request_counter.allow("log:" + key, limit, window)


def is_browser_ua(ua):
    return bool(BROWSER_UA_RE.search(ua or ""))


def is_desktop_ua(ua):
    return bool(DESKTOP_UA_RE.search(ua or ""))


def client_signal_score(signals, user_agent=""):
    score = 0
    hits = []
    if signals.get("webdriver") is True:
        score += 50
        hits.append("webdriver")
    if signals.get("has_chrome") is False and "chrome" in (user_agent or "").lower():
        score += 20
        hits.append("chrome_missing")
    plugins = signals.get("plugins")
    if plugins == 0 and is_desktop_ua(user_agent):
        score += 15
        hits.append("plugins_empty")
    if signals.get("languages") == 0:
        score += 10
        hits.append("languages_empty")
    webgl = str(signals.get("webgl") or "")
    if any(token in webgl for token in ("SwiftShader", "llvmpipe", "Software")):
        score += 25
        hits.append("software_webgl")
    outer_width = signals.get("outer_width")
    outer_height = signals.get("outer_height")
    if outer_width == 0 or outer_height == 0:
        score += 15
        hits.append("outer_zero")
    return score, hits


def _client_hint_mismatch(sec_ch_ua, ua):
    if not sec_ch_ua:
        return False
    ua_match = re.search(r"(Chrome|Edg)/(\d+)", ua or "")
    if not ua_match:
        return False
    ua_major = ua_match.group(2)
    versions = re.findall(r'v="?(\d+)', sec_ch_ua)
    if not versions:
        return False
    return ua_major not in versions


def collect_server_signals(handler, path, count_rate=True):
    request = handler.request
    headers = request.headers
    ua = headers.get("User-Agent", "")
    ip = request.remote_ip
    fp = fp_binding.request_fp(handler)
    score = 0
    hits = []
    if AUTOMATION_UA_RE.search(ua or ""):
        score += 50
        hits.append("automation_ua")
    if is_browser_ua(ua):
        if not headers.get("Accept-Language") or not (
            headers.get("Sec-Fetch-Mode") or headers.get("Sec-Fetch-Site")
        ):
            score += 15
            hits.append("browser_headers_missing")
        if _client_hint_mismatch(headers.get("Sec-CH-UA", ""), ua):
            score += 20
            hits.append("ch_ua_mismatch")
    if count_rate:
        fp_rate = _request_counter.record_and_count(("ipfp", ip, fp or "")) if fp else 0
        ip_rate = _request_counter.record_and_count(("ip", ip))
        if max(fp_rate, ip_rate) > REQUEST_RATE_LIMIT:
            score += 25
            hits.append("high_frequency")
        many_404 = _not_found_counter.count(("ip", ip))
        if fp:
            many_404 = max(many_404, _not_found_counter.count(("ipfp", ip, fp)))
        if many_404 > 20:
            score += 20
            hits.append("many_404")
    sequence_score = _track_book_id_sequence(ip, path)
    if sequence_score:
        score += 20
        hits.append("id_traversal")
    return score, hits


def _track_book_id_sequence(ip, path):
    match = BOOK_ID_PATH_RE.match(path or "")
    if not match:
        return False
    raw_id = match.group(1) or match.group(2)
    try:
        book_id = int(raw_id)
    except (TypeError, ValueError):
        return False
    now = time.time()
    entries = _sequence_tracker.setdefault(ip, deque(maxlen=24))
    while entries and now - entries[0][0] > 120:
        entries.popleft()
    entries.append((now, book_id))
    if len(entries) < 8:
        return False
    recent = [item[1] for item in list(entries)[-8:]]
    if any(recent[i + 1] != recent[i] + 1 for i in range(len(recent) - 1)):
        return False
    if _sequence_tracker.get(ip + ":hit", 0) > now - 60:
        return False
    _sequence_tracker[ip + ":hit"] = now
    return True


def encode_next_b64(uri):
    value = (uri or "/").encode("utf-8")
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def decode_next_b64(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        padded = text + "=" * (-len(text) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return ""
    return safe_relative_next(decoded)


def safe_relative_next(raw):
    if not raw or not isinstance(raw, str):
        return ""
    value = raw.strip()
    if not value.startswith("/") or value.startswith("//"):
        return ""
    if "\\" in value or UNSAFE_NEXT_CHARS_RE.search(value):
        return ""
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return ""
    return value


def api_exempt(handler, path):
    if getattr(handler, "_device_auth", False) or getattr(handler, "_login_via_token", False):
        return True
    if any(path.startswith(prefix) for prefix in API_EXEMPT_PREFIXES):
        return True
    if any(path.startswith(prefix) for prefix in GET_MEDIA_PREFIXES):
        return True
    request = handler.request
    if path.startswith("/opds") or handler.get_argument("from", "") == "opds":
        return True
    if path.startswith("/api/book/") and handler.get_argument("dl", ""):
        filename = path.rsplit("/", 1)[-1]
        if "." in filename:
            bid, fmt = filename.split(".", 1)
            parse_sign = getattr(handler, "parse_download_sign", None)
            if callable(parse_sign):
                try:
                    if parse_sign(handler.get_argument("dl", ""), bid, fmt):
                        return True
                except Exception:
                    logging.exception("Parse download sign failed in anti-crawler exemption")
    return False


def html_is_navigation(path):
    raw = path or "/"
    last = raw.rsplit("/", 1)[-1]
    if "." in last:
        return False
    return True


def html_exempt(path):
    normalized = (path or "/").rstrip("/") or "/"
    if normalized in HTML_EXEMPT_EXACT:
        return True
    if any(path.startswith(prefix) for prefix in HTML_EXEMPT_PREFIXES):
        return True
    return False


def _write_json(handler, status, payload):
    handler.set_status(status)
    handler.set_header("Content-Type", "application/json; charset=UTF-8")
    handler.set_header("Cache-Control", "no-store")
    handler.write(payload)


def _write_html_page(handler, status, title, message):
    handler.set_status(status)
    handler.set_header("Content-Type", "text/html; charset=UTF-8")
    handler.set_header("Cache-Control", "no-store")
    body = (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><meta name=\"viewport\" "
        "content=\"width=device-width,initial-scale=1\"><title>%s</title></head>"
        "<body><h1>%s</h1><p>%s</p></body></html>"
    ) % (title, title, message)
    handler.write(body)


def _uid_for_handler(handler):
    user = getattr(handler, "current_user", None)
    if user is not None:
        try:
            return int(user.id)
        except Exception:
            return 0
    bind = fp_binding.read_bind(handler)
    if bind:
        try:
            return int(bind.get("uid", 0) or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _refresh_digest_mismatch(handler, bind):
    expected = str(bind.get("refresh_hash") or "")
    if not expected:
        return False
    actual = fp_binding.refresh_hash(fp_binding.refresh_token_value(handler))
    return not hmac.compare_digest(expected, actual)


def _binding_checks(handler, user=None):
    """返回 (额外分数, 信号列表, 是否绑定异常)。"""
    if not fp_binding.binding_enabled():
        return 0, [], False
    ip = handler.request.remote_ip
    fp = fp_binding.request_fp(handler)
    if user is not None:
        status, bind = fp_binding.verify_binding(handler, user, for_refresh=False)
        if status == "version_mismatch":
            fp_binding.audit_binding_status(status, handler, user=user, path=handler.request.path)
            fp_binding.clear_security_cookies(handler)
            return 0, [status], False
        if status in ("bind_missing", "fp_missing", "fp_mismatch", "refresh_mismatch"):
            fp_binding.audit_binding_status(status, handler, user=user, path=handler.request.path)
            weight = {"fp_mismatch": 40, "fp_missing": 20, "bind_missing": 20, "refresh_mismatch": 40}[status]
            return weight, [status], True
        if bind and _refresh_digest_mismatch(handler, bind):
            fp_binding.audit_binding_status(
                "refresh_mismatch", handler, user=user, path=handler.request.path
            )
            return 40, ["refresh_mismatch"], True
        return 0, [], False
    bind = fp_binding.read_bind(handler)
    score = 0
    hits = []
    issue = False
    if bind:
        bind_fp = fp_binding.normalize_fp(bind.get("fp"))
        if not fp:
            score += 20
            hits.append("fp_missing")
            issue = True
        elif fp != bind_fp:
            score += 40
            hits.append("fp_mismatch")
            issue = True
        elif _refresh_digest_mismatch(handler, bind):
            score += 40
            hits.append("refresh_mismatch")
            issue = True
        if issue:
            fp_binding.audit_binding_status(hits[0], handler, user=None, path=handler.request.path)
    else:
        has_session = bool(
            handler.get_secure_cookie("user_id") and handler.get_secure_cookie(fp_binding.REFRESH_COOKIE)
        )
        if has_session:
            score += 20
            hits.append("bind_missing")
            issue = True
            fp_binding.audit_binding_status(
                "bind_missing", handler, user=None, path=handler.request.path
            )
    return score, hits, issue


def _record_risk(ip, fp, delta):
    if delta <= 0:
        return _risk_table.score(ip, fp)
    try:
        return _risk_table.add(ip, fp, delta, threshold())
    except RiskCapacityError:
        logging.error("ANTI_CRAWLER risk capacity hit ip=%s fp_prefix=%s", ip, fp[:11])
        return _risk_table.score(ip, fp)


def add_risk(ip, fp, delta):
    return _record_risk(ip, fp, delta)


def _audit_hit(handler, ip, fp, score, hits, outcome):
    key = "%s:%s:%s" % (ip, fp[:11], outcome)
    if not _log_sampled(key, 20, 60):
        return
    event = "SECURITY_RISK_HIT" if outcome != "blocked" else "SECURITY_BLOCKED"
    audit_auth(
        event,
        "security",
        "",
        ip,
        path=handler.request.path,
        fp=fp[:11],
        score=score,
        hits=",".join(hits),
        action=outcome,
    )
    logging.info(
        "ANTI_CRAWLER event=%s action=%s score=%s hits=%s ip=%s fp_prefix=%s path=%s",
        event,
        outcome,
        score,
        ",".join(hits),
        ip,
        fp[:11],
        handler.request.path,
    )


def guard_api_request(handler):
    if not enabled():
        return False
    path = handler.request.path or "/"
    if not (path.startswith("/api/") or path.startswith("/get/extract/")):
        return False
    if api_exempt(handler, path):
        return False
    ip = handler.request.remote_ip
    fp = fp_binding.request_fp(handler)
    user = getattr(handler, "current_user", None)
    try:
        server_score, hits = collect_server_signals(handler, path)
        bind_score, bind_hits, binding_issue = _binding_checks(handler, user=user)
        delta = server_score + bind_score
        hits.extend(bind_hits)
        if delta > 0:
            total = _record_risk(ip, fp, delta)
            logging.debug(
                "ANTI_CRAWLER api request path=%s delta=%s total=%s hits=%s",
                path,
                delta,
                total,
                ",".join(hits),
            )
        else:
            total = _risk_table.score(ip, fp)
    except Exception:
        logging.exception("ANTI_CRAWLER api guard failed path=%s", path)
        if mode() == "monitor":
            return False
        _write_json(handler, 403, {"err": "security.blocked", "msg": _("检测到异常访问，请稍后重试")})
        raise web.Finish()
    if total < threshold():
        return False
    current_mode = mode()
    if current_mode == "monitor":
        _audit_hit(handler, ip, fp, total, hits, "monitor")
        return False
    if current_mode == "challenge":
        uid = _uid_for_handler(handler)
        if fp_binding.has_valid_sec_pass(handler, uid, "challenge"):
            return False
        if not _challenge_available():
            logging.error("ANTI_CRAWLER challenge unavailable: captcha disabled or provider unavailable")
            _audit_hit(handler, ip, fp, total, hits, "verify_unavailable")
            if binding_issue:
                fp_binding.clear_security_cookies(handler)
            _write_json(
                handler,
                403,
                {"err": "security.verify_unavailable", "msg": _("人机验证未开启或暂不可用，暂时无法完成验证")},
            )
            raise web.Finish()
        _audit_hit(handler, ip, fp, total, hits, "challenge")
        _write_json(
            handler,
            403,
            {"err": "security.challenge", "msg": _("检测到异常访问，请完成人机验证")},
        )
        raise web.Finish()
    _audit_hit(handler, ip, fp, total, hits, "blocked")
    if binding_issue:
        fp_binding.clear_security_cookies(handler)
    _write_json(
        handler,
        403,
        {"err": "security.blocked", "msg": _("检测到异常访问，请稍后重试")},
    )
    raise web.Finish()


def _challenge_available():
    try:
        from webserver.base import captcha

        return captcha.provider_available()
    except Exception:
        logging.exception("Check captcha availability failed")
        return False


def guard_html_request(handler):
    if not enabled():
        return False
    path = handler.request.path or "/"
    if not html_is_navigation(path) or html_exempt(path):
        return False
    ip = handler.request.remote_ip
    fp = fp_binding.request_fp(handler)
    try:
        server_score, hits = collect_server_signals(handler, path)
        bind_score, bind_hits, binding_issue = _binding_checks(handler, user=None)
        delta = server_score + bind_score
        hits.extend(bind_hits)
        if delta > 0:
            total = _record_risk(ip, fp, delta)
            logging.debug(
                "ANTI_CRAWLER html navigation path=%s delta=%s total=%s hits=%s",
                path,
                delta,
                total,
                ",".join(hits),
            )
        else:
            total = _risk_table.score(ip, fp)
    except Exception:
        logging.exception("ANTI_CRAWLER html guard failed path=%s", path)
        if mode() == "monitor":
            return False
        _write_html_page(handler, 403, _("访问受限"), _("检测到异常访问，请稍后重试"))
        raise web.Finish()
    if total < threshold():
        return False
    current_mode = mode()
    if current_mode == "monitor":
        _audit_hit(handler, ip, fp, total, hits, "monitor")
        return False
    if current_mode == "challenge":
        uid = _uid_for_handler(handler)
        if fp_binding.has_valid_sec_pass(handler, uid, "challenge"):
            return False
        if not _challenge_available():
            logging.error("ANTI_CRAWLER html challenge unavailable: captcha disabled or provider unavailable")
            _audit_hit(handler, ip, fp, total, hits, "verify_unavailable")
            if binding_issue:
                fp_binding.clear_security_cookies(handler)
            _write_html_page(
                handler,
                403,
                _("访问受限"),
                _("人机验证未开启或暂不可用，暂时无法完成验证"),
            )
            raise web.Finish()
        _audit_hit(handler, ip, fp, total, hits, "challenge")
        uri = handler.request.uri if hasattr(handler.request, "uri") else path
        target = "/security/verify?next_b64=" + encode_next_b64(uri)
        handler.set_header("Cache-Control", "no-store")
        handler.redirect(target)
        raise web.Finish()
    _audit_hit(handler, ip, fp, total, hits, "blocked")
    if binding_issue:
        fp_binding.clear_security_cookies(handler)
    _write_html_page(handler, 403, _("访问受限"), _("检测到异常访问，请稍后重试"))
    raise web.Finish()
