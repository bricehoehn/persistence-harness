"""One engine program for runs that work at the same time (Windows).

own_engine starts an engine inside a named job, which Windows ends with its last handle. A second
run with exactly the same engine opens that job in place of starting the program again. So every
run that uses the engine holds the job open, and none of them owns it: a run that stops, or ends
in whatever way, only lets go, and the last one takes the engine with it.

Beside the engines' own files (own_engine.home), for each engine:

    <digest>.use          the engine that runs: its process, port, job and key, protected
    <digest>.turn         held while a run starts it, joins it, or leaves it
    <digest>.<pid>.user   held by the harness of a run for as long as it uses it
    <digest>.<pid>.ready  there while the engine has answered that harness
    <digest>.log          what the engine wrote, which belongs to no single run

What is not certain is never joined: the record, the live process, its job and its port must agree."""

import contextlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import power
from .windows_secret import protect, unprotect

_DIGEST = re.compile("[0-9a-f]{64}")
_KINDS = {
    "digest": str,
    "pid": int,
    "created": int,
    "began": float,
    "program": str,
    "port": int,
    "job": str,
    "key": str,
}


class Unclear(OSError):
    """What runs could not be told from the record."""


@contextlib.contextmanager
def reply_turn(settings, stopping, waiting=None):
    """A pair in turn mode shares one generation, never a request body or a history.

    The next caller holds the entrance while waiting for the current reply. The one finishing
    cannot jump back in ahead of it. Both locks belong to the OS and expire on process exit.
    """
    if settings.together is not False:
        yield False
        return

    from . import endpoint, peers
    from .stops import StopRequested

    # Local endpoints are loopback only. Use the port, including for localhost aliases.
    port = "cloud" if settings.cloud else endpoint.origin(settings.server_url).rsplit(":", 1)[1]
    folder = peers.home()
    waited = False

    def acquire(which):
        nonlocal waited
        while not stopping():
            try:
                fd = power._lock_one(folder / f"reply-{port}.{which}", time.monotonic() + 0.1)
            except OSError as error:
                raise Unclear(f"Cannot wait for a turn at this server: {error}") from error
            if fd is not None:
                return fd
            if not waited and waiting:
                waiting()
            waited = True
        raise StopRequested()

    entry = acquire("next")
    try:
        active = acquire("active")
    finally:
        power._unlock_one(entry)
    try:
        if stopping():
            raise StopRequested()
        yield waited
    finally:
        power._unlock_one(active)


class Shared:
    """The use of one engine by one harness."""

    def __init__(self, home: Path, digest: str):
        if not _DIGEST.fullmatch(digest):
            raise ValueError("Not an engine's digest.")
        self.home, self.digest = home, digest
        self._mine: int | None = None
        self._file = home / f"{digest}.{os.getpid()}.user"
        self._answered = self._file.with_suffix(".ready")

    @property
    def record(self) -> Path:
        return self.home / f"{self.digest}.use"

    @property
    def log(self) -> Path:
        return self.home / f"{self.digest}.log"

    @contextlib.contextmanager
    def turn(self, seconds: float):
        """Whether it was had. Nobody starts, joins or leaves this engine meanwhile."""
        fd = None
        with contextlib.suppress(OSError):
            fd = power._lock_one(self.home / f"{self.digest}.turn", time.monotonic() + seconds)
        try:
            yield fd is not None
        finally:
            if fd is not None:
                power._unlock_one(fd)

    def running(self) -> dict | None:
        """The engine that the record names, when it is that very process. None: no engine runs.
        The caller has the turn. Unclear when the record cannot be read."""
        try:
            found = json.loads(unprotect(self.record.read_bytes()))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise Unclear("The record of the engine that runs could not be read.") from None
        if not isinstance(found, dict) or {k: type(v) for k, v in found.items()} != _KINDS:
            raise Unclear("The record of the engine that runs could not be read.")
        if found["digest"] != self.digest:
            raise Unclear("The record of the engine that runs is another engine's.")
        same = power.is_ours(found["pid"], found["created"], [found["program"]])
        return found if same else None

    def write(self, **found) -> None:
        new = self.record.with_suffix(".use.new")
        new.write_bytes(protect(json.dumps({"digest": self.digest, **found}).encode()))
        os.replace(new, self.record)

    def use(self) -> None:
        """This harness uses the engine from now on. The caller has the turn."""
        if self._mine is None:
            self._mine = power._lock_one(self._file, time.monotonic())
        if self._mine is None:
            raise OSError("The use of the engine could not be recorded.")
        self._answered.unlink(missing_ok=True)

    def answered(self) -> None:
        self._answered.touch()

    def leave(self) -> None:
        if self._mine is not None:
            with contextlib.suppress(OSError):
                self._answered.unlink(missing_ok=True)
            power._unlock_one(self._mine)
            self._mine = None
            with contextlib.suppress(OSError):
                self._file.unlink()

    def others(self, *, but: int | None = None, answered: bool = False) -> bool:
        """Whether a harness other than process `but` (this one) uses it, or, when `answered`, one
        that the engine has answered. One that has ended has let go of its file. The caller has the
        turn. OSError when it cannot be told."""
        mine = self.home / f"{self.digest}.{but or os.getpid()}.user"
        held = [path for path in self._files() if path != mine and _held(path)]
        return any(not answered or _there(path.with_suffix(".ready")) for path in held)

    def _files(self) -> list[Path]:
        """(Path.glob would leave out a folder that cannot be read.)"""
        try:
            names = os.listdir(self.home)
        except FileNotFoundError:
            return []
        start = f"{self.digest}."
        return [self.home / one for one in sorted(names) if one.startswith(start) and one.endswith(".user")]


def _there(path: Path) -> bool:
    try:
        path.stat()
    except FileNotFoundError:
        return False
    return True


def _held(path: Path) -> bool:
    fd = power._lock_one(path, time.monotonic())
    if fd is None:
        return True
    power._unlock_one(fd)
    for left in (path.with_suffix(".ready"), path):
        with contextlib.suppress(OSError):
            left.unlink()
    return False


@contextlib.contextmanager
def ending(home: Path, record: dict):
    """Around the end of the engine that a stopped run has recorded. Yields whether another run
    uses it, so that it is not this stop's to end, or None when that cannot be told. Only the files
    that the harnesses hold say so, whatever became of the engine's record. Nothing is lost by
    leaving it: with nobody left who holds its job, Windows has ended it already."""
    digest = record.get("shared")
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        yield False if "shared" not in record else None
        return
    shared = Shared(home, digest)
    with shared.turn(power.END_WAIT_SECONDS) as held:
        used, by = None, record.get("by")
        with contextlib.suppress(OSError):
            used = shared.others(but=by if type(by) is int else -1) if held else None
        yield used


class Joined:
    """An engine another harness has started, as a program of this one's: the few things of
    subprocess.Popen that a server asks of its process."""

    stdin = None

    def __init__(self, pid: int, job):
        import _winapi

        self.pid, self._harness_job, self.returncode = pid, job, None
        rights = 0x00100000 | 0x1000 | 0x0001
        self._handle = subprocess.Handle(_winapi.OpenProcess(rights, False, pid))

    def wait(self, timeout: float | None = None) -> int:
        import _winapi

        if self.returncode is None:
            limit = _winapi.INFINITE if timeout is None else max(0, int(timeout * 1000))
            if _winapi.WaitForSingleObject(self._handle, limit) == _winapi.WAIT_TIMEOUT:
                raise subprocess.TimeoutExpired(f"process {self.pid}", timeout)
            self.returncode = _winapi.GetExitCodeProcess(self._handle)
        return self.returncode

    def poll(self) -> int | None:
        try:
            return self.wait(0)
        except subprocess.TimeoutExpired:
            return None

    def send_signal(self, _signal) -> None:
        raise OSError("It has a console of its own.")

    def kill(self) -> None:
        import _winapi

        with contextlib.suppress(PermissionError):
            _winapi.TerminateProcess(self._handle, 1)


def join(found: dict) -> Joined | None:
    """Its job is held open by this harness too. None: the process is not in that job any more."""
    from .server import _KillOnClose
    from .world import shell

    job = _KillOnClose(found["job"])
    try:
        proc = Joined(found["pid"], job)
        if proc.poll() is None and proc.pid in (shell.job_processes(proc) or ()):
            with shell._JOBS_LOCK:
                shell._JOBS.append(job)
            return proc
    except OSError:
        pass
    with shell._JOBS_LOCK:
        shell._close_job(job)
    return None


def let_go(proc) -> None:
    """This harness's handle of the job is closed. Whoever closes the last one ends what is in it."""
    from .world import shell

    with shell._JOBS_LOCK:
        job = getattr(proc, "_harness_job", None)
        if job is not None and job.handle:
            if job in shell._JOBS:
                shell._JOBS.remove(job)
            shell._close_job(job)
    if proc.returncode is None:
        proc.returncode = 0
