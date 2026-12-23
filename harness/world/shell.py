"""Run one shell command and bring back what it printed."""
from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Protocol

from ..config import WINDOWS_SSH
from ..text import one_line
from .runs import MARK, Ledger, end_script, read_ended

MAX_BYTES = 2_000_000
CONNECT_TIMEOUT = 10
KILL_AFTER = 5
TIMEOUT_CODES = (124, 137)
SSH_FAILURE = 255


END_BATCH = 256
TIMEOUT_UNKNOWN = "whether the time limit stopped the command is unknown"
WAIT_SLICE = 0.1


SSH_PROGRAM = str(WINDOWS_SSH) if sys.platform == "win32" else "ssh"





COMMAND_LINE_MAX = 32_766













PLAIN_BASH = ("/usr/bin/env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "
              "LC_ALL=C.UTF-8 /bin/bash --noprofile --norc -c")







SUDO = "/usr/bin/sudo"
EMPTIED = ("/usr/bin/env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "
           "LC_ALL=C.UTF-8")
CLEAN_BASH = "/bin/bash --noprofile --norc -c"

OWN = "own"
ROOT = "root"
AS = "as"




MODEL_UMASK = "0002"











RELAY_DIR = "/tmp/shell-output"
RELAY_CAP = 1_000_000
RELAY_MAX_ENTRIES = 100
RELAY_WAIT = 0.3
RELAY_PERL = "/usr/bin/perl"




_RELAY_END = rb" (25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9]) ([cfn])\n\Z"

























RELAY = r"""use strict;use Fcntl;$SIG{PIPE}="IGNORE";$SIG{HUP}="IGNORE";
my($e,$path,$cap,$max,$wait)=@ARGV;binmode STDIN;binmode STDOUT;my $live=1;
sub out{my $d=shift;while($live&&length $d){my $w=syswrite(STDOUT,$d);if(!defined $w){next if $!{EINTR};$live=0;return}substr($d,0,$w,"")}}
sub get{while(1){my $n=sysread(STDIN,my $c,65536);return $c if defined $n&&$n>0;return undef if defined $n;next if $!{EINTR};return undef}}
my($buf,$x,$code,$rest)=("");
while(1){my $c=get();last unless defined $c;$buf.=$c;if($buf=~s/\A([0-9]{1,10}(?:-[0-9]{1,10}){3})\n//){$x=$1;last}last if length $buf>48||$buf!~/\A[0-9-]*\z/}
if(!defined $x){out($buf);while(defined(my $c=get())){out($c);exit 0 unless $live}exit 0}
sub part{my $b=shift;my $k=length($x)+4;$k=length $b if length $b<$k;for(;$k>0;$k--){my $s=substr($b,-$k);return $k if index("$x ",$s)==0||$s=~/\A\Q$x\E [0-9]{1,3}\z/}return 0}
my @st=stat(STDOUT);my $fifo=@st&&-p _;
while(1){if(length $buf){if($buf=~/\Q$x\E ([0-9]{1,3})\n/){$code=$1;out(substr($buf,0,$-[0]));$rest=substr($buf,$+[0]);last}
my $k=part($buf);out(substr($buf,0,length($buf)-$k,""));exit 0 unless $live}
my $rin="";vec($rin,fileno(STDIN),1)=1;vec($rin,fileno(STDOUT),1)=1 if $fifo;
my $n=select(my $rout=$rin,undef,undef,undef);if($n<0){next if $!{EINTR};last}
exit 0 if $fifo&&vec($rout,fileno(STDOUT),1);next unless vec($rout,fileno(STDIN),1);
my $c=get();last unless defined $c;$buf.=$c}
if(!defined $code){out($buf);exit 0}
exit 0 unless $live;
my $held=length($rest)>0;
if(!$held){my $r="";vec($r,fileno(STDIN),1)=1;my $n=select(my $rr=$r,undef,undef,$wait);
if($n>0){my $c=get();if(defined $c){$rest=$c;$held=1}}else{$held=1}}
if(!$held){out("$e $code c\n");exit 0}
my($fh,$v)=(undef,"n");(my $dir=$path)=~s{/[^/]*\z}{};mkdir $dir,0700;
if(opendir(my $dh,$dir)){my $k=grep{!/\A\.\.?\z/}readdir $dh;closedir $dh;
if($k<$max&&sysopen(my $f,$path,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600)){binmode $f;($fh,$v)=($f,"f")}}
out("$e $code $v\n");
if(!$live){if(defined $fh){my @a=stat($fh);my @b=lstat($path);close $fh;unlink $path if @a&&@b&&$a[0]==$b[0]&&$a[1]==$b[1]&&-f _&&-z _}exit 0}
open(STDOUT,">","/dev/null");open(STDERR,">","/dev/null");
my($kept,$c)=(0,$rest);
while(1){while(defined $fh&&length $c&&$kept<$cap){my $w=syswrite($fh,$c,$cap-$kept);if(!defined $w){next if $!{EINTR};$cap=$kept;last}$kept+=$w;substr($c,0,$w,"")}
$c=get();last unless defined $c}
if(defined $fh){my @a=stat($fh);my @b=lstat($path);close $fh;unlink $path if @a&&@b&&$a[0]==$b[0]&&$a[1]==$b[1]&&-f _&&-z _}
exit 0;
"""


def relay_wrapper(mark: bool, perl: str = RELAY_PERL) -> str:
    """The far side's wrapper for a call with the relay (`remote_command`'s `relay`): run with
    /bin/bash (it reads no startup file of its own; the command's `bash -lc` reads the model's, as
    before), with the arguments ENDS SECONDS TOKEN COMMAND RELAY PATH CAP MAX WAIT. It makes the
    mark's token X from $SRANDOM (bash 5.1 on). Without an executable `perl` or $SRANDOM, or if
    the relay cannot be given X, it runs the command exactly as before. Otherwise the relay reads
    the pipe on its file descriptor 3 (in the wrapper's process group, not in `timeout`'s, so
    neither the time limit nor the cut of a stop ends it: it only reads); X goes first; the
    command's output and errors go into that pipe, joined in the order written as before, and
    the command does not get the descriptor itself (a daemon that closes its output does not
    hold the pipe through it) and keeps SIGPIPE's default; the wrapper's own notes about the
    command (bash's "Killed" line) go nowhere. Once `timeout` has returned, the end mark
    `X <code>` goes into the same pipe, after every byte the command wrote, with SIGPIPE ignored
    (a relay gone cannot turn the exit code into 141). The exit code is the command's own, as
    before."""
    run = (f'{MARK}=$t timeout -k {KILL_AFTER} "$n" env -u {MARK} bash -lc "$c"' if mark
           else f'timeout -k {KILL_AFTER} "$n" bash -lc "$c"')
    p = shlex.quote(perl)
    return (f'e=$1 n=$2 t=$3 c=$4 r=$5 p=$6 k=$7 m=$8 w=$9\n'
            f'x=$SRANDOM-$SRANDOM-$SRANDOM-$SRANDOM\n'
            f'if [ -x {p} ] && [ ${{#x}} -gt 3 ]; then\n'
            f'exec 3> >(exec /usr/bin/env -i {p} -e "$r" "$e" "$p" "$k" "$m" "$w")\n'
            f'trap "" PIPE\n'
            f'if printf "%s\\n" "$x" >&3 2>/dev/null; then\n'
            f'trap - PIPE\n'
            f'{{ {run} >&3 2>&3 3>&-; }} 2>/dev/null\n'
            f's=$?\n'
            f'trap "" PIPE\n'
            f'printf "%s %s\\n" "$x" "$s" >&3 2>/dev/null\n'
            f'exec 3>&-\n'
            f'exit $s\n'
            f'fi\n'
            f'trap - PIPE\n'
            f'exec 3>&-\n'
            f'fi\n'
            f'{run} 2>&1\n')


def relay_name() -> str:
    """A new file name for what a call's output gets after its command ended: chosen here,
    never read back from the model's machine."""
    return f"{secrets.token_hex(6)}.txt"

_HOST = re.compile(r"[A-Za-z0-9_.:%\[\]][A-Za-z0-9_.:%\[\]-]*")
_USER = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*")


@dataclass
class ShellResult:
    output: str
    exit_code: Optional[int]
    timed_out: bool
    dropped_bytes: int = 0


    held_open: bool = False





    relayed: Optional[str] = None
    relay_path: Optional[str] = None
    timeout_unknown: bool = False

    output_incomplete: bool = False

    output_sha256: str | None = None


class CommandUnconfirmed(RuntimeError):
    """The result cannot be used as a completed command or watch sample."""


class MachineUnreachable(Exception):
    """The machine could not be reached, so the command was not run. The
    message says why, in plain words."""


class CommandTooLong(OSError):
    """The command line that would carry a command to the model's machine is longer than
    COMMAND_LINE_MAX, so nothing was started (an OSError, as Windows' own refusal of such a
    line was before: a caller that is not told apart keeps what it did). `length`: that line's
    length. `share` and `room` (`measure`), where the caller knows which of the line's
    characters are the model's: what the model's value takes of the line, and the most it may."""

    def __init__(self, length: int, share: Optional[int] = None, room: Optional[int] = None):
        super().__init__(f"the command line would hold {length:,} characters; a program can be "
                         f"started with at most {COMMAND_LINE_MAX:,}")
        self.length, self.share, self.room = length, share, room


def line_units(argv: list[str]) -> int:
    """The length of the command line Windows is given for `argv` (subprocess.list2cmdline), as
    CreateProcessW counts it: in UTF-16 units, so a character beyond U+FFFF counts as two (a lone
    half of a pair, as one)."""
    return len(subprocess.list2cmdline(argv).encode("utf-16-le", "surrogatepass")) // 2


def measure(length_of: Callable[[str], int], value: str) -> tuple[int, int]:
    """(share, room) of `value` in a command line whose whole length `length_of(value)` gives:
    what `value` takes of it as sent (quoting included), and the most it may take
    (COMMAND_LINE_MAX less the rest of the line). share > room exactly when the line is too
    long. The rest of the line is measured with one character in place of `value`, one that
    shlex quotes or leaves bare as it does `value` (so the quotes around it count as the rest)."""
    one = "x" if shlex.quote(value) == value else " "
    rest = length_of(one) - 1
    return length_of(value) - rest, COMMAND_LINE_MAX - rest


class Cancelled(Exception):
    """A run was called off before launch or while it ran."""


class _NotStarted(Cancelled):
    """Cancellation before the program was let run. No remote cleanup is needed."""


class WatchCancel(threading.Event):
    """Stop signal with a separate disk check used only before a watch starts."""

    def __init__(self, disk_held: Callable[[], bool]):
        super().__init__()
        self.disk_held = disk_held


@dataclass
class _CleanupCancel:
    """The worker also observes its caller's deadline if the caller is delayed."""

    event: threading.Event
    deadline: float
    give_up: Callable[[], bool] | None

    def is_set(self) -> bool:
        if self.event.is_set() or time.monotonic() >= self.deadline:
            return True
        if self.give_up is not None and _asks(self.give_up):
            self.event.set()
        return self.event.is_set() or time.monotonic() >= self.deadline

    def wait(self, timeout: float) -> bool:
        self.event.wait(min(timeout, max(0, self.deadline - time.monotonic())))
        return self.is_set()


def _before_launch(cancel: threading.Event | _CleanupCancel | None) -> None:
    if cancel is not None and cancel.is_set():
        raise _NotStarted()
    if isinstance(cancel, WatchCancel) and (cancel.disk_held() or cancel.is_set()):
        raise _NotStarted()


class Shell(Protocol):
    def run(self, command: str, timeout: float, login: bool = True) -> ShellResult:
        """Run one command. `login` False: one of the harness's own commands, the command
        itself in a bash that reads no startup file (on the model's machine: with the
        harness's own account where there is one, SshShell.own_command; without it the
        model's login shell still runs before it). (SshShell also takes `cancel`, an event
        that ends the run at once once it is set: watches.py; and `own`.)"""
        ...


def as_own(shell) -> dict:
    """The keyword for `shell.run` that asks for a command of the harness's that acts for nobody's
    account to be run as the harness's own account (SshShell `own`), for a shell that takes it;
    {} for any other (the tests' stand-ins, a life begun before: as before)."""
    return {"own": True} if getattr(shell, "takes_own", False) else {}


def _start_command(argv, cancel, **popen):
    _before_launch(cancel)
    try:
        return start_tied(argv, cancel=cancel, **popen)
    except OSError as e:
        e.not_started = True
        raise


@dataclass(frozen=True)
class _WatchFrame:
    greeting: bytes
    ends: bytes | None


class _Capture:
    """Bounded prefix, relay trailer and optional digest of the bytes between frames."""

    def __init__(self, limit: int, ends: bytes | _WatchFrame | None):
        self.limit = limit
        self.kept = bytearray()
        self.total = 0
        self.lock = threading.Lock()
        self.greeting = None
        if isinstance(ends, _WatchFrame):
            self.greeting, ends = ends.greeting, ends.ends
        self.end_line = re.compile(re.escape(ends) + _RELAY_END) if ends else None
        self.tail_room = len(ends) + 8 if ends else 0
        self.tail = bytearray()
        self.digest = None
        self.pending = bytearray()
        self.eof = False

    def _hash_chunk(self, chunk: bytes) -> None:

        if self.digest is None:
            offset = self.total - len(chunk)
            start = max(0, offset + 1 - len(self.greeting))
            i = self.kept.find(self.greeting, start)
            if i < 0:
                return
            self.digest = hashlib.sha256()
            chunk = chunk[i + len(self.greeting) - offset :]

        if self.tail_room:
            self.pending.extend(chunk)
            count = len(self.pending) - self.tail_room
            if count > 0:
                self.digest.update(self.pending[:count])
                del self.pending[:count]
        else:
            self.digest.update(chunk)

    def drain(self, stream) -> None:
        try:
            while chunk := stream.read1(65536):
                with self.lock:
                    self.total += len(chunk)
                    self.kept.extend(chunk[: max(0, self.limit - len(self.kept))])
                    if self.tail_room:
                        self.tail.extend(chunk[-self.tail_room :])
                        del self.tail[: max(0, len(self.tail) - self.tail_room)]
                if self.greeting:
                    self._hash_chunk(chunk)
            self.eof = True
        except OSError:
            if not self.greeting:
                raise

    def _trailer(self):
        return self.end_line.search(bytes(self.tail)) if self.end_line is not None else None

    def partial(self, error: BaseException) -> None:
        with self.lock:
            error.output_so_far = bytes(self.kept)
            if found := self._trailer():
                error.relay_end = (int(found.group(1)), found.group(2).decode())

    def result(self, code: int | None, held_open: bool) -> ShellResult:
        with self.lock:
            out = bytes(self.kept)
            complete = code is not None and not held_open and self.eof
            relayed = None
            size = 0
            if complete and (found := self._trailer()):
                said = int(found.group(1))

                if said == code or (code == SSH_FAILURE and said != SSH_FAILURE):
                    size = found.end() - found.start()
                    out = out[: max(0, self.total - size)]
                    code, relayed = said, found.group(2).decode()
                elif self.digest is not None:

                    raise CommandUnconfirmed("the command's exit reports disagree")
            digest = None
            if complete and self.digest is not None:
                self.digest.update(self.pending[: len(self.pending) - size])
                digest = self.digest.hexdigest()
            return ShellResult(
                out.decode("utf-8", errors="replace"),
                code,
                code is None,
                self.total - size - len(out),
                held_open,
                relayed=relayed,
                output_sha256=digest,
                output_incomplete=bool(self.greeting and not self.eof),
            )


def _run(argv: list[str], cwd: Optional[Path], env: Optional[dict], timeout: float,
    max_bytes: int,
    cancel: threading.Event | None = None,
    ends: bytes | _WatchFrame | None = None,
) -> ShellResult:
    """Run a program until its output closes or the time is up. Keeps the first
    `max_bytes` of output and reads the rest away, so a talkative command still
    ends by itself. `cancel`: once set, the program is ended within a wait slice and
    Cancelled is raised (a run of the harness's own, called off by a stop).
    `ends` (Settings.shell_relay; SshShell.run's `relay`): the end token of the relay's end line.
    The last bytes of the output are kept whatever the cap; once the output has closed and the
    program has ended by itself, a line `<ends> <code> <c|f|n>` at the very end of the output is
    taken out of it (also from beyond the cap) and gives the result its exit code and `relayed`,
    if that code is the program's own exit code, or the program's is 255 (ssh's own, the
    connection lost after the line came). Anything else, a line elsewhere included, is output
    as before. Nothing about how long the run is waited for changes."""


    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32"
             else {"start_new_session": True})
    capture = _Capture(max_bytes, ends)
    proc: Optional[subprocess.Popen] = None
    code: Optional[int] = None
    try:
        proc = _start_command(
            argv,
            cancel,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **group,
        )
        deadline = time.monotonic() + timeout
        reader = threading.Thread(target=capture.drain, args=(proc.stdout,), daemon=True)
        reader.start()


        while reader.is_alive() and time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            reader.join(min(WAIT_SLICE, max(0.0, deadline - time.monotonic())))
        while code is None:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                code = proc.wait(min(WAIT_SLICE, max(0.0, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    break
    except BaseException as e:

        if proc is not None:
            _kill(proc)
            try:
                proc.wait(KILL_AFTER)
            except subprocess.TimeoutExpired:
                pass
        with suppress(Exception):


            capture.partial(e)
        raise
    timed_out = code is None
    held_open = not timed_out and reader.is_alive()
    if timed_out or held_open:
        _kill(proc)
        try:


            proc.wait(KILL_AFTER)
        except subprocess.TimeoutExpired:
            pass
        reader.join(2)
    return capture.result(code, held_open)


CREATE_SUSPENDED = 0x00000004


_JOBS: list = []
_JOBS_LOCK = threading.Lock()


def start_tied(
    argv: list[str],
    *,
    cancel: threading.Event | _CleanupCancel | None = None,
    job_name: str | None = None,
    **popen,
) -> subprocess.Popen:
    """Start a program tied to the harness: on Windows, the program, and everything it
    starts, is ended with the harness, whichever way the harness ends (ended by force too,
    as the emergency stop may do), through a kill-on-close job object of its own (as the
    model server is), which also lets `_kill` end all of it. A job of its own: a job shared
    by every program can come to refuse all of them after one odd program (WSL's bash.exe
    alias did that).
    The program is created INSIDE its job (`_InJob`: CreateProcess with the job in its
    attribute list), in one call: there is no moment at all in which it exists outside the
    job, so neither a forced end of the harness nor a stop at once can leave it behind.
    It is created suspended and let run just after (`_resume`), inside the job all along.
    (Before, it was created suspended and put in its job just after; a forced end of the
    harness in between left it suspended, outside any job, for good: the kill test's
    "watch" children found alive hours later.) An interrupt of the main thread (a stop at
    once) that lands while it starts ends it with its job. Should the job not be made or
    the program not be created in it, OSError is raised, as for a program that could not
    start; it is never started untied."""
    _before_launch(cancel)
    if sys.platform != "win32":
        return subprocess.Popen(argv, **popen)
    from ..server import _KillOnClose
    with _JOBS_LOCK:
        for done in [job for job in _JOBS if _running_in(job) == 0]:
            _JOBS.remove(done)
            _close_job(done)
        try:
            job = _KillOnClose(job_name) if job_name else _KillOnClose()
        except Exception as e:
            raise OSError(f"the program could not be tied to the harness ({e})") from None
    proc = None
    try:


        _before_launch(cancel)
        proc = _InJob(argv, job=job, **{**popen, "creationflags": popen.get("creationflags", 0)
                                        | CREATE_SUSPENDED})
        proc._harness_job = job


        with _JOBS_LOCK:
            _JOBS.append(job)


        if cancel is not None:
            proc._watch_cancel = cancel
        _before_launch(cancel)
        if not _resume(proc):
            raise OSError("the program could not be let run (NtResumeProcess failed)")
        return proc
    except BaseException:


        with _JOBS_LOCK:
            if job in _JOBS:
                _JOBS.remove(job)
            if job.handle:
                _job_api()[1].TerminateJobObject(job.handle, 1)
                _close_job(job)
        if proc is not None:
            _end(proc)
        raise


def _resume(proc: subprocess.Popen) -> bool:
    """Let a process created suspended run (all its threads: it has only its first).
    Whether that was done."""
    try:
        import ctypes
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
        ntdll.NtResumeProcess.restype = ctypes.c_long
        handle = ctypes.c_void_p(int(proc._handle))

        _before_launch(getattr(proc, "_watch_cancel", None))
        return ntdll.NtResumeProcess(handle) == 0
    except _NotStarted:
        raise
    except Exception:
        return False


def _end(proc: subprocess.Popen) -> None:
    """End a program just started and let go of its pipes."""
    _kill(proc)
    try:
        proc.wait(KILL_AFTER)
    except subprocess.TimeoutExpired:
        pass
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe is not None:
            pipe.close()


_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_ATTRIBUTE_HANDLE_LIST = 0x00020002
_ATTRIBUTE_JOB_LIST = 0x0002000D


def _environment_block(env: dict) -> str:
    """A Windows environment block (as _winapi.CreateProcess builds it)."""
    lines = []
    for key, value in sorted(env.items(), key=lambda kv: os.fsdecode(kv[0]).upper()):
        key, value = os.fsdecode(key), os.fsdecode(value)
        if not key or "=" in key[1:] or "\0" in key or "\0" in value:
            raise ValueError(f"not usable in an environment: {key!r}")
        lines.append(f"{key}={value}")
    return "\0".join(lines) + "\0\0"


if sys.platform == "win32":
    import _winapi

    class _InJob(subprocess.Popen):
        """subprocess.Popen whose process is created already inside a given job object
        (Popen(argv, job=..., ...)), through the attribute list of CreateProcessW. Everything
        else is as Popen does it on Windows (pipes, the handles a child may inherit, waits);
        `shell` and `startupinfo` are not taken (no caller uses them)."""

        def __init__(self, args, *, job, **kw):
            if kw.get("shell") or kw.get("startupinfo") is not None:
                raise ValueError("a program tied to the harness takes no shell or startupinfo")
            self._in_job = job
            super().__init__(args, **kw)

        def _execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env,
                           startupinfo, creationflags, shell, p2cread, p2cwrite, c2pread,
                           c2pwrite, errread, errwrite, *unused):
            import ctypes
            from ctypes import wintypes
            try:
                if not isinstance(args, str):
                    args = subprocess.list2cmdline([args] if isinstance(args, (bytes, os.PathLike))
                                                   else args)
                executable = os.fsdecode(executable) if executable is not None else None
                cwd = os.fsdecode(cwd) if cwd is not None else None
                sys.audit("subprocess.Popen", executable, args, cwd, env)

                class StartupInfoEx(ctypes.Structure):
                    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
                                ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                                ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
                                ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
                                ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
                                ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
                                ("lpAttributeList", ctypes.c_void_p)]

                class ProcessInformation(ctypes.Structure):
                    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.InitializeProcThreadAttributeList.argtypes = [
                    ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
                k32.UpdateProcThreadAttribute.argtypes = [
                    ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                    ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
                k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
                k32.CreateProcessW.argtypes = [
                    wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                    wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                    ctypes.c_void_p, ctypes.c_void_p]

                info = StartupInfoEx()
                info.cb = ctypes.sizeof(StartupInfoEx)
                handles: list[int] = []
                if -1 not in (p2cread, c2pwrite, errwrite):
                    info.dwFlags |= _winapi.STARTF_USESTDHANDLES
                    info.hStdInput, info.hStdOutput, info.hStdError = \
                        int(p2cread), int(c2pwrite), int(errwrite)
                    if close_fds:

                        handles = self._filter_handle_list([int(p2cread), int(c2pwrite),
                                                            int(errwrite)])
                        close_fds = not handles
                inherit = not close_fds
                count = 1 + bool(handles)
                size = ctypes.c_size_t(0)
                k32.InitializeProcThreadAttributeList(None, count, 0, ctypes.byref(size))
                attributes = ctypes.create_string_buffer(size.value)
                if not k32.InitializeProcThreadAttributeList(attributes, count, 0,
                                                             ctypes.byref(size)):
                    raise OSError(f"the program could not be tied to the harness "
                                  f"(InitializeProcThreadAttributeList: error "
                                  f"{ctypes.get_last_error()})")
                try:
                    jobs = (wintypes.HANDLE * 1)(self._in_job.handle)
                    if not k32.UpdateProcThreadAttribute(attributes, 0, _ATTRIBUTE_JOB_LIST, jobs,
                                                         ctypes.sizeof(jobs), None, None):
                        raise OSError(f"the program could not be tied to the harness "
                                      f"(UpdateProcThreadAttribute: error "
                                      f"{ctypes.get_last_error()})")
                    if handles:
                        inherited = (wintypes.HANDLE * len(handles))(*handles)
                        if not k32.UpdateProcThreadAttribute(attributes, 0, _ATTRIBUTE_HANDLE_LIST,
                                                             inherited, ctypes.sizeof(inherited),
                                                             None, None):
                            raise OSError(f"the program could not be started "
                                          f"(UpdateProcThreadAttribute: error "
                                          f"{ctypes.get_last_error()})")
                    info.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
                    flags = creationflags | _EXTENDED_STARTUPINFO_PRESENT
                    block = None
                    if env is not None:
                        flags |= _CREATE_UNICODE_ENVIRONMENT
                        block = ctypes.create_unicode_buffer(_environment_block(env))
                    line = ctypes.create_unicode_buffer(args)
                    got = ProcessInformation()
                    if not k32.CreateProcessW(executable, line, None, None, inherit, flags, block,
                                              cwd, ctypes.byref(info), ctypes.byref(got)):
                        error = ctypes.get_last_error()
                        raise OSError(None, ctypes.FormatError(error).strip(), executable or args,
                                      error)
                finally:
                    k32.DeleteProcThreadAttributeList(attributes)
            finally:

                self._close_pipe_fds(p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite)
            self._child_created = True
            self._handle = subprocess.Handle(got.hProcess)
            self.pid = got.dwProcessId
            _winapi.CloseHandle(got.hThread)


def _job_api():
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                   wintypes.DWORD, ctypes.c_void_p]
    return ctypes, kernel32


def _running_in(job) -> int:
    """How many processes still run in a job (1 if that cannot be told)."""
    ctypes, kernel32 = _job_api()

    class Accounting(ctypes.Structure):
        _fields_ = [("Times", ctypes.c_int64 * 4), ("TotalPageFaultCount", ctypes.c_uint32),
                    ("TotalProcesses", ctypes.c_uint32), ("ActiveProcesses", ctypes.c_uint32),
                    ("TotalTerminatedProcesses", ctypes.c_uint32)]
    info = Accounting()
    if not kernel32.QueryInformationJobObject(job.handle, 1, ctypes.byref(info),
                                              ctypes.sizeof(info), None):
        return 1
    return info.ActiveProcesses


def job_processes(proc: subprocess.Popen | None) -> list[int] | None:
    """The processes that still run in a tied program's job; None when that cannot be told. A job
    is let go of only once it is empty, so one let go of holds none."""
    import ctypes
    from ctypes import wintypes

    most = 1024

    class Listed(ctypes.Structure):
        _fields_ = [
            ("Assigned", wintypes.DWORD),
            ("InList", wintypes.DWORD),
            ("Ids", ctypes.c_size_t * most),
        ]

    found = Listed()
    with _JOBS_LOCK:
        job = getattr(proc, "_harness_job", None)
        if job is None or not job.handle:
            return []
        good = _job_api()[1].QueryInformationJobObject(
            job.handle, 3, ctypes.byref(found), ctypes.sizeof(found), None
        )
    if not good or found.Assigned > found.InList:
        return None
    return list(found.Ids[: found.InList])


def _close_job(job) -> None:
    """Let go of a job (kill-on-close: anything still in it ends). Under _JOBS_LOCK."""
    _job_api()[1].CloseHandle(job.handle)
    job.handle = None


def _kill(proc: subprocess.Popen) -> None:
    """Kill the program and everything it started."""
    if hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:



        with _JOBS_LOCK:
            job = getattr(proc, "_harness_job", None)
            if job is not None and job.handle and _job_api()[1].TerminateJobObject(job.handle, 1):
                return
        proc.kill()


def ssh_options(host: str, user: str, key_path: Path, port: int = 22,
                known_hosts: Optional[Path] = None, program: str = SSH_PROGRAM) -> list[str]:
    """The ssh command line up to and including the machine to reach. One key
    and nothing else can log in; nothing is forwarded; ssh never asks a question."""
    if not _HOST.fullmatch(host):
        raise ValueError(f"not a usable host name: {host!r}")
    if not _USER.fullmatch(user):
        raise ValueError(f"not a usable user name: {user!r}")
    if known_hosts is not None:
        if '"' in str(known_hosts) or "\n" in str(known_hosts):
            raise ValueError(f"not a usable known-hosts path: {str(known_hosts)!r}")
        checking = ["-o", "StrictHostKeyChecking=yes",
                    "-o", f'UserKnownHostsFile="{known_hosts}"',
                    "-o", "GlobalKnownHostsFile=none"]
    else:

        checking = ["-o", "StrictHostKeyChecking=accept-new"]
    return [str(program), "-F", "none", "-i", str(key_path), "-p", str(int(port)),
            "-o", "BatchMode=yes",
            "-o", "IdentitiesOnly=yes",
            "-o", "IdentityAgent=none",
            "-o", "PreferredAuthentications=publickey",
            "-o", "PasswordAuthentication=no",
            "-o", "KbdInteractiveAuthentication=no",
            "-o", "ForwardAgent=no",
            "-o", "ForwardX11=no",
            "-o", "ClearAllForwardings=yes",
            "-o", "RequestTTY=no",
            "-o", f"ConnectTimeout={CONNECT_TIMEOUT}",
            "-o", "LogLevel=ERROR",
            *checking,
            "--", f"{user}@{host}"]


def remote_command(command: str, timeout: float, token: str, login: bool = True,
                   mark: bool = False, relay: Optional[tuple[str, str]] = None,
                   perl: str = RELAY_PERL) -> str:
    """The single argument ssh hands to the far side. The far side first
    prints `token` on a line of its own, which shows the machine was reached
    before the command started. `timeout` stops the command there when the
    time is up; killing ssh here would leave it running. The two output streams
    are joined there, which keeps their order. Logged in as the model's account: sshd runs
    this through the model's login shell, bash, after the model's ~/.ssh/rc and ~/.bashrc
    (Debian's bash reads it for a command over ssh). With `login` False (the harness's own
    commands, only where there is no harness account of their own: `harness_command`) the
    command itself runs with absolute paths, an emptied environment and a bash that reads
    no startup file (PLAIN_BASH), but what ran before it could already watch or change it.
    `mark` (Settings.stop_cut_runs): the token is also put in the environment of `timeout`
    alone (runs.MARK), so a run cut off here can be found and ended there (world/runs.py):
    `env -u` takes it out again before the model's command starts, and the harness's own commands
    start from an emptied environment (`env -i`) anyway.
    `relay` (Settings.shell_relay; the model's own commands only): (end token, file path), both chosen
    here. After the token line, the model's login shell hands over (exec: the same process, the same
    environment) to /bin/bash running `relay_wrapper`, which runs the command as above with its
    output going through the relay (RELAY); `perl` is the relay's program there (a parameter
    for tests)."""
    seconds = max(1, math.ceil(timeout))
    if relay is not None:
        if not login:
            raise ValueError("the relay is only for the model's own commands (login)")
        ends, path = relay
        args = [ends, str(seconds), token, command, RELAY, path, str(RELAY_CAP),
                str(RELAY_MAX_ENTRIES), str(RELAY_WAIT)]
        return (f"echo {token}; exec /bin/bash --noprofile --norc -c "
                f"{shlex.quote(relay_wrapper(mark, perl))} bash "
                + " ".join(shlex.quote(a) for a in args))
    if login:
        if mark:
            return (f"echo {token}; {MARK}={token} timeout -k {KILL_AFTER} {seconds} "
                    f"env -u {MARK} bash -lc {shlex.quote(command)} 2>&1")
        return (f"echo {token}; timeout -k {KILL_AFTER} {seconds} bash -lc "
                f"{shlex.quote(command)} 2>&1")
    marked = f"{MARK}={token} " if mark else ""
    return (f"/bin/echo {token}; {marked}/usr/bin/timeout -k {KILL_AFTER} {seconds} {PLAIN_BASH} "
            f"{shlex.quote(command)} 2>&1")


def _limited(seconds: int, token: str, mark: bool) -> str:
    """The emptied environment and the time limit, by absolute paths, up to the program.
    `mark` (Settings.stop_cut_runs): the token is in the environment of `timeout` alone
    (runs.MARK; `timeout` heads its own process group there, as runs.end_script looks for),
    taken out again before the program starts."""
    if mark:
        return (f"{EMPTIED} {MARK}={token} /usr/bin/timeout -k {KILL_AFTER} {seconds} "
                f"/usr/bin/env -u {MARK}")
    return f"{EMPTIED} /usr/bin/timeout -k {KILL_AFTER} {seconds}"


def _as_model(command: str, seconds: int, token: str, mark: bool, user: str, sudo: str) -> str:
    """(dash, as the harness's account) Run `command` as the model's account `user` and leave
    its exit code in $s. sudo starts it with the emptied environment, its time limit there (so
    it is ended as the model's other runs are: by `timeout`, or by its group, runs.end_script),
    standard input /dev/null, its output and errors joined into a pipe that /bin/cat, of the
    harness's account, passes on to the connection. So no process of the model's account ever
    holds the connection's own pipes: none can be reopened through /proc/<pid>/fd to write into
    what comes after it, or to read the connection's standard input (the files round's program).
    /bin/cat has a time limit of its own, a little past the command's: a process of the model's
    account that keeps the inner pipe open (reopened through /proc) cannot hold what follows
    (the files round) past it. The exit code comes back through a pipe of its own (dash has no
    pipefail). The command starts with the model's login's file-mode mask (MODEL_UMASK), set by
    the clean bash itself before the command (sudo's own mask is at least 0022).
    What this does NOT keep from the model's account (no root needed): the command runs with its
    uid, so that account can signal it, trace it (where kernel.yama.ptrace_scope allows) and
    reopen its inner pipe to read it, add to it or hold it (holding it delays what follows by up
    to the command's limit plus KILL_AFTER); and every command line is in the process list."""
    if not _USER.fullmatch(user):
        raise ValueError(f"not a usable user name: {user!r}")
    return (f"exec 3>&1; s=$( {{ {{ {shlex.quote(sudo)} -n -u {user} "
            f"{_limited(seconds, token, mark)} {CLEAN_BASH} "
            f"{shlex.quote(f'umask {MODEL_UMASK}; {command}')} "
            f"</dev/null 2>&1 3>&- 4>&-; /bin/echo $? >&4; }} | /usr/bin/timeout -k {KILL_AFTER} "
            f"{seconds + KILL_AFTER} /bin/cat >&3 3>&- 4>&-; }} 4>&1 )")


def harness_command(command: str, timeout: float, token: str, how: str, user: str = "",
                    mark: bool = False, sudo: str = SUDO) -> str:
    """The single argument ssh hands to the far side when the harness logs in with its OWN
    account (Settings.vm_harness_user), whose login shell is /bin/sh (dash: it reads no startup
    file for a command; nothing of the model's account takes part). The far side first prints
    `token` on a line of its own (the machine was reached before the command started); the
    command's output and errors come joined, its exit code is the command's (124 or 137 when
    its time limit ended it), as with `remote_command`. `how`:
      OWN   as the harness's account itself;
      ROOT  as root, through sudo (the end of cut runs);
      AS    as the model's account `user`, through sudo (`_as_model`): its files.
    Every program by its absolute path, the environment emptied (EMPTIED), bash with no
    startup file. `sudo`: a parameter for tests."""
    seconds = max(1, math.ceil(timeout))
    limited = _limited(seconds, token, mark)
    if how == OWN:
        return f"/bin/echo {token}; exec {limited} {CLEAN_BASH} {shlex.quote(command)} 2>&1"
    if how == ROOT:
        return (f"/bin/echo {token}; exec {shlex.quote(sudo)} -n {limited} {CLEAN_BASH} "
                f"{shlex.quote(command)} 2>&1")
    if how == AS:
        return (f"/bin/echo {token}; {_as_model(command, seconds, token, mark, user, sudo)}; "
                f"exit ${{s:-1}}")
    raise ValueError(f"not a way to run a command: {how!r}")


def ride_command(look: str, timeout: float, token: str, user: str, python: str,
                 mark: bool = False, sudo: str = SUDO) -> str:
    """(The files record, harness/ownerview.Rider, with the harness's own account) The step's
    look, as the model's account (`_as_model`), then the round's program as root. The connection's
    standard input brings first a line with the split token, chosen on this PC and read here by
    dash before anything else runs: it is in no command line, environment or file, and no
    process of the model's account ever holds that input or the connection's output, so none can
    write a split line, or anything after it. After the look: `<split> <its exit code>`, then
    the round: python3 by its full path, -I -S, its program on the rest of standard input,
    started by sudo as root (with the emptied environment and its own time limit, the same as
    the look's), which itself takes the model's account's rights for all it reads
    (ownerview.ROUND, `AS`) and keeps root as its real user. With no split line (the input
    closed at once) the look's answer alone, as without a round."""
    seconds = max(1, math.ceil(timeout))
    return (f"/bin/echo {token}; IFS= read -r k || k=; "
            f"{_as_model(look, seconds, token, mark, user, sudo)}; "
            f"[ -n \"$k\" ] || exit ${{s:-1}}; /bin/echo \"$k ${{s:-1}}\"; "
            f"exec {shlex.quote(sudo)} -n {_limited(seconds, token, mark)} "
            f"{shlex.quote(python)} -I -S - 2>/dev/null")


class SshShell:
    """Runs commands inside the virtual machine through the system `ssh`.
    The host connects in with one key; the machine never connects out to the host."""


    takes_relay = True


    takes_own = True


    tool_cancel: threading.Event | None = None

    def __init__(self, host: str, user: str, key_path: Path, port: int = 22,
                 known_hosts: Optional[Path] = None, max_bytes: int = MAX_BYTES,
                 program: str = SSH_PROGRAM, mark: bool = False,
                 ledger: Optional[Ledger] = None, relay_dir: str = RELAY_DIR,
                 relay_perl: str = RELAY_PERL, own_user: Optional[str] = None,
                 own_key: Optional[Path] = None, sudo: str = SUDO):
        self._ssh = ssh_options(host, user, key_path, port, known_hosts, program)
        self.user = user




        if own_user and own_key is None:
            raise ValueError("the harness's own account needs a key of its own")
        self._own = (ssh_options(host, own_user, own_key, port, known_hosts, program)
                     if own_user else None)
        self.own_user = own_user or None
        self.sudo = sudo
        self.max_bytes = max_bytes



        self.mark = mark
        self.ledger = ledger


        self.relay_dir = relay_dir
        self.relay_perl = relay_perl

    def launch(self, remote: str) -> list[str]:
        """The ssh command line for one remote command of the harness's own (login False): with
        the harness's own account where there is one, else with the model's."""
        return (self._own if self._own is not None else self._ssh) + [remote]

    def own_command(self, command: str, timeout: float, token: str, own: bool = False,
                    root: bool = False) -> str:
        """The remote command for one of the harness's own commands (login False): with the
        harness's own account (`harness_command`): as root (`root`), as that account (`own`) or
        as the model's account (neither); without it, `remote_command` as before (the model's
        account, whatever is asked)."""
        if self._own is None:
            return remote_command(command, timeout, token, login=False, mark=self.mark)
        how = ROOT if root else OWN if own else AS
        return harness_command(command, timeout, token, how, self.user, self.mark, self.sudo)

    def run(self, command: str, timeout: float, login: bool = True,
            cancel: Optional[threading.Event] = None, relay: bool = False,
            own: bool = False) -> ShellResult:
        """`relay` (Settings.shell_relay; the shell tool's own runs, world_tools): the command's
        output goes through the relay on the model's machine (RELAY), so the call returns once the
        command itself has ended, with its own exit code, and the result says what became of
        anything still holding the output (`relayed`, `relay_path`). Without it, or where the model's
        machine has no relay program, the call returns when the output closes, or at the
        backstop, as before.
        `login` False (the harness's own commands): with the harness's own account where there is
        one (`own_command`): `own` True for a command that acts for nobody's account (a page
        fetch, a look at the disk), run as the harness's account itself; else as the model's
        account, through sudo."""
        token = secrets.token_hex(8)
        ends = secrets.token_hex(8) if relay and login else None
        path = f"{self.relay_dir}/{relay_name()}" if ends else None
        argv = self._argv(command, timeout, login, token, ends, path, own)




        length = line_units(argv)
        if length > COMMAND_LINE_MAX:
            raise CommandTooLong(length)
        watch = login and cancel is not None
        cancel = self.tool_cancel or cancel
        _before_launch(cancel)
        recorded = self._record_run(token)
        started = time.monotonic()

        try:
            trailer = ends.encode() if ends else None
            framing = _WatchFrame(f"{token}\n".encode(), trailer) if watch else trailer
            result = _run(
                argv,
                None,
                None,
                timeout + KILL_AFTER + CONNECT_TIMEOUT + 5,
                self.max_bytes,
                **({"cancel": cancel} if cancel is not None else {}),
                **({"ends": framing} if framing else {}),
            )
        except _NotStarted:
            if recorded:
                self.ledger.end(token)
            raise
        except Cancelled as e:



            if recorded:
                self._unanswered(token, e)
                self.ledger.cut(token)
            raise
        except Exception as e:

            if recorded and getattr(e, "not_started", False):
                self.ledger.end(token)
            raise
        except BaseException as e:


            if recorded:
                self._unanswered(token, e)
                self._ended_before(token, e)
            raise
        answer = self._command_result(result, token, started, recorded, login)
        answer.relay_path = path if answer.relayed == "f" else None


        if answer.exit_code in TIMEOUT_CODES and time.monotonic() - started >= timeout:
            answer.timeout_unknown = True
            if watch:

                raise CommandUnconfirmed(TIMEOUT_UNKNOWN)
            if not login:

                answer.exit_code = None
        return answer

    def _record_run(self, token: str) -> bool:
        if not self.mark and self.ledger is None:
            return False
        if self.tool_cancel is not None and (not self.mark or self.ledger is None):
            raise CommandUnconfirmed("command not started: no stop record")
        recorded = self.ledger is not None and self.ledger.begin_labelled(token)
        if self.tool_cancel is not None and not recorded:
            raise CommandUnconfirmed("command not started: stop record unavailable")
        return recorded

    def _command_result(
        self, result: ShellResult, token: str, started: float, recorded: bool, login: bool
    ) -> ShellResult:

        said, reached, output = result.output.partition(f"{token}\n")
        if not reached:
            said = one_line(said, 300)
            if result.timed_out:
                raise MachineUnreachable(
                    f"no answer from the machine within "
                    f"{time.monotonic() - started:.0f} seconds" + (f" ({said})" if said else "")
                )
            raise MachineUnreachable(
                said or f"ssh ended with code {result.exit_code}, saying nothing"
            )
        if result.timed_out:

            return ShellResult(output, None, False, result.dropped_bytes, held_open=True)
        code = result.exit_code


        if code not in range(SSH_FAILURE) and not (code == SSH_FAILURE and result.relayed):
            if login:
                note = "; received text was withheld" if output or result.dropped_bytes else ""
                raise CommandUnconfirmed(f"the command's exit is unknown{note}")
            return ShellResult(output, None, False, result.dropped_bytes)
        if result.held_open or result.output_incomplete:


            return ShellResult(
                output,
                code if login else None,
                False,
                result.dropped_bytes,
                held_open=True,
                output_incomplete=True,
            )
        if recorded:
            self.ledger.end(token)
        return ShellResult(
            output,
            code,
            False,
            result.dropped_bytes,
            relayed=result.relayed,
            output_sha256=result.output_sha256,
        )

    def _argv(self, command: str, timeout: float, login: bool, token: str,
              ends: Optional[str], path: Optional[str], own: bool = False) -> list[str]:
        """The command line `run` starts: the model's own shell calls (login) as the model's
        account; the harness's own commands (login False) by `launch` and `own_command`."""
        if login:
            return self._ssh + [remote_command(command, timeout, token, login, self.mark,
                                               (ends, path) if ends else None, self.relay_perl)]
        return self.launch(self.own_command(command, timeout, token, own=own))

    def line_length(self, command: str, timeout: float, login: bool = True,
                    relay: bool = False, own: bool = False) -> int:
        """The length of the command line `run` would start for this command, as Windows
        is given it (the token, end token and file name `run` chooses are always as long as
        the ones put here, and quoted alike: hex digits; `own` as `run` is given it)."""
        ends = "0" * 16 if relay and login else None
        path = f"{self.relay_dir}/{'0' * 12}.txt" if ends else None
        return line_units(self._argv(command, timeout, login, "0" * 16, ends, path, own))

    def _ended_before(self, token: str, e: BaseException) -> None:
        """Keep the wrapper's reported status without inferring command launch."""
        try:
            got = getattr(e, "relay_end", None)
            if got is not None:
                self.ledger.log(
                    f"the model's shell call ({token}) was cut off here after the relay "
                    f"reported wrapper exit code {int(got[0])} ({got[1]})"
                )
        except Exception:
            pass

    def _unanswered(self, token: str, e: BaseException) -> None:
        """The wrapper can report a status even if it could not start the command."""
        try:
            report = getattr(e, "relay_end", None)
            if report and f"{token}\n".encode() in getattr(e, "output_so_far", b""):
                self.ledger.answered(token, relay_code=report[0])
        except Exception:
            pass

    def end_runs(self, tokens: list[str], seconds: float,
                 cancel: Optional[threading.Event] = None,
                 give_up: Optional[Callable[[], bool]] = None) -> Optional[dict[str, str]]:
        """End the runs with these tokens on the model's machine (world/runs.py: each one's process
        group, found by its token): {token: runs.STOPPED | GONE | LEFT} for confirmed batches
        only, or None when no whole answer came within `seconds` (or `cancel` was set, or
        `give_up()` said so: it is asked every tenth of a second). Never waits longer
        than `seconds` and a tenth or so (ssh is
        ended then; a program that will not end is left to the harness's end, to which it is
        tied). Never recorded itself.
        With the harness's own account, the script runs as root (`own_command` root): no
        process of the model's account can see, slow, trace or outlive it, and it reads every
        process's environment and ends every process of the groups it finds. Without it, as the
        model's account, as before (its ~/.bashrc runs first: remote_command)."""
        if not tokens:
            return {}
        deadline = time.monotonic() + seconds
        cancel = cancel or threading.Event()
        gate = _CleanupCancel(cancel, deadline, give_up)


        remaining = len(tokens)
        found = {}
        while remaining and not gate.is_set():
            token = secrets.token_hex(8)
            size = min(END_BATCH, remaining)
            while size:
                batch = tokens[remaining - size : remaining][::-1]
                argv = self.launch(self.own_command(end_script(batch), seconds, token, root=True))
                if line_units(argv) <= COMMAND_LINE_MAX:
                    break
                size //= 2
            if not size:
                break
            answer = _end_batch(argv, batch, token, seconds, gate)
            if answer is None:
                break
            found.update(answer)
            remaining -= size
            seconds = deadline - time.monotonic()
        return found or None


def _end_batch(
    argv: list[str], batch: list[str], token: str, seconds: float, gate: _CleanupCancel
) -> dict[str, str] | None:
    got = []

    def act() -> None:
        try:
            _before_launch(gate)
            got.append(_run(argv, None, None, seconds, 65536, gate))
        except BaseException as e:
            got.append(e)

    worker = threading.Thread(target=act, daemon=True, name="end cut runs")
    try:
        worker.start()
        while worker.is_alive() and not gate.is_set():
            worker.join(min(WAIT_SLICE, max(0.0, gate.deadline - time.monotonic())))
    except BaseException:
        gate.event.set()
        raise
    if worker.is_alive() or gate.is_set():
        gate.event.set()
        return None
    result = got[0] if got else None
    if (
        not isinstance(result, ShellResult)
        or result.exit_code != 0
        or result.timed_out
        or result.timeout_unknown
        or result.held_open
        or result.dropped_bytes
    ):
        return None
    _, reached, output = result.output.partition(f"{token}\n")
    if not reached:
        return None
    return read_ended(output, batch)


def _asks(give_up: Callable[[], bool]) -> bool:
    """Whether `give_up()` says so; one that fails counts as yes (never a reason to go on)."""
    try:
        return bool(give_up())
    except Exception:
        return True
