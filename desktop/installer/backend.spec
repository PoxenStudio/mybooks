# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir 打包配置：mybooks-desktop 后端。

调用方式（不要直接 pyinstaller 本文件，用 tools/build_backend.py）：
  MYBOOKS_CLONE=<mybooks 克隆> MYBOOKS_APP_DIST=<app/dist> \
  MYBOOKS_SYSTEM_PLUGINS=<plugins dist> \
  pyinstaller installer/backend.spec --noconfirm --clean \
      --distpath dist --workpath build/pyinstaller

产物：dist/mybooks-backend/mybooks-backend.exe + _internal/
  _internal/shim/             shim calibre 包（path-calibre）
  _internal/webserver/...     mybooks 代码 + i18n/resources 数据
  _internal/app/dist/         前端静态文件（缺省回退 webserver/resources）
  _internal/system-plugins/   cbz/djvu/uvz calibre 插件 zip
"""
import importlib.util
import os
import sys

from PyInstaller.utils.hooks import (collect_data_files, collect_dynamic_libs,
                                     collect_submodules)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))  # desktop/
_DEFAULT_CLONE = os.path.dirname(ROOT)
if not os.path.isdir(os.path.join(_DEFAULT_CLONE, "webserver")):
    _DEFAULT_CLONE = os.path.join(
        os.path.dirname(ROOT), "mybooks源码", "mybooks-latest")
CLONE = os.environ.get("MYBOOKS_CLONE") or _DEFAULT_CLONE
SHIM = os.path.join(ROOT, "shim")
FONT_DIR = os.path.join(ROOT, "backend", "fonts")
APP_DIST = os.environ.get("MYBOOKS_APP_DIST", "")
SYSTEM_PLUGINS = os.environ.get("MYBOOKS_SYSTEM_PLUGINS", "")
MYREADER_STATIC = os.environ.get("MYBOOKS_MYREADER_STATIC", "")

# collect_data_files/collect_submodules 需要包可导入（Analysis 的 pathex 此时还未生效）
if CLONE not in sys.path:
    sys.path.insert(0, CLONE)

SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".pytest_cache"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".map")


def add_tree(datas, src, dest):
    if not src or not os.path.isdir(src):
        return
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name == ".git" or name.endswith(SKIP_SUFFIXES):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, src)
            datas.append((full, os.path.join(dest, os.path.dirname(rel))))


def module_available(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


datas = []
add_tree(datas, SHIM, "shim")
# Lato：上游 AZW3 转换固定 --embed-font-family Lato；后端启动时复制到
# <data>/calibre-config/fonts（calibre 字体扫描器会读该目录）。
add_tree(datas, FONT_DIR, "fonts")
add_tree(datas, APP_DIST, "app/dist")
add_tree(datas, SYSTEM_PLUGINS, "system-plugins")
# MyReader 静态导出（readerx/open.html + _next/static）；缺省不打包，
# tools/build_backend.py 会强制要求发布构建传入 --myreader-static。
add_tree(datas, MYREADER_STATIC, "myreader-static")

# EPUB→有声书：上游以 git submodule 存放（MIT），worker 子进程用 runpy 从
# 源码目录加载 audiobook_generator，所以 .py 也必须作为数据文件随包。
EPUB_TO_AUDIO = os.path.join(CLONE, "webserver", "epub_to_audio")
if not os.path.isfile(os.path.join(EPUB_TO_AUDIO, "main.py")):
    raise SystemExit(
        "webserver/epub_to_audio 子模块未初始化："
        "git submodule update --init webserver/epub_to_audio")
epub_datas = []
add_tree(epub_datas, EPUB_TO_AUDIO, "webserver/epub_to_audio")

webserver_datas = collect_data_files("webserver")
if not webserver_datas:
    raise SystemExit("collect_data_files('webserver') 为空：CLONE=%r 不对？" % CLONE)
# collect_data_files 已收过 epub_to_audio 的非 .py 文件；去掉重复目标。
webserver_datas = [
    (src, dest) for src, dest in webserver_datas
    if not (dest or "").replace("\\", "/").startswith("webserver/epub_to_audio")
]
datas += webserver_datas
datas += epub_datas

# Edge TTS 由 third-party/edge-tts 子模块安装（GPL-3.0，独立包）；缺依赖时
# 直接失败，避免发布出“朗读按钮 500”的安装包。
if not module_available("edge_tts"):
    raise SystemExit(
        "edge_tts 未安装：pip install <mybooks>/third-party/edge-tts")
edge_datas = collect_data_files("edge_tts")
datas += edge_datas
for pkg in ("sentencex", "ebooklib", "mutagen"):
    if module_available(pkg):
        datas += collect_data_files(pkg)

# 外置工具箱 epub_translator 运行时才 import；包内 Jinja 模板也要随包。
for pkg in ("epub_translator", "mathml2latex", "resource_segmentation"):
    if module_available(pkg):
        datas += collect_data_files(pkg)

hiddenimports = [
    name for name in collect_submodules("webserver")
    if not name.startswith("webserver.test")
]
hiddenimports += collect_submodules("social_core.backends")
hiddenimports += collect_submodules("edge_tts")
# 外置工具箱 md_to_epub 会在运行时 import；webserver 自身不 import，
# PyInstaller 静态分析收不到（frozen 后报 deps.missing: mdit-py-plugins）。
hiddenimports += collect_submodules("mdit_py_plugins")
# 外置工具箱 epub_translator（EPUB 翻译）的运行时依赖，webserver 不 import。
for pkg in ("epub_translator", "mathml2latex", "resource_segmentation"):
    if module_available(pkg):
        hiddenimports += collect_submodules(pkg)
hiddenimports += [
    "social_tornado",
    "sqlalchemy.dialects.sqlite",
    "sqlalchemy.dialects.mysql",
    # 桌面端自有模块（部分只在函数内 import，显式列出更稳）
    "desktop_env",
    "desktop_tls",
    "desktop_audio",
    "myreader_static_server",
    # watchdog 运行时按平台动态选 observer
    "watchdog.observers.read_directory_changes",
    "watchdog.observers.polling",
    "watchdog.observers.inotify",
    # mybooks 依赖里的可选/动态导入
    "djvu_rs",
    "pypinyin",
    "opencc",
    "mcp",
    "jieba",
    # 桌面端 HTTPS 自签证书（desktop_tls 内延迟 import）。
    "cryptography",
    "cryptography.x509",
    "cryptography.hazmat.primitives.asymmetric.rsa",
    "psutil",
    # epub_to_audiobook 在 runpy 里加载，PyInstaller 静态分析看不到这些导入。
    "pydub",
    "pydub.utils",
    "ebooklib",
    "mutagen",
    "sentencex",
    "bs4",
    "requests",
]
if module_available("audioop"):
    hiddenimports.append("audioop")

# calibre 必须来自 _internal/shim（运行时 sys.path 优先），不能把 pip 里同名的
# inotify_simple 打进包（Windows 上 import 会失败且会遮住 shim 实现）。
# webserver/test 里有 torch/vllm 探测脚本，绝不能进发布包。
excludes = [
    "calibre", "inotify_simple", "pwd", "tkinter", "PyQt5", "PySide2",
    "webserver.test", "torch", "torchvision", "torchaudio",
    "sentence_transformers", "accelerate", "transformers", "vllm",
    "pandas", "scipy", "sklearn", "matplotlib", "numba",
]

# pyzbar 的 libzbar-64.dll / libiconv.dll 在 wheel 包目录里，ctypes 运行时按
# 包相对路径加载；PyInstaller 不会自动收（hook 只认系统 DLL），必须显式收集。
binaries = collect_dynamic_libs("pyzbar")

a = Analysis(
    [os.path.join(ROOT, "backend", "mybooks_backend.py")],
    pathex=[CLONE, os.path.join(ROOT, "backend")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mybooks-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="mybooks-backend",
)
