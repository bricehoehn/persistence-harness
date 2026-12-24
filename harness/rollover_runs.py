"""Evidence for grouping bare pauses in the carried calls at a rollover."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from . import archive as A
from .model import KEPT
from .text import fmt_ts_seconds
from .tools import ToolResult

_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}"
_ZONE = r" UTC(?:[-+][0-9]{1,2}(?::[0-9]{2})?)?"

_CLOCK = re.compile(
    rf"\[now\]\ntime: {_TIME}{_ZONE}\ntime since your last reply: "
    r"(?:[0-9]+[sm]|[0-9]+h [0-9]{2}m|[0-9]+d [0-9]+h)"
    r"(?P<mail>\nmail: (?:none|[0-9]+ unread))?"
    rf"(?P<alarms>\nalarms: (?:none set|[1-9][0-9]* set, next due "
    rf"{_TIME}(?::[0-9]{{2}})?{_ZONE}))?"
    r"(?:\ncontext: [0-9][0-9,]* tokens after your last reply"
    r"(?P<eligible>; it can be ended from here)?)?"
)
_WAKE_FIELDS = {"now", "mail", "alarms", "notices", "unread", "arrived"}

_CLOCK_TICK = 0.05


@dataclass(frozen=True)
class _Pause:
    seq: int
    use: dict
    item: int
    began: float
    ended: float
    key: tuple[str, float, str | None, str | None, bool]

    def follows(self, other: _Pause) -> bool:
        return (
            self.seq == other.seq + 2
            and self.item == other.item + 2
            and self.began >= other.ended
            and self.key == other.key
        )


def _settled(
    db: sqlite3.Connection,
    ctx: int,
    messages: list[tuple[int, str, list[dict]]],
    links: dict[tuple[str, str], int],
) -> Iterator[_Pause]:
    candidates = []
    for (seq, role, reply), (next_seq, next_role, answer) in pairwise(messages):
        reply = [block for block in reply if block.get("type") != KEPT]
        if (
            role != "assistant"
            or next_role != "user"
            or next_seq != seq + 1
            or len(reply) != 1
            or len(answer) != 1
        ):
            continue
        use, result = reply[0], answer[0]
        uid = use.get("id")
        item = links.get((A.ACTION, uid))
        if (
            use.get("type") == "tool_use"
            and use.get("name") == "pause"
            and item is not None
            and (A.OBSERVATION, uid) not in links
            and result.keys() == {"type", "tool_use_id", "content"}
            and result["type"] == "tool_result"
            and result["tool_use_id"] == uid
            and isinstance(result["content"], str)
            and (clock := _CLOCK.fullmatch(result["content"]))
        ):
            candidates.append((seq, use, item, clock))
    if not candidates:
        return



    rows = db.execute(
        "SELECT t.tool_use_id, t.started_ts, t.finished_ts, t.input, t.extra, t.result, "
        "w.text, w.meta FROM json_each(?) AS p "
        "CROSS JOIN tool_runs AS t ON t.tool_use_id=json_extract(p.value, '$[0]') "
        "CROSS JOIN items AS w ON w.id=json_extract(p.value, '$[1]')+1 "
        "WHERE t.context_no=? AND t.name='pause' AND t.status='done' "
        "AND t.finished_ts >= t.started_ts AND w.context_no=t.context_no "
        "AND w.kind=? AND w.source=?",
        (json.dumps([(use["id"], item) for _, use, item, _ in candidates]), ctx, A.WAKE, A.HARNESS),
    )
    completed = {row[0]: tuple(row)[1:] for row in rows}
    for seq, use, item, clock in candidates:
        row = completed.get(use["id"])
        if row is None:
            continue
        began, ended, args, _, _, wake, _ = row
        if wake != clock.string or args != json.dumps(use["input"]):
            continue
        until = _plain_deadline(row)
        if until is None:
            continue
        state = (clock["mail"], clock["alarms"], bool(clock["eligible"]))
        yield _Pause(seq, use, item, began, ended, (args, round(until - began, 6), *state))


def _plain_deadline(row):
    began, ended, _, extra, result, wake, meta = row
    try:
        planned, saved, events = (json.loads(value or "{}") for value in (extra, result, meta))
    except ValueError:
        return None
    if not all(isinstance(value, dict) for value in (planned, saved, events)):
        return None
    until = planned.get("until")
    if (
        planned.keys() - {"from", "until"}
        or planned.get("from", began) != began
        or not isinstance(until, (int, float))
        or not began < until <= ended + _CLOCK_TICK
    ):
        return None
    plain = ToolResult(wake).__dict__
    if saved.get("text") != wake or any(k not in plain or v != plain[k] for k, v in saved.items()):
        return None
    if (
        events.get("now") is not True
        or events.keys() - _WAKE_FIELDS
        or any(events.get(k) for k in ("mail", "alarms", "notices", "arrived", "unread"))
    ):
        return None
    return until


def _summary(first: _Pause, last: _Pause, count: int, timezone: str) -> str:
    start = fmt_ts_seconds(first.began, timezone)
    end = fmt_ts_seconds(last.ended, timezone)
    elapsed = round(last.ended - first.began)
    state = "".join(
        f". {line.strip()}"
        for line in first.key[2:4]
        if line and line not in ("\nmail: none", "\nalarms: none set")
    )
    return (
        f"[{count:,} pauses, {start} to {end} ({elapsed:,}s elapsed){state}. "
        f"Archive items {first.item}-{last.item + 1}.]"
    )


def pauses(
    db: sqlite3.Connection,
    ctx: int,
    messages: list[tuple[int, str, list[dict]]],
    links: dict[tuple[str, str], int],
    timezone: str,
) -> Iterator[tuple[dict, int, range, str]]:
    """Yield the last call, count, archive range and summary for each run of bare pauses."""
    first = last = None
    count = 0
    for pause in _settled(db, ctx, messages, links):
        if last is None or not pause.follows(last):
            if count > 1:
                yield (
                    last.use,
                    count,
                    range(first.item, last.item + 2),
                    _summary(first, last, count, timezone),
                )
            first, count = pause, 0
        count += 1
        last = pause
    if count > 1:
        yield (
            last.use,
            count,
            range(first.item, last.item + 2),
            _summary(first, last, count, timezone),
        )
