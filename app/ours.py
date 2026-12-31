"""What this program itself put into its own folders: loaded, unpacked, copied or made. That is
written down there, beside the files, when they come. Only what stands in such a record, and is
still the same file, is ever deleted when a model is taken off. Everything else is the user's, also
inside these folders. What an earlier version put there has no record, so it stays as well."""

import itertools
import json
import os
import stat
import threading
from collections.abc import Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from harness.control import held_retry

RECORD = "ours.json"
_TURN = threading.RLock()


def _stamp(file: Path) -> list[int] | None:
    """Its size and time. None: no file, or only a link to one."""
    try:
        at = file.lstat()
    except OSError:
        return None
    return [at.st_size, at.st_mtime_ns] if stat.S_ISREG(at.st_mode) else None


def _all(folder: Path) -> Iterator[Path]:
    """The files in it and below. Links are not followed."""
    for place, below, names in os.walk(folder):
        below[:] = [name for name in below if not Path(place, name).is_junction()]
        yield from (Path(place, name) for name in names if name != RECORD)


def _read(folder: Path) -> dict:
    """ "files": name -> its stamp, or None while it still comes. "before": while something is made
    in this folder, the files that were there already."""
    found = {}
    with suppress(OSError, ValueError), _TURN:
        found = json.loads(held_retry(lambda: (folder / RECORD).read_text("utf-8")))
    return {"files": {}} | (found if isinstance(found, dict) else {})


def _write(folder: Path, record: dict) -> None:
    file = folder / RECORD
    new = file.with_name(RECORD + ".new")
    new.write_text(json.dumps(record), "utf-8")
    held_retry(lambda: os.replace(new, file))


def _name(file: Path, folder: Path) -> str:
    return file.relative_to(folder).as_posix()


def comes(folder: Path, file: Path) -> None:
    """This program begins this file now. There is none of this name yet."""
    with _TURN:
        record = _read(folder)
        record["files"][_name(file, folder)] = None
        _write(folder, record)


def came(folder: Path, file: Path, *half: Path) -> None:
    """It is whole. `half`: the names it had before."""
    with _TURN:
        record = _read(folder)
        for one in half:
            record["files"].pop(_name(one, folder), None)
        record["files"][_name(file, folder)] = _stamp(file)
        _write(folder, record)


def begin(folder: Path) -> None:
    """From now on until whole() all that comes into this folder is the program's."""
    with _TURN:
        record = _read(folder)
        if "before" not in record:
            files = record["files"]
            there = {_name(file, folder): _stamp(file) for file in _all(folder)}
            record["before"] = [name for name, at in there.items() if files.get(name) != at]
            _write(folder, record)


def whole(folder: Path) -> None:
    with _TURN:
        before = set(_read(folder).get("before", ()))
        files = {_name(file, folder): _stamp(file) for file in _all(folder)}
        _write(folder, {"files": {name: at for name, at in files.items() if name not in before}})


def aside(folder: Path) -> Path:
    """A name beside this folder that is free, for what is put out of the way."""
    names = (folder.with_name(f"{folder.name}.old-{number}") for number in itertools.count(1))
    return next(name for name in names if not name.exists())


def known(folder: Path) -> bool:
    return (folder / RECORD).is_file()


def made(folder: Path) -> bool:
    """Whether what this program puts into this folder is complete: nothing of it still comes."""
    record = _read(folder)
    return known(folder) and "before" not in record and None not in record["files"].values()


def held(folder: Path) -> bool:
    """Whether another program has a file in it open: only a part of it could be deleted then.
    Windows gives such a folder no other name."""
    free = aside(folder)
    try:
        folder.rename(free)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        held_retry(lambda: free.rename(folder))
    except OSError:
        return True
    return False


def later(folder: Path, goes: bool = True) -> None:
    """Notes in its record that it is to be deleted and was in use, or that this is over."""
    with _TURN:
        record = _read(folder)
        if known(folder) and record.get("goes", False) is not goes:
            _write(folder, record | {"goes": goes})


def waiting(home: Path) -> list[Path]:
    """The folders in it that are still to be deleted (later)."""
    return [one.parent for one in home.glob(f"*/{RECORD}") if _read(one.parent).get("goes") is True]


def of(folder: Path) -> set[Path]:
    """The files in it that this program put there and nobody has changed since."""
    if not known(folder):
        return set()
    record = _read(folder)
    if "before" in record:
        before = set(record["before"])
        return {file for file in _all(folder) if _name(file, folder) not in before}
    found = set()
    for name, at in record["files"].items():
        file = folder.joinpath(*name.split("/"))
        if (now := _stamp(file)) and at in (None, now) and ".." not in file.parts:
            found.add(file)

    caches = {file.parent / "__pycache__" for file in found if file.suffix == ".py"}
    return found.union(*(cache.glob("*.pyc") for cache in caches))


def delete(folder: Path, files: Iterable[Path] | None = None) -> None:
    """Deletes these of its own files, or all of them, and the folders that are empty then. A file
    that another program holds stays, and stays the program's."""
    with _TURN:
        for file in of(folder) if files is None else of(folder).intersection(files):
            with suppress(OSError):
                file.unlink()
                for place in file.relative_to(folder).parents[:-1]:
                    (folder / place).rmdir()
        record = _read(folder)
        if "before" not in record:
            left = {_name(file, folder) for file in of(folder)}
            record["files"] = {name: at for name, at in record["files"].items() if name in left}
            if record["files"]:
                return _write(folder, record)
        elif of(folder):
            return None
        (folder / RECORD).unlink(missing_ok=True)
        if files is not None:
            return None
        for place, _, _ in os.walk(folder, topdown=False):
            with suppress(OSError):
                Path(place).rmdir()
        return None
