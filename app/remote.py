"""Remote access through Tailscale Serve: its state, switching it on and off, and one test.

Tailscale is another maker's program with its own terms. It is never downloaded, installed, signed
in or updated from here; this file asks it two things only, `status` and `serve`:

    status --json --peers=false                        is it there, on, and what is this PC called
    status --json                                      who is signed in on this PC (signed_in)
    serve status --json                                what it serves already
    serve --bg --https=<port> http://127.0.0.1:47630   our entry
    serve --https=<port> --set-path=/ off              our entry away again, and nothing beside it

What others serve is never changed: a port that is named anywhere in what Tailscale serves counts
as taken. What we put in is written down before it is put in, in <data>\\host\\remote.json. Only an
entry that stands there *and* still leads to our own port is ours, and only that is taken out.

Tailscale's makers say that the form of these answers can change. So each is read by its shape; what
cannot be read is "not known", and then nothing is switched. No output, name or address of it goes
into a log or a fault's words.

The listener on port 47630 belongs to the front. It comes in as `entry`, with open(host, port) ->
bool and close(). Without it remote access cannot be switched on."""

import contextlib
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple

from . import system

ENTRY_PORT = 47630
PORTS = (443, 8443)
SIGNER = "Tailscale Inc."

LOWEST = (1, 98, 9)
READ_SECONDS = 20.0
CHANGE_SECONDS = 60.0
CONSENT_SECONDS = 600.0
REACH_SECONDS = 60.0
QUIT_SECONDS = 15.0
START_SECONDS, AGAIN_SECONDS = 180.0, 5.0
TEND_SECONDS = 60.0

_PASSES = ("entry_taken", "public", "tailscale", "serve_not_known")
MOST_OUTPUT = 4 * 1024 * 1024
BODY_LIMIT = 1024
MARK_HEADER = "X-App-Reached"

ROUTE = "/api/remote"
ROUTES = frozenset({ROUTE, *(f"{ROUTE}/{act}" for act in ("on", "off", "cancel", "test"))})

_HOST = re.compile(r"(?=.{4,253}\Z)[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+")
_LINK = re.compile(r"https://login\.tailscale\.com/[A-Za-z0-9/_.~?=&%+-]{1,300}")
_NAMED_PORT = re.compile(r"(?:.*:)?([0-9]{1,5})")
_REFUSED = re.compile(r"access (?:is )?denied|permission denied|operation not permitted", re.I)
_BACKEND = {
    "Running": "ready",
    "NeedsLogin": "signed_out",
    "NeedsMachineAuth": "needs_approval",
    "Stopped": "off",
    "Starting": "starting",
    "NoState": "starting",
}


class RemoteError(Exception):
    """Why it did not work, as a word the page has a sentence for."""

    def __init__(self, kind: str, **more):
        super().__init__(kind)
        self.problem = {"kind": kind, **more}


class Here(NamedTuple):
    """What Tailscale says of this PC."""

    state: str
    host: str = ""


class SignedIn(NamedTuple):
    """Whose PC this is for Tailscale, its name and its own addresses there."""

    login: str
    host: str
    addresses: frozenset[str]
    names: dict[str, str] = {}


class Said(NamedTuple):
    """How a command ended. code is None when it was ended from here."""

    code: int | None
    out: str
    link: str
    refused: bool


def installed() -> Path | None:
    """Tailscale's program at its one place. The folder comes from the machine's registry: what a
    program of the user can change does not decide what is run."""
    folder = system.read_value(r"SOFTWARE\Microsoft\Windows\CurrentVersion", "ProgramFilesDir")
    program = Path(folder or r"C:\Program Files") / "Tailscale" / "tailscale.exe"
    return program if program.is_file() else None


def genuine(program: Path) -> bool:
    signed = system.signature(program)
    return signed.ok and signed.signer == SIGNER





def taken_ports(config) -> set[int]:
    """Every port that is named anywhere, in whatever part, known to us or not."""
    found = set()
    left = [config]
    while left:
        one = left.pop()
        if isinstance(one, dict):
            for key, value in one.items():
                if named := _NAMED_PORT.fullmatch(key):
                    found.add(int(named[1]))
                left.append(value)
        elif isinstance(one, list):
            left += one
    return found


def leads_to(config, host: str, port: int) -> str | None:
    """Where the root of this address leads, or None."""
    at = config
    for key in ("Web", f"{host}:{port}", "Handlers", "/", "Proxy"):
        at = at.get(key) if isinstance(at, dict) else None
    return at if isinstance(at, str) else None


def beside(config, host: str, port: int) -> str:
    """What else is served at this address than its root, or "". A page from there would have the
    same rights in the browser as ours."""
    parts, sessions = [config], config.get("Foreground")
    if isinstance(sessions, dict):
        parts += sessions.values()
    for part in parts:
        at = part
        for key in ("Web", f"{host}:{port}", "Handlers"):
            at = at.get(key) if isinstance(at, dict) else None
        others = sorted(path for path in at if path != "/") if isinstance(at, dict) else []
        if others:
            return others[0][:80]
    return ""


def public(config, host: str, port: int) -> bool:
    """Whether Funnel opens this address to everyone. Anything but a plain no counts as yes."""
    opened = config.get("AllowFunnel")
    if not opened:
        return False
    return not isinstance(opened, dict) or bool(opened.get(f"{host}:{port}"))





class _Tool:
    """Runs Tailscale's program: without a window, within a time, and never with other verbs."""

    def __init__(self, find: Callable = installed, check: Callable = genuine, start=()):
        self._find, self._check, self._start = find, check, start
        self._good = None
        self.stop = threading.Event()

    def program(self) -> Path | None:
        """The checked program, or None when there is none."""
        if (program := self._find()) is None:
            return None
        try:
            facts = program.stat()
        except OSError:
            return None
        known = (program, facts.st_size, facts.st_mtime_ns)
        if known != self._good:
            if not self._check(program):
                raise RemoteError("not_genuine")
            self._good = known
        return program

    def call(self, *args: str, seconds: float = READ_SECONDS, on_link=None) -> Said:
        """on_link(link): the user has to agree on Tailscale's own page first, and the command waits
        for that."""
        if args[0] not in ("status", "serve"):
            raise ValueError("only status and serve")
        if (program := self.program()) is None:
            raise RemoteError("not_installed")
        try:
            process = subprocess.Popen(
                [*(self._start or (str(program),)), *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=system.SYSTEM32,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            raise RemoteError("no_answer") from None
        heard = ([], [])
        readers = [
            threading.Thread(target=_read, args=(pipe, into), daemon=True)
            for pipe, into in zip((process.stdout, process.stderr), heard, strict=True)
        ]
        for reader in readers:
            reader.start()
        link, until, ended = "", time.monotonic() + seconds, False
        while process.poll() is None:
            if on_link and not link and (link := _link(heard)):
                until = time.monotonic() + CONSENT_SECONDS
                on_link(link)
            if time.monotonic() > until or self.stop.is_set():
                process.kill()
                process.wait()
                ended = True
                break
            time.sleep(0.05)
        for reader in readers:
            reader.join(5)
        out, errors = (b"".join(list(part)).decode("utf-8", "replace") for part in heard)
        refused = bool(_REFUSED.search(errors) or _REFUSED.search(out[-4096:]))
        return Said(None if ended else process.returncode, out, link or _link(heard), refused)

    def shown(self, *args: str) -> str:
        """The same command as the user would type it, for a window with administrator rights."""
        return " ".join([f'& "{self.program()}"', *args])


def _read(pipe, into: list) -> None:
    size = 0
    with pipe:
        while piece := pipe.read1(65536):
            size += len(piece)
            if size <= MOST_OUTPUT:
                into.append(piece)


def _link(heard) -> str:
    """Tailscale's own page to agree on. No other address is ever shown."""
    for part in heard:
        text = b"".join(list(part)).decode("utf-8", "replace")

        for line in text.split("\n")[:-1]:
            if found := _LINK.fullmatch(line.strip()):
                return found[0]
    return ""


def signed_in(tool: _Tool) -> SignedIn | None:
    """For the entry (entry.py). None: signed out, off, a PC that belongs to nobody, not known.
    (The names of the users are only in the long answer, the one with the other devices.)"""
    try:
        answer = json.loads(tool.call("status", "--json").out)
        me = answer["Self"]
        login = answer["User"][str(me["UserID"])]["LoginName"].lower()
        host = me["DNSName"].rstrip(".").lower()
        own = frozenset(address.lower() for address in me["TailscaleIPs"] or [])
        on = answer["BackendState"] == "Running" and not me.get("Tags")
        names = _names(answer.get("Peer"), me["UserID"])
    except (RemoteError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    known = on and login and _HOST.fullmatch(host) and own
    return SignedIn(login, host, own, names) if known else None


def _names(peers, user) -> dict[str, str]:
    """The name Tailscale gives each device of this user, unlike the one a device gives itself
    ("HostName"). One that cannot be read is left out: its question is then marked."""
    found = {}
    for peer in peers.values() if isinstance(peers, dict) else ():
        with contextlib.suppress(KeyError, TypeError, AttributeError):
            name = peer["DNSName"].partition(".")[0]
            if peer["UserID"] == user and re.fullmatch("[a-z0-9-]{1,63}", name.lower()):
                found |= {address.lower(): name for address in peer["TailscaleIPs"]}
    return found





class Remote:
    def __init__(self, data: Path, entry=None, *, tool: _Tool | None = None, port=ENTRY_PORT):
        self._file = data / "host" / "remote.json"
        self._entry, self._tool = entry, tool or _Tool()
        self._target = f"http://127.0.0.1:{port}"
        self.mark = secrets.token_urlsafe(16)
        self._guard = threading.Lock()
        self._turn = threading.Lock()
        self._stop = self._tool.stop
        self._doing = ""
        self._link = ""
        self._problem: dict | None = None
        self._reached: bool | None = None
        self._open = False
        self._ending = False



    def _kept(self) -> dict:
        """wanted: the user switched it on. placed: our entry may be in Tailscale."""
        nothing = {"wanted": False, "placed": False, "host": "", "port": 0}
        try:
            said = json.loads(self._file.read_text("utf-8"))
            kept = {key: said[key] for key in nothing}
        except FileNotFoundError:
            return nothing
        except (OSError, ValueError, KeyError, TypeError):
            raise RemoteError("record") from None
        good = all(type(kept[key]) is type(value) for key, value in nothing.items())
        if not good or (kept["placed"] and not (_HOST.fullmatch(kept["host"]) and kept["port"])):
            raise RemoteError("record")
        return kept

    def _keep(self, **changes) -> dict:
        kept = {**self._kept(), **changes}
        new = self._file.with_suffix(".new")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            with new.open("w", encoding="utf-8") as file:
                file.write(json.dumps(kept))
                file.flush()
                os.fsync(file.fileno())
            new.replace(self._file)
        except OSError:
            raise RemoteError("record") from None
        return kept



    def _here(self) -> Here:
        try:
            if self._tool.program() is None:
                return Here("not_installed")
        except RemoteError as error:
            return Here(error.problem["kind"])
        said = self._tool.call("status", "--json", "--peers=false")
        try:
            answer = json.loads(said.out)
            state = _BACKEND.get(answer["BackendState"], "not_known")
            version = re.match(r"(\d+)\.(\d+)\.(\d+)", answer["Version"])
            if version is None or tuple(map(int, version.groups())) < LOWEST:
                return Here("too_old" if version else "not_known")
            if state != "ready":
                return Here(state)
            host = answer["Self"]["DNSName"].rstrip(".").lower()
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return Here("not_known")
        return Here("ready", host) if _HOST.fullmatch(host) else Here("no_name")

    def _serves(self) -> dict:
        """All that Tailscale serves. An error when that is not known for certain."""
        said = self._tool.call("serve", "status", "--json")
        try:
            config = json.loads(said.out)
        except (ValueError, RecursionError):
            config = False
        if said.code != 0 or not isinstance(config, (dict, type(None))):
            raise RemoteError("serve_not_known")
        return config or {}

    def _ours(self, config: dict, kept: dict) -> bool:
        return kept["placed"] and leads_to(config, kept["host"], kept["port"]) == self._target



    def _choose(self, config: dict, kept: dict, move: bool = True) -> int:
        """The port as others see it. It stays the one of before; only the user moves it."""
        if self._ours(config, kept):
            return kept["port"]
        taken = taken_ports(config)
        last = [kept["port"]] if kept["port"] in PORTS else []
        for port in [*last, *PORTS] if move else last:
            if port not in taken:
                return port
        raise RemoteError("ports_taken")

    def _add(self) -> list[str]:
        return ["serve", "--bg", f"--https={self._kept()['port']}", self._target]

    def _put_in(self, agreed: str | None) -> None:
        """agreed: the address the user was shown, or None at a start: then as it was before."""
        if self._entry is None:
            raise RemoteError("not_available")
        here = self._here()
        if here.state != "ready":
            self._not_ready(here.state)
        config, kept = self._serves(), self._kept()
        if agreed is None and here.host != kept["host"]:
            raise RemoteError("renamed")
        if kept["placed"] and here.host != kept["host"] and self._ours(config, kept):
            raise RemoteError("renamed")
        port = self._choose(config, kept, move=agreed is not None)
        if agreed is not None and agreed != address(here.host, port):
            raise RemoteError("changed")
        self._alone(config, kept)
        if public(config, here.host, port):
            self._withhold()
            raise RemoteError("public")
        self._open_entry(here.host, port)
        if self._ours(config, kept):
            self._keep(wanted=True)
            return
        self._keep(wanted=True, placed=True, host=here.host, port=port)
        said = self._tool.call(*self._add(), seconds=CHANGE_SECONDS, on_link=self._agree)
        self._link, cancelled = "", self._stop.is_set()
        self._stop.clear()
        config = self._serves()
        if self._ours(config, self._kept()):
            return
        if said.refused:
            raise RemoteError("refused", command=self._tool.shown(*self._add()))
        self._close_entry()
        self._keep(wanted=agreed is None, placed=False)
        if cancelled:
            raise RemoteError("cancelled")
        if said.link:
            raise RemoteError("consent", link=said.link)
        raise RemoteError("failed")

    def _alone(self, config: dict, kept: dict) -> None:
        """Somebody put something beside our entry, at the same address: then it is switched off."""
        if self._ours(config, kept) and (path := beside(config, kept["host"], kept["port"])):
            self._close_entry()
            self._keep(wanted=False)
            self._take_out()
            raise RemoteError("beside", path=path)

    def _agree(self, link: str) -> None:
        self._link = link

    def _not_ready(self, state: str):
        if state == "too_old":
            self._withhold()
        raise RemoteError("tailscale", state=state)

    def _withhold(self) -> None:
        """Nobody gets in for now. Our entry goes first: without our listener another program could
        take its port. So while it cannot be taken out, the port stays held, and the listener goes
        on refusing whoever may not come in."""
        self._take_out()
        self._close_entry()

    def _hold(self) -> None:
        """Our port, as long as our entry leads to it. An error once it cannot be had."""
        kept = self._kept()
        if kept["placed"] and self._entry is not None and not self._open:
            self._open_entry(kept["host"], kept["port"])

    def _open_entry(self, host: str, port: int) -> None:
        self._open = self._entry.open(host, port)
        if not self._open:

            self._take_out()
            raise RemoteError("entry_taken")

    def _close_entry(self) -> None:
        if self._open:
            self._open = False
            self._entry.close()



    def _take_out(self, seconds: float = CHANGE_SECONDS) -> None:
        """Our entry, and nothing else. It stays written down until it is seen to be gone."""
        kept = self._kept()
        if not kept["placed"]:
            return
        config = self._serves()
        if not self._ours(config, kept):
            self._keep(placed=False)
            return
        here = self._here()
        if here.state == "ready" and here.host != kept["host"]:

            self._keep(placed=False)
            raise RemoteError("renamed_off")
        away = self._away(kept)
        said = self._tool.call(*away, seconds=seconds)
        if self._ours(self._serves(), kept):
            if said.refused:
                raise RemoteError("refused_off", command=self._tool.shown(*away))
            raise RemoteError("still_there")
        self._keep(placed=False)

    @staticmethod
    def _away(kept: dict) -> tuple[str, ...]:
        return "serve", f"--https={kept['port']}", "--set-path=/", "off"



    def _do(self, doing: str, act: Callable) -> bool:
        """In its own thread; False when something else is under way."""
        with self._guard:
            if self._doing or self._ending:
                return False
            self._doing, self._problem = doing, None
            self._stop.clear()
        threading.Thread(target=self._work, args=(act,), daemon=True).start()
        return True

    def _work(self, act: Callable) -> None:
        problem = None
        try:
            with self._turn:
                act()
        except RemoteError as error:
            problem = error.problem
        except Exception as error:
            problem = {"kind": "failed"}
            _say(f"remote: {type(error).__name__}")
        if problem and self._open and not self._wanted():
            self._close_entry()
        with self._guard:
            self._doing, self._link, self._problem = "", "", problem
            if not self._ending:
                self._stop.clear()

    def _wanted(self) -> bool:
        with contextlib.suppress(RemoteError):
            return self._kept()["wanted"]
        return False

    def switch_on(self, agreed: str) -> bool:
        return self._do("on", lambda: self._put_in(agreed))

    def switch_off(self) -> bool:
        def act():
            self._close_entry()
            self._keep(wanted=False)
            self._reached = None
            self._take_out()

        return self._do("off", act)

    def cancel(self) -> bool:
        """Ends the waiting for the user's agreement, or for Tailscale at a start."""
        with self._guard:
            if self._doing == "on":
                self._stop.set()
        return True

    def restore(self) -> bool:
        """At a start: as the user left it, at the same address. Never waits."""
        try:
            wanted = self._kept()["wanted"]
        except RemoteError as error:
            self._problem = error.problem
            return False
        return wanted and self._do("on", self._put_back)

    def _put_back(self) -> None:
        until = time.monotonic() + START_SECONDS
        while True:
            try:
                self._hold()
                return self._put_in(None)
            except RemoteError as error:
                passes = error.problem.get("state") in ("starting", "not_known")
                if not passes and error.problem["kind"] != "serve_not_known":
                    raise
                if time.monotonic() > until or self._stop.wait(AGAIN_SECONDS):
                    raise

    def tend(self) -> None:
        """Asked for by the host every TEND_SECONDS: what was in the way at a start is tried again,
        and what others changed at our address is noticed. Never while something is under way."""
        with self._guard:
            problem, busy = self._problem, self._doing or self._ending
        if busy or (problem and problem["kind"] not in _PASSES):
            return
        if self._entry is None or not self._turn.acquire(blocking=False):
            return
        try:
            after = self._tended(problem)
        finally:
            self._turn.release()
        with self._guard:
            if not self._doing:
                self._problem = after

    def _tended(self, problem: dict | None) -> dict | None:
        try:
            kept = self._kept()
            if self._ending or not kept["wanted"]:
                return problem
            if not kept["placed"] and problem is None:
                return None
            if kept["placed"] and not self._ours(self._serves(), kept):
                return problem
            self._hold()
            self._put_in(None)
        except RemoteError as error:

            new = ("entry_taken", "public", "tailscale", "beside", "refused_off", "still_there")
            return error.problem if error.problem["kind"] in new else problem
        return None

    def stays(self) -> str:
        """After withdraw() failed: the line that takes our entry out, or "" when none is left."""
        with contextlib.suppress(RemoteError, OSError):
            kept = self._kept()
            if kept["placed"] and self._tool.program() is not None:
                return self._tool.shown(*self._away(kept))
        return ""

    def withdraw(self, forget: bool = False, seconds: float = QUIT_SECONDS) -> bool:
        """At the end of the program: our entry is taken out, and comes back at the next start.
        forget: for good. True when it is seen to be gone. Waits this long at most."""
        with self._guard:
            self._ending = True
            self._stop.set()
        done = []

        def act():
            with contextlib.suppress(Exception), self._turn:
                self._stop.clear()
                self._close_entry()
                if forget:
                    self._keep(wanted=False)
                self._take_out(seconds)
                done.append(True)

        worker = threading.Thread(target=act, daemon=True)
        worker.start()
        worker.join(seconds)
        if not done:
            self._stop.set()
            worker.join(1)
        return bool(done)



    def test(self) -> bool:
        """Asks the address from this PC. The entry refuses this PC on purpose, with our mark: that
        very refusal shows that the whole way works."""

        def act():
            kept = self._kept()
            if not (kept["wanted"] and self._open and self._ours(self._serves(), kept)):
                raise RemoteError("not_on")
            self._reached = None
            self._reached = self._reach(kept["host"], kept["port"])

        return self._do("test", act)

    def _reach(self, host: str, port: int) -> bool:
        line = self._line(host, port)
        try:
            line.request("GET", "/", headers={"Connection": "close"})
            with line.getresponse() as answer:
                marked = answer.getheader(MARK_HEADER) or ""
                return answer.status == HTTPStatus.FORBIDDEN and secrets.compare_digest(
                    marked.encode("latin-1", "replace"), self.mark.encode()
                )
        except (OSError, http.client.HTTPException):
            return False
        finally:
            line.close()

    @staticmethod
    def _line(host: str, port: int):
        return http.client.HTTPSConnection(host, port, timeout=REACH_SECONDS)



    def look(self) -> dict:
        """How it stands. While something is under way that is said, and Tailscale is not asked."""
        with self._guard:
            doing, problem = self._doing, self._problem
        said = {
            "state": "busy",
            "doing": doing,
            "link": self._link,
            "problem": problem,
            "address": "",
            "name": "",
            "wanted": False,
            "reached": self._reached,
            "available": self._entry is not None,
        }
        if doing or not self._turn.acquire(timeout=READ_SECONDS):
            return said
        try:
            return {**said, **self._now(problem)}
        except RemoteError as error:
            return {**said, "state": "not_known", "problem": problem or error.problem}
        finally:
            self._turn.release()

    def _now(self, problem: dict | None) -> dict:
        kept, here = self._kept(), self._here()
        now = {"state": here.state, "wanted": kept["wanted"], "problem": problem}
        if here.state != "ready":
            return now
        now["name"] = here.host.split(".")[0]
        config = self._serves()
        if self._ours(config, kept) and kept["wanted"]:
            now |= {"state": "on", "address": address(kept["host"], kept["port"])}
            if public(config, kept["host"], kept["port"]):
                now["problem"] = self._problem = {"kind": "public"}
                self._withhold()
            elif kept["host"] != here.host:
                now["problem"] = {"kind": "renamed"}
            elif not self._open:
                now["problem"] = problem or {"kind": "entry_taken"}
            elif problem and problem["kind"] == "refused":
                now["problem"] = None
            return now
        if problem is None and self._ours(config, kept):
            now["problem"] = {"kind": "still_there"}
        elif problem is None and kept["wanted"]:
            now["problem"] = {"kind": "missing"}
        try:
            now["address"] = address(here.host, self._choose(config, kept))
        except RemoteError as error:
            now["problem"] = problem or error.problem
        return now

    def answer(
        self, method: str, path: str, body: dict | None = None, _asker=None
    ) -> tuple[int, dict]:
        """The page's requests, from this PC or from an added device."""
        act = path.removeprefix(f"{ROUTE}/")
        if (method, path) == ("GET", ROUTE):
            return HTTPStatus.OK, self.look()
        if method != "POST" or path not in ROUTES or path == ROUTE:
            return HTTPStatus.NOT_FOUND, {"error": "there is nothing here"}
        if act == "on":
            agreed = body.get("address") if isinstance(body, dict) else None
            if type(agreed) is not str or not agreed.startswith("https://"):
                return HTTPStatus.BAD_REQUEST, {
                    "error": "the address that was agreed to is missing"
                }
            taken = self.switch_on(agreed)
        else:
            taken = {"off": self.switch_off, "cancel": self.cancel, "test": self.test}[act]()
        if not taken:
            return HTTPStatus.CONFLICT, {"error": "Something else is under way. Try again."}
        return HTTPStatus.OK, self.look()


def address(host: str, port: int) -> str:
    return f"https://{host}" + ("" if port == PORTS[0] else f":{port}")


def _say(words: str) -> None:
    if sys.stderr is not None:
        sys.stderr.write(f"{words}\n")
        sys.stderr.flush()
