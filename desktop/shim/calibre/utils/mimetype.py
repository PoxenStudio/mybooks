# -*- coding: utf-8 -*-
"""guess_type：mybooks 用的 extension-or-URL 辅助函数（非完整 calibre 契约）。

返回形状对齐真值：`calibre.guess_type` 等价于 `mimetypes.guess_type()`，返回
`(mimetype, encoding)` 二元组，未识别时 `(None, None)`；调用方普遍写
`guess_type('a.' + fmt)[0]`（mybooks webserver/handlers/opds.py:315）。

与真 calibre 7.6（calibre-debug 实测）相比，下列扩展名→MIME 是有意保留的
mybooks/浏览器友好值，不要误以为本表已与真值逐项对齐：
- azw3: application/x-mobipocket-ebook     （真值 application/x-mobi8-ebook）
- azw:  application/vnd.amazon.ebook       （真值 application/x-mobipocket-ebook）
- cbz:  application/vnd.comicbook+zip      （真值 application/x-cbz）
- fb2:  application/x-fictionbook+xml      （真值 text/fb2+xml）
- fbz:  application/x-zip-compressed-fb2   （真值 (None, None)）
- rtf:  application/rtf                    （真值 text/rtf）
- lrf:  application/x-lrf                  （真值 application/x-sony-bbeb）
- txt:  application/x-tomee                （真值 text/plain）
- kfx:  application/vnd.amazon.mobi8-ebook （真值 (None, None)）
epub/mobi/pdf/djvu 与真值一致。

无扩展名/None 返回 `(None, None)` 是有意宽容：本函数不是纯扩展名工具，还接受
URL（忽略 query/fragment），供 OPDS acquisition link 等场景直接调用。
"""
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
        return (None, None)
    if ext_or_url.startswith("http:") or ext_or_url.startswith("https:"):
        path = ext_or_url.split("?")[0].split("#")[0]
    else:
        path = ext_or_url
    ext = path.rpartition(".")[2].lower()
    if not ext:
        return (None, None)
    return mimetypes.guess_type("x." + ext, strict=False)
