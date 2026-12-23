# -*- coding: utf-8 -*-
"""calibre.db.cache：Cache（new_api）读路径门面。

注意：真 calibre 7.6 的 Cache **没有** search_for_books——故意不实现，
保持 mybooks meta.py 该分支在两侧同样 AttributeError（对拍一致性）。
写方法（set_field/remove_formats/rename_items）Phase 2 接 calibredb 远程通道。
"""
import os

from .._shim.categories import get_categories
from .._shim.channel import get_channel
from .backend import DB


class FieldHandle:
    """cache.fields.get('#label') → .table（folder_helper 契约）。"""

    def __init__(self, table):
        self.table = table


class CustomTable:
    """id_map: value_id→值；col_book_map: value_id→(book_ids)。"""

    def __init__(self, id_map, col_book_map):
        self.id_map = id_map
        self.col_book_map = col_book_map


class Cache:

    def __init__(self, channel):
        self._ch = channel
        self.backend = DB(channel.library)
        self._fm = None
        self._rows = None
        self._rows_mtime = -1.0
        self._rows_seq = -1

    @property
    def field_metadata(self):
        if self._fm is None:
            from .._shim.fieldmeta import FieldMetadata

            self._fm = FieldMetadata(self._ch.effective_field_meta())
        return self._fm

    def _ensure_rows(self):
        mtime = self._ch.db_mtime()
        seq = self._ch.write_seq
        if (self._rows is None or mtime != self._rows_mtime
                or seq != self._rows_seq):
            self._rows = self._ch.build_rows()
            self._rows_mtime = mtime
            self._rows_seq = seq
        return self._rows

    def _value_for(self, row, name, book_id=None):
        """按 FIELD_MAP/rec_index 取行内值；datetime 转 aware datetime。

        真值类型：tags/authors/languages/formats → tuple、identifiers → dict；
        authors 内部分隔符还原为逗号（行内存 "|"）；composite → 整串渲染值
        （即使 is_multiple=True 也不拆，见 P2-3）。

        多值自定义列（M1）：真值 `field_for` 直接读链接表值 → tuple，值内含
        `|` 也原样保留；行内是按 cache_to_list 拼接过的串，**不能**回拆（值
        `['a|b','c']` 会拆成 `('a','b','c')`）。给了 book_id 时走 channel 的
        链接表原值；没给 book_id（内部调用）才回退行内串拆分。
        """
        meta = self.field_metadata.get(name)
        if meta is None:
            raise KeyError(name)
        rec = meta.get("rec_index")
        if rec is None:
            return None
        value = row[rec] if rec < len(row) else None
        if meta.get("datatype") == "composite":
            # 真值：composite 行值是模板引擎整串渲染，不套用多值拆分；无值 → ''
            return "" if value is None else value
        ism = meta.get("is_multiple")
        multi = isinstance(ism, dict) and ism.get("cache_to_list")
        if value is not None:
            if meta.get("datatype") == "datetime":
                from ..utils.date import parse_date

                return parse_date(value)
            if name == "identifiers":
                out = {}
                for part in str(value).split(","):
                    if ":" in part:
                        k, v = part.split(":", 1)
                        out[k] = v
                return out
            if name == "authors":
                return tuple(x.replace("|", ",")
                             for x in str(value).split(",") if x)
            if name in ("tags", "languages", "formats"):
                return tuple(x for x in str(value).split(",") if x)
        if multi and str(name).startswith("#") and book_id is not None:
            if meta.get("colnum") is not None:
                vals = self._ch._custom_col_values(
                    int(meta["colnum"])).get(int(book_id))
                if isinstance(vals, (list, tuple)):
                    return tuple(vals)
                return () if vals is None else (vals,)
        if value is not None and multi:
            # 回退：行内是 cache_to_list 拼接串（无 book_id 时只能这样拆）
            sep = ism["cache_to_list"]
            return tuple(x for x in str(value).split(sep) if x)
        if value is None and multi:
            return ()  # 多值列无值：真值 field_for 返回空 tuple
        return value

    def field_for(self, name, book_id, default_value=None):
        if name not in self.field_metadata:
            raise KeyError(name)
        fmap = self._ch.field_map()
        for row in self._ensure_rows():
            if row[fmap["id"]] == int(book_id):
                return self._value_for(row, name, book_id=int(book_id))
        return default_value

    def all_field_for(self, name, book_ids=None, default_value=None):
        if name not in self.field_metadata:
            raise KeyError(name)
        fmap = self._ch.field_map()
        want = set(int(i) for i in book_ids) if book_ids is not None else None
        out = {}
        for row in self._ensure_rows():
            bid = row[fmap["id"]]
            if want is not None and bid not in want:
                continue
            out[bid] = self._value_for(row, name, book_id=bid)
        return out

    def get_id_map(self, field):
        """字段的 id→name 映射（真值 Cache.get_id_map，P2-8）。

        真值语义（7.6 源码：`Cache.get_id_map = fields[field].table.id_map`）：
        - `title` 特例 → {book_id: title}（scan_service.py:170 的标题索引依赖）；
        - formats/identifiers 没有 read_id_maps → 恒 {}；
        - authors/tags/series/publisher/languages/rating → {item_id: name}；
        - 自定义 normalized 列（text/enumeration/series/rating，链接型）→
          {value_id: value}（多值列每个值一项）；
        - 其余（comments/int/float/datetime/bool/composite/#label_index 等）
          → ValueError；未知字段 → KeyError（`self.fields[field]` 先抛）。
        """
        if field not in self.field_metadata:
            raise KeyError(field)
        field = str(field)
        # 真值异常分类（7.6 实测）：这些字段有 metadata 但没有 read_id_maps，
        # `self.fields[field]` 直接 KeyError（在 ValueError 之前，P2-3）。
        if field in ("au_map", "id", "marked", "in_tag_browser",
                     "series_sort"):
            raise KeyError(field)
        if field == "title":
            # 7.6 get_id_map('title') = {book_id: title}；按 (mtime, write_seq)
            # 缓存——批量导入时 books_with_same_title 不再 O(K·N) 全表扫（P2-10）
            key = (self._ch.db_mtime(), self._ch.write_seq)
            entry = getattr(self, "_title_map", None)
            if entry is None or entry[0] != key:
                entry = (key, {bid: title for bid, title in self._ch.sql(
                    "SELECT id, title FROM books")})
                self._title_map = entry
            return dict(entry[1])
        if field in ("formats", "identifiers"):
            return {}
        std_tables = {
            "authors": ("authors", "name"),
            "tags": ("tags", "name"),
            "series": ("series", "name"),
            "publisher": ("publishers", "name"),
            "languages": ("languages", "lang_code"),
            "rating": ("ratings", "rating"),
        }
        table = None
        col = "name"
        if field in std_tables:
            table, col = std_tables[field]
        elif field.startswith("#"):
            meta = self.field_metadata.get(field) or {}
            colnum = meta.get("colnum")
            datatype = str(meta.get("datatype") or "")
            if colnum is None or datatype not in (
                    "text", "enumeration", "series", "rating"):
                raise ValueError(
                    "%s is not a many-one or many-many field" % field)
            direct, exists = self._ch.custom_col_tables(int(colnum))
            if not exists or direct:
                # 直存型（非 normalized 单值）/无表 → 没有 id_map
                raise ValueError(
                    "%s is not a many-one or many-many field" % field)
            table, col = "custom_column_%d" % int(colnum), "value"
        if table is None:
            raise ValueError("%s is not a many-one or many-many field" % field)
        try:
            rows = self._ch.sql("SELECT id, %s FROM %s" % (col, table))
        except Exception:
            return {}
        if field == "rating":
            # RatingTable 会剔除 rating=0 的行（无评分一律不落库）
            return {iid: val for iid, val in rows if val}
        if field == "authors":
            # 真值 AuthorsTable.id_map 用显示名（作者名内的逗号存为 "|"，
            # id_map 已还原为 ","，7.6 实测 {2: 'Doe, Jane'}）
            return {iid: val.replace("|", ",")
                    for iid, val in rows if val is not None}
        return {iid: val for iid, val in rows if val is not None}

    def all_field_names(self, field):
        """真值 Cache.all_field_names(field)：该分类下所有 item 名集合。

        mybooks webdav 用它列 tags/authors 目录（dav_provider.py:621/669）；
        旧实现是无参字段名列表，调用直接 TypeError（被外层 except 吞掉 →
        目录恒空）。formats 用 data 表的 format 列。
        """
        field = str(field)
        if field == "formats":
            try:
                rows = self._ch.sql("SELECT DISTINCT format FROM data")
            except Exception:
                return frozenset()
            return frozenset(str(row[0]).upper() for row in rows if row[0])
        table, _link = _category_tables(field, self.field_metadata)
        if table is None:
            return frozenset()
        if field.startswith("#"):
            fm = self.field_metadata.get(field) or {}
            if fm.get("colnum") is None:
                return frozenset()
            col = "value"
        elif field == "languages":
            col = "lang_code"
        elif field == "rating":
            col = "rating"
        else:
            col = "name"
        try:
            rows = self._ch.sql("SELECT %s FROM %s" % (col, table))
        except Exception:
            return frozenset()
        if field == "authors":
            # 真值 all_field_names('authors') 用显示名（"|" 还原为 ","，7.6
            # 实测 'Doe, Jane'）；WebDAV 作者目录名依赖该口径。
            return frozenset(val.replace("|", ",") for val, in rows
                             if val is not None)
        return frozenset(row[0] for row in rows if row[0] is not None)

    def last_modified(self):
        """真值：metadata.db mtime 的 UTC aware datetime（calibre utcfromtimestamp）。"""
        import datetime

        try:
            return datetime.datetime.fromtimestamp(
                os.stat(self.backend.dbpath).st_mtime,
                tz=datetime.timezone.utc)
        except OSError:
            return datetime.datetime.now(datetime.timezone.utc)

    def format_abspath(self, book_id, fmt, index_is_id=False, **kwargs):
        return self.legacy().format_abspath(book_id, str(fmt).upper(),
                                           index_is_id=index_is_id)

    def get_metadata(self, book_id, get_cover=False,
                     get_user_categories=True, cover_as_data=False, **kwargs):
        """真值签名：第二位置参是 get_cover（不是 index_is_id）。"""
        db = self.legacy()
        return db.get_metadata(book_id, index_is_id=True,
                               get_cover=get_cover,
                               get_user_categories=get_user_categories,
                               cover_as_data=cover_as_data, **kwargs)

    def legacy(self):
        from .legacy import LibraryDatabase

        return LibraryDatabase(self._ch.library)

    @property
    def fields(self):
        return _FieldsView(self._ch)

    # ---- 搜索 ----

    def search(self, query, restriction="", virtual_fields=None,
               book_ids=None):
        """真值 Cache.search：query 与 restriction 用 AND 组合（P2-6）。

        真值语义（7.6 源码）：
        - `query.strip()`；restriction 非空时先在 book_ids（若给）范围内解析
          restriction，再在该结果内解析 query——等价于
          `(restriction) and (query)`；
        - query 空 → 直接返回 restriction 结果；两者都空 → 全部 id
          （或 book_ids 本身）；
        - 返回 set[int]。
        `virtual_fields` 只对 ondevice/marked 等虚拟字段有意义；shim 没有
        虚拟库/设备标记，接受并忽略。搜索仍走 /ajax/search（服务器用同一套
        calibre 搜索解析器），分页失败会抛 ChannelError，不静默吞。
        """
        query = (query or "").strip()
        restriction = (restriction or "").strip()
        base = (None if book_ids is None
                else {int(b) for b in book_ids})
        if not query and not restriction:
            return base if base is not None else self.all_book_ids()
        if query and restriction:
            expr = "(%s) and (%s)" % (restriction, query)
        else:
            expr = query or restriction
        self._ch.ensure_server()
        found = {int(b) for b in self._ch.ajax_search(expr)}
        if base is not None:
            found &= base
        return found

    def all_book_ids(self):
        return {bid for (bid,) in self._ch.sql("SELECT id FROM books")}

    def composite_for(self, name, book_id, mi=None, default_value=""):
        """composite 自定义列的渲染值（真值 Cache.composite_for，P2-3/P2-6）。

        渲染只能由 calibre 模板引擎完成：shim 从 server 进程批量取已渲染值
        （Channel.composite_values，只请求这一本书）。真值语义：
        - 未知列 → default_value；
        - 已存在但非 composite 字段 → **AttributeError**；
        - 书不存在 → 仍用 "Unknown" Metadata 渲染模板（如 'Unknown ~'），
          也就是 bridge 会返回该 id 的值；没有 bridge 时才回落到 default_value。
        `mi` 参数接受但忽略——真值在提供 mi 时按 mi 求值，shim 没有模板引擎，
        只有服务器算好的整行值。
        """
        name = str(name)
        meta = self.field_metadata.get(name)
        if meta is None:
            return default_value
        if meta.get("datatype") != "composite":
            raise AttributeError("Field %s is not a composite field" % name)
        bid = int(book_id)
        values = self._ch.composite_values([name], book_ids=[bid])
        value = (values.get(name) or {}).get(bid)
        return default_value if value is None else value

    def get_books_for_category(self, category, item_id_or_composite_value):
        """该分类项下的书 id 集合（真值 Cache 同名方法，委托 legacy 视图）。"""
        return self.legacy().get_books_for_category(
            category, item_id_or_composite_value)

    def get_item_id(self, category, name):
        """真值：ICU 小写等值匹配（SQLite NOCASE 只覆盖 ASCII）。

        composite 分类是有意偏离真值：真 calibre 这里 AttributeError（composite
        没有 item 表），但 mybooks web 的 composite 分类页（handlers/meta.py
        的 MetaBooks）会先 get_item_id 再 get_books_for_category；返回渲染值
        字符串（且该值确实出现在 composite_values([category]) 的值集合里）才能
        让分类页有书，否则恒空（M8）。
        """
        if category == "rating":
            # 真值：get_item_id("rating", "4") → TypeError: 8 is not a unicode string
            raise TypeError("%d is not a unicode string" % (int(name) * 2))
        meta = self.field_metadata.get(category) or {}
        if meta.get("datatype") == "composite":
            return self._composite_item_id(category, name, meta)
        table, link = _category_tables(category, self.field_metadata)
        if table is None:
            return None
        col = "lang_code" if category == "languages" else "name"
        if category.startswith("#"):
            col = "value"
        from ..utils.icu import lower

        target = lower(str(name))
        try:
            rows = self._ch.sql("SELECT id, %s FROM %s" % (col, table))
        except Exception:
            return None
        if category == "languages":
            # 真值直接比 languages.lang_code（不经过显示名）；mybooks
            # MetaBooks 调用前已把显示名转回代码。
            for item_id, item_val in rows:
                if item_val is not None and lower(str(item_val)) == target:
                    return item_id
            return None
        for item_id, item_val in rows:
            if item_val is None:
                continue
            item_val = str(item_val)
            if category == "authors":
                # 真值用显示名比较：作者表存 "Doe| Jane"，分类/路由用
                # "Doe, Jane"（7.6 实测 get_item_id('authors','Doe, Jane')=id，
                # 传 "Doe| Jane" 则 None）
                item_val = item_val.replace("|", ",")
            if lower(item_val) == target:
                return item_id
        return None

    def _composite_item_id(self, category, name, meta):
        """composite 分类项 id = 渲染值字符串（仅当该值真实存在，M8）。"""
        from .._shim.categories import composite_value_parts

        target = str(name)
        ism = meta.get("is_multiple")
        sep = ism.get("cache_to_list") if isinstance(ism, dict) else None
        values = self._ch.composite_values([category]).get(category) or {}
        for value in values.values():
            if value is None:
                continue
            if str(value) == target:
                return target
            if sep and target in composite_value_parts(value, sep):
                return target
        return None

    def get_categories(self, sort='name', book_ids=None, already_fixed=None,
                       first_letter_sort=False):
        return get_categories(self._ch, self.field_metadata, book_ids=book_ids)

    # ---- 书级 ----

    def has_id(self, book_id):
        rows = self._ch.sql("SELECT 1 FROM books WHERE id=?", (int(book_id),))
        return bool(rows)

    def formats(self, book_id, verify_formats=True):
        """真值：tuple；verify_formats=True 时过滤磁盘缺失的格式。"""
        rows = self._ch.sql(
            "SELECT format FROM data WHERE book=? ORDER BY id", (int(book_id),))
        fmts = sorted(r[0] for r in rows)
        if verify_formats and fmts:
            path_row = self._ch.sql(
                "SELECT path FROM books WHERE id=?", (int(book_id),))
            if path_row:
                base = os.path.join(self._ch.library, path_row[0][0])
                names = dict(self._ch.sql(
                    "SELECT format, name FROM data WHERE book=?",
                    (int(book_id),)))
                fmts = [f for f in fmts
                        if os.path.exists(os.path.join(
                            base, "%s.%s" % (names.get(f, ""), f.lower())))]
        return tuple(fmts)

    def has_format(self, book_id, fmt):
        """真值：格式记录存在且文件可访问（Cache.has_format → format_fname）。"""
        fmt = (fmt or "").upper()
        return fmt in self.formats(book_id, verify_formats=True)

    def set_metadata(self, book_id, mi, ignore_errors=False,
                     force_changes=False, set_title=True, set_authors=True,
                     **kwargs):
        """Cache 同名方法委托 legacy 写路径（字段规则一致）。"""
        return self.legacy().set_metadata(
            book_id, mi, ignore_errors=ignore_errors,
            force_changes=force_changes, set_title=set_title,
            set_authors=set_authors)

    def set_cover(self, book_id_data_map):
        """真值：map 值 None 删封面，bytes 写封面；返回受影响 id 集合。"""
        import base64

        changed = set()
        with self._ch.write_lock:
            for raw_bid, data in book_id_data_map.items():
                bid = int(raw_bid)
                if data is None:
                    cover = None
                else:
                    cover = ("data:application/octet-stream;base64,"
                             + base64.b64encode(data).decode("ascii"))
                self._ch.set_book_fields(bid, {"cover": cover})
                changed.add(bid)
        return changed

    # ---- 回收站（列表/清空为文件级真值语义；恢复走 server bridge） ----

    def list_trash_entries(self):
        return _list_trash(self._ch.library)

    def delete_trash_entry(self, book_id, category):
        import shutil

        path = os.path.join(self._ch.library, ".caltrash", str(category),
                            str(int(book_id)))
        if os.path.exists(path):
            shutil.rmtree(path)

    def move_book_from_trash(self, book_id):
        """回收站恢复（真值 Cache.move_book_from_trash）：服务器进程内执行。

        stock HTTP 没有恢复端点；server 侧 bridge 插件注入的
        /cdb/cmd/mybooks_restore_book 调 calibre 自己的
        Cache.move_book_from_trash（重建书目行 + 文件移回 + 封面/注释恢复）。
        """
        ans = self._ch.restore_book(int(book_id))
        return (ans or {}).get("book_id")

    # ---- 启动期行为（mybooks main.py add_meta_in_calibre 走 new_api） ----

    def create_custom_column(self, label=None, name=None, datatype=None,
                             is_multiple=False, *args, **kwargs):
        """真 calibre 远程不可建列（spike 实测）——停服走本地 calibredb，再刷新 fm。"""
        label = str(label).lstrip("#")
        self._ch.create_custom_column_local(label, name, datatype, is_multiple)
        self._fm = None
        self._ch.invalidate_rows()

    # ---- 写路径（Phase 2：经 calibre-server /cdb/*，服务器 Cache 执行） ----

    def set_field(self, name, book_id_to_val_map, allow_case_change=True,
                  do_path_update=True):
        """写单字段（calibre Cache.set_field 语义）。

        - series 字符串 "Series [1.5]" 同步拆写 index 字段（真值行为）；
        - title/authors 的目录改名由服务器完成（do_path_update 恒生效）；
        - allow_case_change=False 时先按现有 item 名做大小写规范化再写（服务器
          端点无该参数，等价于真值「不改变已有 item 的大小写」语义）。
        返回受影响 book_id 集合。
        """
        meta = self.field_metadata.get(name)
        if meta is None:
            raise KeyError(name)
        name = str(name)
        is_series = meta.get("datatype") == "series"
        index_name = (name + "_index") if not name.endswith("_index") else None
        changed = set()
        with self._ch.write_lock:
            for raw_bid, val in book_id_to_val_map.items():
                bid = int(raw_bid)
                changes = {}
                if is_series and isinstance(val, str):
                    sname, sidx = _series_values(val)
                    changes[name] = sname
                    if sidx is not None and index_name:
                        changes[index_name] = sidx
                else:
                    changes[name] = val
                self._ch.set_book_fields(bid, changes,
                                         allow_case_change=allow_case_change)
                changed.add(bid)
        return changed

    def remove_formats(self, formats_map, db_only=False):
        """删格式（真值 cache.py:2002：db_only=False 连磁盘文件一起删）。

        - db_only=False：走服务器 set-fields 的 removed_formats（文件落盘删除）；
        - db_only=True：server 侧 bridge 插件调 Cache.remove_formats(db_only=True)，
          只删 DB 记录、保留格式文件；
        - 返回值对齐真值：只含**实际从磁盘删除**的格式集合（db_only=True 时为空）。
        """
        removed = {}
        with self._ch.write_lock:
            for bid, fmts in formats_map.items():
                bid = int(bid)
                wanted = {str(f).upper() for f in fmts}
                try:
                    existing = {str(row[0]).upper() for row in self._ch.sql(
                        "SELECT format FROM data WHERE book=?", (bid,))}
                except Exception:
                    existing = set(wanted)
                actually = wanted & existing
                if not actually:
                    continue
                if db_only:
                    self._ch.remove_formats_db_only(bid, sorted(actually))
                else:
                    self._ch.remove_formats(bid, sorted(actually))
                    removed[bid] = actually
        return removed

    def rename_items(self, field, item_id_to_new_name_map, change_index=True,
                     restrict_to_book_ids=None):
        """分类项改名（真值行为：逐书重写值；#自定义列/标签/系列通用）。

        真 calibre 在 DB 层改 item 行；shim 用 set_field 等价重写受影响书的
        字段值（值空间一致，item 行按 calibre 的 clean 机制回收）。
        返回 (affected_book_ids, {old_id: new_item_id 或 None})。
        """
        meta = self.field_metadata.get(field)
        if meta is None:
            raise KeyError(field)
        field = str(field)
        ism = meta.get("is_multiple")
        sep = ism.get("ui_to_list") if isinstance(ism, dict) else None
        restrict = (None if restrict_to_book_ids is None
                    else {int(i) for i in restrict_to_book_ids})
        with self._ch.write_lock:
            view = _FieldsView(self._ch).get(field)
            if view is None:
                raise ValueError("Cannot rename items for field: %s" % field)
            table = view.table
            old_names = dict(table.id_map)
            new_values = {}
            affected = set()
            for raw_old, new_name in item_id_to_new_name_map.items():
                old_id = int(raw_old)
                old_name = old_names.get(old_id)
                if old_name is None:
                    continue
                new_name = str(new_name)
                new_names = ([x.strip() for x in new_name.split(sep)]
                             if sep and new_name else [new_name])
                for bid in table.col_book_map.get(old_id, ()):
                    bid = int(bid)
                    if restrict is not None and bid not in restrict:
                        continue
                    affected.add(bid)
                    cur = new_values.get(bid, _UNSET)
                    if cur is _UNSET:
                        cur = self._real_field_value(bid, field)
                    new_values[bid] = _replace_item(cur, old_name, new_names)
            if new_values:
                self.set_field(field, new_values)
        # old_id → new item id（best effort，mybooks 不使用返回值）
        id_map = {}
        for raw_old, new_name in item_id_to_new_name_map.items():
            id_map[int(raw_old)] = self._lookup_item_id(field, str(new_name))
        return affected, id_map

    def _real_field_value(self, book_id, field):
        """rename_items 用的当前值（many-many 返回 list，单值返回标量）。"""
        meta = self.field_metadata.get(field)
        fmap = self._ch.field_map()
        rec = meta.get("rec_index")
        row = None
        for r in self._ensure_rows():
            if r[fmap["id"]] == book_id:
                row = r
                break
        if row is None:
            return None
        val = row[rec] if rec is not None and rec < len(row) else None
        if val is None:
            return None
        ism = meta.get("is_multiple")
        if isinstance(ism, dict) and ism.get("ui_to_list") and isinstance(val, str):
            return [x for x in val.split(ism["ui_to_list"]) if x]
        return val

    def _lookup_item_id(self, field, name):
        table, _link = _category_tables(field, self.field_metadata)
        if table is None:
            return None
        col = "lang_code" if field == "languages" else "name"
        if field.startswith("#"):
            col = "value"
        try:
            rows = self._ch.sql(
                "SELECT id FROM %s WHERE %s=?" % (table, col), (name,))
        except Exception:
            return None
        return rows[0][0] if rows else None


_UNSET = object()


class TrashEntry:
    """calibre TrashEntry 等价物（mybooks 只用 book_id/title/author/mtime）。"""

    __slots__ = ("book_id", "title", "author", "cover_path", "mtime",
                 "formats")

    def __init__(self, book_id, title, author, cover_path, mtime,
                 formats=None):
        self.book_id = book_id
        self.title = title
        self.author = author
        self.cover_path = cover_path
        self.mtime = mtime
        self.formats = formats


def _trash_opf_meta(opf_path):
    """从 metadata.opf 抽 title/first author（回收站列表用）。"""
    import xml.etree.ElementTree as ET

    title, author = "Unknown", "Unknown"
    try:
        root = ET.parse(opf_path).getroot()
    except Exception:
        return title, author
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "title" and el.text and title == "Unknown":
            title = el.text.strip() or title
        elif tag == "creator" and el.text and author == "Unknown":
            author = el.text.strip() or author
    return title, author


def _list_trash(library):
    """扫描 .caltrash/b 与 .caltrash/f（真值目录布局）。"""
    import json

    books, formats = [], []
    base_b = os.path.join(library, ".caltrash", "b")
    if os.path.isdir(base_b):
        for name in os.listdir(base_b):
            bdir = os.path.join(base_b, name)
            if not os.path.isdir(bdir):
                continue
            try:
                book_id = int(name)
                mtime = os.stat(bdir).st_mtime
            except (ValueError, OSError):
                continue
            title, author = _trash_opf_meta(
                os.path.join(bdir, "metadata.opf"))
            books.append(TrashEntry(book_id, title, author,
                                    os.path.join(bdir, "cover.jpg"), mtime))
    base_f = os.path.join(library, ".caltrash", "f")
    if os.path.isdir(base_f):
        for name in os.listdir(base_f):
            fdir = os.path.join(base_f, name)
            if not os.path.isdir(fdir):
                continue
            try:
                book_id = int(name)
                mtime = os.stat(fdir).st_mtime
            except (ValueError, OSError):
                continue
            meta = {}
            fmts = set()
            try:
                entries = os.listdir(fdir)
            except OSError:
                continue
            for fname in entries:
                fpath = os.path.join(fdir, fname)
                if not os.path.isfile(fpath):
                    continue
                if fname == "metadata.json":
                    try:
                        with open(fpath, "rb") as f:
                            meta = json.loads(f.read().decode("utf-8"))
                    except Exception:
                        meta = {}
                else:
                    fmts.add(fname.upper())
            if fmts:
                authors = meta.get("authors") or ["Unknown"]
                formats.append(TrashEntry(
                    book_id, meta.get("title") or "Unknown",
                    authors[0] if authors else "Unknown", "", mtime,
                    tuple(fmts)))
    return books, formats


def _series_values(val):
    """calibre _get_series_values 口径：'Series [1.5]' → ('Series', 1.5)。"""
    import re

    pat = re.compile(r"(.*)\s+\[([.0-9]+)\]$")
    if not val:
        return val, None
    m = pat.match(str(val).strip())
    if m is not None:
        try:
            return m.group(1), float(m.group(2))
        except ValueError:
            return val, None
    return val, None


def _replace_item(cur, old_name, new_names):
    """把当前值中的 old_name 替换为 new_names（多值保序去重，单值直替）。"""
    if isinstance(cur, (list, tuple)):
        vals = list(cur)
        for i, v in enumerate(vals):
            if str(v) == str(old_name):
                vals[i:i + 1] = list(new_names)
                break
        else:
            for i, v in enumerate(vals):
                if str(v).lower() == str(old_name).lower():
                    vals[i:i + 1] = list(new_names)
                    break
        seen, out = set(), []
        for v in vals:
            lv = str(v).lower()
            if lv in seen:
                continue
            seen.add(lv)
            out.append(v)
        return out
    return new_names[0]


def _category_tables(category, fm):
    """(主表, 链接表)；自定义列走 custom_column_N。"""
    std = {
        "authors": ("authors", "books_authors_link"),
        "publisher": ("publishers", "books_publishers_link"),
        "publishers": ("publishers", "books_publishers_link"),
        "series": ("series", "books_series_link"),
        "tags": ("tags", "books_tags_link"),
        "languages": ("languages", "books_languages_link"),
        "rating": ("ratings", "books_ratings_link"),
    }
    if category in std:
        return std[category]
    if category.startswith("#") and category in fm:
        colnum = int(fm[category]["colnum"])
        return (f"custom_column_{colnum}", f"books_custom_column_{colnum}_link")
    return (None, None)


class _FieldsView:

    def __init__(self, channel):
        self._ch = channel

    def get(self, key):
        if not str(key).startswith("#") or key not in self._ch.custom_field_meta():
            return None
        meta = self._ch.custom_field_meta()[key]
        if meta.get("colnum") is None:  # #label_index：无独立表/链接
            return None
        colnum = int(meta["colnum"])
        direct, exists = self._ch.custom_col_tables(colnum)
        if not exists:
            return None
        if direct:
            # 直存型：custom_column_N(id, book, value)
            rows = self._ch.sql(
                f"SELECT id, book, value FROM custom_column_{colnum}")
            col_book_map = {}
            for rid, book, val in rows:
                col_book_map.setdefault(rid, []).append(book)
            table = CustomTable({rid: val for rid, book, val in rows},
                                col_book_map)
            return FieldHandle(table)
        # 链接型
        try:
            id_map = {vid: val for vid, val in self._ch.sql(
                f"SELECT id, value FROM custom_column_{colnum}")}
        except Exception:
            id_map = {}
        try:
            pairs = self._ch.sql(
                f"SELECT value, book FROM books_custom_column_{colnum}_link")
        except Exception:
            pairs = []
        col_book_map = {}
        for value_id, book in pairs:
            col_book_map.setdefault(value_id, []).append(book)
        return FieldHandle(CustomTable(id_map, col_book_map))
