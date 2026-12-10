#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import os
import logging
import shlex
import threading
import traceback

from webserver.i18n import _
import subprocess
import time
import psutil

from webserver import loader
from webserver import utils
from webserver.plugins.parser.txt import get_content_encoding
from webserver.services import AsyncService
from webserver.services.mail import MailService
from webserver.services.background_service import BackgroundService, BackgroundTask

EBOOK_CONVERT_CMD = "ebook-convert"
DEFAULT_CONVERT_TIMEOUT = 3 * 60 * 1000  # 3 minutes, in milliseconds

# 格式转换规则：源格式 -> 可输出的目标格式（顺序即界面展示顺序）
CONVERT_RULES = {
    "txt": ["epub", "azw3", "pdf"],
    "epub": ["azw3", "pdf"],
    "azw3": ["epub", "pdf"],
    "mobi": ["epub", "pdf"],
    "docx": ["azw3", "epub", "pdf"],
    "fb2": ["azw3", "epub", "pdf"],
    "pdf": ["epub"],
}

CONF = loader.get_settings()
# ConverterService 是 AsyncService 单例；错误详情必须按线程隔离，避免并发
# 转换时 A 的 stderr 被 B 清空/覆盖。self.last_convert_error 仅作兼容/诊断。
_CONVERT_ERRORS = threading.local()


def normalize_book_format(fmt):
    return (fmt or "").strip().lower()


def validate_conversion(book_formats, source, target):
    """校验转换请求，返回 ok 或错误码，供 handler 映射提示文案。"""
    source = normalize_book_format(source)
    target = normalize_book_format(target)
    if not source or not target:
        return "missing_params"
    if source not in CONVERT_RULES:
        return "unsupported_source"
    available = {normalize_book_format(f) for f in book_formats}
    if source not in available:
        return "source_missing"
    if target not in CONVERT_RULES[source]:
        return "unsupported_target"
    if target in available:
        return "target_exists"
    return "ok"


def shell_quote_for_log(value):
    quoted = shlex.quote(value)
    if quoted != value and "'" in value and not any(c in value for c in "\"\\$`"):
        return '"%s"' % value
    return quoted


class ConverterService(AsyncService):
    def _check_txt_encoding(self, file_path):
        with open(file_path, mode='rb') as file:
            content = file.read(4096)
        if not content:
            return 'utf-8'
        return get_content_encoding(content)

    def get_fmt(self, path):
        fmt = os.path.splitext(path)[1]
        return fmt[1:].lower() if fmt else ""

    def get_path_of_fmt(self, book, fmt):
        """for mock test"""
        from calibre.utils.filenames import ascii_filename
        return os.path.join(CONF["convert_path"], "%s.%s" % (ascii_filename(book["title"]), fmt))

    def get_path_progress(self, book_id):
        return os.path.join(CONF["progress_path"], "progress-%s.log" % book_id)

    def is_book_converting(self, book):
        converted_book_path_prefix = os.path.join(
            CONF["convert_path"],
            "book-%s-" % book["id"],
        )
        found = False
        for process in psutil.process_iter(['cmdline']):
            try:
                cmdline = process.info['cmdline']
                if cmdline and any(converted_book_path_prefix in arg for arg in cmdline):
                    logging.info("Found process with string '%s': PID %s", converted_book_path_prefix, process.pid)
                    found = True
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        return found

    def do_ebook_convert(self, old_path, new_path, log_path):
        """convert book, and block, and wait"""
        new_fmt = self.get_fmt(new_path)

        def set_error(message):
            _CONVERT_ERRORS.value = message
            self.last_convert_error = message

        set_error("")

        args = [EBOOK_CONVERT_CMD, old_path, new_path]
        args += ["--book-producer", "PoxenStudio/MyBooks(https://mybooks.top)"]
        if new_fmt == "epub":
            args += ["--epub-version", "2"]
            if old_path.lower().endswith(".txt"):
                encode = self._check_txt_encoding(old_path)
                args += ["--chapter-mark", "pagebreak",
                         "--output-profile", "kindle",
                         "--input-encoding", encode,
                         "--language", "zh",
                         "--chapter", "//*[local-name()='p' and re:test(., '(^第?[0-9一二三四五六七八九十百千]+[章节卷回集].*|^章[0-9]+.*|^引子|^楔子|^尾声)', 'i')]",
                         "--flow-size", "260"]
            else:
                args += ["--flow-size", "0"]
        elif new_fmt == "azw3":
            args += ["--embed-font-family", "Lato"]
            args += ["--enable-heuristics", "--output-profile", "kindle"]
        elif new_fmt == "pdf":
            cn_font_name = "\"WenQuanYi Micro Hei,文泉驛微米黑,文泉驿微米黑\""
            args += ["--paper-size=a5"]
            args += ["--pdf-page-margin-left=15"]
            args += ["--pdf-page-margin-top=15"]
            args += ["--pdf-page-margin-right=15"]
            args += ["--pdf-page-margin-bottom=15"]
            args += ["--no-chapters-in-toc"]
            args += ["--base-font-size=12"]
            args += ["--filter-css=font-family"]
            args += [f"--pdf-sans-family=\"{cn_font_name}\""]
            args += [f"--pdf-serif-family=\"{cn_font_name}\""]

        timeout = DEFAULT_CONVERT_TIMEOUT
        try:
            timeout = int(CONF.get("convert_timeout", DEFAULT_CONVERT_TIMEOUT))
            timeout = max(timeout, DEFAULT_CONVERT_TIMEOUT)
        except Exception as e:
            logging.warning("Failed to get convert timeout from config: %s", e)
            timeout = DEFAULT_CONVERT_TIMEOUT

        timeout_sec = timeout / 1000.0
        with open(log_path, "w", encoding="utf-8", errors="replace") as log:
            cmd = " ".join(shell_quote_for_log(v) for v in args)
            logging.info("CMD: %s" % cmd)
            env = os.environ.copy()
            env["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
            env["XDG_RUNTIME_DIR"] = "/tmp/runtime-ubuntu"
            p = subprocess.Popen(args, stdout=log, stderr=subprocess.PIPE, env=env)
            try:
                _, stde = p.communicate(timeout=timeout_sec)
                stde_text = (stde or b"").decode("utf-8", "replace")
                logging.info("ebook-convert finish: %s, rc=%s, err: %s" % (
                    new_path, p.returncode, stde_text))
                if stde_text.strip():
                    try:
                        log.write("\n[stderr]\n" + stde_text)
                    except Exception:
                        logging.warning(
                            "failed to write stderr to progress log", exc_info=True)
                if p.returncode != 0:
                    message = (
                        "ebook-convert 退出码 %s：%s" % (
                            p.returncode, stde_text.strip()[-2000:]))
                    set_error(message)
                    logging.error(message)
                    return False
                if not os.path.isfile(new_path) or os.path.getsize(new_path) <= 0:
                    message = "ebook-convert 未生成输出文件：%s" % new_path
                    set_error(message)
                    logging.error(message)
                    return False
            except subprocess.TimeoutExpired:
                logging.info("ebook-convert timeout: %s" % new_path)
                set_error(
                    "ebook-convert 超时（%s ms）：%s" % (timeout, new_path))
                p.kill()
                try:
                    p.wait(timeout=10)
                except Exception:
                    pass
                return False
            return True

    def convert_to_mobi_format(self, book, new_fmt):
        new_path = self.get_path_of_fmt(book, new_fmt)
        progress_file = self.get_path_progress(book["id"])

        old_path = None
        for f in ["txt", "azw3"]:
            old_path = book.get("fmt_%s" % f, old_path)

        ok = self.do_ebook_convert(old_path, new_path, progress_file)
        if not ok:
            return None
        with open(new_path, "rb") as f:
            self.db.add_format(book["id"], new_fmt, f, index_is_id=True)
        return new_path

    @AsyncService.register_service
    def convert_and_send(self, user_id: int, site_url: str, book: dict, mail_to: str):
        # https://www.amazon.cn/gp/help/customer/display.html?ref_=hp_left_v4_sib&nodeId=G5WYD9SAF7PGXRNA
        fmt = "epub"  # best format for kindle
        fpath = self.convert_to_mobi_format(book, fmt)
        if fpath:
            MailService().send_book(user_id, site_url, book, mail_to, fmt, fpath)
        else:
            self.add_msg(user_id, "danger", _(u"文件格式转换失败，请到公众号上私信联系"))

    @AsyncService.register_service
    def convert_and_save(self, user_id, book, fpath, new_fmt):
        if new_fmt == "":
            new_fmt = "epub"
        new_path = os.path.join(
            CONF["convert_path"], "book-%s-%s.%s" % (book["id"], int(time.time()), new_fmt),
        )

        # double confirm the new format not existed
        new_fmt_file_path = self.db.format_abspath(book['id'], new_fmt, index_is_id=True)
        if new_fmt_file_path:
            logging.info(f"[CONVERT] the format file of {new_fmt} is existed. Skip!")
            return

        progress_file = ConverterService().get_path_progress(book["id"])
        logging.info("convert book: %s => %s, progress file: %s" % (fpath, new_path, progress_file))

        title = book.get("title", "Unknown Title")
        if len(title) > 20:
            title = title[0:19] + "..."
        service_item = f"[{book['id']}]{title}"
        task = BackgroundService().add_task(BackgroundTask.SERVICE_TYPE_CONVERT, service_item, book_id=book["id"])
        service = ConverterService()
        try:
            if os.path.exists(new_path):
                os.remove(new_path)
        except OSError:
            pass
        try:
            ok = service.do_ebook_convert(fpath, new_path, progress_file)
        except Exception as exc:
            logging.exception("[CONVERT] ebook-convert raised an exception")
            ok = False
            _CONVERT_ERRORS.value = "转换异常：%s" % exc
            service.last_convert_error = _CONVERT_ERRORS.value
        error = getattr(_CONVERT_ERRORS, "value", "") or getattr(service, "last_convert_error", "") or "未知错误"
        if task:
            if ok:
                logging.info(f"[CONVERT] complete the task {task.id}, book:{title}")
                BackgroundService().complete_task(task.id)
            else:
                logging.info(f"[CONVERT] fail the task {task.id}, book:{title}")
                BackgroundService().complete_task(task.id, error_message=error)
        if not ok:
            self.add_msg(user_id, "danger", "[%s]文件格式转换失败：%s" % (service_item, error[-500:]))
            return

        with open(new_path, "rb") as f:
            self.db.add_format(book["id"], new_fmt, f, index_is_id=True)
            logging.info("added new book: %s", new_path)

        # Write metadata to the new file (including cover)
        try:
            from calibre.ebooks.metadata.meta import set_metadata

            book_id = book["id"]
            mi = self.db.get_metadata(book_id, index_is_id=True)
            if mi:
                if mi.title:
                    mi.title_sort = utils.super_strip(mi.title)
                if mi.authors:
                    mi.author_sort = utils.super_strip(mi.authors[0])

                cover_data = self.db.cover(book_id, index_is_id=True)
                if cover_data:
                    mi.cover_data = ("jpeg", cover_data)

                fmt_path = self.db.format_abspath(book_id, new_fmt, index_is_id=True)
                if fmt_path and os.path.exists(fmt_path):
                    with open(fmt_path, "rb+") as stream:
                        set_metadata(stream, mi, stream_type=new_fmt)
                    logging.info(f"[CONVERT] Metadata written to {new_fmt.upper()} for book {book_id}")
                else:
                    logging.warning(f"[CONVERT] Cannot find converted file path for book {book_id} fmt {new_fmt}")
        except Exception:
            logging.error(f"[CONVERT] Failed to write metadata after conversion for book {book['id']}")
            logging.error(traceback.format_exc())

        self.add_msg(user_id, "success", _(u"[%s]文件格式转换成功" % service_item))
        # 清理临时文件
        os.remove(new_path)
