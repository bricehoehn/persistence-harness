"""What the page's group "Application" in Settings asks: how this program is set, its folders, its
end, and the way back into setup. From this PC or from an added device."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path

from harness import place

from . import fetch, first_run, night_mode, setup, updates

ROUTE = "/api/app"
QUIT, ADD = f"{ROUTE}/quit", f"{ROUTE}/add"
ROUTES = frozenset({ROUTE, QUIT, ADD})
AWAKE, SIGN_IN, NEWER = "keep_awake", "start_with_windows", "look_for_updates"
NIGHT = "night_mode"
NAMED = ("for_run", "from_page")
OTHER_COPY = "Another copy of this program starts with Windows. That stays as it is."
NOT_UNDERSTOOD = "that request was not understood"
UNKNOWN = "Files the program does not know"


def settings(data: Path) -> dict:
    try:
        found = json.loads((data / "settings.json").read_text("utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


@dataclass
class Own:
    """quit(body) -> (answer, what is to be done once it is sent). add() -> what keeps setup from
    being opened again, or nothing. unknown(): names of files in the storage folder."""

    data: Path
    product: dict
    quit: Callable
    add: Callable[[], list[str]]
    unknown: Callable[[], list[str]]
    lacking: Callable = setup.lacking
    sign_in: Callable = setup._sign_in
    signs_in: Callable = setup._signs_in

    def look(self) -> dict:
        signs_in = self.signs_in(self.product["name"])
        return {
            "version": self.product.get("shown", self.product["version"]),
            "places": [{"name": name, "path": path} for name, path in self._places()],
            AWAKE: settings(self.data).get(AWAKE, True) is not False,
            SIGN_IN: signs_in is True,
            **self._newer(),
            **self._night(),
            "releases": f"{self.product['address']}/releases",
            "notes": [OTHER_COPY] if signs_in == setup.OTHER else [],
            "repair": self.lacking(self.data, place.HERE, fetch.load_parts()),
        }

    def _newer(self) -> dict:
        """Its switch. Nothing where the program has no address to look at."""
        if not place.INSTALLED:
            return {"from_folder": True}
        if not updates.possible(self.product):
            return {}
        return {NEWER: settings(self.data).get(NEWER, True) is not False}

    def _night(self) -> dict:
        """Its switch. A copy that runs from its folder has night-on.cmd and night-off.cmd for it."""
        if not place.INSTALLED:
            return {}
        return {NIGHT: settings(self.data).get(NIGHT) is True, "night_hours": night_mode.hours(self.data)}

    def _places(self) -> list[tuple[str, str]]:
        found = [("Program", str(setup.PROGRAM)), ("Data", str(self.data))]
        if big := setup.big_folder(place.HERE):
            found.append(("Big files", str(big)))
        if unknown := self.unknown():
            found.append((UNKNOWN, ", ".join(unknown)))
        return found

    def answer(self, method: str, path: str, body: dict | None = None, _asker=None) -> tuple:
        """Status and answer, for a quit also what follows it."""
        if (method, path) == ("GET", ROUTE):
            return HTTPStatus.OK, self.look()
        if method != "POST":
            return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}

        body = {name: value for name, value in (body or {}).items() if name not in NAMED}
        if path == ROUTE:
            return self._change(body)
        if body:
            return HTTPStatus.BAD_REQUEST, {"error": NOT_UNDERSTOOD}
        return self._end() if path == QUIT else self._open()

    def _end(self) -> tuple:
        said, then = self.quit({})
        return HTTPStatus.OK, said, then

    def _open(self) -> tuple:
        if still := self.add():
            words = f"This can be opened when nothing works any more. Still there: {still[0]}."
            return HTTPStatus.CONFLICT, {"error": f"{words} Stop the run with its machine first."}
        return HTTPStatus.OK, {"open": True}

    def _change(self, body: dict) -> tuple:
        ((name, wanted),) = body.items() if len(body) == 1 else (("", None),)
        allowed = {AWAKE, SIGN_IN, *self._newer(), *([NIGHT] if self._night() else [])}
        if name not in allowed or type(wanted) is not bool:
            return HTTPStatus.BAD_REQUEST, {"error": NOT_UNDERSTOOD}
        try:
            if name == SIGN_IN:
                self.sign_in(self.product["name"], wanted)
            else:
                text = json.dumps(settings(self.data) | {name: wanted}, indent=1)
                first_run.write(self.data / "settings.json", text)
        except OSError as error:
            return HTTPStatus.CONFLICT, {"error": f"This could not be saved: {error.strerror}."}
        return HTTPStatus.OK, self.look()
