"""
头像图片的尺寸压缩、格式归一与总量预算控制
@author: PoxenStudio, 2026
"""

import hashlib
import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

from .errors import IssueCollector

MAX_AVATAR_BYTES = 200 * 1024
MAX_AVATAR_EDGE = 256
MAX_TOTAL_BYTES = 15 * 1024 * 1024
ALLOWED_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


@dataclass
class AvatarResult:
    data: bytes
    ext: str

    @property
    def media_type(self) -> str:
        return MEDIA_TYPES[self.ext]


class AvatarProcessor:
    def __init__(self, issues: IssueCollector):
        self.issues = issues
        self.total_bytes = 0

    def process(self, raw: bytes, item_id: str = "", *, quality: int = 85) -> AvatarResult | None:
        if not raw or len(raw) > 10 * 1024 * 1024:
            return None
        try:
            image = Image.open(io.BytesIO(raw))
            image.load()
        except (UnidentifiedImageError, OSError, ValueError):
            self.issues.add("avatar.invalid", "头像格式无法识别，已省略", item_id=item_id)
            return None
        if image.format not in ALLOWED_FORMATS:
            self.issues.add("avatar.unsupported", f"不支持的头像格式 {image.format}", item_id=item_id)
            return None
        ext = ALLOWED_FORMATS[image.format]
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        edge = max(image.size)
        if edge > MAX_AVATAR_EDGE:
            ratio = MAX_AVATAR_EDGE / edge
            image = image.resize(
                (max(1, round(image.width * ratio)), max(1, round(image.height * ratio))),
                Image.LANCZOS,
            )
        data = self._encode(image, ext, quality)
        if len(data) > MAX_AVATAR_BYTES:
            if ext == "png":
                image = image.convert("RGB")
                ext = "jpg"
            quality = max(45, quality - 25)
            data = self._encode(image, ext, quality)
        if len(data) > MAX_AVATAR_BYTES:
            self.issues.add("avatar.too_large", "头像压缩后仍超过 200KB，已省略", item_id=item_id)
            return None
        if self.total_bytes + len(data) > MAX_TOTAL_BYTES:
            self.issues.add("avatar.budget", "头像总量超过 15MB，剩余头像省略", item_id=item_id)
            return None
        self.total_bytes += len(data)
        return AvatarResult(data, ext)

    @staticmethod
    def _encode(image: Image.Image, ext: str, quality: int) -> bytes:
        output = io.BytesIO()
        if ext == "png":
            image.save(output, format="PNG", optimize=True)
        elif ext == "webp":
            image.save(output, format="WEBP", quality=quality, method=4)
        else:
            if image.mode == "RGBA":
                background = Image.new("RGB", image.size, (255, 255, 255))
                background.paste(image, mask=image.getchannel("A"))
                image = background
            image.save(output, format="JPEG", quality=quality, optimize=True)
        return output.getvalue()

    @staticmethod
    def avatar_name(data: bytes, ext: str, stem: str = "") -> str:
        safe = "".join(ch for ch in str(stem or "") if ch.isalnum() or ch in "-_")[:64]
        if safe:
            return f"mybooks/avatars/{safe}.{ext}"
        digest = hashlib.sha256(data).hexdigest()[:16]
        return f"mybooks/avatars/{digest}.{ext}"
