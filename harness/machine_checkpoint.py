"""A host-provisioned, stopped disk reservation for OwnerCheckpoints.

Register the exact assignment at provisioning. A host reopening a registration must
independently recover and verify that original assignment. Never infer it from the
current occupant of a path or the last startup record. The host must exclude disk
writes outside the cooperating start/stop paths for the duration of the reservation.
"""

import hashlib
import re
import secrets
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import KW_ONLY, dataclass
from pathlib import Path

from . import place, power, startwindow
from .config import Settings
from .control import EMERGENCY_FILE, GENERATION_FILE
from .fixture_targets import direct
from .life_folder import LIFE_FILE, _settings_file
from .owner_checkpoints import (
    CheckpointConflict,
    CheckpointUnavailable,
    VerifiedSnapshot,
    _held,
    _private,
)
from .run_library import _identity


def _require(ok):
    if ok is not True:
        raise CheckpointUnavailable("A matching stopped machine could not be verified.")


def _file(path):
    identity = _identity(path)
    with path.open("rb") as stream:
        return identity, hashlib.file_digest(stream, "sha256").digest()


def _route_settings(life, machine, scripts):
    profile = life / LIFE_FILE
    settings = _settings_file(profile, direct=True)
    _require(settings.get("world") == "vm")
    _require(Path(settings["vm_qmp_address"]) == machine / "run" / "qmp.sock")

    _require(place.of_scripts(scripts).machine == machine)
    text = (scripts / "config.ps1").read_text(encoding="utf-8-sig")
    _require(
        re.findall(r'(?im)^\s*\$Disk\s*=\s*"([^"]+)"[ \t]*\r?$', text)
        == [r"$VmRoot\disk\machine.qcow2"]
    )
    _require(len(re.findall(r"\$disk\s*[-+*/%]?=", text.casefold())) == 1)
    return settings, text


def _stopped_files(life, s, vm):
    control = s.control_dir
    _require(not direct(life / "standin", optional=True))
    _identity(control, directory=True)
    _identity(vm.run, directory=True)
    for path in (
        control / GENERATION_FILE,
        vm.run / GENERATION_FILE,
        vm.run / "window-generation",
    ):
        _identity(path, optional=True)
    for path in (control / EMERGENCY_FILE, vm.mark):
        _require(not direct(path, optional=True))
    pending = control / "stop-pending"
    if _identity(pending, optional=True, directory=True):
        _require(not any(pending.iterdir()))
    stop = control / "stop"
    if _identity(stop, optional=True):
        _require(stop.stat().st_size == 0)
    for name in ("window.lock", "supervising.lock"):
        _identity(vm.run / name, optional=True)
    for name in (startwindow.STOPPING_FILE, "qemu.pid", "supervisor.pid", "proxy.pid"):
        _require(not direct(vm.run / name, optional=True))


def _stopped_stamp(life, s, vm, *, fresh=False):
    _stopped_files(life, s, vm)
    _require(power.stop_marks(s, vm) == (None, None))
    counts = power.generation_token(s, vm)
    _require(counts is not None)
    control = _identity(s.control_dir / "window-id", optional=fresh)
    auth = _identity(vm.run / power.AUTH_FILE, optional=fresh)
    if fresh and not control and not auth:
        _require(not direct(s.db_path, optional=True))
        return counts, None, None
    _require(bool(control and auth))
    record = startwindow.last_start(vm)
    _require(record is not None and Path(record["life_folder"]) == life)
    current, machine = counts.split("+")
    for now, before in ((current, record["life"]), (machine, record["machine"])):
        _require(int(now.partition("-")[0]) > int(before.partition("-")[0]))
    began = f"{record['life']}+{record['machine']}"
    _require(startwindow.owns_machine(s, vm, began, record["window"], machine))
    return counts, began, record["window"]


def _no_processes(s, vm):
    _require(not _held(s.lock_path))
    _require(power._machine_processes(vm).absent)
    _require(power.supervisor_absent(vm))
    _require(power._vm_processes(vm) == [])


@dataclass(eq=False, repr=False)
class MachineCheckpoint:
    """Trusted callbacks, never browser inputs. Each must return literal True.

    stopped(life, machine, scripts, disk) confirms the original assignment, shutdown
    and absence of unrecorded workers. capture(disk, name) creates a new snapshot.
    verify(disk, name) proves that exact snapshot belongs to this stopped cut.
    """

    life: Path
    machine: Path
    scripts: Path
    disk: Path
    _: KW_ONLY
    stopped: Callable[[Path, Path, Path, Path], bool]
    capture: Callable[[Path, str], bool]
    verify: Callable[[Path, str], bool]

    def __post_init__(self):
        life, machine, scripts, disk = self.life, self.machine, self.scripts, self.disk
        with _private():
            for path in (life, machine, scripts, disk):
                _require(path.is_absolute() and not path.drive.startswith("\\") and bool(path.name))
            for path in (machine, scripts):
                _require(not life.is_relative_to(path) and not path.is_relative_to(life))
            _require(disk == machine / "disk" / "machine.qcow2")
            _require(all(callable(fn) for fn in (self.stopped, self.capture, self.verify)))
            self._settings = Settings(
                data_dir=life / "data",
                world_dir=life / "world",
                world="vm",
                vm_qmp_address=str(machine / "run" / "qmp.sock"),
            )
            self._binding = self._registration()
            self._vm = power.VmPaths.at(machine)
            _route_settings(life, machine, scripts)

    def _registration(self):
        roots = self.life, self.machine, self.machine / "run", self.scripts
        files = self.life / LIFE_FILE, self.scripts / "config.ps1", self.scripts / "snapshot.ps1"
        return (
            tuple(_identity(path, directory=True) for path in roots),
            tuple(_file(path) for path in files),
            _identity(self.disk),
        )

    def is_bound_to(self, life: Path) -> bool:
        """Only the registered life. No machine or process probes."""
        try:
            return (
                life == self.life
                and _identity(life, directory=True) == self._binding[0][0]
                and _file(life / LIFE_FILE) == self._binding[1][0]
            )
        except (OSError, ValueError, RuntimeError):
            return False

    def _stamp(self, life):
        _require(life == self.life)
        vm, s = self._vm, self._settings
        return _stopped_stamp(life, s, vm)

    def ready(self, life: Path) -> bool:
        """Advisory only. No locks, process scans, disk image reads or host calls."""
        try:
            _require(self.is_bound_to(life))
            self._stamp(life)
            return _identity(self.disk) == self._binding[2]
        except Exception:
            return False

    def _confirm(self, stamp):
        vm = self._vm
        _require(self._registration() == self._binding)
        _no_processes(self._settings, vm)
        _require(self.stopped(self.life, self.machine, self.scripts, self.disk))
        _require(self._stamp(self.life) == stamp and self._registration() == self._binding)

    @contextmanager
    def __call__(self, life: Path):
        with ExitStack() as reservation:
            with _private():
                _require(life == self.life and self._registration() == self._binding)
                stamp = self._stamp(life)

                if not reservation.enter_context(power.start_transition(self._vm, None)):
                    raise CheckpointConflict("The machine is busy.")
                self._confirm(stamp)
                name = "checkpoint-" + secrets.token_hex(16)
                _require(self.capture(self.disk, name))
                _require(self._stamp(life) == stamp and self._registration() == self._binding)
            active = True

            def verified(folder, snapshot):
                with _private():
                    _require(active and folder == life and snapshot == name)
                    self._confirm(stamp)
                    _require(self.verify(self.disk, name))
                    return self._stamp(life) == stamp and self._registration() == self._binding

            try:
                yield VerifiedSnapshot(name, self.scripts, verified)
            finally:
                active = False
