"""The statistics of a run, and of all runs beside each other, for the owner's page.

Everything comes from what the harness records anyway. An archive can hold millions of items, so it
is counted once: each record is added to sums for its quarter of an hour, and from then on only what
is new is read. The sums lie in a small file of the program's own, outside the run, and can always
be made again from the archive. In a viewer without a storage of its own they are kept in memory.

An archive is only read, in short looks with time between them, and no file of it stays open: a
working run writes, stops and is deleted as if nobody looked.

What the numbers are:
- running: from each recorded start to the stop that followed. After an end without a record it is
  up to the last thing the model did or was shown. The first start of an archive leaves no record,
  so the first stretch begins with the archive.
- thinking: how long each finished reply took, from its request to its last word (calls.seconds).
  A reply that was cut off is taken out of that table, so neither its time nor its tokens are known.
- pausing: the model's own pauses, without the time in which the harness was stopped.
- sent: the whole context goes to the model with every reply. `reused` is the part of it that was
  still there from before, so sent - reused is what was read anew.
- cost: from the PC's own record of money, which also has the replies that were cut off."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from harness import archive as A
from harness import cloud, cloud_money
from harness import stop_records as SR
from harness.actions import PAUSE_DEFERRED
from harness.details import timeline
from harness.health import LATEST_TS, is_number
from harness.life_folder import harness_running
from harness.naming import both, canonical
from harness.stats import json_fields
from harness.tool_policy import _FIXED, TOOLS
from harness.wake import OUTSIDE_NOTE_CHANGES

from .db import connect_read_only
from .life import WindowError

ROUTE = "/api/statistics"
RUNS = ROUTE + "/runs"
READS = (ROUTE, RUNS)
DAYS = (0, 1, 7)

VERSION = 1
QUARTER = 900
LOOK_SECONDS = 0.15
ANSWER_SECONDS = 0.3
REST = 1.0
ROWS = 20_000
MOST_ROWS = 400_000
UNFINISHED = 500

_SUMS = (
    ("thinking", "pausing", "written", "sent", "reused", "timed", "timed_seconds", "replies")
    + ("contexts", "from_you", "from_model", "notes", "journal", "guard", "tools")
)
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS place (id INTEGER PRIMARY KEY CHECK (id = 1), value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS quarters (at INTEGER PRIMARY KEY, "
    + ", ".join(f"{name} REAL NOT NULL DEFAULT 0" for name in _SUMS)
    + ")",
    "CREATE TABLE IF NOT EXISTS kinds (what TEXT, name TEXT, at INTEGER, n INTEGER NOT NULL, "
    "PRIMARY KEY (what, name, at)) WITHOUT ROWID",
)
_START = {
    "version": VERSION,
    "items": 0,
    "items_ts": None,
    "calls": 0,
    "tools": 0,
    "notes": 0,
    "journal": 0,
    "guard": 0,
    "contexts": 0,
    "begun": None,
    "sessions": [],
    "closed": 0,
    "open_calls": [],
    "open_tools": [],
    "whole": False,
}
_GUARDS = ("circling", "same_call", "backstop")
_PAUSES = "('" + "', '".join(both(["pause"])) + "')"
_TOOLS = frozenset(TOOLS + _FIXED)

_NO_SIGN = f"kind IN ('{A.SYSTEM}', '{A.MAIL_IN}', '{A.PICTURE}')"


class _Added:
    """What one look found, by quarter."""

    def __init__(self):
        self.quarters: dict[int, Counter] = {}
        self.kinds: Counter = Counter()

    def add(self, ts, **sums) -> None:
        if is_number(ts) and ts < LATEST_TS:
            here = self.quarters.setdefault(int(ts // QUARTER) * QUARTER, Counter())
            for name, n in sums.items():
                here[name] += n

    def span(self, name: str, start: float, end: float) -> None:
        for at, seconds in _pieces(start, end):
            self.add(at, **{name: seconds})

    def kind(self, what: str, name: str, ts) -> None:
        if is_number(ts) and ts < LATEST_TS:
            self.kinds[what, name, int(ts // QUARTER) * QUARTER] += 1

    def write(self, own: sqlite3.Connection) -> None:
        names = ", ".join(_SUMS)
        added = ", ".join(f"{name}={name}+excluded.{name}" for name in _SUMS)
        own.executemany(
            f"INSERT INTO quarters (at, {names}) VALUES (?{', ?' * len(_SUMS)}) "
            f"ON CONFLICT DO UPDATE SET {added}",
            [(at, *(sums[name] for name in _SUMS)) for at, sums in self.quarters.items()],
        )
        own.executemany(
            "INSERT INTO kinds VALUES (?,?,?,?) ON CONFLICT DO UPDATE SET n=n+excluded.n",
            [(*key, n) for key, n in self.kinds.items()],
        )


def _pieces(start: float, end: float) -> Iterator[tuple[int, float]]:
    """The seconds of a stretch in each quarter of an hour."""
    if not (is_number(start) and is_number(end) and end < LATEST_TS):
        return
    while start < end:
        at = int(start // QUARTER) * QUARTER
        until = min(end, at + QUARTER)
        yield at, until - start
        start = until


def _within(start: float, end: float, sessions: list) -> Iterator[tuple[float, float]]:
    """The parts of a stretch in which the harness ran, the last one first."""
    for begun, ended in reversed(sessions):
        if ended is not None and ended <= start:
            return
        a, b = max(start, begun), end if ended is None else min(end, ended)
        if a < b:
            yield a, b


class Sums:
    """Those of one run. `file`: where they are kept, or None to have them in memory only."""

    def __init__(self, archive: Path, file: Path | None):
        self.archive, self.file = Path(archive), file
        self._lock = threading.Lock()
        self._memory = None
        self._rows = ROWS
        self._drawn: tuple = (None, None)



    @contextmanager
    def _own(self) -> Iterator[sqlite3.Connection]:
        """One change, whole or not at all. The file is open only for as long."""
        if self.file is None:
            if self._memory is None:
                self._memory = self._connect(":memory:")
            db = self._memory
        else:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            try:
                db = self._connect(self.file)
            except sqlite3.DatabaseError as error:
                if isinstance(error, sqlite3.OperationalError):
                    raise
                self.file.unlink()
                db = self._connect(self.file)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            if self.file is not None:
                db.close()

    @staticmethod
    def _connect(where) -> sqlite3.Connection:
        db = sqlite3.connect(where, timeout=2, isolation_level=None, check_same_thread=False)
        try:
            db.execute("PRAGMA synchronous=NORMAL")
            for statement in _SCHEMA:
                db.execute(statement)
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _place(own: sqlite3.Connection) -> dict:
        row = own.execute("SELECT value FROM place").fetchone()
        found = json_fields(row[0]) if row else {}
        if found.get("version") == VERSION and found.keys() >= _START.keys():
            return found
        return json.loads(json.dumps(_START))



    @contextmanager
    def _archive(self) -> Iterator[sqlite3.Connection]:
        """One look. A run at rest is opened so that not even SQLite's own files are made there."""
        running = harness_running(self.archive.with_name("harness.lock"))
        with closing(connect_read_only(self.archive, frozen=not running)) as db:
            db.execute("BEGIN")
            yield db
            db.rollback()
        if not running and harness_running(self.archive.with_name("harness.lock")):
            raise sqlite3.OperationalError("The run was started during this look.")

    def advance(self, seconds: float) -> float:
        """Counts what is new, for about this long. How much of it all is counted then, 1.0: all."""
        until, done = time.monotonic() + seconds, 0.0
        while done < 1 and time.monotonic() < until:
            began = time.monotonic()
            with self._lock, self._own() as own, self._archive() as db:
                place, added = self._place(own), _Added()
                if not self._same(db, place):
                    place = json.loads(json.dumps(_START))
                    own.execute("DELETE FROM quarters")
                    own.execute("DELETE FROM kinds")
                before = json.dumps(place)
                done = _Look(db, place, added, self._rows).count()
                place["whole"] = place["whole"] or done == 1
                if json.dumps(place) != before:
                    added.write(own)
                    own.execute("INSERT OR REPLACE INTO place VALUES (1, ?)", (json.dumps(place),))
            took = time.monotonic() - began
            self._rows = int(self._rows * min(2, max(0.25, LOOK_SECONDS / max(took, 0.001))))
            self._rows = min(MOST_ROWS, max(ROWS // 10, self._rows))
        return done

    @staticmethod
    def _same(db: sqlite3.Connection, place: dict) -> bool:
        """Whether this is still the archive that was counted: after an earlier checkpoint was
        loaded its later items are gone, or others stand in their place."""
        if not place["items"]:
            return not place["calls"]
        row = db.execute("SELECT ts FROM items WHERE id=?", (place["items"],)).fetchone()
        return bool(row) and row[0] == place["items_ts"]



    def view(self, days: int, zone: str, *, now: float, cost: Callable | None = None) -> dict:
        """Of the whole time (0) or the last `days`, in columns of an hour up to a month."""
        with self._lock, self._own() as own:
            place = self._place(own)
            if place["begun"] is None:
                return {"empty": True}
            now = max(now, place["begun"])
            live = self._live(place, now)
            tz = _zone(zone)
            edges, unit = _edges(place["begun"], now, days, tz)
            start = 0 if days == 0 else edges[0]
            stamp = own.execute("SELECT value FROM place").fetchone()[0]
            asked = stamp, days, zone, tuple(edges[:-1])
            if self._drawn[0] == asked:
                read = self._drawn[1]
            else:
                read = _read(own, start, edges)
                self._drawn = asked, read
        return _answer(place, live, edges, unit, now, *read, cost and cost(start, edges))

    def _live(self, place: dict, now: float) -> dict:
        """What goes on now, which no record tells of yet."""
        running = harness_running(self.archive.with_name("harness.lock"))
        sessions = [list(one) for one in place["sessions"]]
        if sessions and sessions[-1][1] is None:
            seen = max(place.get("sign") or 0, place.get("beat") or 0)
            sessions[-1][1] = max(sessions[-1][0], now if running else min(now, seen))
        spans = []
        if pause := place.get("pause"):
            spans += [("pausing", *one) for one in _within(pause[0], min(now, pause[1]), sessions)]
        if running and is_number(asking := place.get("asking")) and sessions:
            if now > asking >= sessions[-1][0]:
                spans.append(("thinking", asking, now))
        return {"running": running, "sessions": sessions, "spans": spans}


class _Look:
    """One look at an archive: what is new of each table is added to `added`, and `place` says how
    far each was read. The items come first, so what they tell of starts and stops is known for
    everything else that this look finds."""

    def __init__(self, db: sqlite3.Connection, place: dict, added: _Added, rows: int):
        self.db, self.place, self.added, self.rows = db, place, added, rows
        self._until = time.monotonic() + LOOK_SECONDS

    def _in_time(self, rows: Iterable) -> Iterator[sqlite3.Row]:
        """These rows, as far as this look goes. At least one, so that each look comes further."""
        for n, row in enumerate(rows):
            yield row
            if n % 100 == 0 and time.monotonic() > self._until:
                return

    def count(self) -> float:
        parts = (self._items, self._contexts, self._notes, self._journal, self._guard)
        parts += (self._calls, self._tools)
        for i, part in enumerate(parts):
            done = part()
            if done < 1:
                return 0.99 * (i + done) / len(parts)
        self._now()
        return 1.0

    def _columns(self, table: str) -> set[str]:
        """An older archive can lack a table, or a column that came later."""
        return {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}



    def _items(self) -> float:
        place, db = self.place, self.db
        last = db.execute("SELECT id, ts FROM items ORDER BY id DESC LIMIT 1").fetchone()
        if last is None:
            return 1.0
        if place["begun"] is None:
            first = db.execute("SELECT ts FROM items ORDER BY id LIMIT 1").fetchone()[0]
            place["begun"] = first
            place["sessions"] = [[first, None]]
        since = place["items"]
        top = min(last["id"], since + self.rows)
        for row in db.execute(
            f"SELECT id, ts, kind, source, CASE WHEN kind='{A.SYSTEM}' THEN text END AS text, "
            f"CASE WHEN kind='{A.SYSTEM}' THEN meta END AS meta FROM items WHERE id > ? AND id <= ? "
            f"AND (kind IN ('{A.MAIL_IN}', '{A.MAIL_OUT}') "
            f"OR kind='{A.SYSTEM}' AND source='{A.HARNESS}') ORDER BY id",
            (since, top),
        ):
            if row["kind"] == A.MAIL_OUT:
                self.added.add(row["ts"], from_model=1)
            elif row["kind"] == A.MAIL_IN:
                if row["source"] == A.OWNER:
                    self.added.add(row["ts"], from_you=1)
            elif event := timeline._stop(row["text"], json_fields(row["meta"])):
                self._stopped(row, event)
        self._went_on(top)
        place["items"] = top
        place["items_ts"] = (
            last["ts"]
            if top == last["id"]
            else self.db.execute("SELECT ts FROM items WHERE id=?", (top,)).fetchone()[0]
        )
        return top / last["id"]

    def _stopped(self, row: sqlite3.Row, event: dict) -> None:
        what, cause, sessions = event["what"], event["cause"], self.place["sessions"]
        if what == "started" or (cause, what) == (SR.CRASH, SR.RESTARTED):
            self._went_on(row["id"] - 1)
            if sessions and sessions[-1][1] is None:
                self._close(self._sign(row["id"]))
            sessions.append([row["ts"], None])
        elif what == "ended_by_model" or (
            cause in ("by_hand", SR.SELF) and what in (SR.BEGAN, "at_once")
        ):
            self._went_on(row["id"] - 1)
            if sessions and sessions[-1][1] is None:
                self._close(row["ts"])
            self.place["closed"] = row["id"]

    def _close(self, ts: float) -> None:
        sessions = self.place["sessions"]
        if ts > sessions[-1][0]:
            sessions[-1][1] = ts
        else:
            sessions.pop()

    def _went_on(self, top: int) -> None:
        """A run that goes on from a loaded checkpoint leaves no record of its start: then it began
        again with the first thing the model did."""
        sessions = self.place["sessions"]
        if sessions and sessions[-1][1] is None:
            return
        since = max(self.place["closed"], self.place["items"])
        row = self.db.execute(
            f"SELECT ts FROM items WHERE id > ? AND id <= ? AND source='{A.SELF}' "
            f"AND kind IN ('{A.THOUGHT}', '{A.ACTION}') ORDER BY id LIMIT 1",
            (since, top),
        ).fetchone()
        if row and (not sessions or row["ts"] >= sessions[-1][1]):
            sessions.append([row["ts"], None])

    def _sign(self, below: int) -> float:
        """When the last thing before this item was that only a running harness writes."""
        row = self.db.execute(
            f"SELECT ts FROM items WHERE id < ? AND NOT {_NO_SIGN} ORDER BY id DESC LIMIT 1",
            (below,),
        ).fetchone()
        return row[0] if row else 0.0



    def _contexts(self) -> float:
        for ts, _ in self._new("contexts", "contexts", "no", "started_ts, NULL"):
            self.added.add(ts, contexts=1)
        return self._far("contexts", "contexts", "no")

    def _notes(self) -> float:
        for ts, via in self._new("notes", "notes_versions", "id", "ts, via"):
            if via not in OUTSIDE_NOTE_CHANGES and not str(via).startswith("owner-restore:"):
                self.added.add(ts, notes=1)
        return self._far("notes", "notes_versions")

    def _journal(self) -> float:
        for ts, edited in self._new("journal", "journal", "id", "ts, edit_of"):
            if edited is None:
                self.added.add(ts, journal=1)
        return self._far("journal", "journal")

    def _guard(self) -> float:
        for ts, kind in self._new("guard", "guard_log", "id", "ts, kind"):
            self.added.add(ts, guard=1)
            self.added.kind("guard", kind if kind in _GUARDS else "other", ts)
        return self._far("guard", "guard_log")

    def _new(self, key: str, table: str, number: str, wanted: str) -> Iterator[tuple]:
        if not self._columns(table):
            return
        for at, *row in self._in_time(
            self.db.execute(
                f"SELECT {number}, {wanted} FROM {table} WHERE {number} > ? ORDER BY {number}",
                (self.place[key],),
            )
        ):
            self.place[key] = at
            yield row

    def _far(self, key: str, table: str, number: str = "id") -> float:
        """How much of a table is counted, 1.0: all of it."""
        if not self._columns(table):
            return 1.0
        last = self.db.execute(f"SELECT MAX({number}) FROM {table}").fetchone()[0] or 0
        return self.place[key] / last if self.place[key] < last else 1.0



    def _calls(self) -> float:
        have, place = self._columns("calls"), self.place
        if not have:
            return 1.0
        speed = "tokens_per_second" if "tokens_per_second" in have else "NULL"
        wanted = (
            "SELECT id, ts, status, seconds, input_tokens, cache_read, output_tokens, "
            f"{speed} AS speed FROM calls "
        )
        left = []
        for row in self.db.execute(
            wanted + "WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(place["open_calls"]),)
        ).fetchall():
            if not self._reply(row):
                left.append(row["id"])
        rows = self.db.execute(wanted + "WHERE id > ? ORDER BY id", (place["calls"],))
        for row in self._in_time(rows):
            place["calls"] = row["id"]
            if not self._reply(row):
                left.append(row["id"])
        place["open_calls"] = left[-UNFINISHED:]
        return self._far("calls", "calls")

    def _reply(self, row: sqlite3.Row) -> bool:
        if row["status"] != "settled":
            return False
        ts, written, speed = row["ts"], row["output_tokens"] or 0, row["speed"]
        sums = {"replies": 1, "written": written, "sent": row["input_tokens"] or 0}
        sums["reused"] = min(row["cache_read"] or 0, sums["sent"])
        if is_number(speed) and speed > 0 and written:
            sums |= {"timed": written, "timed_seconds": written / speed}
        self.added.add(ts, **sums)
        if is_number(ts) and is_number(row["seconds"]):
            self.added.span("thinking", ts, ts + row["seconds"])
        return True



    def _tools(self) -> float:
        place, db = self.place, self.db
        if not self._columns("tool_runs"):
            return 1.0
        wanted = (
            "SELECT rowid AS number, name, started_ts, finished_ts, status, "
            f"CASE WHEN name IN {_PAUSES} THEN extra END AS plan, "
            f"CASE WHEN name IN {_PAUSES} THEN result END AS said FROM tool_runs "
        )
        left, place["pause"] = [], None
        for row in db.execute(
            wanted + "WHERE rowid IN (SELECT value FROM json_each(?))",
            (json.dumps(place["open_tools"]),),
        ).fetchall():
            if not self._call(row):
                left.append(row["number"])
        rows = db.execute(wanted + "WHERE rowid > ? ORDER BY rowid", (place["tools"],))
        for row in self._in_time(rows):
            place["tools"] = row["number"]
            if not self._call(row):
                left.append(row["number"])
        place["open_tools"] = left[-UNFINISHED:]
        return self._far("tools", "tool_runs", "rowid")

    def _call(self, row: sqlite3.Row) -> bool:
        """False: it has no end yet, and is counted when it has."""
        name = canonical(row["name"])
        if name == "pause" and row["plan"] and not self._pause(row, json_fields(row["plan"])):
            return False
        if row["finished_ts"] is None:
            return False
        self.added.add(row["started_ts"], tools=1)

        self.added.kind("tool", name if name in _TOOLS else "other", row["started_ts"])
        return True

    def _pause(self, row: sqlite3.Row, plan: dict) -> bool:
        since, until = plan.get("from"), plan.get("until")
        if not (is_number(since) and is_number(until)):
            return True
        ended = row["finished_ts"]
        if ended is None or json_fields(row["said"]).get("text") in PAUSE_DEFERRED:


            ended = self._next_reply(since) if ended is not None else None
            if ended is None:
                self.place["pause"] = [since, until]
                return False
            ended = min(ended, until)
        for start, end in _within(since, ended, self.place["sessions"]):
            self.added.span("pausing", start, end)
        return True

    def _next_reply(self, ts: float) -> float | None:
        """When the first request from this moment on was sent. Their numbers follow the time."""
        if not self._columns("calls"):
            return None
        low, high = 1, self.db.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM calls").fetchone()[0]
        while low < high:
            middle = (low + high) // 2
            row = self.db.execute(
                "SELECT ts FROM calls WHERE id <= ? ORDER BY id DESC LIMIT 1", (middle,)
            ).fetchone()
            low, high = (low, middle) if row and row[0] >= ts else (middle + 1, high)
        row = self.db.execute("SELECT ts FROM calls WHERE id=?", (low,)).fetchone()
        return row and row[0]



    def _now(self) -> None:
        place, db = self.place, self.db
        place["sign"] = self._sign(place["items"] + 1)
        row = db.execute("SELECT value FROM state WHERE key='heartbeat'").fetchone()
        beat = json.loads(row[0]) if row else None
        place["beat"] = beat if is_number(beat) else None
        place["asking"] = None
        if place["open_calls"] and place["open_calls"][-1] == place["calls"]:
            row = db.execute("SELECT ts FROM calls WHERE id=?", (place["calls"],)).fetchone()
            place["asking"] = row and row[0]
        place["notes_size"] = None
        if self._columns("notes_versions"):
            newest = "SELECT chars FROM notes_versions ORDER BY id DESC LIMIT 1"
            row = db.execute(newest).fetchone()
            place["notes_size"] = row and row[0]





def _zone(name: str) -> ZoneInfo | None:
    """That of the device that asks. None: the PC's own."""
    with suppress(Exception):
        if re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", name):
            return ZoneInfo(name)
    return None


def _edges(begun: float, now: float, days: int, tz: ZoneInfo | None) -> tuple[list[float], str]:
    """Where each column begins, and last where the last one ends."""

    def local(ts: float) -> datetime:
        return datetime.fromtimestamp(ts, tz).replace(tzinfo=None)

    def moment(naive: datetime) -> float:
        return (naive.replace(tzinfo=tz) if tz else naive.astimezone()).timestamp()

    midnight, hour = {"hour": 0, "minute": 0, "second": 0, "microsecond": 0}, timedelta(hours=1)
    if days == 1:
        unit = "hour"
        since = moment(local(now).replace(minute=0, second=0, microsecond=0)) - 23 * 3600
    elif days == 7:
        since, unit = moment(local(now).replace(**midnight) - timedelta(days=6)), "part"
    else:
        since, unit = begun, _unit(now - begun)
    at = local(max(since, min(begun, now)))
    if unit == "hour":
        edges = [moment(at.replace(minute=0, second=0, microsecond=0))]
        while edges[-1] <= now:
            edges.append(edges[-1] + 3600)
        return edges, unit
    at = at.replace(**midnight | ({"hour": at.hour // 6 * 6} if unit == "part" else {}))
    if unit == "week":
        at -= timedelta(days=at.weekday())
    elif unit == "month":
        at = at.replace(day=1)
    edges = [moment(at)]
    while edges[-1] <= now:
        if unit == "month":
            at = (at + timedelta(days=32)).replace(day=1)
        else:
            at += {"part": 6 * hour, "day": 24 * hour, "week": 168 * hour}[unit]
        edges.append(moment(at))
    return edges, unit


def _unit(seconds: float) -> str:
    days = seconds / 86400
    most = (("hour", 2), ("part", 12), ("day", 62), ("week", 400))
    return next((unit for unit, limit in most if days <= limit), "month")


def _column(edges: list[float], at: float) -> int:
    return min(max(bisect_right(edges, at) - 1, 0), len(edges) - 2)


def _read(own: sqlite3.Connection, start: float, edges: list[float]) -> tuple[dict, dict]:
    """(each sum by column, how often each kind of tool and of repetition)"""
    series = {name: [0] * (len(edges) - 1) for name in _SUMS}
    lists, here, column = [series[name] for name in _SUMS], None, 0
    end = float("-inf")
    for at, *sums in own.execute(
        f"SELECT at, {', '.join(_SUMS)} FROM quarters WHERE at >= ? ORDER BY at", (start,)
    ):
        if at >= end or here is None:
            here = column = _column(edges, at)
            end = edges[column + 1]
        for values, n in zip(lists, sums, strict=True):
            if n:
                values[column] += n
    kinds: dict[str, dict] = {"tool": {}, "guard": {}}
    for what, name, n in own.execute(
        "SELECT what, name, SUM(n) FROM kinds WHERE at >= ? GROUP BY what, name", (start,)
    ):
        kinds[what][name] = n
    return series, kinds


def _overlap(edges: list[float], spans: Iterable[tuple[float, float]]) -> list[float]:
    """The seconds of these stretches in each column."""
    out = [0.0] * (len(edges) - 1)
    for start, end in spans:
        start, end = max(start, edges[0]), min(end, edges[-1])
        column = _column(edges, start)
        while start < end:
            until = min(end, edges[column + 1])
            out[column] += until - start
            start, column = until, column + 1
    return out


def _answer(
    place: dict,
    live: dict,
    edges: list[float],
    unit: str,
    now: float,
    series: dict[str, list],
    kinds: dict[str, dict],
    cost: list[float] | None,
) -> dict:
    out = {name: list(values) for name, values in series.items()}
    there = _overlap(edges, [(place["begun"], now)])
    running = _overlap(edges, live["sessions"])
    for name, start, end in live["spans"]:
        out[name] = [a + b for a, b in zip(out[name], _overlap(edges, [(start, end)]), strict=True)]

    out["running"] = [min(a, b) for a, b in zip(running, there, strict=True)]
    out["thinking"] = [min(a, b) for a, b in zip(out["thinking"], out["running"], strict=True)]
    rest = [a - b for a, b in zip(out["running"], out["thinking"], strict=True)]
    out["pausing"] = [min(a, b) for a, b in zip(out["pausing"], rest, strict=True)]
    out["working"] = [a - b for a, b in zip(rest, out["pausing"], strict=True)]
    out["stopped"] = [a - b for a, b in zip(there, out["running"], strict=True)]
    out["read"] = [a - b for a, b in zip(out["sent"], out["reused"], strict=True)]
    if cost is not None:
        out["cost"] = cost
    total = {name: sum(values) for name, values in out.items()}
    timed, seconds = out.pop("timed"), out.pop("timed_seconds")
    out["speed"] = [a / b if b else None for a, b in zip(timed, seconds, strict=True)]
    total["speed"] = total["timed"] / total["timed_seconds"] if total["timed_seconds"] else None

    total["reused_share"] = total["reused"] / total["sent"] if total["reused"] else None
    for name in ("timed", "timed_seconds"):
        del total[name]
    whole = {"written", "sent", "reused", "read", "replies", "contexts", "from_you"}
    whole |= {"from_model", "notes", "journal", "guard", "tools"}
    for name in whole & out.keys():
        out[name] = [int(n) for n in out[name]]
        total[name] = int(total[name])
    digits = {"cost": 4, "speed": 2}
    for name in out.keys() - whole:
        out[name] = [None if n is None else round(n, digits.get(name, 0)) for n in out[name]]
    return {
        "now": now,
        "begun": place["begun"],
        "since": max(place["begun"], edges[0]),
        "running_now": live["running"],
        "unit": unit,
        "edges": edges,
        "series": out,
        "total": total,
        "tools": _ranked(kinds["tool"]),
        "guard": _ranked(kinds["guard"]),
        "notes_size": place.get("notes_size"),
    }


def _ranked(counts: dict[str, int]) -> list[dict]:
    ordered = sorted(counts.items(), key=lambda one: (-one[1], one[0]))
    return [{"name": name, "n": n} for name, n in ordered]





def _cost(folder: str) -> Callable:
    """What a run's cloud model cost in each column, as the head of the Live view counts it. None:
    nothing is recorded, or nothing had a price."""

    def read(start: float, edges: list[float]) -> list[float] | None:
        file = cloud.home() / cloud_money.FILE
        if not file.is_file():
            return None
        out, priced = [0.0] * (len(edges) - 1), False
        with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True)) as db:
            for at, spent, unpriced in db.execute(
                "SELECT at, cost, unpriced FROM requests WHERE run=?", (folder,)
            ):
                priced |= bool(spent) or not unpriced
                if at >= start:
                    out[_column(edges, at)] += spent / cloud_money._NANO
        return out if priced else None

    def safely(start, edges):
        with suppress(sqlite3.Error, OSError):
            return read(start, edges)
        return None

    return safely





class Statistics:
    """`runs`: ui/runs.Runs of the application, or None where this viewer has one run only."""

    def __init__(self, runs=None):
        self._runs = runs
        self.folder = runs.prepared.parent / "drafts" / "statistics" if runs else None
        self._guard = threading.Lock()
        self._sums: dict[str, Sums] = {}
        self._waiting: dict[str, Sums] = {}
        self._worker = None

    def _of(self, key: str, archive: Path) -> Sums:
        with self._guard:
            found = self._sums.get(key)
            if found is None or found.archive != archive:
                safe = re.fullmatch("[A-Za-z0-9_-]{1,64}", key)
                file = self.folder / f"{key}.db" if self.folder and safe else None
                found = self._sums[key] = Sums(archive, file)
            return found

    def one(self, life, days: int, zone: str) -> dict:
        """The open run."""
        if life.db.waiting:
            return {"empty": True}
        key = life.folder.name
        if self._runs:
            key = self._runs.registry.current().run_id
        cost = _cost(life.folder.name) if life.s.cloud else None
        return self._look(key, life.s.db_path, days, zone, cost, ANSWER_SECONDS)

    def _look(self, key, archive, days, zone, cost, seconds) -> dict:
        sums = self._of(key, archive)
        try:
            done = sums.advance(seconds)
        except (sqlite3.OperationalError, OSError):
            done = 0.0
        if done < 1:
            self._go_on(key, sums)
            if not self._whole(sums):
                return {"counting": done}
        return sums.view(days, zone, now=time.time(), cost=cost)

    @staticmethod
    def _whole(sums: Sums) -> bool:
        with sums._lock, sums._own() as own:
            return sums._place(own)["whole"]

    def _go_on(self, key: str, sums: Sums) -> None:
        """The rest is counted in the background, one run after the other."""
        with self._guard:
            self._waiting[key] = sums
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, name="statistics", daemon=True)
                self._worker.start()

    def _work(self) -> None:
        failed = Counter()
        while True:
            with self._guard:
                if not self._waiting:
                    self._worker = None
                    return
                key, sums = next(iter(self._waiting.items()))
            began, done = time.monotonic(), 0.0
            try:
                done = sums.advance(LOOK_SECONDS)
            except (sqlite3.Error, OSError):
                failed[key] += 1
            if done == 1 or failed[key] > 20:
                with self._guard:
                    self._waiting.pop(key, None)
            time.sleep(max(0.05, REST * (time.monotonic() - began)))

    def everyone(self, days: int, zone: str) -> dict:
        """Every run that was started and is not in the trash."""
        entries = {entry.id: entry for entry in self._runs.entries()}
        self._tidy({entry.listed.run.run_id for entry in entries.values() if entry.listed})
        out, until = [], time.monotonic() + ANSWER_SECONDS
        for row in self._runs.listing()["runs"]:
            entry = entries.get(row["id"])
            if entry is None or not entry.started or not entry.listed:
                continue
            folder = entry.listed.folder
            archive = folder / "data" / "life.db"
            if not archive.is_file():
                continue
            cost = _cost(folder.name) if _is_cloud(folder) else None
            left = max(0.01, until - time.monotonic())
            found = self._look(entry.listed.run.run_id, archive, days, zone, cost, left)
            out.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "open": row["open"],
                    "model": row["model"]["name"] if row["model"] else None,
                    "counting": found.get("counting"),
                    **{key: found.get(key) for key in ("begun", "running_now", "total")},
                }
            )
        return {"runs": out}

    def _tidy(self, known: set[str]) -> None:
        """The sums of a run that was deleted go too."""
        with suppress(OSError):
            for file in self.folder.glob("*.db"):
                if file.stem not in known:
                    file.unlink(missing_ok=True)


def _is_cloud(folder: Path) -> bool:
    from .runs import _profile

    return str(_profile(folder).get("inference", "")).startswith("cloud")


def of(server) -> Statistics:
    """The one of the application, for all its runs, else the one of this run's viewer."""
    holder = server.runs or server.life
    found = getattr(holder, "statistics", None)
    if found is None:
        found = holder.statistics = Statistics(server.runs)
    return found


def read(server, path: str, query: dict[str, list[str]]) -> dict:
    """WindowError: a question that the page does not ask."""
    given = {name: values[0] for name, values in query.items()}
    days = given.pop("days", "0")
    zone = given.pop("zone", "")
    if given or any(len(values) > 1 for values in query.values()) or days not in map(str, DAYS):
        raise WindowError("Unexpected parameters.")
    if path == RUNS:
        return of(server).everyone(int(days), zone)
    return of(server).one(server.life, int(days), zone)
