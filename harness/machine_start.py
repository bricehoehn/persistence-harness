"""The machine's host process, read locally without contacting the guest.

The supervisor records each QEMU in run\\qemu.pid. Each starts from disk without
-loadvm or -incoming. A guest reboot creates another QEMU (-action reboot=shutdown).
A freeze and thaw keeps the same process and its original creation time.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from .config import Settings


_FILETIME_EPOCH = 11_644_473_600
_RECORD_LIMIT = 16


class Qemu(NamedTuple):
    """The recorded process with its exact Windows creation time."""

    pid: int
    created: int

    @property
    def started_at(self) -> float:
        return self.created / 1e7 - _FILETIME_EPOCH

    def replaced(self, prior: object, last: float, now: float) -> bool:
        """A different process since the previous observation, possibly before its last beat."""
        if not isinstance(prior, dict):
            return False
        pid, created, seen = prior.get("pid"), prior.get("created"), prior.get("seen")
        if type(pid) is not int or pid not in range(1, 1 << 32) or type(created) is not int:
            return False
        old = Qemu(pid, created)
        return (
            type(seen) in (float, int)
            and self != old
            and 0 < created < 1 << 64
            and 0 < old.started_at <= seen <= last <= now
            and seen < self.started_at <= now
        )


def _qemu(vm) -> Qemu | None:
    """Look up the recorded process and its program together through one handle."""
    if vm is None or sys.platform not in ("win32", "darwin"):
        return None
    from .power import _is_program, identity

    try:
        with (Path(vm.run) / "qemu.pid").open("rb") as record:
            raw = record.read(_RECORD_LIMIT)
        if len(raw) == _RECORD_LIMIT or not raw.strip().isdigit():
            return None
        pid = int(raw)
    except (OSError, ValueError):
        return None
    if pid not in range(1, 1 << 32):
        return None
    who = identity(pid)
    if who is None or not who[0] or not _is_program(who[1], vm.qemu_programs):
        return None
    return Qemu(pid, who[0])


def qemu_started_at(vm) -> float | None:
    """Creation time in epoch seconds for the window and files record, when known."""
    process = _qemu(vm)
    return process.started_at if process else None


def reader_for(s: Settings) -> Callable[[], Qemu | None] | None:
    """Read the machine identity once per enabled startup, including the first."""
    if s.world != "vm" or not s.machine_restart_line:
        return None
    from .power import VmPaths

    return lambda: _qemu(VmPaths.for_life(s))
