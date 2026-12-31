"""What the installed application adds to the page of its runs. Only its background host makes this
and gives it to the managed viewer (ui/managed.py). No other viewer has one, and there every page
and every answer is as it always was."""

import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from harness import disk_image, power, run_disks, startwindow
from harness.approval_session import NO_ASK
from harness.life_folder import LifeError
from harness.machine_checkpoint import MachineCheckpoint
from harness.owner_checkpoints import CheckpointError
from harness.run_machine import RunMachine
from harness.run_selection import SelectionError

from .life import STOP_ANSWER_SECONDS, STOP_OUTPUT, WindowError, start_detached

OFF = "/api/app/machine-off"
OFF_PROGRESS = OFF + "-progress"
_OFF = "_machine_off"
LOOK_SECONDS = 5.0
NOT_YET = (
    "This version cannot make a copy of a run with a machine. Its checkpoints can be saved, and "
    "the run itself is not affected."
)
DEVICE_HEADER = "X-App-Device"


class Application:
    def __init__(
        self, version: str, settings: dict | None = None, *, machine=None, pause_minutes=60
    ):
        """`settings`: what a new run with a machine gets (app/new_run.toml, [settings]).
        `pause_minutes`: what a new draft suggests, as setup does ([draft] there)."""
        self.pause_minutes = pause_minutes
        self.version = version
        self.address = ""
        self.unknown: list[str] = []
        self.approved_first: str | None = None

        self.first_text: Callable[[bytes], bytes | None] = lambda _raw: None


        self.not_ready: Callable[[], str] = lambda: ""


        self.context: Callable[[dict], dict] = lambda _settings: {}

        self.leaves: Callable[[dict], str] = lambda _settings: ""
        self.launches = 0

        self.opening: dict = {}
        self.new_name = "New run"
        self.machine = RunMachine(settings) if machine is None else machine
        # What sets up the second one (app/second_machine.py). The background host gives it.
        self.second_computer = None
        self._seen = self._before = (None, 0.0, None)
        self._turn = threading.Lock()

    def launch(self, start: Callable[[], dict]) -> dict:
        """The Start button. It is known (launches) before it is asked whether something else has
        the graphics card, and that asks the other way round: they never both go on."""
        self.launches += 1
        try:
            if why := self.not_ready():
                raise WindowError(why, calm=True)
            return start()
        finally:
            self.launches -= 1

    def other_machine(self, life, folders: Callable[[], dict]) -> dict | None:
        """The registered run whose machine is still on and keeps the shown one from starting."""
        if self._seen[0] is not life:  # (the two of a pair ask in turn)
            self._seen, self._before = self._before, self._seen
        shown, when, found = self._seen
        if shown is not life or time.monotonic() - when > LOOK_SECONDS:
            other = startwindow.machine_of_other_run(life.s)
            found = None
            with suppress(SelectionError):
                found = _registered(folders(), other["folder"]) if other else None
            self._seen = (life, time.monotonic(), found)
        return found

    def machine_off(self, life, body: dict, folders: dict) -> dict:
        """That run's own stop with its machine, as on its own page, also when the machine is
        frozen. The browser names a run of the registry, never a folder."""
        chosen = body.get("run_id")
        if body.keys() != {"run_id"} or type(chosen) is not str or chosen not in folders:
            raise WindowError("This run is not one of the runs here.")
        with self._turn:
            running = getattr(life, _OFF, None)
            if running is None or running[0].poll() is not None:
                expected = folders[chosen][1]
                try:
                    command = startwindow.stop_of_other_run(
                        life.s, expected, lambda folder: _registered(folders, folder) is not None
                    )
                except LifeError as error:
                    raise WindowError(str(error)) from None
                running = start_detached(command, expected / "data" / STOP_OUTPUT)
                setattr(life, _OFF, running)
                if life._track_command:
                    life._track_command(running[0])
                self._seen = self._before = (None, 0.0, None)
        return life._wait_and_show(_OFF, STOP_ANSWER_SECONDS, "shutdown")

    def info(self, life) -> dict:
        """For /api/life. A reason is given only for what the shown run or a draft cannot do."""
        problem = self.machine.problem()
        out = {"version": self.version, "machine": {"available": not problem, "reason": problem}}
        out["pause_minutes"] = self.pause_minutes
        out["unavailable"] = {"approval": NO_ASK}
        if life.s.world == "vm":
            out["unavailable"] |= {"branch": NOT_YET, "restore": NOT_YET}
        return out


def machine_off_progress(life, body: dict) -> dict:
    if body:
        raise WindowError("Unexpected fields.")
    return life._progress(_OFF, "shutdown")


def _registered(folders: dict, folder: Path) -> dict | None:
    for key, (name, known) in folders.items():
        if startwindow._same_folder(str(folder), known):
            return {"run_id": key, "name": name}
    return None


def of(life) -> Application | None:
    """The application whose viewer shows this run, if it is one."""
    return getattr(life, "application", None)


def machine_of(life) -> RunMachine | None:
    found = of(life)
    return found.machine if found else None


def another_runs(life) -> str:
    """Why the machine that is there now is not this run's, or nothing. Two runs share its screen
    and its ports, so a look through them would show the other one."""
    if of(life) is None or life.s.world != "vm":
        return ""
    return run_disks.not_mine(power.VmPaths.for_life(life.s).root, life.folder)


def checkpoints_of(machine: RunMachine, life: Path, backend) -> MachineCheckpoint | None:
    """What takes a snapshot of this run's own disk for its checkpoints (vm\\snapshot.ps1).
    `backend`: scripts.checkpoint. None: the machine is not as it should be, so the run can be
    shown and its checkpoints listed, but none can be saved."""
    if machine.problem():
        return None
    vm = power.VmPaths.at(machine.root)
    if vm.scripts is None:
        return None

    def script(*args):
        return subprocess.run(
            backend.snapshot_command(vm.scripts, *power.which_machine(vm), *args, "-ForLife", str(life)),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )

    image = disk_image.QemuImg(vm.qemu_exe.with_name(
        "qemu-img" if sys.platform == "darwin" else "qemu-img.exe"))

    def capture(_disk, name):
        if sys.platform == "darwin":
            return (run_disks.not_mine(vm.root, life) == "" and
                    image._run("snapshot", "-c", name, str(_disk)).returncode == 0 and
                    name in disk_image.snapshots(_disk))
        return script("-Name", name, "-Exact").returncode == 0

    def verify(_disk, name):
        if sys.platform == "darwin":
            return name in disk_image.snapshots(_disk)
        listed = script("-List")
        return listed.returncode == 0 and name in listed.stdout.split()

    try:
        return MachineCheckpoint(
            life,
            vm.root,
            vm.scripts,
            run_disks.slot(vm.root),
            stopped=lambda own, root, *_: run_disks.not_mine(root, own) == "",
            capture=capture,
            verify=verify,
            image=image,
        )
    except CheckpointError:
        return None
