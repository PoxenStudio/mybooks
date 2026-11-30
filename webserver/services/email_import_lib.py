#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""邮箱收书的纯函数工具。

保持零 calibre / 零网络依赖，便于在 Windows 上直接跑离线单测。
"""

import email
import email.policy
import email.utils
import hashlib
import os
import re

MAX_MIME_DEPTH = 10
MAX_MIME_PARTS = 100
DEFAULT_EXT_WHITELIST = ["epub", "pdf", "mobi", "azw3", "azw", "txt"]
# 服务端整封原始数据硬上限 256MB（email_import.HARD_MAX_MESSAGE_BYTES）。
# base64 膨胀 4/3、常见邮件按 76 列 CRLF 换行再叠加约 2/76，单附件最多约
# 256 / 1.37 ≈ 186MB；设置页/运行时上限必须与这个值对齐，否则配了也收不下。
MAX_ATTACHMENT_SIZE_MB = 185

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]+")
_EXT_SPLIT = re.compile(r"[,;\s]+")
_VALID_EXT = re.compile(r"[a-z0-9]{1,16}")


def normalize_ext_whitelist(value, default=None):
    """把 textarea/逗号分隔/列表都规范成小写去重后缀列表。"""
    if isinstance(value, str):
        items = _EXT_SPLIT.split(value)
    elif isinstance(value, (list, tuple, set)):
        items = []
        for item in value:
            if isinstance(item, str):
                items.extend(_EXT_SPLIT.split(item))
    else:
        items = []

    result = []
    seen = set()
    for item in items:
        ext = (item or "").strip().lower().lstrip(".")
        if not ext or not _VALID_EXT.fullmatch(ext):
            continue
        if ext not in seen:
            seen.add(ext)
            result.append(ext)
    if result:
        return result
    if isinstance(default, (list, tuple, set)):
        return list(default)
    return list(DEFAULT_EXT_WHITELIST)


def clamp_int(value, default, minimum, maximum):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return int(default)
    return max(int(minimum), min(int(maximum), number))


def as_bool(value, default=False):
    """把 checkbox/auto.py 手改值统一成 bool；"false"/"0"/"no" 不会被 bool() 误判为真。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off", ""):
            return False
    return bool(default)


def sanitize_attachment_name(name):
    """只保留安全的文件名用于展示；落盘名由服务层用 UUID 重新生成。"""
    if not name:
        return ""
    name = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    name = _CONTROL_CHARS.sub("", name).strip().strip(".")
    if len(name) > 200:
        base, ext = os.path.splitext(name)
        name = base[:180] + ext[:16]
    return name


def file_extension(name):
    ext = os.path.splitext(name or "")[1].lower().lstrip(".")
    if not ext or not _VALID_EXT.fullmatch(ext):
        return ""
    return ext


def is_allowed_extension(name, allowed):
    ext = file_extension(name)
    return bool(ext) and ext in set(allowed or [])


def sha256_hex(data):
    return hashlib.sha256(data or b"").hexdigest()


def parse_mail_bytes(raw):
    return email.message_from_bytes(raw or b"", policy=email.policy.default)


def is_auto_reply_or_dsn(msg):
    """跳过退信、自动回复和自动转发通知。"""
    auto_submitted = (msg.get("Auto-Submitted") or "no").strip().lower()
    if auto_submitted != "no":
        return True
    content_type = (msg.get_content_type() or "").lower()
    if content_type == "multipart/report":
        return True
    if (msg.get("X-Autoreply") or "").strip():
        return True
    return False


def iter_leaf_parts(msg, max_depth=MAX_MIME_DEPTH, max_parts=MAX_MIME_PARTS, stats=None):
    """带深度/部件数上限的深度优先遍历，避免恶意嵌套 MIME 拖垮解析。

    stats 传入 dict 时，被上限截断（部件数/深度超限）会置 stats["truncated"]=True；
    调用方据此提示「还有附件没被看到」，而不是把截断当成正常的无附件邮件。
    """
    stack = [(msg, 0)]
    seen = 0
    while stack:
        part, depth = stack.pop()
        seen += 1
        if seen > max_parts:
            if stats is not None:
                stats["truncated"] = True
            return
        if part.is_multipart():
            if depth >= max_depth:
                if stats is not None:
                    stats["truncated"] = True
                continue
            payload = part.get_payload()
            if not isinstance(payload, list):
                # boundary 损坏时 Python 可能给回字符串；跳过而不是让 str 进入 parts 栈。
                continue
            for sub_part in reversed(payload):
                if hasattr(sub_part, "is_multipart"):
                    stack.append((sub_part, depth + 1))
            continue
        yield part


def extract_attachments(msg, allowed_exts, max_size_bytes, max_count, skipped=None):
    """提取符合后缀/大小/数量限制的附件。

    返回 [{"name": 展示名, "ext": 后缀, "data": bytes, "size": int, "sha256": hex}]。
    不看 Content-Type，只认文件名后缀——MyBooks 自己「分享到邮箱」就是用
    application/octet-stream 发附件的。

    skipped 传入 list 时，把「后缀合法但被大小/数量上限丢弃」或「解码失败/空
    payload」的附件也记进去：
    [{"name": 展示名, "reason": "size"|"count"|"unreadable"|"truncated", "size": int}]。
    服务层据此落 message 级错误行，否则这些附件会随着邮件被标已读/移动而静默消失。
    """
    allowed = set(allowed_exts or [])
    result = []
    stats = {}
    for part in iter_leaf_parts(msg, stats=stats):
        filename = part.get_filename()
        if not filename:
            continue
        display_name = sanitize_attachment_name(filename)
        ext = file_extension(display_name)
        if ext not in allowed:
            continue
        if len(result) >= max_count:
            if skipped is not None:
                skipped.append({"name": display_name, "reason": "count", "size": 0})
            continue
        try:
            data = part.get_payload(decode=True)
        except Exception:
            if skipped is not None:
                skipped.append({
                    "name": display_name,
                    "reason": "unreadable",
                    "size": 0,
                })
            continue
        if not data:
            if skipped is not None:
                skipped.append({
                    "name": display_name,
                    "reason": "unreadable",
                    "size": 0,
                })
            continue
        if len(data) > max_size_bytes:
            if skipped is not None:
                skipped.append({
                    "name": display_name,
                    "reason": "size",
                    "size": len(data),
                })
            continue
        result.append({
            "name": display_name,
            "ext": ext,
            "data": data,
            "size": len(data),
            "sha256": sha256_hex(data),
        })
    if stats.get("truncated") and skipped is not None:
        # MIME 部件数/深度被截断：第 100 个之后的合法附件完全没被遍历到。
        skipped.append({"name": "", "reason": "truncated", "size": 0})
    return result


def parse_message_meta(msg):
    sender = msg.get("From", "") or ""
    subject = msg.get("Subject", "") or ""
    message_id = msg.get("Message-ID", "") or ""
    received_at = None
    date_header = msg.get("Date")
    if date_header:
        try:
            parsed = email.utils.parsedate_to_datetime(date_header)
        except (TypeError, ValueError, IndexError):
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone().replace(tzinfo=None)
            received_at = parsed
    return {
        "sender": str(sender)[:512],
        "subject": str(subject)[:1024],
        "message_id": str(message_id)[:512],
        "received_at": received_at,
    }


def _coerce_port(value, fallback):
    try:
        port = int(value)
    except (TypeError, ValueError):
        return int(fallback)
    if 1 <= port <= 65535:
        return port
    return int(fallback)


def split_host_port(value, default_port=993):
    """把地址拆成 (host, port)，兼容中英文冒号和 [IPv6]:port。

    旧配置可能把端口写在服务器地址里；设置页读取时用它迁移到独立端口栏。
    default_port 来自前端/旧配置，可能是空串或非数字，这里统一兜底，
    避免设置页保存时因一个空端口字段整个请求 500。
    """
    default_port = _coerce_port(default_port, 993)
    value = str(value or "").strip().replace("：", ":")
    if not value:
        return "", int(default_port)
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.split("/", 1)[0].strip()
    port = int(default_port)
    if value.startswith("["):
        end = value.find("]")
        if end > 0:
            host = value[1:end]
            rest = value[end + 1:]
            if rest.startswith(":") and rest[1:].isdigit():
                port = int(rest[1:])
        else:
            host = value.strip("[]")
    else:
        host = value
        candidate_host, sep, candidate_port = value.rpartition(":")
        if sep and candidate_port.isdigit():
            host = candidate_host
            port = int(candidate_port)
    return host.strip().strip("[]"), port


def parse_server_address(value, default_port=993):
    """在 split_host_port 基础上保留 smtp.xxx -> imap.xxx 的推导。"""
    host, port = split_host_port(value, default_port)
    if host.startswith("smtp."):
        host = "imap." + host[len("smtp."):]
    return host, port


def derive_imap_server(value):
    """从服务器地址推导 IMAP 主机（兼容旧调用方）。"""
    host, _port = parse_server_address(value)
    return host


def contains_control_chars(value):
    """拒绝 CR/LF/NUL 等控制字符，避免拼进 IMAP 命令造成注入。"""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in str(value or ""))


def mailbox_key(server, username, folder):
    """轮询游标/去重的邮箱键：server 用 host:port，换服务器后不沿用旧游标。"""
    return "%s/%s/%s" % (server or "", username or "", folder or "INBOX")


def is_within_dir(root, path):
    try:
        root = os.path.realpath(root)
        target = os.path.realpath(path)
        return os.path.commonpath([root, target]) == root
    except (ValueError, OSError):
        return False
