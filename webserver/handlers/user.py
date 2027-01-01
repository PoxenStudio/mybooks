#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import hmac
import json
import logging
import re
import os
import secrets
import traceback
import urllib.parse
from webserver.i18n import _

import tornado.escape
from sqlalchemy.orm import sessionmaker
from tornado import web
from webserver import loader, site_time, utils
from webserver.base import calibre_fast
from webserver.base import modules as feature_modules
from webserver.base.appearance import (
    APPEARANCE_KEY,
    is_appearance_too_large,
    is_client_too_new,
    normalize_appearance,
    read_appearance,
)
from webserver.services.book_access_service import BookAccessService
from webserver.services.mail import MailService
from webserver.services.reading_history_service import ReadingHistoryService
from webserver.services.sync_service import MyReaderSyncService
from webserver.handlers.base import BaseHandler, auth, js
from webserver.base.auth_security import audit_auth, login_rate_limiter, verify_dummy_password
from webserver.base import browser_fingerprint as fp_binding, captcha
from webserver.models import (
    Device,
    ExpectedItem,
    Memo,
    Message,
    Reader,
    Reading,
    StickyItem,
)

CONF = loader.get_settings()

USER_LANGUAGE_KEY = "language"
USER_LANGUAGE_CHOICES = ("auto", "zh", "zh-TW", "en")


def normalize_user_language(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if value in USER_LANGUAGE_CHOICES else ""


COOKIE_REDIRECT = "login_redirect"
ENABLE_VIP_QUOTA_KEY = "ENABLE_VIP_QUOTA"

# In-memory cache for user devices, keyed by user_id
_user_devices_cache = {}


def _send_mail_payload(payload):
    """在线程池工作线程中发送邮件。

    只接收纯数据元组，绝不触碰 handler / ORM 对象 / sqlite_session；邮件字段和正文
    必须在 ioloop 主线程构造完成后再传进来。
    """
    mail_from, mail_to, mail_subject, mail_body = payload
    MailService().do_send_mail(mail_from, mail_to, mail_subject, mail_body)


def _independent_session_factory(handler):
    """返回可新建独立 Session 的工厂，供 await 之后的失败清理使用。

    请求的 self.sqlite_session 来自线程本地 ScopedSession：Tornado ioloop 单线程下
    多个并发请求共享同一个 Session，且任一请求 on_finish 都会 close/remove 它。
    因此 await 之后绝不能再用 self.sqlite_session；这里优先用应用配置的
    ScopedSession.session_factory，测试等无 settings 场景退回按 bind 新建 sessionmaker。
    """
    settings = getattr(handler, "settings", None)
    if isinstance(settings, dict):
        scoped = settings.get("ScopedSession")
        factory = getattr(scoped, "session_factory", None)
        if callable(factory):
            return factory
    return sessionmaker(bind=handler.sqlite_session.get_bind())


def _delete_user_after_failed_mail(session_factory, user_id, username):
    """用独立 Session 删除注册失败的用户，避免污染/复用共享的请求 Session。"""
    session = None
    try:
        session = session_factory()
        # 仅删除仍未激活的账号：SMTP 等待窗口内可能已被管理员手动激活，此时不能误删。
        deleted = (
            session.query(Reader)
            .filter(Reader.id == user_id, Reader.active.is_(False))
            .delete(synchronize_session=False)
        )
        if deleted:
            session.commit()
        else:
            logging.info(
                "Skip removing user %s after activation email failure: "
                "account missing or activated meanwhile",
                username,
            )
    except Exception:
        logging.exception(
            "Failed to remove user %s after activation email failure", username
        )
        if session is not None:
            try:
                session.rollback()
            except Exception:
                logging.exception(
                    "Failed to rollback cleanup session for user %s", username
                )
    finally:
        if session is not None:
            session.close()


def _revoke_reset_token_in_cleanup_session(session_factory, user_id, token_hash):
    """用独立 Session 撤销密码重置 token（仅当仍是本次发出的 token）。"""
    session = None
    try:
        session = session_factory()
        user = session.query(Reader).filter(Reader.id == user_id).first()
        if user is not None and user.reset_token_hash and hmac.compare_digest(
            user.reset_token_hash, token_hash
        ):
            user.reset_token_hash = ""
            user.reset_expires_at = None
            user.reset_used_at = None
            user.reset_requested_at = None
            session.commit()
    except Exception:
        logging.exception(
            "Failed to revoke password reset token for user %s", user_id
        )
        if session is not None:
            try:
                session.rollback()
            except Exception:
                logging.exception(
                    "Failed to rollback cleanup session for user %s", user_id
                )
    finally:
        if session is not None:
            session.close()


class Done(BaseHandler):
    def update_userinfo(self):
        user_id = self.user_id()
        user = self.sqlite_session.query(Reader).get(int(user_id)) if user_id else None
        if not user:
            return
        socials = user.social_auth.all()
        if not socials:
            return

        si = socials[0]
        if not user.extra:
            logging.info("init new user %s, info=%s" % (user.username, si))
            user.init(si)
            user.apply_default_read_range(CONF)

        user.check_and_update(si)
        return user

    def get(self):
        user = self.update_userinfo()
        # 没有 user_id cookie / 没有绑定社交账号时 update_userinfo 返回 None：
        # 直接回首页，别让 /api/done 变成匿名可触发的 500。
        if not user:
            self.redirect("/")
            return
        if not user.can_login():
            raise web.HTTPError(403, log_message=_("无权登录"))
        if not self.establish_web_login(user, scope="social"):
            raise web.HTTPError(500, log_message=_("登录失败，请稍后重试"))
        url = self.get_secure_cookie(COOKIE_REDIRECT)
        self.clear_cookie(COOKIE_REDIRECT)
        if not url:
            url = "/"
        self.redirect(url)


class UserUpdate(BaseHandler):
    @js
    def post(self):
        data = tornado.escape.json_decode(self.request.body)
        user = self.current_user
        nickname = data.get("nickname", "")
        if nickname:
            nickname = nickname.strip()
            if len(nickname) > 0:
                if len(nickname) < 3:
                    return {"err": "params.nickname.invald", "msg": _("昵称无效")}
                user.name = nickname

        p0 = data.get("password0", "").strip()
        p1 = data.get("password1", "").strip()
        p2 = data.get("password2", "").strip()
        if len(p0) > 0:
            verified = user.verify_password(p0)
            if not verified.ok:
                return {"err": "params.password.error", "msg": _("密码错误")}
            if (
                p1 != p2
                or len(p1) < 6
                or len(p1) > 20
                or not re.match(Reader.RE_PASSWORD, p1)
            ):
                return {"err": "params.password.invalid", "msg": _("密码无效")}
            user.set_secure_password(p1)
            self.clear_refresh_cookie()
            fp_binding.clear_bind(self)
            fp_binding.clear_sec_pass(self)
            audit_auth("AUTH_SESSION_REVOKED", "password_change", user.username, self.request.remote_ip, user_id=user.id)

        ke = data.get("kindle_email", "").strip()
        if len(ke) > 0:
            if not re.match(Reader.RE_EMAIL, ke):
                return {"err": "params.email.invalid", "msg": _("Kindle地址无效")}
            user.extra["kindle_email"] = ke

        if "podcast_token" in data:
            user.podcast_token = data.get("podcast_token", "").strip()

        if "allow_sending_mail" in data:
            user.extra["allow_sending_mail"] = bool(data.get("allow_sending_mail"))

        if "show_other_annotations" in data:
            # 是否在阅读时显示其他用户的批注/划线，见 plan/Social_Reading_Plan.md §2.2
            user.extra["show_other_annotations"] = bool(
                data.get("show_other_annotations")
            )

        if "share_annotations" in data:
            # 是否允许自己的笔记/批注被合并给其他用户看到，默认 True；
            # MyReaderSyncService 合并他人笔记时靠 ShareAnnotationsCache 读取这个开关
            share_annotations = bool(data.get("share_annotations"))
            user.extra["share_annotations"] = share_annotations
            MyReaderSyncService.set_share_annotations(user.id, share_annotations)

        if "allow_statistic" in data and CONF.get(
            "ALLOW_USER_DISABLE_STATISTIC", False
        ):
            # 服务端二次校验总开关，避免绕过前端隐藏直接改这个字段
            user.allow_statistic = bool(data.get("allow_statistic"))

        if "show_home_recommendations" in data:
            user.show_home_recommendations = bool(data.get("show_home_recommendations"))

        try:
            user.save()
            self.add_msg("success", _("设置已保存"))
            return {"err": "ok"}
        except Exception:
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class UserAppearance(BaseHandler):
    """当前用户的外观设置（顶栏品牌色、侧栏图标配色、深浅色、圆角、背景图案）。

    POST 保存（补丁语义）：客户端只提交改动过的键，未提交的键保持原值；未知键与非法值
    会被丢弃（见 webserver/base/appearance.py 的 normalize_appearance）。设置落在
    Reader.extra["appearance"]，由 GET /api/user/info 的 user.appearance 下发前端。
    客户端提交完整对象也合法（幂等）。

    DELETE 清空：删掉账号里的外观设置，回到「从未保存过」的状态 —— 前端随之重新采用
    「本地缓存 → 站点默认 sys.theme → 内置默认」的回退顺序。外观面板的「重置为默认」
    走这里，而不是 POST 一份内置默认值：否则会把站点默认永久顶掉（站点默认只在
    「本机没有外观缓存」时才生效）。

    刻意不复用 /api/user/update：那个接口末尾无条件 add_msg("设置已保存")，
    而外观面板是「点一下色块就存」，走它会往消息中心刷屏。
    """

    def _writable_user(self):
        """把当前用户合并进「save() 所用」的线程级 session。

        current_user 是 BaseHandler.initialize 里那个 session 加载的，而 @js 处理函数可能跑在别的
        线程，Reader.save() 用的是当前线程的 scoped session；两者不同就会抛
        "Object is already attached to session"。外观面板连点色块时并发请求最容易撞上。
        """
        return self.settings["ScopedSession"]().merge(self.current_user)

    @js
    @auth
    def post(self):
        user = self._writable_user()
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数无效")}

        if is_client_too_new(data):
            # 老服务端不认识新客户端的键，会静默丢掉；宁可让客户端提示刷新，
            # 也不要让用户下次读回时以为设置被清空了
            return {
                "err": "appearance.version.unsupported",
                "msg": _("外观设置版本过新，请刷新页面后重试"),
            }

        if not isinstance(user.extra, dict):
            # Reader.extra 是 JSON 列，手工改库 / 历史脏数据可能是非 dict 值（None/字符串/数组）；
            # 一律换成干净的 dict，避免 .get() 抛 AttributeError 把 traceback 回吐给客户端。
            user.extra = {}
        # 用 normalize_appearance 清洗基线，而不是直接把库里的原始值当 base：
        # 脏数据（非 dict、非法值、历史遗留的未知键）在这里一并被降级/丢弃。
        base = normalize_appearance(user.extra.get(APPEARANCE_KEY))[0]
        clean, dropped = normalize_appearance(data, base=base)
        if is_appearance_too_large(clean):
            return {"err": "appearance.too_large", "msg": _("外观设置过大")}

        user.extra[APPEARANCE_KEY] = clean
        try:
            user.save()
        except Exception:
            logging.error("save appearance failed: %s", traceback.format_exc())
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}
        return {"err": "ok", "appearance": clean, "dropped": dropped}

    @js
    @auth
    def delete(self):
        user = self._writable_user()
        if isinstance(user.extra, dict) and APPEARANCE_KEY in user.extra:
            # 必须用 del 而不是 dict.pop()：pop 走的是 dict 的 C 实现，
            # 不会触发 MutableDict.__delitem__ 的 changed()，改动不会被 flush 到库里。
            del user.extra[APPEARANCE_KEY]
            try:
                user.save()
            except Exception:
                logging.error(
                    "clear appearance failed: %s", traceback.format_exc()
                )
                return {"err": "db.error", "msg": _("数据库操作异常，请重试")}
        return {"err": "ok", "appearance": {}}


class UserLanguage(BaseHandler):
    def _writable_user(self):
        return self.settings["ScopedSession"]().merge(self.current_user)

    @js
    @auth
    def post(self):
        user = self._writable_user()
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数无效")}

        language = data.get("language", "")
        if not isinstance(language, str) or language not in ("",) + USER_LANGUAGE_CHOICES:
            return {"err": "params.invalid", "msg": _("参数无效")}

        if not isinstance(user.extra, dict):
            user.extra = {}
        if language:
            user.extra[USER_LANGUAGE_KEY] = language
        elif USER_LANGUAGE_KEY in user.extra:
            del user.extra[USER_LANGUAGE_KEY]
        try:
            user.save()
        except Exception:
            logging.error("save language failed: %s", traceback.format_exc())
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}
        logging.info("user %s language preference: %s", user.id, language or "<unset>")
        return {"err": "ok", "language": language}


class SignUp(BaseHandler):
    def check_active_code(self, username, code):
        user = (
            self.sqlite_session.query(Reader)
            .filter(Reader.username == username)
            .first()
        )
        if not user or code != user.get_active_code():
            raise web.HTTPError(403, log_message=_("激活码无效"))
        user.active = True
        user.save()
        return self.redirect("/active/success")

    def _build_active_mail(self, user):
        """在主线程读取邮件字段并构造参数，避免工作线程触碰 SQLAlchemy 会话。"""
        code = user.get_active_code()
        link = "%s/api/active/%s/%s" % (self.site_url, user.username, code)
        args = {
            "site_title": CONF["site_title"],
            "username": user.username,
            "active_link": link,
        }
        mail_subject = CONF["SIGNUP_MAIL_TITLE"] % args
        mail_to = user.email
        mail_from = CONF["smtp_username"]
        mail_body = CONF["SIGNUP_MAIL_CONTENT"] % args
        return (mail_from, mail_to, mail_subject, mail_body)

    def send_active_email(self, user, mail_payload=None):
        if mail_payload is None:
            mail_payload = self._build_active_mail(user)
        _send_mail_payload(mail_payload)

    @js
    async def post(self):
        if not feature_modules.module_enabled(feature_modules.MODULE_MULTIUSER):
            return feature_modules.module_disabled_error(feature_modules.MODULE_MULTIUSER)
        if not CONF.get("ALLOW_REGISTER", False):
            return {"err": "permission.denied", "msg": _("当前站点已关闭注册")}
        captcha_err = captcha.verify_request(self, "sign_up")
        if captcha_err:
            return captcha_err

        email = self.get_argument("email", "").strip()
        nickname = self.get_argument("nickname", "").strip()
        username = self.get_argument("username", "").strip().lower()
        password = self.get_argument("password", "").strip()
        if not nickname or not username or not password:
            return {"err": "params.invalid", "msg": _("用户名或密码无效")}

        if not re.match(Reader.RE_EMAIL, email):
            return {"err": "params.email.invalid", "msg": _("Email无效")}
        if (
            len(username) < 3
            or len(username) > 20
            or not re.match(Reader.RE_USERNAME, username)
        ):
            return {"err": "params.username.invalid", "msg": _("用户名无效")}
        if (
            len(password) < 6
            or len(password) > 20
            or not re.match(Reader.RE_PASSWORD, password)
        ):
            return {"err": "params.password.invalid", "msg": _("密码无效")}

        user = (
            self.sqlite_session.query(Reader)
            .filter(Reader.username == username)
            .first()
        )
        if user:
            return {"err": "params.username.exist", "msg": _("用户名已被使用")}
        user = self.sqlite_session.query(Reader).filter(Reader.email == email).first()
        if user:
            return {"err": "params.email.exist", "msg": _("邮箱地址已被使用")}

        user = Reader()
        user.apply_signup_defaults(CONF)
        user.username = username
        user.name = nickname
        user.email = email
        user.avatar = "reader.svg"
        user.create_time = datetime.datetime.now()
        user.update_time = datetime.datetime.now()
        user.access_time = datetime.datetime.now()
        user.extra = {"kindle_email": ""}
        user.set_secure_password(password)
        try:
            user.save()
        except Exception:
            logging.error(traceback.format_exc())
            return {"err": "db.error", "msg": _("系统异常，请重试或更换注册信息")}
        user_id = user.id
        username_log = user.username
        user_is_active = bool(user.active)
        session_factory = None
        try:
            mail_payload = self._build_active_mail(user)
            session_factory = _independent_session_factory(self)
            # SMTP/DNS 阻塞调用放到邮件线程池，避免卡住 Tornado ioloop；失败仍回滚用户。
            await utils.run_in_mail_threadpool(_send_mail_payload, mail_payload)
        except Exception:
            logging.exception(
                "Send activation email failed for user %s", username_log
            )
            if user_is_active:
                # 自动审批等已激活账号不依赖激活邮件，邮件失败不应阻断注册/删除账号。
                return {"err": "ok"}
            # 激活邮件发送失败时回滚刚创建的用户，避免留下无法激活/无法登录的账号，
            # 让用户在 SMTP 恢复后可以直接用原用户名重新注册。await 之后不能用
            # self.sqlite_session（可能已被并发请求 on_finish 关闭/移除），改用独立 Session。
            if session_factory is not None:
                _delete_user_after_failed_mail(session_factory, user_id, username_log)
            return {
                "err": "email.server_error",
                "msg": _("激活邮件发送失败，请稍后重试"),
            }
        return {"err": "ok"}


class UserNew(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_MULTIUSER

    @js
    @auth
    def post(self):
        if not self.admin_user:
            return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}

        email = self.get_argument("email", "").strip()
        nickname = self.get_argument("nickname", "").strip()
        username = self.get_argument("username", "").strip().lower()
        password = self.get_argument("password", "").strip()
        if not nickname or not username or not password:
            return {"err": "params.invalid", "msg": _("用户名或密码无效")}

        if not re.match(Reader.RE_EMAIL, email):
            return {"err": "params.email.invalid", "msg": _("Email无效")}
        if (
            len(username) < 3
            or len(username) > 20
            or not re.match(Reader.RE_USERNAME, username)
        ):
            return {"err": "params.username.invalid", "msg": _("用户名无效")}
        if (
            len(password) < 6
            or len(password) > 20
            or not re.match(Reader.RE_PASSWORD, password)
        ):
            return {"err": "params.password.invalid", "msg": _("密码无效")}

        user = (
            self.sqlite_session.query(Reader)
            .filter(Reader.username == username)
            .first()
        )
        if user:
            return {"err": "params.username.exist", "msg": _("用户名已被使用")}
        user = self.sqlite_session.query(Reader).filter(Reader.email == email).first()
        if user:
            return {"err": "params.email.exist", "msg": _("邮箱地址已被使用")}

        user = Reader()
        user.apply_signup_defaults(CONF)
        user.username = username
        user.name = nickname
        user.email = email
        user.avatar = "reader.svg"
        user.create_time = datetime.datetime.now()
        user.update_time = datetime.datetime.now()
        user.access_time = datetime.datetime.now()
        user.active = True
        user.extra = {"kindle_email": ""}
        user.set_secure_password(password)
        try:
            user.save()
        except:
            logging.error(traceback.format_exc())
            return {"err": "db.error", "msg": _("系统异常，请重试或更换注册信息")}

        return {"err": "ok", "msg": _("用户添加成功")}


class AdminUsersBatchPermissions(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_MULTIUSER

    PERMISSION_FIELDS = {
        "can_login": "l",
        "can_upload": "u",
        "can_save": "s",
        "can_edit": "e",
        "can_delete": "d",
        "can_push": "p",
        "can_read": "r",
    }

    @js
    @auth
    def post(self):
        if not self.admin_user:
            return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}

        data = tornado.escape.json_decode(self.request.body or b"{}")
        raw_ids = data.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return {"err": "params.invalid", "msg": _("请先选择用户")}
        try:
            user_ids = sorted({int(uid) for uid in raw_ids})
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("用户参数错误")}

        permissions = data.get("permissions")
        if not isinstance(permissions, dict):
            return {"err": "params.permission.invalid", "msg": _("权限参数不对")}
        operations = []
        for field, code in self.PERMISSION_FIELDS.items():
            if field not in permissions:
                continue
            if not isinstance(permissions[field], bool):
                return {"err": "params.permission.invalid", "msg": _("权限参数不对")}
            operations.append(code if permissions[field] else code.upper())
        if not operations:
            return {"err": "params.permission.invalid", "msg": _("权限参数不对")}

        users = (
            self.sqlite_session.query(Reader)
            .filter(Reader.id.in_(user_ids))
            .all()
        )
        if not users:
            return {"err": "params.user.not_exist", "msg": _("用户ID错误")}

        for user in users:
            old_permission = user.permission or ""
            user.set_permission("".join(operations))
            if user.can_login() is False and (
                "l" in old_permission or "L" not in old_permission
            ):
                user.increment_auth_version()
                audit_auth(
                    "AUTH_SESSION_REVOKED",
                    "admin_batch_permission",
                    user.username,
                    self.request.remote_ip,
                    user_id=user.id,
                )
            user.save()

        return {"err": "ok", "msg": _("权限设置成功"), "updated": len(users)}


class UserSendActive(SignUp):
    """重新发送激活邮件。

    注意：@auth 要求 current_user 已通过激活/可登录校验，因此未激活账号无法通过该
    端点自助重发（激活邮件失败时注册流程已回滚账号）；保留该端点仅为已登录用户主动
    触发发送，不新增匿名公开入口。
    """

    @js
    @auth
    async def get(self):
        user = self.current_user
        # await 之后不能读 ORM 属性：并发请求 commit/close 会让 user expired/detached
        username_log = getattr(user, "username", "")
        try:
            mail_payload = self._build_active_mail(user)
            await utils.run_in_mail_threadpool(_send_mail_payload, mail_payload)
        except Exception:
            logging.exception(
                "Send activation email failed for user %s", username_log
            )
            return {
                "err": "email.server_error",
                "msg": _("激活邮件发送失败，请稍后重试"),
            }
        return {"err": "ok"}

    async def post(self):
        return await self.get()


class UserActive(SignUp):
    def get(self, username, code):
        return self.check_active_code(username, code)

    def post(self, username, code):
        return self.check_active_code(username, code)


class SignIn(BaseHandler):
    @js
    def post(self):
        username = self.get_argument("username", "").strip().lower()
        password = self.get_argument("password", "").strip()
        ip = self.request.remote_ip
        decision = login_rate_limiter.check("web", username, ip)
        if decision.blocked:
            audit_auth("AUTH_RATE_LIMITED", "web", username, ip, retry_after=decision.retry_after)
            return {"err": "auth.rate_limited", "msg": _("尝试次数过多，请5分钟后再试"), "retry_after": decision.retry_after}
        captcha_err = captcha.verify_request(self, "sign_in")
        if captcha_err:
            return captcha_err
        if not username or not password:
            return {"err": "params.invalid", "msg": _("用户名或密码错误")}
        user = self.sqlite_session.query(Reader).filter(Reader.username == username).first()
        if not user:
            verify_dummy_password(password)
            login_rate_limiter.record_failure("web", username, ip)
            audit_auth("AUTH_LOGIN_FAILED", "web", username, ip, reason="no_user")
            return {"err": "params.invalid", "msg": _("用户名或密码错误")}
        verified = user.verify_password(password)
        if not verified.ok:
            locked = login_rate_limiter.record_failure("web", username, ip)
            audit_auth("AUTH_LOGIN_FAILED", "web", username, ip, user_id=user.id, reason="bad_password")
            if locked.blocked:
                return {"err": "auth.rate_limited", "msg": _("尝试次数过多，请5分钟后再试"), "retry_after": locked.retry_after}
            return {"err": "params.invalid", "msg": _("用户名或密码错误")}
        if not user.is_active():
            login_rate_limiter.record_failure("web", username, ip)
            audit_auth("AUTH_LOGIN_FAILED", "web", username, ip, user_id=user.id, reason="inactive")
            return {"err": "permission.inactive", "msg": _("用户未激活！请检查注册邮箱以完成激活或者联系管理员在用户管理中激活")}
        if not user.can_login():
            login_rate_limiter.record_failure("web", username, ip)
            audit_auth("AUTH_LOGIN_FAILED", "web", username, ip, user_id=user.id, reason="no_login_permission")
            return {"err": "permission", "msg": _("目前无权登录！请联系管理员在用户管理中检查登录权限")}
        login_rate_limiter.record_success("web", username, ip)
        if verified.needs_upgrade:
            user.upgrade_password(password)
        audit_auth("AUTH_LOGIN_SUCCESS", "web", username, ip, user_id=user.id)
        logging.debug("PERM = %s", user.permission)
        if not self.establish_web_login(user, scope="web"):
            return {"err": "server.error", "msg": _("登录失败，请稍后重试")}
        return {"err": "ok", "msg": _("ok")}


class UserReset(BaseHandler):
    RESET_RESPONSE = _("如果账号和邮箱匹配，重置邮件已发送")

    def _client_ip(self):
        return self.request.remote_ip

    def _rate_limited(self, username):
        decision = login_rate_limiter.check("reset", username, self._client_ip())
        if not decision.blocked:
            return None
        audit_auth("AUTH_RATE_LIMITED", "reset", username, self._client_ip(), retry_after=decision.retry_after)
        return {"err": "auth.rate_limited", "msg": _("尝试次数过多，请5分钟后再试"), "retry_after": decision.retry_after}

    @js
    def get(self):
        token = self.get_argument("token", "").strip()
        user = Reader.get_by_reset_token(token)
        if not user or not user.password_reset_valid(token):
            return {"err": "reset.token_invalid", "msg": _("重置链接无效或已过期")}
        return {"err": "ok", "username": user.username}

    @js
    async def post(self):
        email = self.get_argument("email", "").strip().lower()
        username = self.get_argument("username", "").strip().lower()
        limited = self._rate_limited(username)
        if limited:
            return limited
        captcha_err = captcha.verify_request(self, "reset_request")
        if captcha_err:
            return captcha_err
        if not username or not email:
            return {"err": "params.invalid", "msg": _("请输入用户名和邮箱")}
        user = self.sqlite_session.query(Reader).filter(Reader.username == username, Reader.email == email).first()
        if not user or not user.is_active() or not user.can_login():
            verify_dummy_password(username)
            login_rate_limiter.record_failure("reset", username, self._client_ip())
            audit_auth("AUTH_RESET_REQUESTED", "reset", username, self._client_ip(), result="ignored")
            return {"err": "ok", "msg": self.RESET_RESPONSE}
        retry_after = user.password_reset_retry_after()
        if retry_after:
            login_rate_limiter.record_failure("reset", username, self._client_ip())
            audit_auth("AUTH_RESET_REQUESTED", "reset", username, self._client_ip(), result="retry_after")
            return {"err": "ok", "msg": self.RESET_RESPONSE}
        raw_token = secrets.token_urlsafe(32)
        token_hash = Reader.hash_reset_token(raw_token)
        now = datetime.datetime.now()
        user_id = user.id
        mail_to = user.email
        username_for_mail = user.username
        try:
            user.reset_token_hash = token_hash
            user.reset_expires_at = now + datetime.timedelta(minutes=30)
            user.reset_used_at = None
            user.reset_requested_at = now
            # 先提交 token 再 await 发信：ScopedSession 是线程本地的，Tornado ioloop
            # 单线程下并发请求共享同一 Session，跨 await 持有未提交事务会被其它
            # 请求的 on_finish close/remove 回滚，导致邮件已发但 token 丢失。
            self.sqlite_session.commit()
        except Exception:
            self.sqlite_session.rollback()
            logging.error("Failed to persist password reset token for user %s", user_id, exc_info=True)
            return {"err": "db.error", "msg": _("系统繁忙，请稍后重试")}
        session_factory = _independent_session_factory(self)

        site_url = str(CONF.get("SITE_URL", "") or "").strip().rstrip("/") or self.get_site_url()
        reset_link = "%s/reset-password?token=%s" % (site_url, urllib.parse.quote(raw_token))
        args = {
            "site_title": CONF["site_title"],
            "username": username_for_mail,
            "reset_link": reset_link,
            "password": reset_link,
            "site_url": site_url,
        }
        try:
            title_template = CONF["RESET_MAIL_TITLE"]
            body_template = CONF["RESET_MAIL_CONTENT"]
            if "%(reset_link)s" not in body_template and "%(password)s" in body_template:
                body_template = body_template.replace("%(password)s", "%(reset_link)s")
            mail_subject = _(title_template) % args
            mail_body = _(body_template) % args
            mail_payload = (CONF["smtp_username"], mail_to, mail_subject, mail_body)
            # 主题/正文在主线程构造完成，阻塞的 SMTP 发送放进邮件线程池，避免冻结 ioloop。
            await utils.run_in_mail_threadpool(_send_mail_payload, mail_payload)
        except Exception:
            logging.exception(
                "Failed to send password reset email for user %s", user_id
            )
            # await 之后不能再用 self.sqlite_session（可能已被并发请求关闭/移除），
            # 用独立 Session 按 token_hash 核对后撤销，避免误清更新的 token。
            _revoke_reset_token_in_cleanup_session(session_factory, user_id, token_hash)
            login_rate_limiter.record_failure("reset", username, self._client_ip())
            audit_auth("AUTH_RESET_MAIL_FAILED", "reset", username, self._client_ip(), user_id=user_id)
            return {"err": "mail.send_failed", "msg": _("重置邮件发送失败，请检查邮箱设置或稍后重试")}
        login_rate_limiter.record_success("reset", username, self._client_ip())
        audit_auth("AUTH_RESET_REQUESTED", "reset", username, self._client_ip(), user_id=user_id, result="sent")
        return {"err": "ok", "msg": self.RESET_RESPONSE}


class UserResetConfirm(BaseHandler):
    @js
    def post(self):
        token = self.get_argument("token", "").strip()
        password = self.get_argument("password", "").strip()
        password2 = self.get_argument("password2", "").strip()
        ip = self.request.remote_ip
        limited = login_rate_limiter.check("reset", "", ip)
        if limited.blocked:
            return {"err": "auth.rate_limited", "msg": _("尝试次数过多，请5分钟后再试"), "retry_after": limited.retry_after}
        if not token:
            return {"err": "reset.token_invalid", "msg": _("重置链接无效或已过期")}
        if password != password2 or len(password) < 6 or len(password) > 20 or not re.match(Reader.RE_PASSWORD, password):
            return {"err": "params.password.invalid", "msg": _("两次输入的密码不一致或密码不符合规则")}
        captcha_err = captcha.verify_request(self, "reset_confirm")
        if captcha_err:
            return captcha_err
        user = Reader.get_by_reset_token(token)
        if not user or not user.password_reset_valid(token):
            login_rate_limiter.record_failure("reset", "", ip)
            audit_auth("AUTH_RESET_FAILED", "reset", "", ip, reason="invalid_token")
            return {"err": "reset.token_invalid", "msg": _("重置链接无效或已过期")}
        if not user.complete_password_reset(token, password):
            return {"err": "reset.token_invalid", "msg": _("重置链接无效或已过期")}
        login_rate_limiter.record_success("reset", user.username, ip)
        self.clear_refresh_cookie()
        self.set_secure_cookie("user_id", "")
        self.set_secure_cookie("auth_version", "")
        self.set_secure_cookie("lt", "")
        self.set_secure_cookie("admin_id", "")
        self.set_secure_cookie("admin_auth_version", "")
        fp_binding.clear_bind(self)
        fp_binding.clear_sec_pass(self)
        audit_auth("AUTH_RESET_SUCCEEDED", "reset", user.username, ip, user_id=user.id)
        return {"err": "ok", "msg": _("密码已重置，请使用新密码登录")}


class SignOut(BaseHandler):
    @js
    @auth
    def get(self):
        self.set_secure_cookie("user_id", "")
        self.set_secure_cookie("auth_version", "")
        self.set_secure_cookie("admin_id", "")
        self.set_secure_cookie("admin_auth_version", "")
        self.clear_refresh_cookie()
        fp_binding.clear_bind(self)
        fp_binding.clear_sec_pass(self)
        return {"err": "ok", "msg": _("你已成功退出登录。")}

    @js
    @auth
    def post(self):
        return self.get()


class RefreshSession(BaseHandler):
    """refresh cookie 换新会话；缺失、过期或密码已变更时回 user.need_login。"""

    @js
    def post(self):
        user = self.refresh_login_user()
        if not user:
            return self.need_login_payload(_("登录已过期，请重新登录"))
        return {
            "err": "ok",
            "msg": _("ok"),
            "user": {
                "id": user.id,
                "username": user.username,
                "nickname": user.name or "",
                "is_login": True,
                "is_guest": False,
                "is_admin": user.is_admin(),
            },
        }


class UserMessages(BaseHandler):
    @js
    def get(self):
        rsp = {"err": "ok", "messages": [], "total_unread": 0}
        user = self.current_user
        if not user:
            return rsp
        try:
            after_id = int(self.get_argument("after_id", 0) or 0)
        except ValueError:
            after_id = 0
        rows, total = Message.unread_page(self.sqlite_session, user.id, after_id=after_id)
        rsp["messages"] = [m.to_brief() for m in rows]
        rsp["total_unread"] = total
        return rsp

    @js
    @auth
    def post(self):
        data = tornado.escape.json_decode(self.request.body)
        if "id" not in data:
            return {"err": "params.invalid", "msg": _("ID错误")}
        msg = (
            self.sqlite_session.query(Message).filter(Message.id == data["id"]).first()
        )
        if not msg:
            # 消息不存在，可能已经被删除了，直接返回成功
            return {"err": "ok"}

        try:
            msg = self.sqlite_session.merge(msg)
            msg.unread = False
            msg.update_time = datetime.datetime.now()
            msg.save()
        except Exception as e:
            logging.error("Mark message as read failed: %s", e)
        return {"err": "ok"}


class UserMessagesClear(BaseHandler):
    @js
    @auth
    def post(self):
        if not self.current_user:
            return {"err": "ok"}
        self.sqlite_session.query(Message).filter(
            Message.reader_id == self.current_user.id, Message.unread.is_(True)
        ).update({"unread": False, "update_time": datetime.datetime.now()}, synchronize_session=False)
        self.sqlite_session.commit()
        return {"err": "ok"}


class UserInfo(BaseHandler):
    _history_existing = frozenset()

    def _existing_book_ids(self, ids):
        return {b["id"] for b in self.calibre_db.get_data_as_dict(ids=ids, **calibre_fast.list_kwargs())}

    async def _load_history_existing(self):
        user = self.current_user
        if not user or not user.extra:
            return
        ids = sorted({b["id"] for k, v in user.extra.items() if k.endswith("_history") for b in v[:24]})
        if ids:
            self._history_existing = await self.run_calibre_read_async(self._existing_book_ids, ids)

    def get_user_info(self, detail):
        enable_vip_quota = CONF.get(ENABLE_VIP_QUOTA_KEY, False)
        if enable_vip_quota:
            user = self.get_current_user_sync()
        else:
            user = self.get_current_user()
        d = {
            "avatar": "https://tva1.sinaimg.cn/default/images/default_avatar_male_50.gif",
            "is_login": False,
            "is_admin": False,
            "nickname": "",
            "email": "",
            "kindle_email": "",
            "extra": {},
            # 未登录 / 访客也返回空外观，保证前端 rsp.user.appearance 恒为对象
            "appearance": {},
            "language": "",
        }

        if not user:
            if BookAccessService.guest_read_allowed(self):
                return {
                    "is_login": False,
                    "is_admin": False,
                    "is_active": True,
                    "is_guest": True,
                    "nickname": _("访客"),
                    "username": _("访客"),
                    "email": "",
                    "extra": {},
                    "appearance": {},
                    "language": "",
                    "create_time": "",
                    "podcast_token": "",
                }
            return d

        enable_review = CONF.get("ENABLE_BOOK_REVIEW", True) and feature_modules.module_enabled(
            feature_modules.MODULE_SHARED_READING
        )

        d.update(
            {
                "is_login": True,
                "is_guest": False,
                "is_admin": user.is_admin(),
                "is_active": user.is_active(),
                "nickname": user.name or "",
                "username": user.username,
                "email": user.email,
                "extra": {},
                "create_time": user.create_time.strftime("%Y-%m-%d %H:%M:%S"),
                "podcast_token": user.podcast_token or "",
                "allow_statistic": user.allow_statistic,
                "allow_user_disable_statistic": CONF.get(
                    "ALLOW_USER_DISABLE_STATISTIC", False
                ),
                "total_reading_seconds": user.total_reading_seconds or 0,
                "download_count": user.download_count or 0,
                "show_home_recommendations": user.show_home_recommendations,
                "allow_review": user.allow_review
                and enable_review,  # 是否允许发表评论（管理员可禁止）
            }
        )
        if enable_vip_quota:
            d["vipquota"] = user.vipquota or 0
            d["vip_expire"] = (
                user.vipexpire.strftime("%Y-%m-%d") if user.vipexpire else ""
            )

        if user.avatar:
            if user.avatar.startswith("http"):
                gravatar_url = "https://www.gravatar.com"
                d["avatar"] = user.avatar.replace("http://", "https://").replace(
                    gravatar_url, CONF.get("avatar_service", "")
                )
            else:
                d["avatar"] = self.site_url + "/avatar/%s" % user.avatar
        # 与 kindle_email 一样，不论 detail 与否都返回，见 plan/Social_Reading_Plan.md §2.2
        d["show_other_annotations"] = (user.extra or {}).get(
            "show_other_annotations", True
        )
        d["share_annotations"] = (user.extra or {}).get("share_annotations", True)
        # 外观设置（顶栏品牌色 / 侧栏图标配色 / 深浅色等）。用户没保存过时返回 {}，
        # 前端据此沿用「本地缓存 → 站点默认 sys.theme → 内置默认」的回退顺序；
        # 保存入口是 POST /api/user/appearance（下方 UserAppearance）。
        d["appearance"] = read_appearance(user)
        d["language"] = normalize_user_language(
            (user.extra or {}).get(USER_LANGUAGE_KEY)
            if isinstance(user.extra, dict)
            else ""
        )
        if user.extra:
            d["kindle_email"] = user.extra.get("kindle_email", "")
            # 上次分享到邮箱的收件人（BookSendToMail 入队推送时写入），
            # 供分享对话框"发送给上次分享的邮箱"一键填入
            d["last_share_email"] = user.extra.get("last_share_email", "")
            if detail:
                for k, v in user.extra.items():
                    if k in (APPEARANCE_KEY, USER_LANGUAGE_KEY):
                        # 已作为 d["appearance"] / d["language"] 单独下发，不在这里重复一份
                        continue
                    if k.endswith("_history"):
                        show = {b["id"] for b in v[:24]} & self._history_existing
                        n = []
                        for b in v:
                            if b["id"] not in show:
                                continue
                            b["img"] = (
                                self.cdn_url
                                + "/get/cover/%(id)s.jpg?t=%(timestamp)s" % b
                            )
                            b["href"] = "/book/%(id)s" % b
                            b["thumb"] = (
                                self.cdn_url
                                + "/get/thumb_240_320/%(id)s.jpg?t=%(timestamp)s&size=240x320"
                                % b
                            )
                            n.append(b)
                        v = n[:12]

                    d["extra"][k] = v

        return d

    @js
    async def get(self):
        if CONF.get("installed", None) is False:
            return {"err": "not_installed"}

        detail = self.get_argument("detail", "")
        if detail:
            await self._load_history_existing()
        sys_info = {} if detail else await self.get_sys_info_async()
        rsp = {
            "err": "ok",
            "cdn": self.cdn_url,
            "sys": sys_info,
            "user": self.get_user_info(detail),
        }
        if not (rsp.get("user") or {}).get("is_login") and self.session_stale_reason():
            rsp["session_replaced"] = True
        return rsp


class WhoAmI(BaseHandler):
    @js
    def get(self):
        user = self.current_user
        if not user:
            if BookAccessService.guest_read_allowed(self):
                return {
                    "err": "ok",
                    "userId": 999999,
                    "canRead": True,
                    "isActive": True,
                    "is_guest": True,
                }
            else:
                return self.need_login_payload()
        return {
            "err": "ok",
            "userId": user.id,
            "username": user.username,
            "canRead": user.can_read(),
            "isActive": user.is_active(),
            "is_guest": False,
        }


class UserVipInfo(BaseHandler):
    @js
    @auth
    def get(self):
        enable_vip_quota = CONF.get(ENABLE_VIP_QUOTA_KEY, False)
        if not enable_vip_quota:
            return {
                "err": "ok",
                "vipquota": 0,
                "vip_expire": "",
            }

        user = self.get_current_user_sync()
        return {
            "err": "ok",
            "vipquota": user.vipquota or 0,
            "vip_expire": user.vipexpire.strftime("%Y-%m-%d") if user.vipexpire else "",
        }


class AccessCode(BaseHandler):
    def should_be_invited(self):
        pass

    @js
    def get(self):
        captcha_conf = {
            "enabled": captcha.is_enabled(),
            "provider": captcha.effective_provider(),
        }
        if not self.need_invited():
            return {"err": "free", "msg": _("无需访问码"), "captcha": captcha_conf}
        if self.invited_code_is_ok():
            return {"err": "free", "msg": _("已输入访问码"), "captcha": captcha_conf}
        return {"err": "ok", "msg": "", "welcome": CONF["INVITE_MESSAGE"], "captcha": captcha_conf}

    @js
    def post(self):
        captcha_err = captcha.verify_request(self, "access")
        if captcha_err:
            return captcha_err
        content_type = str(self.request.headers.get("Content-Type", "")).lower()
        if content_type.startswith("application/json"):
            data = tornado.escape.json_decode(self.request.body or b"{}")
        else:
            data = {"invite_code": self.get_argument("invite_code", "")}
        if not isinstance(data, dict):
            data = {}
        code = str(data.get("invite_code", "") or "").strip()
        if not code or code != CONF.get("INVITE_CODE", ""):
            return {"err": "params.invalid", "msg": _("访问码无效")}
        self.mark_invited()
        return {"err": "ok", "msg": ""}


class UserAvatar(BaseHandler):
    @js
    @auth
    def post(self):
        user = self.current_user
        if not user:
            raise web.HTTPError(403, reason="请先登录")
        fileinfo = self.request.files.get("avatar")
        if not fileinfo:
            return {"err": "params.invalid", "msg": _("未上传头像文件")}
        fileinfo = fileinfo[0]
        avatar_dir = os.path.join(CONF["static_path"], "avatar")
        os.makedirs(avatar_dir, exist_ok=True)

        avatar_file = f"{user.id}.png"
        avatar_path = os.path.join(avatar_dir, avatar_file)
        full_avatar_uri = self.site_url + "/avatar/%s" % avatar_file
        with open(avatar_path, "wb+") as f:
            f.write(fileinfo["body"])
        if user.avatar == avatar_file:
            return {"err": "ok", "msg": "", "avatar_url": full_avatar_uri}
        user.avatar = avatar_file
        try:
            user.save()
            return {
                "err": "ok",
                "msg": "",
                "avatar_url": self.site_url + "/avatar/%s" % user.avatar,
            }
        except:
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class PinItem(BaseHandler):
    """置顶作者或标签"""

    @js
    @auth
    def post(self):
        if not self.current_user:
            return {"err": "permission.not_login", "msg": _("请先登录")}

        data = tornado.escape.json_decode(self.request.body)
        item_type = data.get("item_type")  # 0:作者, 1:Tag
        value = data.get("value", "").strip()

        if item_type not in [0, 1]:
            return {"err": "params.invalid", "msg": _("类型参数无效")}

        if not value:
            return {"err": "params.invalid", "msg": _("值不能为空")}

        user_id = self.user_id()

        # 检查是否已经置顶
        existing = (
            self.sqlite_session.query(StickyItem)
            .filter(
                StickyItem.reader_id == user_id,
                StickyItem.item_type == item_type,
                StickyItem.value == value,
            )
            .first()
        )

        if existing:
            return {"err": "already_pinned", "msg": _("已经置顶过了")}

        # 检查该类型的置顶数量是否超过限制
        count = (
            self.sqlite_session.query(StickyItem)
            .filter(StickyItem.reader_id == user_id, StickyItem.item_type == item_type)
            .count()
        )

        if count >= 50:
            return {"err": "limit_exceeded", "msg": _("置顶数量已达上限(50个)")}

        # 创建置顶项
        sticky_item = StickyItem(reader_id=user_id, item_type=item_type, value=value)
        self.sqlite_session.add(sticky_item)

        try:
            self.sqlite_session.commit()
            return {"err": "ok", "msg": _("置顶成功")}
        except Exception as e:
            logging.error("Pin item failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("置顶失败")}


class UserDevices(BaseHandler):
    """管理当前用户的阅读设备"""

    @js
    @auth
    def get(self):
        user_id = self.user_id()
        if user_id in _user_devices_cache:
            return {"err": "ok", "devices": _user_devices_cache[user_id]}
        devices = (
            self.sqlite_session.query(Device).filter(Device.reader_id == user_id).all()
        )
        result = [d.to_dict() for d in devices]
        _user_devices_cache[user_id] = result
        return {"err": "ok", "devices": result}

    @js
    @auth
    def post(self):
        user_id = self.user_id()
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}

        devices_data = data.get("devices", [])
        if not isinstance(devices_data, list):
            return {"err": "params.invalid", "msg": _("参数无效")}

        # Replace all existing devices for this user
        self.sqlite_session.query(Device).filter(Device.reader_id == user_id).delete()
        result = []
        for d in devices_data:
            device_type = d.get("type", "duokan")
            # FTP设备将扩展字段序列化为JSON存入mailbox
            if device_type == "ftp":
                ftp_extra = json.dumps(
                    {
                        "username": d.get("ftp_username", ""),
                        "password": d.get("ftp_password", ""),
                        "path": d.get("ftp_path", ""),
                    }
                )
                if len(ftp_extra) > 2048:
                    return {"err": "params.invalid", "msg": _("FTP配置信息过长")}
                mailbox = ftp_extra
            else:
                mailbox = d.get("mailbox", "")
            device = Device(
                reader_id=user_id,
                name=d.get("name", ""),
                device_type=device_type,
                ip=d.get("ip", ""),
                port=int(d.get("port", 12121)),
                schema=d.get("schema", "http"),
                mailbox=mailbox,
            )
            self.sqlite_session.add(device)
            result.append(device.to_dict())
        try:
            self.sqlite_session.commit()
            # Refresh cache
            _user_devices_cache[user_id] = result
            return {"err": "ok", "msg": _("设备保存成功")}
        except Exception as e:
            logging.error("Save user devices failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class UnpinItem(BaseHandler):
    """取消置顶作者或标签"""

    @js
    @auth
    def post(self):
        if not self.current_user:
            return {"err": "permission.not_login", "msg": _("请先登录")}

        data = tornado.escape.json_decode(self.request.body)
        item_type = data.get("item_type")  # 0:作者, 1:Tag
        value = data.get("value", "").strip()

        if item_type not in [0, 1]:
            return {"err": "params.invalid", "msg": _("类型参数无效")}

        if not value:
            return {"err": "params.invalid", "msg": _("值不能为空")}

        user_id = self.user_id()

        # 查找并删除置顶项
        sticky_item = (
            self.sqlite_session.query(StickyItem)
            .filter(
                StickyItem.reader_id == user_id,
                StickyItem.item_type == item_type,
                StickyItem.value == value,
            )
            .first()
        )

        if not sticky_item:
            return {"err": "not_found", "msg": _("未找到置顶项")}

        try:
            self.sqlite_session.delete(sticky_item)
            self.sqlite_session.commit()
            return {"err": "ok", "msg": _("取消置顶成功")}
        except Exception as e:
            logging.error("Unpin item failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("取消置顶失败")}


def _can_manage_reading_history(user):
    return bool(CONF.get("ALLOW_USER_DISABLE_STATISTIC", False) or user.is_admin())


def _history_permission_error():
    return {"err": "permission", "msg": _("当前不允许清空阅读历史")}


def _parse_history_date(raw):
    if not raw:
        return None
    try:
        return datetime.datetime.strptime(raw, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


class UserHistoryClear(BaseHandler):
    """清空用户阅读历史（物理删除 Reading(action=read) 记录）"""

    @js
    @auth
    def post(self):
        user = self.current_user
        if not user:
            return {"err": "auth.error", "msg": _("请先登录")}
        if not _can_manage_reading_history(user):
            return _history_permission_error()
        try:
            deleted = ReadingHistoryService.delete(user.id)
            return {"err": "ok", "deleted": deleted}
        except Exception as e:
            logging.error("Clear read history failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class UserReadingHistorySummary(BaseHandler):
    """阅读历史删除前的范围统计（条数/书数/时长/日期区间）"""

    @js
    @auth
    def get(self):
        user = self.current_user
        if not user:
            return {"err": "auth.error", "msg": _("请先登录")}
        if not _can_manage_reading_history(user):
            return _history_permission_error()
        try:
            return {"err": "ok", "summary": ReadingHistoryService.summary(user.id)}
        except Exception as e:
            logging.error("Read history summary failed: %s", e)
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class UserReadingHistoryBooks(BaseHandler):
    """按书聚合的阅读历史（管理弹窗数据源）"""

    @js
    @auth
    async def get(self):
        user = self.current_user
        if not user:
            return {"err": "auth.error", "msg": _("请先登录")}
        if not _can_manage_reading_history(user):
            return _history_permission_error()
        try:
            rows = ReadingHistoryService.book_summaries(user.id)
            ids = [row["book_id"] for row in rows]
            books_by_id = {}
            if ids:
                books = await self.run_calibre_read_async(
                    self.calibre_db.get_data_as_dict, ids=ids
                )
                books_by_id = {b["id"]: b for b in books}
            result = []
            for row in rows:
                b = books_by_id.get(row["book_id"])
                item = dict(row)
                if not b:
                    item.update(
                        {
                            "missing": True,
                            "title": "",
                            "author": "",
                            "img": "",
                            "thumb": "",
                            "href": "",
                        }
                    )
                else:
                    timestamp = 0
                    if row["last_read"]:
                        timestamp = int(
                            datetime.datetime.fromisoformat(row["last_read"])
                            .replace(tzinfo=datetime.timezone.utc)
                            .timestamp()
                        )
                    cover_url = self.cdn_url + "/get/cover/%(id)s.jpg?t=%(timestamp)s" % {
                        "id": b["id"],
                        "timestamp": timestamp,
                    }
                    thumb_url = self.cdn_url + "/get/thumb_240_320/%(id)s.jpg?t=%(timestamp)s&size=240x320" % {
                        "id": b["id"],
                        "timestamp": timestamp,
                    }
                    item.update(
                        {
                            "missing": False,
                            "title": b.get("title") or "",
                            "author": ", ".join(b.get("authors") or []),
                            "img": cover_url,
                            "thumb": thumb_url,
                            "href": "/book/%d" % b["id"],
                        }
                    )
                result.append(item)
            return {"err": "ok", "books": result}
        except Exception as e:
            logging.error("Read history book summaries failed: %s", e)
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class UserReadingHistoryBook(BaseHandler):
    """单本书的阅读历史明细/删除（按天分桶，date 省略时删除整本）"""

    @js
    @auth
    def get(self, id):
        user = self.current_user
        if not user:
            return {"err": "auth.error", "msg": _("请先登录")}
        if not _can_manage_reading_history(user):
            return _history_permission_error()
        book_id = int(id)
        try:
            return {
                "err": "ok",
                "book_id": book_id,
                "records": ReadingHistoryService.book_records(user.id, book_id),
            }
        except Exception as e:
            logging.error("Read history book records failed: %s", e)
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}

    @js
    @auth
    def delete(self, id):
        user = self.current_user
        if not user:
            return {"err": "auth.error", "msg": _("请先登录")}
        if not _can_manage_reading_history(user):
            return _history_permission_error()
        raw_date = self.get_query_argument("date", None)
        if raw_date is not None:
            date = _parse_history_date(raw_date)
            if date is None:
                return {"err": "params.invalid", "msg": _("日期格式错误")}
        else:
            date = None
        try:
            deleted = ReadingHistoryService.delete(user.id, book_id=int(id), date=date)
            return {"err": "ok", "deleted": deleted}
        except Exception as e:
            logging.error("Delete read history failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}


class UserReadingHistory(BaseHandler):
    """在线阅读历史（从 Reading(action=read) 表读取，替代旧的 extra.read_history）"""

    @js
    @auth
    def get(self):
        user = self.current_user
        rows = (
            self.sqlite_session.query(Reading)
            .filter(Reading.reader_id == user.id, Reading.action == Reading.ACTION_READ)
            .order_by(Reading.update_time.desc())
            .limit(24)
            .all()
        )
        ids = [r.book_id for r in rows]
        books_by_id = (
            {b["id"]: b for b in self.calibre_db.get_data_as_dict(ids=ids)}
            if ids
            else {}
        )
        result = []
        for r in rows:
            b = books_by_id.get(r.book_id)
            if not b:
                continue
            b = dict(b)
            b["timestamp"] = int(
                r.update_time.replace(tzinfo=datetime.timezone.utc).timestamp()
            )
            b["pubdate"] = None
            b["last_modified"] = None
            b["img"] = self.cdn_url + "/get/cover/%(id)s.jpg?t=%(timestamp)s" % b
            b["href"] = "/book/%(id)s" % b
            b["thumb"] = (
                self.cdn_url
                + "/get/thumb_240_320/%(id)s.jpg?t=%(timestamp)s&size=240x320" % b
            )
            result.append(b)
            if len(result) >= 12:
                break
        logging.info(result)
        return {"err": "ok", "books": result}


def _parse_reader_id(raw):
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


class UserReadingDashboard(BaseHandler):
    """首页阅读统计 Banner 数据源（见 document/Reading_Dashboard_Design.md）"""

    @js
    @auth
    async def get(self):
        from webserver.services import reading_dashboard_service

        # ENABLE_HOMEPAGE_READING_STATS 只管首页（?home=1）；阅读记录页/管理端不受影响
        if reading_dashboard_service.homepage_stats_disabled(self.get_argument("home", "") == "1"):
            return {"err": "ok", "enabled": False}

        reader_id = self.current_user.id
        uid = self.get_argument("uid", "").strip()
        if uid:
            if not self.is_admin():
                return {"err": "failed", "msg": "permission denied"}
            reader_id = _parse_reader_id(uid)
            if reader_id is None:
                return {"err": "failed", "msg": "user not found"}

        def _job(session):
            reader = session.get(Reader, reader_id)
            if reader is None:
                return "not_found"
            return reading_dashboard_service.get_stats(session, reader, self.calibre_db)

        stats = await self.run_sqlite_async(_job)
        if stats == "not_found":
            return {"err": "failed", "msg": "user not found"}

        # 「即将读完」卡：service 只给 book_id/进度原始行，这里补书目信息；书已删除的跳过
        near_books = []
        books_by_id = {}
        raw_rows = stats.pop("near_finish", [])
        if raw_rows:
            ids = [row["book_id"] for row in raw_rows]
            books = await self.run_calibre_read_async(self.calibre_db.get_data_as_dict, ids=ids)
            books_by_id = {b["id"]: b for b in books}
        for row in raw_rows:
            b = books_by_id.get(row["book_id"])
            if not b:
                continue
            near_books.append(
                {
                    "book_id": row["book_id"],
                    "progress_percent": row["progress_percent"],
                    "total_seconds": row["total_seconds"],
                    "title": b.get("title"),
                    "author": ", ".join(b.get("authors") or []),
                    "href": "/book/%d" % row["book_id"],
                    "thumb": self.cdn_url + "/get/thumb_240_320/%(id)s.jpg?size=240x320" % b,
                }
            )
        stats["near_finish_books"] = near_books
        stats["near_finish_avg_percent"] = (
            round(sum(b["progress_percent"] for b in near_books) / len(near_books), 1)
            if near_books
            else 0.0
        )
        return dict({"err": "ok", "enabled": True}, **stats)


class UserReadingRange(BaseHandler):
    """阅读记录仪表盘：任意日期区间的逐日阅读聚合（周/月/年/总四种时间档的数据源）

    ?start=YYYY-MM-DD&end=YYYY-MM-DD；admin 可 ?uid= 查他人（对齐 UserReadingDashboard）。
    解析与钳制（跨度上限 / end≤今天）统一走 reading_dashboard_service.normalize_range。
    """

    @js
    @auth
    async def get(self):
        from webserver.services import reading_dashboard_service

        # 该开关只门控首页请求（?home=1）：阅读记录页的时间档切换不受影响
        if reading_dashboard_service.homepage_stats_disabled(self.get_argument("home", "") == "1"):
            return {"err": "ok", "enabled": False}

        reader_id = self.current_user.id
        uid = self.get_argument("uid", "").strip()
        if uid:
            if not self.is_admin():
                return {"err": "failed", "msg": "permission denied"}
            reader_id = _parse_reader_id(uid)
            if reader_id is None:
                return {"err": "failed", "msg": "user not found"}

        rng = reading_dashboard_service.normalize_range(
            self.get_argument("start", ""), self.get_argument("end", ""),
            site_time.site_today(),
        )
        if rng is None:
            return {"err": "failed", "msg": "invalid date range"}
        start, end = rng

        def _job(session):
            if uid and session.get(Reader, reader_id) is None:
                return None
            return reading_dashboard_service.get_range_days(session, reader_id, start, end)

        days = await self.run_sqlite_async(_job)
        if days is None:
            return {"err": "failed", "msg": "user not found"}
        return {"err": "ok", "enabled": True, "days": days}


class UserReadingLeaderboard(BaseHandler):
    """阅读时长排行榜：本周 / 本月 / 总时长三档（各取前 N 名）

    全站统一榜单，与查看者无关，故无 uid/日期入参——三档窗口由服务端固定
    （周一起本周 / 本月 / 终身累计），前端只做展示，不暴露任意区间查询。
    """

    @js
    @auth
    async def get(self):
        from webserver.services import reading_dashboard_service

        # 排行榜卡在首页与阅读记录页共用；该开关只门控首页请求（?home=1）
        if reading_dashboard_service.homepage_stats_disabled(self.get_argument("home", "") == "1"):
            return {"err": "ok", "enabled": False}
        board = await self.run_sqlite_async(reading_dashboard_service.get_leaderboard)
        return {
            "err": "ok",
            "enabled": True,
            "limit": reading_dashboard_service.LEADERBOARD_LIMIT,
            "me_reader_id": self.current_user.id,
            **board,
        }


class UserExpectedItems(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_COMMUNITY

    @js
    @auth
    def get(self):
        user_list = {}
        user = self.get_argument("user", "").strip()

        if not self.is_admin() or not user:
            user_id = self.user_id()
        else:
            if user != "0":
                user_id = int(user)
            else:
                user_id = 0
                user_list = self.get_all_readers()

        items = []
        try:
            query = self.sqlite_session.query(ExpectedItem)
            if user_id > 0:
                query = query.filter(ExpectedItem.reader_id == user_id)
            items = query.order_by(ExpectedItem.create_time.desc()).all()
        except Exception as e:
            logging.error("Query expected items failed: %s", e)
            logging.info(traceback.format_exc())

        result = []
        for item in items:
            if user_list and item.reader_id not in user_list:
                continue
            result.append(
                {
                    "id": item.id,
                    "title": item.title,
                    "author": item.author or "",
                    "publisher": item.publisher or "",
                    "create_time": (
                        item.create_time.strftime("%Y-%m-%d")
                        if item.create_time
                        else ""
                    ),
                    "reader_id": item.reader_id,
                    "reader_name": user_list.get(item.reader_id, "%d" % item.reader_id),
                }
            )
        return {
            "err": "ok",
            "data": {"items": result, "is_admin": self.is_admin(), "users": user_list},
        }

    @js
    @auth
    def post(self):
        user_id = self.user_id()
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}

        title = data.get("title", "").strip()
        if not title:
            return {"err": "params.title.required", "msg": _("书名不能为空")}
        if len(title) > 256:
            return {"err": "params.title.too_long", "msg": _("书名过长")}

        author = data.get("author", "").strip()
        publisher = data.get("publisher", "").strip()

        item = ExpectedItem(
            reader_id=user_id,
            title=title,
            author=author,
            publisher=publisher,
        )
        self.sqlite_session.add(item)
        try:
            self.sqlite_session.commit()
            return {
                "err": "ok",
                "msg": _("添加成功"),
                "item": {
                    "id": item.id,
                    "title": item.title,
                    "author": item.author or "",
                    "publisher": item.publisher or "",
                    "create_time": (
                        item.create_time.strftime("%Y-%m-%d")
                        if item.create_time
                        else ""
                    ),
                },
            }
        except Exception as e:
            logging.error("Add expected item failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("添加失败")}

    @js
    @auth
    def delete(self):
        user_id = self.user_id()
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}

        item_id = data.get("id")
        if not item_id:
            return {"err": "params.id.required", "msg": _("ID不能为空")}

        item = (
            self.sqlite_session.query(ExpectedItem)
            .filter(
                ExpectedItem.id == item_id,
                ExpectedItem.reader_id == user_id,
            )
            .first()
        )
        if not item:
            return {"err": "not_found", "msg": _("未找到该登记项")}

        try:
            self.sqlite_session.delete(item)
            self.sqlite_session.commit()
            return {"err": "ok", "msg": _("删除成功")}
        except Exception as e:
            logging.error("Delete expected item failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("删除失败")}


class UserMemo(feature_modules.ModuleGateMixin, BaseHandler):
    """用户留言"""

    module_id = feature_modules.MODULE_COMMUNITY

    GUEST_DAILY_LIMIT = 20
    USER_DAILY_LIMIT = 10

    def _get_today_count(self, reader_id):
        """获取指定用户今日留言数量"""
        today_start = datetime.datetime.now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return (
            self.sqlite_session.query(Memo)
            .filter(
                Memo.reader_id == reader_id,
                Memo.create_date >= today_start,
            )
            .count()
        )

    def _update_memo(self, data, memo_id, user):
        existing = self.sqlite_session.query(Memo).filter(Memo.id == memo_id).first()
        if not existing:
            return {"err": "not_found", "msg": _("留言不存在")}

        action = data.get("action", "")
        if "action" in data and action not in (Memo.STAGE_DONE, Memo.STAGE_SUSPEND):
            return {"err": "param.invalid", "msg": _("参数无效")}

        if not user or (existing.reader_id != user.id and not user.is_admin()):
            return {"err": "permission.denied", "msg": _("无权操作")}

        has_update = False

        if "action" in data and action in (Memo.STAGE_DONE, Memo.STAGE_SUSPEND):
            if not user.is_admin():
                return {"err": "permission.denied", "msg": _("无权操作")}
            existing.stage = action
            has_update = True

        if "memo" in data:
            memo_content = data.get("memo", "").strip()
            if not memo_content:
                return {"err": "params.memo.required", "msg": _("留言内容不能为空")}
            if len(memo_content) > 2048:
                return {"err": "params.memo.too_long", "msg": _("留言内容过长")}
            existing.memo = memo_content
            has_update = True

        if "memo_type" in data:
            memo_type = data.get("memo_type", 0)
            if memo_type not in [0, 1, 2]:
                return {"err": "params.memo_type.invalid", "msg": _("留言类型无效")}
            existing.memo_type = memo_type
            has_update = True

        if "reply" in data or action in (Memo.STAGE_DONE, Memo.STAGE_SUSPEND):
            reply_content = data.get("reply", "").strip()
            if not reply_content:
                reply_content = _("完成")
            existing.reply = reply_content
            has_update = True

        if has_update:
            existing.update_date = datetime.datetime.now()
            try:
                self.sqlite_session.commit()

                # Send message to the user if exists
                if existing.reader_id > 0:
                    msg = ""
                    if action in (Memo.STAGE_DONE):
                        msg = _("您的留言已处理，回复内容为：{reply}").format(
                            reply=existing.reply
                        )
                    m = Message(existing.reader_id, "info", msg)
                    m.save()

                return {
                    "err": "ok",
                    "msg": (
                        _("处理成功")
                        if action in (Memo.STAGE_DONE, Memo.STAGE_SUSPEND)
                        else _("留言更新成功")
                    ),
                }
            except Exception as e:
                logging.error("Update memo failed: %s", e)
                self.sqlite_session.rollback()
                return {"err": "db.error", "msg": _("数据库操作异常，请重试")}
        else:
            return {"err": "ok", "msg": _("未修改任何内容")}

    @js
    @auth
    def get(self):
        user_param = self.get_argument("user", "").strip()
        if not self.is_admin() or not user_param:
            user_id = self.user_id()
        else:
            if user_param != "0":
                user_id = int(user_param)
            else:
                user_id = 0

        page = int(self.get_argument("page", 1))
        page_size = int(self.get_argument("page_size", 20))
        if page < 1:
            page = 1
        if page_size < 1 or page_size > 100:
            page_size = 20

        query = self.sqlite_session.query(Memo)
        user_list = {}

        if user_id == 0:
            query = query.order_by(Memo.stage.desc()).order_by(Memo.create_date.desc())
            user_list = self.get_all_readers()
        else:
            query = (
                query.filter(Memo.reader_id == user_id)
                .order_by(Memo.stage.desc())
                .order_by(Memo.create_date.desc())
            )

        total = query.count()
        items = query.offset((page - 1) * page_size).limit(page_size).all()

        result = []
        for item in items:
            result.append(
                {
                    "id": item.id,
                    "reader_id": item.reader_id,
                    "reader_name": (
                        user_list.get(item.reader_id, _("访客"))
                        if item.reader_id == 0
                        else user_list.get(item.reader_id, str(item.reader_id))
                    ),
                    "memo": item.memo,
                    "memo_type": item.memo_type,
                    "reply": item.reply,
                    "stage": item.stage,
                    "create_date": (
                        item.create_date.strftime("%Y-%m-%d %H:%M:%S")
                        if item.create_date
                        else ""
                    ),
                    "update_date": (
                        item.update_date.strftime("%Y-%m-%d %H:%M:%S")
                        if item.update_date
                        else ""
                    ),
                }
            )
        return {
            "err": "ok",
            "data": {"items": result, "total": total, "users": user_list},
        }

    @js
    def post(self):
        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}

        memo_id = data.get("id", None)
        user = self.current_user
        reader_id = user.id if user else 0

        if memo_id:
            # 更新或者处理留言
            return self._update_memo(data, memo_id, user)

        # 新增留言
        memo_content = data.get("memo", "").strip()
        if not memo_content:
            return {"err": "params.memo.required", "msg": _("留言内容不能为空")}
        if len(memo_content) > 2048:
            return {"err": "params.memo.too_long", "msg": _("留言内容过长")}

        memo_type = data.get("memo_type", 0)
        if memo_type not in [0, 1, 2]:
            return {"err": "params.memo_type.invalid", "msg": _("留言类型无效")}

        daily_limit = self.USER_DAILY_LIMIT if user else self.GUEST_DAILY_LIMIT
        today_count = self._get_today_count(reader_id)
        if today_count >= daily_limit:
            return {
                "err": "limit.exceeded",
                "msg": _("今日留言次数已达上限"),
            }

        memo = Memo(
            reader_id=reader_id,
            memo=memo_content,
            memo_type=memo_type,
            stage=Memo.STAGE_NEW,
        )
        self.sqlite_session.add(memo)
        try:
            self.sqlite_session.commit()
            return {
                "err": "ok",
                "msg": _("留言提交成功"),
                "data": {
                    "id": memo.id,
                    "memo": memo.memo,
                    "memo_type": memo.memo_type,
                    "stage": memo.stage,
                    "create_date": (
                        memo.create_date.strftime("%Y-%m-%d %H:%M:%S")
                        if memo.create_date
                        else ""
                    ),
                },
            }
        except Exception as e:
            logging.error("Add memo failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("数据库操作异常，请重试")}

    @js
    @auth
    def delete(self):
        if not self.is_admin():
            return {"err": "permission.denied", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
        except Exception:
            return {"err": "params.invalid", "msg": _("参数无效")}

        item_id = data.get("id")
        if not item_id:
            return {"err": "params.id.required", "msg": _("ID不能为空")}

        item = self.sqlite_session.query(Memo).filter(Memo.id == item_id).first()
        if not item:
            return {"err": "not_found", "msg": _("未找到该留言")}

        try:
            self.sqlite_session.delete(item)
            self.sqlite_session.commit()
            return {"err": "ok", "msg": _("删除成功")}
        except Exception as e:
            logging.error("Delete memo failed: %s", e)
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("删除失败")}


def routes():
    return [
        (r"/api/access", AccessCode),
        (r"/api/user/info", UserInfo),
        (r"/api/user/whoami", WhoAmI),
        (r"/api/user/vip", UserVipInfo),
        (r"/api/user/messages", UserMessages),
        (r"/api/user/messages/clear", UserMessagesClear),
        (r"/api/user/history", UserReadingHistory),
        (r"/api/user/history/summary", UserReadingHistorySummary),
        (r"/api/user/history/books", UserReadingHistoryBooks),
        (r"/api/user/history/books/([0-9]+)", UserReadingHistoryBook),
        (r"/api/user/reading_stats", UserReadingDashboard),
        (r"/api/user/reading_range", UserReadingRange),
        (r"/api/user/reading_leaderboard", UserReadingLeaderboard),
        (r"/api/user/sign_in", SignIn),
        (r"/api/user/sign_up", SignUp),
        (r"/api/user/new", UserNew),
        (r"/api/admin/users/batch_permissions", AdminUsersBatchPermissions),
        (r"/api/user/sign_out", SignOut),
        (r"/api/user/refresh", RefreshSession),
        (r"/api/user/update", UserUpdate),
        (r"/api/user/reset", UserReset),
        (r"/api/user/reset/confirm", UserResetConfirm),
        (r"/api/user/avatar", UserAvatar),
        (r"/api/user/appearance", UserAppearance),
        (r"/api/user/language", UserLanguage),
        (r"/api/user/active/send", UserSendActive),
        (r"/api/active/(.*)/(.*)", UserActive),
        (r"/api/done/", Done),
        (r"/api/user/pin", PinItem),
        (r"/api/user/unpin", UnpinItem),
        (r"/api/user/devices", UserDevices),
        (r"/api/user/expected", UserExpectedItems),
        (r"/api/user/history/clear", UserHistoryClear),
        (r"/api/user/memo", UserMemo),
    ]
