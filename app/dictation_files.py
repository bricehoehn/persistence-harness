"""The speech models for dictation: which there are, adding one after a yes, and taking one off.

They lie in <big folder>\\engine\\dictation, apart from the models of the runs: no run can choose
one, and what cleans up after a model of a run does not meet them. One is added at a time. After
the end of the program an unfinished download waits to be begun again, and goes on where it was."""

import hashlib
import json
import os
import shutil
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app import awake, fetch, ours
from harness.control import held_retry

PROGRAM = "speech-engine"
STOP_SECONDS = 15.0
WORKING, PAUSED, FAILED = "working", "paused", "failed"
STRONG = 12, 15.0
EUROPE_AND_ASIA = ("en", "fr", "de", "it", "es", "pt", "el", "nl", "pl", "zh", "ja", "ko", "vi", "ar")
MANY = (
    *("af", "am", "ar", "as", "az", "ba", "be", "bg", "bn", "bo", "br", "bs", "ca", "cs", "cy"),
    *("da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fo", "fr", "gl", "gu", "ha", "haw"),
    *("he", "hi", "hr", "ht", "hu", "hy", "id", "is", "it", "ja", "jw", "ka", "kk", "km", "kn"),
    *("ko", "la", "lb", "ln", "lo", "lt", "lv", "mg", "mi", "mk", "ml", "mn", "mr", "ms", "mt"),
    *("my", "ne", "nl", "nn", "no", "oc", "pa", "pl", "ps", "pt", "ro", "ru", "sa", "sd", "si"),
    *("sk", "sl", "sn", "so", "sq", "sr", "su", "sv", "sw", "ta", "te", "tg", "th", "tk", "tl"),
    *("tr", "tt", "uk", "ur", "uz", "vi", "yi", "yo", "yue", "zh"),
)


@dataclass(frozen=True)
class Choice:
    words: str
    languages: tuple[str, ...]
    cleans: bool


CHOICES = {
    "speech-cohere": Choice("The most accurate one. For a strong PC.", EUROPE_AND_ASIA, True),
    "speech-nano": Choice("Nearly as accurate, and much faster.", EUROPE_AND_ASIA, True),
    "speech-whisper": Choice("Knows about 100 languages. Slower.", MANY, False),
}
NEXT = "Try again, or cancel it."
GONE = "This is not there any more. Look again."


class Refused(Exception):
    """The words are for the user. `more`: what else the page gets."""

    def __init__(self, words: str, **more):
        super().__init__(words)
        self.more = more


class Files:
    """`folder`: where the big files lie. `opens`: raises, with words for the user, when the
    speech program in a folder cannot be used on this PC."""

    def __init__(self, folder: Callable[[], Path], opens: Callable, parts=None, hooks=fetch.Hooks):
        self._big, self._opens, self._hooks = folder, opens, hooks
        self.parts = parts or fetch.load_parts()
        self._turn = threading.RLock()
        self._thread: threading.Thread | None = None
        self._halt = threading.Event()
        self._job: dict | None = None



    @property
    def folder(self) -> Path:
        return self._big() / "engine" / "dictation"

    @property
    def program(self) -> Path:
        return self.folder / f"program-{self.parts[PROGRAM]['version']}"

    def model(self, name: str) -> Path:
        return self.folder / self.parts[name]["files"][0]["name"]

    def there(self, name: str) -> bool:
        """The program and the model are whole: each gets its name only after its check."""
        size = self.parts[name]["files"][0]["size"]
        with suppress(OSError):
            return self.program.is_dir() and self.model(name).stat().st_size == size
        return False

    def _left(self, name: str) -> int:
        wanted = [name] if self.program.is_dir() else [PROGRAM, name]
        return fetch.needed_bytes(wanted, self.folder, self.parts)



    def rows(self, strong: bool) -> list[dict]:
        best = "speech-cohere" if strong else "speech-nano"
        return [
            {
                "id": name,
                "title": self.parts[name]["title"],
                "words": choice.words,
                "bytes": self._size(name),
                "bytes_left": self._left(name),
                "added": self.there(name),
                "recommended": name == best,
                "languages": list(choice.languages),
                "cleans": choice.cleans,
            }
            for name, choice in CHOICES.items()
        ]

    def _size(self, name: str) -> int:
        return sum(spec["size"] for one in (PROGRAM, name) for spec in self.parts[one]["files"])

    def adding(self) -> dict | None:
        with self._turn:
            if (job := self._job) is None:
                return None
            left = min(self._left(job["id"]), job["total"])
            load = {"done": job["total"] - left, "total": job["total"]}
            speed, why = job["speed"], job["problem"]
            load |= {"speed": speed, "slow": job["slow"]}
            load["seconds_left"] = left / speed if speed else None
            said = {name: job[name] for name in ("id", "state", "text")}
            said["problem"] = {"text": why, "next": NEXT, "details": ""} if why else None
            return said | {"name": self.parts[job["id"]]["title"], "load": load}

    def look(self, name: str) -> dict:
        """What the user says yes to. `key` names exactly that."""
        if name not in CHOICES:
            raise Refused(GONE)
        items = []
        for one in (PROGRAM, name):
            part = self.parts[one]
            here = one == PROGRAM and self.program.is_dir()
            left = 0 if here else fetch.needed_bytes([one], self.folder, self.parts)
            items.append(
                {field: part[field] for field in ("id", "title", "maker", "version", "licence")}
                | {
                    "from": urlsplit(part["files"][0]["urls"][0]).hostname,
                    "bytes": sum(spec["size"] for spec in part["files"]),
                    "bytes_left": left,
                }
            )
        told = [{k: v for k, v in item.items() if k != "bytes_left"} for item in items]
        need = sum(item["bytes_left"] for item in items)
        free = shutil.disk_usage(fetch._nearest(self.folder)).free
        space = {"need": need + fetch.MARGIN, "free": free, "drive": self.folder.drive}
        return {
            "id": name,
            "key": hashlib.sha256(json.dumps(told, sort_keys=True).encode()).hexdigest()[:32],
            "items": items,
            "bytes_left": need,
            "space": space | {"enough": free >= space["need"]},
            "words": [
                "It works on the processor of this PC, not on the graphics card.",
                "What you say is turned into text on this PC. The sound is sent nowhere else and not kept.",
            ],
        }



    def add(self, name: str, key: str) -> None:
        with self._turn:
            if self._job is not None and self._job["state"] == WORKING:
                raise Refused("Another one is being added. Wait for it, or stop that first.")
            review = self.look(name)
            if key != review["key"]:
                raise Refused("What was shown has changed. Look at it once more.", review=review)
            if self.there(name):
                raise Refused("This one is added already.")
            self._job = {"id": name, "total": review["bytes_left"]}
            self._begin()

    def _begin(self) -> None:
        self._job |= {"state": WORKING, "text": "Starting", "problem": "", "speed": None, "slow": False}
        self._halt = threading.Event()
        given = (self._job, self._halt)
        self._thread = threading.Thread(target=self._add, args=given, name="dictation", daemon=True)
        self._thread.start()

    def _add(self, job: dict, halt: threading.Event) -> None:
        def told(at: fetch.Progress) -> None:
            job.update(speed=at.speed, slow=at.slow)

        hooks = self._hooks(progress=told, cancel=halt.is_set)
        try:
            with awake.held():
                if not self.program.is_dir():
                    job["text"] = "Downloading the speech program"
                    self._add_program(hooks)
                job["text"] = "Downloading the speech model"
                fetch.fetch_part(job["id"], self.folder, self.parts, hooks)
        except Exception as error:
            with self._turn:
                stopped = halt.is_set()
                job["state"] = PAUSED if stopped else FAILED
                job["problem"] = "" if stopped else str(error) or type(error).__name__
                job["speed"] = None
            return
        with self._turn:
            if self._job is job:
                self._job = None

    def _add_program(self, hooks: fetch.Hooks) -> None:
        fetch.fetch_part(PROGRAM, self.folder, self.parts, hooks)
        half = self.program.with_name(self.program.name + ".part")
        shutil.rmtree(half, ignore_errors=True)
        fetch.unpack_zip(PROGRAM, self.folder, half, self.parts, hooks)
        self._opens(half)
        held_retry(lambda: half.rename(self.program))
        for spec in self.parts[PROGRAM]["files"]:
            (self.folder / spec["name"]).unlink(missing_ok=True)

    def _halted(self) -> None:
        self._halt.set()
        if (thread := self._thread) is not None:
            thread.join(STOP_SECONDS)
            if thread.is_alive():
                raise Refused("It is still ending. Try again in a moment.")

    def pause(self) -> None:
        self._there()
        self._halted()

    def go_on(self) -> None:
        with self._turn:
            if self._there()["state"] != WORKING:
                self._begin()

    def cancel(self) -> None:
        """Takes it off again, with what was loaded of it."""
        job = self._there()
        self._halted()
        with self._turn:
            if self._job is job:
                self._job = None
                self._delete(job["id"])

    def _there(self) -> dict:
        if (job := self._job) is None:
            raise Refused(GONE)
        return job



    def remove(self, name: str) -> None:
        with self._turn:
            if name not in CHOICES or not self.there(name):
                raise Refused(GONE)
            if self._job is not None:
                raise Refused("Another one is being added. Wait for it, or cancel that first.")
            self._delete(name)
            if self.there(name) or self.model(name).is_file():
                raise Refused(f"{self.model(name)} was not loaded by this program, or it is in use. Delete it yourself.")

    @property
    def _gone(self) -> Path:
        return self.program.with_name(self.program.name + ".gone")

    def tidy(self) -> None:
        """The program that was to be deleted and was in use."""
        with self._turn:
            shutil.rmtree(self._gone, ignore_errors=True)

    def _delete(self, name: str) -> None:
        """The model, and with the last one the program too: at once or not at all, since the folder
        of the program counts as whole. Only what this program loaded (ours.py): a file that the
        user put there himself stays."""
        file = self.model(name)
        ours.delete(self.folder, [file, file.with_name(file.name + ".part")])
        if any(self.model(other).is_file() for other in CHOICES):
            return
        gone = self._gone
        for one in (gone, self.program.with_name(self.program.name + ".part")):
            shutil.rmtree(one, ignore_errors=True)
        with suppress(OSError):
            held_retry(lambda: self.program.rename(gone))
            held_retry(lambda: shutil.rmtree(gone))
        ours.delete(self.folder)



    def working(self) -> list[str]:
        job = self._job
        return ["dictation that is being added"] if job and job["state"] == WORKING else []

    def loading(self) -> dict | None:
        """For the icon and the notifications of the host."""
        if (now := self.adding()) is None:
            return None
        load = now["load"]
        said = {"what": now["name"], "percent": 100 * load["done"] // max(load["total"], 1)}
        if now["state"] == PAUSED:
            return said | {"paused": True}
        return said | ({"failed": now["problem"]["text"]} if now["state"] == FAILED else {})

    def stop(self) -> None:
        with suppress(Refused):
            self._halted()


def strong(memory_gb: float | None) -> bool:
    threads, gb = STRONG
    return (os.cpu_count() or 0) >= threads and (memory_gb or 0) >= gb
