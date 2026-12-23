"""The machine of this window's run, for the owner's page: its resources, its disk, and the choice
of processors and memory before the first start.

The service is harness/machine_settings.py, bound by the host to one enrolled run. Without it the
page only shows what the run's own files say. Nothing here starts, stops or contacts a machine.
Read when the owner opens the page: with the service each look hashes the enrolled scripts and,
before the first start, lists processes.
"""

import json
import math
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict

from harness import power, run_disks, startwindow
from harness.health import PcSampler
from harness.life_folder import BEGUN_WITH, LIFE_FILE, SETTINGS_LOCK, _settings_file
from harness.machine_profile import (
    MAX_CPUS,
    MAX_MEMORY_MB,
    MIN_CPUS,
    MIN_MEMORY_MB,
    MachineProfile,
)
from harness.machine_settings import (
    MachineSettings,
    MachineSettingsConflict,
    MachineSettingsError,
    MachineSettingsPublished,
)
from harness.machine_settings import _locked as start_mark

from . import run_drafts

ROUTE = "/api/machine"
BODY_LIMIT = 256
DISK = "disk/machine.qcow2"
_STARTED = ("archive_present", "startup_recorded")

UNREAD = "The saved processors and memory could not be read."
DIFFERENT = (
    "The run's settings file names other processors or memory than the ones fixed at the first "
    "start. The run cannot start like this."
)
OTHER_RUN = "Another run used this disk last. This run cannot start while that machine still runs."
NOT_MATCHED = "The machine, its disk or its scripts are not confirmed as the ones of this run."
BEGINNING = (
    "The first start has begun, but nothing is fixed yet. The choice can no longer be changed here."
)
NO_CPUS = "This PC has too few processors for this choice. One is always kept free."
NO_MEMORY = "Not enough memory is free on this PC now. The run cannot start like this."
UNKNOWN_CPUS = "The processors of this PC could not be read."
UNKNOWN_MEMORY = "The free memory of this PC could not be read."
REFUSED = (
    "Nothing was saved. Another change or start is under way, or the machine is not confirmed as "
    "stopped and belonging to this run."
)
CHANGED = "Nothing was saved. The run was started or its settings were changed meanwhile."
UNCONFIRMED = "The choice was written, but not confirmed. Open this page again to see it."
OUT_OF_RANGE = "Nothing was saved. Choose processors and memory within the limits shown."
FAILED = "The machine of this run could not be read now."
NOT_HERE = "The machine cannot be changed in this window."
_REASONS = {
    "stop_unverified": "No change is possible now: the machine is not confirmed as stopped.",
    "incompatible_setup": "The setup of this run does not allow a choice of processors and memory.",
}


class Machine:
    """One run's settings service with the check that a request is the owner's."""

    def __init__(self, service: MachineSettings, authorized: Callable):
        self.service, self.authorized = service, authorized

        self.turn = threading.Lock()


def allowed(server, service) -> bool:
    """Only the service of this window's own run and machine."""
    life = server.life
    if type(service) is not MachineSettings or not run_drafts.eligible(life):
        return False
    vm = power.VmPaths.for_life(life.s)
    return (
        vm is not None and service.target.life == life.folder and service.target.machine == vm.root
    )


def of(server, request) -> Machine | None:
    found = server.machine
    if found and server._authorized(request, found.authorized) and found is server.machine:
        return found
    return None


def _host(s) -> dict:
    """What this PC can give a machine that is not running yet. None: it could not be read."""
    cpus, free = startwindow._available_cpus(), PcSampler().available_ram_mib()
    return {
        "cpus": cpus if type(cpus) is int and cpus > 0 else None,
        "free_mb": int(free) if type(free) in (int, float) and math.isfinite(free) else None,
        "kept_mb": startwindow.kept_free(s),
        "least": {"cpus": MIN_CPUS, "memory_mb": MIN_MEMORY_MB},
        "most": {
            "cpus": min(MAX_CPUS, cpus - 1) if type(cpus) is int else None,
            "memory_mb": MAX_MEMORY_MB,
        },
    }


def _room(profile: MachineProfile, host: dict) -> list[str]:
    """What startwindow._host_room will refuse at the start, in the page's words."""
    cpus, free = host["cpus"], host["free_mb"]
    out = []
    if cpus is None or cpus <= profile.cpus:
        out.append(UNKNOWN_CPUS if cpus is None else NO_CPUS)
    if free is None or free < profile.memory_mb + host["kept_mb"]:
        out.append(UNKNOWN_MEMORY if free is None else NO_MEMORY)
    return out


def _record(life) -> dict | None:
    """What the first start recorded. None: nothing yet, also while that start is under way or
    when it was cut off. A run from before such records has contexts and gives an empty one."""
    if life.db.waiting:
        return None
    if value := life.db.value("SELECT value FROM state WHERE key=?", BEGUN_WITH):
        return json.loads(value)
    return {} if life.db.one("SELECT 1 FROM contexts LIMIT 1") else None


def _saved(life) -> tuple[bool, MachineProfile | None, list[str]]:
    """Whether the first start has fixed the settings, the resources, and what is wrong."""
    value = _settings_file(life.folder / LIFE_FILE, direct=False).get("machine_profile")
    record = _record(life)
    if record is None:
        return False, None if value is None else MachineProfile.from_table(value), []
    lock = record.get(SETTINGS_LOCK)
    if not lock:
        return True, None, []
    locked = None
    if lock.keys() & {"machine_cpus", "machine_memory_mb"}:
        locked = MachineProfile(lock["machine_cpus"], lock["machine_memory_mb"])
    same = value == (None if locked is None else asdict(locked))
    return True, locked, [] if same else [DIFFERENT]


def _disk(life) -> dict:
    """From the records only. No image is opened and no process looked at."""
    vm = power.VmPaths.for_life(life.s)
    if run_disks.separate(vm.root):
        return _own_disk(vm, life)
    path = vm.root / DISK
    try:
        size = path.stat().st_size
    except OSError:
        size = None
    used = None
    if record := startwindow.last_start(vm):
        folder = record.get("life_folder")
        if type(folder) is str and folder:
            used = "this" if startwindow._same_folder(folder, life.folder) else "other"
    elif not (vm.run / power.AUTH_FILE).exists():
        used = "none"
    return {"name": path.name, "bytes": size, "last_used_by": used, "assigned": None}


def _own_disk(vm, life) -> dict:
    """Each run of this machine has a disk of its own, wherever that lies now."""
    size = None
    with suppress(OSError, run_disks.DiskError):
        size = run_disks.disk_of(vm.root, life.folder).stat().st_size
    used = "none" if life.db.waiting else "this"
    return {"name": "a disk of its own", "bytes": size, "last_used_by": used, "assigned": None}


def _choice(here: Machine, server, request, out: dict) -> None:
    """The service's own view, which also says whether the disk is this run's."""
    try:
        with here.turn:
            view = here.service.view(authorize=lambda: of(server, request) is here)
    except MachineSettingsError:
        out["problems"].append(NOT_MATCHED)
        return
    out["disk"]["assigned"] = True
    out["standard"] = asdict(view.defaults) if view.defaults else None
    if view.reason is None:
        out["revision"] = view.revision
    elif view.reason not in _STARTED:
        out["problems"].append(_REASONS.get(view.reason, NOT_MATCHED))


def look(server, request) -> dict:
    life = server.life
    if not life.mode.live or life.s.world != "vm":
        return {"machine": None}
    disk = _disk(life)
    out = {"resources": None, "standard": None, "read": True, "fixed": False, "revision": None}
    out |= {"disk": disk, "host": None, "problems": []}
    try:
        out["fixed"], profile, out["problems"] = _saved(life)
        out["resources"] = asdict(profile) if profile else None
    except Exception:
        out["read"], out["problems"] = False, [UNREAD]
        out["fixed"] = not life.db.waiting
    if here := of(server, request):
        _choice(here, server, request, out)
    if disk["last_used_by"] == "other":
        out["problems"].append(OTHER_RUN)
    if not out["fixed"] and start_mark(life.folder):
        out["revision"] = None
        out["problems"].append(BEGINNING)
    elif not out["fixed"]:
        out["host"] = _host(life.s)
        if out["resources"]:
            out["problems"] += _room(profile, out["host"])
    return {"machine": out}


class _Refused(Exception):
    """Before the service was asked: the status and the words for the page."""


def _wanted(body: dict) -> MachineProfile | None:
    if body.keys() == {"revision", "restore_default"} and body["restore_default"] is True:
        return None
    if body.keys() != {"revision", "cpus", "memory_mb"}:
        raise _Refused(400, "Invalid request.")
    try:
        profile = MachineProfile(body["cpus"], body["memory_mb"])
    except ValueError:
        raise _Refused(400, OUT_OF_RANGE) from None

    cpus = startwindow._available_cpus()
    if type(cpus) is not int or cpus <= profile.cpus:
        raise _Refused(422, f"Nothing was saved. {NO_CPUS if type(cpus) is int else UNKNOWN_CPUS}")
    return profile


def _save(server, request, body: dict) -> dict:
    here = of(server, request)
    if here is None:
        raise _Refused(403, NOT_HERE)

    profile = _wanted(body) or here.service.defaults
    try:
        with here.turn:
            here.service.apply(
                body["revision"], profile, authorize=lambda: of(server, request) is here
            )
    except MachineSettingsPublished:
        raise _Refused(503, UNCONFIRMED) from None
    except MachineSettingsConflict:
        raise _Refused(409, CHANGED) from None
    except MachineSettingsError:

        raise _Refused(409, CHANGED if start_mark(server.life.folder) else REFUSED) from None
    return look(server, request)


def answer(request, payload: dict) -> tuple[int, dict]:
    """Status and body for one request of the page. Every reason given is a fixed sentence."""
    try:
        if request.command == "POST":
            return 200, _save(request.server, request, payload)
        if payload:
            raise _Refused(400, "Unexpected machine parameters.")
        return 200, look(request.server, request)
    except _Refused as refusal:
        status, words = refusal.args
        return status, {"error": words}
    except Exception:
        return 503, {"error": FAILED}
