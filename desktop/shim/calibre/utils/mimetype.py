# -*- coding: utf-8 -*-
"""guess_type：对齐 calibre.guess_type 的薄封装（等价 mimetypes.guess_type）。

真 7.6 `calibre.guess_type` 就是 `mimetypes.guess_type(*args, **kwargs)`；
Python 3.13 的 mimetypes 自己处理 URL query/fragment、大小写 scheme 与复合
后缀（a.tar.gz），因此这里只做空值保护，不再手写路径/扩展名提取。
返回 `(mimetype, encoding)` 二元组，未识别时 `(None, None)`；裸格式名
`guess_type("epub")` 与真值一样返回 `(None, None)`，调用方普遍写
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

空/None 返回 `(None, None)` 是调用方便利保护（mimetypes 对空串也会返回
`(None, None)`）。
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
    return mimetypes.guess_type(str(ext_or_url), strict=False)
