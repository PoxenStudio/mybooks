# -*- coding: utf-8 -*-
"""calibre.db.legacy：LibraryDatabase 读路径门面。

get_data_as_dict 从合成行构建（顺序 = data 行序，sort() 后保持一致）；
搜索走 calibre-server ajax（表达式原样透传）。
datetime 真值语义：行内 UTC 字符串 → gdad 本地时区 aware；get_metadata UTC aware。
"""
import base64
import datetime
import os

from .._shim.categories import composite_value_parts, get_categories
from .._shim.channel import get_channel
from .._shim.datacache import DataCache
from .._shim.fieldmeta import FieldMetadata
from .._shim.prefs import PrefsFacade
from .backend import DB
from .cache import Cache, _series_values as _cache_series_values


def _parse_dt(s):
    if s is None:
        return None
    if isinstance(s, datetime.datetime):
        return s
    try:
        return datetime.datetime.fromisoformat(str(s).replace(" ", "T", 1))
    except ValueError:
        return None


class LibraryDatabase:

    def __init__(self, library_path, *args, **kwargs):
        self.channel = get_channel(library_path)
        self.library_path = self.channel.library
        self.prefs = PrefsFacade(self.channel)
        self.field_metadata = FieldMetadata(self.channel.effective_field_meta())
        self.backend = DB(library_path)
        self.data = DataCache(self.channel)
        self._cache = None
        self.search_restriction = ""

    # ---- new_api ----

    @property
    def new_api(self):
        if self._cache is None:
            self._cache = Cache(self.channel)
        return self._cache

    FIELD_MAP = property(lambda self: self.channel.field_map())

    # ---- get_data_as_dict（get_books 消费契约）----

    def get_data_as_dict(self, prefix=None, authors_as_string=False, ids=None,
                         convert_to_local_tz=True, *args, **kwargs):
        fmap = self.channel.field_map()
        custom = self.channel.custom_field_meta()
        self.data._ensure_rows()
        idx = fmap["id"]
        rows = self.data._rows
        if ids is not None:
            # 真值：ids 原样比较（不做 int 强转；"3" 不匹配 3）
            want = set(ids)
            rows = [r for r in rows if r[idx] in want]
        lib = self.library_path
        base = prefix if prefix is not None else lib
        names_map = self.data._format_names()
        out = []
        for row in rows:
            bid = row[idx]
            path = row[fmap["path"]]
            fmts = sorted(f for f in (row[fmap["formats"]] or "").split(",") if f)
            names = names_map.get(bid, {})
            d = {}
            d["id"] = bid
            d["title"] = row[fmap["title"]]
            d["sort"] = row[fmap["sort"]]
            authors = row[fmap["authors"]]
            authors = ([a.replace("|", ",") for a in authors.split(",")]
                       if authors else ["Unknown"])
            d["authors"] = (" & ".join(authors) if authors_as_string
                            else authors)
            d["author_sort"] = row[fmap["author_sort"]]
            d["publisher"] = row[fmap["publisher"]]
            d["comments"] = row[fmap["comments"]]
            tags = row[fmap["tags"]]
            d["tags"] = ([t.replace("|", ",").strip() for t in tags.split(",")]
                         if tags else [])
            d["series"] = row[fmap["series"]]
            d["series_index"] = row[fmap["series_index"]]
            d["rating"] = row[fmap["rating"]]
            ident = row[fmap["identifiers"]]
            d["identifiers"] = ident or None  # 空串→None（7.6 真值）
            isbn = ""
            for part in (ident or "").split(","):
                if ":" in part and part.split(":", 1)[0] == "isbn":
                    isbn = part.split(":", 1)[1]
            d["isbn"] = isbn
            d["languages"] = row[fmap["languages"]] or None
            conv = _local if convert_to_local_tz else _parse_dt
            d["timestamp"] = conv(_parse_dt(row[fmap["timestamp"]]))
            d["pubdate"] = conv(_parse_dt(row[fmap["pubdate"]]))
            d["last_modified"] = conv(_parse_dt(row[fmap["last_modified"]]))
            d["uuid"] = row[fmap["uuid"]]
            d["size"] = row[fmap["size"]]
            # 真 calibre gdad 的 cover/fmt_* 是**绝对路径**（对拍归一化掩盖了这点，
            # mybooks UniversalBookDownload/Formatter 直接 os.path.isfile 使用）
            cover_abs = os.path.join(base, path, "cover.jpg")
            d["cover"] = cover_abs if row[fmap["cover"]] else None
            rel_paths = []
            for f in fmts:
                name = names.get(f)
                if name:
                    rel_paths.append("%s/%s.%s" % (path, name, f.lower()))
            abs_paths = [os.path.join(base, rel.replace("/", os.sep))
                         for rel in rel_paths]
            d["formats"] = abs_paths
            if fmts:
                d["available_formats"] = fmts
            for f, ab in zip(fmts, abs_paths):
                d["fmt_" + f.lower()] = ab
            # 自定义列：int colnum 键（全部出现，空为 None）；#label_index 跳过
            for key, meta in custom.items():
                if meta.get("colnum") is None:
                    continue
                colnum = int(meta["colnum"])
                val = row[fmap[colnum]]
                if meta.get("datatype") == "datetime":
                    # 真值 gdad 的自定义 datetime 是 datetime 对象（7.6 实测），
                    # 不是 DB 原始字符串（P2-4）
                    val = _parse_dt(val)
                d[colnum] = val
                # 真值：自定义 series 列额外输出 "%d_index" 键（链接表 extra，
                # 如 2.5）；普通自定义列没有该键（P2-2）
                idx_key = "%d_index" % colnum
                if idx_key in fmap:
                    d[idx_key] = row[fmap[idx_key]]
            out.append(d)
        return out

    # ---- Metadata / 同名 ----

    def has_id(self, book_id):
        return self.new_api.has_id(book_id)

    # ---- 统计面（_library_stats 消费；真 calibre legacy 同名方法） ----

    def count(self):
        rows = self.channel.sql("SELECT COUNT(*) FROM books")
        return rows[0][0] if rows else 0

    def all_ids(self):
        return tuple(self.new_api.all_book_ids())

    def is_empty(self):
        return not self.new_api.all_book_ids()

    def _names(self, table, column="name"):
        try:
            return [r[0] for r in self.channel.sql(
                "SELECT %s FROM %s ORDER BY %s" % (column, table, column))]
        except Exception:
            return []

    def all_authors(self):
        return self._names("authors")

    def all_tags(self):
        return self._names("tags")

    def all_publishers(self):
        return self._names("publishers")

    def all_series(self):
        return self._names("series")

    def all_languages(self):
        try:
            return [r[0] for r in self.channel.sql(
                "SELECT lang_code FROM languages ORDER BY lang_code")]
        except Exception:
            return []

    def get_metadata(self, book_id, index_is_id=False, get_cover=False,
                     get_user_categories=True, cover_as_data=False, **kwargs):
        from ..ebooks.metadata.book.base import Metadata

        bid = int(book_id) if index_is_id else self._id_from_index(book_id)
        rows = self.data.row_for(bid)
        if rows is None:
            # 真值：get_metadata 对不存在的 id 返回 Unknown 占位而非抛错
            return Metadata(None)
        fmap = self.channel.field_map()
        _now = datetime.datetime.now(datetime.timezone.utc)
        mi = Metadata(rows[fmap["title"]] or "Unknown")
        raw_authors = rows[fmap["authors"]]
        mi.authors = ([a.replace("|", ",") for a in raw_authors.split(",")]
                      if raw_authors else [])
        mi.author_sort = rows[fmap["author_sort"]] or "Unknown"
        # 每位作者的排序串（真值 get_metadata.author_sort_map）
        mi.author_sort_map = {}
        try:
            for name, sort in self.channel.sql(
                    "SELECT a.name, a.sort FROM authors a "
                    "JOIN books_authors_link l ON l.author=a.id "
                    "WHERE l.book=?", (bid,)):
                mi.author_sort_map[name.replace("|", ",")] = sort
        except Exception:
            pass
        mi.title_sort = rows[fmap["sort"]] or "Unknown"
        tags = rows[fmap["tags"]]
        mi.tags = tags.split(",") if tags else []
        mi.rating = rows[fmap["rating"]]
        mi.publisher = rows[fmap["publisher"]]
        mi.comments = rows[fmap["comments"]]
        mi.languages = (rows[fmap["languages"]].split(",")
                        if rows[fmap["languages"]] else [])
        ident = {}
        for part in (rows[fmap["identifiers"]] or "").split(","):
            if ":" in part:
                k, v = part.split(":", 1)
                ident[k] = v
        mi.set_identifiers(ident)
        mi.series = rows[fmap["series"]]
        if mi.series:
            idx_val = rows[fmap["series_index"]]
            mi.series_index = 1.0 if idx_val is None else idx_val
        else:
            mi.series_index = None
        mi.pubdate = _parse_dt(rows[fmap["pubdate"]]) or _now
        mi.timestamp = _parse_dt(rows[fmap["timestamp"]]) or _now
        mi.last_modified = _parse_dt(rows[fmap["last_modified"]]) or _now
        for f in ("pubdate", "timestamp", "last_modified"):
            v = getattr(mi, f)
            if v is not None:
                setattr(mi, f, v.replace(microsecond=0))
        mi.uuid = rows[fmap["uuid"]] or "dummy"
        mi.path = rows[fmap["path"]]
        mi.application_id = bid
        mi.id = bid
        mi.has_cover = "Yes" if rows[fmap["cover"]] else ""
        fmts = [f for f in (rows[fmap["formats"]] or "").split(",") if f]
        mi.formats = sorted(fmts) if fmts else None
        # 真值：get_metadata 不回填 book_id（7.6 行为，保持一致）
        mi.book_id = None
        # 自定义列：user_metadata（全部列）+ 值/#extra#（series 型）——
        # 写路径 set_metadata(force_changes=True) 依赖该结构逐列回写
        custom = self.channel.custom_field_meta()
        for key, meta in custom.items():
            if meta.get("colnum") is None:
                continue  # #label_index 不是独立列（值在 series 链接的 extra 里）
            mi.set_user_metadata(key, meta)
            colnum = int(meta["colnum"])
            if meta.get("datatype") == "composite":
                # 真值（P2-3）：composite 行值是模板引擎整串渲染；不调用
                # mi.set(..., extra=...)（composite 没有独立存储表/extra）
                rec = fmap.get(colnum)
                val = rows[rec] if rec is not None and rec < len(rows) else None
                mi.set(key, val="" if val is None else val)
                continue
            vals = self.channel._custom_col_values(colnum).get(bid)
            extra = self.channel._custom_col_extra(colnum).get(bid)
            ism = meta.get("is_multiple")
            if isinstance(ism, dict) and ism.get("cache_to_list"):
                val = list(vals or [])  # 多值列：真值 #value# 是 list
            else:
                val = vals  # 单值列：_custom_col_values 给标量（M6）
                if meta.get("datatype") == "datetime":
                    # 真值 get_metadata 的自定义 datetime 是 datetime 对象（P2-4）
                    val = _parse_dt(val)
            mi.set(key, val=val, extra=extra)
        if get_cover:
            data = self.cover(bid, index_is_id=True)
            if data:
                if cover_as_data:
                    mi.cover_data = ("jpeg", data)
                else:
                    # 真值：get_cover 默认给 mi.cover 临时文件路径（不是 cover_data）
                    import tempfile

                    fd = tempfile.NamedTemporaryFile(
                        prefix="calibre-cover-", suffix=".jpg", delete=False)
                    try:
                        fd.write(data)
                    finally:
                        fd.close()
                    mi.cover = fd.name
        return mi

    def books_with_same_title(self, mi):
        """真值：icu_lower(title) 等值比较（不走搜索表达式，无注入风险）。"""
        title = getattr(mi, "title", None)
        if not title:
            return set()
        from ..utils.icu import lower

        q = lower(str(title))
        return {bid for bid, t in self.new_api.get_id_map("title").items()
                if t is not None and lower(str(t)) == q}

    # ---- legacy 读方法 ----

    def _resolve_custom(self, label=None, num=None):
        """label/num → ("#label", meta)；真实签名兼容 label 不带 #。"""
        custom = self.channel.custom_field_meta()
        if label is None:
            if num is None:
                raise ValueError("Need a lookup name or index")
            # #label_index 的 colnum 为 None（series 索引槽），按 num 找列时排除
            candidates = sorted(
                ((k, v) for k, v in custom.items()
                 if v.get("colnum") is not None),
                key=lambda kv: kv[1]["colnum"])
            label = [k for k, v in candidates
                     if v["colnum"] == num][0].lstrip("#")
        key = "#" + str(label).lstrip("#")
        return key, custom.get(key)

    def get_custom(self, book_id, label=None, num=None, index_is_id=False,
                   *args, **kwargs):
        key, meta = self._resolve_custom(label, num)
        if meta is None:
            return None
        if meta.get("colnum") is None:
            # 真值：series 的 "<label>_index" 槽 → field_for（如 2.5，P2-5）
            return self.new_api.field_for(key, int(book_id))
        if meta.get("datatype") == "composite":
            # 真值（P2-3）：composite 返回行内渲染串（不是 list，也没有存储表）
            fmap = self.channel.field_map()
            row = self.data.row_for(int(book_id))
            rec = fmap.get(int(meta["colnum"]))
            if row is None:
                # 书不存在：真值用 Unknown Metadata 渲染（如 'Unknown ~'），
                # 交给 server bridge；无 server 时返回 None（P2-8）
                return self.new_api.composite_for(
                    key, int(book_id), default_value=None)
            if rec is None:
                return None
            return row[rec] if rec < len(row) else None
        vals = self.channel._custom_col_values(
            int(meta["colnum"])).get(int(book_id))
        ism = meta.get("is_multiple")
        if isinstance(ism, dict) and ism.get("cache_to_list"):
            # 真值 get_custom：多值列返回 list（field_for 才是 tuple）
            return list(vals or [])
        if meta.get("datatype") == "datetime":
            # 真值 get_custom 的自定义 datetime 是 datetime 对象（P2-4）
            return _parse_dt(vals)
        return vals  # 单值列：标量（M6）

    def get_custom_extra(self, book_id, label=None, num=None,
                         index_is_id=False):
        """真值：series 型自定义列的索引（链接表 extra）；其它列 None（P2-5）。"""
        key, meta = self._resolve_custom(label, num)
        if meta is None:
            return None
        if meta.get("colnum") is None:
            # "#x_index"：extra 属于 base series 列
            if not key.endswith("_index"):
                return None
            meta = self.channel.custom_field_meta().get(key[:-6])
            if meta is None:
                return None
        if meta.get("datatype") != "series" or meta.get("colnum") is None:
            return None
        return self.channel._custom_col_extra(
            int(meta["colnum"])).get(int(book_id))

    def get_custom_and_extra(self, book_id, label=None, num=None,
                             index_is_id=False):
        """真值：返回 (值, extra) 二元组（P2-5）。"""
        value = self.get_custom(book_id, label=label, num=num,
                                index_is_id=index_is_id)
        extra = self.get_custom_extra(book_id, label=label, num=num,
                                      index_is_id=index_is_id)
        return value, extra

    def cover(self, book_id, index_is_id=False):
        row = self.data.row_for(int(book_id))
        if row is None:
            return None
        fmap = self.channel.field_map()
        if not row[fmap["cover"]]:
            return None
        p = os.path.join(self.library_path, row[fmap["path"]], "cover.jpg")
        try:
            with open(p, "rb") as f:
                return f.read()
        except OSError:
            return None

    def cover_last_modified(self, book_id, index_is_id=False):
        row = self.data.row_for(int(book_id))
        if row is None:
            return None
        fmap = self.channel.field_map()
        p = os.path.join(self.library_path, row[fmap["path"]], "cover.jpg")
        try:
            return datetime.datetime.fromtimestamp(
                os.stat(p).st_mtime, tz=datetime.timezone.utc)
        except OSError:
            # 真值：无封面时回退书库最后修改时间
            return self.last_modified()

    def last_modified(self):
        """真值：LibraryDatabase.last_modified → Cache.last_modified（db mtime UTC）。"""
        return self.new_api.last_modified()

    def sizeof_format(self, book_id, fmt, index_is_id=False):
        """单格式字节数（BookFormatter.get_files 消费）。"""
        rows = self.channel.sql(
            "SELECT uncompressed_size FROM data WHERE book=? AND format=?",
            (int(book_id), str(fmt).upper()))
        return rows[0][0] if rows else 0

    def formats(self, book_id, index_is_id=False, verify_formats=True):
        """真值：逗号串或 None；verify_formats=True 时过滤磁盘上缺失的格式。"""
        fmts = self.new_api.formats(int(book_id),
                                    verify_formats=verify_formats)
        return ",".join(fmts) if fmts else None

    def format_abspath(self, book_id, fmt, index_is_id=False):
        fmt = str(fmt).upper()
        rows = self.channel.sql(
            "SELECT b.path, d.name FROM books b JOIN data d ON d.book=b.id "
            "WHERE b.id=? AND d.format=?", (int(book_id), fmt))
        if not rows:
            return None
        path, name = rows[0]
        return os.path.join(self.library_path, path, "%s.%s" % (name, fmt.lower()))

    def search_getting_ids(self, search_text, search_restriction="",
                           sort_results=False, use_virtual_library=False):
        """真值语义（7.6 legacy 实际绑定 View.search_getting_ids，P2-7）。

        - query 空 → q = search_restriction；query 与 restriction 都给 →
          `(restriction) and (query)`（AND 语义，不是空格拼接）；
        - 都空 → 全部 id；
        - 否则调 new_api.search（Cache.search 已按真值组合），结果按 **View._map
          顺序**过滤成 list——默认是 id 升序（data 行序），`db.sort()` 后是当前
          排序（本实现保持按 `self.data._rows` 顺序输出，与 sort() 语义一致，
          但注释不把它叫 "data 行序真值"，P2-14）。
        sort_results/use_virtual_library 保留参数（mybooks 传 False/False；
        shim 无虚拟书架支持，忽略）。
        """
        q = (search_text or "").strip()
        restriction = (search_restriction or "").strip()
        fmap = self.channel.field_map()
        self.data._ensure_rows()
        if not q and not restriction:
            return [row[fmap["id"]] for row in self.data._rows]
        ids = self.new_api.search(q, restriction=restriction)
        return [row[fmap["id"]] for row in self.data._rows
                if row[fmap["id"]] in ids]

    def get_books_for_category(self, category, item_id):
        from .cache import _category_tables

        meta = self.field_metadata.get(category) or {}
        if meta.get("datatype") == "composite":
            # 真值（P2-3）：composite 分类没有 item 表，按渲染值整串匹配；
            # is_multiple 时按 cache_to_list 拆开逐项比较（与 get_categories
            # 的拆分规则一致）；无值='' 不参与匹配。
            colnum = meta.get("colnum")
            fmap = self.channel.field_map()
            rec = fmap.get(int(colnum)) if colnum is not None else None
            if rec is None:
                return set()
            ism = meta.get("is_multiple")
            sep = ism.get("cache_to_list") if isinstance(ism, dict) else None
            out = set()
            for row in self.data.iterall():
                val = row[rec] if rec < len(row) else None
                vals = composite_value_parts(val, sep)
                if item_id in vals:
                    out.add(row[fmap["id"]])
            return out
        table, link = _category_tables(category, self.field_metadata)
        if table is None:
            return set()
        fk = {"authors": "author", "publisher": "publisher", "tags": "tag",
              "series": "series", "rating": "rating",
              "languages": "lang_code"}.get(category, "value")
        try:
            rows = self.channel.sql(
                f"SELECT book FROM {link} WHERE {fk}=?", (item_id,))
        except Exception:
            return set()
        return {r[0] for r in rows}

    def get_categories(self, sort='name', ids=None):
        return get_categories(self.channel, self.field_metadata, book_ids=ids)

    def sort(self, field, ascending=True):
        from ..library.caches import SortKeyGenerator

        gen = SortKeyGenerator([(field, not ascending)],
                               self.field_metadata, self, self.prefs)
        self.data._ensure_rows()
        self.data._rows.sort(key=gen)

    # ---- 启动期行为 ----

    def create_custom_column(self, label=None, name=None, datatype=None,
                             is_multiple=False, *args, **kwargs):
        """真 calibre 远程不可建列（spike 实测）——停服走本地 calibredb，再刷新 fm。"""
        label = str(label).lstrip("#")
        self.channel.create_custom_column_local(label, name, datatype,
                                                is_multiple)
        self.field_metadata = FieldMetadata(self.channel.effective_field_meta())
        self.data.invalidate()

    # ---- 写路径（Phase 2：经 calibre-server /cdb/*，语义对齐 7.6 legacy） ----

    def set_metadata(self, book_id, mi, ignore_errors=False, set_title=True,
                     set_authors=True, commit=True, force_changes=False,
                     notify=True):
        """calibre Cache.set_metadata 语义的写通道实现。

        逐字段规则对齐 7.6（源码语义，clean-room 重写）：
        - title/authors 有条件写；authors 每项按 '&' 拆分，空则 Unknown；
        - rating/series_index/timestamp 非 None 即写；
        - author_sort：authors 变更且 mi 无值时按作者重算；
        - publisher/series/tags/comments/languages/pubdate/title_sort：
          force_changes 时非 None 写，否则非 null 就写；
        - identifiers：force_changes 全量替换，否则合并非空项；
        - 自定义列：仅 mi.user_metadata 里有的列，datatype/is_multiple 匹配才写；
          series 型自定义列附带 #col_index（extra）。
        所有字段一次 /cdb/set-fields 请求由服务器执行。
        """
        bid = int(book_id)
        changes = {}
        authors_changed = False
        if set_title and mi.title:
            changes["title"] = mi.title
        if set_authors:
            authors = []
            for a in (mi.authors or []):
                authors += _string_to_authors(a)
            if not authors:
                authors = ["Unknown"]
            changes["authors"] = authors
            authors_changed = True

        cover = _cover_bytes(mi)
        if cover is not None:
            changes["cover"] = ("data:application/octet-stream;base64,"
                                + _b64(cover))

        for field in ("rating", "series_index", "timestamp"):
            val = getattr(mi, field, None)
            if val is not None:
                changes[field] = val

        val = mi.get("author_sort", None)
        if authors_changed and (not val or mi.is_null("author_sort")):
            val = _author_sort_from_authors(mi.authors)
        if (authors_changed or (force_changes and val is not None)
                or not mi.is_null("author_sort")):
            changes["author_sort"] = val

        for field in ("publisher", "series", "tags", "comments", "languages",
                      "pubdate"):
            val = mi.get(field, None)
            if (force_changes and val is not None) or not mi.is_null(field):
                changes[field] = val

        val = mi.get("title_sort", None)
        if (force_changes and val is not None) or not mi.is_null("title_sort"):
            changes["sort"] = val

        mi_idents = mi.get_identifiers() if hasattr(mi, "get_identifiers") else dict(
            mi.identifiers or {})
        if force_changes:
            ident = {str(k).lower(): v for k, v in mi_idents.items() if v}
            changes["identifiers"] = ident
        elif mi_idents:
            ident = _identifiers_for(self.channel, bid)
            for key, val in mi_idents.items():
                if val and str(val).strip():
                    ident[str(key).lower()] = val
            changes["identifiers"] = ident

        user_mi = (mi.get_all_user_metadata(make_copy=False)
                   if hasattr(mi, "get_all_user_metadata") else {})
        fm = self.field_metadata
        for key in list(user_mi):
            if key not in fm:
                continue
            meta = user_mi[key]
            if meta.get("datatype") != fm[key].get("datatype"):
                continue
            if (meta.get("datatype") == "text"
                    and meta.get("is_multiple") != fm[key].get("is_multiple")):
                continue
            val = mi.get(key, None)
            if force_changes or val is not None:
                changes[key] = val
                idx = key + "_index"
                if idx in fm:
                    extra = mi.get_extra(key)
                    if extra is not None or force_changes:
                        changes[idx] = extra

        if changes:
            with self.channel.write_lock:
                if ignore_errors:
                    # 真值逐字段 protected_set_field：单字段失败继续写其它字段
                    import logging
                    import traceback

                    for field, value in changes.items():
                        try:
                            self.channel.set_book_fields(
                                bid, {field: value}, allow_case_change=False)
                        except Exception:
                            logging.warning(
                                "set_metadata 字段 %s 写入失败（ignore_errors）",
                                field)
                            traceback.print_exc()
                else:
                    self.channel.set_book_fields(bid, changes,
                                                 allow_case_change=False)
            self.data.invalidate()
        return None

    def set_tags(self, book_id, tags, append=False, notify=True, commit=True,
                 allow_case_change=False):
        bid = int(book_id)
        tags = tags or []
        with self.channel.write_lock:
            if append:
                current = list(self.new_api.field_for(
                    "tags", bid, default_value=()) or ())
                existing = {_icu_lower(x) for x in current}
                tags = current + [x for x in tags
                                  if _icu_lower(x) not in existing]
            return self.new_api.set_field("tags", {bid: tags},
                                          allow_case_change=allow_case_change)

    def set_custom(self, book_id, val, label=None, num=None, append=False,
                   notify=True, extra=None, commit=True,
                   allow_case_change=False):
        """真值签名：label 不带 '#'；enumeration 非法值静默返回空集。"""
        bid = int(book_id)
        if label is None:
            if num is None:
                raise ValueError("Need a label or num")
            custom = self.field_metadata.custom_field_metadata()
            label = next((k.lstrip("#") for k, v in custom.items()
                          if int(v["colnum"]) == int(num)), None)
            if label is None:
                raise KeyError(num)
        field = "#" + str(label).lstrip("#")
        meta = self.field_metadata.get(field)
        if meta is None:
            raise ValueError("Column %r does not exist" % label)
        if meta.get("datatype") == "composite":
            return set()
        display = meta.get("display") or {}
        if (meta.get("datatype") == "enumeration" and val
                and val not in (display.get("enum_values") or [])):
            return set()
        with self.channel.write_lock:
            if append and meta.get("is_multiple"):
                current = self.new_api.field_for(field, bid, default_value=())
                if isinstance(current, str):
                    current = tuple(x for x in current.split(",") if x)
                current = tuple(current or ())
                existing = {_icu_lower(x) for x in current}
                add = [val] if isinstance(val, str) else list(val or ())
                val = current + tuple(x for x in add
                                      if _icu_lower(x) not in existing)
            affected = self.new_api.set_field(field, {bid: val},
                                              allow_case_change=allow_case_change)
            if meta.get("datatype") == "series":
                _s, sidx = _cache_series_values(val)
                if sidx is None:
                    self.new_api.set_field(field + "_index",
                                           {bid: 1.0 if extra is None else extra})
        return affected

    def set_cover(self, book_id, data, notify=True, commit=True):
        return self.new_api.set_cover({int(book_id): data})

    def remove_cover(self, book_id, notify=True, commit=True):
        return self.new_api.set_cover({int(book_id): None})

    def has_format(self, index, fmt, index_is_id=False):
        book_id = int(index) if index_is_id else self._id_from_index(index)
        return self.new_api.has_format(book_id, fmt)

    def delete_book(self, book_id, notify=True, commit=True, permanent=False,
                    do_clean=True):
        bid = int(book_id)
        with self.channel.write_lock:
            if permanent:
                # stock /cdb/delete-books 固定走垃圾桶（Cache.remove_books
                # 默认 permanent=False）；永久删除经 server 侧 bridge 命令。
                self.channel.remove_books_permanent([bid])
            else:
                self.channel.delete_books([bid])
        self.data.books_deleted((bid,))

    def add_format(self, index, fmt, stream, index_is_id=False, path=None,
                   notify=True, replace=True, copy_function=None):
        book_id = int(index) if index_is_id else self._id_from_index(index)
        fmt = str(fmt).upper()
        if not replace and self.new_api.has_format(book_id, fmt):
            return False
        if hasattr(stream, "read"):
            data = stream.read()
        else:
            with open(stream, "rb") as f:
                data = f.read()
        with self.channel.write_lock:
            self.channel.add_format_upload(book_id, fmt, data)
        self.data.invalidate()
        return True

    def import_book(self, mi, formats, notify=True, import_hooks=True,
                    apply_import_tags=True, preserve_uuid=False):
        """真值：create_book_entry(mi) + 逐格式 add_format；返回新 book id。"""
        format_map = {}
        for path in formats or []:
            ext = os.path.splitext(str(path))[1][1:].upper()
            if not ext or ext == "OPF":
                continue
            format_map[ext] = path
        book_id = self.create_book_entry(mi)
        for fmt, path in format_map.items():
            self.add_format(book_id, fmt, path, index_is_id=True)
        return book_id

    def create_book_entry(self, mi, cover=None, add_duplicates=True,
                          force_id=None):
        if not add_duplicates and self._has_book(mi):
            return None
        if force_id is not None:
            # stock /cdb/cmd/add 不支持指定 id；经 server 侧 bridge 命令调
            # Cache.create_book_entry(force_id=...)。cover 走 base64 参数。
            cover_b64 = None
            if cover is not None:
                cover_b64 = base64.b64encode(cover).decode("ascii")
            with self.channel.write_lock:
                ans = self.channel.create_book_entry(
                    _mi_to_dict(mi), cover_b64=cover_b64,
                    add_duplicates=bool(add_duplicates), force_id=int(force_id))
            book_id = (ans or {}).get("book_id")
            if book_id is None:
                return None
            self.data.books_added((int(book_id),))
            return int(book_id)
        if cover is not None:
            mi = mi.deepcopy()
            mi.cover_data = (None, cover)
        md = _mi_to_dict(mi)
        with self.channel.write_lock:
            book_id, _dup = self.channel.add_empty_book(md)
        self.data.books_added((book_id,))
        return book_id

    def _has_book(self, mi):
        title = getattr(mi, "title", None)
        if not title:
            return False
        try:
            rows = self.channel.sql("SELECT title FROM books")
        except Exception:
            return False
        # real 用 icu_lower+strip；SQLite lower() 只折 ASCII，unicode 标题会漏判
        from ..utils.icu import lower as _icu_lower

        target = _icu_lower(str(title).strip())
        return any(_icu_lower(str(row[0] or "").strip()) == target
                   for row in rows)

    def close(self):
        pass

    def _id_from_index(self, idx):
        """真值：index = 当前 data 行序（sort() 后随之变化）中的位置。"""
        fmap = self.channel.field_map()
        self.data._ensure_rows()
        idx = int(idx)
        if idx < 0 or idx >= len(self.data._rows):
            raise IndexError(idx)
        return self.data._rows[idx][fmap["id"]]


def _local(dt):
    """gdad 日期口径：本地时区 aware + 微秒截断（7.6 真值）。
    用固定偏移避免 Windows 对远古日期 astimezone() 的 OSError（年 101 哨兵）。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(_LOCAL_FIXED).replace(microsecond=0)


import time as _time

_off = -_time.timezone
if _time.daylight and _time.localtime().tm_isdst:
    _off += 3600
_LOCAL_FIXED = datetime.timezone(datetime.timedelta(seconds=_off))


# ---------- Phase 2 写路径辅助（calibre 语义的 clean-room 实现） ----------

def _b64(data):
    import base64

    return base64.b64encode(data).decode("ascii")


def _string_to_authors(a):
    """calibre string_to_authors：'A & B' / 'A and B' → ['A', 'B']，
    '&&' 是字面 &（真值 ebooks/metadata/__init__.py:27-35）。"""
    import re

    raw = str(a or "")
    if not raw:
        return []
    raw = raw.replace("&&", "\uffff")
    raw = re.sub(r"(?i),?\s+(and|with)\s+", "&", raw)
    return [x.strip().replace("\uffff", "&") for x in raw.split("&")
            if x.strip()]


def _author_sort_from_authors(authors):
    """作者排序串近似（真值用 language rules；CJK/常规姓名此处足够）。"""
    sort = []
    for name in authors or []:
        name = str(name).strip()
        if not name:
            continue
        if "," in name:
            sort.append(name)
            continue
        parts = name.split()
        sort.append("%s, %s" % (parts[-1], " ".join(parts[:-1]))
                    if len(parts) > 1 else name)
    return " & ".join(sort)


def _cover_bytes(mi):
    try:
        cdata = mi.cover_data[1]
    except Exception:
        cdata = None
    if cdata is None:
        cover = getattr(mi, "cover", None)
        if isinstance(cover, str) and cover and os.access(cover, os.R_OK):
            try:
                with open(cover, "rb") as f:
                    cdata = f.read() or None
            except OSError:
                cdata = None
    return cdata


def _identifiers_for(channel, book_id):
    try:
        rows = channel.sql(
            "SELECT type, val FROM identifiers WHERE book=?", (int(book_id),))
    except Exception:
        return {}
    return {str(t): v for t, v in rows}


def _icu_lower(s):
    from ..utils.icu import lower

    return lower(s)


# metadata_as_dict 的 SERIALIZABLE_FIELDS（7.6 口径，cover_data 单独处理）
_MD_FIELDS = (
    "title", "title_sort", "authors", "author_sort", "author_sort_map",
    "book_producer", "timestamp", "pubdate", "last_modified", "rights",
    "publication_type", "uuid", "languages", "publisher", "application_id",
    "tags", "rating", "comments", "series", "series_index", "identifiers",
    "user_metadata",
)


def _mi_to_dict(mi):
    """Metadata → server JSON（等价 metadata_as_dict，供 /cdb/cmd/add empty）。"""
    ans = {}
    for field in _MD_FIELDS:
        try:
            null = mi.is_null(field)
        except Exception:
            null = True
        if null:
            continue
        val = mi.get(field, None)
        if val is None:
            continue
        if field == "user_metadata":
            if val:
                ans[field] = val
            continue
        ans[field] = val
    cover = _cover_bytes(mi)
    if cover is not None:
        fmt = "jpeg"
        try:
            fmt = mi.cover_data[0] or fmt
        except Exception:
            pass
        ans["cover_data"] = [fmt, _b64(cover)]
    return ans
