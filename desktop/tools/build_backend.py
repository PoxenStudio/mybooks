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
import json
import os
import re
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


def _git_short_commit(clone: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", clone, "rev-parse", "--short", "HEAD"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _release_version(clone: str) -> str:
    """上游 release_notes.txt 首行 ``<b>Rev: v4.8.1</b><br/>``（发布时更新）。"""
    path = os.path.join(clone, "release_notes.txt")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(2048)
    except OSError:
        return ""
    match = re.search(r"Rev:\s*([^\s<]+)", head)
    return match.group(1).strip() if match else ""


def mybooks_build_info(clone: str) -> dict:
    """桌面端页脚用的上游版本标记。

    上游 Docker 发布靠 ``ARG GIT_VERSION`` 重写 webserver/version.py，源码树里
    永远是 v0.0.1；桌面构建按 release_notes.txt 的 ``Rev:`` 打上同一个版本号
    （例如 v4.8.1），运行时由 desktop_env.apply_version 覆盖 VERSION。
    取不到 release 时才退回 commit，避免页脚又变回 v0.0.1。
    """
    release = _release_version(clone)
    commit = _git_short_commit(clone)
    return {
        "schema": 1,
        "mybooks_version": release or commit,
        "mybooks_release": release,
        "mybooks_commit": commit,
    }


def copy_release_assets(clone: str, dist_root: str) -> list:
    """把 release_notes.txt / thanks_to.txt 放进前端的 static 目录。

    上游 Dockerfile 发布时显式 ``COPY release_notes.txt …/app/dist/static/``
    （Dockerfile:102）。PyInstaller 只搬 build-spa 产物，不带仓库根目录这两个
    文件；页脚的「更新公告」会因为 ReleaseNotes 处理器读不到文件而什么都不
    返回。目标目录不存在（未构建前端）时不创建，避免半成品 app/dist 抢在
    webserver/resources 前面被当成前端目录。
    """
    targets = []
    app_static = os.path.join(dist_root, "_internal", "app", "dist", "static")
    if os.path.isfile(os.path.join(dist_root, "_internal", "app", "dist", "index.html")):
        targets.append(app_static)
    resources_static = os.path.join(
        dist_root, "_internal", "webserver", "resources", "static")
    if os.path.isdir(os.path.join(dist_root, "_internal", "webserver", "resources")):
        targets.append(resources_static)
    copied = []
    for name in ("release_notes.txt", "thanks_to.txt"):
        src = os.path.join(clone, name)
        if not os.path.isfile(src):
            continue
        for target in targets:
            os.makedirs(target, exist_ok=True)
            shutil.copy2(src, os.path.join(target, name))
        copied.append(name)
    return copied


def write_build_info(dist_root: str, info: dict) -> str:
    """写构建标记：desktop/build/（开发运行用）与 _internal/（安装包用）。"""
    targets = [os.path.join(REPO, "build", "desktop-build.json")]
    if dist_root:
        targets.append(os.path.join(dist_root, "_internal", "desktop-build.json"))
    version = (info.get("mybooks_version") or "").strip()
    if not version:
        # 取不到版本时清掉旧标记，避免 apply_version 读到上一次构建的版本
        for path in targets:
            try:
                os.remove(path)
            except OSError:
                pass
        return ""
    text = json.dumps(info, ensure_ascii=False, indent=2) + "\n"
    for path in targets:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return version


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


def verify(dist_root: str, require_myreader: bool = True,
           required_static: tuple = ()) -> None:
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
    # 有前端产物时，上游自带的静态公告文件必须随包（页脚点击会读
    # static/release_notes.txt 与 static/thanks_to.txt）；老版本上游没有
    # 这些文件，不强制。
    app_dist = os.path.join(internal, "app", "dist")
    if os.path.isfile(os.path.join(app_dist, "index.html")):
        for name in required_static:
            checks[os.path.join(app_dist, "static", name)] = name
    # copy_release_assets 也会往 webserver/resources/static 放一份（未构建前端时
    # 只有这份），verify 必须同时校验，否则漏拷不会被发现。
    resources_static = os.path.join(
        internal, "webserver", "resources", "static")
    for name in required_static:
        checks[os.path.join(resources_static, name)] = \
            "resources static %s" % name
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
    build_info = mybooks_build_info(clone)
    if build_info["mybooks_version"]:
        print("[build] mybooks 版本：%s" % build_info["mybooks_version"])
    else:
        print("[build] 警告：release_notes.txt 与 git 都取不到版本，"
              "页脚将沿用上游 webserver/version.py（v0.0.1）")
    os.makedirs(args.dist, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    _run(
        [sys.executable, "-m", "PyInstaller", os.path.join(REPO, "installer", "backend.spec"),
         "--noconfirm", "--clean", "--distpath", args.dist, "--workpath", args.work],
        env=env, cwd=REPO)
    dist_root = os.path.join(args.dist, "mybooks-backend")
    copied = copy_release_assets(clone, dist_root)
    if "release_notes.txt" in copied:
        print("[build] 已写入更新公告：release_notes.txt")
    else:
        print("[build] 警告：release_notes.txt 未找到，页脚「更新公告」将为空")
    write_build_info(dist_root, build_info)
    required_static = tuple(
        name for name in ("release_notes.txt", "thanks_to.txt")
        if os.path.isfile(os.path.join(clone, name)))
    verify(dist_root, require_myreader=not args.allow_missing_myreader,
           required_static=required_static)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
