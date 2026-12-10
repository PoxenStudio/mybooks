# -*- coding: utf-8 -*-
"""桌面端有声书适配：frozen worker 启动方式 + TXT 书先转 EPUB。

上游 EPUB→有声书链路有两个只在 Docker 成立的前提：
1. `EpubToAudioWorker` 用 `python3 main.py` 启动子进程；Windows/frozen 没有
   这个解释器，改为重新进入 backend exe 的隐藏 worker 模式。
2. `AudioConversion` 只接受 `fmt_epub`；桌面端对仅有 TXT 的书先用 calibre
   `ebook-convert` 生成临时 EPUB，再交给原转换链路。
"""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import tempfile
import threading
import zipfile

LOG = logging.getLogger("mybooks.desktop_audio")

_TXT_LOCKS = {}
_TXT_LOCKS_GUARD = threading.Lock()


def _book_lock(book_id) -> threading.Lock:
    key = int(book_id)
    with _TXT_LOCKS_GUARD:
        lock = _TXT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TXT_LOCKS[key] = lock
        return lock


def _looks_like_epub(path: str) -> bool:
    try:
        if os.path.getsize(path) < 22:
            return False
        if not zipfile.is_zipfile(path):
            return False
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
        return "mimetype" in names or "META-INF/container.xml" in names
    except (OSError, zipfile.BadZipFile):
        return False


def _usable_dir(path: str) -> bool:
    if not path:
        return False
    try:
        os.makedirs(path, exist_ok=True)
        # Calibre/edge-tts create temporary *directories*; a file-only probe
        # would pass on a sandbox that allows files but denies mkdir.
        probe = tempfile.mkdtemp(prefix=".mb-probe-", dir=path)
        os.rmdir(probe)
        return True
    except OSError:
        return False


def _calibre_child_env():
    """calibre 子进程环境：剥离 PyInstaller 嵌套标记与 Python 路径污染。

    桌面 backend 自己也是 PyInstaller 进程，``_PYI_PARENT_PROCESS_LEVEL=1``
    会被 calibre 自己的 bootloader 当成“父进程管理中的子实例”，在
    ebook-convert 初始化后无限等待。PYTHONPATH/PYTHONHOME 则可能让 frozen
    calibre 导入 shim 的 calibre 包。配置/缓存目录沿用 apply_env 的设置；
    TEMP 不可写时回退到数据目录旁（与 shim 的 calibre 子进程策略一致）。
    """
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("_PYI_") or key == "PYINSTALLER_RESET_ENVIRONMENT":
            env.pop(key, None)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")

    tmp = env.get("TEMP") or env.get("TMP") or tempfile.gettempdir()
    if not _usable_dir(tmp):
        cfg = env.get("CALIBRE_CONFIG_DIRECTORY") or ""
        base = os.path.dirname(cfg) if cfg else (
            env.get("MYBOOKS_DATA_DIR") or os.getcwd())
        fallback = os.path.join(base, "calibre-tmp")
        if _usable_dir(fallback):
            env["TEMP"] = env["TMP"] = env["TMPDIR"] = fallback
    return env


def rewrite_worker_command(cmd):
    """把 worker 的 `python3 .../epub_to_audio/main.py` 改成可执行形式。"""
    if not isinstance(cmd, (list, tuple)) or len(cmd) < 2:
        return cmd
    argv = [str(item) for item in cmd]
    exe = os.path.basename(argv[0]).lower()
    if exe not in ("python", "python.exe", "python3", "python3.exe"):
        return cmd
    script = argv[1].replace("\\", "/")
    if not script.endswith("/epub_to_audio/main.py"):
        return cmd
    rest = argv[2:]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--epub-to-audio-worker", argv[1]] + rest
    return [sys.executable, argv[1]] + rest


def install_worker_command_patch() -> None:
    try:
        import webserver.worker.epub2audio_worker as worker
    except Exception as exc:  # noqa: BLE001
        LOG.warning("有声书 worker 模块不可用：%s", exc)
        return
    if getattr(worker, "_mybooks_desktop_subprocess", False):
        return

    real_popen = subprocess.Popen

    class _SubprocessProxy:
        PIPE = subprocess.PIPE
        STDOUT = subprocess.STDOUT
        DEVNULL = subprocess.DEVNULL
        TimeoutExpired = subprocess.TimeoutExpired

        @staticmethod
        def Popen(cmd, *args, **kwargs):
            rewritten = rewrite_worker_command(cmd)
            if rewritten is not cmd:
                if os.name == "nt":
                    kwargs.setdefault("creationflags", 0x08000000)  # CREATE_NO_WINDOW
                # 不让 worker 子进程继承“我是 PyInstaller 子实例”的标记；
                # 同时复用 TEMP 回退，避免受限环境下 edge-tts/pydub 卡住。
                kwargs["env"] = dict(kwargs.get("env") or _calibre_child_env())
                for key in list(kwargs["env"]):
                    if key.startswith("_PYI_") or key == "PYINSTALLER_RESET_ENVIRONMENT":
                        kwargs["env"].pop(key, None)
                data_dir = kwargs["env"].get("MYBOOKS_DATA_DIR")
                if data_dir and os.path.isdir(data_dir):
                    # upstream audiobook_generator 的 logs/ 是相对 cwd 的。
                    kwargs.setdefault("cwd", data_dir)
            return real_popen(rewritten, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(subprocess, name)

    worker.subprocess = _SubprocessProxy()
    worker._mybooks_desktop_subprocess = True


def _reader_epub_path(layout, book: dict) -> str:
    txt_path = book.get("fmt_txt") or ""
    if not txt_path or not os.path.isfile(txt_path):
        raise RuntimeError("TXT 文件不存在")
    try:
        book_id = int(book.get("id"))
    except (TypeError, ValueError):
        raise RuntimeError("书籍 ID 无效")
    out_dir = os.path.join(layout.data_dir, "convert", "txt-audio")
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, "%s.epub" % book_id)

    # ebook-convert 同一本书并发写同一路径会互相踩；串行化后也避免把半成品
    # 当成有效缓存。锁只包住转换/检查，调用方在 executor 线程里等待。
    with _book_lock(book_id):
        try:
            if (os.path.isfile(target)
                    and os.path.getmtime(target) >= os.path.getmtime(txt_path)
                    and _looks_like_epub(target)):
                return target
            if os.path.isfile(target) and not _looks_like_epub(target):
                os.unlink(target)
        except OSError:
            pass

        convert = os.path.join(layout.calibre_dir, "ebook-convert.exe")
        if not os.path.isfile(convert):
            convert = os.path.join(layout.calibre_dir, "ebook-convert")
        if not os.path.isfile(convert):
            raise RuntimeError("找不到 ebook-convert")
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        fd, tmp_target = tempfile.mkstemp(
            prefix=".%s-" % book_id, suffix=".epub", dir=out_dir)
        os.close(fd)
        os.unlink(tmp_target)
        LOG.info("TXT→EPUB（有声书前置）：%s -> %s", txt_path, target)
        try:
            proc = subprocess.run(
                [convert, txt_path, tmp_target, "--output-profile", "tablet"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, timeout=600,
                env=_calibre_child_env(), **kwargs)
            if (proc.returncode != 0 or not os.path.isfile(tmp_target)
                    or not _looks_like_epub(tmp_target)):
                tail = (proc.stdout or b"").decode("utf-8", "replace")[-800:]
                raise RuntimeError(
                    "ebook-convert 失败（exit=%s）：%s" % (proc.returncode, tail))
            os.replace(tmp_target, target)
            return target
        finally:
            if os.path.exists(tmp_target):
                try:
                    os.unlink(tmp_target)
                except OSError:
                    pass


def install_txt_to_epub_patch(layout) -> None:
    try:
        from webserver.handlers.audio import AudioConversion
        from webserver.handlers.base import BaseHandler
    except Exception as exc:  # noqa: BLE001
        LOG.warning("有声书 handler 不可用：%s", exc)
        return
    if getattr(AudioConversion, "_mybooks_txt_to_epub", False):
        return

    # `AudioConversion.post` is already wrapped by @js @is_admin. Keep the
    # decorated wrapper as the tail call so its auth/serialization behavior is
    # unchanged; only the TXT→EPUB pre-step is added in an async handler method
    # (Tornado awaits it, and run_in_executor keeps ebook-convert off the IOLoop).
    original_post = AudioConversion.post
    original_get_book = BaseHandler.get_book
    cache = {}

    def get_book(self, book_id, fully=False, raise_exception=True):
        book = original_get_book(self, book_id, fully=fully, raise_exception=raise_exception)
        if not isinstance(self, AudioConversion) or book is None:
            return book
        path = getattr(self.request, "path", "") or ""
        if self.request.method != "POST" or not path.endswith("/conversion"):
            return book
        if book.get("fmt_epub") or not book.get("fmt_txt"):
            return book
        try:
            key = (int(book_id), os.path.getmtime(book["fmt_txt"]))
            target = cache.get(key)
            if target and os.path.isfile(target):
                book["fmt_epub"] = target
        except OSError:
            pass
        return book

    async def post(self, bid):
        if self.is_admin():
            try:
                book = original_get_book(self, int(bid), raise_exception=False)
            except (TypeError, ValueError):
                book = None
            if book and not book.get("fmt_epub") and book.get("fmt_txt"):
                try:
                    loop = asyncio.get_running_loop()
                    target = await loop.run_in_executor(
                        None, _reader_epub_path, layout, book)
                    cache[(int(bid), os.path.getmtime(book["fmt_txt"]))] = target
                except Exception as exc:  # noqa: BLE001 - report to the admin
                    LOG.warning("TXT→EPUB 失败（book=%s）：%s", bid, exc)
                    origin = self.request.headers.get("origin", "*")
                    self.set_header("Access-Control-Allow-Origin", origin)
                    self.set_header("Access-Control-Allow-Credentials", "true")
                    self.set_header("Cache-Control", "max-age=0")
                    self.set_header("Content-Type", "application/json; charset=utf-8")
                    self.write({
                        "err": "audio.txt_convert_failed",
                        "msg": "TXT 转 EPUB 失败: %s" % exc,
                    })
                    self.finish()
                    return
        return await original_post(self, bid)

    AudioConversion.post = post
    AudioConversion.get_book = get_book
    AudioConversion._mybooks_txt_to_epub = True
