import os
from typing import Any

from webserver import loader
from webserver.models import BookReview, Reader, ReadingRecord
from webserver.services.sync_service import ShareAnnotationsCache

CONF = loader.get_settings()


def note_quote_text(note: dict[str, Any]) -> str:
    ranges = note.get("ranges") if isinstance(note.get("ranges"), list) else []
    for item in ranges:
        if isinstance(item, dict) and item.get("text"):
            return str(item["text"])
    quote = note.get("quote") if isinstance(note.get("quote"), dict) else {}
    return str(quote.get("text") or note.get("quoteText") or note.get("text") or "")


class EpubAnnotationSource:
    def __init__(self, db):
        self.db = db

    def collect(
        self,
        book_id: int,
        *,
        include_annotations: bool = True,
        include_reviews: bool = True,
        max_annotations: int = 2000,
        max_reviews: int = 50,
        reader_ids: list[int] | None = None,
        min_length: int = 0,
        max_readers: int = 20,
    ) -> tuple[dict[str, Any], dict[str, bytes]]:
        payload: dict[str, Any] = {"profiles": [], "annotations": [], "reviews": []}
        readers: dict[int, Reader] = {}
        avatars: dict[str, bytes] = {}
        requested = {int(item) for item in reader_ids or []}
        max_readers = max(1, int(max_readers))
        if include_annotations:
            rows = (
                self.db.query(ReadingRecord)
                .filter(
                    ReadingRecord.kind == ReadingRecord.KIND_NOTES,
                    ReadingRecord.book_id == book_id,
                    ReadingRecord.deleted_at.is_(None),
                )
                .order_by(ReadingRecord.updated_at.desc())
                .all()
            )
            allowed: set[int] = set()
            for row in rows:
                if row.reader_id in allowed:
                    continue
                if requested and row.reader_id not in requested:
                    continue
                if len(allowed) >= max_readers:
                    break
                if not ShareAnnotationsCache.is_disabled(self.db, row.reader_id):
                    allowed.add(row.reader_id)
            used_readers: set[int] = set()
            for row in rows:
                if row.reader_id not in allowed:
                    continue
                note = dict(row.payload or {})
                if note.get("deletedAt") or note.get("deleted"):
                    continue
                note_type = str(note.get("type") or "annotation").lower()
                if note_type in {"bookmark", "ink", "excerpt"}:
                    continue
                if min_length and len(note_quote_text(note).strip()) < min_length:
                    continue
                note["noteId"] = str(note.get("id") or row.record_id)
                note["author"] = self._author(row.reader_id, readers, avatars)
                used_readers.add(row.reader_id)
                payload["annotations"].append(note)
                if len(payload["annotations"]) >= max_annotations:
                    break
        else:
            used_readers = set()
        if include_reviews:
            rows = (
                self.db.query(BookReview)
                .filter(
                    BookReview.book_id == book_id,
                    BookReview.status == BookReview.STATUS_APPROVED,
                    BookReview.deleted_at.is_(None),
                )
                .order_by(BookReview.update_time.desc())
                .limit(max_reviews)
                .all()
            )
            for row in rows:
                if requested and row.reader_id not in requested:
                    continue
                if row.reader_id not in used_readers and len(used_readers) >= max_readers:
                    continue
                used_readers.add(row.reader_id)
                payload["reviews"].append(
                    {
                        "id": f"rv-{row.id}",
                        "reviewId": row.id,
                        "author": self._author(row.reader_id, readers, avatars),
                        "rating": row.rating,
                        "comment": row.comment or "",
                        "status": "approved",
                        "createdAt": row.create_time.isoformat() if row.create_time else "",
                        "updatedAt": row.update_time.isoformat() if row.update_time else "",
                    }
                )
        for reader_id in sorted(used_readers):
            author = self._author(reader_id, readers, avatars)
            payload["profiles"].append(
                {
                    "readerId": reader_id,
                    "nickname": author["nickname"],
                    "avatar": author["avatar"],
                }
            )
        return payload, avatars

    def _author(
        self,
        reader_id: int,
        readers: dict[int, Reader],
        avatars: dict[str, bytes],
    ) -> dict[str, Any]:
        if reader_id not in readers:
            reader = self.db.query(Reader).filter(Reader.id == reader_id).one_or_none()
            readers[reader_id] = reader
            if reader and reader.avatar and not str(reader.avatar).startswith(("http://", "https://")):
                filename = os.path.basename(str(reader.avatar))
                path = os.path.join(CONF.get("static_path", ""), "avatar", filename)
                try:
                    with open(path, "rb") as handle:
                        avatars[filename] = handle.read()
                except OSError:
                    pass
        reader = readers[reader_id]
        avatar = ""
        if reader and reader.avatar and not str(reader.avatar).startswith(("http://", "https://")):
            avatar = os.path.basename(str(reader.avatar))
        return {
            "readerId": reader_id,
            "nickname": (reader.name if reader else "") or "匿名读者",
            "avatar": avatar,
        }
