"""Trusted host handover of stopped portable runs. No HTTP routing or automatic start.

The host owns the listeners. stage(folder) returns a serving, freshly bound staged
WindowServer or cleans up before raising. close_stage(server) closes a failed stage,
including its Life. Both callbacks must be bounded. Keep the retired server until
any current response finishes, then close it and its Life outside that handler.
"""

import threading
from contextlib import closing, contextmanager
from http import HTTPStatus
from http.client import HTTPConnection

from harness import startguard
from harness.owner_checkpoints import OwnerCheckpoints, SavedCheckpoint
from harness.run_selection import DiscardTo, RunSelection, Selection

from .run_drafts import eligible
from .server import HOST, LOOK_HEADER, WindowServer


class ActivationError(Exception):
    """The requested handover could not be completed."""


class ActivationUncertain(ActivationError):
    """Keep both listeners and retry reconciliation only."""


def _destination(target: str | DiscardTo) -> str:
    return target.target_id if isinstance(target, DiscardTo) else target


def _listening(server: WindowServer) -> bool:
    """A staged viewer should answer on loopback and deny an unauthenticated read."""
    if server.closing or server.socket.getsockname() != (HOST, server.port):
        return False
    with closing(HTTPConnection(HOST, server.port, timeout=1)) as client:

        client.request("GET", "/", headers={"Connection": "close", LOOK_HEADER: server.look_key})
        with client.getresponse() as response:
            response.read(4096)
            return response.status == HTTPStatus.FORBIDDEN


def _recovery(life, service: OwnerCheckpoints) -> str | None:
    if life.db.waiting:
        return None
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

    @contextmanager
    def _operation(self):
        if not self._busy.acquire(blocking=False):
            raise ActivationError("A viewer switch is already in progress.")
        try:
            yield
        except Exception:
            if self._pending:
                raise ActivationUncertain("The active viewer could not be confirmed.") from None
            raise ActivationError("The viewer switch could not be completed.") from None
        finally:
            self._busy.release()

    def _binding(self, server, folder, owner=None):
        life = server.life
        binding = server._checkpoints
        if (
            server.closing
            or not eligible(life)
            or life.s.world != "none"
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
            or service.world != "none"
            or not service.is_bound_to(folder)
        ):
            raise ActivationError
        return binding

    def registry_for(self, server: WindowServer) -> RunSelection | None:
        """Owner window only. The caller must also verify the durable route on each request."""
        try:
            with self._operation():
                if self._pending or server is not self._server or server.transition.state != "open":
                    return None
                self._binding(server, server.life.folder)
                return self._registry
        except ActivationError:
            return None

    def activate(self, source, current_id, version, target_id, *, owner=None) -> WindowServer:
        """Only an admitted authenticated switch POST may pass its own handler as owner."""
        with self._operation():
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
            current = self._registry.resolve(current_id)
            self._binding(source, current, owner)
            target = self._registry.resolve(_destination(target_id))
            replacement = self._stage(target)
            if replacement is source or replacement.life is source.life:
                raise ActivationError
            try:
                if (
                    replacement.transition.state != "staged"
                    or not _listening(replacement)
                    or startguard.start_refused(target, rights=False)
                ):
                    raise ActivationError
                self._binding(replacement, target)
                return self._handover(previous, replacement, target_id, owner)
            finally:
                if not self._pending and self._server is source:
                    self._close_stage(replacement)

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
            key = _recovery(old, outgoing[0]._service)
            proposed = Selection(
                _destination(target_id), previous.version + 1, previous.run_id, key
            )
            return key if key is not None else True

        def commit(old_life, new_life, before_commit):
            if old_life is not old or new_life is not new:
                return False
            result = self._registry.archive_and_select(
                previous.run_id,
                previous.version,
                target_id,
                authorize=archive,
                before_commit=lambda: _listening(replacement) and authorized() and before_commit(),
            )
            return True if result == proposed and proposed is not None else None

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
        if not _listening(server) or not self._server.resolve_handover(
            replacement, committed=committed
        ):
            raise ActivationUncertain
        self._server = server
        self._pending = None
