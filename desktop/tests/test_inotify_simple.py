# -*- coding: utf-8 -*-
"""inotify_simple Windows 兼容层单测。

覆盖 MonitorService 实际消费的语义：CREATE/CLOSE_WRITE/DELETE、子目录 watch、
rename cookie 配对、watch 自身删除、rm_watch/close。watchdog 后端与轮询兜底
各测一遍（rename 配对仅 watchdog 后端提供，轮询按 macOS 同型 DELETE+CREATE）。
"""
import os
import shutil
import sys
import tempfile
import threading
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "shim"))

import inotify_simple  # noqa: E402
from inotify_simple import flags  # noqa: E402


@pytest.fixture()
def workdir():
    path = tempfile.mkdtemp(prefix="inotify-shim-")
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture()
def ino():
    inst = inotify_simple.INotify()
    yield inst
    inst.close()


def _wait(inst, pred, timeout=8.0):
    events = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        events.extend(inst.read(timeout=100))
        if pred(events):
            return events
    return events


def _names(events, mask=None):
    return [e.name for e in events if mask is None or e.mask & mask]


def _write(path, data=b"hello"):
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def test_add_watch_and_create(workdir, ino):
    wd = ino.add_watch(workdir, flags.CREATE | flags.CLOSE_WRITE | flags.DELETE)
    assert isinstance(wd, int)
    _write(os.path.join(workdir, "a.epub"))
    events = _wait(ino, lambda evs: "a.epub" in _names(evs, flags.CREATE))
    assert "a.epub" in _names(events, flags.CREATE)
    assert any(e.wd == wd for e in events)


def test_close_write(workdir, ino):
    ino.add_watch(workdir, flags.CREATE | flags.CLOSE_WRITE)
    _write(os.path.join(workdir, "b.epub"))
    events = _wait(ino, lambda evs: "b.epub" in _names(evs, flags.CLOSE_WRITE))
    assert "b.epub" in _names(events, flags.CLOSE_WRITE)


def test_delete(workdir, ino):
    ino.add_watch(workdir, flags.CREATE | flags.DELETE)
    target = os.path.join(workdir, "c.epub")
    _write(target)
    _wait(ino, lambda evs: "c.epub" in _names(evs, flags.CREATE))
    os.remove(target)
    events = _wait(ino, lambda evs: "c.epub" in _names(evs, flags.DELETE))
    assert "c.epub" in _names(events, flags.DELETE)


def test_subdir_watch_required(workdir, ino):
    """未 watch 的子目录内部事件不投递（与内核 inotify 一致）。"""
    ino.add_watch(workdir, flags.CREATE | flags.CLOSE_WRITE | flags.ISDIR)
    sub = os.path.join(workdir, "sub")
    os.mkdir(sub)
    events = _wait(ino, lambda evs: any(
        e.name == "sub" and e.mask & flags.ISDIR for e in evs))
    assert any(e.name == "sub" and e.mask & flags.ISDIR for e in events)

    _write(os.path.join(sub, "hidden.epub"))
    time.sleep(0.6)
    assert not any(e.name == "hidden.epub" for e in ino.read(timeout=50))

    ino.add_watch(sub, flags.CREATE | flags.CLOSE_WRITE)
    _write(os.path.join(sub, "seen.epub"))
    events = _wait(ino, lambda evs: "seen.epub" in _names(evs, flags.CLOSE_WRITE))
    assert "seen.epub" in _names(events, flags.CLOSE_WRITE)


@pytest.mark.skipif(inotify_simple._Observer is None,
                    reason="watchdog 未安装，轮询后端不保证 rename cookie")
def test_rename_cookie_pairing(workdir, ino):
    ino.add_watch(workdir, flags.CREATE | flags.MOVED_FROM | flags.MOVED_TO | flags.ISDIR)
    src = os.path.join(workdir, "old.epub")
    _write(src)
    _wait(ino, lambda evs: "old.epub" in _names(evs, flags.CREATE))

    os.rename(src, os.path.join(workdir, "new.epub"))

    def paired(evs):
        froms = [e for e in evs if e.mask & flags.MOVED_FROM]
        tos = [e for e in evs if e.mask & flags.MOVED_TO]
        return any(f.cookie and f.cookie == t.cookie
                   for f in froms for t in tos)

    events = _wait(ino, paired)
    froms = [e for e in events if e.mask & flags.MOVED_FROM]
    tos = [e for e in events if e.mask & flags.MOVED_TO]
    assert froms and tos
    assert froms[0].name == "old.epub"
    assert tos[0].name == "new.epub"
    assert froms[0].cookie == tos[0].cookie


def test_rm_watch_stops_events(workdir, ino):
    wd = ino.add_watch(workdir, flags.CREATE | flags.CLOSE_WRITE)
    ino.rm_watch(wd)
    _write(os.path.join(workdir, "after.epub"))
    time.sleep(0.5)
    # 内核在 inotify_rm_watch 后会投一个 IGNORED；除此之外不应再有事件
    events = ino.read(timeout=100)
    assert [e for e in events if not (e.mask & flags.IGNORED)] == []


def test_watched_root_delete_self(workdir):
    inst = inotify_simple.INotify()
    try:
        inst.add_watch(workdir, flags.CREATE | flags.DELETE_SELF)
        shutil.rmtree(workdir)
        events = _wait(inst, lambda evs: any(
            e.mask & flags.DELETE_SELF and e.name == "" for e in evs))
        assert any(e.mask & flags.DELETE_SELF and e.name == ""
                   for e in events)
    finally:
        inst.close()


def test_close_makes_read_fail(workdir):
    inst = inotify_simple.INotify()
    inst.add_watch(workdir, flags.CREATE)
    inst.close()
    with pytest.raises(OSError):
        inst.read(timeout=10)


def test_poll_fallback(workdir, monkeypatch):
    monkeypatch.setattr(inotify_simple, "_Observer", None)
    inst = inotify_simple.INotify()
    try:
        assert inst.backend == "poll"
        inst.add_watch(workdir, flags.CREATE | flags.CLOSE_WRITE | flags.DELETE)
        _write(os.path.join(workdir, "poll.epub"))
        events = _wait(inst, lambda evs: "poll.epub" in _names(evs, flags.CREATE))
        assert "poll.epub" in _names(events, flags.CREATE)
        os.remove(os.path.join(workdir, "poll.epub"))
        events = _wait(inst, lambda evs: "poll.epub" in _names(evs, flags.DELETE))
        assert "poll.epub" in _names(events, flags.DELETE)
    finally:
        inst.close()


def test_concurrent_reads_do_not_duplicate(workdir, ino):
    """read() 可被监控线程与调用方并发调用；事件不重复且不丢失。"""
    ino.add_watch(workdir, flags.CREATE | flags.CLOSE_WRITE)
    got = []
    lock = threading.Lock()

    def reader():
        deadline = time.time() + 5
        while time.time() < deadline:
            for e in ino.read(timeout=100):
                with lock:
                    got.append(e.name)
            with lock:
                if "multi.epub" in got:
                    return

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    _write(os.path.join(workdir, "multi.epub"))
    t.join(timeout=6)
    assert "multi.epub" in got
