"""What two runs write to each other goes through here: one small database on the host, outside
both of them and out of reach of both models.

The two members connect at creation (`connect`). A run is known
by its folder, so a copy of it, or a checkpoint of it that becomes a run of its own, is connected to
nothing. There can be one connection for two runs, and any number for one.

A message goes the way of those between a model and the owner (mailbox.py): the run that sends it
records it first, with a mark that it is still to go out, and only then puts it here. The run that
gets it records it in its own archive, and only then says so here (`taken`). Both can be done
again after a crash and change nothing: the id of a message is made with its record, `put` leaves
one that is there as it is, and the reader keeps the ids of those it has.

Nothing here asks for an answer, and nothing is lost when the other run does not work: it is taken
in once that one works again. After the end of a connection nothing goes through it any more, in
neither direction, and what had not been taken in stays here, for the owner to see. A message that
was read here just before the end may still be taken in. Once both runs are permanently removed,
their channel and its messages go too."""

import contextlib
import os
import secrets
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from . import place

FOLDER = "connections"
FILE = "messages.db"
WAIT_SECONDS = 5.0
AT_ONCE = 50
ID = 16

_SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id     TEXT PRIMARY KEY,
    one    TEXT NOT NULL,
    other  TEXT NOT NULL,
    since  REAL NOT NULL,
    ended  REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS connected ON connections(one, other) WHERE ended IS NULL;
CREATE TABLE IF NOT EXISTS messages (
    n           INTEGER PRIMARY KEY AUTOINCREMENT,
    connection  TEXT NOT NULL REFERENCES connections(id),
    id          TEXT NOT NULL,
    sender      TEXT NOT NULL,
    text        TEXT NOT NULL,
    sent        REAL NOT NULL,
    taken       REAL,
    UNIQUE (connection, sender, id)
);
CREATE INDEX IF NOT EXISTS waiting ON messages(connection, sender) WHERE taken IS NULL;
"""


class PeerError(Exception):
    """A connection that cannot be made, or that is not there any more."""


@dataclass(frozen=True)
class Connection:
    id: str
    folder: Path
    since: float


@dataclass(frozen=True)
class Message:
    connection: str
    id: str
    text: str
    sent: float


def home() -> Path:
    """Beside the place file, never inside a run."""
    return (place.HERE.folder or place.NOWHERE) / FOLDER


def new_id() -> str:
    return secrets.token_hex(ID)


def _name(folder: Path) -> str:
    return os.path.normcase(Path(folder).resolve())


class Peers:
    """The connections of all runs. Each use opens the file for itself, so no run can hold up the
    other for longer than one write takes. sqlite3.Error or OSError: it could not be done now."""

    def __init__(self, folder: Path | None = None, wait: float | None = None):
        self.file = (folder or home()) / FILE
        self.wait = wait

    @contextlib.contextmanager
    def _open(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        if write:
            self.file.parent.mkdir(parents=True, exist_ok=True)
        address = f"{self.file.absolute().as_uri()}?mode={'rwc' if write else 'rw'}"
        wait = WAIT_SECONDS if self.wait is None else self.wait
        db = sqlite3.connect(address, uri=True, timeout=wait, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            if write:
                db.execute("BEGIN IMMEDIATE")
                for part in _SCHEMA.split(";\n"):
                    db.execute(part)
            yield db
            if write:
                db.execute("COMMIT")
        finally:
            db.close()

    def connect(self, one: Path, other: Path) -> str:
        """The id of their connection, which is made if there is none."""
        both = sorted((_name(one), _name(other)))
        if both[0] == both[1]:
            raise PeerError("A run cannot be connected to itself.")
        with self._open(write=True) as db:
            there = db.execute(
                "SELECT id FROM connections WHERE one=? AND other=? AND ended IS NULL", both
            ).fetchone()
            if there:
                return there["id"]
            key = new_id()
            db.execute("INSERT INTO connections VALUES(?,?,?,?,NULL)", (key, *both, time.time()))
            return key

    def end(self, key: str) -> None:
        if self.file.is_file():
            with self._open(write=True) as db:
                db.execute(
                    "UPDATE connections SET ended=? WHERE id=? AND ended IS NULL",
                    (time.time(), key),
                )

    def end_all(self, folder: Path, *, deleted: bool = False) -> None:
        """Close the channels of this run. Only permanent removal retires its endpoint.

        An empty endpoint cannot name a run. It records completion of that side even if
        the process exits before the other is removed. A retry cannot retire the other side.
        """
        if place.NOWHERE in self.file.parents:
            return
        try:
            self.file.stat()
        except FileNotFoundError:
            return
        me = _name(folder)
        with self._open(write=True) as db:
            db.execute(
                "UPDATE connections SET ended=? WHERE ended IS NULL AND ? IN (one, other)",
                (time.time(), me),
            )
            if not deleted:
                return
            db.execute("PRAGMA secure_delete=ON")
            for row in db.execute(
                "SELECT id, one, other FROM connections WHERE ? IN (one, other)", (me,)
            ).fetchall():
                key = (row["id"],)
                if row["one"] and row["other"]:
                    column = "one" if row["one"] == me else "other"
                    db.execute(f"UPDATE connections SET {column}='' WHERE id=?", key)
                else:
                    db.execute("DELETE FROM messages WHERE connection=?", key)
                    db.execute("DELETE FROM connections WHERE id=?", key)

    def of(self, folder: Path) -> list[Connection]:
        """The runs that this one is connected to now, the oldest connection first."""
        if not self.file.is_file():
            return []
        me = _name(folder)
        with self._open() as db:
            rows = db.execute(
                "SELECT * FROM connections WHERE ended IS NULL AND ? IN (one, other)"
                " ORDER BY since, id",
                (me,),
            ).fetchall()
        return [
            Connection(row["id"], Path(row["other" if row["one"] == me else "one"]), row["since"])
            for row in rows
        ]

    def put(self, key: str, sender: Path, message: str, text: str, sent: float) -> None:
        """One message on its way, once however often it is put. PeerError: they are not connected
        any more. Another text under an id that is there is never taken for it."""
        me = _name(sender)
        with self._open(write=True) as db:
            there = db.execute(
                "SELECT text FROM messages WHERE connection=? AND sender=? AND id=?",
                (key, me, message),
            ).fetchone()
            if there:
                if there["text"] != text:
                    raise PeerError("Another message has this id.")
                return
            self._still(db, key, me)
            db.execute(
                "INSERT INTO messages(connection, id, sender, text, sent) VALUES(?,?,?,?,?)",
                (key, message, me, text, sent),
            )

    def waiting(self, reader: Path, most: int = AT_ONCE, key: str | None = None) -> list[Message]:
        """What the runs connected to this one have sent and it has not taken in, oldest first, at
        most so many: the rest comes with the next look. With `key`, only over that connection."""
        if not self.file.is_file():
            return []
        me = _name(reader)
        with self._open() as db:
            rows = db.execute(
                "SELECT m.* FROM messages m JOIN connections c ON c.id = m.connection"
                " WHERE m.taken IS NULL AND m.sender != ? AND c.ended IS NULL"
                " AND ? IN (c.one, c.other) AND c.id = coalesce(?, c.id) ORDER BY m.n LIMIT ?",
                (me, me, key, most),
            ).fetchall()
        return [Message(row["connection"], row["id"], row["text"], row["sent"]) for row in rows]

    def newest(self, reader: Path, key: str) -> int:
        """The number of the last message over that connection that `reader` has not taken in, 0
        without one."""
        me = _name(reader)
        with self._open() as db:
            return db.execute(
                "SELECT coalesce(max(m.n), 0) FROM messages m JOIN connections c"
                " ON c.id = m.connection WHERE m.taken IS NULL AND m.connection=? AND m.sender != ?"
                " AND c.ended IS NULL AND ? IN (c.one, c.other)",
                (key, me, me),
            ).fetchone()[0]

    def taken(self, reader: Path, messages: list[Message]) -> None:
        """They stand in the reader's own archive now. This is said also after the connection has
        ended, when it was recorded before."""
        if not messages:
            return
        me, now = _name(reader), time.time()
        with self._open(write=True) as db:
            for one in messages:
                db.execute(
                    "UPDATE messages SET taken=? WHERE connection=? AND id=? AND sender != ?"
                    " AND taken IS NULL AND EXISTS (SELECT 1 FROM connections c"
                    " WHERE c.id = messages.connection AND ? IN (c.one, c.other))",
                    (now, one.connection, one.id, me, me),
                )

    @staticmethod
    def _still(db: sqlite3.Connection, key: str, me: str) -> None:
        there = db.execute(
            "SELECT 1 FROM connections WHERE id=? AND ended IS NULL AND ? IN (one, other)",
            (key, me),
        ).fetchone()
        if there is None:
            raise PeerError("These runs are not connected any more.")
