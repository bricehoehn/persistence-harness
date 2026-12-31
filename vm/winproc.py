"""Windows process helpers for the VM scripts, through ctypes (standard library only).

  kill_job()        a Job Object that kills every process in it when its last
                    handle closes (so nothing it holds can outlive its owner)
  spawn(...)        start a program, optionally at LOW integrity, optionally in a job,
                    with stdout/stderr going to a file; returns a Process
  Process.wait()    wait for it (by handle, so a reused pid can never confuse it)
  created(handle)   a process's creation time (with its pid, what identifies it for good)
  image(handle)     the program file a process runs

    python -I winproc.py programs <machine folder> <program> <pid>...
        for each process Windows tells the program file of: "<pid> own" when the file lies in the
        machine's folder, "<pid> shared" when it is <program>, "<pid> other" when it is neither

Low integrity: the process keeps the owner's account but Windows' mandatory
integrity control stops it writing to anything not labelled low (the owner's
files, registry, other processes). No elevation is needed to lower a token.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from contextlib import ExitStack, nullcontext, suppress
from ctypes import wintypes
from pathlib import Path

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)

INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 0x102
CREATE_NO_WINDOW, CREATE_SUSPENDED, CREATE_UNICODE_ENVIRONMENT = 0x08000000, 0x4, 0x400
STARTF_USESTDHANDLES = 0x100
LOW_INTEGRITY_SID = "S-1-16-4096"


def _check(ok, what: str):
    if not ok:
        raise OSError(ctypes.get_last_error(), what)
    return ok


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("Basic", _BasicLimit), ("Io", _IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


k32.CreateJobObjectW.restype = wintypes.HANDLE
k32.OpenProcess.restype = wintypes.HANDLE
k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
k32.ResumeThread.argtypes = [wintypes.HANDLE]
k32.LocalFree.argtypes = [ctypes.c_void_p]
k32.LocalFree.restype = ctypes.c_void_p
k32.GetCurrentProcess.restype = wintypes.HANDLE
k32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                               wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                               ctypes.c_void_p, ctypes.c_void_p]
adv.CreateProcessAsUserW.argtypes = [wintypes.HANDLE] + k32.CreateProcessW.argtypes
adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
adv.DuplicateTokenEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int,
                                 ctypes.c_int, ctypes.POINTER(wintypes.HANDLE)]
adv.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
adv.GetLengthSid.argtypes = [ctypes.c_void_p]
adv.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]


def kill_job() -> int:
    """A new Job Object whose processes all die when the last handle to it closes
    (also when the owning process is killed). Returns the handle."""
    job = _check(k32.CreateJobObjectW(None, None), "CreateJobObject")
    info = _ExtendedLimit()
    info.Basic.LimitFlags = 0x2000
    try:
        _check(
            k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)),
            "SetInformationJobObject",
        )
    except BaseException:
        k32.CloseHandle(job)
        raise
    return job


def add_to_job(job: int, pid: int) -> None:
    h = _check(k32.OpenProcess(0x0101, False, pid), "OpenProcess")
    try:
        _check(k32.AssignProcessToJobObject(job, h), "AssignProcessToJobObject")
    finally:
        k32.CloseHandle(h)


class ExitUnconfirmed(OSError):
    """The child did not signal exit within the cleanup wait."""


class Process:
    """A started process, held by handle."""

    def __init__(self, handle: int, pid: int):
        self.handle, self.pid = handle, pid

    def alive(self) -> bool:
        result = k32.WaitForSingleObject(self.handle, 0)
        _check(result in (WAIT_OBJECT_0, WAIT_TIMEOUT), "WaitForSingleObject")
        return result == WAIT_TIMEOUT

    def wait(self, seconds: float | None = None) -> int | None:
        ms = INFINITE if seconds is None else int(seconds * 1000)
        if k32.WaitForSingleObject(self.handle, ms) != WAIT_OBJECT_0:
            return None
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        return code.value

    def kill(self) -> None:
        k32.TerminateProcess(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = 0

    def abort(self) -> None:
        """Only for our own unfinished child. Keep a failed wait distinct from exit."""
        self.kill()
        if self.wait(10) is None:
            raise ExitUnconfirmed(f"Exit of process {self.pid} was not confirmed")

    def created(self) -> int | None:
        """Its creation time (a number), which with its pid identifies it for good."""
        return created(self.handle)


k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4


def created(handle: int) -> int | None:
    """A process's creation time, by handle, as harness\\power.py compares it."""
    times = [wintypes.FILETIME() for _ in range(4)]
    if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
        return None
    return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime


k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                           ctypes.POINTER(wintypes.DWORD)]


def image(handle: int) -> str:
    """The program file of a process, by handle. QUERY_LIMITED_INFORMATION is enough, which Windows
    also grants for a process that runs as administrator."""
    size = wintypes.DWORD(32768)
    name = ctypes.create_unicode_buffer(size.value)
    _check(
        k32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)),
        "QueryFullProcessImageName",
    )
    return name.value


def open_process(pid: int) -> Process:
    """A handle to a running process, to wait on it (SYNCHRONIZE | QUERY_LIMITED_INFORMATION)."""
    h = _check(k32.OpenProcess(0x00101000, False, pid), f"OpenProcess {pid}")
    return Process(h, pid)


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
                ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


def _low_token() -> int:
    """A copy of this process's token at low integrity."""
    TOKEN_ALL = 0x0001 | 0x0002 | 0x0008 | 0x0080
    mine, low, sid = wintypes.HANDLE(), wintypes.HANDLE(), ctypes.c_void_p()
    _check(
        adv.OpenProcessToken(k32.GetCurrentProcess(), TOKEN_ALL, ctypes.byref(mine)),
        "OpenProcessToken",
    )
    try:
        _check(adv.DuplicateTokenEx(mine, 0, None, 2, 1, ctypes.byref(low)), "DuplicateTokenEx")
    finally:
        k32.CloseHandle(mine)
    try:
        _check(
            adv.ConvertStringSidToSidW(LOW_INTEGRITY_SID, ctypes.byref(sid)),
            "ConvertStringSidToSid",
        )
        try:
            label = _SidAndAttributes(sid, 0x20)
            size = ctypes.sizeof(label) + adv.GetLengthSid(sid)
            _check(
                adv.SetTokenInformation(low, 25, ctypes.byref(label), size), "SetTokenInformation"
            )
        finally:
            k32.LocalFree(sid)
    except BaseException:
        k32.CloseHandle(low)
        raise
    return low.value


def _create(argv, log, low, resources):
    si = _StartupInfo()
    si.cb = ctypes.sizeof(si)
    if log:
        h = __import__("msvcrt").get_osfhandle(log.fileno())
        os.set_handle_inheritable(h, True)
        si.dwFlags = STARTF_USESTDHANDLES
        si.hStdOutput = si.hStdError = h
    pi = _ProcessInfo()
    cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
    flags = CREATE_NO_WINDOW | CREATE_SUSPENDED
    args = (
        None,
        cmdline,
        None,
        None,
        bool(log),
        flags,
        None,
        None,
        ctypes.byref(si),
        ctypes.byref(pi),
    )
    if low:
        token = _low_token()
        resources.callback(k32.CloseHandle, token)
        _check(adv.CreateProcessAsUserW(token, *args), "CreateProcessAsUser")
    else:
        _check(k32.CreateProcessW(*args), "CreateProcess")
    return pi


def spawn(
    argv: list[str],
    log_path: str | None = None,
    low: bool = False,
    job: int | None = None,
    *,
    guard=None,
) -> Process:
    """Create suspended, assign the job and check permission on both sides of release.
    Until handoff, any failure ends this exact child through its original handle.
    The caller owns the process handle on success.
    """
    child = None
    try:
        with ExitStack() as resources, open(log_path, "ab") if log_path else nullcontext() as log:
            pi = _create(argv, log, low, resources)
            child = Process(pi.hProcess, pi.dwProcessId)
            resources.callback(k32.CloseHandle, pi.hThread)
            if job is not None:
                _check(k32.AssignProcessToJobObject(job, child.handle), "AssignProcessToJobObject")
            if guard is not None:
                guard()

            _check(k32.ResumeThread(pi.hThread) == 1, "ResumeThread")
            if guard is not None:
                guard()
    except BaseException:
        if child is not None:
            try:
                child.abort()
            finally:
                child.close()
        raise
    return child


def whose(path: str, root: str, shared: str) -> str:
    """Compared as files, not as names: a folder can be written in more than one way."""
    if any(os.path.samefile(folder, root) for folder in Path(path).parents):
        return "own"
    return "shared" if os.path.samefile(path, shared) else "other"


def main(root: str, shared: str, *pids: str) -> None:
    for pid in pids:
        with suppress(OSError):
            process = open_process(int(pid))
            try:
                print(pid, whose(image(process.handle), root, shared))
            finally:
                process.close()


if __name__ == "__main__" and sys.argv[1:2] == ["programs"]:
    main(*sys.argv[2:])
