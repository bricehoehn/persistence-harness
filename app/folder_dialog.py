"""Windows' own dialog to choose a folder, for a page in a browser at this PC: a browser never tells
a page where a folder lies. The application's window has the same dialog of its own (Native.cs).

It is shown by a process of its own, so a fault or a hang of what Windows loads into such a dialog
ends that process and not the application. One at a time. It only names a folder: nothing is opened
or read here.

    python folder_dialog.py <title>          shows it, and writes {"folder": path or null}"""

import ctypes
import json
import subprocess
import sys
import threading
import uuid
from ctypes import wintypes
from functools import cache
from pathlib import Path

MOST_SECONDS = 600.0
CHOOSER = uuid.UUID("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
FILE_DIALOG = uuid.UUID("42F85136-DB7E-439C-85F1-E4075D135FC8")
RELEASE, SHOW, SET_OPTIONS, GET_OPTIONS, SET_TITLE, GET_RESULT = 2, 3, 9, 10, 17, 20
DISPLAY_NAME = 5
FOLDERS, REAL_DRIVE = 0x20, 0x40
FILE_PATH = 0x80058000
CANCELLED = 0x800704C7
TOPMOST, TOOL_WINDOW, POPUP = 0x8, 0x80, 0x80000000
PER_MONITOR = -4


class Trouble(Exception):
    """It could not be shown."""


class Busy(Exception):
    """One is open already."""


@cache
def _tied():
    """What is added to it ends with this program, in whatever way this one ends."""
    from harness.server import _KillOnClose

    return _KillOnClose()


class Dialog:
    """`command`: what shows it. The checks put a stand-in here."""

    def __init__(self, command: list[str] | None = None, seconds: float = MOST_SECONDS):
        python = str(Path(sys.executable).with_name("python.exe"))
        self._command = command or [python, "-I", "-B", str(Path(__file__).resolve())]
        self._seconds = seconds
        self._turn = threading.Lock()
        self._guard = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._closed: subprocess.Popen | None = None

    def choose(self, title: str) -> str | None:
        """Waits for the user. None: none was chosen."""
        if not self._turn.acquire(blocking=False):
            raise Busy
        try:
            return self._ask(title)
        finally:
            self._turn.release()

    def _ask(self, title: str) -> str | None:
        with self._guard:
            try:
                process = subprocess.Popen(
                    [*self._command, title],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except OSError as error:
                raise Trouble from error
            self._process = process
        try:
            _tied().add(process)
            said, _ = process.communicate(timeout=self._seconds)
        except subprocess.TimeoutExpired:
            return None
        finally:
            process.kill()
            process.wait()
            process.stdout.close()
            with self._guard:
                self._process = None
        if self._closed is process:
            return None
        try:
            folder = json.loads(said)["folder"]
        except (ValueError, KeyError, TypeError):
            folder = 0
        if process.returncode or not (folder is None or isinstance(folder, str)):
            raise Trouble
        return folder

    def close(self) -> None:
        """For the end of the program: an open one goes with it. When the program goes on after
        all, the next one opens again."""
        with self._guard:
            self._closed = self._process
            if self._process is not None:
                self._process.kill()


def _call(thing: ctypes.c_void_p, place: int, *given) -> int:
    """One method of a COM object, by its place in the object's table."""
    table = ctypes.cast(thing, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    kinds = [type(one) if isinstance(one, ctypes._SimpleCData) else ctypes.c_void_p for one in given]
    method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[place])
    return method(thing, *given) & 0xFFFFFFFF


def _well(result: int) -> None:
    if result:
        raise OSError(f"{result:#010x}")


def _owner() -> wintypes.HWND:
    """A window without a size, above all others: the dialog of a program in the background would
    otherwise open behind the browser."""
    user = ctypes.WinDLL("user32")
    user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetProcessDpiAwarenessContext(PER_MONITOR)
    make = user.CreateWindowExW
    make.restype = wintypes.HWND
    make.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    make.argtypes += [ctypes.c_int] * 4 + [ctypes.c_void_p] * 4
    across, down = user.GetSystemMetrics(0) // 2, user.GetSystemMetrics(1) // 2
    style = TOPMOST | TOOL_WINDOW
    window = make(style, "Static", None, POPUP, across, down, 0, 0, None, None, None, None)
    user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindow(window, 5)
    user.SetForegroundWindow.argtypes = [wintypes.HWND]
    user.SetForegroundWindow(window)
    return wintypes.HWND(window)


def show(title: str) -> str | None:
    owner, ole = _owner(), ctypes.WinDLL("ole32")
    _well(ole.CoInitializeEx(None, 2) & 0xFFFFFFFF)
    dialog, item, name = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    kind, what = (ctypes.create_string_buffer(one.bytes_le, 16) for one in (CHOOSER, FILE_DIALOG))
    _well(ole.CoCreateInstance(kind, None, 1, what, ctypes.byref(dialog)) & 0xFFFFFFFF)
    options = wintypes.DWORD()
    _well(_call(dialog, GET_OPTIONS, ctypes.byref(options)))
    wanted = wintypes.DWORD(options.value | FOLDERS | REAL_DRIVE)
    _well(_call(dialog, SET_OPTIONS, wanted))
    _well(_call(dialog, SET_TITLE, wintypes.LPCWSTR(title)))
    if (result := _call(dialog, SHOW, owner)) == CANCELLED:
        return None
    _well(result)
    _well(_call(dialog, GET_RESULT, ctypes.byref(item)))
    _well(_call(item, DISPLAY_NAME, wintypes.DWORD(FILE_PATH), ctypes.byref(name)))
    path = ctypes.wstring_at(name.value)
    _call(item, RELEASE)
    _call(dialog, RELEASE)
    return path


if __name__ == "__main__":
    print(json.dumps({"folder": show(sys.argv[1])}), flush=True)
