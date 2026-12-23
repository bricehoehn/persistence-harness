"""Direct, single-owner loopback viewer. Never register this listener with a bridge."""

import sys
import threading
import webbrowser
from contextlib import contextmanager, suppress
from pathlib import Path

from harness import approval_session, place, startguard
from harness.life_folder import LifeLock
from harness.machine_settings import MachineSettingsError
from harness.owner_checkpoints import _storage
from harness.run_draft import DraftStore
from harness.run_library import _identity
from harness.run_selection import RunSelection, _inspect, _label

from . import access, copies, run_drafts
from .application import checkpoints_of
from .life import RUN_REGISTRY, Life
from .run_choices import _FORWARDED
from .run_host import RunHost
from .server import HOST, WindowServer, _GuardedHandler

_FOLDERS = ("registry", "drafts", "prompts", "prepared", "branches", "recovery")
_LOCK = "viewer.lock"
_ACCESS = "access"


class StorageError(ValueError):
    """The storage folder is not as it has to be. The words are for the application's user."""


class _LocalHandler(_GuardedHandler):

    protocol_version = "HTTP/1.0"
    timeout = 5

    def _site_ok(self):
        return (
            super()._site_ok()
            and self.client_address[0] == HOST
            and not any(key.lower().startswith(_FORWARDED) for key in self.headers)
        )

    def _choice_request(self, payload):
        try:
            super()._choice_request(payload)
        finally:
            if self.server.transition.state == "retired":
                self.server.closing = True


class _Listener(WindowServer):

    daemon_threads = False
    timeout = 0.2
    moves = True

    @property
    def page(self):
        """The viewer that is active now, for the background host. Read without waiting: a stop
        comes through it. `finished` is set when the last one has ended."""
        return self._choices.host.active if self._choices else self


class _Managed:
    def __init__(self, storage, registry, backend, catalog=None, application=None):
        self.application = application
        self.storage = storage
        self.catalog = catalog
        self.registry = registry
        self.backend = backend
        self._listeners = set()
        self._guard = threading.RLock()
        self._closing = False
        self.finished = threading.Event()
        self.host = None

        self.access = access.carried_over(storage / "drafts", storage / _ACCESS)

    def _owned(self, server):
        with self._guard:
            return not self._closing and server in self._listeners and not server.closing

    def _bind(self, server):
        folder = server.life.folder
        root = self.storage
        prepared, branches = root / "prepared", root / "branches"
        _storage(root / "recovery")
        recovery = (
            root
            / "recovery"
            / (folder.name if folder.parent in (prepared, branches) else "initial")
        )
        recovery.mkdir(exist_ok=True)
        _storage(recovery)

        vm = server.life.s.world == "vm"
        machine = self.application.machine if vm else None

        def owner(request):
            return request.server is server and self._owned(server)

        if not (
            server.enable_run_drafts(root / "drafts", owner, catalog=self.catalog)
            and server.enable_prompt_library(root / "prompts", owner)
            and server.enable_automation(root / "drafts", owner)
            and server.enable_run_library(owner)
            and server.enable_checkpoints(
                recovery,
                owner,
                backend=self.backend,
                branch_directory=None if vm or folder.parent == branches else branches,
                snapshot=checkpoints_of(machine, folder, self.backend) if vm else None,
                profiles=self._profiles if self.application else None,
            )
            and (folder.parent == prepared or server.enable_run_prepare(prepared))
            and (
                folder.parent not in (prepared, branches)
                or server.enable_siblings(folder.parent, self.registry)
            )
            and server.enable_run_choices(self.host, direct_owner=owner)
        ):
            raise ValueError("The local owner services could not be bound.")
        if vm:
            with suppress(MachineSettingsError):
                size = machine.size_of(
                    folder, lambda: self._guard, lambda raw: self._saving(server, raw)
                )
                server.enable_machine(size, owner)
        if approval_session.eligible(server.life.s):
            server.life.approval_session = approval_session.ApprovalSession(
                server, self.host, root / "registry"
            )
        if self.application:
            own = (place.HERE.folder, Path(__file__).resolve().parents[1], root)
            apart, machine = tuple(filter(None, own)), self.application.machine
            server.copies = copies.Copies(
                self.registry, root / "branches", apart, self._profiles, machine
            )

        server._policy_binding = (
            server._choices,
            server._preparer,
            server._catalog,
            server.life.approval_session,
        )

    @contextmanager
    def _saving(self, server, raw):
        """Around the program's own write of this run's settings: the registry, and what this page
        remembers of the run, follow it."""
        folder = server.life.folder
        try:
            with self.registry.saving_settings(folder, raw):
                yield
        finally:
            with suppress(OSError, RuntimeError, ValueError):
                server._library[0].settings_saved(folder, raw)
                server._checkpoints[0].settings_saved(raw)

    def _profiles(self):
        return self.catalog.current().profiles() if self.catalog else []

    def _serve(self, server):
        try:
            while not server.closing:
                server.handle_request()
                server.service_actions()
        finally:
            try:
                server.server_close()
                server.life.close()
            finally:
                with self._guard:
                    self._listeners.discard(server)
                    if not self._listeners:
                        self.finished.set()

    def _discard(self, server):
        with self._guard:
            server.closing = True
            worker = server.worker if server in self._listeners else None
        if worker:
            worker.join(timeout=6)
            if worker.is_alive():
                raise RuntimeError("The viewer is still closing.")

    def open(self, folder):
        life = Life(life_folder=folder, allow_first_start=True, application=self.application)
        if folder.parent not in (self.storage / "prepared", self.storage / "branches"):
            life.initial_of = self.storage / RUN_REGISTRY
        server = None
        try:
            mode = "staged" if self.host else "active"
            server = _Listener(life, port=0, handover=mode)
            server.finished = self.finished
            server.access = self.access
            server.RequestHandlerClass = _LocalHandler
            if not self.host:
                self.host = RunHost(
                    self.registry,
                    server,
                    stage=self.open,
                    authorized=self._owned,
                    close_stage=self._discard,
                )
            self._bind(server)
            server.worker = threading.Thread(target=self._serve, args=(server,))
            with self._guard:
                if self._closing:
                    raise RuntimeError("The viewer is closing.")
                self._listeners.add(server)
                server.worker.start()
            return server
        except BaseException:
            if server:
                with self._guard:
                    self._listeners.discard(server)
                server.server_close()
            life.close()
            raise

    def close(self):
        with self._guard:
            self._closing = True
            if not self._listeners:
                return
            for server in self._listeners:
                server.closing = True


        while not self.finished.is_set():
            try:
                self.finished.wait(1)
            except KeyboardInterrupt:
                continue


def _registered_text(storage, catalog, application):
    """For RunSelection.of_application."""
    if application is None:
        return None

    def text(kind, key, raw):
        if kind == "initial":
            return application.first_text(raw)
        store = DraftStore(storage / "drafts")
        prepared = storage / "prepared"
        return run_drafts.preparer(prepared, store, catalog, application.machine).text_of(key)

    return text


@contextmanager
def viewer(life: Path, storage: Path, initialize_as: str | None, *, backend, application=None):
    """Use the same original life and storage on reopen. Provision only once. `application`: only
    the installed application's background host gives one (ui/application.py)."""
    machine = application.machine if application else None
    if (
        startguard.elevated_refusal()
        or any(
            not p.is_absolute() or p.drive.startswith("\\") or not p.name for p in (life, storage)
        )
        or life.is_relative_to(storage)
        or storage.is_relative_to(life)
    ):
        raise ValueError("Use normal rights and separate local absolute folders.")
    _storage(storage)
    if initialize_as is not None:
        _label(initialize_as)
        _inspect(life, stopped=False, machine=machine)
    lock = storage / _LOCK
    _identity(lock, optional=True)
    with LifeLock(lock, wait=0):
        entries = {entry.name for entry in storage.iterdir()} - {_LOCK}
        catalog = None
        if run_drafts.CATALOG_FILE in entries or application:
            entries.discard(run_drafts.CATALOG_FILE)
            catalog = run_drafts.ModelCatalog(storage, named=application is not None)
        entries.discard(_ACCESS)
        if application:

            application.unknown = sorted(entries - set(_FOLDERS))
            entries &= set(_FOLDERS)
            if initialize_as is None and (lacking := sorted(set(_FOLDERS) - entries)):
                raise StorageError(f"This is missing in {storage}: {', '.join(lacking)}.")
        if entries != (set() if initialize_as is not None else set(_FOLDERS)):
            raise ValueError("The storage folder does not match this setup.")
        for name in _FOLDERS:
            path = storage / name
            if initialize_as is not None:
                path.mkdir()
            _storage(path)
        registry = RunSelection.of_application(
            machine,
            storage / "registry",
            initial=life,
            initialize_as=initialize_as,
            approved_first=application.approved_first if application else None,
            registered_text=_registered_text(storage, catalog, application),
            prepared=storage / "prepared",
            branches=storage / "branches",
        )
        managed = _Managed(storage, registry, backend, catalog, application)
        try:
            yield managed.open(registry.resolve(registry.current().run_id))
        finally:
            managed.close()


def run(life: Path, storage: Path, initialize_as: str | None, *, backend) -> int:
    """Open the private address in a browser without printing its session key."""
    try:
        with viewer(life, storage, initialize_as, backend=backend) as server:
            if not webbrowser.open(server.start_url):
                raise RuntimeError("Browser unavailable.")
            sys.stdout.write(
                "Local owner viewer opened. Ctrl+C closes the viewer and leaves the run alone.\n"
            )
            sys.stdout.flush()
            while not server.finished.wait(1):
                pass
    except KeyboardInterrupt:
        return 0
    except Exception:
        sys.stderr.write("Could not open the local viewer. Check rights, folders and setup.\n")
        return 2
    return 0
