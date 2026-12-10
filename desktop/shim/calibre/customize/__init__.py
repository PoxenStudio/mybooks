# -*- coding: utf-8 -*-
"""calibre.customize 的 shim 包入口。

只提供插件基类占位：shim 自身的测试/工具会 import 服务端插件源
（`_shim/server_plugin.py` 的插件类继承 `Plugin`），真实 calibre 服务端
加载的是打包后的 zip，与这里无关。
"""


class Plugin:
    name = "Plugin"
    description = ""
    author = ""
    version = (0, 0, 0)
    minimum_calibre_version = (0, 0, 0)
    supported_platforms = []

    def __init__(self, path_to_zip_file=None):
        self.plugin_path = path_to_zip_file
        self.installation_type = None

    def initialize(self):
        pass
