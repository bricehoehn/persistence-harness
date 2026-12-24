"""The shorter view of settled pauses. The messages and archive stay whole."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass

from . import wake
from .model import KEPT
from .text import fmt_ts

_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}"
_ZONE = r" UTC(?:[-+][0-9]{1,2}(?::[0-9]{2})?)?"
_ALARMS = rf"alarms: (?:none set|[1-9][0-9]* set, next due {_TIME}(?::[0-9]{{2}})?{_ZONE})"
_COUNTER = re.compile(r"\ncontext: [0-9][0-9,]* tokens after your last reply(?=\n|$)")


_PLAIN = re.compile(
    rf"\[now\]\ntime: (?P<time>{_TIME}{_ZONE})\ntime since your last reply: "
    r"(?:[0-9]+[sm]|[0-9]+h [0-9]{2}m|[0-9]+d [0-9]+h)"
    rf"(?:\n(?P<alarm>{_ALARMS}))?(?:{_COUNTER.pattern})?"
)
_PAIR = 2

_TICK = 0.05


@dataclass
class Run:
    """A contiguous slice of complete pairs, at positions in the original messages."""

    start: int
    ids: list[str]
    line: str

    @property
    def stop(self) -> int:
        return self.start + _PAIR * len(self.ids)


def _candidates(messages: list[dict]) -> Iterator[tuple[int, dict, str]]:
    for i, reply in enumerate(messages[:-1]):
        answer = messages[i + 1]
        if reply["role"] != "assistant" or answer["role"] != "user":
            continue
        said = [block for block in reply["content"] if block.get("type") != KEPT]
        if len(said) != 1 or len(answer["content"]) != 1:
            continue
        use, result = said[0], answer["content"][0]
        if use.get("type") != "tool_use" or use.get("name") != "pause":
            continue
        if result.keys() != {"type", "tool_use_id", "content"}:
            continue
        if result["type"] == "tool_result" and result["tool_use_id"] == use["id"]:
            yield i, use, result["content"]


def _completed(db: sqlite3.Connection, ctx: int, ids: list[str]) -> dict:
    """Look up only these ids via the primary key, even in a long life.
    A deferred, interrupted, early or refreshed result cannot pass for a plain wait.
    """
    if not ids:
        return {}
    rows = db.execute(
        "SELECT tool_use_id, started_ts, finished_ts, input, json_extract(result,'$.text') "
        "FROM json_each(?) AS p CROSS JOIN tool_runs AS t ON t.tool_use_id=p.value "
        "WHERE context_no=? AND name='pause' AND status='done' AND finished_ts >= started_ts "
        "AND json_valid(extra) AND json_valid(result) "
        "AND json_extract(extra,'$.until') BETWEEN started_ts AND finished_ts + ? "
        "AND NOT json_extract(result,'$.is_error') AND NOT json_extract(result,'$.refused')",
        (json.dumps(ids), ctx, _TICK),
    )
    return {uid: (start, end, args, text) for uid, start, end, args, text in rows}


def runs(db: sqlite3.Connection, ctx: int, messages: list[dict], timezone: str) -> Iterator[Run]:
    """Join only identical pause calls with the same alarm state, in clock order."""
    pairs = list(_candidates(messages))
    completed = _completed(db, ctx, [use["id"] for _, use, _ in pairs])
    ids = []
    key = None
    previous = 0
    first = last = state = ""
    start = 0
    for i, use, text in pairs:
        row = completed.get(use["id"])
        if row is None or not (match := _PLAIN.fullmatch(text)):
            continue
        began, ended, args, original = row
        if original != text or args != json.dumps(use["input"]):
            continue
        alarm = f". {match['alarm']}" if match["alarm"] else ""
        if key != (i, args, alarm) or began < previous:
            if len(ids) >= _PAIR:
                yield Run(start, ids, f"[paused {len(ids):,} times, {first} to {last}{state}]")
            ids = []
            start, first, state = i, fmt_ts(began, timezone), alarm
        ids.append(use["id"])
        last, previous, key = match["time"], ended, (i + _PAIR, args, alarm)
    if len(ids) >= _PAIR:
        yield Run(start, ids, f"[paused {len(ids):,} times, {first} to {last}{state}]")


def _without_counter(body: str, pending: bool) -> str:
    """Only the clock's header. Never search a message delivered below it."""
    if wake.CONTEXT_LINE not in body:
        return body
    prefix, found, rest = ("\n" + body).partition("\n" + wake.NOW_LINE)
    if not found or not re.match(rf"time: {_TIME}{_ZONE}\n", rest):
        return body
    header, gap, tail = rest.partition("\n\n")

    if "\nalarms: " not in header:
        if not _PLAIN.fullmatch(wake.NOW_LINE + header):
            return body
    elif pending and not re.search(rf"\n{_ALARMS}\n", header):

        return body
    return (prefix + found + _COUNTER.sub("", header, count=1) + gap + tail)[1:]


def _mask_counters(messages: list[dict]) -> None:
    """Only harness text blocks and answers to pause, never another tool or the reply."""
    pauses = set()
    for message in messages:
        blocks = message["content"]
        if message["role"] == "assistant":
            pauses = {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == "pause"}
            continue
        pending = message is messages[-1]
        for block in blocks:
            if block["type"] == "text":
                block["text"] = _without_counter(block["text"], pending)
            elif block["type"] == "tool_result" and block["tool_use_id"] in pauses:
                block["content"] = _without_counter(block["content"], pending)
        pauses.clear()


def present(db: sqlite3.Connection, ctx: int, messages: list[dict], timezone: str) -> list[dict]:
    """Prepare freshly decoded messages. Always leave the pending pair together,
    including its current time, for alarm and final-result fitting. Extending a
    run changes only its own line and the short tail after it in the cached prefix.
    """
    shown = []
    at = 0
    for run in runs(db, ctx, messages[:-_PAIR], timezone):
        shown.extend(messages[at : run.start])
        shown.append({"role": "user", "content": [{"type": "text", "text": run.line}]})
        at = run.stop
    shown.extend(messages[at:])
    _mask_counters(shown)
    return shown
