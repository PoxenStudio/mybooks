#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
import logging
import re
import time
from webserver.i18n import _

from webserver import loader, utils
from webserver.base import modules as feature_modules
from webserver.base.html_sanitize import sanitize_book_comments
from webserver.assistant.book_ai_client import AIBookInfo, BookAIClient
from webserver.constants import CALIBRE_COLUMN_CATEGORY
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.plugins.meta.douban import str2date

CONF = loader.get_settings()


class AIFillInfoService(AsyncService):
    def __init__(self):
        self.count_total = 0
        self.count_skip = 0
        self.count_done = 0
        self.count_fail = 0
        self.is_running = False
        self.current_book_id = None
        self.start_time = None
        self.task_id = None
        self.cancel_requested = False
        AsyncService.__init__(self)

    def status(self):
        return {
            "is_running": self.is_running,
            "current_book_id": self.current_book_id,
            "start_time": self.start_time,
            "count_total": self.count_total,
            "count_skip": self.count_skip,
            "count_done": self.count_done,
            "count_fail": self.count_fail,
            "task_id": self.task_id,
        }

    def cancel(self):
        """请求中断当前 AI 更新任务。"""
        if not self.is_running:
            return False
        self.cancel_requested = True
        return True

    def _make_client(self) -> BookAIClient:
        return BookAIClient()

    @staticmethod
    def _language_hint(mi) -> str:
        try:
            languages = getattr(mi, "languages", None) or []
            if isinstance(languages, str):
                languages = [languages]
            if isinstance(languages, (list, tuple)) and languages:
                code = str(languages[0]).strip()
            else:
                code = ""
            if not code:
                # 与导入/扫描逻辑一致：书没有语言时使用站点默认语言，避免输出语言随机
                code = str(CONF.get("DEFAULT_LANGUAGE", "zho") or "").strip()
            if not code or not re.fullmatch(r"[A-Za-z0-9-]{2,20}", code):
                return ""
            name = code
            try:
                from webserver.handlers.meta import LanguageNameUtil
                name = LanguageNameUtil.get_language_name(code)
            except Exception:
                name = code
            if code == "zha":
                name = "繁體中文"
            if name and name != code:
                return f"{name} ({code})"
            return code
        except Exception:
            return ""

    def _missing_api_key_msg(self) -> str:
        # 模块关闭时直接拒绝：入口虽已隐藏，队列里的旧任务/脚本调用也不应继续跑
        if self._module_disabled():
            return _("AI 功能已关闭")
        if not CONF.get("AI_ENABLED"):
            return _("AI 助手未启用，需要到系统设置中启用")
        if not CONF.get("AI_DEEPSEEK_API_KEY"):
            return _("请先在系统管理中设置 DeepSeek API 密钥")
        return ""

    def _apply_ai_info(self, book_id: int, info: AIBookInfo) -> bool:
        allow_category = CONF.get("AI_ALLOW_SET_CATEGORY", True)
        try:
            # 搜索可能持续数分钟，写库前重新读取，避免用旧快照覆盖这期间的其他编辑
            mi = self.db.get_metadata(book_id, index_is_id=True)
            if info.tags:
                mi.tags = info.tags
            if info.summary:
                mi.comments = sanitize_book_comments(info.comments)
            elif info.author_intro and not (mi.comments or "").strip():
                # 只有作者简介时，不用它覆盖已有的原书简介
                mi.comments = sanitize_book_comments(info.comments)
            if info.category and allow_category:
                mi.set(CALIBRE_COLUMN_CATEGORY, info.category)
            if info.authors:
                mi.authors = [utils.super_strip(a) for a in info.authors]
            if info.pubdate:
                parsed_pubdate = str2date(info.pubdate)
                if parsed_pubdate:
                    mi.pubdate = parsed_pubdate

            self.db.set_metadata(book_id, mi, ignore_errors=True, force_changes=True)
            if info.category and allow_category:
                try:
                    self.db.new_api.set_field(CALIBRE_COLUMN_CATEGORY, {book_id: info.category})
                except Exception as cache_err:
                    logging.warning(
                        "[AIFill] Failed to update category cache for id=%d: %s",
                        book_id,
                        cache_err,
                    )

            logging.info(
                "[AIFill] Updated book id=%d: category=%s, tags=%s, authors=%s",
                book_id,
                info.category,
                info.tags,
                info.authors
            )
            try:
                from webserver.services.book_explore_index_service import BookExploreIndexService

                BookExploreIndexService.get().enqueue_book(book_id)
            except Exception:
                logging.exception("[book_explore_index] enqueue after ai fill failed book_id=%s", book_id)
            return True
        except Exception as e:
            logging.error("[AIFill] Failed to write metadata for id=%d: %s", book_id, e)
            return False

    def _should_skip(self, mi) -> bool:
        return False

    def start_batch(self, idlist: list) -> bool:
        """同步抢占运行状态，避免两个请求同时入队。"""
        if self.is_running:
            return False
        self.is_running = True
        self.cancel_requested = False
        self.start_time = time.time()
        self.count_total = 0
        self.count_skip = 0
        self.count_done = 0
        self.count_fail = 0
        self.current_book_id = None
        self.task_id = None
        try:
            self.fill_all(idlist)
        except Exception:
            self.is_running = False
            raise
        return True

    @AsyncService.register_function
    def fill_one(self, book_id: int, force: bool = False) -> dict:
        missing_msg = self._missing_api_key_msg()
        if missing_msg:
            logging.warning("[AIFill] %s", missing_msg)
            return {"status": "fail", "msg": missing_msg}

        try:
            mi = self.db.get_metadata(book_id, index_is_id=True)
        except Exception as e:
            msg = _("读取书籍元数据失败")
            logging.error(f"[AIFill] Failed:{e}")
            return {"status": "fail", "msg": msg}

        if not force and self._should_skip(mi):
            logging.info("[AIFill] Skip book id=%d (already has complete info)", book_id)
            return {"status": "skip", "msg": _("作者信息不完整，可能导致信息错误，跳过更新")}

        try:
            client = self._make_client()
        except ValueError as e:
            return {"status": "fail", "msg": str(e)}

        authors = list(mi.authors) if mi.authors else []
        info = client.get_book_info(
            title=mi.title,
            authors=authors,
            isbn=mi.isbn or "",
            language=self._language_hint(mi),
            search_mode="deep",
        )

        if info is None or not info.is_valid():
            msg = _("AI 未能返回有效信息")
            logging.warning("[AIFill] %s", msg)
            return {"status": "fail", "msg": msg}

        if self._module_disabled() or not CONF.get("AI_ENABLED"):
            msg = _("AI 功能已关闭")
            logging.warning("[AIFill] %s", msg)
            return {"status": "fail", "msg": msg}

        ok = self._apply_ai_info(book_id, info)
        if ok:
            return {
                "status": "ok",
                "msg": _("AI 更新成功"),
                "category": info.category,
                "tags": info.tags,
            }
        return {"status": "fail", "msg": _("写入元数据失败")}

    def _module_disabled(self) -> bool:
        return not feature_modules.module_enabled(feature_modules.MODULE_AI)

    @AsyncService.register_service
    def fill_all(self, idlist: list, force: bool = False):
        # worker 内任何异常都不能让 is_running 永久卡在 True
        self.is_running = True
        try:
            self._run_fill_all(idlist, force)
        finally:
            self.is_running = False
            self.current_book_id = None
            self.task_id = None

    def _run_fill_all(self, idlist: list, force: bool = False):
        missing_msg = self._missing_api_key_msg()
        if missing_msg:
            logging.warning("[AIFill] %s", missing_msg)
            try:
                task = BackgroundService().update_task(
                    service_type=BackgroundTask.SERVICE_TYPE_AI_FILL,
                    service_item=_("AI 更新"),
                    progress=0,
                    progress_data={
                        "total": len(idlist),
                        "done": 0,
                        "skip": 0,
                        "fail": 0,
                    },
                )
                self.task_id = task.id
                self._finish_task(failed=True, error_msg=missing_msg)
            except Exception as e:
                logging.error("[AIFill] Failed to create background task: %s", e)
                self.is_running = False
                self.current_book_id = None
                self.task_id = None
            return

        self.start_time = time.time()
        self.count_total = len(idlist)
        self.count_skip = 0
        self.count_done = 0
        self.count_fail = 0

        # 创建后台任务
        try:
            task = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_AI_FILL,
                service_item=_("AI 更新"),
                progress=0,
                progress_data={
                    "total": self.count_total,
                    "done": 0,
                    "skip": 0,
                    "fail": 0,
                },
            )
            self.task_id = task.id
        except Exception as e:
            logging.error("[AIFill] Failed to create background task: %s", e)
            self.task_id = None

        try:
            client = self._make_client()
        except ValueError as e:
            logging.error("[AIFill] Cannot start fill_all: %s", e)
            self._finish_task(failed=True, error_msg=str(e))
            return

        batch_size = 5  # 每批处理数量（AI 调用有延迟，不宜过大）

        for batch_start in range(0, len(idlist), batch_size):
            if self.cancel_requested:
                break
            # 运行期间管理员关闭 AI 模块：在批次边界停下，避免继续产生外部调用与元数据写入
            if self._module_disabled() or not CONF.get("AI_ENABLED"):
                logging.warning("[AIFill] AI module disabled while task running, stop")
                self._finish_task(failed=True, error_msg=_("AI 功能已关闭"))
                return
            batch_ids = idlist[batch_start: batch_start + batch_size]
            pending = []
            for book_id in batch_ids:
                if self.cancel_requested:
                    break
                self.current_book_id = book_id
                try:
                    mi = self.db.get_metadata(book_id, index_is_id=True)
                    if not force and self._should_skip(mi):
                        logging.info("[AIFill] Skip book id=%d (complete info exists)", book_id)
                        self.count_skip += 1
                    else:
                        pending.append((book_id, mi))
                except Exception as e:
                    logging.error("[AIFill] Failed to read metadata id=%d: %s", book_id, e)
                    self.count_fail += 1

            updates = []
            for book_id, mi in pending:
                if self.cancel_requested:
                    break
                if self._module_disabled() or not CONF.get("AI_ENABLED"):
                    logging.warning("[AIFill] AI module disabled while task running, stop")
                    self._finish_task(failed=True, error_msg=_("AI 功能已关闭"))
                    return
                authors = list(mi.authors) if mi.authors else []
                try:
                    info = client.get_book_info(
                        title=mi.title,
                        authors=authors,
                        isbn=mi.isbn or "",
                        language=self._language_hint(mi),
                        search_mode="deep",
                    )
                    if info and info.is_valid():
                        updates.append((book_id, info))
                    else:
                        logging.warning(
                            "[AIFill] AI returned no valid info for id=%d title=%s",
                            book_id,
                            mi.title,
                        )
                        self.count_fail += 1
                except Exception as e:
                    logging.error("[AIFill] AI call failed for id=%d: %s", book_id, e)
                    self.count_fail += 1

            for book_id, info in updates:
                if self._module_disabled() or not CONF.get("AI_ENABLED"):
                    logging.warning("[AIFill] AI module disabled before apply, stop")
                    self._finish_task(failed=True, error_msg=_("AI 功能已关闭"))
                    return
                ok = self._apply_ai_info(book_id, info)
                if ok:
                    self.count_done += 1
                else:
                    self.count_fail += 1
            self._update_task_progress()
        self._finish_task(cancelled=self.cancel_requested)

    def _update_task_progress(self):
        if not self.task_id:
            return
        try:
            processed = self.count_done + self.count_skip + self.count_fail
            progress = int(processed * 100 / self.count_total) if self.count_total else 100
            BackgroundService().update_progress(
                task_id=self.task_id,
                progress=progress,
                progress_data={
                    "total": self.count_total,
                    "done": self.count_done,
                    "skip": self.count_skip,
                    "fail": self.count_fail,
                    "current_book_id": self.current_book_id,
                },
            )
        except Exception as e:
            logging.error("[AIFill] Failed to update task progress: %s", e)

    def _finish_task(self, failed: bool = False, error_msg: str = "", cancelled: bool = False):
        if self.task_id:
            try:
                if cancelled:
                    BackgroundService().cancel_task(task_id=self.task_id)
                else:
                    # complete_task 传入 error_message 时会将状态设为 FAILED
                    BackgroundService().complete_task(
                        task_id=self.task_id,
                        error_message=error_msg if failed else None,
                    )
            except Exception as e:
                logging.error("[AIFill] Failed to finish task: %s", e)

        self.is_running = False
        self.current_book_id = None
        self.task_id = None
