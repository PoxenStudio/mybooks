import datetime
import json
import time
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from webserver import models
from webserver.epub_extension.builder import EpubExtensionBuilder
from webserver.epub_extension.errors import ExtensionError
from webserver.epub_extension.models import BuildOptions, ExtensionBuildInput
from webserver.models import Base, Item, Reader, ReadingRecord
from webserver.services import epub_inplace_service
from webserver.services.epub_inplace_service import EpubInplaceService, bottle_writer_key
from webserver.services.epub_revision_service import STATUS_SUCCEEDED, RevisionStore

from .test_epub_extension_builder import avatar_bytes, base_payload, make_epub
from .test_epub_revision_service import FakeCalibre

pytestmark = pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")

BOOK_ID = 8502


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
    session.add(Reader(id=1, name="阿澈", avatar=""))
    session.commit()
    yield session
    session.close()


def test_startup_migrates_existing_items_table_for_book_queries():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE items (
                book_id INTEGER NOT NULL PRIMARY KEY,
                count_guest INTEGER NOT NULL,
                count_visit INTEGER NOT NULL,
                count_download INTEGER NOT NULL,
                website VARCHAR(255) NOT NULL,
                collector_id INTEGER,
                sole BOOLEAN NOT NULL,
                book_type INTEGER NOT NULL,
                book_count INTEGER NOT NULL,
                create_time DATETIME,
                src_path VARCHAR(4096) NOT NULL
            )
        """))
        conn.execute(text("""
            INSERT INTO items (
                book_id, count_guest, count_visit, count_download, website,
                sole, book_type, book_count, src_path
            ) VALUES (8502, 0, 1, 2, '', 0, 0, 1, '')
        """))

    models.ensure_new_tables(engine)
    statement = Item.__table__.select().where(Item.book_id == BOOK_ID)
    with engine.connect() as conn:
        row = conn.execute(statement).mappings().one()
        assert row["bottles"] is None

    models.ensure_new_tables(engine)
    assert "bottles" in {column["name"] for column in inspect(engine).get_columns("items")}
    with engine.connect() as conn:
        assert conn.execute(statement).mappings().one()["count_visit"] == 1


def test_startup_adds_reader_guid_column():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE readers (id INTEGER NOT NULL PRIMARY KEY, username VARCHAR(200))"))
    models.ensure_new_tables(engine)
    assert "guid" in {column["name"] for column in inspect(engine).get_columns("readers")}


def make_service(tmp_path, db, source):
    return EpubInplaceService(db, RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3), FakeCalibre(source))


def wait(service, revision_id, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        log = service.read_log(BOOK_ID, revision_id)
        if log and log.get("status") != "running":
            return log
        time.sleep(0.05)
    raise AssertionError("inplace task timeout")


def social_of(path: Path) -> dict:
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("mybooks/social.json"))


def cache_of(db) -> dict:
    row = db.query(Item).filter(Item.book_id == BOOK_ID).one_or_none()
    return json.loads(row.bottles) if row and row.bottles else None


def entry(message: str = "读到这一章想哭", address: str = "杭州") -> dict:
    return {"message": message, "address": address, "addressConsent": True, "nickname": "阿澈"}


def test_empty_book_marks_cache_as_empty_object(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    data = service.bottles(BOOK_ID, source)
    assert data["hasExtension"] is False
    assert data["total"] == 0
    assert data["cached"] is False
    assert cache_of(db) == {}


def test_bottle_write_creates_social_and_cache(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    chapter_before = zipfile.ZipFile(source).read("OEBPS/Text/ch1.xhtml")
    service = make_service(tmp_path, db, source)
    task = service.submit_bottle_write(BOOK_ID, {"add": [entry(), entry("把书送给下一位", "成都")]}, operator_id=1, source_path=source)
    log = wait(service, task["revisionId"])
    assert log["status"] == STATUS_SUCCEEDED, log.get("error")
    assert log["op"] == "bottle-write"
    social = social_of(source)
    assert len(social["bottles"]) == 1
    bottle = social["bottles"][0]
    assert bottle["id"].startswith("bt-")
    assert bottle["message"] == "把书送给下一位"
    guid = db.query(Reader).filter(Reader.id == 1).one().guid
    assert len(guid) == 64
    assert bottle["writerKey"] == bottle_writer_key(BOOK_ID, guid)
    assert guid not in json.dumps(social, ensure_ascii=False)
    assert social["profiles"][0]["nickname"] == "阿澈"
    assert zipfile.ZipFile(source).read("OEBPS/Text/ch1.xhtml") == chapter_before

    cached = cache_of(db)
    assert cached["version"] == 1 and len(cached["items"]) == 1
    assert cached["file"]["size"] > 0
    listing = service.bottles(BOOK_ID, source)
    assert listing["cached"] is True
    assert listing["total"] == 1
    assert listing["items"][0]["nickname"] == "阿澈"

    second = service.submit_bottle_write(BOOK_ID, {"add": [entry("第三次留言", "南京")]}, operator_id=1, source_path=source)
    assert wait(service, second["revisionId"])["status"] == STATUS_SUCCEEDED
    replaced = social_of(source)["bottles"]
    assert len(replaced) == 1
    assert replaced[0]["message"] == "第三次留言"
    assert replaced[0]["writerKey"] == bottle["writerKey"]


def test_bottle_write_keeps_existing_annotations(db, tmp_path):
    source = tmp_path / "book.epub"
    href, quote = make_epub(source)
    payload = base_payload(href, quote)
    payload["bottles"] = []
    payload["reviews"] = []
    EpubExtensionBuilder().build(
        ExtensionBuildInput(source, tmp_path / "seeded.epub", payload, BuildOptions(book_id=BOOK_ID))
    )
    (tmp_path / "seeded.epub").replace(source)
    with zipfile.ZipFile(source) as zf:
        chapter_before = zf.read(href)
        social_before = json.loads(zf.read("mybooks/social.json"))

    service = make_service(tmp_path, db, source)
    task = service.submit_bottle_write(BOOK_ID, {"add": [entry()]}, operator_id=1, source_path=source)
    assert wait(service, task["revisionId"])["status"] == STATUS_SUCCEEDED

    with zipfile.ZipFile(source) as zf:
        assert zf.read(href) == chapter_before
        social = json.loads(zf.read("mybooks/social.json"))
        extension = json.loads(zf.read("mybooks/extension.json"))
    assert [item["noteId"] for item in social["annotations"]] == ["note-1"]
    assert len(social["reviews"]) == 0
    assert len(social["bottles"]) == 1
    assert extension["stats"]["bottles"] == 1
    assert extension["variant"]["id"].startswith("share-")
    assert social_before["annotations"][0]["id"] == social["annotations"][0]["id"]

    second = service.submit_bottle_write(
        BOOK_ID,
        {"add": [entry("替换后的留言")]},
        operator_id=1,
        source_path=source,
    )
    assert wait(service, second["revisionId"])["status"] == STATUS_SUCCEEDED
    rewritten = social_of(source)
    assert [item["noteId"] for item in rewritten["annotations"]] == ["note-1"]
    assert len(rewritten["bottles"]) == 1
    assert rewritten["bottles"][0]["message"] == "替换后的留言"


def test_bottle_write_embeds_avatar_named_by_writer_key(db, tmp_path, monkeypatch):
    static = tmp_path / "static"
    avatar_dir = static / "avatar"
    avatar_dir.mkdir(parents=True)
    (avatar_dir / "user.png").write_bytes(avatar_bytes())
    (avatar_dir / "reader.png").write_bytes(avatar_bytes(color=(20, 60, 180)))
    (avatar_dir / "reader.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
    monkeypatch.setitem(epub_inplace_service.CONF, "static_path", str(static))
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    first = service.submit_bottle_write(
        BOOK_ID,
        {"add": [entry()], "avatar": "user.png"},
        operator_id=1,
        source_path=source,
    )
    assert wait(service, first["revisionId"])["status"] == STATUS_SUCCEEDED
    writer_key = bottle_writer_key(BOOK_ID, db.query(Reader).filter(Reader.id == 1).one().guid)
    avatar_path = f"mybooks/avatars/{writer_key}.png"
    with zipfile.ZipFile(source) as zf:
        names = set(zf.namelist())
        assert avatar_path in names
        social = json.loads(zf.read("mybooks/social.json"))
        assert social["profiles"][0]["avatar"] == avatar_path
        first_avatar = zf.read(avatar_path)

    second = service.submit_bottle_write(
        BOOK_ID,
        {"add": [entry("替换头像")], "avatar": "reader.svg"},
        operator_id=1,
        source_path=source,
    )
    assert wait(service, second["revisionId"])["status"] == STATUS_SUCCEEDED
    with zipfile.ZipFile(source) as zf:
        assert avatar_path in zf.namelist()
        assert zf.read(avatar_path) != first_avatar
        social = json.loads(zf.read("mybooks/social.json"))
        assert social["profiles"][0]["avatar"] == avatar_path
        assert len(social["bottles"]) == 1


def test_bottle_write_drops_unusable_avatar_reference(db, tmp_path, monkeypatch):
    static = tmp_path / "static"
    avatar_dir = static / "avatar"
    avatar_dir.mkdir(parents=True)
    (avatar_dir / "broken.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
    monkeypatch.setitem(epub_inplace_service.CONF, "static_path", str(static))
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    first = service.submit_bottle_write(BOOK_ID, {"add": [entry()]}, operator_id=1, source_path=source)
    assert wait(service, first["revisionId"])["status"] == STATUS_SUCCEEDED
    second = service.submit_bottle_write(
        BOOK_ID,
        {"add": [entry("换头像失败")], "avatar": "broken.svg"},
        operator_id=1,
        source_path=source,
    )
    assert wait(service, second["revisionId"])["status"] == STATUS_SUCCEEDED
    social = social_of(source)
    assert "avatar" not in social["profiles"][0]
    assert not any(name.startswith("mybooks/avatars/") for name in zipfile.ZipFile(source).namelist())


def test_prune_backups_keeps_latest_by_started_at(tmp_path):
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=2)
    entries = [
        ("20261218-9999-aaaa", "2026-12-18T01:00:00+00:00"),
        ("20261218-1111-bbbb", "2026-12-18T02:00:00+00:00"),
        ("20261218-0001-cccc", "2026-12-18T03:00:00+00:00"),
    ]
    for revision_id, started_at in entries:
        backup = store.backup_path(1, revision_id)
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(b"epub")
        store.write_log(
            1,
            revision_id,
            {"revisionId": revision_id, "startedAt": started_at, "status": "succeeded"},
        )
    store.prune_backups(1)
    remaining = {path.stem for path in store.backup_dir(1).glob("*.epub")}
    assert remaining == {"20261218-1111-bbbb", "20261218-0001-cccc"}
    assert store.read_log(1, "20261218-9999-aaaa")["status"] == "backup_expired"
    assert store.read_log(1, "20261218-0001-cccc")["status"] == "succeeded"


def test_bottle_write_backfills_missing_reader_guid(db, tmp_path):
    reader = db.query(Reader).filter(Reader.id == 1).one()
    reader.guid = ""
    db.commit()
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    task = service.submit_bottle_write(BOOK_ID, {"add": [entry()]}, operator_id=1, source_path=source)
    assert wait(service, task["revisionId"])["status"] == STATUS_SUCCEEDED
    db.expire_all()
    guid = db.query(Reader).filter(Reader.id == 1).one().guid
    assert len(guid) == 64
    assert social_of(source)["bottles"][0]["writerKey"] == bottle_writer_key(BOOK_ID, guid)


def test_bottle_write_replaces_same_writer_and_keeps_other_writers(db, tmp_path):
    db.add(Reader(id=2, name="小北", avatar=""))
    db.commit()
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    first = service.submit_bottle_write(BOOK_ID, {"add": [entry("阿澈的瓶")]}, operator_id=1, source_path=source)
    assert wait(service, first["revisionId"])["status"] == STATUS_SUCCEEDED
    second = service.submit_bottle_write(BOOK_ID, {"add": [entry("小北的瓶", "成都")]}, operator_id=2, source_path=source)
    assert wait(service, second["revisionId"])["status"] == STATUS_SUCCEEDED
    third = service.submit_bottle_write(BOOK_ID, {"add": [entry("阿澈新瓶", "杭州")]}, operator_id=1, source_path=source)
    assert wait(service, third["revisionId"])["status"] == STATUS_SUCCEEDED

    bottles = social_of(source)["bottles"]
    assert [item["message"] for item in bottles] == ["阿澈新瓶", "小北的瓶"]
    guids = {
        row.id: row.guid
        for row in db.query(Reader).filter(Reader.id.in_([1, 2])).all()
    }
    assert len(guids[1]) == 64 and len(guids[2]) == 64
    assert guids[1] != guids[2]
    assert [item["writerKey"] for item in bottles] == [
        bottle_writer_key(BOOK_ID, guids[1]),
        bottle_writer_key(BOOK_ID, guids[2]),
    ]


def test_bottle_write_without_address(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    task = service.submit_bottle_write(
        BOOK_ID,
        {"add": [{"message": "只留留言", "addressConsent": False, "nickname": "阿澈"}]},
        operator_id=1,
        source_path=source,
    )
    assert wait(service, task["revisionId"])["status"] == STATUS_SUCCEEDED
    bottle = social_of(source)["bottles"][0]
    assert bottle["message"] == "只留留言"
    assert "address" not in bottle


def test_bottle_write_requires_consent(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    with pytest.raises(ExtensionError) as exc:
        service.submit_bottle_write(
            BOOK_ID,
            {"add": [{"message": "留言", "address": "杭州", "addressConsent": False}]},
            operator_id=1,
            source_path=source,
        )
    assert exc.value.code == "bottle.consent_required"


def test_bottle_write_rejects_link_address(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    with pytest.raises(ExtensionError) as exc:
        service.submit_bottle_write(
            BOOK_ID,
            {"add": [{"message": "留言", "address": "https://example.com", "addressConsent": True}]},
            operator_id=1,
            source_path=source,
        )
    assert exc.value.code == "bottle.invalid"


def test_broken_social_json_returns_file_invalid(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    with zipfile.ZipFile(source, "a") as zf:
        zf.writestr("mybooks/social.json", b"{not json")
    service = make_service(tmp_path, db, source)
    with pytest.raises(ExtensionError) as exc:
        service.bottles(BOOK_ID, source)
    assert exc.value.code == "bottle.file_invalid"
    assert cache_of(db) is None


def test_bottle_batch_reports_dropped_entries(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    task = service.submit_bottle_write(
        BOOK_ID,
        {"add": [entry(f"留言 {index}") for index in range(101)]},
        operator_id=1,
        source_path=source,
    )
    assert task["entries"] == 1
    assert task["dropped"] == 1
    log = wait(service, task["revisionId"])
    assert log["status"] == STATUS_SUCCEEDED
    assert log["summary"]["dropped"] == 1
    bottles = social_of(source)["bottles"]
    assert len(bottles) == 1
    assert bottles[0]["message"] == "留言 99"


def test_bottle_write_rejects_social_without_extension(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    with zipfile.ZipFile(source, "a") as zf:
        zf.writestr("mybooks/social.json", json.dumps({"profiles": [], "bottles": []}))
    service = make_service(tmp_path, db, source)
    task = service.submit_bottle_write(BOOK_ID, {"add": [entry()]}, operator_id=1, source_path=source)
    log = wait(service, task["revisionId"])
    assert log["status"] == "failed"
    assert log["error"]["code"] == "bottle.file_invalid"


def test_bottle_profile_skips_avatar_when_disabled(db, tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    service = make_service(tmp_path, db, source)
    item = entry()
    item["useAvatar"] = False
    task = service.submit_bottle_write(BOOK_ID, {"add": [item]}, operator_id=1, source_path=source)
    assert wait(service, task["revisionId"])["status"] == STATUS_SUCCEEDED
    profiles = social_of(source)["profiles"]
    assert len(profiles) == 1
    assert "avatar" not in profiles[0]
