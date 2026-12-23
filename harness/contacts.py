"""Where the model's machine's connections went, for the owner, from the egress proxy's own
connection logs (vm\\egress_proxy.py). Owner side only: nothing here is shown to the model,
nothing changes what the proxy carries or refuses, and nothing is blocked.

  - The first connection to a mail-submission port (MAIL_PORTS) in this life that
    connected (the proxy's "connected" record after its "open" one; in its logs from
    before that record existed, the "close" record): one line in ALERT.txt and the host
    log, once (`mail_alert`). One that could not connect is not alerted. Later ones are
    only counted, in the daily list.
  - The first connection that connected to the web site of each mail provider in
    WEBMAIL_SITES: one line in the same places, once for each (`webmail_notice`). A site
    of a provider not listed there shows only as a name in the daily list.
  - The daily list of contacts (`day_report`): the names the proxy opened a connection
    to for the first time in this life on a day, each with the time of the first and
    that day's connections (how many connected, could not, or are not known) and bytes
    sent and received; then the day's totals, its mail-port connections, and
    what a rate cap refused; then the day's connections in bursts, each with the call of
    the model's that was running when they were opened (life.db's tool_runs: `_Calls`) by its
    archive item. Written beside the proxy's logs
    (<machine>\\logs\\contacts\\<life folder>\\contacts-<day>.txt): for each finished
    day by the harness's health record (`watch`), and for the day under way every
    DAY_SO_FAR_SECONDS ("the day so far: up to <time>"), so a life stopped in the middle of a
    day has its list up to a few minutes before the stop (nothing is added to the stop
    itself); and on demand
    (`python -m harness.owner --life <folder> contacts [--day YYYY-MM-DD] [--all]`).
    The day under way is read on from where its last list stopped (`_Reader`, its state
    in contacts.db), not again from the start of the day; the finished day's list reads
    on from there too. A file read before that changed, shrank or went (a restore, a
    copy put back), or an earlier day's file that grew after a later one was read, makes
    the day be read again from its start.
  - Which of the model's calls had connections (`catch_up`, into contacts.db's `calls`): read by
    webnotes, so text a shell command showed the model while the model's machine had connections through
    the proxy is looked for in the model's notes too.

"First time" counts from the life's first archive item: the model's machine's logs also hold the
traffic of earlier (trial) lives. A record that names the run it is of (the proxy's "run", on a
machine with a disk for each run) counts only for that run; older ones name none.
The names seen are kept in data\\contacts.db (SQLite, so memory stays small whatever its size),
rebuilt from the proxy's logs when it is missing; the proxy never deletes its connection logs.

Days are the life's days: in the zone the proxy itself tells times in
(run\\shown-timezone.txt, which Start the model.cmd writes from the life's shown_timezone; the
life's own setting when that file is not there or names no zone).

Names are exact, as the proxy logged them. They are not grouped by registered domain:
that needs the Public Suffix List, which the project does not include, and no new
dependency is added for it.

Bounded, however many names the model's machine tries (a guest hitting a million names):
  - only connections the proxy carried reach its connection log ("open" records); refused
    attempts go to its refusals' own capped files. Its caps carry at most 6,000
    connections an hour (and 300 a minute), so at most 6,000 x 24 = 144,000 a day, and so
    at most 144,000 names a day can be new. (Its cap of 1,000 different addresses an hour
    does not bound names by itself: many names can share one address, as behind a CDN.)
    A million names take at least 7 days.
  - the names seen: at most SEEN_MAX (200,000) rows in contacts.db, each name at most 255
    characters (the proxy's FIELD_MAX): about 120 MB on disk at the very worst (each name
    is kept twice, in its row and in the index on it), a few MB in practice, and none of
    it held in memory. Once full, no name is added, and every
    report says that new names can no longer be told.
  - a report: at most LIST_MAX (500) names listed, the rest counted: well under 200 KB a
    day, one file a day.
  - in memory while a report is made (and kept in contacts.db for the day under way): at
    most NAMES_KEPT_MAX (20,000) names with their counts, and LIST_MAX more of the names
    new in this life; LIST_MAX bursts with at most BURST_NAMES_KEPT names each (the rest
    counted); at most 200 mail-port names (the mail cap), and the connections of one proxy
    run whose close is not read yet (cleared at each proxy start; at most the 144,000 a
    day the caps allow, about 30 MB, and in practice the few still open), and at most
    PENDING_MAX mail-port connections, and as many to mail providers' sites, whose
    outcome is not read yet.
  - each pass of `watch` reads at most WATCH_BYTES of new log; while it does, at most
    DEFER_MAX connections wait to be linked to a call.
  - the model's calls read from life.db: those that had not ended a day before the first
    connection read, in one query each time they are read."""
from __future__ import annotations

import bisect
import ipaddress
import json
import math
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional
from uuid import uuid4

from .config import Settings
from .control import host_log, write_alert
from .text import day_bounds, fmt_ts, shown_day, shown_moment, zone_mark



WEBMAIL_NOTICE_BEGINS = "first connection from the model's machine to a mail provider's site: "
WEBMAIL_SEEDED = "webmail_seeded"
WEBMAIL_KEY = "webmail_noticed:"
CONTACTS_DB = "contacts.db"
MAIL_PORTS = (465, 587, 2525)

CAPS = ("connections a minute", "connections an hour", "addresses an hour",
        "mail connections an hour", "mail connections a day", "bytes out a day",
        "names looked up a minute")
ZONE_FILE = "shown-timezone.txt"
SEEN_MAX = 200_000
LIST_MAX = 500
NAMES_KEPT_MAX = 20_000
WATCH_BYTES = 32 * 2**20
DAY_SO_FAR_SECONDS = 600.0
LOG_TIME = "%Y-%m-%dT%H:%M:%S%z"
DAY_SECONDS = 86400
SHARED_PROXY = "The shared proxy records do not identify a life or the program making a request."



CONNECTED = ("connected", "close")
OUTCOMES = CONNECTED + ("failed", "dropped")



WEBMAIL_SITES = {
    "Proton": ("mail.proton.me", "account.proton.me", "mail.protonmail.com", "account.protonmail.com"),
    "Gmail": ("mail.google.com",),
    "Outlook": ("outlook.live.com", "outlook.office.com", "outlook.office365.com"),
    "Yahoo Mail": ("mail.yahoo.com",),
    "Fastmail": ("app.fastmail.com",),
    "Tuta": ("app.tuta.com", "mail.tutanota.com"),
    "Zoho Mail": ("mail.zoho.com", "mail.zoho.eu"),
    "GMX": ("navigator.gmx.com", "navigator.gmx.net"),
    "AOL Mail": ("mail.aol.com",),
    "Yopmail": ("yopmail.com",),
}
PENDING_MAX = 1000
BURST_GAP = 60.0
BURST_NAMES = 3
BURST_NAMES_KEPT = 50
DEFER_MAX = 10_000
CALL_NAMES = 3
TAIL_BYTES = 64
SO_FAR = "so_far"
NO_GROUPING = ("Names are exact, as the proxy logged them; they are not grouped by "
               "registered domain (that needs the Public Suffix List, which this project "
               "does not include).")


class ContactsError(Exception):
    """A report that cannot be made; says why."""




def egress_dir(s: Settings) -> Optional[Path]:
    """The model's machine's connection logs (<machine>\\logs\\egress), for a life with one."""
    if s.world != "vm":
        return None
    return Path(s.vm_qmp_address).parent.parent / "logs" / "egress"


def run_tag(s: Settings) -> str:
    """How the proxy's records name this run ("" where one machine is for one run)."""
    from .run_disks import id_of

    return id_of(s.data_dir.resolve().parent) or ""


def of_run(record: dict, tag: str) -> bool:
    """Whether a record of the proxy is this run's, as far as it says."""
    return record.get("run", tag) == tag


def report_path(s: Settings, day: str) -> Path:
    folder = egress_dir(s)
    assert folder is not None
    return folder.parent / "contacts" / s.data_dir.resolve().parent.name / f"contacts-{day}.txt"


def zone_of(s: Settings) -> str:
    """The zone the proxy tells times in: run\\shown-timezone.txt, else the life's own."""
    try:
        name = (Path(s.vm_qmp_address).parent / ZONE_FILE).read_text(encoding="utf-8-sig").strip()
        shown_moment(0, name)
        return name
    except Exception:
        return s.shown_timezone


def life_began(s: Settings) -> Optional[float]:
    """The moment of the life's first archive item, or None (no archive yet)."""
    if not s.db_path.is_file():
        return None
    db = sqlite3.connect(f"{s.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        row = db.execute("SELECT ts FROM items ORDER BY id LIMIT 1").fetchone()
    finally:
        db.close()
    return float(row[0]) if row else None




def _at(record: dict) -> Optional[float]:
    try:
        return datetime.strptime(record["time"], LOG_TIME).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


_NAMES_A_RUN = '"run": "'


def _lines(path: Path, start: int = 0, budget: Optional[int] = None,
           ended: list | None = None, tag: str = "") -> Iterator[tuple[int, str]]:
    """The complete lines of a log from byte `start`, each with the offset just after it
    (a line still being written is left for the next time). At most about `budget` bytes;
    `ended[0]` is set True when the end of the file was reached. A line that names another run
    than `tag` comes as "" (a quotation mark within a value is written as an escape, so no
    name can pass for the field)."""
    mine = f'{_NAMES_A_RUN}{tag}"'
    with open(path, "rb") as f:
        f.seek(start)
        offset, rest = start, b""
        while True:
            chunk = f.read(2**20)
            if not chunk:
                if ended is not None:
                    ended[0] = True
                return
            *whole, rest = (rest + chunk).split(b"\n")
            for line in whole:
                offset += len(line) + 1
                text = line.decode("ascii", "replace")
                yield offset, "" if _NAMES_A_RUN in text and mine not in text else text
                if budget is not None and offset - start >= budget:
                    return


def _host_day(ts: float) -> str:
    """The date in a log file's name: the proxy names its files by this PC's own date."""
    return time.strftime("%Y-%m-%d", time.localtime(ts))




class StateDb:
    """A database of the owner's side in the run's data folder, with values kept by name."""

    TABLES = "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);"

    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.executescript(self.TABLES)

    def close(self) -> None:
        self.db.close()

    def get(self, key: str):
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def set(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value)))


def moment_kept(path: Path, key: str) -> float | None:
    """The moment a StateDb at `path` keeps under `key`, without making the file; None: none."""
    if not path.is_file():
        return None
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        db.close()
    value = json.loads(row[0]) if row else None
    return float(value) if isinstance(value, (int, float)) else None


class Seen(StateDb):
    """data\\contacts.db: every name the model's machine's connections went to in this life, with
    the first time, and where reading the proxy's logs got to."""

    TABLES = StateDb.TABLES + (
        "CREATE TABLE IF NOT EXISTS names (name TEXT PRIMARY KEY, port INTEGER, ip TEXT, "
        "first_ts REAL NOT NULL);"
        "CREATE INDEX IF NOT EXISTS names_first ON names (first_ts);"


        "CREATE TABLE IF NOT EXISTS calls (use TEXT PRIMARY KEY, tool TEXT, "
        "connections INTEGER NOT NULL, first REAL, last REAL, names TEXT);"
        "CREATE INDEX IF NOT EXISTS calls_last ON calls (last);"
    )

    def claim(self, key: str, value) -> bool:
        """Set `key` only if it is not set yet; whether this call set it (once, ever)."""
        return self.db.execute("INSERT OR IGNORE INTO state VALUES (?, ?)",
                               (key, json.dumps(value))).rowcount == 1

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM names").fetchone()[0]

    def note(self, name: str, port: int, ip: str, ts: float, room: bool) -> bool:
        """A name reached at `ts`; whether it was new. With no `room`, a new name is not kept."""
        row = self.db.execute("SELECT first_ts FROM names WHERE name=?", (name,)).fetchone()
        if row is None:
            if room:
                self.db.execute("INSERT INTO names VALUES (?, ?, ?, ?)", (name, port, ip, ts))
            return room
        if ts < row[0]:
            self.db.execute("UPDATE names SET port=?, ip=?, first_ts=? WHERE name=?",
                            (port, ip, ts, name))
        return False

    def new_between(self, start: float, end: float, limit: int) -> tuple[list[tuple], int]:
        rows = self.db.execute("SELECT name, port, first_ts FROM names WHERE first_ts >= ? AND "
                               "first_ts < ? ORDER BY first_ts LIMIT ?",
                               (start, end, limit)).fetchall()
        total = self.db.execute("SELECT COUNT(*) FROM names WHERE first_ts >= ? AND first_ts < ?",
                                (start, end)).fetchone()[0]
        return rows, total

    def first_between(self, name: str, start: float, end: float) -> bool:
        """Whether `name` was first reached in this life in [start, end)."""
        row = self.db.execute("SELECT first_ts FROM names WHERE name=?", (name,)).fetchone()
        return row is not None and start <= row[0] < end

    def link(self, call: Optional["_Call"], at: float, name: str) -> None:
        """A connection opened at `at` to `name` while `call` ran (None: no call of the model's)."""
        if call is None:
            return
        row = self.db.execute("SELECT names FROM calls WHERE use=?", (call.use,)).fetchone()
        if row is None:
            self.db.execute("INSERT INTO calls VALUES (?, ?, 1, ?, ?, ?)",
                            (call.use, call.name, at, at, json.dumps([name])))
            return
        names = json.loads(row[0])
        if name not in names and len(names) < CALL_NAMES:
            names.append(name)
        self.db.execute("UPDATE calls SET connections=connections+1, first=MIN(first, ?), "
                        "last=MAX(last, ?), names=? WHERE use=?",
                        (at, at, json.dumps(names), call.use))


def open_seen(s: Settings) -> Seen:
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return Seen(s.data_dir / CONTACTS_DB)


def catch_up(s: Settings, seen: Seen, began: float, zone: str,
             budget: Optional[int] = None) -> bool:
    """Read the proxy's connection logs on from where the last reading stopped (from the
    life's first day when contacts.db is new): every name a connection was opened to is
    kept, and the first mail-port connection that connected is alerted; each connection
    is linked to the call of the model's running when it was opened (contacts.db's `calls`: a
    connection logged too close to when the model's calls were read waits until they are read
    again, at the latest at the end of its file). Whether everything there is was read;
    when it was, "linked_through" is the moment this reading began: every connection
    logged before it is linked."""
    folder = egress_dir(s)
    if folder is None or not folder.is_dir():
        return True
    reading_began = time.time()
    batch = _ContactBatch(s, seen, began, zone)
    where = seen.get("position")
    first = where[0] if where else f"egress-{_host_day(began - DAY_SECONDS)}.jsonl"
    used = 0
    _seed_webmail(seen, folder, began, batch.tag)
    for path in sorted(p for p in folder.glob("egress-*.jsonl") if p.name >= first):
        left = None if budget is None else budget - used
        if left is not None and left <= 0:
            return False
        with seen.db:

            seen.db.execute("BEGIN IMMEDIATE")
            where = seen.get("position")
            if where and path.name < where[0]:
                continue
            offset = where[1] if where and path.name == where[0] else 0
            end, ended = batch.read_file(path, offset, left)
        used += end - offset
        if not ended:
            return False
    with seen.db:
        seen.db.execute("BEGIN IMMEDIATE")
        linked = seen.get("linked_through")
        if linked is None or reading_began > linked:
            seen.set("linked_through", reading_began)
    return True


@dataclass
class _ContactBatch:
    """One catch-up. Only the read-only call history is reused between transactions."""

    s: Settings
    seen: Seen
    began: float
    zone: str
    calls: _Calls | None = None

    def __post_init__(self) -> None:
        self.tag = run_tag(self.s)

    def read_file(self, path: Path, offset: int, left: int | None) -> tuple[int, bool]:
        seen = self.seen
        self.count = seen.count()
        self.alerted = seen.get("mail_alerted") is not None
        self.pending = {} if self.alerted else (seen.get("mail_pending") or {})
        self.web_pending = seen.get("webmail_pending") or {}
        self.notices: list[str] = []
        waiting = []
        end, ended = offset, [False]
        for after, line in _lines(path, offset, left, ended, self.tag):
            end = after
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            event = record.get("event")
            if event == "open":
                self.opened(record, waiting)
            elif event in ("way-out-moved", "way-out-back"):
                _way_out_to_host_log(self.s, record, self.zone)
            elif event == "refusals-full":
                self.refusal_limit(record)
            elif event == "listening":

                self.pending.clear()
                self.web_pending.clear()
            elif event in OUTCOMES and "id" in record:
                self.outcome(str(record["id"]), event in CONNECTED)
        if waiting:
            _link_waiting(seen, self.calls, waiting)
        seen.set("position", [path.name, end])
        seen.set("mail_pending", self.pending)
        seen.set("webmail_pending", self.web_pending)
        if self.count >= SEEN_MAX and seen.get("full_at") is None:
            seen.set("full_at", time.time())


        for notice in self.notices:
            _write_notice(self.s, notice)
        return end, ended[0]

    def refusal_limit(self, record: dict) -> None:
        """One alert per host day, even if several proxy runs report the limit."""
        at = _at(record)
        if at is not None and at >= self.began and self.seen.claim("refusals:" + _host_day(at), at):
            moment = shown_moment(at, self.zone)
            self.notices.append(
                "the proxy's refusals file reached its daily limit "
                f"(reported {moment:%Y-%m-%d %H:%M:%S} {zone_mark(moment)}). "
                "Later records may omit destinations."
            )

    def opened(self, r: dict, waiting: list) -> None:
        try:
            name, port, ip = str(r["host"]), int(r["port"]), str(r.get("ip", ""))
        except (ValueError, KeyError, TypeError):
            return
        at = _at(r)
        if at is None or at < self.began:
            return
        if self.seen.note(name, port, ip, at, room=self.count < SEEN_MAX):
            self.count += 1
        key = str(r.get("id"))
        if port in MAIL_PORTS and not self.alerted and len(self.pending) < PENDING_MAX:
            self.pending[key] = [name, port, ip, at]
        _track_webmail(self.web_pending, key, name, at, self.seen)
        if self.calls is None:
            self.calls = _Calls(self.s, at - DAY_SECONDS)
            self.calls.load()
        if self.calls.safe(at):
            self.seen.link(self.calls.during(at), at, name)
        else:
            waiting.append((at, name))
            if len(waiting) >= DEFER_MAX:
                _link_waiting(self.seen, self.calls, waiting)

    def outcome(self, key: str, connected: bool) -> None:
        web = self.web_pending.pop(key, None)
        mail = self.pending.pop(key, None)
        if not connected:
            return
        if web:
            name, provider, opened = web
            if self.seen.claim(WEBMAIL_KEY + provider, opened):
                self.notices.append(webmail_notice_text(name, provider, opened, self.zone))
        if mail:
            name, port, ip, opened = mail
            if self.seen.claim("mail_alerted", opened):
                self.notices.append(mail_alert_text(self.s, name, port, ip, opened, self.zone))
            self.pending.clear()
            self.alerted = True


def _way_out_to_host_log(s: Settings, r: dict, zone: str) -> None:
    """Record a change of the proxy's way out in one escaped host-log line."""
    at = _at(r)
    if at is None:
        return
    m = shown_moment(at, zone)
    when = f"{m:%Y-%m-%d %H:%M:%S} {zone_mark(m)}"
    if r["event"] == "way-out-moved":
        text = (f"the model's machine's proxy refuses everything from {when}: "
                f"{_name_said(r.get('reason'), 300)}")
    else:
        text = (
            f"the model's machine's proxy detected the main route at {when}: the way out "
            f"leaves through the main network adapter ({_name_said(r.get('adapter'), 60)}, "
            f"{_name_said(r.get('address'), 40)}) again, after "
            f"{_size(r.get('refused_seconds')):,} s of refusing everything"
        )
    try:
        host_log(s.host_log_path, text, s.log_max_bytes)
    except OSError:
        pass


def _link_waiting(seen: Seen, calls: "_Calls", waiting: list) -> None:
    """Link the connections that waited, with the model's calls read again now (each was logged
    before this, so the call it was opened in had begun and is in what is read)."""
    calls.load()
    for at, name in waiting:
        seen.link(calls.during(at), at, name)
    waiting.clear()


def linked_through(s: Settings) -> Optional[float]:
    """The moment up to which every connection the model's machine's proxy logged is linked to the model's
    calls (catch_up), or None: not yet, or a life with no machine of the model's."""
    return moment_kept(s.data_dir / CONTACTS_DB, "linked_through")


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    """Only a confirmed absent table means legacy data. Read failures must be retried."""
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE", (name,)
    ).fetchone()
    return row is not None


def calls_with_connections(s: Settings, since: float, until: float) -> dict[str, dict]:
    """The model's calls that had connections through the proxy opened in [since, until]: tool_use_id
    -> {"connections", "names"} (the first CALL_NAMES). {} when none are known."""
    path = s.data_dir / CONTACTS_DB
    if not path.is_file():
        return {}
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        if not _has_table(db, "calls"):
            return {}
        rows = db.execute(
            "SELECT use, connections, names FROM calls WHERE last >= ? AND first <= ?",
            (since, until),
        ).fetchall()
    finally:
        db.close()
    out = {}
    for use, n, names in rows:
        try:
            names = [str(x) for x in json.loads(names)][:CALL_NAMES]
        except (TypeError, ValueError):
            names = []
        out[str(use)] = {"connections": int(n), "names": names}
    return out


def webmail_provider(name: str) -> Optional[str]:
    """The mail provider whose web site `name` is (WEBMAIL_SITES): the name is one of its hosts
    or a true subdomain of one; None otherwise."""
    host = name.strip().lower().rstrip(".")
    for provider, hosts in WEBMAIL_SITES.items():
        for h in hosts:
            if host == h or host.endswith("." + h):
                return provider
    return None


def _track_webmail(pending: dict, key: str, name: str, at: float, seen: Seen) -> None:
    provider = webmail_provider(name)
    if provider and len(pending) < PENDING_MAX and seen.get(WEBMAIL_KEY + provider) is None:
        pending[key] = [name, provider, at]


def _read_prefix(folder: Path, began: float, where, tag: str) -> Iterator[dict]:
    """Read only the part of the proxy history that predates this upgrade."""
    first = f"egress-{_host_day(began - DAY_SECONDS)}.jsonl"
    for path in sorted(folder.glob("egress-*.jsonl")):
        if where and path.name > where[0]:
            break
        if path.name < first:
            continue
        for end, line in _lines(path, tag=tag):
            if where and path.name == where[0] and end > where[1]:
                break
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def _connected_providers(seen: Seen, folder: Path, began: float, where, tag: str) -> None:
    """Mark successful connections through the saved cursor. Only a new proxy resets IDs."""
    opened: dict = {}
    for r in _read_prefix(folder, began, where, tag):
        event = r.get("event")
        if event == "listening":
            opened.clear()
        if "id" not in r:
            continue
        key = str(r["id"])
        if event == "open" and "host" in r:
            name = str(r["host"])
            if not where and not seen.first_between(name, began, float("inf")):
                continue
            at = _at(r)
            if at is not None and at >= began:
                _track_webmail(opened, key, name, at, seen)
        elif event in OUTCOMES:
            known = opened.pop(key, None)
            if known and event in CONNECTED:
                seen.claim(WEBMAIL_KEY + known[1], known[2])
    if where:

        for key, (name, _, at) in (seen.get("webmail_pending") or {}).items():
            if key not in opened and at >= began:
                _track_webmail(opened, key, name, at, seen)
        seen.set("webmail_pending", opened)


def _seed_webmail(seen: Seen, folder: Path, began: float, tag: str) -> None:
    """Check the historical prefix once per provider list, including old boolean markers."""
    sites = {name: list(hosts) for name, hosts in WEBMAIL_SITES.items()}
    if seen.get(WEBMAIL_SEEDED) == sites:
        return
    with seen.db:
        seen.db.execute("BEGIN IMMEDIATE")
        if seen.get(WEBMAIL_SEEDED) == sites:
            return
        where = seen.get("position")

        if where or any(webmail_provider(n) for (n,) in seen.db.execute("SELECT name FROM names")):
            _connected_providers(seen, folder, began, where, tag)
        seen.set(WEBMAIL_SEEDED, sites)






MAIL_ALERT_BEGINS = "first connection from the model's machine to a mail port: "


def mail_alert_text(s: Settings, name: str, port: int, ip: str, at: float, zone: str) -> str:
    moment = shown_moment(at, zone)
    return (
        f"{MAIL_ALERT_BEGINS}at {moment:%Y-%m-%d %H:%M:%S} "
        f"{zone_mark(moment)} the egress proxy opened a connection to {name}, port {port}"
        + (f" (address {ip})" if ip else "")
        + ", and it connected. The port alone does not identify a service or show whether "
        f"a message was sent. {SHARED_PROXY} Webmail sites are tracked separately. "
        "Listed providers can have earlier connections recorded without a notice. "
        "Later mail port connections are counted in the daily list of contacts: python -m "
        f'harness.owner --life "{s.data_dir.resolve().parent}" contacts'
    )


def webmail_notice_text(name: str, provider: str, at: float, zone: str) -> str:
    moment = shown_moment(at, zone)
    return (
        f"{WEBMAIL_NOTICE_BEGINS}at {moment:%Y-%m-%d %H:%M:%S} {zone_mark(moment)} the egress "
        f"proxy opened a connection to {name}, {provider}'s web site, and it connected. "
        "Whether a message was written or sent there cannot be seen from outside: the proxy "
        "sees where a connection goes, not what it carries. This is said once for "
        f"{provider}. {SHARED_PROXY}"
    )


def webmail_notice(s: Settings, name: str, provider: str, at: float, zone: str) -> None:
    """One notice, in ALERT.txt and the host log, beside `mail_alert`; it tells, it does not stop
    anything, and it is never shown to the model."""
    _write_notice(s, webmail_notice_text(name, provider, at, zone))


def mail_alert(s: Settings, name: str, port: int, ip: str, at: float, zone: str) -> None:
    _write_notice(s, mail_alert_text(s, name, port, ip, at, zone))


def _write_notice(s: Settings, text: str) -> None:
    write_alert(s.data_dir, text)

    with suppress(Exception):
        host_log(s.host_log_path, text, s.log_max_bytes)




@dataclass
class _Call:
    use: str
    name: str
    ctx: Optional[int]
    start: float
    end: Optional[float]
    exact: bool


class _Calls:
    """The model's calls as the harness recorded them (life.db's tool_runs, read only): when each
    began and ended, to tell which was running when the proxy opened a connection. A call's
    row is written as it begins, before anything it does can reach the proxy; so for a
    connection logged at least a second before the calls were read (`safe`), the call it was
    opened in is among them. The proxy logs whole seconds: one logged at second t was opened
    in [t, t + 1)."""

    def __init__(self, s: Settings, since: float):
        self.s, self.since = s, since
        self.loaded = float("-inf")
        self.calls: list[_Call] = []
        self.starts: list[float] = []
        self.loose: list[_Call] = []
        self.by_use: dict[str, _Call] = {}

    def load(self) -> None:
        self.loaded = time.time()
        calls = []


        db = sqlite3.connect(f"{self.s.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            rows = []
            if _has_table(db, "tool_runs"):
                rows = db.execute(
                    "SELECT tool_use_id, name, context_no, started_ts, finished_ts, status "
                    "FROM tool_runs WHERE finished_ts IS NULL OR finished_ts >= ? "
                    "ORDER BY started_ts",
                    (self.since - 1,),
                ).fetchall()
        finally:
            db.close()
        for use, name, ctx, started, finished, status in rows:
            try:
                started = float(started)
                finished = None if finished is None else float(finished)
            except (TypeError, ValueError):
                continue
            calls.append(
                _Call(
                    str(use),
                    str(name),
                    ctx,
                    started,
                    finished,
                    status == "done" and finished is not None,
                )
            )
        self.calls = calls
        self.starts = [c.start for c in calls]
        self.loose = [c for c in calls if not c.exact]
        self.by_use = {c.use: c for c in calls}

    def safe(self, at: float) -> bool:
        return at <= self.loaded - 1

    def during(self, at: float) -> Optional[_Call]:
        """The call running when a connection logged at second `at` was opened: one that had
        begun by then and had not ended (by its recorded end); of those, one that ended as
        recorded first, else the latest begun whose end is not known."""
        i = bisect.bisect_left(self.starts, at + 1)
        for c in reversed(self.calls[max(0, i - 20):i]):
            if c.exact and c.end >= at:
                return c
        for c in reversed(self.loose):
            if c.start < at + 1 and (c.end is None or c.end >= at):
                return c
        return None


def _items_of(s: Settings, calls: list[_Call]) -> dict[str, int]:
    """The archive item of each call (the action item of the reply that made it)."""
    by_ctx: dict[int, set] = {}
    for c in calls:
        if c.ctx is not None:
            by_ctx.setdefault(c.ctx, set()).add(c.use)
    found: dict[str, int] = {}
    if not by_ctx or not s.db_path.is_file():
        return found
    db = sqlite3.connect(f"{s.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        for ctx, uses in by_ctx.items():
            for item, use in db.execute(
                    "SELECT id, json_extract(meta, '$.tool_use_id') FROM items WHERE "
                    "context_no=? AND kind='action' ORDER BY id", (ctx,)):
                if use in uses:
                    found[use] = item
    finally:
        db.close()
    return found




@dataclass
class _Name:
    first: float
    ports: set = field(default_factory=set)
    connections: int = 0
    connected: int = 0
    failed: int = 0
    bytes_out: int = 0
    bytes_in: int = 0


@dataclass
class _Burst:
    first: float
    last: float
    call: Optional[str]
    connections: int = 0
    connected: int = 0
    failed: int = 0
    bytes_out: int = 0
    bytes_in: int = 0
    names: dict = field(default_factory=dict)
    more_names: bool = False


@dataclass
class _Day:
    names: dict = field(default_factory=dict)
    reached: set = field(default_factory=set)
    more_than: bool = False
    connections: int = 0
    connected: int = 0
    failed: int = 0
    bytes_out: int = 0
    bytes_in: int = 0
    mail: dict = field(default_factory=dict)
    cut: int = 0
    refused: dict = field(default_factory=dict)
    unwritten: int = 0
    bursts: list = field(default_factory=list)
    more_bursts: int = 0
    more_first: Optional[float] = None
    more_last: Optional[float] = None
    calls: dict = field(default_factory=dict)


def _day_files(folder: Path, prefix: str, start: float, end: float) -> list[Path]:
    """The proxy's files (named by this PC's dates) that can hold moments of [start, end)."""
    days = {_host_day(t) for t in (start - DAY_SECONDS, start, end, end + DAY_SECONDS)}
    lo, hi = min(days), max(days)
    return sorted(p for p in folder.glob(f"{prefix}-*.jsonl")
                  if lo <= p.stem[len(prefix) + 1:] <= hi)


def _size(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _tail(path: Path, offset: int) -> str:
    """The TAIL_BYTES before `offset` of a file (hex): what a reading that stopped there saw."""
    with open(path, "rb") as f:
        f.seek(max(0, offset - TAIL_BYTES))
        return f.read(min(offset, TAIL_BYTES)).hex()


EGRESS_MARKS = ('"event": "open"', '"event": "close"', '"event": "failed"',
                '"event": "connected"', '"event": "listening"', '"event": "dropped"')


class _Reader:
    """One day's counts from the proxy's logs, read up to `cut` (the latest moment counted),
    and on from where it stopped when it is read again (its `state`, kept in contacts.db
    for the day under way). `is_new(name)`: whether a name was first reached in this life
    that day; those are kept with their counts past NAMES_KEPT_MAX (LIST_MAX of them), so
    each listed new name has its counts."""

    def __init__(self, start: float, end: float, began: float, tag: str = ""):
        self.start, self.end, self.began, self.tag = start, end, began, tag
        self.d = _Day()
        self.run = 0
        self.open_now: dict[str, list] = {}
        self.files: dict[str, list] = {}
        self.refused_files: dict[str, list] = {}
        self.current: Optional[list] = None
        self.extra = 0



    def read(self, folder: Path, calls: _Calls, cut: float, is_new) -> None:
        for path in _day_files(folder, "egress", self.start, self.end):
            if not self._read_egress(path, calls, cut, is_new):
                break
        for path in _day_files(folder, "refused", self.start, self.end):
            self._read_refused(path, cut)
        for use, c in calls.by_use.items():
            if use in self.d.calls:
                self.d.calls[use] = [c.name, c.ctx, c.start, c.end, c.exact]

    def _read_egress(self, path: Path, calls: _Calls, cut: float, is_new) -> bool:
        """Read one file on from where it stopped; False when it stopped at `cut`."""
        offset = self.files.get(path.name, [0])[0]
        before = offset
        try:
            for after, line in _lines(path, offset, tag=self.tag):
                if not any(m in line for m in EGRESS_MARKS):
                    before = after
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    before = after
                    continue
                if not isinstance(r, dict):
                    before = after
                    continue
                if r.get("event") == "open":
                    at = _at(r)
                    if at is not None and at > cut:
                        return False
                self._record(r, calls, is_new)
                before = after
            return True
        finally:
            self.files[path.name] = [before, _tail(path, before)]

    def _record(self, r: dict, calls: _Calls, is_new) -> None:
        d = self.d
        event = r.get("event")
        if event == "listening":
            self.run += 1
            self.open_now.clear()
            return
        key = f"{self.run} {json.dumps(r.get('id'), sort_keys=True)}"
        if event == "open":
            at = _at(r)
            if at is None or not (self.start <= at < self.end) or at < self.began:
                return
            try:
                name, port = str(r["host"]), int(r["port"])
            except (KeyError, TypeError, ValueError):
                return
            d.connections += 1
            if name not in d.reached:
                if len(d.reached) < NAMES_KEPT_MAX:
                    d.reached.add(name)
                else:
                    d.more_than = True
            if port in MAIL_PORTS:
                d.mail.setdefault(f"{name}:{port}", [0, 0])[0] += 1
            entry = d.names.get(name)
            if entry is None:
                if len(d.names) < NAMES_KEPT_MAX:
                    entry = d.names[name] = _Name(at)
                elif self.extra < LIST_MAX and is_new(name):
                    self.extra += 1
                    entry = d.names[name] = _Name(at)
            if entry is not None:
                entry.connections += 1
                entry.ports.add(port)
            burst = self._burst(at, calls.during(at), name)
            self.open_now[key] = [name, port, False, burst]
            return
        conn = self.open_now.get(key)
        if conn is None:
            return
        name, port, connected, burst = conn
        b = d.bursts[burst] if burst is not None else None
        if event == "failed":
            del self.open_now[key]
            d.failed += 1
            if name in d.names:
                d.names[name].failed += 1
            if b is not None:
                b.failed += 1
            return
        if event == "dropped":
            del self.open_now[key]
            return
        if not connected:
            conn[2] = True
            d.connected += 1
            if port in MAIL_PORTS:
                d.mail[f"{name}:{port}"][1] += 1
            if name in d.names:
                d.names[name].connected += 1
            if b is not None:
                b.connected += 1
        if event == "connected":
            return
        del self.open_now[key]
        sent, received = _size(r.get("bytes_out")), _size(r.get("bytes_in"))
        d.bytes_out += sent
        d.bytes_in += received
        if r.get("cut"):
            d.cut += 1
        if name in d.names:
            d.names[name].bytes_out += sent
            d.names[name].bytes_in += received
        if b is not None:
            b.bytes_out += sent
            b.bytes_in += received

    def _burst(self, at: float, call: Optional[_Call], name: str) -> Optional[int]:
        """The burst a connection opened at `at` belongs to (its index among those listed;
        None past LIST_MAX): the current one when it was opened within BURST_GAP of the one
        before while the same call ran (or none did), else a new one."""
        d = self.d
        use = call.use if call is not None else None
        cur = self.current
        if cur is None or cur[0] != use or not 0 <= at - cur[1] <= BURST_GAP:
            if len(d.bursts) < LIST_MAX:
                d.bursts.append(_Burst(at, at, use))
                index = len(d.bursts) - 1
                if call is not None:
                    d.calls[use] = [call.name, call.ctx, call.start, call.end, call.exact]
            else:
                index = None
                d.more_bursts += 1
                if d.more_first is None:
                    d.more_first = at
            cur = self.current = [use, at, index]
        cur[1] = at
        index = cur[2]
        if index is None:
            d.more_last = at
            return None
        b = d.bursts[index]
        b.last = max(b.last, at)
        b.connections += 1
        if name in b.names:
            b.names[name] += 1
        elif len(b.names) < BURST_NAMES_KEPT:
            b.names[name] = 1
        else:
            b.more_names = True
        return index

    def _read_refused(self, path: Path, cut: float) -> None:
        offset = self.refused_files.get(path.name, [0])[0]
        before = offset
        try:
            for after, line in _lines(path, offset, tag=self.tag):
                if '"category"' not in line and '"not written"' not in line:
                    before = after
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    before = after
                    continue
                at = _at(r) if isinstance(r, dict) else None
                if at is not None and at > cut:
                    return
                before = after
                if at is None or not (self.start <= at < self.end) or at < self.began:
                    continue
                if r.get("event") == "not written":
                    self.d.unwritten += _size(r.get("refusals"))
                elif r.get("category") in CAPS:
                    n = _size(r.get("repeats")) if r.get("event") == "repeated" else 1
                    self.d.refused[r["category"]] = self.d.refused.get(r["category"], 0) + n
        finally:
            self.refused_files[path.name] = [before, _tail(path, before)]



    def state(self, key: list) -> dict:
        d = self.d
        return {"key": key, "files": self.files, "refused_files": self.refused_files,
                "run": self.run, "open": self.open_now, "current": self.current,
                "extra": self.extra,
                "names": {n: [e.first, sorted(e.ports), e.connections, e.connected, e.failed,
                              e.bytes_out, e.bytes_in] for n, e in d.names.items()},
                "reached": sorted(d.reached), "more_than": d.more_than,
                "counts": [d.connections, d.connected, d.failed, d.bytes_out, d.bytes_in, d.cut,
                           d.unwritten],
                "mail": d.mail, "refused": d.refused,
                "bursts": [[b.first, b.last, b.call, b.connections, b.connected, b.failed,
                            b.bytes_out, b.bytes_in, b.names, b.more_names] for b in d.bursts],
                "more_bursts": [d.more_bursts, d.more_first, d.more_last], "calls": d.calls}

    @classmethod
    def resumed(cls, state, key: list, folder: Path, tag: str = "") -> _Reader | None:
        """The reading `state` kept, to read on from, when it is of this same day (`key`) and
        what it read is still there unchanged; else None (read the day from its start)."""
        if not isinstance(state, dict) or state.get("key") != key:
            return None
        start, end, began = key[2], key[3], key[4]
        try:
            if not (_unchanged(folder, "egress", start, end, state["files"], True) and
                    _unchanged(folder, "refused", start, end, state["refused_files"], False)):
                return None
            r = cls(start, end, began, tag)
            r.files, r.refused_files = state["files"], state["refused_files"]
            r.run, r.open_now, r.current = state["run"], state["open"], state["current"]
            r.extra = state["extra"]
            d = r.d
            d.names = {n: _Name(v[0], set(v[1]), *v[2:]) for n, v in state["names"].items()}
            d.reached, d.more_than = set(state["reached"]), state["more_than"]
            (d.connections, d.connected, d.failed, d.bytes_out, d.bytes_in, d.cut,
             d.unwritten) = state["counts"]
            d.mail, d.refused = state["mail"], state["refused"]
            d.bursts = [_Burst(*b) for b in state["bursts"]]
            d.more_bursts, d.more_first, d.more_last = state["more_bursts"]
            d.calls = state["calls"]
            return r
        except (KeyError, TypeError, ValueError, OSError):
            return None


def _unchanged(folder: Path, prefix: str, start: float, end: float, files: dict,
               ordered: bool) -> bool:
    """Whether the files a reading stopped in are as it left them: each still there, no
    shorter, the bytes before where it stopped the same; and (`ordered`: the connection
    logs, whose records follow on from file to file) no file before the last one it read
    has grown since."""
    present = {p.name: p for p in _day_files(folder, prefix, start, end)}
    for name, (offset, tail) in files.items():
        p = present.get(name)
        if p is None:
            if offset:
                return False
            continue
        if p.stat().st_size < offset or _tail(p, offset) != tail:
            return False
    if ordered:
        read = [n for n, (offset, _) in files.items() if offset]
        last = max(read) if read else None
        for name, p in present.items():
            if last is not None and name < last and \
                    p.stat().st_size > files.get(name, [0])[0]:
                return False
    return True


def _ports(ports: set) -> str:
    listed = sorted(ports)
    return ("port " if len(listed) == 1 else "ports ") + ", ".join(map(str, listed))


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _more_names(rest: int, truncated: bool) -> str:
    return ("at least " if truncated else "") + _plural(rest, "more name")


def _outcomes(total: int, connected: int, failed: int) -> str:
    """How many of `total` connections connected, could not, and are not known."""
    words = f"{connected:,} connected"
    if failed:
        words += f", {failed:,} could not connect"
    if total - connected - failed:
        words += f", {total - connected - failed:,} not known"
    return words


def _mail_ports_words() -> str:
    return ", ".join(map(str, MAIL_PORTS[:-1])) + f" and {MAIL_PORTS[-1]}"


def day_report(s: Settings, day: str, *, all_names: bool = False,
               now: Optional[float] = None, resume: bool = False) -> tuple[str, Path]:
    """The list of contacts for `day` (YYYY-MM-DD, the life's day), written beside the
    proxy's logs; its text and where it was written. `all_names`: every name reached that
    day, not only the new ones. `resume` (the health record's look): read on from where the
    last reading of this day stopped, and keep where this one stops. ContactsError when it
    cannot be made."""
    folder = egress_dir(s)
    if folder is None:
        raise ContactsError("This life has no machine of the model's, so there are no connections "
                            "to list.")
    if not folder.is_dir():
        raise ContactsError(f"There are no connection logs of the model's machine in {folder}.")
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise ContactsError(f"{day!r} is not a day: give it as YYYY-MM-DD.") from None
    began = life_began(s)
    if began is None:
        raise ContactsError(f"This life has no archive yet ({s.db_path}), so nothing counts "
                            f"as the model's yet.")
    now = time.time() if now is None else now
    zone = zone_of(s)
    start, end = day_bounds(day, zone)
    if math.isinf(start):
        return _written(report_path(s, day), "No connection can be dated in that day.")
    seen = open_seen(s)
    try:
        catch_up(s, seen, began, zone)
        calls = _Calls(s, max(start, began))
        calls.load()



        cut = min(now, calls.loaded - 1)
        new, new_total = seen.new_between(max(start, began), min(end, math.floor(cut) + 1),
                                          NAMES_KEPT_MAX)
        full = seen.get("full_at")

        key = [day, zone, start, end, began, "bounded refusals"]
        tag = run_tag(s)
        reader = (_Reader.resumed(seen.get(SO_FAR), key, folder, tag) if resume else None) \
            or _Reader(start, end, began, tag)
        reader.read(folder, calls, cut,
                    lambda name: seen.first_between(name, max(start, began), end))
        if resume:
            seen.set(SO_FAR, reader.state(key))
    finally:
        seen.close()
    d = reader.d
    items = _items_of(s, [_Call(use, *v) for use, v in d.calls.items()])
    text = _report_text(s, day, zone, start, end, began, cut, d, new, new_total, full,
                        all_names, items)
    return _written(report_path(s, day), text)


def _written(path: Path, text: str) -> tuple[str, Path]:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return text, path


def _day_mark(start: float, end: float, zone: str) -> tuple[str, bool]:
    """Report both offsets on a transition day and label each time individually."""
    first = zone_mark(shown_moment(start, zone))
    last = zone_mark(shown_moment(end - 1, zone))
    if first == last:
        return first, False
    return f"{first} to {last}", True


def _clock_time(ts: float, zone: str, offset: bool) -> str:
    moment = shown_moment(ts, zone)
    suffix = f" {zone_mark(moment)}" if offset else ""
    return f"{moment:%H:%M:%S}{suffix}"


def _report_text(s: Settings, day: str, zone: str, start: float, end: float, began: float,
                 cut: float, d: _Day, new: list, new_total: int, full: Optional[float],
                 all_names: bool, items: dict) -> str:
    mark, transition = _day_mark(start, end, zone)

    def clock(ts: float, *, offset: bool = False) -> str:
        return _clock_time(ts, zone, transition or offset)

    out = [f"Contacts of the model's machine on {day} ({mark}), life {s.data_dir.resolve().parent}"]
    if cut < end:
        out.append(f"(the day so far: up to {clock(cut, offset=True)})")
    if end <= began:
        out.append("This day is before the life began; nothing of it counts as the model's.")
    out.extend((SHARED_PROXY, ""))

    def line(name: str, first: float) -> str:
        n = d.names.get(name)
        if n:
            counts = (f"{_plural(n.connections, 'connection')} ("
                      f"{_outcomes(n.connections, n.connected, n.failed)}), {_plural(n.bytes_out, 'byte')} "
                      f"sent, {n.bytes_in:,} received, {_ports(n.ports)}")
        elif len(d.names) >= NAMES_KEPT_MAX:
            counts = (f"its connections are not counted: more than {NAMES_KEPT_MAX:,} names "
                      f"were reached that day")
        else:
            counts = "no connection read for it in the logs"
        return f"  {clock(first)}  {_name_said(name)}  ({counts})"

    out.append(f"Names first recorded by the proxy since the life began: {new_total:,}")
    if new_total:
        out.append("  (time of the first; that day's connections, how many connected, bytes "
                   "sent and received, and ports)")
    for name, _, first in new[:LIST_MAX]:
        out.append(line(name, first))
    if new_total > LIST_MAX:
        out.append(f"  ... and {new_total - LIST_MAX:,} more, not listed")
    if full is not None:
        out.append(
            f"  (The record of names seen is full ({SEEN_MAX:,} names) since "
            f"{fmt_ts(full, zone)}: names first reached "
            "after that are not counted as new, so this list can be short.)"
        )
    if all_names:
        out.append("")
        reached = sorted(d.names.items(), key=lambda kv: kv[1].first)
        out.append(f"Every name the proxy opened a connection to that day: {len(d.reached):,}"
                   + (" or more" if d.more_than else ""))
        for name, _ in reached[:LIST_MAX]:
            out.append(line(name, d.names[name].first))
        if len(d.reached) > LIST_MAX or d.more_than:
            out.append("  ... and more, not listed")
    out.append("")
    names = f"{len(d.reached):,} or more names" if d.more_than else _plural(len(d.reached), "name")
    unknown = d.connections - d.connected - d.failed
    out.append(
        f"Totals for the day: {_plural(d.connections, 'connection')} opened by the proxy, "
        f"to {names}: {_outcomes(d.connections, d.connected, d.failed)}"
        + (
            " (still open when the logs were read, or ended with no record of having connected)"
            if unknown
            else ""
        )
        + f"; {_plural(d.bytes_out, 'byte')} sent out and {d.bytes_in:,} received (by "
        f"connections that had closed when the logs were read)."
    )
    mail = sum(opened for opened, _ in d.mail.values())
    out.append(f"Connections to the mail ports ({_mail_ports_words()}): {mail:,}"
               + (": " + ", ".join(f"{_name_said(k)} ({v[0]:,}, {v[1]:,} connected)"
                                   for k, v in sorted(d.mail.items()))
                  if mail else "") + ".")
    if mail:
        out.append(
            "  (The port alone does not identify the service. From these records, whether "
            "a message was sent is not known from outside. Webmail over other ports is "
            "not included in this count.)"
        )
    from . import naming, webnotes

    fetch = naming.tool("read_page", bool(getattr(s, "new_names", False)))
    out.append(
        f"Notes versions that added text matching {fetch} or web_search results: "
        f"{webnotes.counts(s, start, end):,} on this day, {webnotes.counts(s):,} in this life ("
        f"{webnotes.COUNTED_WORDS}). (The words are in both; whether the model wrote "
        "them as the model's own view or as a quotation is not judged.)"
    )
    shell_from = webnotes.shell_from(s)
    out.append(
        f"Notes versions that added text matching shell output in a call during "
        f"which the model's machine opened connections through the proxy: "
        f"{webnotes.counts(s, start, end, shell=True):,} on this day, "
        f"{webnotes.counts(s, shell=True):,} in this life (named and counted as above"
        + (
            f"; looked for in the versions looked at from {fmt_ts(shell_from, zone)} on"
            if shell_from
            else ""
        )
        + ")."
    )
    out.append(
        "New matches use only source text included in the context. Earlier counts can include "
        "archived text for which it is unknown how much was shown."
    )
    refused = sum(d.refused.values())
    out.append("Refused by a rate cap: " + (", ".join(f"{k}: {v:,}" for k, v in
                                                     sorted(d.refused.items()))
                                           if refused else "nothing") + ".")
    if d.cut:
        out.append(f"Connections closed by the cap on bytes sent out: {d.cut:,}.")
    if d.unwritten:
        out.append(f"The proxy could not write {d.unwritten:,} refusals of some day (its "
                   f"refusals' file for that day was full), so these counts can be low.")
    out.append("")
    out.extend(_burst_lines(d, items, clock))
    out.append("")
    out.append("What this shows: where the connections of the model's machine went (name and port, "
               "as the proxy carried them), not what they carried (most of it is encrypted). "
               f"\"First time\" counts from this life's first record "
               f"({fmt_ts(began, zone)}), "
               "from the proxy's own logs. " + NO_GROUPING)
    return "\n".join(out) + "\n"


def _burst_lines(d: _Day, items: dict, clock) -> list[str]:
    """The day's connections in bursts, each with the call of the model's running then."""
    total = len(d.bursts) + d.more_bursts
    out = [f"Bursts of connections: {total:,} (a burst: connections each opened within "
           f"{BURST_GAP:.0f} seconds of the one before, while the same call of the model's ran, or "
           f"while none did)"]
    if not total:
        return out
    out.append("  (first and last opened; names, each with its connections; how many "
               "connected; bytes sent and received by those that had closed when the logs "
               "were read; the call of the model's running then, by its archive item)")
    for b in d.bursts:
        when = clock(b.first) if clock(b.first) == clock(b.last) \
            else f"{clock(b.first)}-{clock(b.last)}"
        ranked = sorted(b.names.items(), key=lambda kv: (-kv[1], kv[0]))
        names = ", ".join(f"{_name_said(n, 100)} {c:,}" for n, c in ranked[:BURST_NAMES])
        rest = len(ranked) - BURST_NAMES
        if rest > 0:
            names += f" and {_more_names(rest, b.more_names)}"
        out.append(f"  {when}  {names}  ({_outcomes(b.connections, b.connected, b.failed)}; "
                   f"{_plural(b.bytes_out, 'byte')} sent, {b.bytes_in:,} received)  "
                   f"{_call_words(b.call, d.calls.get(b.call), items)}")
    if d.more_bursts:
        out.append(f"  ... and {d.more_bursts:,} more bursts, from {clock(d.more_first)} to "
                   f"{clock(d.more_last)}, not listed")
    return out


def _call_words(use: Optional[str], call: Optional[list], items: dict) -> str:
    if use is None or call is None:
        return "no call of the model's recorded as running then"
    tool, exact = _name_said(call[0], 40), call[4]
    item = items.get(use)
    which = f"item {item} ({tool})" if item is not None else \
        f"a call of the model's ({tool}) whose archive item was not found"
    return f"during {which}" if exact else f"during or after {which}, whose end is not recorded"


def _name_said(name: str, limit: int = 255) -> str:
    """A name from the proxy's logs as the owner is shown it: they are files on this PC that
    the model's machine's traffic fills, so every character that could end, start or reorder a line is
    shown escaped (ownerview._escaped), never acted on; a usual name is unchanged."""
    from .ownerview import _escaped
    text = str(name)
    return _escaped(text[:limit]) + ("..." if len(text) > limit else "")




STATUS_HOURS = 24
STATUS_BYTES = 16 * 2**20
STATUS_REFUSED_BYTES = 4 * 2**20
STATUS_NAMES = 5
STATUS_KEPT = 2_000
STATUS_REFUSED_NAMED = 10
WAY_OUT = "another way out"
OFF = "internet off"
_PLACE_RANK = {"this PC": 0, "local networks": 1, "elsewhere": 2}


def _refused_host(host: str) -> str:
    """Older files quoted unusable names without labelling them."""
    label = "an unusable name: " if host.startswith(("'", '"')) else ""
    return label + _name_said(host, 100)


def _rank(host, refused_ip, category) -> int:
    """Where a refused attempt was going, as the proxy's place_of says it (without this PC's
    other addresses, which it alone knows): 0 this PC, 1 the local networks, 2 elsewhere."""
    name = str(host).lower().rstrip(".")
    if category == "localhost" or name == "localhost" or name.endswith(".localhost"):
        return 0
    for value in (refused_ip, host):
        try:
            ip = ipaddress.ip_address(str(value))
        except ValueError:
            continue
        if ip.is_loopback or ip.is_unspecified:
            return 0
        local = ip.version != 4 or not ip.is_global or ip in ipaddress.ip_network("25.0.0.0/8")
        return 1 if local else 2
    return 2
PROXY_CHECK = ("0.0.0.0", 9)


def _is_check(record: dict) -> bool:
    """Whether a "refused" record is what the harness's start check leaves
    (web.Fetcher.proxy_answers): a CONNECT to PROXY_CHECK. The records name no asker and no
    life. Not for the destinations of a "repeated" record: they do not say how each was asked
    for, and a start asks once, so repeats are counted as refused."""
    return ((record.get("host"), record.get("port")) == PROXY_CHECK
            and record.get("kind", "http") == "http" and record.get("method", "CONNECT") == "CONNECT")


def _newest_lines(
    paths: list[Path], budget: int, tag: str = ""
) -> tuple[Iterator[tuple[Path, str]], bool]:
    """The complete lines of `paths` (in order), of the newest `budget` bytes of them only;
    whether that left anything out. A line cut by where the reading begins is skipped."""
    sizes = []
    for p in paths:
        try:
            sizes.append((p, p.stat().st_size))
        except OSError:
            continue
    starts, left = {}, budget
    for p, size in reversed(sizes):
        if left <= 0:
            break
        starts[p] = max(0, size - left)
        left -= size - starts[p]
    cut = any(v > 0 for v in starts.values()) or len(starts) < len(sizes)

    def lines() -> Iterator[tuple[Path, str]]:
        for p, size in sizes:
            if p not in starts:
                continue
            first = starts[p] > 0
            try:
                for _, line in _lines(p, starts[p], size - starts[p], tag=tag):
                    if first:
                        first = False
                        continue
                    yield p, line
            except OSError:
                continue
    return lines(), cut


def _refusal_samples(lines, start: float, now: float) -> Iterator[tuple[dict, float, int]]:
    """Pair each sample with its change in cumulative unnamed entries. Counters
    restart by proxy run and host day. The last flush can be stamped after midnight."""
    previous_file, previous_count = None, 0
    for path, line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        at = _at(r) if isinstance(r, dict) else None
        if at is None or at > now:
            continue
        change = 0
        unnamed = r.get("not_named")
        if r.get("event") == "not written" and isinstance(unnamed, dict):
            count = sum(_size(v) for v in unnamed.values())
            n = _size(r.get("refusals"))
            if (
                path != previous_file
                or count < previous_count
                or (n and r.get("past_limit_today") == n)
            ):
                previous_count = 0
            change = count - previous_count
            previous_file, previous_count = path, count
        if at >= start:
            yield r, at, change


@dataclass
class _StatusTraffic:
    """Connections opened during the window, and outcomes available when read."""

    names: dict[str, list[int]] = field(default_factory=dict)
    more: bool = False
    connections: int = 0
    sent: int = 0
    received: int = 0
    failed: int = 0
    cut_closed: int = 0
    way_changes: int = 0
    way_last: tuple[float, dict] | None = None

    def read(self, lines, start: float, now: float) -> None:
        pending = {}
        for _, line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            event = r.get("event")
            if event in ("way-out-moved", "way-out-back"):
                at = _at(r)
                if at is not None and start <= at <= now:
                    self.way_changes += 1
                    self.way_last = (at, r)
                continue
            if event == "listening":
                pending.clear()
                continue
            ident = r.get("id")
            if isinstance(ident, bool) or not isinstance(ident, (str, int)):
                continue
            if event == "open":
                at = _at(r)
                if at is not None and start <= at <= now:
                    pending[ident] = self.opened(str(r.get("host")))
            elif event in ("failed", "dropped", "close") and ident in pending:
                self.ended(pending.pop(ident), r)

    def opened(self, name: str) -> str:
        self.connections += 1
        if name in self.names or len(self.names) < STATUS_KEPT:
            self.names.setdefault(name, [0, 0, 0])[0] += 1
        else:
            self.more = True
        return name

    def ended(self, name: str, record: dict) -> None:
        if record["event"] == "failed":
            self.failed += 1
            return
        if record["event"] == "dropped":
            return
        sent = _size(record.get("bytes_out"))
        received = _size(record.get("bytes_in"))
        self.sent += sent
        self.received += received
        if name in self.names:
            self.names[name][1] += sent
            self.names[name][2] += received
        if record.get("cut"):
            self.cut_closed += 1

    def totals(self, since: str, refused: int, capped: int) -> list[str]:
        count = f"{len(self.names):,}" + (" or more" if self.more else "")
        out = [
            f"Web use {since}. {SHARED_PROXY} Recorded totals: "
            f"{_plural(self.connections, 'connection')} to {count} "
            f"{'name' if len(self.names) == 1 and not self.more else 'names'}; "
            f"{_plural(self.sent, 'byte')} out, {_plural(self.received, 'byte')} in "
            "(by connections closed when the records were read)"
            + (f"; {self.failed:,} could not connect" if self.failed else "")
            + f"; refused by the proxy: {refused:,} (by a rate cap: {capped:,})"
            + (
                f"; closed by the cap on bytes sent out: {self.cut_closed:,}"
                if self.cut_closed
                else ""
            )
            + "."
        ]
        if self.names:
            ranked = sorted(self.names.items(), key=lambda kv: (-kv[1][0], kv[0]))
            listed = "; ".join(
                f"{_name_said(n, 100)} {c[0]:,} ({_plural(c[1], 'byte')} out, {c[2]:,} in)"
                for n, c in ranked[:STATUS_NAMES]
            )
            rest = len(ranked) - STATUS_NAMES
            out.append(
                "  By name: "
                + listed
                + (f"; and {_more_names(rest, self.more)}" if rest > 0 else "")
                + "."
            )
        return out


@dataclass
class _StatusRefusals:
    """Keep at most STATUS_KEPT destinations across all priorities."""

    where: dict = field(default_factory=dict)
    by_place: list = field(default_factory=lambda: [OrderedDict() for _ in _PLACE_RANK])
    more: bool = False
    refused: int = 0
    capped: int = 0
    checks: int = 0
    past: int = 0
    unnamed: int = 0
    off: int = 0
    way_out: int = 0
    way_out_last: tuple[float, str] = (0.0, "")

    def went(self, row: dict, at: float, times: int = 1, category=None, summary=False) -> None:
        host, port = row.get("host"), row.get("port")
        if category is None:
            category = row.get("category")
        if not host or category in CAPS or times <= 0:
            return
        rank = (
            _PLACE_RANK.get(str(row.get("place")), 2)
            if summary
            else _rank(host, row.get("refused_ip"), category)
        )
        port = port if isinstance(port, int) and not isinstance(port, bool) else None
        key = (str(host), port)
        if key in self.where:
            del self.by_place[self.where[key][3]][key]
        elif len(self.where) >= STATUS_KEPT:
            self.more = True
            worst = next(i for i in reversed(range(len(self.by_place))) if self.by_place[i])
            if rank > worst:
                return
            oldest, _ = self.by_place[worst].popitem(last=False)
            del self.where[oldest]
        seen = self.where.setdefault(key, [0, at, str(category), rank])
        seen[0] += times
        seen[1] = max(seen[1], at)
        seen[3] = min(seen[3], rank)
        self.by_place[seen[3]][key] = None

    def read(self, lines, start: float, now: float) -> None:
        for r, at, delta in _refusal_samples(lines, start, now):
            event, category = r.get("event"), r.get("category")
            if category == OFF:
                if not _is_check(r):
                    self.off += _size(r.get("repeats")) if event == "repeated" else 1
                continue
            if event == "not written":
                n = _size(r.get("refusals"))
                self.past += n
                self.refused += n
                self.unnamed += delta
                self.destinations(r, at, summary=True)
                continue
            if event == "repeated" and not str(category).startswith("dropped:"):
                n = _size(r.get("repeats"))
                self.destinations(r, at, summary=False)
            elif event != "refused":
                continue
            elif _is_check(r):
                self.checks += 1
                continue
            else:
                n = 1
                self.went(r, at)
            self.refused += n
            if category in CAPS:
                self.capped += n
            if category == WAY_OUT:
                self.way_out += n
                if at >= self.way_out_last[0]:
                    self.way_out_last = (at, str(r.get("reason", "")))

    def destinations(self, record: dict, at: float, *, summary: bool) -> None:
        named = record.get("destinations")
        if not isinstance(named, list):
            if not summary:
                self.went(record, at)
            return
        for row in named:
            if not isinstance(row, dict):
                continue
            if summary:
                self.went(row, at, summary=True)
            else:
                self.went(row, at, _size(row.get("times")), record.get("category"))

    def listed(self, when_short) -> list[str]:
        if not self.where:
            return []
        newest = sorted(
            self.where.items(), key=lambda kv: (kv[1][3], -kv[1][1], kv[0][0], kv[0][1] or 0)
        )
        listed = "; ".join(
            _refused_host(h)
            + (f" port {p}" if p is not None else "")
            + f" ({_name_said(c[2], 40)}; "
            + (f"{c[0]:,} times, last at " if c[0] > 1 else "at ")
            + f"{when_short(c[1])})"
            for (h, p), c in newest[:STATUS_REFUSED_NAMED]
        )
        rest = len(newest) - STATUS_REFUSED_NAMED
        out = [
            "  Where refused attempts were going (rate caps apart; this PC first, then the "
            "local networks, then elsewhere; newest first within each): "
            + listed
            + (f"; and {rest:,}{' or more' if self.more else ''} more" if rest > 0 else "")
            + "."
        ]
        if self.more:
            out.append("  The destination list filled. Individual counts may be low.")
        return out

    def summaries(self) -> list[str]:
        out = []
        if self.off:
            tried = _plural(self.off, "attempt")
            out.append(f"  While you had the internet switched off: {tried}, "
                       "not counted as refused.")
        if self.past or self.unnamed:
            line = f"  After the daily file limit: {self.past:,} refusals recorded."
            if self.unnamed:
                line += (
                    f" Counters show {self.unnamed:,} unnamed entries, possibly including repeats."
                )
            out.append(line + " A summary can include earlier attempts.")
        if self.checks:
            out.append(
                f"  (Not counted as refused: {self.checks:,} to {PROXY_CHECK[0]} port "
                f"{PROXY_CHECK[1]}, what the harness asks the proxy for when it starts, to see "
                "that it answers.)"
            )
        return out


def status_lines(s: Settings, now: float | None = None, command: str = "") -> list[str]:
    """The model's machine's web use over the last STATUS_HOURS, for `owner status`, from the egress
    proxy's own records (as `day_report` reads them): connections by name, with bytes out and
    in, what the proxy refused (and of that, by a rate cap), where refused attempts were
    going (rate caps apart: STATUS_REFUSED_NAMED destinations, local first,
    then by recency), and where to see more. The harness's own start checks (of every
    life on that machine: the records are shared) are in none of these counts; how many there
    were is said in a line of its own, since the records cannot show who asked. Bounded:
    at most STATUS_BYTES of its connection logs and STATUS_REFUSED_BYTES of its refusals are
    read (the newest; said when that leaves some out), at most STATUS_KEPT names counted. Names
    are shown escaped (`_name_said`). [] for a life with no machine."""
    folder = egress_dir(s)
    if folder is None:
        return []
    now = time.time() if now is None else now
    if not folder.is_dir():
        return [
            f"The model's web use: not known (no connection logs of the model's machine "
            f"in {folder})."
        ]
    zone = zone_of(s)
    began = life_began(s)
    start = now - STATUS_HOURS * 3600
    from_life = began is not None and began > start
    if from_life:
        start = began
    traffic, refusals, tag = _StatusTraffic(), _StatusRefusals(), run_tag(s)
    lines, partial = _newest_lines(_day_files(folder, "egress", start, now), STATUS_BYTES, tag)
    traffic.read(lines, start, now)
    lines, partial_refused = _newest_lines(
        _day_files(folder, "refused", start, now), STATUS_REFUSED_BYTES, tag
    )
    refusals.read(lines, start, now)

    def when(ts: float) -> str:
        m = shown_moment(ts, zone)
        return f"{m:%Y-%m-%d %H:%M} {zone_mark(m)}"

    def when_short(ts: float) -> str:
        m = shown_moment(ts, zone)
        day = "" if m.date() == shown_moment(now, zone).date() else f"{m:%Y-%m-%d} "
        return f"{day}{m:%H:%M:%S} {zone_mark(m)}"

    since = (
        f"since the life began ({when(start)})"
        if from_life
        else f"in the last {STATUS_HOURS} hours (since {when(start)})"
    )
    out = traffic.totals(since, refusals.refused, refusals.capped)
    out.extend(refusals.listed(when_short))
    way_out, way_out_last = refusals.way_out, refusals.way_out_last
    way_last, way_changes = traffic.way_last, traffic.way_changes
    if way_out:
        out.append(
            f"  {way_out:,} attempts were refused because the way out to the internet had "
            f"moved from the PC's main network adapter to another (as when a VPN is "
            f"connected; the proxy never sends through another adapter). The last at "
            f"{when_short(way_out_last[0])}: {_name_said(way_out_last[1], 300)}"
        )
    if way_last is not None:
        at, r = way_last
        if r.get("event") == "way-out-back":
            out.append(
                f"  Main route detected at {when_short(at)}: the way out to the internet "
                f"leaves through the main network adapter ({_name_said(r.get('adapter'), 60)}, "
                f"{_name_said(r.get('address'), 40)}) again, after "
                f"{_size(r.get('refused_seconds')):,} s of refusing everything"
                + (f" ({way_changes:,} changes in this time)." if way_changes > 1 else ".")
            )
        else:
            out.append(
                f"  From {when_short(at)} the proxy refused everything: "
                f"{_name_said(r.get('reason'), 300)}. No return to the main adapter is "
                f"recorded since; it is written here when it happens."
            )
    out.extend(refusals.summaries())
    if partial or partial_refused:
        out.append(
            f"  (Counted from the newest {STATUS_BYTES // 2**20} MB of the connection "
            f"logs and {STATUS_REFUSED_BYTES // 2**20} MB of the refusals only: earlier "
            f"ones in that time are not counted here.)"
        )
    out.append(
        f"  More, by day and name (names first reached, bytes sent and received, mail "
        f"ports, bursts with the call of the model's running then): "
        f"{command or 'python -m harness.owner --life <life folder>'} contacts "
        f"[--day YYYY-MM-DD] [--all]"
    )
    return out




_watch_lock = threading.Lock()
_last_problem: list[str] = [""]


def _next_day(day: str) -> str:
    return (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")


def _previous_day(day: str) -> str:
    return (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")


def watch(s: Settings, now: Optional[float] = None) -> None:
    """One pass, from the harness's health record (in a thread of its own): read on in the
    proxy's logs (at most WATCH_BYTES; the first mail-port connection is alerted), then,
    once everything is read, write the list of the oldest finished day not written yet
    (one a pass). Never raises; a problem goes to the host log, once until it changes."""
    if not _watch_lock.acquire(blocking=False):
        return
    try:
        folder = egress_dir(s)
        began = life_began(s) if folder is not None and folder.is_dir() else None
        if began is None:
            return
        zone = zone_of(s)
        seen = open_seen(s)
        try:
            if not catch_up(s, seen, began, zone, WATCH_BYTES):
                return
            today = shown_day(time.time() if now is None else now, zone)
            day = _next_day(seen.get("reported_through") or _previous_day(shown_day(began, zone)))
        finally:
            seen.close()
        if day < today:

            day_report(s, day, now=now, resume=True)
            seen = open_seen(s)
            try:
                seen.set("reported_through", day)
                kept = seen.get(SO_FAR)
                key = kept.get("key") if isinstance(kept, dict) else None
                if isinstance(key, list) and key and str(key[0]) <= day:
                    seen.set(SO_FAR, None)
            finally:
                seen.close()
        else:


            at = time.time() if now is None else now
            seen = open_seen(s)
            try:
                last = seen.get("so_far_at")
                due = not isinstance(last, (int, float)) or not 0 <= at - last < DAY_SO_FAR_SECONDS
            finally:
                seen.close()
            if due:
                day_report(s, today, now=at, resume=True)
                seen = open_seen(s)
                try:
                    seen.set("so_far_at", at)
                finally:
                    seen.close()
        _last_problem[0] = ""
    except Exception as e:
        problem = f"the list of the model's machine's contacts could not be made: {type(e).__name__}: {e}"
        if problem != _last_problem[0]:
            _last_problem[0] = problem
            try:
                host_log(s.host_log_path, problem, s.log_max_bytes)
            except OSError:
                pass
    finally:
        _watch_lock.release()
