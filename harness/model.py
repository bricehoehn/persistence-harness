"""The model behind the agent is a setting. The loop only needs this much."""
from __future__ import annotations

import json
from dataclasses import InitVar, dataclass, field
from typing import Callable, Optional, Protocol, Union

THINKING = "thinking"
TEXT = "text"
KEPT = "provider_items"
FOR_MESSAGE = "message"


@dataclass(frozen=True)
class Verdict:
    """What a watcher decided about a reply while it was being written."""
    kind: str
    fact: str = ""
    clean_chars: int = 0
    stream: str = ""




Watch = Callable[[str, str], Optional[Verdict]]


@dataclass
class ModelReply:
    content: list[dict]
    stop_reason: str
    usage: dict

    thinking_closed: Optional[Verdict] = None

    stopped: Optional[Verdict] = None

    backstop: bool = False
    seconds: Optional[float] = None


    unrun: list[str] = field(default_factory=list)

    finished_at_hold: InitVar[bool] = False

    def __post_init__(self, finished_at_hold: bool) -> None:
        self._finished_at_hold = finished_at_hold


class ModelRetired(Exception):
    """The provider no longer serves this model. The loop stops and alerts."""


class ModelFatal(Exception):
    """The request can never succeed as sent (bad key, rejected request). Stop and alert."""


class ModelUnavailable(Exception):
    """A passing failure (network, overload). The loop waits and tries again."""

    wait_seconds = 0
    began = False


class NeedsOwner(Exception):
    """Only the owner can change this (a key, credit, a limit), so the loop asks nothing more until
    he has. `why`: which of them (cloud_failures). The text is for him. `facts`: what tells later
    that it has changed."""

    def __init__(self, why: str, words: str, facts: dict | None = None):
        super().__init__(words)
        self.why, self.facts = why, facts or {}


class ModelDeclined(Exception):
    """The provider ended this reply by its own rules. The same request may still get one."""


class ModelClient(Protocol):
    def create(self, *, model: str, system: list[dict], messages: list[dict],
               tools: list[dict], max_tokens: int, thinking_tokens: Optional[int] = None,
               watch: Optional[Watch] = None) -> ModelReply:
        """One reply. `thinking_tokens` is the most thinking allowed in it."""
        ...

    def count_tokens(self, *, model: str, system: list[dict], messages: list[dict],
                     tools: list[dict]) -> Optional[int]:
        """The exact size of a request, or None if it cannot be counted."""
        ...

    def check(self) -> dict:
        """Make sure the model can be reached and fits the settings; returns the stamp.
        Raises ModelUnavailable or ModelFatal."""
        ...

    def stamp(self) -> dict:
        """What is answering: model file, engine build, settings. Recorded with every reply."""
        ...


def text(t: str) -> dict:
    return {"type": "text", "text": t}


def tool_use(tool_id: str, name: str, **inputs) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": inputs}


def thinking(t: str) -> dict:
    return {"type": "thinking", "thinking": t}


Step = Union[ModelReply, Exception, Callable[[list[dict]], ModelReply]]
PIECE = 40


def _offered_names(step: ModelReply, tools) -> ModelReply:
    """A scripted call of a tool under its earlier name, where the tool list offered gives it
    its new one (naming.TOOLS_RENAMED, a new life): written under the name offered, as a model
    writes the names it is given. Any other call is left as scripted (a name not offered is
    refused, as for the real model)."""
    from .naming import tool
    offered = {t.get("name") for t in tools or ()}
    if not offered:
        return step
    content = []
    for block in step.content:
        if block.get("type") == "tool_use" and block.get("name") not in offered \
                and tool(block.get("name"), True) in offered:
            block = {**block, "name": tool(block["name"], True)}
        content.append(block)
    step.content = content
    return step


@dataclass
class ScriptedModel:
    """A stand-in model that replays a fixed script. For tests of the harness.

    It treats a watcher the way the real server does: thinking that is ended
    from outside is cut there and the rest of the reply still arrives; text
    that is stopped ends the reply. With `can_close_thinking` off, ended
    thinking stops the whole reply instead (a server without that ability)."""
    script: list[Step]
    default_usage: dict = field(default_factory=lambda: {"input_tokens": 1000,
                                                         "output_tokens": 100})
    calls: list[dict] = field(default_factory=list)
    can_close_thinking: bool = True
    stop_line: str = "[thinking was stopped here by the harness]"

    def create(self, *, model, system, messages, tools, max_tokens,
               thinking_tokens: Optional[int] = None,
               watch: Optional[Watch] = None) -> ModelReply:
        self.calls.append({"model": model, "system": system, "messages": messages,
                           "max_tokens": max_tokens, "thinking_tokens": thinking_tokens})
        if not self.script:
            raise RuntimeError("script exhausted")
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            step = step(messages)
        if not step.usage:
            step.usage = dict(self.default_usage)
        return self._watched(_offered_names(step, tools), watch, thinking_tokens)

    def _watched(self, reply: ModelReply, watch: Optional[Watch],
                 thinking_tokens: Optional[int]) -> ModelReply:
        kept: list[dict] = []
        for block in reply.content:
            stream = block["type"]
            each = getattr(watch, "each", None)
            if stream not in (THINKING, TEXT):
                if each is not None and (verdict := each()) is not None:
                    reply.stopped, reply.stop_reason = verdict, "stopped"
                    reply.unrun = [f"{block['name']} {json.dumps(block['input'])[:-1]}"]
                    kept = [b for b in kept if b["type"] != "tool_use"]
                    break
                kept.append(block)
                continue
            whole = block[stream]
            if stream == THINKING and thinking_tokens is not None \
                    and len(whole) > thinking_tokens * 4:
                whole = f"{whole[: thinking_tokens * 4]}\n{self.stop_line}\n"
                reply.backstop = True
            verdict, seen = None, 0
            while watch and seen < len(whole) and verdict is None:
                verdict = watch(stream, whole[seen: seen + PIECE]) or (each() if each else None)
                seen += PIECE
            if verdict is None:
                kept.append({**block, stream: whole})
                continue
            if stream == THINKING and verdict.kind == "circling" and self.can_close_thinking:
                kept.append({**block, stream: f"{whole[:seen]}\n{self.stop_line}\n"})
                reply.thinking_closed = verdict
                reply.backstop = False
                continue
            kept.append({**block, stream: whole[:seen]})
            reply.stopped = verdict
            reply.stop_reason = "stopped"
            break
        reply.content = kept
        return reply

    def count_tokens(self, **_) -> Optional[int]:
        return None

    def check(self) -> dict:
        return self.stamp()

    def stamp(self) -> dict:
        return {"model": "scripted"}


def say(*blocks: dict, usage: Optional[dict] = None, stop: Optional[str] = None) -> ModelReply:
    has_tool = any(b["type"] == "tool_use" for b in blocks)
    return ModelReply(list(blocks), stop or ("tool_use" if has_tool else "end_turn"), usage or {})
