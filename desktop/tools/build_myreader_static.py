#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build MyReader's static export for the MyBooks desktop backend.

The MyBooks desktop backend ships MyReader as plain static files served by a
Python Tornado process (no Node runtime in the installer). Recent MyReader
releases provide `build-web-static` themselves and are used as-is. Older
releases get the fallback patches under
``desktop/third-party/myreader/patches/`` (AGPL, temporary until those
releases are no longer supported); patch application is skipped automatically
as soon as the source already has `build-web-static` + `app/.env.static`.

Usage:
  python desktop/tools/build_myreader_static.py \
      --source .upstream/myreader \
      --out build/myreader-static

The output is verified for the files the desktop backend relies on:
  readerx/open.html, _next/static/, reader.html, reader.txt,
  vendor/pdfjs/pdf.min.mjs, runtime-config.js (referenced by the HTML).

Exit codes: 0 ok, 2 source/patch problem, 3 build failure, 4 verification.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP_ROOT = os.path.dirname(HERE)
PATCH_DIR = os.path.join(DESKTOP_ROOT, "third-party", "myreader", "patches")
DEFAULT_SOURCE = os.path.normpath(
    os.path.join(DESKTOP_ROOT, ".upstream", "myreader"))
DEFAULT_OUT = os.path.join(DESKTOP_ROOT, "build", "myreader-static")
FILTER = "@poxenstudio/myreader"

REQUIRED_FILES = (
    "readerx/open.html",
    "_next/static",
    "reader.html",
    "reader.txt",
    "vendor/pdfjs/pdf.min.mjs",
    "runtime-config.js",
)
REQUIRED_GLOBS = (
    ("_next/static/chunks", "*.js"),
)


class SourceError(RuntimeError):
    pass


class BuildError(RuntimeError):
    pass


def log(message: str) -> None:
    sys.stderr.write("[myreader-static] %s\n" % message)
    sys.stderr.flush()


def run(cmd, cwd, env=None, check=True):
    log("$ %s" % " ".join(cmd))
    proc = subprocess.run(cmd, cwd=cwd, env=env)
    if check and proc.returncode != 0:
        raise BuildError("command failed (exit=%d): %s" % (proc.returncode, " ".join(cmd)))
    return proc.returncode


def build_env() -> dict:
    """给 pnpm/node 子进程一个可写 TEMP。

    本机 `%TEMP%` 指向不可写目录时，pnpm 的 SQLite store index 会报
    `unable to open database file`（Git Bash 里 TEMP=/tmp 掩盖了这个问题）。
    统一指到 build/.tmp，CI 上无副作用。
    """
    env = dict(os.environ)
    tmp = os.path.join(DESKTOP_ROOT, "build", ".tmp")
    os.makedirs(tmp, exist_ok=True)
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    # pnpm 11 默认在跑脚本前做 deps 状态检查；CI/无 TTY 下会自动重现
    # install 甚至 purge node_modules。显式关掉，脚本命令本身不需要它。
    env["npm_config_verify_deps_before_run"] = "false"
    return env


def capture(cmd, cwd, env=None):
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=env)
    if proc.returncode != 0:
        raise SourceError("command %s failed: %s" % (
            " ".join(cmd), (proc.stderr or "").strip()))
    return proc.stdout.strip()


def find_tool(names, env_name):
    override = os.environ.get(env_name)
    if override:
        return override
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    raise SourceError("找不到命令 %s（可用 %s 环境变量指定路径）" % (
        "/".join(names), env_name))


def git_clean(source: str) -> bool:
    return not capture(["git", "status", "--porcelain"], source)


def verify_source(source: str) -> None:
    if not os.path.isdir(os.path.join(source, ".git")):
        raise SourceError("--source 不是 git 克隆：%s" % source)
    if not os.path.isdir(os.path.join(source, "app")):
        raise SourceError("找不到 app/：%s" % source)
    if not git_clean(source):
        raise SourceError(
            "MyReader 工作树不干净（请先 commit/stash 或换一个克隆）：\n%s"
            % capture(["git", "status", "--short"], source))
    head = capture(["git", "rev-parse", "HEAD"], source)
    log("source ok: %s @ %s" % (source, head))


def has_static_export(source: str) -> bool:
    package_json = os.path.join(source, "app", "package.json")
    try:
        with open(package_json, "r", encoding="utf-8") as f:
            return '"build-web-static"' in f.read()
    except OSError:
        return False


def patch_files():
    if not os.path.isdir(PATCH_DIR):
        raise SourceError("fallback patch 目录不存在：%s" % PATCH_DIR)
    names = sorted(n for n in os.listdir(PATCH_DIR) if n.endswith(".patch"))
    if not names:
        raise SourceError("fallback patch 目录为空：%s" % PATCH_DIR)
    return [os.path.join(PATCH_DIR, n) for n in names]


def apply_patches(source: str, patches) -> bool:
    """Apply the temporary MyReader fallback patches; return whether applied."""
    if not patches:
        return False
    for patch in patches:
        log("applying %s" % os.path.basename(patch))
        code = run(["git", "apply", "--whitespace=nowarn", patch], source, check=False)
        if code != 0:
            raise SourceError(
                "fallback patch 失配：%s\n"
                "MyReader 源码已变化；请更新 desktop/third-party/myreader/patches/"
                % os.path.basename(patch))
    env_static = os.path.join(source, "app", ".env.static")
    if not has_static_export(source) or not os.path.isfile(env_static):
        raise SourceError(
            "fallback patch 未生成 app/.env.static 或 build-web-static 脚本")
    return True


def restore_source(source: str) -> None:
    """回到 patch 之前的状态：还原 tracked、清掉 patch 新增的 untracked。"""
    try:
        run(["git", "checkout", "--", "."], source, check=False)
        # 只清 untracked（不改 ignored 的 node_modules/.next/out）
        run(["git", "clean", "-fdq", "app"], source, check=False)
    except Exception as exc:  # noqa: BLE001 - 收尾失败只提示，不掩盖构建结果
        log("WARNING: 还原 MyReader 源码失败：%s" % exc)


def has_node_modules(source: str) -> bool:
    root_nm = os.path.join(source, "node_modules")
    app_nm = os.path.join(source, "app", "node_modules")
    if not (os.path.isdir(root_nm) and os.path.isdir(app_nm)):
        return False
    return os.path.isdir(os.path.join(root_nm, ".pnpm")) or os.path.isdir(
        os.path.join(root_nm, "next"))


def remove_tree(path: str) -> None:
    """删除构建残留（Windows 只读文件/长路径先清只读位）。"""
    if os.path.isfile(path) or os.path.islink(path):
        try:
            os.chmod(path, stat.S_IWRITE)
        except OSError:
            pass
        os.remove(path)
        return
    if not os.path.isdir(path):
        return

    def _onerror(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        try:
            func(target)
        except OSError:
            pass

    try:
        shutil.rmtree(path, onerror=_onerror)
    except TypeError:  # Python 3.13 removed onerror in favor of onexc
        shutil.rmtree(path, onexc=lambda func, target, exc: _onerror(func, target, exc))
    if os.path.isdir(path):
        raise BuildError("无法清理构建残留（可能被占用）：%s" % path)


def build(source: str, out: str, no_install: bool, keep_changes: bool) -> None:
    verify_source(source)
    patches = [] if has_static_export(source) else patch_files()
    started = time.time()
    applied = False
    env = build_env()
    try:
        # Upstream newer versions have build-web-static; only older ones need
        # the temporary fallback patches, which must be reverted after build.
        applied = apply_patches(source, patches)
        if not has_static_export(source):
            raise SourceError(
                "MyReader 缺少 build-web-static；fallback patch 也没有生效")
        env_static = os.path.join(source, "app", ".env.static")
        if not os.path.isfile(env_static):
            raise SourceError(
                "MyReader 提供了 build-web-static 但缺少 app/.env.static"
                "（静态导出集成不完整，参考 desktop/third-party/myreader/patches/）")

        # 清掉 .next / public/vendor / 旧 service worker，保证产物来自本次构建
        # （stale sw.js / swe-worker-* 会把浏览器钉在旧 app shell 上）。
        for rel in ("app/.next", "app/public/vendor", "app/public/sw.js"):
            remove_tree(os.path.join(source, rel))
        for stale in glob.glob(os.path.join(source, "app", "public", "swe-worker-*.js")):
            remove_tree(stale)

        if no_install:
            if not has_node_modules(source):
                raise SourceError("--no-install 但 node_modules 不完整；请先 pnpm install")
            log("--no-install：跳过 pnpm install")
        else:
            pnpm = find_tool(["pnpm"], "PNPM")
            # 不强行指定 --store-dir：pnpm 会复用 node_modules/.modules.yaml
            # 里记录的 store；指定一个当前进程无权访问的 store 反而会让
            # SQLite 报 "unable to open database file"（受限 token 下实测）。
            run([pnpm, "install", "--frozen-lockfile"], source, env=env)

        pnpm = find_tool(["pnpm"], "PNPM")
        script_flags = ["--config.verify-deps-before-run=false"]
        run([pnpm] + script_flags + ["--filter", FILTER, "setup-vendors"],
            source, env=env)
        # 清掉旧导出，避免 build 失败时把上次的 out/ 当成成功产物
        remove_tree(os.path.join(source, "app", "out"))
        run([pnpm] + script_flags + ["--filter", FILTER, "build-web-static"],
            source, env=env)

        app_out = os.path.join(source, "app", "out")
        if not os.path.isdir(app_out):
            raise BuildError("next build 未产出 app/out/（output: export 没生效？）")

        # 复制到目标目录（先写临时目录，成功后再替换，避免半成品）
        out = os.path.abspath(out)
        staging = out + ".tmp"
        if os.path.isdir(staging):
            shutil.rmtree(staging)
        shutil.copytree(app_out, staging)
        write_runtime_config(staging)
        verify_output(staging)
        if os.path.isdir(out):
            shutil.rmtree(out)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        os.replace(staging, out)

        elapsed = time.time() - started
        size = dir_size(out)
        files = sum(len(f) for _, _, f in os.walk(out))
        log("done in %.1fs: %s (%.1f MB, %d files)" % (
            elapsed, out, size / (1024 * 1024), files))
    finally:
        if applied and not keep_changes:
            restore_source(source)
        elif applied:
            log("--keep-changes：保留 MyReader 工作树上的 patch（记得手动还原）")


def write_runtime_config(out: str) -> None:
    """静态导出没有 route handler；生成同源 base 配置的 runtime-config.js。

    HTML 会实际加载这个文件；api/node base 为空字符串让 getBaseUrl() /
    getNodeBaseUrl() 落回同源 `/api`，不会请求 web.mybooks.top/node.mybooks.top。
    """
    payload = json.dumps({"apiBaseUrl": "", "nodeBaseUrl": ""})
    script = "window.__MYBOOKS_RUNTIME_CONFIG=%s;\n" % payload
    with open(os.path.join(out, "runtime-config.js"), "w", encoding="utf-8",
              newline="\n") as f:
        f.write(script)


def verify_output(out: str) -> None:
    missing = [name for name in REQUIRED_FILES
               if not os.path.exists(os.path.join(out, name))]
    if missing:
        raise BuildError("静态产物缺少：%s" % ", ".join(missing))
    for rel, pattern in REQUIRED_GLOBS:
        directory = os.path.join(out, rel)
        if not os.path.isdir(directory) or not any(
                n.endswith(pattern.lstrip("*")) for n in os.listdir(directory)):
            raise BuildError("静态产物缺少 %s/%s" % (rel, pattern))
    for dirpath, _dirnames, filenames in os.walk(out):
        if "sw.js" in filenames or "sw.js.map" in filenames:
            raise BuildError(
                "静态产物含 stale service worker：%s（嵌入式阅读器禁用 PWA）"
                % os.path.join(dirpath, "sw.js"))
        for name in filenames:
            if name.startswith("swe-worker-"):
                raise BuildError(
                    "静态产物含 stale swe-worker：%s" % os.path.join(dirpath, name))
    open_html = os.path.join(out, "readerx", "open.html")
    with open(open_html, "r", encoding="utf-8", errors="replace") as f:
        html = f.read()
    if "/_next/static/" not in html:
        raise BuildError("readerx/open.html 没有引用 /_next/static（构建异常）")
    if "/runtime-config.js" not in html:
        raise BuildError(
            "readerx/open.html 没有加载 runtime-config.js；"
            "客户端会回退到厂商 SaaS base URL，检查 patch 0003/0005")
    with open(os.path.join(out, "runtime-config.js"), "r",
              encoding="utf-8", errors="replace") as f:
        runtime_config = f.read()
    if '"apiBaseUrl": ""' not in runtime_config or '"nodeBaseUrl": ""' not in runtime_config:
        raise BuildError(
            "runtime-config.js 未把 apiBaseUrl/nodeBaseUrl 固定为空（同源回退）")


def dir_size(path: str) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return total


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", default=DEFAULT_SOURCE,
                        help="MyReader git 克隆（默认 %(default)s）")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="静态产物输出目录（默认 %(default)s）")
    parser.add_argument("--no-install", action="store_true",
                        help="跳过 pnpm install（node_modules 已就绪时快速重跑）")
    parser.add_argument("--keep-changes", action="store_true",
                        help="构建后不还原 fallback patch（调试用）")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        build(os.path.abspath(args.source), args.out, args.no_install,
              args.keep_changes)
        return 0
    except SourceError as exc:
        log("SOURCE ERROR: %s" % exc)
        return 2
    except BuildError as exc:
        log("BUILD ERROR: %s" % exc)
        return 3
    except KeyboardInterrupt:
        log("interrupted")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
