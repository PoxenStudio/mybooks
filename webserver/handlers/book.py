#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import inspect
import json
import logging
from venv import logger
import os
import random
import re
import shutil
import time
import traceback
import urllib
import asyncio
import threading
from typing import Optional
from concurrent.futures import ThreadPoolExecutor
from webserver.i18n import _

import tornado.escape
from tornado import web
from sqlalchemy import func

from webserver import loader, perf, site_time, utils
from webserver.base import accel
from webserver.base.formatter import BookFormatter, ReadingStateFormatter
from webserver.base.html_sanitize import sanitize_book_comments
from webserver.base.image_generator import ImageGenerator
from webserver.base.image_helper import ImageHelper
from webserver.base.epub_helper import EpubHelper
from webserver.base.meta_helper import guess_authors, guess_tags
from webserver.base.homepage import get_homepage_config
from webserver.base import modules as feature_modules
from webserver.services.book_visit_service import BookVisitService
from webserver.services import book_association_service
from webserver.services.book_access_service import BookAccessService
from webserver.services.autofill import AutoFillService
from webserver.services.perf_monitor import PerfMonitor
from webserver.services.ai_fillinfo import AIFillInfoService
from webserver.services.catalog import CatalogExtractService
from webserver.services.word_count import WordCountService
from webserver.services.book_search import BookSearch
from webserver.services import converter
from webserver.services.converter import ConverterService
from webserver.services.extract import ExtractService, load_txt_content_index
from webserver.services.mail import MailService
from webserver.services.mail_batch import pack_minimal_groups
from webserver.handlers.base import BaseHandler, ListHandler, auth, js, throttle
from webserver.models import BookReadingStats as BookFormatReadingStatsModel, Item, MyNexusBookAnalysis, Reading, ReadingState, Reader, ScanFile
from webserver.services.reading_stats_service import ManualReadingService, ReadingStatsService
from webserver.services.scan_service import ScanService, SCAN_EXT, ImportOptions
from webserver.services.download_quota_service import DownloadQuotaService
from webserver.services.guest_download_quota_service import GuestDownloadQuotaService
from webserver.services.book_review_service import BookReviewService
from webserver.recommend import RecommendConfig, RecommendContext, home_seed, utc_now
from webserver.plugins.meta import douban, douban_v2
from webserver.plugins.meta.bookbarn_tags import BookBarnTags
from webserver.plugins.parser.txt import get_content_encoding
from webserver.handlers.audio import AudioUtils
from webserver import constants
from webserver.constants import COLUMN_CATEGORY, CALIBRE_COLUMN_CATEGORY
from webserver.constants import ACCEPTED_BOOK_FORMATS, CALIBRE_ERROR_FLAG, SCANNED_DOCUMENT_FORMATS
from webserver.base.book_files import InvalidBookFileError, read_book_metadata, validate_book_file
from webserver.constants import CALIBRE_COLUMN_BOOK_TYPE, CALIBRE_COLUMN_PHY_COUNT
from webserver.constants import BOOK_TYPE_EBOOK, BOOK_TYPE_PHYSICAL, AUTO_FILL_META
from webserver.constants import COLUMN_EXT_LINK, CALIBRE_COLUMN_EXT_LINK
from webserver.constants import CALIBRE_COLUMN_LOCATION, COLUMN_LOCATION
from webserver.constants import CALIBRE_COLUMN_DYNAMIC_COVER, COLUMN_DYNAMIC_COVER
from webserver.constants import CALIBRE_COLUMN_TRANSLATORS, COLUMN_TRANSLATORS
from webserver.constants import CALIBRE_COLUMN_FOLDER, COLUMN_FOLDER
from webserver.base import folder_helper as fh


def _load_jieba():
    try:
        import jieba
        return jieba
    except ImportError:
        return None


CONF = loader.get_settings()


MAX_SHOWN_IDS = 500
SUGGESTION_COUNT = 12
SUGGESTION_SPARE = 4

_UNSET = object()


def _editable_merge_book_ids(handler, candidate_ids=None):
    """上传同名合并的候选过滤：返回当前用户可编辑的 book_id 集合。

    - 有编辑权限且为管理员：返回 None（全部可编辑）；
    - 其他普通用户：只返回自己作为 collector_id 的书籍（他人私有 sole 书自然排除）；
    - 无编辑权限/未登录：返回空集合。
    - candidate_ids 非空时仅查询这些候选（用于状态轮询等小结果集场景）。
    """
    user = getattr(handler, "current_user", None)
    can_edit = getattr(user, "can_edit", None)
    if not user or not callable(can_edit) or not can_edit():
        return set()
    if _handler_is_admin(handler):
        return None
    user_id_fn = getattr(handler, "user_id", None)
    user_id = user_id_fn() if callable(user_id_fn) else getattr(user, "id", None)
    if not user_id:
        user_id = getattr(user, "id", None)
    if not user_id:
        return set()
    try:
        query = handler.sqlite_session.query(Item.book_id).filter(Item.collector_id == user_id)
        if candidate_ids is not None:
            query = query.filter(Item.book_id.in_(candidate_ids))
        rows = query.all()
    except Exception:
        logging.exception("Failed to resolve editable merge book ids for user %s", user_id)
        return set()
    return {row[0] for row in rows}


def _filter_merge_books(handler, books, editable_ids=_UNSET):
    """按编辑权限过滤同名合并候选，返回实际可并入的 book_id 列表。"""
    books = list(books)
    if editable_ids is _UNSET:
        if not hasattr(handler, "current_user"):
            return books
        if not hasattr(handler, "sqlite_session"):
            return [bid for bid in books if _can_edit_book(handler, bid)]
        editable_ids = _editable_merge_book_ids(handler)
    if editable_ids is not None:
        books = [bid for bid in books if bid in editable_ids]
    return books


def _hidden_book_ids_for_handler(handler):
    """当前访问者不可见且存在的私藏书籍 ID 列表。

    返回 [] 表示无需过滤；返回 None 表示可见性判定失败（调用方按全部隐藏失败关闭）。
    管理员/所有者/游客口径复用 BaseHandler._existing_invisible_private_book_ids。
    """
    method = getattr(handler, "_existing_invisible_private_book_ids", None)
    try:
        if callable(method):
            hidden = method()
        else:
            hidden = BaseHandler._existing_invisible_private_book_ids(handler)
    except Exception:
        logging.exception("Failed to resolve invisible private book ids")
        return None
    if getattr(hidden, "HIDE_ALL", False):
        return None
    try:
        return sorted(int(book_id) for book_id in hidden)
    except Exception:
        logging.exception("Invalid invisible private book ids result")
        return None


def _parse_positive_int_arg(raw):
    """解析 ASCII 正整数参数；非法/超大数字（int 转换溢出）返回 None。"""
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        text = str(raw).strip()
    except (TypeError, ValueError, OverflowError):
        return None
    if not re.fullmatch(r"[0-9]+", text):
        return None
    try:
        value = int(text)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if 0 < value <= 9223372036854775807 else None


def _handler_is_admin(handler):
    is_admin = getattr(handler, "is_admin", None)
    if callable(is_admin):
        try:
            return bool(is_admin())
        except Exception:
            return False
    return bool(is_admin)


def _can_edit_book(handler, book_id):
    """单个书籍的编辑权限：can_edit + (管理员 或 所有者)。"""
    user = getattr(handler, "current_user", None)
    can_edit = getattr(user, "can_edit", None)
    if not user or not callable(can_edit) or not can_edit():
        return False
    if _handler_is_admin(handler):
        return True
    user_id = getattr(user, "id", None)
    if user_id is None:
        viewer_fn = getattr(handler, "_current_viewer_user_id", None)
        user_id = viewer_fn() if callable(viewer_fn) else None
    if user_id is None:
        user_id_fn = getattr(handler, "user_id", None)
        user_id = user_id_fn() if callable(user_id_fn) else None
    owner_fn = getattr(handler, "is_book_owner", None)
    return bool(callable(owner_fn) and owner_fn(book_id, user_id))


def _call_with_supported_kwargs(func, args, kwargs):
    """按被调方签名裁剪关键字参数，兼容只接受部分参数的裸测试替身。"""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return func(*args, **kwargs)
    parameters = signature.parameters
    if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters.values()):
        return func(*args, **kwargs)
    filtered = {key: value for key, value in kwargs.items() if key in parameters}
    return func(*args, **filtered)


def _get_book_unchecked(handler, book_id, fully=False, raise_exception=False):
    """已通过访问校验后按 id 取书（关闭 handler 侧可见性过滤）。

    测试替身可能不接受 check_visibility/fully，遇到对应 TypeError 时逐项降级重试。
    """
    kwargs = {"raise_exception": raise_exception, "check_visibility": False}
    if fully:
        kwargs["fully"] = True
    getter = handler.get_book
    while True:
        try:
            return _call_with_supported_kwargs(getter, (book_id,), kwargs)
        except TypeError as err:
            message = str(err)
            changed = False
            if "check_visibility" in message and "check_visibility" in kwargs:
                kwargs.pop("check_visibility")
                changed = True
            if "fully" in message and "fully" in kwargs:
                kwargs.pop("fully")
                changed = True
            if not changed:
                raise


async def _get_book_async_unchecked(handler, book_id, fully=False, raise_exception=False):
    """_get_book_unchecked 的异步版本。"""
    kwargs = {"raise_exception": raise_exception, "check_visibility": False}
    if fully:
        kwargs["fully"] = True
    getter = handler.get_book_async
    while True:
        try:
            return await _call_with_supported_kwargs(getter, (book_id,), kwargs)
        except TypeError as err:
            message = str(err)
            changed = False
            if "check_visibility" in message and "check_visibility" in kwargs:
                kwargs.pop("check_visibility")
                changed = True
            if "fully" in message and "fully" in kwargs:
                kwargs.pop("fully")
                changed = True
            if not changed:
                raise


def _can_view_book(handler, book_id, permission=None):
    """当前访问者是否可见该书（其他用户的私藏 sole 书不可见）。

    permission 区分分享授权类别（read/download/any），避免只读分享被拿来下载。
    裸构造的测试 handler 既无 sqlite_session 也未覆写 can_view_book 时沿用旧行为
    视为可见（真实请求 handler 始终带 sqlite_session）。
    """
    checker = getattr(handler, "can_view_book", None)
    if not callable(checker):
        return True
    instance_dict = getattr(handler, "__dict__", None) or {}
    if getattr(handler, "sqlite_session", None) is None and "can_view_book" not in instance_dict:
        return True
    try:
        try:
            return bool(
                _call_with_supported_kwargs(
                    checker, (book_id,), {"permission": permission}
                )
            )
        except TypeError as err:
            if "permission" not in str(err):
                raise
            return bool(checker(book_id))
    except Exception:
        logging.exception("visibility check failed for book %s", book_id)
        return False


def _can_access_book(handler, book_id, permission="read"):
    """可见性校验：私藏书仅所有者/管理员可见；分享授权按 permission 精确放行。

    permission == "read" 只认阅读分享，permission == "download" 只认下载分享，
    "any"（仅元数据/落地页）任一授权即可。
    """
    if _can_view_book(handler, book_id, permission):
        return True
    try:
        if permission == "download":
            return bool(BookAccessService.share_download_granted(handler, book_id))
        if permission in (None, "any"):
            if BookAccessService.share_read_granted(handler, book_id):
                return True
            return bool(BookAccessService.share_download_granted(handler, book_id))
        return bool(BookAccessService.share_read_granted(handler, book_id))
    except Exception:
        return False


def _viewer_user_id(handler):
    """当前访问者 ID：优先 BaseHandler._current_viewer_user_id，兼容裸测试替身。"""
    viewer_fn = getattr(handler, "_current_viewer_user_id", None)
    if callable(viewer_fn):
        try:
            uid = viewer_fn()
            if uid is not None:
                return uid
        except Exception:
            pass
    user = getattr(handler, "current_user", None)
    uid = getattr(user, "id", None) if user is not None else None
    if uid is not None:
        return uid
    user_id_fn = getattr(handler, "user_id", None)
    return user_id_fn() if callable(user_id_fn) else None


def _book_id_exists(handler, book_id):
    """确认书籍 id 真实存在；无 has_id 的测试替身沿用旧行为视为存在。"""
    cache = getattr(handler, "calibre_db_cache", None)
    has_id = getattr(cache, "has_id", None)
    if not callable(has_id):
        return True
    try:
        return bool(has_id(int(book_id)))
    except Exception:
        return False


def _is_book_readable(handler, book):
    """阅读范围（ALLOW_READ_RANGE_SETTING）校验；测试替身无该方法时视为可读。"""
    checker = getattr(handler, "is_book_visible", None)
    if not callable(checker):
        return True
    try:
        return bool(checker(book))
    except Exception:
        logging.exception("read-range visibility check failed")
        return False


class Index(BaseHandler):
    def fmt(self, b, cover_only=False):
        if cover_only:
            return BookFormatter(self, b).format(include_comments=False)
        return BookFormatter(self, b).format(strip_comments=True)

    def _reader_avatar_url(self, reader):
        if not reader or not reader.avatar:
            return ""
        if reader.avatar.startswith("http"):
            return reader.avatar.replace("http://", "https://")
        return self.site_url + "/avatar/%s" % reader.avatar

    async def _social_recommend_books(self):
        """首页"其他用户推荐"：最近 90 天内被评价（且状态通过）的书，见 plan §2.3。
        仅登录且个人偏好 show_home_recommendations=True 时才计算，游客/关闭时返回空列表。

        是否展示这张卡由 HOMEPAGE_CONFIG 决定（见 homepage_from_legacy：老站点的
        ENABLE_BOOK_RECOMMEND_TO_OTHERS 只用于推导初始可见性）。这个 flag 继续管
        "评价是否计入推荐人数/详情页推荐"，不再反过来让首页卡片永远取不到数据。"""
        if not feature_modules.module_enabled(feature_modules.MODULE_SHARED_READING):
            return []
        if not CONF.get("ENABLE_BOOK_REVIEW", True) or perf.lite_on("LITE_NO_RECOMMEND"):
            return []
        if not self.current_user or not getattr(self.current_user, "show_home_recommendations", True):
            return []
        review_rows = BookReviewService.recent_recommendations(self.sqlite_session, days=90, limit=12)
        if not review_rows:
            return []
        rec_books = {b["id"]: b for b in await self.get_books_for_list_async(ids=[r.book_id for r in review_rows])}
        readers = {
            u.id: u for u in self.sqlite_session.query(Reader).filter(Reader.id.in_({r.reader_id for r in review_rows})).all()
        }
        result = []
        for row in review_rows:
            book = rec_books.get(row.book_id)
            if not book:
                continue
            book_data = self.fmt(book, cover_only=True)
            reader = readers.get(row.reader_id)
            book_data["recommender"] = {
                "nickname": (reader.name or reader.username) if reader else "",
                "avatar": self._reader_avatar_url(reader),
            }
            result.append(book_data)
        return result

    def _legacy_home_ids(self, ids, cnt_random, cnt_recent, avoid_ids=frozenset()):
        """avoid_ids：屏幕上已有的书（换一批的 exclude、其它区块已显示的书），尽量避开。

        先把避让后的池子用完，选不满再从全量里补——宁可重复也不开天窗，
        条数与不避让时一致（和推荐引擎 _pick_avoiding 同款语义：avoiding → excluding）。
        池子小就少给卡会让「换一批」把书架越换越短，小书库上尤其明显。"""

        def pick(pool, cnt, fallback_ids):
            """先挑光 pool；不够时从 fallback_ids() 里补到 cnt（宁可重复也不开天窗）。

            fallback 传函数是为了懒计算：全量排序在大书库上不便宜，只在真要补时才排。"""
            picked = random.sample(pool, min(cnt, len(pool)))
            if len(picked) < cnt:
                taken = set(picked)
                rest = [i for i in fallback_ids() if i not in taken]
                picked += random.sample(rest, min(cnt - len(picked), len(rest)))
            return picked

        pool = [i for i in ids if i not in avoid_ids]
        random_ids = pick(pool, cnt_random, lambda: ids)
        # 新书区沿用旧窗口：先从避让后池子里最新 600 本挑，不够时退到全库最新
        # 600 本补足（旧实现的兜底窗口），两处都不会把很旧的书当新书推
        fresh = sorted(pool, reverse=True)[0:600]
        new_ids = pick(fresh, cnt_recent, lambda: sorted(ids, reverse=True)[0:600])
        return sorted(random_ids, reverse=True), sorted(new_ids, reverse=True)

    def _stable_home(self):
        """Same results within a time bucket only when RECOMMEND_SEED_BUCKET_MINUTES > 0 and this is not a refresh."""
        return RecommendConfig.from_conf(CONF).seed_bucket_minutes > 0 and self.get_argument("refresh", "0") != "1"

    def _home_seed(self, reader_id):
        if self.get_argument("seed", ""):
            return self.get_argument("seed")
        if not self._stable_home():
            return str(time.time_ns())
        return home_seed(reader_id, utc_now(), RecommendConfig.from_conf(CONF).seed_bucket_minutes)

    def _shown_ids(self):
        """Books already on screen (`exclude=1,2,3`), avoided by the next batch when possible."""
        ids = [int(p) for p in self.get_argument("exclude", "").split(",") if p.strip().isdigit()]
        return frozenset(ids[:MAX_SHOWN_IDS])

    def _recommend_home_ids(self, cnt_random, cnt_recent, exclude_ids, seed, reader_id, avoid_ids=frozenset()):
        if not feature_modules.module_enabled(feature_modules.MODULE_SHARED_READING):
            return None
        if not CONF.get("RECOMMEND_ENABLE", True):
            return None
        if self.get_argument("personalized", "1") == "0":
            return None
        if perf.lite_on("LITE_NO_RECOMMEND"):
            return None
        service = self.settings.get("recommend")
        if service is None:
            return None
        ctx = RecommendContext(
            reader_id=reader_id,
            is_visible=self.is_features_visible,
            exclude_ids=frozenset(exclude_ids),
            rng=random.Random(seed),
            avoid_ids=self._shown_ids() | frozenset(avoid_ids),
            shuffle=not self._stable_home(),
        )
        try:
            result = service.home(ctx, cnt_random, cnt_recent)
        except Exception:
            logging.exception("[recommend] home recommendation failed, fall back to legacy")
            return None
        return (result.random_ids, result.new_ids, result.reasons) if result else None

    def _fmt_with_reason(self, book, reasons, cover_only=False):
        data = self.fmt(book, cover_only=cover_only)
        reason = reasons.get(book["id"])
        if reason:
            data["reason"] = {"type": reason.type, "value": reason.value}
        return data

    def _all_book_ids(self):
        return list(self.calibre_db_cache.all_book_ids())

    @js
    async def get(self):
        """首页基础数据：只返回布局配置。

        随机/新书/社交推荐的计算很重（读 calibre、构建推荐池），原来放在这里会阻塞
        SSR 的 asyncData，推迟首屏 HTML（FCP）。现在书籍列表拆到 /api/index/<section>，
        由页面 mounted 后按需加载，/api/index 只做一次内存里的配置读取。
        """
        return {"err": "ok", "homepage": get_homepage_config()}


class IndexSection(Index):
    """按需加载的首页图书区块：/api/index/random、/api/index/new、/api/index/social。

    推荐池按键（读者、n_random、n_new、特征版本）缓存，所以 random/new 两个接口
    用同一组 canonical 数量调用时只会构建一次池，第二个接口直接复用。
    """

    SECTION = ""
    SECTION_KEYS = {
        "random": "index.randomRecommendation",
        "new": "index.newRecommendation",
        "social": "index.socialRecommendation",
    }

    def _hidden(self, hidden):
        key = self.SECTION_KEYS.get(self.SECTION, "")
        return key in hidden

    def _canonical_counts(self, hidden):
        random_count = int(CONF.get("MAIN_PAGE_RANDOM_COUNT", 12))
        recent_count = int(CONF.get("MAIN_PAGE_RECENT_COUNT", 12))
        if perf.lite_on("LITE_PAGE_SIZE"):
            random_count = min(random_count, 12)
            recent_count = min(recent_count, 12)
        if "index.randomRecommendation" in hidden:
            random_count = 0
        if "index.newRecommendation" in hidden:
            recent_count = 0
        return max(random_count, 0), max(recent_count, 0)

    def _empty_result(self):
        result = {"err": "ok", "%s_books" % self.SECTION: []}
        if self.SECTION in ("random", "new"):
            result["%s_books_count" % self.SECTION] = 0
            result["seed"] = ""
        return result

    async def _section_books(self, ids, reasons, cover_only):
        if not ids:
            return []
        books = {b["id"]: b for b in await self.get_books_for_list_async(ids=list(ids), convert_to_local_tz=False)}
        return [self._fmt_with_reason(books[i], reasons, cover_only=cover_only) for i in ids if i in books]

    @js
    @throttle()
    async def get(self):
        section = self.SECTION
        homepage_config = get_homepage_config()
        hidden = set(homepage_config.get("hidden") or [])
        if self._hidden(hidden):
            return self._empty_result()

        if section == "social":
            return {"err": "ok", "social_recommend_books": await self._social_recommend_books()}

        cnt_random, cnt_recent = self._canonical_counts(hidden)
        if section == "random":
            if cnt_random <= 0:
                return self._empty_result()
            requested = max(0, min(int(self.get_argument("random", cnt_random)), cnt_random))
        else:
            if cnt_recent <= 0:
                return self._empty_result()
            requested = max(0, min(int(self.get_argument("recent", cnt_recent)), min(cnt_recent, 200)))

        home_key = None
        viewer_uid = _viewer_user_id(self)
        viewer_is_admin = self._viewer_is_admin()
        if perf.lite_on("LITE_HOME_CACHE") and self.get_argument("refresh", "0") != "1":
            home_key = (
                section, viewer_uid, viewer_is_admin, requested, cnt_random, cnt_recent, self.get_argument("exclude", ""),
                self.get_argument("personalized", "1"), self.get_argument("seed", ""),
            )
            cached = BaseHandler._home_cache.get(home_key, self.library_version())
            if cached is not None:
                return cached

        t0 = time.perf_counter()
        ids = await self.run_calibre_read_async(self._all_book_ids)
        t_ids = time.perf_counter()
        if not ids:
            result = self._empty_result()
            result["err"] = "nobooks"
            return result

        cnt_recent = min(cnt_recent, len(ids))
        cnt_random = min(cnt_random, len(ids))
        reader_id = _viewer_user_id(self) or None
        seed = self._home_seed(reader_id)
        home_ids = self._recommend_home_ids(cnt_random, cnt_recent, [], seed, reader_id)
        random_ids, new_ids, reasons = home_ids or (*self._legacy_home_ids(ids, cnt_random, cnt_recent, self._shown_ids()), {})
        t_home = time.perf_counter()

        if section == "random":
            books = await self._section_books(random_ids[:requested], reasons, cover_only=True)
            result = {"err": "ok", "random_books_count": len(books), "random_books": books, "seed": seed if home_ids else ""}
        else:
            books = await self._section_books(new_ids[:requested], reasons, cover_only=False)
            result = {"err": "ok", "new_books_count": len(books), "new_books": books, "seed": seed if home_ids else ""}
        t_books = time.perf_counter()
        logging.info(
            "[index/%s timing] ids=%.0fms home(%s)=%.0fms fmt=%.0fms total=%.0fms",
            section, (t_ids - t0) * 1000, "recommend" if home_ids else "legacy",
            (t_home - t_ids) * 1000, (t_books - t_home) * 1000, (t_books - t0) * 1000,
        )
        if home_key is not None:
            BaseHandler._home_cache.put(home_key, self.library_version(), result)
        return result


class IndexRandom(IndexSection):
    SECTION = "random"


class IndexNew(IndexSection):
    SECTION = "new"


class IndexSocial(IndexSection):
    SECTION = "social"


class IndexHome(IndexSection):
    """首页首屏一次取回 social/new/random，避免三个请求串行等待。

    服务端 new/random 本来就共用同一候选池，合并后同时省掉一次候选池计算。
    “换一批”仍走原来的单区块接口。
    """

    SECTION = "home"

    @js
    @throttle()
    async def get(self):
        homepage_config = get_homepage_config()
        hidden = set(homepage_config.get("hidden") or [])
        social_visible = "index.socialRecommendation" not in hidden
        random_visible = "index.randomRecommendation" not in hidden
        new_visible = "index.newRecommendation" not in hidden
        cnt_random, cnt_recent = self._canonical_counts(hidden)

        result = {
            "err": "ok",
            "social_recommend_books": [],
            "random_books": [],
            "random_books_count": 0,
            "new_books": [],
            "new_books_count": 0,
            "seed": "",
        }
        if social_visible:
            result["social_recommend_books"] = await self._social_recommend_books()

        if not ((random_visible and cnt_random > 0) or (new_visible and cnt_recent > 0)):
            return result

        t0 = time.perf_counter()
        ids = await self.run_calibre_read_async(self._all_book_ids)
        t_ids = time.perf_counter()
        if not ids:
            result["err"] = "nobooks"
            return result

        cnt_recent = min(cnt_recent, len(ids))
        cnt_random = min(cnt_random, len(ids))
        reader_id = _viewer_user_id(self) or None
        seed = self._home_seed(reader_id)
        social_ids = frozenset(b.get("id") for b in result["social_recommend_books"] if b.get("id"))
        home_ids = self._recommend_home_ids(cnt_random, cnt_recent, [], seed, reader_id, avoid_ids=social_ids)
        random_ids, new_ids, reasons = home_ids or (
            *self._legacy_home_ids(ids, cnt_random, cnt_recent, self._shown_ids() | social_ids),
            {},
        )
        result["seed"] = seed if home_ids else ""

        if random_visible and cnt_random > 0:
            books = await self._section_books(random_ids[:cnt_random], reasons, cover_only=True)
            result["random_books"] = books
            result["random_books_count"] = len(books)
        if new_visible and cnt_recent > 0:
            books = await self._section_books(new_ids[:cnt_recent], reasons, cover_only=False)
            result["new_books"] = books
            result["new_books_count"] = len(books)

        logging.info(
            "[index/home timing] ids=%.0fms total=%.0fms social=%d new=%d random=%d",
            (t_ids - t0) * 1000, (time.perf_counter() - t0) * 1000,
            len(result["social_recommend_books"]), len(result["new_books"]), len(result["random_books"]),
        )
        return result


class HomepageConfig(BaseHandler):
    @js
    def get(self):
        return {"err": "ok", "config": get_homepage_config()}


class BookDetail(BaseHandler):
    @js
    def get(self, bid):
        book = None
        try:
            book_id = int(bid)
        except (TypeError, ValueError):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        # 先校验可见性/分享授权，再以 check_visibility=False 取完整数据：
        # 持有有效分享授权的私藏书不能被 list 用的隐藏过滤挡住。
        if not _can_access_book(self, book_id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        try:
            book = _get_book_unchecked(self, book_id, fully=True, raise_exception=False)
        except Exception as e:
            logging.error("get book %s failed: %s" % (bid, e))

        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if self.current_user and self.get_argument("track", "1") != "0":
            try:
                BookVisitService.record(self.current_user.id, book_id)
            except Exception as e:
                logging.error("record book visit failed: %s" % e)

        # 添加当前用户的阅读状态信息
        if self.current_user:
            reading_state = self.sqlite_session.query(ReadingState).filter(
                ReadingState.book_id == book_id,
                ReadingState.reader_id == self.current_user.id
            ).first()

            # 创建阅读状态映射
            if reading_state:
                book["state"] = ReadingStateFormatter.format_reading_state(reading_state)
            else:
                book["state"] = ReadingStateFormatter.format_reading_state(None)
        else:
            logging.info("User not logged in, skipping reading state.")

        if "state" not in book:
            book["state"] = {
                "favorite": 0,
                "favorite_date": None,
                "wants": 0,
                "wants_date": None,
                "read_state": 0,
                "read_date": None,
                "online_read": 0,
                "download": 0
            }

        # 分格式的阅读时长/进度统计
        formated_book = BookFormatter(self, book).format(with_files=True, with_perms=True)
        formated_book["reading_stats"] = ReadingStatsService.get_book_format_stats(self.current_user.id, book_id) if self.current_user else []
        analysis = self.sqlite_session.get(MyNexusBookAnalysis, book_id)
        ai_module_on = feature_modules.module_enabled(feature_modules.MODULE_AI)
        can_read_ai_data = bool(self.current_user or BookAccessService.guest_read_allowed(self, book_id))
        formated_book["ai_companion_available"] = bool(
            ai_module_on and self.current_user and analysis and analysis.status == "completed"
        )
        formated_book["ai_reading_guide"] = (
            analysis.reading_guide
            if ai_module_on and can_read_ai_data and analysis and analysis.status == "completed"
            else ""
        )
        from webserver.services.epub_variant_service import EpubVariantService

        formated_book["derivedDownload"] = EpubVariantService().derived_download(
            book_id, book.get("fmt_epub") if isinstance(book, dict) else None
        )
        if self.is_admin():
            mynexus_configured = False
            if ai_module_on and CONF.get("ENABLE_MYNEXUS") and CONF.get("MYNEXUS_URL") and CONF.get("MYNEXUS_TOKEN"):
                mynexus_configured = True
            formated_book["mynexus_configured"] = mynexus_configured
            formated_book["mynexus_analysis"] = {
                "status": analysis.status,
                "progress": analysis.progress,
                "error_msg": analysis.error_msg,
                "can_retry": analysis.status == "failed",
            } if (ai_module_on and analysis) else {"status": "not_started", "progress": 0, "error_msg": ""}

        return {
            "err": "ok",
            "kindle_sender": CONF["smtp_username"],
            "guest_access": None if self.current_user else BookAccessService.guest_read_source(self, book_id),
            "book": formated_book,
            # 有声书模块关闭时不再扫音频目录：详情页拿不到 audios，
            # 前端也就不会渲染播放/转写入口（关闭只隐藏，不动磁盘文件）。
            "audios": (
                AudioUtils.get_audios(bid, self.current_user.id if self.current_user else None)
                if feature_modules.module_enabled(feature_modules.MODULE_AUDIO)
                else {"status": "unavailable", "msg": _("有声书功能已关闭"), "count": 0}
            ),
        }


class BookTags(BaseHandler):
    # Update the tags by BookBarn Tags API
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        isbn = book.get("isbn", "")
        title = book.get("title", "")
        authors = book.get("authors", [])
        author = authors[0] if authors else ""

        if title.startswith("百度百科"):
            return {"err": "ok", "msg": _("无需更新")}

        try:
            api = BookBarnTags(token=CONF.get("BOOKBARN_TOKEN", ""))
            if not api:
                return {"err": "plugin.missing", "msg": _("BookBarn Tags插件未安装")}
            tags = api.get_tags(isbn=isbn, title=title, author=author)
            if not tags:
                tags = ""
            logging.info(f"BookBarn Tags for book {book_id} ({title}): {tags}")
            if len(tags) > 0:
                new_tags = tags.split(",") if tags else None
                if len(new_tags) > 0:
                    updated_tags = list(set(new_tags))
                    self.calibre_db.set_tags(book_id, updated_tags)
                    logging.info(f"Updated tags for book {book_id}: {updated_tags}")
                    return {"err": "ok", "msg": _("标签更新成功")}
            return {"err": "ok", "msg": _("标签已是最新，无需更新")}
        except Exception as e:
            logging.error(f"Error updating tags for book {book_id}: {e}")
            return {"err": "internal", "msg": _("更新标签时发生错误，请稍后再试")}


class BookAIFill(feature_modules.ModuleGateMixin, BaseHandler):
    """使用 AI 同步更新单本书的分类、标签、简介和作者介绍"""

    module_id = feature_modules.MODULE_AI

    @js
    @auth
    async def post(self, id):
        book_id = int(id)
        book = await self.get_book_async(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        # fill_one 内含同步 AI 请求与信息源联网搜索（可达分钟级），下放线程池避免冻住 ioloop
        result = await utils.run_in_threadpool(AIFillInfoService().fill_one, book_id, force=True)
        status = result.get("status", "fail")
        if status == "ok":
            return {
                "err": "ok",
                "msg": _("AI 更新成功"),
                "category": result.get("category", ""),
                "tags": result.get("tags", []),
            }
        return {"err": "ai.fill.failed", "msg": result.get("msg", _("AI 更新失败"))}


class BookUpdateTags(BaseHandler):
    """Batch update tags for all books with a specific tag"""
    @js
    @auth
    def post(self):
        if not self.is_admin() or not self.current_user.can_edit():
            return {"err": "user.no_permission", "msg": _("无权限")}

        tag_name = self.get_argument("tag", "").strip()
        if not tag_name:
            return {"err": "params.invalid", "msg": _("请指定标签名称")}

        try:
            # Search books by tag
            query = f'tags:="{tag_name}"'
            book_ids = self.calibre_db_cache.search(query)

            if not book_ids:
                return {"err": "ok", "msg": _("未找到包含该标签的书籍"), "count": 0}

            # Convert to list to avoid "Set changed size during iteration" error
            book_ids = list(book_ids)

            # Limit to 300 books
            total_count = len(book_ids)
            if total_count > 300:
                book_ids = book_ids[:300]
                logging.info(f"Limiting tag update to first 300 books out of {total_count}")

            # Call AutoFillService to update tags in background
            AutoFillService().auto_fill_all(book_ids, only_tags=True, force=True)

            msg = _("已提交 %d 本书籍的标签更新任务，正在后台处理, 请稍后刷新查看结果") % len(book_ids)
            if total_count > 300:
                msg += _("（共找到 %d 本，仅处理前 300 本）") % total_count

            return {"err": "ok", "msg": msg, "count": len(book_ids), "total": total_count}

        except Exception as e:
            logging.error(f"Error in batch tag update for tag {tag_name}: {e}")
            return {"err": "internal", "msg": _("批量更新标签时发生错误")}


class BookCategory(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        data = tornado.escape.json_decode(self.request.body)
        category = data.get(COLUMN_CATEGORY, "").strip()
        if category == '清除' or category.lower() == 'clear':
            category = ''
        logging.info(f"Updating category for book {book_id}: {category}")
        try:
            # Use set_field directly on the cache to avoid Metadata object issues
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_CATEGORY, {book_id: category})
            return {"err": "ok", "msg": _("分类更新成功")}
        except Exception as e:
            logging.error(f"Error updating category for book {book_id}: {e}")
            return {"err": "internal", "msg": _("更新分类失败")}


class BookLocation(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_PHYSICAL

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        data = tornado.escape.json_decode(self.request.body)
        location = data.get(COLUMN_LOCATION, "").strip()
        if len(location) > 20:
            return {"err": "params.location.invalid", "msg": _("位置信息过长")}

        logging.info(f"Updating location for book {book_id}: {location}")
        try:
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_LOCATION, {book_id: location})
            return {"err": "ok", "msg": _("位置更新成功")}
        except Exception as e:
            logging.error(f"Error updating location for book {book_id}: {e}")
            return {"err": "internal", "msg": _("更新位置失败")}


class BookCatalog(BaseHandler):
    """重新提取单本书籍的目录信息，优先使用EPUB，其次PDF、TXT"""
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        result = CatalogExtractService().extract_one(book_id, force=True)
        if result.get("err") != "ok":
            return {"err": result.get("err", "internal"), "msg": result.get("msg", _("目录提取失败"))}
        return {"err": "ok", "msg": _("目录提取成功"), "catalog": result.get("catalog", "")}


class BookWordCount(BaseHandler):
    """按需统计单本书籍字数（EPUB > TXT），结果写入 #word_count"""

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        return WordCountService().count_one(book_id)


class BookWordCountBatch(BaseHandler):
    """批量统计字数：传入 idlist 时只处理所选书（强制重算），否则处理全部书（跳过已有字数）"""

    @js
    @auth
    def post(self):
        if not self.is_admin() or not self.current_user.can_edit():
            return {"err": "user.no_permission", "msg": _("无权限")}

        service = WordCountService()
        if service.is_running:
            return {"err": "task.running", "msg": _("有字数统计任务正在运行中，请稍后再试")}

        data = tornado.escape.json_decode(self.request.body)
        idlist = data.get("idlist")

        if isinstance(idlist, list) and len(idlist) > 0:
            book_ids = [int(bid) for bid in idlist]
            force = True
        else:
            book_ids = list(self.calibre_db_cache.all_book_ids())
            force = False

        service.is_running = True
        try:
            service.count_batch(self.current_user.id, book_ids, force=force)
        except Exception:
            service.is_running = False
            raise
        msg = _("字数统计任务已启动，共 %d 本，右上角可以查看进度") % len(book_ids)
        return {"err": "ok", "msg": msg}


class BookCatalogBatch(BaseHandler):
    """批量提取书籍目录：传入idlist时只处理指定书籍(强制重新提取)，否则处理全部书籍(跳过已有目录的书籍)"""

    @js
    @auth
    def post(self):
        if not self.is_admin() or not self.current_user.can_edit():
            return {"err": "user.no_permission", "msg": _("无权限")}

        extract_status = CatalogExtractService().status()
        if extract_status["is_running"]:
            return {"err": "task.running", "msg": _("有目录提取任务正在运行中，请稍后再试")}

        data = tornado.escape.json_decode(self.request.body)
        idlist = data.get("idlist")

        if isinstance(idlist, list) and len(idlist) > 0:
            book_ids = [int(bid) for bid in idlist]
            force = True
        else:
            book_ids = list(self.calibre_db_cache.all_book_ids())
            force = False

        CatalogExtractService().extract_batch(self.current_user.id, book_ids, force=force)
        msg = _("目录提取任务已启动，共 %d 本，右上角可以查看进度") % len(book_ids)
        return {"err": "ok", "msg": msg}


class BookCategoryBatch(BaseHandler):
    @js
    @auth
    def post(self):
        if not self.is_admin() or not self.current_user.can_edit():
            return {"err": "user.no_permission", "msg": _("无权限")}

        data = tornado.escape.json_decode(self.request.body)
        category = data.get(COLUMN_CATEGORY, "").strip()
        author = data.get("author", "").strip()
        tag = data.get("tag", "").strip()
        series = data.get("series", "").strip()

        if not category:
            return {"err": "params.category.empty", "msg": _("分类不能为空")}

        if not author and not tag and not series:
            return {"err": "params.invalid", "msg": _("必须指定作者、标签或丛书")}

        # Find books
        book_ids = set()
        if author:
            # Search by author
            try:
                # Use calibre search syntax for author
                # authors:"=Author Name"
                query = f'authors:="{author}"'
                ids = self.calibre_db_cache.search(query)
                book_ids.update(ids)
            except Exception as e:
                logging.error(f"Error searching books by author {author}: {e}")
                return {"err": "internal", "msg": _("搜索作者书籍失败")}

        if tag:
            # Search by tag
            try:
                query = f'tags:="{tag}"'
                ids = self.calibre_db_cache.search(query)
                book_ids.update(ids)
            except Exception as e:
                logging.error(f"Error searching books by tag {tag}: {e}")
                return {"err": "internal", "msg": _("搜索标签书籍失败")}

        if series:
            # Search by series
            try:
                query = f'series:="{series}"'
                ids = self.calibre_db_cache.search(query)
                book_ids.update(ids)
            except Exception as e:
                logging.error(f"Error searching books by series {series}: {e}")
                return {"err": "internal", "msg": _("搜索丛书书籍失败")}

        if not book_ids:
            return {"err": "ok", "msg": _("未找到符合条件的书籍"), "count": 0}

        logging.info(
            f"Batch updating category to '{category}' for {len(book_ids)} books (Author: {author}, Tag: {tag}, Series: {series})"
        )

        count = 0
        try:
            # Update category for each book
            # We use the cache's set_field which expects {book_id: value}
            # To optimize, we can construct a dict for all books if set_field supports it,
            # but usually it's one call per update or specific batch APIs.
            # Looking at existing BookCategory.post, it uses:
            # self.calibre_db_cache.set_field('#category', {book_id: category})

            # set_field can handle a dict of {id: value}
            updates = {bid: category for bid in book_ids}
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_CATEGORY, updates)
            count = len(book_ids)

            return {"err": "ok", "msg": _("成功更新 %d 本书籍分类") % count, "count": count}
        except Exception as e:
            logging.error(f"Error batch updating category: {e}")
            return {"err": "internal", "msg": _("批量更新分类失败")}


class BookCategories(BaseHandler):
    def _filter_categories_by_reading_range(self, categories):
        """根据当前用户的阅读范围设置过滤分类列表，管理员和未登录用户不过滤"""
        user = self.current_user
        if not user:
            # 未登录用户只能看到未设置分类的书籍，因此只能看到一个空分类
            return []
        if not user or self.is_admin():
            return categories
        read_limit = getattr(user, 'read_limit', 0) or 0
        if read_limit == 0:
            return categories
        limit_cats = set(filter(None, (user.limit_categories or "").split(',')))
        if not limit_cats:
            return categories
        if read_limit == 1:
            return [c for c in categories if c["name"] in limit_cats]
        # read_limit == 2: 黑名单
        return [c for c in categories if c["name"] not in limit_cats]

    @js
    async def get(self):
        # Find the custom column for category
        category_key = CALIBRE_COLUMN_CATEGORY
        if category_key not in self.calibre_db.field_metadata:
            return {"err": "ok", "categories": []}

        meta = self.calibre_db.field_metadata[category_key]
        table = f"custom_column_{meta['colnum']}"
        link_table = f"books_{table}_link"

        # simple=1 时只返回自定义字段 #category 的分类列表，不统计数量
        simple = (self.get_argument("simple", "") or "").strip() == "1"
        hidden_ids = _hidden_book_ids_for_handler(self)
        if hidden_ids is None:
            return {"err": "ok", "categories": []}
        hidden_key = BaseHandler._visibility_cache_key(hidden_ids)
        params = None
        if simple:
            if hidden_ids:
                sql = f"""
                    SELECT DISTINCT t.value FROM {table} t
                    JOIN {link_table} l ON t.id = l.value
                    WHERE l.book NOT IN (SELECT value FROM json_each(?))
                    ORDER BY t.value
                """
                params = (json.dumps(hidden_ids),)
            else:
                sql = f"SELECT t.value FROM {table} t ORDER BY t.value"
        else:
            if hidden_ids:
                sql = f"""
                    SELECT t.value, count(l.book) as count
                    FROM {table} t
                    JOIN {link_table} l ON t.id = l.value
                    WHERE l.book NOT IN (SELECT value FROM json_each(?))
                    GROUP BY t.id
                    ORDER BY count DESC
                """
                params = (json.dumps(hidden_ids),)
            else:
                sql = f"""
                    SELECT t.value, count(l.book) as count
                    FROM {table} t
                    JOIN {link_table} l ON t.id = l.value
                    GROUP BY t.id
                    ORDER BY count DESC
                """

        try:
            version = self.library_version()
            cache_key = ("categories_simple" if simple else "categories", hidden_key)
            rows = BaseHandler._catalog_cache.get(cache_key, version)
            if rows is None:
                if params is None:
                    raw_rows = await self.run_calibre_sql(sql)
                else:
                    raw_rows = await self.run_calibre_sql(sql, params)
                if simple:
                    rows = [(row[0], 0) for row in raw_rows]
                else:
                    rows = [(row[0], row[1]) for row in raw_rows]
                BaseHandler._catalog_cache.put(cache_key, version, rows)
            categories = [{"name": row[0], "count": row[1]} for row in rows]

            if CONF.get(constants.ALLOW_READ_RANGE_SETTING, False):
                categories = self._filter_categories_by_reading_range(categories)

            return {"err": "ok", "categories": categories}
        except Exception as e:
            logging.error(f"Error fetching categories: {e}")
            return {"err": "internal", "msg": _("获取分类列表失败")}


class TagSearch(BaseHandler):
    @js
    async def get(self):
        q = (self.get_argument("q", "") or "").strip()
        try:
            limit = max(0, min(50, int(self.get_argument("limit", 20))))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("参数无效")}
        hidden_ids = _hidden_book_ids_for_handler(self)
        if hidden_ids is None:
            return {"err": "ok", "tags": []}
        if hidden_ids:
            sql = """SELECT tags.name, count(distinct books_tags_link.book) as count
            FROM tags JOIN books_tags_link ON tags.id = books_tags_link.tag
            WHERE tags.name LIKE ? ESCAPE '\\'
            AND books_tags_link.book NOT IN (SELECT value FROM json_each(?))
            GROUP BY tags.id ORDER BY count DESC LIMIT ?"""
            params = (q + "%", json.dumps(hidden_ids), limit)
        else:
            sql = """SELECT tags.name, count(distinct book) as count
            FROM tags left join books_tags_link on tags.id = books_tags_link.tag
            WHERE tags.name LIKE ? ESCAPE '\\'
            GROUP BY tags.id ORDER BY count DESC LIMIT ?"""
            params = (q + "%", limit)
        try:
            rows = await self.run_calibre_sql(sql, params)
            tags = [{"name": r[0], "count": r[1]} for r in rows]
            return {"err": "ok", "tags": tags}
        except Exception as e:
            logging.error(f"Error searching tags: {e}")
            return {"err": "internal", "msg": _("获取标签列表失败")}


class AuthorSearch(BaseHandler):
    @js
    async def get(self):
        """按输入内容动态查询已有作者，供编辑书籍时的作者输入框做自动完成。

        不传q（或q为空）时，默认按藏书量降序返回前100位作者。
        """
        q = (self.get_argument("q", "") or "").strip()
        try:
            limit = max(0, min(100, int(self.get_argument("limit", 100))))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("参数无效")}
        hidden_ids = _hidden_book_ids_for_handler(self)
        if hidden_ids is None:
            return {"err": "ok", "authors": []}
        if hidden_ids:
            sql = """SELECT authors.name, count(distinct books_authors_link.book) as count
            FROM authors JOIN books_authors_link ON authors.id = books_authors_link.author
            WHERE authors.name LIKE ? ESCAPE '\\'
            AND LOWER(authors.name) NOT IN ('佚名', 'unknown', '未知')
            AND books_authors_link.book NOT IN (SELECT value FROM json_each(?))
            GROUP BY authors.id ORDER BY count DESC LIMIT ?"""
            params = (q + "%", json.dumps(hidden_ids), limit)
        else:
            sql = """SELECT authors.name, count(distinct book) as count
            FROM authors left join books_authors_link on authors.id = books_authors_link.author
            WHERE authors.name LIKE ? ESCAPE '\\'
            AND LOWER(authors.name) NOT IN ('佚名', 'unknown', '未知')
            GROUP BY authors.id ORDER BY count DESC LIMIT ?"""
            params = (q + "%", limit)
        try:
            rows = await self.run_calibre_sql(sql, params)
            authors = [{"name": r[0], "count": r[1]} for r in rows]
            return {"err": "ok", "authors": authors}
        except Exception as e:
            logging.error(f"Error searching authors: {e}")
            return {"err": "internal", "msg": _("获取作者列表失败")}


class BookConverter(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        source = self.get_argument("source", "")
        target = self.get_argument("target", "")
        formats = [fmt for fmt in constants.ACCEPTED_BOOK_FORMATS if book.get("fmt_%s" % fmt)]
        status = converter.validate_conversion(formats, source, target)
        if status == "missing_params":
            return {"err": "params.invalid", "msg": _("请选择源格式和输出格式")}
        if status == "unsupported_source":
            return {"err": "params.invalid", "msg": _("该格式不支持转换")}
        if status == "source_missing":
            return {"err": "params.book.invalid", "msg": _("本书没有该源格式文件")}
        if status == "unsupported_target":
            return {"err": "params.invalid", "msg": _("不支持该格式转换")}
        if status == "target_exists":
            return {"err": "params.book.invalid", "msg": _("本书已有目标格式，不需要转换")}

        source = converter.normalize_book_format(source)
        target = converter.normalize_book_format(target)
        service = ConverterService()
        if service.is_book_converting(book):
            return {"err": "params.book.converting", "msg": _("本书正在转换中，请稍后再试")}
        logging.info(f"Start converting book {book_id} from {source} to {target}, title:{book.get('title', '')}")
        service.convert_and_save(_viewer_user_id(self), book, book["fmt_%s" % source], target)
        return {"err": "ok", "content": "%s" % _("开始转换，请稍后刷新页面查看")}


class BookToPDF(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        fmts = []
        paths = []
        has_pdf = False
        for fmt in ["epub", "azw3", "mobi", "azw", "pdf", "docx"]:
            book_path = book.get("fmt_%s" % fmt, None)
            if not book_path:
                continue
            if fmt == "pdf":
                has_pdf = True
                continue
            fmts.append(fmt)
            paths.append(book_path)

        if has_pdf:
            return {"err": "params.book.invalid", "msg": _("本书已有PDF版本, 不需要转换")}
        if len(fmts) == 0:
            return {"err": "params.book.invalid", "msg": _("本书不支持转换，仅支持EPUB及Kindle使用的格式转换为PDF")}

        fpath = paths[0]
        service = ConverterService()
        if service.is_book_converting(book):
            return {"err": "params.book.converting", "msg": _("本书正在转换中，请稍后再试")}
        service.convert_and_save(_viewer_user_id(self), book, fpath, "pdf")
        return {"err": "ok", "content": "%s" % _("开始转换，请稍后刷新页面查看")}


class BookSetSole(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(bid, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        bid = book["id"]
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(bid, _viewer_user_id(self))
        ):
            return {"err": "permission", "msg": _("无权操作")}

        succeed = False
        try:
            self.sqlite_session.query(Item).filter(Item.book_id == bid).update({"sole": not book["sole"]})
            self.sqlite_session.commit()
            succeed = True
        except Exception as e:
            self.sqlite_session.rollback()
            logging.error("set book %d sole failed: %s" % (bid, e))

        if succeed:
            return {"err": "ok", "msg": _("更新成功")}
        else:
            return {"err": "db.update.failed", "msg": _("更新失败，请稍后再试")}


class BookRefer(BaseHandler):
    _search_executor = ThreadPoolExecutor(max_workers=int(CONF.get("REFER_SEARCH_MAX_WORKERS", 6)))
    _search_cache_ttl = int(CONF.get("REFER_SEARCH_CACHE_TTL", 180))
    _search_max_concurrency = int(CONF.get("REFER_SEARCH_MAX_CONCURRENCY", 16))
    _search_cache = {}
    _search_inflight = {}
    _search_state_lock = threading.Lock()
    _search_semaphore = None

    meta_keys = ["cover_url", "source", "website", "title", "authors", "author_sort", "publisher", "comments", "provider_key", "provider_value", "isbn", "isbn13", "language", "identifiers", "tags", "series"]

    @classmethod
    def _get_search_semaphore(cls):
        if cls._search_semaphore is None:
            cls._search_semaphore = asyncio.Semaphore(cls._search_max_concurrency)
        return cls._search_semaphore

    @staticmethod
    def _build_search_key(title, isbn, publisher):
        return "|".join([(title or "").strip(), (isbn or "").strip(), (publisher or "").strip()])

    @classmethod
    def _get_cached_books(cls, key):
        now = time.time()
        with cls._search_state_lock:
            entry = cls._search_cache.get(key)
            if not entry:
                return None
            expires_at, books = entry
            if now >= expires_at:
                cls._search_cache.pop(key, None)
                return None
            return books

    @classmethod
    def _set_cached_books(cls, key, books):
        with cls._search_state_lock:
            cls._search_cache[key] = (time.time() + cls._search_cache_ttl, books)

    @classmethod
    def _cleanup_inflight(cls, key, fut):
        with cls._search_state_lock:
            current = cls._search_inflight.get(key)
            if current is fut:
                cls._search_inflight.pop(key, None)

    def _format_refer_books(self, books):
        rsp = []
        for b in books:
            try:
                d = dict((k, b.get(k, None)) for k in self.meta_keys)
                # Remoe the key with empty values
                d = {k: v for k, v in d.items() if v}
                if d.get("comments"):
                    d["comments"] = sanitize_book_comments(d["comments"])
                pubdate = b.get("pubdate")
                if b.rating:
                    d["rating"] = round(b.rating, 1)
                d["pubyear"] = pubdate.strftime("%Y") if pubdate else ""
                d["pubdate"] = pubdate.strftime("%Y-%m-%d") if pubdate else ""
                if not d.get("comments", ""):
                    d["comments"] = _("无详细介绍")
                rsp.append(d)
            except Exception as e:
                logging.error("get book meta error: %s" % e)
                logging.error(traceback.format_exc())
        return rsp

    def _convert_to_metadata(self, metadata):
        from calibre.ebooks.metadata.book.base import Metadata
        mi = Metadata(metadata.get("title", ""))
        mi.publisher = metadata.get("publisher", None)
        mi.authors = metadata.get("authors", [])
        mi.author_sort = metadata.get("author_sort", None)
        mi.isbn = metadata.get("isbn", "")
        mi.isbn13 = metadata.get("isbn13", None)
        mi.language = metadata.get("language", "zho")
        mi.identifiers = metadata.get("identifiers", None)
        comments = metadata.get("comments", None)
        mi.comments = sanitize_book_comments(comments) if comments else comments
        mi.website = metadata.get("website", None)
        mi.source = metadata.get("source", None)
        mi.provider_key = metadata.get("provider_key", None)
        mi.provider_value = metadata.get("provider_value", None)
        mi.cover_url = metadata.get("cover_url", None)
        mi.rating = metadata.get("rating", 0)
        mi.series = metadata.get("series", None)
        mi.tags = metadata.get("tags", [])
        if "pubdate" in metadata:
            mi.pubdate = utils.parse_date(metadata["pubdate"])
        return mi

    def plugin_fill_book_cover(self, provider_key, cover_url):
        return BookSearch.get_cover(provider_key, cover_url)

    def plugin_get_book_meta(self, provider_key, provider_value, mi):
        return BookSearch.get_metadata_by_provider(provider_key, provider_value, mi)

    def reset_book_meta(self, book_id, reset_meta=True, reset_comments=True, reset_cover=True):
        try:
            book_id = int(book_id)
        except (TypeError, ValueError, OverflowError):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        # 先校验可见性/存在性/权限，再读取书籍元数据与解析文件；隐藏书与不存在的书返回同一错误
        if not _can_access_book(self, book_id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        book = _get_book_unchecked(self, book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}
        for fmt in ["epub", "mobi", "azw", "azw3", "txt", "pdf", "djvu", "cbz"]:
            book_path = book.get("fmt_%s" % fmt, None)
            if book_path:
                break
        if not book_path:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        logging.info("[RESET]reset book meta for %d, path=%s" % (book_id, book_path))
        logging.info("[RESET]options: meta=%s comments=%s cover=%s", reset_meta, reset_comments, reset_cover)

        from calibre.ebooks.metadata.meta import get_metadata
        from calibre.utils.date import now as nowf
        book_name = os.path.basename(book_path)
        logging.info("[RESET]book name = " + repr(book_name))
        fmt = os.path.splitext(book_name)[1]
        fmt = fmt[1:] if fmt else None
        if not fmt:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        fmt = fmt.lower()

        # read ebook meta
        _translators = []
        with open(book_path, "rb") as stream:
            org_mi = get_metadata(stream, stream_type=fmt, use_libprs_metadata=True)
            org_mi.title = utils.super_strip(org_mi.title)
            if org_mi.authors:
                _authors_, _translators = guess_authors(org_mi.authors)
            else:
                _authors_, _translators = guess_authors([org_mi.author_sort])
            org_mi.authors = _authors_
            logging.info(f"[RESET] get the book title from book file: {org_mi.title}")
            if org_mi.isbn:
                org_mi.set("isbn", utils.super_strip(org_mi.isbn))
            else:
                org_mi.set("isbn", "")
            if org_mi.publisher:
                org_mi.set("publisher", utils.super_strip(org_mi.publisher))
            else:
                org_mi.set("publisher", "")
            if org_mi.tags:
                org_mi.set("tags", guess_tags(org_mi.tags))
            else:
                org_mi.set("tags", [])
            if org_mi.series:
                org_mi.set("series", utils.super_strip(org_mi.series))
            else:
                org_mi.set("series", "")
            if org_mi.series_index:
                try:
                    org_mi.set("series_index", float(org_mi.series_index))
                except Exception:
                    org_mi.set("series_index", 1.0)
        if org_mi.title and org_mi.title == CALIBRE_ERROR_FLAG:
            return {"err": "book.invalid", "msg": _("此书籍文件无法识别, 或者受DRM保护无法处理")}

        if fmt == "txt":
            org_mi.title = book.get("title", book_name[:-4])
            org_mi.authors = [_("佚名")]
            _translators = []
        elif fmt == "pdf":
            org_mi.title = book.get("title", org_mi.title)
            org_mi.authors = [_("佚名")]
            _translators = []

        if not self.is_admin() and not self.is_book_owner(book_id, self.user_id()):
            return {"err": "user.no_permission", "msg": _("无权限")}

        cur_mi = self.calibre_db.get_metadata(book_id, index_is_id=True)
        if not cur_mi:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        translators = ""
        if reset_meta:
            translators = ",".join(_translators)
            org_mi.set(CALIBRE_COLUMN_TRANSLATORS, translators)
            org_mi.set(CALIBRE_COLUMN_EXT_LINK, "")
        else:
            org_mi.title = cur_mi.title
            org_mi.authors = list(cur_mi.authors or [])
            org_mi.author_sort = cur_mi.author_sort
            org_mi.title_sort = cur_mi.title_sort
            org_mi.rating = cur_mi.rating
            org_mi.tags = list(cur_mi.tags or [])
            org_mi.publisher = cur_mi.publisher
            org_mi.series = cur_mi.series
            org_mi.series_index = cur_mi.series_index
            org_mi.pubdate = cur_mi.pubdate
            org_mi.languages = list(cur_mi.languages or [])
            org_mi.set_identifiers(dict(cur_mi.get_identifiers() or {}))
            org_mi.set_all_user_metadata(cur_mi.get_all_user_metadata(make_copy=True))

        if reset_comments:
            org_mi.set("comments", _(""))
            if org_mi.get("comments", "") == "":
                org_mi.set("comments", _("无详细介绍"))
        else:
            org_mi.set("comments", cur_mi.comments)

        dynamic_cover = False
        if reset_cover:
            if CONF.get("USE_DYNAMIC_COVER", False) and org_mi.cover_data is not None:
                (data, mime) = org_mi.cover_data
                if data is None and mime is None:
                    author = org_mi.authors[0] if org_mi.authors else _("佚名")
                    data = ImageGenerator.generate_cover(org_mi.title, author)
                    if data:
                        org_mi.cover_data = ("jpeg", data)
                        dynamic_cover = True
            org_mi.cover_data = ImageHelper.sanitize_cover_data(org_mi.cover_data)
        else:
            org_mi.cover_data = (None, None)
            org_mi.cover = None

        org_mi.timestamp = nowf()
        if getattr(org_mi, "comments", None):
            org_mi.comments = sanitize_book_comments(org_mi.comments)
        self.calibre_db.set_metadata(book_id, org_mi, force_changes=True)
        if reset_meta:
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_EXT_LINK, {book_id: ""})
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_CATEGORY, {book_id: ""})
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_TRANSLATORS, {book_id: translators})
        if reset_cover:
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_DYNAMIC_COVER, {book_id: 1 if dynamic_cover else 0})
        try:
            from webserver.services.book_explore_index_service import BookExploreIndexService

            BookExploreIndexService.get().enqueue_book(book_id)
        except Exception:
            logging.exception("[book_explore_index] enqueue after reset meta failed book_id=%s", book_id)

        return {"err": "ok", "book_id": book_id}

    @js
    @auth
    async def get(self, id):
        book_id = int(id)
        if not _can_access_book(self, book_id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        # 带 title/isbn 参数时也必须先确认真实存在，避免区分隐藏书与不存在书
        if not _book_id_exists(self, book_id):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        # 优先使用URL参数中的书籍信息，避免查询数据库
        title = self.get_argument('title', "")
        isbn = self.get_argument('isbn', "")
        publisher = self.get_argument('publisher', "")

        # 如果参数不完整，则查询数据库获取（保持向后兼容）
        if not title and not isbn:
            mi = self.calibre_db.get_metadata(book_id, index_is_id=True)
            if not mi:
                return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
            title = title or mi.title
            isbn = isbn or mi.isbn
            publisher = publisher or mi.publisher

        logging.info(f"BookRefer: Searching for book meta with title='{title}', isbn='{isbn}', publisher='{publisher}'")
        key = self._build_search_key(title, isbn, publisher)
        cached_books = self._get_cached_books(key)
        if cached_books is not None:
            return {"err": "ok", "books": self._format_refer_books(cached_books,), "cached": True}

        semaphore = self._get_search_semaphore()
        loop = asyncio.get_running_loop()

        async with semaphore:
            created = False
            with self._search_state_lock:
                fut = self._search_inflight.get(key)
                if fut is None:
                    fut = loop.run_in_executor(
                        self._search_executor,
                        BookSearch.search_books,
                        title,
                        isbn,
                        publisher,
                    )
                    self._search_inflight[key] = fut
                    created = True

            if created:
                fut.add_done_callback(lambda f, _key=key: self._cleanup_inflight(_key, f))

            search_timeout = float(CONF.get("REFER_SEARCH_TIMEOUT", 60))
            try:
                books = await asyncio.wait_for(asyncio.shield(fut), timeout=search_timeout)
            except asyncio.TimeoutError:
                logging.warning("BookRefer search timeout: key=%s", key)
                fallback = self._get_cached_books(key) or []
                return {"err": "timeout", "books": self._format_refer_books(fallback), "msg": _("查询超时，请稍后重试")}
            except Exception as e:
                logging.error("BookRefer search failed: %s", e)
                fallback = self._get_cached_books(key) or []
                return {"err": "search.failed", "books": self._format_refer_books(fallback), "msg": _("查询失败，请稍后重试")}

        books = books or []
        if books:
            self._set_cached_books(key, books)
        return {"err": "ok", "books": self._format_refer_books(books)}

    @js
    @auth
    def post(self, id):
        try:
            book_id = int(id)
        except (TypeError, ValueError, OverflowError):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        # 鉴权顺序：可见性 -> 存在性 -> 编辑权限，全部通过后才读取 calibre 元数据/文件；
        # 隐藏书与不存在的书返回同一错误，避免存在性探测。
        if not _can_access_book(self, book_id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        book = _get_book_unchecked(self, book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not self.current_user.can_edit():
            return {"err": "permission", "msg": _("无权操作")}
        if not (self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))):
            return {"err": "user.no_permission", "msg": _("无权限")}

        should_reset = self.get_argument("reset", "no")
        if should_reset == "yes":
            reset_meta = self.get_argument("reset_meta", "yes") == "yes"
            reset_comments = self.get_argument("reset_comments", "yes") == "yes"
            reset_cover = self.get_argument("reset_cover", "yes") == "yes"
            if not (reset_meta or reset_comments or reset_cover):
                return {"err": "params.invalid", "msg": _("请至少选择一项进行重置")}
            return self.reset_book_meta(book_id, reset_meta, reset_comments, reset_cover)

        provider_key = self.get_argument("provider_key", "error")
        provider_value = self.get_argument("provider_value", "")
        only_meta = self.get_argument("only_meta", "")
        only_cover = self.get_argument("only_cover", "")
        only_author_comments = self.get_argument("only_author_comments", "")
        metadata = self.get_argument("metadata", "")
        if metadata:
            try:
                metadata = json.loads(metadata)
            except Exception as e:
                logging.error(f"Error parsing metadata JSON: {e}")
                return {"err": "params.invalid", "msg": _("无效的metadata参数")}
        mi = self.calibre_db.get_metadata(book_id, index_is_id=True)
        if not mi:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not self.is_admin() and not self.is_book_owner(book_id, self.user_id()):
            return {"err": "user.no_permission", "msg": _("无权限")}

        if not provider_key:
            return {"err": "params.provider_key.invalid", "msg": _("请求参数错误")}
        if not provider_value:
            return {"err": "params.provider_key.invalid", "msg": _("请求参数错误")}
        if [only_meta, only_cover, only_author_comments].count("yes") > 1:
            return {"err": "params.conflict", "msg": _("参数冲突")}

        refer_mi = None
        if provider_key == douban.KEY:
            try:
                refer_mi = self.plugin_get_book_meta(provider_key, provider_value, mi)
                if not refer_mi:
                    return {"err": "plugin.no_result", "msg": _("未找到相关信息或被限制访问，频繁出现请稍后再试，或查看日志确认原因")}
                # Correct the author if douban detail not return authors
                if not refer_mi.authors or (len(refer_mi.authors) == 1 and refer_mi.authors[0] in ("佚名", "")):
                    refer_mi.author_sort = metadata.get("author_sort", None) if metadata else mi.author_sort
                    refer_mi.authors = metadata.get("authors", []) if metadata else mi.authors
            except Exception as e:
                logging.error(f"Error fetching book meta from plugin {provider_key}: {e}")
                return {"err": "plugin.no_result", "msg": _("未找到相关信息或被限制访问，频繁出现请稍后再试，或查看日志确认原因")}
        else:
            if provider_key == douban_v2.KEY and metadata and metadata["comments"] == ".....":
                metadata["comments"] = ""
                refer_mi = self.plugin_get_book_meta(provider_key, provider_value, metadata)
            if not refer_mi:
                refer_mi = self._convert_to_metadata(metadata) if metadata else mi
            if only_meta != "yes" and only_author_comments != "yes":
                try:
                    cover_url = metadata.get("cover_url") if metadata else None
                    logging.debug(f"[Metadata] Try to get cover {cover_url}")
                    if cover_url:
                        refer_mi.cover_data = self.plugin_fill_book_cover(provider_key, cover_url)
                except Exception as e:
                    logging.error(f"Error filling book metadata from plugin {provider_key}: {e}")

        if not refer_mi:
            return {"err": "plugin.fail", "msg": _("拉取图书信息异常，请重试")}
        if getattr(refer_mi, "comments", None):
            refer_mi.comments = sanitize_book_comments(refer_mi.comments)

        _authors, _translators = [], []
        if only_cover == "yes":
            # just set cover
            if not refer_mi.cover_data or not refer_mi.cover_data[1]:
                return {"err": "plugin.no_cover", "msg": _("未找到封面信息")}
            mi.cover_data = refer_mi.cover_data
        elif only_author_comments == "yes":
            # just set authors and comments
            if refer_mi.authors:
                _authors, _translators = guess_authors(refer_mi.authors)
            elif refer_mi.author_sort:
                _authors, _translators = guess_authors([refer_mi.author_sort])
            if _authors:
                mi.authors = _authors
                if refer_mi.author_sort:
                    mi.author_sort = refer_mi.author_sort
            if refer_mi.comments:
                mi.comments = refer_mi.comments
            if not _authors and not refer_mi.comments:
                return {"err": "plugin.no_result", "msg": _("未找到作者及简介信息")}
        else:
            if only_meta == "yes":
                refer_mi.cover_data = None
            if len(refer_mi.tags) == 0 and len(mi.tags) == 0:
                ts = []
                for tag in CONF['BOOK_NAV'].replace("=", "/").replace("\n", "/").split("/"):
                    if tag in refer_mi.title or tag in refer_mi.comments:
                        ts.append(tag)
                    elif tag in refer_mi.authors:
                        ts.append(tag)
                if len(ts) > 0:
                    mi.tags += ts[:8]
                    logging.debug("tags are %s" % ','.join(mi.tags))
                    self.calibre_db.set_tags(book_id, mi.tags)
            # update authors
            if refer_mi.authors:
                _authors, _translators = guess_authors(refer_mi.authors)
            elif refer_mi.author_sort:
                _authors, _translators = guess_authors([refer_mi.author_sort])
            refer_mi.authors = _authors
            mi.smart_update(refer_mi, replace_metadata=True)

        refer_website = (getattr(refer_mi, "website", None) or (metadata or {}).get("website") or "").strip()
        if refer_website.startswith(("http://", "https://")) and len(refer_website) < 500:
            mi.set(CALIBRE_COLUMN_EXT_LINK, refer_website)
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_EXT_LINK, {book_id: refer_website})

        if getattr(mi, "comments", None):
            mi.comments = sanitize_book_comments(mi.comments)
        from calibre.utils.date import now as nowf
        mi.timestamp = nowf()
        self.calibre_db.set_metadata(book_id, mi, force_changes=True)
        if _translators:
            translators = ",".join(_translators)
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_TRANSLATORS, {book_id: translators})
        try:
            from webserver.services.book_explore_index_service import BookExploreIndexService

            BookExploreIndexService.get().enqueue_book(book_id)
        except Exception:
            logging.exception("[book_explore_index] enqueue after refer fill failed book_id=%s", book_id)
        return {"err": "ok"}


class BookCover(BaseHandler):
    def generate_default_cover(self, book_id, mi):
        from calibre.utils.date import now as nowf
        title = mi.title if mi.title else _("未知书籍")
        author = mi.authors[0] if mi.authors else _("佚名")
        cover_data = ImageGenerator.generate_cover(title, author)
        if cover_data:
            mi.cover_data = ("jpeg", cover_data)
            mi.timestamp = nowf()
            self.calibre_db.set_metadata(book_id, mi)
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_DYNAMIC_COVER, {book_id: 1})
            return {"err": "ok", "msg": _("已生成默认封面")}
        else:
            return {"err": "cover.generate_failed", "msg": _("生成封面失败")}

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        # 先校验可见性/存在性/编辑权限，再读取 calibre 元数据（隐藏书与不存在统一错误）
        if not _can_view_book(self, book_id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        book = _get_book_unchecked(self, book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "permission", "msg": _("无权操作")}
        mi = self.calibre_db.get_metadata(book_id, index_is_id=True)
        if not mi:
            return {"err": "params.book.invalid", "msg": _("书籍不存在")}

        fileinfo = self.request.files.get('cover_data')
        if not fileinfo:
            # 生成默认封面
            return self.generate_default_cover(book_id, mi)

        fileinfo = fileinfo[0]
        # Prepare cover data as (format, bytes) tuple for Calibre API
        img_data = fileinfo['body']
        # Determine image format from filename or content_type
        ext = os.path.splitext(fileinfo['filename'])[1].lower().lstrip('.')
        if not ext and 'content_type' in fileinfo:
            ext = fileinfo['content_type'].split('/')[-1]
        if ext == 'webp' or img_data[:4] == b'RIFF' and img_data[8:12] == b'WEBP':
            # Calibre/Qt 不带 webp 插件，改用 Pillow 解码后统一转成 jpeg 再保存
            try:
                img_data = ImageHelper.convert_to_jpeg(img_data)
            except Exception:
                logging.error(f"Failed to convert webp cover for book {book_id}: {traceback.format_exc()}")
                return {"err": "params.cover.invalid", "msg": _("封面图片格式无效")}
            ext = 'jpeg'
        from calibre.utils.date import now as nowf
        mi.cover_data = (ext or None, img_data)
        mi.timestamp = nowf()

        self.calibre_db.set_metadata(book_id, mi)
        self.calibre_db_cache.set_field(CALIBRE_COLUMN_DYNAMIC_COVER, {book_id: 0})
        return {"err": "ok"}


class BookCropCover(BaseHandler):
    @js
    @auth
    def post(self):
        if not self.current_user.can_edit():
            return {"err": "permission", "msg": _("无权操作")}
        book_ids = []
        try:
            data = tornado.escape.json_decode(self.request.body) if self.request.body else {}
            if not isinstance(data, dict):
                raise ValueError("invalid body")
            if "id" in data:
                book_ids.append(_parse_positive_int_arg(data["id"]))
            elif "ids" in data:
                if not isinstance(data["ids"], list):
                    raise ValueError("invalid ids")
                book_ids.extend(_parse_positive_int_arg(x) for x in data["ids"])
            else:
                req_id = self.get_argument("id", None)
                if req_id:
                    book_ids.append(_parse_positive_int_arg(req_id))
                else:
                    req_ids = self.get_arguments("ids")
                    if req_ids:
                        book_ids.extend(_parse_positive_int_arg(x) for x in req_ids)
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("参数无效")}
        if any(bid is None for bid in book_ids):
            return {"err": "params.invalid", "msg": _("参数无效")}
        if not book_ids:
            return {"err": "params.invalid", "msg": _("请指定书籍ID")}

        updated_count = 0
        failed_count = 0

        for book_id in book_ids:
            if not self.current_user.can_edit() or not (
                self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
            ):
                failed_count += 1
                continue
            try:
                # 获取当前封面
                cover_data = self.calibre_db.cover(book_id, index_is_id=True)
                if not cover_data:
                    logging.info("Book %d cover data is empty, skipped cropping." % book_id)
                    failed_count += 1
                    continue

                new_cover_bytes = ImageHelper.crop_white_borders(cover_data)
                if new_cover_bytes:
                    mi = self.calibre_db.get_metadata(book_id, index_is_id=True)
                    if mi:
                        from calibre.utils.date import now as nowf
                        mi.cover_data = ("jpeg", new_cover_bytes)
                        mi.timestamp = nowf()
                        self.calibre_db.set_metadata(book_id, mi)
                        self.calibre_db_cache.set_field(CALIBRE_COLUMN_DYNAMIC_COVER, {book_id: 0})
                        updated_count += 1
            except Exception as e:
                logging.error(f"Error cropping cover for book {book_id}: {e}")
                logging.error(traceback.format_exc())
                failed_count += 1

        return {
            "err": "ok",
            "msg": _("处理完成，成功更新 %d 本，跳过/失败 %d 本。") % (updated_count, len(book_ids) - updated_count),
            "data": {
                "updated": updated_count,
                "failed": len(book_ids) - updated_count
            }
        }


class BookFavorite(BaseHandler):
    @js
    @auth
    def post(self, id):
        """设置或取消收藏某本书"""
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        user_id = _viewer_user_id(self)
        data = tornado.escape.json_decode(self.request.body)
        favorite_status = data.get("favorite", False)

        # 查找或创建阅读状态记录
        reading_state = self.sqlite_session.query(ReadingState).filter(
            ReadingState.book_id == book_id,
            ReadingState.reader_id == user_id
        ).first()

        if not reading_state:
            reading_state = ReadingState(book_id, user_id)
            self.sqlite_session.add(reading_state)

        # 设置收藏状态
        reading_state.set_favorite(favorite_status)
        self.sqlite_session.add(reading_state)
        self.sqlite_session.commit()
        self.invalidate_recommendation()

        action = "收藏" if favorite_status else "取消收藏"
        return {"err": "ok", "msg": _("%s成功") % action}

    @js
    @auth
    def get(self):
        """获取当前用户的收藏（分页）"""
        user_id = _viewer_user_id(self)
        logging.info("User %d is fetching favorite books." % user_id)
        query = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.favorite == 1
        )
        total_cnt = query.count()

        start = self.get_argument_start()
        page_size = CONF.get("DEFAULT_PAGE_SIZE", 60)
        delta = max(min(int(self.get_argument("size", page_size)), 100), 0)
        reading_states = query.order_by(ReadingState.favorite_date.desc()).limit(delta).offset(start).all()

        # 批量获取所有书籍
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book['id']: book for book in self.get_books_for_list(ids=book_ids)}

        # 构建书籍状态字典
        state_dict = {state.book_id: state for state in reading_states}

        favorite_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = BookFormatter(self, book).format()
            book_data["state"] = ReadingStateFormatter.format_reading_state(state_dict[book_id])
            favorite_books.append(book_data)

        return {"err": "ok",
                "title": _("我的收藏"),
                "total": total_cnt,
                "books": favorite_books}


class BookVisits(BaseHandler):
    @js
    @auth
    def get(self):
        start = self.get_argument_start()
        page_size = CONF.get("DEFAULT_PAGE_SIZE", 60)
        size = max(min(int(self.get_argument("size", page_size)), 100), 0)
        rows, total = BookVisitService.list(_viewer_user_id(self), start, size)
        times = dict(rows)
        books_dict = {book["id"]: book for book in self.get_books_for_list(ids=list(times))} if times else {}
        books = []
        for book_id, visit_time in rows:
            book = books_dict.get(book_id)
            if not book:
                continue
            data = BookFormatter(self, book).format()
            data["visit_time"] = visit_time.isoformat()
            books.append(data)
        return {"err": "ok", "title": _("浏览记录"), "total": total, "books": books}


class BookVisitsClear(BaseHandler):
    @js
    @auth
    def post(self):
        BookVisitService.clear(_viewer_user_id(self))
        return {"err": "ok", "msg": _("浏览记录已清空")}


class BookAssociations(BaseHandler):
    @js
    def get(self, id):
        book_id = int(id)
        if not self.get_book(book_id, raise_exception=False):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        if not _can_access_book(self, book_id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        entries = book_association_service.entries_for_book(self.sqlite_session, book_id)
        ids = [other_id for other_id, _ in entries]
        books = {b["id"]: b for b in self.get_books_for_list(ids=ids)} if ids else {}
        result = []
        for other_id, category in entries:
            book = books.get(other_id)
            if not book:
                continue
            data = BookFormatter(self, book).format()
            data["association_category"] = category
            result.append(data)
        user = self.current_user
        can_edit = bool(user and user.can_edit() and (self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))))
        return {"err": "ok", "title": _("关联书籍"), "books": result, "can_edit": can_edit}


class BookAssociationsSave(BaseHandler):
    @js
    @auth
    def post(self, id):
        book_id = int(id)
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "params.book.no_permission", "msg": _("无权操作")}
        data = tornado.escape.json_decode(self.request.body) if self.request.body else {}
        link_id = book_association_service.save(
            self.sqlite_session,
            book_id,
            additions=data.get("additions") or [],
            updates=data.get("updates") or [],
            deletions=data.get("deletions") or [],
        )
        return {"err": "ok", "link_id": link_id}


class BookWantToRead(BaseHandler):
    @js
    @auth
    def post(self, id):
        """设置或取消待读某本书"""
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        user_id = _viewer_user_id(self)
        data = tornado.escape.json_decode(self.request.body)
        wants_status = data.get("wants", False)

        # 查找或创建阅读状态记录
        reading_state = self.sqlite_session.query(ReadingState).filter(
            ReadingState.book_id == book_id,
            ReadingState.reader_id == user_id
        ).first()

        if not reading_state:
            reading_state = ReadingState(book_id, user_id)
            self.sqlite_session.add(reading_state)

        # 设置待读状态
        reading_state.set_wants(wants_status)
        self.sqlite_session.add(reading_state)
        self.sqlite_session.commit()
        self.invalidate_recommendation()

        action = "标记为待读" if wants_status else "取消待读"
        return {"err": "ok", "msg": _("%s成功") % action}

    @js
    @auth
    def get(self):
        """获取当前用户的待读书籍（分页）"""
        user_id = _viewer_user_id(self)
        logging.info("User %d is fetching favorite books." % user_id)
        query = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.wants == 1
        )
        total_cnt = query.count()

        start = self.get_argument_start()
        page_size = CONF.get("DEFAULT_PAGE_SIZE", 60)
        delta = max(min(int(self.get_argument("size", page_size)), 100), 0)
        reading_states = query.order_by(ReadingState.wants_date.desc()).limit(delta).offset(start).all()

        # 批量获取所有书籍
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book['id']: book for book in self.get_books_for_list(ids=book_ids)}

        # 构建书籍状态字典
        state_dict = {state.book_id: state for state in reading_states}

        favorite_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = BookFormatter(self, book).format()
            book_data["state"] = ReadingStateFormatter.format_reading_state(state_dict[book_id])
            favorite_books.append(book_data)

        return {"err": "ok",
                "title": _("待读清单"),
                "total": total_cnt,
                "books": favorite_books}


class BookReading(BaseHandler):
    @js
    @auth
    def get(self):
        """获取当前用户的在读书籍（分页）"""
        user_id = _viewer_user_id(self)

        # 首页"在读书籍"卡片会带上 home=1 请求这个接口；ENABLE_HOMEPAGE_READING_BOOKS=False
        # 时直接返回空列表，让首页不显示这个板块，但不影响 /reading 列表页本身。
        is_home_request = self.get_argument("home", "") == "1"
        if is_home_request and not CONF.get("ENABLE_HOMEPAGE_READING_BOOKS", True):
            return {"err": "ok", "title": _("在读书籍"), "total": 0, "books": []}

        query = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 1  # 在读状态
        )
        total_cnt = query.count()

        start = self.get_argument_start()
        page_size = CONF.get("DEFAULT_PAGE_SIZE", 60)
        delta = max(min(int(self.get_argument("size", page_size)), 100), 0)

        # 按最近一次阅读时间倒序：web 阅读器和客户端同步都会更新 BookReadingStats.update_time
        # （见 reading_stats_service.py），一本书可能有多个格式的行，取其中最大的 update_time；
        # 没有任何 BookReadingStats 行（比如迁移前的旧数据）时退回 ReadingState.read_date。
        last_read_subq = (
            self.sqlite_session.query(
                BookFormatReadingStatsModel.book_id.label("book_id"),
                func.max(BookFormatReadingStatsModel.update_time).label("last_read_time"),
            )
            .filter(BookFormatReadingStatsModel.reader_id == user_id)
            .group_by(BookFormatReadingStatsModel.book_id)
            .subquery()
        )
        reading_states = (
            query.outerjoin(last_read_subq, last_read_subq.c.book_id == ReadingState.book_id)
            .order_by(func.coalesce(last_read_subq.c.last_read_time, ReadingState.read_date).desc())
            .limit(delta)
            .offset(start)
            .all()
        )

        # 批量获取所有书籍
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book['id']: book for book in self.get_books_for_list(ids=book_ids)}

        # 构建书籍状态字典
        state_dict = {state.book_id: state for state in reading_states}

        reading_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = BookFormatter(self, book).format(include_comments=not is_home_request)
            book_data["state"] = ReadingStateFormatter.format_reading_state(state_dict[book_id])
            reading_books.append(book_data)

        return {"err": "ok",
                "title": _("在读书籍"),
                "total": total_cnt,
                "books": reading_books}


class PrintBooks(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_PHYSICAL

    @js
    def get(self):
        title = _("实体书")

        try:
            # 查询所有实体书（通过Calibre自定义字段CALIBRE_COLUMN_BOOK_TYPE），按添加时间倒序排列
            self.calibre_db.sort(field="timestamp", ascending=False)
            all_ids = list(self.calibre_db_cache.search(
                f"{CALIBRE_COLUMN_BOOK_TYPE}:={BOOK_TYPE_PHYSICAL}"
            ))
            hidden_ids = self._invisible_private_book_ids()
            if getattr(hidden_ids, "HIDE_ALL", False):
                all_ids = []
            elif hidden_ids:
                all_ids = [bid for bid in all_ids if bid not in hidden_ids]
            total_cnt = len(all_ids)

            start = self.get_argument_start()
            delta = CONF.get("DEFAULT_PAGE_SIZE", 60)
            ids = all_ids[start:start + delta]
            books = self.get_books_for_list(ids=ids)
            books.sort(key=lambda x: ids.index(x["id"]))

            books_result = []
            for book in books:
                book_data = BookFormatter(self, book).format()
                books_result.append(book_data)

            return {"err": "ok",
                    "title": title,
                    "total": total_cnt,
                    "books": books_result}
        except Exception as e:
            traceback.print_exc()
            logging.error("Failed to get print books: %s", e)
            return {"err": "internal", "msg": _("获取实体书失败")}


class BookSoled(BaseHandler):
    @js
    @auth
    def get(self):
        """获取当前用户设为soled的所有图书信息"""
        user_id = _viewer_user_id(self)
        title = _("私有书籍")

        # 查询当前用户设为sole的所有图书，按添加时间倒序排列
        db_items = self.sqlite_session.query(Item).filter(
            Item.collector_id == user_id,
            Item.sole == 1
        ).order_by(Item.create_time.desc())

        try:
            start = self.get_argument_start()
            delta = 60
            items = db_items.limit(delta).offset(start).all()
            ids = [item.book_id for item in items]
            total_items = 0

            if len(ids) > 0:
                # 获取总数用于分页
                total_items = self.sqlite_session.query(Item).filter(
                    Item.collector_id == user_id,
                    Item.sole == 1
                ).count()

            books = self.get_books_for_list(ids=ids)
            books.sort(key=lambda x: x["id"], reverse=True)

            books_result = []
            for book in books:
                book_data = BookFormatter(self, book).format()
                books_result.append(book_data)

            return {"err": "ok",
                    "title": title,
                    "total": total_items,
                    "books": books_result}
        except Exception as e:
            import traceback
            traceback.print_exc()
            logging.error("Failed to get soled books: %s", e)
            return {"err": "internal", "msg": _("获取私有书籍失败")}


class BookReadDone(BaseHandler):
    @js
    @auth
    def get(self):
        """获取当前用户的已读完书籍（分页）"""
        user_id = _viewer_user_id(self)
        logging.info("User %d is fetching read done books." % user_id)
        query = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 2  # 已读完状态
        )
        total_cnt = query.count()

        start = self.get_argument_start()
        page_size = CONF.get("DEFAULT_PAGE_SIZE", 60)
        delta = max(min(int(self.get_argument("size", page_size)), 200), 10)
        reading_states = query.order_by(ReadingState.read_date.desc()).limit(delta).offset(start).all()

        # 批量获取所有书籍
        book_ids = [state.book_id for state in reading_states]
        books_dict = {book['id']: book for book in self.get_books_for_list(ids=book_ids)}

        # 构建书籍状态字典
        state_dict = {state.book_id: state for state in reading_states}

        read_done_books = []
        for book_id in book_ids:
            book = books_dict.get(book_id)
            if not book:
                continue
            book_data = BookFormatter(self, book).format()
            book_data["state"] = ReadingStateFormatter.format_reading_state(state_dict[book_id])
            read_done_books.append(book_data)

        return {"err": "ok",
                "title": _("已读完书籍"),
                "total": total_cnt,
                "books": read_done_books}


def _read_state_month_filter(today: datetime.date, server_tz=None):
    """「本月」在 ``ReadingState.read_date``（服务器本地 naive）坐标系下的半开区间。

    抽成模块级函数只为可测：``read_date`` 存的是 ``datetime.now()`` 写下的服务器本地
    时间，区间端点必须换算到同一坐标系（见 webserver/site_time.py）。返回两个
    SQLAlchemy 条件，调用方 ``filter(...)`` 时展开。
    """
    month_start, next_month_start = site_time.site_month_bounds_server_local(today, server_tz)
    return (ReadingState.read_date >= month_start, ReadingState.read_date < next_month_start)


class BookReadingStats(BaseHandler):
    @js
    @auth
    def get(self):
        """获取当前用户的阅读统计信息"""
        user_id = _viewer_user_id(self)
        logging.info("User %d is fetching reading statistics." % user_id)

        # 「本月」按站点时区切（见 webserver/site_time.py）。read_date 存的是服务器本地
        # naive 时间（models.py 用 datetime.now() 写入），不是 UTC；所以把站点侧的月界
        # 换算到同一坐标系再比较。直接对 read_date 做 extract(year/month) 等于按容器时区
        # 切月，容器时区与 site_timezone 不一致时，月初那几小时会被算进上个月。
        today = site_time.site_today()
        current_year, current_month = today.year, today.month
        in_current_month = _read_state_month_filter(today)

        # 总体统计
        total_reading = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 1  # 在读
        ).count()

        total_read_done = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 2  # 已读完
        ).count()

        # 本月统计 - 在读（本月设置为在读状态的书籍）
        month_reading = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 1,
            *in_current_month
        ).count()

        # 本月统计 - 已读完（本月读完的书籍）
        month_read_done = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 2,
            *in_current_month
        ).count()

        # 本月读完的书籍列表
        month_read_done_states = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 2,
            *in_current_month
        ).order_by(ReadingState.read_date.desc()).limit(12).all()

        month_read_done_books = []
        for state in month_read_done_states:
            book = self.get_book(state.book_id, raise_exception=False)
            if not book:
                continue
            book_data = BookFormatter(self, book).format()
            book_data["state"] = ReadingStateFormatter.format_reading_state(state)
            month_read_done_books.append(book_data)

        # 当前在读的书籍列表
        current_reading_states = self.sqlite_session.query(ReadingState).filter(
            ReadingState.reader_id == user_id,
            ReadingState.read_state == 1
        ).order_by(ReadingState.read_date.desc()).limit(12).all()

        current_reading_books = []
        for state in current_reading_states:
            book = self.get_book(state.book_id, raise_exception=False)
            if not book:
                continue
            book_data = BookFormatter(self, book).format()
            book_data["state"] = ReadingStateFormatter.format_reading_state(state)
            current_reading_books.append(book_data)

        return {
            "err": "ok",
            "stats": {
                "total_reading": total_reading,
                "total_read_done": total_read_done,
                "month_reading": month_reading,
                "month_read_done": month_read_done,
                "current_year": current_year,
                "current_month": current_month
            },
            "month_read_done_books": month_read_done_books,
            "current_reading_books": current_reading_books
        }


class BookReadingState(BaseHandler):
    @js
    @auth
    def post(self, id):
        """设置某本书的阅读状态"""
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        user_id = _viewer_user_id(self)
        data = tornado.escape.json_decode(self.request.body)
        read_state = data.get("read_state", 0)

        # 验证阅读状态值
        if read_state not in [0, 1, 2]:
            return {"err": "params.invalid", "msg": _("阅读状态参数错误")}

        # 查找或创建阅读状态记录
        reading_state = self.sqlite_session.query(ReadingState).filter(
            ReadingState.book_id == book_id,
            ReadingState.reader_id == user_id
        ).first()

        if not reading_state:
            reading_state = ReadingState(book_id, user_id)
            self.sqlite_session.add(reading_state)

        # 设置阅读状态
        reading_state.set_read_state(read_state)

        # 如果是在线阅读或下载操作，同时更新相应状态
        if data.get("online_read") is not None:
            reading_state.set_online_read(data["online_read"])
        if data.get("download") is not None:
            reading_state.set_download(data["download"])

        self.sqlite_session.add(reading_state)
        self.sqlite_session.commit()
        self.invalidate_recommendation()

        state_names = {0: "未读", 1: "在读", 2: "已读完"}
        return {"err": "ok", "msg": _("阅读状态已设置为：%s") % state_names[read_state]}

    @js
    @auth
    def get(self, id):
        """获取当前用户对某本书的阅读状态"""
        book_id = int(id)
        user_id = _viewer_user_id(self)

        reading_state = self.sqlite_session.query(ReadingState).filter(
            ReadingState.book_id == book_id,
            ReadingState.reader_id == user_id
        ).first()

        return ReadingStateFormatter.format_reading_state_with_api_format(reading_state)


class BookFormatReadingStats(BaseHandler):
    """当前用户对某本书、分格式的阅读时长/进度统计。

    GET 返回所有格式的统计（与 BookDetail 内嵌的 book["reading_stats"] 同源），可选 query
    参数 format 限定只查询某一个格式，
    POST 用于手动补记/纠正某个格式的时长、进度、开始/完成时间——例如导入历史阅读记录，
    或者网页阅读器等没有自动心跳/进度上报的场景。
    """

    @staticmethod
    def _parse_time(value):
        """接受 ISO8601 字符串或毫秒/秒级时间戳，统一转成 UTC 的 naive datetime。"""
        if value is None:
            return None
        if isinstance(value, (int, float)):
            ts = value / 1000.0 if value > 1e12 else value
            return datetime.datetime.utcfromtimestamp(ts)
        if isinstance(value, str):
            try:
                return datetime.datetime.fromisoformat(value)
            except ValueError:
                raise web.HTTPError(400, reason=_("时间格式无效：%s") % value)
        raise web.HTTPError(400, reason=_("时间格式无效：%s") % value)

    @js
    @auth
    def get(self, id):
        book_id = int(id)
        fmt = (self.get_query_argument("format", None) or "").strip().lower() or None
        return {"err": "ok", "stats": ReadingStatsService.get_book_format_stats(_viewer_user_id(self), book_id, fmt=fmt)}

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        data = tornado.escape.json_decode(self.request.body)
        fmt = (data.get("format") or "").strip().lower()
        if not fmt:
            return {"err": "params.invalid", "msg": _("缺少必填参数：format")}

        progress = None
        raw_progress = data.get("progress")
        if isinstance(raw_progress, (list, tuple)) and len(raw_progress) == 2:
            try:
                current, total = int(raw_progress[0]), int(raw_progress[1])
            except (TypeError, ValueError):
                return {"err": "params.invalid", "msg": _("progress 参数格式错误，应为 [当前, 总数]")}
            if total <= 0:
                return {"err": "params.invalid", "msg": _("progress 参数格式错误，应为 [当前, 总数]")}
            progress = (current, total)

        state = data.get("state")
        if state is not None and state not in (BookFormatReadingStatsModel.STATE_READING, BookFormatReadingStatsModel.STATE_FINISHED):
            return {"err": "params.invalid", "msg": _("阅读状态参数错误")}

        result = ReadingStatsService.update_book_format_stats(
            _viewer_user_id(self),
            book_id,
            fmt,
            duration_seconds=int(data.get("duration_seconds") or 0),
            progress=progress,
            start_time=self._parse_time(data.get("start_time")),
            finish_time=self._parse_time(data.get("finish_time")),
            state=state,
        )
        return {"err": "ok", "stats": result}


class BookReadingTimeCorrection(BaseHandler):
    """管理菜单"阅读时间补录"：按日期新增/编辑/删除一条手工阅读记录，差值同步到
    Reading 分桶、BookReadingStats、Reader.total_reading_seconds。"""

    MAX_DURATION_SECONDS = 18 * 3600

    @staticmethod
    def _parse_date(value):
        try:
            return datetime.datetime.strptime(value, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    @js
    @auth
    def get(self, id):
        book_id = int(id)
        date = self._parse_date(self.get_query_argument("date", None))
        if date is None:
            return {"err": "params.invalid", "msg": _("日期格式错误")}
        return {"err": "ok", **ManualReadingService.get_reference(_viewer_user_id(self), book_id, date)}

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        if not self.calibre_db_cache.has_id(book_id):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        book_formats = self.get_book_files(book_id)
        if not book_formats:
            return {"err": "params.invalid", "msg": _("这本书没有可阅读的电子书格式")}

        book_formats = tuple(fmt.lower() for fmt in book_formats)
        logging.info(f"Fomats: {book_formats}")

        data = tornado.escape.json_decode(self.request.body)
        date = self._parse_date(data.get("date"))
        if date is None:
            return {"err": "params.invalid", "msg": _("日期格式错误")}
        # 与分桶同一口径：按站点时区判「未来」，否则 UTC+8 的读者在本地凌晨补录当天
        # 会被 UTC 日判成明天而拒收
        if date > site_time.site_today():
            return {"err": "params.invalid", "msg": _("不能补录未来的阅读时间")}

        try:
            duration_seconds = int(data.get("duration_seconds"))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("缺少必填参数：duration_seconds")}
        if duration_seconds < 0 or duration_seconds > self.MAX_DURATION_SECONDS:
            return {"err": "params.invalid", "msg": _("单次阅读时长需在 0~18 小时之间")}

        result = ManualReadingService.upsert_entry(
            _viewer_user_id(self),
            book_id,
            date,
            duration_seconds,
            start_time=(data.get("start_time") or "").strip() or None,
            end_time=(data.get("end_time") or "").strip() or None,
            available_formats=book_formats,
        )
        return {"err": "ok", **result}

    @js
    @auth
    def delete(self, id):
        book_id = int(id)
        date = self._parse_date(self.get_query_argument("date", None))
        if date is None:
            return {"err": "params.invalid", "msg": _("日期格式错误")}
        result = ManualReadingService.delete_entry(_viewer_user_id(self), book_id, date)
        return {"err": "ok", **result}


class BookStateBatch(BaseHandler):
    ACTIONS = ("favorite", "wants", "reading", "read-done")

    @js
    @auth
    def post(self):
        """批量清除所选书籍在当前用户下的收藏/待读/阅读状态"""
        data = tornado.escape.json_decode(self.request.body)
        book_ids = data.get("book_ids") or []
        action = data.get("action")

        if action not in self.ACTIONS:
            return {"err": "params.invalid", "msg": _("操作类型参数错误")}
        if not isinstance(book_ids, list) or not book_ids:
            return {"err": "params.invalid", "msg": _("未选择任何书籍")}

        try:
            book_ids = [int(i) for i in book_ids]
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("书籍编号参数错误")}

        user_id = _viewer_user_id(self)
        reading_states = self.sqlite_session.query(ReadingState).filter(
            ReadingState.book_id.in_(book_ids),
            ReadingState.reader_id == user_id
        ).all()

        for reading_state in reading_states:
            if action == "favorite":
                reading_state.set_favorite(False)
            elif action == "wants":
                reading_state.set_wants(False)
            else:
                # "reading" 和 "read-done" 都是把阅读状态重置为未读
                reading_state.set_read_state(0)
            self.sqlite_session.add(reading_state)

        self.sqlite_session.commit()
        self.invalidate_recommendation()

        return {"err": "ok", "msg": _("已处理 %d 本书籍") % len(reading_states), "count": len(reading_states)}


class BookEdit(BaseHandler):
    KEYS = [
        "authors",
        "title",
        "comments",
        "tags",
        "publisher",
        "isbn",
        "series",
        "series_index",
        "rating",
        "languages",
        "translators"
    ]

    def _is_html_content(self, content: str) -> bool:
        if not content:
            return False
        html_pattern = re.compile(r'<[^>]+>')
        return bool(html_pattern.search(content))

    def edit_book(self, bid, data):
        # 实体书模块关闭时忽略物理字段：老缓存页/脚本仍可能提交 book_type/book_count/
        # location，此时登记与互转入口都已下线，写进去只会得到看不全也改不了的物理书
        if not feature_modules.module_enabled(feature_modules.MODULE_PHYSICAL):
            data = {
                key: val for key, val in data.items()
                if key not in ("book_type", "book_count", COLUMN_LOCATION)
            }
        from calibre.utils.date import now as nowf
        mi = self.calibre_db.get_metadata(bid, index_is_id=True, get_cover=True)
        need_update_cover = False
        if CONF.get("USE_DYNAMIC_COVER", False) and data.get("title", None) and data["title"] != mi.title:
            fmt, cover_data = mi.cover_data if mi.cover_data else (None, None)
            if cover_data is not None or mi.cover:
                dynamic_cover_flag = self.calibre_db.get_custom(bid, label=COLUMN_DYNAMIC_COVER, index_is_id=True)
                need_update_cover = dynamic_cover_flag == 1
            else:
                need_update_cover = True

        for key, val in data.items():
            if key not in self.KEYS:
                continue
            if key == "comments":
                if val is None:
                    val = ""
                elif not isinstance(val, str):
                    val = str(val)
                if not self._is_html_content(val):
                    # replace the line break with <br/> to avoid losing line break when display in web
                    val = val.replace("\n", "<br/>")
                # 简介是富文本 HTML，写入前按白名单清洗（防存储型 XSS）
                val = sanitize_book_comments(val)
            mi.set(key, val)

        if data.get("pubdate", None):
            content = douban.str2date(data["pubdate"])
            if content is None:
                return {"err": "params.pudate.invalid", "msg": _("出版日期参数错误，格式应为 2026-05-10或2026-05或2026年或2026")}
            mi.set("pubdate", content)

        if data.get("book_count", None):
            book_cnt = data.get("book_count", 0)
            if data.get("book_type", BOOK_TYPE_EBOOK) == BOOK_TYPE_PHYSICAL:
                mi.set(CALIBRE_COLUMN_PHY_COUNT, book_cnt)
                mi.set(CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_PHYSICAL)
            else:
                mi.set(CALIBRE_COLUMN_PHY_COUNT, 0)
                mi.set(CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_EBOOK)
            # Need to update the item too
            existing_item = self.sqlite_session.query(Item).filter(Item.book_id == bid).first()
            if existing_item:
                existing_item.book_count = book_cnt
                self.sqlite_session.add(existing_item)
                self.sqlite_session.commit()
            else:
                item = Item()
                item.book_id = bid
                item.collector_id = _viewer_user_id(self)
                item.book_type = data.get("book_type", BOOK_TYPE_EBOOK)
                item.book_count = book_cnt
                self.sqlite_session.add(item)
                self.sqlite_session.commit()

        if "tags" in data and not data["tags"]:
            self.calibre_db.set_tags(bid, [])

        if COLUMN_CATEGORY in data:
            category = (data[COLUMN_CATEGORY] or "").strip()
            if len(category) < 80:
                if category == '清除' or category.lower() == 'clear':
                    category = ''
                mi.set(CALIBRE_COLUMN_CATEGORY, category)
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_CATEGORY, {bid: category})
            else:
                logging.error("Too many characters in the category, ignore it!")
        if COLUMN_EXT_LINK in data:
            ext_link = data[COLUMN_EXT_LINK].strip()
            if len(ext_link) < 500 and (ext_link.startswith('http://') or ext_link.startswith('https://') or ext_link == ''):
                mi.set(CALIBRE_COLUMN_EXT_LINK, ext_link)
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_EXT_LINK, {bid: ext_link})
            else:
                logging.error("Too many characters in the external link, ignore it!")
        if COLUMN_LOCATION in data:
            location = data[COLUMN_LOCATION].strip()
            if len(location) < 64:
                mi.set(CALIBRE_COLUMN_LOCATION, location)
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_LOCATION, {bid: location})
            else:
                logging.error("Too many characters in the location, ignore it!")
        if COLUMN_TRANSLATORS in data:
            translators = ",".join(data.get(COLUMN_TRANSLATORS, []))
            mi.set(CALIBRE_COLUMN_TRANSLATORS, translators)
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_TRANSLATORS, {bid: translators})
        if COLUMN_FOLDER in data:
            folder = (data[COLUMN_FOLDER] or "").strip()
            mi.set(CALIBRE_COLUMN_FOLDER, folder)
            self.calibre_db_cache.set_field(CALIBRE_COLUMN_FOLDER, {bid: folder})

        if mi.authors:
            # authors中如果有.,则替换为·
            mi.authors = [a.replace(".", "·") for a in mi.authors]
        mi.timestamp = nowf()
        mi.title_sort = utils.get_title_sort(mi.title)
        # If the existing cover is dynamic generated, and the new title or author may cause the cover to be no longer suitable, we need to regenerate it
        if CONF.get("USE_DYNAMIC_COVER", False) and need_update_cover:
            author = mi.authors[0] if mi.authors else _("佚名")
            cover_data = ImageGenerator.generate_cover(mi.title, author)
            if cover_data:
                mi.cover_data = ("jpeg", cover_data)

        result = True
        try:
            self.calibre_db.set_metadata(bid, mi, force_changes=True)
        except Exception as e:
            result = False
            logging.error(f"[XXX]Failed to update metadata: {e} for bid: {bid}")
        if result:
            try:
                from webserver.services.book_explore_index_service import BookExploreIndexService

                BookExploreIndexService.get().enqueue_book(bid)
            except Exception:
                logging.exception("[book_explore_index] enqueue after edit failed bid=%s", bid)
        return result

    @js
    @auth
    def post(self, bid):
        book = self.get_book(bid, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        bid = book["id"]
        update_books = []
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(bid, _viewer_user_id(self))
        ):
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("参数无效")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("参数无效")}
        if COLUMN_FOLDER in data:
            try:
                data[COLUMN_FOLDER] = fh.normalize_folder(data.get(COLUMN_FOLDER, ""))
            except ValueError:
                return {
                    "err": "params.folder.invalid",
                    "msg": _("目录名无效：每级 1-%d 个字符，不含标点，最多 %d 级") % (fh.MAX_SEGMENT_LEN, fh.MAX_DEPTH),
                }
        logging.debug(f"Book edit data: {data}")
        id_list = data.get("ids", None)
        parsed_ids = None
        if id_list:
            if not isinstance(id_list, list):
                return {"err": "params.invalid", "msg": _("参数无效")}
            parsed_ids = []
            for raw_id in id_list:
                target_id = _parse_positive_int_arg(raw_id)
                if target_id is None:
                    return {"err": "params.invalid", "msg": _("参数无效")}
                parsed_ids.append(target_id)
            # 预校验全部目标后再写库：任一目标不存在或无权编辑则整体拒绝、不修改任何书籍
            for target_id in parsed_ids:
                target_book = self.get_book(target_id, raise_exception=False)
                if not target_book or not self.current_user.can_edit() or not (
                    self.is_admin() or self.is_book_owner(target_id, _viewer_user_id(self))
                ):
                    return {"err": "user.no_permission", "msg": _("无权限")}

        result = True
        failed = 0
        if parsed_ids and bid in parsed_ids:
            # 仅当有列表，且当前书籍在列表中时，才进行批量更新
            for target_id in parsed_ids:
                if not self.edit_book(target_id, data):
                    failed += 1
                update_books.append(target_id)
            if failed == len(parsed_ids):
                result = False
        else:
            result = self.edit_book(bid, data)
            update_books = [bid]
        if result:
            if failed > 0:
                return {"err": "ok", "msg": _("部分更新成功, 失败{failed}本书籍，可以从日志查看错误信息"), "books": update_books}
            else:
                return {"err": "ok", "msg": _("更新成功"), "books": update_books}
        else:
            return {"err": "ok", "msg": _("更新失败，可以从日志查看错误信息"), "books": update_books}


class BookDelete(BaseHandler):
    _deleting = set()

    @js
    @auth
    async def post(self, bid):
        book = await self.get_book_async(bid)
        bid = book["id"]

        # 删除由 can_delete 单独授权：支持「可删除但不可编辑」的权限组合
        if not self.current_user.can_delete() or not (
            self.is_admin() or self.is_book_owner(bid, _viewer_user_id(self))
        ):
            return {"err": "permission", "msg": _("无权操作")}

        if bid in BookDelete._deleting:
            return {"err": "ok", "msg": _("删除成功")}
        BookDelete._deleting.add(bid)
        try:
            await utils.run_in_threadpool(AudioUtils.clear_audio, bid)
            if await self.delete_book_async(bid, book.get("title", "")):
                return {"err": "ok", "msg": _("删除成功")}
            return {"err": "fail", "msg": _("删除失败, 请查看日志。如果一直出错，请联系管理员。")}
        finally:
            BookDelete._deleting.discard(bid)


class BookDeleteFormat(BaseHandler):
    @js
    @auth
    def post(self, bid):
        book = self.get_book(bid, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        bid = book["id"]

        # 删除格式同样只由 can_delete 授权，不要求编辑权限
        if not self.current_user.can_delete() or not (
            self.is_admin() or self.is_book_owner(bid, _viewer_user_id(self))
        ):
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
            fmt = data.get("format", "").strip().lower()
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        if not fmt:
            return {"err": "params.missing", "msg": _("格式参数不能为空")}

        fmt_key = "fmt_%s" % fmt
        if fmt_key not in book:
            return {"err": "format.not_found", "msg": _("书籍不包含 %s 格式") % fmt.upper()}

        # 检查书籍是否只有一个格式
        available_formats = book.get("available_formats", "")
        available_formats = [f.strip() for f in available_formats if f.strip()]
        if len(available_formats) <= 1:
            return {"err": "last.format", "msg": _("书籍只有一个格式，无法刪除")}

        try:
            self.calibre_db_cache.remove_formats({bid: [fmt.upper()]})
            self.add_msg("success", _("删除书籍《%s》的%s格式") % (book["title"], fmt))
            return {"err": "ok", "msg": _("删除%s格式成功" % fmt)}
        except Exception as e:
            logging.error(f"删除书籍《{book['title']}》的{fmt}格式失败: {e}")
            return {"err": "fail", "msg": _("删除%s格式失败, 请查看日志。如果一直出错，请联系管理员。" % fmt)}


class BookDownloadQuota(BaseHandler):
    def _is_cross_origin(self):
        origin = self.request.headers.get("Origin")
        if not origin:
            return False
        return origin.rstrip("/") != (self.site_url or "").rstrip("/")

    @js
    def get(self):
        """返回今日下载配额的使用情况，供前端在真正触发下载前做提示，不消耗配额。"""
        try:
            book_id = int(self.get_argument("book_id", ""))
        except (TypeError, ValueError):
            book_id = None
        if BookAccessService.share_download_granted(self, book_id):
            return {"err": "ok", "allowed": True, "used": 0, "quota": 0}
        if not self.current_user:
            # @js 会反射 Origin 并允许跨域读；访客配额只允许同源预检查读用量
            if self._is_cross_origin():
                return {"err": "ok", "allowed": True}
            result = GuestDownloadQuotaService.get_usage(self.request.remote_ip, book_id)
            if result.allowed:
                return {"err": "ok", "allowed": True, "used": result.used, "quota": result.quota}
            return {
                "err": "quota.exceeded",
                "allowed": False,
                "used": result.used,
                "quota": result.quota,
                "msg": _("访客今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota),
            }
        if not CONF.get("ENABLE_DOWNLOAD_QUOTA", False) or self.is_admin():
            return {"err": "ok", "allowed": True, "used": 0, "quota": 0}
        result = DownloadQuotaService.get_usage(self.current_user)
        allowed = result.quota == 0 or result.used < result.quota
        if allowed:
            return {"err": "ok", "allowed": True, "used": result.used, "quota": result.quota}
        return {
            "err": "quota.exceeded",
            "allowed": False,
            "used": result.used,
            "quota": result.quota,
            "msg": _("今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota),
        }


class BookDownloadSign(BaseHandler):
    @js
    @auth
    def get(self, bid):
        fmt = self.get_argument("fmt", "").strip()
        if not fmt or "/" in fmt or "." in fmt:
            return {"err": "params.invalid", "msg": _("参数错误")}
        return {"err": "ok", "sign": self.make_download_sign(self.current_user.id, bid, fmt)}


class BookDownload(BaseHandler, web.StaticFileHandler):
    def send_error_of_not_invited(self):
        self.set_header("WWW-Authenticate", "Basic")
        self.set_status(401)
        raise web.Finish()

    def initialize(self):
        self.root = "/"
        self.default_filename = None
        self.is_opds = self.get_argument("from", "") == "opds"
        BaseHandler.initialize(self)

    # tornado 原生 get_content 的 64KB 读块硬编码在方法内、且它是 classmethod（实例
    # 属性改不动），故以覆写方式放大 lite 模式整本下载的读块；带 Range 的请求与普通
    # 模式委托原生实现，行为不变。
    LITE_CHUNK_SIZE = 256 * 1024

    @classmethod
    def get_content(cls, abspath, start=None, end=None):
        if start is not None or end is not None or not perf.lite_on("LITE_DOWNLOAD_PATH_CACHE"):
            yield from super().get_content(abspath, start, end)
            return
        with open(abspath, "rb") as file:
            while True:
                chunk = file.read(cls.LITE_CHUNK_SIZE)
                if not chunk:
                    return
                yield chunk

    def prepare(self):
        BaseHandler.prepare(self)
        # OPDS 服务关闭后，带 from=opds 的旧直链也一并失效，避免绕过开关继续下载。
        if self.is_opds and not CONF.get("ENABLE_OPDS_SERVICE", True):
            raise web.HTTPError(404, reason="OPDS service is not enabled")
        bid = self.requested_book_id()
        if not self.current_user and not BookAccessService.guest_download_allowed(self, bid):
            # OPDS 匿名模式：目录和 acquisition 链接都绕过了站点级必须登录，
            # 下载不能再用 guest_download_allowed 把人挡回去；匿名开关优先于 OPDS 认证项。
            # 私藏（sole）书籍不在 OPDS 目录里，也不允许匿名按 id 直接下载。
            if self.is_opds and feature_modules.opds_anonymous_allowed(CONF):
                if self._is_sole_book(bid) or not _can_view_book(self, bid):
                    raise web.HTTPError(404, reason=_("书籍不存在"))
                return
            self.login_by_download_sign()
        if not self.current_user and not BookAccessService.guest_download_allowed(self, bid):
            if self.is_opds:
                return self.send_error_of_not_invited()
            else:
                return self.redirect("/login")

        if self.current_user and not BookAccessService.share_download_granted(self, bid):
            if self.current_user.can_save():
                if not self.current_user.is_active():
                    raise web.HTTPError(403, reason=_("无权操作，请先登录注册邮箱激活账号。"))
            else:
                raise web.HTTPError(403, reason=_("无权操作"))

    def _is_sole_book(self, bid):
        if not bid:
            return False
        row = self.sqlite_session.query(Item).filter(Item.book_id == bid, Item.sole == 1).first()
        return row is not None

    def requested_book_id(self):
        try:
            return int(self.path_args[0].split("/")[-1].split(".")[0])
        except (IndexError, ValueError):
            return None

    def login_by_download_sign(self):
        sign = self.get_argument("dl", "")
        if not sign or not self.path_args:
            return
        try:
            bid, fmt = self.path_args[0].split("/")[-1].split(".")
            uid = self.parse_download_sign(sign, bid, fmt)
        except ValueError:
            uid = None
        user = self.sqlite_session.get(Reader, uid) if uid else None
        if not user:
            raise web.HTTPError(403, reason=_("下载链接已失效，请刷新页面后重试"))
        self.current_user = user

    DOWNLOAD_CACHE_TTL = 60
    DOWNLOAD_CACHE_MAX = 512
    _download_cache = {}

    def _charge_download(self, bid, fmt):
        """同一用户同一本书同一格式在窗口期内的多次请求（分段、续传、重试）只扣一次配额；HEAD 与分享链接不扣。"""
        variant = bool(getattr(self, "_is_variant_download", False))
        try:
            book_id = int(bid)
        except (TypeError, ValueError):
            book_id = self.requested_book_id()
        if self.request.method == "HEAD" or BookAccessService.share_download_granted(self, book_id):
            return
        if not self.current_user:
            if variant:
                return
            result = GuestDownloadQuotaService.charge(self.request.remote_ip, bid)
            if not result.allowed:
                raise web.HTTPError(429, reason=_("访客今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota))
            return
        protocol = Reading.PROTOCOL_OPDS if self.is_opds else Reading.PROTOCOL_WEB
        result = DownloadQuotaService.charge(
            self.current_user,
            bid,
            "epub-variant" if variant else fmt,
            protocol,
            consume_quota=not variant,
        )
        if not result.allowed:
            raise web.HTTPError(429, reason=_("今日下载次数已达上限(%d/%d)，请明天再试") % (result.used, result.quota))

    def parse_url_path(self, url_path: str) -> str:
        filename = url_path.split("/")[-1]
        bid, sep, fmt = filename.rpartition(".")
        if not sep or not bid or not fmt or not re.fullmatch(r"[0-9]+", bid):
            raise web.HTTPError(404, reason=_("书籍不存在"))
        fmt = fmt.lower()
        # 私藏（sole）书籍对他人的 id 猜测同样不可见：须在格式存在性检查与缓存命中前校验
        if not _can_access_book(self, bid, "download"):
            raise web.HTTPError(404, reason=_("书籍不存在"))
        if not _book_id_exists(self, bid):
            raise web.HTTPError(404, reason=_("书籍不存在"))
        if CONF.get(constants.ALLOW_READ_RANGE_SETTING, False):
            try:
                readable_book = self.get_book(bid, raise_exception=False)
            except Exception:
                readable_book = None
            if not readable_book or not _is_book_readable(self, readable_book):
                raise web.HTTPError(404, reason=_("书籍不存在"))
        try:
            variant = self.get_argument("variant", "")
        except (TypeError, AttributeError):
            variant = ""
        uid = self.current_user.id if self.current_user else 0
        now = time.time()
        if variant:
            if variant != "current" or fmt != "epub":
                raise web.HTTPError(404, reason=_("派生文件不存在或已过期"))
            from webserver.services import audit
            from webserver.services.epub_variant_service import VariantStore

            store = VariantStore()
            state = store.read_state(int(bid))
            path = store.output_path(int(bid))
            if state.get("status") != "succeeded" or not path.is_file():
                raise web.HTTPError(404, reason=_("派生文件不存在或已过期"))
            self._is_variant_download = True
            self._charge_download(bid, "epub-variant")
            book = self.get_book(bid, raise_exception=False)
            title = str((book or {}).get("title") or "book")[:128]
            lang = str(self.get_argument("lang", "zh") or "zh").lower()
            if lang.startswith(("zh-tw", "zh-hk", "zh-hant")):
                suffix = "批註版"
            elif lang.startswith("zh"):
                suffix = "批注版"
            else:
                suffix = "Annotated Edition"
            fname = urllib.parse.quote_plus(f"{title}-{suffix}") + ".epub"
            att = f"attachment; filename=\"{bid}-variant.epub\"; filename*=UTF-8''{fname}"
            self.set_header("Content-Disposition", att.encode("UTF-8"))
            self.set_header("Content-Type", "application/epub+zip")
            self.set_header("Cache-Control", "no-store")
            audit.log_event(
                "variant.download",
                operator_id=getattr(self.current_user, "id", 0) or 0,
                book_id=int(bid),
                ip=self.request.remote_ip,
                variant_id=state.get("variantId"),
            )
            logging.info("[EPUB_VARIANT] download book_id=%s variant=%s reader=%s", bid, state.get("variantId"), getattr(self.current_user, "id", 0))
            return str(path)
        logging.debug("download %s bid=%s, fmt=%s", filename, bid, fmt)
        key = (uid, bid, fmt, self.is_opds)
        ttl = 600 if perf.lite_on("LITE_DOWNLOAD_PATH_CACHE") else self.DOWNLOAD_CACHE_TTL
        hit = BookDownload._download_cache.get(key)
        if hit and hit[0] > now and os.path.exists(hit[1]):
            BookDownload._download_cache[key] = (now + ttl, hit[1], hit[2])
            self._charge_download(bid, fmt)
            self.set_header("Content-Disposition", hit[2].encode("UTF-8"))
            self.set_header("Content-Type", "application/octet-stream")
            return hit[1]
        book = self.get_book(bid, raise_exception=False)
        if not book or "fmt_%s" % fmt not in book:
            raise web.HTTPError(404, reason=_("%s格式无法下载" % fmt))

        path = book["fmt_%s" % fmt]
        if os.path.isfile(path):
            self._charge_download(bid, fmt)

        book["fmt"] = fmt
        book["title"] = urllib.parse.quote_plus(book["title"][:128])
        fname = "%(title)s.%(fmt)s" % book
        att = "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (fname, fname)
        if self.is_opds:
            att = 'attachment; filename="%(id)d.%(fmt)s"' % book

        cache = BookDownload._download_cache
        if len(cache) >= self.DOWNLOAD_CACHE_MAX:
            cache.clear()
        cache[key] = (now + ttl, path, att)
        self.set_header("Content-Disposition", att.encode("UTF-8"))
        self.set_header("Content-Type", "application/octet-stream")
        return path

    async def get(self, path, include_body=True):
        if accel.enabled(self):
            file_path = self.parse_url_path(path)
            uri = accel.uri_for(accel.LIBRARY_PREFIX, self.calibre_db_cache.backend.library_path, file_path)
            if uri and os.path.isfile(file_path):
                self.set_header("X-Accel-Redirect", uri)
                return
        return await super().get(path, include_body)

    @classmethod
    def get_absolute_path(cls, root: str, path: str) -> str:
        return path

    def compute_etag(self) -> Optional[str]:
        return None


class BookNav(ListHandler):
    @js
    async def get(self):
        hidden_ids = self._invisible_private_book_ids()
        if getattr(hidden_ids, "HIDE_ALL", False):
            tagmap = {}
        elif hidden_ids:
            sql = """SELECT tags.name, count(distinct book) as count
            FROM tags left join books_tags_link on tags.id = books_tags_link.tag
            WHERE books_tags_link.book NOT IN (SELECT value FROM json_each(?))
            GROUP BY tags.id ORDER BY count DESC"""
            rows = await self.run_calibre_sql(
                sql, (json.dumps(sorted(int(x) for x in hidden_ids)),)
            )
            tagmap = self.filter_tags_by_read_range(dict((r[0], r[1]) for r in rows))
        else:
            tagmap = await self.all_tags_with_count_async()
        navs = []
        done = set()
        for line in CONF['BOOK_NAV'].split("\n"):
            line = utils.super_strip(line)
            p = line.split("=")
            if len(p) != 2:
                continue
            h1, tags = p
            tags = [v.strip() for v in tags.split("/")]
            done.update(tags)
            tag_items = [{"name": v, "count": tagmap.get(v, 0)} for v in tags if tagmap.get(v, 0) > 0]
            if tag_items:
                navs.append({"legend": h1, "tags": tag_items})

        tag_items = [{"name": tag, "count": cnt} for tag, cnt in tagmap.items() if tag not in done]
        navs.append({"legend": _("其它"), "tags": tag_items})

        return {"err": "ok", "navs": navs}


class RecentBook(ListHandler):
    @throttle(write=True)
    async def get(self):
        title = _("新书推荐")
        ids = await self.books_by_id_async()
        return await self.render_book_list([], ids=ids, title=title, sort_fields="id")


class SearchBook(ListHandler):
    CALIBRE_KEYS = ("title:", "authors:", "comments:", "publisher:", "isbn:", "series:", "tags:", "author:", "py:", "title_sort:")
    CALIBRE_KEY_DESCRIPTION = (_("书名:"), _("作者:"), _("简介:"), _("出版社:"), _("ISBN:"), _("丛书:"), _("标签:"), _("作者:"), _("书名:"), _("书名:"))
    # Calibre 内置的搜索字段；自定义列以 # 开头，另行识别
    CALIBRE_SEARCH_TERMS = {
        "all", "author", "authors", "author_sort", "comments", "cover", "date", "format", "formats", "id", "identifiers", "isbn", "languages", "language", "marked", "ondevice",
        "pubdate", "published", "publisher", "rating", "series", "series_index", "series_sort", "size", "tag", "tags", "template", "timestamp", "title", "title_sort", "uuid", "vl", "py",
    }
    CALIBRE_EXPR_RE = re.compile(r"(?:^|[\s(])(#?[A-Za-z_][A-Za-z0-9_]*):", re.UNICODE)
    CUSTOM_EXACT_RE = re.compile(r"^#([A-Za-z_][A-Za-z0-9_]*):=(?!=)(.*)$", re.UNICODE)
    COMPOUND_EXPR_RE = re.compile(r"#?[A-Za-z_][A-Za-z0-9_]*:|\b(?:AND|OR|NOT)\b", re.IGNORECASE)
    ISBN_RE = re.compile(r"^(?:97[89])?\d{9}[\dXx]$")
    # 组合条件搜索的参数 -> (Calibre 字段, 描述)
    FIELD_ARGS = (
        ("author", "authors", _("作者:")),
        ("publisher", "publisher", _("出版社:")),
        ("series", "series", _("丛书:")),
        ("tag", "tags", _("标签:")),
    )

    @classmethod
    def _is_calibre_expr(cls, text):
        for m in cls.CALIBRE_EXPR_RE.finditer(text):
            key = m.group(1)
            if key.startswith("#") or key.lower() in cls.CALIBRE_SEARCH_TERMS:
                return True
        return False

    @classmethod
    def _normalize_custom_exact(cls, query):
        """为单个自定义列精确匹配表达式中未加引号的值补引号，避免空格/& 被 Calibre 拆成多个条件。"""
        if not query or '"' in query:
            return query
        match = cls.CUSTOM_EXACT_RE.match(query.strip())
        if not match:
            return query
        value = match.group(2).strip()
        needs_quoting = bool(re.search(r"[\s&]", value))
        if not needs_quoting or cls.COMPOUND_EXPR_RE.search(value):
            return query
        return f"#{match.group(1)}:={cls._quote(value)}"

    @staticmethod
    def _quote(value):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    @staticmethod
    def _variants(value):
        # 原文 + 简繁体转换结果，去重保序
        values = [value]
        for profile in ["s2t", "t2s"]:
            converted = utils.get_opencc(profile).convert(value)
            if converted not in values:
                values.append(converted)
        return values

    def _field_clause(self, field, value, exact=False):
        prefix = "=" if exact else ""
        return "(" + " OR ".join(f"{field}:{self._quote(prefix + v)}" for v in self._variants(value)) + ")"

    def _isbn_clause(self, isbn):
        isbn = re.sub(r"[\s-]", "", isbn)
        return f"(isbn:{self._quote(isbn)} OR identifiers:{self._quote('=isbn:' + isbn)})"

    def _build_structured_query(self, name, book_title, exact):
        """组合条件搜索：name/title/author/isbn/publisher/series/tag 之间为 AND 关系。

        未提供任何字段参数时返回 None，走原有的关键字搜索逻辑。
        """
        isbn = self.get_argument("isbn", "").strip()
        fields = [(field, self.get_argument(arg, "").strip(), desc) for arg, field, desc in self.FIELD_ARGS]
        fields = [f for f in fields if f[1]]
        if not isbn and not fields:
            return None, None

        clauses, descs = [], []
        if name:
            if self._is_calibre_expr(name):
                clauses.append("( " + self._normalize_custom_exact(name) + " )")
            else:
                clauses.append("(" + " OR ".join(self._quote(v) for v in self._variants(self._clear(name))) + ")")
            descs.append(name)
        if book_title:
            clauses.append(self._field_clause("title", book_title, exact=True))
            descs.append(_("书名:") + book_title)
        for field, value, desc in fields:
            clauses.append(self._field_clause(field, value, exact))
            descs.append(desc + value)
        if isbn:
            clauses.append(self._isbn_clause(isbn))
            descs.append(_("ISBN:") + isbn)
        return " AND ".join(clauses), " ".join(descs)

    def _clear(self, text):
        # 去除字串中的括号及其内容，以免影响查询
        if not text:
            return text
        text = re.sub(r"\([^)]{0,500}\)|（[^）]{0,500}）", " ", text)
        text = text.replace("(", " ").replace(")", " ")
        return text.strip()

    def _add_books(self, result_ids, ids, seen):
        if not result_ids:
            return
        for bid in result_ids:
            if bid not in seen:
                ids.append(bid)
                seen.add(bid)

    FAST_SEARCH_FIELDS = ("title", "authors", "tags", "series")

    def _fast_clause(self, values, title_search):
        if title_search:
            return " OR ".join(f"title:={v}" for v in values)
        return " OR ".join("(" + " OR ".join(f"{field}:{self._quote(v)}" for field in self.FAST_SEARCH_FIELDS) + ")" for v in values)

    async def _fast_search(self, name, title_search):
        ids = await self.cached_search_async(self._fast_clause([name], title_search))
        if ids:
            return ids
        variants = [c for c in (utils.get_opencc(profile).convert(name) for profile in ("s2t", "t2s")) if c != name]
        if not variants:
            return []
        return await self.cached_search_async(self._fast_clause(variants, title_search))

    async def _search_by_segmentation(self, name, ids, seen):
        jieba = _load_jieba() if 2 < len(name) < 10 else None
        if jieba is None:
            return None

        start = time.time()
        or_query = None

        try:
            # 对name进行分词
            words = jieba.cut(name)
            # 过滤分词结果：排除等于name本身的词和长度为1的词，并去重
            filtered_words = list({w for w in words if w != name and len(w) > 1})

            if filtered_words and len(filtered_words) > 1:
                logging.info(f"Word segmentation for '{name}': {filtered_words}")
                # 1. 先查所有分词都包含的书（AND查询）
                try:
                    and_query = " AND ".join([f'title:"{word}"' for word in filtered_words])
                    and_ids = await self.cached_search_async(and_query)
                    if and_ids:
                        self._add_books(and_ids, ids, seen)
                        logging.info(f"Found {len(and_ids)} books for AND of segmented words: {filtered_words}")
                except Exception as e:
                    logging.error("Search book by AND segmented words failed: %s" % e)

                # OR查询放到后面与其他查询合并
                or_query = " OR ".join([f'title:"{word}"' for word in filtered_words])
        except Exception as e:
            logging.error(f"Word segmentation failed for '{name}': %s" % e)
        logging.info(f"[TRACE]Word segmentation search took {time.time() - start:.2f} seconds.")
        return or_query

    @throttle(per_user=True, write=True)
    async def get(self):
        name = self.get_argument("name", "").strip()
        book_title = self.get_argument("title", "").strip()  # 传入此参数代表只按名称搜索
        exclude_id = int(self.get_argument("exclude", "0").strip())
        seg = int(self.get_argument("seg", "0").strip())  # 是否进行分词查询
        order_by = self.get_argument("order", "").strip()
        exact = self.get_argument("exact", "0").strip() in ("1", "true")

        structured_query, structured_desc = self._build_structured_query(name, book_title, exact)
        if structured_query:
            return await self._render_search(structured_query, _("搜索") + structured_desc, exclude_id, order_by)

        if not name and not book_title:
            return self.write({"err": "params.invalid", "msg": _("请输入搜索关键字")})

        title_search = len(book_title) > 0
        if title_search:
            name = book_title
        calibre_query = False
        title_name = name
        name = self._normalize_custom_exact(name)
        for idx, key in enumerate(self.CALIBRE_KEYS):
            if name.startswith(key):
                calibre_query = True
                title_search = False
                title_name = name.replace(key, self.CALIBRE_KEY_DESCRIPTION[idx], 1)
                name = name.replace("py:", "title_sort:")
                break

        if not calibre_query and not title_search:
            if self.ISBN_RE.match(re.sub(r"[\s-]", "", name)):
                # 纯 ISBN 关键字：直接按 ISBN 精确查找
                return await self._render_search(self._isbn_clause(name), _("搜索") + _("ISBN:") + name, exclude_id, order_by)
            if self._is_calibre_expr(name):
                # 任意 Calibre 条件表达式，如 authors:=余华 AND rating:>=4、#category:="小说"
                calibre_query = True

        title = _("搜索") + title_name
        ids = []
        seen = set()
        seg_or_query = None

        if not calibre_query:
            book_title = self._clear(book_title)
            name = self._clear(name)

        fast = perf.lite_on("LITE_SEARCH_FAST") and not calibre_query
        if fast and seg == 1:
            return await self._render_book_ids([], title, exclude_id, order_by)

        # 只有当 seg=1 时才进行分词搜索
        if seg == 1 and title_search and not calibre_query:
            # 分词搜索：当name长度在2-10之间且jieba可用时
            seg_or_query = await self._search_by_segmentation(name, ids, seen)

        if fast:
            self._add_books(await self._fast_search(name, title_search), ids, seen)
            return await self._render_book_ids(ids, title, exclude_id, order_by)

        # 简繁体转换搜索（合并为一次查询）
        start = time.time()

        if calibre_query:
            converted_names = ["( " + name + " )"]
        else:
            converted_names = [name]
        for profile in ['s2t', 't2s']:
            converted_name = utils.get_opencc(profile).convert(name)
            if converted_name != name:
                if calibre_query:
                    converted_names.append("( " + converted_name + " )")
                else:
                    converted_names.append(converted_name)
        if converted_names:
            try:
                if seg == 1:
                    query = seg_or_query
                else:
                    if title_search:
                        # 对于精确标题搜索，构建OR查询
                        query = " OR ".join([f'title:={cn}' for cn in converted_names])
                    else:
                        # 主要是comments字段的搜索比较耗时
                        query = " OR ".join(converted_names)
                    if seg_or_query:
                        query = f"({query}) OR ({seg_or_query})"
                logging.info(f"Searching books with query: {query}")
                ids2 = None
                if query:
                    ids2 = await self.cached_search_async(query)
                if ids2:
                    self._add_books(ids2, ids, seen)
            except Exception as e:
                logging.error("Search book failed: %s" % e)
                logging.error(traceback.format_exc())
        logging.info(f"[TRACE] search took {time.time() - start:.2f} seconds, found:{len(ids)}")
        return await self._render_book_ids(ids, title, exclude_id, order_by)

    async def _render_search(self, query, title, exclude_id, order_by):
        logging.info(f"Searching books with query: {query}")
        ids = []
        try:
            ids = await self.cached_search_async(query)
        except Exception as e:
            logging.error("Search book failed: %s" % e)
            logging.error(traceback.format_exc())
        return await self._render_book_ids(ids, title, exclude_id, order_by)

    async def _render_book_ids(self, ids, title, exclude_id, order_by):
        if exclude_id > 0 and exclude_id in ids:
            ids.remove(exclude_id)

        # 按当前访问者统一可见性口径过滤隐藏私藏书（含 collector_id 为空、token 身份、管理员）
        hidden_ids = self._invisible_private_book_ids()
        if getattr(hidden_ids, "HIDE_ALL", False):
            ids = []
        elif hidden_ids:
            ids = [book_id for book_id in ids if book_id not in hidden_ids]
        return await self.render_book_list([], ids=ids, title=title, sort_fields=order_by)


class HotBook(ListHandler):
    def get(self):
        title = _("热度榜单")
        db_items = self.sqlite_session.query(Item).filter(Item.count_visit > 1).order_by(Item.count_visit.desc())
        start = self.get_argument_start()
        delta = 60
        items = db_items.limit(delta).offset(start).all()
        ids = [item.book_id for item in items]
        return self.render_book_list([], ids=ids, title=title)


# 通ISBN添加实体图书
class BookAddByISBN(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_PHYSICAL

    @js
    @auth
    async def post(self):
        if not self.current_user.can_upload():
            return {"err": "permission", "msg": _("无权操作")}
        data = tornado.escape.json_decode(self.request.body)
        isbn = data.get("isbn", "").strip()
        if not isbn:
            return {"err": "params.invalid", "msg": _("请输入ISBN号")}

        # 使用基类方法查找已存在的ISBN实体书
        existing_books = self.find_phy_books_by_isbn(isbn)

        # 如果已存在该ISBN的图书，更新相关计数
        if existing_books:
            book_id = None
            for candidate_id in existing_books:
                # 仅对当前用户可见且有编辑权限的实体书更新计数；他人/隐藏书按不存在处理，
                # 避免通过错误信息或计数暴露私藏书的存在与信息。
                if _can_access_book(self, candidate_id, "any") and _can_edit_book(self, candidate_id):
                    book_id = candidate_id
                    break
            if book_id is None:
                return {"err": "book.notfound", "msg": _("未找到该ISBN号对应的图书")}
            # 检查当前用户是否已经有该图书的Item记录
            existing_item = self.sqlite_session.query(Item).filter(
                Item.book_id == book_id
            ).first()

            book_count = 1
            if existing_item:
                book_count = (existing_item.book_count or 0) + 1
                existing_item.book_count = book_count
                self.sqlite_session.add(existing_item)
                self.sqlite_session.commit()
            else:
                item = Item()
                item.book_id = book_id
                item.collector_id = _viewer_user_id(self)
                item.book_type = BOOK_TYPE_PHYSICAL
                item.book_count = book_count
                self.sqlite_session.add(item)
                self.sqlite_session.commit()

            # 更新calibre custom data
            try:
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_BOOK_TYPE, {book_id: BOOK_TYPE_PHYSICAL})
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_PHY_COUNT, {book_id: book_count})
            except Exception as e:
                logging.error(f"Failed to set custom fields for book ID {book_id}: {e}")

            return {"err": "ok", "msg": _("实体书数量已更新，当前数量：%d") % book_count, "book_id": book_id}

        logging.info("Adding new book by ISBN: %s" % isbn)
        try:
            # 通过 BookSearch 查询ISBN的图书信息（依次尝试豆瓣、新华书店兜底）。
            # 每个信息源超时 10s，同步等待会冻住 ioloop，下放线程池执行
            book_data = await utils.run_in_threadpool(BookSearch.find_physical_book_by_isbn, isbn)
            if not book_data:
                return {"err": "book.notfound", "msg": _("未找到该ISBN号对应的图书")}

            # 通过上面返回的book metadata, 添加图书到calibre中（不需要文件，仅metadata）
            if getattr(book_data, "comments", None):
                book_data.comments = sanitize_book_comments(book_data.comments)
            book_data.title_sort = utils.get_title_sort(book_data.title)
            book_id = self.calibre_db.create_book_entry(book_data)
            if book_id is None:
                return {"err": "book.duplicate", "msg": _("该图书已存在或创建失败")}

            try:
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_BOOK_TYPE, {book_id: BOOK_TYPE_PHYSICAL})
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_PHY_COUNT, {book_id: 1})
                BaseHandler._physical_books_count_cache_time = 0
            except Exception as e:
                logging.error(f"Failed to set custom fields for book ID {book_id}: {e}")

            # 创建Item记录
            item = Item()
            item.book_id = book_id
            item.collector_id = _viewer_user_id(self)
            item.book_type = BOOK_TYPE_PHYSICAL
            item.book_count = 1
            self.sqlite_session.add(item)
            self.sqlite_session.commit()
            return {"err": "ok", "msg": _("图书添加成功"), "book_id": book_id}
        except Exception as e:
            logging.error("Failed to add book by ISBN: %s", e)
            return {"err": "internal", "msg": _("查询ISBN失败，请在系统设置中配置互联网信息源中插件地址。如http://douban-rs-api:80/。")}


# 直接录入书名/作者/ISBN添加实体图书（ISBN、作者可选），添加后强制刮削
class BookAddManual(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_PHYSICAL

    @js
    @auth
    def post(self):
        if not self.current_user.can_upload():
            return {"err": "permission", "msg": _("无权操作")}
        data = tornado.escape.json_decode(self.request.body)
        title = (data.get("title") or "").strip()
        author = (data.get("author") or "").strip()
        isbn = re.sub(r"[-\s]", "", (data.get("isbn") or "")).upper()
        if not title:
            return {"err": "params.invalid", "msg": _("请输入书名")}
        if len(title) > 100 or len(author) > 64:
            return {"err": "params.invalid", "msg": _("书名或作者过长")}
        if re.search(r"['\"\x00-\x1f\x7f]", title + author):
            return {"err": "params.invalid", "msg": _("书名或作者包含非法字符")}
        authors = [a.strip() for a in re.split(r"[,，]", author) if a.strip()]
        if isbn and not re.match(r"^([0-9]{9}[0-9X]|[0-9]{13})$", isbn):
            return {"err": "params.invalid", "msg": _("无效的ISBN号")}

        if isbn and self.find_phy_books_by_isbn(isbn):
            return {"err": "book.duplicate", "msg": _("该ISBN对应的图书已存在")}

        try:
            from calibre.ebooks.metadata.book.base import Metadata
            from calibre.utils.date import now as nowf

            mi = Metadata(title, authors if authors else [_("佚名")])
            if isbn:
                mi.isbn = isbn
            mi.title_sort = utils.get_title_sort(title)
            mi.timestamp = nowf()

            book_id = self.calibre_db.create_book_entry(mi)
            if book_id is None:
                return {"err": "book.duplicate", "msg": _("该图书已存在或创建失败")}

            try:
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_BOOK_TYPE, {book_id: BOOK_TYPE_PHYSICAL})
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_PHY_COUNT, {book_id: 1})
                BaseHandler._physical_books_count_cache_time = 0
            except Exception as e:
                logging.error(f"Failed to set custom fields for book ID {book_id}: {e}")

            item = Item()
            item.book_id = book_id
            item.collector_id = _viewer_user_id(self)
            item.book_type = BOOK_TYPE_PHYSICAL
            item.book_count = 1
            self.sqlite_session.add(item)
            self.sqlite_session.commit()

            # 直接录入的信息很少，添加后强制刮削补全。
            # auto_fill 是同步调用（网络刮削约数秒），这里改走异步服务，不阻塞请求
            AutoFillService().auto_fill_all([book_id], force=True, qpm=600)
            return {"err": "ok", "msg": _("图书添加成功"), "book_id": book_id}
        except Exception as e:
            logging.error("Failed to add book manually: %s", e)
            logging.error(traceback.format_exc())
            return {"err": "internal", "msg": _("添加图书失败")}


class BookUpload(BaseHandler):
    @classmethod
    def convert(cls, s):
        try:
            return s.group(0).encode("latin1").decode("utf8")
        except Exception:
            return s.group(0)

    def _prepare_new_book(self, mi, fpaths, fmt):
        dynamic_cover = False
        mi.title_sort = utils.get_title_sort(mi.title)
        detected_language = utils.detect_title_language(mi.title)
        if detected_language:
            mi.languages = detected_language
        if not mi.languages:
            mi.languages = CONF.get("DEFAULT_LANGUAGE", constants.DEFAULT_LANGUAGE_CODE)

        stage = PerfMonitor.instance().stage
        cover_fmt, cover_data = mi.cover_data
        if (cover_fmt is None or cover_data is None) and fmt.lower() == "epub":
            epub_fpath = next((p for p in fpaths if p.lower().endswith(".epub")), None)
            if epub_fpath:
                with stage("upload.cover_extract"):
                    cover_buf = EpubHelper.extract_cover(epub_fpath)
                if cover_buf:
                    mi.cover_data = ("jpeg", cover_buf.read())
                    logging.info("_add_new_book: 从 epub 文件提取封面成功: %s", epub_fpath)
                else:
                    logging.warning("_add_new_book: 从 epub 文件提取封面失败: %s", epub_fpath)

        if CONF.get("USE_DYNAMIC_COVER", False):
            fmt, cover_data = mi.cover_data
            if fmt is None or cover_data is None:
                author = mi.authors[0] if mi.authors else _("佚名")
                with stage("upload.dynamic_cover"):
                    data = ImageGenerator.generate_cover(mi.title, author)
                if data:
                    mi.cover_data = ("jpeg", data)
                    dynamic_cover = True
        return dynamic_cover

    def _import_to_calibre(self, mi, fpaths, dynamic_cover):
        with PerfMonitor.instance().stage("upload.import_book"):
            book_id = self.calibre_db.import_book(mi, fpaths)
        if book_id is not None and dynamic_cover:
            try:
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_DYNAMIC_COVER, {book_id: 1})
            except Exception as e:
                logging.error(f"Failed to set dynamic cover field for book ID {book_id}: {e}")
        return book_id

    def _after_import(self, mi, book_id):
        stage = PerfMonitor.instance().stage
        self.increase_history_count("upload_history")
        with stage("upload.item_commit"):
            item = Item()
            item.book_id = book_id
            item.collector_id = _viewer_user_id(self)
            self.sqlite_session.add(item)
            self.sqlite_session.commit()
        if perf.lite_on("LITE_SKIP_AFTER_UPLOAD"):
            return book_id
        if CONF.get(AUTO_FILL_META, False):
            AutoFillService().auto_fill_async(book_id)
        # 目录提取会顺带给含 TXT 的书预热阅读索引，所以不再单独调 _prepare_txt_content
        # —— 否则同一本新书会被两个线程各整本扫一遍。
        CatalogExtractService().extract_one_async(book_id)

        if CONF.get("SEND_MAIL_FOR_NEW_BOOKS", False) and mi.title:
            try:
                emails = []
                readers = self.sqlite_session.query(Reader).filter(Reader.active.is_(1)).all()
                for r in readers:
                    if not r.email or not r.active:
                        continue
                    if r.extra and r.extra.get("allow_sending_mail", True) is True:
                        emails.append(r.email)
                if emails:
                    site_url = self.site_url
                    if not site_url:
                        referer = self.request.headers.get("Referer", "")
                        parsed = urllib.parse.urlsplit(referer)
                        if parsed.scheme and parsed.netloc:
                            site_url = f"{parsed.scheme}://{parsed.netloc}"
                    MailService().send_new_book_notification(emails, [mi.title], site_url=site_url)
                else:
                    logging.info("No active readers with email found for new book notification.")
            except Exception as e:
                logging.error("Failed to trigger new book notification: %s", e)

        return book_id

    def _prepare_txt_content(self, book_id, force=False):
        """为含 TXT 格式的书籍预生成章节索引（走预热队列，不阻塞本次请求）。

        force=True 用于 TXT 文件刚被替换的场景：旧索引的 start/end 是旧文件的
        字节偏移，阅读器按它 seek 会读到别的段落，必须重算。
        """
        try:
            formats = set(self.calibre_db_cache.formats(book_id, verify_formats=False) or [])
            if "TXT" not in formats:
                return
            txt_path = self.calibre_db.format_abspath(book_id, "TXT", index_is_id=True)
            if txt_path:
                ExtractService().preheat_txt_content(book_id, txt_path, force=force)
        except Exception as e:
            logging.warning("Failed to prepare txt content for book %s: %s", book_id, e)

    def _add_new_book(self, mi, fpaths, fmt):
        dynamic_cover = self._prepare_new_book(mi, fpaths, fmt)
        book_id = self._import_to_calibre(mi, fpaths, dynamic_cover)
        return self._after_import(mi, book_id)

    async def _add_new_book_async(self, mi, fpaths, fmt):
        dynamic_cover = await utils.run_in_threadpool(self._prepare_new_book, mi, fpaths, fmt)
        book_id = await self.run_calibre_async(self._import_to_calibre, mi, fpaths, dynamic_cover)
        return self._after_import(mi, book_id)

    def get_upload_file(self):
        # for unittest mock
        if "ebook" not in self.request.files:
            return None, None
        p = self.request.files["ebook"][0]
        return (p["filename"], p["body"])

    async def _add_format_to_existing_book(self, book_id, update_metadata=True, force=False):
        """向已存在的书籍添加新格式文件"""
        book = await self.get_book_async(book_id, raise_exception=False)
        if not book:
            return {"err": "book.not_found", "msg": _("书籍不存在")}

        if not self.current_user or not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限")}

        name, data = self.get_upload_file()
        if name is None:
            return {"err": "params.filename", "msg": _("文件不存在或未选择文件")}

        name = re.sub(r"[\x80-\xFF]+", BookUpload.convert, name)
        name = self._sanitize_uploaded_filename(name)
        if not name:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        logging.info(f"Adding format to book {book_id}, file name = {repr(name)}")

        fmt = os.path.splitext(name)[1]
        fmt = fmt[1:] if fmt else None
        if not fmt:
            return {"err": "params.filename", "msg": _("文件名不合法, 没有扩展名")}
        fmt = fmt.lower()

        if fmt not in ACCEPTED_BOOK_FORMATS:
            return {"err": "params.format.unsupported", "msg": _("不支持的书籍格式: %s" % fmt)}

        if f"fmt_{fmt}" in book and not force:
            return {
                "err": "format.already_exists",
                "msg": _("书籍已存在 %s 格式") % fmt.upper(),
                "book_id": book_id
            }

        try:
            fpath = self._safe_upload_path(name)
        except ValueError:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        try:
            await utils.run_in_threadpool(self._save_and_validate, fpath, data, fmt)
        except InvalidBookFileError as e:
            self._remove_staged_file(fpath)
            return {"err": "book.invalid", "msg": _("文件校验失败：%s") % e}
        except OSError as e:
            logging.error(f"Failed to save uploaded file for book {book_id}: {e}")
            self._remove_staged_file(fpath)
            return {"err": "internal", "msg": _("保存上传文件失败, 请检查文件名是否过长或者书库所在路径空间不足!")}

        logging.info(f"Save format file to [{fpath}]")
        try:
            await self.run_calibre_async(self.calibre_db.add_format, book_id, fmt.upper(), fpath, index_is_id=True, replace=force)
            logging.info(f"Successfully added {fmt.upper()} format to book {book_id}")

            if fmt == "txt":
                # 换掉的 TXT 是另一份文件，旧索引的字节偏移全部失效，强制重算
                self._prepare_txt_content(book_id, force=True)

            try:
                if update_metadata and fmt in utils.meta_writable_formats():
                    self.save_book_meta(book_id, fmt=fmt)
                    logging.info(f"Metadata written to new format {fmt.upper()} for book {book_id}")
            except Exception as e:
                logging.warning(f"Failed to write metadata to new format: {e}")

            self.add_msg("success", _("格式添加成功！"))
            return {"err": "ok", "book_id": book_id, "msg": _("成功添加 %s 格式") % fmt.upper()}
        except Exception as e:
            logging.error(f"Failed to add format to book {book_id}: {e}")
            return {"err": "internal", "msg": _("添加格式失败: %s") % str(e)}
        finally:
            self._remove_staged_file(fpath)

    @staticmethod
    def _save_and_validate(fpath, data, fmt):
        stage = PerfMonitor.instance().stage
        with stage("upload.save_file"), open(fpath, "wb") as f:
            f.write(data)
        with stage("upload.validate"):
            validate_book_file(fpath, fmt)

    _upload_slots = None

    @classmethod
    def _upload_slot(cls):
        if cls._upload_slots is None:
            cls._upload_slots = asyncio.Semaphore(max(1, int(CONF.get("UPLOAD_CONCURRENCY", 1))))
        return cls._upload_slots

    @js
    async def post(self):
        if not BookAccessService.guest_upload_allowed():
            if self.is_guest():
                return {"err": "permission", "msg": _("无权操作，请先登录")}
            if not self.current_user.can_upload():
                return {"err": "permission", "msg": _("无权操作")}

        target_book_id = self.get_argument("bid", None)
        update_metadata = self.get_argument("update_meta", 1)
        if target_book_id:
            force = str(self.get_argument("force", "0")).lower() in ("1", "true")
            return await self._add_format_to_existing_book(int(target_book_id), update_metadata == 1, force)

        name, data = self.get_upload_file()
        if name is None:
            return {"err": "params.filename", "msg": _("文件不存在或未选择文件")}

        name = re.sub(r"[\x80-\xFF]+", BookUpload.convert, name)
        name = self._sanitize_uploaded_filename(name)
        if not name:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        logging.info("upload book name = " + repr(name))
        fmt = os.path.splitext(name)[1]
        fmt = fmt[1:] if fmt else None
        if not fmt:
            return {"err": "params.filename", "msg": _("文件名不合法, 没有扩展名")}
        fmt = fmt.lower()
        if fmt not in ACCEPTED_BOOK_FORMATS:
            return {"err": "params.format.unsupported", "msg": _("不支持的书籍格式: %s" % fmt)}

        async with self._upload_slot():
            return await self._import_uploaded_book(name, data, fmt)

    async def _import_uploaded_book(self, name, data, fmt):
        fpath = None
        try:
            err, fpath, mi, translators = await utils.run_in_threadpool(self._receive_new_book, name, data, fmt)
            if err:
                return err
            if CONF.get("UPLOAD_IGNORE_TITLE_CHECKING", False):
                kind, payload = "new", True
            else:
                if hasattr(self, "current_user") and hasattr(self, "sqlite_session"):
                    editable_ids = _editable_merge_book_ids(self)
                else:
                    editable_ids = _UNSET
                kind, payload = await self.run_calibre_async(self._resolve_same_title, mi, fmt, editable_ids)
            if kind == "samebook":
                return payload
            if kind == "existing":
                book_id = payload
                await self.run_calibre_async(self.calibre_db.add_format, book_id, fmt.upper(), fpath, True)
            else:
                book_id = await self._add_new_book_async(mi, [fpath], fmt)
                if payload and translators:
                    await self.run_calibre_async(self.calibre_db_cache.set_field, CALIBRE_COLUMN_TRANSLATORS, {book_id: ",".join(translators)})
            self.add_msg("success", _("导入书籍成功！"))
            return {"err": "ok", "book_id": book_id}
        finally:
            self._remove_staged_file(fpath)

    @staticmethod
    def _remove_staged_file(fpath):
        keep = CONF.get("KEEP_UPLOAD_SOURCE_FILE", False) and not perf.lite_on("LITE_NO_SOURCE_COPY")
        if fpath and not keep and os.path.exists(fpath):
            try:
                os.remove(fpath)
            except Exception as e:
                logging.warning("Failed to remove uploaded source file %s: %s", fpath, e)

    def _receive_new_book(self, name, data, fmt):
        stage = PerfMonitor.instance().stage
        try:
            fpath = self._safe_upload_path(name)
        except ValueError:
            return {"err": "params.filename", "msg": _("文件名不合法")}, None, None, []

        logging.info("save upload file into [%s], fmt:%s", fpath, fmt)
        try:
            with stage("upload.save_file"), open(fpath, "wb") as f:
                f.write(data)
        except Exception as e:
            logging.error("Failed to save uploaded file: %s", e)
            return {"err": "internal", "msg": _("保存上传文件失败, 请检查文件名是否过长或者书库所在路径空间不足!")}, fpath, None, []

        try:
            with stage("upload.validate"):
                validate_book_file(fpath, fmt)
        except InvalidBookFileError as e:
            return {"err": "book.invalid", "msg": _("文件校验失败：%s") % e}, fpath, None, []
        with stage("upload.read_meta"):
            mi = read_book_metadata(fpath, fmt, name)
        failed = False
        translators = []
        if mi.title and mi.title == CALIBRE_ERROR_FLAG:
            if fmt == "pdf":
                mi.title = utils.remove_zlibrary_suffix(name.replace("." + fmt, ""))
            else:
                logging.error("Failed to get metadata for %s, reason:%s", fpath, mi.comments)
                failed = True
        mi.title = utils.super_strip(mi.title)
        if mi.authors:
            authors, translators = guess_authors(mi.authors)
        else:
            authors = guess_authors([utils.super_strip(mi.author_sort)])
        mi.tags = guess_tags(mi.tags)
        mi.authors = authors

        if failed:
            return {"err": "book.invalid", "msg": _("此书籍文件无法识别, 或者受DRM保护无法导入")}, fpath, None, []

        name = name[:-len(fmt) - 1]
        if fmt == "txt":
            mi.title = utils.remove_zlibrary_suffix(name)
            title, author = utils.guess_title_author_from_filename(mi.title)
            mi.title = title if title else mi.title
            mi.authors = [author] if author else [_("佚名")]
        elif fmt == "pdf":
            if CONF["PDF_TILE_WITH_FILE_NAME"]:
                mi.title = utils.remove_zlibrary_suffix(name)
            else:
                title = mi.title.strip() if mi.title else ""
                if not title or title.find(_("下载工具")) >= 0 or title == "SSReader Print.":
                    mi.title = utils.remove_zlibrary_suffix(name)
                else:
                    mi.title = utils.remove_zlibrary_suffix(title)
            if mi.authors is None or len(mi.authors) == 0 or mi.authors[0].lower() == "unknown":
                mi.authors = [_("佚名")]

        logging.info("upload mi.title = " + repr(mi.title))
        if mi.cover_data and mi.cover_data[1] and mi.cover_data[1][:4] == b"RIFF":
            mi.cover_data = ("jpeg", ImageHelper.convert_to_jpeg(mi.cover_data[1]))
        return None, fpath, mi, translators

    def _resolve_same_title(self, mi, fmt, editable_ids=_UNSET):
        with PerfMonitor.instance().stage("upload.same_title"):
            books = self.calibre_db.books_with_same_title(mi)
        # 仅当前用户可编辑（can_edit + 管理员/所有者）的同名候选可被合并，
        # 他人私有/无权书籍一律忽略（走新建书籍），samebook 不回显他人 book_id。
        books = _filter_merge_books(self, books, editable_ids)
        if books and fmt in SCANNED_DOCUMENT_FORMATS and len(books) > 1:
            logging.info("upload: %d same-title candidates for scanned document, import as new book", len(books))
            books = []
        if not books:
            return "new", True
        book_id = None
        for id in books:
            b = self.calibre_db.get_metadata(id, index_is_id=True, get_user_categories=False)
            logging.info(f"book id:{id}, book_type:{b.get(CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_EBOOK)}")
            logging.info(f"  existed formats: {b.formats}")
            if b.get(CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_EBOOK) == BOOK_TYPE_PHYSICAL:
                continue
            if b.get("authors", "") != mi.authors:
                continue
            if fmt.upper() in b.formats:
                return "samebook", {
                    "err": "samebook",
                    "msg": _("同名书籍《%s》已存在这一图书格式 %s") % (mi.title, fmt),
                    "book_id": b.get("id")
                }
            if book_id is None:
                book_id = b.get("id")
        logging.info("import [%s] with format %s", repr(mi.title), fmt)
        if book_id is None:
            return "new", False
        return "existing", book_id


class BookUploadChunk(BaseHandler):
    """Handler for chunked file upload"""

    def _add_new_book(self, mi, fpaths):
        dynamic_cover = False
        mi.title_sort = utils.get_title_sort(mi.title)
        detected_language = utils.detect_title_language(mi.title)
        if detected_language:
            mi.languages = detected_language
        if not mi.languages:
            mi.languages = CONF.get("DEFAULT_LANGUAGE", constants.DEFAULT_LANGUAGE_CODE)

        if CONF.get("USE_DYNAMIC_COVER", False):
            fmt, cover_data = mi.cover_data
            # 与 BookUpload._add_new_book 对齐：封面缺失即生成兜底封面
            if fmt is None or cover_data is None:
                author = mi.authors[0] if mi.authors else _("佚名")
                data = ImageGenerator.generate_cover(mi.title, author)
                if data:
                    mi.cover_data = ("jpeg", data)
                    dynamic_cover = True
        # cover_data 恒为二元组（无封面时是 (None, None)，真值），必须判 [1] 非空
        if mi.cover_data and mi.cover_data[1] and mi.cover_data[1][:4] == b"RIFF":
            mi.cover_data = ("jpeg", ImageHelper.convert_to_jpeg(mi.cover_data[1]))
        book_id = self.calibre_db.import_book(mi, fpaths)
        if book_id is not None and dynamic_cover:
            try:
                self.calibre_db_cache.set_field(CALIBRE_COLUMN_DYNAMIC_COVER, {book_id: 1})
            except Exception as e:
                logging.error(f"Failed to set dynamic cover field for book ID {book_id}: {e}")
        self.increase_history_count("upload_history")
        item = Item()
        item.book_id = book_id
        item.collector_id = _viewer_user_id(self)
        self.sqlite_session.add(item)
        self.sqlite_session.commit()
        if CONF.get(AUTO_FILL_META, False):
            AutoFillService().auto_fill_async(book_id)

        if CONF.get("SEND_MAIL_FOR_NEW_BOOKS", False) and mi.title:
            try:
                emails = []
                readers = self.sqlite_session.query(Reader).filter(Reader.active.is_(1)).all()
                for r in readers:
                    if not r.email:
                        continue
                    if r.extra and r.extra.get("allow_sending_mail", True) is True:
                        emails.append(r.email)
                if emails:
                    site_url = self.site_url
                    if not site_url:
                        referer = self.request.headers.get("Referer", "")
                        parsed = urllib.parse.urlsplit(referer)
                        if parsed.scheme and parsed.netloc:
                            site_url = f"{parsed.scheme}://{parsed.netloc}"
                    MailService().send_new_book_notification(emails, [mi.title], site_url=site_url)
                else:
                    logging.info("No active readers with email found for new book notification.")
            except Exception as e:
                logging.error("Failed to trigger new book notification: %s", e)
        return book_id

    @staticmethod
    def get_chunk_size():
        """Get the configured chunk upload threshold size in bytes"""
        size_str = CONF.get("CHUNK_UPLOAD_SIZE", "0MB").lower().strip()
        if size_str == "0" or size_str == "0mb" or size_str == "0kb":
            return 0

        if size_str.endswith("mb"):
            return int(size_str[:-2]) * 1024 * 1024
        elif size_str.endswith("kb"):
            return int(size_str[:-2]) * 1024
        else:
            return int(size_str)

    @js
    def post(self):
        """Handle chunked upload POST requests"""
        if not BookAccessService.guest_upload_allowed():
            if self.is_guest():
                return {"err": "permission", "msg": _("无权操作，请先登录")}
            if not self.current_user.can_upload():
                return {"err": "permission", "msg": _("无权操作")}

        # Get parameters from form data
        filename = self.get_argument("filename", "")
        chunk_index = int(self.get_argument("chunk_index", 0))
        total_chunks = int(self.get_argument("total_chunks", 1))
        file_hash = self.get_argument("file_hash", "")

        if not filename:
            return {"err": "params.filename", "msg": _("文件名不能为空")}
        filename = re.sub(r"[\x80-\xFF]+", BookUpload.convert, filename)
        filename = self._sanitize_uploaded_filename(filename)
        if not filename:
            return {"err": "params.filename", "msg": _("文件名不合法")}
        logging.info("upload book name = " + repr(filename))
        fmt = os.path.splitext(filename)[1]
        fmt = fmt[1:] if fmt else None
        if not fmt:
            return {"err": "params.filename", "msg": _("文件名不合法，没有包含扩展名")}
        fmt = fmt.lower()
        if fmt not in ACCEPTED_BOOK_FORMATS:
            return {"err": "params.format.unsupported", "msg": _("不支持的书籍格式: %s" % fmt)}

        if not file_hash:
            return {"err": "params.hash", "msg": _("文件hash不能为空")}
        if not re.fullmatch(r"[a-fA-F0-9]{8,128}", file_hash):
            return {"err": "params.hash", "msg": _("文件hash不合法")}

        # Get the chunk data
        if "chunk" not in self.request.files:
            return {"err": "params.chunk", "msg": _("未找到文件块数据")}

        chunk_file = self.request.files["chunk"][0]
        chunk_data = chunk_file["body"]

        # Create temporary directory for chunks
        temp_dir = os.path.join(CONF["upload_path"], "temp_chunks", file_hash)
        os.makedirs(temp_dir, exist_ok=True)

        # Save current chunk
        chunk_path = os.path.join(temp_dir, f"chunk_{chunk_index}")
        with open(chunk_path, "wb") as f:
            f.write(chunk_data)

        # Check if all chunks are received
        received_chunks = []
        for i in range(total_chunks):
            chunk_file_path = os.path.join(temp_dir, f"chunk_{i}")
            if os.path.exists(chunk_file_path):
                received_chunks.append(i)

        if len(received_chunks) == total_chunks:
            # All chunks received, merge them
            return self._merge_chunks_and_import(filename, file_hash, total_chunks, temp_dir)
        else:
            # Still waiting for more chunks
            return {
                "err": "ok",
                "msg": _("分块上传成功"),
                "received_chunks": len(received_chunks),
                "total_chunks": total_chunks
            }

    def _merge_chunks_and_import(self, filename, file_hash, total_chunks, temp_dir):
        """Merge all chunks and import the book"""
        final_path = None
        try:
            # Clean filename
            filename = re.sub(r"[\x80-\xFF]+", BookUpload.convert, filename)
            filename = self._sanitize_uploaded_filename(filename)
            if not filename:
                return {"err": "params.filename", "msg": _("文件名不合法")}
            fmt = os.path.splitext(filename)[1]
            fmt = fmt[1:] if fmt else None
            if not fmt:
                return {"err": "params.filename", "msg": _("文件名不合法")}
            fmt = fmt.lower()

            # Merge chunks into final file
            try:
                final_path = self._safe_upload_path(filename)
            except ValueError:
                return {"err": "params.filename", "msg": _("文件名不合法")}
            with open(final_path, "wb") as outfile:
                for i in range(total_chunks):
                    chunk_path = os.path.join(temp_dir, f"chunk_{i}")
                    with open(chunk_path, "rb") as chunk_file:
                        outfile.write(chunk_file.read())

            # Clean up temporary chunks
            import shutil
            shutil.rmtree(temp_dir)

            logging.info("Merged chunked upload file into [%s]", final_path)

            # Read ebook metadata (same logic as BookUpload)
            failed = False
            _translators = []
            _authors = []
            try:
                validate_book_file(final_path, fmt)
            except InvalidBookFileError as e:
                return {"err": "book.invalid", "msg": _("文件校验失败：%s") % e}
            mi = read_book_metadata(final_path, fmt, filename)
            if mi.title and mi.title == CALIBRE_ERROR_FLAG:
                if fmt == "pdf":
                    mi.title = utils.remove_zlibrary_suffix(filename.replace("." + fmt, ""))
                else:
                    logger.error("Failed to get metadata for %s, reason:%s", final_path, mi.comments)
                    failed = True
            mi.title = utils.super_strip(mi.title)
            if mi.authors:
                _authors, _translators = guess_authors(mi.authors)
            else:
                _authors, _translators = guess_authors([utils.super_strip(mi.author_sort)])
            mi.authors = _authors
            if failed:
                return {"err": "book.invalid", "msg": _("此书籍文件无法识别, 或者受DRM保护无法导入")}

            # Handle special formats like txt and pdf
            if fmt in ["txt", "pdf"]:
                mi.title = utils.remove_zlibrary_suffix(filename.replace("." + fmt, ""))
                mi.authors = [_("佚名")]

            logging.info("chunked upload mi.title = " + repr(mi.title))

            # Check for existing books（只允许并入当前用户可编辑的同名候选）
            books = _filter_merge_books(self, self.calibre_db.books_with_same_title(mi))
            if books and fmt in SCANNED_DOCUMENT_FORMATS and len(books) > 1:
                # 扫描版作者多来自文件名、不可信：多个同名候选一律按新书入库，避免误并
                logging.info("chunked upload: %d same-title candidates for scanned document, import as new book", len(books))
                books = []
            if books:
                book_id = None
                for id in books:
                    b = self.calibre_db.get_metadata(id, index_is_id=True)
                    # 如果是实体书，则跳过
                    if b.get(CALIBRE_COLUMN_BOOK_TYPE, BOOK_TYPE_EBOOK) == BOOK_TYPE_PHYSICAL:
                        continue
                    if b.get("authors", "") != mi.authors:
                        # 与 BookUpload.post 对齐：作者不匹配的候选不可作为并入目标，
                        # 否则扫描版（作者多来自文件名、不可信）会误并入同名不同作者的书
                        continue
                    if fmt.upper() in b.formats:
                        return {
                            "err": "samebook",
                            "msg": _("同名书籍《%s》已存在这一图书格式 %s") % (mi.title, fmt),
                            "book_id": b.get("id")
                        }
                    if book_id is None:
                        book_id = b.get("id")
                logging.info("import [%s] from %s with format %s", repr(mi.title), final_path, fmt)
                if book_id is None:
                    # New EBOOK
                    book_id = self._add_new_book(mi, [final_path])
                else:
                    self.calibre_db.add_format(book_id, fmt.upper(), final_path, True)
            else:
                book_id = self._add_new_book(mi, [final_path])
                if _translators:
                    translators = ",".join(_translators)
                    self.calibre_db_cache.set_field(CALIBRE_COLUMN_TRANSLATORS, {book_id: translators})

            self.add_msg("success", _("导入书籍成功！"))
            return {"err": "ok", "book_id": book_id}

        except Exception as e:
            logging.error("Error in chunked upload: %s", str(e))
            # Clean up on error
            if os.path.exists(temp_dir):
                import shutil
                shutil.rmtree(temp_dir)
            return {"err": "upload_error", "msg": _("文件上传处理失败：%s") % str(e)}
        finally:
            # 上传的源文件已被 calibre 复制进书库，除非配置要求保留，否则清理暂存文件
            # (无论导入成功、失败还是发现同名书籍，都要清理，避免残留)
            if final_path and not CONF.get("KEEP_UPLOAD_SOURCE_FILE", False) and os.path.exists(final_path):
                try:
                    os.remove(final_path)
                except Exception as e:
                    logging.warning("Failed to remove uploaded source file %s: %s", final_path, e)


class BookUploadBatch(BaseHandler):
    """多文件/整个目录批量上传：暂存到 scan_upload_path 下的独立批次目录，交给 ScanService 扫描导入。
       逐文件结果通过 BookUploadBatchStatus 按 import_id 轮询 ScanFile 表获得。"""

    # import_id -> user_id(guest 为 0)，仅用于校验状态查询/取消请求的发起者身份；
    # 进程重启后清空是预期行为(内存态，不持久化)。
    _batch_owners: dict = {}
    _batch_owners_order: list = []
    _MAX_TRACKED_BATCHES = 500

    @classmethod
    def _remember_owner(cls, import_id, user_id):
        cls._batch_owners[import_id] = user_id or 0
        cls._batch_owners_order.append(import_id)
        while len(cls._batch_owners_order) > cls._MAX_TRACKED_BATCHES:
            old_id = cls._batch_owners_order.pop(0)
            cls._batch_owners.pop(old_id, None)

    @classmethod
    def is_owner(cls, import_id, user_id, is_admin_user):
        if is_admin_user:
            return True
        return cls._batch_owners.get(import_id, object()) == (user_id or 0)

    @staticmethod
    def _sanitize_relative_path(rel_path):
        """去掉 . / .. / 空段，防止目录穿越；返回用 / 分隔的安全相对路径"""
        parts = [p for p in rel_path.split("/") if p not in ("", ".", "..")]
        return "/".join(parts)

    @js
    def post(self):
        if not BookAccessService.guest_upload_allowed():
            if self.is_guest():
                return {"err": "permission", "msg": _("无权操作，请先登录")}
            if not self.current_user.can_upload():
                return {"err": "permission", "msg": _("无权操作")}

        if ScanService.is_importing():
            return {"err": "importing", "msg": _("有其它扫描任务正在运行，请稍后再试")}
        if ScanService.is_bulk_deleting():
            return {"err": "importing", "msg": _("已有批量删除任务正在运行，请稍后再试")}

        files = self.request.files.get("ebooks", [])
        if not files:
            return {"err": "params.filename", "msg": _("文件不存在或未选择文件")}

        # 目录上传时，前端为每个文件带上一份相对路径(webkitRelativePath)，与 files 顺序一一对应
        rel_paths = self.get_arguments("relative_paths")

        scan_upload_path = os.path.realpath(CONF.get("scan_upload_path", ""))
        if not scan_upload_path or not os.path.isdir(scan_upload_path):
            return {"err": "server.error", "msg": _("服务器扫描导入目录未配置")}

        import_id = int(time.time() * 1000)

        # 判断是否为"目录上传"(relative_paths 带有目录层级)。目录上传时直接把用户选择的
        # 顶层目录名落地为 scan_upload_path 下的一级目录(重名则加后缀)，以保留
        # IMPORT_CATEGORY_WITH_FOLDER 按一级目录识别分类的语义；多文件(无目录结构)上传
        # 则退化为一个独立的 "_upload_<uid>_<id>" 暂存目录，不参与分类识别。
        norm_rel_paths = [(p or "").replace("\\", "/") for p in rel_paths]
        top_folder = None
        if norm_rel_paths and any("/" in p for p in norm_rel_paths):
            first_seg = self._sanitize_relative_path(next(p for p in norm_rel_paths if "/" in p)).split("/", 1)[0]
            top_folder = first_seg or None

        scan_upload_root = scan_upload_path.rstrip(os.sep) + os.sep

        if top_folder:
            candidate, suffix = top_folder, 1
            while True:
                batch_dir = os.path.realpath(os.path.join(scan_upload_path, candidate))
                # realpath 归一后做前缀校验：用户提供的目录名不得把暂存目录带出扫描导入目录
                if not batch_dir.startswith(scan_upload_root):
                    return {"err": "server.error", "msg": _("非法的暂存路径")}
                if not os.path.exists(batch_dir):
                    break
                candidate = f"{top_folder}_{import_id}_{suffix}"
                suffix += 1
        else:
            batch_dir = os.path.realpath(os.path.join(scan_upload_path, f"_upload_{_viewer_user_id(self) or 0}_{import_id}"))

        if not batch_dir.startswith(scan_upload_root):
            return {"err": "server.error", "msg": _("非法的暂存路径")}

        saved = 0
        try:
            os.makedirs(batch_dir, exist_ok=True)
            for idx, fileinfo in enumerate(files):
                filename = fileinfo["filename"]
                filename = re.sub(r"[\x80-\xFF]+", BookUpload.convert, filename)
                rel_path = norm_rel_paths[idx] if idx < len(norm_rel_paths) else ""
                rel_path = rel_path if rel_path else filename
                rel_path = self._sanitize_relative_path(rel_path)
                if not rel_path:
                    continue
                if top_folder:
                    prefix = top_folder + "/"
                    rel_path = rel_path[len(prefix):] if rel_path.startswith(prefix) else rel_path
                    if not rel_path:
                        continue
                fmt = rel_path.rsplit(".", 1)[-1].lower() if "." in rel_path else ""
                if fmt not in SCAN_EXT:
                    continue
                target_path = os.path.realpath(os.path.join(batch_dir, rel_path))
                if not target_path.startswith(batch_dir + os.sep):
                    continue
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                with open(target_path, "wb") as f:
                    f.write(fileinfo["body"])
                saved += 1
        except Exception as e:
            logging.error("[BATCH UPLOAD] Failed to stage files: %s", e)
            shutil.rmtree(batch_dir, ignore_errors=True)
            return {"err": "internal", "msg": _("保存上传文件失败, 请检查文件名是否过长或者书库所在路径空间不足!")}

        if saved == 0:
            shutil.rmtree(batch_dir, ignore_errors=True)
            return {"err": "params.format.unsupported", "msg": _("未找到支持的书籍格式文件")}

        self._remember_owner(import_id, _viewer_user_id(self))
        is_admin_user = _handler_is_admin(self)
        editable_ids = _editable_merge_book_ids(self)
        ScanService().do_import(
            batch_dir,
            _viewer_user_id(self),
            ImportOptions(
                import_id=import_id,
                cleanup_dir=batch_dir,
                editable_book_ids=None if editable_ids is None else frozenset(editable_ids),
                allow_replace=is_admin_user,
                require_author_match=True,
            ),
        )
        return {"err": "ok", "msg": _("已开始导入"), "import_id": import_id, "file_count": saved}


class BookUploadBatchStatus(BaseHandler):
    @js
    def get(self):
        import_id = int(self.get_argument("import_id", 0))
        if not import_id:
            return {"err": "params.error", "msg": _("参数错误")}
        if not BookUploadBatch.is_owner(import_id, _viewer_user_id(self), _handler_is_admin(self)):
            return {"err": "permission", "msg": _("无权限查看该导入任务")}

        num = max(1, min(500, int(self.get_argument("num", 200))))
        rows = (
            self.sqlite_session.query(ScanFile)
            .filter(ScanFile.import_id == import_id)
            .order_by(ScanFile.id.asc())
            .limit(num)
            .all()
        )
        # 非管理员只回显自己可编辑书籍的 id（避免历史/异常导入结果回显他人书 id）
        is_admin_user = _handler_is_admin(self)
        candidate_ids = {s.book_id for s in rows if s.book_id}
        allowed_book_ids = None if is_admin_user else (
            _editable_merge_book_ids(self, candidate_ids) if candidate_ids else set()
        )
        items = []
        for s in rows:
            row_book_id = s.book_id
            if allowed_book_ids is not None and row_book_id and row_book_id not in allowed_book_ids:
                row_book_id = None
            items.append({
                "id": s.id,
                "path": s.path,
                "name": s.name,
                "title": s.title,
                "author": s.author,
                "status": s.status,
                "book_id": row_book_id,
            })
        running = ScanService.is_importing() and ScanService.importing_id() == import_id
        return {"err": "ok", "items": items, "importing": running}


class BookUploadBatchCancel(BaseHandler):
    @js
    @auth
    def post(self):
        req = tornado.escape.json_decode(self.request.body or b"{}")
        import_id = int(req.get("import_id", 0))
        if not ScanService.is_importing():
            return {"err": "not_importing", "msg": _("当前没有正在运行的任务")}
        if import_id and ScanService.importing_id() != import_id:
            return {"err": "not_importing", "msg": _("当前没有正在运行的任务")}
        if not ScanService.can_manage(_viewer_user_id(self), self.is_admin()):
            return {"err": "permission", "msg": _("无权限操作该导入任务")}
        ScanService.cancel()
        return {"err": "ok", "msg": _("正在取消任务, 请稍后查看状态")}


class BookRead(BaseHandler):
    READABLE_FORMATS = ("epub", "pdf", "mobi", "azw3", "azw", "txt", "djvu", "cbz", "fb2")

    async def get(self, bid):
        if not self.current_user and not BookAccessService.guest_read_allowed(self, bid):
            return self.redirect("/login")

        if self.current_user and not BookAccessService.share_read_granted(self, bid):
            if self.current_user.can_read():
                if not self.current_user.is_active():
                    raise web.HTTPError(403, reason=_("无权在线阅读，请先登录注册邮箱激活账号。"))
            else:
                raise web.HTTPError(403, reason=_("无权在线阅读"))

        if not _can_access_book(self, bid, "read"):
            raise web.HTTPError(404, reason=_("书籍已不存在"))
        book = await _get_book_async_unchecked(self, bid, fully=True, raise_exception=False)
        if not book:
            raise web.HTTPError(404, reason=_("书籍已不存在"))
        book_id = book["id"]

        # 若指定了格式且书籍存在该格式，优先按指定格式处理
        fmt_arg = self.get_argument("format", "").lower()
        fpath_arg = book.get("fmt_%s" % fmt_arg, None) if fmt_arg else None

        if self.current_user:
            # 网页阅读器心跳不带阅读进度（epub.js 阅读器目前不回传阅读位置），格式取显式指定的
            # format 参数，缺省时按优先级挑书籍里第一个存在的格式，分格式时长统计使用。
            stat_fmt = fmt_arg or next((f for f in self.READABLE_FORMATS if book.get("fmt_%s" % f)), None)
            ReadingStatsService.heartbeat(self.current_user.id, book_id, Reading.PROTOCOL_WEB, fmt=stat_fmt)

        book_reader = CONF.get("EPUB_VIEWER", constants.EPUB_VIEWER_MYREADADER)
        if book_reader != constants.EPUB_VIEWER_MYREADADER:
            book_reader = constants.EPUB_VIEWER_DEFAULT

        # 用户在设置中选择了 MyReader 作为阅读器时，epub/cbz/fb2 直接跳转到 MyReader
        # 的内嵌阅读入口；PDF 由独立的 PDF_READER 设置决定（见下方 PDF 分支），
        # 其余格式（mobi/azw3/txt 等）沿用下面既有的转换+内置阅读器逻辑，
        if book_reader == "MyReader":
            myreader_format = None
            if fmt_arg:
                if fmt_arg in ("epub", "cbz", "fb2") and fpath_arg:
                    myreader_format = fmt_arg
            elif book.get("fmt_epub"):
                myreader_format = "epub"
            elif book.get("fmt_pdf"):
                # PDF 是否走 MyReader 由 PDF_READER 决定；不是 MyReader 时不再
                # 继续匹配 cbz/fb2，交由下方 PDF 分支使用兼容阅读器
                if CONF.get("PDF_READER", "MyReader") == "MyReader":
                    myreader_format = "pdf"
            elif "fmt_cbz" in book:
                myreader_format = "cbz"
            elif "fmt_fb2" in book:
                myreader_format = "fb2"
            if myreader_format:
                return self.redirect(
                    "/readerx/open?bookId=%s&format=%s&title=%s&author=%s"
                    % (
                        book_id,
                        myreader_format,
                        urllib.parse.quote_plus(book.get("title") or ""),
                        urllib.parse.quote_plus((book.get("authors") or [""])[0]),
                    )
                )
            # Fallback to the original reading logic if MyReader is not used or the format is not supported
            book_reader = constants.EPUB_VIEWER_DEFAULT

        if fpath_arg:
            if fmt_arg == "txt":
                return self.redirect(f'/book/{book_id}/readtxt')

            if fmt_arg == "pdf":
                return self._redirect_pdf_reader(book)

            if fmt_arg == "djvu":
                return self._redirect_djvu_reader(book)

            if fmt_arg in ("epub", "mobi", "azw", "azw3"):
                if fmt_arg != 'epub':
                    service = ConverterService()
                    if not service.is_book_converting(book):
                        service.convert_and_save(_viewer_user_id(self), book, fpath_arg, "epub")

                epub_dir = "/get/extract/%s" % book["id"]
                return self.html_page("book/" + book_reader, {
                    "book": book,
                    "epub_dir": epub_dir,
                    "is_ready": (fmt_arg == 'epub')
                })

        # 优先阅读epub/azw3/mobi/txt格式
        for fmt in ["epub", "mobi", "azw", "azw3", "txt"]:
            fpath = book.get("fmt_%s" % fmt, None)
            if not fpath:
                continue

            if fmt == "txt":
                # TXT 有专用阅读器，不能走下面的 EPUB 转换；否则这个循环会先
                # 返回 EPUB 阅读器，令后面的 fmt_txt 兜底永远不可达。
                return self.redirect(f"/book/{book_id}/readtxt")

            if fmt != 'epub':
                service = ConverterService()
                if not service.is_book_converting(book):
                    logging.info(f"[READ]Convert book {bid} to epub format, {fpath}")
                    service.convert_and_save(_viewer_user_id(self), book, fpath, "epub")

            # epub_dir is for javascript
            epub_dir = "/get/extract/%s" % book["id"]
            return self.html_page("book/" + book_reader, {
                "book": book,
                "epub_dir": epub_dir,
                "is_ready": (fmt == 'epub')
            })

        if 'fmt_docx' in book and 'fmt_pdf' not in book:
            return self.redirect("/book/%s?read=pdf" % book_id)

        if "fmt_pdf" in book:
            return self._redirect_pdf_reader(book)

        if 'fmt_djvu' in book:
            return self._redirect_djvu_reader(book)

        if 'fmt_txt' in book:
            # TXT有专门的阅读器
            txt_reader_url = f'/book/{book_id}/readtxt'
            return self.redirect(txt_reader_url)

        raise web.HTTPError(404, reason=_("抱歉，在线阅读器暂不支持该格式的书籍，可以转为epub或者pdf后阅读"))

    def _redirect_pdf_reader(self, book):
        """跳转到 PDF 阅读器：PDF_READER 为 MyReader 时走内嵌阅读器，
        否则使用 PDF_VIEWER 指定的兼容阅读器（默认 pdf.js）。"""
        if CONF.get("PDF_READER", "MyReader") == "MyReader":
            return self.redirect(
                "/readerx/open?bookId=%s&format=pdf&title=%s&author=%s"
                % (
                    book["id"],
                    urllib.parse.quote_plus(book.get("title") or ""),
                    urllib.parse.quote_plus((book.get("authors") or [""])[0]),
                )
            )

        if self.current_user and not self.current_user.can_save():
            raise web.HTTPError(403, reason=_("无权在线阅读PDF类书籍"))

        pdf_url = urllib.parse.quote_plus(self.api_url + "/api/book/%(id)d.PDF" % book)
        pdf_reader_url = CONF["PDF_VIEWER"] % {"pdf_url": pdf_url}
        return self.redirect(pdf_reader_url)

    def _redirect_djvu_reader(self, book):
        """跳转到 DjVu.js 阅读器（与 PDF 一样直接读取原文件，需下载权限）"""
        if self.current_user and not self.current_user.can_save():
            raise web.HTTPError(403, reason=_("无权在线阅读"))

        djvu_url = urllib.parse.quote_plus(self.api_url + "/api/book/%(id)d.djvu" % book)
        name = urllib.parse.quote_plus(book.get("title") or "")
        return self.redirect(CONF["DJVU_VIEWER"] % {"djvu_url": djvu_url, "name": name})

    def _epub_conversion_source(self, book, fmt_arg=""):
        """返回需要转换为epub的源文件路径；如果无需转换（已就绪或该格式不需要转换）则返回None"""
        if fmt_arg and fmt_arg not in ("epub"):
            return None

        for fmt in ["epub", "txt", "mobi", "azw", "azw3"]:
            fpath = book.get("fmt_%s" % fmt, None)
            if not fpath:
                continue
            if fmt in ("epub"):
                return None
            return None if book.get("fmt_epub") else fpath
        return None

    @js
    async def post(self, bid):
        """检测目标阅读格式是否就绪，如未就绪则按需启动转换任务"""
        if not self.current_user and not BookAccessService.guest_read_allowed(self, bid):
            return {"err": "user.need_login", "msg": _("请先登录")}

        if self.current_user and not BookAccessService.share_read_granted(self, bid):
            if self.current_user.can_read():
                if not self.current_user.is_active():
                    return {"err": "user.no_permission", "msg": _("无权在线阅读，请先登录注册邮箱激活账号。")}
            else:
                return {"err": "user.no_permission", "msg": _("无权在线阅读")}

        if not _can_access_book(self, bid, "read"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        book = await _get_book_async_unchecked(self, bid, raise_exception=False)
        if not book or not _is_book_readable(self, book):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        data = {}
        if self.request.body:
            try:
                data = tornado.escape.json_decode(self.request.body)
            except (ValueError, json.JSONDecodeError):
                data = {}
        fmt_arg = str(data.get("format") or self.get_argument("format", "")).lower()

        if fmt_arg == "pdf" and book.get("fmt_docx") and not book.get("fmt_pdf"):
            service = ConverterService()
            if not service.is_book_converting(book):
                logging.info(f"[READ]Convert book {bid} to pdf format, {book['fmt_docx']}")
                service.convert_and_save(_viewer_user_id(self), book, book["fmt_docx"], "pdf")
            else:
                logging.info("[READ]One converting task is running.")
            return {"err": "ok", "msg": _("正在执行转换任务，请稍候..."), "data": {"status": "converting"}}

        fpath = self._epub_conversion_source(book, fmt_arg)
        if not fpath:
            # _epub_conversion_source 返回 None 有两种含义：已可直接阅读，或没有任何可读格式。
            # 仅含 UVZ 的书籍不允许进入阅读流程（DJVU 有 DjVu.js 阅读器，CBZ 仅 MyReader 可读）。
            readable = constants.SUPPORTED_EBOOK_FORMATS + ["djvu"]
            if CONF.get("EPUB_VIEWER", constants.EPUB_VIEWER_MYREADADER) == constants.EPUB_VIEWER_MYREADADER:
                readable.append("cbz")
            if not any(book.get("fmt_%s" % f) for f in readable):
                return {"err": "params.book.invalid", "msg": _("抱歉，在线阅读器暂不支持该格式的书籍，可以转为epub或者pdf后阅读")}
            return {"err": "ok", "msg": _("可以直接打开"), "data": {"status": "ready", "path": fpath}}

        service = ConverterService()
        if not service.is_book_converting(book):
            logging.info(f"[READ]Convert book {bid} to epub format, {fpath}")
            service.convert_and_save(_viewer_user_id(self), book, fpath, "epub")
        else:
            logging.info("[READ]One converting task is running.")

        return {"err": "ok", "msg": _("正在执行转换任务，请稍候..."), "data": {"status": "converting"}}


class BookFilePath(BaseHandler):
    # MyReader 嵌入阅读经 /api/mybooks/local-file 服务端到服务端取物理路径的格式白名单
    STREAMABLE_FORMATS = ("epub", "pdf", "fb2")

    @js
    async def get(self, bid):
        if not self.current_user and not BookAccessService.guest_read_allowed(self, bid):
            return {"err": "user.need_login", "msg": _("请先登录")}

        if self.current_user and not BookAccessService.share_read_granted(self, bid):
            if self.current_user.can_read():
                if not self.current_user.is_active():
                    return {"err": "user.no_permission", "msg": _("无权在线阅读，请先登录注册邮箱激活账号。")}
            else:
                return {"err": "user.no_permission", "msg": _("无权在线阅读")}

        if not _can_access_book(self, bid, "read"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        book = await _get_book_async_unchecked(self, bid, raise_exception=False)
        if not book or not _is_book_readable(self, book):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        fmt_arg = self.get_argument("format", "").lower()
        if fmt_arg not in self.STREAMABLE_FORMATS:
            return {"err": "params.format.invalid", "msg": _("格式参数无效")}

        fpath = book.get("fmt_%s" % fmt_arg)
        if not fpath:
            return {"err": "params.format.unavailable", "msg": _("该格式不存在")}
        return {"err": "ok", "data": {"path": fpath}}


class TxtRead(BaseHandler):
    @js
    def get(self, bid):
        if not _can_access_book(self, bid, "read"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        book = _get_book_unchecked(self, bid, raise_exception=False)
        if not book or not _is_book_readable(self, book):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        start = int(self.get_argument("start", "0"))
        end = int(self.get_argument("end", "-1"))
        fpath = book.get("fmt_txt", None)
        if not fpath:
            return {"err": "format error", "msg": _("非txt书籍")}
        if not self.current_user and not BookAccessService.guest_read_allowed(self, bid):
            return {"err": "user.need_login", "msg": _("请先登录")}
        if self.current_user and not BookAccessService.share_read_granted(self, bid):
            if self.current_user.can_read():
                if not self.current_user.is_active():
                    return {"err": "user.no_permission", "msg": _("无权在线阅读，请先登录注册邮箱激活账号。")}
            else:
                return {"err": "user.no_permission", "msg": _("无权在线阅读")}
        with open(fpath, mode='rb') as file:
            file.seek(start)
            if end == -1:
                content = file.read()
            else:
                # 读取从起始位置到结束位置的内容
                content = file.read(end - start)
        if not content:
            return {"err": "format error", "msg": _("空文件")}
        encode = get_content_encoding(content)
        # 返回保留换行的纯文本，由前端文本插值 + pre-wrap 渲染；不再拼 <br> HTML，
        # 避免 TXT 正文/章节标题被当作 HTML 执行。
        content = content.decode(encoding=encode, errors='ignore').replace("\r", "")
        return {"err": "ok", "content": content}


class BookTxtParser(BaseHandler):
    @js
    def get(self):
        bid = self.get_argument("id", "")
        test_ready = self.get_argument("test", "")
        if not _can_access_book(self, bid, "read"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        book = _get_book_unchecked(self, bid, raise_exception=False)
        if not book or not _is_book_readable(self, book):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        fpath = book.get("fmt_txt", None)
        if not fpath:
            return {"err": "format error", "msg": _("非text书籍")}
        if not self.current_user and not BookAccessService.guest_read_allowed(self, bid):
            return {"err": "user.need_login", "msg": _("请先登录")}
        if self.current_user and not BookAccessService.share_read_granted(self, bid):
            if self.current_user.can_read():
                if not self.current_user.is_active():
                    return {"err": "user.no_permission", "msg": _("无权在线阅读，请先登录注册邮箱激活账号。")}
            else:
                return {"err": "user.no_permission", "msg": _("无权在线阅读")}
        # 解压后的目录
        fdir = os.path.join(CONF["extract_path"], str(book["id"]))
        # txt 解析出的目录文件
        content_path = fdir + "/content.json"
        # 坏索引（旧版本非原子写入 / 进程被杀 / 磁盘满）会在 load_txt_content_index
        # 里被删掉并返回 None，于是这次读取退化成「没解析过」，由下面入队重建
        cached = load_txt_content_index(content_path)
        if cached:
            return {"err": "ok", "msg": _("parsed"), "data": {
                "content": cached["content"],
                "encoding": cached["encoding"],
                "name": book["title"]
            }}
        if test_ready != "0":
            return {"err": "ok", "msg": _("not parsed")}

        # 若未解析则计算预计等待时间，至少2分钟
        wait = min(120, os.path.getsize(fpath) / (1024 * 1024) * 15)
        ExtractService().parse_txt_content(book["id"], fpath)
        que_len = ExtractService().get_queue('parse_txt_content').qsize()
        return {
            "err": "ok",
            "msg": _("已加入队列"),
            "data": {
                "wait": wait,
                "name": book["title"],
                "path": content_path,
                "que": que_len,
            },
        }


class BookSuggestion(ListHandler):
    def _related_books(self, book_id):
        """Books from the recommendation engine with their reasons; None or [] falls back to the tag/author lookup."""
        service = self.settings.get("recommend")
        if service is None or not CONF.get("RECOMMEND_ENABLE", True):
            return None
        ctx = RecommendContext(reader_id=None, is_visible=self.is_features_visible)
        try:
            result = service.similar(book_id, ctx, SUGGESTION_COUNT + SUGGESTION_SPARE)
        except Exception:
            logging.exception("[recommend] related books for %s failed, fall back to legacy", book_id)
            return None
        if result is None:
            return None
        books = {b["id"]: b for b in self.load_books_by_ids(result.ids)}
        formatted = []
        for book_id in result.ids:
            if book_id not in books or len(formatted) >= SUGGESTION_COUNT:
                continue
            data = self.fmt(books[book_id])
            reason = result.reasons.get(book_id)
            if reason:
                data["reason"] = {"type": reason.type, "value": reason.value}
            formatted.append(data)
        return formatted

    def _tag_author_books(self, book):
        """Original lookup: one random tag, or the first author; also the fallback when the engine finds nothing."""
        tags = book.get("tags", [])
        similar_books, reason = [], None
        if tags:
            random_tag = random.choice(tags)
            similar_books = [b for b in self.get_item_books("tags", random_tag, max_count=SUGGESTION_COUNT + 1) if b["id"] != book["id"]]
            reason = {"type": "same_tag", "value": random_tag}

        if not similar_books:
            authors = book.get("authors", [])
            if authors and authors[0] not in ("佚名", "未知", "Unknown", "unknown"):
                similar_books = [b for b in self.get_item_books("authors", authors[0], max_count=SUGGESTION_COUNT + 1) if b["id"] != book["id"]]
                reason = {"type": "same_author", "value": authors[0]}
        result = []
        for b in similar_books[:SUGGESTION_COUNT]:
            data = self.fmt(b)
            if reason:
                data["reason"] = reason
            result.append(data)
        return result

    @js
    def get(self, id):
        book = self.get_book(id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        if not _can_access_book(self, id, "any"):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        if not feature_modules.module_enabled(feature_modules.MODULE_SHARED_READING):
            return {"err": "ok", "msg": _("推荐成功"), "books": []}
        if perf.lite_on("LITE_NO_RECOMMEND"):
            return {"err": "ok", "msg": _("推荐成功"), "books": []}
        books = self._related_books(book["id"]) or self._tag_author_books(book)
        return {"err": "ok", "msg": _("推荐成功"), "books": books}


class BookSendToDevice(BaseHandler):
    def _blocked_local_ip(self, device_url):
        if not device_url:
            return False
        if device_url.startswith("127."):
            return True
        if device_url.lower().startswith("http://127.") or device_url.lower().startswith("https://127."):
            return True
        return False

    @js
    def post(self, bid):
        """发送书籍到指定设备"""
        book_id = int(bid)
        book = self.get_book(book_id, raise_exception=False)
        if not book or not _is_book_readable(self, book) or not _can_access_book(self, book_id, "download"):
            return {"err": "book.not_found", "msg": _("书籍已不存在")}

        # 检查用户权限
        if not BookAccessService.guest_push_allowed():
            if not self.current_user:
                return {"err": "user.need_login", "msg": _("请先登录")}
            else:
                if not self.current_user.can_push():
                    return {"err": "permission", "msg": _("无权操作")}
                elif not self.current_user.is_active():
                    return {"err": "permission", "msg": _("无权操作，请先激活账号。")}

        # 解析请求参数
        try:
            data = tornado.escape.json_decode(self.request.body)
            device_type = data.get("device_type", "").lower()
            device_url = data.get("device_url", "")
            mailbox = data.get("mailbox", "")
            ftp_username = data.get("ftp_username", "")
            ftp_password = data.get("ftp_password", "")
            ftp_path = data.get("ftp_path", "")
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        # 支持的设备类型
        supported_types = ["duokan", "ireader", "hanwang", "boox", "dangdang", "kindle", "purelibro", "ftp", "koreader"]
        if device_type not in supported_types:
            return {"err": "device.unsupported", "msg": _("不支持的设备类型: %s") % device_type}

        # 各设备类型参数校验
        if device_type == "kindle":
            if not mailbox:
                return {"err": "params.missing", "msg": _("Kindle设备需要提供邮箱地址")}
        elif device_type == "ftp":
            if not device_url:
                return {"err": "params.missing", "msg": _("设备类型和设备地址不能为空")}
            if not ftp_path:
                return {"err": "params.missing", "msg": _("FTP路径不能为空")}
        else:
            if not device_type or not device_url:
                return {"err": "params.missing", "msg": _("设备类型和设备地址不能为空")}

        if device_type == "kindle":
            return self._send_to_kindle(book, book_id, mailbox)
        elif device_type == "ftp":
            if self._blocked_local_ip(device_url):
                return {"err": "params.invalid", "msg": _("不允许直接发送到本机")}
            return self._send_to_ftp(book, book_id, device_url, ftp_username, ftp_password, ftp_path)
        else:
            if self._blocked_local_ip(device_url):
                return {"err": "params.invalid", "msg": _("不允许直接发送到本机")}
            return self._send_to_other_device(book, book_id, device_type, device_url)

    def _send_to_kindle(self, book, book_id, mail_to):
        """通过邮件发送书籍到Kindle设备"""
        if self.current_user:
            ReadingStatsService.record_push(self.current_user.id, book_id, Reading.PROTOCOL_DEVICE)

        # epub、pdf、txt格式可以直接发送，不需要转换
        for fmt in ["epub", "pdf", "txt"]:
            fmt_key = "fmt_%s" % fmt
            if fmt_key in book:
                fpath = book[fmt_key]
                logging.info(f"[SEND_TO_KINDLE] 找到可直接发送的格式: {fmt}, 路径: {fpath}")
                MailService().send_book(_viewer_user_id(self), self.site_url, book, mail_to, fmt, fpath)
                self.add_msg(
                    "success",
                    _("服务器正在推送《%(title)s》到%(email)s") % {"title": book["title"], "email": mail_to},
                )
                return {"err": "ok", "msg": _("服务器后台正在推送。您可关闭此窗口，继续浏览其他书籍。")}

        # 如果没有可直接发送的格式，检查是否有azw3或mobi格式需要转换
        if "fmt_azw3" in book or "fmt_mobi" in book:
            fmt = "azw3" if "fmt_azw3" in book else "mobi"
            logging.info(f"[SEND_TO_KINDLE] 找到{fmt}格式，需要转换为epub后发送")
            ConverterService().convert_and_send(_viewer_user_id(self), self.site_url, book, mail_to)
            self.add_msg(
                "success",
                _("服务器正在推送《%(title)s》到%(email)s") % {"title": book["title"], "email": mail_to},
            )
            return {"err": "ok", "msg": _("服务器正在转换格式，稍后将自动推送。您可关闭此窗口，继续浏览其他书籍。")}

        # 没有Kindle支持的格式
        return {
            "err": "format.not_supported",
            "msg": _("书籍没有Kindle支持的格式!")
        }

    def _send_to_other_device(self, book, book_id, device_type, device_url):
        """通过WiFi上传发送书籍到其他设备"""

        # 查找合适的文件格式（优先级：epub > azw3 > pdf > txt）
        file_path = None
        file_format = None
        format_priority = ["epub", "azw3", "pdf", "txt"]
        for fmt in format_priority:
            fmt_key = "fmt_%s" % fmt
            if fmt_key in book:
                file_path = book[fmt_key]
                file_format = fmt
                break

        if not file_path:
            return {"err": "file.not_found", "msg": _("书籍没有支持的文件格式（epub/azw3/pdf/txt）")}

        # 检查文件是否存在
        if not os.path.exists(file_path):
            return {"err": "file.missing", "msg": _("书籍文件不存在: %s") % file_path}

        # 导入对应的上传器
        try:
            from webserver.plugins.sending.uploader import DuokanUploader, IReaderUploader, HanwangUploader
            from webserver.plugins.sending.uploader import BooxUploader, DangdangUploader, PureLibroUploader
            from webserver.plugins.sending.koreader_uploader import KoReaderUploader

            uploader_map = {
                "duokan": DuokanUploader,
                "ireader": IReaderUploader,
                "hanwang": HanwangUploader,
                "boox": BooxUploader,
                "dangdang": DangdangUploader,
                "purelibro": PureLibroUploader,
                "koreader": KoReaderUploader,
            }

            uploader_class = uploader_map.get(device_type)
            if not uploader_class:
                return {"err": "uploader.not_found", "msg": _("找不到对应的上传器: %s") % device_type}

            # 创建上传器实例
            book_name = book.get("title", "")
            if len(book_name) > 120:
                book_name = ""
            if not book_name:
                book_name = None
            else:
                book_name += os.path.splitext(file_path)[-1]
            uploader = uploader_class(file_path, file_name=book_name)

            # 构建设备上传URL
            if not device_url.startswith(('http://', 'https://')):
                device_url = 'http://' + device_url

            # 使用uploader的get_upload_url方法构建完整URL
            upload_url = uploader.get_upload_url(device_url)

            # 执行上传
            logging.info(f"[SEND_TO_DEVICE] 开始发送书籍 {book_id} ({file_format}) 到设备 {device_type}: {upload_url}")
            result = uploader.upload(device_url)

            if result.get('success'):
                logging.info(f"[SEND_TO_DEVICE] 发送成功: {book_id} -> {device_type}")
                return {"err": "ok", "msg": _("书籍发送成功")}
            else:
                error_type = result.get('error_type', 'unknown')
                error_msg = result.get('message', '发送失败')

                if error_type == 'connection':
                    return {"err": "connection.failed", "msg": _("无法连接到设备。请确认IP地址正确，且设备已开启WiFi上传功能")}
                elif error_type == 'timeout':
                    return {"err": "upload.timeout", "msg": _("上传超时。请检查网络连接和设备状态")}
                elif error_type == 'http':
                    status_code = result.get('status_code', 0)
                    return {"err": "upload.failed", "msg": _("上传失败 (HTTP %d)。请查看日志获取详细信息") % status_code}
                else:
                    return {"err": "upload.error", "msg": _("上传过程出错: %s。请查看日志获取详细信息") % error_msg}

        except ImportError as e:
            logging.error(f"[SEND_TO_DEVICE] 导入上传器失败: {e}")
            return {"err": "uploader.import_error", "msg": _("设备上传功能不可用")}
        except Exception as e:
            logging.error(f"[SEND_TO_DEVICE] 发送失败: {e}")
            return {"err": "upload.error", "msg": _("发送过程出错，请查看日志获取详细信息")}

    def _send_to_ftp(self, book, book_id, device_url, ftp_username, ftp_password, ftp_path):
        """通过FTP上传发送书籍。每次调用创建独立FTP连接，多个并发请求互不影响。"""
        # 查找合适的文件格式（优先级：epub > azw3 > pdf > txt）
        file_path = None
        file_format = None
        for fmt in ["epub", "azw3", "pdf", "txt"]:
            fmt_key = "fmt_%s" % fmt
            if fmt_key in book:
                file_path = book[fmt_key]
                file_format = fmt
                break

        if not file_path:
            return {"err": "file.not_found", "msg": _("书籍没有支持的文件格式（epub/azw3/pdf/txt）")}

        if not os.path.exists(file_path):
            return {"err": "file.missing", "msg": _("书籍文件不存在: %s") % file_path}

        try:
            from webserver.plugins.sending.uploader import FtpUploader

            # 优先使用 title_sort（已转为拼音，无中文兼容问题）
            book_name = book.get("sort", "") or book.get("title", "")
            if book_name:
                book_name = book_name.replace(" ", "_")
            if len(book_name) > 120:
                book_name = f"{book_id}"
            else:
                book_name = f"{book_id}_{book_name}"
            if book_name:
                book_name += os.path.splitext(file_path)[-1]
            else:
                book_name = None

            # 每次实例化都创建独立连接对象，并发请求之间无共享状态
            uploader = FtpUploader(
                file_path,
                file_name=book_name,
                username=ftp_username,
                password=ftp_password,
                path=ftp_path,
            )

            logging.info(
                "[SEND_TO_FTP] 开始发送书籍 %s (%s) 到 %s%s",
                book_id, file_format, device_url, ftp_path,
            )
            result = uploader.upload(device_url)

            if result.get("success"):
                logging.info("[SEND_TO_FTP] 发送成功: %s -> %s", book_id, device_url)
                return {"err": "ok", "msg": _("书籍发送成功")}

            error_type = result.get("error_type", "other")
            error_msg = result.get("message", "发送失败")
            logging.warning("[SEND_TO_FTP] 发送失败 book=%s error_type=%s msg=%s", book_id, error_type, error_msg)

            if error_type == "auth":
                return {"err": "ftp.auth_failed", "msg": _("FTP认证失败")}
            if error_type == "ftp_perm":
                return {"err": "ftp.path_not_found", "msg": _("FTP路径不存在: %s") % ftp_path}
            if error_type == "connection":
                return {"err": "connection.failed", "msg": _("FTP连接失败: %s") % device_url}
            if error_type == "timeout":
                return {"err": "upload.timeout", "msg": _("上传超时。请检查网络连接和设备状态")}
            return {"err": "ftp.upload_failed", "msg": _("FTP上传失败: %s") % error_msg}

        except ImportError as e:
            logging.error("[SEND_TO_FTP] 导入FTP上传器失败: %s", e)
            return {"err": "uploader.import_error", "msg": _("设备上传功能不可用")}
        except Exception as e:
            logging.error("[SEND_TO_FTP] 发送失败: %s", e)
            return {"err": "ftp.upload_failed", "msg": _("FTP上传失败: %s") % str(e)}


class BookSendToMail(BaseHandler):
    @js
    def post(self, bid):
        """发送书籍到指定邮箱"""
        book_id = int(bid)
        book = self.get_book(book_id, raise_exception=False)
        if not book or not _is_book_readable(self, book) or not _can_access_book(self, book_id, "download"):
            return {"err": "book.not_found", "msg": _("书籍已不存在")}

        if not BookAccessService.guest_push_allowed():
            if not self.current_user:
                return {"err": "user.need_login", "msg": _("请先登录")}
            else:
                if not self.current_user.can_push():
                    return {"err": "permission", "msg": _("无权限进行推送，请联系管理员检查权限")}
                elif not self.current_user.is_active():
                    return {"err": "permission", "msg": _("无权限进行操作，请先激活账号。")}

        # 解析请求参数
        try:
            data = tornado.escape.json_decode(self.request.body)
            mail_to = data.get("email", "").strip()
            requested_format = (data.get("format") or "").strip().lower()
        except:
            return {"err": "params.invalid", "msg": _("没有指定邮箱地址")}

        if not mail_to:
            return {"err": "params.missing", "msg": _("邮箱地址不能为空")}

        # 验证邮箱地址格式
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        if not re.match(email_pattern, mail_to):
            return {"err": "email.invalid", "msg": _("邮箱地址格式不正确")}

        # 按优先级查找可用格式: EPUB > AZW3 > PDF > MOBI > TXT
        format_priority = ["epub", "azw3", "pdf", "mobi", "txt"]
        file_path = None
        file_format = None

        if requested_format:
            # 书籍有多个格式时，客户端（发送到邮箱对话框）会让用户指定其中一个格式；
            # 仍然只允许邮件兼容的格式，避免绕过前端选项发送任意格式。
            if requested_format not in format_priority:
                return {"err": "format.not_found", "msg": _("书籍没有支持的文件格式（EPUB/AZW3/PDF/MOBI/TXT）")}
            fmt_key = "fmt_%s" % requested_format
            if fmt_key in book:
                file_path = book[fmt_key]
                file_format = requested_format
        else:
            for fmt in format_priority:
                fmt_key = "fmt_%s" % fmt
                if fmt_key in book:
                    file_path = book[fmt_key]
                    file_format = fmt
                    break

        if not file_path:
            return {"err": "format.not_found", "msg": _("书籍没有支持的文件格式（EPUB/AZW3/PDF/MOBI/TXT）")}

        # 检查文件是否存在
        if not os.path.exists(file_path):
            return {"err": "file.missing", "msg": _("书籍文件不存在")}

        file_size = os.path.getsize(file_path)
        max_attachment_mb = int(CONF.get("MAIL_MAX_ATTACHMENT_MB", 20) or 20)
        max_size = max_attachment_mb * 1024 * 1024
        if file_size > max_size:
            size_mb = file_size / (1024 * 1024)
            return {
                "err": "file.too_large",
                "msg": _("附件过大（%(size_mb).1fMB），邮件附件大小不能超过%(max_mb)dMB") % {
                    "max_mb": max_attachment_mb,
                    "size_mb": size_mb,
                }
            }

        # 记录推送历史和增加统计
        if self.current_user:
            ReadingStatsService.record_push(self.current_user.id, book_id, Reading.PROTOCOL_EMAIL)
        logging.info(f"[SEND_TO_MAIL] 发送书籍 {book_id} ({file_format}, {file_size} bytes) 到邮箱 {mail_to}")
        MailService().send_book(_viewer_user_id(self), self.site_url, book, mail_to, file_format, file_path)

        self.add_msg(
            "success",
            _("已开始推送《%(title)s》到%(email)s") % {"title": book["title"], "email": mail_to},
        )

        # 记住本次分享邮箱（Reader.extra 按用户区分；游客推送无 current_user
        # 不记忆）。send_book 挂 @AsyncService 入队即返回，故语义是"入队即
        # 记"——SMTP 结果在后台线程产生，失败邮箱同样留痕，重发即覆盖。
        # best-effort：推送已入队，记忆写失败不应让用户误判发送失败而重发
        # （参照 base.py 登录处 user.save() 的 try/except 先例）
        if self.current_user:
            try:
                extra = self.current_user.extra or {}
                extra["last_share_email"] = mail_to
                self.current_user.extra = extra
                self.sqlite_session.commit()
            except Exception as e:
                logging.warning("[SEND_TO_MAIL] 保存 last_share_email 失败: %s", e)

        return {"err": "ok", "msg": _("后台正在推送，稍后可以刷新页面，在通知消息中查看结果。")}


class BookSendMailBatch(BaseHandler):
    SUPPORTED_FORMATS = ("epub", "azw3", "pdf", "mobi", "txt")
    MAX_BOOKS = 500

    def _pick_format_file(self, book):
        for fmt in self.SUPPORTED_FORMATS:
            fmt_key = "fmt_%s" % fmt
            if fmt_key in book:
                return fmt, book.get(fmt_key)
        return None, None

    @js
    @auth
    def post(self):
        if not self.current_user.can_push():
            return {"err": "permission", "msg": _("无权限进行推送，请联系管理员检查权限")}
        if not self.current_user.is_active():
            return {"err": "permission", "msg": _("无权限进行操作，请先激活账号。")}

        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数不是合法的 JSON")}

        mail_to = str(data.get("email") or "").strip()
        separate = bool(data.get("separate", True))
        context_title = str(data.get("context_title") or "").strip()[:120]
        raw_ids = data.get("book_ids")

        if not mail_to:
            return {"err": "params.missing", "msg": _("邮箱地址不能为空")}
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        if not re.match(email_pattern, mail_to):
            return {"err": "email.invalid", "msg": _("邮箱地址格式不正确")}
        if not isinstance(raw_ids, list) or not raw_ids:
            return {"err": "params.invalid", "msg": _("请指定要发送的书籍")}
        if len(raw_ids) > self.MAX_BOOKS * 2:
            return {"err": "params.invalid", "msg": _("一次最多发送 %(count)d 本书") % {"count": self.MAX_BOOKS}}

        book_ids = []
        seen = set()
        try:
            for raw in raw_ids:
                bid = int(raw)
                if bid not in seen:
                    seen.add(bid)
                    book_ids.append(bid)
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("书籍 ID 不合法")}
        if len(book_ids) > self.MAX_BOOKS:
            return {"err": "params.invalid", "msg": _("一次最多发送 %(count)d 本书") % {"count": self.MAX_BOOKS}}

        max_attachment_mb = int(CONF.get("MAIL_MAX_ATTACHMENT_MB", 20) or 20)
        max_bytes = max_attachment_mb * 1024 * 1024
        books_by_id = {b["id"]: b for b in self.calibre_db.get_data_as_dict(ids=book_ids)}

        valid = []
        skipped = []
        oversized = []
        for bid in book_ids:
            book = books_by_id.get(bid)
            if not book:
                skipped.append({"book_id": bid, "title": "", "reason": "book.not_found", "msg": _("书籍不存在")})
                continue
            title = book.get("title") or ""
            fmt, fpath = self._pick_format_file(book)
            if not fmt or not fpath:
                skipped.append({"book_id": bid, "title": title, "reason": "format.not_found", "msg": _("书籍没有支持的文件格式（EPUB/AZW3/PDF/MOBI/TXT）")})
                continue
            if not os.path.exists(fpath):
                skipped.append({"book_id": bid, "title": title, "reason": "file.missing", "msg": _("书籍文件不存在")})
                continue
            file_size = os.path.getsize(fpath)
            if file_size > max_bytes:
                oversized.append({"book_id": bid, "title": title, "size_mb": file_size / (1024 * 1024)})
                continue
            valid.append({
                "book_id": bid,
                "title": title,
                "book": {"id": bid, "title": title, "authors": book.get("authors") or []},
                "fmt": fmt,
                "fpath": fpath,
                "size": file_size,
            })

        if oversized:
            names = "、".join(
                "%s（%.1fMB）" % (item["title"] or item["book_id"], item["size_mb"])
                for item in oversized
            )
            return {
                "err": "file.too_large",
                "msg": _("以下书籍超过邮件最大附件 %(max_mb)dMB：%(books)s") % {
                    "max_mb": max_attachment_mb,
                    "books": names,
                },
                "skipped": skipped,
            }
        if not valid:
            return {"err": "book.none_valid", "msg": _("没有可发送的书籍"), "skipped": skipped}

        if separate:
            groups = [[item] for item in valid]
            optimal = True
        else:
            packed, optimal = pack_minimal_groups(
                [(idx, item["size"]) for idx, item in enumerate(valid)], max_bytes
            )
            groups = [[valid[idx] for idx in group] for group in packed]
            if not optimal:
                logging.warning(
                    "[SEND_TO_MAIL_BATCH] bin packing fallback used, books=%d groups=%d",
                    len(valid), len(groups),
                )

        for item in valid:
            ReadingStatsService.record_push(self.user_id(), item["book_id"], Reading.PROTOCOL_EMAIL)

        try:
            extra = self.current_user.extra or {}
            extra["last_share_email"] = mail_to
            self.current_user.extra = extra
            self.sqlite_session.commit()
        except Exception as e:
            logging.warning("[SEND_TO_MAIL_BATCH] 保存 last_share_email 失败: %s", e)

        mail_groups = [
            [
                {"book": item["book"], "fmt": item["fmt"], "fpath": item["fpath"]}
                for item in group
            ]
            for group in groups
        ]
        logging.info(
            "[SEND_TO_MAIL_BATCH] user=%s email=%s books=%d groups=%d separate=%s skipped=%d",
            self.user_id(), mail_to, len(valid), len(groups), separate, len(skipped),
        )
        site_url = utils.normalize_site_url(CONF.get("SITE_URL", "")) or self.site_url
        MailService().send_book_groups(
            self.user_id(), site_url, mail_to, mail_groups, context_title=context_title
        )

        msg = _("已将 %(books)d 本书加入发送队列，将分 %(mails)d 封邮件发送至 %(email)s") % {
            "books": len(valid),
            "mails": len(groups),
            "email": mail_to,
        }
        if skipped:
            msg += _("，跳过 %(count)d 本") % {"count": len(skipped)}
        return {
            "err": "ok",
            "msg": msg,
            "email_count": len(groups),
            "book_count": len(valid),
            "skipped": skipped,
        }


class BookSperate(BaseHandler):
    @js
    @auth
    def post(self, bid):
        """将指定格式从书籍中分离并创建为新的独立书籍"""
        from calibre.ebooks.metadata.meta import get_metadata

        book_id = int(bid)
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}

        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
            fmt = data.get("format", "").strip().lower()
        except Exception:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}

        if not fmt:
            return {"err": "params.missing", "msg": _("格式参数不能为空")}

        fmt_key = "fmt_%s" % fmt
        if fmt_key not in book:
            return {"err": "format.not_found", "msg": _("书籍不包含 %s 格式") % fmt.upper()}

        original_path = book[fmt_key]
        if not os.path.exists(original_path):
            return {"err": "file.missing", "msg": _("格式文件不存在: %s") % original_path}

        # 检查书籍是否只有一个格式
        available_formats = book.get("available_formats", "")
        available_formats = [f.strip() for f in available_formats if f.strip()]
        if len(available_formats) <= 1:
            return {"err": "last.format", "msg": _("书籍只有一个格式，无法分离")}

        try:
            # 复制文件到上传目录
            filename = os.path.basename(original_path)
            upload_path = os.path.join(CONF["upload_path"], filename)

            # 如果目标文件已存在，添加时间戳避免冲突
            if os.path.exists(upload_path):
                timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
                name, ext = os.path.splitext(filename)
                upload_path = os.path.join(CONF["upload_path"], f"{name}_{timestamp}{ext}")

            shutil.copy2(original_path, upload_path)
            logging.info(f"[SEPARATE] Copied format file from {original_path} to {upload_path}")

            # 读取元数据
            failed = False
            with open(upload_path, "rb") as stream:
                mi = get_metadata(stream, stream_type=fmt, use_libprs_metadata=True)
                if mi.title and mi.title == CALIBRE_ERROR_FLAG:
                    logger.error("Failed to get metadata for %s, reason:%s", upload_path, mi.comments)
                    failed = True
                mi.title = utils.super_strip(mi.title)
                if mi.author_sort == "Unknown" and mi.authors and len(mi.authors) > 0:
                    mi.authors = [utils.super_strip(a) for a in mi.authors]
                else:
                    mi.authors = [utils.super_strip(mi.author_sort)]

            if failed:
                return {"err": "book.invalid", "msg": _("此书籍文件无法识别, 或者受DRM保护无法处理")}

            # 对于txt和pdf格式，从文件名提取信息
            if fmt in ["txt", "pdf"]:
                mi.title = utils.remove_zlibrary_suffix(filename.replace("." + fmt, ""))
                mi.authors = [_("佚名")]
            if getattr(mi, "comments", None):
                mi.comments = sanitize_book_comments(mi.comments)

            # 创建新书籍
            fpaths = [upload_path]
            mi.title_sort = utils.get_title_sort(mi.title)
            new_book_id = self.calibre_db.import_book(mi, fpaths)

            if new_book_id is None:
                # 清理临时文件
                if os.path.exists(upload_path):
                    os.remove(upload_path)
                return {"err": "book.create.failed", "msg": _("创建新书籍失败")}

            # 创建Item记录
            item = Item()
            item.book_id = new_book_id
            item.collector_id = _viewer_user_id(self)
            self.sqlite_session.add(item)
            self.sqlite_session.commit()

            # 从原书籍中删除该格式
            self.calibre_db_cache.remove_formats({book_id: [fmt.upper()]})

            logging.info(f"[SEPARATE] Successfully separated format {fmt} from book {book_id} to new book {new_book_id}")
            self.add_msg("success", _("成功将 %s 格式分离为新书籍") % fmt.upper())
            return {
                "err": "ok",
                "msg": _("格式分离成功"),
                "original_book_id": book_id,
                "new_book_id": new_book_id
            }

        except Exception as e:
            logging.error(f"[SEPARATE] Failed to separate format {fmt} from book {book_id}: {e}")
            traceback.print_exc()
            # 清理可能存在的临时文件
            if 'upload_path' in locals() and os.path.exists(upload_path):
                try:
                    os.remove(upload_path)
                except Exception as err:
                    logging.error(f"[SEPARATE] Failed to clean up temporary file {upload_path}: {err}")

            return {"err": "internal", "msg": _("分离格式时发生错误: %s") % str(e)}


class BookSaveMeta(BaseHandler):
    @js
    @auth
    def post(self, bid):
        """将书籍的元数据保存到文件中（支持 META_WRITABLE_FORMATS 中 calibre 可写回的格式）"""
        book_id = int(bid)
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限，非管理员或书籍所有者无法操作")}

        fmt = self.get_argument("fmt", None)
        return self.save_book_meta(book_id, fmt=fmt)


class BookAddStamp(BaseHandler):
    @js
    @auth
    def post(self, bid):
        """为书籍封面加盖图章"""
        book_id = int(bid)
        if not self.current_user.can_edit() or not (
            self.is_admin() or self.is_book_owner(book_id, _viewer_user_id(self))
        ):
            return {"err": "user.no_permission", "msg": _("无权限，非管理员或书籍所有者无法操作")}

        # 检查功能是否启用
        if not CONF.get("ENABLE_STAMP_FEATURE", False):
            return {"err": "feature.disabled", "msg": _("图章功能未启用")}

        # 检查图章文件是否存在
        stamp_path = os.path.join(CONF["static_path"], "logo", "stamp.png")
        if not os.path.exists(stamp_path):
            return {"err": "stamp.not_found", "msg": _("图章文件不存在，请先在设置中上传图章图片")}

        # 获取书籍信息
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return {"err": "book.not_found", "msg": _("书籍不存在")}

        # 检查是否有支持的格式
        supported_formats = []
        for f in ["epub", "azw3", "pdf"]:
            fmt_key = f"fmt_{f}"
            if fmt_key in book:
                supported_formats.append(f)

        if not supported_formats:
            return {
                "err": "format.not_supported",
                "msg": _("书籍没有支持的格式（需要 EPUB、AZW3 或 PDF）"),
            }

        try:
            # 获取当前封面
            cover_data = self.calibre_db.cover(book_id, index_is_id=True)
            if not cover_data:
                return {"err": "cover.not_found", "msg": _("书籍没有封面")}

            # 获取图章位置（从请求参数或配置中获取）
            args = tornado.escape.json_decode(self.request.body)
            stamp_position = args.get("position", CONF.get("STAMP_POSITION", "bottom-right"))

            new_cover_data = ImageHelper().add_stamp_to_image(cover_data, stamp_path, stamp_position)
            if not new_cover_data:
                return {"err": "stamp.failed", "msg": _("添加图章失败")}

            # 更新元数据到文件
            result = self.save_book_meta(book_id, fmt=None, cover=new_cover_data)
            if result.get("err") != "ok":
                # 即使保存到文件失败，封面已经更新到数据库
                logging.warning(f"Failed to save metadata to file: {result.get('msg')}")
                return {
                    "err": "ok",
                    "msg": _("图章已添加到封面，但保存到文件时部分失败: %s") % result.get("msg", ""),
                }

            return {"err": "ok", "msg": _("图章已成功添加到封面")}

        except Exception as e:
            logging.error(f"Error adding stamp to cover: {e}")
            logging.error(traceback.format_exc())
            return {"err": "error", "msg": _("添加图章时发生错误: %s") % str(e)}


class ClearRareTags(ListHandler):
    @js
    @auth
    def post(self):
        """清理稀少标签, 对少于3本书的标签所对应的书籍重新更新标签"""
        if not self.is_admin():
            return {"err": "user.not_admin", "msg": _("无权限")}
        if not self.current_user.can_edit():
            return {"err": "user.no_permission", "msg": _("无权限")}

        ids = list(self.calibre_db_cache.all_book_ids())
        if not ids or len(ids) < 100:
            return {"err": "ok", "msg": _("书籍数量较少，无需清理标签")}

        try:
            # 使用SQL直接批量查询：找出所有count < 3的tag对应的所有书籍ID
            sql = """
                SELECT DISTINCT l.book
                FROM books_tags_link l
                INNER JOIN (
                    SELECT A.id, COUNT(DISTINCT B.book) as book_count
                    FROM tags A
                    LEFT JOIN books_tags_link B ON A.id = B.tag
                    GROUP BY A.id
                    HAVING COUNT(DISTINCT B.book) < 3 AND COUNT(DISTINCT B.book) > 0
                ) rare_tag_ids ON l.tag = rare_tag_ids.id
            """

            with self.db_lock:
                rows = self.calibre_db_cache.backend.conn.get(sql)

            if not rows:
                return {"err": "ok", "msg": _("没有找到稀少标签对应的书籍")}

            book_ids = [row[0] for row in rows]

            # 同时获取稀少标签的数量用于返回信息
            count_sql = """
                SELECT COUNT(*)
                FROM (
                    SELECT A.id
                    FROM tags A
                    LEFT JOIN books_tags_link B ON A.id = B.tag
                    GROUP BY A.id
                    HAVING COUNT(DISTINCT B.book) < 3 AND COUNT(DISTINCT B.book) > 0
                )
            """
            with self.db_lock:
                tag_count_rows = self.calibre_db_cache.backend.conn.get(count_sql)
            rare_tag_count = tag_count_rows[0][0] if tag_count_rows else 0

            if not book_ids:
                return {"err": "ok", "msg": _("没有找到需要更新的书籍")}

            # 调用自动填充服务，只更新标签
            service = AutoFillService()
            service.auto_fill_all(book_ids, only_tags=True)

            return {
                "err": "ok",
                "msg": _("开始更新 %d 本书的标签，涉及 %d 个稀少标签") % (len(book_ids), rare_tag_count),
                "book_count": len(book_ids),
                "tag_count": rare_tag_count
            }

        except Exception as e:
            logging.error(f"Clear rare tags error: {e}")
            return {"err": "error", "msg": _("处理失败：%s") % str(e)}


class BookExchangeType(feature_modules.ModuleGateMixin, BaseHandler):
    module_id = feature_modules.MODULE_PHYSICAL

    @js
    @auth
    def post(self):
        """批量转换书籍类型, 电子书与实体书互转"""
        if not self.is_admin() or not self.current_user.can_edit():
            return {"err": "user.no_permission", "msg": _("无权限")}

        data = tornado.escape.json_decode(self.request.body)
        idlist = data.get("idlist", [])

        if not idlist:
            return {"err": "params.invalid", "msg": _("请提供书籍ID列表")}

        success_count = 0
        skip_count = 0
        results = []

        skip_checking = CONF.get("ENABLE_BOOKS_TYPE_CONVERT_DIRECT", False)

        for book_id in idlist:
            try:
                book = self.get_book(book_id, raise_exception=False)
                if not book:
                    results.append({"book_id": book_id, "status": "not_found", "msg": _("书籍已不存在")})
                    skip_count += 1
                    continue

                # 获取或创建Item记录
                item = self.sqlite_session.query(Item).filter(Item.book_id == book_id).first()
                if not item:
                    item = Item()
                    item.book_id = book_id
                    item.collector_id = _viewer_user_id(self)
                    self.sqlite_session.add(item)

                current_type = book.get(CALIBRE_COLUMN_BOOK_TYPE)
                if current_type is None:
                    current_type = item.book_type

                # 如果是电子书，转为实体书
                if current_type == BOOK_TYPE_EBOOK:
                    if not skip_checking:
                        # 检查是否有ISBN
                        isbn = book.get("isbn", "")
                        if not isbn:
                            results.append({"book_id": book_id, "status": "skip", "msg": _("无ISBN，跳过")})
                            skip_count += 1
                            continue

                        # 检查是否有任何电子书格式
                        has_formats = False
                        for fmt in ["epub", "mobi", "azw", "azw3", "txt", "pdf"]:
                            if book.get("fmt_%s" % fmt):
                                has_formats = True
                                break

                        if has_formats:
                            results.append({"book_id": book_id, "status": "skip", "msg": _("已有电子书格式，跳过")})
                            skip_count += 1
                            continue

                    # 转换为实体书
                    item.book_type = BOOK_TYPE_PHYSICAL
                    item.book_count = 1
                    results.append({"book_id": book_id, "status": "success", "msg": _("已转为实体书")})
                    success_count += 1

                    self.calibre_db_cache.set_field(CALIBRE_COLUMN_BOOK_TYPE, {book_id: BOOK_TYPE_PHYSICAL})
                    self.calibre_db_cache.set_field(CALIBRE_COLUMN_PHY_COUNT, {book_id: 1})

                # 如果是实体书，转为电子书
                elif current_type == BOOK_TYPE_PHYSICAL:
                    item.book_type = BOOK_TYPE_EBOOK
                    item.book_count = 1
                    results.append({"book_id": book_id, "status": "success", "msg": _("已转为电子书")})
                    success_count += 1
                    self.calibre_db_cache.set_field(CALIBRE_COLUMN_BOOK_TYPE, {book_id: BOOK_TYPE_EBOOK})

                else:
                    results.append({"book_id": book_id, "status": "skip", "msg": _(f"未知类型:{current_type}, item.type:{item.book_type}")})
                    skip_count += 1

            except Exception as e:
                logging.error(f"Exchange type error for book {book_id}: {e}")
                results.append({"book_id": book_id, "status": "error", "msg": str(e)})
                skip_count += 1

        # 提交所有更改
        if success_count > 0:
            self.reset_physical_books_count_cache()
        try:
            self.sqlite_session.commit()
        except Exception as e:
            self.sqlite_session.rollback()
            return {"err": "db.error", "msg": _("数据库错误：%s") % str(e)}

        return {
            "err": "ok",
            "msg": _("处理完成：成功 %d 本，跳过 %d 本") % (success_count, skip_count),
            "success_count": success_count,
            "skip_count": skip_count,
            "results": results
        }


def routes():
    return [
        (r"/api/index", Index),
        (r"/api/index/random", IndexRandom),
        (r"/api/index/new", IndexNew),
        (r"/api/index/social", IndexSocial),
        (r"/api/index/home", IndexHome),
        (r"/api/homepage", HomepageConfig),
        (r"/api/search", SearchBook),
        (r"/api/recent", RecentBook),
        (r"/api/all", RecentBook),
        (r"/api/hot", HotBook),
        (r"/api/printbooks", PrintBooks),
        (r"/api/soledbooks", BookSoled),
        (r"/api/book/nav", BookNav),
        (r"/api/book/add", BookAddByISBN),
        (r"/api/book/add/manual", BookAddManual),
        (r"/api/book/upload", BookUpload),
        (r"/api/book/upload/chunk", BookUploadChunk),
        (r"/api/book/upload/batch", BookUploadBatch),
        (r"/api/book/upload/batch/status", BookUploadBatchStatus),
        (r"/api/book/upload/batch/cancel", BookUploadBatchCancel),
        (r"/api/book/([0-9]+)", BookDetail),
        (r"/api/book/([0-9]+)/delete", BookDelete),
        (r"/api/book/([0-9]+)/delete_format", BookDeleteFormat),
        (r"/api/book/([0-9]+)/edit", BookEdit),
        (r"/api/book/([0-9]+)/associations", BookAssociations),
        (r"/api/book/([0-9]+)/associations/save", BookAssociationsSave),
        (r"/api/book/download_quota", BookDownloadQuota),
        (r"/api/book/([0-9]+)/download_sign", BookDownloadSign),
        (r"/api/book/([0-9]+\..+)", BookDownload),
        (r"/api/book/([0-9]+)/refer", BookRefer),
        (r"/api/book/([0-9]+)/send_to_device", BookSendToDevice),
        (r"/api/book/([0-9]+)/mailto", BookSendToMail),
        (r"/api/book/sendmail/batch", BookSendMailBatch),
        (r"/read/([0-9]+)", BookRead),
        (r"/api/book/([0-9]+)/read", BookRead),
        (r"/api/book/([0-9]+)/filepath", BookFilePath),
        (r"/api/read/txt/([0-9]+)", TxtRead),
        (r"/api/book/txt/parser", BookTxtParser),
        (r"/api/book/([0-9]+)/convert", BookConverter),
        (r"/api/book/([0-9]+)/topdf", BookToPDF),
        (r"/api/book/([0-9]+)/setsole", BookSetSole),
        (r"/api/book/([0-9]+)/cover", BookCover),
        (r"/api/book/crop_cover", BookCropCover),
        (r"/api/book/([0-9]+)/favorite", BookFavorite),
        (r"/api/book/([0-9]+)/wants", BookWantToRead),
        (r"/api/book/([0-9]+)/readstate", BookReadingState),
        (r"/api/book/([0-9]+)/reading_stats", BookFormatReadingStats),
        (r"/api/book/([0-9]+)/reading_time", BookReadingTimeCorrection),
        (r"/api/favorites", BookFavorite),
        (r"/api/visits", BookVisits),
        (r"/api/visits/clear", BookVisitsClear),
        (r"/api/wants", BookWantToRead),
        (r"/api/reading", BookReading),
        (r"/api/read-done", BookReadDone),
        (r"/api/reading/stats", BookReadingStats),
        (r"/api/books/batch-remove-state", BookStateBatch),
        (r"/api/book/([0-9]+)/tags", BookTags),
        (r"/api/book/([0-9]+)/aifill", BookAIFill),
        (r"/api/book/update_tags", BookUpdateTags),
        (r"/api/book/category", BookCategoryBatch),
        (r"/api/book/([0-9]+)/category", BookCategory),
        (r"/api/book/([0-9]+)/location", BookLocation),
        (r"/api/book/([0-9]+)/catalog", BookCatalog),
        (r"/api/book/([0-9]+)/word_count", BookWordCount),
        (r"/api/book/word_count/batch", BookWordCountBatch),
        (r"/api/book/catalog/batch", BookCatalogBatch),
        (r"/api/categories", BookCategories),
        (r"/api/tags/search", TagSearch),
        (r"/api/authors/search", AuthorSearch),
        (r"/api/book/([0-9]+)/suggestion", BookSuggestion),
        (r"/api/book/([0-9]+)/separate", BookSperate),
        (r"/api/book/([0-9]+)/savemeta", BookSaveMeta),
        (r"/api/book/([0-9]+)/addstamp", BookAddStamp),
        (r"/api/book/exchange_type", BookExchangeType),
        (r"/api/clear_rare_tags", ClearRareTags),
    ]
