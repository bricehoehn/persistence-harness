"""Folders that only this Windows user (with SYSTEM and Administrators) may change.

The application loads programs, models and the model's machine into folders of the user's
choice. Outside the user's profile Windows lets every signed-in user change what lies there,
so a checked file could be exchanged before it is used. Standard library only: both
app/system.py and vm/build/install.py use this.
"""

from __future__ import annotations

import ctypes
import os
import stat
from ctypes import wintypes
from pathlib import Path

SYSTEM, ADMINISTRATORS = "S-1-5-18", "S-1-5-32-544"

ALSO_TRUSTED = {
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    "S-1-3-4",
    "S-1-3-0",
}


WRITE_RIGHTS = 0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x50000000
ALLOWS = (0, 9)
ALREADY_EXISTS = 183


class PrivateError(Exception):
    """Why a folder cannot be used, in plain words."""


class _ACL_SIZE(ctypes.Structure):
    _fields_ = [("count", wintypes.DWORD), ("used", wintypes.DWORD), ("free", wintypes.DWORD)]


class _ACE(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ubyte),
        ("flags", ctypes.c_ubyte),
        ("size", wintypes.WORD),
        ("mask", wintypes.DWORD),
        ("sid", wintypes.DWORD),
    ]


class _ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("descriptor", ctypes.c_void_p),
        ("inherit", wintypes.BOOL),
    ]


def _dlls():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.c_void_p
    out = ctypes.POINTER(pointer)
    kernel.LocalFree.argtypes = [pointer]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, pointer]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, out]
    advapi.GetTokenInformation.argtypes = [
        pointer,
        ctypes.c_int,
        pointer,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.ConvertSidToStringSidW.argtypes = [pointer, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        out,
        pointer,
    ]
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        out,
        pointer,
        out,
        pointer,
        out,
    ]
    advapi.GetAclInformation.argtypes = [pointer, pointer, wintypes.DWORD, ctypes.c_int]
    advapi.GetAce.argtypes = [pointer, wintypes.DWORD, out]
    advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, pointer]
    return advapi, kernel


def _sid_text(advapi, kernel, sid) -> str:
    text = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return text.value
    finally:
        kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))


def current_user() -> str:
    """The SID of the account this program runs as."""
    advapi, kernel = _dlls()
    token = ctypes.c_void_p()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x8, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf, size = ctypes.create_string_buffer(256), wintypes.DWORD()
        if not advapi.GetTokenInformation(token, 1, buf, len(buf), ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _sid_text(advapi, kernel, ctypes.c_void_p.from_buffer(buf))
    finally:
        kernel.CloseHandle(token)


def rights(path: Path) -> tuple[str, set]:
    """(owner, every account that some entry lets change the folder or what is made in it)."""
    advapi, kernel = _dlls()
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    error = advapi.GetNamedSecurityInfoW(
        str(path),
        1,
        0x1 | 0x4,
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if error:
        raise ctypes.WinError(error)
    try:
        holder = _sid_text(advapi, kernel, owner)
        if not dacl:
            return holder, {"S-1-1-0"}
        size = _ACL_SIZE()
        if not advapi.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2):
            raise ctypes.WinError(ctypes.get_last_error())
        writers = set()
        for index in range(size.count):
            entry = ctypes.c_void_p()
            if not advapi.GetAce(dacl, index, ctypes.byref(entry)):
                raise ctypes.WinError(ctypes.get_last_error())
            ace = _ACE.from_address(entry.value)
            if ace.type in ALLOWS and ace.mask & WRITE_RIGHTS:
                sid = ctypes.c_void_p(entry.value + _ACE.sid.offset)
                writers.add(_sid_text(advapi, kernel, sid))
        return holder, writers
    finally:
        kernel.LocalFree(descriptor)


def _descriptor(advapi, user: str):
    """No inherited entries; full rights for the user, SYSTEM and Administrators only."""
    entries = "".join(f"(A;OICI;FA;;;{sid})" for sid in (user, SYSTEM, ADMINISTRATORS))
    made = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "D:P" + entries, 1, ctypes.byref(made), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return made


def _make(path: Path, user: str) -> None:
    """A new folder that is closed from its first moment."""
    advapi, kernel = _dlls()
    descriptor = _descriptor(advapi, user)
    try:
        attributes = _ATTRIBUTES(ctypes.sizeof(_ATTRIBUTES), descriptor, False)
        if not kernel.CreateDirectoryW(str(path), ctypes.byref(attributes)):
            error = ctypes.get_last_error()
            if error != ALREADY_EXISTS:
                raise ctypes.WinError(error)
    finally:
        kernel.LocalFree(descriptor)


def _close_empty(path: Path, user: str) -> None:
    advapi, kernel = _dlls()
    descriptor = _descriptor(advapi, user)
    try:

        if not advapi.SetFileSecurityW(str(path), 0x4 | 0x80000000, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree(descriptor)


def private_folder(path: Path | str) -> Path:
    """Make `path`, or prove it, a folder that no other user of this PC can change.

    A new folder is made closed. An empty one of this user is closed. A folder that already
    holds something is only looked at, never changed: it is taken if nobody else may write
    there, else refused. Call it before every use."""
    path = Path(path).absolute()
    if os.name != "nt":
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path
    if path == Path(path.anchor):
        raise PrivateError(f"Choose a folder on {path}, not the drive itself.")
    try:
        user = current_user()
        trusted = {user, SYSTEM, ADMINISTRATORS} | ALSO_TRUSTED
        for missing in reversed([p for p in (path, *path.parents) if not os.path.lexists(p)]):
            _make(missing, user)
        if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PrivateError(f"{path} is a link to another place. Choose the folder itself.")
        if not path.is_dir():
            raise PrivateError(f"{path} is not a folder.")
        with os.scandir(path) as inside:
            empty = next(inside, None) is None
        owner, writers = rights(path)
        if empty and owner in trusted:
            _close_empty(path, user)
            owner, writers = rights(path)

            with os.scandir(path) as inside:
                if next(inside, None) is not None:
                    raise PrivateError(
                        f"Something was put into {path} just now, so it is not used. "
                        f"Choose a new or empty folder."
                    )
    except OSError as error:
        raise PrivateError(f"{path} cannot be used: {error.strerror or error}.") from None
    if owner not in trusted:
        raise PrivateError(f"{path} belongs to another account. Choose a new folder.")
    if writers - trusted:
        raise PrivateError(
            f"Other users of this PC may change what is in {path}, so it is not used. "
            f"Nothing there was changed. Choose a new or empty folder."
        )
    return path
