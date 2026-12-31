"""The Messages form of Claude's own API: what a request looks like, and what its stream says. No
network, file (but for the pictures of the record), key or money in here.

How the ground calls it, for each reply:

    body = request(model=..., system=..., messages=..., tools=..., max_tokens=...)
    POST <address>/messages with HEADERS and "Authorization: Bearer <key>"
    not 200:    raise failure(status, headers, <the parsed error page, or None>)
    200:        reading = Reading()
                for each piece of bytes:    events += reading.feed(piece)
                at the end of the stream:   reading.end()

- The events are those LocalModel._stream reads: Chat Completions chunks, then {DONE: True}.
- `feed`, `end` and `failure` speak in one kind of exception, Failure, whose `kind` is WAIT, OWNER,
  REFUSED or DECLINED. A declined reply has no other sign: it is thrown away whole, its calls too.
- `reading.usage` holds the counts so far, also of a reply that was cut, broke off or was declined.
- `reading.kept(reply.content)` goes into the record with the reply. The next requests get it back
  as message["kept"] of that assistant message and send the provider's own blocks from it, in their
  order and unchanged. Without it a reply is sent as its plain text and calls, without thinking.
- system, tools, thinking, effort and every earlier message have to stay as they were first sent.
  A change loses the cache, and newer models can refuse the request for it (why == HISTORY).
- `to_count(body)` is the body for <address>/messages/count_tokens, which costs nothing.

This format needs a user turn even for the initial clock event. Mark automatic
events explicitly in new runs. Texts go as they are recorded:
marks that are special tokens elsewhere mean nothing here. What the API itself puts before the model
cannot be left out: a frame around the tools, and a system text of its own while the model thinks.

Written from https://platform.claude.com/docs/en on December 2026: build-with-claude/streaming,
prompt-caching, thinking/reference, preserved-thinking, handling-stop-reasons, api/errors and
api/rate-limits. Nothing of it was tried against the provider."""

import base64
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path

from . import wake
from .local_client import DONE, MAIL_PICTURE, MAX_STORED_INTEGER, READ_MAIL, _joined, _whole
from .toolcheck import as_openai, read_arguments

FORM = "messages"
PATH = "/messages"
COUNT_PATH = "/messages/count_tokens"
HEADERS = {"anthropic-version": "2026-10-21"}
HOUR, FIVE_MINUTES = "1h", "5m"



WAIT, OWNER, REFUSED, DECLINED = "wait", "owner", "refused", "declined"
KEY, CREDIT, GONE, ACCOUNT = "key", "credit", "gone", "account"
HISTORY, SIZE, REQUEST = "history", "size", "request"
BUSY, BROKEN = "busy", "broken"

_BAD_REQUEST, _TOO_LARGE, _SERVER_ERROR = 400, 413, 500
_OWNERS = {401: KEY, 402: CREDIT, 403: KEY, 404: GONE, 410: GONE}
_PASSING = {408, 409, 425, 429}
_BY_CODE = {
    **dict.fromkeys(("enforced_spend_limit_reached", "contract_spend_limit_reached"), CREDIT),
    **dict.fromkeys(
        (
            *("organization_on_hold", "inference_geo_required", "authorization_check_inconclusive"),
            *("cmek_key_disabled", "cmek_key_network_blocked", "cmek_not_approved"),
            *("access_transparency_not_approved", "human_review_exemption_not_approved"),
            "storage_not_approved",
        ),
        ACCOUNT,
    ),
}

_BY_WORDS = (
    ("You have reached your specified", OWNER, CREDIT),
    ("credit balance is too low", OWNER, CREDIT),
    ("not scoped to a workspace", OWNER, KEY),
    ("must have data retention enabled", OWNER, ACCOUNT),
    ("bound to a different conversation", REFUSED, HISTORY),
)

_STATUS = {
    "invalid_request_error": 400,
    "authentication_error": 401,
    "billing_error": 402,
    "permission_error": 403,
    "not_found_error": 404,
    "conflict_error": 409,
    "request_too_large": 413,
    "rate_limit_error": 429,
    "api_error": 500,
    "timeout_error": 504,
    "overloaded_error": 529,
}
_LONGEST_WAIT = 7 * 86_400


class Failure(Exception):
    """`code` is the provider's name for it, never its text, which can repeat what was sent."""

    def __init__(self, kind: str, why: str, code: str = "", *, wait_seconds: int = 0):
        super().__init__(f"{kind}: {why}{f' ({code})' if code else ''}")
        self.kind, self.why, self.code = kind, why, code
        self.wait_seconds = wait_seconds
        self.began = False
        self.usage: dict = {}


def _wait_named(headers: Mapping[str, str]) -> int:
    said = headers.get("retry-after", "").strip()
    if not re.fullmatch(r"[0-9]{1,12}(\.[0-9]{1,12})?", said, re.ASCII):
        return 0
    return min(math.ceil(float(said)), _LONGEST_WAIT)


def _name(value: object) -> str:
    return value if isinstance(value, str) and re.fullmatch("[a-z0-9_]{1,64}", value) else ""


def failure(status: int, headers: Mapping[str, str], told: object) -> Failure:
    """`headers`: as httpx has them, or in small letters. `told`: the error page as JSON gave it."""
    error = told.get("error") if isinstance(told, dict) else None
    error = error if isinstance(error, dict) else {}
    details, words = error.get("details"), error.get("message")
    code = _name(details.get("error_code")) if isinstance(details, dict) else ""
    known = code or _name(error.get("type"))
    if code in _BY_CODE:
        return Failure(OWNER, _BY_CODE[code], known)
    if status == _BAD_REQUEST and isinstance(words, str):
        for part, kind, why in _BY_WORDS:
            if part in words:
                return Failure(kind, why, known)
    if status in _OWNERS:
        return Failure(OWNER, _OWNERS[status], known)
    again = headers.get("x-should-retry")
    if status in _PASSING or again == "true" or (status >= _SERVER_ERROR and again != "false"):
        return Failure(WAIT, BUSY, known, wait_seconds=_wait_named(headers))
    if status < _BAD_REQUEST:
        return Failure(OWNER, GONE, known)
    return Failure(REFUSED, SIZE if status == _TOO_LARGE else REQUEST, known)





def _picture(block: dict) -> dict:
    try:
        data = Path(block["path"]).read_bytes()
    except FileNotFoundError:
        return {"type": "text", "text": "[the picture is no longer on file]"}
    kind = block.get("media_type", "image/png")
    coded = base64.b64encode(data).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": coded}}


def _parts(blocks: list[dict]) -> list[dict]:
    """Texts beside each other as one, with an empty line between them. An empty one is refused."""
    return _joined([b for b in blocks if b["type"] != "text" or b["text"].strip()])


def _result(block: dict, parts: list[dict], names: dict) -> dict:
    call = names.get(block["tool_use_id"], block["tool_use_id"])
    result = {"type": "tool_result", "tool_use_id": call}
    parts = _parts(parts)
    if parts:
        alone = len(parts) == 1 and parts[0]["type"] == "text"
        result["content"] = parts[0]["text"] if alone else parts
    if block.get("is_error"):
        result["is_error"] = True
    return result


def _users_turn(blocks: list[dict], names: dict, reads: set, pauses: set, events: bool) -> list[dict]:
    """The results first, as the API asks, then the rest in its order. The record keeps a tool's
    pictures behind all results, so they go into theirs only where there is just one. What a call
    gave back later joins the last result, as in local_client.to_openai_messages."""
    alone = sum(b["type"] == "tool_result" for b in blocks) == 1
    results: list[tuple[dict, list]] = []
    rest: list[dict] = []
    beside = joinable = False
    for n, block in enumerate(blocks):
        before = blocks[n - 1] if n else {}
        if block["type"] == "tool_result":
            content = block["content"]
            if events and block["tool_use_id"] in pauses:
                content, mail = wake.split_mail(content)
                if mail:
                    rest.append({"type": "text", "text": mail})
            results.append((block, [{"type": "text", "text": content}]))
            beside = alone and not block.get("is_error")
            joinable = block["tool_use_id"] not in reads
            joinable = joinable and not wake.split_mail(block["content"])[1]
        elif block["type"] == "image":
            beside = beside and before["type"] == "text"
            (results[-1][1] if beside else rest).append(_picture(block))
        elif block["type"] == "text":
            text = {"type": "text", "text": block["text"]}
            names_picture = n + 1 < len(blocks) and blocks[n + 1]["type"] == "image"
            if events and not names_picture and not block.get("delayed"):
                text["text"] = wake.mark_event(text["text"])
            beside = beside and names_picture and not MAIL_PICTURE.fullmatch(block["text"])
            joins = beside or (block.get("delayed") and joinable)
            (results[-1][1] if joins else rest).append(text)
    return [_result(block, parts, names) for block, parts in results] + _parts(rest)


def _plain_turn(blocks: list[dict]) -> list[dict]:
    """A reply without the provider's own blocks. Thinking cannot be written by hand."""
    calls = [
        {name: b[name] for name in ("type", "id", "name", "input")}
        for b in blocks
        if b["type"] == "tool_use"
    ]
    return _parts([{"type": "text", "text": b["text"]} for b in blocks if b["type"] == "text"]) + (
        calls
    )


def _models_turn(message: dict, names: dict) -> list[dict]:
    """The provider's own blocks. A call that the record leaves out stays out, and with it the
    thinking after it, which is only valid behind everything that came before it."""
    blocks, kept = message["content"], message.get("kept") or {}
    calls = kept.get("calls", {})
    here = {b["id"] for b in blocks if b["type"] == "tool_use"}
    if kept.get("form") != FORM or not here <= calls.keys():
        return _plain_turn(blocks)
    sent = {calls[call] for call in here}
    out, whole = [], True
    for item in kept["items"]:
        if item["type"] == "tool_use" and item["id"] not in sent:
            whole = False
        elif whole or item["type"] not in ("thinking", "redacted_thinking"):
            out.append(item)
    names.update({call: calls[call] for call in here})
    return out


def _turns(messages: list[dict], events: bool = False) -> list[dict]:
    names: dict[str, str] = {}
    reads: set[str] = set()
    pauses: set[str] = set()
    turns = []
    for message in messages:
        blocks = message["content"]
        if message["role"] == "assistant":
            reads |= {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == READ_MAIL}
            if events:
                pauses |= {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == "pause"}
            content = _models_turn(message, names)
        else:
            content = _users_turn(blocks, names, reads, pauses, events)
        if content:
            turns.append({"role": message["role"], "content": content})
    return turns


def _tool(definition: dict) -> dict:
    plain = as_openai(definition)["function"]
    return {
        "name": plain["name"],
        "description": plain["description"],
        "input_schema": plain["parameters"],

        "eager_input_streaming": True,
    }


def _mark(body: dict, lifetime: str, messages_too: bool) -> None:
    """Where the provider keeps the beginning for reading again: behind the tools, behind the system
    text, and behind the user's last two turns. The first of those two is where the request before
    this one ended. It is found there however many blocks have come since, while a mark by itself
    looks back over 20 only. Four marks are the most a request can have."""
    ends = [
        turn["content"]
        for turn, after in zip(body["messages"], [*body["messages"][1:], None], strict=True)
        if turn["role"] == "user" and (after is None or after["role"] == "assistant")
    ]
    places = [body.get("tools"), body.get("system"), *(ends[-2:] if messages_too else [])]
    for blocks in filter(None, places):
        blocks[-1] = blocks[-1] | {"cache_control": {"type": "ephemeral", "ttl": lifetime}}


def request(
    *,
    model: str,
    system: list[dict],
    messages: list[dict],
    tools: list[dict],
    max_tokens: int,
    tool_choice: str | None = None,
    thinking: bool = True,
    effort: str | None = None,
    lifetime: str = HOUR,
    events: bool = False,
) -> dict:
    """The body. `max_tokens` counts the thinking too. `tool_choice`: "none" for the last reply of a
    context, whose messages are then read at full price but not kept again, since nothing follows.
    `thinking`: False for the models of 4.5 and before, which refuse this kind. The others need it
    said: some do not think without it, the newest think but show nothing of it. `effort`: None
    leaves the model's own."""
    body: dict = {"model": model, "max_tokens": max_tokens, "stream": True}
    if thinking:
        body["thinking"] = {"type": "adaptive", "display": "summarized"}
    if effort:
        body["output_config"] = {"effort": effort}
    if tools:
        body["tools"] = [_tool(tool) for tool in tools]
        if tool_choice:
            body["tool_choice"] = {"type": tool_choice}
    if text := _parts([{"type": "text", "text": b["text"]} for b in system]):
        body["system"] = text
    body["messages"] = _turns(messages, events)
    _mark(body, lifetime, tool_choice != "none")
    return body


def to_count(body: dict) -> dict:
    return {name: value for name, value in body.items() if name not in ("max_tokens", "stream")}




_FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
}
_COUNTS = (
    *("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"),
    "output_tokens",
)


def _broken() -> Failure:
    return Failure(WAIT, BROKEN)


def _field(holder: dict, name: str, kind: type):
    value = holder.get(name)
    if type(value) is not kind:
        raise _broken()
    return value


def _mended(text: str) -> str:
    """The two halves of a letter that came in two pieces as one. A half alone cannot be stored."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


class _Block:
    """One block of the reply, as the provider names it, and the pieces that have come for it."""

    def __init__(self, start: dict, call: int | None):
        self.start, self.call = start, call
        self.kind = start["type"]
        self.pieces: list[str] = []
        self.signature = start.get("signature")
        self.open = True

    def arguments(self) -> str:
        """The call's arguments as written. The start holds {} until they come."""
        return _mended("".join(self.pieces)) or json.dumps(self.start.get("input") or {})

    def whole(self) -> bool:
        """Whether the client keeps this call of a reply that was stopped."""
        written = "" if self.open and not self.pieces else self.arguments()
        return _whole({"name": self.start["name"], "arguments": written})

    def item(self) -> dict | None:
        """The block to send back, or None for one that cannot be."""
        if self.kind == "text":
            text = _mended("".join(self.pieces))
            return self.start | {"text": text} if text else None
        if self.kind == "thinking":
            if self.open or not self.signature:
                return None
            return self.start | {
                "thinking": _mended("".join(self.pieces)),
                "signature": self.signature,
            }
        if self.kind == "tool_use":
            return self.start | {"input": read_arguments(self.arguments())}
        return None if self.open else self.start


class Reading:
    """One reply's stream, given piece by piece, cut anywhere."""

    def __init__(self):
        self.id = self.model = ""
        self._line = b""
        self._blocks: dict[int, _Block] = {}
        self._told: dict[str, int] = {}
        self._said: dict[str, _Block] = {}
        self._stop: str | None = None
        self._started = self._done = False

    def feed(self, piece: bytes) -> list[dict]:
        """The events that are certain now. Each data line is one event of the API."""
        *lines, self._line = (self._line + piece).split(b"\n")
        events = []
        for line in lines:
            if line.startswith(b"data:") and not self._done:
                try:
                    events += self._event(line[5:])
                except Failure as failed:
                    failed.began, failed.usage = bool(self._blocks), self.usage
                    raise
        return events

    def end(self) -> None:
        """The stream is over. Only message_stop says that the reply is."""
        if not self._done:
            failed = _broken()
            failed.began, failed.usage = bool(self._blocks), self.usage
            raise failed

    @property
    def usage(self) -> dict:
        """`input_tokens` is everything that was read, also what came from the cache or went there:
        the provider's own field of that name is only the rest."""
        new, cached, written, output = (self._told.get(name, 0) for name in _COUNTS)
        return {
            "input_tokens": new + cached + written,
            "cached_tokens": cached,
            "written_tokens": written,
            "output_tokens": output,
            "thinking_tokens": self._told.get("thinking_tokens", 0),
        }

    def kept(self, content: list[dict]) -> dict | None:
        """For the record: the provider's blocks, and which of the calls in `content` (what the
        client made of this reply) is which of theirs. None when that cannot be told."""
        items, whole = [], True
        blocks = [block for _, block in sorted(self._blocks.items())]
        for block in blocks:
            item = block.item()
            if block.kind in ("thinking", "redacted_thinking"):
                whole = whole and item is not None
                item = item if whole else None
            if item is not None:
                items.append(item)
        ours = [b["id"] for b in content if b["type"] == "tool_use"]
        calls = [block for block in blocks if block.kind == "tool_use"]
        for theirs in (calls, [block for block in calls if block.whole()], []):
            if len(theirs) == len(ours):
                pairs = zip(ours, (block.start["id"] for block in theirs), strict=True)
                return {"form": FORM, "items": items, "calls": dict(pairs)}
        return None



    def _event(self, data: bytes) -> list[dict]:
        try:
            event = json.loads(data)
        except (ValueError, RecursionError):
            raise _broken() from None
        if not isinstance(event, dict):
            raise _broken()
        kind = _field(event, "type", str)
        if kind == "error":
            error = event.get("error")
            named = error.get("type") if isinstance(error, dict) else None

            raise failure(_STATUS.get(_name(named), _SERVER_ERROR), {}, event)
        reads = {
            "message_start": self._message_start,
            "content_block_start": self._block_start,
            "content_block_delta": self._block_delta,
            "content_block_stop": self._block_stop,
            "message_delta": self._message_delta,
            "message_stop": self._message_stop,
        }.get(kind)
        if reads is None:
            return []
        if self._started == (kind == "message_start"):
            raise _broken()
        return reads(event)

    def _message_start(self, event: dict) -> list[dict]:
        message = _field(event, "message", dict)
        self._started = True
        self.id, self.model = (str(message.get(name) or "") for name in ("id", "model"))
        self._count(message.get("usage"))
        return []

    def _count(self, usage: object) -> None:
        """The counts of a later event are not added: each is the whole so far."""
        if usage is None:
            return
        if not isinstance(usage, dict):
            raise _broken()
        details = usage.get("output_tokens_details") or {}
        if not isinstance(details, dict):
            raise _broken()
        for name in (*_COUNTS, "thinking_tokens"):
            holder = details if name == "thinking_tokens" else usage
            if holder.get(name) is not None:
                count = _field(holder, name, int)
                if not 0 <= count <= MAX_STORED_INTEGER:
                    raise _broken()
                self._told[name] = count

    def _block(self, event: dict) -> _Block:
        block = self._blocks.get(_field(event, "index", int))
        if block is None or not block.open:
            raise _broken()
        return block

    def _block_start(self, event: dict) -> list[dict]:
        index, start = _field(event, "index", int), _field(event, "content_block", dict)
        if index in self._blocks:
            raise _broken()
        kind = _field(start, "type", str)
        if kind != "tool_use":
            block = self._blocks[index] = _Block(start, None)
            first = start.get(kind) if kind in ("text", "thinking") else None
            return self._says(block, first) if isinstance(first, str) else []
        if not _field(start, "id", str) or not _field(start, "name", str):
            raise _broken()
        number = sum(block.call is not None for block in self._blocks.values())
        self._blocks[index] = _Block(start, number)
        return self._calls(number, {"name": start["name"], "arguments": ""}, id=start["id"])

    def _block_delta(self, event: dict) -> list[dict]:
        block, delta = self._block(event), _field(event, "delta", dict)
        kind = delta.get("type")
        if kind == "signature_delta":
            block.signature = _field(delta, "signature", str)
        elif kind == "input_json_delta" and block.call is not None:
            if piece := _field(delta, "partial_json", str):
                block.pieces.append(piece)
                return self._calls(block.call, {"arguments": piece})
        elif kind == f"{block.kind}_delta" and block.kind in ("text", "thinking"):
            return self._says(block, _field(delta, block.kind, str))
        return []

    def _block_stop(self, event: dict) -> list[dict]:
        block = self._block(event)
        block.open = False
        if block.call is None or block.pieces:
            return []
        return self._calls(block.call, {"arguments": block.arguments()})

    def _message_delta(self, event: dict) -> list[dict]:
        delta = _field(event, "delta", dict)
        self._count(event.get("usage"))
        self._stop = delta.get("stop_reason") or self._stop
        if self._stop == "refusal":
            details = delta.get("stop_details")
            category = details.get("category") if isinstance(details, dict) else None
            raise Failure(DECLINED, DECLINED, _name(category))
        return []

    def _message_stop(self, _event: dict) -> list[dict]:
        if not isinstance(self._stop, str):
            raise _broken()
        self._done = True
        usage = self.usage
        counts = {
            "prompt_tokens": usage["input_tokens"],
            "completion_tokens": usage["output_tokens"],
            "prompt_tokens_details": {"cached_tokens": usage["cached_tokens"]},
        }
        finish = _FINISH.get(self._stop, self._stop)
        return [
            {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
            {"choices": [], "usage": counts},
            {DONE: True},
        ]



    def _says(self, block: _Block, text: str) -> list[dict]:
        """An empty line between two blocks, for the archive and the page alone."""
        if not text:
            return []
        block.pieces.append(text)
        before = self._said.get(block.kind)
        self._said[block.kind] = block
        shown = text if before in (None, block) else "\n\n" + text
        name = "content" if block.kind == "text" else "reasoning_content"
        return [{"choices": [{"index": 0, "delta": {name: shown}}]}]

    @staticmethod
    def _calls(number: int, function: dict, **more) -> list[dict]:
        call = {"index": number, "function": function, **more}
        return [{"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]}]
