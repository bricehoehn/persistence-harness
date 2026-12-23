"""The owner's other devices: added here with a one-time code, known by a key of their own, removed
at once.

Only this PC adds and removes them (ROUTES belong into the local entry's table). A device gives
the code, names itself and gets its key as a cookie; here only the key's digest is kept, beside
the view-only links in access.db (ui/access.py). A view-only device also stands among those links,
with the same key: so the page server itself shows it no more than any other viewer.

Which devices there are is held in memory, so that a stop from one of them never waits for a
file. The background host is the only program that changes them."""

import contextlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from http import HTTPStatus
from pathlib import Path

from ui import access
from ui.access import OWNER, VIEW, Access, AccessError, AccessUnavailable, Caller

ROUTE = "/api/devices"
ROUTES = frozenset({ROUTE, *(f"{ROUTE}/{act}" for act in ("add", "cancel", "remove"))})
MOST = 20
LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_MEANT = str.maketrans("OIL", "011", " -")
LENGTH, TRIES, CODE_SECONDS = 8, 5, 600.0
AGAIN_SECONDS = 5.0
WRITE_SECONDS = 600.0
UNREAD = "The list of devices on the PC could not be used. Try again in a moment."
WRONG = "This code is not right, or it has ended. Look at the PC, or ask for a new one there."


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    role: str
    kind: str
    made: float
    last: float


@dataclass
class _Offer:
    code: str
    role: str
    activity: bool
    until: float
    wrong: int = 0


class Devices:
    """folder(): where access.db is, or None as long as there is none."""

    def __init__(self, folder: Callable[[], Path | None]):
        self._folder = folder
        self.removed: Callable[[str], None] = lambda _device: None
        self._store: Access | None = None
        self._devices: dict[str, Device] = {}
        self._keys: dict[str, str] = {}
        self._written: dict[str, float] = {}
        self._guard = threading.Lock()
        self._turn = threading.Lock()
        self._tried = -AGAIN_SECONDS
        self._offer: _Offer | None = None
        self._added = ""



    def load(self) -> bool:
        """Whether the devices are known. Tried again at most every few seconds."""
        if self._store is not None:
            return True
        if not self._turn.acquire(blocking=False):
            return False
        try:
            if self._store is None and time.monotonic() - self._tried >= AGAIN_SECONDS:
                self._tried = time.monotonic()
                with contextlib.suppress(AccessError):
                    self._read()
            return self._store is not None
        finally:
            self._turn.release()

    def _read(self) -> None:
        if (folder := self._folder()) is None:
            raise AccessUnavailable(UNREAD)
        store = Access(folder)
        with store._open() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
                "role TEXT NOT NULL, kind TEXT NOT NULL, made REAL NOT NULL, last REAL NOT NULL, "
                "key TEXT NOT NULL UNIQUE)"
            )

            db.execute(
                "DELETE FROM views WHERE id LIKE ? AND id NOT IN (SELECT id FROM devices)",
                (f"{access.DEVICE}%",),
            )
            rows = db.execute(
                "SELECT id, name, role, kind, made, last, key FROM devices"
            ).fetchall()
        with self._guard:
            self._devices = {row[0]: Device(*row[:6]) for row in rows}
            self._keys = {row[6]: row[0] for row in rows}
        self._store = store

    def _open(self) -> Access:
        if self._store is None:
            self._read()
        return self._store



    def known(self, key: str) -> Device | None:
        """Whose key this is. It counts as seen now."""
        if not key or not self.load():
            return None
        now = time.time()
        with self._guard:
            device = self._devices.get(self._keys.get(access._digest(key), ""))
            if device is None:
                return None
            self._devices[device.id] = device = replace(device, last=now)
            due = not 0 <= now - self._written.get(device.id, 0.0) < WRITE_SECONDS
            if due:
                self._written[device.id] = now
        if due:
            threading.Thread(target=self._write_last, args=(device,), daemon=True).start()
        return device

    def still(self, device: Device) -> bool:
        with self._guard:
            return device.id in self._keys.values()

    def _write_last(self, device: Device) -> None:
        with contextlib.suppress(AccessError), self._store._open() as db:
            db.execute("UPDATE devices SET last=? WHERE id=?", (device.last, device.id))

    def redeem(self, given: str, name: str, agent: str) -> str:
        """The key of a new device. The code works once; five wrong ones end it."""
        with self._turn:
            offer = self._live_offer()
            code = given.upper().translate(_MEANT)
            if offer is None:
                raise AccessError(WRONG)
            if not hmac.compare_digest(code.encode("utf-8", "replace"), offer.code.encode()):
                offer.wrong += 1
                self._open().note(_caller("Unknown", "none", agent), "Refused: device code")
                raise AccessError(WRONG)
            if name != name.strip() or not access._NAME.fullmatch(name):
                raise AccessError("Give this device a name of up to 40 characters.")
            with self._guard:
                names = {device.name.casefold() for device in self._devices.values()}
            if name.casefold() in names:
                raise AccessError("Another device has this name already. Choose another one.")
            key = self._add(offer, name, agent)
            self._offer, self._added = None, name
            return key

    def _add(self, offer: _Offer, name: str, agent: str) -> str:
        store, now = self._open(), time.time()
        caller = _caller(name, offer.role, agent)
        if offer.role == VIEW:
            asked = {"name": name, "days": None, "activity": offer.activity}
            view, key = store.create(caller, asked, device=True)
            own = view.id
        else:
            own, key = f"{access.DEVICE}{secrets.token_hex(8)}", secrets.token_urlsafe(32)
        device = Device(own, name, offer.role, caller.device, now, now)
        digest = access._digest(key)
        try:
            with store._open() as db:
                row = (own, name, offer.role, device.kind, now, now, digest)
                db.execute("INSERT INTO devices VALUES (?, ?, ?, ?, ?, ?, ?)", row)
        except AccessError:
            if offer.role == VIEW:
                with contextlib.suppress(AccessError):
                    store.end(caller, {"view": own}, device=True)
            raise
        with self._guard:
            self._devices[own], self._keys[digest] = device, own
            self._written[own] = now
        store.note(caller, "Device added", run="")
        return key



    def _live_offer(self) -> _Offer | None:
        offer = self._offer
        if offer and (offer.wrong >= TRIES or time.monotonic() >= offer.until):
            offer = self._offer = None
        return offer

    def offer(self, role: str, activity: bool) -> None:
        """A new code. The one before ends."""
        with self._turn:
            self._open()
            if len(self._devices) >= MOST:
                raise AccessError(f"There can be up to {MOST} devices. Remove one first.")
            code = "".join(secrets.choice(LETTERS) for _ in range(LENGTH))
            until = time.monotonic() + CODE_SECONDS
            self._offer, self._added = _Offer(code, role, activity, until), ""

    def cancel(self) -> None:
        with self._turn:
            self._offer = None

    def remove(self, own: str) -> None:
        """Shut out first, at once, and then taken off the list."""
        with self._turn:
            store = self._open()
            with self._guard:
                device = self._devices.get(own)
                self._keys = {digest: id_ for digest, id_ in self._keys.items() if id_ != own}
            if device is None:
                raise AccessError("This device had been removed already.")
            self.removed(own)
            here = _caller("Owner", OWNER, "", "This PC")
            try:
                with store._open() as db:
                    db.execute("DELETE FROM devices WHERE id=?", (own,))
                    db.execute("DELETE FROM views WHERE id=?", (own,))
            except AccessError:
                raise AccessUnavailable(
                    "It is shut out, but only until this program is started again: the list on "
                    "the PC could not be changed. Remove it once more."
                ) from None
            with self._guard:
                del self._devices[own]
            store.note(here, f"Device removed: {device.name}")

    def look(self) -> dict:
        with self._turn:
            self._open()
            offer = self._live_offer()
            with self._guard:
                devices = sorted(self._devices.values(), key=lambda d: d.last, reverse=True)
        said = None
        if offer:
            left = max(0, round(offer.until - time.monotonic()))
            said = {"code": offer.code, "role": offer.role, "seconds": left}
        return {
            "now": time.time(),
            "devices": [vars(device) for device in devices],
            "offer": said,
            "added": self._added,
            "most": MOST,
        }

    def answer(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        """The page's requests. Whoever calls this has made sure that they come from this PC."""
        body = body or {}
        act = (method, path.removeprefix(ROUTE).removeprefix("/"))
        try:
            if act == ("POST", "add"):
                role, activity = body.get("role"), body.get("activity", False)
                if role not in (OWNER, VIEW) or type(activity) is not bool:
                    raise AccessError("Choose what the device may do.")
                self.offer(role, activity and role == VIEW)
            elif act == ("POST", "cancel"):
                self.cancel()
            elif act == ("POST", "remove"):
                if type(body.get("id")) is not str:
                    raise AccessError("Choose a device.")
                self.remove(body["id"])
            elif act != ("GET", ""):
                return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}
            return HTTPStatus.OK, self.look()
        except AccessUnavailable as error:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)}
        except AccessError as error:
            return HTTPStatus.BAD_REQUEST, {"error": str(error)}

    def close(self) -> None:
        if self._store is not None:
            self._store.close()


def _caller(who: str, role: str, agent: str, entry: str = "Remote entry") -> Caller:
    return Caller(role, who, entry, access.device_of(agent))
