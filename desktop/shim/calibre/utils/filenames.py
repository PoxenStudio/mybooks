# -*- coding: utf-8 -*-
"""calibre.utils.filenames：ascii_text / ascii_filename（真值口径见 WSL 探针）。

真 calibre（ICU Any-Latin）行为：
  ascii_text('世界文学')      → 'Shi Jie Wen Xue '   （拼音音节首字母大写+空格，尾随空格）
  ascii_filename('世界文学')  → 'Shi Jie Wen Xue'    （无尾随空格）
  '弗吉尼亚·伍尔夫'           → text 'Fu Ji Ni Ya *Wu Er Fu ' / filename 'Fu Ji Ni Ya _Wu Er Fu'
  'Café Déjà'                → 'Cafe Deja'（重音折叠，拉丁连写）
实现：CJK 用 pypinyin 逐字转写（音节首字母大写+空格）；拉丁重音 NFKD 折叠；
其余非 ASCII 字符丢弃（与 ICU 的差异记录为已知项——OPDS 分组/搜索归一化只依赖
首个字母数字，中文场景已覆盖）。
"""
import re
import unicodedata

try:
    from pypinyin import lazy_pinyin as _lazy_pinyin
except Exception:  # pragma: no cover - 打包漏依赖时退化为丢字
    _lazy_pinyin = None

_BAD_FS_CHARS = re.compile(r'[\\/:*?"<>|]+')
_MULTISPACE = re.compile(r"\s+")
_LEADING_DOTS = re.compile(r"^[.\s]+")
_TRAILING_DOTS = re.compile(r"[.\s]+$")

# 常见标点的 ICU 转写近似（真值：· → '*' in text，'_' in filename）
_PUNCT_MAP = {
    "\u00b7": "*",   # ·
    "\u2022": "*",   # •
    "\u2013": "-",
    "\u2014": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
}


def _fold_latin(ch):
    base = unicodedata.normalize("NFKD", ch)
    return "".join(c for c in base
                   if ord(c) < 128 and not unicodedata.combining(c))


def _transliterate(s):
    out = []
    for ch in s:
        code = ord(ch)
        if code < 128:
            out.append(ch)
            continue
        if ch in _PUNCT_MAP:
            out.append(_PUNCT_MAP[ch])
            continue
        if _lazy_pinyin is not None:
            py = _lazy_pinyin(ch)
            if py and py[0] and py[0] != ch and all(ord(c) < 128 for c in py[0]):
                out.append(py[0].capitalize() + " ")
                continue
        out.append(_fold_latin(ch))
    return "".join(out)


def ascii_text(x):
    """转写为 ASCII（CJK→拼音，保留大小写与空格，近似 ICU Any-Latin）。"""
    if x is None:
        return ""
    return _transliterate(str(x))


def ascii_filename(x):
    """ascii_text + 文件名安全化（非法字符→_，去掉首尾点/空格）。"""
    s = ascii_text(x)
    s = _BAD_FS_CHARS.sub("_", s)
    s = _MULTISPACE.sub(" ", s).strip()
    s = _LEADING_DOTS.sub("", s)
    s = _TRAILING_DOTS.sub("", s)
    if s.upper() in {"CON", "PRN", "AUX", "NUL"} | {
            "COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}:
        s += "_"
    return s or "_"
