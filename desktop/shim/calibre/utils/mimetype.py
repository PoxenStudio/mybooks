# -*- coding: utf-8 -*-
"""guess_type：mimetypes + calibre 常用电子书类型扩充。"""
import mimetypes

mimetypes.add_type("application/epub+zip", ".epub")
mimetypes.add_type("application/x-mobipocket-ebook", ".mobi")
mimetypes.add_type("application/vnd.amazon.ebook", ".azw")
mimetypes.add_type("application/x-mobipocket-ebook", ".azw3")
mimetypes.add_type("application/vnd.amazon.mobi8-ebook", ".kfx")
mimetypes.add_type("application/x-fictionbook+xml", ".fb2")
mimetypes.add_type("application/x-zip-compressed-fb2", ".fbz")
mimetypes.add_type("application/pdf", ".pdf")
mimetypes.add_type("application/vnd.comicbook+zip", ".cbz")
mimetypes.add_type("image/vnd.djvu", ".djvu")
mimetypes.add_type("application/x-tomee", ".txt")
mimetypes.add_type("application/rtf", ".rtf")
mimetypes.add_type("application/x-lrf", ".lrf")


def guess_type(ext_or_url):
    if not ext_or_url:
        return None
    if ext_or_url.startswith("http:") or ext_or_url.startswith("https:"):
        path = ext_or_url.split("?")[0]
    else:
        path = ext_or_url
    ext = path.rpartition(".")[2].lower()
    if not ext:
        return None
    return mimetypes.guess_type("x." + ext, strict=False)[0]
