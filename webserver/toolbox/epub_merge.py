# -*- coding: utf-8 -*-
"""EPUB 合集工具入口（Toolbox 5 件套之一）。

与 `merge_formats_tool`（跨书复制格式文件）不同，本工具做内容级 N→1 合并：
多本 EPUB 的正文按指定顺序拼接为一本新书入库，原书默认保留。

流程骨架抄 `text_replace.py`（参数前置校验 + task_id=None 守卫 +
单任务锁 `acquired` 标记释放），多本加权进度抄 `epub_beautify.py` 的 `_pct`，
文件校验与入库抄 `utils/book_utils.py`（`get_book_file` 直接调用，
`import_as_new_book` 为 N 源改写于 `_import_merged_book`）。
"""
import io
import logging
import os
import re
import threading
import time
import traceback
import uuid
from typing import Optional

from calibre.ebooks.metadata.book.base import Metadata

from webserver import utils
from webserver.i18n import _
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.toolbox.base_tool import BaseTool

from webserver.toolbox.utils import book_utils
from webserver.toolbox import epub_merge_lib

_TITLE_MAX = 100
_DESCRIPTION_MAX = 50000
_PREVIEW_TEXT_MAX = 200000  # 简介预填上限（抄 text_replace PREVIEW_LIMIT 思路）
_COVER_MAX_BYTES = 3 * 1024 * 1024
_COVER_ALLOWED_EXT = (".jpg", ".jpeg", ".png", ".webp")
_COVER_TOKEN_RE = re.compile(r"^[a-f0-9]{16}$")
# 上传封面惰性回收：仅在 merge 成功读取时删除，用户上传后放弃的残留
# 靠这里兜底（工具根目录不随任务清理）
_COVER_GC_SECONDS = 24 * 3600

# analyze 告警码 → 本地化文案（lib 只回码，边界翻译；catalog 缺翻译时回退中文）
_WARN_MESSAGES = {
    epub_merge_lib.WARN_NO_NCX: "无 NCX 目录，合并时改用 EPUB3 导航 / spine 顺序兜底",
    epub_merge_lib.WARN_NO_SPINE: "未定位到正文条目",
    epub_merge_lib.WARN_ENCRYPTED_ASSETS: "含字体混淆资源，合并时将剔除",
}


def _ordered_unique(values) -> list:
    """strip 去空保序去重（实现下沉 lib，便于 standalone 单测）。"""
    return epub_merge_lib.ordered_unique(values)


def _default_title(titles: list) -> str:
    """默认合集标题（实现下沉 lib）。"""
    return epub_merge_lib.default_merge_title(titles, _TITLE_MAX)


class EpubMergeTool(BaseTool):
    """多本 EPUB 内容合并为一本新书。"""

    service_item_name = "EPUB合并"

    _run_lock = threading.Lock()
    # 任务/取消状态锁：request_cancel 的“判断当前任务 + 置位”与 merge 的
    # “登记新任务 + 清事件”必须原子，否则迟到的取消会误伤下一个任务
    _state_lock = threading.Lock()
    _active_task_id: Optional[int] = None
    _last_task_id: Optional[int] = None
    # 取消信号：handler 置位、合并线程每本开始前检查
    _cancel_event = threading.Event()
    # preview 的 EPUB 摘要缓存（仅分析结果，不缓存 calibre 元数据）：
    # 以 (路径, mtime_ns, size) 失效，避免每次选书变更重复解压小条目
    _analyze_cache = {}
    _analyze_cache_lock = threading.Lock()
    _ANALYZE_CACHE_MAX = 256

    @classmethod
    def request_cancel(cls) -> bool:
        """请求取消当前合并任务（无任务时返回 False）。

        用 _state_lock 把“读取当前任务 + 置位”与 merge 的任务切换串行化：
        旧任务收尾时迟到的取消不会落到下一个任务上。
        """
        with cls._state_lock:
            if cls._active_task_id is None:
                return False
            cls._cancel_event.set()
            return True

    @staticmethod
    def info() -> dict:
        return {
            "tool_id": "epub_merge",
            "name": "EPUB合并",
            "description": "将多本 EPUB 按指定顺序合并为一本新书（目录拼接、资源去重；"
                           "已有合集会按内部子书展开，支持子书级排序），原书默认保留",
            "revision": "0.3.0",
            "author": "黏菌",
            "publish_date": "2026-09-04",
        }

    @classmethod
    def is_running(cls) -> bool:
        task = cls.get_last_task()
        return bool(task and task.get("status") == BackgroundTask.STATUS_RUNNING)

    @classmethod
    def get_last_task(cls) -> Optional[dict]:
        if cls._last_task_id is None:
            return None
        return BackgroundService().get_task(cls._last_task_id)

    # ------------------------------------------------------------ 参数校验

    @staticmethod
    def _normalize_ids(book_ids) -> list:
        """校验并归一化 ID 列表（2–`MERGE_MAX_BOOKS` 本整数，无重复；逻辑在 lib）。"""
        try:
            return epub_merge_lib.normalize_book_ids(book_ids)
        except ValueError as err:
            raise RuntimeError(_(str(err))) from None

    @staticmethod
    def _normalize_items(items, max_books=None) -> list:
        """校验并归一化有序条目 `[{book_id, part}]`（逻辑在 lib）。"""
        try:
            return epub_merge_lib.normalize_merge_items(
                items, max_books=max_books)
        except ValueError as err:
            raise RuntimeError(_(str(err))) from None

    def _analyze_cached(self, epub_path: str) -> dict:
        """analyze_epub(lite) 带缓存（以文件 mtime/size 失效）。"""
        try:
            st = os.stat(epub_path)
            key = (epub_path, st.st_mtime_ns, st.st_size)
        except OSError:
            return epub_merge_lib.analyze_epub(epub_path, lite=True)
        with EpubMergeTool._analyze_cache_lock:
            hit = EpubMergeTool._analyze_cache.get(key)
        if hit is not None:
            return hit
        info = epub_merge_lib.analyze_epub(epub_path, lite=True)
        with EpubMergeTool._analyze_cache_lock:
            if len(EpubMergeTool._analyze_cache) >= EpubMergeTool._ANALYZE_CACHE_MAX:
                EpubMergeTool._analyze_cache.clear()
            EpubMergeTool._analyze_cache[key] = info
        return info

    # ---------------------------------------------------------------- 预览

    def _load_book_summary(self, book_id: int, with_spine_files: bool = False) -> dict:
        """单本摘要（封面/元数据/EPUB 解析），失败抛 RuntimeError（调用方隔离）。

        解析走 lite 模式（仅解压 container/OPF/NCX 小条目）且直接传路径：
        preview 在请求线程内同步执行，既不能全量解压、也不该把整本读进内存。
        `with_spine_files=True` 时额外带 `spine_files`（子书级预览统计用，
        旧 preview 响应不带，避免无谓放大载荷）。
        """
        epub_path = book_utils.get_book_file(self, book_id, "EPUB")
        info = self._analyze_cached(epub_path)

        mi = self.get_book_metadata(book_id)
        title = utils.super_strip(mi.title or info["title"] or "")
        authors = _ordered_unique(list(mi.authors or []) or info["authors"])
        isbns = _ordered_unique(
            ([mi.isbn] if getattr(mi, "isbn", "") else []) + info["isbns"])

        summary = {
            "book_id": book_id,
            "title": title,
            "authors": authors,
            "isbns": isbns,
            "tags": _ordered_unique(list(mi.tags or [])),
            "publisher": utils.super_strip(mi.publisher or ""),
            "languages": list(mi.languages or []) or info["languages"],
            "comments": mi.comments or "",
            "spine_count": info["spine_count"],
            "toc_count": info["toc_count"],
            "size": info["size"],
            # 封面只判有无（mi.has_cover 由 calibre 元数据带出），不取整包字节：
            # preview 在请求线程同步跑，20 本整封面读入纯属浪费
            "has_cover": bool(getattr(mi, "has_cover", False)),
            "error": None,
            # 告警码在此翻译（lib 不依赖 i18n；未知码原样透出）
            "warnings": [_(_WARN_MESSAGES.get(w, w)) for w in info["warnings"]],
            # 合集识别结果（新产物 marker / 旧产物 NCX 启发式）；普通书为 None
            "merged": info.get("merged"),
        }
        if with_spine_files:
            summary["spine_files"] = list(info.get("spine_files") or [])
        return summary

    @staticmethod
    def _expand_preview_books(ok_books: list) -> tuple:
        """按合集展开预览默认标题/简介（逻辑下沉 lib，便于 standalone 单测）。"""
        return epub_merge_lib.expand_preview_books(ok_books)

    @AsyncService.register_function
    def preview(self, book_ids: list) -> dict:
        """同步返回每本摘要 + 合集默认值（标题/作者/ISBN/标签/简介），供前端确认排序。

        单本失败只标该项 `error`，不中断整体（抄 beautify 批量隔离）。
        """
        ids = self._normalize_ids(book_ids)
        books = []
        for bid in ids:
            try:
                books.append(self._load_book_summary(bid))
            except Exception as err:
                # 单本隔离：analyze_epub 抛 ValueError、db/封面读取抛各自异常，
                # 一本坏书不得拖垮整个 preview
                logging.error("[EpubMergeTool] Preview failed for book_id=%s: %s", bid, err)
                books.append({"book_id": bid, "error": str(err)})

        ok_books = [b for b in books if not b.get("error")]
        titles, description_items, merged_sources, expanded_count = \
            self._expand_preview_books(ok_books)
        default_title = _default_title(titles)
        authors_union = _ordered_unique([a for b in ok_books for a in b["authors"]])
        isbns_union = _ordered_unique([i for b in ok_books for i in b["isbns"]])
        tags_union = _ordered_unique([t for b in ok_books for t in b["tags"]])
        publisher_default = next((b["publisher"] for b in ok_books if b["publisher"]), "")
        language_default = next(
            (lang for b in ok_books for lang in b["languages"]), "zho")

        description = epub_merge_lib.compose_description(
            description_items, isbns_union)
        truncated = False
        if len(description) > _PREVIEW_TEXT_MAX:
            description = description[:_PREVIEW_TEXT_MAX]
            truncated = True

        return {
            "books": books,
            "default_title": default_title,
            "authors_union": authors_union,
            "isbns_union": isbns_union,
            "tags_union": tags_union,
            "publisher_default": publisher_default,
            "language_default": language_default,
            "description_default": description,
            "truncated": truncated,
            # 合集展开后的实际输出卷数；超过上限时前端禁用合并
            "expanded_count": expanded_count,
            "expanded_overflow": expanded_count > epub_merge_lib.MERGE_MAX_BOOKS,
            "merged_sources": merged_sources,
            # 可选书数上限随响应下发，前端不再另写一份数字（改上限只动 lib 常量）
            "max_books": epub_merge_lib.MERGE_MAX_BOOKS,
            "max_expanded_books": epub_merge_lib.MERGE_MAX_BOOKS,
            # 自动展开的显示上限：超过后保持整本项，避免一次预览展开出几万行
            "max_preview_items": epub_merge_lib.MERGE_PREVIEW_MAX_ITEMS,
        }

    @AsyncService.register_function
    def preview_items(self, items: list) -> dict:
        """按显式有序条目返回预览（子书级顺序/子集，0.3.0 新前端入口）。

        `items` 为 `[{book_id, part}]`：part 空=整本，非空=合集子书前缀。
        默认标题/简介按条目顺序生成；`partial_sources` 供前端禁用删源开关。
        """
        norm = self._normalize_items(
            items, max_books=epub_merge_lib.MERGE_PREVIEW_MAX_ITEMS)
        summaries = {}
        books = []
        seen = set()
        for item in norm:
            bid = item["book_id"]
            if bid in seen:
                continue
            seen.add(bid)
            try:
                summary = self._load_book_summary(bid, with_spine_files=True)
            except Exception as err:
                logging.error(
                    "[EpubMergeTool] Preview items failed for book_id=%s: %s",
                    bid, err)
                books.append({"book_id": bid, "error": str(err)})
                continue
            summaries[bid] = summary
            # 旧字段 shape 保持一致；spine_files 仅内部用，不回传
            books.append({k: v for k, v in summary.items()
                          if k != "spine_files"})

        ok_books = [summaries[bid] for bid in summaries]
        built = epub_merge_lib.build_items_preview(ok_books, norm)
        for row in built["items"]:
            if row.get("error"):
                row["error"] = _(row["error"])

        default_title = _default_title(built["titles"])
        authors_union = _ordered_unique([a for b in ok_books for a in b["authors"]])
        isbns_union = _ordered_unique([i for b in ok_books for i in b["isbns"]])
        tags_union = _ordered_unique([t for b in ok_books for t in b["tags"]])
        publisher_default = next((b["publisher"] for b in ok_books if b["publisher"]), "")
        language_default = next(
            (lang for b in ok_books for lang in b["languages"]), "zho")

        description = epub_merge_lib.compose_description(
            built["description_items"], isbns_union)
        truncated = False
        if len(description) > _PREVIEW_TEXT_MAX:
            description = description[:_PREVIEW_TEXT_MAX]
            truncated = True

        return {
            "books": books,
            "items": built["items"],
            "default_title": default_title,
            "authors_union": authors_union,
            "isbns_union": isbns_union,
            "tags_union": tags_union,
            "publisher_default": publisher_default,
            "language_default": language_default,
            "description_default": description,
            "truncated": truncated,
            # 合集展开后的实际输出卷数；超过上限时前端禁用合并
            "expanded_count": built["expanded_count"],
            "expanded_overflow": (
                built["expanded_count"] > epub_merge_lib.MERGE_MAX_BOOKS),
            "merged_sources": built["merged_sources"],
            "partial_sources": built["partial_sources"],
            # 可选书数上限随响应下发，前端不再另写一份数字（改上限只动 lib 常量）
            "max_books": epub_merge_lib.MERGE_MAX_BOOKS,
            "max_expanded_books": epub_merge_lib.MERGE_MAX_BOOKS,
            # 自动展开的显示上限：超过后保持整本项，避免一次预览展开出几万行
            "max_preview_items": epub_merge_lib.MERGE_PREVIEW_MAX_ITEMS,
        }

    @AsyncService.register_function
    def validate_merge_items(self, items: list) -> tuple:
        """同步预检 items，返回 ((code, msg) | None, partial_titles)。

        - 第一项非空：part 前缀在源里找不到 / 源不是合集（结构变化）；
        - `partial_titles`：只保留部分子书的合集标题（delete_source 守卫）。
        走 preview 的 analyze 缓存，正常流程零额外解压；任何读取/识别失败
        都返回 (None, [])，由后台 merge 阶段再按实际文件兜底校验。
        装饰 register_function 以复用 AsyncService 的 db/session 注入
        （handler 里的裸实例没有 setup 过，直接调 book_utils 会拿不到 db）。
        """
        try:
            norm = epub_merge_lib.normalize_merge_items(items)
        except ValueError:
            return None, []
        merged_by_id = {}
        titles = {}
        seen = set()
        for item in norm:
            bid = item["book_id"]
            if bid in seen:
                continue
            seen.add(bid)
            try:
                epub_path = book_utils.get_book_file(self, bid, "EPUB")
                info = self._analyze_cached(epub_path)
            except Exception as err:
                logging.warning(
                    "[EpubMergeTool] Items precheck skipped book_id=%s: %s",
                    bid, err)
                return None, []
            merged = info.get("merged")
            if merged and merged.get("books"):
                merged_by_id[bid] = merged
            titles[bid] = info.get("title") or ("ID=%d" % bid)
        for item in norm:
            if not item["part"]:
                continue
            merged = merged_by_id.get(item["book_id"]) or {}
            leaves = merged.get("books") or []
            name = titles.get(item["book_id"], "")
            if len(leaves) < 2:
                msg = _("书籍 [%s] 不是可展开的合集，无法选择子书") % name
                return ("epub_merge.part_invalid", msg), []
            want = item["part"].lower()
            if not any((b.get("prefix") or "").lower() == want for b in leaves):
                msg = _("合集 [%s] 的结构已变化，请重新预览后再合并") % name
                return ("epub_merge.part_stale", msg), []
        partial = [titles[bid] for bid in
                   epub_merge_lib.partial_merged_book_ids(merged_by_id, norm)]
        return None, partial

    # ------------------------------------------------------------ 封面上传

    def _cover_token_path(self, token: str) -> str:
        """token 转文件路径（格式非法或不存在抛 ValueError，防穿越）。"""
        if not token or not _COVER_TOKEN_RE.match(token):
            raise ValueError(_("封面 token 非法"))
        path = os.path.join(self.get_work_dir(""), "cover_%s.jpg" % token)
        if not os.path.isfile(path):
            raise ValueError(_("封面已过期，请重新上传"))
        return path

    def _gc_cover_uploads(self) -> None:
        """清理超过 `_COVER_GC_SECONDS` 的历史上传封面（失败静默，不阻塞上传）。"""
        try:
            now = time.time()
            work_dir = self.get_work_dir("")
            for name in os.listdir(work_dir):
                if not (name.startswith("cover_") and name.endswith(".jpg")):
                    continue
                path = os.path.join(work_dir, name)
                try:
                    if now - os.path.getmtime(path) > _COVER_GC_SECONDS:
                        os.remove(path)
                except OSError:
                    continue
        except OSError as err:
            logging.warning("[EpubMergeTool] Cover GC failed: %s", err)

    @staticmethod
    def _encode_cover_jpeg(img) -> tuple:
        """PIL RGB 图 → (jpeg bytes, width, height)，宽>1080 等比缩小。"""
        from PIL import Image
        w, h = img.size
        if w > 1080:
            img = img.resize((1080, max(1, int(h * 1080 / w))), Image.LANCZOS)
            w, h = img.size
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85, optimize=True)
        return buf.getvalue(), w, h

    def save_cover_upload(self, data: bytes, filename: str) -> dict:
        """保存自定义封面：PIL 统一重编码为 JPEG（宽>1080 等比缩小）。

        校验思路抄 `EpubBeautifyTool.save_bg_image`；token 一次性使用，
        merge 成功读取后删除，上传后放弃的残留由 `_gc_cover_uploads` 回收。
        :raises ValueError: 格式/大小不合法或图片无法解析。
        """
        ext = os.path.splitext(filename or "")[1].lower()
        if ext not in _COVER_ALLOWED_EXT:
            raise ValueError(_("封面仅支持 jpg / png / webp 格式"))
        if len(data) > _COVER_MAX_BYTES:
            raise ValueError(_("封面不能超过 3MB"))
        try:
            from PIL import Image
        except ImportError as err:
            raise RuntimeError(_("服务器缺少图像处理组件(PIL)，无法处理封面")) from err
        try:
            img = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception as err:
            # 截断文件抛 OSError、超大像素抛 DecompressionBombError 等，统一转业务错误
            raise ValueError(_("封面图片无法解析：%s") % err) from err
        jpeg, w, h = self._encode_cover_jpeg(img)
        token = uuid.uuid4().hex[:16]
        out = os.path.join(self.get_work_dir(""), "cover_%s.jpg" % token)
        self._gc_cover_uploads()
        with open(out, "wb") as f:
            f.write(jpeg)
        return {"token": token, "width": w, "height": h}

    def _normalize_cover(self, raw: bytes, ext: str) -> tuple:
        """库内/内嵌封面统一重编码为 JPEG；PIL 缺失或解析失败时原样返回。"""
        if not raw:
            return None, None
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            jpeg, _w, _h = self._encode_cover_jpeg(img)
            return "jpg", jpeg
        except Exception as err:
            logging.warning("[EpubMergeTool] Normalize cover skipped: %s", err)
            return (ext or "jpg").lower(), raw

    def _embedded_cover(self, bid: int) -> tuple:
        """读源书 EPUB 内嵌封面（传路径，只解压候选条目）。失败返回 (None, None)。"""
        try:
            epub_path = book_utils.get_book_file(self, bid, "EPUB")
            return epub_merge_lib.extract_cover(epub_path)
        except Exception as err:
            logging.error("[EpubMergeTool] Embedded cover failed: %s", err)
            return None, None

    def _first_available_cover(self, book_ids: list) -> tuple:
        """按合并顺序找第一本有封面的书（库封面 → 内嵌封面）。"""
        for bid in book_ids:
            try:
                raw = self.api.calibre.cover(bid)
            except Exception as err:
                logging.warning("[EpubMergeTool] Library cover failed: %s", err)
                raw = None
            if raw:
                return raw, "jpg"
            raw, ext = self._embedded_cover(bid)
            if raw:
                logging.info("[EpubMergeTool] Cover fallback to embedded: book_id=%d", bid)
                return raw, ext
        return None, None

    def _collect_book_covers(self, book_ids: list, limit: int = 9) -> list:
        """收集前 N 本源书封面原始字节（拼图封面用）。"""
        out = []
        for bid in book_ids[:limit]:
            try:
                raw = self.api.calibre.cover(bid)
            except Exception as err:
                logging.warning("[EpubMergeTool] Grid cover failed: %s", err)
                raw = None
            if not raw:
                raw, _ext = self._embedded_cover(bid)
            if raw:
                out.append(raw)
        return out

    def _make_cover_grid(self, images: list):
        """前 9 张封面拼图 → ("jpg", bytes)；无图/PIL 缺失返回 None（实现在 lib）。"""
        data = epub_merge_lib.make_cover_grid(images or [])
        return ("jpg", data) if data else None

    def _resolve_cover(self, cover: dict, book_ids: list) -> tuple:
        """决议封面字节。返回 ((ext, data) | None, warning | None)。

        - first：按合并顺序取第一本有封面的书（库封面优先，内嵌兜底）；
        - book:<id>：指定源书，非法 ID / 不在列表给业务错误；
        - upload:<token>：上传图，token 失效降级为无封面（封面可选，不阻断合并）；
        - grid：前 9 本封面拼图，PIL 不可用/无图时降级 first。
        库内封面与内嵌封面统一重编码 JPEG（PIL 不可用时原样）。
        """
        if not cover:
            return None, None
        ctype = (cover.get("type") or "first").strip()
        try:
            if ctype == "first":
                raw, ext = self._first_available_cover(book_ids)
                if not raw:
                    return None, _("所选书籍无封面，已使用无封面继续")
            elif ctype.startswith("book:"):
                try:
                    bid = int(ctype.split(":", 1)[1])
                except (TypeError, ValueError):
                    raise ValueError(_("封面来源书籍 ID 非法：%s") % ctype) from None
                if bid not in book_ids:
                    raise ValueError(_("封面来源书籍不在合并列表中"))
                raw = self.api.calibre.cover(bid)
                ext = "jpg"
                if not raw:
                    raw, ext = self._embedded_cover(bid)
                if not raw:
                    return None, _("所选书籍无封面，已使用无封面继续")
            elif ctype.startswith("upload:"):
                token = ctype.split(":", 1)[1]
                try:
                    path = self._cover_token_path(token)
                    with open(path, "rb") as f:
                        raw = f.read()
                except ValueError as err:
                    # 封面可选：过期/非法 token 不应让已进行的合并失败
                    logging.warning("[EpubMergeTool] Cover upload unavailable: %s", err)
                    return None, _("封面已过期或无效，已使用无封面继续")
                # 上传时已统一重编码 JPEG，直接使用
                return ("jpg", raw), None
            elif ctype == "grid":
                grid = self._make_cover_grid(self._collect_book_covers(book_ids))
                if grid:
                    return grid, None
                raw, ext = self._first_available_cover(book_ids)
                if not raw:
                    return None, _("所选书籍无封面，已使用无封面继续")
            else:
                raise ValueError(_("封面类型未知：%s") % ctype)
        except ValueError:
            raise
        except Exception as err:
            logging.error("[EpubMergeTool] Resolve cover failed: %s", err)
            return None, _("封面读取失败，已使用无封面继续")
        return self._normalize_cover(raw, ext), None

    def _delete_cover_upload(self, cover: dict) -> None:
        """入库成功后删除本次使用的一次性上传封面（失败静默，残留由 GC 回收）。"""
        ctype = (cover or {}).get("type") or ""
        if not ctype.startswith("upload:"):
            return
        try:
            path = self._cover_token_path(ctype.split(":", 1)[1])
        except ValueError:
            return
        try:
            os.remove(path)
        except OSError as err:
            logging.warning("[EpubMergeTool] Remove cover upload failed: %s", err)

    # ---------------------------------------------------------------- 合并

    def _import_merged_book(self, out_path: str, title: str, authors: list,
                            tags: list, publisher: str, language: str,
                            description: str, isbns: list, cover_data,
                            user_id: int) -> int:
        """以新书身份入库（N 源版 import_as_new_book：全字段外部给定）。"""
        mi = Metadata(title, authors)
        mi.title_sort = utils.get_title_sort(mi.title)
        mi.tags = tags
        if publisher:
            mi.publisher = publisher
        mi.comments = description
        mi.languages = [language] if language else ["zho"]
        if isbns:
            mi.isbn = isbns[0]
            # 全量 ISBN 落入 identifiers（isbn/isbn13），不再只保留首个
            identifiers = dict(getattr(mi, "identifiers", None) or {})
            for value in isbns:
                cleaned = value.replace("-", "").replace(" ", "")
                if len(cleaned) == 13 and cleaned.isdigit():
                    identifiers.setdefault("isbn13", value)
                elif len(cleaned) == 10 and cleaned.isdigit():
                    identifiers.setdefault("isbn", value)
            if identifiers:
                mi.identifiers = identifiers
        if cover_data:
            ext = (cover_data[0] or "jpg").lower()
            mi.cover_data = ("jpeg" if ext in ("jpg", "jpeg") else ext, cover_data[1])
        new_book_id = self.api.calibre.import_book(mi, [out_path])
        if new_book_id is None:
            raise RuntimeError(_("导入合集失败：%s") % title)
        try:
            self.api.db.create_item(new_book_id, user_id)
        except Exception as err:
            logging.error(
                "[EpubMergeTool] Failed to create Item for book_id=%s: %s",
                new_book_id, err)
        return new_book_id

    @AsyncService.register_service
    def merge(self, book_ids: list, title: str, authors: list,
              options: Optional[dict], user_id: int,
              items: Optional[list] = None) -> None:
        """后台合并并入库（单任务锁 + 加权进度 + 完成通知）。

        `items` 为显式有序条目 `[{book_id, part}]`（0.3.0，优先于 book_ids）；
        缺省时按旧前端 `book_ids` 行为整本识别/展开。
        """
        acquired = EpubMergeTool._run_lock.acquire(blocking=False)
        if not acquired:
            # 抄 beautify P3/P4：抢锁失败落一条失败任务给前端终止态（否则抢跑方
            # 要么永远轮询不到任务、要么轮询到别人正在跑的任务）；但仅在无在跑
            # 任务时才更新 _last_task_id，防覆盖在跑任务的轮询句柄
            logging.warning("[EpubMergeTool] Already running [uid:%d]", user_id)
            skip_task_id = self.create_task(progress_data={"status": "failed"})
            self.complete_task(
                skip_task_id,
                error_message=_("已有 EPUB 合并任务正在执行，请等待完成后再试"))
            # 仅在无在跑任务可轮询时才落 skip id，避免覆盖在跑任务的轮询句柄
            # （抄 EpubBeautifyTool P3 守卫；否则 A 的合并跑着时 B 触发一次抢锁，
            # A 前端会跳失败态而后台仍在跑）
            if not EpubMergeTool.is_running():
                EpubMergeTool._last_task_id = skip_task_id
            return

        task_id = None
        error_message = None
        work_dir = None
        new_book_id = None
        options = options or {}

        try:
            # 任务先建：参数校验失败也落一条失败任务，前端轮询拿到终止态，
            # 不会读到上一个任务的 completed 而误报「合并成功」
            task_id = self.create_task(progress_data={"status": "starting"})
            EpubMergeTool._last_task_id = task_id
            # 与 request_cancel 串行：登记本任务后才清旧取消信号，
            # 旧任务收尾时迟到的取消不会带进本任务
            with EpubMergeTool._state_lock:
                EpubMergeTool._active_task_id = task_id
                EpubMergeTool._cancel_event.clear()

            if items is not None:
                norm_items = self._normalize_items(items)
                ids = []
                for item in norm_items:
                    if item["book_id"] not in ids:
                        ids.append(item["book_id"])
            else:
                ids = self._normalize_ids(book_ids)
                norm_items = [{"book_id": bid, "part": None} for bid in ids]
            title = utils.super_strip(title or "")[:_TITLE_MAX]
            if not title:
                raise RuntimeError(_("请填写合集标题"))
            authors = _ordered_unique(authors)
            description = (options.get("description") or "")[:_DESCRIPTION_MAX]
            isbns = _ordered_unique(options.get("isbns"))
            # ISBN 弱校验 warn 不阻断：疑似有误的照常入库，仅记日志并在成功
            # 消息里提醒（校验函数见 epub_merge_lib.is_valid_isbn）
            invalid_isbns = [i for i in isbns if not epub_merge_lib.is_valid_isbn(i)]
            if invalid_isbns:
                logging.warning(
                    "[EpubMergeTool] Suspicious ISBNs (kept, non-blocking): %s",
                    invalid_isbns)
            tags = _ordered_unique(options.get("tags"))
            publisher = utils.super_strip(options.get("publisher") or "")
            language = (options.get("language") or "").strip() or "zho"
            divider = epub_merge_lib.coerce_bool(options.get("divider"), True)
            delete_source = epub_merge_lib.coerce_bool(options.get("delete_source"), False)

            total = len(ids)
            seg = 70.0 / total
            path_by_id = {}
            title_by_id = {}
            merged_by_id = {}
            loaded_bytes = 0
            for idx, bid in enumerate(ids):
                if EpubMergeTool._cancel_event.is_set():
                    raise epub_merge_lib.MergeCancelled(_("任务已取消"))
                base = idx * seg
                self.update_task_progress(
                    task_id, int(base + seg * 0.1),
                    {"status": "running", "stage": "loading",
                     "book_index": idx + 1, "book_total": total, "book_id": bid})
                epub_path = book_utils.get_book_file(self, bid, "EPUB")
                # 只传路径不读内容：lib 逐本按需读取，峰值内存与源书总大小解耦
                try:
                    loaded_bytes += os.path.getsize(epub_path)
                except OSError as err:
                    raise RuntimeError(
                        _("EPUB 源文件不可读：%s") % err) from err
                # 加载期逐本累计校验：比 lib 在合并前的总体检查更早失败
                if loaded_bytes > epub_merge_lib.MERGE_MAX_INPUT_TOTAL:
                    raise RuntimeError(
                        _("合集源文件总体积超过上限（2GB），请减少本数或分批合并"))
                mi = self.get_book_metadata(bid)
                book_title = utils.super_strip(mi.title or "")
                if not book_title:
                    raise RuntimeError(_("书籍不存在或标题为空：ID=%d") % bid)
                # 合集识别：preview 已分析过时直接命中缓存；展开数用于提前
                # 拦截「选 2 本、展开后 400 本」的情况，并让进度总数准确
                try:
                    info = self._analyze_cached(epub_path)
                except Exception as err:
                    raise RuntimeError(
                        _("书籍 [%s] 解析失败：%s") % (book_title, err)) from err
                merged = info.get("merged")
                if merged and merged.get("books"):
                    merged_by_id[bid] = merged
                path_by_id[bid] = epub_path
                title_by_id[bid] = book_title
                self.update_task_progress(
                    task_id, int(base + seg * 0.9),
                    {"status": "running", "stage": "loading",
                     "book_index": idx + 1, "book_total": total, "book_id": bid})

            # 输出卷数按条目算：part 条目 1 卷，整本合集按其叶子数展开
            expanded_total = 0
            for item in norm_items:
                merged = merged_by_id.get(item["book_id"])
                if item["part"]:
                    expanded_total += 1
                else:
                    expanded_total += (len(merged["books"]) if merged else 1)
            if expanded_total > epub_merge_lib.MERGE_MAX_BOOKS:
                raise RuntimeError(
                    _("合集展开后共 %d 本，超过单次 %d 本上限，请减少选择")
                    % (expanded_total, epub_merge_lib.MERGE_MAX_BOOKS))

            # 部分保留 + 删源 = 不可恢复的数据丢失：启动合并前硬拒（前端也会
            # 按 preview.partial_sources 禁用开关，这里兜底裸 API 调用）
            if delete_source:
                partial_ids = epub_merge_lib.partial_merged_book_ids(
                    merged_by_id, norm_items)
                if partial_ids:
                    names = "、".join(
                        title_by_id.get(i) or ("ID=%d" % i)
                        for i in partial_ids)
                    raise RuntimeError(
                        _("以下合集只保留了部分子书，不能删除源合集：%s") % names)

            inputs = [{"path": path_by_id[item["book_id"]],
                       "title": title_by_id[item["book_id"]],
                       "part": item["part"]} for item in norm_items]

            self.update_task_progress(task_id, 72, {"status": "running", "stage": "cover"})
            cover_data, cover_warning = self._resolve_cover(options.get("cover"), ids)

            self.update_task_progress(task_id, 75, {"status": "running", "stage": "merging"})
            work_dir = self.get_work_dir("-".join(str(i) for i in ids))
            out_path = os.path.join(work_dir, "merged_%d.epub" % int(time.time()))

            def _on_book(book_index, book_total):
                # 75→84 按本细分（此前 75→85 一跳，大书期间进度条长时间不动）；
                # 封顶 84：85 留给 validating，若这里封到 89，最后一本处理完后
                # validating 又设 85，进度条会肉眼可见地倒退
                pct = 75 + int(15.0 * (book_index - 1) / max(1, book_total))
                self.update_task_progress(
                    task_id, min(pct, 84),
                    {"status": "running", "stage": "merging",
                     "book_index": book_index, "book_total": book_total})

            # out_path 模式：lib 直接把合并结果流式写入文件（不在内存里拼整包）
            epub_merge_lib.merge_epubs(
                inputs,
                {"title": title, "authors": authors, "languages": [language],
                 "tags": tags, "description": description, "publisher": publisher},
                {"divider": divider,
                 "out_path": out_path,
                 "progress_cb": _on_book,
                 "cancel_event": EpubMergeTool._cancel_event,
                 "cover": ({"data": cover_data[1], "ext": cover_data[0]}
                           if cover_data else None)})
            self.update_task_progress(task_id, 85, {"status": "running", "stage": "validating"})
            epub_merge_lib.validate_output(out_path)

            self.update_task_progress(task_id, 90, {"status": "running", "stage": "saving"})
            new_book_id = self._import_merged_book(
                out_path, title, authors, tags, publisher, language,
                description, isbns, cover_data, user_id)
            self._delete_cover_upload(options.get("cover"))
            logging.info(
                "[EpubMergeTool] Merged %d sources (%d volumes after expand) "
                "-> new book_id=%d [%s] [uid:%d]",
                total, expanded_total, new_book_id, title, user_id)
            self.cleanup_work_dir(work_dir)
            work_dir = None

            extra = ""
            if invalid_isbns:
                extra += _("（以下 ISBN 疑似有误，仅提醒未阻断：%s）") % "、".join(invalid_isbns)
            if cover_warning:
                extra += "（%s）" % cover_warning
            if delete_source:
                failed = []
                for sid in ids:
                    try:
                        self.api.calibre.delete_book(sid)
                    except Exception as err:
                        failed.append(sid)
                        logging.error(
                            "[EpubMergeTool] Delete source failed book_id=%d: %s", sid, err)
                if failed:
                    extra += _("（源书删除失败：%s）") % "、".join(str(i) for i in failed)

            self.add_msg(user_id, "success", _("合集 [%s] 生成成功！%s") % (title, extra))

        except epub_merge_lib.MergeCancelled:
            error_message = _("任务已取消")
            logging.info("[EpubMergeTool] Cancelled by user [uid:%d]", user_id)
            try:
                self.add_msg(user_id, "info", _("合集任务已取消"))
            except Exception:
                pass
        except Exception as err:
            error_message = str(err)
            logging.error("[EpubMergeTool] Unexpected error [uid:%d]: %s", user_id, err)
            logging.error(traceback.format_exc())
            try:
                self.add_msg(user_id, "danger", _("合集生成失败：%s") % error_message)
            except Exception:
                pass
        finally:
            if work_dir is not None:
                self.cleanup_work_dir(work_dir)
            if task_id is not None:
                if error_message is None:
                    self.update_task_progress(
                        task_id, 100,
                        {"status": "completed", "new_book_id": new_book_id})
                self.complete_task(task_id, error_message=error_message)
            with EpubMergeTool._state_lock:
                EpubMergeTool._cancel_event.clear()
                EpubMergeTool._active_task_id = None
            if acquired:
                EpubMergeTool._run_lock.release()
