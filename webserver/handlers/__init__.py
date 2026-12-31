#!/usr/bin/python
# -*- coding: UTF-8 -*-


def routes():
    from . import book
    from . import user
    from . import meta
    from . import static_files
    from . import opds
    from . import admin
    from . import scan
    from . import assistant
    from . import audio
    from . import mcp
    from . import barcode
    from . import toolbox
    from . import tts
    from . import koreader
    from . import annotations
    from . import weread

    routes = []
    routes += assistant.routes()
    routes += mcp.routes()
    routes += admin.routes()
    routes += barcode.routes()
    routes += scan.routes()
    routes += opds.routes()
    routes += book.routes()
    routes += user.routes()
    routes += meta.routes()
    routes += audio.routes()
    routes += toolbox.routes()
    routes += tts.routes()
    routes += koreader.routes()
    routes += annotations.routes()
    routes += weread.routes()
    routes += static_files.routes()
    return routes
