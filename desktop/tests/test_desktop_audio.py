# -*- coding: utf-8 -*-
"""桌面端有声书适配：worker 命令重写、TXT→EPUB 缓存。"""
import concurrent.futures
import os
import sys
import time
import types
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))

import desktop_audio  # noqa: E402


def _write_fake_epub(path):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", "<container/>")


def test_rewrite_worker_command_frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    cmd = ["python3", "C:/app/webserver/epub_to_audio/main.py",
           "--tts", "edge", "book.epub", "out"]
    rewritten = desktop_audio.rewrite_worker_command(cmd)
    assert rewritten[0] == sys.executable
    assert rewritten[1] == "--epub-to-audio-worker"
    assert rewritten[2] == "C:/app/webserver/epub_to_audio/main.py"
    assert rewritten[3:] == ["--tts", "edge", "book.epub", "out"]


def test_rewrite_worker_command_dev(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    cmd = ["python3", "C:/app/webserver/epub_to_audio/main.py", "--tts", "edge"]
    rewritten = desktop_audio.rewrite_worker_command(cmd)
    assert rewritten == [sys.executable,
                         "C:/app/webserver/epub_to_audio/main.py",
                         "--tts", "edge"]


def test_rewrite_ignores_unrelated_commands():
    cmd = ["ffmpeg", "-i", "a.mp3", "b.wav"]
    assert desktop_audio.rewrite_worker_command(cmd) is cmd


def test_txt_conversion_is_serialized_per_book(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    calibre = tmp_path / "calibre"
    calibre.mkdir()
    (calibre / "ebook-convert.exe").write_bytes(b"MZ")
    txt = tmp_path / "book.txt"
    txt.write_text("hello", encoding="utf-8")
    layout = types.SimpleNamespace(data_dir=str(data_dir), calibre_dir=str(calibre))
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        time.sleep(0.15)
        _write_fake_epub(cmd[2])
        return types.SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(desktop_audio.subprocess, "run", fake_run)
    book = {"id": 77, "fmt_txt": str(txt)}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda _: desktop_audio._reader_epub_path(layout, book), range(2)))
    assert results[0] == results[1]
    assert len(calls) == 1


def test_calibre_child_env_strips_pyinstaller_markers(monkeypatch):
    monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "1")
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", "junk")
    monkeypatch.setenv("PYTHONPATH", "junk")
    env = desktop_audio._calibre_child_env()
    assert "_PYI_PARENT_PROCESS_LEVEL" not in env
    assert "_PYI_ARCHIVE_FILE" not in env
    assert "PYTHONPATH" not in env
    assert env["PYTHONUTF8"] == "1"


def test_calibre_child_env_falls_back_to_data_tmp(tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    cfg = tmp_path / "data" / "calibre-config"
    cfg.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(blocker))
    monkeypatch.setenv("TMP", str(blocker))
    monkeypatch.setenv("CALIBRE_CONFIG_DIRECTORY", str(cfg))
    env = desktop_audio._calibre_child_env()
    assert env["TEMP"].endswith("calibre-tmp")
    assert os.path.isdir(env["TEMP"])


def test_txt_to_epub_reuses_generated_file(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    calibre = tmp_path / "calibre"
    calibre.mkdir()
    # _reader_epub_path only checks that the converter exists; subprocess.run
    # is replaced below.
    (calibre / "ebook-convert.exe").write_bytes(b"MZ")
    txt = tmp_path / "book.txt"
    txt.write_text("hello", encoding="utf-8")
    layout = types.SimpleNamespace(data_dir=str(data_dir), calibre_dir=str(calibre))
    book = {"id": 7, "fmt_txt": str(txt)}

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        target = cmd[2]
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _write_fake_epub(target)
        return types.SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(desktop_audio.subprocess, "run", fake_run)
    first = desktop_audio._reader_epub_path(layout, book)
    second = desktop_audio._reader_epub_path(layout, book)
    assert first == second
    assert first.endswith("7.epub")
    assert os.path.isfile(first)
    assert len(calls) == 1


def test_txt_to_epub_failure_removes_partial_file(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    calibre = tmp_path / "calibre"
    calibre.mkdir()
    (calibre / "ebook-convert.exe").write_bytes(b"MZ")
    txt = tmp_path / "book.txt"
    txt.write_text("hello", encoding="utf-8")
    layout = types.SimpleNamespace(data_dir=str(data_dir), calibre_dir=str(calibre))
    book = {"id": 8, "fmt_txt": str(txt)}
    target = data_dir / "convert" / "txt-audio" / "8.epub"

    def fake_run(cmd, **kwargs):
        with open(cmd[2], "wb") as f:
            f.write(b"partial")
        return types.SimpleNamespace(returncode=1, stdout=b"boom")

    monkeypatch.setattr(desktop_audio.subprocess, "run", fake_run)
    try:
        desktop_audio._reader_epub_path(layout, book)
    except RuntimeError as exc:
        assert "ebook-convert" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")
    assert not target.exists()
    leftovers = list((data_dir / "convert" / "txt-audio").glob("*.epub"))
    assert leftovers == []


def test_txt_to_epub_replaces_corrupt_cached_file(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    calibre = tmp_path / "calibre"
    calibre.mkdir()
    (calibre / "ebook-convert.exe").write_bytes(b"MZ")
    txt = tmp_path / "book.txt"
    txt.write_text("hello", encoding="utf-8")
    out = data_dir / "convert" / "txt-audio"
    out.mkdir(parents=True)
    target = out / "9.epub"
    target.write_bytes(b"not-a-zip")

    def fake_run(cmd, **kwargs):
        _write_fake_epub(cmd[2])
        return types.SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(desktop_audio.subprocess, "run", fake_run)
    layout = types.SimpleNamespace(data_dir=str(data_dir), calibre_dir=str(calibre))
    result = desktop_audio._reader_epub_path(
        layout, {"id": 9, "fmt_txt": str(txt)})
    assert result == str(target)
    assert target.read_bytes().startswith(b"PK")
