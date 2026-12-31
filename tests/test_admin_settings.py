#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""POST /api/admin/settings 的入参校验，免 HTTP 栈与 calibre 依赖。

test_main.py 的 TestAdmin 走完整 HTTP 栈（需要 tests/cases 里的存量 sqlite），
那份库的 readers 表落后于 models.py，本机整类跑不起来；「网站默认访问链接」的
校验逻辑用最小 fake handler 直接打 AdminSettings.post 验证。
"""

import asyncio
import json
import unittest
from unittest import mock

from webserver.handlers import admin as admin_module
from webserver.handlers.admin import AdminSettings
from webserver.models import Reader


class FakeHandler:
    """只提供 AdminSettings.post 与 @js/@auth 装饰器需要的那几个属性/方法。"""

    def __init__(self, payload):
        self.current_user = object()
        self.admin_user = True
        self.request = mock.Mock()
        self.request.body = json.dumps(payload).encode("utf-8")
        self.request.headers = {}
        self.written = None

    def set_header(self, *args, **kwargs):
        pass

    def write(self, rsp):
        self.written = rsp

    def finish(self):
        pass


class TestAdminSettingsPost(unittest.TestCase):

    def post(self, payload):
        captured = {}
        handler = FakeHandler(payload)

        def fake_save(self, args):
            captured.update(args)
            return {"err": "ok", "rsp": dict(args)}

        with mock.patch.object(admin_module.SettingsSaver, "save_extra_settings", fake_save):
            asyncio.run(AdminSettings.post(handler))
        return handler.written, captured

    def test_epub_revision_setting_saved(self):
        rsp, saved = self.post({"EPUB_REVISION_ENABLED": True})
        self.assertEqual("ok", rsp["err"])
        self.assertIs(True, saved["EPUB_REVISION_ENABLED"])

    def test_epub_revision_setting_preserved_when_absent(self):
        with mock.patch.dict(
            admin_module.CONF, {"EPUB_REVISION_ENABLED": True}, clear=False
        ):
            rsp, saved = self.post({"site_title": "x"})
        self.assertEqual("ok", rsp["err"])
        self.assertIs(True, saved["EPUB_REVISION_ENABLED"])

    def test_book_explore_index_setting_saved_and_preserved(self):
        rsp, saved = self.post({"ENABLE_BOOK_EXPLORE_INDEX": True})
        self.assertEqual("ok", rsp["err"])
        self.assertIs(True, saved["ENABLE_BOOK_EXPLORE_INDEX"])

        rsp, saved = self.post({"ENABLE_BOOK_EXPLORE_INDEX": "false"})
        self.assertEqual("ok", rsp["err"])
        self.assertIs(False, saved["ENABLE_BOOK_EXPLORE_INDEX"])

        with mock.patch.dict(
            admin_module.CONF, {"ENABLE_BOOK_EXPLORE_INDEX": True}, clear=False
        ):
            rsp, saved = self.post({"site_title": "x"})
        self.assertEqual("ok", rsp["err"])
        self.assertIs(True, saved["ENABLE_BOOK_EXPLORE_INDEX"])

    def test_guest_download_quota_saved(self):
        rsp, saved = self.post({"ENABLE_GUEST_DOWNLOAD_QUOTA": True, "GUEST_DOWNLOAD_QUOTA": 3})
        self.assertEqual("ok", rsp["err"])
        self.assertTrue(saved["ENABLE_GUEST_DOWNLOAD_QUOTA"])
        self.assertEqual(3, saved["GUEST_DOWNLOAD_QUOTA"])

    def test_homepage_booklist_count_clamped(self):
        rsp, saved = self.post({"HOMEPAGE_BOOKLIST_COUNT": 99})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(12, saved["HOMEPAGE_BOOKLIST_COUNT"])

        # 旧缓存页/脚本传空串、null 或 bool 都按默认 2 处理
        for empty in ("", None, True):
            rsp, saved = self.post({"HOMEPAGE_BOOKLIST_COUNT": empty})
            self.assertEqual("ok", rsp["err"])
            self.assertEqual(2, saved["HOMEPAGE_BOOKLIST_COUNT"])

        rsp, saved = self.post({"HOMEPAGE_BOOKLIST_COUNT": "oops"})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(2, saved["HOMEPAGE_BOOKLIST_COUNT"])

        rsp, saved = self.post({"HOMEPAGE_BOOKLIST_COUNT": "5"})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(5, saved["HOMEPAGE_BOOKLIST_COUNT"])

    def test_failed_save_rolls_back_booklist_count(self):
        """写盘失败时 CONF 里的数量必须回滚，避免首页使用未持久化的值。"""
        handler = FakeHandler({"HOMEPAGE_BOOKLIST_COUNT": 9})

        def fake_save(self, args):
            # 模拟 save_extra_settings 先更新 CONF、随后写盘失败
            admin_module.CONF["HOMEPAGE_BOOKLIST_COUNT"] = 9
            return {"err": "file.permission", "msg": "x"}

        with mock.patch.dict(
            admin_module.CONF, {"HOMEPAGE_BOOKLIST_COUNT": 2}, clear=False
        ), mock.patch.object(
            admin_module.SettingsSaver, "save_extra_settings", fake_save
        ):
            asyncio.run(AdminSettings.post(handler))
            # 必须在 patch 块内断言，否则 patch 退出时会把 CONF 恢复成入场快照，
            # 断言看到的是环境默认值而不是 handler 回滚结果（会变成假绿）。
            self.assertEqual(2, admin_module.CONF["HOMEPAGE_BOOKLIST_COUNT"])

        self.assertEqual("file.permission", handler.written["err"])

    def test_restart_save_response_includes_normalized_count(self):
        """需要重启的保存分支没有完整 rsp，也要回传夹紧后的数量供设置页回显。"""
        handler = FakeHandler({"HOMEPAGE_BOOKLIST_COUNT": 99})

        def fake_save(self, args):
            # 模拟 save_extra_settings 已把（可能未夹紧的）值写进 CONF
            admin_module.CONF["HOMEPAGE_BOOKLIST_COUNT"] = 99
            return {"err": "ok", "msg": "need restart"}

        with mock.patch.dict(
            admin_module.CONF, {"HOMEPAGE_BOOKLIST_COUNT": 2}, clear=False
        ), mock.patch.object(
            admin_module.SettingsSaver, "save_extra_settings", fake_save
        ):
            asyncio.run(AdminSettings.post(handler))

        self.assertEqual("ok", handler.written["err"])
        self.assertEqual(12, handler.written["rsp"]["HOMEPAGE_BOOKLIST_COUNT"])

    def test_site_url_normalized(self):
        """尾部斜杠必须剥掉，否则前端会拼出 https://host//s/<token>。"""
        rsp, saved = self.post({"SITE_URL": "https://books.example.com//"})
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual("https://books.example.com", saved["SITE_URL"])
        self.assertEqual("https://books.example.com", rsp["rsp"]["SITE_URL"])

    def test_captcha_external_provider_requires_keys(self):
        rsp, saved = self.post(
            {
                "ENABLE_CAPTCHA": True,
                "CAPTCHA_PROVIDER": "geetest",
                "GEETEST_CAPTCHA_ID": "",
                "GEETEST_CAPTCHA_KEY": "",
            }
        )
        self.assertEqual("params.invalid", rsp["err"])
        self.assertNotIn("ENABLE_CAPTCHA", saved)

        rsp, saved = self.post(
            {
                "ENABLE_CAPTCHA": True,
                "CAPTCHA_PROVIDER": "geetest",
                "GEETEST_CAPTCHA_ID": "id",
                "GEETEST_CAPTCHA_KEY": "key",
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("id", saved["GEETEST_CAPTCHA_ID"])

        rsp, _saved = self.post(
            {
                "ENABLE_CAPTCHA": True,
                "CAPTCHA_PROVIDER": "tencent",
                "TENCENT_CAPTCHA_APP_ID": "app",
                "TENCENT_CAPTCHA_APP_SECRET_KEY": "",
            }
        )
        self.assertEqual("params.invalid", rsp["err"])

        rsp, _saved = self.post(
            {
                "ENABLE_CAPTCHA": False,
                "CAPTCHA_PROVIDER": "geetest",
                "GEETEST_CAPTCHA_ID": "",
                "GEETEST_CAPTCHA_KEY": "",
            }
        )
        self.assertEqual("ok", rsp["err"])

    def test_anti_crawler_challenge_requires_captcha(self):
        rsp, saved = self.post(
            {
                "ENABLE_ANTI_CRAWLER": True,
                "ANTI_CRAWLER_MODE": "challenge",
                "ENABLE_CAPTCHA": False,
            }
        )
        self.assertEqual("params.invalid", rsp["err"])
        self.assertIn("人机验证", rsp["msg"])
        self.assertNotIn("ENABLE_ANTI_CRAWLER", saved)

        rsp, saved = self.post(
            {
                "ENABLE_ANTI_CRAWLER": True,
                "ANTI_CRAWLER_MODE": "challenge",
                "ENABLE_CAPTCHA": True,
                "CAPTCHA_PROVIDER": "builtin",
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("challenge", saved["ANTI_CRAWLER_MODE"])

        rsp, saved = self.post(
            {
                "ENABLE_ANTI_CRAWLER": True,
                "ANTI_CRAWLER_MODE": "block",
                "ENABLE_CAPTCHA": False,
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("block", saved["ANTI_CRAWLER_MODE"])

    def test_site_url_invalid_rejected(self):
        for bad in ("books.example.com", "ftp://books.example.com", "https://"):
            rsp, saved = self.post({"SITE_URL": bad})
            self.assertEqual("params.site_url.invalid", rsp["err"], bad)
            self.assertNotIn("SITE_URL", saved, bad)

    def test_site_url_empty_means_not_configured(self):
        rsp, saved = self.post({"SITE_URL": "   "})
        self.assertEqual(rsp["err"], "ok")
        self.assertEqual("", saved["SITE_URL"])

    def test_site_url_absent_is_not_touched(self):
        rsp, saved = self.post({"site_title": "abc"})
        self.assertEqual(rsp["err"], "ok")
        self.assertNotIn("SITE_URL", saved)
        self.assertEqual("abc", saved["site_title"])

    def test_site_timezone_accepts_auto_and_iana_names(self):
        """合法的取值都要放行（含双斜杠/加号/短横线/点的罕见 IANA 名）。"""
        for ok in (
            "auto",
            "UTC",
            "Asia/Shanghai",
            "America/Argentina/Buenos_Aires",
            "America/Port-au-Prince",
            "Etc/GMT+8",
        ):
            rsp, saved = self.post({"site_timezone": ok})
            self.assertEqual("ok", rsp["err"], ok)
            self.assertEqual(ok, saved["site_timezone"], ok)

    def test_site_timezone_rejects_malformed_values(self):
        """形态脏值直接拦下，别落进 auto.py；名字不存在时不拦（运行时回退 + warning）。"""
        for bad in ("Asia/Shang hai", "Asia/Shanghai'", "x" * 65, "123", "Europe/柏林"):
            rsp, saved = self.post({"site_timezone": bad})
            self.assertEqual("params.site_timezone.invalid", rsp["err"], bad)
            self.assertNotIn("site_timezone", saved, bad)

    def test_site_timezone_trimmed(self):
        rsp, saved = self.post({"site_timezone": "  Asia/Shanghai  "})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("Asia/Shanghai", saved["site_timezone"])

    def test_homepage_config_syncs_legacy_flags(self):
        rsp, saved = self.post(
            {
                "HOMEPAGE_CONFIG": {
                    "hidden": ["readingStats", "index.myReading"],
                    "custom": [
                        {"id": "c1", "type": "author", "value": "刘慈欣"}
                    ],
                }
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertFalse(saved["ENABLE_HOMEPAGE_READING_STATS"])
        self.assertFalse(saved["ENABLE_HOMEPAGE_READING_BOOKS"])
        self.assertTrue(saved["ENABLE_HOMEPAGE_BOOKLISTS"])
        self.assertNotIn("ENABLE_BOOK_RECOMMEND_TO_OTHERS", saved)
        self.assertEqual(saved["HOMEPAGE_CONFIG"]["custom"][0]["value"], "刘慈欣")

    def test_hiding_social_card_does_not_touch_global_recommend_flag(self):
        """隐藏首页"他人推荐"卡不能反写 ENABLE_BOOK_RECOMMEND_TO_OTHERS。

        该 flag 还管"评价是否计入推荐人数/详情页推荐"，一旦被卡片开关连带关掉，
        首页卡片就永远取不到数据；它在「书评与互动」里另有独立开关。
        """
        rsp, saved = self.post(
            {
                "HOMEPAGE_CONFIG": {
                    "hidden": ["index.socialRecommendation"],
                    "custom": [],
                }
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertNotIn("ENABLE_BOOK_RECOMMEND_TO_OTHERS", saved)
        self.assertIn("index.socialRecommendation", saved["HOMEPAGE_CONFIG"]["hidden"])

    def test_homepage_random_card_keeps_count_when_visible(self):
        rsp, saved = self.post(
            {
                "HOMEPAGE_CONFIG": {"hidden": [], "custom": []},
                "MAIN_PAGE_RANDOM_COUNT": 0,
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(saved["MAIN_PAGE_RANDOM_COUNT"], 12)

    def test_homepage_random_card_hidden_keeps_zero_count(self):
        rsp, saved = self.post(
            {
                "HOMEPAGE_CONFIG": {
                    "hidden": ["index.randomRecommendation"],
                    "custom": [],
                },
                "MAIN_PAGE_RANDOM_COUNT": 0,
            }
        )
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(saved["MAIN_PAGE_RANDOM_COUNT"], 0)

    def test_recommend_flag_has_independent_setting_entry(self):
        """卡片开关之外仍可单独保存 ENABLE_BOOK_RECOMMEND_TO_OTHERS（设置页有独立项）。"""
        rsp, saved = self.post({"ENABLE_BOOK_RECOMMEND_TO_OTHERS": False})
        self.assertEqual("ok", rsp["err"])
        self.assertFalse(saved["ENABLE_BOOK_RECOMMEND_TO_OTHERS"])

    def test_opds_anonymous_key_is_backfilled(self):
        """旧版缓存页/脚本不带 OPDS_ALLOW_ANONYMOUS 时，保存不能把它从 auto.py 抹掉。"""
        rsp, saved = self.post({"site_title": "abc"})
        self.assertEqual("ok", rsp["err"])
        self.assertIn("OPDS_ALLOW_ANONYMOUS", saved)

    def test_email_import_settings_are_normalized(self):
        rsp, saved = self.post({
            "EMAIL_IMPORT_EXT_WHITELIST": "EPUB, pdf; bad*ext",
            "EMAIL_IMPORT_MAX_SIZE_MB": "0",
            "EMAIL_IMPORT_MAX_PER_MESSAGE": "0",
            "EMAIL_IMPORT_AFTER_PROCESS": "bad",
            "EMAIL_IMPORT_IMAP_SECURITY": "tls",
            "EMAIL_IMPORT_IMAP_SERVER": "  imap.example.com:993  ",
        })
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(["epub", "pdf"], saved["EMAIL_IMPORT_EXT_WHITELIST"])
        self.assertEqual(1, saved["EMAIL_IMPORT_MAX_SIZE_MB"])
        self.assertEqual(1, saved["EMAIL_IMPORT_MAX_PER_MESSAGE"])
        self.assertEqual("mark_read", saved["EMAIL_IMPORT_AFTER_PROCESS"])
        self.assertEqual("TLS", saved["EMAIL_IMPORT_IMAP_SECURITY"])
        self.assertEqual("imap.example.com", saved["EMAIL_IMPORT_IMAP_SERVER"])
        self.assertEqual(993, saved["EMAIL_IMPORT_IMAP_PORT"])

    def test_mail_server_ports_are_split_from_legacy_addresses(self):
        rsp, saved = self.post({
            "smtp_server": "smtp.126.com:2525",
            "EMAIL_IMPORT_IMAP_SERVER": "imap.qq.com：143",
        })
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("smtp.126.com", saved["smtp_server"])
        self.assertEqual(2525, saved["smtp_port"])
        self.assertEqual("imap.qq.com", saved["EMAIL_IMPORT_IMAP_SERVER"])
        self.assertEqual(143, saved["EMAIL_IMPORT_IMAP_PORT"])

    def test_empty_or_invalid_ports_fall_back_instead_of_raising(self):
        """number 输入框清空后 payload 是空串：保存必须成功并回退到默认端口。"""
        rsp, saved = self.post({
            "smtp_server": "smtp.126.com",
            "smtp_port": "",
            "EMAIL_IMPORT_IMAP_SERVER": "imap.126.com",
            "EMAIL_IMPORT_IMAP_PORT": "abc",
        })
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(465, saved["smtp_port"])
        self.assertEqual(993, saved["EMAIL_IMPORT_IMAP_PORT"])

    def test_attachment_size_limit_is_capped_to_message_hard_limit(self):
        rsp, saved = self.post({"EMAIL_IMPORT_MAX_SIZE_MB": 4096})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(185, saved["EMAIL_IMPORT_MAX_SIZE_MB"])

    def test_mail_max_attachment_is_clamped(self):
        rsp, saved = self.post({"MAIL_MAX_ATTACHMENT_MB": 5})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(10, saved["MAIL_MAX_ATTACHMENT_MB"])

        rsp, saved = self.post({"MAIL_MAX_ATTACHMENT_MB": 200})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(100, saved["MAIL_MAX_ATTACHMENT_MB"])

        rsp, saved = self.post({"MAIL_MAX_ATTACHMENT_MB": ""})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(20, saved["MAIL_MAX_ATTACHMENT_MB"])

    def test_email_import_bool_and_move_folder_are_normalized(self):
        rsp, saved = self.post({
            "ENABLE_EMAIL_IMPORT": "false",
            "EMAIL_IMPORT_AFTER_PROCESS": "move",
            "EMAIL_IMPORT_MOVE_FOLDER": "   ",
        })
        self.assertEqual("ok", rsp["err"])
        # 旧缓存页/脚本传字符串 "false" 时不能落成 True。
        self.assertFalse(saved["ENABLE_EMAIL_IMPORT"])
        self.assertEqual("MyBooks-Processed", saved["EMAIL_IMPORT_MOVE_FOLDER"])

    def test_email_import_hidden_limits_are_not_persisted(self):
        """单轮封数/待审条数只保留内部默认，设置页 API 不能改。"""
        rsp, saved = self.post({
            "EMAIL_IMPORT_MAX_PER_CYCLE": 1,
            "EMAIL_IMPORT_MAX_PENDING_ITEMS": 1,
            "EMAIL_IMPORT_QUARANTINE_PATH": "/tmp/inbox",
        })
        self.assertEqual("ok", rsp["err"])
        self.assertNotIn("EMAIL_IMPORT_MAX_PER_CYCLE", saved)
        self.assertNotIn("EMAIL_IMPORT_MAX_PENDING_ITEMS", saved)
        self.assertNotIn("EMAIL_IMPORT_QUARANTINE_PATH", saved)

    def test_new_user_permission_defaults_saved_as_bool(self):
        rsp, saved = self.post({
            "NEW_USER_PERMISSION_LOGIN": True,
            "NEW_USER_PERMISSION_READ": True,
            "NEW_USER_PERMISSION_DOWNLOAD": True,
            "NEW_USER_PERMISSION_UPLOAD": False,
            "NEW_USER_PERMISSION_EDIT": "false",
            "NEW_USER_PERMISSION_DELETE": False,
            "NEW_USER_PERMISSION_PUSH": False,
        })
        self.assertEqual("ok", rsp["err"])
        self.assertIs(True, saved["NEW_USER_PERMISSION_LOGIN"])
        self.assertIs(True, saved["NEW_USER_PERMISSION_READ"])
        self.assertIs(True, saved["NEW_USER_PERMISSION_DOWNLOAD"])
        self.assertIs(False, saved["NEW_USER_PERMISSION_UPLOAD"])
        # 手写字串不能被当成真值，否则升级后权限会被悄悄放开
        self.assertIs(False, saved["NEW_USER_PERMISSION_EDIT"])
        self.assertIs(False, saved["NEW_USER_PERMISSION_DELETE"])
        self.assertIs(False, saved["NEW_USER_PERMISSION_PUSH"])

    def test_new_user_permission_defaults_kept_when_absent(self):
        """旧版缓存前端不带新键时，落盘参数里必须补回当前值而不是丢掉。"""
        with mock.patch.dict(
            admin_module.CONF,
            {
                "NEW_USER_PERMISSION_READ": False,
                "NEW_USER_PERMISSION_EDIT": True,
            },
        ):
            rsp, saved = self.post({"site_title": "abc"})
        self.assertEqual("ok", rsp["err"])
        self.assertIs(False, saved["NEW_USER_PERMISSION_READ"])
        self.assertIs(True, saved["NEW_USER_PERMISSION_EDIT"])

    def test_legacy_group_switch_translated_for_old_clients(self):
        """升级后仍按旧键调 API 的客户端：只 POST 旧开关也要作用到逐项默认值。"""
        rsp, saved = self.post({
            "ALLOW_NEW_USER_MANAGE_BOOK": False,
            "ALLOW_NEW_USER_PUSH_BOOK": False,
        })
        self.assertEqual("ok", rsp["err"])
        for key in (
            "NEW_USER_PERMISSION_UPLOAD",
            "NEW_USER_PERMISSION_DOWNLOAD",
            "NEW_USER_PERMISSION_EDIT",
            "NEW_USER_PERMISSION_DELETE",
            "NEW_USER_PERMISSION_PUSH",
        ):
            self.assertIs(False, saved[key], key)
        self.assertIs(True, saved["NEW_USER_PERMISSION_READ"])
        # 旧键仍要落盘，降级/旧脚本读取时不至于丢配置
        self.assertIs(False, saved["ALLOW_NEW_USER_MANAGE_BOOK"])
        self.assertIs(False, saved["ALLOW_NEW_USER_PUSH_BOOK"])

    def test_stale_tab_echo_still_translates_legacy_change(self):
        """旧页签升级后会带新后端回显的逐项键：改旧开关时未改动的项要跟随翻译。"""
        echo = {
            "ALLOW_NEW_USER_MANAGE_BOOK": True,
            "NEW_USER_PERMISSION_UPLOAD": True,
            "NEW_USER_PERMISSION_DOWNLOAD": True,
            "NEW_USER_PERMISSION_EDIT": True,
            "NEW_USER_PERMISSION_DELETE": True,
        }
        with mock.patch.dict(admin_module.CONF, echo):
            rsp, saved = self.post(
                dict(echo, ALLOW_NEW_USER_MANAGE_BOOK=False)
            )
        self.assertEqual("ok", rsp["err"])
        for key in (
            "NEW_USER_PERMISSION_UPLOAD",
            "NEW_USER_PERMISSION_DOWNLOAD",
            "NEW_USER_PERMISSION_EDIT",
            "NEW_USER_PERMISSION_DELETE",
        ):
            self.assertIs(False, saved[key], key)

    def test_new_page_change_not_overridden_by_unchanged_legacy_switch(self):
        """新页面只改逐项键、旧键原样回显时，逐项键不能被旧开关翻译覆盖。"""
        with mock.patch.dict(
            admin_module.CONF,
            {
                "ALLOW_NEW_USER_MANAGE_BOOK": True,
                "NEW_USER_PERMISSION_UPLOAD": True,
                "NEW_USER_PERMISSION_EDIT": True,
            },
        ):
            rsp, saved = self.post({
                "ALLOW_NEW_USER_MANAGE_BOOK": True,
                "NEW_USER_PERMISSION_UPLOAD": True,
                "NEW_USER_PERMISSION_EDIT": False,
            })
        self.assertEqual("ok", rsp["err"])
        self.assertIs(False, saved["NEW_USER_PERMISSION_EDIT"])
        self.assertIs(True, saved["NEW_USER_PERMISSION_UPLOAD"])

    def test_permission_keys_are_persistable(self):
        """新增逐项键必须同时进设置页白名单，否则保存时会被 dumpfile 丢掉。"""
        from webserver.base.setting_saver import ADMIN_SETTING_KEYS

        for key in Reader.SIGNUP_PERMISSION_KEYS:
            self.assertIn(key, ADMIN_SETTING_KEYS, key)


class TestAdminSettingsGet(unittest.TestCase):
    """GET /api/admin/settings 的首页配置必须与 /api/homepage 渲染口径一致。"""

    def get(self, settings):
        handler = FakeHandler({})
        handler.site_url = "http://books.example.com"
        with mock.patch.object(admin_module, "CONF", settings), mock.patch(
            "webserver.loader.get_settings", return_value=settings
        ):
            asyncio.run(AdminSettings.get(handler))
        return handler.written

    def test_legacy_mail_ports_are_split_for_the_settings_form(self):
        rsp = self.get({
            "smtp_server": "smtp.126.com:2525",
            "smtp_port": 465,
            "EMAIL_IMPORT_IMAP_SERVER": "imap.qq.com：143",
            "EMAIL_IMPORT_IMAP_PORT": 993,
        })
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("smtp.126.com", rsp["settings"]["smtp_server"])
        self.assertEqual(2525, rsp["settings"]["smtp_port"])
        self.assertEqual("imap.qq.com", rsp["settings"]["EMAIL_IMPORT_IMAP_SERVER"])
        self.assertEqual(143, rsp["settings"]["EMAIL_IMPORT_IMAP_PORT"])

    def test_corrupted_homepage_config_falls_back_like_rendering(self):
        """auto.py 手改成字符串时，设置页不能显示"全部可见"（否则保存一次就改写首页）。"""
        rsp = self.get({"HOMEPAGE_CONFIG": "oops", "ENABLE_HOMEPAGE_BOOKLISTS": False})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(
            rsp["settings"]["HOMEPAGE_CONFIG"]["hidden"],
            ["index.booklistRecommendation"],
        )

    def test_booklist_count_echoes_effective_value(self):
        """设置页要显示真正生效的夹紧值，而不是 auto.py 里的越界/脏值。"""
        rsp = self.get({"HOMEPAGE_BOOKLIST_COUNT": 99})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(12, rsp["settings"]["HOMEPAGE_BOOKLIST_COUNT"])

        rsp = self.get({"HOMEPAGE_BOOKLIST_COUNT": None})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(2, rsp["settings"]["HOMEPAGE_BOOKLIST_COUNT"])


if __name__ == "__main__":
    unittest.main()
