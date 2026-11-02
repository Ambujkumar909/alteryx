"""Alteryx formula functions that have no exact DuckDB equivalent.

Each function follows the rules on Designer's own help pages
(bin/RuntimeData/HtmlAssets/help.alteryx.com/.../designer/functions/*.html); the
documented examples are the test cases in backend/tests/test_functions.py.
They run as DuckDB Python UDFs, registered by register(); vel.py emits the calls.
"""
from __future__ import annotations

import calendar
import functools
import hashlib
import math
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote


def _safe(fn):
    """Alteryx yields Null (plus a conversion warning) where Python would raise."""
    @functools.wraps(fn)
    def w(*a):
        try:
            return fn(*a)
        except (ValueError, TypeError, ZeroDivisionError, OverflowError, IndexError, InvalidOperation):
            return None
    return w


def _ci(flag) -> bool:
    """Optional CaseInsensitive / icase argument: default 1 (ignore case)."""
    return flag is None or float(flag) != 0


# ----------------------------------------------------------------- strings ---

def _split_any(s: str, delims: str) -> list[str]:
    """GetLeft/GetRight/GetPart: every character of Delimiter is its own delimiter."""
    if not delims:
        return [s]
    return re.split("[" + re.escape(delims) + "]", s)


@_safe
def get_left(s, d):
    return None if s is None else _split_any(s, d or "")[0]


@_safe
def get_right(s, d):
    if s is None:
        return None
    m = re.search("[" + re.escape(d) + "]", s) if d else None
    return s[m.end():] if m else ""


@_safe
def get_part(s, d, i):
    if s is None or i is None:
        return None
    parts = _split_any(s, d or "")
    i = int(i)
    return parts[i] if 0 <= i < len(parts) else ""


@_safe
def get_word(s, n):
    if s is None or n is None:
        return None
    words = s.split()  # space/tab/return/newline; runs collapse
    n = int(n)
    return words[n] if 0 <= n < len(words) else ""


@_safe
def count_words(s):
    return None if s is None else len([w for w in s.split(" ") if w])


@_safe
def find_nth(s, t, n):
    if s is None or not t or n is None:
        return -1
    n = int(round(float(n)))
    if n < 1:
        return -1
    pos = -1
    for _ in range(n):
        pos = s.find(t, pos + 1)
        if pos < 0:
            return -1
    return pos


@_safe
def decompose_unicode_for_match(s):
    if s is None:
        return None
    out = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return "".join(c if ord(c) < 128 else "?" for c in out).lower()


@_safe
def md5_ascii(s):
    return None if s is None else hashlib.md5(s.encode("latin-1", errors="replace")).hexdigest()


@_safe
def md5_unicode(s):
    return None if s is None else hashlib.md5(s.encode("utf-16-le")).hexdigest()


@functools.lru_cache(maxsize=512)
def _rx(pattern: str, icase: bool):
    # Alteryx regex is Perl-flavoured (Boost); Python's re is the closer match than RE2.
    return re.compile(pattern, re.I if icase else 0)


@_safe
def regex_match(s, p, icase):
    if s is None or p is None:
        return None
    return _rx(p, _ci(icase)).fullmatch(s) is not None


@_safe
def regex_replace(s, p, r, icase):
    if s is None or p is None:
        return None
    # Boost format string: $1 / ${1} / $& are groups; \1 is accepted too.
    rep = re.sub(r"\$\{(\d+)\}|\$(\d+)|\$&", lambda m: "\\g<" + (m.group(1) or m.group(2) or "0") + ">", r or "")
    return _rx(p, _ci(icase)).sub(rep, s)


@_safe
def regex_count(s, p, icase):
    if s is None or p is None:
        return None
    return sum(1 for _ in _rx(p, _ci(icase)).finditer(s))


@_safe
def replace_char(s, y, z):
    if s is None:
        return None
    table = {ord(c): (z[0] if z else None) for c in (y or "")}
    return s.translate(table)


@_safe
def replace_first(s, t, r):
    if s is None or not t:
        return s
    return s.replace(t, r or "", 1)


@_safe
def strspn(s, y):
    if s is None:
        return None
    n = 0
    while n < len(s) and s[n] in (y or ""):
        n += 1
    return n


@_safe
def strcspn(s, y):
    if s is None:
        return None
    n = 0
    while n < len(s) and s[n] not in (y or ""):
        n += 1
    return n


@_safe
def strip_quotes(s):
    if s is None or len(s) < 2:
        return s
    if s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


@_safe
def pad(s, n, c, left):
    if s is None or n is None:
        return None
    n, ch = int(n), (c or " ")[0]
    return (s.rjust(n, ch) if left else s.ljust(n, ch)) if len(s) < n else s


@_safe
def is_case(s, upper):
    if s is None:
        return False
    letters = [c for c in s if c.lower() != c.upper()]
    if not letters:
        return False
    return all(c.isupper() for c in letters) if upper else all(c.islower() for c in letters)


# -------------------------------------------------------------- conversion ---

_MASK64 = (1 << 64) - 1


def _signed64(v: int) -> int:
    v &= _MASK64
    return v - (1 << 64) if v >> 63 else v


@_safe
def bin_to_int(s):
    if s is None:
        return None
    s = s.strip()
    if s[:1] in "+-":
        v = int(s[1:], 2)
        return -v if s[0] == "-" else v
    v = int(s, 2)
    if len(s) == 32 and v >> 31:
        return v - (1 << 32)
    if len(s) == 64:
        return _signed64(v)
    return v


@_safe
def hex_to_number(s):
    if s is None:
        return None
    s = s.strip()
    if s.lower().startswith("0x"):
        s = s[2:]
    v = int(s, 16)
    return _signed64(v) if len(s) == 16 else v


@_safe
def int_to_bin(x):
    return None if x is None else format(int(x) & _MASK64 if x < 0 else int(x), "b")


@_safe
def int_to_hex(x):
    return None if x is None else format(int(x) & _MASK64 if x < 0 else int(x), "X")


@_safe
def char_from_int(x):
    if x is None:
        return None
    x = int(x)
    if x <= 0 or 0xD800 <= x <= 0xDFFF or x > 0x10FFFF:
        return None
    return chr(x)


@_safe
def char_to_int(s):
    return None if not s else ord(s[0])


_CODEPAGES = {65001: "utf-8", 1200: "utf-16-le", 1201: "utf-16-be", 20127: "ascii", 28591: "latin-1",
              932: "cp932", 936: "gbk", 949: "cp949", 950: "cp950", 10000: "mac_roman"}


def _codec(cp) -> str:
    cp = int(cp)
    if cp in _CODEPAGES:
        return _CODEPAGES[cp]
    if 28592 <= cp <= 28605:
        return f"iso8859_{cp - 28590}"
    return f"cp{cp}"


@_safe
def to_codepage(s, cp):
    # Unicode -> the code page's bytes, carried in a narrow (latin-1) string.
    return None if s is None else s.encode(_codec(cp), errors="replace").decode("latin-1")


@_safe
def from_codepage(s, cp):
    return None if s is None else s.encode("latin-1", errors="replace").decode(_codec(cp), errors="replace")


@_safe
def unicode_normalize(s, form):
    return None if s is None else unicodedata.normalize((form or "NFC").upper(), s)


def to_number(x, ignore_errors=None, keep_nulls=None, dec_sep=None):
    """ToNumber: read from the start, drop thousands separators before the decimal
    separator, stop at the first non-numeric character. Non-numeric -> 0, or Null
    when keepNulls is set."""
    bad = None if (keep_nulls is not None and float(keep_nulls) != 0) else 0.0
    if x is None:
        return bad
    dec = (dec_sep or ".")[:1] or "."
    seps = set(" ,.'’") - {dec}
    s = str(x).strip()
    out, i = "", 0
    if s[:1] in "+-":
        out, i = s[0], 1
    while i < len(s) and (s[i].isdigit() or s[i] in seps):
        if s[i].isdigit():
            out += s[i]
        i += 1
    if i < len(s) and s[i] == dec:
        out += "."
        i += 1
        while i < len(s) and s[i].isdigit():
            out += s[i]
            i += 1
    m = re.match(r"[eE][+-]?\d+", s[i:])
    if m and any(c.isdigit() for c in out):
        out += m.group(0)
    try:
        return float(out)
    except ValueError:
        return bad


def to_string(x, ndec=None, thousands=None, dec_sep=None):
    """ToString(x, numDec, addThousandsSeparator, decimalSeparator)."""
    if x is None:
        return None
    dec = dec_sep if dec_sep in (",", ".") else "."
    if ndec is None:
        return format(x, "g") if isinstance(x, float) and not x.is_integer() else str(int(x)) if float(x).is_integer() else str(x)
    nd = max(0, min(100, int(ndec)))
    body = f"{float(x):.{nd}f}" if not isinstance(x, int) else (f"{x}" + ("." + "0" * nd if nd else ""))
    ip, _, fp = body.partition(".")
    if thousands not in (None, "0", 0, "", False, "false"):
        tsep = thousands if thousands in (",", ".", " ", "'") else ("." if dec == "," else ",")
        neg = ip.startswith("-")
        digits = ip.lstrip("-")
        groups = []
        while digits:
            groups.insert(0, digits[-3:])
            digits = digits[:-3]
        ip = ("-" if neg else "") + tsep.join(groups)
    return ip + (dec + fp if fp else "")


# --------------------------------------------------------------- datetime ---

_UNITS = [(("years",), "year", 3), (("months",), "month", 3), (("days", "day"), "day", 0),
          (("hours",), "hour", 3), (("minutes",), "minute", 3), (("seconds",), "second", 3)]
_SUBSEC = {"ds": 1, "dsec": 1, "dsecs": 1, "deciseconds": 1, "cs": 2, "csec": 2, "csecs": 2, "centiseconds": 2,
           "ms": 3, "msec": 3, "msecs": 3, "milliseconds": 3, "us": 6, "usec": 6, "usecs": 6, "microseconds": 6,
           "ns": 9, "nsec": 9, "nsecs": 9, "nanoseconds": 9, "ps": 12, "psec": 12, "psecs": 12, "picoseconds": 12,
           "fs": 15, "fsec": 15, "fsecs": 15, "femtoseconds": 15, "as": 18, "asec": 18, "asecs": 18, "attoseconds": 18}


def dt_unit(u) -> tuple[str, int] | None:
    """Keywords for Date-Time Units: 'yea'..'years', 'day(s)', 'msecs', or a digit count.
    Returns ('year'|'month'|'day'|'hour'|'minute'|'second'|'subsec', digits)."""
    if u is None:
        return None
    k = str(u).strip().lower()
    if k.isdigit():
        return ("subsec", int(k)) if int(k) else ("second", 0)
    if k in _SUBSEC:
        return ("subsec", _SUBSEC[k])
    for words, name, minlen in _UNITS:
        for w in words:
            if (minlen and len(k) >= minlen and w.startswith(k)) or k == w:
                return (name, 0)
    return None


_DT_RE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?\s*$")
_T_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?\s*$")


def parse_dt(v):
    """Alteryx date/time text (YYYY-MM-DD[ HH:MM:SS[.f]]) or a Python value -> datetime."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    m = _DT_RE.match(str(v))
    if not m:
        return None
    y, mo, d, h, mi, s, f = m.groups()
    us = int((f or "0")[:6].ljust(6, "0"))
    return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0), us)


def _secs(v):
    """Seconds of a time-of-day value ('11:59:57.99'), else None."""
    m = _T_RE.match(str(v)) if v is not None else None
    if not m:
        return None
    h, mi, s, f = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s or 0) + float("0." + (f or "0"))


def _add_months(d: datetime, n: int) -> datetime:
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    return d.replace(year=y, month=m + 1, day=min(d.day, calendar.monthrange(y, m + 1)[1]))


@_safe
def dt_add(dt, i, u):
    d, unit = parse_dt(dt), dt_unit(u)
    if d is None or i is None or unit is None:
        return None
    n = int(float(i))  # any fraction in the duration is truncated
    kind, digits = unit
    if kind == "year":
        return _add_months(d, 12 * n)
    if kind == "month":
        return _add_months(d, n)
    if kind == "subsec":
        return d + timedelta(microseconds=n * 10 ** (6 - digits)) if digits <= 6 else d + timedelta(microseconds=n / 10 ** (digits - 6))
    return d + timedelta(**{kind + "s": n})


def _month_diff(a: datetime, b: datetime) -> int:
    """Whole months from b to a: a month counts only once a's day reaches b's day."""
    if a < b:
        return -_month_diff(b, a)
    m = (a.year - b.year) * 12 + a.month - b.month
    return m - 1 if a.day < b.day else m


@_safe
def dt_diff(dt1, dt2, u):
    a, b, unit = parse_dt(dt1), parse_dt(dt2), dt_unit(u)
    if a is None or b is None or unit is None:
        return None
    kind, digits = unit
    if kind == "month":
        return _month_diff(a, b)
    if kind == "year":
        return int(_month_diff(a, b) / 12)
    secs = (a - b).total_seconds()
    per = {"day": 86400, "hour": 3600, "minute": 60, "second": 1}.get(kind)
    if per:
        return int(secs / per)  # precise, then truncated toward zero
    us = (a - b) // timedelta(microseconds=1)
    return int(us / 10 ** (6 - digits)) if digits <= 6 else us * 10 ** (digits - 6)


@_safe
def dt_trim(dt, t):
    d = parse_dt(dt)
    if d is None or t is None:
        return None
    k = str(t).strip().lower()
    if k == "firstofmonth":
        return datetime(d.year, d.month, 1)
    if k == "lastofmonth":
        return datetime(d.year, d.month, calendar.monthrange(d.year, d.month)[1], 23, 59, 59)
    unit = dt_unit(k)
    if unit is None:
        return None
    kind, digits = unit
    if kind == "year":
        return datetime(d.year, 1, 1)
    if kind == "month":
        return datetime(d.year, d.month, 1)
    if kind == "day":
        return datetime(d.year, d.month, d.day)
    if kind == "hour":
        return d.replace(minute=0, second=0, microsecond=0)
    if kind == "minute":
        return d.replace(second=0, microsecond=0)
    if kind == "second":
        return d.replace(microsecond=0)
    q = 10 ** max(0, 6 - digits)
    return d.replace(microsecond=d.microsecond // q * q)


@_safe
def dt_seconds(dt):
    d = parse_dt(dt)
    if d is not None:
        return d.second + d.microsecond / 1e6
    s = _secs(dt)
    return None if s is None else round(s % 60, 9)


@_safe
def dt_quarter(dt, q1=None):
    d = parse_dt(dt)
    if d is None:
        return None
    q1 = 1 if q1 is None else int(q1)
    if not 1 <= q1 <= 12:
        return None
    return (d.month - q1) % 12 // 3 + 1


@_safe
def dt_weeknum(dt, start=None):
    """Excel WEEKNUM: the week holding Jan 1 is week 1; weeks start on StartOfWeek (1=Sunday)."""
    d = parse_dt(dt)
    if d is None:
        return None
    s = 1 if start is None else int(float(start))
    if not 1 <= s <= 7:
        return None
    jan1 = (date(d.year, 1, 1).isoweekday() % 7) + 1  # 1=Sunday..7=Saturday
    offset = (jan1 - s) % 7
    return (d.timetuple().tm_yday - 1 + offset) // 7 + 1


@_safe
def dt_workdays(dt1, dt2, start=None):
    a, b = parse_dt(dt1), parse_dt(dt2)
    if a is None or b is None:
        return None
    s = 2 if start is None else int(float(start))  # 1=Sunday, 2=Monday ...
    if not 1 <= s <= 7:
        return None
    first = (s - 2) % 7  # as a Python weekday (0=Monday)
    work = {(first + k) % 7 for k in range(5)}
    lo, hi, sign = (a.date(), b.date(), 1) if a <= b else (b.date(), a.date(), -1)
    days = (hi - lo).days + 1
    full, rem = divmod(days, 7)
    n = full * 5 + sum(1 for k in range(rem) if (lo + timedelta(full * 7 + k)).weekday() in work)
    return sign * n


def _local_tz():
    name = os.environ.get("VELOCITY_TZ") or os.environ.get("TZ")
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - unknown zone falls back to the system zone
            pass
    return datetime.now().astimezone().tzinfo


# ICU accepts short / long / generic names; IANA ids are canonical. IST is read as
# India (Velocity's home deployment) — Alteryx warns the abbreviation is ambiguous.
_TZ_ALIASES = {
    "et": "America/New_York", "est": "America/New_York", "edt": "America/New_York",
    "eastern time": "America/New_York", "eastern standard time": "America/New_York",
    "eastern daylight time": "America/New_York",
    "ct": "America/Chicago", "cst": "America/Chicago", "cdt": "America/Chicago",
    "central time": "America/Chicago", "central standard time": "America/Chicago",
    "central daylight time": "America/Chicago",
    "mt": "America/Denver", "mst": "America/Denver", "mdt": "America/Denver",
    "mountain time": "America/Denver", "mountain standard time": "America/Denver",
    "mountain daylight time": "America/Denver",
    "pt": "America/Los_Angeles", "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles",
    "pacific time": "America/Los_Angeles", "pacific standard time": "America/Los_Angeles",
    "pacific daylight time": "America/Los_Angeles",
    "ist": "Asia/Kolkata", "india standard time": "Asia/Kolkata",
    "gmt": "UTC", "utc": "UTC", "z": "UTC", "bst": "Europe/London", "cet": "Europe/Paris",
    "cest": "Europe/Paris", "jst": "Asia/Tokyo", "aest": "Australia/Sydney", "sgt": "Asia/Singapore",
    "gst": "Asia/Dubai",
}


def _zone(tz):
    if not tz:
        return _local_tz()
    from zoneinfo import ZoneInfo
    tz = _TZ_ALIASES.get(tz.strip().lower(), tz)
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", tz.strip())
    if m:
        off = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        return timezone(-off if m.group(1) == "-" else off)
    return ZoneInfo(tz.strip())


@_safe
def dt_to_utc(dt, tz=None):
    d = parse_dt(dt)
    return None if d is None else d.replace(tzinfo=_zone(tz)).astimezone(timezone.utc).replace(tzinfo=None)


@_safe
def dt_to_local(dt, tz=None):
    d = parse_dt(dt)
    return None if d is None else d.replace(tzinfo=timezone.utc).astimezone(_zone(tz)).replace(tzinfo=None)


# Month / weekday names for the DateTimeFormat / DateTimeParse language parameter.
_LANG = {
    "en": ("January February March April May June July August September October November December",
           "Monday Tuesday Wednesday Thursday Friday Saturday Sunday"),
    "fr": ("janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
           "lundi mardi mercredi jeudi vendredi samedi dimanche"),
    "de": ("Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
           "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag"),
    "es": ("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
           "lunes martes miércoles jueves viernes sábado domingo"),
    "it": ("gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
           "lunedì martedì mercoledì giovedì venerdì sabato domenica"),
    "pt": ("janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
           "segunda-feira terça-feira quarta-feira quinta-feira sexta-feira sábado domingo"),
}
_LANG_ALIASES = {"en": "english", "fr": "français francais french", "de": "deutsch german",
                 "es": "español espanol spanish", "it": "italiano italian", "pt": "português portugues portuguese"}


def _lang(l) -> str:
    k = (l or "").strip().lower()
    if len(k) < 2:
        return "en"
    for code, names in _LANG_ALIASES.items():
        if k == code or any(n.startswith(k) for n in names.split()):
            return code
    return "en"


def _names(l):
    months, days = _LANG[_lang(l)]
    return months.split(), days.split()


_TOKEN = re.compile(r"%(1[0-8]|[1-9]|.)")


@_safe
def dt_format(dt, f, l=None, tz=None):
    if dt is None or f is None:
        return None
    d = parse_dt(dt)
    frac_digits = None
    if d is None:
        s = _secs(dt)
        if s is None:
            return None
        d = datetime(1900, 1, 1) + timedelta(seconds=s)
    months, days = _names(l)
    out, i = [], 0
    for m in _TOKEN.finditer(f):
        out.append(f[i:m.start()])
        i = m.end()
        c = m.group(1)
        if c.isdigit():
            frac_digits = int(c)
            out.append(f"{d.microsecond:06d}".ljust(frac_digits, "0")[:frac_digits])
            continue
        h12 = d.hour % 12 or 12
        if c == "z":
            out.append(d.replace(tzinfo=_zone(tz)).strftime("%z") if tz else "+0000")
            continue
        out.append({
            "a": days[d.weekday()][:3], "A": days[d.weekday()], "b": months[d.month - 1][:3],
            "h": months[d.month - 1][:3], "B": months[d.month - 1], "C": f"{d.year // 100:02d}",
            "d": f"{d.day:02d}", "D": f"{d.month:02d}/{d.day:02d}/{d.year % 100:02d}", "e": f"{d.day:2d}",
            "H": f"{d.hour:02d}", "I": f"{h12:02d}", "j": f"{d.timetuple().tm_yday:03d}", "k": f"{d.hour:2d}",
            "l": f"{h12:2d}", "m": f"{d.month:02d}", "M": f"{d.minute:02d}", "p": "AM" if d.hour < 12 else "PM",
            "P": "am" if d.hour < 12 else "pm", "S": f"{d.second:02d}", "T": d.strftime("%H:%M:%S"),
            "u": str(d.isoweekday()), "w": str(d.isoweekday() % 7), "U": d.strftime("%U"), "W": d.strftime("%W"),
            "X": f"{h12:02d}:{d.minute:02d}:{d.second:02d} {'AM' if d.hour < 12 else 'PM'}",
            "y": f"{d.year % 100:02d}", "Y": f"{d.year:04d}", "n": "\n", "t": "\t", "%": "%",
            "Z": tz or "", "c": d.strftime("%Y-%m-%d %H:%M:%S"), "x": d.strftime("%Y-%m-%d"),
        }.get(c, "%" + c))
    out.append(f[i:])
    return "".join(out)


def _two_digit_year(y: int) -> int:
    now = date.today().year
    base = now - 66
    full = base - base % 100 + y
    return full if full >= base else full + 100


@_safe
def dt_parse(s, f, l=None, tz=None):
    """DateTimeParse: lenient reader. '/' and '-' are interchangeable, any run of
    white space matches a space, names match by case-blind abbreviation."""
    if s is None or f is None:
        return None
    months, days = _names(l)
    en_m, en_d = _names("en")
    y = mo = d = None
    h = mi = sec = us = 0
    pm = None
    yday = None
    i, n = 0, len(s)

    def digits(lo, hi):
        nonlocal i
        while i < n and s[i] == " ":
            i += 1
        j = i
        while j < n and j - i < hi and s[j].isdigit():
            j += 1
        if j - i < lo:
            raise ValueError
        v = int(s[i:j])
        i = j
        return v

    def name(table):
        nonlocal i
        m = re.match(r"[^\W\d_]+\.?", s[i:])
        if not m:
            raise ValueError
        word = m.group(0).rstrip(".").lower()
        for idx, full in enumerate(table):
            if len(word) >= 3 and full.lower().startswith(word) or word == full.lower()[:3]:
                i += len(m.group(0))
                return idx
        raise ValueError

    fi = 0
    while fi < len(f):
        c = f[fi]
        if c == "%" and fi + 1 < len(f):
            m = re.match(r"1[0-8]|[1-9]|.", f[fi + 1:])
            spec = m.group(0)
            fi += 1 + len(spec)
            if spec.isdigit():
                j = i
                while j < n and s[j].isdigit():
                    j += 1
                if j == i:
                    raise ValueError
                us = int(s[i:j][:6].ljust(6, "0"))
                i = j
            elif spec == "Y":
                start = i
                y = digits(2, 4)
                if i - start <= 2:
                    y = _two_digit_year(y)
            elif spec == "y":
                start = i
                y = digits(1, 4)
                if i - start <= 2:
                    y = _two_digit_year(y)
            elif spec == "m":
                mo = digits(1, 2)
            elif spec in "bBh":
                try:
                    mo = name(months) + 1
                except ValueError:
                    mo = name(en_m) + 1
            elif spec in "de":
                d = digits(1, 2)
            elif spec == "j":
                yday = digits(3, 3)
            elif spec in "aA":
                try:
                    name(days)
                except ValueError:
                    name(en_d)
            elif spec in "HkI":
                h = digits(1, 2)
            elif spec == "M":
                mi = digits(1, 2)
            elif spec == "S":
                sec = digits(1, 2)
            elif spec == "T":
                h = digits(1, 2)
                if s[i:i + 1] != ":":
                    raise ValueError
                i += 1
                mi = digits(1, 2)
                if s[i:i + 1] != ":":
                    raise ValueError
                i += 1
                sec = digits(1, 2)
            elif spec in "pP":
                while i < n and s[i] == " ":
                    i += 1
                w = s[i:i + 2].upper()
                if w not in ("AM", "PM"):
                    raise ValueError
                pm = w == "PM"
                i += 2
            elif spec in "zZ":
                m2 = re.match(r"\s*\S+", s[i:])
                i += m2.end() if m2 else 0
            else:
                raise ValueError
            continue
        if c.isspace():
            while fi < len(f) and f[fi].isspace():
                fi += 1
            while i < n and s[i].isspace():
                i += 1
            continue
        if c in "/-":
            if i >= n or s[i] not in "/-":
                raise ValueError
        elif i >= n or s[i] != c:
            raise ValueError
        i += 1
        fi += 1
    if pm is not None:
        h = h % 12 + (12 if pm else 0)
    if y is None and mo is None and d is None and yday is None:
        return datetime(1900, 1, 1, h, mi, sec, us).strftime("%H:%M:%S")
    if yday is not None:
        base = datetime(y or 1900, 1, 1) + timedelta(days=yday - 1)
        mo, d = base.month, base.day
    return datetime(y or 1900, mo or 1, d or 1, h, mi, sec, us)


def dt_parse_text(s, f, l=None, tz=None):
    """dt_parse as Alteryx canonical text, so one UDF serves date, datetime and time."""
    v = dt_parse(s, f, l, tz)
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S") + (f".{v.microsecond:06d}" if v.microsecond else "")
    return v


@_safe
def to_date(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(x))
    d = parse_dt(x)
    return d.date() if d else None


@_safe
def to_datetime(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return datetime(1899, 12, 30) + timedelta(seconds=round(float(x) * 86400))
    return parse_dt(x)


# ------------------------------------------------------------------- math ---

def _num(v):
    return None if v is None else float(v)


@_safe
def distance_miles(lat1, lon1, lat2, lon2):
    """DISTANCE(): great-circle miles on a spherical earth."""
    if None in (lat1, lon1, lat2, lon2):
        return None
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    c = math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(dl)
    # 3956.5625 mi reproduces Designer's own example (42,-90 -> 43,-80 = 513.473706)
    return math.acos(max(-1.0, min(1.0, c))) * 3956.5625


@_safe
def smart_round(x):
    """SmartRound: round to a multiple scaled to the magnitude of x (2 significant digits)."""
    if x is None or x == 0:
        return x
    mult = 10 ** (math.floor(math.log10(abs(x))) - 1)
    return round(math.floor(x / mult + 0.5) * mult, 12)


@_safe
def shift_left(n, b):
    return None if n is None or b is None else _signed64(int(n) << int(b))


@_safe
def shift_right(n, b):
    # arithmetic shift: Designer gives ShiftRight(-1, 1) = -1 (its help page says Int64 max)
    return None if n is None or b is None else _signed64(int(n)) >> int(b)


@_safe
def topn_idx(n, vals):
    if n is None or vals is None:
        return None
    pairs = sorted(((v, i) for i, v in enumerate(vals) if v is not None), key=lambda p: (-p[0], p[1]))
    n = int(n)
    return pairs[n][1] if 0 <= n < len(pairs) else None


@_safe
def range_median(vals):
    """RangeMedian(lo1, hi1, count1, lo2, hi2, count2, ...): median of grouped ranges
    by linear interpolation inside the range that holds the middle observation."""
    if not vals:
        return None
    triples = [vals[k:k + 3] for k in range(0, len(vals) - 2, 3)]
    triples = [t for t in triples if None not in t]
    total = sum(t[2] for t in triples)
    if total <= 0:
        return None
    half, run = total / 2, 0.0
    for lo, hi, cnt in sorted(triples):
        if cnt and run + cnt >= half:
            return lo + (half - run) / cnt * (hi - lo)
        run += cnt
    return None


# ------------------------------------------------------------------- tests ---

def _dict_key(s: str):
    out = []
    for m in re.finditer(r"(?:(?:^|(?<=\s))-)?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|.", s, re.S):
        tok = m.group(0)
        if tok[-1].isdigit():
            out.append((0, float(tok), len(tok.lstrip("-"))))
        else:
            out.append((1, tok.casefold(), 0))
    return out


@_safe
def compare_dictionary(a, b):
    if a is None or b is None:
        return None
    ka, kb = _dict_key(a), _dict_key(b)
    for x, y in zip(ka, kb):
        if x[0] != y[0]:
            return -1 if x[0] < y[0] else 1
        if x != y:
            return -1 if x < y else 1
    return (len(ka) > len(kb)) - (len(ka) < len(kb))


@_safe
def compare_digits(a, b, nd):
    if a is None or b is None or nd is None:
        return None
    nd = int(round(float(nd)))
    if not 1 <= nd <= 19:
        return None
    da, db = Decimal(repr(float(a))), Decimal(repr(float(b)))
    diff = abs(da - db)
    if diff == 0:
        return True
    big = max(abs(da), abs(db))
    return big.adjusted() - diff.adjusted() >= nd


@_safe
def soundex(s):
    if not s:
        return s
    codes = {**dict.fromkeys("bfpv", "1"), **dict.fromkeys("cgjkqsxz", "2"), **dict.fromkeys("dt", "3"),
             "l": "4", **dict.fromkeys("mn", "5"), "r": "6"}
    letters = [c for c in s.lower() if "a" <= c <= "z"]
    if not letters:
        return ""
    out, prev = letters[0].upper(), codes.get(letters[0], "")
    for c in letters[1:]:
        code = codes.get(c, "")
        if c in "hw":
            continue  # h and w never separate equal codes
        if code and code != prev:
            out += code
        prev = code
    return (out + "000")[:4]


@_safe
def soundex_digits(s):
    if s is None:
        return None
    dg = "".join(c for c in s if c.isdigit())
    return dg[:4] if dg else soundex(s)


# ------------------------------------------------------------- specialized ---

@_safe
def url_encode(s):
    if s is None:
        return None
    return quote(s.replace("\\", "/"), safe="/:?#[]@!$&'()*+,;=-._~")


@_safe
def url_encode_utf8(s):
    return None if s is None else quote(s, safe="-._~")


def env_var(name):
    """GetEnvironmentVariable. Velocity runs on a shared server, so only names listed
    in VELOCITY_FORMULA_ENV (comma-separated) are visible — never the server's secrets."""
    if not name:
        return None
    allowed = {v.strip() for v in os.environ.get("VELOCITY_FORMULA_ENV", "").split(",") if v.strip()}
    return os.environ.get(name) if name in allowed else None


# ------------------------------------------------------------------- files ---

def _sep(p: str) -> str:
    return "\\" if "\\" in p or "/" not in p else "/"


@_safe
def file_add_paths(a, b):
    if a is None or b is None:
        return None
    sep = _sep(a)
    return a.rstrip("\\/") + sep + b.lstrip("\\/")


@_safe
def file_get_dir(p):
    if p is None:
        return None
    p = p.rstrip("\\/")
    k = max(p.rfind("\\"), p.rfind("/"))
    return p[:k + 1] if k >= 0 else ""  # Designer keeps the trailing separator: C:\Temp\Data\


def _base(p):
    p = p.rstrip("\\/")
    return p[max(p.rfind("\\"), p.rfind("/")) + 1:]


@_safe
def file_get_ext(p):
    if p is None:
        return None
    b = _base(p)
    k = b.rfind(".")
    return b[k:] if k > 0 else ""


@_safe
def file_get_name(p):
    if p is None:
        return None
    b = _base(p)
    k = b.rfind(".")
    return b[:k] if k > 0 else b


@_safe
def file_exists(p):
    return None if p is None else os.path.exists(p)


# ----------------------------------------------------------------- finance ---

def _clean(vals):
    return [float(v) for v in (vals or []) if v is not None]


@_safe
def fin_fv(rate, n, pmt, pv, when):
    r, n, pmt, pv, w = float(rate), float(n), float(pmt or 0), float(pv or 0), 1.0 if when else 0.0
    if r == 0:
        return -(pv + pmt * n)
    g = (1 + r) ** n
    return -(pv * g + pmt * (1 + r * w) * (g - 1) / r)


@_safe
def fin_pv(rate, n, pmt, fv, when):
    r, n, pmt, fv, w = float(rate), float(n), float(pmt or 0), float(fv or 0), 1.0 if when else 0.0
    if r == 0:
        return -(fv + pmt * n)
    g = (1 + r) ** n
    return -(fv + pmt * (1 + r * w) * (g - 1) / r) / g


@_safe
def fin_pmt(rate, n, pv, fv, when):
    r, n, pv, fv, w = float(rate), float(n), float(pv or 0), float(fv or 0), 1.0 if when else 0.0
    if r == 0:
        return -(pv + fv) / n
    g = (1 + r) ** n
    return -(fv + pv * g) * r / ((1 + r * w) * (g - 1))


@_safe
def fin_nper(rate, pmt, pv, fv, when):
    r, pmt, pv, fv, w = float(rate), float(pmt), float(pv or 0), float(fv or 0), 1.0 if when else 0.0
    if r == 0:
        return -(pv + fv) / pmt
    z = pmt * (1 + r * w) / r
    return math.log((z - fv) / (z + pv)) / math.log(1 + r)


def _solve(f, guess=0.1):
    """Newton with a bisection fallback — the same root Excel's RATE/IRR return."""
    x = guess
    for _ in range(100):
        y = f(x)
        dy = (f(x + 1e-7) - y) / 1e-7
        if dy == 0:
            break
        nx = x - y / dy
        if abs(nx - x) < 1e-12:
            return nx
        x = nx
    lo, hi = -0.999999, 10.0
    if f(lo) * f(hi) > 0:
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        if f(lo) * f(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


@_safe
def fin_rate(n, pmt, pv, fv, when):
    """Alteryx bisects [0, 1] until the bracket is 5e-7 wide and rounds the midpoint to
    6 decimals: the only solver shape that reproduces all 8 Designer results (e.g.
    0.007702, not the exact 0.0077015). A root outside [0, 1] uses the general solver."""
    f = lambda r: (fin_fv(r, n, pmt, pv, when) or 0) - float(fv or 0)  # noqa: E731
    lo, hi = 0.0, 1.0
    flo = f(lo)
    if flo * f(hi) > 0:
        return _solve(f)  # ponytail: Alteryx's answer for roots outside [0,1] is unverified
    while hi - lo > 5e-7:
        mid = (lo + hi) / 2
        fm = f(mid)
        if (fm < 0) == (flo < 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return round((lo + hi) / 2, 6)


@_safe
def fin_npv(rate, vals):
    r = float(rate)
    return sum(v / (1 + r) ** (k + 1) for k, v in enumerate(_clean(vals)))


@_safe
def fin_irr(vals):
    v = _clean(vals)
    return _solve(lambda r: sum(x / (1 + r) ** k for k, x in enumerate(v)))


@_safe
def fin_mirr(frate, rrate, vals):
    v = _clean(vals)
    n = len(v) - 1
    pos = sum(x * (1 + float(rrate)) ** (n - k) for k, x in enumerate(v) if x > 0)
    neg = sum(x / (1 + float(frate)) ** k for k, x in enumerate(v) if x < 0)
    return (pos / -neg) ** (1 / n) - 1


def _pairs(vals, dates):
    out = []
    for v, d in zip(vals or [], dates or []):
        dt = parse_dt(d)
        if v is not None and dt is not None:
            out.append((float(v), dt))
    return out


@_safe
def fin_xnpv(rate, vals, dates):
    p = _pairs(vals, dates)
    d0 = p[0][1]
    return sum(v / (1 + float(rate)) ** ((d - d0).days / 365) for v, d in p)


@_safe
def fin_xirr(vals, dates):
    p = _pairs(vals, dates)
    d0 = p[0][1]
    return _solve(lambda r: sum(v / (1 + r) ** ((d - d0).days / 365) for v, d in p))


@_safe
def fin_mxirr(frate, rrate, vals, dates):
    p = _pairs(vals, dates)
    first, last = min(d for _, d in p), max(d for _, d in p)
    span = (last - first).days
    pos = sum(v * (1 + float(rrate)) ** ((last - d).days / 365) for v, d in p if v > 0)
    neg = sum(v / (1 + float(frate)) ** ((d - first).days / 365) for v, d in p if v < 0)
    return (pos / -neg) ** (365 / span) - 1


@_safe
def fin_fvschedule(principal, rates):
    out = float(principal)
    for r in _clean(rates):
        out *= 1 + r
    return out


# ------------------------------------------------------------- developer ---

def blob_encode(text, enc):
    """Blob Convert 'Put Text Data Into a Blob' (UTF16 = little-endian, no BOM)."""
    return None if text is None else text.encode(enc or "utf8")


def blob_decode(data, enc):
    return None if data is None else bytes(data).decode(enc or "utf8", errors="replace")


def base64_macro(text):
    """The stock Base64 Encoder macro: base64 of the UTF-8 bytes, but it pads by the
    CHARACTER count mod 3, so 'Pune ☢' (6 chars, 8 bytes) gets no '=' in Designer."""
    if text is None:
        return None
    import base64
    body = base64.b64encode(text.encode("utf8")).decode().rstrip("=")
    return body + {1: "==", 2: "="}.get(len(text) % 3, "")


# --------------------------------------------------------------- register ---

V, D, B, I, TS, DT = "VARCHAR", "DOUBLE", "BOOLEAN", "BIGINT", "TIMESTAMP", "DATE"
DL, VL = "DOUBLE[]", "VARCHAR[]"

UDFS = [
    ("ayx_encode", blob_encode, [V, V], "BLOB"), ("ayx_decode", blob_decode, ["BLOB", V], V),
    ("ayx_base64_macro", base64_macro, [V], V),
    ("ayx_getleft", get_left, [V, V], V), ("ayx_getright", get_right, [V, V], V),
    ("ayx_getpart", get_part, [V, V, D], V), ("ayx_getword", get_word, [V, D], V),
    ("ayx_countwords", count_words, [V], I), ("ayx_findnth", find_nth, [V, V, D], I),
    ("ayx_decompose", decompose_unicode_for_match, [V], V),
    ("ayx_md5_ascii", md5_ascii, [V], V), ("ayx_md5_unicode", md5_unicode, [V], V),
    ("ayx_regex_match", regex_match, [V, V, D], B), ("ayx_regex_replace", regex_replace, [V, V, V, D], V),
    ("ayx_regex_count", regex_count, [V, V, D], I),
    ("ayx_replacechar", replace_char, [V, V, V], V), ("ayx_replacefirst", replace_first, [V, V, V], V),
    ("ayx_strspn", strspn, [V, V], I), ("ayx_strcspn", strcspn, [V, V], I),
    ("ayx_stripquotes", strip_quotes, [V], V),
    ("ayx_padleft", lambda s, n, c: pad(s, n, c, True), [V, D, V], V),
    ("ayx_padright", lambda s, n, c: pad(s, n, c, False), [V, D, V], V),
    ("ayx_islower", lambda s: is_case(s, False), [V], B), ("ayx_isupper", lambda s: is_case(s, True), [V], B),
    ("ayx_bintoint", bin_to_int, [V], I), ("ayx_hextonumber", hex_to_number, [V], I),
    ("ayx_inttobin", int_to_bin, [I], V), ("ayx_inttohex", int_to_hex, [I], V),
    ("ayx_charfromint", char_from_int, [D], V), ("ayx_chartoint", char_to_int, [V], I),
    ("ayx_tocodepage", to_codepage, [V, D], V), ("ayx_fromcodepage", from_codepage, [V, D], V),
    ("ayx_unicodenormalize", unicode_normalize, [V, V], V),
    ("ayx_tonumber", to_number, [V, D, D, V], D), ("ayx_tostring", to_string, [D, D, V, V], V),
    ("ayx_dtadd", dt_add, [V, D, V], TS), ("ayx_dtdiff", dt_diff, [V, V, V], I),
    ("ayx_dttrim", dt_trim, [V, V], TS), ("ayx_dtseconds", dt_seconds, [V], D),
    ("ayx_dtquarter", dt_quarter, [V, D], I), ("ayx_dtweeknum", dt_weeknum, [V, D], I),
    ("ayx_dtworkdays", dt_workdays, [V, V, D], I),
    ("ayx_dttoutc", dt_to_utc, [V, V], TS), ("ayx_dttolocal", dt_to_local, [V, V], TS),
    ("ayx_dtformat", dt_format, [V, V, V, V], V), ("ayx_dtparse_text", dt_parse_text, [V, V, V, V], V),
    ("ayx_todate", to_date, [V], DT), ("ayx_todatetime", to_datetime, [V], TS),
    ("ayx_todate_n", to_date, [D], DT), ("ayx_todatetime_n", to_datetime, [D], TS),
    ("ayx_distance", distance_miles, [D, D, D, D], D), ("ayx_smartround", smart_round, [D], D),
    ("ayx_shiftleft", shift_left, [D, D], I), ("ayx_shiftright", shift_right, [D, D], I),
    ("ayx_topnidx", topn_idx, [D, DL], I), ("ayx_rangemedian", range_median, [DL], D),
    ("ayx_comparedictionary", compare_dictionary, [V, V], I), ("ayx_comparedigits", compare_digits, [D, D, D], B),
    ("ayx_soundex", soundex, [V], V), ("ayx_soundex_digits", soundex_digits, [V], V),
    ("ayx_urlencode", url_encode, [V], V), ("ayx_urlencode_utf8", url_encode_utf8, [V], V),
    ("ayx_env", env_var, [V], V),
    ("ayx_fileaddpaths", file_add_paths, [V, V], V), ("ayx_filegetdir", file_get_dir, [V], V),
    ("ayx_filegetext", file_get_ext, [V], V), ("ayx_filegetname", file_get_name, [V], V),
    ("ayx_fileexists", file_exists, [V], B),
    ("ayx_fv", fin_fv, [D, D, D, D, D], D), ("ayx_pv", fin_pv, [D, D, D, D, D], D),
    ("ayx_pmt", fin_pmt, [D, D, D, D, D], D), ("ayx_nper", fin_nper, [D, D, D, D, D], D),
    ("ayx_rate", fin_rate, [D, D, D, D, D], D), ("ayx_npv", fin_npv, [D, DL], D),
    ("ayx_irr", fin_irr, [DL], D), ("ayx_mirr", fin_mirr, [D, D, DL], D),
    ("ayx_xnpv", fin_xnpv, [D, DL, VL], D), ("ayx_xirr", fin_xirr, [DL, VL], D),
    ("ayx_mxirr", fin_mxirr, [D, D, DL, VL], D), ("ayx_fvschedule", fin_fvschedule, [D, DL], D),
]


def register(c) -> None:
    for name, fn, args, ret in UDFS:
        try:
            c.create_function(name, fn, args, ret, null_handling="special")
        except Exception:  # noqa: BLE001 - already registered on this connection
            pass
    from . import spatial  # the Spatial tools' ayx_st_* functions
    spatial.register(c)
    from . import codetools  # Download's ayx_download (allowlisted hosts only)
    codetools.register(c)
