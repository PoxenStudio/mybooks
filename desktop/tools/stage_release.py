# -*- coding: utf-8 -*-
"""把 backend / Tauri 壳 / calibre / ffmpeg / 许可证组装成 Inno Setup 输入目录。

用法（CI 与本地均可）：
  python tools/stage_release.py \
      --shell desktop/src-tauri/target/release/mybooks-desktop.exe \
      --backend dist/mybooks-backend \
      --vendor dist/vendor \
      --stage dist/stage
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _copytree(src: str, dst: str) -> None:
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def _require(path: str, label: str) -> None:
    if not os.path.exists(path):
        raise SystemExit("缺少 %s：%s" % (label, path))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="stage mybooks desktop release")
    parser.add_argument("--shell", required=True, help="Tauri 构建出的 MyBooks.exe")
    parser.add_argument("--backend", default=os.path.join(REPO, "dist", "mybooks-backend"))
    parser.add_argument("--vendor", default=os.path.join(REPO, "dist", "vendor"))
    parser.add_argument("--licenses", default=os.path.join(REPO, "installer", "licenses"))
    parser.add_argument("--stage", default=os.path.join(REPO, "dist", "stage"))
    args = parser.parse_args(argv)

    shell = os.path.abspath(args.shell)
    if os.path.isdir(shell):
        # tauri build 是否把二进制改名为 productName 随 CLI 版本不同，两种都认
        for name in ("MyBooks.exe", "mybooks-desktop.exe"):
            if os.path.isfile(os.path.join(shell, name)):
                shell = os.path.join(shell, name)
                break
    backend = os.path.abspath(args.backend)
    vendor = os.path.abspath(args.vendor)
    stage = os.path.abspath(args.stage)
    _require(shell, "Tauri 壳")
    _require(os.path.join(backend, "mybooks-backend.exe"), "backend")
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
    _require(os.path.join(vendor, "calibre", "calibre-server.exe"), "calibre")
    _require(os.path.join(vendor, "ffmpeg", "ffmpeg.exe"), "ffmpeg")
    _require(os.path.join(vendor, "ffmpeg", "ffprobe.exe"),
             "ffprobe（有声书合并）")
    webview2 = os.path.join(vendor, "webview2", "MicrosoftEdgeWebview2Setup.exe")
    if not os.path.isfile(webview2):
        raise SystemExit(
            "缺少 WebView2 bootstrapper：%s\n先运行 installer/fetch_vendor.ps1" % webview2)

    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)
    shutil.copy2(shell, os.path.join(stage, "MyBooks.exe"))
    # MSVC 通常静态链接 WebView2 loader；GNU 构建/个别配置会产出 DLL，存在就带上
    loader = os.path.join(os.path.dirname(shell), "WebView2Loader.dll")
    if os.path.isfile(loader):
        shutil.copy2(loader, os.path.join(stage, "WebView2Loader.dll"))
    _copytree(backend, os.path.join(stage, "backend"))
    _copytree(os.path.join(vendor, "calibre"), os.path.join(stage, "calibre"))
    _copytree(os.path.join(vendor, "ffmpeg"), os.path.join(stage, "ffmpeg"))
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

    total = 0
    for dp, _, files in os.walk(stage):
        for name in files:
            total += os.path.getsize(os.path.join(dp, name))
    print("[stage] OK %s（%.0f MB）" % (stage, total / (1024 * 1024)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
