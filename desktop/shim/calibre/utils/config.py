# -*- coding: utf-8 -*-
"""calibre.utils.config：tweaks（行为开关字典，缺省取 mybooks 关心的子集）。"""


class Tweaks(dict):

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)

    def get(self, key, default=None):
        return dict.get(self, key, default)


tweaks = Tweaks({
    "title_sort_fields": ["title", "kobo_title_sort"],
    "title_sort_reading_order": ["forward", "reverse"],
    "author_sort_copy_method": "comma",
    "cover_min_edges": 20,
    "cover_max_ratio": 4.0,
    "lrf_title": None,
    "worker_limit_priority": "low",
    "gui_cover_socket_timeout": 5,
    "saved_search_marked_book_label": "marked",
})
