#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""内置图形验证码：Pillow + 仓库内置 OFL 字体，无外部依赖。"""

import base64
import hashlib
import hmac
import io
import logging
import math
import os
import random
import secrets
import time

from PIL import Image, ImageDraw, ImageFont

from webserver.base.captcha.store import CAPTCHA_TTL_SECONDS, challenge_store

FONT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "assets",
    "fonts",
    "captcha",
)
FONT_FILES = ("Poppins-Regular.ttf", "Poppins-Medium.ttf")
CHARSET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_LENGTH = 4
CANVAS_WIDTH, CANVAS_HEIGHT = 512, 192
OUTPUT_WIDTH, OUTPUT_HEIGHT = 256, 96

_FONT_CACHE = {}
_THEME_COLORS = {
    "light": ((26, 26, 26, 255), (0, 0, 0, 88)),
    "dark": ((237, 237, 237, 255), (255, 255, 255, 104)),
}


class CaptchaUnavailable(Exception):
    pass


def reset_font_cache():
    _FONT_CACHE.clear()


def _load_fonts():
    fonts = []
    for name in FONT_FILES:
        path = os.path.join(FONT_DIR, name)
        if not os.path.isfile(path):
            logging.error("Captcha font missing: %s", path)
            raise CaptchaUnavailable("font missing")
        font = _FONT_CACHE.get(path)
        if font is None:
            try:
                font = ImageFont.truetype(path, 128)
            except Exception:
                logging.error("Captcha font load failed: %s", path)
                raise CaptchaUnavailable("font load failed")
            _FONT_CACHE[path] = font
        fonts.append(font)
    return fonts


def fonts_available():
    try:
        _load_fonts()
        return True
    except Exception:
        return False


def fonts_dir():
    return FONT_DIR


def _random_glyph(font, char, color):
    size = 176
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    bbox = draw.textbbox((0, 0), char, font=font)
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    draw.text(
        ((size - width) / 2 - bbox[0], (size - height) / 2 - bbox[1]),
        char,
        font=font,
        fill=color,
    )
    angle = random.uniform(-22, 22)
    layer = layer.rotate(angle, resample=Image.BICUBIC, expand=False)
    shear = random.uniform(-0.22, 0.22)
    scale_x = random.uniform(0.86, 1.12)
    scale_y = random.uniform(0.86, 1.1)
    cx, cy = size / 2, size / 2
    a = 1 / scale_x
    b = -shear / scale_x
    c = cx - a * cx - b * cy
    d = 0
    e = 1 / scale_y
    f = cy - e * cy
    return layer.transform((size, size), Image.AFFINE, (a, b, c, d, e, f), resample=Image.BICUBIC)


def _wave_distort(canvas, amplitude=10, period=110):
    phase = random.uniform(0, math.tau)
    out = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    width, height = canvas.size
    for y in range(height):
        dx = int(amplitude * math.sin(math.tau * y / period + phase))
        row = canvas.crop((0, y, width, y + 1))
        out.paste(row, (dx, y))
    return out


def _draw_interference(image, line_color):
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for _ in range(random.randint(2, 3)):
        points = []
        amp = random.uniform(10, 26)
        period = random.uniform(90, 170)
        phase = random.uniform(0, math.tau)
        y0 = random.uniform(20, height - 20)
        for x in range(0, width + 8, 8):
            y = y0 + amp * math.sin(math.tau * x / period + phase)
            points.append((x, y))
        draw.line(points, fill=line_color, width=4)
    arc_y = random.uniform(20, height - 20)
    draw.arc(
        (
            random.uniform(-60, width / 2),
            arc_y - 50,
            random.uniform(width / 2, width + 60),
            arc_y + 50,
        ),
        random.uniform(0, 120),
        random.uniform(180, 360),
        fill=line_color,
        width=3,
    )
    for _ in range(110):
        x = random.randint(0, width - 1)
        y = random.randint(0, height - 1)
        r = random.choice((1, 1, 2))
        draw.ellipse((x, y, x + r, y + r), fill=line_color)


def render_png(code, theme="light"):
    fonts = _load_fonts()
    text_color, line_color = _THEME_COLORS.get(theme, _THEME_COLORS["light"])
    canvas = Image.new("RGBA", (CANVAS_WIDTH, CANVAS_HEIGHT), (0, 0, 0, 0))
    slot = CANVAS_WIDTH / CODE_LENGTH
    for index, char in enumerate(code):
        font = random.choice(fonts)
        glyph = _random_glyph(font, char, text_color)
        x = int(index * slot + (slot - glyph.width) / 2 + random.uniform(-16, 16))
        y = int((CANVAS_HEIGHT - glyph.height) / 2 + random.uniform(-18, 18))
        canvas.alpha_composite(glyph, (max(0, x), max(0, y)))
    canvas = _wave_distort(canvas)
    _draw_interference(canvas, line_color)
    result = canvas.resize((OUTPUT_WIDTH, OUTPUT_HEIGHT), Image.LANCZOS)
    buffer = io.BytesIO()
    result.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def issue(scene, theme="light"):
    try:
        fonts = _load_fonts()
        if not fonts:
            raise CaptchaUnavailable("no fonts")
        code = "".join(secrets.choice(CHARSET) for _ in range(CODE_LENGTH))
        png = render_png(code, theme)
    except CaptchaUnavailable:
        return {"err": "captcha.unavailable"}
    except Exception:
        logging.exception("Builtin captcha render failed")
        return {"err": "captcha.unavailable"}
    challenge_id = secrets.token_urlsafe(16)
    salt = secrets.token_hex(16)
    digest = hashlib.sha256((salt + ":" + code.upper()).encode("utf-8")).hexdigest()
    challenge_store.set(
        challenge_id,
        {
            "scene": scene,
            "salt": salt,
            "answer_hash": digest,
            "expires_at": time.time() + CAPTCHA_TTL_SECONDS,
        },
        ttl=CAPTCHA_TTL_SECONDS,
    )
    return {
        "err": "ok",
        "provider": "builtin",
        "id": challenge_id,
        "image": "data:image/png;base64," + base64.b64encode(png).decode("ascii"),
        "expires_in": CAPTCHA_TTL_SECONDS,
    }


def verify(scene, challenge_id, code):
    entry = challenge_store.pop(challenge_id)
    if not entry:
        return "captcha.expired"
    if entry.get("scene") != scene:
        return "captcha.expired"
    if entry.get("expires_at", 0) <= time.time():
        return "captcha.expired"
    answer = (code or "").strip().upper()
    if not answer:
        return "captcha.required"
    digest = hashlib.sha256(
        (entry["salt"] + ":" + answer).encode("utf-8")
    ).hexdigest()
    if not hmac.compare_digest(digest, entry["answer_hash"]):
        return "captcha.invalid"
    return None
