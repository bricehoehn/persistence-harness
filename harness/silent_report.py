"""Owner-only JSON. Supply one consistent, authorized offline database copy.

Counts describe recorded actions and adjacent replies within a context, without
attributing intent. Delivery means incoming owner mail entered the archive. Post
notice and fetch records do not establish comprehension. Alarm groups describe
whether the next reply again requested just a pause, after a clean pause result.
A zero denominator means no comparison. Candidate starts are action replies
opening a context or following a pause-only or no-call reply. Links count reads of
the prior result, higher offsets on one item or later pages of the same search.
Pending versus none set is observational. The model chooses when to set an alarm.
"""

import json
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import archive as A
from .life_folder import LifeError
from .naming import canonical
from .post import READ_RECORD
from .stats import open_read_only
from .tools import END, END_CONTEXT, READ_MAIL

_SCHEDULE = {"set_alarm", "set_watch"}
_CONTROL = _SCHEDULE | {"pause", END, END_CONTEXT, READ_MAIL, "send_mail", "send_message"}
_STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)? UTC(?:[+-]\d+(?::\d\d)?)?"
_WAKE = re.compile(
    r"\[now\]\ntime: [^\n]+\n(?:time since your last reply: [^\n]+\n)?"
    r"alarms: ([^\n]+)(?:\ncontext: [^\n]+)?"
)


@dataclass
class _Reply:
    uses: list
    actions: list = field(default_factory=list)
    unknown: int = 0
    wake: str = ""

    @property
    def pause(self):
        return len(self.uses) == 1 and self.uses[0]["name"] == "pause"


def _action(name, result):
    """Only supported tool outcomes. A done row can mean the call was skipped."""
    text = result["text"]
    if name == "shell":
        return result["source"] == A.MACHINE and bool(
            re.match(r"^\[output on your machine; exit code 0[;\]]", text)
        )
    if name in {"read_page", "web_search"}:
        return result["source"] == A.WEB
    if name == "read":
        return text.startswith("[item ")
    if name in {"notes_add", "notes_replace"}:
        return text.startswith("saved: ")
    return name in {"search", "desktop"}


def _result(db, ctx, use):
    row = db.execute(
        "SELECT status,result,input FROM tool_runs WHERE tool_use_id=? AND name=? AND context_no=?",
        (use["id"], use["name"], ctx),
    ).fetchone()
    if not row or row[0] != "done" or not row[1] or json.loads(row[2]) != use["input"]:
        return None
    result = json.loads(row[1])
    if result["is_error"] or result["refused"]:
        return None
    return result


def _reply(db, ctx, blocks):
    reply = _Reply([b for b in blocks if b["type"] == "tool_use"])
    for use in reply.uses:
        name = canonical(use["name"])
        result = _result(db, ctx, use)
        if not result or result["text"].startswith("[not run"):
            reply.unknown += 1
        elif reply.pause:
            reply.wake = result["text"]
        elif name not in _CONTROL:
            if _action(name, result):
                reply.actions.append(use)
            else:
                reply.unknown += 1
    return reply


def _wake_group(previous, before):
    """The pause's own unchanged result only. Exclude notices, recalls and watches."""
    if (
        len(before) != 1
        or before[0].get("type") != "tool_result"
        or before[0].get("is_error")
        or before[0].get("tool_use_id") != previous.uses[0]["id"]
        or before[0].get("content") != previous.wake
    ):
        return "excluded"
    match = _WAKE.fullmatch(previous.wake)
    line = match[1] if match else ""
    if line == "none set":
        return "none"
    if re.fullmatch(rf"[1-9]\d* set, next due {_STAMP}", line):
        return "pending"
    if re.fullmatch(rf".* \(due {_STAMP}\); [1-9]\d* more set, next due {_STAMP}", line):
        return "both"
    if re.fullmatch(rf".* \(due {_STAMP}\)", line):
        return "due"
    return "excluded"


def _target(name, args):
    if name == "read":
        return args.get("item")
    url = args.get("url", "")
    if name == "read_page" and url.startswith("/") and not url.startswith("//"):
        return args.get("from_item")
    return None


def _linked(db, previous, actions):
    """A later successful read of the preceding result, or progress within a target."""
    ids = {p["id"] for p in previous}
    for use in actions:
        name = canonical(use["name"])
        args = use["input"]
        target = _target(name, args)
        if target:
            row = db.execute(
                "SELECT meta FROM items WHERE id=? AND kind=?", (target, A.OBSERVATION)
            ).fetchone()
            if row and row[0] and json.loads(row[0]).get("tool_use_id") in ids:
                return True
        for p in previous:
            old = p["input"]
            if name != canonical(p["name"]):
                continue
            if (
                name == "read"
                and target
                and target == old.get("item")
                and args.get("offset", 0) > old.get("offset", 0)
            ):
                return True
            if (
                name == "web_search"
                and args.get("page", 1) > old.get("page", 1)
                and all(args.get(k) == old.get(k) for k in ("query", "site"))
            ):
                return True
    return False


@dataclass
class _Phase:
    replies: int = 0
    without_calls: int = 0
    pause_only: int = 0
    mixed_pause: int = 0
    longest_pause_run: int = 0
    tool_requests: int = 0
    action_calls: int = 0
    schedule_requests: int = 0
    unconfirmed_calls: int = 0
    action_replies: int = 0
    candidate_starts: int = 0
    action_replies_with_next: int = 0
    linked_next_replies: int = 0
    repeated_next_replies: int = 0
    after_pause: dict = field(
        default_factory=lambda: {
            k: {"replies": 0, "pause_only": 0}
            for k in ("none", "pending", "due", "both", "excluded")
        }
    )

    def record(self, db, reply, previous, before, opening):
        self.replies += 1
        self.tool_requests += len(reply.uses)
        self.action_calls += len(reply.actions)
        self.without_calls += not reply.uses
        self.pause_only += reply.pause
        self.mixed_pause += not reply.pause and any(t["name"] == "pause" for t in reply.uses)
        self.schedule_requests += sum(t["name"] in _SCHEDULE for t in reply.uses)
        self.unconfirmed_calls += reply.unknown
        self.action_replies += bool(reply.actions)
        if reply.actions and (opening or (previous and (previous.pause or not previous.uses))):
            self.candidate_starts += 1
        if previous and previous.pause:
            group = self.after_pause[_wake_group(previous, before)]
            group["replies"] += 1
            group["pause_only"] += reply.pause
        if previous and previous.actions:
            self.action_replies_with_next += 1
            self.linked_next_replies += _linked(db, previous.actions, reply.actions)
            self.repeated_next_replies += any(
                (canonical(u["name"]), u["input"]) == (canonical(p["name"]), p["input"])
                for u in reply.actions
                for p in previous.actions
            )


def _contact(db):
    fetched = notices = 0
    first_fetch = None
    pattern = re.escape(READ_RECORD).replace(re.escape("{item}"), r"\d+")
    rows = db.execute(
        "SELECT kind,text,meta,ts FROM items WHERE source=? AND kind IN (?,?)",
        (A.HARNESS, A.SYSTEM, A.WAKE),
    )
    for kind, text, raw, ts in rows:
        if kind == A.SYSTEM:
            if re.fullmatch(pattern, text):
                fetched += 1
                first_fetch = ts if first_fetch is None else min(first_fetch, ts)
        else:
            meta = json.loads(raw or "{}")
            notices += bool(
                (meta.get("now") and meta.get("inbox_new"))
                or (meta.get("shown") and re.match(r"post: [\d,]+ (?:new|not read|unread messages?)(?:\n|$)", text))
            )
    count, first = db.execute(
        "SELECT count(*),min(ts) FROM items WHERE source=? AND kind=?", (A.OWNER, A.MAIL_IN)
    ).fetchone()
    return (
        first,
        first_fetch,
        {"incoming": count, "post_notice_records": notices, "post_fetch_records": fetched},
    )


def _pairs(db, ctx):


    rows = db.execute(
        "SELECT a.content,u.content FROM messages a LEFT JOIN messages u ON "
        "u.context_no=a.context_no AND u.seq=a.seq-1 AND u.role='user' "
        "WHERE a.role='assistant' AND a.context_no=? ORDER BY a.seq",
        (ctx,),
    )
    times = db.execute(
        "SELECT ts FROM calls WHERE context_no=? AND status='settled' ORDER BY id", (ctx,)
    )
    for (blocks, before), (ts,) in zip(rows, times, strict=True):
        yield ts, _reply(db, ctx, json.loads(blocks)), json.loads(before or "[]")


def summarize(db: sqlite3.Connection) -> dict:
    """Compare request starts on either side of the first owner delivery."""
    first, first_fetch, out = _contact(db)
    out["unsettled_calls"] = db.execute(
        "SELECT count(*) FROM calls WHERE status!='settled'"
    ).fetchone()[0]
    out["cut_reply_items"] = db.execute(
        "SELECT count(*) FROM items WHERE kind=?", (A.CUT_REPLY,)
    ).fetchone()[0]
    out["replies_after_post_fetch"] = 0
    phases = [_Phase(), _Phase()]
    out.update(unmatched_assistant_rows=0, unmatched_settled_calls=0, ambiguous_contact=0)
    counts = db.execute(
        "SELECT context_no,sum(a),sum(c) FROM ("
        "SELECT context_no,1 a,0 c FROM messages WHERE role='assistant' UNION ALL "
        "SELECT context_no,0,1 FROM calls WHERE status='settled') "
        "GROUP BY context_no ORDER BY context_no"
    )
    for ctx, rows, calls in counts:
        if ctx is None or rows != calls:
            out["unmatched_assistant_rows"] += rows
            out["unmatched_settled_calls"] += calls
            continue
        previous = phase = None
        streak = 0
        for index, (ts, reply, before) in enumerate(_pairs(db, ctx)):
            if ts == first:
                out["ambiguous_contact"] += 1
                previous = phase = None
                continue
            current = phases[1] if first is not None and ts > first else phases[0]
            if current is not phase:
                phase = current
                previous = None
                streak = 0
            out["replies_after_post_fetch"] += first_fetch is not None and ts > first_fetch
            phase.record(db, reply, previous, before, index == 0)
            streak = streak + 1 if reply.pause else 0
            phase.longest_pause_run = max(streak, phase.longest_pause_run)
            previous = reply
    out.update(before_delivery=asdict(phases[0]), after_delivery=asdict(phases[1]))
    return out


def main(args):
    if len(args) != 1:
        sys.stderr.write("Usage: python -m harness.silent_report COPY.sqlite\n")
        return 2
    try:
        with closing(open_read_only(Path(args[0]))) as db:
            result = summarize(db)
    except (
        LifeError,
        OSError,
        sqlite3.Error,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        sys.stderr.write("The offline copy could not be scored.\n")
        return 1
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
