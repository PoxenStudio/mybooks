"""
批注、漂流瓶、评论、档案及各类构建输入输出的领域模型
@author: PoxenStudio, 2026
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Locator:
    href: str = ""
    quote_text: str = ""
    quote_prefix: str = ""
    quote_suffix: str = ""
    cfi: str = ""
    chapter_index: int | None = None
    position: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Locator":
        if not isinstance(data, dict):
            return cls()
        quote = data.get("quote") if isinstance(data.get("quote"), dict) else {}
        ranges = data.get("ranges") if isinstance(data.get("ranges"), list) else []
        first_range = ranges[0] if ranges and isinstance(ranges[0], dict) else {}
        quote_text = (
            quote.get("text")
            or data.get("quoteText")
            or data.get("text")
            or first_range.get("text")
            or ""
        )
        index = data.get("chapterIndex")
        position = data.get("position")
        try:
            index = int(index) if index is not None else None
        except (TypeError, ValueError):
            index = None
        try:
            position = float(position) if position is not None else None
        except (TypeError, ValueError):
            position = None
        return cls(
            href=str(data.get("href") or data.get("chapterHref") or ""),
            quote_text=str(quote_text),
            quote_prefix=str(quote.get("prefix") or "")[:32],
            quote_suffix=str(quote.get("suffix") or "")[:32],
            cfi=str(data.get("cfi") or ""),
            chapter_index=index,
            position=position,
        )

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if self.href:
            result["href"] = self.href
        if self.quote_text:
            quote = {"text": self.quote_text}
            if self.quote_prefix:
                quote["prefix"] = self.quote_prefix
            if self.quote_suffix:
                quote["suffix"] = self.quote_suffix
            result["quote"] = quote
        if self.cfi:
            result["cfi"] = self.cfi
        if self.chapter_index is not None:
            result["chapterIndex"] = self.chapter_index
        if self.position is not None:
            result["position"] = round(self.position, 6)
        return result


@dataclass
class Profile:
    id: str
    nickname: str = "匿名读者"
    avatar: str = ""
    avatar_bytes: bytes = b""
    avatar_ext: str = ""

    def as_dict(self) -> dict[str, Any]:
        result = {"id": self.id, "nickname": self.nickname}
        if self.avatar:
            result["avatar"] = self.avatar
        return result


@dataclass
class Annotation:
    id: str
    note_id: str = ""
    author_id: str = ""
    style: str = "highlight"
    color: str = "yellow"
    custom_color: str = ""
    note: str = ""
    locator: Locator = field(default_factory=Locator)
    created_at: str = ""
    updated_at: str = ""
    global_match: bool = False
    weak_anchor: bool = False
    ambiguous: bool = False
    unlocated: bool = False
    chapter_href: str = ""
    fragments: int = 0

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"id": self.id}
        if self.note_id:
            result["noteId"] = self.note_id
        if self.author_id:
            result["author"] = self.author_id
        if self.style:
            result["style"] = self.style
        if self.custom_color:
            result["color"] = self.custom_color.lower()
        elif self.color:
            result["color"] = self.color
        if self.note:
            result["note"] = self.note
        locator = self.locator.as_dict()
        if locator:
            result["locator"] = locator
        if self.unlocated:
            result["unlocated"] = True
        if self.weak_anchor:
            result["weakAnchor"] = True
        if self.ambiguous:
            result["ambiguous"] = True
        if self.created_at:
            result["createdAt"] = self.created_at
        if self.updated_at:
            result["updatedAt"] = self.updated_at
        return result


@dataclass
class Bottle:
    id: str
    author_id: str
    address: str
    message: str
    locator: Locator = field(default_factory=Locator)
    annotation_id: str = ""
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        result = {
            "id": self.id,
            "author": self.author_id,
            "address": self.address,
            "message": self.message,
        }
        locator = self.locator.as_dict()
        if locator:
            result["locator"] = locator
        if self.annotation_id:
            result["annotationId"] = self.annotation_id
        if self.created_at:
            result["createdAt"] = self.created_at
        return result


@dataclass
class Review:
    id: str
    author_id: str
    rating: int
    comment: str = ""
    review_id: int | None = None
    created_at: str = ""
    updated_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "author": self.author_id,
            "rating": self.rating,
        }
        if self.review_id is not None:
            result["reviewId"] = self.review_id
        if self.comment:
            result["comment"] = self.comment
        if self.created_at:
            result["createdAt"] = self.created_at
        if self.updated_at:
            result["updatedAt"] = self.updated_at
        return result


@dataclass
class BuildOptions:
    book_id: int = 0
    source_hash: str = ""
    source_title: str = ""
    source_sha256: str = ""
    source_modified: str = ""
    label: str = "共读版"
    description: str = ""
    variant_id: str = ""
    task_id: str = ""
    created_at: str = ""
    include_annotations: bool = True
    include_bottles: bool = True
    include_reviews: bool = True
    include_avatars: bool = True
    include_profiles: bool = True
    max_annotations: int = 2000
    max_reviews: int = 50
    max_profiles: int = 1000
    max_social_bytes: int = 24 * 1024 * 1024
    max_source_bytes: int = 500 * 1024 * 1024
    max_output_bytes: int = 600 * 1024 * 1024
    max_entries: int = 20000
    max_zip_ratio: int = 100
    strip_signature: bool = False
    allow_existing_extension: bool = False
    strip_existing_annotations: bool = False
    bottle_dedupe: str = "author"
    unlocated_max_ratio: float = 0.2
    avatars: dict[str, bytes] = field(default_factory=dict)
    keep_avatar_refs: set[str] = field(default_factory=set)
    operator_id: int = 0
    progress_callback: Callable[[str, int, dict[str, Any]], None] | None = None


@dataclass
class BuildStats:
    annotations: int = 0
    bottles: int = 0
    reviews: int = 0
    profiles: int = 0
    unlocated: int = 0
    fragments: int = 0
    avatars: int = 0
    stripped: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "annotations": self.annotations,
            "bottles": self.bottles,
            "reviews": self.reviews,
            "profiles": self.profiles,
            "unlocated": self.unlocated,
            "fragments": self.fragments,
            "avatars": self.avatars,
            "stripped": self.stripped,
        }


@dataclass
class ExtensionBuildInput:
    source_path: Path | str = ""
    output_path: Path | str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    options: BuildOptions = field(default_factory=BuildOptions)


@dataclass
class BuildResult:
    output_path: Path
    variant_id: str
    input_fingerprint: str
    sha256: str
    size: int
    stats: BuildStats
    issues: list[dict[str, Any]]
    dropped_issues: int = 0
    social: dict[str, Any] = field(default_factory=dict)
    requires_confirm: bool = False
    report: dict[str, Any] = field(default_factory=dict)


@dataclass
class RevisionRule:
    id: str = ""
    mode: str = "literal"
    source: str = ""
    replacement: str = ""
    order: int = 0
    case_sensitive: bool = False


@dataclass
class RevisionOptions:
    book_id: int = 0
    task_id: str = ""
    operator_id: int = 0
    case_sensitive: bool = False
    max_matches: int = 50000
    max_source_bytes: int = 500 * 1024 * 1024
    max_entries: int = 20000
    max_zip_ratio: int = 100
    created_at: str = ""
    progress_callback: Callable[[str, int, dict[str, Any]], None] | None = None


@dataclass
class RevisionStats:
    chapters: int = 0
    matches: int = 0
    skipped: int = 0
    rules: int = 0
    rule_hits: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, int]:
        return {
            "chapters": self.chapters,
            "matches": self.matches,
            "skipped": self.skipped,
            "rules": self.rules,
        }


@dataclass
class RevisionBuildInput:
    source_path: Path | str = ""
    output_path: Path | str = ""
    rules: Any = field(default_factory=list)
    options: RevisionOptions = field(default_factory=RevisionOptions)


@dataclass
class RevisionBuildResult:
    output_path: Path
    sha256: str
    size: int
    stats: RevisionStats
    issues: list[dict[str, Any]]
    dropped_issues: int = 0
