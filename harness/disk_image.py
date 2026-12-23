"""What is inside a disk file of the machine (qcow2): its snapshots, what each alone holds on to,
and the few things done to a file with qemu-img. Whose disk it is, and that nothing has it open, is
for the caller to know (run_disks, machine_checkpoint).

A snapshot lies inside the disk file. Deleting it gives its room back to that file, which uses it
again before it grows; the file itself never gets smaller."""

import json
import os
import re
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_HEADER = struct.Struct(">4sIQIIQIIQQIIQQ")
_ENTRY = struct.Struct(">QIHHIIQII")
_MAGIC = b"QFI\xfb"
_OFFSET = np.uint64(0x00FFFFFFFFFFFE00)
_COMPRESSED = np.uint64(1 << 62)
_MAX_SNAPSHOTS = 4096
_MAX_TABLE = 32 * 2**20
_DIRTY, _CORRUPT, _DATA_ELSEWHERE, _LONG_ENTRIES = 1, 2, 4, 16
_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SECONDS = 1800


class ImageError(Exception):
    """The disk file could not be read or changed. For the owner."""


@dataclass(frozen=True)
class Snapshot:
    name: str
    made_ts: float
    table: int
    entries: int


@dataclass(frozen=True)
class _Head:
    cluster: int
    features: int
    table: int
    entries: int
    snapshots: tuple[Snapshot, ...]


def _read(file, at: int, size: int) -> bytes:
    if size > _MAX_TABLE:
        raise ValueError
    file.seek(at)
    data = file.read(size)
    if len(data) != size:
        raise ValueError
    return data


def _head(file) -> _Head:
    """Refuses a file that would lead QEMU to any other file of this PC."""
    (
        magic,
        version,
        backing,
        _,
        cluster,
        _,
        encrypted,
        entries,
        table,
        _,
        _,
        count,
        at,
        features,
    ) = _HEADER.unpack(_read(file, 0, _HEADER.size))
    if version == 2:
        features = 0
    if (
        magic != _MAGIC
        or version not in (2, 3)
        or backing
        or encrypted
        or features & (_CORRUPT | _DATA_ELSEWHERE)
        or not 9 <= cluster <= 21
        or count > _MAX_SNAPSHOTS
    ):
        raise ValueError
    found = []
    for _ in range(count):
        table_at, size, id_size, name_size, day, part, _, _, extra = _ENTRY.unpack(
            _read(file, at, _ENTRY.size)
        )
        at += _ENTRY.size + extra
        name = _read(file, at + id_size, name_size).decode("utf-8")
        at += id_size + name_size
        at += -at % 8
        found.append(Snapshot(name, day + part / 1e9, table_at, size))
    if len({one.name for one in found}) != len(found):
        raise ValueError
    return _Head(cluster, features, table, entries, tuple(found))


def snapshots(path: Path) -> dict[str, Snapshot]:
    """Every snapshot in the file, by its name. Only looks."""
    try:
        with path.open("rb") as file:
            return {one.name: one for one in _head(file).snapshots}
    except (OSError, ValueError, struct.error):
        raise ImageError("The disk of the run's computer could not be read.") from None


def _clusters(file, head: _Head, at: int, entries: int, seen: dict) -> np.ndarray:
    """Every piece of the file that one state of the disk uses."""
    first = np.frombuffer(_read(file, at, entries * 8), ">u8").astype(np.uint64) & _OFFSET
    used = [np.array([at >> head.cluster], np.uint64)]
    for table in np.unique(first[first != 0]).tolist():
        if table not in seen:
            second = np.frombuffer(_read(file, table, 1 << head.cluster), ">u8").astype(np.uint64)
            packed = second[second & _COMPRESSED != 0]
            plain = second[second & _COMPRESSED == 0] & _OFFSET
            low = np.uint64((1 << (62 - (head.cluster - 8))) - 1)
            seen[table] = np.unique(np.concatenate([plain[plain != 0], packed & low]) >> np.uint64(
                head.cluster
            ))
        used += [np.array([table >> head.cluster], np.uint64), seen[table]]
    return np.unique(np.concatenate(used))


def held_by(path: Path) -> tuple[dict[str, int], int]:
    """(bytes that each snapshot alone holds on to, bytes that all of them hold on to and the disk
    as it is now does not). The first is what deleting that one gives back to the file."""
    try:
        with path.open("rb") as file:
            head, seen = _head(file), {}
            if head.features & _LONG_ENTRIES:
                raise ValueError
            now = _clusters(file, head, head.table, head.entries, seen)
            each = {
                s.name: _clusters(file, head, s.table, s.entries, seen) for s in head.snapshots
            }
    except (OSError, ValueError, struct.error):
        raise ImageError("The disk of the run's computer could not be read.") from None
    size = 1 << head.cluster
    everything = [now, *each.values()]
    places, times = np.unique(np.concatenate(everything), return_counts=True)
    once = places[times == 1]
    alone = {
        name: int(np.isin(used, once, assume_unique=True).sum()) * size
        for name, used in each.items()
    }
    return alone, (len(places) - len(now)) * size





class QemuImg:
    """The machine's own qemu-img. Never on a file that anything has open."""

    def __init__(self, program: Path):
        self.program = program

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [str(self.program), *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            raise ImageError("The machine's program for disks could not be run.") from None

    def _snapshot(self, action: str, name: str, path: Path) -> None:
        if not _NAME.fullmatch(name) or name not in snapshots(path):
            raise ImageError("The disk does not have this checkpoint's copy.")
        if self._run("snapshot", action, name, str(path)).returncode:
            raise ImageError("The disk of the run's computer could not be changed.")

    def go_to(self, name: str, path: Path) -> None:
        """The disk in this file as it was at that snapshot. Only for a copy made for it: broken
        off half way, the file is of no use."""
        self._snapshot("-a", name, path)

    def drop(self, name: str, path: Path) -> None:
        """Broken off at any point, the disk and the other snapshots are whole: at worst the room
        is not given back."""
        self._snapshot("-d", name, path)

    def sound(self, path: Path, *, mend: bool = False) -> bool:
        """Whether every state in the file is whole. Room that is only lost is no fault. `mend`,
        only for a copy: first the counts of what is in use are made right by what really is. A
        break while a snapshot was being made leaves them too high, which harms nothing in the disk
        and is a fault to this check all the same."""
        if mend:
            self._run("check", "-q", "-r", "leaks", "-f", "qcow2", str(path))
        found = self._run("check", "--output=json", "-f", "qcow2", str(path))
        try:
            said = json.loads(found.stdout)
        except ValueError:
            return False
        return found.returncode in (0, 3) and not (said.get("corruptions") or said["check-errors"])


def flushed(path: Path) -> None:
    with path.open("rb+") as file:
        os.fsync(file.fileno())
