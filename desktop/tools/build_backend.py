# -*- coding: utf-8 -*-
"""构建 mybooks-desktop 后端（PyInstaller onedir）。

用法（Windows venv）：
  python tools/build_backend.py --mybooks <mybooks 克隆> [--app-dist <app/dist>]

步骤：
  1. 用 mybooks 克隆里的 calibre/plugins/build.py 生成 cbz/djvu/uvz 插件 zip
     （Phase 3 review P1 #9：桌面安装包必须自带 system-plugins）
  2. 调 PyInstaller 执行 installer/backend.spec
  3. 校验产物形状（exe / _internal/shim/calibre / webserver / system-plugins）
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys


HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BACKEND_EXE = "mybooks-backend.exe" if os.name == "nt" else "mybooks-backend"


def _default_clone() -> str:
    # monorepo: desktop/tools -> repo root
    return os.path.dirname(REPO)


def _run(cmd, **kwargs):
    print("[build]", " ".join(str(x) for x in cmd))
    return subprocess.run(cmd, check=True, **kwargs)


def resolve_version(clone: str, explicit: str = "") -> str:
    version = (explicit or os.environ.get("MYBOOKS_VERSION") or "").strip()
    if version:
        return version
    try:
        proc = subprocess.run(["git", "-C", clone, "branch", "--show-current"],
                              capture_output=True, text=True, check=False)
    except OSError:
        return ""
    return proc.stdout.strip()


def write_version(clone: str, version: str) -> bytes:
    path = os.path.join(clone, "webserver", "version.py")
    with open(path, "rb") as fh:
        original = fh.read()
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("VERSION = %r\n" % version)
    return original


def restore_version(clone: str, original: bytes) -> None:
    with open(os.path.join(clone, "webserver", "version.py"), "wb") as fh:
        fh.write(original)


def build_calibre_plugins(clone: str, out_dir: str) -> str:
    builder = os.path.join(clone, "calibre", "plugins", "build.py")
    if not os.path.isfile(builder):
        raise SystemExit("找不到 calibre 插件构建脚本：%s" % builder)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    _run([sys.executable, builder, "--out", out_dir])
    zips = [n for n in os.listdir(out_dir) if n.endswith(".zip")]
    if not zips:
        raise SystemExit("calibre 插件 zip 未生成：%s" % out_dir)
    print("[build] calibre plugins:", ", ".join(sorted(zips)))
    return out_dir


def verify(dist_root: str, require_myreader: bool = True) -> None:
    exe = os.path.join(dist_root, BACKEND_EXE)
    internal = os.path.join(dist_root, "_internal")
    checks = {
        exe: "backend exe",
        os.path.join(internal, "shim", "calibre", "__init__.py"): "shim calibre",
        os.path.join(internal, "shim", "inotify_simple.py"): "shim inotify_simple",
        os.path.join(internal, "shim", "pwd.py"): "shim pwd",
        os.path.join(internal, "fonts", "Lato-Regular.ttf"): "Lato Regular",
        os.path.join(internal, "fonts", "Lato-Bold.ttf"): "Lato Bold",
        os.path.join(internal, "fonts", "Lato-Italic.ttf"): "Lato Italic",
        os.path.join(internal, "fonts", "Lato-BoldItalic.ttf"): "Lato BoldItalic",
        # webserver 代码在 PYZ 里，磁盘上只能校验数据目录（resources/i18n）
        os.path.join(internal, "webserver", "i18n"): "webserver i18n",
        os.path.join(internal, "webserver", "resources"): "webserver resources",
        os.path.join(internal, "system-plugins"): "calibre plugin zips",
        os.path.join(internal, "webserver", "epub_to_audio", "main.py"):
            "epub_to_audiobook main.py",
        os.path.join(internal, "webserver", "epub_to_audio",
                     "audiobook_generator", "__init__.py"):
            "epub_to_audiobook generator",
    }
    if require_myreader:
        reader_root = os.path.join(internal, "myreader-static")
        checks[os.path.join(reader_root, "readerx", "open.html")] = "MyReader readerx"
        checks[os.path.join(reader_root, "reader.html")] = "MyReader reader.html"
        checks[os.path.join(reader_root, "reader.txt")] = "MyReader RSC reader.txt"
        checks[os.path.join(reader_root, "runtime-config.js")] = \
            "MyReader runtime-config"
        checks[os.path.join(reader_root, "_next", "static", "chunks")] = \
            "MyReader _next chunks"
        checks[os.path.join(reader_root, "vendor", "pdfjs", "pdf.min.mjs")] = \
            "MyReader pdfjs vendor"
        for dirpath, _dirnames, filenames in os.walk(reader_root):
            if "sw.js" in filenames or "sw.js.map" in filenames:
                raise SystemExit("MyReader 静态产物含 stale sw.js：%s" %
                                 os.path.join(dirpath, "sw.js"))
            for name in filenames:
                if name.startswith("swe-worker-"):
                    raise SystemExit("MyReader 静态产物含 stale swe-worker：%s" %
                                     os.path.join(dirpath, name))
    missing = [label for path, label in checks.items() if not os.path.exists(path)]
    if missing:
        raise SystemExit("产物缺失：%s" % ", ".join(missing))
    size_mb = sum(
        os.path.getsize(os.path.join(dp, f))
        for dp, _, fs in os.walk(dist_root) for f in fs) / (1024 * 1024)
    print("[build] OK %s（%.1f MB）" % (dist_root, size_mb))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="build mybooks desktop backend")
    parser.add_argument("--mybooks", default=os.environ.get("MYBOOKS_CLONE") or _default_clone())
    parser.add_argument("--app-dist", default=os.environ.get("MYBOOKS_APP_DIST", ""))
    parser.add_argument("--system-plugins", default="")
    parser.add_argument("--myreader-static",
                        default=os.environ.get("MYBOOKS_MYREADER_STATIC", ""),
                        help="MyReader 静态导出目录（含 readerx/open.html）；"
                             "默认 build/myreader-static")
    parser.add_argument("--allow-missing-myreader", action="store_true",
                        help="允许不带 MyReader（仅开发用；发布包必须带）")
    parser.add_argument("--version", default=os.environ.get("MYBOOKS_VERSION", ""),
                        help="页面页脚显示的应用版本（默认取 mybooks 克隆的当前分支名，"
                             "与 Docker 构建一致）")
    parser.add_argument("--dist", default=os.path.join(REPO, "dist"))
    parser.add_argument("--work", default=os.path.join(REPO, "build", "pyinstaller"))
    args = parser.parse_args(argv)
    # PyInstaller runs with cwd=desktop; resolve relative CLI paths against the
    # caller's cwd (repo root in the monorepo workflow) instead of desktop/.
    args.dist = os.path.abspath(args.dist)
    args.work = os.path.abspath(args.work)

    clone = os.path.abspath(args.mybooks)
    if not os.path.isdir(os.path.join(clone, "webserver")):
        raise SystemExit("mybooks 克隆无效：%s" % clone)
    app_dist = os.path.abspath(args.app_dist) if args.app_dist else ""
    if app_dist and not os.path.isdir(app_dist):
        raise SystemExit("app dist 不存在：%s" % app_dist)
    if not app_dist:
        candidate = os.path.join(clone, "app", "dist")
        if os.path.isfile(os.path.join(candidate, "index.html")):
            app_dist = candidate
        else:
            print("[build] 警告：前端 app/dist 未构建，安装包将回退 webserver/resources 占位页")

    plugins = args.system_plugins
    if plugins:
        plugins = os.path.abspath(plugins)
    else:
        plugins = build_calibre_plugins(clone, os.path.join(REPO, "build", "calibre-plugins"))

    myreader_static = args.myreader_static
    if not myreader_static:
        candidate = os.path.join(REPO, "build", "myreader-static")
        if os.path.isfile(os.path.join(candidate, "readerx", "open.html")):
            myreader_static = candidate
    if myreader_static:
        myreader_static = os.path.abspath(myreader_static)
        if not os.path.isfile(os.path.join(myreader_static, "readerx", "open.html")):
            raise SystemExit(
                "MyReader 静态目录无效（缺 readerx/open.html）：%s\n"
                "先运行 tools/build_myreader_static.py" % myreader_static)
    elif not args.allow_missing_myreader:
        raise SystemExit(
            "缺少 MyReader 静态产物：请先运行 tools/build_myreader_static.py，"
            "或用 --myreader-static 指定；仅本地调试可加 --allow-missing-myreader")

    env = dict(os.environ)
    env.update({
        "MYBOOKS_CLONE": clone,
        "MYBOOKS_APP_DIST": app_dist,
        "MYBOOKS_SYSTEM_PLUGINS": plugins,
        "MYBOOKS_MYREADER_STATIC": myreader_static,
    })
    os.makedirs(args.dist, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    version = resolve_version(clone, args.version)
    if version:
        print("[build] version:", version)
    else:
        print("[build] 警告：无法确定版本（detached HEAD 且未传 --version），"
              "沿用 webserver/version.py 现值")
    original = write_version(clone, version) if version else None
    try:
        _run(
            [sys.executable, "-m", "PyInstaller", os.path.join(REPO, "installer", "backend.spec"),
             "--noconfirm", "--clean", "--distpath", args.dist, "--workpath", args.work],
            env=env, cwd=REPO)
    finally:
        if original is not None:
            restore_version(clone, original)
    verify(os.path.join(args.dist, "mybooks-backend"),
           require_myreader=not args.allow_missing_myreader)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
