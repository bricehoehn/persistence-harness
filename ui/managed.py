"""Direct, single-owner loopback viewer. Never register this listener with a bridge."""

import sys
import threading
import time
import webbrowser
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path

from harness import approval_session, cloud, own_engine, place, startguard
from harness.life_folder import LifeLock
from harness.machine_settings import MachineSettingsError
from harness.owner_checkpoints import _storage
from harness.run_draft import DraftStore
from harness.run_library import _identity
from harness.run_prepare import as_made
from harness.run_selection import RunSelection, _inspect, _label

from . import access, copies, identity, run_drafts, run_start, runs
from .application import checkpoints_of
from .beside import Beside, about_one_run
from .life import RUN_REGISTRY, Life
from .run_choices import _FORWARDED
from .run_host import RunHost
from .server import HOST, WindowServer, _GuardedHandler

_FOLDERS = ("registry", "drafts", "prompts", "prepared", "branches", "recovery")
_OPTIONAL = (cloud.FOLDER.name, own_engine.FOLDER.name)
_LOCK = "viewer.lock"
START_CLOSES = 60.0
BESIDE_SECONDS = 60.0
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
    looks_beside = 0.0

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
        self._pairing = threading.Lock()
        self._closing = False
        self.finished = threading.Event()
        self.host = None
        self.runs = None
        if application:
            self.runs = runs.Runs(storage, registry, catalog, application, lambda: self.host)
            self.runs.saving_shown = self._saving
            self.runs.starting = run_start.Starting(self.runs, self._life, self._discard)

        self.access = access.carried_over(storage / "drafts", storage / _ACCESS)

    def _life(self, folder):
        """A run that is not shown, to stop it."""
        return Life(life_folder=folder, allow_first_start=True, application=self.application)

    def _owned(self, server):
        with self._guard:
            return not self._closing and server.shown in self._listeners and not server.closing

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
        machine = self.application.machine.of_run(folder) if vm else None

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
        server.enable_checkpoint_deletion(lambda key: server._choices.needs(server.shown, key))

        server._checkpoints[0].finish_loading(lambda raw: self._saving(server, raw))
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
            server.runs = self.runs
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

    def _member(self, server, run_id, path):
        """What answers for this run on the page of `server`: itself, for the open run, or the
        other one of its pair. None for every other run. Looked up for each request."""
        if server.closing:
            return None
        try:
            if not (own := getattr(server, "run_id", "")):
                own = server.run_id = self.registry.current_run(server.life.folder)[0].run_id
            if run_id == own:
                return server
            pair = self.registry.pair_of(own)
            if not pair or run_id not in pair.runs or not about_one_run(path):
                return None
            return self._beside(server, run_id)
        except Exception:
            # (a stop does not wait for the list of runs: it goes where the last look led)
            known = server.beside
            if path in identity.ALWAYS and known and known.run_id == run_id and not known.closing:
                return known
            return None

    def _beside(self, server, run_id):
        with self._pairing:
            if server.beside is None:
                folder = self.registry.resolve(run_id)
                life = self._opened(folder)
                other = None
                try:
                    other = Beside(life, server, run_id)
                    self._bind(other)
                    with self._guard:
                        if self._closing or not server._serving():
                            raise RuntimeError("The viewer is closing.")
                        server.beside = other
                except BaseException:
                    if other:
                        other.server_close()
                    life.close()
                    raise
            return server.beside

    def _look_beside(self, server):
        """The other one of a pair does what is planned for it also while no page asks for it."""
        with suppress(Exception):
            own = server.run_id = self.registry.current_run(server.life.folder)[0].run_id
            pair = self.registry.pair_of(own)
            if pair:
                self._beside(server, pair.other(own))
            else:
                server.looks_beside = float("inf")

    def _serve_beside(self, server):
        if server.beside:
            server.beside.service_actions()
        elif server._serving() and time.monotonic() >= server.looks_beside:
            server.looks_beside = time.monotonic() + BESIDE_SECONDS
            threading.Thread(target=self._look_beside, args=(server,), daemon=True).start()

    def _end_beside(self, server):
        with self._pairing:
            if other := server.beside:
                try:
                    other.server_close()
                finally:
                    other.life.close()

    def _serve(self, server):
        try:
            while not server.closing:
                server.handle_request()
                server.service_actions()
                self._serve_beside(server)
                if self.runs and server.transition.state == "open":
                    self.runs.tidy(server.note_line)
        finally:
            try:
                server.server_close()
                self._end_beside(server)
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

    def _opened(self, folder):
        life = Life(life_folder=folder, allow_first_start=True, application=self.application)
        if folder.parent not in (self.storage / "prepared", self.storage / "branches"):
            life.initial_of = self.storage / RUN_REGISTRY
        return life

    def open(self, folder):
        life = self._opened(folder)
        server = None
        try:
            mode = "staged" if self.host else "active"
            server = _Listener(life, port=0, handover=mode)
            server.finished = self.finished
            server.access = self.access
            server.members = partial(self._member, server)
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
        if self.runs:
            self.runs.starting.close(START_CLOSES)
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
        made = run_drafts.preparer(prepared, store, catalog, application.machine).text_of(key)
        return as_made(made, raw)

    return text


def _registry(life, storage, catalog, application, **more):
    machine = application.machine if application else None
    return RunSelection.of_application(
        machine,
        storage / "registry",
        initial=life,
        registered_text=_registered_text(storage, catalog, application),
        prepared=storage / "prepared",
        branches=storage / "branches",
        **more,
    )


def _beside(life, storage, application):
    catalog = run_drafts.ModelCatalog(storage, named=True)
    return _registry(life, storage, catalog, application, look_at_chosen=False)


def runs_beside(life: Path, storage: Path, application) -> list[dict]:
    """While `viewer` cannot open the chosen run: the others that it could, the newest first."""
    with LifeLock(storage / _LOCK, wait=0):
        registry = _beside(life, storage, application)
        chosen = registry.current().run_id
        found = [one.run for one in registry.listed() if not (one.run.trashed or one.deleting)]
        return [
            {"id": run.run_id, "name": run.name}
            for run in found
            if run.run_id != chosen and not registry.changed(run.run_id)
        ]


def choose_beside(life: Path, storage: Path, application, run_id: str, authorize) -> None:
    """One of `runs_beside`, for `viewer` to open next. `authorize`() is True: nothing of the
    chosen run works. SelectionError or LifeBusy: nothing was changed."""
    with LifeLock(storage / _LOCK, wait=0):
        _beside(life, storage, application).choose_beside(run_id, authorize=authorize)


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

            application.unknown = sorted(
                name for name in entries.difference(_FOLDERS)
                if name not in _OPTIONAL or not (storage / name).is_dir()
            )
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
        registry = _registry(
            life,
            storage,
            catalog,
            application,
            initialize_as=initialize_as,
            approved_first=application.approved_first if application else None,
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
