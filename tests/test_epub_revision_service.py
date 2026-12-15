import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from webserver.epub_extension.errors import ExtensionError
from webserver.epub_extension.models import RevisionBuildInput, RevisionOptions
from webserver.epub_extension.revision_builder import EpubRevisionBuilder
from webserver.services.epub_revision_service import (
    EpubRevisionService,
    RevisionStore,
    STATUS_INTERRUPTED,
    STATUS_ROLLED_BACK,
    STATUS_SUCCEEDED,
)

from .test_epub_extension_builder import make_epub

pytestmark = pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")


@pytest.fixture(autouse=True)
def enable_revision(monkeypatch):
    from webserver.services import epub_revision_service

    monkeypatch.setitem(epub_revision_service.CONF, "EPUB_REVISION_ENABLED", True)
    EpubRevisionService._running.clear()
    yield
    EpubRevisionService._running.clear()


class NoDb:
    def query(self, *args, **kwargs):
        raise RuntimeError("no database in unit test")


class FakeCalibre:
    def __init__(self, path: Path):
        self.path = path
        self.calls = []

    def get_data_as_dict(self, ids):
        return [{"id": ids[0], "fmt_epub": str(self.path)}]

    def add_format(self, book_id, fmt, stream, index_is_id=False, replace=True, notify=True):
        data = stream.read() if hasattr(stream, "read") else Path(stream).read_bytes()
        self.path.write_bytes(data)
        self.calls.append((book_id, fmt, index_is_id, replace))
        return True


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_builder_applies_literal_and_whole_word_rules(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(
        source,
        paragraphs=["<p>The old man went to sea.</p>", "<p>The old man came home.</p>"],
    )
    output = tmp_path / "revised.epub"
    rules = [
        {"id": "rv-0001", "mode": "literal", "from": "sea", "to": "ocean", "order": 0},
        {"id": "rv-0002", "mode": "whole-word", "from": "man", "to": "fisher", "order": 1},
    ]
    result = EpubRevisionBuilder().build(RevisionBuildInput(source, output, rules, RevisionOptions(book_id=1)))
    assert result.stats.matches == 3
    assert result.stats.chapters == 2
    assert result.stats.rule_hits == {"rv-0001": 1, "rv-0002": 2}
    assert output.is_file()
    with zipfile.ZipFile(output) as zf:
        assert zf.testzip() is None
        chapter = zf.read("OEBPS/Text/ch1.xhtml").decode("utf-8")
        assert "fisher" in chapter and "ocean" in chapter
        assert 'mbk-rev--id-rv-0001">ocean</span>' in chapter
        assert 'mbk-rev--id-rv-0002">fisher</span>' in chapter
        assert "mbk-annot" not in chapter
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "dcterms:modified" in opf


def test_builder_rejects_rules_without_matches(tmp_path):
    source = tmp_path / "source.epub"
    make_epub(source)
    with pytest.raises(ExtensionError) as exc:
        EpubRevisionBuilder().build(
            RevisionBuildInput(
                source,
                tmp_path / "x.epub",
                [{"from": "不存在的文本", "to": "替换"}],
                RevisionOptions(),
            )
        )
    assert exc.value.code == "revision.no_match"


def test_apply_and_rollback_restore_original(tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    original = source.read_bytes()
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(source))
    log = service.apply(8502, [{"from": "雨", "to": "雪", "id": "rv-0001"}], operator_id=7)
    assert log["status"] == STATUS_SUCCEEDED
    assert log["stats"]["matches"] == 2
    assert log["affectedNotes"] == 0
    assert log["sourceSha256"] and log["resultSha256"] and log["backupFile"]
    backup = store.backup_path(8502, log["revisionId"])
    assert backup.is_file() and sha(backup) == log["sourceSha256"]
    assert source.read_bytes() != original
    rolled = service.rollback(8502, log["revisionId"], operator_id=8)
    assert rolled["status"] == STATUS_ROLLED_BACK
    assert source.read_bytes() == original


def test_apply_rejects_while_variant_is_running(monkeypatch):
    from webserver.services.epub_variant_service import EpubVariantService

    monkeypatch.setattr(EpubVariantService, "active_book_ids", classmethod(lambda cls: {8502}))
    service = EpubRevisionService(NoDb(), RevisionStore(Path("/tmp/x"), Path("/tmp/y")), None)
    with pytest.raises(ExtensionError) as exc:
        service.apply(8502, [{"from": "雨", "to": "雪"}])
    assert exc.value.code == "variant.busy"


def test_reconcile_marks_interrupted_and_detects_recovery(tmp_path):
    source = tmp_path / "book.epub"
    make_epub(source)
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups")
    not_applied = {
        "revisionId": "20261215-0001-abcdef",
        "bookId": 8502,
        "format": "EPUB",
        "status": "running",
        "sourceSha256": sha(source),
        "resultSha256": "deadbeef",
    }
    applied = {
        "revisionId": "20261215-0002-abcdef",
        "bookId": 8502,
        "format": "EPUB",
        "status": "running",
        "sourceSha256": "deadbeef",
        "resultSha256": sha(source),
    }
    store.write_log(8502, not_applied["revisionId"], not_applied)
    store.write_log(8502, applied["revisionId"], applied)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(source))
    result = service.reconcile_startup(FakeCalibre(source))
    assert result["reconciled"] == 2
    first = store.read_log(8502, not_applied["revisionId"])
    second = store.read_log(8502, applied["revisionId"])
    assert first["status"] == STATUS_INTERRUPTED and first["recovery"] == "not_applied"
    assert second["status"] == STATUS_INTERRUPTED and second["recovery"] == "applied"


def test_logs_are_listed_newest_first(tmp_path):
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups")
    store.write_log(8502, "20261215-0001-aaaaaa", {"revisionId": "20261215-0001-aaaaaa", "startedAt": "2026-12-15T10:00:00+00:00"})
    store.write_log(8502, "20261215-0002-bbbbbb", {"revisionId": "20261215-0002-bbbbbb", "startedAt": "2026-12-15T11:00:00+00:00"})
    logs = store.list_logs(8502)
    assert [item["revisionId"] for item in logs] == ["20261215-0002-bbbbbb", "20261215-0001-aaaaaa"]
    assert json.loads(json.dumps(logs[0]))["revisionId"] == logs[0]["revisionId"]


def test_apply_rejects_too_many_rules(tmp_path, monkeypatch):
    from webserver.services import epub_revision_service

    monkeypatch.setitem(epub_revision_service.CONF, "EPUB_REVISION_MAX_RULES", 1)
    service = EpubRevisionService(NoDb(), RevisionStore(tmp_path / "logs", tmp_path / "backups"), None)
    with pytest.raises(ExtensionError) as exc:
        service.apply(8502, [{"from": "甲", "to": "乙"}, {"from": "丙", "to": "丁"}])
    assert exc.value.code == "revision.too_many_rules"


def test_rollback_fails_when_verification_unavailable(tmp_path, monkeypatch):
    source = tmp_path / "book.epub"
    make_epub(source)
    store = RevisionStore(tmp_path / "logs", tmp_path / "backups", keep=3)
    service = EpubRevisionService(NoDb(), store, FakeCalibre(source))
    log = service.apply(8502, [{"from": "雨", "to": "雪", "id": "rv-0001"}], operator_id=7)
    monkeypatch.setattr(
        EpubRevisionService,
        "_format_path",
        staticmethod(lambda *args, **kwargs: None),
    )
    with pytest.raises(ExtensionError) as exc:
        service.rollback(8502, log["revisionId"], operator_id=8)
    assert exc.value.code == "revision.verify_failed"
    assert store.read_log(8502, log["revisionId"])["status"] == STATUS_SUCCEEDED
