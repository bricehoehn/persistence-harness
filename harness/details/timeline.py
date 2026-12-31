"""What happened in a run, in order, and what is new since a place in its archive.

An event is one archive item, named by its number, so a page never moves when more is written.
Reading one changes nothing: no message is marked read and no place is remembered here. The
texts of messages, notes and saved texts are left to their items. Alerts are kept outside the
archive and have a reader of their own."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from typing import Any

from .. import archive as A
from .. import stop_records as SR
from ..actions import ENDED_RECORD
from ..loop import OLD_STOP_RECORDS, STARTED_AGAIN, STOPPED_BY_HAND, is_at_once_record
from ..naming import canonical
from ..stats import json_fields, message_state
from ..tools import END_CONTEXT
from ..wake import OUTSIDE_NOTE_CHANGES
from . import checked_page, missing_tables, snapshot

PAGE = 50
SCAN = 5_000
TEXT_SHOWN = 300
TYPES = (
    "message",
    "message_state",
    "context",
    "saved_text",
    "notes",
    "stop",
    "reply_cut",
    "guard",
    "error",
    "record",
)
_GUARD = re.compile(
    "the harness ended the thinking of a reply|the harness stopped a reply|"
    "the same call returned the same result"
)
_REPLY_CUT = re.compile(
    "a reply was cut off after |a reply was interrupted |a reply reached the room left|"
    "the last reply of context [0-9]+ reached the room left "
)
_ASKED = re.compile(
    "the last reply of context [0-9]+ was asked for: |the room left in context |"
    "the context filled up "
)
_ENDED_RUN = (ENDED_RECORD, "the running was ended here: end was called")
_ENDED = re.compile(r"context [0-9]+ (?:was ended|ended with|could not be run)")
_STARTED = "harness started"
_EVENTS = (
    f"(kind IN ('{A.SYSTEM}', '{A.MAIL_IN}', '{A.MAIL_OUT}', '{A.JOURNAL}', '{A.NOTE_EDIT}', "
    f"'{A.PEER_IN}', '{A.PEER_OUT}') "
    f"OR kind='{A.WAKE}' AND instr(meta, '\"opening\"') "
    f"OR kind='{A.OBSERVATION}' AND instr(meta, '\"is_error\": true'))"
)


def page(
    db: sqlite3.Connection, *, after: int = 0, before: int | None = None, limit: int = PAGE
) -> dict[str, Any]:
    """The newest events below item `before` and above item `after`, newest first. `before` in
    the answer continues. A page can hold few events, or none, and still continue: it looks
    through a bounded number of items."""
    checked_page(before, limit)
    _checked_place(after)
    with snapshot(db):
        if missing := missing_tables(db, ["items"]):
            return {"events": [], "before": None, "unavailable": missing}
        top = _last(db) + 1
        top = min(before, top) if before is not None else top

        further = db.execute(
            "SELECT id FROM items WHERE id > ? AND id < ? ORDER BY id DESC LIMIT 1 OFFSET ?",
            (after, top, SCAN),
        ).fetchone()
        floor = further["id"] if further else after
        events = []
        for event in _events(db, floor, top, newest_first=True):
            events.append(event)
            if len(events) == limit:
                floor = event["item"] - 1
                break

    return {"events": events, "before": floor + 1 if floor > after else None, "unavailable": []}


def since(db: sqlite3.Connection, item: int) -> dict[str, Any]:
    """What is new after archive item `item`, the last one the owner saw (0: everything), with
    each kind of event counted and its first and last item given. `through` is the place to
    give next time. `place` says whether the archive still knows `item`: one past its end
    belongs to another archive, and then nothing is counted."""
    _checked_place(item)
    with snapshot(db):
        if missing := missing_tables(db, ["items"]):
            return {"place": "unknown", "since": item, "unavailable": missing}
        last = _last(db)
        if item > last:
            place = "past_the_end"
        elif item and _time(db, item) is None:
            place = "missing"
        else:
            place = "found"
        out = {
            "place": place,
            "since": item,
            "since_ts": _time(db, item),
            "through": last,
            "through_ts": _time(db, last),
            "items": 0,
            "events": {},
            "from_outside": 0,
            "unavailable": [],
        }
        if place != "past_the_end":
            out["items"] = db.execute(
                "SELECT COUNT(*) FROM items WHERE id > ? AND id <= ?", (item, last)
            ).fetchone()[0]
            for event in _events(db, item, last + 1):
                kind = out["events"].setdefault(
                    event["type"], {"count": 0, "first": event["item"], "last": None}
                )
                kind["count"] += 1
                kind["last"] = event["item"]
                out["from_outside"] += event["from_outside"]
    return out


def _checked_place(item: int) -> None:
    if type(item) is not int or not 0 <= item < 2**63 - 1:
        raise ValueError("Unknown position.")


def _last(db: sqlite3.Connection) -> int:
    return db.execute("SELECT COALESCE(MAX(id), 0) FROM items").fetchone()[0]


def _time(db: sqlite3.Connection, item: int) -> float | None:
    row = db.execute("SELECT ts FROM items WHERE id=?", (item,)).fetchone()
    return row[0] if row else None


def _events(
    db: sqlite3.Connection, floor: int, top: int, *, newest_first: bool = False
) -> Iterator[dict[str, Any]]:
    """The events above item `floor` and below item `top`."""
    order = "DESC" if newest_first else "ASC"
    for row in db.execute(
        f"SELECT id, ts, context_no, kind, source, meta, CASE WHEN kind='{A.SYSTEM}' THEN text END "
        f"AS text FROM items WHERE id > ? AND id < ? AND {_EVENTS} ORDER BY id {order}",
        (floor, top),
    ):
        if event := _event(row):
            yield {
                "item": row["id"],
                "ts": row["ts"],
                "context": row["context_no"],
                "from_outside": False,
                **event,
            }


def _event(row: sqlite3.Row) -> dict[str, Any] | None:
    """What an item is, told only from who wrote it and the harness's own marks and words.
    `from_outside`: someone other than the model or the harness brought it about."""
    kind, source, meta = row["kind"], row["source"], json_fields(row["meta"])
    if kind == A.SYSTEM:
        return _record(row["text"], meta) if source == A.HARNESS else None
    if kind == A.WAKE:
        opened = source == A.HARNESS and meta.get("opening") is True
        return {"type": "context", "what": "began"} if opened else None
    if kind == A.OBSERVATION:
        tool = canonical(tool) if type(tool := meta.get("tool")) is str else None
        return {"type": "error", "tool": tool} if meta.get("is_error") is True else None
    if kind == A.JOURNAL:
        return {"type": "saved_text"}
    if kind == A.NOTE_EDIT:
        via = str(meta.get("via"))
        outside = via in OUTSIDE_NOTE_CHANGES or via.startswith("owner-restore:")
        return {"type": "notes", "via": via, "from_outside": outside}
    if kind in (A.PEER_IN, A.PEER_OUT):
        came = kind == A.PEER_IN
        what = "from_other_model" if came else "to_other_model"
        return {"type": "message", "what": what, "from_outside": came}
    to_model = kind == A.MAIL_IN
    return {
        "type": "message",
        "what": "to_model" if to_model else "from_model",
        "from_outside": to_model and source == A.OWNER,
    }


def _record(text: str, meta: dict) -> dict[str, Any]:
    """An event told from a record of the harness, with the record's own words."""
    if stop := _stop(text, meta):
        return stop
    if state := message_state(text):
        return {"type": "message_state", "what": state[0], "about": state[1]}
    said = {"text": text[:TEXT_SHOWN]}
    if ended := _ENDED.match(text):
        by_model = text.startswith(f"{ended[0]} with {END_CONTEXT}")
        return {"type": "context", "what": "ended_by_model" if by_model else "ended", **said}
    for kind, begins in (("guard", _GUARD), ("reply_cut", _REPLY_CUT), ("context", _ASKED)):
        if begins.match(text):
            return {"type": kind, **({"what": "asked"} if kind == "context" else {}), **said}
    return {"type": "record", **said}


def _stop(text: str, meta: dict) -> dict[str, Any] | None:
    """The owner's own acts are a stop by hand and the use of the PC. A stop at once is by hand.
    The end of the running is the model's own act."""
    if text in (STOPPED_BY_HAND, OLD_STOP_RECORDS[0]) or is_at_once_record(text):
        at_once = is_at_once_record(text)
        what, cause, outside = "at_once" if at_once else SR.BEGAN, "by_hand", True
    elif found := SR.kind_of(text, meta):
        cause, what = (str(part) for part in found)
        outside = cause == SR.PC
    elif text in _ENDED_RUN:
        what, cause, outside = "ended_by_model", "by_model", False
    elif text in (_STARTED, STARTED_AGAIN) or text.startswith(STARTED_AGAIN):
        what, cause, outside = "started", None, text.startswith(STARTED_AGAIN)
    else:
        return None
    reason = SR.reason_of(text, meta)[:TEXT_SHOWN]
    return {"type": "stop", "what": what, "cause": cause, "text": reason, "from_outside": outside}
