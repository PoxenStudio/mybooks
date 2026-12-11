# -*- coding: utf-8 -*-
"""inotify_simple 的 Windows 兼容实现（watchdog 后端，README 说明见下）。

mybooks 的 MonitorService（webserver/services/monitor_service.py）只用到
inotify_simple 的一个子集：

- INotify() / add_watch(path, mask) -> wd / rm_watch(wd) / read(timeout=ms) / close()
- flags 常量：CREATE/DELETE/CLOSE_WRITE/DELETE_SELF/MOVE_SELF/MOVED_FROM/
  MOVED_TO/ISDIR/IGNORED
- Event 对象：.wd .mask .cookie .name

语义对齐 Linux inotify：
- 事件按「直接父目录」的 watch 投递（name 为 basename），未 watch 的子目录内部
  事件不投递——与内核 inotify 一致；MonitorService 对新目录本来就会主动扫描已有
  文件（_add_watch_and_scan_files），不会漏导入。
- rename 用同一 cookie 配对 MOVED_FROM/MOVED_TO。
- 被 watch 的目录自身被删/移走时投 DELETE_SELF/MOVE_SELF（name 为空）。
- CLOSE_WRITE 由 watchdog 的 modified/closed 事件映射（Windows 无 close 通知，
  以最后一次写事件近似；MonitorService 有 3s 防抖，重复事件无害）。

后端选择：优先 watchdog（ReadDirectoryChangesW），未安装时退回 0.2s 轮询
（轮询把 rename 表示为 DELETE+CREATE，与上游 MonitorService 注释里的 macOS
行为同型，功能不受影响）。
"""

import errno
import os
import queue as _queue
import threading
import time

# ---- Linux inotify 常量（与内核值一致） ----
IN_ACCESS = 0x00000001
IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_CLOSE_NOWRITE = 0x00000010
IN_OPEN = 0x00000020
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_UNMOUNT = 0x00002000
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ONLYDIR = 0x01000000
IN_DONT_FOLLOW = 0x02000000
IN_EXCL_UNLINK = 0x04000000
IN_MASK_ADD = 0x20000000
IN_ISDIR = 0x40000000
IN_ONESHOT = 0x80000000

# inotify_simple 的短名（flags.CREATE 等）
ACCESS = IN_ACCESS
MODIFY = IN_MODIFY
ATTRIB = IN_ATTRIB
CLOSE_WRITE = IN_CLOSE_WRITE
CLOSE_NOWRITE = IN_CLOSE_NOWRITE
OPEN = IN_OPEN
MOVED_FROM = IN_MOVED_FROM
MOVED_TO = IN_MOVED_TO
CREATE = IN_CREATE
DELETE = IN_DELETE
DELETE_SELF = IN_DELETE_SELF
MOVE_SELF = IN_MOVE_SELF
UNMOUNT = IN_UNMOUNT
Q_OVERFLOW = IN_Q_OVERFLOW
IGNORED = IN_IGNORED
ONLYDIR = IN_ONLYDIR
DONT_FOLLOW = IN_DONT_FOLLOW
EXCL_UNLINK = IN_EXCL_UNLINK
MASK_ADD = IN_MASK_ADD
ISDIR = IN_ISDIR
ONESHOT = IN_ONESHOT


class _Flags:
    """`inotify_simple.flags` 模块的替身：属性即常量。"""

    ACCESS = ACCESS
    MODIFY = MODIFY
    ATTRIB = ATTRIB
    CLOSE_WRITE = CLOSE_WRITE
    CLOSE_NOWRITE = CLOSE_NOWRITE
    OPEN = OPEN
    MOVED_FROM = MOVED_FROM
    MOVED_TO = MOVED_TO
    CREATE = CREATE
    DELETE = DELETE
    DELETE_SELF = DELETE_SELF
    MOVE_SELF = MOVE_SELF
    UNMOUNT = UNMOUNT
    Q_OVERFLOW = Q_OVERFLOW
    IGNORED = IGNORED
    ONLYDIR = ONLYDIR
    DONT_FOLLOW = DONT_FOLLOW
    EXCL_UNLINK = EXCL_UNLINK
    MASK_ADD = MASK_ADD
    ISDIR = ISDIR
    ONESHOT = ONESHOT


flags = _Flags()


class Event:
    """与 inotify_simple.Event 同形（named access + tuple-like repr）。"""

    __slots__ = ("wd", "mask", "cookie", "name")

    def __init__(self, wd, mask, cookie, name):
        self.wd = wd
        self.mask = mask
        self.cookie = cookie
        self.name = name

    def __repr__(self):
        return "Event(wd=%r, mask=%r, cookie=%r, name=%r)" % (
            self.wd, self.mask, self.cookie, self.name)


try:  # watchdog 是可选的：缺失时走轮询兜底
    from watchdog.events import FileSystemEventHandler as _FSHandler
    from watchdog.observers import Observer as _Observer
except Exception:  # pragma: no cover - 依赖环境
    _FSHandler = None
    _Observer = None


def _norm(path):
    # macOS 的 FSEvents 回报 /private/var/... 真实路径，watch 注册的是 /var/... 符号链接路径
    return os.path.normcase(os.path.realpath(path))


def _is_within(path, root):
    path, root = _norm(path), _norm(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


if _FSHandler is not None:

    class _WatchdogHandler(_FSHandler):
        """把 watchdog 事件原样塞进队列，read() 时再按当前 watch 表翻译。"""

        def __init__(self, sink):
            super().__init__()
            self._sink = sink

        def on_created(self, event):
            self._sink(("created", event.src_path, bool(event.is_directory)))

        def on_deleted(self, event):
            self._sink(("deleted", event.src_path, bool(event.is_directory)))

        def on_modified(self, event):
            if not event.is_directory:
                self._sink(("modified", event.src_path, False))

        def on_closed(self, event):
            if not event.is_directory:
                self._sink(("modified", event.src_path, False))

        def on_closed_no_write(self, event):
            pass

        def on_moved(self, event):
            self._sink(("moved", event.src_path, event.dest_path,
                        bool(event.is_directory)))


class INotify:
    """inotify_simple.INotify 的 Windows 实现。"""

    def __init__(self, inheritable=False, nonblocking=False):
        self._queue = _queue.Queue()
        self._lock = threading.RLock()
        self._wd_path = {}      # wd -> abs path
        self._path_wd = {}      # normcase(abs path) -> wd
        self._next_wd = 1
        self._next_cookie = 1
        self._closed = False
        self._closer = object()

        self._observer = None
        self._handler = None
        self._scheduled_roots = []
        self._scheduled = {}  # root path -> watchdog ObservedWatch

        self._poll_thread = None
        self._snapshots = {}    # wd -> {name: (is_dir, mtime_ns, size)}
        self._close_pending = {}  # abs path -> (mtime_ns, size)，轮询 CLOSE_WRITE 合成

        self.backend = "watchdog" if _Observer is not None else "poll"
        if self.backend == "poll":
            self._poll_thread = threading.Thread(
                target=self._poll_loop, name="inotify_simple.poll", daemon=True)
            self._poll_thread.start()

    # ---- watch 管理 ----
    def add_watch(self, path, mask):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            raise OSError(errno.ENOTDIR, "Not a directory: %s" % path)
        if self._closed:
            raise OSError(errno.EBADF, "INotify instance is closed")
        key = _norm(path)
        need_schedule = False
        with self._lock:
            wd = self._path_wd.get(key)
            if wd is not None:
                return wd
            wd = self._next_wd
            self._next_wd += 1
            self._wd_path[wd] = path
            self._path_wd[key] = wd
            if self.backend == "watchdog":
                need_schedule = not any(_is_within(path, r)
                                        for r in self._scheduled_roots)
                if need_schedule:
                    self._scheduled_roots.append(path)
        if self.backend == "watchdog" and need_schedule:
            self._schedule(path)
        elif self.backend == "poll":
            self._snapshots[wd] = self._snapshot(path)
        return wd

    def rm_watch(self, wd):
        unschedule = []
        with self._lock:
            path = self._wd_path.pop(wd, None)
            if path is None:
                raise OSError(errno.EINVAL, "Invalid watch descriptor: %r" % (wd,))
            self._path_wd.pop(_norm(path), None)
            self._snapshots.pop(wd, None)
            self._close_pending = {
                p: sig for p, sig in self._close_pending.items()
                if not _is_within(p, path)}
            if self.backend == "watchdog":
                # 该路径曾是递归调度根、且已没有其它 live watch 落在其下：
                # 取消 watchdog 调度（否则目录被删后重建，root 仍记为已调度，
                # 新目录再也收不到事件）。
                live = list(self._wd_path.values())
                stale = [root for root in self._scheduled
                         if not any(_is_within(p, root) for p in live)]
                for root in stale:
                    self._scheduled_roots = [r for r in self._scheduled_roots
                                             if r != root]
                    unschedule.append(self._scheduled.pop(root))
        # 内核语义：rm_watch 一定伴随 IN_IGNORED
        self._queue.put(("ignored", wd))
        if unschedule:
            observer = self._observer
            for watch in unschedule:
                try:
                    if observer is not None:
                        observer.unschedule(watch)
                except Exception:
                    pass

    # ---- 事件读取 ----
    def read(self, timeout=None):
        if self._closed:
            raise OSError(errno.EBADF, "INotify instance is closed")
        seconds = None if timeout is None else max(0.0, float(timeout) / 1000.0)
        try:
            first = self._queue.get(timeout=seconds)
        except _queue.Empty:
            return []
        items = [first]
        while True:
            try:
                item = self._queue.get_nowait()
            except _queue.Empty:
                break
            items.append(item)
        events = []
        for item in items:
            if item is self._closer:
                raise OSError(errno.EBADF, "INotify instance is closed")
            events.extend(self._translate(item))
        return events

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            observer = self._observer
            poll_thread = self._poll_thread
        if observer is not None:
            try:
                observer.stop()
            except Exception:
                pass
            try:
                observer.join(timeout=2)
            except Exception:
                pass
        if poll_thread is not None and poll_thread is not threading.current_thread():
            poll_thread.join(timeout=2)
        self._queue.put(self._closer)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- watchdog 调度 ----
    def _schedule(self, path):
        with self._lock:
            if self._observer is None:
                self._observer = _Observer()
                self._handler = _WatchdogHandler(self._queue.put)
                self._scheduled[path] = self._observer.schedule(
                    self._handler, path, recursive=True)
                self._observer.start()
                return
            observer = self._observer
            self._scheduled[path] = observer.schedule(
                self._handler, path, recursive=True)

    # ---- 翻译 ----
    def _parent_hit(self, path):
        parent = os.path.dirname(os.path.abspath(path))
        with self._lock:
            wd = self._path_wd.get(_norm(parent))
        return wd, parent

    def _self_hit(self, path):
        with self._lock:
            wd = self._path_wd.get(_norm(path))
        return wd

    def _event_at(self, path, mask):
        wd, parent = self._parent_hit(path)
        if wd is None:
            return []
        return [Event(wd, mask, 0, os.path.basename(path))]

    def _translate(self, item):
        kind = item[0]
        if kind == "created":
            _, path, is_dir = item
            return self._event_at(path, CREATE | (ISDIR if is_dir else 0))
        if kind == "deleted":
            _, path, is_dir = item
            mask = DELETE | (ISDIR if is_dir else 0)
            events = self._event_at(path, mask)
            if events:
                return events
            wd = self._self_hit(path)  # 被 watch 的根目录自身被删
            return [Event(wd, DELETE_SELF, 0, "")] if wd is not None else []
        if kind == "modified":
            _, path, _is_dir = item
            return self._event_at(path, CLOSE_WRITE)
        if kind == "moved":
            _, src, dest, is_dir = item
            cookie = self._next_cookie
            self._next_cookie += 1
            mask = ISDIR if is_dir else 0
            events = []
            wd, _parent = self._parent_hit(src)
            if wd is not None:
                events.append(Event(wd, MOVED_FROM | mask, cookie,
                                    os.path.basename(src)))
            else:
                wd = self._self_hit(src)
                if wd is not None:
                    events.append(Event(wd, MOVE_SELF, 0, ""))
            wd, _parent = self._parent_hit(dest)
            if wd is not None:
                events.append(Event(wd, MOVED_TO | mask, cookie,
                                    os.path.basename(dest)))
            return events
        if kind == "self_deleted":
            _, path = item
            wd = self._self_hit(path)
            if wd is None:
                return []
            # 内核语义：DELETE_SELF 之后跟一个 IGNORED
            return [Event(wd, DELETE_SELF, 0, ""),
                    Event(wd, IGNORED, 0, "")]
        if kind == "ignored":
            _, wd = item
            return [Event(wd, IGNORED, 0, "")]
        return []

    # ---- 轮询兜底 ----
    def _snapshot(self, path):
        snap = {}
        try:
            with os.scandir(path) as it:
                for entry in it:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    snap[entry.name] = (entry.is_dir(follow_symlinks=False),
                                        st.st_mtime_ns, st.st_size)
        except OSError:
            pass
        return snap

    def _poll_loop(self):
        while not self._closed:
            time.sleep(0.2)
            try:
                self._poll_once()
            except Exception:
                continue

    def _poll_once(self):
        with self._lock:
            watched = list(self._wd_path.items())
        for wd, path in watched:
            if self._closed:
                return
            if not os.path.isdir(path):
                with self._lock:
                    exists = wd in self._wd_path
                if exists:
                    self._queue.put(("self_deleted", path))
                continue
            new = self._snapshot(path)
            with self._lock:
                old = self._snapshots.get(wd)
                self._snapshots[wd] = new
            if old is None:
                continue
            for name in sorted(set(new) - set(old)):
                full = os.path.join(path, name)
                self._queue.put(("created", full, new[name][0]))
                if not new[name][0]:
                    # Windows 无 close 通知：先记下初始签名，稳定一拍后再补
                    # CLOSE_WRITE（真 inotify 的 CREATE 之后必有 CLOSE_WRITE，
                    # MonitorService 靠它判定“写完可导入”）。
                    self._close_pending[full] = new[name][1:]
            for name in sorted(set(old) - set(new)):
                full = os.path.join(path, name)
                self._queue.put(("deleted", full, old[name][0]))
                self._close_pending.pop(full, None)
            for name in sorted(set(old) & set(new)):
                if new[name][0]:
                    continue
                full = os.path.join(path, name)
                sig = new[name][1:]
                if sig != old[name][1:]:
                    self._close_pending[full] = sig
                    self._queue.put(("modified", full, False))
                elif self._close_pending.pop(full, None) is not None:
                    # 连续两次轮询签名不变 → 视为关闭写入
                    self._queue.put(("modified", full, False))
