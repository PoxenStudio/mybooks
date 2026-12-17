import io
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.epub import EpubArchive
from webserver.epub_extension.errors import PayloadError, PreflightError
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.epub_extension.xhtml import TextIndex, XhtmlDocument

REAL_BOOK = (
    Path(__file__).resolve().parent.parent
    / "tests/library/海明威/老人与海 (10)/老人与海 - 海明威.epub"
)


def make_epub(path: Path, *, epub3: bool = False, paragraphs: list[str] | None = None) -> tuple[str, str]:
    paragraphs = paragraphs or [
        "<p>那年夏天，所有的故事都从一场雨开始。后来雨停了，人也散了。</p>",
        "<p>老人说，出海的人不该害怕远处的风浪。</p>",
    ]
    version = "3.0" if epub3 else "2.0"
    namespace = ' xmlns:epub="http://www.idpf.org/2007/ops"' if epub3 else ""
    opf = f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:test:epub</dc:identifier>
    <dc:title>测试书</dc:title><dc:language>zh</dc:language>
  </metadata>
  <manifest>
    <item id="ch1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="Text/ch2.xhtml" media-type="application/xhtml+xml"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
  </manifest>
  <spine toc="ncx"><itemref idref="ch1"/><itemref idref="ch2"/></spine>
</package>'''
    container = '''<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>'''
    ncx = '''<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head/><docTitle><text>测试书</text></docTitle><navMap/></ncx>'''

    def chapter(title: str, body: str) -> bytes:
        return f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml"{namespace}><head><title>{title}</title></head>
<body>{body}</body></html>'''.encode()

    files = {
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": container.encode(),
        "OEBPS/content.opf": opf.encode(),
        "OEBPS/toc.ncx": ncx.encode(),
        "OEBPS/Text/ch1.xhtml": chapter("第一章", paragraphs[0]),
        "OEBPS/Text/ch2.xhtml": chapter("第二章", paragraphs[1]),
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            zf.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return "OEBPS/Text/ch1.xhtml", "所有的故事都从一场雨开始"


def avatar_bytes(color=(80, 140, 220), size=(640, 480)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, format="PNG")
    return output.getvalue()


def base_payload(href: str, quote: str) -> dict:
    return {
        "profiles": [
            {"id": "p-0001", "nickname": "阿澈"},
            {"id": "p-0002", "nickname": "林间", "avatar": "avatar-2"},
        ],
        "annotations": [
            {
                "id": "an-4d8979dd7979",
                "noteId": "note-1",
                "author": "p-0001",
                "style": "highlight",
                "color": "blue",
                "note": "这里的意象和第三章开头呼应",
                "createdAt": "2026-11-20T21:08:00+08:00",
                "locator": {"href": href, "quote": {"text": quote, "prefix": "那年夏天，"}},
            }
        ],
        "bottles": [
            {
                "id": "bt-0001",
                "author": "p-0002",
                "address": "杭州",
                "message": "第一条留言",
                "addressConsent": True,
                "createdAt": "2026-12-01T20:15:00+08:00",
            },
            {
                "id": "bt-0002",
                "author": "p-0002",
                "address": "杭州",
                "message": "连续添加后保留这一条",
                "addressConsent": True,
                "createdAt": "2026-12-02T20:15:00+08:00",
            },
        ],
        "reviews": [
            {
                "id": "rv-9012",
                "reviewId": 9012,
                "author": "p-0001",
                "rating": 9,
                "comment": "前两章节奏慢，后面越来越好。",
                "createdAt": "2026-11-18T09:00:00+08:00",
                "status": "approved",
            },
            {
                "id": "rv-9013",
                "author": "p-0001",
                "rating": 3,
                "comment": "待审核",
                "status": "pending",
            },
        ],
    }


def build(tmp_path: Path, payload: dict | None = None, *, epub3: bool = False):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source, epub3=epub3)
    payload = payload or base_payload(href, quote)
    output = tmp_path / "variant.epub"
    options = BuildOptions(
        book_id=8502,
        source_hash="cloud-8502-epub",
        source_title="示例书籍",
        source_modified="2026-11-01T08:00:00+08:00",
        avatars={"avatar-2": avatar_bytes()},
    )
    result = EpubExtensionBuilder().build(ExtensionBuildInput(source, output, payload, options))
    return source, output, result, href


def test_build_writes_inline_annotation_social_and_avatar(tmp_path):
    _source, output, result, href = build(tmp_path)
    assert result.stats.annotations == 1
    assert result.stats.bottles == 1
    assert result.stats.reviews == 1
    assert result.stats.unlocated == 0
    assert result.stats.avatars == 1
    assert result.variant_id.startswith("share-")
    assert len(result.variant_id) == 16

    with zipfile.ZipFile(output) as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert "mybooks/extension.json" in names
        assert "mybooks/social.json" in names
        assert "mybooks/anno.css" in names
        avatar_names = [name for name in names if name.startswith("mybooks/avatars/")]
        assert len(avatar_names) == 1
        assert avatar_names[0].endswith(".png")
        chapter = zf.read(href).decode("utf-8")
        assert "mbk-anno--id-an-4d8979dd7979" in chapter
        assert "mbk-anno--blue" in chapter
        assert 'id="mbk-note-an-4d8979dd7979"' in chapter
        assert "这里的意象和第三章开头呼应" in chapter
        assert "../../mybooks/anno.css" in chapter
        assert "data-mbk" not in chapter
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "mybooks:extension" in opf
        assert "mybooks/extension.json" in opf
        from bs4 import BeautifulSoup

        opf_soup = BeautifulSoup(opf, "xml")
        hrefs = {item.get("href") for item in opf_soup.find_all("item")}
        assert "../mybooks/social.json" in hrefs
        assert any(item.get("media-type") == "image/png" for item in opf_soup.find_all("item"))
        social = json.loads(zf.read("mybooks/social.json"))
        assert len(social["profiles"]) == 2
        assert [bottle["message"] for bottle in social["bottles"]] == ["连续添加后保留这一条"]
        assert social["annotations"][0]["noteId"] == "note-1"
        assert len(social["reviews"]) == 1
        extension = json.loads(zf.read("mybooks/extension.json"))
        assert extension["variant"]["id"] == result.variant_id
        assert extension["variant"]["hash"] == f"cloud-8502-epub-{result.variant_id}"
        assert extension["book"]["sourceSha256"]
        assert extension["stats"]["annotations"] == 1


def test_epub3_uses_aside_and_namespace(tmp_path):
    _source, output, result, href = build(tmp_path, epub3=True)
    with zipfile.ZipFile(output) as zf:
        chapter = zf.read(href).decode("utf-8")
        assert "<aside" in chapter
        assert 'epub:type="footnote"' in chapter
        assert 'xmlns:epub="http://www.idpf.org/2007/ops"' in chapter
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "mybooks: https://mybooks.top/ns/epub#" in opf


def test_fingerprint_stable_across_rebuilds(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = base_payload(href, quote)
    options = BuildOptions(book_id=7, source_sha256="abc", created_at="2026-12-15T00:00:00+00:00")
    first = EpubExtensionBuilder().build(ExtensionBuildInput(source, tmp_path / "one.epub", payload, options))
    second = EpubExtensionBuilder().build(ExtensionBuildInput(source, tmp_path / "two.epub", payload, options))
    assert first.input_fingerprint == second.input_fingerprint
    assert first.variant_id == second.variant_id
    changed = json.loads(json.dumps(payload))
    changed["bottles"][1]["message"] = "另一条留言"
    third = EpubExtensionBuilder().build(ExtensionBuildInput(source, tmp_path / "three.epub", changed, options))
    assert third.variant_id != first.variant_id


def test_missing_quote_becomes_unlocated(tmp_path):
    source = tmp_path / "source.epub"
    href, _quote = make_epub(source)
    payload = base_payload(href, "不会出现在书里的句子")
    output = tmp_path / "variant.epub"
    result = EpubExtensionBuilder().build(ExtensionBuildInput(source, output, payload, BuildOptions(book_id=1)))
    assert result.stats.unlocated == 1
    with zipfile.ZipFile(output) as zf:
        chapter = zf.read(href).decode("utf-8")
        assert "mbk-anno--id-" not in chapter
        social = json.loads(zf.read("mybooks/social.json"))
        assert social["annotations"][0]["unlocated"] is True


def test_bottle_requires_consent(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = base_payload(href, quote)
    payload["bottles"][0]["addressConsent"] = False
    with pytest.raises(PayloadError) as exc:
        EpubExtensionBuilder().build(ExtensionBuildInput(source, tmp_path / "x.epub", payload, BuildOptions()))
    assert exc.value.code == "bottle.consent_required"


def test_signed_epub_rejected(tmp_path):
    source = tmp_path / "signed.epub"
    href, _quote = make_epub(source)
    with zipfile.ZipFile(source, "a") as zf:
        zf.writestr("META-INF/signatures.xml", "<signatures/>")
    with pytest.raises(PreflightError) as exc:
        EpubExtensionBuilder().build(ExtensionBuildInput(source, tmp_path / "x.epub", {}, BuildOptions()))
    assert exc.value.code == "epub.signed"


def _rewrite_epub(source: Path, target: Path, extra: dict[str, bytes]) -> None:
    with zipfile.ZipFile(source) as zf:
        files = {name: zf.read(name) for name in zf.namelist()}
    files.update(extra)
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            zf.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)


def test_fixed_layout_rejected(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(source)
    opf = '''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:test:epub</dc:identifier>
    <dc:title>固定版式</dc:title>
    <meta property="rendition:layout">pre-paginated</meta>
  </metadata>
  <manifest><item id="ch1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="ch1"/></spine>
</package>'''
    fixed = tmp_path / "fixed.epub"
    _rewrite_epub(source, fixed, {"OEBPS/content.opf": opf.encode()})
    with pytest.raises(PreflightError) as exc:
        EpubExtensionBuilder().build(ExtensionBuildInput(fixed, tmp_path / "x.epub", {}, BuildOptions()))
    assert exc.value.code == "epub.fixed_layout"


def test_encrypted_content_rejected(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(source)
    encryption = b'''<?xml version="1.0"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
  xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>
  </enc:EncryptedData>
</encryption>'''
    encrypted = tmp_path / "encrypted.epub"
    _rewrite_epub(source, encrypted, {"META-INF/encryption.xml": encryption})
    with pytest.raises(PreflightError) as exc:
        EpubExtensionBuilder().build(ExtensionBuildInput(encrypted, tmp_path / "x.epub", {}, BuildOptions()))
    assert exc.value.code == "epub.encrypted"


def test_payload_accepts_json_text(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = json.dumps(base_payload(href, quote), ensure_ascii=False)
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(source, tmp_path / "text.epub", payload, BuildOptions(book_id=8502))
    )
    assert result.stats.annotations == 1
    assert (tmp_path / "text.epub").is_file()


def test_output_writes_dcterms_modified(tmp_path):
    _source, output, _result, _href = build(tmp_path)
    with zipfile.ZipFile(output) as zf:
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        extension = json.loads(zf.read("mybooks/extension.json").decode("utf-8"))
    assert "dcterms:modified" in opf
    assert "mybooks:source-modified" in opf
    assert "2026-11-01T08:00:00+08:00" in opf
    assert extension["book"]["sourceModified"] == "2026-11-01T08:00:00+08:00"


def test_include_profiles_false_hides_profiles_and_author(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = base_payload(href, quote)
    payload["bottles"] = []
    payload["reviews"] = []
    output = tmp_path / "out.epub"
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(source, output, payload, BuildOptions(book_id=8502, include_profiles=False))
    )
    with zipfile.ZipFile(output) as zf:
        social = json.loads(zf.read("mybooks/social.json").decode("utf-8"))
        chapters = "\n".join(
            zf.read(name).decode("utf-8") for name in zf.namelist() if name.endswith(".xhtml")
        )
    assert social["profiles"] == []
    assert "author" not in social["annotations"][0]
    assert result.stats.profiles == 0
    assert "阿澈" not in chapters
    assert "这里的意象和第三章开头呼应" in chapters
    assert 'class="mbk-note-meta"' in chapters


def test_include_profiles_false_rejects_social_authors(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    with pytest.raises(PayloadError) as exc:
        EpubExtensionBuilder().build(
            ExtensionBuildInput(
                source,
                tmp_path / "out.epub",
                base_payload(href, quote),
                BuildOptions(book_id=8502, include_profiles=False),
            )
        )
    assert exc.value.code == "params.profiles_required"


@pytest.mark.skipif(not REAL_BOOK.exists(), reason="仓库内真实 EPUB 不存在")
def test_real_book_end_to_end(tmp_path):
    with EpubArchive(REAL_BOOK) as archive:
        opf = archive.find_opf()
        target = None
        for href in opf.spine_hrefs():
            if not href.endswith((".xhtml", ".html", ".htm")):
                continue
            document = XhtmlDocument(archive.read(href), href, opf.epub3)
            index = TextIndex(document)
            if len(index._norm_text) > 300:
                target = (href, index._norm_text[100:140])
                break
    assert target
    href, quote = target
    payload = base_payload(href, quote)
    output = tmp_path / "real-variant.epub"
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(
            REAL_BOOK,
            output,
            payload,
            BuildOptions(book_id=10, source_title="老人与海", source_hash="cloud-10-epub"),
        )
    )
    assert result.stats.annotations == 1
    assert result.stats.unlocated == 0
    with zipfile.ZipFile(output) as zf:
        assert zf.testzip() is None
        assert "mbk-anno--id-an-4d8979dd7979" in zf.read(href).decode("utf-8")


def test_cfi_parse_spine_and_content_path():
    from webserver.epub_extension.cfi import parse_cfi

    parsed = parse_cfi("epubcfi(/6/14!/4[分光镜-正文]/2/8,/1:7,/1:9)")
    assert parsed.spine_index == 6
    assert [step.index for step in parsed.start_path] == [4, 2, 8, 1]
    assert parsed.start_path[-1].offset == 7
    chapter_only = parse_cfi("epubcfi(/6/32)")
    assert chapter_only.spine_index == 15
    assert chapter_only.start_path == []
    assert parse_cfi("not-a-cfi").spine_index is None


def test_cfi_resolves_chapter_and_disambiguates_short_quote(tmp_path):
    from bs4 import BeautifulSoup

    source = tmp_path / "repeat.epub"
    paragraphs = [
        "<p>托米爾走進雪地。</p><p>廣袤的冰原上，托米爾停下腳步。</p>",
        "<p>第二章。</p>",
    ]
    make_epub(source, paragraphs=paragraphs)
    payload = {
        "profiles": [{"id": "p-0001", "nickname": "阿澈"}],
        "annotations": [
            {
                "id": "an-cfi00000001",
                "noteId": "note-cfi",
                "author": "p-0001",
                "style": "highlight",
                "color": "yellow",
                "text": "托米爾",
                "cfi": "epubcfi(/6/2!/4/4,/1:7,/1:10)",
            }
        ],
        "bottles": [],
        "reviews": [],
    }
    output = tmp_path / "repeat-variant.epub"
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(source, output, payload, BuildOptions(book_id=8502))
    )
    assert result.stats.annotations == 1
    assert result.stats.unlocated == 0
    assert result.stats.fragments == 1
    assert not any(item["code"] == "annotation.ambiguous" for item in result.issues)
    with zipfile.ZipFile(output) as zf:
        chapter = zf.read("OEBPS/Text/ch1.xhtml").decode("utf-8")
    soup = BeautifulSoup(chapter, "html.parser")
    paragraphs = soup.find_all("p")
    assert "mbk-anno--id-an-cfi00000001" not in str(paragraphs[0])
    assert "mbk-anno--id-an-cfi00000001" in str(paragraphs[1])


def test_weak_anchor_without_cfi_becomes_unlocated(tmp_path):
    source = tmp_path / "repeat.epub"
    make_epub(source, paragraphs=["<p>托米爾走進雪地。</p><p>廣袤的冰原上，托米爾停下腳步。</p>", "<p>第二章。</p>"])
    payload = {
        "annotations": [
            {
                "id": "an-weak00000001",
                "noteId": "note-weak",
                "style": "highlight",
                "color": "yellow",
                "text": "托米爾",
                "href": "OEBPS/Text/ch1.xhtml",
            }
        ],
        "profiles": [],
        "bottles": [],
        "reviews": [],
    }
    output = tmp_path / "weak.epub"
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(source, output, payload, BuildOptions(book_id=8502))
    )
    assert result.stats.unlocated == 1
    assert any(item["code"] == "annotation.ambiguous" for item in result.issues)
    with zipfile.ZipFile(output) as zf:
        social = json.loads(zf.read("mybooks/social.json"))
        assert social["annotations"][0]["unlocated"] is True
        assert social["annotations"][0]["ambiguous"] is True


def test_stylesheet_href_accounts_for_opf_directory():
    from webserver.epub_extension.xhtml import chapter_stylesheet_href

    assert chapter_stylesheet_href("ch1.xhtml") == "mybooks/anno.css"
    assert chapter_stylesheet_href("OEBPS/ch1.xhtml") == "../mybooks/anno.css"
    assert chapter_stylesheet_href("OEBPS/Text/ch1.xhtml") == "../../mybooks/anno.css"


def test_validator_rejects_broken_stylesheet_relative_path(tmp_path):
    source = tmp_path / "broken.epub"
    make_epub(source)
    with zipfile.ZipFile(source) as zf:
        entries = {name: zf.read(name) for name in zf.namelist()}
    chapter = entries["OEBPS/Text/ch1.xhtml"].decode("utf-8")
    chapter = chapter.replace(
        "</head>", '<link href="../mybooks/anno.css" rel="stylesheet" type="text/css"/></head>'
    )
    entries["OEBPS/Text/ch1.xhtml"] = chapter.encode("utf-8")
    entries["mybooks/anno.css"] = b".mbk-anno{}"
    entries["mybooks/social.json"] = (
        b'{"version":1,"profiles":[],"annotations":[],"bottles":[],"reviews":[]}'
    )
    entries["mybooks/extension.json"] = b'{"version":1}'
    opf = entries["OEBPS/content.opf"].decode("utf-8")
    opf = opf.replace(
        "</manifest>",
        '<item href="../mybooks/social.json" id="mbk-social" media-type="application/json"/>'
        '<item href="../mybooks/extension.json" id="mbk-ext" media-type="application/json"/>'
        '<item href="../mybooks/anno.css" id="mbk-css" media-type="text/css"/></manifest>',
    )
    entries["OEBPS/content.opf"] = opf.encode("utf-8")
    output = tmp_path / "broken-out.epub"
    with zipfile.ZipFile(output, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, data in entries.items():
            if name != "mimetype":
                zf.writestr(name, data)
    from webserver.epub_extension.validation import OutputValidator

    with pytest.raises(PreflightError) as exc:
        OutputValidator().validate(
            output,
            "OEBPS/content.opf",
            {"mybooks/social.json", "mybooks/extension.json", "mybooks/anno.css"},
        )
    assert exc.value.code == "output.missing_resource"
