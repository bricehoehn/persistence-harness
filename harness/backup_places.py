"""Where the copies of the installed application's runs go (harness/backup.py makes them).

`backup-places.json`, beside the place file, says which folder new runs get and, for each run that
got one, its own folder in it. The settings of a run cannot say it: they are compared byte for byte
when a run is taken in, and a checkpoint would bring an old place back. A run that is not named
there keeps its copies where its settings say, and where there is neither this file nor a folder
for backups in the place file, nothing here does anything.

Only the owner's page writes the file. Whoever makes the copies only reads it."""

import ctypes
import json
import os
import re
import secrets
import shutil
import threading
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

from . import place

FILE = "backup-places.json"
MARK = "LIFE.txt"
LARGEST = 4 * 2**20
ROOM = 2**30
OPEN = (
    "This drive cannot close a folder to other people. Everyone who uses this PC, or has the "
    "drive, can read the backups there and change them."
)
_FIXED, _REMOVABLE = 3, 2

OWN_NAME = re.compile(r"[\w-]+(?: [\w-]+)* [0-9a-f]{8}")
_KEEPS_RIGHTS = 0x8
_WRITING = threading.Lock()


class PlaceUnknown(ValueError):
    """The record could not be read or written. The words are the owner's."""


@dataclass(frozen=True)
class Placed:
    """One run's own folder for its copies. `made`: it was there once, so when it is not there any
    more it is missing, and is never made anew on another drive that has its letter now."""

    folder: Path
    name: str
    made: bool = False
    earlier: tuple[str, ...] = ()


def _file() -> Path | None:
    here = place.HERE
    return here.folder / FILE if here.folder and not here.problem else None


def _key(data_dir: Path) -> str:
    return os.path.normcase(str(Path(data_dir).resolve()))


def _read() -> dict:
    file = _file()
    try:
        with file.open("rb") as stream:
            raw = stream.read(LARGEST + 1)
        found = json.loads(raw)
        if len(raw) > LARGEST or found["version"] != 1:
            raise ValueError
        for row in found["runs"].values():
            _placed(row)
        since = found.get("new", {"folder": "", "instead_of": ""})
        if not all(type(since[key]) is str for key in ("folder", "instead_of")):
            raise ValueError
        return found
    except (AttributeError, FileNotFoundError):
        return {"version": 1, "runs": {}}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise PlaceUnknown(f"{FILE}, which says where the copies go, could not be read") from None


def _placed(row: dict) -> Placed:
    folder = Path(row["folder"])
    if not folder.is_absolute() or type(row["made"]) is not bool:
        raise ValueError
    return Placed(folder, str(row["name"]), row["made"], tuple(map(str, row["earlier"])))


def _row(placed: Placed) -> dict:
    return {
        "folder": str(placed.folder),
        "name": placed.name,
        "made": placed.made,
        "earlier": list(placed.earlier),
    }


def _change(change) -> None:
    from .control import held_retry

    with _WRITING:
        found = _read()
        change(found)
        file = _file()
        if file is None:
            raise PlaceUnknown("The place file could not be read, so nothing was changed.")
        new = file.with_name(FILE + ".new")
        try:
            with new.open("w", encoding="utf-8") as stream:
                json.dump(found, stream, indent=1)
                stream.flush()
                os.fsync(stream.fileno())
            held_retry(lambda: os.replace(new, file))
        except OSError as error:
            raise PlaceUnknown(f"This could not be saved: {error.strerror}.") from None


def of(data_dir: Path) -> Placed | None:
    """The folder this run was given, or None: its copies go where its settings say."""
    row = _read()["runs"].get(_key(data_dir))
    return _placed(row) if row else None


def folder_of(data_dir: Path) -> Path | None:
    """As `of`, for whoever only wants to know the path. An unreadable record gives None here;
    no copy is made by this alone (backup.make_backup asks `of` itself)."""
    try:
        placed = of(data_dir)
    except PlaceUnknown:
        return None
    return placed.folder if placed else None


def for_new() -> Path | None:
    """The folder runs made from now on get: what was chosen on the page since setup last wrote
    another one into the place file, else setup's."""
    given = place.HERE.backups
    since = _read().get("new")
    if since and since["instead_of"] == str(given or ""):
        return Path(since["folder"]) if since["folder"] else None
    return given


def set_for_new(folder: Path | None) -> None:
    given = str(place.HERE.backups or "")
    _change(lambda found: found.update(new={"folder": str(folder or ""), "instead_of": given}))


def _own_name(name: str) -> str:
    said = re.sub(r"[^\w-]+", " ", name).strip()[:40].strip() or "Run"
    return f"{said} {secrets.token_hex(4)}"


def give(life: Path, name: str, *, moving: bool = False) -> Placed | None:
    """This run gets a folder of its own, never used before, where new runs' copies go. None, and
    nothing changes: no such folder is chosen. A drive that is not there now can come later.
    `moving`: the run is there already, so the places of its older copies are kept in mind. A new
    run can lie where another one was before it."""
    parent, data = for_new(), Path(life) / "data"
    if parent is None:
        if not moving and of(data):
            _change(lambda found: found["runs"].pop(_key(data)))
        return None
    placed = Placed(parent / _own_name(name), name)
    with suppress(OSError):
        placed = _make(placed, data)
    before = _left(data) if moving else ()

    def change(found):
        found["runs"][_key(data)] = _row(replace(placed, earlier=before))

    try:
        _change(change)
    except PlaceUnknown:
        _take_away(placed)
        raise
    return placed


def _left(data: Path) -> tuple[str, ...]:
    """The places that still hold copies of this run, before it gets another one."""
    placed = of(data)
    places = [*placed.earlier, str(placed.folder)] if placed else [str(data / "backups")]
    return tuple(path for path in dict.fromkeys(places) if placed or _holds(Path(path)))


def _holds(folder: Path) -> bool:
    with suppress(OSError):
        return next(folder.glob("life-*.db"), None) is not None
    return False


def can_close(path: Path) -> bool | None:
    """Whether the drive this path is on can keep a folder closed to other users of the PC. A
    drive formatted as FAT or exFAT cannot. None: that cannot be told now."""
    if os.name != "nt":
        return True
    flags = ctypes.c_ulong()
    root = Path(path).anchor
    looked = ctypes.windll.kernel32.GetVolumeInformationW(
        root, None, 0, None, None, ctypes.byref(flags), None, 0
    )
    return bool(flags.value & _KEEPS_RIGHTS) if looked else None


def ready(folder: Path) -> None:
    """A run's folder of copies, made so that no other user of this PC can read or change it, or
    proved to be one that nobody else can change. OSError says why it is not used. On a drive that
    cannot close a folder it is a plain one; the page says so where the folder is chosen."""
    from vm.private import PrivateError, private_folder

    if can_close(folder) is False:
        folder.mkdir(parents=True, exist_ok=True)
        return
    try:
        private_folder(folder)
    except PrivateError as error:
        raise OSError(str(error)) from None


def _make(placed: Placed, data: Path) -> Placed:
    if os.path.lexists(placed.folder):
        raise FileExistsError
    ready(placed.folder)
    with (placed.folder / MARK).open("x", encoding="utf-8") as stream:
        stream.write(f"{data.resolve()}\n")
    return replace(placed, made=True)


def _take_away(placed: Placed) -> None:
    """Only what `_make` made a moment ago."""
    with suppress(OSError):
        if placed.made:
            (placed.folder / MARK).unlink()
            placed.folder.rmdir()


def missing(placed: Placed, used: bool = False) -> str:
    """Why no copy can be put into this folder now, or nothing. `used`: it was there once."""
    if placed.folder.is_dir():
        if (placed.made or used) and not (placed.folder / MARK).is_file():
            return f"it has no {MARK} any more, so whose copies it holds is not known"
        return ""
    drive = placed.folder.drive
    if not os.path.exists(placed.folder.anchor):
        return f"the drive {drive} is not there"
    if placed.made or used:
        return f"it is not there any more (is another drive now {drive}?)"
    return ""


def same_drive(one: Path, other: Path) -> bool | None:
    """Whether both lie on one drive letter's volume. None: that cannot be told now. Two letters
    can still be one disk."""
    try:
        return _nearest(one).stat().st_dev == _nearest(other).stat().st_dev
    except OSError:
        return None


def _nearest(path: Path) -> Path:
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def _parts(home: Path | None) -> list[Path]:
    """Where setup puts the engine, the models and the machine. These folders go as a whole when
    the owner uninstalls with them. `home`: the folder chosen for them, if it is known."""
    here, homes = place.HERE, [home] if home else []
    if here.engine and here.engine.parent.parent.name == "engine":
        homes.append(here.engine.parents[2])
    if here.machine and here.machine.name == "machine":
        homes.append(here.machine.parent)
    names = ("engine", "models", "machine", place.SECOND_MACHINE)
    found = [one / name for one in homes for name in names]
    return [*found, *([here.machine, place.beside(here.machine)] if here.machine else [])]


def problems(folder: str, *, apart: tuple[Path, ...] = (), home: Path | None = None) -> list[str]:
    """Why copies cannot be kept in this folder, or nothing. `apart`: folders it may not touch.
    `home`: as in `_parts`."""
    path = Path(folder)
    if not place._PATH.fullmatch(folder):
        return ["Give a full path on a drive of this PC, like E:\\Copies."]
    inside = any(path.is_relative_to(part) for part in _parts(home))
    if inside or any(path.is_relative_to(p) or p.is_relative_to(path) for p in apart):
        return ["This folder belongs to the program itself. Choose another one."]
    if _drive_type(path.anchor) not in (_FIXED, _REMOVABLE):
        return [f"The drive {path.drive} is not there, or it is not a drive of this PC."]
    there = _nearest(path)
    linked = os.path.normcase(os.path.realpath(there)) != os.path.normcase(str(there))
    if linked or not there.is_dir():
        return ["A link leads elsewhere on this path, or a file has this name."]
    try:
        free = shutil.disk_usage(there).free
    except OSError:
        return ["The free space on this drive cannot be read."]
    return [] if free >= ROOM else [f"1 GB free is needed there; {free / 2**30:.1f} GB are free."]


def _drive_type(root: str) -> int:
    return ctypes.windll.kernel32.GetDriveTypeW(root) if os.name == "nt" else _FIXED


def everyone() -> list[Placed]:
    return [_placed(row) for row in _read()["runs"].values()]
