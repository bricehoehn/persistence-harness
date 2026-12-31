"""The model's replies: the fluid limit on each request, the call itself, what
is recorded of a reply, a reply cut off for PC use or a stop, and the loop
guard's verdicts on it. Part of `loop.Harness`, whose state it uses."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from typing import Optional

from . import archive as A
from . import mailbox, model_takeup, peer_messages, wake
from .actions import END_FIRST, END_FIRST_LAST, NOT_RUN_STOPPED, PAUSE_DEFERRED, PICTURE
from .control import write_alert
from .guard import ReplyWatcher, count_clause, stop_note, thinking_note
from .model import (
    FOR_MESSAGE,
    TEXT,
    THINKING,
    ModelDeclined,
    ModelFatal,
    ModelReply,
    ModelRetired,
    ModelUnavailable,
    NeedsOwner,
    Verdict,
)
from .naming import UNSAID_LINES, line_of, shorter, unsaid
from .outages import CANNOT_RUN, OUTAGE_NOTE
from .stops import StopRequested
from .text import CHARS_PER_TOKEN
from .tools import END, END_CONTEXT, READ_MAIL, ToolResult
from .turnover import (
    BLOCK_TOKENS,
    NONE_FOR_RESERVE,
    PICTURE_FOR_RESERVE,
    PICTURE_FOR_ROOM,
    REJECTED,
    ROLLOVER_NOTICE,
)


def backstop_fact(limits: Optional[tuple[int, int]], margin: int, exact: bool = False) -> str:
    """Where and why the harness ended the thinking of a reply (the description no
    longer says it, so the line says all of it): the size it had reached, against
    the room the reply had. Follows "the harness ended the thinking in your last
    reply" (or "of a reply", in the record). `exact`: how far short of the room, as it
    was (a context's last reply, whose thinking ends by a rule of its own)."""
    if limits is None:
        return "where it reached the size at which thinking is ended; the reply went on from there"
    thinking, room = limits
    if exact:
        return (f"when it reached {thinking:,} tokens, {room - thinking:,} tokens short of the "
                f"{room:,} tokens of room the reply had; the reply went on from there")
    if room - margin >= room // 2:
        where = f"{margin:,} tokens short of the {room:,} tokens of room the reply had"
    else:
        where = (f"half of the {room:,} tokens of room the reply had (less than "
                 f"{2 * margin:,} were left)")
    return f"when it reached {thinking:,} tokens, {where}; the reply went on from there"
CUT_AT_LIMIT = "your reply reached the room left in the context and was cut off there"

CUT_AT_SIZE = ("your reply reached the room left in the context, at {size:,} tokens, and was cut "
               "off there")
CUT_REPLY = ("a reply you were writing was cut off after {chars:,} characters{when}, "
             "and was left out of the context")
CUT_REPLY_KEPT = CUT_REPLY + "; item {item} keeps it"

FOR_PC_USE = "for PC use"
BY_A_STOP = "by a stop of the harness"
STILL_WHOLE = 0.8
EMPTY_REPLY = "a reply with no text and no action"
EMPTY_THINKING_ONLY = "a reply with thinking only: no text and no action"
NO_ANSWER = "the model server did not answer"



CUT_FOR_USE = "when the computer was needed for something else"
NOT_STARTED = "the model server could not be started"


@dataclass
class _FinalView:
    """Changes to pending results for this attempt only, until its reply settles."""

    corrected: str | None = None
    notice: str = ""
    compact: dict | None = None


@dataclass(frozen=True)
class _ReplyPlan:
    limits: tuple[int, int] | None = None
    view: _FinalView | None = None
    reach: int | None = None
    cut: bool = False


@dataclass
class _DueAlarms:
    """A rendered batch verified against the complete archived wake."""

    at: int
    batch: str
    count: int
    item: int


class Replies:
    """Part of `loop.Harness`: asking the model for a reply and recording it."""

    def _no_new_reply(self) -> bool:
        """Whether a stop is seen, so no new reply may begin: stopping set, or a stop at once
        begun (`_cut_now`, set by loop._at_once a moment before stopping is, from the switches'
        watcher's thread). Reads two flags in memory only."""
        return self.stopping.is_set() or self._cut_now

    def _begin_request(self, ctx: int, tools: list, system: list) -> int:
        if self._quiet_rollover() and system and not getattr(self, "_template_checked", False):
            with self.store.tx():
                self._record_description(ctx, system[0]["text"])


        if tools and not getattr(self, "_template_checked", False):
            if self.s.background_tools or self.store.get("template_turn_recorded"):
                with self.store.tx():
                    self._record_template_turn(ctx, tools)
            self._template_checked = True
        return self.usage.begin(self.s.model, ctx)

    def _count_turn(self, ctx, system, messages, tools, recap):
        staged = self.s.handover == "staged"
        view = None
        if staged and recap:
            tools = self._last_tools(ctx)
        used = self._request_tokens(ctx, system, messages, tools)
        if staged:
            notice = (
                self._quiet_rollover()
                and not recap
                and not unsaid(self.s)
                and not self._handover(ctx).get("notice")
                and self.s.handover_gate_tokens <= used <= self._last_reply_at()
            )
            if notice:


                tools = self._request_tools(ctx, with_notice=True)
                messages[-1]["content"].append({"type": TEXT, "text": ROLLOVER_NOTICE})
                used = self._request_tokens(ctx, system, messages, tools)


            stage_size = max(used, self.s.handover_gate_tokens) if notice else used
            added = self._handover_request(ctx, stage_size, recap, self._request_estimated)
            recap = self.store.get("turnover_asked") == ctx
            recount = added and (not notice or recap)
            messages, used, view = self._staged_request(
                ctx, system, messages, None if recount else used
            )
            if self.store.get("turnover_asked") == ctx:
                recap, tools = True, self._last_tools(ctx)

        return messages, tools, used, recap, view

    def _prepare_turn(self, ctx, turn):
        if self.stopping.is_set():
            raise StopRequested()
        if done := model_takeup.before_request(self, ctx):
            return done
        if self.s.cloud and (waits := self._cloud_waits()):
            return waits
        if self.server is not None and not self.server.running():
            failure = self._start_server()
            if failure:
                if self.control.pc_in_use():
                    return self._stopped_for_pc()
                if model_takeup.given_up(self, at_once=True):
                    return "unavailable"
                return self._unavailable(NOT_STARTED, failure)
        # Queue before reading the clock, mail and token budget. Never hold a database
        # transaction while waiting for the other member to finish a generation.
        waited = False
        if self.s.together is False:
            from . import shared_engine

            try:
                waited = turn.enter_context(shared_engine.reply_turn(
                    self.s, self._no_new_reply, lambda: self.live.state("waiting", reply_turn=True)
                ))
            except shared_engine.Unclear as error:
                return self._unavailable(NO_ANSWER, str(error))
            if waited:
                self.live.state("processing")
        with self.store.tx():




            since = self.store.get("outage_since")
            extra = (
                [self._outage_note(wake.fmt_span(self._outage_seconds(since, self.clock())))]
                if since is not None
                else []
            )
            told = self.store.get("outage_told")



            self._refresh_now(
                ctx,
                extra,
                replaced=OUTAGE_NOTE,
                replaced_text=told if isinstance(told, str) else None,
                message=self._message_first(ctx)
                or self._peer_first(ctx)
                or (waited and self._takes_messages(ctx)),
            )
            if extra:
                self.store.set("outage_told", extra[0])
            if self.store.get("turnover_due") == ctx:


                self._add_turnover_prompt(ctx)
        return None

    def _turn_room(self, ctx, used, recap):
        staged = self.s.handover == "staged"
        if staged:
            ceiling = self._handover_ceiling(ctx, recap)
        else:
            ceiling = (
                self.s.context_tokens - self.s.context_safety_tokens
                if recap
                else self.s.reply_ceiling_tokens
            )
        room = ceiling - used
        if room < self.s.min_reply_tokens:
            if recap:
                self._end_without_recap(ctx, "there was no room left in the context")
                return "closed"
            self._ask_for_recap_now(ctx)
            return "full"


        reach = ceiling
        if cap := self._output_limit():
            room, reach = min(room, cap), None if room > cap else ceiling
        margin = self.s.backstop_margin_tokens
        if unsaid(self.s):

            margin = min(margin, room // 5)
        thinking_tokens = max(room - margin, room // 2)
        if staged and recap and self.s.review_fixes:



            thinking_tokens = max(room - self._entry_tokens(), room // 4)
        return room, thinking_tokens, reach

    def _send_turn(self, ctx, system, messages, tools, budget, turn):
        used, view, room, thinking_tokens, reach = budget
        if self._no_new_reply():

            raise StopRequested()

        call_id = self._begin_request(ctx, tools, system)

        asked = self.clock()
        watcher = ReplyWatcher(self.s, self._interruption, on_piece=self.live.piece)
        watcher.call_piece = self.live.call_piece
        watcher.each = self._each_piece
        self._begun, self._may_cut = False, self.store.get("turnover_asked") != ctx

        watcher.may_begin = lambda: not self._no_new_reply()
        self.live.reply_begins()
        self._reply_cut_at_once = False
        self._reply_watcher = watcher
        options = self._cloud_options(ctx, used) if self.s.cloud else {}
        sent = time.monotonic()
        if not self._no_new_reply():



            self.model_state.asking()
        try:
            # Release before any retry delay, including after a failed stream.
            with turn.pop_all(), self._under_way("reply"):
                if self._no_new_reply():




                    raise StopRequested()
                reply = self.model.create(
                    model=self.s.model,
                    system=system,
                    messages=messages,
                    tools=tools,
                    max_tokens=room,
                    thinking_tokens=thinking_tokens,
                    watch=watcher,
                    **options,
                )
        except StopRequested:
            self.usage.drop(call_id)
            raise
        except ModelRetired as e:
            self.usage.drop(call_id)


            return self._fatal(
                "the model is no longer served", f"{self.s.model}: {e}", told=CANNOT_RUN
            )
        except ModelFatal as e:
            self.usage.drop(call_id)
            return self._rejected(ctx, str(e))
        except NeedsOwner as e:
            self.usage.drop(call_id)
            return self._owner_needed(e)
        except ModelDeclined:
            self.usage.drop(call_id)
            return self._declined()
        except ModelUnavailable as e:
            self.usage.drop(call_id)
            if self._cut_now:

                raise StopRequested() from None
            if self.control.pc_in_use():


                return self._stopped_for_pc()
            if self.s.cloud and (broken := self._passing(e)):
                return self._owner_needed(broken)
            return self._unavailable(
                NO_ANSWER,
                str(e),
                ctx=ctx,
                request=[ctx, len(messages)],
                least=e.wait_seconds,
            )
        finally:
            self._reply_done()

        self._available_again(asked)
        if self.s.cloud:
            self._cloud_answered()
        self._first_reply_after_start(reply, watcher, sent)
        if reply.stopped and reply.stopped.kind == "hold":
            self._cut_reply(ctx, call_id, reply)
            return "held"
        if reply.stopped and reply.stopped.kind == FOR_MESSAGE:
            plan = _ReplyPlan((thinking_tokens, room), view, reach, cut=True)
            self._cut_for_message(ctx, call_id, reply, used, plan)
            return "model"
        if lost := self._beginning_lost(ctx, reply):
            self.usage.drop(call_id)
            return self._fatal("the model server is not usable", lost, told=CANNOT_RUN)
        self._record_reply(
            ctx,
            call_id,
            reply,
            used,
            _ReplyPlan((thinking_tokens, room), view, reach),
        )
        return "model"

    def _cloud_options(self, ctx, used):
        """What the client of a cloud model takes beside the rest: the size, for the most that the
        request can cost, whose pictures are kept, and for a context's last reply that no tool may
        be called."""
        last = self.s.history_as_sent and self.store.get("turnover_asked") == ctx
        return {"input_tokens": used, "context": ctx, **({"tool_choice": "none"} if last else {})}

    def _call_model(self, ctx: int) -> str:
        with ExitStack() as turn:
            return self._ask_on_turn(ctx, turn)

    def _ask_on_turn(self, ctx, turn):
        waiting = self._prepare_turn(ctx, turn)
        if waiting:
            return waiting
        system = self._request_system(ctx)
        messages = self._messages(ctx)
        tools = self._request_tools(ctx)

        recap = self.store.get("turnover_asked") == ctx
        try:
            if not self._model_checked:
                self.model.check()
                self._model_checked = True
            messages, tools, used, recap, view = self._count_turn(
                ctx, system, messages, tools, recap
            )
        except ModelFatal as e:
            return self._fatal("the model server is not usable", str(e), told=CANNOT_RUN)
        except NeedsOwner as e:
            return self._owner_needed(e)
        except ModelUnavailable as e:
            turn.close()
            if self.control.pc_in_use():
                return self._stopped_for_pc()
            return self._unavailable(NO_ANSWER, str(e))

        allowance = self._turn_room(ctx, used, recap)
        if isinstance(allowance, str):
            return allowance
        room, thinking_tokens, reach = allowance
        return self._send_turn(
            ctx, system, messages, tools, (used, view, room, thinking_tokens, reach), turn
        )

    def _stopped_for_pc(self) -> str:
        """The model server was stopped for the PC switch while it started or read a
        request: nothing of a reply had been written, so nothing is cut. The stop
        is told from this moment, as for a cut reply; the next step holds."""
        if self.store.get("pc_stop_began") is None:
            self.store.set("pc_stop_began", self.clock())
        self._model_checked = False
        self.report(
            "the external model request was interrupted for PC use"
            if self.s.external_inference and self.server is None
            else "the model server was stopped for PC use before a reply was written"
        )
        return "held"

    def _cut_reply(self, ctx: int, call_id: int, reply: ModelReply) -> None:
        """A reply was interrupted for the owner's use of the PC, or by a stop by
        hand. The half-written reply is not part of the model's context and is asked for
        again; what had been written is kept as an item of its own, and the model's next
        wake says that it was cut off, however short the stop."""
        self.usage.drop(call_id)
        written = [b[b["type"]] for b in reply.content
                   if b["type"] in (THINKING, TEXT) and b.get(b["type"])]
        partial = sum(len(w) for w in written)
        why = reply.stopped.fact
        finished = self.s.stop_record_kind and why == BY_A_STOP and reply._finished_at_hold
        if why == BY_A_STOP:
            self._reply_cut_at_once = not finished


        quiet = why == FOR_PC_USE and self.s.quiet_pc_hold
        when = f" {CUT_FOR_USE}" if self.s.stop_reasons and not quiet else ""
        with self.store.tx():
            item = None
            if written:


                item = self.archive.append(A.CUT_REPLY, A.SELF, "\n\n".join(written),
                                           context_no=ctx, searchable=False,
                                           meta={"partial": reply.content, "why": why})
            kept = f" and item {item} keeps it" if item else ""
            if finished:
                line = "a reply was left out of the context" + kept
                self._system_item(line)
                self._notice(line)
            else:
                self._system_item(
                    f"a reply was cut off after {partial:,} characters{when}; it was "
                    f"left out of the context" + kept
                )
                self._notice(
                    CUT_REPLY_KEPT.format(chars=partial, when=when, item=item)
                    if item
                    else CUT_REPLY.format(chars=partial, when=when)
                )
            if why == FOR_PC_USE and self.store.get("pc_stop_began") is None:
                self.store.set("pc_stop_began", self.clock())
        self.report(f"a reply was interrupted {why}; it was left out of the context")

    _begun = _may_cut = False

    def _each_piece(self) -> Verdict | None:
        """After every piece of a reply being written. From the first on, the model has what it was
        given. "Send now" (Settings.mail_direct) ends the reply here, except the last of a context,
        whose text is what the next context begins with."""
        if not self._begun:
            self._begun = True
            with suppress(sqlite3.Error):
                mailbox.note_reply_begun(self.store)
                peer_messages.reply_begun(self.store)
        return Verdict(FOR_MESSAGE) if self._may_cut and self._sent_now() else None

    def _cut_for_message(
        self, ctx: int, call_id: int, reply: ModelReply, used: int, plan: _ReplyPlan
    ) -> None:
        """What was written stays, in the archive marked as cut off and in the context as the
        reply that it is; the message then ends the wait after it at once. Its calls, whole or half,
        are not carried out: only the archive keeps them, so none is left without a result. With
        nothing written, the message goes into the request that is made again (_prepare_turn)."""
        reply.stopped = None
        with self.store.tx():
            if any(b.get(b["type"]) for b in reply.content):
                self._record_reply(ctx, call_id, reply, used, plan)
            else:
                self.usage.drop(call_id)
            if reply.unrun:
                self.archive.append(
                    A.CUT_REPLY,
                    A.SELF,
                    "\n".join(reply.unrun),
                    context_no=ctx,
                    searchable=False,
                    meta={"why": FOR_MESSAGE},
                )
        self._log(f"context {ctx}: a reply was cut off for a message sent with Send now")

    _request_estimated = False

    def _staged_request(
        self, ctx: int, system: list, messages: list, used: int | None
    ) -> tuple[list, int, _FinalView | None]:
        """Recount after a stage change or a correction to the pending first answer."""
        recap = self.store.get("turnover_asked") == ctx
        if used is None:
            messages = self._messages(ctx)
            tools = self._last_tools(ctx) if recap else self._request_tools(ctx)
            used = self._request_tokens(ctx, system, messages, tools)

            if not recap and self._final_by_size(used):
                self._handover_request(ctx, used, False, self._request_estimated)
                recap = True
                messages = self._messages(ctx)
                used = self._request_tokens(ctx, system, messages, self._last_tools(ctx))
        if not recap:
            return messages, used, None
        view = _FinalView(corrected=self._correct_first_end(messages))
        if view.corrected:
            used = self._request_tokens(ctx, system, messages, self._last_tools(ctx))
        messages, used = self._reserve_last_reply(ctx, system, messages, used, view)
        if self.s.alarm_item_fallback and used > self._final_input_limit():
            messages, used = self._fit_alarm_wakes(ctx, system, messages, used, view)
        return messages, used, view

    def _correct_first_end(self, messages: list) -> str | None:
        """The answer to a first end call in the last message says that no second can follow."""
        if len(messages) < 2:
            return None
        ends = {
            b["id"] for b in messages[-2]["content"] if b["type"] == "tool_use" and b["name"] == END
        }
        for block in messages[-1]["content"]:
            if block.get("tool_use_id") in ends and block.get("content") == self._end_first():
                block["content"] = self._end_first(last=True)
                return block["tool_use_id"]
        return None

    def _as_first_asked(self, ctx: int, seqs: list[int], messages: list) -> None:
        """Asked once more for its text to keep, the model sees what came before as in the request
        that asked first (_settling)."""
        self._correct_first_end(messages[:-2])
        view = self.store.get(f"compact_view:{ctx}")
        if not view:
            return
        sent = self.archive.get(view).meta
        at = seqs.index(sent["seq"])
        messages[at]["content"] = sent["content"]
        call = messages[at - 1]
        call["content"] = [b for b in call["content"] if b.get("id") not in sent["omitted"]]

    def _final_input_limit(self) -> int:
        return self.s.context_tokens - self.s.context_safety_tokens - self.s.handover_reserve_tokens

    def _alarm_batches(self, ctx: int, messages: list):
        """Only on pending time lines, including pauses paired with their calls."""
        pauses = {
            b["id"]
            for b in (messages[-2]["content"] if len(messages) > 1 else [])
            if b["type"] == "tool_use" and b["name"] == "pause"
        }
        for i, block in enumerate(messages[-1]["content"]):
            if block["type"] == "text":
                key = "text"
            elif block.get("tool_use_id") in pauses:
                key = "content"
            else:
                continue
            due = self._due_alarms(ctx, block[key])
            if due:
                yield i, key, due

    def _fit_alarm_wakes(
        self, ctx: int, system: list, messages: list, used: int, view: _FinalView
    ) -> tuple[list, int]:
        """Only after ordinary results have been fitted. Keep the complete pending
        wake for retries. A settled reply records the actual view, as for results."""
        blocks = list(messages[-1]["content"])
        notices = []
        for i, key, due in self._alarm_batches(ctx, messages):
            reference = f"{due.count} due; notes and due times in archive item {due.item}"
            if len(due.batch.encode()) <= len(reference):
                continue
            body = blocks[i][key]
            shown = body[: due.at] + reference + body[due.at + len(due.batch) :]
            blocks[i] = {**blocks[i], key: shown}
            notices.append("alarms: " + reference)
        if not notices:
            return messages, used
        candidate = messages[:-1] + [{**messages[-1], "content": blocks}]
        count = self._request_tokens(ctx, system, candidate, self._last_tools(ctx))
        if self._request_estimated and view.compact and view.compact["omitted"]:
            count = max(count, self._result_estimate(ctx, blocks))
        if count >= used:
            return messages, used
        view.notice = "\n".join(filter(None, [view.notice, *notices]))
        details = view.compact or {"compact_results": {}, "omitted": []}
        view.compact = {**details, "content": blocks}
        return candidate, count

    def _due_alarms(self, ctx: int, body: str) -> _DueAlarms | None:
        """Match the whole archived time line, including any mail."""
        at = 0 if body.startswith(wake.NOW_LINE) else body.find("\n" + wake.NOW_LINE) + 1
        timeline = body[at:]
        if not timeline.startswith(wake.NOW_LINE) or "\nalarms: " not in timeline:
            return None
        row = self.db.execute(
            "SELECT id, meta FROM items WHERE context_no=? AND kind=? AND source=? "
            "AND text=? ORDER BY id DESC LIMIT 1",
            (ctx, A.WAKE, A.HARNESS, timeline),
        ).fetchone()
        if not row:
            return None
        meta = json.loads(row["meta"] or "{}")
        due = meta.get("alarms")
        if not meta.get("now") or not due:
            return None
        before, marker, after = timeline.partition("\nalarms: ")
        batch = "; ".join(due)
        if not after.startswith(batch):
            return None
        return _DueAlarms(at + len(before) + len(marker), batch, len(due), row["id"])

    def _reserve_last_reply(
        self, ctx: int, system: list, messages: list, used: int, view: _FinalView
    ) -> tuple[list, int]:
        """Check the actual last request including wrappers and supplementary lines.
        Only the pending results can shrink. Keep the recorded exchange and archive intact.
        """
        limit = self._final_input_limit()
        if used <= limit or len(messages) <= 1:
            return messages, used
        reply, answer = messages[-2:]
        calls = {b["id"]: b["name"] for b in reply["content"] if b["type"] == "tool_use"}
        if not calls:
            return messages, used
        compact, reduced, pictures = self._compact_results(ctx, calls, answer["content"])
        if not reduced:
            return messages, used



        best, size = messages, used
        for pairs in (False,) if self.s.history_as_sent else (False, True):
            skip = set(reduced) if pairs else set()
            kept = [b for b in reply["content"] if b.get("id") not in skip]
            results = [b for b in compact if b.get("tool_use_id") not in skip]
            what = "calls and their results" if pairs else "result texts"
            if pictures:
                what += " and some pictures or picture notices"
            first, last = min(reduced.values()), max(reduced.values())
            where = f"item {first}" if first == last else f"items {first} to {last}"
            line = line_of(
                self.s,
                "left_out",
                "[left out for the last reply: {what}. Results in archive {where}.]",
            ).format(what=what, where=where)
            at = sum(b["type"] == "tool_result" for b in results)
            results.insert(at, {"type": "text", "text": line})
            candidate = messages[:-2] + [{**reply, "content": kept}, {**answer, "content": results}]
            count = self._request_tokens(ctx, system, candidate, self._last_tools(ctx))
            if self._request_estimated and pairs:
                count = max(count, self._result_estimate(ctx, results))
            if count < size:
                best, size = candidate, count
                view.notice = line
                view.compact = {
                    "compact_results": reduced,
                    "omitted": sorted(skip),
                    "content": results,
                }
            if size <= limit:
                break
        return best, size

    def _compact_results(self, ctx: int, calls: dict, blocks: list) -> tuple[list, dict, bool]:
        """Replace pending ordinary results with archive references. Keep notices,
        delivered mail, wakes, and first end answers in full."""
        items = {}
        for item, call in self.db.execute(
            "SELECT id, json_extract(meta,'$.tool_use_id') FROM items "
            "WHERE context_no=? AND kind=? ORDER BY id DESC",
            (ctx, A.OBSERVATION),
        ):
            if call in calls:
                items.setdefault(call, item)
                if len(items) == len(calls):
                    break
        compact = []
        reduced = {}
        pictures = False
        for index, block in enumerate(blocks):
            if block.get("text") in (PICTURE_FOR_ROOM, PICTURE_FOR_RESERVE, PICTURE):
                pictures = True
                continue
            if block["type"] == "image" and index and blocks[index - 1].get("text") == PICTURE:
                continue
            key = block.get("tool_use_id")
            if key in items and not _retain_result(calls[key], block):
                reduced[key] = items[key]
                block = {**block, "content": f"[item {items[key]}]"}
            compact.append(block)
        return compact, reduced, pictures

    def _result_estimate(self, ctx: int, blocks: list) -> int:
        """No count available. Allow a token per byte plus wrappers, without credit
        for omitted calls or the removed tool definitions."""
        return (self._size_after_reply(ctx) or 0) + sum(
            BLOCK_TOKENS
            + (
                self.s.screenshot_tokens
                if b["type"] == "image"
                else len((b.get("text") or b.get("content") or "").encode())
            )
            for b in blocks
        )

    def _request_tokens(
        self, ctx: int, system: list, messages: list, tools: list, *, probe: bool = False
    ) -> int:
        """How many tokens the next request holds: counted by the server when it
        can, otherwise the last reply's reported size plus a guess for the rest."""
        exact = self.model.count_tokens(
            model=self.s.model, system=system, messages=messages, tools=tools
        )
        self._request_estimated = exact is None
        if exact is not None:
            used = exact
        elif self.s.auto_context and self.s.external_inference:
            used = self._byte_estimate(system, messages, tools)
            if getattr(self.model, "reports_size", False):
                used = min(used, self._reported_estimate(ctx, messages, used))
        else:
            used = self._estimate_request(ctx, system, messages, tools, probe=probe)
        if (
            self.s.auto_context
            and used > self.s.last_reply_at()
            and not any(message["role"] == "assistant" for message in messages)
        ):
            raise ModelFatal("The opening request leaves insufficient space for a normal reply.")
        return used

    def _output_limit(self):
        if self.s.external_inference:
            return getattr(self.model, "max_output_tokens", None) or self.s.max_output_tokens
        return self.s.max_output_tokens

    def _reported_estimate(self, ctx, messages, otherwise):
        """The size the engine reported with the last reply, and a token for every byte that came
        since. What the harness changes in what was sent before only makes it smaller. For engines
        whose reports were found to be whole (own_engine.FOUND)."""
        known = self.store.get("context_size")
        joined = self._quiet_rollover() and not getattr(self.s, "history_as_sent", False)
        if not known or known["ctx"] != ctx or not known["tokens"] or joined:
            return otherwise
        rest = messages[known["messages"] :]
        size = len(json.dumps(rest, ensure_ascii=False).encode())
        return known["tokens"] + size + self.s.screenshot_tokens * _pictures_in(rest)

    def _beginning_lost(self, ctx, reply):
        """A server started anew with a smaller window can cut off the beginning without a word.
        Within a context a request only grows, but for the last one, which offers no tools."""
        known = self.store.get("context_size") or {}
        told = (reply.usage or {}).get("input_tokens")
        if getattr(self.s, "cloud", False):
            return ""
        if not getattr(self.model, "reports_size", False) or known.get("ctx") != ctx or not told:
            return ""
        before = known.get("asked") or 0
        if told >= before * STILL_WHOLE or self.store.get("turnover_asked") == ctx:
            return ""
        return (
            f"The server read {told} tokens of a request that had {before} before and only grew, so"
            f" it leaves out the beginning. Start it with a window of {self.s.context_tokens}"
            " tokens, then start the run again. This reply was not kept."
        )

    def _byte_estimate(self, system, messages, tools):
        """Recount the actual candidate on every edit, including the tool-free handover.

        A byte per token is conservative for ordinary byte-fallback tokenizers.
        The configured safety margin covers unobserved template overhead.
        """
        if self.s.external_inference and not getattr(self.model, "keeps_thinking", False):

            messages = [
                {**m, "content": [b for b in m["content"] if b["type"] != THINKING]}
                for m in messages
            ]
        size = len(json.dumps([system, messages, tools], ensure_ascii=False).encode())
        return size + self.s.screenshot_tokens * _pictures_in(messages)

    def _estimate_request(self, ctx, system, messages, tools, *, probe=False):
        known = self.store.get("context_size")


        pictures = self.s.screenshot_tokens if self.s.review_fixes else 0
        if self._quiet_rollover():



            from .local_client import LocalModel

            if not probe and isinstance(self.model, LocalModel) and not self.s.external_inference:
                raise ModelUnavailable("the request could not be counted")



            if known and known["ctx"] == ctx and messages and messages[-1]["role"] == "user":
                extra = 64
                if not known.get("notice"):
                    extra += sum(
                        len(json.dumps(t).encode()) for t in tools if t["name"] == END_CONTEXT
                    )
                return self._result_estimate(ctx, messages[-1]["content"]) + extra
            return len(json.dumps([system, messages, tools]).encode()) + (
                self.s.screenshot_tokens * _pictures_in(messages)
            )
        if known and known["ctx"] == ctx:
            rest = messages[known["messages"] :]
            base = known["tokens"] + pictures * _pictures_in(rest)
            size = len(json.dumps(rest).encode())
            if (
                self.s.handover == "staged"
                and rest
                and any(b["type"] == "tool_result" for b in rest[-1]["content"])
            ):
                upper = self._result_estimate(ctx, rest[-1]["content"])
                if upper > self._reserve_floor():
                    return max(base + size // CHARS_PER_TOKEN, upper)
        else:
            rest = messages
            base = pictures * _pictures_in(messages)
            size = len(json.dumps([system, messages, tools]).encode())
        estimate = base + size // CHARS_PER_TOKEN
        if (
            self.s.handover == "staged"
            and self.s.alarm_item_fallback
            and rest
            and base + size > self._reserve_floor()
        ):



            for _, _, due in self._alarm_batches(ctx, messages):
                size -= len(json.dumps(due.batch)) - 2
                base += len(due.batch.encode())
            upper = base + size // CHARS_PER_TOKEN
            if upper > self._reserve_floor():
                return max(estimate, upper)
        return estimate

    def _thinking_notice(self, ctx: int, fact: str, count: str) -> None:
        notice = thinking_note(fact, count)
        self._notice(notice)

        previous = line_of(
            self.s,
            "thinking_ended",
            f"the harness ended the thinking in a reply in context {ctx}: {{fact}}",
        ).format(fact=fact)
        self.store.set("thinking_notice", {"current": notice, "previous": previous})

    def _confirm_result_prefixes(self, ctx: int, view: _FinalView | None) -> None:
        """Confirm only results retained in the request that got this reply.
        A note and a reply can have identical timestamps. Use the last committed
        notes version inside this writer transaction as the ordering boundary.
        """
        row = self.db.execute(
            "SELECT seq, role, content FROM messages WHERE context_no=? ORDER BY seq DESC LIMIT 1",
            (ctx,),
        ).fetchone()
        if row is None or row["role"] != "user":
            return
        compact = view.compact if view else None
        blocks = compact["content"] if compact else json.loads(row["content"])
        reduced = compact["compact_results"] if compact else {}
        self.db.executemany(
            "UPDATE tool_runs SET extra=json_set(extra, '$.settled_after_version', "
            "(SELECT COALESCE(MAX(id), 0) FROM notes_versions)) "
            "WHERE tool_use_id=? AND context_no=? AND json_extract(extra, '$.result_seq')=? "
            "AND json_extract(extra, '$.settled_after_version') IS NULL",
            (
                (block["tool_use_id"], ctx, row["seq"])
                for block in blocks
                if block.get("type") == "tool_result" and block["tool_use_id"] not in reduced
            ),
        )

    @contextmanager
    def _settling(self, ctx: int, view: _FinalView | None):
        """Commit the effective view only with a reply, never on a failed attempt."""
        with self.store.tx():
            self._confirm_result_prefixes(ctx, view)
            if view and view.corrected:
                self._shown(
                    ctx, [self._end_first(last=True)], meta={"first_answer_for": view.corrected}
                )
            if view and view.compact:
                seq = self.db.execute(
                    "SELECT MAX(seq) FROM messages WHERE context_no=?", (ctx,)
                ).fetchone()[0]
                item = self.archive.append(
                    A.WAKE,
                    A.HARNESS,
                    view.notice,
                    context_no=ctx,
                    searchable=False,
                    meta={"shown": True, "seq": seq, **view.compact},
                )
                self.store.set(f"compact_view:{ctx}", item)
            yield

    def _archive_reply(self, ctx, reply, size, stamp_id, cut=False):
        mark = {"cut": FOR_MESSAGE} if cut else {}
        measured = {"ctx": ctx, "tokens": size, "messages": self._message_count(ctx)}
        if self._quiet_rollover():
            measured["notice"] = bool(self._handover(ctx).get("notice"))
        if getattr(self.model, "reports_size", False):
            measured["asked"] = (reply.usage or {}).get("input_tokens") or 0
        self.store.set("context_size", measured)
        for b in reply.content:
            kind = b["type"]
            if kind == TEXT and b["text"]:
                self.archive.append(
                    A.THOUGHT,
                    A.SELF,
                    b["text"],
                    context_no=ctx,
                    meta={"stamp": stamp_id, **mark},
                )
            elif kind == THINKING and b["thinking"]:
                self.archive.append(
                    A.THOUGHT,
                    A.SELF,
                    b["thinking"],
                    context_no=ctx,
                    meta={"thinking": True, "stamp": stamp_id, **mark},
                )
            elif kind == "tool_use":
                self.archive.append(
                    A.ACTION,
                    A.SELF,
                    f"{b['name']} {json.dumps(b['input'], ensure_ascii=False)}",
                    context_no=ctx,
                    meta={"tool_use_id": b["id"], "tool": b["name"], "stamp": stamp_id},
                )

    def _reply_guard(self, ctx, reply, first_item, limits, recap):
        verdicts = [v for v in (reply.thinking_closed, reply.stopped) if v]

        if reply.backstop:
            fact = backstop_fact(
                None if self._quiet_rollover() else limits,
                self.s.backstop_margin_tokens,
                bool(recap and self.s.handover == "staged" and self.s.review_fixes),
            )
            self._guard(
                ctx, "backstop", fact, counted=False, first_item=first_item, stream=THINKING
            )
            self._notice(f"the harness ended the thinking in your last reply {fact}")
        counts: dict[int, str] = {}
        for verdict in verdicts:
            stream = verdict.stream or THINKING
            self._closed_in_place = verdict is reply.thinking_closed
            n = self._guard(
                ctx,
                "circling",
                verdict.fact,
                counted=not recap,
                first_item=first_item,
                stream=stream,
                clean_chars=verdict.clean_chars if stream == THINKING else None,
            )
            counts[id(verdict)] = count_clause(
                n, self.s.guard_reset_after, not recap, unsaid(self.s)
            )
        if reply.thinking_closed:
            self._thinking_notice(
                ctx, reply.thinking_closed.fact, counts[id(reply.thinking_closed)]
            )
        return counts

    def _answer_stopped(self, ctx, reply, uses, counts, recap):
        if recap:
            if reply.stopped:
                self.store.set(
                    "recap_bad",
                    {"ctx": ctx, "why": f"the reply was stopped because {reply.stopped.fact}"},
                )


                self.store.set("stopped_reply", ctx)
        elif reply.stopped:


            blocks = []
            for b in uses:
                res = ToolResult(NOT_RUN_STOPPED)
                self._finish_run(ctx, b, res)
                blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": b["id"],
                        "content": self._archive_result(ctx, b, res),
                    }
                )
            blocks += self._shown(
                ctx, [stop_note(reply.stopped.fact, bool(uses), counts[id(reply.stopped)])]
            )
            self._append_message(ctx, "user", blocks + self._turnover_blocks(ctx))

    def _after_size(self, ctx, recap, size, reach, reply):
        cut_off = reply.stop_reason == "max_tokens"
        usage = reply.usage or {}
        if self.s.handover == "staged":
            self._handover_after_reply(ctx, recap)
        elif size >= self.s.turnover_tokens and not recap:
            self.store.set("turnover_due", ctx)
        if cut_off and not recap:

            self._system_item(
                "a reply was cut off"
                if self.s.cloud
                else "a reply reached the room left in the context and was cut off"
            )
            self._notice(
                CUT_AT_SIZE.format(size=size)
                if reach is not None
                and not self._quiet_rollover()
                and shorter(self.s)
                and all(usage.get(key) for key in ("input_tokens", "output_tokens"))
                else line_of(self.s, "cut_off", CUT_AT_LIMIT)
            )

    def _record_reply(
        self,
        ctx: int,
        call_id: int,
        reply: ModelReply,
        used: int,
        plan: _ReplyPlan | None = None,
    ) -> None:
        """`limits`: the size at which the thinking of this reply was to be ended, and
        the room the reply had, both in tokens (for the line that says so). `view` records
        changes to pending results that were included in this request.
        `reach`: the size the context could reach with it (the line of a reply cut off there
        says it, with the shorter wording: naming.shorter)."""
        plan = plan or _ReplyPlan()
        limits, view, reach = plan.limits, plan.view, plan.reach
        usage = reply.usage or {}
        size = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
        if not usage.get("input_tokens") or (reply.content and not usage.get("output_tokens")):


            size = (
                int(usage.get("input_tokens") or used)
                + len(json.dumps(reply.content, ensure_ascii=False)) // CHARS_PER_TOKEN
            )
        has_text = any(b["type"] == TEXT and b["text"].strip() for b in reply.content)
        uses = [b for b in reply.content if b["type"] == "tool_use"]
        has_thinking = any(b["type"] == THINKING and b["thinking"].strip() for b in reply.content)
        recap = self.store.get("turnover_asked") == ctx
        verdicts = [v for v in (reply.thinking_closed, reply.stopped) if v]
        cut_off = reply.stop_reason == "max_tokens"
        with self._settling(ctx, view):
            stamp_id = self._stamp_id()
            self.usage.finish(call_id, usage, seconds=reply.seconds, stamp_id=stamp_id)
            self.health.note_reply(usage)
            mailbox.note_reply_begun(self.store)
            peer_messages.reply_begun(self.store)
            self.store.set("last_reply_ts", self.clock())
            self.store.set("rejected_streak", 0)
            first_item = self.archive.last_id() + 1
            self._append_message(ctx, "assistant", reply.content)
            self._archive_reply(ctx, reply, size, stamp_id, plan.cut)
            self.store.set("cut_off", cut_off)
            self._after_size(ctx, recap, size, reach, reply)
            counts = self._reply_guard(ctx, reply, first_item, limits, recap)
            if not (verdicts or has_text or uses or recap or plan.cut):


                self._system_item(
                    EMPTY_THINKING_ONLY if has_thinking else EMPTY_REPLY, meta={"empty_reply": True}
                )

            self._answer_stopped(ctx, reply, uses, counts, recap)

    def _guard(self, ctx: int, kind: str, fact: str, *, counted: bool, first_item: int,
               stream: Optional[str] = None, clean_chars: Optional[int] = None) -> int:
        """Record one act of the loop guard, with the stream it acted on (none
        for a repeated call). Enough counted ones end the context. Returns how
        many counted ones this context has had, this one included."""
        self.db.execute(
            "INSERT INTO guard_log(ts, context_no, kind, fact, counted, first_item, clean_chars, "
            "stream) VALUES(?,?,?,?,?,?,?,?)",
            (self.clock(), ctx, kind, fact, 1 if counted else 0, first_item, clean_chars, stream))
        self._system_item(_guard_record(kind, fact, stream,
                                        in_place=kind == "circling" and stream == THINKING
                                        and self._closed_in_place))
        n = self.db.execute("SELECT COUNT(*) FROM guard_log WHERE context_no=? AND counted=1",
                            (ctx,)).fetchone()[0]
        if counted and n == 1:


            seq = self.db.execute("SELECT MAX(seq) FROM messages WHERE context_no=? AND "
                                  "role='assistant'", (ctx,)).fetchone()[0]
            self.store.set(f"repeat_began:{ctx}", seq)
        if counted and n >= self.s.guard_reset_after and self.store.get("turnover_asked") != ctx:
            self.store.set("guard_reset", ctx)
            self.store.set("turnover_due", ctx)
        return n

    def _rejected(self, ctx: int, detail: str) -> str:
        """The server refused a request as it was (a 4xx answer), which sending it
        again cannot change. The context is ended without a journal entry, the model is
        told why in the next one, the owner gets an alert, and the life goes on.
        Several contexts in a row ended this way stop the life."""
        if model_takeup.given_up(self, at_once=True):
            return "unavailable"
        streak = int(self.store.get("rejected_streak", 0)) + 1
        with self.store.tx():
            self.store.set("rejected", ctx)
            self.store.set("rejected_streak", streak)
            self._system_item(f"context {ctx} could not be run any further and was ended")
            self.store.set("recap_bad", {"ctx": ctx, "why": REJECTED})
            self.store.set("recap_tries", self.s.recap_retries)
            self.store.set("turnover_asked", ctx)
            self._append_message(ctx, "assistant", [])
        self._close_context(ctx, {"content": []}, rejection_detail=detail)
        self._log(f"context {ctx}: a request was rejected by the model server: {detail}")
        write_alert(
            self.s.data_dir,
            f"context {ctx} was ended: the model server rejected a "
            f"request ({detail}); the life goes on",
        )
        self.report(f"the model server rejected a request; context {ctx} is ended")
        return "closed"

    _closed_in_place = False

    def _stamp_id(self) -> int:
        """The id of the record of what is answering now (model file, build, settings)."""
        text = json.dumps(self.model.stamp(), sort_keys=True, ensure_ascii=False)
        if self._stamp and self._stamp[0] == text:
            return self._stamp[1]
        self.db.execute("INSERT OR IGNORE INTO stamps(ts, json) VALUES(?,?)", (self.clock(), text))
        stamp_id = int(self.db.execute("SELECT id FROM stamps WHERE json=?", (text,)).fetchone()[0])
        self._stamp = (text, stamp_id)
        return stamp_id

    def _interruption(self) -> Optional[str]:
        """Why a reply being written must be cut off now, if it must. A gentle stop
        lets it finish; a stop at once (`loop._at_once`) cuts it."""
        if self.stopping.is_set() and self._cut_now:
            return BY_A_STOP
        if self.control.pc_in_use():
            return FOR_PC_USE
        return None


_END_ANSWERS = (
    END_FIRST, END_FIRST_LAST, UNSAID_LINES["end_first"], UNSAID_LINES["end_first_last"]
)


def _retain_result(name: str, block: dict) -> bool:
    content = block["content"]
    if name == READ_MAIL:
        return bool(block.get("harness_lines")) and not content.startswith(
            NONE_FOR_RESERVE.partition("{")[0]
        )
    if name == "pause":
        return content.startswith(wake.NOW_LINE) or content in PAUSE_DEFERRED
    return name == END and content in _END_ANSWERS


def _pictures_in(messages: list) -> int:
    return sum(1 for m in messages for b in m.get("content") or []
               if isinstance(b, dict) and b.get("type") == "image")


def _guard_record(kind: str, fact: str, stream: Optional[str], in_place: bool) -> str:
    """The harness's record of an act of the loop guard, in the words of the model's
    description (the model can read it)."""
    if kind == "backstop":
        return f"the harness ended the thinking of a reply {fact}"
    if kind == "same_call":
        return fact
    if in_place:
        return f"the harness ended the thinking of a reply in place: {fact}"
    return f"the harness stopped a reply{' in its thinking' if stream == THINKING else ''}: {fact}"
