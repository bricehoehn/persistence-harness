"""Embedding what is new in the archive in the background (Settings.embed_background).

The worker creates vectors for semantic search during pauses and waits for external
tools (Settings.embed_during_calls, OUTSIDE_CALLS). It yields when the loop resumes,
the PC switch holds the model, or a stop is requested. It shares the foreground
embedding model. A low disk hold prevents indexing writes.

Its work is in small steps, each one call to the model of at most search.CALL_ROWS passages
and CALL_CHARS characters (one long passage, about half a second on this PC), with a look at
its stop and at the loop before each. What it makes goes into the
searcher's VectorCache at once, so if the loop needs the same passages first it takes them
from there. It writes them to the archive's database (table chunks only) through a
connection of its own, in one short transaction per slice, only while the loop waits, and
never takes a lock of the loop's: the database's write lock is tried for WRITE_WAIT at a time,
again only while still allowed. A stop ends it at its next look (at most one call to the
model, whose end is not waited for); an emergency stop ends the process, and with it this
thread, which holds nothing a later start needs (a transaction cut off is rolled back by
SQLite; what it had not written is made again).

An error never reaches the loop; the worker tries again, after 1 s, then 2, 4 ... at most a
minute apart. Each distinct error is said in the host log once (at most SAID_ERRORS of them),
then a line every TELL_AGAIN_SECONDS while it keeps failing, and one when it works again; and
the state is kept in data/indexing.json (STATE_FILE: errors, since when, the last one), which
`owner status` shows."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from .activity import IndexerHeld
from .search import (
    CHUNK_CHARS,
    PENDING_PAGE,
    WRITE_ROWS,
    BlankTail,
    Searcher,
    pending_pieces,
    pending_rows,
    vectors_for,
    write_chunks,
)

POLL_SECONDS = 1.0

CALL_CHARS = CHUNK_CHARS
WRITE_WAIT = 0.25
INDEX_WAIT = 1.0




OUTSIDE_CALLS = ("shell", "read_page", "web_search", "desktop")


SAID_ERRORS = 20
ERROR_CHARS = 300
TELL_AGAIN_SECONDS = 600.0



STATE_FILE = "indexing.json"


class Indexer:
    """Index new archive items while the loop waits. Only Harness.run starts the thread."""

    def __init__(self, searcher: Searcher, db_path: Path, host_log: Callable[[str], None],
                 state_path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self.searcher = searcher
        self.db_path = Path(db_path)
        self._host_log = host_log
        self.state_path = Path(state_path) if state_path is not None else None
        self._clock = clock
        self.disk_held: Callable[[], bool] | None = None
        self._free = threading.Event()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._said: set[str] = set()
        self._told_at: Optional[float] = None
        self._failing_since: Optional[float] = None
        self._last_error: Optional[tuple[float, str]] = None

        self.written = 0
        self.calls = 0
        self.longest_call = 0.0
        self.errors = 0
        self._blank_tail: BlankTail | None = None



    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive() and not self._stop.is_set():
            return
        self._stop = threading.Event()
        if self.state_path is not None:
            try:
                self.state_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._thread = threading.Thread(target=self._run, args=(self._stop,),
                                        name="indexing", daemon=True)
        self._thread.start()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def loop_busy(self, busy: bool) -> None:
        """Whether the loop is working (True) or waiting (False)."""
        if busy:
            self._free.clear()
        elif not self._free.is_set():
            self._free.set()
            self._wake.set()

    def close(self, wait: float = 0.0) -> None:
        """Request a stop at the next gate and wait at most `wait` seconds for the thread."""
        self._stop.set()
        self._free.clear()
        self._wake.set()
        thread = self._thread
        if thread is not None and wait > 0:
            thread.join(wait)



    def _held(self, stop: threading.Event) -> bool:
        return stop.is_set() or not self._free.is_set()

    def _gate(self, stop: threading.Event) -> None:
        if self._held(stop):
            raise IndexerHeld()

    def _ready(self, stop: threading.Event) -> bool:
        if not self._free.wait(0.2) or stop.is_set():
            return False
        if self.disk_held and self.disk_held():
            stop.wait(POLL_SECONDS)
            return False
        return not self._held(stop)

    def _run(self, stop: threading.Event) -> None:
        db: Optional[sqlite3.Connection] = None
        backoff = 0.0
        try:
            while not stop.is_set():
                if not self._ready(stop):
                    continue
                try:
                    if db is None:
                        db = self._connect()
                    self._wake.clear()
                    worked = self._slice(db, stop)
                    backoff = 0.0
                    if self._failing_since is not None and worked:


                        self._works_again()
                except IndexerHeld:
                    continue
                except Exception as e:
                    self._failed(e)
                    if db is not None:
                        try:
                            db.close()
                        except Exception:
                            pass
                        db = None
                    backoff = min(60.0, max(1.0, 2 * backoff))
                    stop.wait(backoff)
                    continue
                if not worked and not stop.is_set():
                    self._wake.wait(POLL_SECONDS)
        finally:
            if db is not None:
                try:
                    db.close()
                except Exception:
                    pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, isolation_level=None, timeout=WRITE_WAIT,
                             check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    def _slice(self, db: sqlite3.Connection, stop: threading.Event) -> bool:
        """The next items with no vectors, up to about WRITE_ROWS passages (at least one
        whole item), embedded and written. False when there was nothing to do."""
        s = self.searcher
        model = s.embedder.name
        pieces: list[tuple[int, int, int, str]] = []
        self._gate(stop)
        tail = BlankTail.resume(db, model, s.embed_cap_chars, self._blank_tail)
        if not db.in_transaction:
            self._blank_tail = tail
        while True:
            self._gate(stop)

            limit = PENDING_PAGE - tail.count % PENDING_PAGE
            count = 0
            with closing(pending_rows(db, model, tail.after, limit)) as rows:
                for row in rows:
                    self._gate(stop)
                    count += 1
                    item = pending_pieces(db, row, tail.cap)
                    tail.advance(row["id"], bool(item))
                    pieces += item
                    if len(pieces) >= WRITE_ROWS:
                        break
            if pieces:
                break
            if count < limit:
                return False
        vecs = vectors_for(s.embedder, s.cache, [p[3] for p in pieces],
                           gate=lambda: self._gate(stop), call=lambda texts: self._call(texts, stop),
                           chars=CALL_CHARS)
        self._write(db, model, pieces, vecs, stop)
        return True

    def _call(self, texts: list[str], stop: threading.Event) -> np.ndarray:
        if self.disk_held and self.disk_held():
            raise IndexerHeld()
        emb: Any = self.searcher.embedder
        t0 = time.perf_counter()
        if hasattr(emb, "background"):
            out = emb.background(emb.inner.embed, texts, INDEX_WAIT, lambda: self._held(stop))
        else:
            out = emb.embed(texts)
        took = time.perf_counter() - t0
        self.calls += 1
        self.longest_call = max(self.longest_call, took)
        return out

    def _write(self, db: sqlite3.Connection, model: str, pieces, vecs, stop) -> None:
        """One short transaction, only while the loop waits: the write lock tried for
        WRITE_WAIT at a time. Held (the loop at work, a stop): nothing is written; what was
        made stays in the cache, for the loop or the next slice."""
        while True:
            self._gate(stop)
            if self.disk_held and self.disk_held():
                raise IndexerHeld()
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as e:
                if "locked" in str(e) or "busy" in str(e):
                    continue
                raise
            try:


                self._gate(stop)
                n = write_chunks(db, model, pieces, vecs)
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            self.written += n
            return

    def _failed(self, e: Exception) -> None:
        """An error of a try: counted; said in the host log if not said before (at most
        SAID_ERRORS distinct ones), else once every TELL_AGAIN_SECONDS while it keeps failing;
        kept for the owner (STATE_FILE). Never raises."""
        try:
            self.errors += 1
            what = " ".join(f"{type(e).__name__}: {e}".split())[:ERROR_CHARS]
            now = self._clock()
            if self._failing_since is None:
                self._failing_since = now
            self._last_error = (now, what)
            mono = time.monotonic()
            if what not in self._said and len(self._said) < SAID_ERRORS:
                self._said.add(what)
                self._told_at = mono
                self._tell(
                    f"the indexing of new archive items failed (tried again after a while): {what}"
                )
            elif self._told_at is None or mono - self._told_at >= TELL_AGAIN_SECONDS:
                self._told_at = mono
                self._tell(f"the indexing of new archive items is still failing: {self.errors} "
                           f"errors in this run, failing since {_hms(self._failing_since)}; the "
                           f"last: {what}")
            self._keep_state()
        except Exception:
            pass

    def _works_again(self) -> None:
        try:
            self._tell(f"the indexing of new archive items works again (failing since "
                       f"{_hms(self._failing_since)}; {self.errors} errors in this run)")
            self._failing_since = None
            self._told_at = None
            self._keep_state(again=self._clock())
        except Exception:
            pass

    def _keep_state(self, again: Optional[float] = None) -> None:
        """STATE_FILE, written whole (a new file put in place), for `owner status`."""
        if self.state_path is None:
            return
        try:
            state = {"errors": self.errors, "failing_since": self._failing_since,
                     "last_error_ts": self._last_error[0] if self._last_error else None,
                     "last_error": self._last_error[1] if self._last_error else None,
                     "works_again_ts": again}
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    def _tell(self, text: str) -> None:
        try:
            self._host_log(text)
        except Exception:
            pass


def _hms(ts: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "?"
