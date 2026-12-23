"""The one machine of this copy, for runs that have a disk of their own (run_disks).

Only the installed application makes this and gives it to its viewer. It says how a new run's
life.toml names the machine, and makes that run's disk. Everything comes from the place file and
from the application's own settings for a new run, never from a browser."""

import contextlib
import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from . import place, power, run_disks
from .life_folder import LIFE_FILE, _toml
from .machine_profile import MachineProfile
from .run_disks import DiskError

_KEYS = ("harness_ed25519", "harness-account_ed25519", "known_hosts")
_WORLD = re.compile(r"world\s*=")
_BUILD = (
    'Open Settings, then "Repair" under "Application": it sets the computer up, or says what is'
    " missing. Or make the run without one."
)


def _named(here: place.Place) -> dict:
    root = here.machine
    return {
        "world": "vm",
        "vm_host": "127.0.0.1",
        "vm_port": here.ssh_port,
        "vm_user": "user",
        "vm_harness_user": "harness",
        "vm_proxy": "http://127.0.0.1:3128",
        "vm_key_file": str(root / "keys" / _KEYS[0]),
        "vm_harness_key_file": str(root / "keys" / _KEYS[1]),
        "vm_known_hosts": str(root / "keys" / _KEYS[2]),
        "vm_qmp_address": str(root / "run" / "qmp.sock"),
        "vm_screens_dir": str(root / "run" / "screens"),
    }


class RunMachine:
    def __init__(self, settings: dict | None = None, *, here: Callable = lambda: place.HERE):
        """`settings`: what else a new run with a machine gets (its search sites, for example)."""
        self._place = here()
        self._more = dict(settings or {})
        if self._more.keys() & (_named_keys() | {"lock_settings", "post_setup"}):
            raise ValueError("These settings are not the application's to give.")

    @property
    def root(self) -> Path | None:
        return self._place.machine

    @property
    def lost(self) -> bool:
        """Whether it cannot be said now where the machine is, which is not the same as having
        none: the file that says it cannot be read, or its drive is not there."""
        root = self.root
        return bool(self._place.problem) or root is not None and not Path(root.anchor).exists()

    def problem(self) -> str:
        """Why no new run can get a machine on this PC, or nothing. Only looks."""
        if self._place.problem:
            return f"It is not known where the machine is: {self._place.problem}."
        if self.root is None:
            return "No machine is set up on this PC. " + _BUILD
        if any(not (self.root / "keys" / name).is_file() for name in _KEYS):
            return "The keys of the machine are missing. " + _BUILD
        if not (self.root / "disks" / run_disks.CLEAN).is_file():
            return "The clean disk of the machine is missing. " + _BUILD
        return ""

    def settings(self) -> dict:
        """What the life.toml of a run with this machine says of it."""
        if self.root is None:
            raise DiskError(self.problem())
        return self._more | _named(self._place)

    def template(self, plain: str) -> str:
        """The host's settings for a run without a machine, turned into one with it."""
        named = "".join(f"{key} = {_written(value)}\n" for key, value in self.settings().items())
        rest = "".join(x for x in plain.splitlines(keepends=True) if not _WORLD.match(x))
        kept = {key: value for key, value in tomllib.loads(plain).items() if key != "world"}
        if tomllib.loads(named + rest) != kept | self.settings():
            raise ValueError("The settings of the run and of its machine conflict.")
        return named + rest

    def named_by(self, profile: dict) -> bool:
        """Whether a run's settings name exactly this machine, and nothing else of one."""
        if self.root is None:
            return False
        named = _named(self._place)
        return {k: v for k, v in profile.items() if k in named or k.startswith("vm_")} == named

    def size_of(self, life: Path, publication: Callable, record: Callable):
        """Where the owner changes the processors and memory of this run until its first start.
        `record`: as in MachineSettings, the registry of the runs.
        MachineSettingsError when the run or its disk is not this machine's."""
        from .machine_settings import MachineSettings

        given = self._more.get("machine_profile")
        return MachineSettings(
            _Runs(self),
            "",
            SimpleNamespace(life=life, machine=self.root),
            stopped=None,
            publication=publication,
            record=record,
            defaults=MachineProfile.from_table(given) if given else None,
        )

    @contextlib.contextmanager
    def disk_for(self, life: Path, key: str):
        """A disk for the new run in `life`, whose folder is put in place inside this block."""
        if why := self.problem():
            raise DiskError(why)
        with run_disks.allotted(power.VmPaths.at(self.root), life, key):
            yield


def _written(value) -> str:
    if not isinstance(value, dict):
        return _toml(value)
    return "{" + ", ".join(f"{key} = {_toml(one)}" for key, one in value.items()) + "}"


class _Runs:
    """In place of machine_assignment.MachineRegistry, which knows one run and one disk for each
    machine. Here the run's own settings and the record of the disks say whose the machine is."""

    def __init__(self, machine: RunMachine):
        self._machine = machine

    def verify(self, _assignment: str, target) -> bool:
        try:
            profile = tomllib.loads((target.life / LIFE_FILE).read_text("utf-8"))
            run_disks.disk_of(target.machine, target.life)
        except (OSError, ValueError, TypeError, DiskError):
            return False
        return self._machine.named_by(profile)

    @contextlib.contextmanager
    def reserve(self, assignment: str, target, **_stopped):
        """No start of any run on this machine begins meanwhile. Another run may be at work on it:
        only this run's settings are changed, and only before its own first start. Nothing is
        written into the run's folder for it."""
        from .machine_assignment import AssignmentUnavailable

        with power.machine_transition(power.VmPaths.at(target.machine), seconds=1.0) as held:
            if not held:
                raise AssignmentUnavailable("A start is under way.")
            yield lambda: self.verify(assignment, target)


def _named_keys() -> set[str]:
    return _named(place.Place(machine=place.NOWHERE)).keys()
