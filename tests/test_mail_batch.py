# -*- coding: UTF-8 -*-

import unittest
from unittest import mock

from webserver.services import mail as mail_module
from webserver.services.mail import MailService
from webserver.services.mail_batch import pack_minimal_groups


class PackMinimalGroupsTest(unittest.TestCase):

    def test_empty_items(self):
        groups, optimal = pack_minimal_groups([], 100)
        self.assertEqual([], groups)
        self.assertTrue(optimal)

    def test_single_mail_when_total_fits(self):
        items = [(1, 30), (2, 20), (3, 10)]
        groups, optimal = pack_minimal_groups(items, 100)
        self.assertTrue(optimal)
        self.assertEqual([[1, 2, 3]], groups)

    def test_item_exceeding_capacity_raises(self):
        with self.assertRaises(ValueError):
            pack_minimal_groups([(1, 101)], 100)

    def test_finds_minimal_bins_better_than_ffd(self):
        items = [(1, 6), (2, 5), (3, 3), (4, 2), (5, 2), (6, 2)]
        groups, optimal = pack_minimal_groups(items, 10)
        self.assertTrue(optimal)
        self.assertEqual(2, len(groups))
        for group in groups:
            total = sum(dict(items)[key] for key in group)
            self.assertLessEqual(total, 10)

    def test_groups_preserve_order_and_capacity(self):
        items = [(10, 12), (20, 8), (30, 9), (40, 11)]
        groups, optimal = pack_minimal_groups(items, 20)
        self.assertTrue(optimal)
        self.assertEqual(2, len(groups))
        self.assertEqual([[10, 20], [30, 40]], groups)

    def test_all_keys_preserved_once(self):
        items = [(i, 7) for i in range(20)]
        groups, _ = pack_minimal_groups(items, 20)
        flat = sorted(key for group in groups for key in group)
        self.assertEqual(list(range(20)), flat)
        for group in groups:
            self.assertLessEqual(len(group) * 7, 20)


class ResolveSiteUrlTest(unittest.TestCase):

    def test_configured_site_url_has_priority(self):
        with mock.patch.dict(
            mail_module.CONF,
            {"SITE_URL": "https://configured.example/", "site_url": "https://legacy.example"},
        ):
            resolved = MailService()._resolve_site_url("http://request.example")
        self.assertEqual("https://configured.example", resolved)

    def test_request_site_url_used_when_not_configured(self):
        with mock.patch.dict(mail_module.CONF, {"SITE_URL": "", "site_url": ""}):
            resolved = MailService()._resolve_site_url("http://request.example")
        self.assertEqual("http://request.example", resolved)


if __name__ == "__main__":
    unittest.main()
