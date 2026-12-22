"""A plain-text copy of the archive, one JSON-lines file per day (days in UTC).
The database stays the record; the copy can be read without this code, backed
up easily, and holds every field of every item, so a life can be rebuilt from it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .store import Store
from .text import utc_day

STATE_KEY = "mirrored_upto"
BATCH = 2000
BATCH_BYTES = 4 * 1024 * 1024
BLOCK = 65536


_UNSAFE = re.compile("[\x85  \ud800-\udfff]")


class Mirror:
    def __init__(self, store: Store, directory: Path, stopping: Callable[[], bool] = lambda: False):
        self.store = store
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._stopping = stopping
        self._checked = False

    def _check_stop(self) -> None:
        if self._stopping():
            raise OSError("archive copy verification interrupted by a stop")

    def _matches(self, path: Path, expected: bytes) -> bool:
        if path.is_symlink() or not path.is_file():
            raise OSError(f"not an ordinary archive copy: {path}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(BLOCK):
                self._check_stop()
                digest.update(chunk)
        return digest.digest() == expected

    def _reconcile(self) -> None:
        """A restored database includes its cursor but may have different daily files.
        Compare once per opening, one row at a time. Keep divergent files intact in
        a separate folder before replaying. A failed move leaves verification due."""
        upto = int(self.store.get(STATE_KEY, 0))
        expected = {}
        last = 0
        for row in self.store.db.execute("SELECT * FROM items WHERE id <= ? ORDER BY id", (upto,)):
            self._check_stop()
            day = utc_day(row["ts"])
            if day not in expected:
                expected[day] = hashlib.sha256()
            expected[day].update(_line(row))
            last = row["id"]
        prior = None
        for path in sorted(self.dir.iterdir()):
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.jsonl", path.name.lower()):
                continue
            self._check_stop()
            digest = expected.pop(path.stem, None)


            if self._matches(path, digest.digest() if digest else b"") and path.suffix == ".jsonl":
                continue
            if prior is None:
                prior = Path(tempfile.mkdtemp(prefix="previous-", dir=self.dir))
            path.rename(prior / path.name)
        if expected or prior or last != upto:
            self.store.set(STATE_KEY, 0)

    def sync(self) -> int:
        """Append every archive item not yet copied; return how many were taken.
        Safe to call at any time: after a crash, items already in a day's file
        are not written twice, and a line left half-written is ended first."""
        if not self._checked:
            self._reconcile()
        total = 0



        known: dict[Path, int] = {}
        while True:


            if not self._checked:
                self._check_stop()
            upto = int(self.store.get(STATE_KEY, 0))



            last = upto
            size = 0
            for item_id, n in self.store.db.execute(
                    "SELECT id, octet_length(text) FROM items WHERE id > ? ORDER BY id LIMIT ?",
                    (upto, BATCH)).fetchall():
                if last > upto and size + (n or 0) > BATCH_BYTES:
                    break
                last, size = item_id, size + (n or 0)
            if last == upto:
                self._checked = True
                return total
            rows = self.store.db.execute(
                "SELECT * FROM items WHERE id > ? AND id <= ? ORDER BY id", (upto, last)).fetchall()
            if not rows:
                return total
            by_day: dict[str, list] = {}
            for r in rows:
                day = utc_day(r["ts"])
                by_day.setdefault(day, []).append(r)
            for day, items in by_day.items():
                path = self.dir / f"{day}.jsonl"
                now_last = (_append(path, items) if path not in known
                            else _append(path, items, already=known[path]))
                if isinstance(now_last, int):
                    known[path] = now_last
            self.store.set(STATE_KEY, rows[-1]["id"])
            total += len(rows)


def _append(path: Path, rows: list, already: Optional[int] = None) -> int:
    """Append the lines of `rows` not yet in the day's file `path` (`already`: the item last in
    it, when known; else read from the file). Returns the item now last in the file."""
    if already is None:
        already = _last_id(path)
    new = [r for r in rows if r["id"] > already]
    if not new:
        return already
    with open(path, "a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")

        for r in new:
            f.write(_line(r))
        f.flush()
        os.fsync(f.fileno())
    return new[-1]["id"]


def _line(r) -> bytes:
    text = json.dumps({
        "id": r["id"], "ts": r["ts"],
        "time": datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(),
        "context": r["context_no"], "kind": r["kind"], "source": r["source"],
        "origin": r["origin"], "searchable": bool(r["searchable"]), "text": r["text"],
        "meta": json.loads(r["meta"]) if r["meta"] else None,
    }, ensure_ascii=False)
    text = _UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)
    return (text + "\n").encode("utf-8")


def _last_id(path: Path) -> int:
    """The item number on the last whole line of a day's file, or 0."""
    if not path.exists():
        return 0
    for line in _lines_backward(path):
        try:
            return int(json.loads(line)["id"])
        except (ValueError, KeyError, TypeError):
            continue
    return 0


def _lines_backward(path: Path) -> Iterator[bytes]:
    """The lines of a file, last first, however long each one is."""
    with open(path, "rb") as f:
        pos = f.seek(0, os.SEEK_END)


        rest: list[bytes] = []
        while pos > 0:
            step = min(BLOCK, pos)
            pos -= step
            f.seek(pos)
            block = f.read(step)
            lines = block.split(b"\n")
            if len(lines) == 1:
                rest.append(block)
                continue
            yield lines[-1] + b"".join(reversed(rest))
            yield from reversed(lines[1:-1])
            rest = [lines[0]]
        yield b"".join(reversed(rest))
