"""The OpenAI Responses form of a cloud model. Pure code: it opens no connection and no file but the
pictures of the messages, and knows no key and no price. Written from OpenAI's public pages of
December 2026 (https://developers.openai.com/api/docs, /api/reference and /siwc), never tried.

How the client uses it, for each request:

    form = Form(plan=False, effort="high", ...)  # from what the test of the connection found
    body = form.request(model=, system=, messages=, tools=, max_tokens=)
    # POST {address}/responses. Any status but 200, with the page read as JSON, or None:
    raise refused(status, headers, page)
    reply = Reply()
    reply.chunks(response.iter_bytes(), heard)  # in place of local_client._events
    block = reply.kept(content)  # content: the blocks of the finished reply
    # `block`, if any, is saved behind the blocks of that message. request() finds it there.
    reply.usage, reply.facts

`chunks` is read one at a time: what a stop leaves unread is not in `kept` either. A Failure says
in `kind` which of the four it is. After a stop of our own the client looks at that stop first,
because the cut stream then fails too.

Two ways in, one code. `plan` is Sign in with ChatGPT for open source, locally hosted apps. It
takes no reply length and no sampling values, and tools only as an item of the input or in a
namespace. The item adds no words. A namespace needs a name and a description, both shown to the
model, so it is used only where `namespace` gives them.

Raw: the model gets our system text as the first developer message, our messages and our tools,
and the tools' schemas are not rewritten (`strict` false). OpenAI's pages speak of a hidden system
text of its own before all of it, without its words and without a switch for it. They do not say
whether it is another one with `plan`.

The beginning is reused by itself as long as system text, tools, effort and all earlier messages
stay the same. From GPT-6.2 a changed beginning also makes the provider leave out the earlier
thinking (`facts["removed"]`). The system text is not sent as `instructions`: newer models put
those behind the input, where they are paid in full each time."""

import json
import math
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC
from email.utils import parsedate_to_datetime

from .local_client import DONE, _whole, to_openai_messages
from .model import KEPT
from .toolcheck import as_openai

FORM = "responses"
PATH = "/responses"
LEAST_OUTPUT = 16



WAIT, OWNER, REFUSED, DECLINED = "wait", "owner", "refused", "declined"

KEY, ACCESS, CREDIT, PLAN, GONE = "key", "access", "credit", "plan", "gone"
BROKEN = "broken"

_CREDIT = {
    *("insufficient_quota", "billing_not_active", "billing_hard_limit_reached"),
    *("credit_balance_exhausted", "organization_usage_limit_exceeded"),
    *("organization_spend_limit_exceeded", "project_spend_limit_exceeded"),
    "api_key_spend_limit_exceeded",
}
_OWNERS = {
    **dict.fromkeys(_CREDIT, CREDIT),
    "subscription_sharing_usage_limit_exceeded": PLAN,
    "subscription_sharing_user_not_eligible": ACCESS,
    "chatpass_v2_scope_not_authorized": ACCESS,
    "chatpass_v2_invalid_authorization_context": ACCESS,
    "subscription_sharing_invalid_user": KEY,
    "invalid_api_key": KEY,
    "subscription_sharing_route_not_supported": GONE,
    "model_not_found": GONE,
}
_BY_STATUS = {401: KEY, 402: CREDIT, 403: ACCESS, 404: GONE, 410: GONE}
_PASSING = {408, 409, 425, 429}
_POLICY = ("_policy", "_policy_violation")

_REQUEST = re.compile(
    r"invalid_|unsupported_|.*image|context_length_exceeded|data_residency_mismatch"
    r"|subscription_sharing_unsupported_capability"
)
_NAME = re.compile(r"[A-Za-z0-9_.:/\[\]-]{1,100}")
_LONGEST_WAIT = 7 * 86_400
_BAD_REQUEST, _SERVER_ERROR = 400, 500


class Failure(Exception):
    """No reply, or none to its end. The text has no word of the provider's, which can repeat what
    was sent. `code`, `param` and `request` are its names for the error, the field and the request.
    `again`: False where the provider asks not to send the same request again."""

    param = request = ""
    wait_seconds = 0
    again = True
    usage: dict | None = None

    def __init__(self, kind: str, why: str = "", code: str = ""):
        super().__init__(f"No reply: {kind}" + "".join(f", {x}" for x in (why, code) if x))
        self.kind, self.why, self.code = kind, why, code


def _name(value: object) -> str:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else ""


def _by_code(names: list[str]) -> tuple[str, str] | None:
    """(kind, why) where the code alone says it."""
    for name in names:
        if name.endswith(_POLICY):
            return DECLINED, ""
        if name in _OWNERS:
            return OWNER, _OWNERS[name]
    return None


def _wait(given: dict[str, str], now: float) -> int:
    """The seconds the provider names: retry-after-ms, else retry-after as a number or a date."""
    for name, unit in (("retry-after-ms", 1000), ("retry-after", 1)):
        said = given.get(name, "").strip()
        try:
            if re.fullmatch(r"[0-9]+(\.[0-9]+)?", said, re.A):
                seconds = float(said) / unit
            elif said and unit == 1:
                until = parsedate_to_datetime(said)
                seconds = until.replace(tzinfo=until.tzinfo or UTC).timestamp() - now
            else:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        return math.ceil(min(max(seconds, 0), _LONGEST_WAIT))
    return 0


def refused(status: int, headers: Mapping[str, str], told: object) -> Failure:
    """An answer other than 200. `told` can also be {"detail": ...}, which has no code."""
    error = told.get("error") if isinstance(told, dict) else None
    error = error if isinstance(error, dict) else {}
    code = _name(error.get("code"))
    given = {name.lower(): value for name, value in headers.items()}
    kind, why = REFUSED, ""
    if found := _by_code([code, _name(error.get("type"))]):
        kind, why = found
    elif status in _BY_STATUS:
        kind, why = OWNER, _BY_STATUS[status]
    elif status in _PASSING or status >= _SERVER_ERROR:
        kind = WAIT
    elif status < _BAD_REQUEST:
        kind, why = OWNER, GONE
    failure = Failure(kind, why, code)
    failure.param = _name(error.get("param"))
    failure.request = _name(given.get("x-request-id"))
    failure.wait_seconds = _wait(given, time.time())
    failure.again = kind == WAIT and given.get("x-should-retry", "").strip().lower() != "false"
    return failure


def _failed(error: object) -> Failure:
    """An error in the middle of a stream. Only a code can come with it, no status."""
    error = error if isinstance(error, dict) else {}
    code = _name(error.get("code"))
    found = _by_code([code, _name(error.get("type"))])
    if not found:
        found = (REFUSED, "") if _REQUEST.match(code) else (WAIT, BROKEN)
    failure = Failure(*found, code)
    failure.param = _name(error.get("param"))
    failure.again = failure.kind == WAIT
    return failure





@dataclass(frozen=True)
class Form:
    plan: bool = False
    effort: str | None = None
    summary: bool = True
    pictures: bool = True
    sampler: dict = field(default_factory=dict)
    cache_minimum: str | None = None
    cache_key: str | None = None
    namespace: tuple[str, str] | None = None
    line_role: str = "user"

    def request(
        self,
        *,
        model: str,
        system: list[dict],
        messages: list[dict],
        tools: list[dict],
        max_tokens: int,
        tool_choice: str | None = None,
    ) -> dict:
        """`tool_choice` "none" for a context's last reply: the tools stay, so that the beginning
        does. With `plan` nothing bounds the reply, `max_tokens` is not sent."""
        given = [_tool(tool) for tool in tools]
        items = _input(system, messages, self.line_role)
        body = {"model": model, "store": False, "stream": True, "input": items}
        if given and not self.plan:
            body["tools"] = given
        elif given and self.namespace:
            name, words = self.namespace
            group = {"type": "namespace", "name": name, "description": words, "tools": given}
            body["tools"] = [group]
        elif given:
            items.insert(0, {"type": "additional_tools", "role": "developer", "tools": given})
        if given and tool_choice:
            body["tool_choice"] = tool_choice
        if not self.plan:
            body["max_output_tokens"] = max(max_tokens, LEAST_OUTPUT)

            body["service_tier"] = "default"
            body |= self.sampler
        thinking = {"effort": self.effort, "summary": "auto" if self.summary else None}
        if thinking := {name: value for name, value in thinking.items() if value}:
            body["reasoning"] = thinking
        if self.pictures and not self.plan:
            body["image"] = {"context_compression": "disabled"}
        if self.cache_minimum:
            body["prompt_cache_options"] = {"ttl": self.cache_minimum}
        if self.cache_key:
            body["prompt_cache_key"] = self.cache_key
        return body


def _tool(definition: dict) -> dict:

    return {"type": "function", **as_openai(definition)["function"], "strict": False}


def _message(role: str, content: object) -> dict:
    """The picture parts stay in their place among the text parts."""
    parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
    return {
        "type": "message",
        "role": "developer" if role == "system" else role,
        "content": [
            {"type": "input_text", "text": part["text"]}
            if part["type"] == "text"
            else {"type": "input_image", "image_url": part["image_url"]["url"]}
            for part in parts
        ],
    }


def _input(system: list[dict], messages: list[dict], line_role: str) -> list[dict]:
    """The one place that decides the roles of the harness's lines is to_openai_messages. Here its
    messages become items, and a reply that was kept takes the place of its plain text."""
    replies = (m["content"] for m in messages if m["role"] == "assistant")
    call_ids: dict[str, str] = {}
    items: list[dict] = []
    plain = to_openai_messages(
        system, messages, keep_thinking=False, line_role=line_role, as_recorded=True
    )
    for sent in plain:
        if sent["role"] == "assistant":
            kept = next((b for b in next(replies) if b["type"] == KEPT and b["form"] == FORM), None)
            if kept:
                items += kept["items"]
                call_ids |= kept["calls"]
            else:
                items += _own_reply(sent)
        elif sent["role"] == "tool":
            key = sent["tool_call_id"]
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": call_ids.get(key, key),
                    "output": sent["content"],
                }
            )
        elif sent["content"]:
            items.append(_message(sent["role"], sent["content"]))
    return items


def _own_text(text: str) -> dict:
    return {"type": "message", "role": "assistant", "content": text}


def _own_call(call_id: str, name: str, arguments: str) -> dict:
    return {"type": "function_call", "call_id": call_id, "name": name, "arguments": arguments}


def _own_reply(sent: dict) -> list[dict]:
    """A reply of which nothing was kept, from the harness's record."""
    items = [_own_text(sent["content"])] if sent["content"] else []
    for call in sent.get("tool_calls", []):
        items.append(_own_call(call["id"], call["function"]["name"], call["function"]["arguments"]))
    return items





@dataclass
class _Item:
    """One of the provider's output items as it comes in."""

    added: dict
    done: dict | None = None
    parts: dict[tuple[str, int], str] = field(default_factory=dict)
    arguments: str = ""

    @property
    def is_call(self) -> bool:
        return self.added["type"] == "function_call"


def _get(obj: object, name: str, kind: type):
    value = obj.get(name) if isinstance(obj, dict) else None
    if type(value) is not kind:
        raise Failure(WAIT, BROKEN)
    return value


def _lines(pieces: Iterable[bytes], heard: Callable[[], None]) -> Iterator[bytes]:
    """Whole lines, however the pieces were cut."""
    held: list[bytes] = []
    for piece in pieces:
        heard()
        held.append(piece)
        if b"\n" not in piece and b"\r" not in piece:
            continue
        lines = b"".join(held).splitlines(keepends=True)

        held = [] if lines[-1].endswith(b"\n") else [lines.pop()]
        for line in lines:
            yield line.rstrip(b"\r\n")


def _events(pieces: Iterable[bytes], heard: Callable[[], None]) -> Iterator[dict]:
    data: list[bytes] = []
    for line in _lines(pieces, heard):
        if line.startswith(b"data:"):
            data.append(line[5:].removeprefix(b" "))
        elif not line and data:
            try:
                event = json.loads(b"\n".join(data))
            except (ValueError, RecursionError):
                raise Failure(WAIT, BROKEN) from None
            data = []
            _get(event, "type", str)
            yield event


def _delta(name: str, value: object) -> dict:
    return {"choices": [{"delta": {name: value}}]}



_TEXTS = {
    "response.output_text.delta": ("content", "content_index", "content"),
    "response.refusal.delta": ("content", "content_index", "content"),
    "response.reasoning_summary_text.delta": ("reasoning_content", "summary_index", "summary"),
    "response.reasoning_text.delta": ("reasoning_content", "content_index", "content"),
}
_ENDS = {"response.completed", "response.incomplete", "response.failed"}
_CUT = {"max_output_tokens": "length", "content_filter": "content_filter"}


class Reply:
    """One reply. After `chunks`: `usage` (None where the provider reported none, so its cost is not
    known) and `facts`, what the provider says of the reply: its id, the model, the service tier,
    how far back thinking was read, and why earlier thinking was left out."""

    def __init__(self):
        self.usage: dict | None = None
        self.facts: dict = {}
        self._items: dict[int, _Item] = {}
        self._calls: list[_Item] = []
        self._whole = False
        self._last: dict[str, tuple] = {}

    def chunks(
        self, pieces: Iterable[bytes], heard: Callable[[], None] = lambda: None
    ) -> Iterator[dict]:
        """Chat Completions chunks, then {DONE: True}. A refusal in the model's words is text."""
        for event in _events(pieces, heard):
            kind = event["type"]
            if kind == "error":
                raise _failed(event["error"] if isinstance(event.get("error"), dict) else event)
            if kind in _ENDS:
                yield from self._end(kind, _get(event, "response", dict))
                yield {DONE: True}
                return
            if kind == "response.output_item.added":
                yield from self._added(event)
            elif kind == "response.output_item.done":
                yield from self._finished(event)
            elif kind == "response.function_call_arguments.delta":
                item, piece = self._item(event), _get(event, "delta", str)
                if not item.is_call:
                    raise Failure(WAIT, BROKEN)
                yield self._argued(item, piece)
            elif kind in _TEXTS:
                stream, number, part = _TEXTS[kind]
                at = (part, _get(event, number, int))
                yield self._said(self._item(event), stream, at, _get(event, "delta", str))
        raise Failure(WAIT, BROKEN)

    def _item(self, event: dict) -> _Item:
        item = self._items.get(_get(event, "output_index", int))
        if item is None or item.done is not None:
            raise Failure(WAIT, BROKEN)
        return item

    def _added(self, event: dict) -> Iterator[dict]:
        at, added = _get(event, "output_index", int), _get(event, "item", dict)
        _get(added, "type", str)
        if at in self._items:
            raise Failure(WAIT, BROKEN)
        item = self._items[at] = _Item(added)
        if item.is_call:
            function = {"name": _get(added, "name", str), "arguments": ""}
            call = {"index": len(self._calls), "id": _get(added, "call_id", str)}
            self._calls.append(item)
            yield _delta("tool_calls", [call | {"type": "function", "function": function}])

    def _argued(self, item: _Item, piece: str) -> dict:
        item.arguments += piece
        at = next(n for n, call in enumerate(self._calls) if call is item)
        return _delta("tool_calls", [{"index": at, "function": {"arguments": piece}}])

    def _said(self, item: _Item, stream: str, part: tuple, piece: str) -> dict:
        """With an empty line between two parts, which only the harness's own record joins."""
        here = (id(item), part)
        apart = "\n\n" if piece and self._last.get(stream, here) != here else ""
        if piece:
            self._last[stream] = here
        item.parts[part] = item.parts.get(part, "") + piece
        return _delta(stream, apart + piece)

    def _finished(self, event: dict) -> Iterator[dict]:
        """The whole item. What did not come piece by piece is given now."""
        item, whole = self._item(event), _get(event, "item", dict)
        if whole.get("type") != item.added["type"]:
            raise Failure(WAIT, BROKEN)
        if item.is_call:
            named = all(whole.get(x) == item.added[x] for x in ("name", "call_id"))
            arguments = _get(whole, "arguments", str)
            if not named or not arguments.startswith(item.arguments):
                raise Failure(WAIT, BROKEN)
            if rest := arguments[len(item.arguments) :]:
                yield self._argued(item, rest)
        for part, stream, text in _texts(whole):
            come = item.parts.get(part, "")
            if len(text) > len(come) and text.startswith(come):
                yield self._said(item, stream, part, text[len(come) :])
        item.done = whole

    def _end(self, kind: str, response: dict) -> Iterator[dict]:
        self.usage = _usage(response.get("usage"))
        self.facts = _facts(response)
        if kind == "response.failed":
            failure = _failed(response.get("error"))
            failure.usage = self.usage
            raise failure
        finish = "tool_calls" if self._calls else "stop"
        if kind == "response.incomplete":
            details = response.get("incomplete_details")
            reason = _name(details.get("reason")) if isinstance(details, dict) else ""
            if reason not in _CUT:
                failure = Failure(WAIT, BROKEN, reason)
                failure.usage = self.usage
                raise failure
            finish = _CUT[reason]
        elif any(call.done is None for call in self._calls):
            raise Failure(WAIT, BROKEN)
        else:
            self._whole = True
        yield {"choices": [{"delta": {}, "finish_reason": finish}]}
        if self.usage:
            told = {
                "prompt_tokens": self.usage["input_tokens"],
                "completion_tokens": self.usage["output_tokens"],
                "prompt_tokens_details": {"cached_tokens": self.usage["cached_tokens"]},
            }
            yield {"choices": [], "usage": told}

    def kept(self, content: list[dict]) -> dict | None:
        """The block to save behind the reply's own blocks. `content` has the calls that were taken
        up. A whole reply goes back exactly as it came. In one that was cut, a call or text that
        did not come to its end goes back in the harness's words, a call that was not taken up not
        at all, and thinking only where the item it led to is there as it came."""
        uses = [b for b in content if b["type"] == "tool_use"]
        calls = self._calls
        if len(uses) != len(calls):
            calls = [c for c in calls if _is_whole(c)][: len(uses)]
        if len(uses) != len(calls):
            return None
        taken = {id(call): use for call, use in zip(calls, uses, strict=True)}
        items: list[dict] = []
        follows = self._whole and len(calls) == len(self._calls)
        everything = follows
        for _, item in sorted(self._items.items(), reverse=True):
            if item.is_call and id(item) not in taken:
                continue
            as_it_came = item.done is not None and _storable(item.done)
            if as_it_came and (not item.is_call or everything or _is_whole(item)):
                if item.added["type"] == "reasoning" and not follows:
                    continue
                items.append(item.done)
                follows = True
            elif own := _instead(item, taken.get(id(item))):
                items.append(own)
                follows = everything
        if not items:
            return None
        ids = {use["id"]: call.added["call_id"] for call, use in zip(calls, uses, strict=True)}
        return {"type": KEPT, "form": FORM, "items": items[::-1], "calls": ids}


def _instead(item: _Item, use: dict | None) -> dict | None:
    if use is not None:
        arguments = json.dumps(use["input"], ensure_ascii=False)
        own = _own_call(item.added["call_id"], use["name"], arguments)
        group = item.added.get("namespace")
        return own | ({"namespace": group} if group else {})
    if item.added["type"] != "message":
        return None
    text = "\n\n".join(filter(None, item.parts.values()))
    return _own_text(text.encode("utf-8", "replace").decode("utf-8")) if text else None


def _is_whole(item: _Item) -> bool:
    return _whole({"name": item.added["name"], "arguments": item.arguments})


def _storable(item: dict) -> bool:
    """Not with a lone half of a surrogate pair, which no archive and no request can hold."""
    try:
        json.dumps(item, ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, RecursionError):
        return False
    return True


def _texts(item: dict) -> Iterator[tuple[tuple[str, int], str, str]]:
    stream = {"message": "content", "reasoning": "reasoning_content"}.get(item["type"])
    if stream is None:
        return
    for name in ("summary", "content"):
        parts = item.get(name)
        for n, part in enumerate(parts if isinstance(parts, list) else []):
            text = (part.get("text") or part.get("refusal")) if isinstance(part, dict) else None
            if isinstance(text, str):
                yield (name, n), stream, text


def _count(obj: object, name: str) -> int:
    value = obj.get(name) if isinstance(obj, dict) else None
    return value if type(value) is int and value >= 0 else 0


def _usage(told: object) -> dict | None:
    """input_tokens has the cached and the written ones in it, output_tokens the thinking."""
    if not _count(told, "input_tokens"):
        return None
    details = told.get("input_tokens_details")
    written = details.get("cache_write_tokens_details") if isinstance(details, dict) else None
    return {
        "input_tokens": _count(told, "input_tokens"),
        "output_tokens": _count(told, "output_tokens"),
        "cached_tokens": _count(details, "cached_tokens"),
        "written_tokens": _count(details, "cache_write_tokens"),
        "written_12h_tokens": _count(written, "ttl_12h_tokens"),
        "thinking_tokens": _count(told.get("output_tokens_details"), "reasoning_tokens"),
    }


def _facts(response: dict) -> dict:
    thinking = response.get("reasoning")
    changes = response.get("input_transformations")
    return {
        "id": _name(response.get("id")),
        "model": _name(response.get("model")),
        "service_tier": _name(response.get("service_tier")),
        "thinking_read": _name(thinking.get("context")) if isinstance(thinking, dict) else "",
        "removed": [
            _name(change.get("reason"))
            for change in (changes if isinstance(changes, list) else [])
            if isinstance(change, dict)
        ],
    }
