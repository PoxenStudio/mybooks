import hashlib
import logging
import posixpath
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .annotations import AnnotationRenderer
from .epub import EpubArchive, normalize_href
from .errors import IssueCollector, PreflightError
from .locator import TextLocator
from .models import BuildOptions, BuildResult, BuildStats
from .parsers import ParserSet, fingerprint_payload
from .social_assembler import (
    SocialAssembler,
    derive_variant_id,
    json_bytes,
)
from .validation import OutputValidator
from .xhtml import XhtmlDocument

logger = logging.getLogger(__name__)


class EpubExtensionBuilder:
    def __init__(self):
        self.issues = IssueCollector()

    def build(
        self,
        source_path: Path | str,
        output_path: Path | str,
        payload: dict[str, Any],
        options: BuildOptions | None = None,
    ) -> BuildResult:
        options = options or BuildOptions()
        if not options.created_at:
            options.created_at = datetime.now(timezone.utc).isoformat()
        self.issues = IssueCollector()
        parser = ParserSet(self.issues)
        parsed = parser.parse(
            payload,
            max_annotations=options.max_annotations,
            max_reviews=options.max_reviews,
            max_profiles=options.max_profiles,
        )
        source_sha = options.source_sha256 or self._file_sha256(Path(source_path))
        options.source_sha256 = source_sha
        fingerprint = fingerprint_payload(payload, source_sha)
        variant_id = options.variant_id or derive_variant_id(options.book_id, fingerprint)
        stats = BuildStats()
        renderer = AnnotationRenderer(self.issues)
        locator = TextLocator()
        replacements: dict[str, bytes] = {}
        style_chapters = 0
        located_ids: set[str] = set()

        def report(stage: str, progress: int, **data: Any) -> None:
            if options.progress_callback:
                options.progress_callback(stage, progress, data)

        report("preflight", 15)
        with EpubArchive(source_path) as archive:
            opf = archive.find_opf()
            if archive.has("META-INF/signatures.xml"):
                raise PreflightError("epub.signed", "签名 EPUB 不能直接派生")
            for name in archive.names:
                if name.startswith("mybooks/"):
                    raise PreflightError("epub.path_conflict", f"原书已包含扩展目录: {name}")
            chapter_index = {href: index for index, href in enumerate(opf.spine_hrefs())}
            by_chapter: dict[str, list] = {}
            for annotation in parsed.annotations:
                raw_href = annotation.locator.href
                candidates = [
                    normalize_href(raw_href, opf.opf_dir),
                    normalize_href(raw_href),
                ]
                target_href = next((item for item in candidates if item in chapter_index), "")
                if not target_href and annotation.locator.chapter_index is not None:
                    hrefs = opf.spine_hrefs()
                    index = annotation.locator.chapter_index
                    if 0 <= index < len(hrefs):
                        target_href = hrefs[index]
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

            total_chapters = max(1, len(by_chapter))
            for chapter_number, (href, annotations) in enumerate(by_chapter.items(), start=1):
                report(
                    "render",
                    25 + int(45 * chapter_number / total_chapters),
                    done=chapter_number - 1,
                    total=total_chapters,
                    chapter=href,
                )
                raw = archive.read(href)
                document = XhtmlDocument(raw, href, opf.epub3)
                for annotation in annotations:
                    ranges = locator.resolve(document, annotation.locator, all_occurrences=annotation.global_match)
                    if not ranges:
                        annotation.unlocated = True
                        stats.unlocated += 1
                        self.issues.add(
                            "annotation.unlocated",
                            "引文无法定位，转入未定位列表",
                            item_id=annotation.id,
                            chapter=href,
                        )
                        continue
                    annotation.chapter_href = href
                    count = renderer.render_chapter(
                        document,
                        [(annotation, ranges)],
                        {profile.id: profile.nickname for profile in parsed.profiles.values()},
                    )
                    stats.fragments += count
                if document.changed:
                    replacements[href] = document.serialize()
                    style_chapters += 1

            assembler = SocialAssembler(self.issues)
            report("social", 75)
            social = assembler.assemble(parsed, options, stats)
            extension = assembler.extension(options, variant_id, stats, has_style=style_chapters > 0)
            additions: dict[str, bytes] = {
                "mybooks/social.json": json_bytes(social),
                "mybooks/extension.json": json_bytes(extension),
            }
            expected = {"mybooks/social.json", "mybooks/extension.json"}
            if style_chapters:
                css = renderer.stylesheet().encode("utf-8")
                additions["mybooks/anno.css"] = css
                expected.add("mybooks/anno.css")
            for name, (_path, data, media_type) in assembler.avatars.items():
                additions[name] = data
                expected.add(name)
            for name in additions:
                if name.endswith(".json"):
                    media_type = "application/vnd.mybooks.epub-extension+json"
                elif name.endswith(".css"):
                    media_type = "text/css"
                else:
                    media_type = "image/png" if name.endswith(".png") else (
                        "image/jpeg" if name.endswith(".jpg") else "image/webp"
                    )
                item_id = "mbk-" + hashlib.sha1(name.encode()).hexdigest()[:12]
                opf.add_item(item_id, name, media_type)
            opf.add_meta("mybooks:extension", "mybooks/extension.json")
            opf.add_meta("mybooks:extension-version", "1.0")
            opf.add_meta("mybooks:variant", variant_id)
            replacements[opf.path] = opf.serialize()
            report("pack", 85)
            sha256 = archive.write(output_path, replacements, additions)

        report("validate", 95)
        validation = OutputValidator().validate(output_path, opf.path, expected)
        stats.annotations = validation["annotations"]
        stats.bottles = validation["bottles"]
        stats.reviews = validation["reviews"]
        result = BuildResult(
            output_path=Path(output_path),
            variant_id=variant_id,
            input_fingerprint=fingerprint,
            sha256=sha256,
            size=Path(output_path).stat().st_size,
            stats=stats,
            issues=self.issues.as_dicts(),
            dropped_issues=self.issues.dropped,
            social=social,
        )
        logger.info(
            "[EPUB_VARIANT] book_id=%s variant=%s stage=done annotations=%s bottles=%s reviews=%s issues=%s",
            options.book_id,
            variant_id,
            stats.annotations,
            stats.bottles,
            stats.reviews,
            len(result.issues),
        )
        return result

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
