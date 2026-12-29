"""What the page can know and ask about a new version. The work itself is the window's
(app/windows/Update.cs): it looks, loads, proves and hands over to the installer, because it alone
goes on while this host is closed for that. It says how that stands (told), and takes the page's
wishes from the state it reads all the time (wish).

How far this can be trusted:
  - looked at is one address, built into the program: the text update.json of the newest release of
    the product's own page. Nothing else than an https request goes there: no version, no name.
  - that text names one installer, its size and its SHA-256, and only an installer of that same
    page is loaded. What does not fit is deleted, and it stays closed to others until it runs.
  - the SHA-256 finds damage. It does not help against whoever can change releases there (the
    owner's account at GitHub, a key or a program with rights to it, GitHub itself).
  - against that helps the signature: Update.cs takes no text without that of a key built into the
    program ("update_keys" in product.json), and this key is not kept at GitHub. The build refuses
    an address without a key. See app/release/sign.ps1.
  - without an address, as in 1.1.0, nothing is looked for and nothing of this is offered.
  - a copy that runs from its folder (from-source) looks for none either, whatever product.json says:
    the address leads to the installer of the original program, which is not a newer one of this copy.
  - another program of this Windows user can change this program itself; no update guards that."""

import re
import threading
from collections.abc import Callable
from http import HTTPStatus

from harness import place

ROUTE = "/api/app/update"
ROUTES = frozenset({ROUTE})
ACTS = ("look", "now", "later")
STATES = ("offer", "loading", "stopping", "installing", "failed")
MOST_WORDS = 2000
NO_WINDOW = "The program's window at the PC does not answer. Open it there, then try again."
NOTHING = "There is no update to install. Check again."
NEVER = "This version does not look for updates."
OTHER = "{} is working now. It would be stopped for the update. Check again and choose."


def possible(product: dict) -> bool:
    """Whether this copy looks for new versions of itself."""
    return place.INSTALLED and bool(product.get("update_address"))


class Updates:
    """possible: whether the program has an address to look at. run(): the name of the run that
    works, or "". wake(): the window should read the state."""

    def __init__(self, possible: bool, run: Callable[[], str], wake: Callable[[], None]):
        self._possible, self._run, self._wake = possible, run, wake
        self._guard = threading.Lock()
        self._now: dict | None = None
        self._said = ""
        self.wish: dict = {"id": 0, "act": "", "run": ""}
        self.window = lambda: True

    def told(self, body: dict) -> tuple[dict, None]:
        """From the window, at each change. {"state": ""}: nothing to offer."""

        def words(name: str) -> str:
            return str(body.get(name) or "")[:MOST_WORDS]

        def number(name: str) -> int:
            return value if type(value := body.get(name)) is int and value >= 0 else 0

        state, version = body.get("state"), words("version")
        now = None
        if state in STATES and re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){2}", version):
            now = {
                "state": state,
                "version": version,
                "notes": words("notes"),
                "bytes": number("bytes"),
                "percent": min(100, number("percent")),
                "words": words("words"),
            }
        with self._guard:
            self._now, self._said = now, words("said")
        return {}, None

    def look(self) -> dict | None:
        return None if (now := self._now) is None else {**now, "run": self._run()}

    def answer(self, method: str, path: str, body: dict | None = None, _asker=None) -> tuple:
        if (method, path) == ("POST", ROUTE):
            if (act := (body or {}).get("act")) not in ACTS:
                return HTTPStatus.BAD_REQUEST, {"error": "that request was not understood"}
            if not self._possible:
                return HTTPStatus.CONFLICT, {"error": NEVER}
            if not self.window():
                return HTTPStatus.CONFLICT, {"error": NO_WINDOW}
            with self._guard:
                if act == "now" and (self._now or {}).get("state") not in ("offer", "failed"):
                    return HTTPStatus.CONFLICT, {"error": NOTHING}

                named = self._run() if act == "now" else ""
                if named and body.get("run") != named:
                    return HTTPStatus.CONFLICT, {"error": OTHER.format(named)}
                self.wish = {"id": self.wish["id"] + 1, "act": act, "run": named}
                self._said = ""
            self._wake()
        elif (method, path) != ("GET", ROUTE):
            return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}
        return HTTPStatus.OK, {
            "possible": self._possible,
            "update": self.look(),
            "said": self._said,
        }
