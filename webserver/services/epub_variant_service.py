import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from webserver import loader
from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.errors import ExtensionError
from webserver.epub_extension.models import BuildOptions
from webserver.models import ReadingRecord

from .background_service import BackgroundService, BackgroundTask
from .epub_annotation_source import EpubAnnotationSource

CONF = loader.get_settings()
logger = logging.getLogger(__name__)

STAGE_LABELS = {
    "queued": "排队等待",
    "collect": "读取批注与评论",
    "preflight": "检查原书结构",
    "render": "写入批注",
    "social": "组装社交内容",
    "pack": "打包 EPUB",
    "validate": "校验产物",
    "done": "生成完成",
    "failed": "生成失败",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class VariantStore:
    def __init__(self, root: Path | str | None = None, ttl_sec: int | None = None):
        self.root = Path(root or CONF.get("EPUB_VARIANT_DIR") or Path(CONF.get("CACHE_DIR", "/data/cache")) / "epub_variants")
        self.ttl_sec = int(ttl_sec if ttl_sec is not None else CONF.get("EPUB_VARIANT_TTL_SEC", 86400))

    def book_dir(self, book_id: int) -> Path:
        return self.root / str(int(book_id))

    def output_path(self, book_id: int) -> Path:
        return self.book_dir(book_id) / "variant.epub"

    def state_path(self, book_id: int) -> Path:
        return self.book_dir(book_id) / "variant.json"

    def read_state(self, book_id: int) -> dict[str, Any]:
        path = self.state_path(book_id)
        try:
            with path.open("r", encoding="utf-8") as handle:
                state = json.load(handle)
            if not isinstance(state, dict):
                return {}
            if self.expired(state):
                return {}
            return state
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def write_state(self, book_id: int, state: dict[str, Any]) -> None:
        directory = self.book_dir(book_id)
        directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        path = self.state_path(book_id)
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def expired(self, state: dict[str, Any]) -> bool:
        updated = state.get("updatedAt")
        if not updated:
            return True
        try:
            timestamp = datetime.fromisoformat(str(updated).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return True
        return time.time() - timestamp > self.ttl_sec

    def remove_book(self, book_id: int) -> None:
        shutil.rmtree(self.book_dir(book_id), ignore_errors=True)

    def cleanup(self, active_book_ids: set[int] | None = None) -> dict[str, int]:
        active = active_book_ids or set()
        scanned = removed = bytes_removed = 0
        if not self.root.exists():
            return {"scanned": 0, "removed": 0, "bytes": 0}
        for entry in self.root.iterdir():
            if not entry.is_dir() or not entry.name.isdigit():
                continue
            book_id = int(entry.name)
            if book_id in active:
                continue
            scanned += 1
            state = self.read_state(book_id)
            if state and not self.expired(state):
                continue
            try:
                size = sum(path.stat().st_size for path in entry.rglob("*") if path.is_file())
            except OSError:
                size = 0
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
            bytes_removed += size
        logger.info(
            "[EPUB_VARIANT_CLEANUP] scanned=%s removed=%s skipped_active=%s bytes=%s",
            scanned,
            removed,
            len(active),
            bytes_removed,
        )
        return {"scanned": scanned, "removed": removed, "bytes": bytes_removed}


class VariantCleaner:
    def __init__(self, store: VariantStore | None = None, interval_sec: int = 3600):
        self.store = store or VariantStore()
        self.interval_sec = interval_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="epub-variant-cleaner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_sec):
            try:
                self.store.cleanup()
            except Exception:
                logger.exception("[EPUB_VARIANT_CLEANUP] failed")


def install_cleaner() -> VariantCleaner | None:
    if not CONF.get("EPUB_VARIANT_CLEANUP_ENABLED", True):
        return None
    cleaner = VariantCleaner(interval_sec=int(CONF.get("EPUB_VARIANT_CLEAN_INTERVAL_SEC", 3600)))
    cleaner.start()
    return cleaner


class EpubVariantService:
    _shared_tasks: dict[int, dict[str, Any]] = {}
    _shared_guard = threading.Lock()
    _shared_locks: dict[int, threading.RLock] = {}
    _locks_guard = threading.Lock()

    def __init__(self, db=None, store: VariantStore | None = None, calibre_db=None):
        self._db = db
        self._owns_db = False
        self.calibre_db = calibre_db
        self.store = store or VariantStore()

    @property
    def _tasks(self) -> dict[int, dict[str, Any]]:
        with EpubVariantService._shared_guard:
            return EpubVariantService._shared_tasks

    @property
    def db(self):
        if self._db is None:
            self._db = ReadingRecord._session()
            self._owns_db = True
        return self._db

    def lock_for(self, book_id: int) -> threading.RLock:
        with EpubVariantService._locks_guard:
            return EpubVariantService._shared_locks.setdefault(int(book_id), threading.RLock())

    def get_state(self, book_id: int) -> dict[str, Any]:
        state = self.store.read_state(book_id)
        task = self._tasks.get(int(book_id))
        if task and task.get("status") in {"queued", "running"}:
            state = {**state, **self._public_task(task)}
        elif not state:
            return {"status": "not_found"}
        output = self.store.output_path(book_id)
        if state.get("status") == "succeeded" and not output.is_file():
            return {"status": "not_found"}
        background_id = (task or {}).get("backgroundTaskId")
        if background_id:
            background = BackgroundService().get_task(background_id)
            if background:
                state["backgroundTask"] = background
        return state

    def create_task(
        self,
        book_id: int,
        request: dict[str, Any] | None = None,
        *,
        source_path: str | Path | None = None,
        source_title: str = "",
        source_hash: str = "",
    ) -> dict[str, Any]:
        request = request or {}
        book_id = int(book_id)
        start_thread = False
        with self.lock_for(book_id):
            current = self._tasks.get(book_id)
            if current and current.get("status") in {"queued", "running"}:
                pending = current.get("pending")
                if pending:
                    pending["request"] = request
                    pending["merged"] = True
                else:
                    current["pending"] = {
                        "taskId": f"epubvar-{book_id}-{int(time.time() * 1000)}-q",
                        "request": request,
                        "sourcePath": source_path,
                        "sourceTitle": source_title,
                        "sourceHash": source_hash,
                    }
                return {**self._public_task(current), "merged": True, "queuePosition": 1}
            task = {
                "taskId": f"epubvar-{book_id}-{int(time.time() * 1000)}",
                "bookId": book_id,
                "status": "queued",
                "progress": 0,
                "createdAt": utc_now(),
                "updatedAt": utc_now(),
                "request": request,
                "sourcePath": source_path,
                "sourceTitle": source_title,
                "sourceHash": source_hash,
            }
            self._tasks[book_id] = task
            start_thread = True
        if start_thread:
            thread = threading.Thread(
                target=self._run_queue,
                args=(book_id, task["taskId"]),
                name=f"epub-variant-{book_id}",
                daemon=True,
            )
            thread.start()
        return self._public_task(task)

    @staticmethod
    def _public_task(task: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in task.items()
            if key not in {"request", "pending", "sourcePath", "sourceTitle", "sourceHash"}
        }

    def _background_started(self, task: dict[str, Any], book_id: int) -> None:
        if task.get("backgroundTaskId"):
            return
        try:
            background = BackgroundService()
            record = background.update_task(
                service_type=BackgroundTask.SERVICE_TYPE_EPUB_VARIANT,
                service_item=self._service_item(task, "queued"),
                book_id=book_id,
                progress=0,
                progress_data={"stage": "queued", "bookId": book_id, "done": 0, "total": 1},
            )
            if record:
                task["backgroundTaskId"] = record.id
        except Exception:
            logger.exception("[EPUB_VARIANT] register background task failed book_id=%s", book_id)

    def _report_progress(
        self,
        task: dict[str, Any],
        book_id: int,
        stage: str,
        progress: int,
        data: dict[str, Any] | None = None,
    ) -> None:
        progress = max(0, min(99 if stage != "done" else 100, int(progress)))
        task.update(stage=stage, progress=progress, updatedAt=utc_now())
        task_id = task.get("backgroundTaskId")
        if not task_id:
            return
        payload = {"stage": stage, "bookId": book_id, **(data or {})}
        try:
            BackgroundService().update_progress(
                task_id,
                progress,
                progress_data=payload,
                service_item=self._service_item(task, stage, payload),
            )
        except Exception:
            logger.debug("[EPUB_VARIANT] progress update failed task=%s", task_id, exc_info=True)

    def _service_item(self, task: dict[str, Any], stage: str, data: dict | None = None) -> str:
        title = str(task.get("sourceTitle") or task.get("bookId") or "")[:40]
        label = STAGE_LABELS.get(stage, stage)
        suffix = ""
        data = data or {}
        if stage == "render" and data.get("total"):
            suffix = f"（{data.get('done', 0)}/{data['total']} 章）"
        if stage == "done":
            stats = data.get("stats") or {}
            suffix = (
                f" · 批注 {stats.get('annotations', 0)}"
                f" · 漂流瓶 {stats.get('bottles', 0)}"
                f" · 评论 {stats.get('reviews', 0)}"
            )
        if stage == "failed" and data.get("error"):
            suffix = f"：{str(data['error'])[:80]}"
        return f"《{title}》派生版 · {label}{suffix}"

    def _background_finished(self, task: dict[str, Any], state: dict[str, Any]) -> None:
        task_id = task.get("backgroundTaskId")
        if not task_id:
            return
        try:
            service = BackgroundService()
            if state.get("status") == "succeeded":
                payload = {
                    "stage": "done",
                    "bookId": state.get("bookId"),
                    "variantId": state.get("variantId"),
                    "downloadUrl": state.get("downloadUrl"),
                    "stats": state.get("stats"),
                    "sha256": state.get("sha256"),
                }
                service.update_progress(
                    task_id,
                    100,
                    progress_data=payload,
                    service_item=self._service_item(task, "done", payload),
                )
                service.complete_task(task_id)
            else:
                error = (state.get("error") or {}).get("message", "生成失败")
                service.update_progress(
                    task_id,
                    int(task.get("progress") or 0),
                    progress_data={"stage": "failed", "error": error},
                    service_item=self._service_item(task, "failed", {"error": error}),
                    error_message=error,
                )
        except Exception:
            logger.exception("[EPUB_VARIANT] finish background task failed task=%s", task_id)

    def generate(
        self,
        book_id: int,
        request: dict[str, Any] | None = None,
        *,
        source_path: str | Path | None = None,
        source_title: str = "",
        source_hash: str = "",
    ) -> dict[str, Any]:
        task = {
            "taskId": f"epubvar-{book_id}-{int(time.time() * 1000)}",
            "createdAt": utc_now(),
        }
        self._execute(book_id, task, request or {}, source_path, source_title, source_hash)
        return self.store.read_state(book_id)

    def _run_queue(self, book_id: int, task_id: str) -> None:
        while True:
            with self.lock_for(book_id):
                task = self._tasks.get(book_id)
                if not task or task.get("taskId") != task_id:
                    return
                task.update(status="running", progress=5, stage="queued", updatedAt=utc_now())
                self._background_started(task, book_id)
                request = task.get("request") or {}
                source_path = task.get("sourcePath")
                source_title = task.get("sourceTitle") or ""
                source_hash = task.get("sourceHash") or ""
            self._execute(book_id, task, request, source_path, source_title, source_hash)
            with self.lock_for(book_id):
                pending = task.pop("pending", None)
                if not pending:
                    task["status"] = self.store.read_state(book_id).get("status", task.get("status"))
                    return
                task.update(pending)
                for key in ("variantId", "sha256", "size", "error", "backgroundTaskId"):
                    task.pop(key, None)
                task["createdAt"] = utc_now()
                task["status"] = "queued"
                task["progress"] = 0
                task["stage"] = "queued"
                task_id = task["taskId"]

    def _execute(
        self,
        book_id: int,
        task: dict[str, Any],
        request: dict[str, Any],
        source_path: str | Path | None,
        source_title: str,
        source_hash: str,
    ) -> None:
        task_id = task.get("taskId", "")
        self._background_started(task, book_id)
        try:
            self._report_progress(task, book_id, "collect", 8)
            source = Path(source_path) if source_path else self._find_epub(book_id)
            if not source or not source.is_file():
                raise ExtensionError("book.epub_missing", "原书 EPUB 不存在", 404)
            include = request.get("include") if isinstance(request.get("include"), dict) else {}
            limits = request.get("limits") if isinstance(request.get("limits"), dict) else {}
            collector = EpubAnnotationSource(self.db)
            payload, avatars = collector.collect(
                book_id,
                include_annotations=include.get("annotations", True),
                include_reviews=include.get("reviews", True),
                max_annotations=int(limits.get("maxAnnotations") or CONF.get("EPUB_VARIANT_MAX_ANNOTATIONS", 2000)),
                max_reviews=int(limits.get("maxReviews") or CONF.get("EPUB_VARIANT_MAX_REVIEWS", 50)),
            )
            payload["bottles"] = request.get("bottles") or []
            if isinstance(request.get("profiles"), list):
                payload["profiles"] = request["profiles"]
            options = BuildOptions(
                book_id=book_id,
                source_title=source_title or self._book_title(book_id),
                source_hash=source_hash,
                label=str(request.get("label") or "共读版")[:40],
                description=str(request.get("description") or "")[:200],
                task_id=task_id,
                avatars=avatars,
                include_annotations=bool(include.get("annotations", True)),
                include_bottles=bool(include.get("bottles", True)),
                include_reviews=bool(include.get("reviews", True)),
                include_avatars=bool(include.get("avatars", True)),
                progress_callback=lambda stage, progress, data: self._report_progress(
                    task, book_id, stage, progress, data
                ),
            )
            output = self.store.output_path(book_id)
            result = EpubExtensionBuilder().build(source, output, payload, options)
            state = {
                "taskId": task_id,
                "bookId": book_id,
                "status": "succeeded",
                "progress": 100,
                "variantId": result.variant_id,
                "inputFingerprint": result.input_fingerprint,
                "label": options.label,
                "sha256": result.sha256,
                "size": result.size,
                "sourceSha256": options.source_sha256,
                "stats": result.stats.as_dict(),
                "issues": result.issues,
                "droppedIssues": result.dropped_issues,
                "createdAt": task.get("createdAt") or utc_now(),
                "updatedAt": utc_now(),
                "expiresAt": datetime.fromtimestamp(time.time() + self.store.ttl_sec, timezone.utc).isoformat(),
                "downloadUrl": f"/api/book/{book_id}.epub?variant=current",
            }
            self.store.write_state(book_id, state)
            task.update({key: state[key] for key in ("status", "progress", "variantId", "sha256", "size")})
            task["updatedAt"] = state["updatedAt"]
            task["stage"] = "done"
            self._background_finished(task, state)
            logger.info(
                "[EPUB_VARIANT] task=%s book_id=%s stage=done size=%s issues=%s",
                task_id,
                book_id,
                result.size,
                len(result.issues),
            )
        except ExtensionError as exc:
            self._fail(book_id, task, exc.code, exc.message)
        except Exception as exc:
            logger.exception("[EPUB_VARIANT] task=%s book_id=%s failed", task_id, book_id)
            self._fail(book_id, task, "variant.failed", str(exc))
        finally:
            if self._owns_db and self._db is not None:
                self._db.close()
                self._db = None

    def _fail(self, book_id: int, task: dict, code: str, message: str) -> None:
        state = {
            "taskId": task.get("taskId"),
            "bookId": book_id,
            "status": "failed",
            "progress": 0,
            "error": {"code": code, "message": message},
            "createdAt": task.get("createdAt"),
            "updatedAt": utc_now(),
        }
        self.store.write_state(book_id, state)
        task.update(status="failed", stage="failed", error=state["error"], updatedAt=state["updatedAt"])
        self._background_finished(task, state)

    def _calibre_book(self, book_id: int) -> dict[str, Any]:
        if self.calibre_db is None:
            return {}
        books = self.calibre_db.get_data_as_dict(ids=[int(book_id)])
        return books[0] if books else {}

    def _find_epub(self, book_id: int) -> Path | None:
        book = self._calibre_book(book_id)
        candidate = book.get("fmt_epub")
        if candidate and str(candidate).lower().endswith(".epub"):
            path = Path(str(candidate))
            if path.is_file():
                return path
        return None

    def _book_title(self, book_id: int) -> str:
        return str(self._calibre_book(book_id).get("title") or "")
