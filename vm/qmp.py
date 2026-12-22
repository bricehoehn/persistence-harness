"""Send one command to QEMU's control socket (QMP) and print the answer.

The socket is a Unix socket file (<machine>\\run\\qmp.sock), so it is on no
network at all; Windows protects it like any other file in that folder. Python
3.12 on Windows has no AF_UNIX in its socket module, but Windows itself does,
so the socket is made through Winsock with ctypes and then used as an ordinary
Python socket.

    python -I qmp.py <machine>\\run\\qmp.sock query-status
    python -I qmp.py <machine>\\run\\qmp.sock system_powerdown
    python -I qmp.py <machine>\\run\\qmp.sock hmp info network
"""
from __future__ import annotations

import ctypes
import json
import os
import socket
import sys

AF_UNIX = 1


class _SockaddrUn(ctypes.Structure):
    _fields_ = [("sun_family", ctypes.c_ushort), ("sun_path", ctypes.c_char * 108)]


def connect_unix(path: str, timeout: float = 10.0) -> socket.socket:
    """A connected stream socket to a Unix socket file, on any Windows 10 or later."""
    if hasattr(socket, "AF_UNIX"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(path)
        return s
    socket.socket().close()
    ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
    ws2.socket.restype = ctypes.c_size_t
    ws2.socket.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    ws2.connect.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    ws2.closesocket.argtypes = [ctypes.c_size_t]
    raw = ws2.socket(AF_UNIX, socket.SOCK_STREAM, 0)
    if raw == ctypes.c_size_t(-1).value:
        raise OSError(ctypes.get_last_error(), "could not make a Unix socket")
    address = _SockaddrUn(AF_UNIX, os.fsencode(path))
    if ws2.connect(raw, ctypes.byref(address), ctypes.sizeof(address)) != 0:
        error = ctypes.get_last_error()
        ws2.closesocket(raw)
        raise OSError(error, f"could not connect to {path}")
    s = socket.socket(AF_UNIX, socket.SOCK_STREAM, 0, fileno=raw)
    s.settimeout(timeout)
    return s


class ReplyClosed(ConnectionError):
    """EOF while awaiting a reply, distinct from a failed send."""


class Qmp:
    def __init__(self, path: str, timeout: float = 10.0):
        self.sock = connect_unix(path, timeout)
        self.lines = self.sock.makefile("rb")
        greeting = self._read()
        if "QMP" not in greeting:
            raise OSError("the socket did not greet as QMP")
        self.version = greeting["QMP"].get("version", {}).get("qemu", {})
        self.ask("qmp_capabilities")

    def _read(self) -> dict:
        line = self.lines.readline()
        if not line:
            raise ReplyClosed("QEMU closed the connection")
        return json.loads(line)

    def ask(self, command: str, **arguments):
        message = {"execute": command, **({"arguments": arguments} if arguments else {})}
        self.sock.sendall(json.dumps(message).encode() + b"\r\n")
        while True:
            reply = self._read()
            if "return" in reply:
                return reply["return"]
            if "error" in reply:
                raise RuntimeError(f"{command}: {reply['error'].get('desc')}")


    def events(self):
        """Yield QEMU's events as they come, until QEMU closes the connection."""
        self.sock.settimeout(None)
        while True:
            try:
                message = self._read()
            except (ConnectionError, OSError):
                return
            if "event" in message:
                yield message

    def close(self) -> None:
        self.lines.close()
        self.sock.close()


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    path, command = sys.argv[1], sys.argv[2]
    if command == "hmp":
        command, arguments = "human-monitor-command", {"command-line": " ".join(sys.argv[3:])}
    else:
        arguments = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
    q = Qmp(path)
    try:
        answer = q.ask(command, **arguments)
    except ReplyClosed:
        if command != "quit":
            raise
        answer = "connection closed after quit request"
    finally:
        q.close()
    print(answer if isinstance(answer, str) else json.dumps(answer, indent=1))


if __name__ == "__main__":
    main()
