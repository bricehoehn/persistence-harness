"""Small helpers for the words the harness writes: cutting text without cutting
through a word, text on one line, a list in words, the UTC date and time stamps
used in the names of files, and times as the model is shown them (shown_timezone)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from .config import LOCAL_ZONE

_SENTENCE_END = re.compile(r"[.!?。！？]['\")\]]?\s|\n")
SEARCH_BACK = 200


CHARS_PER_TOKEN = 3






READ_MARK = "| "


def marked(text: str) -> str:
    """READ_MARK in front of every line of `text`, every kind of line break counted as
    one (as `world.clean.quote_web` counts them); an empty line gets the bare mark."""
    lines = text.splitlines() or [""]
    return "\n".join(f"{READ_MARK}{line}" if line else READ_MARK.rstrip() for line in lines)







_LEFT_RAW = re.compile("[\x7f-\x9f  \ud800-\udfff]")


def held(text: str) -> str:
    """Text that is not the harness's own (the model's words, a site's, what the model's machine
    printed) inside a line of the harness's, as one rule everywhere (Settings.quoted_in_lines): in
    quotation marks as JSON writes them, every control character and every character that breaks
    a line by any count written as an escape (\\n, \\u2028, ...). So nothing of it can close the
    quotation, begin a line, or read as words of the harness's; json.loads gives the text back."""
    return escaped(json.dumps(text, ensure_ascii=False))


def escaped(written: str) -> str:
    """JSON as json.dumps(..., ensure_ascii=False) writes it, with what it leaves raw of the
    characters `held` escapes (_LEFT_RAW) written as \\uXXXX too: the same JSON value."""
    return _LEFT_RAW.sub(lambda m: f"\\u{ord(m.group()):04x}", written)


def unmarked(text: str) -> str:
    """`text` with READ_MARK (or the bare mark of an empty line) taken off the front of
    each of its lines, when every line has it; otherwise the text as it was."""
    lines = text.split("\n")
    if not lines or not all(l.startswith(READ_MARK) or l == READ_MARK.rstrip() for l in lines):
        return text
    return "\n".join(l[len(READ_MARK):] if l.startswith(READ_MARK) else "" for l in lines)


def _reach(limit: int) -> int:
    """Never give up more than a quarter of what may be shown for a clean cut."""
    return min(SEARCH_BACK, max(1, limit // 4))


def clip(text: str, limit: int) -> tuple[str, bool]:
    """Keep the start of `text`, at most `limit` characters, ending at a sentence
    end or, failing that, a word end. Returns the kept text and whether it was cut."""
    if len(text) <= limit:
        return text, False
    head = text[:limit]
    floor = limit - _reach(limit)
    ends = [m.end() for m in _SENTENCE_END.finditer(head, floor)]
    if ends:
        return head[:ends[-1]].rstrip(), True
    space = max(head.rfind(" ", floor), head.rfind("\t", floor))
    return (head[:space].rstrip() if space > 0 else head), True


def clip_start(text: str, limit: int) -> tuple[str, bool]:
    """Keep the end of `text`, at most `limit` characters, starting at a
    paragraph, sentence or word start."""
    if limit <= 0:
        return "", bool(text)
    if len(text) <= limit:
        return text, False
    tail = text[-limit:]
    ceiling = min(len(tail), 3 * _reach(limit))
    para = tail.find("\n\n", 0, ceiling)
    if para >= 0:
        return tail[para:].lstrip(), True
    match = _SENTENCE_END.search(tail, 0, ceiling)
    if match:
        return tail[match.end():].lstrip(), True
    space = tail.find(" ", 0, ceiling)
    return (tail[space + 1:] if space >= 0 else tail), True


def one_line(text: str, limit: Optional[int] = None) -> str:
    """The text with every run of white space, line breaks included, made one
    space; at most `limit` characters of it if given."""
    joined = " ".join(text.split())
    return joined if limit is None else joined[:limit]


def one_line_is(pieces: Iterable[str], line: str) -> bool:
    """Whether one_line() of the text that `pieces` make when joined is `line`, reading the
    pieces only as far as needed to tell (a text far longer than `line` is not read whole)."""
    at = 0
    pending = ""

    def word(w: str) -> bool:
        nonlocal at
        if at:
            if line[at:at + 1] != " ":
                return False
            at += 1
        if line[at:at + len(w)] != w:
            return False
        at += len(w)
        return True

    for piece in pieces:
        part = pending + piece
        words = part.split()
        pending = words.pop() if words and not part[-1].isspace() else ""
        if not all(word(w) for w in words) or len(pending) > len(line) - at:
            return False
    return (not pending or word(pending)) and at == len(line)


def in_words(names: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def utc_day(ts: float) -> str:
    """The UTC date of a moment, as in the names of journal copies and archive copies."""
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


UTC_STAMP = "%Y%m%dT%H%M%SZ"


def utc_stamp(ts: float) -> str:
    """A moment to the second in UTC, as in the names of the model's mail and screenshots."""
    return datetime.fromtimestamp(ts, timezone.utc).strftime(UTC_STAMP)






LOCAL_STANDS_FOR: Optional[str] = None


def _named(tz: str) -> Optional[str]:
    """The zone name `tz` stands for; None for the PC's own zone."""
    return LOCAL_STANDS_FOR if tz == LOCAL_ZONE else tz


def shown_moment(ts: float, tz: str = "UTC") -> datetime:
    """A moment in the zone times are shown in (Settings.shown_timezone): "local" is the
    PC's own zone, with the offset the PC's rules give for that moment."""
    name = _named(tz)
    if name is None:
        return datetime.fromtimestamp(ts, timezone.utc).astimezone()
    return datetime.fromtimestamp(ts, ZoneInfo(name))


def zone_mark(moment: datetime) -> str:
    """The offset of a shown moment from UTC, compact and unambiguous: "UTC", "UTC-6",
    "UTC+5:30"."""
    minutes = round(moment.utcoffset().total_seconds() / 60)
    if not minutes:
        return "UTC"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{'+' if minutes > 0 else '-'}{hours}" + (f":{rest:02d}" if rest else "")


def fmt_ts(ts: float, tz: str = "UTC") -> str:
    """A moment as the model is shown it: "2030-01-31 14:40 UTC+1" (with tz "UTC", as before:
    "2030-01-31 13:40 UTC")."""
    moment = shown_moment(ts, tz)
    return f"{moment:%Y-%m-%d %H:%M} {zone_mark(moment)}"


def fmt_ts_seconds(ts: float, tz: str = "UTC") -> str:
    """A moment to the second, as fmt_ts with its seconds: "2030-01-31 20:03:35 UTC+1" (only where
    the minute alone would not tell it apart: wake.alarms_line)."""
    moment = shown_moment(ts, tz)
    return f"{moment:%Y-%m-%d %H:%M:%S} {zone_mark(moment)}"


def shown_day(ts: float, tz: str = "UTC") -> str:
    """The day of a moment in the shown zone, YYYY-MM-DD (notes labels)."""
    return f"{shown_moment(ts, tz):%Y-%m-%d}"


def day_bounds(day: str, tz: str = "UTC") -> tuple[float, float]:
    """The first moment of a day in the shown zone, and of the day after (read's date).
    A day written rightly that the PC's clock cannot reach (9999-12-31, whose next day is past
    the calendar's end; in the PC's own zone on Windows, a day before 1970 or past about
    the year 3000, which its clock functions do not take)
    gives NO_MOMENTS: no item can be dated in it. ValueError for a day not written YYYY-MM-DD."""
    start = datetime.strptime(day, "%Y-%m-%d")
    name = _named(tz)
    zone = ZoneInfo(name) if name is not None else None
    try:
        after = start + timedelta(days=1)
        if zone is None:
            return start.astimezone().timestamp(), after.astimezone().timestamp()
        return start.replace(tzinfo=zone).timestamp(), after.replace(tzinfo=zone).timestamp()
    except (OverflowError, OSError):
        return NO_MOMENTS



NO_MOMENTS = (float("inf"), float("inf"))
