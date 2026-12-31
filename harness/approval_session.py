"""Private launch registration for a direct managed viewer with Ask enabled.

Only the locator travels through the host launch environment. Registration
and temporary approvals stay under the private registry, outside all runs.
"""

import hashlib
import re
import secrets
import threading
from contextlib import ExitStack, suppress
from dataclasses import replace
from pathlib import Path

from .approvals import ApprovalChannel
from .life_folder import LifeLock, lock_held
from .run_library import _identity, _route

LOCATOR = "HARNESS_APPROVAL_SESSION"
_KEY_SIZE = 32

NO_ASK = "A run with a machine cannot ask before a tool call. Choose Allow or Disabled instead."
_INVALID = (OSError, RuntimeError, ValueError, TypeError)


def eligible(settings) -> bool:
    if not (
        settings.world == "none"
        and settings.lock_settings
        and any(mode == "ask" for _, mode in settings.tool_policy.rules)
    ):
        return False
    from .endpoint import origin

    try:
        origin(settings.server_url)
    except ValueError:
        return False
    return True


def _binding(directory, folder):
    """Pin the private registry and run route. A first launch can create life.db."""
    return (
        directory,
        _identity(directory, directory=True),
        _identity(directory.parent / "run-selection.db"),
        _identity(directory / "viewer.lock"),
        _identity(directory / "registration"),
        folder,
        _route(folder)[:-1],
    )


def _locator(directory, folder, raw):
    binding = repr(_binding(directory, folder)).encode()
    return hashlib.sha256(binding + raw).hexdigest() + "|" + str(directory)


class _WorkerChannel(ApprovalChannel):
    def __init__(self, directory, folder, raw):
        super().__init__(directory, raw[_KEY_SIZE:].decode("ascii"), raw[:_KEY_SIZE])
        self._binding = _binding(directory, folder)
        self._life = folder
        self._raw = raw

    def valid(self):
        directory = self._path.parent
        with suppress(*_INVALID):
            return (
                self._binding == _binding(directory, self._life)
                and _read(directory) == self._raw
                and lock_held(directory / "viewer.lock")
            )
        return False

    def ask(self, context, call_id, tool, inputs, stopping):
        def canceled():
            return stopping() or not self.valid()

        return super().ask(context, call_id, tool, inputs, canceled) and self.valid()


def _read(directory):
    path = directory / "registration"
    _identity(path)
    with path.open("rb") as stream:
        return stream.read(2 * _KEY_SIZE + 1)


def attach(locator, folder, settings):
    """An absent or stale registration confers no authority, including on restart."""
    if not locator or not eligible(settings) or settings.data_dir != folder / "data":
        return None
    with suppress(*_INVALID):
        directory = Path(locator.partition("|")[2])
        if (
            directory.is_absolute()
            and not directory.drive.startswith("\\")
            and directory.parent.name == "registry"
            and re.fullmatch("approval-[a-f0-9]{32}", directory.name)
        ):
            raw = _read(directory)
            if len(raw) == 2 * _KEY_SIZE and _locator(directory, folder, raw) == locator:
                channel = _WorkerChannel(directory, folder, raw)
                if channel.valid():
                    return channel
    return None


def _remove(directory, identity):
    """Do not follow substitutions or recurse through unexpected content."""
    with suppress(*_INVALID):
        if _identity(directory, directory=True) != identity:
            return
        for name in ("registration", "approval", "approval.lock", "viewer.lock"):
            path = directory / name
            if _identity(path, optional=True):
                path.unlink()
        directory.rmdir()


class ApprovalSession:
    """One owner listener. Only a successful launch can expose a pending call."""

    def __init__(self, server, host, root):
        self._server = server
        self._host = host
        self._root = root
        self._lock = threading.Lock()
        self._resources = ExitStack()
        self._closed = False
        self._channel = None
        self._process = None
        self._selection = None

    def is_bound_to(self, server):
        return self._server is server and server.life.approval_session is self and not self._closed

    def _current(self):
        server = self._server
        if not self.is_bound_to(server) or not eligible(server.life.s):
            return None
        opened = server.shown
        registry = self._host.registry_for(opened)
        if registry is None or registry._path.parent != self._root:
            return None
        choice = registry.current_run(opened.life.folder)[0]
        if opened is server:
            return choice
        # The other one of a pair (ui/beside.py), for as long as it is that of the open run.
        pair = registry.pair_of(choice.run_id)
        if (
            not pair
            or pair.other(choice.run_id) != server.run_id
            or registry.resolve(server.run_id) != server.life.folder
        ):
            return None
        return replace(choice, run_id=server.run_id)

    def _active(self):
        return self._process is not None and self._process.poll() is None

    def launch(self, submit):
        """Separate from the emergency lock. Refusal preserves any active launch."""
        with self._lock:
            choice = self._current()
            if not choice or self._active():
                raise ValueError("The approval session is unavailable.")
            self._resources.close()
            self._channel = None
            directory = self._root / ("approval-" + secrets.token_hex(16))
            folder = self._server.life.folder
            with ExitStack() as resources:
                directory.mkdir(mode=0o700)
                resources.callback(_remove, directory, _identity(directory, directory=True))
                resources.enter_context(LifeLock(directory / "viewer.lock", wait=0))
                raw = secrets.token_bytes(_KEY_SIZE) + choice.run_id.encode("ascii")
                with (directory / "registration").open("xb") as stream:
                    stream.write(raw)
                locator = _locator(directory, folder, raw)
                channel = attach(locator, folder, self._server.life.s)
                if not channel or self._current() != choice:
                    raise ValueError("The approval registration changed.")
                result = submit(locator)
                self._process, _ = result
                self._channel = channel
                self._selection = choice
                self._resources = resources.pop_all()
                return result

    def pending(self):
        if not self._lock.acquire(blocking=False):
            return None
        try:
            if (
                self._channel
                and self._active()
                and (query := self._channel.pending())
                and self._current() == self._selection
                and self._channel.valid()
            ):
                return query
        finally:
            self._lock.release()
        return None

    def decide(self, request_id, allow, *, authorize):
        with self._lock:
            return bool(
                self._channel
                and self._active()
                and self._current() == self._selection
                and self._channel.valid()
                and authorize() is True
                and self._channel.decide(request_id, allow)
            )

    def close(self):
        with self._lock:
            self._closed = True
            self._channel = None
            self._resources.close()
