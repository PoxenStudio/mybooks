# -*- coding: utf-8 -*-
"""get_categories 等价物：Category 对象（slots）+ 分类字典构建。

真值依据（WSL 7.6 探针）：
- dict 键序：authors, languages, series, formats, publisher, rating, news,
  tags, identifiers, #自定义列（建列序）
- 条目 repr = f"{name}:{count}:{id}:{state}:{category}:{search_expression}"
- as_dict 含 is_hierarchical('')/is_editable(True)/is_searchable(True)/
  id_set(set)/avg_rating/sort/use_sort_as_name(False)/original_name/original_categories
- rating 条目 name 用 ★ 星号（★*(值/2)，与 diff 对拍校准）
"""
import datetime

from .channel import get_channel


class Category:

    __slots__ = ("name", "original_name", "id", "count", "state",
                 "is_hierarchical", "is_editable", "is_searchable", "id_set",
                 "avg_rating", "sort", "use_sort_as_name", "category",
                 "search_expression", "original_categories", "text")

    def __init__(self, name, category, id=None, count=0, sort=None,
                 id_set=None, avg_rating=None, is_editable=True):
        self.name = name
        self.original_name = name
        self.id = id
        self.count = count
        self.state = 0
        self.is_hierarchical = False
        self.is_editable = is_editable
        self.is_searchable = True
        self.id_set = id_set or set()
        self.avg_rating = avg_rating
        self.sort = sort if sort is not None else name
        self.use_sort_as_name = False
        self.category = category
        self.search_expression = None
        self.original_categories = None
        self.text = None

    def __repr__(self):
        return "%s:%s:%s:%s:%s:%s" % (
            self.name, self.count, self.id, self.state, self.category,
            self.search_expression)

    def as_dict(self):
        return {
            "name": self.name, "original_name": self.original_name,
            "id": self.id, "count": self.count, "state": self.state,
            "is_hierarchical": self.is_hierarchical,
            "is_editable": self.is_editable,
            "is_searchable": self.is_searchable, "id_set": self.id_set,
            "avg_rating": self.avg_rating, "sort": self.sort,
            "use_sort_as_name": self.use_sort_as_name,
            "category": self.category,
            "search_expression": self.search_expression,
            "original_categories": self.original_categories,
        }


# get_categories 的键序（7.6 真值；#开头自定义列按建列序追加在标准分类后）
_CATEGORY_KEY_ORDER = [
    "authors", "languages", "series", "formats", "publisher", "rating",
    "news", "tags", "identifiers", "ondevice", "search",
]

# calibre_langcode_to_name 常用语言显示名（真值 categories 用名称而非 ISO 码）
_LANG_NAMES = {
    "zho": "Chinese", "chi": "Chinese", "eng": "English", "jpn": "Japanese",
    "kor": "Korean", "fra": "French", "fre": "French", "deu": "German",
    "ger": "German", "rus": "Russian", "spa": "Spanish", "ita": "Italian",
    "por": "Portuguese", "ara": "Arabic", "hin": "Hindi", "nld": "Dutch",
    "dut": "Dutch", "pol": "Polish", "swe": "Swedish", "tur": "Turkish",
    "vie": "Vietnamese", "tha": "Thai", "ind": "Indonesian",
    "ukr": "Ukrainian", "ces": "Czech", "cze": "Czech", "dan": "Danish",
    "ell": "Greek", "gre": "Greek", "fin": "Finnish", "heb": "Hebrew",
    "hun": "Hungarian", "nor": "Norwegian", "ron": "Romanian",
    "rum": "Romanian", "slo": "Slovak", "slk": "Slovak", "srp": "Serbian",
    "bul": "Bulgarian", "cat": "Catalan", "hrv": "Croatian",
    "lat": "Latin", "und": "Unknown", "mul": "Multiple languages",
}


def lang_display(code):
    """语言 ISO 码 → 显示名（未收录时回退原码）。"""
    if not code:
        return code
    return _LANG_NAMES.get(str(code).lower(), code)


def _is_category_column(meta):
    """该自定义列是否进 get_categories。

    真值（P2-3）：普通列看 is_category；composite 列的 is_category 恒 False
    （即使 make_category=true，7.6 实测），真正的开关在 display.make_category。
    """
    if meta.get("is_category"):
        return True
    if meta.get("datatype") != "composite":
        return False
    return bool((meta.get("display") or {}).get("make_category"))


def get_categories(channel, field_metadata, book_ids=None):
    ch = channel
    out = {}
    # 键序 = 7.6 真值：authors, languages, series, formats, publisher, rating,
    # news, tags, identifiers, #自定义列（label 字母序）
    out["authors"] = _category_from_table(
        ch, "authors", "authors", "books_authors_link", "author",
        with_avg_rating=True, sort_col="sort")
    out["languages"] = _category_from_table(
        ch, "languages", "languages", "books_languages_link", "lang_code",
        name_col="lang_code", display_func=lang_display)
    out["series"] = _category_from_table(
        ch, "series", "series", "books_series_link", "series")
    out["formats"] = _formats_category(ch)
    out["publisher"] = _category_from_table(
        ch, "publisher", "publishers", "books_publishers_link", "publisher")
    out["rating"] = _rating_category(ch)
    out["news"] = []
    out["tags"] = _category_from_table(
        ch, "tags", "tags", "books_tags_link", "tag")
    out["identifiers"] = _identifiers_category(ch)
    # 自定义列：真值后端按 `for label_ in sorted(label_map)` 追加，即 label
    # 字母序（不是 colnum 序，P2-3）。
    customs = sorted(
        ((k, v) for k, v in field_metadata.custom_field_metadata().items()
         if _is_category_column(v)),
        key=lambda kv: str(kv[1].get("label") or kv[0][1:]))
    # composite 分类只发一次批量 RPC（每列一次会放大成 N 次 server 往返，M5）
    comp_keys = [key for key, meta in customs
                 if meta.get("datatype") == "composite"]
    comp_values = ch.composite_values(comp_keys) if comp_keys else {}
    for key, meta in customs:
        out[key] = _custom_category(ch, key, meta, comp_values)
    if book_ids is not None:
        allowed = set(book_ids)
        for key, items in out.items():
            filtered = []
            for item in items:
                keep = set(item.id_set or ()) & allowed
                if not keep:
                    continue
                item.id_set = keep
                item.count = len(keep)
                filtered.append(item)
            out[key] = filtered
    return out


def composite_value_parts(val, sep):
    """composite 行值 → 分类值列表。

    真值（7.6 CompositeTable.get_categories）：is_multiple 时按 cache_to_list
    拆分并 strip 每项；单值列整串即一项（不拆、不 strip）。
    """
    if sep:
        return [x.strip() for x in str(val or "").split(sep)]
    return [val]


def _identifiers_category(ch):
    """identifiers 分类：按 scheme 计数，条目 id=None（7.6 真值）。"""
    try:
        rows = ch.sql(
            "SELECT type, COUNT(DISTINCT book) FROM identifiers GROUP BY type")
    except Exception:
        return []
    items = []
    for scheme, count in rows:
        id_sets = {bid for bid, in ch.sql(
            "SELECT DISTINCT book FROM identifiers WHERE type=?", (scheme,))}
        items.append(Category(scheme, "identifiers", id=None, count=count,
                              sort=scheme, id_set=id_sets))
    return items


def _category_from_table(ch, category, table, link_table, fk_col,
                         with_avg_rating=False, name_col="name",
                         display_func=None, sort_col=None):
    from ..utils.icu import sort_key as _sk

    extra_col = ", t.%s" % sort_col if sort_col else ""
    try:
        rows = ch.sql(
            f"SELECT t.id, t.{name_col}{extra_col}, "
            f"COUNT(DISTINCT l.book) FROM {table} t "
            f"JOIN {link_table} l ON l.{fk_col} = t.id "
            f"GROUP BY t.id")
    except Exception:
        return []
    avg = {}
    if with_avg_rating:
        try:
            for aid, avg_val in ch.sql(
                    "SELECT l.author, AVG(r.rating)/2.0 FROM books_authors_link l "
                    "JOIN books_ratings_link br ON br.book = l.book "
                    "JOIN ratings r ON r.id = br.rating GROUP BY l.author"):
                avg[aid] = avg_val
        except Exception:
            avg = {}
    id_sets = {}
    try:
        for aid, bid in ch.sql(
                f"SELECT {fk_col}, book FROM {link_table}"):
            id_sets.setdefault(aid, set()).add(bid)
    except Exception:
        pass
    items = []
    for row in rows:
        if sort_col:
            tid, name, _sort_val, count = row
        else:
            tid, name, count = row
            _sort_val = None
        # calibre 作者名管道约定：表内存 |，展示转回 ,
        display = name.replace("|", ",") if category == "authors" else name
        if display_func is not None:
            display = display_func(display)
        sort_val = _sort_val if _sort_val else display
        if category == "authors":
            sort_val = str(sort_val).replace("|", ",")
        items.append(Category(display, category, id=tid, count=count,
                              sort=sort_val, id_set=id_sets.get(tid),
                              avg_rating=avg.get(tid)))
    # 真值：条目按 ICU collation 次序（shim 用 sort_key 兜底，CJK 次序为已知差异）
    items.sort(key=lambda it: _sk(it.sort))
    return items


def _rating_category(ch):
    """真值（7.6 categories merger）：同星数条目**合并**为一个 Tag。"""
    try:
        rows = ch.sql(
            "SELECT r.id, r.rating, COUNT(l.book) FROM ratings r "
            "JOIN books_ratings_link l ON l.rating = r.id GROUP BY r.id")
    except Exception:
        return []
    groups = {}
    for rid, value, count in rows:
        stars = int(value // 2)
        g = groups.setdefault(stars, {"ids": [], "books": set()})
        g["ids"].append(rid)
        g["books"] |= {bid for bid, in ch.sql(
            "SELECT book FROM books_ratings_link WHERE rating=?", (rid,))}
    items = []
    for stars in sorted(groups):
        g = groups[stars]
        name = "\u2605" * stars
        items.append(Category(name, "rating", id=min(g["ids"]),
                              count=len(g["books"]), sort=name,
                              id_set=g["books"]))
    return items


def _formats_category(ch):
    try:
        rows = ch.sql(
            "SELECT d.format, COUNT(DISTINCT d.book) FROM data d "
            "GROUP BY d.format ORDER BY d.format")
    except Exception:
        return []
    items = []
    for fmt, count in rows:
        id_sets = {bid for bid, in ch.sql(
            "SELECT DISTINCT book FROM data WHERE format=?", (fmt,))}
        # 真值：formats 条目 id=None
        items.append(Category(fmt, "formats", id=None, count=count, sort=fmt,
                              id_set=id_sets))
    return items


def _custom_category(ch, key, meta, comp_values=None):
    if meta.get("datatype") == "composite":
        return _composite_category(ch, key, meta, comp_values)
    if meta.get("datatype") == "rating":
        return _custom_rating_category(ch, key, meta)
    colnum = int(meta["colnum"])
    table = f"custom_column_{colnum}"
    link = f"books_custom_column_{colnum}_link"
    try:
        rows = ch.sql(
            f"SELECT t.id, t.value, COUNT(l.book) FROM {table} t "
            f"JOIN {link} l ON l.value = t.id GROUP BY t.id ORDER BY t.value")
    except Exception:
        return []
    items = []
    for tid, value, count in rows:
        id_sets = {bid for bid, in ch.sql(
            f"SELECT book FROM {link} WHERE value=?", (tid,))}
        items.append(Category(value, key, id=tid, count=count, sort=value,
                              id_set=id_sets))
    return items


def _custom_rating_category(ch, key, meta):
    """自定义 rating 列（normalized=True → is_category，P2-1）。

    真值（7.6 RatingTable.get_categories 口径）：条目 name/sort = 星级串
    （rating_to_stars，display.allow_half_stars 时奇数评分带半星 U+2BE8），
    id = 值行 id，avg_rating = 评分/2.0。
    mybooks 调用 get_categories() 默认 sort='name'；真值对 rating 类型会切
    sort_on='rating' + reverse=True（键 (-avg, sort_key(name)) 反转），等效于
    **按 avg_rating 升序**（7.6 实测 4★ 在 5★ 前）。
    """
    from ..ebooks.metadata import rating_to_stars
    from ..utils.icu import sort_key as _sk

    colnum = int(meta["colnum"])
    table = f"custom_column_{colnum}"
    link = f"books_custom_column_{colnum}_link"
    try:
        rows = ch.sql(
            f"SELECT t.id, t.value, COUNT(l.book) FROM {table} t "
            f"JOIN {link} l ON l.value = t.id GROUP BY t.id")
    except Exception:
        return []
    items = []
    allow_half = bool((meta.get("display") or {}).get("allow_half_stars"))
    for tid, value, count in rows:
        id_sets = {bid for bid, in ch.sql(
            f"SELECT book FROM {link} WHERE value=?", (tid,))}
        stars = rating_to_stars(value, allow_half_stars=allow_half)
        try:
            avg = float(value) / 2.0
        except (TypeError, ValueError):
            avg = None
        items.append(Category(stars, key, id=tid, count=count, sort=stars,
                              id_set=id_sets, avg_rating=avg))
    items.sort(key=lambda it: (-(it.avg_rating or 0.0), _sk(it.sort)),
               reverse=True)
    return items


def _composite_category(ch, key, meta, comp_values=None):
    """composite 分类（真值 CompositeTable.get_categories 等价物，P2-3）。

    值只能由 calibre 模板引擎渲染 → 由调用方经 Channel.composite_values
    一次批量取好后传入（无 calibre 时是 {}，分类为空）。真值条目的 id 是
    **值字符串**（不是 int），is_editable=False；is_multiple 时按
    cache_to_list 拆分、strip、跳过空串，排序用 ICU sort_key。
    """
    from ..utils.icu import sort_key as _sk

    ism = meta.get("is_multiple")
    sep = ism.get("cache_to_list") if isinstance(ism, dict) else None
    values = (comp_values or {}).get(key) or {}
    id_map = {}
    for bid, val in values.items():
        for part in composite_value_parts(val, sep):
            if not part:
                continue
            id_map.setdefault(part, set()).add(bid)
    items = [
        Category(value, key, id=value, count=len(books), sort=value,
                 id_set=books, is_editable=False)
        for value, books in id_map.items()
    ]
    items.sort(key=lambda it: _sk(it.sort))
    return items
