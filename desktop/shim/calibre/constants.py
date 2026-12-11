# -*- coding: utf-8 -*-
"""calibre.constants 最小面（mybooks 只用 preferred_encoding）。"""
import sys

iswindows = sys.platform.startswith("win")
ismacos = sys.platform == "darwin"
islinux = sys.platform.startswith("linux")
isfrozen = False
isportable = isfrozen
preferred_encoding = "utf-8"
filesystem_encoding = "utf-8"
