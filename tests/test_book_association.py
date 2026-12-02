#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

from webserver import models
from webserver.base import book_data_cascade
from webserver.models import BookAssociation
from webserver.services import book_association_service as service


class TestBookAssociationService(unittest.TestCase):

    def setUp(self):
        engine = create_engine("sqlite://")
        self.session = scoped_session(sessionmaker(bind=engine, autoflush=True, autocommit=False))
        models.bind_session(self.session)
        models.Base.metadata.create_all(engine)

    def tearDown(self):
        self.session.remove()

    def rows(self):
        return self.session.query(BookAssociation).order_by(BookAssociation.id).all()

    def test_original_role_is_normalized_to_left(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "original"}])
        row = self.rows()[0]
        self.assertEqual((row.book_id, row.related_book_id, row.category), (2, 1, "translation"))
        self.assertEqual(service.entries_for_book(self.session, 1), [(2, "original")])
        self.assertEqual(service.entries_for_book(self.session, 2), [(1, "translation")])

    def test_same_pair_is_overwritten_not_duplicated(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "original"}])
        service.save(self.session, 2, additions=[{"book_id": 1, "category": "translation"}])
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "publisher"}])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0].category, "publisher")

    def test_link_ids_are_merged(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "original"}])
        service.save(self.session, 1, additions=[{"book_id": 3, "category": "publisher"}])
        service.save(self.session, 4, additions=[{"book_id": 3, "category": "original"}])
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({row.link_id for row in rows}), 1)
        self.assertEqual(service.entries_for_book(self.session, 4), [(2, "original"), (1, "publisher"), (3, "original")])
        self.assertEqual(service.entries_for_book(self.session, 3), [(2, "original"), (1, "publisher"), (4, "translation")])

    def test_remove_book_keeps_other_links(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "original"}])
        service.save(self.session, 1, additions=[{"book_id": 3, "category": "publisher"}])
        link_id = self.rows()[0].link_id
        service.save(self.session, 1, deletions=[2])
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].link_id, link_id)
        self.assertEqual(service.entries_for_book(self.session, 1), [(3, "publisher")])

    def test_update_category(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "publisher"}])
        service.save(self.session, 1, updates=[{"book_id": 2, "category": "pubdate"}])
        self.assertEqual(service.entries_for_book(self.session, 1), [(2, "pubdate")])

    def test_delete_book_clears_both_sides(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "original"}])
        service.save(self.session, 3, additions=[{"book_id": 2, "category": "publisher"}])
        service.delete_book(self.session, 2)
        self.session.commit()
        self.assertEqual(self.rows(), [])

    def test_cascade_delete_removes_associations(self):
        service.save(self.session, 1, additions=[{"book_id": 2, "category": "original"}])
        service.save(self.session, 1, additions=[{"book_id": 3, "category": "publisher"}])
        with mock.patch.object(book_data_cascade.BookReviewService, "invalidate_stats"), \
                mock.patch.object(book_data_cascade.BookShareService, "invalidate_cache"):
            book_data_cascade.cascade_delete_book_data(self.session, 2)
        self.assertEqual(service.entries_for_book(self.session, 1), [(3, "publisher")])


if __name__ == "__main__":
    unittest.main()
