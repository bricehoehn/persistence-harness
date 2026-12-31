"""Trusted host handover of stopped managed runs. No HTTP routing or automatic start.

The host owns the listeners. stage(folder) returns a serving, freshly bound staged
WindowServer or cleans up before raising. close_stage(server) closes a failed stage,
including its Life. Both callbacks must be bounded. Keep the retired server until
any current response finishes, then close it and its Life outside that handler.
"""

import threading
import time
import traceback
from contextlib import closing, contextmanager
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from harness import startguard
from harness.life_folder import harness_running
from harness.owner_checkpoints import OwnerCheckpoints, SavedCheckpoint
from harness.run_selection import GOES_ON, OWN_DISK, DiscardTo, RunSelection, Selection

from . import application
from .run_drafts import eligible
from .server import HOST, LOOK_HEADER, WindowServer

LOOK_SECONDS = 5.0
_TRY_SECONDS = 1.0

_REFUSED = {
    "request": "The page shows an older state. Load it again.",
    "preparing": "A run is being prepared. Try again when it is done.",
    "registry": "The run changed or is missing.",
    "opening": "The page of that run could not be opened.",
    "answer": "The page of that run did not answer in time. Try again.",
    "build": "That run cannot be opened by this program.",
    "binding": "The page of that run was not ready. Try again.",
    "requests": "Something else asked for on this page had not ended. Try again.",
    "stop": "A stop was asked for, or this page is closing.",
    "commands": "A start or stop from this page, or a checkpoint, has not ended.",
    "hangs": "The open run does not answer. Stop it first.",
    "saving": "The run that is shown could not be saved first. Try again.",
    "record": "The choice could not be recorded. Try again.",
}


class ActivationError(Exception):
    """The requested handover could not be completed."""


class ActivationUncertain(ActivationError):
    """Keep both listeners and retry reconciliation only."""


def _destination(target: str | DiscardTo) -> str:
    return target.target_id if isinstance(target, DiscardTo) else target


def _start_refused(folder: Path) -> str:
    return startguard.start_refused(folder, rights=False)


def _causes(error: BaseException) -> str:
    """Each error with its place in the code and Windows' number, the last one first. No message:
    it can name a folder."""
    found = []
    while error is not None:
        last = traceback.extract_tb(error.__traceback__)[-1:]
        place = f" at {Path(last[0].filename).name}:{last[0].lineno}" if last else ""
        number = getattr(error, "winerror", None) or getattr(error, "errno", None)
        said = f"{type(error).__name__}{f' {number}' if isinstance(number, int) else ''}{place}"
        found.append(said)
        error = error.__cause__ or error.__context__
    return ", from ".join(found)


def _listening(server: WindowServer, seconds: float) -> bool:
    """A staged viewer should answer on loopback and deny an unauthenticated read. A PC under load
    may need more than one try. Nothing has changed until then."""
    end = time.monotonic() + seconds
    while True:
        try:
            return _look(server)
        except (OSError, HTTPException):
            if server.closing or time.monotonic() >= end:
                raise
            time.sleep(0.05)


def _look(server: WindowServer) -> bool:
    if server.closing or server.socket.getsockname() != (HOST, server.port):
        return False
    with closing(HTTPConnection(HOST, server.port, timeout=_TRY_SECONDS)) as client:

        client.request("GET", "/", headers={"Connection": "close", LOOK_HEADER: server.look_key})
        with client.getresponse() as response:
            response.read(4096)
            return response.status == HTTPStatus.FORBIDDEN


def _recovery(life, service: OwnerCheckpoints) -> str | object | None:
    """A run that works is left as it is: it goes on without its page."""
    if harness_running(life.s.lock_path):
        return GOES_ON
    if life.db.waiting:
        return None
    if life.s.world == "vm":
        return OWN_DISK
    saved = service.save("Before switching runs")
    if type(saved) is not SavedCheckpoint or saved.world != "none":
        raise ActivationError
    folder = service._entries()[saved.checkpoint_id]
    if service._receipt(folder, verify=True) != saved:
        raise ActivationError
    return saved.checkpoint_id


class RunHost:
    """One owner, one selection registry, one active viewer. Never expose servers to clients."""

    def __init__(
        self, registry: RunSelection, server: WindowServer, *, stage, authorized, close_stage
    ):
        self._registry = registry
        self._server = server
        self._stage = stage
        self._authorized = authorized
        self._close_stage = close_stage
        self._busy = threading.Lock()
        self._pending = None
        self._step, self._since, self._look_left = "request", 0.0, LOOK_SECONDS

    def _at(self, step: str) -> None:
        self._step, self._since = step, time.monotonic()

    def _answers(self, server: WindowServer) -> bool:
        self._at("answer")
        try:
            return _listening(server, self._look_left)
        finally:
            self._look_left -= time.monotonic() - self._since

    @contextmanager
    def _operation(self):
        if not self._busy.acquire(blocking=False):
            raise ActivationError("A viewer switch is already in progress.")
        self._look_left = LOOK_SECONDS
        self._at("request")
        source, began = self._server, self._since
        try:
            yield
        except Exception as error:
            now = time.monotonic()
            source.note_line(
                f"The viewer did not switch runs. Step: {self._step}, {now - self._since:.2f} s of "
                f"{now - began:.2f} s. {_causes(error)}"
            )
            if self._pending:
                raise ActivationUncertain("The active viewer could not be confirmed.") from None
            raise ActivationError(_REFUSED[self._step]) from None
        finally:
            self._busy.release()

    def _binding(self, server, folder, owner=None):
        life = server.life
        binding = server._checkpoints
        if (
            server.closing
            or not eligible(life)
            or life.folder != folder
            or life.s.data_dir != folder / "data"
            or life.db.path != life.s.db_path
            or life.db._closed
            or not binding
            or self._authorized(server) is not True
            or owner is not None
            and (owner.server is not server or server.checkpoint_view(owner) is not binding[0])
        ):
            raise ActivationError
        service = binding[0]._service
        if (
            server._checkpoints is not binding
            or type(service) is not OwnerCheckpoints
            or service.world != life.s.world
            or (life.s.world != "none" and application.of(life) is None)
            or not service.is_bound_to(folder)
        ):
            raise ActivationError
        return binding

    def registry_for(self, server: WindowServer) -> RunSelection | None:
        """Owner window only. The caller must also verify the durable route on each request."""


        try:
            if self._pending or server is not self._server or server.transition.state != "open":
                return None
            self._binding(server, server.life.folder)
            return self._registry
        except Exception:
            return None

    @property
    def active(self) -> WindowServer:
        """The viewer that is shown now. Read without waiting."""
        return self._server

    def folders(self) -> dict:
        return self._registry.folders()

    def activate(self, source, current_id, version, target_id, *, owner=None) -> WindowServer:
        """Only an admitted authenticated switch POST may pass its own handler as owner."""
        with self._operation():
            if source.preparing:
                self._at("preparing")
                raise ActivationError
            previous = self._registry.current()
            if (
                self._pending
                or source is not self._server
                or source.transition.state != "open"
                or previous.run_id != current_id
                or type(version) is not int
                or previous.version != version
                or current_id == _destination(target_id)
            ):
                raise ActivationError
            self._at("registry")
            current = self._registry.resolve(current_id)
            self._binding(source, current, owner)
            target = self._registry.resolve(_destination(target_id))
            self._at("opening")
            replacement = self._stage(target)
            if replacement is source or replacement.life is source.life:
                raise ActivationError
            try:
                if replacement.transition.state != "staged" or not self._answers(replacement):
                    raise ActivationError
                self._at("build")


                shown = application.of(replacement.life) is not None
                refused = startguard.build_refusal if shown else _start_refused
                if refused(target):
                    raise ActivationError
                self._at("binding")
                self._binding(replacement, target)
                return self._handover(previous, replacement, target_id, owner)
            finally:
                if not self._pending and self._server is source:
                    self._close_stage(replacement)

    def _last_look(self, replacement, authorized, before_commit) -> bool:
        if not self._answers(replacement):
            return False
        self._at("stop")
        if not (authorized() and before_commit()):
            return False
        self._at("record")
        return True

    def _handover(self, previous, replacement, target_id, owner):
        source = self._server
        old, new = source.life, replacement.life
        outgoing = self._binding(source, old.folder, owner)
        incoming = self._binding(replacement, new.folder)
        if outgoing[2] == incoming[2]:
            raise ActivationError
        proposed = None

        def authorized():
            return (
                self._binding(source, old.folder, owner) is outgoing
                and self._binding(replacement, new.folder) is incoming
                and (owner is None or owner.approves_switch(self, replacement))
            )

        def archive(folder, target):
            nonlocal proposed
            if folder != old.folder or target != new.folder or not authorized():
                raise ActivationError
            self._at("saving")
            key = _recovery(old, outgoing[0]._service)
            self._at("record")
            proposed = Selection(
                _destination(target_id),
                previous.version + 1,
                previous.run_id,
                None if key in (OWN_DISK, GOES_ON) else key,
            )
            return key if key is not None else True

        def commit(old_life, new_life, before_commit):
            if old_life is not old or new_life is not new:
                return False
            self._at("registry")
            result = self._registry.archive_and_select(
                previous.run_id,
                previous.version,
                target_id,
                authorize=archive,
                before_commit=lambda: self._last_look(replacement, authorized, before_commit),
            )
            return True if result == proposed and proposed is not None else None

        self._at("requests")
        try:
            accepted = source.handover_to(replacement, commit, owner=owner)
        except Exception:
            if source.transition.state != "uncertain":
                raise
            accepted = None
        if accepted is None:
            self._pending = (replacement, previous, proposed)
            self._reconcile()
        elif accepted is True:
            self._server = replacement
        if self._server is source:
            self._step = source.transition.why or self._step
            raise ActivationError
        return self._server

    def _reconcile(self):
        replacement, previous, proposed = self._pending
        selected = self._registry.current()
        if selected not in (previous, proposed):
            raise ActivationUncertain
        committed = selected == proposed
        server = replacement if committed else self._server
        self._binding(server, self._registry.resolve(selected.run_id))
        if not self._answers(server) or not self._server.resolve_handover(
            replacement, committed=committed
        ):
            raise ActivationUncertain
        self._server = server
        self._pending = None
