# -*- coding: utf-8 -*-
"""监控导入 E2E：MonitorService 监听目录 → 放一本新 epub → 自动入库。

只在 Windows 联调启动器下运行（需要 mybooks 克隆 + shim 的 path-calibre 环境）：

  _spike-lib\\venv-win\\Scripts\\python.exe mybooks-desktop\\tools\\run_mybooks_tests_win.py \
      mybooks-desktop\\tests\\test_e2e_monitor_import.py -q

普通 `pytest mybooks-desktop/tests` 没有 webserver 与 calibre 通道，模块级
skip。测试用 test_main 夹具库（tests/library 的 6 本书副本），导入自造的
最小 EPUB（标题唯一，避免与夹具同名被并入格式）。
"""
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile

import pytest

if not os.environ.get("MYBOOKS_WIN_LAUNCHER"):
    pytest.skip("需要 Windows 联调启动器环境（MYBOOKS_WIN_LAUNCHER=1）",
                allow_module_level=True)

from tests.test_main import testdir  # noqa: E402
from webserver import main  # noqa: E402

TITLE = "监控导入 E2E 唯一书名"
AUTHOR = "E2E 作者"


def _write_epub(path, title=TITLE, author=AUTHOR):
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
        'unique-identifier="uid"><metadata '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title>%s</dc:title><dc:creator>%s</dc:creator>'
        '<dc:language>zh</dc:language>'
        '<dc:identifier id="uid">urn:uuid:6c1f0c1e-monitor-e2e</dc:identifier>'
        '</metadata><manifest><item id="c1" href="c1.xhtml" '
        'media-type="application/xhtml+xml"/></manifest>'
        '<spine><itemref idref="c1"/></spine></package>' % (title, author)
    )
    xhtml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>%s</title>'
        '</head><body><p>monitor e2e</p></body></html>' % title
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip",
                    compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/c1.xhtml", xhtml)


def _library_has_title(lib, title):
    try:
        con = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=5)
        try:
            row = con.execute("SELECT id FROM books WHERE title = ?",
                              (title,)).fetchone()
            return row[0] if row else None
        finally:
            con.close()
    except sqlite3.Error:
        return None


@pytest.fixture(scope="module")
def env():
    cases = os.path.join(testdir, "cases")
    lib = os.path.join(testdir, "library")
    shutil.copyfile(os.path.join(cases, "users.db"),
                    os.path.join(lib, "users.db"))
    shutil.copyfile(os.path.join(cases, "metadata.db"),
                    os.path.join(lib, "metadata.db"))
    for suffix in ("-wal", "-shm"):
        side = os.path.join(lib, "metadata.db" + suffix)
        if os.path.exists(side):
            os.remove(side)

    main.options.with_library = lib
    main.CONF["scan_upload_path"] = cases
    main.CONF["ALLOW_GUEST_PUSH"] = False
    main.CONF["ALLOW_GUEST_DOWNLOAD"] = False
    main.CONF["upload_path"] = "/tmp/"
    main.CONF["html_path"] = "/tmp/"
    main.CONF["settings_path"] = "/tmp/"
    main.CONF["progress_path"] = "/tmp/"
    main.CONF["extract_path"] = "/tmp/"
    main.CONF["nuxt_env_path"] = "/tmp/.env.text"
    main.CONF["installed"] = True
    main.CONF["INVITE_MODE"] = False
    main.CONF["user_database"] = "sqlite:///%s/library/users.db" % testdir
    main.make_app()

    watch = tempfile.mkdtemp(prefix="mybooks-monitor-e2e-")
    main.CONF["scan_upload_path"] = watch
    yield {"lib": lib, "watch": watch}

    from webserver.services.monitor_service import get_monitor_service
    get_monitor_service().stop()
    shutil.rmtree(watch, ignore_errors=True)
    _cleanup_imported_book(lib, TITLE)
    # 夹具库恢复为 cases 副本（与 test_main.setUpModule 口径一致）
    shutil.copyfile(os.path.join(cases, "metadata.db"),
                    os.path.join(lib, "metadata.db"))
    for suffix in ("-wal", "-shm"):
        side = os.path.join(lib, "metadata.db" + suffix)
        if os.path.exists(side):
            os.remove(side)


def _cleanup_imported_book(lib, title):
    try:
        con = sqlite3.connect(os.path.join(lib, "metadata.db"), timeout=5)
        try:
            row = con.execute("SELECT path FROM books WHERE title = ?",
                              (title,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        row = None
    if not row:
        return
    book_dir = os.path.join(lib, row[0].replace("/", os.sep))
    for _ in range(5):
        shutil.rmtree(book_dir, ignore_errors=True)
        if not os.path.exists(book_dir):
            break
        time.sleep(0.5)
    parent = os.path.dirname(book_dir)
    try:
        if os.path.isdir(parent) and not os.listdir(parent):
            os.rmdir(parent)
    except OSError:
        pass


def test_monitor_imports_dropped_epub(env):
    from webserver.services.monitor_service import get_monitor_service

    svc = get_monitor_service()
    svc.start()
    assert svc._running, "MonitorService 未启动（inotify_simple 或监控目录问题）"
    time.sleep(0.5)  # 等 watchdog observer 就绪

    target = os.path.join(env["watch"], "monitor-e2e.epub")
    _write_epub(target)

    deadline = time.time() + 120
    book_id = None
    while time.time() < deadline:
        book_id = _library_has_title(env["lib"], TITLE)
        if book_id:
            break
        time.sleep(1)
    assert book_id, ("监控导入超时：%s 未入库；库=%s"
                     % (TITLE, env["lib"]))

    # 等导入线程收尾（入库标题可见后，metadata.opf/封面等落盘仍可能在进行；
    # 过早清理会让后台线程把目录重建出来）。
    from webserver.services.scan_service import ScanService

    while time.time() < deadline:
        task = svc._active_task_thread
        if not ScanService.is_importing() and (task is None or not task.is_alive()):
            break
        time.sleep(0.5)
