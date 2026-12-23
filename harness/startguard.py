"""Two guards that may only refuse a START of a life; nothing here is ever on a stop's way.

1. Never with more rights than the owner's own stop. A harness started from an elevated process
   runs as a full administrator; the owner's own Emergency stop.cmd, double-clicked with the
   desktop's rights, then sees an empty command line and gets "Access is denied": it cannot
   stop the model (measured). A double-click runs with
   the rights of the desktop's shell (File Explorer), so this start's own rights are compared
   with Explorer's: a start whose token is elevated where Explorer's is not, or whose integrity
   level is above Explorer's, is refused. (With User Account Control off, Explorer itself runs
   elevated and so does every double-click: a start then is let through, and the stop can
   reach it.) When Explorer's rights cannot be read, normal rights (not elevated, medium) are
   the measure. Then the process itself: a program started under Explorer by an elevated
   parent gets Explorer's token but may keep its maker's protection (owner Administrators,
   label high), which a stop with the desktop's rights can neither read nor end (a case
   met in checks): Windows' own access check (AccessCheck, with Explorer's token, or with this
   process's own when Explorer's cannot be read) must grant what the stop needs of it, or the
   start is refused. Windows only; elsewhere this guard does nothing.

2. Never with older code than the life last ran with. A frozen copy's start files start the
   life its LIFE.txt names with that copy's code; an older copy that still names a life moved
   to a newer one would bring the model back on old code. Each copy made with `git archive` carries
   BUILD.txt (filled in by git through the export-subst attribute: the commit and its commit
   time); each start of a life records the build it runs with in the life's store
   (`ran_with_build`). A start from a copy whose commit time is earlier than the recorded
   one's is refused, as is one whose build cannot be told (no BUILD.txt filled in: a git
   working copy, a copy made another way) once the life has run with a known build, and one
   whose record cannot be read as a build (not JSON, not an object). The owner can go back on
   purpose: `python -m harness.startguard --life <folder> --allow-this-older-build`, run in the
   older copy, allows the next start from that copy (that folder and that build) once. Its use
   is written in the life's store (`start_older_build_used`), so it holds once even when its
   file cannot be deleted afterwards. A start so allowed from a copy with no build mark names
   that copy in the record (`unmarked_copy`): the same copy may then start the life again (the
   supervisor's restarts after a crash). No marked build can be ordered against that copy,
   so the owner must also allow the switch back. A marker beside the database keeps its
   loss from looking like a new life even before the first archive copy.

Where each is applied:
- `Start the model.cmd` (and the window's Start button, which runs it): `python -m harness.startguard
  --life <folder>` after the stop counts are read and before anything is resumed or started:
  both guards, for every life.
- `harness.supervise` and `harness.run` when they are to run a life, `harness.supervise
  --check-ended` (Start the model.cmd's last step before the model's machine is started), and the window's
  Start button before it runs Start the model.cmd: guard 2 for every life; guard 1 for a life with
  the model's machine (world "vm"). A life with no machine (world "none") is only ever a test or a
  trial: the automated checks and the kill tests start those from elevated shells.
Not applied: making a new life (`--new`), the owner's commands (status, read, files record,
stop), every stop, the checkpoint tool, the trials.

A program that starts a life with the model's machine in its own process for a test (the stand-in
world, scripts/standin/run_life.py) may call `allow_elevated_in_this_process`: it holds only
inside that process, is said loudly on the console each time it is used, and no command line,
setting or environment variable reaches it."""
from __future__ import annotations

import ctypes
import json
import math
import os
import secrets
import sqlite3
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import checkpoint_load, place
from .naming import OLD_FOLDER, SAVED
from .store import BUSY_TIMEOUT_SECONDS, Store

PROJECT = Path(__file__).resolve().parent.parent
BUILD_FILE = "BUILD.txt"
RECORD_KEY = "ran_with_build"
PERMISSION_FILE = "start-older-build.json"
USED_KEY = "start_older_build_used"
START_MARK = "life-started"
HALF_LOADED = (
    "a checkpoint of this run was being loaded when that was broken off. Open the run in the "
    "program: it finishes that first."
)
MEDIUM = 0x2000
_LEVELS = {0x0: "untrusted", 0x1000: "low", 0x2000: "medium", 0x2100: "medium plus",
           0x3000: "high", 0x4000: "system", 0x5000: "protected process"}

HOW_TO_START = (
    "Start the model with normal rights: double-click Start the model.cmd from the desktop or "
    'File Explorer (not from a window opened with "Run as administrator", and not '
    "from a program that runs elevated)."
)


class GuardError(Exception):
    """Something the guard needs could not be read; the start is refused."""


class AllowanceError(GuardError):
    """The allowance is uncertain even though the build record could be read."""




_TOKEN_QUERY, _TOKEN_DUPLICATE = 0x0008, 0x0002
_QUERY_LIMITED = 0x1000



STOP_NEEDS = 0x0400 | 0x0010 | 0x0001 | 0x1000 | 0x00100000


def _api():
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    H, D, P = wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER
    k32.GetCurrentProcess.restype = H
    k32.CloseHandle.argtypes = [H]
    k32.OpenProcess.restype = H
    k32.OpenProcess.argtypes = [D, wintypes.BOOL, D]
    advapi.OpenProcessToken.argtypes = [H, D, P(H)]
    advapi.GetTokenInformation.argtypes = [H, ctypes.c_int, ctypes.c_void_p, D, P(D)]
    advapi.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi.GetSidSubAuthorityCount.restype = P(ctypes.c_ubyte)
    advapi.GetSidSubAuthority.argtypes = [ctypes.c_void_p, D]
    advapi.GetSidSubAuthority.restype = P(D)
    advapi.DuplicateToken.argtypes = [H, ctypes.c_int, P(H)]
    advapi.GetKernelObjectSecurity.argtypes = [H, D, ctypes.c_void_p, D, P(D)]
    advapi.AccessCheck.argtypes = [ctypes.c_void_p, H, D, ctypes.c_void_p, ctypes.c_void_p,
                                   P(D), P(D), P(wintypes.BOOL)]
    user32.GetShellWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, P(D)]
    user32.GetWindowThreadProcessId.restype = D
    return wintypes, advapi, k32, user32


def _fail():
    raise ctypes.WinError(ctypes.get_last_error())


def _token_rights(advapi, wintypes, token) -> tuple[bool, int]:
    """A token's (elevated, integrity level)."""
    elevation, size = wintypes.DWORD(), wintypes.DWORD()
    if not advapi.GetTokenInformation(token, 20, ctypes.byref(elevation), 4,
                                      ctypes.byref(size)):
        _fail()
    advapi.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
    if not size.value:
        _fail()
    label = ctypes.create_string_buffer(size.value)
    if not advapi.GetTokenInformation(token, 25, label, size, ctypes.byref(size)):
        _fail()
    sid = ctypes.cast(label, ctypes.POINTER(ctypes.c_void_p))[0]
    count = advapi.GetSidSubAuthorityCount(sid)[0]
    level = advapi.GetSidSubAuthority(sid, count - 1)[0]
    return bool(elevation.value), int(level)


def _open_token(api, of_shell: bool, access: int):
    """This process's token, or the desktop shell's (File Explorer's: the process that owns the
    desktop window of this session; a double-click runs with its token)."""
    wintypes, advapi, k32, user32 = api
    token = wintypes.HANDLE()
    if not of_shell:
        if not advapi.OpenProcessToken(k32.GetCurrentProcess(), access, ctypes.byref(token)):
            _fail()
        return token
    pid = wintypes.DWORD()
    window = user32.GetShellWindow()
    if not window or not user32.GetWindowThreadProcessId(window, ctypes.byref(pid)) or \
            not pid.value:
        raise OSError("no desktop shell window in this session (File Explorer is not running)")
    process = k32.OpenProcess(_QUERY_LIMITED, False, pid.value)
    if not process:
        _fail()
    try:
        if not advapi.OpenProcessToken(process, access, ctypes.byref(token)):
            _fail()
    finally:
        k32.CloseHandle(process)
    return token


def _read_token(of_shell: bool) -> tuple[bool, int]:
    api = _api()
    wintypes, advapi, k32, _ = api
    token = _open_token(api, of_shell, _TOKEN_QUERY)
    try:
        return _token_rights(advapi, wintypes, token)
    finally:
        k32.CloseHandle(token)


def _read_rights() -> tuple[bool, int]:
    """This process's token: (elevated, integrity level). Raises OSError when it cannot be read."""
    return _read_token(of_shell=False)


def _read_shell_rights() -> tuple[bool, int]:
    """The desktop shell's (File Explorer's) token: (elevated, integrity level): the rights a
    double-clicked Emergency stop.cmd runs with. Raises OSError when it cannot be read."""
    return _read_token(of_shell=True)


def _stop_can_reach(with_shell: bool) -> bool:
    """Whether a program with the desktop shell's token (`with_shell`; else with this process's
    own token) may read this process's command line and end it: Windows' own access check
    (AccessCheck) of that token against this process's security (owner, permissions and
    integrity label). Raises OSError when it cannot be told."""
    api = _api()
    wintypes, advapi, k32, _ = api
    token = _open_token(api, with_shell, _TOKEN_QUERY | _TOKEN_DUPLICATE)
    client = wintypes.HANDLE()
    try:
        if not advapi.DuplicateToken(token, 1, ctypes.byref(client)):
            _fail()
    finally:
        k32.CloseHandle(token)
    try:
        wanted = 0x1 | 0x4 | 0x2 | 0x10
        size = wintypes.DWORD()
        advapi.GetKernelObjectSecurity(k32.GetCurrentProcess(), wanted, None, 0,
                                       ctypes.byref(size))
        if not size.value:
            _fail()
        sd = ctypes.create_string_buffer(size.value)
        if not advapi.GetKernelObjectSecurity(k32.GetCurrentProcess(), wanted,
                                              ctypes.byref(sd), size, ctypes.byref(size)):
            _fail()

        mapping = (wintypes.DWORD * 4)(0x00020410, 0x00020BEA, 0x00121001, 0x001FFFFF)
        privileges = ctypes.create_string_buffer(1024)
        length = wintypes.DWORD(1024)
        granted, status = wintypes.DWORD(), wintypes.BOOL()
        if not advapi.AccessCheck(ctypes.byref(sd), client, STOP_NEEDS, ctypes.byref(mapping),
                                  ctypes.byref(privileges), ctypes.byref(length),
                                  ctypes.byref(granted), ctypes.byref(status)):
            _fail()
        return bool(status.value) and granted.value & STOP_NEEDS == STOP_NEEDS
    finally:
        k32.CloseHandle(client)



read_rights: Callable[[], tuple[bool, int]] = _read_rights
read_shell_rights: Callable[[], tuple[bool, int]] = _read_shell_rights
stop_can_reach: Callable[[bool], bool] = _stop_can_reach

ON_WINDOWS = sys.platform == "win32"
_allowed_elevated: Optional[str] = None


def allow_elevated_in_this_process(reason: str) -> None:
    """For a program that starts a life with the model's machine inside its own process for a test (the
    stand-in world): an elevated start is let through in THIS process only, said on the console
    each time. No command line, setting or environment variable reaches this."""
    global _allowed_elevated
    _allowed_elevated = reason or "a test"


def level_name(level: int) -> str:
    return _LEVELS.get(level, f"0x{level:x}")


def elevated_refusal() -> str:
    """Why a start from this process is refused for its rights ("" when it may go on)."""
    if not ON_WINDOWS:
        return ""
    try:
        refused = _rights_refusal()
    except Exception as e:

        return f"The model was not started: the Windows rights check failed ({e}). {HOW_TO_START}"
    if refused and _allowed_elevated is not None:
        print(f"ELEVATED START LET THROUGH, in this process only ({_allowed_elevated}): an "
              f"Emergency stop.cmd at normal rights could not stop this harness.",
              file=sys.stderr, flush=True)
        return ""
    return refused


_ERRORS = (OSError, ValueError, AttributeError, TypeError)


def _says(elevated: bool, level: int) -> str:
    return f"{'elevated' if elevated else 'not elevated'}, integrity level {level_name(level)}"


def _rights_refusal() -> str:
    try:
        elevated, level = read_rights()
    except _ERRORS as e:
        return (f"The model was not started: whether this start runs with administrator rights could "
                f"not be read ({e}). Started with them, the model could not be stopped by your own "
                f"Emergency stop.cmd, which runs with normal rights. {HOW_TO_START}")
    try:
        shell: Optional[tuple[bool, int]] = read_shell_rights()
        desktop = f"your desktop (File Explorer): {_says(*shell)}"
    except _ERRORS as e:
        shell = None
        desktop = (f"your desktop's (File Explorer's) could not be read ({e}), so normal rights "
                   f"are the measure: {_says(False, MEDIUM)}")
    measure = shell or (False, MEDIUM)
    if (elevated and not measure[0]) or level > measure[1]:
        what = "administrator rights" if elevated else \
            "rights above your desktop's" if shell else "rights above normal"
        return (f"The model was not started: this start runs with {what} (Windows says: this start: "
                f"{_says(elevated, level)}; {desktop}). Your own Emergency stop.cmd runs with "
                f"your desktop's rights, and Windows would refuse it access to a harness started "
                f"this way: it could not stop the model. {HOW_TO_START}")
    whose = "your desktop's rights" if shell else \
        "normal rights (your desktop's could not be read, so this start's own were used)"
    try:
        reached = stop_can_reach(shell is not None)
    except _ERRORS as e:
        return (f"The model was not started: whether a program with {whose} could read this start's "
                f"command line and end it could not be told ({e}). Your own Emergency stop.cmd "
                f"must be able to, to stop the model. {HOW_TO_START}")
    if not reached:
        return (f"The model was not started: this start's process is protected against {whose}: "
                f"Windows' access check says a program with them could not both read its "
                f"command line and end it (as when a program with administrator rights starts it "
                f"without the helper). Your own Emergency stop.cmd runs with your desktop's "
                f"rights: it could not stop the model. {HOW_TO_START}")
    return ""




@dataclass(frozen=True)
class Build:
    commit: str
    time: int

    def words(self) -> str:
        return f"build {self.commit[:7]} of {time.strftime('%d %b %Y %H:%M', time.localtime(self.time))}"


_COMMIT_LENGTH = 40


def _checked_build(commit: object, stamp: object) -> Build | None:
    """Both the saved history and BUILD.txt must name a build we can compare and display."""
    if not isinstance(commit, str) or len(commit) != _COMMIT_LENGTH:
        return None
    if any(c not in "0123456789abcdef" for c in commit):
        return None
    if not isinstance(stamp, int) or isinstance(stamp, bool) or stamp <= 0:
        return None
    build = Build(commit, stamp)
    try:
        build.words()
    except (OSError, OverflowError, ValueError):
        return None
    return build


def read_build_file(path: Path) -> Build | None:
    """The build a copy's BUILD.txt names, or None when it names none (missing, unreadable, or
    the placeholders a git working copy holds: only `git archive` fills them in)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    commit = stamp = None
    for line in text.splitlines():
        word, _, rest = line.strip().partition(" ")
        value = rest.split(" ")[0] if rest else ""
        if word == "commit":
            commit = value
        elif word == "time" and value.isascii() and value.isdecimal():
            try:
                stamp = int(value)
            except ValueError:
                return None
    return _checked_build(commit, stamp)


def this_build() -> Optional[Build]:
    """The build of this copy's code (BUILD.txt beside the harness folder), or None."""
    return read_build_file(PROJECT / BUILD_FILE)


@dataclass(frozen=True)
class Unreadable:
    """A record of the build that is there but is not one: not JSON, or not an object."""
    raw: str


def _entry(path: Path) -> os.stat_result | None:
    """Keep dangling links distinct from absent names. Other failures must reach the guard."""
    try:
        return path.lstat()
    except FileNotFoundError:
        return None




_SETUP_FILES = {
    "life.db",
    "life.db-shm",
    "life.db-wal",
    "life.db-journal",
    "harness.lock",
    "harness-log.txt",
    "harness-log.txt.1",
    "owner-log.jsonl",
    "alert.txt",
    "alert.txt.new",
    "supervisor-process.json",
    "supervisor-process.json.tmp",
    "harness-process.json",
    "harness-process.json.tmp",
    "fallback-process.json",
    "fallback-process.json.tmp",
    "stop-window.txt",
    "window-closed-stop.txt",
}
_LIVE_STATUS_FILES = {"live.json", "live.json.tmp"}
_SETUP_STATUS_BYTES = 64 * 1024


def _status_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(_SETUP_STATUS_BYTES + 1)
    return raw if len(raw) <= _SETUP_STATUS_BYTES else b""


def _first_backup_attempt(path: Path) -> bool:
    """A first attempt can fail before life.db exists. Read only the local status file."""
    status = _decoded(_status_bytes(path))
    return isinstance(status, dict) and set(status) <= {"first_try", "failing", "overdue_alerted"}


def _prelaunch_status(path: Path) -> bool:
    """Only the context-free states written by run.main before opening the archive."""

    def unique(pairs: list) -> dict:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate live state field")
        return fields

    try:
        status = json.loads(_status_bytes(path).decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return False
    if not isinstance(status, dict):
        return False
    state = status.pop("state", None)
    if state == "machine_down":
        if status.pop("first_step", None) is not True:
            return False
    elif state not in ("starting", "stopped"):
        return False
    return status.keys() == {"since", "updated"} and all(
        type(value) in (int, float) and 0 <= value <= sys.float_info.max
        for value in status.values()
    )


def idle_backup_check(path: Path) -> bool:
    """The one file "Verify newest backup" once left beside a run that had never started. It names
    no backup. A check that found one, or any other content, is evidence of an earlier life."""
    if path.name.lower() != "backup-checks.json" or path.parent.name.lower() not in (
        "data",
        "mailbox",
    ):
        return False
    said = _decoded(_status_bytes(path))
    return (
        isinstance(said, dict)
        and said.keys() == {"ts", "outcome", "problems", "copy"}
        and type(said["ts"]) is float
        and said["outcome"] == "unchecked"
        and said["copy"] is None
        and said["problems"] in ([], ["another check was under way"])
    )


def _setup_file(path: Path, parent: str) -> bool:
    name = path.name.lower()
    if parent in ("", "mailbox") and idle_backup_check(path):
        return True
    if (parent, name) == ("mailbox", "message-ids.jsonl"):
        return True
    if parent == "mailbox/in":
        beside = (".claim", ".tmp", ".now")
        return name.endswith(".md") or (name.startswith(".") and name.endswith(beside))
    if parent:

        return (parent, name) in {("backups", "life.txt"), ("machine-files", "record.lock")}
    if name in _LIVE_STATUS_FILES:
        return _prelaunch_status(path)
    if name in {"backup-state.json", "backup-state.json.tmp"}:
        return _first_backup_attempt(path)
    return (
        name in _SETUP_FILES
        or (name.startswith("harness-account-") and name.endswith(".txt"))
        or name.endswith("-emergency-stop-window.txt")
    )


def _setup_directory(folder: Path, parent: str) -> bool:
    name = folder.name.lower()
    if parent == "backups" or (
        not parent and name in {START_MARK, PERMISSION_FILE, *_LIVE_STATUS_FILES}
    ):
        return False
    if parent == "memory" and name not in (Path(SAVED.folder).name, Path(OLD_FOLDER).name):
        return False
    if not parent and name == "control":
        return True
    if parent == "mailbox/in" and name.endswith((".md.pictures", ".md.files", ".tmp")):
        return True
    if parent == "mailbox" and name == "uploads":
        return True
    if (parent, name) == ("mailbox/in", "withdrawn"):
        return True
    key = f"{parent}/{name}" if parent else name
    if key in {"mailbox", "mailbox/in", "machine-files", "backups"}:
        return _unexpected_entry(folder, key) is None

    with os.scandir(folder) as entries:
        return next(entries, None) is None


def _unexpected_entry(folder: Path, parent: str = "") -> Path | None:
    """Recognize setup by its layout, rejecting links and redirected entries."""
    with os.scandir(folder) as entries:
        for entry in entries:
            path = Path(entry.path)
            info = entry.stat(follow_symlinks=False)
            if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return path
            if stat.S_ISDIR(info.st_mode):
                if not _setup_directory(path, parent):
                    return path
            elif not stat.S_ISREG(info.st_mode) or not _setup_file(path, parent):
                return path
    return None


def _prior_evidence(data: Path) -> Path | None:
    """Only called without database history. Empty folders are part of a new life."""
    unexpected = _unexpected_entry(data)
    if unexpected:
        return unexpected
    world = data.parent / "world"
    memory = world / "memory"
    for path in (world, memory):
        info = _entry(path)
        if info is None:
            return None
        if not stat.S_ISDIR(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return path
    return _unexpected_entry(memory, "memory")


def _history_rows(db: sqlite3.Connection) -> dict:
    rows = db.execute(
        "SELECT key, value FROM state WHERE key IN (?, ?)", (RECORD_KEY, USED_KEY)
    ).fetchall()
    history = dict(rows)
    if len(history) != len(rows):
        raise GuardError("the build history has duplicate keys")
    if USED_KEY in history and RECORD_KEY not in history:
        raise GuardError("the build record is missing after a build allowance was used")
    return history


def _database_history(db: sqlite3.Connection, path: Path) -> dict | None:
    """None means no history, including a completely empty initial database."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not tables:
        return None
    if not {"state", "contexts", "items"} <= tables:
        raise GuardError(f"{path} has an incomplete archive schema")
    rows = _history_rows(db)
    if (
        rows
        or db.execute(
            "SELECT 1 FROM state WHERE key='begun_with' UNION ALL SELECT 1 FROM contexts "
            "UNION ALL SELECT 1 FROM items LIMIT 1"
        ).fetchone()
    ):
        return rows
    return None


def _remember_history(data: Path) -> None:
    mark = data / START_MARK
    if _entry(mark) is None:
        mark.touch(exist_ok=False)


def _require_new(data: Path, *, missing: bool = False) -> None:
    if missing and any(_entry(data / f"life.db-{s}") for s in ("wal", "shm", "journal")):
        raise GuardError(f"{data / 'life.db'} is missing but its working files remain")
    prior = _prior_evidence(data)
    if prior:
        raise GuardError(f"{data / 'life.db'} is missing or empty but {prior} remains")


def _stored(db_path: Path, *, locked: bool = False) -> dict:
    """Check for a new life before treating a missing archive as empty. Never create it."""
    data = db_path.parent
    try:
        if not stat.S_ISDIR(data.stat().st_mode):
            raise GuardError(f"{data} is not a folder")
        present = _entry(db_path)
        if present:
            if not stat.S_ISREG(db_path.stat().st_mode):
                raise GuardError(f"{db_path} is not a file")
            db = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
            try:
                db.execute("BEGIN")
                rows = _database_history(db, db_path)
            finally:
                db.close()
            if rows is not None:

                if locked:
                    _remember_history(data)
                return rows
        _require_new(data, missing=present is None)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as e:
        raise GuardError(f"{db_path} could not be read ({e})") from None
    return {}


def startup_store(path: Path, clock: Callable[[], float]) -> Store:
    """Validate the actual archive before any schema or settings writes."""
    try:


        if _entry(path) is None:
            _require_new(path.parent, missing=True)
            path.touch(exist_ok=False)
        if not stat.S_ISREG(path.stat().st_mode):
            raise GuardError(f"{path} is not a file")
        db = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=rw",
            uri=True,
            isolation_level=None,
            timeout=BUSY_TIMEOUT_SECONDS,
        )
        try:
            if _database_history(db, path) is None:
                _require_new(path.parent)
            return Store(path, clock, checked_writer=db)
        except BaseException:
            db.close()
            raise
    except (GuardError, OSError, sqlite3.Error, RuntimeError, ValueError) as e:
        raise GuardError(
            f"The model was not started: {path} could not be opened safely ({e})."
        ) from None


def _decoded(raw) -> object:
    try:
        return json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return Unreadable(str(raw))


def _history_build(rows: dict) -> dict | Unreadable | None:
    if RECORD_KEY not in rows:
        return None
    raw = rows[RECORD_KEY]
    value = _decoded(raw)
    return value if isinstance(value, dict) else Unreadable(str(raw))


def _recorded(value: object) -> Build | None:
    if not isinstance(value, dict):
        return None
    return _checked_build(value.get("commit"), value.get("time"))


def _same_folder(a: object, b: Path) -> bool:
    return isinstance(a, str) and os.path.normcase(os.path.normpath(a)) == \
        os.path.normcase(os.path.normpath(str(b)))


def permission(folder: Path) -> dict | None:
    path = Path(folder) / "data" / PERMISSION_FILE
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if _entry(path):
            raise AllowanceError(f"the build allowance at {path} has a missing target") from None
        return None
    except OSError as e:
        raise AllowanceError(f"the build allowance at {path} could not be read ({e})") from None
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _valid_identity(value: object) -> bool:
    """A nonempty identifier or a legacy positive timestamp, never NaN or a boolean."""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, int):
        return not isinstance(value, bool) and value > 0
    return isinstance(value, float) and math.isfinite(value) and value > 0


def _authorization(
    folder: Path, mine: Build | None, rows: dict
) -> tuple[bool, object, os.stat_result | None]:
    """One decision for preflight and recording, with the identity to spend and clean up."""
    independent = not _needs_allowance(_history_build(rows), mine)
    used = None
    if USED_KEY in rows:
        used = _decoded(rows[USED_KEY])
        if not _valid_identity(used):


            if independent:
                return True, None, None
            raise AllowanceError("the last used build allowance cannot be identified")


    try:
        entry = _entry(folder / "data" / PERMISSION_FILE)
        grant = permission(folder)
    except OSError as e:
        raise AllowanceError(f"the build allowance could not be checked ({e})") from None
    if not grant or not _same_folder(grant.get("copy"), PROJECT):
        return independent, None, None
    if "commit" not in grant or grant["commit"] != (mine.commit if mine else None):
        return independent, None, None
    identity = grant.get("id", grant.get("at"))
    if "id" not in grant and isinstance(identity, str):
        return independent, None, None
    if not _valid_identity(identity) or identity == used:
        return independent, None, None
    return True, identity, entry


def _needs_allowance(value: dict | Unreadable | None, mine: Build | None) -> bool:
    if value is None:
        return False
    if isinstance(value, Unreadable):
        return True
    if "unmarked_copy" in value:
        return mine is not None or not _same_folder(value["unmarked_copy"], PROJECT)
    last = _recorded(value)
    return mine is None or last is None or (mine.commit != last.commit and mine.time <= last.time)


def _allow_line(folder: Path) -> str:
    return (f"To start the model with this copy's code all the same, on purpose, type in this folder "
            f"({PROJECT}) first: .venv\\Scripts\\python -m harness.startguard --life "
            f"\"{folder}\" --allow-this-older-build")


def _unavailable(error: Exception) -> str:
    if isinstance(error, AllowanceError):
        return f"{error}. Check the build allowance and its record before trying again."
    return (
        f"the build this life last ran with could not be read: {error}. "
        "Check that the life folder is correct and its data folder and life.db are intact "
        "and readable before trying again."
    )


def build_refusal(folder: Path, *, locked: bool = False) -> str:
    """Why the life in this folder may not start with this copy's code."""
    try:
        return _check_build(Path(folder), this_build(), locked=locked)
    except (GuardError, OSError) as e:
        return f"The model was not started: {_unavailable(e)}"


def _check_build(folder: Path, mine: Build | None, *, locked: bool = False) -> str:
    db = folder / "data" / "life.db"
    rows = _stored(db, locked=True) if locked else _stored(db)
    allowed, _, _ = _authorization(folder, mine, rows)
    if allowed:
        return ""
    value = _history_build(rows)
    last = _recorded(value)
    if isinstance(value, Unreadable):
        why = (
            f"the build this life last ran with is recorded in a form that cannot be read "
            f"({value.raw[:200]!r} in {db}), so whether this copy's code is older cannot be "
            f"told"
        )
        return f"The model was not started: {why}. {_allow_line(folder)}"
    where, unmarked = value.get("copy"), value.get("unmarked_copy")
    if "unmarked_copy" in value and (not isinstance(unmarked, str) or not unmarked):
        return (
            "The model was not started: the last unmarked copy cannot be identified, "
            f"so which is newer cannot be told. {_allow_line(folder)}"
        )
    if last is None and isinstance(unmarked, str):
        ran = f"the code of {unmarked}, which has no build mark"
    else:
        ran = (
            (last.words() if last else "an invalid build record")
            + (f", from {where}" if isinstance(where, str) else "")
            + (
                f", and since then the code of {unmarked}, which has no build mark"
                if isinstance(unmarked, str)
                else ""
            )
        )
    if mine is None:
        why = (
            f"this copy ({PROJECT}) has no build mark (its {BUILD_FILE} does not name the "
            f"commit it was made from), so whether its code is older than the build this "
            f"life last ran with ({ran}) cannot be told"
        )
    elif unmarked is not None or last is None or mine.time == last.time:
        why = (
            f"which is newer cannot be told: this copy's code is {mine.words()}, and the "
            f"life last ran with {ran}"
        )
    else:
        why = (
            f"this copy's code ({mine.words()}) is older than the build this life last ran "
            f"with ({ran})"
        )
    if unmarked is not None or last is None:
        return f"The model was not started: {why}. {_allow_line(folder)}"
    return (
        f"The model was not started: {why}. Start the model from that copy, or from a newer "
        f"one (its LIFE.txt naming this life). {_allow_line(folder)}"
    )


def _record_start(folder: Path, store, mine: Build | None) -> os.stat_result | None:
    """Under the life lock and the store's transaction, spend only the grant just checked."""
    rows = _history_rows(store.db)
    allowed, identity, spent = _authorization(folder, mine, rows)
    if not allowed:
        raise GuardError("this copy needs a build allowance and none could be verified")
    if identity is not None:
        store.set(USED_KEY, identity)
    now = round(time.time(), 3)
    if mine is not None:
        store.set(
            RECORD_KEY,
            {"commit": mine.commit, "time": mine.time, "copy": str(PROJECT), "at": now},
        )
    elif identity is not None:
        value = _history_build(rows)
        record = value if isinstance(value, dict) else {}
        record.update({"unmarked_copy": str(PROJECT), "unmarked_at": now})
        store.set(RECORD_KEY, record)

    _remember_history(folder / "data")
    return spent


def record_build(folder: Path, store) -> None:
    """Recheck, record the build and consume its allowance together just before dispatch."""
    folder = Path(folder)
    try:
        with store.tx():
            spent = _record_start(folder, store, this_build())
    except (GuardError, OSError, sqlite3.Error, ValueError, RecursionError) as e:
        raise GuardError(
            f"The model was not started: the build check or its recording failed ({e})."
        ) from None
    if spent:
        path = folder / "data" / PERMISSION_FILE
        try:

            current = path.lstat()
            if (
                os.path.samestat(spent, current)
                and current.st_size == spent.st_size
                and current.st_mtime_ns == spent.st_mtime_ns
            ):
                path.unlink()
        except OSError:
            pass




def start_refused(folder: Path, *, rights: bool = True) -> str:
    """Why a start of the life in `folder` from this process and this copy is refused ("" when
    it may go on). `rights`: guard 1 applies (Start the model.cmd: always; harness.run, supervise and
    the window: for a life with the model's machine)."""
    if place.HERE.problem:
        return f"The model was not started: {place.HERE.problem}."
    if rights:
        refused = elevated_refusal()
        if refused:
            return refused
    if checkpoint_load.pending(Path(folder)):
        return "The model was not started: " + HALF_LOADED
    refused = build_refusal(folder)
    if refused:
        return refused


    from .life_folder import LIFE_FILE, LifeError, target_settings

    try:
        if (Path(folder) / LIFE_FILE).is_file():
            target_settings(folder, for_start=True)
    except (LifeError, OSError, TypeError, ValueError) as e:
        return f"The model was not started: {e}"
    return ""


def allow_this_older_build(folder: Path) -> str:
    """The owner's deliberate step back: the next start of the life from this copy is allowed
    once, whatever build it last ran with. Returns what was done, in a line."""
    mine = this_build()
    try:
        refused = _check_build(Path(folder), mine)
    except (GuardError, OSError) as e:
        return f"Nothing was allowed: {_unavailable(e)}"
    if not refused:
        return (f"Nothing to allow: the life in {folder} may already be started from this copy "
                f"({PROJECT}).")
    path = Path(folder) / "data" / PERMISSION_FILE
    try:
        path.write_text(json.dumps({"copy": str(PROJECT),
                                    "commit": mine.commit if mine else None,
                                    "id": secrets.token_hex(8), "at": round(time.time(), 3)}),
                        encoding="utf-8")
    except OSError as e:
        return (f"Nothing was allowed: {path} could not be written ({e}). If it was made from a "
                f"window with administrator rights, delete it from one, then type this again "
                f"with normal rights.")
    return (f"The next start of the life in {folder} from this copy ({PROJECT}, "
            f"{mine.words() if mine else 'no build mark'}) is allowed, once (written to {path}). "
            f"After it, the life counts as having last run with this copy's code.")


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m harness.startguard", allow_abbrev=False,
                                description="Say whether a life may be started from this "
                                            "process and this copy (exit code 0 if so).")
    p.add_argument("--life", type=Path, required=True, help="the life's folder")
    p.add_argument("--allow-this-older-build", action="store_true",
                   help="allow the next start of the life from this copy once, though its "
                        "code is older than (or cannot be compared with) the build the life "
                        "last ran with")
    args = p.parse_args(argv)
    if not args.life.is_absolute():
        print(f"The life's folder must be given by its full path, so the model was not started. "
              f"Type: python -m harness.startguard --life \"{args.life.resolve()}\"")
        return 2
    if args.allow_this_older_build:
        said = allow_this_older_build(args.life)
        print(said)
        return 1 if said.startswith("Nothing was allowed") else 0
    refused = start_refused(args.life)
    if refused:
        print(refused)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
