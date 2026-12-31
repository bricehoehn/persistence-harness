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
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import KW_ONLY, dataclass
from pathlib import Path

from . import disk_image, place, power, run_disks, startwindow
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


_NOT_HERE = "The computer of this run cannot be taken back here. Nothing was changed."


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

    _require(place.of_scripts(scripts, machine).machine == machine)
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
    _require(power.way_out_absent(vm))


def _settings_of(life, machine):
    return Settings(
        data_dir=life / "data",
        world_dir=life / "world",
        world="vm",
        vm_qmp_address=str(machine / "run" / "qmp.sock"),
    )


def stopped_count(life, vm):
    """The run's stop count when it is confirmed that it, as the last to start the machine, was
    stopped since. None otherwise. Asked before its disk is put away (run_disks)."""
    try:
        with _private():
            return _stopped_stamp(life, _settings_of(life, vm.root), vm)[0].partition("+")[0]
    except (CheckpointUnavailable, CheckpointConflict):
        return None


@dataclass(eq=False, repr=False)
class MachineCheckpoint:
    """Trusted callbacks, never browser inputs. Each must return literal True.

    stopped(life, machine, scripts, disk) confirms the original assignment, shutdown
    and absence of unrecorded workers. capture(disk, name) creates a new snapshot.
    verify(disk, name) proves that exact snapshot belongs to this stopped cut.

    Where each run has a disk of its own (run_disks), the disk is known only once it is reserved:
    this run's is brought into the slot first, and no snapshot is ever taken of another run's.
    `image`: the machine's qemu-img. Only with it, and only where each run has a disk of its own,
    can a snapshot be gone back to or deleted here.
    """

    life: Path
    machine: Path
    scripts: Path
    disk: Path
    _: KW_ONLY
    stopped: Callable[[Path, Path, Path, Path], bool]
    capture: Callable[[Path, str], bool]
    verify: Callable[[Path, str], bool]
    image: disk_image.QemuImg | None = None

    def __post_init__(self):
        life, machine, scripts, disk = self.life, self.machine, self.scripts, self.disk
        with _private():
            for path in (life, machine, scripts, disk):
                _require(path.is_absolute() and not path.drive.startswith("\\") and bool(path.name))
            for path in (machine, scripts):
                _require(not life.is_relative_to(path) and not path.is_relative_to(life))
            _require(disk == machine / "disk" / "machine.qcow2")
            _require(all(callable(fn) for fn in (self.stopped, self.capture, self.verify)))
            self._settings = _settings_of(life, machine)
            self._separate = run_disks.separate(machine)
            self._binding = self._registration()
            self._vm = power.VmPaths.at(machine)
            self._held = None
            _route_settings(life, machine, scripts)

    def _registration(self):
        roots = self.life, self.machine, self.machine / "run", self.scripts
        files = self.life / LIFE_FILE, self.scripts / "config.ps1", self.scripts / "snapshot.ps1"
        return (
            tuple(_identity(path, directory=True) for path in roots),
            tuple(_file(path) for path in files),
            None if self._separate else _identity(self.disk),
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

    def settings_saved(self, raw: bytes) -> None:
        """As OwnerCheckpoints.settings_saved."""
        folders, (_, *scripts), disk = self._binding
        now = _file(self.life / LIFE_FILE)
        if now[1] == hashlib.sha256(raw).digest():
            self._binding = folders, (now, *scripts), disk

    def _stamp(self, life):
        _require(life == self.life and run_disks.separate(self.machine) == self._separate)
        vm, s = self._vm, self._settings
        record = startwindow.last_start(vm) if self._separate else None
        if record is None or startwindow._same_folder(record["life_folder"], life):
            return _stopped_stamp(life, s, vm)


        _stopped_files(life, s, vm)
        _require(power.stop_marks(s, vm) == (None, None))
        counts = power.generation_token(s, vm)
        _require(counts is not None)
        _require(run_disks.was_stopped(self.machine, life) == counts.partition("+")[0])
        return counts, None, None

    def ready(self, life: Path) -> bool:
        """Advisory only. No locks, process scans, disk image reads or host calls."""
        try:
            _require(self.is_bound_to(life))
            self._stamp(life)
            if self._separate:
                return run_disks.disk_of(self.machine, life).is_file()
            return _identity(self.disk) == self._binding[2]
        except Exception:
            return False

    def _reserve(self):
        """This run's disk in the slot, by its identity. The start locks are held."""
        if self._separate:
            try:
                run_disks.bring_in(self._vm, self.life)
            except run_disks.DiskError as error:
                raise CheckpointUnavailable(str(error)) from None
        return _identity(self.disk)

    def _mine(self, disk):
        _require(_identity(self.disk) == disk)
        _require(run_disks.not_mine(self.machine, self.life) == "")

    def _confirm(self, stamp, disk):
        vm = self._vm
        _require(self._registration() == self._binding)
        self._mine(disk)
        _no_processes(self._settings, vm)
        _require(self.stopped(self.life, self.machine, self.scripts, self.disk))
        _require(self._stamp(self.life) == stamp and self._registration() == self._binding)

    @contextmanager
    def _reserved(self, life):
        """Until the block ends: the machine off, no start of it, this run's disk in the slot."""
        with ExitStack() as reservation:
            with _private():
                _require(life == self.life and self._registration() == self._binding)
                stamp = self._stamp(life)

                if not reservation.enter_context(power.start_transition(self._vm, None)):
                    raise CheckpointConflict("The machine is busy.")
                disk = self._reserve()
                self._confirm(stamp, disk)
            yield stamp, disk

    @contextmanager
    def __call__(self, life: Path):
        with self._reserved(life) as (stamp, disk):
            with _private():
                name = "checkpoint-" + secrets.token_hex(16)
                _require(self.capture(self.disk, name))
                _require(self._stamp(life) == stamp and self._registration() == self._binding)
                self._mine(disk)
            active = True

            def verified(folder, snapshot):
                with _private():
                    _require(active and folder == life and snapshot == name)
                    self._confirm(stamp, disk)
                    _require(self.verify(self.disk, name))
                    return self._stamp(life) == stamp and self._registration() == self._binding

            def dropped():
                _require(active)
                if self.image is not None:
                    self.image.drop(name, self.disk)

            try:
                yield VerifiedSnapshot(name, self.scripts, verified, dropped)
            finally:
                active = False



    @property
    def goes_back(self) -> bool:
        return self.image is not None and self._separate

    def is_its_own(self) -> bool:
        """Whether this run's disk is the one in the machine."""
        return run_disks.not_mine(self.machine, self.life) == ""

    def snapshots(self) -> dict[str, disk_image.Snapshot] | None:
        """Those in this run's disk, wherever it is now. None: not known now. Only looks."""
        try:
            return disk_image.snapshots(run_disks.disk_of(self.machine, self.life))
        except (disk_image.ImageError, run_disks.DiskError):
            return None

    def held_by(self) -> tuple[dict[str, int], int] | None:
        """disk_image.held_by for this run's disk while nothing writes it, else None."""
        try:
            path = run_disks.disk_of(self.machine, self.life)
            info = path.stat()
            now = path, info.st_size, info.st_mtime_ns
            if self._held is None or self._held[0] != now:
                if path == self.disk and not power._machine_processes(self._vm).absent:
                    return None
                self._held = now, disk_image.held_by(path)
            return self._held[1]
        except (OSError, disk_image.ImageError, run_disks.DiskError):
            return None

    def drop(self, names: list[str]) -> None:
        """Delete these snapshots from this run's disk. One that is not there counts as deleted."""
        if not self.goes_back:
            raise CheckpointUnavailable(_NOT_HERE)
        with self._reserved(self.life):
            with _private():
                there = self.snapshots()
                if there is None:
                    raise CheckpointUnavailable("The disk of the run's computer could not be read.")
                try:
                    for name in names:
                        if name in there:
                            self.image.drop(name, self.disk)
                except disk_image.ImageError as error:
                    raise CheckpointUnavailable(str(error)) from None

    @contextmanager
    def beside(self, life: Path, name: str, say, called_off):
        """Lays a copy of this run's disk, as it was at that snapshot, ready beside it, checked. It
        has every snapshot that the disk has. The machine cannot be started until the block ends."""
        if not self.goes_back:
            raise CheckpointUnavailable(_NOT_HERE)
        with self._reserved(life):
            with _private():
                try:
                    ready = run_disks.copy_beside(self.machine, life, say, called_off)
                    say("Taking the computer's disk back to that moment")
                    self.image.go_to(name, ready)
                    say("Checking the computer's disk")
                    if not self.image.sound(ready, mend=True) or (
                        disk_image.snapshots(ready).keys() != disk_image.snapshots(self.disk).keys()
                    ):
                        raise CheckpointUnavailable(
                            "The disk of the run's computer is damaged in this checkpoint. "
                            "Nothing was changed."
                        )
                    disk_image.flushed(ready)
                except (run_disks.DiskError, disk_image.ImageError) as error:
                    raise CheckpointUnavailable(f"{error} Nothing was changed.") from None
            yield lambda: run_disks.take_beside(self._vm, self.life, locked=True)

    def clear_beside(self) -> None:
        """A copy that was not used, or is left of a break."""
        with suppress(OSError, run_disks.DiskError):
            run_disks.clear_beside(self.machine, self.life)

    def take_beside(self) -> bool:
        """At the next opening after a break: the copy of `beside` in place of the disk. False: the
        machine is on or being started, so not now."""
        return run_disks.take_beside(self._vm, self.life)
