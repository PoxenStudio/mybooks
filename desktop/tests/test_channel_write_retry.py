# -*- coding: utf-8 -*-
"""calibre-server 写端点 500（Windows 文件被占用）退避重试的单元测试。

背景：calibre 在 Windows 上改 title/authors 等字段时，会先检查书目录里的文件
是否被其它进程占用；阅读器/目录扫描/杀软短暂持有 TXT/EPUB 句柄时，calibre-server
直接回 HTTP 500，响应体为空，细节只写在 server 日志里。Channel 现在会等一拍、
读 server 日志尾部，确认是 WinError 32 后重试。
"""
import io
import os
import sys
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

import calibre._shim.channel as channel_mod  # noqa: E402
from calibre._shim.channel import Channel  # noqa: E402


class _FakeOpener:
    def __init__(self, failures, body=b"{}"):
        self.calls = 0
        self.failures = failures
        self.body = body

    def open(self, req, timeout=None):
        self.calls += 1
        if self.calls <= self.failures:
            raise urllib.error.HTTPError(
                req.full_url, 500, "Internal Server Error", {}, io.BytesIO(b""))
        return io.BytesIO(self.body)


class _FakeChannel:
    def __init__(self, opener, log_path):
        self._http_opener = opener
        self._external = False
        self.base_url = "http://127.0.0.1:1"
        self.lib_name = "library"
        self._log_path = log_path

    def ensure_server(self):
        pass

    def _server_log_path(self):
        return self._log_path

    def _log_tail(self, path, limit=1200):
        return Channel._log_tail(path, limit)

    def _write_post_unlocked(self, *args, **kwargs):
        return Channel._write_post_unlocked(self, *args, **kwargs)

    def _reset_dead_server(self):
        return Channel._reset_dead_server(self)

    def _write_headers(self):
        return Channel._write_headers(self)


def _patch_sleep(monkeypatch):
    monkeypatch.setattr(channel_mod.time, "sleep", lambda _seconds: None)


def _write_log(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def test_busy_500_retries_until_success(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    log = str(tmp_path / "calibre-server.log")
    _write_log(log, "PermissionError: [WinError 32] 另一个程序正在使用此文件，进程无法访问。")
    opener = _FakeOpener(failures=2)
    ch = _FakeChannel(opener, log)

    assert ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}}) == {}
    assert opener.calls == 3


def test_non_busy_500_does_not_retry(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    log = str(tmp_path / "calibre-server.log")
    _write_log(log, "ValueError: bad field value")
    opener = _FakeOpener(failures=1)
    ch = _FakeChannel(opener, log)

    try:
        ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}})
    except channel_mod.ChannelError as err:
        assert "HTTP 500" in str(err)
    else:
        raise AssertionError("expected ChannelError")
    assert opener.calls == 1


def test_busy_500_exhausts_retry_budget(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    log = str(tmp_path / "calibre-server.log")
    _write_log(log, "PermissionError: [WinError 32] 另一个程序正在使用此文件")
    opener = _FakeOpener(failures=10)
    ch = _FakeChannel(opener, log)

    try:
        ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}},
                                _busy_retries=1)
    except channel_mod.ChannelError:
        pass
    else:
        raise AssertionError("expected ChannelError")
    assert opener.calls == 2


def test_cmd_add_is_not_retried(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    log = str(tmp_path / "calibre-server.log")
    _write_log(log, "PermissionError: [WinError 32] 另一个程序正在使用此文件")
    opener = _FakeOpener(failures=1)
    ch = _FakeChannel(opener, log)

    try:
        ch._write_post_unlocked("/cdb/cmd/add/0", {"changes": {}})
    except channel_mod.ChannelError:
        pass
    else:
        raise AssertionError("expected ChannelError")
    assert opener.calls == 1


def test_log_path_error_does_not_mask_http_500(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    opener = _FakeOpener(failures=1)

    class _NoLogChannel(_FakeChannel):
        def _server_log_path(self):
            raise OSError("log dir is read-only")

    ch = _NoLogChannel(opener, str(tmp_path / "unused.log"))
    try:
        ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}})
    except channel_mod.ChannelError as err:
        assert "HTTP 500" in str(err)
    else:
        raise AssertionError("expected ChannelError")
    assert opener.calls == 1


class _AbortOpener:
    def __init__(self, failures, body=b"{}"):
        self.calls = 0
        self.failures = failures
        self.body = body

    def open(self, req, timeout=None):
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionAbortedError(10053, "你的主机中的软件中止了一个已建立的连接")
        return io.BytesIO(self.body)


def test_connection_abort_retries_once(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    opener = _AbortOpener(failures=1)
    ch = _FakeChannel(opener, str(tmp_path / "unused.log"))

    assert ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}}) == {}
    assert opener.calls == 2


def test_connection_abort_exhausted_raises_channel_error(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    opener = _AbortOpener(failures=5)
    ch = _FakeChannel(opener, str(tmp_path / "unused.log"))

    try:
        ch._write_post_unlocked("/cdb/set-fields/27", {"changes": {}})
    except channel_mod.ChannelError as err:
        assert "连接中断" in str(err)
    else:
        raise AssertionError("expected ChannelError")
    assert opener.calls == 2


def test_connection_abort_cmd_add_is_not_retried(tmp_path, monkeypatch):
    _patch_sleep(monkeypatch)
    opener = _AbortOpener(failures=1)
    ch = _FakeChannel(opener, str(tmp_path / "unused.log"))

    try:
        ch._write_post_unlocked("/cdb/cmd/add/0", {"changes": {}})
    except channel_mod.ChannelError:
        pass
    else:
        raise AssertionError("expected ChannelError")
    assert opener.calls == 1


def test_reset_dead_server_clears_external_only_when_aborted():
    ch = _FakeChannel(_AbortOpener(0), "/tmp/unused.log")
    ch._external = True
    Channel._reset_dead_server(ch)
    assert ch._external is False
    assert ch._proc is None
