"""Two separate exports of the Details reports: `operator`, for the owner alone, and `public`, a
few coarse totals that could be shown to others.

Both read one moment of the archive when asked, change nothing, and only return their data:
nothing here saves, sends or publishes it. Each names every field it gives, so a field added to a
report later is in neither until it is named here. `public` is made from the reports themselves,
never from the operator export.

In both, null means not recorded or not readable, and zero means recorded as none."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from typing import Any, NamedTuple

from .. import stop_records as SR
from .. import stopfacts as F
from ..config import EARLIER_DEFAULTS
from ..context_limits import REFERENCE, limits
from ..health import is_number
from ..naming import canonical
from ..replies import FOR_PC_USE
from ..stats import OUTCOMES, ROOM_REACHED, STREAMS, summary
from ..tool_policy import _FIXED, TOOLS
from . import LARGEST_PAGE, contexts, diagnostics, missing_tables, snapshot, timeline
from .health import READINGS, SERIES

VERSION = 1
OPERATOR, PUBLIC = "persistent-agent operator export", "persistent-agent public summary"
PRIVATE = "Private: for the owner only. Not for sharing. For that, there is the public summary."
_TABLES = ("alarms", "calls", "contexts", "guard_log", "items", "journal", "messages")
_TABLES += ("notes_versions", "recall_log", "stamps", "state", "tool_runs")

_DAMAGED = (sqlite3.Error, ValueError, TypeError, LookupError, AttributeError, RecursionError)
_WITHHELD = diagnostics._WITHHELD
_number, _switch, _setting = diagnostics._number, diagnostics._switch, diagnostics._setting





class _Some(NamedTuple):
    """An object of which only the recorded fields are given, and only those with these names."""

    names: frozenset[str]
    form: Any


def _word(*words: Any) -> Callable[[Any], Any]:
    return lambda value: value if type(value) is str and value in words else _WITHHELD


def _text(value: Any) -> Any:
    """The words `details.health` made of its numbers."""
    usable = type(value) is str and not re.search(r"\\|://|@", value)
    return value if usable and not diagnostics.SECRET.search(value) else _WITHHELD


def _checked(value: Any) -> Any:
    """A value `diagnostics` already gave only in its form."""
    return value if type(value) in (str, bool) else _number(value)


def _commit(value: Any) -> Any:
    return value if type(value) is str and re.fullmatch("[0-9a-f]{40,64}", value) else _WITHHELD


def _time(value: Any) -> Any:
    known = diagnostics._time(value)
    return _WITHHELD if known is None else known


def _tool(value: Any) -> Any:
    """A name the model made up is its own words."""
    name = canonical(value) if type(value) is str else None
    return name if name in TOOLS + _FIXED else "other"


def _point(value: Any) -> Any:
    usable = isinstance(value, list) and len(value) == len(("ts", "value"))
    return value if usable and all(is_number(part) for part in value) else _WITHHELD


def _same(form: Any, names: Iterable[str]) -> dict[str, Any]:
    return dict.fromkeys(names, form)


_SPREAD = _same(_number, ("count", "min", "median", "mean", "max"))
_PLACE = {"item": _number, "ts": _time}
_LINKS = {"count": _number, "newest": [_number]}
_NAMES = frozenset(diagnostics._SETTINGS | EARLIER_DEFAULTS.keys() | limits(REFERENCE).keys())
_LOCKED = _NAMES | {"machine_cpus", "machine_memory_gb"}
_STAMPED = frozenset(diagnostics._STAMP)
_CAUSES = (SR.PC, SR.OUTAGE, SR.MACHINE, SR.FILES, SR.CRASH, SR.SELF)
_CAUSES += ("by_hand", "by_model")
_PHASES = (SR.BEGAN, SR.ENDED, SR.RESTARTED, SR.CLEARED_PHASE)

_COVERS = {
    **_same(_number, ("items", "first_item", "last_item")),
    **_same(_time, ("first_ts", "last_ts")),
}
_HEALTH = {
    "summary": _text,
    "series": _same([_point], SERIES),
    "readings": {
        name: {
            "unit": _word(unit),
            "covers": _word(covers),
            "value": _number,
            "ts": _time,
            "state": _word("current", "earlier", "not recorded"),
        }
        for name, (_, unit, covers) in READINGS.items()
    },
    "long_intervals": [{"from": _time, "to": _time, "restarted": _switch}],
    "coverage": {
        **_same(_number, ("samples", "damaged", "copies", "incomplete")),
        **_same(_number, ("long_intervals", "marked_gaps")),
        **_same(_time, ("first_ts", "last_ts")),
        **_same(_switch, ("thinned", "log_rotated")),
    },
}
_DIAGNOSTICS = {
    "now": {
        "marked_running": _switch,
        **_same(_time, ("last_beat_ts", "stopped_itself_ts", "ended_by_model_ts")),
        **_same(_time, ("machine_started_ts", "machine_seen_ts")),
        "stop_facts": {
            "thinking": _word(*F.THINKING, "unknown"),
            "machine": _word(*F.MACHINE, "unknown"),
            "internet": _word(*F.INTERNET, "unknown"),
        },
    },
    "problems": {
        **_same(_number, ("calls", "groups", "requests_unfinished", "contexts_rejected")),
        "calls_not_done": [
            {
                "tool": _tool,
                "outcome": _word(*OUTCOMES, "other"),
                "kind": _checked,
                "count": _number,
                **_same(_time, ("first_ts", "last_ts")),
            }
        ],
        "replies_cut": _Some(
            frozenset((FOR_PC_USE, "by a stop by hand", ROOM_REACHED, "reason unknown")), _number
        ),
        "guard": _Some(frozenset((*diagnostics._GUARDS, "other")), _number),
    },
    "build": {"commit": _commit, **_same(_time, ("commit_ts", "started_ts", "unmarked_since"))},
    "began_with": {
        "settings": _Some(_NAMES, _checked),
        "context_plan": _Some(_NAMES, _checked),
        "locked": _Some(_LOCKED, _checked),
        "withheld": [_word(*_LOCKED)],
    },
}
_RUN = {
    "start": {"how": _word("started", SR.RESTARTED, "again", "no_record"), **_PLACE},
    "end": {
        "kind": _word(
            *("by_hand", "at_once", SR.SELF, "ended_by_model", "unclean", "running", "no_record")
        ),
        "recorded_by": _word("harness"),
        "marked_stopped": _switch,
        **_PLACE,
    },
    "last_item": _number,
    "last_ts": _time,
    "interruptions": _same(_number, diagnostics._PARTS),
}
_SETUP = {
    **_same(_number, ("call", "context", "replies")),
    "ts": _time,
    "setup": {"values": _Some(_STAMPED, _checked), "withheld": [_word(*_STAMPED)]},
    "changed": _Some(_STAMPED, [_checked]),
}
_CONTEXT = {
    **_same(_number, ("no", "first_item", "last_item", "opening_item", "notes_at_start")),
    **_same(_time, ("started_ts", "ended_ts")),
    "ending": {
        "how": _word(
            contexts.VOLUNTARY,
            contexts.AUTOMATIC,
            contexts.INTERRUPTED,
            contexts.ENDED_RUN,
            "open",
        ),
        "recorded": _word("turnover", *contexts._ENDINGS),
        **_same(_number, ("item", "after_item")),
    },
    "notices": [
        {
            "stage": lambda value: value if value == "last" else _number(value),
            "tokens": _number,
            "estimated": _switch,
            **_PLACE,
        }
    ],
    "tokens": _same(_number, ("first", "peak", "replies", "measured")),
    "settings": _Some(_NAMES, _setting),
    "saved": {
        **_same(_number, ("journal", "characters", "edits")),
        "how": _word(*contexts._BY_SAVE),
        "cut_off": _switch,
        **_PLACE,
    },
    "notes_versions": _LINKS,
    "alarms_set": _LINKS,
}
_ACTIVITY = {
    "replies": {
        **_same(_number, ("count", "output_tokens", "thinking_chars", "answer_chars")),
        **_same(_SPREAD, ("prompt_tokens", "tokens_per_second", "seconds")),
    },
    "empty_replies": _number,
    "runs": _same(_SPREAD, ("near_identical", "no_text_no_action")),
    "tools": [_same(_number, ("calls", *OUTCOMES)) | {"tool": _tool}],
    "guard": [
        {
            "kind": _word(*diagnostics._GUARDS),
            "stream": _word(*STREAMS),
            **_same(_number, ("counted", "n")),
        }
    ],
    "pauses": {
        **_same(_SPREAD, ("requested_minutes", "planned_seconds", "elapsed_seconds")),
        **_same(_number, ("capped", "ended_early", "open", "end_not_recorded")),
    },
    "ticks": _Some(frozenset(("with_action", "without_action", "unanswered")), _number),
    "messages": {
        "to_model": _same(_number, ("archived", "listed", "read", "unread_now")),
        "from_model": _same(_number, ("archived", "not_sent", "waiting_now")),
    },
    "journal_entry_chars": _SPREAD,
    "journal_edits": _number,
    "alarms": _same(_number, ("set_", "fired")),
    "recall": _same(_number, ("surfacings", "items", "opened_later")),
}
_EVENT = {
    **_same(_number, ("item", "context", "about")),
    "ts": _time,
    "type": _word(*timeline.TYPES),
    "what": _word(
        *_PHASES,
        *("at_once", "started", "asked", "ended_by_model"),
        *("to_model", "from_model", "read", "listed", "not_sent"),
        *("to_other_model", "from_other_model"),
    ),
    "cause": _word(*_CAUSES),
    "tool": _tool,
    "from_outside": _switch,
}


def operator(
    db: sqlite3.Connection,
    *,
    now: float,
    health: dict[str, Any] | None = None,
    facts: F.Facts | None = None,
) -> Iterator[str]:
    """The whole export as pieces of one JSON object, a page of rows at a time.

    `health`: what `details.health.report` gave, as the health log is outside the archive.
    `facts`: as for `diagnostics.report`. Join or write the pieces in order, soon and on the
    connection's own thread: the read stays open until the last one, or until `close()`.

    `runs`, `setups`, `contexts` and `timeline` are whole, newest first. No text of a message,
    thought, note, call, result or record is given: an item number points to it. `left_out` says
    what is not there: `unavailable` (tables or columns this archive lacks), `unreadable`
    (parts that ended early or are null because of damage, with the kind of error) and
    `withheld` (fields with a value that did not have its form)."""
    writer = _Writer()
    with snapshot(db):
        lacking = missing_tables(db, _TABLES)
        head = {"format": OPERATOR, "version": VERSION, "notice": PRIVATE, "made_ts": now}
        yield json.dumps(head, allow_nan=False)[:-1]
        yield writer.part("covers", _COVERS, lambda: _covers(db))
        yield writer.part("health", _HEALTH, lambda: health)
        report = writer.tried("diagnostics", lambda: diagnostics.report(db, facts)) or {}
        lacking += [name for name in report.get("unavailable", ()) if name not in lacking]
        yield writer.part("diagnostics", _DIAGNOSTICS, lambda: report or None)

        for name, shape, read in (
            ("runs", _RUN, diagnostics.runs),
            ("setups", _SETUP, diagnostics.setups),
        ):
            yield from writer.rows(name, shape, _pages(db, read, name, report.get(name)))
        for name, shape, read, key, needs in (
            ("contexts", _CONTEXT, contexts.page, "contexts", {"contexts", "items"}),
            ("timeline", _EVENT, timeline.page, "events", {"items"}),
        ):
            pages = () if needs & {*lacking} else _pages(db, read, key)
            yield from writer.rows(name, shape, pages)
        yield writer.part("activity", _ACTIVITY, lambda: _activity(db))
    left_out = {
        "unavailable": sorted(lacking) + ([] if health else ["health"]),
        "unreadable": writer.unreadable,
        "withheld": sorted(writer.withheld),
    }
    yield f', "left_out": {json.dumps(left_out)}}}'


class _Writer:
    """Writes the parts, and keeps what could not be given."""

    def __init__(self) -> None:
        self.unreadable: dict[str, str] = {}
        self.withheld: set[str] = set()

    def tried(self, name: str, make: Callable[[], Any]) -> Any:
        try:
            return make()
        except _DAMAGED as error:
            self.unreadable[name] = type(error).__name__
            return None

    def part(self, name: str, shape: Any, make: Callable[[], Any]) -> str:
        return f', "{name}": {self._written(shape, self.tried(name, make), name)}'

    def rows(self, name: str, shape: Any, pages: Iterable[list | None]) -> Iterator[str]:
        """A list, or null where no page could be read."""
        yield f', "{name}": '
        mark = "null"
        try:
            for page in pages:
                if page is None:
                    break
                mark = "[" if mark == "null" else mark
                for row in page:
                    yield mark + self._written(shape, row, name)
                    mark = ","
        except _DAMAGED as error:
            self.unreadable[name] = type(error).__name__
        yield {"null": "null", "[": "[]", ",": "]"}[mark]

    def _written(self, shape: Any, value: Any, where: str) -> str:
        return json.dumps(self._given(shape, value, where), allow_nan=False)

    def _given(self, shape: Any, value: Any, where: str) -> Any:
        """The value in this shape. What is not of its form is null, and `where` is noted."""
        if value is None:
            return None
        if isinstance(shape, _Some) and isinstance(value, dict):
            if value.keys() - shape.names:
                self.withheld.add(f"{where}: other names")
            names = sorted(value.keys() & shape.names)
            return {n: self._given(shape.form, value[n], f"{where}.{n}") for n in names}
        if isinstance(shape, dict) and isinstance(value, dict):
            return {n: self._given(s, value.get(n), f"{where}.{n}") for n, s in shape.items()}
        if isinstance(shape, list) and isinstance(value, list):
            return [self._given(shape[0], part, where) for part in value]
        given = shape(value) if callable(shape) else _WITHHELD
        if given is _WITHHELD:
            self.withheld.add(where)
            return None
        return given


def _pages(
    db: sqlite3.Connection, read: Callable[..., dict], key: str, first: dict | None = None
) -> Iterator[list | None]:
    """The rows of every page, each read when the one before it is written."""
    page = first or read(db, limit=LARGEST_PAGE)
    while True:
        yield page[key]
        if page["before"] is None:
            return
        page = read(db, before=page["before"], limit=LARGEST_PAGE)


def _covers(db: sqlite3.Connection) -> dict[str, Any]:
    items, first, last = db.execute("SELECT COUNT(*), MIN(id), MAX(id) FROM items").fetchone()
    return {
        "items": items,
        "first_item": first,
        "last_item": last,
        "first_ts": timeline._time(db, first),
        "last_ts": timeline._time(db, last),
    }


def _activity(db: sqlite3.Connection) -> dict[str, Any]:
    """The statistics, each tool with its outcomes at zero where there were none."""
    found = summary(db)
    tools = [
        {"tool": name, **dict.fromkeys(OUTCOMES, 0), **counts}
        for name, counts in found["tools"].items()
    ]
    return {**found, "tools": tools}




FEW = 10
UNDER, TOO_FEW = f"under {FEW}", "too few to say"

_NAMED = ("shell", "set_watch", "desktop", "web_search", "read_page", "search", "read")
_NAMED += ("notes_add", "notes_replace", "pause", "set_alarm", "end_context")
_OF_MESSAGES = ("read_mail", "send_mail", "send_message")
_ENDS = (contexts.VOLUNTARY, contexts.AUTOMATIC, contexts.INTERRUPTED, contexts.ENDED_RUN)
_ENDS += ("open", "not_recorded")
_CALLS = ("count", "refused", "not_run", "failed", "same_as_previous")
_GUARDS = ("circling", "same_call", "backstop")
NOT_COUNTED = (
    "messages and the tools for them",
    "stops by hand and for use of the computer, and what they interrupted",
    "model, settings, computer and dates",
)


def public(db: sqlite3.Connection) -> dict[str, Any]:
    """Coarse totals of a whole run, and nothing else: every value is null, a rounded number or a
    word written in this file. `not_readable` names the parts a damaged or older archive could
    not give. Their fields are null, not zero."""
    writer = _Writer()
    with snapshot(db):
        found = writer.tried("activity", lambda: _public_activity(summary(db)))
        ended = writer.tried("contexts", lambda: _public_contexts(db))
    found, ended = found or {}, ended or {}
    tokens = found.get("tokens") if ended.get("replies_measured") == found.get("replies") else None
    calls, pauses = found.get("calls", {}), found.get("pauses", {})
    return {
        "format": PUBLIC,
        "version": VERSION,
        "not_counted": list(NOT_COUNTED),
        "not_readable": [name for name in ("activity", "contexts") if name in writer.unreadable],
        "hours": _about(found.get("hours")),
        "contexts": {
            "count": _about(ended.get("count")),
            "ended": {how: _about(ended.get("ended", {}).get(how)) for how in _ENDS},
            "largest_tokens": _rough(ended.get("largest")),
        },
        "replies": {
            "count": _about(found.get("replies")),
            "tokens_written": _about(tokens),
            "tokens_per_second": _middle(found.get("speed")),
            "seconds": _middle(found.get("seconds")),
            "empty": _about(found.get("empty")),
            "near_identical_runs": _about(found.get("alike")),
            "no_text_no_action_runs": _about(found.get("silent")),
        },
        "calls": {name: _about(calls.get(name)) for name in _CALLS},
        "tools": {name: _about(found.get("tools", {}).get(name)) for name in (*_NAMED, "other")},
        "pauses": {
            "minutes_asked": _middle(pauses.get("requested_minutes")),
            "capped": _about(pauses.get("capped")),
        },
        "loop_guard": {name: _about(found.get("guard", {}).get(name)) for name in _GUARDS},
        "restarts_after_unclean_stop": _about(found.get("unclean")),
        "machine_unreachable": _about(found.get("unreachable")),
    }


def _zeros(names: Iterable[str]) -> Counter:
    return Counter(dict.fromkeys(names, 0))


def _public_activity(report: dict[str, Any]) -> dict[str, Any]:

    tools, calls, guard = (_zeros(names) for names in ((*_NAMED, "other"), _CALLS, _GUARDS))
    for name, counts in report["tools"].items():
        tool = canonical(name)
        if tool in _OF_MESSAGES:
            continue
        tools[tool if tool in _NAMED else "other"] += counts["calls"]
        calls["count"] += counts["calls"]
        for outcome in _CALLS[1:]:
            calls[outcome] += counts.get(outcome, 0)
    for row in report["guard"]:
        guard[row["kind"]] += row["n"]
    replies, runs, stops = report["replies"], report["runs"], report["stops"]
    seconds = report["span"].get("seconds")
    return {
        "hours": seconds / 3600 if is_number(seconds) else None,
        "replies": replies["count"],
        "tokens": replies["output_tokens"],
        "speed": replies["tokens_per_second"],
        "seconds": replies["seconds"],
        "empty": report["empty_replies"],
        "alike": runs["near_identical"]["count"],
        "silent": runs["no_text_no_action"]["count"],
        "calls": calls,
        "tools": tools,
        "pauses": report["pauses"],
        "guard": guard,
        "unclean": stops["unclean_restarts"],
        "unreachable": stops["machine_unreachable"],
    }


def _public_contexts(db: sqlite3.Connection) -> dict[str, Any]:
    """`replies_measured`: replies with a recorded size, so a total is not given for a part."""
    if missing := missing_tables(db, ("contexts", "items")):
        raise LookupError(missing)
    ended, measured, largest = _zeros(_ENDS), 0, None
    for page in _pages(db, contexts.page, "contexts"):
        for context in page or ():
            ended[context["ending"]["how"] or "not_recorded"] += 1
            if tokens := context["tokens"]:
                measured += tokens["measured"]
                largest = max(largest or 0, tokens["peak"] or 0) or None
    return {
        "count": ended.total(),
        "ended": ended,
        "replies_measured": measured,
        "largest": largest,
    }


def _about(total: Any) -> int | str | None:
    """A total to two digits and at least to the nearest ten, so the exact one is not told."""
    if not is_number(total):
        return None
    if 0 < total < FEW:
        return UNDER
    return int(round(total, -max(1, len(str(int(total))) - 2)))


def _rough(value: Any) -> float | None:
    return float(f"{value:.2g}") if is_number(value) else None


def _middle(spread: Any) -> float | str | None:
    """The median to two digits, where there are enough measurements for one."""
    if not isinstance(spread, dict) or not spread.get("count"):
        return None
    return _rough(spread.get("median")) if spread["count"] >= FEW else TOO_FEW
