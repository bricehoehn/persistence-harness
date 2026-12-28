"""Who may do what in this window: the two roles, the devices connected, and what was done.

The owner holds the window's key, as before. A view-only access is a key of its own, made by the
owner, that opens a small separate page. ROUTES names what each may ask for; what is not named
there is for the owner only.

What the server can know: which key a request came with, and that it came from a program on this
PC. The owner's other devices come in through his bridge, which looks at their sign-in, puts the
owner's key in and says nothing of the caller. So the name of a device is what its browser says of
itself, and an owner's page is told apart only by the number it made up and names itself.

Nothing here is kept in a run. Without a folder (enable_access) all of it lasts as long as the
viewer. A stop never waits for anything in this file: what is written down of it is put in a queue.
"""

import hashlib
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from harness.fixture_targets import direct
from harness.owner_checkpoints import CheckpointError, _storage

from .life import TOOL_WORDS, Life

OWNER, VIEW = "owner", "view-only"
FILE = "access.db"
ROUTE = "/api/access"
HISTORY_ROUTE = "/api/access/history"
CREATE_ROUTE = "/api/access/create"
END_ROUTE = "/api/access/end"
CLEAR_ROUTE = "/api/access/history/clear"
VIEW_ROUTE = "/api/view"
READS = (ROUTE, HISTORY_ROUTE)
WRITES = (CREATE_ROUTE, END_ROUTE, CLEAR_ROUTE)
BODY_LIMIT = 2048

PAGE_FIELD = "from_page"
PAGE_PARAMETER = "page"
STATE_HEADER = "X-Window-Access"


PAGE_SCRIPTS = (
    "base", "flow", "notices", "navigation", "stream", "steps", "marks", "writing", "state", "screen",
    "messages", "composer", "files", "dictation", "commands", "power", "history", "health", "statistics", "storage", "access",
    "automation", "qr", "remote", "update", "settings", "approval", "checkpoints", "prompts",
    "runs", "timefield", "run", "internet", "peer", "lessons", "training", "templates", "models", "cloud", "chatgpt", "claudecode",
    "microphone", "reload", "app",
)

_FOR_VIEW = (
    "/",
    "/static/style.css",
    "/static/whole.js",
    "/static/theme.js",
    "/static/change.js",
    "/static/connection.js",
    "/static/view.js",
    "/static/phone.js",
    "/static/view.webmanifest",
    "/static/icon-180.png",
    "/static/icon-192.png",
    "/static/icon-512.png",
    "/static/icon-maskable.png",
    "/sw.js",
    VIEW_ROUTE,
)
_FOR_OWNER = (
    *(f"/static/{name}.js" for name in PAGE_SCRIPTS),
    "/static/dictation-worklet.js",
    "/static/app.webmanifest",
    "/api/picture/",
    ROUTE,
    HISTORY_ROUTE,
    CREATE_ROUTE,
    END_ROUTE,
    CLEAR_ROUTE,
    "/api/alarms",
    "/api/alerts",
    "/api/app/backups",
    "/api/app/backups/return",
    "/api/app/backups/run",
    "/api/app/machine-off",
    "/api/app/machine-off-progress",
    "/api/approval",
    "/api/automation",
    "/api/automation/cancel",
    "/api/automation/change",
    "/api/automation/checks",
    "/api/automation/create",
    "/api/away",
    "/api/backups",
    "/api/backups/verify",
    "/api/bookmarks",
    "/api/bookmarks/items",
    "/api/bookmarks/remove",
    "/api/checkpoints",
    "/api/checkpoints/branch",
    "/api/checkpoints/cancel",
    "/api/checkpoints/delete",
    "/api/checkpoints/leftovers",
    "/api/checkpoints/load",
    "/api/checkpoints/rename",
    "/api/checkpoints/restore",
    "/api/checkpoints/schedule",
    "/api/compose",
    "/api/contexts",
    "/api/contexts/handover",
    "/api/diagnostics",
    "/api/diagnostics/runs",
    "/api/diagnostics/setups",
    "/api/draft-model",
    "/api/draft-opening",
    "/api/draft-options",
    "/api/draft-options/preview",
    "/api/draft-policy",
    "/api/egress",
    "/api/files",
    "/api/files/begin",
    "/api/files/drop",
    "/api/files/forget",
    "/api/files/get/",
    "/api/files/piece",
    "/api/files/show/",
    "/api/health",
    "/api/hostlog",
    "/api/internet",
    "/api/item",
    "/api/items",
    "/api/journal",
    "/api/life",
    "/api/live",
    "/api/machine",
    "/api/mail",
    "/api/mail/change",
    "/api/mail/now",
    "/api/mail/read",
    "/api/mail/withdraw",
    "/api/model-check",
    "/api/model-preferences",
    "/api/models",
    "/api/notes",
    "/api/notes/diff",
    "/api/notes/text",
    "/api/observation",
    "/api/pc",
    "/api/peer",
    "/api/peer/accept",
    "/api/peer/approve",
    "/api/peer/end",
    "/api/peer/invite",
    "/api/peer/pause",
    "/api/peer/set",
    "/api/peer/talk",
    "/api/poll",
    "/api/power/emergency",
    "/api/power/emergency-progress",
    "/api/power/start",
    "/api/run/allow-start",
    "/api/power/start-progress",
    "/api/power/stop",
    "/api/power/stop-model",
    "/api/power/stop-progress",
    "/api/private-export",
    "/api/prompts",
    "/api/prompts/default",
    "/api/prompts/delete",
    "/api/prompts/hide",
    "/api/prompts/restore",
    "/api/prompts/trash",
    "/api/run-choices",
    "/api/run-copy",
    "/api/run-drafts",
    "/api/run-library",
    "/api/run-metadata",
    "/api/run-prepare",
    "/api/run-trash",
    "/api/runs",
    "/api/runs/delete",
    "/api/runs/model",
    "/api/runs/one",
    "/api/runs/restore",
    "/api/runs/save",
    "/api/runs/size",
    "/api/runs/start",
    "/api/runs/trash",
    "/api/screen",
    "/api/search",
    "/api/send",
    "/api/statistics",
    "/api/statistics/runs",
    "/api/stats",
    "/api/stop-work",
    "/api/storage",
    "/api/templates",
    "/api/templates/delete",
    "/api/templates/rename",
    "/api/templates/save",
    "/api/timeline",
    "/api/timeline/since",
    "/api/training",
    "/api/training/cancel",
    "/api/training/download",
    "/api/training/lessons",
    "/api/training/lessons/decide",
    "/api/training/lessons/download",
    "/api/training/lessons/find",
    "/api/training/lessons/list",
    "/api/training/lessons/stop",
    "/api/training/make",
)
ROUTES = {**dict.fromkeys(_FOR_VIEW, VIEW), **dict.fromkeys(_FOR_OWNER, OWNER)}



ACTIONS = {
    "/api/app/backups": "Choose folder for backups",
    "/api/app/backups/return": "Bring back a run from a backup",
    "/api/app/backups/run": "Change where a run is backed up",
    "/api/app/machine-off": "Shut down another run's machine",
    "/api/approval": "Answer tool approval",
    "/api/automation/cancel": "Cancel planned message",
    "/api/automation/change": "Change planned message",
    "/api/automation/checks": "Change backup check schedule",
    "/api/automation/create": "Plan message",
    "/api/backups/verify": "Check backup",
    "/api/checkpoints": "Save checkpoint",
    "/api/checkpoints/branch": "Branch from checkpoint",
    "/api/checkpoints/delete": "Delete checkpoint",
    "/api/checkpoints/leftovers": "Delete left-over disk copies",
    "/api/checkpoints/load": "Load checkpoint",
    "/api/checkpoints/rename": "Rename checkpoint",
    "/api/checkpoints/restore": "Restore checkpoint",
    "/api/checkpoints/schedule": "Change checkpoint schedule",
    "/api/files/forget": "Delete a file that came with a message",
    "/api/internet": "Switch the internet of a run",
    "/api/machine": "Choose machine resources",
    "/api/mail/change": "Change waiting message",
    "/api/mail/now": "Send waiting message now",
    "/api/mail/withdraw": "Take back waiting message",
    "/api/observation": "Change observation mode",
    "/api/pc": "Load model or PC switch",
    "/api/peer/accept": "Accept invitation of another AI",
    "/api/peer/approve": "Approve connection to another AI",
    "/api/peer/end": "End connection to another AI",
    "/api/peer/invite": "Invite another AI",
    "/api/peer/pause": "Pause or resume connection to another AI",
    "/api/peer/set": "Change limits of connection to another AI",
    "/api/power/emergency": "Emergency stop",
    "/api/power/start": "Start",
    "/api/run/allow-start": "Allow a stopped run to start again",
    "/api/power/stop": "Stop",
    "/api/power/stop-model": "Stop model",
    "/api/private-export": "Download private export",
    "/api/prompts/delete": "Delete prompt for good",
    "/api/run-choices": "Switch run",
    "/api/run-copy": "Copy run settings",
    "/api/run-metadata": "Change run details",
    "/api/run-prepare": "Prepare run",
    "/api/run-trash": "Move run to or from trash",
    "/api/runs/delete": "Delete run for good",
    "/api/runs/restore": "Take run out of the trash",
    "/api/runs/save": "Save settings of a run",
    "/api/runs/start": "Start or switch to a run",
    "/api/runs/trash": "Move run to the trash",
    "/api/send": "Send message",
    "/api/templates/delete": "Delete template",
    "/api/training/download": "Download training data",
    "/api/training/lessons/decide": "Decide on a lesson",
    "/api/training/lessons/download": "Download lessons",
    "/api/training/lessons/find": "Find lessons",
    "/api/training/make": "Make training data",
}

SESSIONS = 40
RECENT = 7 * 86400.0
AGAIN = 3600.0
VIEWS = 10
ENDED_VIEWS = 50
HISTORY = 2000
HISTORY_PAGE = 50
WAITING = 500
VIEW_ITEMS = 30
VIEW_TEXT = 600
VIEW_SECONDS = 2.0
_DAYS = (1, 366)
_PAGE = re.compile("[0-9a-f]{32}")
_NAME = re.compile(
    r"[^\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ud800-\udfff]{1,40}"
)
_SCHEMA = 1
DEVICE = "device-"


class AccessError(Exception):
    """The request cannot be done as it was given."""


class AccessUnavailable(AccessError):
    """The access list cannot be read or written."""



HELP = (
    "The access list on the PC could not be used. View-only links made before do not work now, "
    f"your own access does. Try again in a moment. If it stays so, move the file {FILE} out of the "
    "viewer's private folder on the PC and start the viewer again. Links must then be made again."
)

OLDER_HELP = (
    "View-only links stay closed, because an older access list on the PC could not be taken over: "
    "start the viewer again, and if it stays so, move every file named "
    f"{FILE} out of the viewer's private folder and make the links again."
)
_CLEARED = "Access history deleted"
_LINK = "id, name, activity, made, until, ended, key"
_LINE = "ts, who, role, entry, device, what, outcome, run"


@dataclass(frozen=True)
class Caller:
    """One request: its role, and what little is known of where it came from."""

    role: str
    who: str
    entry: str
    device: str
    page: str = ""
    view: str = ""

    @property
    def handle(self) -> str:
        """One for each browser of the owner's, one for each view-only link, one for each kind of
        stranger."""
        own = self.page or self.view
        if not own:
            own = f"{self.entry} {self.device}"
        return _digest(f"{self.role} {own}")[:16]


@dataclass(frozen=True)
class View:
    id: str
    name: str
    activity: bool
    made: float
    until: float | None
    ended: float | None

    def state(self, now: float) -> str:
        if self.ended is not None:
            return "ended"
        return "expired" if self.until is not None and now >= self.until else "open"


def may(role: str, path: str) -> bool:
    if path.startswith("/api/picture/"):
        path = "/api/picture/"
    return role == OWNER or (role == VIEW and ROUTES.get(path) == VIEW)


def page_number(given) -> str:
    return given if type(given) is str and _PAGE.fullmatch(given) else ""


def device_of(agent: str) -> str:
    """What the browser says of itself, as two plain words. An iPad calls itself a Mac."""
    systems = (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("Android", "Android"),
        ("Windows", "Windows"),
        ("Macintosh", "Mac or iPad"),
        ("CrOS", "Chromebook"),
        ("Linux", "Linux"),
    )
    browsers = (
        ("Edg", "Edge"),
        ("OPR/", "Opera"),
        ("Firefox/", "Firefox"),
        ("FxiOS/", "Firefox"),
        ("CriOS/", "Chrome"),
        ("Chrome/", "Chrome"),
        ("Safari/", "Safari"),
    )
    named = [
        next((name for mark, name in kinds if mark in agent), "") for kinds in (systems, browsers)
    ]
    return ", ".join(filter(None, named)) or "Unknown device"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Access:
    """One for a viewer, or for all the listeners of a managed one."""

    fault = False
    help = HELP

    def __init__(self, directory: Path | None = None):
        self._path = None
        if directory is not None:
            try:
                _storage(directory)
                direct(directory / FILE, optional=True)
            except (CheckpointError, OSError, ValueError, RuntimeError):
                raise AccessUnavailable("The access folder cannot be used.") from None
            self._path = directory / FILE
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        self._told: dict[tuple, float] = {}
        self._waiting: deque = deque(maxlen=WAITING)
        self._writer: threading.Thread | None = None
        self._disk = threading.RLock()
        self._memory = None
        with self._open():
            pass

    @property
    def kept(self) -> bool:
        return self._path is not None



    def _connect(self):
        db = sqlite3.connect(self._path or ":memory:", timeout=5, check_same_thread=False)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, _SCHEMA):
                raise AccessUnavailable("The access list is of another version.")
            if not version:
                db.executescript(
                    f"""BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS views (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, activity INTEGER NOT NULL,
                        made REAL NOT NULL, until REAL, ended REAL, key TEXT NOT NULL UNIQUE);
                    CREATE TABLE IF NOT EXISTS history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, who TEXT NOT NULL,
                        role TEXT NOT NULL, entry TEXT NOT NULL, device TEXT NOT NULL,
                        what TEXT NOT NULL, outcome TEXT NOT NULL, run TEXT NOT NULL);
                    PRAGMA user_version={_SCHEMA};
                    COMMIT;"""
                )
        except BaseException:
            db.close()
            raise
        return db

    @contextmanager
    def _open(self):
        """One transaction. The file is let go of each time: two viewers may share it."""
        with self._disk:
            try:
                if self._path is None:
                    self._memory = self._memory or self._connect()
                    with self._memory:
                        yield self._memory
                else:
                    with closing(self._connect()) as db, db:
                        yield db
            except (sqlite3.Error, OSError):
                raise AccessUnavailable("The access list on the PC could not be used.") from None



    def note(self, caller: Caller, what: str, outcome: str = "", run: str = "") -> None:
        """Takes no time and never fails: written soon after, by a thread of its own."""
        line = (time.time(), caller.who, caller.role, caller.entry, caller.device)
        self._waiting.append((*line, what, outcome, run[:100]))
        with suppress(Exception), self._lock:
            if self._writer is None:
                self._writer = threading.Thread(target=self._write, name="access", daemon=True)
                self._writer.start()

    def note_once(self, caller: Caller, what: str, outcome: str = "", run: str = "") -> None:
        """For what a page or a stranger can repeat without end."""
        key, now = (caller.handle, what), time.monotonic()
        with self._lock:
            if now - self._told.get(key, -AGAIN) < AGAIN:
                return
            if len(self._told) >= WAITING:
                self._told.clear()
            self._told[key] = now
        self.note(caller, what, outcome, run)

    def _write(self) -> None:
        while True:
            with suppress(AccessError):
                self._flush()
            with self._lock:
                if not self._waiting:
                    self._writer = None
                    return

    def _flush(self) -> None:
        with self._disk:
            lines = []
            while self._waiting:
                lines.append(self._waiting.popleft())
            if not lines:
                return
            with self._open() as db:
                db.executemany(
                    f"INSERT INTO history({_LINE}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    lines,
                )
                db.execute(
                    "DELETE FROM history WHERE id <= (SELECT MAX(id) FROM history) - ?", (HISTORY,)
                )

    def history(self, before: int | None = None) -> dict:
        self._flush()
        names = ("id", "ts", "who", "role", "entry", "device", "what", "outcome", "run")
        with self._open() as db:
            rows = db.execute(
                f"SELECT {', '.join(names)} FROM history WHERE id < ? ORDER BY id DESC LIMIT ?",
                (before if before is not None else 2**53, HISTORY_PAGE + 1),
            ).fetchall()
        shown = rows[:HISTORY_PAGE]
        return {
            "lines": [dict(zip(names, row, strict=True)) for row in shown],
            "before": shown[-1][0] if len(rows) > HISTORY_PAGE else None,
            "most": HISTORY,
            "kept": self.kept,
        }

    def clear(self, caller: Caller) -> None:
        self._flush()
        with self._open() as db:
            db.execute("DELETE FROM history")
        with self._lock:
            self._told.clear()
        self.note(caller, _CLEARED)



    def seen(self, caller: Caller, run: str = "") -> None:
        """Takes note of a device. In memory only."""
        now, handle = time.time(), caller.handle
        with self._lock:
            known = self._sessions.pop(handle, None)
            came = known is None or not 0 <= now - known["last"] < AGAIN
            first = now if known is None else known["first"]
            self._sessions[handle] = {"caller": caller, "first": first, "last": now}
            if known is None:
                self._make_room(now)
        if came:
            self.note(caller, "Connected", run=run)

    def _make_room(self, now: float) -> None:
        """The one used longest ago goes first: they are kept in the order of their last use."""
        for handle in [h for h, s in self._sessions.items() if now - s["last"] > RECENT]:
            del self._sessions[handle]
        for handle in list(self._sessions)[:-SESSIONS]:
            del self._sessions[handle]

    def overview(self, caller: Caller) -> dict:
        now = time.time()
        with self._lock:
            sessions = [(h, dict(s)) for h, s in reversed(self._sessions.items())]
        return {
            "now": now,
            "kept": self.kept,
            "help": self.help if self.fault else None,
            "views": [
                {
                    "id": v.id,
                    "name": v.name,
                    "activity": v.activity,
                    "made": v.made,
                    "until": v.until,
                }
                for v in self.views()
                if v.state(now) == "open" and not v.id.startswith(DEVICE)
            ],
            "sessions": [
                {
                    "handle": handle,
                    "who": s["caller"].who,
                    "role": s["caller"].role,
                    "entry": s["caller"].entry,
                    "device": s["caller"].device,
                    "view": s["caller"].view,
                    "first": s["first"],
                    "last": s["last"],
                    "here": handle == caller.handle,
                    "old": not (s["caller"].page or s["caller"].view),
                }
                for handle, s in sessions
                if now - s["last"] <= RECENT
            ],
        }



    _COLUMNS = "id, name, activity, made, until, ended"

    @staticmethod
    def _view(row) -> View:
        return View(row[0], row[1], bool(row[2]), *row[3:])

    def views(self) -> list[View]:
        with self._open() as db:
            rows = db.execute(f"SELECT {self._COLUMNS} FROM views ORDER BY made DESC")
            return [self._view(row) for row in rows]

    def view_of(self, key: str) -> View | None:
        """Read from the file each time, so an end counts at once, also one in another viewer."""
        with self._open() as db:
            row = db.execute(
                f"SELECT {self._COLUMNS} FROM views WHERE key=?", (_digest(key),)
            ).fetchone()
        return self._view(row) if row else None

    def create(self, caller: Caller, body: dict, device: bool = False) -> tuple[View, str]:
        """The new access, and its key: given out this once, only its digest is kept. `device`: it
        is one of the owner's devices (app/devices.py), and not shown among the links."""
        if body.keys() != {"name", "days", "activity"}:
            raise AccessError("Invalid access request.")
        name, days = body["name"], body["days"]
        if type(name) is not str or name != name.strip() or not _NAME.fullmatch(name):
            raise AccessError("Give a name of up to 40 characters, on one line.")
        if days is not None and (type(days) is not int or not _DAYS[0] <= days <= _DAYS[1]):
            raise AccessError("An end date is 1 to 366 days from now.")
        if type(body["activity"]) is not bool:
            raise AccessError("Invalid access request.")
        now, key = time.time(), secrets.token_urlsafe(32)
        until = None if days is None else now + days * 86400
        own = DEVICE * device + secrets.token_hex(8)
        view = View(own, name, body["activity"], now, until, None)
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            names = [
                n
                for own_id, n in db.execute(
                    "SELECT id, name FROM views WHERE ended IS NULL "
                    "AND (until IS NULL OR until > ?)",
                    (now,),
                )
                if own_id.startswith(DEVICE) == device
            ]
            if name in names:
                raise AccessError("There is a view-only access of this name already.")
            if len(names) >= VIEWS and not device:
                raise AccessError(f"There can be up to {VIEWS} at a time. End one first.")
            db.execute(
                "INSERT INTO views VALUES (?, ?, ?, ?, ?, ?, ?)",
                (view.id, name, view.activity, now, until, None, _digest(key)),
            )
            db.execute(
                "DELETE FROM views WHERE id IN (SELECT id FROM views WHERE ended IS NOT NULL OR "
                "until <= ? ORDER BY COALESCE(ended, until) DESC LIMIT -1 OFFSET ?)",
                (now, ENDED_VIEWS),
            )
        if not device:
            self.note(caller, f"View-only access made for {name}")
        return view, key

    def end(self, caller: Caller, body: dict, device: bool = False) -> None:
        """A link ends at once and for good, on every device that has it. A device is removed in
        its own list (app/devices.py), never here."""
        if body.keys() != {"view"} or type(body["view"]) is not str:
            raise AccessError("Invalid access request.")
        now, key = time.time(), body["view"]
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT name FROM views WHERE id = ? AND ended IS NULL "
                "AND (until IS NULL OR until > ?)",
                (key, now),
            ).fetchone()
            if row is None or key.startswith(DEVICE) != device:
                raise AccessError("This access had ended already.")
            db.execute("UPDATE views SET ended=? WHERE id=?", (now, key))
        with self._lock:
            for handle in [h for h, s in self._sessions.items() if s["caller"].view == key]:
                del self._sessions[handle]
        self.note(caller, f"View-only access ended for {row[0]}")

    def take_in(self, links: list[tuple], lines: list[tuple]) -> None:
        """All of another list of this viewer, at once or not at all. Twice is the same as once."""
        own_links, own_lines = _whole(self._path)
        links = _joined(own_links, links, time.time())
        lines = {*own_lines, *lines}
        cleared = max((line[0] for line in lines if line[5] == _CLEARED), default=-math.inf)
        lines = sorted(line for line in lines if line[0] >= cleared)[-HISTORY:]
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM views")
            db.executemany(f"INSERT INTO views({_LINK}) VALUES (?, ?, ?, ?, ?, ?, ?)", links)
            db.execute("DELETE FROM history")
            db.executemany(f"INSERT INTO history({_LINE}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", lines)

    def close(self) -> None:
        with suppress(AccessError):
            self._flush()


def _whole(path: Path) -> tuple[list[tuple], list[tuple]]:
    """Every link and every line of a list. One that is damaged anywhere is not read at all."""
    try:
        direct(path)
        uri = f"{path.as_uri()}?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            sound = db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
            tables = db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            if sound and not version and not tables:
                return [], []
            if not sound or version != _SCHEMA:
                raise AccessUnavailable("The access list is damaged or of another version.")
            return (
                db.execute(f"SELECT {_LINK} FROM views").fetchall(),
                db.execute(f"SELECT {_LINE} FROM history ORDER BY id").fetchall(),
            )
    except (sqlite3.Error, OSError, ValueError, RuntimeError):
        raise AccessUnavailable("The access list on the PC could not be used.") from None


def _forgotten(links: list[tuple], now: float) -> float:
    """A list keeps only the newest ENDED_VIEWS links that are over. One made up to this time can
    have ended there without a trace."""
    over = [end for *_, until, end, _ in links if end is not None]
    over += [until for *_, until, end, _ in links if end is None and until and until <= now]
    return sorted(over, reverse=True)[ENDED_VIEWS - 1] if len(over) >= ENDED_VIEWS else -math.inf


def _joined(one: list[tuple], other: list[tuple], now: float) -> list[tuple]:
    """The links of both, by their id. What ended in either has ended."""
    lists = [{link[0]: link for link in links} for links in (one, other)]
    limits = _forgotten(one, now), _forgotten(other, now)
    joined = []
    for key in {**lists[0], **lists[1]}:
        found = [links.get(key) for links in lists]
        *rest, made, until, _, digest = next(filter(None, found))
        ends = [link[5] for link in found if link and link[5] is not None]
        if any(link is None and made <= limit for link, limit in zip(found, limits, strict=True)):
            ends.append(now)
        joined.append((*rest, made, until, min(ends, default=None), digest))
    return joined


def stand_in(words: str = HELP) -> Access:
    """In memory, for a file that cannot be used: the owner's page must open all the same."""
    made = Access()
    made.fault, made.help = True, words
    return made


def carried_over(folder: Path, before: Path) -> Access:
    """The access list of `folder`, with the one an older release keeps in `before` taken into it.
    That one goes only when all of it is here, so after a cut at any point it is done again."""
    old, new = before / FILE, folder / FILE
    try:
        if not before.is_dir():
            return in_folder(folder)
        if FILE not in map(str.lower, os.listdir(before)):
            with suppress(OSError):
                before.rmdir()
            return in_folder(folder)
        if os.path.lexists(new) and not (old.stat().st_size and new.stat().st_size):

            raise AccessUnavailable("One of the two access lists is empty.")
        links, lines = _whole(old)
        if not any(os.path.lexists(f"{new}{end}") for end in ("", "-journal")):
            with suppress(OSError):
                old.rename(new)
        made = Access(folder)
        if os.path.lexists(old):
            made.take_in(links, lines)
        with suppress(OSError):
            old.unlink(missing_ok=True)
            before.rmdir()
        return made
    except (AccessError, OSError, TypeError, ValueError):
        return stand_in(OLDER_HELP)


def in_folder(directory: Path) -> Access:
    """The access list of this folder, made when missing."""
    try:
        directory.mkdir(exist_ok=True)
        return Access(directory)
    except (AccessError, OSError):
        return stand_in()





_STATES = {
    "finished": "Finished",
    "ended_by_him": "Ended by the model",
    "never_started": "Not started yet",
    "starting": "Starting",
    "ending": "Stopping",
    "running": "Running",
    "pc_in_use": "Paused",
    "model_down": "Waiting for the model",
    "machine_down": "Waiting for the model's machine",
    "unknown": "Not known",
}
_DOING = {
    "thinking": "Thinking",
    "writing": "Writing",
    "tool": "Using a tool",
    "processing": "Reading",
    "waiting": "Waiting",
    "paused": "Pausing",
    "between": "Between steps",
}


class ViewPage:
    """What a view-only access reads. Built field by field: nothing new in the owner's own
    answers gets here by itself."""

    def __init__(self, life: Life):
        self._life = life
        self._lock = threading.Lock()
        self._made: dict[bool, tuple[float, dict]] = {}

    def read(self, *, activity: bool) -> dict:
        with self._lock:
            now = time.monotonic()
            at, page = self._made.get(activity, (-VIEW_SECONDS, {}))
            if now - at >= VIEW_SECONDS:
                page = self._page(activity)
                self._made[activity] = time.monotonic(), page
            return page

    def _page(self, activity: bool) -> dict:
        life = self._life
        status = life.status()
        running, context = status["running"], status["context"]
        page = {
            "name": life.name,
            "now": status["now"],
            "state": "" if life.no_run else _STATES.get(status["state"], "Stopped"),
            "doing": _DOING.get(status["doing"]["what"]) if running else None,
            "context": {
                "no": context["no"] or context["last"],
                "tokens": context["tokens"],
                "window": life.s.context_tokens,
            },
            "speed": status["speed"] if running else None,
            "since": status["uptime_since"],
            "last_reply": status["last_reply_ts"],
            "activity": None,
        }
        if activity:
            newest = life.items_before(2**53, ["thinking", "wrote", "did"], VIEW_ITEMS)
            page["activity"] = [self._item(item) for item in newest]
        return page

    @staticmethod
    def _item(item: dict) -> dict:
        out = {"id": item["id"], "ts": item["ts"], "group": item["group"]}
        if item["group"] == "did":
            words = TOOL_WORDS.get(item["tool"], "used a tool").replace("{who}", "the owner")
            return {**out, "text": words}
        text = item["text"]
        return {**out, "text": text[:VIEW_TEXT] + ("…" if len(text) > VIEW_TEXT else "")}
