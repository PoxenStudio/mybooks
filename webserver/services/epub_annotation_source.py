import os
from typing import Any

from webserver import loader
from webserver.models import BookReview, Reader, ReadingRecord
from webserver.services.sync_service import ShareAnnotationsCache

CONF = loader.get_settings()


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
    ) -> tuple[dict[str, Any], dict[str, bytes]]:
        payload: dict[str, Any] = {"annotations": [], "reviews": []}
        readers: dict[int, Reader] = {}
        avatars: dict[str, bytes] = {}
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
                if not ShareAnnotationsCache.is_disabled(self.db, row.reader_id):
                    allowed.add(row.reader_id)
            for row in rows:
                if row.reader_id not in allowed:
                    continue
                note = dict(row.payload or {})
                if note.get("deletedAt") or note.get("deleted"):
                    continue
                note_type = str(note.get("type") or "annotation").lower()
                if note_type in {"bookmark", "ink", "excerpt"}:
                    continue
                note["noteId"] = str(note.get("id") or row.record_id)
                note["author"] = self._author(row.reader_id, readers, avatars)
                payload["annotations"].append(note)
                if len(payload["annotations"]) >= max_annotations:
                    break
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
