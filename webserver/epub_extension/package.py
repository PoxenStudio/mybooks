import hashlib
import logging
from pathlib import Path

from .epub import EpubArchive, OpfDocument
from .errors import PreflightError
from .models import BuildOptions
from .validation import OutputValidator

logger = logging.getLogger(__name__)

JSON_MEDIA_TYPE = "application/vnd.mybooks.epub-extension+json"
EXTENSION_METAS = (
    ("mybooks:extension", "mybooks/extension.json"),
    ("mybooks:extension-version", "1.0"),
)


def media_type_for(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".json"):
        return JSON_MEDIA_TYPE
    if lower.endswith(".css"):
        return "text/css"
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if lower.endswith(".webp"):
        return "image/webp"
    return "application/octet-stream"


class PackageWriter:
    def __init__(self, archive: EpubArchive, opf: OpfDocument, options: BuildOptions):
        self.archive = archive
        self.opf = opf
        self.options = options

    def register(self, additions: dict[str, bytes]) -> set[str]:
        expected: set[str] = set()
        for name in additions:
            item_id = "mbk-" + hashlib.sha1(name.encode()).hexdigest()[:12]
            self.opf.add_item(item_id, name, media_type_for(name))
            expected.add(name)
        for prop, value in EXTENSION_METAS:
            self.opf.add_meta(prop, value)
        return expected

    def write(
        self,
        output_path: Path,
        replacements: dict[str, bytes],
        additions: dict[str, bytes],
        *,
        variant_id: str,
        modified_at: str,
        expected: set[str],
        removals: set[str] | None = None,
    ) -> tuple[str, int, dict]:
        original_modified = (
            self.opf.meta_properties.get("dcterms:modified")
            or self.opf.meta_names.get("dcterms:modified")
            or self.options.source_modified
        )
        if original_modified:
            self.opf.add_meta("mybooks:source-modified", original_modified)
        self.opf.add_meta("mybooks:variant", variant_id)
        self.opf.set_modified(modified_at)
        replacements[self.opf.path] = self.opf.serialize()
        sha256 = self.archive.write(output_path, replacements, additions, removals=removals)
        size = output_path.stat().st_size
        if size > self.options.max_output_bytes:
            raise PreflightError("epub.too_large", "派生产物超过大小上限", 413)
        validation = OutputValidator().validate(
            output_path,
            self.opf.path,
            expected,
            max_social_bytes=self.options.max_social_bytes,
            strict_chapters=sorted(replacements),
        )
        logger.info(
            "[EPUB_VARIANT] package written path=%s size=%s entries=%s",
            output_path,
            size,
            validation.get("entries"),
        )
        return sha256, size, validation
