# -*- coding: utf-8 -*-
"""MyReader static-embed server for mybooks-desktop.

Serves the statically exported MyReader web app (`next build` with
``output: 'export'``) on its own loopback port and provides the small
``/api/mybooks/*`` compatibility layer the exported JS expects, because a
static build has no Next.js API routes. Every non-MyReader path is reverse
proxied to the local MyBooks/Tornado server so ``window.location.origin`` keeps
working for cookies, covers and files.

Deployment shape::

    browser ──> MyBooks :8080  (Tornado, unchanged upstream)
                    └─ /readerx/* 302 ──> MyReader static :9100
    browser ──> MyReader static :9100
                    ├─ /readerx/*, /_next/*, /reader*   static files
                    └─ everything else ───────────────> MyBooks :8080

Running it in its own thread + IOLoop (Tornado objects are not thread-safe)
keeps the embedded server independent from the MyBooks IOLoop.

Security notes
--------------
- Static files are resolved below ``static_root`` only (no traversal).
- The proxy target is always the configured MyBooks origin; client-supplied
  ``host`` values must equal that origin or the request's own origin.
- The MyBooks cookie is never sent to a third-party host.
- Errors are reported as short JSON/plain text, never stack traces.
"""
from __future__ import annotations

import asyncio
import http.client
import ipaddress
import json
import logging
import math
import mimetypes
import os
import posixpath
import re
import ssl
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Optional

import tornado.httpserver
import tornado.ioloop
import tornado.netutil
import tornado.web

LOG = logging.getLogger("mybooks.reader_static")

MIME_BY_EXT = {
    ".epub": "application/epub+zip",
    ".pdf": "application/pdf",
    ".fb2": "application/x-fictionbook+xml",
    ".cbz": "application/vnd.comicbook+zip",
}
STREAMABLE_FORMATS = frozenset(fmt.lstrip(".") for fmt in MIME_BY_EXT)

STATIC_MIME_OVERRIDES = {
    ".mjs": "text/javascript; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}

# Paths (first segment) that belong to the exported MyReader app. Everything
# else is handed to MyBooks: its homepage, /library, /book/*, /login, /get/*,
# /opds*, /webdav*, /api/* (except /api/mybooks/*), etc.
MYREADER_STATIC_PREFIXES = (
    "_next", "assets", "fonts", "images", "locales", "vendor",
)
MYREADER_STATIC_FILES = (
    "runtime-config.js", "404.html", "favicon.ico", "apple-touch-icon.png",
    "icon.png", "icon-tiny.png", "manifest.json", "reader.txt",
)

# Next.js pages exported from app/src/app + app/src/pages. `readerx` and
# `reader` are handled explicitly (single page + query route).
MYREADER_PAGE_PREFIXES = ("readerx", "reader")

HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
})

REQUEST_HEADER_BLOCKLIST = HOP_BY_HOP | {
    "host", "content-length", "accept-encoding", "origin",
    # MyBooks is started with xheaders=True and trusts these; a LAN/same-origin
    # client must not be able to spoof its IP/scheme/host through the proxy.
    "x-forwarded-for", "x-forwarded-host", "x-forwarded-port",
    "x-forwarded-proto", "x-forwarded-server", "x-real-ip", "x-scheme",
    "forwarded", "via",
}
RESPONSE_HEADER_BLOCKLIST = HOP_BY_HOP | {"content-length", "connection"}

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_RESOURCE_BYTES = 64 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
DEFAULT_TIMEOUT = 30
UPSTREAM_CHUNK = 64 * 1024
SITE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
POSITIVE_ID_RE = re.compile(r"^[1-9]\d{0,17}$")
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# MyDict has no CORS headers; web builds relay through the server. Certificate
# validation is disabled for user-configured LAN servers with self-signed
# certs (same as MyReader's Node implementation: rejectUnauthorized: false).
MYDICT_INSECURE_CTX = ssl.create_default_context()
MYDICT_INSECURE_CTX.check_hostname = False
MYDICT_INSECURE_CTX.verify_mode = ssl.CERT_NONE


def _json_loads_strict(text: str):
    """Reject NaN/Infinity: they are not valid JSON and serialize back as
    non-standard tokens that other clients (and the browser's JSON.parse) reject."""

    def reject(value):
        raise ValueError("invalid JSON constant: %s" % value)

    return json.loads(text, parse_constant=reject)

BAIKE_USER_AGENT = (
    "Mozilla/5.0 (Linux; U; Android 16;) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/144.0.0.0 Mobile Safari/537.36"
)


class ReaderStaticError(RuntimeError):
    pass


def _is_loopback_host(host: str) -> bool:
    host = (host or "").strip("[]").lower().rstrip(".")
    if host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
        if addr.version == 6 and addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.is_loopback
        return addr.is_loopback
    except ValueError:
        return False


def _canonical_host(host: str) -> str:
    host = (host or "").strip("[]").lower().rstrip(".")
    return host


def canonical_origin(url: str) -> str:
    """Lower-case scheme/host, drop default ports, bracket IPv6, reject junk."""
    if not isinstance(url, str) or not url:
        raise ValueError("empty origin")
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("unsupported scheme")
    host = parts.hostname
    if not host:
        raise ValueError("missing host")
    port = parts.port
    default = 443 if scheme == "https" else 80
    if port in (None, default):
        port = None
    netloc = _bracket_host(_canonical_host(host))
    if port is not None:
        netloc += ":%d" % port
    return "%s://%s" % (scheme, netloc)


def origins_equivalent(left: str, right: str) -> bool:
    """Compare origins, treating localhost/127.0.0.1/[::1] as the same host."""
    try:
        a, b = canonical_origin(left), canonical_origin(right)
    except ValueError:
        return False
    if a == b:
        return True
    pa, pb = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    return (pa.scheme == pb.scheme and pa.port == pb.port
            and _is_loopback_host(pa.hostname or "")
            and _is_loopback_host(pb.hostname or ""))


def _decode_path_segment(raw: str) -> str:
    """Decode one URL path segment exactly once; reject double encoding."""
    if "%25" in raw.upper():
        raise ValueError("double-encoded path segment")
    decoded = urllib.parse.unquote(raw)
    if (not decoded or decoded in (".", "..") or "/" in decoded or "\\" in decoded
            or "\x00" in decoded or any(ord(ch) < 0x20 for ch in decoded)):
        raise ValueError("invalid path segment")
    return decoded


def _decode_base_segment(raw: str) -> str:
    """Decode the encoded MyDict base URL segment (contains '://' by design)."""
    if "%25" in raw.upper():
        raise ValueError("double-encoded server URL")
    decoded = urllib.parse.unquote(raw)
    if (not decoded or "\\" in decoded or "\x00" in decoded
            or any(ord(ch) < 0x20 for ch in decoded)):
        raise ValueError("invalid server URL segment")
    return decoded


def _quote_url_path(path: str) -> str:
    """Percent-encode each path segment, preserving '/' separators."""
    return "/".join(urllib.parse.quote(seg, safe="") for seg in (path or "/").split("/"))


def _strict_http_url(raw: str):
    """Parse a user-supplied http(s) URL with no credentials/fragments/ambiguity."""
    if not isinstance(raw, str) or not raw or "%25" in raw.upper():
        raise ValueError("invalid URL")
    if any(ord(ch) < 0x20 for ch in raw):
        raise ValueError("invalid URL")
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("only http(s) URLs are supported")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("invalid port") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("invalid port")
    if parts.username or parts.password:
        raise ValueError("credentials are not allowed")
    if parts.fragment:
        raise ValueError("fragments are not allowed")
    raw_path = parts.path or "/"
    if "%2f" in raw_path.lower() or "%5c" in raw_path.lower():
        raise ValueError("encoded path separators are not allowed")
    path = urllib.parse.unquote(raw_path)
    if "\\" in path or "\x00" in path:
        raise ValueError("invalid URL path")
    if any(seg in ("..", ".") for seg in path.split("/")):
        raise ValueError("path traversal is not allowed")
    return parts


def json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _bracket_host(host: str) -> str:
    return "[%s]" % host if ":" in host and not host.startswith("[") else host


def _within_root(root: str, candidate: str) -> bool:
    try:
        root_real = os.path.normcase(os.path.realpath(root))
        cand_real = os.path.normcase(os.path.realpath(candidate))
    except OSError:
        return False
    return cand_real == root_real or cand_real.startswith(root_real + os.sep)


def _static_path(static_root: str, url_path: str) -> Optional[str]:
    """Resolve a URL path to a file under static_root; None if invalid/absent."""
    decoded = urllib.parse.unquote(url_path or "")
    decoded = decoded.replace("\\", "/")
    if "\x00" in decoded:
        return None
    parts = [p for p in decoded.split("/") if p not in ("", ".")]
    if any(p == ".." or ":" in p for p in parts):
        return None
    candidate = os.path.join(static_root, *parts)
    if not _within_root(static_root, candidate):
        return None
    if os.path.isdir(candidate):
        index = os.path.join(candidate, "index.html")
        return index if os.path.isfile(index) else None
    return candidate if os.path.isfile(candidate) else None


def _mime_for(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in STATIC_MIME_OVERRIDES:
        return STATIC_MIME_OVERRIDES[ext]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"


@dataclass
class ReaderStaticConfig:
    static_root: str
    mybooks_origin: str
    library_root: str
    data_dir: str
    mydict_url: str = ""
    mydict_token: str = ""
    mydict_settings_dir: str = ""
    allowed_origins: tuple = ()
    mydict_max_concurrency: int = 8
    mydict_timeout: float = 30.0
    listen_port: int = 0
    extra: dict = field(default_factory=dict)

    def settings_dir(self) -> str:
        if self.mydict_settings_dir:
            return self.mydict_settings_dir
        return os.path.join(self.data_dir, "dict-settings")


class UpstreamResult:
    def __init__(self, conn, resp, method: str):
        self.conn = conn
        self.resp = resp
        self.method = method

    def close(self) -> None:
        # Never drain the response here: close() is called from the IOLoop
        # thread, and a slow/malicious upstream would otherwise block the
        # whole static server for seconds. http.client closes the socket.
        try:
            self.resp.close()
        except Exception:
            pass
        try:
            self.conn.close()
        except Exception:
            pass


async def _open_upstream(method: str, url: str, headers: dict, body: Optional[bytes],
                         timeout: float = DEFAULT_TIMEOUT,
                         insecure_tls: bool = False) -> UpstreamResult:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ReaderStaticError("unsupported scheme")
    host = parts.hostname or ""
    port = parts.port
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    if parts.scheme == "https":
        # Loopback upstream is the desktop's own self-signed HTTPS listener;
        # external dictionary servers already opt into insecure_tls explicitly.
        conn = http.client.HTTPSConnection(
            host, port, timeout=timeout,
            context=(MYDICT_INSECURE_CTX
                     if (insecure_tls or _is_loopback_host(host)) else None))
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    loop = asyncio.get_running_loop()

    def _do():
        request_headers = dict(headers)
        request_headers["Connection"] = "close"
        conn.request(method, path, body=body, headers=request_headers)
        return conn.getresponse()

    try:
        resp = await loop.run_in_executor(None, _do)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise
    return UpstreamResult(conn, resp, method)


async def _read_all(result: UpstreamResult, limit: int = MAX_JSON_BYTES) -> bytes:
    loop = asyncio.get_running_loop()
    try:
        data = await loop.run_in_executor(None, result.resp.read, limit + 1)
    finally:
        result.close()
    if len(data) > limit:
        raise ReaderStaticError("upstream response too large")
    return data


class _BaseHandler(tornado.web.RequestHandler):
    @property
    def config(self) -> ReaderStaticConfig:
        return self.settings["reader_config"]

    def log_message(self, fmt, *args):
        LOG.debug("%s %s: " + fmt, self.request.method, self.request.uri, *args)

    def set_default_headers(self):
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Referrer-Policy", "same-origin")

    def write_json(self, status: int, payload) -> None:
        self.set_status(status)
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.set_header("Cache-Control", "no-store")
        self.finish(json_bytes(payload))

    def error_json(self, status: int, message: str) -> None:
        self.write_json(status, {"error": message})

    def request_origin(self) -> str:
        proto = self.request_scheme()
        host = self.request.headers.get("X-Forwarded-Host") or self.request.host
        try:
            return canonical_origin("%s://%s" % (
                proto, host.split(",")[0].strip()))
        except ValueError:
            return ""

    def request_scheme(self) -> str:
        """Scheme the browser sees.

        TLS commonly terminates at a reverse proxy, so the connection Tornado
        sees is plain ``http`` even though the browser is on ``https``. Trust
        the first hop of ``X-Forwarded-Proto`` (never the host: the direct
        ``Host`` header stays the anti-DNS-rebinding anchor) and fall back to
        the connection protocol. Only http/https are accepted so a junk value
        cannot make origin parsing disagree with ``canonical_origin``.
        """
        forwarded = (self.request.headers.get("X-Forwarded-Proto") or "")
        forwarded = forwarded.split(",")[0].strip().lower()
        if forwarded in ("http", "https"):
            return forwarded
        return "https" if self.request.protocol == "https" else "http"

    def direct_origin(self) -> str:
        """Origin from the actual Host header (never X-Forwarded-Host).

        The scheme follows `request_scheme()` so a TLS-terminating reverse
        proxy compares against the same origin the browser reports.
        """
        try:
            return canonical_origin(
                "%s://%s" % (self.request_scheme(), self.request.host or ""))
        except ValueError:
            return ""

    def origin_allowed(self, origin: str) -> bool:
        if not origin:
            return False
        for allowed in self.config.allowed_origins:
            if origins_equivalent(origin, allowed):
                return True
        try:
            parts = urllib.parse.urlsplit(origin)
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            return False
        if not _is_loopback_host(parts.hostname or ""):
            return False
        if not self.config.listen_port:
            return True
        if port == int(self.config.listen_port):
            return True
        # A local reverse proxy may expose the reader on the scheme's default
        # port (http://host/ or https://host/), so the canonical origin can
        # carry no port at all. Do not accept that implicitly: a raw client
        # could also send `Host: localhost` to a non-default listener and
        # bypass the loopback+listen_port check. Reverse proxies must be
        # listed explicitly in MYBOOKS_READER_ALLOWED_ORIGINS.
        return False

    def browser_origin_allowed(self, origin: str) -> bool:
        """A browser-visible origin we may act as the MyBooks peer for.

        Covers the internal origin, this request's own origin (the merged
        deployment MyReader assumes), and any explicitly configured
        ``MYBOOKS_READER_ALLOWED_ORIGINS`` entry (LAN address / reverse-proxy
        hostname of the same MyBooks deployment).
        """
        if not origin:
            return False
        if origins_equivalent(origin, self.config.mybooks_origin):
            return True
        if origins_equivalent(origin, self.request_origin()):
            return True
        for allowed in self.config.allowed_origins:
            if origins_equivalent(origin, allowed):
                return True
        return False

    def check_host_origin(self, allow_same_site: bool = True) -> bool:
        """DNS-rebinding/CSRF guard for static files and read APIs.

        `allow_same_site` is needed for MyBooks <-> reader navigations on the
        same host but a different port (browser reports `same-site`); writes
        and the dictionary relay require `same-origin`.
        """
        origin = self.direct_origin()
        if not self.origin_allowed(origin):
            return False
        header_origin = self.request.headers.get("Origin")
        if header_origin and not origins_equivalent(header_origin, origin):
            return False
        fetch_site = (self.request.headers.get("Sec-Fetch-Site") or "").lower()
        allowed_sites = {"same-origin", "none"}
        if allow_same_site:
            allowed_sites.add("same-site")
        if fetch_site and fetch_site not in allowed_sites:
            return False
        return True

    def check_mydict_request(self, method: str) -> bool:
        """Host/Origin/Sec-Fetch-Site/JSON checks for the unauthenticated relay.

        The relay accepts user-supplied dictionary URLs, so it must not be
        reachable as a cross-site request from a browser: no CORS headers are
        ever returned, state-changing calls need a JSON content type and a
        same-origin Origin/Sec-Fetch-Site marker.
        """
        if not self.check_host_origin(allow_same_site=False):
            return False
        if method in ("POST", "PUT", "DELETE", "PATCH"):
            if not self.request.headers.get("Origin") and (
                    self.request.headers.get("Sec-Fetch-Site") or "").lower() not in (
                        "same-origin", "none"):
                return False
            content_type = (self.request.headers.get("Content-Type") or "")
            content_type = content_type.split(";")[0].strip().lower()
            if content_type != "application/json":
                return False
        return True

    def _forward_headers(self) -> dict:
        headers = {}
        for name, value in self.request.headers.get_all():
            if name.lower() in REQUEST_HEADER_BLOCKLIST:
                continue
            headers[name] = value
        headers["Accept-Encoding"] = "identity"
        # MyBooks runs with xheaders=True. Never trust client-supplied forwarding
        # headers (blocked above), but a loopback peer may be a real reverse
        # proxy, so forward its values; otherwise synthesize truthful ones.
        trusted = self.peer_is_loopback()
        if trusted:
            for name in ("X-Forwarded-For", "X-Forwarded-Host",
                         "X-Forwarded-Port", "X-Forwarded-Proto",
                         "X-Real-IP", "X-Scheme", "Forwarded"):
                value = self.request.headers.get(name)
                if value:
                    headers[name] = value
        headers.setdefault("X-Forwarded-For", self.request.remote_ip or "")
        proto = self.request_scheme() if trusted else (
            "https" if self.request.protocol == "https" else "http")
        headers.setdefault("X-Forwarded-Proto", proto)
        return headers

    def resolve_mybooks_host(self, host: Optional[str]) -> Optional[str]:
        """Map a client-supplied host to the internal MyBooks origin.

        Allowed: the internal origin, this request's own origin (the merged
        single-origin deployment MyReader assumes), or an explicitly
        configured browser-visible origin (``MYBOOKS_READER_ALLOWED_ORIGINS`` /
        LAN / reverse-proxy hostname). The MyReader JS takes the value from
        ``document.referrer``, i.e. the address the user actually used to reach
        MyBooks, which on a LAN or behind a proxy is not the internal origin.
        Anything else is rejected so the route can't be used as an open relay.
        Loopback aliases (localhost / 127.0.0.1 / [::1]) are equivalent.
        """
        if not host:
            return None
        try:
            origin = canonical_origin(host)
        except ValueError:
            return None
        if self.browser_origin_allowed(origin):
            return self.config.mybooks_origin.rstrip("/")
        return None

    @staticmethod
    def _content_length(resp, max_bytes: int) -> Optional[str]:
        """Validate Content-Length before any representation header is set."""
        raw = resp.getheader("Content-Length")
        if raw is None:
            return None
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        if value < 0:
            return None
        if value > max_bytes:
            raise ReaderStaticError("upstream response too large")
        return str(value)

    def _rewrite_location(self, value: str) -> str:
        """Never leak the internal loopback origin in an absolute redirect.

        MyBooks behind this proxy may answer ``Location: http://127.0.0.1:8080/...``;
        a LAN/HTTPS client cannot use that. Rewrite it to this request's
        browser-visible origin (the proxy will route the path back).
        """
        try:
            parts = urllib.parse.urlsplit(value)
        except ValueError:
            return value
        if not parts.scheme or not parts.netloc:
            return value
        try:
            origin = canonical_origin("%s://%s" % (parts.scheme, parts.netloc))
        except ValueError:
            return value
        if not origins_equivalent(origin, self.config.mybooks_origin):
            return value
        visible = self.request_origin()
        if not visible:
            return value
        rewritten = visible.rstrip("/") + (parts.path or "/")
        if parts.query:
            rewritten += "?" + parts.query
        if parts.fragment:
            rewritten += "#" + parts.fragment
        return rewritten

    async def stream_upstream(self, result: UpstreamResult, include_body: bool,
                              extra_headers: Optional[dict] = None,
                              max_bytes: int = MAX_RESOURCE_BYTES) -> None:
        resp = result.resp
        try:
            length = self._content_length(resp, max_bytes)
        except ReaderStaticError:
            result.close()
            raise
        self.set_status(resp.status)
        content_type = resp.getheader("Content-Type")
        if content_type:
            self.set_header("Content-Type", content_type)
        for name, value in resp.getheaders():
            lower = name.lower()
            if lower in RESPONSE_HEADER_BLOCKLIST or lower == "content-type":
                continue
            if lower.startswith("access-control-"):
                # Never mirror CORS grants from MyBooks; this server is
                # same-origin only and must not become a reflected CORS peer.
                continue
            if lower == "set-cookie":
                # Scope the cookie to this origin; MyBooks' Domain would point
                # at the upstream hostname, which the browser would reject.
                rewritten = ";".join(
                    part for part in value.split(";")
                    if not part.strip().lower().startswith("domain="))
                self.add_header("Set-Cookie", rewritten)
                continue
            if lower == "location":
                self.add_header("Location", self._rewrite_location(value))
                continue
            self.add_header(name, value)
        for name, value in (extra_headers or {}).items():
            self.set_header(name, value)
        if length is not None and (not include_body or result.method == "HEAD"):
            # Body streams use chunked encoding: trusting an upstream
            # Content-Length would turn a truncated upstream body into a local
            # content-length mismatch / HTTPOutputError.
            self.set_header("Content-Length", length)
        if not include_body or result.method == "HEAD":
            result.close()
            self.finish()
            return
        loop = asyncio.get_running_loop()
        sent = 0
        try:
            while True:
                chunk = await loop.run_in_executor(None, resp.read, UPSTREAM_CHUNK)
                if not chunk:
                    break
                sent += len(chunk)
                if sent > max_bytes:
                    raise ReaderStaticError("upstream response too large")
                self.write(chunk)
                await self.flush()
            self.finish()
        except Exception:
            result.close()
            if not self._finished:
                self.clear()
            raise
        finally:
            result.close()

    async def stream_resource(self, result: UpstreamResult, include_body: bool,
                              cache_control: Optional[str] = None) -> None:
        """Relay an external dictionary resource with a strict header whitelist.

        Only presentation/caching headers are mirrored. Set-Cookie,
        Access-Control-Allow-*, Location, Refresh and every other upstream
        header are dropped: these responses come from user-configured MyDict
        servers and must never be able to set cookies or CORS permissions on
        the reader origin.
        """
        resp = result.resp
        try:
            length = self._content_length(resp, MAX_RESOURCE_BYTES)
        except ReaderStaticError:
            result.close()
            raise
        self.set_status(resp.status)
        content_type = self._safe_resource_type(resp.getheader("Content-Type"))
        self.set_header("Content-Type", content_type)
        self.set_header("Cache-Control",
                        cache_control or resp.getheader("Cache-Control")
                        or "public, max-age=86400")
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Content-Security-Policy", "sandbox; default-src 'none'")
        corp = (resp.getheader("Cross-Origin-Resource-Policy") or "").strip().lower()
        if corp in ("same-origin", "same-site", "cross-origin"):
            self.set_header("Cross-Origin-Resource-Policy", corp)
        encoding = resp.getheader("Content-Encoding")
        if encoding:
            # We request identity; only mirror an encoding the server chose
            # explicitly, so the bytes and the header stay consistent.
            self.set_header("Content-Encoding", encoding)
        accept_ranges = (resp.getheader("Accept-Ranges") or "").strip().lower()
        if accept_ranges in ("bytes", "none"):
            self.set_header("Accept-Ranges", accept_ranges)
        if resp.status == 206:
            content_range = resp.getheader("Content-Range")
            if content_range:
                self.set_header("Content-Range", content_range)
        if length is not None and (not include_body or result.method == "HEAD"):
            self.set_header("Content-Length", length)
        if not include_body or result.method == "HEAD":
            result.close()
            self.finish()
            return
        loop = asyncio.get_running_loop()
        sent = 0
        try:
            while True:
                chunk = await loop.run_in_executor(None, resp.read, UPSTREAM_CHUNK)
                if not chunk:
                    break
                sent += len(chunk)
                if sent > MAX_RESOURCE_BYTES:
                    raise ReaderStaticError("upstream response too large")
                self.write(chunk)
                await self.flush()
            self.finish()
        except Exception:
            result.close()
            if not self._finished:
                self.clear()
            raise
        finally:
            result.close()

    @staticmethod
    def _safe_resource_type(content_type: str) -> str:
        mime = (content_type or "").split(";")[0].strip().lower()
        allowed = re.match(
            r"^(?:image/[\w.+-]+|audio/[\w.+-]+|video/[\w.+-]+|font/[\w.+-]+|"
            r"text/css|application/(?:font-[\w.+-]+|x-font-[\w.+-]+|vnd\.ms-fontobject|"
            r"octet-stream|ogg))$", mime)
        return content_type if allowed else "application/octet-stream"

    async def fetch_whoami(self):
        cookie = self.request.headers.get("Cookie", "")
        url = self.config.mybooks_origin.rstrip("/") + "/api/user/whoami"
        try:
            identity = await self._upstream_json(
                "GET", url, {"Cookie": cookie} if cookie else {})
        except ReaderStaticError:
            return None
        if not isinstance(identity, dict) or identity.get("err") != "ok":
            return None
        return identity

    async def require_authenticated_user(self):
        identity = await self.fetch_whoami()
        if not identity:
            return None
        if identity.get("is_guest"):
            return None
        user_id = identity.get("userId")
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            return None
        # Same authority as MyReader's ReaderAccessGuard: a logged-in account
        # must still be allowed to read and be active. Otherwise a deactivated
        # or read-revoked account could spend the deployment-level MyDict token.
        if identity.get("canRead") is not True or identity.get("isActive") is not True:
            return None
        return identity

    def peer_is_loopback(self) -> bool:
        return _is_loopback_host(self.request.remote_ip or "")

    async def require_reader_identity(self, allow_guest: bool = True):
        """Valid MyBooks identity for dictionary relays.

        `allow_guest=True` keeps share-link guests working for user-supplied
        dictionaries; the deployment-level MyDict token (`server-query` /
        `res/server`) always needs a real account.
        """
        identity = await self.fetch_whoami()
        if not identity:
            return None
        if identity.get("canRead") is not True or identity.get("isActive") is not True:
            return None
        if identity.get("is_guest"):
            return identity if allow_guest else None
        user_id = identity.get("userId")
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            return None
        return identity


class ReaderStaticHandler(_BaseHandler):
    """Static files of the exported MyReader app."""

    async def get(self, path: str) -> None:
        await self._serve(path, include_body=True)

    async def head(self, path: str) -> None:
        await self._serve(path, include_body=False)

    async def _serve(self, path: str, include_body: bool) -> None:
        if not self.check_host_origin(allow_same_site=True):
            self.set_status(403)
            self.finish("Forbidden")
            return
        rel = (path or "").lstrip("/")
        if rel in ("readerx", "readerx/"):
            rel = "readerx/open"
        if rel.endswith("/"):
            rel = rel.rstrip("/")
        candidates = [rel] if rel else []
        if rel and "." not in posixpath.basename(rel):
            candidates += [rel + ".html", rel + "/index.html"]
        target = None
        for cand in candidates:
            target = _static_path(self.config.static_root, cand)
            if target:
                break
        if not target and rel.startswith("reader/") and rel != "reader":
            name = posixpath.basename(rel)
            # RSC payloads and other static data files are real files or 404;
            # never turn them into the legacy `/reader?ids=` redirect.
            if not name.startswith("__next.") and not name.endswith(".txt"):
                ids = rel[len("reader/"):].strip("/")
                if ids:
                    target_url = "/reader?ids=" + urllib.parse.quote(ids, safe=",")
                    if self.request.query:
                        target_url += "&" + self.request.query
                    self.redirect(target_url, permanent=False)
                    return
        if not target:
            self.set_status(404)
            self.set_header("Content-Type", "text/plain; charset=utf-8")
            self.finish("Not Found")
            return
        ext = os.path.splitext(target)[1].lower()
        if rel.startswith("_next/static/"):
            self.set_header("Cache-Control", "public, max-age=31536000, immutable")
        elif rel == "runtime-config.js":
            self.set_header("Cache-Control", "no-store, max-age=0")
        elif ext in (".html", ".txt"):
            # HTML and RSC payloads must revalidate (the app shell changed).
            self.set_header("Cache-Control", "private, no-cache, max-age=0, must-revalidate")
        else:
            self.set_header("Cache-Control", "public, max-age=86400")
        self.set_header("Content-Type", _mime_for(target))
        size = os.path.getsize(target)
        self.set_header("Content-Length", str(size))
        if not include_body:
            self.finish()
            return
        loop = asyncio.get_running_loop()
        with open(target, "rb") as f:
            while True:
                chunk = await loop.run_in_executor(None, f.read, UPSTREAM_CHUNK)
                if not chunk:
                    break
                self.write(chunk)
                await self.flush()
        self.finish()


class ApiHandler(_BaseHandler):
    """`/api/mybooks/*` compatibility layer (static export has no API routes)."""

    async def get(self, tail: str = "") -> None:
        await self._dispatch("GET", tail)

    async def head(self, tail: str = "") -> None:
        await self._dispatch("HEAD", tail)

    async def post(self, tail: str = "") -> None:
        await self._dispatch("POST", tail)

    async def put(self, tail: str = "") -> None:
        await self._dispatch("PUT", tail)

    async def delete(self, tail: str = "") -> None:
        await self._dispatch("DELETE", tail)

    async def options(self, tail: str = "") -> None:
        self.set_status(204)
        self.set_header("Allow", "GET, HEAD, POST, PUT, DELETE, OPTIONS")
        self.finish()

    async def _dispatch(self, method: str, tail: str) -> None:
        path = self.request.path
        is_write = method in ("POST", "PUT", "DELETE", "PATCH")
        if not self.check_host_origin(allow_same_site=not is_write):
            return self.error_json(403, "Forbidden")
        try:
            if path == "/api/mybooks/whoami":
                return await self._whoami(method)
            if path == "/api/mybooks/local-file":
                return await self._local_file(method)
            if path.startswith("/api/mybooks/proxy/"):
                return await self._proxy(method, path[len("/api/mybooks/proxy/"):])
            if path.startswith("/api/mybooks/cover/"):
                return await self._image(method, path[len("/api/mybooks/cover/"):], False)
            if path.startswith("/api/mybooks/avatar/"):
                return await self._image(method, path[len("/api/mybooks/avatar/"):], True)
            if path.startswith("/api/mybooks/site-dict/"):
                return await self._site_dict(method, path[len("/api/mybooks/site-dict/"):])
            if path.startswith("/api/mybooks/mydict/"):
                return await self._mydict(method, path[len("/api/mybooks/mydict/"):])
            if path == "/api/mybooks/baike":
                return await self._baike(method)
            if path == "/api/mybooks/download":
                return await self._download(method)
            if path == "/api/mybooks/client-log":
                return await self._client_log(method)
            if path == "/api/user/delete":
                # Account deletion talks to Supabase in the upstream web build;
                # the desktop deployment has no Supabase account to delete.
                return self.error_json(501, "Account deletion is not supported in MyBooks Desktop")
            self.error_json(404, "Not found")
        except ReaderStaticError as exc:
            LOG.warning("%s %s failed: %s", method, path, exc)
            self.error_json(502, str(exc))
        except Exception as exc:  # noqa: BLE001 - never leak a traceback
            LOG.warning("%s %s crashed: %s", method, path, exc, exc_info=True)
            self.error_json(500, "Internal error")

    async def _upstream_json(self, method: str, url: str, headers: dict,
                             body: Optional[bytes] = None,
                             timeout: float = DEFAULT_TIMEOUT,
                             limit: int = MAX_JSON_BYTES):
        result = await _open_upstream(method, url, headers, body, timeout)
        raw = await _read_all(result, limit)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ReaderStaticError("invalid upstream JSON") from exc

    async def _whoami(self, method: str) -> None:
        if method not in ("GET", "HEAD"):
            return self.error_json(405, "Method not allowed")
        cookie = self.request.headers.get("Cookie", "")
        headers = {"Cookie": cookie} if cookie else {}
        url = self.config.mybooks_origin.rstrip("/") + "/api/user/whoami"
        result = await _open_upstream("GET", url, headers, None)
        if result.resp.status != 200:
            result.close()
            return self.error_json(result.resp.status if result.resp.status >= 400 else 502,
                                   "Not authenticated")
        raw = await _read_all(result)
        self.set_status(200)
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.set_header("Cache-Control", "no-store")
        self.finish(raw)

    async def _local_file(self, method: str) -> None:
        if method not in ("GET", "HEAD"):
            return self.error_json(405, "Method not allowed")
        params = self.request.query_arguments
        book_id = (params.get("bookId") or [b""])[0].decode("utf-8", "replace")
        fmt = (params.get("format") or [b""])[0].decode("utf-8", "replace").lower()
        if not book_id.isdigit() or not fmt:
            return self.error_json(400, "Missing bookId or format")
        if fmt not in STREAMABLE_FORMATS:
            return self.error_json(400, "Unsupported format")
        cookie = self.request.headers.get("Cookie", "")
        headers = {"Cookie": cookie} if cookie else {}
        lookup_url = "%s/api/book/%s/filepath?format=%s" % (
            self.config.mybooks_origin.rstrip("/"), book_id,
            urllib.parse.quote(fmt))
        try:
            result = await _open_upstream("GET", lookup_url, headers, None)
            status = result.resp.status
            raw = await _read_all(result)
        except Exception:  # noqa: BLE001 - transport failure
            return self.error_json(502, "MyBooks unreachable")
        if status in (401, 403):
            return self.error_json(401, "Not authenticated")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self.error_json(502, "Invalid MyBooks response")
        err = payload.get("err") if isinstance(payload, dict) else None
        if err in ("user.need_login", "user.no_permission"):
            return self.error_json(401, "Not authenticated")
        data = payload.get("data") if isinstance(payload, dict) else None
        path = data.get("path") if isinstance(data, dict) else None
        if err != "ok" or not path:
            return self.error_json(404, "File not available")
        resolved = os.path.realpath(path)
        if not _within_root(self.config.library_root, resolved):
            return self.error_json(403, "Forbidden")
        ext = os.path.splitext(resolved)[1].lower()
        if ext not in MIME_BY_EXT:
            return self.error_json(403, "Forbidden")
        if not os.path.isfile(resolved):
            return self.error_json(404, "File not found")
        await self._serve_book_file(resolved, ext, method == "HEAD")

    async def _serve_book_file(self, path: str, ext: str, head_only: bool) -> None:
        size = os.path.getsize(path)
        content_type = MIME_BY_EXT[ext]
        range_header = self.request.headers.get("Range")
        start, end = 0, size - 1
        status = 200
        if range_header:
            match = RANGE_RE.match(range_header.strip())
            if not match:
                self.set_status(416)
                self.set_header("Content-Range", "bytes */%d" % size)
                self.finish()
                return
            start_s, end_s = match.groups()
            if not start_s and not end_s:
                self.set_status(416)
                self.set_header("Content-Range", "bytes */%d" % size)
                self.finish()
                return
            try:
                if not start_s:
                    start = max(0, size - int(end_s))
                    end = size - 1
                else:
                    start = int(start_s)
                    end = int(end_s) if end_s else size - 1
            except (ValueError, OverflowError):
                self.set_status(416)
                self.set_header("Content-Range", "bytes */%d" % size)
                self.finish()
                return
            if start > end or start >= size:
                self.set_status(416)
                self.set_header("Content-Range", "bytes */%d" % size)
                self.finish()
                return
            end = min(end, size - 1)
            status = 206
        self.set_status(status)
        self.set_header("Content-Type", content_type)
        self.set_header("Accept-Ranges", "bytes")
        self.set_header("Content-Length", str(end - start + 1))
        self.set_header("Cache-Control", "private, no-cache")
        self.set_header("Content-Disposition",
                        "inline; filename*=UTF-8''%s" %
                        urllib.parse.quote(os.path.basename(path), safe=""))
        if status == 206:
            self.set_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        if head_only:
            self.finish()
            return
        loop = asyncio.get_running_loop()
        remaining = end - start + 1
        with open(path, "rb") as f:
            f.seek(start)
            while remaining > 0:
                chunk = await loop.run_in_executor(
                    None, f.read, min(UPSTREAM_CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                self.write(chunk)
                await self.flush()
        self.finish()

    async def _proxy(self, method: str, api_path: str) -> None:
        host = (self.request.query_arguments.get("host") or [b""])[0].decode("utf-8", "replace")
        base = self.resolve_mybooks_host(host)
        if not base:
            return self.error_json(400, "host parameter required")
        target = base + "/api/" + api_path
        query = urllib.parse.urlsplit(self.request.uri).query
        # Drop the host parameter, keep everything else.
        pairs = [(k, v) for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True)
                 if k != "host"]
        if pairs:
            target += "?" + urllib.parse.urlencode(pairs)
        headers = self._forward_headers()
        body = self.request.body if method not in ("GET", "HEAD") else None
        result = await _open_upstream(method, target, headers, body, timeout=120)
        extra = {}
        boundaries = result.resp.getheader("X-TTS-Word-Boundaries")
        if boundaries:
            extra["X-TTS-Word-Boundaries"] = boundaries
        # MyReader streams audiobooks and other large payloads through this
        # generic proxy, so it shares the download ceiling instead of the
        # 64MB resource ceiling (Content-Length is still validated up front
        # and the streamed byte count is capped the same way).
        await self.stream_upstream(result, method != "HEAD", extra_headers=extra,
                                   max_bytes=MAX_DOWNLOAD_BYTES)

    async def _image(self, method: str, raw_path: str, with_cookie: bool) -> None:
        if method not in ("GET", "HEAD"):
            return self.error_json(405, "Method not allowed")
        host = (self.request.query_arguments.get("host") or [b""])[0].decode("utf-8", "replace")
        base = self.resolve_mybooks_host(host)
        if not base:
            return self.error_json(400, "MyReader host not provided")
        try:
            if "%2f" in raw_path.lower() or "%5c" in raw_path.lower() or "%25" in raw_path.upper():
                raise ValueError("invalid image path")
            absolute = raw_path.startswith("/")
            segments = [urllib.parse.unquote(p) for p in raw_path.split("/") if p]
            if any(p in (".", "..") or "\\" in p or "\x00" in p for p in segments):
                raise ValueError("invalid image path")
            cover_path = "/".join(segments)
        except ValueError as exc:
            return self.error_json(400, str(exc))
        if not cover_path:
            return self.error_json(400, "Cover path not provided")
        quoted = _quote_url_path(cover_path)
        if absolute:
            target = base + "/" + quoted
        elif with_cookie:
            target = base + "/" + quoted
        else:
            target = base + "/get/" + quoted
        headers = {"Accept": "image/*"}
        if with_cookie:
            cookie = self.request.headers.get("Cookie", "")
            if cookie:
                headers["Cookie"] = cookie
        result = await _open_upstream(method, target, headers, None, timeout=60)
        if result.resp.status != 200:
            status = result.resp.status
            result.close()
            return self.error_json(status if status >= 400 else 502,
                                   "Failed to fetch image")
        content_type = result.resp.getheader("Content-Type") or ""
        if with_cookie and not content_type.startswith("image/"):
            result.close()
            return self.error_json(502, "Invalid avatar response")
        self.set_header("Cache-Control", "public, max-age=86400")
        await self.stream_upstream(
            result, method != "HEAD",
            extra_headers={"Content-Security-Policy": "sandbox; default-src 'none'"})

    async def _site_dict(self, method: str, raw_tail: str) -> None:
        parts = [urllib.parse.unquote(p) for p in raw_tail.split("/") if p != ""]
        if not parts:
            return self.error_json(404, "Not found")
        host, rest = parts[0], parts[1:]
        base = self.resolve_mybooks_host(host)
        if not base:
            return self.error_json(400, "Invalid MyBooks host")
        target = self._site_dict_target(rest, method)
        if not target:
            return self.error_json(404, "Not found")
        # The action is `rest[1]` (path-segment match, not a substring): a
        # site id may itself be named `res`, and `/api/reader/dict/res/query`
        # would otherwise be misread as a resource stream.
        is_resource = len(rest) >= 2 and rest[1] == "res"
        query = urllib.parse.urlsplit(self.request.uri).query
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
        if target.endswith("/query"):
            word = dict(pairs).get("word")
            if word:
                target += "?" + urllib.parse.urlencode({"word": word})
        elif target.endswith("/vocab"):
            search = dict(pairs).get("search")
            if search:
                target += "?" + urllib.parse.urlencode({"search": search})
        headers = {}
        # Cookie only goes to an origin we accepted as this deployment's
        # browser-visible MyBooks origin (internal/own/allowed).
        if self.browser_origin_allowed(host):
            cookie = self.request.headers.get("Cookie", "")
            if cookie:
                headers["Cookie"] = cookie
        headers["Accept-Encoding"] = "identity"
        body = None
        if method == "POST":
            body = self.request.body
            if len(body) > 4096:
                return self.error_json(413, "Body too large")
            headers["Content-Type"] = "application/json"
        result = await _open_upstream(method, base + target, headers, body, timeout=20)
        if is_resource:
            # Resources are relayed regardless of status: a dictionary that
            # never shipped the file the CSS asks for is a 404, not a relay
            # failure. Headers stay on the strict whitelist.
            await self.stream_resource(
                result, method != "HEAD",
                cache_control=result.resp.getheader("Cache-Control"))
            return
        if not (200 <= result.resp.status < 300):
            # Upstream 4xx (409 already saved, 401 bad token, …) must reach
            # the popup with its status and JSON body, matching the Node
            # implementation (`return new Response(upstream.body, ...)`).
            await self.stream_upstream(result, method != "HEAD", extra_headers={
                "Cache-Control": result.resp.getheader("Cache-Control") or "no-store",
                "Content-Security-Policy": "sandbox; default-src 'none'",
            })
            return
        content_type = result.resp.getheader("Content-Type") or ""
        await self.stream_upstream(result, method != "HEAD", extra_headers={
            "Content-Type": content_type or "application/json; charset=utf-8",
            "Cache-Control": result.resp.getheader("Cache-Control") or "no-store",
            "Content-Security-Policy": "sandbox; default-src 'none'",
        })

    @staticmethod
    def _site_dict_target(rest, method: str) -> Optional[str]:
        if not rest:
            return None
        if len(rest) == 1 and rest[0] == "config":
            return "/api/reader/dict-config" if method == "GET" else None
        if len(rest) < 2:
            return None
        site_id, action, *res_path = rest
        if action == "vocab" and SITE_ID_RE.match(site_id or ""):
            if method == "DELETE":
                if len(res_path) == 1 and POSITIVE_ID_RE.match(res_path[0]):
                    return "/api/reader/dict/%s/vocab/%s" % (site_id, res_path[0])
                return None
            if method in ("GET", "POST") and not res_path:
                return "/api/reader/dict/%s/vocab" % site_id
            return None
        if method != "GET":
            return None
        if not SITE_ID_RE.match(site_id or ""):
            return None
        if action == "query" and not res_path:
            return "/api/reader/dict/%s/query" % site_id
        if action == "res" and res_path:
            encoded = "/".join(urllib.parse.quote(p, safe="") for p in res_path)
            return "/api/reader/dict/%s/res/%s" % (site_id, encoded)
        return None

    async def _mydict(self, method: str, raw_tail: str) -> None:
        if not self.check_mydict_request(method):
            return self.error_json(403, "Forbidden")
        raw = (raw_tail or "").lstrip("/")
        segment, _, rest = raw.partition("/")
        if segment == "query" and method == "POST":
            return await self._mydict_query()
        if segment == "vocab" and method == "POST":
            return await self._mydict_vocab(use_configured=False)
        if segment == "server-query":
            if method == "GET":
                return self.write_json(200, {"configured": bool(self.config.mydict_url)})
            if method == "POST":
                return await self._mydict_query(configured=True)
            return self.error_json(405, "Method not allowed")
        if segment == "server-vocab" and method == "POST":
            return await self._mydict_vocab(use_configured=True)
        if segment == "user-settings":
            return await self._mydict_user_settings(method)
        if segment == "res":
            return await self._mydict_resource(method, rest)
        return self.error_json(404, "Not found")

    async def _json_body(self):
        try:
            return _json_loads_strict(self.request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None

    @staticmethod
    def _normalized_mydict_url(raw: str, endpoint: str) -> str:
        parts = _strict_http_url(raw)
        path = urllib.parse.unquote(parts.path or "/")
        path = posixpath.normpath(path if path.startswith("/") else "/" + path)
        if endpoint == "query":
            path = re.sub(r"/api/v1/query/?$", "", path).rstrip("/")
            path += "/api/v1/query"
        elif endpoint == "vocab":
            path = re.sub(r"/api/v1/(?:query|vocab)/?$", "", path).rstrip("/")
            path += "/api/v1/vocab"
        elif endpoint != "resource":
            raise ValueError("unknown endpoint")
        netloc = _bracket_host(_canonical_host(parts.hostname or ""))
        if parts.port:
            netloc += ":%d" % parts.port
        # Keep the base URL's own query string. MyDict bases in the wild carry
        # deployment parameters (e.g. `?token=`), and the Node implementation
        # (`new URL(base)` + `searchParams.set`) preserves them.
        query = urllib.parse.urlencode(
            urllib.parse.parse_qsl(parts.query or "", keep_blank_values=True))
        return urllib.parse.urlunsplit(
            (parts.scheme.lower(), netloc, _quote_url_path(path), query, ""))

    @staticmethod
    def _merge_query(url: str, params) -> str:
        """Set `params` on an absolute URL, keeping unrelated base parameters."""
        parts = urllib.parse.urlsplit(url)
        keys = {key for key, _ in params}
        pairs = [(k, v) for k, v in urllib.parse.parse_qsl(
            parts.query or "", keep_blank_values=True) if k not in keys]
        pairs.extend(params)
        return urllib.parse.urlunsplit(
            parts._replace(query=urllib.parse.urlencode(pairs)))

    @staticmethod
    def _append_path(url: str, suffix: str) -> str:
        """Append a path segment after a base URL that may carry a query."""
        parts = urllib.parse.urlsplit(url)
        return urllib.parse.urlunsplit(
            parts._replace(path=parts.path + suffix))

    async def _with_mydict_limit(self, awaitable):
        semaphore = self.settings.get("mydict_semaphore")
        if semaphore is None:
            return await asyncio.wait_for(awaitable, self.config.mydict_timeout)
        async with semaphore:
            return await asyncio.wait_for(awaitable, self.config.mydict_timeout)

    async def _mydict_query(self, configured: bool = False) -> None:
        if configured:
            base_url = self.config.mydict_url
            token = self.config.mydict_token
            body = await self._json_body()
            word = body.get("word") if isinstance(body, dict) else None
        else:
            body = await self._json_body()
            if not isinstance(body, dict):
                return self.error_json(400, "Invalid JSON body")
            base_url = body.get("url")
            token = body.get("token")
            word = body.get("word")
        if not configured and not isinstance(base_url, str):
            return self.error_json(400, "Missing url")
        if not isinstance(word, str) or not word.strip():
            return self.error_json(400, "Missing url or word")
        if not base_url:
            return self.error_json(404, "MyDict server is not configured on this deployment")
        try:
            query_url = self._normalized_mydict_url(base_url, "query")
        except ValueError as exc:
            return self.error_json(400, str(exc))
        identity = await self.require_reader_identity(allow_guest=False)
        if not identity:
            return self.error_json(401, "Not authenticated")
        query_url = self._merge_query(query_url, [
            ("word", word.strip()), ("full_style", "true"), ("all_langs", "true")])
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if isinstance(token, str) and token.strip():
            headers["Authorization"] = "Bearer %s" % token.strip()

        async def _fetch():
            result = await _open_upstream("GET", query_url, headers, None,
                                          timeout=15, insecure_tls=True)
            status = result.resp.status
            raw = await _read_all(result, MAX_JSON_BYTES)
            return status, raw

        try:
            status, raw = await self._with_mydict_limit(_fetch())
        except Exception as exc:  # noqa: BLE001 - relay failure
            return self.error_json(502, str(exc))
        if not (200 <= status < 300):
            return self.error_json(502, "HTTP %d %s" % (
                status, raw.decode("utf-8", "replace")[:200]))
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self.error_json(502, "Invalid response")
        self.write_json(200, payload)

    async def _mydict_vocab(self, use_configured: bool) -> None:
        # Wordbook reads/writes hit either the server-configured token or a
        # user token. Require a real (non-guest) MyBooks session so an
        # unauthenticated local caller cannot use the deployment's MyDict
        # credentials; the request-level Host/Origin/JSON checks still apply.
        identity = await self.require_authenticated_user()
        if not identity:
            return self.error_json(401, "Not authenticated")
        body = await self._json_body()
        if not isinstance(body, dict):
            return self.error_json(400, "Invalid JSON body")
        action = body.get("action")
        if use_configured:
            base_url = self.config.mydict_url
            token = self.config.mydict_token
            if not base_url:
                return self.error_json(404, "MyDict server is not configured on this deployment")
        else:
            base_url = body.get("url")
            token = body.get("token")
            if not isinstance(base_url, str):
                return self.error_json(400, "Missing url")
        try:
            vocab_url = self._normalized_mydict_url(base_url, "vocab")
        except ValueError as exc:
            return self.error_json(400, str(exc))
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if isinstance(token, str) and token.strip():
            headers["Authorization"] = "Bearer %s" % token.strip()
        word = body.get("word")
        dictionary_id = body.get("dictionary_id")
        item_id = body.get("item_id")

        def _positive_id(value):
            return isinstance(value, int) and not isinstance(value, bool) and value > 0

        async def _fetch():
            if action == "list":
                if not isinstance(word, str) or not word.strip():
                    raise ReaderStaticError("Missing word")
                url = self._merge_query(vocab_url, [
                    ("search", word.strip()), ("page_size", "50")])
                result = await _open_upstream("GET", url, headers,
                                              None, timeout=15, insecure_tls=True)
            elif action == "add":
                if not isinstance(word, str) or not word.strip() or not _positive_id(dictionary_id):
                    raise ReaderStaticError("Missing word or dictionary_id")
                payload = json_bytes({"word": word.strip(), "dictionary_id": dictionary_id})
                headers["Content-Type"] = "application/json"
                result = await _open_upstream("POST", vocab_url, headers, payload,
                                              timeout=15, insecure_tls=True)
            elif action == "remove":
                if not _positive_id(item_id):
                    raise ReaderStaticError("Missing item_id")
                result = await _open_upstream(
                    "DELETE", self._append_path(vocab_url, "/%d" % item_id),
                    headers, None, timeout=15, insecure_tls=True)
            else:
                raise ReaderStaticError("Unknown action")
            status = result.resp.status
            raw = await _read_all(result, MAX_JSON_BYTES)
            return status, raw

        try:
            status, raw = await self._with_mydict_limit(_fetch())
        except ReaderStaticError as exc:
            message = str(exc)
            code = 400 if message.startswith(("Missing", "Unknown")) else 502
            return self.error_json(code, message)
        except Exception as exc:  # noqa: BLE001
            return self.error_json(502, str(exc))
        if status == 204:
            self.set_status(204)
            self.finish()
            return
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, ValueError):
            return self.error_json(502, "Invalid response (HTTP %d)" % status)
        if not (200 <= status < 300):
            return self.write_json(status, data)
        self.write_json(200, data)

    async def _mydict_resource(self, method: str, raw_tail: str) -> None:
        if method not in ("GET", "HEAD"):
            return self.error_json(405, "Method not allowed")
        # Split the RAW path first, then decode each segment exactly once. A
        # whole-string unquote would turn an encoded "https%3A%2F%2F..." base
        # into slashes and then split it into bogus segments.
        raw_parts = [p for p in raw_tail.split("/") if p != ""]
        if len(raw_parts) < 2:
            return self.error_json(400, "Missing server or path")
        base_raw, rest_raw = raw_parts[0], raw_parts[1:]
        try:
            if base_raw == "server":
                base = self.config.mydict_url
                if not base:
                    return self.error_json(
                        404, "MyDict server is not configured on this deployment")
            else:
                base = _decode_base_segment(base_raw)
            rest = [_decode_path_segment(p) for p in rest_raw]
        except ValueError as exc:
            return self.error_json(400, str(exc))
        try:
            parts_url = _strict_http_url(base)
        except ValueError as exc:
            return self.error_json(400, str(exc))
        target_path = "/" + "/".join(rest)
        normalized = posixpath.normpath(target_path)
        if not normalized.startswith("/dict-res/"):
            return self.error_json(400, "Only dictionary resources are relayed")
        # All dictionary resource relays are outbound server-side requests;
        # require a real account so a guest session (including the implicit
        # guest identity available when a public booklist allows guest reads)
        # cannot turn the desktop into an unauthenticated relay/SSRF.
        identity = await self.require_reader_identity(allow_guest=False)
        if not identity:
            return self.error_json(401, "Not authenticated")
        netloc = _bracket_host(_canonical_host(parts_url.hostname or ""))
        if parts_url.port:
            netloc += ":%d" % parts_url.port
        # Keep a base query (deployment parameters such as access tokens): the
        # Node implementation assigns `target.pathname` only, so `new URL()`
        # preserves `search`. Dropping it silently broke those servers.
        query = urllib.parse.urlencode(
            urllib.parse.parse_qsl(parts_url.query or "", keep_blank_values=True))
        target = urllib.parse.urlunsplit(
            (parts_url.scheme.lower(), netloc, _quote_url_path(normalized), query, ""))
        headers = {"Accept": "*/*", "Accept-Encoding": "identity"}
        range_header = (self.request.headers.get("Range") or "").strip()
        if range_header and RANGE_RE.match(range_header):
            headers["Range"] = range_header

        async def _relay():
            result = await _open_upstream(method, target, headers, None,
                                          timeout=20, insecure_tls=True)
            if not (200 <= result.resp.status < 300):
                status = result.resp.status
                result.close()
                return status
            await self.stream_resource(result, method != "HEAD")
            return 200

        try:
            status = await self._with_mydict_limit(_relay())
        except ReaderStaticError as exc:
            if not self._finished:
                return self.error_json(502, str(exc))
            return None
        except Exception as exc:  # noqa: BLE001
            if not self._finished:
                return self.error_json(502, str(exc))
            return None
        if status != 200 and not self._finished:
            return self.error_json(status if 400 <= status < 500 else 502,
                                   "HTTP %d" % status)
        return None

    async def _mydict_user_settings(self, method: str) -> None:
        if method not in ("GET", "PUT"):
            return self.error_json(405, "Method not allowed")
        identity = await self.fetch_whoami()
        if not identity:
            return self.error_json(401, "Not authenticated")
        if identity.get("is_guest"):
            # Share-link guests all map to the same synthetic 999999 id; a
            # synced file would let unrelated guests read each other's MyDict
            # tokens. Guest settings simply stay per-browser.
            return self.error_json(403, "Guest settings sync is disabled")
        user_id = identity.get("userId")
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            return self.error_json(401, "Not authenticated")
        settings_dir = self.config.settings_dir()
        path = os.path.join(settings_dir, "%d.json" % user_id)
        if method == "GET":
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.write_json(200, data)
            except FileNotFoundError:
                self.error_json(404, "No synced settings")
            except (OSError, ValueError):
                self.error_json(502, "Read failed")
            return
        if len(self.request.body) > 64 * 1024:
            return self.error_json(413, "Body too large")
        body = await self._json_body()
        if not isinstance(body, dict):
            return self.error_json(400, "Invalid JSON body")
        settings = self._sanitize_dict_settings(body.get("settings"))
        if settings is None:
            return self.error_json(400, "No syncable dictionary settings")
        updated_at = int(time.time() * 1000)
        try:
            os.makedirs(settings_dir, exist_ok=True)
            # Unique temp file per request: concurrent PUTs for the same user
            # must not write into (and replace) one shared temp path. mkstemp
            # also creates it exclusively; os.replace then makes the swap
            # atomic for readers.
            fd, tmp = tempfile.mkstemp(
                prefix="%d." % user_id, suffix=".tmp", dir=settings_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    json.dump({"updatedAt": updated_at, "settings": settings}, f,
                              ensure_ascii=False, indent=2)
                os.replace(tmp, path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            return self.error_json(502, "Write failed")
        self.write_json(200, {"updatedAt": updated_at})

    @staticmethod
    def _sanitize_dict_settings(value):
        allowed = {"providerOrder": list, "providerEnabled": dict, "myDicts": list,
                   "serverDicts": list, "webSearches": list, "fontScale": (int, float)}
        if not isinstance(value, dict):
            return None
        out = {}
        for key, raw in value.items():
            expected = allowed.get(key)
            if expected is None:
                continue
            if key == "providerOrder":
                if not isinstance(raw, list) or any(not isinstance(v, str) for v in raw):
                    continue
            elif key == "fontScale":
                if not isinstance(raw, (int, float)) or isinstance(raw, bool):
                    continue
                try:
                    if not math.isfinite(float(raw)):
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
            elif not isinstance(raw, expected):
                continue
            out[key] = raw
        return out or None

    async def _baike(self, method: str) -> None:
        if method not in ("GET", "HEAD"):
            return self.error_json(405, "Method not allowed")
        if not self.check_host_origin(allow_same_site=True):
            return self.error_json(403, "Forbidden")
        word = (self.request.query_arguments.get("word") or [b""])[0].decode(
            "utf-8", "replace").strip()
        if not word:
            return self.error_json(400, "Missing word")
        query = urllib.parse.urlencode({"pic": "1", "enc": "utf-8", "word": word})
        target = "https://baike.baidu.com/search/word?" + query
        headers = {
            "User-Agent": BAIKE_USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.8,zh-TW;q=0.6",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        }
        raw = b""
        final_url = target
        status = 0
        try:
            # Baidu redirects /search/word to wapbaike.baidu.com/item/...;
            # follow manually so X-Baike-Url reports the final item page.
            for _ in range(5):
                result = await _open_upstream(method, target, headers, None, timeout=15)
                status = result.resp.status
                location = result.resp.getheader("Location")
                if status in (301, 302, 303, 307, 308) and location:
                    final_url = urllib.parse.urljoin(target, location)
                    result.close()
                    target = final_url
                    if urllib.parse.urlsplit(target).hostname not in (
                            "baike.baidu.com", "wapbaike.baidu.com"):
                        raise ReaderStaticError("baike redirected to an unexpected host")
                    continue
                raw = await _read_all(result, MAX_JSON_BYTES)
                break
            else:
                raise ReaderStaticError("too many baike redirects")
        except Exception as exc:  # noqa: BLE001
            return self.error_json(502, str(exc))
        self.set_status(status if 200 <= status < 600 else 502)
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Content-Security-Policy", "sandbox; default-src 'none'")
        self.set_header("X-Baike-Url", final_url)
        self.finish(b"" if method == "HEAD" else raw)

    async def _download(self, method: str) -> None:
        if method not in ("GET", "HEAD"):
            return self.error_json(405, "Method not allowed")
        raw = (self.request.query_arguments.get("url") or [b""])[0].decode(
            "utf-8", "replace")
        if not raw:
            return self.error_json(400, "Target URL not provided")
        try:
            parts = _strict_http_url(raw)
        except ValueError as exc:
            return self.error_json(400, str(exc))
        if not self.browser_origin_allowed(raw):
            return self.error_json(403, "Download host not allowed")
        target = "%s%s%s" % (
            self.config.mybooks_origin.rstrip("/"), parts.path or "/",
            ("?" + parts.query) if parts.query else "")
        headers = {"Accept-Encoding": "identity"}
        cookie = self.request.headers.get("Cookie", "")
        if cookie:
            headers["Cookie"] = cookie
        try:
            result = await _open_upstream(method, target, headers, None, timeout=300)
        except Exception as exc:  # noqa: BLE001
            return self.error_json(502, str(exc))
        if result.resp.status >= 300:
            status = result.resp.status
            result.close()
            return self.error_json(502, "Failed to fetch file (HTTP %d)" % status)
        await self.stream_upstream(result, method != "HEAD",
                                   max_bytes=MAX_DOWNLOAD_BYTES)

    async def _client_log(self, method: str) -> None:
        if method != "POST":
            return self.error_json(405, "Method not allowed")
        if not self.check_host_origin(allow_same_site=False):
            return self.error_json(403, "Forbidden")
        content_type = (self.request.headers.get("Content-Type") or "")
        if content_type.split(";")[0].strip().lower() != "application/json":
            return self.error_json(403, "JSON content type required")
        if len(self.request.body) > 8192:
            return self.error_json(413, "Body too large")
        body = await self._json_body()
        if not isinstance(body, dict) or not body.get("message"):
            return self.error_json(400, "Missing message")

        def clean(value, limit):
            text = str(value)[:limit]
            return re.sub(r"[\x00-\x1f\x7f]", " ", text)

        LOG.error("[embed-client] %s %s", clean(body.get("bookHash") or "(unknown book)", 128),
                  clean(body.get("message"), 2000))
        self.set_status(204)
        self.finish()


class ProxyHandler(_BaseHandler):
    """Everything outside the MyReader app: reverse proxy to MyBooks."""

    async def get(self, path: str = "") -> None:
        await self._proxy("GET")

    async def head(self, path: str = "") -> None:
        await self._proxy("HEAD")

    async def post(self, path: str = "") -> None:
        await self._proxy("POST")

    async def put(self, path: str = "") -> None:
        await self._proxy("PUT")

    async def patch(self, path: str = "") -> None:
        await self._proxy("PATCH")

    async def delete(self, path: str = "") -> None:
        await self._proxy("DELETE")

    async def options(self, path: str = "") -> None:
        await self._proxy("OPTIONS")

    async def _proxy(self, method: str) -> None:
        if not self.check_host_origin(allow_same_site=True):
            return self.error_json(403, "Forbidden")
        target = self.config.mybooks_origin.rstrip("/") + self.request.uri
        headers = self._forward_headers()
        body = self.request.body if method not in ("GET", "HEAD") else None
        try:
            result = await _open_upstream(method, target, headers, body, timeout=600)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("proxy %s %s failed: %s", method, self.request.uri, exc)
            return self.error_json(502, "MyBooks unreachable")
        # Rewrite nothing: MyBooks' Location/Set-Cookie are same-site relative
        # to this origin, and the browser resolves them against it.
        try:
            await self.stream_upstream(result, method != "HEAD",
                                       max_bytes=MAX_DOWNLOAD_BYTES)
        except ReaderStaticError as exc:
            if not self._finished:
                return self.error_json(502, str(exc))


class ReaderStaticServer:
    def __init__(self, config: ReaderStaticConfig, host: str = "127.0.0.1",
                 port: int = 9100, allow_port_fallback: bool = True,
                 ssl_context: Optional[ssl.SSLContext] = None):
        self.config = config
        self.host = host
        self.preferred_port = int(port or 0)
        self.allow_port_fallback = allow_port_fallback
        self.ssl_context = ssl_context
        self.port = 0
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[tornado.ioloop.IOLoop] = None
        self._server: Optional[tornado.httpserver.HTTPServer] = None
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._error: Optional[BaseException] = None

    @property
    def running(self) -> bool:
        return bool(self.port) and not self._closed.is_set()

    def start(self) -> int:
        if self._thread and self._thread.is_alive():
            return self.port
        self._ready.clear()
        self._closed.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="myreader-static",
                                        daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=15):
            raise ReaderStaticError("static server did not start in time")
        if self._error:
            raise ReaderStaticError("static server failed: %s" % self._error)
        return self.port

    def probe(self, timeout: float = 2.0) -> bool:
        """Actually request a static file; False means the listener is dead."""
        if not self.port:
            return False
        try:
            if self.ssl_context is not None:
                conn = http.client.HTTPSConnection(
                    self.probe_host(), self.port, timeout=timeout,
                    context=MYDICT_INSECURE_CTX)
            else:
                conn = http.client.HTTPConnection(self.probe_host(), self.port,
                                                  timeout=timeout)
            try:
                # Force a loopback Host so the probe exercises the HTTP stack
                # without depending on browser-origin configuration: a LAN bind
                # would otherwise answer the Host check with 403 unless the
                # operator listed that origin, and /health would report the
                # reader as down forever.
                conn.request("GET", "/runtime-config.js",
                             headers={"Host": "127.0.0.1:%d" % self.port})
                resp = conn.getresponse()
                resp.read()
                return resp.status == 200
            finally:
                conn.close()
        except Exception:
            return False

    def probe_host(self) -> str:
        """Address to connect to for `probe()`.

        A wildcard bind (0.0.0.0 / ::) is reachable on the matching loopback
        address; a concrete LAN bind must be probed on that address, not on
        127.0.0.1 (which is not listening there).
        """
        host = (self.host or "").strip()
        if host in ("", "0.0.0.0", "*"):
            return "127.0.0.1"
        if host in ("::", "[::]"):
            return "::1"
        return host

    def restart(self) -> int:
        self.stop()
        return self.start()

    def _run(self) -> None:
        try:
            loop = tornado.ioloop.IOLoop()
            self._loop = loop
            app = tornado.web.Application(
                self._routes(), reader_config=self.config,
                mydict_semaphore=asyncio.Semaphore(
                    max(1, int(self.config.mydict_max_concurrency))),
                compress_response=False)
            server = tornado.httpserver.HTTPServer(
                app, ssl_options=self.ssl_context)
            sockets = None
            try:
                sockets = tornado.netutil.bind_sockets(
                    self.preferred_port, address=self.host)
            except OSError:
                if not self.allow_port_fallback:
                    raise
                sockets = tornado.netutil.bind_sockets(0, address=self.host)
            server.add_sockets(sockets)
            self._server = server
            self.port = sockets[0].getsockname()[1]
            self.config.listen_port = self.port
            self._ready.set()
            loop.start()
        except BaseException as exc:  # noqa: BLE001 - reported to start()
            self._error = exc
            self._ready.set()
        finally:
            self._closed.set()

    def _routes(self):
        return [
            (r"/api/mybooks/.*", ApiHandler),
            (r"/api/user/delete", ApiHandler),
            (r"/((?:" + "|".join(MYREADER_STATIC_PREFIXES) + r")/.*)", ReaderStaticHandler),
            (r"/((?:" + "|".join(MYREADER_PAGE_PREFIXES) + r")(?:/.*)?)", ReaderStaticHandler),
            (r"/(" + "|".join(re.escape(n) for n in MYREADER_STATIC_FILES) + r")",
             ReaderStaticHandler),
            (r"/(.*)", ProxyHandler),
        ]

    def stop(self) -> None:
        if self._loop is not None:
            try:
                self._loop.add_callback(self._loop.stop)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=8)
        if self._server is not None:
            try:
                self._server.stop()
            except Exception:
                pass
        self._server = None
        self._thread = None
        self.port = 0


def static_root_ready(path: str) -> bool:
    if not path:
        return False
    # runtime-config.js is part of the same-origin contract: if it is missing,
    # MyReader falls back to the vendor SaaS base URLs and the health probe
    # (which fetches /runtime-config.js) would keep reporting reader=down.
    return all(os.path.isfile(os.path.join(path, rel)) for rel in (
        os.path.join("readerx", "open.html"), "runtime-config.js"))


def start_from_layout(layout, mybooks_host: str, mybooks_port: int,
                      log=LOG.info, tls_context=None, extra_origins=()):
    """Convenience factory used by backend/mybooks_backend.py.

    `layout` is a desktop_env.Layout. Returns a started server or raises.
    `tls_context` is shared with the MyBooks listener so certificate reloads
    apply to both; `extra_origins` carries LAN/reverse-proxy origins.
    """
    static_root = getattr(layout, "myreader_static_dir", "")
    if not static_root_ready(static_root):
        raise ReaderStaticError("MyReader 静态资源缺失：%r" % static_root)
    internal_host = mybooks_host
    if internal_host in ("0.0.0.0", "::", ""):
        internal_host = "127.0.0.1"
    scheme = "https" if tls_context is not None else "http"
    allowed = {
        item.strip() for item in
        os.environ.get("MYBOOKS_READER_ALLOWED_ORIGINS", "").split(",")
        if item.strip()
    }
    allowed.update(item for item in extra_origins if item)
    if mybooks_host.strip("[]") not in ("", "127.0.0.1", "localhost", "::1"):
        try:
            from desktop_tls import lan_origins

            allowed.update(lan_origins(mybooks_port, scheme))
        except Exception:  # noqa: BLE001 - best effort; explicit env still wins
            pass
    config = ReaderStaticConfig(
        static_root=os.path.abspath(static_root),
        mybooks_origin="%s://%s:%d" % (
            scheme, _bracket_host(internal_host), mybooks_port),
        library_root=getattr(layout, "library_dir", ""),
        data_dir=os.path.join(getattr(layout, "data_dir", ""), "reader"),
        mydict_url=os.environ.get("MYDICT_SERVER_URL", "").strip(),
        mydict_token=os.environ.get("MYDICT_SERVER_TOKEN", "").strip(),
        allowed_origins=tuple(sorted(allowed)),
    )
    preferred = int(os.environ.get("MYBOOKS_READER_PORT") or 9100)
    server = ReaderStaticServer(config, host=mybooks_host, port=preferred,
                                ssl_context=tls_context)
    port = server.start()
    # LAN 客户端访问 reader 端口时，Host/Origin 都是 LAN IP，不是回环；
    # origin_allowed 对非回环来源要求显式放行，所以绑定后再补上实际端口。
    if mybooks_host.strip("[]") not in ("", "127.0.0.1", "localhost", "::1"):
        try:
            from desktop_tls import local_host_names, local_ip_addresses

            reader_origins = set()
            for proto in ("http", "https"):
                for host in ("127.0.0.1", "localhost"):
                    reader_origins.add("%s://%s:%d" % (proto, host, port))
                for name in local_host_names():
                    reader_origins.add("%s://%s:%d" % (proto, name, port))
                for ip in local_ip_addresses():
                    formatted = "[%s]" % ip if ":" in ip else ip
                    reader_origins.add("%s://%s:%d" % (proto, formatted, port))
            config.allowed_origins = tuple(
                sorted(set(config.allowed_origins) | reader_origins))
        except Exception:  # noqa: BLE001 - explicit env still covers this
            pass
    log("MyReader static: %s://%s:%d (root=%s)" % (
        scheme, mybooks_host, port, static_root))
    return server
