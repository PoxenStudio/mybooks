# -*- coding: utf-8 -*-
"""mybooks-desktop 安装包第三方组件获取（macOS / Linux；Windows 用 fetch_vendor.ps1）。

产物（默认 dist/vendor，供 tools/stage_release.py 组装）：
  calibre/    calibre 7.6（macOS 取自 dmg 里 calibre.app 整包，保留 Contents/
              MacOS + Frameworks + Resources，二进制在 Contents/MacOS；
              Linux 取自官方的 txz 包）
  ffmpeg/     ffmpeg + ffprobe（eugeneware/ffmpeg-static 静态构建）
  licenses/   GPL-3.0 全文 + 第三方来源说明

用法：
  python desktop/installer/fetch_vendor.py --stage dist/vendor
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

FFMPEG_STATIC_TAG = os.environ.get("FFMPEG_STATIC_TAG", "b6.1.1")
GPL_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "licenses", "GPL-3.0.txt")


def log(message: str) -> None:
    print("[vendor] %s" % message, flush=True)


def download(url: str, out_file: str) -> str:
    log("download %s" % url)
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=120) as resp, \
            open(out_file, "wb") as fh:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            fh.write(chunk)
    if os.path.getsize(out_file) <= 0:
        raise SystemExit("下载失败（空文件）：%s" % url)
    return digest.hexdigest()


def calibre_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    raise SystemExit("不支持的 CPU 架构：%s" % machine)


def _copy_calibre_tree(src: str, stage: str) -> None:
    dst = os.path.join(stage, "calibre")
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)
    for name in ("COPYRIGHT", "LICENSE", "LICENSE.txt", "COPYING"):
        for base in (src, os.path.join(src, "Contents"),
                     os.path.join(src, "Contents", "MacOS"),
                     os.path.join(src, "Contents", "Resources")):
            path = os.path.join(base, name)
            if os.path.isfile(path):
                shutil.copy2(path, os.path.join(stage, "licenses", "CALIBRE-" + name))
                break


def fetch_calibre_macos(version: str, stage: str, work: str) -> str:
    url = "https://download.calibre-ebook.com/%s/calibre-%s.dmg" % (version, version)
    dmg = os.path.join(work, "calibre.dmg")
    sha = download(url, dmg)
    mount = tempfile.mkdtemp(prefix="calibre-mnt-", dir=work)
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly",
                    "-mountpoint", mount, dmg], check=True,
                   stdout=subprocess.DEVNULL)
    try:
        app_dir = os.path.join(mount, "calibre.app")
        if not os.path.isfile(os.path.join(app_dir, "Contents", "MacOS", "calibre-server")):
            raise SystemExit("calibre dmg 里找不到 calibre.app/Contents/MacOS/calibre-server")
        _copy_calibre_tree(app_dir, stage)
    finally:
        subprocess.run(["hdiutil", "detach", mount, "-force"], check=False,
                       stdout=subprocess.DEVNULL)
    return "%s  sha256=%s" % (url, sha)


def fetch_calibre_linux(version: str, arch: str, stage: str, work: str) -> str:
    url = "https://download.calibre-ebook.com/%s/calibre-%s-%s.txz" % (
        version, version, arch)
    archive = os.path.join(work, "calibre.txz")
    sha = download(url, archive)
    extract_dir = os.path.join(work, "calibre-extract")
    os.makedirs(extract_dir, exist_ok=True)
    with tarfile.open(archive, "r:xz") as tar:
        tar.extractall(extract_dir)
    server = None
    for dirpath, _dirnames, filenames in os.walk(extract_dir):
        if "calibre-server" in filenames:
            server = os.path.join(dirpath, "calibre-server")
            break
    if not server:
        raise SystemExit("calibre txz 里找不到 calibre-server")
    _copy_calibre_tree(os.path.dirname(server), stage)
    return "%s  sha256=%s" % (url, sha)


def fetch_ffmpeg(stage: str, work: str) -> str:
    os_name = "darwin" if sys.platform == "darwin" else "linux"
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif machine in ("x86_64", "amd64"):
        arch = "x64"
    else:
        raise SystemExit("不支持的 CPU 架构：%s" % machine)
    base = ("https://github.com/eugeneware/ffmpeg-static/releases/download/%s/"
            % FFMPEG_STATIC_TAG)
    ffmpeg_dst = os.path.join(stage, "ffmpeg")
    os.makedirs(ffmpeg_dst, exist_ok=True)
    hashes = []
    for name in ("ffmpeg", "ffprobe"):
        asset = "%s-%s-%s.gz" % (name, os_name, arch)
        archive = os.path.join(work, asset)
        sha = download(base + asset, archive)
        target = os.path.join(ffmpeg_dst, name)
        with gzip.open(archive, "rb") as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.chmod(target, os.stat(target).st_mode | stat.S_IXUSR
                 | stat.S_IXGRP | stat.S_IXOTH)
        hashes.append("%s  sha256=%s" % (base + asset, sha))
    license_asset = "%s-%s.LICENSE" % (os_name, arch)
    license_path = os.path.join(stage, "licenses", "FFMPEG-LICENSE.txt")
    download(base + license_asset, license_path)
    return "\n  ".join(hashes)


def write_sources(stage: str, calibre_line: str, ffmpeg_lines: str,
                  version: str) -> None:
    text = """calibre %s (unmodified, bundled as a separate program)
  binary:  %s
  source:  https://github.com/kovidgoyal/calibre/tree/v%s
  license: GPL-3.0 (see GPL-3.0.txt)

FFmpeg (eugeneware/ffmpeg-static %s, static build)
  binary:  %s
  license: GPL-3.0 (see FFMPEG-LICENSE.txt); invoked as a separate
           executable for WMA -> MP3 conversion.
""" % (version, calibre_line, version, FFMPEG_STATIC_TAG, ffmpeg_lines)
    with open(os.path.join(stage, "licenses", "THIRD-PARTY-SOURCES.txt"),
              "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="fetch desktop vendor files")
    parser.add_argument("--stage", default="",
                        help="输出目录（默认 <desktop>/dist/vendor）")
    parser.add_argument("--calibre-version", default="7.6.0")
    args = parser.parse_args(argv)
    if sys.platform not in ("darwin", "linux"):
        raise SystemExit("fetch_vendor.py 只处理 macOS / Linux；Windows 用 fetch_vendor.ps1")

    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    stage = os.path.abspath(args.stage or os.path.join(repo, "dist", "vendor"))
    for name in ("calibre", "ffmpeg", "licenses"):
        os.makedirs(os.path.join(stage, name), exist_ok=True)
    work = tempfile.mkdtemp(prefix="mybooks-vendor-")
    try:
        if sys.platform == "darwin":
            calibre_line = fetch_calibre_macos(args.calibre_version, stage, work)
        else:
            calibre_line = fetch_calibre_linux(
                args.calibre_version, calibre_arch(), stage, work)
        ffmpeg_lines = fetch_ffmpeg(stage, work)
        if os.path.isfile(GPL_LOCAL):
            shutil.copy2(GPL_LOCAL, os.path.join(stage, "licenses", "GPL-3.0.txt"))
        else:
            download("https://www.gnu.org/licenses/gpl-3.0.txt",
                     os.path.join(stage, "licenses", "GPL-3.0.txt"))
        write_sources(stage, calibre_line, ffmpeg_lines, args.calibre_version)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log("OK -> %s" % stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
