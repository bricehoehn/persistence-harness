"""Chat Completions as each provider writes them. Pure code like the other two forms
(cloud_responses.py, cloud_messages.py): no connection, no key, no price. Written from the
providers' own pages of December 2026, never tried:

    OpenRouter  https://openrouter.ai/docs/guides/best-practices/reasoning-tokens, /prompt-caching,
                /docs/guides/features/plugins and /message-transforms, /docs/api/reference
    DeepSeek    https://api-docs.deepseek.com/guides/thinking_mode, /api/create-chat-completion
    Google      https://aistudio.google.com/docs/openai, and for the signatures
                https://docs.cloud.google.com/gemini-enterprise-agent-platform
                /models/thought-signatures
    xAI         https://docs.grok.com/developers/rest-api-reference/inference/chat-completions.md
    Mistral     https://docs.mistral.ai/api/endpoint/chat, /inference/conversations/reasoning

Not said there, so read in more than one way or on the safe side here: how Google marks a summary of
its thinking in this form; that Mistral refuses a user's message right behind a tool's result, and
an id of a call that is not nine letters or digits; whether completion_tokens has the thinking in
it.

Raw: nothing is added to what the model reads. OpenRouter is told to leave out nothing of a long
context and to search nothing, whatever stands in the user's settings there."""

import hashlib
from dataclasses import dataclass, field

from . import wake
from .local_client import _unwritable, _whole, to_openai_messages
from .model import KEPT, ModelUnavailable
from .toolcheck import as_openai

FORM = "chat"
CONTENT, DETAILS, PARTS, EXTRA = "reasoning_content", "reasoning_details", "parts", "extra_content"
_TICKS = 10_000_000_000
_SHORT_ID = 9


@dataclass(frozen=True)
class Ways:
    """Where a provider differs. `back`: what of the thinking has to go back with later requests."""

    back: str = ""
    length: str = "max_tokens"
    asks_for_usage: bool = True
    same_place: str = ""
    effort: str = "reasoning_effort"
    cost: str = ""
    lines_in_results: bool = False
    short_ids: bool = False
    clock_in_turn: bool = False
    as_recorded: bool = True
    more: dict = field(default_factory=dict)


WAYS = {
    "openrouter": Ways(
        back=DETAILS,
        same_place="session_id",
        effort="reasoning",
        cost="cost",
        more={
            "plugins": [
                {"id": "context-compression", "enabled": False},
                {"id": "web", "enabled": False},
            ]
        },
    ),
    "deepseek": Ways(back=CONTENT),
    "google": Ways(back=EXTRA, effort="thinking_level", clock_in_turn=True),
    "xai": Ways(
        length="max_completion_tokens", same_place="prompt_cache_key", cost="cost_in_usd_ticks"
    ),
    "mistral": Ways(
        back=PARTS,
        asks_for_usage=False,
        same_place="prompt_cache_key",
        lines_in_results=True,
        clock_in_turn=True,
        short_ids=True,
    ),
}


def ways(provider: str, found: dict) -> Ways:
    """A server at an address of the user's own is an engine as one on this PC is: the marks of its
    model are made harmless in the text, and only what its test found is sent back."""
    return WAYS.get(provider) or Ways(back=found.get("back", ""), as_recorded=False)





def request(
    how: Ways,
    *,
    model: str,
    system: list[dict],
    messages: list[dict],
    tools: list[dict],
    max_tokens: int,
    tool_choice: str | None = None,
    effort: str | None = None,
    sampler: dict | None = None,
    place: str = "",
    line_role: str = "user",
    defused=None,
) -> dict:
    """`place`: a fixed name without meaning for `Ways.same_place`."""
    body = {"model": model, how.length: max_tokens, "stream": True}
    if how.asks_for_usage:
        body["stream_options"] = {"include_usage": True}
    body["messages"] = _messages(how, system, messages, line_role, defused)
    if tools:
        body["tools"] = [as_openai(tool) for tool in tools]
        if tool_choice:
            body["tool_choice"] = tool_choice
    body |= sampler or {}
    if how.same_place and place:
        body[how.same_place] = place
    if how.back == EXTRA:
        thinking = {"include_thoughts": True, **({how.effort: effort} if effort else {})}
        body["extra_body"] = {"google": {"thinking_config": thinking}}
    elif effort:
        body[how.effort] = {"effort": effort} if how.effort == "reasoning" else effort
    if how.back == DETAILS and "anthropic/" in model:
        body["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
    return body | how.more


def _messages(how: Ways, system, messages, line_role, defused) -> list[dict]:
    replies = (m["content"] for m in messages if m["role"] == "assistant")
    ids: dict[str, str] = {}
    out: list[dict] = []
    for sent in to_openai_messages(
        system,
        messages,
        keep_thinking=how.back == CONTENT,
        line_role=line_role,
        defused=defused,
        as_recorded=how.as_recorded,
    ):
        if line_role == "events" and how.clock_in_turn and out and sent["role"] == "system":
            # Keep a single initial system message on these connections.
            sent = {"role": "user", "content": wake.mark_event(sent["content"])}
        if sent["role"] == "assistant":
            _as_it_came(how, sent, next(replies), ids)
            if not (sent["content"] or sent.keys() - {"role", "content"}):
                continue
        elif sent["role"] == "tool":
            own = sent["tool_call_id"]
            sent["tool_call_id"] = ids.get(own, own)
        elif how.lines_in_results and out and out[-1]["role"] == "tool":
            # The message heading stays with the text, including when read_mail
            # returned the heading and the body as separate parts.
            out[-1]["content"] = _together(out[-1]["content"], sent["content"])
            continue
        out.append(sent)
    return out


def _as_it_came(how: Ways, sent: dict, content: list[dict], ids: dict[str, str]) -> None:
    """The provider's own names of the calls, their arguments as they were written, and what else
    has to go back."""
    kept = next((b for b in content if b["type"] == KEPT and b["form"] == FORM), {})
    for call in sent.get("tool_calls", []):
        came, own = kept.get("calls", {}).get(call["id"], {}), call["id"]
        if how.short_ids and not came:
            came = {"id": hashlib.sha256(own.encode()).hexdigest()[:_SHORT_ID]}
        call["id"] = ids[own] = came.get("id", own)
        call["function"]["arguments"] = came.get("arguments", call["function"]["arguments"])
        if EXTRA in came:
            call[EXTRA] = came[EXTRA]
    sent |= kept.get("message", {})


def _together(result, more):
    if isinstance(result, str) and isinstance(more, str):
        return f"{result}\n\n{more}"
    parts = [[{"type": "text", "text": x}] if isinstance(x, str) else x for x in (result, more)]
    return parts[0] + parts[1]




_FINISH = {"model_length": "length"}
_BROKEN = {"error", "aborted", "insufficient_system_resource"}
_WHOLE = ("stop", "tool_calls")


class Reply:
    """One reply: `adapt` makes each chunk the plain one that the client reads, and remembers what
    has to go back. `use`: the provider's own counts, as the last chunk with some had them."""

    def __init__(self, how: Ways, *, known: bool):
        """`known`: a provider of this list, whose fields are read by name."""
        self.how, self.known = how, known
        self.use: dict = {}
        self._calls: list[dict] = []
        self._at: dict[int, int] = {}
        self._message: dict = {}
        self._details: list[dict] = []
        self._parts: list[dict] = []
        self._thought = self._tagged = self._said = False
        self._finish = ""

    def adapt(self, chunk: dict) -> dict:
        try:
            return self._adapted(chunk)
        except (AttributeError, TypeError, KeyError, IndexError):
            raise ModelUnavailable("the reply stream could not be read") from None

    def _adapted(self, chunk: dict) -> dict:
        if isinstance(chunk.get("usage"), dict):
            self.use = chunk["usage"]
        choices = []
        for choice in chunk.get("choices") or []:
            delta = dict(choice.get("delta") or {})
            if self.known:
                self._thinking(delta)
            if delta.get("tool_calls"):
                delta["tool_calls"] = [self._call(call) for call in delta["tool_calls"]]
            finish = choice.get("finish_reason")
            choices.append(choice | {"delta": delta, "finish_reason": self._end(finish)})
        return chunk | {"choices": choices}

    def _end(self, finish: str | None) -> str | None:
        if not finish:
            return None
        if finish in _BROKEN:
            raise ModelUnavailable("the provider ended the reply before its end")
        finish = _FINISH.get(finish, finish)
        self._finish = "tool_calls" if finish == "stop" and self._calls else finish
        return self._finish



    def _thinking(self, delta: dict) -> None:
        extra = delta.pop(EXTRA, None) or {}
        if isinstance(delta.get("content"), list):
            self._split(delta)
        elif delta.get("content") and self._parts:
            self._add(self._parts, "text", delta["content"])
        if isinstance(delta.get("reasoning"), str):
            delta.setdefault(CONTENT, delta["reasoning"])
        for piece in delta.get(DETAILS) or []:
            self._detail(piece)
        if self.how.back != EXTRA:
            return
        self._summary(delta, extra.get("google") or {})
        if signed := {n: v for n, v in (extra.get("google") or {}).items() if n != "thought"}:
            self._message[EXTRA] = {"google": signed}

    def _summary(self, delta: dict, google: dict) -> None:
        """Google marks it beside the text, or around it with <thought> and </thought>."""
        text = delta.get("content") or ""
        if not text:
            return
        begins = text.startswith("<thought>") and not (self._thought or self._said)
        self._said = True
        if begins:
            text, self._thought, self._tagged = text.removeprefix("<thought>"), True, True
        elif google.get("thought") is True:
            self._thought = True
        elif not self._tagged:
            return
        thinking, closed, said = text.partition("</thought>")
        if closed:
            self._tagged = False
        delta |= {CONTENT: thinking, "content": said}

    def _split(self, delta: dict) -> None:
        """Mistral's parts: each is thinking, made of parts itself, or text."""
        thinking, said = "", ""
        for part in delta["content"]:
            if part["type"] == "thinking":
                last = self._add(self._parts, "thinking", [])
                last |= {name: part[name] for name in ("closed", "signature") if part.get(name)}
                for inner in part["thinking"]:
                    if inner["type"] == "text":
                        thinking += inner["text"]
                        self._add(last["thinking"], "text", inner["text"])
                    else:
                        last["thinking"].append(inner)
            elif part["type"] == "text":
                said += part["text"]
                self._add(self._parts, "text", part["text"])
            else:
                self._parts.append(part)
        delta |= {CONTENT: thinking, "content": said}

    @staticmethod
    def _add(parts: list[dict], kind: str, value) -> dict:
        if parts and parts[-1]["type"] == kind:
            parts[-1][kind] += value
        else:
            parts.append({"type": kind, kind: value})
        return parts[-1]

    def _detail(self, piece: dict) -> None:
        """The pieces of one block come with the same number and kind, its signature last."""
        last, names = self._details[-1] if self._details else {}, ("type", "index", "id")
        text = {"reasoning.text": "text", "reasoning.summary": "summary"}.get(piece["type"])
        same = all(piece.get(n) == last.get(n) or (n == "id" and not piece.get(n)) for n in names)
        if text is None or not same:
            self._details.append(dict(piece))
            return
        more = {name: value for name, value in piece.items() if value is not None}
        self._details[-1] = last | more | {text: (last.get(text) or "") + (piece.get(text) or "")}



    def _call(self, call: dict) -> dict:
        """With a number of its own, whether the provider gives none or the same one to several. A
        piece with a name begins a call, one without goes on with the last of its number."""
        function, key = call.get("function") or {}, call.get("id") or None
        name, given = function.get("name"), call.get("index")
        at = self._at.get(given)
        if name and at is not None and (given is None or (key and self._calls[at]["id"] != key)):
            at = None
        if at is None:
            known = [n for n, one in enumerate(self._calls) if key and one["id"] == key]
            begins = name or not self._calls
            at = known[0] if known else len(self._calls) if begins else len(self._calls) - 1
        if at == len(self._calls):
            self._calls.append({"id": key, "name": "", "arguments": ""})
        self._at[given], mine = at, self._calls[at]
        mine["name"] += name or ""
        mine["arguments"] += function.get("arguments") or ""
        if self.known and call.get(EXTRA):
            mine[EXTRA] = call[EXTRA]
        plain = {name: value for name, value in call.items() if name not in ("id", EXTRA)}
        return plain | {"index": at, **({"id": mine["id"]} if mine["id"] else {})}

    def kept(self, content: list[dict], *, stopped: bool) -> dict | None:
        """The block to save behind the reply's own blocks. `content` has the calls taken up."""
        uses = [b for b in content if b["type"] == "tool_use"]
        calls = self._calls
        if len(uses) != len(calls):
            calls = [one for one in calls if _whole(one)]
        names = {}
        if len(uses) == len(calls):
            for use, call in zip(uses, calls, strict=True):
                came = {name: call[name] for name in ("id", EXTRA) if call.get(name)}
                if _whole(call) and not _unwritable(call["arguments"]):
                    came["arguments"] = call["arguments"]
                names[use["id"]] = came
        message = dict(self._message)
        if self._details and self._finish in _WHOLE and not stopped:
            message[DETAILS] = self._details
        if any(part["type"] != "text" for part in self._parts):
            message["content"] = self._parts
        if not names and not message:
            return None
        return {"type": KEPT, "form": FORM, "calls": names, "message": message}





def _count(holder: dict, name: str) -> int | None:
    value = holder.get(name)
    return value if type(value) is int and value >= 0 else None


def used(use: dict, how: Ways) -> dict | None:
    """The counts in one way. None where one is missing or they contradict each other: nobody then
    knows what the reply cost. Some leave the thinking out of completion_tokens, so what the total
    has more than its two parts is counted as written, the dearer way."""
    given, output = _count(use, "prompt_tokens"), _count(use, "completion_tokens")
    if not given or output is None:
        return None
    details = use.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    thought = use.get("completion_tokens_details")
    thought = _count(thought, "reasoning_tokens") if isinstance(thought, dict) else None
    total = _count(use, "total_tokens")
    if total is None:
        output += thought or 0
    elif total < given + output:
        return None
    else:
        output = total - given
    cached = _count(details, "cached_tokens") or 0
    if cached > given or (thought or 0) > output:
        return None
    counts = {
        "input_tokens": given,
        "output_tokens": output,
        "cached_tokens": cached,
        "written_tokens": _count(details, "cache_write_tokens"),
    }
    if (told := _told_cost(use, how)) is not None:
        counts["told_cost"] = told
    return counts


def _told_cost(use: dict, how: Ways) -> float | None:
    """In dollars, where the provider itself says it. OpenRouter's is only its own fee where the
    user's key at another provider pays for the rest."""
    told = use.get(how.cost) if how.cost else None
    if type(told) not in (int, float) or not 0 <= told < _TICKS * 1_000_000:
        return None
    if how.cost == "cost_in_usd_ticks":
        return told / _TICKS
    if use.get("is_byok") is True:
        there = use.get("cost_details")
        there = there.get("upstream_inference_cost") if isinstance(there, dict) else None
        return told + there if type(there) in (int, float) and there >= 0 else None
    return float(told)
