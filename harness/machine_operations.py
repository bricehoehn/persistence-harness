"""Owner status, start and gentle shutdown of the machine enrolled for one run.

Independent of the run: the model is neither started nor stopped here. The host injects
the existing launch and stop routes. This service adds no process or guest commands, and
no forced stop. It holds only the start locks (window.lock and supervising.lock), which
an emergency stop never takes, and opens no QEMU socket. An emergency stop may come at
any moment. The outcome of a request under way is then reported as uncertain.

Call on the owner's demand, not on a page refresh: each look lists processes and hashes
the enrolled scripts.
"""

import threading
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import KW_ONLY, dataclass, field, replace
from functools import cached_property

from . import power, startwindow
from .config import Settings
from .control import AT_ONCE, Control
from .life_folder import harness_running, target_settings
from .machine_assignment import MachineRegistry, MachineTarget
from .machine_checkpoint import _no_processes

RUNNING, STOPPED, BUSY, UNKNOWN = "running", "stopped", "busy", "unknown"


class MachineOperationError(Exception):
    """Refused. Nothing was requested of the machine."""


class MachineOperationBusy(MachineOperationError):
    """Refused because a run, a start or a shutdown is using the machine."""


class MachineOperationUncertain(Exception):
    """Requested once, without a confirmed outcome. Read the status before any new request."""


@dataclass(frozen=True)
class MachineStatus:
    """An observation, never permission to act. Only STOPPED means a verified stop. It does
    not say how the guest ended, nor that no other process is about to start the machine."""

    state: str
    reason: str | None = None


class _Requested(Exception):
    """Leave the stopped reservation without its closing check that nothing started."""


def _require(value):
    if value is not True:
        raise ValueError


def _permitted(authorize):
    try:
        allowed = authorize() is True
    except Exception:
        allowed = False
    if not allowed:
        raise MachineOperationError("The owner's permission could not be confirmed.")


def _alive(path):
    """Whether the recorded harness process still runs. An unverifiable record raises."""
    record = power.read_record(path, strict=True)
    if record is None:
        return False
    _require(power.identified(record))
    who, known = power._looked_at(record["pid"])
    _require(known)
    return bool(
        who and who[0] == record["created"] and power._is_program(who[1], power.PYTHON_PROGRAMS)
    )


@dataclass(eq=False, frozen=True, repr=False)
class MachineOperations:
    """One instance per assignment. Callbacks come from the trusted host, never a client.

    stopped(life, machine, scripts, disk) is the proof MachineRegistry.reserve needs.
    launch(settings, vm, began) and shut_down(settings, vm, began, window, count) run
    under the start locks, so they must not take them again. Each returns True only for a
    confirmed outcome. shut_down must count the stop for the run and the machine, act only
    while that window still owns the machine at that count, and never force the machine off:
    owner.shut_down_idle_machine does. Never pass power.shut_down_machine itself.
    """

    registry: MachineRegistry
    assignment_id: str
    target: MachineTarget
    _: KW_ONLY
    stopped: Callable
    launch: Callable
    shut_down: Callable
    _acting: threading.Lock = field(init=False, default_factory=threading.Lock)

    @cached_property
    def _settings(self):
        """Paths only, so that a status or a shutdown never needs a startable profile."""
        life, machine = self.target.life, self.target.machine
        return Settings(
            data_dir=life / "data",
            world_dir=life / "world",
            world="vm",
            vm_qmp_address=str(machine / "run" / "qmp.sock"),
        )

    @property
    def _vm(self):

        return replace(power.VmPaths.at(self.target.machine), scripts=self.target.scripts)

    def status(self, *, authorize) -> MachineStatus:
        _permitted(authorize)
        if self._acting.locked():
            return MachineStatus(BUSY, "operation_active")
        return self._look()

    def _look(self):
        try:
            if not self.registry.verify(self.assignment_id, self.target):
                return MachineStatus(UNKNOWN, "assignment_unverified")
            return self._observe(self._settings, self._vm)
        except Exception:
            return MachineStatus(UNKNOWN, "state_unverified")

    def _observe(self, s, vm):
        if power.stop_marks(s, vm) != (None, None):
            return MachineStatus(UNKNOWN, "emergency_stop")
        if harness_running(s.lock_path) or _alive(s.data_dir / power.SUPERVISOR_RECORD):
            return MachineStatus(BUSY, "run_active")
        if _alive(vm.run / startwindow.STOPPING_FILE):
            return MachineStatus(BUSY, "shutdown_active")
        seen = power._machine_processes(vm)
        if seen.absent:
            _no_processes(s, vm)
            self.target._stamp(s, vm)
            return MachineStatus(STOPPED)
        known, supervisor = power.ready_supervisor(vm)
        _require(seen.complete and len(seen.verified) == 1 and known and supervisor is not None)
        if self._owner(s, vm) is None:
            return MachineStatus(UNKNOWN, "ownership_unverified")
        return MachineStatus(RUNNING)

    def _owner(self, s, vm):
        """The recorded start, only while it is this run's and still has the machine."""
        record = startwindow.last_start(vm) or {}
        began, window = f"{record.get('life')}+{record.get('machine')}", record.get("window")
        count = power.machine_generation(vm)
        if startwindow.owns_machine(s, vm, began, window, count):
            return began, window, count
        return None

    @contextmanager
    def _operation(self, authorize, wanted):
        _permitted(authorize)
        if not self._acting.acquire(blocking=False):
            raise MachineOperationBusy("Another request for this machine is in progress.")
        try:
            self._expect(wanted)
            yield
        finally:
            self._acting.release()

    def _expect(self, wanted):
        now = self._look()
        if now.state == BUSY:
            raise MachineOperationBusy("The machine is in use by a run, a start or a shutdown.")
        if now.state != wanted:
            raise MachineOperationError(f"The machine could not be verified as {wanted}.")

    def start(self, *, authorize) -> MachineStatus:
        """Launch the enrolled, stopped machine once. The model is not started."""
        s, vm = self._settings, self._vm
        with self._operation(authorize, STOPPED):

            began = power.generation_token(s, vm)
            requested, confirmed = False, False
            try:
                with self.registry.reserve(
                    self.assignment_id, self.target, stopped=self.stopped
                ) as unchanged:

                    settings = target_settings(self.target.life, for_start=True)
                    _permitted(authorize)
                    _require(self._start_settings(vm) == settings)
                    _require(unchanged())
                    _require(target_settings(self.target.life, for_start=True) == settings)
                    _require(not power.stopped_since(s, vm, began))
                    _require(power.stop_marks(s, vm) == (None, None))
                    requested = True
                    if self.launch(settings, vm, began) is True:
                        confirmed = self._started(s, vm, began)
                    raise _Requested
            except Exception as error:

                if not requested:
                    if isinstance(error, MachineOperationError):
                        raise
                    raise MachineOperationError(
                        "The stopped machine could not be verified or reserved. It was not started."
                    ) from None
            if confirmed:
                return MachineStatus(RUNNING)
            raise MachineOperationUncertain(
                "The machine start was requested. Its outcome could not be confirmed."
            )

    def _start_settings(self, vm):
        settings = target_settings(self.target.life, for_start=True)
        if startwindow._resource_problem(settings, vm, running=False):
            raise MachineOperationError(
                "The CPUs or memory for this machine are not available or could not be confirmed."
            )
        return settings

    def _started(self, s, vm, began):
        owner = self._owner(s, vm)
        return self._look().state == RUNNING and owner is not None and owner[0] == began

    def shutdown(self, *, authorize) -> MachineStatus:
        """Ask the running machine once to shut itself down. Refused while a run uses it."""
        s, vm = self._settings, self._vm
        with self._operation(authorize, RUNNING), power.start_transition(vm, s) as held:
            if not held:
                raise MachineOperationBusy(power.BUSY_WINDOW)
            _permitted(authorize)
            self._expect(RUNNING)
            owner = self._owner(s, vm)
            if owner is None:
                raise MachineOperationError("The machine changed. No shutdown was requested.")
            if Control(s.control_dir).stop_request() == AT_ONCE:

                raise MachineOperationError(
                    "An earlier stop at once of this run is still in force. No shutdown was "
                    "requested. A normal start of the run clears it."
                )
            try:
                confirmed = self.shut_down(s, vm, *owner) is True
            except Exception:
                confirmed = False
            if confirmed and self._look().state == STOPPED:
                return MachineStatus(STOPPED)

            raise MachineOperationUncertain(
                "A machine shutdown was attempted. Whether the machine was asked, and the outcome, "
                "could not be confirmed. If it still runs, it will not come back after a restart "
                "from inside until the run is started again."
            )
