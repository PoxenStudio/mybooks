# -*- coding: utf-8 -*-
"""calibre.utils.localization：_/get_udc/lang_as_iso639_1。

_ 用 gettext 标准接口（桌面端按环境语言挂翻译，缺省恒等返回）；
get_udc 用户字符解码器——desktop 侧统一 UTF-8 优先，GBK/BIG5 兜底；
lang_as_iso639_1 按可观察口径：三位 ISO639-2 → 两位 ISO639-1，未知原样返回。
"""
import gettext as _gettext_module

_t = _gettext_module.NullTranslations()
_ngettext = _t.ngettext


def _(s):
    return _t.gettext(s)


def ngettext(singular, plural, n):
    return _ngettext(singular, plural, n)


def get_udc():
    return _UDC()


class _UDC:
    """用户字符解码器：真值 udc.decode(str) → ICU Any-Latin 转写。

    mybooks utils.ascii_text 直接 `get_udc().decode(orig)`（orig 是 str）；
    返回必须是 ASCII 转写串（世界文学 → 'Shi Jie Wen Xue '），否则上层
    fallback 到 '?' 会把 title_sort 永久写坏。bytes 输入先按 UTF-8/GBK/BIG5
    解码再转写。
    """

    def decode(self, data):
        if isinstance(data, str):
            text = data
        else:
            text = None
            for enc in ("utf-8", "gbk", "big5"):
                try:
                    text = data.decode(enc)
                    break
                except (UnicodeDecodeError, AttributeError):
                    continue
            if text is None:
                try:
                    text = data.decode("latin-1", "replace")
                except AttributeError:
                    return data
        from .filenames import ascii_text

        return ascii_text(text)

    def __call__(self, data):
        return self.decode(data)


_ISO639_2_TO_1 = {
    "zho": "zh", "chi": "zh", "eng": "en", "jpn": "ja", "kor": "ko",
    "rus": "ru", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de",
    "spa": "es", "ita": "it", "por": "pt", "bra": "pt", "nld": "nl",
    "dut": "nl", "pol": "pl", "tur": "tr", "swe": "sv", "nor": "no",
    "dan": "da", "fin": "fi", "ell": "el", "gre": "el", "heb": "he",
    "ara": "ar", "tha": "th", "vie": "vi", "ind": "id", "hun": "hu",
    "ces": "cs", "cze": "cs", "ron": "ro", "rum": "ro", "ukr": "uk",
}


def lang_as_iso639_1(lang_code):
    if not lang_code:
        return None
    lang_code = str(lang_code).lower()
    if len(lang_code) == 2:
        return lang_code
    return _ISO639_2_TO_1.get(lang_code)


# 2 → 3（ISO 639-2/T，与 calibre 语言列口径一致；冲突项取 T 形）
_ISO639_1_TO_2 = {
    "ar": "ara", "cs": "ces", "da": "dan", "de": "deu", "el": "ell",
    "en": "eng", "es": "spa", "fi": "fin", "fr": "fra", "he": "heb",
    "hi": "hin", "hu": "hun", "id": "ind", "it": "ita", "ja": "jpn",
    "ko": "kor", "nl": "nld", "no": "nor", "pl": "pol", "pt": "por",
    "ro": "ron", "ru": "rus", "sv": "swe", "th": "tha", "tr": "tur",
    "uk": "ukr", "vi": "vie", "zh": "zho",
}


def canonicalize_lang(raw):
    """语言码归一为三位 ISO639-2/T；未知返回 None（calibre 同口径）。

    支持 `zh-Hans`/`en_US` 这类带子标签的写法（按首个可识别子标签取）。
    """
    if not raw:
        return None
    code = str(raw).strip().lower().replace("_", "-")
    for part in [p for p in code.split("-") if p]:
        if len(part) == 2:
            mapped = _ISO639_1_TO_2.get(part)
            if mapped:
                return mapped
        elif len(part) == 3 and part.isalpha():
            return part
    return None


def get_language(lang_code):
    return lang_code


def get_lang():
    """真值：当前 UI 语言（BCP47 风格）。桌面端未接翻译时用 en。"""
    import os

    lang = os.environ.get("CALIBRE_LANG") or os.environ.get("LANG") or "en"
    return str(lang).replace("_", "-").partition(".")[0].partition("-")[0] or "en"
