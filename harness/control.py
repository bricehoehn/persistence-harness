"""Switches the owner sets from outside, as plain files on the host side, and
the harness's own records there (host log, alerts, owner log)."""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple, Optional

DEFAULT_LOG_MAX_BYTES = 20_000_000
ALERT_FILE = "ALERT.txt"
ALERT_CLEAR_BYTES = 1 << 20
_ALERT_LOCK = threading.RLock()
AT_ONCE = "now"


GENTLE_STOP_SECONDS = 120.0
EMERGENCY_FILE = "emergency"
TAKE_BACK_TRIES = 100




UNCOUNTED = "uncounted"
GENERATION_FILE = "stop-generation"
GENERATION_LOCK = "stop-generation.lock"
GENERATION_LOCK_SECONDS = 2.0






FIRST_PASS_LOCK_SECONDS = 0.2




HELD_TRIES = 40


_ONE_TRY = threading.local()


@contextlib.contextmanager
def one_try():
    """Within it (in this thread), a file held open is tried once, not again (`held_retry`):
    the emergency stop's first pass at its marks, so that nothing waits on a held file before
    the model's way out is cut; what failed is tried again, with every retry, right after the cut."""
    _ONE_TRY.on = True
    try:
        yield
    finally:
        _ONE_TRY.on = False


def held_retry(do, tries: int = HELD_TRIES):
    """`do()`, tried again while it fails with an OSError other than FileNotFoundError (a
    file held open for a moment by another program); the last error is raised. Once only
    inside `one_try`."""
    if getattr(_ONE_TRY, "on", False):
        tries = 1
    for n in range(tries):
        try:
            return do()
        except FileNotFoundError:
            raise
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(0.05)


def write_held(path: Path, text: str) -> None:
    """A small mark or count file written in place, tried again while it is held."""
    held_retry(lambda: Path(path).write_text(text, encoding="utf-8"))


def remove_held(path: Path) -> bool:
    """A mark or request file removed, tried again while it is held. True when it is gone
    (or was never there); False when it is still there (then what it says stands)."""
    def unlink() -> None:
        Path(path).unlink(missing_ok=True)
    try:
        held_retry(unlink)
        return True
    except OSError:
        try:
            os.stat(path)
        except FileNotFoundError:
            return True
        except OSError:
            pass
        return False





_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")



BIDI = re.compile("[؜‎‏‪-‮⁦-⁩]")






_NOT_IN_A_LINE = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f  ؜‎‏"
                            "‪-‮⁦-⁩\ud800-\udfff]")


def _code(m: re.Match) -> str:
    c = ord(m.group())
    return f"\\x{c:02x}" if c < 0x100 else f"\\u{c:04x}"


def one_log_line(text: str) -> str:
    """`text` as ONE line of a host log or ALERT.txt: every character that could end the
    line, start another, act on a terminal or reorder the text shown as a visible code
    (\\xNN, \\uXXXX). Whatever a writer puts in (a program's error, output of the model's
    machine), no part of it can pass for a line of its own."""
    return _NOT_IN_A_LINE.sub(_code, text)


class _Requests(NamedTuple):
    kind: str | None
    uncounted: bool
    files: tuple[Path, ...]


class Control:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self._pc_flag = self.dir / "pc-in-use"
        self._go_on = self.dir / "go-on"
        self._stop_flag = self.dir / "stop"
        self._pending = self.dir / "stop-pending"

    def pc_in_use(self) -> bool:
        """True while the owner has asked for the PC: the loop stops and the model is unloaded."""
        return self._pc_flag.exists()

    def set_pc_in_use(self, on: bool) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        if on:
            self._pc_flag.write_text("", encoding="utf-8")
        else:
            self._pc_flag.unlink(missing_ok=True)

    def ask_go_on(self) -> None:
        """The owner has seen to what a held run waits for (cloud_hold): it asks its model again."""
        self.dir.mkdir(parents=True, exist_ok=True)
        write_held(self._go_on, "")

    def take_go_on(self) -> bool:
        """Whether the owner said so since this was last looked at."""
        return self._go_on.exists() and remove_held(self._go_on)

    def request_stop(self, at_once: bool = False) -> bool:
        """Ask the running harness to stop, as one Ctrl+C does (`at_once`: as two). The
        stop generation is counted up first (`bump`, tried again for a moment), so that a
        start that began before this request never takes it back (`take_back_stop_request`).
        A request at once is never turned back into a gentle one by a later gentle request.
        Returns whether the stop was counted: if not, the request is written marked as
        uncounted, which no start takes back. An uncounted request that was there before this
        stop was counted is covered by this count (the emergency stop's second pass, a second
        stop): the mark goes. One written since stays."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with _count_lock(self.dir / GENERATION_LOCK) as held:


            earlier = self._requests()
            counted = self._bump_retrying()
            text = AT_ONCE if at_once or earlier.kind == AT_ONCE else ""
            if not counted:
                text += f"\n{UNCOUNTED} {os.urandom(4).hex()}\n"
            self._publish(text, earlier.files if counted else (), held)
            return counted

    def _publish(self, text: str, earlier: tuple[Path, ...], held: bool) -> None:
        """Keep the old file intact until publication succeeds, even on a full disk."""
        temp = self.dir / f".stop-{os.urandom(16).hex()}.tmp"
        try:
            write_held(temp, text)
            if held:
                try:
                    held_retry(lambda: os.replace(temp, self._stop_flag))
                except PermissionError:


                    if getattr(_ONE_TRY, "on", False):
                        raise
                else:

                    for path in earlier:
                        if path != self._stop_flag:
                            with contextlib.suppress(OSError):
                                path.unlink()
                    return
            self._pending.mkdir(exist_ok=True)
            os.replace(temp, self._pending / os.urandom(16).hex())
        finally:
            with contextlib.suppress(OSError):
                temp.unlink()

    def _requests(self) -> _Requests:
        """Read pending files before the main file, in the order they are consolidated."""
        try:
            pending = tuple(
                self._pending / name
                for name in os.listdir(self._pending)
                if re.fullmatch("[0-9a-f]{32}", name)
            )
        except FileNotFoundError:
            pending = ()
        except OSError:
            return _Requests(AT_ONCE, True, ())
        gentle, immediate = [], []
        uncounted = False
        for path in (*pending, self._stop_flag):
            try:
                text = path.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                continue
            except (OSError, ValueError):



                return _Requests(AT_ONCE, True, pending)
            if text and text.splitlines()[0].strip() == AT_ONCE:
                immediate.append(path)
            else:
                gentle.append(path)
            uncounted |= UNCOUNTED in text.split()
        kind = AT_ONCE if immediate else "clean" if gentle else None

        return _Requests(kind, uncounted, (*gentle, *immediate))

    def stop_uncounted(self) -> bool:
        """Whether any stop request was uncounted or could not be read."""
        return self._requests().uncounted

    def count_stop(self) -> bool:
        """Count a stop without asking a running harness for one: a start that began before it
        is refused, and one that begins later is not. Returns whether it was counted."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with _count_lock(self.dir / GENERATION_LOCK):
            return self._bump_retrying()

    def _bump_retrying(self) -> bool:

        try:
            self.bump()
            return True
        except OSError:
            return False

    def stop_request(self) -> Optional[str]:
        """None when no stop is asked for; otherwise "clean", or "now" for at once."""
        return self._requests().kind








    def generation(self) -> Optional[str]:
        """The stop generation now ("0" before the first stop), or None when it cannot be
        read (then nothing that would un-stop the model goes ahead)."""
        return read_generation(self.dir / GENERATION_FILE)

    def bump(self) -> str:
        """Count a stop: the new generation (a number and a random part, so two counts that
        race are never taken for one). The caller makes the bounded lock attempt."""
        self.dir.mkdir(parents=True, exist_ok=True)
        return _advance_generation(self.dir / GENERATION_FILE)

    def stopped_since(self, began: Optional[str]) -> bool:
        """Whether a stop was made since a start read the generation `began` (also when
        either cannot be read)."""
        now = self.generation()
        return began is None or now is None or now != began

    def take_back_stop_request(self, began: Optional[str]) -> bool:
        """A start takes back a stop request made before it began (the generation it read
        first, `began`), never one made since: then the generation has moved on, the
        request stands, and the start does not go on. Never while an emergency stop is in
        force (its request stands until `resume`). Under the generation's lock, so a stop
        counted after the look has its request written after it is taken back. True if a
        request was taken back (`take_back_why` says why not)."""
        return self.take_back_why(began) == "taken back"

    def take_back_why(self, began: Optional[str]) -> str:
        """`take_back_stop_request`, with its outcome: "taken back", "none" (there was no
        request), "stands" (a stop made since the start began, an emergency stop, an
        uncounted request, or the lock not had), or "held" (another program held the file
        open past the retries: the request STANDS). A file held for a moment is tried again,
        and before EACH try the stop count and the emergency mark are looked at again, so a
        stop made meanwhile always wins."""
        with file_lock(self.dir / GENERATION_LOCK, GENERATION_LOCK_SECONDS) as held:
            if not held:
                return "stands"
            for _ in range(TAKE_BACK_TRIES):
                requests = self._requests()
                if self.emergency() or self.stopped_since(began) or requests.uncounted:
                    return "stands"
                if requests.kind is None:
                    return "none"
                try:
                    self._remove_requests(requests)
                except OSError:
                    time.sleep(0.05)
                    continue
                if self.stopped_since(began) or self.stop_request() or self.emergency():
                    return "stands"
                return "taken back"
            return "held"

    @staticmethod
    def _remove_requests(requests: _Requests) -> None:
        for path in requests.files:
            path.unlink(missing_ok=True)

    def clear_stop_request(self) -> bool:
        """Clear readable counted requests, retaining any newer concurrent requests."""
        with file_lock(self.dir / GENERATION_LOCK, GENERATION_LOCK_SECONDS) as held:
            if not held:
                return False
            requests = self._requests()
            if requests.uncounted:
                return False
            try:
                held_retry(lambda: self._remove_requests(requests))
            except OSError:
                return False
            return self.stop_request() is None




    def mark_emergency(self, text: str) -> bool:
        """Write the emergency mark, the stop counted first. Returns whether it was
        counted: if not, the mark says so (UNCOUNTED), and `power.resume` never undoes it."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with _count_lock(self.dir / GENERATION_LOCK):
            counted = self._bump_retrying()
        write_held(self.dir / EMERGENCY_FILE,
                   text if counted else text.rstrip("\n") + f"\n{UNCOUNTED}\n")
        return counted

    def emergency(self) -> Optional[str]:
        """The emergency stop's line while one is in force, else None. (Its first line:
        a second one, if any, is the stop's own id, `emergency_mark`.)"""
        try:
            text = (self.dir / EMERGENCY_FILE).read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return "yes"
        return text.splitlines()[0].strip() if text else "yes"

    def emergency_mark(self) -> Optional[str]:
        """The emergency mark exactly as written (with the id of the stop that wrote it),
        None when there is none, "" when it cannot be read: which stop's mark it is, for
        `power.resume` (it undoes a stop only while that stop's mark is unchanged)."""
        try:
            return (self.dir / EMERGENCY_FILE).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return ""

    def clear_emergency(self) -> bool:
        """The emergency mark removed; False when it is held by another program past the
        retries: then the emergency stop STAYS in force."""
        return remove_held(self.dir / EMERGENCY_FILE)


def read_generation(path: Path) -> Optional[str]:
    """A stop generation file's value: "0" when there is none, None when it cannot be read."""
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return "0"
    except (OSError, ValueError):
        return None
    return text or None


def bump_generation(path: Path, lock: Path) -> str:
    """Count a stop in a generation file, under its lock (waited for at most
    GENERATION_LOCK_SECONDS, FIRST_PASS_LOCK_SECONDS in the emergency stop's first pass at its
    marks; then counted all the same: the random part still makes the new value one no start
    has read)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _count_lock(lock):
        return _advance_generation(path)


def _count_lock(lock: Path):
    wait = FIRST_PASS_LOCK_SECONDS if getattr(_ONE_TRY, "on", False) else GENERATION_LOCK_SECONDS
    return file_lock(lock, wait)


def _advance_generation(path: Path) -> str:
    try:
        now = held_retry(lambda: path.read_text(encoding="utf-8").strip()) or None
    except FileNotFoundError:
        now = "0"
    except (OSError, ValueError):
        now = None
    try:

        number = str(int((now or "0").split("-", 1)[0]) + 1)
    except ValueError:
        number = "1"
    new = f"{number}-{os.urandom(4).hex()}"
    write_held(path, new)
    return new


@contextlib.contextmanager
def file_lock(path: Path, seconds: float):
    """A lock on a small file, waited for at most `seconds`; yields whether it was had (a
    process that ends lets go of it at once). A lock file that cannot be made: not had."""
    fd = None
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT)
    except OSError:
        fd = None
    held = False
    deadline = time.monotonic() + seconds
    while fd is not None:
        try:
            if sys.platform == "win32":
                import msvcrt
                os.lseek(fd, 0, 0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held = True
            break
        except OSError:
            if time.monotonic() >= deadline:
                break
            time.sleep(0.02)
    try:
        yield held
    finally:
        if fd is not None:
            try:
                if held and sys.platform == "win32":
                    import msvcrt
                    os.lseek(fd, 0, 0)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            os.close(fd)


def rotate(path: Path, max_bytes: int) -> None:
    """Move a log past `max_bytes` to <name>.1 (replacing the older one), so a
    host log never grows without bound. A file held open elsewhere stays."""
    try:
        if path.stat().st_size > max_bytes:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def log_time() -> str:
    """The local time of a line in a host log or on the console."""
    return time.strftime("%Y-%m-%d %H:%M:%S")


LOG_DETAIL_MARK = "    | "


def host_log(path: Path, text: str, max_bytes: int = DEFAULT_LOG_MAX_BYTES,
             detail: Optional[str] = None) -> None:
    """A line in the harness's own log on the host: the details behind a plain
    fact in the model's archive (a host path, a program's error text). Never shown to the model.
    The text is kept to one line (`one_log_line`). `detail` (a traceback) follows on lines
    of its own, each escaped the same way and marked with LOG_DETAIL_MARK, so none of them
    can pass for an entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rotate(path, max_bytes)
    more = "".join(f"{LOG_DETAIL_MARK}{one_log_line(line)}\n"
                   for line in (detail or "").rstrip("\n").split("\n")) if detail else ""
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{log_time()}  {one_log_line(text)}\n{more}")


def write_alert(data_dir: Path, text: str) -> Path:
    """Add a line to ALERT.txt, for the owner. Lines are kept until the owner
    clears a stop (`--clear-alert`, `clear_alerts`), so no alert hides an earlier one. The text
    is kept to one line (`one_log_line`)."""
    path = Path(data_dir) / ALERT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with _ALERT_LOCK, open(path, "a", encoding="utf-8") as f:
        f.write(f"{log_time()}  {one_log_line(text)}\n")
    return path


class AlertSnapshot(NamedTuple):
    file: os.stat_result
    lines: bytes

    def matches(self, current: os.stat_result) -> bool:
        return (
            os.path.samestat(self.file, current)
            and self.file.st_mtime_ns == current.st_mtime_ns
            and len(self.lines) == current.st_size
        )


def alert_snapshot(data_dir: Path) -> AlertSnapshot | None:
    """Only complete alert lines from an identifiable file small enough to clear."""
    try:
        path = Path(data_dir) / ALERT_FILE
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or not info.st_ino
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not 0 < info.st_size <= ALERT_CLEAR_BYTES
        ):
            return None
        with path.open("rb") as stream:
            lines = stream.read(info.st_size + 1)
            result = AlertSnapshot(info, lines)
            if (
                len(lines) == info.st_size
                and lines.endswith(b"\n")
                and result.matches(os.fstat(stream.fileno()))
            ):
                return result
    except (OSError, MemoryError):
        pass
    return None


def clear_alerts(data_dir: Path, old: AlertSnapshot | None) -> None:
    """Remove only the known prefix of the same alert file. Keep it all on uncertainty."""
    if old is None:
        return
    created = False
    try:
        current = alert_snapshot(data_dir)
        if (
            current is None
            or not os.path.samestat(old.file, current.file)
            or not current.lines.startswith(old.lines)
        ):
            return
        path = Path(data_dir) / ALERT_FILE
        rest = path.with_name(ALERT_FILE + ".new")
        if len(current.lines) > len(old.lines):
            with rest.open("xb") as stream:
                created = True
                stream.write(memoryview(current.lines)[len(old.lines) :])


        with _ALERT_LOCK:
            if not current.matches(path.lstat()):
                return
            if created:
                os.replace(rest, path)
                created = False
            else:
                path.unlink()
    except (OSError, MemoryError):
        pass
    finally:
        if created:
            with contextlib.suppress(OSError, MemoryError):
                rest.unlink(missing_ok=True)


def for_terminal(text: str) -> str:
    """Text safe to print on the owner's terminal: control characters other than
    new line and tab are shown as \\xNN instead of acting, U+2028 and U+2029 as \\uXXXX."""
    return _CONTROL.sub(_code, text)


def owner_log(path: Path, action: str, **detail) -> None:
    """The owner's private record of anything the owner did to the life by hand
    (a restored notes version, an edit). Kept on the host, never shown to the agent."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "action": action, **detail},
                           ensure_ascii=False) + "\n")
