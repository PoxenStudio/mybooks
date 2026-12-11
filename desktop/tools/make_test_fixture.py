# -*- coding: utf-8 -*-
"""生成 shim 写路径/桥接测试所需的合成夹具（CI 与本地均可跑）。

产物（默认工作区旁 `_spike-lib/`）：
  fixture-books/到灯塔去.epub      \\ 两个纯合成 EPUB（内容与文件名无关，
  fixture-books/吃吃白相相.epub    /  测试会覆盖元数据，不含版权内容）
  library76/                       6 本合成书（id 1..6，各含 EPUB）+ 自定义列
                                   #category(text) / #book_count(int)

测试里的 `_SRC = _spike-lib/library76`、`_EPUB1/2` 都指向这些产物；本脚本用
**目标 calibre 版本自己的 calibredb** 建库（CI 用解包出的 7.6），保证夹具库
schema 与待测 server 同版本。

用法：
  python tools/make_test_fixture.py --calibre-bin dist/vendor/calibre
"""
from __future__ import annotations

import argparse
import io
import os
import sqlite3
import subprocess
import sys
import time
import zipfile


HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEFAULT_SPIKE = os.path.join(os.path.dirname(REPO), "_spike-lib")


def _epub_bytes(title: str, author: str, uid: str) -> bytes:
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">urn:uuid:%s</dc:identifier>
    <dc:title>%s</dc:title>
    <dc:creator>%s</dc:creator>
    <dc:language>en</dc:language>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ch1" href="chapter.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
  </spine>
</package>
""" % (uid, title, author)
    nav = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>%s</title></head><body><nav epub:type="toc"><ol><li><a href="chapter.xhtml">Chapter</a></li></ol></nav></body>
</html>
""" % title
    chapter = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>%s</title></head>
<body><h1>%s</h1><p>%s</p></body></html>
""" % (title, title, author)
    container = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter.xhtml", chapter, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _calibredb(bin_dir: str) -> str:
    exe = os.path.join(bin_dir, "calibredb.exe" if os.name == "nt" else "calibredb")
    if os.path.isfile(exe):
        return exe
    return "calibredb"


def _env(cfg_dir: str, cache_dir: str, tmp_dir: str) -> dict:
    """calibre 子进程环境（白名单 + 私有 TEMP）。

    不直接继承完整 os.environ：本机实测带宿主代理/沙箱变量时 frozen calibredb
    会静默挂起；TEMP/TMP 也必须指到自建目录（沙箱下系统临时目录同样会挂）。
    """
    os.makedirs(cfg_dir, exist_ok=True)
    os.makedirs(cache_dir, exist_ok=True)
    os.makedirs(tmp_dir, exist_ok=True)
    env = {}
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC",
                "PATHEXT", "USERPROFILE", "HOMEDRIVE",
                "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
                "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
                "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
                "USERNAME", "USERDOMAIN", "COMPUTERNAME", "LOGONSERVER",
                "SESSIONNAME"):
        if key in os.environ:
            env[key] = os.environ[key]
    env["CALIBRE_CONFIG_DIRECTORY"] = cfg_dir
    env["CALIBRE_CACHE_DIRECTORY"] = cache_dir
    env["TEMP"] = tmp_dir
    env["TMP"] = tmp_dir
    env["PYTHONUTF8"] = "1"
    return env


def _ready_with_grace(ready, seconds=8.0):
    """进程收掉后 DB 锁/WAL 可能有短暂延迟，宽限几秒复查。"""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if ready():
            return True
        time.sleep(0.3)
    return False


def _run_until(bin_dir, args, env, ready, timeout=180, log_path=None):
    """跑 calibredb 直到 ready() 为真；calibredb 建库/写完后可能卡在 close，直接收掉。

    超时或正常退出后再检查一次 ready()：写入已提交、只是进程没退出/刚退出时
    读连接可能还撞锁；收掉进程后锁释放，结果才稳定可读。
    """
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000
    out = open(log_path, "wb") if log_path else subprocess.DEVNULL
    proc = None
    try:
        proc = subprocess.Popen([_calibredb(bin_dir)] + args,
                                stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, env=env, **kwargs)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if ready():
                return True
            if proc.poll() is not None:
                break
            time.sleep(0.5)
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
        if log_path:
            out.close()
    return _ready_with_grace(ready)


def _log_tail(path, limit=800):
    try:
        data = open(path, "rb").read()
        return data[-limit:].decode("utf-8", "replace")
    except OSError:
        return "(无日志)"


COLUMNS = (
    # 与 mybooks 启动时创建的自定义列同序同类型；test_ten_columns 依赖这个布局
    ("category", "Book Category", "text"),
    ("folder", "Book Folder", "text"),
    ("book_count", "Physical Book Count", "int"),
    ("book_type", "Book Type", "int"),
    ("location", "Location", "text"),
    ("ext_link", "External Link", "text"),
    ("dynamic_cover", "Dynamic Cover", "int"),
    ("translators", "Translator", "text"),
    ("catalog", "Catalog", "comments"),
)


def _books_count(lib: str):
    try:
        con = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=1)
        try:
            return con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return -1


def _has_label(lib: str, label: str) -> bool:
    try:
        con = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=5)
        try:
            return bool(con.execute(
                "SELECT 1 FROM custom_columns WHERE label=?", (label,)).fetchone())
        finally:
            con.close()
    except sqlite3.Error:
        return False


SEED_FIELDS = (
    ("#category", "测试分类甲"),
    ("#book_count", "3"),
    ("#book_type", "1"),
    ("#translators", "译甲&译乙"),
    ("tags", "测试标签"),
)
# test_sort_stable_desc 的真值锚点：[3,4,5] 晚于 [1,2,6]，组内按行序稳定
TIMESTAMP_GROUPS = (
    ("2020-01-01 00:00:00+00:00", (1, 2, 6)),
    ("2020-01-02 00:00:00+00:00", (3, 4, 5)),
)


def _custom_value(lib: str, label: str, book: int):
    try:
        con = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=1)
        try:
            row = con.execute("SELECT id FROM custom_columns WHERE label=?",
                              (label,)).fetchone()
            if not row:
                return None
            col_id = int(row[0])
            table = "custom_column_%d" % col_id
            cols = {r[1] for r in con.execute("PRAGMA table_info(%s)" % table)}
            if "book" in cols:
                # int/bool/datetime 列：custom_column_N(id, book, value)
                val = con.execute("SELECT value FROM %s WHERE book=?" % table,
                                  (book,)).fetchone()
            else:
                # text/series 等 normalized 列：值表 + books_custom_column_N_link
                link = "books_custom_column_%d_link" % col_id
                val = con.execute(
                    "SELECT cc.value FROM %s cc JOIN %s l ON l.value=cc.id "
                    "WHERE l.book=?" % (table, link), (book,)).fetchone()
            return val[0] if val else None
        finally:
            con.close()
    except sqlite3.Error:
        return None


def _seed_metadata(calibre_bin: str, lib: str, env: dict, out_root: str) -> None:
    args = ["--with-library", lib, "set_metadata", "1"]
    for key, value in SEED_FIELDS:
        args += ["--field", "%s:%s" % (key, value)]
    log_path = os.path.join(out_root, "make-fixture-seed.log")
    ok = _run_until(calibre_bin, args, env,
                    lambda: _custom_value(lib, "category", 1) == "测试分类甲",
                    timeout=180, log_path=log_path)
    if not ok:
        raise SystemExit("seed set_metadata 失败：%s" % _log_tail(log_path))
    # 时间戳 CLI 不可写：直接 UPDATE books；触发器会调用 title_sort()，
    # 注册一个纯 Python 替身（title 不变时触发器实际不更新任何行）。
    con = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=10)
    try:
        con.create_function("title_sort", 1, lambda t: t or "")
        for stamp, ids in TIMESTAMP_GROUPS:
            con.execute(
                "UPDATE books SET timestamp=? WHERE id IN (%s)"
                % ",".join(str(int(i)) for i in ids), (stamp,))
        con.commit()
    finally:
        con.close()


def make_fixture(calibre_bin: str, out_root: str) -> str:
    books_dir = os.path.join(out_root, "fixture-books")
    lib = os.path.join(out_root, "library76")
    os.makedirs(books_dir, exist_ok=True)
    paths = []
    for i in range(1, 7):
        path = os.path.join(books_dir, "fixture-%d.epub" % i)
        with open(path, "wb") as f:
            f.write(_epub_bytes("Fixture Book %d" % i, "Fixture Author %d" % i,
                                "00000000-0000-0000-0000-%012d" % i))
        paths.append(path)
    # 测试硬编码的两个文件名（内容仍是合成书）
    for name in ("到灯塔去.epub", "吃吃白相相.epub"):
        with open(os.path.join(books_dir, name), "wb") as f:
            f.write(_epub_bytes("Fixture", "Fixture Author",
                                "00000000-0000-0000-0000-000000000099"))
    env = _env(os.path.join(out_root, "test-calibre-config"),
               os.path.join(out_root, "test-calibre-cache"),
               os.path.join(out_root, "tmp"))
    if os.path.isfile(os.path.join(lib, "metadata.db")) and _books_count(lib) >= 6:
        pass
    else:
        if os.path.isdir(lib):
            import shutil
            shutil.rmtree(lib)
        os.makedirs(lib, exist_ok=True)
        print("[fixture] add 6 books ->", lib)
        log_path = os.path.join(out_root, "make-fixture-add.log")
        ok = _run_until(calibre_bin,
                        ["--with-library", lib, "add", "--duplicates"] + paths,
                        env, lambda: _books_count(lib) == 6, timeout=240,
                        log_path=log_path)
        if not ok:
            raise SystemExit("calibredb add 失败（books=%s）：%s"
                             % (_books_count(lib), _log_tail(log_path)))
    print("[fixture] ensure custom columns")
    for label, name, datatype in COLUMNS:
        if _has_label(lib, label):
            continue
        _run_until(calibre_bin,
                   ["--with-library", lib, "add_custom_column",
                    label, name, datatype], env,
                   lambda label=label: _has_label(lib, label),
                   timeout=180)
    missing = [label for label, _n, _d in COLUMNS if not _has_label(lib, label)]
    if missing:
        raise SystemExit("自定义列创建失败：%s" % missing)
    print("[fixture] seed book 1 fields + timestamps")
    _seed_metadata(calibre_bin, lib, env, out_root)
    print("[fixture] OK books=%d columns=%s dir=%s"
          % (_books_count(lib), ",".join(c[0] for c in COLUMNS), lib))
    return lib


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="build shim test fixture")
    parser.add_argument("--calibre-bin", default=os.environ.get("SHIM_CALIBRE_BIN", ""))
    parser.add_argument("--out", default=DEFAULT_SPIKE)
    args = parser.parse_args(argv)
    calibre_bin = os.path.abspath(args.calibre_bin) if args.calibre_bin else ""
    if calibre_bin and not os.path.isdir(calibre_bin):
        raise SystemExit("calibre bin 不存在：%s" % calibre_bin)
    make_fixture(calibre_bin, os.path.abspath(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
