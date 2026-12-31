#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import bcrypt
import hashlib
import hmac
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass

BCRYPT_MIN_ROUNDS = 10
BCRYPT_MAX_ROUNDS = 14
BCRYPT_DEFAULT_ROUNDS = 12


@dataclass(frozen=True)
class PasswordVerifyResult:
    ok: bool
    needs_upgrade: bool = False


@dataclass(frozen=True)
class RateLimitDecision:
    blocked: bool
    retry_after: int = 0


@dataclass(frozen=True)
class RateLimitPolicy:
    account_limit: int
    ip_limit: int
    window_seconds: int
    lock_seconds: int

# 密码错误率限制策略
# 同IP同账号： 5 分钟内 8 次失败
# 同IP: 5 分钟内 30 次失败
POLICIES = {
    "web": RateLimitPolicy(8, 30, 300, 300),
    "device": RateLimitPolicy(15, 100, 300, 120),
    "reset": RateLimitPolicy(5, 20, 900, 900),
    "captcha": RateLimitPolicy(30, 30, 60, 60),
    "probe": RateLimitPolicy(60, 60, 60, 60),
}


def password_rounds():
    try:
        from webserver.loader import get_settings

        value = int(get_settings().get("PASSWORD_BCRYPT_ROUNDS", BCRYPT_DEFAULT_ROUNDS))
        return min(BCRYPT_MAX_ROUNDS, max(BCRYPT_MIN_ROUNDS, value))
    except (TypeError, ValueError):
        return BCRYPT_DEFAULT_ROUNDS


def hash_password(raw_password, rounds=None):
    cost = rounds or password_rounds()
    raw_bytes = raw_password.encode("UTF-8")[:72]
    salt = bcrypt.gensalt(rounds=cost)
    encoded = bcrypt.hashpw(raw_bytes, salt).decode("UTF-8")
    return "bcrypt$%d$%s" % (cost, encoded.split("$", 3)[3])


def verify_password(raw_password, stored_password, stored_salt):
    if not stored_password:
        return PasswordVerifyResult(False)
    try:
        if stored_password.startswith("bcrypt$"):
            parts = stored_password.split("$", 2)
            if len(parts) != 3:
                return PasswordVerifyResult(False)
            cost = int(parts[1])
            if cost < 4 or cost > 31:
                return PasswordVerifyResult(False)
            encoded = "$2b$%02d$%s" % (cost, parts[2])
            raw_bytes = raw_password.encode("UTF-8")[:72]
            matched = bcrypt.checkpw(raw_bytes, encoded.encode("UTF-8"))
            return PasswordVerifyResult(matched, False)

        if stored_salt == "__bcrypt__":
            encoded = stored_password.encode("UTF-8")
            raw_bytes = raw_password.encode("UTF-8")[:72]
            try:
                matched = bcrypt.checkpw(raw_bytes, encoded)
            except ValueError:
                logging.warning("Invalid legacy bcrypt hash format")
                return PasswordVerifyResult(False)
            cost = int(stored_password.split("$")[2])
            return PasswordVerifyResult(matched, matched and cost < password_rounds())

        p1 = hashlib.sha256(raw_password.encode("UTF-8")).hexdigest()
        p2 = hashlib.sha256((stored_salt + p1).encode("UTF-8")).hexdigest()
        matched = hmac.compare_digest(p2, stored_password)
        return PasswordVerifyResult(matched, matched)
    except (ValueError, TypeError, IndexError, UnicodeEncodeError):
        logging.warning("Invalid password hash format during authentication")
        return PasswordVerifyResult(False)


_DUMMY_HASH = None
_DUMMY_HASH_LOCK = threading.Lock()


def verify_dummy_password(raw_password):
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        with _DUMMY_HASH_LOCK:
            if _DUMMY_HASH is None:
                _DUMMY_HASH = hash_password("mybooks-dummy-password")
    verify_password(raw_password, _DUMMY_HASH, "__bcrypt__")


def audit_auth(event, scope, username, ip, user_id=None, **fields):
    safe_username = str(username or "").replace("\r", " ").replace("\n", " ")[:200]
    safe_ip = str(ip or "").replace("\r", " ").replace("\n", " ")[:80]
    details = {
        "event": event,
        "scope": scope,
        "username": safe_username,
        "ip": safe_ip,
        "user_id": user_id or "",
    }
    details.update(fields)
    message = "AUTH_AUDIT " + " ".join("%s=%s" % (key, value) for key, value in details.items())
    if event in (
        "AUTH_LOGIN_FAILED",
        "AUTH_RATE_LIMITED",
        "AUTH_RESET_MAIL_FAILED",
        "CAPTCHA_FAILED",
        "SECURITY_RISK_HIT",
        "SECURITY_COOKIE_FP_MISMATCH",
        "SECURITY_FP_BIND_MISSING",
        "SECURITY_FP_MISSING",
        "SECURITY_FP_UNBOUND",
        "SECURITY_BLOCKED",
    ):
        logging.warning(message)
    else:
        logging.info(message)


class LoginRateLimiter:
    def __init__(self, policies=None, clock=None, max_keys=10000):
        self.policies = policies or POLICIES
        self.clock = clock or time.monotonic
        self.max_keys = max_keys
        self._failures = {}
        self._locked_until = {}
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()

    @staticmethod
    def _normalize(username):
        return (username or "").strip().lower()[:200]

    def _keys(self, scope, username, ip):
        account = "account:%s:%s:%s" % (scope, self._normalize(username), ip or "")
        source_ip = "ip:%s:%s" % (scope, ip or "")
        return account, source_ip

    def _policy(self, scope):
        return self.policies.get(scope, self.policies.get("device", next(iter(self.policies.values()))))

    def _retry_after(self, keys, now):
        until = max(self._locked_until.get(key, 0) for key in keys)
        return max(0, int(math.ceil(until - now)))

    def check(self, scope, username, ip):
        now = self.clock()
        keys = self._keys(scope, username, ip)
        with self._lock:
            retry_after = self._retry_after(keys, now)
        if retry_after > 0:
            return RateLimitDecision(True, retry_after)
        return RateLimitDecision(False)

    def record_failure(self, scope, username, ip):
        policy = self._policy(scope)
        now = self.clock()
        keys = self._keys(scope, username, ip)
        limits = (policy.account_limit, policy.ip_limit)
        retry_after = 0
        with self._lock:
            self._cleanup(now, policy.window_seconds)
            for key, limit in zip(keys, limits):
                failures = self._failures.setdefault(key, deque())
                failures.append(now)
                while failures and now - failures[0] > policy.window_seconds:
                    failures.popleft()
                if len(failures) >= limit:
                    self._locked_until[key] = now + policy.lock_seconds
                    retry_after = max(retry_after, policy.lock_seconds)
            return RateLimitDecision(retry_after > 0, retry_after)

    def record_success(self, scope, username, ip):
        account_key, _ = self._keys(scope, username, ip)
        with self._lock:
            self._failures.pop(account_key, None)
            self._locked_until.pop(account_key, None)

    def _cleanup(self, now, window):
        if len(self._failures) < self.max_keys:
            return
        expired = [key for key, values in self._failures.items() if not values or now - values[-1] > window]
        for key in expired:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)
        if len(self._failures) >= self.max_keys:
            oldest = sorted(self._failures, key=lambda key: self._failures[key][-1])[: self.max_keys // 10]
            for key in oldest:
                self._failures.pop(key, None)
                self._locked_until.pop(key, None)


login_rate_limiter = LoginRateLimiter()
