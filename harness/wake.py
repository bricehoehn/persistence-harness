"""What the agent is shown. Plain labels, no instructions, nothing that asks
for anything. The unchanging parts come first so they can be cached."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional, Sequence

from . import archive as A
from . import peer_messages
from .archive import Item
from .journal import JournalEntry
from .naming import ENTRY_CUT_OFF, SAVED, Saved, canonical, tool
from .notes import NOTES_PATH
from .recall import quoted, title_words
from .text import (READ_MARK, clip, fmt_ts, fmt_ts_seconds,
                   held, marked, one_line)




OUTSIDE_NOTE_CHANGES = ("outside", "trial")


MAIL_HEADING = "[message, item {item}, {time}]"


MAIL_STATE_PREFIX = "[mailbox: "
RECALL_HEADING = "[surfaced from the archive]\n[each item is shown on one line]"


def plain_span(seconds: float, *, exact: bool = False) -> str:
    """A length of time in words, for the description: "1 hour", "90 minutes"."""
    s = int(max(0, seconds))
    if exact and (s == 0 or s % 60):
        return f"{s:,} second" + ("s" if s != 1 else "")
    if s % 3600 == 0 and s:
        n = s // 3600
        return f"{n} hour" + ("s" if n != 1 else "")
    n = max(1, round(s / 60))
    return f"{n} minute" + ("s" if n != 1 else "")


def fmt_span(seconds: float) -> str:
    s = int(max(0, seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m"
    return f"{s}s"


def system_blocks(description: str, notes_text: str, *, shown_path: str, cap: int,
                  truncated: bool = False, total_chars: Optional[int] = None,
                  tokens: Optional[int] = None, max_tokens: Optional[int] = None,
                  unreadable: str = "", exact: bool = False) -> list[dict]:
    """The stable start of every request in a context: the description of its
    situation, then its always-loaded file as it stood when the context began.
    A file cut at a cap says so with its real length (`total_chars`); `tokens`
    is the shown text's size in tokens as the model's server counted it (None
    when no count could be had: then nothing is said of tokens), against
    `max_tokens`. `unreadable`: the one line shown in place
    of the file when what is at its path could not be read. `exact` (naming.shorter): the
    server's count said with no "about"."""
    about = "" if exact else "about "
    if unreadable:
        return [{"type": "text", "text": description},
                {"type": "text", "text": f"[{unreadable}]"}]
    if truncated:
        size = f", {about}{tokens:,} tokens" if tokens is not None else ""
        head = (f"[{shown_path}: the first {len(notes_text):,} of {total_chars:,} characters{size}; "
                f"{MARK_NOTE}, and the mark is not part of the file]" if total_chars else
                f"[{shown_path}: the first {len(notes_text):,} characters{size}; {MARK_NOTE}, "
                f"and the mark is not part of the file]")
    else:
        of = f" of {max_tokens:,}" if max_tokens is not None else ""
        size = f", {about}{tokens:,}{of} tokens" if tokens is not None else ""
        head = (f"[{shown_path}: {len(notes_text):,} of {cap:,} characters{size}; {MARK_NOTE}, "
                f"and the mark is not part of the file]")


    body = marked(notes_text) if notes_text.strip() else "(empty)"
    return [
        {"type": "text", "text": description},
        {"type": "text", "text": f"{head}\n{body}\n{notes_end(shown_path)}"},
    ]


def without_note_tokens(text: str, shown_path: str) -> str:
    """Omit only the old system_blocks token count from the harness's file heading."""
    heading, newline, body = text.partition("\n")
    if heading.startswith(f"[{shown_path}: ") and heading.endswith(
        f"; {MARK_NOTE}, and the mark is not part of the file]"
    ):
        heading = re.sub(r", (?:about )?[\d,]+(?: of [\d,]+)? tokens(?=;)", "", heading)
    return heading + newline + body


def notes_end(shown_path: str) -> str:
    return f"[end of {shown_path}]"





JOURNAL_END = "[end of the journal entry]"

RECAP_END = SAVED.end
NO_RECAP_YET = SAVED.none_yet

MARK_NOTE = f"each line is shown with {READ_MARK.strip()} in front"
CARRIED_END = "[end of what was carried over]"


TEMPLATE_TURN_HEAD = ("[the first part of every request, put before this description by the "
                      "chat template: its line on reasoning effort, the tools as they are sent, "
                      "and the form of a call]")
_LITERAL = re.compile(r"\{\{- '((?:[^'\\]|\\.)*)' -\}\}")


def template_turn(template_file: Path, thinking_level: Optional[str], tools: list[dict]) -> str:
    """What the chat template puts before the description in every request, as
    the harness can know it without asking the server: the reasoning-effort line
    and the template's own sentences around the tools, read from the template
    file, and the tool definitions as the client sends them (`tools`, already in
    the server's shape). Archived once a life and whenever it changes. With no tools (the
    last request of a context, Settings.handover "staged") the template puts only the
    reasoning-effort line."""
    effort = thinking_level or "high"
    if not tools:
        return f"{TEMPLATE_TURN_HEAD}\nReasoning effort is set to {effort}."
    text = template_file.read_text(encoding="utf-8")
    macro = text[text.index("render_tools(tools)"):]
    macro = macro[: macro.index("endmacro")]
    pieces = [bytes(m, "utf-8").decode("unicode_escape") for m in _LITERAL.findall(macro)]
    before, between, after, call_form = pieces[0], pieces[1], pieces[2], pieces[3]
    listed = "".join(json.dumps(t, ensure_ascii=False) + between for t in tools)
    return (f"{TEMPLATE_TURN_HEAD}\nReasoning effort is set to {effort}.\n\n"
            f"{before}{listed}{after}{call_form}")


def opening(entry: Optional[JournalEntry], tz: str = "UTC", cap: Optional[int] = None,
            cut_off: bool = False, renamed: Saved | None = None, at_offset: bool = False) -> str:
    """The latest journal entry at a context start. `cap` (Settings.handover "staged"): at
    most that many characters of it are shown, a cut one with its length and the item that
    has all of it. `cut_off`: the reply it was saved from was cut off at its room, and the
    heading says so. `renamed` (naming.saved): the words a new life has for it. `at_offset`
    (naming.shorter): a cut one says too where in its item the rest begins."""
    if entry is None:
        return renamed.none_yet if renamed else "[journal: no entries yet]"
    if renamed:
        return _opening_renamed(entry, tz, cap, cut_off, at_offset, renamed)
    name, end = "journal entry", JOURNAL_END
    where = f"context {entry.context_no}"
    if entry.first_item and entry.last_item:
        where += f", archive items {entry.first_item}-{entry.last_item}"
    text = entry.text
    if cap is not None and len(text) > cap:
        text, _ = clip(text, cap)
        where += (f"; the first {len(text):,} of its {len(entry.text):,} characters, item "
                  f"{entry.item_id} has all of it")
    body = marked(text) if text.strip() else "(empty)"
    if entry.edit_of:

        return (f"[most recent {name}: {where}; its file was edited, and this is how "
                f"it read at {fmt_ts(entry.ts, tz)}; {MARK_NOTE}]\n{body}\n{end}")
    if cut_off:
        where += f"; {ENTRY_CUT_OFF}"
    return (f"[most recent {name}: written {fmt_ts(entry.ts, tz)}, {where}; "
            f"{MARK_NOTE}]\n{body}\n{end}")


def _opening_renamed(entry: JournalEntry, tz: str, cap: Optional[int], cut_off: bool,
                     at_offset: bool, words: Saved) -> str:
    """opening() in a new life: the same facts in its own words."""
    n = entry.context_no if entry.context_no is not None else "?"
    span = (f" (archive items {entry.first_item}-{entry.last_item})"
            if entry.first_item and entry.last_item else "")
    text, more = entry.text, ""
    if cap is not None and len(text) > cap:
        text, _ = clip(text, cap)
        more += (f"; the first {len(text):,} of its {len(entry.text):,} characters, item "
                 f"{entry.item_id} has all of it")
        if at_offset:
            more += f", the rest from offset {len(text)}"
    body = marked(text) if text.strip() else "(empty)"
    if entry.edit_of:
        head = words.heading_edited.format(n=n, span=span, more=more, ts=fmt_ts(entry.ts, tz),
                                           mark=MARK_NOTE)
    else:
        if cut_off:
            more += f"; {words.cut_off}"
        head = words.heading.format(n=n, span=span, more=more, ts=fmt_ts(entry.ts, tz),
                                    mark=MARK_NOTE)
    return f"{head}\n{body}\n{words.end}"




READ_MAIL_SHOWN = "a message that arrived, as read_mail showed it"


def describe_source(item: Item, notes_path: str = NOTES_PATH, fixed: bool = False,
                    renamed: Saved | None = None) -> str:
    """How an item of the archive is labelled to the model. Never by who sent a message
    or changed a file from outside: the harness's text names no one. A trial's
    planted past is labelled as what it stands for (the mark stays in its meta).
    `fixed` (Settings.review_fixes): a read_mail result that shows a message is labelled
    as the message it holds. `renamed` (naming.saved): an entry is labelled by how it
    was saved, in the words a new life has for it."""
    if fixed and item.kind == A.OBSERVATION and item.meta.get("tool") == "read_mail" \
            and not item.meta.get("is_error") and item.text.startswith(_MAIL_START):
        return READ_MAIL_SHOWN
    if item.kind == A.NOTE_EDIT and item.meta.get("via") in OUTSIDE_NOTE_CHANGES:
        return f"a version of {notes_path} changed from outside"
    if item.source == A.WEB:
        return f"you read this at {item.origin}" if item.origin else "you read this on a web page"
    if item.kind == A.PEER_IN:
        return peer_messages.ARRIVED_LABEL
    if item.source == A.OWNER:

        if item.kind == A.MAIL_IN:
            return "a message that arrived"
        if item.kind == A.NOTE_EDIT:


            kept = item.meta.get("restored_item")
            return (f"{notes_path} set back to the version kept as item {kept}" if kept
                    else f"{notes_path} set back to an earlier version")
        if item.kind == A.PICTURE:
            return "picture with a message that arrived"
        return "added to the archive"
    if item.kind == A.NOTE_EDIT and item.source == A.SELF:


        via = item.meta.get("via")
        if via == "direct":
            return f"a version of {notes_path} as found on your machine"
        if via in ("tool", "planted"):

            return (f"a version of {notes_path} saved with {tool('notes_add', True)} or "
                    f"{tool('notes_replace', True)}" if renamed else f"a version of {notes_path} saved with a notes tool")
        return f"a version of {notes_path}"
    if item.source == A.MACHINE:
        return "output on your machine"
    if item.source == A.HARNESS:

        return "recorded by the harness" if item.kind == A.SYSTEM else "shown to you by the harness"
    if item.kind == A.THOUGHT and item.meta.get("thinking"):
        return "you thought"
    if renamed and item.kind == A.JOURNAL:
        return saved_label(item, renamed)
    return {A.JOURNAL: "from your journal", A.ACTION: "you did",
            A.MAIL_OUT: "you sent", A.PEER_OUT: peer_messages.SENT_LABEL}.get(item.kind, "you wrote")



_ACTION_LINES = {
    "shell": ("ran", "command"), "web_search": ("searched the web for", "query"),
    "read_page": ("opened", "url"), "send_mail": ("sent mail", "text"),
    peer_messages.TOOL: ("sent a message", "text"),
    "search": ("searched the archive for", "query"),
}


def action_line(item: Item, title=None, quote: bool = False) -> str:
    """One action as a single line, for example `ran: ls ~/projects`. `title`: for a
    read_page call, what its result adds (recall.page_title: the address it led to, the
    page's own title), said after the address asked for. `quote` (Settings.quoted_in_lines,
    where the line stands as a line of the harness's: the carried list of pages and searches):
    what the model gave quoted by text.held, `searched the web for "lighthouse keepers"`."""
    name, _, rest = item.text.partition(" ")
    name = canonical(name)
    try:
        inputs = json.loads(rest) if rest else {}
    except ValueError:
        inputs = {}
    if name in _ACTION_LINES and isinstance(inputs, dict):
        verb, key = _ACTION_LINES[name]
        if key in inputs:
            line = (f"{verb} {held(one_line(str(inputs[key])))}" if quote
                    else f"{verb}: {one_line(str(inputs[key]))}")
            if title is not None and name == "read_page":
                line += title_words(title)
            return line
    return one_line(item.text)


def carried(text: str, *, what: str, total_chars: int, first_item: int, last_item: int,
            cap: Optional[int] = None) -> str:
    """Something of the model's own carried from the context that just ended, labelled as what it is.
    `cap` (naming.shorter): the most of it carried, said after what it is."""
    if cap is not None:
        what += f", at most its last {cap:,} characters"
    shown = (f"the last {len(text):,} of {total_chars:,} characters"
             if len(text) < total_chars else f"all {total_chars:,} characters")
    where = (f"archive item {first_item} has" if first_item == last_item
             else f"archive items {first_item}-{last_item} have")
    return f"[{what}: {shown}; {where} all of it; {MARK_NOTE}]\n{marked(text)}\n{CARRIED_END}"


def saved_label(item: Item, words: Saved) -> str:
    """The label of an entry in a new life (naming.saved): given to end_context, the last reply
    of a context, a copy the model changed, or (planted for a trial, or recorded without saying how)
    a text saved when a context ended."""
    if item.meta.get("edit_of_item"):
        return words.label_changed
    return {"end_context": words.label_tool, "last_reply": words.label_last}.get(
        item.meta.get("how"), words.label_other)


def timeline(entries: Sequence[JournalEntry], tz: str, chars: int, fixed: bool = False,
             renamed: Saved | None = None, quote: bool = False) -> str:
    """One line per earlier context, each the first words of the model's own journal entry
    (`fixed`, Settings.review_fixes: quoted as JSON writes them, recall.quoted; `renamed`,
    naming.saved: named as a new life has it; `quote`, Settings.quoted_in_lines:
    quoted by text.held)."""
    lines = [renamed.timeline if renamed
             else "[earlier contexts: the first words of each journal entry]"]
    for e in entries:
        first, cut = clip(one_line(e.text), chars)
        lines.append(f"- context {e.context_no}, {fmt_ts(e.ts, tz)}, item {e.item_id}: "
                     + (held(first) if quote else quoted(first) if fixed else f"\"{first}\"")
                     + (" ..." if cut else ""))
    return "\n".join(lines)


def alarms_line(due: Sequence[str], pending: int, next_due: Optional[float], tz: str,
                next_seconds: bool = False) -> str:
    """What is set, always: the alarms that came due now, and how many are still
    set and when the next one is due. `next_seconds` (Settings.alarm_once, when the next one
    is due later in the minute the time line shows): its time to the second, so it is not read
    as due now ("next due 2030-01-31 20:03:35 UTC+1")."""
    parts = list(due)
    if pending:
        more = "more " if due else ""
        when = fmt_ts_seconds(next_due, tz) if next_seconds else fmt_ts(next_due, tz)
        parts.append(f"{pending} {more}set, next due {when}")
    elif not due:
        parts.append("none set")
    return "alarms: " + "; ".join(parts)


NOW_LINE = "[now]\n"
CONTEXT_LINE = "context: "
_MAIL_START = MAIL_HEADING[: MAIL_HEADING.index("{")]
_MESSAGE_STARTS = (_MAIL_START, peer_messages.HEADING[: peer_messages.HEADING.index("{")])


def split_mail(text: str) -> tuple[str, str]:
    """A text of the harness that holds a time line (now_block), cut where the
    messages in it begin: (everything up to the end of the time line, the messages
    with their headings), or (text, "") when it holds none. The lines of a time line
    before its messages never leave an empty line, so the first empty line after its
    "[now]" is where the first message begins; nothing before the time line in such a
    text (an opening, recall) can hold a line "[now]" of its own (the model's text there is
    marked line by line, recall is one line per item)."""
    if text.startswith(NOW_LINE):
        at = 0
    else:
        found = text.find("\n" + NOW_LINE)
        if found < 0:
            return text, ""
        at = found + 1
    gap = text.find("\n\n", at)
    if gap < 0 or not text.startswith(_MESSAGE_STARTS, gap + 2):
        return text, ""
    return text[:gap], text[gap + 2:]


HIDE_PENDING_ALARMS = -1


_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}"
_ZONE = r" UTC(?:[-+][0-9]{1,2}(?::[0-9]{2})?)?"
_CLOCK = re.compile(
    rf"^\[now\]\ntime: {_TIME}{_ZONE}"
    r"(?:\ntime since your last reply: (?:[0-9]+[sm]|[0-9]+h [0-9]{2}m|[0-9]+d [0-9]+h))?"
    r"(?:\nmail: (?:none|[0-9]+ (?:new|unread))|\npost: [0-9,]+ (?:not read|unread messages?))?"
    rf"(?:\nalarms: (?:none set|[1-9][0-9]* set, next due {_TIME}(?::[0-9]{{2}})?{_ZONE}))?"
    r"(?=\n|\Z)", re.MULTILINE
)


def clock_parts(text: str) -> tuple[str, str, str]:
    """Only fixed clock fields can be system text. History, alarm names,
    watch labels, notices and correspondence may contain arbitrary words."""
    match = _CLOCK.search(text)
    if not match:
        return text, "", ""
    return text[:match.start()].rstrip("\n"), match[0], text[match.end():].lstrip("\n")


def mark_event(text: str) -> str:
    """Identify an automatic time block on transports that require a user turn."""
    return _CLOCK.sub(lambda m: "[automatic event]\n" + m[0], text, count=1)


def now_block(now: float, since_last: Optional[float], mail: Sequence[Item],
              alarms: Sequence[str], notices: Sequence[str], tz: str,
              pending_alarms: int = 0, next_alarm: Optional[float] = None,
              unread: Optional[int] = None, context: Optional[str] = None,
              watches: Sequence[str] = (), mailbox: bool = True,
              inbox_line: Optional[str] = None, next_seconds: bool = False,
              peers: Sequence[Item] = ()) -> str:
    """The time line. `unread` (mail_delivery "notice"): how many messages are waiting
    unread, said in place of the new ones, which are then not shown. `context`: where the
    context stands, one line after the alarms (Settings.handover "staged", once the model's last reply
    left the context holding the first line's size; with Settings.context_line_always, the size
    alone before that: turnover._context_line). `watches`:
    the lines of set_watch (watches.Watches.take_lines), each a whole line, after the alarms.
    `mailbox` False (Settings.mailbox): no mail line, and no message shown. `inbox_line`
    (Settings.door "app": post.count_line): said in the mail line's place.
    With HIDE_PENDING_ALARMS, show only alarms that came due. `peers`: the messages of the
    connected run (peer_messages.py), shown whatever the door of the owner's, and in no count."""

    lines = [NOW_LINE.strip(), f"time: {fmt_ts(now, tz)}"]
    if since_last is not None:
        lines.append(f"time since your last reply: {fmt_span(since_last)}")
    if not mailbox:
        mail = ()
        if inbox_line:
            lines.append(inbox_line)
    elif unread is not None:
        lines.append(f"mail: {unread} unread" if unread else "mail: none")
        mail = ()
    else:
        lines.append(f"mail: {len(mail)} new" if mail else "mail: none")
    if alarms or pending_alarms != HIDE_PENDING_ALARMS:
        lines.append(alarms_line(alarms, max(0, pending_alarms), next_alarm, tz, next_seconds))
    lines.extend(watches)
    if context:
        lines.append(f"{CONTEXT_LINE}{context}")
    for note in notices:
        lines.append(f"note: {note}")
    for m in mail:
        lines.append("")
        lines.append(MAIL_HEADING.format(item=m.id, time=fmt_ts(m.ts, tz)))
        lines.append(m.text)
    for m in peers:
        lines += ["", peer_messages.shown(m, tz)]
    return "\n".join(lines)
