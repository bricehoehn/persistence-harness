"""set_watch (Settings.set_watch: on for a new life, off for a life begun before): watches
the model sets on the model's own machine, as set_alarm sets alarms. The model names a command, how often it is
run, what counts as its succeeding (the command exiting with status 0, or its output
differing from its first usable output: `event`) and a short label of the model's own. The harness
runs the command on the model's machine through the same ssh route as `shell`, at that interval,
each run stopped after Settings.watch_run_seconds, while the model pauses and while the model works,
never on the PC itself, and never while the model is stopped (the PC switch, a stop of any kind,
an emergency stop, an outage) or the harness is not running. The first time it succeeds
the watch is removed; a pause under way ends (at most once in any
Settings.watch_floor_seconds); and the next time line carries one line: the model's label, quoted
and named as the model's, what happened and when. Nothing a run prints, nor any error text, is ever
shown to the model: what each run printed is reduced to a digest (for "output changes") and
dropped; why a result was unavailable goes to the host log only. A watch is also removed
after Settings.watch_failures attempts in a row without a usable result, and
Settings.watch_lifetime_seconds after it was set; the next time line says so. What a
command sends over the network goes through the model's machine's one way out, the proxy, and
counts toward its caps like anything else the model runs there.

The watches are rows of the table `watches` in life.db (made only in a life that has the
tool), so they outlive a stop and a restart of the harness, a PC switch and the end of a
context. A new context learns how many are set from one line of its first time line
("watches: 2 set"), and from the listing (action list). The owner's status lists them
(`owner_lines`).

Two parts:
- `Watches`, on the loop's own connection (the main thread): the tool's handler, the lines
  of the time line, whether a watch's success is waiting to be told.
- `Checks`, which makes the runs: in a thread of its own while the harness runs (it never
  holds up the loop), or, where no thread was started (trial lives on a virtual clock,
  tests), called by the loop itself between steps and inside its waits (`run_due`). No run
  begins unless runs are allowed (`allowed`: not while a stop of any kind is asked for, the
  PC switch holds the model or an emergency stop is in force), a run in flight is ended at once
  when they stop being allowed (`allow`, from the switches' watcher; `stop`, at the
  shutdown), and the outcome of a run that ends after that is never recorded. Each run's
  outcome is written on a connection of its own, in one short transaction, to its row
  alone."""
from __future__ import annotations

import hashlib
import inspect
import json
import re
import sqlite3
import threading
import time
from contextlib import closing, nullcontext, suppress
from pathlib import Path
from typing import Callable, Optional

from .config import Settings, message_ends_waits
from .naming import second, shorter
from .text import fmt_ts, in_words
from .toolcheck import echo
from .tools import ToolBox, ToolResult, with_texts
from .wake import plain_span
from .world.shell import Cancelled, MachineUnreachable, Shell, ShellResult, WatchCancel

TOOL = "set_watch"
EXIT_0, CHANGES = "exit 0", "output changes"
EVENTS = (EXIT_0, CHANGES)
ACTIONS = ("set", "list", "remove")

_NEEDS = {"set": ("command", "every_minutes", "label"), "list": (), "remove": ("number",)}
_MAY = {"set": ("event",)}

FIRED, LAPSED, FAILED, REMOVED = "fired", "lapsed", "failed", "removed"
WOKE_KEY = "watch_woke"
TICK_SECONDS = 1.0
STOP_WAIT_SECONDS = 0.3


_Outcome = str | tuple[int | None, str]
_Dispatch = tuple[dict, float, _Outcome]
_OUTAGE = (
    "SELECT 1 FROM state WHERE key IN ('outage_since', 'unreachable_since') "
    "AND value != 'null' LIMIT 1"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    set_ts        REAL    NOT NULL,
    context_no    INTEGER,
    tool_use_id   TEXT,
    command       TEXT    NOT NULL,
    every_seconds REAL    NOT NULL,
    event         TEXT    NOT NULL,     -- exit 0 | output changes
    label         TEXT    NOT NULL,
    next_ts       REAL    NOT NULL,     -- when its next run is due
    last_ts       REAL,                 -- when its last run that was made began
    runs          INTEGER NOT NULL DEFAULT 0,
    failures      INTEGER NOT NULL DEFAULT 0,   -- attempts without a usable result
    baseline      TEXT,                 -- output changes: mode and sha256 of first usable output
    ended_ts      REAL,
    ended_how     TEXT,                 -- fired | lapsed | failed | removed
    event_ts      REAL,                 -- fired: when the run that succeeded began
    told_ts       REAL                  -- when a time line said how it ended
);
"""


LINE_FIRED_EXIT = ("watch {n}, your label {label}: its run at {time} exited with status 0; "
                   "the watch is removed")
LINE_FIRED_CHANGED = (
    "watch {n}, your label {label}: the output of its run at {time} differed "
    "from the first output used for comparison; the watch is removed"
)
LINE_LAPSED = ("watch {n}, your label {label}: it lapsed at {time}, {life} after it was set; "
               "the watch is removed")
LINE_FAILED = (
    "watch {n}, your label {label}: {failure} (last attempt at {time}); the watch is removed"
)
LINE_NUL = "watch {n}, your label {label}: the command contains NUL; the watch is removed"
LINE_SET = "watches: {n} set"
SET_RESULT = "watch {n} set: its command runs every {every} from now, until {lapse} at the latest"
DUPLICATE = "watch {n} was already set with the same command, interval and event."
REMOVED_RESULT = "watch {n} removed"
NONE_SET = "no watch is set"
FULL = "{tool} was not run: {n} watches are set, the most there can be at once."
NO_SUCH = "{tool} was not run: no watch {n} is set; {which}."

PAUSE_ENDS = "a message arrives or an alarm is due"
PAUSE_ENDS_WITH_WATCH = "a message arrives, an alarm is due or a watch succeeds"

PAUSE_ENDS_NO_MAILBOX = "the time has passed or an alarm is due"
PAUSE_ENDS_NO_MAILBOX_WITH_WATCH = "the time has passed, an alarm is due or a watch succeeds"


PAUSE_ENDS_2 = (("or until a message arrives or an alarm comes due.",
                 "or until a message arrives, an alarm comes due or a watch succeeds."),
                ("or until an alarm comes due.", "or until an alarm comes due or a watch succeeds."))

MESSAGE_ENDS = "A message that arrives ends a pause whether or not a watch is set."


def _watches(n: int) -> str:
    return f"{n} watch" + ("" if n == 1 else "es")


def _failure(count: int) -> str:
    attempts = "attempt" if count == 1 else f"{count} attempts"
    return f"no usable result for the last {attempts}"


def _last_result(last_ts: float | None, failures: int, tz: str) -> str:
    if not failures:
        return f"last run {fmt_ts(last_ts, tz)}" if last_ts is not None else "no result yet"
    prior = f"last usable result from {fmt_ts(last_ts, tz)}, " if last_ts is not None else ""
    return prior + _failure(failures)


def _every(seconds: float) -> str:
    minutes = seconds / 60
    if float(minutes).is_integer():
        m = int(minutes)
        return "minute" if m == 1 else f"{m:,} minutes"
    return f"{minutes:g} minutes"


def _span(seconds: float, exact: bool = False) -> str:
    """A length in words: whole days as days ("7 days"), else as plain_span says it."""
    s = int(max(0, seconds))
    if s and s % 86_400 == 0:
        n = s // 86_400
        return f"{n} day" + ("" if n == 1 else "s")
    return plain_span(s, exact=exact)


def shown_label(label: str, limit: int, strict: bool = False) -> str:
    """The model's label as a time line or the listing shows it: written as JSON (in quotation
    marks, a line break in it as "\\n", a quotation mark as \\"), so nothing in it can end
    the quotation, start a line of its own or pass for a line of the harness or a message
    that arrived; at most `limit` characters of it (the tool takes no longer one). `strict`
    (Settings.quoted_in_lines): U+2028, U+2029, U+0085 and other controls escaped too, by the
    one rule of text.held (escaped as \\uXXXX, at most 6 characters each)."""
    return echo(label[:limit], limit * 6 + 2, strict)


def description(s: Settings, message_ends: bool | None = None) -> str:





    every = ("at an interval of every_minutes minutes" if shorter(s)
             else "every every_minutes minutes")
    floor = _span(s.watch_floor_seconds, exact=second(s))
    if not shorter(s):
        floor = f" Watches end at most one pause in any {floor}."
    elif s.watch_floor_seconds > 0:



        floor = (f" Watches end at most one pause in any {floor}; a later success ends a pause "
                 f"still under way once those {floor} are over.")
    else:
        floor = ""


    if message_ends is None:
        message_ends = message_ends_waits(s)
    message = f" {MESSAGE_ENDS}" if s.watch_says_messages and message_ends else ""
    if second(s):

        attempts = (
            "1 attempt" if s.watch_failures == 1 else f"{s.watch_failures:,} attempts in a row"
        )
        return (
            f"A watch is a command run on your machine every every_minutes minutes; a run is "
            f"stopped after {s.watch_run_seconds:,} seconds. The first time it succeeds (exit "
            f"status 0, or with event \"{CHANGES}\" a change in its output), a pause under way "
            f"ends early and the next time line says so; nothing the command printed is "
            f"shown.{floor}{message} At most {s.watch_max:,} watches at once. One is removed "
            f"when it succeeds, after {attempts} without a usable "
            f"result, or after {_span(s.watch_lifetime_seconds, exact=True)}."
        )
    return (
        f"Sets a watch: a command run on your machine {every}. The first "
        f"time it succeeds (exit status 0, or with event \"{CHANGES}\" a change in its output), "
        f"a pause under way ends early and the next time line says so; nothing the command "
        f"printed is shown.{floor}{message} A run is stopped after "
        f"{s.watch_run_seconds:,} seconds. At most {s.watch_max:,} watches at once; one is "
        f"removed when it succeeds, after {s.watch_failures:,} runs in a row that were "
        f"stopped or could not be made, or after {_span(s.watch_lifetime_seconds)}. With "
        f"action list it shows the watches; with action remove it removes one, by its "
        f"number.")


def definition(s: Settings, message_ends: bool | None = None) -> dict:
    properties = {
        "action": {"type": "string", "enum": list(ACTIONS),
                   "description": "set needs command, every_minutes and label, and may "
                                  "take event; list needs nothing else; remove needs number"},
        "command": {"type": "string", "not_empty": True,
                    "max_length": s.watch_command_chars},
        "every_minutes": {"type": "number",
                          "minimum": _whole(s.watch_min_interval_seconds / 60),
                          "maximum": _whole(s.watch_max_interval_seconds / 60)},
        "event": {"type": "string", "enum": list(EVENTS)},
        "label": {"type": "string", "not_empty": True, "max_length": s.watch_label_chars},
        "number": {"type": "integer", "minimum": 1, "maximum": 10 ** 12}}
    if second(s):

        properties = with_texts(properties, {
            "action": ("set: needs command, every_minutes and label, and may take event\n"
                       "list: shows the watches\nremove: needs number"),
            "event": f"{EXIT_0} if not given", "number": "with remove"})
    return {
        "name": TOOL,
        "description": description(s, message_ends),
        "input_schema": {"type": "object", "properties": properties, "required": ["action"]},
    }


def pause_description(said: str) -> str:
    """pause's description in a life with set_watch: its own words (`said`, as tools.py
    makes them for this life) with a watch among what ends it."""
    for alone, with_watch in PAUSE_ENDS_2:
        if alone in said:
            return said.replace(alone, with_watch, 1)
    if PAUSE_ENDS not in said and PAUSE_ENDS_NO_MAILBOX in said:
        return said.replace(PAUSE_ENDS_NO_MAILBOX, PAUSE_ENDS_NO_MAILBOX_WITH_WATCH, 1)
    if PAUSE_ENDS not in said:
        raise ValueError(f"pause's description no longer says {PAUSE_ENDS!r}: say there "
                         f"that a watch ends it too")
    return said.replace(PAUSE_ENDS, PAUSE_ENDS_WITH_WATCH, 1)


def _whole(n: float) -> float:
    return int(n) if float(n).is_integer() else n


def _problem(i: dict) -> Optional[str]:
    """None if the arguments fit the action, else what to fix (as desktop says it)."""
    action = i["action"]
    needs, may = _NEEDS[action], _MAY.get(action, ())
    allowed = {"action", *needs, *may}
    missing = [k for k in needs if k not in i]
    extra = [k for k in i if k not in allowed]
    problems = []
    if missing:
        problems.append(f"{action} needs {in_words([echo(k) for k in missing])}")
    if extra:
        problems.append(f"{in_words([echo(str(k)) for k in extra])} "
                        f"{'is' if len(extra) == 1 else 'are'} not used with {action}")
    if not problems:
        return None
    takes = f"{action} takes " + (in_words([echo(k) for k in ("action", *needs)]) if needs
                                  else 'only "action"')
    if may:
        takes += f", and may take {in_words([echo(k) for k in may])}"
    return f"{TOOL} was not run: {'; '.join(problems)}. {takes}."


def ensure_table(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def _say(log: Callable[[str], None], text: str) -> None:
    """A diagnostic must never undo or repeat the change it reports."""
    with suppress(Exception):
        log(text)


class Watches:
    """The watches on the loop's own connection (the main thread)."""

    def __init__(self, s: Settings, db: sqlite3.Connection, clock: Callable[[], float],
                 log: Callable[[str], None] = lambda text: None):
        self.s = s
        self.db = db
        self.clock = clock
        self.log = log
        ensure_table(db)



    def handle(self, i: dict, ctx: Optional[int], use_id: Optional[str] = None) -> ToolResult:
        problem = _problem(i)
        if problem:
            return ToolResult(problem, is_error=True)
        if i["action"] == "list":
            return ToolResult(self.listing())
        if i["action"] == "remove":
            return self._remove(int(i["number"]))
        return self._set(i, ctx, use_id)

    def set_ids(self) -> list[int]:
        return [r[0] for r in self.db.execute(
            "SELECT id FROM watches WHERE ended_ts IS NULL ORDER BY id")]

    def _set(self, i: dict, ctx: int | None, use_id: str | None) -> ToolResult:
        every = float(i["every_minutes"]) * 60
        event = i.get("event", EXIT_0)
        match = None

        with nullcontext() if self.db.in_transaction else self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            if len(self.set_ids()) >= self.s.watch_max:
                return ToolResult(FULL.format(tool=TOOL, n=self.s.watch_max), is_error=True)
            now = self.clock()
            if second(self.s):
                match = self.db.execute(
                    "SELECT id FROM watches WHERE ended_ts IS NULL AND command=? "
                    "AND every_seconds=? AND event=? AND set_ts + ? > ? ORDER BY id LIMIT 1",
                    (i["command"], every, event, self.s.watch_lifetime_seconds, now),
                ).fetchone()
            n = self.db.execute(
                "INSERT INTO watches(set_ts, context_no, tool_use_id, command, every_seconds, "
                "event, label, next_ts) VALUES(?,?,?,?,?,?,?,?)",
                (now, ctx, use_id, i["command"], every, event, i["label"], now),
            ).lastrowid
        _say(
            self.log,
            f"set_watch: the model set watch {n} ({event}, every {_every(every)}): "
            f"{json.dumps(i['command'], ensure_ascii=False)}",
        )
        text = SET_RESULT.format(
            n=n,
            every=_every(every),
            lapse=fmt_ts(now + self.s.watch_lifetime_seconds, self.s.shown_timezone),
        )
        if match is not None:
            text += "\n" + DUPLICATE.format(n=match[0])
        return ToolResult(text)

    def _remove(self, n: int) -> ToolResult:
        done = self.db.execute("UPDATE watches SET ended_ts=?, ended_how=?, told_ts=? "
                               "WHERE id=? AND ended_ts IS NULL",
                               (self.clock(), REMOVED, self.clock(), n)).rowcount
        if not done:
            ids = self.set_ids()
            which = ("the watches set are " + in_words([str(k) for k in ids]) if len(ids) > 1
                     else f"the watch set is {ids[0]}" if ids else NONE_SET)
            return ToolResult(NO_SUCH.format(tool=TOOL, n=n, which=which), is_error=True)
        _say(self.log, f"set_watch: the model removed watch {n}")
        return ToolResult(REMOVED_RESULT.format(n=n))

    def listing(self) -> str:
        rows = self.db.execute("SELECT * FROM watches WHERE ended_ts IS NULL ORDER BY id").fetchall()
        if not rows:
            return NONE_SET
        tz = self.s.shown_timezone
        strict = bool(getattr(self.s, "quoted_in_lines", False))
        lines = [f"{_watches(len(rows))} set, of at most {self.s.watch_max:,}:"]
        for r in rows:
            parts = [
                f"watch {r['id']}, your label "
                f"{shown_label(r['label'], self.s.watch_label_chars, strict)}",
                f"event {echo(r['event'], strict=strict)}",
                f"runs every {_every(r['every_seconds'])}",
                f"set {fmt_ts(r['set_ts'], tz)}",
                f"lapses {fmt_ts(r['set_ts'] + self.s.watch_lifetime_seconds, tz)}",
                _last_result(r["last_ts"], r["failures"], tz),
            ]
            parts.append(f"command {echo(r['command'], 300, strict)}")
            lines.append("- " + "; ".join(parts))
        return "\n".join(lines)



    def fired_untold(self) -> bool:
        """Whether a watch succeeded and no time line has said so yet."""
        return self.db.execute("SELECT 1 FROM watches WHERE ended_how=? AND told_ts IS NULL "
                               "LIMIT 1", (FIRED,)).fetchone() is not None

    def take_lines(self, now: float) -> list[str]:
        """The lines of the time line being made: one for each watch that ended (it
        succeeded, lapsed, or lacked usable results) and has not been told, in
        the order they ended, each then noted as told. Call inside the transaction
        that records the time line."""
        tz = self.s.shown_timezone
        rows = self.db.execute("SELECT * FROM watches WHERE ended_ts IS NOT NULL AND told_ts IS "
                               "NULL ORDER BY ended_ts, id").fetchall()
        lines = []
        for r in rows:
            label = shown_label(r["label"], self.s.watch_label_chars,
                                bool(getattr(self.s, "quoted_in_lines", False)))
            if r["ended_how"] == FIRED:
                line = (LINE_FIRED_EXIT if r["event"] == EXIT_0 else LINE_FIRED_CHANGED).format(
                    n=r["id"], label=label, time=fmt_ts(r["event_ts"], tz))
            elif r["ended_how"] == LAPSED:
                line = LINE_LAPSED.format(
                    n=r["id"],
                    label=label,
                    time=fmt_ts(r["ended_ts"], tz),
                    life=_span(self.s.watch_lifetime_seconds, exact=second(self.s)),
                )
            elif "\0" in r["command"]:
                line = LINE_NUL.format(n=r["id"], label=label)
            else:
                line = LINE_FAILED.format(
                    n=r["id"],
                    label=label,
                    failure=_failure(r["failures"]),
                    time=fmt_ts(r["last_ts"] if r["last_ts"] is not None else r["ended_ts"], tz),
                )
            lines.append(line)
            self.db.execute("UPDATE watches SET told_ts=? WHERE id=?", (now, r["id"]))
        return lines


class Checks:
    """The runs of the watches' commands on the model's machine. `run(command, seconds, cancel)`
    runs one there (SshShell.run, through `shell_runner`); `allowed()` says whether runs may
    be made now (the harness's own view: no stop asked for, no PC switch, no emergency stop);
    `on_event` is called (from the thread that saw it) when a watch succeeded, so a wait of
    the loop ends at once."""

    def __init__(self, s: Settings, db_path: Path, run: Callable[..., ShellResult],
                 clock: Callable[[], float], log: Callable[[str], None] = lambda text: None,
                 on_event: Callable[[], None] = lambda: None,
                 allowed: Callable[[], bool] = lambda: True):
        self.s = s
        self.db_path = str(db_path)
        self._run = run
        self.clock = clock
        self.log = log
        self.on_event = on_event
        self._allowed = allowed

        self.disk_held: Callable[[], bool] = lambda: False



        self._cancel = WatchCancel(lambda: self.disk_held())
        self._done = threading.Event()
        self._lock = threading.Lock()


        self._running: dict[int | None, threading.Thread] = {}



        self._held: dict[int, float] = {}
        self._told_error = False



    @property
    def threaded(self) -> bool:
        with self._lock:
            return None in self._running

    def start(self) -> None:
        """Run the watches in a thread of their own from now on (while the harness runs)."""
        if self._done.is_set() or self.threaded:
            return
        scheduler = threading.Thread(target=self._loop, name="set_watch", daemon=True)
        self._start_thread(None, scheduler)

    def _start_thread(self, key: int | None, thread: threading.Thread) -> None:
        with self._lock:
            if self._done.is_set() or key in self._running:
                return
            self._running[key] = thread

        try:
            thread.start()
        except BaseException:
            with self._lock:
                if self._running.get(key) is thread:
                    del self._running[key]
            raise

    def stop(self, wait: float = STOP_WAIT_SECONDS) -> None:
        """No run begins from now on, ever, and every run in flight is ended at once (its
        program on the host is ended, which ends the ssh session; the command there is ended
        by the shutdown's act on the runs a stop cut off, Settings.stop_cut_runs, or by its
        own time limit). Waited for at most `wait` seconds in all: a run whose
        program does not end in time is left to end by itself (it is tied to the harness,
        and ends with it), and what it returns is not recorded."""
        deadline = time.monotonic() + wait
        self._done.set()
        self._cancel.set()
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self._lock.acquire(timeout=remaining):
            return
        try:
            threads = list(self._running.values())
        finally:
            self._lock.release()
        for t in threads:
            if t is not threading.current_thread() and t.is_alive():
                t.join(max(0.0, deadline - time.monotonic()))

    def allow(self, allowed: bool) -> None:
        """Whether runs may be made now (from the switches' watcher, every quarter second):
        not while the PC switch holds the model, during a stop of any kind or an emergency stop.
        Disallowed, a run in flight is ended at once and is made again once allowed."""
        if not allowed or self._done.is_set():
            self._cancel.set()
        elif self._cancel.is_set():


            self._cancel = WatchCancel(lambda: self.disk_held())
            if self._done.is_set():
                self._cancel.set()

    def may_run(self, cancel: threading.Event | None = None) -> bool:
        """Whether a run may begin now, or the outcome of one be recorded."""
        if cancel is None:
            cancel = self._cancel
        if cancel.is_set() or self._done.is_set():
            return False
        try:
            return bool(self._allowed()) and not cancel.is_set()
        except Exception:
            return False

    def _loop(self) -> None:
        while not self._done.is_set():
            if self.may_run():
                try:
                    self.run_due(threads=True)
                except Exception as e:
                    if not self._told_error:
                        self._told_error = True
                        _say(self.log, f"set_watch: the runs failed once: {type(e).__name__}: {e}")
            self._done.wait(TICK_SECONDS)



    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, isolation_level=None, timeout=60.0)
        db.row_factory = sqlite3.Row
        return db

    def run_due(self, threads: bool = False) -> bool:
        """Make the runs that are due, and end the watches that lapsed. `threads`: each run
        in a thread of its own (the thread's way: none holds up another); else one after
        another, here (the loop's way, where no thread was started). Returns whether any
        watch ended."""
        cancel = self._cancel
        if not self.may_run(cancel):
            return False
        db = self._connect()
        try:
            if self._outage(db):
                return False
            now = self.clock()
            rows = [dict(r) for r in db.execute(
                "SELECT * FROM watches WHERE ended_ts IS NULL ORDER BY id")]
            ended = False
            for r in rows:
                if not self.may_run(cancel):
                    break
                lapse = r["set_ts"] + self.s.watch_lifetime_seconds
                if now >= lapse:
                    ended |= self._end(db, r["id"], LAPSED, lapse)
                    continue
                if self.disk_held():
                    continue
                with self._lock:
                    if (
                        r["next_ts"] > now
                        or r["id"] in self._running
                        or self._held.get(r["id"], now) > now
                    ):
                        continue
                if threads:
                    t = threading.Thread(
                        target=self._one, args=(r, cancel), daemon=True, name=f"set_watch {r['id']}"
                    )
                    self._start_thread(r["id"], t)
                else:
                    ended |= self._one(r, cancel)
            return ended
        finally:
            db.close()

    @staticmethod
    def _outage(db: sqlite3.Connection) -> bool:
        """Whether the model is stopped for an outage (the model server not answering, the model's machine
        not reached): no run is made then (one would only fail), as during any stop."""
        return db.execute(_OUTAGE).fetchone() is not None

    def _end(self, db: sqlite3.Connection, n: int, how: str, at: float) -> bool:
        done = db.execute("UPDATE watches SET ended_ts=?, ended_how=? WHERE id=? AND ended_ts "
                          "IS NULL", (at, how, n)).rowcount
        if done:
            _say(self.log, f"set_watch: watch {n} ended: {how}")
        return bool(done)

    def _dispatch(
        self,
        db: sqlite3.Connection,
        n: int,
        cancel: threading.Event,
    ) -> _Dispatch | None:



        now = self.clock()
        if not self.may_run(cancel):
            return None
        rows = list(
            db.execute(
                "SELECT * FROM watches WHERE id=? AND ended_ts IS NULL AND next_ts<=? "
                f"AND set_ts + ? > ? AND NOT EXISTS ({_OUTAGE})",
                (n, now, self.s.watch_lifetime_seconds, now),
            )
        )
        if not rows:
            return None
        r = dict(rows[0])


        now = self.clock()
        due = r["next_ts"] <= now < r["set_ts"] + self.s.watch_lifetime_seconds
        if not due or not self.may_run(cancel) or self.disk_held():
            return None
        return r, now, self._sample(r, cancel)

    def _sample(self, r: dict, cancel: threading.Event) -> _Outcome:

        if "\0" in r["command"]:
            return "the command contains NUL"
        try:
            run = self._run


            options = {}
            if r["baseline"] is not None and "baseline" in inspect.signature(run).parameters:
                options["baseline"] = r["baseline"]
            result = run(r["command"], self.s.watch_run_seconds, cancel, **options)
        except Cancelled:
            raise
        except MachineUnreachable as e:
            return f"the model's machine could not be reached ({e})"
        except Exception as e:
            return f"{type(e).__name__}: {e}"
        if result.timed_out or result.timeout_unknown or result.exit_code is None:
            return "the command's completion was not confirmed"
        if result.held_open or result.output_incomplete:
            return "the command's output may be incomplete"
        return (
            _comparison(result, r["baseline"]) if r["event"] == CHANGES else (result.exit_code, "")
        )

    def _one(self, r: dict, cancel: threading.Event | None = None) -> bool:
        """One run of one watch, and its outcome written to its row alone (a row removed or
        ended meanwhile is left as it is). A run called off by a stop, or one that ends
        after runs stopped being allowed, leaves nothing: it is made again once runs are
        allowed. Returns whether the watch ended."""
        try:
            if cancel is None:
                cancel = self._cancel
            if self._done.is_set() or cancel.is_set():
                return False
            with closing(self._connect()) as db:
                dispatch = self._dispatch(db, r["id"], cancel)
                if dispatch is None:
                    return False
                try:
                    return self._record(db, dispatch, cancel)
                except Exception as e:

                    row, started, _ = dispatch
                    with self._lock:
                        self._held[row["id"]] = started + row["every_seconds"]
                    _say(
                        self.log,
                        f"set_watch: the outcome of a run of watch {row['id']} could not be "
                        f"written ({type(e).__name__}: {e}); it runs again at its next interval",
                    )
                    return False
        except Cancelled:
            return False
        except sqlite3.Error as e:
            _say(self.log, f"set_watch: watch {r['id']} could not be checked: {e}")
            return False
        finally:
            with self._lock:
                self._running.pop(r["id"], None)

    def _record(self, db: sqlite3.Connection, dispatch: _Dispatch, cancel: threading.Event) -> bool:
        r, started, outcome = dispatch
        if not self.may_run(cancel):
            _say(
                self.log,
                f"set_watch: a run of watch {r['id']} ended after the runs were "
                "stopped; its outcome is not recorded",
            )
            return False
        with db:
            now = self.clock()
            nxt = started + r["every_seconds"]
            db.execute("BEGIN IMMEDIATE")
            if not self.may_run(cancel):

                db.execute("ROLLBACK")
                return False
            if isinstance(outcome, str):
                failures = r["failures"] + 1
                if failures >= self.s.watch_failures or "\0" in r["command"]:
                    cur = db.execute(
                        "UPDATE watches SET failures=?, last_ts=?, ended_ts=?, ended_how=? "
                        "WHERE id=? AND ended_ts IS NULL",
                        (failures, started, now, FAILED, r["id"]),
                    )
                    how = FAILED
                else:
                    cur = db.execute(
                        "UPDATE watches SET failures=?, next_ts=? WHERE id=? AND ended_ts IS NULL",
                        (failures, nxt, r["id"]),
                    )
                    how = None
                said = (
                    f"set_watch: no usable result for watch {r['id']} "
                    f"({failures} in a row): {outcome}"
                )
            else:
                said = None
                code, digest = outcome
                fired = (
                    code == 0
                    if r["event"] == EXIT_0
                    else r["baseline"] is not None and digest != r["baseline"]
                )
                baseline = (
                    r["baseline"]
                    if r["baseline"] is not None
                    else (digest if r["event"] == CHANGES else None)
                )
                if fired:
                    cur = db.execute(
                        "UPDATE watches SET runs=runs+1, failures=0, last_ts=?, baseline=?, "
                        "ended_ts=?, ended_how=?, event_ts=? WHERE id=? AND ended_ts IS NULL",
                        (started, baseline, now, FIRED, started, r["id"]),
                    )
                    how = FIRED
                else:
                    cur = db.execute(
                        "UPDATE watches SET runs=runs+1, failures=0, last_ts=?, baseline=?, "
                        "next_ts=? WHERE id=? AND ended_ts IS NULL",
                        (started, baseline, nxt, r["id"]),
                    )
                    how = None
            if not self.may_run(cancel):
                db.execute("ROLLBACK")
                return False

        if said:
            _say(self.log, said)
        if cur.rowcount and how is not None:
            _say(self.log, f"set_watch: watch {r['id']} ended: {how}")
            if how == FIRED:
                self.on_event()
            return True
        return False


_RELAY = "bytes:relay:"
_DIRECT = "bytes:direct:"


def _comparison(result: ShellResult, baseline: str | None) -> _Outcome:


    mode = _RELAY if result.relayed else _DIRECT
    if baseline is not None:
        if not result.relayed and re.fullmatch("[0-9a-f]{64}", baseline):
            old = result.output.encode("utf-8", "replace")
            return result.exit_code, hashlib.sha256(old).hexdigest()
        if not re.fullmatch(mode + "[0-9a-f]{64}", baseline):
            return "the output could not be compared with the baseline"
    digest = result.output_sha256
    if digest is None:

        if result.dropped_bytes:
            return "the full output was unavailable"
        digest = hashlib.sha256(result.output.encode()).hexdigest()
    return result.exit_code, mode + digest


def shell_runner(shell: Shell, settings: Settings | None = None) -> Callable[..., ShellResult]:
    """`run(command, seconds, cancel)` for Checks. The model's shell uses the same ssh
    route as `shell`, including its relay for new lives. A shell that takes no
    `cancel` (a stand-in) is called without it."""
    takes = "cancel" in inspect.signature(shell.run).parameters


    runs = getattr(shell, "ledger", None)

    def run(command: str, seconds: float, cancel: threading.Event, *, baseline=None) -> ShellResult:
        if not takes:
            return shell.run(command, seconds)


        relay = (
            baseline.startswith(_RELAY)
            if baseline is not None
            else settings and settings.shell_relay and second(settings)
        )
        options = {"relay": True} if relay and getattr(shell, "takes_relay", False) else {}
        with runs.labelled("watch") if runs is not None else nullcontext():
            return shell.run(command, seconds, cancel=cancel, **options)

    return run


def attach(h, shell: Shell) -> None:
    """Give a built life set_watch (Settings.set_watch, with the model's machine's shell): the tool,
    registered after every other so the list before it is unchanged; pause's description
    with a watch among what ends it; the runs (h.watch_checks) and the watches (h.watches)."""
    s = h.s
    toolbox: ToolBox = h.toolbox
    watches = Watches(s, h.db, h.clock, log=h._log)

    toolbox.register(definition(toolbox.s, toolbox.message_ends_waits()),
                     lambda i, ctx: watches.handle(i, ctx, toolbox.calling))
    toolbox.describe("pause", pause_description(toolbox._defs["pause"]["description"]))
    h.watches = watches
    checks = Checks(
        s,
        s.db_path,
        shell_runner(shell, s),
        h.clock,
        log=h._log,
        on_event=h.switched.set,
        allowed=h._watches_allowed,
    )
    checks.disk_held = lambda: getattr(getattr(h, "pressure", None), "held_since", None) is not None
    h.watch_checks = checks





def owner_lines(db: sqlite3.Connection, s: Settings, now: float) -> list[str]:
    """What `owner … status` says of the model's watches: how many are set, each with its label,
    command, interval and last run; and a success not told to the model yet. [] when the life has
    no table of them (the tool was never given)."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='watches'"
                  ).fetchone() is None:
        return []
    tz = s.shown_timezone
    rows = db.execute("SELECT id, label, command, every_seconds, event, set_ts, last_ts, "
                      "failures FROM watches WHERE ended_ts IS NULL ORDER BY id").fetchall()
    lines = [f"The model's watches (set_watch): {len(rows)} set"
             + ("" if s.set_watch else "; the setting set_watch is off, so none is run")]
    for r in rows:
        n, label, command, every, event, set_ts, last_ts, failures = tuple(r)
        last = _last_result(last_ts, failures, tz)
        lines.append(f"  watch {n} {echo(label, 90)}: every {_every(every)}, event {echo(event)}; "
                     f"set {fmt_ts(set_ts, tz)}; {last}; command {echo(command, 200)}")
    untold = db.execute("SELECT id FROM watches WHERE ended_how=? AND told_ts IS NULL "
                        "ORDER BY id", (FIRED,)).fetchall()
    if untold:
        lines.append(f"  succeeded, not told to the model yet: "
                     f"{', '.join(f'watch {r[0]}' for r in untold)}")
    return lines
