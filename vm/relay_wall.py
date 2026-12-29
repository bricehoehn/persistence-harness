"""Keeps the AI's computer away from the relays through which the harness speaks with AIs in other
harnesses (harness/peer_link.py), and from the server of its own model. For the web filter
(egress_proxy.py).

A relay at home is behind the filter's walls anyway. One on the internet is a public address like any
other, and without this the AI's computer could open it. Nothing there could be read or sent with that,
because it has no key. But the harness alone carries these messages, and so only the harness is to reach
the place they go through.

The store of the connections (peer.db) is where the relays stand, so nobody has to tell the filter: it
looks there, before each connection. (It takes about a thousandth of a second. Whether the file has
changed cannot be told by its time and size: two changes in one moment look like one.) What it knows of
a relay is refused by its name and by every address that name has, whatever the port.

The same holds for the server of the run's own model when that stands on the internet. Its name is in the
record of the start that the machine may run for (run\\start-authorized.json, harness/power.py). Every
start of the harness writes that anew, so the filter follows a run whose model was changed. A model on
this PC or in the home network is behind the filter's walls anyway, and nobody outside is asked for it.

The filter's command line says nothing of all this. The stops know the filter by its exact command line
(harness/power.py, vm/config.ps1, scripts/emergency_fallback.ps1), and one more argument in it would
keep them from ending it."""

from __future__ import annotations

import contextlib
import importlib.util
import ipaddress
import json
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from urllib.parse import urlsplit

AGAIN = 60.0
KEPT = 3600.0  # an address that the name had this lately is still refused
LOOKS, BETWEEN = 5, 0.05  # when the harness opens or closes the store in that very moment
AT_HOME = (".local", ".lan", ".home", ".internal", ".localdomain", ".home.arpa")
RELAY = "the relay of the harness's own connection to another AI"
MODEL = "the server of this run's own model"
ASKS = (
    "SELECT url FROM relays",
    "SELECT relay FROM connections WHERE state != 'ended'",
)


def store() -> Path | None:
    """The file that harness/peer_store.py keeps, found as the harness itself finds it: through the place
    file (harness/place.py, by its path: the filter runs with nothing of the harness in reach). None: this
    copy has none, so the harness has no connections either."""
    root = Path(__file__).resolve().parents[1]
    said = importlib.util.spec_from_file_location("place_of_the_harness", root / "harness" / "place.py")
    place = importlib.util.module_from_spec(said)
    sys.modules[said.name] = place  # (its dataclass asks for that)
    said.loader.exec_module(place)
    return place.HERE.folder / "storage" / "peer" / "peer.db" if place.HERE.folder else None


def _plain(host: str) -> str:
    return host.rstrip(".").lower()


def model_host(record: Path) -> str:
    """The name or the number of the server that the run's model is on, where that is on the internet, or "".
    OSError or ValueError: it cannot be told now."""
    try:
        said = json.loads(record.read_text("utf-8"))
    except FileNotFoundError:  # (a machine that no run has started yet)
        return ""
    if not isinstance(said, dict) or not isinstance(host := said.get("model_host", ""), str):
        raise ValueError("not the record of a start")
    host = _plain(host)
    if _is_address(host):
        return host if ipaddress.ip_address(host).is_global else ""
    return host if "." in host and not host.endswith(AT_HOME) else ""


class RelayWall:
    """`lookup`(name) gives the addresses a name has now, or raises OSError."""

    def __init__(self, file: Path | None, lookup: Callable[[str], Iterable[str]],
                 clock: Callable[[], float] = time.monotonic, start: Path | None = None):
        self.file, self.lookup, self.clock, self.start = file, lookup, clock, start
        self.hosts: frozenset[str] = frozenset()
        self.model = ""  # the server of the run's own model, one of the hosts
        self.problem = ""  # why it is not known what is to be refused
        self._asked: dict[str, float] = {}
        self._had: dict[str, dict[str, float]] = {}
        self._lock = threading.Lock()

    def _look(self) -> None:
        for left in reversed(range(LOOKS)):
            try:
                urls = self._urls() if self.file else []
                model = model_host(self.start) if self.start else ""
                break
            except (sqlite3.OperationalError, PermissionError):  # (the harness is just writing it)
                if not left:
                    raise
                time.sleep(BETWEEN)
        relays = {_plain(host) for url in urls if (host := urlsplit(url).hostname)}
        self.hosts, self.model = frozenset(relays | {model} - {""}), model
        self.problem = ""

    def _urls(self) -> list[str]:
        """What the store says now. sqlite3.OperationalError: ask again in a moment.

        On Windows the filter runs at low integrity and may write nothing beside the store. While the
        harness has it open, that does not matter. While nobody has it open, SQLite wants to make its
        two side files first, may not, and does not read it at all. But then there is no "-wal" file,
        and the file itself holds everything: it is read as one that nobody changes, and that this was
        so is looked at again afterwards."""
        before = self._state()
        if before is None:  # never connected
            return []
        try:
            return self._read("mode=ro")
        except sqlite3.OperationalError:
            if self._writing():
                raise
        urls = self._read("mode=ro&immutable=1")
        if self._writing() or self._state() != before:
            raise sqlite3.OperationalError("the store changed while it was read")
        return urls

    def _state(self) -> tuple[int, int] | None:
        try:
            found = self.file.stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return found.st_mtime_ns, found.st_size

    def _writing(self) -> bool:
        return os.path.lexists(f"{self.file}-wal")

    def _read(self, how: str) -> list[str]:
        with contextlib.closing(
            sqlite3.connect(f"{self.file.as_uri()}?{how}", uri=True, timeout=2.0)
        ) as db:
            made = db.execute("SELECT 1 FROM sqlite_master WHERE name='relays'").fetchone()
            return [row[0] for ask in ASKS for row in db.execute(ask)] if made else []

    def ready(self, again: bool = False) -> None:
        """Before anything is let out: which hosts are refused now, and where each new one is. `again`:
        also where the known ones are, since a name can move. Call it off the event loop."""
        with self._lock:
            try:
                self._look()
            except (OSError, sqlite3.Error, ValueError) as e:
                self.problem = f"what the harness alone may reach could not be read ({type(e).__name__})"
                return
            now = self.clock()
            for host in self.hosts:
                if not _is_address(host) and (host not in self._asked or
                                              again and now - self._asked[host] >= AGAIN):
                    self._asked[host] = now
                    with contextlib.suppress(Exception):  # (the name stays shut whatever became of it)
                        self._had.setdefault(host, {}).update(dict.fromkeys(self.lookup(host), now))
            for host in list(self._had):
                kept = {a: at for a, at in self._had[host].items()
                        if host in self.hosts and now - at < KEPT}
                self._had[host] = kept

    def is_name(self, host: str) -> bool:
        return _plain(host) in self.hosts

    def is_address(self, address: str) -> bool:
        return address in self.hosts or any(address in had for had in list(self._had.values()))

    def whose(self, host: str) -> str:
        """What a refused name or address is, for the owner's record."""
        model = self.model
        return MODEL if model and (_plain(host) == model or host in self._had.get(model, ())) else RELAY


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
