"""Owner messages with a chosen time, and an automatic check of the newest backup.

Nothing here has a timer. The viewer's own loop calls `step`, which only compares numbers in
memory and never raises. When something is due, `step` gives one `look` to a short worker thread,
so a slow file never holds up the viewer's buttons.

A message belongs to one exact run and goes through `owner.send_mail` at most once: "sending" is
written down before the mailbox is touched and never tried again. Any doubt holds the message for
the owner. Nothing here can start, stop or pause a run.

The file is in the host's own folder, outside every run, so a copy, a restore or a branch of a
run never brings a message back. One limit: an archive copied over in place, into the same file,
cannot be told from the run it replaced.
"""

import hashlib
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import owner
from .config import Settings
from .control import Control
from .fixture_targets import direct
from .life_folder import LifeBusy, LifeLock, begun_with, lock_held, refused_because_ended
from .mailbox import send_warnings
from .owner_checkpoints import _storage
from .run_library import _route

FILE = "owner-automation.db"
LATE_SECONDS = 120
AHEAD_SECONDS = 366 * 86400
OPEN_LIMIT = 50
KEPT = 200
CHECK_DAYS = (0, 1, 7, 14, 30)
AGAIN_SECONDS = 60
CHECK_AGAIN_SECONDS = 6 * 3600
FILE_WAIT_SECONDS = 0.25
CLOSE_SECONDS = 5
NOT_BEGUN = "This is available once the run has been started."
_SCHEMA = 1
_NUMBER_LIMIT = 2**53
_LAST_TIME = 253_402_300_799.0
_STATES = ("waiting", "sending", "sent", "held", "cancelled")

_OPEN = "state NOT IN ('sent', 'cancelled')"
_KEY = re.compile("[0-9a-f]{32}")
_LOCAL = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")
_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
_COLUMNS = "message_id, run_key, text, due_ts, saved_ts, state, reason, revision, attempt_ts, file"

REASONS = {
    "late": f"Its time was missed by more than {LATE_SECONDS // 60} minutes.",
    "clock": "The PC's clock was set back to before the message was saved.",
    "another_run": "It was written for another run, or this run was replaced or restored.",
    "observation": "Observation mode was on.",
    "emergency": "An emergency stop was in force.",
    "stopping": "A stop had been asked for.",
    "ended": "The run had ended.",
    "not_running": "The run was not running.",
    "paused": "The run was paused for the PC.",
    "refused": "The mailbox did not take it. Nothing was sent.",
    "unchecked": "The run could not be checked. Nothing was sent.",
    "unconfirmed": "It may have been sent. It will not be sent again.",
}


class AutomationError(Exception):
    """The request cannot be done as it was given."""


class AutomationConflict(AutomationError):
    """It is not the one the page had, or this run is not the one shown."""


class AmbiguousTime(AutomationError):
    """The clock goes back over this time, so it comes twice that day."""


class AutomationUnavailable(AutomationError):
    """The file cannot be read or written. Nothing is sent, and it is left as it is."""


def _number(value: int, least: int = 1) -> None:
    if type(value) is not int or not least <= value < _NUMBER_LIMIT:
        raise AutomationError("Invalid revision.")


def _time(value: float) -> None:
    if type(value) is not float or not 0 < value <= _LAST_TIME:
        raise AutomationError("Invalid time.")


def moment(local: str, zone: str, *, second: bool | None = None) -> float:
    """The instant of a wall clock time ("2027-03-28T02:30"). `second`: which of the two, for a
    time that comes twice when summer time ends."""
    try:
        if not _LOCAL.fullmatch(local):
            raise ValueError
        naive, tz = datetime.fromisoformat(local), ZoneInfo(zone)
        found = [naive.replace(tzinfo=tz, fold=fold).timestamp() for fold in (0, 1)]
        real = [ts for ts in found if datetime.fromtimestamp(ts, tz).replace(tzinfo=None) == naive]
    except (OSError, OverflowError, TypeError, ValueError, ZoneInfoNotFoundError):
        raise AutomationError("Give a date, a time and a known time zone.") from None
    if not real:
        raise AutomationError("The clock goes forward over this time, so it does not exist.")
    if real[0] != real[-1] and type(second) is not bool:
        raise AmbiguousTime("This time comes twice that day. Choose the first or the second.")
    return real[-1 if second else 0]


@dataclass(frozen=True)
class Message:
    message_id: str
    run_key: str = field(repr=False)
    text: str = field(repr=False)
    due_ts: float
    saved_ts: float
    state: str
    reason: str | None
    revision: int
    attempt_ts: float | None
    file: str | None = field(repr=False)

    def __post_init__(self) -> None:
        if (
            any(
                type(k) is not str or not _KEY.fullmatch(k) for k in (self.message_id, self.run_key)
            )
            or type(self.text) is not str
            or self.state not in _STATES
            or (self.reason in REASONS) != (self.state == "held")
            or (self.reason is None) == (self.state == "held")
        ):
            raise AutomationError("Invalid message record.")
        _number(self.revision)
        for ts in (self.due_ts, self.saved_ts):
            _time(ts)
        if self.state == "sending" or self.attempt_ts is not None:
            _time(self.attempt_ts)


@dataclass(frozen=True)
class CheckPlan:
    """The automatic backup check of one run. It only reads the newest copy."""

    every_days: int = 0
    revision: int = 0
    asked_ts: float | None = None


@dataclass(frozen=True)
class Look:
    changed: tuple[Message, ...] = ()
    check_backup: bool = False


def archive_answers(db_path: Path) -> bool:
    """Whether the run's archive can be read now, after a short wait at most. The harness's own
    readers wait up to 30 seconds, and some take a damaged archive for one that says nothing."""
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=FILE_WAIT_SECONDS)) as db:
            db.execute("SELECT value FROM state WHERE key='stopped'").fetchone()
        return True
    except (OSError, ValueError, sqlite3.Error):
        return False


def _mail_name(ts: float) -> str:
    """The name mailbox.send_mail gives a message with this time when it is free."""
    seconds, micros = divmod(round(ts * 1_000_000), 1_000_000)
    return f"{datetime.fromtimestamp(seconds, UTC):%Y%m%dT%H%M%S}{micros:06d}Z.md"


class OwnerAutomation:
    """One viewer's service for the run it shows. `life` and `directory` come from the host,
    never from a page. Before its first start a run has no archive that tells it from another, so
    its `run_key` is None: the messages of other runs can be seen, held and cancelled, no more."""

    def __init__(
        self, s: Settings, life: Path, directory: Path, *, send: Callable = owner.send_mail
    ):
        self._s, self._life, self._send = s, life, send
        self._path = directory / FILE
        self._wake = True
        self._next = math.inf
        self._seen = 0.0
        self._turn = threading.Lock()
        self._worker = None
        self._closing = False
        self.problem = None
        try:
            _storage(directory)
            route = _route(life)
        except Exception:
            raise AutomationUnavailable("The run or the owner's folder is unavailable.") from None
        self.run_key = None if route[-1] is None else self._key(route)

    def _begun(self) -> None:
        if self.run_key is None:
            raise AutomationUnavailable(NOT_BEGUN)

    @staticmethod
    def _key(route: tuple) -> str:
        return hashlib.sha256(repr(route).encode()).hexdigest()[:32]



    def _make(self) -> None:
        """Whole at once, so an empty or cut file is always damage and never a new one."""
        new = self._path.with_name(f".{FILE}.{secrets.token_hex(8)}.new")
        try:
            with closing(sqlite3.connect(new)) as db:
                db.executescript(
                    f"""BEGIN;
                    CREATE TABLE messages (
                        place INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL UNIQUE,
                        run_key TEXT NOT NULL, text TEXT NOT NULL, due_ts REAL NOT NULL,
                        saved_ts REAL NOT NULL, state TEXT NOT NULL, reason TEXT,
                        revision INTEGER NOT NULL, attempt_ts REAL, file TEXT);
                    CREATE TABLE checks (run_key TEXT PRIMARY KEY, every_days INTEGER NOT NULL,
                        revision INTEGER NOT NULL, asked_ts REAL);
                    PRAGMA user_version={_SCHEMA};
                    COMMIT;"""
                )
            os.rename(new, self._path)
        except FileExistsError:
            pass
        finally:
            new.unlink(missing_ok=True)

    @contextmanager
    def _open(self, *, write: bool = False, make: bool = False):
        """The checked file in one transaction, or None when nothing was ever saved."""
        try:
            for suffix in ("-journal", "-wal", "-shm"):
                direct(self._path.with_name(FILE + suffix), optional=True)
            if not direct(self._path, optional=True):
                if not make:
                    yield None
                    return
                self._make()
                direct(self._path)
            uri = f"{self._path.as_uri()}?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=FILE_WAIT_SECONDS)) as db, db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if (
                    db.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA
                    or db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
                ):
                    raise AutomationUnavailable("The file of planned messages is damaged.")
                yield db
        except (sqlite3.Error, OSError, ValueError, RuntimeError):
            raise AutomationUnavailable("The file of planned messages is unavailable.") from None

    @staticmethod
    def _read(db, rest: str, *args) -> list[Message]:
        try:
            rows = db.execute(f"SELECT {_COLUMNS} FROM messages {rest}", args)
            return [Message(*row) for row in rows]
        except AutomationError:
            raise AutomationUnavailable("The file of planned messages is damaged.") from None

    def _one(self, db, message_id: str) -> Message | None:
        return next(iter(self._read(db, "WHERE message_id=?", message_id)), None)

    def _set(self, old: Message, **values) -> Message | None:
        """Change exactly the version that was read, or nothing (None)."""
        names = ", ".join(f"{name}=?" for name in values)
        with self._open(write=True) as db:
            if db is None:
                raise AutomationUnavailable("The file of planned messages is gone.")
            done = db.execute(
                f"UPDATE messages SET {names}, revision=revision+1 "
                "WHERE message_id=? AND revision=? AND state=?",
                (*values.values(), old.message_id, old.revision, old.state),
            ).rowcount
            return self._one(db, old.message_id) if done else None



    def _checked(self, text: str, due: float, now: float) -> str:
        self._begun()
        _time(due)
        if type(text) is not str or not text.strip() or _BAD_TEXT.search(text):
            raise AutomationError("Write a message in plain text.")
        text = text.strip("\n")
        limit = self._s.read_cap_chars
        if len(text) > limit:
            raise AutomationError(f"A message can have at most {limit:,} characters.")
        if not now <= due <= now + AHEAD_SECONDS:
            raise AutomationError("Choose a time from now to a year ahead.")
        if not self._same_run():
            raise AutomationConflict("The run shown here was replaced. Open it again.")
        if not (self._s.mailbox or self._s.post_program or self._s.lock_settings):
            raise AutomationError("This run has no way to deliver messages.")
        if not archive_answers(self._s.db_path):
            raise AutomationUnavailable("The run's archive cannot be read now.")
        try:
            disabled = owner.messages_disabled(self._s, begun_with(self._s.db_path))
        except Exception:
            raise AutomationUnavailable("The run's message setting cannot be read.") from None
        if disabled:
            raise AutomationError("Messages are disabled for this run.")
        return text

    def create(self, message_id: str, text: str, due: float, now: float) -> Message:
        """`message_id` is made by the page (32 hex digits), so a request sent twice by a bad
        connection saves one message."""
        if type(message_id) is not str or not _KEY.fullmatch(message_id):
            raise AutomationError("Invalid message identifier.")
        text = self._checked(text, due, now)
        with self._open(write=True, make=True) as db:
            old = self._one(db, message_id)
            if old is not None:
                if (old.run_key, old.text, old.due_ts) == (self.run_key, text, due):
                    return old
                raise AutomationConflict("This message was already saved and has changed since.")
            if (
                db.execute(f"SELECT COUNT(*) FROM messages WHERE {_OPEN}").fetchone()[0]
                >= OPEN_LIMIT
            ):
                raise AutomationError(f"At most {OPEN_LIMIT} messages can be planned or held.")
            db.execute(
                "INSERT INTO messages "
                "(message_id, run_key, text, due_ts, saved_ts, state, revision) "
                "VALUES (?, ?, ?, ?, ?, 'waiting', 1)",
                (message_id, self.run_key, text, due, now),
            )
            db.execute(
                f"DELETE FROM messages WHERE NOT {_OPEN} AND place NOT IN "
                f"(SELECT place FROM messages WHERE NOT {_OPEN} ORDER BY place DESC LIMIT ?)",
                (KEPT,),
            )
            made = self._one(db, message_id)
        self._wake = True
        return made

    def _chosen(self, message_id: str, revision: int) -> Message:
        _number(revision)
        if type(message_id) is not str or not _KEY.fullmatch(message_id):
            raise AutomationError("Invalid message identifier.")
        with self._open() as db:
            found = self._one(db, message_id) if db is not None else None
        if found is None or found.revision != revision or found.state not in ("waiting", "held"):
            raise AutomationConflict("This message was changed, sent or cancelled meanwhile.")
        return found

    def change(self, message_id: str, revision: int, text: str, due: float, now: float) -> Message:
        """A new text or time. A held message goes only this way, by the owner's own choice."""
        old = self._chosen(message_id, revision)
        if old.reason == "unconfirmed":
            raise AutomationConflict("This message may have been sent. Write a new one instead.")
        if old.run_key != self.run_key:
            raise AutomationConflict("This message was written for another run.")
        text = self._checked(text, due, now)
        return self._changed(old, text=text, due_ts=due, saved_ts=now, state="waiting", reason=None)

    def cancel(self, message_id: str, revision: int) -> Message:
        """Cancelled before it goes, or a held one put aside. Its text is removed."""
        old = self._chosen(message_id, revision)
        return self._changed(old, text="", state="cancelled", reason=None)

    def _changed(self, old: Message, **values) -> Message:
        made = self._set(old, **values)
        if made is None:
            raise AutomationConflict("This message was changed, sent or cancelled meanwhile.")
        self._wake = True
        return made

    def messages(self, settled: int = 25) -> list[Message]:
        """Every message still open, also those for another run, then the last settled ones."""
        with self._open() as db:
            if db is None:
                return []
            rows = self._read(db, f"WHERE {_OPEN} ORDER BY due_ts, place")
            return rows + self._read(
                db, f"WHERE NOT {_OPEN} ORDER BY place DESC LIMIT ?", min(settled, KEPT)
            )

    def check_plan(self) -> CheckPlan:
        self._begun()
        with self._open() as db:
            return self._plan(db) if db is not None else CheckPlan()

    def _plan(self, db) -> CheckPlan:
        row = db.execute(
            "SELECT every_days, revision, asked_ts FROM checks WHERE run_key=?", (self.run_key,)
        ).fetchone()
        if row is None:
            return CheckPlan()
        try:
            if type(row[0]) is not int or row[0] not in CHECK_DAYS:
                raise AutomationError
            _number(row[1])
            if row[2] is not None:
                _time(row[2])
        except AutomationError:
            raise AutomationUnavailable("The file of planned messages is damaged.") from None
        return CheckPlan(*row)

    def set_check_plan(self, every_days: int, revision: int) -> CheckPlan:
        self._begun()
        _number(revision, 0)
        if type(every_days) is not int or every_days not in CHECK_DAYS:
            raise AutomationError("Invalid schedule.")
        with self._open(write=True, make=True) as db:
            old = self._plan(db)
            if old.revision != revision:
                raise AutomationConflict("The schedule was changed in another window.")
            db.execute(
                "INSERT OR REPLACE INTO checks VALUES (?, ?, ?, ?)",
                (self.run_key, every_days, revision + 1, old.asked_ts),
            )
            made = self._plan(db)
        self._wake = True
        return made



    def step(
        self,
        now: float,
        *,
        admit: Callable[[], AbstractContextManager[bool]] = nullcontext,
        last_check: Callable[[], dict | None] = lambda: None,
        start_check: Callable[[], object] = lambda: None,
    ) -> None:
        """For each turn of the viewer's loop: no file, no wait, no error. One worker at a time.
        In the worker, `admit` is held during the look and gives whether observation mode is on,
        `last_check` gives the last result of a backup check, and `start_check` starts one."""
        try:
            with self._turn:
                busy = self._worker is not None and self._worker.is_alive()
                if self._closing or busy or not self.due(now):
                    return
                worker = threading.Thread(
                    target=self._work,
                    args=(now, admit, last_check, start_check),
                    name="owner-automation",
                    daemon=True,
                )
                worker.start()
                self._worker = worker
        except Exception as error:
            self._failed(now, error)

    def _work(self, now: float, admit, last_check, start_check) -> None:
        try:
            last = None
            with suppress(Exception):
                last = last_check()
            with admit() as observing:
                found = self.look(now, observing=observing is True, last_check=last)
            if found.check_backup:
                start_check()
            self.problem = None
        except Exception as error:
            self._failed(now, error)

    def _failed(self, now: float, error: Exception) -> None:
        self._wake, self._next = False, now + AGAIN_SECONDS
        known = isinstance(error, AutomationError)
        self.problem = str(error) if known else "Planned messages could not be looked after."

    def close(self) -> bool:
        """With the viewer, before its run is let go. No new message is begun. False when the one
        in hand is still not done: the next viewer finds out what became of it."""
        with self._turn:
            self._closing = True
            worker = self._worker
        if worker is None:
            return True
        worker.join(CLOSE_SECONDS)
        return not worker.is_alive()

    def due(self, now: float) -> bool:
        """Whether `look` is needed. Two comparisons in memory, no file."""
        back = now < self._seen - LATE_SECONDS
        self._seen = now
        return back or self._wake or now >= self._next

    def look(self, now: float, *, observing: bool = False, last_check: dict | None = None) -> Look:
        """Send what is due and hold what may not go. `last_check`: the last backup check's own
        record ("ts" and "outcome"). One look at a time over all windows and processes; a
        "sending" found here was left by one that was cut off."""
        self._wake = False
        self._next = now + AGAIN_SECONDS
        try:
            return self._look(now, observing, last_check)
        except LifeBusy:
            return Look()
        except AutomationUnavailable:
            raise
        except Exception:
            raise AutomationUnavailable("The planned messages could not be looked at.") from None

    def _look(self, now: float, observing: bool, last_check: dict | None) -> Look:
        if not self._path.exists():
            self._next = math.inf
            return Look()
        changed = []
        began = time.monotonic()

        answers = cache(lambda: archive_answers(self._s.db_path))
        with LifeLock(self._path.with_name(FILE + ".lock"), wait=0):
            with self._open() as db:
                order = f"WHERE {_OPEN} ORDER BY due_ts, place"
                rows = self._read(db, order) if db is not None else []
            for n, row in enumerate(rows):
                if self._closing:
                    return Look(tuple(changed))
                if row.state == "sending":
                    made = self._settle(row)
                elif row.state == "waiting" and (
                    now >= row.due_ts or now < row.saved_ts - LATE_SECONDS
                ):

                    at = now + int(time.monotonic() - began)
                    reason = self._why_not(row, at, observing, answers)
                    if self._closing:
                        return Look(tuple(changed))

                    made = (
                        self._set(row, state="held", reason=reason)
                        if reason
                        else self._deliver(row, now + n / 1000)
                    )
                else:
                    continue
                if made is not None:
                    changed.append(made)
            check, check_at = self._claim_check(now, last_check)
        waiting = [r.due_ts for r in rows if r.state == "waiting" and r.due_ts > now]
        self._next = min([*waiting, check_at])
        return Look(tuple(changed), check)

    def _deliver(self, row: Message, attempt: float) -> Message | None:
        claimed = self._set(row, state="sending", attempt_ts=attempt)
        if claimed is None:
            return None
        try:
            with send_warnings():
                path = self._send(self._s, claimed.text, attempt)
        except owner.OwnerError:
            return self._set(claimed, state="held", reason="refused")
        except Exception:
            return self._settle(claimed)
        return self._set(claimed, state="sent", text="", file=path.name)

    def _settle(self, row: Message) -> Message | None:
        """A send with no known end: found in this run's mailbox, or held for good."""
        name = _mail_name(row.attempt_ts)
        if row.run_key == self.run_key and self._same_run():
            inbox = self._s.mail_in_dir
            for path in (inbox / name, inbox / "delivered" / name):
                try:
                    if path.read_bytes() == row.text.encode():
                        return self._set(row, state="sent", text="", file=name)
                except OSError:
                    continue
        return self._set(row, state="held", reason="unconfirmed")

    def _same_run(self) -> bool:
        try:
            return self._key(_route(self._life)) == self.run_key
        except (OSError, RuntimeError, ValueError):
            return False

    def _why_not(self, row: Message, now: float, observing: bool, answers) -> str | None:
        """The first reason of REASONS that holds this message, or None: it may go."""
        try:
            control = Control(self._s.control_dir)
            looks = (
                ("another_run", lambda: row.run_key != self.run_key or not self._same_run()),
                ("clock", lambda: now < row.saved_ts - LATE_SECONDS),
                ("late", lambda: now > row.due_ts + LATE_SECONDS),
                ("observation", lambda: observing),
                ("emergency", control.emergency),
                ("stopping", control.stop_request),
                ("refused", lambda: not (self._s.mailbox or self._s.post_program)),
                ("unchecked", lambda: not answers()),
                ("ended", lambda: refused_because_ended(self._s, self._life)),
                ("not_running", lambda: not lock_held(self._s.lock_path)),
                ("paused", control.pc_in_use),
            )
            return next((reason for reason, look in looks if look()), None)
        except Exception:
            return "unchecked"

    def _claim_check(self, now: float, last: dict | None) -> tuple[bool, float]:
        """Whether to check the backup now, and when to look again. Written down first, so two
        windows never start two, and one that was cut off is tried again hours later."""
        with self._open(write=True) as db:
            plan = self._plan(db) if db is not None else CheckPlan()
            if not plan.every_days:
                return False, math.inf


            ts = last.get("ts") if type(last) is dict else None
            told = type(ts) in (int, float) and last.get("outcome") in ("passed", "failed")
            done = [ts + plan.every_days * 86400] if told and ts <= now else []
            asked = plan.asked_ts
            if asked is not None and asked <= now:
                done.append(asked + CHECK_AGAIN_SECONDS)
            at = max(done, default=now)
            if at > now:
                return False, at
            db.execute("UPDATE checks SET asked_ts=? WHERE run_key=?", (now, self.run_key))
            return True, now + CHECK_AGAIN_SECONDS
