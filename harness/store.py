"""One SQLite file holds everything the harness records."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL    NOT NULL,
    context_no  INTEGER,
    kind        TEXT    NOT NULL,
    source      TEXT    NOT NULL,
    origin      TEXT,
    text        TEXT    NOT NULL,
    searchable  INTEGER NOT NULL DEFAULT 1,
    meta        TEXT
);
CREATE INDEX IF NOT EXISTS items_ts ON items(ts);
CREATE INDEX IF NOT EXISTS items_ctx ON items(context_no);
-- Search counts the searchable items at every search and recall (`Searcher._rare`):
-- with this it reads the index, not every long text (128 ms to 6 at 200,000 items).
CREATE INDEX IF NOT EXISTS items_searchable ON items(searchable);

-- The archive is never edited.
CREATE TRIGGER IF NOT EXISTS items_no_update BEFORE UPDATE ON items
BEGIN SELECT RAISE(ABORT, 'the archive is append-only'); END;
CREATE TRIGGER IF NOT EXISTS items_no_delete BEFORE DELETE ON items
BEGIN SELECT RAISE(ABORT, 'the archive is append-only'); END;

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    text, content='items', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS items_fts_insert AFTER INSERT ON items
WHEN new.searchable = 1
BEGIN INSERT INTO items_fts(rowid, text) VALUES (new.id, new.text); END;

CREATE TABLE IF NOT EXISTS chunks (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id  INTEGER NOT NULL,
    start    INTEGER NOT NULL,
    stop     INTEGER NOT NULL,
    model    TEXT    NOT NULL,
    vec      BLOB    NOT NULL,
    dtype    TEXT                -- f16, or NULL for the float32 vectors of older lives
);
CREATE INDEX IF NOT EXISTS chunks_item ON chunks(item_id);

CREATE TABLE IF NOT EXISTS recall_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, context_no INTEGER, item_id INTEGER NOT NULL,
    rank INTEGER NOT NULL, score REAL NOT NULL, cue TEXT,
    similarity REAL,                -- how close the match was (cosine)
    kind TEXT,                      -- the kind of item surfaced
    trigger TEXT                    -- what set it off: start | mail | read_mail | alarm | pause | activity
);

CREATE TABLE IF NOT EXISTS contexts (
    no INTEGER PRIMARY KEY,
    started_ts REAL NOT NULL, ended_ts REAL,
    first_item INTEGER, last_item INTEGER,
    notes_version INTEGER, system_json TEXT,
    asked_item INTEGER,             -- last archive item before the journal entry was asked for
    ending TEXT,                    -- turnover | guard_reset
    recap TEXT                      -- written | none: <why no journal entry was saved>
);

-- Every time the loop guard acted in a context.
CREATE TABLE IF NOT EXISTS guard_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, context_no INTEGER NOT NULL,
    kind TEXT NOT NULL,             -- circling | same_call | backstop
    fact TEXT NOT NULL,             -- the plain fact, as told to him
    counted INTEGER NOT NULL,       -- 1 if it counts towards ending the context
    first_item INTEGER,             -- first archive item of the reply it acted on
    clean_chars INTEGER,            -- thinking of that reply written before the trouble
    stream TEXT                     -- thinking | text: where it acted (none for a call)
);

-- What was answering: model file, engine build, settings. One row per distinct setup.
CREATE TABLE IF NOT EXISTS stamps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, json TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    context_no INTEGER NOT NULL, seq INTEGER NOT NULL,
    role TEXT NOT NULL, content TEXT NOT NULL,
    UNIQUE(context_no, seq)
);

CREATE TABLE IF NOT EXISTS tool_runs (
    tool_use_id TEXT PRIMARY KEY,
    context_no INTEGER NOT NULL, name TEXT NOT NULL, input TEXT NOT NULL,
    started_ts REAL NOT NULL, finished_ts REAL,
    status TEXT NOT NULL,           -- started | done | interrupted
    result TEXT, extra TEXT
);

CREATE TABLE IF NOT EXISTS notes_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, context_no INTEGER, via TEXT NOT NULL,
    text TEXT NOT NULL, chars INTEGER NOT NULL,
    added INTEGER NOT NULL, removed INTEGER NOT NULL,
    large_deletion INTEGER NOT NULL DEFAULT 0, item_id INTEGER
);

-- The model server's count of tokens in a text of his notes file (each version saved, and
-- what was shown of it), by the text's sha256: used when the server cannot be asked.
CREATE TABLE IF NOT EXISTS notes_tokens (
    sha256 TEXT PRIMARY KEY, tokens INTEGER NOT NULL, ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, context_no INTEGER,
    first_item INTEGER, last_item INTEGER,
    item_id INTEGER, path TEXT, text TEXT NOT NULL,
    edit_of INTEGER                 -- set when this row is his later edit of that entry's file
);

CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, day TEXT NOT NULL, model TEXT NOT NULL, context_no INTEGER,
    status TEXT NOT NULL,           -- reserved (begun) | settled (its reply came back)
    reserved_usd REAL NOT NULL, cost_usd REAL,     -- always 0: the life spends no money
    input_tokens INTEGER, cache_write_5m INTEGER, cache_write_1h INTEGER,
    cache_read INTEGER, output_tokens INTEGER,
    seconds REAL, stamp_id INTEGER,
    tokens_per_second REAL          -- the server's own measure of writing speed, if it gave one
);
CREATE INDEX IF NOT EXISTS calls_day ON calls(day);

CREATE TABLE IF NOT EXISTS alarms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    due_ts REAL NOT NULL, note TEXT NOT NULL, set_ts REAL NOT NULL, fired_ts REAL
);

CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""



ADDED_COLUMNS = (("guard_log", "stream", "TEXT"),
                 ("calls", "tokens_per_second", "REAL"),
                 ("chunks", "dtype", "TEXT"))




BUSY_TIMEOUT_SECONDS = 60.0
CHECKPOINT_WAIT_MS = 2000


class Store:
    _worker = False

    def __init__(
        self,
        path: Path | str,
        clock: Callable[[], float] = time.time,
        read_only: bool = False,
        busy_seconds: float = BUSY_TIMEOUT_SECONDS,
        *,
        checked_writer: sqlite3.Connection | None = None,
    ):
        """`busy_seconds`: how long a statement waits for another connection's write (the
        emergency stop's step 4 gives it only the time it has left)."""
        self.path = str(path)
        self.clock = clock
        self.failed = False
        self._in_tx = False
        self._tx_owner: Optional[object] = None
        if read_only or self._worker:


            mode = "ro" if read_only else "rw"
            self.db = sqlite3.connect(
                f"{Path(path).resolve().as_uri()}?mode={mode}",
                uri=True,
                isolation_level=None,
                timeout=busy_seconds,
            )
            self.db.row_factory = sqlite3.Row
            if not read_only:
                try:
                    self.db.execute("PRAGMA synchronous=FULL")
                except BaseException:
                    self.db.close()
                    raise
            return


        self.db = checked_writer or sqlite3.connect(
            self.path, isolation_level=None, timeout=busy_seconds
        )
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")


        schema = f"BEGIN IMMEDIATE;\n{SCHEMA}\nCOMMIT;" if checked_writer else SCHEMA
        self.db.executescript(schema)
        self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """Columns added since a life's file was made."""
        for table, column, kind in ADDED_COLUMNS:
            have = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if column not in have:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @contextlib.contextmanager
    def tx(self):
        """All-or-nothing block. Nested use joins the outer block.

        An interrupt just after BEGIN or a failed COMMIT can leave the write open.
        Roll back only while SQLite still has the transaction. An interrupt just
        after a successful COMMIT leaves the write intact.
        """
        if self._in_tx:
            yield
            return




        mine = object()
        self._tx_owner = mine
        try:
            self.db.execute("BEGIN IMMEDIATE")
            self._in_tx = True
            yield
            if self._tx_owner is mine:
                self.db.execute("COMMIT")
        except BaseException as error:
            if self._tx_owner is mine and self.db.in_transaction:
                try:
                    self.db.execute("ROLLBACK")
                except sqlite3.Error as failure:

                    self.failed = True
                    error.add_note(f"ROLLBACK failed ({failure}). Closing the connection.")
                    self.close()
            raise
        finally:
            if self._tx_owner is mine:
                self._in_tx = False
                self._tx_owner = None

    def settle(self) -> bool:
        """Outside every block of `tx` (the end of a run, a shutdown): a transaction still
        open there was left by an interrupt (a stop at once) that landed between BEGIN and
        the block that rolls back, wherever exactly (right after BEGIN, or in contextlib's
        own __enter__ after the block's generator had yielded). What it held was never
        finished, so it is rolled back, and the block's flag is reset. True if one was."""
        open_ = self.db.in_transaction
        if open_:
            self.db.execute("ROLLBACK")
        self._in_tx = False
        self._tx_owner = None
        return open_

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set(self, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT INTO state(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    def checkpoint(self) -> Optional[tuple]:
        """Fold the write-ahead log into the database and cut it back to nothing
        (TRUNCATE). SQLite's own checkpoints never shrink the log file, and one
        cannot pass a reader in the middle of a read. Here a reader still busy after
        CHECKPOINT_WAIT_MS only leaves it for the next time. Never raises; returns
        SQLite's (busy, log pages, pages written), or None when it was not tried."""
        if self._in_tx:
            return None
        try:
            self.db.execute(f"PRAGMA busy_timeout={CHECKPOINT_WAIT_MS}")
            try:
                return tuple(self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
            finally:
                self.db.execute(f"PRAGMA busy_timeout={int(BUSY_TIMEOUT_SECONDS * 1000)}")
        except sqlite3.Error:
            return None

    def close(self) -> None:
        self.db.close()


class WorkerStore(Store):
    """A writer in another thread, after startup initialized the archive."""

    _worker = True
