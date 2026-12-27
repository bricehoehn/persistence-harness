"""One more model in the list: the one that a server holds now, on this PC (such as the Strata app),
on another PC or online.
It is tested as setup tests such a server ("It already runs"), and nothing else is changed: no run,
no other model, not where the program keeps its files. The server itself is never started or ended."""

import re
import threading
import tomllib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import httpx

from app import first_run, setup_engine, system
from harness import context_limits, endpoint, own_engine

STRATA = "http://127.0.0.1:47831/v1"
MOST_CONTEXT = 262_144  # more only when it is typed: the test fills the whole of it once
SIZES = ("loaded_context_length", "context_length", "max_model_len")  # the last: vLLM and oMLX
IDLE, WORKING, CHOOSE, FAILED, DONE = "idle", "working", "choose", "failed", "done"
BUSY = "A test is still going on."
NONE_LOADED = "The server holds no model now. Load one there, then press the button again."


class Refused(Exception):
    """The words are for the user."""


def holds(url: str, model: str, key: str) -> int | None:
    """The context the server says it gives this model, or None."""
    with suppress(httpx.HTTPError, ValueError, AttributeError, TypeError, KeyError):
        heads = {"Authorization": f"Bearer {key}"} if key else {}
        with httpx.Client(trust_env=False, headers=heads, timeout=20) as client:
            rows = client.get(f"{endpoint.origin(url)}/v1/models").json()["data"]
        row = next(one for one in rows if one["id"] == model)
        return next((row[name] for name in SIZES if type(row.get(name)) is int and row[name] > 0), None)
    return None


@dataclass
class Outside:
    """What this reaches beside its own files. The checks put stand-ins here."""

    ask: Callable = setup_engine.ask_server
    holds: Callable = holds
    stop: Callable = setup_engine.stop


class Server:
    """`added`: is told the id of the new entry and the limits that the test found."""

    def __init__(self, data: Path, added: Callable, outside: Outside | None = None):
        self._data, self._added, self._out = data, added, outside or Outside()
        self._turn = threading.Lock()
        self._now = {"state": IDLE, "text": "", "models": []}
        self._ends = False
        self._url = ""

    @property
    def _engines(self) -> Path:
        return self._data / own_engine.FOLDER

    def working(self) -> bool:
        return self._now["state"] == WORKING

    def stop(self) -> None:
        if self.working():
            self._ends = True
            self._out.stop()

    def _known(self) -> list[own_engine.Engine]:
        """Servers that were tested here before, the last one first."""
        found = [one for one in own_engine.known(self._engines) if one.start is None]
        at = {one.digest: (self._engines / f"{one.digest}.json").stat().st_mtime for one in found}
        return sorted(found, key=lambda one: at[one.digest], reverse=True)

    def _key(self, url: str) -> str:
        """The key that was given for this very server. It never goes to the page."""
        same = [one for one in self._known() if _same(one.asks["url"], url)]
        return next(filter(None, (own_engine.key_of(one, self._engines) for one in same)), "")

    def shown(self) -> dict:
        known = self._known()
        url = self._url or (known[0].asks["url"] if known else STRATA)
        return {**self._now, "url": url, "key": bool(self._key(url))}

    def add(self, url: str, key: str = "", model: str = "", context: int | None = None) -> None:
        """`context`: the size to test and use. None: what the server says, up to MOST_CONTEXT."""
        if not all(type(one) is str for one in (url, key, model)):
            raise ValueError
        try:
            url = f"{endpoint.origin(url)}/v1"
        except ValueError as error:
            raise Refused(str(error)) from None
        if not re.fullmatch("[!-~]{0,500}", key):
            raise Refused("The key may hold only letters, digits and signs, without spaces.")
        least, most = context_limits.MIN_WINDOW, context_limits.MAX_WINDOW
        if context is not None and (type(context) is not int or not least <= context <= most):
            raise Refused(f"The context size has to be a whole number, {least:,} or more.")
        with self._turn:
            if self.working():
                raise Refused(BUSY)
            self._url, self._ends = url, False
            self._say(WORKING, "Asking the server for its model")
        key = key or self._key(url)
        threading.Thread(target=self._work, args=(url, key, model, context), daemon=True).start()

    def _say(self, state: str, text: str, models: list[str] | None = None) -> None:
        self._now = {"state": state, "text": text, "models": models or []}

    def _work(self, url: str, key: str, model: str, wanted: int | None) -> None:
        try:
            self._try(url, key, model, wanted)
        except Exception as error:
            self._say(FAILED, f"That did not work. ({type(error).__name__}: {error})")

    def _try(self, url: str, key: str, model: str, wanted: int | None) -> None:
        secret = (key,) if key else ()
        good, said, *_ = self._out.ask(url, "", None, False, *secret)
        models = said.splitlines() if good else []
        if not good or not models:
            return self._say(FAILED, NONE_LOADED if good else said)
        if model not in models:
            if len(models) > 1:
                return self._say(CHOOSE, "Choose the model, then press the button again.", models)
            model = models[0]
        self._say(WORKING, f"Trying {model}: tools, thinking, pictures, context")
        told = self._out.holds(url, model, key)
        if wanted and told and wanted > told:
            text = f"The server gives {model} a context of {told:,}, less than the {wanted:,} you typed."
            return self._say(FAILED, f"{text} Type a smaller size, or raise it in the server.")
        least = context_limits.MIN_WINDOW
        context = wanted or max(least, min(told or least, MOST_CONTEXT))
        good, said, answer = self._out.ask(url, model, context, True, *secret)
        if self._ends:
            return self._say(FAILED, "The test was broken off.")
        if not good:
            return self._say(FAILED, said)
        entry, name = self._list(answer, key)
        self._added(entry, [row for row in answer.get("rows", []) if row["state"] != "works"])
        text = f"{name} is in the list, with a context of {answer['asks']['context']:,}."
        if not wanted and told is None:
            text += " The server does not say how much it holds. To use more, add it again and type the size."
        elif not wanted and told > MOST_CONTEXT:
            text += f" The server allows {told:,}. To use more, add it again and type the size."
        return self._say(DONE, f"{text} Choose it on the page of a run.")

    def _list(self, answer: dict, key: str) -> tuple[str, str]:
        asks = answer["asks"]
        found = setup_engine.engine_of(asks, answer.get("found"))
        system.private_folder(self._data / "storage")
        path = own_engine.write(self._engines, found, {}, key)
        row = {
            "inference": "openai-vision" if asks["vision"] else "openai",
            "model": asks["model"],
            "server_url": asks["url"],
            "context_tokens": asks["context"],
            "engine_file": str(path),
            "engine_sha256": found.digest,
        }
        with first_run.LIST:
            file = self._data / "storage" / first_run.CATALOG
            before = file.read_text("utf-8-sig") if file.is_file() else None
            text, entry = first_run.listed(asks["model"], row, before)
            first_run.write(file, text)
        rows = tomllib.loads(text)["profiles"]
        name = next((one["name"] for one in rows if one.get("id") == entry), asks["model"])
        return entry, name


def _same(one: str, other: str) -> bool:
    with suppress(ValueError):
        return endpoint.origin(one) == endpoint.origin(other)
    return False
