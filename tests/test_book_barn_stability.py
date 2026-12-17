#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import os
import unittest
from unittest import mock

import requests

from webserver.services import book_barn
from webserver.services.book_barn import BookBarnService


class TestRequestWithRetry(unittest.TestCase):
    def test_retries_connection_error_then_succeeds(self):
        ok = mock.Mock(status_code=200)
        with mock.patch.object(book_barn.requests, "request",
                               side_effect=[requests.exceptions.ConnectionError("rst"), ok]) as request, \
                mock.patch.object(book_barn.time, "sleep") as sleep:
            response = book_barn.request_with_retry("GET", "https://mybooks.top/api/bookbarn/check", timeout=30)

        self.assertIs(response, ok)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(sleep.call_count, 1)

    def test_raises_after_max_attempts(self):
        with mock.patch.object(book_barn.requests, "request",
                               side_effect=requests.exceptions.ConnectionError("rst")) as request, \
                mock.patch.object(book_barn.time, "sleep"):
            with self.assertRaises(requests.exceptions.ConnectionError):
                book_barn.request_with_retry("GET", "https://mybooks.top/api/bookbarn/check", max_attempts=3)

        self.assertEqual(request.call_count, 3)

    def test_client_error_is_not_retried(self):
        not_found = mock.Mock(status_code=404)
        with mock.patch.object(book_barn.requests, "request", return_value=not_found) as request, \
                mock.patch.object(book_barn.time, "sleep") as sleep:
            response = book_barn.request_with_retry("GET", "https://mybooks.top/api/getfile")

        self.assertIs(response, not_found)
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()

    def test_server_error_is_retried(self):
        with mock.patch.object(book_barn.requests, "request",
                               side_effect=[mock.Mock(status_code=500), mock.Mock(status_code=200)]) as request, \
                mock.patch.object(book_barn.time, "sleep"):
            response = book_barn.request_with_retry("GET", "https://mybooks.top/api/bookbarn/pubbooks")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.call_count, 2)


class TestDailyLoop(unittest.TestCase):
    def setUp(self):
        book_barn.AsyncService._instances.pop(BookBarnService, None)
        self.service = BookBarnService()

    def test_loop_survives_iteration_exception(self):
        self.service._daily_check_once = mock.Mock(side_effect=[RuntimeError("boom"), KeyboardInterrupt()])
        with mock.patch.object(book_barn.logging, "exception"), \
                mock.patch.object(book_barn.time, "sleep") as sleep:
            with self.assertRaises(KeyboardInterrupt):
                self.service._run_daily_loop()

        self.assertEqual(self.service._daily_check_once.call_count, 2)
        sleep.assert_called_once_with(book_barn.DAILY_CHECK_RETRY_INTERVAL)

    def test_loop_backs_off_and_resets_after_success(self):
        self.service._daily_check_once = mock.Mock(side_effect=[
            RuntimeError("boom"),
            book_barn.DAILY_CHECK_INTERVAL,
            RuntimeError("boom"),
            KeyboardInterrupt(),
        ])
        with mock.patch.object(book_barn.logging, "exception"), \
                mock.patch.object(book_barn.logging, "warning"), \
                mock.patch.object(book_barn.time, "sleep") as sleep:
            with self.assertRaises(KeyboardInterrupt):
                self.service._run_daily_loop()

        self.assertEqual([c.args[0] for c in sleep.call_args_list], [
            book_barn.DAILY_CHECK_RETRY_INTERVAL,
            book_barn.DAILY_CHECK_INTERVAL,
            book_barn.DAILY_CHECK_RETRY_INTERVAL,
        ])

    def test_loop_rebuilds_session_after_failure(self):
        scoped_session = mock.Mock()
        self.service.scoped_session = scoped_session
        self.service._daily_check_once = mock.Mock(side_effect=[RuntimeError("database is locked"), KeyboardInterrupt()])
        with mock.patch.object(book_barn.logging, "exception"), \
                mock.patch.object(book_barn.logging, "warning"), \
                mock.patch.object(book_barn.time, "sleep"):
            with self.assertRaises(KeyboardInterrupt):
                self.service._run_daily_loop()

        scoped_session.remove.assert_called_once()
        scoped_session.assert_called_once()

    def _prepare_client(self):
        client = mock.Mock()
        client.check_token.return_value = (True, "")
        client.get_book_list.return_value = [{"id": 1}]
        client.set_checking_action.return_value = True
        client.set_checking_done.return_value = True
        client.reset_checking.return_value = True
        self.service.client = client
        self.service.checked_release_time = book_barn.time.time() + 3600
        self.service.admin_uids = [1]
        return client

    def test_reset_checking_when_batch_fails(self):
        client = self._prepare_client()
        self.service.process_daily_books = mock.Mock(side_effect=RuntimeError("database is locked"))
        conf = {
            "ENABLE_BOOKBARN": True,
            "ENABLE_RECEIVING_BOOKS": True,
            "BOOKBARN_TOKEN": "token",
            "BOOKBARN_COLLECTION_HOUR": 0,
        }
        with mock.patch.dict(book_barn.CONF, conf):
            with self.assertRaises(RuntimeError):
                self.service._daily_check_once()

        client.set_checking_action.assert_called_once()
        client.reset_checking.assert_called_once()
        client.set_checking_done.assert_not_called()
        self.assertIsNone(self.service.checked_day)

    def test_marks_done_and_checked_day_on_success(self):
        client = self._prepare_client()
        self.service.process_daily_books = mock.Mock()
        conf = {
            "ENABLE_BOOKBARN": True,
            "ENABLE_RECEIVING_BOOKS": True,
            "BOOKBARN_TOKEN": "token",
            "BOOKBARN_COLLECTION_HOUR": 0,
        }
        with mock.patch.dict(book_barn.CONF, conf):
            delay = self.service._daily_check_once()

        self.assertEqual(delay, book_barn.DAILY_CHECK_INTERVAL)
        client.set_checking_action.assert_called_once()
        client.set_checking_done.assert_called_once()
        client.reset_checking.assert_not_called()
        self.assertIsNotNone(self.service.checked_day)


class TestProcessDailyBooks(unittest.TestCase):
    def setUp(self):
        book_barn.AsyncService._instances.pop(BookBarnService, None)
        self.service = BookBarnService()
        self.service.get_admin_uids = mock.Mock(return_value=[1])
        self.service.client.set_checking_action = mock.Mock(return_value=True)
        self.service._notify = mock.Mock()

    def _books(self):
        return [{"id": 1}, {"id": 2}, {"id": 3}]

    def test_single_book_failure_does_not_stop_batch(self):
        self.service._process_one_book = mock.Mock(side_effect=[RuntimeError("boom"), True, False])
        with mock.patch.object(book_barn.os.path, "exists", return_value=False), \
                mock.patch.object(book_barn.time, "sleep"):
            self.service.process_daily_books(self._books())

        self.assertEqual(self.service._process_one_book.call_count, 3)
        self.service._notify.assert_called_once()
        args = self.service._notify.call_args[0]
        self.assertEqual(args[1], "error")
        self.assertIn("1", args[2])
        self.assertIn("3", args[2])

    def test_no_admin_still_processes_books(self):
        self.service.get_admin_uids = mock.Mock(return_value=[])
        self.service._process_one_book = mock.Mock(return_value=True)
        with mock.patch.object(book_barn.os.path, "exists", return_value=False), \
                mock.patch.object(book_barn.time, "sleep"):
            self.service.process_daily_books(self._books())

        self.assertEqual(self.service._process_one_book.call_count, 3)


class TestRecordItem(unittest.TestCase):
    def setUp(self):
        book_barn.AsyncService._instances.pop(BookBarnService, None)
        self.service = BookBarnService()
        self.service.session = mock.Mock()

    def test_retries_once_after_lock(self):
        item = mock.Mock()
        item.save.side_effect = [RuntimeError("database is locked"), None]
        with mock.patch.object(book_barn, "Item", return_value=item), \
                mock.patch.object(book_barn.time, "sleep") as sleep:
            result = self.service._record_item(729, 1)

        self.assertTrue(result)
        self.assertEqual(item.save.call_count, 2)
        self.assertEqual(self.service.session.rollback.call_count, 1)
        sleep.assert_called_once_with(2)

    def test_gives_up_after_two_attempts(self):
        item = mock.Mock()
        item.save.side_effect = RuntimeError("database is locked")
        with mock.patch.object(book_barn, "Item", return_value=item), \
                mock.patch.object(book_barn.time, "sleep"), \
                mock.patch.object(book_barn.logging, "exception"):
            result = self.service._record_item(729, 1)

        self.assertFalse(result)
        self.assertEqual(item.save.call_count, 2)


class TestNotify(unittest.TestCase):
    def setUp(self):
        book_barn.AsyncService._instances.pop(BookBarnService, None)
        self.service = BookBarnService()
        self.service.session = mock.Mock()

    def test_notify_failure_rolls_back(self):
        self.service.add_msg = mock.Mock(side_effect=RuntimeError("database is locked"))
        with mock.patch.object(book_barn.logging, "warning"):
            self.service._notify([1, 2], "error", "boom")

        self.assertEqual(self.service.add_msg.call_count, 2)
        self.assertEqual(self.service.session.rollback.call_count, 2)


class TestReleaseNotificationMessage(unittest.TestCase):
    latest = {"rev": "v4.10.0", "date": "2026-12-18", "notes": "changes"}

    def test_docker_keeps_rebuild_hint(self):
        env = {k: v for k, v in os.environ.items() if k != "MYBOOKS_DESKTOP"}
        with mock.patch.dict(os.environ, env, clear=True):
            msg = book_barn.release_notification_message(self.latest)
        self.assertIn("v4.10.0", msg)
        self.assertIn("请重新构建容器以获取更新。", msg)

    def test_desktop_uses_release_download_hint(self):
        with mock.patch.dict(os.environ, {"MYBOOKS_DESKTOP": "1"}):
            msg = book_barn.release_notification_message(self.latest)
        self.assertIn("v4.10.0", msg)
        self.assertIn("请前往 GitHub Releases 下载新版本安装包。", msg)
        self.assertNotIn("容器", msg)

    def test_desktop_flag_zero_string_not_treated_as_desktop(self):
        with mock.patch.dict(os.environ, {"MYBOOKS_DESKTOP": "0"}):
            msg = book_barn.release_notification_message(self.latest)
        self.assertIn("请重新构建容器以获取更新。", msg)


if __name__ == "__main__":
    unittest.main()
