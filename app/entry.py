"""The entry for the owner's other devices, behind Tailscale Serve: open only while remote access is
on (app/remote.py opens and closes it).

A request gets further only if all of this holds, and no header is believed before the first:
  - the connection was made by Tailscale's own service on this PC, so no other program here can
    write the headers below itself;
  - Tailscale names one caller, and it is the login this PC is signed in with (asked at the
    request, at most 30 seconds old; signed out or switched off: nobody gets in). Serve sets that
    header itself and drops one the caller sent; it sets none for the public internet (Funnel);
  - it did not start on this PC, where Tailscale would name the owner for any program. Such a one
    is refused with our mark, by which "Test" sees that the whole way works;
  - it asks for exactly this address, and nothing says that it comes from another website.
Whoever fails is told nothing. After that it depends on the device:
  - one that was not added sees the page for giving a code, and nothing else. Only a few of them
    are answered at a time, and not for long, so that a stop from an added one always has room;
  - one that was added gets what AFAR names for its role. What stands in PC_ONLY, or nowhere, is
    refused, and what changes something needs this address as its origin and the key of the page.
Nothing of the caller's own headers about sites, Tailscale or a proxy is passed on, so the page
server never takes it for a request made at the PC."""

import contextlib
import ctypes
import html
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from functools import partial
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

from ui import access
from ui.application import DEVICE_HEADER

from . import devices as devices_
from . import howto, own, remote
from .front import HTML, OWN, PASS_UP, WAITING, Front, Handler, _connected_by

COOKIE = "__Host-app_device"
COOKIE_SECONDS = 400 * 86400
PAIR = "/api/pair"
WHO_SECONDS, WHO_AGAIN = 30.0, 2.0
SERVICE_SECONDS, SERVICE_AGAIN = 10.0, 1.0
BODY_SECONDS = 600.0
REFUSED_SECONDS = 30.0
OPEN_SECONDS = 5.0
MAX_REFUSED = 64 * 1024 * 1024

STRANGERS, STRANGER_SECONDS = 12, 10.0
STATIC = Path(__file__).resolve().parent / "static"
SHARED = Path(access.__file__).resolve().parent / "static"
JS, CSS = "text/javascript; charset=utf-8", "text/css; charset=utf-8"

UNKNOWN = {
    "/static/pair.js": (STATIC / "pair.js", JS),
    "/static/theme.js": (SHARED / "theme.js", JS),
    "/static/style.css": (SHARED / "style.css", CSS),
}
REMOVED = "This device is not added on the PC, or it was removed there. Load this page again."
UNREAD = "The list of devices on the PC could not be read. Try again in a moment."
AT_THE_PC = "This can only be done at the PC."
ELSEWHERE = (
    "Open this page yourself",
    "It does not open from a link on another website. Type its address, or use your bookmark.",
)
OTHER_SITE = "from another website"
NOT_SET_UP = "Setup is open at the PC. The page comes when that is finished."
THIS_PC = "from this PC itself"




ENDED = {
    "Clear-Site-Data": '"cache", "storage"',
    "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict",
}


def _paths(text: str) -> frozenset[str]:
    return frozenset(text.split())



AFAR = {
    "GET": _paths(
        """
        / /static/access.js /static/app.js /static/automation.js /static/change.js
        /static/connection.js /static/flow.js /static/machine.js /static/notices.js
        /static/phone.js /static/app.webmanifest /static/view.webmanifest /static/icon-180.png
        /static/icon-192.png /static/icon-512.png /static/icon-maskable.png /sw.js
        /static/qr.js /static/remote.js /static/style.css /static/theme.js /static/view.js
        /api/access /api/access/history /api/alarms /api/alerts
        /api/automation /api/away /api/backups /api/bookmarks /api/bookmarks/items
        /api/checkpoints /api/contexts /api/contexts/handover /api/diagnostics
        /api/diagnostics/runs /api/diagnostics/setups /api/draft-opening /api/egress
        /api/health /api/hostlog /api/item /api/items /api/journal /api/life /api/live
        /api/machine /api/mail /api/notes /api/notes/diff /api/notes/text /api/picture/
        /api/poll /api/prompts /api/run-drafts /api/run-library /api/screen /api/search
        /api/stats /api/stop-work /api/storage /api/timeline /api/timeline/since /api/view
        """
    ),
    "POST": _paths(
        """
        /api/access/end /api/automation/cancel /api/automation/change /api/automation/checks
        /api/automation/create /api/backups/verify /api/bookmarks /api/bookmarks/remove
        /api/checkpoints /api/checkpoints/branch /api/checkpoints/rename
        /api/checkpoints/schedule /api/compose /api/draft-opening
        /api/mail/read /api/pc /api/power/emergency
        /api/power/emergency-progress /api/power/start /api/power/start-progress /api/run/allow-start
        /api/power/stop /api/power/stop-model /api/power/stop-progress /api/prompts
        /api/prompts/hide /api/run-drafts /api/send
        """
    ),
}



PC_ONLY = {
    "GET": _paths(
        """
        /api/app/backups
        /api/approval /api/draft-options /api/draft-policy /api/model-preferences /api/models
        /api/private-export /api/run-choices /api/run-metadata /api/run-trash
        """
    ),
    "POST": _paths(
        """
        /api/access/create /api/access/history/clear /api/app/backups
        /api/app/backups/return /api/app/backups/run /api/app/machine-off
        /api/app/machine-off-progress /api/approval /api/checkpoints/delete
        /api/checkpoints/restore /api/draft-model /api/draft-options
        /api/draft-options/preview /api/draft-policy /api/machine /api/model-check
        /api/model-preferences /api/observation
        /api/run-choices /api/run-copy /api/run-metadata /api/run-prepare /api/run-trash
        """
    ),
}
HERE_ONLY = (
    devices_.ROUTES | remote.ROUTES | own.ROUTES
)


def allowed(role: str, method: str, path: str) -> bool:
    known = "/api/picture/" if path.startswith("/api/picture/") else path
    return known in AFAR.get(method, ()) and access.may(role, path)





class Service:
    """Whether a connection was made by Tailscale's service: its own process, or the one child
    that it starts of its own program. Windows says so, not the caller."""

    def __init__(self, name: str = "Tailscale", program: str = "tailscaled.exe"):
        self._name, self._program = name, program
        self._pids: set[int] = set()
        self._looked = -SERVICE_SECONDS
        self._guard = threading.Lock()

    def made(self, port: int, to: int) -> bool:
        pid = _connected_by(port, to)
        if pid is None:
            return False
        with self._guard:
            age = time.monotonic() - self._looked
            if age >= SERVICE_SECONDS or (pid not in self._pids and age >= SERVICE_AGAIN):
                self._pids, self._looked = self._look(), time.monotonic()
            return pid in self._pids

    def _look(self) -> set[int]:
        if not (service := service_process(self._name)):
            return set()

        found = {
            pid
            for pid, parent, program in programs()
            if parent == service and program.lower() == self._program
        }
        return {service} | (found & of_services())


def service_process(name: str) -> int:
    """The process of a service that runs now, or 0."""
    api = ctypes.WinDLL("advapi32")
    api.OpenSCManagerW.restype = api.OpenServiceW.restype = wintypes.HANDLE
    api.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    api.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    api.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    api.QueryServiceStatusEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    manager = api.OpenSCManagerW(None, None, 1)
    service = api.OpenServiceW(manager, name, 4) if manager else None
    try:
        said, size = (wintypes.DWORD * 9)(), wintypes.DWORD()
        known = service and api.QueryServiceStatusEx(
            service, 0, said, ctypes.sizeof(said), ctypes.byref(size)
        )
        return said[7] if known else 0
    finally:
        for handle in (service, manager):
            if handle:
                api.CloseServiceHandle(handle)


class _PROGRAM(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t),
        ("module", wintypes.DWORD),
        ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD),
        ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD),
        ("name", wintypes.WCHAR * 260),
    ]


def programs() -> list[tuple[int, int, str]]:
    """Every program on this PC: its number, its parent's and its file's name."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(kernel, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROGRAM)]
    listed = kernel.CreateToolhelp32Snapshot(2, 0)
    if listed in (None, wintypes.HANDLE(-1).value):
        return []
    found, one = [], _PROGRAM(ctypes.sizeof(_PROGRAM))
    try:
        more = kernel.Process32FirstW(listed, ctypes.byref(one))
        while more:
            found.append((one.pid, one.parent, one.name))
            more = kernel.Process32NextW(listed, ctypes.byref(one))
    finally:
        kernel.CloseHandle(listed)
    return found


class _LISTED(ctypes.Structure):
    _fields_ = [
        ("session", wintypes.DWORD),
        ("pid", wintypes.DWORD),
        ("name", ctypes.c_void_p),
        ("user", ctypes.c_void_p),
    ]


def of_services() -> set[int]:
    """The programs in session 0, where Windows keeps its services."""
    api = ctypes.WinDLL("wtsapi32")
    api.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    rows, count = ctypes.POINTER(_LISTED)(), wintypes.DWORD()
    if not api.WTSEnumerateProcessesW(None, 0, 1, ctypes.byref(rows), ctypes.byref(count)):
        return set()
    try:
        return {row.pid for row in rows[: count.value] if row.session == 0}
    finally:
        api.WTSFreeMemory(rows)


def session_of(pid: int) -> int | None:
    """The sign-in a program belongs to. None also for a service, which an ordinary program is not
    told about here."""
    session = ctypes.c_ulong()
    known = ctypes.WinDLL("kernel32").ProcessIdToSessionId(pid, ctypes.byref(session))
    return session.value if known else None


class Login:
    """Whose PC this is, as Tailscale says now."""

    def __init__(self, ask: Callable[[], remote.SignedIn | None]):
        self._ask, self._said, self._asked = ask, None, -WHO_SECONDS
        self._guard = threading.Lock()

    def who(self) -> remote.SignedIn | None:
        with self._guard:
            age = time.monotonic() - self._asked
            if age >= (WHO_SECONDS if self._said else WHO_AGAIN):
                self._said = self._ask()
                self._asked = time.monotonic()
            return self._said





class RemoteFront(Front):
    """The Front of this entry. Its page, words and quitting are the local one's."""

    body_seconds = BODY_SECONDS

    def __init__(self, port: int, entry: "Entry"):
        self.entry, self.local = entry, entry.local
        self.devices, self.service, self.login = entry.devices, entry.service, entry.login
        self._lines_open: dict[socket.socket, str] = {}
        self._closed = False
        self._holding = threading.Lock()
        self.strangers = threading.BoundedSemaphore(STRANGERS)
        super().__init__(port, self.local.page, {}, self.local.words, RemoteHandler)
        self.away = self.local.away
        self.page_key = entry.page_key

    def name(self, host: str, port: int) -> None:
        self.host = host
        self.address = host if port == remote.PORTS[0] else f"{host}:{port}"
        self.origin = f"https://{self.address}"

    def admits(self, port: int) -> bool:
        return self.service.made(port, self.server_port)

    def change(self):
        return self.local.change()



    def holds(self, line: socket.socket, device: str = "") -> bool:
        """False once the entry is closed."""
        with self._holding:
            if not self._closed:
                self._lines_open[line] = device
            return not self._closed

    def lets_go(self, line: socket.socket) -> None:
        with self._holding:
            self._lines_open.pop(line, None)

    def cut(self, device: str | None = None) -> None:
        """Ends the open connections of this device, or all. What was passed on already goes on."""
        with self._holding:
            self._closed = self._closed or device is None
            lines = [x for x, owner in self._lines_open.items() if device in (None, owner)]
            for line in lines:
                with contextlib.suppress(OSError):
                    line.shutdown(socket.SHUT_RDWR)

    def tell(self, why: str) -> None:
        """Each kind of refusal once, without a name or an address."""
        if why not in self._told:
            self._told.add(why)
            if sys.stderr is not None:
                sys.stderr.write(f"entry refused: {why}\n")
                sys.stderr.flush()


class RemoteHandler(Handler):
    server: RemoteFront
    pass_up = PASS_UP
    _device: devices_.Device | None = None
    _stranger_place = False
    _ours = False

    def setup(self) -> None:
        super().setup()
        if not self.server.holds(self.connection):
            raise ConnectionResetError

    def finish(self) -> None:
        self.server.lets_go(self.connection)
        try:
            super().finish()
        finally:
            if self._stranger_place:
                self.server.strangers.release()



    def _stranger(self) -> str | None:
        """Why this request goes no further. (That Tailscale made the connection was looked at
        before anything of it was read.)"""
        front, one = self.server, {}
        if (now := front.login.who()) is None:
            return "Tailscale does not say who the owner is"
        for name in ("Tailscale-User-Login", "Host", "X-Forwarded-For"):
            if len(got := self.headers.get_all(name, [])) != 1:
                return f"not exactly one {name}"
            one[name] = got[0].strip().lower()
        if one["Tailscale-User-Login"] != now.login:
            return "another login"
        if "Tailscale-Funnel-Request" in self.headers:
            return "from the internet"
        if one["Host"] != front.address or now.host != front.host:
            return "another host name"
        origin = self.headers.get_all("Origin", [])
        site = self.headers.get_all("Sec-Fetch-Site", [])
        if origin not in ([], [front.origin]) or site not in ([], ["same-origin"], ["none"]):
            return OTHER_SITE
        if self.command == "POST" and origin != [front.origin]:
            return "a change without its origin"
        if self._odd():
            return "a request of another form"
        return THIS_PC if one["X-Forwarded-For"] in now.addresses else None

    def _route(self) -> None:
        if why := self._stranger():
            self.server.tell(why)
            link = (self.command, self.path, self.headers.get("Sec-Fetch-Mode"))
            if why == OTHER_SITE and link == ("GET", "/", "navigate"):
                return self._words(HTTPStatus.FORBIDDEN, *ELSEWHERE)
            mark = {remote.MARK_HEADER: self.server.entry.mark} if why == THIS_PC else {}
            return self._answer(HTTPStatus.FORBIDDEN, b"", "text/plain", mark)
        self._ours = True
        return super()._route()

    def _foreign(self) -> None:
        """Asked already, by _stranger()."""

    def _owner(self) -> bool:
        return self._device is not None and self._device.role == access.OWNER

    def _expected(self) -> bool:
        return self._device is not None

    def _view_key(self) -> str:
        return self._cookie(COOKIE)

    def _page_key_for(self, _path: str) -> bool:
        return self._device is not None



    def _find(self, path: str) -> Callable | None:
        front = self.server
        if not front.devices.load():
            return partial(self._refuse, HTTPStatus.SERVICE_UNAVAILABLE, UNREAD)
        self._device = device = front.devices.known(self._cookie(COOKIE))
        if device is None:
            return self._for_unknown(path)
        front.holds(self.connection, device.id)
        if not front.devices.still(device):
            raise ConnectionResetError
        return self._for_device(device, path)

    def _for_device(self, device: devices_.Device, path: str) -> Callable | None:
        if self.server.local.setup is not None:
            return partial(self._refuse, HTTPStatus.SERVICE_UNAVAILABLE, NOT_SET_UP)
        if allowed(device.role, self.command, path):
            if path == "/":
                self.path = "/"
            return self._page
        file = self.command == "GET" and (path in howto.FILES or path in WAITING)
        if file and device.role == access.OWNER:
            return self._file
        self._device = None
        if path in PC_ONLY.get(self.command, ()) or path in HERE_ONLY or path.startswith(OWN):
            return partial(self._refuse, HTTPStatus.FORBIDDEN, AT_THE_PC)
        if device.role == access.VIEW and allowed(access.OWNER, self.command, path):
            state = {access.STATE_HEADER: "view-only"}
            return partial(self._refuse, HTTPStatus.FORBIDDEN, "This device only views.", state)
        return None

    def _for_unknown(self, path: str) -> Callable:
        self._stranger_place = self.server.strangers.acquire(blocking=False)
        if not self._stranger_place:
            raise ConnectionResetError
        asked = self.command, path

        ended = ENDED if self._cookie(COOKIE) else {}
        if asked == ("GET", "/"):
            return partial(self._pair_page, ended)
        if self.command == "GET" and path in UNKNOWN:
            file, kind = UNKNOWN[path]
            return lambda: self._answer(HTTPStatus.OK, file.read_bytes(), kind)
        if asked == ("POST", PAIR):
            return self._pair
        state = {access.STATE_HEADER: "device"}
        return partial(self._refuse, HTTPStatus.FORBIDDEN, REMOVED, {**state, **ended})

    def _pair_page(self, ended: dict[str, str]) -> None:
        kind = access.device_of(self.headers.get("User-Agent", "")).partition(",")[0]
        name = "" if kind == "Unknown device" else kind
        page = (STATIC / "pair.html").read_text("utf-8").replace("{{NAME}}", html.escape(name))
        self._answer(HTTPStatus.OK, page.encode(), HTML, ended)

    def _pair(self) -> None:
        if (given := self._fields()) is None:
            return None
        code, name = given.get("code"), given.get("name")
        if type(code) is not str or type(name) is not str:
            return self._refuse(HTTPStatus.BAD_REQUEST, "that request was not understood")
        try:
            key = self.server.devices.redeem(code, name, self.headers.get("User-Agent", ""))
        except access.AccessUnavailable:
            return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, UNREAD)
        except access.AccessError as error:
            return self._refuse(HTTPStatus.BAD_REQUEST, str(error))
        return self._json({"added": True}, extra=[("Set-Cookie", _kept(key))])

    def _body_seconds(self) -> float:
        return STRANGER_SECONDS if self._stranger_place else super()._body_seconds()

    def _headers(self, page, body: bytes | None) -> dict[str, str]:
        """The page server's history says which device it was, and its page offers only what can be
        done from there. What the device itself sent under this name is not passed on."""
        name = quote(self._device.name) if self._device is not None else ""
        return {**super()._headers(page, body), DEVICE_HEADER: name}

    def _more_headers(self) -> list[tuple[str, str]]:
        """The cookie lasts as long as the device is used."""
        return [("Set-Cookie", _kept(self._cookie(COOKIE)))] if self.path == "/" else []

    def _answer(self, status: int, body: bytes, kind: str, extra=()) -> None:
        if self._ours and self._unread and self._unread <= MAX_REFUSED:
            self._timed.allow(STRANGER_SECONDS if self._stranger_place else REFUSED_SECONDS)
            with contextlib.suppress(TimeoutError):
                while self._unread and (piece := self.rfile.read1(min(self._unread, 65536))):
                    self._unread -= len(piece)
        super()._answer(status, body, kind, extra)


def _kept(key: str) -> str:
    return f"{COOKIE}={key}; Path=/; Max-Age={COOKIE_SECONDS}; HttpOnly; Secure; SameSite=Strict"


class Entry:
    """What app/remote.py opens and closes. `mark` is that of its Remote."""

    def __init__(
        self,
        local: Front,
        devices: devices_.Devices,
        login: Login,
        *,
        service: Service | None = None,
        port: int = remote.ENTRY_PORT,
    ):
        self.local, self.devices, self.login = local, devices, login
        self.service, self.port = service or Service(), port
        self.mark = ""
        self.page_key = secrets.token_urlsafe(
            32
        )
        self._front: RemoteFront | None = None
        self._turn = threading.Lock()
        devices.removed = self.cut

    def open(self, host: str, port: int) -> bool:
        """False when another program has the port. Called while open, it takes the new name."""
        with self._turn:
            if self._front is None and (made := self._listen()) is not None:
                made.name(host, port)
                threading.Thread(target=made.serve_forever, args=(0.2,), daemon=True).start()
                self._front = made
            elif self._front is not None:
                self._front.name(host, port)
            return self._front is not None

    def _listen(self) -> RemoteFront | None:
        until = time.monotonic() + OPEN_SECONDS
        while True:
            with contextlib.suppress(OSError):
                return RemoteFront(self.port, self)
            if time.monotonic() > until:
                return None
            time.sleep(0.2)

    def close(self) -> None:
        """At once, open pages included."""
        with self._turn:
            front, self._front = self._front, None
            if front is not None:
                front.cut()
                front.shutdown()
                front.server_close()

    def cut(self, device: str) -> None:
        if (front := self._front) is not None:
            front.cut(device)
