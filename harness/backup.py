"""Daily copies of a life, made from the supervisor's side (`harness.supervise`),
so a harness that is stuck or crashing does not stop them. Host side only:
nothing here is ever shown to the model or put in the model's archive.

The model's whole existence is life.db plus the files on the model's machine. Every
`backup_every_hours` (24 by default) a copy of life.db is made into
`backups_path` (`<life>\\data\\backups` unless life.toml names another folder, or the
application gave the run one, backup_places.py),
with SQLite's own online backup, from a connection of its own that waits at most
BUSY_SECONDS for a lock and otherwise gives up and tries again RETRY_SECONDS
later. The copy is a single file (no write-ahead log) checked with
`PRAGMA integrity_check` before it takes its name, `life-YYYY-MM-DD.db` (the UTC
day). A repeat that day adds .1, .2, ... to the date in all three names.
backup-YYYY-MM-DD.json binds the checked database to its memory manifest
or marks a database-only copy. The .pending marker stays until the record
and any required replacement checks are complete. Only then can the new
pair retire earlier copies of that day. A failed attempt takes back its own files; one
cut off with its process leaves them behind with the marker. The owner's bookmarks
(owner_marks.py) are copied with it as `marks-YYYY-MM-DD.db`, never into a /memory folder:
the model is not told of them. /memory is copied
beside it as `memory-YYYY-MM-DD\\`: in a life with the model's machine through the same
file link the harness reads the model's notes with (each file at most MAX_READ_BYTES,
read as text), in a memory-only life from the life's world folder. The newest
KEEP_DAILY copies are kept, and of the older ones the newest of each ISO week,
for KEEP_WEEKLY weeks, and besides those the first copy of each calendar month,
for KEEP_MONTHLY months (the month of the newest copy and the ones before it);
the rest are deleted. Only published databases fill slots. Days and months
are UTC days, as in the names.

`check_backup` (`owner … backup-check`) restores the newest copy into a
temporary folder and checks it as the harness would find it at start.

A failed try, a missed copy of /memory or of the bookmarks and a backup overdue by more than
OVERDUE_SLACK_HOURS each put one line in ALERT.txt (once until a good backup
comes); the state is kept in data\\backup-state.json, which the health lines
and `owner … health` read."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import islice
from pathlib import Path
from typing import Any, Optional

from . import backup_places, internet_switch
from .config import Settings, _apart
from .control import host_log, one_log_line, write_alert
from .life_folder import (
    ENDED_FILE,
    LIFE_FILE,
    NEUTRAL_ENDED_FILE,
    OPENING_FILE,
    end_file,
    end_mark,
)
from .naming import OLD_FOLDER, SAVED
from .owner_marks import FILE as MARKS_FILE
from .owner_marks import MarksUnavailable, OwnerMarks
from .text import fmt_ts, utc_day
from .world.files import (
    MAX_READ_BYTES,
    Files,
    FilesError,
    FilesUnavailable,
    FilesUnreadable,
    FolderFiles,
)

STATE_FILE = "backup-state.json"
FIRST_CHECK_SECONDS = 600
CHECK_SECONDS = 300
RETRY_SECONDS = 1800
BUSY_SECONDS = 2.0
OVERDUE_SLACK_HOURS = 6.0
KEEP_DAILY = 7
KEEP_WEEKLY = 4
KEEP_MONTHLY = 12
MEMORY = "/memory"


MEMORY_FOLDERS = (MEMORY, OLD_FOLDER, SAVED.folder)
MANIFEST = "MEMORY.json"
_COPY = re.compile(
    r"(?:life|memory|backup|marks)-(\d{4}-\d{2}-\d{2})(?:\.([1-9]\d*))?(?:\.db|\.json|\.pending)?"
)
_PUBLISH = threading.Lock()
_NOT_IN_A_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)),
            *(f"LPT{n}" for n in range(1, 10))}
LIFE_MARK = backup_places.MARK
SETTINGS_FOLDER = "settings"
ABOUT_FILE = "run.json"

END_FILES = (ENDED_FILE, NEUTRAL_ENDED_FILE)
STALE_SECONDS = 86400
MAX_MEMORY_FILES = 2000
CHECK_ROOM = 256 * 2**20
SEEN_FILES = MAX_MEMORY_FILES + 50
MARKS_FOLDER = "mailbox"
CHECK_PIECE = 4 * 2**20


class BackupFailed(Exception):
    """A copy could not be made or did not check out; the message says why."""




def copy_database(source: Path, dest: Path) -> int:
    """An online copy of the database at `source` into `dest`, checked; its size.
    The source is opened read only, on a connection of its own. The copy is made in
    one step, so that it is one consistent moment of the life: in WAL mode a reader
    holds nothing the harness waits for (the harness's own checkpoint gives up on a
    reader after a moment), and a copy made in pieces would start again each time
    the harness wrote in between."""
    tmp = dest.with_name(dest.name + ".tmp")
    began = time.monotonic()

    def waited(status: int, _remaining: int, _total: int) -> None:


        if status in (5, 6) and time.monotonic() - began > BUSY_SECONDS:
            raise _Busy()
    try:
        tmp.unlink(missing_ok=True)
        src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True,
                              timeout=BUSY_SECONDS)
        try:
            out = sqlite3.connect(tmp)
            try:
                src.backup(out, progress=waited)
                out.execute("PRAGMA journal_mode=DELETE")
                checked = integrity(out)
            finally:
                out.close()
        finally:
            src.close()
        if checked != ["ok"]:
            raise BackupFailed(f"the copy of life.db did not pass the integrity check: "
                               f"{'; '.join(checked[:3])}")
        os.replace(tmp, dest)
        return dest.stat().st_size
    except _Busy:
        tmp.unlink(missing_ok=True)
        raise BackupFailed(f"life.db stayed locked for more than {BUSY_SECONDS:g} seconds") from None
    except (sqlite3.Error, OSError) as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise BackupFailed(f"life.db could not be copied: {e}") from None
    except BackupFailed:
        tmp.unlink(missing_ok=True)
        raise


class _Busy(Exception):
    """life.db stayed locked past BUSY_SECONDS (copy_database)."""


def integrity(db: sqlite3.Connection) -> list[str]:
    """SQLite's own check of a database: ["ok"], or what is wrong."""
    return [row[0] for row in db.execute("PRAGMA integrity_check")]


def copy_memory(files: Files, dest: Path) -> dict:
    """The files directly in /memory and /memory/journal, through `files`, into
    a new private folder `dest` for publication. A file larger than
    MAX_READ_BYTES keeps only its start, and the manifest says so. Raises
    FilesUnavailable when the model's machine does not answer."""
    dest.mkdir()
    listed = []
    for folder in MEMORY_FOLDERS:
        listed += [(folder, info) for info in files.listing(folder)]
    copied, skipped = [], []
    if len(listed) > MAX_MEMORY_FILES:
        skipped.append(
            {
                "path": f"{len(listed) - MAX_MEMORY_FILES:,} more files",
                "why": f"at most {MAX_MEMORY_FILES:,} files are copied",
            }
        )
        listed = listed[:MAX_MEMORY_FILES]
    reserved = {MANIFEST.lower(), *(folder.split("/")[-1].lower() for folder in MEMORY_FOLDERS[1:])}
    used: dict[str, set[str]] = {MEMORY: reserved}
    for folder, info in listed:
        path = f"{folder}/{info.name}"
        try:
            head = files.head(path, MAX_READ_BYTES)
            if head is None:
                raise FilesUnreadable("not available after listing")
            name = _saved_name(info.name, used.setdefault(folder, set()))
            local = dest / folder[len(MEMORY) :].lstrip("/") / name
            local.parent.mkdir(parents=True, exist_ok=True)
            data = head.text.encode("utf-8")
            with local.open("xb") as stream:
                stream.write(data)
        except FilesUnreadable as e:
            skipped.append({"path": path, "why": str(e)})
            continue
        except (FilesError, OSError, ValueError) as e:
            skipped.append({"path": path, "why": f"{type(e).__name__}: {e}"})
            continue
        digest = hashlib.sha256(data).hexdigest()
        copied.append(
            {
                "path": path,
                "saved_as": local.relative_to(dest).as_posix(),
                "sha256": digest,
                "bytes": head.size,
                "cut": not head.whole or head.size > MAX_READ_BYTES,
                "same": head.digest == digest,
            }
        )
    manifest = json.dumps(
        {
            "files": copied,
            "skipped": skipped,
            "note": f"each file read as UTF-8 text, at most {MAX_READ_BYTES:,} bytes of it; only "
            f"the files directly in {' and '.join(MEMORY_FOLDERS)}; a file saved under "
            f'another name than its own has its own in "path"',
        },
        indent=2,
    )
    with (dest / MANIFEST).open("x", encoding="utf-8") as stream:
        stream.write(manifest)
    return {"files": len(copied), "cut": sum(1 for c in copied if c["cut"]),
            "skipped": skipped}


def _saved_name(name: str, used: set[str]) -> str:
    """The name a file of the model's is saved under in a copy: its own, unless Windows cannot
    hold it as it is (a sign it does not allow, a device name, a dot or space at the end)
    or another file of the same folder already took it (names differing only in case);
    then a numbered one ("2~Notes.md"). Its own name is always in the manifest."""
    safe = _NOT_IN_A_NAME.sub("_", name).rstrip(" .") or "_"
    candidate, n = safe, 1
    while candidate.split(".")[0].upper() in _DEVICES or candidate.lower() in used:
        n += 1
        candidate = f"{n}~{safe}"
    used.add(candidate.lower())
    return candidate


def kept_days(days: list[date]) -> set[date]:
    """The days whose copies are kept: the newest KEEP_DAILY, and of the older ones
    the newest copy of each ISO week, for the newest KEEP_WEEKLY such weeks; and
    besides those the first copy of each calendar month, for the KEEP_MONTHLY
    months up to and including the month of the newest copy (a copy can be all
    three at once: it is kept once)."""
    ordered = sorted(set(days), reverse=True)
    keep = set(ordered[:KEEP_DAILY])
    weeks: list[tuple[int, int]] = []
    for day in ordered[KEEP_DAILY:]:
        week = tuple(day.isocalendar())[:2]
        if week not in weeks and len(weeks) < KEEP_WEEKLY:
            weeks.append(week)
            keep.add(day)
    if ordered:
        newest = ordered[0].year * 12 + ordered[0].month
        firsts: dict[int, date] = {}
        for day in reversed(ordered):
            month = day.year * 12 + day.month
            if newest - month < KEEP_MONTHLY:
                firsts.setdefault(month, day)
        keep |= set(firsts.values())
    return keep


def _key(day: date, generation: int) -> str:
    return str(day) if generation == 0 else f"{day}.{generation}"


def _paths(folder: Path, key: str) -> tuple[Path, Path, Path]:
    return folder / f"life-{key}.db", folder / f"memory-{key}", folder / f"backup-{key}.json"


def _memory_of(db: Path) -> Path:
    return _paths(db.parent, db.stem.removeprefix("life-"))[1]


def _marks(folder: Path, key: str) -> Path:
    return folder / f"marks-{key}.db"


def _copies(folder: Path, most: int | None = None) -> dict[tuple[date, int], list[Path]]:
    """Group exact backup names. Include incomplete attempts so their names are never reused.
    `most`: how many entries of the folder are looked at."""
    found: dict[tuple[date, int], list[Path]] = {}
    for p in islice(folder.iterdir(), most):
        match = _COPY.fullmatch(p.name)
        if match:
            try:
                day, number = date.fromisoformat(match[1]), int(match[2] or 0)
            except ValueError:
                continue
            db, memory, receipt = _paths(folder, _key(day, number))
            marks = _marks(folder, _key(day, number))
            if p in (db, memory, receipt, receipt.with_suffix(".pending"), marks):
                found.setdefault((day, number), []).append(p)
    return found


def _retention_days(folder: Path, found: dict[tuple[date, int], list[Path]]) -> set[date]:
    """Only a published database can fill a slot. Old unsuffixed copies had no receipt."""
    finished = set()
    for (day, number), paths in found.items():
        db, _, receipt = _paths(folder, _key(day, number))
        if receipt.with_suffix(".pending") in paths or (number and receipt not in paths):
            continue
        if db in paths and db.is_file() and not db.is_symlink():
            finished.add(day)

    return kept_days(list(finished)) | (kept_days([day for day, _ in found]) - finished)


def prune(
    folder: Path, replaced: tuple[date, int] | None = None, *, keep_marks: bool = False
) -> list[str]:
    """Apply daily retention. Only a new complete pair can replace earlier copies that day.
    `keep_marks`: it lacks the owner's bookmarks, so it replaces none that has them."""
    found = _copies(folder)
    keep = _retention_days(folder, found)
    removed = []
    for key, paths in found.items():
        spared = keep_marks and _marks(folder, _key(*key)) in paths
        retired = replaced and key[0] == replaced[0] and key < replaced and not spared
        if key[0] not in keep or retired:

            for p in sorted(paths, key=lambda path: path.suffix == ".pending"):
                shutil.rmtree(p) if p.is_dir() else p.unlink()
                removed.append(p.name)
    for p in folder.iterdir():
        if re.fullmatch(r"(?:life-\d{4}-\d{2}-\d{2}\.db|memory-\d{4}-\d{2}-\d{2})\.tmp", p.name):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            removed.append(p.name)
    return sorted(removed)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class _Moves:
    """What one attempt puts into the backup folder, so that it can take back exactly that."""

    def __init__(self, marker: Path):
        marker.touch(exist_ok=False)
        self.marker = marker
        self._made: list[tuple[Path, os.stat_result]] = []

    def move(self, source: Path, dest: Path) -> None:
        self._made.append((dest, source.lstat()))
        source.rename(dest)

    def withdraw(self) -> None:
        """Remove the files of a failed attempt. The marker stays while any is still there."""
        gone = True
        for path, made in self._made:
            try:
                if not os.path.samestat(path.lstat(), made):
                    gone = False
                elif path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                gone = False
        if gone:
            with suppress(OSError):
                self.marker.unlink()


def _publish(s: Settings, folder: Path, stage: Path, made: dict) -> dict:
    """Private staging isolates parallel attempts. Never modify a published file in place."""
    day = date.fromisoformat(utc_day(made["ts"]))
    db, memory = stage / "life.db", stage / "memory"
    manifest = _digest(memory / MANIFEST) if "memory" in made else None
    record = {"database": _digest(db), "memory": manifest}
    complete = "memory" in made and not (made["memory"]["skipped"] or made["memory"]["cut"])
    with _PUBLISH:
        number = max((n for d, n in _copies(folder) if d == day), default=-1) + 1
        key = _key(day, number)
        dest, saved, receipt = _paths(folder, key)

        moves = _Moves(receipt.with_suffix(".pending"))
        try:
            record["marks"] = _add_marks(s, stage, _marks(folder, key), made, moves)
            record["marks_failed"] = "marks_failed" in made
            staged_record = stage / "record"
            with staged_record.open("x", encoding="utf-8") as stream:
                json.dump({"key": key, **record}, stream)
            if manifest is not None:
                moves.move(memory, saved)
            moves.move(db, dest)
            moves.move(staged_record, receipt)
            made["file"] = str(dest)
            if complete and number:

                for _, good, detail in _verify_copy(s, dest, stage, []):
                    if not good:
                        raise BackupFailed(f"replacement could not be verified: {detail}")
            moves.marker.unlink()
        except BaseException:
            moves.withdraw()
            raise
        try:
            made["removed"] = prune(
                folder, (day, number) if complete else None, keep_marks=record["marks_failed"]
            )
        except OSError as e:
            made["removed"] = [f"(old copies could not all be deleted: {e})"]
    return made


def _add_marks(s: Settings, stage: Path, dest: Path, made: dict, moves: _Moves) -> str | None:
    """The owner's bookmarks beside the copy, and their hash. Whatever is wrong with them, the
    run's own backup goes on without them and says so."""
    staged = stage / "marks.db"
    try:
        made["marks"] = OwnerMarks(s.mail_in_dir.parent).copy(staged)
        if not made["marks"]:
            return None
        digest = _digest(staged)
        moves.move(staged, dest)
        return digest
    except Exception as e:
        made.pop("marks", None)
        why = str(e) if isinstance(e, MarksUnavailable) else type(e).__name__
        made["marks_failed"] = why
        return None


def make_backup(s: Settings, now: float, files: Optional[Files]) -> dict:
    """Copy life.db (and /memory, through `files`, when given) into the backup
    folder; return what was made. Raises BackupFailed when life.db could not be
    copied; a /memory that could not be copied is said in `memory_failed`, and the owner's
    bookmarks that could not in `marks_failed`."""
    folder = s.backups_path
    try:
        placed, why = given(s)
        if why:
            raise ValueError(why)
        folder = placed.folder if placed else folder
        _apart(folder, s.world_dir)
        if placed:
            backup_places.ready(folder)
        else:
            folder.mkdir(parents=True, exist_ok=True)
        _own_folder(s, folder)
        if placed:
            _clear_stale(folder)
            keep_settings(s, placed)
    except (OSError, ValueError) as e:
        raise BackupFailed(f"the backup folder {folder} cannot be used: {e}") from None
    if not s.db_path.is_file():
        raise BackupFailed(f"there is no {s.db_path} to copy")
    try:
        free, needed = shutil.disk_usage(folder).free, 2 * s.db_path.stat().st_size
    except OSError as e:
        raise BackupFailed(f"the backup folder {folder} cannot be used: {e}") from None
    if free < needed:
        raise BackupFailed(f"only {free:,} bytes are free where the copies go, and a copy "
                           f"needs about {needed:,}")
    try:

        with tempfile.TemporaryDirectory(
            dir=folder, prefix=".saving-", ignore_cleanup_errors=True
        ) as tmp:
            stage = Path(tmp)
            made: dict[str, Any] = {"ts": now, "bytes": copy_database(s.db_path, stage / "life.db")}
            if files is not None:
                try:
                    made["memory"] = copy_memory(files, stage / "memory")
                except (FilesUnavailable, OSError) as e:
                    made["memory_failed"] = str(e)
            made = _publish(s, folder, stage, made)
            made["same_drive"] = bool(placed and backup_places.same_drive(folder, s.data_dir))
        if stage.exists():
            made["removed"].append(f"(not all of the working folder {stage.name}: it is in use)")
        return made
    except OSError as e:
        raise BackupFailed(f"the backup could not be published: {e}") from e


def given(s: Settings) -> tuple[backup_places.Placed | None, str]:
    """The folder the application gave this run (backup_places.py), where it gave one, and why no
    copy can go into it now, or nothing. ValueError when that is not known."""
    placed = backup_places.of(s.data_dir) if s.backup_dir is None else None
    used = placed is not None and _went_to(read_state(s), placed)
    return placed, backup_places.missing(placed, used) if placed else ""


def _went_to(state: dict, placed: backup_places.Placed) -> bool:
    """Whether the last good copy lies there."""
    last = (state.get("last_good") or {}).get("file")
    return bool(last) and Path(last).parent == placed.folder


def keep_settings(s: Settings, placed: backup_places.Placed) -> None:
    """What the run is started with, and the mark that the model itself ended it, beside its copies:
    with these a copy can become a run again (backup_return.py) when the run's folder is lost."""
    run, folder = s.data_dir.parent, placed.folder / SETTINGS_FOLDER
    files = {LIFE_FILE: (run / LIFE_FILE).read_bytes()}
    for path in (run / OPENING_FILE, *(s.data_dir / name for name in END_FILES)):
        if path.is_file():
            files[path.name] = path.read_bytes()
    if s.world == "vm" and (internet := internet_switch.kept(run)):
        files[internet_switch.RECORD] = internet
    about = {
        "name": placed.name,
        "sha256": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    files[ABOUT_FILE] = json.dumps(about, indent=1).encode()
    folder.mkdir(exist_ok=True)
    for name, data in files.items():
        path = folder / name
        if path.is_file() and path.read_bytes() == data:
            continue
        new = path.with_name(name + ".new")
        new.write_bytes(data)
        os.replace(new, path)


def _clear_stale(folder: Path) -> None:
    """Working folders of attempts cut off in the middle, by a drive taken away for instance."""
    for left in folder.glob(".saving-*"):
        with suppress(OSError):
            old = time.time() - left.lstat().st_mtime > STALE_SECONDS
            if old and not (left.is_symlink() or left.is_junction()):
                shutil.rmtree(left, ignore_errors=True)


def _own_folder(s: Settings, folder: Path, *, claim: bool = True) -> bool:
    """Only claim an unused folder. Always read back the winner, even after our own write."""
    mark = folder / LIFE_MARK
    mine = str(s.data_dir.resolve())
    if mark.is_symlink():
        raise ValueError("redirected backup ownership mark")
    if claim and not mark.exists():
        if _copies(folder):
            raise ValueError("unmarked folder already contains backups")
        try:
            with mark.open("x", encoding="utf-8") as stream:
                stream.write(mine + "\n")
        except FileExistsError:
            pass
    try:
        said = mark.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        if claim:
            raise
        return False
    if os.path.normcase(said) != os.path.normcase(mine):
        raise ValueError(f"it holds the copies of another life ({said}, says its {LIFE_MARK})")
    return True


def memory_files(s: Settings) -> Files:
    """The model's /memory as the harness reaches it: the model's machine's file link (built as
    `harness.run` builds it), or the life's world folder."""
    if s.world == "vm":
        from .world_tools import vm_world
        return vm_world(s).files
    return FolderFiles(s.world_dir)






Check = tuple[str, bool | None, str]
PUT_BACK = "put back into a temporary folder"
Late = Callable[[], bool] | None
_NO_VERDICT = {
    sqlite3.SQLITE_INTERRUPT,
    sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_BUSY,
    sqlite3.SQLITE_LOCKED,
    sqlite3.SQLITE_NOMEM,
    sqlite3.SQLITE_CANTOPEN,
}


class _TooLong(OSError):
    """The time a check may take is over."""


@dataclass(frozen=True)
class Checked:
    outcome: str
    report: str
    problems: tuple[str, ...] = ()
    copy: Path | None = None
    seen: str | None = field(default=None, compare=False)


def _failed(e: Exception) -> bool | None:
    """Whether `e` tells of the copy (False) or only of this PC now (None)."""
    if isinstance(e, sqlite3.Error):
        return None if getattr(e, "sqlite_errorcode", 0) & 0xFF in _NO_VERDICT else False
    return None if isinstance(e, OSError) and not isinstance(e, FileNotFoundError) else False


def _bounded(db: sqlite3.Connection, late: Late) -> sqlite3.Connection:
    if late:
        db.set_progress_handler(late, 100_000)
    return db


def _copy_file(source: Path, dest: Path, late: Late) -> None:
    with source.open("rb") as src, dest.open("xb") as out:
        while piece := src.read(CHECK_PIECE):
            if late and late():
                raise _TooLong("the check took too long")
            out.write(piece)


def kept_copies(folder: Path, most: int) -> tuple[list[tuple[str, Path]], bool]:
    """Each published database there is, by its name, newest first, and whether the folder held
    more than the `most` entries looked at."""
    found = _copies(folder, most)
    shown = []
    for day, number in sorted(found, reverse=True):
        key = _key(day, number)
        db, _, record = _paths(folder, key)
        if db in found[day, number] and record.with_suffix(".pending") not in found[day, number]:
            shown.append((key, db))
    return shown, next(islice(folder.iterdir(), most, None), None) is not None


def copy_made(db: Path) -> float:
    """When this copy was made: the time of its record, as long as that fits its name."""
    day = db.stem.removeprefix("life-")[:10]
    with suppress(OSError):
        ts = _paths(db.parent, db.stem.removeprefix("life-"))[2].stat().st_mtime
        if utc_day(ts) == day:
            return ts
    return datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp()


def newest_copy(folder: Path) -> tuple[date, Path] | None:
    """Include a recorded copy whose database is missing so it fails the check."""
    try:
        found = _copies(folder)
    except FileNotFoundError:
        return None
    for day, number in sorted(found, reverse=True):
        db, _, record = _paths(folder, _key(day, number))
        if db in found[day, number] or record in found[day, number]:
            return day, db
    return None


def _pair(db: Path, memory: Path, restored: Path) -> Check:
    """The exact database restored and the memory manifest belong to this publication."""
    name = "backup generation"
    key = db.stem.removeprefix("life-")
    receipt = db.with_name(f"backup-{key}.json")
    try:
        if not receipt.exists():
            return name, None, "unverified pairing (older or interrupted copy, no record)"
        record = json.loads(receipt.read_bytes())
        if record["key"] != key or record["database"] != _digest(restored):
            return name, False, "database does not match the record"
        if record["memory"] is None:
            return name, False, "database only, no memory was saved with it"
        if _redirected(memory) or record["memory"] != _digest(memory / MANIFEST):
            return name, False, "memory does not match the record"
        return name, True, "database and memory match the record"
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as e:
        return name, _failed(e), f"unverified pairing ({e})"


def _published_files(db: Path) -> dict[Path, tuple] | None:
    """Identify a published generation without rereading all its bytes."""
    _, memory, receipt = _paths(db.parent, db.stem.removeprefix("life-"))
    pending = receipt.with_suffix(".pending")
    if pending.exists() or pending.is_symlink():
        raise ValueError("pending, interrupted or rejected copy")
    marks = _marks(db.parent, db.stem.removeprefix("life-"))
    if any(p.is_symlink() for p in (db, receipt, marks)) or _redirected(memory):
        raise ValueError("redirected backup files")
    if not receipt.is_file() or not memory.is_dir():
        return None
    found = {}
    try:
        for path in (db, receipt, memory, memory / MANIFEST, *_memory_contents(memory).values()):
            found[path] = _stamp(path)
        if marks.exists():
            found[marks] = _stamp(marks)
    except FileNotFoundError:
        return None
    return found


def _stamp(path: Path, *, follow: bool = True) -> tuple:
    stat = path.stat(follow_symlinks=follow)
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def files_seen(db: Path) -> str | None:
    """Tells every file of one copy as it lies there now, by size and time without reading any;
    None when that cannot be told. A copy checked before is the same only while this is."""
    key = db.stem.removeprefix("life-")
    _, memory, receipt = _paths(db.parent, key)
    found: list[tuple] = []
    try:
        for path in (db, receipt, _marks(db.parent, key), memory):
            try:
                found.append((path.name, path.is_junction(), *_stamp(path, follow=False)))
            except FileNotFoundError:
                found.append((path.name,))
        folders = [memory] if memory.is_dir() and not _redirected(memory) else []
        while folders:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    place = path.relative_to(memory).as_posix()
                    found.append((place, *_stamp(path, follow=False)))
                    if len(found) > SEEN_FILES:
                        return None
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                        folders.append(path)
    except OSError:
        return None
    return hashlib.sha256(repr(sorted(found)).encode("utf-8", "surrogatepass")).hexdigest()


def _still_published(s: Settings, db: Path, before: dict[Path, tuple] | None) -> Check:
    name = "publication"
    try:
        if not _own_folder(s, db.parent, claim=False):
            return name, None, "unmarked folder, ownership unverified"
        if not before or before != _published_files(db):
            return name, None, "the selected files changed or are incomplete"
        newest = newest_copy(db.parent)
        if not newest or newest[1] != db:
            return name, None, "the newest backup changed during the check"
    except (OSError, ValueError) as e:
        return name, None, str(e)
    return name, True, "the checked files are still the newest published copy"


def check_backup(s: Settings, temp_root: Optional[Path] = None) -> tuple[bool, str]:
    """`examine`, for the owner's command: (all good, the report in plain lines)."""
    checked = examine(s, temp_root)
    return checked.outcome == "passed", checked.report


def examine(s: Settings, temp_root: Path | None = None, late: Late = None) -> Checked:
    """Put the newest copy (life.db and its memory folder) back into a temporary
    folder, and check it as the harness would find it at its start, before its
    first step, without a model server or the model's machine: SQLite's integrity check,
    the harness's tables, the keyword index, the search vectors (rebuilt from
    life.db at start), the archive's records, and /memory as the harness reads it.
    Nothing is written into the life's folder or the backup folder (the copy is
    opened read only; the keyword index's check, an SQLite command that needs a
    connection that may write, runs on the temporary copy and is rolled back).
    The temporary folder is removed whatever happens, so this is safe while the
    life runs. `late` ends it early: the copy then counts as not checked."""
    folder = s.backups_path
    try:
        marked = _own_folder(s, folder, claim=False)
        newest = newest_copy(folder)
    except (OSError, ValueError) as e:
        return Checked("unchecked", f"The backup folder cannot be verified: {e}")
    if newest is None:
        return Checked(
            "unchecked",
            f"No backup found in {folder} (no life-<date>.db there), so nothing "
            f"was checked.\nThey are made by harness.supervise every "
            f"{s.backup_every_hours:g} hours; `health` says when the last one was.",
        )
    day, db_file = newest
    seen = files_seen(db_file)
    memory = _memory_of(db_file)
    try:
        before = _published_files(db_file)
    except (OSError, ValueError) as e:
        report = f"Backup {db_file} cannot be verified: {e}"
        return Checked("unchecked", report, ("publication",), db_file, seen)
    try:
        stat = db_file.stat()
        made = f"made {fmt_ts(stat.st_mtime, s.shown_timezone)}, {stat.st_size / 2**20:,.1f} MiB"
    except OSError as e:
        made = f"it cannot be read: {e}"
    notes: list[str] = []
    try:
        temp = _check_folder(db_file, temp_root)
    except OSError as e:
        report = f"No temporary folder could be made to check {db_file} in: {e}"
        return Checked("unchecked", report, ("temporary folder",), db_file, seen)
    try:
        checks = _verify_copy(s, db_file, temp, notes, late)

        if marks := _check_marks(db_file, temp / "data" / MARKS_FOLDER, notes):
            checks.append(marks)
        if not marked:
            checks.append(("backup folder", None, "unmarked folder, ownership unverified"))
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    lines = [
        f"Backup checked: {db_file} (the copy of {day.isoformat()}; {made})",
        f"with {memory}" if memory.is_dir() else f"(no {memory.name} beside it)",
    ]
    if all(good for _, good, _ in checks):
        checks.append(_still_published(s, db_file, before))
    failed = [c for c in checks if not c[1]]
    lines += [
        f"  {'ok    ' if good else 'FAILED'}  {name}: {detail}" for name, good, detail in checks
    ]
    lines += [f"Note: {n}" for n in notes]
    if failed:
        lines.append(
            f"{len(failed)} of {len(checks)} checks FAILED: do not count on this copy. "
            f"The older copies are in {folder}."
        )
    else:
        lines.append("All checks passed: this copy can be put back (HOW-TO-RUN.md, section 11).")
    lines.append(
        "The temporary copy was removed."
        if not temp.exists()
        else f"The temporary copy could not all be removed: {temp} (delete it by hand)."
    )
    outcome = (
        "failed" if any(c[1] is False for c in failed) else "unchecked" if failed else "passed"
    )
    return Checked(outcome, "\n".join(lines), tuple(c[0] for c in failed), db_file, seen)


def _check_folder(db_file: Path, temp_root: Path | None) -> Path:
    where = Path(temp_root or tempfile.gettempdir())
    try:
        needed = db_file.stat().st_size + CHECK_ROOM
    except OSError:
        needed = 0
    if shutil.disk_usage(where).free < needed:
        raise OSError(f"it needs {needed:,} free bytes")
    return Path(tempfile.mkdtemp(prefix="backup-check-", dir=where))


def _verify_copy(
    s: Settings, db_file: Path, temp: Path, notes: list[str], late: Late = None
) -> list[Check]:
    checks = _restore_and_check(s, db_file, temp, notes, late)
    if checks[0][0] == PUT_BACK:
        return checks
    checks.append(_pair(db_file, _memory_of(db_file), temp / "data" / "life.db"))
    return checks


def _check_marks(db: Path, folder: Path, notes: list[str]) -> Check | None:
    """The owner's bookmarks put back as the owner's window reads them."""
    name = "the owner's bookmarks"
    key = db.stem.removeprefix("life-")
    try:
        record = json.loads(db.with_name(f"backup-{key}.json").read_bytes())
        expected = record.get("marks")
    except (OSError, ValueError, AttributeError, RecursionError):
        return None
    if expected is None:
        if record.get("marks_failed"):
            notes.append("the owner's bookmarks could not be copied with this backup.")
        elif "marks" not in record:
            notes.append("this copy was made before the owner's bookmarks were kept with it.")
        return None
    try:
        folder.mkdir()
        dest = folder.resolve() / MARKS_FILE
        shutil.copyfile(_marks(db.parent, key), dest)
        if _digest(dest) != expected:
            return name, False, "they do not match the record"
        return name, True, f"{OwnerMarks(dest.parent).count():,} put back and read"
    except (OSError, MarksUnavailable) as e:
        return name, _failed(e), f"could not be put back and read: {e}"


def _restore_and_check(
    s: Settings, db_file: Path, temp: Path, notes: list[str], late: Late
) -> list[Check]:
    memory = _memory_of(db_file)
    data, world = temp / "data", temp / "world"
    data.mkdir()
    world.mkdir()
    db_path = data / "life.db"
    try:
        _copy_file(db_file, db_path, late)
    except OSError as e:
        why = f"life.db could not be copied: {e}"
        return [
            (PUT_BACK, _failed(e), why),
            _check_memory(s, memory, world, late),
        ]
    checks: list[Check] = []
    try:
        db = _bounded(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True), late)
    except sqlite3.Error as e:
        return [("life.db opens", _failed(e), str(e)), _check_memory(s, memory, world, late)]
    try:
        db.row_factory = sqlite3.Row
        try:
            have = _tables(db)
            checks.append(("life.db opens", True, f"{len(have)} tables"))
        except sqlite3.Error as e:
            return [("life.db opens", _failed(e), str(e)), _check_memory(s, memory, world, late)]
        for name, check in (
            ("SQLite's integrity check", lambda: _check_integrity(db)),
            ("the harness's tables", lambda: _check_tables(have)),
            ("the keyword search", lambda: _check_keyword_index(db_path, late)),
            ("the search vectors", lambda: _check_vectors(s, db)),
            ("the archive's records", lambda: _check_records(s, db, have, notes)),
            ("the archive cannot be changed", lambda: _check_append_only(db)),
        ):
            try:
                good, detail = check()
            except (sqlite3.Error, ValueError, KeyError, TypeError) as e:
                good, detail = _failed(e), f"{type(e).__name__}: {e}"
            checks.append((name, good, detail))
    finally:
        db.close()
    checks.append(_check_memory(s, memory, world, late))
    return checks


def _tables(db: sqlite3.Connection) -> dict[str, list[str]]:
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                      "AND name NOT LIKE 'sqlite_%'")]
    return {n: [r[1] for r in db.execute(f'PRAGMA table_info("{n}")')] for n in names}


def _check_integrity(db: sqlite3.Connection) -> tuple[bool, str]:
    found = integrity(db)
    return (True, "ok") if found == ["ok"] else (False, "; ".join(found[:3]))


def _check_tables(have: dict[str, list[str]]) -> tuple[bool, str]:
    """Every table the harness makes, with its columns: a table that is not there
    yet is made at its start, and so are the columns added since the first lives
    (store.ADDED_COLUMNS); any other column missing would stop it."""
    from .store import ADDED_COLUMNS, SCHEMA
    fresh = sqlite3.connect(":memory:")
    try:
        fresh.executescript(SCHEMA)
        want = _tables(fresh)
    finally:
        fresh.close()
    added = {(t, c) for t, c, _ in ADDED_COLUMNS}
    lacking, at_start = [], []
    for table, columns in want.items():
        if table not in have:
            at_start.append(table)
            continue
        for column in columns:
            if column not in have[table]:
                (at_start if (table, column) in added else lacking).append(f"{table}.{column}")
    if lacking:
        return False, f"missing, and not made by the harness at start: {', '.join(lacking)}"
    return True, (f"all {len(want)} there" if not at_start else
                  f"as the harness needs them ({', '.join(at_start)} would be added at its "
                  f"next start, as for any older life)")


def _check_keyword_index(db_path: Path, late: Late = None) -> tuple[bool | None, str]:
    """FTS5's own check that the keyword index is whole, and that it holds exactly
    the archive's searchable items. (FTS5's comparison with the archive's texts,
    rank 1, cannot be used: it expects every item in the index, and the items that
    are not searchable never are.)"""
    db = _bounded(sqlite3.connect(db_path, isolation_level=None), late)
    try:
        db.execute("BEGIN")
        try:
            db.execute("INSERT INTO items_fts(items_fts, rank) VALUES('integrity-check', 0)")
            lacking = db.execute("SELECT COUNT(*) FROM items WHERE searchable=1 AND id NOT IN "
                                 "(SELECT id FROM items_fts_docsize)").fetchone()[0]
            extra = db.execute("SELECT COUNT(*) FROM items_fts_docsize WHERE id NOT IN "
                               "(SELECT id FROM items WHERE searchable=1)").fetchone()[0]
            indexed = db.execute("SELECT COUNT(*) FROM items_fts_docsize").fetchone()[0]
        finally:
            db.execute("ROLLBACK")
    except sqlite3.Error as e:
        return _failed(e), f"the keyword index is damaged ({e})"
    finally:
        db.close()
    if lacking or extra:
        return False, (f"the keyword index does not match the archive: "
                       + "; ".join(([f"{lacking:,} searchable items are not in it"] if lacking
                                    else [])
                                   + ([f"{extra:,} entries are of no searchable item"] if extra
                                      else [])))
    return True, f"the keyword index is whole and holds all {indexed:,} searchable items"


def _check_vectors(s: Settings, db: sqlite3.Connection) -> tuple[bool, str]:
    """The vectors of the life's embedding model, from which the harness rebuilds
    its vector file at start (`search.Vectors`): each readable, all of one length,
    each belonging to an item of the archive."""
    model = s.embedding_model
    count, bad, lengths = 0, 0, set()

    typed = any(r[1] == "dtype" for r in db.execute("PRAGMA table_info(chunks)"))
    dtype = "dtype" if typed else "NULL AS dtype"
    for row in db.execute(f"SELECT vec, {dtype} FROM chunks WHERE model=? ORDER BY id", (model,)):
        count += 1
        size = 2 if row["dtype"] == "f16" else 4
        vec = row["vec"]
        if not isinstance(vec, bytes) or not vec or len(vec) % size:
            bad += 1
        else:
            lengths.add(len(vec) // size)
    strays = db.execute("SELECT COUNT(*) FROM chunks WHERE model=? AND item_id NOT IN "
                        "(SELECT id FROM items)", (model,)).fetchone()[0]
    waiting = db.execute("SELECT COUNT(*) FROM items WHERE searchable=1 AND id > COALESCE("
                         "(SELECT MAX(item_id) FROM chunks WHERE model=?), 0)",
                         (model,)).fetchone()[0]
    others = db.execute("SELECT COUNT(*) FROM chunks WHERE model != ?", (model,)).fetchone()[0]
    wrong = ([f"{bad:,} cannot be read"] if bad else []) \
        + ([f"they are of {len(lengths)} different lengths"] if len(lengths) > 1 else []) \
        + ([f"{strays:,} belong to no item of the archive"] if strays else [])
    if wrong:
        return False, f"{count:,} vectors, but " + "; ".join(wrong)
    return True, (f"{count:,} vectors, all readable; the harness rebuilds its vector file from "
                  f"them at start"
                  + (f" (the {waiting:,} newest items are turned into vectors then, with the "
                     f"embedding model)" if waiting else "")
                  + (f"; {others:,} vectors of another embedding model than the life's "
                     f"({model}) are not used" if others else ""))


def _has_system(db: sqlite3.Connection, ctx: int) -> bool:
    row = db.execute("SELECT system_json FROM contexts WHERE no=?", (ctx,)).fetchone()
    if row is None:
        return False
    try:
        blocks = json.loads(row[0])
    except (ValueError, TypeError, RecursionError):
        return False
    return (
        isinstance(blocks, list)
        and bool(blocks)
        and all(
            isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
            for b in blocks
        )
    )


def _check_open(db: sqlite3.Connection, ctx: int, wrong: list[str]) -> int:
    if not _has_system(db, ctx):
        wrong.append(f"context {ctx} is open but its system data is missing or unreadable")
    rows = db.execute("SELECT content FROM messages WHERE context_no=? ORDER BY seq", (ctx,))
    count = 0
    for row in rows:
        count += 1
        try:
            if not isinstance(json.loads(row["content"]), list):
                raise ValueError
        except (ValueError, RecursionError, TypeError):
            wrong.append(f"a message of the open context {ctx} is not readable")
            break
    if not count:
        wrong.append(f"context {ctx} is open but has no messages")
    return count


def _check_records(s: Settings, db: sqlite3.Connection, have: dict[str, list[str]],
                   notes: list[str]) -> tuple[bool, str]:
    """What the harness reads at its start and first step agrees: the stored state
    is readable, the open context has its messages, and the records that point
    into the archive point at items that are there."""
    wrong = []
    state = {}
    for row in db.execute("SELECT key, value FROM state"):
        try:
            state[row["key"]] = json.loads(row["value"])
        except ValueError:
            wrong.append(f"the stored value {row['key']!r} is not readable")
    last, count, newest = db.execute("SELECT COALESCE(MAX(id), 0), COUNT(*), MAX(ts) "
                                     "FROM items").fetchone()
    for table, columns in (("contexts", ("first_item", "last_item")),
                           ("journal", ("first_item", "last_item", "item_id")),
                           ("notes_versions", ("item_id",)), ("recall_log", ("item_id",))):
        for column in columns:
            if column in have.get(table, ()):
                n = db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} > ?",
                               (last,)).fetchone()[0]
                if n:
                    wrong.append(f"{n} rows of {table} point past the archive's last item")
    ctx = state.get("context_no")
    messages = _check_open(db, ctx, wrong) if ctx is not None else 0
    tz = s.shown_timezone
    if state.get("ended_by_him"):
        notes.append(f"in this copy the model itself had ended it at "
                     f"{fmt_ts(state['ended_by_him']['ts'], tz)}; a start from it is refused "
                     f"until `owner … start-again`.")
    elif end_mark(s) is not None:
        notes.append(
            "this copy was made before the model itself ended it (the model's end is recorded "
            f"beside life.db, in {end_file(s).name}); a life.db put back from it is still "
            "refused until `owner … start-again`."
        )
    elif state.get("stopped"):
        notes.append(f"in this copy the life had been stopped by the harness "
                     f"({state['stopped']}); a start from it needs --clear-alert.")
    if wrong:
        return False, "; ".join(wrong[:4])
    return True, (
        f"{count:,} items in the model's archive"
        + (f", the newest from {fmt_ts(newest, tz)}" if newest else "")
        + (
            f"; context {ctx} open, {messages} message" + ("" if messages == 1 else "s")
            if ctx is not None
            else ""
        )
    )


def _check_append_only(db: sqlite3.Connection) -> tuple[bool, str]:
    """The triggers that refuse an edit or a deletion of an archive item are there."""
    have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    missing = sorted({"items_no_update", "items_no_delete"} - have)
    return (not missing, "its items refuse edits and deletions" if not missing
            else f"missing: {', '.join(missing)}")


def _redirected(memory: Path) -> bool:
    return memory.is_symlink() or memory.is_junction() or (memory / MANIFEST).is_symlink()


def _memory_contents(memory: Path) -> dict[str, Path]:
    """Use actual directory entries for every read, never a path supplied by a manifest."""
    found = {}
    subfolders = {folder.split("/")[-1] for folder in MEMORY_FOLDERS[1:]}
    for root, dirs, files in memory.walk(on_error=_raise_read_error):
        if (root != memory and dirs) or not set(dirs) <= subfolders:
            raise ValueError("unexpected memory subfolder")
        for name in dirs:
            if (root / name).is_junction():
                raise ValueError("redirected memory subfolder")
        for name in files:
            path = root / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("unexpected memory file")
            if root != memory or name != MANIFEST:
                found[path.relative_to(memory).as_posix()] = path
    return found


def _raise_read_error(error: OSError) -> None:
    raise error


def _restore_memory(memory: Path, world: Path, listed: list[dict], late: Late) -> int:
    actual = _memory_contents(memory)
    target = world / "memory"
    files = FolderFiles(world)
    if len(actual) != len(listed):
        raise ValueError("the file count does not match the manifest")
    for entry in listed:
        if late and late():
            raise _TooLong("the check took too long")
        saved = entry["saved_as"]
        source = actual.pop(saved)
        dest = target / saved
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        if "sha256" in entry and entry["sha256"] != _digest(dest):
            raise ValueError("a memory file differs from its manifest")
        if files.read(f"{MEMORY}/{saved}") is None:
            raise FilesUnavailable("a restored memory file cannot be read")
    return len(listed)


def _check_memory(s: Settings, memory: Path, world: Path, late: Late) -> Check:
    """Read each mapped file from scratch and disclose any missing coverage."""
    name = f"/memory ({memory.name})"
    if _redirected(memory):
        return name, False, "redirected memory folder or manifest"
    if not memory.is_dir():
        return (name, False, "not there: the model's notes file and journal copies would not come "
                             "back with this copy (an older copy may have them)")
    try:
        manifest = json.loads((memory / MANIFEST).read_bytes())
        listed, skipped = manifest["files"], manifest["skipped"]
        if not isinstance(listed, list) or not isinstance(skipped, list):
            raise ValueError("invalid list in memory manifest")
        paths = {f["path"] for f in listed}
        if len(paths) != len(listed):
            raise ValueError("duplicate memory path")
        cut = sum(1 for f in listed if f.get("cut"))
        read = _restore_memory(memory, world, listed, late)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, FilesUnavailable) as e:
        return name, _failed(e), f"could not be put back and read: {e}"
    detail = f"{read} file{'s' if read != 1 else ''} put back and read as the harness reads them"
    detail += (
        ", the model's notes file among them"
        if s.notes_path in paths
        else ", no notes file among them"
    )
    if cut:
        detail += f"; {cut} of them only in part (larger than {MAX_READ_BYTES:,} bytes)"
    if skipped:
        return name, False, detail + f"; incomplete, files were skipped (see {MANIFEST})"
    return name, True, detail




def read_state(s: Settings) -> dict:
    try:
        return json.loads((s.data_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(s: Settings, state: dict) -> None:
    path = s.data_dir / STATE_FILE
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def overdue(s: Settings, state: dict, now: float) -> bool:
    """No good backup for longer than the interval and OVERDUE_SLACK_HOURS. A life
    with none yet is overdue only once that long has passed since the first try."""
    since = (state.get("last_good") or {}).get("ts") or state.get("first_try")
    return since is not None and not 0 <= now - since <= (s.backup_every_hours
                                                          + OVERDUE_SLACK_HOURS) * 3600


def health_fields(s: Settings, now: float) -> dict:
    """The backup's part of a health line."""
    state = read_state(s)
    good = state.get("last_good") or {}
    return {"backup_last_good_ts": good.get("ts"),
            "backup_failing": bool(state.get("failing")) or None,
            "backup_memory_failing": bool(state.get("memory_failing")) or None,
            "backup_overdue": overdue(s, state, now) or None}


def owner_lines(s: Settings, now: float) -> str:
    """What `owner … health` says of the backups."""
    state = read_state(s)
    good = state.get("last_good")
    tz = s.shown_timezone
    if good:
        memory = good.get("memory")
        out = [f"Last good backup: {fmt_ts(good['ts'], tz)}, {good['file']} "
               f"({good['bytes'] / 2**20:,.1f} MiB)"
               + (f", with {memory['files']} files of /memory" if memory else "")]
    else:
        out = [f"No good backup yet (they are made by harness.supervise every "
               f"{s.backup_every_hours:g} hours, into {s.backups_path})."]
    if state.get("failing"):
        out.append(f"The last try failed at {fmt_ts(state['failing']['ts'], tz)}: "
                   f"{one_log_line(str(state['failing']['why']))}")
    if state.get("memory_failing"):
        out.append(f"/memory could not be copied: "
                   f"{one_log_line(str(state['memory_failing']['why']))}")
    if state.get("marks_failing"):
        out.append("Your bookmarks could not be copied with the last backup.")
    if overdue(s, state, now):
        out.append("The backup is overdue.")
    return "\n".join(out)





class Backups:
    """Makes the backups of one life when they are due. `check` does one if due and
    never raises; `start` runs it in a thread beside the supervisor's loop."""

    def __init__(self, s: Settings, *, clock: Callable[[], float] = time.time,
                 files: Optional[Callable[[Settings], Files]] = memory_files,
                 log: Optional[Callable[[str], None]] = None):
        self.s = s
        self.clock = clock
        self.files = files
        self.log = log or (lambda text: host_log(s.host_log_path, f"backup: {text}",
                                                 s.log_max_bytes))
        self._stop = threading.Event()
        self._checking = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def due(self, state: dict, now: float) -> bool:
        """Whether a backup is due. A time recorded in the future (the clock was ahead
        then, and has been put right) counts as long past: a backup is due."""
        good = (state.get("last_good") or {}).get("ts")
        failed = (state.get("failing") or {}).get("ts")
        if failed is not None and 0 <= now - failed < RETRY_SECONDS:
            return False
        with suppress(ValueError):
            placed = backup_places.of(self.s.data_dir) if self.s.backup_dir is None else None
            if placed and not _went_to(state, placed):
                return True
        return good is None or not 0 <= now - good < self.s.backup_every_hours * 3600

    def check(self, force: bool = False) -> Optional[dict]:
        """Make one copy if due or forced. Never wait for another check or raise."""
        try:


            if not self._checking.acquire(blocking=False):
                if force:
                    kind = "final" if self._stop.is_set() else "requested"
                    write_alert(
                        self.s.data_dir,
                        f"the {kind} backup was not started because another backup check "
                        "was still in progress",
                    )
                return None
            try:

                if not force and self._stop.is_set():
                    return None
                return self._check(force)
            finally:
                self._checking.release()
        except Exception as e:
            try:
                self.log(f"the backup step failed unexpectedly: {type(e).__name__}: {e}")
            except Exception:
                pass
            return None

    def _check(self, force: bool = False) -> Optional[dict]:
        now = self.clock()
        state = read_state(self.s)
        state.setdefault("first_try", now)
        if not force and not self.due(state, now):
            self._alert_if_overdue(state, now)
            _write_state(self.s, state)
            return None
        try:
            made = make_backup(self.s, now, self.files(self.s) if self.files else None)
        except Exception as e:
            e = e if isinstance(e, (BackupFailed, ValueError)) else f"{type(e).__name__}: {e}"
            if force and self._stop.is_set():
                write_alert(self.s.data_dir, f"the final backup of life.db failed: {e}")
            elif not state.get("failing"):
                write_alert(
                    self.s.data_dir,
                    f"the backup of life.db failed: {e}. While the supervisor runs, "
                    f"it is tried again every {RETRY_SECONDS // 60} minutes",
                )
            state["failing"] = {"ts": now, "why": str(e)}
            self.log(f"failed: {e}")
            self._alert_if_overdue(state, now)
            _write_state(self.s, state)
            return None
        if made.get("memory_failed"):
            if not state.get("memory_failing"):
                write_alert(self.s.data_dir, f"/memory could not be copied with the backup "
                                             f"({made['memory_failed']}); life.db was backed up")
            state["memory_failing"] = {"ts": now, "why": made["memory_failed"]}
        else:
            state.pop("memory_failing", None)
        skipped = (made.get("memory") or {}).get("skipped") or []
        if skipped:
            if not state.get("memory_skipping"):
                write_alert(self.s.data_dir, f"{len(skipped)} file(s) of /memory were not "
                                             f"copied with the backup (MEMORY.json in the copy "
                                             f"says which and why)")
            state["memory_skipping"] = {"ts": now, "files": skipped[:20]}
        else:
            state.pop("memory_skipping", None)
        self._note_marks(state, made, now)
        if made.get("same_drive") and state.get("same_drive_told") != self._folder_of(made):
            write_alert(
                self.s.data_dir,
                "the backups of this run lie on the same drive as the run: if that drive fails, "
                "both are gone",
            )
            state["same_drive_told"] = self._folder_of(made)
        kept = ("ts", "file", "bytes", "memory", "marks")
        state["last_good"] = {k: made[k] for k in kept if k in made}
        state.pop("failing", None)
        state.pop("overdue_alerted", None)
        _write_state(self.s, state)
        self.log(f"made {made['file']} ({made['bytes']:,} bytes)"
                 + (f", /memory: {made['memory']['files']} files" if "memory" in made else "")
                 + (f"; deleted {', '.join(made['removed'])}" if made.get("removed") else ""))
        return made

    @staticmethod
    def _folder_of(made: dict) -> str:
        return str(Path(made["file"]).parent)

    def _note_marks(self, state: dict, made: dict, now: float) -> None:
        if not made.get("marks_failed"):
            state.pop("marks_failing", None)
            return
        if not state.get("marks_failing"):
            with suppress(OSError):
                write_alert(
                    self.s.data_dir,
                    f"the owner's bookmarks could not be copied with the backup "
                    f"({made['marks_failed']}); life.db was backed up",
                )
        state["marks_failing"] = {"ts": now, "why": made["marks_failed"]}

    def _alert_if_overdue(self, state: dict, now: float) -> None:
        if overdue(self.s, state, now) and not state.get("overdue_alerted"):
            write_alert(self.s.data_dir, f"no good backup of life.db for more than "
                                         f"{self.s.backup_every_hours + OVERDUE_SLACK_HOURS:g} "
                                         f"hours (`owner … health` says why)")
            state["overdue_alerted"] = now

    def start(self, first_wait: float = FIRST_CHECK_SECONDS,
              every: float = CHECK_SECONDS) -> None:
        def run() -> None:
            if self._stop.wait(first_wait):
                return
            while True:
                self.check()
                if self._stop.wait(every):
                    return
        self._thread = threading.Thread(target=run, name="backups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop scheduling daily checks. A daemon can still be busy after the join."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None
