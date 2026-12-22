"""Planned messages, the automatic backup check and the recovery facts, for the owner's page.

The services are in harness/owner_automation.py and harness/recovery_facts.py. Here they are bound
to one window: its loop asks `step`, which opens no file, waits for nothing and does not raise.
Everything that reads or writes is done in a short worker thread or in the owner's own request.
"""

import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import asdict
from functools import partial
from pathlib import Path

from harness import recovery_facts
from harness.owner_automation import (
    CHECK_DAYS,
    LATE_SECONDS,
    REASONS,
    AmbiguousTime,
    AutomationConflict,
    AutomationError,
    AutomationUnavailable,
    Message,
    OwnerAutomation,
    moment,
)

from . import run_drafts, storage

ROUTE = "/api/automation"
CHECKS_ROUTE = ROUTE + "/checks"
CREATE_ROUTE = ROUTE + "/create"
CHANGE_ROUTE = ROUTE + "/change"
CANCEL_ROUTE = ROUTE + "/cancel"
READS = (ROUTE, CHECKS_ROUTE)
WRITES = (CREATE_ROUTE, CHANGE_ROUTE, CANCEL_ROUTE, CHECKS_ROUTE)
SENDS = (CREATE_ROUTE, CHANGE_ROUTE)
BODY_LIMIT = 1024 * 1024
AGAIN_SECONDS = 60
NOT_HERE = "Planned messages are not available in this window."
FAILED = "The planned messages could not be used now."

_WHEN = {"text", "local", "zone"}
_STATUS = (
    (AmbiguousTime, 422),
    (AutomationConflict, 409),
    (AutomationUnavailable, 503),
    (AutomationError, 400),
)


class Automation:
    """`directory`: the host's own folder outside every run, never named by a page."""

    def __init__(self, server, directory: Path, authorized: Callable):
        self.directory, self.authorized = directory, authorized
        self._server = server
        self._opening = threading.Lock()
        self._listing = threading.Lock()
        self._service: OwnerAutomation | None = None
        self._opener: threading.Thread | None = None
        self._again = 0.0
        self._closing = False
        self._problem = None
        self._seen: tuple = ()
        self._told = {"held": 0, "key": "", "reason": None, "revision": 0}



    def step(self) -> None:
        """At every turn of the loop, so no fault here may leave it."""
        try:
            if self._closing or not self._server._serving():
                return
            if self._service is not None:
                self._service.step(
                    time.time(),
                    admit=self._admit,
                    last_check=partial(storage.last_check, self._server.life, self._check()),
                    start_check=self._start_check,
                )
            if self._waits() and time.monotonic() >= self._again:
                self._again = time.monotonic() + AGAIN_SECONDS
                if self._opener is None or not self._opener.is_alive():
                    self._opener = threading.Thread(
                        target=self._try_open, name="automation-open", daemon=True
                    )
                    self._opener.start()
        except Exception:
            self._problem = FAILED

    def _check(self):
        return self._server.backup_check

    def _start_check(self) -> None:
        if self._server._serving():
            self._check().start()

    def _try_open(self) -> None:
        try:
            self.service()
        except Exception as error:
            self._problem = str(error) if isinstance(error, AutomationError) else FAILED

    def _waits(self) -> bool:
        """For the service, or for its run to begin: opened again then, with the run's own key."""
        return self._service is None or self._service.run_key is None

    def service(self) -> OwnerAutomation:
        with self._opening:
            life = self._server.life
            if self._service is None or (self._waits() and not life.db.waiting):
                self._service = OwnerAutomation(life.s, life.folder, self.directory)
            self._problem = None
            return self._service

    @contextmanager
    def _admit(self):
        """Around one look: a run change waits for it as for a request, and observation mode
        cannot be switched under it. Gives whether that mode is on."""
        change, guard = self._server.transition, self._server._observation

        with change.request(object()) if change else nullcontext(True) as admitted:
            if not admitted:
                raise AutomationUnavailable("The viewer is changing runs.")
            observing = False
            if guard is not None:
                with guard.lock:
                    guard.busy += 1
                    observing = guard.state["enabled"]
            try:
                yield observing
            finally:
                if guard is not None:
                    with guard.lock:
                        guard.busy -= 1
                with suppress(Exception):
                    self._list(self._service)

    def close(self) -> None:
        """Before the run is let go. Waits a few seconds at most for a message in hand."""
        self._closing = True
        with suppress(Exception):
            if self._service is not None:
                self._service.close()



    def _list(self, service: OwnerAutomation) -> list[Message]:
        """What it holds is kept in memory for the poll, which reads no file for it."""
        with self._listing:
            rows = service.messages()
            seen = tuple((row.message_id, row.revision) for row in rows)
            if seen != self._seen:
                self._note(rows, seen)
            return rows

    def _note(self, rows: list[Message], seen: tuple) -> None:
        held = [row for row in rows if row.state == "held"]
        self._seen = seen
        self._told = {
            "held": len(held),
            "key": " ".join(sorted(f"{row.message_id[:8]}.{row.revision}" for row in held)),
            "reason": REASONS[held[0].reason] if len(held) == 1 else None,
            "revision": self._told["revision"] + 1,
        }

    def state(self) -> dict:
        """For the page's poll: memory only."""
        service = self._service
        return {**self._told, "problem": (service and service.problem) or self._problem}

    def planned(self) -> dict:
        """Never raises: what is wrong with the list is told in its place."""
        life = self._server.life
        out = {
            "messages": [],
            "problem": None,
            "begun": True,
            "limit": life.message_limit(),
            "late_minutes": LATE_SECONDS // 60,
        }
        try:
            service = self.service()
            rows = self._list(service)
        except Exception as error:
            return {**out, "problem": str(error) if isinstance(error, AutomationError) else FAILED}
        out["begun"] = service.run_key is not None
        out["messages"] = [_shown(row, service.run_key) for row in rows]
        return out

    def write(self, path: str, body: dict) -> dict:
        service, now = self.service(), time.time()
        if path == CHECKS_ROUTE:
            _only(body, {"every_days", "revision"})
            return _plan(service.set_check_plan(body["every_days"], body["revision"]))
        if path == CANCEL_ROUTE:
            _only(body, {"message_id", "revision"})
            service.cancel(body["message_id"], body["revision"])
            return self.planned()
        second = body.pop("second", None)
        _only(body, {"message_id", *_WHEN, *(("revision",) if path == CHANGE_ROUTE else ())})
        due = moment(body["local"], body["zone"], second=second)
        if path == CHANGE_ROUTE:
            service.change(body["message_id"], body["revision"], body["text"], due, now)
        else:
            service.create(body["message_id"], body["text"], due, now)
        return self.planned()


def _only(body: dict, names: set) -> None:
    if body.keys() != names:
        raise AutomationError("Invalid request.")


def _shown(row: Message, run_key: str | None) -> dict:
    own = row.run_key == run_key
    return {
        "message_id": row.message_id,
        "revision": row.revision,
        "text": row.text,
        "due_ts": row.due_ts,
        "sent_ts": row.attempt_ts if row.state == "sent" else None,
        "state": row.state,
        "reason": REASONS.get(row.reason),
        "own": own,
        "unsure": row.reason == "unconfirmed",
        "can_change": row.state in ("waiting", "held") and own and row.reason != "unconfirmed",
    }


def _plan(plan) -> dict:
    return {**asdict(plan), "choices": CHECK_DAYS}


def _recovery(life) -> dict | None:
    """Of any live run, also in a window without planned messages. Its reasons go by their keys."""
    if not life.mode.live:
        return None
    try:
        found = recovery_facts.facts(life.s, life.folder)
        return {name: found[name] for name in ("automatic", "held_back_by")}
    except Exception:
        return None


def of(server, request) -> Automation | None:
    """The window's, if the host offers it and this request is the owner's."""
    found = server.automation
    if found and server._authorized(request, found.authorized) and found is server.automation:
        return found
    return None


def answer(request, path: str, payload: dict) -> tuple[int, dict]:
    """Status and body for one request of the page. Every reason given is a fixed sentence."""
    server = request.server
    here, write = of(server, request), request.command == "POST"
    try:
        if not write and payload:
            raise AutomationError("Unexpected automation parameters.")
        if path == ROUTE:
            planned = here.planned() if here else None
            return 200, {"planned": planned, "recovery": _recovery(server.life)}
        if here is None:
            return 403, {"error": NOT_HERE}
        return 200, here.write(path, payload) if write else _plan(here.service().check_plan())
    except AutomationError as error:
        status = next(code for kind, code in _STATUS if isinstance(error, kind))
        return status, {"error": str(error)}
    except Exception:
        return 503, {"error": FAILED}


def allowed(server, directory: Path) -> bool:
    folder = server.life.folder
    return (
        run_drafts.eligible(server.life)
        and directory.is_absolute()
        and not (directory.is_relative_to(folder) or folder.is_relative_to(directory))
    )
