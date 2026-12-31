"""What the owner is told with the page closed: by the icon beside the clock, and on the paired
devices where he switched it on (app/push.py says what the push service learns).

Only what matters: the run wrote a message, something needs him, something went wrong, all is
downloaded. Never the text of a message. What he did himself is no news.

The host looks every few seconds (News.look) and tells (Notices.tell). Kept is only what each
device needs to be reached: host\\notices.json."""

import contextlib
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path

from . import push
from .first_run import write

ROUTE = "/api/notices"
LAST, TEST = f"{ROUTE}/last", f"{ROUTE}/test"
ROUTES = frozenset({ROUTE, LAST, TEST})
PC = ""
LOOKING_SECONDS = 10.0
TEST_SECONDS = 5.0
MESSAGE, NEEDS, WRONG, READY, ADDED = "message", "needs you", "wrong", "ready", "added"
NEARLY = 99
URGENT = {MESSAGE, NEEDS, WRONG, ADDED}
SEE = "Open the page to see it."
UNWRITTEN = "This could not be saved on the PC. Try again in a moment."
NOT_HERE = "This browser gave no address for notifications. Switch them off and on again."

OWN_STOP = re.compile(r"(\([^)]*\) )?emergency stop at ")
STOPPED = "Checked afterwards: everything is stopped"


@dataclass(frozen=True)
class Notice:
    id: int
    kind: str
    title: str
    text: str


class Notices:
    """devices(): the devices there are now, number and name. `contact`: the address that the push
    services may ask for the maker of this program."""

    def __init__(self, data: Path, contact: str, devices: Callable[[], dict], send=push.send):
        self._file = data / "host" / "notices.json"
        self._contact, self._devices, self._send = contact, devices, send
        self._guard = threading.Lock()
        self._seen: dict[str, float] = {}
        self._tested: dict[str, float] = {}
        self.last: Notice | None = None
        self._quiet = False



    def _kept(self) -> dict:
        nothing = {"key": "", "pc": True, "devices": {}}
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            said = json.loads(self._file.read_text("utf-8"))
            nothing["pc"] = said["pc"] is not False
            if push.good_key(said["key"]):
                devices = {k: v for k, v in dict(said["devices"]).items() if push.usable(v)}
                nothing |= {"key": said["key"], "devices": devices}
        return nothing

    def _change(self, act: Callable[[dict], None]) -> dict:
        with self._guard:
            kept = self._kept()
            act(kept)
            self._file.parent.mkdir(exist_ok=True)
            write(self._file, json.dumps(kept))
            return kept



    def looked(self, who: str) -> None:
        self._seen[who] = time.monotonic()

    def looks(self, who: str) -> bool:
        return time.monotonic() - self._seen.get(who, -LOOKING_SECONDS) < LOOKING_SECONDS

    def for_pc(self) -> dict | None:
        """What the icon tells, once for each number."""
        last = self.last
        return vars(last) if last and not self._quiet and self._kept()["pc"] else None



    def tell(self, kind: str, title: str, text: str = SEE) -> None:
        """Never waits for a push service."""
        self._note(kind, title, text, self.looks(PC))
        kept, there = self._kept(), self._devices()
        to = {
            who: address
            for who, address in kept["devices"].items()
            if who in there and not self.looks(who)
        }
        if to:
            given = (kept["key"], to, kind in URGENT)
            threading.Thread(target=self._push, args=given, daemon=True).start()

    def _note(self, kind: str, title: str, text: str, quiet: bool) -> None:
        self._quiet = quiet
        self.last = Notice((self.last.id if self.last else 0) + 1, kind, title, text)

    def _push(self, key: str, to: dict[str, str], urgent: bool) -> list[str]:
        """What went wrong, in words without an address."""
        faults = []
        for who, address in to.items():
            try:
                self._send(key, address, self._contact, urgent=urgent)
            except push.PushError as error:
                faults.append(str(error))
                if error.gone:
                    self.forget(who, address)
            except OSError as error:
                faults.append(type(error).__name__)
        return faults

    def forget(self, who: str, address: str | None = None) -> None:
        """A device that was removed, or whose address ended (and was not changed meanwhile)."""

        def act(kept):
            if address in (None, kept["devices"].get(who)):
                kept["devices"].pop(who, None)

        with contextlib.suppress(OSError):
            if who in self._kept()["devices"]:
                self._change(act)



    def look(self, who: str) -> dict:
        kept, there = self._kept(), self._devices()
        if not kept["key"]:

            def new_key(now):
                now["key"] = now["key"] or push.new_key()

            kept = self._change(new_key)
        return {
            "on": kept["pc"] if who == PC else who in kept["devices"],
            "key": push.public_key(kept["key"]),
            "devices": [
                {"name": name, "on": id_ in kept["devices"]} for id_, name in there.items()
            ],
        }

    def answer(self, method: str, path: str, body: dict | None = None, asker=None) -> tuple:
        who = PC if asker is None else asker.device.id
        if (method, path) == ("GET", LAST):
            last = self.last or Notice(0, "", "", "")
            return HTTPStatus.OK, {"id": last.id, "title": last.title, "text": last.text}
        try:
            if (method, path) == ("POST", TEST):
                return self._test(who)
            if (method, path) == ("POST", ROUTE):
                if refused := self._switch(who, body or {}):
                    return HTTPStatus.BAD_REQUEST, {"error": refused}
            elif (method, path) != ("GET", ROUTE):
                return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}
            return HTTPStatus.OK, self.look(who)
        except OSError:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": UNWRITTEN}

    def _switch(self, who: str, body: dict) -> str:
        """Why it was not switched, or nothing."""
        on, given = body.get("on"), body.get("subscription")
        if type(on) is not bool:
            return "that request was not understood"
        address = given.get("endpoint") if isinstance(given, dict) else None

        if on and who != PC and not (push.usable(address) and self._kept()["key"]):
            return NOT_HERE

        def act(kept):
            if who == PC:
                kept["pc"] = on
            elif on:
                kept["devices"][who] = address
            else:
                kept["devices"].pop(who, None)

        self._change(act)
        if who == PC and on:
            self._quiet = True
        return ""

    def _test(self, who: str) -> tuple:
        now, kept = time.monotonic(), self._kept()
        if not (kept["pc"] if who == PC else who in kept["devices"]):
            return HTTPStatus.CONFLICT, {"error": "Notifications are off here."}
        if now - self._tested.get(who, -TEST_SECONDS) < TEST_SECONDS:
            return HTTPStatus.CONFLICT, {"error": "One is on its way. Wait a moment."}
        self._tested[who] = now
        self._note(READY, "Notifications work", "This is a test.", who != PC)
        if who != PC and (faults := self._push(kept["key"], {who: kept["devices"][who]}, True)):
            words = f"It could not be sent: {faults[0]}."
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": words}
        return HTTPStatus.OK, self.look(who)


class News:
    """What is new since the look before. The first look at a run only takes note of what is there:
    after a new start of this program nothing old is told again."""

    def __init__(self):
        self._run: Path | None = None
        self._letters: set[str] = set()
        self._alert, self._approval, self._trouble = "", None, ""
        self._load: dict | None = None
        self._most = 0
        self._asks: set[str] = set()

    def look(
        self, life, trouble: str, load: dict | None, asks: list[dict], name: str = ""
    ) -> list[tuple]:
        """(kind, title[, text]) for each. `life`: the run shown, or None while its page is away.
        `name`: as for of_run."""
        found = [] if life is None else self.of_run(life, name)
        if trouble and not self._trouble:
            found.append((WRONG, "The page of the run cannot be opened"))
        self._trouble = trouble
        found += self._of_load(load)
        found += [
            (NEEDS, f"{ask['name']} wants to connect")
            for ask in asks
            if ask["id"] not in self._asks
        ]
        self._asks = {ask["id"] for ask in asks}
        return found

    def of_run(self, life, name: str = "") -> list[tuple]:
        """`name`: what to call it when that is not the run's own name (one of two models)."""
        name = name or life.name
        letters, alert = set(life.unread()), life._alerts()["alert"] or {}
        session = life.approval_session
        waits = session.pending() if session is not None else None

        waits = waits.request_id if waits else self._approval
        asked = [(NEEDS, f"{name} waits for your yes")] if waits != self._approval else []
        before = self._letters, self._alert
        self._letters, self._alert, self._approval = letters, alert.get("key", ""), waits
        if self._run != life.folder:
            self._run = life.folder
            return asked
        found = asked
        if letters - before[0]:
            found.append((MESSAGE, f"{name} sent you a message"))
        text = str(alert.get("text", ""))
        own = OWN_STOP.match(text) and STOPPED in text
        if self._alert and self._alert != before[1] and not own:
            found.append((WRONG, f"Something went wrong with {name}"))
        return found

    def _of_load(self, load: dict | None) -> list[tuple]:
        """All of it was there: only then "downloaded" is said. One that was paused, broken off or
        taken back ends without a word."""
        had, has, most = self._load or {}, load or {}, self._most
        self._load = load
        over = bool(had) and had["what"] != has.get("what")
        self._most = max(0 if over else most, has.get("percent") or 0)
        if has.get("failed") and not had.get("failed"):
            return [(WRONG, f"Something went wrong with {has['what']}", str(has["failed"]))]
        if has.get("waits") and not had.get("waits"):
            return [(NEEDS, "The PC has a question", str(has["waits"]))]
        if over and most >= NEARLY and not had.keys() & {"failed", "paused"}:
            return [(READY, f"{had['what']} is downloaded" if has else "Everything is ready")]
        return []
