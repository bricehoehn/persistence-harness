"""A bounded wait for a reply's tools. Only the main thread advances a reply,
issues calls, consumes results, and records what the model was told. A worker
owns its toolbox and database connection. It may only finish its own start.

An unanswered reply is itself the queue until its response commits. After that
the same transaction leaves the outstanding calls in PENDING, in reply order.
Absent start means never issued. A start left without a worker on restart goes
through Actions._run_one's normal interruption handling, never back to a tool.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

from . import archive as A
from . import mailbox, post
from .control import GENTLE_STOP_SECONDS
from .naming import canonical
from .stops import StopRequested
from .text import held
from .tools import ToolResult

WAIT_SECONDS = 10.0
POLL_SECONDS = 0.1
WORKERS = 8
PENDING = "pending_tool_replies"
SEQUENCE = "pending_tool_number"
PREVIEW = 160
REPORTS = 3
PICTURES = "pending_tool_pictures"
SERIAL = {"desktop", "web_search", "search", "set_watch", "read_mail", "send_mail"}


def resource(name):
    name = canonical(name)
    if name in {"notes_add", "notes_replace"}:
        return "notes"
    return name if name in SERIAL else None


def reserve(h, ctx, use):
    """Return the recorded inputs. A worker reserves its own start instead of the loop."""
    if getattr(getattr(h, "background", None), "turn", None) is not None:
        return None
    raw = json.dumps(use["input"])
    h.db.execute(
        "INSERT INTO tool_runs(tool_use_id,context_no,name,input,started_ts,status)"
        " VALUES(?,?,?,?,?,'started')",
        (use["id"], ctx, use["name"], raw, h.clock()),
    )
    return raw


class Pending(ToolResult):
    """A receipt isn't an observation of what actually came back."""


def link(result):
    return "pending_use_id" if isinstance(result, Pending) else "tool_use_id"


@dataclass
class Job:
    """One started call. No reference to the main thread's connection or tools."""

    ctx: int
    use: dict
    stop: threading.Event
    cancelled: threading.Event
    switched: threading.Event
    done: threading.Event = field(default_factory=threading.Event)
    error: BaseException | None = None
    result: ToolResult | None = None
    thread: threading.Thread | None = None

    def check(self):
        if self.stop.is_set() or self.cancelled.is_set():
            raise StopRequested()

    def before_handler(self, db):
        try:
            self.check()
        except StopRequested:
            db.execute(
                "DELETE FROM tool_runs WHERE tool_use_id=? AND status='started'", (self.use["id"],)
            )
            raise

    def run(self, context):
        key = self.use["id"]
        try:
            with context as box:
                store = box.archive.store
                box.calling = key
                box.before_handler = lambda: self.before_handler(store.db)
                self.check()
                reserve(store, self.ctx, self.use)
                result = box.run(self.use["name"], self.use["input"], self.ctx)
                if self.cancelled.is_set():
                    return
                saved = store.db.execute(
                    "UPDATE tool_runs SET finished_ts=?, status='done', result=? "
                    "WHERE tool_use_id=? AND status='started'",
                    (store.clock(), json.dumps(vars(result)), key),
                )
                if saved.rowcount != 1:
                    raise RuntimeError("the start of the call was not found")
                self.result = result
        except BaseException as exc:
            self.error = exc
        finally:
            self.done.set()
            self.switched.set()

    def answer(self):
        if self.error:
            raise self.error
        if self.result is None:
            raise StopRequested()
        return self.result


class Deferred(Exception):
    """Leave the started record alone when the shared wait ends."""


def dispatch(h, ctx, use):
    """Inside the ordinary start/guard path of _run_one."""
    turn = getattr(getattr(h, "background", None), "turn", None)
    if turn is None:
        return h.toolbox.run(use["name"], use["input"], ctx)
    return turn.wait(turn.pool.launch(ctx, use))


def wake(h, now):
    """Check the original mailbox/alarm conditions and any completed tools."""
    if (h.s.mailbox and mailbox.new_mail(h.s, h.store)) or h._alarm_due(now):
        return True
    pool = getattr(h, "background", None)
    return bool(pool and pool.ready())


class Turn:
    def __init__(self, h, ctx):
        self.h = h
        self.ctx = ctx
        self.pool = getattr(h, "background", None)
        self.deadline = time.monotonic() + WAIT_SECONDS
        self.pending = []
        self.number = 0

    def run(self, use):
        pool = self.pool
        if not pool or not pool.factory or not pool.compatible(use["name"]):
            return self.h._run_one(self.ctx, use)
        if not self.pending:
            try:
                return self.attempt(use)
            except Deferred:
                self.number = self.h.store.get(SEQUENCE, 0)
        self.number += 1
        self.pending.append({"use": use, "number": self.number})
        pool.waiting = self.pending[0]["use"]["id"]
        self.h.store.set("same_call", None)
        return Pending(f"[call {self.number} pending]")

    def attempt(self, use):

        job = self.pool.jobs.get(use["id"])
        if job is not None:
            return self.wait(job)
        if self.pool.busy(use["name"]):
            raise Deferred()
        self.pool.turn = self
        try:
            return self.h._run_one(self.ctx, use)
        finally:
            self.pool.turn = None

    def event(self):
        h = self.h
        if h.stopping.is_set() or h._cut_now:
            raise StopRequested()
        if wake(h, h.clock()) or (h.watches is not None and h.watches.fired_untold()):
            return True
        if h.post is None or not h.s.post_notice:
            return False
        return post.arrivals_owed(h.store) or (
            not post.held_now(h.s, h.store) and mailbox.new_mail(h.s, h.store)
        )

    def wait(self, job):
        while not job.done.is_set():
            if self.event():
                raise Deferred()
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise Deferred()
            job.done.wait(min(POLL_SECONDS, left))
        result = job.answer()
        del self.pool.jobs[job.use["id"]]
        return result

    def record(self):
        """Commit the queue with the response or context closure."""
        if self.pending:
            store = self.h.store
            groups = store.get(PENDING, [])
            groups.append({"ctx": self.ctx, "calls": self.pending})
            store.set(PENDING, groups)
            store.set(SEQUENCE, self.number)
            self.pool.waiting = None


class Background:
    def __init__(self, h):
        self.h = h
        self.factory = None
        self.compatible = lambda _name: True
        self.notes_lock = threading.Lock()
        self.cancel = threading.Event()
        self.jobs = {}
        self.turn = None
        self.waiting = None

    def busy(self, name):
        if len(self.jobs) >= WORKERS:
            return True
        key = resource(name)
        return key and any(resource(job.use["name"]) == key for job in self.jobs.values())

    def launch(self, ctx, use):
        h = self.h
        job = Job(ctx, use, h.stopping, self.cancel, h.switched)
        job.check()
        context = self.factory(self.cancel)
        job.thread = threading.Thread(target=job.run, args=(context,), daemon=True)
        self.jobs[use["id"]] = job
        job.thread.start()
        return job

    def close(self):
        h = self.h
        deadline = time.monotonic() + 1.0
        try:
            if h._stop_seen is not None:
                deadline = h._stop_seen + GENTLE_STOP_SECONDS
                for job in self.jobs.values():
                    while not job.done.is_set() and h._gentle_stop_only():
                        left = deadline - time.monotonic() - 1.0
                        if left <= 0:
                            break
                        job.done.wait(min(POLL_SECONDS, left))
        finally:
            self.cancel.set()
        until = min(deadline, time.monotonic() + (0.05 if h._cut_now else 1.0))
        for job in self.jobs.values():
            if job.thread and job.thread.ident is not None:
                job.thread.join(max(0.0, until - time.monotonic()))

    def ready(self):
        if self.waiting in self.jobs and self.jobs[self.waiting].done.is_set():
            return True
        for group in self.h.store.get(PENDING, []):
            use = group["calls"][0]["use"]
            job = self.jobs.get(use["id"])
            if job is not None:
                if job.done.is_set():
                    return True
            elif self.progress(group["ctx"], use) is not None:
                return True
        return False

    def collect(self, ctx):
        """Before asking for a reply, report completed calls and dispatch successors."""
        groups = self.h.store.get(PENDING, [])
        if not groups and not self.h.store.get(PICTURES):
            return
        if self.h._last_message(ctx)["role"] != "user":
            return
        if self.h._quiet_rollover() and (self.h._last_reply_due(ctx) or not self.fits(ctx, [])):


            return
        self.deliver_pictures(ctx)
        left = REPORTS
        for group in groups:
            calls = group["calls"]
            result = self.progress(group["ctx"], calls[0]["use"])
            if result is None:
                continue
            with self.h.store.tx():
                self.report(ctx, calls.pop(0), result)
                self.h.store.set(PENDING, [g for g in groups if g["calls"]])
            if calls:
                self.progress(group["ctx"], calls[0]["use"])
            left -= 1
            if result.images or left == 0:
                break

    def progress(self, ctx, use):
        h = self.h
        key = use["id"]
        if job := self.jobs.get(key):
            if not job.done.is_set():
                return None
            result = job.answer()
            del self.jobs[key]
            return result
        if h.db.execute("SELECT 1 FROM tool_runs WHERE tool_use_id=?", (key,)).fetchone():
            return h._run_one(ctx, use)
        if self.factory is None:
            return h._run_one(ctx, use)
        if not self.compatible(use["name"]):
            return ToolResult("[not run: the call is no longer available]", is_error=True)
        if not self.busy(use["name"]):
            h._stop_if_requested()
            self.launch(ctx, use)
        return None

    def fits(self, ctx, blocks):
        from .turnover import LINE_ROOM_TOKENS

        h = self.h
        if h.s.handover != "staged":
            return True
        content = h._last_message(ctx)["content"] + blocks
        limit = h._reserve_floor()
        if h._quiet_rollover():


            limit = (h._size_after_reply(ctx) or 0) + h._result_room(ctx).left
        return h._result_estimate(ctx, content) + LINE_ROOM_TOKENS <= limit

    def report(self, ctx, call, result):
        from .actions import _message_shown

        h = self.h
        h._archive_result(ctx, call["use"], result)
        item = h.archive.last_id()
        number = call["number"]
        what = "error" if result.is_error else "result"
        label = f"call {number}, {what} in item {item}"
        shown, line = preview(label, result)
        if not self.fits(ctx, [{"type": "text", "text": line}]):
            line, shown = label, ""
        blocks = h._shown(ctx, [f"[{line}]"])
        pictures = picture_blocks(h, result)
        if pictures and not self.fits(ctx, blocks + pictures):
            queued = h.store.get(PICTURES, [])
            queued.append({"call": number, "blocks": pictures, "opens": result.opens})
            h.store.set(PICTURES, queued)
            pictures = []
            blocks += h._shown(ctx, ["[pictures pending for lack of room]"])
        self.append(ctx, blocks + pictures)
        if (
            result.opens is not None
            and not result.is_error
            and _message_shown(result, shown, pictures)
        ):
            h._mark_read(result.opens)

    def deliver_pictures(self, ctx):
        from .actions import _available_picture

        h = self.h
        queued = h.store.get(PICTURES, [])
        if not queued or not self.fits(ctx, queued[0]["blocks"]):
            return
        with h.store.tx():
            entry = queued.pop(0)
            title = f"[pictures for call {entry['call']}]"
            self.append(ctx, h._shown(ctx, [title]) + entry["blocks"])
            if entry["opens"] is not None and any(map(_available_picture, entry["blocks"])):
                h._mark_read(entry["opens"])
            h.store.set(PICTURES, queued)

    def append(self, ctx, blocks):
        h = self.h
        content = h._last_message(ctx)["content"] + blocks
        changed = h.db.execute(
            "UPDATE messages SET content=? WHERE context_no=? AND seq="
            "(SELECT MAX(seq) FROM messages WHERE context_no=?) AND role='user'",
            (json.dumps(content, ensure_ascii=False), ctx, ctx),
        )
        if changed.rowcount != 1:
            raise RuntimeError("the message for a delayed result was not found")


def preview(label, result):
    sources = {A.MACHINE: "from your machine", A.WEB: "from the web"}
    if result.source in sources:
        label += ", " + sources[result.source]
    extra = 0
    if result.opens is not None:
        lines = result.text.split("\n", result.head_lines or 1)
        extra = len("\n".join(lines[:-1]))
    shown = result.text[: PREVIEW + extra]
    if len(shown) < len(result.text):
        label += f", first {len(shown)} characters"
    return shown, f"{label}: {held(shown)}"


def picture_blocks(h, result):
    blocks = []
    for path, line in zip(result.images, h._picture_lines(result), strict=True):
        kind = "image/jpeg" if path.lower().endswith((".jpg", ".jpeg")) else "image/png"
        blocks.append({"type": "text", "text": line})
        blocks.append({"type": "image", "path": path, "media_type": kind})
    return blocks


def shutdown(h, clean):
    try:
        if pool := getattr(h, "background", None):
            pool.close()
    finally:
        h._shutdown_server(clean)


def sync_files(h, ctx):
    pool = getattr(h, "background", None)
    if pool is None:
        h._sync_files(ctx)
    elif pool.notes_lock.acquire(blocking=False):
        try:
            h._sync_files(ctx)
        finally:
            pool.notes_lock.release()
    else:
        h.journal.sync(ctx)


def next_reply(h, ctx):
    if pool := getattr(h, "background", None):
        pool.collect(ctx)
    return h._call_model(ctx)
