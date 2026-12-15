import datetime
import json
import threading
import time
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver.models import Base, BookReview, Reader, ReadingRecord
from webserver.epub_extension.errors import ExtensionError
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.epub_variant_service import EpubVariantService, VariantStore

from .test_epub_extension_builder import make_epub

pytestmark = pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")


@pytest.fixture(autouse=True)
def reset_task_registry(monkeypatch):
    from webserver.services import epub_variant_service
    from webserver.services.background_service import BackgroundService

    monkeypatch.setitem(epub_variant_service.CONF, "EPUB_VARIANT_ENABLED", True)
    with BackgroundService()._tasks_lock:
        BackgroundService()._tasks.clear()
    EpubVariantService._shared_tasks.clear()
    yield
    with BackgroundService()._tasks_lock:
        BackgroundService()._tasks.clear()
    EpubVariantService._shared_tasks.clear()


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


def test_store_cleanup_skips_active_books(tmp_path):
    store = VariantStore(tmp_path / "variants", ttl_sec=-1)
    store.write_state(8502, {"status": "succeeded", "updatedAt": "2000-01-01T00:00:00+00:00"})
    assert store.cleanup({8502})["removed"] == 0
    assert store.book_dir(8502).is_dir()
    assert store.cleanup()["removed"] == 1
    assert not store.book_dir(8502).exists()


def test_boot_cleanup_reconciles_running_state(tmp_path):
    store = VariantStore(tmp_path / "variants")
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    store.write_state(8502, {"status": "running", "updatedAt": now})
    store.tmp_path(8502).write_bytes(b"partial")
    result = store.boot_cleanup()
    assert result["reconciled"] == 1
    assert store.read_raw(8502)["status"] == "failed"
    assert not store.tmp_path(8502).exists()


def test_create_task_hits_identical_input(db, tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    record = db.query(ReadingRecord).one()
    record.payload = {**record.payload, "text": quote, "href": href}
    db.commit()
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store)
    first = service.generate(8502, {"label": "共读版"}, source_path=source, source_title="测试书")
    assert first["status"] == "succeeded", first.get("error")
    hit = service.create_task(8502, {"label": "换个名字"}, source_path=source, source_title="测试书")
    assert hit["hit"] is True
    assert hit["downloadUrl"].endswith("?variant=current")
    assert hit["variantId"] == first["variantId"]


def test_create_task_rebuilds_after_content_change(db, tmp_path):
    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    record = db.query(ReadingRecord).one()
    record.payload = {**record.payload, "text": quote, "href": href}
    db.commit()
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store)
    first = service.generate(8502, {}, source_path=source, source_title="测试书")
    assert first["status"] == "succeeded", first.get("error")
    record.payload = {**record.payload, "note": "修改后的笔记"}
    db.commit()
    task = service.create_task(8502, {}, source_path=source, source_title="测试书")
    assert task["hit"] is False
    assert task["status"] in {"queued", "running"}


def test_needs_confirm_confirm_and_discard(db, tmp_path, monkeypatch):
    from webserver.services import epub_variant_service

    monkeypatch.setitem(epub_variant_service.CONF, "EPUB_VARIANT_UNLOCATED_MAX_RATIO", 0.2)
    source = tmp_path / "source.epub"
    make_epub(source)
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store)
    state = service.generate(8502, {}, source_path=source, source_title="测试书")
    assert state["status"] == "needs_confirm", state.get("error")
    assert state["downloadUrl"] == ""
    assert state["report"]["requiresConfirm"] is True
    assert store.tmp_path(8502).is_file()
    assert not store.output_path(8502).exists()
    confirmed = service.confirm(8502, operator_id=1)
    assert confirmed["status"] == "succeeded"
    assert store.output_path(8502).is_file()
    assert not store.tmp_path(8502).exists()

    service.generate(8502, {}, source_path=source, source_title="测试书")
    assert store.tmp_path(8502).is_file()
    assert service.discard(8502, operator_id=1)["status"] == "none"
    assert not store.tmp_path(8502).exists()
    assert service.current(8502) is None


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
    href, quote = make_epub(source)
    record = db.query(ReadingRecord).one()
    record.payload = {**record.payload, "text": quote, "href": href}
    db.commit()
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
        state = EpubVariantService(store=store).get_state(8502)
        if state.get("status") in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    assert state["status"] == "succeeded", state.get("error")
    assert "request" not in state
    background = state["backgroundTask"]
    assert background["status"] == "completed"
    assert background["progress"] == 100
    assert background["progress_data"]["stage"] == "done"
    assert background["progress_data"]["variantId"] == state["variantId"]
    assert background["progress_data"]["downloadUrl"].endswith("?variant=current")
    assert "批注" in background["service_item"]


def test_background_progress_reports_real_stages(db, tmp_path):
    from webserver.epub_extension.builder import EpubExtensionBuilder

    source = tmp_path / "source.epub"
    href, quote = make_epub(source)
    payload = {
        "profiles": [{"id": "p-0001", "nickname": "阿澈"}],
        "annotations": [
            {
                "id": "an-progress01",
                "author": "p-0001",
                "style": "highlight",
                "color": "yellow",
                "locator": {"href": href, "quote": {"text": quote}},
            }
        ],
    }
    stages = []
    options = BuildOptions(
        book_id=1,
        source_sha256="abc",
        progress_callback=lambda stage, progress, data: stages.append((stage, progress)),
    )
    result = EpubExtensionBuilder().build(ExtensionBuildInput(source, tmp_path / "out.epub", payload, options))
    assert result.stats.annotations == 1
    assert [stage for stage, _ in stages] == ["preflight", "render", "social", "pack", "validate"]
    assert [progress for _, progress in stages] == sorted(progress for _, progress in stages)


def test_failed_task_updates_background_error(db, tmp_path):
    from webserver.services.background_service import BackgroundTask

    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store)
    state = service.generate(8502, {}, source_path=tmp_path / "missing.epub", source_title="缺失书")
    assert state["status"] == "failed"
    records = list(BackgroundService()._tasks.values())
    assert len(records) == 1
    assert records[0].status == BackgroundTask.STATUS_FAILED
    assert records[0].error_message
    assert records[0].progress_data["stage"] == "failed"


def test_book_download_dispatches_current_variant_without_quota(db, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from webserver.handlers import book as book_module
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
    charged = []
    audit_events = []
    from webserver.services import audit as audit_module

    monkeypatch.setattr(audit_module, "log_event", lambda action, **fields: audit_events.append(action))

    handler = object.__new__(BookDownload)
    headers = {}
    handler.get_argument = lambda name, default="": "current" if name == "variant" else default
    handler.set_header = lambda name, value: headers.__setitem__(name, value)
    handler.current_user = SimpleNamespace(id=1)
    handler.request = SimpleNamespace(method="GET", remote_ip="127.0.0.1")
    handler.is_opds = False
    handler._charge_download = lambda bid, fmt: charged.append((bid, fmt))
    assert handler.parse_url_path("/api/book/8502.epub") == str(output)
    assert headers["Content-Type"] == "application/epub+zip"
    assert headers["Cache-Control"] == "no-store"
    disposition = headers["Content-Disposition"]
    if isinstance(disposition, bytes):
        disposition = disposition.decode("utf-8")
    assert "attachment" in disposition
    assert charged == [("8502", "epub-variant")]
    assert audit_events == ["variant.download"]
    assert (1, "8502", "epub", False, "current") not in BookDownload._download_cache

def test_variant_download_charges_statistics_without_quota(monkeypatch):
    from types import SimpleNamespace

    from webserver.handlers import book as book_module
    from webserver.handlers.book import BookDownload

    calls = []
    monkeypatch.setattr(
        book_module.BookAccessService,
        "share_download_granted",
        staticmethod(lambda handler, book_id: False),
    )

    def fake_charge(reader, book_id, fmt, protocol, consume_quota=True):
        calls.append((book_id, fmt, protocol, consume_quota))
        return SimpleNamespace(allowed=True, used=0, quota=0)

    monkeypatch.setattr(book_module.DownloadQuotaService, "charge", staticmethod(fake_charge))
    handler = object.__new__(BookDownload)
    handler.current_user = SimpleNamespace(id=1)
    handler.request = SimpleNamespace(method="GET", remote_ip="127.0.0.1")
    handler.is_opds = False
    handler._is_variant_download = True
    handler._charge_download("8502", "epub")
    assert calls == [("8502", "epub-variant", book_module.Reading.PROTOCOL_WEB, False)]


def test_variant_download_guest_skips_quota(monkeypatch):
    from types import SimpleNamespace

    from webserver.handlers import book as book_module
    from webserver.handlers.book import BookDownload

    monkeypatch.setattr(
        book_module.BookAccessService,
        "share_download_granted",
        staticmethod(lambda handler, book_id: False),
    )
    calls = []
    monkeypatch.setattr(
        book_module.GuestDownloadQuotaService,
        "charge",
        classmethod(lambda cls, ip, bid: calls.append((ip, bid))),
    )
    handler = object.__new__(BookDownload)
    handler.current_user = None
    handler.request = SimpleNamespace(method="GET", remote_ip="127.0.0.1")
    handler.is_opds = False
    handler._is_variant_download = True
    handler._charge_download("8502", "epub")
    assert calls == []


def test_cancel_clears_pending_and_marks_canceled(tmp_path):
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
    result = service.cancel(8502, operator_id=1)
    assert result["status"] == "canceled"
    assert "pending" not in task
    assert store.read_raw(8502)["status"] == "canceled"


def test_check_control_rejects_cancel_and_timeout(tmp_path):
    service = EpubVariantService(store=VariantStore(tmp_path / "variants"))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ExtensionError) as exc:
        service._check_control({"cancelEvent": cancel})
    assert exc.value.code == "variant.canceled"
    with pytest.raises(ExtensionError) as exc:
        service._check_control({"deadline": time.monotonic() - 1})
    assert exc.value.code == "variant.timeout"


def test_discard_finishes_background_task(tmp_path, monkeypatch):
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    store.write_state(8502, {"status": "needs_confirm", "backgroundTaskId": 77, "updatedAt": now})
    store.tmp_path(8502).write_bytes(b"pending")
    service = EpubVariantService(store=store)
    calls = []
    monkeypatch.setattr(service, "_background_finished", lambda task, state: calls.append((task, state)))
    result = service.discard(8502, operator_id=1)
    assert result["status"] == "none"
    assert calls and calls[0][1]["status"] == "canceled"
    assert calls[0][0]["bookId"] == 8502
    assert not store.tmp_path(8502).exists()
    assert store.read_raw(8502) == {}


def test_executor_respects_concurrency_config(tmp_path, monkeypatch):
    from webserver.services import epub_variant_service

    monkeypatch.setitem(epub_variant_service.CONF, "EPUB_VARIANT_MAX_CONCURRENT", 1)
    monkeypatch.setattr(EpubVariantService, "_executor", None)
    executor = EpubVariantService.executor()
    try:
        assert executor._max_workers == 1
    finally:
        executor.shutdown(wait=False)


def test_prepare_passes_source_modified_and_reuses_stamp(db, tmp_path):
    class FakeCalibre:
        def __init__(self, path):
            self.path = path

        def get_data_as_dict(self, ids):
            return [
                {
                    "id": ids[0],
                    "title": "测试书",
                    "fmt_epub": str(self.path),
                    "last_modified": datetime.datetime(2026, 11, 1, 8, 0, tzinfo=datetime.timezone.utc),
                }
            ]

    source = tmp_path / "source.epub"
    make_epub(source)
    store = VariantStore(tmp_path / "variants", ttl_sec=3600)
    service = EpubVariantService(db, store, FakeCalibre(source))
    context = service.prepare(8502, {"include": {"reviews": False}, "bottles": []})
    assert context["sourceModified"] == "2026-11-01T08:00:00+00:00"
    first_sha = context["sourceSha256"]
    store.write_state(
        8502,
        {
            "status": "succeeded",
            "sourceStamp": context["sourceStamp"],
            "sourceSha256": first_sha,
            "updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        },
    )
    assert service.prepare(8502, {})["sourceSha256"] == first_sha
