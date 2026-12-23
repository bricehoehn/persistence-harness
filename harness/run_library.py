"""Read-only summaries of explicitly approved run folders.

The host supplies public labels and identifies the current run or a frozen archive.
Neither designation establishes process status, launch readiness or recoverability.
Rebuild the registry when routing changes. IDs are local to one registry.
"""

import hashlib
import os
import secrets
import sqlite3
import stat
import time
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from .fixture_targets import direct
from .life_folder import LIFE_FILE
from .startguard import START_MARK

PAGE_LIMIT = 25
_SETUP_ENTRIES = 32
_LABEL_LIMIT = 120
_LOOKS, _LOOK_AGAIN = 20, 0.01
_UNREADABLE = (OSError, RuntimeError, ValueError, sqlite3.Error)


@dataclass(frozen=True)
class RunSource:
    """Trusted registration only. Supply display-safe labels, never raw settings."""

    folder: Path = field(repr=False)
    name: str
    kind: str
    model: str | None = None
    context_tokens: int | None = None

    def __post_init__(self) -> None:
        if (
            not self.folder.is_absolute()
            or self.folder.drive.startswith("\\")
            or not self.folder.name
            or self.kind not in ("current", "archived")
        ):
            raise ValueError("Invalid run registration.")
        for label in (self.name,) if self.model is None else (self.name, self.model):
            if (
                type(label) is not str
                or len(label) > _LABEL_LIMIT
                or not label.strip()
                or not label.isprintable()
                or any(char in label for char in "/\\:")
            ):
                raise ValueError("Invalid public run label.")
        tokens = self.context_tokens
        if tokens is not None and (type(tokens) is not int or not 0 < tokens < 2**31):
            raise ValueError("Invalid context size.")


@dataclass(frozen=True)
class RunSummary:
    """Host designation plus observed evidence. Never includes a filesystem route."""

    run_id: str
    name: str
    kind: str
    evidence: str
    model: str | None = None
    context_tokens: int | None = None


def _identity(path: Path, *, directory: bool = False, optional: bool = False) -> tuple | None:
    if not direct(path, optional=optional):
        return None
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or not info.st_ino:
        raise ValueError("Unverified run entry.")
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)


def check_store(path: Path) -> None:
    """The SQLite file, and those that SQLite puts beside it, are plain files in their own place, or
    not there. The latter come and go with each write, and Windows shows one that is just going as
    something else. So a look that fails is made again: what is wrong stays wrong."""
    for suffix in ("", "-journal", "-wal", "-shm"):
        for left in reversed(range(_LOOKS)):
            try:
                _identity(path.with_name(path.name + suffix), optional=True)
                break
            except (OSError, RuntimeError, ValueError):
                if not left:
                    raise
                time.sleep(_LOOK_AGAIN)


def _route(folder: Path) -> tuple:
    data = folder / "data"
    return (
        _identity(folder, directory=True),
        _identity(folder / LIFE_FILE),
        _identity(data, directory=True),
        _identity(data / "life.db", optional=True),
    )


def _known(folder: Path) -> tuple[tuple, bytes]:
    """The entries by their identity, and the settings file by what it says."""
    route = _route(folder)
    return route, hashlib.sha256((folder / LIFE_FILE).read_bytes()).digest()


def _same(source: RunSource, known: tuple, now: tuple) -> bool:
    """Whether these are the files that were registered. The first start of a current run makes
    its archive, and a settings file saved again with the same words says the same."""
    (folder, _, data, db), (now_folder, _, now_data, now_db) = known[0], now[0]
    made = source.kind == "current" and db is None
    same_places = (folder, data) == (now_folder, now_data)
    return same_places and known[1] == now[1] and (made or db == now_db)


def _archive_evidence(path: Path) -> str:

    if any(
        direct(path.with_name(path.name + s), optional=True) for s in ("-wal", "-shm", "-journal")
    ):
        return "uncertain"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.set_progress_handler(lambda: 1, 50_000)
        tables = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('state','contexts','items')"
        )
        if {row[0] for row in tables} != {"state", "contexts", "items"}:
            return "uncertain"
        row = db.execute("SELECT 1 FROM contexts UNION ALL SELECT 1 FROM items LIMIT 1").fetchone()
        return "archive_history" if row else "uncertain"


def _empty_setup(folder: Path) -> bool:
    """Accept only a small tree of empty directories. Stop at the first file."""
    pending = [folder / "data"]
    world = folder / "world"
    if direct(world, optional=True) and direct(world / "memory", optional=True):
        pending.append(world / "memory")
    remaining = _SETUP_ENTRIES
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                name = entry.name.lower()
                if not remaining or name == START_MARK or name.startswith("life.db-"):
                    return False
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode) or (
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    return False
                remaining -= 1
                pending.append(Path(entry.path))
    return True


def _evidence(source: RunSource, route: tuple) -> str:
    db = source.folder / "data" / "life.db"
    if route[-1] is None:
        if source.kind == "archived":
            return "unavailable"
        return "no_history" if _empty_setup(source.folder) else "uncertain"
    if source.kind == "current":
        return "database_present" if db.stat().st_size else "uncertain"
    return _archive_evidence(db)


class RunLibrary:
    """One fixed selection. Missing and replaced folders stay visible under their old IDs."""

    def __init__(self, sources: Iterable[RunSource]):
        self._entries = {}
        seen = set()
        for source in sources:
            if source.folder in seen:
                raise ValueError("Duplicate run folder.")
            seen.add(source.folder)
            try:
                known = _known(source.folder)
            except _UNREADABLE:
                known = None
            self._entries[secrets.token_hex(16)] = source, known
        self._ids = tuple(self._entries)

    def __len__(self) -> int:
        return len(self._ids)

    def get(self, run_id: str) -> RunSummary:
        if type(run_id) is not str or run_id not in self._entries:
            raise ValueError("Unknown run identifier.")
        source, known = self._entries[run_id]
        evidence = "unavailable"
        if known is not None:
            try:
                now = _known(source.folder)
                if not _same(source, known, now):
                    evidence = "changed"
                else:
                    self._entries[run_id] = source, now
                    evidence = _evidence(source, now[0])
                    if not _same(source, now, _known(source.folder)):
                        evidence = "changed"
            except _UNREADABLE:
                evidence = "unavailable"
        if evidence in ("unavailable", "changed"):
            return RunSummary(run_id, source.name, source.kind, evidence)
        return RunSummary(
            run_id, source.name, source.kind, evidence, source.model, source.context_tokens
        )

    def settings_saved(self, folder: Path, raw: bytes) -> None:
        """The host itself has just written these settings into this run."""
        for key, (source, known) in self._entries.items():
            if source.folder == folder and known is not None:
                now = _known(folder)
                if (
                    _same(source, (known[0], now[1]), now)
                    and now[1] == hashlib.sha256(raw).digest()
                ):
                    self._entries[key] = source, now

    def page(self, *, offset: int = 0, limit: int = PAGE_LIMIT) -> list[RunSummary]:
        if (
            type(offset) is not int
            or offset < 0
            or type(limit) is not int
            or not 1 <= limit <= PAGE_LIMIT
        ):
            raise ValueError("Invalid library page.")
        return [self.get(key) for key in self._ids[offset : offset + limit]]
