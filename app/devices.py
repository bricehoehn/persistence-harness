"""The owner's other devices: how one is added, the key it is known by, and its end.

Added in one of two ways, and never without the owner's yes:
  - it asks (POST /api/pair/ask), and "<name> wants to connect" stands at the PC and on every
    device that is added already. The name is the one Tailscale has for the address the question
    came from. Where Tailscale has none, what its browser says of itself is shown, and marked so.
    One question for each address: whoever asks cannot take another's name, and a new question of
    the same address ends the one before. It ends after five minutes, or when the browser that
    asked takes it back. After a "No" that address waits. The answer goes only to the browser that
    asked: it alone has the ticket;
  - or it gives a one-time code, that was made at the PC or on an added device.

It gets its key as a cookie. Here only the key's digest is kept, beside the history in access.db
(ui/access.py). A page on the home screen of a phone is a browser of its own: it gets a key of its
own, but belongs to the same device and ends with it.

Which devices there are is held in memory, so that a stop from one of them never waits for a
file. The background host is the only program that changes them."""

import contextlib
import hmac
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from http import HTTPStatus
from pathlib import Path

from ui import access
from ui.access import OWNER, Access, AccessError, AccessUnavailable, Caller

ROUTE = "/api/devices"
ACTS = ("add", "cancel", "remove", "allow", "refuse", "icon")
ROUTES = frozenset({ROUTE, *(f"{ROUTE}/{act}" for act in ACTS)})
MOST = 20
LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_MEANT = str.maketrans("OIL", "011", " -")
LENGTH, TRIES, CODE_SECONDS = 8, 5, 600.0
ASK_SECONDS, ASKS = 300.0, 3
REFUSED_SECONDS = 600.0
ASKED_AT_MOST, ASKED_WITHIN = 6, 3600.0
FETCH_SECONDS = 3600.0
ICON_SECONDS = 600.0
AGAIN_SECONDS = 5.0
WRITE_SECONDS = 600.0
UNREAD = "The list of devices on the PC could not be used. Try again in a moment."
WRONG = "This code is not right, or it has ended. Look at the PC, or ask for a new one there."
WAIT = "Not now. Wait a few minutes, then ask again, or use a code."
OVER = "This question has ended. Ask again on that device."


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    role: str
    kind: str
    made: float
    last: float


@dataclass(frozen=True)
class Asker:
    """Which added device a request comes from, and its address in Tailscale. None: the PC."""

    device: Device
    address: str


@dataclass
class _Offer:
    code: str
    until: float
    wrong: int = 0


@dataclass
class _Ask:
    id: str
    ticket: str
    address: str
    name: str
    named: bool
    kind: str
    agent: str
    number: str
    until: float
    state: str = "asking"
    icon_of: str = ""


class Devices:
    """folder(): where access.db is, or None as long as there is none."""

    def __init__(self, folder: Callable[[], Path | None]):
        self._folder = folder
        self.removed: Callable[[str], None] = lambda _device: None
        self.asked_now: Callable[[], None] = lambda: None
        self.joined: Callable[[str], None] = lambda _name: None
        self._store: Access | None = None
        self._devices: dict[str, Device] = {}
        self._keys: dict[str, str] = {}
        self._icons: set[str] = set()
        self._written: dict[str, float] = {}
        self._guard = threading.Lock()
        self._turn = threading.Lock()
        self._tried = -AGAIN_SECONDS
        self._offer: _Offer | None = None
        self._asks: dict[str, _Ask] = {}
        self._times: deque[tuple[str, float]] = deque()
        self._refused: dict[str, float] = {}
        self._icon: dict[str, tuple[str, float]] = {}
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
                "CREATE TABLE IF NOT EXISTS device_icons (key TEXT PRIMARY KEY, "
                "device TEXT NOT NULL, made REAL NOT NULL)"
            )

            db.execute("DELETE FROM devices WHERE role != ?", (OWNER,))
            db.execute("DELETE FROM views WHERE id LIKE ?", (f"{access.DEVICE}%",))
            db.execute("DELETE FROM device_icons WHERE device NOT IN (SELECT id FROM devices)")
            rows = db.execute(
                "SELECT id, name, role, kind, made, last, key FROM devices"
            ).fetchall()
            icons = db.execute("SELECT key, device FROM device_icons").fetchall()
        with self._guard:
            self._devices = {row[0]: Device(*row[:6]) for row in rows}
            self._keys = {row[6]: row[0] for row in rows} | dict(icons)
            self._icons = {device for _, device in icons}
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
            if name.casefold() in self._names():
                raise AccessError("Another device has this name already. Choose another one.")
            key = self._add(name, agent)
            self._offer, self._added = None, name
            self.joined(name)
            return key

    def _names(self) -> set[str]:
        with self._guard:
            return {device.name.casefold() for device in self._devices.values()}

    def _add(self, name: str, agent: str) -> str:
        store, now = self._open(), time.time()
        if len(self._devices) >= MOST:
            raise AccessError(_full())
        caller = _caller(name, OWNER, agent)
        own, key = f"{access.DEVICE}{secrets.token_hex(8)}", secrets.token_urlsafe(32)
        device = Device(own, name, OWNER, caller.device, now, now)
        digest = access._digest(key)
        with store._open() as db:
            row = (own, name, OWNER, device.kind, now, now, digest)
            db.execute("INSERT INTO devices VALUES (?, ?, ?, ?, ?, ?, ?)", row)
        with self._guard:
            self._devices[own], self._keys[digest] = device, own
            self._written[own] = now
        store.note(caller, "Device added", run="")
        return key



    def ask(self, address: str, name: str | None, agent: str, ticket: str = "") -> tuple[dict, str]:
        """How its question stands, and the ticket of the browser that asked. `name`: Tailscale's
        for this address, if it has one. Refused with words when it may not ask now."""
        with self._turn:
            store, now = self._open(), time.monotonic()
            self._tidy(now)
            if (known := self._own(address, ticket)) and known.state != "refused":
                return self._said(known, now), ticket
            kind = access.device_of(agent)
            made = secrets.token_urlsafe(32)
            ask = _Ask(
                secrets.token_hex(8),
                access._digest(made),
                address,
                self._free(name or kind.partition(",")[0]),
                name is not None,
                kind,
                agent,
                f"{secrets.randbelow(90) + 10}",
                now + ASK_SECONDS,
            )
            if (own := self._icon.pop(address, ("",))[0]) in self._devices:
                ask.state, ask.icon_of = "allowed", own
                self._asks[address] = ask
                return self._said(ask, now), made
            others = [one for one in self._asks.values() if one.address != address]
            asked = [who for who, _ in self._times]
            if (
                now < self._refused.get(address, 0.0)
                or asked.count(address) >= ASKED_AT_MOST
                or len(asked) >= 4 * ASKED_AT_MOST
                or sum(one.state == "asking" for one in others) >= ASKS
            ):
                raise AccessError(WAIT)
            if len(self._devices) >= MOST:
                raise AccessError(_full())
            self._times.append((address, now))
            self._asks[address] = ask
            store.note(_caller(ask.name, "none", agent), "Device asked to connect")
            self.asked_now()
            return self._said(ask, now), made

    def asked(self, address: str, ticket: str) -> tuple[dict, str]:
        """How the question goes on, and once, after a yes, the key. Only now it is added: nobody
        stands on the list who never came for the answer."""
        with self._turn:
            now = time.monotonic()
            self._tidy(now)
            if (ask := self._own(address, ticket)) is None:
                return {"state": "ended"}, ""
            if ask.state != "allowed":
                return self._said(ask, now), ""
            del self._asks[address]
            if ask.icon_of:
                key, name = self._add_icon(ask), "An icon on the home screen"
            else:
                name = self._free(ask.name)
                key, self._added = self._add(name, ask.agent), name
            self.joined(name)
            return self._said(ask, now), key

    def withdraw(self, address: str, ticket: str) -> dict:
        """The device takes its own question back. How often it may ask stays as it was."""
        with self._turn:
            self._tidy(time.monotonic())
            if (ask := self._own(address, ticket)) and ask.state != "refused":
                del self._asks[address]
                self.asked_now()
            return {"state": "ended"}

    def _own(self, address: str, ticket: str) -> _Ask | None:
        ask = self._asks.get(address)
        good = ask and hmac.compare_digest(ask.ticket, access._digest(ticket))
        return ask if good else None

    def _said(self, ask: _Ask, now: float) -> dict:
        """For the device that asks: nothing of the PC or of a run."""
        left = max(0, round(ask.until - now))
        return {"state": ask.state, "number": ask.number, "seconds": left}

    def _free(self, name: str) -> str:
        """This name, or with a number behind it while another device has it."""
        name, names = (name.strip() or "Device")[:36], self._names()
        if not access._NAME.fullmatch(name):
            name = "Device"
        tried = (name if n == 1 else f"{name} {n}" for n in range(1, MOST + 3))
        return next(one for one in tried if one.casefold() not in names)

    def _tidy(self, now: float) -> None:
        while self._times and now - self._times[0][1] > ASKED_WITHIN:
            self._times.popleft()
        self._asks = {at: ask for at, ask in self._asks.items() if now < ask.until}
        self._refused = {at: until for at, until in self._refused.items() if now < until}
        self._icon = {at: one for at, one in self._icon.items() if now < one[1]}

    def _add_icon(self, ask: _Ask) -> str:
        store, key = self._open(), secrets.token_urlsafe(32)
        digest = access._digest(key)
        with self._guard:
            if (device := self._devices.get(ask.icon_of)) is None:
                raise AccessError(OVER)
        with store._open() as db:
            row = (digest, device.id, time.time())
            db.execute("INSERT INTO device_icons VALUES (?, ?, ?)", row)
        with self._guard:
            self._keys[digest] = device.id
            self._icons.add(device.id)
        store.note(_caller(device.name, OWNER, ask.agent), "Page on the home screen added")
        return key

    def asking(self) -> list[dict]:
        """For the owner's pages. Never waits: a change that is under way is seen at the next look."""
        now, asks = time.monotonic(), list(self._asks.values())
        return [
            {
                "id": ask.id,
                "name": ask.name,
                "named_by": "tailscale" if ask.named else "itself",
                "kind": ask.kind,
                "number": ask.number,
                "seconds": round(ask.until - now),
            }
            for ask in asks
            if ask.state == "asking" and now < ask.until
        ]



    def decide(self, own: str, yes: bool, here: Caller) -> None:
        with self._turn:
            store, now = self._open(), time.monotonic()
            self._tidy(now)
            found = (one for one in self._asks.values() if one.id == own and one.state == "asking")
            if (ask := next(found, None)) is None:
                raise AccessError(OVER)
            if not yes:
                ask.state = "refused"
                self._refused[ask.address] = now + REFUSED_SECONDS
                return store.note(here, f"Device refused: {ask.name}")
            ask.state, ask.until = "allowed", now + FETCH_SECONDS
            return store.note(here, f"Device allowed: {ask.name}")

    def icon(self, asker: Asker | None) -> None:
        """The next new page on this very device is its own, without a question, once and soon."""
        if asker is None:
            raise AccessError("Do this on the device itself.")
        with self._turn:
            self._icon[asker.address] = asker.device.id, time.monotonic() + ICON_SECONDS

    def _live_offer(self) -> _Offer | None:
        offer = self._offer
        if offer and (offer.wrong >= TRIES or time.monotonic() >= offer.until):
            offer = self._offer = None
        return offer

    def offer(self) -> None:
        """A new code. The one before ends."""
        with self._turn:
            self._open()
            if len(self._devices) >= MOST:
                raise AccessError(_full())
            code = "".join(secrets.choice(LETTERS) for _ in range(LENGTH))
            self._offer, self._added = _Offer(code, time.monotonic() + CODE_SECONDS), ""

    def cancel(self) -> None:
        with self._turn:
            self._offer = None

    def remove(self, own: str, here: Caller) -> None:
        """Shut out first, at once, and then taken off the list."""
        with self._turn:
            store = self._open()
            with self._guard:
                device = self._devices.get(own)
                self._keys = {digest: id_ for digest, id_ in self._keys.items() if id_ != own}
            if device is None:
                raise AccessError("This device had been removed already.")
            self.removed(own)
            self._icon = {at: one for at, one in self._icon.items() if one[0] != own}
            try:
                with store._open() as db:
                    db.execute("DELETE FROM devices WHERE id=?", (own,))
                    db.execute("DELETE FROM device_icons WHERE device=?", (own,))
            except AccessError:
                raise AccessUnavailable(
                    "It is shut out, but only until this program is started again: the list on "
                    "the PC could not be changed. Remove it once more."
                ) from None
            with self._guard:
                del self._devices[own]
                self._icons.discard(own)
            store.note(here, f"Device removed: {device.name}")

    def there(self) -> dict[str, str]:
        """The devices there are now: number and name. From memory, never waits."""
        with self._guard:
            return {device.id: device.name for device in self._devices.values()}

    def look(self, asker: Asker | None = None) -> dict:
        with self._turn:
            self._open()
            offer = self._live_offer()
            with self._guard:
                devices = sorted(self._devices.values(), key=lambda d: d.last, reverse=True)
                icons = set(self._icons)
        said = None
        if offer:
            left = max(0, round(offer.until - time.monotonic()))
            said = {"code": offer.code, "seconds": left}
        own = asker.device.id if asker else ""
        return {
            "now": time.time(),
            "devices": [
                {
                    "id": one.id,
                    "name": one.name,
                    "kind": one.kind,
                    "made": one.made,
                    "last": one.last,
                    "here": one.id == own,
                    "icon": one.id in icons,
                }
                for one in devices
            ],
            "offer": said,
            "asking": self.asking(),
            "added": self._added,
            "most": MOST,
        }

    def answer(
        self, method: str, path: str, body: dict | None = None, asker: Asker | None = None
    ) -> tuple[int, dict]:
        """The page's requests, from this PC or from an added device (`asker`)."""
        body = body or {}
        act = (method, path.removeprefix(ROUTE).removeprefix("/"))
        here = _caller("Owner", OWNER, "", "This PC")
        if asker is not None:
            here = replace(_caller("Owner", OWNER, ""), device=asker.device.name)
        try:
            if act == ("POST", "add"):
                self.offer()
            elif act == ("POST", "cancel"):
                self.cancel()
            elif act == ("POST", "icon"):
                self.icon(asker)
            elif method == "POST" and act[1] in ("remove", "allow", "refuse"):
                if type(own := body.get("id")) is not str:
                    raise AccessError("Choose a device.")
                if act[1] == "remove":
                    self.remove(own, here)
                else:
                    self.decide(own, act[1] == "allow", here)
            elif act != ("GET", ""):
                return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}
            return HTTPStatus.OK, self.look(asker)
        except AccessUnavailable as error:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)}
        except AccessError as error:
            return HTTPStatus.BAD_REQUEST, {"error": str(error)}

    def close(self) -> None:
        if self._store is not None:
            self._store.close()


def _full() -> str:
    return f"There can be up to {MOST} devices. Remove one first."


def _caller(who: str, role: str, agent: str, entry: str = "Remote entry") -> Caller:
    return Caller(role, who, entry, access.device_of(agent))
