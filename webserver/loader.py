#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import json
import logging
import os
import sys
import traceback
import urllib.parse

from webserver import constants

DEFAULT_GOOGLE_ANALYTICS_ID = "G-LLF01B5ZZ8"


def _as_bool(value, default=False):
    """与 webserver.services.email_import_lib.as_bool 同口径。

    loader 是底层模块，不能 import webserver.services（该包会 import perf →
    loader，模块初始化期间形成循环依赖），故此处保留一份最小实现。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off", ""):
            return False
    return bool(default)


def normalize_site_url(value):
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    if parsed.query or parsed.fragment or any(c.isspace() for c in text):
        return ""
    return text.rstrip("/")


class SettingsLoader(dict):
    def __init__(self, *args, **kwargs):
        super(SettingsLoader, self).__init__(*args, **kwargs)
        self.loadfile()

    def clear(self):
        for key in list(self.keys()):
            self.pop(key)

    def set_store_path(self):
        p = self.get("settings_path", "").strip()
        if not os.path.isdir(p):
            p = os.path.dirname(__file__)
        if sys.path[0] != p:
            sys.path.insert(0, p)
        return p

    def loadfile(self):
        try:
            import webserver.settings

            self.update(webserver.settings.settings)
        except Exception:
            logging.error(traceback.format_exc())
            pass

        self.set_store_path()

        stored = {}
        try:
            import auto
            stored.update(auto.settings)
            self.update(auto.settings)
        except Exception:
            pass

        try:
            import manual
            stored.update(manual.settings)
            self.update(manual.settings)
        except Exception:
            pass

        self.normalize_signup_permissions(stored)

        raw_site_url = self.get("SITE_URL", "")
        site_url = normalize_site_url(raw_site_url)
        if raw_site_url and not site_url:
            logging.warning("Invalid SITE_URL in settings, ignored: %r", raw_site_url)
        self["SITE_URL"] = site_url

    def normalize_signup_permissions(self, stored):
        """逐项新用户默认权限的加载期处理：

        - 手写/旧值统一归一成 bool（字符串 "false"、0、空串不能被当成允许）；
        - 旧版只有书籍管理/推送两个粗粒度开关，显式关闭且逐项键未配置时按旧值
          回填，避免老站点升级后被默认值悄悄放开权限。
        """
        for key in constants.NEW_USER_PERMISSION_KEYS:
            if key not in stored:
                continue
            value = stored[key]
            # 显式 None 视为未配置，落回默认 True：否则 CONF 里留下 None，
            # 设置页显示未勾选、运行期却按允许处理
            self[key] = True if value is None else _as_bool(value)
        for legacy_key, new_keys in constants.NEW_USER_PERMISSION_LEGACY_GROUPS:
            if legacy_key not in stored or stored[legacy_key]:
                continue
            for new_key in new_keys:
                if stored.get(new_key) is None:
                    self[new_key] = False

    def dumpfile(self, filename="auto.py"):
        s = "\n".join("%-30s: %s," % (repr(k), repr(v)) for k, v in sorted(self.items()))
        code = (
            u"""#!/usr/bin/env python3
#-*- coding: UTF-8 -*-

import os
settings = {
"""
            + s
            + """
}
"""
        )

        d = self.set_store_path()
        py = os.path.join(d, filename)
        pyc = os.path.join(d, filename + "c")
        logging.info("saving settings file: %s" % py)
        with open(py, "w", encoding="utf-8") as f:
            f.write(code)
        try:
            os.remove(pyc)
        except Exception:
            pass

    def loads(self, text):
        self.update(json.loads(text))

    def dumps(self):
        return json.dumps(self)


_settings = SettingsLoader()
CONF = _settings
if CONF.get("google_analytics_id", "").strip() == DEFAULT_GOOGLE_ANALYTICS_ID:
    CONF["google_analytics_id"] = ""  # disable it by default
if CONF.get("EPUB_VIEWER", "") not in [constants.EPUB_VIEWER_DEFAULT, constants.EPUB_VIEWER_MYREADADER]:
    CONF["EPUB_VIEWER"] = constants.EPUB_VIEWER_DEFAULT
if CONF.get("PDF_READER", "") not in [constants.PDF_READER_DEFAULT, constants.PDF_READER_MYREADADER]:
    CONF["PDF_READER"] = constants.PDF_READER_DEFAULT


def get_settings():
    CHECKING_KEYS = ("nuxt_env_path", "html_path", "i18n_path", "static_path", "resource_path")
    for key in CHECKING_KEYS:
        key_value = _settings.get(key, "")
        if key_value and key_value.startswith("/var/www/talebook/"):
            _settings[key] = key_value.replace("/var/www/talebook/", "/var/www/mybooks/")
    return _settings
