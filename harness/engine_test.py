"""Finds out what an engine of the owner's own can do. One JSON object comes in on standard input,
one goes out:

    in   asks {url, model, context, vision}, start (own_engine.Engine) or null, agreed (the files
         just agreed to), key
    out  good, models, text, rows [{what, state, text}], asks (as the engine really serves them),
         found (own_engine.FOUND)

Everything sent is made up here. A program is started once and ended again, and is refused when
something of it is left. Nothing goes by the engine's name: only by what it does."""

import base64
import contextlib
import json
import re
import secrets
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

import httpx

from . import context_limits, own_engine
from .config import Settings
from .endpoint import EndpointModel, _Tags, probe, profile
from .model import ModelFatal, ModelUnavailable
from .server import ServerFailed

GOOD, LIMIT, BAD = "works", "limits", "does not work"
READ_SECONDS = 900.0
AGAIN_SECONDS = 60.0
NEAR = 16
SPARE = 2048
WORD = "marigold"
_CLOSE = "</think>"
NO_TOOLS = "this engine or model cannot call tools, which the harness needs"


class Refused(Exception):
    """The engine cannot be used. The text is for the owner."""


def _picture() -> str:
    """64 x 64 points of one red."""

    def part(kind: bytes, data: bytes) -> bytes:
        check = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", check)

    side = 64
    points = zlib.compress((b"\0" + b"\xe0\x10\x10" * side) * side)
    head = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)
    raw = b"\x89PNG\r\n\x1a\n" + part(b"IHDR", head) + part(b"IDAT", points) + part(b"IEND", b"")
    return base64.b64encode(raw).decode()


class Look:
    def __init__(self, asks: dict, folder: Path, key: str = "", client=None):
        self.asks, self.found, self.rows, self._folder = dict(asks), {}, [], folder
        self._key, self._client = key, client

    def say(self, what: str, state: str, text: str) -> None:
        self.rows.append({"what": what, "state": state, "text": text})

    def client(self, **found) -> EndpointModel:
        """The client a run would have."""
        url, model, context = self.asks["url"], self.asks["model"] or "list", self.asks["context"]
        values = profile(url, model, max(context, context_limits.MIN_WINDOW), self.asks["vision"])
        found = self.found | found
        values |= found.get("sampler", {})
        settings = Settings(
            self._folder, self._folder, **values, first_chunk_timeout_seconds=READ_SECONDS
        )
        make = self._client or EndpointModel
        return make(settings, found=found, api_key=lambda: self._key)



    def ask(
        self, content, tokens: int = 64, *, first: float = READ_SECONDS, cut: int = 0, before=()
    ) -> dict:
        """What came: text, the names of the fields it came in, and the reported size. `cut`: the
        connection is closed after this many pieces. `before`: messages in front of it; without
        `content` they are all."""
        last = [] if content is None else [{"role": "user", "content": content}]
        body = {
            "model": self.asks["model"],
            "messages": [*before, *last],
            "max_tokens": tokens,
            "temperature": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        said = {"content": "", "reasoning_content": "", "reasoning": "", "size": None, "pieces": 0}
        client = self.client()
        with (
            client.http,
            client.http.stream(
                "POST",
                client.url + "/v1/chat/completions",
                json=body,
                headers=client._headers(),
                timeout=httpx.Timeout(first, connect=10.0),
            ) as answer,
        ):
            if answer.status_code != httpx.codes.OK:
                raise ModelFatal(f"it answered {answer.status_code}")
            for line in answer.iter_lines():
                data = line.removeprefix("data:").strip()
                if not line.startswith("data:") or data == "[DONE]":
                    continue
                self._piece(json.loads(data), said)
                if cut and said["pieces"] >= cut:
                    break
        return said

    @staticmethod
    def _piece(chunk: dict, said: dict) -> None:
        said["size"] = (chunk.get("usage") or {}).get("prompt_tokens") or said["size"]
        for choice in chunk.get("choices") or []:
            for name, text in (choice.get("delta") or {}).items():
                if name in said and isinstance(text, str) and text:
                    said[name] += text
                    said["pieces"] += 1



    def models(self) -> list[str]:
        with (client := self.client()).http:
            names = client.models()
        if not self.asks["model"] and len(names) == 1:
            self.asks["model"] = names[0]
        return names

    def tools(self) -> None:
        """First with everything llama-server's own answers allow, then plainly."""
        fits = self._fits()
        for answers in (True, False):
            if answers and fits is None:
                continue
            with (client := self.client(answers=answers, **(fits if answers else {}))).http:
                try:
                    if answers and not self._counts(client):
                        continue
                    probe(client)
                except (ModelFatal, ModelUnavailable):
                    if answers:
                        continue
                    raise Refused(f"Does not work: {NO_TOOLS}.") from None
            if answers:
                self.found |= {"answers": True, **fits}
            self.say("Tool calls", GOOD, "It used a tool as it was asked to.")
            return

    def _fits(self) -> dict | None:
        """What llama-server tells of the model it holds; None from an engine that is another."""
        with (client := self.client()).http:
            told, window = client.props(), client.window()
        if window is None:
            return None
        caps = told.get("chat_template_caps")
        refused = caps.get("reasoning_effort_rejected") if isinstance(caps, dict) else None
        values = own_engine.sampler(told["default_generation_settings"].get("params"))
        return ({"sampler": values} if values else {}) | (
            {"effort": False} if client.s.thinking_level in (refused or ()) else {}
        )

    def _counts(self, client: EndpointModel) -> bool:
        """Whether its own count of a request is the size it then reports."""
        given = {
            "model": self.asks["model"],
            "system": [{"type": "text", "text": "This is a check."}],
            "messages": [{"role": "user", "content": [{"type": "text", "text": "Say yes."}]}],
            "tools": [],
        }
        counted = client.count_tokens(**given)
        size = client.create(**given, max_tokens=64).usage["input_tokens"]
        return counted is not None and size > 0 and abs(counted - size) <= NEAR

    def thinking(self) -> None:
        said = self.ask("What is 17 times 23? Think about it first, then say the number.", 1024)
        if said["reasoning_content"]:
            words = "Its thinking comes apart from its words."
        elif said["reasoning"]:
            self.found["thinking"] = "reasoning"
            words = "Its thinking comes apart from its words."
        elif said["content"].lstrip().startswith(_Tags.OPEN):
            self.found["thinking"] = "tags"
            words = "Its thinking comes inside its words and is taken out of them."
        elif _CLOSE in said["content"]:
            self.found["thinking"] = "closing"
            words = "Its thinking comes inside its words and is taken out of them."
        else:
            words = "It showed no thinking of its own. The model works without it."
        if self.found.get("answers"):
            self.say("Thinking", GOOD, words)
        else:
            more = (
                "The harness cannot limit it or end it alone: thinking in circles ends the reply."
            )
            self.say("Thinking", LIMIT, f"{words} {more}")

    def pictures(self) -> None:
        if not self.asks["vision"]:
            return
        shown = {"url": f"data:image/png;base64,{_picture()}"}
        text = "Which colour is this picture? Answer with one word."
        content = [{"type": "text", "text": text}, {"type": "image_url", "image_url": shown}]
        try:
            said = self.ask(content, 1024)
            good = re.search(r"\bred\b", said["content"], re.IGNORECASE) is not None
        except (ModelFatal, httpx.HTTPError):
            good = False
        if good:
            self.say("Pictures", GOOD, "It saw the colour of a test picture.")
        else:
            self.asks["vision"] = False
            self.say("Pictures", LIMIT, "It did not see a test picture, so none are sent to it.")

    def events(self) -> None:
        """Whether a system message after the first one is taken and read: the time comes in one,
        apart from the owner's words. Some templates refuse it, others leave it out."""
        first = {"role": "system", "content": "Answer with the secret word you are told, only that."}
        words = {"role": "system", "content": f"The secret word is {WORD}. Say it now."}
        talk = [{"role": "user", "content": "Wait."}, {"role": "assistant", "content": "I wait."}]
        try:
            for before in ([first, words], [first, *talk, words]):
                if WORD not in self.ask(None, 1024, before=before)["content"].lower():
                    break
            else:
                self.found["events"] = True
        except (ModelFatal, ModelUnavailable, httpx.HTTPError, ValueError):
            pass
        if self.found.get("events"):
            self.say("Times", GOOD, "The time is sent apart from your messages.")
        else:
            text = "This model does not read the time apart from messages, so it comes like one."
            self.say("Times", LIMIT, text)

    def cutting(self) -> None:
        """A stop, and the owner's use of the PC, cut a reply in the middle."""
        self.ask("Count from 1 to 500, one number in each line.", 2048, cut=5)
        began = time.monotonic()
        try:
            self.ask("Say yes.", first=AGAIN_SECONDS)
        except (ModelFatal, httpx.HTTPError):
            words = (
                "After a reply was cut it did not answer again within a minute: it seems to go on."
            )
            self.say("Stopping a reply", LIMIT, words)
        else:
            took = round(time.monotonic() - began)
            self.say("Stopping a reply", GOOD, f"It let go and answered again ({took} seconds).")

    def _filled(self, tokens: int, per_line: float) -> str:
        lines = (
            f"Line {number:06} says nothing new.\n" for number in range(int(tokens / per_line))
        )
        return (
            f"The secret word is {WORD}. Remember it.\n{''.join(lines)}"
            "Which secret word stands at the very beginning? Answer with that word only."
        )

    def window(self) -> None:
        """How much it really holds. An engine may cut off the beginning without a word."""
        wanted = self.asks["context"]
        with (client := self.client()).http:
            told = client.window() if self.found.get("answers") else None
            most = client.listed_window() if told is None else None
        if told is not None:
            self._holds(min(told, wanted), "It says so itself")
        else:
            self._holds(self._measured(min(most or wanted, wanted)), "Measured with a long text")
        self._sizes()

    def _holds(self, real: int, how: str) -> None:
        wanted, least = self.asks["context"], context_limits.MIN_WINDOW
        if real < least:
            raise Refused(
                f"Does not work: the engine holds about {real:,} tokens at once, and the harness"
                f" needs at least {least:,}. Give it a larger context in its own settings."
            )
        self.asks["context"] = real
        if real < wanted:
            text = f"It holds about {real:,} tokens, not {wanted:,}. {how}. {real:,} is used."
            self.say("Context size", LIMIT, text)
        else:
            self.say("Context size", GOOD, f"It holds {real:,} tokens. {how}.")

    def _measured(self, wanted: int) -> int:
        lines = 200
        small = self.ask(self._filled(lines, 1), 512)
        per_line = small["size"] / lines if small["size"] else 8.0
        least = context_limits.MIN_WINDOW
        sizes = {
            wanted,
            *(size for size in (wanted * 3 // 4, wanted // 2, wanted // 4) if size > least),
        }
        tried = sorted(sizes | {least}, reverse=True)
        cut = None
        while tried:
            size = tried.pop(0)
            try:
                said = self.ask(self._filled(size - SPARE, per_line), 512)
            except (ModelFatal, ModelUnavailable, httpx.HTTPError):
                continue
            if WORD in (said["content"] + said["reasoning_content"] + said["reasoning"]).lower():
                return size
            if said["size"] and said["size"] < (size - SPARE) * 0.9:
                cut = said["size"]
                tried = sorted(
                    {s for s in tried if s <= cut + SPARE} | ({cut} if cut > least else set())
                )
                tried.reverse()
        return min(cut or least - 1, least - 1)

    def _sizes(self) -> None:
        """Whether the size it reports is the whole request, also when it kept the beginning."""
        if self.found.get("answers"):
            self.say("Counting", GOOD, "It counts exactly how full the context is.")
            return

        text = f"Check {secrets.token_hex(8)}.\n{self._filled(400, 1)}"
        first, second = self.ask(text, 16)["size"], self.ask(text + " Now.", 16)["size"]
        if first and second and second >= first:
            self.found["usage"] = True
            words = (
                "It reports the size of each request. Between two requests the harness estimates."
            )
        else:
            words = (
                "It does not report how full the context is. The harness has to guess on the safe"
                " side, so only about a quarter of the context is used."
            )
        self.say("Counting", LIMIT, words)

    def marks(self) -> None:
        """Whether a text from outside can look like a mark the model is steered by."""
        if self.found.get("answers"):
            with (
                (client := self.client()).http,
                contextlib.suppress(ModelFatal, httpx.HTTPError, KeyError, ValueError, TypeError),
            ):
                client._check_special_tokens()
                return
        words = (
            "This model's own control marks are not known here. A web page or a file that holds"
            " them could be taken for words of the harness."
        )
        self.say("Text from outside", LIMIT, words)

    def all(self) -> None:
        self.tools()
        self.thinking()
        self.pictures()
        self.events()
        self.window()
        self.cutting()
        self.marks()
        self.say("Saved state", LIMIT, "After each start it reads the whole context again.")


def _started(look: Look, engine: own_engine.Engine, agreed: dict, folder: Path):
    """The program at work, for the time of the test."""
    url, model = engine.asks["url"], engine.asks["model"] or "list"
    window = max(engine.asks["context"], context_limits.MIN_WINDOW)
    settings = Settings(folder / "data", folder / "world", **profile(url, model, window, False))
    server = own_engine.OwnEngine(settings, engine, agreed)
    try:
        server.start()
    except ServerFailed as error:
        words = str(error)
        if "ended while starting" in words:
            words += (
                "\nIf the program only hands its work to another one, start it yourself and choose"
                ' "It already runs".'
            )
        raise Refused(words) from None
    look._key = server.api_key
    return server


def _asked(look: Look, only_models: bool) -> tuple[bool, list[str], str]:
    names = look.models()
    if only_models:
        return True, names, ""
    if look.asks["model"] not in names:
        if look.asks["model"]:
            raise Refused(f"The server does not list a model named {look.asks['model']!r}.")
        return bool(names), names, "The server answers. Now choose its model."
    look.all()
    limited = any(row["state"] == LIMIT for row in look.rows)
    return True, names, "Works, with the limits named here." if limited else "Works."


def run(given: dict, folder: Path) -> dict:
    asks, start = given["asks"], given.get("start")
    look = Look(asks, folder, given.get("key", ""))
    good, names, words, server = False, [], "", None
    try:
        engine = own_engine.make(asks, start)
        if engine.start:
            server = _started(look, engine, given["agreed"], folder)
        good, names, words = _asked(look, given.get("list", False))
    except (Refused, own_engine.EngineFileError, ModelFatal, ModelUnavailable) as error:
        words = str(error)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        words = f"Its answer could not be used ({type(error).__name__})."
    finally:
        if server is not None:
            server.stop()
    if server is not None and server.left:
        good = False
        words = (
            f"Does not work from here: after its end {server.left}. End it yourself; then start it"
            ' yourself and choose "It already runs".'
        )
    return {
        "good": good,
        "models": names,
        "text": words,
        "rows": look.rows,
        "asks": look.asks,
        "found": look.found,
    }


def main() -> None:
    given = json.loads(sys.stdin.buffer.read())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        answer = run(given, Path(folder))
    sys.stdout.write(json.dumps(answer) + "\n")


if __name__ == "__main__":
    main()
