"""The model's screen for the window: a picture of the virtual machine's display, taken
from outside through QEMU's control protocol (QMP) on a socket of the window's
own (view.sock; QEMU serves one client per socket, and the harness, the scripts
and the supervisor each hold one of the others).

view.sock is also the emergency freeze's last socket (harness/power.py freeze_machine:
control.sock, then qmp.sock, then view.sock, each given QMP_TIMEOUT for its greeting).
So the window never keeps it: each look (a picture, or QEMU's state for the three facts)
connects, does its one thing and lets go, all within HOLD_SECONDS, which is less than the
freeze waits for a greeting. The socket deadline covers the QMP exchange. Local picture
file work happens outside that connection. QMP lines and picture files are limited to
LINE_BYTES and PICTURE_BYTES respectively.

Looking, and one thing more: besides `screendump`, which reads QEMU's copy of the display, and
`query-status` there are `snapshot` and `drop_snapshot`: QEMU makes or deletes a checkpoint's
copy inside the disk file while the machine runs. Nothing reaches the model's machine, so nothing in it can tell. QEMU (at low integrity) writes the picture into a folder of the
window's own beside the harness's (<machine>\\run\\view), where it is read and
deleted at once.

The approach of the Unix socket on Windows is the one in harness/world/desktop.py:
Python 3.12's socket module on Windows has no AF_UNIX, but Windows does, so the
socket is made and connected through Winsock and handed to Python."""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import select
import socket
import struct
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

AF_UNIX = 1
UNIX_PATH_BYTES = 107
WSAEWOULDBLOCK = 10035
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
VIEW_SOCKET = "view.sock"
VIEW_FOLDER = "view"
FRESH_SECONDS = 0.5
RETRY_SECONDS = 3.0
TIMEOUT_SECONDS = 5.0
HOLD_SECONDS = 1.5

LINE_BYTES = 64 * 1024
PICTURE_BYTES = 32 * 1024 * 1024
READ_PIECE = 1024 * 1024
STAND_DOWN_SECONDS = 60.0
DISK_DEVICE = "virtio0"
NOT_RUNNING = "the model's machine is not running"


class _SockaddrUn(ctypes.Structure):
    _fields_ = [("sun_family", ctypes.c_ushort), ("sun_path", ctypes.c_char * (UNIX_PATH_BYTES + 1))]


def connect_unix(path: str, timeout: float) -> socket.socket:
    """A connected stream socket to a Unix socket file, with `timeout` on every call."""
    if hasattr(socket, "AF_UNIX"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            s.connect(path)
        except OSError:
            s.close()
            raise
        return s
    raw_path = os.fsencode(path)
    if len(raw_path) > UNIX_PATH_BYTES:
        raise OSError(f"{path} is too long for a Unix socket path")
    socket.socket().close()
    ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
    ws2.socket.restype = ctypes.c_size_t
    ws2.socket.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    ws2.connect.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    ws2.closesocket.argtypes = [ctypes.c_size_t]
    raw = ws2.socket(AF_UNIX, socket.SOCK_STREAM, 0)
    if raw == ctypes.c_size_t(-1).value:
        raise OSError(ctypes.get_last_error(), "no Unix socket could be made")
    try:
        s = socket.socket(AF_UNIX, socket.SOCK_STREAM, 0, fileno=raw)
    except OSError:
        ws2.closesocket(raw)
        raise
    try:
        s.settimeout(timeout)
        address = _SockaddrUn(AF_UNIX, raw_path)
        if ws2.connect(raw, ctypes.byref(address), ctypes.sizeof(address)) != 0:
            error = ctypes.get_last_error()
            if error != WSAEWOULDBLOCK:
                raise OSError(error, f"could not connect to {path}")
            _, writable, failed = select.select([], [s], [s], timeout)
            if not writable or failed:
                raise TimeoutError(f"no connection to {path} within {timeout:g} seconds")
            error = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error:
                raise OSError(error, f"could not connect to {path}")
    except OSError:
        s.close()
        raise
    return s


def png_size(png: bytes | bytearray) -> tuple[int, int]:
    if png[:8] != PNG_SIGNATURE or png[12:16] != b"IHDR" or len(png) < 24:
        raise ValueError("not a PNG picture")
    return struct.unpack(">II", png[16:24])


@dataclass
class Picture:
    png: bytes | bytearray
    ts: float
    width: int
    height: int


class ScreenUnavailable(Exception):
    """No picture: the machine is not running (`off`), or its control socket did not answer,
    or the window is leaving the socket to an emergency stop."""

    def __init__(self, why: str, off: bool = False):
        super().__init__(why)
        self.off = off


class ScreenView:
    """Pictures of the model's screen through `socket_path`, written by QEMU into
    `folder`. One picture at a time however many pages ask; a picture newer
    than FRESH_SECONDS is handed out again. Each picture, and each look at QEMU's
    state, is one connection of its own, let go as soon as it is done (never kept
    between looks: view.sock is the emergency freeze's last fallback), and no
    longer than `hold` seconds in all."""

    def __init__(self, socket_path: Path, folder: Path, timeout: float = TIMEOUT_SECONDS,
                 hold: float = HOLD_SECONDS, stop_marks: Sequence[Path] = ()):
        self.socket_path = Path(socket_path)
        self.folder = Path(folder)
        self.timeout = timeout
        self.hold = hold



        self.stop_marks = [Path(m) for m in stop_marks]
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._buffer = b""
        self._last: Optional[Picture] = None
        self._failed_at = 0.0
        self._why = ""

    def picture(self) -> Picture:
        with self._lock:
            now = time.time()
            if self._last is not None and now - self._last.ts < FRESH_SECONDS:
                return self._last
            standing = self._standing_down()
            if standing:
                raise ScreenUnavailable(standing)
            if now - self._failed_at < RETRY_SECONDS:
                raise ScreenUnavailable(self._why, off=self._why == NOT_RUNNING)
            try:
                png = self._dump()
                width, height = png_size(png)
            except (OSError, ValueError) as e:
                self._failed_at = time.time()
                self._why = self._reason(e)
                raise ScreenUnavailable(self._why, off=self._why == NOT_RUNNING) from None
            self._last = Picture(png, time.time(), width, height)
            return self._last

    def machine_status(self) -> tuple[Optional[dict], str]:
        """QEMU's own report of its state (QMP `query-status`, which only reads), through the
        window's own socket: (status, "view.sock"), or (None, why). For the three facts
        (harness/stopfacts.py): the window never touches the harness's or the scripts'
        sockets. Like a picture, a connection of its own, let go right after."""
        with self._lock:
            standing = self._standing_down()
            if standing:
                return None, standing
            if time.time() - self._failed_at < RETRY_SECONDS:
                return None, self._why or "view.sock did not answer"
            try:
                answer = self._look(lambda deadline: self._ask(deadline, "query-status"))
            except ScreenUnavailable as e:
                return None, str(e)
            except (OSError, ValueError) as e:
                self._failed_at = time.time()
                self._why = self._reason(e)
                return None, self._why
            return (answer if isinstance(answer, dict) else {}), VIEW_SOCKET

    def snapshot(self, name: str) -> None:
        """QEMU makes a snapshot of the machine's disk as it is at this moment, and the machine goes
        on. Whether it is there is read from the disk file: an answer can come too late."""
        self._change_disk("blockdev-snapshot-internal-sync", name)

    def drop_snapshot(self, name: str) -> None:
        """QEMU deletes one from the disk it has open. Whether it is gone: as above."""
        self._change_disk("blockdev-snapshot-delete-internal-sync", name)

    def _change_disk(self, command: str, name: str) -> None:
        with self._lock:
            if standing := self._standing_down():
                raise ScreenUnavailable(standing)
            with suppress(OSError, ValueError):
                self._look(
                    lambda deadline: self._ask(deadline, command, device=DISK_DEVICE, name=name)
                )

    def _standing_down(self) -> str:
        """Leave the sockets free near a stop mark. Bound clock skew in both directions."""
        now = time.time()
        for mark in self.stop_marks:
            try:
                written = mark.stat().st_mtime
            except OSError:
                continue
            if abs(now - written) < STAND_DOWN_SECONDS:
                if written > now:
                    return "not looked at: an emergency stop mark is just ahead of the clock"
                return (f"not looked at: an emergency stop began less than "
                        f"{STAND_DOWN_SECONDS:g} seconds ago, and the window leaves the model's machine's "
                        f"sockets to it until then")
        return ""

    def _reason(self, e: Exception) -> str:
        if not self.socket_path.exists():
            return NOT_RUNNING
        return f"the model's machine's screen did not answer ({e})"

    def _look(self, work):
        """One connection to view.sock for one piece of `work` (given the moment it must end
        by): made, used and let go, whatever happens, within `hold` seconds."""
        deadline = time.monotonic() + self.hold
        try:
            self._connect(deadline)
            return work(deadline)
        finally:
            self._close()

    def _dump(self) -> bytearray:

        self._require_socket()
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"view-{secrets.token_hex(8)}.png"
        requested = False

        def request(deadline: float) -> None:
            nonlocal requested
            requested = True
            self._ask(deadline, "screendump", filename=str(path), format="png")

        try:
            self._look(request)
            picture = bytearray()
            with open(path, "rb") as f:
                while True:
                    piece = f.read(min(READ_PIECE, PICTURE_BYTES + 1 - len(picture)))
                    if not piece:
                        break
                    picture += piece
                    if len(picture) > PICTURE_BYTES:
                        raise ValueError(f"the picture is larger than {PICTURE_BYTES:,} bytes")
            return picture
        finally:
            if requested:
                with suppress(OSError):
                    path.unlink(missing_ok=True)

    def _require_socket(self) -> None:
        if not self.socket_path.exists():
            raise FileNotFoundError(str(self.socket_path))

    def _connect(self, deadline: float) -> None:
        self._require_socket()

        standing = self._standing_down()
        if standing:
            raise ScreenUnavailable(standing)
        self._buffer = b""
        self._sock = connect_unix(str(self.socket_path), self._left(deadline))
        if "QMP" not in self._read(deadline):
            raise ValueError("the socket did not greet as QMP")
        self._ask(deadline, "qmp_capabilities")

    def _left(self, deadline: float) -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"no answer within {self.hold:g} seconds")
        return min(self.timeout, left)

    def _ask(self, deadline: float, command: str, **arguments: Any) -> Any:
        message: dict[str, Any] = {"execute": command}
        if arguments:
            message["arguments"] = arguments
        assert self._sock is not None
        self._sock.settimeout(self._left(deadline))
        self._sock.sendall(json.dumps(message).encode() + b"\r\n")
        while True:
            reply = self._read(deadline)
            if "return" in reply:
                return reply["return"]
            if "error" in reply:
                error = reply["error"]
                desc = error.get("desc") if isinstance(error, dict) else None
                raise ValueError(f"QEMU refused {command}: {str(desc)[:200]}")


    def _read(self, deadline: float) -> dict:
        """The next line from QEMU as a JSON object: at most LINE_BYTES, by `deadline`."""
        assert self._sock is not None
        while b"\n" not in self._buffer:
            if len(self._buffer) > LINE_BYTES:
                raise ValueError(f"QEMU sent a line longer than {LINE_BYTES:,} bytes")
            self._sock.settimeout(self._left(deadline))
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("QEMU closed the connection")
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\n")
        if len(line) > LINE_BYTES:
            raise ValueError(f"QEMU sent a line longer than {LINE_BYTES:,} bytes")
        try:
            message = json.loads(line)
        except RecursionError:
            raise ValueError("QEMU sent a line nested too deeply to read") from None
        if not isinstance(message, dict):
            raise ValueError("QEMU sent something other than a JSON object")
        return message

    def _close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._buffer = b""

    def close(self) -> None:
        with self._lock:
            self._close()

    def clear_leftovers(self) -> None:
        """Pictures left in the folder by a window that ended mid-picture."""
        try:
            for p in self.folder.glob("view-*.png"):
                p.unlink(missing_ok=True)
        except OSError:
            pass
