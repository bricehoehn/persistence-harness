"""The owner's training data on the page: counted and made at the PC, downloaded there once, then
removed. Only for this PC: the server refuses an added device (Handler._training_request)."""

import tempfile
import threading
import time

from harness.details import training

from .life import Life, WindowError

ROUTE = "/api/training"
MAKE_ROUTE = ROUTE + "/make"
CANCEL_ROUTE = ROUTE + "/cancel"
DOWNLOAD_ROUTE = ROUTE + "/download"
READS = (ROUTE, DOWNLOAD_ROUTE)
WRITES = (MAKE_ROUTE, CANCEL_ROUTE)
ROUTES = frozenset((*READS, *WRITES))
BODY_LIMIT = 1024
KEPT_SECONDS = 30 * 60.0
FULL = "There is too little free space on the drive with the temporary files. At least 1 GB must stay free."
NOTHING_YET = "Nothing is recorded yet."


def options_of(body: dict) -> training.Options:
    if body.keys() - {"peer"} != {"first", "last", "every_model", "messages"}:
        raise WindowError("Unexpected fields.")
    for name in ("first", "last"):
        if body[name] is not None and (type(body[name]) is not int or not 0 < body[name] < 2**53):
            raise WindowError("Give the contexts as whole numbers.")
    if None not in (body["first"], body["last"]) and body["first"] > body["last"]:
        raise WindowError("The first context comes after the last one.")
    if any(type(body.get(k, False)) is not bool for k in ("every_model", "messages", "peer")):
        raise WindowError("Unexpected fields.")
    return training.Options(**body)


class Training:
    """One export at a time, for one viewer. Its file is a temporary one that Windows removes when
    it is closed, also after a crash."""

    def __init__(self, life: Life):
        self._life = life
        self._lock = threading.Lock()
        self._number = 0
        self._stop = threading.Event()
        self._closed = False
        self._file = None
        self._timer: threading.Timer | None = None
        self._state: dict = {"state": "none"}

    def look(self) -> dict:
        life = self._life
        with self._lock:
            made = dict(self._state)
        if life.db.waiting:
            return {"waiting": True, "made": made}
        conn = life.db.connection()
        try:
            return {**training.overview(conn), "made": made}
        finally:
            conn.close()

    def make(self, body: dict) -> dict:
        """Begin to count and to write the file. What was made before is removed."""
        options = options_of(body)
        if self._life.db.waiting:
            raise WindowError(NOTHING_YET)
        with self._lock:
            if self._closed:
                raise WindowError("This page is being closed.")
            self._drop()
            self._number += 1
            self._stop = threading.Event()
            self._state = {"state": "working", "number": self._number, "done": 0, "of": None}
            given = self._number, options, self._stop
            made = dict(self._state)
        threading.Thread(target=self._work, args=given, daemon=True).start()
        return {"made": made}

    def cancel(self, body: dict) -> dict:
        if body:
            raise WindowError("Unexpected fields.")
        with self._lock:
            self._drop()
            self._state = {"state": "none"}
        return {"made": {"state": "none"}}

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._drop()
            self._state = {"state": "none"}

    def _drop(self) -> None:
        self._stop.set()
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._file:
            self._file.close()
            self._file = None

    def _say(self, number: int, **state) -> bool:
        """False when another one was begun since, or this one was called off."""
        with self._lock:
            if number != self._number or self._stop.is_set():
                return False
            self._state = {"number": number, **state}
            return True

    def _work(self, number: int, options: training.Options, stop: threading.Event) -> None:
        def step(done: int, of: int, counts: dict) -> None:
            if stop.is_set():
                raise training.Cancelled
            self._say(number, state="working", done=done, of=of, counts=dict(counts))
            time.sleep(0.002)  # (the page and its stops go first)

        file = None
        why = "The file could not be made. Try again."
        try:
            file = tempfile.TemporaryFile(prefix="training-data-")
            conn = self._life.db.connection()
            try:
                counts = training.write(conn, file, options, now=time.time(), step=step)
            finally:
                conn.close()
            size = file.seek(0, 2)
            with self._lock:
                if number == self._number and not stop.is_set():
                    self._file, file = file, None
                    self._state = {"state": "ready", "number": number, "counts": counts, "bytes": size}
                    self._timer = threading.Timer(KEPT_SECONDS, self._expire, (number,))
                    self._timer.daemon = True
                    self._timer.start()
            return
        except training.Cancelled:
            return
        except training.NoSpace:
            why = FULL
        except LookupError:
            why = "This archive does not keep its conversations."
        except OSError as error:
            why = FULL if error.errno == 28 else why
        except Exception as error:
            why = f"The file could not be made ({type(error).__name__}). Try again."
        finally:
            if file:
                file.close()
        self._say(number, state="failed", why=why)

    def _expire(self, number: int) -> None:
        self._gone(number, "expired")

    def _gone(self, number: int, state: str) -> None:
        with self._lock:
            if number == self._number and self._file:
                counts = self._state.get("counts")
                self._drop()
                self._state = {"state": state, "number": number, "counts": counts}

    def size(self, number: int) -> int:
        with self._lock:
            if number != self._number or not self._file:
                raise WindowError("This file is no longer there. Count again to make a new one.")
            return self._state["bytes"]

    def piece(self, number: int, at: int, size: int) -> bytes:
        """Nothing once the file is gone."""
        with self._lock:
            if number != self._number or not self._file:
                return b""
            self._file.seek(at)
            return self._file.read(size)

    def downloaded(self, number: int) -> None:
        self._gone(number, "downloaded")
