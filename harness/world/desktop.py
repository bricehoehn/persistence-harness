"""The model's screen, pointer and keyboard, worked from outside the model's machine through
QEMU's control socket (QMP), a Unix socket file on the host."""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import struct
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional, Protocol

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_SIZE_END = 24
BUTTONS = ("left", "middle", "right")
MAX_SCROLL = 50
POINTER_MAX = 0x7FFF
AF_UNIX = 1
UNIX_PATH_BYTES = 107


_PLAIN = {" ": "spc", "\n": "ret", "\t": "tab", "-": "minus", "=": "equal",
          "[": "bracket_left", "]": "bracket_right", ";": "semicolon", "'": "apostrophe",
          "`": "grave_accent", "\\": "backslash", ",": "comma", ".": "dot", "/": "slash"}
_SHIFTED = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8",
            "(": "9", ")": "0", "_": "minus", "+": "equal", "{": "bracket_left",
            "}": "bracket_right", ":": "semicolon", '"': "apostrophe", "~": "grave_accent",
            "|": "backslash", "<": "comma", ">": "dot", "?": "slash"}

_NAMED = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift",
          "super": "meta_l", "meta": "meta_l", "win": "meta_l",
          "return": "ret", "enter": "ret", "esc": "esc", "escape": "esc", "tab": "tab",
          "space": "spc", "backspace": "backspace", "delete": "delete", "del": "delete",
          "insert": "insert", "home": "home", "end": "end", "pageup": "pgup",
          "pagedown": "pgdn", "up": "up", "down": "down", "left": "left", "right": "right",
          "capslock": "caps_lock", "menu": "menu", "print": "print",
          **{f"f{n}": f"f{n}" for n in range(1, 13)}}


class DesktopError(Exception):
    """Something on the desktop could not be done. The message says what, in plain words."""


class DesktopUnavailable(DesktopError):
    """The virtual machine's control socket on the host could not do it. The
    message is for the host's log: it may name host paths and addresses."""


class InputUnconfirmed(DesktopUnavailable):
    """Input was attempted. Earlier events in the same action may have succeeded."""


class Desktop(Protocol):
    def screenshot(self) -> bytes: ...
    def size(self) -> tuple[int, int]: ...
    def move(self, x: int, y: int) -> None: ...
    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None: ...
    def type_text(self, text: str) -> None: ...
    def key(self, combo: str) -> None: ...
    def scroll(self, x: int, y: int, amount: int) -> None: ...


def key_for_char(char: str) -> tuple[str, bool]:
    """The key that types one character, and whether shift is held with it."""
    if char.isascii() and char.isalnum():
        return char.lower(), char.isupper()
    if char in _PLAIN:
        return _PLAIN[char], False
    if char in _SHIFTED:
        return _SHIFTED[char], True
    raise DesktopError(f"{char!r} cannot be typed: the keyboard has only the letters, digits "
                       f"and signs of a US keyboard, plus space, tab and new line")


def keys_for_combo(combo: str) -> list[str]:
    """The keys of a combination such as 'ctrl+l' or 'Return', in the order to press them."""
    names = combo.split("+")
    if combo.endswith("+"):
        names = [name for name in combo[:-1].split("+") if name] + ["+"]
    keys: list[str] = []
    for name in names:
        name = name.strip()
        named = _NAMED.get(name.lower().replace("_", ""))
        if named:
            keys.append(named)
        elif len(name) == 1:
            key, shifted = key_for_char(name.lower())
            if shifted and "shift" not in keys:
                keys.append("shift")
            keys.append(key)
        else:
            raise DesktopError(
                f"there is no key named {name!r}. A key is one character or a name: ctrl, alt, "
                f"shift, super, Return, Escape, Tab, space, BackSpace, Delete, Insert, Home, End, "
                f"Page_Up, Page_Down, Up, Down, Left, Right, Caps_Lock, Menu, Print, F1 to F12. "
                f"Keys are joined with +, as in shift+a")
    return keys


def png_size(png: bytes) -> tuple[int, int]:
    """Width and height of a PNG picture, read from its first lines."""
    if len(png) < _PNG_SIZE_END or png[:8] != PNG_SIGNATURE or png[12:16] != b"IHDR":
        raise DesktopError("the screenshot is not a PNG picture")
    width, height = struct.unpack(">II", png[16:_PNG_SIZE_END])
    return width, height


def _check_point(x: int, y: int, size: tuple[int, int]) -> None:
    width, height = size
    if not (0 <= x < width and 0 <= y < height):
        raise DesktopError(f"({x}, {y}) is off the screen, which is {width} wide and {height} "
                           f"high; the top left corner is (0, 0)")


def _check_button(button: str) -> None:
    if button not in BUTTONS:
        raise DesktopError(f"there is no {button!r} button; the buttons are left, middle and right")


def _check_scroll(amount: int) -> None:
    if abs(amount) > MAX_SCROLL:
        raise DesktopError(f"one scroll moves the wheel at most {MAX_SCROLL} notches, not {abs(amount)}")


def _key(name: str) -> dict:
    return {"type": "key", "data": {"key": {"type": "qcode", "data": name}}}


def _button(name: str) -> dict:
    return {"type": "btn", "data": {"button": name}}


class _SockaddrUn(ctypes.Structure):
    _fields_ = [("sun_family", ctypes.c_ushort), ("sun_path", ctypes.c_char * (UNIX_PATH_BYTES + 1))]


def unix_address(path: str) -> "_SockaddrUn":
    """The Winsock address of a Unix socket file; ValueError if the path is too long."""
    raw = os.fsencode(path)
    if len(raw) > UNIX_PATH_BYTES:
        raise ValueError(f"{path} is longer than the {UNIX_PATH_BYTES} bytes a Unix socket "
                         f"path may have")
    return _SockaddrUn(AF_UNIX, raw)


def winsock() -> Any:
    """Windows' socket library, with the few functions used here typed."""
    socket.socket().close()
    ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
    ws2.socket.restype = ctypes.c_size_t
    ws2.socket.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    ws2.connect.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    ws2.bind.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    ws2.listen.argtypes = [ctypes.c_size_t, ctypes.c_int]
    ws2.accept.restype = ctypes.c_size_t
    ws2.accept.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    ws2.closesocket.argtypes = [ctypes.c_size_t]
    return ws2


INVALID_SOCKET = ctypes.c_size_t(-1).value


def connect_unix(path: str, timeout: float) -> socket.socket:
    """A connected stream socket to a Unix socket file, with `timeout` on every
    call. Python's socket module on Windows has no AF_UNIX, but Windows 10 and
    later do: there the socket is made and connected through Winsock, then
    handed to Python as an ordinary socket (sendall, makefile and timeouts work
    on it as on any other). Elsewhere it is the ordinary AF_UNIX socket."""
    if hasattr(socket, "AF_UNIX"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            s.connect(path)
        except OSError:
            s.close()
            raise
        return s
    address = unix_address(path)
    ws2 = winsock()
    raw = ws2.socket(AF_UNIX, socket.SOCK_STREAM, 0)
    if raw == INVALID_SOCKET:
        raise OSError(ctypes.get_last_error(), "no Unix socket could be made")

    if ws2.connect(raw, ctypes.byref(address), ctypes.sizeof(address)) != 0:
        error = ctypes.get_last_error()
        ws2.closesocket(raw)
        raise OSError(error, f"could not connect to {path}")
    try:
        s = socket.socket(AF_UNIX, socket.SOCK_STREAM, 0, fileno=raw)
    except OSError:
        ws2.closesocket(raw)
        raise
    s.settimeout(timeout)
    return s


def check_socket_path(path: str) -> None:
    """Raise ValueError unless `path` can name QEMU's control socket: an absolute
    path to a Unix socket file. A network address is refused: the socket gives
    full control of the model's machine, so it must be on no network at all."""
    if not path:
        raise ValueError("the path of QEMU's control socket is not set")
    if not os.path.isabs(path):
        raise ValueError(f"{path} is not the full path of a Unix socket file; QEMU's control "
                         f"socket must be a Unix socket file, never a network address")
    unix_address(path)


class QmpDesktop:
    """Works the screen, pointer and keyboard of a QEMU virtual machine from
    outside, over QEMU's control socket (QMP). Nothing runs inside the machine
    for this. `address` is the full path of the Unix socket file QEMU serves
    QMP on (<machine>\\run\\qmp.sock); a network address is refused.

    QEMU must run on the same computer as the harness: it writes each
    screenshot to a file here. The machine needs a pointer that takes absolute
    positions (`-device usb-tablet`). QEMU serves one client per socket, and
    this keeps its connection open, so the socket must be the harness's alone.
    After a lost connection (the model's machine restarting) the next call connects again.
    """







    cancel: threading.Event | None = None

    def __init__(self, address: str, timeout: float = 10.0, key_pause: float = 0.005,
                 screens_dir: Optional[Path] = None):
        check_socket_path(address)
        self.address = address



        self.screens_dir = screens_dir
        self.timeout = timeout
        self.key_pause = key_pause
        self._sock: Optional[socket.socket] = None
        self._lines: Any = None
        self._size: Optional[tuple[int, int]] = None

    def screenshot(self) -> bytes:
        """QEMU writes the picture to a file on the host; it is read, then deleted."""
        if self.screens_dir is None:
            with tempfile.TemporaryDirectory(prefix="screenshot-") as folder:
                png = self._dump(Path(folder) / "screen.png")
        else:
            self.screens_dir.mkdir(parents=True, exist_ok=True)
            path = self.screens_dir / f"screen-{secrets.token_hex(8)}.png"
            try:
                png = self._dump(path)
            finally:
                path.unlink(missing_ok=True)
        self._size = png_size(png)
        return png

    def _dump(self, path: Path) -> bytes:
        self._ask("screendump", filename=str(path), format="png")
        try:
            return path.read_bytes()
        except OSError as e:
            raise DesktopUnavailable(f"QEMU reported a screenshot but none was found at "
                                     f"{path}: {e}") from e

    def size(self) -> tuple[int, int]:
        return png_size(self.screenshot())

    def move(self, x: int, y: int) -> None:

        size = self._size or self.size()
        _check_point(x, y, size)
        self._ask("input-send-event", events=[
            {"type": "abs", "data": {"axis": axis, "value": round(at * POINTER_MAX / max(1, extent - 1))}}
            for axis, at, extent in (("x", x, size[0]), ("y", y, size[1]))])

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        _check_button(button)
        self.move(x, y)
        for _ in range(2 if double else 1):
            self._tap([_button(button)])

    def type_text(self, text: str) -> None:
        strokes = [key_for_char(char) for char in text]
        for key, shifted in strokes:
            self._tap([_key("shift"), _key(key)] if shifted else [_key(key)])

    def key(self, combo: str) -> None:
        self._tap([_key(name) for name in keys_for_combo(combo)])

    def scroll(self, x: int, y: int, amount: int) -> None:
        _check_scroll(amount)
        self.move(x, y)
        for _ in range(abs(amount)):
            self._tap([_button("wheel-down" if amount > 0 else "wheel-up")])

    def close(self) -> None:
        lines, sock = self._lines, self._sock
        self._sock = self._lines = None
        try:
            if lines is not None:
                lines.close()
        finally:
            if sock is not None:
                sock.close()

    def _tap(self, events: list[dict]) -> None:
        """Press what the events name, in order, then let go in reverse order.
        Press and release go in separate commands, as the QMP reference shows
        them: the events of one command reach the machine as one moment."""
        for down in (True, False):
            batch = [{"type": e["type"], "data": {**e["data"], "down": down}}
                     for e in (events if down else reversed(events))]
            self._ask("input-send-event", events=batch)
            time.sleep(self.key_pause)

    def _ask(self, command: str, **arguments: Any) -> Any:
        """Send one command and return its answer."""
        failure = DesktopUnavailable
        try:
            if self._sock is None:
                self._connect()
            message: dict[str, Any] = {"execute": command}
            if arguments:
                message["arguments"] = arguments
            data = json.dumps(message).encode() + b"\r\n"

            if command == "input-send-event":
                failure = InputUnconfirmed
            if self.cancel is not None and self.cancel.is_set():

                events = arguments.get("events", ())
                if not events or not all(e["data"].get("down") is False for e in events):
                    raise InputUnconfirmed("desktop operation interrupted")
            self._sock.sendall(data)
            while True:
                reply = self._read()
                if "return" in reply:

                    if command == "input-send-event" and reply != {"return": {}}:
                        raise ValueError("invalid input acknowledgement")
                    return reply["return"]
                if "error" in reply:
                    raise failure(
                        f"the virtual machine refused {command}: {reply['error'].get('desc')}"
                    )

                if not isinstance(reply.get("event"), str):
                    raise ValueError("unexpected control reply")
        except (OSError, ValueError, RecursionError) as e:
            with suppress(OSError):
                self.close()
            raise failure(
                f"no answer from the virtual machine's control socket at {self.address}: {e}"
            ) from e

    def _connect(self) -> None:
        self._sock = connect_unix(self.address, self.timeout)
        try:
            self._lines = self._sock.makefile("rb")
            if "QMP" not in self._read():
                raise ValueError("it did not greet as QMP")
            self._ask("qmp_capabilities")
            if not any(mouse.get("absolute") for mouse in self._ask("query-mice")):
                raise DesktopUnavailable(
                    "the virtual machine has no pointer that takes absolute "
                    "positions; start QEMU with -device usb-tablet"
                )
        except BaseException:

            self.close()
            raise

    def _read(self) -> dict:
        line = self._lines.readline()
        if not line:
            raise ConnectionError("the connection was closed")
        reply = json.loads(line)
        if not isinstance(reply, dict) or (
            "error" in reply and (not isinstance(reply["error"], dict) or "return" in reply)
        ):
            raise ValueError("invalid control reply")
        return reply
