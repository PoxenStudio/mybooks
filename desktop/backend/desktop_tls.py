# -*- coding: utf-8 -*-
"""桌面端 TLS：自签证书引导、Tornado 监听注入、证书热更新。

Docker 部署里 TLS 由 nginx 终止；桌面端没有 nginx，所以这里补上：
- 证书路径与上游设置页一致（``<data>/ssl/ssl.crt|key``），设置页上传后直接热加载；
- 开启 HTTPS 但没有任何证书时，自动生成覆盖 localhost/127.0.0.1/本机网卡的自签证书；
- 仅本机回环流量使用证书，Tauri WebView2 对该证书放行。
"""
from __future__ import annotations

import ipaddress
import os
import socket
import ssl
import tempfile
from datetime import datetime, timedelta, timezone


class TLSError(RuntimeError):
    pass


def _log_default(message: str) -> None:
    import sys

    sys.stderr.write("[tls] %s\n" % message)
    sys.stderr.flush()


def local_host_names() -> set:
    names = {"localhost"}
    try:
        host = socket.gethostname()
        if host:
            names.add(host)
    except OSError:
        pass
    return names


def local_ip_addresses() -> set:
    """本机所有可用于局域网访问的地址（IPv4/IPv6 全局与私网）。"""
    ips = {"127.0.0.1", "::1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            addr = info[4][0]
            if addr:
                ips.add(addr.split("%", 1)[0])
    except OSError:
        pass
    # 取默认路由地址：UDP connect 不会真的发包。
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.0.2.1", 9))
            ips.add(probe.getsockname()[0])
        finally:
            probe.close()
    except OSError:
        pass
    try:
        import psutil

        for addrs in psutil.net_if_addrs().values():
            for item in addrs:
                if item.family in (socket.AF_INET, socket.AF_INET6):
                    addr = (item.address or "").split("%", 1)[0]
                    if addr:
                        ips.add(addr)
    except Exception:
        pass
    return {ip for ip in ips if ip and not ip.startswith("169.254.")}


def cert_usable(cert_path: str, key_path: str) -> bool:
    if not (os.path.isfile(cert_path) and os.path.isfile(key_path)):
        return False
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert_path, key_path)
        return True
    except Exception:
        return False


def _write_atomic(path: str, data: bytes) -> None:
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tls-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_cert(cert_path: str):
    from cryptography import x509

    with open(cert_path, "rb") as f:
        return x509.load_pem_x509_certificate(f.read())


def _is_our_self_signed(cert_path: str) -> bool:
    try:
        from cryptography.x509.oid import NameOID

        cert = _load_cert(cert_path)
        names = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        return (bool(names) and names[0].value == "MyBooks Desktop"
                and cert.issuer == cert.subject)
    except Exception:
        return False


def _is_legacy_self_signed(cert_path: str) -> bool:
    """旧版生成的 CA=True 自签证书（没有 marker）需要迁移重生成。"""
    try:
        from cryptography import x509

        if not _is_our_self_signed(cert_path):
            return False
        cert = _load_cert(cert_path)
        basic = cert.extensions.get_extension_for_class(
            x509.BasicConstraints).value
        return bool(basic.ca)
    except Exception:
        return False


def _marker_path(cert_path: str) -> str:
    return os.path.join(os.path.dirname(cert_path), ".mybooks-self-signed")


def _covers_current_hosts(cert_path: str) -> bool:
    """我们生成的自签证书是否仍覆盖当前主机名/网卡地址（DHCP 变更）。"""
    try:
        from cryptography import x509

        cert = _load_cert(cert_path)
        basic = cert.extensions.get_extension_for_class(
            x509.BasicConstraints).value
        if basic.ca:
            return False  # 旧版生成的 CA=True 证书要求重新生成
        san = cert.extensions.get_extension_for_class(
            x509.SubjectAlternativeName).value
        names = {item.value.lower() for item in san
                 if isinstance(item, x509.DNSName)}
        ips = {str(item.value) for item in san
               if isinstance(item, x509.IPAddress)}
        return ({name.lower() for name in local_host_names()} <= names
                and local_ip_addresses() <= ips)
    except Exception:
        return False


def ensure_self_signed(cert_path: str, key_path: str, log=_log_default) -> bool:
    """证书缺失/损坏时生成自签证书；返回是否新建。"""
    marker = _marker_path(cert_path)
    if cert_usable(cert_path, key_path):
        if os.path.isfile(marker):
            if not _is_our_self_signed(cert_path):
                return False
            if _covers_current_hosts(cert_path):
                return False
            log("自签证书 SAN 未覆盖当前网卡地址/主机名，重新生成")
        elif _is_legacy_self_signed(cert_path):
            log("迁移旧版 CA=True 自签证书")
        else:
            # 用户上传的正式证书：不因 SAN 不含本机 IP 而覆盖。
            return False
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError as exc:  # pragma: no cover - 打包后由 requirements 保证
        raise TLSError(
            "缺少 cryptography，无法生成自签证书；请先上传证书或安装 cryptography"
        ) from exc

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "MyBooks Desktop"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "MyBooks"),
    ])
    san_entries = []
    for name in sorted(local_host_names()):
        try:
            san_entries.append(x509.DNSName(name))
        except ValueError:
            pass
    for ip in sorted(local_ip_addresses()):
        try:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    try:
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True, content_commitment=False,
                    key_encipherment=True, data_encipherment=False,
                    key_agreement=False, key_cert_sign=False, crl_sign=False,
                    encipher_only=False, decipher_only=False),
                critical=True)
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                critical=False)
            .sign(key, hashes.SHA256())
        )
    except Exception as exc:  # noqa: BLE001
        raise TLSError("生成自签证书失败: %s" % exc) from exc

    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    _write_atomic(key_path, key_pem)
    _write_atomic(cert_path, cert_pem)
    _write_atomic(_marker_path(cert_path), b"mybooks self-signed\n")
    log("已生成自签证书：%s" % cert_path)
    return True


class TLSManager:
    """持有桌面端唯一的 TLS context；证书上传后原地 reload。"""

    def __init__(self, data_dir: str, enabled: bool, log=_log_default):
        ssl_dir = os.path.join(data_dir, "ssl")
        self.cert_path = os.path.join(ssl_dir, "ssl.crt")
        self.key_path = os.path.join(ssl_dir, "ssl.key")
        self.marker_path = _marker_path(self.cert_path)
        self.enabled = bool(enabled)
        self.context = None
        self._log = log

    def prepare(self):
        if not self.enabled:
            return None
        ensure_self_signed(self.cert_path, self.key_path, log=self._log)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        # 老客户端/系统组件仍可能只支持 TLS1.2；1.3 自动协商。
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.cert_path, self.key_path)
        self.context = ctx
        return ctx

    def reload(self) -> None:
        """证书设置页保存后调用；只影响新握手，不断开现有连接。"""
        if self.context is None:
            return
        if not cert_usable(self.cert_path, self.key_path):
            raise TLSError("证书或私钥不可用")
        self.context.load_cert_chain(self.cert_path, self.key_path)

    def mark_user_cert(self) -> None:
        """用户上传正式证书后删除自签标记，后续启动不得自动覆盖它。"""
        try:
            os.unlink(self.marker_path)
        except OSError:
            pass


def patch_tornado_httpserver(context) -> None:
    """让 webmain.main() 内部创建的 HTTPServer 使用 TLS。

    upstream 没有 --ssl 选项；桌面端在调用 main() 前替换模块级类即可，
    不修改上游源码。重复调用是幂等的。
    """
    import tornado.httpserver as httpserver

    base = httpserver.HTTPServer
    if getattr(base, "_mybooks_desktop_tls", False):
        return

    class TLSHTTPServer(base):
        _mybooks_desktop_tls = True

        # Tornado's HTTPServer is Configurable: __init__ intentionally ignores
        # its arguments and Configurable calls initialize() instead. Patch
        # initialize, not __init__, or ssl_options silently stays None.
        def initialize(self, *args, **kwargs):
            kwargs.setdefault("ssl_options", context)
            return super().initialize(*args, **kwargs)

    httpserver.HTTPServer = TLSHTTPServer


def patch_ssl_settings_handler(manager: TLSManager, log=_log_default) -> None:
    """把上游 SSL 设置页的 nginx 步骤替换为桌面端的热加载。"""
    try:
        from webserver.handlers.admin import SSLHandlerLogic
    except Exception as exc:  # noqa: BLE001 - 非致命，页面会给出 500
        log("无法 patch SSL 设置处理器：%s" % exc)
        return

    def check_ssl_chain(self, crt_body, key_body):
        # Upstream keeps both NamedTemporaryFile handles open while calling
        # ssl.load_cert_chain(); Windows opens files without FILE_SHARE_READ,
        # so validation always failed with PermissionError. Close them first.
        crt_fd, crt_path = tempfile.mkstemp(prefix="mybooks-crt-", suffix=".pem")
        key_fd, key_path = tempfile.mkstemp(prefix="mybooks-key-", suffix=".pem")
        try:
            with os.fdopen(crt_fd, "wb") as f:
                f.write(crt_body)
            with os.fdopen(key_fd, "wb") as f:
                f.write(key_body)
            return self.check_ssl_chain_files(crt_path, key_path)
        finally:
            for path in (crt_path, key_path):
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def save_files(self, crt_body, key_body):
        # Atomic replace: a crash must not leave ssl.crt without its key.
        _write_atomic(manager.cert_path, crt_body)
        _write_atomic(manager.key_path, key_body)
        manager.mark_user_cert()

    def nginx_check(self):
        # 桌面端没有 nginx；证书合法性已由 check_ssl_chain 校验。
        return None

    def nginx_reload(self):
        try:
            manager.reload()
        except Exception as exc:  # noqa: BLE001
            log("证书热加载失败：%s" % exc)
            raise
        return None

    SSLHandlerLogic.check_ssl_chain = check_ssl_chain
    SSLHandlerLogic.save_files = save_files
    SSLHandlerLogic.nginx_check = nginx_check
    SSLHandlerLogic.nginx_reload = nginx_reload


def lan_origins(mybooks_port: int, scheme: str) -> tuple:
    """局域网模式下需要放行的 MyBooks 浏览器可见来源。"""
    origins = set()
    for proto in ("http", "https"):
        for host in ("127.0.0.1", "localhost"):
            origins.add("%s://%s:%d" % (proto, host, mybooks_port))
        for name in local_host_names():
            origins.add("%s://%s:%d" % (proto, name, mybooks_port))
        for ip in local_ip_addresses():
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            formatted = "[%s]" % ip if addr.version == 6 else ip
            origins.add("%s://%s:%d" % (proto, formatted, mybooks_port))
    if scheme:
        origins.add("%s://localhost:%d" % (scheme, mybooks_port))
    return tuple(sorted(origins))
