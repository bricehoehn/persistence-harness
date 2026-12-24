"""The contexts of a run for Details: how each ended, its size, and what it saved and was shown.

Everything comes from the archive. What an archive does not record is given as None, never
filled in from today's settings."""

from __future__ import annotations

import json
import re
import sqlite3
from bisect import bisect_right
from collections import defaultdict, deque
from math import inf
from typing import Any

from .. import archive as A
from ..health import is_number
from ..journal import BY_LAST_REPLY, BY_TOOL
from ..model_takeup import MODELS
from ..naming import KEPT, SAVED, UNSAID_LINES
from ..stats import json_fields
from ..text import marked
from ..tools import END_CONTEXT
from ..turnover import ENTRY_CUT
from ..wake import JOURNAL_END, MARK_NOTE
from . import checked_page, checked_position, missing_tables, snapshot

PAGE = 25
_NEEDED = ("contexts", "items")
_OPTIONAL = ("alarms", "calls", "journal", "notes_versions", "state")
LINKS_SHOWN = 20
VOLUNTARY, AUTOMATIC, INTERRUPTED, ENDED_RUN = "voluntary", "automatic", "interrupted", "ended_run"

_ENDINGS = {
    "guard_reset": (INTERRUPTED, "the loop guard ended it"),
    "rejected": (INTERRUPTED, "a request could not be sent"),
    "ended_by_him": (ENDED_RUN, "the model ended its running"),
}
_BY_CALL = "context {no} was ended with " + END_CONTEXT

_ASKED = (
    ("the last reply of context {no} was asked for: ", True),
    ("the room left in context {no} ran short", False),
    ("the context filled up before a reply", False),
)
_BY_SAVE = {BY_TOOL: VOLUNTARY, BY_LAST_REPLY: AUTOMATIC}
_STAGES = (1, 2, 3)
_CUT = re.compile(r"; the first [0-9,]+ of its [0-9,]+ characters, item [0-9]+ has all of it")


REQUESTED = "Handover requested."
_REQUESTED = (REQUESTED, UNSAID_LINES["requested"])
WHOLE, CUT, LATER = "whole", "cut", "later_version"


def page(db: sqlite3.Connection, *, before: int | None = None, limit: int = PAGE) -> dict[str, Any]:
    """The newest `limit` contexts below number `before`, newest first. `before` in the
    answer continues the list. A context begun meanwhile never shifts an older page.
    `unavailable`: tables this archive does not have, whose fields are then None."""
    checked_page(before, limit)
    with snapshot(db):
        missing = missing_tables(db, _NEEDED + _OPTIONAL)
        if not {*_NEEDED}.isdisjoint(missing):
            return {"contexts": [], "before": None, "unavailable": missing}
        rows = db.execute(
            "SELECT no, started_ts, ended_ts, first_item, last_item, notes_version, ending, recap, "
            "asked_item "
            "FROM contexts WHERE ? IS NULL OR no < ? ORDER BY no DESC LIMIT ?",
            (before, before, limit + 1),
        ).fetchall()
        more, rows = len(rows) > limit, rows[:limit]
        alarms = None if "alarms" in missing else _alarms(db)

        unplaced = {"archive_alarms_unplaced": None if alarms is None else alarms[None].count}
        if not rows:
            return {"contexts": [], "before": None, "unavailable": missing, **unplaced}
        span = (rows[-1]["no"], rows[0]["no"])
        records = _records(db, span)
        sizes = {} if "calls" in missing else _sizes(db, span)
        saved = {} if "journal" in missing else _saved(db, span, "state" not in missing)
        notes = None if "notes_versions" in missing else _notes(db, span)
        contexts, models = [], [] if "state" in missing else _models(db)
        for row in rows:
            no = row["no"]
            entry = saved.get(no)
            contexts.append(
                {
                    "no": no,
                    "model": _model(models, no),
                    "started_ts": row["started_ts"],
                    "ended_ts": row["ended_ts"],
                    "first_item": row["first_item"] or _edge(db, no, "MIN"),
                    "last_item": row["last_item"] or _edge(db, no, "MAX"),
                    "ending": _ending(row, records[no], entry),
                    "notices": records[no]["notices"],
                    "tokens": sizes.get(no),
                    "settings": records[no]["settings"],
                    "opening_item": records[no]["opening"],
                    "saved": entry,
                    "not_saved": _not_saved(row["recap"]),
                    "notes_at_start": row["notes_version"],
                    "notes_versions": None if notes is None else notes[no].out(),
                    "alarms_set": None if alarms is None else alarms[no].out(),
                }
            )
    return {
        "contexts": contexts,
        "before": rows[-1]["no"] if more else None,
        "unavailable": missing,
        **unplaced,
    }


def _models(db: sqlite3.Connection) -> list[dict]:
    """Which model was at work from which context on. Empty for a run that always had the same."""
    row = db.execute("SELECT value FROM state WHERE key=?", (MODELS,)).fetchone()
    try:
        found = json.loads(row["value"]) if row else []
        return [one for one in found if type(one["from"]) is int and type(one["name"]) is str]
    except (ValueError, KeyError, TypeError):
        return []


def _model(models: list[dict], no: int) -> str | None:
    """The owner's name for the model of this context, where the run has had more than one."""
    return next((one["name"] for one in reversed(models) if one["from"] <= no), None)


def handover(db: sqlite3.Connection, no: int) -> dict[str, Any] | None:
    """The exact text context `no` saved, and the exact opening the next context was shown.
    `shown`: how that opening gives the saved text, None where it does not prove it."""
    checked_position(no, "Unknown context.")
    with snapshot(db):
        missing = missing_tables(db, _NEEDED + _OPTIONAL)
        if not {*_NEEDED}.isdisjoint(missing):
            return None
        if db.execute("SELECT 1 FROM contexts WHERE no=?", (no,)).fetchone() is None:
            return None
        entry = None
        if "journal" not in missing:
            entry = _saved(db, (no, no), "state" not in missing).get(no)
        if entry:
            row = db.execute(
                "SELECT text, first_item, last_item FROM journal WHERE id=?", (entry["journal"],)
            ).fetchone()
            entry["text"] = row["text"]
        item = _records(db, (no + 1, no + 1))[no + 1]["opening"]
        opening = None
        if item is not None:
            text = db.execute("SELECT text FROM items WHERE id=?", (item,)).fetchone()[0]
            opening = {"item": item, "text": text, "characters": len(text)}
    shown = _shown(no, row, opening["text"]) if entry and opening else None
    return {"no": no, "saved": entry, "next_opening": opening, "shown": shown}


def _shown(no: int, entry: sqlite3.Row, opening: str) -> str | None:
    """Read the block an opening begins with, by the exact form the harness gives it: a heading
    naming the context and its items, the text with every line marked, and the closing line."""
    head, _, rest = opening.partition("\n")
    first, last = entry["first_item"], entry["last_item"]
    span = f"archive items {first}-{last}" if first and last else ""
    if not head.endswith(f"; {MARK_NOTE}]"):
        return None
    if head.startswith("[most recent journal entry: "):
        where, end = f"context {no}" + (f", {span}" if span else ""), JOURNAL_END
        named = f" {where};" in head
    elif head.startswith(f"[{KEPT.label_other}"):
        named, end = True, KEPT.end
    else:
        where, end = f"context {no}" + (f" ({span})" if span else ""), SAVED.end
        named = head.startswith(
            (f"[{SAVED.label_other} of {where}:", f"[{SAVED.label_other} of {where};")
        )
    if not named:
        return None
    if "; its file was edited, and this is how it read at " in head:
        return LATER
    body = f"{marked(entry['text']) if entry['text'].strip() else '(empty)'}\n{end}"
    if _CUT.search(head):
        return CUT
    return WHOLE if rest == body or rest.startswith(body + "\n\n") else None


def _edge(db: sqlite3.Connection, no: int, which: str) -> int | None:
    """An open context's bounds are not in its row yet."""
    return db.execute(f"SELECT {which}(id) FROM items WHERE context_no=?", (no,)).fetchone()[0]


def _records(db: sqlite3.Connection, span: tuple[int, int]) -> dict[int, dict]:
    """The harness's own records of each context: its opening, the size notices, its end."""
    out: dict[int, dict] = defaultdict(
        lambda: {"opening": None, "settings": None, "notices": [], "by_call": None, "asked": None}
    )
    for item, no, ts, kind, text, raw in db.execute(
        "SELECT id, context_no, ts, kind, CASE WHEN kind=? THEN text END, meta FROM items "
        "WHERE context_no BETWEEN ? AND ? AND source=? AND (kind=? AND (text LIKE 'context %' "
        "OR text LIKE 'the last reply of context %' OR text LIKE 'the room left in context %' "
        "OR text LIKE 'the context filled up %') OR kind=? AND "
        "(instr(meta, '\"handover\"') OR instr(meta, '\"opening\"')) OR kind=? AND text IN (?,?)) "
        "ORDER BY id",
        (A.SYSTEM, *span, A.HARNESS, A.SYSTEM, A.WAKE, A.OBSERVATION, *_REQUESTED),
    ):
        found = out[no]
        meta = json_fields(raw)
        if kind == A.WAKE:
            if meta.get("opening") is True:
                settings = meta.get("settings")
                found["opening"] = item
                found["settings"] = settings if isinstance(settings, dict) else None
            elif (
                (stage := meta.get("handover")) == "last" or type(stage) is int and stage in _STAGES
            ):
                tokens = meta.get("tokens")
                found["notices"].append(
                    {
                        "stage": stage,
                        "item": item,
                        "ts": ts,
                        "tokens": tokens if type(tokens) is int and tokens > 0 else None,
                        "estimated": meta.get("estimated") is True,
                    }
                )
        elif kind == A.OBSERVATION or text.startswith(_BY_CALL.format(no=no)):
            found["by_call"] = {"item": item, "why": f"the model called {END_CONTEXT}"}
        else:
            for begins, reason_follows in _ASKED:
                if text.startswith(begins := begins.format(no=no)):
                    why = text.removeprefix(begins) if reason_follows else text
                    found["asked"] = {"item": item, "why": why}
    return out


def _ending(row: sqlite3.Row, records: dict, entry: dict | None) -> dict[str, Any]:
    """How a context ended, with the archive item that shows it. A plain turnover with no
    record of who began it stays unknown."""
    out = {"how": None, "why": None, "item": None, "after_item": None, "recorded": row["ending"]}
    if row["ended_ts"] is None:
        return {**out, "how": "open"}
    if row["ending"] in _ENDINGS:
        out["how"], out["why"] = _ENDINGS[row["ending"]]
        return out
    for how, record in ((VOLUNTARY, records["by_call"]), (AUTOMATIC, records["asked"])):
        if record:
            return {**out, "how": how, **record}
    if entry and entry["how"]:
        return {**out, "how": _BY_SAVE[entry["how"]], "item": entry["item"]}
    if row["asked_item"] is not None:
        why = "the harness asked for its last reply"

        return {**out, "how": AUTOMATIC, "why": why, "after_item": row["asked_item"]}
    return out


def _sizes(db: sqlite3.Connection, span: tuple[int, int]) -> dict[int, dict]:
    """Request and reply tokens together, as the model server counted them. A count the server
    did not give is stored as 0, so those replies are `replies` but not `measured`."""
    return {
        no: {"first": first, "peak": peak, "replies": replies, "measured": measured}
        for no, peak, replies, measured, first in db.execute(
            "SELECT g.no, g.peak, g.replies, g.measured, c.input_tokens FROM ("
            "SELECT context_no AS no, COUNT(*) AS replies, SUM(counted) AS measured, "
            "MAX(CASE WHEN counted THEN input_tokens + output_tokens END) AS peak, "
            "MIN(CASE WHEN counted THEN id END) AS first FROM "
            "(SELECT *, typeof(input_tokens)='integer' AND typeof(output_tokens)='integer' "
            "AND input_tokens > 0 AND output_tokens > 0 AS counted FROM calls "
            "WHERE status='settled' AND context_no BETWEEN ? AND ?) "
            "GROUP BY context_no) g LEFT JOIN calls c ON c.id=g.first",
            span,
        )
    }


def _saved(db: sqlite3.Connection, span: tuple[int, int], marks: bool) -> dict[int, dict]:
    """The text each context saved at its end, without the text itself. Later edits are apart.
    `marks`: whether the archive has the table that marks a cut one."""
    edited = dict(
        db.execute(
            "SELECT edit_of, COUNT(*) FROM journal WHERE edit_of IN (SELECT id FROM journal "
            "WHERE edit_of IS NULL AND context_no BETWEEN ? AND ?) GROUP BY edit_of",
            span,
        )
    )
    mark = "(SELECT value FROM state WHERE key=? || j.context_no)" if marks else "?"
    out = {}
    for entry, no, item, ts, chars, raw, cut in db.execute(
        f"SELECT j.id, j.context_no, j.item_id, j.ts, length(j.text), i.meta, {mark} "
        "FROM journal j LEFT JOIN items i ON i.id=j.item_id "
        "WHERE j.edit_of IS NULL AND j.context_no BETWEEN ? AND ? ORDER BY j.id",
        (ENTRY_CUT, *span),
    ):
        out[no] = {
            "journal": entry,
            "item": item,
            "ts": ts,
            "characters": chars,
            "how": how
            if (how := json_fields(raw).get("how")) in (BY_TOOL, BY_LAST_REPLY)
            else None,

            "cut_off": {None: False, "true": True}.get(cut) if marks else None,
            "edits": edited.get(entry, 0),
        }
    return out


def _not_saved(recap: str | None) -> str | None:
    if not recap or recap == "written":
        return None
    return recap.removeprefix("none").removeprefix(": ") or None


class _Links:
    """How many there are, and only the newest few of them."""

    def __init__(self):
        self.count, self.newest = 0, deque(maxlen=LINKS_SHOWN)

    def add(self, linked: int) -> None:
        self.count += 1
        self.newest.append(linked)

    def out(self) -> dict[str, Any]:
        return {"count": self.count, "newest": list(self.newest)}


def _notes(db: sqlite3.Connection, span: tuple[int, int]) -> dict[int, _Links]:
    found = defaultdict(_Links)
    for no, version in db.execute(
        "SELECT context_no, id FROM notes_versions WHERE context_no BETWEEN ? AND ? ORDER BY id",
        span,
    ):
        found[no].add(version)
    return found


def _alarms(db: sqlite3.Connection) -> dict[int | None, _Links]:
    """The alarms of the whole archive by context, those with no certain one under None. An alarm
    holds only a time, so it goes to the one context whose recorded start and end hold it. After a
    step of the clock a time can fit none or several."""
    moves = []
    for no, start, end in db.execute("SELECT no, started_ts, ended_ts FROM contexts"):
        if is_number(start) and (end is None or is_number(end) and start < end):
            moves += [(start, True, no), (inf if end is None else end, False, no)]

    times, alone, open_now = [-inf], [None], set()
    for ts, begins, no in sorted(moves):
        (open_now.add if begins else open_now.discard)(no)
        times.append(ts)
        alone.append(next(iter(open_now)) if len(open_now) == 1 else None)
    found = defaultdict(_Links)
    for alarm, ts in db.execute("SELECT id, set_ts FROM alarms ORDER BY id"):
        found[alone[bisect_right(times, ts) - 1] if is_number(ts) else None].add(alarm)
    return found
