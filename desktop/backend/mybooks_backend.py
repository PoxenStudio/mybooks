# -*- coding: utf-8 -*-
"""mybooks-desktop 后端进程入口（PyInstaller 打包入口，也可直接 python 运行）。

启动顺序：
  1. 解析安装布局（desktop_env.resolve_layout）
  2. 建目录、生成 `<data>/settings/manual.py`、导出 calibre 子进程环境
  3. 首次运行初始化空书库
  4. sys.path 挂 shim + 设置目录，import webserver.main（上游零修改）
  5. 起本地控制端口（/health、/shutdown，带随机 token）供 Tauri 壳管理生命周期
  6. 以 tornado options 形式传入 --port/--host/--with-library/--log-file-prefix，
     调用 webserver.main.main()

控制端口的 token 与端口写在 `<data>/backend.json`，Tauri 壳启动后读取。
"""
from __future__ import annotations

import argparse
import atexit
import logging
import os
import secrets
import signal
import subprocess
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from desktop_env import (  # noqa: E402
    BootstrapError,
    Layout,
    apply_env,
    apply_version,
    bind_host,
    calibre_tool,
    desktop_default_site_url,
    disable_tornado_autoreload,
    ensure_library,
    ensure_release_assets,
    install_calibre_fonts,
    install_child_process_job,
    migrate_desktop_defaults,
    pick_port,
    preload_settings_modules,
    patch_upstream_paths,
    read_auto_settings,
    resolve_layout,
    write_json_atomic,
    write_manual_settings,
)
from myreader_static_server import (  # noqa: E402
    start_from_layout as start_reader_static,
    static_root_ready as reader_static_ready,
)

CONTROL_TOKEN_HEADER = "X-MyBooks-Token"


def _log(message: str) -> None:
    sys.stderr.write("[backend] %s\n" % message)
    sys.stderr.flush()


def _parse_args(argv):
    parser = argparse.ArgumentParser(description="mybooks desktop backend")
    parser.add_argument("--data-dir", default="",
                        help="用户数据目录（默认：安装目录\\data；开发运行为 %%LOCALAPPDATA%%\\MyBooks）")
    parser.add_argument("--library", default="",
                        help="书库目录（默认：安装目录\\library；过长时回退 %%USERPROFILE%%\\MyBooks Library）")
    parser.add_argument("--port", type=int, default=None, help="HTTP 端口（默认 8080，占用则自动选空闲端口）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--calibre-dir", default="", help="calibre portable 目录（含 calibre-server.exe）")
    parser.add_argument("--syncdb", action="store_true",
                        help="只建库表（上游 --syncdb 语义；供首次启动内部调用）")
    parser.add_argument("--print-layout", action="store_true", help="只打印解析结果并退出（调试用）")
    return parser.parse_args(argv)


def _start_control_server(tornado_loop, app_port: int, token: str,
                          reader_server=None):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        server_version = "MyBooksBackend/1.0"

        def log_message(self, fmt, *args):  # 静默访问日志
            pass

        def _json(self, code: int, payload: dict):
            body = ("%s\n" % __import__("json").dumps(payload, ensure_ascii=False)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def _authorized(self) -> bool:
            got = self.headers.get(CONTROL_TOKEN_HEADER) or ""
            return secrets.compare_digest(got, token)

        def _shutdown(self):
            if not self._authorized():
                return self._json(403, {"err": "forbidden"})
            self._json(200, {"status": "stopping"})
            try:
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            except Exception:
                pass
            # Tornado IOLoop.add_callback 线程安全；stop 后 main() 返回、atexit 收尾
            tornado_loop.add_callback(tornado_loop.stop)

        def do_GET(self):
            if self.path.split("?")[0] in ("/health", "/"):
                reader_port = getattr(reader_server, "port", 0) if reader_server else 0
                reader_alive = bool(reader_server and reader_server.probe())
                payload = {"status": "ok", "pid": os.getpid(),
                           "port": app_port,
                           "reader": "ok" if reader_alive else "down",
                           "reader_port": reader_port or None}
                if reader_port and not reader_alive:
                    payload["reader_hint"] = "reader static server unresponsive; restart the app"
                return self._json(200, payload)
            if self.path.split("?")[0] == "/shutdown":
                return self._shutdown()
            return self._json(404, {"err": "notfound"})

        def do_POST(self):
            if self.path.split("?")[0] == "/shutdown":
                return self._shutdown()
            return self._json(404, {"err": "notfound"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.tornado_loop = tornado_loop
    server.app_port = app_port
    thread = threading.Thread(target=server.serve_forever,
                              name="mybooks-control", daemon=True)
    thread.start()
    return server


def _build_options_argv(layout: Layout, host: str, port: int) -> list[str]:
    return [
        "mybooks-backend",
        "--host=%s" % host,
        "--port=%d" % port,
        "--with-library=%s" % layout.library_dir,
        "--logging=info",
        "--log-file-prefix=%s" % os.path.join(layout.log_dir, "mybooks.log"),
    ]


def _db_ready(layout: Layout) -> bool:
    import sqlite3

    if not os.path.isfile(layout.db_path):
        return False
    try:
        con = sqlite3.connect("file:%s?mode=ro" % layout.db_path.replace("\\", "/"),
                              uri=True, timeout=2)
        try:
            row = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='readers'"
            ).fetchone()
            return bool(row)
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _self_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.abspath(__file__)]


def _run_syncdb(layout: Layout) -> None:
    """首次运行建表：与上游 Docker 完全相同（server.py --syncdb），子进程执行。"""
    _log("初始化数据库表（syncdb）...")
    env = dict(os.environ)
    apply_env(layout, env)
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    cmd = _self_command() + ["--syncdb"]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=env, timeout=600, **kwargs)
    if not _db_ready(layout):
        raise BootstrapError(
            "初始化数据库失败（exit=%s）：%s" % (
                proc.returncode,
                (proc.stdout or b"").decode("utf-8", "replace")[-800:]))


def _stub_flask_debug_hook() -> None:
    """上游 main() 在 IOLoop 退出后会执行 flask.ext.sqlalchemy 调试钩子。

    flask 不是 mybooks 的运行依赖（Docker 镜像同样没有），正常关机会在这里
    抛 ModuleNotFoundError 让进程以非 0 退出；而且该行还引用了 tornado
    Application 上不存在的 `import_name`。桌面端不需要这个调试钩子：补一个
    无害的 import_name，并在 flask 不可用时注入 no-op 模块，保证退出码为 0。
    """
    try:
        from tornado import web as _web
        if not hasattr(_web.Application, "import_name"):
            _web.Application.import_name = ""
    except Exception:
        pass
    try:
        import flask  # noqa: F401
        return
    except ImportError:
        pass
    import types

    flask_mod = types.ModuleType("flask")
    ext_mod = types.ModuleType("flask.ext")
    sa_mod = types.ModuleType("flask.ext.sqlalchemy")

    class _EngineDebuggingSignalEvents:
        def __init__(self, *args, **kwargs):
            pass

        def register(self):
            pass

    sa_mod._EngineDebuggingSignalEvents = _EngineDebuggingSignalEvents
    ext_mod.sqlalchemy = sa_mod
    flask_mod.ext = ext_mod
    sys.modules.setdefault("flask", flask_mod)
    sys.modules.setdefault("flask.ext", ext_mod)
    sys.modules.setdefault("flask.ext.sqlalchemy", sa_mod)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                capture_output=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            text = (out.stdout or b"").decode("utf-8", "replace")
            # 找到时输出一行 CSV（含 pid）；找不到时是本地化的 INFO 提示
            return str(pid) in text and "," in text
        except Exception:
            return True  # 探测失败时保守继续，避免误杀
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _watch_parent(loop, parent_pid: int) -> None:
    """壳进程崩溃/被杀时，后端不能变成孤儿（calibre-server 也会跟着泄漏）。"""

    def run():
        while True:
            time.sleep(3)
            if not _pid_alive(parent_pid):
                _log("父进程（桌面壳）已退出，停止后端")
                try:
                    loop.add_callback(loop.stop)
                except Exception:
                    os._exit(0)
                return

    threading.Thread(target=run, name="parent-watch", daemon=True).start()


def _start_reader_static(layout: Layout, host: str, port: int,
                         tls_context=None):
    """启动 MyReader 静态服务器；静态产物缺失/启动失败时返回 None（回退内置阅读器）。"""
    static_root = getattr(layout, "myreader_static_dir", "")
    if not reader_static_ready(static_root):
        _log("MyReader 静态产物缺失（%r），回退 epubjs/pdfjs 阅读器" % static_root)
        return None
    try:
        server = start_reader_static(layout, host, port, log=_log,
                                     tls_context=tls_context)
        return server
    except Exception as exc:  # noqa: BLE001 - 回退而非阻塞桌面启动
        _log("MyReader 静态服务器启动失败：%s（回退 epubjs/pdfjs）" % exc)
        return None


def _run_epub_to_audio_worker(script: str, worker_args: list) -> int:
    """frozen backend 的隐藏模式：以子进程方式运行 epub_to_audio/main.py。"""
    try:
        layout = resolve_layout()
    except Exception as exc:  # noqa: BLE001
        _log("有声书 worker 无法解析布局：%s" % exc)
        return 2
    epub_dir = os.path.abspath(
        os.path.join(layout.runtime_root, "webserver", "epub_to_audio"))
    main_py = os.path.abspath(script or os.path.join(epub_dir, "main.py"))
    try:
        if os.path.commonpath([main_py, epub_dir]) != epub_dir:
            _log("有声书 worker 脚本越界：%s" % main_py)
            return 2
    except ValueError:
        return 2
    if not os.path.isfile(main_py):
        _log("有声书 worker 脚本不存在：%s" % main_py)
        return 2
    # audiobook_generator 把日志写到相对 cwd 的 logs/；自动启动/受限快捷方式
    # 的 cwd 可能不可写，切到数据目录保证 logs 可写（输入/输出均为绝对路径）。
    try:
        os.makedirs(layout.data_dir, exist_ok=True)
        os.chdir(layout.data_dir)
    except OSError as exc:
        _log("有声书 worker 切换 cwd 失败：%s" % exc)
    # audiobook_generator 以源码形式随包分发；把目录放进 sys.path 后 runpy。
    if epub_dir not in sys.path:
        sys.path.insert(0, epub_dir)
    sys.argv = [main_py] + list(worker_args)
    import runpy

    try:
        runpy.run_path(main_py, run_name="__main__")
        return 0
    except SystemExit as exc:
        try:
            return int(exc.code or 0)
        except (TypeError, ValueError):
            return 0
    except Exception:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        return 1


def run(argv=None) -> int:
    # 必须先于任何 multiprocessing 使用：audiobook_generator 在 Worker 里用
    # multiprocessing.Pool；PyInstaller 冻结后 spawn 的子进程会重新执行本 exe
    # 并带 --multiprocessing-fork，freeze_support() 负责把它交给 PyInstaller
    # 的 multiprocessing hook，而不是落到 argparse。
    if getattr(sys, "frozen", False):
        import multiprocessing

        multiprocessing.freeze_support()
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "--epub-to-audio-worker":
        return _run_epub_to_audio_worker(raw[1] if len(raw) > 1 else "",
                                         raw[2:])
    args = _parse_args(raw)
    if args.data_dir:
        os.environ["MYBOOKS_DATA_DIR"] = args.data_dir
    if args.library:
        os.environ["MYBOOKS_LIBRARY"] = args.library
    if args.calibre_dir:
        os.environ["MYBOOKS_CALIBRE_DIR"] = args.calibre_dir
    if args.port is not None:
        os.environ["MYBOOKS_PORT"] = str(args.port)

    layout = None
    state_path = None
    try:
        layout = resolve_layout()
        state_path = layout.backend_state_path
        if args.print_layout:
            for name in ("app_dir", "data_dir", "runtime_root", "shim_dir",
                         "calibre_dir", "ffmpeg_dir", "html_dir", "library_dir",
                         "settings_dir", "system_plugins_dir",
                         "myreader_static_dir", "fonts_dir", "tool_python",
                         "log_dir"):
                print("%-20s %s" % (name, getattr(layout, name)))
            return 0
        if os.name == "nt" and getattr(sys, "frozen", False) and not args.syncdb:
            # 退出/重启/崩溃时由内核一并结束 tool-python worker、pip、ffmpeg 等子进程，
            # 避免孤儿进程占用 CPU 或锁住安装目录（升级/卸载前也能顺利替换文件）。
            install_child_process_job()
        layout.ensure_dirs()
        # 上游 AZW3 转换固定嵌入 Lato；calibre 只扫描配置目录下的 fonts/。
        # 必须在 calibre-server / ebook-convert 启动前就位。
        install_calibre_fonts(layout, log=logging.getLogger("desktop"))

        # 旧版落盘的自动检查更新/工具商店开关首次升级强制迁移为开启
        # （之后尊重用户在设置页的关闭选择）。
        migrate_desktop_defaults(layout.settings_dir, layout.data_dir)
        # auto.py 同时用于判断安装是否完成、以及设置页保存过的用户选项；
        # 先读一次，避免 managed_settings 再读盘。
        auto_settings = read_auto_settings(layout.settings_dir)
        install_pending = not bool(auto_settings.get("installed"))

        # 端口：显式 --port / MYBOOKS_PORT 优先，占用则自动换空闲端口。
        # 安装完成前只监听本机：安装页无鉴权，局域网默认开启时不能让同网段
        # 抢先创建管理员；安装完成后上游重启后端再按调用方要求绑定 0.0.0.0。
        host = args.host or "127.0.0.1"
        loopback = bind_host(host, install_pending)
        if loopback != host:
            _log("安装完成前仅监听 %s（安装完成后自动重启开放局域网）" % loopback)
            host = loopback
        preferred = int(os.environ.get("MYBOOKS_PORT") or 8080)
        port = pick_port(host, preferred)

        # MyReader 静态层：必须在写 manual.py / import webserver 之前启动，
        # 这样 EPUB_VIEWER/PDF_READER 能按「静态层是否真的可用」决定，
        # /readerx 的 302 端口也随即可用。syncdb 子进程不需要它。
        reader_server = None
        tls_manager = None
        tls_context = None
        if not args.syncdb:
            from desktop_tls import TLSManager

            tls_enabled = (os.environ.get("MYBOOKS_TLS") or "").strip().lower() in (
                "1", "true", "yes", "on")
            tls_manager = TLSManager(layout.data_dir, tls_enabled, log=_log)
            try:
                tls_context = tls_manager.prepare()
            except Exception as exc:  # noqa: BLE001
                raise BootstrapError("HTTPS 初始化失败：%s" % exc) from exc
            reader_server = _start_reader_static(
                layout, host, port, tls_context=tls_context)
            if reader_server is not None:
                atexit.register(reader_server.stop)

        settings = layout.managed_settings(
            install_pending, reader_available=reader_server is not None,
            auto_settings=auto_settings)
        write_manual_settings(layout.settings_dir, settings)
        apply_env(layout)
        # 桌面 WebView 用回环地址打开时，/api/user/info 的 siteUrl 默认下发
        # 局域网地址（SITE_URL 未配置时），OPDS/WebDAV 说明页与分享链接
        # 才不会显示成 127.0.0.1；关掉局域网访问时为空串，仍回退当前地址。
        os.environ["MYBOOKS_DESKTOP_SITE_URL"] = desktop_default_site_url(
            host, port, "https" if tls_context is not None else "http")
        # 开发运行（非 frozen）把更新公告补进 clone/app/dist/static，安装包则
        # 由 tools/build_backend.py 在打包时复制。
        ensure_release_assets(layout, log=logging.getLogger("desktop"))

        # 设置目录必须先于 webserver 导入进入 sys.path：webserver.loader 在
        # import 时就会 `import auto` / `import manual`；shim 先于 mybooks 根，
        # 保证 `import calibre` 命中 shim 而不是克隆里的同名目录。
        sys.path.insert(0, layout.settings_dir)
        if layout.runtime_root not in sys.path:
            sys.path.insert(0, layout.runtime_root)
        sys.path.insert(0, layout.shim_dir)  # 最后插入 → 优先级最高
        preload_settings_modules(layout.settings_dir)

        import tornado.ioloop  # noqa: E402
        loop = tornado.ioloop.IOLoop.current()

        # 版本串必须在 import webserver.main 之前覆盖：main 与各 handler 在
        # 导入时就用 `from webserver.version import VERSION` 取走了常量。
        _log("MyBooks 版本：%s" % apply_version(layout))

        import webserver.main as webmain  # noqa: E402

        options = webmain.options
        options.path_calibre = layout.shim_dir
        options.path_resources = layout.calibre_resources
        options.path_plugins = layout.calibre_plugins
        options.path_system_plugins = layout.system_plugins_dir
        options.path_bin = layout.calibre_dir

        from calibre._shim.platform_win import install as install_platform  # noqa: E402
        install_platform()
        # 必须先于 webmain.main()：Application 构造时就会启动 autoreload
        disable_tornado_autoreload()
        patch_upstream_paths(
            layout, reader_port=reader_server.port if reader_server else None,
            reader_server=reader_server, tls_manager=tls_manager)
        if tls_context is not None:
            # 桌面端没有 nginx；替换 tornado HTTPServer，让 main() 内部创建的
            # 监听器直接使用同一个 TLS context（证书热更新对两侧同时生效）。
            from desktop_tls import patch_tornado_httpserver

            patch_tornado_httpserver(tls_context)

        if args.syncdb:
            sys.argv = _build_options_argv(layout, host, port) + ["--syncdb"]
            webmain.main()
            return 0

        ensure_library(layout, log=_log)
        if not _db_ready(layout):
            _run_syncdb(layout)

        token = secrets.token_hex(16)
        control = _start_control_server(loop, port, token, reader_server)
        control_port = control.server_address[1]

        state = {
            "pid": os.getpid(),
            "host": host,
            "port": port,
            "scheme": "https" if tls_context is not None else "http",
            "tls": tls_context is not None,
            "control_port": control_port,
            "control_token": token,
            "reader_port": reader_server.port if reader_server else None,
            "library": layout.library_dir,
            "data_dir": layout.data_dir,
            "log": os.path.join(layout.log_dir, "mybooks.log"),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "installed": not install_pending,
        }
        write_json_atomic(state_path, state)
        _log("listening on %s://%s:%d (control %d, library %s)" % (
            state["scheme"], host, port, control_port, layout.library_dir))

        def _cleanup():
            try:
                control.shutdown()
            except Exception:
                pass
            try:
                if reader_server is not None:
                    reader_server.stop()
            except Exception:
                pass
            try:
                if state_path and os.path.exists(state_path):
                    os.remove(state_path)
            except OSError:
                pass

        atexit.register(_cleanup)
        try:
            signal.signal(signal.SIGTERM, lambda *_: loop.add_callback(loop.stop))
            signal.signal(signal.SIGINT, lambda *_: loop.add_callback(loop.stop))
        except (ValueError, OSError):
            pass
        parent_pid = int(os.environ.get("MYBOOKS_PARENT_PID") or 0)
        if parent_pid > 0:
            _log("parent watch armed: pid=%d" % parent_pid)
            _watch_parent(loop, parent_pid)
        else:
            _log("parent watch disabled（未设置 MYBOOKS_PARENT_PID）")

        sys.argv = _build_options_argv(layout, host, port)
        _stub_flask_debug_hook()
        webmain.main()
        return 0
    except BootstrapError as exc:
        _log("启动失败：%s" % exc)
        if state_path:
            write_json_atomic(state_path, {"pid": os.getpid(), "error": str(exc)})
        return 2
    except Exception as exc:  # noqa: BLE001 - 打包后的入口需要把完整栈写给壳/日志
        import traceback
        traceback.print_exc()
        _log("启动异常：%s" % exc)
        if state_path:
            try:
                write_json_atomic(state_path, {"pid": os.getpid(), "error": str(exc)})
            except Exception:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
