#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""百度网盘导入的纯逻辑测试：链接解析、Cookie、文件名清洗、限额过滤与错误映射。"""

import os
import unittest
from unittest import mock

from webserver.services import baidu_pan as bp
from webserver.services import baidu_pan_open as bp_open

MB = 1024 * 1024


class FakeSession(object):
    def close(self):
        pass


class TestParseShareUrl(unittest.TestCase):

    def test_standard_link(self):
        surl, shorturl, pwd = bp.parse_share_url(
            "https://pan.baidu.com/s/1XXNebQLi5jaPPHBqZNAa_g?pwd=chyx"
        )
        self.assertEqual("XXNebQLi5jaPPHBqZNAa_g", surl)
        self.assertEqual("1XXNebQLi5jaPPHBqZNAa_g", shorturl)
        self.assertEqual("chyx", pwd)

    def test_share_init_and_fragment(self):
        self.assertEqual(
            ("XXNebQLi5jaPPHBqZNAa_g", "1XXNebQLi5jaPPHBqZNAa_g", "chyx"),
            bp.parse_share_url("pan.baidu.com/share/init?surl=1XXNebQLi5jaPPHBqZNAa_g#chyx"),
        )
        self.assertEqual(
            "chyx",
            bp.parse_share_url("https://pan.baidu.com/s/1XXNebQLi5jaPPHBqZNAa_g#pwd=chyx")[2],
        )

    def test_no_password_allowed(self):
        self.assertEqual("", bp.parse_share_url("https://pan.baidu.com/s/1abcdef")[2])

    def test_normalized_url_drops_password(self):
        surl, shorturl, _ = bp.parse_share_url("https://pan.baidu.com/s/1abcdef?pwd=ab12")
        self.assertEqual("https://pan.baidu.com/s/1abcdef", bp.normalize_share_url(shorturl))

    def test_invalid_links(self):
        for raw in (
            "",
            "https://example.com/s/1abcdef",
            "https://pan.baidu.com.evil.com/s/1abcdef",
            "https://pan.baidu.com:8443/s/1abcdef",
            "https://pan.baidu.com/disk/home",
            "https://pan.baidu.com/s/",
            "https://pan.baidu.com/s/1ab%2Fcd",
            "https://pan.baidu.com/s/1abcdef?pwd=abc",
        ):
            with self.assertRaises(bp.BaiduPanError) as ctx:
                bp.parse_share_url(raw)
            self.assertEqual("baidu_pan.invalid_url", ctx.exception.code)


class TestCookieAndFilename(unittest.TestCase):

    def test_parse_cookie(self):
        cookies = bp.parse_cookie(" BDUSS = a1 ; STOKEN=b2; other=; ")
        self.assertEqual({"BDUSS": "a1", "STOKEN": "b2", "other": ""}, cookies)

    def test_client_requires_login_keys(self):
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp.BaiduPanClient("BDUSS=a1")
        self.assertEqual("baidu_pan.cookie_invalid", ctx.exception.code)
        with mock.patch.object(bp.requests.Session, "cookies", create=True):
            bp.BaiduPanClient("BDUSS=a1; STOKEN=b2")

    def test_sanitize_component(self):
        self.assertEqual("c.epub", bp.sanitize_component("../a/b\\c.epub"))
        self.assertEqual("unnamed", bp.sanitize_component(".."))
        self.assertEqual("unnamed", bp.sanitize_component(""))
        cleaned = bp.sanitize_component("bad\x00name\x1f.txt")
        self.assertEqual("badname.txt", cleaned)
        long_name = bp.sanitize_component("汉" * 200 + ".epub")
        self.assertTrue(long_name.endswith(".epub"))
        self.assertLessEqual(len(long_name.encode("utf-8")), 200)

    def test_relative_parts(self):
        self.assertEqual(["合集", "第一卷", "三体.epub"], bp.relative_parts("/合集/第一卷/三体.epub"))


class TestClientLogin(unittest.TestCase):

    def make_client(self):
        with mock.patch.object(bp.requests.Session, "cookies", create=True):
            return bp.BaiduPanClient("BDUSS=a; STOKEN=b")

    def test_check_login_maps_expired_cookie(self):
        client = self.make_client()
        resp = mock.Mock()
        resp.json.return_value = {"errno": -6, "errmsg": "用户未登录"}
        with mock.patch.object(client, "_request", return_value=resp):
            with self.assertRaises(bp.BaiduPanError) as ctx:
                client.check_login()
        self.assertEqual("baidu_pan.login_failed", ctx.exception.code)
        self.assertIn("登录信息已失效", ctx.exception.msg)

    def test_list_share_errno2_maps_to_login_failed(self):
        client = self.make_client()
        resp = mock.Mock()
        resp.json.return_value = {"errno": 2, "show_msg": "啊哦，链接出错了"}
        with mock.patch.object(client, "_request", return_value=resp), \
                mock.patch.object(client, "bdstoken", return_value=""):
            with self.assertRaises(bp.BaiduPanError) as ctx:
                client.list_share(1, 2)
        self.assertEqual("baidu_pan.login_failed", ctx.exception.code)
        self.assertIn("链接出错了", ctx.exception.msg)

    def test_client_ignores_stale_bdclnd(self):
        with mock.patch.object(bp.requests.Session, "cookies", create=True):
            client = bp.BaiduPanClient("BDUSS=a; STOKEN=b; BDCLND=r%2B1")
        self.assertEqual("", client.session.cookies.get("BDCLND", ""))

    def test_sekey_single_encoded(self):
        client = self.make_client()
        client.randsk = "a%2Bb%3D"
        self.assertEqual("a+b=", client._sekey())

    def test_list_share_root_param_only_for_root(self):
        client = self.make_client()
        resp = mock.Mock()
        resp.json.return_value = {"errno": 0, "list": []}
        with mock.patch.object(client, "_request", return_value=resp) as req, \
                mock.patch.object(client, "bdstoken", return_value=""):
            client.list_share(1, 2)
            self.assertEqual(1, req.call_args.kwargs["params"].get("root"))
            client.list_share(1, 2, dir_path="/Share/1204")
            self.assertNotIn("root", req.call_args.kwargs["params"])


class TestSummarizeShare(unittest.TestCase):

    def file(self, path, size=1 * MB):
        return {"path": path, "name": os.path.basename(path), "size": size, "fs_id": 1, "md5": "", "dir": "/"}

    def test_filters_non_ebook_and_dedupe(self):
        files = [
            self.file("/三体.epub"),
            self.file("/readme.jpg"),
            self.file("/cover.mp3"),
            self.file("/旧.epub"),
        ]
        plan = bp.summarize_share("https://pan.baidu.com/s/1x", files, False, {"/旧.epub"})
        self.assertEqual(4, plan["total_files"])
        self.assertEqual(1, plan["supported_files"])
        self.assertEqual(1, plan["already_imported"])
        self.assertEqual(0, plan["oversized_files"])
        self.assertEqual(["/三体.epub"], [f["path"] for f in plan["candidates"]])

    def test_same_name_in_different_dirs_is_kept(self):
        files = [self.file("/a/书.epub"), self.file("/b/书.epub")]
        plan = bp.summarize_share("https://pan.baidu.com/s/1x", files, False, {"/a/书.epub"})
        self.assertEqual(["/b/书.epub"], [f["path"] for f in plan["candidates"]])

    def test_oversized_files_are_skipped(self):
        files = [self.file("/ok.epub", 20 * MB), self.file("/big.pdf", 20 * MB + 1)]
        plan = bp.summarize_share("https://pan.baidu.com/s/1x", files, False, set())
        self.assertEqual(1, plan["oversized_files"])
        self.assertEqual(1, plan["supported_files"])

    def test_all_too_large(self):
        files = [self.file("/big.pdf", 21 * MB)]
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp.summarize_share("https://pan.baidu.com/s/1x", files, False, set())
        self.assertEqual("baidu_pan.all_files_too_large", ctx.exception.code)

    def test_empty_share(self):
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp.summarize_share("https://pan.baidu.com/s/1x", [self.file("/a.mp3")], False, set())
        self.assertEqual("baidu_pan.empty", ctx.exception.code)

    def test_too_many_files(self):
        files = [self.file("/%d.epub" % i) for i in range(2001)]
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp.summarize_share("https://pan.baidu.com/s/1x", files, False, set())
        self.assertEqual("baidu_pan.too_many_files", ctx.exception.code)

    def test_too_large_total(self):
        files = [self.file("/%d.epub" % i, 19 * MB) for i in range(6)]
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp.summarize_share("https://pan.baidu.com/s/1x", files, False, set())
        self.assertEqual("baidu_pan.too_large", ctx.exception.code)


class TestErrnoMapping(unittest.TestCase):

    def test_known_errnos(self):
        cases = {
            -9: "baidu_pan.password_wrong",
            -7: "baidu_pan.share_not_found",
            -8: "baidu_pan.share_expired",
            -19: "baidu_pan.risk_control",
            -32: "baidu_pan.cloud_no_space",
            130: "baidu_pan.too_many_files",
            105: "baidu_pan.share_not_found",
            31041: "baidu_pan.login_failed",
        }
        for errno, code in cases.items():
            with self.assertRaises(bp.BaiduPanError) as ctx:
                bp._raise_errno({"errno": errno}, "baidu_pan.download_failed")
            self.assertEqual(code, ctx.exception.code)

    def test_unknown_errno_uses_default(self):
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp._raise_errno({"error_code": 999999}, "baidu_pan.download_failed")
        self.assertEqual("baidu_pan.download_failed", ctx.exception.code)

    def test_zero_errno_passes(self):
        self.assertEqual({"errno": 0}, bp._raise_errno({"errno": 0}, "baidu_pan.download_failed"))


class TestServiceCheck(unittest.TestCase):
    def setUp(self):
        self.service = bp.BaiduPanImportService()
        self._old_scoped = bp.AsyncService().scoped_session
        bp.AsyncService().scoped_session = lambda: FakeSession()
        bp.clear_share_sessions()

    def tearDown(self):
        bp.AsyncService().scoped_session = self._old_scoped

    def run_check(self, client, pwd="", recursive=True, cookie="BDUSS=a; STOKEN=b"):
        with mock.patch.object(bp, "BaiduPanClient", return_value=client), \
                mock.patch.object(bp, "existing_remote_paths", return_value=set()), \
                mock.patch.dict(bp.CONF, {"BAIDU_PAN_COOKIE": cookie}):
            return self.service.check("share", "baidu", "", "https://pan.baidu.com/s/1abc", pwd, recursive)

    def test_password_required_without_pwd(self):
        client = mock.Mock()
        client.shorturl_info.return_value = {"shareid": 1, "uk": 2, "need_password": True}
        with self.assertRaises(bp.BaiduPanError) as ctx:
            self.run_check(client)
        self.assertEqual("baidu_pan.password_required", ctx.exception.code)
        client.verify.assert_not_called()

    def test_password_verified_and_enumeration(self):
        client = mock.Mock()
        client.shorturl_info.return_value = {"shareid": 1, "uk": 2, "need_password": True}
        client.list_share.return_value = [
            {"path": "/书.epub", "server_filename": "书.epub", "isdir": False, "size": 100, "fs_id": 7},
        ]
        plan = self.run_check(client, pwd="abcd")
        client.verify.assert_called_once_with("abc", "abcd")
        self.assertEqual(1, plan["supported_files"])
        self.assertEqual("https://pan.baidu.com/s/1abc", plan["source"])

    def test_check_validates_login_before_share(self):
        client = mock.Mock()
        client.check_login.side_effect = bp.BaiduPanError("baidu_pan.login_failed", "登录信息已失效")
        with self.assertRaises(bp.BaiduPanError) as ctx:
            self.run_check(client)
        self.assertEqual("baidu_pan.login_failed", ctx.exception.code)
        client.shorturl_info.assert_not_called()

    def test_recursive_switch_skips_subdirectories(self):
        client = mock.Mock()
        client.shorturl_info.return_value = {"shareid": 1, "uk": 2}
        client.list_share.return_value = [
            {"path": "/合集", "server_filename": "合集", "isdir": True, "size": 0, "fs_id": 1},
        ]
        with self.assertRaises(bp.BaiduPanError) as ctx:
            self.run_check(client, recursive=False)
        self.assertEqual("baidu_pan.empty", ctx.exception.code)


class FakePanClient(object):
    def __init__(self, files=None):
        self.files = files or []
        self.dirs = []
        self.transfers = []
        self.transfer_targets = {}
        self.removed = []
        self.info_error = None

    def quota(self):
        return {"quota": 10 ** 12, "used": 0}

    def check_login(self):
        return {"quota": 10 ** 12, "used": 0}

    def shorturl_info(self, shorturl):
        if self.info_error:
            raise self.info_error
        return {"shareid": 47137248733, "uk": 1100040570754}

    def verify(self, surl, pwd):
        return "randsk"

    def list_share(self, shareid, uk, dir_path="/", page=1, num=100):
        return list(self.files) if page == 1 else []

    def make_dir(self, path):
        self.dirs.append(path)

    def transfer(self, shareid, from_uk, fs_ids, target_dir):
        self.transfers.append((list(fs_ids), target_dir))
        for fs_id in fs_ids:
            self.transfer_targets[int(fs_id)] = target_dir

    def remove(self, cloud_path):
        self.removed.append(cloud_path)
        return True

    def by_id(self, fs_id):
        for item in self.files:
            if int(item.get("fs_id") or 0) == int(fs_id):
                return item
        return None


class FakeOpenClient(object):
    def __init__(self, cookie_client=None, root_files=None, authorized=True):
        self.cookie_client = cookie_client
        self.root_files = root_files or []
        self.downloads = []
        self.created_dirs = []
        self.download_hook = None
        self._authorized = authorized

    def authorized(self):
        return self._authorized

    def ensure_app_dir(self):
        return "/apps/MyBooks"

    def create_dir(self, path):
        self.created_dirs.append(path)
        return True

    def refresh(self):
        return "token"

    def list_dir(self, path, page=1, num=100):
        if self.cookie_client and path.startswith("/apps/MyBooks/MyBooks-Import"):
            items = []
            for fs_id, target in self.cookie_client.transfer_targets.items():
                if target == path or target.startswith(path + "/"):
                    item = self.cookie_client.by_id(fs_id)
                    if not item:
                        continue
                    items.append({
                        "path": target + "/" + item["server_filename"],
                        "server_filename": item["server_filename"],
                        "isdir": False,
                        "size": item["size"],
                        "fs_id": fs_id,
                        "md5": item.get("md5") or "",
                    })
            return items, 0
        return list(self.root_files), 0

    def file_metas(self, fs_ids):
        return {int(fs): "https://d.pcs.baidu.com/file/%s" % fs for fs in fs_ids}

    def download(self, dlink, local_path, progress_cb=None, cancel_cb=None, size=0):
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, "wb") as fh:
            fh.write(b"x" * 16)
        self.downloads.append((dlink, local_path))
        if progress_cb:
            progress_cb(16)
        if self.download_hook:
            self.download_hook(self)
        return 16


class TestServiceFlow(unittest.TestCase):

    def setUp(self):
        import tempfile
        import threading
        from sqlalchemy import create_engine
        from sqlalchemy.orm import scoped_session, sessionmaker
        from sqlalchemy.pool import StaticPool
        from webserver import models
        from webserver.models import ScanFile

        self.ScanFile = ScanFile
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        self.scoped = scoped_session(sessionmaker(bind=engine, autoflush=True, autocommit=False))
        models.bind_session(self.scoped)
        models.Base.metadata.create_all(engine)
        self.tmpdir = tempfile.mkdtemp(prefix="baidu_pan_test_")

        base = bp.AsyncService()
        self._base_state = (base.db, base.session, base.scoped_session)
        base.db = mock.MagicMock()
        base.session = self.scoped()
        base.scoped_session = self.scoped

        self.service = bp.BaiduPanImportService()
        self.service.session = self.scoped()
        self.service.scoped_session = self.scoped
        self.service._task_dir = lambda task_id: os.path.join(self.tmpdir, str(task_id))

        self.fake_scan = mock.MagicMock()
        self.fake_scan.is_importing.return_value = False
        self.fake_scan.is_bulk_deleting.return_value = False
        self.fake_scan.importing_id.return_value = 0
        self.fake_scan.task_claim_lock = threading.Lock()
        self.imported_paths = []

        def fake_do_import(paths, user_id, options):
            for path in paths:
                row = ScanFile(path=os.path.abspath(path), hash_value="hash-" + os.path.basename(path), import_id=options.import_id)
                row.status = ScanFile.READY
                row.import_type = 0
                row.save()
            self.imported_paths = list(paths)

        self.fake_scan.return_value.do_import.side_effect = fake_do_import
        self.fake_bg = mock.MagicMock()
        self.fake_bg.update_task.return_value.id = 1

        self.client = FakePanClient([
            {"path": "/书.epub", "server_filename": "书.epub", "isdir": False,
             "size": 16, "fs_id": 7, "md5": "md5-1"},
        ])
        self.open_client = FakeOpenClient(self.client)
        self.patches = [
            mock.patch.object(bp, "BaiduPanClient", lambda cookie: self.client),
            mock.patch.object(bp, "BaiduPanOpenClient", lambda provider=None: self.open_client),
            mock.patch.object(bp, "ScanService", self.fake_scan),
            mock.patch.object(bp, "BackgroundService", lambda: self.fake_bg),
            mock.patch.object(bp.AsyncService, "async_mode", lambda self: False),
            mock.patch.dict(bp.CONF, {
                "ENABLE_BAIDU_PAN_IMPORT": True,
                "ENABLE_BAIDU_PAN_AUTO_TRANSFER": True,
                "NETDISK_PROVIDER": "baidu",
                "BAIDU_PAN_COOKIE": "BDUSS=a; STOKEN=b",
                "BAIDU_PAN_MAX_TOTAL_MB": 20480,
                "BAIDU_PAN_MAX_FILE_MB": 20,
                "BAIDU_PAN_MAX_FILES": 2000,
                "BAIDU_PAN_APP_DIR": "/apps/MyBooks",
                "BAIDU_PAN_TRANSFER_ROOT": "/apps/MyBooks/MyBooks-Import",
                "upload_path": self.tmpdir,
            }),
        ]
        for patcher in self.patches:
            patcher.start()
        bp.BaiduPanImportService.static_is_running = False
        bp.BaiduPanImportService.static_cancel = False
        bp.clear_share_sessions()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        base = bp.AsyncService()
        base.db, base.session, base.scoped_session = self._base_state
        self.scoped.remove()
        bp.BaiduPanImportService.static_is_running = False
        bp.BaiduPanImportService.static_cancel = False
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def run_import(self):
        self.service.do_import(1, "share", "baidu", "", "https://pan.baidu.com/s/1abc?pwd=abcd", "abcd", True)
        return bp.BaiduPanImportService.get_status()

    def test_import_flow_writes_rows_and_cleans_up(self):
        status = self.run_import()
        self.assertEqual("completed", status["stage"])
        self.assertEqual(1, status["total_files"])
        self.assertEqual(1, status["downloaded_files"])

        task_dir = [d for d in self.open_client.created_dirs if "MyBooks-Import" in d]
        self.assertTrue(task_dir, self.open_client.created_dirs)
        cloud_root = task_dir[-1]
        self.assertEqual([([7], cloud_root)], self.client.transfers)
        self.assertTrue(self.open_client.downloads)
        self.assertEqual([cloud_root], self.client.removed)

        row = self.scoped.query(self.ScanFile).first()
        self.assertEqual(3, row.import_type)
        self.assertEqual("https://pan.baidu.com/s/1abc", row.path)
        self.assertEqual("书.epub", row.name)
        info = row.data["netdisk"]
        self.assertEqual("share", info["source_type"])
        self.assertEqual("https://pan.baidu.com/s/1abc", info["share_url"])
        self.assertEqual("/书.epub", info["remote_path"])
        self.assertEqual(7, info["remote_fs_id"])
        self.assertEqual("md5-1", info["remote_md5"])
        self.assertEqual("oauth", info["download_mode"])
        self.assertEqual(cloud_root, info["transfer_dir"])
        self.assertTrue(self.imported_paths)
        self.assertFalse(bp.BaiduPanImportService.is_running())
        self.fake_scan.return_value.do_import.assert_called_once()

    def test_share_error_marks_failed(self):
        self.client.info_error = bp.BaiduPanError("baidu_pan.share_not_found", "分享不存在")
        status = self.run_import()
        self.assertEqual("failed", status["stage"])
        self.assertEqual("baidu_pan.share_not_found", status["error_code"])
        self.assertFalse(bp.BaiduPanImportService.is_running())
        self.fake_scan.return_value.do_import.assert_not_called()

    def test_cancel_during_download(self):
        def cancel(client):
            bp.BaiduPanImportService.static_cancel = True
        self.open_client.download_hook = cancel
        status = self.run_import()
        self.assertEqual("cancelled", status["stage"])
        self.fake_scan.return_value.do_import.assert_not_called()
        self.assertTrue(self.client.removed)

    def test_oversized_file_is_skipped(self):
        self.client.files = [
            {"path": "/big.pdf", "server_filename": "big.pdf", "isdir": False,
             "size": 21 * MB, "fs_id": 8, "md5": ""},
        ]
        status = self.run_import()
        self.assertEqual("failed", status["stage"])
        self.assertEqual("baidu_pan.all_files_too_large", status["error_code"])
        self.assertEqual([], self.client.transfers)

    def test_netdisk_flow_does_not_delete_cloud_files(self):
        self.open_client.root_files = [
            {"path": "/apps/MyBooks/三体.epub", "server_filename": "三体.epub", "isdir": False,
             "size": 16, "fs_id": 21, "md5": "md5-2"},
        ]
        self.service.do_import(1, "netdisk", "baidu", "/apps/MyBooks", "", "", True)
        status = bp.BaiduPanImportService.get_status()
        self.assertEqual("completed", status["stage"])
        self.assertEqual([], self.client.removed)
        row = self.scoped.query(self.ScanFile).first()
        self.assertEqual("/apps/MyBooks", row.path)
        info = row.data["netdisk"]
        self.assertEqual("netdisk", info["source_type"])
        self.assertEqual("/apps/MyBooks/三体.epub", info["remote_path"])
        self.assertNotIn("transfer_dir", info)

    def test_auto_transfer_disabled(self):
        with mock.patch.dict(bp.CONF, {"ENABLE_BAIDU_PAN_AUTO_TRANSFER": False}):
            status = self.run_import()
        self.assertEqual("failed", status["stage"])
        self.assertEqual("baidu_pan.auto_transfer_disabled", status["error_code"])

    def test_oauth_missing(self):
        self.open_client._authorized = False
        status = self.run_import()
        self.assertEqual("failed", status["stage"])
        self.assertEqual("baidu_pan.oauth_missing", status["error_code"])

    def test_selected_files_only(self):
        self.service.do_import(1, "netdisk", "baidu", "", "", "", True, [
            {"path": "/apps/MyBooks/书.epub", "name": "书.epub", "fs_id": 7, "size": 16},
        ])
        status = bp.BaiduPanImportService.get_status()
        self.assertEqual("completed", status["stage"])
        self.assertEqual(1, status["total_files"])
        self.assertEqual(1, len(self.imported_paths))

    def test_selected_file_resolves_missing_fs_id(self):
        self.open_client.root_files = [{
            "path": "/apps/MyBooks/书.epub", "server_filename": "书.epub",
            "isdir": False, "size": 16, "fs_id": 7, "md5": "md5-1",
        }]
        self.service.do_import(1, "netdisk", "baidu", "", "", "", True, [
            {"path": "/apps/MyBooks/书.epub", "name": "书.epub", "size": 16},
        ])
        status = bp.BaiduPanImportService.get_status()
        self.assertEqual("completed", status["stage"])
        self.assertEqual(1, len(self.imported_paths))

    def test_share_selected_files_only(self):
        self.client.files = [
            {"path": "/合集/一.epub", "server_filename": "一.epub", "isdir": False,
             "size": 16, "fs_id": 31, "md5": "m1"},
            {"path": "/合集/二.epub", "server_filename": "二.epub", "isdir": False,
             "size": 16, "fs_id": 32, "md5": "m2"},
        ]
        self.service.do_import(1, "share", "baidu", "", "https://pan.baidu.com/s/1abc?pwd=abcd", "abcd", True, [
            {"path": "/合集/一.epub", "name": "一.epub", "fs_id": 31, "size": 16, "isdir": False},
        ])
        status = bp.BaiduPanImportService.get_status()
        self.assertEqual("completed", status["stage"])
        self.assertEqual(1, status["total_files"])
        self.assertEqual([[31]], [ids for ids, _ in self.client.transfers])
        self.assertEqual(1, len(self.imported_paths))

    def test_share_selected_dir_recursive_switch(self):
        self.client.files = [
            {"path": "/合集/一.epub", "server_filename": "一.epub", "isdir": False,
             "size": 16, "fs_id": 31, "md5": "m1"},
            {"path": "/合集/子", "server_filename": "子", "isdir": True, "size": 0, "fs_id": 33},
        ]
        listing = {
            "/": [{"path": "/合集", "server_filename": "合集", "isdir": True, "size": 0, "fs_id": 30}],
            "/合集": list(self.client.files),
            "/合集/子": [{"path": "/合集/子/二.epub", "server_filename": "二.epub",
                          "isdir": False, "size": 16, "fs_id": 32, "md5": "m2"}],
        }
        self.client.list_share = lambda shareid, uk, dir_path="/", page=1: listing.get(dir_path, [])

        def run(recursive):
            self.client.transfers = []
            self.client.transfer_targets.clear()
            self.scoped.query(self.ScanFile).delete()
            self.scoped.commit()
            self.imported_paths = []
            self.service.do_import(1, "share", "baidu", "", "https://pan.baidu.com/s/1abc?pwd=abcd",
                                   "abcd", recursive, [
                                       {"path": "/合集", "name": "合集", "isdir": True},
                                   ])
            return sorted(ids[0] for ids, _ in self.client.transfers)

        self.assertEqual([31], run(False))
        self.assertEqual([31, 32], run(True))

    def test_existing_paths_dedupes_by_netdisk_data(self):
        row = self.ScanFile(path="https://pan.baidu.com/s/1abc", hash_value="h-1", import_id=99)
        row.status = self.ScanFile.IMPORTED
        row.import_type = 3
        row.data = {"netdisk": {"source_type": "share", "share_url": "https://pan.baidu.com/s/1abc",
                                "remote_path": "/书.epub"}}
        row.save()
        found = bp.existing_remote_paths(self.service.session, "share", "https://pan.baidu.com/s/1abc")
        self.assertEqual({"/书.epub"}, found)
        self.assertEqual(set(), bp.existing_remote_paths(self.service.session, "share", "https://pan.baidu.com/s/other"))


class TestAppDir(unittest.TestCase):

    def test_normalize_rejects_outside_and_traversal(self):
        with mock.patch.dict(bp.CONF, {"BAIDU_PAN_APP_DIR": "/apps/MyBooks"}):
            self.assertEqual("/apps/MyBooks/电子书", bp.normalize_app_dir("/apps/MyBooks/电子书/"))
            self.assertEqual("/apps/MyBooks", bp.normalize_app_dir(""))
            for raw in ("/apps/Other", "/apps/MyBooks/../Other", "/apps/MyBooks/%2e%2e/x", "/apps/MyBooks\\x"):
                with self.assertRaises(bp.NetdiskError) as ctx:
                    bp.normalize_app_dir(raw)
                self.assertEqual("baidu_pan.invalid_dir", ctx.exception.code)

    def test_prefix_follows_config(self):
        with mock.patch.dict(bp.CONF, {"BAIDU_PAN_APP_DIR": "/apps/Custom"}):
            self.assertEqual("/apps/Custom/a", bp.normalize_app_dir("/apps/Custom/a"))
            with self.assertRaises(bp.NetdiskError):
                bp.normalize_app_dir("/apps/MyBooks/a")


class TestRelayMapping(unittest.TestCase):

    def post(self, status_code, body):
        resp = mock.Mock()
        resp.status_code = status_code
        resp.json.return_value = body
        with mock.patch.object(bp_open.requests, "post", return_value=resp), \
                mock.patch.dict(bp_open.CONF, {"NETDISK_RELAY_BASE": "https://relay.example.com"}):
            return bp_open.relay_post("/nsauth/token", {})

    def test_error_mapping(self):
        cases = {
            "bind_code_invalid": "baidu_pan.bind_code_invalid",
            "refresh_invalid": "baidu_pan.oauth_expired",
            "rate_limited": "baidu_pan.relay_busy",
            "provider_unsupported": "netdisk.provider_unsupported",
            "baidu_unreachable": "baidu_pan.relay_unreachable",
            "instance_invalid": "baidu_pan.instance_invalid",
            "token_invalid": "bookbarn.token_invalid",
            "params_invalid": "baidu_pan.relay_error",
            "state_failed": "baidu_pan.relay_error",
        }
        for relay_err, nas_err in cases.items():
            with self.assertRaises(bp.NetdiskError) as ctx:
                self.post(400, {"err": relay_err, "msg": "x"})
            self.assertEqual(nas_err, ctx.exception.code)

    def test_success_and_rate_limit_status(self):
        self.assertEqual({"access_token": "t"}, self.post(200, {"err": "ok", "data": {"access_token": "t"}}))
        with self.assertRaises(bp.NetdiskError) as ctx:
            self.post(429, {"err": "rate_limited"})
        self.assertEqual("baidu_pan.relay_busy", ctx.exception.code)

    def test_requires_https(self):
        with mock.patch.dict(bp_open.CONF, {"NETDISK_RELAY_BASE": "http://relay.example.com"}):
            with self.assertRaises(bp.NetdiskError) as ctx:
                bp_open.relay_base()
            self.assertEqual("baidu_pan.relay_unreachable", ctx.exception.code)


class TestProvider(unittest.TestCase):

    def test_provider_whitelist(self):
        with mock.patch.dict(bp.CONF, {"NETDISK_PROVIDER": "baidu"}):
            self.assertEqual("baidu", bp.resolve_provider(None))
            with self.assertRaises(bp.NetdiskError) as ctx:
                bp.resolve_provider("aliyun")
            self.assertEqual("netdisk.provider_unsupported", ctx.exception.code)


class TestAdminSettingsClamp(unittest.TestCase):

    def post(self, payload):
        from tests.test_admin_settings import FakeHandler
        from webserver.handlers import admin as admin_module
        captured = {}
        handler = FakeHandler(payload)

        def fake_save(self, args):
            captured.update(args)
            return {"err": "ok", "rsp": dict(args)}

        with mock.patch.object(admin_module.SettingsSaver, "save_extra_settings", fake_save):
            import asyncio
            asyncio.run(admin_module.AdminSettings.post(handler))
        return handler.written, captured

    def test_limits_clamped(self):
        rsp, saved = self.post({
            "BAIDU_PAN_MAX_TOTAL_MB": 1,
            "BAIDU_PAN_MAX_FILE_MB": 0,
            "BAIDU_PAN_MAX_FILES": 999999,
        })
        self.assertEqual("ok", rsp["err"])
        self.assertEqual(100, saved["BAIDU_PAN_MAX_TOTAL_MB"])
        self.assertEqual(1, saved["BAIDU_PAN_MAX_FILE_MB"])
        self.assertEqual(10000, saved["BAIDU_PAN_MAX_FILES"])

    def test_cookie_trimmed_and_flag_bool(self):
        rsp, saved = self.post({
            "ENABLE_BAIDU_PAN_IMPORT": "true",
            "BAIDU_PAN_COOKIE": "  BDUSS=a; STOKEN=b  ",
        })
        self.assertEqual("ok", rsp["err"])
        self.assertTrue(saved["ENABLE_BAIDU_PAN_IMPORT"])
        self.assertEqual("BDUSS=a; STOKEN=b", saved["BAIDU_PAN_COOKIE"])

    def test_auto_transfer_bool_and_provider_whitelist(self):
        rsp, saved = self.post({
            "ENABLE_BAIDU_PAN_AUTO_TRANSFER": "true",
            "NETDISK_PROVIDER": "aliyun",
            "NETDISK_RELAY_BASE": "http://relay.example.com/",
        })
        self.assertEqual("ok", rsp["err"])
        self.assertTrue(saved["ENABLE_BAIDU_PAN_AUTO_TRANSFER"])
        self.assertEqual("baidu", saved["NETDISK_PROVIDER"])
        self.assertTrue(saved["NETDISK_RELAY_BASE"].startswith("https://"))

    def test_relay_base_https_trimmed(self):
        rsp, saved = self.post({"NETDISK_RELAY_BASE": " https://relay.example.com/ "})
        self.assertEqual("ok", rsp["err"])
        self.assertEqual("https://relay.example.com", saved["NETDISK_RELAY_BASE"])


class TestCredentialGuard(unittest.TestCase):

    def test_clear_credentials_fails_loudly(self):
        with mock.patch.object(bp_open, "persist_credentials", return_value=False):
            with self.assertRaises(bp_open.NetdiskError) as ctx:
                bp_open.clear_credentials()
        self.assertEqual("baidu_pan.credentials_persist_failed", ctx.exception.code)

    def test_settings_response_excludes_tokens(self):
        from webserver.base import setting_saver
        with mock.patch.dict(setting_saver.CONF, {
            "BAIDU_PAN_REFRESH_TOKEN": "r",
            "BAIDU_PAN_ACCESS_TOKEN": "a",
        }, clear=False):
            public = setting_saver.public_settings()
        self.assertNotIn("BAIDU_PAN_REFRESH_TOKEN", public)
        self.assertNotIn("BAIDU_PAN_ACCESS_TOKEN", public)

    def test_expires_at_is_absolute(self):
        with mock.patch.object(bp_open.time, "time", return_value=1000000):
            self.assertEqual(1003600, bp_open._expires_at(3600))
        self.assertEqual(0, bp_open._expires_at(0))

    def test_status_returns_local_expires_text(self):
        from webserver.services import baidu_pan_open
        with mock.patch.dict(baidu_pan_open.CONF, {
            "BAIDU_PAN_ACCESS_TOKEN": "t",
            "BAIDU_PAN_ACCESS_TOKEN_EXPIRES_AT": 1790000000,
        }, clear=False):
            state = baidu_pan_open.token_state()
        self.assertTrue(state["token_expires_text"].startswith("20"))
        self.assertEqual(19, len(state["token_expires_text"]))

    def test_mode_requires_explicit_value(self):
        from webserver.handlers import baidu_pan as handler_module
        self.assertIsNone(handler_module._mode_of(None))
        self.assertIsNone(handler_module._mode_of({}))
        self.assertEqual("netdisk", handler_module._mode_of({"mode": "netdisk"}))
        self.assertEqual("share", handler_module._mode_of({"mode": "share"}))


class TestSpacePrecheck(unittest.TestCase):
    setUp = TestServiceFlow.setUp
    tearDown = TestServiceFlow.tearDown
    run_import = TestServiceFlow.run_import

    def test_local_no_space(self):
        with mock.patch.object(bp.shutil, "disk_usage", return_value=mock.Mock(free=0)):
            status = self.run_import()
        self.assertEqual("failed", status["stage"])
        self.assertIn("磁盘", status["message"])

    def test_transfer_visible_timeout(self):
        self.open_client.list_dir = lambda path, page=1, num=100: ([], 0)
        with mock.patch.object(bp, "TRANSFER_VISIBLE_TIMEOUT", 0):
            status = self.run_import()
        self.assertEqual("failed", status["stage"])


class TestShareSessionCache(unittest.TestCase):

    def setUp(self):
        bp.clear_share_sessions()
        self.client = mock.Mock()
        self.client.shorturl_info.return_value = {"shareid": 5, "uk": 6, "need_password": True}
        self.client.verify.return_value = "randsk-1"
        self.url = "https://pan.baidu.com/s/1abc"

    def tearDown(self):
        bp.clear_share_sessions()

    def test_cache_hit_skips_network_and_restores_randsk(self):
        first = bp.resolve_share_session(self.client, self.url, "abcd", check_login=True)
        second = bp.resolve_share_session(self.client, self.url, "abcd", check_login=True)
        self.assertEqual(first, second)
        self.assertEqual(
            ("https://pan.baidu.com/s/1abc", {"shareid": 5, "uk": 6}),
            second,
        )
        self.client.shorturl_info.assert_called_once_with("1abc")
        self.client.verify.assert_called_once_with("abc", "abcd")
        self.client.check_login.assert_called_once()
        self.assertEqual("randsk-1", self.client.randsk)

    def test_cache_expires_after_ttl(self):
        with mock.patch.object(bp.time, "time", return_value=1000):
            bp.resolve_share_session(self.client, self.url, "abcd")
        with mock.patch.object(bp.time, "time", return_value=1000 + bp.SHARE_SESSION_TTL):
            bp.resolve_share_session(self.client, self.url, "abcd")
        self.assertEqual(2, self.client.shorturl_info.call_count)

    def test_different_password_uses_new_session(self):
        self.client.shorturl_info.side_effect = [
            {"shareid": 5, "uk": 6, "need_password": True},
            {"shareid": 5, "uk": 6, "need_password": True},
        ]
        bp.resolve_share_session(self.client, self.url, "abcd")
        bp.resolve_share_session(self.client, self.url, "efgh")
        self.assertEqual(2, self.client.verify.call_count)
        self.assertEqual(2, self.client.shorturl_info.call_count)


class TestShareSelection(unittest.TestCase):

    LISTING = {
        "/": [
            {"path": "/合集", "server_filename": "合集", "isdir": True, "size": 0, "fs_id": 10},
            {"path": "/单本.epub", "server_filename": "单本.epub", "isdir": False, "size": 5, "fs_id": 11},
            {"path": "/封面.jpg", "server_filename": "封面.jpg", "isdir": False, "size": 1, "fs_id": 12},
        ],
        "/合集": [
            {"path": "/合集/一.epub", "server_filename": "一.epub", "isdir": False, "size": 6, "fs_id": 13},
            {"path": "/合集/子", "server_filename": "子", "isdir": True, "size": 0, "fs_id": 14},
        ],
        "/合集/子": [
            {"path": "/合集/子/二.epub", "server_filename": "二.epub", "isdir": False, "size": 7, "fs_id": 15},
        ],
    }

    def make_client(self):
        client = mock.Mock()
        client.list_share.side_effect = lambda shareid, uk, dir_path="/", page=1: list(
            self.LISTING.get(dir_path, [])
        )
        return client

    def paths(self, files, recursive):
        picked, truncated = bp.selected_share_files(self.make_client(), 1, 2, files, recursive)
        self.assertFalse(truncated)
        return [item["path"] for item in picked]

    def test_dir_selection_follows_recursive_switch(self):
        selected = [{"path": "/合集", "name": "合集", "isdir": True}]
        self.assertEqual(["/合集/一.epub", "/合集/子/二.epub"], self.paths(selected, True))
        self.assertEqual(["/合集/一.epub"], self.paths(selected, False))

    def test_mixed_selection_is_deduped(self):
        selected = [
            {"path": "/合集", "name": "合集", "isdir": True},
            {"path": "/合集/一.epub", "name": "一.epub", "isdir": False},
            {"path": "/合集/..", "name": "..", "isdir": False},
            {"path": "相对路径.epub", "name": "相对路径.epub", "isdir": False},
        ]
        self.assertEqual(["/合集/一.epub", "/合集/子/二.epub"], self.paths(selected, True))

    def test_selected_file_metadata_comes_from_server(self):
        picked, _ = bp.selected_share_files(
            self.make_client(), 1, 2,
            [{"path": "/单本.epub", "name": "单本.epub", "fs_id": 0, "size": 0, "isdir": False}],
            True,
        )
        self.assertEqual(1, len(picked))
        self.assertEqual(11, picked[0]["fs_id"])
        self.assertEqual(5, picked[0]["size"])
        self.assertEqual(0, len(bp.selected_share_files(
            self.make_client(), 1, 2,
            [{"path": "/封面.jpg", "name": "封面.jpg", "isdir": False}], True,
        )[0]))


class TestBrowseShare(unittest.TestCase):

    def setUp(self):
        bp.clear_share_sessions()

    def tearDown(self):
        bp.clear_share_sessions()

    def make_client(self, listing=None):
        client = mock.Mock()
        listing = listing or {
            "/": [
                {"path": "/合集", "server_filename": "合集", "isdir": True, "size": 0, "fs_id": 1},
                {"path": "/书.epub", "server_filename": "书.epub", "isdir": False, "size": 9, "fs_id": 2},
                {"path": "/封面.jpg", "server_filename": "封面.jpg", "isdir": False, "size": 1, "fs_id": 3},
            ],
        }
        client.list_share.side_effect = (
            lambda shareid, uk, dir_path="/", page=1, num=100: list(listing.get(dir_path, []))
        )
        return client

    def browse(self, client, dir_path="/", page=1, num=100):
        with mock.patch.object(bp, "BaiduPanClient", lambda cookie: client), \
                mock.patch.object(
                    bp, "resolve_share_session",
                    return_value=("https://pan.baidu.com/s/1abc", {"shareid": 1, "uk": 2}),
                ), \
                mock.patch.dict(bp.CONF, {"BAIDU_PAN_COOKIE": "BDUSS=a; STOKEN=b"}):
            return bp.browse_share("https://pan.baidu.com/s/1abc", "", dir_path, page, num)

    def test_filters_dirs_and_only_ebooks(self):
        result = self.browse(self.make_client())
        self.assertEqual([{"name": "合集", "path": "/合集"}], result["dirs"])
        self.assertEqual(["/书.epub"], [f["path"] for f in result["ebooks"]])
        self.assertEqual([{"name": "/", "path": "/"}], result["breadcrumb"])
        self.assertEqual("/", result["dir"])
        self.assertFalse(result["has_more"])

    def test_breadcrumb_and_has_more(self):
        client = self.make_client({
            "/": [{"path": "/合集", "server_filename": "合集", "isdir": True, "size": 0, "fs_id": 1}],
            "/合集/子": [
                {"path": "/合集/子/%d.epub" % i, "server_filename": "%d.epub" % i,
                 "isdir": False, "size": 1, "fs_id": i}
                for i in range(2)
            ],
        })
        result = self.browse(client, "/合集/子/", num=2)
        self.assertEqual(["/", "/合集", "/合集/子"], [b["path"] for b in result["breadcrumb"]])
        self.assertTrue(result["has_more"])

    def test_virtual_share_root_is_hidden(self):
        client = self.make_client({
            "/": [
                {"path": "/Share/1204", "server_filename": "1204", "isdir": True, "size": 0, "fs_id": 1},
            ],
            "/Share/1204": [
                {"path": "/Share/1204/书.epub", "server_filename": "书.epub",
                 "isdir": False, "size": 9, "fs_id": 2},
            ],
        })
        root = self.browse(client, "/")
        self.assertEqual([{"name": "1204", "path": "/Share/1204"}], root["dirs"])
        detail = self.browse(client, "/Share/1204")
        self.assertEqual([{"name": "/", "path": "/"}, {"name": "1204", "path": "/Share/1204"}],
                         detail["breadcrumb"])
        self.assertEqual(["/Share/1204/书.epub"], [f["path"] for f in detail["ebooks"]])
        fallback = self.browse(client, "/Share")
        self.assertEqual("/", fallback["dir"])
        self.assertEqual([{"name": "1204", "path": "/Share/1204"}], fallback["dirs"])

    def test_normalize_share_dir(self):
        self.assertEqual("/", bp.normalize_share_dir(""))
        self.assertEqual("/合集/子", bp.normalize_share_dir("合集/子/"))
        with self.assertRaises(bp.BaiduPanError) as ctx:
            bp.normalize_share_dir("/合集/../x")
        self.assertEqual("baidu_pan.invalid_dir", ctx.exception.code)


class TestShareArgs(unittest.TestCase):

    def args(self, payload):
        from webserver.handlers import baidu_pan as handler_module
        return handler_module._share_args(payload)

    def test_files_accept_directories(self):
        args = self.args({
            "url": "https://pan.baidu.com/s/1abc",
            "pwd": "abcd",
            "recursive": "false",
            "files": [
                {"path": "/合集", "name": "合集", "isdir": True},
                {"path": "/合集/书.epub", "name": "书.epub", "fs_id": 7, "size": 9},
            ],
        })
        self.assertEqual(4, len(args))
        self.assertFalse(args[2])
        self.assertTrue(args[3][0]["isdir"])
        self.assertFalse(args[3][1]["isdir"])
        self.assertEqual(7, args[3][1]["fs_id"])

    def test_rejects_unsafe_paths(self):
        for path in ("合集/书.epub", "/合集/../书.epub", "/"):
            self.assertIsNone(self.args({
                "url": "https://pan.baidu.com/s/1abc",
                "files": [{"path": path, "name": "x"}],
            }), path)

    def test_rejects_bad_payload(self):
        self.assertIsNone(self.args({"url": "https://pan.baidu.com/s/1abc", "files": "x"}))
        self.assertIsNone(self.args({
            "url": "https://pan.baidu.com/s/1abc",
            "files": [{"path": "/a.epub", "name": "a.epub", "fs_id": "abc"}],
        }))

    def test_empty_selection_means_whole_share(self):
        args = self.args({"url": "https://pan.baidu.com/s/1abc", "pwd": "abcd"})
        self.assertEqual([], args[3])
        self.assertTrue(args[2])


class TestEnsureCloudDirs(unittest.TestCase):

    def test_creates_segments_under_app_dir(self):
        client = mock.Mock()
        with mock.patch.dict(bp.CONF, {"BAIDU_PAN_APP_DIR": "/apps/MyBooks"}):
            bp.ensure_cloud_dirs(client, "/apps/MyBooks/MyBooks-Import/7")
        self.assertEqual(
            [mock.call("/apps/MyBooks/MyBooks-Import"), mock.call("/apps/MyBooks/MyBooks-Import/7")],
            client.create_dir.call_args_list,
        )

    def test_rejects_path_outside_app_dir(self):
        client = mock.Mock()
        with mock.patch.dict(bp.CONF, {"BAIDU_PAN_APP_DIR": "/apps/MyBooks"}):
            with self.assertRaises(bp.BaiduPanError) as ctx:
                bp.ensure_cloud_dirs(client, "/other/7")
        self.assertEqual("baidu_pan.invalid_dir", ctx.exception.code)
        client.create_dir.assert_not_called()


class TestOpenClientCreateDir(unittest.TestCase):

    def make_client(self):
        with mock.patch.dict(bp_open.CONF, {"NETDISK_PROVIDER": "baidu"}):
            return bp_open.BaiduPanOpenClient("baidu")

    def test_existing_dir_is_tolerated(self):
        client = self.make_client()
        with mock.patch.object(client, "ensure_token", return_value="t"), \
                mock.patch.object(
                    client, "_json", side_effect=bp.NetdiskError("baidu_pan.dir_exists", "exists"),
                ):
            self.assertFalse(client.create_dir("/apps/MyBooks/MyBooks-Import"))

    def test_other_errors_raise(self):
        client = self.make_client()
        with mock.patch.object(client, "ensure_token", return_value="t"), \
                mock.patch.object(
                    client, "_json", side_effect=bp.NetdiskError("baidu_pan.login_failed", "denied"),
                ):
            with self.assertRaises(bp.NetdiskError) as ctx:
                client.create_dir("/apps/MyBooks/x")
        self.assertEqual("baidu_pan.login_failed", ctx.exception.code)

    def test_errno_minus_eight_maps_to_exists(self):
        self.assertEqual("baidu_pan.dir_exists", bp_open._ERRNO_CODES[-8])


class TestBookbarnGuard(unittest.TestCase):

    def test_disabled(self):
        with mock.patch.dict(bp_open.CONF, {"ENABLE_BOOKBARN": False, "BOOKBARN_TOKEN": "tok"}):
            self.assertFalse(bp_open.bookbarn_ready())

    def test_token_missing(self):
        with mock.patch.dict(bp_open.CONF, {"ENABLE_BOOKBARN": True, "BOOKBARN_TOKEN": "   "}):
            self.assertFalse(bp_open.bookbarn_ready())

    def test_ready(self):
        with mock.patch.dict(bp_open.CONF, {"ENABLE_BOOKBARN": True, "BOOKBARN_TOKEN": "tok"}):
            self.assertTrue(bp_open.bookbarn_ready())

    def test_authorize_url_carries_token(self):
        with mock.patch.dict(bp_open.CONF, {
            "BAIDU_PAN_INSTANCE_ID": "inst-12345678",
            "BOOKBARN_TOKEN": "barn-token",
            "NETDISK_RELAY_BASE": "https://relay.example.com",
        }):
            url = bp_open.authorize_url("baidu")
        self.assertIn("token=barn-token", url)
        self.assertIn("instance_id=inst-12345678", url)

    def test_relay_post_carries_token(self):
        resp = mock.Mock(status_code=200)
        resp.json.return_value = {"err": "ok", "data": {}}
        with mock.patch.object(bp_open.requests, "post", return_value=resp) as post, \
                mock.patch.dict(bp_open.CONF, {
                    "NETDISK_RELAY_BASE": "https://relay.example.com",
                    "BOOKBARN_TOKEN": "barn-token",
                }):
            bp_open.relay_post("/nsauth/refresh", {"refresh_token": "r", "instance_id": "inst-12345678"})
        self.assertEqual("barn-token", post.call_args.kwargs["json"]["token"])
        self.assertTrue(post.call_args.kwargs["headers"]["MyBooks-Client"].startswith("MyBooks/"))


class TestImportProgressPayload(unittest.TestCase):

    def _payload(self, task, importing_id=42, is_importing=True):
        from webserver.handlers import baidu_pan as handler_module
        from webserver.services.baidu_pan import BaiduPanImportService
        from webserver.services.scan_service import ScanService

        with mock.patch.object(BaiduPanImportService, "is_running", return_value=True), \
                mock.patch.object(BaiduPanImportService, "get_status", return_value=task), \
                mock.patch.object(ScanService, "is_importing", return_value=is_importing), \
                mock.patch.object(ScanService, "importing_id", return_value=importing_id), \
                mock.patch.object(ScanService, "import_progress",
                                  return_value=({"ready": 2, "imported": 3}, 4, 10)), \
                mock.patch.object(handler_module.baidu_pan_open, "token_state",
                                  return_value={"authorized": False, "account": "",
                                                "token_expires_at": 0}):
            return handler_module._status_payload()

    def test_importing_uses_scan_import_progress(self):
        task = self._payload({"stage": "importing", "import_id": 42, "percent": 0})
        self.assertEqual(task["task"]["import_total"], 10)
        self.assertEqual(task["task"]["import_processed"], 4)
        self.assertEqual(task["task"]["imported_books"], 3)
        self.assertEqual(task["task"]["percent"], 40)

    def test_importing_ignores_progress_from_other_import(self):
        task = self._payload({"stage": "importing", "import_id": 42, "percent": 0},
                             importing_id=7)
        self.assertNotIn("import_processed", task["task"])
        self.assertEqual(task["task"]["percent"], 0)


if __name__ == "__main__":
    unittest.main()
