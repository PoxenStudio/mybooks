#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import base64
import hashlib
import hmac
import logging
import os
import secrets

from webserver import loader

CONF = loader.get_settings()

KEY_FILE_NAME = "weread_secret.key"
PREFIX = b"v1"
SALT_BYTES = 16
KEY_BYTES = 32
PBKDF2_ROUNDS = 120000


class SecretBoxError(Exception):
    pass


def _settings_dir():
    path = str(CONF.get("settings_path") or "").strip()
    if path and os.path.isdir(path):
        return path
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _decode_master(raw):
    raw = raw.strip()
    if not raw:
        raise SecretBoxError("empty master key")
    try:
        decoded = base64.b64decode(raw, validate=True)
        if len(decoded) >= KEY_BYTES:
            return decoded[:KEY_BYTES]
    except Exception:
        pass
    try:
        decoded = bytes.fromhex(raw)
        if len(decoded) >= KEY_BYTES:
            return decoded[:KEY_BYTES]
    except ValueError:
        pass
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _load_master_key():
    configured = os.environ.get("MYBOOKS_WEREAD_SECRET", "").strip()
    if configured:
        return _decode_master(configured)
    path = os.path.join(_settings_dir(), KEY_FILE_NAME)
    try:
        with open(path, encoding="utf-8") as handle:
            content = handle.read().strip()
        if content:
            return _decode_master(content)
    except FileNotFoundError:
        pass
    except Exception as err:
        logging.warning("[weread] read secret key failed: %s", err)
    generated = base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode("ascii")
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(generated)
        os.chmod(path, 0o600)
        logging.info("[weread] generated secret key at %s", path)
    except OSError:
        env = os.environ.get("MYBOOKS_REQUIRE_PERSISTENT_WEREAD_SECRET", "").lower()
        if env in ("1", "true", "yes"):
            raise SecretBoxError("failed to persist weread secret key")
        logging.warning("[weread] failed to persist secret key at %s", path)
    return base64.b64decode(generated)


def _derive_keys(master, salt):
    derived = hashlib.pbkdf2_hmac("sha256", master, salt, PBKDF2_ROUNDS, dklen=KEY_BYTES * 2)
    return derived[:KEY_BYTES], derived[KEY_BYTES:]


def _keystream_xor(key, data):
    output = bytearray(len(data))
    counter = 0
    offset = 0
    while offset < len(data):
        block = hashlib.sha256(key + counter.to_bytes(4, "big")).digest()
        take = min(len(block), len(data) - offset)
        for index in range(take):
            output[offset + index] = data[offset + index] ^ block[index]
        offset += take
        counter += 1
    return bytes(output)


def encrypt(plaintext, master=None):
    if not isinstance(plaintext, str) or not plaintext:
        raise SecretBoxError("plaintext must be non-empty string")
    master = master or _load_master_key()
    salt = secrets.token_bytes(SALT_BYTES)
    enc_key, mac_key = _derive_keys(master, salt)
    ciphertext = _keystream_xor(enc_key, plaintext.encode("utf-8"))
    body = PREFIX + salt + ciphertext
    mac = hmac.new(mac_key, body, hashlib.sha256).digest()
    return base64.b64encode(body + mac).decode("ascii")


def decrypt(token, master=None):
    if not isinstance(token, str) or not token:
        raise SecretBoxError("ciphertext must be non-empty string")
    master = master or _load_master_key()
    try:
        raw = base64.b64decode(token, validate=True)
    except Exception as err:
        raise SecretBoxError("invalid ciphertext encoding") from err
    min_len = len(PREFIX) + SALT_BYTES + 32
    if len(raw) < min_len or not raw.startswith(PREFIX):
        raise SecretBoxError("invalid ciphertext payload")
    body, mac = raw[:-32], raw[-32:]
    salt = body[len(PREFIX):len(PREFIX) + SALT_BYTES]
    ciphertext = body[len(PREFIX) + SALT_BYTES:]
    enc_key, mac_key = _derive_keys(master, salt)
    expected = hmac.new(mac_key, body, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise SecretBoxError("ciphertext integrity check failed")
    plain = _keystream_xor(enc_key, ciphertext)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as err:
        raise SecretBoxError("invalid plaintext encoding") from err


def mask_key(api_key):
    if not api_key:
        return ""
    if len(api_key) < 8:
        return "*" * len(api_key)
    if len(api_key) >= 12:
        return f"{api_key[:4]}****{api_key[-4:]}"
    return "****" + api_key[-2:]
