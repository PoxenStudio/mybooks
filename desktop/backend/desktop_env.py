# -*- coding: utf-8 -*-
"""mybooks-desktop 后端启动引导（不 import webserver，可独立单测）。

职责：
1. 解析安装布局：app_dir / data_dir / shim / calibre portable / ffmpeg / 前端 dist；
2. 生成桌面端固定设置 `<data>/settings/manual.py`——每次启动原子重写，放
   settings_path / html_path / with_library / user_database 等**桌面布局键**。
   选 manual.py 而不是 auto.py 的原因：mybooks 的安装页/设置页会整份重写
   auto.py（`SettingsSaver.dumpfile`），路径键会被抹掉；`webserver/loader.py`
   的加载顺序是 settings.py → auto.py → manual.py，manual 优先级最高且
   mybooks 从不写它。
3. calibre 子进程环境（配置/缓存目录、SHIM_CALIBRE_BIN、PATH、UTF-8）；
4. 端口选择 + `<data>/backend.json` 状态文件（Tauri 壳据此拿端口/控制端口）；
5. 首次运行用 `calibredb --with-library <lib> list` 初始化空书库（实测可建库）。
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass

APP_NAME = "MyBooks"
CALIBRE_SERVER_NAMES = ("calibre-server.exe", "calibre-server")
FFMPEG_NAMES = ("ffmpeg.exe", "ffmpeg")
MANUAL_HEADER = (
    "# -*- coding: utf-8 -*-\n"
    "# 由 mybooks-desktop 后端在每次启动时生成/重写，请勿手工编辑：\n"
    "# 桌面端安装布局（程序目录/数据目录/书库/端口）以本文件为准。\n"
)


class BootstrapError(RuntimeError):
    pass


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _env(environ, name: str) -> str:
    return (environ.get(name) or "").strip()


def _abspath(path: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(path)))


def _has_file(dir_path: str, *names: str) -> bool:
    return bool(dir_path) and os.path.isdir(dir_path) and all(
        os.path.isfile(os.path.join(dir_path, n)) for n in names
    )


def _has_any_file(dir_path: str, names) -> bool:
    return bool(dir_path) and os.path.isdir(dir_path) and any(
        os.path.isfile(os.path.join(dir_path, n)) for n in names
    )


def _platform_data_base(environ) -> str:
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    if os.name == "nt":
        return environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share")


def _first_existing_dir(candidates) -> str:
    for cand in candidates:
        if cand and os.path.isdir(cand):
            return _abspath(cand)
    return ""


def _first_html_dir(candidates) -> str:
    """前端目录：优先含 index.html 的候选（空 app/dist 视为未构建）。"""
    for cand in candidates:
        if cand and os.path.isfile(os.path.join(cand, "index.html")):
            return _abspath(cand)
    return _first_existing_dir(candidates)


def _search_calibre(root: str) -> str:
    """在 root 及其常见 portable / 应用包布局下找 calibre-server。"""
    if not root:
        return ""
    candidates = [
        root,
        os.path.join(root, "calibre"),
        os.path.join(root, "Calibre"),
        os.path.join(root, "Calibre Portable", "Calibre"),
        os.path.join(root, "calibre", "Calibre"),
        os.path.join(root, "calibre", "Contents", "MacOS"),
        os.path.join(root, "calibre.app", "Contents", "MacOS"),
    ]
    for cand in candidates:
        if _has_any_file(cand, CALIBRE_SERVER_NAMES):
            return _abspath(cand)
    return ""


def _search_ffmpeg(root: str) -> str:
    if not root:
        return ""
    candidates = [root, os.path.join(root, "bin")]
    for cand in candidates:
        if _has_any_file(cand, FFMPEG_NAMES):
            return _abspath(cand)
    return ""


def _tool_python_executable(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    if os.name == "posix" and not os.access(path, os.X_OK):
        return False
    return True


def _tool_python_in(directory: str) -> str:
    """在目录里找随包工具 Python 解释器（Windows 嵌入包 / POSIX 独立构建）。"""
    if not directory:
        return ""
    if os.name == "nt":
        relative = (("python.exe",),)
    else:
        relative = (("bin", "python3"), ("bin", "python"))
    for parts in relative:
        path = os.path.join(directory, *parts)
        if _tool_python_executable(path):
            return _abspath(path)
    return ""


@dataclass(frozen=True)
class Layout:
    app_dir: str          # 安装根（Tauri exe 所在目录）
    data_dir: str         # 用户数据根（书库/配置/日志，卸载不删）
    runtime_root: str     # mybooks 代码根（frozen=_MEIPASS；开发=mybooks 克隆）
    shim_dir: str         # shim calibre 包根（path-calibre）
    calibre_dir: str      # calibre-server / calibredb 所在目录
    ffmpeg_dir: str
    html_dir: str         # 前端 dist（static/html path）
    resource_dir: str     # webserver/resources
    i18n_dir: str         # webserver/i18n
    system_plugins_dir: str  # mybooks calibre 插件 zip（cbz/djvu/uvz）
    library_dir: str
    settings_dir: str
    log_dir: str
    myreader_static_dir: str = ""  # MyReader 静态导出产物（readerx/open.html 所在）
    fonts_dir: str = ""           # 随包字体（Lato；AZW3 转换用）
    tool_python: str = ""         # 随包工具 Python 解释器（MYBOOKS_TOOL_PYTHON）

    @property
    def db_path(self) -> str:
        return os.path.join(self.data_dir, "calibre-webserver.db")

    @property
    def backend_state_path(self) -> str:
        return os.path.join(self.data_dir, "backend.json")

    @property
    def calibre_resources(self) -> str:
        return os.path.join(self.calibre_dir, "resources")

    @property
    def calibre_plugins(self) -> str:
        return os.path.join(self.calibre_dir, "plugins")

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.settings_dir, self.log_dir,
                     self.library_dir,
                     os.path.join(self.data_dir, "upload"),
                     os.path.join(self.data_dir, "imports"),
                     os.path.join(self.data_dir, "convert"),
                     os.path.join(self.data_dir, "progress"),
                     os.path.join(self.data_dir, "extract"),
                     os.path.join(self.data_dir, "ssl"),
                     os.path.join(self.data_dir, "tools"),
                     os.path.join(self.data_dir, "cache"),
                     os.path.join(self.data_dir, "sync"),
                     os.path.join(self.data_dir, "audios"),
                     os.path.join(self.data_dir, "resources", "friends"),
                     os.path.join(self.data_dir, "resources", "author_avatar"),
                     os.path.join(self.data_dir, "resources", "cover_backgrounds"),
                     os.path.join(self.data_dir, "toolbox"),
                     os.path.join(self.data_dir, "calibre-config"),
                     os.path.join(self.data_dir, "calibre-cache")):
            os.makedirs(path, exist_ok=True)

    def managed_settings(self, install_pending: bool,
                         reader_available: bool = False,
                         auto_settings=None) -> dict:
        """桌面端强制设置（写入 manual.py）。

        ``reader_available``：MyReader 静态层已构建且静态服务器启动成功时，
        默认使用 MyReader 阅读 EPUB/PDF/CBZ/FB2；否则回退到 app/dist 自带的
        epub.js / pdf.js（安装包在缺少静态产物时仍可阅读）。

        ``auto_settings``：auto.py 里用户保存过的设置。设置页可调的键
        （AUTO_CHECKING_NEW_VERSION / ENABLE_TOOLBOX_STORE / EPUB_VIEWER /
        PDF_READER / scan_upload_path）只在用户尚未保存时写入桌面默认值——
        manual.py 优先级高于 auto.py，每次都写死会让设置页的修改在重启后复位。
        """
        if auto_settings is None:
            auto_settings = read_auto_settings(self.settings_dir)
        saved = auto_settings if isinstance(auto_settings, dict) else {}

        def user_saved(key):
            return key in saved

        settings = {
            # 页脚版本行与服务器版保持一致：只显示 mybooks 版本号
            # （AppFooter 会在 STANDALONE=True 时追加 "(Standalone)"）。
            "STANDALONE": False,
            # Tornado Application 会按 static_path 自动注册一个 /static/ 前缀的
            # StaticFileHandler（root=app/dist），把 /static/foo 映射成
            # app/dist/foo 而不是 app/dist/static/foo → 内置 epubjs 阅读器的
            # /static/epubreader/* 全 404。把前缀挪到不用的路径，让 /static/*
            # 落到我们自己的 SpaStaticHandler（root=app/dist）。
            "static_url_prefix": "/__mybooks_static__/",
            "settings_path": self.settings_dir + os.sep,
            "settings_dir": self.settings_dir,
            "html_path": self.html_dir,
            "static_path": self.html_dir,
            "i18n_path": self.i18n_dir,
            "resource_path": self.resource_dir,
            # 上游只在保存设置时写这个文件（运行时没有任何读取方）；指到可写的数据目录
            "nuxt_env_path": os.path.join(self.data_dir, "nuxt.env"),
            "with_library": self.library_dir,
            "user_database": "sqlite:///" + self.db_path.replace("\\", "/"),
            "upload_path": os.path.join(self.data_dir, "upload"),
            "convert_path": os.path.join(self.data_dir, "convert"),
            "progress_path": os.path.join(self.data_dir, "progress"),
            "extract_path": os.path.join(self.data_dir, "extract"),
            "ssl_crt_file": os.path.join(self.data_dir, "ssl", "ssl.crt"),
            "ssl_key_file": os.path.join(self.data_dir, "ssl", "ssl.key"),
            # 上游默认 "/data/books/tools"、"/data/cache"、"/data/sync"（Docker 布局）
            "TOOL_ROOT": os.path.join(self.data_dir, "tools"),
            "CACHE_DIR": os.path.join(self.data_dir, "cache"),
            "MYREADER_SYNC_PATH": os.path.join(self.data_dir, "sync"),
            "audio_output_folder": os.path.join(self.data_dir, "audios"),
        }
        if not user_saved("AUTO_CHECKING_NEW_VERSION"):
            # 与上游默认一致：桌面端默认开启自动检查版本更新；用户在设置页
            # 关闭后写入 auto.py，后续启动尊重其选择。
            settings["AUTO_CHECKING_NEW_VERSION"] = True
        if not user_saved("ENABLE_TOOLBOX_STORE"):
            # 与上游默认一致：桌面端默认开启工具商店；用户在设置页关闭后
            # 写入 auto.py，后续启动尊重其选择。
            settings["ENABLE_TOOLBOX_STORE"] = True
        # 上游 /read/<id> 在 EPUB_VIEWER=MyReader 时 302 到 /readerx/open，
        # 由静态服务器的 302 转给 MyReader；静态层缺失时必须回退到内置
        # 阅读器（epubjs / pdf.js），否则 /readerx 会 404。
        if not reader_available:
            settings["EPUB_VIEWER"] = "epubjs.html"
            settings["PDF_READER"] = "pdfjs.html"
        else:
            if not user_saved("EPUB_VIEWER"):
                settings["EPUB_VIEWER"] = "MyReader"
            if not user_saved("PDF_READER"):
                settings["PDF_READER"] = "MyReader"
        if not valid_scan_upload_path(saved.get("scan_upload_path")):
            # 旧容器版/迁移过来的 auto.py 常带 Docker 路径或失效的旧数据目录；
            # 这种值不能当成用户保存的桌面设置，否则导入和目录监控全失效。
            settings["scan_upload_path"] = os.path.join(self.data_dir, "imports")
        if install_pending:
            # 上游默认 site_language="auto" 在安装完成前会被前端当成 locale 名
            # （auto.json 不存在）；安装页会按用户选择写 auto.py 覆盖，安装完成后
            # 不再注入，保证用户语言选择生效。
            settings["site_language"] = "zh"
        return settings


def default_app_dir(frozen=None, executable=None) -> str:
    frozen = is_frozen() if frozen is None else frozen
    executable = executable or sys.executable
    exe_dir = os.path.dirname(_abspath(executable))
    if frozen and os.path.basename(exe_dir).lower() == "backend":
        # <app>/backend/mybooks-backend.exe -> <app>
        return os.path.dirname(exe_dir)
    return exe_dir


def default_data_dir(environ=None, app_dir=None) -> str:
    """默认数据目录。

    Windows 安装版放 `<安装目录>/data`（卸载时由安装器保留）；macOS / Linux
    安装包位于应用包或系统目录（只读），数据统一放用户数据目录。
    开发运行不传 app_dir，同样用平台数据目录。
    """
    environ = os.environ if environ is None else environ
    if app_dir and os.name == "nt":
        return os.path.join(_abspath(app_dir), "data")
    return os.path.join(_platform_data_base(environ), APP_NAME)


def default_library_dir(environ=None, app_dir=None) -> str:
    """默认书库目录。

    Windows 安装版放 `<安装目录>/library`；calibre 在 Windows 上硬性要求
    书库路径 < 75 字符，安装目录过长时退回用户主目录（calibre 自己的默认布局）。
    macOS / Linux 固定放用户主目录下的 `MyBooks Library`。
    """
    environ = os.environ if environ is None else environ
    if app_dir and os.name == "nt":
        candidate = os.path.join(_abspath(app_dir), "library")
        if len(candidate) < 75:
            return candidate
    base = environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(base, "MyBooks Library")


def validate_library_path(library_dir: str) -> None:
    if os.name != "nt":
        return
    # calibre/db/backend.py：iswindows 且 len(library_path) > 75 抛 ValueError
    if len(library_dir) >= 75:
        raise BootstrapError(
            "书库路径过长（%d 字符）：calibre 在 Windows 要求 < 75 字符。\n"
            "请把程序安装到更短的路径，或用 MYBOOKS_LIBRARY 指定更短的书库目录：%s"
            % (len(library_dir), library_dir))


def resolve_layout(environ=None, frozen=None, executable=None,
                   bundle_dir=None) -> Layout:
    environ = os.environ if environ is None else environ
    frozen = is_frozen() if frozen is None else frozen
    executable = executable or sys.executable
    repo_dir = os.path.dirname(os.path.dirname(_abspath(__file__)))
    meipass = bundle_dir or getattr(sys, "_MEIPASS", repo_dir)

    app_dir = _abspath(_env(environ, "MYBOOKS_APP_DIR") or default_app_dir(frozen, executable))
    # 安装版的 data 落在安装目录下；开发运行沿用它原来的 %LOCALAPPDATA%\MyBooks
    if frozen:
        data_dir = _abspath(_env(environ, "MYBOOKS_DATA_DIR") or
                            default_data_dir(environ, app_dir))
    else:
        data_dir = _abspath(_env(environ, "MYBOOKS_DATA_DIR") or default_data_dir(environ))

    if frozen:
        runtime_root = _abspath(meipass)
        shim_dir = _first_existing_dir([
            os.path.join(runtime_root, "shim"),
            os.path.join(app_dir, "shim"),
        ])
    else:
        clone = _env(environ, "MYBOOKS_CLONE")
        if not clone:
            # monorepo: desktop/backend -> repo root
            clone = os.path.dirname(repo_dir)
        runtime_root = _abspath(clone)
        if not os.path.isdir(os.path.join(runtime_root, "webserver")):
            raise BootstrapError("找不到 mybooks 代码（webserver/）：%r" % runtime_root)
        shim_dir = _first_existing_dir([
            _env(environ, "MYBOOKS_SHIM"),
            os.path.join(repo_dir, "shim"),
        ])
    if not os.path.isdir(os.path.join(shim_dir, "calibre")):
        raise BootstrapError("找不到 shim/calibre 包（shim_dir=%r）" % shim_dir)

    calibre_dir = _search_calibre(_env(environ, "MYBOOKS_CALIBRE_DIR") or
                                  _env(environ, "SHIM_CALIBRE_BIN"))
    if not calibre_dir:
        calibre_dir = _search_calibre(app_dir) or _search_calibre(meipass)
    if not calibre_dir:
        raise BootstrapError(
            "找不到 calibre-server：请设置 MYBOOKS_CALIBRE_DIR，"
            "或把 calibre 放到 %s" % os.path.join(app_dir, "calibre"))

    ffmpeg_dir = _search_ffmpeg(_env(environ, "MYBOOKS_FFMPEG_DIR") or
                                os.path.join(app_dir, "ffmpeg"))

    if frozen:
        html_candidates = [
            _env(environ, "MYBOOKS_HTML_DIR"),
            os.path.join(meipass, "app", "dist"),
            os.path.join(app_dir, "app", "dist"),
            os.path.join(meipass, "webserver", "resources"),
        ]
        resource_dir = _first_existing_dir([
            os.path.join(meipass, "webserver", "resources"),
            os.path.join(app_dir, "app", "resources"),
        ])
        i18n_dir = _first_existing_dir([
            os.path.join(meipass, "webserver", "i18n"),
        ])
    else:
        html_candidates = [
            _env(environ, "MYBOOKS_HTML_DIR"),
            os.path.join(runtime_root, "app", "dist"),
            os.path.join(runtime_root, "webserver", "resources"),
        ]
        resource_dir = _first_existing_dir([os.path.join(runtime_root, "webserver", "resources")])
        i18n_dir = _first_existing_dir([os.path.join(runtime_root, "webserver", "i18n")])

    html_dir = _first_html_dir(html_candidates)
    if not html_dir:
        raise BootstrapError("找不到前端目录（app/dist 或 webserver/resources）：%r" % (html_candidates,))

    # 随包字体：frozen 在 _internal/fonts，开发在 backend/fonts。
    font_candidates = [os.path.join(meipass, "fonts")] if frozen else [
        os.path.join(repo_dir, "backend", "fonts"),
    ]
    fonts_dir = _first_existing_dir(font_candidates)

    system_plugins = _env(environ, "MYBOOKS_SYSTEM_PLUGINS")
    if not system_plugins:
        cands = [os.path.join(meipass, "system-plugins")] if frozen else [
            os.path.join(repo_dir, "build", "calibre-plugins"),
        ]
        system_plugins = _first_existing_dir(cands) or cands[0]

    if frozen:
        myreader_candidates = [
            _env(environ, "MYBOOKS_MYREADER_STATIC"),
            os.path.join(meipass, "myreader-static"),
            os.path.join(app_dir, "myreader-static"),
        ]
    else:
        myreader_candidates = [
            _env(environ, "MYBOOKS_MYREADER_STATIC"),
            os.path.join(repo_dir, "build", "myreader-static"),
            os.path.join(os.path.dirname(repo_dir), "build", "myreader-static"),
            os.path.join(app_dir, "myreader-static"),
        ]
    myreader_static_dir = _first_existing_dir(myreader_candidates)

    # 外置工具箱工具的运行解释器（如 audiobook_srt 的 faster-whisper 依赖）。
    # 显式环境变量优先（测试/自定义部署）；无效时告警并回退随包运行时，避免
    # 残留的环境变量把后端启动直接卡死。
    explicit_tool_python = _env(environ, "MYBOOKS_TOOL_PYTHON")
    if (len(explicit_tool_python) >= 2
            and explicit_tool_python[0] == explicit_tool_python[-1]
            and explicit_tool_python[0] in ("'", '"')):
        explicit_tool_python = explicit_tool_python[1:-1].strip()
    tool_python = ""
    if explicit_tool_python:
        expanded = os.path.expanduser(explicit_tool_python)
        if os.path.isabs(expanded) and _tool_python_executable(expanded):
            tool_python = _abspath(expanded)
        else:
            logging.warning(
                "[desktop] 忽略无效的 MYBOOKS_TOOL_PYTHON=%r（需要绝对路径且为可执行文件）",
                explicit_tool_python)
    if not tool_python and frozen:
        tool_python = _tool_python_in(os.path.join(app_dir, "tool-python"))
        if not tool_python:
            tool_python = _tool_python_in(os.path.join(meipass, "tool-python"))

    library_default = (default_library_dir(environ, app_dir) if frozen
                       else default_library_dir(environ))
    library_dir = _abspath(_env(environ, "MYBOOKS_LIBRARY") or library_default)
    validate_library_path(library_dir)
    settings_dir = os.path.join(data_dir, "settings")
    log_dir = os.path.join(data_dir, "logs")

    return Layout(
        app_dir=app_dir,
        data_dir=data_dir,
        runtime_root=runtime_root,
        shim_dir=shim_dir,
        calibre_dir=calibre_dir,
        ffmpeg_dir=ffmpeg_dir,
        html_dir=html_dir,
        resource_dir=resource_dir,
        i18n_dir=i18n_dir,
        system_plugins_dir=system_plugins,
        myreader_static_dir=myreader_static_dir,
        fonts_dir=fonts_dir,
        tool_python=tool_python,
        library_dir=library_dir,
        settings_dir=settings_dir,
        log_dir=log_dir,
    )


# ---------- settings/manual.py ----------

def render_manual_settings(settings: dict) -> str:
    lines = [MANUAL_HEADER, "settings = {\n"]
    for key in sorted(settings):
        lines.append("    %r: %r,\n" % (key, settings[key]))
    lines.append("}\n")
    return "".join(lines)


def write_manual_settings(settings_dir: str, settings: dict) -> str:
    os.makedirs(settings_dir, exist_ok=True)
    path = os.path.join(settings_dir, "manual.py")
    content = render_manual_settings(settings)
    fd, tmp = tempfile.mkstemp(prefix=".manual-", suffix=".tmp", dir=settings_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return path


def _read_auto_settings_strict(settings_dir: str) -> dict:
    path = os.path.join(settings_dir, "auto.py")
    if not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        source = f.read()
    ns = {"__name__": "mybooks_auto_probe", "__file__": path}
    exec(compile(source, path, "exec"), ns)  # noqa: S102 - 与上游 import auto 同信任级
    data = ns.get("settings")
    if data is None:
        return {}
    if isinstance(data, dict):
        return data
    try:
        return dict(data)
    except (TypeError, ValueError) as exc:
        raise ValueError("auto.py settings 不是映射") from exc


def read_auto_settings(settings_dir: str) -> dict:
    """读 auto.py（上游设置页保存的配置）；缺失/损坏时返回空字典。"""
    try:
        return _read_auto_settings_strict(settings_dir)
    except Exception:
        return {}


DESKTOP_DEFAULTS_MARKER = ".desktop-defaults-migrated"
DESKTOP_MIGRATE_ENABLED_KEYS = (
    "AUTO_CHECKING_NEW_VERSION",
    "ENABLE_TOOLBOX_STORE",
)


def _write_text_atomic(path: str, content: str) -> None:
    fd, tmp = tempfile.mkstemp(
        prefix=".auto-", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _replace_auto_false_keys(settings_dir: str, keys) -> bool:
    """把 auto.py 中指定键的 False 字面量改为 True，保留注释/迁移 guard。"""
    path = os.path.join(settings_dir, "auto.py")
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        source = f.read()
    new_source = source
    for key in keys:
        pattern = re.compile(
            r"(?m)^([ \t]*(['\"])%s\2[ \t]*:[ \t]*)False([ \t]*,?[ \t]*\r?)$"
            % re.escape(key)
        )
        new_source, count = pattern.subn(
            lambda m: m.group(1) + "True" + m.group(3), new_source
        )
        if not count:
            return False
    if new_source == source:
        return False
    _write_text_atomic(path, new_source)
    try:
        saved = _read_auto_settings_strict(settings_dir)
        if all(saved.get(key) is True for key in keys):
            return True
    except Exception:
        pass
    # 写入后读回不是 True：还原原文件，避免把配置改成未知状态
    _write_text_atomic(path, source)
    return False


def migrate_desktop_defaults(settings_dir: str, data_dir: str) -> bool:
    """把旧版落盘的 AUTO_CHECKING_NEW_VERSION / ENABLE_TOOLBOX_STORE
    强制迁移为开启（一次性），之后用户在设置页的关闭选择仍持久保留。
    """
    marker = os.path.join(data_dir, DESKTOP_DEFAULTS_MARKER)
    if os.path.exists(marker):
        return False
    path = os.path.join(settings_dir, "auto.py")
    try:
        if os.path.isfile(path):
            saved = _read_auto_settings_strict(settings_dir)
            targets = [
                key for key in DESKTOP_MIGRATE_ENABLED_KEYS
                if saved.get(key) is False
            ]
            if targets and not _replace_auto_false_keys(settings_dir, targets):
                logging.warning(
                    "[desktop] auto.py 无法就地修改 %s，按原配置保留",
                    ",".join(targets),
                )
        os.makedirs(data_dir, exist_ok=True)
        with open(marker, "w", encoding="utf-8", newline="\n") as f:
            f.write("1\n")
    except OSError:
        logging.warning("[desktop] 迁移桌面默认开启项失败", exc_info=True)
        return False
    except Exception:
        logging.exception("[desktop] 迁移桌面默认开启项失败")
        return False
    return True


def detect_installed(settings_dir: str) -> bool:
    """读 auto.py 判断是否已完成 mybooks 安装页流程（auto.py 由上游写）。"""
    return bool(read_auto_settings(settings_dir).get("installed"))


def valid_scan_upload_path(value) -> bool:
    """auto.py 里的 scan_upload_path 是否是本机可用的桌面路径。

    旧 WSL2 容器版 auto.py（安装页/首页公告/整份设置 dump 都会落盘）常见
    Docker 路径 ``/data/books/imports/`` 或已失效的其他数据目录路径；这类值
    不能当成用户有意保存的桌面设置，否则扫描/导入/目录监控都会失效。
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or not os.path.isabs(text):
        return False
    if text.replace("\\", "/").rstrip("/") == "/data/books/imports":
        return False
    return os.path.isdir(text)


def preload_settings_modules(settings_dir: str) -> None:
    """在 import webserver 之前把 auto/manual 钉到桌面端设置目录。

    webserver.loader 用裸 `import auto` / `import manual` 找配置；若系统里恰好
    存在 "/data/books/settings"（Windows 上是 C:\\data\\books\\settings）之类的
    历史目录，会命中别人的配置。这里直接按路径装载并写入 sys.modules，
    保证加载的一定是本安装的数据目录。
    """
    import importlib.util
    import types

    for name in ("auto", "manual"):
        path = os.path.join(settings_dir, name + ".py")
        module = None
        if os.path.isfile(path):
            try:
                spec = importlib.util.spec_from_file_location(name, path)
                module = importlib.util.module_from_spec(spec)
                sys.modules[name] = module
                spec.loader.exec_module(module)
                continue
            except Exception:
                # 与上游 loader 的 try/except 语义一致：坏配置不阻塞启动
                module = None
        if module is None:
            stub = types.ModuleType(name)
            stub.settings = {}
            sys.modules[name] = stub


# ---------- 端口 / 状态文件 ----------

def _bind_address(host: str):
    host = (host or "").strip() or "127.0.0.1"
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    return family, host


def port_available(host: str, port: int) -> bool:
    family, address = _bind_address(host)
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        s.bind((address, int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_port(host: str, preferred: int = 0) -> int:
    family, address = _bind_address(host)
    if preferred and port_available(address, preferred):
        return int(preferred)
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        s.bind((address, 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1", "[::1]")


def bind_host(host: str, install_pending: bool) -> str:
    """首次安装完成前只监听本机。

    安装页 `/api/admin/install` 无需登录，局域网默认开启后若在安装完成前就
    绑定 0.0.0.0，同网段的人可能抢先创建管理员。安装完成后上游会重启后端
    （cookie_secret 变化触发），届时按调用方要求重新绑定 0.0.0.0。
    """
    host = (host or "").strip() or "127.0.0.1"
    if install_pending and host not in LOOPBACK_HOSTS:
        return "127.0.0.1"
    return host


_LAN_IPV4_NETWORKS = (
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
)
# VPN/TUN/WSL/Hyper-V/VMware/代理 TUN 等虚拟网卡的常见名称片段（小写匹配）。
_VIRTUAL_IFACE_HINTS = (
    "vethernet", "hyper-v", "wsl", "vmware", "vmnet", "virtualbox", "vbox",
    "docker", "wireguard", "tailscale", "zerotier", "clash", "mihomo",
    "sing-box", "teredo", "isatap", "vpn", "hamachi", "radmin", "npcap",
    "loopback", "bluetooth", "wi-fi direct", "wifi direct", "tunnel",
    "virtual", "veth", "lxc", "virbr", "podman", "minikube",
    "本地连接*", "虚拟",
)
_VIRTUAL_IFACE_PREFIXES = (
    "tun", "tap", "wg", "utun", "ppp", "br-", "docker", "veth",
)


def _usable_lan_ipv4(ip) -> str:
    text = str(ip or "").split("%", 1)[0].strip()
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return ""
    if addr.version != 4:
        return ""
    if not any(addr in net for net in _LAN_IPV4_NETWORKS):
        return ""
    return text


def _is_virtual_interface(name: str) -> bool:
    lower = (name or "").strip().lower()
    if not lower:
        return False
    if any(hint in lower for hint in _VIRTUAL_IFACE_HINTS):
        return True
    return lower.startswith(_VIRTUAL_IFACE_PREFIXES)


def pick_lan_ipv4(candidates) -> str:
    """从候选地址中选一个可在局域网访问的本机 IPv4。

    候选可以是 ``"ip"`` 或 ``(ip, ifname[, is_up])``：只接受 RFC1918 私网
    地址（排除公网/CGNAT/198.18 TUN 段），跳过虚拟网卡与未启用接口。
    """
    for item in candidates or ():
        if isinstance(item, (tuple, list)):
            raw = item[0] if item else ""
            name = item[1] if len(item) > 1 else ""
            up = item[2] if len(item) > 2 else True
            if not up or _is_virtual_interface(name):
                continue
        else:
            raw = item
        ip = _usable_lan_ipv4(raw)
        if ip:
            return ip
    return ""


def _psutil_lan_interfaces():
    """枚举可用的物理网卡 RFC1918 IPv4，按 192.168 > 10 > 172.16 排序。"""
    try:
        import psutil
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
    except Exception:
        return []
    out = []
    try:
        for name, entries in addrs.items():
            if _is_virtual_interface(name):
                continue
            stat = stats.get(name)
            if stat is not None and not getattr(stat, "isup", True):
                continue
            for entry in entries:
                if getattr(entry, "family", None) != socket.AF_INET:
                    continue
                ip = _usable_lan_ipv4(getattr(entry, "address", ""))
                if ip:
                    out.append((ip, name))
    except Exception:
        return []

    def score(pair):
        addr = ipaddress.ip_address(pair[0])
        if addr in _LAN_IPV4_NETWORKS[0]:
            rank = 3
        elif addr in _LAN_IPV4_NETWORKS[1]:
            rank = 2
        else:
            rank = 1
        return (-rank, (pair[1] or "").lower(), pair[0])

    return sorted(out, key=score)


def _default_route_ipv4() -> str:
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # UDP connect 不会真的发包，只让系统选出默认路由出口地址。
            probe.connect(("192.0.2.1", 9))
            return _usable_lan_ipv4(probe.getsockname()[0])
        finally:
            probe.close()
    except Exception:
        return ""


def _hostname_lan_ipv4() -> str:
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except Exception:
        return ""
    for info in infos:
        try:
            ip = _usable_lan_ipv4(info[4][0])
        except Exception:
            continue
        if ip:
            return ip
    return ""


def detect_lan_ipv4() -> str:
    """探测本机局域网 IPv4（RFC1918，排除 VPN/TUN/WSL/Hyper-V 等虚拟网卡）。

    优先默认路由出口，但要求它属于可用物理接口；若默认路由在虚拟网卡
    （Clash/代理/VPN 全隧道）上，则改选物理网卡上的私网地址。任何探测
    异常都降级为空串，不能阻断桌面后端启动。
    """
    try:
        route_ip = _default_route_ipv4()
        interfaces = _psutil_lan_interfaces()
        if route_ip:
            if not interfaces or any(ip == route_ip for ip, _ in interfaces):
                return route_ip
        if interfaces:
            return interfaces[0][0]
        return _hostname_lan_ipv4()
    except Exception:
        return ""


def _is_loopback_bind_host(host: str) -> bool:
    raw = (host or "").strip()
    if not raw:
        return True
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if raw.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(raw).is_loopback
    except ValueError:
        return False


def desktop_default_site_url(host: str, port: int, scheme: str = "http",
                             lan_ip: str = None) -> str:
    """桌面端默认对外/局域网地址（用于 OPDS/WebDAV 说明页与分享链接）。

    仅在确实监听非回环地址（开启局域网访问）时返回
    ``scheme://<host或lan-ip>:<port>``；具体绑定地址直接采用该地址，
    通配符绑定才探测局域网 IP；否则返回空串，由前端回退当前访问地址。
    桌面 WebView 用 ``http://127.0.0.1:<port>`` 打开时，用户复制出来的
    默认地址应是手机/平板能访问的局域网地址而不是回环地址。
    """
    bind = (host or "").strip()
    if not bind or _is_loopback_bind_host(bind):
        return ""
    proto = (scheme or "http").strip().lower()
    if proto not in ("http", "https"):
        proto = "http"
    raw_bind = bind[1:-1] if bind.startswith("[") and bind.endswith("]") else bind
    if raw_bind == "::":
        # Tornado 对 AF_INET6 监听启用 IPV6_V6ONLY，探测到的 IPv4 地址不可达
        return ""
    if raw_bind != "0.0.0.0":
        try:
            ip = str(ipaddress.ip_address(raw_bind))
        except ValueError:
            return ""
    else:
        ip = detect_lan_ipv4() if lan_ip is None else (lan_ip or "").strip()
        if not ip:
            return ""
    if ":" in ip and not ip.startswith("["):
        ip = "[%s]" % ip
    return "%s://%s:%d" % (proto, ip, int(port))


def write_json_atomic(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp",
                               dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---------- 版本标识 ----------

BUILD_INFO_NAME = "desktop-build.json"


def build_info_candidates(layout) -> list:
    """构建标记 ``desktop-build.json`` 的查找位置。

    frozen：``_MEIPASS/desktop-build.json``（desktop/tools/build_backend.py 打进
    ``_internal``）；开发运行：``desktop/build/desktop-build.json``（同一个构建
    脚本顺手写一份，省得每次本地起后端都走 git）。
    """
    paths = []
    runtime_root = getattr(layout, "runtime_root", "") or ""
    if runtime_root:
        paths.append(os.path.join(runtime_root, BUILD_INFO_NAME))
    if not is_frozen():
        repo_dir = os.path.dirname(os.path.dirname(_abspath(__file__)))
        paths.append(os.path.join(repo_dir, "build", BUILD_INFO_NAME))
    return paths


def read_build_info(layout, candidates=None) -> dict:
    """读取构建期写入的上游版本标记；缺失/损坏时返回空字典。"""
    for path in (candidates if candidates is not None else
                 build_info_candidates(layout)):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def apply_version(layout, version_module=None) -> str:
    """在 import webserver.main 之前覆盖 ``webserver.version.VERSION``。

    上游发布构建靠 Dockerfile 的 ``ARG GIT_VERSION`` 重写 version.py；桌面端
    不走 Dockerfile，源码里的 ``v0.0.1`` 会原样出现在页脚，还会触发上游的
    Tornado autoreload / DEBUG 日志分支。这里用构建标记里的 mybooks 版本
    （即服务器版会显示的 v4.8.1）覆盖，保持页面完全一致。
    """
    if version_module is None:
        import webserver.version as version_module  # noqa: PLC0415

    info = read_build_info(layout)
    version = str(info.get("mybooks_version") or "").strip()
    if version:
        version_module.VERSION = version
        return version
    return version_module.VERSION


# ---------- 子进程环境 ----------

def apply_env(layout: Layout, environ=None) -> dict:
    environ = os.environ if environ is None else environ
    calibre_config = os.path.join(layout.data_dir, "calibre-config")
    calibre_cache = os.path.join(layout.data_dir, "calibre-cache")
    environ["SHIM_CALIBRE_BIN"] = layout.calibre_dir
    environ["SHIM_CALIBRE_CONFIG_DIR"] = calibre_config
    environ["SHIM_CALIBRE_CACHE_DIR"] = calibre_cache
    environ["CALIBRE_CONFIG_DIRECTORY"] = calibre_config
    environ["CALIBRE_CACHE_DIRECTORY"] = calibre_cache
    environ["PYTHONUTF8"] = "1"
    environ["PYTHONIOENCODING"] = "utf-8"
    environ["MYBOOKS_DESKTOP"] = "1"
    if layout.tool_python:
        # 可选宿主能力：外置工具需要独立 Python（pip/worker）时使用；不加入 PATH。
        environ["MYBOOKS_TOOL_PYTHON"] = layout.tool_python
    else:
        # 清理外部残留/空白值，避免工具读到不可用的解释器路径。
        environ.pop("MYBOOKS_TOOL_PYTHON", None)
    path_parts = [layout.calibre_dir]
    if layout.ffmpeg_dir:
        path_parts.append(layout.ffmpeg_dir)
    old_path = environ.get("PATH", "")
    if old_path:
        path_parts.append(old_path)
    environ["PATH"] = os.pathsep.join(path_parts)
    return environ


_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_child_job_handle = None


def install_child_process_job(log=logging) -> bool:
    """Windows：把后端进程放进 KILL_ON_JOB_CLOSE 的 Job，退出/崩溃时随带结束全部子进程。

    外置工具会经 tool-python 启动 worker / pip / ffmpeg 子进程，桌面后端优雅退出时
    Python 进程的退出不会终止它们（会占 CPU、锁住安装目录文件）。Job 由内核在进程退出
    时关闭并终止成员进程。失败只告警、不阻断启动；非 Windows 返回 False。
    """
    global _child_job_handle
    if os.name != "nt":
        return False
    if _child_job_handle is not None:
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW 失败")
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
                job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(job)
            raise OSError(err, "SetInformationJobObject 失败")
        if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(job)
            raise OSError(err, "AssignProcessToJobObject 失败")
        _child_job_handle = job
        return True
    except Exception as exc:  # noqa: BLE001 - Job 安装失败不能阻断桌面启动
        log.warning("[desktop] 安装子进程 Job 失败（退出时可能残留子进程）：%s", exc)
        return False


def calibre_tool(layout: Layout, name: str) -> str:
    base = name[:-4] if name.lower().endswith(".exe") else name
    for candidate in (base + ".exe", base):
        path = os.path.join(layout.calibre_dir, candidate)
        if os.path.isfile(path):
            return path
    return os.path.join(layout.calibre_dir, base + (".exe" if os.name == "nt" else ""))


def ensure_release_assets(layout, log=logging) -> list:
    """开发运行时把 release_notes/thanks_to 补进前端 static 目录。

    安装包由 desktop/tools/build_backend.py 复制（对齐 Dockerfile:102）；源码直跑
    没有打包步骤，开发预览里点页脚版本号会因为没有文件而看不到更新公告。只写
    前端构建产物 ``<repo>/app/dist``，不往 webserver/resources 里落未跟踪文件。
    """
    if is_frozen() or not getattr(layout, "runtime_root", ""):
        return []
    app_dist = os.path.join(layout.runtime_root, "app", "dist")
    if os.path.normcase(_abspath(getattr(layout, "html_dir", ""))) != \
            os.path.normcase(_abspath(app_dist)):
        return []
    # 只写真正构建过的前端目录：不能凭空创建 app/dist，否则会被当成前端候选项
    if not os.path.isfile(os.path.join(app_dist, "index.html")):
        return []
    target_dir = os.path.join(app_dist, "static")
    copied = []
    for name in ("release_notes.txt", "thanks_to.txt"):
        src = os.path.join(layout.runtime_root, name)
        if not os.path.isfile(src):
            continue
        try:
            os.makedirs(target_dir, exist_ok=True)
            shutil.copy2(src, os.path.join(target_dir, name))
            copied.append(name)
        except OSError as exc:
            log.warning("复制 %s 到前端 static 失败：%s", name, exc)
    return copied


def restore_site_icon(html_dir: str, site_icon: str, data_dir: str = "") -> bool:
    """按站点设置重建 ``logo/favicon.ico``。

    安装包升级会覆盖 ``_internal/app/dist``（含 logo/favicon.ico），而服务器版
    的 logo/ 在数据卷里不受镜像升级影响。桌面端启动时按持久化的 site_icon
    重新生成，避免用户选过的站点图标在升级后回到默认。

    ``data_dir`` 用于旧版 WSL2 迁移：服务器版的站点图标在 ``data/logo``，
    桌面端从 ``app/dist/logo`` 提供，优先从数据目录找源文件。
    """
    site_icon = (site_icon or "").strip()
    if not site_icon or site_icon == "favicon_0":
        return False
    logo_dir = os.path.join(html_dir, "logo")
    target = os.path.join(logo_dir, "favicon.ico")
    sources = []
    if data_dir:
        sources.append(os.path.join(data_dir, "logo"))
    sources.append(logo_dir)
    for base in sources:
        for ext in (".ico", ".png"):
            src = os.path.join(base, site_icon + ext)
            if not os.path.isfile(src):
                continue
            try:
                if ext == ".png":
                    from PIL import Image
                    Image.open(src).save(target, format="ICO", sizes=[(64, 64)])
                else:
                    shutil.copy2(src, target)
                return True
            except Exception:
                # 当前来源损坏/无法转换时继续尝试下一个扩展名/目录
                continue
    return False


def restore_user_avatars(layout, log=logging) -> int:
    """把数据目录里的用户头像补进前端静态目录。

    旧版 WSL2 的用户头像属于服务器版 ``static_path/avatar``（迁移脚本复制到
    ``data/avatar``）；桌面端从 ``app/dist/avatar`` 提供，安装包 payload 里只有
    默认头像。启动时只补目标缺失的文件，不覆盖运行期新上传的头像。
    """
    src_dir = os.path.join(layout.data_dir, "avatar")
    dst_dir = os.path.join(layout.html_dir, "avatar")
    if not os.path.isdir(src_dir) or not os.path.isdir(dst_dir):
        return 0
    try:
        names = os.listdir(src_dir)
    except OSError:
        return 0
    copied = 0
    for name in names:
        src = os.path.join(src_dir, name)
        dst = os.path.join(dst_dir, name)
        if not os.path.isfile(src) or os.path.exists(dst):
            continue
        try:
            shutil.copy2(src, dst)
            copied += 1
        except OSError as exc:
            log.warning("恢复用户头像失败 %s：%s", name, exc)
    return copied


def install_calibre_fonts(layout: Layout, log=logging) -> int:
    """把随包字体复制到 calibre 配置目录的 fonts/。

    上游 AZW3 转换固定 ``--embed-font-family Lato``；calibre 的
    ``font_scanner`` 会扫描 ``<CALIBRE_CONFIG_DIRECTORY>/fonts``
    （calibre 7.6 scanner.py:204），因此桌面端不需要改系统字体目录。
    文件大小相同视为已安装，失败只告警，不阻断后端启动。
    """
    source = layout.fonts_dir
    if not source or not os.path.isdir(source):
        return 0
    target = os.path.join(layout.data_dir, "calibre-config", "fonts")
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as exc:
        log.warning("创建字体目录失败 %s: %s", target, exc)
        return 0
    try:
        names = sorted(os.listdir(source))
    except OSError as exc:
        log.warning("读取随包字体目录失败 %s: %s", source, exc)
        return 0
    copied = 0
    for name in names:
        lower = name.lower()
        if not (lower.endswith(".ttf") or lower.endswith(".otf")
                or lower == "ofl.txt"):
            continue
        src = os.path.join(source, name)
        dst = os.path.join(target, name)
        if not os.path.isfile(src):
            continue
        try:
            if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src):
                continue
            fd, tmp = tempfile.mkstemp(prefix=".font-", suffix=".tmp", dir=target)
            os.close(fd)
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, dst)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            copied += 1
        except OSError as exc:
            log.warning("安装字体失败 %s -> %s: %s", src, dst, exc)
    if copied:
        log.info("已安装 %d 个随包字体到 %s", copied, target)
    return copied


def disable_tornado_autoreload() -> None:
    """关闭 Tornado 的 autoreload（桌面端必须）。

    上游 ``make_app`` 里 ``autoreload`` 被写成 ``VERSION == "v0.0.1"``；安装包
    已由 :func:`apply_version` 注入 v4.8.1，但源码直跑（没有构建标记）仍可能
    落在这个值上，于是 Tornado 会监听所有已导入模块。保存设置会重写
    settings/auto.py，触发 re-exec ``sys.executable + sys.argv``——frozen 后是
    ``mybooks-backend.exe`` 加上一组上游 tornado 参数，argparse 直接报未识别参数，
    进程退出、壳再做一次健康重启。这里把 autoreload.start 变成 no-op；少量确实
    需要重启的设置仍由 SettingSaver.restart_async 走受控 IOLoop.stop（见下）。
    """
    try:
        import tornado.autoreload as autoreload

        if getattr(autoreload.start, "_mybooks_desktop_noop", False):
            return

        def _noop(*args, **kwargs):
            return None

        _noop._mybooks_desktop_noop = True
        autoreload.start = _noop
    except Exception:
        pass


# web 路由前缀（不是 Nuxt 页面）：SpaStaticHandler 不能把它们的
# 未命中路径回退成 index.html；同理 Tauri 壳也不能用前端 router 处理。
SPA_FALLBACK_EXCLUDE = (
    "api", "get", "read", "reader", "readerx", "opds", "webdav",
    "podcast", "auth",
    # 静态资源前缀：缺失时应该 404，不能回退成 SPA HTML
    "static", "avatar", "logo", "_nuxt", "fonts", "assets", "images",
    "locales", "vendor",
)

# 启动期这些路径应继续返回 503（OPDS/WebDAV 客户端会按 Retry-After 重试），
# 不能像静态资源缺失一样返回 404。
SPA_BACKEND_PREFIXES = frozenset({
    "api", "get", "read", "reader", "readerx", "opds", "webdav",
    "podcast", "auth",
})


# 静态文件后缀白名单：只拒绝这些，不能按“带点”一律拒绝——分类页
# `/series/Vol.1`、`/tag/C++ Primer 5.1` 都是合法 SPA 路径，书系名常带点。
SPA_STATIC_SUFFIXES = frozenset({
    ".js", ".mjs", ".css", ".map", ".json", ".txt", ".xml", ".wasm",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".pdf", ".epub", ".mobi", ".azw3", ".zip", ".7z", ".rar",
})


def spa_fallback_allowed(path: str) -> bool:
    """等价 nginx 的 `try_files $uri /index.html`：页面路径 404 时回退。"""
    clean = (path or "").strip("/")
    if not clean:
        return False
    last = clean.rsplit("/", 1)[-1]
    if os.path.splitext(last)[1].lower() in SPA_STATIC_SUFFIXES:
        return False
    return clean.split("/", 1)[0].lower() not in SPA_FALLBACK_EXCLUDE


def install_startup_spa(layout: Layout) -> bool:
    """让启动状态服务器直接提供 Nuxt SPA，复用上游真正的 starting.vue。

    上游启动期只返回一段 503 文本页；把状态服务器的 catch-all 改成
    ``app/dist`` 静态服务后，浏览器在未就绪时就能加载 SPA。``/api/*`` 仍由
    状态服务器返回 ``server_starting``，前端 ``mybooks.js`` 会把页面带到
    ``/starting``；``starting.vue`` 轮询 ``/api/startup/status``，就绪后跳回。
    没有构建产物（如开发时只有 webserver/resources）则保持原 503 页。
    """
    spa_dir = layout.html_dir
    if (not spa_dir
            or not os.path.isdir(os.path.join(spa_dir, "_nuxt"))
            or not os.path.isfile(os.path.join(spa_dir, "index.html"))):
        return False
    try:
        from webserver import startup_status
    except Exception:
        return False
    startup_status._mybooks_spa_dir = spa_dir
    handler_cls = startup_status._StartingPageHandler
    if getattr(handler_cls, "_mybooks_spa", False):
        return True

    import mimetypes
    import urllib.parse

    # 不用裸 mimetypes：Windows 注册表可能把 .js/.mjs 映射成 text/plain。
    try:
        from myreader_static_server import STATIC_MIME_OVERRIDES
    except Exception:
        STATIC_MIME_OVERRIDES = {}

    fallback = handler_cls._reply

    def _get(self, *args, **kwargs):
        root_dir = getattr(startup_status, "_mybooks_spa_dir", "") or spa_dir
        index = os.path.join(root_dir, "index.html")
        rel = urllib.parse.unquote(self.request.path or "/").lstrip("/")
        # 根路径直接进 starting，避免先渲染首页再被前端插件重定向。
        if rel == "":
            if os.path.isfile(index):
                self.redirect("/starting?next=%2F", permanent=False)
            else:
                fallback(self)
            return
        root = os.path.realpath(root_dir)
        target = os.path.realpath(os.path.join(root, rel.replace("/", os.sep)))
        try:
            inside = os.path.normcase(os.path.commonpath([root, target])) == \
                os.path.normcase(root)
        except ValueError:
            inside = False
        if not inside:
            self.set_status(404)
            self.write(b"Not Found")
            return
        normalized_rel = os.path.relpath(target, root).replace(os.sep, "/")
        if os.path.isfile(target):
            ext = os.path.splitext(target)[1].lower()
            ctype = (STATIC_MIME_OVERRIDES.get(ext)
                     or mimetypes.guess_type(target)[0]
                     or "application/octet-stream")
            self.set_status(200)
            self.set_header("Content-Type", ctype)
            self.set_header("Content-Length", str(os.path.getsize(target)))
            if normalized_rel.startswith("_nuxt/"):
                self.set_header("Cache-Control", "public, max-age=31536000, immutable")
            else:
                self.set_header("Cache-Control", "no-cache")
            with open(target, "rb") as fh:
                self.write(fh.read())
            return
        if normalized_rel.split("/", 1)[0].lower() in SPA_BACKEND_PREFIXES:
            fallback(self)
            return
        if not spa_fallback_allowed(normalized_rel) or not os.path.isfile(index):
            self.set_status(404)
            self.write(b"Not Found")
            return
        self.set_status(200)
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-cache")
        with open(index, "rb") as fh:
            self.write(fh.read())

    handler_cls.get = _get
    handler_cls._mybooks_spa = True
    return True


def patch_cover_font(image_generator, font_path: str) -> bool:
    """让 generate_cover 默认使用随包字体。

    上游 ``generate_cover(..., font_path=DEFAULT_FONT_PATH)`` 的默认值在 def
    时已绑定为 Docker 路径，运行期改模块常量不生效：字体文件找不到会退化成
    ``ImageFont.load_default()``（约 10px 位图字体），封面标题因此很小。
    这里替换类方法本身，显式传 font_path 的调用方仍以自己为准。
    """
    if not font_path or not os.path.isfile(font_path):
        return False
    cls = image_generator.ImageGenerator
    if getattr(cls, "_mybooks_cover_font", False):
        return True
    original = cls.generate_cover.__func__

    def generate_cover(cls_, title, author, *args, **kwargs):
        kwargs.setdefault("font_path", font_path)
        return original(cls_, title, author, *args, **kwargs)

    cls.generate_cover = classmethod(generate_cover)
    cls._mybooks_cover_font = True
    image_generator.DEFAULT_FONT_PATH = font_path
    return True


def patch_upstream_paths(layout: Layout, reader_port: int = None,
                         reader_server=None, tls_manager=None) -> None:
    """把上游写死在 Docker 布局（/data/...）上的模块常量改到桌面数据目录。

    这些常量不是 CONF 项（上游没有提供配置键），只能在 import webserver 之后、
    make_app() 之前改模块属性。调用方保证模块已可导入。
    """
    resources = os.path.join(layout.data_dir, "resources")
    upload = os.path.join(layout.data_dir, "upload")
    try:
        from webserver.services import resource_service
        resource_service.RESOURCES_DIR = resources
        resource_service.FRIENDS_FAVICON_DIR = os.path.join(resources, "friends")
        resource_service.AUTHOR_AVATAR_DIR = os.path.join(resources, "author_avatar")
    except Exception:
        pass
    try:
        from webserver.base import cover_background
        cover_background.COVER_BACKGROUND_DIR = os.path.join(
            resources, "cover_backgrounds")
    except Exception:
        pass
    try:
        from webserver.base.trash_manager import TrashManager
        TrashManager.UPLOAD_TRASH_PATH = upload
    except Exception:
        pass
    try:
        from webserver.handlers import admin as admin_handler
        admin_handler.LOG_PATH = os.path.join(layout.log_dir, "mybooks.log")
    except Exception:
        pass
    try:
        from webserver import constants
        constants.PROFILE_LOG_PATH = os.path.join(layout.log_dir, "profiling.log")
    except Exception:
        pass
    try:
        from webserver.toolbox.base_tool import BaseTool
        BaseTool.TOOL_DATA_ROOT = os.path.join(layout.data_dir, "toolbox")
    except Exception:
        pass
    try:
        from webserver.handlers import scan
        # 桌面端是单用户本机服务：允许浏览用户主目录（下载/文档里的书）
        scan.SERVER_BROWSE_ROOT = os.path.expanduser("~")
    except Exception:
        pass
    try:
        # main.py 在 import 时把常量复制进了自己的命名空间
        import webserver.main as webmain
        webmain.CUSTOM_COVER_IMAGE = os.path.join(
            layout.data_dir, "logo", "default_cover.jpg")
        from webserver.base import image_generator
        font = os.path.join(layout.html_dir, "static", "epubreader",
                            "assets", "font", "HuiwenZhengKai.ttf")
        patch_cover_font(image_generator, font)
    except Exception:
        pass
    # 仅 Windows：安装包升级会覆盖 payload 里的 logo/favicon.ico。macOS 的 .app
    # 是 ad-hoc 签名（改 bundle 会破坏签名），Linux 的 payload 属 root，都不能写。
    if os.name == "nt":
        try:
            from webserver import loader as _loader
            restore_site_icon(
                layout.html_dir, _loader.get_settings().get("site_icon", ""),
                layout.data_dir)
        except Exception:
            logging.warning("恢复站点图标失败", exc_info=True)
        try:
            # 旧版 WSL2 迁移过来的头像在 data/avatar，桌面版从 app/dist/avatar 提供
            restore_user_avatars(layout, log=logging)
        except Exception:
            logging.warning("恢复用户头像失败", exc_info=True)

    # MyReader 静态层经 /api/book/<id>/filepath 服务端到服务端取物理路径读流；
    # 上游白名单只有 epub/pdf/fb2，桌面端补 cbz（漫画包）。
    try:
        from webserver.handlers import book as book_handler
        formats = tuple(book_handler.BookFilePath.STREAMABLE_FORMATS)
        if "cbz" not in formats:
            book_handler.BookFilePath.STREAMABLE_FORMATS = formats + ("cbz",)
    except Exception:
        logging.warning("BookFilePath.STREAMABLE_FORMATS 补 cbz 失败", exc_info=True)

    # 上游 Docker 用 nginx `try_files $uri /index.html` 做 history fallback；
    # 桌面端直接挂 tornado StaticFileHandler，刷新/直达 /book/1 会 404，
    # Tauri 壳的全页导航（target=_blank 兜底）也会踩。这里补同样的回退。
    # /readerx/* 不参与 fallback：它属于 MyReader 静态服务器，按端口 302。
    try:
        from webserver.handlers import static_files as static_handler

        handler_cls = static_handler.SpaStaticHandler
        if not getattr(handler_cls, "_mybooks_spa_fallback", False):
            _orig_static_get = handler_cls.get

            async def _spa_get(self, path, include_body=True):
                try:
                    return await _orig_static_get(self, path, include_body)
                except Exception as exc:
                    if (getattr(exc, "status_code", None) != 404
                            or not spa_fallback_allowed(path)):
                        raise
                    return await _orig_static_get(self, "index.html", include_body)

            handler_cls.get = _spa_get
            handler_cls._mybooks_spa_fallback = True

        if reader_port and not getattr(handler_cls, "_mybooks_readerx", False):
            _readerx_prev = handler_cls.get

            async def _spa_get_readerx(self, path, include_body=True):
                # /readerx/open?... 是 MyBooks 生成的 MyReader 入口。静态服务器
                # 可能与 MyBooks 不同端口，且用户可能经 LAN IP（请求 Host）访问，
                # 因此用请求 Host 的主机名、只替换端口。
                if path == "readerx" or path.startswith("readerx/"):
                    import urllib.parse
                    parts = urllib.parse.urlsplit("//" + self.request.host)
                    host = parts.hostname or "127.0.0.1"
                    if ":" in host and not host.startswith("["):
                        host = "[%s]" % host
                    proto = (self.request.headers.get("X-Forwarded-Proto")
                             or self.request.protocol)
                    proto = proto.split(",")[0].strip().lower()
                    if proto not in ("http", "https"):
                        proto = "http"
                    target = "%s://%s:%d/%s" % (
                        proto, host, int(reader_port), path)
                    if self.request.query:
                        target += "?" + self.request.query
                    self.redirect(target, permanent=False)
                    return
                return await _readerx_prev(self, path, include_body)

            handler_cls.get = _spa_get_readerx
            handler_cls._mybooks_readerx = True
    except Exception:
        logging.warning("SPA history fallback 补丁安装失败", exc_info=True)

    # 启动期状态服务直接提供 app/dist，复用真正的 starting.vue（见函数注释）。
    try:
        install_startup_spa(layout)
    except Exception:
        logging.warning("启动页 SPA 补丁安装失败", exc_info=True)

    # 有声书：frozen worker 启动方式 + 仅 TXT 的书自动转 EPUB 再朗读。
    try:
        from desktop_audio import install_txt_to_epub_patch, install_worker_command_patch

        install_worker_command_patch()
        install_txt_to_epub_patch(layout)
    except Exception:
        logging.warning("有声书桌面补丁安装失败", exc_info=True)

    # SSL 设置页：桌面端没有 nginx，保存后直接热加载 TLS context。
    if tls_manager is not None:
        try:
            from desktop_tls import patch_ssl_settings_handler

            patch_ssl_settings_handler(tls_manager)
        except Exception:
            logging.warning("SSL 设置页补丁安装失败", exc_info=True)

    # 上游 SettingSaver.restart_async 在少数“必须重启”的设置（cookie_secret /
    # MAX_UPLOAD_SIZE / BOOK_NAMES_FORMAT 等）变更后直接 os._exit(0)，依赖
    # supervisor 拉起；桌面端没有 supervisor，而且 os._exit 不跑 atexit
    # （calibre-server 可能成孤儿）。改成让 IOLoop 正常退出，由壳的健康检查
    # 拉起新 backend，atexit 负责停 calibre-server / 删 backend.json。
    try:
        from webserver.base import setting_saver
        from tornado.ioloop import IOLoop
        import threading
        import time

        try:
            main_loop = IOLoop.current()
        except Exception:
            main_loop = None
            logging.warning("无法获取桌面端主 IOLoop，重启将不可用", exc_info=True)

        if not getattr(setting_saver.SettingsSaver.restart_async,
                       "_mybooks_desktop", False):
            def _desktop_restart_async(self):
                loop = main_loop
                if loop is None:
                    try:
                        loop = IOLoop.current()
                    except Exception:
                        logging.error("桌面端重启失败：没有可用 IOLoop", exc_info=True)
                        return

                def _delayed():
                    time.sleep(0.3)
                    try:
                        loop.add_callback(loop.stop)
                    except Exception:
                        logging.error("桌面端重启失败：IOLoop.stop 投递失败",
                                      exc_info=True)

                threading.Thread(target=_delayed,
                                 name="mybooks-desktop-restart",
                                 daemon=True).start()

            _desktop_restart_async._mybooks_desktop = True
            setting_saver.SettingsSaver.restart_async = _desktop_restart_async
    except Exception:
        logging.warning("桌面端重启补丁安装失败", exc_info=True)

    # 首页「新书/推荐」快照默认 TTL 300s，且刷新是后台异步的：新导入的书最多
    # 要等 5 分钟、再刷一次首页才出现（上游行为，Docker 同样）。桌面端在首页
    # 请求时检测 metadata.db 变化，同步重建一次推荐特征索引，保证导入后第一次
    # 打开首页就能看到新书。
    try:
        from webserver.handlers import book as book_handler

        _orig_home_get = book_handler.IndexHome.get
        _seen = {"lm": None}

        async def _home_get(self, *args, **kwargs):
            try:
                lm = self.calibre_db_cache.last_modified()
                if _seen["lm"] is not None and lm != _seen["lm"]:
                    service = self.settings.get("recommend")
                    if service is not None:
                        service.invalidate_features()
                        service.index.refresh(force=True)
                _seen["lm"] = lm
            except Exception:
                pass
            return await _orig_home_get(self, *args, **kwargs)

        book_handler.IndexHome.get = _home_get
    except Exception:
        pass


def _library_ready(library_dir: str) -> bool:
    db = os.path.join(library_dir, "metadata.db")
    if not os.path.isfile(db) or os.path.getsize(db) <= 0:
        return False
    import sqlite3
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True,
                              timeout=2)
        try:
            row = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='books'"
            ).fetchone()
            return bool(row)
        finally:
            con.close()
    except sqlite3.Error:
        return False


def ensure_library(layout: Layout, timeout: int = 120, log=None) -> bool:
    """首次运行初始化空书库。

    calibredb 对不存在的 --with-library 会自动建库，但 **建库后进程可能卡在
    close()**（MaintainPageCounts 死等，写入已成功）。所以不依赖进程退出：
    轮询 metadata.db 出现且 books 表可读即视为成功，然后收掉进程。
    """
    if _library_ready(layout.library_dir):
        return False
    os.makedirs(layout.library_dir, exist_ok=True)
    calibredb = calibre_tool(layout, "calibredb")
    if not os.path.isfile(calibredb):
        raise BootstrapError("找不到 calibredb：%s" % calibredb)
    env = dict(os.environ)
    apply_env(layout, env)
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    proc = subprocess.Popen(
        [calibredb, "--with-library", layout.library_dir, "list"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, env=env, **kwargs)
    import time
    deadline = time.time() + timeout
    ready = False
    while time.time() < deadline:
        if _library_ready(layout.library_dir):
            ready = True
            break
        if proc.poll() is not None:
            ready = _library_ready(layout.library_dir)
            break
        time.sleep(0.5)
    output = b""
    try:
        proc.terminate()
        output, _ = proc.communicate(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            output, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    if not ready:
        raise BootstrapError(
            "初始化书库失败（calibredb exit=%s）：%s" % (
                proc.returncode,
                (output or b"").decode("utf-8", "replace")[-800:]))
    if log:
        log("初始化空书库：%s" % layout.library_dir)
    return True
