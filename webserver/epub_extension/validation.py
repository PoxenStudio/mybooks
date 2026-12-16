"""
产物 EPUB 自检，校验压缩包结构、体积与扩展文件内容
@author: PoxenStudio, 2026
"""

import html
import json
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

from bs4 import BeautifulSoup

from .errors import PreflightError
from .social_assembler import validate_social

XML_BUILTIN_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}
NAMED_ENTITY_RE = re.compile(r"&([a-zA-Z][a-zA-Z0-9]+);")
DOCTYPE_RE = re.compile(r"<!DOCTYPE[^>]*>", re.IGNORECASE)


def _xml_safe(data: bytes) -> bytes:
    text = DOCTYPE_RE.sub("", data.decode("utf-8", "ignore"))

    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name in XML_BUILTIN_ENTITIES:
            return match.group(0)
        return html.unescape(match.group(0))

    return NAMED_ENTITY_RE.sub(replace, text).encode("utf-8")


class OutputValidator:
    def validate(
        self,
        path,
        opf_path: str,
        expected_files: set[str],
        *,
        max_social_bytes: int = 24 * 1024 * 1024,
        strict_chapters: list[str] | None = None,
    ) -> dict:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                bad = zf.testzip()
                if bad:
                    raise PreflightError("output.zip_corrupt", f"ZIP 校验失败: {bad}")
                infos = zf.infolist()
                if not infos or infos[0].filename != "mimetype":
                    raise PreflightError("output.mimetype", "mimetype 必须是首个条目")
                if infos[0].compress_type != zipfile.ZIP_STORED:
                    raise PreflightError("output.mimetype", "mimetype 必须 STORED")
                names = set(zf.namelist())
                for name in expected_files | {opf_path}:
                    if name not in names:
                        raise PreflightError("output.missing_entry", f"产物缺少 {name}")
                opf_data = zf.read(opf_path)
                opf = BeautifulSoup(opf_data, "xml")
                manifest_hrefs = set()
                opf_dir = opf_path.rsplit("/", 1)[0] if "/" in opf_path else ""
                for item in opf.find_all("item"):
                    href = str(item.get("href") or "").split("#", 1)[0]
                    if opf_dir and not href.startswith("/"):
                        href = opf_dir + "/" + href
                    parts = []
                    for segment in href.split("/"):
                        if segment == "..":
                            if parts:
                                parts.pop()
                        elif segment not in ("", "."):
                            parts.append(segment)
                    manifest_hrefs.add(unquote("/".join(parts)))
                for name in expected_files:
                    if name.startswith("mybooks/") and name not in manifest_hrefs:
                        raise PreflightError("output.manifest", f"扩展资源未注册: {name}")
                social = json.loads(zf.read("mybooks/social.json").decode("utf-8"))
                validate_social(social, max_social_bytes)
                for name in names:
                    if not name.lower().endswith((".xhtml", ".html", ".htm")):
                        continue
                    data = zf.read(name)
                    soup = BeautifulSoup(data, "html.parser")
                    for link in soup.find_all("link", href=True):
                        rels = link.get("rel") or []
                        if "stylesheet" not in rels:
                            continue
                        href = str(link.get("href") or "").strip()
                        if not href or href.startswith(("data:", "http://", "https://")):
                            continue
                        target = unquote(href.split("#", 1)[0].split("?", 1)[0])
                        if not target or "mybooks/anno.css" not in target:
                            continue
                        if target.startswith("/"):
                            resolved = target.lstrip("/")
                        else:
                            resolved = posixpath.normpath(
                                posixpath.join(posixpath.dirname(name), target)
                            )
                        if resolved not in names:
                            raise PreflightError(
                                "output.missing_resource",
                                f"批注样式表相对路径无效: {name} -> {href}",
                            )
                    ids = [tag.get("id") for tag in soup.find_all(attrs={"id": True})]
                    if len(ids) != len(set(ids)):
                        raise PreflightError("output.duplicate_id", f"章节存在重复 id: {name}")
                    if strict_chapters and name in strict_chapters:
                        self._validate_xhtml(name, data)
                return {
                    "entries": len(infos),
                    "socialBytes": len(zf.read("mybooks/social.json")),
                    "annotations": len(social.get("annotations", [])),
                    "bottles": len(social.get("bottles", [])),
                    "reviews": len(social.get("reviews", [])),
                }
        except KeyError as exc:
            raise PreflightError("output.missing_entry", str(exc)) from exc
        except (zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise PreflightError("output.invalid", f"产物自检失败: {exc}") from exc

    @staticmethod
    def validate_structure(path, opf_path: str, chapters: list[str]) -> dict:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                bad = zf.testzip()
                if bad:
                    raise PreflightError("output.zip_corrupt", f"ZIP 校验失败: {bad}")
                infos = zf.infolist()
                if not infos or infos[0].filename != "mimetype":
                    raise PreflightError("output.mimetype", "mimetype 必须是首个条目")
                if infos[0].compress_type != zipfile.ZIP_STORED:
                    raise PreflightError("output.mimetype", "mimetype 必须 STORED")
                names = set(zf.namelist())
                for name in {opf_path, *chapters}:
                    if name not in names:
                        raise PreflightError("output.missing_entry", f"产物缺少 {name}")
                for name in chapters:
                    OutputValidator._validate_xhtml(name, zf.read(name))
                return {"entries": len(infos)}
        except zipfile.BadZipFile as exc:
            raise PreflightError("output.invalid", f"产物自检失败: {exc}") from exc

    @staticmethod
    def _validate_xhtml(name: str, data: bytes) -> None:
        try:
            ET.fromstring(_xml_safe(data))
        except ET.ParseError as exc:
            raise PreflightError("output.invalid_xhtml", f"{name} 不是合法 XHTML: {exc}") from exc
