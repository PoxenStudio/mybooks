"""
原书原地修订的构建门面，负责正文替换、校验与失败回滚
@author: PoxenStudio, 2026
"""

import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from .epub import EpubArchive
from .errors import ExtensionError, IssueCollector, PreflightError
from .models import RevisionBuildInput, RevisionBuildResult, RevisionOptions, RevisionRule, RevisionStats
from .revisions import RevisionApplier, RevisionParser
from .validation import OutputValidator
from .xhtml import XhtmlDocument

logger = logging.getLogger(__name__)

FONT_OBFUSCATION = ("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC")


class EpubRevisionBuilder:
    def __init__(self):
        self.issues = IssueCollector()

    def build(self, request: RevisionBuildInput) -> RevisionBuildResult:
        options = request.options or RevisionOptions()
        source_path = Path(request.source_path)
        output_path = Path(request.output_path)
        if not options.created_at:
            options.created_at = datetime.now(timezone.utc).isoformat()
        self.issues = IssueCollector()
        rules = self._rules(request.rules)
        if not rules:
            raise ExtensionError("revision.no_match", "没有可执行的修订规则", 422)
        stats = RevisionStats()
        applier = RevisionApplier(self.issues)
        replacements: dict[str, bytes] = {}

        def report(stage: str, progress: int, **data: Any) -> None:
            if options.progress_callback:
                options.progress_callback(stage, progress, data)

        report("rewrite", 20)
        with EpubArchive(
            source_path,
            max_entries=options.max_entries,
            max_ratio=options.max_zip_ratio,
        ) as archive:
            self._preflight_source(source_path, options)
            self._preflight_archive(archive)
            opf = archive.find_opf()
            layout = opf.meta_properties.get("rendition:layout", "")
            fixed_layout = opf.meta_names.get("fixed-layout", "")
            if layout == "pre-paginated" or fixed_layout.lower() == "true":
                raise PreflightError("epub.fixed_layout", "固定版式 EPUB 不支持修订")
            hrefs = [href for href in opf.spine_hrefs() if href.lower().endswith((".xhtml", ".html", ".htm"))]
            if not hrefs:
                raise PreflightError("epub.no_content", "原书没有可修订的正文")
            total = max(1, len(hrefs))
            for index, href in enumerate(hrefs, start=1):
                report("rewrite", 20 + int(60 * index / total), done=index - 1, total=total, chapter=href)
                document = XhtmlDocument(archive.read(href), href, opf.epub3)
                hits = applier.apply(
                    document,
                    rules,
                    stats,
                    default_case_sensitive=options.case_sensitive,
                    max_matches=options.max_matches,
                )
                if hits:
                    stats.chapters += 1
                    replacements[href] = document.serialize()
            if not stats.matches:
                raise ExtensionError("revision.no_match", "规则没有任何命中，未生成新文件", 422)
            for rule in rules:
                if not stats.rule_hits.get(rule.id):
                    stats.skipped += 1
                    self.issues.add("revision.rule_no_match", "规则没有命中", item_id=rule.id)
            opf.set_modified(self._modified_stamp(options.created_at))
            replacements[opf.path] = opf.serialize()
            report("verify", 85)
            sha256 = archive.write(output_path, replacements)
        size = output_path.stat().st_size
        OutputValidator.validate_structure(
            output_path,
            opf.path,
            sorted(name for name in replacements if name != opf.path),
        )
        logger.info(
            "[EPUB_REVISION] build book_id=%s chapters=%s matches=%s rules=%s size=%s",
            options.book_id,
            stats.chapters,
            stats.matches,
            stats.rules,
            size,
        )
        return RevisionBuildResult(
            output_path=output_path,
            sha256=sha256,
            size=size,
            stats=stats,
            issues=self.issues.as_dicts(),
            dropped_issues=self.issues.dropped,
        )

    @staticmethod
    def _rules(value) -> list[RevisionRule]:
        if isinstance(value, list) and all(isinstance(item, RevisionRule) for item in value):
            return sorted(value, key=lambda item: (item.order, item.id))
        return RevisionParser().parse(value)

    @staticmethod
    def _preflight_source(source_path: Path, options: RevisionOptions) -> None:
        if not source_path.is_file():
            raise PreflightError("book.no_epub", "原书 EPUB 不存在", 404)
        if source_path.stat().st_size > options.max_source_bytes:
            raise PreflightError("epub.too_large", "原书超过大小上限", 413)

    @staticmethod
    def _preflight_archive(archive: EpubArchive) -> None:
        if archive.has("META-INF/signatures.xml"):
            raise PreflightError("epub.signed", "签名 EPUB 不能原地修订")
        if archive.has("META-INF/encryption.xml"):
            soups = BeautifulSoup(archive.read("META-INF/encryption.xml"), "xml")
            for method in soups.find_all("EncryptionMethod"):
                if str(method.get("Algorithm") or "") not in FONT_OBFUSCATION:
                    raise PreflightError("epub.encrypted", "原书包含加密内容")
        for name in archive.names:
            if name.startswith("mybooks/"):
                raise PreflightError("epub.path_conflict", "原书已包含扩展目录")

    @staticmethod
    def _modified_stamp(created_at: str) -> str:
        try:
            parsed = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        except ValueError:
            parsed = datetime.now(timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
