#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import time

from sqlalchemy import and_, func, or_

from webserver.models import BookAssociation

CAT_ORIGINAL = "original"
CAT_TRANSLATION = "translation"
CAT_TRANSLATOR = "translator"
CAT_PUBLISHER = "publisher"
CAT_PUBDATE = "pubdate"

UI_CATEGORIES = (CAT_ORIGINAL, CAT_TRANSLATION, CAT_TRANSLATOR, CAT_PUBLISHER, CAT_PUBDATE)
SYMMETRIC_CATEGORIES = (CAT_TRANSLATOR, CAT_PUBLISHER, CAT_PUBDATE)


def new_link_id(db):
    max_link = db.query(func.max(BookAssociation.link_id)).scalar() or 0
    return max(int(time.time() * 1_000_000), int(max_link) + 1)


def _pair_condition(a, b):
    return or_(
        and_(BookAssociation.book_id == a, BookAssociation.related_book_id == b),
        and_(BookAssociation.book_id == b, BookAssociation.related_book_id == a),
    )


def latest_link_id(db, book_id):
    row = (
        db.query(BookAssociation)
        .filter(or_(BookAssociation.book_id == book_id, BookAssociation.related_book_id == book_id))
        .order_by(BookAssociation.update_time.desc(), BookAssociation.id.desc())
        .first()
    )
    return row.link_id if row else None


def group_entries(db, link_id):
    if not link_id:
        return []
    return db.query(BookAssociation).filter(BookAssociation.link_id == link_id).order_by(BookAssociation.id.asc()).all()


def group_book_ids(db, link_id):
    ids = set()
    for row in group_entries(db, link_id):
        ids.add(row.book_id)
        ids.add(row.related_book_id)
    return ids


def normalize_pair(current_id, other_id, ui_category):
    if ui_category == CAT_ORIGINAL:
        return other_id, current_id, CAT_TRANSLATION
    if ui_category == CAT_TRANSLATION:
        return current_id, other_id, CAT_TRANSLATION
    return current_id, other_id, ui_category


def find_pair(db, a, b):
    return db.query(BookAssociation).filter(_pair_condition(a, b)).order_by(BookAssociation.id.asc()).all()


def upsert_pair(db, link_id, current_id, other_id, ui_category):
    if current_id == other_id or ui_category not in UI_CATEGORIES:
        return None
    left, right, stored = normalize_pair(current_id, other_id, ui_category)
    rows = find_pair(db, current_id, other_id)
    now = datetime.datetime.now()
    if rows:
        row = rows[0]
        for extra in rows[1:]:
            db.delete(extra)
        if len(rows) > 1:
            db.flush()
        row.link_id = link_id
        row.book_id = left
        row.related_book_id = right
        row.category = stored
        row.update_time = now
        return row
    row = BookAssociation(link_id, left, right, stored)
    db.add(row)
    return row


def ensure_link_id(db, current_id, other_ids):
    ordered = []
    current_link = latest_link_id(db, current_id)
    if current_link:
        ordered.append(current_link)
    for other_id in other_ids:
        link = latest_link_id(db, other_id)
        if link and link not in ordered:
            ordered.append(link)
    if not ordered:
        return new_link_id(db)
    target = ordered[0]
    stale = set(ordered[1:])
    if stale:
        db.query(BookAssociation).filter(BookAssociation.link_id.in_(stale)).update(
            {BookAssociation.link_id: target}, synchronize_session=False
        )
    return target


def delete_book(db, book_id):
    db.query(BookAssociation).filter(
        or_(BookAssociation.book_id == book_id, BookAssociation.related_book_id == book_id)
    ).delete(synchronize_session=False)


def effective_category(row, book_id):
    if row.category == CAT_TRANSLATION:
        return CAT_ORIGINAL if row.book_id == book_id else CAT_TRANSLATION
    return row.category


def entries_for_book(db, book_id):
    link_id = latest_link_id(db, book_id)
    if not link_id:
        return []
    order = []
    latest_rows = {}
    direct_rows = {}
    for row in group_entries(db, link_id):
        pair = {row.book_id, row.related_book_id}
        for other_id in (row.book_id, row.related_book_id):
            if other_id == book_id:
                continue
            if other_id not in latest_rows:
                order.append(other_id)
            prev = latest_rows.get(other_id)
            if prev is None or (row.update_time, row.id) >= (prev.update_time, prev.id):
                latest_rows[other_id] = row
            if pair == {book_id, other_id}:
                prev = direct_rows.get(other_id)
                if prev is None or (row.update_time, row.id) >= (prev.update_time, prev.id):
                    direct_rows[other_id] = row
    return [
        (other_id, effective_category(direct_rows.get(other_id) or latest_rows[other_id], other_id))
        for other_id in order
    ]


def save(db, current_id, additions=None, updates=None, deletions=None):
    additions = additions or []
    updates = updates or []
    deletions = deletions or []

    link_id = latest_link_id(db, current_id)
    allowed = group_book_ids(db, link_id) - {current_id} if link_id else set()
    for book_id in deletions:
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            continue
        if book_id in allowed:
            delete_book(db, book_id)

    pending_additions = {}
    for item in additions:
        try:
            book_id = int(item.get("book_id"))
        except (TypeError, ValueError, AttributeError):
            continue
        category = item.get("category")
        if book_id == current_id or category not in UI_CATEGORIES:
            continue
        pending_additions[book_id] = category

    if pending_additions:
        link_id = ensure_link_id(db, current_id, list(pending_additions.keys()))
        for book_id, category in pending_additions.items():
            upsert_pair(db, link_id, current_id, book_id, category)

    for item in updates:
        try:
            book_id = int(item.get("book_id"))
        except (TypeError, ValueError, AttributeError):
            continue
        category = item.get("category")
        if book_id == current_id or category not in UI_CATEGORIES:
            continue
        target_link = latest_link_id(db, current_id)
        if target_link is None or book_id not in group_book_ids(db, target_link):
            continue
        upsert_pair(db, target_link, current_id, book_id, category)

    db.commit()
    return latest_link_id(db, current_id)
