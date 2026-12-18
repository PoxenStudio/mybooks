import hashlib
import json
import logging
import posixpath
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import or_

from webserver import loader
from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.epub import EpubArchive
from webserver.epub_extension.errors import ExtensionError, IssueCollector
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.epub_extension.package import PackageWriter
from webserver.epub_extension.parsers import clean_text
from webserver.epub_extension.social import AvatarProcessor
from webserver.epub_extension.social_assembler import derive_variant_id, json_bytes
from webserver.models import Item, Reader, ReadingRecord
from webserver.services.sync_service import ShareAnnotationsCache

from . import audit
from .epub_annotation_source import EpubAnnotationSource
from .epub_revision_service import STATUS_RUNNING, EpubRevisionService, new_revision_id
from .epub_variant_service import EpubVariantService, file_sha256, file_stamp, utc_now

CONF = loader.get_settings()
logger = logging.getLogger(__name__)

OP_ANNOTATION_MERGE = "annotation-merge"
OP_BOTTLE_WRITE = "bottle-write"
SOCIAL_PATH = "mybooks/social.json"
EXTENSION_PATH = "mybooks/extension.json"
AVATAR_PREFIX = "mybooks/avatars/"

SCOPE_VALUES = {"self", "all", "users"}
MODE_VALUES = {"overwrite", "append"}
SKIP_NOTE_TYPES = {"bookmark", "ink", "excerpt"}
STAGE_MAP = {
    "preflight": "merge",
    "strip": "strip",
    "render": "render",
    "social": "pack",
    "pack": "pack",
    "validate": "pack",
}
UNSUPPORTED_CODES = {"epub.encrypted", "epub.fixed_layout", "epub.signed"}
MAX_BOTTLE_BATCH = 100
STAGE_LABELS = {
    "backup": "备份原书",
    "merge": "合并批注",
    "strip": "剥离旧标记",
    "render": "写入正文",
    "pack": "打包 EPUB",
    "apply": "覆盖原书",
    "done": "写回完成",
    "failed": "写回失败",
    "rollback": "回滚",
}


def profile_id_for_reader(reader_id: int) -> str:
    digest = hashlib.sha1(f"reader:{int(reader_id)}".encode()).hexdigest()[:10]
    return f"p-{digest}"


def profile_id_for_name(nickname: str) -> str:
    digest = hashlib.sha1(f"name:{nickname}".encode()).hexdigest()[:10]
    return f"p-{digest}"


def bottle_writer_key(book_id: int, guid: str) -> str:
    return hashlib.sha256(f"epub-bottle|{int(book_id)}|{guid}".encode("utf-8")).hexdigest()[:16]


def avatar_basename(value: str) -> str:
    return str(value or "").rsplit("/", 1)[-1]


class EpubInplaceService(EpubRevisionService):
    def __init__(self, db=None, store=None, calibre_db=None):
        super().__init__(db, store, calibre_db)
        self._pending: dict[str, dict[str, Any]] = {}

    def _op_for(self, revision_id: str) -> str:
        return str((self._pending.get(revision_id) or {}).get("op") or OP_ANNOTATION_MERGE)

    def _ensure_enabled(self) -> None:
        if not CONF.get("EPUB_REVISION_ENABLED", False):
            raise ExtensionError("inplace.disabled", "书库写回功能未开启", 403)

    def ensure_enabled(self) -> None:
        self._ensure_enabled()

    def _ensure_idle(self, book_id: int) -> None:
        if EpubRevisionService._running.get(book_id):
            raise ExtensionError("inplace.busy", "同一本书已有写回任务在执行", 409)
        if book_id in EpubVariantService.active_book_ids():
            raise ExtensionError("inplace.busy", "同一本书正在生成派生版本", 409)

    def _inplace_error(self, exc: ExtensionError) -> ExtensionError:
        if exc.code in UNSUPPORTED_CODES:
            return ExtensionError("inplace.unsupported", exc.message, 422)
        return exc

    def _parse_rules(self, value: Any) -> list:
        return []

    def _service_item(self, book_id: int, revision_id: str, stage: str) -> str:
        name = "合并批注" if self._op_for(revision_id) == OP_ANNOTATION_MERGE else "漂流瓶"
        return f"书籍 {book_id} {name} · {STAGE_LABELS.get(stage, stage)} · {revision_id}"

    def _log_extra(self, book_id: int, revision_id: str, rules: list) -> dict[str, Any]:
        request = self._pending.get(revision_id) or {}
        if request.get("op") == OP_BOTTLE_WRITE:
            return {
                "summary": {
                    "entries": len(request.get("entries") or []),
                    "dropped": int(request.get("dropped") or 0),
                }
            }
        return {
            "summary": {
                "scope": request.get("scope"),
                "mode": request.get("mode"),
                "writeProfiles": bool(request.get("writeProfiles")),
                "readerIds": request.get("readerIds") or [],
            }
        }

    def submit_annotation_merge(
        self,
        book_id: int,
        request: dict[str, Any] | None,
        operator_id: int = 0,
        fmt: str = "EPUB",
        source_path=None,
    ) -> dict:
        self._ensure_enabled()
        book_id = int(book_id)
        request = request if isinstance(request, dict) else {}
        payload = self._merge_request(book_id, request, operator_id)
        with self.lock_for(book_id):
            self._ensure_idle(book_id)
            revision_id = new_revision_id()
            EpubRevisionService._running[book_id] = revision_id
        self._pending[revision_id] = {"op": OP_ANNOTATION_MERGE, **payload}
        self._write_initial_log(book_id, revision_id, operator_id, fmt)
        task_id = self._start_background(book_id, revision_id)
        EpubRevisionService.executor().submit(
            self._run_apply, book_id, revision_id, [], operator_id, fmt, source_path, task_id
        )
        audit.log_event(
            "epub_inplace.annotation_merge",
            operator_id=operator_id,
            book_id=book_id,
            result="queued",
            revision_id=revision_id,
            scope=payload["scope"],
            mode=payload["mode"],
            write_profiles=payload["writeProfiles"],
        )
        logger.info(
            "[EPUB_INPLACE] annotation merge queued book_id=%s revision_id=%s scope=%s mode=%s readers=%s total=%s",
            book_id,
            revision_id,
            payload["scope"],
            payload["mode"],
            payload["readerIds"],
            payload["total"],
        )
        return {"revisionId": revision_id, "bookId": book_id, "status": STATUS_RUNNING, "backgroundTaskId": task_id}

    def submit_bottle_write(
        self,
        book_id: int,
        request: dict[str, Any] | None,
        operator_id: int = 0,
        fmt: str = "EPUB",
        source_path=None,
    ) -> dict:
        self._ensure_enabled()
        book_id = int(book_id)
        request = request if isinstance(request, dict) else {}
        entries, profiles, avatar, dropped = self._bottle_entries(book_id, request, operator_id)
        self.close()
        if not entries:
            raise ExtensionError("bottle.invalid", "没有可写入的漂流瓶", 422)
        with self.lock_for(book_id):
            self._ensure_idle(book_id)
            revision_id = new_revision_id()
            EpubRevisionService._running[book_id] = revision_id
        self._pending[revision_id] = {
            "op": OP_BOTTLE_WRITE,
            "entries": entries,
            "profiles": profiles,
            "avatar": avatar,
            "dropped": dropped,
        }
        self._write_initial_log(book_id, revision_id, operator_id, fmt)
        task_id = self._start_background(book_id, revision_id)
        EpubRevisionService.executor().submit(
            self._run_apply, book_id, revision_id, [], operator_id, fmt, source_path, task_id
        )
        audit.log_event(
            "epub_inplace.bottle_write",
            operator_id=operator_id,
            book_id=book_id,
            result="queued",
            revision_id=revision_id,
            entries=len(entries),
            dropped=dropped,
        )
        logger.info(
            "[EPUB_INPLACE] bottle write queued book_id=%s revision_id=%s entries=%s dropped=%s",
            book_id,
            revision_id,
            len(entries),
            dropped,
        )
        return {
            "revisionId": revision_id,
            "bookId": book_id,
            "status": STATUS_RUNNING,
            "backgroundTaskId": task_id,
            "entries": len(entries),
            "dropped": dropped,
        }

    def annotation_sources(self, book_id: int, operator_id: int, site_url: str = "") -> dict[str, Any]:
        try:
            counts = self._annotation_counts(int(book_id))
            reader_ids = set(counts)
            readers = {
                row.id: row
                for row in self.db.query(Reader).filter(Reader.id.in_(reader_ids)).all()
            } if reader_ids else {}
            users = []
            for reader_id, count in counts.items():
                if reader_id == operator_id:
                    continue
                reader = readers.get(reader_id)
                users.append(
                    {
                        "readerId": reader_id,
                        "nickname": self._reader_name(reader),
                        "avatar": self._avatar_url(reader, site_url),
                        "count": count,
                    }
                )
            users.sort(key=lambda item: (-item["count"], item["readerId"]))
            self_info = {
                "readerId": operator_id,
                "nickname": self._reader_name(readers.get(operator_id)),
                "count": counts.get(operator_id, 0),
            }
            total = sum(counts.values())
            return {
                "hasEpub": True,
                "total": total,
                "self": self_info,
                "othersTotal": total - self_info["count"],
                "users": users,
                "limits": {
                    "maxAnnotations": int(CONF.get("EPUB_VARIANT_MAX_ANNOTATIONS", 2000)),
                    "maxProfiles": int(CONF.get("EPUB_VARIANT_MAX_PROFILES", 1000)),
                },
            }
        finally:
            self.close()

    def bottles(self, book_id: int, source_path: str | Path) -> dict[str, Any]:
        book_id = int(book_id)
        path = Path(source_path)
        cached = self._read_bottles_cache(book_id)
        if isinstance(cached, dict) and cached.get("version"):
            recorded = cached.get("file") or {}
            stamp = file_stamp(path)
            if stamp and recorded.get("size") == stamp.get("size") and recorded.get("mtime") == stamp.get("mtime"):
                return self._bottles_response(cached, cached=True)
            return self._refresh_bottles(book_id, path)
        if cached == {}:
            if not self._has_social_entry(path):
                return self._bottles_response({}, cached=False)
            return self._refresh_bottles(book_id, path)
        return self._refresh_bottles(book_id, path)

    def _refresh_bottles(self, book_id: int, path: Path) -> dict[str, Any]:
        before = file_stamp(path)
        extracted = self._extract_bottles(path)
        unchanged = before and file_stamp(path) == before and not EpubRevisionService.running_for(book_id)
        if unchanged:
            self._store_bottles(book_id, extracted["cache"])
        else:
            logger.info("[EPUB_INPLACE] skip bottles cache book_id=%s changed=%s busy=%s", book_id, before != file_stamp(path), EpubRevisionService.running_for(book_id))
        return self._extracted_response(extracted)

    def _build_stage(self, book_id, revision_id, source, output, operator_id, report, rules) -> dict[str, Any]:
        request = self._pending.get(revision_id) or {}
        if request.get("op") == OP_BOTTLE_WRITE:
            return self._stage_bottle_write(book_id, revision_id, source, output, report, request)
        return self._stage_annotation_merge(book_id, revision_id, source, output, operator_id, report, request)

    def _stage_annotation_merge(self, book_id, revision_id, source, output, operator_id, report, request) -> dict:
        existing = self._read_social(source, book_id)
        payload, summary = self._merge_payload(book_id, request, operator_id, existing)
        report("merge", 18, {"annotations": len(payload["annotations"])})
        avatars = dict(existing["avatars"])
        avatars.update(payload.pop("collected_avatars"))
        keep = {
            str(profile.get("avatar") or "")
            for profile in payload["profiles"]
            if profile.get("avatar") and str(profile["avatar"]) not in avatars
        }
        options = self._build_options(
            book_id,
            revision_id,
            operator_id,
            report,
            label="书库批注",
            avatars=avatars,
            keep_avatar_refs=keep,
        )
        options.include_bottles = bool(payload["bottles"])
        options.include_reviews = bool(payload["reviews"])
        try:
            result = EpubExtensionBuilder().build(ExtensionBuildInput(source, output, payload, options))
        except ExtensionError as exc:
            raise self._inplace_error(exc) from exc
        summary.update(
            annotations=result.stats.annotations,
            stripped=result.stats.stripped,
            fragments=result.stats.fragments,
            unlocated=result.stats.unlocated,
            avatars=result.stats.avatars,
        )
        logger.info(
            "[EPUB_INPLACE] annotation merge built book_id=%s revision_id=%s summary=%s",
            book_id,
            revision_id,
            summary,
        )
        return {
            "stats": result.stats.as_dict(),
            "issues": result.issues,
            "sha256": result.sha256,
            "size": result.size,
            "hits": result.stats.fragments,
            "summary": summary,
            "social": result.social,
        }

    def _stage_bottle_write(self, book_id, revision_id, source, output, report, request) -> dict:
        existing = self._read_social(source, book_id)
        report("merge", 20, {"entries": len(request["entries"])})
        if existing["social"]:
            if not existing["extension"]:
                raise ExtensionError("bottle.file_invalid", "文件内缺失 extension.json，无法安全写回", 422)
            return self._rewrite_bottles(book_id, revision_id, source, output, existing, request)
        payload = {
            "profiles": request["profiles"],
            "annotations": [],
            "bottles": request["entries"],
            "reviews": [],
        }
        avatars = {}
        avatar_bytes = request.get("avatar")
        if avatar_bytes:
            avatars[avatar_bytes[0]] = avatar_bytes[1]
        options = self._build_options(
            book_id,
            revision_id,
            0,
            report,
            label="漂流瓶",
            avatars=avatars,
            keep_avatar_refs=set(),
        )
        if avatar_bytes:
            options.avatar_names = {avatar_bytes[0]: avatar_bytes[0]}
        options.include_annotations = False
        options.include_reviews = False
        options.include_bottles = True
        options.include_profiles = True
        options.strip_existing_annotations = False
        try:
            result = EpubExtensionBuilder().build(ExtensionBuildInput(source, output, payload, options))
        except ExtensionError as exc:
            raise self._inplace_error(exc) from exc
        return {
            "stats": result.stats.as_dict(),
            "issues": result.issues,
            "sha256": result.sha256,
            "size": result.size,
            "hits": result.stats.bottles,
            "summary": {
                "entries": len(request["entries"]),
                "dropped": int(request.get("dropped") or 0),
                "bottles": result.stats.bottles,
            },
            "social": result.social,
        }

    def _rewrite_bottles(self, book_id, revision_id, source, output, existing, request) -> dict:
        social = dict(existing["social"] or {})
        profiles = self._merge_bottle_profiles(social, request["profiles"])
        bottles = self._merge_bottles(social, request["entries"])
        social["profiles"] = profiles
        social["bottles"] = bottles
        social["generatedAt"] = utc_now()
        additions: dict[str, bytes] = {}
        new_profile_ids = {profile["id"] for profile in request["profiles"]}
        avatar_entry, avatar_data = request.get("avatar") or ("", b"")
        avatar_name = ""
        if avatar_entry and avatar_data:
            processor = AvatarProcessor(IssueCollector())
            processed = processor.process(avatar_data, avatar_entry)
            if processed:
                avatar_name = processor.avatar_name(processed.data, processed.ext, avatar_entry)
                additions[avatar_name] = processed.data
                for profile in profiles:
                    if profile.get("id") in new_profile_ids and profile.get("avatar") == avatar_entry:
                        profile["avatar"] = avatar_name
            for profile in profiles:
                if profile.get("id") in new_profile_ids and profile.get("avatar") == avatar_entry:
                    profile.pop("avatar", None)
        valid_avatars = set((existing.get("avatars") or {}).keys()) | set(additions)
        for profile in profiles:
            avatar = profile.get("avatar")
            if avatar and avatar not in valid_avatars:
                profile.pop("avatar", None)
        options = self._build_options(
            book_id,
            revision_id,
            0,
            lambda *args, **kwargs: None,
            label="漂流瓶",
            avatars={},
            keep_avatar_refs=set(),
        )
        variant_id = derive_variant_id(book_id, hashlib.sha256(json_bytes(social)).hexdigest())
        social_bytes = json_bytes(social)
        additions[SOCIAL_PATH] = social_bytes
        additions[EXTENSION_PATH] = self._updated_extension(existing, variant_id, social)
        with EpubArchive(source) as archive:
            opf = archive.find_opf()
            writer = PackageWriter(archive, opf, options)
            expected = writer.register(additions)
            sha256, size, validation = writer.write(
                output,
                {},
                additions,
                variant_id=variant_id,
                modified_at=self._modified_stamp(),
                expected=expected,
                removals=set(),
            )
        logger.info(
            "[EPUB_INPLACE] bottle rewrite book_id=%s revision_id=%s bottles=%s size=%s",
            book_id,
            revision_id,
            len(bottles),
            size,
        )
        return {
            "stats": {
                "annotations": validation["annotations"],
                "bottles": validation["bottles"],
                "reviews": validation["reviews"],
                "profiles": len(profiles),
                "unlocated": 0,
                "fragments": 0,
                "avatars": 1 if avatar_name else 0,
                "stripped": 0,
            },
            "issues": [],
            "sha256": sha256,
            "size": size,
            "hits": len(bottles),
            "summary": {
                "entries": len(request["entries"]),
                "dropped": int(request.get("dropped") or 0),
                "bottles": len(bottles),
            },
            "social": social,
        }

    def _after_apply(self, book_id: int, current: Path, log: dict[str, Any], outcome: dict[str, Any]) -> None:
        self._pending.pop(log.get("revisionId") or "", None)
        social = outcome.get("social")
        if not isinstance(social, dict):
            return
        cache = self._bottle_cache(current, social, outcome.get("sha256") or "")
        self._store_bottles(book_id, cache if cache["items"] else {})
        self.close()

    def _after_rollback(self, book_id: int, current: Path | None) -> None:
        if not current or not Path(current).is_file():
            return
        try:
            extracted = self._extract_bottles(Path(current))
        except ExtensionError:
            return
        self._store_bottles(book_id, extracted["cache"])
        self.close()

    def _audit_apply(self, book_id: int, revision_id: str, operator_id: int, log: dict[str, Any], hits: int) -> None:
        op = log.get("op")
        summary = log.get("summary") or {}
        action = "epub_inplace.annotation_merge" if op == OP_ANNOTATION_MERGE else "epub_inplace.bottle_write"
        audit.log_event(
            action,
            operator_id=operator_id,
            book_id=book_id,
            result="ok",
            revision_id=revision_id,
            op=op,
            scope=summary.get("scope"),
            mode=summary.get("mode"),
            write_profiles=summary.get("writeProfiles"),
            annotations=summary.get("annotations"),
            bottles=summary.get("bottles", summary.get("entries")),
            skipped=summary.get("skipped"),
            dropped=summary.get("dropped"),
            duration_ms=log.get("durationMs"),
            result_sha256=log.get("resultSha256"),
        )

    def _fail_log(self, book_id, revision_id, log, code, message, task_id):
        self._pending.pop(revision_id, None)
        op = (log or {}).get("op")
        if op in {OP_ANNOTATION_MERGE, OP_BOTTLE_WRITE}:
            audit.log_event(
                "epub_inplace.annotation_merge" if op == OP_ANNOTATION_MERGE else "epub_inplace.bottle_write",
                operator_id=int((log or {}).get("operatorId") or 0),
                book_id=book_id,
                result="failed",
                revision_id=revision_id,
                op=op,
                error=code,
                duration_ms=self._elapsed_ms((log or {}).get("startedAt")),
            )
        return super()._fail_log(book_id, revision_id, log, code, message, task_id)

    @staticmethod
    def _elapsed_ms(started_at: Any) -> int:
        try:
            started = datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return 0
        return int((datetime.now(timezone.utc) - started).total_seconds() * 1000)

    def _merge_request(self, book_id: int, request: dict[str, Any], operator_id: int) -> dict[str, Any]:
        scope = str(request.get("scope") or "self")
        if scope not in SCOPE_VALUES:
            raise ExtensionError("params.invalid", "scope 只接受 self / all / users", 400)
        mode = str(request.get("mode") or "overwrite")
        if mode not in MODE_VALUES:
            raise ExtensionError("params.invalid", "mode 只接受 overwrite / append", 400)
        write_profiles = request.get("writeProfiles")
        write_profiles = True if write_profiles is None else bool(write_profiles)
        reader_ids: list[int] = []
        if scope == "self":
            reader_ids = [int(operator_id)]
        elif scope == "users":
            raw = request.get("readerIds") if isinstance(request.get("readerIds"), list) else []
            reader_ids = sorted({int(item) for item in raw if str(item).isdigit()})
            if not reader_ids:
                raise ExtensionError("params.invalid", "选择用户时必须提供 readerIds", 400)
        sources = self.annotation_sources(book_id, operator_id)
        total = sources["total"] if scope == "all" else 0
        if scope == "users":
            counts = {item["readerId"]: item["count"] for item in sources["users"]}
            missing = [reader_id for reader_id in reader_ids if not counts.get(reader_id)]
            if missing:
                raise ExtensionError("inplace.reader_invalid", "指定的读者没有本书可见批注", 400)
            total = sum(counts[reader_id] for reader_id in reader_ids)
        elif scope == "self":
            total = sources["self"]["count"]
        if total <= 0:
            raise ExtensionError("inplace.no_annotations", "没有可合并的批注", 422)
        return {
            "scope": scope,
            "mode": mode,
            "writeProfiles": write_profiles,
            "readerIds": reader_ids,
            "total": total,
        }

    def _merge_payload(self, book_id, request, operator_id, existing) -> tuple[dict, dict]:
        limit = int(CONF.get("EPUB_VARIANT_MAX_ANNOTATIONS", 2000))
        collected, collected_avatars = EpubAnnotationSource(self.db).collect(
            book_id,
            include_annotations=True,
            include_reviews=False,
            max_annotations=limit,
            reader_ids=request["readerIds"] or None,
            max_readers=int(CONF.get("SYNC_SHARED_MAX_USERS", CONF.get("SYNC_SHARED_NOTES_MAX_USERS", 20))),
        )
        social = existing["social"] or {}
        existing_annotations = self._dict_list(social.get("annotations"))
        existing_profiles = self._dict_list(social.get("profiles"))
        existing_bottles = self._dict_list(social.get("bottles"))
        existing_reviews = self._dict_list(social.get("reviews"))
        known_note_ids = {str(item.get("noteId") or "") for item in existing_annotations}
        known_ids = {str(item.get("id") or "") for item in existing_annotations}
        profiles: dict[str, dict] = {str(item["id"]): dict(item) for item in existing_profiles if item.get("id")}
        collected_avatars = dict(collected_avatars or {})
        fresh: list[dict] = []
        skipped = 0
        for note in collected["annotations"]:
            author = note.get("author") if isinstance(note.get("author"), dict) else {}
            note.pop("author", None)
            note_id = str(note.get("noteId") or "")
            item_id = str(note.get("id") or "")
            if request["mode"] == "append" and (
                (note_id and note_id in known_note_ids) or (item_id and item_id in known_ids)
            ):
                skipped += 1
                continue
            if request["writeProfiles"] and author.get("readerId"):
                profile_id = profile_id_for_reader(author["readerId"])
                profile = profiles.setdefault(
                    profile_id,
                    {"id": profile_id, "nickname": author.get("nickname") or "匿名读者"},
                )
                if author.get("avatar"):
                    profile["avatar"] = str(author["avatar"])
                note["author"] = profile_id
            fresh.append(note)
        if request["mode"] == "overwrite":
            annotations = fresh
        else:
            annotations = existing_annotations + fresh
        used = {
            str(item.get("author") or "")
            for item in annotations + existing_bottles + existing_reviews
        }
        final_profiles = [profile for profile_id, profile in profiles.items() if profile_id in used]
        payload = {
            "profiles": final_profiles,
            "annotations": annotations,
            "bottles": existing_bottles,
            "reviews": existing_reviews,
            "collected_avatars": collected_avatars,
        }
        summary = {
            "scope": request["scope"],
            "mode": request["mode"],
            "writeProfiles": request["writeProfiles"],
            "readerIds": request["readerIds"],
            "collected": len(collected["annotations"]),
            "skipped": skipped,
            "annotations": len(annotations),
        }
        logger.info(
            "[EPUB_INPLACE] merge payload book_id=%s summary=%s avatars=%s",
            book_id,
            summary,
            len(collected_avatars),
        )
        return payload, summary

    def _build_options(self, book_id, revision_id, operator_id, report, *, label, avatars, keep_avatar_refs):
        def progress(stage: str, value: int, data: dict | None = None) -> None:
            report(STAGE_MAP.get(stage, stage), value, data or {})

        return BuildOptions(
            book_id=int(book_id),
            source_title=self._book_title(book_id),
            source_hash=f"cloud-{int(book_id)}-epub",
            label=label,
            task_id=revision_id,
            avatars=avatars,
            keep_avatar_refs=keep_avatar_refs,
            include_annotations=True,
            include_bottles=True,
            include_reviews=True,
            include_avatars=True,
            include_profiles=True,
            max_annotations=int(CONF.get("EPUB_VARIANT_MAX_ANNOTATIONS", 2000)),
            max_reviews=int(CONF.get("EPUB_VARIANT_MAX_REVIEWS", 50)),
            max_profiles=int(CONF.get("EPUB_VARIANT_MAX_PROFILES", 1000)),
            max_social_bytes=int(CONF.get("EPUB_VARIANT_MAX_SOCIAL_MB", 24)) * 1024 * 1024,
            max_source_bytes=int(CONF.get("EPUB_VARIANT_MAX_MB", 500)) * 1024 * 1024,
            max_output_bytes=int(CONF.get("EPUB_VARIANT_MAX_OUTPUT_MB", 600)) * 1024 * 1024,
            max_entries=int(CONF.get("EPUB_VARIANT_MAX_ENTRIES", 20000)),
            max_zip_ratio=int(CONF.get("EPUB_VARIANT_ZIP_MAX_RATIO", 100)),
            strip_signature=bool(CONF.get("EPUB_VARIANT_STRIP_SIGNATURE", False)),
            allow_existing_extension=True,
            strip_existing_annotations=True,
            bottle_dedupe="id",
            operator_id=int(operator_id),
            progress_callback=progress,
        )

    def _bottle_entries(self, book_id: int, request: dict[str, Any], operator_id: int) -> tuple[list[dict], list[dict], tuple | None, int]:
        raw_items = request.get("add")
        raw_items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
        dropped = max(0, len(raw_items) - MAX_BOTTLE_BATCH)
        if dropped:
            logger.warning("[EPUB_INPLACE] bottle batch truncated book_id=%s dropped=%s", book_id, dropped)
            raw_items = raw_items[:MAX_BOTTLE_BATCH]
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        default_nickname = self._reader_nickname(operator_id)
        writer_guid = self._reader_guid(operator_id)
        writer_key = bottle_writer_key(book_id, writer_guid) if writer_guid else ""
        if not writer_key:
            logger.warning(
                "[EPUB_INPLACE] bottle writer key unavailable book_id=%s operator_id=%s",
                book_id,
                operator_id,
            )
        entries: list[dict] = []
        profiles: dict[str, dict] = {}
        avatar_ref = ""
        avatar_bytes = b""
        avatar = request.get("avatar")
        if isinstance(avatar, str) and avatar and not avatar.startswith(("http://", "https://", "data:")):
            data = self._read_static_avatar(avatar)
            if data:
                avatar_ref = writer_key or avatar_basename(avatar)
                avatar_bytes = data
        for raw in raw_items:
            message = clean_text(raw.get("message"), 500).strip()
            address = clean_text(raw.get("address"), 40).strip()
            consent = raw.get("addressConsent") is True
            nickname = clean_text(raw.get("nickname") or default_nickname, 40).strip() or "匿名读者"
            if not message:
                raise ExtensionError("bottle.invalid", "留言不能为空", 422)
            if address:
                if address.startswith(("http://", "https://", "data:")):
                    raise ExtensionError("bottle.invalid", "地址不能是链接", 422)
                if not consent:
                    raise ExtensionError("bottle.consent_required", "必须确认地址公开同意", 400)
            elif consent:
                raise ExtensionError("bottle.invalid", "地址不能为空", 422)
            use_avatar = raw.get("useAvatar") is not False
            profile_id = profile_id_for_name(nickname if use_avatar else f"{nickname}#noavatar")
            profile = profiles.setdefault(profile_id, {"id": profile_id, "nickname": nickname})
            if avatar_ref and use_avatar:
                profile["avatar"] = avatar_ref
            created_at = now
            entry = {
                "id": "bt-" + hashlib.sha1(
                    f"{book_id}{message}{address}{created_at}".encode()
                ).hexdigest()[:12],
                "author": profile_id,
                "message": message,
                "createdAt": created_at,
            }
            if address:
                entry["address"] = address
            if writer_key:
                entry["writerKey"] = writer_key
                replaced_index = next(
                    (
                        index
                        for index, item in enumerate(entries)
                        if item.get("writerKey") == writer_key
                    ),
                    None,
                )
                if replaced_index is not None:
                    entries[replaced_index] = entry
                    continue
            entries.append(entry)
        used_profiles = {str(entry.get("author") or "") for entry in entries}
        final_profiles = [profile for profile in profiles.values() if profile["id"] in used_profiles]
        logger.info(
            "[EPUB_INPLACE] bottle entries prepared book_id=%s operator_id=%s writer_key=%s raw=%s entries=%s dropped=%s",
            book_id,
            operator_id,
            writer_key,
            len(raw_items),
            len(entries),
            dropped,
        )
        avatar = (avatar_ref, avatar_bytes) if avatar_bytes else None
        return entries, final_profiles, avatar, dropped

    def _read_social(self, source: Path, book_id: int = 0) -> dict[str, Any]:
        result: dict[str, Any] = {"social": {}, "avatars": {}, "extension": {}, "bookId": int(book_id)}
        with EpubArchive(source) as archive:
            names = archive.names
            if SOCIAL_PATH in names:
                try:
                    social = json.loads(archive.read(SOCIAL_PATH))
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise ExtensionError("bottle.file_invalid", "文件内 social.json 不是合法 JSON", 422) from exc
                result["social"] = social if isinstance(social, dict) else {}
            if EXTENSION_PATH in names:
                try:
                    extension = json.loads(archive.read(EXTENSION_PATH))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    extension = {}
                result["extension"] = extension if isinstance(extension, dict) else {}
            for name in names:
                if not name.startswith(AVATAR_PREFIX):
                    continue
                data = archive.read(name)
                result["avatars"][name] = data
        return result

    def _extract_bottles(self, path: Path) -> dict[str, Any]:
        try:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                if SOCIAL_PATH not in names:
                    return {"hasExtension": False, "items": [], "cache": {}}
                social = json.loads(zf.read(SOCIAL_PATH).decode("utf-8"))
        except (zipfile.BadZipFile, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.warning("[EPUB_INPLACE] extract bottles failed book=%s err=%s", path.name, exc)
            raise ExtensionError("bottle.file_invalid", "无法读取文件内的漂流瓶数据", 422) from exc
        if not isinstance(social, dict):
            raise ExtensionError("bottle.file_invalid", "文件内 social.json 结构不正确", 422)
        items = self._bottle_items(social)
        cache = {} if not items else self._bottle_cache(path, social, file_sha256(path))
        return {
            "hasExtension": True,
            "items": items,
            "cache": cache,
        }

    def _bottle_items(self, social: dict) -> list[dict]:
        profiles = {
            str(item.get("id")): item
            for item in self._dict_list(social.get("profiles"))
            if item.get("id")
        }
        items = []
        for bottle in self._dict_list(social.get("bottles")):
            profile = profiles.get(str(bottle.get("author") or "")) or {}
            items.append(
                {
                    "id": str(bottle.get("id") or ""),
                    "author": str(bottle.get("author") or ""),
                    "address": str(bottle.get("address") or ""),
                    "message": str(bottle.get("message") or ""),
                    "nickname": str(profile.get("nickname") or "匿名读者"),
                    "avatar": str(profile.get("avatar") or ""),
                    "createdAt": str(bottle.get("createdAt") or ""),
                }
            )
        items.sort(key=lambda item: (item["createdAt"], item["id"]), reverse=True)
        return items

    def _bottle_cache(self, path: Path, social: dict, sha256: str) -> dict[str, Any]:
        return {
            "version": 1,
            "extractedAt": utc_now(),
            "hasExtension": True,
            "file": {**file_stamp(path), "sha256": sha256},
            "items": self._bottle_items(social),
        }

    def _bottles_response(self, cache: dict, cached: bool) -> dict[str, Any]:
        items = self._dict_list(cache.get("items"))
        return {
            "err": "ok",
            "hasExtension": bool(cache.get("hasExtension")),
            "cached": bool(cached),
            "extractedAt": str(cache.get("extractedAt") or ""),
            "total": len(items),
            "items": items,
        }

    def _extracted_response(self, extracted: dict[str, Any]) -> dict[str, Any]:
        cache = extracted.get("cache") or {}
        return self._bottles_response(
            {
                "hasExtension": extracted["hasExtension"],
                "extractedAt": (cache or {}).get("extractedAt") or "",
                "items": extracted["items"],
            },
            cached=False,
        )

    def _has_social_entry(self, path: Path) -> bool:
        try:
            with zipfile.ZipFile(path) as zf:
                return SOCIAL_PATH in zf.namelist()
        except (zipfile.BadZipFile, OSError) as exc:
            raise ExtensionError("bottle.file_invalid", "无法打开 EPUB 文件", 422) from exc

    def _read_bottles_cache(self, book_id: int) -> Any:
        try:
            row = self.db.query(Item).filter(Item.book_id == int(book_id)).one_or_none()
        except Exception:
            logger.warning("[EPUB_INPLACE] read bottles cache failed book_id=%s", book_id, exc_info=True)
            return None
        raw = getattr(row, "bottles", None) if row is not None else None
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None

    def _store_bottles(self, book_id: int, cache: dict) -> None:
        try:
            db = self.db
            row = db.query(Item).filter(Item.book_id == int(book_id)).one_or_none()
            if row is None:
                row = Item()
                row.book_id = int(book_id)
                db.add(row)
            row.bottles = json.dumps(cache or {}, ensure_ascii=False)
            db.commit()
            logger.info(
                "[EPUB_INPLACE] bottles cache saved book_id=%s empty=%s",
                book_id,
                not cache,
            )
        except Exception:
            logger.exception("[EPUB_INPLACE] store bottles cache failed book_id=%s", book_id)
            try:
                self.db.rollback()
            except Exception:
                pass

    def _merge_bottle_profiles(self, social: dict, profiles: list[dict]) -> list[dict]:
        merged = {str(item.get("id")): dict(item) for item in self._dict_list(social.get("profiles")) if item.get("id")}
        for profile in profiles:
            merged[profile["id"]] = dict(profile)
        return list(merged.values())

    def _merge_bottles(self, social: dict, entries: list[dict]) -> list[dict]:
        result = [dict(item) for item in self._dict_list(social.get("bottles")) if item.get("id")]
        replaced = 0
        for entry in entries:
            item = {key: value for key, value in entry.items() if key != "addressConsent"}
            writer_key = str(item.get("writerKey") or "")
            matching = [
                index
                for index, old in enumerate(result)
                if writer_key and str(old.get("writerKey") or "") == writer_key
            ]
            if matching:
                result[matching[0]] = item
                for index in reversed(matching[1:]):
                    result.pop(index)
                replaced += 1
                continue
            id_index = next(
                (
                    index
                    for index, old in enumerate(result)
                    if str(old.get("id") or "") == str(item.get("id") or "")
                ),
                None,
            )
            if id_index is not None:
                result[id_index] = item
                replaced += 1
            else:
                result.append(item)
        logger.info(
            "[EPUB_INPLACE] merge bottles entries=%s replaced=%s appended=%s total=%s",
            len(entries),
            replaced,
            len(entries) - replaced,
            len(result),
        )
        return result

    def _updated_extension(self, existing: dict, variant_id: str, social: dict) -> bytes:
        extension = dict(existing.get("extension") or {})
        extension.setdefault("schema", "https://mybooks.top/ns/epub#extension")
        extension.setdefault("version", "1.0")
        extension.setdefault("files", {"social": SOCIAL_PATH})
        extension.setdefault(
            "settings",
            {
                "revisionMarkup": "none",
                "annotationMarkup": "inline",
                "annotationDetail": "social",
                "avatarMode": "embedded",
            },
        )
        stats = dict(extension.get("stats") or {})
        stats.update(
            annotations=len(self._dict_list(social.get("annotations"))),
            bottles=len(self._dict_list(social.get("bottles"))),
            reviews=len(self._dict_list(social.get("reviews"))),
            profiles=len(self._dict_list(social.get("profiles"))),
        )
        extension.update(generatedAt=social.get("generatedAt") or utc_now(), stats=stats)
        variant = dict(extension.get("variant") or {})
        variant["id"] = variant_id
        variant["hash"] = f"cloud-{existing.get('bookId') or ''}-epub-{variant_id}"
        extension["variant"] = variant
        book = dict(extension.get("book") or {})
        book.setdefault("id", int(existing.get("bookId") or 0))
        book.setdefault("title", self._book_title(existing.get("bookId") or 0))
        book.setdefault("sourceHash", f"cloud-{int(existing.get('bookId') or 0)}-epub")
        extension["book"] = book
        extension.setdefault("generator", {"name": "mybooks-epub-extension", "version": "1.0"})
        return json_bytes(extension)

    def _annotation_counts(self, book_id: int) -> dict[int, int]:
        rows = (
            self.db.query(ReadingRecord)
            .filter(
                ReadingRecord.kind == ReadingRecord.KIND_NOTES,
                ReadingRecord.book_id == int(book_id),
                ReadingRecord.deleted_at.is_(None),
            )
            .all()
        )
        counts: dict[int, int] = {}
        disabled: dict[int, bool] = {}
        for row in rows:
            payload = row.payload or {}
            if payload.get("deleted") or payload.get("deletedAt"):
                continue
            if str(payload.get("type") or "annotation").lower() in SKIP_NOTE_TYPES:
                continue
            if row.reader_id not in disabled:
                disabled[row.reader_id] = ShareAnnotationsCache.is_disabled(self.db, row.reader_id)
            if disabled[row.reader_id]:
                continue
            counts[row.reader_id] = counts.get(row.reader_id, 0) + 1
        return counts

    def _reader_nickname(self, reader_id: int) -> str:
        if not reader_id:
            return "管理员"
        reader = self.db.query(Reader).filter(Reader.id == int(reader_id)).one_or_none()
        return self._reader_name(reader) or "管理员"

    def _reader_guid(self, reader_id: int) -> str:
        if not reader_id:
            return ""
        reader = self.db.query(Reader).filter(Reader.id == int(reader_id)).one_or_none()
        if reader is None:
            logger.warning("[EPUB_INPLACE] reader not found for bottle guid reader_id=%s", reader_id)
            return ""
        guid = str(getattr(reader, "guid", "") or "").strip()
        if guid:
            return guid
        candidate = Reader.generate_guid()
        try:
            updated = (
                self.db.query(Reader)
                .filter(
                    Reader.id == int(reader_id),
                    or_(Reader.guid.is_(None), Reader.guid == ""),
                )
                .update({Reader.guid: candidate}, synchronize_session=False)
            )
            self.db.commit()
            reader = self.db.query(Reader).filter(Reader.id == int(reader_id)).one_or_none()
            guid = str(getattr(reader, "guid", "") or "").strip()
            logger.info(
                "[EPUB_INPLACE] reader guid backfilled reader_id=%s updated=%s has_guid=%s",
                reader_id,
                updated,
                bool(guid),
            )
            return guid
        except Exception:
            logger.warning(
                "[EPUB_INPLACE] reader guid backfill failed reader_id=%s",
                reader_id,
                exc_info=True,
            )
            self.db.rollback()
            return ""

    @staticmethod
    def _reader_name(reader) -> str:
        if reader is None:
            return ""
        return str(getattr(reader, "name", "") or getattr(reader, "username", "") or "")

    @staticmethod
    def _avatar_url(reader, site_url: str) -> str:
        if reader is None or not reader.avatar:
            return ""
        avatar = str(reader.avatar)
        if avatar.startswith("http"):
            return avatar.replace("http://", "https://")
        prefix = site_url or ""
        return f"{prefix}/avatar/{avatar}"

    @staticmethod
    def _read_static_avatar(name: str) -> bytes:
        base = Path(CONF.get("static_path", "") or "")
        if not base.is_dir():
            return b""
        candidate = (base / "avatar" / avatar_basename(name)).resolve()
        base_resolved = base.resolve()
        if base_resolved not in candidate.parents:
            return b""
        try:
            if candidate.suffix.lower() == ".svg":
                fallback = candidate.with_suffix(".png")
                if fallback.is_file() and base_resolved in fallback.resolve().parents:
                    logger.info(
                        "[EPUB_INPLACE] avatar svg fallback name=%s fallback=%s",
                        candidate.name,
                        fallback.name,
                    )
                    return fallback.read_bytes()
            return candidate.read_bytes()
        except OSError:
            return b""

    def _book_title(self, book_id: int) -> str:
        if self.calibre_db is None:
            return ""
        try:
            books = self.calibre_db.get_data_as_dict(ids=[int(book_id)])
        except Exception:
            return ""
        return str((books[0] or {}).get("title") or "") if books else ""

    @staticmethod
    def _dict_list(value: Any) -> list[dict]:
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict)]

    @staticmethod
    def _modified_stamp() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
