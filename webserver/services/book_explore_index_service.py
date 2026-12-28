#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import hashlib
import logging
import math
import re
import threading
import time
from collections import deque

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from webserver import loader
from webserver.base import calibre_fast
from webserver.base.query_cache import library_version
from webserver.constants import CALIBRE_COLUMN_CATALOG
from webserver.models import BookExploreIndexMeta
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.book_explore_service import BookExploreService, html_to_text, strip_ad_text

CONF = loader.get_settings()

BATCH_SIZE = 50
BATCH_SLEEP_SECONDS = 0.05
VERSION_CHECK_INTERVAL = 30.0
FALLBACK_RECONCILE_INTERVAL = 600.0
HALT_WAIT_SECONDS = 5.0
BUSY_RETRY_DELAYS = (0.5, 1.0, 2.0)
DEGRADED_FAILURE_THRESHOLD = 3
ETA_MIN_PROCESSED = 20
ETA_MIN_BATCHES = 2
ETA_SAMPLE_WINDOW = 10
INDEX_TEXT_LIMIT = 4000
MAX_INDEX_TERMS = 500
MAX_ERROR_LENGTH = 300

_FTS_TABLE_SQL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS book_explore_fts USING fts5("
    "title, catalog, comments, tokenize = 'unicode61')"
)
_FTS_SEARCH_SQL = "SELECT count(*) FROM book_explore_fts"


class IndexMaintenanceError(Exception):
    def __init__(self, err, msg):
        super().__init__(msg)
        self.err = err
        self.msg = msg


class StaleGeneration(Exception):
    pass


def _sanitize_error(message):
    if not message:
        return ""
    cleaned = str(message).replace("\n", " ").strip()
    cleaned = re.sub(r"(?:[A-Za-z]:)?(?:/[^\s:'\"]+)+", "<path>", cleaned)
    if len(cleaned) > MAX_ERROR_LENGTH:
        cleaned = cleaned[:MAX_ERROR_LENGTH]
    return cleaned


def _normalize_source_modified(value):
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _chunks(items, size=500):
    for start in range(0, len(items), size):
        yield items[start:start + size]


class BookExploreIndexService:
    _instance = None
    _instance_lock = threading.Lock()

    @classmethod
    def get(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._maintenance_lock = threading.RLock()
        self._initialized = False
        self._session_factory = None
        self._library = None
        self._db_lock = None
        self._fts_available = False
        self._worker = None
        self._halt_requested = False
        self._halted_event = threading.Event()
        self._halted_event.set()
        self._generation = 0
        self._index_version = 0
        self._queue_ids = set()
        self._failed_ids = set()
        self._failure_counts = {}
        self._needs_reconcile = False
        self._include_degraded = False
        self._state = "disabled"
        self._total = 0
        self._indexed = 0
        self._pending_count = 0
        self._failed_count = 0
        self._last_error = ""
        self._updated_at = self._now_str()
        self._run_started_at = None
        self._batch_samples = deque(maxlen=ETA_SAMPLE_WINDOW)
        self._full_task_id = None
        self._rebuild_in_progress = False
        self._rebuild_generation = None
        self._next_version_check = 0.0
        self._next_fallback_check = 0.0
        self._last_library_version = None

    @staticmethod
    def _now_str():
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @property
    def index_version(self):
        with self._lock:
            return self._index_version

    @property
    def fts_available(self):
        return self._fts_available

    def _is_enabled(self):
        return bool(CONF.get("ENABLE_BOOK_EXPLORE_INDEX", False))

    def _make_session(self):
        if self._session_factory is None:
            return None
        return self._session_factory()

    def _release_session(self, session):
        if session is None:
            return
        remove = getattr(self._session_factory, "remove", None)
        if callable(remove):
            remove()
            return
        close = getattr(session, "close", None)
        if callable(close):
            close()

    def init_app(self, session_factory, library=None, db_lock=None):
        with self._lock:
            self._session_factory = session_factory
            self._library = library
            self._db_lock = db_lock
        self._probe_fts()
        self._initialized = True
        logging.info(
            "[book_explore_index] init_app fts_available=%s enabled=%s",
            self._fts_available, self._is_enabled(),
        )
        self.apply_settings()

    def _probe_fts(self):
        session = self._make_session()
        if session is None:
            self._fts_available = False
            logging.warning("[book_explore_index] no sqlite session for FTS5 probe")
            return
        try:
            session.execute(text(_FTS_TABLE_SQL))
            session.execute(text(_FTS_SEARCH_SQL)).scalar()
            session.commit()
            self._fts_available = True
            logging.info("[book_explore_index] FTS5 available")
        except Exception as err:
            try:
                session.rollback()
            except Exception:
                pass
            self._fts_available = False
            logging.warning("[book_explore_index] FTS5 unavailable: %s", err)
        finally:
            self._release_session(session)

    def apply_settings(self):
        finish_task = False
        with self._lock:
            enabled = self._is_enabled()
            if not enabled:
                finish_task = self._full_task_id is not None
                self._halt_requested = True
                self._needs_reconcile = False
                self._include_degraded = False
                self._queue_ids.clear()
                self._failed_ids.clear()
                self._failure_counts.clear()
                self._state = "disabled"
                self._total = 0
                self._indexed = 0
                self._pending_count = 0
                self._failed_count = 0
                self._last_error = ""
                self._run_started_at = None
                self._batch_samples.clear()
                self._rebuild_in_progress = False
                self._rebuild_generation = None
                self._updated_at = self._now_str()
                self._cond.notify_all()
                logging.info("[book_explore_index] settings disabled")
            elif not self._fts_available:
                self._halt_requested = True
                self._state = "error"
                self._last_error = "分词索引不可用（FTS5 不可用）"
                self._total = 0
                self._indexed = 0
                self._pending_count = 0
                self._failed_count = 0
                self._run_started_at = None
                self._batch_samples.clear()
                self._updated_at = self._now_str()
                self._cond.notify_all()
                logging.warning("[book_explore_index] enabled but fts unavailable")
            else:
                previous_state = self._state
                worker_alive = bool(self._worker and self._worker.is_alive())
                if previous_state in ("disabled", "error") or not worker_alive:
                    self._reset_run_timing_locked()
                    self._total = 0
                    self._indexed = 0
                    self._pending_count = 0
                    self._failed_count = 0
                    self._last_error = ""
                    self._state = "idle"
                    self._needs_reconcile = True
                    logging.info("[book_explore_index] settings enabled, schedule full reconcile")
                self._halt_requested = False
                self._halted_event.clear()
                self._rebuild_in_progress = False
                self._rebuild_generation = None
                self._ensure_worker_locked()
                self._cond.notify_all()
        if finish_task:
            self._finish_build_task()

    def _ensure_worker_locked(self):
        if self._worker is not None and self._worker.is_alive():
            return
        self._ensure_worker_session_factory()
        worker = threading.Thread(
            target=self._worker_main,
            name="book-explore-index",
            daemon=True,
        )
        self._worker = worker
        worker.start()

    def _ensure_worker_session_factory(self):
        if self._session_factory is None:
            logging.warning("[book_explore_index] worker started without session factory")

    def _reset_run_timing_locked(self):
        self._run_started_at = time.monotonic()
        self._batch_samples.clear()

    def _touch_updated_locked(self):
        self._updated_at = self._now_str()

    def _record_batch_sample_locked(self, processed, elapsed):
        if processed <= 0 or elapsed <= 0:
            return
        self._batch_samples.append((int(processed), float(elapsed)))

    def _compute_rate_locked(self):
        if len(self._batch_samples) < ETA_MIN_BATCHES:
            return None
        processed = sum(item[0] for item in self._batch_samples)
        elapsed = sum(item[1] for item in self._batch_samples)
        if processed < ETA_MIN_PROCESSED or elapsed <= 0:
            return None
        rate = processed / elapsed
        return rate if rate > 0 else None

    @staticmethod
    def _compute_eta(state, pending, rate):
        if state == "ready":
            return 0
        if state in ("building", "retrying") and pending > 0:
            if rate is None or rate <= 0:
                return None
            return int(math.ceil(pending / rate))
        return None

    def _snapshot_locked(self):
        enabled = self._is_enabled()
        if not enabled:
            return {
                "enabled": False,
                "state": "disabled",
                "total": 0,
                "indexed": 0,
                "pending": 0,
                "failed": 0,
                "progress": 0.0,
                "elapsed_seconds": 0,
                "eta_seconds": None,
                "rate": None,
                "index_version": self._index_version,
                "last_error": "",
                "updated_at": self._updated_at,
            }
        state = self._state
        if not self._fts_available:
            state = "error"
        total = self._total
        indexed = self._indexed
        pending = self._pending_count
        failed = self._failed_count
        if state == "disabled":
            state = "error"
        rate_raw = self._compute_rate_locked()
        eta_seconds = self._compute_eta(state, pending, rate_raw)
        if state == "ready":
            progress = 100.0
            pending = 0
        elif state == "error":
            progress = 0.0
            eta_seconds = None
        elif total > 0:
            progress = round(indexed * 100.0 / total, 1)
        else:
            progress = 0.0
        elapsed_seconds = 0
        if self._run_started_at is not None and state != "error":
            elapsed_seconds = max(0, int(round(time.monotonic() - self._run_started_at)))
        return {
            "enabled": True,
            "state": state,
            "total": total,
            "indexed": indexed,
            "pending": pending,
            "failed": failed,
            "progress": progress,
            "elapsed_seconds": elapsed_seconds,
            "eta_seconds": eta_seconds,
            "rate": round(rate_raw, 2) if rate_raw is not None else None,
            "index_version": self._index_version,
            "last_error": self._last_error,
            "updated_at": self._updated_at,
        }

    def admin_status(self):
        with self._lock:
            return self._snapshot_locked()

    def keyword_status(self):
        with self._lock:
            snapshot = self._snapshot_locked()
            queue_pending = bool(self._queue_ids)
        if not snapshot["enabled"] or snapshot["state"] == "disabled":
            return {
                "available": False,
                "state": "disabled",
                "progress": 0.0,
                "indexed": 0,
                "total": 0,
                "eta_seconds": None,
            }
        available = (
            snapshot["enabled"]
            and snapshot["state"] == "ready"
            and snapshot["pending"] == 0
            and not queue_pending
        )
        return {
            "available": available,
            "state": snapshot["state"],
            "progress": snapshot["progress"],
            "indexed": snapshot["indexed"],
            "total": snapshot["total"],
            "eta_seconds": snapshot["eta_seconds"],
        }

    def public_status(self):
        with self._lock:
            snapshot = self._snapshot_locked()
            queue_pending = bool(self._queue_ids)
        available = (
            snapshot["enabled"]
            and snapshot["state"] == "ready"
            and snapshot["pending"] == 0
            and not queue_pending
        )
        return {
            "enabled": snapshot["enabled"],
            "state": snapshot["state"],
            "progress": snapshot["progress"],
            "eta_seconds": snapshot["eta_seconds"],
            "available": available,
        }

    def enqueue_book(self, book_id):
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return
        if not self._is_enabled() or not self._fts_available:
            logging.debug("[book_explore_index] enqueue skipped book_id=%s enabled=%s fts=%s",
                          book_id, self._is_enabled(), self._fts_available)
            return
        if self._session_factory is None or self._library is None:
            logging.warning("[book_explore_index] enqueue skipped: service not initialized")
            return
        with self._lock:
            self._queue_ids.add(book_id)
            if self._state == "ready":
                self._reset_run_timing_locked()
            if self._state in ("ready", "idle", "retrying"):
                self._state = "building"
            self._pending_count = max(self._pending_count, len(self._queue_ids))
            self._touch_updated_locked()
            self._halt_requested = False
            self._ensure_worker_locked()
            self._cond.notify_all()
        logging.debug("[book_explore_index] enqueued book_id=%s queue=%s", book_id, len(self._queue_ids))

    def remove_book(self, book_id, db=None):
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return
        with self._lock:
            was_queued = book_id in self._queue_ids
            self._queue_ids.discard(book_id)
            if book_id in self._failed_ids:
                self._failed_ids.discard(book_id)
                self._pending_count = max(0, self._pending_count - 1)
            self._failure_counts.pop(book_id, None)
            if was_queued:
                self._pending_count = max(0, self._pending_count - 1)
            self._failed_count = len(self._failed_ids)
            self._index_version += 1
        if db is not None:
            self._remove_book_rows(db, book_id)
            return
        if self._session_factory is None:
            return
        session = self._make_session()
        if session is None:
            return
        try:
            self._remove_book_rows(session, book_id)
            session.commit()
        except Exception as err:
            session.rollback()
            logging.warning("[book_explore_index] remove_book failed book_id=%s: %s", book_id, err)
        finally:
            self._release_session(session)

    def _remove_book_rows(self, db, book_id):
        db.query(BookExploreIndexMeta).filter(BookExploreIndexMeta.book_id == book_id).delete(
            synchronize_session=False
        )
        if not self._fts_available:
            return
        try:
            savepoint = db.begin_nested()
            try:
                db.execute(text("DELETE FROM book_explore_fts WHERE rowid = :id"), {"id": book_id})
                savepoint.commit()
            except Exception as err:
                savepoint.rollback()
                logging.warning("[book_explore_index] FTS delete skipped book_id=%s: %s", book_id, err)
        except Exception as err:
            logging.warning("[book_explore_index] FTS delete savepoint failed book_id=%s: %s", book_id, err)

    def _worker_main(self):
        session = None
        halt = False
        try:
            session = self._make_session()
            if session is None:
                raise RuntimeError("session factory unavailable")
            while True:
                with self._lock:
                    if self._halt_requested or not self._is_enabled() or not self._fts_available:
                        halt = self._halt_requested
                        break
                    has_work = bool(self._queue_ids) or self._needs_reconcile
                if has_work:
                    self._run_cycle(session)
                    continue
                self._wait_for_work(session)
        except Exception as err:
            logging.error("[book_explore_index] worker crashed: %s", _sanitize_error(err))
            with self._lock:
                if self._is_enabled():
                    self._state = "error"
                    self._last_error = _sanitize_error(err)
                    self._touch_updated_locked()
        finally:
            with self._lock:
                current = threading.current_thread()
                if self._worker is current:
                    self._worker = None
                if halt or self._halt_requested:
                    self._halted_event.set()
            self._release_session(session)
            self._finish_build_task()
            logging.debug("[book_explore_index] worker exited halt=%s", halt)

    def _wait_for_work(self, session):
        with self._lock:
            timeout = 30.0
            if self._next_version_check > 0:
                timeout = min(timeout, max(0.05, self._next_version_check - time.monotonic()))
            if self._next_fallback_check > 0:
                timeout = min(timeout, max(0.05, self._next_fallback_check - time.monotonic()))
            if self._halt_requested or not self._is_enabled():
                return
            self._cond.wait(timeout)
            now = time.monotonic()
            if self._halt_requested or not self._is_enabled():
                return
            if self._queue_ids or self._needs_reconcile:
                return
            version_due = self._next_version_check <= 0 or now >= self._next_version_check
            fallback_due = self._next_fallback_check > 0 and now >= self._next_fallback_check
        if fallback_due:
            with self._lock:
                self._needs_reconcile = True
                self._include_degraded = True
                self._next_fallback_check = time.monotonic() + FALLBACK_RECONCILE_INTERVAL
            logging.info("[book_explore_index] fallback reconcile scheduled")
        if version_due:
            self._check_version_trigger(session)

    def _check_version_trigger(self, session):
        version = self._current_library_version()
        with self._lock:
            self._next_version_check = time.monotonic() + VERSION_CHECK_INTERVAL
            changed = (
                self._last_library_version is not None
                and version is not None
                and version != self._last_library_version
            )
            retry_due = self._state == "retrying" and any(
                count < DEGRADED_FAILURE_THRESHOLD for count in self._failure_counts.values()
            )
            if changed or retry_due:
                self._needs_reconcile = True
                logging.debug(
                    "[book_explore_index] reconcile trigger version_changed=%s retry_due=%s",
                    changed, retry_due,
                )

    def _current_library_version(self):
        backend = getattr(self._library, "backend", None)
        if backend is None:
            return None
        try:
            return library_version(backend)
        except Exception:
            return None

    def _run_cycle(self, session):
        with self._lock:
            queued = sorted(self._queue_ids)
            self._queue_ids.clear()
        if queued:
            self._process_incremental(session, queued)
            with self._lock:
                self._needs_reconcile = True
        with self._lock:
            needs_reconcile = self._needs_reconcile
            include_degraded = self._include_degraded
            self._include_degraded = False
            if self._halt_requested or not self._is_enabled() or not self._fts_available:
                needs_reconcile = False
        if needs_reconcile:
            self._full_build(session, include_degraded)
        with self._lock:
            self._needs_reconcile = False
            self._last_library_version = self._current_library_version()
            now = time.monotonic()
            self._next_version_check = now + VERSION_CHECK_INTERVAL
            if self._next_fallback_check <= 0:
                self._next_fallback_check = now + FALLBACK_RECONCILE_INTERVAL

    def _source_modified_map(self, ids):
        if not ids or self._library is None:
            return {}
        id_set = set(ids)
        raw = {}
        if hasattr(self._library, "all_field_for"):
            try:
                lock = self._db_lock
                if lock is not None:
                    with lock:
                        raw = self._library.all_field_for("last_modified", list(id_set))
                else:
                    raw = self._library.all_field_for("last_modified", list(id_set))
            except Exception as err:
                logging.debug("[book_explore_index] all_field_for failed: %s", err)
                raw = {}
        if not isinstance(raw, dict):
            return {}
        return {
            int(book_id): _normalize_source_modified(value)
            for book_id, value in raw.items()
            if int(book_id) in id_set
        }

    def _all_book_ids(self):
        if self._library is None:
            raise RuntimeError("calibre library unavailable")
        lock = self._db_lock
        if lock is not None:
            with lock:
                return [int(bid) for bid in self._library.all_book_ids()]
        return [int(bid) for bid in self._library.all_book_ids()]

    def _book_exists(self, book_id):
        if self._library is None:
            return False
        try:
            lock = self._db_lock
            if hasattr(self._library, "has_id"):
                if lock is not None:
                    with lock:
                        return bool(self._library.has_id(book_id))
                return bool(self._library.has_id(book_id))
            return book_id in self._all_book_ids()
        except Exception as err:
            logging.warning("[book_explore_index] book_exists failed book_id=%s: %s", book_id, err)
            return False

    def _library_col_map(self):
        meta = None
        if self._library is not None:
            meta = getattr(self._library, "field_metadata", None)
            if not meta:
                backend = getattr(self._library, "backend", None)
                meta = getattr(backend, "field_metadata", None)
        if not meta:
            return {}
        mapping = {}
        for key, item in meta.items():
            if isinstance(item, dict) and item.get("is_custom"):
                mapping[item.get("colnum")] = key
        return mapping

    def _read_book_fields(self, book_id):
        getter = getattr(self._library, "field_for", None)
        if not callable(getter):
            return None
        fields = ("title", "comments", CALIBRE_COLUMN_CATALOG)
        raw = {}
        lock = self._db_lock
        if lock is not None:
            with lock:
                for field in fields:
                    raw[field] = getter(field, book_id)
        else:
            for field in fields:
                raw[field] = getter(field, book_id)
        return raw

    def _read_book_raw(self, book_id):
        if self._library is None:
            return None
        getter = getattr(self._library, "get_data_as_dict", None)
        if not callable(getter):
            return self._read_book_fields(book_id)
        lock = self._db_lock
        kwargs = calibre_fast.list_kwargs()
        if lock is not None:
            with lock:
                books = getter(ids=[book_id], **kwargs)
        else:
            books = getter(ids=[book_id], **kwargs)
        if not books:
            return None
        book = books[0]
        col_map = self._library_col_map()
        for colnum, key in col_map.items():
            if colnum in book:
                book[key] = book.pop(colnum)
        return book

    def _delete_fts_rows(self, session, ids):
        if not ids or not self._fts_available:
            return
        for chunk in _chunks(list(ids)):
            try:
                params = {f"id_{idx}": bid for idx, bid in enumerate(chunk)}
                placeholders = ", ".join(f":id_{idx}" for idx in range(len(chunk)))
                savepoint = session.begin_nested()
                try:
                    session.execute(
                        text(f"DELETE FROM book_explore_fts WHERE rowid IN ({placeholders})"),
                        params,
                    )
                    savepoint.commit()
                except Exception as err:
                    savepoint.rollback()
                    logging.warning("[book_explore_index] cleanup FTS rows failed: %s", err)
            except Exception as err:
                logging.warning("[book_explore_index] cleanup FTS savepoint failed: %s", err)

    def _reconcile(self, session, include_degraded=False):
        started = time.monotonic()
        all_ids = self._all_book_ids()
        all_id_set = set(all_ids)
        meta_rows = session.query(
            BookExploreIndexMeta.book_id, BookExploreIndexMeta.source_modified
        ).all()
        meta_map = {int(row[0]): row[1] or "" for row in meta_rows}
        deleted = sorted(set(meta_map) - all_id_set)
        cleaned_deleted = 0
        if deleted:
            for chunk in _chunks(deleted):
                session.query(BookExploreIndexMeta).filter(
                    BookExploreIndexMeta.book_id.in_(chunk)
                ).delete(synchronize_session=False)
            self._delete_fts_rows(session, deleted)
            session.commit()
            for bid in deleted:
                meta_map.pop(bid, None)
            cleaned_deleted = len(deleted)
            logging.info("[book_explore_index] cleaned deleted books=%s", cleaned_deleted)

        current_source = self._source_modified_map(all_id_set)
        pending = []
        for book_id in sorted(all_id_set):
            if book_id not in meta_map:
                pending.append(book_id)
                continue
            if meta_map.get(book_id, "") != current_source.get(book_id, ""):
                if (
                    not include_degraded
                    and self._failure_counts.get(book_id, 0) >= DEGRADED_FAILURE_THRESHOLD
                ):
                    continue
                pending.append(book_id)

        with self._lock:
            existing_failed = sorted(self._failed_ids & all_id_set)
        pending_set = set(pending)
        for book_id in existing_failed:
            if book_id in pending_set:
                continue
            if (
                not include_degraded
                and self._failure_counts.get(book_id, 0) >= DEGRADED_FAILURE_THRESHOLD
            ):
                continue
            pending.append(book_id)
            pending_set.add(book_id)

        indexed = len(meta_map)
        total = len(all_id_set)
        failed_existing = len(existing_failed)
        unfinished = len(pending_set | set(existing_failed))
        logging.debug(
            "[book_explore_index] reconcile total=%s indexed=%s pending=%s failed=%s deleted=%s elapsed_ms=%s",
            total, indexed, len(pending), failed_existing, cleaned_deleted,
            int((time.monotonic() - started) * 1000),
        )
        return {
            "pending": pending,
            "indexed": indexed,
            "total": total,
            "failed_existing": failed_existing,
            "unfinished": unfinished,
            "existing_meta_ids": set(meta_map),
            "current_source": current_source,
        }

    def _update_snapshot_after_reconcile(self, result):
        with self._lock:
            previous_state = self._state
            self._total = result["total"]
            self._indexed = result["indexed"]
            self._failed_count = result["failed_existing"]
            self._pending_count = result["unfinished"]
            if result["pending"]:
                if previous_state == "ready":
                    self._reset_run_timing_locked()
                self._state = "building"
            elif result["failed_existing"]:
                self._state = "retrying"
            else:
                self._state = "ready"
                self._pending_count = 0
                self._last_error = ""
            self._touch_updated_locked()
        if result["pending"]:
            self._start_build_task_if_needed()

    def _full_build(self, session, include_degraded=False):
        result = self._reconcile(session, include_degraded=include_degraded)
        self._update_snapshot_after_reconcile(result)
        pending = result["pending"]
        if not pending:
            self._finish_build_task()
            return
        existing_meta_ids = result["existing_meta_ids"]
        current_source = result["current_source"]
        total_pending = len(pending)
        processed_overall = 0
        batch_index = 0
        for start in range(0, total_pending, BATCH_SIZE):
            if self._should_halt():
                return
            with self._lock:
                generation = self._generation
            batch = pending[start:start + BATCH_SIZE]
            batch_started = time.monotonic()
            processed = 0
            new_meta_count = 0
            try:
                for book_id in batch:
                    if self._should_halt():
                        break
                    processed += 1
                    processed_overall += 1
                    if not self._book_exists(book_id):
                        self._drop_missing_book(session, book_id)
                        continue
                    try:
                        outcome = self._index_one(
                            session,
                            book_id,
                            generation,
                            source_modified=current_source.get(book_id, ""),
                        )
                    except StaleGeneration:
                        logging.info("[book_explore_index] stale generation during batch, abort")
                        return
                    except Exception as err:
                        logging.error(
                            "[book_explore_index] index book failed book_id=%s: %s",
                            book_id, _sanitize_error(err),
                        )
                        with self._lock:
                            self._record_failure_locked(book_id, err)
                        continue
                    if outcome == "missing":
                        self._drop_missing_book(session, book_id)
                        continue
                    if outcome == "inserted":
                        new_meta_count += 1
                    self._record_success_locked(book_id)
                    with self._lock:
                        self._pending_count = max(0, self._pending_count - 1)
                        self._indexed = min(self._total, self._indexed + (1 if outcome == "inserted" else 0))
                        self._touch_updated_locked()
            finally:
                elapsed = time.monotonic() - batch_started
                with self._lock:
                    self._record_batch_sample_locked(processed, elapsed)
                    self._failed_count = len(self._failed_ids)
                    snapshot = self._snapshot_locked()
                progress = int(round(snapshot["progress"]))
                self._update_build_task(progress, snapshot)
                logging.debug(
                    "[book_explore_index] batch=%s processed=%s overall=%s/%s inserted=%s elapsed_ms=%s "
                    "indexed=%s pending=%s failed=%s rate=%s eta=%s",
                    batch_index, processed, processed_overall, total_pending, new_meta_count,
                    int(elapsed * 1000), snapshot["indexed"], snapshot["pending"],
                    snapshot["failed"], snapshot["rate"], snapshot["eta_seconds"],
                )
                batch_index += 1
            if start + BATCH_SIZE < total_pending and not self._should_halt():
                time.sleep(BATCH_SLEEP_SECONDS)

        with self._lock:
            if self._halt_requested or not self._is_enabled() or not self._fts_available:
                self._rebuild_in_progress = False
                return
            self._failed_count = len(self._failed_ids)
            self._rebuild_in_progress = False
            self._rebuild_generation = None
            if self._failed_ids:
                self._state = "retrying"
                self._pending_count = max(self._pending_count, self._failed_count)
            else:
                self._state = "ready"
                self._pending_count = 0
                self._last_error = ""
            self._touch_updated_locked()
            snapshot = self._snapshot_locked()
        self._update_build_task(int(round(snapshot["progress"])), snapshot)
        self._finish_build_task()

    def _process_incremental(self, session, queued):
        BackgroundServiceInstance = BackgroundService()
        for index, book_id in enumerate(queued):
            if self._should_halt():
                return
            with self._lock:
                generation = self._generation
            title = self._book_title(book_id)
            task = BackgroundServiceInstance.add_task(
                BackgroundTask.SERVICE_TYPE_BOOK_EXPLORE_INDEX,
                f"更新书籍索引：{title}",
                book_id=book_id,
            )
            task_id = task.id if task is not None else None
            if not self._book_exists(book_id):
                self._drop_missing_book(session, book_id)
                if task_id:
                    BackgroundServiceInstance.complete_task(task_id)
                continue
            try:
                outcome = self._index_one(session, book_id, generation)
                if outcome == "missing":
                    self._drop_missing_book(session, book_id)
                    if task_id:
                        BackgroundServiceInstance.complete_task(task_id)
                    continue
                self._record_success_locked(book_id)
                with self._lock:
                    if outcome == "inserted":
                        self._total = max(self._total, self._indexed + 1)
                        self._indexed += 1
                    self._pending_count = max(0, self._pending_count - 1)
                    self._touch_updated_locked()
                if task_id:
                    BackgroundServiceInstance.complete_task(task_id)
                logging.debug("[book_explore_index] incremental indexed book_id=%s outcome=%s", book_id, outcome)
            except StaleGeneration:
                if task_id:
                    BackgroundServiceInstance.cancel_task(task_id)
                logging.info("[book_explore_index] stale generation in incremental, abort")
                return
            except Exception as err:
                logging.error(
                    "[book_explore_index] incremental index failed book_id=%s: %s",
                    book_id, _sanitize_error(err),
                )
                with self._lock:
                    self._record_failure_locked(book_id, err)
                if task_id:
                    BackgroundServiceInstance.complete_task(task_id, error_message=_sanitize_error(err))

    def _book_title(self, book_id):
        if self._library is None:
            return str(book_id)
        getter = getattr(self._library, "field_for", None)
        if not callable(getter):
            return str(book_id)
        try:
            lock = self._db_lock
            if lock is not None:
                with lock:
                    title = getter("title", book_id)
            else:
                title = getter("title", book_id)
            return str(title or "").strip() or str(book_id)
        except Exception:
            return str(book_id)

    def _drop_missing_book(self, session, book_id):
        had_meta = self._cleanup_missing_book(session, book_id)
        self._record_success_locked(book_id)
        with self._lock:
            self._total = max(0, self._total - 1)
            if had_meta:
                self._indexed = max(0, self._indexed - 1)
            self._pending_count = max(0, self._pending_count - 1)
            self._touch_updated_locked()

    def _cleanup_missing_book(self, session, book_id):
        try:
            had_meta = (
                session.query(BookExploreIndexMeta)
                .filter(BookExploreIndexMeta.book_id == book_id)
                .count()
                > 0
            )
            session.query(BookExploreIndexMeta).filter(
                BookExploreIndexMeta.book_id == book_id
            ).delete(synchronize_session=False)
            self._delete_fts_rows(session, [book_id])
            session.commit()
            logging.info("[book_explore_index] cleaned missing book_id=%s had_meta=%s", book_id, had_meta)
            return had_meta
        except Exception as err:
            session.rollback()
            logging.warning("[book_explore_index] cleanup missing book_id=%s failed: %s", book_id, err)
            return False

    def _index_one(self, session, book_id, generation, source_modified=None):
        raw_book = self._read_book_raw(book_id)
        if not raw_book:
            if not self._book_exists(book_id):
                return "missing"
            raise RuntimeError("book metadata unavailable")
        if not self._book_exists(book_id):
            return "missing"

        title_text = html_to_text(raw_book.get("title") or "")[:INDEX_TEXT_LIMIT]
        catalog_text = html_to_text(raw_book.get(CALIBRE_COLUMN_CATALOG) or "")[:INDEX_TEXT_LIMIT]
        comments_text = strip_ad_text(html_to_text(raw_book.get("comments") or ""))[:INDEX_TEXT_LIMIT]
        content_stamp = hashlib.sha1(
            (title_text + "\n" + catalog_text + "\n" + comments_text).encode("utf-8")
        ).hexdigest()

        if source_modified is None:
            source_modified = self._source_modified_map([book_id]).get(book_id, "")

        existing = session.query(BookExploreIndexMeta).filter_by(book_id=book_id).one_or_none()
        now_str = self._now_str()
        if existing is not None and existing.content_stamp == content_stamp:
            self._update_meta_only(session, existing, source_modified, now_str, generation)
            return "updated"

        title_tokens = BookExploreService.tokenize_for_index(title_text, limit=MAX_INDEX_TERMS)
        catalog_tokens = BookExploreService.tokenize_for_index(catalog_text, limit=MAX_INDEX_TERMS)
        comments_tokens = BookExploreService.tokenize_for_index(comments_text, limit=MAX_INDEX_TERMS)
        inserted = self._write_fts_and_meta(
            session,
            book_id,
            " ".join(title_tokens),
            " ".join(catalog_tokens),
            " ".join(comments_tokens),
            content_stamp,
            source_modified,
            now_str,
            generation,
        )
        return "inserted" if inserted else "rewritten"

    def _update_meta_only(self, session, row, source_modified, now_str, generation):
        for attempt in range(len(BUSY_RETRY_DELAYS) + 1):
            try:
                row.source_modified = source_modified
                row.indexed_at = now_str
                with self._lock:
                    if generation != self._generation:
                        session.rollback()
                        raise StaleGeneration()
                session.commit()
                return
            except StaleGeneration:
                raise
            except OperationalError as err:
                session.rollback()
                if self._is_busy_error(err) and attempt < len(BUSY_RETRY_DELAYS):
                    delay = BUSY_RETRY_DELAYS[attempt]
                    logging.warning("[book_explore_index] sqlite busy updating meta, retry in %ss", delay)
                    time.sleep(delay)
                    row = session.query(BookExploreIndexMeta).filter_by(book_id=row.book_id).one_or_none()
                    if row is None:
                        raise
                    continue
                raise

    @staticmethod
    def _is_busy_error(err):
        return "locked" in str(err).lower() or "busy" in str(err).lower()

    def _write_fts_and_meta(
        self, session, book_id, title_tokens, catalog_tokens, comments_tokens,
        content_stamp, source_modified, now_str, generation,
    ):
        for attempt in range(len(BUSY_RETRY_DELAYS) + 1):
            try:
                with self._lock:
                    if generation != self._generation:
                        raise StaleGeneration()
                session.execute(text("DELETE FROM book_explore_fts WHERE rowid = :id"), {"id": book_id})
                session.execute(
                    text(
                        "INSERT INTO book_explore_fts(rowid, title, catalog, comments) "
                        "VALUES (:id, :title, :catalog, :comments)"
                    ),
                    {
                        "id": book_id,
                        "title": title_tokens,
                        "catalog": catalog_tokens,
                        "comments": comments_tokens,
                    },
                )
                row = session.query(BookExploreIndexMeta).filter_by(book_id=book_id).one_or_none()
                inserted = row is None
                if row is None:
                    row = BookExploreIndexMeta(book_id=book_id)
                    session.add(row)
                row.content_stamp = content_stamp
                row.source_modified = source_modified
                row.indexed_at = now_str
                with self._lock:
                    if generation != self._generation:
                        session.rollback()
                        raise StaleGeneration()
                session.commit()
                return inserted
            except StaleGeneration:
                raise
            except OperationalError as err:
                session.rollback()
                if self._is_busy_error(err) and attempt < len(BUSY_RETRY_DELAYS):
                    delay = BUSY_RETRY_DELAYS[attempt]
                    logging.warning("[book_explore_index] sqlite busy writing index, retry in %ss", delay)
                    time.sleep(delay)
                    continue
                raise

    def _should_halt(self):
        with self._lock:
            return (
                self._halt_requested
                or not self._is_enabled()
                or not self._fts_available
            )

    def _record_failure_locked(self, book_id, err):
        self._failed_ids.add(book_id)
        self._failure_counts[book_id] = self._failure_counts.get(book_id, 0) + 1
        self._failed_count = len(self._failed_ids)
        self._last_error = _sanitize_error(err)
        self._touch_updated_locked()

    def _record_success_locked(self, book_id):
        if book_id in self._failed_ids:
            self._failed_ids.discard(book_id)
        self._failure_counts.pop(book_id, None)
        self._failed_count = len(self._failed_ids)

    def _start_build_task_if_needed(self):
        with self._lock:
            if self._full_task_id is not None:
                return
        task = BackgroundService().add_task(
            BackgroundTask.SERVICE_TYPE_BOOK_EXPLORE_INDEX,
            "书籍探索索引",
            0,
        )
        if task is not None:
            with self._lock:
                if self._full_task_id is None:
                    self._full_task_id = task.id

    def _update_build_task(self, progress, snapshot):
        task_id = self._full_task_id
        if task_id is None:
            return
        progress_data = {
            "total": snapshot["total"],
            "done": snapshot["indexed"],
            "indexed": snapshot["indexed"],
            "pending": snapshot["pending"],
            "failed": snapshot["failed"],
            "eta_seconds": snapshot["eta_seconds"],
            "elapsed_seconds": snapshot["elapsed_seconds"],
            "rate": snapshot["rate"],
        }
        BackgroundService().update_progress(
            task_id=task_id,
            progress=max(0, min(100, progress)),
            progress_data=progress_data,
        )

    def _finish_build_task(self, error_message=None):
        with self._lock:
            task_id = self._full_task_id
            self._full_task_id = None
        if task_id is None:
            return
        try:
            BackgroundService().complete_task(task_id, error_message=error_message)
        except Exception as err:
            logging.warning("[book_explore_index] finish build task failed: %s", err)

    def _request_worker_halt(self, wait_seconds):
        with self._lock:
            worker = self._worker
            if worker is None or not worker.is_alive():
                self._worker = None
                self._halt_requested = False
                self._halted_event.set()
                return True
            self._halted_event.clear()
            self._halt_requested = True
            self._cond.notify_all()
        started = time.monotonic()
        signaled = self._halted_event.wait(wait_seconds)
        if not signaled:
            with self._lock:
                self._halt_requested = False
                self._cond.notify_all()
            logging.warning("[book_explore_index] worker halt timed out after %.1fs", wait_seconds)
            return False
        remaining = max(0.05, wait_seconds - (time.monotonic() - started))
        worker.join(timeout=remaining)
        with self._lock:
            self._halt_requested = False
            self._cond.notify_all()
        if worker.is_alive():
            logging.warning("[book_explore_index] worker still alive after halt wait")
            return False
        return True

    def _clear_index_tables(self, session):
        fts_count = 0
        meta_count = 0
        if self._fts_available:
            try:
                fts_count = int(session.execute(text(_FTS_SEARCH_SQL)).scalar() or 0)
            except Exception:
                fts_count = 0
        try:
            meta_count = int(session.query(BookExploreIndexMeta).count())
        except Exception:
            meta_count = 0
        if self._fts_available:
            session.execute(text("DELETE FROM book_explore_fts"))
        session.query(BookExploreIndexMeta).delete(synchronize_session=False)
        session.commit()
        return fts_count, meta_count

    def rebuild(self):
        if not self._is_enabled():
            raise IndexMaintenanceError("params.invalid", "请先启用书名、目录及简介索引")
        if not self._fts_available:
            raise IndexMaintenanceError("params.invalid", "当前环境不支持分词索引（FTS5 不可用）")
        if self._session_factory is None:
            raise IndexMaintenanceError("internal", "服务内部错误，请稍后重试")
        with self._maintenance_lock:
            with self._lock:
                if (
                    self._rebuild_in_progress
                    and self._state == "building"
                    and self._rebuild_generation == self._generation
                ):
                    logging.info("[book_explore_index] rebuild already running, idempotent return")
                    return {"state": "building", "available": False}
            started = time.monotonic()
            if not self._request_worker_halt(HALT_WAIT_SECONDS):
                raise IndexMaintenanceError("busy", "服务繁忙，请稍后重试")
            session = self._make_session()
            if session is None:
                raise IndexMaintenanceError("internal", "服务内部错误，请稍后重试")
            try:
                fts_count, meta_count = self._clear_index_tables(session)
            except Exception as err:
                session.rollback()
                logging.exception("[book_explore_index] rebuild clear failed: %s", err)
                raise IndexMaintenanceError("internal", "服务内部错误，请稍后重试")
            finally:
                self._release_session(session)
            with self._lock:
                self._generation += 1
                self._index_version += 1
                self._queue_ids.clear()
                self._failed_ids.clear()
                self._failure_counts.clear()
                self._total = 0
                self._indexed = 0
                self._pending_count = 0
                self._failed_count = 0
                self._last_error = ""
                self._reset_run_timing_locked()
                self._state = "building"
                self._needs_reconcile = True
                self._include_degraded = False
                self._rebuild_in_progress = True
                self._rebuild_generation = self._generation
                self._halt_requested = False
                self._halted_event.clear()
                self._touch_updated_locked()
                self._ensure_worker_locked()
                self._cond.notify_all()
            logging.info(
                "[book_explore_index] rebuild done actor=admin wait_ms=%s fts_rows=%s meta_rows=%s",
                int((time.monotonic() - started) * 1000), fts_count, meta_count,
            )
            return {"state": "building", "available": False}

    def clear(self):
        if self._session_factory is None:
            raise IndexMaintenanceError("internal", "服务内部错误，请稍后重试")
        with self._maintenance_lock:
            started = time.monotonic()
            if not self._request_worker_halt(HALT_WAIT_SECONDS):
                raise IndexMaintenanceError("busy", "服务繁忙，请稍后重试")
            session = self._make_session()
            if session is None:
                raise IndexMaintenanceError("internal", "服务内部错误，请稍后重试")
            try:
                fts_count, meta_count = self._clear_index_tables(session)
            except Exception as err:
                session.rollback()
                logging.exception("[book_explore_index] clear failed: %s", err)
                raise IndexMaintenanceError("internal", "服务内部错误，请稍后重试")
            finally:
                self._release_session(session)
            with self._lock:
                self._generation += 1
                self._index_version += 1
                self._queue_ids.clear()
                self._failed_ids.clear()
                self._failure_counts.clear()
                self._needs_reconcile = False
                self._include_degraded = False
                self._rebuild_in_progress = False
                self._rebuild_generation = None
                self._total = 0
                self._indexed = 0
                self._pending_count = 0
                self._failed_count = 0
                self._last_error = ""
                self._state = "disabled"
                self._run_started_at = None
                self._batch_samples.clear()
                self._halt_requested = False
                self._halted_event.set()
                self._touch_updated_locked()
            self._finish_build_task()
            persist_error = ""
            try:
                from webserver.base.setting_saver import SettingsSaver
                result = SettingsSaver().save_partial({"ENABLE_BOOK_EXPLORE_INDEX": False})
                if result.get("err") != "ok":
                    persist_error = result.get("msg") or str(result.get("err"))
                    logging.error("[book_explore_index] clear persist setting failed: %s", persist_error)
            except Exception as err:
                persist_error = str(err)
                logging.exception("[book_explore_index] clear persist setting crashed: %s", err)
            with self._lock:
                self._state = "disabled"
                self._touch_updated_locked()
            logging.info(
                "[book_explore_index] clear done actor=admin wait_ms=%s fts_rows=%s meta_rows=%s persist_error=%s",
                int((time.monotonic() - started) * 1000), fts_count, meta_count, persist_error,
            )
            return {"state": "disabled", "available": False}
