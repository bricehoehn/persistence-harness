"""Claude Code on this PC, for the page "Add a cloud model": whether it is there, the user's yes
before its first use, and whether the user is signed in inside it.

The harness has no Claude sign-in of its own. OPEN starts the program's own command for that, in a
window of the program: its words, and Anthropic's page in the browser, are between the user and the
program. Nothing of it is read here. What the program says of itself is asked with its own command
STATUS, and of that answer only whether somebody is signed in and by which kind goes on.

What the user said here (that he agreed, and the place of the program if he typed one) is one small
file beside the connections. Only the user at the PC opens the window or names a program to start.
Nothing of it is offered unless app/product.json has "claude_code": true."""

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from http import HTTPStatus
from pathlib import Path

from harness import claude_code_program as program
from harness import claude_code_session, cloud
from harness.claude_code_program import NotFound

ROUTE = "/api/claude-code"
LOOKS = frozenset({f"{ROUTE}/state"})
ROUTES = LOOKS | {f"{ROUTE}/{act}" for act in ("look", "open", "agree")}
DOCS = "https://code.claude.com/docs/en"
GET = f"{DOCS}/setup#install-claude-code"
OPEN = ("auth", "login")
STATUS = ("auth", "status")
STATUS_SECONDS = 30.0
BY_PLAN = ("claude.ai", "oauth_token")
NOTICE = (
    "Runs use the limits of your Claude plan for every reply, also at night and while you are not"
    " at the PC. They are the same limits as for everything else that you do with Claude.",
)
NOT_OFFERED = "This version does not use Claude Code."
ONLY_HERE = "Do this at the PC itself. The window that opens is there."
AGREE_FIRST = "Read what is said about your plan first, and agree to it."
SIGN_IN_FIRST = "Claude Code is not signed in yet. Open it and sign in there."


class Refused(Exception):
    """The words are for the user."""


class ClaudeCodeHere:
    """`extra`: more of the program's environment. `window`: opens it. Both for the checks."""

    def __init__(self, offered: bool, extra: dict | None = None, window: Callable | None = None):
        self.offered, self.extra = offered, extra or {}
        self._window = window or _open
        self._turn = threading.RLock()
        self._opened: subprocess.Popen | None = None

    def answer(self, method: str, path: str, body=None, asker=None) -> tuple[int, dict]:
        """Whoever calls this has made sure that the user asks. `asker`: None at the PC."""
        act, here = path.rpartition("/")[2], asker is None
        if (method == "GET") != (path in LOOKS):
            return HTTPStatus.METHOD_NOT_ALLOWED, {"error": "This is asked in another way."}
        try:
            if not self.offered:
                raise Refused(NOT_OFFERED)
            if method != "GET":
                getattr(self, f"_do_{act}")(body or {}, here)
            return HTTPStatus.OK, self.state(here=here)
        except (Refused, NotFound) as why:
            return HTTPStatus.CONFLICT, {"error": str(why)}
        except (ValueError, TypeError, KeyError, AttributeError):
            return HTTPStatus.BAD_REQUEST, {"error": "That request was not understood."}
        except OSError as error:
            words = f"That did not work just now. ({type(error).__name__})"
            return HTTPStatus.CONFLICT, {"error": words}

    def state(self, *, here: bool) -> dict:
        """While its window is open the program is not asked: it is the user's turn there."""
        said = self._said()
        now = {"here": here, "agreed": bool(said.get("agreed")), "notice": NOTICE}
        now |= {"place": said.get("program", ""), "found": True, "waits": self._waits()}
        now |= {"signed": False, "by_key": False, "get": GET}
        try:
            path = program.find(now["place"])
        except NotFound:
            return now | {"found": False}
        if not now["waits"]:
            how = self._status(path)
            now |= {"signed": how != "none", "by_key": how not in (*BY_PLAN, "none")}
        return now

    def ready(self) -> str:
        """Before its models are listed: the place that the user typed, if any."""
        said = self._said()
        if not said.get("agreed"):
            raise Refused(AGREE_FIRST)
        return said.get("program", "")



    def _do_look(self, given: dict, here: bool) -> None:
        """`program`: another place to look at. Empty: the usual ones again."""
        if "program" not in given:
            return
        place = given["program"].strip().strip('"')
        if place != self._said().get("program", ""):
            if not here:
                raise Refused(ONLY_HERE)
            if place:
                program.find(place)
            self._keep(program=place)

    def _do_agree(self, _given: dict, _here: bool) -> None:
        self._keep(agreed=time.time(), notice=NOTICE)

    def _do_open(self, _given: dict, here: bool) -> None:
        if not here:
            raise Refused(ONLY_HERE)
        argv = [str(program.find(self.ready())), *OPEN]
        with self._turn:
            if self._waits():
                self._opened.kill()
            desk = program.place_of_its_own() / "desk"
            self._opened = self._window(argv, program.environment() | self.extra, desk)

    def _waits(self) -> bool:
        return self._opened is not None and self._opened.poll() is None



    def _status(self, path: Path) -> str:
        """Its own name for how somebody is signed in. "none" also for what is not understood."""
        asked = subprocess.run(
            [str(path), *STATUS],
            env=program.environment() | {program.QUIET: "1"} | self.extra,
            cwd=program.place_of_its_own() / "desk",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=STATUS_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        with suppress(ValueError, TypeError, KeyError):
            told = json.loads(asked.stdout)
            if told["loggedIn"] is True:
                return str(told.get("authMethod") or "unknown")
        return "none"



    @property
    def _file(self) -> Path:
        return cloud.home() / claude_code_session.FOLDER / "said.json"

    def _said(self) -> dict:
        try:
            said = json.loads(self._file.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return said if isinstance(said, dict) else {}

    def _keep(self, **more) -> None:
        with self._turn:
            text = json.dumps(self._said() | more, indent=1)
            self._file.parent.mkdir(parents=True, exist_ok=True)
            new = self._file.with_suffix(".new")
            new.write_text(text, "utf-8")
            os.replace(new, self._file)


def _open(argv: list[str], env: dict, folder: Path) -> subprocess.Popen:
    """In a window of its own, which closes when the program is done."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return subprocess.Popen(argv, env=env, cwd=folder, creationflags=flags)
