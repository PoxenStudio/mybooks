#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""网盘类型适配层：按 provider 选择实现，当前仅支持百度网盘。"""

from webserver import loader

CONF = loader.get_settings()

SUPPORTED_PROVIDERS = ("baidu",)
DEFAULT_PROVIDER = "baidu"


class NetdiskError(Exception):
    def __init__(self, code, msg=""):
        self.code = code
        self.msg = msg or code
        super(NetdiskError, self).__init__(self.msg)


def configured_provider():
    return str(CONF.get("NETDISK_PROVIDER") or DEFAULT_PROVIDER).strip().lower() or DEFAULT_PROVIDER


def resolve_provider(value=None):
    provider = str(value or "").strip().lower() or configured_provider()
    if provider not in SUPPORTED_PROVIDERS:
        raise NetdiskError("netdisk.provider_unsupported", "暂不支持该网盘类型")
    return provider
