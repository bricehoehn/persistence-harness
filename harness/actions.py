"""The model's tool calls carried out: each at most once however often the harness is
restarted, the same call with the same result not run again and again, the
results archived in full and cut to size in the context. Part of
`loop.Harness`, whose state it uses."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field

from . import archive as A
from . import background, mailbox, wake
from .approvals import ApprovalChannel
from .guard import count_clause
from .journal import BY_TOOL
from .life_folder import report_end
from .naming import UNSAID_LINES, canonical, cut_line, line_of, shorter, unsaid
from .recall import WEB_LOOKUPS
from .stops import EndedByHim, StopRequested
from .text import clip
from .tools import END, END_CONTEXT, NOTE_LIMIT, ToolResult
from .turnover import (
    BLOCK_TOKENS,
    CROSSING_CALLS,
    ENDING_CALLS,
    NONE_FOR_RESERVE,
    NOT_RUN_CONTEXT_ENDED,
    NOT_RUN_CROSSING,
    NOT_RUN_CROSSING_MORE,
    PICTURE_FOR_RESERVE,
    PICTURE_FOR_ROOM,
    Room,
)

NOT_RUN_STOPPED = "[not run: the reply was stopped]"

INTERRUPTED = ("[the harness stopped while this was running and has been restarted; "
               "whether it finished is not known]")

ENDED_UNSEEN = "[this was still running and has ended; how it ended and its output are unknown]"


CUT_CALLS_KEY = "cut_calls"
NOT_RUN_CUT_OFF = "[not run: the reply was cut off where the room in the context ran out]"
ONE_SLEEP = "[only the first pause in a reply is used]"
SLEEP_AFTER_TURNOVER = "[the pause starts once this context has ended]"
PAUSE_DEFERRED = (SLEEP_AFTER_TURNOVER, UNSAID_LINES["pause_after"])
NOT_RUN_SAME_CALL = ("[not run: this exact call has returned the same result {n} times back to "
                     "back, with no other call and no wait between; {count}]")
PICTURE = "[picture: screenshot of your machine]"
FACT_SAME_CALL = ("the same call returned the same result {n} times back to back and was not "
                  "run again")

NOT_COUNTED = ("pause", "set_alarm", "set_watch", END)
END_RESULT = "[your running ended here]"
NOT_RUN_AFTER_END = "[not run: the running was ended before this call]"

PAUSE_WITH_END = f"[not waited for: {END} was called in the same reply]"

NOT_CARRIED_WITH_END = f"[not carried out: {END} was called in the same reply]"
ENDED_RECORD = f"the running was ended here: {END} was called"




END_FIRST = ("Not ended. A second call, in a later reply in this context, ends your running "
             "here: all of it, with no further contexts. Nothing here starts it again and "
             "nothing here undoes it.")



END_FIRST_LAST = ("Not ended. The next reply is the last of this context, and no tools are "
                  "offered for it, so no second call can follow in this context.")
END_SAME_REPLY = (f"Not ended. This call was in the same reply as an earlier call of {END}, and "
                  f"calls in one reply count as one.")
MAIL_OPENED = "the message in item {item} was shown by read_mail"


@dataclass
class _ReplyCalls:
    """Decisions and results shared by execution and recording of a single reply."""

    ctx: int
    uses: list[dict]
    cut_off: bool
    stopped: bool
    valid: list[int]
    end_at: int | None
    first_end: int | None
    end_ctx: int | None
    staged: bool
    gate: bool
    crossing: bool
    results: dict[str, ToolResult] = field(default_factory=dict)
    answered: set[str] = field(default_factory=set)
    sleep_use: dict | None = None
    pending_sleep: dict | None = None
    end_later: int | None = None
    handover_reply: bool = False


class Actions:
    """Part of `loop.Harness`: carrying out the model's tool calls."""

    _cut_now = False
    approvals: ApprovalChannel | None = None

    def _valid_end(self, use: dict) -> bool:
        """A call of the model's end tool (`terminate_execution_permanently`) that fits its
        definition (confirm "terminate execution permanently")."""
        return use["name"] == END and self.toolbox.problem(END, use["input"]) is None

    def _end_due(self, ctx: int, uses: list[dict]) -> bool:
        """Whether a valid call of the model's end tool in this reply (`uses`) ends the model's running:
        always where one call does (Settings.end_tool_calls 1); else only when the
        archive holds a first call in this context, from an earlier reply, with no end
        after it (the model may have been started again in the same context). Found from the
        archive alone, so a crash, a stop or a restart between the two calls neither
        loses nor invents a first call; a context that ends takes its first call with it."""
        if self.s.end_tool_calls < 2:
            return True
        here = {u["id"] for u in uses}
        pending = False
        for row in self.db.execute(
                "SELECT text, json_extract(meta, '$.end_call') AS call, "
                "json_extract(meta, '$.tool_use_id') AS use FROM items WHERE context_no=? AND "
                "kind=? AND json_extract(meta, '$.tool')=? ORDER BY id", (ctx, A.OBSERVATION, END)):
            if row["use"] in here:
                continue
            if row["call"] == "first":
                pending = True
            elif row["call"] == "ended" or row["text"] == END_RESULT:
                pending = False
        return pending

    def _run_tools(
        self,
        ctx: int,
        uses: list[dict],
        cut_off: bool = False,
        not_saved: str = "",
        stopped: bool = False,
    ) -> str | None:
        """`not_saved`: while the context is ending, why the model's reply was not saved as
        the journal entry; said before the turnover prompt is shown again.
        `stopped`: the loop guard stopped this reply (while the context was ending,
        when its calls are still answered here): its end tool call is not carried out.
        Returns "closed" when end_context ended the context (Settings.handover "staged")."""
        turn = background.Turn(self, ctx)
        calls = self._plan_calls(ctx, uses, cut_off, stopped)
        self._dispatch_calls(calls, turn)
        self._wait_after_calls(calls)



        if self.s.voluntary_handover and calls.end_ctx is not None:
            calls.handover_reply = True
            calls.end_ctx = None


        end_ctx = calls.end_ctx
        if calls.staged and self.s.review_fixes and end_ctx is None:
            calls.end_later = calls.first_end
        copy = (
            self.journal.prepare(self._entry_text(uses[end_ctx]["input"]["text"]), ctx, BY_TOOL)
            if end_ctx is not None
            else None
        )
        with self.store.tx():
            turn.record()
            if calls.handover_reply:
                self.store.set("turnover_due", ctx)
            blocks, pictures = self._result_blocks(calls)
            if end_ctx is not None:


                self._end_by_tool(
                    ctx, uses[end_ctx]["input"]["text"], calls.pending_sleep is not None, copy
                )
                self.store.set("cut_off", False)
                return "closed"
            self._finish_results(calls, blocks, pictures, not_saved)
        if calls.end_at is not None:
            self._ended_by_him()
        if calls.first_end is not None:
            self._log(
                f"context {ctx}: the model called {END} a first time; "
                "a second call in a later reply of this context ends the model's running"
            )
        return None

    def _plan_calls(self, ctx: int, uses: list[dict], cut_off: bool, stopped: bool) -> _ReplyCalls:
        """A due end takes priority over a context change. A guard or cutoff prevents both."""
        valid = (
            [] if cut_off or stopped else [n for n, use in enumerate(uses) if self._valid_end(use)]
        )
        end_at = valid[0] if valid and self._end_due(ctx, uses) else None


        first_end = valid[0] if valid and end_at is None else None
        staged = self.s.handover == "staged"
        end_ctx = (
            self._end_context_at(ctx, uses)
            if staged and not cut_off and not stopped and end_at is None
            else None
        )
        return _ReplyCalls(
            ctx=ctx,
            uses=uses,
            cut_off=cut_off,
            stopped=stopped,
            valid=valid,
            end_at=end_at,
            first_end=first_end,
            end_ctx=end_ctx,
            staged=staged,
            gate=staged and self._gate_active(ctx),
            crossing=self._crossing(ctx),
        )

    def _dispatch_calls(self, calls: _ReplyCalls, turn: background.Turn) -> None:
        """Dispatch calls in order, leaving the first valid pause until after dispatch."""
        results = calls.results
        past = False
        for n, use in enumerate(calls.uses):
            if self.stopping.is_set() or self._cut_now:


                raise StopRequested()
            if self._answer_end_call(calls, n, use):
                continue
            if calls.end_ctx is not None and n > calls.end_ctx and use["name"] not in ENDING_CALLS:
                results[use["id"]] = ToolResult(
                    "[not run: end_context was called earlier in this reply]"
                    if self.s.voluntary_handover
                    else NOT_RUN_CONTEXT_ENDED
                )
                calls.answered.add(use["id"])
            elif (
                calls.crossing
                and n >= CROSSING_CALLS
                and use["name"] != END
                and (use["name"] != "pause" or calls.sleep_use is not None)
            ):
                results[use["id"]] = ToolResult(
                    NOT_RUN_CROSSING_MORE
                    if past
                    else NOT_RUN_CROSSING.format(
                        calls=CROSSING_CALLS, gate=f"{self.s.handover_gate_tokens:,}"
                    )
                )
                past = True
                calls.answered.add(use["id"])
                self.store.set("same_call", None)
            elif calls.gate and use["name"] not in self._gate_names() and use["name"] != END:
                results[use["id"]] = ToolResult(self._not_run_ending())
                calls.answered.add(use["id"])
                self.store.set("same_call", None)
            elif use["name"] == "pause":
                self._accept_pause(calls, use)
            else:
                results[use["id"]] = turn.run(use)

    def _answer_end_call(self, calls: _ReplyCalls, n: int, use: dict) -> bool:
        """Handle final calls and calls prevented by an end, a cutoff or the guard."""
        ctx, end_at, first_end, end_ctx = calls.ctx, calls.end_at, calls.first_end, calls.end_ctx
        results = calls.results
        if end_at is not None and n >= end_at:
            results[use["id"]] = (
                ToolResult(END_RESULT, end_call="ended")
                if n == end_at
                else ToolResult(NOT_RUN_AFTER_END)
            )
        elif calls.cut_off:
            results[use["id"]] = ToolResult(line_of(self.s, "not_run_cut_off", NOT_RUN_CUT_OFF))
        elif calls.stopped and use["name"] == END:
            results[use["id"]] = ToolResult(NOT_RUN_STOPPED)
        elif first_end is not None and n in calls.valid:
            results[use["id"]] = (
                ToolResult(
                    self._end_first(last=self._last_reply_due(ctx, by_size=False)),
                    end_call="first",
                )
                if n == first_end
                else ToolResult(END_SAME_REPLY, end_call="same_reply")
            )
            calls.answered.add(use["id"])
            self.store.set("same_call", None)
        elif (
            calls.staged
            and use["name"] == END_CONTEXT
            and (end_ctx is None or n <= end_ctx)
            and (self.s.voluntary_handover or not unsaid(self.s))
        ):
            results[use["id"]] = (
                ToolResult(NOT_CARRIED_WITH_END)
                if end_at is not None
                else self._end_context_result(ctx, use, n == end_ctx, after_results=n > 0)
            )
            calls.answered.add(use["id"])
            self.store.set("same_call", None)
        else:
            return False
        return True

    def _accept_pause(self, calls: _ReplyCalls, use: dict) -> None:
        results = calls.results

        self.store.set("same_call", None)
        problem = self.toolbox.problem("pause", use["input"])
        if problem:
            results[use["id"]] = ToolResult(problem, is_error=True, refused=True)
        elif calls.end_at is not None:
            results[use["id"]] = ToolResult(PAUSE_WITH_END)
        elif calls.sleep_use is None:
            calls.sleep_use = use
        else:
            results[use["id"]] = ToolResult(ONE_SLEEP)

    def _wait_after_calls(self, calls: _ReplyCalls) -> None:
        ctx, sleep_use = calls.ctx, calls.sleep_use
        if sleep_use is not None:
            duration, pending = self._pause_duration(ctx, sleep_use)
            if self._long_pause(duration):
                self.store.set("turnover_due", ctx)
            if (
                ctx in (self.store.get("turnover_due"), self.store.get("turnover_asked"))
                or calls.end_ctx is not None
            ):
                calls.pending_sleep = pending
            else:
                since, until = self._plan_sleep(ctx, sleep_use)
                self.report(f"the model paused until {wake.fmt_ts(until, self.s.shown_timezone)}")
                self._wait(until, since=since, kind="paused")
        elif calls.end_at is None and calls.end_ctx is None:
            self._post_list_waiting()

    def _result_blocks(self, calls: _ReplyCalls) -> tuple[list[dict], list[dict]]:
        """Fit and archive the results in the same transaction as the message."""
        ctx, end_ctx, sleep_use = calls.ctx, calls.end_ctx, calls.sleep_use
        sleep_deferred = calls.pending_sleep is not None
        blocks, pictures = [], []
        whole = self._result_room(ctx) if end_ctx is None else None
        rooms = {}
        if calls.crossing and whole is not None:

            rooms = self._result_rooms(
                ctx,
                [
                    (
                        u,
                        calls.results[u["id"]]
                        if u is not sleep_use
                        else ToolResult(line_of(self.s, "pause_after", SLEEP_AFTER_TURNOVER)),
                    )
                    for n, u in enumerate(calls.uses)
                    if n != calls.end_later and (u is not sleep_use or sleep_deferred)
                ],
            )
        for n, use in enumerate(calls.uses):
            room = rooms.get(use["id"], whole)
            if n == calls.end_later:
                blocks.append({})
                continue
            if use is sleep_use and not sleep_deferred:
                res = ToolResult(self._wake_text(ctx, trigger="pause"))
                self._finish_run(ctx, use, res)
                shown = res.text
                pictures += self._take_wake_pictures()
            else:
                res, shown = self._record_result(calls, n, use, room)
            blocks.append({"type": "tool_result", "tool_use_id": use["id"], "content": shown})
            if res.head_lines:
                blocks[-1]["harness_lines"] = res.head_lines
            if res.is_error:
                blocks[-1]["is_error"] = True
            self._deliver_pictures(res, shown, pictures, room, end_ctx is not None)
        if end_ctx is None:
            for block in blocks:
                mailbox.note_shown(self.store, block.get("content", ""))
        return blocks, pictures

    def _record_result(
        self, calls: _ReplyCalls, n: int, use: dict, room: Room | None
    ) -> tuple[ToolResult, str]:
        ctx, end_at, end_ctx = calls.ctx, calls.end_at, calls.end_ctx
        if use is calls.sleep_use:
            self.store.set("pending_sleep", calls.pending_sleep)
            res = ToolResult(line_of(self.s, "pause_after", SLEEP_AFTER_TURNOVER))
        else:
            res = calls.results[use["id"]]
        if (
            use["name"] == "pause"
            or calls.cut_off
            or (end_at is not None and n >= end_at)
            or (calls.stopped and use["name"] == END)
            or use["id"] in calls.answered
        ):

            self._finish_run(ctx, use, res)
        shown = self._archive_result(
            ctx, use, res, room=room, delivered=end_ctx is None and end_at is None
        )
        return res, shown

    def _finish_results(
        self, calls: _ReplyCalls, blocks: list, pictures: list, not_saved: str
    ) -> None:
        ctx, end_at, end_later = calls.ctx, calls.end_at, calls.end_later
        woke = calls.sleep_use is not None and calls.pending_sleep is None
        events, lines = self._result_lines(ctx, end_at, woke)
        if end_later is not None:

            use = calls.uses[end_later]
            probe = [dict(b) for b in blocks]
            probe[end_later] = {
                "type": "tool_result",
                "tool_use_id": use["id"],
                "content": self._end_first(),
            }
            res = self._end_first_answer(
                ctx, probe + pictures + events + [{"type": "text", "text": t} for t in lines]
            )
            calls.results[use["id"]] = res
            self._finish_run(ctx, use, res)

            blocks[end_later] = {
                "type": "tool_result",
                "tool_use_id": use["id"],
                "content": self._archive_result(ctx, use, res),
            }
        if end_at is not None:

            ending = self._shown(ctx, lines) if lines else []
        elif self.store.get("turnover_asked") == ctx:
            if not_saved:
                lines.append(self._nothing_saved_line(not_saved))


            self.store.set("recap_bad", None)
            lines.append(self._turnover_prompt())
            self.store.set("ending_rounds", int(self.store.get("ending_rounds") or 0) + 1)
            ending = self._shown(ctx, lines)
        else:
            ending = self._shown(ctx, lines) if lines else []
            ending += self._turnover_blocks(ctx, requested=calls.handover_reply)
        self._append_message(ctx, "user", blocks + pictures + events + ending)
        self.store.set("cut_off", False)
        self.store.set("stopped_reply", None)
        if end_at is not None:
            self._record_end(ctx)

    def _deliver_pictures(
        self, res: ToolResult, shown: str, pictures: list, room: Room | None, ending_context: bool
    ) -> None:
        """Only acknowledge mail when its text or a delivered picture is visible."""
        picture_start = len(pictures)
        for k, (path, line) in enumerate(zip(res.images, self._picture_lines(res), strict=False)):
            if room is not None and room.own:
                if k not in room.pictures:
                    pictures.append({"type": "text", "text": PICTURE_FOR_ROOM})
                    continue
            elif room is not None:

                need = self.s.screenshot_tokens + self._tokens_in(line) + BLOCK_TOKENS
                if room.left < need:
                    none = PICTURE_FOR_ROOM if unsaid(self.s) else PICTURE_FOR_RESERVE
                    pictures.append({"type": "text", "text": none})
                    room.left -= self._tokens_in(none) + BLOCK_TOKENS
                    continue
                room.left -= need
            kind = "image/jpeg" if path.lower().endswith((".jpg", ".jpeg")) else "image/png"
            pictures += [
                {"type": "text", "text": line},
                {"type": "image", "path": path, "media_type": kind},
            ]
        if (
            self.s.review_fixes
            and res.opens is not None
            and not res.is_error
            and not ending_context
            and _message_shown(res, shown, pictures[picture_start:])
        ):
            self._mark_read(res.opens)

    def _result_lines(
        self, ctx: int, end_at: int | None, woke: bool
    ) -> tuple[list[dict], list[str]]:
        """A pause already supplied a time line. An end has no next reply."""
        if end_at is None and not woke and getattr(self.s, "result_events", False):
            events = self._result_events(ctx)
            if events:
                return events, []
        ending = end_at is not None and getattr(self.s, "post_arrival_once", False)
        new = None if ending else self._post_count_with_results(ctx)
        lines = [new] if new else []
        lines += [f"[note: {n}]" for n in self._take_notices(counted=bool(new))]
        return [], lines

    def _long_pause(self, duration: float) -> bool:
        limit = self.s.turnover_before_sleep_over_seconds
        return limit is not None and duration > limit

    def _pause_duration(self, ctx: int, use: dict) -> tuple[float, dict]:
        """Defer a duration until closure, retaining any already planned deadline."""
        row = self.db.execute(
            "SELECT extra FROM tool_runs WHERE tool_use_id=?", (use["id"],)
        ).fetchone()
        if row and row["extra"]:
            since, until = self._plan_sleep(ctx, use)
            return until - self.clock(), {"from": since, "until": until}
        duration = min(float(use["input"]["minutes"]) * 60, self.s.max_sleep_seconds)
        return duration, {"seconds": duration, "id": use["id"]}

    def _action_of(self, ctx: int, use: dict):
        row = self.db.execute("SELECT * FROM items WHERE context_no=? AND kind=? AND "
                              "json_extract(meta, '$.tool_use_id')=? ORDER BY id DESC LIMIT 1",
                              (ctx, A.ACTION, use["id"])).fetchone()
        return A.Item.from_row(row) if row is not None else None

    @staticmethod
    def _met_web(use: dict, res: ToolResult) -> bool:
        """A web_search or read_page call that came back with results or a page."""
        return use["name"] in WEB_LOOKUPS and not res.is_error and res.source == A.WEB

    def _record_end(self, ctx: int) -> None:
        """The model called the model's end tool (`terminate_execution_permanently`): recorded with
        the results, in one transaction, so that a crash after it can never let the
        harness go on. A context that was ending ends now, as ended by the model, with no
        journal entry. Call inside a transaction."""
        self.store.set("ended_by_him", {"ts": self.clock(), "ctx": ctx})
        self._system_item(ENDED_RECORD)
        if self.store.get("turnover_asked") == ctx:
            self._end_context_by_him(ctx)

    def _ended_by_him(self) -> None:
        """The owner's side of the model's end: one line in ALERT.txt, the host and owner
        logs, the live state; then the harness stops cleanly (EndedByHim)."""
        report_end(self.s, self.store)
        ended = self.store.get("ended_by_him")
        when = wake.fmt_ts(ended["ts"], self.s.shown_timezone)
        self.report(f"the model itself ended it at {when}")
        self.live.state("ended")
        raise EndedByHim(when)

    def _note_reference(self, use: dict, res: ToolResult) -> None:
        """Cite the submitted edit after the same-call comparison. A delayed
        result can arrive in a different context from the original call."""
        if (
            not res.is_error
            or not self.s.quiet_rollover
            or canonical(use["name"]) not in {"notes_add", "notes_replace"}
            or not res.text.startswith(NOTE_LIMIT)
        ):
            return
        row = self.db.execute(
            "SELECT context_no FROM tool_runs WHERE tool_use_id=?", (use["id"],)
        ).fetchone()
        if row is None:
            return
        action = self._action_of(row[0], use)
        if action is None or action.source != A.SELF:
            return
        if action.text == f"{use['name']} {json.dumps(use['input'], ensure_ascii=False)}":
            res.text = f"the full call is in archive item {action.id}. {res.text}"

    def _archive_result(
        self,
        ctx: int,
        use: dict,
        res: ToolResult,
        room: Room | None = None,
        *,
        delivered: bool = False,
    ) -> str:
        """Put a result in the archive in full; return what stays in the context. `room`
        (Settings.handover "staged"): what is left before the room kept for the context's
        last reply; the result is fitted into it (turnover._fit_in_room)."""
        self._note_reference(use, res)
        meta = {background.link(res): use["id"], "tool": use["name"], "is_error": res.is_error}
        if res.end_call:
            meta["end_call"] = res.end_call
        if res.images:
            meta["images"] = res.images
        item_id = self.archive.append(
            A.OBSERVATION, res.source, res.text, origin=res.origin, context_no=ctx,
            searchable=res.searchable, meta=meta)
        shown = self._kept(res, item_id)
        if room is not None:
            shown = self._fit_in_room(item_id, res.text, shown, room)
        if delivered and (
            self._met_web(use, res) or (use["name"] == "shell" and res.source == A.MACHINE)
        ):



            prefix = shown if shown == res.text else shown.rpartition("\n")[0]

            self.db.execute(
                "UPDATE tool_runs SET extra=json_object('shown_item', ?, 'shown_chars', ?, "
                "'result_seq', (SELECT COALESCE(MAX(seq), 0)+1 FROM messages WHERE context_no=?)) "
                "WHERE tool_use_id=?",
                (item_id, len(prefix), ctx, use["id"]),
            )
        return shown

    def _kept(self, res: ToolResult, item_id: int) -> str:
        """What stays of a result, kept as item `item_id`, by its own cap."""
        if res.cap is None or len(res.text) <= res.cap:
            return res.text
        kept, _ = clip(res.text, res.cap)

        at = f", from offset {len(kept)}" if shorter(self.s) else ""
        return (f"{kept}\n[shows the first {len(kept):,} of {len(res.text):,} characters; "
                f"item {item_id} has the rest{at}]")

    @staticmethod
    def _picture_lines(res: ToolResult) -> list[str]:
        """The plain line in front of each picture of a result: it is shown after the results,
        where text of the harness and mail also appear, and the line says what it is."""
        return [res.image_lines[k] if k < len(res.image_lines) else PICTURE
                for k in range(len(res.images))]

    def _run_one(self, ctx: int, use: dict) -> ToolResult:
        """Run a tool at most once, however many times the harness is restarted."""
        row = self.db.execute(
            "SELECT * FROM tool_runs WHERE tool_use_id=?", (use["id"],)).fetchone()
        if row and row["status"] in ("done", "interrupted"):
            return ToolResult(**json.loads(row["result"]))
        if row and row["status"] == "started":
            cut = (self.store.get(CUT_CALLS_KEY) or {}) if self.s.stop_cut_runs else {}
            line = cut_line(cut.get(use["id"])) if canonical(use["name"]) == "shell" else None
            res = ToolResult(line or INTERRUPTED, is_error=True)
            with self.store.tx():
                self._finish_run(ctx, use, res, status="interrupted")
                self.store.set("same_call", None)
                if use["id"] in cut:
                    self.store.set(CUT_CALLS_KEY, {k: v for k, v in cut.items()
                                                   if k != use["id"]})
            return res






        call = f"{use['name']} {json.dumps(use['input'], sort_keys=True, ensure_ascii=False)}"
        same = self.store.get("same_call") or {}
        limit = self.s.guard_same_call_limit



        counted = use["name"] not in NOT_COUNTED
        if not counted:
            self.store.set("same_call", None)
        if counted and self.s.guard_enabled and same.get("ctx") == ctx \
                and same.get("call") == call and same.get("n", 0) >= limit:
            ending = self.store.get("turnover_asked") == ctx
            with self.store.tx():
                n = self._guard(ctx, "same_call", FACT_SAME_CALL.format(n=limit),
                                counted=not ending, first_item=self.archive.last_id() + 1)
                res = ToolResult(NOT_RUN_SAME_CALL.format(
                    n=limit,
                    count=count_clause(
                        n, self.s.guard_reset_after, not ending, unsaid(self.s)
                    )),
                    is_error=True)
                self._finish_run(ctx, use, res)
            return res

        self.live.state(
            "tool",
            tool=f"{use['name']} {json.dumps(use['input'], ensure_ascii=False)}",
            call_id=use["id"],
        )
        self.toolbox.calling = use["id"]
        try:
            with (
                self._index_while_outside(use["name"]),
                self._under_way(("call", use["name"])),
            ):
                res = self._dispatch_tool(ctx, use)
        finally:
            self.toolbox.before_handler = None
            self.toolbox.calling = None
            if canonical(use["name"]) == "shell":


                self._post_last = None
        digest = _digest(res)
        repeat = same.get("ctx") == ctx and same.get("call") == call \
            and same.get("digest") == digest
        with self.store.tx():
            self._finish_run(ctx, use, res)
            if not self.s.review_fixes and res.opens is not None:


                self._mark_read(res.opens)
            if counted:
                self.store.set("same_call", {"ctx": ctx, "call": call, "digest": digest,
                                             "n": same["n"] + 1 if repeat else 1})
        return res

    def _dispatch_tool(self, ctx: int, use: dict) -> ToolResult:
        name = use["name"]
        raw = background.reserve(self, ctx, use)
        self.toolbox.before_handler = self._check_dispatch
        self._check_dispatch()
        if self.approvals is None or raw is None:
            return background.dispatch(self, ctx, use)

        def ask(inputs: dict) -> bool:
            return (
                self._ask_permission(ctx, name, inputs)
                and use["id"] == self.toolbox.calling
                and use["name"] == name
                and json.dumps(use["input"]) == raw
            )

        return self.toolbox.run(name, use["input"], ctx, ask=ask)

    def _ask_permission(self, ctx: int, name: str, inputs: dict) -> bool:
        """Only a pending direct call may wait. The start is already durable."""
        channel = self.approvals
        call_id = self.toolbox.calling
        if channel is None or self.db.in_transaction or self.store.get("context_no") != ctx:
            return False
        self._check_dispatch()
        try:
            shown = inputs.copy()
            granted = channel.ask(ctx, call_id, name, shown, self._no_new_reply)
            self._stop_if_requested()
            return (
                granted is True
                and self.approvals is channel
                and self.toolbox.calling == call_id
                and self.store.get("context_no") == ctx
                and json.dumps(shown, allow_nan=False) == json.dumps(inputs, allow_nan=False)
            )
        except (StopRequested, KeyboardInterrupt):
            self._cancel_dispatch()
            raise
        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
            return False

    def _check_dispatch(self) -> None:
        """Only before entry to the handler is the new start known to be provisional.
        Any uncertain start, including an interrupt inside the call, stays recorded."""
        if self.stopping.is_set() or self._cut_now:
            self._cancel_dispatch()
            raise StopRequested()

    def _cancel_dispatch(self) -> None:
        self.db.execute(
            "DELETE FROM tool_runs WHERE tool_use_id=? AND status='started'",
            (self.toolbox.calling,),
        )

    def _mark_read(self, item: int) -> None:
        """A message read_mail showed the model, not read before: read from now on, with the record
        that says so (which carry.carried_mail reads). Call inside a transaction."""
        if item in mailbox.hidden_items(self.store):
            mailbox.mark_opened(self.store, item)
            self._system_item(MAIL_OPENED.format(item=item))

    def _end_first_answer(self, ctx: int, content: list[dict]) -> ToolResult:
        """The answer to the first call of the model's end tool in a context (Settings.review_fixes),
        made once the rest of the message the model is about to be shown (`content`, with the longer
        answer in its place) is known: the next request is counted as _call_model counts it,
        and when it would be past the size at which the last reply is asked for, or the gate's
        replies are used up, the answer says the next reply is the last, and that reply is
        asked for in this same message (turnover_due), so a second call is never promised
        where none can follow. Call inside a transaction."""
        last = self._last_reply_due(ctx)
        if not last:
            messages = self._messages(ctx) + [{"role": "user", "content": content}]
            system = self._request_system(ctx)
            tools = self._request_tools(ctx)
            used = self._request_tokens(ctx, system, messages, tools, probe=True)
            if not self._final_by_size(used):
                stage = self._stage_of(used)
                if stage > self._handover(ctx)["shown"]:
                    messages[-1]["content"] = content + [
                        {
                            "type": "text",
                            "text": self._stage_line(stage, used, self._request_estimated),
                        }
                    ]
                    tools = self._request_tools(ctx, with_notice=True)
                    used = self._request_tokens(ctx, system, messages, tools, probe=True)
            if self._final_by_size(used):
                last = True
                self._system_item(
                    f"the last reply of context {ctx} was asked for: the results of the "
                    f"reply that called {END} a first time would leave no further reply with tools"
                )
        if last:

            self.store.set("turnover_due", ctx)
        return ToolResult(self._end_first(last), end_call="first")

    def _end_first(self, last: bool = False) -> str:
        """The answer to a first call of the end tool; `last`: the next reply has no tools."""
        if last:
            return line_of(self.s, "end_first_last", END_FIRST_LAST)
        return line_of(self.s, "end_first", END_FIRST)

    def _finish_run(self, ctx: int, use: dict, res: ToolResult, status: str = "done") -> None:
        self.db.execute(
            "INSERT INTO tool_runs(tool_use_id, context_no, name, input, started_ts, "
            "finished_ts, status, result) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(tool_use_id) DO UPDATE SET finished_ts=excluded.finished_ts, "
            "status=excluded.status, result=excluded.result",
            (use["id"], ctx, use["name"], json.dumps(use["input"]), self.clock(),
             self.clock(), status, json.dumps(res.__dict__)))


def _available_picture(block: dict) -> bool:
    """A selected picture still has readable content when recording this result."""
    if block["type"] != "image" or not os.path.isfile(block["path"]):
        return False
    try:
        with open(block["path"], "rb") as picture:
            return bool(picture.read(1))
    except OSError:
        return False


def _message_shown(res: ToolResult, shown: str, pictures: list[dict]) -> bool:
    """Whether any of the message a read_mail result holds is in what stays of it in the
    context (`shown`): not when the room kept for a context's last reply took all of it, nor
    when it was cut to its heading."""
    lines = res.head_lines or 1
    heading = "\n".join(res.text.split("\n", lines)[:lines])
    if not res.text[len(heading) :].strip():
        return any(_available_picture(block) for block in pictures)
    if shown.startswith(res.text):
        return True
    if shown.startswith(NONE_FOR_RESERVE[: NONE_FOR_RESERVE.index("{")]):
        return False
    kept = shown.rsplit("\n[shows the first ", 1)[0]
    return bool(kept[len(heading) :].strip())


def _digest(res: ToolResult) -> str:
    """What a call returned, for the same-result rule: its text and every picture with
    it (a screenshot's text is the same each time; its picture is what came back). A
    picture that cannot be read counts as different from any other."""
    h = hashlib.sha256(res.text.encode())
    for path in res.images:
        try:
            with open(path, "rb") as f:
                h.update(hashlib.sha256(f.read()).digest())
        except OSError:
            h.update(os.urandom(16))
    return h.hexdigest()
