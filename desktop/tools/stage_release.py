# -*- coding: utf-8 -*-
"""把 backend / Tauri 壳 / calibre / ffmpeg / 许可证组装成打包输入目录。

用法（CI 与本地均可）：
  python tools/stage_release.py \
      --shell desktop/src-tauri/target/release \
      --backend dist/mybooks-backend \
      --vendor dist/vendor \
      --stage dist/stage

产物是单一目录，macOS / Linux 由 tools/package_release.py 进一步打成
.dmg / .deb / AppImage；Windows 由 Inno Setup 读取。
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN = os.name == "nt"
SHELL_NAMES = ("MyBooks.exe", "mybooks-desktop.exe") if WIN else (
    "MyBooks", "mybooks-desktop")
BACKEND_EXE = "mybooks-backend.exe" if WIN else "mybooks-backend"
CALIBRE_NAMES = ("calibre-server.exe", "calibre-server")
FFMPEG_NAMES = ("ffmpeg.exe", "ffmpeg")
FFPROBE_NAMES = ("ffprobe.exe", "ffprobe")


def _copytree(src: str, dst: str) -> None:
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)


def _require(path: str, label: str) -> None:
    if not os.path.exists(path):
        raise SystemExit("缺少 %s：%s" % (label, path))


def _find_file(directory: str, names) -> str:
    for name in names:
        path = os.path.join(directory, name)
        if os.path.isfile(path):
            return path
    return ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="stage mybooks desktop release")
    parser.add_argument("--shell", required=True, help="Tauri 构建出的壳（文件或目录）")
    parser.add_argument("--backend", default=os.path.join(REPO, "dist", "mybooks-backend"))
    parser.add_argument("--vendor", default=os.path.join(REPO, "dist", "vendor"))
    parser.add_argument("--licenses", default=os.path.join(REPO, "installer", "licenses"))
    parser.add_argument("--stage", default=os.path.join(REPO, "dist", "stage"))
    args = parser.parse_args(argv)

    shell = os.path.abspath(args.shell)
    if os.path.isdir(shell):
        # tauri build 是否把二进制改名为 productName 随 CLI 版本不同，两种都认
        located = _find_file(shell, SHELL_NAMES)
        if located:
            shell = located
    backend = os.path.abspath(args.backend)
    vendor = os.path.abspath(args.vendor)
    stage = os.path.abspath(args.stage)
    _require(shell, "Tauri 壳")
    _require(os.path.join(backend, BACKEND_EXE), "backend")
    reader_root = os.path.join(backend, "_internal", "myreader-static")
    for base, rel, label in (
            (reader_root, "readerx/open.html", "MyReader readerx"),
            (reader_root, "reader.html", "MyReader reader.html"),
            (reader_root, "reader.txt", "MyReader RSC reader.txt"),
            (reader_root, "runtime-config.js", "MyReader runtime-config"),
            (reader_root, "_next/static/chunks", "MyReader _next chunks"),
            (reader_root, "vendor/pdfjs/pdf.min.mjs", "MyReader pdfjs vendor"),
            (os.path.join(backend, "_internal"),
             "webserver/epub_to_audio/main.py", "epub_to_audiobook"),
            (os.path.join(backend, "_internal"),
             "webserver/epub_to_audio/audiobook_generator/__init__.py",
             "epub_to_audiobook generator")):
        _require(os.path.join(base, rel), label)
    for dirpath, _dirnames, filenames in os.walk(reader_root):
        if "sw.js" in filenames or "sw.js.map" in filenames:
            raise SystemExit("MyReader 静态产物含 stale sw.js：%s" %
                             os.path.join(dirpath, "sw.js"))
        for name in filenames:
            if name.startswith("swe-worker-"):
                raise SystemExit("MyReader 静态产物含 stale swe-worker：%s" %
                                 os.path.join(dirpath, name))
    calibre_dir = os.path.join(vendor, "calibre")
    calibre_bin = os.path.join(calibre_dir, "Contents", "MacOS")
    if not os.path.isdir(calibre_bin):
        calibre_bin = calibre_dir
    if not _find_file(calibre_bin, CALIBRE_NAMES):
        raise SystemExit("缺少 calibre：%s" % calibre_bin)
    ffmpeg_dir = os.path.join(vendor, "ffmpeg")
    if not _find_file(ffmpeg_dir, FFMPEG_NAMES):
        raise SystemExit("缺少 ffmpeg：%s" % ffmpeg_dir)
    if not _find_file(ffmpeg_dir, FFPROBE_NAMES):
        raise SystemExit("缺少 ffprobe（有声书合并）：%s" % ffmpeg_dir)
    webview2 = os.path.join(vendor, "webview2", "MicrosoftEdgeWebview2Setup.exe")
    if WIN and not os.path.isfile(webview2):
        raise SystemExit(
            "缺少 WebView2 bootstrapper：%s\n先运行 installer/fetch_vendor.ps1" % webview2)

    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)
    shell_name = "MyBooks.exe" if WIN else "MyBooks"
    shutil.copy2(shell, os.path.join(stage, shell_name))
    if not WIN:
        os.chmod(os.path.join(stage, shell_name),
                 os.stat(os.path.join(stage, shell_name)).st_mode | stat.S_IXUSR
                 | stat.S_IXGRP | stat.S_IXOTH)
    # MSVC 通常静态链接 WebView2 loader；GNU 构建/个别配置会产出 DLL，存在就带上
    loader = os.path.join(os.path.dirname(shell), "WebView2Loader.dll")
    if WIN and os.path.isfile(loader):
        shutil.copy2(loader, os.path.join(stage, "WebView2Loader.dll"))
    _copytree(backend, os.path.join(stage, "backend"))
    _copytree(calibre_dir, os.path.join(stage, "calibre"))
    _copytree(ffmpeg_dir, os.path.join(stage, "ffmpeg"))
    if WIN:
        _copytree(os.path.join(vendor, "webview2"), os.path.join(stage, "webview2"))

    licenses_dst = os.path.join(stage, "licenses")
    os.makedirs(licenses_dst, exist_ok=True)
    if os.path.isdir(args.licenses):
        for name in os.listdir(args.licenses):
            src = os.path.join(args.licenses, name)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(licenses_dst, name))
    vendor_licenses = os.path.join(vendor, "licenses")
    if os.path.isdir(vendor_licenses):
        for name in os.listdir(vendor_licenses):
            src = os.path.join(vendor_licenses, name)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(licenses_dst, name))
    _require(os.path.join(licenses_dst, "GPL-3.0.txt"), "GPL-3.0 文本")

    # 旧版 WSL2 数据迁移工具（仅 Windows 安装器使用；保持 stage 自包含）
    if WIN:
        migration_dst = os.path.join(stage, "tools")
        os.makedirs(migration_dst, exist_ok=True)
        for name in ("migrate-from-wsl2.ps1", "migrate-from-wsl2.cmd"):
            src = os.path.join(REPO, "tools", name)
            _require(src, "WSL2 迁移工具 %s" % name)
            shutil.copy2(src, os.path.join(migration_dst, name))

    total = 0
    for dp, _, files in os.walk(stage):
        for name in files:
            total += os.path.getsize(os.path.join(dp, name))
    print("[stage] OK %s（%.0f MB）" % (stage, total / (1024 * 1024)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
