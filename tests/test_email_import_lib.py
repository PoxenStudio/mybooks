#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import email.policy
import os
import unittest
from email.message import EmailMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from webserver.services import email_import_lib as lib


def make_message(attachments, subject="测试邮件", sender="sender@example.com", extra_headers=None):
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "books@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Mon, 01 Jan 2024 10:00:00 +0800"
    msg["Message-ID"] = "<test-%s@example.com>" % len(attachments)
    for key, value in (extra_headers or {}).items():
        msg[key] = value
    msg.set_content("hello")
    for name, data in attachments:
        msg.add_attachment(
            data,
            maintype="application",
            subtype="octet-stream",
            filename=name,
        )
    return msg


class ExtWhitelistTest(unittest.TestCase):

    def test_string_and_list_are_normalized(self):
        self.assertEqual(
            lib.normalize_ext_whitelist("EPUB, pdf; mobi\nTXT"),
            ["epub", "pdf", "mobi", "txt"],
        )
        self.assertEqual(
            lib.normalize_ext_whitelist(["epub", ".PDF", "epub"]),
            ["epub", "pdf"],
        )

    def test_empty_falls_back_to_default(self):
        self.assertEqual(
            lib.normalize_ext_whitelist(""),
            lib.DEFAULT_EXT_WHITELIST,
        )
        self.assertEqual(
            lib.normalize_ext_whitelist(None, ["epub"]),
            ["epub"],
        )

    def test_invalid_entries_are_dropped(self):
        self.assertEqual(
            lib.normalize_ext_whitelist(["../../x.epub", "ok", "bad*ext"]),
            ["ok"],
        )


class ClampIntTest(unittest.TestCase):

    def test_clamp(self):
        self.assertEqual(lib.clamp_int("300", 100, 60, 600), 300)
        self.assertEqual(lib.clamp_int("1", 100, 60, 600), 60)
        self.assertEqual(lib.clamp_int("9999", 100, 60, 600), 600)
        self.assertEqual(lib.clamp_int(None, 100, 60, 600), 100)
        self.assertEqual(lib.clamp_int("abc", 100, 60, 600), 100)


class FilenameTest(unittest.TestCase):

    def test_traversal_is_stripped(self):
        self.assertEqual(lib.sanitize_attachment_name("../../evil.epub"), "evil.epub")
        self.assertEqual(lib.sanitize_attachment_name("..\\..\\evil.epub"), "evil.epub")
        self.assertEqual(lib.sanitize_attachment_name("/etc/passwd.epub"), "passwd.epub")

    def test_control_chars_are_removed(self):
        self.assertEqual(lib.sanitize_attachment_name("a\x00b\x1f.epub"), "ab.epub")

    def test_cjk_name_is_kept(self):
        self.assertEqual(lib.sanitize_attachment_name("三体.epub"), "三体.epub")

    def test_extension_helpers(self):
        self.assertEqual(lib.file_extension("A.EPUB"), "epub")
        self.assertEqual(lib.file_extension("noext"), "")
        self.assertTrue(lib.is_allowed_extension("x.epub", ["epub", "pdf"]))
        self.assertFalse(lib.is_allowed_extension("x.exe", ["epub", "pdf"]))


class ImapHostTest(unittest.TestCase):

    def test_derive(self):
        self.assertEqual(lib.derive_imap_server("smtp.126.com"), "imap.126.com")
        self.assertEqual(lib.derive_imap_server("smtp.qq.com:465"), "imap.qq.com")
        self.assertEqual(lib.derive_imap_server("mail.example.com"), "mail.example.com")
        self.assertEqual(lib.derive_imap_server("imap.qq.com:993"), "imap.qq.com")
        self.assertEqual(lib.derive_imap_server("imaps://imap.qq.com:993/INBOX"), "imap.qq.com")
        self.assertEqual(lib.derive_imap_server(""), "")

    def test_parse_server_address(self):
        self.assertEqual(
            lib.parse_server_address("imap.qq.com:993"), ("imap.qq.com", 993)
        )
        self.assertEqual(
            lib.parse_server_address("imaps://imap.qq.com:993/INBOX"),
            ("imap.qq.com", 993),
        )
        self.assertEqual(
            lib.parse_server_address("smtp.qq.com:465"), ("imap.qq.com", 465)
        )
        self.assertEqual(
            lib.parse_server_address("imap.qq.com", 143), ("imap.qq.com", 143)
        )
        self.assertEqual(
            lib.parse_server_address("[2001:db8::1]:993"), ("2001:db8::1", 993)
        )
        self.assertEqual(
            lib.parse_server_address("imap.qq.com：993"), ("imap.qq.com", 993)
        )
        self.assertEqual(lib.parse_server_address(""), ("", 993))

    def test_mailbox_key(self):
        self.assertEqual(
            lib.mailbox_key("imap.qq.com:993", "a@b.c", "INBOX"),
            "imap.qq.com:993/a@b.c/INBOX",
        )

    def test_invalid_default_port_falls_back(self):
        # 设置页 number 输入框清空后是空串：不能让 split_host_port 抛异常。
        self.assertEqual(
            lib.split_host_port("imap.example.com", ""), ("imap.example.com", 993)
        )
        self.assertEqual(
            lib.split_host_port("imap.example.com", "abc"), ("imap.example.com", 993)
        )
        self.assertEqual(lib.split_host_port("", None), ("", 993))
        self.assertEqual(
            lib.split_host_port("imap.example.com", 70000), ("imap.example.com", 993)
        )
        # 地址里自带的合法端口仍然优先。
        self.assertEqual(
            lib.split_host_port("imap.example.com:143", ""), ("imap.example.com", 143)
        )


class MessageMetaTest(unittest.TestCase):

    def test_parse_meta(self):
        msg = lib.parse_mail_bytes(make_message([]).as_bytes())
        meta = lib.parse_message_meta(msg)
        self.assertIn("sender@example.com", meta["sender"])
        self.assertEqual(meta["subject"], "测试邮件")
        self.assertIn("test-0@example.com", meta["message_id"])
        self.assertIsNotNone(meta["received_at"])

    def test_auto_reply_and_dsn(self):
        normal = lib.parse_mail_bytes(make_message([]).as_bytes())
        self.assertFalse(lib.is_auto_reply_or_dsn(normal))

        auto = lib.parse_mail_bytes(
            make_message([], extra_headers={"Auto-Submitted": "auto-replied"}).as_bytes()
        )
        self.assertTrue(lib.is_auto_reply_or_dsn(auto))

        dsn = MIMEMultipart("report", report_type="delivery-status")
        dsn["From"] = "mailer-daemon@example.com"
        dsn["Subject"] = "Undelivered Mail"
        dsn.attach(MIMEText("failed", "plain"))
        parsed = lib.parse_mail_bytes(dsn.as_bytes())
        self.assertTrue(lib.is_auto_reply_or_dsn(parsed))


class ExtractAttachmentsTest(unittest.TestCase):

    def test_filters_by_extension_and_size_and_count(self):
        msg = lib.parse_mail_bytes(
            make_message([
                ("三体.epub", b"PK" + b"a" * 10),
                ("tool.exe", b"MZ" + b"b" * 10),
                ("big.pdf", b"%" + b"c" * 50),
            ]).as_bytes()
        )
        got = lib.extract_attachments(msg, ["epub", "pdf"], 20, 5)
        self.assertEqual([item["ext"] for item in got], ["epub"])
        self.assertEqual(got[0]["name"], "三体.epub")
        self.assertEqual(got[0]["size"], 12)

        got = lib.extract_attachments(msg, ["epub", "pdf"], 20, 1)
        self.assertEqual(len(got), 1)

    def test_traversal_name_is_sanitized_for_display(self):
        msg = lib.parse_mail_bytes(
            make_message([("../../evil.epub", b"PK")]).as_bytes()
        )
        got = lib.extract_attachments(msg, ["epub"], 100, 5)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["name"], "evil.epub")

    def test_no_filename_is_ignored(self):
        msg = EmailMessage()
        msg["From"] = "a@example.com"
        msg["Subject"] = "no attachment"
        msg.set_content("body only")
        parsed = lib.parse_mail_bytes(msg.as_bytes())
        self.assertEqual(lib.extract_attachments(parsed, ["epub"], 100, 5), [])

    def test_skipped_reports_size_and_count(self):
        msg = lib.parse_mail_bytes(make_message([
            ("a.epub", b"x" * 10),
            ("b.epub", b"y" * 10),
            ("c.epub", b"z" * 10),
            ("skip.exe", b"MZ"),
        ]).as_bytes())

        skipped = []
        got = lib.extract_attachments(msg, ["epub"], 5, 10, skipped)
        self.assertEqual(got, [])
        self.assertEqual([entry["reason"] for entry in skipped], ["size"] * 3)

        skipped = []
        got = lib.extract_attachments(msg, ["epub"], 100, 2, skipped)
        self.assertEqual(len(got), 2)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["reason"], "count")
        self.assertEqual(skipped[0]["name"], "c.epub")

        # 不传 skipped 时保持旧行为，后缀不在白名单的附件也不计入。
        self.assertEqual(len(lib.extract_attachments(msg, ["epub"], 100, 2)), 2)

    def test_part_truncation_is_reported(self):
        attachments = [("f%03d.epub" % index, b"x") for index in range(120)]
        msg = lib.parse_mail_bytes(make_message(attachments).as_bytes())
        skipped = []
        got = lib.extract_attachments(msg, ["epub"], 100, 1000, skipped)
        # 部件数超过 MAX_MIME_PARTS 后不再遍历，但必须让服务层知道有截断。
        self.assertLess(len(got), len(attachments))
        self.assertIn("truncated", [entry["reason"] for entry in skipped])

    def test_hash_is_stable(self):
        msg = lib.parse_mail_bytes(make_message([("a.epub", b"same")]).as_bytes())
        got = lib.extract_attachments(msg, ["epub"], 100, 5)
        self.assertEqual(
            got[0]["sha256"],
            "0967115f2813a3541eaef77de9d9d5773f1c0c04314b0bbfe4ff3b3b1c55b5d5",
        )

    def test_nested_multipart_depth_is_capped(self):
        root = MIMEMultipart("mixed")
        root["From"] = "sender@example.com"
        root["Subject"] = "deep"
        current = root
        for _index in range(12):
            sub = MIMEMultipart("mixed")
            current.attach(sub)
            current = sub
        attachment = MIMEText("PK", "plain")
        attachment.add_header(
            "Content-Disposition", "attachment", filename="deep.epub"
        )
        current.attach(attachment)
        parsed = lib.parse_mail_bytes(root.as_bytes())
        self.assertEqual(lib.extract_attachments(parsed, ["epub"], 100, 5), [])


class PathSafetyTest(unittest.TestCase):

    def test_is_within_dir(self):
        root = os.path.abspath(os.path.join(".", "tmp_root"))
        self.assertTrue(lib.is_within_dir(root, os.path.join(root, "a", "b.epub")))
        self.assertFalse(lib.is_within_dir(root, os.path.join(root, "..", "b.epub")))
        outside = "C:/Windows/system32" if os.name == "nt" else "/etc"
        self.assertFalse(lib.is_within_dir(root, outside))

    def test_policy_is_default(self):
        msg = lib.parse_mail_bytes(make_message([]).as_bytes())
        self.assertIs(msg.policy, email.policy.default)


if __name__ == "__main__":
    unittest.main()
