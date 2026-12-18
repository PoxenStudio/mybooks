# -*- coding: utf-8 -*-
"""desktop/installer/fetch_vendor.py 与 stage_release 许可复制单测。"""
import importlib.util
import io
import os
import tarfile
from types import SimpleNamespace

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_python_asset_mapping_and_sha256():
    fv = _load("desktop_fetch_vendor", os.path.join("installer", "fetch_vendor.py"))
    expected = {
        ("darwin", "arm64"): "cpython-3.13.18+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz",
        ("darwin", "x86_64"): "cpython-3.13.18+20261215-x86_64-apple-darwin-install_only_stripped.tar.gz",
        ("linux", "x86_64"): "cpython-3.13.18+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
        ("linux", "aarch64"): "cpython-3.13.18+20261215-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz",
    }
    for (plat, machine), asset in expected.items():
        assert fv.python_asset_name(plat, machine) == asset
        assert len(fv.SHA256[asset]) == 64
        url = fv.python_asset_url(asset)
        assert "%2B" in url
        assert fv._asset_name(url) == asset
    with pytest.raises(SystemExit):
        fv.python_asset_name("win32", "amd64")
    with pytest.raises(SystemExit):
        fv.python_asset_name("linux", "mips")


def _make_tar(path, entries):
    with tarfile.open(path, "w:gz") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))


def test_fetch_tool_python_extracts_and_copies_licenses(tmp_path, monkeypatch):
    fv = _load("desktop_fetch_vendor", os.path.join("installer", "fetch_vendor.py"))
    asset = fv.python_asset_name("linux", "x86_64")
    monkeypatch.setattr(fv, "python_asset_name", lambda plat=None, machine=None: asset)
    stage = tmp_path / "stage"
    work = tmp_path / "work"
    stage.mkdir()
    work.mkdir()
    seen = {}

    def fake_download(url, out_file, mirrors=()):
        seen["url"] = url
        _make_tar(out_file, {
            "python/bin/python3": b"#!/bin/sh\n",
            "python/lib/python3.13/LICENSE.txt": b"PSF",
            "python/lib/python3.13/site-packages/pip-26.3.1.dist-info/licenses/LICENSE.txt": b"MIT",
            "python/lib/python3.13/site-packages/pip-26.3.1.dist-info/licenses/src/pip/_vendor/x/LICENSE": b"VENDOR",
        })
        return "f" * 64

    def fake_run(argv, **kwargs):
        seen.setdefault("commands", []).append(list(argv))
        if "-m" in argv and "pip" in argv:
            return SimpleNamespace(stdout="pip 26.3.1 from fake\n", returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    monkeypatch.setattr(fv, "download", fake_download)
    monkeypatch.setattr(fv.subprocess, "run", fake_run)
    info = fv.fetch_tool_python(str(stage), str(work))
    assert (stage / "tool-python" / "bin" / "python3").is_file()
    assert (stage / "licenses" / "PYTHON-LICENSE.txt").read_bytes() == b"PSF"
    assert (stage / "licenses" / "PIP-LICENSES" / "LICENSE.txt").read_bytes() == b"MIT"
    assert (stage / "licenses" / "PIP-LICENSES" / "src" / "pip" / "_vendor" /
            "x" / "LICENSE").is_file()
    assert "pip 26.3.1" in info
    assert "psf:" not in info
    assert seen["url"].endswith("%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz")
    assert any("-m" in cmd and "pip" in cmd for cmd in seen["commands"])
    assert any("import ssl, sqlite3" in " ".join(cmd) for cmd in seen["commands"])


def test_stage_release_copies_license_directories(tmp_path):
    stage_release = _load(
        "desktop_stage_release", os.path.join("tools", "stage_release.py"))
    vendor_licenses = tmp_path / "vendor_licenses"
    (vendor_licenses / "PIP-LICENSES" / "src").mkdir(parents=True)
    (vendor_licenses / "PYTHON-LICENSE.txt").write_text("psf", encoding="utf-8")
    (vendor_licenses / "PIP-LICENSES" / "LICENSE.txt").write_text("mit", encoding="utf-8")
    (vendor_licenses / "PIP-LICENSES" / "src" / "x.txt").write_text("x", encoding="utf-8")
    dst = tmp_path / "dst"
    dst.mkdir()
    stage_release._copy_license_tree(str(vendor_licenses), str(dst))
    assert (dst / "PYTHON-LICENSE.txt").read_text(encoding="utf-8") == "psf"
    assert (dst / "PIP-LICENSES" / "LICENSE.txt").read_text(encoding="utf-8") == "mit"
    assert (dst / "PIP-LICENSES" / "src" / "x.txt").is_file()
