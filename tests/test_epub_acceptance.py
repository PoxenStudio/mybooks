import datetime
import hashlib
import json
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.errors import ExtensionError, PayloadError, PreflightError
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.models import Base, Reader, ReadingRecord
from webserver.services.epub_revision_service import (
    EpubRevisionService,
    RevisionStore,
    STATUS_ROLLED_BACK,
    STATUS_SUCCEEDED,
)
from webserver.services.epub_variant_service import EpubVariantService, VariantStore

from .test_epub_extension_builder import _rewrite_epub, build, make_epub, base_payload

pytestmark = pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def enable_services(monkeypatch):
    from webserver.services import epub_revision_service, epub_variant_service
    from webserver.services.background_service import BackgroundService

    monkeypatch.setitem(epub_variant_service.CONF, "EPUB_VARIANT_ENABLED", True)
    monkeypatch.setitem(epub_variant_service.CONF, "EPUB_REVISION_ENABLED", True)
    EpubRevisionService._running.clear()
    with BackgroundService()._tasks_lock:
        BackgroundService()._tasks.clear()
    yield
    EpubRevisionService._running.clear()


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Reader.__table__, ReadingRecord.__table__])
    session = sessionmaker(bind=engine)()
    session.add(Reader(id=1, name="阿澈", avatar=""))
    session.commit()
    return session


class NoDb:
    def query(self, *args, **kwargs):
        raise RuntimeError("no database")


class FakeCalibre:
    def __init__(self, path: Path):
        self.path = path

    def get_data_as_dict(self, ids):
        return [{"id": ids[0], "fmt_epub": str(self.path)}]

    def add_format(self, book_id, fmt, stream, index_is_id=False, replace=True, notify=True):
        data = stream.read() if hasattr(stream, "read") else Path(stream).read_bytes()
        self.path.write_bytes(data)
        return True


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_tc01_variant_has_complete_structure(tmp_path):
    _source, output, result, _href = build(tmp_path)
    with zipfile.ZipFile(output) as zf:
        assert zf.namelist()[0] == "mimetype"
        assert zf.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert zf.testzip() is None
        for name in ("META-INF/container.xml", "OEBPS/content.opf", "mybooks/extension.json", "mybooks/social.json", "mybooks/anno.css"):
            assert name in zf.namelist()
        assert any(name.startswith("mybooks/avatars/") for name in zf.namelist())
        extension = json.loads(zf.read("mybooks/extension.json"))
        assert extension["book"]["sourceHash"] == "cloud-8502-epub"
        assert extension["book"]["sourceModified"] == "2026-11-01T08:00:00+08:00"
        assert extension["variant"]["hash"].startswith("cloud-8502-epub-")
    assert result.stats.annotations == 1
    assert result.stats.bottles == 1
    assert result.stats.reviews == 1


def test_tc02_unlocated_annotation_has_no_inline_span(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = base_payload(href, quote)
    payload["annotations"].append(
        {
            "id": "an-badbadbad000",
            "noteId": "note-2",
            "author": "p-0001",
            "style": "highlight",
            "color": "yellow",
            "locator": {"href": href, "quote": {"text": "不存在的引文"}},
        }
    )
    output = tmp_path / "out.epub"
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(source, output, payload, BuildOptions(book_id=8502, avatars={"avatar-2": b""}))
    )
    with zipfile.ZipFile(output) as zf:
        social = json.loads(zf.read("mybooks/social.json"))
        chapter = zf.read(href).decode("utf-8")
    assert result.stats.unlocated == 1
    assert [bool(item.get("unlocated")) for item in social["annotations"]].count(True) == 1
    assert all(item.get("noteId") for item in social["annotations"])
    assert "mbk-anno--id-an-badbadbad000" not in chapter
    assert "mbk-anno--id-an-4d8979dd7979" in chapter
    assert 'class="mbk-note-meta"' in chapter


def test_tc03_epub3_uses_aside(tmp_path):
    _source, output, _result, href = build(tmp_path, epub3=True)
    with zipfile.ZipFile(output) as zf:
        chapter = zf.read(href).decode("utf-8")
        assert zf.testzip() is None
    assert "<aside" in chapter and "epub:type" in chapter


def test_tc04_create_task_hits_identical_input(db, tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    db.add(
        ReadingRecord(
            reader_id=1,
            book_hash="cloud-8502-epub",
            book_id=8502,
            kind=ReadingRecord.KIND_NOTES,
            record_id="note-1",
            uid=1,
            updated_at=1,
            payload={
                "id": "note-1",
                "type": "annotation",
                "style": "highlight",
                "color": "green",
                "text": quote,
                "href": href,
                "createdAt": "2026-11-20T21:08:00+08:00",
            },
        )
    )
    db.commit()
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store)
    request = {"bottles": [], "include": {"reviews": False}}
    service.generate(8502, request, source_path=source)
    decision = service.create_task(8502, request, source_path=source)
    assert decision["hit"] is True
    assert decision["status"] == "succeeded"
    assert decision["downloadUrl"]


def test_tc05_requires_confirm_over_threshold(tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = base_payload(href, quote)
    payload["annotations"].append(
        {"id": "an-bad0000000000", "author": "p-0001", "style": "highlight", "locator": {"href": href, "quote": {"text": "找不到"}}}
    )
    result = EpubExtensionBuilder().build(
        ExtensionBuildInput(
            source,
            tmp_path / "out.epub",
            payload,
            BuildOptions(book_id=8502, unlocated_max_ratio=0.2, avatars={"avatar-2": b""}),
        )
    )
    assert result.requires_confirm is True
    assert result.stats.unlocated == 1


def test_tc06_preflight_rejects_signed_fixed_and_encrypted(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(source)
    signed = tmp_path / "signed.epub"
    with zipfile.ZipFile(source) as zf:
        files = {name: zf.read(name) for name in zf.namelist()}
    files["META-INF/signatures.xml"] = b"<signatures/>"
    with zipfile.ZipFile(signed, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            zf.writestr(name, data)
    opf = '''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:test:epub</dc:identifier>
    <meta property="rendition:layout">pre-paginated</meta>
  </metadata>
  <manifest><item id="ch1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="ch1"/></spine>
</package>'''
    fixed = tmp_path / "fixed.epub"
    _rewrite_epub(source, fixed, {"OEBPS/content.opf": opf.encode()})
    encryption = b'''<?xml version="1.0"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData><enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/></enc:EncryptedData>
</encryption>'''
    encrypted = tmp_path / "encrypted.epub"
    _rewrite_epub(source, encrypted, {"META-INF/encryption.xml": encryption})
    for path, code in ((signed, "epub.signed"), (fixed, "epub.fixed_layout"), (encrypted, "epub.encrypted")):
        with pytest.raises(PreflightError) as exc:
            EpubExtensionBuilder().build(ExtensionBuildInput(path, tmp_path / "x.epub", {}, BuildOptions()))
        assert exc.value.code == code


def test_tc07_revision_wraps_hits_and_keeps_other_text(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(source, paragraphs=["<p>下雨了，雨声很大。</p>", "<p>雨停了。</p>"])
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(source))
    log = service.apply(8502, [{"id": "rv-0001", "from": "雨", "to": "雪"}], operator_id=7)
    assert log["status"] == STATUS_SUCCEEDED
    with zipfile.ZipFile(source) as zf:
        chapter = zf.read("OEBPS/Text/ch1.xhtml").decode("utf-8")
    assert chapter.count('mbk-rev--id-rv-0001">雪</span>') == 2
    assert "雨声很大" not in chapter


def test_tc08_rollback_restores_and_blocks_when_verify_unavailable(tmp_path, monkeypatch):
    source = tmp_path / "source.epub"
    make_epub(source)
    original = _sha(source)
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(source))
    log = service.apply(8502, [{"from": "雨", "to": "雪", "id": "rv-0001"}], operator_id=7)
    service.rollback(8502, log["revisionId"], operator_id=8)
    assert _sha(source) == original
    assert store.read_log(8502, log["revisionId"])["status"] == STATUS_ROLLED_BACK
    log2 = service.apply(8502, [{"from": "雨", "to": "雪", "id": "rv-0002"}], operator_id=7)
    monkeypatch.setattr(EpubRevisionService, "_format_path", staticmethod(lambda *a, **k: None))
    with pytest.raises(ExtensionError) as exc:
        service.rollback(8502, log2["revisionId"], operator_id=8)
    assert exc.value.code == "revision.verify_failed"
    assert store.read_log(8502, log2["revisionId"])["status"] == STATUS_SUCCEEDED


def test_tc09_revision_rejects_empty_and_too_many_rules(tmp_path, monkeypatch):
    from webserver.services import epub_revision_service

    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(tmp_path / "x.epub"))
    with pytest.raises(ExtensionError) as exc:
        service.apply(8502, [])
    assert exc.value.code == "revision.no_match"
    monkeypatch.setitem(epub_revision_service.CONF, "EPUB_REVISION_MAX_RULES", 1)
    with pytest.raises(ExtensionError) as exc:
        service.apply(8502, [{"from": "甲", "to": "乙"}, {"from": "丙", "to": "丁"}])
    assert exc.value.code == "revision.too_many_rules"


def test_tc10_cleanup_keeps_active_and_purges_expired_and_trash(tmp_path):
    store = VariantStore(tmp_path / "variants", ttl_sec=60)
    now = datetime.datetime.now(datetime.timezone.utc)
    old = (now - datetime.timedelta(hours=2)).isoformat()
    for book_id, updated in ((1, old), (2, old), (3, now.isoformat())):
        store.write_state(book_id, {"status": "succeeded", "updatedAt": updated})
        store.output_path(book_id).write_bytes(b"epub")
    trash = store.root / ".trash"
    trash.mkdir()
    (trash / "junk").write_bytes(b"x")
    stats = store.cleanup({1})
    assert stats["removed"] == 1
    assert store.book_dir(1).exists()
    assert not store.book_dir(2).exists()
    assert store.book_dir(3).exists()
    assert not any(trash.iterdir())


def test_tc11_variant_download_keeps_stats_without_quota(monkeypatch):
    from types import SimpleNamespace

    from webserver.handlers import book as book_module
    from webserver.handlers.book import BookDownload

    calls = []
    monkeypatch.setattr(
        book_module.BookAccessService, "share_download_granted", staticmethod(lambda handler, book_id: False)
    )
    monkeypatch.setattr(
        book_module.DownloadQuotaService,
        "charge",
        staticmethod(lambda reader, book_id, fmt, protocol, consume_quota=True: calls.append(
            (book_id, fmt, protocol, consume_quota)
        ) or SimpleNamespace(allowed=True, used=0, quota=0)),
    )
    handler = object.__new__(BookDownload)
    handler.current_user = SimpleNamespace(id=1)
    handler.request = SimpleNamespace(method="GET", remote_ip="127.0.0.1")
    handler.is_opds = False
    handler._is_variant_download = True
    handler._charge_download("8502", "epub")
    assert calls == [("8502", "epub-variant", book_module.Reading.PROTOCOL_WEB, False)]


def test_tc12_cancel_clears_pending(tmp_path):
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(store=store)
    task = {
        "taskId": "t1",
        "bookId": 8502,
        "status": "queued",
        "stage": "queued",
        "progress": 0,
        "cancelEvent": threading.Event(),
        "state": {"bookId": 8502, "taskId": "t1", "status": "pending", "stage": "queued"},
        "pending": {"taskId": "t2"},
    }
    EpubVariantService._shared_tasks[8502] = task
    assert service.cancel(8502, operator_id=1)["status"] == "canceled"
    assert "pending" not in task
    assert store.read_raw(8502)["status"] == "canceled"


def test_tc13_anonymous_variant_has_no_nickname(tmp_path):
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
        social = json.loads(zf.read("mybooks/social.json"))
        chapters = "\n".join(zf.read(name).decode("utf-8") for name in zf.namelist() if name.endswith(".xhtml"))
    assert social["profiles"] == []
    assert "author" not in social["annotations"][0]
    assert "阿澈" not in chapters
    assert "阿澈" not in json.dumps(social, ensure_ascii=False)
    assert result.stats.profiles == 0


def test_tc14_revision_wraps_each_hit_in_one_node(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(source, paragraphs=["<p>man and man and woman</p>", "<p>man</p>"])
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(source))
    service.apply(8502, [{"id": "rv-0009", "mode": "whole-word", "from": "man", "to": "fisher"}])
    with zipfile.ZipFile(source) as zf:
        chapter = zf.read("OEBPS/Text/ch1.xhtml").decode("utf-8")
    assert chapter.count('mbk-rev--id-rv-0009">fisher</span>') == 2
    assert " and woman" in chapter


def test_tc15_anonymous_rejects_social_authors(tmp_path):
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


def test_tc16_sample_runner_builds_openable_epub(tmp_path):
    result = subprocess.run(
        [sys.executable, "webserver/test/epub_variants/run_sample.py"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    output = REPO / "webserver/test/epub_variants/output/sample-variant.epub"
    assert output.is_file()
    with zipfile.ZipFile(output) as zf:
        assert zf.testzip() is None
        assert "mybooks/extension.json" in zf.namelist()
