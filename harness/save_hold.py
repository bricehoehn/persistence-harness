"""The short stillness in which a checkpoint of a run at work is taken.

The page asks (REQUEST, renewed while it waits). The loop answers between two steps, or in a pause
of the model: the file system of the run's computer is held (world/disk_hold.py), then the loop says
HELD and begins no step until the page is done. The page copies the computer's disk first and says
COPIED; the loop lets go of the file system at once and says in DISK whether it was held all that
time. The model is told nothing: to it, one step began a moment later.

Never in anyone's way: a stop, the PC switch and an emergency stop end the stillness at once, and
after LONGEST seconds the loop goes on by itself. The page takes only a copy during which HELD stood
from its beginning to its end; otherwise there is no checkpoint."""

import json
import secrets
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from .control import held_retry
from .world.files import FilesError, FilesUnavailable

REQUEST = "saving.json"
HELD = "saving-held.json"
COPIED = "saving-copied.json"
DISK = "saving-disk.json"
FILES = (REQUEST, HELD, COPIED, DISK)
LONGEST = 60.0
_FRESH = 10.0
_LOOK = 0.1
_SOON = 0.02


def _read(path: Path) -> dict:
    try:
        said = json.loads(path.read_bytes())
        return said if isinstance(said, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _wanted(data: Path) -> str:
    try:
        age = time.time() - (data / REQUEST).stat().st_mtime
    except OSError:
        return ""
    asked = _read(data / REQUEST).get("id")
    return asked if isinstance(asked, str) and abs(age) < _FRESH else ""


def _say(path: Path, said: dict) -> None:
    path.write_text(json.dumps(said), encoding="ascii")


def _still_asked(data: Path, asked: str) -> bool:

    return (data / REQUEST).exists() and _read(data / REQUEST).get("id", asked) == asked


def hold(h) -> None:
    """The loop's side, at a moment when nothing of a step is under way. Quick when nobody asks."""
    data = h.s.data_dir
    asked = _wanted(data)
    if not asked or asked == getattr(h, "_held_for", ""):
        return


    carrier = getattr(h, "carrier", None)
    if carrier is not None and not carrier.placing.acquire(timeout=1.0):
        return
    try:
        _hold(h, data, asked)
    finally:
        if carrier is not None:
            carrier.placing.release()


def _hold(h, data: Path, asked: str) -> None:
    h._held_for = asked
    hold_disk = getattr(h.notes.files, "hold_disk", None)
    disk, ok, told = None, True, False
    try:
        try:
            disk = hold_disk(h._stop_if_requested) if hold_disk else None
        except (FilesUnavailable, FilesError):
            ok = False
        _say(data / HELD, {"id": asked, "ok": ok})
        until = time.monotonic() + LONGEST
        while (
            ok
            and time.monotonic() < until
            and _still_asked(data, asked)
            and not h.control.pc_in_use()
        ):
            h._stop_if_requested()
            if not told and _read(data / COPIED).get("id") == asked:
                copied, disk, told = disk, None, True
                _say(data / DISK, {"id": asked, "whole": _whole(copied)})
            h.sleeper(_SOON if disk else _LOOK)
    except OSError:
        pass
    finally:
        if disk:
            disk.end()
        if ok:
            with suppress(OSError):
                held_retry((data / HELD).unlink)


def _whole(disk) -> bool | None:
    """None: the computer did not answer, so nobody knows."""
    try:
        return disk.release() if disk else False
    except FilesUnavailable:
        return None


class NotHeld(Exception):
    """The run did not hold still, so no checkpoint was made. For the owner."""


_NO_ANSWER = "The computer of this run did not answer, so nothing was saved."


class Stillness:
    """The page's side: `with Stillness(data) as still`, then `wait`, the copy of the disk and
    `disk_copied`, the other copies, `stands`, `release`."""

    def __init__(self, data: Path):
        self._data = data
        self._id = secrets.token_hex(16)
        self._let_go = False

    def __enter__(self) -> "Stillness":
        self._clear(HELD, COPIED, DISK)
        return self

    def __exit__(self, *_exc) -> None:
        self.release()
        self._clear(COPIED, DISK)

    def _clear(self, *names) -> None:
        for name in names:
            with suppress(OSError):
                (self._data / name).unlink(missing_ok=True)

    def wait(self, going_on: Callable[[], bool]) -> bool:
        """Until the run holds still. False: `going_on()` says that it is not at work any more."""
        while going_on():
            _say(self._data / REQUEST, {"id": self._id})
            until = time.monotonic() + 1.0
            while time.monotonic() < until:
                said = _read(self._data / HELD)
                if said.get("id") == self._id:
                    if said.get("ok") is not True:
                        raise NotHeld(_NO_ANSWER)
                    return True
                time.sleep(_LOOK / 2)
        return False

    def disk_copied(self) -> bool:
        """Said right after the copy of the disk. Whether the computer wrote nothing meanwhile:
        False if it cannot be held, or let go before."""
        _say(self._data / COPIED, {"id": self._id})
        until = time.monotonic() + LONGEST
        while self.stands() and time.monotonic() < until:
            said = _read(self._data / DISK)
            if said.get("id") == self._id:
                if said.get("whole") is None:
                    break
                return said["whole"] is True
            time.sleep(_SOON)
        raise NotHeld(_NO_ANSWER)

    def stands(self) -> bool:
        return _read(self._data / HELD).get("id") == self._id

    def lost(self) -> bool:
        """Whether it ended before the page let go."""
        return not self._let_go and not self.stands()

    def release(self) -> None:
        self._let_go = True
        self._clear(REQUEST)
