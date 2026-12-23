#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书籍文件的入库前校验与元数据读取，上传/分片上传/扫描导入共用。

校验：DJVU/UVZ/CBZ 只识别容器结构（不解码页面），其它格式由 calibre 读元数据时自行识别。
元数据：常规电子书走 calibre get_metadata；扫描版以文件名编目为底，再合并 calibre 插件
（calibre/plugins 下的 djvu_meta、cbz_meta、uvz_meta）读出的内嵌元数据与封面，插件缺失时自动降级。
"""

import logging
import os
import struct
import zipfile

from webserver.constants import CALIBRE_ERROR_FLAG, SCANNED_DOCUMENT_FORMATS
from webserver.i18n import _
from webserver import utils
from webserver.base.html_sanitize import sanitize_book_comments
from webserver.base.image_helper import ImageHelper

# 与 ZIP 容器类工具一致的条目预算：防御性上限，防炸卷/炸内存
MAX_ARCHIVE_ENTRIES = 10000
# CBZ 图片页认可的扩展名
IMAGE_EXTS = frozenset(("jpg", "jpeg", "png", "webp", "gif", "bmp"))


class InvalidBookFileError(Exception):
    """容器校验失败；message 为可直接展示给用户的说明。"""


def _invalid(message):
    raise InvalidBookFileError(message)


def _read_signature(fpath, size):
    with open(fpath, "rb") as f:
        return f.read(size)


def _analyze_djvu(fpath):
    """IFF FORM 容器：'AT&TFORM' + 大端长度 + 'DJVU'/'DJVM' 子类型，长度须与文件自洽。"""
    header = _read_signature(fpath, 16)
    if len(header) != 16 or header[:8] != b"AT&TFORM" or header[12:16] not in (b"DJVU", b"DJVM"):
        _invalid(_("文件内容不是有效的 DjVu 容器"))
    form_size = struct.unpack(">I", header[8:12])[0]
    # IFF 块按偶数对齐：FORM 长度为奇数时允许文件末尾多一个不计入长度的填充字节
    expected = {form_size + 12, form_size + 13} if form_size % 2 else {form_size + 12}
    if form_size < 4 or os.path.getsize(fpath) not in expected:
        _invalid(_("无效的DjVu文件"))


def _analyze_uvz(fpath):
    """ZIP 容器：校验中央目录与条目预算，不施加图片类限制（内页可能是 PDG 私有格式）。"""
    if not _read_signature(fpath, 4).startswith(b"PK"):
        _invalid(_("文件内容不是有效的 UVZ ZIP 容器"))
    try:
        with zipfile.ZipFile(fpath) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                _invalid(_("UVZ 容器条目数超出预算(%d)") % MAX_ARCHIVE_ENTRIES)
            if not any(not info.is_dir() for info in infos):
                _invalid(_("UVZ 容器为空"))
            if any(info.flag_bits & 0x1 for info in infos):
                _invalid(_("UVZ 容器包含加密条目，无法导入"))
    except InvalidBookFileError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as err:
        logging.info("UVZ container check failed for %s: %s", fpath, err)
        _invalid(_("UVZ 容器已损坏：%s") % err)


def _analyze_cbz(fpath):
    """CBZ（漫画图片 ZIP 包）：ZIP 校验之外，至少要含一张常见扩展名的图片页。"""
    if not _read_signature(fpath, 4).startswith(b"PK"):
        _invalid(_("文件内容不是有效的 CBZ ZIP 容器"))
    try:
        with zipfile.ZipFile(fpath) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                _invalid(_("CBZ 容器条目数超出预算(%d)") % MAX_ARCHIVE_ENTRIES)
            if any(info.flag_bits & 0x1 for info in infos):
                _invalid(_("CBZ 容器包含加密条目，无法导入"))
            if not any(
                not info.is_dir()
                and info.filename.rsplit(".", 1)[-1].lower() in IMAGE_EXTS
                for info in infos
            ):
                _invalid(_("CBZ 容器内未找到图片页"))
    except InvalidBookFileError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as err:
        logging.info("CBZ container check failed for %s: %s", fpath, err)
        _invalid(_("CBZ 容器已损坏：%s") % err)


CONTAINER_VALIDATORS = {"djvu": _analyze_djvu, "uvz": _analyze_uvz, "cbz": _analyze_cbz}


def validate_book_file(fpath, fmt):
    """入库前校验文件确为声称的容器格式，非法抛 InvalidBookFileError；无校验器的格式直接放行。"""
    validator = CONTAINER_VALIDATORS.get((fmt or "").lower().lstrip("."))
    if validator is None:
        return
    try:
        validator(fpath)
    except InvalidBookFileError:
        raise
    except OSError as err:
        _invalid(_("无法读取文件：%s") % err)


def filename_metadata(name):
    """按文件名构造最小 Calibre 元数据。

    标题/作者沿用 TXT 的文件名解析约定（"书名作者：某某"，解析不出作者时置为佚名）。
    """
    from calibre.ebooks.metadata.book.base import Metadata

    stem = os.path.splitext(os.path.basename(name))[0]
    stem = utils.remove_zlibrary_suffix(stem)
    title, author = utils.guess_title_author_from_filename(stem)
    return Metadata(title or stem, [author] if author else [_("佚名")])


def _read_file_metadata(fpath, fmt):
    from calibre.customize.ui import get_file_type_metadata

    try:
        with open(fpath, "rb") as stream:
            mi = get_file_type_metadata(stream, fmt)
    except Exception as err:
        logging.info("%s metadata read failed for %s: %s", fmt.upper(), fpath, err)
        return None
    if mi.title == CALIBRE_ERROR_FLAG:
        return None
    return mi


def read_book_metadata(fpath, fmt, name):
    """读取书籍文件元数据；扫描版以文件名编目为底合并内嵌元数据，读取失败时由调用方按 CALIBRE_ERROR_FLAG 处理。"""
    from calibre.ebooks.metadata.meta import get_metadata

    fmt = (fmt or "").lower().lstrip(".")
    if fmt not in SCANNED_DOCUMENT_FORMATS:
        with open(fpath, "rb") as stream:
            mi = get_metadata(stream, stream_type=fmt, use_libprs_metadata=True)
    else:
        mi = filename_metadata(name)
        file_mi = _read_file_metadata(fpath, fmt)
        if file_mi is not None:
            mi.smart_update(file_mi)
    # 书内封面可能是损坏/截断/calibre 无法解码的图片，入库前统一校验
    mi.cover_data = ImageHelper.sanitize_cover_data(mi.cover_data)
    # 书内元数据的简介是富文本 HTML，入库前统一白名单清洗（防存储型 XSS）
    if getattr(mi, "comments", None):
        mi.comments = sanitize_book_comments(mi.comments)
    return mi


# calibre 内置 FB2MetadataWriter 只写 title/authors/series/tags/publisher/pubdate/comments/cover
# 八项，lang/isbn 只读不写；FB2 规范本身无 rating 字段（rating 留在书库数据库，不落盘）
FB2_NAMESPACES = (
    "http://www.gribuser.ru/xml/fictionbook/2.0",
    "http://www.gribuser.ru/xml/fictionbook/2.1",
)


def _fb2_lang_code(mi):
    """mi.language 是 calibre 规范化语言码（eng/rus 等），FB2 惯用两位 ISO 639-1（en/ru）。"""
    lang = (getattr(mi, "language", "") or "").strip()
    if not lang or lang == "und":
        return None
    from calibre.utils.localization import lang_as_iso639_1

    return lang_as_iso639_1(lang.lower()) or lang


def _fb2_validated_isbn(mi):
    """镜像 fb2 reader 侧 check_isbn 口径：无效 ISBN 不落盘。"""
    from calibre.ebooks.metadata import check_isbn

    return check_isbn(getattr(mi, "isbn", "") or "") or None


def _fb2_inject_fields(stream, lang=None, isbn=None):
    """在 calibre set_metadata 写出的裸 XML fb2 上补写 lang/isbn（stream 需 'rb+' 已写完）。

    位置遵循 FB2 DTD：title-info/lang 在 sequence 之前、publish-info/isbn 在末尾；
    前缀/命名空间保持解析原样（lxml），XML 声明用双引号（部分 fb2 阅读器解析不了
    单引号声明，calibre 自身同款规避）。解析失败静默返回 False——主写入已成功。
    """
    from lxml import etree

    stream.seek(0)
    try:
        root = etree.fromstring(stream.read())
    except etree.XMLSyntaxError:
        logging.info("fb2 supplement skipped: not bare XML (zip-wrapped or corrupt)")
        return False
    doc_ns = next((ns for ns in FB2_NAMESPACES if root.tag == "{%s}FictionBook" % ns), None)
    desc = root.find("{%s}description" % doc_ns) if doc_ns else None
    if desc is None:
        logging.info("fb2 supplement skipped: no FictionBook description")
        return False

    changed = False
    if lang:
        title_info = desc.find("{%s}title-info" % doc_ns)
        if title_info is None:
            title_info = etree.Element("{%s}title-info" % doc_ns)
            desc.insert(0, title_info)
        lang_el = title_info.find("{%s}lang" % doc_ns)
        if lang_el is None:
            lang_el = etree.Element("{%s}lang" % doc_ns)
            sequence = title_info.find("{%s}sequence" % doc_ns)
            if sequence is not None:
                sequence.addprevious(lang_el)
            else:
                title_info.append(lang_el)
        if (lang_el.text or "").strip() != lang:
            lang_el.text = lang
            changed = True
    if isbn:
        publish_info = desc.find("{%s}publish-info" % doc_ns)
        if publish_info is None:
            publish_info = etree.SubElement(desc, "{%s}publish-info" % doc_ns)
        isbn_el = publish_info.find("{%s}isbn" % doc_ns)
        if isbn_el is None:
            isbn_el = etree.SubElement(publish_info, "{%s}isbn" % doc_ns)
        if (isbn_el.text or "").strip() != isbn:
            isbn_el.text = isbn
            changed = True
    if not changed:
        return False
    stream.seek(0)
    stream.truncate()
    stream.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
    stream.write(etree.tostring(root, encoding="utf-8", xml_declaration=False))
    return True


def supplement_fb2_fields(stream, mi):
    """补齐 calibre FB2 writer 缺失的 lang/isbn（在 set_metadata(stream_type='fb2') 之后调用）。

    best-effort：任何失败只记日志返回 False，不影响已完成的 calibre 主写入。
    """
    lang = _fb2_lang_code(mi)
    isbn = _fb2_validated_isbn(mi)
    if not lang and not isbn:
        return False
    try:
        return _fb2_inject_fields(stream, lang=lang, isbn=isbn)
    except Exception as err:
        logging.info("fb2 supplement failed: %s", err)
        return False
