"""The live state of a running life, for the owner's window (`ui\\`): one small
JSON file, data_dir/live.json, kept up to date while the life runs. Host side
only: it is never shown to the model and never put in the model's archive.

    {"state": one of STATES, "since": when that state began (unix time),
     "context": N, "context_tokens": N,
     "thinking": the last 4,000 characters of the thinking of the reply being written,
     "answer": the last 4,000 characters of its answer so far,
     "call": the first 300 characters of the tool name being written (state "writing"),
     "call_id": the running tool call's ID, when available,
     "tool": the first 300 characters of the running call ("name {arguments}"),
     "shell_timeout": the timeout before the preview was clipped (0 for the configured default),
     "until": when a pause or wait ends, when known,
     "first_step": true while the harness waits for the model's machine before its first
                   step (state "machine_down"). The window checks the lock and
                   ignores waits that began before a pending start request,
     "reply": the name of the reply being written in live-reply.jsonl (below),
     "updated": when the file was written (unix time)}

Fields that do not apply are left out. Each update replaces the file as a whole.
State changes are written at once. Ordinary reply pieces refresh the preview
at most twice a second. An old preview alone does not establish a stop.
The window checks the life lock separately. A matching open reply can outlast
the preview's freshness, and a held lock alone does not confirm model activity.

Beside it, live-reply.jsonl holds the reply being written, whole, each piece added the moment
it comes (a write at the end of an open file, a few hundredths of a millisecond; nothing is written
again): the first line {"reply": its name, "began": unix time}, then one line for each
piece, ["thinking", "text" or "call", when it came in unix milliseconds, the piece], and
["end", when] once the reply is over ("call": the tool calls as they are written, each
"name {arguments}", a line each). It begins anew with each reply, so it holds one reply only.

Nothing here may delay or break the loop: a write that fails is skipped, and
the first failure goes to the host log."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

STATES = (
    "thinking",
    "writing",
    "tool",
    "processing",
    "waiting",
    "paused",
    "stopped",
    "ended",
    "pc_in_use",
    "model_down",
    "machine_down",
    "starting",
)
LIVE_FILE = "live.json"
REPLY_FILE = "live-reply.jsonl"
TAIL_CHARS = 4_000
MIN_GAP_SECONDS = 0.5
TOOL_CHARS = 300
_replace = os.replace
_monotonic = time.monotonic


def shell_timeout(text: str) -> int | None:
    """None if the preview cannot establish a limit, zero for the default."""
    try:
        args = json.loads(text.partition(" ")[2])
    except (ValueError, RecursionError):
        return None
    if not isinstance(args, dict):
        return None
    timeout = args.get("timeout", 0)
    return timeout if type(timeout) is int and timeout >= 0 else None


def waiting_before_first_step(data_dir: Path) -> Optional[float]:
    """When the harness began waiting for the model's machine before its first step, if
    the live file says it is waiting so; else None. Only true while a harness
    holds the life's lock: the caller checks that."""
    try:
        live = json.loads((Path(data_dir) / LIVE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(live, dict) or live.get("state") != "machine_down" \
            or live.get("first_step") is not True:
        return None
    since = live.get("since")
    return float(since) if isinstance(since, (int, float)) else None


class Live:
    def __init__(self, path: Path, clock: Callable[[], float],
                 context: Callable[[], tuple[Optional[int], Optional[int]]] = lambda: (None, None),
                 log: Callable[[str], None] = lambda text: None):
        self.path = Path(path)
        self.clock = clock
        self.context = context
        self.log = log
        self._state: Optional[str] = None
        self._fields: dict = {}
        self._since = 0.0
        self._thinking = ""
        self._answer = ""
        self._written = 0.0
        self._failed = False
        self._reply: Optional[str] = None
        self._calls = 0
        self._reply_file = None

    def state(self, state: str, **fields) -> None:
        """Enter a state (written at once). `fields`: tool, call_id, until, first_step."""
        try:
            if state != self._state or fields != self._fields:
                if state != self._state or (
                    state == "tool" and fields.get("call_id") != self._fields.get("call_id")
                ):
                    self._since = self.clock()
                self._state, self._fields = state, {k: v for k, v in fields.items()
                                                    if v is not None}
                if state not in ("thinking", "writing"):
                    self._thinking = self._answer = ""
                    self._reply_ends()
                self._write()
        except Exception as e:
            self._failure(e)

    def reply_begins(self) -> None:
        """A request for a reply is sent: what is shown of the last one is cleared."""
        self._thinking = self._answer = ""
        known = self._state == "thinking" and not self._fields
        self._reply_ends()
        self._reply_starts()
        self.state("thinking")
        if known:
            try:
                self._write()
            except Exception as e:
                self._failure(e)

    def piece(self, stream: str, text: str) -> None:
        """A piece of the reply being written ("thinking" or "text")."""
        if self._reply_file is not None:
            self._reply_line(["thinking" if stream == "thinking" else "text",
                              time.time_ns() // 1_000_000, text])
        try:
            if stream == "thinking":
                self._thinking = (self._thinking + text)[-TAIL_CHARS:]
                state = "thinking"
            else:
                self._answer = (self._answer + text)[-TAIL_CHARS:]
                state = "writing"
            if state != self._state or self._fields:
                self._state, self._fields, self._since = state, {}, self.clock()
                self._write()
            elif _monotonic() - self._written >= MIN_GAP_SECONDS:
                self._write()
        except Exception as e:
            self._failure(e)

    def call_piece(self, function: dict) -> None:
        """A piece of a tool call the model is writing, as the server sends it: {"name", "arguments"},
        either may be missing; a name begins a call. (Without it, nothing is heard of a reply for
        as long as the model writes a long call.)"""
        try:
            name, text = str(function.get("name") or ""), str(function.get("arguments") or "")
            if name:
                text = f"{chr(10) if self._calls else ''}{name} {text}"
                self._calls += 1
            if not text:
                return
            if self._reply_file is not None:
                self._reply_line(["call", time.time_ns() // 1_000_000, text])
            if name or self._state != "writing":
                fields = {"call": name[:TOOL_CHARS]} if name else self._fields
                if self._state != "writing":
                    self._since = self.clock()
                self._state, self._fields = "writing", fields
                self._write()
            elif _monotonic() - self._written >= MIN_GAP_SECONDS:
                self._write()
        except Exception as e:
            self._failure(e)



    def _reply_starts(self) -> None:
        now = time.time_ns()
        self._calls = 0
        try:

            self._reply_file = open(self.path.with_name(REPLY_FILE), "wb", buffering=0)
        except OSError as e:
            self._failure(e)
            return
        self._reply = str(now)
        self._reply_line({"reply": self._reply, "began": round(now / 1e9, 3)})

    def _reply_line(self, line) -> None:
        try:

            self._reply_file.write(json.dumps(line).encode("ascii") + b"\n")
        except Exception as e:
            self._reply_closed()
            self._failure(e)

    def _reply_ends(self) -> None:
        if self._reply_file is not None:
            self._reply_line(["end", time.time_ns() // 1_000_000])
        self._reply_closed()

    def _reply_closed(self) -> None:
        f, self._reply_file, self._reply = self._reply_file, None, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def _write(self) -> None:
        ctx, tokens = self.context()
        data = {"state": self._state, "since": round(self._since, 3), "context": ctx,
                "context_tokens": tokens,
                "thinking": self._thinking if self._state in ("thinking", "writing") else None,
                "answer": self._answer if self._state in ("thinking", "writing") else None,
                "reply": self._reply, **self._fields, "updated": round(time.time(), 3)}
        if "tool" in data:
            text = str(data["tool"])
            if text.startswith("shell "):
                data["shell_timeout"] = shell_timeout(text)
            data["tool"] = text[:TOOL_CHARS]
        text = json.dumps({k: v for k, v in data.items() if v not in (None, "")},
                          ensure_ascii=False)
        self._written = _monotonic()
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            _replace(tmp, self.path)
        except PermissionError:
            pass
        except OSError as e:
            self._failure(e)

    def _failure(self, e: Exception) -> None:
        if not self._failed:
            self._failed = True
            try:
                self.log(f"the live state file {self.path} could not be written: "
                         f"{type(e).__name__}: {e}")
            except Exception:
                pass
