import datetime
import json
import time
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from webserver.models import Base, Item, Reader, ReadingRecord
from webserver.services.epub_inplace_service import EpubInplaceService, profile_id_for_reader
from webserver.services.epub_revision_service import STATUS_SUCCEEDED, RevisionStore

from .test_epub_extension_builder import make_epub
from .test_epub_revision_service import FakeCalibre

pytestmark = pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")


@pytest.fixture(autouse=True)
def enable_inplace(monkeypatch):
    from webserver.services import epub_revision_service

    monkeypatch.setitem(epub_revision_service.CONF, "EPUB_REVISION_ENABLED", True)
    EpubInplaceService._running.clear()
    yield
    EpubInplaceService._running.clear()


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Reader.__table__, ReadingRecord.__table__, Item.__table__])
    session = sessionmaker(bind=engine)()
    now = datetime.datetime.now()
    session.add(Reader(id=1, name="阿澈", avatar=""))
    session.add(Reader(id=2, name="林间", avatar=""))
    session.add_all(
        [
            note_row(1, "note-1", "所有的故事都从一场雨开始", "OEBPS/Text/ch1.xhtml"),
            note_row(2, "note-2", "出海的人不该害怕远处的风浪", "OEBPS/Text/ch2.xhtml"),
        ]
    )
    session.commit()
    yield session
    session.close()


def note_row(reader_id: int, note_id: str, text: str, href: str) -> ReadingRecord:
    return ReadingRecord(
        reader_id=reader_id,
        book_hash="cloud-8502-epub",
        book_id=8502,
        kind=ReadingRecord.KIND_NOTES,
        record_id=note_id,
        uid=1,
        updated_at=int(time.time()),
        payload={
            "id": note_id,
            "type": "annotation",
            "style": "highlight",
            "color": "blue",
            "text": text,
            "note": f"{note_id} 的留言",
            "href": href,
            "createdAt": "2026-12-01T10:00:00+08:00",
        },
    )


def make_service(tmp_path, db, source):
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    return EpubInplaceService(db, store, FakeCalibre(source))


def wait(service, book_id, revision_id, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        log = service.read_log(book_id, revision_id)
        if log and log.get("status") != "running":
            return log
        time.sleep(0.05)
    raise AssertionError("inplace task timeout")


def run_merge(service, request, book_id=8502):
    task = service.submit_annotation_merge(book_id, request, operator_id=1, source_path=service.calibre_db.path)
    return task, wait(service, book_id, task["revisionId"])


def read_zip(path: Path, name: str) -> str:
    with zipfile.ZipFile(path) as zf:
        return zf.read(name).decode("utf-8")


def social_of(path: Path) -> dict:
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("mybooks/social.json"))


def test_merge_overwrite_writes_annotations_and_social(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    _task, log = run_merge(service, {"scope": "all", "mode": "overwrite"})
    assert log["status"] == STATUS_SUCCEEDED, log.get("error")
    assert log["op"] == "annotation-merge"
    assert log["summary"]["annotations"] == 2
    assert log["summary"]["avatars"] == 0
    social = social_of(source)
    assert len(social["annotations"]) == 2
    profile = next(item for item in social["profiles"] if item["id"] == profile_id_for_reader(1))
    assert profile["nickname"] == "阿澈"
    chapter = read_zip(source, "OEBPS/Text/ch1.xhtml")
    assert chapter.count("mbk-anno--id-") == 1
    assert "阿澈" in chapter
    assert "林间" in read_zip(source, "OEBPS/Text/ch2.xhtml")


def test_merge_locates_cfi_only_note(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    db.add(
        ReadingRecord(
            reader_id=1,
            book_hash="cloud-8502-epub",
            book_id=8502,
            kind=ReadingRecord.KIND_NOTES,
            record_id="note-cfi",
            uid=1,
            updated_at=int(time.time()),
            payload={
                "id": "note-cfi",
                "type": "annotation",
                "style": "highlight",
                "color": "yellow",
                "text": "出海的人",
                "note": "",
                "cfi": "epubcfi(/6/4!/4/2,/1:4,/1:8)",
                "createdAt": "2026-12-01T10:00:00+08:00",
            },
        )
    )
    db.commit()
    service = make_service(tmp_path, db, source)
    _task, log = run_merge(service, {"scope": "self", "mode": "overwrite"})
    assert log["status"] == STATUS_SUCCEEDED, log.get("error")
    assert log["summary"]["annotations"] == 2
    assert log["summary"]["unlocated"] == 0
    assert log["summary"]["fragments"] == 2
    assert "mbk-anno--id-" in read_zip(source, "OEBPS/Text/ch2.xhtml")
    assert "出海的人" in read_zip(source, "OEBPS/Text/ch2.xhtml")


def test_merge_append_skips_known_notes_and_stays_idempotent(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    _task, first = run_merge(service, {"scope": "all", "mode": "overwrite"})
    assert first["status"] == STATUS_SUCCEEDED
    before = read_zip(source, "OEBPS/Text/ch1.xhtml")
    _task, second = run_merge(service, {"scope": "all", "mode": "append"})
    assert second["status"] == STATUS_SUCCEEDED, second.get("error")
    assert second["summary"]["skipped"] == 2
    assert second["summary"]["annotations"] == 2
    after = read_zip(source, "OEBPS/Text/ch1.xhtml")
    assert after.count("mbk-anno--id-") == before.count("mbk-anno--id-")


def test_merge_overwrite_drops_unselected_readers(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    run_merge(service, {"scope": "all", "mode": "overwrite"})
    _task, log = run_merge(service, {"scope": "users", "readerIds": [2], "mode": "overwrite"})
    assert log["status"] == STATUS_SUCCEEDED, log.get("error")
    social = social_of(source)
    assert [item["noteId"] for item in social["annotations"]] == ["note-2"]
    assert [item["id"] for item in social["profiles"]] == [profile_id_for_reader(2)]
    assert "阿澈" not in read_zip(source, "OEBPS/Text/ch1.xhtml")
    assert "林间" in read_zip(source, "OEBPS/Text/ch2.xhtml")


def test_merge_without_profiles_keeps_body_markup(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    _task, log = run_merge(service, {"scope": "all", "mode": "overwrite", "writeProfiles": False})
    assert log["status"] == STATUS_SUCCEEDED, log.get("error")
    social = social_of(source)
    assert social["profiles"] == []
    assert all("author" not in item for item in social["annotations"])
    chapter = "\n".join(
        read_zip(source, name) for name in ("OEBPS/Text/ch1.xhtml", "OEBPS/Text/ch2.xhtml")
    )
    assert "mbk-anno--id-" in chapter
    assert "阿澈" not in chapter and "林间" not in chapter
    assert log["summary"]["writeProfiles"] is False


def test_merge_rejects_unknown_reader(db, tmp_path):
    from webserver.epub_extension.errors import ExtensionError

    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    with pytest.raises(ExtensionError) as exc:
        service.submit_annotation_merge(
            8502, {"scope": "users", "readerIds": [99], "mode": "append"}, operator_id=1, source_path=source
        )
    assert exc.value.code == "inplace.reader_invalid"


def test_merge_requires_annotations(db, tmp_path):
    from webserver.epub_extension.errors import ExtensionError

    db.query(ReadingRecord).delete()
    db.commit()
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    with pytest.raises(ExtensionError) as exc:
        service.submit_annotation_merge(8502, {"scope": "all", "mode": "overwrite"}, operator_id=1, source_path=source)
    assert exc.value.code == "inplace.no_annotations"


def test_merge_records_stage_and_operation_audit(db, tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        "webserver.services.epub_inplace_service.audit.log_event",
        lambda action, **kwargs: events.append({"action": action, **kwargs}),
    )
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    _task, log = run_merge(service, {"scope": "all", "mode": "overwrite"})
    assert log["status"] == STATUS_SUCCEEDED
    assert log["stage"] == "done"
    assert log["progress"] == 100
    audit_events = [item for item in events if item["action"] == "epub_inplace.annotation_merge" and item.get("result") == "ok"]
    assert audit_events, events
    event = audit_events[-1]
    assert event["op"] == "annotation-merge"
    assert event["annotations"] == 2
    assert event["duration_ms"] >= 0
    row = db.query(Item).filter(Item.book_id == 8502).one()
    assert json.loads(row.bottles) == {}


def test_merge_aborts_when_source_changed_during_build(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    original = service._build_stage

    def tamper(*args, **kwargs):
        outcome = original(*args, **kwargs)
        stat = source.stat()
        import os

        os.utime(source, (stat.st_atime + 30, stat.st_mtime + 30))
        return outcome

    service._build_stage = tamper
    _task, log = run_merge(service, {"scope": "all", "mode": "overwrite"})
    assert log["status"] == "failed"
    assert log["error"]["code"] == "revision.source_changed"
    with zipfile.ZipFile(source) as zf:
        assert "mybooks/social.json" not in zf.namelist()


def test_bottles_cache_reset_after_rollback(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    run_merge(service, {"scope": "all", "mode": "overwrite"})
    service._store_bottles(8502, {"version": 1, "items": [{"id": "bt-x"}]})
    service._after_rollback(8502, source)
    row = db.query(Item).filter(Item.book_id == 8502).one()
    assert json.loads(row.bottles) == {}


def test_unsupported_layout_maps_to_inplace_error(db, tmp_path):
    from webserver.epub_extension.errors import ExtensionError

    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    mapped = service._inplace_error(ExtensionError("epub.fixed_layout", "固定版式 EPUB 不支持派生"))
    assert mapped.code == "inplace.unsupported"
    assert mapped.status == 422
    other = ExtensionError("epub.too_large", "太大")
    assert service._inplace_error(other) is other
