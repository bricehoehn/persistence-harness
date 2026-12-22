"""How the harness ran, what went wrong, and what was answering, for Details.

Made when the owner asks for it, from the archive alone. Only the fields named here are given, and
only values of the expected form: no text of a message, call, result or stop, no address, and of a
path its last part. A value recorded and not given is named in `withheld`; what an archive does
not record is None or named in `unavailable`, never zero. The name of a model, engine or file is
free text: one that does not look like a name is replaced by a short checksum. A plain-word secret
in that place cannot be told from a name.

The archive proves how a run ended only so far. A process ended by force and one that ended at once
by itself can leave the same record, and the machine's shutdown and the state of its internet are
not in it. `stopfacts` looks at those now: a caller that did so can pass its facts in."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import fields
from typing import Any

from .. import archive as A
from .. import config as C
from .. import stop_records as SR
from .. import stopfacts as F
from ..config import EARLIER_DEFAULTS, Settings
from ..context_limits import REFERENCE, limits
from ..health import LARGEST, LATEST_TS, is_number, refusal_kind
from ..life_folder import BEGUN_WITH, SETTINGS_LOCK
from ..loop import OWED_RECORD_KEY
from ..machine_start import Qemu
from ..naming import AT_ONCE, STOPPED_AT_ONCE, canonical
from ..startguard import RECORD_KEY, _checked_build
from ..stats import OUTCOMES, _cut_reason, _outcome, json_fields
from ..tool_policy import _FIXED, TOOLS
from . import checked_page, snapshot
from .health import MIB_IN_GB
from .timeline import _stop

PAGE = 25
GROUPS_SHOWN = 50
_NEEDS = {
    "items": {"id", "ts", "context_no", "kind", "source", "text", "meta"},
    "state": {"key", "value"},
    "tool_runs": {"name", "status", "result", "started_ts"},
    "guard_log": {"kind", "counted"},
    "contexts": {"ending"},
    "calls": {"id", "ts", "context_no", "status", "stamp_id"},
    "stamps": {"id", "json"},
}

_PARTS = (SR.PC, SR.OUTAGE, SR.MACHINE, SR.FILES)
_GUARDS = ("circling", "same_call", "backstop")

_EITHER_WROTE = (STOPPED_AT_ONCE, AT_ONCE[None])
_WITHHELD = object()
_Records = tuple[list[dict[str, Any]], Counter]
_RECORDS = (
    f"SELECT id, ts, text, meta FROM items WHERE kind='{A.SYSTEM}' AND source='{A.HARNESS}' "
    "AND typeof(text)='text'"
)


def report(db: sqlite3.Connection, facts: F.Facts | None = None) -> dict[str, Any]:
    """Everything at one moment, with the first page of `runs` and of `setups`."""
    with snapshot(db):
        lacking = _lacking(db)
        return {
            "now": _now(db, lacking, facts),
            "runs": _runs(db, lacking, None, PAGE),
            "problems": _problems(db, lacking),
            "build": _build(db, lacking),
            "began_with": _began_with(db, lacking),
            "setups": _setups(db, lacking, None, PAGE),
            "unavailable": lacking,
        }


def runs(db: sqlite3.Connection, *, before: int | None = None, limit: int = PAGE) -> dict[str, Any]:
    """The stretches between two starts of the harness, newest first. `before` in the answer
    continues the list."""
    checked_page(before, limit)
    with snapshot(db):
        return _runs(db, _lacking(db), before, limit)


def setups(
    db: sqlite3.Connection, *, before: int | None = None, limit: int = PAGE
) -> dict[str, Any]:
    """Each time another model, engine or setting answered than for the reply before, newest
    first. `before` in the answer continues the list."""
    checked_page(before, limit)
    with snapshot(db):
        return _setups(db, _lacking(db), before, limit)


def _lacking(db: sqlite3.Connection) -> list[str]:
    """The tables, and the columns of tables, that an older or damaged archive does not have."""
    out = []
    for table, wanted in _NEEDS.items():
        have = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        out += [f"{table}.{column}" for column in sorted(wanted - have)] if have else [table]
    return out


def _has(lacking: list[str], *tables: str) -> bool:
    return not any(name.partition(".")[0] in tables for name in lacking)


def _time(value: Any) -> float | None:
    return value if is_number(value) and value < LATEST_TS else None


def _whole(value: Any) -> int | None:
    return value if type(value) is int else None


def _state(db: sqlite3.Connection, lacking: list[str], key: str) -> Any:
    """A value of the state table, or None for none, a damaged one and a recorded null."""
    if not _has(lacking, "state"):
        return None
    row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    try:
        return json.loads(row[0]) if row else None
    except (ValueError, TypeError, RecursionError):
        return None


def _state_time(db: sqlite3.Connection, lacking: list[str], key: str) -> float | None:
    value = _state(db, lacking, key)
    return _time(value.get("ts")) if isinstance(value, dict) else None





def _now(db: sqlite3.Connection, lacking: list[str], facts: F.Facts | None) -> dict[str, Any]:
    """What the archive last recorded. A run marked as running can have ended since."""
    alive = _state(db, lacking, "alive")
    machine = _state(db, lacking, "machine_at_start")
    created = machine.get("created") if isinstance(machine, dict) else None
    known = type(created) is int and 0 < created < 1 << 64
    return {
        "marked_running": alive if type(alive) is bool else None,
        "last_beat_ts": _time(_state(db, lacking, "heartbeat")),
        "stopped_itself_ts": _state_time(db, lacking, "self_stop"),
        "ended_by_model_ts": _state_time(db, lacking, "ended_by_him"),

        "machine_started_ts": _time(Qemu(0, created).started_at) if known else None,
        "machine_seen_ts": _time(machine.get("seen")) if known else None,
        "stop_facts": None if facts is None else _facts(facts),
    }


def _facts(facts: F.Facts) -> dict[str, str]:
    """The three facts as `stopfacts` gave them, without their details."""
    given = facts.as_dict()
    legal = {"thinking": F.THINKING, "machine": F.MACHINE, "internet": F.INTERNET}
    return {
        name: given[name]["value"] if given[name]["value"] in words else "unknown"
        for name, words in legal.items()
    }


def _place(row: sqlite3.Row) -> dict[str, Any]:
    return {"item": row["id"], "ts": _time(row["ts"])}


def _start(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """How a run began: started, restarted (after one that did not finish its stop) or again (by the
    owner, after the model had ended its running). None for any other record."""
    event = _stop(row["text"], json_fields(row["meta"])) if row else None
    if event and event["what"] == "started":
        return {"how": "again" if event["from_outside"] else "started", **_place(row)}
    if event and (event["cause"], event["what"]) == (SR.CRASH, SR.RESTARTED):
        return {"how": SR.RESTARTED, **_place(row)}
    return None


def _end(row: sqlite3.Row, event: dict[str, Any]) -> dict[str, Any] | None:
    """The end of a run that a record tells of."""
    what, cause = event["what"], event["cause"]
    if what == "ended_by_model":
        kind = what
    elif cause in ("by_hand", SR.SELF) and what in (SR.BEGAN, "at_once"):
        kind = "at_once" if what == "at_once" else cause
    else:
        return None
    unclear = kind == "at_once" and row["text"] in _EITHER_WROTE
    return {"kind": kind, "recorded_by": None if unclear else "harness", **_place(row)}


def _read(rows: Iterable[sqlite3.Row]) -> _Records:
    """The ends in these records, in their order, and how often each part of the run stopped."""
    ends, stopped = [], Counter()
    for row in rows:
        if event := _stop(row["text"], json_fields(row["meta"])):
            if end := _end(row, event):
                ends.append(end)
            elif event["cause"] in _PARTS and event["what"] == SR.BEGAN:
                stopped[event["cause"]] += 1
    return ends, stopped



_LOADING = {"how": SR.RESTARTED, "item": None, "ts": None}


def _crashed_at(db: sqlite3.Connection, lacking: list[str]) -> int | None:
    """The last item of a run that crashed, while the record of it is still owed. The start since
    then has written nothing of the model's."""
    owed = _state(db, lacking, OWED_RECORD_KEY)
    known = _time(owed.get("from")) if isinstance(owed, dict) else None
    if known is None:
        return None
    row = db.execute(
        f"SELECT id FROM items WHERE ts <= ? OR source='{A.SELF}' ORDER BY id DESC LIMIT 1",
        (known,),
    ).fetchone()
    return row["id"] if row else 0


def _end_while_loading(db: sqlite3.Connection, start: dict[str, Any]) -> dict[str, Any] | None:
    """The end of a run stopped before its model was ready. The next start then wrote the owed
    record of the crash and its own directly after it, so the end stands before both."""
    if start["how"] != SR.RESTARTED:
        return None
    following = _start(db.execute(f"{_RECORDS} AND id=?", (start["item"] + 1,)).fetchone())
    if following is None or following["how"] != "started":
        return None
    for row in db.execute(f"{_RECORDS} AND id < ? ORDER BY id DESC", (start["item"],)):
        if _start(row):
            return None
        event = _stop(row["text"], json_fields(row["meta"]))
        if event and (end := _end(row, event)):
            return end
    return None


def _runs(
    db: sqlite3.Connection, lacking: list[str], before: int | None, limit: int
) -> dict[str, Any]:
    out: dict[str, Any] = {"runs": None, "before": None}
    if not _has(lacking, "items"):
        return out
    out["runs"] = found = []

    after, top = None, math.inf
    if before is not None:
        after = _start(db.execute(f"{_RECORDS} AND id=?", (before,)).fetchone())
        if after is None:
            raise ValueError("Unknown position.")
        late = _end_while_loading(db, after)
        top = late["item"] if late else before
    elif (crashed := _crashed_at(db, lacking)) is not None:

        since = db.execute(f"{_RECORDS} AND id > ? ORDER BY id DESC", (crashed,))
        found.append(_run(db, lacking, _LOADING, _read(since), (None, top)))
        after, top, limit = _LOADING, crashed + 1, limit + 1

    rows = []
    for row in db.execute(f"{_RECORDS} AND id < ? ORDER BY id DESC", (top,)):
        if row["id"] >= top:
            continue
        if not (start := _start(row)):
            rows.append(row)
            continue
        records, below = _read(rows), row["id"]
        if late := _end_while_loading(db, start):
            records, below, start = ([late], records[1]), late["item"], {**start, "ts": None}
        found.append(_run(db, lacking, start, records, (after, top)))
        rows, after, top = [], start, below
        if len(found) == limit:
            out["before"] = row["id"]
            return out

    first = db.execute("SELECT id, ts FROM items ORDER BY id LIMIT 1").fetchone()
    if first and first["id"] < top:
        here = {"how": "no_record", "item": None, "ts": _time(first["ts"])}
        found.append(_run(db, lacking, here, _read(rows), (after, top)))
    return out


def _run(
    db: sqlite3.Connection,
    lacking: list[str],
    start: dict[str, Any],
    records: _Records,
    until: tuple[dict[str, Any] | None, float],
) -> dict[str, Any]:
    """One run. `records`: its ends, newest first, and how often each part of it stopped.
    `until`: the start that followed, and the item its own are below.

    `end.kind`: by_hand, at_once, self, ended_by_model, unclean (the next start found the run still
    marked as running), running (marked so, none followed) or no_record. `end.recorded_by`: harness
    where only the harness writes that record, so it was still working then; None where the record
    does not say. `end.marked_stopped`: whether the run's own mark says its stop was
    finished; None where nothing says it, or a stop was recorded and the next start still found
    the run marked as running."""
    (ends, stopped), (after, top) = records, until

    by_model = [end for end in ends if end["kind"] == "ended_by_model"]
    end = {"kind": None, "recorded_by": None, "item": None, "ts": None}
    end = (by_model or ends[-1:] or [end])[0]
    if after is None:
        alive = _state(db, lacking, "alive")
        marked = not alive if type(alive) is bool else None
        ended = isinstance(_state(db, lacking, "ended_by_him"), dict)
        otherwise = "running" if alive is True else "no_record"
    else:
        marked = {"started": True, SR.RESTARTED: None if ends else False}.get(after["how"])
        ended = after["how"] == "again"
        otherwise = "unclean" if after["how"] == SR.RESTARTED else "no_record"
    if ended and not by_model:
        ts = None if after else _state_time(db, lacking, "ended_by_him")
        end = {"kind": "ended_by_model", "recorded_by": None, "item": None, "ts": ts}
    last = db.execute(
        "SELECT id, ts FROM items WHERE id < ? ORDER BY id DESC LIMIT 1", (top,)
    ).fetchone()
    return {
        "start": start,
        "end": {**end, "kind": end["kind"] or otherwise, "marked_stopped": marked},
        "last_item": last and last["id"],
        "last_ts": last and _time(last["ts"]),
        "interruptions": {part: stopped[part] for part in _PARTS},
    }





def _problems(db: sqlite3.Connection, lacking: list[str]) -> dict[str, Any]:
    """Counts over the whole archive. `calls_not_done`: the model's calls that were not carried out
    or failed, by tool and kind, the most first."""
    out = dict.fromkeys(
        ("calls", "calls_not_done", "groups", "replies_cut", "guard")
        + ("requests_unfinished", "contexts_rejected")
    )
    if _has(lacking, "tool_runs"):
        out["calls"] = db.execute("SELECT COUNT(*) FROM tool_runs").fetchone()[0]
        groups = _not_done(db)
        out["groups"] = len(groups)
        out["calls_not_done"] = sorted(groups, key=lambda g: -g["count"])[:GROUPS_SHOWN]
    if _has(lacking, "items"):
        rows = db.execute(
            f"SELECT id, source, text FROM items WHERE kind='{A.SYSTEM}' "
            "AND typeof(text)='text' "
            "AND (text LIKE 'a reply %' OR text LIKE 'the last reply of context %')"
        )
        cuts = Counter(reason for row in rows if (reason := _cut_reason(db, row)))
        out["replies_cut"] = dict(cuts)
    if _has(lacking, "guard_log"):
        guard = Counter()
        for kind, count in db.execute("SELECT kind, COUNT(*) FROM guard_log GROUP BY kind"):
            guard[kind if kind in _GUARDS else "other"] += count
        out["guard"] = dict(guard)
    if _has(lacking, "calls"):

        unfinished = "SELECT COUNT(*) FROM calls WHERE status='reserved'"
        out["requests_unfinished"] = db.execute(unfinished).fetchone()[0]
    if _has(lacking, "contexts"):
        rejected = "SELECT COUNT(*) FROM contexts WHERE ending='rejected'"
        out["contexts_rejected"] = db.execute(rejected).fetchone()[0]
    return out


def _not_done(db: sqlite3.Connection) -> list[dict[str, Any]]:
    groups: dict[tuple, dict[str, Any]] = {}
    for name, status, raw, ts in db.execute(
        "SELECT name, status, result, started_ts FROM tool_runs WHERE status != 'done' "
        "OR instr(result, '\"is_error\"') OR instr(result, '\"refused\"') "
        "OR instr(result, '[not run') OR typeof(result) != 'text' "
        "OR substr(result, 1, 1) != '{' OR NOT json_valid(result) ORDER BY rowid"
    ):
        result = json_fields(raw)
        outcome = _outcome(name, status, raw)
        if outcome == "done":
            continue
        tool = canonical(name)

        tool = tool if tool in TOOLS + _FIXED else "other"
        said = refusal_kind(name, result) if status == "done" else None
        if said:
            said = re.sub('(?s)".*"', "an argument", said.removeprefix(f"{name}: "))
        key = tool, outcome if outcome in OUTCOMES else "other", said
        group = groups.setdefault(
            key, {**dict(zip(("tool", "outcome", "kind"), key, strict=True)), "count": 0}
        )
        group["count"] += 1
        group.setdefault("first_ts", _time(ts))
        group["last_ts"] = _time(ts)
    return list(groups.values())





def _number(value: Any) -> Any:
    usable = type(value) in (int, float) and abs(value) < LARGEST
    return value if usable else _WITHHELD


def _switch(value: Any) -> Any:
    return value if type(value) is bool else _WITHHELD



_WORDS = {"user", "off", "low", "medium", "high", "xhigh", "UTC", "local", "message", "words"}
_WORDS |= {"counts", "last_sent"}
_WORDS.update(
    *(C.WORLDS, C.CARRY, C.LINE_ROLES, C.MAIL_DELIVERIES, C.POST_SETUPS, C.DOORS, C.HANDOVERS),
)


def _word(value: Any) -> Any:
    return value if type(value) is str and value in _WORDS else _WITHHELD



SECRET = re.compile(
    r"(?i)\b(?:(?:sk|pk|rk|gh[oprsu]|github_pat|glpat|xox[a-z])[-_]|hf_|bearer\b)"
    r"|(?=[a-z]*[0-9])[a-z0-9]{20,}"
)
_NO_NAME = re.compile(
    r"--|(?:[0-9]{1,3}\.){3}[0-9]"

    r"|\.(?!(?:gguf|ggml|safetensors|bin|cpp|pt)$)[A-Za-z]{2,}$",
    re.IGNORECASE,
)


def _name(value: Any) -> Any:
    """A name, or the last part of a path."""
    if type(value) is not str or "//" in value:
        return _WITHHELD
    parts = re.split(r"[\\/]", value)
    if re.match(r"(?:[A-Za-z]:|~|\.{1,2})?[\\/]", value):

        parts = parts[-1:] if " -" not in value else [""]
    good = all(
        re.fullmatch(r"\w[\w.+()-]{0,119}", part)
        and not _NO_NAME.search(part)
        and not SECRET.search(part)
        for part in parts
    )
    return parts[-1] if good else _WITHHELD


def _engine(value: Any) -> Any:
    """The two the harness writes: this one, and llama.cpp with its build."""
    if value == "External Chat Completions":
        return value
    program, _, build = value.partition(" ") if type(value) is str else ("", "", "")
    known = program == "llama.cpp" and _name(build) == build
    return value if known else _name(value)


def _quantization(value: Any) -> Any:
    """A name, or one with the words llama.cpp adds to it, such as "Q4_K - Medium"."""
    if type(value) is not str:
        return _WITHHELD
    size = r"( - (Extra )?(Small|Medium|Large)| - [0-9.]{1,7} bpw( ternary)?)?"
    added = rf"^all |{size}( \(guessed\))?$"
    base = re.sub(added, "", value)
    return value if _name(base) == base else _WITHHELD


def _checksum(value: str) -> str:
    """In the place of a name that is not given, so that another one still shows as a change."""
    return f"checksum {hashlib.sha256(value.encode('utf-8', 'replace')).hexdigest()[:8]}"


def _digest(value: Any) -> Any:
    """Enough of a checksum to compare two."""
    usable = type(value) is str and re.fullmatch("[0-9a-f]{64}", value)
    return value[:12] if usable else _WITHHELD


def _setting(value: Any) -> Any:
    return next(
        (v for f in (_number, _switch, _word) if (v := f(value)) is not _WITHHELD), _WITHHELD
    )



_STAMP: dict[str, tuple[str, Callable[[Any], Any]]] = {
    "model": ("model", _name),
    "model_file": ("model_file", _name),
    "quantization": ("quant", _quantization),
    "engine": ("engine", _engine),
    "context_tokens": ("context_tokens", _number),
    "chat_template": ("chat_template_sha256", _digest),
    "add_on_file": ("lora.file", _name),
    "add_on": ("lora.sha256", _digest),
    "add_on_scale": ("lora.scale", _number),
    **{
        name: (f"settings.{name}", _number)
        for name in ("temperature", "top_p", "top_k", "min_p", "presence_penalty")
        + ("repeat_penalty", "seed", "configured_context", "max_output_tokens")
    },
    **{
        name: (f"settings.{name}", _switch)
        for name in ("keep_thinking", "images", "thought_repeats_left_out")
    },
    **{
        name: (f"settings.{name}", _word)
        for name in ("thinking_level", "line_role", "mail_delivery")
    },
}
_SETTINGS = {field.name for field in fields(Settings)}


def _setups(
    db: sqlite3.Connection, lacking: list[str], before: int | None, limit: int
) -> dict[str, Any]:
    if not _has(lacking, "calls", "stamps"):
        return {"setups": None, "before": None}
    rows = db.execute(
        "WITH answered AS (SELECT id, ts, context_no, stamp_id, LAG(stamp_id) OVER w AS earlier, "
        "ROW_NUMBER() OVER w AS n, COUNT(*) OVER () AS total FROM calls WHERE status='settled' "
        "WINDOW w AS (ORDER BY id)), "
        "changes AS (SELECT *, LEAD(n, 1, total + 1) OVER (ORDER BY id) - n AS replies "
        "FROM answered WHERE n=1 OR stamp_id IS NOT earlier) "
        "SELECT * FROM changes WHERE ? IS NULL OR id < ? ORDER BY id DESC LIMIT ?",
        (before, before, limit + 1),
    ).fetchall()
    more, rows = len(rows) > limit, rows[:limit]
    out = []
    for row in rows:
        setup, earlier = (_stamp(db, row[key]) for key in ("stamp_id", "earlier"))
        changed = None
        if setup and earlier:
            names = [n for n in _STAMP if setup["values"].get(n) != earlier["values"].get(n)]
            changed = {n: [side["values"].get(n) for side in (earlier, setup)] for n in names}
        out.append(
            {
                "call": row["id"],
                "ts": _time(row["ts"]),
                "context": _whole(row["context_no"]),
                "replies": row["replies"],
                "setup": setup,

                "changed": changed,
            }
        )
    return {"setups": out, "before": rows[-1]["id"] if more else None}


def _stamp(db: sqlite3.Connection, number: Any) -> dict[str, Any] | None:
    row = db.execute("SELECT json FROM stamps WHERE id=?", (number,)).fetchone()
    stamp = json_fields(row["json"]) if row else {}
    if not stamp:
        return None
    values, withheld = {}, []
    for name, (path, form) in _STAMP.items():
        outer, _, inner = path.rpartition(".")
        place = stamp.get(outer) if outer else stamp
        value = place.get(inner) if isinstance(place, dict) else None
        if value is None:
            continue
        given = form(value)
        if given is _WITHHELD:
            withheld.append(name)
            if type(value) is not str or form not in (_name, _engine, _quantization):
                continue
            given = _checksum(value)
        values[name] = given
    return {"values": values, "withheld": withheld}


def _build(db: sqlite3.Connection, lacking: list[str]) -> dict[str, Any] | None:
    """The build of the last start. The archive keeps no earlier one."""
    record = _state(db, lacking, RECORD_KEY)
    if not isinstance(record, dict):
        return None
    build = _checked_build(record.get("commit"), record.get("time"))
    return {
        "commit": build and build.commit,
        "commit_ts": build and build.time,
        "started_ts": _time(record.get("at")),

        "unmarked_since": _time(record.get("unmarked_at")),
    }


def _began_with(db: sqlite3.Connection, lacking: list[str]) -> dict[str, Any] | None:
    """The settings kept from the first start, as recorded. Settings outside this record, and any
    named in the run's own file later, are not in the archive."""
    record = _state(db, lacking, BEGUN_WITH)
    if not isinstance(record, dict):
        return None
    withheld: list[str] = []

    def given(values: Any, known: Any) -> dict[str, Any]:
        out = {}
        for name in sorted(known & values.keys()) if isinstance(values, dict) else ():
            value = values[name]
            form = _digest if name.endswith("sha256") else _setting
            value = None if value is None else form(value)
            if value is _WITHHELD:
                withheld.append(name)
            else:
                out[name] = value
        return out

    lock = record.get(SETTINGS_LOCK)
    locked = given(lock, _SETTINGS | {"machine_cpus", "machine_memory_mb"})
    memory = locked.pop("machine_memory_mb", None)
    if is_number(memory):
        locked["machine_memory_gb"] = round(memory * MIB_IN_GB, 2)
    return {
        "settings": given(record, EARLIER_DEFAULTS.keys()),
        "context_plan": given(record.get("context_plan"), limits(REFERENCE).keys()),
        "locked": locked if isinstance(lock, dict) else None,
        "withheld": sorted(set(withheld)),
    }
