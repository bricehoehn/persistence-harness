"""A run taken back to one of its checkpoints, in its own folder.

The run itself goes back. No second run is made from the checkpoint: the archive names its pictures
by this folder, and the run's name, messages, backups and planned messages belong to it.

Everything is made ready and checked first: the checkpoint's files in a folder beside the other
checkpoints, and for a run with a machine a copy of its disk as it was then. Until that is done the
run is as it was, and a break leaves only files that the next one clears away. Then the mark LOADING
is written into the run's folder. From that moment on the run is the older one: while the mark is
there the run cannot be started (startguard), and the steps after it, each of which can be done
again, are finished at once or when the run is next opened. The mark goes last.

What belongs to this PC and not to the run's story stays as it is now: the counts of its stops, the
records of its programs, its logs, the owner's own log and an alert in force. What was worked out
from the later state (the search vectors, the engine's saved state) goes, and is made anew."""

import json
import os
import re
import shutil
import sqlite3
import stat
import time
from collections.abc import Callable
from contextlib import closing, nullcontext
from pathlib import Path

from .control import held_retry
from .disk_image import flushed
from .life_folder import LIFE_FILE

LOADING = "data/checkpoint-loading.json"


WENT_BACK = "data/went-back.json"
STAGE = ".capture-load-"
_ALERT = "data/ALERT.txt"
_STAYS = (LOADING, "data/control/", "data/backups/", "data/checkpoints/", "data/mailbox/uploads/")
_WORKED_OUT = re.compile(
    r"data/(?:vectors/|model-state/|indexing\.json|recall-shadow(?:-[1-9][0-9]?)?\.f16)"
)
_MARK_BYTES = 32 * 2**20


class LoadUnfinished(Exception):
    """The run is past the turning point and has to be finished before it can start."""


def pending(life: Path) -> bool:
    return os.path.lexists(life / LOADING)


def read_mark(life: Path) -> dict:
    with (life / LOADING).open("rb") as file:
        raw = file.read(_MARK_BYTES + 1)
    mark = json.loads(raw)
    if len(raw) > _MARK_BYTES or mark["format"] != 1:
        raise ValueError
    return mark


def write_mark(life: Path, mark: dict) -> None:
    """The turning point: one rename, and everything it speaks of is on the drive already."""
    new = life / (LOADING + ".new")
    with new.open("w", encoding="utf-8") as file:
        json.dump(mark, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(new, life / LOADING)


def settle(stage: Path) -> None:
    """Everything in the folder is on the drive, not only in Windows' memory."""
    for path in stage.rglob("*"):
        if path.is_file():
            _on_the_drive(path)


def _on_the_drive(path: Path) -> None:
    if read_only := not path.stat().st_mode & stat.S_IWRITE:
        path.chmod(stat.S_IWRITE)
    flushed(path)
    if read_only:
        path.chmod(stat.S_IREAD)


def misfit(life: Path, stage: Path, databases: set[Path]) -> bool:
    """Whether a database of the checkpoint could not be put into the one there is."""

    def page(path: Path) -> int:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            return db.execute("PRAGMA page_size").fetchone()[0]

    both = [n for n in databases if (life / n).is_file() and (stage / n).is_file()]
    return any(page(life / name) != page(stage / name) for name in both)


class Loading:
    """The steps after the mark. `stays`: the names in the run's folder that belong to this PC."""

    def __init__(self, life: Path, backend, stays: Callable[[str], bool], saving=None):
        self._life = life
        self._backend = backend
        self._stays = stays
        self._saving = saving or (lambda _raw: nullcontext())

    def finish(self, take_disk: Callable[[], bool]) -> dict:
        """Everything still to do, however much was done before. The mark's own record."""
        mark = read_mark(self._life)
        stage = Path(mark["stage"])
        try:
            if mark["disk"] and not take_disk():
                raise LoadUnfinished("The computer of this run is on, or is just being started.")
            self._files(stage / "run", mark["files"])
            self._compare(mark["archive"])
            said = {"checkpoint_id": mark["checkpoint_id"], "loaded_ts": time.time()}
            self._backend._write_json(self._life / WENT_BACK, said)
        except LoadUnfinished:
            raise
        except (OSError, ValueError, sqlite3.Error) as error:
            raise LoadUnfinished(
                "A file of the run could not be replaced; another program may have it open "
                f"({type(error).__name__})."
            ) from None
        return mark

    def done(self, mark: dict) -> None:
        (self._life / LOADING).unlink()
        shutil.rmtree(mark["stage"], ignore_errors=True)

    def _kept(self, rel: str) -> bool:
        return rel.startswith(_STAYS) or self._stays(rel)

    def _files(self, stage: Path, files: dict[str, str]) -> None:
        there, apart = self._backend._walk(self._life)
        worked_out = [e["path"] for e in apart if _WORKED_OUT.match(e["path"])]
        for rel in [*there, *worked_out]:
            if rel not in files and not (self._kept(rel) or rel == _ALERT):
                self._remove(rel)
        for rel, digest in files.items():
            target = self._life / rel
            if _WORKED_OUT.match(rel) or self._kept(rel) or rel == _ALERT and target.exists():
                continue
            source = stage / rel
            if target.is_file() and self._backend._sha(target) == digest:
                if Path(rel) not in self._backend.DATABASES:
                    continue
            if self._backend._sha(source) != digest:
                raise ValueError("The files laid ready have changed.")
            self._replace(rel, source, target)

    def _replace(self, rel: str, source: Path, target: Path) -> None:
        if Path(rel) in self._backend.DATABASES and target.is_file():
            return _into(source, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        new = target.with_name(target.name + ".loading")
        new.unlink(missing_ok=True)
        shutil.copy2(source, new)
        _on_the_drive(new)
        if target.is_dir():
            target.rmdir()
        with self._saving(source.read_bytes()) if rel == LIFE_FILE else nullcontext():
            _writable(target)
            held_retry(lambda: os.replace(new, target))

    def _remove(self, rel: str) -> None:
        path = self._life / rel
        if rel.endswith("/"):
            return shutil.rmtree(path)
        for end in ("-wal", "-shm", "-journal") if Path(rel) in self._backend.DATABASES else ():
            held_retry(lambda end=end: path.with_name(path.name + end).unlink(missing_ok=True))
        _writable(path)
        held_retry(lambda: path.unlink(missing_ok=True))

        for folder in path.relative_to(self._life).parents:
            if folder.parts[:1] != ("world",) or len(folder.parts) < 2:
                break
            if any((self._life / folder).iterdir()):
                break
            (self._life / folder).rmdir()

    def _compare(self, archive: dict) -> None:
        with closing(
            sqlite3.connect(f"{(self._life / 'data/life.db').as_uri()}?mode=ro", uri=True)
        ) as db:
            row = db.execute("SELECT COALESCE(MAX(id),0), COUNT(*) FROM items").fetchone()
        if row != (archive["highest_item"], archive["items"]):
            raise ValueError("The archive is not the one of the checkpoint.")


def _writable(path: Path) -> None:
    if path.exists() and not path.stat().st_mode & stat.S_IWRITE:
        path.chmod(stat.S_IWRITE)


def _into(source: Path, target: Path) -> None:
    """All of it in one transaction, into the same file: the page may be reading there, and the list
    of runs knows the archive by its file."""
    with (
        closing(sqlite3.connect(f"{source.as_uri()}?mode=ro&immutable=1", uri=True)) as old,
        closing(sqlite3.connect(target, timeout=10)) as db,
    ):
        old.backup(db)
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def named(files: list[dict]) -> dict[str, str]:
    return {item["path"]: item["sha256"] for item in files}
