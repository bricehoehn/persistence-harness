"""A run whose own folder is lost, made again from its copies in the folder for backups.

A copy there holds the run's archive, its memory and the owner's bookmarks as they were when it was
made, and beside the copies lies what the run is started with (backup.keep_settings). It does not
hold the disk of a run's own computer: such a run gets a new, clean one, as every new run does, and
its memory files go into it at its first start (memory_return.py). The copy is only read. The run
made from it is a new one in the list, never started here."""

import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import tomllib
from collections.abc import Callable
from contextlib import closing, nullcontext, suppress
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from . import (
    backup,
    backup_places,
    internet_switch,
    memory_return,
    model_swap,
    place,
    returned_settings,
    startguard,
)
from .config import Settings
from .life_folder import (
    BEGUN_WITH,
    CONTEXT_RESIZE,
    LIFE_FILE,
    OPENING_FILE,
    SETTINGS_LOCK,
    LifeError,
    _locked_values,
    _settings_file,
    end_file,
    life_settings,
    life_settings_from_copy,
)
from .run_disks import DiskError, name_run
from .run_machine import RunMachine
from .run_prepare import _publish

FOLDERS = 500
_ENTRIES = 2000
_SMALL = 2**20
_MODEL = (
    "server_program",
    "model_file",
    "vision_file",
    "lora_file",
    "chat_template_file",
    "strata_config",
)


class ReturnRefused(ValueError):
    """Nothing was made. The words are the owner's."""


@dataclass(frozen=True)
class Returned:
    run_id: str
    approved: str
    day: str
    left_out: int
    internet: str


@dataclass(frozen=True)
class Lost:
    key: str
    folder: Path
    name: str
    newest: str
    machine: bool


def _small(path: Path) -> bytes:
    if path.is_symlink() or path.stat().st_size > _SMALL:
        raise ValueError
    return path.read_bytes()


def _kept_with(folder: Path) -> tuple[str, dict[str, bytes]]:
    """(the run's name; its settings, its opening, the mark of its end and the choice of its
    internet), as last copied. Whoever
    can write there can write all of it: the settings are only data (returned_settings.py)."""
    kept = folder / backup.SETTINGS_FOLDER
    if kept.is_symlink() or kept.is_junction():
        raise ValueError
    about = json.loads(_small(kept / backup.ABOUT_FILE))
    files = {name: _small(kept / name) for name in about["sha256"]}
    known = {LIFE_FILE, OPENING_FILE, internet_switch.RECORD, *backup.END_FILES}
    if not {LIFE_FILE} <= files.keys() <= known:
        raise ValueError
    if any(hashlib.sha256(data).hexdigest() != about["sha256"][n] for n, data in files.items()):
        raise ValueError
    return str(about["name"]), files


def lost(parents: list[Path]) -> list[Lost]:
    """Every run with copies in these folders that is not at its own place any more. One that
    cannot be read is passed over."""
    found = []
    for folder in (one for parent in parents for one in _inside(parent)):
        with suppress(OSError, ValueError, KeyError, TypeError, RecursionError, LifeError):
            named = _small(folder / backup.LIFE_MARK).decode().strip()
            if not place._PATH.fullmatch(named):
                continue
            data = Path(named)
            copies, _ = backup.kept_copies(folder, _ENTRIES)
            name, files = _kept_with(folder)
            if not copies or _still_here(data, folder, files[LIFE_FILE]):
                continue
            settings = _settings_file(folder / backup.SETTINGS_FOLDER / LIFE_FILE, direct=True)
            machine = settings.get("world", "none") != "none"
            found.append(Lost(_key(folder), folder, name, copies[0][0][:10], machine))
    return found


def _still_here(data: Path, folder: Path, settings: bytes) -> bool:
    """Whether the run these copies are of lies at its place. After a new installation another run
    can lie there: then the record names another folder for that place."""
    path = data.parent / LIFE_FILE
    if not path.is_file():
        return False
    placed = backup_places.of(data)
    if placed:
        return folder == placed.folder or str(folder) in placed.earlier
    return path.read_bytes() == settings


def _inside(parent: Path) -> list[Path]:
    with suppress(OSError):
        return [
            one
            for one in islice(parent.iterdir(), FOLDERS)
            if one.is_dir() and not (one.is_symlink() or one.is_junction())
        ]
    return []


def locked(parents: list[Path]) -> list[Path]:
    """The folders of backups that this Windows account may not open. They are closed to every
    account but the one that made them, and after a new installation of Windows its owner has
    another one. Nothing here changes that: only the owner can, as administrator."""
    found = []
    for parent in parents:
        for folder in (parent, *_inside(parent)):
            if folder is not parent and not backup_places.OWN_NAME.fullmatch(folder.name):
                continue
            try:
                os.scandir(folder).close()
            except PermissionError:
                found.append(folder)
            except OSError:
                pass
    return found


def _key(folder: Path) -> str:
    return hashlib.sha256(os.fsencode(os.path.normcase(str(folder)))).hexdigest()[:32]


def bring_back(
    run: Lost,
    branches: Path,
    *,
    profiles: list[dict],
    authorize: Callable[[], bool],
    machine: RunMachine | None = None,
) -> Returned:
    """A new run in `branches` from the newest copy that passes every check. `profiles`: the list
    of models of this PC. `machine`: the application's, for a run that had one: the new run has a
    disk of its own, or is not made."""
    if run.machine and (why := _no_machine(run, machine)):
        raise ReturnRefused(f"{why} Nothing was made.")
    key, left_out, internet = secrets.token_hex(16), [], ""
    try:
        _, files = _kept_with(run.folder)
        choice = files.pop(internet_switch.RECORD, None)
        own = machine.settings() if run.machine else None
        text, *here = returned_settings.taken(files[LIFE_FILE].decode(), profiles, own)
        files[LIFE_FILE] = text.encode()
        copies, _ = backup.kept_copies(run.folder, _ENTRIES)
        with tempfile.TemporaryDirectory(dir=branches, prefix=".branch-") as tmp:
            stage = Path(tmp) / f"branch-{key}"
            day, db = _newest_good(stage, copies, files, *here)
            if run.machine:
                left_out, internet = _for_machine(stage, db, key, choice)
            if authorize() is not True:
                raise ReturnRefused("The page changed meanwhile. Nothing was made.")
            target = branches / stage.name
            with machine.disk_for(target, key) if run.machine else nullcontext():
                _publish(stage, target)
    except ReturnRefused:
        raise
    except (DiskError, returned_settings.NotUsed) as error:
        raise ReturnRefused(str(error)) from None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise ReturnRefused(
            "The copies could not be read, or there is no room for the run. Nothing was made."
        ) from None
    approved = hashlib.sha256(files[LIFE_FILE]).hexdigest()
    return Returned(key, approved, day[:10], len(left_out), internet)


def _no_machine(run: Lost, machine: RunMachine | None) -> str:
    """Why this run's machine cannot be made anew here, or nothing."""
    if machine is None:
        return "This run has a computer of its own, and this page has none to give."
    if why := machine.problem():
        return why
    settings = tomllib.loads(_small(run.folder / backup.SETTINGS_FOLDER / LIFE_FILE).decode())
    if machine.of(settings).named_by(settings):
        return ""
    root = Path(settings.get("vm_qmp_address") or "?").parent.parent
    return (
        f"This run works with the machine in {root} at port {settings.get('vm_port')}. The one on "
        "this PC lies elsewhere or has another port, and a run keeps the settings it began with."
    )


def _for_machine(stage: Path, db: Path, key: str, choice: bytes | None) -> tuple[list[str], str]:
    """What is only in a run with a machine. Its memory is read from the machine, never from the
    folder on this PC that the check has just put it into. (Memory files left out; how its internet
    stands, `choice` being what the copy says of it.)"""
    left_out = memory_return.lay_ready(db, backup._memory_of(db), stage / "data", key)
    shutil.rmtree(stage / "world")
    (stage / "world").mkdir()
    name_run(stage, key)
    return left_out, internet_switch.brought_back(stage, choice)


def _newest_good(
    stage: Path, copies: list[tuple[str, Path]], files: dict[str, bytes], *here
) -> tuple[str, Path]:
    """`copies`: (day, database), the newest first. `here`: as in _put_back."""
    wrong = "there is none"
    for day, db in copies:
        try:
            wrong = _put_back(stage, db, files, *here)
        except LifeError as error:
            wrong = _plain(error, stage)
        if not wrong:
            return day, db
        shutil.rmtree(stage)
    raise ReturnRefused(f"No copy of this run is in order: {wrong}. Nothing was made.")


def _plain(error: Exception, stage: Path) -> str:
    return str(error).replace(f"{stage}{os.sep}", "")


def _put_back(
    stage: Path, db: Path, files: dict[str, bytes], entry: dict, changed: set[str]
) -> str:
    """The run in `stage` as this copy has it, and what is wrong with the copy, or nothing.
    `entry`, `changed`: this PC's model for it, and what it is started with otherwise than before
    (returned_settings.taken)."""
    stage.mkdir()
    for name in files.keys() - set(backup.END_FILES):
        (stage / name).write_bytes(files[name])
    if db.is_symlink():
        return "it is a link"
    s = life_settings_from_copy(stage, db)
    used = {name: getattr(s, name) for name in returned_settings.STARTED_WITH}
    returned_settings.loaded(used, entry)
    _model_there(s)
    checks = backup._verify_copy(s, db, stage, [])
    marks = backup._check_marks(db, stage / "data" / backup.MARKS_FOLDER, [])
    bad = [name for name, good, _ in (*checks, *([marks] if marks else [])) if good is not True]
    if bad:
        return ", ".join(bad)
    for name in set(backup.END_FILES) & files.keys():
        end_file(s).write_bytes(files[name])
    _nothing_of_before(stage / "data" / "life.db")
    if changed:
        _renew_lock(stage / "data" / "life.db", s, changed)
    s = life_settings(stage, for_start=True)
    s.make_dirs()
    if refused := startguard.build_refusal(stage):
        raise ReturnRefused(_plain(ValueError(refused), stage))
    return ""


def _nothing_of_before(db: Path) -> None:
    """The archive can name the model that the run had before, with its engine and its files. None of
    that was looked at here, so nothing is ever started with it: where that model was still to
    write its last reply, its context ends without one."""
    with closing(sqlite3.connect(db)) as archive, archive:
        archive.execute("DELETE FROM state WHERE key=?", (model_swap.BEFORE,))
        row = archive.execute("SELECT value FROM state WHERE key=?", (CONTEXT_RESIZE,)).fetchone()
        note = json.loads(row[0]) if row else None
        for one in (note, (note or {}).get("was")):
            if one and (one.get("from") or {}).keys() & {*model_swap.OF_A_MODEL}:
                one["from"] = None if one.get("swap") else {}
        if note:
            say = (json.dumps(note), CONTEXT_RESIZE)
            archive.execute("UPDATE state SET value=? WHERE key=?", say)


def _renew_lock(db: Path, s: Settings, changed: set[str]) -> None:
    """The archive of the new run remembers what the run began with. Only what it is started with
    otherwise now is written anew there; every other setting is still compared at its start."""
    with closing(sqlite3.connect(db)) as archive, archive:
        for key in (BEGUN_WITH, CONTEXT_RESIZE):
            row = archive.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
            kept = json.loads(row[0]) if row else None
            if lock := (kept or {}).get(SETTINGS_LOCK):
                now = _locked_values(s)
                lock.update({name: now[name] for name in changed & lock.keys()})
                if named := kept.get("model"):
                    named.update({n: str(getattr(s, n) or "") for n in changed & named.keys()})
                archive.execute("UPDATE state SET value=? WHERE key=?", (json.dumps(kept), key))


def start_as_here(run: Path, entry: dict, changed: set[str]) -> None:
    """For a run made from an older state, its archive in place and nothing started: what it is
    started with is this PC's (`entry`, `changed`: returned_settings.taken)."""
    s = life_settings(run)
    used = {name: getattr(s, name) for name in returned_settings.STARTED_WITH}
    returned_settings.loaded(used, entry)
    _model_there(s)
    if changed:
        _renew_lock(s.db_path, s, changed)


def _model_there(s: Settings) -> None:
    """The run goes on with the very files it began with."""
    if s.external_inference:
        return
    for name in _MODEL:
        file = getattr(s, name)
        if file and not Path(file).is_file():
            raise ReturnRefused(
                f"This run works with {file}, which is not there. Put it back at that place, then "
                "try again. Nothing was made."
            )


def parents() -> list[Path]:
    """The folders for backups there are: the one for new runs, and those of the runs here."""
    found = [backup_places.for_new(), *(p.folder.parent for p in backup_places.everyone())]
    return list(dict.fromkeys(p for p in found if p))
