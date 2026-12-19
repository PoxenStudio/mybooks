# -*- coding: utf-8 -*-
"""backend/desktop_env 单测（安装布局解析 / manual.py 生成 / 设置预装 / 建库判定）。"""
import os
import socket
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))

import desktop_env  # noqa: E402


def _touch(path, content=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    with open(path, mode) as f:
        f.write(content)


def _tool_python_rel():
    if os.name == "nt":
        return os.path.join("tool-python", "python.exe")
    return os.path.join("tool-python", "bin", "python3")


def _touch_tool_python(path):
    _touch(str(path), b"py")
    if os.name == "posix":
        os.chmod(str(path), 0o755)


def _make_frozen_tree(tmp_path):
    bundle = tmp_path / "bundle"
    app = tmp_path / "app"
    _touch(str(bundle / "shim" / "calibre" / "__init__.py"), "")
    _touch(str(bundle / "app" / "dist" / "index.html"), "<html></html>")
    _touch(str(bundle / "webserver" / "resources" / "index.html"), "<html></html>")
    _touch(str(bundle / "webserver" / "i18n" / "zh.json"), "{}")
    _touch(str(bundle / "system-plugins" / "cbz_meta_reader.zip"), b"zip")
    _touch(str(bundle / "fonts" / "Lato-Regular.ttf"), b"font")
    _touch(str(bundle / "myreader-static" / "readerx" / "open.html"), "<html></html>")
    _touch(str(app / "calibre" / "calibre-server.exe"), b"exe")
    _touch(str(app / "calibre" / "calibredb.exe"), b"exe")
    _touch(str(app / "ffmpeg" / "ffmpeg.exe"), b"exe")
    _touch(str(app / "backend" / "mybooks-backend.exe"), b"exe")
    _touch_tool_python(app / _tool_python_rel())
    return str(app), str(bundle)


def test_resolve_layout_frozen(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    data = tmp_path / "data"
    lib = r"C:\mb-short-lib"  # pytest tmp_path 往往超过 calibre 的 75 字符上限
    env = {
        "MYBOOKS_DATA_DIR": str(data),
        "MYBOOKS_LIBRARY": lib,
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.app_dir == os.path.abspath(app)
    assert layout.runtime_root == os.path.abspath(bundle)
    assert layout.shim_dir == os.path.abspath(os.path.join(bundle, "shim"))
    # Windows 大小写不敏感：portable 布局是 Calibre/，我们建的是 calibre/
    assert os.path.normcase(layout.calibre_dir) == os.path.normcase(
        os.path.abspath(os.path.join(app, "calibre")))
    assert layout.ffmpeg_dir == os.path.abspath(os.path.join(app, "ffmpeg"))
    assert layout.html_dir == os.path.abspath(os.path.join(bundle, "app", "dist"))
    assert layout.fonts_dir == os.path.abspath(os.path.join(bundle, "fonts"))
    assert layout.library_dir == os.path.abspath(str(lib))
    assert layout.system_plugins_dir == os.path.abspath(
        os.path.join(bundle, "system-plugins"))
    assert layout.myreader_static_dir == os.path.abspath(
        os.path.join(bundle, "myreader-static"))
    assert layout.tool_python == os.path.abspath(os.path.join(app, _tool_python_rel()))
    # 路径键全部是绝对路径
    settings = layout.managed_settings(install_pending=True)
    for key in ("html_path", "with_library", "user_database", "settings_path"):
        assert settings[key], key
    assert settings["user_database"].startswith("sqlite:///")
    # 静态层未启动（reader_available=False）必须回退到 app/dist 自带阅读器
    assert settings["EPUB_VIEWER"] == "epubjs.html"
    assert settings["PDF_READER"] == "pdfjs.html"
    # 静态层可用时默认 MyReader（EPUB/PDF/CBZ/FB2 同一个内嵌入口）
    reader_settings = layout.managed_settings(install_pending=True, reader_available=True)
    assert reader_settings["EPUB_VIEWER"] == "MyReader"
    assert reader_settings["PDF_READER"] == "MyReader"
    assert settings["static_url_prefix"] == "/__mybooks_static__/"


def test_resolve_layout_tool_python_env_override(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    custom = tmp_path / "custom-python" / "python.exe"
    _touch_tool_python(custom)
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
        "MYBOOKS_TOOL_PYTHON": str(custom),
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == os.path.abspath(str(custom))


def test_resolve_layout_quoted_tool_python_override(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    custom = tmp_path / "quoted-python" / "python.exe"
    _touch_tool_python(custom)
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
        "MYBOOKS_TOOL_PYTHON": '"%s"' % custom,
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == os.path.abspath(str(custom))


def test_resolve_layout_invalid_tool_python_override_falls_back(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
        "MYBOOKS_TOOL_PYTHON": str(tmp_path / "missing-python.exe"),
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == os.path.abspath(
        os.path.join(app, _tool_python_rel()))


def test_resolve_layout_ignores_relative_tool_python_override(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
        "MYBOOKS_TOOL_PYTHON": "tool-python/python.exe",
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == os.path.abspath(
        os.path.join(app, _tool_python_rel()))


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable bit check")
def test_resolve_layout_ignores_non_executable_tool_python(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    custom = tmp_path / "nonexec-python"
    _touch(str(custom), b"x")
    os.chmod(str(custom), 0o644)
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
        "MYBOOKS_TOOL_PYTHON": str(custom),
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == os.path.abspath(
        os.path.join(app, _tool_python_rel()))


def test_resolve_layout_tool_python_meipass_fallback(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    os.remove(os.path.join(app, _tool_python_rel()))
    bundled = os.path.join(bundle, _tool_python_rel())
    _touch_tool_python(bundled)
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == os.path.abspath(bundled)


def test_resolve_layout_without_bundled_tool_python(tmp_path):
    app, bundle = _make_frozen_tree(tmp_path)
    os.remove(os.path.join(app, _tool_python_rel()))
    env = {
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
    }
    layout = desktop_env.resolve_layout(
        environ=env, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    assert layout.tool_python == ""


def test_resolve_layout_dev_tool_python_override(tmp_path):
    clone = tmp_path / "clone"
    (clone / "webserver" / "resources").mkdir(parents=True)
    (clone / "webserver" / "i18n").mkdir(parents=True)
    html = tmp_path / "html"
    html.mkdir()
    _touch(str(html / "index.html"), "<html></html>")
    shim = tmp_path / "shim"
    (shim / "calibre").mkdir(parents=True)
    calibre = tmp_path / "calibre"
    calibre.mkdir()
    _touch(str(calibre / ("calibre-server.exe" if os.name == "nt" else "calibre-server")), b"x")
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.mkdir()
    _touch(str(ffmpeg / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")), b"x")
    custom = tmp_path / "custom-python" / "python.exe"
    _touch_tool_python(custom)
    env = {
        "MYBOOKS_CLONE": str(clone),
        "MYBOOKS_SHIM": str(shim),
        "MYBOOKS_HTML_DIR": str(html),
        "MYBOOKS_CALIBRE_DIR": str(calibre),
        "MYBOOKS_FFMPEG_DIR": str(ffmpeg),
        "MYBOOKS_DATA_DIR": str(tmp_path / "data"),
        "MYBOOKS_LIBRARY": r"C:\mb-short-lib",
        "MYBOOKS_TOOL_PYTHON": str(custom),
    }
    layout = desktop_env.resolve_layout(environ=env, frozen=False)
    assert layout.tool_python == os.path.abspath(str(custom))


def test_search_calibre_and_ffmpeg_accept_posix_names(tmp_path):
    calibre = tmp_path / "calibre"
    calibre.mkdir()
    (calibre / "calibre-server").write_bytes(b"")
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.mkdir()
    (ffmpeg / "ffmpeg").write_bytes(b"")
    assert desktop_env._search_calibre(str(tmp_path)) == os.path.abspath(str(calibre))
    assert desktop_env._search_ffmpeg(str(ffmpeg)) == os.path.abspath(str(ffmpeg))


def test_calibre_tool_prefers_existing_name(tmp_path):
    tool = tmp_path / "calibredb"
    tool.write_bytes(b"")
    layout = SimpleNamespace(calibre_dir=str(tmp_path))
    assert desktop_env.calibre_tool(layout, "calibredb") == str(tool)


def test_spa_fallback_allowed():
    assert desktop_env.spa_fallback_allowed("book/1")
    assert desktop_env.spa_fallback_allowed("/author/foo")
    # 分类/书系名常带点，不能按“带点”当静态文件拒绝
    assert desktop_env.spa_fallback_allowed("series/Vol.1")
    assert desktop_env.spa_fallback_allowed("series/Vol. 1")
    assert desktop_env.spa_fallback_allowed("tag/C++ Primer 5.1")
    assert not desktop_env.spa_fallback_allowed("read/1")
    assert not desktop_env.spa_fallback_allowed("readerx/open")
    assert not desktop_env.spa_fallback_allowed("api/read/1")
    assert not desktop_env.spa_fallback_allowed("get/extract/1")
    assert not desktop_env.spa_fallback_allowed("static/epubreader/missing")
    assert not desktop_env.spa_fallback_allowed("assets/app.js")
    assert not desktop_env.spa_fallback_allowed("_nuxt/11e7c2c.js")
    assert not desktop_env.spa_fallback_allowed("")
    assert not desktop_env.spa_fallback_allowed("foo/bar.js")
    assert not desktop_env.spa_fallback_allowed("foo/bar.woff2")


def test_disable_tornado_autoreload(monkeypatch):
    import tornado.autoreload

    calls = []
    monkeypatch.setattr(tornado.autoreload, "start", lambda *a, **k: calls.append(1))
    desktop_env.disable_tornado_autoreload()
    tornado.autoreload.start()
    assert calls == []  # 已替换成 no-op，不再启动文件监听/重启


def test_resolve_layout_defaults_to_install_dirs(tmp_path):
    """安装版默认 data/library 不需要用户填路径。"""
    app, bundle = _make_frozen_tree(tmp_path)
    layout = desktop_env.resolve_layout(
        environ={}, frozen=True,
        executable=os.path.join(app, "backend", "mybooks-backend.exe"),
        bundle_dir=bundle)
    if os.name == "nt":
        assert layout.data_dir == os.path.abspath(os.path.join(app, "data"))
    else:
        assert layout.data_dir == os.path.join(
            desktop_env._platform_data_base({}), "MyBooks")


def test_patch_cover_font_binds_runtime_default(tmp_path):
    """generate_cover 的 font_path 是 def 时绑定的：必须换掉类方法默认值。"""
    import types

    font = tmp_path / "HuiwenZhengKai.ttf"
    font.write_bytes(b"stub")
    docker_font = "/var/www/mybooks/app/dist/static/epubreader/assets/font/HuiwenZhengKai.ttf"

    class FakeGenerator:
        @classmethod
        def generate_cover(cls, title, author, width=1200, height=1600,
                           font_path=docker_font, bk_img_path=None,
                           no_graident=False, debug=False, use_library=True):
            return font_path

    module = types.SimpleNamespace(
        ImageGenerator=FakeGenerator, DEFAULT_FONT_PATH=docker_font)
    assert desktop_env.patch_cover_font(module, str(font)) is True
    assert FakeGenerator.generate_cover("t", "a") == str(font)
    assert FakeGenerator.generate_cover("t", "a", 64, 64) == str(font)
    assert FakeGenerator.generate_cover("t", "a", font_path="custom.ttf") == "custom.ttf"
    # 幂等：重复调用不叠加包装层
    assert desktop_env.patch_cover_font(module, str(font)) is True
    assert FakeGenerator.generate_cover("t", "a") == str(font)
    # 字体缺失时不改默认值（仍然能正常出封面，只是退回内置字体）
    assert desktop_env.patch_cover_font(
        types.SimpleNamespace(ImageGenerator=type("G", (), {
            "generate_cover": classmethod(lambda cls, *a, **k: k.get("font_path"))})),
        str(tmp_path / "missing.ttf")) is False


@pytest.mark.skipif(os.name != "nt", reason="安装目录布局只在 Windows 使用")
def test_default_dirs_follow_install_dir():
    app = r"C:\mb-short-app"
    assert desktop_env.default_data_dir({}, app_dir=app) == os.path.abspath(
        os.path.join(app, "data"))
    assert desktop_env.default_library_dir({}, app_dir=app) == os.path.abspath(
        os.path.join(app, "library"))


def test_default_dirs_use_user_data_dir_on_posix():
    if os.name == "nt":
        pytest.skip("POSIX 默认目录")
    assert desktop_env.default_data_dir({}) == os.path.join(
        desktop_env._platform_data_base({}), "MyBooks")
    assert desktop_env.default_library_dir({}) == os.path.join(
        os.path.expanduser("~"), "MyBooks Library")


@pytest.mark.skipif(os.name != "nt", reason="calibre 的 75 字符限制只在 Windows 生效")
def test_default_library_falls_back_when_install_path_too_long():
    # calibre 7.6 硬限制 < 75 字符；安装目录过长时退回用户主目录
    app = "C:\\" + "x" * 80
    lib = desktop_env.default_library_dir({"USERPROFILE": r"C:\Users\u"}, app_dir=app)
    assert lib == os.path.abspath(os.path.join(r"C:\Users\u", "MyBooks Library"))


def test_resolve_layout_missing_calibre(tmp_path):
    bundle = tmp_path / "bundle"
    _touch(str(bundle / "shim" / "calibre" / "__init__.py"), "")
    _touch(str(bundle / "app" / "dist" / "index.html"), "<html></html>")
    with pytest.raises(desktop_env.BootstrapError, match="calibre-server"):
        desktop_env.resolve_layout(
            environ={"MYBOOKS_DATA_DIR": str(tmp_path / "d"),
                     "MYBOOKS_LIBRARY": str(tmp_path / "l")},
            frozen=True,
            executable=str(tmp_path / "app" / "backend" / "b.exe"),
            bundle_dir=str(bundle))


def test_render_manual_settings_execable(tmp_path):
    settings = {"a": r"C:\x\y", "b": 1, "l": [1, 2]}
    path = desktop_env.write_manual_settings(str(tmp_path), settings)
    ns = {}
    exec(compile(open(path, encoding="utf-8").read(), path, "exec"), ns)
    assert ns["settings"] == settings


@pytest.mark.skipif(os.name != "nt", reason="calibre 的 75 字符限制只在 Windows 生效")
def test_validate_library_path_length():
    ok = "C:\\Users\\u\\MyBooks Library"
    desktop_env.validate_library_path(ok)  # 不抛
    with pytest.raises(desktop_env.BootstrapError):
        desktop_env.validate_library_path("C:\\" + "x" * 80)


def test_preload_settings_modules_isolation(tmp_path):
    _touch(str(tmp_path / "manual.py"),
           "settings = {'with_library': 'X'}\n")
    _touch(str(tmp_path / "auto.py"), "this is not python !!!\n")
    saved = {k: sys.modules.pop(k, None) for k in ("auto", "manual")}
    try:
        desktop_env.preload_settings_modules(str(tmp_path))
        assert sys.modules["manual"].settings["with_library"] == "X"
        assert sys.modules["auto"].settings == {}  # 坏配置 → 空（与上游 try/except 同）
        assert desktop_env.detect_installed(str(tmp_path)) is False
    finally:
        for key, mod in saved.items():
            sys.modules.pop(key, None)
            if mod is not None:
                sys.modules[key] = mod


def test_library_ready(tmp_path):
    assert not desktop_env._library_ready(str(tmp_path))
    db = tmp_path / "metadata.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE books (id INTEGER)")
    con.commit()
    con.close()
    assert desktop_env._library_ready(str(tmp_path))


def test_apply_env(tmp_path):
    layout = desktop_env.Layout(
        app_dir=str(tmp_path), data_dir=str(tmp_path / "data"),
        runtime_root=str(tmp_path), shim_dir=str(tmp_path / "shim"),
        calibre_dir=str(tmp_path / "calibre"), ffmpeg_dir=str(tmp_path / "ffmpeg"),
        html_dir=str(tmp_path), resource_dir=str(tmp_path),
        i18n_dir=str(tmp_path), system_plugins_dir=str(tmp_path),
        library_dir=str(tmp_path / "lib"), settings_dir=str(tmp_path / "settings"),
        log_dir=str(tmp_path / "logs"), tool_python=str(tmp_path / "py" / "python.exe"))
    env = {"PATH": r"C:\Windows"}
    desktop_env.apply_env(layout, env)
    assert env["SHIM_CALIBRE_BIN"] == layout.calibre_dir
    assert env["CALIBRE_CONFIG_DIRECTORY"].endswith("calibre-config")
    assert env["PATH"].startswith(layout.calibre_dir)
    assert env["PYTHONUTF8"] == "1"
    assert env["MYBOOKS_DESKTOP"] == "1"
    assert env["MYBOOKS_TOOL_PYTHON"] == layout.tool_python
    assert layout.tool_python not in env["PATH"]


def test_apply_env_omits_tool_python_when_unset(tmp_path):
    layout = desktop_env.Layout(
        app_dir=str(tmp_path), data_dir=str(tmp_path / "data"),
        runtime_root=str(tmp_path), shim_dir=str(tmp_path / "shim"),
        calibre_dir=str(tmp_path / "calibre"), ffmpeg_dir=str(tmp_path / "ffmpeg"),
        html_dir=str(tmp_path), resource_dir=str(tmp_path),
        i18n_dir=str(tmp_path), system_plugins_dir=str(tmp_path),
        library_dir=str(tmp_path / "lib"), settings_dir=str(tmp_path / "settings"),
        log_dir=str(tmp_path / "logs"))
    env = {"MYBOOKS_TOOL_PYTHON": "stale-value"}
    desktop_env.apply_env(layout, env)
    assert "MYBOOKS_TOOL_PYTHON" not in env


def test_install_child_process_job_noop_on_posix():
    if os.name == "nt":
        pytest.skip("POSIX only")
    assert desktop_env.install_child_process_job() is False


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object")
def test_install_child_process_job_kills_child_on_exit():
    code = (
        "import os, subprocess, sys\n"
        "sys.path.insert(0, %r)\n"
        "import desktop_env\n"
        "assert desktop_env.install_child_process_job()\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
        " stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,"
        " stderr=subprocess.DEVNULL)\n"
        "print(p.pid, flush=True)\n"
        "os._exit(0)\n"
    ) % os.path.join(REPO, "backend")
    result = subprocess.run(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    child_pid = int(result.stdout.decode("utf-8").strip().splitlines()[-1])
    deadline = time.time() + 8
    alive = True
    while time.time() < deadline:
        info = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % child_pid, "/FO", "CSV", "/NH"],
            capture_output=True, timeout=15)
        text = (info.stdout or b"").decode("utf-8", "replace")
        alive = str(child_pid) in text and "," in text
        if not alive:
            break
        time.sleep(0.2)
    assert not alive


def test_install_calibre_fonts(tmp_path):
    src = tmp_path / "fonts"
    src.mkdir()
    (src / "Lato-Regular.ttf").write_bytes(b"font-v1")
    (src / "OFL.txt").write_text("license", encoding="utf-8")
    (src / "SOURCE.txt").write_text("ignored", encoding="utf-8")
    data = tmp_path / "data"
    layout = SimpleNamespace(fonts_dir=str(src), data_dir=str(data))

    assert desktop_env.install_calibre_fonts(layout) == 2
    target = data / "calibre-config" / "fonts"
    assert (target / "Lato-Regular.ttf").read_bytes() == b"font-v1"
    assert (target / "OFL.txt").read_text(encoding="utf-8") == "license"
    assert not (target / "SOURCE.txt").exists()

    # 同一份字体不重复复制
    assert desktop_env.install_calibre_fonts(layout) == 0

    # 大小变化时覆盖
    (src / "Lato-Regular.ttf").write_bytes(b"font-v2-longer")
    assert desktop_env.install_calibre_fonts(layout) == 1
    assert (target / "Lato-Regular.ttf").read_bytes() == b"font-v2-longer"

    layout.fonts_dir = str(tmp_path / "missing")
    assert desktop_env.install_calibre_fonts(layout) == 0


def test_read_build_info(tmp_path):
    info = tmp_path / "desktop-build.json"
    info.write_text('{"mybooks_version": "v4.8.1"}', encoding="utf-8")
    layout = SimpleNamespace(runtime_root=str(tmp_path))
    assert desktop_env.read_build_info(layout)["mybooks_version"] == "v4.8.1"

    # 坏文件/缺失文件都不抛异常，返回空字典由调用方回退
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    assert desktop_env.read_build_info(
        layout, candidates=[str(bad), str(tmp_path / "missing.json")]) == {}
    # 前面的候选不存在时必须继续找后面的（开发运行 runtime_root 无标记、
    # desktop/build 有标记的场景）
    assert desktop_env.read_build_info(
        layout, candidates=[str(tmp_path / "missing.json"), str(info)]
    )["mybooks_version"] == "v4.8.1"


def test_apply_version_overrides_upstream_constant(tmp_path):
    (tmp_path / "desktop-build.json").write_text(
        '{"mybooks_version": "v4.8.1"}', encoding="utf-8")
    layout = SimpleNamespace(runtime_root=str(tmp_path))
    module = SimpleNamespace(VERSION="v0.0.1")
    label = desktop_env.apply_version(layout, version_module=module)
    assert label == "v4.8.1"
    assert module.VERSION == "v4.8.1"


def test_apply_version_keeps_default_without_info(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop_env, "build_info_candidates", lambda layout: [])
    layout = SimpleNamespace(runtime_root=str(tmp_path))
    module = SimpleNamespace(VERSION="v0.0.1")
    assert desktop_env.apply_version(layout, version_module=module) == "v0.0.1"
    assert module.VERSION == "v0.0.1"


def test_ensure_release_assets_dev(tmp_path, monkeypatch):
    clone = tmp_path / "mybooks"
    app_dist = clone / "app" / "dist"
    (app_dist / "static").mkdir(parents=True)
    (app_dist / "index.html").write_text("<html></html>", encoding="utf-8")
    (clone / "release_notes.txt").write_text("notes", encoding="utf-8")
    (clone / "thanks_to.txt").write_text("A, B", encoding="utf-8")
    layout = SimpleNamespace(runtime_root=str(clone), html_dir=str(app_dist))
    monkeypatch.setattr(desktop_env, "is_frozen", lambda: False)
    assert desktop_env.ensure_release_assets(layout) == [
        "release_notes.txt", "thanks_to.txt"]
    assert (app_dist / "static" / "release_notes.txt").read_text(encoding="utf-8") == "notes"


def test_ensure_release_assets_skips_frozen_or_other_html(tmp_path, monkeypatch):
    clone = tmp_path / "mybooks"
    app_dist = clone / "app" / "dist"
    app_dist.mkdir(parents=True)
    layout = SimpleNamespace(runtime_root=str(clone), html_dir=str(app_dist))
    (clone / "release_notes.txt").write_text("notes", encoding="utf-8")

    monkeypatch.setattr(desktop_env, "is_frozen", lambda: True)
    assert desktop_env.ensure_release_assets(layout) == []

    # html_dir 是 webserver/resources（未构建前端）时不往源码树写文件
    monkeypatch.setattr(desktop_env, "is_frozen", lambda: False)
    layout.html_dir = str(clone / "webserver" / "resources")
    assert desktop_env.ensure_release_assets(layout) == []
    assert not (clone / "webserver").exists()


def test_ensure_release_assets_requires_built_frontend(tmp_path, monkeypatch):
    clone = tmp_path / "mybooks"
    app_dist = clone / "app" / "dist"
    app_dist.mkdir(parents=True)
    (clone / "release_notes.txt").write_text("notes", encoding="utf-8")
    layout = SimpleNamespace(runtime_root=str(clone), html_dir=str(app_dist))
    monkeypatch.setattr(desktop_env, "is_frozen", lambda: False)
    # 没有 index.html = 前端没构建：不能凭空创建 app/dist
    assert desktop_env.ensure_release_assets(layout) == []
    assert not (app_dist / "static").exists()


def test_restore_site_icon_from_settings(tmp_path):
    logo = tmp_path / "logo"
    logo.mkdir()
    (logo / "favicon_3.ico").write_bytes(b"icon3")
    assert desktop_env.restore_site_icon(str(tmp_path), "favicon_3") is True
    assert (logo / "favicon.ico").read_bytes() == b"icon3"
    # favicon_0 / 空值 = 沿用当前图标；设置指向不存在的图标也不抛异常
    assert desktop_env.restore_site_icon(str(tmp_path), "favicon_0") is False
    assert desktop_env.restore_site_icon(str(tmp_path), "") is False
    assert desktop_env.restore_site_icon(str(tmp_path), "favicon_99") is False


def test_restore_site_icon_prefers_data_dir(tmp_path):
    html = tmp_path / "html"
    data = tmp_path / "data"
    (html / "logo").mkdir(parents=True)
    (data / "logo").mkdir(parents=True)
    (data / "logo" / "favicon_5.ico").write_bytes(b"from-data")
    assert desktop_env.restore_site_icon(str(html), "favicon_5", str(data)) is True
    assert (html / "logo" / "favicon.ico").read_bytes() == b"from-data"


def test_restore_user_avatars_from_data_dir(tmp_path):
    data = tmp_path / "data"
    html = tmp_path / "html"
    (data / "avatar").mkdir(parents=True)
    (html / "avatar").mkdir(parents=True)
    (data / "avatar" / "1.png").write_bytes(b"migrated")
    (html / "avatar" / "1.png").write_bytes(b"runtime-newer")
    (data / "avatar" / "2.png").write_bytes(b"restored")
    layout = SimpleNamespace(data_dir=str(data), html_dir=str(html))

    # 只补缺失文件；已存在的（运行期上传的）不覆盖
    assert desktop_env.restore_user_avatars(layout) == 1
    assert (html / "avatar" / "1.png").read_bytes() == b"runtime-newer"
    assert (html / "avatar" / "2.png").read_bytes() == b"restored"


def _layout_for_settings(tmp_path):
    library = tmp_path / "library"
    return desktop_env.Layout(
        app_dir=str(tmp_path),
        data_dir=str(tmp_path / "data"),
        runtime_root=str(tmp_path),
        shim_dir=str(tmp_path / "shim"),
        calibre_dir=str(tmp_path / "calibre"),
        ffmpeg_dir=str(tmp_path / "ffmpeg"),
        html_dir=str(tmp_path / "html"),
        resource_dir=str(tmp_path / "resources"),
        i18n_dir=str(tmp_path / "i18n"),
        system_plugins_dir=str(tmp_path / "plugins"),
        library_dir=str(library),
        settings_dir=str(tmp_path / "settings"),
        log_dir=str(tmp_path / "logs"),
    )


def test_managed_settings_respect_user_saved_options(tmp_path):
    layout = _layout_for_settings(tmp_path)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    auto = {
        "EPUB_VIEWER": "epubjs.html",
        "PDF_READER": "default",
        "AUTO_CHECKING_NEW_VERSION": True,
        "ENABLE_TOOLBOX_STORE": False,
        "scan_upload_path": str(inbox),
    }
    settings = layout.managed_settings(
        install_pending=False, reader_available=True, auto_settings=auto)
    # 用户保存过的键不能再写进 manual.py：manual 优先级高于 auto.py，
    # 每次启动写死会让设置页的修改在重启后复位。
    for key in auto:
        assert key not in settings, key
    # 布局路径仍然强制写入
    assert settings["with_library"] == layout.library_dir
    assert settings["settings_path"] == layout.settings_dir + os.sep

    # 用户尚未保存过这些选项时，继续提供桌面默认值
    fresh = layout.managed_settings(
        install_pending=False, reader_available=True, auto_settings={})
    assert fresh["EPUB_VIEWER"] == "MyReader"
    assert fresh["PDF_READER"] == "MyReader"
    assert fresh["AUTO_CHECKING_NEW_VERSION"] is True
    assert fresh["ENABLE_TOOLBOX_STORE"] is True
    assert fresh["scan_upload_path"] == os.path.join(layout.data_dir, "imports")
    # 用户主动关闭（auto.py 保存 False）必须保留为关闭
    off = layout.managed_settings(
        install_pending=False, reader_available=True,
        auto_settings={"AUTO_CHECKING_NEW_VERSION": False,
                       "ENABLE_TOOLBOX_STORE": False})
    assert "AUTO_CHECKING_NEW_VERSION" not in off
    assert "ENABLE_TOOLBOX_STORE" not in off

    # MyReader 静态层不可用时必须强制回退，即使 auto.py 保存的是 MyReader
    fallback = layout.managed_settings(
        install_pending=False, reader_available=False,
        auto_settings={"EPUB_VIEWER": "MyReader", "PDF_READER": "MyReader"})
    assert fallback["EPUB_VIEWER"] == "epubjs.html"
    assert fallback["PDF_READER"] == "pdfjs.html"


def test_managed_settings_only_installed_auto_still_injects_defaults(tmp_path):
    layout = _layout_for_settings(tmp_path)
    settings = layout.managed_settings(
        install_pending=False, reader_available=True,
        auto_settings={"installed": True, "site_title": "demo"})
    assert settings["EPUB_VIEWER"] == "MyReader"
    assert settings["PDF_READER"] == "MyReader"
    assert settings["AUTO_CHECKING_NEW_VERSION"] is True
    assert settings["ENABLE_TOOLBOX_STORE"] is True
    assert settings["scan_upload_path"] == os.path.join(layout.data_dir, "imports")


def test_managed_settings_rejects_stale_scan_upload_path(tmp_path):
    """旧 WSL2 容器自动落盘的 Docker 路径/失效旧目录不能当作桌面用户设置。"""
    layout = _layout_for_settings(tmp_path)
    for stale in ("/data/books/imports/", "/data/books/imports",
                  str(tmp_path / "missing-imports"), "relative/imports", None):
        settings = layout.managed_settings(
            install_pending=False, reader_available=True,
            auto_settings={"scan_upload_path": stale})
        assert settings["scan_upload_path"] == os.path.join(
            layout.data_dir, "imports"), stale


def test_managed_settings_reads_auto_settings_from_disk(tmp_path):
    layout = _layout_for_settings(tmp_path)
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir(parents=True)
    (settings_dir / "auto.py").write_text(
        "settings = {\n"
        "    'EPUB_VIEWER': 'epubjs.html',\n"
        "    'AUTO_CHECKING_NEW_VERSION': True,\n"
        "}\n",
        encoding="utf-8",
    )
    settings = layout.managed_settings(
        install_pending=False, reader_available=True)
    assert "EPUB_VIEWER" not in settings
    assert "AUTO_CHECKING_NEW_VERSION" not in settings
    # 未在 auto.py 中出现的键仍写入桌面默认值
    assert settings["PDF_READER"] == "MyReader"
    assert settings["scan_upload_path"] == os.path.join(layout.data_dir, "imports")


def test_read_auto_settings_and_detect_installed(tmp_path):
    assert desktop_env.read_auto_settings(str(tmp_path)) == {}
    assert desktop_env.detect_installed(str(tmp_path)) is False
    auto = tmp_path / "auto.py"
    auto.write_text(
        "settings = {'installed': True, 'EPUB_VIEWER': 'epubjs.html'}\n",
        encoding="utf-8",
    )
    data = desktop_env.read_auto_settings(str(tmp_path))
    assert data["installed"] is True
    assert data["EPUB_VIEWER"] == "epubjs.html"
    assert desktop_env.detect_installed(str(tmp_path)) is True
    auto.write_text("this is not python !!!\n", encoding="utf-8")
    assert desktop_env.read_auto_settings(str(tmp_path)) == {}
    assert desktop_env.detect_installed(str(tmp_path)) is False


def test_migrate_desktop_defaults_once(tmp_path):
    """旧版落盘的 False 一次性强制迁移为开启，之后 opt-out 保留。"""
    settings_dir = tmp_path / "settings"
    data_dir = tmp_path / "data"
    settings_dir.mkdir()
    auto = settings_dir / "auto.py"
    auto.write_text(
        "settings = {\n"
        "    'installed': True,\n"
        "    'site_title': 'demo',\n"
        "    'AUTO_CHECKING_NEW_VERSION': False,\n"
        "    'ENABLE_TOOLBOX_STORE': False,\n"
        "}\n"
        "\n# 由 MyBooks 迁移工具追加：auto 不是可用 locale\n"
        "if settings.get('site_language') in (None, '', 'auto'):\n"
        "    settings['site_language'] = 'zh'\n",
        encoding="utf-8",
    )
    assert desktop_env.migrate_desktop_defaults(str(settings_dir), str(data_dir)) is True
    saved = desktop_env.read_auto_settings(str(settings_dir))
    assert saved["AUTO_CHECKING_NEW_VERSION"] is True
    assert saved["ENABLE_TOOLBOX_STORE"] is True
    assert saved["installed"] is True
    assert saved["site_title"] == "demo"
    assert saved["site_language"] == "zh"
    text = auto.read_text(encoding="utf-8")
    assert "MyBooks 迁移工具追加" in text
    assert (data_dir / desktop_env.DESKTOP_DEFAULTS_MARKER).is_file()

    # 之后用户在设置页关闭：写回 auto.py 的 False 不再被翻回 True
    auto.write_text(
        "settings = {"
        "'AUTO_CHECKING_NEW_VERSION': False, "
        "'ENABLE_TOOLBOX_STORE': False}\n",
        encoding="utf-8",
    )
    assert desktop_env.migrate_desktop_defaults(str(settings_dir), str(data_dir)) is False
    again = desktop_env.read_auto_settings(str(settings_dir))
    assert again["AUTO_CHECKING_NEW_VERSION"] is False
    assert again["ENABLE_TOOLBOX_STORE"] is False


def test_migrate_desktop_defaults_skips_corrupt_auto_without_marker(tmp_path):
    settings_dir = tmp_path / "settings"
    data_dir = tmp_path / "data"
    settings_dir.mkdir()
    auto = settings_dir / "auto.py"
    auto.write_text("settings = {'AUTO_CHECKING_NEW_VERSION': False\n", encoding="utf-8")
    # auto.py 损坏时不写 marker，也不抛异常；修复后下次启动仍能迁移
    assert desktop_env.migrate_desktop_defaults(str(settings_dir), str(data_dir)) is False
    assert not (data_dir / desktop_env.DESKTOP_DEFAULTS_MARKER).exists()
    auto.write_text(
        "settings = {\n    'AUTO_CHECKING_NEW_VERSION': False,\n}\n",
        encoding="utf-8",
    )
    assert desktop_env.migrate_desktop_defaults(str(settings_dir), str(data_dir)) is True
    assert desktop_env.read_auto_settings(str(settings_dir))["AUTO_CHECKING_NEW_VERSION"] is True


def test_migrate_desktop_defaults_preserves_comment_and_handles_duplicates(tmp_path):
    settings_dir = tmp_path / "settings"
    data_dir = tmp_path / "data"
    settings_dir.mkdir()
    auto = settings_dir / "auto.py"
    auto.write_text(
        "# old default was 'AUTO_CHECKING_NEW_VERSION': False,\n"
        "settings = {\n"
        "    'AUTO_CHECKING_NEW_VERSION': False,\n"
        "    'AUTO_CHECKING_NEW_VERSION': False,\n"
        "}\n",
        encoding="utf-8",
    )
    assert desktop_env.migrate_desktop_defaults(str(settings_dir), str(data_dir)) is True
    text = auto.read_text(encoding="utf-8")
    assert "# old default was 'AUTO_CHECKING_NEW_VERSION': False," in text
    assert desktop_env.read_auto_settings(str(settings_dir))["AUTO_CHECKING_NEW_VERSION"] is True


def test_bind_address_handles_ipv4_and_ipv6():
    import socket

    assert desktop_env._bind_address("127.0.0.1") == (socket.AF_INET, "127.0.0.1")
    assert desktop_env._bind_address("0.0.0.0") == (socket.AF_INET, "0.0.0.0")
    assert desktop_env._bind_address("") == (socket.AF_INET, "127.0.0.1")
    assert desktop_env._bind_address("::1") == (socket.AF_INET6, "::1")
    assert desktop_env._bind_address("[::1]") == (socket.AF_INET6, "::1")
    assert desktop_env._bind_address("::") == (socket.AF_INET6, "::")


def test_bind_host_restricts_lan_until_installed():
    # 默认开启局域网后，安装完成前只监听本机，避免安装页被局域网抢先占用
    assert desktop_env.bind_host("0.0.0.0", True) == "127.0.0.1"
    assert desktop_env.bind_host("0.0.0.0", False) == "0.0.0.0"
    assert desktop_env.bind_host("127.0.0.1", True) == "127.0.0.1"
    assert desktop_env.bind_host("localhost", True) == "localhost"
    assert desktop_env.bind_host("::1", True) == "::1"
    assert desktop_env.bind_host("::", True) == "127.0.0.1"
    assert desktop_env.bind_host(" 0.0.0.0 ", True) == "127.0.0.1"
    assert desktop_env.bind_host("", False) == "127.0.0.1"
    assert desktop_env.bind_host("", True) == "127.0.0.1"


def test_pick_lan_ipv4_skips_unusable_addresses():
    assert desktop_env.pick_lan_ipv4([
        "127.0.0.1", "169.254.10.2", "fe80::1", "not-an-ip", "192.168.1.23",
    ]) == "192.168.1.23"
    assert desktop_env.pick_lan_ipv4([]) == ""
    assert desktop_env.pick_lan_ipv4(["127.0.0.1", "::1"]) == ""
    # 公网 / 运营商 CGNAT / Clash TUN(198.18/15) 都不能当 LAN 地址
    assert desktop_env.pick_lan_ipv4(
        ["8.8.8.8", "100.64.1.2", "198.18.0.1", "192.168.1.23"]
    ) == "192.168.1.23"
    # VPN/TUN/虚拟网卡即使带私网地址也要跳过
    assert desktop_env.pick_lan_ipv4([
        ("10.8.0.2", "WireGuard Tunnel"),
        ("198.18.0.1", "Mihomo"),
        ("192.168.5.185", "WLAN"),
    ]) == "192.168.5.185"
    assert desktop_env.pick_lan_ipv4([
        ("192.168.137.1", "vEthernet (WSL)"),
        ("192.168.56.1", "VirtualBox Host-Only Network"),
        ("192.168.5.185", "WLAN", False),
    ]) == ""


def test_detect_lan_ipv4_avoids_virtual_default_route(monkeypatch):
    # 默认路由走 VPN/TUN：route_ip 不在物理网卡列表里，应改选物理网卡地址
    monkeypatch.setattr(desktop_env, "_default_route_ipv4", lambda: "10.8.0.2")
    monkeypatch.setattr(
        desktop_env, "_psutil_lan_interfaces",
        lambda: [("192.168.5.185", "WLAN")],
    )
    assert desktop_env.detect_lan_ipv4() == "192.168.5.185"

    # 默认路由就是物理网卡地址：优先采用
    monkeypatch.setattr(desktop_env, "_default_route_ipv4", lambda: "192.168.5.55")
    monkeypatch.setattr(
        desktop_env, "_psutil_lan_interfaces",
        lambda: [("192.168.5.55", "WLAN"), ("192.168.5.185", "以太网")],
    )
    assert desktop_env.detect_lan_ipv4() == "192.168.5.55"


def test_detect_lan_ipv4_fallback_and_error_tolerance(monkeypatch):
    monkeypatch.setattr(desktop_env, "_default_route_ipv4", lambda: "")
    monkeypatch.setattr(desktop_env, "_psutil_lan_interfaces", lambda: [])
    monkeypatch.setattr(
        desktop_env.socket, "getaddrinfo",
        lambda *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.1", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.5.185", 0)),
        ],
    )
    assert desktop_env.detect_lan_ipv4() == "192.168.5.185"

    # getaddrinfo 抛非 OSError（超长 hostname 的 UnicodeError）也不能拖垮启动
    def boom(*args, **kwargs):
        raise UnicodeError("label too long")

    monkeypatch.setattr(desktop_env.socket, "getaddrinfo", boom)
    assert desktop_env.detect_lan_ipv4() == ""


def test_desktop_default_site_url_only_when_lan_enabled():
    ip = "192.168.1.23"
    # 只监听回环（未开局域网访问）时不下发，前端仍回退当前访问地址
    assert desktop_env.desktop_default_site_url("127.0.0.1", 8080, "http", lan_ip=ip) == ""
    assert desktop_env.desktop_default_site_url("127.0.0.2", 8080, "http", lan_ip=ip) == ""
    assert desktop_env.desktop_default_site_url("localhost", 8080, "http", lan_ip=ip) == ""
    assert desktop_env.desktop_default_site_url("::1", 8080, "http", lan_ip=ip) == ""
    assert desktop_env.desktop_default_site_url("[::1]", 8080, "http", lan_ip=ip) == ""
    assert desktop_env.desktop_default_site_url("::", 8080, "http", lan_ip=ip) == ""
    assert desktop_env.desktop_default_site_url("0.0.0.0", 8080, "http", lan_ip=ip) == "http://192.168.1.23:8080"
    assert desktop_env.desktop_default_site_url("0.0.0.0", 8443, "https", lan_ip=ip) == "https://192.168.1.23:8443"
    assert desktop_env.desktop_default_site_url("0.0.0.0", 8080, "http", lan_ip="2001:db8::1") == "http://[2001:db8::1]:8080"
    assert desktop_env.desktop_default_site_url("0.0.0.0", 8080, "http", lan_ip="") == ""
    # 指定具体绑定地址时直接使用该地址，不替换成其他网卡的探测结果
    assert desktop_env.desktop_default_site_url(
        "192.168.5.55", 8080, "http", lan_ip="192.168.5.185"
    ) == "http://192.168.5.55:8080"


def test_desktop_default_site_url_uses_detected_address(monkeypatch):
    monkeypatch.setattr(desktop_env, "detect_lan_ipv4", lambda: "10.0.0.8")
    assert desktop_env.desktop_default_site_url("0.0.0.0", 8080, "http") == "http://10.0.0.8:8080"
