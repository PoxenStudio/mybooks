import json
import zipfile

from bs4 import BeautifulSoup

from .errors import PreflightError
from .social_assembler import validate_social


class OutputValidator:
    def validate(self, path, opf_path: str, expected_files: set[str]) -> dict:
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
                    from urllib.parse import unquote

                    manifest_hrefs.add(unquote("/".join(parts)))
                for name in expected_files:
                    if name.startswith("mybooks/") and name not in manifest_hrefs:
                        raise PreflightError("output.manifest", f"扩展资源未注册: {name}")
                social = json.loads(zf.read("mybooks/social.json").decode("utf-8"))
                validate_social(social)
                for name in names:
                    if not name.lower().endswith((".xhtml", ".html", ".htm")):
                        continue
                    if not name.startswith(("OEBPS/", "Text/", "chapter")) and "mybooks/" in name:
                        continue
                    soup = BeautifulSoup(zf.read(name), "html.parser")
                    ids = [tag.get("id") for tag in soup.find_all(attrs={"id": True})]
                    if len(ids) != len(set(ids)):
                        raise PreflightError("output.duplicate_id", f"章节存在重复 id: {name}")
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
