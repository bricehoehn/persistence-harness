"""Time passing: the model's pauses, the tick after a reply with no action, the stop
for the PC switch, and the wake text that ends each wait (the time,
mail, alarms and notes). Part of `loop.Harness`, whose
state it uses."""
from __future__ import annotations

import json
import re
import time
from typing import Optional, Sequence

from . import archive as A, save_hold
from . import background, mailbox, post, wake
from . import stop_records as SR
from .naming import second
from .text import held, one_line
from .watches import LINE_SET
from .watches import WOKE_KEY as WATCH_WOKE





PC_HELD = SR.PC_HELD


PC_HOLD_KEY = "pc_hold"

# When the model was last shown the time.
TIME_SHOWN_KEY = "time_shown"



ALARM_SOON_SECONDS = 5.0

SENT_NOW_SECONDS = 0.25




STOPPED_FOR = "you were stopped for {gap}"



MACHINE_STARTED_AGAIN = ("your machine was started again at {time}; no process that was running "
                         "on it before then is running now")


MACHINE_REPLACED = (
    "your machine was replaced by a new one at {time}; the files in /memory are "
    "from {date}, and no other file from before is on it"
)
MACHINE_REPLACED_KEY = "machine_replaced"


def pc_note(gap: str, reasons: bool = False) -> str:
    """What a stop for the PC switch, or a stop by hand, is told as: its length only;
    with `reasons` (Settings.stop_reasons, a life begun before it), as then. It
    never says who used the computer, or that anyone did."""
    if not reasons:
        return STOPPED_FOR.format(gap=gap)
    return f"you were stopped for {gap} while the computer was used for something else"


class Waiting:
    """Part of `loop.Harness`: waits, the PC switch, and the wake text."""

    def _plan_sleep(self, ctx: int, use: dict) -> tuple[float, float]:
        """When this pause began and when it ends. Remembered, so a restart resumes
        the same pause."""
        row = self.db.execute(
            "SELECT started_ts, extra FROM tool_runs WHERE tool_use_id=?", (use["id"],)).fetchone()
        if row and row["extra"]:
            planned = json.loads(row["extra"])
            return float(planned.get("from", row["started_ts"])), float(planned["until"])
        minutes = float(use["input"]["minutes"])
        since = self.clock()
        until = since + min(minutes * 60, self.s.max_sleep_seconds)
        self.db.execute(
            "INSERT INTO tool_runs(tool_use_id, context_no, name, input, started_ts, status, extra)"
            " VALUES(?,?,?,?,?, 'started', ?)",
            (use["id"], ctx, "pause", json.dumps(use["input"]), since,
             json.dumps({"until": until, "from": since})))
        return since, until

    def _wait(self, until: float, since: Optional[float] = None, kind: str = "waiting") -> str:
        """Keep the stored wall deadline across restarts. Within one run also
        cap the remaining wait by elapsed time in case the clock moves back."""
        with self._under_way("pause" if kind == "paused" else "idle"):
            reason = self._waited(until, since, kind)
            self._stop_if_requested()
            return reason

    def _waited(self, until: float, since: Optional[float], kind: str) -> str:
        start = self.clock()
        since = start if since is None else since
        deadline = time.monotonic() + (until - start)
        self.live.state(kind, until=until)
        self._post_young_looks = 0
        while True:




            self.switched.clear()
            save_hold.hold(self)
            now = self.clock()
            if now >= until or now < since or time.monotonic() >= deadline:
                return "time"

            if background.wake(self, now):
                return "event"




            if self.post is not None and self._post_due(now) and self._post_sync() \
                    and self.s.post_notice:
                return "event"


            if self.post is not None and self.s.post_notice and post.arrivals_owed(self.store):
                return "event"
            if self.peer is not None and self.peer.news():
                return "event"
            if self.control.pc_in_use():
                self._hold()
                self.live.state(kind, until=until)
                continue
            now = self.clock()
            nap = min(self.s.poll_seconds, max(0.0, until - now))
            settles = self._post_settles() if self.post is not None else None
            if settles is not None:
                nap = min(nap, max(0.02, settles - now))
            if self.s.alarm_wake_on_time:


                due = self._next_alarm()
                if due is not None:
                    nap = min(nap, max(0.02, due - now))
            if self.watches is not None:
                self._run_watches_here()
                woken, floor_ends = self._watches_wake(now)
                if woken:
                    return "event"
                if floor_ends is not None:
                    nap = min(nap, max(0.0, floor_ends - now))
            self.store.set("heartbeat", now)
            self._sleep(min(nap, max(0.0, deadline - time.monotonic())), on_switch=True)

    _now_look, _now_asked = 0.0, False

    def _sent_now(self) -> bool:
        """(Settings.mail_direct) Whether a message that waits is to be delivered now ("Send now")."""
        now = time.monotonic()
        if self.s.mail_direct and now >= self._now_look:
            self._now_look = now + SENT_NOW_SECONDS
            try:
                self._now_asked = mailbox.asked_now(self.s, self.store)
            except OSError:
                self._now_asked = False
        return self._now_asked

    def _message_first(self, ctx: int) -> bool:
        """With the mailbox: whether a message waits that the next request is to say or to show, so
        a model that works on without a pause has it too. Not a context's last request, which
        offers no tools: the next context begins with it. Nor the one that "Send now" made, for a
        message sent after that one."""
        ending = ctx in (self.store.get("turnover_asked"), self.store.get("turnover_due"))
        return bool(
            self.s.mailbox
            and not ending
            and not self.store.get(mailbox.REST_WAITS)
            and mailbox.new_mail(self.s, self.store)
            and not self._last_reply_due(ctx)
        )

    def _direct_waits(self, ctx: int) -> bool:
        """(Settings.mail_direct) Whether a message goes before a call that has not begun."""
        return self.s.mail_direct and self._message_first(ctx)

    def _watches_wake(self, now: float) -> tuple[bool, Optional[float]]:
        """Whether a watch that succeeded, not told yet, ends this wait now (set_watch): only
        when Settings.watch_floor_seconds have passed since one last did (so a noisy watch
        cannot keep the model from pausing); else (False, when that floor ends) while one waits.
        Never once a stop of any kind is asked for, the PC switch holds the model or an emergency
        stop is in force. Recheck pending requests after reading the watch and floor."""
        if not self._watches_allowed() or not self.watches.fired_untold():
            return False, None
        with self.store.tx():
            woke = self.store.get(WATCH_WOKE)
            if not self._watches_allowed():
                return False, None
            if woke is not None and woke <= now < woke + self.s.watch_floor_seconds:
                return False, woke + self.s.watch_floor_seconds
            self.store.set(WATCH_WOKE, now)
        return True, None

    def _hold(self) -> None:
        """Unload until released. Quiet holds keep only private status and the
        heartbeat. The deadline of an interrupted wait stays unchanged."""
        with self._under_way("idle"):
            self._held()

    def _held(self) -> None:
        began = self.store.get("pc_stop_began")
        if began is None:
            began = self.clock()
        self._close_unreachable(began, "the PC switch was turned on")
        quiet = self.s.quiet_pc_hold
        slot = len(self.store.get("notices", []))

        def note(at: float) -> str:
            if quiet:
                return ""
            gap = wake.fmt_span(at - began)
            notices = self.store.get("notices", [])
            notices[slot:slot + 1] = [pc_note(gap, self.s.stop_reasons)]
            self.store.set("notices", notices)
            return gap

        with self.store.tx():
            self._pause_outage(began)
            if quiet:
                self.store.set("pc_held", True)
                if self.s.compact_repeats:

                    self.db.execute(
                        "UPDATE tool_runs SET extra=json_set(extra, '$.held', 1) "
                        "WHERE context_no=? AND name='pause' AND status='started' AND json_valid(extra)",
                        (self.store.get("context_no"),),
                    )
            else:
                self._system_item(
                    *SR.record(
                        SR.PC,
                        SR.BEGAN,
                        reasons=self.s.stop_reasons,
                        with_reason=PC_HELD,
                        plain=SR.STOPPED,
                    )
                )
            self.store.set("pc_stop_began", None)
            note(self._pc_heartbeat())
            if not quiet and self.s.stop_length_exact:

                self.store.set(PC_HOLD_KEY, {"began": began, "slot": slot})
        self.report("the PC switch is on: the model is stopped")
        self.live.state("pc_in_use")
        self._stop_server_kept("the PC switch")
        while self.control.pc_in_use():
            self._sleep(self.s.poll_seconds)
            with self.store.tx():
                note(self._pc_heartbeat())
        self.report("the PC switch is off")
        if self.server:
            self._start_server()
        self._stop_if_requested()
        self._model_checked = False
        with self.store.tx():
            self._stop_if_requested()
            ended = self._pc_heartbeat()
            self._resume_outage(ended)
            if quiet:
                self.store.set("pc_held", False)
                self.store.set("refresh_after_hold", True)
                return
            self._pc_continued(note(ended))
            if self.s.stop_length_exact:
                self.store.set(PC_HOLD_KEY, None)

    def _short_stop_ended(self, continuing: bool = True) -> None:
        """A stop for PC use cut off a reply, and was over before the loop looked
        again (or the harness is ending). Preserve the cut reply notice."""
        began = self.store.get("pc_stop_began")
        if began is None:
            return
        with self.store.tx():
            self._pause_outage(began)
            ended = self._pc_heartbeat()
            self._resume_outage(ended)
            gap = wake.fmt_span(ended - began)
            self.store.set("pc_stop_began", None)
            if self.s.quiet_pc_hold:
                self.store.set("refresh_after_hold", True)
                return
            self._notice(pc_note(gap, self.s.stop_reasons))
            if continuing:
                self._pc_continued(gap)

    def _pc_heartbeat(self) -> float:
        """Commit the restart boundary with the hold notice. At release the
        outage exclusion also ends at this instant, in the same transaction."""
        now = self.clock()
        self.store.set("heartbeat", now)
        return now

    def _pc_continued(self, gap: str) -> None:
        """The record that the model continued after a stop for the PC switch (or by hand)."""
        self._system_item(*SR.record(SR.PC, SR.ENDED, reasons=self.s.stop_reasons,
                                     with_reason=SR.PC_BACK.format(gap=gap),
                                     plain=SR.CONTINUED.format(gap=gap)))

    def _idle_wake(self, ctx: int) -> None:
        """The model ended the model's turn without pausing. After a short gap the model gets the time."""
        if self.store.get("turnover_due") != ctx:
            start = self.store.get("idle_since")
            if start is None:
                start = self.clock()
                self.store.set("idle_since", start)
            self._wait(start + self.s.idle_gap_seconds, since=start)

            self.store.set("same_call", None)
        with self.store.tx():
            blocks = [{"type": "text", "text": self._wake_text(ctx)}]
            blocks += self._take_wake_pictures()
            self._append_message(ctx, "user", blocks + self._turnover_blocks(ctx))
            self.store.set("idle_since", None)

    def _clock_lines(self) -> list[str]:
        """(Settings.clock_after_results_seconds) The time, to follow tool results when the
        model has not been shown it for that long: calls that follow one another with no
        pause bring no time line of their own. It goes after the results, so what a call
        returned, and what was sent before, stay as they are. Call inside a transaction."""
        every = self.s.clock_after_results_seconds
        if not every:
            return []
        now = self.clock()
        shown = self.store.get(TIME_SHOWN_KEY)
        if shown is not None and 0 <= now - shown < every:
            return []
        self.store.set(TIME_SHOWN_KEY, now)
        return [f"[time: {wake.fmt_ts(now, self.s.shown_timezone)}]"]

    def _result_events(self, ctx: int) -> list[dict]:
        """In the result transaction, give an alarm or successful watch its usual
        time line even when calls follow one another without a pause."""
        watches = getattr(self, "watches", None)
        if (
            not self._alarm_due(self.clock())
            and (watches is None or not watches.fired_untold())
            and (self.peer is None or not self.peer.news())
        ):
            return []
        line = self._wake_text(ctx)
        return [{"type": "text", "text": line}, *self._take_wake_pictures()]

    def _watch_lines(self, now: float, starting: bool, carry: dict) -> tuple[list[str], dict]:

        old_lines = carry.get("watches", [])
        events = [line for line in old_lines if not re.fullmatch(r"watches: [0-9]+ set", line)]
        opening = starting or carry.get("watch_start") or len(events) != len(old_lines)
        count = 0
        if self.watches is not None:
            events.extend(self.watches.take_lines(now))
            if opening:
                count = len(self.watches.set_ids())
        meta = {"watches": events} if events else {}
        if count:
            meta["watch_start"] = True
            return [*events, LINE_SET.format(n=count)], meta
        return events, meta

    def _alarm_status(self) -> tuple[int, float | None]:
        """Pending count and next time for the wake, omitted together."""
        if self.s.due_alarms_only:
            return wake.HIDE_PENDING_ALARMS, None
        count, due = self.db.execute(
            "SELECT COUNT(*), MIN(due_ts) FROM alarms WHERE fired_ts IS NULL"
        ).fetchone()
        return count, due

    def _wake_text(
        self,
        ctx: int,
        *,
        trigger: str | None = None,
        carry: dict | None = None,
        extra_notes: Sequence[str] = (),
    ) -> str:
        """Build the text of a wake. Call inside a transaction: it takes in mail,
        fires alarms and clears notices, and that must happen together with the
        message that shows them.

        The start flag controls the watch count.

        `carry`: the parts of a time line this one takes the place of (its mail,
        alarms and notes, from that line's archive item), shown again in it;
        `extra_notes` are shown besides the stored notices."""
        now = self._wake_time()
        starting = trigger == "start"
        pictures: list = []


        mail = (mailbox.take_mail(self.s, self.store, self.archive, ctx, pictures)
                if self.s.mailbox else [])


        notice = self.s.mail_delivery == "notice"
        mailbox.note_arrived(self.store, [m.id for m in mail], told=True)
        self._now_look, self._now_asked = 0.0, False
        if notice:
            mailbox.add_unread(self.store, mail, pictures)
            pictures = []
        alarms = self._take_alarms(now)
        inbox_line, inbox_meta = post.notice_text(
            self.s, self.store, ctx, carry, starting=starting
        )
        notices = self._take_notices() + list(extra_notes)
        last = self.store.get("last_reply_ts")
        carry = carry or {}
        shown_mail = [] if notice else [self.archive.get(i) for i in carry.get("mail", [])] + mail

        self._wake_pictures, self._wake_mail_count = pictures, len(shown_mail)
        unread = len(mailbox.unread(self.store)) if notice else None
        shown_alarms = list(carry.get("alarms", [])) + alarms
        shown_notices = list(carry.get("notices", [])) + notices
        shown_watches, event_meta = self._watch_lines(now, starting, carry)
        if self.peer is not None:
            of_peer, peer_meta = self.peer.lines(ctx, carry)
            shown_watches, event_meta = [*shown_watches, *of_peer], {**event_meta, **peer_meta}
        if self.s.time_line_when_made:

            now = self.clock()
            if self.s.alarm_once:


                shown_alarms += self._take_alarms(now)
        pending, next_alarm = self._alarm_status()
        block = wake.now_block(
            now,
            None if last is None or (last > now and second(self.s)) else now - last,
            shown_mail,
            shown_alarms,
            shown_notices,
            self.s.shown_timezone,
            pending_alarms=pending,
            next_alarm=next_alarm,
            unread=unread,
            context=self._context_line(ctx),
            watches=shown_watches,
            mailbox=self.s.mailbox,
            inbox_line=inbox_line,


            next_seconds=bool(
                self.s.alarm_once
                and next_alarm is not None
                and wake.fmt_ts(next_alarm, self.s.shown_timezone)
                == wake.fmt_ts(now, self.s.shown_timezone)
            ),
        )
        self.store.set(TIME_SHOWN_KEY, now)
        self.archive.append(
            A.WAKE,
            A.HARNESS,
            block,
            context_no=ctx,
            searchable=False,
            meta={
                "now": True,
                "mail": [m.id for m in shown_mail],
                "alarms": shown_alarms,
                "notices": shown_notices,
                **({"unread": unread, "arrived": [m.id for m in mail]} if notice else {}),
                **event_meta,
                **inbox_meta,
            },
        )
        return block

    def _wake_time(self) -> float:
        """A new time line after a quiet release also satisfies the pending refresh."""
        if self.store.get("refresh_after_hold"):
            self.store.set("refresh_after_hold", None)
        return self.clock()

    def _refresh_now(self, ctx: int, extra_notes: Sequence[str] = (),
                     replaced: Optional[re.Pattern] = None,
                     replaced_text: Optional[str] = None, message: bool = False) -> None:
        """Called just before the model is asked: when something happened since the
        last time line the model was shown (a stop, a restart, an outage, a `message` that
        waits), the time line
        that ends what the model is about to read is made again, now, with the notes of
        it, so the first thing the model writes after a stop is written knowing of it.
        The line takes the place of the stale one when that ends the message (its
        mail, alarms and notes are kept in it; notes matching `replaced` are
        dropped, being told afresh in `extra_notes`, and so is one note that is exactly
        `replaced_text`), so two time lines never
        follow each other with nothing between; otherwise it is added at the end.
        Call inside a transaction."""
        if not (self.store.get("notices") or extra_notes or message
                or self.store.get("refresh_after_hold")):
            return
        row = self.db.execute("SELECT id, role, content FROM messages WHERE context_no=? "
                              "ORDER BY seq DESC LIMIT 1", (ctx,)).fetchone()
        if row is None or row["role"] != "user":
            return
        content = json.loads(row["content"])
        stale = self.db.execute(
            "SELECT id, text, meta FROM items WHERE context_no=? AND kind=? AND source=? "
            "ORDER BY id DESC LIMIT 1", (ctx, A.WAKE, A.HARNESS)).fetchone()
        meta = json.loads(stale["meta"]) if stale is not None and stale["meta"] else {}
        last = content[-1] if content else {}
        key = {"text": "text", "tool_result": "content"}.get(last.get("type"))
        if key and meta.get("now") and isinstance(last.get(key), str) \
                and last[key].endswith(stale["text"]):
            carry = dict(meta)
            if replaced is not None:
                carry["notices"] = [n for n in carry["notices"] if not replaced.match(n)]
            if replaced_text is not None and replaced_text in carry["notices"]:

                k = len(carry["notices"]) - 1 - carry["notices"][::-1].index(replaced_text)
                carry["notices"] = carry["notices"][:k] + carry["notices"][k + 1 :]
            fresh = self._wake_text(ctx, carry=carry, extra_notes=extra_notes)
            last[key] = last[key][: len(last[key]) - len(stale["text"])] + fresh
        else:
            content.append({"type": "text", "text": self._wake_text(ctx, extra_notes=extra_notes)})
        content += self._take_wake_pictures()
        self.db.execute("UPDATE messages SET content=? WHERE id=?",
                        (json.dumps(content, ensure_ascii=False), row["id"]))

    _wake_pictures: list = []

    def _take_wake_pictures(self) -> list[dict]:
        """The pictures that came with the mail of the last time line made, as blocks
        to follow it: a plain line for each, then the picture."""
        pictures, self._wake_pictures = self._wake_pictures, []
        if not pictures:
            return []
        explicit = self.s.review_fixes and self._wake_mail_count > 1
        blocks: list[dict] = []
        for p in pictures:
            line = (
                f"[picture {p.n} of {p.of} with the message in item {p.mail_item}]"
                if explicit or p.mail_item != pictures[-1].mail_item
                else f"[picture {p.n} of {p.of} with this message]"
            )
            blocks += [{"type": "text", "text": line},
                       {"type": "image", "path": p.path, "media_type": p.media_type}]
        return blocks

    def _next_alarm(self) -> Optional[float]:
        """When the next alarm not yet fired comes due (None: none is set)."""
        return self.db.execute("SELECT MIN(due_ts) FROM alarms WHERE fired_ts IS NULL").fetchone()[0]

    def _alarm_due(self, now: float) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM alarms WHERE fired_ts IS NULL AND due_ts <= ? LIMIT 1", (now,)).fetchone()
        return row is not None

    def _take_alarms(self, now: float) -> list[str]:
        """The alarms that came due by `now`, marked fired, as the time line shows them.
        Settings.alarm_once: also one due within its last ALARM_SOON_SECONDS when `now` is in
        the minute it is due as the time line shows it (text.fmt_ts): it is due then as far as
        anything the model is shown can tell ("time: 20:03" beside "next due 20:03"), and shown as
        still to come it came due again a moment later, once more."""
        upto = now + ALARM_SOON_SECONDS if self.s.alarm_once else now
        rows = self.db.execute(
            "SELECT id, note, due_ts FROM alarms WHERE fired_ts IS NULL AND due_ts <= ? "
            "ORDER BY due_ts", (upto,)).fetchall()
        if upto > now:
            shown_now = wake.fmt_ts(now, self.s.shown_timezone)
            rows = [r for r in rows if r["due_ts"] <= now
                    or wake.fmt_ts(r["due_ts"], self.s.shown_timezone) == shown_now]
        for r in rows:
            self.db.execute("UPDATE alarms SET fired_ts=? WHERE id=?", (now, r["id"]))



        quote = held if getattr(self.s, "quoted_in_lines", False) else (lambda t: t)
        return [f"{quote(one_line(r['note']))} "
                f"(due {wake.fmt_ts(r['due_ts'], self.s.shown_timezone)})" for r in rows]
