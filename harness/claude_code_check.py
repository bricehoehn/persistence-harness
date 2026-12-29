"""What the installed version of Claude Code makes of a request: tried on this PC alone, before a run
uses that version. A stand-in for the provider answers at 127.0.0.1, with a made-up key and an empty
folder in the place of the program's own, so no login is used and nothing leaves the PC.

A made-up context goes through all that a run does: words, calls with results, a stop with a new
start from the file, a last reply that may call nothing. Everything the harness gave has to arrive
word for word and in its order. What else arrives is `adds`, for the owner to read. If something
of ours is missing or changed, or something of the program stands among the user's words, the
version is not used (NotFound). What the program sends with the login of a plan can still differ:
the harness cannot see that."""

import json
import tempfile
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

import httpx

from .claude_code_program import ClaudeCode, NotFound

SECONDS = 60.0
MODEL = "claude-opus-5-6"
KEY = "made-up-key-for-a-check-on-this-pc"
_PICTURE = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@dataclass(frozen=True)
class Found:
    which: tuple
    version: str
    adds: list[str]


def which(path: Path) -> tuple:
    try:
        there = path.stat()
    except OSError:
        raise NotFound("Claude Code is not there any more. Install it again.") from None
    return str(path), there.st_size, there.st_mtime_ns





def _text(words: str) -> dict:
    return {"type": "text", "text": words}


def _call(key: str, name: str, given: dict) -> dict:
    return {"type": "tool_use", "id": key, "name": name, "input": given}


def stream(number: int, blocks: list[dict]) -> bytes:
    """A reply as the provider would stream it."""
    use = {"input_tokens": 1, "output_tokens": 1}
    message = {"id": f"msg_{number}", "type": "message", "role": "assistant", "content": []}
    message |= {"model": MODEL, "stop_reason": None, "stop_sequence": None, "usage": use}
    events = [{"type": "message_start", "message": message}]
    for at, block in enumerate(blocks):
        kind = block["type"]
        if kind == "tool_use":
            written = json.dumps(block["input"])
            start = block | {"input": {}}
            pieces = [{"type": "input_json_delta", "partial_json": written}]
        else:
            start = block | {kind: ""}
            pieces = [{"type": f"{kind}_delta", kind: block[kind]}]
        if "signature" in block:
            start["signature"] = ""
            pieces.append({"type": "signature_delta", "signature": block["signature"]})
        events.append({"type": "content_block_start", "index": at, "content_block": start})
        for piece in pieces:
            events.append({"type": "content_block_delta", "index": at, "delta": piece})
        events.append({"type": "content_block_stop", "index": at})
    calls = any(block["type"] == "tool_use" for block in blocks)
    end = {"stop_reason": "tool_use" if calls else "end_turn", "stop_sequence": None}
    events.append({"type": "message_delta", "delta": end, "usage": {"output_tokens": 1}})
    events.append({"type": "message_stop"})
    lines = (f"event: {one['type']}\ndata: {json.dumps(one)}\n\n" for one in events)
    return "".join(lines).encode()


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        at = len(self.server.bodies)
        self.server.bodies.append(body)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.wfile.write(stream(at, self.server.replies[at]))

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_):
        pass


class _StandIn(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, replies: list[list[dict]]):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.replies, self.bodies = replies, []

    def server_bind(self) -> None:
        """Without asking for this computer's name, as HTTPServer does: that can take many seconds."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        """The program was ended in the middle of its request, or asked for more than there is."""




_SYSTEM = [_text('A check.\n\nWith "marks", ä letter \\ and an empty line.\n')]
_TOOLS = [
    {
        "name": name,
        "description": f"Made up, {name}. " + "x" * 5000,
        "input_schema": {"type": "object", "properties": {"value": {"type": "string"}}},
    }
    for name in ("look", "read")
]
_IMAGE = {"type": "base64", "media_type": "image/png", "data": _PICTURE}
_REPLIES = [
    [_text("First."), _call("toolu_1", "look", {"value": "1"}), _call("toolu_2", "read", {})],
    [{"type": "thinking", "thinking": "A thought.", "signature": "c2lnbmVk"}, _call("toolu_3", "read", {"value": "3"})],
    [_call("toolu_4", "look", {})],
    [_text("Third.")],
    [_text("Last.")],
]


def _result(call: str, content) -> dict:
    return {"type": "tool_result", "tool_use_id": call, "content": content}


_TURNS = [
    [_text("/begin with these words @here")],
    [
        _result("toolu_1", "y" * 60_000),
        _result("toolu_2", "z") | {"is_error": True},
        _text("A line behind them."),
    ],
    [_result("toolu_3", [{"type": "image", "source": _IMAGE}, _text("a picture")])],
    [_result("toolu_4", "The only words.")],
    [_text("/last words")],
]


def look(path: Path) -> Found:
    """NotFound where this version cannot be used."""
    seen = which(path)
    with tempfile.TemporaryDirectory(prefix="look-", ignore_cleanup_errors=True) as folder:
        server = _StandIn(_REPLIES)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        extra = {
            "CLAUDE_CONFIG_DIR": str(Path(folder) / "own"),
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "ANTHROPIC_API_KEY": KEY,
        }
        program = ClaudeCode(Path(folder), str(path), extra)
        try:
            version = str(program.about().get("claude_code_version") or "")
            _through(program)
        except httpx.HTTPError:
            raise _not_used(path) from None
        finally:
            program.close()
            server.shutdown()
            server.server_close()
    if len(server.bodies) != len(_TURNS):
        raise _not_used(path)
    adds: list[str] = []
    for number, body in enumerate(server.bodies):
        found = _added(body, number)
        if found is None:
            raise _not_used(path)
        adds += [words for words in found if words not in adds]
    return Found(seen, version, adds)


def _not_used(path: Path) -> NotFound:
    return NotFound(
        f"The version of Claude Code at {path} does not pass on what a run sends word for word, so"
        " it is not used. Nothing was sent to a provider. A newer version of it, or of this"
        " program, can end this."
    )


def _conversation(number: int) -> list[dict]:
    """What the harness sends with the request of this number."""
    turns = []
    for n in range(number + 1):
        turns.append({"role": "user", "content": _TURNS[n]})
        if n < number:
            turns.append({"role": "assistant", "content": _REPLIES[n]})
    return turns


def _through(program: ClaudeCode) -> None:
    with httpx.Client(transport=program, timeout=SECONDS) as client:
        for number in range(len(_TURNS)):
            body = {"model": MODEL, "max_tokens": 8_000, "stream": True}
            body |= {"thinking": {"type": "adaptive", "display": "summarized"}}
            body |= {"system": _SYSTEM, "tools": _TOOLS, "messages": _conversation(number)}
            if number == len(_TURNS) - 1:
                body["tool_choice"] = {"type": "none"}
            answer = client.post("http://127.0.0.1/messages", json=body)
            answer.raise_for_status()
            if number == 2:
                program.cut()


def _said(content) -> list[tuple]:
    """The words, calls and pictures of a turn in their order, wherever in it they stand."""
    found: list[tuple] = []
    for block in [_text(content)] if isinstance(content, str) else content:
        kind = block["type"]
        if kind == "tool_result":
            found.append((kind, block["tool_use_id"], block.get("is_error", False)))
            found += _said(block.get("content") or [])
        elif kind == "tool_use":
            found.append((kind, block["id"], block["name"], json.dumps(block["input"])))
        elif kind == "thinking":
            found.append((kind, block["thinking"], block["signature"]))
        elif kind == "image":
            found.append((kind, block["source"]["data"]))
        elif words := " ".join(block["text"].split()):
            found.append((kind, words))
    return found


def _joined(said: list[tuple]) -> list[tuple]:
    """Texts beside each other as one: the program joins some of them with a new line."""
    found: list[tuple] = []
    for one in said:
        if one[0] == "text" and found and found[-1][0] == "text":
            found[-1] = ("text", f"{found[-1][1]} {one[1]}")
        else:
            found.append(one)
    return found


def _added(body: dict, number: int) -> list[str] | None:
    """The words in a request that are not ours, None where ours did not arrive as they are."""
    try:
        *before, ours = [block["text"] for block in body["system"]]
        tools = [(t["name"], t["description"], t["input_schema"]) for t in body["tools"]]
        beside = [m["content"] for m in body["messages"] if m["role"] == "system"]
        turns: list[list] = []
        role = None
        for message in body["messages"]:
            if message["role"] == "system":
                continue
            if message["role"] != role:
                turns.append([])
            role = message["role"]
            turns[-1] += _said(message["content"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    wanted = [(t["name"], t["description"], t["input_schema"]) for t in _TOOLS]
    last = number == len(_TURNS) - 1
    good = (
        ours == _SYSTEM[0]["text"]
        and tools == wanted
        and [_joined(turn) for turn in turns]
        == [_joined(_said(message["content"])) for message in _conversation(number)]
        and body["max_tokens"] == 8_000
        and body["thinking"].get("display") == "summarized"
        and (body.get("tool_choice") == {"type": "none"}) is last
    )
    texts = ([content] if isinstance(content, str) else content for content in beside)
    texts = [one if isinstance(one, str) else one.get("text", "") for text in texts for one in text]
    return before + texts if good else None
