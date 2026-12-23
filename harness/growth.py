"""How fast the life's files grow, by category, and how many days the room lasts
(Settings.resource_watch), host side only.

The categories (their folders are `category_paths`): the archive (life.db and its log), search
vectors, pictures, the owner's record of the model's files, the model's machine's proxy logs, the model's machine's disk
image (its snapshots are kept inside it), copies (the daily backups and the archive copy), and
the host's own logs. A measurement walks the folders in a thread of its own, at most every
EVERY_SECONDS, within a time budget (a category not finished is marked partial and its figure is
a floor); it never runs in the loop's thread and holds nothing a stop needs. Each is appended to
data_dir/growth.jsonl, which `projection` reads for the rate over the last week."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from .control import rotate

EVERY_SECONDS = 1800.0
BUDGET_SECONDS = 20.0
HISTORY_FILE = "growth.jsonl"
HISTORY_MAX_BYTES = 2_000_000
WINDOW_DAYS = 7.0
MIN_SPAN_SECONDS = 3600.0
FRESH_SECONDS = 4 * 3600.0
NAMES = {"archive": "archive (life.db)", "vectors": "search vectors",
         "pictures": "pictures", "message files": "messages and the files with them",
         "files record": "the files record",
         "proxy logs": "the model's machine's proxy logs (shared by every life on it)",
         "disk image": "the model's machine's disk image with its snapshots",
         "copies": "copies (daily backups, archive copy)", "host logs": "host logs"}
GIB = 2 ** 30


def category_paths(s) -> dict[str, list[Path]]:
    d = s.data_dir
    out: dict[str, list[Path]] = {
        "archive": [s.db_path, s.db_path.with_name(s.db_path.name + "-wal"),
                    s.db_path.with_name(s.db_path.name + "-shm")],
        "vectors": [d / "vectors", s.vectors_path.parent],
        "pictures": [s.screens_dir, s.mail_pictures_dir],
        "message files": [s.mail_in_dir.parent],
        "files record": [d / "machine-files"],
        "copies": [s.backups_path, s.mirror_dir],
        "host logs": [s.host_log_path, s.server_log_path, d / "health.jsonl"],
    }
    if s.world == "vm":
        from . import run_disks

        machine = Path(s.vm_qmp_address).parent.parent
        out["proxy logs"] = [machine / "logs"]
        out["disk image"] = [machine / "disk"]
        if run_disks.separate(machine):
            with contextlib.suppress(run_disks.DiskError):
                out["disk image"] = [run_disks.disk_of(machine, d.parent)]
    return out


def size_of(paths: list[Path], deadline: float) -> tuple[int, bool]:
    """Count regular files under disjoint paths. Missing optional roots are normal."""
    total, partial = 0, False
    roots = set(paths)
    stack = list(roots)
    while stack:
        if time.monotonic() > deadline:
            return total, True
        path = stack.pop()
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
            elif stat.S_ISDIR(info.st_mode) and not path.is_junction():
                with os.scandir(path) as entries:
                    for entry in entries:
                        if time.monotonic() > deadline:
                            return total, True
                        try:
                            child = entry.stat(follow_symlinks=False)
                        except OSError:
                            partial = True
                            continue
                        if stat.S_ISDIR(child.st_mode):
                            stack.append(Path(entry.path))
                        elif stat.S_ISREG(child.st_mode):
                            total += child.st_size
        except FileNotFoundError:
            partial |= path not in roots
        except OSError:
            partial = True
    return total, partial


def volume_of(path: Path) -> str:
    try:
        return os.path.splitdrive(str(Path(path).resolve()))[0].upper() or "/"
    except OSError:
        return "?"


def measure(s, budget: float = BUDGET_SECONDS, wall: Callable[[], float] = time.time) -> dict:
    """One measurement: bytes by category, the categories left partial, and the free bytes of
    each volume the categories are on."""
    deadline = time.monotonic() + budget
    paths = category_paths(s)
    if volume_of(s.backups_path) != volume_of(s.mirror_dir):
        paths.pop("copies")
        paths["daily backups"] = [s.backups_path]
        paths["archive copy"] = [s.mirror_dir]
    bytes_, partial, volumes = {}, [], {}
    if "vectors" in paths:
        try:
            paths["vectors"].extend(
                p for p in s.data_dir.iterdir() if p.name.startswith("recall-shadow")
            )
        except OSError:
            partial.append("vectors")
    for name, ps in paths.items():
        n, cut = size_of(ps, deadline)
        bytes_[name] = n
        volumes[name] = volume_of(ps[0])
        if (cut or volumes[name] == "?") and name not in partial:
            partial.append(name)
    free = {}
    for vol in set(volumes.values()):
        probe = next((p for n, ps in paths.items() if volumes.get(n) == vol for p in ps), None)
        try:
            anchor = Path(probe)
            while not anchor.exists() and anchor != anchor.parent:
                anchor = anchor.parent
            free[vol] = shutil.disk_usage(anchor).free
        except OSError:
            pass
    return {"ts": round(wall(), 1), "bytes": bytes_, "partial": partial,
            "volumes": volumes, "free": free}


def record(s, m: dict) -> None:
    """Append `m` to the history and keep it as the latest (growth-latest.json). Never raises."""
    try:
        path = s.data_dir / HISTORY_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        rotate(path, HISTORY_MAX_BYTES)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(m) + "\n")
    except Exception:
        pass


class Sampler:
    """Measures in a daemon thread at most every EVERY_SECONDS; `poke` is cheap and never
    waits (the loop calls it where it waits anyway)."""

    def __init__(self, s, every: float = EVERY_SECONDS, budget: float = BUDGET_SECONDS,
                 wall: Callable[[], float] = time.time):
        self.s, self.every, self.budget, self.wall = s, every, budget, wall
        self._at: Optional[float] = None
        self._thread: Optional[threading.Thread] = None

    def poke(self) -> None:
        try:
            now = time.monotonic()
            if self._at is not None and now - self._at < self.every:
                return
            if self._thread is not None and self._thread.is_alive():
                return
            self._at = now
            self._thread = threading.Thread(target=self._run, name="growth", daemon=True)
            self._thread.start()
        except Exception:
            pass

    def _run(self) -> None:
        try:
            record(self.s, measure(self.s, self.budget, self.wall))
        except Exception:
            pass


def history(data_dir: Path) -> list[dict]:
    out = []
    base = Path(data_dir) / HISTORY_FILE
    for p in (base.with_name(base.name + ".1"), base):
        try:
            for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    m = json.loads(raw)
                    if isinstance(m, dict) and isinstance(m.get("bytes"), dict):
                        out.append(m)
                except ValueError:
                    pass
        except OSError:
            pass
    return sorted(out, key=lambda m: m.get("ts", 0))


def projection(points: list[dict]) -> Optional[dict]:
    """Rates and days left from the points of the last WINDOW_DAYS: per category bytes a day
    (never below 0: a restored disk image is no shrinking), per volume the days left at the
    summed rate of its categories. None when the history is too short."""
    if len(points) < 2:
        return None
    last = points[-1]
    window = [m for m in points if m["ts"] >= last["ts"] - WINDOW_DAYS * 86400]
    volumes = last.get("volumes", {})
    if last.get("partial") or any(volumes.get(k) in (None, "?") for k in last["bytes"]):
        return None
    first = next(
        m
        for m in window
        if not m.get("partial")
        and m["bytes"].keys() == last["bytes"].keys()
        and m.get("volumes") == last.get("volumes")
    )
    span = last["ts"] - first["ts"]
    if span < MIN_SPAN_SECONDS:
        return None
    rate = {k: max(0.0, (last["bytes"].get(k, 0) - first["bytes"].get(k, 0)) / span * 86400)
            for k in last["bytes"]}
    per_volume: dict[str, float] = {}
    for k, r in rate.items():
        v = (last.get("volumes") or {}).get(k)
        if v:
            per_volume[v] = per_volume.get(v, 0.0) + r
    days = {}
    for v, r in per_volume.items():
        free = (last.get("free") or {}).get(v)
        if free is not None:
            days[v] = None if r <= 0 else free / r
    return {"span": span, "rate": rate, "volume_rate": per_volume, "days": days,
            "last": last}


def _size(n: float) -> str:
    for unit, step in (("GB", GIB), ("MB", 2 ** 20), ("KB", 1024)):
        if abs(n) >= step:
            return f"{n / step:,.1f} {unit}"
    return f"{n:,.0f} B"


def lines(data_dir: Path, now: float, fmt_span: Callable[[float], str]) -> list[str]:
    """What `owner status` says of growth. Nothing for a life that never measured."""
    points = history(data_dir)
    if not points:
        return []
    last = points[-1]
    cats = last["bytes"]
    proj = projection(points)
    head = f"Growth (measured {fmt_span(max(0.0, now - last['ts']))} ago"
    if now - last["ts"] > FRESH_SECONDS:
        head += "; the harness is not measuring now"
    head += "): "
    parts = []
    for k, n in cats.items():
        text = f"{NAMES.get(k, k)} {_size(n)}" + (" (at least)" if k in last.get("partial", []) else "")
        if proj:
            text += f", +{_size(proj['rate'].get(k, 0))} a day"
        parts.append(text)
    out = [head + "; ".join(parts)]
    if proj is None:
        out.append(
            f"Room: not projected yet (needs complete measurements on the same drives "
            f"at least {MIN_SPAN_SECONDS / 60:,.0f} minutes apart)."
        )
        free = last.get("free") or {}
        if free:
            out.append("Room: " + ", ".join(f"{_size(b)} free on {v}" for v, b in free.items()))
        return out
    bits = []
    for v, d in sorted(proj["days"].items(), key=lambda kv: (kv[1] is None, kv[1] or 0)):
        free = last["free"][v]
        rate = proj["volume_rate"][v]
        bits.append(f"{v} {_size(free)} free, " + ("no growth seen" if d is None else
                    f"full in about {d:,.0f} days at +{_size(rate)} a day"))
    out.append(f"Room (rate over the last {fmt_span(proj['span'])}): " + "; ".join(bits))
    return out
