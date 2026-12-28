"""The relay between two harnesses: it keeps sealed messages until the other side fetches them.

One file, Python's own library only, one SQLite file. It never sees what the messages say: the
harnesses seal them for each other (harness/peer_crypt.py) and hold the keys. It can see who
connects from where and when, how many messages go each way and about how long they are.

Both harnesses connect to it; it connects to nobody. A "room" is one connection between two sides.
Whoever has the access key can make a room. The second side enters it once, with a token that is
then used up. After that each side has its own token, of which only a hash is kept here.

    POST /v1/rooms                {"side", "join", "expires_in"}   Authorization: Bearer <access key>
    POST /v1/rooms/<room>/join    {"join", "side", "hello"}
    POST /v1/rooms/<room>/messages       the sealed message        Authorization: Bearer <side token>
    GET  /v1/rooms/<room>/messages?wait=<seconds>
    POST /v1/rooms/<room>/ack     {"ids": [..]}
    POST /v1/rooms/<room>/leave
    GET  /health

Settings, all from the environment: RELAY_KEY (made and written to <data>/access-key.txt when it is
not given), RELAY_DATA (/data), RELAY_PORT (8787), RELAY_MAX_MESSAGE_KB (64), RELAY_KEEP_DAYS (7),
RELAY_MAX_WAITING (500 messages for one side), RELAY_MAX_STORAGE_MB (200), RELAY_MAX_ROOMS (50).
"""

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import socket
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

NAME = "persistence-harness-relay"
VERSIONS = [1]
RELEASE = "1.0.0"
HOUR, DAY = 3600, 86400
LONGEST_WAIT = 25.0
SMALL_BODY = 16 * 1024
BATCH, BATCH_BYTES = 20, 1024 * 1024
JOIN_LIFE = (300, 7 * DAY)
IDLE_ROOM = 90 * DAY
CONNECTIONS = 64
WRONG_TRIES, WRONG_WINDOW = 30, 60.0
SWEEP_SECONDS = 60.0
SOCKET_SECONDS = 20
SHORTEST_KEY = 16
REST_BYTES, REST_SECONDS = 128 * 1024, 2.0

_HASH = re.compile(r"[0-9a-f]{64}")
_ROOM = re.compile(r"[0-9a-f]{32}")
_PATH = re.compile(r"/v1/rooms/([0-9a-f]{32})/(join|messages|ack|leave)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    id TEXT PRIMARY KEY, made REAL NOT NULL, seen REAL NOT NULL,
    join_hash TEXT, join_until REAL
);
CREATE TABLE IF NOT EXISTS sides (
    room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, side INTEGER NOT NULL,
    token_hash TEXT NOT NULL, seen REAL NOT NULL, left_at REAL, PRIMARY KEY (room, side)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, side INTEGER NOT NULL,
    mark TEXT NOT NULL, came REAL NOT NULL, body BLOB NOT NULL, UNIQUE (room, side, mark)
);
CREATE INDEX IF NOT EXISTS messages_for ON messages(room, side, id);
"""


class Refused(Exception):
    """An answer other than yes: its status and the words for it."""

    def __init__(self, status: int, words: str):
        super().__init__(words)
        self.status, self.words = status, words


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Settings:
    def __init__(self, env=os.environ):
        def number(name, default, least, most):
            raw = env.get(name, "").strip() or str(default)
            try:
                value = float(raw)
            except ValueError:
                raise SystemExit(f"{name} must be a number, not {raw!r}.") from None
            if not least <= value <= most:
                raise SystemExit(f"{name} goes from {least} to {most}.")
            return value

        self.data = Path(env.get("RELAY_DATA", "/data"))
        self.port = int(number("RELAY_PORT", 8787, 1, 65535))
        self.message_bytes = int(number("RELAY_MAX_MESSAGE_KB", 64, 1, 1024) * 1024)
        self.keep = number("RELAY_KEEP_DAYS", 7, 0.04, 30) * DAY
        self.waiting = int(number("RELAY_MAX_WAITING", 500, 1, 10000))
        self.storage = int(number("RELAY_MAX_STORAGE_MB", 200, 1, 100000) * 1024 * 1024)
        self.rooms = int(number("RELAY_MAX_ROOMS", 50, 1, 10000))
        self.key = env.get("RELAY_KEY", "").strip()


class Relay:
    """What the relay knows, and every rule about it. One connection, one lock: the work is small."""

    def __init__(self, settings: Settings, clock=time.time):
        self.s, self.clock = settings, clock
        settings.data.mkdir(parents=True, exist_ok=True)
        self.key = settings.key or self._own_key(settings.data / "access-key.txt")
        if len(self.key) < SHORTEST_KEY:
            raise SystemExit(f"RELAY_KEY must have at least {SHORTEST_KEY} characters.")
        self.db = sqlite3.connect(
            settings.data / "relay.db", check_same_thread=False, isolation_level=None
        )
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.came = threading.Condition(self.lock)
        self.closing = False
        self._wrong: list[float] = []
        self._swept = 0.0

    @staticmethod
    def _own_key(file: Path) -> str:
        with contextlib.suppress(FileNotFoundError):
            return file.read_text("ascii").strip()
        key = secrets.token_urlsafe(32)
        fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as out:
            out.write(key + "\n")
        print(f"The access key of this relay, made now and kept in {file.name}: {key}", flush=True)
        return key

    @contextlib.contextmanager
    def _writing(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.clock()
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    # Who asks

    def _count_wrong(self) -> None:
        now = time.monotonic()
        self._wrong = [t for t in self._wrong if now - t < WRONG_WINDOW] + [now]

    def _too_many_wrong(self) -> bool:
        now = time.monotonic()
        return sum(now - t < WRONG_WINDOW for t in self._wrong) >= WRONG_TRIES

    def owner(self, token: str) -> None:
        if self._too_many_wrong():
            raise Refused(429, "Too many wrong keys. Try again in a minute.")
        if not hmac.compare_digest(hashed(token), hashed(self.key)):
            self._count_wrong()
            raise Refused(401, "The access key of the relay is not right.")

    def _side(self, room: str, token: str) -> sqlite3.Row:
        """Call with the lock held."""
        given = hashed(token)
        rows = self.db.execute("SELECT * FROM sides WHERE room=?", (room,)).fetchall()
        for row in rows:
            if hmac.compare_digest(row["token_hash"], given) and row["left_at"] is None:
                return row
        raise Refused(403, "There is no such connection on this relay.")

    # What they ask for

    def make_room(self, said: dict) -> dict:
        side, join = said.get("side"), said.get("join")
        life = said.get("expires_in")
        if not all(type(x) is str and _HASH.fullmatch(x) for x in (side, join)) or side == join:
            raise Refused(400, "The request could not be read.")
        if type(life) not in (int, float) or not JOIN_LIFE[0] <= life <= JOIN_LIFE[1]:
            raise Refused(400, "An invitation lasts from 5 minutes to 7 days.")
        self.sweep(force=True)
        with self._writing() as now:
            if self.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0] >= self.s.rooms:
                raise Refused(507, "The relay has no room for another connection.")
            room = secrets.token_hex(16)
            self.db.execute("INSERT INTO rooms VALUES(?,?,?,?,?)", (room, now, now, join, now + life))
            self.db.execute("INSERT INTO sides VALUES(?,?,?,?,NULL)", (room, 0, side, now))
        return {"room": room, "keep": self.s.keep, "largest": self.s.message_bytes}

    def join(self, room: str, said: dict) -> dict:
        """Once. The token is used up in the same transaction that lets the second side in. It is random
        and long, so wrong tries need no count, and nobody can shut the right one out with them."""
        token, side, hello = said.get("join"), said.get("side"), said.get("hello")
        if type(token) is not str or type(side) is not str or not _HASH.fullmatch(side):
            raise Refused(400, "The request could not be read.")
        body = _bytes(hello)
        if not body or len(body) > min(SMALL_BODY, self.s.message_bytes):
            raise Refused(400, "The request could not be read.")
        with self._writing() as now:
            row = self.db.execute("SELECT * FROM rooms WHERE id=?", (room,)).fetchone()
            good = row is not None and row["join_hash"] is not None
            good = good and hmac.compare_digest(row["join_hash"], hashed(token))
            if not good:
                raise Refused(410, "This invitation is not valid any more.")
            if now >= row["join_until"]:
                raise Refused(410, "This invitation is too old.")
            taken = self.db.execute(
                "SELECT 1 FROM sides WHERE room=? AND token_hash=?", (room, side)
            ).fetchone()
            if taken:
                raise Refused(400, "The request could not be read.")
            self.db.execute("UPDATE rooms SET join_hash=NULL, seen=? WHERE id=?", (now, room))
            self.db.execute("INSERT INTO sides VALUES(?,?,?,?,NULL)", (room, 1, side, now))
            self._keep(room, 0, body, now)
            self.came.notify_all()
        return {"keep": self.s.keep, "largest": self.s.message_bytes}

    def _keep(self, room: str, side: int, body: bytes, now: float) -> bool:
        """For `side`. The same message twice is kept once, so a try whose answer was lost can be
        made again. Call in a transaction."""
        mark = hashlib.sha256(body).hexdigest()
        known = self.db.execute(
            "SELECT 1 FROM messages WHERE room=? AND side=? AND mark=?", (room, side, mark)
        ).fetchone()
        if known:
            return False
        waiting = self.db.execute(
            "SELECT COUNT(*) FROM messages WHERE room=? AND side=?", (room, side)
        ).fetchone()[0]
        if waiting >= self.s.waiting:
            raise Refused(507, "Too many messages wait for the other side.")
        held = self.db.execute("SELECT COALESCE(SUM(LENGTH(body)), 0) FROM messages").fetchone()[0]
        if held + len(body) > self.s.storage:
            raise Refused(507, "The relay is full.")
        self.db.execute(
            "INSERT INTO messages(room, side, mark, came, body) VALUES(?,?,?,?,?)",
            (room, side, mark, now, body),
        )
        return True

    def put(self, room: str, token: str, body: bytes) -> dict:
        if not body:
            raise Refused(400, "The message is empty.")
        with self._writing() as now:
            me = self._side(room, token)["side"]
            other = self.db.execute(
                "SELECT left_at FROM sides WHERE room=? AND side=?", (room, 1 - me)
            ).fetchone()
            if other is None:
                raise Refused(409, "The other side has not joined yet.")
            if other["left_at"] is not None:
                raise Refused(410, "The other side has left.")
            new = self._keep(room, 1 - me, body, now)
            self._seen(room, me, now)
            self.came.notify_all()
        return {"new": new}

    def _seen(self, room: str, side: int, now: float) -> None:
        self.db.execute("UPDATE sides SET seen=? WHERE room=? AND side=?", (now, room, side))
        self.db.execute("UPDATE rooms SET seen=? WHERE id=?", (now, room))

    def _waiting(self, room: str, side: int) -> list[sqlite3.Row]:
        rows, size = [], 0
        for row in self.db.execute(
            "SELECT id, came, body FROM messages WHERE room=? AND side=? ORDER BY id LIMIT ?",
            (room, side, BATCH),
        ):
            size += len(row["body"])
            if rows and size > BATCH_BYTES:
                break
            rows.append(row)
        return rows

    def fetch(self, room: str, token: str, wait: float) -> dict:
        """What waits for this side, at once or as soon as something comes within `wait` seconds.
        Nothing is taken out: that is what `ack` is for."""
        self.sweep()
        end = time.monotonic() + max(0.0, min(wait, LONGEST_WAIT))
        with self._writing() as now:
            me = self._side(room, token)["side"]
            self._seen(room, me, now)
        with self.lock:
            while True:
                self._side(room, token)
                rows = self._waiting(room, me)
                left = end - time.monotonic()
                if rows or left <= 0 or self.closing:
                    break
                self.came.wait(left)
            now = self.clock()
            other = self.db.execute(
                "SELECT seen, left_at FROM sides WHERE room=? AND side=?", (room, 1 - me)
            ).fetchone()
        return {
            "messages": [
                {
                    "id": row["id"],
                    "age": max(0.0, now - row["came"]),
                    "body": base64.b64encode(row["body"]).decode(),
                }
                for row in rows
            ],
            "other": {
                "joined": other is not None,
                "left": bool(other and other["left_at"] is not None),
                "seen": max(0.0, now - other["seen"]) if other else None,
            },
        }

    def ack(self, room: str, token: str, said: dict) -> dict:
        ids = said.get("ids")
        if type(ids) is not list or len(ids) > 10 * BATCH or any(type(i) is not int for i in ids):
            raise Refused(400, "The request could not be read.")
        with self._writing() as now:
            me = self._side(room, token)["side"]
            self.db.executemany(
                "DELETE FROM messages WHERE id=? AND room=? AND side=?", [(i, room, me) for i in ids]
            )
            self._seen(room, me, now)
        return {}

    def leave(self, room: str, token: str) -> dict:
        """The side's token is worth nothing from now on. What waits for it goes; what it left for
        the other side stays until that is fetched or too old. The room goes with its last side."""
        with self._writing() as now:
            me = self._side(room, token)["side"]
            self.db.execute("UPDATE sides SET left_at=? WHERE room=? AND side=?", (now, room, me))
            self.db.execute("UPDATE rooms SET join_hash=NULL WHERE id=?", (room,))
            self.db.execute("DELETE FROM messages WHERE room=? AND side=?", (room, me))
            still = self.db.execute(
                "SELECT 1 FROM sides WHERE room=? AND left_at IS NULL", (room,)
            ).fetchone()
            if still is None:
                self.db.execute("DELETE FROM rooms WHERE id=?", (room,))
            self.came.notify_all()
        return {}

    def sweep(self, force: bool = False) -> None:
        """Too old: messages, invitations nobody used, rooms nobody came back to."""
        if not force and time.monotonic() - self._swept < SWEEP_SECONDS and self._swept:
            return
        self._swept = time.monotonic()
        with self._writing() as now:
            # A clock that was set back must not keep things for ever.
            self.db.execute("UPDATE messages SET came=? WHERE came>?", (now, now))
            self.db.execute("UPDATE rooms SET seen=? WHERE seen>?", (now, now))
            self.db.execute("DELETE FROM messages WHERE came<?", (now - self.s.keep,))
            self.db.execute(
                "DELETE FROM rooms WHERE join_hash IS NOT NULL AND join_until<?", (now - HOUR,)
            )
            self.db.execute("DELETE FROM rooms WHERE seen<?", (now - IDLE_ROOM,))
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum(200)")

    def close(self) -> None:
        with self.lock:
            self.closing = True
            self.came.notify_all()


def _bytes(said) -> bytes:
    if type(said) is not str:
        return b""
    try:
        return base64.b64decode(said, validate=True)
    except ValueError:
        return b""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = NAME, ""
    timeout = SOCKET_SECONDS

    def version_string(self) -> str:
        return NAME

    def log_message(self, *args) -> None:
        """Addresses and paths of the people who use it are not written anywhere."""

    @property
    def relay(self) -> Relay:
        return self.server.relay

    def _token(self) -> str:
        kind, _, token = self.headers.get("Authorization", "").partition(" ")
        return token.strip() if kind.lower() == "bearer" else ""

    def _body(self, most: int) -> bytes:
        said = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or not re.fullmatch("[0-9]{1,9}", said):
            self.close_connection = True
            raise Refused(411, "The length of the request is missing.")
        if int(said) > most:
            self.close_connection = True
            raise Refused(413, "The message is too large for this relay.")
        self._unread = False
        body = self.rfile.read(int(said))
        if len(body) != int(said):
            self.close_connection = True
            raise Refused(400, "The request broke off.")
        return body

    def _said(self) -> dict:
        try:
            said = json.loads(self._body(2 * SMALL_BODY))
        except (ValueError, RecursionError):
            raise Refused(400, "The request could not be read.") from None
        if type(said) is not dict:
            raise Refused(400, "The request could not be read.")
        return said

    def _answer(self, status: int, said: dict) -> None:
        raw = json.dumps(said).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _work(self, method: str) -> dict:
        url = urlsplit(self.path)
        if method == "GET" and url.path in ("/", "/health"):
            return {"relay": NAME, "versions": VERSIONS, "release": RELEASE}
        if method == "POST" and url.path == "/v1/rooms":
            self.relay.owner(self._token())
            return self.relay.make_room(self._said())
        match = _PATH.fullmatch(url.path)
        if match:
            room, what = match.groups()
            if method == "GET" and what == "messages":
                asked = parse_qs(url.query).get("wait", ["0"])[0]
                wait = float(asked) if re.fullmatch(r"[0-9]{1,3}", asked) else 0.0
                return self.relay.fetch(room, self._token(), wait)
            if method == "POST" and what == "messages":
                body = self._body(self.relay.s.message_bytes)
                return self.relay.put(room, self._token(), body)
            if method == "POST":
                said = self._said()
                if what == "join":
                    return self.relay.join(room, said)
                if what == "ack":
                    return self.relay.ack(room, self._token(), said)
                return self.relay.leave(room, self._token())
        self.close_connection = self.close_connection or method == "POST"
        raise Refused(404, "Not found.")

    def _take_the_rest(self) -> None:
        """A connection that is closed while something of the request is still unread is broken off, and
        on Windows the answer is then often lost with it. So what still comes is read and thrown away,
        for a short time and up to a size."""
        end, left = time.monotonic() + REST_SECONDS, REST_BYTES
        with contextlib.suppress(OSError, ValueError):
            self.connection.shutdown(socket.SHUT_WR)
            while left > 0 and (seconds := end - time.monotonic()) > 0:
                self.connection.settimeout(seconds)
                part = self.rfile.read1(min(left, 16 * 1024))
                if not part:
                    return
                left -= len(part)

    def _serve(self, method: str) -> None:
        self._unread = method == "POST"
        try:
            try:
                status, said = 200, self._work(method)
            except Refused as no:
                # What was not read of a refused request must not be taken for the next one.
                self.close_connection = True
                status, said = no.status, {"error": no.words}
            except sqlite3.Error as e:
                self.close_connection = True
                print(f"the store failed: {type(e).__name__}", file=sys.stderr, flush=True)
                status, said = 503, {"error": "The relay could not keep this now."}
            self._answer(status, said)
            if self._unread and self.close_connection:
                self._take_the_rest()
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def do_GET(self) -> None:
        self._serve("GET")

    def do_HEAD(self) -> None:
        self._serve("GET")

    def do_POST(self) -> None:
        self._serve("POST")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, relay: Relay, address=None):
        self.relay = relay
        self._room = threading.BoundedSemaphore(CONNECTIONS)
        super().__init__(address or ("0.0.0.0", relay.s.port), Handler)

    def process_request(self, request, client_address) -> None:
        if not self._room.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._room.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._room.release()

    def handle_error(self, request, client_address) -> None:
        print(f"a request failed: {sys.exc_info()[0].__name__}", file=sys.stderr, flush=True)


def main() -> int:
    if sys.argv[1:] == ["--check"]:
        import urllib.request

        port = os.environ.get("RELAY_PORT", "").strip() or "8787"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as answer:
            return 0 if json.load(answer)["relay"] == NAME else 1
    relay = Relay(Settings())
    server = Server(relay)

    def stop(*_):
        relay.close()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"The relay listens on port {relay.s.port}.", flush=True)
    server.serve_forever(poll_interval=0.2)
    relay.db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
