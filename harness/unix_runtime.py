"""Unix and macOS stand-ins for the Windows process and health calls.

Windows keeps its own code. These functions run only when the process is not on Windows.
A creation time is a positive integer so the emergency stop can tell one process from a later
one that reused its id. On Linux it is the start time in clock ticks. On macOS it is the start
time from the kernel, expressed in the units used by harness.power.
"""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

_LIBPROC = None


def identity(pid: int) -> tuple[int, str] | None:
    """(creation time, program path) of a running process, or None."""
    if not pid or pid < 0:
        return None
    if sys.platform == "darwin":
        return _darwin_identity(pid)
    return _linux_identity(pid)


def end_process(pid: int, created: int | None, programs, wait: float = 10.0) -> str:
    """End pid only while it is still the process started at created, running one of programs."""
    if not created:
        return "not ours"
    who = identity(pid)
    if who is None:
        return "gone"
    if who[0] != created or not _is_program(who[1], programs):
        return "not ours"
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return "gone"
    except OSError as error:
        return f"could not be ended ({error})"
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if identity(pid) is None:
            return "ended"
        time.sleep(0.05)
    return "NOT KNOWN: the process did not end"


def listening_pid(port: int) -> int | None:
    """The process listening on 127.0.0.1:port, or None."""
    found: set[int] = set()
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
                capture_output=True, text=True, timeout=10,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit() and f":{port}" in line:
                found.add(int(parts[1]))
    else:
        for pid, ports in _linux_listeners():
            if port in ports:
                found.add(pid)
    return found.pop() if len(found) == 1 else None


def tcp_sockets() -> list[tuple[str, int, int]]:
    """(address, port, pid) for listening TCP sockets."""
    rows: list[tuple[str, int, int]] = []
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"],
                capture_output=True, text=True, timeout=15,
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise OSError(str(error)) from error
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 9 or not parts[1].isdigit():
                continue
            host, _, port = parts[8].rpartition(":")
            if port.isdigit():
                rows.append((host or "127.0.0.1", int(port), int(parts[1])))
        return rows
    for pid, ports in _linux_listeners(with_host=True):
        rows.extend(ports)
    return rows


def processes_named(program: str, parents: bool = False) -> list:
    """Ids of processes whose program file name is `program`."""
    name = os.path.basename(program)
    found = []
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,comm="],
            capture_output=True, text=True, timeout=15, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise OSError(str(error)) from error
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        if os.path.basename(parts[2]) != name and parts[2] != name:
            continue
        pid = int(parts[0])
        found.append((pid, int(parts[1])) if parents and parts[1].isdigit() else pid)
    return found


def process_memory(pid: int) -> dict | None:
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["ps", "-o", "rss=", "-p", str(pid)],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
            kib = int(out)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        mib = kib / 1024
        return {"private_mib": mib, "working_set_mib": mib}
    return None


def available_ram_mib() -> float | None:
    # Free pages alone omit reclaimable cache on Apple Silicon.
    import psutil

    try:
        return psutil.virtual_memory().available / (1024 * 1024)
    except (OSError, psutil.Error):
        return None


def installed_ram_mib() -> int | None:
    if sys.platform != "darwin":
        return None
    try:
        raw = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return raw // (1024 * 1024)


def boot_stamp() -> tuple[int, float] | None:
    """A boot id and seconds since boot, for the cloud daily limit."""
    try:
        if sys.platform == "darwin":
            raw = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
            # { sec = 123, usec = 0 } ...
            sec = int(raw.split("sec =", 1)[1].split(",", 1)[0])
            return sec, max(0.0, time.time() - sec)
        up = float(Path("/proc/uptime").read_text().split()[0])
        boot = int(time.time() - up)
        return boot, up
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _is_program(image: str, programs) -> bool:
    for program in programs:
        text = str(program)
        if os.path.dirname(text):
            if os.path.realpath(text) == os.path.realpath(image) or os.path.abspath(text) == os.path.abspath(image):
                return True
        elif os.path.basename(image) == text:
            return True
    return False


def _linux_identity(pid: int) -> tuple[int, str] | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        start = int(stat.rsplit(")", 1)[1].split()[19])
        program = os.readlink(f"/proc/{pid}/exe")
    except (OSError, IndexError, ValueError):
        return None
    if start <= 0:
        return None
    return start, program


def _darwin_identity(pid: int) -> tuple[int, str] | None:
    global _LIBPROC
    try:
        if _LIBPROC is None:
            _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        buf = ctypes.create_string_buffer(4096)
        if _LIBPROC.proc_pidpath(int(pid), buf, len(buf)) <= 0:
            return None
        program = buf.value.decode("utf-8", "replace")
    except (OSError, AttributeError):
        return None
    created = _darwin_start(pid)
    if not created or not program:
        return None
    return created, program


def _darwin_start(pid: int) -> int | None:
    # Darwin proc_bsdinfo (sys/proc_info.h). Keep the same clock and units
    # as harness.power._started_at. Fail closed if the record is unavailable.
    buf = ctypes.create_string_buffer(136)
    if _LIBPROC.proc_pidinfo(pid, 3, ctypes.c_uint64(0), buf, len(buf)) != len(buf):
        return None
    if ctypes.c_uint32.from_buffer(buf, 12).value != pid:
        return None
    sec, usec = (ctypes.c_uint64 * 2).from_buffer(buf, 120)
    if not sec or usec >= 1000000:
        return None
    return (sec + 11644473600) * 10000000 + usec * 10


def _linux_listeners(with_host: bool = False):
    inodes: dict[str, tuple[str, int]] = {}
    try:
        lines = Path("/proc/net/tcp").read_text().splitlines()[1:]
    except OSError:
        return
    for line in lines:
        parts = line.split()
        if len(parts) < 10 or parts[3] != "0A":
            continue
        host_hex, port_hex = parts[1].split(":")
        host = ".".join(str(int(host_hex[i:i + 2], 16)) for i in (6, 4, 2, 0))
        inodes[parts[9]] = (host, int(port_hex, 16))
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        fd_dir = proc / "fd"
        try:
            names = list(fd_dir.iterdir())
        except OSError:
            continue
        ports = []
        for fd in names:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in inodes:
                host, port = inodes[target[8:-1]]
                ports.append((host, port, int(proc.name)) if with_host else port)
        if ports:
            yield int(proc.name), ports


def darwin_rows(names, where):
    """Read argument boundaries from the OS, including paths containing spaces."""
    import re
    import shlex
    import psutil

    target = re.fullmatch(r"ProcessId=(\d+)", where) if where else None
    if where and not target:
        return None
    wanted = {os.path.basename(name) for name in names}
    if 'ssh.exe' in wanted:
        wanted.add('ssh')
    if 'python.exe' in wanted:
        wanted.add(os.path.basename(os.path.realpath(sys.executable)))
    rows, before = [], {}
    try:
        for proc in psutil.process_iter():
            if target and proc.pid != int(target[1]):
                continue
            try:
                if proc.uids().real != os.getuid():
                    continue
                if not target and proc.name() not in wanted:
                    continue
                before[proc.pid] = identity(proc.pid)
                row = dict(ProcessId=proc.pid, ExecutablePath=proc.exe(),
                           ParentProcessId=proc.ppid(), CommandLine=shlex.join(proc.cmdline()))
                rows.append(row)
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                if target or (proc.pid in before):
                    return None
        return rows, before
    except (psutil.Error, OSError, ValueError):
        return None
