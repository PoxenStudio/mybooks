# -*- coding: utf-8 -*-
"""calibre.utils.img：image_from_data/image_to_data（Pillow 后端）。"""
import io


def image_from_data(data):
    from PIL import Image

    if isinstance(data, memoryview):
        data = bytes(data)
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def image_to_data(img, compression_type="jpeg", quality=90):
    buf = io.BytesIO()
    fmt = "JPEG" if compression_type in ("jpeg", "jpg") else compression_type.upper()
    if fmt == "JPEG" and img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    save_kwargs = {"format": fmt}
    if fmt == "JPEG":
        save_kwargs["quality"] = quality
    img.save(buf, **save_kwargs)
    return buf.getvalue()


def scale_image(data, width=60, height=80, compression_type="jpeg", as_png=False,
                quality=90):
    img = image_from_data(data)
    img.thumbnail((width, height))
    return image_to_data(img, compression_type="png" if as_png else compression_type,
                         quality=quality)


def thumbnail(data, width=60, height=80, compression_type="jpeg", as_png=False):
    return scale_image(data, width, height, compression_type, as_png)
