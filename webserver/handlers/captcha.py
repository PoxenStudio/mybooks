#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import logging

from webserver.handlers.base import BaseHandler
from webserver.base import captcha
from webserver.i18n import _


class CaptchaNew(BaseHandler):
    def should_be_invited(self):
        pass

    def prepare(self):
        super().prepare()
        self.set_header("Cache-Control", "no-store")

    def get(self):
        ip = self.request.remote_ip
        scene = self.get_argument("scene", "").strip()
        if scene not in captcha.SCENES:
            logging.info("CAPTCHA_ISSUE invalid scene=%s ip=%s", scene, ip)
            self.write({"err": "params.invalid", "msg": _("参数无效")})
            return
        theme = self.get_argument("theme", "light").strip()
        if theme not in captcha.THEMES:
            theme = "light"
        self.write(captcha.issue_with_limit(self, scene, theme))


def routes():
    return [
        (r"/api/captcha/new", CaptchaNew),
    ]
