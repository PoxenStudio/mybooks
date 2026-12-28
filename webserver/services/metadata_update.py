#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""
(PoxenStudio)Metadata更新处理
"""

import logging
import os
import time
from webserver.i18n import _

from webserver import loader
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask

CONF = loader.get_settings()


class MetaDataUpdateService(AsyncService):

    def __init__(self):
        self.count_total = 0
        self.count_done = 0
        self.count_fail = 0
        self.is_running = False
        self.current_book_id = None
        self.start_time = None
        self.task_id = None
        AsyncService.__init__(self)

    def status(self):
        return {
            "is_running": self.is_running,
            "current_book_id": self.current_book_id,
            "start_time": self.start_time,
            "count_total": self.count_total,
            "count_done": self.count_done,
            "count_fail": self.count_fail,
            "task_id": self.task_id,
        }

    def _cleanup_empty_dirs(self):
        """清理library目录下的空目录，跳过.开头的目录"""
        library_path = CONF.get("with_library", "/data/books/library/")
        library_real = os.path.realpath(library_path)
        removed_count = 0
        logging.info("[MetaDataUpdate] Cleaning up empty directories in: %s", library_path)
        for dirpath, _dirnames, _filenames in os.walk(library_path, topdown=False):
            if os.path.basename(dirpath).startswith('.'):
                continue
            if os.path.realpath(dirpath) == library_real:
                continue
            try:
                if not os.listdir(dirpath):
                    os.rmdir(dirpath)
                    removed_count += 1
                    logging.info("[MetaDataUpdate] Removed empty directory: %s", dirpath)
            except OSError as e:
                logging.warning("[MetaDataUpdate] Failed to remove directory %s: %s", dirpath, e)
        logging.info("[MetaDataUpdate] Cleanup complete: removed %d empty directories", removed_count)

    def _update_task_progress(self):
        if not self.task_id:
            return
        try:
            processed = self.count_done + self.count_fail
            progress = int(processed * 100 / self.count_total) if self.count_total else 100
            BackgroundService().update_progress(
                task_id=self.task_id,
                progress=progress,
                progress_data={
                    "total": self.count_total,
                    "done": self.count_done,
                    "fail": self.count_fail,
                    "current_book_id": self.current_book_id,
                },
            )
        except Exception as e:
            logging.error("[MetaDataUpdate] Failed to update task progress: %s", e)

    @AsyncService.register_service
    def update_metadata(self, uid, idlist: list = None):
        self.is_running = True
        self.start_time = time.time()
        self.count_done = 0
        self.count_fail = 0

        books_to_update = idlist
        if not books_to_update:
            logging.info("[MetaDataUpdate] No books to update, exiting")
            return

        self.count_total = len(books_to_update)
        logging.info("[MetaDataUpdate] Starting metadata update for %d books", self.count_total)

        try:
            task = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_METADATA_UPDATE,
                service_item=_("更新图书元数据"),
                progress=0,
                progress_data={
                    "total": self.count_total,
                    "done": 0,
                    "fail": 0,
                },
            )
            self.task_id = task.id
        except Exception as e:
            logging.error("[MetaDataUpdate] Failed to create background task: %s", e)
            self.task_id = None

        for index, book_id in enumerate(books_to_update):
            self.current_book_id = book_id
            try:
                mi = self.db.get_metadata(book_id, index_is_id=True)
                self.db.set_metadata(book_id, mi, commit=True)
                try:
                    from webserver.services.book_explore_index_service import BookExploreIndexService

                    BookExploreIndexService.get().enqueue_book(book_id)
                except Exception:
                    logging.exception("[book_explore_index] enqueue after metadata update failed book_id=%s", book_id)
                self.count_done += 1
                logging.debug("[MetaDataUpdate] Updated book id=%d (%d/%d)", book_id, index + 1, self.count_total)
            except Exception as e:
                self.count_fail += 1
                logging.error("[MetaDataUpdate] Failed to update book id=%d: %s", book_id, e)

            if (index + 1) % 100 == 0:
                self._update_task_progress()

        self._update_task_progress()

        if self.task_id:
            try:
                BackgroundService().complete_task(task_id=self.task_id)
            except Exception as e:
                logging.error("[MetaDataUpdate] Failed to complete task: %s", e)

        logging.info(
            "[MetaDataUpdate] Completed: total=%d, done=%d, fail=%d, elapsed=%.1fs",
            self.count_total, self.count_done, self.count_fail, time.time() - self.start_time,
        )

        # 遍历library目录，清理空目录
        self._cleanup_empty_dirs()

        # 发送消息通知用户更新完成
        self.add_msg(
            user_id=uid,
            status="success",
            msg=_("图书元数据更新完成: 共%d本，成功%d本，失败%d本") % (self.count_total, self.count_done, self.count_fail),
        )

        self.is_running = False
        self.current_book_id = None
        self.task_id = None
