# -*- coding: utf-8 -*-
"""calibre.ebooks.metadata.sources.update：patch_plugins（启动期钩子）。

shim 侧无内置元数据插件需要热修补——no-op。
"""


def patch_plugins(*args, **kwargs):
    return
