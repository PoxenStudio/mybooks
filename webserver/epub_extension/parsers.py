"""
解析批注、漂流瓶、评论、档案请求负载并生成幂等指纹
@author: PoxenStudio, 2026
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .errors import IssueCollector, PayloadError
from .models import Annotation, Bottle, Locator, Profile, Review

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
NAMED_COLORS = {"red", "yellow", "green", "blue", "violet"}
ANNOTATION_STYLES = {"highlight", "underline", "squiggly"}
SKIP_TYPES = {"bookmark", "ink", "excerpt"}
MIN_ANCHOR_CHARS = 4


def as_list(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        if isinstance(value.get("items"), list):
            value = value["items"]
        elif isinstance(value.get("annotations"), list):
            value = value["annotations"]
        elif isinstance(value.get("bottles"), list):
            value = value["bottles"]
        elif isinstance(value.get("reviews"), list):
            value = value["reviews"]
        elif isinstance(value.get("profiles"), list):
            value = value["profiles"]
        else:
            return [value]
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def clean_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return text[:limit]


def iso_time(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat()


def stable_id(prefix: str, *parts: Any) -> str:
    raw = "\x1f".join(str(part or "") for part in parts)
    return f"{prefix}{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]}"


def valid_item_id(value: Any, prefix: str) -> str:
    text = str(value or "")
    if text.startswith(prefix) and ID_RE.match(text):
        return text
    return ""


@dataclass
class ParsedPayload:
    profiles: dict[str, Profile] = field(default_factory=dict)
    annotations: list[Annotation] = field(default_factory=list)
    bottles: list[Bottle] = field(default_factory=list)
    reviews: list[Review] = field(default_factory=list)


class ParserSet:
    def __init__(self, issues: IssueCollector | None = None):
        self.issues = issues or IssueCollector()
        self._authors: dict[str, str] = {}
        self._profiles: dict[str, Profile] = {}

    def parse(
        self,
        payload: dict[str, Any] | str | bytes,
        *,
        max_annotations: int = 2000,
        max_reviews: int = 50,
        max_profiles: int = 1000,
        bottle_dedupe: str = "author",
    ) -> ParsedPayload:
        if isinstance(payload, (bytes, bytearray)):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PayloadError("payload.invalid", "请求体不是合法的 UTF-8") from exc
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise PayloadError("payload.invalid", "请求体不是合法的 JSON") from exc
        if not isinstance(payload, dict):
            raise PayloadError("payload.invalid", "请求体必须是 JSON 对象")
        result = ParsedPayload()
        for raw in as_list(payload.get("profiles")):
            key = self._author_key(raw)
            if key:
                self._register_author(raw, key)
        result.annotations = self._annotations(
            as_list(payload.get("annotations")), max_annotations
        )
        result.bottles = self._bottles(as_list(payload.get("bottles")), bottle_dedupe)
        result.reviews = self._reviews(as_list(payload.get("reviews")), max_reviews)
        result.profiles = dict(self._profiles)
        if len(result.profiles) > max_profiles:
            kept: dict[str, Profile] = {}
            used = {item.author_id for item in result.annotations + result.bottles + result.reviews}
            for profile_id, profile in result.profiles.items():
                if profile_id in used and len(kept) < max_profiles:
                    kept[profile_id] = profile
            result.profiles = kept
        return result

    def _author_key(self, raw: dict[str, Any]) -> str:
        author = raw.get("author")
        if isinstance(author, dict):
            raw = {**raw, **author}
        for field_name in ("authorKey", "readerId", "authorId", "profileId"):
            if raw.get(field_name) not in (None, ""):
                return f"{field_name}:{raw[field_name]}"
        if isinstance(author, str) and author:
            return f"ref:{author}"
        raw_id = str(raw.get("id") or "")
        if raw_id.startswith("p-"):
            return f"ref:{raw_id}"
        nickname = raw.get("nickname") or raw.get("authorName")
        if nickname:
            return f"name:{nickname}"
        return ""

    def _register_author(self, raw: dict[str, Any], key: str) -> str:
        if key in self._authors:
            return self._authors[key]
        author = raw.get("author")
        requested = str(raw.get("id") or "")
        if isinstance(author, dict):
            author_id = str(author.get("id") or "")
            if author_id.startswith("p-"):
                requested = author_id
            raw = {**author, **raw}
        if requested.startswith("p-") and ID_RE.match(requested) and requested not in self._profiles:
            profile_id = requested
        else:
            profile_id = f"p-{len(self._authors) + 1:04d}"
            while profile_id in self._profiles:
                profile_id = f"p-{len(self._authors) + 2:04d}"
        nickname = clean_text(
            raw.get("nickname") or raw.get("authorName") or raw.get("name"), 40
        ).strip() or "匿名读者"
        avatar = raw.get("avatar") or raw.get("avatarPath") or ""
        if not isinstance(avatar, str):
            avatar = ""
        self._authors[key] = profile_id
        self._profiles[profile_id] = Profile(
            id=profile_id,
            nickname=nickname,
            avatar=avatar if not avatar.startswith(("http://", "https://", "data:")) else "",
        )
        return profile_id

    def _author(self, raw: dict[str, Any]) -> str:
        key = self._author_key(raw)
        if not key:
            return ""
        return self._register_author(raw, key)

    def _annotations(self, raw_items: list[dict[str, Any]], limit: int) -> list[Annotation]:
        items: list[Annotation] = []
        for raw in raw_items:
            item_type = str(raw.get("type") or raw.get("kind") or "annotation").lower()
            if item_type in SKIP_TYPES or raw.get("deleted") or raw.get("deletedAt"):
                continue
            note = clean_text(raw.get("note") or raw.get("content") or raw.get("text"), 3000)
            style = str(raw.get("style") or "").lower()
            if style not in ANNOTATION_STYLES:
                style = ""
            if not note and not style:
                continue
            locator = Locator.from_dict(raw.get("locator") if isinstance(raw.get("locator"), dict) else raw)
            note_id = str(raw.get("noteId") or raw.get("note_id") or "")
            item_id = valid_item_id(raw.get("id"), "an-")
            if not item_id:
                item_id = stable_id("an-", note_id or "manual", locator.href, locator.quote_text, note)
            color = str(raw.get("color") or "yellow").lower()
            custom_color = ""
            if re.match(r"^#[0-9a-f]{6}$", color):
                custom_color = color
                color = ""
            elif color not in NAMED_COLORS:
                color = "yellow"
            created = iso_time(raw.get("createdAt") or raw.get("createTime"))
            updated = iso_time(raw.get("updatedAt") or raw.get("updateTime")) or created
            anchor_length = len(re.sub(r"\s+", "", locator.quote_text))
            annotation = Annotation(
                id=item_id,
                note_id=note_id,
                author_id=self._author(raw),
                style=style,
                color=color,
                custom_color=custom_color,
                note=note,
                locator=locator,
                created_at=created,
                updated_at=updated,
                global_match=bool(raw.get("global") or raw.get("globalMatch")),
                weak_anchor=0 < anchor_length < MIN_ANCHOR_CHARS,
            )
            if not locator.quote_text and not locator.cfi and locator.chapter_index is None:
                self.issues.add(
                    "annotation.skipped",
                    "批注缺少可定位引文",
                    item_id=item_id,
                )
                continue
            items.append(annotation)
        items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        if len(items) > limit:
            self.issues.add("annotation.truncated", f"批注超过 {limit} 条，已截断")
            items = items[:limit]
        items.sort(key=lambda item: item.id)
        return items

    def _bottles(self, raw_items: list[dict[str, Any]], dedupe: str = "author") -> list[Bottle]:
        by_author: dict[str, Bottle] = {}
        order: list[str] = []
        by_id = dedupe == "id"
        for raw in raw_items:
            if not by_id and raw.get("addressConsent") is not True:
                raise PayloadError(
                    "bottle.consent_required",
                    "漂流瓶必须显式确认地址公开同意 addressConsent=true",
                )
            message = clean_text(raw.get("message") or raw.get("content"), 500).strip()
            address = clean_text(raw.get("address"), 40).strip()
            author = self._author(raw)
            if not message or not address or not author:
                self.issues.add(
                    "bottle.invalid",
                    "漂流瓶缺少留言、地址或作者",
                    item_id=str(raw.get("id") or ""),
                )
                continue
            created = iso_time(raw.get("createdAt") or raw.get("createTime"))
            item_id = valid_item_id(raw.get("id"), "bt-") or stable_id("bt-", author)
            bottle = Bottle(
                id=item_id,
                author_id=author,
                address=address,
                message=message,
                locator=Locator.from_dict(raw.get("locator") if isinstance(raw.get("locator"), dict) else raw),
                annotation_id=str(raw.get("annotationId") or ""),
                created_at=created,
            )
            bucket = item_id if by_id else author
            if bucket not in by_author:
                order.append(bucket)
            by_author[bucket] = bottle
        return [by_author[key] for key in order]

    def _reviews(self, raw_items: list[dict[str, Any]], limit: int) -> list[Review]:
        items: list[Review] = []
        for raw in raw_items:
            status = str(raw.get("status") or "approved").lower()
            if status != "approved" or raw.get("deleted") or raw.get("deletedAt"):
                continue
            try:
                rating = int(raw.get("rating") if raw.get("rating") is not None else raw.get("score"))
            except (TypeError, ValueError):
                rating = -1
            if not 0 <= rating <= 10:
                self.issues.add("review.invalid", "评论评分必须在 0 到 10", item_id=str(raw.get("id") or ""))
                continue
            review_id = raw.get("reviewId") or raw.get("id")
            try:
                review_id_int = int(review_id)
            except (TypeError, ValueError):
                review_id_int = None
            item_id = valid_item_id(raw.get("id"), "rv-") or stable_id("rv-", review_id)
            created = iso_time(raw.get("createdAt") or raw.get("createTime"))
            updated = iso_time(raw.get("updatedAt") or raw.get("updateTime")) or created
            items.append(
                Review(
                    id=item_id,
                    author_id=self._author(raw),
                    rating=rating,
                    comment=clean_text(raw.get("comment") or raw.get("content"), 5000),
                    review_id=review_id_int,
                    created_at=created,
                    updated_at=updated,
                )
            )
        items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        if len(items) > limit:
            self.issues.add("review.truncated", f"评论超过 {limit} 条，仅收录最近 {limit} 条")
            items = items[:limit]
        items.sort(key=lambda item: item.id)
        return items


def fingerprint_payload(payload: dict[str, Any], source_sha256: str) -> str:
    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: normalize(value[key]) for key in sorted(value) if key not in {"taskId", "label", "description"}}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        return value

    raw = json.dumps(normalize(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((source_sha256 + "\n" + raw).encode("utf-8")).hexdigest()
