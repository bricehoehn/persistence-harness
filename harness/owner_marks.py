"""The owner's bookmarks in one run, each with a private note. The model is never told of them.

They are in a file of their own beside the list of messages the owner has read (data/mailbox),
on the host's side. Of the harness only the daily backup reads it (backup.py), so nothing here
can reach a request to the model, its search or its machine. The file goes with the run's folder:
a copy, a checkpoint or a branch takes the bookmarks saved by then, and each goes on with its own.
"""

import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .fixture_targets import direct

FILE = "owner-marks.db"
NOTE_LIMIT = 4000
MARK_LIMIT = 1000
PAGE_LIMIT = 25
COPY_SECONDS = 2.0
_SCHEMA = 1
_NUMBER_LIMIT = 2**53
_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
_COLUMNS = "place, item, item_ts, note, revision, saved_ts"


class MarkError(Exception):
    """The request cannot be done as it was given."""


class MarkConflict(MarkError):
    """The bookmark is not the one the page had."""


class MarksUnavailable(MarkError):
    """The file cannot be read or written. It is left as it is."""


def check_number(value: int, least: int = 1) -> None:
    if type(value) is not int or not least <= value < _NUMBER_LIMIT:
        raise MarkError("Invalid bookmark number.")


def _note(text: str) -> None:
    if type(text) is not str or len(text) > NOTE_LIMIT or _BAD_TEXT.search(text):
        raise MarkError(f"A note is plain text of up to {NOTE_LIMIT:,} characters.")


@dataclass(frozen=True)
class Mark:
    place: int
    item: int
    item_ts: float
    note: str = field(repr=False)
    revision: int
    saved_ts: float

    def __post_init__(self) -> None:
        for number in (self.place, self.item, self.revision):
            check_number(number)
        _note(self.note)
        for ts in (self.item_ts, self.saved_ts):
            if type(ts) is not float or not math.isfinite(ts):
                raise MarkError("Invalid bookmark time.")


class OwnerMarks:
    """Bind the mailbox folder of a run the host chose. Reading never makes the file."""

    def __init__(self, mailbox: Path):
        self._path = mailbox / FILE

    def _made(self) -> bool:
        direct(self._path.parent, optional=True)
        for suffix in ("-journal", "-wal", "-shm"):
            direct(self._path.with_name(FILE + suffix), optional=True)
        return direct(self._path, optional=True)

    def _make(self) -> None:
        """Whole at once, so an empty or cut file is always damage and never a new one."""
        self._path.parent.mkdir(exist_ok=True)
        new = self._path.with_name(f".{FILE}.{secrets.token_hex(8)}.new")
        try:
            with closing(sqlite3.connect(new)) as db:
                db.executescript(
                    f"""BEGIN;
                    CREATE TABLE marks (
                        place INTEGER PRIMARY KEY AUTOINCREMENT, item INTEGER NOT NULL UNIQUE,
                        item_ts REAL NOT NULL, note TEXT NOT NULL, revision INTEGER NOT NULL,
                        saved_ts REAL NOT NULL);
                    CREATE TABLE changes (last INTEGER NOT NULL);
                    INSERT INTO changes VALUES (0);
                    PRAGMA user_version={_SCHEMA};
                    COMMIT;"""
                )
            os.rename(new, self._path)
        except FileExistsError:
            pass
        finally:
            new.unlink(missing_ok=True)

    @contextmanager
    def _open(self, *, write: bool = False, make: bool = False, seconds: float | None = None):
        """The checked file in one transaction, or None when no bookmark was ever saved.
        `seconds`: the most all reading in it may take, a wait for another window included."""
        try:
            if not self._made():
                if not make:
                    yield None
                    return
                self._make()
                self._made()
            uri = f"{self._path.as_uri()}?mode=rw"
            wait = 5.0 if seconds is None else seconds
            with closing(sqlite3.connect(uri, uri=True, timeout=wait)) as db, db:
                if seconds is not None:
                    until = time.monotonic() + seconds
                    db.set_progress_handler(lambda: time.monotonic() > until, 10_000)
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if (
                    db.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA
                    or db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
                ):
                    raise MarksUnavailable("The bookmarks file is damaged or of another version.")
                yield db
        except (sqlite3.Error, OSError, ValueError, RuntimeError):
            raise MarksUnavailable("The bookmarks file is unavailable.") from None

    @staticmethod
    def _read(db, rest: str, *args) -> list[Mark]:
        try:
            return [Mark(*row) for row in db.execute(f"SELECT {_COLUMNS} FROM marks {rest}", args)]
        except MarkError:
            raise MarksUnavailable("The bookmarks file is damaged.") from None

    def items(self) -> list[tuple[int, float]]:
        """The number and time of every bookmarked item, for the marks in the stream."""
        with self._open() as db:
            if db is None:
                return []
            return db.execute("SELECT item, item_ts FROM marks ORDER BY item").fetchall()

    def copy(self, dest: Path) -> bool:
        """One moment of the file into the new file `dest`, through SQLite. False, and no file,
        when no bookmark was ever saved. Every bookmark is read first: SQLite finds nothing
        wrong with a changed letter that makes a note unreadable."""
        with self._open(seconds=COPY_SECONDS) as db:
            if db is None:
                return False
            self._read(db, "")
            with closing(sqlite3.connect(dest)) as out:
                db.backup(out)
            return True

    def count(self) -> int:
        """How many there are, every one of them read."""
        with self._open() as db:
            return len(self._read(db, "")) if db is not None else 0

    def page(self, before: int | None = None) -> tuple[list[Mark], int | None]:
        """The newest first, and the place to go on from when there are more."""
        if before is not None:
            check_number(before)
        with self._open() as db:
            if db is None:
                return [], None
            found = self._read(
                db,
                "WHERE place < ? ORDER BY place DESC LIMIT ?",
                before if before is not None else _NUMBER_LIMIT,
                PAGE_LIMIT + 1,
            )
        shown = found[:PAGE_LIMIT]
        return shown, shown[-1].place if len(found) > PAGE_LIMIT else None

    def get(self, item: int) -> Mark | None:
        check_number(item)
        with self._open() as db:
            return self._one(db, item)

    def _one(self, db, item: int) -> Mark | None:
        found = self._read(db, "WHERE item=?", item) if db is not None else []
        return found[0] if found else None

    def _expect(self, db, item: int, revision: int) -> None:
        mark = self._one(db, item)
        if (mark.revision if mark else 0) != revision:
            raise MarkConflict("This bookmark was changed or removed in another window.")

    def save(self, item: int, item_ts: float, note: str, revision: int) -> Mark:
        """`revision`: that of the bookmark being edited, 0 for an item without one. The caller
        has found the item in the run's archive."""
        check_number(item)
        check_number(revision, 0)
        _note(note)
        with self._open(write=True, make=revision == 0) as db:
            self._expect(db, item, revision)
            if not revision:
                count = db.execute("SELECT COUNT(*) FROM marks").fetchone()[0]
                if count >= MARK_LIMIT:
                    raise MarkError(f"A run can have up to {MARK_LIMIT:,} bookmarks.")
            db.execute("UPDATE changes SET last=last+1")
            db.execute(
                """INSERT INTO marks(item, item_ts, note, revision, saved_ts)
                   VALUES (?, ?, ?, (SELECT last FROM changes), ?)
                   ON CONFLICT(item) DO UPDATE SET item_ts=excluded.item_ts, note=excluded.note,
                       revision=excluded.revision, saved_ts=excluded.saved_ts""",
                (item, item_ts, note, time.time()),
            )
            return self._one(db, item)

    def remove(self, item: int, revision: int) -> None:
        check_number(item)
        check_number(revision)
        with self._open(write=True) as db:
            self._expect(db, item, revision)
            db.execute("DELETE FROM marks WHERE item=?", (item,))
