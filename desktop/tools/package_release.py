# -*- coding: utf-8 -*-
"""把 dist/stage 打成 macOS / Linux 安装包。

输入 = tools/stage_release.py 的产物（MyBooks 壳 + backend/calibre/ffmpeg/licenses）。
  macOS：MyBooks.app（Contents/Resources 放运行时依赖）+ ad-hoc 签名 + .dmg
  Linux：.deb（/usr/lib/mybooks-desktop 放运行时依赖，/usr/bin 软链）+ AppImage

用法：
  python desktop/tools/package_release.py --version 0.1.0 --stage dist/stage --out dist/installer
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.dirname(HERE)
ICON = os.path.join(DESKTOP, "src-tauri", "icons", "icon.png")
APP_BUNDLE_ID = "top.mybooks.desktop"

INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>MyBooks</string>
  <key>CFBundleDisplayName</key><string>MyBooks</string>
  <key>CFBundleIdentifier</key><string>%s</string>
  <key>CFBundleExecutable</key><string>MyBooks</string>
  <key>CFBundleIconFile</key><string>icon.icns</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>%s</string>
  <key>CFBundleVersion</key><string>%s</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSRequiresAquaSystemAppearance</key><false/>
</dict>
</plist>
"""

DESKTOP_ENTRY = """[Desktop Entry]
Type=Application
Name=MyBooks
Comment=MyBooks desktop
Exec=mybooks-desktop
Icon=mybooks
Terminal=false
Categories=Office;Viewer;
"""


def log(message: str) -> None:
    print("[package] %s" % message, flush=True)


def _run(cmd, **kwargs):
    log("$ %s" % " ".join(cmd))
    kwargs.setdefault("check", True)
    return subprocess.run(cmd, **kwargs)


def _png(path: str, size: int) -> None:
    from PIL import Image

    with Image.open(ICON) as source:
        image = source.convert("RGBA")
        if image.size != (size, size):
            image = image.resize((size, size), Image.LANCZOS)
        image.save(path, "PNG")


def _copytree(src: str, dst: str) -> None:
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)


_MACHO_MAGICS = (
    b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf",
)


def _sign_nested_macho(root: str) -> None:
    """先给资源目录里的独立 Mach-O（Python 可执行文件 / .so / .dylib）签名。

    codesign --deep 对 Resources 下任意位置的独立可执行文件覆盖不保证完整；
    逐个签好后再整体 deep 签名/校验，避免浑然遗漏。
    """
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            try:
                with open(path, "rb") as fh:
                    magic = fh.read(4)
            except OSError:
                continue
            if magic in _MACHO_MAGICS:
                _run(["codesign", "--force", "--sign", "-", path])


# ---------------- macOS ----------------

def _make_icns(target: str, work: str) -> None:
    iconset = os.path.join(work, "icon.iconset")
    os.makedirs(iconset, exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        _png(os.path.join(iconset, "icon_%dx%d.png" % (size, size)), size)
        _png(os.path.join(iconset, "icon_%dx%d@2x.png" % (size, size)), size * 2)
    _run(["iconutil", "-c", "icns", iconset, "-o", target])


def build_macos(stage: str, version: str, out: str, work: str) -> str:
    app = os.path.join(work, "MyBooks.app")
    contents = os.path.join(app, "Contents")
    macos = os.path.join(contents, "MacOS")
    resources = os.path.join(contents, "Resources")
    os.makedirs(macos)
    os.makedirs(resources)
    shutil.copy2(os.path.join(stage, "MyBooks"), os.path.join(macos, "MyBooks"))
    for name in ("backend", "calibre", "ffmpeg", "licenses"):
        _copytree(os.path.join(stage, name), os.path.join(resources, name))
    tool_python = os.path.join(stage, "tool-python")
    if os.path.isdir(tool_python):
        tool_python_dst = os.path.join(resources, "tool-python")
        _copytree(tool_python, tool_python_dst)
        _sign_nested_macho(tool_python_dst)
    with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write(INFO_PLIST % (APP_BUNDLE_ID, version, version))
    _make_icns(os.path.join(resources, "icon.icns"), work)
    # 未做 Apple 公证：ad-hoc 签名（Apple Silicon 上未签名的可执行文件无法启动）
    _run(["xattr", "-cr", app], check=False)
    _run(["codesign", "--force", "--deep", "--sign", "-", app])
    _run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", app])

    dmg_root = os.path.join(work, "dmg")
    os.makedirs(dmg_root)
    _copytree(app, os.path.join(dmg_root, "MyBooks.app"))
    os.symlink("/Applications", os.path.join(dmg_root, "Applications"))
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    target = os.path.join(out, "MyBooks-Desktop-%s-macos-%s.dmg" % (version, arch))
    _run(["hdiutil", "create", "-fs", "HFS+", "-volname", "MyBooks",
          "-srcfolder", dmg_root, "-ov", "-format", "UDZO", target])
    return target


# ---------------- Linux ----------------

def _deb_arch() -> str:
    return "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"


def _appimage_arch() -> str:
    return "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"


def _write_control(root: str, version: str) -> None:
    control_dir = os.path.join(root, "DEBIAN")
    os.makedirs(control_dir, exist_ok=True)
    size_kb = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            size_kb += os.path.getsize(os.path.join(dirpath, name)) // 1024
    control = """Package: mybooks-desktop
Version: %s
Section: utils
Priority: optional
Architecture: %s
Installed-Size: %d
Maintainer: PoxenStudio <noreply@mybooks.top>
Depends: libgtk-3-0, libwebkit2gtk-4.1-0, libayatana-appindicator3-1, libssl3, libzbar0
Description: MyBooks desktop
 MyBooks 书库管理与阅读桌面客户端，内置 calibre / FFmpeg / MyReader。
""" % (version, _deb_arch(), size_kb)
    with open(os.path.join(control_dir, "control"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write(control)


def _download_appimagetool(work: str) -> str:
    override = os.environ.get("APPIMAGETOOL")
    if override:
        return override
    arch = _appimage_arch()
    urls = (
        "https://github.com/AppImage/appimagetool/releases/download/continuous/"
        "appimagetool-%s.AppImage" % arch,
        "https://github.com/AppImage/AppImageKit/releases/download/continuous/"
        "appimagetool-%s.AppImage" % arch,
    )
    target = os.path.join(work, "appimagetool.AppImage")
    for url in urls:
        try:
            urllib.request.urlretrieve(url, target)
        except Exception as exc:  # noqa: BLE001 - 换下一个镜像
            log("appimagetool 下载失败（%s）：%s" % (url, exc))
            continue
        os.chmod(target, os.stat(target).st_mode | stat.S_IXUSR)
        return target
    raise SystemExit("无法下载 appimagetool；可用 APPIMAGETOOL 环境变量指定路径")


def build_linux(stage: str, version: str, out: str, work: str) -> list:
    root = os.path.join(work, "root")
    libdir = os.path.join(root, "usr", "lib", "mybooks-desktop")
    bindir = os.path.join(root, "usr", "bin")
    icon_dir = os.path.join(root, "usr", "share", "icons", "hicolor",
                            "256x256", "apps")
    for path in (libdir, bindir, icon_dir,
                 os.path.join(root, "usr", "share", "applications")):
        os.makedirs(path, exist_ok=True)

    shutil.copy2(os.path.join(stage, "MyBooks"),
                 os.path.join(libdir, "mybooks-desktop"))
    for name in ("backend", "calibre", "ffmpeg", "licenses"):
        _copytree(os.path.join(stage, name), os.path.join(libdir, name))
    tool_python = os.path.join(stage, "tool-python")
    if os.path.isdir(tool_python):
        _copytree(tool_python, os.path.join(libdir, "tool-python"))
    os.symlink("../lib/mybooks-desktop/mybooks-desktop",
               os.path.join(bindir, "mybooks-desktop"))
    _png(os.path.join(icon_dir, "mybooks.png"), 256)
    with open(os.path.join(root, "usr", "share", "applications",
                           "mybooks-desktop.desktop"), "w",
              encoding="utf-8", newline="\n") as fh:
        fh.write(DESKTOP_ENTRY)
    _write_control(root, version)

    deb = os.path.join(out, "MyBooks-Desktop-%s-linux-%s.deb" % (version, _deb_arch()))
    _run(["dpkg-deb", "--build", "--root-owner-group", root, deb])

    appdir = os.path.join(work, "AppDir")
    os.makedirs(appdir)
    os.rename(os.path.join(root, "usr"), os.path.join(appdir, "usr"))
    shutil.rmtree(root)
    _png(os.path.join(appdir, "mybooks.png"), 256)
    shutil.copy2(os.path.join(appdir, "mybooks.png"),
                 os.path.join(appdir, ".DirIcon"))
    shutil.copy2(os.path.join(appdir, "usr", "share", "applications",
                              "mybooks-desktop.desktop"),
                 os.path.join(appdir, "mybooks-desktop.desktop"))
    apprun = os.path.join(appdir, "AppRun")
    with open(apprun, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('#!/bin/sh\nexec "$APPDIR/usr/bin/mybooks-desktop" "$@"\n')
    os.chmod(apprun, 0o755)

    tool = _download_appimagetool(work)
    os.chmod(tool, os.stat(tool).st_mode | stat.S_IXUSR)
    appimage = os.path.join(
        out, "MyBooks-Desktop-%s-linux-%s.AppImage" % (version, _appimage_arch()))
    env = dict(os.environ, ARCH=_appimage_arch(), APPIMAGE_EXTRACT_AND_RUN="1")
    _run([tool, "--appimage-extract-and-run", appdir, appimage], env=env)
    return [deb, appimage]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="package mybooks desktop release")
    parser.add_argument("--stage", default=os.path.join(DESKTOP, "dist", "stage"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", default=os.path.join(DESKTOP, "dist", "installer"))
    args = parser.parse_args(argv)
    stage = os.path.abspath(args.stage)
    if not os.path.isfile(os.path.join(stage, "MyBooks")):
        raise SystemExit("stage 缺少 MyBooks 壳：%s" % stage)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    work = tempfile.mkdtemp(prefix="mybooks-package-")
    try:
        if sys.platform == "darwin":
            targets = [build_macos(stage, args.version, out, work)]
        elif sys.platform.startswith("linux"):
            targets = build_linux(stage, args.version, out, work)
        else:
            raise SystemExit("package_release.py 只处理 macOS / Linux；Windows 用 Inno Setup")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for target in targets:
        log("artifact %s" % target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
