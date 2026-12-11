# -*- coding: utf-8 -*-
"""calibre.utils.magick.draw：thumbnail（mybooks import 为 generate_thumbnail）。

真值调用形状（mybooks static_files.py:163）：
  thumbnail(data, width=W, height=H, compression_quality=Q)[-1]
→ 返回二元组 (compression_type, data)，调用方取 [-1] 得字节。
"""
from ..img import scale_image


def thumbnail(data, width=60, height=80, compression_type=None,
              as_png=False, compression_quality=90):
    fmt = "png" if as_png else (compression_type or "jpeg")
    out = scale_image(data, width, height, fmt, as_png=as_png,
                      quality=compression_quality)
    return (fmt, out)
