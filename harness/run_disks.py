"""One disk per run on the one machine.

    disk\\machine.qcow2     the slot: the only disk the machine ever opens
    disks\\<run id>.qcow2   the disk of every other run, at rest
    disks\\clean.qcow2      the finished machine no run has used. New disks are copied from it
    disks\\owners.json      whose disk is in the slot, and which run has which id
    disks\\<run id>.loading a copy of that run's disk that is being taken back to a checkpoint
    one-disk-per-run.txt    made with the first run's disk: from then on a missing disks\\ is a
                            fault, never a machine with one disk for one run
    <run>\\machine-disk-id.txt   the run's id, in its own folder

A disk is a run's when the id in the run's folder has it and the record names that folder too. A
folder that was exchanged, copied, or used again for another run therefore gets no disk of others.

A disk moves by a rename on one drive, never over another file. The record names the owner of
the slot before a disk is moved in, and goes on naming it until the next one is written. So a
file in the slot is always the disk of the run the record names. When the slot is empty, that
run's disk is at rest, whichever step was cut off. Two files for one run, or a file in the slot
without a name, and nothing is moved: it is never guessed whose a disk is.

Moves need the start locks (power.start_transition), which an emergency stop never takes, and
proof that nothing of the machine runs. A stop reads nothing of this. A machine folder without
disks\\ and without the mark (built by hand, for one run) is used as it always was."""

import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
from ctypes import wintypes
from pathlib import Path

from . import power
from .control import held_retry
from .fixture_targets import direct
from .life_folder import harness_running
from .pressure import DISK_PAUSE_BYTES

RECORD = "owners.json"
MARK = "one-disk-per-run.txt"
RUN_ID = "machine-disk-id.txt"
_MARK_TEXT = "Each run has a disk of its own, in the folder disks. Do not move or rename it.\n"
CLEAN = "clean.qcow2"
RECORD_BYTES = 2**20
_ID = re.compile("[0-9a-f]{32}")
_LABEL = 0x10
_NOT_MOVED = (
    "It could not be confirmed that the machine is off, so no disk was moved. "
    "Shut the machine down, then start again."
)
_NOT_WHILE_ON = (
    "The machine is on, or it could not be confirmed that it is off. A new run with a machine gets "
    "a disk of its own, and that disk is made only while the machine is off. Stop the run that "
    "uses the machine, with its machine, then prepare this run again. Nothing was made."
)
_IN_USE = "The computer of this run is on, or it could not be confirmed that it is off."
_UNREADABLE = "The record of the machine's disks could not be read, so nothing was changed."


class DiskError(Exception):
    """Nothing was moved, or the move will be completed by the next start. For the owner."""


def separate(root: Path) -> bool:
    """Whether each run of this machine has a disk of its own."""
    return os.path.lexists(root / "disks") or os.path.lexists(root / MARK)


def slot(root: Path) -> Path:
    return root / "disk" / "machine.qcow2"


def _rest(root: Path, key: str) -> Path:
    return root / "disks" / f"{key}.qcow2"


def id_of(life: Path) -> str | None:
    """The id in the run's own folder. None: there is none."""
    path = life / RUN_ID
    try:
        text = path.read_text(encoding="ascii").strip() if _there(path) else None
    except (OSError, ValueError):
        raise DiskError(f"{RUN_ID} in the run's folder could not be read.") from None
    if text is not None and not _ID.fullmatch(text):
        raise DiskError(f"{RUN_ID} in the run's folder could not be read.")
    return text


def name_run(life: Path, key: str) -> None:
    """The id goes into the run's folder, once."""
    try:
        with (life / RUN_ID).open("x", encoding="ascii") as file:
            file.write(key + "\n")
            file.flush()
            os.fsync(file.fileno())
    except OSError as error:
        raise DiskError(f"The run's folder could not be marked ({error.strerror}).") from None


def _there(path: Path) -> bool:
    """A plain file of its own there, or none. Anything else is an error."""
    try:
        there = direct(path, optional=True)
        if there and not path.is_file():
            raise ValueError
        return there
    except (OSError, ValueError, RuntimeError):
        raise DiskError(f"{path.name} in the machine's folder could not be checked.") from None





def _valid_run(key, run) -> bool:
    return (
        _ID.fullmatch(key) is not None
        and isinstance(run, dict)
        and {"life"} <= run.keys() <= {"life", "stopped", "new"}
        and all(isinstance(value, str) for value in run.values())
        and Path(run["life"]).is_absolute()
    )


def _valid(record) -> bool:
    if not isinstance(record, dict) or record.keys() != {"slot", "runs"}:
        return False
    runs = record["runs"]
    if not isinstance(runs, dict) or not all(_valid_run(*item) for item in runs.items()):
        return False
    return record["slot"] is None or record["slot"] in runs


def _read(root: Path) -> dict:
    """The record. Missing only before the first run has a disk, when the slot is empty."""
    path = root / "disks" / RECORD
    try:
        if not (root / "disks").is_dir():
            raise DiskError(
                "The folder disks is missing from the machine's folder, so nothing was changed. "
                "The disks of all runs are in it. Put it back, then try again."
            )
        if not _there(path):
            if os.path.lexists(root / MARK):
                raise DiskError(_UNREADABLE)
            if _there(slot(root)):
                raise DiskError("It is not known whose disk is in the machine.")
            return {"slot": None, "runs": {}}
        with path.open("rb") as file:
            raw = file.read(RECORD_BYTES + 1)
        record = json.loads(raw) if len(raw) <= RECORD_BYTES else None
    except (OSError, ValueError, RecursionError):
        raise DiskError(_UNREADABLE) from None
    if not _valid(record):
        raise DiskError(_UNREADABLE)
    return record


def _write(root: Path, record: dict) -> None:
    path = root / "disks" / RECORD
    tmp = path.with_suffix(".tmp")
    try:
        with tmp.open("w", encoding="ascii") as file:
            json.dump(record, file)
            file.flush()
            os.fsync(file.fileno())
        held_retry(lambda: os.replace(tmp, path))
    except OSError as error:
        raise DiskError(
            f"The record of the machine's disks could not be written ({error.strerror}). "
            "No disk is lost: the next start goes on from here."
        ) from None


def _key(record: dict, life: Path) -> str | None:
    """The run whose folder this is, by the id in it and by its place. None: it has no disk.
    DiskError when only one of the two fits."""
    from .startwindow import _same_folder

    key = id_of(life)
    if key in record["runs"] and _same_folder(record["runs"][key]["life"], life):
        return key
    if key in record["runs"] or any(
        _same_folder(run["life"], life) for run in record["runs"].values()
    ):
        raise DiskError(
            "The disk recorded for this run's folder belongs to another run, or the folder was "
            "moved, copied or exchanged. No disk was moved."
        )
    return None


def _in_slot(root: Path, record: dict) -> str | None:
    """The run whose disk is in the slot now, None for an empty slot."""
    key, there = record["slot"], _there(slot(root))
    if key is None:
        if there:
            raise DiskError("It is not known whose disk is in the machine.")
        return None
    if there == _there(_rest(root, key)):
        what = "is there twice" if there else "is missing"
        raise DiskError(
            f"The disk of the run {_name(record, key)} {what}, so no disk was moved. "
            "Look in the machine's folder before anything else is started."
        )
    return key if there else None


def _name(record: dict, key: str) -> str:
    from .startwindow import _run_name

    return _run_name(record["runs"][key]["life"])


def owner(root: Path) -> Path | None:
    """The folder of the run whose disk is in the slot. Only looks. DiskError if not known."""
    record = _read(root)
    key = _in_slot(root, record)
    return Path(record["runs"][key]["life"]) if key else None


def disk_of(root: Path, life: Path) -> Path:
    """Where this run's own disk is now. Only looks. A machine for one run has only the slot."""
    if not separate(root):
        return slot(root)
    record = _read(root)
    key = _key(record, life)
    if key is None:
        raise DiskError("This run has no disk for the machine.")
    path = slot(root) if _in_slot(root, record) == key else _rest(root, key)
    if not _there(path):
        raise DiskError("The disk of this run is missing.")
    return path


def not_mine(root: Path, life: Path) -> str:
    """Why the machine, as it runs now, is not this run's. Empty when it is, or for one run only."""
    if not separate(root):
        return ""
    try:
        return "" if disk_of(root, life) == slot(root) else "The machine has another run's disk."
    except DiskError as error:
        return str(error)





def _off(vm, words: str = _NOT_MOVED) -> None:
    """Every program that could open a disk is known to be gone. Not known is not enough."""
    if not (
        power._machine_processes(vm).absent
        and power.supervisor_absent(vm)
        and power.way_out_absent(vm)
    ):
        raise DiskError(words)


def _nobody_works(record: dict, life: Path) -> None:
    from .startwindow import _same_folder

    for key, run in record["runs"].items():
        if not _same_folder(run["life"], life) and harness_running(
            Path(run["life"]) / "data" / "harness.lock"
        ):
            raise DiskError(f"The run {_name(record, key)} is still at work. Stop it first.")


def _unlabel(path: Path) -> None:
    """Take the mark away with which the machine's low-integrity program may write the file.
    None is left, as on a new file: a medium one of its own would outlast the mark start.ps1
    puts on the folder, and the machine could not open its disk again."""
    if os.name == "posix":
        path.chmod(0o600)
        return
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    empty = ctypes.c_void_p()
    if not (
        convert("S:", 1, ctypes.byref(empty), None)
        and advapi.SetFileSecurityW(str(path), _LABEL, empty)
    ):
        raise DiskError("The disk in the machine could not be protected, so it was not moved.")


def _rename(source: Path, target: Path) -> None:
    """Within one drive, and never over a file that is there."""
    try:
        held_retry(lambda: os.rename(source, target))
    except OSError:
        raise DiskError(
            "A disk of the machine could not be moved. Another program may have it open. "
            "Nothing is lost: the next start goes on from here."
        ) from None


def _unnamed(life: Path) -> bool:
    """It is certain that no id is in the run's folder. One that cannot be read is not certain."""
    try:
        return id_of(life) is None
    except DiskError:
        return False


def _is_there(life: str, key: str) -> bool:
    try:
        return id_of(Path(life)) == key
    except DiskError:
        return False


def _put_away(root: Path, vm, record: dict, key: str) -> None:
    from .machine_checkpoint import stopped_count

    run = record["runs"][key]

    stopped = stopped_count(Path(run["life"]), vm) if _is_there(run["life"], key) else None
    if stopped is not None and stopped != run.get("stopped"):
        run["stopped"] = stopped
        _write(root, record)
    _unlabel(slot(root))
    _rename(slot(root), _rest(root, key))


def bring_in(vm, life: Path, *, starting: bool = False) -> None:
    """This run's disk into the slot, the other one back to rest. The caller holds the start
    locks. `starting`: the run is about to work, so what was known of its last stop ends."""
    root = vm.root
    if not separate(root):
        return
    record = _read(root)
    mine = _key(record, life)
    if mine is None:
        raise DiskError("This run has no disk for the machine.")
    now = _in_slot(root, record)
    if now != mine:
        _off(vm)
        _nobody_works(record, life)
        if not _there(_rest(root, mine)):
            raise DiskError("The disk of this run is missing, so no disk was moved.")
        if now is not None:
            _put_away(root, vm, record, now)
    run = record["runs"][mine]
    ended = starting and bool(run.keys() - {"life"})
    if ended:
        record["runs"][mine] = {"life": run["life"]}
    if record["slot"] != mine or ended:
        record["slot"] = mine
        _write(root, record)
    if now != mine:
        _rename(_rest(root, mine), slot(root))


def was_stopped(root: Path, life: Path) -> str | None:
    """The run's stop count when its disk left the slot after a confirmed stop."""
    record = _read(root)
    key = _key(record, life)
    return record["runs"][key].get("stopped") if key else None


@contextlib.contextmanager
def allotted(vm, life: Path, key: str):
    """A disk of its own for a new run, copied from the clean one. `key` is the run's id, 32
    hex digits, never used before. Takes the start locks itself, and keeps them while the block
    puts the run's folder in place, with the id in it: a run is there with its disk, or neither
    is. A run that was in the same folder before keeps its disk, which leads to nobody now."""
    root = vm.root
    if not _ID.fullmatch(key) or not separate(root):
        raise DiskError("This machine has no separate disks, or the run's id is not valid.")
    with power.start_transition(vm, None) as held:
        if not held:
            raise DiskError(power.BUSY_WINDOW)
        _off(vm, _NOT_WHILE_ON)
        record = _read(root)
        _in_slot(root, record)
        _clear(root, record)
        if key in record["runs"] or id_of(life) is not None or _there(_rest(root, key)):
            raise DiskError("This run has a disk already.")
        _mark(root, record)

        record["runs"][key] = {"life": str(life), "new": "yes"}
        ready = False
        try:
            _write(root, record)
            _copy_clean(root, key)
            ready = True
            yield
        except BaseException:

            if not ready or _unnamed(life):
                _drop(root, record, key)
            raise
        del record["runs"][key]["new"]
        _write(root, record)


def allot(vm, life: Path, key: str) -> None:
    """`allotted` for a run whose folder is there already."""
    with allotted(vm, life, key):
        name_run(life, key)


def in_use(vm, life: Path) -> str:
    """Why the disk of this run cannot be taken away now, or nothing. Only looks."""
    try:
        if disk_of(vm.root, life) == slot(vm.root):
            _off(vm, _IN_USE)
    except DiskError as error:
        return _IN_USE if str(error) == _IN_USE else ""
    return ""


def remove(vm, life: Path, key: str) -> None:
    """The disk of a run that is deleted for good, and its name in the record. `life`: where the
    run's folder was. Broken off anywhere it can be done again, and no other run is held up."""
    from .startwindow import _same_folder

    root = vm.root
    with power.start_transition(vm, None) as held:
        if not held:
            raise DiskError(power.BUSY_WINDOW)
        record = _read(root)
        if key not in record["runs"]:
            return
        if not _same_folder(record["runs"][key]["life"], life):
            raise DiskError("The disk of this run is recorded for another folder.")
        if record["slot"] == key:
            if _there(slot(root)):
                _in_slot(root, record)
                _off(vm, _IN_USE)
                _unlabel(slot(root))
                _rename(slot(root), _rest(root, key))
            record["slot"] = None
            _write(root, record)
        try:
            held_retry(lambda: _rest(root, key).unlink(missing_ok=True))
        except OSError:
            raise DiskError(
                "The disk of this run could not be deleted. Another program may have it open."
            ) from None
        del record["runs"][key]
        _write(root, record)


def _mark(root: Path, record: dict) -> None:
    """From the first disk on. The record is there before the mark says that it must be."""
    if os.path.lexists(root / MARK):
        return
    _write(root, record)
    try:
        (root / MARK).write_text(_MARK_TEXT, encoding="ascii")
    except OSError as error:
        raise DiskError(f"The machine's folder could not be marked ({error.strerror}).") from None


def _drop(root: Path, record: dict, key: str) -> None:
    """The disk goes before its name does, so that none is left without one."""
    with contextlib.suppress(OSError, DiskError):
        _rest(root, key).unlink(missing_ok=True)
        del record["runs"][key]
        _write(root, record)


def _clear(root: Path, record: dict) -> None:
    """What is left of a run that was cut off before it had both its folder and its disk."""
    for key, run in list(record["runs"].items()):
        gone = Path(run["life"]).parent.is_dir() and _unnamed(Path(run["life"]))
        if "new" in run and key != record["slot"] and (gone or not _there(_rest(root, key))):
            _drop(root, record, key)


def _copy_clean(root: Path, key: str) -> None:
    clean, part = root / "disks" / CLEAN, root / "disks" / "new.part"
    if not _there(clean):
        raise DiskError("The clean disk of the machine is missing. Build the machine again.")
    try:
        part.unlink(missing_ok=True)
        if shutil.disk_usage(root).free < clean.stat().st_size + DISK_PAUSE_BYTES:
            raise DiskError("There is not enough free space for the disk of another run.")
        shutil.copyfile(clean, part)
        with part.open("rb+") as file:
            os.fsync(file.fileno())
        os.rename(part, _rest(root, key))
    except OSError as error:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise DiskError(f"The run's disk could not be made ({error.strerror}).") from None





_BLOCK = 8 * 2**20


def _beside(root: Path, life: Path) -> Path:
    key = _key(_read(root), life)
    if key is None:
        raise DiskError("This run has no disk for the machine.")
    return root / "disks" / f"{key}.loading"


def copy_beside(root: Path, life: Path, say, called_off) -> Path:
    """A whole copy of this run's disk beside the disks, read back. The caller holds the start locks
    and knows that the machine is off. Every other checkpoint is in the disk too: so it is never
    changed itself, only replaced by a copy that is known to be whole."""
    source, target = disk_of(root, life), _beside(root, life)
    size = source.stat().st_size
    clear_beside(root, life)
    if shutil.disk_usage(root).free < size + DISK_PAUSE_BYTES:
        raise DiskError(
            "There is not enough free space on the PC: for a while the disk of the run's computer "
            f"is there twice, which takes {_gb(size)} more, and {_gb(DISK_PAUSE_BYTES)} stay free."
        )
    try:
        was = hashlib.sha256()
        with source.open("rb") as old, target.open("xb") as new:
            _pass_on(old, size, "Copying the computer's disk", say, called_off, was, new.write)
            new.flush()
            os.fsync(new.fileno())
        now = hashlib.sha256()
        with target.open("rb") as new:
            _pass_on(new, size, "Reading the copy back", say, called_off, now)
        if was.digest() != now.digest() or target.stat().st_size != size:
            raise DiskError("The copy of the computer's disk was not the same.")
    except OSError as error:
        raise DiskError(f"The computer's disk could not be copied ({error.strerror}).") from None
    return target


def _pass_on(file, size, words, say, called_off, digest, write=lambda _part: None) -> None:
    done = 0
    while part := file.read(_BLOCK):
        called_off()
        digest.update(part)
        write(part)
        done += len(part)
        say(words, done, size)


def _gb(size: int) -> str:
    return f"{size / 2**30:.1f} GB"


def clear_beside(root: Path, life: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        _beside(root, life).unlink()


def take_beside(vm, life: Path, *, locked: bool = False) -> bool:
    """The copy in place of the disk it was made of: one step, and the only one that replaces a
    disk. Done already: nothing is left to do. False: a start is under way or the machine is on.
    `locked`: the caller holds the start locks."""
    ready = _beside(vm.root, life)
    if not _there(ready):
        disk_of(vm.root, life)
        return True
    with contextlib.nullcontext(True) if locked else power.start_transition(vm, None) as held:
        target = disk_of(vm.root, life)
        if not held or (target == slot(vm.root) and not power._machine_processes(vm).absent):
            return False
        held_retry(lambda: os.replace(ready, target))
    return True
