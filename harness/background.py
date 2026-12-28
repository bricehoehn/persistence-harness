"""A bounded wait for a reply's tools. Only the main thread advances a reply,
issues calls, consumes results, and records what the model was told. A worker
owns its toolbox and database connection. It may only finish its own start.

An unanswered reply is itself the queue until its response commits. After that
the same transaction leaves the outstanding calls in PENDING, in reply order.
Absent start means never issued. A start left without a worker on restart goes
through Actions._run_one's normal interruption handling, never back to a tool.

Only a call that really still runs is put off: every call gets a moment, and all of a reply
WAIT_SECONDS together, whatever else has happened meanwhile. What came back is then put before the
model as any result is, not by its first words. One thing goes before a call that has not begun: a
direct message (Settings.mail_direct). The calls after it wait, and go on once the model has it.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

from . import archive as A
from . import mailbox
from .control import GENTLE_STOP_SECONDS
from .naming import canonical
from .stops import StopRequested
from .tools import ToolResult
from .turnover import BLOCK_TOKENS, LINE_ROOM_TOKENS

WAIT_SECONDS = 10.0
POLL_SECONDS = 0.1
WORKERS = 8
PENDING = "pending_tool_replies"
SEQUENCE = "pending_tool_number"
REPORTS = 10
COLLECT_SECONDS = 1.0
CARRIED_OVER = 20
NOT_RUN = "[not run]"
NOT_BEGUN = "{n} pending calls had not begun and were not run"
PICTURES = "pending_tool_pictures"
DELAYED = "delayed"
SOURCES = {A.MACHINE: "from your machine", A.WEB: "from the web", A.PEER: "from another AI"}
SERIAL = {"desktop", "web_search", "search", "set_watch", "read_mail", "send_mail", "link_send", "link_read"}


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
        self.for_message = False

    def run(self, use):
        pool = self.pool
        if not pool or not pool.factory:
            return self.h._run_one(self.ctx, use)
        if not self.for_message and use["id"] not in pool.jobs:
            self.for_message = self.h._direct_waits(self.ctx)

        by_loop = not pool.compatible(use["name"])
        if by_loop and not self.for_message:
            return self.h._run_one(self.ctx, use)
        if not self.pending:
            try:
                if self.for_message:
                    raise Deferred()
                return self.attempt(use)
            except Deferred:
                self.number = self.h.store.get(SEQUENCE, 0)
        self.number += 1
        self.pending.append(
            {"use": use, "number": self.number, **({"by_loop": True} if by_loop else {})}
        )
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

    def wait(self, job):
        """Only the time that is up, or a message to be delivered now, ends it early. Nothing else
        does: a call of a few hundredths of a second put off for a message, an alarm or the
        result of another took all those after it along, and each was such an event again."""
        h = self.h
        while not job.done.is_set():
            if h.stopping.is_set() or h._cut_now:
                raise StopRequested()
            job.done.wait(POLL_SECONDS)
            if not job.done.is_set() and (time.monotonic() >= self.deadline or h._sent_now()):
                raise Deferred()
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
            if group["calls"][0].get("by_loop"):
                return True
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
        room = self.room(ctx) if groups else None
        if self.h._quiet_rollover() and (
            self.h._last_reply_due(ctx) or (room is not None and room.left <= 0)
        ):


            return
        self.deliver_pictures(ctx)
        until = time.monotonic() + COLLECT_SECONDS
        left = REPORTS
        for group in groups:
            calls = group["calls"]
            while calls and not self.h._direct_waits(ctx):
                result = self.settled(group["ctx"], calls[0], until)
                if result is None:
                    break
                if room and self.next_time(ctx, result, room):
                    return
                with self.h.store.tx():
                    self.report(ctx, calls.pop(0), result, room)
                    self.h.store.set(PENDING, [g for g in groups if g["calls"]])
                left -= 1
                if result.images or not left or (room and room.left <= LINE_ROOM_TOKENS):
                    return

    def settled(self, ctx, call, until):
        """What a call came back with. One only begun here gets a moment to end."""
        use = call["use"]
        if call.get("by_loop"):
            return self.h._run_one(ctx, use)
        running = use["id"] in self.jobs
        result = self.progress(ctx, use)
        job = self.jobs.get(use["id"])
        if result is None and job is not None and not running:
            job.done.wait(max(0.0, until - time.monotonic()))
            result = self.progress(ctx, use)
        return result

    def next_time(self, ctx, result, room):
        """Whether a result that this message has no room for has it in a message of its own."""
        h = self.h
        need = h._tokens_in(h._kept(result, h.archive.last_id() + 1)) + BLOCK_TOKENS
        return room.left < need <= h._result_room(ctx).left

    def room(self, ctx):
        """What the results of one reply may take (Turnover._result_room), less what already stands
        in the message that these join."""
        h = self.h
        room = h._result_room(ctx)
        if room is None:
            return None
        if h._size_after_reply(ctx) is None:
            shown = [h._request_system(ctx), h._request_tools(ctx)]
            room.left -= h._tokens_in(json.dumps(shown, ensure_ascii=False))
        for block in h._last_message(ctx)["content"]:
            said = block.get("text") or block.get("content") or ""
            room.left -= BLOCK_TOKENS + (
                h.s.screenshot_tokens if block["type"] == "image" else h._tokens_in(said)
            )
        return room

    def drop_not_begun(self):
        """At a start of the harness. A few calls that were put off still go on. A pile of them,
        asked for long ago, does not: each gets its result, and the model one line."""
        h = self.h
        groups = h.store.get(PENDING, [])
        begun = "SELECT 1 FROM tool_runs WHERE tool_use_id=?"
        late = [
            (group["ctx"], call["use"])
            for group in groups
            for call in group["calls"]
            if not h.db.execute(begun, (call["use"]["id"],)).fetchone()
        ]
        if len(late) <= CARRIED_OVER:
            return
        gone = {use["id"] for _, use in late}
        for group in groups:
            group["calls"] = [c for c in group["calls"] if c["use"]["id"] not in gone]
        with h.store.tx():
            for ctx, use in late:
                result = ToolResult(NOT_RUN)
                h._finish_run(ctx, use, result)
                h._archive_result(ctx, use, result)
            h.store.set(PENDING, [g for g in groups if g["calls"]])
            h._notice(NOT_BEGUN.format(n=f"{len(late):,}"))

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
        h = self.h
        if h.s.handover != "staged":
            return True
        content = h._last_message(ctx)["content"] + blocks
        limit = h._reserve_floor()
        if h._quiet_rollover():


            limit = (h._size_after_reply(ctx) or 0) + h._result_room(ctx).left
        return h._result_estimate(ctx, content) + LINE_ROOM_TOKENS <= limit

    def report(self, ctx, call, result, room):
        """The result as any other: up to its own cap, and cut to the room left only then."""
        from .actions import _message_shown

        h = self.h
        shown = h._archive_result(ctx, call["use"], result, room=room)
        number = call["number"]
        what = "error" if result.is_error else "result"
        label = f"call {number}, {what} in item {h.archive.last_id()}"
        if result.source in SOURCES:
            label += f", {SOURCES[result.source]}"

        (line,) = h._shown(ctx, [f"[{label}]"])
        blocks = [{**line, "text": f"{line['text']}\n{shown}", DELAYED: True}]
        mailbox.note_shown(h.store, shown)
        pictures = picture_blocks(h, result)
        if pictures and not self.fits(ctx, blocks + pictures):
            queued = h.store.get(PICTURES, [])
            queued.append({"call": number, "blocks": pictures, "opens": result.opens})
            h.store.set(PICTURES, queued)
            pictures = []
            blocks += h._shown(ctx, ["[pictures pending for lack of room]"])
        for clock in h._clock_lines():
            blocks += h._shown(ctx, [clock])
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


def picture_blocks(h, result):
    blocks = []
    for path, line in zip(result.images, h._picture_lines(result), strict=True):
        kind = "image/jpeg" if path.lower().endswith((".jpg", ".jpeg")) else "image/png"
        blocks.append({"type": "text", "text": line})
        blocks.append({"type": "image", "path": path, "media_type": kind})
    return blocks


def start(h):
    if pool := getattr(h, "background", None):
        pool.drop_not_begun()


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
