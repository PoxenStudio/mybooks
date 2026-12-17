"""
派生 EPUB 的构建门面，串联解析、定位、渲染、社交组装与打包流程
@author: PoxenStudio, 2026
"""

import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from .annotations import AnnotationRenderer, strip_chapter
from .cfi import parse_cfi, resolve_cfi_offset
from .epub import EpubArchive, normalize_href
from .errors import IssueCollector, PreflightError
from .locator import TextLocator
from .models import BuildOptions, BuildResult, BuildStats, ExtensionBuildInput
from .package import PackageWriter
from .parsers import ParserSet, fingerprint_payload
from .social_assembler import (
    SocialAssembler,
    derive_variant_id,
    json_bytes,
)
from .xhtml import TextIndex, XhtmlDocument

logger = logging.getLogger(__name__)

FONT_OBFUSCATION = ("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC")


class EpubExtensionBuilder:
    def __init__(self):
        self.issues = IssueCollector()
        self.removals: set[str] = set()

    def build(self, request: ExtensionBuildInput) -> BuildResult:
        options = request.options or BuildOptions()
        source_path = Path(request.source_path)
        output_path = Path(request.output_path)
        payload = request.payload or {}
        if not options.created_at:
            options.created_at = datetime.now(timezone.utc).isoformat()
        self.issues = IssueCollector()
        self.removals = set()
        parser = ParserSet(self.issues)
        parsed = parser.parse(
            payload,
            max_annotations=options.max_annotations,
            max_reviews=options.max_reviews,
            max_profiles=options.max_profiles,
            bottle_dedupe=options.bottle_dedupe,
        )
        source_sha = options.source_sha256 or self._file_sha256(source_path)
        options.source_sha256 = source_sha
        fingerprint = fingerprint_payload(payload, source_sha)
        variant_id = options.variant_id or derive_variant_id(options.book_id, fingerprint)
        stats = BuildStats()
        total_annotations = len(parsed.annotations)
        renderer = AnnotationRenderer(self.issues)
        locator = TextLocator()
        replacements: dict[str, bytes] = {}
        style_chapters = 0

        def report(stage: str, progress: int, **data: Any) -> None:
            if options.progress_callback:
                options.progress_callback(stage, progress, data)

        report("preflight", 15)
        self._preflight_source(source_path, options)
        with EpubArchive(
            source_path,
            max_entries=options.max_entries,
            max_ratio=options.max_zip_ratio,
        ) as archive:
            self._preflight_archive(archive, options)
            opf = archive.find_opf()
            self._preflight_opf(opf)
            original_modified = opf.meta_properties.get("dcterms:modified") or opf.meta_names.get("dcterms:modified")
            if not options.source_modified:
                options.source_modified = original_modified or ""
            spine_hrefs = opf.spine_hrefs()
            chapter_index = {href: index for index, href in enumerate(spine_hrefs)}
            by_chapter: dict[str, list] = {}
            for annotation in parsed.annotations:
                raw_href = annotation.locator.href
                candidates = [
                    normalize_href(raw_href, opf.opf_dir),
                    normalize_href(raw_href),
                ]
                target_href = next((item for item in candidates if item in chapter_index), "")
                if not target_href and annotation.locator.chapter_index is not None:
                    index = annotation.locator.chapter_index
                    if 0 <= index < len(spine_hrefs):
                        target_href = spine_hrefs[index]
                if not target_href and annotation.locator.cfi:
                    spine_index = parse_cfi(annotation.locator.cfi).spine_index
                    if spine_index is not None and 0 <= spine_index < len(spine_hrefs):
                        target_href = spine_hrefs[spine_index]
                        logger.info(
                            "[EPUB_VARIANT] annotation chapter by cfi book_id=%s item=%s spine=%s href=%s",
                            options.book_id,
                            annotation.id,
                            spine_index,
                            target_href,
                        )
                if not target_href or target_href not in chapter_index:
                    annotation.unlocated = True
                    stats.unlocated += 1
                    self.issues.add(
                        "annotation.unlocated",
                        "批注目标章节不存在，转入未定位列表",
                        item_id=annotation.id,
                    )
                    continue
                by_chapter.setdefault(target_href, []).append(annotation)

            strip_existing = options.strip_existing_annotations
            target_hrefs = opf.spine_hrefs() if strip_existing else list(by_chapter)
            total_chapters = max(1, len(target_hrefs))
            if strip_existing:
                report("strip", 20, total=len(target_hrefs))
            profile_names = (
                {profile.id: profile.nickname for profile in parsed.profiles.values()}
                if options.include_profiles
                else {}
            )
            for chapter_number, href in enumerate(target_hrefs, start=1):
                report(
                    "render",
                    25 + int(45 * chapter_number / total_chapters),
                    done=chapter_number - 1,
                    total=total_chapters,
                    chapter=href,
                )
                raw = replacements.get(href) or archive.read(href)
                document = XhtmlDocument(raw, href, opf.epub3)
                if strip_existing:
                    stripped_spans, stripped_notes = strip_chapter(document)
                    stats.stripped += stripped_spans
                    if stripped_spans or stripped_notes:
                        logger.info(
                            "[EPUB_VARIANT] strip book_id=%s chapter=%s spans=%s notes=%s",
                            options.book_id,
                            href,
                            stripped_spans,
                            stripped_notes,
                        )
                chapter_annotations = by_chapter.get(href, [])
                cfi_annotations = [item for item in chapter_annotations if item.locator.cfi]
                anchors: dict[int, int | None] = {}
                if cfi_annotations:
                    base_index = TextIndex(document)
                    anchors = {
                        id(item): resolve_cfi_offset(document, base_index, item.locator.cfi)
                        for item in cfi_annotations
                    }
                for annotation in chapter_annotations:
                    located = locator.resolve(
                        document,
                        annotation.locator,
                        all_occurrences=annotation.global_match,
                        weak_anchor=annotation.weak_anchor,
                        anchor_offset=anchors.get(id(annotation)),
                    )
                    if not located:
                        annotation.unlocated = True
                        stats.unlocated += 1
                        if located.ambiguous and annotation.weak_anchor:
                            annotation.ambiguous = True
                            self.issues.add(
                                "annotation.ambiguous",
                                "短引文在章节内多处命中且缺少可用 CFI 定位，转入未定位列表",
                                item_id=annotation.id,
                                chapter=href,
                            )
                        else:
                            self.issues.add(
                                "annotation.unlocated",
                                "引文无法定位，转入未定位列表",
                                item_id=annotation.id,
                                chapter=href,
                            )
                        continue
                    if located.ambiguous:
                        annotation.ambiguous = True
                        self.issues.add(
                            "annotation.ambiguous",
                            "短引文在章节内多处命中，已取第一处",
                            item_id=annotation.id,
                            chapter=href,
                        )
                    annotation.chapter_href = href
                    count = renderer.render_chapter(
                        document,
                        [(annotation, located.ranges)],
                        profile_names,
                        allow_nested=strip_existing,
                    )
                    stats.fragments += count
                if document.changed:
                    replacements[href] = document.serialize()
                    style_chapters += 1

            assembler = SocialAssembler(self.issues)
            report("social", 75)
            social = assembler.assemble(parsed, options, stats)
            extension = assembler.extension(options, variant_id, stats, has_style=style_chapters > 0)
            if options.allow_existing_extension:
                self._collect_orphan_avatars(archive, social, assembler)
            additions: dict[str, bytes] = {
                "mybooks/social.json": json_bytes(social),
                "mybooks/extension.json": json_bytes(extension),
            }
            if style_chapters:
                additions["mybooks/anno.css"] = renderer.stylesheet().encode("utf-8")
            for name, (_path, data, _media_type) in assembler.avatars.items():
                additions[name] = data
            report("pack", 85)
            writer = PackageWriter(archive, opf, options)
            expected = writer.register(additions)
            modified_at = self._modified_stamp(options.created_at)
            sha256, size, validation = writer.write(
                output_path,
                replacements,
                additions,
                variant_id=variant_id,
                modified_at=modified_at,
                expected=expected,
                removals=self.removals,
            )
            if "META-INF/signatures.xml" in self.removals:
                self.issues.add("epub.signature_stripped", "已剥离原书签名", level="info")

        report("validate", 95)
        stats.annotations = validation["annotations"]
        stats.bottles = validation["bottles"]
        stats.reviews = validation["reviews"]
        report_data = self._report(total_annotations, stats.unlocated, options)
        result = BuildResult(
            output_path=output_path,
            variant_id=variant_id,
            input_fingerprint=fingerprint,
            sha256=sha256,
            size=size,
            stats=stats,
            issues=self.issues.as_dicts(),
            dropped_issues=self.issues.dropped,
            social=social,
            requires_confirm=report_data["requiresConfirm"],
            report=report_data,
        )
        logger.info(
            "[EPUB_VARIANT] book_id=%s variant=%s stage=done annotations=%s bottles=%s reviews=%s unlocated=%s issues=%s",
            options.book_id,
            variant_id,
            stats.annotations,
            stats.bottles,
            stats.reviews,
            stats.unlocated,
            len(result.issues),
        )
        return result

    def _collect_orphan_avatars(self, archive, social: dict, assembler) -> None:
        keep = {str(profile.get("avatar") or "") for profile in social.get("profiles", [])}
        keep |= set(assembler.avatars)
        removed = [name for name in archive.names if name.startswith("mybooks/avatars/") and name not in keep]
        self.removals.update(removed)
        if removed:
            logger.info("[EPUB_VARIANT] remove orphan avatars=%s", sorted(removed))

    def _preflight_source(self, source_path: Path, options: BuildOptions) -> None:
        if not source_path.is_file():
            raise PreflightError("book.no_epub", "原书 EPUB 不存在", 404)
        if source_path.stat().st_size > options.max_source_bytes:
            raise PreflightError("epub.too_large", "原书超过大小上限", 413)

    def _preflight_archive(self, archive: EpubArchive, options: BuildOptions) -> None:
        if archive.has("META-INF/signatures.xml"):
            if not options.strip_signature:
                raise PreflightError("epub.signed", "签名 EPUB 不能直接派生")
            self.removals.add("META-INF/signatures.xml")
        if archive.has("META-INF/encryption.xml"):
            soups = BeautifulSoup(archive.read("META-INF/encryption.xml"), "xml")
            for method in soups.find_all("EncryptionMethod"):
                algorithm = str(method.get("Algorithm") or "")
                if algorithm not in FONT_OBFUSCATION:
                    raise PreflightError("epub.encrypted", "原书包含加密内容")
        for name in archive.names:
            if name.startswith("mybooks/") and not options.allow_existing_extension:
                raise PreflightError("epub.path_conflict", f"原书已包含扩展目录: {name}")

    def _preflight_opf(self, opf) -> None:
        layout = opf.meta_properties.get("rendition:layout", "")
        fixed_layout = opf.meta_names.get("fixed-layout", "")
        if layout == "pre-paginated" or fixed_layout.lower() == "true":
            raise PreflightError("epub.fixed_layout", "固定版式 EPUB 不支持派生")
        if not opf.spine_hrefs():
            raise PreflightError("epub.no_content", "原书没有可处理的正文")

    @staticmethod
    def _report(total: int, unlocated: int, options: BuildOptions) -> dict[str, Any]:
        ratio = (unlocated / total) if total else 0.0
        return {
            "annotations": total,
            "unlocated": unlocated,
            "unlocatedRatio": round(ratio, 4),
            "threshold": options.unlocated_max_ratio,
            "requiresConfirm": bool(total and unlocated and ratio > options.unlocated_max_ratio),
        }

    @staticmethod
    def _modified_stamp(created_at: str) -> str:
        try:
            parsed = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        except ValueError:
            parsed = datetime.now(timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
