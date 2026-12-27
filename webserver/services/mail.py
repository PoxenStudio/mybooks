#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import hashlib
import html
import logging
import traceback
import threading

from webserver.i18n import _

from webserver import loader
from webserver.services import AsyncService
from webserver.services.email_import_lib import split_host_port

CONF = loader.get_settings()
MAIL_SENDING_INTERVAL = 15 * 60  # 15 minutes


def _decode_error_bytes(value):
    if isinstance(value, bytes):
        for encoding in ("utf-8", "gbk", "gb18030", "latin-1"):
            try:
                return value.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                continue
        return value.decode("utf-8", errors="replace")
    return str(value)


def format_mail_error(exc):
    smtp_code = getattr(exc, "smtp_code", None)
    smtp_error = getattr(exc, "smtp_error", None)
    if smtp_error is not None:
        text = _decode_error_bytes(smtp_error)
        return ("%s %s" % (smtp_code, text)).strip() if smtp_code is not None else text

    def _render(value):
        if isinstance(value, bytes):
            return _decode_error_bytes(value)
        if isinstance(value, (tuple, list)):
            return " ".join(_render(item) for item in value)
        return str(value)

    if getattr(exc, "args", None):
        return " ".join(_render(arg) for arg in exc.args if arg is not None)
    return _decode_error_bytes(str(exc))


class MailService(AsyncService):
    _new_books_queue: list[str] = []
    _new_books_timer = None
    _new_books_lock = threading.Lock()
    _emails_to_notify: set[str] = set()
    _new_books_site_url = ""

    def _resolve_site_url(self, site_url: str = "") -> str:
        # 管理员配置的 SITE_URL 优先，未配置时才用请求派生的地址
        for candidate in (CONF.get("SITE_URL", ""), site_url, CONF.get("site_url", ""), ""):
            normalized = loader.normalize_site_url(candidate)
            if normalized:
                return normalized
        return ""

    # 其它模块调用这个方法，内部进行防抖处理。最后只会在 15 分钟后发送
    def send_new_book_notification(self, emails, book_names, site_url=""):
        if not CONF.get("SEND_MAIL_FOR_NEW_BOOKS", False):
            return
        if len(emails) == 0 or len(book_names) == 0:
            return
        with self._new_books_lock:
            for name in book_names:
                if len(self._new_books_queue) < 100 and name not in self._new_books_queue:
                    self._new_books_queue.append(name)
            for email in emails:
                self._emails_to_notify.add(email)

            normalized_site_url = self._resolve_site_url(site_url)
            if normalized_site_url:
                self._new_books_site_url = normalized_site_url

            if self._new_books_timer:
                self._new_books_timer.cancel()

            logging.info(f"[MAIL]Scheduled new book notification for {len(self._new_books_queue)} books to {len(self._emails_to_notify)} emails in {MAIL_SENDING_INTERVAL} seconds")
            self._new_books_timer = threading.Timer(MAIL_SENDING_INTERVAL, self._trigger_new_books_notification_async)
            self._new_books_timer.start()

    def _trigger_new_books_notification_async(self):
        with self._new_books_lock:
            books_to_send = list(self._new_books_queue)
            emails_to_send = list(self._emails_to_notify)
            site_url = self._new_books_site_url
            self._new_books_queue.clear()
            self._emails_to_notify.clear()
            self._new_books_site_url = ""
            self._new_books_timer = None

        if books_to_send and emails_to_send:
            self.do_send_new_book_notification(emails_to_send, books_to_send, site_url=site_url)

    @AsyncService.register_service
    def do_send_new_book_notification(self, emails, book_names, site_url=""):
        if not CONF.get("SEND_MAIL_FOR_NEW_BOOKS", False):
            return

        logging.info(f"[MAIL]Preparing to send new book notification to {len(emails)} emails for {len(book_names)} new books")
        site_url = self._resolve_site_url(site_url)
        mail_args = {
            "site_title": CONF.get("site_title", "书屋"),
        }
        mail_from = CONF.get("smtp_username", "")
        if not mail_from:
            logging.warning("[MAIL]SMTP username is not configured, cannot send new book notification emails")
            return

        mail_subject = _("%(site_title)s新书入库提醒") % mail_args
        safe_book_names = [name for name in book_names if name]
        book_list_str = "、".join(safe_book_names)
        mail_body = _("我们新入库以下新书，欢迎阅览：") + book_list_str
        if site_url:
            mail_body += "\n" + _("访问网址：") + site_url

        book_items_html = "".join(
            f"<li style=\"margin:0 0 8px 0;color:#1f2937;\">{html.escape(name)}</li>"
            for name in safe_book_names
        )
        site_link_html = ""
        if site_url:
            escaped_site_url = html.escape(site_url)
            site_link_html = (
                f"<p style=\"margin:16px 0 8px;color:#374151;\">"
                f"{html.escape(_('访问网址：'))} "
                f"<a href=\"{escaped_site_url}\" style=\"color:#0b57d0;text-decoration:none;\">{escaped_site_url}</a></p>"
            )
        mail_body_html = (
            '<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;'
            'background:#f4f6fb;padding:24px;color:#111827;line-height:1.6;">'
            '<div style="max-width:680px;margin:0 auto;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;padding:24px;">'
            f'<h2 style="margin:0 0 12px 0;font-size:20px;color:#111827;">{html.escape(mail_subject)}</h2>'
            f'<p style="margin:0 0 16px 0;color:#374151;">{html.escape(_("我们新入库以下新书，欢迎阅览："))}</p>'
            f'<ul style="padding-left:20px;margin:0 0 16px 0;">{book_items_html}</ul>'
            f'{site_link_html}'
            '<p style="margin:20px 0 0 0;color:#6b7280;font-size:12px;">MyBooks Notification</p>'
            '</div></div>'
        )

        sent_mails = set()
        for mail_to in emails:
            if mail_to in sent_mails:
                continue
            try:
                self.do_send_mail(mail_from, mail_to, mail_subject, mail_body, body_html=mail_body_html)
                sent_mails.add(mail_to)
            except Exception as e:
                logging.error("[MAIL]Failed to send new book notification to email: %s, exception:%s" % (mail_to, e))
        logging.info(f"[MAIL]Finished sending new book notifications to {len(sent_mails)} emails")

    def create_mail(self, sender, to, subject, body, attachment_data=None, attachment_name=None, body_html=None, attachments=None):
        from email.header import Header
        from email.mime.application import MIMEApplication
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.utils import formatdate

        mail = MIMEMultipart("mixed")
        mail["From"] = sender
        mail["To"] = to
        mail["Subject"] = Header(subject, "utf-8")
        mail["Date"] = formatdate(localtime=True)
        mail["Message-ID"] = "<tencent_%s@qq.com>" % hashlib.md5(mail.as_string().encode("UTF-8")).hexdigest()
        mail.preamble = "You will not see this in a MIME-aware mail reader.\n"

        if body is not None or body_html is not None:
            if body is not None and body_html is not None:
                msg = MIMEMultipart("alternative")
                msg.attach(MIMEText(body, "plain", "utf-8"))
                msg.attach(MIMEText(body_html, "html", "utf-8"))
                mail.attach(msg)
            elif body_html is not None:
                mail.attach(MIMEText(body_html, "html", "utf-8"))
            else:
                mail.attach(MIMEText(body, "plain", "utf-8"))

        files = []
        if attachment_data is not None:
            files.append((attachment_name, attachment_data))
        if attachments:
            files.extend(attachments)
        for name, data in files:
            encoded_name = Header(name, "utf-8").encode()
            msg = MIMEApplication(data, "octet-stream", charset="utf-8", name=encoded_name)
            msg.add_header("Content-Disposition", "attachment", filename=encoded_name)
            mail.attach(msg)
        return mail.as_string()

    # 系统配置时需要以阻塞模式测试邮件功能
    def do_send_mail(self, sender, to, subject, body, attachment_data=None, attachment_name=None, attachments=None, **kwargs):
        from calibre.utils.smtp import sendmail

        smtp_port = int(kwargs.get("port") or CONF.get("smtp_port", 465) or 465)
        relay = kwargs.get("relay", CONF.get("smtp_server", ""))
        if relay:
            # 兼容旧配置把端口写在 smtp_server 里；新设置页已拆成独立端口。
            relay, smtp_port = split_host_port(relay, smtp_port)
        username = kwargs.get("username", CONF["smtp_username"])
        password = kwargs.get("password", CONF["smtp_password"])
        enc = kwargs.get("encryption", CONF["smtp_encryption"])
        body_html = kwargs.get("body_html")
        mail = self.create_mail(sender, to, subject, body, attachment_data, attachment_name, body_html=body_html, attachments=attachments)
        sendmail(
            mail,
            from_=sender,
            to=[to],
            timeout=20,
            port=int(smtp_port),
            encryption=enc,
            relay=relay,
            username=username,
            password=password,
        )

    @AsyncService.register_service
    def send_mail(self, sender, to, subject, body, attachment_data=None, attachment_name=None, attachments=None, **kwargs):
        return self.do_send_mail(sender, to, subject, body, attachment_data, attachment_name, attachments=attachments, **kwargs)

    @AsyncService.register_service
    def send_book(self, user_id: int, site_url: str, book: dict, mail_to: str, fmt: str, fpath: str):
        from calibre.ebooks.metadata import authors_to_string

        logging.info(f"Preparing to send book {book['id']} to email {mail_to}")
        # read meta info
        author = authors_to_string(book["authors"] if book["authors"] else [_(u"佚名")])
        title = book["title"] if book["title"] else _(u"无名书籍")
        fname = u"%s - %s.%s" % (title, author, fmt)
        with open(fpath, "rb") as f:
            fdata = f.read()

        logging.info(f"Book {book['id']} read successfully, preparing email content")
        site_url = self._resolve_site_url(site_url)
        logging.info(f"[MAIL]send_book site_url={site_url}")
        mail_args = {
            "title": title,
            "site_url": site_url,
            "site_title": CONF["site_title"],
        }
        mail_from = CONF["smtp_username"]
        mail_subject = _(CONF["push_title"]) % mail_args
        mail_body = _(CONF["push_content"]) % mail_args
        status = msg = ""
        try:
            logging.info("send %(title)s to %(mail_to)s" % vars())
            self.do_send_mail(mail_from, mail_to, mail_subject, mail_body, fdata, fname)
            status = "success"
            msg = _("[%(title)s] 已成功发送至邮箱 [%(mail_to)s] !!") % vars()
            logging.info(msg)
        except Exception as e:
            logging.error("Failed to send to email: %s, exception:%s" % (mail_to, e))
            logging.error(traceback.format_exc())
            status = "danger"
            msg = "[%(title)s] 发送至邮箱 [%(mail_to)s] 失败,请检查系统设置中的邮箱设置是否正确!" % {"title": title, "mail_to": mail_to}
        self.add_msg(user_id, status, msg)
        return

    @AsyncService.register_service
    def send_book_groups(self, user_id: int, site_url: str, mail_to: str, groups: list, context_title: str = ""):
        from calibre.ebooks.metadata import authors_to_string

        site_url = self._resolve_site_url(site_url)
        mail_from = CONF["smtp_username"]
        total_books = sum(len(group) for group in groups)
        sent_mails = 0
        failed_titles = []
        logging.info(
            "[MAIL_BATCH] start to=%s groups=%d books=%d",
            mail_to, len(groups), total_books,
        )
        for group in groups:
            attachments = []
            titles = []
            try:
                for item in group:
                    book = item["book"]
                    fmt = item["fmt"]
                    fpath = item["fpath"]
                    author = authors_to_string(book["authors"] if book.get("authors") else [_(u"佚名")])
                    title = book.get("title") or _(u"无名书籍")
                    fname = u"%s - %s.%s" % (title, author, fmt)
                    with open(fpath, "rb") as f:
                        attachments.append((fname, f.read()))
                    titles.append(title)
                if len(group) == 1:
                    mail_args = {
                        "title": titles[0],
                        "site_url": site_url,
                        "site_title": CONF["site_title"],
                    }
                    mail_subject = _(CONF["push_title"]) % mail_args
                    mail_body = _(CONF["push_content"]) % mail_args
                else:
                    mail_args = {
                        "site_title": CONF["site_title"],
                        "count": len(titles),
                        "books": "\n" + "\n   ◉ ".join(titles),
                    }
                    mail_subject = _("%(site_title)s 书籍分享") % mail_args
                    if context_title:
                        mail_subject = _("%(site_title)s 书单分享：%(context)s") % {
                            "site_title": CONF["site_title"],
                            "context": context_title,
                        }
                    mail_body = _("分享 %(count)d 本书：%(books)s") % mail_args
                    if site_url:
                        mail_body += "\n" + _("来自于MyBooks书库，访问网址：") + site_url
                logging.info(
                    "[MAIL_BATCH] sending %d book(s) to %s, attachments=%d",
                    len(group), mail_to, len(attachments),
                )
                self.do_send_mail(mail_from, mail_to, mail_subject, mail_body, attachments=attachments)
                sent_mails += 1
            except Exception as e:
                failed_titles.extend(
                    (item.get("book", {}).get("title") or str(item.get("book", {}).get("id", "")))
                    for item in group
                )
                logging.error("[MAIL_BATCH] send failed to %s: %s", mail_to, e)
                logging.error(traceback.format_exc())
        failed_count = len(failed_titles)
        if failed_count == 0:
            msg = _("已将 %(books)d 本书分 %(mails)d 封邮件发送至 %(mail_to)s") % {
                "books": total_books,
                "mails": sent_mails,
                "mail_to": mail_to,
            }
            self.add_msg(user_id, "success", msg)
        else:
            failed_names = "、".join(failed_titles[:10])
            if len(failed_names) > 150:
                failed_names = failed_names[:150] + "..."
            msg = _("发送至 %(mail_to)s 完成：成功 %(success)d 本，失败 %(failed)d 本（%(titles)s）") % {
                "mail_to": mail_to,
                "success": total_books - failed_count,
                "failed": failed_count,
                "titles": failed_names,
            }
            self.add_msg(user_id, "danger", msg)
        logging.info(
            "[MAIL_BATCH] finished to=%s books=%d mails=%d failed=%d",
            mail_to, total_books, sent_mails, failed_count,
        )
        return
