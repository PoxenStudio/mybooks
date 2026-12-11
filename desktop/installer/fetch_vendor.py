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
import time
import urllib.parse
import urllib.request

FFMPEG_STATIC_TAG = os.environ.get("FFMPEG_STATIC_TAG", "b6.1.1")
MIRROR_BASE = os.environ.get(
    "VENDOR_MIRROR_BASE",
    "https://github.com/PoxenStudio/vendor-binaries/releases/download")
SHA256 = {
    "calibre-7.6.0.dmg": "a7d6eaca6e3b8ff62b355da1cc897762d52ac148a1e1ce36a6eeb59006b240cb",
    "calibre-7.6.0-x86_64.txz": "b5b617c01017526848276fbc2e031406a42ad922b242e6d35eb1e63f2eb28ae8",
    "calibre-7.6.0-arm64.txz": "662b603d046165008a6f9dd535ce73eb262ba103e896a0d5cdf67aff36cf264d",
    "ffmpeg-darwin-arm64.gz": "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa",
    "ffmpeg-darwin-x64.gz": "929b375c1182d956c51f7ac25e0b2b0411fb01f6f407aa15c9758efeb4242106",
    "ffmpeg-linux-arm64.gz": "754a678672298bc68156adff58aa7385a592c2b30b1d0ae8750c45c915c4bac0",
    "ffmpeg-linux-x64.gz": "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa",
    "ffprobe-darwin-arm64.gz": "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be",
    "ffprobe-darwin-x64.gz": "d4da574d6e2e197bd259b47d69cf262df9e312af24ad960444f6d806d3d4c186",
    "ffprobe-linux-arm64.gz": "2ab6aba60ee84412dff9188720703376cb4e7aaf7e0b5e43aa8249f2acae5bf8",
    "ffprobe-linux-x64.gz": "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067",
}
GPL_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "licenses", "GPL-3.0.txt")


def log(message: str) -> None:
    print("[vendor] %s" % message, flush=True)


RETRY_DELAYS = (5, 15, 30)


def _asset_name(url: str) -> str:
    return os.path.basename(urllib.parse.urlparse(url).path)


def _verify_sha256(path: str, url: str) -> None:
    name = _asset_name(url)
    expected = SHA256.get(name)
    if not expected:
        log("no pinned sha256 for %s, skip verify" % name)
        return
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual != expected:
        raise OSError("sha256 不匹配：%s（expected=%s actual=%s）"
                      % (name, expected, actual))


def _download_once(url: str, out_file: str) -> str:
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
        raise OSError("下载失败（空文件）：%s" % url)
    try:
        _verify_sha256(out_file, url)
    except OSError:
        os.remove(out_file)
        raise
    return digest.hexdigest()


def download(url: str, out_file: str, mirrors=()) -> str:
    urls = [url] + [m for m in mirrors if m != url]
    last = None
    for attempt, delay in enumerate(RETRY_DELAYS, start=1):
        for candidate in urls:
            try:
                return _download_once(candidate, out_file)
            except Exception as exc:
                last = exc
                log("download failed: %s (%s)" % (candidate, exc))
        if attempt < len(RETRY_DELAYS):
            log("all urls failed, retry in %ss" % delay)
            time.sleep(delay)
    raise SystemExit("下载失败：%s（%s）" % (url, last))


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
    asset = "calibre-%s.dmg" % version
    url = "https://download.calibre-ebook.com/%s/%s" % (version, asset)
    mirror = "%s/calibre-%s/%s" % (MIRROR_BASE, version, asset)
    dmg = os.path.join(work, asset)
    sha = download(mirror, dmg, mirrors=(url,))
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
    asset = "calibre-%s-%s.txz" % (version, arch)
    url = "https://download.calibre-ebook.com/%s/%s" % (version, asset)
    mirror = "%s/calibre-%s/%s" % (MIRROR_BASE, version, asset)
    archive = os.path.join(work, asset)
    sha = download(mirror, archive, mirrors=(url,))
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
    mirror_base = "%s/ffmpeg-static-%s/" % (MIRROR_BASE, FFMPEG_STATIC_TAG)
    ffmpeg_dst = os.path.join(stage, "ffmpeg")
    os.makedirs(ffmpeg_dst, exist_ok=True)
    hashes = []
    for name in ("ffmpeg", "ffprobe"):
        asset = "%s-%s-%s.gz" % (name, os_name, arch)
        archive = os.path.join(work, asset)
        sha = download(mirror_base + asset, archive, mirrors=(base + asset,))
        target = os.path.join(ffmpeg_dst, name)
        with gzip.open(archive, "rb") as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.chmod(target, os.stat(target).st_mode | stat.S_IXUSR
                 | stat.S_IXGRP | stat.S_IXOTH)
        hashes.append("%s  sha256=%s" % (base + asset, sha))
    license_asset = "%s-%s.LICENSE" % (os_name, arch)
    license_path = os.path.join(stage, "licenses", "FFMPEG-LICENSE.txt")
    download(mirror_base + license_asset, license_path,
             mirrors=(base + license_asset,))
    return "\n  ".join(hashes)


def write_sources(stage: str, calibre_line: str, ffmpeg_lines: str,
                  version: str) -> None:
    text = """calibre %s (unmodified, bundled as a separate program)
  binary:  %s
  mirror:  %s/calibre-%s/
  source:  https://github.com/kovidgoyal/calibre/tree/v%s
  license: GPL-3.0 (see GPL-3.0.txt)

FFmpeg (eugeneware/ffmpeg-static %s, static build)
  binary:  %s
  mirror:  %s/ffmpeg-static-%s/
  license: GPL-3.0 (see FFMPEG-LICENSE.txt); invoked as a separate
           executable for WMA -> MP3 conversion.
""" % (version, calibre_line, MIRROR_BASE, version, version,
       FFMPEG_STATIC_TAG, ffmpeg_lines, MIRROR_BASE, FFMPEG_STATIC_TAG)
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
