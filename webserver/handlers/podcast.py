#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""
(PoxenStudio)Podcast Handlers
Tornado request handlers serving podcast RSS feeds for audiobooks.
Supports both public feeds (all/category/tag/author) and
user-specific feeds (favorites/wants/reading/read) via token authentication.
"""

import logging
import os
import re
import urllib.parse
from html import escape

from tornado import web

from webserver import loader, utils
from webserver.base.modules import MODULE_AUDIO, module_enabled
from webserver.handlers.base import BaseHandler, desktop_loopback_site_url
from webserver.podcast.feed_builder import build_book_feed
from webserver.podcast.opml_builder import build_book_opml
from webserver.podcast.podcast_provider import PodcastProvider
from webserver import constants

CONF = loader.get_settings()
AUDIO_OUTPUT_FOLDER = CONF.get("audio_output_folder", "/data/books/audios/")

# Module-level provider instance, initialized lazily
_provider = None
_HIDDEN_VIEWER_DEFAULT = object()

PODCAST_WATERMARK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" fill="#6ea8fe" opacity="0.08">'
    '<path d="M256,0C114.609,0,0,114.609,0,256s114.609,256,256,256s256-114.609,256-256S397.391,0,256,0z M256,472'
    "c-119.297,0-216-96.703-216-216S136.703,40,256,40s216,96.703,216,216S375.297,472,256,472z\"/>"
    '<path d="M230.406,256c0,14.141,11.453,25.594,25.594,25.594s25.594-11.453,25.594-25.594S270.141,230.406,256,230.406'
    'S230.406,241.859,230.406,256z"/>'
    '<path d="M281.922,299.922l14.172,21.297c21.953-13.516,36.703-37.547,36.703-65.219c0-42.406-34.375-76.797-76.797-76.797'
    "c-42.406,0-76.797,34.391-76.797,76.797c0,27.672,14.75,51.703,36.688,65.219l14.203-21.297"
    "C215.016,291,204.797,274.781,204.797,256c0-28.281,22.922-51.203,51.203-51.203s51.203,22.922,51.203,51.203"
    'C307.203,274.781,296.969,291.031,281.922,299.922z"/>'
    '<path d="M256,128c-70.688,0-128,57.312-128,128c0,45.422,23.828,85.094,59.5,107.797l14.188-21.297'
    "c-28.797-18.125-48.094-49.953-48.094-86.5c0-56.547,45.859-102.406,102.406-102.406S358.406,199.453,358.406,256"
    "c0,36.547-19.312,68.406-48.109,86.5l14.203,21.297C360.172,341.094,384,301.422,384,256C384,185.312,326.703,128,256,128z\"/>"
    '<polygon points="208,384 304,384 256,304"/>'
    "</svg>"
)


def _get_provider(handler):
    """Get or create the PodcastProvider instance."""
    global _provider
    if _provider is None:
        cache = handler.calibre_db.new_api
        scoped_session = handler.settings["ScopedSession"]
        _provider = PodcastProvider(cache, lambda: scoped_session())
    return _provider


class PodcastBaseHandler(BaseHandler):
    """Base handler for all podcast endpoints."""

    def prepare(self):
        super().prepare()
        # 有声书模块关闭时整组订阅源视为不存在：喂 404 而不是 503，
        # 否则播客客户端会把「服务暂时不可用」当成故障反复重试。
        if not module_enabled(MODULE_AUDIO):
            raise web.HTTPError(404, reason="Not Found")

    def check_podcast_enabled(self):
        if not CONF.get(constants.ENABLE_PODCAST_SERVICE, False):
            raise web.HTTPError(503, reason="Podcast service is not enabled")

    def set_rss_headers(self):
        self.set_header("Content-Type", "application/rss+xml; charset=UTF-8")
        self.set_header("Cache-Control", "max-age=300")

    def _get_full_site_url(self):
        """Get the public site URL for building absolute links.

        管理员配置了「网站默认访问链接」(SITE_URL) 时优先用它，让反代/多入口部署下
        生成的 Podcast 首页、RSS 与 OPML 链接稳定指向对外地址；留空则复用
        BaseHandler.set_hosts() 的结果（prepare() 已按请求算好）：
        它处理了 X-Forwarded-Host 多级代理、X-Forwarded-Port 补端口（含 IPv6、
        标准端口不冗余）与 X-Forwarded-Proto/X-Scheme，此前的独立实现漏掉端口，
        反代外网端口非 80/443 时生成的 RSS/OPML 链接会丢端口。
        """
        configured = utils.normalize_site_url(CONF.get("SITE_URL", ""))
        if configured:
            return configured
        # 桌面 WebView 以 127.0.0.1 打开时，默认链接应与 OPDS/WebDAV/分享一致用局域网地址
        desktop_default = desktop_loopback_site_url(getattr(self, "request", None))
        return desktop_default or self.site_url

    def _get_site_title(self):
        """Get configured site title."""
        return CONF.get("site_title", "MyBooks(PoxenStudio)")

    def _get_user_by_token(self, token):
        """Look up a user by their podcast_token."""
        if not token:
            return None
        from webserver.models import Reader

        try:
            user = (
                self.sqlite_session.query(Reader)
                .filter(Reader.podcast_token == token)
                .first()
            )
            # 被管理员禁用/回收登录权限的账号，token 不能继续当凭据用
            if user is not None and (not user.active or not user.can_login()):
                return None
            return user
        except Exception as e:
            logging.error(f"Error looking up podcast token: {e}")
            return None

    def _hidden_book_ids(self, viewer=_HIDDEN_VIEWER_DEFAULT):
        """当前访问者（或显式 token 用户）不可见的私藏书籍 ID 集合。"""
        try:
            current = getattr(self, "current_user", None)
        except Exception:
            current = None
        if viewer is _HIDDEN_VIEWER_DEFAULT:
            viewer = current
        if viewer is current:
            try:
                return self._existing_invisible_private_book_ids()
            except Exception:
                logging.exception("Failed to resolve podcast visibility")
                return self._hide_all_existing_book_ids()
        try:
            return self._existing_invisible_private_book_ids_for(viewer)
        except Exception:
            logging.exception("Failed to resolve podcast visibility for token user")
            return self._hide_all_existing_book_ids()

    def send_error_of_not_invited(self):
        """Override to return 401 for podcast endpoints (not JSON)."""
        self.set_header("WWW-Authenticate", "Basic")
        self.set_status(401)
        raise web.Finish()

    def should_be_installed(self):
        """Override to return 503 instead of JSON for podcast endpoints."""
        if CONF.get("installed", None) is False:
            raise web.HTTPError(503, reason="Not installed")

    def should_be_invited(self):
        """Skip invite check for podcast endpoints."""
        return

    def render_html_page(self, title, body_html, show_back=True):
        safe_title = escape(str(title), quote=True)
        html = [
            "<!DOCTYPE html><html><head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{safe_title}</title>",
            "<style>body{font-family:system-ui,-apple-system,sans-serif;max-width:800px;",
            "margin:40px auto;padding:0 20px;background:#002133;color:#e0e0e0}",
            "body{background-image:url('data:image/svg+xml,"
            + urllib.parse.quote(PODCAST_WATERMARK_SVG)
            + "');background-repeat:no-repeat;background-position:right bottom;"
            "background-size:384px 384px;background-attachment:fixed}",
            "h1{color:#6ea8fe}h2{color:#a0b4c8;border-bottom:1px solid #2e3a4e;padding-bottom:8px}",
            "ul{list-style:none;padding:0}li{margin:8px 0; background:#16213e; padding: 12px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.4)}",
            "a{color:#6ea8fe;text-decoration:none}a:hover{text-decoration:underline}",
            ".feed-row{display:flex;align-items:center;gap:8px;margin-top:8px}",
            ".feed-url{font-family:monospace;background:#0f3460;color:#a8c7fa;padding:8px;",
            "border-radius:4px;font-size:13px; display:block; word-break: break-all; flex:1}",
            ".copy-btn{border:0px solid #2e4a7a;background:#16213e;color:#6ea8fe;",
            "border-radius:6px;padding:6px 10px;cursor:pointer;font-size:14px;line-height:1}",
            ".copy-btn:hover{background:#0f3460}",
            ".copy-btn.copied{color:#4caf8a;border-color:#4caf8a}",
            ".section{margin:24px 0}",
            ".token-info{background:#2a2000;border:1px solid #5a4500;padding:12px;border-radius:8px;margin:16px 0}",
            ".book-meta{color:#8a9bb0; font-size:14px; margin-top:4px}",
            "</style></head><body>",
            f"<h1>🎧 {safe_title}</h1>",
        ]
        if show_back:
            back_url = self._get_full_site_url() + "/podcast"
            html.append(
                f'<p><a href="{escape(back_url, quote=True)}">🔙 返回 Podcast 首页</a></p>'
            )
        html.append(body_html)
        html.append(
            "<script>(function(){"
            "function fallbackCopy(text){"
            "var ta=document.createElement('textarea');"
            "ta.value=text;document.body.appendChild(ta);ta.select();"
            "try{document.execCommand('copy');}catch(e){}"
            "document.body.removeChild(ta);}"
            "document.addEventListener('click',function(e){"
            "var btn=e.target.closest('.copy-btn');if(!btn)return;"
            "var text=btn.getAttribute('data-copy-text')||'';if(!text)return;"
            "var done=function(){"
            "btn.classList.add('copied');btn.textContent='✓';};"
            "if(navigator.clipboard&&navigator.clipboard.writeText){"
            "navigator.clipboard.writeText(text).then(done).catch(function(){fallbackCopy(text);done();});"
            "}else{fallbackCopy(text);done();}"
            "});})();</script>"
        )
        html.append("</body></html>")

        self.set_header("Content-Type", "text/html; charset=UTF-8")
        self.write("\n".join(html))

    def render_feed_url(self, feed_url, title=None, book_id=None):
        safe_feed_url = escape(feed_url, quote=True)
        copy_icon_svg = '''<svg width="24px" height="24px" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><g id="SVGRepo_bgCarrier" stroke-width="0"></g>
<g id="SVGRepo_tracerCarrier" stroke-linecap="round" stroke-linejoin="round"></g><g id="SVGRepo_iconCarrier">
<path d="M6 11C6 8.17157 6 6.75736 6.87868 5.87868C7.75736 5 9.17157 5 12 5H15C17.8284 5 19.2426 5 20.1213 5.87868C21 6.75736 21 8.17157 21 11V16C21 18.8284 21 20.2426 20.1213
 21.1213C19.2426 22 17.8284 22 15 22H12C9.17157 22 7.75736 22 6.87868 21.1213C6 20.2426 6 18.8284 6 16V11Z"
stroke="#6ea8fe" stroke-width="1.5"></path> <path d="M6 19C4.34315 19 3 17.6569 3 16V10C3 6.22876 3 4.34315 4.17157 3.17157C5.34315 2 7.22876 2 11 2H15C16.6569 2 18 3.34315 18 5"
stroke="#6ea8fe" stroke-width="1.5"></path></g></svg>
'''

        return (
            f'<div class="feed-row"><a class="feed-url" href="{safe_feed_url}">{safe_feed_url}</a>'
            f'<button type="button" class="copy-btn" title="复制订阅地址" '
            f'data-copy-text="{safe_feed_url}">{copy_icon_svg}'
            '</button></div>'
        )

    def render_book_list(self, page_title, description, entries, token=None):
        html = []
        if description:
            html.append(f"<p>{escape(str(description), quote=True)}</p>")

        if not entries:
            html.append("<p>暂无有声书</p>")
        else:
            html.append("<ul>")
            for book in entries:
                authors = escape(", ".join(book.get("authors", []) or []) or "未知作者", quote=True)
                book_title = escape(str(book.get("title") or "未知书名"), quote=True)
                feed_url = book.get("feed_url", "")
                html.append("<li>")
                html.append(
                    f'<strong>{book_title}</strong> <span class="book-meta">({authors})</span>'
                )
                html.append(
                    '<div class="book-meta">请复制以下XML订阅地址，并在您的Podcast播放器中添加订阅：</div>'
                )
                if token is not None:
                    feed_url = feed_url + f"?token={token}"
                html.append(self.render_feed_url(feed_url, title=f"{book_title} ({authors})", book_id=book.get("id")))
                html.append("</li>")
            html.append("</ul>")

        self.render_html_page(page_title, "\n".join(html))


class PodcastIndex(PodcastBaseHandler):
    """Root podcast page — lists all available feeds as a simple HTML page."""

    def get(self):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)
        html = []

        token_to_use = None
        user = self.current_user
        if user and hasattr(user, "podcast_token") and user.podcast_token:
            token_to_use = user.podcast_token

        hidden_ids = self._hidden_book_ids()
        categories = provider.get_categories(self.current_user, hidden_ids=hidden_ids)
        tags = provider.get_tags(self.current_user, hidden_ids=hidden_ids)
        authors = provider.get_authors(hidden_ids=hidden_ids)

        if token_to_use:
            feed_map = {
                "favorite": ("我的收藏", provider.get_favorites),
                "wants": ("我的待读", provider.get_wants),
                "reading": ("在读", provider.get_reading),
                "read_done": ("已读", provider.get_read_done),
            }
            has_items = False
            for feed_type, (label, getter) in feed_map.items():
                book_ids = getter(user.id, hidden_ids=hidden_ids)
                if book_ids:
                    entries = provider.get_catalog_entries(
                        book_ids, site_url, token=token_to_use, hidden_ids=hidden_ids
                    )
                    if entries:
                        has_items = True
                        html.append('<div class="section">')
                        html.append(f"<h2>{label}</h2>")
                        html.append("<ul>")
                        for book in entries:
                            authors_str = escape(
                                ", ".join(book.get("authors", []) or []) or "未知作者",
                                quote=True,
                            )
                            book_title = escape(str(book.get("title") or "未知书名"), quote=True)
                            feed_url = book.get("feed_url", "")
                            html.append("<li>")
                            html.append(
                                f'<strong>{book_title}</strong> <span class="book-meta">({authors_str})</span>'
                            )
                            html.append(
                                '<div class="book-meta">请复制以下XML订阅地址，并在您的Podcast播放器中添加订阅：</div>'
                            )
                            html.append(
                                self.render_feed_url(feed_url, title=f"{book_title} ({authors_str})", book_id=book.get("id"))
                            )
                            html.append("</li>")
                        html.append("</ul>")
                        html.append("</div>")
            if not has_items:
                html.append(
                    '<div class="token-info">您的个人订阅（收藏、待读、在读、已读）中暂无有声书。</div>'
                )
        else:
            html.append('<div class="token-info">')
            html.append(
                "<strong>📌 个人订阅</strong>：收藏、待读、在读、已读 等个人订阅需要在 &lt;<strong>我的设置</strong>&gt; 中生成 Podcast Token，"
            )
            html.append(
                f"然后使用 <code>{escape(str(site_url), quote=True)}/podcast/&lt;TOKEN&gt;/</code> 等地址访问。"
            )
            html.append("</div>")

        if CONF.get("SHOW_ALL_IN_PODCAST", False):
            html.append('<div class="section">')
            html.append("<h2>全部有声书</h2>")

            all_url = f"{site_url}/podcast/all"
            if token_to_use:
                all_url += f"?token={token_to_use}"

            html.append(self.render_feed_url(all_url))
            html.append("</div>")

        if categories:
            html.append('<div class="section"><h2>分类</h2><ul>')
            for cat in sorted(categories.keys()):
                count = len(categories[cat])
                url = f"{site_url}/podcast/category/{urllib.parse.quote(cat)}"
                if token_to_use:
                    url += f"?token={token_to_use}"
                html.append(
                    f'<li><a href="{escape(url, quote=True)}">{escape(str(cat), quote=True)}</a> ({count}本)</li>'
                )
            html.append("</ul></div>")

        if tags:
            html.append('<div class="section"><h2>标签</h2><ul>')
            for tag in sorted(tags.keys()):
                count = len(tags[tag])
                url = f"{site_url}/podcast/tag/{urllib.parse.quote(tag)}"
                if token_to_use:
                    url += f"?token={token_to_use}"
                html.append(
                    f'<li><a href="{escape(url, quote=True)}">{escape(str(tag), quote=True)}</a> ({count}本)</li>'
                )
            html.append("</ul></div>")

        if authors:
            html.append('<div class="section"><h2>作者</h2><ul>')
            for author_name in sorted(authors.keys()):
                count = len(authors[author_name])
                url = f"{site_url}/podcast/author/{urllib.parse.quote(author_name)}"
                if token_to_use:
                    url += f"?token={token_to_use}"
                html.append(
                    f'<li><a href="{escape(url, quote=True)}">{escape(str(author_name), quote=True)}</a> ({count}本)</li>'
                )
            html.append("</ul></div>")

        title = f'{CONF.get("site_title", "MyBooks(PoxenStudio)")} Podcast'
        self.render_html_page(title, "\n".join(html), show_back=False)


class PodcastAll(PodcastBaseHandler):
    """Catalog feed of all audiobooks."""

    def get(self):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)

        token = None
        if (
            self.current_user
            and hasattr(self.current_user, "podcast_token")
            and self.current_user.podcast_token
        ):
            token = self.current_user.podcast_token

        hidden_ids = self._hidden_book_ids()
        book_ids = provider.get_all_audiobook_ids(hidden_ids=hidden_ids)
        entries = provider.get_catalog_entries(
            book_ids, site_url, token=token, hidden_ids=hidden_ids
        )

        title = f"{self._get_site_title()} - 全部有声书"
        self.render_book_list(title, "所有有声书合集", entries, token)


class PodcastBook(PodcastBaseHandler):
    """Individual audiobook feed — each chapter is an episode."""

    def get(self, book_id):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)

        token = None
        if (
            self.current_user
            and hasattr(self.current_user, "podcast_token")
            and self.current_user.podcast_token
        ):
            token = self.current_user.podcast_token

        try:
            book_id = int(book_id)
        except ValueError as exc:
            raise web.HTTPError(400, reason="Invalid book ID") from exc

        hidden_ids = self._hidden_book_ids()
        book_info = provider.get_book_info(book_id, site_url, hidden_ids=hidden_ids)
        if not book_info:
            raise web.HTTPError(404, reason="Book not found")

        episodes = provider.get_episodes(
            book_id, site_url, token=token, hidden_ids=hidden_ids
        )
        if not episodes:
            raise web.HTTPError(404, reason="No audio files found for this book")

        feed_xml = build_book_feed(book_info, episodes, site_url, site_title=self._get_site_title(), token=token)
        self.set_rss_headers()
        self.write(feed_xml)


class PodcastCategory(PodcastBaseHandler):
    """Catalog feed for a specific category."""

    def get(self, name):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)
        name = urllib.parse.unquote(name)

        token = None
        if (
            self.current_user
            and hasattr(self.current_user, "podcast_token")
            and self.current_user.podcast_token
        ):
            token = self.current_user.podcast_token

        hidden_ids = self._hidden_book_ids()
        categories = provider.get_categories(hidden_ids=hidden_ids)
        book_ids = categories.get(name, [])
        if not book_ids:
            raise web.HTTPError(
                404, reason=f"Category '{name}' not found or has no audiobooks"
            )

        entries = provider.get_catalog_entries(
            book_ids, site_url, token=token, hidden_ids=hidden_ids
        )
        title = f"{self._get_site_title()} - 分类：{name}"
        self.render_book_list(title, f"分类「{name}」下的有声书", entries, token)


class PodcastTag(PodcastBaseHandler):
    """Catalog feed for a specific tag."""

    def get(self, name):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)
        name = urllib.parse.unquote(name)

        token = None
        if (
            self.current_user
            and hasattr(self.current_user, "podcast_token")
            and self.current_user.podcast_token
        ):
            token = self.current_user.podcast_token

        hidden_ids = self._hidden_book_ids()
        tags = provider.get_tags(hidden_ids=hidden_ids)
        book_ids = tags.get(name, [])
        if not book_ids:
            raise web.HTTPError(
                404, reason=f"Tag '{name}' not found or has no audiobooks"
            )

        entries = provider.get_catalog_entries(
            book_ids, site_url, token=token, hidden_ids=hidden_ids
        )
        title = f"{self._get_site_title()} - 标签：{name}"
        self.render_book_list(title, f"标签「{name}」下的有声书", entries, token)


class PodcastAuthor(PodcastBaseHandler):
    """Catalog feed for a specific author."""

    def get(self, name):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)
        name = urllib.parse.unquote(name)

        token = None
        if (
            self.current_user
            and hasattr(self.current_user, "podcast_token")
            and self.current_user.podcast_token
        ):
            token = self.current_user.podcast_token

        hidden_ids = self._hidden_book_ids()
        authors = provider.get_authors(hidden_ids=hidden_ids)
        book_ids = authors.get(name, [])
        if not book_ids:
            raise web.HTTPError(
                404, reason=f"Author '{name}' not found or has no audiobooks"
            )

        entries = provider.get_catalog_entries(
            book_ids, site_url, token=token, hidden_ids=hidden_ids
        )
        title = f"{self._get_site_title()} - 作者：{name}"
        self.render_book_list(title, f"作者「{name}」的有声书", entries, token)


# ------------------------------------------------------------------
# Token-authenticated handlers for user-specific feeds
# ------------------------------------------------------------------


class PodcastTokenBook(PodcastBaseHandler):
    """Individual audiobook feed with token authentication."""

    def get(self, token, book_id):
        self.check_podcast_enabled()
        user = self._get_user_by_token(token)
        if not user:
            raise web.HTTPError(401, reason="Invalid podcast token")

        site_url = self._get_full_site_url()
        provider = _get_provider(self)

        try:
            book_id = int(book_id)
        except ValueError:
            raise web.HTTPError(400, reason="Invalid book ID")

        hidden_ids = self._hidden_book_ids(user)
        book_info = provider.get_book_info(book_id, site_url, hidden_ids=hidden_ids)
        if not book_info:
            raise web.HTTPError(404, reason="Book not found")

        episodes = provider.get_episodes(
            book_id, site_url, token=token, hidden_ids=hidden_ids
        )
        if not episodes:
            raise web.HTTPError(404, reason="No audio files found for this book")

        feed_xml = build_book_feed(book_info, episodes, site_url, site_title=self._get_site_title(), token=token)
        self.set_rss_headers()
        self.write(feed_xml)


class PodcastTokenIndex(PodcastBaseHandler):
    """User-specific root podcast page displaying 4 categories directly under /podcast/<token>."""

    def get(self, token):
        self.check_podcast_enabled()
        user = self._get_user_by_token(token)
        if not user:
            raise web.HTTPError(401, reason="Invalid podcast token")

        site_url = self._get_full_site_url()
        provider = _get_provider(self)
        hidden_ids = self._hidden_book_ids(user)

        html = []
        feed_map = {
            "favorite": ("我的收藏", provider.get_favorites),
            "wants": ("我的待读", provider.get_wants),
            "reading": ("在读", provider.get_reading),
            "read_done": ("已读", provider.get_read_done),
        }

        has_items = False
        for feed_type, (label, getter) in feed_map.items():
            book_ids = getter(user.id, hidden_ids=hidden_ids)
            if book_ids:
                entries = provider.get_catalog_entries(
                    book_ids, site_url, token=token, hidden_ids=hidden_ids
                )
                if entries:
                    has_items = True
                    html.append('<div class="section">')
                    html.append(f"<h2>{label}</h2>")
                    html.append("<ul>")
                    for book in entries:
                        authors_str = escape(
                            ", ".join(book.get("authors", []) or []) or "未知作者",
                            quote=True,
                        )
                        book_title = escape(str(book.get("title") or "未知书名"), quote=True)
                        feed_url = book.get("feed_url", "")
                        if token:
                            feed_url = feed_url + f"?token={token}"

                        html.append("<li>")
                        html.append(
                            f'<strong>{book_title}</strong> <span class="book-meta">({authors_str})</span>'
                        )
                        html.append(
                            '<div class="book-meta">请复制以下XML订阅地址，并在您的Podcast播放器中添加订阅：</div>'
                        )
                        html.append(
                            self.render_feed_url(feed_url, title=f"{book_title} ({authors_str})", book_id=book.get("id"))
                        )
                        html.append("</li>")
                    html.append("</ul>")
                    html.append("</div>")

        if not has_items:
            html.append("<p>您的个人订阅（收藏、待读、在读、已读）中暂无有声书。</p>")

        html.append('<div class="section">')
        html.append("<h2>全部有声书</h2>")
        all_url = f"{site_url}/podcast/all?token={token}"
        html.append(self.render_feed_url(all_url))
        html.append("</div>")

        categories = provider.get_categories(hidden_ids=hidden_ids)
        if categories:
            html.append('<div class="section"><h2>分类</h2><ul>')
            for cat in sorted(categories.keys()):
                count = len(categories[cat])
                url = f"{site_url}/podcast/category/{urllib.parse.quote(cat)}?token={token}"
                html.append(
                    f'<li><a href="{escape(url, quote=True)}">{escape(str(cat), quote=True)}</a> ({count}本)</li>'
                )
            html.append("</ul></div>")

        tags = provider.get_tags(hidden_ids=hidden_ids)
        if tags:
            html.append('<div class="section"><h2>标签</h2><ul>')
            for tag in sorted(tags.keys()):
                count = len(tags[tag])
                url = f"{site_url}/podcast/tag/{urllib.parse.quote(tag)}?token={token}"
                html.append(
                    f'<li><a href="{escape(url, quote=True)}">{escape(str(tag), quote=True)}</a> ({count}本)</li>'
                )
            html.append("</ul></div>")

        authors = provider.get_authors(hidden_ids=hidden_ids)
        if authors:
            html.append('<div class="section"><h2>作者</h2><ul>')
            for author_name in sorted(authors.keys()):
                count = len(authors[author_name])
                url = f"{site_url}/podcast/author/{urllib.parse.quote(author_name)}?token={token}"
                html.append(
                    f'<li><a href="{escape(url, quote=True)}">{escape(str(author_name), quote=True)}</a> ({count}本)</li>'
                )
            html.append("</ul></div>")

        title = f"{self._get_site_title()} - {user.name} 的个人订阅"
        self.render_html_page(title, "\n".join(html), show_back=True)


class PodcastBookOpml(PodcastBaseHandler):
    """OPML download for a single audiobook with all episodes embedded."""

    def get(self, book_id):
        self.check_podcast_enabled()
        site_url = self._get_full_site_url()
        provider = _get_provider(self)

        token = self.get_argument("token", None)
        token_user = None
        if token:
            token_user = self._get_user_by_token(token)
            if not token_user:
                token = None  # fall back to public audio URLs

        try:
            book_id = int(book_id)
        except ValueError as exc:
            raise web.HTTPError(400, reason="Invalid book ID") from exc

        hidden_ids = (
            self._hidden_book_ids(token_user)
            if token_user is not None
            else self._hidden_book_ids()
        )
        book_info = provider.get_book_info(book_id, site_url, hidden_ids=hidden_ids)
        if not book_info:
            raise web.HTTPError(404, reason="Book not found")

        episodes = provider.get_episodes(
            book_id, site_url, token=token, hidden_ids=hidden_ids
        )
        if not episodes:
            raise web.HTTPError(404, reason="No audio files found for this book")

        opml_bytes = build_book_opml(
            book_info, episodes, site_url,
            site_title=self._get_site_title(),
            token=token,
        )

        raw_title = book_info.get("title", str(book_id))
        safe_name = re.sub(r'[^\w\u4e00-\u9fff\-]', '_', raw_title).strip('_') or str(book_id)
        encoded_filename = urllib.parse.quote(safe_name + ".xml", safe='')
        self.set_header("Content-Type", "application/xml; charset=UTF-8")
        self.set_header(
            "Content-Disposition",
            f"attachment; filename*=UTF-8''{encoded_filename}",
        )
        self.write(opml_bytes)


class PodcastAudioFile(PodcastBaseHandler):
    """Token-authenticated audio file serving for podcast players."""

    def get(self, book_id, token, filename):
        self.check_podcast_enabled()
        user = self._get_user_by_token(token)
        if not user:
            raise web.HTTPError(401, reason="Invalid podcast token")

        try:
            book_id = int(book_id)
        except ValueError:
            raise web.HTTPError(400, reason="Invalid book ID")

        # 私藏书籍对当前 token 用户不可见时按不存在处理，不泄露书/音频存在性
        hidden_ids = self._hidden_book_ids(user)
        if getattr(hidden_ids, "HIDE_ALL", False) or book_id in hidden_ids:
            raise web.HTTPError(404, reason="Audio file not found")

        # URL decode filename
        filename = urllib.parse.unquote(filename)

        if (
            not filename
            or ".." in filename
            or "/" in filename
            or "\\" in filename
            or os.path.basename(filename) != filename
        ):
            raise web.HTTPError(403, reason="Invalid filename")

        audio_dir = os.path.realpath(os.path.join(AUDIO_OUTPUT_FOLDER, str(book_id)))
        file_path = os.path.realpath(os.path.join(audio_dir, filename))
        if os.path.dirname(file_path) != audio_dir:
            raise web.HTTPError(403, reason="Invalid filename")

        if not os.path.exists(file_path):
            raise web.HTTPError(404, reason="Audio file not found")

        # Content-Type
        if filename.endswith(".mp3"):
            self.set_header("Content-Type", "audio/mpeg")
        elif filename.endswith(".wav"):
            self.set_header("Content-Type", "audio/wav")
        elif filename.endswith(".m4a"):
            self.set_header("Content-Type", "audio/mp4")
        elif filename.endswith(".opus"):
            self.set_header("Content-Type", "audio/opus")
        else:
            self.set_header("Content-Type", "audio/mpeg")

        # Support range requests for audio playback
        self.set_header("Accept-Ranges", "bytes")
        file_size = os.path.getsize(file_path)

        range_header = self.request.headers.get("Range")
        if range_header:
            range_match = re.match(r"bytes=(\d+)-(\d*)", range_header)
            if range_match:
                start = int(range_match.group(1))
                end = (
                    int(range_match.group(2)) if range_match.group(2) else file_size - 1
                )

                if start >= file_size:
                    self.set_status(416)
                    return

                self.set_status(206)
                self.set_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.set_header("Content-Length", str(end - start + 1))

                with open(file_path, "rb") as f:
                    f.seek(start)
                    remaining = end - start + 1
                    while remaining > 0:
                        chunk_size = min(8192, remaining)
                        chunk = f.read(chunk_size)
                        if not chunk:
                            break
                        self.write(chunk)
                        remaining -= len(chunk)
                return

        # Normal file transfer
        self.set_header("Content-Length", str(file_size))
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(8192)
                if not chunk:
                    break
                self.write(chunk)


def routes():
    return [
        # Public feeds (no auth required)
        (r"/podcast/?", PodcastIndex),
        (r"/podcast/all", PodcastAll),
        (r"/podcast/book/([0-9]+)", PodcastBook),
        (r"/podcast/book/([0-9]+)/opml", PodcastBookOpml),
        (r"/podcast/category/(.+)", PodcastCategory),
        (r"/podcast/tag/(.+)", PodcastTag),
        (r"/podcast/author/(.+)", PodcastAuthor),
        # Token-authenticated feeds for user-specific content
        (r"/podcast/([a-zA-Z0-9]+)/book/([0-9]+)", PodcastTokenBook),
        (
            r"/podcast/([a-zA-Z0-9]+)/?",
            PodcastTokenIndex,
        ),
        # Token-authenticated audio file serving
        (r"/podcast/audio/([0-9]+)/([a-zA-Z0-9]+)/(.+)", PodcastAudioFile),
    ]
