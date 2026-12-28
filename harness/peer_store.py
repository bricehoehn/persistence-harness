"""The connections of this PC's runs to AIs in other harnesses, and what went through them.

One SQLite file in this PC's own folder, beside the place file and never inside a run. So a backup
of a run holds no key, and loading an old checkpoint of a run never sets back which messages have
been seen or which number is the next: what came once is never taken again.

Each connection belongs to one run: the one in that folder with that very archive. A folder used
anew, or a copy of a run, has none of the old one's. The keys are kept as the keys of cloud models
are (windows_secret), and are deleted when the connection ends.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from . import place
from .windows_secret import protect, unprotect

FOLDER = Path("storage") / "peer"
FILE = "peer.db"
FORM = 1
BUSY_SECONDS = 2.0

INVITED, ASKED, JOINING, OPEN, ENDED = "invited", "asked", "joining", "open", "ended"
ALIVE = (INVITED, ASKED, JOINING, OPEN)

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id TEXT PRIMARY KEY,
    run TEXT NOT NULL, begun TEXT,
    made REAL NOT NULL, state TEXT NOT NULL, inviter INTEGER NOT NULL,
    name TEXT NOT NULL,
    relay TEXT NOT NULL, room TEXT NOT NULL, until REAL,
    keys BLOB,
    peer_box BLOB, peer_sign BLOB, code TEXT, version INTEGER NOT NULL DEFAULT 1,
    paused_here INTEGER NOT NULL DEFAULT 0, paused_there INTEGER NOT NULL DEFAULT 0,
    per_hour INTEGER NOT NULL, per_day INTEGER NOT NULL, gap REAL NOT NULL,
    next_seq INTEGER NOT NULL DEFAULT 1, seen_to INTEGER NOT NULL DEFAULT 0,
    opened REAL, ended REAL, ended_how TEXT,
    problem TEXT NOT NULL DEFAULT '', reached REAL, peer_seen REAL, peer_left INTEGER NOT NULL DEFAULT 0,
    refused INTEGER NOT NULL DEFAULT 0, unknown INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    connection TEXT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
    way TEXT NOT NULL,              -- in | out
    seq INTEGER NOT NULL, mid TEXT NOT NULL, kind TEXT NOT NULL, text TEXT,
    made REAL NOT NULL,             -- in: when it came here; out: when it was written
    said REAL,                      -- in: when it was written, by the other side's clock
    state TEXT NOT NULL,            -- out: queued | sent | got | refused | lost | unsure; in: held | taken | missed | dropped | done
    moved REAL,                     -- when it came into that state
    tried REAL,                     -- out: when it was last given to the relay
    sealed BLOB,
    UNIQUE (connection, way, seq), UNIQUE (connection, way, mid)
);
CREATE INDEX IF NOT EXISTS messages_state ON messages(connection, way, state);
CREATE TABLE IF NOT EXISTS events (
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    connection TEXT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
    ts REAL NOT NULL, what TEXT NOT NULL, seq INTEGER, told INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS relays (url TEXT PRIMARY KEY, key BLOB NOT NULL);
"""


class StoreProblem(Exception):
    """The words are for the owner."""


def home() -> Path:
    return (place.HERE.folder or place.NOWHERE) / FOLDER


def run_name(folder: Path) -> str:
    return os.path.normcase(str(Path(folder).resolve()))


def begun(db) -> str | None:
    """A mark of the archive in this run's folder, the same for as long as it is that one. None:
    nothing is in it yet."""
    row = db.execute("SELECT id, ts FROM items ORDER BY id LIMIT 1").fetchone()
    return mark_of(row[0], row[1]) if row else None


def mark_of(item: int, ts: float) -> str:
    """From the first item of an archive."""
    return hashlib.sha256(f"{item}\0{ts!r}".encode()).hexdigest()[:32]


def pack(said: dict) -> bytes:
    return protect(json.dumps(said).encode())


def unpack(raw: bytes) -> dict:
    return json.loads(unprotect(raw))


@contextlib.contextmanager
def opened(folder: Path | None = None, *, make: bool = False) -> Iterator[sqlite3.Connection | None]:
    """A connection of its own to the file. None where there is no file and none is to be made, so
    that a PC without any connection never gets one."""
    folder = folder or home()
    path = folder / FILE
    if not make and not path.is_file():
        yield None
        return
    if make:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)  # Windows: the account's own folder anyway
    db = sqlite3.connect(path, timeout=BUSY_SECONDS, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        form = db.execute("PRAGMA user_version").fetchone()[0]
        if form > FORM:
            raise StoreProblem(
                "The connections to other AIs on this PC were made by a newer version of the"
                " program. Update this one."
            )
        if form < FORM:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute(f"PRAGMA user_version={FORM}")
        yield db
    finally:
        db.close()


@contextlib.contextmanager
def writing(db: sqlite3.Connection) -> Iterator[None]:
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


def of_run(db: sqlite3.Connection, run: Path, archive_mark: str | None) -> list[sqlite3.Row]:
    """The connections of this run, the newest first. One made before the run had begun becomes this
    archive's here."""
    name = run_name(run)
    if archive_mark is not None:
        db.execute(
            "UPDATE connections SET begun=? WHERE run=? AND begun IS NULL", (archive_mark, name)
        )
    return db.execute(
        "SELECT * FROM connections WHERE run=? AND begun IS ? ORDER BY made DESC, rowid DESC",
        (name, archive_mark),
    ).fetchall()


def alive(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    return [row for row in rows if row["state"] in ALIVE]
