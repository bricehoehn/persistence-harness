"""The one fixed address of the application on 127.0.0.1, in front of the page server active now.

The page server changes its port and its key with each start and each run. A browser never sees
either: the front admits a request, puts the page server's key in, passes the request on and
streams the answer back. So the address and the owner's session outlast a change of run.

A request goes on only if all of this holds:
  - the program that made the connection runs as this Windows user. A cookie of 127.0.0.1 goes to
    every port of the PC, so a cookie alone would not keep another user's program out;
  - it asks for exactly this address (no other name can be pointed at it), nothing says that it
    comes from another website, and it did not come through a proxy;
  - its path is in the entry's table. What is not named there is refused;
  - what changes something carries the session's cookie and the key of the page. Both are checked
    before the body is read. They outlast a new start of the program, so that an open tab goes on,
    but not the end of the window's program, which alone keeps them (Host._take_keys).
A request without the session gets no further than this: view-only links are gone since 1.1.0.

This entry is for this PC. The one for the owner's other devices (entry.py) is another Front with
its own judgement of who asks. Whoever it lets in goes through the same table (Handler._find), so a
route added here or in ui/access.py is there for them too. Nothing here is needed by a stop that
does not come through the page."""

import ctypes
import hmac
import html
import http.client
import io
import json
import re
import secrets
import socket
import sys
import threading
import time
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from ctypes import wintypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import parse_qs, urlsplit

from app import howto
from ui import access
from ui.run_choices import _FORWARDED
from ui.server import (
    CLOSED,
    CLOSED_CSP,
    CLOSED_PAGE,
    HOST,
    MAX_BODY,
    OWNER_POST_LIMITS,
    SAFETY_HEADERS,
    TOKEN_HEADER,
)
from ui.transition import PROGRESS, STOPS

KEY_HEADER = "X-Host-Key"
COOKIE = "app_key"
OWN = "/host/"
TICKET, ENTER = "/host/ticket", "/host/enter"
ALWAYS_ROOM = STOPS | PROGRESS | {"/host/stop-run", "/host/quit", "/api/app/quit"}
CONNECTIONS = 128
PLACES, STOP_PLACES = 56, 8
LARGE, LARGE_AT_ONCE = 1024 * 1024, 2
SMALL = 4096
HEAD_SECONDS = 10.0
BODY_SECONDS = 30.0
SEND_SECONDS = 30.0
FIRST_SECONDS = 12.0
BESIDE = "beside"
PAGE_SECONDS = 180.0
CONNECT_SECONDS = 5.0
TICKET_SECONDS = 60.0
TICKETS = 20
FAULTS = 50
DROP_SECONDS = 5.0
PIECE = 65536
STATIC = Path(__file__).resolve().parent / "static"

WAITING = {
    "/static/waiting.js": "text/javascript; charset=utf-8",
    "/static/waiting.css": "text/css; charset=utf-8",
}
PASS_UP = (
    *("Content-Type", "Accept", "Accept-Language", "User-Agent", "Range"),
    *("Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"),
)
_NOT_BACK = {
    "set-cookie",
    "connection",
    "transfer-encoding",
    "content-length",
    "server",
    "date",
    "keep-alive",
}
JSON, HTML = "application/json; charset=utf-8", "text/html; charset=utf-8"
NO_PAGE = "The page does not answer at the moment. A run that is working is not affected."
USED_ENTRY = (
    "This address does not work",
    "It opens the page once, within a minute. Open it again from the program's window or icon.",
)





def _connected_by(port: int, to: int) -> int | None:
    """The process that holds the connection from port to port here, in Windows' own table."""
    table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    size = wintypes.DWORD(0)
    for _ in range(5):
        rows = ctypes.create_string_buffer((size.value + 4096) & ~3)
        size.value = len(rows)
        if table(rows, ctypes.byref(size), False, socket.AF_INET, 5, 0) == 0:
            break
    else:
        return None
    here = int.from_bytes(socket.inet_aton(HOST), "little")
    words = memoryview(rows).cast("B").cast("I")
    wanted = (here, socket.htons(port), here, socket.htons(to))
    for at in range(1, 1 + 6 * words[0], 6):
        _, local, local_port, remote, remote_port, pid = words[at : at + 6]
        if (local, local_port & 0xFFFF, remote, remote_port & 0xFFFF) == wanted:
            return pid
    return None


def _user_of(pid: int | None) -> bytes | None:
    """The account a program runs as (its SID). None for this very process: itself."""
    kernel = ctypes.WinDLL("kernel32")
    advapi = ctypes.WinDLL("advapi32")
    kernel.GetCurrentProcess.restype = kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    advapi.GetLengthSid.argtypes = [ctypes.c_void_p]
    process = kernel.GetCurrentProcess() if pid is None else kernel.OpenProcess(0x1000, False, pid)
    if not process:
        return None
    token = wintypes.HANDLE()
    try:
        if not advapi.OpenProcessToken(process, 0x8, ctypes.byref(token)):
            return None
        said, size = ctypes.create_string_buffer(256), wintypes.DWORD()
        if not advapi.GetTokenInformation(token, 1, said, len(said), ctypes.byref(size)):
            return None
        sid = ctypes.c_void_p.from_buffer(said).value
        return ctypes.string_at(sid, advapi.GetLengthSid(sid))
    finally:
        if token:
            kernel.CloseHandle(token)
        if pid is not None:
            kernel.CloseHandle(process)


class Neighbours:
    """Whether a connection was made by a program of this Windows user. Not known counts as no."""

    def __init__(self):
        self.user = _user_of(None)

    def ours(self, port: int, to: int) -> bool:
        pid = _connected_by(port, to)
        return pid is not None and self.user is not None and _user_of(pid) == self.user





class _Timed(io.RawIOBase):
    """What the browser sends, up to one moment for all of it: slow drops do not add time."""

    def __init__(self, connection, seconds: float):
        self._connection = connection
        self.allow(seconds)

    def allow(self, seconds: float) -> None:
        self._until = time.monotonic() + seconds

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        left = self._until - time.monotonic()
        if left <= 0:
            raise TimeoutError
        self._connection.settimeout(left)
        return self._connection.recv_into(buffer)


class Front(ThreadingHTTPServer):
    """page(): the active page server (port, token, cookie_name, origin), or None. Never waits.
    native: what the window may ask, {(method, path): function}; a function takes the query or the
    body and gives the answer, with what is to be done once it is sent, or None.
    setup: None, or while no run exists an object with routes (a set of paths) and
    answer(method, path, query, body, key) -> (status, bytes, content type). What it leaves going
    on after an answer it names to the host (NotSetUp in host.py)."""

    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    routes = access.ROUTES.keys() - {access.CREATE_ROUTE, access.VIEW_ROUTE}
    body_seconds = BODY_SECONDS
    peer_checker = Neighbours

    def __init__(self, port: int, page: Callable, native: dict, words: Callable, handler=None):
        self.page, self.native, self.words = page, native, words
        self.setup = None
        self.away = None


        self.hosted: dict[str, Callable] = {}
        self.raw: dict[str, int] = {}
        self.also_in_setup: frozenset[str] = frozenset()
        self.late: Callable[[], bool] = lambda: False
        self.key = secrets.token_urlsafe(32)
        self.page_key = secrets.token_urlsafe(32)
        self.session = secrets.token_urlsafe(32)
        self.neighbours = self.peer_checker()
        self._tickets: dict[str, float] = {}
        self._guard = threading.Lock()
        self._lines = threading.BoundedSemaphore(CONNECTIONS)
        self._places = threading.BoundedSemaphore(PLACES)
        self._stop_places = threading.BoundedSemaphore(STOP_PLACES)
        self.large = threading.BoundedSemaphore(LARGE_AT_ONCE)
        self._told: set[str] = set()
        self._changing = 0
        self._closing = False
        self._rest = threading.Condition()
        super().__init__((HOST, port), handler or Handler)
        self.address = f"{HOST}:{self.server_port}"
        self.origin = f"http://{self.address}"

    def server_bind(self) -> None:
        """Without asking for this computer's name, as HTTPServer does: that can take many seconds."""
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]



    def verify_request(self, _request, client_address) -> bool:
        return self.admits(client_address[1]) and self._lines.acquire(blocking=False)

    def admits(self, port: int) -> bool:
        """Whether whoever connects from this port may speak at all."""
        return self.neighbours.ours(port, self.server_port)

    def process_request(self, request, client_address) -> None:
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._lines.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._lines.release()

    def handle_error(self, _request, _client_address) -> None:
        """Each fault once, without what was asked for: an address can hold a key."""
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionError, TimeoutError)):
            return
        last = traceback.extract_tb(error.__traceback__)[-1]
        said = f"{type(error).__name__} in {last.name}, line {last.lineno}"
        if said not in self._told and len(self._told) < FAULTS:
            self._told.add(said)
            sys.stderr.write(f"front: {said}\n")
            sys.stderr.flush()

    @contextmanager
    def place(self, stop: bool):
        """One of the places for requests at work; a stop has some that nothing else takes."""
        for gate in (self._stop_places, self._places) if stop else (self._places,):
            if gate.acquire(blocking=False):
                try:
                    yield True
                finally:
                    gate.release()
                return
        yield False

    def knows(self, path: str) -> bool:
        return path in self.routes or any(
            known.endswith("/") and known != "/" and path.startswith(known) for known in self.routes
        )

    @contextmanager
    def change(self):
        """Something is changed from the page. False once the program ends."""
        with self._rest:
            free = not self._closing
            self._changing += free
        try:
            yield free
        finally:
            with self._rest:
                self._changing -= free
                self._rest.notify_all()

    def in_setup(self):
        """What answers while no run's page does, or None."""
        return self.setup

    def close_changes(self, closed: bool = True, seconds: float = 10.0) -> bool:
        """Nothing new is started from the page, and what was asked for before has been answered."""
        with self._rest:
            self._closing = closed
            return self._rest.wait_for(lambda: not (closed and self._changing), seconds)

    def ticket(self) -> str:
        """Opens the page once, soon."""
        now, ticket = time.monotonic(), secrets.token_urlsafe(32)
        with self._guard:
            kept = [(t, end) for t, end in self._tickets.items() if end > now]
            self._tickets = {**dict(kept[1 - TICKETS :]), ticket: now + TICKET_SECONDS}
        return ticket

    def redeem(self, ticket: str) -> bool:
        with self._guard:
            return self._tickets.pop(ticket, 0.0) > time.monotonic()


def _same(given: str, key: str) -> bool:
    return hmac.compare_digest(given.encode("utf-8", "replace"), key.encode())


def _machine_too(body: bytes | None) -> bool:
    """Whether this stop is to shut the machine down as well: only when it says so."""
    try:
        return json.loads(body or b"{}").get("machine") is True
    except (ValueError, AttributeError, RecursionError):
        return False


class Handler(BaseHTTPRequestHandler):
    server: Front
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "app", ""

    def setup(self) -> None:
        super().setup()
        self.rfile.close()
        self._timed = _Timed(self.connection, HEAD_SECONDS)
        self.rfile = io.BufferedReader(self._timed, PIECE)

    def log_message(self, *_args) -> None:
        """Nothing: an address can hold a key."""



    def _answer(self, status: int, body: bytes, kind: str, extra=()) -> None:
        self.close_connection = True
        self.connection.settimeout(SEND_SECONDS)
        self.send_response(status)
        headers = {
            **SAFETY_HEADERS,
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Connection": "close",
            **dict(extra),
        }
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, status: int = HTTPStatus.OK, extra=()) -> None:
        self._answer(status, json.dumps(value).encode(), JSON, extra)

    def _words(self, status: int, title: str, words: str, extra=()) -> None:
        body = CLOSED_PAGE % (html.escape(title), html.escape(words))
        extra = {"Content-Security-Policy": CLOSED_CSP, **dict(extra)}
        self._answer(status, body.encode(), HTML, extra)

    def _refuse(self, status: int, why: str, extra=()) -> None:
        self._json({"error": why}, status, extra)

    def _no_key(self) -> None:
        state = {access.STATE_HEADER: "key"}
        if self.command == "GET" and self._url.path == "/":
            return self._words(HTTPStatus.FORBIDDEN, *CLOSED["key"], state)
        return self._refuse(HTTPStatus.FORBIDDEN, "refused: no key of this page", state)



    def _foreign(self) -> tuple[int, str] | None:
        """Why this request is not one of this address."""
        headers, front = self.headers, self.server
        if headers.get_all("Host") != [front.address]:
            return HTTPStatus.MISDIRECTED_REQUEST, f"open the page at {front.origin}"
        if any(name.lower().startswith(_FORWARDED) for name in headers):
            return HTTPStatus.FORBIDDEN, "refused: this request came through a proxy"
        if headers.get_all("Origin", []) not in ([], [front.origin]) or headers.get_all(
            "Sec-Fetch-Site", []
        ) not in ([], ["same-origin"], ["none"]):
            return HTTPStatus.FORBIDDEN, "refused: this request came from another site"
        if self._odd():
            return HTTPStatus.BAD_REQUEST, "a request of another form"
        return None

    def _odd(self) -> bool:
        return not re.fullmatch(r"/[!-~]*", self.path) or any(
            name in self.headers for name in ("Transfer-Encoding", "Upgrade")
        )

    def _cookie(self, name: str) -> str:
        """Read by hand: a cookie another program of this PC set may not follow the rules."""
        for part in "; ".join(self.headers.get_all("Cookie", [])).split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def _owner(self) -> bool:
        return _same(self._cookie(COOKIE), self.server.session)

    def _expected(self) -> bool:
        """Whether to say how the page stands while there is none."""
        return self._owner()

    def _asker(self):
        """Which added device asks. None: this PC."""
        return None

    def _may_change(self) -> bool:
        return (
            self._owner()
            and self.headers.get_all("Origin") == [self.server.origin]
            and _same(self.headers.get(TOKEN_HEADER, ""), self.server.page_key)
        )



    def do_GET(self) -> None:
        self._request()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = do_GET

    def _request(self) -> None:
        sizes = self.headers.get_all("Content-Length") or ["0"]
        good = len(sizes) == 1 and re.fullmatch("[0-9]{1,12}", sizes[0])
        self._unread = int(sizes[0]) if good and "Transfer-Encoding" not in self.headers else None
        try:
            self._route()
        except (ConnectionError, TimeoutError):
            self._unread = 0
        finally:
            self.close_connection = True
            self._drop_body()

    def _route(self) -> None:
        front = self.server
        if refused := self._foreign():
            return self._refuse(*refused)
        if self.command not in ("GET", "POST"):
            return self._refuse(HTTPStatus.METHOD_NOT_ALLOWED, "not here")
        self._url = urlsplit(self.path)
        path = self._url.path
        if (answer := self._find(path)) is None:
            return self._refuse(HTTPStatus.NOT_FOUND, "there is nothing here")
        if self.command == "POST" and self._page_key_for(path) and not self._may_change():
            return self._no_key()
        with front.place(path in ALWAYS_ROOM) as free:
            if not free:
                return self._refuse(
                    HTTPStatus.SERVICE_UNAVAILABLE, "too many requests at once: try again"
                )
            return answer()

    def _find(self, path: str) -> Callable | None:
        """What answers this request, if anything does."""
        front = self.server
        if path.startswith(OWN):
            return self._own(path)
        if path in howto.FILES or path in WAITING:
            return self._file if self.command == "GET" else None
        if (setup := front.in_setup()) is not None:
            if path in front.hosted and path in front.also_in_setup:
                return self._hosted
            return self._setup if path in setup.routes else None
        if path in front.hosted:
            return self._hosted
        return self._page if front.knows(path) else None

    def _page_key_for(self, path: str) -> bool:
        return not path.startswith(OWN)

    def _own(self, path: str) -> Callable | None:
        """The window's requests, only with its key. The key does not stand in any page."""
        front = self.server
        if (self.command, path) == ("GET", ENTER):
            return self._enter
        action = front.native.get((self.command, path))
        if (self.command, path) == ("POST", TICKET):
            action = self._ticket
        if action is None:
            return None
        if "Origin" in self.headers or not _same(self.headers.get(KEY_HEADER, ""), front.key):
            return self._no_key
        return lambda: self._native(action)

    def _ticket(self, _body):
        return {"ticket": self.server.ticket()}, None

    def _native(self, action: Callable) -> None:
        if self.command == "GET":
            given = {k: v[-1] for k, v in parse_qs(self._url.query).items()}
        elif (given := self._fields()) is None:
            return
        answer, then = action(given)
        try:
            self._json(answer)
            self.wfile.flush()
        finally:
            if then:
                then()

    def _enter(self) -> None:
        if not self.server.redeem((parse_qs(self._url.query).get("ticket") or [""])[0]):
            return self._words(HTTPStatus.FORBIDDEN, *USED_ENTRY)
        kept = f"{COOKIE}={self.server.session}; Path=/; HttpOnly; SameSite=Strict"
        self._answer(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/", "Set-Cookie": kept})

    def _file(self) -> None:
        """One that the page server does not have: of the how-to under "Help", in setup and beside
        a run, or of the page that stands in for the run's page."""
        path = self._url.path
        if not self._owner():
            return self._no_key()
        if path in WAITING:
            file = STATIC / path.rpartition("/")[2]
            return self._answer(HTTPStatus.OK, file.read_bytes(), WAITING[path])
        return self._answer(*howto.answer(path))

    def _hosted(self) -> None:
        """What the host answers: of the program itself, of remote access and the devices."""
        if not self._owner():
            return self._no_key()
        path, given = self._url.path, None
        if self.command == "POST":
            most = self.server.raw.get(path)
            given = self._fields() if most is None else self._bytes(most)
            if given is None:
                return None
        act = self.server.hosted[path]
        status, said, *then = act(self.command, path, given, self._asker())
        try:
            self._json(said, status)
            self.wfile.flush()
        finally:
            if then and then[0]:
                then[0]()
        return None

    def _setup(self) -> None:
        setup, front = self.server.in_setup(), self.server
        if not self._owner():
            return self._no_key()
        body = None
        if self.command == "POST" and (body := self._body(PIECE)) is None:
            return None
        if setup is None:
            return self._waiting()
        query = parse_qs(self._url.query)
        given = self.command, self._url.path, query, body, front.page_key
        if self.command == "GET":
            return self._answer(*setup.answer(*given))
        with front.change() as free:
            if not free:
                return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, "The program is ending.")
            return self._answer(*setup.answer(*given))



    def _fields(self) -> dict | None:
        """The small JSON object that was sent, or None when that was refused."""
        if (data := self._body(SMALL)) is None:
            return None
        try:
            given = json.loads(data or b"{}")
        except (ValueError, RecursionError):
            given = None
        if isinstance(given, dict):
            return given
        self._refuse(HTTPStatus.BAD_REQUEST, "that request was not understood")
        return None

    def _bytes(self, most: int) -> dict | None:
        """What was sent as it is, with the fields of the address, or None when it was refused."""
        if (data := self._body(most)) is None:
            return None
        fields = {name: values[-1] for name, values in parse_qs(self._url.query).items()}
        return fields | {"bytes": data}

    def _body(self, limit: int) -> bytes | None:
        """All of it, or None when that was refused."""
        size = self._unread
        if size is None:
            self._refuse(HTTPStatus.BAD_REQUEST, "a request with no length")
            return None
        if size > limit:
            self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "that is too large to send")
            return None
        large = size > LARGE
        if large and not self.server.large.acquire(blocking=False):
            self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, "other large messages are on their way")
            return None
        try:
            self._timed.allow(self._body_seconds())
            data = self.rfile.read(size)
        except TimeoutError:
            self._unread = 0
            self._refuse(HTTPStatus.REQUEST_TIMEOUT, "that took too long to arrive")
            return None
        finally:
            if large:
                self.server.large.release()
        self._unread = 0
        if len(data) != size:
            raise ConnectionResetError
        return data

    def _body_seconds(self) -> float:
        return self.server.body_seconds

    def _drop_body(self) -> None:
        """What came with a refused request is read and thrown away, within limits: closing over it
        would reset the connection, and the answer could be lost with it."""
        if self._unread == 0:
            return
        room = MAX_BODY
        try:
            self.connection.shutdown(socket.SHUT_WR)
            self._timed.allow(DROP_SECONDS)
            while self._unread != 0 and room > 0 and (piece := self.rfile.read1(PIECE)):
                room -= len(piece)
                if self._unread is not None:
                    self._unread = max(0, self._unread - len(piece))
        except OSError:
            pass



    def _waiting(self, body: bytes | None = None, words: str = "") -> None:
        """The page server is starting, or cannot be opened. `body`: of what was to be passed on.
        `words`: it is there, and does not answer."""
        if not self._expected():
            return self._no_key()
        late, path, away = bool(words), self._url.path, self.server.away
        words = words or self.server.words() or NO_PAGE
        if away and self._owner():
            if self.command == "POST" and (said := away.ask(path, _machine_too(body))):
                return self._json(said)
            if path == "/":
                page = (STATIC / "waiting.html").read_text("utf-8")
                page = page.replace("{{WORDS}}", html.escape(words))
                page = page.replace("{{KEY}}", self.server.page_key)
                page = page.replace("{{LATE}}", "yes" if late or self.server.late() else "")
                return self._answer(HTTPStatus.SERVICE_UNAVAILABLE, page.encode(), HTML)
        if path == "/":
            return self._words(
                HTTPStatus.SERVICE_UNAVAILABLE, "One moment", words, {"Refresh": "2"}
            )
        return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, words)

    def _page(self) -> None:
        if not self._owner():
            return self._no_key()
        if self.command == "GET":
            return self._pass_on(None)
        limit = OWNER_POST_LIMITS.get(self._url.path, MAX_BODY)
        if (body := self._body(limit)) is None:
            return None
        if self._url.path in STOPS | PROGRESS:
            away, path = self.server.away, self._url.path
            if away and (said := away.said(path)):
                return self._json(said)

            if away and self._url.query == BESIDE and (said := away.ask(path, _machine_too(body))):
                return self._json(said)
            return self._pass_on(body)
        with self.server.change() as free:
            if not free:
                return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, "The program is ending.")
            return self._pass_on(body)

    def _pass_on(self, body: bytes | None) -> None:
        front = self.server
        again = self.command == "GET" or self._url.path in STOPS | PROGRESS
        page = front.page()
        for _ in range(3):
            if page is None:
                return self._waiting(body)
            up = http.client.HTTPConnection(HOST, page.port, timeout=CONNECT_SECONDS)
            try:
                try:
                    up.connect()
                except OSError:
                    page, before = front.page(), page
                    if page is not before:
                        continue
                    return self._waiting(body)
                first = (self.command, self._url.path) == ("GET", "/")
                up.sock.settimeout(FIRST_SECONDS if first else PAGE_SECONDS)
                try:
                    up.request(
                        self.command, self.path, body=body, headers=self._headers(page, body)
                    )
                    answer = up.getresponse()
                    whole = None
                    if (answer.getheader("Content-Type") or "").startswith("text/html"):
                        whole = answer.read().replace(page.token.encode(), front.page_key.encode())
                except (OSError, http.client.HTTPException):
                    if first:
                        return self._waiting(words=NO_PAGE)
                    return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, NO_PAGE)
                if again and answer.status == HTTPStatus.CONFLICT:
                    if self.command == "POST" and front.page() is page:
                        time.sleep(0.2)
                    page, before = front.page(), page
                    if page is not before:
                        continue
                if front.away and self._url.path in STOPS:
                    front.away.forget(self._url.path)
                return self._back(answer, whole)
            finally:
                up.close()
        return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE, NO_PAGE)

    def _headers(self, page, body: bytes | None) -> dict[str, str]:
        given = {name: self.headers[name] for name in PASS_UP if name in self.headers}
        given |= {"Host": f"{HOST}:{page.port}", "Connection": "close"}
        given["Cookie"] = f"{page.cookie_name}={page.token}"
        if body is not None:
            given |= {"Origin": page.origin, TOKEN_HEADER: page.token}
        return given

    def _more_headers(self) -> list[tuple[str, str]]:
        """What this entry itself adds to an answer of the page server."""
        return []

    def _back(self, answer, whole: bytes | None) -> None:
        self.close_connection = True
        self.connection.settimeout(SEND_SECONDS)
        self.send_response(answer.status)
        for name, value in answer.getheaders():
            if name.lower() not in _NOT_BACK:
                self.send_header(name, value)
        size = answer.getheader("Content-Length") if whole is None else str(len(whole))
        if size is not None:
            self.send_header("Content-Length", size)
        for name, value in self._more_headers():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        if whole is not None:
            self.wfile.write(whole)
        while piece := answer.read1(PIECE):
            self.wfile.write(piece)
        return None
