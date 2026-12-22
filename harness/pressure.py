"""A low-memory and low-disk guard (Settings.resource_watch), host side only.

Low memory or disk space is reported with a margin before the warning clears.
The files record continues. Below DISK_HOLD_BYTES, indexing and new actions
are held until recording can resume at DISK_RELEASE_BYTES. The action hold is
written once to ALERT.txt.

Never delays a stop: nothing here waits, takes a lock a stop needs or touches a stop's marks.
A reading that cannot be had counts as no pressure (a guard that cannot see must not stop the model).
The state is kept in data_dir/resources.json for `owner status`; nothing here is shown to the model
or put in the model's archive."""
from __future__ import annotations

import json
import math
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .control import write_alert

MIB = 1024 * 1024
GIB = 1024 * MIB
RAM_PAUSE_MIB = 2048.0
RAM_RESUME_MIB = 3072.0
DISK_PAUSE_BYTES = 10 * GIB
DISK_RESUME_BYTES = 12 * GIB
DISK_HOLD_BYTES = 2 * GIB
DISK_RELEASE_BYTES = 3 * GIB
LOOK_EVERY_SECONDS = 2.0
SAVE_EVERY_SECONDS = 60.0
STATE_FILE = "resources.json"
FRESH_SECONDS = 300.0
STAMP_PRECISION = 0.1


def _disk_hold(free: int | None, was_held: bool) -> bool:
    return free is not None and free < (DISK_RELEASE_BYTES if was_held else DISK_HOLD_BYTES)


class Pressure:
    """`sampler`: health.Sampler (available_ram_mib). `disk_free`: bytes free on the life's
    disk (default shutil.disk_usage of its data folder). `log`: the host log's writer."""

    def __init__(self, data_dir: Path, sampler: Any, log: Callable[[str], None] = lambda t: None,
                 disk_free: Optional[Callable[[], Optional[int]]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, alert: bool = True):
        self.data_dir = Path(data_dir)
        self.sampler = sampler
        self.log = log
        self.clock = clock
        self.wall = wall
        self.alert = alert
        self._disk_free = disk_free or self._free_here
        self._looked: Optional[float] = None
        self._saved: Optional[float] = None
        self.ram: Optional[float] = None
        self.free: Optional[int] = None
        self.low_since: float | None = None
        self.low_why: list[str] = []
        self.held_since: Optional[float] = None
        self._alerted = False
        self._index_check: float | None = None
        self._index_held = False

    def index_disk_held(self) -> bool:
        """Indexer thread only. Do not run the loop's sampler, logging or alerts here."""
        now = self.clock()
        if self._index_check is None or now - self._index_check >= LOOK_EVERY_SECONDS:
            self._index_check = now
            try:
                free = self._disk_free()
            except Exception:
                free = None
            self._index_held = _disk_hold(free, self._index_held)
        return self._index_held

    def _free_here(self) -> Optional[int]:
        return shutil.disk_usage(self.data_dir).free

    def actions_held(self) -> bool:
        """Whether no new reply or action of the model's is to be begun. Never raises, never waits."""
        self.look()
        return self.held_since is not None



    def look(self, force: bool = False) -> None:
        now = self.clock()
        if not force and self._looked is not None and 0 <= now - self._looked < LOOK_EVERY_SECONDS:
            return
        self._looked = now
        try:
            self._read()
            self._decide()
            self._save(force=False)
        except Exception:
            pass

    def _read(self) -> None:
        try:
            ram = self.sampler.available_ram_mib()
        except Exception:
            ram = None
        try:
            free = self._disk_free()
        except Exception:
            free = None
        self.ram, self.free = ram, free

    def _decide(self) -> None:
        was_held = self.held_since is not None
        previous = self.low_why
        why: list[str] = []
        if self.ram is not None:
            limit = RAM_RESUME_MIB if "memory" in previous else RAM_PAUSE_MIB
            if self.ram < limit:
                why.append("memory")
        if self.free is not None:
            limit = DISK_RESUME_BYTES if "disk" in previous else DISK_PAUSE_BYTES
            if self.free < limit:
                why.append("disk")
        held = _disk_hold(self.free, was_held)
        wall = self.wall()
        self.low_why = why
        if why and not previous:
            self.low_since = wall
            self._say("low resources: " + self._numbers())
        elif not why and previous:
            self.low_since = None
            self._say("low resource warning cleared: " + self._numbers())
        if held and not was_held:
            self.held_since = wall
            self._say(f"no new reply or action of the model's is begun: {self._free_text()} free on the "
                      f"disk of the archive (under {DISK_HOLD_BYTES / GIB:.0f} GB); recording to "
                      f"the archive cannot be guaranteed")
            self._alert()
        elif not held and was_held:
            self.held_since = None
            self._alerted = False
            self._say(f"the model's actions are begun again: {self._free_text()} free on the disk of the "
                      f"archive")
        if held != was_held or why != previous:
            self._save(force=True)



    def _free_text(self) -> str:
        return "not known" if self.free is None else f"{self.free / GIB:,.1f} GB"

    def _numbers(self) -> str:
        parts = []
        if self.ram is not None:
            parts.append(
                f"free memory {self.ram / 1024:,.1f} GB (warning under "
                f"{RAM_PAUSE_MIB / 1024:.0f} GB)"
            )
        if self.free is not None:
            parts.append(
                f"free disk {self.free / GIB:,.1f} GB (warning under "
                f"{DISK_PAUSE_BYTES / GIB:.0f} GB)"
            )
        return "; ".join(parts) or "no reading"

    def _say(self, text: str) -> None:
        try:
            self.log(f"resources: {text}")
        except Exception:
            pass

    def _alert(self) -> None:
        if not self.alert or self._alerted:
            return
        self._alerted = True
        try:
            write_alert(self.data_dir, f"the disk of the archive has {self._free_text()} free "
                                       f"(under {DISK_HOLD_BYTES / GIB:.0f} GB): no new reply or "
                                       f"action of the model's is begun until there is more room")
        except Exception:
            pass



    def state(self) -> dict:
        return {
            "ts": round(self.wall(), 1),
            "ram_available_mib": None if self.ram is None else round(self.ram),
            "disk_free_bytes": self.free,

            "optional_paused_since": None,
            "paused_why": [],
            "low_since": self.low_since,
            "low_why": self.low_why,
            "actions_held_since": self.held_since,
        }

    def _save(self, force: bool) -> None:
        now = self.clock()
        if not force and self._saved is not None and 0 <= now - self._saved < SAVE_EVERY_SECONDS:
            return
        self._saved = now
        path = self.data_dir / STATE_FILE
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(self.state()), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass




def read_state(data_dir: Path) -> Optional[dict]:
    try:
        state = json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) and isinstance(state.get("ts"), (int, float)) else None


def lines(data_dir: Path, now: float, running: bool, fmt_clock: Callable[[float], str],
          fmt_span: Callable[[float], str]) -> list[str]:
    """What `owner status` says of the guard: nothing for a life whose harness does not run (the
    file is then the last run's) or that never wrote one."""
    return status(data_dir, now, running, fmt_clock, fmt_span)[0]


def status(
    data_dir: Path,
    now: float,
    running: bool,
    fmt_clock: Callable[[float], str],
    fmt_span: Callable[[float], str],
) -> tuple[list[str], bool]:
    """Resource lines and whether this same measurement accounts for a pause."""
    state = read_state(data_dir)
    if not running or state is None:
        return [], False
    age = now - state["ts"]
    if not math.isfinite(age) or age < -STAMP_PRECISION:
        return ["Resources: measurement time not valid"], False
    if age > FRESH_SECONDS:
        return [
            f"Resources: not measured for {fmt_span(age)} (the harness measures at each "
            "wait; a long step can hold it)"
        ], False
    ram, free = state.get("ram_available_mib"), state.get("disk_free_bytes")
    nums = ", ".join(
        x
        for x in (
            None if ram is None else f"free memory {ram / 1024:,.1f} GB",
            None if free is None else f"free disk {free / GIB:,.1f} GB",
        )
        if x
    )
    out = []
    held = state.get("actions_held_since")
    low = state.get("low_since", state.get("optional_paused_since"))
    if held is not None:
        out.append(
            f"Resources: THE MODEL'S ACTIONS ARE HELD since {fmt_clock(held)}: {nums}. "
            f"The hold begins below {DISK_HOLD_BYTES / GIB:.0f} GB free on the archive disk "
            f"and lifts at {DISK_RELEASE_BYTES / GIB:.0f} GB. No new reply or action is begun. "
            "A stop still works."
        )
    elif low is not None:
        reasons = state.get("low_why", state.get("paused_why")) or []
        what = " and ".join("free memory" if w == "memory" else "free disk" for w in reasons)
        out.append(f"Resources: low {what or 'space'} since {fmt_clock(low)}: {nums}.")
    else:
        out.append(f"Resources: {nums or 'no reading'}.")
    return out, held is not None
