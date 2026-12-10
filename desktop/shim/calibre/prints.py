# -*- coding: utf-8 -*-
"""calibre.prints：带 level 前缀的打印工具。"""
import sys


def prints(*args, **kwargs):
    level = kwargs.pop("level", None)
    sep = kwargs.pop("sep", " ")
    end = kwargs.pop("end", "\n")
    file = kwargs.pop("file", sys.stdout)
    if level is not None:
        file.write(str(level) + " ")
    file.write(sep.join(str(a) for a in args) + end)
