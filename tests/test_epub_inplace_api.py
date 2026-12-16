import json

from tests.test_main import BID_EPUB, BID_TXT, TestWithUserLogin, main, setUpModule as init


def setUpModule():
    init()


class TestEpubInplaceApi(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        main.CONF["EPUB_REVISION_ENABLED"] = True

    def tearDown(self):
        main.CONF["EPUB_REVISION_ENABLED"] = False
        super().tearDown()

    def raw(self, url, method="GET", body=None):
        rsp = self.fetch(url, method=method, body=body)
        return rsp.code, json.loads(rsp.body)

    def test_sources_lists_annotations(self):
        d = self.json("/api/admin/book/%d/epub-annotations/sources" % BID_EPUB)
        self.assertEqual(d["err"], "ok")
        self.assertTrue(d["hasEpub"])
        self.assertGreaterEqual(d["total"], 0)
        self.assertIn("readerId", d["self"])
        self.assertIsInstance(d["users"], list)
        self.assertGreater(d["limits"]["maxAnnotations"], 0)

    def test_sources_requires_epub_target(self):
        code, d = self.raw("/api/admin/book/%d/epub-annotations/sources" % BID_TXT)
        self.assertEqual(code, 400)
        self.assertEqual(d["err"], "inplace.no_target")

    def test_merge_rejects_unknown_scope(self):
        d = self.json(
            "/api/admin/book/%d/epub-annotations/merge" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "bogus", "mode": "append"}),
        )
        self.assertEqual(d["err"], "params.invalid")

    def test_merge_requires_reader_ids_for_users_scope(self):
        d = self.json(
            "/api/admin/book/%d/epub-annotations/merge" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "users", "mode": "append"}),
        )
        self.assertEqual(d["err"], "params.invalid")

    def test_bottles_listing_returns_contract(self):
        d = self.json("/api/admin/book/%d/epub-bottles" % BID_EPUB)
        self.assertEqual(d["err"], "ok")
        self.assertIn("hasExtension", d)
        self.assertIn("cached", d)
        self.assertIn("items", d)
        self.assertEqual(d["total"], len(d["items"]))

    def test_endpoints_hidden_when_disabled(self):
        main.CONF["EPUB_REVISION_ENABLED"] = False
        code, d = self.raw("/api/admin/book/%d/epub-bottles" % BID_EPUB)
        self.assertEqual(code, 403)
        self.assertEqual(d["err"], "inplace.disabled")
