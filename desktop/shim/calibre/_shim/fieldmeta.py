# -*- coding: utf-8 -*-
"""FieldMetadata：calibre 的 field_metadata 等价物。

标准字段直接嵌 7.6 真值（_std_fm_gen.py，从 WSL 真值快照提取——
键集/is_multiple/rec_index 逐字节一致）；自定义列运行时来自 db preferences
（calibre 建列时自己写入，形状即真值）。
"""
from .channel import STANDARD_FIELD_MAP, TAIL_FIELD_MAP
from ._std_fm_gen import _STANDARD_META


class FieldMetadata(dict):

    # 7.6 真值顺序（fm 构建序过滤可排序类型；非字母序，勿改 sorted）
    _SORTABLE_TRUTH = [
        "authors", "languages", "series", "formats", "publisher", "rating",
        "tags", "identifiers", "author_sort", "au_map", "comments", "cover",
        "id", "last_modified", "ondevice", "path", "pubdate", "marked",
        "in_tag_browser", "series_index", "series_sort", "sort", "size",
        "timestamp", "title", "uuid",
    ]

    def __init__(self, meta):
        super().__init__()
        full = meta or {}
        # 标准字段：7.6 真值常量；rec_index 以 prefs 布局为准（10+ 自定义列时
        # 尾部槽位会整体后移，硬编码会撞上自定义列）。无 prefs / prefs 过期时
        # channel.effective_field_meta() 会补上动态计算的尾部 4 槽 rec_index，
        # 这里统一覆盖 _std_fm_gen 的固定默认值（31-34）。
        for key, m in _STANDARD_META.items():
            self[key] = dict(m)
            f = full.get(key)
            if isinstance(f, dict) and f.get("rec_index") is not None:
                self[key]["rec_index"] = f["rec_index"]
        # 自定义列（prefs 里的 #label / #label_index 原样收录）；另外收录
        # prefs 里 _STANDARD_META 之外的标准字段（calibre 9.x 的 pages 等），
        # 否则 field_for('pages') 会 KeyError（P2-11）。
        for key, m in full.items():
            if not isinstance(m, dict):
                continue
            k = str(key)
            if k.startswith("#") or m.get("is_custom"):
                self[k] = dict(m)
            elif k not in self and m.get("kind") == "field":
                self[k] = dict(m)
        self._sortable = None

    # ---- calibre 兼容面 ----

    def sortable_field_keys(self):
        if self._sortable is None:
            known = [k for k in self._SORTABLE_TRUTH if k in self]
            customs = sorted(
                (k for k, v in self.items()
                 if v.get("is_custom") and v.get("datatype") in
                 ("text", "datetime", "int", "float", "rating", "bool",
                  "enumeration", "comments")),
                key=lambda k: self[k].get("rec_index", 0))
            self._sortable = known + customs
        return self._sortable

    def searchable_field_keys(self):
        return sorted(k for k, v in self.items() if v.get("is_category"))

    def custom_field_metadata(self):
        return {k: v for k, v in self.items() if v.get("is_custom")}

    def get_label(self, key):
        m = self.get(key)
        return m.get("label") if m else None

    def key_to_label(self, key):
        m = self.get(key)
        return m.get("label") if m else None

    def label_to_key(self, label):
        for k, v in self.items():
            if v.get("label") == label:
                return k
        return None

    def is_custom_field(self, key):
        m = self.get(key)
        return bool(m and m.get("is_custom"))

    def is_ignorable_field(self, key):
        """真值（7.6 探针）：自定义列（# 开头）为 ignorable，标准字段均否。"""
        return str(key).startswith("#")

    def ignorable_field_keys(self):
        return [k for k in self if self.is_ignorable_field(k)]
