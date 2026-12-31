#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""
WAP handlers – server-side rendered HTML pages for Kindle browsers.

Each page handler extends WapBaseHandler, uses WapDataProvider to fetch data,
and WapRenderer to build the HTML response.  No JavaScript is required for
core navigation: all links use GET parameters, login uses a POST form.

Routes registered by routes() must be added to main.py BEFORE the static-files
catch-all so they take precedence over the Vue SPA assets at /wap/*.
"""

import logging
import math
from urllib.parse import quote_plus, unquote_plus, urlsplit

from webserver.handlers.base import BaseHandler
from webserver.base.auth_security import audit_auth, login_rate_limiter, verify_dummy_password
from webserver.base import browser_fingerprint as fp_binding, captcha
from webserver.models import Reader
from webserver.wap.data_provider import WapDataProvider, PAGE_SIZE
from webserver.wap.renderer import WapRenderer
from webserver import loader

CONF = loader.get_settings()

# Error-code → human-readable message used by the login page
_LOGIN_ERRORS = {
    "invalid": "用户名或密码错误",
    "nouser": "用户名或密码错误",
    "rate": "尝试次数过多，请5分钟后再试",
    "inactive": "账号未激活，请先激活后登录",
    "noperm": "账号暂无登录权限，请联系管理员",
    "replaced": "账号已在其他设备登录，请重新登录",
    "captcha": "验证码错误，请重试",
    "captcha_required": "请填写验证码",
    "captcha_invalid": "验证码错误，请重试",
    "captcha_expired": "验证码已过期，请刷新后重试",
    "captcha_unavailable": "验证码服务暂不可用，请稍后重试",
    "main_site": "请使用主站登录",
    "server": "登录失败，请稍后重试",
}


def safe_next_path(raw, default="/wap"):
    """校验 next 回跳目标，只接受站内路径。

    挡 `//host`、`/\\host`（浏览器把反斜杠当斜杠，会变成 //host）以及带 scheme/netloc
    的绝对地址 —— WAP 登录页和访问码页都把登录后的跳转交给它。
    """
    if not raw:
        return default
    decoded = unquote_plus(str(raw)).strip()
    if not decoded.startswith("/") or decoded.startswith("//") or "\\" in decoded:
        return default
    parts = urlsplit(decoded)
    if parts.scheme or parts.netloc:
        return default
    return decoded


class WapBaseHandler(BaseHandler):
    """
    Shared base for all WAP page handlers.
    Provides write_page(), require_login(), get_page_num() and a lazy provider.
    """

    def should_be_invited(self):
        """
        Override BaseHandler's prepare()-time invite check.
        WAP handlers do their own invite redirect via require_invite(),
        so we must NOT return JSON here – just do nothing.
        """
        pass

    def write_page(self, title, body):
        """Render a complete HTML page and write it to the response."""
        site_title = CONF.get("site_title", "MyBooks")
        html = WapRenderer.render_page(
            title, body, user=self.current_user, site_title=site_title
        )
        self.set_header("Content-Type", "text/html; charset=UTF-8")
        self.set_header("Cache-Control", "no-cache, no-store")
        self.write(html)

    def require_login(self):
        """
        Redirect to the login page if the current user is not authenticated.
        Returns True when a redirect was issued so the caller can return early.
        """
        if not self.current_user:
            next_url = quote_plus(self.request.uri)
            if self.session_stale_reason():
                self.redirect(f"/wap/login?err=replaced&next={next_url}")
            else:
                self.redirect(f"/wap/login?next={next_url}")
            return True
        return False

    def require_invite(self):
        """
        Redirect to the WAP welcome page when invite mode is active and the
        current visitor has not yet provided a valid invite code.
        Returns True when a redirect was issued so the caller can return early.
        """
        if self.need_invited() and not self.invited_code_is_ok():
            next_url = quote_plus(self.request.uri)
            self.redirect(f"/wap/welcome?next={next_url}")
            return True
        return False

    def get_page_num(self):
        """Return the current page number (1-based) from the ``page`` argument."""
        try:
            return max(1, int(self.get_argument("page", 1)))
        except (TypeError, ValueError):
            return 1

    @property
    def provider(self):
        """Lazy-instantiated WapDataProvider for this request."""
        if not hasattr(self, "_provider"):
            self._provider = WapDataProvider(self)
        return self._provider


# ======================================================================
# Page handlers
# ======================================================================

class WapIndex(WapBaseHandler):
    """Homepage: search form + recent books."""

    def get(self):
        if self.require_invite():
            return
        site_title = CONF.get("site_title", "MyBooks")
        body = WapRenderer.render_search_form()
        body += "<h2>最新书籍</h2>\n"
        books = self.provider.get_recent_books(count=20)
        body += WapRenderer.render_book_list(books, self.cdn_url)
        self.write_page(f"{site_title} Kindle 版", body)


class WapSearch(WapBaseHandler):
    """Search results page."""

    # Maps WAP category selector values to calibre field prefixes
    _FIELD_PREFIX = {
        "title": "title",
        "author": "authors",
        "isbn": "isbn",
        "comments": "comments",
    }

    def get(self):
        raw_query = self.get_argument("q", "").strip()
        category = self.get_argument("cat", "all").strip()
        page = self.get_page_num()

        if not raw_query:
            self.redirect("/wap")
            return

        # Build calibre query
        if category in self._FIELD_PREFIX:
            field = self._FIELD_PREFIX[category]
            query = f'{field}:"{raw_query}"'
        else:
            query = raw_query

        books, total = self.provider.search_books(query, page, PAGE_SIZE)
        total_pages = max(1, math.ceil(total / PAGE_SIZE))

        body = WapRenderer.render_search_form(query=raw_query, category=category)
        body += f"<h2>搜索：{WapRenderer.esc(raw_query)} &nbsp;（共 {total} 本）</h2>\n"
        body += WapRenderer.render_book_list(books, self.cdn_url)
        body += WapRenderer.render_pagination(
            page, total_pages, "/wap/search",
            extra_params={"q": raw_query, "cat": category},
        )
        self.write_page(f"搜索：{raw_query}", body)


class WapCategories(WapBaseHandler):
    """Browse books by custom category."""

    def get(self):
        selected = self.get_argument("cat", "").strip()
        page = self.get_page_num()

        categories = self.provider.get_categories()
        body = "<h2>按分类浏览</h2>\n"
        body += WapRenderer.render_meta_tags(categories, selected, "/wap/categories", "cat")

        if selected:
            books, total = self.provider.get_books_by_category(selected, page, PAGE_SIZE)
            total_pages = max(1, math.ceil(total / PAGE_SIZE))
            body += f"<hr><h2>{WapRenderer.esc(selected)} &nbsp;（共 {total} 本）</h2>\n"
            body += WapRenderer.render_book_list(books, self.cdn_url)
            body += WapRenderer.render_pagination(
                page, total_pages, "/wap/categories", extra_params={"cat": selected}
            )

        self.write_page("按分类浏览", body)


class WapLanguages(WapBaseHandler):
    """Browse books by language."""

    def get(self):
        selected = self.get_argument("lang", "").strip()
        page = self.get_page_num()

        languages = self.provider.get_languages()
        # render_meta_tags expects {name, count}; use display name as the link value
        lang_items = [{"name": item["name"], "count": item["count"]} for item in languages]

        body = "<h2>按语言浏览</h2>\n"
        body += WapRenderer.render_meta_tags(lang_items, selected, "/wap/languages", "lang")

        if selected:
            books, total = self.provider.get_books_by_language(selected, page, PAGE_SIZE)
            total_pages = max(1, math.ceil(total / PAGE_SIZE))
            body += f"<hr><h2>{WapRenderer.esc(selected)} &nbsp;（共 {total} 本）</h2>\n"
            body += WapRenderer.render_book_list(books, self.cdn_url)
            body += WapRenderer.render_pagination(
                page, total_pages, "/wap/languages", extra_params={"lang": selected}
            )

        self.write_page("按语言浏览", body)


class WapAuthors(WapBaseHandler):
    """Browse books by author."""

    def get(self):
        selected = self.get_argument("author", "").strip()
        page = self.get_page_num()

        authors = self.provider.get_authors(limit=100)
        body = "<h2>按作者浏览</h2>\n"
        body += WapRenderer.render_meta_tags(authors, selected, "/wap/authors", "author")

        if selected:
            books, total = self.provider.get_books_by_author(selected, page, PAGE_SIZE)
            total_pages = max(1, math.ceil(total / PAGE_SIZE))
            body += f"<hr><h2>{WapRenderer.esc(selected)} &nbsp;（共 {total} 本）</h2>\n"
            body += WapRenderer.render_book_list(books, self.cdn_url)
            body += WapRenderer.render_pagination(
                page, total_pages, "/wap/authors", extra_params={"author": selected}
            )

        self.write_page("按作者浏览", body)


class WapReading(WapBaseHandler):
    """User's currently-reading list (login required)."""

    def get(self):
        if self.require_login():
            return
        page = self.get_page_num()
        books, total = self.provider.get_reading_books(self.user_id(), page, PAGE_SIZE)
        total_pages = max(1, math.ceil(total / PAGE_SIZE))
        body = f"<h2>在读书籍 &nbsp;（共 {total} 本）</h2>\n"
        body += WapRenderer.render_book_list(books, self.cdn_url)
        body += WapRenderer.render_pagination(page, total_pages, "/wap/reading")
        self.write_page("在读书籍", body)


class WapFavorites(WapBaseHandler):
    """User's favourite books (login required)."""

    def get(self):
        if self.require_login():
            return
        page = self.get_page_num()
        books, total = self.provider.get_favorite_books(self.user_id(), page, PAGE_SIZE)
        total_pages = max(1, math.ceil(total / PAGE_SIZE))
        body = f"<h2>我的收藏 &nbsp;（共 {total} 本）</h2>\n"
        body += WapRenderer.render_book_list(books, self.cdn_url)
        body += WapRenderer.render_pagination(page, total_pages, "/wap/favorites")
        self.write_page("我的收藏", body)


class WapWants(WapBaseHandler):
    """User's want-to-read list (login required)."""

    def get(self):
        if self.require_login():
            return
        page = self.get_page_num()
        books, total = self.provider.get_wants_books(self.user_id(), page, PAGE_SIZE)
        total_pages = max(1, math.ceil(total / PAGE_SIZE))
        body = f"<h2>待读清单 &nbsp;（共 {total} 本）</h2>\n"
        body += WapRenderer.render_book_list(books, self.cdn_url)
        body += WapRenderer.render_pagination(page, total_pages, "/wap/wants")
        self.write_page("待读清单", body)


class WapWelcome(WapBaseHandler):
    """WAP invite-code page – GET renders the form, POST validates the code."""

    # Error messages for the invite form
    _ERRORS = {
        "invalid": "访问码无效，请重新输入",
    }

    def get(self):
        # Already invited or invite mode off → go to next/home
        if not self.need_invited() or self.invited_code_is_ok():
            self.redirect(self._safe_next())
            return
        err_code = self.get_argument("err", "").strip()
        error_msg = self._ERRORS.get(err_code, "")
        body = WapRenderer.render_welcome_form(error=error_msg, next_url=self._safe_next())
        self.write_page("输入访问码", body)

    def post(self):
        invite_code = self.get_argument("invite_code", "").strip()
        next_url = self._safe_next()
        next_enc = quote_plus(next_url)

        if not invite_code or invite_code != CONF.get("INVITE_CODE", ""):
            self.redirect(f"/wap/welcome?err=invalid&next={next_enc}")
            return

        self.mark_invited()
        self.redirect(next_url)

    def _safe_next(self):
        """Return a validated same-site redirect destination from ``next``."""
        return safe_next_path(self.get_argument("next", "/wap"))


class WapLogin(WapBaseHandler):
    """WAP login page – GET renders the form, POST processes credentials."""

    def _captcha_context(self):
        if not captcha.is_enabled():
            return None
        if captcha.effective_provider() != "builtin":
            return {"message": _LOGIN_ERRORS["main_site"]}
        result = captcha.issue_with_limit(self, "wap_login", "light")
        if result.get("err") != "ok":
            err = result.get("err", "")
            code = "rate" if err == "auth.rate_limited" else "captcha_unavailable"
            logging.info(
                "WAP_CAPTCHA_CONTEXT_UNAVAILABLE err=%s ip=%s",
                err,
                getattr(self.request, "remote_ip", ""),
            )
            return {"message": _LOGIN_ERRORS[code]}
        logging.debug(
            "WAP_CAPTCHA_CONTEXT_ISSUED id=%s ip=%s",
            result.get("id", "")[:8],
            getattr(self.request, "remote_ip", ""),
        )
        return {"id": result.get("id", ""), "image": result.get("image", "")}

    def get(self):
        if self.current_user:
            self.redirect(self._safe_next())
            return
        err_code = self.get_argument("err", "").strip()
        if not err_code and self.session_stale_reason():
            err_code = "replaced"
        error_msg = _LOGIN_ERRORS.get(err_code, "")
        captcha_ctx = self._captcha_context()
        if captcha_ctx and captcha_ctx.get("message"):
            error_msg = captcha_ctx["message"]
        body = WapRenderer.render_login_form(
            error=error_msg, next_url=self._safe_next(), captcha=captcha_ctx
        )
        self.write_page("登录", body)

    def post(self):
        username = self.get_argument("username", "").strip().lower()
        password = self.get_argument("password", "").strip()
        next_url = self._safe_next()
        next_enc = quote_plus(next_url)

        ip = self.request.remote_ip
        decision = login_rate_limiter.check("web", username, ip)
        if decision.blocked:
            audit_auth("AUTH_RATE_LIMITED", "wap", username, ip, retry_after=decision.retry_after)
            self.redirect(f"/wap/login?err=rate&next={next_enc}")
            return
        if captcha.is_enabled():
            if captcha.effective_provider() != "builtin":
                audit_auth("CAPTCHA_FAILED", "captcha", username, ip, scene="wap_login", reason="external_unsupported")
                self.redirect(f"/wap/login?err=main_site&next={next_enc}")
                return
            captcha_err = captcha.verify_request(self, "wap_login")
            if captcha_err:
                err_name = str(captcha_err.get("err") or "captcha.invalid")
                if err_name == "auth.rate_limited":
                    code = "rate"
                elif err_name == "captcha.unavailable":
                    code = "captcha_unavailable"
                else:
                    code = "captcha"
                logging.info(
                    "WAP_CAPTCHA_VERIFY_FAILED err=%s code=%s ip=%s", err_name, code, ip
                )
                self.redirect(f"/wap/login?err={code}&next={next_enc}")
                return
        if not username or not password:
            self.redirect(f"/wap/login?err=invalid&next={next_enc}")
            return

        user = self.sqlite_session.query(Reader).filter(Reader.username == username).first()
        if not user:
            verify_dummy_password(password)
            login_rate_limiter.record_failure("web", username, ip)
            audit_auth("AUTH_LOGIN_FAILED", "wap", username, ip, reason="no_user")
            self.redirect(f"/wap/login?err=invalid&next={next_enc}")
            return
        verified = user.verify_password(password)
        if not verified.ok:
            login_rate_limiter.record_failure("web", username, ip)
            audit_auth("AUTH_LOGIN_FAILED", "wap", username, ip, user_id=user.id, reason="bad_password")
            self.redirect(f"/wap/login?err=invalid&next={next_enc}")
            return
        if not user.is_active():
            self.redirect(f"/wap/login?err=inactive&next={next_enc}")
            return
        if not user.can_login():
            self.redirect(f"/wap/login?err=noperm&next={next_enc}")
            return

        login_rate_limiter.record_success("web", username, ip)
        if verified.needs_upgrade:
            user.upgrade_password(password)
        audit_auth("AUTH_LOGIN_SUCCESS", "wap", username, ip, user_id=user.id)
        if not self.establish_web_login(user, scope="wap"):
            self.redirect(f"/wap/login?err=server&next={next_enc}")
            return
        self.redirect(next_url)

    def _safe_next(self):
        """Return a validated same-site redirect destination from ``next``."""
        return safe_next_path(self.get_argument("next", "/wap"))


class WapLogout(WapBaseHandler):
    """Clears session cookies and redirects to the WAP homepage."""

    def get(self):
        self.set_secure_cookie("user_id", "")
        self.set_secure_cookie("auth_version", "")
        self.set_secure_cookie("admin_id", "")
        self.set_secure_cookie("admin_auth_version", "")
        self.clear_refresh_cookie()
        fp_binding.clear_bind(self)
        fp_binding.clear_sec_pass(self)
        self.redirect("/wap")


# ======================================================================
# Route table
# ======================================================================

def routes():
    return [
        (r"/wap/?", WapIndex),
        (r"/wap/search", WapSearch),
        (r"/wap/categories", WapCategories),
        (r"/wap/languages", WapLanguages),
        (r"/wap/authors", WapAuthors),
        (r"/wap/reading", WapReading),
        (r"/wap/favorites", WapFavorites),
        (r"/wap/wants", WapWants),
        (r"/wap/welcome", WapWelcome),
        (r"/wap/login", WapLogin),
        (r"/wap/logout", WapLogout),
    ]
