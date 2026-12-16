"""
EPUB 压缩包的读取、写入封装与 OPF 清单解析
@author: PoxenStudio, 2026
"""

import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup
from bs4.element import XMLProcessingInstruction

from .errors import PreflightError

MAX_ENTRIES = 20000
MAX_ENTRY_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100


def normalize_href(href: str, base_dir: str = "") -> str:
    raw = unquote((href or "").split("#", 1)[0].split("?", 1)[0])
    if raw.startswith("/"):
        raw = raw.lstrip("/")
    elif base_dir:
        raw = posixpath.join(base_dir, raw)
    normalized = posixpath.normpath(raw.replace("\\", "/"))
    if normalized in ("", ".", "..") or normalized.startswith("../"):
        return ""
    return normalized


def quote_href(name: str) -> str:
    from urllib.parse import quote

    return quote(name, safe="/~@$+,-.;=[]!_'")


@dataclass
class ManifestItem:
    id: str
    href: str
    media_type: str
    properties: str = ""


@dataclass
class OpfDocument:
    path: str
    data: bytes
    version: str = "2.0"
    unique_identifier: str = ""
    prefix: str = ""
    items: dict[str, ManifestItem] = field(default_factory=dict)
    spine: list[str] = field(default_factory=list)
    meta_properties: dict[str, str] = field(default_factory=dict)
    meta_names: dict[str, str] = field(default_factory=dict)
    _soup: BeautifulSoup | None = None

    @property
    def opf_dir(self) -> str:
        return posixpath.dirname(self.path)

    @property
    def epub3(self) -> bool:
        return self.version.startswith("3")

    def parse(self) -> None:
        soup = BeautifulSoup(self.data, "xml")
        package = soup.find("package")
        if package is None:
            raise PreflightError("epub.opf_invalid", "OPF 缺少 package 根节点")
        self._soup = soup
        self.version = str(package.get("version") or "2.0")
        self.unique_identifier = str(package.get("unique-identifier") or "")
        self.prefix = str(package.get("prefix") or "")
        for item in soup.find_all("item"):
            item_id = str(item.get("id") or "")
            href = normalize_href(str(item.get("href") or ""), self.opf_dir)
            if not item_id or not href:
                continue
            self.items[item_id] = ManifestItem(
                id=item_id,
                href=href,
                media_type=str(item.get("media-type") or ""),
                properties=str(item.get("properties") or ""),
            )
        for itemref in soup.find_all("itemref"):
            idref = str(itemref.get("idref") or "")
            if idref in self.items:
                self.spine.append(idref)
        for meta in soup.find_all("meta"):
            prop = str(meta.get("property") or "")
            name = str(meta.get("name") or "")
            if prop:
                self.meta_properties[prop] = meta.get_text(strip=True)
            elif name:
                self.meta_names[name] = str(meta.get("content") or "")

    def spine_hrefs(self) -> list[str]:
        return [self.items[item_id].href for item_id in self.spine if item_id in self.items]

    def manifest_ids(self) -> set[str]:
        return set(self.items)

    def add_meta(self, prop: str, value: str) -> None:
        if self._soup is None:
            return
        if self.epub3:
            metadata = self._soup.find("metadata")
            if metadata is None:
                raise PreflightError("epub.opf_invalid", "OPF 缺少 metadata")
            for meta in metadata.find_all("meta", attrs={"property": prop}):
                meta.decompose()
            tag = self._soup.new_tag("meta", attrs={"property": prop})
            tag.string = value
            metadata.append(tag)
            if "mybooks:" not in self.prefix:
                self.prefix = (self.prefix + " " if self.prefix else "") + "mybooks: https://mybooks.top/ns/epub#"
                self._soup.find("package")["prefix"] = self.prefix
        else:
            metadata = self._soup.find("metadata")
            if metadata is None:
                raise PreflightError("epub.opf_invalid", "OPF 缺少 metadata")
            for meta in metadata.find_all("meta", attrs={"name": prop}):
                meta.decompose()
            tag = self._soup.new_tag("meta")
            tag["name"] = prop
            tag["content"] = value
            metadata.append(tag)

    def set_modified(self, value: str) -> None:
        if self._soup is None:
            return
        self.add_meta("dcterms:modified", value)
        self.meta_properties["dcterms:modified"] = value
        self.meta_names["dcterms:modified"] = value

    def add_item(self, item_id: str, href: str, media_type: str) -> None:
        if self._soup is None or item_id in self.items:
            return
        manifest = self._soup.find("manifest")
        if manifest is None:
            raise PreflightError("epub.opf_invalid", "OPF 缺少 manifest")
        relative_href = posixpath.relpath(href, self.opf_dir) if self.opf_dir else href
        tag = self._soup.new_tag("item")
        tag["id"] = item_id
        tag["href"] = quote_href(relative_href)
        tag["media-type"] = media_type
        manifest.append(tag)
        self.items[item_id] = ManifestItem(item_id, href, media_type)

    def remove_item_by_href(self, href: str) -> None:
        if self._soup is None:
            return
        for item in list(self._soup.find_all("item")):
            normalized = normalize_href(str(item.get("href") or ""), self.opf_dir)
            if normalized == href:
                item.decompose()

    def serialize(self) -> bytes:
        if self._soup is None:
            return self.data
        return str(self._soup).encode("utf-8")


class EpubArchive:
    def __init__(
        self,
        path: Path | str,
        *,
        max_entries: int = MAX_ENTRIES,
        max_entry_bytes: int = MAX_ENTRY_BYTES,
        max_total_bytes: int = MAX_TOTAL_BYTES,
        max_ratio: int = MAX_COMPRESSION_RATIO,
    ):
        self.path = Path(path)
        self.max_entries = max_entries
        self.max_entry_bytes = max_entry_bytes
        self.max_total_bytes = max_total_bytes
        self.max_ratio = max_ratio
        self._zf: zipfile.ZipFile | None = None
        self._names: list[str] = []
        self._infos: dict[str, zipfile.ZipInfo] = {}

    def __enter__(self) -> "EpubArchive":
        self.open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def open(self) -> "EpubArchive":
        try:
            self._zf = zipfile.ZipFile(self.path, "r")
        except (zipfile.BadZipFile, OSError) as exc:
            raise PreflightError("epub.invalid", f"无法打开 EPUB: {exc}") from exc
        total = 0
        seen: set[str] = set()
        for info in self._zf.infolist():
            name = info.filename
            if name in seen:
                raise PreflightError("epub.duplicate_entry", f"重复 ZIP 条目: {name}")
            seen.add(name)
            normalized = normalize_href(name)
            directory = name.endswith("/") and normalized + "/" == name
            if not directory and (not normalized or normalized != name.replace("\\", "/")):
                raise PreflightError("epub.path_invalid", f"非法 ZIP 路径: {name}")
            if directory:
                continue
            if len(self._names) >= self.max_entries:
                raise PreflightError("epub.too_many_entries", "ZIP 条目超过上限")
            if info.file_size > self.max_entry_bytes:
                raise PreflightError("epub.entry_too_large", f"条目过大: {name}")
            total += info.file_size
            if total > self.max_total_bytes:
                raise PreflightError("epub.zip_bomb", "解压总大小超过上限")
            if (
                info.file_size >= 1024 * 1024
                and info.compress_size > 0
                and info.file_size / info.compress_size > self.max_ratio
            ):
                raise PreflightError("epub.zip_bomb", f"压缩比异常: {name}")
            self._names.append(name)
            self._infos[name] = info
        return self

    def close(self) -> None:
        if self._zf is not None:
            self._zf.close()
            self._zf = None

    @property
    def names(self) -> list[str]:
        return list(self._names)

    def has(self, name: str) -> bool:
        return name in self._infos

    def read(self, name: str) -> bytes:
        if self._zf is None:
            self.open()
        try:
            return self._zf.read(name)
        except KeyError as exc:
            raise PreflightError("epub.entry_missing", f"缺少条目: {name}") from exc
        except (zipfile.BadZipFile, RuntimeError) as exc:
            raise PreflightError("epub.read_failed", f"读取条目失败: {name}") from exc

    def find_opf(self) -> OpfDocument:
        container_name = "META-INF/container.xml"
        if not self.has(container_name):
            raise PreflightError("epub.container_missing", "缺少 META-INF/container.xml")
        soup = BeautifulSoup(self.read(container_name), "xml")
        rootfile = soup.find("rootfile")
        if rootfile is None or not rootfile.get("full-path"):
            raise PreflightError("epub.opf_missing", "container.xml 未声明 OPF")
        opf_path = normalize_href(str(rootfile["full-path"]))
        if not opf_path or not self.has(opf_path):
            raise PreflightError("epub.opf_missing", f"OPF 不存在: {opf_path}")
        opf = OpfDocument(opf_path, self.read(opf_path))
        opf.parse()
        return opf

    def write(
        self,
        output: Path | str,
        replacements: dict[str, bytes] | None = None,
        additions: dict[str, bytes] | None = None,
        removals: set[str] | None = None,
    ) -> str:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        replacements = replacements or {}
        additions = additions or {}
        removals = removals or set()
        tmp = output.with_name(output.name + ".tmp")
        import os

        with zipfile.ZipFile(tmp, "w") as zf:
            if "mimetype" in self._infos and "mimetype" not in removals:
                zf.writestr(
                    zipfile.ZipInfo("mimetype", date_time=(1980, 1, 1, 0, 0, 0)),
                    self.read("mimetype"),
                    compress_type=zipfile.ZIP_STORED,
                )
            written = {"mimetype"}
            for name in self._names:
                if name in removals or name == "mimetype":
                    continue
                data = replacements.get(name, self.read(name))
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = self._infos[name].external_attr
                info.create_system = 0
                zf.writestr(info, data)
                written.add(name)
            for name, data in additions.items():
                if name in written or name in removals:
                    continue
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 0
                zf.writestr(info, data)
        os.replace(tmp, output)
        import hashlib

        digest = hashlib.sha256()
        size = 0
        with output.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest()
