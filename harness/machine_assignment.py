"""Durable host-only machine assignments. No guest commands or power operations.

Provision one private registry for all cooperating callers. Keep it outside
runs, machines and exports. The host protects this storage and script pins,
prevents independent disk writes and establishes disk provenance at enrollment.
File identity survives normal disk writes. It cannot prove the contents of a
writable image or detect an in-place overwrite.
"""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import place, power
from .config import Settings
from .fixture_targets import direct, machine_channels
from .life_folder import LIFE_FILE, NEXT_CONTEXT
from .machine_checkpoint import _file, _no_processes, _route_settings, _stopped_stamp
from .machine_profile import MachineProfile
from .owner_checkpoints import _storage
from .run_library import _identity, _route

SCRIPTS = (
    "place.ps1",
    "config.ps1",
    "start.ps1",
    "stop.ps1",
    "snapshot.ps1",
    "restore.ps1",
    "egress_proxy.py",
    "qmp.py",
    "stopcount.py",
    "supervise.py",
    "winproc.py",
)
_MAX_SCRIPT = 2 * 1024 * 1024
_LAST_PORT = 65535
_UNIX_SOCKET = 0x80000023


class AssignmentUnavailable(Exception):
    """The requested assignment could not be verified or reserved."""


@contextmanager
def _private():
    try:
        yield
    except Exception:
        raise AssignmentUnavailable("The machine assignment could not be verified.") from None


def _require(value):
    if value is not True:
        raise AssignmentUnavailable


def _digest(value):
    return hashlib.sha256(repr(value).encode()).digest()


def _plain(path):
    info = path.lstat()
    _require(not stat.S_ISLNK(info.st_mode))
    _require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _local(path):
    _require(path.is_absolute() and bool(path.name) and not path.drive.startswith("\\"))
    for component in (*reversed(path.parents), path):
        _require(component.name != "..")
        _plain(component)
    _require(str(path.resolve(strict=True)) == str(path))


def _separate(path, other):
    return not path.is_relative_to(other) and not other.is_relative_to(path)


def _profile(target):
    settings, config = _route_settings(target.life, target.machine, target.scripts)
    _require(settings.get("lock_settings") is True)
    _require("machine_profile" not in settings.get(NEXT_CONTEXT, {}))
    if "machine_profile" in settings:
        MachineProfile.from_table(settings.pop("machine_profile"))
    port = settings.get("vm_port")
    _require(type(port) is int and 0 < port <= _LAST_PORT)
    _require(place.of_scripts(target.scripts, target.machine).ssh_port == port)
    routes = {
        "SshPort": "$Place['ssh port']",
        "RunDir": r'"$VmRoot\run"',
        "QmpSocket": r'"$RunDir\qmp.sock"',
        "ControlSocket": r'"$RunDir\control.sock"',
        "ViewSocket": r'"$RunDir\view.sock"',
        "Key": r'"$VmRoot\keys\harness_ed25519"',
        "AccountKey": r'"$VmRoot\keys\harness-account_ed25519"',
        "KnownHosts": r'"$VmRoot\keys\known_hosts"',
    }
    for name, literal in routes.items():
        assignments = re.findall(rf"(?im)^\s*\${name}\s*=\s*([^#\r\n]*)", config)
        _require([v.strip() for v in assignments] == [literal])
    channels = machine_channels(target.machine) | {"vm_port": port}
    for key, expected in channels.items():
        value = settings[key]
        if isinstance(expected, Path):
            _require(Path(value) == expected)
        else:
            _require(value == expected)
    return json.dumps(settings, sort_keys=True, allow_nan=False)


@dataclass(frozen=True, repr=False)
class MachineTarget:
    """Canonical local paths from the trusted host, never from an HTTP request."""

    life: Path
    machine: Path
    scripts: Path
    disk: Path

    def _binding(self, directory):
        life, machine, scripts, disk = self.life, self.machine, self.scripts, self.disk
        for path in (life, machine, scripts, disk):
            _local(path)
            _require(_separate(path, directory))
        _require(_separate(life, machine) and _separate(life, scripts))
        _require(disk == machine / "disk" / "machine.qcow2")
        _require(_separate(scripts, disk.parent) and _separate(scripts, machine / "run"))
        life_id, _, data_id, archive = _route(life)
        machine_id = _identity(machine, directory=True)
        disk_id = _identity(disk)
        _require(disk.stat().st_size > 0)
        roots = (life / "data/control", machine / "run", machine / "keys", scripts, disk.parent)
        for path in (*roots, life / LIFE_FILE):
            _local(path)
        directories = tuple(_identity(path, directory=True) for path in roots)
        keys = []
        for name in ("harness_ed25519", "harness-account_ed25519", "known_hosts"):
            path = machine / "keys" / name
            _plain(path)
            keys.append(_identity(path))
        if _identity(machine / "run/screens", directory=True, optional=True):
            _plain(machine / "run/screens")
        for name in ("qmp.sock", "control.sock", "view.sock", "events.sock"):
            socket = machine / "run" / name

            if (
                direct(socket, optional=True)
                and getattr(socket.lstat(), "st_reparse_tag", 0) != _UNIX_SOCKET
            ):
                _plain(socket)
        pins = {}
        for name in SCRIPTS:
            path = scripts / name
            _plain(path)
            _require(path.stat().st_size <= _MAX_SCRIPT)
            pins[name] = _file(path)
        _require((life / LIFE_FILE).stat().st_size <= _MAX_SCRIPT)
        profile = _profile(self)
        unique = (os.path.normcase(life), life_id, os.path.normcase(machine), machine_id, disk_id)
        identity = (life, machine, scripts, disk, data_id, directories, keys, pins, profile)
        return tuple(map(_digest, unique)), _digest(identity), archive, pins

    def _stamp(self, settings, vm):
        for name in ("supervising.lock", "window.lock"):
            _identity(settings.control_dir / name, optional=True)
        return _stopped_stamp(self.life, settings, vm, fresh=True)

    @contextmanager
    def _reserve(self, stopped, matches):
        settings = Settings(data_dir=self.life / "data", world_dir=self.life / "world")
        vm = power.VmPaths.at(self.machine)
        stamp = self._stamp(settings, vm)

        def unchanged():
            _require(matches())
            _require(stopped(self.life, self.machine, self.scripts, self.disk))
            _no_processes(settings, vm)
            return self._stamp(settings, vm) == stamp and matches()

        with power.start_transition(vm, settings) as held:
            _require(held)
            _require(unchanged())
            yield unchanged


class MachineRegistry:
    """One durable one-to-one mapping. No implicit creation, replacement or release."""

    def __init__(self, directory: Path, *, initialize: bool = False):
        with _private():
            self._path = directory / "assignments.db"
            if initialize is True:
                _local(directory.parent)
                _storage(directory.parent)
                directory.mkdir(mode=0o700)
                self._path.touch(exist_ok=False)
            self._id = self._identity()
            with self._connect() as db:
                if initialize is True:
                    db.execute("CREATE TABLE registry (identity BLOB PRIMARY KEY)")
                    db.execute("INSERT INTO registry VALUES (?)", (self._id,))
                    db.execute("""CREATE TABLE assignments (
                        id TEXT PRIMARY KEY, life_path BLOB UNIQUE, life BLOB UNIQUE,
                        machine_path BLOB UNIQUE, machine BLOB UNIQUE, disk BLOB UNIQUE,
                        binding BLOB NOT NULL, archive BLOB)""")
                _require(db.execute("SELECT identity FROM registry").fetchall() == [(self._id,)])

    def _identity(self):
        path = self._path
        _local(path)
        for suffix in ("-shm", "-wal", "-journal"):
            sidecar = path.with_name(path.name + suffix)
            if _identity(sidecar, optional=True):
                _plain(sidecar)
        return _digest((path, _storage(path.parent), _identity(path)))

    @contextmanager
    def _connect(self):
        _require(self._identity() == self._id)
        with (
            closing(sqlite3.connect(self._path.as_uri() + "?mode=rw", uri=True, timeout=0)) as db,
            db,
        ):
            db.execute("PRAGMA trusted_schema=OFF")
            yield db
            _require(self._identity() == self._id)

    def enroll(self, target: MachineTarget, *, trusted, stopped, authorize) -> str:
        """Supply independent host pins and positive proof of a clean, stopped disk.

        trusted(scripts, sha256_by_name), stopped(life, machine, scripts, disk)
        and authorize() must each return True. Never approve observed pins by default.
        """
        with _private():
            _require(authorize())
            directory = self._path.parent
            binding = target._binding(directory)
            unique, digest, archive, pins = binding
            _require(trusted(target.scripts, {k: v.hex() for k, (_, v) in pins.items()}))
            key = secrets.token_hex(16)

            def matches():
                return binding == target._binding(directory)

            with target._reserve(stopped, matches) as unchanged, self._connect() as db:
                db.execute(
                    "INSERT INTO assignments VALUES (?,?,?,?,?,?,?,?)",
                    (key, *unique, digest, _digest(archive) if archive else None),
                )
                _require(authorize())
                _require(unchanged())
            return key

    def verify(self, assignment_id: str, target: MachineTarget) -> bool:
        """Verify an existing assignment without claiming it is stopped.

        Pin the first appearance of a newly created archive. No disk image reads.
        """
        try:
            unique, digest, archive, _ = target._binding(self._path.parent)
            with self._connect() as db:
                row = db.execute(
                    "SELECT * FROM assignments WHERE id=?", (assignment_id,)
                ).fetchone()
                _require(row is not None and row[:-1] == (assignment_id, *unique, digest))
                if row[-1] is None and archive:
                    changed = db.execute(
                        "UPDATE assignments SET archive=? WHERE id=? AND archive IS NULL",
                        (_digest(archive), assignment_id),
                    )
                    _require(changed.rowcount == 1)
                else:
                    _require(row[-1] == (_digest(archive) if archive else None))
            return True
        except Exception:
            return False

    @contextmanager
    def reserve(self, assignment_id, target, *, stopped):
        """Yield a zero-argument bool check for use immediately before publication.

        It is valid only inside this reservation. Callers enforce first-start locks.
        """

        def matches():
            return self.verify(assignment_id, target)

        with ExitStack() as stack:
            with _private():
                _require(matches())
                unchanged = stack.enter_context(target._reserve(stopped, matches))
            active = True

            def confirmed() -> bool:
                if active:
                    with _private():
                        return unchanged()
                return False

            try:
                yield confirmed
            finally:
                active = False
            with _private():
                _require(unchanged())
