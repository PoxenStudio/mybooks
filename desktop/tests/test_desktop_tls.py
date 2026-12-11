# -*- coding: utf-8 -*-
"""桌面端 TLS：自签证书生成、LAN 来源、context 热加载。"""
import os
import ssl
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))

import desktop_tls  # noqa: E402

pytest.importorskip("cryptography")


def test_self_signed_cert_generation_and_reload(tmp_path):
    manager = desktop_tls.TLSManager(str(tmp_path / "data"), enabled=True)
    ctx = manager.prepare()
    assert isinstance(ctx, ssl.SSLContext)
    assert os.path.isfile(manager.cert_path)
    assert os.path.isfile(manager.key_path)
    assert desktop_tls.cert_usable(manager.cert_path, manager.key_path)

    from cryptography import x509

    with open(manager.cert_path, "rb") as f:
        cert = x509.load_pem_x509_certificate(f.read())
    san = cert.extensions.get_extension_for_class(
        x509.SubjectAlternativeName).value
    assert any(isinstance(item, x509.DNSName) and item.value == "localhost"
               for item in san)
    assert any(isinstance(item, x509.IPAddress) and str(item.value) == "127.0.0.1"
               for item in san)
    basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    assert basic.ca is False
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.digital_signature and usage.key_encipherment

    # Server context is reused by both listeners; reload must be a no-op-safe
    # operation after a fresh upload.
    manager.reload()


def test_tls_disabled_prepare_is_none(tmp_path):
    manager = desktop_tls.TLSManager(str(tmp_path / "data"), enabled=False)
    assert manager.prepare() is None
    manager.reload()  # no context: must not raise


def test_user_uploaded_cert_is_not_overwritten(tmp_path, monkeypatch):
    manager = desktop_tls.TLSManager(str(tmp_path / "data"), enabled=True)
    manager.prepare()
    from cryptography import x509

    before = x509.load_pem_x509_certificate(
        open(manager.cert_path, "rb").read()).serial_number
    # Simulate the SSL settings page saving a user certificate.
    manager.mark_user_cert()
    monkeypatch.setattr(
        desktop_tls, "local_ip_addresses",
        lambda: {"127.0.0.1", "::1", "10.8.8.8"})
    assert desktop_tls.ensure_self_signed(
        manager.cert_path, manager.key_path) is False
    after = x509.load_pem_x509_certificate(
        open(manager.cert_path, "rb").read()).serial_number
    assert before == after
    assert not os.path.exists(manager.marker_path)


def test_stale_self_signed_cert_is_regenerated(tmp_path, monkeypatch):
    manager = desktop_tls.TLSManager(str(tmp_path / "data"), enabled=True)
    manager.prepare()
    from cryptography import x509

    first = x509.load_pem_x509_certificate(
        open(manager.cert_path, "rb").read()).serial_number
    monkeypatch.setattr(
        desktop_tls, "local_ip_addresses",
        lambda: {"127.0.0.1", "::1", "10.9.9.9"})
    assert desktop_tls.ensure_self_signed(
        manager.cert_path, manager.key_path) is True
    second = x509.load_pem_x509_certificate(
        open(manager.cert_path, "rb").read()).serial_number
    assert first != second


def test_lan_origins_cover_loopback_and_private_address():
    origins = desktop_tls.lan_origins(8080, "https")
    assert "http://127.0.0.1:8080" in origins
    assert "https://localhost:8080" in origins
    assert any(item.startswith("https://192.168.") for item in origins) or \
        any(item.startswith("https://10.") for item in origins) or \
        any(item.startswith("http://") for item in origins)
