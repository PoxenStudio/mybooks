import datetime
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver.models import Base, BookReview, Reader, ReadingRecord
from webserver.services.epub_variant_service import EpubVariantService, VariantStore

from .test_epub_extension_builder import make_epub

pytestmark = pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")


@pytest.fixture()
def db():
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[Reader.__table__, BookReview.__table__, ReadingRecord.__table__],
    )
    session = sessionmaker(bind=engine)()
    now = datetime.datetime.now()
    session.add(Reader(id=1, name="阿澈", avatar=""))
    session.add(Reader(id=2, name="林间", avatar=""))
    session.add(
        BookReview(
            id=9,
            reader_id=1,
            book_id=8502,
            rating=9,
            comment="服务层评论",
            status=BookReview.STATUS_APPROVED,
            create_time=now,
            update_time=now,
        )
    )
    session.add(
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
                "text": "数据库里不存在的引文",
                "note": "来自阅读记录",
                "createdAt": "2026-11-20T21:08:00+08:00",
            },
        )
    )
    session.commit()
    return session


def test_service_collects_db_content_and_writes_current_variant(db, tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    record = db.query(ReadingRecord).one()
    record.payload = {
        **record.payload,
        "text": quote,
        "href": href,
    }
    db.commit()
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store)
    state = service.generate(
        8502,
        {
            "label": "共读版",
            "bottles": [
                {
                    "author": {"readerId": 2, "nickname": "林间"},
                    "address": "杭州",
                    "message": "服务层漂流瓶",
                    "addressConsent": True,
                }
            ],
        },
        source_path=source,
        source_title="测试书",
        source_hash="cloud-8502-epub",
    )
    assert state["status"] == "succeeded", state.get("error")
    assert state["stats"]["annotations"] == 1
    assert state["stats"]["reviews"] == 1
    assert state["stats"]["bottles"] == 1
    assert state["sha256"]
    assert state["downloadUrl"].endswith("?variant=current")
    assert service.get_state(8502)["variantId"] == state["variantId"]
    output = store.output_path(8502)
    assert output.is_file()
    with zipfile.ZipFile(output) as zf:
        social = json.loads(zf.read("mybooks/social.json"))
        assert social["annotations"][0]["noteId"] == "note-1"
        assert social["reviews"][0]["comment"] == "服务层评论"
        assert social["bottles"][0]["message"] == "服务层漂流瓶"
        chapter = zf.read(href).decode("utf-8")
        assert "mbk-anno--id-" in chapter


def test_store_expiry_and_cleanup(db, tmp_path):
    store = VariantStore(tmp_path / "variants", ttl_sec=-1)
    store.write_state(8502, {"status": "succeeded", "updatedAt": "2000-01-01T00:00:00+00:00"})
    store.output_path(8502).write_bytes(b"old")
    assert store.read_state(8502) == {}
    result = store.cleanup()
    assert result["removed"] == 1
    assert not store.book_dir(8502).exists()


def test_cleanup_never_touches_non_numeric_revision_dirs(db, tmp_path):
    store = VariantStore(tmp_path / "variants", ttl_sec=-1)
    revision_dir = store.root / ".revisions" / "8502"
    revision_dir.mkdir(parents=True)
    (revision_dir / "rev-1.json").write_text("{}", encoding="utf-8")
    store.cleanup()
    assert (revision_dir / "rev-1.json").is_file()


def test_async_task_uses_worker_session_and_hides_request_payload(db, tmp_path, monkeypatch):
    import time

    session_factory = sessionmaker(bind=db.bind)
    monkeypatch.setattr(ReadingRecord, "_session", classmethod(lambda cls: session_factory()))
    source = tmp_path / "source.epub"
    make_epub(source)
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(store=store)
    task = service.create_task(
        8502,
        {"bottles": [{"message": "不应出现在状态里", "address": "杭州", "addressConsent": True}]},
        source_path=source,
        source_title="测试书",
    )
    assert "request" not in task
    for _ in range(100):
        state = service.get_state(8502)
        if state.get("status") in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    assert state["status"] == "succeeded", state.get("error")
    assert "request" not in state


def test_book_download_dispatches_current_variant_without_quota(db, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from webserver.handlers.book import BookDownload
    from webserver.services import epub_variant_service

    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    output = store.output_path(8502)
    output.parent.mkdir(parents=True)
    output.write_bytes(b"epub")
    store.write_state(
        8502,
        {
            "status": "succeeded",
            "variantId": "share-test",
            "label": "共读版",
            "updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        },
    )
    monkeypatch.setattr(epub_variant_service, "VariantStore", lambda: store)

    handler = object.__new__(BookDownload)
    headers = {}
    handler.get_argument = lambda name, default="": "current" if name == "variant" else default
    handler.set_header = lambda name, value: headers.__setitem__(name, value)
    handler.current_user = SimpleNamespace(id=1)
    handler.request = SimpleNamespace(method="GET")
    assert handler.parse_url_path("/api/book/8502.epub") == str(output)
    assert headers["Content-Type"] == "application/epub+zip"
    disposition = headers["Content-Disposition"]
    if isinstance(disposition, bytes):
        disposition = disposition.decode("utf-8")
    assert "attachment" in disposition
    handler._charge_download("8502", "epub")
