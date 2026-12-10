# -*- coding: utf-8 -*-
"""calibre.utils.date：mybooks 用面 = nowf/utcnow/fromtimestamp/as_utc。

语义锚点（真 calibre）：所有 aware datetime 统一 UTC 存储/比较；
nowf 返回本地 aware；fromtimestamp(epoch) 返回 UTC aware。
"""
import datetime
import time

UTC = datetime.timezone.utc
LOCAL = datetime.datetime.now().astimezone().tzinfo


def utcnow():
    return datetime.datetime.now(UTC)


def utcnow_tuple():
    return utcnow().utctimetuple()


def now(now_for=None):
    return datetime.datetime.now(LOCAL)


def fromtimestamp(ctime, as_utc=True):
    """真值签名 (ctime, as_utc=True)：按 UTC/本地时区返回 aware datetime。"""
    return datetime.datetime.fromtimestamp(ctime, tz=UTC if as_utc else LOCAL)


def as_utc(x, assume_utc=True, as_utc=True):
    """兼容真 calibre 签名：naive 按 assume_utc 解释，输出统一 aware。"""
    if x is None:
        return None
    if isinstance(x, str):
        x = parse_date(x) or datetime.datetime(101, 1, 1, tzinfo=UTC)
    if x.tzinfo is None:
        x = x.replace(tzinfo=UTC if assume_utc else LOCAL)
    return x.astimezone(UTC) if as_utc else x


def local_tz():
    return LOCAL


def as_local_time(dt):
    """UTC/naive → 本地时区 aware（固定偏移，避免 Windows 远古日期 OSError）。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    off = -time.timezone
    if time.daylight and time.localtime().tm_isdst:
        off += 3600
    return dt.astimezone(datetime.timezone(datetime.timedelta(seconds=off)))


def isoformat(x):
    if x is None:
        return ""
    if x.tzinfo is None:
        x = x.replace(tzinfo=LOCAL)
    return x.isoformat()


def format_date(x, template=None):
    if x is None:
        return ""
    return x.strftime(template or "%d %b, %Y")


UNDEFINED_DATE = datetime.datetime(101, 1, 1, tzinfo=UTC)


def parse_date(s, assume_utc=False, as_utc=True, default=None):
    import re

    if not s:
        return default
    s = str(s).strip().replace(" ", "T", 1)
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        return default
    try:
        rest = s[m.end():]
        dt = datetime.datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if rest:
            rest = rest.lstrip("T")
            time_part = re.match(
                r"^(\d{1,2}):(\d{1,2})(?::(\d{1,2})(?:\.(\d+))?)?(.*)$", rest)
            if time_part:
                frac = time_part.group(4) or "0"
                micro = int((frac + "000000")[:6])
                dt = dt.replace(hour=int(time_part.group(1)),
                                minute=int(time_part.group(2)),
                                second=int(time_part.group(3) or 0),
                                microsecond=micro)
                tz_str = (time_part.group(5) or "").strip()
                if tz_str and tz_str.upper().startswith("+"):
                    hh, mm = tz_str[1:].split(":", 1)
                    dt = dt.replace(tzinfo=datetime.timezone(
                        datetime.timedelta(hours=int(hh), minutes=int(mm))))
                elif tz_str and tz_str.upper().startswith("-"):
                    hh, mm = tz_str[1:].split(":", 1)
                    dt = dt.replace(tzinfo=datetime.timezone(
                        -datetime.timedelta(hours=int(hh), minutes=int(mm))))
                elif tz_str:
                    dt = dt.replace(tzinfo=UTC)
        if as_utc:
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        return dt
    except Exception:
        return default
