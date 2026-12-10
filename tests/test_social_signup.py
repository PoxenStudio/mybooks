#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import unittest
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import loader, models, social_pipeline
from webserver import settings as default_settings
from webserver.models import Reader


SOCIAL_CONF = {
    "ALLOW_REGISTER": True,
    "ALLOW_NEW_USER_MANAGE_BOOK": True,
    "ALLOW_NEW_USER_PUSH_BOOK": True,
    "ENABLE_AUTO_NEW_USER_APPROVAL": True,
    "DEFAULT_READ_RANGE": {"mode": 0, "categories": "", "tags": ""},
}


def _conf(**kwargs):
    conf = dict(SOCIAL_CONF)
    conf.update(kwargs)
    return conf


def _social(username, uid="1", provider="qq"):
    return SimpleNamespace(
        provider=provider,
        uid=uid,
        extra_data={"username": username, "profile_image_url": ""},
    )


class TestSignupDefaults(unittest.TestCase):
    def test_defaults_allow_everything(self):
        user = Reader()
        user.apply_signup_defaults(_conf())
        self.assertEqual(user.permission, "")
        self.assertTrue(user.active)

    def test_defaults_restrict_new_users(self):
        user = Reader()
        user.apply_signup_defaults(
            _conf(
                ALLOW_NEW_USER_MANAGE_BOOK=False,
                ALLOW_NEW_USER_PUSH_BOOK=False,
                ENABLE_AUTO_NEW_USER_APPROVAL=False,
                DEFAULT_READ_RANGE={"mode": 2, "categories": "c1", "tags": "t1"},
            )
        )
        # 旧的两个粗粒度开关仍生效：书籍管理组（上传/下载/编辑/删除）与推送被禁用
        self.assertFalse(user.can_upload())
        self.assertFalse(user.can_save())
        self.assertFalse(user.can_edit())
        self.assertFalse(user.can_delete())
        self.assertFalse(user.can_push())
        self.assertTrue(user.can_login())
        self.assertTrue(user.can_read())
        self.assertFalse(user.active)
        self.assertEqual(user.read_limit, 2)
        self.assertEqual(user.limit_categories, "c1")
        self.assertEqual(user.limit_tags, "t1")

    def test_per_item_defaults(self):
        """逐项配置：只给阅读和下载，其余（上传/编辑/删除/推送）全部禁止。"""
        user = Reader()
        user.apply_signup_defaults(
            _conf(
                NEW_USER_PERMISSION_LOGIN=True,
                NEW_USER_PERMISSION_READ=True,
                NEW_USER_PERMISSION_DOWNLOAD=True,
                NEW_USER_PERMISSION_UPLOAD=False,
                NEW_USER_PERMISSION_EDIT=False,
                NEW_USER_PERMISSION_DELETE=False,
                NEW_USER_PERMISSION_PUSH=False,
            )
        )
        self.assertTrue(user.can_login())
        self.assertTrue(user.can_read())
        self.assertTrue(user.can_save())
        self.assertFalse(user.can_upload())
        self.assertFalse(user.can_edit())
        self.assertFalse(user.can_delete())
        self.assertFalse(user.can_push())
        self.assertEqual("DEPU", user.permission)

    def test_per_item_key_overrides_legacy_group_switch(self):
        """显式配置过的逐项键优先于旧粗粒度开关，未配置项继续跟随旧开关。"""
        user = Reader()
        user.apply_signup_defaults(
            _conf(
                ALLOW_NEW_USER_MANAGE_BOOK=False,
                NEW_USER_PERMISSION_EDIT=True,
            )
        )
        self.assertTrue(user.can_edit())
        self.assertFalse(user.can_upload())
        self.assertFalse(user.can_save())
        self.assertFalse(user.can_delete())


class TestSignupPermissionSettingsLoading(unittest.TestCase):
    """auto.py 里的旧粗粒度开关要迁移到逐项键，手写非 bool 值也要归一，
    不能让升级悄悄放开权限。"""

    def _load(self, stored):
        conf = loader.SettingsLoader.__new__(loader.SettingsLoader)
        conf.update(default_settings.settings)
        conf.update(stored)
        conf.normalize_signup_permissions(stored)
        return conf

    def test_legacy_manage_switch_copied_to_new_keys(self):
        conf = self._load({"ALLOW_NEW_USER_MANAGE_BOOK": False})
        for key in (
            "NEW_USER_PERMISSION_UPLOAD",
            "NEW_USER_PERMISSION_DOWNLOAD",
            "NEW_USER_PERMISSION_EDIT",
            "NEW_USER_PERMISSION_DELETE",
        ):
            self.assertIs(False, conf[key], key)

    def test_falsey_legacy_values_are_migrated(self):
        """旧实现按 truthiness 判断，手写的 0/None/空串同样是「关闭」。"""
        for value in (0, None, ""):
            conf = self._load({"ALLOW_NEW_USER_MANAGE_BOOK": value})
            self.assertIs(False, conf["NEW_USER_PERMISSION_EDIT"], repr(value))

    def test_legacy_push_switch_copied_to_new_key(self):
        conf = self._load({"ALLOW_NEW_USER_PUSH_BOOK": False})
        self.assertIs(False, conf["NEW_USER_PERMISSION_PUSH"])

    def test_explicit_per_item_key_wins(self):
        conf = self._load(
            {
                "ALLOW_NEW_USER_MANAGE_BOOK": False,
                "NEW_USER_PERMISSION_EDIT": True,
            }
        )
        self.assertIs(True, conf["NEW_USER_PERMISSION_EDIT"])
        self.assertIs(False, conf["NEW_USER_PERMISSION_DELETE"])

    def test_handwritten_string_value_is_normalized(self):
        conf = self._load(
            {
                "NEW_USER_PERMISSION_EDIT": "false",
                "NEW_USER_PERMISSION_READ": "0",
            }
        )
        self.assertIs(False, conf["NEW_USER_PERMISSION_EDIT"])
        self.assertIs(False, conf["NEW_USER_PERMISSION_READ"])

    def test_explicit_none_falls_back_to_legacy(self):
        conf = self._load(
            {
                "ALLOW_NEW_USER_MANAGE_BOOK": False,
                "NEW_USER_PERMISSION_EDIT": None,
            }
        )
        self.assertIs(False, conf["NEW_USER_PERMISSION_EDIT"])

    def test_explicit_none_uses_default_without_legacy(self):
        conf = self._load({"NEW_USER_PERMISSION_EDIT": None})
        self.assertIs(True, conf["NEW_USER_PERMISSION_EDIT"])

    def test_no_legacy_switch_leaves_defaults(self):
        conf = self._load({})
        self.assertIs(True, conf["NEW_USER_PERMISSION_EDIT"])


class TestLoadfileWiring(unittest.TestCase):
    """loadfile 必须真的调用迁移/归一：只测方法本体无法发现接线被删。"""

    def test_loadfile_migrates_legacy_switch(self):
        import os
        import sys
        import tempfile

        with tempfile.TemporaryDirectory(prefix="mybooks-settings-") as tmp:
            with open(os.path.join(tmp, "auto.py"), "w", encoding="utf-8") as f:
                f.write("settings = {'ALLOW_NEW_USER_MANAGE_BOOK': False}\n")
            # 隔离 dev 机器上可能存在的 manual.py
            with open(os.path.join(tmp, "manual.py"), "w", encoding="utf-8") as f:
                f.write("settings = {}\n")
            saved_modules = {
                name: sys.modules.pop(name, None) for name in ("auto", "manual")
            }
            try:
                with mock.patch.dict(
                    default_settings.settings, {"settings_path": tmp}
                ):
                    conf = loader.SettingsLoader()
                self.assertIs(False, conf["NEW_USER_PERMISSION_EDIT"])
                self.assertIs(False, conf["NEW_USER_PERMISSION_DOWNLOAD"])
                self.assertIs(True, conf["NEW_USER_PERMISSION_READ"])
            finally:
                while tmp in sys.path:
                    sys.path.remove(tmp)
                for name, module in saved_modules.items():
                    sys.modules.pop(name, None)
                    if module is not None:
                        sys.modules[name] = module


class TestPermissionToggle(unittest.TestCase):
    def test_set_permission_can_restore_login(self):
        user = Reader()
        user.permission = "L"
        user.set_permission("l")
        self.assertTrue(user.can_login())

    def test_set_permission_can_disable_login(self):
        user = Reader()
        user.permission = ""
        user.set_permission("L")
        self.assertFalse(user.can_login())


class TestRegistrationGate(unittest.TestCase):
    def test_new_user_rejected_when_register_closed(self):
        with mock.patch.dict(social_pipeline.CONF, {"ALLOW_REGISTER": False}):
            with self.assertRaises(social_pipeline.RegistrationClosed):
                social_pipeline.check_registration(SimpleNamespace(name="qq"), user=None)

    def test_new_user_allowed_when_register_open(self):
        with mock.patch.dict(social_pipeline.CONF, {"ALLOW_REGISTER": True}):
            self.assertIsNone(
                social_pipeline.check_registration(SimpleNamespace(name="qq"), user=None)
            )

    def test_bound_user_allowed_when_register_closed(self):
        with mock.patch.dict(social_pipeline.CONF, {"ALLOW_REGISTER": False}):
            self.assertIsNone(
                social_pipeline.check_registration(
                    SimpleNamespace(name="qq"), user=Reader()
                )
            )


class TestInitNewUser(unittest.TestCase):
    def _run(self, user, conf, is_new=True):
        user.social_auth = SimpleNamespace(all=lambda: [_social("Nick")])
        with mock.patch.object(Reader, "save"):
            with mock.patch.dict(social_pipeline.CONF, conf):
                social_pipeline.init_new_user(
                    None, SimpleNamespace(name="qq"), user=user, is_new=is_new
                )

    def test_new_user_gets_site_defaults(self):
        user = Reader()
        self._run(user, _conf())
        self.assertEqual(user.username, "Nick")
        self.assertEqual(user.extra["kindle_email"], "")
        self.assertTrue(user.active)

    def test_new_user_honours_approval_switch(self):
        user = Reader()
        self._run(user, _conf(ENABLE_AUTO_NEW_USER_APPROVAL=False))
        self.assertFalse(user.active)

    def test_existing_user_is_untouched(self):
        user = Reader()
        self._run(user, _conf(), is_new=False)
        self.assertIsNone(user.username)
        self.assertIsNone(user.active)


class TestSocialPipelineConfig(unittest.TestCase):
    def test_pipeline_runs_gate_before_create_user(self):
        from webserver.constants import SOCIAL_AUTH_PIPELINE

        pipeline = list(SOCIAL_AUTH_PIPELINE)
        self.assertLess(
            pipeline.index("webserver.social_pipeline.check_registration"),
            pipeline.index("social_core.pipeline.user.create_user"),
        )
        self.assertLess(
            pipeline.index("social_core.pipeline.social_auth.social_user"),
            pipeline.index("webserver.social_pipeline.check_registration"),
        )
        self.assertLess(
            pipeline.index("social_core.pipeline.social_auth.associate_user"),
            pipeline.index("webserver.social_pipeline.init_new_user"),
        )


class TestUniqueUsernames(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        self.session = scoped_session(
            sessionmaker(bind=engine, autoflush=False, autocommit=False)
        )
        alice = Reader()
        alice.username = "alice"
        alice.name = "Alice"
        self.session.add(alice)
        self.session.commit()

    def tearDown(self):
        self.session.remove()

    def _new(self, username=None):
        user = Reader()
        user.username = username
        self.session.add(user)
        return user

    def test_username_check_is_case_insensitive(self):
        user = self._new("bob")
        self.assertFalse(user.username_available("ALICE"))
        self.assertTrue(user.username_available("ALICE2"))

    def test_username_check_excludes_self(self):
        alice = self.session.query(Reader).filter(Reader.username == "alice").first()
        self.assertTrue(alice.username_available("alice"))

    def test_ensure_unique_username_adds_suffix(self):
        user = self._new("Alice")
        user.ensure_unique_username()
        self.assertNotEqual(user.username, "Alice")
        self.assertTrue(user.username.startswith("Alice"))
        self.assertTrue(user.username_available(user.username))

    def test_check_and_update_ignores_taken_name(self):
        user = self._new("bob1")
        user.check_and_update(_social("alice"))
        self.assertEqual(user.username, "bob1")
        user.check_and_update(_social("carol"))
        self.assertEqual(user.username, "carol")

    def test_init_keeps_pipeline_username(self):
        user = self._new("alice123")
        user.init(_social("alice"))
        self.assertEqual(user.username, "alice123")

    def test_init_assigns_username_when_empty(self):
        user = self._new()
        user.init(_social("dave"))
        self.assertEqual(user.username, "dave")

    def test_new_social_user_renames_case_collision(self):
        user = self._new("ALICE")
        user.social_auth = SimpleNamespace(all=lambda: [_social("ALICE")])
        with mock.patch.object(Reader, "save"):
            with mock.patch.dict(social_pipeline.CONF, _conf()):
                social_pipeline.init_new_user(
                    None, SimpleNamespace(name="qq"), user=user, is_new=True
                )
        self.assertNotEqual(user.username.lower(), "alice")
        self.assertTrue(user.username_available(user.username))


if __name__ == "__main__":
    unittest.main()
