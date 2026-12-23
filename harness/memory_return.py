"""The model's memory files, put into the new machine of a run brought back from a copy.

backup_return.py makes such a run: its archive is the copy's, its machine's disk a clean one, and
the copy's memory files wait in the run's own folder. They go into the machine once, at the first
start, before the model does anything: all of them, each read back, or the run does not begin. Then
the model is told in one line. A run that has no such folder is not looked at further, and its
start is as it always was."""

import hashlib
import json
import shutil
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path, PurePosixPath

from .backup import MANIFEST, MEMORY_FOLDERS, _memory_contents, copy_made
from .journal import JOURNAL_DIR
from .naming import SAVED
from .post import PostCalledOff, PostUnavailable
from .startguard import GuardError
from .text import fmt_ts, shown_day
from .waiting import MACHINE_REPLACED, MACHINE_REPLACED_KEY
from .world.files import FilesError, FilesUnavailable

FOLDER = "returned-memory"
ABOUT = "about.json"
DONE = "memory_returned"


class NotPutBack(GuardError):
    """The run must not begin yet. The words are the owner's."""


def _listed(folder: Path) -> list[dict]:
    return json.loads((folder / MANIFEST).read_bytes())["files"]


def whole(entry: dict, saved: Path) -> bool:
    """Whether the copy has every byte of this file. One that was too large or is no text was saved
    changed: it is left out, so that nothing in the machine only looks like the file from before.
    (A copy made before this was recorded: by the size.)"""
    return entry.get("same", entry["bytes"] == saved.stat().st_size)


def lay_ready(db: Path, memory: Path, data: Path, key: str) -> list[str]:
    """Into the data folder of a run that is being brought back. Returns the files left out."""
    folder, left_out, files = data / FOLDER, [], []
    folder.mkdir()
    there = _memory_contents(memory)
    for number, entry in enumerate(_listed(memory)):
        if str(PurePosixPath(entry["path"]).parent) not in MEMORY_FOLDERS:
            raise ValueError("a file outside the memory folders")
        saved = there[entry["saved_as"]]
        if not whole(entry, saved):
            left_out.append(entry["path"])
            continue
        name = f"{number}.txt"
        shutil.copyfile(saved, folder / name)
        files.append({"path": entry["path"], "file": name, "sha256": entry["sha256"]})
    about = {"key": key, "made": copy_made(db), "files": files}
    (folder / ABOUT).write_text(json.dumps(about), encoding="utf-8")
    return left_out


def put_back(h, stop: Callable[[], bool]) -> bool:
    """Whether the run may begin. False: a stop was asked for meanwhile. The files are written
    again from the first one when an earlier start was cut off, since nothing has run there yet;
    once the line is recorded they are never written again."""
    folder = h.s.data_dir / FOLDER
    if not folder.is_dir():
        return True
    try:
        about = json.loads((folder / ABOUT).read_bytes())
        if h.store.get(DONE) != about["key"]:
            if not _write_all(h, folder, about["files"], stop):
                return False
            if h.post is not None:
                h._post_again()
            _tell(h, about)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NotPutBack(
            "The memory files of this run could not be read from its backup "
            f"({type(error).__name__}), so it was not started. Bring it back from the backup again."
        ) from None
    except (FilesUnavailable, FilesError) as error:
        raise NotPutBack(
            f"The memory files could not all be put into the run's new machine ({error}), so it "
            "was not started. Start it again: it begins only when all of them are there."
        ) from None
    except PostUnavailable as error:
        if isinstance(error, PostCalledOff) and stop():
            return False
        raise NotPutBack(
            f"The program for messages could not be put into the run's new machine ({error}), so "
            "it was not started. Start it again: it begins only when everything is there."
        ) from None
    shutil.rmtree(folder, ignore_errors=True)
    return True


def _write_all(h, folder: Path, listed: list[dict], stop: Callable[[], bool]) -> bool:
    files = h.notes.files

    names = (JOURNAL_DIR, SAVED.folder)
    files.swap_empty_folder(*(names if h.s.new_names else reversed(names)))
    for entry in listed:
        if stop():
            return False
        data = (folder / entry["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError
        files.write(entry["path"], data.decode("utf-8"))
        head = files.head(entry["path"], len(data) or 1)
        if head is None or not head.whole or head.digest != entry["sha256"]:
            raise FilesUnavailable(f"{entry['path']} could not be read back as it was written")
    return True


def _tell(h, about: dict) -> None:
    """The line for `loop._start` and the mark together: a start cut off here or before the line is
    among the notes can neither tell it twice nor lose it."""
    look, machine = getattr(h, "machine_started_at", None), None
    with suppress(Exception):
        machine = look() if look else None
    now, zone = h.clock(), h.s.shown_timezone
    began = machine.started_at if machine and machine.started_at <= now else now
    line = MACHINE_REPLACED.format(time=fmt_ts(began, zone), date=shown_day(about["made"], zone))
    with h.store.tx():
        h.store.set(MACHINE_REPLACED_KEY, line)
        h.store.set(DONE, about["key"])

        h.store.set("machine_at_start", None)
