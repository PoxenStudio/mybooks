# -*- coding: utf-8 -*-
"""backend/myreader_static_server 单测：静态文件 + /api/mybooks/* 兼容层。

用 stdlib ThreadingHTTPServer 冒充 MyBooks 和外部 MyDict（不依赖 mybooks
代码/calibre），静态服务器仍走真实 Tornado + 真实 HTTP。覆盖：

- whoami / local-file HEAD+Range / CBZ MIME / proxy / cover / avatar
- site-dict、mydict 的 URL 映射与响应头白名单
- Host/Origin/Sec-Fetch-Site/JSON 校验、cookie 不外泄、双重编码拒绝
- guest 设置同步拒绝、server-vocab 写操作认证、204、Range 大整数
- reader RSC（reader.txt / __next.*.txt）与旧 /reader/<ids> 302
"""
import http.client
import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))

import myreader_static_server as mrs  # noqa: E402


class _FakeServer:
    handler_factory = None

    def __init__(self):
        self.requests = []
        handler = self.handler_factory()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def origin(self) -> str:
        return "http://127.0.0.1:%d" % self.port

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class FakeMyBooks(_FakeServer):
    def __init__(self):
        self.outside_path = ""
        self.library = ""
        self.handler_factory = self._make_handler
        super().__init__()

    def _make_handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "FakeMyBooks/1.0"

            def log_message(self, *args):
                pass

            def _json(self, payload, status=200, headers=None):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _text(self, body, status=200, ctype="text/html", headers=None):
                raw = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def do_GET(self):
                fake.requests.append((self.command, self.path, dict(self.headers)))
                path, _, query = self.path.partition("?")
                if path == "/api/user/whoami":
                    cookie = self.headers.get("Cookie") or ""
                    if "sid=guest" in cookie:
                        return self._json({"err": "ok", "userId": 999999,
                                           "canRead": True, "isActive": True,
                                           "is_guest": True})
                    if "sid=noread" in cookie:
                        return self._json({"err": "ok", "userId": 8, "username": "r",
                                           "canRead": False, "isActive": True,
                                           "is_guest": False})
                    if "sid=inactive" in cookie:
                        return self._json({"err": "ok", "userId": 9, "username": "i",
                                           "canRead": True, "isActive": False,
                                           "is_guest": False})
                    if "sid=good" in cookie:
                        return self._json({"err": "ok", "userId": 7, "username": "u",
                                           "canRead": True, "isActive": True,
                                           "is_guest": False})
                    return self._json({"err": "user.need_login"}, status=403)
                if path.startswith("/api/book/") and path.endswith("/filepath"):
                    parts = path.split("/")
                    book_id = parts[3]
                    fmt = "epub"
                    for pair in query.split("&"):
                        if pair.startswith("format="):
                            fmt = pair.split("=", 1)[1]
                    if "sid=good" not in (self.headers.get("Cookie") or ""):
                        return self._json({"err": "user.need_login"})
                    if book_id == "2":
                        return self._json({"err": "ok", "data": {"path": fake.outside_path}})
                    if book_id == "3":
                        return self._json({"err": "ok", "data": {"path": ""}})
                    return self._json({"err": "ok", "data": {
                        "path": os.path.join(fake.library, "Author", "Book", "book." + fmt)}})
                if path == "/api/reader/dict-config":
                    return self._json({"err": "ok", "data": {"items": []}})
                if path.startswith("/api/reader/dict/site1/query"):
                    return self._json({"err": "ok", "data": {"word": "hello"}})
                if path.startswith("/api/reader/dict/res/query"):
                    # Site id `res` must be treated as a normal JSON endpoint,
                    # not as a dictionary resource stream.
                    return self._json({"err": "ok", "data": {"word": "res-site"}})
                if path.startswith("/api/reader/dict/site1/res/"):
                    return self._text(
                        "body{color:red}", ctype="text/css",
                        headers={
                            "Cache-Control": "public, max-age=86400",
                            "Set-Cookie": "upstream=1; Domain=reader.local; Path=/",
                            "Access-Control-Allow-Origin": "*",
                            "Location": "/evil",
                            "Refresh": "0; url=/evil",
                        })
                if path.startswith("/get/cover/"):
                    return self._text(b"\xff\xd8fakejpeg", ctype="image/jpeg")
                if path.startswith("/get/avatar/"):
                    return self._text(b"\x89PNGfake", ctype="image/png")
                if path.startswith("/get/lan-file"):
                    return self._text(b"lan file body", ctype="application/epub+zip")
                if path == "/api/some/echo":
                    return self._text(json.dumps({
                        "method": self.command,
                        "cookie": self.headers.get("Cookie") or "",
                    }), ctype="application/json",
                        headers={"Set-Cookie": "sid=good; Domain=example.com; Path=/",
                                 "Access-Control-Allow-Origin": "*",
                                 "Access-Control-Allow-Credentials": "true",
                                 "X-TTS-Word-Boundaries": "[[0,1]]"})
                if path == "/api/some/large":
                    # 80MB declared: over the old 64MB resource ceiling but
                    # below the download ceiling; the body itself is short so
                    # the relay must not reject it on Content-Length alone.
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(80 * 1024 * 1024))
                    self.end_headers()
                    self.wfile.write(b"x")
                    return
                if path == "/api/some/huge":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length",
                                     str(mrs.MAX_DOWNLOAD_BYTES + 1))
                    self.end_headers()
                    self.wfile.write(b"x")
                    return
                if path == "/api/some/range":
                    range_header = self.headers.get("Range") or ""
                    if range_header == "bytes=0-3":
                        self.send_response(206)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Range", "bytes 0-3/100")
                        self.send_header("Content-Length", "4")
                        self.end_headers()
                        self.wfile.write(b"abcd")
                        return
                    return self._text(b"x" * 100, ctype="application/octet-stream")
                if path == "/api/some/redirect":
                    port = self.server.server_address[1]
                    return self._text(
                        "go", status=302,
                        headers={"Location": "http://127.0.0.1:%d/login" % port})
                if path == "/api/some/toobig":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length",
                                     str(mrs.MAX_DOWNLOAD_BYTES + 1))
                    self.end_headers()
                    self.wfile.write(b"x")
                    return
                if path == "/api/some/short":
                    # Lying/truncated Content-Length: only one byte follows.
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", "5000")
                    self.end_headers()
                    self.wfile.write(b"x")
                    return
                return self._text("<html>MyBooks page %s</html>" % path)

            def do_POST(self):
                body = self._body()
                fake.requests.append((self.command, self.path, dict(self.headers), body))
                if self.path.startswith("/api/reader/dict/site1/vocab"):
                    return self._json({"err": "item.exists",
                                       "msg": "该词已在生词本"}, status=409)
                if self.path.startswith("/api/some/echo"):
                    return self._text(json.dumps({
                        "method": self.command,
                        "body": body.decode("utf-8", "replace"),
                    }), ctype="application/json",
                        headers={"Set-Cookie": "a=b; Domain=example.com; Path=/",
                                 "X-TTS-Word-Boundaries": "[[0,1]]"})
                return self._json({"err": "ok"})

            def do_HEAD(self):
                return self.do_GET()

            def do_DELETE(self):
                return self._json({"err": "ok"})

        return Handler


class FakeMyDict(_FakeServer):
    def __init__(self):
        self.handler_factory = self._make_handler
        super().__init__()

    def _make_handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "FakeMyDict/1.0"

            def log_message(self, *args):
                pass

            def _send(self, status=200, body=b"", ctype="application/json", headers=None):
                self.send_response(status)
                if status != 204:
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD" and status != 204:
                    self.wfile.write(body)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def do_GET(self):
                fake.requests.append((self.command, self.path, dict(self.headers)))
                path, _, query = self.path.partition("?")
                if path == "/api/v1/query":
                    word = dict(urllib.parse.parse_qsl(query)).get("word", "")
                    return self._send(body=json.dumps({"ok": True, "word": word}).encode(),
                                      headers={"Set-Cookie": "evil=1; Domain=reader.local; Path=/",
                                               "Access-Control-Allow-Origin": "*",
                                               "Location": "/evil",
                                               "Refresh": "0; url=/evil"})
                if path == "/api/v1/vocab":
                    return self._send(body=json.dumps({"items": []}).encode())
                if path == "/dict-res/toobig":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/css")
                    self.send_header("Content-Length", "70000000")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Set-Cookie", "evil=1; Domain=reader.local")
                    self.end_headers()
                    self.wfile.write(b"x")
                    return
                if path == "/dict-res/slow":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/css")
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.flush()
                    time.sleep(1.5)
                    try:
                        self.wfile.write(b"x" * 1000)
                    except OSError:
                        pass
                    return
                if path == "/dict-res/error-slow":
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.flush()
                    time.sleep(1.5)
                    try:
                        self.wfile.write(b"x" * 1000)
                    except OSError:
                        pass
                    return
                if path == "/dict-res/range":
                    if (self.headers.get("Range") or "") == "bytes=0-3":
                        return self._send(
                            status=206, body=b"abcd", ctype="font/woff2",
                            headers={"Content-Range": "bytes 0-3/100",
                                     "Accept-Ranges": "bytes"})
                    return self._send(
                        body=b"x" * 100, ctype="font/woff2",
                        headers={"Accept-Ranges": "bytes"})
                if path.startswith("/dict-res/"):
                    return self._send(
                        body=b"body{color:red}", ctype="text/css",
                        headers={
                            "Cache-Control": "public, max-age=600",
                            "Set-Cookie": "evil=1; Domain=reader.local; Path=/",
                            "Access-Control-Allow-Origin": "*",
                            "Location": "/evil",
                            "Refresh": "0; url=/evil",
                            "X-Upstream-Secret": "leak",
                        })
                return self._send(status=404, body=b"{}")

            def do_POST(self):
                body = self._body()
                fake.requests.append((self.command, self.path, dict(self.headers), body))
                if self.path.startswith("/api/v1/vocab"):
                    return self._send(body=b'{"ok": true}')
                return self._send(status=404, body=b"{}")

            def do_DELETE(self):
                fake.requests.append((self.command, self.path, dict(self.headers)))
                return self._send(status=204)

        return Handler


@pytest.fixture()
def env(tmp_path):
    static = tmp_path / "static"
    (static / "readerx").mkdir(parents=True)
    (static / "readerx" / "open.html").write_text(
        "<html><script src='/_next/static/chunks/a.js'></script>readerx</html>",
        encoding="utf-8")
    (static / "_next" / "static" / "chunks").mkdir(parents=True)
    (static / "_next" / "static" / "chunks" / "a.js").write_text(
        "console.log(1)", encoding="utf-8")
    (static / "reader.html").write_text("<html>reader query</html>", encoding="utf-8")
    (static / "reader.txt").write_text("reader RSC", encoding="utf-8")
    (static / "reader").mkdir()
    (static / "reader" / "__next._full.txt").write_text(
        "reader RSC full", encoding="utf-8")
    (static / "runtime-config.js").write_text("window.__X={};", encoding="utf-8")
    (static / "secret.txt").write_text("secret", encoding="utf-8")

    library = tmp_path / "library"
    book_dir = library / "Author" / "Book"
    book_dir.mkdir(parents=True)
    (book_dir / "book.cbz").write_bytes(b"PK\x03\x04fakecbz")
    (book_dir / "book.epub").write_bytes(b"PK\x03\x04fakeepub")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"nope")

    fake = FakeMyBooks()
    fake.library = str(library)
    fake.outside_path = str(outside)
    mydict = FakeMyDict()

    data = tmp_path / "data"
    data.mkdir()
    config = mrs.ReaderStaticConfig(
        static_root=str(static),
        mybooks_origin=fake.origin,
        library_root=str(library),
        data_dir=str(data),
        mydict_url=mydict.origin,
        mydict_token="server-token",
    )
    server = mrs.ReaderStaticServer(config, host="127.0.0.1", port=0)
    port = server.start()
    try:
        yield {"port": port, "fake": fake, "mydict": mydict, "static": static,
               "library": library, "server": server}
    finally:
        server.stop()
        fake.stop()
        mydict.stop()


def call(port, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        raw = resp.getheaders()
        merged = {k.lower(): v for k, v in raw}
        merged["_set-cookies"] = [v for k, v in raw if k.lower() == "set-cookie"]
        return resp.status, merged, data
    finally:
        conn.close()


def request_origin(env) -> str:
    return "http://127.0.0.1:%d" % env["port"]


GOOD = {"Cookie": "sid=good"}
JSON_HEADERS = {"Content-Type": "application/json"}


def same_origin_headers(env, extra=None) -> dict:
    headers = {"Origin": request_origin(env), **JSON_HEADERS, **GOOD}
    headers.update(extra or {})
    return headers


def encoded_base(url: str) -> str:
    return urllib.parse.quote(url, safe="")


def test_readerx_open_html(env):
    status, headers, body = call(env["port"], "GET", "/readerx/open?bookId=1")
    assert status == 200
    assert b"readerx" in body
    assert headers["content-type"].startswith("text/html")
    assert "no-cache" in headers["cache-control"]


def test_next_static_asset(env):
    status, headers, body = call(env["port"], "GET", "/_next/static/chunks/a.js")
    assert status == 200
    assert body == b"console.log(1)"
    assert "immutable" in headers["cache-control"]
    assert headers["content-type"].startswith("text/javascript")


def test_reader_query_page_and_legacy_redirect(env):
    status, _headers, body = call(env["port"], "GET", "/reader?ids=abc")
    assert status == 200
    assert b"reader query" in body
    status, headers, _ = call(env["port"], "GET", "/reader/abc,def?x=1")
    assert status == 302
    assert headers["location"] == "/reader?ids=abc,def&x=1"


def test_reader_rsc_payloads_are_static_not_redirected(env):
    status, headers, body = call(env["port"], "GET", "/reader.txt")
    assert status == 200 and body == b"reader RSC"
    assert "no-cache" in headers["cache-control"]
    status, _headers, body = call(env["port"], "GET", "/reader/__next._full.txt")
    assert status == 200 and body == b"reader RSC full"
    # unknown .txt / RSC path must not be turned into the legacy redirect
    assert call(env["port"], "GET", "/reader/abc.txt")[0] == 404
    assert call(env["port"], "GET", "/reader/__next.missing")[0] == 404


def test_lan_allowed_origin_maps_to_internal_mybooks(env):
    """LAN browser: reader and MyBooks are two ports on the same LAN host."""
    reader_origin = "http://192.168.5.20:%d" % env["port"]
    mybooks_origin = "http://192.168.5.20:8080"
    env["server"].config.allowed_origins = (reader_origin, mybooks_origin)
    headers = {"Host": "192.168.5.20:%d" % env["port"],
               "Origin": reader_origin, **GOOD}
    status, _headers, body = call(
        env["port"], "GET",
        "/api/mybooks/proxy/some/echo?host=" + urllib.parse.quote(mybooks_origin, safe=""),
        headers)
    assert status == 200
    assert b"method" in body or b"MyBooks page" in body
    # download accepts the browser-visible MyBooks origin and maps it inward
    status, _headers, body = call(
        env["port"], "GET",
        "/api/mybooks/download?url=" + urllib.parse.quote(
            mybooks_origin + "/get/lan-file", safe=""), headers)
    assert status == 200 and body == b"lan file body"
    # site-dict: LAN MyBooks origin is accepted and the cookie still flows
    status, _headers, body = call(
        env["port"], "GET",
        "/api/mybooks/site-dict/" + urllib.parse.quote(mybooks_origin, safe="") + "/config",
        headers)
    assert status == 200
    last = [r for r in env["fake"].requests
            if r[1] == "/api/reader/dict-config"][-1]
    assert last[2].get("Cookie") == "sid=good"


def test_reverse_proxy_https_origin_uses_forwarded_proto(env):
    """TLS terminates at a proxy: direct_origin must follow X-Forwarded-Proto."""
    proxy_origin = "https://reader.example.com"
    env["server"].config.allowed_origins = (proxy_origin,)
    headers = {"Host": "reader.example.com", "X-Forwarded-Proto": "https",
               "Origin": proxy_origin, **GOOD}
    status, _headers, _body = call(
        env["port"], "GET",
        "/api/mybooks/proxy/some/echo?host=" + urllib.parse.quote(proxy_origin, safe=""),
        headers)
    assert status == 200
    # write path (dictionary relay) needs the same-origin Origin marker
    body = json.dumps({"url": env["mydict"].origin, "token": "t",
                       "word": "hello"}).encode()
    status, _headers, payload = call(
        env["port"], "POST", "/api/mybooks/mydict/query",
        {"Host": "reader.example.com", "X-Forwarded-Proto": "https",
         "Origin": proxy_origin, **JSON_HEADERS, **GOOD}, body=body)
    assert status == 200 and json.loads(payload)["word"] == "hello"
    # a proxy hostname that is not explicitly allowed stays rejected
    bad = {"Host": "evil.example.com", "X-Forwarded-Proto": "https",
           "Origin": "https://evil.example.com", **GOOD}
    assert call(env["port"], "GET", "/runtime-config.js", bad)[0] == 403


def test_loopback_default_port_requires_explicit_allowlist(env):
    """A portless loopback Host must not bypass the listener-port check.

    A raw client can send `Host: localhost` to any port; only an explicit
    reverse-proxy allowlist may accept a default-port origin.
    """
    headers = {"Host": "localhost", "X-Forwarded-Proto": "https",
               "Origin": "https://localhost", **GOOD}
    assert call(env["port"], "GET", "/runtime-config.js", headers)[0] == 403
    env["server"].config.allowed_origins = ("https://localhost",)
    assert call(env["port"], "GET", "/runtime-config.js", headers)[0] == 200


def test_mydict_portless_host_is_rejected(env):
    """The portless-Host bypass must not reopen the MyDict SSRF relay."""
    headers = {"Host": "localhost", "Origin": "http://localhost", **GOOD}
    status, _headers, _body = call(
        env["port"], "GET",
        "/api/mybooks/mydict/res/%s/dict-res/foo.css" %
        urllib.parse.quote(env["mydict"].origin, safe=""), headers)
    assert status == 403


def test_whoami(env):
    status, _headers, body = call(env["port"], "GET", "/api/mybooks/whoami", GOOD)
    assert status == 200
    assert json.loads(body)["userId"] == 7
    assert call(env["port"], "GET", "/api/mybooks/whoami")[0] == 403


def test_local_file_head_range_and_cbz_mime(env):
    url = "/api/mybooks/local-file?bookId=1&format=cbz"
    status, headers, body = call(env["port"], "HEAD", url, GOOD)
    assert status == 200
    assert headers["content-type"] == "application/vnd.comicbook+zip"
    assert headers["accept-ranges"] == "bytes"
    assert body == b""

    status, headers, body = call(env["port"], "GET", url, dict(GOOD, Range="bytes=0-3"))
    assert status == 206
    assert body == b"PK\x03\x04"
    assert headers["content-range"].startswith("bytes 0-3/")

    # absurdly long integer must be a 416, not an unhandled 500
    status, _headers, _ = call(
        env["port"], "GET", url, dict(GOOD, Range="bytes=%s-" % ("9" * 5000)))
    assert status == 416

    status, _headers, _ = call(env["port"], "GET",
                               "/api/mybooks/local-file?bookId=1&format=exe", GOOD)
    assert status == 400
    assert call(env["port"], "GET", url)[0] == 401


def test_local_file_rejects_outside_library(env):
    status, _headers, _ = call(env["port"], "GET",
                               "/api/mybooks/local-file?bookId=2&format=epub", GOOD)
    assert status == 403


def test_proxy_forwards_and_strips_cookie_domain(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "POST", "/api/mybooks/proxy/some/echo?host=" + host,
        dict(GOOD, **{"Content-Type": "text/plain"}), body=b"hello")
    assert status == 200
    assert json.loads(body)["method"] == "POST"
    assert json.loads(body)["body"] == "hello"
    assert headers["x-tts-word-boundaries"] == "[[0,1]]"
    assert "domain=" not in headers["set-cookie"].lower()
    assert "a=b" in headers["set-cookie"]


def test_proxy_accepts_localhost_alias(env):
    host = urllib.parse.quote("http://localhost:%d" % env["fake"].port, safe="")
    status, _headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/echo?host=" + host, GOOD)
    assert status == 200
    assert b"MyBooks page" in body or b"method" in body


def test_proxy_requires_allowed_host(env):
    status, _headers, _ = call(
        env["port"], "GET",
        "/api/mybooks/proxy/some/echo?host=" + urllib.parse.quote("http://evil.example"))
    assert status == 400


def test_cover_and_avatar(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/cover/cover/1.jpg?host=" + host)
    assert status == 200
    assert headers["content-type"] == "image/jpeg"
    assert body.startswith(b"\xff\xd8")
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/avatar/get/avatar/u.png?host=" + host, GOOD)
    assert status == 200
    assert headers["content-type"] == "image/png"


def test_site_dict_mapping(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    base = "/api/mybooks/site-dict/" + host
    status, _headers, body = call(env["port"], "GET", base + "/config", GOOD)
    assert status == 200
    assert json.loads(body)["err"] == "ok"
    status, _headers, body = call(env["port"], "GET",
                                  base + "/site1/query?word=hello", GOOD)
    assert status == 200
    assert json.loads(body)["data"]["word"] == "hello"


def test_site_dict_resource_headers_are_whitelisted(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "GET",
        "/api/mybooks/site-dict/%s/site1/res/dict-res/site1/style.css" % host, GOOD)
    assert status == 200
    assert body == b"body{color:red}"
    assert headers["content-type"].startswith("text/css")
    for leaked in ("set-cookie", "access-control-allow-origin", "location", "refresh"):
        assert leaked not in headers, headers
    assert headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in headers["content-security-policy"]


def test_site_dict_4xx_body_is_passed_through(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    body = json.dumps({"word": "hello", "dictionary_id": 5}).encode()
    status, headers, payload = call(
        env["port"], "POST",
        "/api/mybooks/site-dict/%s/site1/vocab" % host,
        same_origin_headers(env), body=body)
    # 409 already-saved carries a JSON body the popup needs for its message
    assert status == 409
    assert json.loads(payload) == {"err": "item.exists", "msg": "该词已在生词本"}
    assert headers["content-type"].startswith("application/json")
    assert "sandbox" in headers["content-security-policy"]


def test_site_dict_site_id_named_res_is_json(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "GET",
        "/api/mybooks/site-dict/%s/res/query?word=x" % host, GOOD)
    assert status == 200
    assert headers["content-type"].startswith("application/json")
    assert json.loads(body)["data"]["word"] == "res-site"


def test_static_traversal_rejected(env):
    status, _headers, body = call(
        env["port"], "GET", "/_next/%2e%2e/%2e%2e/secret.txt")
    assert status == 404
    assert b"secret" not in body


def test_non_myreader_paths_proxy_to_mybooks(env):
    status, _headers, body = call(env["port"], "GET", "/book/1")
    assert status == 200
    assert b"MyBooks page /book/1" in body
    assert call(env["port"], "GET", "/api/user/delete")[0] == 501


def test_mydict_user_settings_roundtrip(env):
    url = "/api/mybooks/mydict/user-settings"
    assert call(env["port"], "GET", url, GOOD)[0] == 404
    payload = json.dumps({"settings": {
        "providerOrder": ["a"], "providerEnabled": {"a": True},
        "fontScale": 1.2, "notSynced": 1}}).encode("utf-8")
    status, _headers, body = call(env["port"], "PUT", url,
                                  same_origin_headers(env), body=payload)
    assert status == 200
    assert json.loads(body)["updatedAt"] > 0
    status, _headers, body = call(env["port"], "GET", url, GOOD)
    assert status == 200
    assert json.loads(body)["settings"] == {
        "providerOrder": ["a"], "providerEnabled": {"a": True}, "fontScale": 1.2}
    assert call(env["port"], "GET", url)[0] == 401


def test_mydict_user_settings_concurrent_puts(env):
    """Concurrent PUTs for the same user must not corrupt the synced file."""
    url = "/api/mybooks/mydict/user-settings"
    errors = []

    def worker(index):
        payload = json.dumps({"settings": {
            "providerOrder": ["p%d" % index] * 400,
            "myDicts": [{"url": "http://h", "token": "t%d" % index}],
        }}).encode("utf-8")
        try:
            status, _headers, body = call(
                env["port"], "PUT", url, same_origin_headers(env), body=payload)
            if status != 200:
                errors.append((index, status, body[:200]))
        except Exception as exc:  # noqa: BLE001 - collected for the assertion
            errors.append((index, repr(exc)))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors, errors
    status, _headers, body = call(env["port"], "GET", url, GOOD)
    assert status == 200
    data = json.loads(body)
    assert data["settings"]["providerOrder"][0].startswith("p")
    settings_dir = env["server"].config.settings_dir()
    leftovers = [name for name in os.listdir(settings_dir) if name.endswith(".tmp")]
    assert leftovers == []


def test_mydict_guest_settings_rejected(env):
    url = "/api/mybooks/mydict/user-settings"
    guest = {"Cookie": "sid=guest", **JSON_HEADERS, "Origin": request_origin(env)}
    assert call(env["port"], "GET", url, {"Cookie": "sid=guest"})[0] == 403
    payload = json.dumps({"settings": {"myDicts": [{"url": "http://x", "token": "t"}]}})
    status, _headers, _ = call(env["port"], "PUT", url, guest, body=payload.encode())
    assert status == 403


def test_mydict_query_same_origin_and_no_cookie_leak(env):
    url = "/api/mybooks/mydict/query"
    body = json.dumps({"url": env["mydict"].origin, "token": "t", "word": "hello"}).encode()
    status, _headers, payload = call(env["port"], "POST", url,
                                     same_origin_headers(env), body=body)
    assert status == 200
    assert json.loads(payload)["word"] == "hello"
    last = [r for r in env["mydict"].requests if r[0] == "GET"][-1]
    assert "Cookie" not in last[2] or not last[2]["Cookie"]
    assert "word=hello" in last[1] and "full_style=true" in last[1]

    # cross-origin browser request
    bad = {"Origin": "http://evil.example", **JSON_HEADERS, **GOOD}
    assert call(env["port"], "POST", url, bad, body=body)[0] == 403
    # no Origin but cross-site fetch metadata
    bad = {"Sec-Fetch-Site": "cross-site", **JSON_HEADERS, **GOOD}
    assert call(env["port"], "POST", url, bad, body=body)[0] == 403
    # form content type (simple CSRF request)
    bad = {"Origin": request_origin(env), "Content-Type": "text/plain", **GOOD}
    assert call(env["port"], "POST", url, bad, body=body)[0] == 403
    # double-encoded user URL
    bad_body = json.dumps({"url": env["mydict"].origin + "/%252e%252e/x",
                           "token": "t", "word": "hello"}).encode()
    assert call(env["port"], "POST", url, same_origin_headers(env),
                body=bad_body)[0] == 400


def test_mydict_host_whitelist(env):
    url = "/api/mybooks/mydict/query"
    body = json.dumps({"url": env["mydict"].origin, "token": "t", "word": "w"}).encode()
    bad = {"Host": "evil.example:%d" % env["port"], **same_origin_headers(env)}
    assert call(env["port"], "POST", url, bad, body=body)[0] == 403
    # localhost is an accepted loopback alias of 127.0.0.1
    good = {"Host": "localhost:%d" % env["port"],
            "Origin": "http://localhost:%d" % env["port"],
            **JSON_HEADERS, **GOOD}
    assert call(env["port"], "POST", url, good, body=body)[0] == 200


def test_mydict_lan_origin_requires_explicit_config(env):
    url = "/api/mybooks/mydict/query"
    body = json.dumps({"url": env["mydict"].origin, "token": "t", "word": "w"}).encode()
    lan = "192.168.5.20:%d" % env["port"]
    headers = {"Host": lan, "Origin": "http://" + lan, **JSON_HEADERS, **GOOD}
    assert call(env["port"], "POST", url, headers, body=body)[0] == 403
    env["server"].config.allowed_origins = ("http://" + lan,)
    assert call(env["port"], "POST", url, headers, body=body)[0] == 200


def test_mydict_resource_encoded_base_and_header_whitelist(env):
    base = encoded_base(env["mydict"].origin)
    url = "/api/mybooks/mydict/res/%s/dict-res/site/style.css" % base
    status, headers, body = call(env["port"], "GET", url, GOOD)
    assert status == 200
    assert body == b"body{color:red}"
    assert headers["content-type"].startswith("text/css")
    assert headers["cache-control"] == "public, max-age=600"
    for leaked in ("set-cookie", "access-control-allow-origin", "location",
                   "refresh", "x-upstream-secret"):
        assert leaked not in headers, headers
    assert headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in headers["content-security-policy"]
    last = [r for r in env["mydict"].requests if r[0] == "GET"][-1]
    assert "Cookie" not in last[2] or not last[2]["Cookie"]


def test_mydict_resource_rejects_double_encoding_and_bad_paths(env):
    base = encoded_base(env["mydict"].origin)
    doubled = base.replace("%", "%25")
    assert call(env["port"], "GET",
                "/api/mybooks/mydict/res/%s/dict-res/x.css" % doubled)[0] == 400
    assert call(env["port"], "GET",
                "/api/mybooks/mydict/res/%s/evil/x.css" % base)[0] == 400
    assert call(env["port"], "GET",
                "/api/mybooks/mydict/res/%s/dict-res/../evil.css" % base)[0] == 400


def test_mydict_vocab_auth_and_204(env):
    url = "/api/mybooks/mydict/vocab"
    body = json.dumps({"action": "add", "url": env["mydict"].origin,
                       "token": "t", "word": "hello", "dictionary_id": 5}).encode()
    # unauthenticated / guest callers cannot use the wordbook
    assert call(env["port"], "POST", url, {"Origin": request_origin(env), **JSON_HEADERS},
                body=body)[0] == 401
    guest = {"Cookie": "sid=guest", "Origin": request_origin(env), **JSON_HEADERS}
    assert call(env["port"], "POST", url, guest, body=body)[0] == 401
    status, _headers, payload = call(env["port"], "POST", url,
                                     same_origin_headers(env), body=body)
    assert status == 200 and json.loads(payload)["ok"] is True
    # server-configured token is never used without a real session
    server_body = json.dumps({"action": "add", "word": "hello",
                              "dictionary_id": 5}).encode()
    assert call(env["port"], "POST", "/api/mybooks/mydict/server-vocab",
                {"Origin": request_origin(env), **JSON_HEADERS}, body=server_body)[0] == 401
    status, _headers, _ = call(env["port"], "POST", "/api/mybooks/mydict/server-vocab",
                               same_origin_headers(env), body=server_body)
    assert status == 200
    auth = [r[2].get("Authorization") for r in env["mydict"].requests
            if r[0] == "POST"][-1]
    assert auth == "Bearer server-token"
    # upstream 204 must not carry a body
    remove_body = json.dumps({"action": "remove", "url": env["mydict"].origin,
                              "token": "t", "item_id": 1}).encode()
    status, headers, payload = call(env["port"], "POST", url,
                                    same_origin_headers(env), body=remove_body)
    assert status == 204 and payload == b""
    assert "content-length" not in headers or headers["content-length"] == "0"


def test_mydict_vocab_requires_active_read_permission(env):
    """Deactivated / read-revoked accounts must not spend MyDict tokens."""
    body = json.dumps({"action": "add", "url": env["mydict"].origin,
                       "token": "t", "word": "hello",
                       "dictionary_id": 5}).encode()
    for cookie in ("sid=noread", "sid=inactive"):
        headers = {"Cookie": cookie, "Origin": request_origin(env), **JSON_HEADERS}
        assert call(env["port"], "POST", "/api/mybooks/mydict/vocab",
                    headers, body=body)[0] == 401
        assert call(env["port"], "POST", "/api/mybooks/mydict/server-vocab",
                    headers, body=body)[0] == 401


def test_mydict_url_builders_quote_path_segments():
    url = mrs.ApiHandler._normalized_mydict_url(
        "http://example.com/a b?ignored=1", "query")
    assert "%20" in url and url.endswith("/api/v1/query?ignored=1")
    assert mrs._quote_url_path("a b?c#d") == "a%20b%3Fc%23d"


def test_mydict_url_builders_keep_base_query():
    query_url = mrs.ApiHandler._normalized_mydict_url(
        "http://example.com/api/v1/query?token=abc&x=1", "query")
    parts = urllib.parse.urlsplit(query_url)
    assert parts.path == "/api/v1/query"
    assert dict(urllib.parse.parse_qsl(parts.query)) == {"token": "abc", "x": "1"}

    vocab_url = mrs.ApiHandler._normalized_mydict_url(
        "http://example.com/api/v1/query?token=abc", "vocab")
    parts = urllib.parse.urlsplit(vocab_url)
    assert parts.path == "/api/v1/vocab"
    assert parts.query == "token=abc"

    merged = mrs.ApiHandler._merge_query(
        "http://h/api/v1/query?token=abc&word=old",
        [("word", "new"), ("all_langs", "true")])
    pairs = urllib.parse.parse_qsl(urllib.parse.urlsplit(merged).query)
    assert dict(pairs) == {"token": "abc", "word": "new", "all_langs": "true"}
    assert mrs.ApiHandler._append_path(
        "http://h/api/v1/vocab?token=abc", "/9") == "http://h/api/v1/vocab/9?token=abc"


def test_mydict_query_forwards_base_query(env):
    url = "/api/mybooks/mydict/query"
    body = json.dumps({"url": env["mydict"].origin + "/?token=abc",
                       "token": "t", "word": "hello"}).encode()
    status, _headers, _payload = call(env["port"], "POST", url,
                                      same_origin_headers(env), body=body)
    assert status == 200
    last = [r for r in env["mydict"].requests if r[0] == "GET"][-1]
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(last[1]).query))
    assert query["token"] == "abc"
    assert query["word"] == "hello"
    assert query["full_style"] == "true"


def test_mydict_vocab_and_resource_forward_base_query(env):
    url = "/api/mybooks/mydict/vocab"
    base = env["mydict"].origin + "/?token=abc"
    body = json.dumps({"action": "list", "url": base, "token": "t",
                       "word": "hello"}).encode()
    assert call(env["port"], "POST", url, same_origin_headers(env),
                body=body)[0] == 200
    last = [r for r in env["mydict"].requests if r[0] == "GET"][-1]
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(last[1]).query))
    assert query == {"token": "abc", "search": "hello", "page_size": "50"}

    remove = json.dumps({"action": "remove", "url": base, "token": "t",
                         "item_id": 9}).encode()
    status, _headers, payload = call(env["port"], "POST", url,
                                     same_origin_headers(env), body=remove)
    assert status == 204 and payload == b""
    last = [r for r in env["mydict"].requests if r[0] == "DELETE"][-1]
    assert last[1] == "/api/v1/vocab/9?token=abc"

    encoded = encoded_base(base)
    status, _headers, body = call(
        env["port"], "GET",
        "/api/mybooks/mydict/res/%s/dict-res/site/style.css" % encoded, GOOD)
    assert status == 200 and body == b"body{color:red}"
    last = [r for r in env["mydict"].requests if r[0] == "GET"][-1]
    assert last[1] == "/dict-res/site/style.css?token=abc"


def test_probe_reports_liveness(env):
    assert env["server"].probe() is True


@pytest.mark.skipif(sys.platform == "darwin",
                    reason="macOS 的 lo0 只绑定 127.0.0.1，无法用 127.0.0.2 验证")
def test_probe_uses_bind_address_not_loopback(tmp_path):
    """LAN binds are unreachable on 127.0.0.1; probe must use the bind host."""
    static = tmp_path / "static"
    (static / "readerx").mkdir(parents=True)
    (static / "readerx" / "open.html").write_text("<html></html>", encoding="utf-8")
    (static / "runtime-config.js").write_text("x", encoding="utf-8")
    config = mrs.ReaderStaticConfig(
        static_root=str(static), mybooks_origin="http://127.0.0.1:1",
        library_root=str(tmp_path), data_dir=str(tmp_path))
    server = mrs.ReaderStaticServer(config, host="127.0.0.2", port=0)
    try:
        assert server.start()
        assert server.probe_host() == "127.0.0.2"
        assert server.probe() is True
    finally:
        server.stop()


def test_probe_host_maps_wildcard_binds():
    config = mrs.ReaderStaticConfig(
        static_root=".", mybooks_origin="http://127.0.0.1:1",
        library_root=".", data_dir=".")
    assert mrs.ReaderStaticServer(config, host="0.0.0.0").probe_host() == "127.0.0.1"
    assert mrs.ReaderStaticServer(config, host="").probe_host() == "127.0.0.1"
    assert mrs.ReaderStaticServer(config, host="::").probe_host() == "::1"
    assert mrs.ReaderStaticServer(config, host="192.168.5.20").probe_host() == "192.168.5.20"


def test_control_health_reports_reader_state():
    """The desktop shell restarts the backend based on this exact payload."""
    sys.path.insert(0, os.path.join(REPO, "backend"))
    import mybooks_backend as backend

    class FakeReader:
        port = 9123

        def __init__(self, alive):
            self.alive = alive

        def probe(self, timeout=2.0):
            return self.alive

    class FakeLoop:
        def add_callback(self, _callback):
            pass

    for reader, expected in ((FakeReader(True), "ok"), (FakeReader(False), "down"),
                             (None, "down")):
        server = backend._start_control_server(FakeLoop(), 8080, "tok", reader)
        try:
            status, _headers, body = call(server.server_address[1], "GET", "/health")
        finally:
            server.shutdown()
            server.server_close()
        payload = json.loads(body)
        assert status == 200
        assert payload["status"] == "ok"
        assert payload["reader"] == expected
        assert payload["reader_port"] == (9123 if reader else None)


def test_slow_upstream_does_not_block_static_files(env):
    base = encoded_base(env["mydict"].origin)
    url = "/api/mybooks/mydict/res/%s/dict-res/slow" % base
    result = {}

    def worker():
        result["value"] = call(env["port"], "GET", url, GOOD)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    time.sleep(0.25)
    started = time.time()
    status, _headers, body = call(env["port"], "GET", "/runtime-config.js")
    elapsed = time.time() - started
    assert status == 200 and body
    assert elapsed < 1.0, "static file was blocked by a slow upstream"
    thread.join(timeout=6)
    assert "value" in result
    assert result["value"][0] in (200, 502)


def test_non_2xx_upstream_close_does_not_drain_body(env):
    # The old close() drained the response body synchronously on the IOLoop;
    # an error response with a slow body froze the whole static server.
    base = encoded_base(env["mydict"].origin)
    url = "/api/mybooks/mydict/res/%s/dict-res/error-slow" % base
    result = {}

    def worker():
        result["value"] = call(env["port"], "GET", url, GOOD)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    time.sleep(0.25)
    started = time.time()
    status, _headers, _body = call(env["port"], "GET", "/runtime-config.js")
    elapsed = time.time() - started
    assert status == 200
    assert elapsed < 1.0, "close() drained a slow upstream on the IOLoop"
    thread.join(timeout=6)
    assert result["value"][0] == 404


def test_stream_upstream_rejects_oversized_content_length(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/toobig?host=" + host, GOOD)
    assert status == 502
    assert int(headers.get("content-length", "0")) < 100000
    assert b"error" in body
    assert "access-control-allow-origin" not in headers


def test_stream_upstream_tolerates_short_body(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/short?host=" + host, GOOD)
    assert status == 200
    assert body == b"x"
    assert "content-length" not in headers


def test_stream_resource_rejects_oversized_content_length(env):
    base = encoded_base(env["mydict"].origin)
    status, headers, body = call(
        env["port"], "GET",
        "/api/mybooks/mydict/res/%s/dict-res/toobig" % base, GOOD)
    assert status == 502
    assert "content-encoding" not in headers
    assert "set-cookie" not in headers
    assert b"error" in body


def test_proxy_allows_large_responses_and_ranges(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    # 80MB Content-Length used to hit the 64MB resource ceiling; the generic
    # proxy now shares the download ceiling.
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/large?host=" + host, GOOD)
    assert status == 200 and body == b"x"
    assert "error" not in headers.get("content-type", "")
    # Above the download ceiling the Content-Length is rejected up front.
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/huge?host=" + host, GOOD)
    assert status == 502
    assert b"error" in body
    assert int(headers.get("content-length", "0")) < 100000
    # Range passes through untouched (audio/video seeking).
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/range?host=" + host,
        dict(GOOD, Range="bytes=0-3"))
    assert status == 206
    assert body == b"abcd"
    assert headers["content-range"] == "bytes 0-3/100"


def test_proxy_does_not_reflect_origin_or_cors(env):
    host = urllib.parse.quote(env["fake"].origin, safe="")
    status, headers, body = call(
        env["port"], "GET", "/api/mybooks/proxy/some/echo?host=" + host,
        dict(GOOD, Origin=request_origin(env)))
    assert status == 200
    assert "access-control-allow-origin" not in headers
    assert "access-control-allow-credentials" not in headers
    last = [r for r in env["fake"].requests if r[0] == "GET"][-1]
    assert "Origin" not in last[2] and "origin" not in {k.lower() for k in last[2]}


def test_host_allowlist_covers_static_local_file_and_proxy(env):
    bad = {"Host": "evil.example:%d" % env["port"], **GOOD}
    assert call(env["port"], "GET", "/runtime-config.js", bad)[0] == 403
    assert call(env["port"], "GET",
                "/api/mybooks/local-file?bookId=1&format=epub", bad)[0] == 403
    assert call(env["port"], "GET", "/book/1", bad)[0] == 403


def test_baike_preserves_status_and_hardens_html(env, monkeypatch):
    class FakeResp:
        status = 404

        def getheader(self, name, default=None):
            return {"Content-Type": "text/html; charset=utf-8"}.get(name, default)

        def getheaders(self):
            return [("Content-Type", "text/html; charset=utf-8")]

        def read(self, n=-1):
            return b"not found"

        def close(self):
            pass

    class FakeResult:
        def __init__(self):
            self.resp = FakeResp()
            self.method = "GET"

        def close(self):
            self.resp.close()

    async def fake_open(method, url, headers, body, timeout=None, insecure_tls=False):
        return FakeResult()

    monkeypatch.setattr(mrs, "_open_upstream", fake_open)
    status, headers, body = call(env["port"], "GET", "/api/mybooks/baike?word=x")
    assert status == 404 and body == b"not found"
    assert headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in headers["content-security-policy"]


def test_client_log_requires_json_and_sanitizes(env, caplog):
    url = "/api/mybooks/client-log"
    payload = json.dumps({"bookHash": "h\n1", "message": "line1\nline2\x00"}).encode()
    with caplog.at_level("ERROR", logger="mybooks.reader_static"):
        status, headers, body = call(
            env["port"], "POST", url,
            {"Origin": request_origin(env), **JSON_HEADERS}, body=payload)
    assert status == 204 and body == b""
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "h 1 line1 line2" in text
    bad = {"Origin": request_origin(env), "Content-Type": "text/plain"}
    assert call(env["port"], "POST", url, bad, body=payload)[0] == 403


def test_mydict_query_requires_login(env):
    url = "/api/mybooks/mydict/query"
    body = json.dumps({"url": env["mydict"].origin, "token": "t",
                       "word": "hello"}).encode()
    headers = {"Origin": request_origin(env), **JSON_HEADERS}
    status, _headers, _payload = call(
        env["port"], "POST", url, headers, body=body)
    assert status == 401


def test_mydict_server_resource_requires_login(env):
    url = "/api/mybooks/mydict/res/server/dict-res/x.css"
    assert call(env["port"], "GET", url)[0] == 401
    status, _headers, body = call(env["port"], "GET", url, GOOD)
    assert status == 200 and body == b"body{color:red}"


def test_mydict_resource_non_loopback_requires_login(env, monkeypatch):
    monkeypatch.setattr(mrs._BaseHandler, "peer_is_loopback", lambda self: False)
    base = encoded_base(env["mydict"].origin)
    url = "/api/mybooks/mydict/res/%s/dict-res/site/style.css" % base
    assert call(env["port"], "GET", url)[0] == 401
    status, _headers, body = call(env["port"], "GET", url, GOOD)
    assert status == 200 and body == b"body{color:red}"


def test_mydict_resource_range(env):
    base = encoded_base(env["mydict"].origin)
    url = "/api/mybooks/mydict/res/%s/dict-res/range" % base
    status, headers, body = call(
        env["port"], "GET", url, {**GOOD, "Range": "bytes=0-3"})
    assert status == 206 and body == b"abcd"
    assert headers["content-range"] == "bytes 0-3/100"
    assert headers["accept-ranges"] == "bytes"


def test_mydict_invalid_port_is_400(env):
    base = encoded_base("http://127.0.0.1:bad")
    url = "/api/mybooks/mydict/res/%s/dict-res/x.css" % base
    assert call(env["port"], "GET", url)[0] == 400


def test_mydict_settings_reject_nan(env):
    url = "/api/mybooks/mydict/user-settings"
    for bad in (b'{"settings":{"fontScale":NaN}}',
                b'{"settings":{"fontScale":Infinity}}'):
        status, _headers, _body = call(
            env["port"], "PUT", url, same_origin_headers(env), body=bad)
        assert status == 400


def test_proxy_rewrites_internal_absolute_redirect(env):
    host = encoded_base(env["fake"].origin)
    status, headers, _body = call(
        env["port"], "GET",
        "/api/mybooks/proxy/some/redirect?host=" + host, GOOD)
    assert status == 302
    assert headers["location"] == request_origin(env) + "/login"


def test_cover_response_has_sandbox_csp(env):
    host = encoded_base(env["fake"].origin)
    status, headers, _body = call(
        env["port"], "GET", "/api/mybooks/cover/cover/1.jpg?host=" + host)
    assert status == 200
    assert headers["content-security-policy"].startswith("sandbox")


def test_build_output_verification(tmp_path):
    sys.path.insert(0, os.path.join(REPO, "tools"))
    import build_myreader_static as b

    out = tmp_path / "out"
    (out / "readerx").mkdir(parents=True)
    (out / "_next" / "static" / "chunks").mkdir(parents=True)
    (out / "vendor" / "pdfjs").mkdir(parents=True)
    (out / "readerx" / "open.html").write_text(
        "<html><script src='/_next/static/chunks/a.js'></script>"
        "<script src='/runtime-config.js'></script></html>", encoding="utf-8")
    (out / "_next" / "static" / "chunks" / "a.js").write_text("x", encoding="utf-8")
    (out / "reader.html").write_text("x", encoding="utf-8")
    (out / "reader.txt").write_text("x", encoding="utf-8")
    (out / "vendor" / "pdfjs" / "pdf.min.mjs").write_text("x", encoding="utf-8")
    b.write_runtime_config(str(out))
    b.verify_output(str(out))

    (out / "readerx" / "open.html").write_text("<html></html>", encoding="utf-8")
    with pytest.raises(b.BuildError):
        b.verify_output(str(out))
    (out / "readerx" / "open.html").write_text(
        "<html><script src='/_next/static/chunks/a.js'></script>"
        "<script src='/runtime-config.js'></script></html>", encoding="utf-8")
    (out / "swe-worker-deadbeef.js").write_text("x", encoding="utf-8")
    with pytest.raises(b.BuildError):
        b.verify_output(str(out))
