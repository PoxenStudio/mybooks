#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Basic 认证与播客 token 也必须遵守用户登录权限（Reader.can_login）。

网页登录（SignIn）与 refresh cookie 已检查 can_login；这两条凭据路径此前只检查
active，导致被禁止登录的用户仍可通过 OPDS Basic 认证 / 播客 token 访问接口。
"""

import base64
import unittest
from types import SimpleNamespace
from unittest import mock

from webserver.handlers.base import BaseHandler
from webserver.models import Reader


class _Query:
    def __init__(self, user):
        self._user = user

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._user


class _Session:
    def __init__(self, user):
        self._user = user

    def query(self, model):
        return _Query(self._user)


def _reader(permission="", active=True):
    user = Reader()
    user.id = 1
    user.username = "bob"
    user.active = active
    user.permission = permission
    user.podcast_token = "tok-123"
    user.set_secure_password("secret")
    return user


class TestBasicAuthLoginPermission(unittest.TestCase):
    def _call(self, user, password="secret"):
        handler = SimpleNamespace(
            request=SimpleNamespace(
                headers={
                    "Authorization": "Basic "
                    + base64.b64encode(("bob:" + password).encode("utf-8")).decode(
                        "ascii"
                    )
                }
            ),
            sqlite_session=_Session(user),
            mark_invited=mock.Mock(),
            login_user=mock.Mock(),
        )
        return BaseHandler.process_auth_header(handler)

    def test_allows_enabled_user(self):
        self.assertTrue(self._call(_reader()))

    def test_rejects_wrong_password(self):
        self.assertFalse(self._call(_reader(), password="wrong"))

    def test_rejects_login_disabled_user(self):
        self.assertFalse(self._call(_reader(permission="L")))

    def test_rejects_inactive_user(self):
        self.assertFalse(self._call(_reader(active=False)))


class TestTokenAuthLoginPermission(unittest.TestCase):
    def _call(self, user):
        handler = SimpleNamespace(
            request=SimpleNamespace(headers={}),
            TOKEN_LOGIN_SAVE_INTERVAL=300,
            sqlite_session=_Session(user),
            get_argument=mock.Mock(return_value="tok-123"),
            get_secure_cookie=mock.Mock(return_value=None),
            user_id=lambda: None,
            login_user=mock.Mock(),
            current_user=None,
        )
        return BaseHandler.process_auth_token(handler)

    def test_allows_enabled_user(self):
        self.assertTrue(self._call(_reader()))

    def test_rejects_login_disabled_user(self):
        self.assertFalse(self._call(_reader(permission="L")))


if __name__ == "__main__":
    unittest.main()
