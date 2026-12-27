"""Lessons drafted from the fixes of the shown run, on its "Training data" page. The run's own model
server is asked, one fix at a time, and only while no run is live: it may answer only one at a time.
A start ends this first. Only for this PC, as all training data."""

import io
import tempfile
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from harness import endpoint, own_engine
from harness.control import Control
from harness.details import training as fixes_of
from harness.endpoint import EndpointModel
from harness.lessons import TELL, Lessons, estimate, question, read_answer
from harness.life_folder import harness_running
from harness.model import ModelFatal, ModelUnavailable

from .life import Life, WindowError
from .training import NOTHING_YET, options_of

ROUTE = "/api/training/lessons"
LIST_ROUTE = ROUTE + "/list"
DOWNLOAD_ROUTE = ROUTE + "/download"
FIND_ROUTE = ROUTE + "/find"
STOP_ROUTE = ROUTE + "/stop"
DECIDE_ROUTE = ROUTE + "/decide"
READS = (ROUTE, LIST_ROUTE, DOWNLOAD_ROUTE)
WRITES = (FIND_ROUTE, STOP_ROUTE, DECIDE_ROUTE)
BODY_LIMIT = 512 * 1024
LOOK_SECONDS = 1.0
END_SECONDS = 3.0
MOST_TOKENS = 8192
THINKING_TOKENS = 4096

LIVE = "A run is live. The model server may answer only one at a time, so lessons can be found once no run is live."
STARTING = "A run is being started."
PC_IN_USE = 'The PC switch is on, so the model is left alone. Lessons can be found once it is off.'
CLOUD = "This run uses an online model. Lessons are only made with a server on this PC or in your own network, so that nothing is uploaded."
WITH_RUN = "The model server of this run is started and ended together with the run, so it is off while no run is live. Lessons need a server that runs by itself."
UNKNOWN = "The runs could not be looked at, so nothing was asked."
STOPPED = "Stopped. What was drafted is kept."


class LessonFinding:
    """One for a page server. `locks`: the lock files of every run that this program knows."""

    connect = EndpointModel  # (the tests put another address behind it)

    def __init__(self, life: Life, locks: Callable[[], list[Path]], starting: Callable[[], bool]):
        self._life, self._locks, self._starting = life, locks, starting
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._client: EndpointModel | None = None
        self._thread: threading.Thread | None = None
        self._closed = False
        self._state: dict = {"state": "none"}

    @property
    def _lessons(self) -> Lessons:
        return Lessons(self._life.s.mail_in_dir.parent)

    # -- whether it may be done now

    def _busy(self) -> str:
        try:
            if any(harness_running(path) for path in (self._life.s.lock_path, *self._locks())):
                return LIVE
            if self._starting() or self._life._start_under_way():
                return STARTING
        except Exception:
            return UNKNOWN
        return PC_IN_USE if Control(self._life.s.control_dir).pc_in_use() else ""

    def _server(self) -> own_engine.Engine | None:
        """The engine that the run names, if any. WindowError where its server cannot be asked."""
        s = self._life.s
        if s.cloud:
            raise WindowError(CLOUD)
        if not s.external_inference:
            raise WindowError(WITH_RUN)
        try:
            if not endpoint.origin(s.server_url).startswith("http://"):
                raise WindowError(CLOUD)  # (without encryption only this PC and the own network)
            engine = own_engine.of(s)
        except ValueError as error:
            raise WindowError(str(error)) from None
        if engine and engine.start:
            raise WindowError(WITH_RUN)
        return engine

    def why_not(self) -> str:
        if self._life.db.waiting:
            return NOTHING_YET
        try:
            self._server()
        except WindowError as error:
            return str(error)
        return self._busy()

    # -- for the page

    def look(self) -> dict:
        with self._lock:
            job = dict(self._state)
        lessons = self._lessons
        return {
            "job": job,
            "why_not": "" if job["state"] == "working" else self.why_not(),
            "counts": lessons.counts(),
            "files": lessons.files(),
        }

    def page(self, query: dict) -> dict:
        after = query.get("after", ["0"])[0]
        if not (after.isascii() and after.isdigit() and len(after) < 16):
            raise WindowError("Unexpected fields.")
        found, more = self._lessons.page(query.get("show", ["open"])[0], int(after))
        return {"lessons": found, "more": more}

    def download(self) -> bytes:
        files = self._lessons.files()
        if not files["training"] and not files["held"]:
            raise WindowError("No lesson is approved yet.")
        out = io.BytesIO()
        self._lessons.write(out)
        return out.getvalue()

    def decide(self, body: dict) -> dict:
        kinds = {"id": int, "revision": int, "decision": str, "task": str, "answer": str}
        if body.keys() != kinds.keys() or any(type(body[k]) is not kind for k, kind in kinds.items()):
            raise WindowError("Unexpected fields.")
        was = self._lessons.one(body["id"])
        size = was["tokens"], was["counted"]
        if (body["task"], body["answer"]) != (was["task"], was["answer"]):
            size = self._size(body["task"], body["answer"])
        lesson = self._lessons.decide(
            body["id"], body["revision"], body["decision"], body["task"], body["answer"], *size
        )
        return {"lesson": lesson}

    def _size(self, task: str, answer: str) -> tuple[int, bool]:
        """The server is asked only while it may be, and never beside a draft."""
        text = f"{task}\n{answer}"
        with suppress(Exception):
            engine = None if self._working() else self._server()
            if engine and engine.found.get("answers") and not self._busy():
                with tempfile.TemporaryDirectory(prefix="lessons-") as folder:
                    client = self._connect(engine, folder, lambda: False)
                    with client.http:
                        return _counted(client, text)
        return estimate(text), False

    # -- the work

    def _working(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def find(self, body: dict) -> dict:
        """Ask about every fix of these choices that was not asked about yet."""
        options = options_of(body)
        if why := self.why_not():
            raise WindowError(why)
        engine = self._server()
        with self._lock:
            if self._closed:
                raise WindowError("This page is being closed.")
            if self._working():
                raise WindowError("Lessons are being looked for already.")
            self._stop = stop = threading.Event()
            self._state = {"state": "working", "done": 0, "of": None}
            self._thread = threading.Thread(target=self._work, args=(options, engine, stop), daemon=True)
            self._thread.start()
            threading.Thread(target=self._watch, args=(self._thread, stop), daemon=True).start()
        return self.look()

    def stop(self, body: dict) -> dict:
        if body:
            raise WindowError("Unexpected fields.")
        self.interrupt(STOPPED)
        return self.look()

    def interrupt(self, why: str, wait: float = END_SECONDS) -> None:
        """End it and let go of the server. The fix it was at is asked about again next time."""
        with self._lock:
            thread, client = self._thread, self._client
            if thread is None or not thread.is_alive():
                return
            if not self._stop.is_set():
                self._stop.set()
                self._state = {"state": "stopped", "why": why}
        if client:
            client.cancel()
        if wait:
            thread.join(wait)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self.interrupt(STOPPED)

    def _watch(self, thread: threading.Thread, stop: threading.Event) -> None:
        """A run may also be started outside this page."""
        while thread.is_alive() and not stop.wait(LOOK_SECONDS):
            if (why := self._busy()) and why != UNKNOWN:
                return self.interrupt(f"{STOPPED} {why}", wait=0)

    def _say(self, stop: threading.Event, **state) -> None:
        with self._lock:
            if not stop.is_set():
                self._state = state

    def _connect(self, engine, folder: str, held: Callable[[], bool]) -> EndpointModel:
        """The client a run would have, with a folder of its own, so that nothing it notes down is
        among the files of the run."""
        s = replace(self._life.s, data_dir=Path(folder))
        key = own_engine.key_of(engine) if engine else ""
        found = engine.found if engine else None
        return self.connect(s, held=held, found=found, api_key=(lambda: key) if key else None)

    def _work(self, options: fixes_of.Options, engine, stop: threading.Event) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="lessons-", ignore_cleanup_errors=True) as folder:
                client = self._connect(engine, folder, stop.is_set)
                with client.http:
                    with self._lock:
                        self._client = client
                    self._ask_all(client, options, stop)
        except fixes_of.Cancelled:
            pass
        except (ModelUnavailable, ModelFatal) as error:
            self._say(stop, state="failed", why=f"The model server did not help: {error}. What was drafted is kept.")
        except LookupError:
            self._say(stop, state="failed", why="This archive does not keep its conversations.")
        except Exception as error:
            why = f"That did not work ({type(error).__name__}). What was drafted is kept."
            self._say(stop, state="failed", why=why)
        finally:
            with self._lock:
                self._client = None

    def _ask_all(self, client: EndpointModel, options: fixes_of.Options, stop: threading.Event) -> None:
        def step(_done: int, _of: int) -> None:
            if stop.is_set():
                raise fixes_of.Cancelled

        client.check()
        conn = self._life.db.connection()
        try:
            of = self._lessons.refresh(fixes_of.fixes(conn, options, step=step))
        finally:
            conn.close()
        for done in range(of):
            self._say(stop, state="working", done=done, of=of)
            found = self._lessons.next()
            if found is None:
                break
            number, fix = found
            text = self._asked(client, question(fix))
            step(done, of)
            try:
                draft = read_answer(text)
            except ValueError:
                self._lessons.unreadable(number)
                continue
            size = _counted(client, f"{draft['task']}\n{draft['answer']}") if draft else (0, False)
            self._lessons.answered(number, draft, *size)
        self._say(stop, state="done", of=of)

    def _asked(self, client: EndpointModel, text: str) -> str:
        s = self._life.s
        most = min(MOST_TOKENS, s.context_tokens // 4)
        reply = client.create(
            model=s.model,
            system=[{"type": "text", "text": TELL}],
            messages=[{"role": "user", "content": [{"type": "text", "text": text}]}],
            tools=[],
            max_tokens=most,
            thinking_tokens=min(THINKING_TOKENS, most // 2),
        )
        return "\n".join(b["text"] for b in reply.content if b["type"] == "text")


def _counted(client: EndpointModel, text: str) -> tuple[int, bool]:
    count = client.count_text(text)
    return (estimate(text), False) if count is None else (count, True)
