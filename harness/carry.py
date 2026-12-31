"""What a new context carries from the one that ended besides the model's notes, the model's journal entry
and the end of the model's thinking: the mail of that context
(`carried_mail`, Settings.carry_mail) and the calls of its last replies with what became of
each (`last_actions`, Settings.carry_last_actions). Both are read from the archive alone:
the messages as recorded, the calls as the replies hold them (the messages table), and what
became of each call as the harness recorded it (tool_runs, and the result's archive item,
linked by the call's id). The model's words are shown word for word, each line marked with
text.READ_MARK, as all the model's own text is at the start of a context.

`start_ceiling` reckons, from the settings alone, the most a new context can start with,
part by part (the test of the stated ceiling uses it)."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from . import archive as A
from . import mailbox, pause_history, peer_messages, rollover_runs
from .naming import APP_WORDS, both, canonical, shorter, tool, past, unsaid
from .recall import page_title, quoted
from .text import clip, escaped, fmt_ts, held, marked, one_line
from .tools import END



MAIL_END = "[end of the mail carried over]"
MESSAGES_END = APP_WORDS["carried_end"]


_OPENED = re.compile(r"^the message in item (\d+) was (?:shown by read_mail$|marked read: |"
                     r"fetched with post read$)")
_NOT_POSTED = re.compile(r"^the message in item (\d+) could not be (?:put in the mailbox|sent on)")


MIN_CUT_CHARS = 300


def _hours(h: float) -> str:
    h = float(h)
    n = int(h) if h.is_integer() else h
    return f"{n:,} hour" + ("" if n == 1 else "s")


def mail_count_lifted(s: Any, chars: int) -> bool:
    """(Settings.carry_runs, with the shared allowance) Whether the mail, made from `chars`
    characters, is left without its cap of carry_mail_messages: only when the pool gives it
    more than its own cap of characters, so that within its own allowance it is made exactly
    as before (its guaranteed minimum) and beyond it only the room decides, as for the other
    parts."""
    return bool(pooled(s) and getattr(s, "carry_runs", False) and chars > s.carry_mail_chars)


def carried_mail(db: sqlite3.Connection, s: Any, prev: Any, stated: Optional[int] = None,
                 lifted: bool = False) -> tuple[Optional[str], list[int]]:
    """The mail of the context that just ended (`prev`, its row in contexts), both ways, word
    for word and in order: the messages that arrived and that read_mail showed in it (with
    mail_delivery "shown": that arrived in it, where they were shown with the time) and the model's
    messages that send_mail put in the mailbox from it (not those recorded as not put there,
    nor any still waiting to be). Only those that came before the model or were sent at most
    carry_mail_hours before it ended; of those, the last carry_mail_messages and at most
    carry_mail_chars of their text, the oldest left out first; the oldest one kept is cut
    (from its start, at a sentence or word end) when only part of it fits, and says so with
    the item that has all of it. Each with its direction, time and item. Returns the block
    (None when there is no such mail) and the items it shows. With the shorter wording
    (naming.shorter) the heading says the caps (`stated`: the cap of characters set, when `s`
    holds fewer for a block made to fit; else s.carry_mail_chars) and a cut message the offset
    where the rest begins. `lifted` (mail_count_lifted): no cap of carry_mail_messages, only
    that of characters."""
    if not s.carry_mail or s.carry_mail_messages <= 0 or s.carry_mail_chars <= 0:
        return None, []
    no = prev["no"]
    ended = prev["ended_ts"]
    since = ended - float(s.carry_mail_hours) * 3600
    found: list[tuple[int, str, int]] = []
    app = bool(getattr(s, "post_program", False))
    if s.mail_delivery == "notice" or app:
        for (at, text) in db.execute(
                "SELECT id, text FROM items WHERE context_no=? AND kind=? AND source=? AND "
                "(text LIKE 'the message in item % was shown by read_mail' OR "
                "text LIKE 'the message in item % was marked read: %' OR "
                "text LIKE 'the message in item % was fetched with post read') AND ts>=? ORDER BY id",
                (no, A.SYSTEM, A.HARNESS, since)):
            m = _OPENED.match(text)
            if m:
                found.append((at, "in", int(m.group(1))))
    else:
        found += [(r[0], "in", r[0]) for r in db.execute(
            "SELECT id FROM items WHERE context_no=? AND kind=? AND ts>=? ORDER BY id",
            (no, A.MAIL_IN, since))]
    failed = set()
    for (text,) in db.execute("SELECT text FROM items WHERE context_no=? AND kind=? AND source=? "
                              "AND (text LIKE 'the message in item % could not be put in the "
                              "mailbox%' OR text LIKE 'the message in item % could not be sent "
                              "on%')", (no, A.SYSTEM, A.HARNESS)):
        m = _NOT_POSTED.match(text)
        if m:
            failed.add(int(m.group(1)))
    row = db.execute("SELECT value FROM state WHERE key=?", (mailbox.UNPOSTED,)).fetchone()
    waiting = {m["item"] for m in json.loads(row[0])} if row and row[0] else set()
    found += [(r[0], "out", r[0]) for r in db.execute(
        "SELECT id FROM items WHERE context_no=? AND kind=? AND ts>=? ORDER BY id",
        (no, A.MAIL_OUT, since)) if r[0] not in failed and r[0] not in waiting]
    seen: set[int] = set()
    messages = []
    for at, way, item in sorted(found):
        if item in seen:
            continue
        seen.add(item)
        r = db.execute("SELECT id, ts, text FROM items WHERE id=?", (item,)).fetchone()
        if r is not None and r[2] is not None:
            messages.append((way, r[0], r[1], r[2]))
    if not messages:
        return None, []
    kept: list[tuple[str, int, float, str, str]] = []
    room = int(s.carry_mail_chars)
    for way, item, ts, text in reversed(messages):
        if (len(kept) >= s.carry_mail_messages and not lifted) or room <= 0:
            break
        if len(text) <= room:
            kept.insert(0, (way, item, ts, text, ""))
            room -= len(text)
            continue
        if kept and room < MIN_CUT_CHARS:
            break
        start, _ = clip(text, room)
        kept.insert(0, (way, item, ts, start, _cut_line(s, len(start), len(text), item)))
        break
    if pooled(s):
        head = _pooled_mail_head(s, no, app, len(kept),
                                 [item for _, item, _, _ in messages[: len(messages) - len(kept)]])
    else:
        which = (f"{len(kept)} message{'s' if len(kept) != 1 else ''}"
                 if len(kept) == len(messages)
                 else f"the last {len(kept)} of its {len(messages)} messages")
        meaning = (APP_WORDS["carried_meaning"] if app else
                   "those that arrived are the ones read_mail showed, and those sent the ones "
                   "send_mail put in the mailbox" if s.mail_delivery == "notice" else
                   "those sent are the ones send_mail put in the mailbox")
        caps = ""
        if shorter(s):
            n = int(s.carry_mail_messages)
            caps = (f", at most the last {n:,} message{'s' if n != 1 else ''} and "
                    f"{int(stated if stated is not None else s.carry_mail_chars):,} characters")
        head = (f"[{APP_WORDS['carried_head'] if app else 'the mail'} {'before this, from the' if unsaid(s) else f'of context {no} in its'} "
                f"last {_hours(s.carry_mail_hours)}{caps}, word for word and in order: {which}; "
                f"{meaning}; each line of a message is shown with | in front]")
    lines = [head]
    for way, item, ts, text, cut in kept:
        what = ("arrived" if way == "in" else APP_WORDS["carried_sent"] if app
                else "sent with send_mail")
        lines.append(f"[{what}: item {item}, {fmt_ts(ts, s.shown_timezone)}]")
        if way == "in":
            pictures = db.execute("SELECT COUNT(*) FROM items WHERE kind=? AND "
                                  "json_extract(meta, '$.mail_item')=?",
                                  (A.PICTURE, item)).fetchone()[0]
            if pictures:
                lines.append(f"[it came with {pictures} picture{'s' if pictures != 1 else ''}, "
                             f"not carried over]")
        if cut:
            lines.append(cut)
        lines.append(marked(text))
    lines.append(MESSAGES_END if app else MAIL_END)
    return "\n".join(lines), [item for _, item, _, _, _ in kept]


def _cut_line(s: Any, shown: int, total: int, item: int) -> str:
    at = f", the rest from offset {shown}" if shorter(s) else ""
    return (f"[shows the first {shown:,} of its {total:,} characters; "
            f"item {item} has all of it{at}]")


def carried_messages(db: sqlite3.Connection, s: Any, prev: Any, stated: Optional[int] = None,
                     lifted: bool = False) -> tuple[Optional[str], list[int]]:
    """carried_mail, and after it what was written to and by the connected run in that context
    (peer_messages.py), in a block of its own. That one takes only the characters which the
    owner's messages leave of carry_mail_chars, its headings counted, so it never displaces one."""
    mail, items = carried_mail(db, s, prev, stated, lifted)
    others, more = _carried_peers(db, s, prev, int(s.carry_mail_chars) - len(mail or ""), lifted)
    return ("\n\n".join(filter(None, (mail, others))) or None), items + more


def _carried_peers(db: sqlite3.Connection, s: Any, prev: Any, room: int,
                   lifted: bool) -> tuple[Optional[str], list[int]]:
    """Kept as the owner's are: both ways, in order, by the same hours and the same number, the
    oldest left out first and the oldest one kept cut when only a part of it fits. Not what was
    not sent, or not yet."""
    if not s.carry_mail or s.carry_mail_messages <= 0 or room <= 0:
        return None, []
    no = prev["no"]
    rows = db.execute("SELECT id, ts, kind, text FROM items WHERE context_no=? AND kind IN (?,?) "
                      "AND ts>=? ORDER BY id", (no, A.PEER_IN, A.PEER_OUT, prev["ended_ts"]
                                                - float(s.carry_mail_hours) * 3600)).fetchall()
    if not rows:
        return None, []
    row = db.execute("SELECT value FROM state WHERE key=?", (peer_messages.UNSENT,)).fetchone()
    left = {one["item"] for one in json.loads(row[0])} if row and row[0] else set()
    for (text,) in db.execute("SELECT text FROM items WHERE context_no=? AND kind=? AND source=? "
                              "AND id>?", (no, A.SYSTEM, A.HARNESS, rows[0][0])):
        if m := peer_messages.NOT_SENT_RECORD.fullmatch(text):
            left.add(int(m[1]))
    rows = [r for r in rows if r[0] not in left]
    kept: list[str] = []
    for item, ts, kind, text in reversed(rows):
        if len(kept) >= s.carry_mail_messages and not lifted:
            break
        words = peer_messages.CARRIED_IN if kind == A.PEER_IN else peer_messages.CARRIED_OUT
        heading = words.format(item=item, time=fmt_ts(ts, s.shown_timezone))
        whole = f"{heading}\n{marked(text)}"
        if len(whole) <= room:
            kept.insert(0, whole)
            room -= len(whole)
            continue
        if room >= MIN_CUT_CHARS:
            start, _ = clip(text, room - len(heading))
            cut = _cut_line(s, len(start), len(text), item)
            kept.insert(0, f"{heading}\n{cut}\n{marked(start)}")
        break
    if not kept:
        return None, []
    ids = [r[0] for r in rows]
    earlier, shown = ids[: -len(kept)], ids[-len(kept):]
    head = _head_of_messages(s, no, "messages", peer_messages.CARRIED_ONES, len(kept), earlier)
    if not pooled(s):
        head = f"{head[:-1]} Each line of a message is shown with | in front.]"
    return "\n".join([head, *kept, peer_messages.CARRIED_END]), shown


def _pooled_mail_head(s: Any, no: int, app: bool, shown: int, earlier: list[int]) -> str:
    """The heading of the mail carried with the shared allowance (Settings.carry_pool): which
    messages count (as the description's list says), how many of them are shown of how many,
    and the archive items of those left out (every one, or with more than 8 a range that holds
    them)."""
    if app:
        ones = APP_WORDS["carried_plain"].split(", in its last")[0]
    elif s.mail_delivery == "notice":
        ones = "the ones read_mail showed and those send_mail sent"
    else:
        ones = "the ones that arrived and those send_mail sent"
    return _head_of_messages(s, no, "messages" if app else "mail", ones, shown, earlier)


def _head_of_messages(s: Any, no: int, what: str, ones: str, shown: int,
                      earlier: list[int]) -> str:
    total = shown + len(earlier)
    count = f"last {shown:,} of {total:,}" if earlier else f"all {total:,}"
    n = len(earlier)
    if not n:
        more = ""
    elif n == 1:
        more = f" Earlier message: archive item {earlier[0]}."
    elif n <= 8:
        more = (" Earlier messages: archive items " + ", ".join(str(i) for i in earlier[:-1])
                + f" and {earlier[-1]}.")
    else:
        more = f" Earlier {n:,}: within archive items {min(earlier)}-{max(earlier)}."
    return (f"[{past(s, f'Context {no}')}, {what} from its final "
            f"{_hours(s.carry_mail_hours)} ({ones}): {count}, oldest first.{more}]")




ACTIONS_END = "[end of the calls carried over]"
_RECALL_HEAD = "[surfaced from the archive]"
WEB_CALLS = both(("web_search", "read_page"))


@dataclass
class Call:
    """One call of the model's and what became of it, as they are shown; or (Settings.carry_runs) a
    run of `n` calls in a row (_joined), shown once when it is at least MIN_RUN long."""
    line: str
    outcome: str
    items: list[int]
    n: int = 1


    first: Optional[str] = None
    last: Optional[str] = None
    singles: tuple = ()

    def _each(self) -> bool:
        return bool(self.singles) and 1 < self.n < MIN_RUN

    def shown(self) -> str:
        if self._each():
            return "\n".join(c.shown() for c in self.singles)
        return f"{marked(self.line)}\n{self.outcome}"

    def size(self) -> int:
        if self._each():
            return sum(c.size() for c in self.singles)
        return len(self.line) + len(self.outcome) + 3










MIN_RUN = 3
CARRIED_BEGINS = "[carried out; what came back begins: "
RUN_LINE = ("[the same call {n:,} times in a row; each carried out; what came back begins: "
            "{first} the first time and {last} the last]")


_SHOWN_TIME = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def _joined(older: Call, run: Call) -> Optional[Call]:
    """(Settings.carry_runs) `run` (one call, or a run of them) with `older`, the call made
    just before it, as one run; None when they are not one: the call lines differ, or the
    outcome of either is not CARRIED_BEGINS, or what came back differs in anything but a time
    the harness shows (_SHOWN_TIME)."""
    if older.n != 1 or older.line != run.line or older.first is None or run.first is None:
        return None
    if _SHOWN_TIME.sub("\0", older.first) != _SHOWN_TIME.sub("\0", run.first):
        return None
    n = run.n + 1
    return Call(run.line, RUN_LINE.format(n=n, first=older.first, last=run.last),
                older.items + run.items, n, older.first, run.last,
                (older,) + (run.singles or (run,)))


def _first_line(text: str) -> str:
    """The first line of what came back that says something: a recall block that came
    first, and the "[now]" line of a time line, passed over."""
    if (stripped := text.lstrip()).startswith(_RECALL_HEAD):
        text = stripped
        at = text.find("\n\n")
        text = text[at + 2:] if at >= 0 else ""
    for line in text.split("\n"):
        if line.strip() and line.strip() != "[now]":
            return line.removesuffix("\r")
    return ""


def _outcome(db: sqlite3.Connection, s: Any, name: str, action: Optional[int],
             run: Optional[sqlite3.Row], result_item: Optional[int]) -> str:
    """What became of one call, as the harness recorded it: carried out (with the first
    line of what came back, cut short; of a page only its title, of search results nothing),
    not run (with the harness's own reason), interrupted, refused."""
    return _outcome_begins(db, s, name, action, run, result_item)[0]


def _outcome_begins(db: sqlite3.Connection, s: Any, name: str, action: Optional[int],
                    run: Optional[sqlite3.Row], result_item: Optional[int]
                    ) -> tuple[str, Optional[str]]:
    """_outcome, and when it is CARRIED_BEGINS, the beginning of what came back as it quotes
    it (else None)."""
    width = int(s.carry_action_line_chars)
    said = _outcome_said(db, s, name, action, run, result_item, width)
    if isinstance(said, tuple):
        return CARRIED_BEGINS + said[0] + "]", said[0]
    return said, None


def _outcome_said(db: sqlite3.Connection, s: Any, name: str, action: Optional[int],
                  run: Optional[sqlite3.Row], result_item: Optional[int], width: int):
    """(_outcome_begins) The outcome; or, for one that is CARRIED_BEGINS, a 1-tuple of the
    beginning it quotes."""
    if run is None:
        return "[no outcome of it was recorded]"
    if run["status"] == "started":
        return "[it was still running when the record ends; whether it finished is not known]"
    try:
        res = json.loads(run["result"] or "{}")
    except ValueError:
        res = {}
    raw = res.get("text") or ""
    text = raw.strip()
    fixed = bool(getattr(s, "review_fixes", False))


    q = held if getattr(s, "quoted_in_lines", False) else quoted if fixed else (lambda t: f'"{t}"')
    if run["status"] == "interrupted":
        return text if text.startswith("[") else f"[interrupted: {one_line(text)}]"
    first = _first_line(raw)
    if res.get("refused"):
        cut, more = clip(one_line(first), width)
        return f"[refused: {cut}{' ...' if more else ''}]"
    if text.startswith("[") and text.endswith("]") and "\n" not in text \
            and (not fixed or res.get("source", A.HARNESS) == A.HARNESS):
        return text
    for lead in (f"{name} was not run: ", f"{name} was not carried out: "):
        if first.startswith(lead):
            cut, more = clip(one_line(first[len(lead):]), width)
            return f"[not run: {cut}{' ...' if more else ''}]"

    where = f"item {result_item} has what came back" if result_item else ""
    if (
        name in WEB_CALLS
        and res.get("is_error")
        and getattr(s, "quiet_rollover", False)
        and s.handover == "staged"
    ):
        return "[error returned]"
    if canonical(name) == "read_page" and action is not None:
        return _page_outcome(db, action, fixed, where, q)
    if name in WEB_CALLS or not first:
        return f"[carried out; {where}]" if where else "[carried out]"


    cut, more = clip(first, width)
    snippet = held(cut) if fixed or getattr(s, "quoted_in_lines", False) else q(one_line(cut))
    begins = f"{snippet}{' ...' if more else ''}"
    return f"[carried out; {where}, which begins: {begins}]" if where else (begins,)


def _page_outcome(db, action, fixed, where, quote):
    """Quote only the page title, when a successful fetch has one."""
    row = db.execute("SELECT * FROM items WHERE id=?", (action,)).fetchone()
    page = page_title(db, A.Item.from_row(row), fixed) if row is not None else None
    if page is None or not page.title:
        return f"[carried out; {where}]" if where else "[carried out]"
    said = "the start of the page's title" if page.cut else "the page's title"
    return f"[carried out; {where + '; ' if where else ''}{said}: {quote(page.title)}]"


def _saved_text_shown(s: Any, use: dict, run: Optional[sqlite3.Row],
                      entry_shown: Optional[str]) -> bool:
    """Whether `use` is the end_context call that ended its context saving `entry_shown`, the
    context-end text shown whole above the carried calls (the shorter wording only): its
    text, as saved (end_context saves it without the blank space at its ends), is that text,
    and the harness recorded that it ended the context."""
    from .naming import SAVED_LINES
    from .tools import END_CONTEXT
    if entry_shown is None or not shorter(s) or use.get("name") != END_CONTEXT or run is None:
        return False
    given = (use.get("input") or {}).get("text")
    if not isinstance(given, str) or given.strip() != entry_shown:
        return False
    try:
        said = json.loads(run["result"] or "{}").get("text")
    except ValueError:
        return False
    return run["status"] != "started" and said == SAVED_LINES["ended_by_tool"]


PENDING_DETAILS = 3


def _pending_reports(db: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """One snapshot of numbered reports, including calls from older contexts.

    A recorded start alone cannot prove that a worker survived a restart. A
    finished worker's result still awaits delivery until the queue is updated.
    """
    from .background import PENDING

    rows = db.execute(
        "SELECT json_extract(c.value,'$.use.id'), json_extract(g.value,'$.ctx'), "
        "json_extract(c.value,'$.number'), t.status FROM state AS s "
        "CROSS JOIN json_each(s.value) AS g CROSS JOIN json_each(g.value,'$.calls') AS c "
        "LEFT JOIN tool_runs AS t ON t.tool_use_id=json_extract(c.value,'$.use.id') "
        "WHERE s.key=? ORDER BY g.key, c.key",
        (PENDING,),
    )
    states = {
        None: "queued",
        "started": "start recorded",
        "done": "result recorded",
        "interrupted": "interruption recorded",
    }
    return {uid: (ctx, f"call {number}, {states[status]}") for uid, ctx, number, status in rows}


class LastActions:
    """The ended context's calls and item links, read once for all fits of one opening."""

    def __init__(self, db: sqlite3.Connection, s: Any, prev: Any, stated: int | None = None):
        self.db = db
        self.s = s
        self.no = prev["no"]
        self.stated = int(stated if stated is not None else s.carry_actions_chars)
        self.pool = pooled(s)
        self.compact = getattr(s, "compact_repeats", False)
        self.runs = self.pool and getattr(s, "carry_runs", False) and not self.compact
        self.groups: dict[str, Call] = {}
        self.began = None
        self.replies: list[list[dict]] = []
        self.pauses: dict[str, pause_history.Run] = {}
        self.links: dict[tuple[str, str], int] = {}
        self.quiet = getattr(s, "quiet_rollover", False) and s.handover == "staged"
        self.pending = _pending_reports(db) if self.quiet else {}
        if not s.carry_last_actions or s.carry == "exchanges" or s.carry_actions_chars <= 0:
            return

        if getattr(s, "review_fixes", False) and prev["ending"] == "guard_reset":
            row = db.execute(
                "SELECT value FROM state WHERE key=?", (f"repeat_began:{self.no}",)
            ).fetchone()
            self.began = json.loads(row[0]) if row and row[0] else None

        for item, kind, uid in db.execute(
            "SELECT id, kind, json_extract(meta, '$.tool_use_id') FROM items "
            "WHERE context_no=? AND kind IN (?,?) ORDER BY id",
            (self.no, A.ACTION, A.OBSERVATION),
        ):
            if uid is not None:
                self.links.setdefault((kind, uid), item)
        self._read_replies()

    def other_reports(self, shown: list[int]) -> str | None:
        """Pending reports outside the fitted calls. Never repeat arguments or results."""
        if not self.pending:
            return None
        seen = set(shown)
        details = []
        count = 0
        for uid, (ctx, label) in self.pending.items():
            item = self.links.get((A.ACTION, uid))
            if item in seen:
                continue
            count += 1
            if count > PENDING_DETAILS:
                continue
            if item is None:
                row = self.db.execute(
                    "SELECT id FROM items WHERE context_no=? AND kind=? "
                    "AND json_extract(meta,'$.tool_use_id')=? ORDER BY id LIMIT 1",
                    (ctx, A.ACTION, uid),
                ).fetchone()
                item = row[0] if row else None
            details.append(f"{label}, item {item}" if item else label)
        if not details:
            return None
        if count > len(details):
            details.append(f"{count - len(details)} more")
        return "[Reports pending " + ("" if unsaid(self.s) else "at context start ") + "for earlier calls: " + ". ".join(details) + ".]"

    def _read_replies(self) -> None:
        """Before selecting calls alone, check both sides of each pause. A reply
        without calls, even a single thought, breaks a run in the shorter view.
        """
        quiet = self.quiet
        rows = self.db.execute(
            "SELECT seq, role, content FROM messages "
            "WHERE context_no=? AND (? OR role='assistant') ORDER BY seq",
            (self.no, quiet or self.compact),
        )
        messages = []
        pairs = []
        for seq, role, content in rows:
            if self.began is not None and seq >= self.began:
                break
            blocks = json.loads(content)
            messages.append({"role": role, "content": blocks})
            if self.compact:
                pairs.append((seq, role, blocks))
        if self.compact:
            for use, count, items, outcome in rollover_runs.pauses(
                self.db, self.no, pairs, self.links, self.s.shown_timezone
            ):
                uid = use["id"]
                line, _ = self._line(use, None, self.links[A.ACTION, uid], None)
                self.groups[uid] = Call(line, outcome, list(items), count)
        elif quiet:
            self.runs = False
            for run in pause_history.runs(self.db, self.no, messages, self.s.shown_timezone):
                self.pauses[run.ids[-1]] = run
        grouped = {uid for run in self.pauses.values() for uid in run.ids[:-1]}
        for message in messages:
            if message["role"] == "assistant":
                uses = [b for b in message["content"] if b.get("type") == "tool_use"]
                if uses and uses[0].get("id") not in grouped:
                    self.replies.append(uses)

    def _ids(self, use: dict) -> list[str]:
        uid = use.get("id")
        return self.pauses[uid].ids if uid in self.pauses else [uid]

    def _line(
        self, use: dict, run: sqlite3.Row | None, action: int | None, entry_shown: str | None
    ) -> tuple[str, bool]:
        """The call and whether a shortened line already points to the original."""
        from .naming import END_CONTEXT_CARRIED, END_CONTEXT_CARRIED_WHERE

        name = str(use.get("name"))
        args = json.dumps(use.get("input"), ensure_ascii=False)
        line, cut = clip(f"{held(name)[1:-1]} {escaped(args)}", int(self.s.carry_action_line_chars))
        if cut:

            length = len(name) + 1 + len(args)
            line += (
                f" [cut; item {action} has all {length:,} characters]"
                if action
                else f" [cut; {length:,} characters in all]"
            )
        if _saved_text_shown(self.s, use, run, entry_shown):
            where = END_CONTEXT_CARRIED_WHERE.format(item=action) if action else ""
            shorter_line = f"{name} " + END_CONTEXT_CARRIED.format(where=where)
            if len(shorter_line) < len(line):
                return shorter_line, True
        return line, cut

    def _call(self, use: dict, entry_shown: str | None) -> Call:
        uid = use.get("id")
        action = self.links.get((A.ACTION, uid))
        result = self.links.get((A.OBSERVATION, uid))
        run = self.db.execute(
            "SELECT status, result FROM tool_runs WHERE tool_use_id=? AND context_no=?",
            (uid, self.no),
        ).fetchone()
        line, shortened = self._line(use, run, action, entry_shown)
        if uid in self.pauses:
            pauses = self.pauses[uid]
            items = [self.links[A.ACTION, i] for i in pauses.ids if (A.ACTION, i) in self.links]
            outcome = pauses.line
            if len(items) == len(pauses.ids):
                outcome = f"[calls within items {items[0]}-{items[-1]}] {outcome}"
            return Call(line, outcome, items, len(pauses.ids))
        if uid in self.pending:
            label = self.pending[uid][1]
            outcome, begins = f"[{label}, report pending" + ("]" if unsaid(self.s) else " at context start]"), None
        else:
            outcome, begins = _outcome_begins(
                self.db, self.s, str(use.get("name")), action, run, None if self.quiet else result
            )
        if self.quiet:
            refs = []
            if action and not shortened:
                refs.append(f"call item {action}")
            if result:
                refs.append(f"result item {result}")
            if refs:
                outcome = f"[{', '.join(refs)}] {outcome}"

        if shortened:
            begins = None
        return Call(
            line, outcome, [i for i in (action, result) if i is not None], first=begins, last=begins
        )

    def build(self, chars: int, entry_shown: str | None = None) -> tuple[str | None, list[int]]:
        """Fit whole calls, newest first, then show them in their original order."""
        chosen: list[Call] = []
        omitted: list[str] = []
        used = n_replies = skip = 0
        adjacent = False
        for uses in reversed(self.replies):
            if skip:
                skip -= 1
                continue
            taken = False
            for use in reversed(uses):
                if use.get("name") == END:

                    adjacent = False
                    continue
                if omitted:
                    omitted.extend(self._ids(use))
                    continue
                call = self.groups.get(use.get("id"))
                if call is None or used + call.size() > chars:
                    call = self._call(use, entry_shown)
                elif self.compact:
                    skip = call.n - 1
                joined = _joined(call, chosen[0]) if self.runs and adjacent else None
                grew = joined.size() - chosen[0].size() if joined is not None else call.size()
                if used + grew > chars:
                    omitted.extend(self._ids(use))
                    continue
                if joined is not None:
                    chosen[0] = joined
                else:
                    chosen.insert(0, call)
                used += grew
                taken = adjacent = True
            if taken:
                n_replies += 1
            if omitted and not self.pool:
                break
        if not chosen:
            return None, []
        return self._render(chosen, omitted, n_replies)

    def _render(
        self, chosen: list[Call], omitted: list[str], n_replies: int
    ) -> tuple[str, list[int]]:
        no = self.no
        k = sum(c.n for c in chosen)
        n_replies += k - len(chosen)
        calls = f"{k} call{'s' if k != 1 else ''}"
        reps = f"its last {'reply' if n_replies == 1 else f'{n_replies} replies'} with calls"
        grouped = self.compact and k > len(chosen)
        summary = "Grouped pauses are shown once with their count, elapsed time and archive range."
        before = " before it began to repeat" if self.began is not None else ""
        if self.pool:
            older = ""
            if omitted:
                at = sorted(
                    self.links[A.ACTION, uid]
                    for uid in set(omitted)
                    if (A.ACTION, uid) in self.links
                )
                older = " " + calls_omitted_said(len(omitted), at)
            what = summary if grouped else "Each call is followed by its outcome."
            head = f"[{past(self.s, f'Context {no}')}: last {calls}{before}, oldest first.{older} {what}]"
        else:
            cap = f"at most {self.stated:,} characters of them, " if shorter(self.s) else ""
            older = " (older ones left out)" if omitted and (cap or grouped) else ""
            qualifier = before if grouped else ""
            what = (
                summary
                if grouped
                else (
                    "each call as it was written, with | in front, and on the line after it, "
                    "what became of it"
                )
            )
            head = (
                f"[the last calls {past(self.s, f'of context {no}')}, {cap}the most recent last: "
                f"{calls}, from {reps}{qualifier}{older}; {what}]"
            )
        body = "\n".join(c.shown() for c in chosen)
        return f"{head}\n{body}\n{ACTIONS_END}", [i for c in chosen for i in c.items]


def last_actions(
    db: sqlite3.Connection,
    s: Any,
    prev: Any,
    stated: int | None = None,
    entry_shown: str | None = None,
) -> tuple[str | None, list[int]]:
    """The last calls and outcomes at their set limit. Reuse LastActions for multiple fits.
    With the shorter wording, omit the text saved by end_context only when shown in full
    above the calls and the replacement takes less space."""
    return LastActions(db, s, prev, stated).build(s.carry_actions_chars, entry_shown)


def calls_omitted_said(n: int, at: list[int]) -> str:
    """How many earlier calls were left out (Settings.carry_pool), and the archive items that
    hold them (`at`, theirs, in order), said only when there is one for each."""
    said = f"{n:,} earlier call{'s' if n != 1 else ''} omitted"
    if n == 1 and len(at) == 1:
        return f"{said}; archive item {at[0]} contains it."
    if at and len(at) == n:
        return f"{said}; archive items {at[0]}-{at[-1]} contain them."
    return f"{said}."




READS_END = "[end of the pages and searches carried over]"


def pages_read(db: sqlite3.Connection, s: Any, prev: Any, shown: Iterable[int] = (),
               stated: Optional[int] = None) -> tuple[Optional[str], list[int]]:
    """Every page opened with read_page and every web_search of the context that just ended
    (`prev`), oldest first, one line per call (wake.action_line: the
    address asked for, where it led by its site, and the page's title cut to
    the title limit and quoted; the words searched for), with the item that has what came
    back; no text of a page or of a result. A call whose page or results did not come back is
    not listed, nor one among `shown` (the items the calls carried already show). At most
    carry_reads_chars of lines, the oldest left out first, the heading saying how many.
    Returns the block (None when there is nothing to list) and the items it shows. With the
    shorter wording (naming.shorter) the heading says the cap (`stated`, as for carried_mail)."""
    if not getattr(s, "carry_reads", False) or s.carry_reads_chars <= 0:
        return None, []
    from .wake import action_line
    no = prev["no"]
    shown = set(shown)
    found: list[tuple[str, list[int]]] = []
    for row in db.execute("SELECT * FROM items WHERE context_no=? AND kind=? AND source=? AND "
                          "(text LIKE 'read_page %' OR text LIKE 'web_fetch %' OR "
                          "text LIKE 'web_search %') ORDER BY id",
                          (no, A.ACTION, A.SELF)):
        from .archive import Item
        from .recall import _result_of
        item = Item.from_row(row)
        if item.id in shown:
            continue
        result = _result_of(db, item)
        if result is None or result["source"] != A.WEB:
            continue


        line = action_line(item, page_title(db, item, fixed=True),
                           quote=getattr(s, "quoted_in_lines", False))
        refs = (
            f"call item {item.id}, result item {result['id']}"
            if getattr(s, "quiet_rollover", False) and s.handover == "staged"
            else f"item {result['id']} has what came back"
        )
        found.append((f"- {line}; {refs}", [item.id, result["id"]]))
    if not found:
        return None, []
    kept: list[tuple[str, list[int]]] = []
    used = 0
    for line, ids in reversed(found):
        if used + len(line) + 1 > s.carry_reads_chars:
            break
        kept.insert(0, (line, ids))
        used += len(line) + 1
    if not kept:
        return None, []
    left = len(found) - len(kept)
    which = (f"{len(kept)}" if not left else
             f"the last {len(kept)} of {len(found)}, the oldest {left} left out")
    besides = "; those among the last calls above are not listed again" if shown else ""
    if pooled(s):

        count = f"last {len(kept):,} of {len(found):,}" if left else f"all {len(found):,}"
        more = ""
        if left:
            at = sorted(i for _, ids in found[:left] for i in ids)
            more = f" Earlier {left:,}: within archive items {at[0]}-{at[-1]}."
        head = (f"[{past(s, f'Context {no}')}, web searches and page requests that came back: {count}, oldest "
                f"first.{more}" + (" Those among the calls above are not counted here."
                                   if besides else "") + "]")
    else:
        page = tool("read_page", getattr(s, "new_names", False))
        cap = (f", at most {int(stated if stated is not None else s.carry_reads_chars):,} "
               f"characters of lines" if shorter(s) else "")
        head = (f"[the pages opened with {page} and the searches made with web_search "
                f"{past(s, f'in context {no}')}{cap}, oldest first: {which}; each on one line, with the item that has what "
                f"came back{besides}]")
    return (f"{head}\n" + "\n".join(line for line, _ in kept) + f"\n{READS_END}",
            [i for _, ids in kept for i in ids])


def added_room(s: Any) -> int:
    """What the harness may add by itself to a new context, in tokens (a tenth of the usable
    context), less the space for the harness's own lines."""
    return int(s.handover_gate_tokens) // 10 - _tokens(LINES_CHARS)


def pool_added_room(s: Any) -> int:
    """(Settings.carry_pool) What the harness may add by itself to a new context with the
    shared allowance: Settings.carry_pool_share of the usable context (0.10: added_room
    exactly), less the space for the harness's own lines."""
    share = float(getattr(s, "carry_pool_share", 0.10))
    return int(round(int(s.handover_gate_tokens) * share)) - _tokens(LINES_CHARS)











CHARS_PER_TOKEN = 3.0
CALL_CHARS_PER_TOKEN = 2.4


LINES_CHARS = 2_500


def tokens_estimate(text: str) -> int:
    """A text's tokens reckoned without the model's server (when it cannot count now): every
    character that is not ASCII as its UTF-8 bytes (a token is never less than one byte, so
    Chinese, Japanese or Korean script and emoji are never reckoned low), every digit as one
    (the tokenizer reads digits one by one), other ASCII signs as half a token, and letters
    and white space at 0.3 (below the lowest ratio measured for the model's text, 3.17 characters a
    token). Not a bound for long runs of ASCII letters that are not words."""
    n = 0.0
    for c in text:
        if ord(c) >= 128:
            n += len(c.encode("utf-8"))
        elif c.isdigit():
            n += 1
        elif c.isalpha() or c.isspace():
            n += 0.3
        else:
            n += 0.5
    return int(n) + 1


def _tokens(chars: float, per: float = CHARS_PER_TOKEN) -> int:
    return int(-(-chars // per))


def start_budgets(s: Any) -> dict[str, int]:
    """What each block carried into a new context may take, in tokens: the end of the model's
    thinking (or of the exchanges), the mail, the calls, and the journal entry, each at its
    cap in characters reckoned at the ratios above. With Settings.review_fixes the opening
    counts each block in tokens and cuts it to these (turnover._carried), so the parts of
    start_ceiling hold whatever the script of the text."""
    entry = s.handover_entry_chars if s.handover == "staged" else s.carry_thinking_chars
    mail = 0
    if s.carry_mail:

        mail = s.carry_mail_chars + 120 * max(0, s.carry_mail_messages) + 400
    actions = s.carry_actions_chars + 300 if s.carry_last_actions and s.carry != "exchanges" else 0
    reads = s.carry_reads_chars + 300 if getattr(s, "carry_reads", False) else 0
    budgets = {
        "thinking": _tokens(s.carry_thinking_chars + 300) if s.carry != "none" else 0,
        "mail": _tokens(mail),
        "actions": _tokens(actions, CALL_CHARS_PER_TOKEN),
        "reads": _tokens(reads, CALL_CHARS_PER_TOKEN),
        "entry": _tokens(entry + 300),
    }
    for key, fallback in budgets.items():
        override = getattr(s, f"history_{key}_tokens", None)
        if fallback and override is not None:
            budgets[key] = override
    return budgets


def start_ceiling(s: Any, description_chars: int, template_chars: int) -> dict[str, int]:
    """The most a new context can start with, part by part, in tokens, at every cap at once:
    the chat template's first part with the tools (`template_chars`), the description
    (`description_chars`), the model's notes at their cap (notes_max_tokens, as the model's server
    counts them), the journal entry at its cap,
    and what the harness adds by itself: the end of the model's thinking, the mail, the calls,
    pages and its own lines. Without the shared allowance "all"
    is at most a third of the usable context and "added_by_harness" a tenth; with it
    (Settings.carry_pool) "added_by_harness" is Settings.carry_pool_share of it and "all" may pass
    the third by what that share adds above the tenth (test_carry_ceiling)."""
    tokens = _tokens
    budgets = start_budgets(s)
    added = {
        "thinking": budgets["thinking"],
        "mail": budgets["mail"],
        "actions": budgets["actions"],
        "reads": budgets["reads"],
        "lines": tokens(LINES_CHARS),
    }
    parts = {
        "template": tokens(template_chars), "description": tokens(description_chars),

        "notes": int(s.notes_max_tokens),
        "entry": budgets["entry"], **added}
    parts["added_by_harness"] = sum(added.values())
    parts["all"] = sum(v for k, v in parts.items() if k != "added_by_harness")
    parts["usable"] = int(s.handover_gate_tokens)
    if pooled(s):






        ceil = pool_ceilings(s)
        parts["pool"], parts["pool_added"] = ceil["all"], ceil["added"]
        parts["added_by_harness"] = ceil["added"] + added["lines"]
        parts["all"] = (
            parts["template"] + parts["description"] + parts["notes"] + ceil["all"] + added["lines"]
        )
    return parts


















POOL_ORDER = ("entry", "mail", "actions", "reads", "thinking")


MIN_ORDER = ("entry", "thinking", "actions", "mail", "reads")
HARNESS_PARTS = ("thinking", "mail", "actions", "reads")


POOL_CHARS_PER_TOKEN = 6

POOL_NAMES = {"thinking": "your thinking", "actions": "recent calls",
              "reads": "the list of web searches and page requests", "mail": "its mail",
              "entry": "the context-end text"}


def pooled(s: Any) -> bool:
    """Whether a life carries its parts from one shared allowance (Settings.carry_pool): only
    with the shorter wording (naming.shorter, whose description states no cap of any part),
    the staged ending, the parts counted in tokens (Settings.review_fixes) and the end of the model's
    thinking or nothing carried."""
    return bool(getattr(s, "carry_pool", False) and shorter(s) and s.handover == "staged"
                and getattr(s, "review_fixes", False) and s.carry != "exchanges")


def pool_ceilings(s: Any) -> dict[str, int]:
    """The stated ceilings of the pool, in tokens: "added", what the harness's own parts take
    at most together (pool_added_room: Settings.carry_pool_share of the usable context less
    the harness's lines), and "all", what the five parts take at most together:
    the sum of their allowances (the worst case without the pool), raised by as much as the
    share raises the harness's room above the tenth (none at 0.10)."""
    b = start_budgets(s)
    added = pool_added_room(s)
    return {"all": sum(b[k] for k in ("entry",) + HARNESS_PARTS)
            + max(0, added - added_room(s)), "added": added}


@dataclass
class Part:
    """One part carried into a new context, for share_pool."""
    name: str
    build: Any
    chars: int
    tokens: int
    most_chars: Optional[int] = None
    text: Optional[str] = None
    items: tuple = ()
    used: int = 0
    made_from: int = 0
    whole: bool = True
    exists: bool = False


def _fit(build, chars: int, budget: int, count, floor: int = 1):
    """build(chars) made from fewer characters until it takes at most `budget` tokens (as
    `count` counts them); never from fewer than `floor`. (block, items, tokens, characters), or
    None when even `floor` characters do not fit."""
    if budget <= 0 or chars < floor:
        return None
    for _ in range(16):
        text, ids = build(chars)
        if not text:
            return None
        n = count(text)
        if n <= budget:
            return text, ids, n, chars
        if chars <= floor:
            return None
        chars = max(floor, min(chars - 1, int(chars * budget / n * 0.95)))
    return None


def share_pool(parts: list[Part], count, ceilings: dict[str, int]) -> dict[str, Part]:
    """Share the room of a new context's opening between `parts` (Part, each with its own
    allowance), counting tokens with `count`. First each part is made as it is without the
    pool, within its allowance (in MIN_ORDER, each within what the ceilings still leave); then,
    in POOL_ORDER, each is made again within its tokens and all that is left of the ceilings,
    from as many characters as that room holds when something of it was left out, so what one
    leaves unused goes to the next that needs it. Returns the parts by name, as shared."""
    by = {p.name: p for p in parts}
    left = {"all": ceilings["all"], "added": ceilings["added"]}

    def room(p: Part) -> int:
        r = left["all"]
        if p.name in HARNESS_PARTS:
            r = min(r, left["added"])
        return max(0, r)

    def take(p: Part, made, before: int) -> None:
        if made is None:
            p.text, p.items, p.used, p.made_from = None, (), 0, 0
        else:
            p.text, p.items, p.used, p.made_from = made[0], tuple(made[1]), made[2], made[3]
        grew = p.used - before
        left["all"] -= grew
        if p.name in HARNESS_PARTS:
            left["added"] -= grew


    for name in MIN_ORDER:
        p = by.get(name)

        if p is None or p.chars <= 0:
            continue
        take(p, _fit(p.build, p.chars, min(p.tokens, room(p)), count), 0)
        top = p.most_chars if p.most_chars is not None else max(
            p.chars, ceilings["all"] * POOL_CHARS_PER_TOKEN)
        if p.text is not None and p.made_from >= top:
            p.exists, p.whole = True, True
            continue
        whole = p.build(top)[0]
        p.exists = whole is not None
        p.whole = p.text is not None and p.text == whole


    for name in POOL_ORDER:
        p = by.get(name)
        if p is None or not p.exists:
            continue
        before = p.used
        budget = before + room(p)
        made = None
        if not p.whole and budget > before:
            top = p.most_chars if p.most_chars is not None else budget * POOL_CHARS_PER_TOKEN
            top = max(top, p.made_from)
            made = _fit(p.build, top, budget, count, floor=max(1, p.made_from))
            if made is not None and made[2] < before:
                made = None
        if made is None:


            made = _fit(p.build, p.made_from or p.chars, budget, count) if p.text else None
        take(p, made, before)
        if p.text is None:


            p.exists = p.build(max(p.chars, p.most_chars or 0,
                                   ceilings["all"] * POOL_CHARS_PER_TOKEN))[0] is not None
    return by


def left_out_line(no: int, names: list[str], first: Optional[int], last: Optional[int],
                  app: bool = False, fallback: bool = False) -> str:
    """The line said in place of the parts carried nothing of for want of room
    (Settings.carry_pool): which, and the archive items of the whole context they came from.
    `app`: the door's messages; `fallback`: no context-end text was saved, so what is carried
    of the thinking holds what the model wrote as well."""
    said = ["its messages" if (n == "mail" and app) else
            "what you thought and wrote" if (n == "thinking" and fallback) else POOL_NAMES[n]
            for n in names]
    listed = said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]
    where = (f" The complete context is in archive items {first}-{last}." if first and last
             else "")
    return f"[Context {no}: {listed} omitted for lack of space.{where}]"


def thinking_head(no: int, shown: int, total: int, first: int, last: int, fallback: bool,
                  reset: bool) -> str:
    """The heading of the end of the model's thinking carried with the shared allowance
    (Settings.carry_pool): how many characters of how many, and the archive items that hold
    all of it. `fallback`: no context-end text was saved, so what the model wrote is in it too;
    `reset`: only from before the repeating began (a guard reset)."""
    what = "what you thought and wrote" if fallback else "your thinking"
    if reset:
        what += " from before it began to repeat"
    count = (f"last {shown:,} of {total:,} characters" if shown < total
             else f"all {total:,} characters")
    where = f"archive item {first}" if first == last else f"archive items {first}-{last}"
    return f"[Context {no}: {count} of {what}. Complete record: {where}.]"
