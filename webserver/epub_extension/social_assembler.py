"""
组装 social.json 与 extension.json，并做体积与字段校验
@author: PoxenStudio, 2026
"""

import hashlib
import json
import posixpath
from datetime import datetime, timezone

from .errors import IssueCollector, PayloadError, PreflightError
from .models import BuildOptions, BuildStats
from .parsers import ParsedPayload
from .social import AvatarProcessor


class SocialAssembler:
    def __init__(self, issues: IssueCollector):
        self.issues = issues
        self.avatars: dict[str, tuple[str, bytes, str]] = {}

    def assemble(
        self,
        parsed: ParsedPayload,
        options: BuildOptions,
        stats: BuildStats,
    ) -> dict:
        profiles: list[dict] = []
        avatar_processor = AvatarProcessor(self.issues) if options.include_avatars else None
        avatar_by_source: dict[str, str] = {}
        needs_author = (options.include_reviews and parsed.reviews) or (
            options.include_bottles and parsed.bottles
        )
        if not options.include_profiles and needs_author:
            raise PayloadError("params.profiles_required", "关闭作者档案时不能导出评论或漂流瓶")
        for profile in parsed.profiles.values():
            if not options.include_profiles:
                break
            source = profile.avatar
            if avatar_processor and source:
                raw = options.avatars.get(source) or options.avatars.get(profile.id) or b""
                if raw:
                    if source not in avatar_by_source:
                        result = avatar_processor.process(raw, profile.id)
                        if result:
                            name = avatar_processor.avatar_name(
                                result.data,
                                result.ext,
                                options.avatar_names.get(source, ""),
                            )
                            avatar_by_source[source] = name
                            self.avatars[name] = (name, result.data, result.media_type)
                    profile.avatar = avatar_by_source.get(source, "")
                elif source in options.keep_avatar_refs:
                    profile.avatar = source
                else:
                    profile.avatar = ""
            else:
                profile.avatar = ""
            profiles.append(profile.as_dict())
        stats.profiles = len(profiles)
        stats.avatars = len(self.avatars)
        annotations = [item.as_dict() for item in parsed.annotations] if options.include_annotations else []
        if not options.include_profiles:
            for item in annotations:
                item.pop("author", None)
        bottles = [item.as_dict() for item in parsed.bottles] if options.include_bottles else []
        reviews = [item.as_dict() for item in parsed.reviews] if options.include_reviews else []
        stats.annotations = len(annotations)
        stats.bottles = len(bottles)
        stats.reviews = len(reviews)
        return {
            "schema": "https://mybooks.top/ns/epub#social",
            "version": "1.0",
            "generatedAt": options.created_at or datetime.now(timezone.utc).isoformat(),
            "profiles": profiles,
            "annotations": annotations,
            "bottles": bottles,
            "reviews": reviews,
            "total": {"reviews": len(reviews)},
        }

    def extension(
        self,
        options: BuildOptions,
        variant_id: str,
        stats: BuildStats,
        *,
        has_style: bool,
    ) -> dict:
        files = {"social": "mybooks/social.json"}
        if has_style and options.include_annotations:
            files["style"] = "mybooks/anno.css"
        source_format = "epub"
        if options.source_hash.startswith("cloud-"):
            parts = options.source_hash.split("-")
            if len(parts) >= 3:
                source_format = parts[2]
        return {
            "schema": "https://mybooks.top/ns/epub#extension",
            "version": "1.0",
            "generator": {
                "name": "MyBooks",
                "version": "4.12.0",
                "taskId": options.task_id,
            },
            "createdAt": options.created_at or datetime.now(timezone.utc).isoformat(),
            "book": {
                "id": options.book_id,
                "sourceHash": options.source_hash or f"cloud-{options.book_id}-epub",
                "title": options.source_title,
                "sourceSha256": options.source_sha256,
                "sourceModified": options.source_modified,
            },
            "variant": {
                "id": variant_id,
                "hash": f"cloud-{options.book_id}-{source_format}-{variant_id}",
                "label": options.label,
                "description": options.description,
                "source": "admin",
            },
            "files": files,
            "settings": {
                "revisionMarkup": "none",
                "annotationMarkup": "inline",
                "annotationDetail": "social",
                "avatarMode": "embedded",
            },
            "stats": stats.as_dict(),
            "reader": {"minVersion": "0.11.0"},
        }


def derive_variant_id(book_id: int, fingerprint: str) -> str:
    return "share-" + hashlib.sha1(f"{book_id}:{fingerprint}".encode()).hexdigest()[:10]


def json_bytes(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=False).encode("utf-8")


def validate_social(social: dict, max_bytes: int = 24 * 1024 * 1024) -> None:
    raw = json_bytes(social)
    if len(raw) > max_bytes:
        raise PreflightError("social.too_large", "social.json 超过体积上限")
    profile_ids = {item["id"] for item in social.get("profiles", [])}
    for collection in ("annotations", "bottles", "reviews"):
        for item in social.get(collection, []):
            author = item.get("author")
            if author and author not in profile_ids:
                raise PreflightError("social.author_missing", f"{collection} 引用了不存在的作者 {author}")
    for bottle in social.get("bottles", []):
        if not bottle.get("message"):
            raise PreflightError("bottle.invalid", "漂流瓶缺少留言")
        if (bottle.get("address") or "").startswith(("http://", "https://", "data:")):
            raise PreflightError("bottle.invalid", "地址不能是链接")


def social_path_for_chapter(chapter_href: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(chapter_href), "mybooks/social.json"))
