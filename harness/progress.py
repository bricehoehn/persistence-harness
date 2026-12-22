"""A progress watchdog on the owner's side (`owner status`): is a life that "runs" doing what it
should? A healthy beat only says the process is alive: a reply that never comes, or a tool call
that never returns, leaves it healthy. So this looks at what the harness itself wrote:

  - the phase and its start, from live.json (live.py: thinking / writing / tool / waiting /
    paused / pc_in_use / model_down / machine_down / starting), and when that file was last
    written (a reply being written rewrites it twice a second);
  - the last committed progress, from the life's archive (newest item, the model's last reply);
  - the deadline the phase has: a pause's own end, the harness's own bounds for a reply
    (first_chunk_timeout_seconds before anything arrives, chunk_timeout_seconds between pieces),
    a command's own time limit, the server's start bound.

Verdicts: ON PURPOSE (an intended pause or wait, the PC switch, an outage the harness retries,
the model's actions held for room), NORMAL (a step inside its expected time, slow inference included),
SLOW (past what this PC usually takes but inside the harness's own bound), STUCK? (past the
harness's own bound for that phase, so something it waits on does not answer), NOT KNOWN.
Read only: nothing here writes, waits or touches a stop. Owner side only."""
from __future__ import annotations

import json
import sqlite3
import statistics
import time
from pathlib import Path
from typing import Callable, Optional

from .live import LIVE_FILE, shell_timeout

GRACE_SECONDS = 120.0
LIVE_FRESH_SECONDS = 3.0
PREFILL_MARGIN = 2.0
TOOL_BOUND_DEFAULT = 3600
BEAT_FILE = "beat.txt"


def _json(path: Path) -> Optional[dict]:
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def committed(db_path: Path) -> dict:
    """The last committed progress: newest archive item (id, kind, ts), the model's last reply's time
    and the heartbeat, read through a read-only connection. {} when it cannot be read."""
    if not Path(db_path).is_file():
        return {}
    try:
        db = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            row = db.execute("SELECT id, kind, source, ts FROM items ORDER BY id DESC "
                             "LIMIT 1").fetchone()
            state = {k: json.loads(v) for k, v in db.execute(
                "SELECT key, value FROM state WHERE key IN ('last_reply_ts','heartbeat',"
                "'stopped','ended_by_him')")}
        finally:
            db.close()
    except (sqlite3.Error, ValueError):
        return {}
    out = {"last_reply_ts": state.get("last_reply_ts"), "heartbeat": state.get("heartbeat"),
           "stopped": state.get("stopped"), "ended": state.get("ended_by_him")}
    if row:
        out.update({"item": row[0], "kind": row[1], "source": row[2], "item_ts": row[3]})
    return out


def prompt_speed(data_dir: Path) -> Optional[float]:
    """The median prompt-reading speed (tokens/s) of the last health lines, or None."""
    from .health import read_lines
    try:
        speeds = [x["prompt_per_second"] for x in read_lines(Path(data_dir) / "health.jsonl")[-30:]
                  if isinstance(x.get("prompt_per_second"), (int, float)) and x["prompt_per_second"] > 0]
    except Exception:
        return None
    return statistics.median(speeds) if speeds else None


def beat_age(data_dir: Path, now: float | None = None) -> float | None:
    try:
        beat = float((Path(data_dir) / BEAT_FILE).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None
    if now is None:


        now = time.time()
        if beat > now and beat == round(now, 3):
            return 0.0
    return now - beat


class Limits:
    """The bounds the harness itself works to (from Settings)."""
    def __init__(self, s):
        self.first_chunk = float(s.first_chunk_timeout_seconds)
        self.chunk = float(s.chunk_timeout_seconds)
        self.shell_default = float(s.shell_timeout_seconds)
        self.tool_max = float(getattr(s, "shell_max_timeout_seconds", TOOL_BOUND_DEFAULT))
        self.other_max = (
            min(self.tool_max, TOOL_BOUND_DEFAULT)
            if getattr(s, "background_tools", False)
            else self.tool_max
        )
        self.server_start = float(s.server_start_timeout_seconds)
        self.machine_start = float(s.vm_start_wait_seconds)
        self.poll = float(s.poll_seconds)


def _tool(live: dict, limits: Limits) -> tuple[str, float | None]:
    """Earlier records have only a preview. Do not guess a clipped command's limit."""
    text = str(live.get("tool") or "")
    name = text.partition(" ")[0]
    if name != "shell":
        return name, limits.other_max
    given = live["shell_timeout"] if "shell_timeout" in live else shell_timeout(text)
    if type(given) is not int or given < 0:
        return name, None
    return name, min(given or limits.shell_default, limits.tool_max)


def _tool_status(live, limits, now, fmt_clock, fmt_span) -> tuple[str, str]:
    name, bound = _tool(live, limits)
    if bound is None:
        return "NOT KNOWN", "the command's time limit is unknown"
    deadline = live["since"] + bound
    if now <= deadline:
        return "NORMAL", (
            f"{name} is running (its limit is {fmt_span(bound)}, "
            f"ends by {fmt_clock(deadline)} at the latest)"
        )
    if now <= deadline + GRACE_SECONDS:
        return "SLOW", (
            f"{name} is past its limit of {fmt_span(bound)}; the harness should end it now"
        )
    return "STUCK?", (
        f"{name} is {fmt_span(now - deadline)} past its limit of {fmt_span(bound)} "
        "and has not returned"
    )


def _between(age: float, alive: str, progress: str) -> tuple[str, str]:
    if age > GRACE_SECONDS:
        return (
            "NOT KNOWN",
            f"between replies, no recent phase change{alive}{progress}. "
            "A process beat alone does not confirm progress.",
        )
    return "NORMAL", "the harness is working between replies" + progress


def assess(live: Optional[dict], done: dict, now: float, limits: Limits, *, pc_switch: bool,
           held: bool, speed: Optional[float], beat: Optional[float], fmt_clock: Callable[[float], str],
           fmt_span: Callable[[float], str]) -> tuple[str, str]:
    """(verdict, words) for a life whose harness runs. Pure: every input is passed in."""
    last = []
    if done.get("item") is not None:
        last.append(f"newest archive item {done['item']} ({done.get('kind')}, "
                    f"{fmt_span(now - done['item_ts'])} ago)")
    if done.get("last_reply_ts"):
        last.append(f"the model's last reply {fmt_span(now - done['last_reply_ts'])} ago")
    progress = "; last committed progress: " + ", ".join(last) if last else ""
    alive = f"; the process beats ({fmt_span(beat)} ago)" if beat is not None and beat < 5 else ""
    if held:
        return "ON PURPOSE", ("the model's actions are held for lack of room on the disk (see Resources)"
                              + progress)
    if pc_switch:
        return "ON PURPOSE", "the PC switch is on: the model is held until it is turned off" + progress
    if not live or not isinstance(live.get("since"), (int, float)):
        return "NOT KNOWN", "the live file is missing or unreadable" + progress
    state = str(live.get("state"))
    since = float(live["since"])
    age = max(0.0, now - since)
    updated = live.get("updated")
    quiet = max(0.0, now - updated) if isinstance(updated, (int, float)) else None
    head = f"{state} for {fmt_span(age)}"
    if state == "processing":
        return _between(age, alive, progress)
    if state in ("paused", "waiting"):
        until = live.get("until")
        if isinstance(until, (int, float)):
            if now <= until + GRACE_SECONDS:
                when = (f"ends at {fmt_clock(until)} (in {fmt_span(until - now)})" if until > now
                        else "has just ended")
                return "ON PURPOSE", f"{head}: a {'pause' if state == 'paused' else 'wait'} "\
                                     f"{when}{progress}"
            return "STUCK?", (f"{head}: it should have ended at {fmt_clock(until)}, "
                              f"{fmt_span(now - until)} ago, and has not{alive}{progress}")
        return "ON PURPOSE", f"{head}: waiting with no end set{progress}"
    if state == "pc_in_use":
        return "ON PURPOSE", f"{head}: held for the PC switch{progress}"
    if state in ("thinking", "writing"):
        started = bool(live.get("thinking") or live.get("answer"))
        if not started and state == "thinking" and (quiet is None or quiet > LIVE_FRESH_SECONDS):

            tokens = live.get("context_tokens")
            expected = (tokens / speed * PREFILL_MARGIN
                        if speed and isinstance(tokens, (int, float)) else None)
            tail = f"; the harness gives up on a first piece after {fmt_span(limits.first_chunk)}"
            if age > limits.first_chunk + GRACE_SECONDS:
                return "STUCK?", (f"{head}: no piece of a reply for {fmt_span(age)}, past the "
                                  f"harness's own bound of {fmt_span(limits.first_chunk)}"
                                  f"{alive}{progress}")
            if expected is not None and age <= expected:
                return "NORMAL", (f"{head}: the server is reading the model's context ({int(tokens):,} "
                                  f"tokens at about {speed:,.0f} a second: up to "
                                  f"{fmt_span(expected)} is usual){progress}")
            if expected is not None:
                return "SLOW", (f"{head}: slower than this PC's usual reading of the model's context "
                                f"(usual up to {fmt_span(expected)}){tail}{progress}")
            return "NORMAL", f"{head}: waiting for the first piece of a reply{tail}{progress}"
        if quiet is not None and quiet > limits.chunk + GRACE_SECONDS:
            return "STUCK?", (f"{head}: the reply was last seen to move {fmt_span(quiet)} ago, "
                              f"past the harness's own bound between pieces "
                              f"({fmt_span(limits.chunk)}){alive}{progress}")
        if quiet is not None and quiet > limits.chunk / 3:
            return "SLOW", (f"{head}: no new piece for {fmt_span(quiet)} (the harness's bound "
                            f"between pieces is {fmt_span(limits.chunk)}){progress}")
        return "NORMAL", f"{head}: a reply is being written{progress}"
    if state == "tool":
        verdict, words = _tool_status(live, limits, now, fmt_clock, fmt_span)
        if verdict == "STUCK?":
            return verdict, f"{head}: {words}{alive}{progress}"
        return verdict, f"{head}: {words}{progress}"
    if state in ("model_down", "machine_down"):
        what = "the model server" if state == "model_down" else "the model's machine"
        return "ON PURPOSE", (f"{head}: {what} does not answer; the harness waits and tries again "
                              f"by itself{progress}")
    if state == "starting":
        bound = limits.server_start + limits.machine_start
        if age > bound + GRACE_SECONDS:
            return "STUCK?", f"{head}: starting for longer than its bounds ({fmt_span(bound)}){alive}{progress}"
        return "NORMAL", f"{head}: starting (up to {fmt_span(bound)} is allowed){progress}"
    return "NOT KNOWN", f"{head}: a phase this watchdog does not know ({state}){progress}"


def lines(s, now: float, running: bool, held: bool, pc_switch: bool,
          fmt_clock: Callable[[float], str], fmt_span: Callable[[float], str]) -> list[str]:
    """The status line of the watchdog; nothing when no harness runs the life."""
    if not running:
        return []
    try:
        verdict, words = assess(_json(s.data_dir / LIVE_FILE), committed(s.db_path), now,
                                Limits(s), pc_switch=pc_switch, held=held,
                                speed=prompt_speed(s.data_dir), beat=beat_age(s.data_dir, now),
                                fmt_clock=fmt_clock, fmt_span=fmt_span)
    except Exception as e:
        return [f"Progress: NOT KNOWN ({type(e).__name__})"]
    return [f"Progress: {verdict}: {words}"]
