import json
import logging
import os
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from webserver import loader
from webserver.epub_extension.errors import ExtensionError
from webserver.epub_extension.models import RevisionBuildInput, RevisionOptions
from webserver.epub_extension.revision_builder import EpubRevisionBuilder, file_sha256
from webserver.epub_extension.revisions import RevisionParser, rule_pattern
from webserver.models import ReadingRecord

from . import audit
from .background_service import BackgroundService, BackgroundTask
from .epub_annotation_source import note_quote_text
from .epub_variant_service import EpubVariantService, VariantStore, file_stamp, utc_now

CONF = loader.get_settings()
logger = logging.getLogger(__name__)

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_ROLLED_BACK = "rolled_back"
STATUS_INTERRUPTED = "interrupted"
STATUS_BACKUP_EXPIRED = "backup_expired"


def new_revision_id(now: datetime | None = None) -> str:
    moment = now or datetime.now()
    sequence = int(time.time() * 1000) % 10000
    return f"{moment.strftime('%Y%m%d')}-{sequence:04d}-{random.randint(0, 0xFFFFFF):06x}"


class RevisionStore:
    def __init__(
        self,
        root: Path | str | None = None,
        backup_root: Path | str | None = None,
        keep: int | None = None,
        work_root: Path | str | None = None,
    ):
        variant = VariantStore()
        self.root = Path(root or variant.root / ".revisions")
        self.backup_root = Path(
            backup_root or CONF.get("EPUB_REVISION_BACKUP_DIR") or "/data/epub-revision-backups"
        )
        self.work_root = Path(work_root) if work_root else self.root.parent / ".work"
        self.keep = int(keep if keep is not None else CONF.get("EPUB_REVISION_KEEP_BACKUPS", 3))

    def work_dir(self, book_id: int, revision_id: str) -> Path:
        return self.work_root / str(int(book_id)) / f"rev-{revision_id}"

    def log_dir(self, book_id: int) -> Path:
        return self.root / str(int(book_id))

    def log_path(self, book_id: int, revision_id: str) -> Path:
        return self.log_dir(book_id) / f"{revision_id}.json"

    def backup_dir(self, book_id: int) -> Path:
        return self.backup_root / str(int(book_id))

    def backup_path(self, book_id: int, revision_id: str) -> Path:
        return self.backup_dir(book_id) / f"{revision_id}.epub"

    def write_log(self, book_id: int, revision_id: str, data: dict[str, Any]) -> None:
        directory = self.log_dir(book_id)
        directory.mkdir(parents=True, exist_ok=True)
        path = self.log_path(book_id, revision_id)
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def read_log(self, book_id: int, revision_id: str) -> dict[str, Any] | None:
        try:
            with self.log_path(book_id, revision_id).open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def list_logs(self, book_id: int) -> list[dict[str, Any]]:
        directory = self.log_dir(book_id)
        if not directory.is_dir():
            return []
        items = []
        for path in directory.glob("*.json"):
            state = self.read_log(book_id, path.stem)
            if state:
                items.append(state)
        items.sort(key=lambda item: item.get("startedAt") or "", reverse=True)
        return items

    def iter_logs(self):
        if not self.root.is_dir():
            return
        for directory in self.root.iterdir():
            if not directory.is_dir() or not directory.name.isdigit():
                continue
            book_id = int(directory.name)
            for path in directory.glob("*.json"):
                state = self.read_log(book_id, path.stem)
                if state:
                    yield book_id, state

    def _backup_order_key(self, book_id: int, path: Path) -> tuple[str, float, str]:
        state = self.read_log(book_id, path.stem) or {}
        started = str(state.get("startedAt") or "")
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        return started, mtime, path.name

    def prune_backups(self, book_id: int) -> None:
        directory = self.backup_dir(book_id)
        if not directory.is_dir():
            return
        backups = sorted(
            directory.glob("*.epub"),
            key=lambda item: self._backup_order_key(book_id, item),
            reverse=True,
        )
        for path in backups[self.keep:]:
            try:
                path.unlink()
            except OSError:
                continue
            state = self.read_log(book_id, path.stem)
            if state:
                state.update(status=STATUS_BACKUP_EXPIRED, updatedAt=utc_now())
                self.write_log(book_id, path.stem, state)


class EpubRevisionService:
    _running: dict[int, str] = {}
    _stage_cache: dict[tuple[int, str], tuple[str, int]] = {}
    _guard = threading.Lock()
    _locks: dict[int, threading.RLock] = {}
    _locks_guard = threading.Lock()
    _executor: ThreadPoolExecutor | None = None
    _executor_guard = threading.Lock()

    def __init__(self, db=None, store: RevisionStore | None = None, calibre_db=None):
        self._db = db
        self._owns_db = False
        self.store = store or RevisionStore()
        self.calibre_db = calibre_db

    @property
    def db(self):
        if self._db is None:
            self._db = ReadingRecord._session()
            self._owns_db = True
        return self._db

    def close(self) -> None:
        if self._owns_db and self._db is not None:
            self._db.close()
            self._db = None
            self._owns_db = False

    def lock_for(self, book_id: int) -> threading.RLock:
        with EpubRevisionService._locks_guard:
            return EpubRevisionService._locks.setdefault(int(book_id), threading.RLock())

    @classmethod
    def running_for(cls, book_id: int) -> str:
        with cls._guard:
            return cls._running.get(int(book_id), "")

    @classmethod
    def executor(cls) -> ThreadPoolExecutor:
        with cls._executor_guard:
            if cls._executor is None:
                cls._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="epub-revision")
            return cls._executor

    def submit(self, book_id: int, rules: Any, operator_id: int = 0, fmt: str = "EPUB", source_path=None) -> dict:
        self._ensure_enabled()
        rules = self._parse_rules(rules)
        book_id = int(book_id)
        with self.lock_for(book_id):
            self._ensure_idle(book_id)
            revision_id = new_revision_id()
            EpubRevisionService._running[book_id] = revision_id
        self._write_initial_log(book_id, revision_id, operator_id, fmt)
        task_id = self._start_background(book_id, revision_id)
        EpubRevisionService.executor().submit(
            self._run_apply, book_id, revision_id, rules, operator_id, fmt, source_path, task_id
        )
        audit.log_event(
            "revision.apply",
            operator_id=operator_id,
            book_id=book_id,
            result="queued",
            revision_id=revision_id,
        )
        return {"revisionId": revision_id, "bookId": book_id, "status": STATUS_RUNNING, "backgroundTaskId": task_id}

    def submit_rollback(self, book_id: int, revision_id: str, operator_id: int = 0) -> dict:
        self._ensure_enabled()
        book_id = int(book_id)
        with self.lock_for(book_id):
            self._ensure_idle(book_id)
            EpubRevisionService._running[book_id] = revision_id
        task_id = self._start_background(book_id, revision_id, rollback=True)
        EpubRevisionService.executor().submit(self._run_rollback, book_id, revision_id, operator_id, task_id)
        audit.log_event(
            "revision.rollback",
            operator_id=operator_id,
            book_id=book_id,
            result="queued",
            revision_id=revision_id,
        )
        return {"revisionId": revision_id, "bookId": book_id, "status": STATUS_RUNNING, "backgroundTaskId": task_id}

    def apply(self, book_id: int, rules: Any, operator_id: int = 0, fmt: str = "EPUB", source_path=None) -> dict:
        self._ensure_enabled()
        rules = self._parse_rules(rules)
        book_id = int(book_id)
        with self.lock_for(book_id):
            self._ensure_idle(book_id)
            revision_id = new_revision_id()
            EpubRevisionService._running[book_id] = revision_id
            try:
                task_id = self._start_background(book_id, revision_id)
                return self._apply_locked(book_id, revision_id, rules, operator_id, fmt, source_path, task_id)
            finally:
                EpubRevisionService._running.pop(book_id, None)

    def rollback(self, book_id: int, revision_id: str, operator_id: int = 0) -> dict:
        self._ensure_enabled()
        book_id = int(book_id)
        with self.lock_for(book_id):
            self._ensure_idle(book_id)
            EpubRevisionService._running[book_id] = revision_id
            try:
                task_id = self._start_background(book_id, revision_id, rollback=True)
                return self._rollback_locked(book_id, revision_id, operator_id, task_id)
            finally:
                EpubRevisionService._running.pop(book_id, None)

    def list_logs(self, book_id: int) -> list[dict[str, Any]]:
        return self.store.list_logs(int(book_id))

    def read_log(self, book_id: int, revision_id: str) -> dict[str, Any] | None:
        return self.store.read_log(int(book_id), revision_id)

    def reconcile_startup(self, calibre_db=None) -> dict[str, int]:
        reconciled = 0
        for book_id, state in self.store.iter_logs():
            if state.get("status") != STATUS_RUNNING:
                continue
            recovery = "unknown"
            path = self._format_path(calibre_db, book_id, state.get("format") or "EPUB")
            if path and path.is_file():
                sha = file_sha256(path)
                if sha == state.get("sourceSha256"):
                    recovery = "not_applied"
                elif sha == state.get("resultSha256"):
                    recovery = "applied"
            state.update(
                status=STATUS_INTERRUPTED,
                recovery=recovery,
                updatedAt=utc_now(),
                finishedAt=utc_now(),
            )
            self.store.write_log(book_id, state.get("revisionId") or "", state)
            reconciled += 1
            logger.warning(
                "[EPUB_REVISION] startup reconcile book_id=%s revision_id=%s recovery=%s",
                book_id,
                state.get("revisionId"),
                recovery,
            )
        return {"reconciled": reconciled}

    def _ensure_enabled(self) -> None:
        if not CONF.get("EPUB_REVISION_ENABLED", False):
            raise ExtensionError("revision.disabled", "原地修订功能未开启", 403)

    @staticmethod
    def _parse_rules(value: Any) -> list:
        from webserver.epub_extension.models import RevisionRule

        rules = value if isinstance(value, list) and all(isinstance(item, RevisionRule) for item in value) else RevisionParser().parse(value)
        if not rules:
            raise ExtensionError("revision.no_match", "没有可执行的修订规则", 422)
        if len(rules) > int(CONF.get("EPUB_REVISION_MAX_RULES", 200)):
            raise ExtensionError("revision.too_many_rules", "规则条数超过上限", 400)
        return sorted(rules, key=lambda item: (item.order, item.id))

    def _op_for(self, revision_id: str) -> str:
        return "revision"

    def _log_extra(self, book_id: int, revision_id: str, rules: list) -> dict[str, Any]:
        return {"affectedNotes": self._affected_notes(book_id, rules)}

    def _build_stage(
        self,
        book_id: int,
        revision_id: str,
        source: Path,
        output: Path,
        operator_id: int,
        report,
        rules: list,
    ) -> dict[str, Any]:
        result = EpubRevisionBuilder().build(
            RevisionBuildInput(
                source,
                output,
                rules,
                RevisionOptions(
                    book_id=book_id,
                    task_id=revision_id,
                    operator_id=operator_id,
                    max_matches=int(CONF.get("EPUB_REVISION_MAX_MATCHES", 50000)),
                    max_source_bytes=int(CONF.get("EPUB_VARIANT_MAX_MB", 500)) * 1024 * 1024,
                    progress_callback=report,
                ),
            )
        )
        return {
            "stats": result.stats.as_dict(),
            "issues": result.issues,
            "sha256": result.sha256,
            "size": result.size,
            "hits": result.stats.matches,
            "summary": {"chapters": result.stats.chapters, "matches": result.stats.matches},
        }

    def _after_apply(self, book_id: int, current: Path, log: dict[str, Any], outcome: dict[str, Any]) -> None:
        return None

    def _after_rollback(self, book_id: int, current: Path | None) -> None:
        return None

    @staticmethod
    def _source_unchanged(source: Path, recorded: dict[str, Any]) -> bool:
        if not recorded:
            return True
        return file_stamp(Path(source)) == recorded

    def _audit_apply(self, book_id: int, revision_id: str, operator_id: int, log: dict[str, Any], hits: int) -> None:
        audit.log_event(
            "revision.apply",
            operator_id=operator_id,
            book_id=book_id,
            result="ok",
            revision_id=revision_id,
            matches=hits,
            affected_notes=log.get("affectedNotes"),
        )

    def _ensure_idle(self, book_id: int) -> None:
        if EpubRevisionService._running.get(book_id):
            raise ExtensionError("revision.running", "同一本书已有修订在执行", 409)
        if book_id in EpubVariantService.active_book_ids():
            raise ExtensionError("variant.busy", "同一本书正在生成派生版本", 409)

    def _start_background(self, book_id: int, revision_id: str, rollback: bool = False) -> int:
        try:
            record = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_EPUB_REVISION,
                service_item=self._service_item(book_id, revision_id, "rollback" if rollback else "backup"),
                book_id=book_id,
                progress=0,
                progress_data={
                    "stage": "rollback" if rollback else "backup",
                    "revisionId": revision_id,
                    "bookId": book_id,
                },
            )
            return record.id if record else 0
        except Exception:
            logger.exception("[EPUB_REVISION] background register failed book_id=%s", book_id)
            return 0

    def _service_item(self, book_id: int, revision_id: str, stage: str) -> str:
        labels = {
            "backup": "备份原书",
            "rewrite": "改写正文",
            "verify": "校验产物",
            "apply": "覆盖原书",
            "rollback": "回滚修订",
            "done": "修订完成",
            "failed": "修订失败",
        }
        return f"书籍 {book_id} 原地修订 · {labels.get(stage, stage)} · {revision_id}"

    def _progress(self, task_id: int, book_id: int, revision_id: str, stage: str, progress: int, **data) -> None:
        self._record_stage(book_id, revision_id, stage, progress)
        if not task_id:
            return
        try:
            BackgroundService().update_progress(
                task_id,
                progress,
                progress_data={"stage": stage, "revisionId": revision_id, "bookId": book_id, **data},
                service_item=self._service_item(book_id, revision_id, stage),
            )
        except Exception:
            logger.debug("[EPUB_REVISION] progress failed task=%s", task_id, exc_info=True)

    def _record_stage(self, book_id: int, revision_id: str, stage: str, progress: int) -> None:
        if not revision_id:
            return
        key = (int(book_id), revision_id)
        last = EpubRevisionService._stage_cache.get(key)
        if last and last[0] == stage and progress - last[1] < 20:
            return
        EpubRevisionService._stage_cache[key] = (stage, int(progress))
        log = self.store.read_log(book_id, revision_id)
        if not log:
            return
        log.update(stage=stage, progress=int(progress), stageAt=utc_now())
        try:
            self.store.write_log(book_id, revision_id, log)
        except OSError:
            logger.debug("[EPUB_REVISION] stage log failed revision_id=%s", revision_id, exc_info=True)

    def _finish_background(self, task_id: int, book_id: int, revision_id: str, state: dict[str, Any]) -> None:
        EpubRevisionService._stage_cache.pop((int(book_id), revision_id), None)
        if not task_id:
            return
        try:
            service = BackgroundService()
            if state.get("status") == STATUS_SUCCEEDED or state.get("status") == STATUS_ROLLED_BACK:
                stats = state.get("stats") or {}
                service.update_progress(
                    task_id,
                    100,
                    progress_data={
                        "stage": "done",
                        "revisionId": revision_id,
                        "bookId": book_id,
                        "stats": stats,
                    },
                    service_item=self._service_item(book_id, revision_id, "done"),
                )
                service.complete_task(task_id)
            else:
                error = (state.get("error") or {}).get("message", "修订失败")
                service.update_progress(
                    task_id,
                    0,
                    progress_data={"stage": "failed", "revisionId": revision_id, "error": error},
                    service_item=self._service_item(book_id, revision_id, "failed"),
                    error_message=error,
                )
        except Exception:
            logger.exception("[EPUB_REVISION] background finish failed task=%s", task_id)

    def _run_apply(self, book_id, revision_id, rules, operator_id, fmt, source_path, task_id) -> None:
        try:
            with self.lock_for(book_id):
                self._apply_locked(book_id, revision_id, rules, operator_id, fmt, source_path, task_id)
        except Exception:
            logger.exception("[EPUB_REVISION] async apply failed book_id=%s revision_id=%s", book_id, revision_id)
        finally:
            with EpubRevisionService._guard:
                if EpubRevisionService._running.get(book_id) == revision_id:
                    EpubRevisionService._running.pop(book_id, None)

    def _run_rollback(self, book_id, revision_id, operator_id, task_id) -> None:
        try:
            with self.lock_for(book_id):
                self._rollback_locked(book_id, revision_id, operator_id, task_id)
        except ExtensionError as exc:
            self._finish_background(
                task_id,
                book_id,
                revision_id,
                {"status": STATUS_FAILED, "error": {"code": exc.code, "message": exc.message}},
            )
        except Exception:
            logger.exception("[EPUB_REVISION] async rollback failed book_id=%s revision_id=%s", book_id, revision_id)
        finally:
            with EpubRevisionService._guard:
                if EpubRevisionService._running.get(book_id) == revision_id:
                    EpubRevisionService._running.pop(book_id, None)

    def _initial_log(self, book_id: int, revision_id: str, operator_id: int, fmt: str) -> dict[str, Any]:
        return {
            "revisionId": revision_id,
            "bookId": book_id,
            "format": fmt.upper(),
            "operatorId": operator_id,
            "op": self._op_for(revision_id),
            "status": STATUS_RUNNING,
            "rules": [],
            "startedAt": utc_now(),
        }

    def _write_initial_log(
        self, book_id: int, revision_id: str, operator_id: int, fmt: str, extra: dict[str, Any] | None = None
    ) -> None:
        log = self._initial_log(book_id, revision_id, operator_id, fmt)
        if extra:
            log.update(extra)
        try:
            self.store.write_log(book_id, revision_id, log)
        except OSError:
            logger.warning(
                "[EPUB_REVISION] initial log failed book_id=%s revision_id=%s",
                book_id,
                revision_id,
                exc_info=True,
            )

    def _apply_locked(self, book_id, revision_id, rules, operator_id, fmt, source_path, task_id) -> dict:
        started = time.monotonic()
        base_log = self._initial_log(book_id, revision_id, operator_id, fmt)
        try:
            rules_parsed = self._parse_rules(rules)
            base_log["rules"] = [rule.__dict__ for rule in rules_parsed]
            source = Path(source_path) if source_path else self._format_path(self.calibre_db, book_id, fmt)
            if not source or not Path(source).is_file():
                raise ExtensionError("book.no_epub", "没有 EPUB 格式", 404)
            source = Path(source)
        except ExtensionError as exc:
            return self._fail_log(book_id, revision_id, base_log, exc.code, exc.message, task_id)
        log = base_log
        log["sourcePath"] = str(source)
        self.store.write_log(book_id, revision_id, log)
        self._progress(task_id, book_id, revision_id, "backup", 5)
        backup = self.store.backup_path(book_id, revision_id)
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, backup)
        except OSError as exc:
            return self._fail_log(book_id, revision_id, log, "revision.backup_failed", str(exc), task_id)
        source_sha = file_sha256(backup)
        log.update(
            sourceSha256=source_sha,
            sourceStamp=file_stamp(source),
            backupFile=str(backup.relative_to(self.store.backup_root)),
        )
        log.update(self._log_extra(book_id, revision_id, rules_parsed))
        self.store.write_log(book_id, revision_id, log)
        work = self.store.work_dir(book_id, revision_id)
        work.mkdir(parents=True, exist_ok=True)
        output = work / "revised.epub"
        timeout = int(CONF.get("EPUB_REVISION_TASK_TIMEOUT_SEC", 3600))

        def report(stage: str, progress: int, data: dict | None = None) -> None:
            if time.monotonic() - started > timeout:
                raise ExtensionError("revision.timeout", "修订任务超过时限", 500)
            self._progress(task_id, book_id, revision_id, stage, progress, **(data or {}))

        try:
            outcome = self._build_stage(book_id, revision_id, source, output, operator_id, report, rules_parsed)
        except ExtensionError as exc:
            shutil.rmtree(work, ignore_errors=True)
            return self._fail_log(book_id, revision_id, log, exc.code, exc.message, task_id)
        except Exception as exc:
            shutil.rmtree(work, ignore_errors=True)
            logger.exception("[EPUB_REVISION] build failed book_id=%s revision_id=%s", book_id, revision_id)
            return self._fail_log(book_id, revision_id, log, "revision.apply_failed", str(exc), task_id)
        log.update(
            stats=outcome.get("stats") or {},
            issues=outcome.get("issues") or [],
            resultSha256=outcome["sha256"],
            resultPath=str(source),
            resultSize=outcome["size"],
        )
        if outcome.get("summary"):
            log["summary"] = outcome["summary"]
        hits = int(outcome.get("hits") or 0)
        self._progress(task_id, book_id, revision_id, "apply", 90, hits=hits)
        if not self._source_unchanged(source, log.get("sourceStamp") or {}):
            shutil.rmtree(work, ignore_errors=True)
            return self._fail_log(
                book_id, revision_id, log, "revision.source_changed", "构建期间原书被改动，已中止写回", task_id
            )
        try:
            self._overwrite(book_id, fmt, output, source)
        except Exception as exc:
            shutil.rmtree(work, ignore_errors=True)
            self._restore(book_id, fmt, backup, source)
            return self._fail_log(book_id, revision_id, log, "revision.apply_failed", str(exc), task_id)
        shutil.rmtree(work, ignore_errors=True)
        current = self._format_path(self.calibre_db, book_id, fmt) or source
        current_sha = file_sha256(Path(current)) if Path(current).is_file() else ""
        if current_sha != outcome["sha256"]:
            self._restore(book_id, fmt, backup, source)
            return self._fail_log(
                book_id, revision_id, log, "revision.verify_failed", "覆盖后哈希不一致，已回填备份", task_id
            )
        log.update(
            status=STATUS_SUCCEEDED,
            finishedAt=utc_now(),
            updatedAt=utc_now(),
            durationMs=int((time.monotonic() - started) * 1000),
        )
        self.store.write_log(book_id, revision_id, log)
        try:
            self._after_apply(book_id, Path(current), log, outcome)
        except Exception:
            logger.exception("[EPUB_REVISION] after apply failed book_id=%s revision_id=%s", book_id, revision_id)
        self.store.prune_backups(book_id)
        self._refresh_cache()
        self._progress(task_id, book_id, revision_id, "done", 100, hits=hits)
        self._finish_background(task_id, book_id, revision_id, log)
        self._audit_apply(book_id, revision_id, operator_id, log, hits)
        logger.info(
            "[EPUB_REVISION] revision_id=%s book_id=%s op=%s stage=done hits=%s elapsed_ms=%s",
            revision_id,
            book_id,
            log.get("op"),
            hits,
            log.get("durationMs"),
        )
        return log

    def _rollback_locked(self, book_id: int, revision_id: str, operator_id: int, task_id: int) -> dict:
        log = self.store.read_log(book_id, revision_id)
        if not log:
            raise ExtensionError("revision.not_found", "修订记录不存在", 404)
        if log.get("status") != STATUS_SUCCEEDED:
            raise ExtensionError("revision.not_rollbackable", "该修订当前不可回滚", 409)
        backup = self.store.backup_path(book_id, revision_id)
        if not backup.is_file():
            raise ExtensionError("revision.not_rollbackable", "备份已清理，无法回滚", 409)
        if log.get("sourceSha256") and file_sha256(backup) != log.get("sourceSha256"):
            raise ExtensionError("revision.not_rollbackable", "备份哈希与记录不一致", 409)
        fmt = log.get("format") or "EPUB"
        self._progress(task_id, book_id, revision_id, "rollback", 40)
        try:
            self._overwrite(book_id, fmt, backup, None)
        except Exception as exc:
            logger.exception("[EPUB_REVISION] rollback failed book_id=%s revision_id=%s", book_id, revision_id)
            raise ExtensionError("revision.apply_failed", f"回滚失败: {exc}", 500) from exc
        current = self._format_path(self.calibre_db, book_id, fmt)
        if log.get("sourceSha256"):
            if not current or not current.is_file() or file_sha256(current) != log.get("sourceSha256"):
                raise ExtensionError("revision.verify_failed", "回滚后哈希不一致", 500)
        log.update(
            status=STATUS_ROLLED_BACK,
            rolledBackAt=utc_now(),
            rollbackOperatorId=operator_id,
            updatedAt=utc_now(),
        )
        self.store.write_log(book_id, revision_id, log)
        self._refresh_cache()
        try:
            self._after_rollback(book_id, current)
        except Exception:
            logger.exception("[EPUB_REVISION] after rollback failed book_id=%s revision_id=%s", book_id, revision_id)
        self._progress(task_id, book_id, revision_id, "done", 100)
        self._finish_background(task_id, book_id, revision_id, log)
        audit.log_event(
            "revision.rollback",
            operator_id=operator_id,
            book_id=book_id,
            result="ok",
            revision_id=revision_id,
        )
        return log

    def _fail_log(self, book_id, revision_id, log, code, message, task_id) -> dict:
        log.update(
            status=STATUS_FAILED,
            error={"code": code, "message": message},
            finishedAt=utc_now(),
            updatedAt=utc_now(),
        )
        self.store.write_log(book_id, revision_id, log)
        self._finish_background(task_id, book_id, revision_id, log)
        audit.log_event(
            "revision.apply",
            operator_id=log.get("operatorId") or 0,
            book_id=book_id,
            result="failed",
            revision_id=revision_id,
            error=code,
        )
        raise ExtensionError(
            code,
            message,
            500 if code in {"revision.apply_failed", "revision.verify_failed", "revision.backup_failed", "revision.timeout"} else 422,
        )

    def _overwrite(self, book_id: int, fmt: str, new_file: Path, source: Path | None) -> None:
        if self.calibre_db is not None:
            with new_file.open("rb") as handle:
                self.calibre_db.add_format(book_id, fmt.upper(), handle, index_is_id=True, replace=True, notify=False)
            return
        target = source or new_file
        shutil.copy2(new_file, target)

    def _restore(self, book_id: int, fmt: str, backup: Path, source: Path | None) -> None:
        try:
            self._overwrite(book_id, fmt, backup, source)
        except Exception:
            logger.exception("[EPUB_REVISION] restore backup failed book_id=%s", book_id)

    @staticmethod
    def _format_path(calibre_db, book_id: int, fmt: str) -> Path | None:
        if calibre_db is None:
            return None
        try:
            if hasattr(calibre_db, "get_data_as_dict"):
                books = calibre_db.get_data_as_dict(ids=[int(book_id)])
                candidate = books[0].get(f"fmt_{str(fmt).lower()}") if books else None
                return Path(str(candidate)) if candidate else None
            abspath = getattr(calibre_db, "format_abspath", None)
            if abspath is None:
                return None
            candidate = abspath(int(book_id), str(fmt).upper())
            return Path(str(candidate)) if candidate else None
        except Exception:
            return None

    def _affected_notes(self, book_id: int, rules) -> int:
        patterns = [rule_pattern(rule) for rule in rules]
        if not patterns:
            return 0
        try:
            rows = (
                self.db.query(ReadingRecord)
                .filter(
                    ReadingRecord.kind == ReadingRecord.KIND_NOTES,
                    ReadingRecord.book_id == int(book_id),
                    ReadingRecord.deleted_at.is_(None),
                )
                .all()
            )
            count = 0
            for row in rows:
                payload = row.payload or {}
                text = " ".join(
                    filter(
                        None,
                        [note_quote_text(payload), str(payload.get("text") or ""), str(payload.get("note") or "")],
                    )
                )
                if any(pattern.search(text) for pattern in patterns):
                    count += 1
            return count
        except Exception:
            logger.warning("[EPUB_REVISION] affected notes query failed book_id=%s", book_id, exc_info=True)
            return 0
        finally:
            self.close()

    @staticmethod
    def _refresh_cache() -> None:
        try:
            from webserver.services.calibre_cache_clean import get_cache_clean_service

            get_cache_clean_service().clear_calibre_cache()
        except Exception:
            logger.debug("[EPUB_REVISION] refresh calibre cache failed", exc_info=True)


def install_revision_recovery(calibre_db=None) -> dict[str, int]:
    if not CONF.get("EPUB_REVISION_ENABLED", False):
        return {"reconciled": 0}
    try:
        return EpubRevisionService(calibre_db=calibre_db).reconcile_startup(calibre_db)
    except Exception:
        logger.exception("[EPUB_REVISION] startup recovery failed")
        return {"reconciled": 0}
