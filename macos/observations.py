"""Read this account's local process state for the shared run manager.

A missing observation is different from a confirmed exit. Process names are
only a search filter. The harness authorizes an action using the executable
and the recorded start time, then checks the result independently.
"""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

import psutil

from .macproc import fingerprint

MIB = 1024 * 1024
INTERPRETER = os.path.realpath(sys.executable)
_PROGRAMS = {"ssh.exe": "/usr/bin/ssh", "python.exe": INTERPRETER, "pythonw.exe": INTERPRETER}


def boot_clock():
    try:
        return int(psutil.boot_time()), time.clock_gettime(time.CLOCK_MONOTONIC)
    except (OSError, psutil.Error):
        return None


def memory(kind, pid=None):
    try:
        if pid is not None:
            metrics = psutil.Process(pid).memory_full_info()
            return dict(private_mib=metrics.uss / MIB, working_set_mib=metrics.rss / MIB)
        ram = psutil.virtual_memory()
        return ram.total // MIB if kind == "total" else ram.available / MIB
    except (OSError, ValueError, psutil.Error):
        return None


def inspect_pid(pid):
    """Return the observed identity and whether the observation is conclusive."""
    if not pid:
        return None, True
    try:
        return fingerprint(psutil.Process(pid)), True
    except psutil.NoSuchProcess:
        return None, True
    except (OSError, ValueError, psutil.Error):
        return None, False


def terminate(pid, recorded, approved, timeout, unconfirmed):
    # Keep one psutil handle for its PID-reuse checks. Never act on a name alone.
    if not recorded or not isinstance(pid, int) or pid <= 1 or pid == os.getpid():
        return "not ours"
    try:
        task = psutil.Process(pid)
        stamp, binary = fingerprint(task)
        if stamp != recorded or not approved(binary):
            return "not ours"
        if not task.is_running() or fingerprint(task) != (stamp, binary):
            return unconfirmed
        task.kill()
        task.wait(timeout=timeout)
        return "ended"
    except psutil.NoSuchProcess:
        return "gone"
    except (psutil.Error, OSError, ValueError):
        return unconfirmed


def _matches(program, requested):
    for candidate in requested:
        target = _PROGRAMS.get(str(candidate), str(candidate))
        if (program if os.path.isabs(target) else os.path.basename(program)) == target:
            return True
    return False


def _accounts(wanted):
    """Enumerate the same local user without looking at unrelated command lines."""
    uid = os.getuid()
    for task in psutil.process_iter():
        if task.pid <= 1:
            continue
        try:
            if task.uids().effective != uid or task.status() == psutil.STATUS_ZOMBIE:
                continue
            image = os.path.realpath(task.exe())
            if _matches(image, wanted):
                yield task
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as problem:
            # An unreadable process whose name could match must stay unknown.
            try:
                short = task.name().casefold()
            except psutil.NoSuchProcess:
                continue
            if any(short == Path(_PROGRAMS.get(str(n), n)).name.casefold()[:len(short)]
                   for n in wanted):
                raise OSError("Cannot identify a possible harness process.") from problem


def matching_pids(program, include_parent):
    try:
        return [(task.pid, task.ppid()) if include_parent else task.pid
                for task in _accounts([program])]
    except psutil.Error as problem:
        raise OSError("Cannot confirm the process list.") from problem


def records(programs, condition, observe):
    """Supply the fields the original Windows observer validates, including both PID checks."""
    try:
        if condition:
            only = re.fullmatch(r"ProcessId=([1-9][0-9]*)", condition)
            if only is None:
                return None
            tasks = [psutil.Process(int(only[1]))]
        else:
            tasks = _accounts(programs)
        rows = []
        seen = {}
        for task in tasks:
            try:
                first = fingerprint(task)
                if not condition and not _matches(first[1], programs):
                    return None
                args = task.cmdline()
                if not args or fingerprint(task) != first:
                    return None
                seen[task.pid] = first
                rows.append(dict(ProcessId=task.pid, Name=Path(first[1]).name,
                                 ExecutablePath=first[1], CommandLine=shlex.join(args)))
            except psutil.NoSuchProcess:
                continue
        return observe(rows, seen)
    except (psutil.Error, OSError, ValueError):
        return None


def matches_command(args, executable, text):
    return bool(args and os.path.isabs(args[0]) and os.path.realpath(args[0]) == str(executable)
                and shlex.join(args) == text)


def sockets():
    """macOS limits machine-wide socket inspection. Query this user's TCP listeners."""
    try:
        scan = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), "-iTCP",
             "-sTCP:LISTEN", "-Fptn"], capture_output=True, timeout=8, text=True,
            env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"})
    except subprocess.SubprocessError as problem:
        raise OSError("Could not check local ports.") from problem
    if scan.returncode == 1 and not scan.stdout and not scan.stderr:
        return []
    if scan.returncode or scan.stderr:
        raise OSError("The list of local ports is incomplete.")
    entries = []
    pid = family = None
    for line in scan.stdout.splitlines():
        field, value = line[:1], line[1:]
        if field == "p":
            if not value.isdecimal():
                raise OSError("Unexpected listener owner.")
            pid = int(value)
            family = None
        elif field == "t":
            family = value
        elif field == "n":
            address, _, port = value.rpartition(":")
            if not pid or not address or not port.isdecimal() or family not in ("IPv4", "IPv6"):
                raise OSError("Incomplete local listener record.")
            if address == "*":
                address = {"IPv4": "0.0.0.0", "IPv6": "::"}[family]
            entries.append((address.strip("[]"), int(port), pid))
    if not entries:
        raise OSError("No usable local port records.")
    return entries


def model_server(port):
    try:
        owners = {pid for host, number, pid in sockets() if number == port and
                  host in ("127.0.0.1", "0.0.0.0", "::", "::ffff:127.0.0.1")}
    except OSError:
        return None
    return next(iter(owners)) if len(owners) == 1 else None
