"""The window's way into life.db: read-only, short, and never in the loop's way.

  - opened with mode=ro (and query_only), so the connection cannot write;
  - a finished test life with no write-ahead log left is opened immutable, so
    not even SQLite's shared-memory file is made in its folder;
  - every query is read to the end at once (`rows`), so no read snapshot is left
    open: the loop's writes and checkpoints are never held up;
  - a busy timeout, so a moment of the loop's checkpoint waits instead of failing.
A few connections, pooled."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

BUSY_TIMEOUT_MS = 2000


def connect_read_only(
    db_path: Path, frozen: bool = False, busy_ms: int = BUSY_TIMEOUT_MS
) -> sqlite3.Connection:
    """A connection to life.db that cannot write. `frozen`: the life is finished
    and nothing writes it any more (opened immutable when it has no log file)."""
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(f"there is no {db_path}")
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    wal = db_path.with_name(db_path.name + "-wal")
    if frozen and not wal.exists():
        uri += "&immutable=1"
    db = sqlite3.connect(uri, uri=True, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute(f"PRAGMA busy_timeout={busy_ms}")
    db.execute("PRAGMA query_only=1")
    return db


class ReadOnlyDb:
    """life.db, read-only, through a few pooled connections. (The server makes a
    thread per browser connection, so a connection per thread would pile up
    over weeks; a pool keeps at most POOL_IDLE of them open.)"""

    POOL_IDLE = 4

    def __init__(self, db_path: Path, frozen: bool = False, *, wait_for_archive: bool = False):
        self.path = Path(db_path)
        self.frozen = frozen
        self._idle: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._closed = False
        self._waiting = wait_for_archive and not frozen
        if not self._waiting:
            self._idle.append(connect_read_only(self.path, frozen))

    @property
    def waiting(self) -> bool:
        """Only a new live folder can wait. Never mask a lost archive after attaching."""
        if not self._waiting:
            return False
        with self._lock:
            if self._waiting and self.path.is_file() and not self._closed:
                conn = connect_read_only(self.path)
                try:

                    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    if {"state", "items", "contexts"} <= {row[0] for row in tables}:
                        self._idle.append(conn)
                        self._waiting = False
                finally:
                    if self._waiting:
                        conn.close()
            return self._waiting

    def rows(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        """Every row of one query, read at once."""
        if self.waiting:
            return []
        with self._lock:
            conn = self._idle.pop() if self._idle else None
        if conn is None:
            conn = connect_read_only(self.path, self.frozen)
        try:


            return conn.execute(sql, args).fetchall()
        finally:
            if conn.in_transaction:
                conn.rollback()
            with self._lock:
                keep = not self._closed and len(self._idle) < self.POOL_IDLE
                if keep:
                    self._idle.append(conn)
            if not keep:
                conn.close()

    def one(self, sql: str, *args: Any) -> Optional[sqlite3.Row]:
        rows = self.rows(sql, *args)
        return rows[0] if rows else None

    def value(self, sql: str, *args: Any, default: Any = None) -> Any:
        row = self.one(sql, *args)
        return default if row is None or row[0] is None else row[0]

    def connection(self) -> sqlite3.Connection:
        """A connection of its own, read-only (for a test, or a long read such as
        the stats); the caller closes it."""
        return connect_read_only(self.path, self.frozen)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            idle, self._idle = self._idle, []
        for conn in idle:
            try:
                conn.close()
            except sqlite3.Error:
                pass
