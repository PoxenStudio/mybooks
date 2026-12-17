import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from webserver import loader
from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.errors import ExtensionError
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.epub_extension.parsers import fingerprint_payload
from webserver.models import Reader, ReadingRecord

from . import audit
from .background_service import BackgroundService, BackgroundTask
from .epub_annotation_source import EpubAnnotationSource

CONF = loader.get_settings()
logger = logging.getLogger(__name__)

NUMERIC_DIR_RE = re.compile(r"^\d+$")
STAGE_LABELS = {
    "queued": "排队等待",
    "collect": "读取批注与评论",
    "preflight": "检查原书结构",
    "merge": "合并批注",
    "strip": "剥离旧标记",
    "render": "写入批注",
    "social": "组装社交内容",
    "pack": "打包 EPUB",
    "validate": "校验产物",
    "done": "生成完成",
    "needs_confirm": "等待确认",
    "failed": "生成失败",
    "canceled": "已取消",
}
INCLUDE_KEYS = ("annotations", "bottles", "reviews", "profiles")
TERMINAL_STATUS = {"succeeded", "failed", "canceled"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def file_stamp(path: Path) -> dict[str, int]:
    try:
        stat = path.stat()
    except OSError:
        return {}
    return {"size": int(stat.st_size), "mtime": int(stat.st_mtime)}


def normalized_request(request: dict[str, Any] | None) -> dict[str, Any]:
    request = request if isinstance(request, dict) else {}
    include_raw = request.get("include") if isinstance(request.get("include"), dict) else {}
    annotation_raw = request.get("annotation") if isinstance(request.get("annotation"), dict) else {}
    limits_raw = request.get("limits") if isinstance(request.get("limits"), dict) else {}
    include = {key: bool(include_raw.get(key, True)) for key in INCLUDE_KEYS}
    include["avatars"] = include["profiles"]
    reader_ids = annotation_raw.get("readerIds")
    reader_ids = [int(item) for item in reader_ids if str(item).isdigit()][:500] if isinstance(reader_ids, list) else []
    min_length = annotation_raw.get("minLength", 0)
    try:
        min_length = max(0, min(64, int(min_length)))
    except (TypeError, ValueError):
        min_length = 0
    limits = {
        "maxAnnotations": _limit(limits_raw.get("maxAnnotations"), "EPUB_VARIANT_MAX_ANNOTATIONS", 2000),
        "maxReviews": _limit(limits_raw.get("maxReviews"), "EPUB_VARIANT_MAX_REVIEWS", 50),
        "maxProfiles": _limit(limits_raw.get("maxProfiles"), "EPUB_VARIANT_MAX_PROFILES", 1000),
    }
    avatars_raw = request.get("avatars") if isinstance(request.get("avatars"), dict) else {}
    avatars = {
        str(key)[:40]: str(value)[:200]
        for key, value in list(avatars_raw.items())[:1000]
        if str(value) and ".." not in str(value) and not str(value).startswith(("/", "\\"))
    }
    bottles = request.get("bottles") if isinstance(request.get("bottles"), list) else []
    return {
        "label": str(request.get("label") or "")[:40],
        "description": str(request.get("description") or "")[:200],
        "include": include,
        "annotation": {"readerIds": reader_ids, "minLength": min_length},
        "limits": limits,
        "avatars": avatars,
        "bottles": bottles,
    }


def _limit(value: Any, config_key: str, default: int) -> int:
    ceiling = int(CONF.get(config_key, default))
    try:
        requested = int(value)
    except (TypeError, ValueError):
        return ceiling
    return max(1, min(ceiling, requested))


class VariantStore:
    def __init__(self, root: Path | str | None = None, ttl_sec: int | None = None):
        self.root = Path(
            root or CONF.get("EPUB_VARIANT_DIR") or Path(CONF.get("CACHE_DIR", "/data/cache")) / "epub_variants"
        )
        self.ttl_sec = int(ttl_sec if ttl_sec is not None else CONF.get("EPUB_VARIANT_TTL_SEC", 86400))
        self.tmp_ttl_sec = int(CONF.get("EPUB_VARIANT_TMP_TTL_SEC", 3600))

    def book_dir(self, book_id: int) -> Path:
        return self.root / str(int(book_id))

    def output_path(self, book_id: int) -> Path:
        return self.book_dir(book_id) / "variant.epub"

    def tmp_path(self, book_id: int) -> Path:
        return self.book_dir(book_id) / "variant.epub.tmp"

    def work_dir(self, book_id: int) -> Path:
        return self.book_dir(book_id) / ".work"

    def state_path(self, book_id: int) -> Path:
        return self.book_dir(book_id) / "variant.json"

    @property
    def trash_dir(self) -> Path:
        return self.root / ".trash"

    def read_raw(self, book_id: int) -> dict[str, Any]:
        try:
            with self.state_path(book_id).open("r", encoding="utf-8") as handle:
                state = json.load(handle)
            return state if isinstance(state, dict) else {}
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def read_state(self, book_id: int) -> dict[str, Any]:
        state = self.read_raw(book_id)
        if not state or self.expired(state):
            return {}
        return state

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

    def promote(self, book_id: int) -> Path:
        target = self.output_path(book_id)
        os.replace(self.tmp_path(book_id), target)
        return target

    def remove_tmp(self, book_id: int) -> None:
        for path in (self.tmp_path(book_id),):
            try:
                path.unlink()
            except OSError:
                pass

    def remove_work(self, book_id: int) -> None:
        shutil.rmtree(self.work_dir(book_id), ignore_errors=True)

    def remove_book(self, book_id: int) -> None:
        self._discard_path(self.book_dir(book_id))

    def remove_state(self, book_id: int) -> None:
        try:
            self.state_path(book_id).unlink()
        except OSError:
            pass

    def _discard_path(self, path: Path) -> None:
        if not path.exists():
            return
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        target = self.trash_dir / f"{path.name}-{int(time.time() * 1000)}"
        try:
            os.rename(path, target)
        except OSError:
            target = path
        shutil.rmtree(target, ignore_errors=True)

    def purge_trash(self) -> int:
        removed = 0
        if not self.trash_dir.is_dir():
            return 0
        for entry in self.trash_dir.iterdir():
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                try:
                    entry.unlink()
                except OSError:
                    continue
            removed += 1
        return removed

    def cleanup(self, active_book_ids: set[int] | None = None) -> dict[str, int]:
        active = active_book_ids or set()
        self.purge_trash()
        scanned = removed = bytes_removed = 0
        if not self.root.exists():
            return {"scanned": 0, "removed": 0, "bytes": 0}
        for entry in self.root.iterdir():
            if not entry.is_dir() or not NUMERIC_DIR_RE.match(entry.name):
                continue
            book_id = int(entry.name)
            if book_id in active:
                continue
            scanned += 1
            state = self.read_raw(book_id)
            if state and not self.expired(state):
                continue
            size = self._dir_size(entry)
            self._discard_path(entry)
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

    def boot_cleanup(self, active_book_ids: set[int] | None = None) -> dict[str, int]:
        active = active_book_ids or set()
        self.purge_trash()
        reconciled = cleaned = 0
        if not self.root.exists():
            return {"reconciled": 0, "cleaned": 0}
        now = time.time()
        for entry in self.root.iterdir():
            if not entry.is_dir() or not NUMERIC_DIR_RE.match(entry.name):
                continue
            book_id = int(entry.name)
            if book_id in active:
                continue
            state = self.read_raw(book_id)
            if state:
                reconciled += self._reconcile_state(book_id, state)
            cleaned += self._clean_orphans(book_id, state, now)
        return {"reconciled": reconciled, "cleaned": cleaned}

    def _reconcile_state(self, book_id: int, state: dict[str, Any]) -> int:
        changed = 0
        if state.get("status") in {"pending", "running"}:
            state.update(
                status="failed",
                stage="failed",
                progress=0,
                error={"code": "variant.interrupted", "message": "服务重启，任务中断"},
                updatedAt=utc_now(),
                finishedAt=utc_now(),
            )
            changed = 1
        if state.get("status") != "needs_confirm":
            self.remove_tmp(book_id)
        if state.get("status") != "succeeded" and self.output_path(book_id).is_file():
            self.remove_tmp(book_id)
            try:
                self.output_path(book_id).unlink()
            except OSError:
                pass
            state["orphan_removed"] = True
            changed = 1
        if changed:
            self.write_state(book_id, state)
        return changed

    def _clean_orphans(self, book_id: int, state: dict[str, Any], now: float) -> int:
        cleaned = 0
        work = self.work_dir(book_id)
        if work.is_dir():
            for child in work.iterdir():
                if child.is_dir() and not self._owner_alive(child) and now - child.stat().st_mtime > self.tmp_ttl_sec:
                    shutil.rmtree(child, ignore_errors=True)
                    cleaned += 1
        tmp = self.tmp_path(book_id)
        if tmp.is_file() and state.get("status") not in {"needs_confirm", "running"}:
            if now - tmp.stat().st_mtime > self.tmp_ttl_sec:
                self.remove_tmp(book_id)
                cleaned += 1
        return cleaned

    @staticmethod
    def _owner_alive(path: Path) -> bool:
        try:
            owner = json.loads((path / "owner.json").read_text(encoding="utf-8"))
            pid = int(owner.get("pid") or 0)
        except (OSError, ValueError, json.JSONDecodeError):
            return False
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    @staticmethod
    def _dir_size(path: Path) -> int:
        try:
            return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
        except OSError:
            return 0


class VariantCleaner:
    def __init__(
        self,
        store: VariantStore | None = None,
        interval_sec: int = 3600,
        active_provider: Callable[[], set[int]] | None = None,
    ):
        self.store = store or VariantStore()
        self.interval_sec = interval_sec
        self.active_provider = active_provider
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="epub-variant-cleaner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def run_once(self) -> dict[str, int]:
        active = self.active_provider() if self.active_provider else set()
        return self.store.cleanup(active)

    def _run(self) -> None:
        try:
            self.run_once()
        except Exception:
            logger.exception("[EPUB_VARIANT_CLEANUP] boot round failed")
        while not self._stop.wait(self.interval_sec):
            try:
                self.run_once()
            except Exception:
                logger.exception("[EPUB_VARIANT_CLEANUP] failed")


def install_cleaner() -> VariantCleaner | None:
    if not (CONF.get("EPUB_VARIANT_ENABLED", False) or CONF.get("EPUB_REVISION_ENABLED", False)):
        return None
    cleaner = VariantCleaner(
        interval_sec=int(CONF.get("EPUB_VARIANT_CLEANUP_INTERVAL_SEC", 3600)),
        active_provider=EpubVariantService.active_book_ids,
    )
    try:
        result = cleaner.store.boot_cleanup(EpubVariantService.active_book_ids())
        logger.info("[EPUB_VARIANT] boot cleanup %s", result)
    except Exception:
        logger.exception("[EPUB_VARIANT] boot cleanup failed")
    cleaner.start()
    return cleaner


class EpubVariantService:
    _shared_tasks: dict[int, dict[str, Any]] = {}
    _shared_guard = threading.Lock()
    _shared_locks: dict[int, threading.RLock] = {}
    _locks_guard = threading.Lock()
    _executor: ThreadPoolExecutor | None = None
    _executor_guard = threading.Lock()

    def __init__(self, db=None, store: VariantStore | None = None, calibre_db=None):
        self._db = db
        self._owns_db = False
        self.calibre_db = calibre_db
        self.store = store or VariantStore()

    def _tasks(self) -> dict[int, dict[str, Any]]:
        with EpubVariantService._shared_guard:
            return EpubVariantService._shared_tasks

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
        with EpubVariantService._locks_guard:
            return EpubVariantService._shared_locks.setdefault(int(book_id), threading.RLock())

    @classmethod
    def active_book_ids(cls) -> set[int]:
        with cls._shared_guard:
            return {
                book_id
                for book_id, task in cls._shared_tasks.items()
                if task.get("status") in {"queued", "running"}
            }

    @classmethod
    def executor(cls) -> ThreadPoolExecutor:
        with cls._executor_guard:
            if cls._executor is None:
                workers = max(1, int(CONF.get("EPUB_VARIANT_MAX_CONCURRENT", 2)))
                cls._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="epub-variant")
            return cls._executor

    def current(self, book_id: int) -> dict[str, Any] | None:
        book_id = int(book_id)
        task = self._tasks().get(book_id)
        state = self.store.read_raw(book_id)
        if task and task.get("status") in {"queued", "running"}:
            merged = dict(state or task.get("state") or {})
            merged.update(self._public_task(task))
            return self._attach_background(merged, task)
        if not state or self.store.expired(state):
            return None
        if state.get("status") == "succeeded" and not self.store.output_path(book_id).is_file():
            return None
        return self._attach_background(state, task)

    def get_state(self, book_id: int) -> dict[str, Any]:
        return self.current(book_id) or {"status": "not_found"}

    def derived_download(self, book_id: int, source_path: str | Path | None = None) -> dict[str, Any] | None:
        state = self.store.read_state(book_id)
        if not state:
            return None
        status = state.get("status")
        if status == "succeeded" and not self.store.output_path(book_id).is_file():
            return None
        result = {
            "status": status,
            "label": state.get("label") or "",
            "size": state.get("size"),
            "sha256": state.get("sha256"),
            "sourceSha256": state.get("sourceSha256"),
            "stale": self._stale(state, source_path),
            "createdAt": state.get("createdAt"),
            "expiresAt": state.get("expiresAt"),
            "downloadUrl": "",
        }
        if status == "succeeded":
            result["downloadUrl"] = f"/api/book/{int(book_id)}.epub?variant=current"
        return result

    @staticmethod
    def _stale(state: dict[str, Any], source_path: str | Path | None) -> bool:
        if not source_path:
            return False
        stamp = file_stamp(Path(source_path))
        recorded = state.get("sourceStamp")
        if not stamp or not recorded:
            return False
        return stamp != recorded

    def _attach_background(self, state: dict[str, Any], task: dict | None) -> dict[str, Any]:
        background_id = (task or {}).get("backgroundTaskId") or state.get("backgroundTaskId")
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
        operator_id: int = 0,
    ) -> dict[str, Any]:
        if not CONF.get("EPUB_VARIANT_ENABLED", False):
            raise ExtensionError("epub_variant.disabled", "EPUB 派生功能未开启", 403)
        book_id = int(book_id)
        from .epub_revision_service import EpubRevisionService

        if EpubRevisionService.running_for(book_id):
            raise ExtensionError("revision.running", "同一本书正在原地修订", 409)
        try:
            context = self.prepare(
                book_id,
                request,
                source_path=source_path,
                source_title=source_title,
                source_hash=source_hash,
                operator_id=operator_id,
            )
            hit = self._hit_state(book_id, context)
        finally:
            self.close()
        if hit:
            audit.log_event(
                "variant.create",
                operator_id=operator_id,
                book_id=book_id,
                result="hit",
                variant_id=hit.get("variantId"),
                fingerprint=context["fingerprint"],
            )
            return {
                "hit": True,
                "bookId": book_id,
                "status": "succeeded",
                "variantId": hit.get("variantId"),
                "label": hit.get("label"),
                "size": hit.get("size"),
                "sha256": hit.get("sha256"),
                "downloadUrl": f"/api/book/{book_id}.epub?variant=current",
            }
        task, merged = self._enqueue_context(book_id, context, operator_id)
        if merged:
            return {**self._public_task(task), "merged": True, "queuePosition": 1, "hit": False}
        audit.log_event(
            "variant.create",
            operator_id=operator_id,
            book_id=book_id,
            result="queued",
            task_id=task["taskId"],
            fingerprint=context["fingerprint"],
        )
        return {**self._public_task(task), "hit": False, "queueDepth": self._queue_depth(), "bookId": book_id}

    def _enqueue_context(
        self, book_id: int, context: dict[str, Any], operator_id: int
    ) -> tuple[dict[str, Any], bool]:
        with self.lock_for(book_id):
            current = self._tasks().get(book_id)
            if current and current.get("status") in {"queued", "running"}:
                current["pending"] = self._new_task(book_id, context, operator_id)
                return current, True
            task = self._new_task(book_id, context, operator_id)
            self._tasks()[book_id] = task
            self.store.write_state(book_id, task["state"])
        EpubVariantService.executor().submit(self._run_queue, book_id, task["taskId"])
        return task, False

    def create_annotation_merge_task(
        self,
        book_id: int,
        request: dict[str, Any] | None = None,
        *,
        source_path: str | Path | None = None,
        source_title: str = "",
        source_hash: str = "",
        operator_id: int = 0,
    ) -> dict[str, Any]:
        if not CONF.get("EPUB_REVISION_ENABLED", False):
            raise ExtensionError("inplace.disabled", "书库写回功能未开启", 403)
        book_id = int(book_id)
        from .epub_revision_service import EpubRevisionService

        if EpubRevisionService.running_for(book_id):
            raise ExtensionError("revision.running", "同一本书正在原地修订", 409)
        try:
            context = self._prepare_annotation_merge(
                book_id,
                request,
                source_path=source_path,
                source_title=source_title,
                source_hash=source_hash,
                operator_id=operator_id,
            )
            hit = self._hit_state(book_id, context)
        finally:
            self.close()
        meta = context["merge"]
        if hit:
            audit.log_event(
                "epub_inplace.annotation_merge",
                operator_id=operator_id,
                book_id=book_id,
                result="hit",
                revision_id=hit.get("taskId"),
                scope=meta["scope"],
                mode=meta["mode"],
                write_profiles=meta["writeProfiles"],
                reader_ids=meta["readerIds"],
                total=meta["summary"].get("collected"),
            )
            return {
                "hit": True,
                "bookId": book_id,
                "status": "succeeded",
                "variantId": hit.get("variantId"),
                "label": hit.get("label"),
                "size": hit.get("size"),
                "sha256": hit.get("sha256"),
                "downloadUrl": f"/api/book/{book_id}.epub?variant=current",
                "stats": hit.get("stats"),
                "report": hit.get("report"),
                "summary": hit.get("summary"),
            }
        task, merged = self._enqueue_context(book_id, context, operator_id)
        if merged:
            return {**self._public_task(task), "merged": True, "queuePosition": 1, "hit": False}
        audit.log_event(
            "epub_inplace.annotation_merge",
            operator_id=operator_id,
            book_id=book_id,
            result="queued",
            revision_id=task.get("taskId"),
            scope=meta["scope"],
            mode=meta["mode"],
            write_profiles=meta["writeProfiles"],
            reader_ids=meta["readerIds"],
            total=meta["summary"].get("collected"),
        )
        logger.info(
            "[EPUB_VARIANT] annotation merge queued book_id=%s task_id=%s scope=%s mode=%s readers=%s total=%s",
            book_id,
            task.get("taskId"),
            meta["scope"],
            meta["mode"],
            meta["readerIds"],
            meta["summary"].get("collected"),
        )
        return {**self._public_task(task), "hit": False, "queueDepth": self._queue_depth(), "bookId": book_id}

    def _prepare_annotation_merge(
        self,
        book_id: int,
        request: dict[str, Any] | None,
        *,
        source_path: str | Path | None = None,
        source_title: str = "",
        source_hash: str = "",
        operator_id: int = 0,
    ) -> dict[str, Any]:
        from .epub_inplace_service import EpubInplaceService

        helper = EpubInplaceService(db=self.db, calibre_db=self.calibre_db)
        try:
            info = helper._merge_request(book_id, request or {}, operator_id)
            path = Path(source_path) if source_path else self._find_epub(book_id)
            if not path or not path.is_file():
                raise ExtensionError("book.no_epub", "原书 EPUB 不存在", 404)
            existing = helper._read_social(path, book_id)
            payload, summary = helper._merge_payload(book_id, info, operator_id, existing)
        finally:
            helper.close()
        collected_avatars = payload.pop("collected_avatars", None) or {}
        avatars = dict(existing.get("avatars") or {})
        avatars.update(collected_avatars)
        keep_refs = {
            str(profile.get("avatar") or "")
            for profile in payload.get("profiles") or []
            if profile.get("avatar") and str(profile.get("avatar")) not in avatars
        }
        params = normalized_request(
            {
                "label": "批注合并版",
                "include": {key: True for key in INCLUDE_KEYS},
                "annotation": {"readerIds": info["readerIds"]},
            }
        )
        stamp = file_stamp(path)
        state = self.store.read_raw(book_id)
        source_sha = ""
        if state.get("status") == "succeeded" and state.get("sourceStamp") == stamp:
            source_sha = state.get("sourceSha256") or ""
        if not source_sha:
            source_sha = file_sha256(path)
        return {
            "bookId": book_id,
            "sourcePath": path,
            "sourceTitle": source_title or self._book_title(book_id),
            "sourceHash": source_hash or f"cloud-{book_id}-epub",
            "sourceSha256": source_sha,
            "sourceModified": self._source_modified(self._calibre_book(book_id)),
            "sourceStamp": stamp,
            "payload": payload,
            "avatars": avatars,
            "params": params,
            "fingerprint": fingerprint_payload(payload, source_sha),
            "operatorId": operator_id,
            "merge": {
                "scope": info["scope"],
                "mode": info["mode"],
                "writeProfiles": info["writeProfiles"],
                "readerIds": info["readerIds"],
                "summary": summary,
                "avatars": avatars,
                "keepAvatarRefs": keep_refs,
            },
        }

    def prepare(
        self,
        book_id: int,
        request: dict[str, Any] | None = None,
        *,
        source_path: str | Path | None = None,
        source_title: str = "",
        source_hash: str = "",
        operator_id: int = 0,
    ) -> dict[str, Any]:
        params = normalized_request(request)
        book = self._calibre_book(book_id)
        path = Path(source_path) if source_path else self._find_epub(book_id, book)
        if not path or not path.is_file():
            raise ExtensionError("book.no_epub", "原书 EPUB 不存在", 404)
        if not self._reader_exists(params["annotation"]["readerIds"]):
            raise ExtensionError("params.reader_not_found", "指定的读者不存在", 400)
        payload, avatars = self._collect(book_id, params)
        if not params["include"]["profiles"]:
            payload["profiles"] = []
            avatars = {}
        payload["bottles"] = params["bottles"]
        stamp = file_stamp(path)
        state = self.store.read_raw(book_id)
        source_sha = ""
        if state.get("status") == "succeeded" and state.get("sourceStamp") == stamp:
            source_sha = state.get("sourceSha256") or ""
        if not source_sha:
            source_sha = file_sha256(path)
        return {
            "bookId": book_id,
            "sourcePath": path,
            "sourceTitle": source_title or str(book.get("title") or ""),
            "sourceHash": source_hash or f"cloud-{book_id}-epub",
            "sourceSha256": source_sha,
            "sourceModified": self._source_modified(book),
            "sourceStamp": stamp,
            "payload": payload,
            "avatars": avatars,
            "params": params,
            "fingerprint": fingerprint_payload(payload, source_sha),
            "operatorId": operator_id,
        }

    def _collect(self, book_id: int, params: dict[str, Any]) -> tuple[dict[str, Any], dict[str, bytes]]:
        include = params["include"]
        limits = params["limits"]
        collector = EpubAnnotationSource(self.db)
        payload, avatars = collector.collect(
            book_id,
            include_annotations=include["annotations"],
            include_reviews=include["reviews"],
            max_annotations=limits["maxAnnotations"],
            max_reviews=limits["maxReviews"],
            reader_ids=params["annotation"]["readerIds"],
            min_length=params["annotation"]["minLength"],
            max_readers=int(CONF.get("SYNC_SHARED_NOTES_MAX_USERS", 20)),
        )
        payload["profiles"] = payload.get("profiles") or []
        avatars.update(self._override_avatars(book_id, params))
        return payload, avatars

    def _override_avatars(self, book_id: int, params: dict[str, Any]) -> dict[str, bytes]:
        result: dict[str, bytes] = {}
        if not params["include"]["avatars"] or not params["avatars"]:
            return result
        base = Path(CONF.get("static_path", "") or "")
        if not base.is_dir():
            return result
        root = base.resolve()
        for key, relative in params["avatars"].items():
            candidate = (base / relative).resolve()
            if root not in candidate.parents:
                continue
            try:
                result[key] = candidate.read_bytes()
            except OSError:
                logger.warning("[EPUB_VARIANT] avatar override missing book_id=%s path=%s", book_id, relative)
        return result

    def _hit_state(self, book_id: int, context: dict[str, Any]) -> dict[str, Any] | None:
        state = self.store.read_raw(book_id)
        if state.get("status") != "succeeded" or self.store.expired(state):
            return None
        if not self.store.output_path(book_id).is_file():
            return None
        recorded_sha = state.get("sourceSha256") or ""
        current_sha = recorded_sha
        if not recorded_sha or state.get("sourceStamp") != context["sourceStamp"]:
            current_sha = file_sha256(Path(context["sourcePath"]))
        if not current_sha:
            return None
        if state.get("inputFingerprint") != fingerprint_payload(context["payload"], current_sha):
            return None
        return state

    def _new_task(self, book_id: int, context: dict[str, Any], operator_id: int) -> dict[str, Any]:
        now = utc_now()
        task_id = f"epubvar-{book_id}-{int(time.time() * 1000)}"
        return {
            "taskId": task_id,
            "bookId": book_id,
            "status": "queued",
            "stage": "queued",
            "progress": 0,
            "createdAt": now,
            "updatedAt": now,
            "context": context,
            "operatorId": operator_id,
            "cancelEvent": threading.Event(),
            "state": {
                "bookId": book_id,
                "taskId": task_id,
                "status": "pending",
                "stage": "queued",
                "progress": 0,
                "params": context["params"],
                "inputFingerprint": context["fingerprint"],
                "sourceSha256": context["sourceSha256"],
                "sourceStamp": context["sourceStamp"],
                "operatorId": operator_id,
                "createdAt": now,
                "updatedAt": now,
            },
        }

    @staticmethod
    def _public_task(task: dict[str, Any]) -> dict[str, Any]:
        state = task.get("state") or {}
        result = {
            key: value
            for key, value in task.items()
            if key not in {"context", "pending", "cancelEvent", "state", "deadline", "startedAt"}
        }
        result.setdefault("bookId", state.get("bookId"))
        for key in ("variantId", "sha256", "size", "downloadUrl", "error", "report", "stats", "summary"):
            if key in state:
                result[key] = state[key]
        return result

    def _queue_depth(self) -> int:
        with EpubVariantService._shared_guard:
            return sum(1 for task in EpubVariantService._shared_tasks.values() if task.get("status") == "queued")

    def _background_started(self, task: dict[str, Any], book_id: int) -> None:
        if task.get("backgroundTaskId"):
            return
        try:
            record = BackgroundService().update_task(
                service_type=BackgroundTask.SERVICE_TYPE_EPUB_VARIANT,
                service_item=self._service_item(task, "queued"),
                book_id=book_id,
                progress=0,
                progress_data={"stage": "queued", "bookId": book_id, "done": 0, "total": 1},
            )
            if record:
                task["backgroundTaskId"] = record.id
                task["state"]["backgroundTaskId"] = record.id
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
        self._check_control(task)
        progress = max(0, min(99 if stage != "done" else 100, int(progress)))
        task.update(stage=stage, progress=progress, updatedAt=utc_now())
        state = task.get("state") or {}
        if state.get("stage") != stage:
            state.update(status="running", stage=stage, progress=progress, updatedAt=utc_now())
            task["state"] = state
            self.store.write_state(book_id, state)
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
        context = task.get("context") or {}
        title = str(context.get("sourceTitle") or task.get("bookId") or "")[:40]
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
        if stage == "needs_confirm":
            suffix = "：未定位批注过多，等待管理员确认"
        if stage in {"failed", "canceled"} and data.get("error"):
            suffix = f"：{str(data['error'])[:80]}"
        prefix = f"《{title}》合并批注" if context.get("merge") else f"《{title}》派生版"
        return f"{prefix} · {label}{suffix}"

    def _background_finished(self, task: dict[str, Any], state: dict[str, Any]) -> None:
        task_id = task.get("backgroundTaskId") or state.get("backgroundTaskId")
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
            elif state.get("status") == "needs_confirm":
                payload = {
                    "stage": "needs_confirm",
                    "bookId": state.get("bookId"),
                    "report": state.get("report"),
                }
                service.update_progress(
                    task_id,
                    99,
                    progress_data=payload,
                    service_item=self._service_item(task, "needs_confirm", payload),
                )
            else:
                error = (state.get("error") or {}).get("message", "生成失败")
                service.update_progress(
                    task_id,
                    int(task.get("progress") or 0),
                    progress_data={"stage": state.get("status"), "error": error},
                    service_item=self._service_item(task, state.get("status") or "failed", {"error": error}),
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
        operator_id: int = 0,
    ) -> dict[str, Any]:
        book_id = int(book_id)
        started = time.monotonic()
        placeholder = {
            "taskId": f"epubvar-{book_id}-{int(time.time() * 1000)}",
            "bookId": book_id,
            "status": "running",
            "stage": "collect",
            "progress": 5,
            "operatorId": operator_id,
            "state": {"bookId": book_id, "status": "running", "stage": "collect", "operatorId": operator_id},
        }
        try:
            context = self.prepare(
                book_id,
                request,
                source_path=source_path,
                source_title=source_title,
                source_hash=source_hash,
                operator_id=operator_id,
            )
        except ExtensionError as exc:
            self._background_started(placeholder, book_id)
            self._fail(book_id, placeholder, exc.code, exc.message, started)
            return self.store.read_state(book_id)
        finally:
            self.close()
        task = self._new_task(book_id, context, operator_id)
        task.update(status="running", stage="collect", progress=5, deadline=self._deadline())
        self._tasks()[book_id] = task
        self._execute(book_id, task)
        return self.store.read_state(book_id)

    def _deadline(self) -> float:
        timeout = int(CONF.get("EPUB_VARIANT_TASK_TIMEOUT_SEC", 1800))
        return time.monotonic() + max(60, timeout)

    def _check_control(self, task: dict[str, Any]) -> None:
        cancel = task.get("cancelEvent")
        if cancel is not None and cancel.is_set():
            raise ExtensionError("variant.canceled", "任务已取消", 409)
        deadline = task.get("deadline")
        if deadline and time.monotonic() > deadline:
            raise ExtensionError("variant.timeout", "任务超过时限", 500)

    def _run_queue(self, book_id: int, task_id: str) -> None:
        while True:
            with self.lock_for(book_id):
                task = self._tasks().get(book_id)
                if not task or task.get("taskId") != task_id or task.get("status") == "canceled":
                    return
                task.update(
                    status="running",
                    stage="collect",
                    progress=5,
                    deadline=self._deadline(),
                    updatedAt=utc_now(),
                )
                self._background_started(task, book_id)
                state = task.get("state") or {}
                state.update(taskId=task["taskId"], status="running", updatedAt=utc_now())
                task["state"] = state
                self.store.write_state(book_id, state)
            self._execute(book_id, task)
            with self.lock_for(book_id):
                pending = task.pop("pending", None)
                if not pending:
                    return
                task.update(pending)
                task["status"] = "queued"
                task["stage"] = "queued"
                task["progress"] = 0
                task.pop("backgroundTaskId", None)
                task_id = task["taskId"]

    def _execute(self, book_id: int, task: dict[str, Any]) -> None:
        context = task.get("context") or {}
        source = Path(context.get("sourcePath"))
        output = self.store.tmp_path(book_id)
        started = time.monotonic()
        self._prepare_work(book_id, task)
        try:
            self._report_progress(task, book_id, "collect", 8)
            if context.get("merge"):
                options = self._merge_options(task, book_id, context)
            else:
                options = BuildOptions(
                    book_id=book_id,
                    source_title=context.get("sourceTitle") or "",
                    source_hash=context.get("sourceHash") or "",
                    source_sha256=context.get("sourceSha256") or "",
                    source_modified=context.get("sourceModified") or "",
                    label=context["params"].get("label") or "共读版",
                    description=context["params"].get("description") or "",
                    task_id=task.get("taskId") or "",
                    avatars=context.get("avatars") or {},
                    include_annotations=context["params"]["include"]["annotations"],
                    include_bottles=context["params"]["include"]["bottles"],
                    include_reviews=context["params"]["include"]["reviews"],
                    include_avatars=context["params"]["include"]["avatars"],
                    include_profiles=context["params"]["include"]["profiles"],
                    max_annotations=context["params"]["limits"]["maxAnnotations"],
                    max_reviews=context["params"]["limits"]["maxReviews"],
                    max_profiles=context["params"]["limits"]["maxProfiles"],
                    max_social_bytes=int(CONF.get("EPUB_VARIANT_MAX_SOCIAL_MB", 24)) * 1024 * 1024,
                    max_source_bytes=int(CONF.get("EPUB_VARIANT_MAX_MB", 500)) * 1024 * 1024,
                    max_output_bytes=int(CONF.get("EPUB_VARIANT_MAX_OUTPUT_MB", 600)) * 1024 * 1024,
                    max_entries=int(CONF.get("EPUB_VARIANT_MAX_ENTRIES", 20000)),
                    max_zip_ratio=int(CONF.get("EPUB_VARIANT_ZIP_MAX_RATIO", 100)),
                    strip_signature=bool(CONF.get("EPUB_VARIANT_STRIP_SIGNATURE", False)),
                    unlocated_max_ratio=float(CONF.get("EPUB_VARIANT_UNLOCATED_MAX_RATIO", 0.2)),
                    operator_id=context.get("operatorId") or 0,
                    progress_callback=lambda stage, progress, data: self._report_progress(
                        task, book_id, stage, progress, data
                    ),
                )
            result = EpubExtensionBuilder().build(ExtensionBuildInput(source, output, context["payload"], options))
            state = task.get("state") or {}
            state.update(
                status="needs_confirm" if result.requires_confirm else "succeeded",
                stage="needs_confirm" if result.requires_confirm else "done",
                progress=99 if result.requires_confirm else 100,
                variantId=result.variant_id,
                label=options.label,
                sha256=result.sha256,
                size=result.size,
                outputBytes=result.size,
                inputFingerprint=result.input_fingerprint,
                stats=result.stats.as_dict(),
                issues=result.issues,
                droppedIssues=result.dropped_issues,
                report=result.report,
                finishedAt=utc_now(),
                updatedAt=utc_now(),
                durationMs=int((time.monotonic() - started) * 1000),
                expiresAt=datetime.fromtimestamp(time.time() + self.store.ttl_sec, timezone.utc).isoformat(),
            )
            if context.get("merge"):
                state["summary"] = context["merge"].get("summary") or {}
            if result.requires_confirm:
                state["downloadUrl"] = ""
                state["tmpFile"] = output.name
            else:
                self.store.promote(book_id)
                state["downloadUrl"] = f"/api/book/{book_id}.epub?variant=current"
            state["backgroundTaskId"] = task.get("backgroundTaskId")
            task["state"] = state
            self.store.write_state(book_id, state)
            task.update(
                status=state["status"],
                stage=state["stage"],
                progress=state["progress"],
                updatedAt=state["updatedAt"],
            )
            self._background_finished(task, state)
            if context.get("merge"):
                meta = context["merge"]
                audit.log_event(
                    "epub_inplace.annotation_merge",
                    operator_id=context.get("operatorId") or 0,
                    book_id=book_id,
                    result="ok" if not result.requires_confirm else "needs_confirm",
                    revision_id=task.get("taskId"),
                    scope=meta.get("scope"),
                    mode=meta.get("mode"),
                    write_profiles=meta.get("writeProfiles"),
                    reader_ids=meta.get("readerIds"),
                    annotations=(state.get("stats") or {}).get("annotations"),
                    unlocated=result.report.get("unlocated"),
                    skipped=(meta.get("summary") or {}).get("skipped"),
                    duration_ms=state.get("durationMs"),
                    result_sha256=result.sha256,
                )
            logger.info(
                "[EPUB_VARIANT] task=%s book_id=%s status=%s size=%s unlocated=%s",
                task.get("taskId"),
                book_id,
                state["status"],
                result.size,
                result.report.get("unlocated"),
            )
        except ExtensionError as exc:
            self._fail(book_id, task, exc.code, exc.message, started)
        except Exception as exc:
            logger.exception("[EPUB_VARIANT] task=%s book_id=%s failed", task.get("taskId"), book_id)
            self._fail(book_id, task, "variant.failed", str(exc), started)
        finally:
            if not self._tmp_kept(book_id):
                self.store.remove_tmp(book_id)
            self.store.remove_work(book_id)

    def _tmp_kept(self, book_id: int) -> bool:
        return self.store.read_raw(book_id).get("status") == "needs_confirm"

    def _merge_options(self, task: dict[str, Any], book_id: int, context: dict[str, Any]) -> BuildOptions:
        from .epub_inplace_service import EpubInplaceService

        helper = EpubInplaceService(db=self.db, calibre_db=self.calibre_db)
        try:
            return helper._build_options(
                book_id,
                task.get("taskId") or "",
                int(context.get("operatorId") or 0),
                lambda stage, progress, data=None: self._report_progress(
                    task, book_id, stage, progress, data or {}
                ),
                label=(context.get("params") or {}).get("label") or "批注合并版",
                avatars=context["merge"]["avatars"],
                keep_avatar_refs=context["merge"]["keepAvatarRefs"],
            )
        finally:
            helper.close()

    def _prepare_work(self, book_id: int, task: dict[str, Any]) -> Path:
        work = self.store.work_dir(book_id) / f"{task.get('taskId') or 'unknown'}"
        work.mkdir(parents=True, exist_ok=True)
        owner = {"task_id": task.get("taskId"), "pid": os.getpid(), "started_at": utc_now()}
        try:
            (work / "owner.json").write_text(json.dumps(owner, ensure_ascii=False), encoding="utf-8")
        except OSError:
            logger.warning("[EPUB_VARIANT] write owner.json failed book_id=%s", book_id)
        return work

    def _fail(self, book_id: int, task: dict[str, Any], code: str, message: str, started: float) -> None:
        state = dict(task.get("state") or {})
        status = "canceled" if code == "variant.canceled" else "failed"
        state.update(
            status=status,
            stage=status,
            progress=0,
            error={"code": code, "message": message},
            updatedAt=utc_now(),
            finishedAt=utc_now(),
            durationMs=int((time.monotonic() - started) * 1000),
        )
        self.store.write_state(book_id, state)
        task["state"] = state
        task.update(status=status, stage=status, error=state["error"], updatedAt=state["updatedAt"])
        self._background_finished(task, state)

    def confirm(self, book_id: int, operator_id: int = 0) -> dict[str, Any]:
        book_id = int(book_id)
        with self.lock_for(book_id):
            state = self.store.read_raw(book_id)
            if state.get("status") != "needs_confirm":
                raise ExtensionError("variant.not_confirmable", "当前没有待确认的产物", 409)
            if not self.store.tmp_path(book_id).is_file():
                raise ExtensionError("variant.not_found", "待确认产物已丢失", 404)
            self.store.promote(book_id)
            state.update(
                status="succeeded",
                stage="done",
                progress=100,
                downloadUrl=f"/api/book/{book_id}.epub?variant=current",
                updatedAt=utc_now(),
                finishedAt=utc_now(),
                confirmedBy=operator_id,
            )
            state.pop("tmpFile", None)
            self.store.write_state(book_id, state)
            task = self._tasks().get(book_id)
            if task:
                task["state"] = state
                task.update(status="succeeded", stage="done", progress=100)
                self._background_finished(task, state)
        audit.log_event(
            "variant.confirm",
            operator_id=operator_id,
            book_id=book_id,
            result="ok",
            variant_id=state.get("variantId"),
            unlocated=(state.get("report") or {}).get("unlocated"),
        )
        return state

    def discard(self, book_id: int, operator_id: int = 0) -> dict[str, Any]:
        book_id = int(book_id)
        with self.lock_for(book_id):
            state = self.store.read_raw(book_id)
            if state.get("status") != "needs_confirm":
                raise ExtensionError("variant.not_confirmable", "当前没有待确认的产物", 409)
            task = self._tasks().get(book_id)
            background_id = (task or {}).get("backgroundTaskId") or state.get("backgroundTaskId")
            self.store.remove_tmp(book_id)
            self.store.remove_work(book_id)
            self.store.remove_state(book_id)
        if background_id:
            self._background_finished(
                {
                    "backgroundTaskId": background_id,
                    "bookId": book_id,
                    "context": {"sourceTitle": state.get("label") or ""},
                },
                {"status": "canceled", "error": {"code": "variant.discarded", "message": "管理员放弃产物"}},
            )
        audit.log_event(
            "variant.discard",
            operator_id=operator_id,
            book_id=book_id,
            result="ok",
            variant_id=state.get("variantId"),
        )
        return {"bookId": book_id, "status": "none"}

    def cancel(self, book_id: int, operator_id: int = 0) -> dict[str, Any]:
        book_id = int(book_id)
        with self.lock_for(book_id):
            task = self._tasks().get(book_id)
            if not task or task.get("status") not in {"queued", "running"}:
                raise ExtensionError("task.not_cancelable", "没有运行中的任务", 409)
            task["cancelEvent"].set()
            task.pop("pending", None)
            if task.get("status") == "queued":
                state = dict(task.get("state") or {})
                state.update(
                    status="canceled",
                    stage="canceled",
                    progress=0,
                    error={"code": "variant.canceled", "message": "任务已取消"},
                    updatedAt=utc_now(),
                    finishedAt=utc_now(),
                )
                task["state"] = state
                task.update(status="canceled", stage="canceled")
                self.store.write_state(book_id, state)
                self.store.remove_tmp(book_id)
                self._background_finished(task, state)
        audit.log_event("variant.cancel", operator_id=operator_id, book_id=book_id, result="ok")
        return {"bookId": book_id, "status": "canceled"}

    def _calibre_book(self, book_id: int) -> dict[str, Any]:
        if self.calibre_db is None:
            return {}
        books = self.calibre_db.get_data_as_dict(ids=[int(book_id)])
        return books[0] if books else {}

    def _find_epub(self, book_id: int, book: dict[str, Any] | None = None) -> Path | None:
        book = book if book is not None else self._calibre_book(book_id)
        candidate = book.get("fmt_epub")
        if candidate and str(candidate).lower().endswith(".epub"):
            path = Path(str(candidate))
            if path.is_file():
                return path
        return None

    def _book_title(self, book_id: int) -> str:
        return str(self._calibre_book(book_id).get("title") or "")

    @staticmethod
    def _source_modified(book: dict[str, Any]) -> str:
        value = book.get("last_modified") or book.get("timestamp")
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value or "")

    def _reader_exists(self, reader_ids: list[int]) -> bool:
        if not reader_ids:
            return True
        rows = self.db.query(Reader.id).filter(Reader.id.in_(reader_ids)).all()
        return len(rows) == len(set(reader_ids))
