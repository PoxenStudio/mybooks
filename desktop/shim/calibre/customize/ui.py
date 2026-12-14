# -*- coding: utf-8 -*-
"""calibre.customize.ui：元数据插件注册面（读路径所需的最小注册表）。

configure_plugins()（mybooks main.py:224）消费：
- metadata_readers() → 带 .file_types 的插件列表
- can_set_metadata("djvu") → bool
- metadata_plugins({"identify"}) → 带 .name/.prefs 的插件（其中 Amazon.com 可设
  prefs）；插件名与真 calibre 一致（Google / Amazon.com / Open Library），
  mybooks api.py:14 的 _SOURCE_TO_PLUGIN 依赖 "Google"
- disable_plugin/enable_plugin('TXT to TXTZ')
D 区完整插件化（对接 mybooks 自带 cbz_meta/djvu_meta/uvz_meta）Phase 2。
"""


class _Prefs(dict):
    pass


class _PluginBase:

    # 真值：calibre Source 基类（base.py:217）默认 True，只有 Google 插件
    # （google.py:215）覆写 False。mybooks 有两个消费点：
    # - webserver/plugins/meta/calibre/api.py:126-127 仅在为 True 时执行
    #   `result.cover_url = plugin.get_cached_cover_url(...)`（False 时该属性
    #   保持未赋值）；
    # - webserver/plugins/meta/calibre/plugin.py:64 无条件读取
    #   `result.cover_url`——shim Metadata 对未赋值属性抛 AttributeError，
    #   整条 search_best 会被 except 吞掉返回 None（自动元数据填充失效）。
    # shim 不缓存任何封面 URL：get_cached_cover_url() 恒 None（flag=True 只会
    # 把 cover_url 赋成 None，不会假装有封面）。
    cached_cover_url_is_reliable = True

    def __init__(self, name, file_types=None, capabilities=()):
        self.name = name
        self.file_types = file_types or []
        self.capabilities = set(capabilities)
        self.prefs = _Prefs()
        self.enabled = True

    def get_cached_cover_url(self, identifiers=None):
        """真值语义：插件缓存的封面 URL（无缓存时 None）。shim 无缓存。"""
        return None

    @property
    def can_identify(self):
        return "identify" in self.capabilities

    @property
    def can_download_cover(self):
        return "cover" in self.capabilities

    @property
    def can_set_metadata(self):
        return "write" in self.capabilities


class _GooglePlugin(_PluginBase):
    # 真值：google.py:215 覆写 False（Google 缓存的封面 URL 常失效/返回占位图）
    cached_cover_url_is_reliable = False


_PLUGINS = [
    _PluginBase("Amazon.com", capabilities=("identify", "cover")),
    # 插件名必须是真值 "Google"（google.py:204）；mybooks
    # webserver/plugins/meta/calibre/api.py:14 的 _SOURCE_TO_PLUGIN 用它。
    _GooglePlugin("Google", capabilities=("identify", "cover")),
    _PluginBase("Douban Books", capabilities=("identify",)),
    _PluginBase("Open Library", capabilities=("identify", "cover")),
    # 真值：cbz/djvu/uvz 的 mybooks 插件只读元数据，不能回写（ebook-meta
    # 不支持写这些容器）。can_set_metadata 矩阵实测见下。
    _PluginBase("Comic Book metadata (cbz)", file_types=["cbz"],
                capabilities=("read",)),
    _PluginBase("DjVu metadata (djvu)", file_types=["djvu"],
                capabilities=("read",)),
    _PluginBase("UVZ metadata (uvz)", file_types=["uvz"],
                capabilities=("read",)),
    _PluginBase("TXT to TXTZ", file_types=["txt"], capabilities=()),
]

# 真 calibre 7.6 can_set_metadata 实测矩阵（True 的格式）
_WRITABLE_FORMATS = frozenset((
    "epub", "azw3", "mobi", "azw", "pdf", "fb2", "rtf", "odt", "htmlz",
    "docx", "pdb",
))

_DISABLED = set()


def all_metadata_plugins():
    return list(_PLUGINS)


def metadata_plugins(capabilities=None):
    caps = set(capabilities or ())
    out = []
    for p in _PLUGINS:
        if not p.enabled:
            continue
        if caps and not caps.issubset(p.capabilities):
            continue
        out.append(p)
    return out


def metadata_readers():
    return [p for p in _PLUGINS
            if p.enabled and p.file_types and "read" in p.capabilities]


def can_set_metadata(fmt):
    fmt = str(fmt).lower().lstrip(".")
    if fmt in _WRITABLE_FORMATS:
        return True
    return any(fmt in p.file_types and "write" in p.capabilities
               for p in _PLUGINS if p.enabled)


def get_file_type_metadata(stream, ext, *args, **kwargs):
    """读文件内嵌元数据（mybooks 的扫描版 cbz/djvu/uvz 走这里）。

    - djvu：frozen calibre 没有 djvu_rs，ebook-meta 读不了 → backend 进程用
      djvu_rs 直读（`_shim/djvu_meta.py`，与 mybooks 自带插件同口径）；
    - cbz/uvz：把 mybooks 自带的元数据插件注册进 calibre 配置后经 ebook-meta
      通道读取（纯 Python 插件，frozen calibre 可用）；
    - 插件缺失时返回空 Metadata，保留 mybooks 自己的文件名编目兜底——不能返回
      ebook-meta 对未知格式的「文件名当标题」结果。
    """
    from .._shim.channel import ensure_metadata_plugins

    fmt = str(ext or "").lower().lstrip(".")
    if fmt == "djvu":
        from .._shim.djvu_meta import read_metadata

        return read_metadata(stream)
    if not ensure_metadata_plugins():
        from ..ebooks.metadata.book.base import Metadata

        return Metadata()
    from ..ebooks.metadata.meta import get_metadata

    return get_metadata(stream, stream_type=fmt)


def disable_plugin(name):
    _DISABLED.add(name)
    for p in _PLUGINS:
        if p.name == name:
            p.enabled = False


def enable_plugin(name):
    _DISABLED.discard(name)
    for p in _PLUGINS:
        if p.name == name:
            p.enabled = True
