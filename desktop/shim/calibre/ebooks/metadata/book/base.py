# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.book.base：Metadata POJO。

mybooks 消费面（v4.8 实际调用 + Phase 2 写路径需要）：
- 属性读（title/authors/tags/rating/...）、`set(field, val, extra=)`、
  `smart_update(other, replace_metadata=)`、`is_null(field)`、`deepcopy()`、
  `cover_data` 二元组、`get(key, default)`；
- 自定义列：user_metadata 字典（get/set_user_metadata、get_all_user_metadata、
  get_extra），`mi.set('#label', val, extra=)` / `mi.get('#label')` 语义与真值一致；
- 标识符：get_identifiers/set_identifiers + isbn 属性走 identifiers。
真 calibre 对未定义属性抛 AttributeError；这里用显式可空白名单保持该语义。
"""
import copy
import datetime

_NULLABLE_FIELDS = {
    "title", "title_sort", "authors", "author_sort", "author_sort_map", "tags",
    "rating", "publisher", "comments", "languages", "identifiers", "series",
    "series_index", "pubdate", "timestamp", "last_modified", "uuid", "path",
    "book_id", "id", "cover", "cover_data", "has_cover", "format_metadata",
    "formats", "application_id", "user_metadata", "isbn", "author_map",
    "link_maps", "category_urls", "user_categories", "main_format",
    "other_formats", "pages",
}

# 真值 NULL_VALUES（is_null 判定用；title/author_sort 的 Unknown 视为空）
_NULL_VALUES = {
    "title": "Unknown", "author_sort": "Unknown", "language": "und",
    "tags": [], "identifiers": {}, "languages": [], "authors": ["Unknown"],
    "author_sort_map": {}, "cover_data": (None, None), "user_metadata": {},
    "user_categories": {}, "link_maps": {}, "device_collections": [],
}


def _(s):
    return s


class Metadata:

    def __init__(self, title=None, authors=(), other=None, template_cache=None):
        self.title = title or _("Unknown")
        if isinstance(authors, str):
            self.authors = [authors] if authors else ["Unknown"]
        else:
            self.authors = list(authors or []) or ["Unknown"]
        self.author = list(self.authors)
        self.author_sort = "Unknown"
        self.author_sort_map = {}
        self.title_sort = None
        self.tags = []
        self.rating = None
        self.publisher = None
        self.comments = None
        self.languages = []
        self.identifiers = {}
        self.series = None
        self.series_index = None
        self.pubdate = None
        self.timestamp = datetime.datetime.now(datetime.timezone.utc)
        self.last_modified = datetime.datetime.now(datetime.timezone.utc)
        self.uuid = None
        self.path = None
        self.book_id = None
        self.id = None
        self.cover = None
        self.cover_data = (None, None)
        self.has_cover = ""
        self.format_metadata = {}
        self.formats = None
        self.application_id = None
        self.user_metadata = {}

    # ---- 属性语义 ----

    def __getattr__(self, name):
        # 仅在常规属性查找失败时调用
        um = self.__dict__.get("user_metadata") or {}
        if name in um:
            return um[name].get("#value#")
        if name.startswith("#") and name.endswith("_index"):
            base = name[:-6]
            if base in um:
                return um[base].get("#extra#")
        if name in _NULLABLE_FIELDS:
            return None
        raise AttributeError(name)

    def get(self, key, default=None):
        """真值：仅属性不存在时返回 default；值存在但为 None 时返回 None。"""
        try:
            return getattr(self, key)
        except AttributeError:
            return default

    def __contains__(self, key):
        try:
            getattr(self, key)
            return True
        except AttributeError:
            return False

    @property
    def all_field_keys(self):
        return tuple(self.__dict__.keys())

    @property
    def isbn(self):
        return (self.identifiers or {}).get("isbn") or ""

    @isbn.setter
    def isbn(self, val):
        """真值：isbn 是 top-level identifier，赋值直接写 identifiers。"""
        if not isinstance(self.__dict__.get("identifiers"), dict):
            self.identifiers = {}
        if val:
            self.identifiers["isbn"] = val
        else:
            self.identifiers.pop("isbn", None)

    @property
    def language(self):
        """真值：language = languages[0]，空为 'und'。"""
        langs = self.__dict__.get("languages") or []
        return langs[0] if langs else "und"

    @language.setter
    def language(self, val):
        if val and str(val).lower() != "und":
            self.languages = [val]
        else:
            self.languages = []

    # ---- calibre 方法面 ----

    def set(self, key, val, extra=None):
        """calibre Metadata.set：isbn→identifiers、series 元组拆分、
        user_metadata 键写 #value#/#extra#。"""
        value = val
        if key in self.user_metadata:
            self.user_metadata[key]["#value#"] = value
            self.user_metadata[key]["#extra#"] = extra
            return True
        if key == "isbn":
            if not self.identifiers:
                self.identifiers = {}
            if value:
                self.identifiers["isbn"] = value
            else:
                self.identifiers.pop("isbn", None)
            return True
        if key == "series" and isinstance(value, (tuple, list)):
            if value:
                self.series = value[0]
                self.series_index = value[1] if len(value) > 1 else None
            else:
                self.series = None
                self.series_index = None
            return True
        if key == "title_sort":
            self.title_sort = value
            return True
        setattr(self, key, value)
        return True

    def smart_update(self, other, replace_metadata=False):
        """真值语义：other 非空字段覆盖 self（replace=True 全量替换）。

        关键点（7.6 实测，mybooks autofill/扫描合并依赖）：
        - 两种模式都会复制 cover_data（取字节更长的一份）；
        - replace=True：tags/identifiers/user_metadata 全量替换；
        - replace=False：tags/user_metadata 大小写不敏感合并（保留 other 大小写），
          identifiers 合并，comments 取更长文本，languages 非 'und' 才覆盖；
        - series 为空时清空 series_index。
        """
        if other is None:
            return
        unknown = "Unknown"
        otitle = getattr(other, "title", None)
        if otitle and otitle != unknown:
            self.title = otitle
            if hasattr(other, "title_sort"):
                self.title_sort = other.title_sort

        oa = list(getattr(other, "authors", None) or [])
        self_unknown = (not self.authors or self.authors == [unknown])
        if oa and (oa[0] != unknown or self_unknown):
            self.authors = oa
            if hasattr(other, "author_sort_map"):
                self.author_sort_map = dict(
                    getattr(other, "author_sort_map", None) or {})
            if hasattr(other, "author_sort"):
                self.author_sort = other.author_sort

        simple_fields = ("series", "series_index", "rating", "publisher",
                         "pubdate", "timestamp", "last_modified",
                         "title_sort")

        def non_null(src, attr, default=None):
            value = getattr(src, attr, default)
            if value in (None, [], {}, ""):
                return default
            return value

        if replace_metadata:
            for attr in simple_fields:
                setattr(self, attr,
                        getattr(other, attr,
                                1.0 if attr == "series_index" else None))
            self.tags = list(getattr(other, "tags", None) or [])
            self.cover_data = (getattr(other, "cover_data", (None, None))
                               or (None, None))
            if hasattr(other, "get_all_user_metadata"):
                self.set_all_user_metadata(
                    other.get_all_user_metadata(make_copy=True))
            if callable(getattr(other, "get_identifiers", None)):
                self.set_identifiers(other.get_identifiers())
            if getattr(other, "comments", None) is not None:
                self.comments = other.comments
        else:
            for attr in simple_fields:
                value = non_null(other, attr)
                if value is not None:
                    setattr(self, attr, value)

            other_tags = list(getattr(other, "tags", None) or [])
            if other_tags:
                self_low = [str(t).lower() for t in (self.tags or [])]
                merged = list(self.tags or [])
                for tag in other_tags:
                    low = str(tag).lower()
                    if low in self_low:
                        merged[self_low.index(low)] = tag
                    else:
                        merged.append(tag)
                        self_low.append(low)
                self.tags = merged

            other_cover = getattr(other, "cover_data", None)
            if other_cover and other_cover[-1]:
                self_cover = self.cover_data or (None, None)
                if len(other_cover[-1]) > len(self_cover[-1] or b""):
                    self.cover_data = other_cover

            if hasattr(other, "get_all_user_metadata"):
                for key, meta in (other.get_all_user_metadata(
                        make_copy=True) or {}).items():
                    # 先取 self 原值，set_user_metadata 会用 other 的整份 meta 覆盖
                    self_vals = list(self.get(key, []) or [])
                    self.set_user_metadata(key, meta)
                    if meta.get("datatype") == "text" and meta.get("is_multiple"):
                        other_vals = list(other.get(key, []) or [])
                        self_low = [str(t).lower() for t in self_vals]
                        merged = list(self_vals)
                        for val in other_vals:
                            low = str(val).lower()
                            if low in self_low:
                                merged[self_low.index(low)] = val
                            else:
                                merged.append(val)
                                self_low.append(low)
                        self.set(key, merged)

            my_comments = getattr(self, "comments", "") or ""
            other_comments = getattr(other, "comments", "") or ""
            if len(other_comments.strip()) > len(my_comments.strip()):
                self.comments = other_comments

            if callable(getattr(other, "get_identifiers", None)):
                idents = self.get_identifiers()
                idents.update({k: v for k, v in other.get_identifiers().items()
                               if v is not None})
                self.set_identifiers(idents)

        other_lang = list(getattr(other, "languages", None) or [])
        if other_lang and other_lang != ["und"]:
            self.languages = other_lang
        if not getattr(self, "series", None):
            self.series_index = None

    def is_null(self, field):
        """calibre Metadata.is_null：未知/假值/空值（title=Unknown 也算空）。"""
        try:
            val = getattr(self, field)
        except AttributeError:
            return True
        try:
            return not val or val == _NULL_VALUES.get(field)
        except Exception:
            return val is None

    def deepcopy(self, only_cover=False, only_other=False):
        """calibre Metadata.deepcopy：完整拷贝（封面数据按引用拷）。"""
        mi = Metadata(self.title, list(self.authors))
        for key, value in self.__dict__.items():
            if only_cover and key != "cover_data":
                continue
            if only_other and key == "cover_data":
                continue
            if key == "user_metadata":
                mi.user_metadata = copy.deepcopy(value)
                continue
            try:
                setattr(mi, key, copy.copy(value))
            except Exception:
                setattr(mi, key, value)
        return mi

    # ---- 自定义列 ----

    def set_user_metadata(self, field, metadata):
        if field is None or not str(field).startswith("#"):
            raise AttributeError("Custom field name %r must begin with '#'"
                                 % (field,))
        if metadata is None:
            return
        m = dict(metadata)
        if "#value#" not in m:
            if m.get("datatype") == "text" and m.get("is_multiple"):
                m["#value#"] = []
            else:
                m["#value#"] = None
        self.user_metadata[field] = m

    def set_all_user_metadata(self, metadata):
        if metadata is None:
            return
        um = {}
        for key, meta in metadata.items():
            m = dict(meta)
            if "#value#" not in m:
                if m.get("datatype") == "text" and m.get("is_multiple"):
                    m["#value#"] = []
                else:
                    m["#value#"] = None
            um[key] = m
        self.user_metadata = um

    def get_user_metadata(self, field, make_copy):
        m = self.user_metadata.get(field)
        if m is None:
            return None
        return copy.deepcopy(m) if make_copy else m

    def get_all_user_metadata(self, make_copy):
        if not make_copy:
            return self.user_metadata
        return copy.deepcopy(self.user_metadata)

    def get_extra(self, field, default=None):
        m = self.user_metadata.get(field)
        if m is None:
            raise AttributeError(
                "Metadata object has no attribute named: " + repr(field))
        return m.get("#extra#", default)

    def custom_field_keys(self):
        return iter(self.user_metadata)

    # ---- 标识符 ----

    def get_identifiers(self):
        return copy.deepcopy(self.identifiers or {})

    def set_identifiers(self, identifiers):
        cleaned = {str(k).lower(): v for k, v in (identifiers or {}).items()
                   if k and v}
        self.identifiers = cleaned

    def set_identifier(self, typ, val):
        typ = str(typ or "").lower()
        if not typ:
            return
        self.identifiers.pop(typ, None)
        if val:
            self.identifiers[typ] = val

    def has_identifier(self, typ):
        return typ in (self.identifiers or {})

    # ---- 兼容占位 ----

    def format_field(self, key, series_with_index=True):
        return None, False

    def to_html(self):
        return "<p>%s</p>" % (self.comments or "")

    def __str__(self):
        return "%s by %s" % (self.title, " & ".join(self.authors or []))

    def __repr__(self):
        return "Metadata(%r, %r)" % (self.title, self.authors)
