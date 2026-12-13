# -*- coding: utf-8 -*-
"""构建标记（desktop-build.json）回归：页脚版本号不能固定成 v0.0.1。"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tools import build_backend  # noqa: E402


def _clone_with_release_notes(tmp_path, first_line):
    clone = tmp_path / "mybooks"
    clone.mkdir()
    (clone / "release_notes.txt").write_text(first_line + "\n", encoding="utf-8")
    return str(clone)


def test_release_version_parses_release_notes(tmp_path):
    clone = _clone_with_release_notes(tmp_path, "<b>Rev: v4.8.1</b><br/>")
    assert build_backend._release_version(clone) == "v4.8.1"


def test_release_version_missing_file(tmp_path):
    assert build_backend._release_version(str(tmp_path)) == ""


def test_mybooks_build_info_uses_release_and_commit(tmp_path, monkeypatch):
    clone = _clone_with_release_notes(tmp_path, "<b>Rev: v4.8.1</b><br/>")
    monkeypatch.setattr(build_backend, "_git_short_commit", lambda c: "b73528d1")
    info = build_backend.mybooks_build_info(clone)
    # 页脚显示为服务器版同一个版本号，commit 只留作标记
    assert info["mybooks_version"] == "v4.8.1"
    assert info["mybooks_release"] == "v4.8.1"
    assert info["mybooks_commit"] == "b73528d1"


def test_mybooks_build_info_without_release_uses_commit(tmp_path, monkeypatch):
    clone = tmp_path / "empty"
    clone.mkdir()
    monkeypatch.setattr(build_backend, "_git_short_commit", lambda c: "abc1234")
    info = build_backend.mybooks_build_info(str(clone))
    assert info["mybooks_version"] == "abc1234"
    assert info["mybooks_release"] == ""


def test_write_build_info(tmp_path, monkeypatch):
    monkeypatch.setattr(build_backend, "REPO", str(tmp_path))
    dist_root = tmp_path / "dist" / "mybooks-backend"
    (dist_root / "_internal").mkdir(parents=True)
    info = {"schema": 1, "mybooks_version": "v4.8.1"}
    assert build_backend.write_build_info(str(dist_root), info) == "v4.8.1"
    for path in (tmp_path / "build" / "desktop-build.json",
                 dist_root / "_internal" / "desktop-build.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["mybooks_version"] == "v4.8.1"
    # 取不到版本时不写，并清掉旧标记（运行时继续用上游 webserver/version.py）
    assert build_backend.write_build_info(str(dist_root), {}) == ""
    assert not (tmp_path / "build" / "desktop-build.json").exists()
    assert not (dist_root / "_internal" / "desktop-build.json").exists()


def test_copy_release_assets(tmp_path):
    clone = _clone_with_release_notes(tmp_path, "<b>Rev: v4.8.1</b><br/>")
    (tmp_path / "mybooks" / "thanks_to.txt").write_text("A, B", encoding="utf-8")
    dist_root = tmp_path / "dist" / "mybooks-backend"
    app_dist = dist_root / "_internal" / "app" / "dist"
    (app_dist / "static").mkdir(parents=True)
    (app_dist / "index.html").write_text("<html></html>", encoding="utf-8")
    resources = dist_root / "_internal" / "webserver" / "resources"
    resources.mkdir(parents=True)

    copied = build_backend.copy_release_assets(clone, str(dist_root))
    assert copied == ["release_notes.txt", "thanks_to.txt"]
    for root in (app_dist / "static", resources / "static"):
        assert (root / "release_notes.txt").is_file()
        assert (root / "thanks_to.txt").is_file()


def test_copy_release_assets_skips_missing_frontend(tmp_path):
    clone = _clone_with_release_notes(tmp_path, "<b>Rev: v4.8.1</b><br/>")
    dist_root = tmp_path / "dist" / "mybooks-backend"
    resources = dist_root / "_internal" / "webserver" / "resources"
    resources.mkdir(parents=True)
    copied = build_backend.copy_release_assets(clone, str(dist_root))
    assert copied == ["release_notes.txt"]
    # 未构建前端时不创建半成品 app/dist，避免抢在 resources 前面被选中
    assert not (dist_root / "_internal" / "app" / "dist").exists()
    assert (resources / "static" / "release_notes.txt").is_file()
