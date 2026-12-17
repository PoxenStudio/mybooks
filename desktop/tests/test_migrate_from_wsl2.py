# -*- coding: utf-8 -*-
"""migrate-from-wsl2.ps1 的端到端冒烟测试（Windows + PowerShell）。

用合成数据目录验证旧版 WSL2 布局到桌面版布局的映射、非空目标保护、
-Force 备份和 -IncludeTools/-IncludeCache/-SkipAudios 行为。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows 桌面版")

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "tools" / "migrate-from-wsl2.ps1"


@pytest.fixture()
def short_library():
    """calibre 要求书库路径 < 75 字符；pytest 的 tmp_path 往往过长。"""
    root = Path(tempfile.mkdtemp(prefix="mbm-lib-", dir=tempfile.gettempdir()))
    try:
        yield root / "library"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _powershell() -> str:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        pytest.skip("找不到 PowerShell")
    return exe


def _make_sqlite(path: Path) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("create table demo (id integer primary key, name text)")
        con.execute("insert into demo(name) values ('x')")
        con.commit()
    finally:
        con.close()


def _make_old(root: Path, with_settings: bool = True, auto_content: str | None = None) -> Path:
    data = root / "old" / "data"
    books = data / "books"
    (books / "library").mkdir(parents=True)
    if with_settings:
        (books / "settings").mkdir()
    (books / "resources" / "author_avatar").mkdir(parents=True)
    (books / "logo").mkdir()
    (books / "audios" / "1").mkdir(parents=True)
    (books / "ssl").mkdir()
    (books / "upload").mkdir()
    (books / "imports" / "audiobooks").mkdir(parents=True)
    (books / "tools" / "demo" / "backend").mkdir(parents=True)
    (data / "sync" / "1").mkdir(parents=True)
    (data / "cache").mkdir()
    (data / "toolbox" / "demo").mkdir(parents=True)

    _make_sqlite(books / "library" / "metadata.db")
    _make_sqlite(books / "calibre-webserver.db")
    if with_settings:
        (books / "settings" / "auto.py").write_text(
            auto_content or "settings = {'installed': True, 'site_title': 'demo'}\n",
            encoding="utf-8",
        )
    (books / "resources" / "author_avatar" / "a.txt").write_text("avatar", encoding="utf-8")
    (books / "logo" / "default_cover.jpg").write_bytes(b"cover")
    (books / "audios" / "1" / "a.mp3").write_bytes(b"audio")
    (books / "ssl" / "ssl.crt").write_bytes(b"cert")
    (books / "upload" / "x.epub").write_bytes(b"upload")
    (books / "imports" / "audiobooks" / "y.mp3").write_bytes(b"import")
    (books / "tools" / "demo" / "backend" / "x.py").write_text("x = 1\n", encoding="utf-8")
    (data / "sync" / "1" / "reading.json").write_text("{}", encoding="utf-8")
    (data / "cache" / "c.jpg").write_bytes(b"cache")
    (data / "toolbox" / "demo" / "t.txt").write_text("tool", encoding="utf-8")
    return data


def _make_target(root: Path, name: str = "target") -> Path:
    app = root / name
    (app / "backend").mkdir(parents=True)
    (app / "MyBooks.exe").write_bytes(b"exe")
    (app / "backend" / "mybooks-backend.exe").write_bytes(b"exe")
    return app


def _run(
    app: Path,
    data: Path,
    library: Path,
    *extra: str,
    env: dict | None = None,
    pin_paths: bool = True,
) -> subprocess.CompletedProcess:
    cmd = [
        _powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
        "-Source", str(data),
        "-TargetAppDir", str(app),
        "-NoWslStop",
        "-SkipProcessCheck",
    ]
    if pin_paths:
        cmd += ["-DataDir", str(app / "data"), "-LibraryDir", str(library)]
    cmd += list(extra)
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=env)


def test_dry_run_writes_nothing(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path)
    app = _make_target(tmp_path)

    proc = _run(app, data, short_library, "-DryRun")

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (app / "data").exists()
    assert not short_library.exists()


def test_migrates_layout_and_refuses_overwrite(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path)
    app = _make_target(tmp_path)

    proc = _run(app, data, short_library)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    target_data = app / "data"
    assert (short_library / "metadata.db").is_file()
    assert (target_data / "calibre-webserver.db").read_bytes() == (data / "books" / "calibre-webserver.db").read_bytes()
    assert (target_data / "settings" / "auto.py").read_text(encoding="utf-8").startswith("settings")
    assert (target_data / "resources" / "author_avatar" / "a.txt").is_file()
    assert (target_data / "logo" / "default_cover.jpg").is_file()
    assert (target_data / "audios" / "1" / "a.mp3").is_file()
    assert (target_data / "ssl" / "ssl.crt").is_file()
    assert (target_data / "upload" / "x.epub").is_file()
    assert (target_data / "imports" / "audiobooks" / "y.mp3").is_file()
    assert (target_data / "sync" / "1" / "reading.json").is_file()
    # 默认不迁移 cache / tools / toolbox
    assert not (target_data / "cache").exists()
    assert not (target_data / "tools").exists()
    assert not (target_data / "toolbox").exists()

    rerun = _run(app, data, short_library)
    assert rerun.returncode == 2, rerun.stdout + rerun.stderr

    forced = _run(app, data, short_library, "-Force")
    assert forced.returncode == 0, forced.stdout + forced.stderr
    assert list(app.glob("data.pre-migrate-*"))
    assert list(short_library.parent.glob("library.pre-migrate-*"))


def test_optional_tools_cache_and_skip_audios(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path, with_settings=False)
    app = _make_target(tmp_path)

    proc = _run(app, data, short_library, "-IncludeTools", "-IncludeCache", "-SkipAudios")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    target_data = app / "data"
    assert (target_data / "tools" / "demo" / "backend" / "x.py").is_file()
    assert (target_data / "toolbox" / "demo" / "t.txt").is_file()
    assert (target_data / "cache" / "c.jpg").is_file()
    assert not (target_data / "audios").exists()
    # 旧版没有 auto.py 时写入最小安装标记，保证桌面版跳过安装页
    auto = (target_data / "settings" / "auto.py").read_text(encoding="utf-8")
    namespace: dict = {}
    exec(compile(auto, "auto.py", "exec"), namespace)
    assert namespace["settings"]["installed"] is True


def test_reads_paths_from_desktop_json(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path)
    app = _make_target(tmp_path)
    appdata = tmp_path / "appdata"
    config_dir = appdata / "top.mybooks.desktop"
    config_dir.mkdir(parents=True)
    # 故意用与回退路径 <app>\data 不同的目录，确保 desktop.json 真的被读取
    custom_data = tmp_path / "custom-data"
    (config_dir / "desktop.json").write_text(
        json.dumps({
            "dataDir": str(custom_data),
            "library": str(short_library),
            # 同一安装目录下的自定义路径：Tauri 壳按 installRoot 判定为可用
            "installRoot": str(app),
        }),
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["APPDATA"] = str(appdata)
    env.pop("MYBOOKS_DATA_DIR", None)
    env.pop("MYBOOKS_LIBRARY", None)

    proc = _run(app, data, short_library, env=env, pin_paths=False)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (short_library / "metadata.db").is_file()
    assert (custom_data / "calibre-webserver.db").is_file()
    assert not (app / "data" / "calibre-webserver.db").exists()


def test_ignores_config_from_other_install(short_library: Path) -> None:
    root = short_library.parent
    data = _make_old(root)
    # 用单字符目录名尽量缩短路径；默认书库要求 < 75 字符
    app = _make_target(root, "a")
    if len(str(app / "library")) >= 75:
        pytest.skip("临时路径过长，默认书库会回退到用户目录")
    appdata = root / "appdata"
    config_dir = appdata / "top.mybooks.desktop"
    config_dir.mkdir(parents=True)
    old_data = root / "old-desktop-data"
    old_lib = root / "old-desktop-lib"
    (config_dir / "desktop.json").write_text(
        json.dumps({
            "dataDir": str(old_data),
            "library": str(old_lib),
            "installRoot": str(root / "other-install"),
        }),
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["APPDATA"] = str(appdata)
    env.pop("MYBOOKS_DATA_DIR", None)
    env.pop("MYBOOKS_LIBRARY", None)

    proc = _run(app, data, short_library, env=env, pin_paths=False)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    # 配置属于另一个安装：与 Tauri 壳一致，按本安装默认路径迁移
    assert (app / "data" / "calibre-webserver.db").is_file()
    assert (app / "library" / "metadata.db").is_file()
    assert not old_data.exists()
    assert not old_lib.exists()


def test_rewrites_auto_site_language(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(
        tmp_path,
        auto_content=(
            "settings = {'installed': True, 'site_language': 'auto', "
            "'AUTO_CHECKING_NEW_VERSION': True, "
            "'ENABLE_TOOLBOX_STORE': True, "
            "'scan_upload_path': '/data/books/imports/', "
            "'EPUB_VIEWER': 'MyReader'}\n"
        ),
    )
    app = _make_target(tmp_path)

    proc = _run(app, data, short_library)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    text = (app / "data" / "settings" / "auto.py").read_text(encoding="utf-8")
    assert "MyBooks 迁移工具追加" in text
    namespace: dict = {}
    exec(compile(text, "auto.py", "exec"), namespace)
    assert namespace["settings"]["site_language"] == "zh"
    # 旧容器落盘的路径/开关不清掉会盖掉桌面端默认值（导入目录失效、版本检查复活）
    assert "scan_upload_path" not in namespace["settings"]
    assert "AUTO_CHECKING_NEW_VERSION" not in namespace["settings"]
    assert "ENABLE_TOOLBOX_STORE" not in namespace["settings"]
    assert namespace["settings"]["EPUB_VIEWER"] == "MyReader"
    assert namespace["settings"]["installed"] is True


def test_refuses_old_data_inside_target(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path)
    app = _make_target(tmp_path)

    # 目标数据目录指到旧数据父目录：-Force 会先改名目标，把源目录一起搬走
    proc = _run(app, data, short_library, "-Force",
                "-DataDir", str(tmp_path / "old"), pin_paths=False)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    # 不断言中文输出：PowerShell 5.1 在无控制台的 CI runner 上可能按 ACP 输出
    assert (tmp_path / "old" / "data" / "books" / "library" / "metadata.db").is_file()


def test_retry_after_partial_copy(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path)
    app = _make_target(tmp_path)
    # 模拟上次迁移中断：目标非空、但没有 settings\auto.py
    (app / "data").mkdir()
    (app / "data" / "calibre-webserver.db").write_bytes(b"partial")

    proc = _run(app, data, short_library)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (app / "data" / "calibre-webserver.db").read_bytes() != b"partial"
    assert list(app.glob("data.pre-migrate-*"))


def test_refuses_junction_into_old_data(tmp_path: Path, short_library: Path) -> None:
    data = _make_old(tmp_path)
    app = _make_target(tmp_path)
    link = tmp_path / "jlink"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(tmp_path / "old" / "data")],
        capture_output=True, text=True)
    if created.returncode != 0:
        pytest.skip("无法创建 junction：%s" % (created.stdout + created.stderr))
    try:
        proc = _run(app, data, short_library, "-Force",
                    "-DataDir", str(link / "sub"), pin_paths=False)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert (tmp_path / "old" / "data" / "books" / "library" / "metadata.db").is_file()
    finally:
        try:
            os.rmdir(link)
        except OSError:
            pass
