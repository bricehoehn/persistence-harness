"""Dictation: the owner speaks, and his words stand in the text box to be read and corrected.

The page records and sends the sound in small pieces while he speaks. The words come from a speech
program on this PC (dictation_worker.py), on the processor, below everything else in priority. It
is opened when he begins to speak and closed some minutes after the last time.

The sound is only in memory and is let go piece by piece as soon as it has been heard; the text is
let go when the page has it. Neither is written to a disk, a log or a run. Nothing here sends a
message, and nothing tells the model that something was dictated: what the owner sends is text like
any other. One dictation at a time, for all devices together."""

import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
from array import array
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from http import HTTPStatus
from pathlib import Path

from app import dictation_worker, fetch, first_run, hardware, setup, system
from app.dictation_files import CHOICES, Files, Refused, strong
from harness import place
from harness.server import _KillOnClose

ROUTE = "/api/dictation"
SOUND = f"{ROUTE}/sound"
ACTS = ("settings", "look", "add", "pause", "go-on", "cancel", "remove", "start", "text", "drop")
ROUTES = {ROUTE, SOUND} | {f"{ROUTE}/{act}" for act in ACTS}
NAMED = ("for_run", "from_page")
MOST_BYTES = 512 << 10

SECOND = dictation_worker.RATE * 2
MOST_SECONDS = 600
SHORT_SECONDS = 0.4
WHOLE_SECONDS = 35
PIECE_SECONDS, CUT_SECONDS = 30, 10
QUIET = 200
AWAY_SECONDS = 30.0
KEEP_SECONDS = 120.0
IDLE_SECONDS = 300.0
OPEN_SECONDS, HEAR_SECONDS = 120.0, 240.0
SPARE_GB = 1.5

RECORDING, WORKING, DONE, STOPPED = "recording", "working", "done", "failed"
BLOCKED = 4551
NOT_UNDERSTOOD = "That request was not understood."
OVER = "This dictation has ended. Press the microphone to speak again."
SHORT = "That was too short. Press the microphone, speak, and press it again."
NOTHING_HEARD = "Nothing was heard. Is the right microphone chosen, and is it switched on?"
NO_WORDS = "No words were understood. Say a little more, and closer to the microphone."
PART = "A part could not be understood. Read the text before you send it."
BROKEN = "The speech program stopped. Try again."
SLOW = "This took too long, so it was ended. Try again, or choose the faster speech model."
UNSIGNED = (
    "Windows does not let the speech program start, because its maker has not signed it "
    "(Smart App Control). Dictation cannot be used on this PC."
)
NOT_HERE = "The speech program does not work on this PC."


def _loudest(sound: bytes) -> int:
    numbers = array("h", sound)
    return max(max(numbers, default=0), -min(numbers, default=0))


class Trouble(Exception):
    """The words are for the user."""


@cache
def _tied() -> _KillOnClose:
    """What is added to it ends with this program, in whatever way this one ends."""
    return _KillOnClose()


class Engine:
    """The speech program, open with one model, or without one to see whether it works here."""

    def __init__(self, command: list[str]):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("TRANSCRIBE_")}
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=clean,
            creationflags=flags,
        )
        _tied().add(self._process)
        self._answers = queue.SimpleQueue()
        threading.Thread(target=self._read, name="dictation answers", daemon=True).start()

    def _read(self) -> None:
        answer = True
        while answer:
            answer = None
            with suppress(OSError, ValueError):
                answer = dictation_worker.receive(self._process.stdout)
            self._answers.put(answer)

    def ready(self) -> None:
        self._answer(OPEN_SECONDS, NOT_HERE)

    def hear(self, sound: bytes, language: str, every_word: bool) -> tuple[str, bool]:
        """The text, and whether that is all of it."""
        order = {"language": language, "every_word": every_word}
        try:
            dictation_worker.send(self._process.stdin, order, sound)
        except OSError:
            raise Trouble(BROKEN) from None
        said = self._answer(HEAR_SECONDS, BROKEN)
        return " ".join(str(said["text"]).split()), said["whole"] is True

    def _answer(self, seconds: float, else_: str) -> dict:
        try:
            answer = self._answers.get(timeout=seconds)
        except queue.Empty:
            raise Trouble(SLOW) from None
        said = {} if answer is None else answer[0]
        if said.get("windows") == BLOCKED or f"WinError {BLOCKED}" in said.get("error", ""):
            raise Trouble(UNSIGNED)
        if said.get("memory"):
            raise Trouble("There is not enough free memory for dictation just now.")
        if "error" in said or not said:
            raise Trouble(f"{else_} ({said['error']})" if said else else_)
        return said

    def close(self) -> None:
        with suppress(OSError):
            self._process.kill()
        self._process.wait()
        for end in (self._process.stdin, self._process.stdout):
            with suppress(OSError):
                end.close()


@dataclass
class Outside:
    """What this reaches beside its own files. The checks put stand-ins here."""

    worker: list = field(
        default_factory=lambda: [
            str(Path(sys.executable).with_name("python.exe")),
            str(Path(dictation_worker.__file__)),
        ]
    )
    memory: Callable = hardware.memory
    place: Callable = lambda: place.HERE
    parts: dict | None = None
    hooks: Callable = fetch.Hooks
    clock: Callable = time.monotonic


@dataclass
class _Talk:
    """One dictation, from the press on the microphone until the page has its text."""

    device: str
    model: str
    language: str
    every_word: bool
    at: float
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    sound: bytearray = field(default_factory=bytearray)
    pieces: int = 0
    bytes: int = 0
    loudest: int = 0
    said: list = field(default_factory=list)
    whole: bool = True
    state: str = RECORDING
    why: str = ""

    def text(self) -> str:
        return ("" if self.language in ("zh", "ja") else " ").join(filter(None, self.said))

    def takes(self, sound: bytes) -> None:
        self.loudest = max(self.loudest, _loudest(sound))
        self.sound += sound
        self.bytes += len(sound)

    def cut(self) -> int:
        """How much of the sound can be heard now. A long one is parted where it is quietest."""
        if len(self.sound) <= WHOLE_SECONDS * SECOND:
            return len(self.sound) if self.state == WORKING else 0
        whole = PIECE_SECONDS * SECOND
        step = SECOND // 10
        spans = range(whole - CUT_SECONDS * SECOND, whole, step)
        loud = [sum(map(abs, array("h", bytes(self.sound[at : at + step])))) for at in spans]
        return spans[loud.index(min(loud))] + step // 2 // 2 * 2

    def ends(self, state: str, why: str = "") -> None:
        self.state, self.why = state, why
        self.sound.clear()


class Dictation:
    """`answer`: the page's requests, from this PC and from every added device alike."""

    def __init__(self, data: Path, outside: Outside | None = None):
        self.data, self.out = data, outside or Outside()
        self._file = data / "host" / "dictation.json"
        self.files = Files(self._big, self._opens, self.out.parts, self.out.hooks)
        self._turn = threading.Condition(threading.RLock())
        self._talk: _Talk | None = None
        self._engine: Engine | None = None
        self._open_with = ""
        self._used = 0.0
        self._thread: threading.Thread | None = None

    def _big(self) -> Path:
        return setup.big_folder(self.out.place()) or self.data

    def _opens(self, program: Path) -> None:
        engine = Engine([*self.out.worker, str(program)])
        try:
            engine.ready()
        finally:
            engine.close()



    def _kept(self) -> dict:
        kept = {}
        with suppress(OSError, ValueError):
            kept = json.loads(self._file.read_text("utf-8"))
        kept = kept if isinstance(kept, dict) else {}
        there = [name for name in CHOICES if self.files.there(name)]
        model = kept.get("model")
        model = model if model in there else next(iter(there), "")
        languages = CHOICES[model].languages if model else ()
        language = kept.get("language")
        return {
            "model": model,
            "language": language if language in languages else "",
            "every_word": kept.get("every_word") is not False,
        }

    def shown(self) -> dict:
        rows = self.files.rows(strong(self.out.memory()["usable_gb"]))
        return self._kept() | {"models": rows, "adding": self.files.adding()}

    def _do_settings(self, given: dict, _device: str) -> dict:
        kept = self._kept()
        if not given or given.keys() - kept.keys():
            raise ValueError
        wanted = kept | given
        if type(wanted["every_word"]) is not bool:
            raise ValueError
        if wanted["model"] not in CHOICES or not self.files.there(wanted["model"]):
            raise Refused("Add a speech model first.")
        if given.get("language", wanted["language"]) not in CHOICES[wanted["model"]].languages:
            if "language" in given:
                raise Refused("The chosen speech model does not know this language.")
            wanted["language"] = ""
        system.private_folder(self._file.parent)
        first_run.write(self._file, json.dumps(wanted, indent=1))
        return self.shown()



    def answer(self, method: str, path: str, body: dict | None = None, asker=None) -> tuple:
        """Whoever calls this has made sure that it is the owner, at the PC or on his device."""
        try:
            if method == "GET":
                if path != ROUTE:
                    return HTTPStatus.METHOD_NOT_ALLOWED, {"error": "This has to be sent."}
                return HTTPStatus.OK, self.shown()
            act = path.removeprefix(ROUTE).strip("/").replace("-", "_")
            if not act:
                return HTTPStatus.METHOD_NOT_ALLOWED, {"error": "There is nothing to send here."}
            given = {name: value for name, value in (body or {}).items() if name not in NAMED}
            device = "" if asker is None else asker.device.id
            return HTTPStatus.OK, getattr(self, f"_do_{act}")(given, device)
        except Refused as why:
            return HTTPStatus.CONFLICT, {"error": str(why), **why.more}
        except (ValueError, TypeError, KeyError):
            return HTTPStatus.BAD_REQUEST, {"error": NOT_UNDERSTOOD}
        except (OSError, system.PrivateError, fetch.FetchError) as error:
            return HTTPStatus.CONFLICT, {"error": f"That did not work just now. ({error})"}

    def _do_look(self, given: dict, _device: str) -> dict:
        return {"review": self.files.look(given["id"])}

    def _do_add(self, given: dict, _device: str) -> dict:
        self.files.add(given["id"], given["key"])
        return self.shown()

    def _do_pause(self, _given: dict, _device: str) -> dict:
        self.files.pause()
        return self.shown()

    def _do_go_on(self, _given: dict, _device: str) -> dict:
        self.files.go_on()
        return self.shown()

    def _do_cancel(self, _given: dict, _device: str) -> dict:
        self.files.cancel()
        return self.shown()

    def _do_remove(self, given: dict, _device: str) -> dict:
        with self._turn:
            if self._talk is not None and self._talk.state in (RECORDING, WORKING):
                raise Refused("Dictation is in use. Try again when it is done.")
            self._close()
            self.files.remove(given["id"])
        return self.shown()



    def _do_start(self, given: dict, device: str) -> dict:
        with self._turn:
            kept = self._kept()
            if not kept["model"]:
                raise Refused("Add a speech model first.", reason="none")
            language = given.get("language", kept["language"])
            if language not in CHOICES[kept["model"]].languages:
                raise Refused("Choose the language you speak first.", reason="language")
            self._forget_old()
            if (talk := self._talk) is not None and talk.device != device:
                if talk.state in (RECORDING, WORKING):
                    raise Refused("Dictation is in use on another device.", reason="busy")
            self._drop()
            self._talk = _Talk(device, kept["model"], language, kept["every_word"], self._now())
            if self._thread is None:
                self._thread = threading.Thread(target=self._tend, name="dictation", daemon=True)
                self._thread.start()
            self._turn.notify_all()
            return {"id": self._talk.id, "seconds": MOST_SECONDS}

    def _of(self, given: dict) -> _Talk:
        talk = self._talk
        if talk is None or talk.id != given["id"]:
            raise Refused(OVER, reason="over")
        talk.at = self._now()
        return talk

    def _do_sound(self, given: dict, _device: str) -> dict:
        """`n` counts the pieces from 0. One that comes a second time is not taken again."""
        sound, number = given["bytes"], int(given["n"])
        with self._turn:
            talk = self._of(given)
            if talk.state == RECORDING and number == talk.pieces:
                if len(sound) % 2 or talk.bytes + len(sound) > (MOST_SECONDS + 20) * SECOND:
                    raise ValueError
                talk.takes(sound)
                talk.pieces += 1
                self._turn.notify_all()
            elif number >= talk.pieces and talk.state == RECORDING:
                raise Refused("A piece of the sound is missing.", reason="piece", n=talk.pieces)
            return {"state": talk.state, "n": talk.pieces}

    def _do_text(self, given: dict, _device: str) -> dict:
        """The end of speaking, and then the question for the text, until there is one."""
        with self._turn:
            talk = self._of(given)
            if talk.state == RECORDING:
                if given["n"] != talk.pieces:
                    raise Refused("A piece of the sound is missing.", reason="piece", n=talk.pieces)
                self._spoken(talk)
            if talk.state == WORKING:
                return {"state": WORKING}
            return {"state": talk.state, "text": talk.text(), "why": talk.why}

    def _spoken(self, talk: _Talk) -> None:
        if talk.bytes < SHORT_SECONDS * SECOND:
            talk.ends(DONE, SHORT)
        elif talk.loudest < QUIET:
            talk.ends(DONE, NOTHING_HEARD)
        else:
            talk.state = WORKING
        self._turn.notify_all()

    def _do_drop(self, given: dict, _device: str) -> dict:
        """Never mind; also what the page says when it has the text."""
        with self._turn:
            if self._talk is not None and self._talk.id == given["id"]:
                self._drop()
        return {}

    def _now(self) -> float:
        return self.out.clock()

    def _drop(self) -> None:
        """The dictation is over. What the speech program still does for it is broken off."""
        talk, self._talk = self._talk, None
        if talk is not None and talk.state == WORKING:
            self._close()
        if talk is not None:
            talk.ends(STOPPED)
        self._turn.notify_all()

    def _forget_old(self) -> None:
        if (talk := self._talk) is None or talk.state == WORKING:
            return
        if self._now() - talk.at > (AWAY_SECONDS if talk.state == RECORDING else KEEP_SECONDS):
            self._drop()

    def _close(self) -> None:
        engine, self._engine, self._open_with = self._engine, None, ""
        if engine is not None:
            engine.close()



    def _tend(self) -> None:
        while (todo := self._next()) is not None:
            talk, sound = todo
            try:
                if sound is None:
                    self._open(talk)
                else:
                    self._hear(talk, sound)
            except Exception as why:
                with self._turn:
                    self._close()
                    if self._talk is talk:
                        talk.at = self._now()
                        told = isinstance(why, (Trouble, system.PrivateError))
                        talk.ends(STOPPED, str(why) if told else BROKEN)
            todo = talk = sound = None

    def _next(self) -> tuple[_Talk, bytes | None] | None:
        """A dictation, with sound to be heard, or with none when the program has to be opened
        for it. None: nothing is left to do, and the thread ends."""
        with self._turn:
            while True:
                self._forget_old()
                talk = self._talk
                if talk is not None and talk.state in (RECORDING, WORKING):
                    self._used = self._now()
                    if self._engine is None or self._open_with != talk.model:
                        return talk, None
                    if cut := talk.cut():
                        sound = bytes(talk.sound[:cut])
                        del talk.sound[:cut]
                        return talk, sound
                    if talk.state == WORKING:
                        talk.at = self._now()
                        talk.ends(DONE, NO_WORDS if not talk.text() else "" if talk.whole else PART)
                elif self._engine is not None and self._now() - self._used > IDLE_SECONDS:
                    self._close()
                if self._talk is None and self._engine is None:
                    self._thread = None
                    return None
                self._turn.wait(1.0)

    def _open(self, talk: _Talk) -> None:
        with self._turn:
            self._close()
        for folder in (self.files.folder, self.files.program):
            system.private_folder(folder)
        file = self.files.model(talk.model)
        free, need = self.out.memory()["free_gb"], file.stat().st_size / 2**30 + SPARE_GB
        if free is not None and free < need:
            raise Trouble(
                f"There is not enough free memory for dictation just now: {need:.1f} GB are "
                f"needed, {free:.1f} GB are free."
            )
        threads = str(max(2, (os.cpu_count() or 4) // 4))
        engine = Engine([*self.out.worker, str(self.files.program), str(file), threads])
        with self._turn:
            if self._talk is not talk:
                engine.close()
                return
            self._engine, self._open_with = engine, talk.model
        self._unless_closed(engine, engine.ready)

    def _hear(self, talk: _Talk, sound: bytes) -> None:
        engine = self._engine
        if engine is None or _loudest(sound) < QUIET:
            return
        said = self._unless_closed(
            engine, lambda: engine.hear(sound, talk.language, talk.every_word)
        )
        with self._turn:
            if said is not None:
                text, whole = said
                talk.said.append(text)
                talk.whole = talk.whole and whole

    def _unless_closed(self, engine: Engine, does: Callable):
        """An answer that fails because somebody has closed the program meanwhile is no fault."""
        try:
            return does()
        except (Trouble, OSError, ValueError):
            with self._turn:
                if self._engine is engine:
                    raise
            return None



    def working(self) -> list[str]:
        return self.files.working()

    def loading(self) -> dict | None:
        return self.files.loading()

    def stop(self) -> None:
        """For the end of the program. It may not come to it: then all of this can be used again."""
        with self._turn:
            self._drop()
            self._close()
        self.files.stop()
