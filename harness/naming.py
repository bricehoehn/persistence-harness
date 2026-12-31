"""The names the model is shown, in one place (Settings.new_names): the name of the text a
context ends with (saved when a context ends, by end_context or as its last reply, and shown
when the next one begins), and the names of six tools.

A life begun before these names (Settings.new_names False, EARLIER_DEFAULTS) keeps the words it
began with ("journal entry", "the journal", /memory/journal, and the tools search, read,
notes_add, notes_replace, read_page, desktop), written out where they stand. A new life is
shown SAVED's words and TOOLS_RENAMED's names, put into sentences around them, so that
naming either differently is a change of this table alone (then the renders made again, and
the tests that quote a sentence whole). Nothing here is imported from the rest of the harness.

Inside the harness a tool is known by its earlier name (`canonical`), so that code reading an
archive finds a call by either name: what the model wrote is kept as the model wrote it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Saved:
    """Every word a new life is shown about the text saved when a context ends: its
    "context-end text" (the owner's name), whether given to end_context or a context's last
    reply. Kept here so it can be changed in one place."""
    folder: str

    latest: str
    recent: str
    plural: str
    one: str
    the: str
    that: str
    that_one: str
    by_tool: str
    by_last_reply: str
    by_prompt: str
    reply_saved: str

    none_yet: str
    end: str
    heading: str
    heading_edited: str
    none_for: str
    timeline: str

    label_tool: str
    label_last: str
    label_changed: str
    label_other: str

    cut_off: str



ENTRY_CUT_OFF = ("it is the text of a reply that reached the room left in the context and was "
                 "cut off there")

SAVED = Saved(
    folder="/memory/context-ends",
    latest="your latest context-end text",
    recent="the most recent context-end text",
    plural="the context-end texts",
    one="a context-end text",
    the="the context-end text",
    that="that context-end text",
    that_one="that text",

    by_tool=" as the context-end text, shown when the next context begins",
    by_last_reply=" as the context-end text",
    by_prompt=" as the context-end text, shown when the next context begins",
    reply_saved="the reply saved as the context-end text",
    none_yet="[context-end texts: none yet]",
    end="[end of the context-end text]",
    heading="[context-end text of context {n}{span}: written {ts}{more}; {mark}]",
    heading_edited=("[context-end text of context {n}{span}{more}; its file was edited, and this "
                    "is how it read at {ts}; {mark}]"),
    none_for="[no context-end text was saved for context {n}{why}]",
    timeline="[earlier contexts: the first words of each context-end text]",
    label_tool="context-end text, given to end_context",
    label_last="context-end text, a context's last reply",
    label_changed="context-end text, as you changed its copy",
    label_other="context-end text",
    cut_off=ENTRY_CUT_OFF,
)



SAVED_LINES = {

    "last_line_shown": ("[this context ends with the reply to this line: no tools are offered for "
                        "it, and its text is saved as the context-end text and shown when the next "
                        "context begins; a reply with no text saves none.]"),
    "last_line": ("[this context ends with the reply to this line: no tools are offered for it, "
                  "and its text is saved as the context-end text.]"),

    "ended_by_tool": ("[this context ended here; the text given to it was saved as the context-end "
                      "text]"),

    "stage_last": ("no tools are offered for it, and its text is saved as the context-end text and "
                   "shown when the next context begins."),
    "stage_by_tool": ("end_context ends the context before then, and the text given to it is "
                      "saved in the same way."),

    "turnover_prompt": ("[this context is ending. your reply to this, if it has text and no action "
                        "other than a pause or an alarm, is saved as the context-end text and shown "
                        "when the next context begins.]"),
    "nothing_saved": "[no context-end text was saved: {why}]",

    "copy_not_put": "the copy of the context-end text of context {n} could not be put in {folder}/",
    "copy_not_written": "the copy of the context-end text of context {n} could not be written",

    "record_by_tool": ("context {n} was ended with end_context; the text given to it was saved as the "
                       "context-end text"),
    "record_none": "context {n} ended with no context-end text: {why}",
    "record_cut": ("the last reply of context {n} reached the room left in the context and was cut "
                   "off there; its text was saved as the context-end text"),
    "record_retry": "the reply was not saved as the context-end text ({why}); asked again",
    "record_filled": ("the context filled up before a reply took it past the size at which a "
                      "context ends; the context-end text was asked for"),

    "example": "the text to save",
}


def shorter(s) -> bool:
    """Whether a life is shown the shorter wording (Settings.short_wording, which
    builds on the names here: only with Settings.new_names)."""
    return bool(getattr(s, "short_wording", False) and getattr(s, "new_names", False))


def second(s) -> bool:
    """Whether a life is shown the owner's second description and its tool texts
    (Settings.description_2). It builds on the shorter wording, and speaks of contexts as the
    staged ending has them, with the end of the thinking or nothing carried: elsewhere the
    shorter wording stays."""
    return bool(getattr(s, "description_2", False) and shorter(s)
                and getattr(s, "handover", "") == "staged"
                and getattr(s, "carry", "") != "exchanges")


def unsaid(s) -> bool:
    """Whether a run is told nothing of contexts beforehand (Settings.contexts_unsaid): its
    description is descriptions/description_3.md, KEPT and UNSAID_LINES hold its lines."""
    return bool(getattr(s, "contexts_unsaid", False))



KEPT = Saved(
    folder=SAVED.folder,
    latest="your latest text to keep",
    recent="your latest text to keep",
    plural="your texts to keep",
    one="a text to keep",
    the="your text to keep",
    that="that text",
    that_one="that text",
    by_tool="",
    by_last_reply="",
    by_prompt="",
    reply_saved="the reply saved as your text to keep",
    none_yet="",
    end="[end of your text to keep]",
    heading="[your text to keep: written {ts}{more}; {mark}]",
    heading_edited=("[your text to keep{more}; its file was edited, and this is how it read at "
                    "{ts}; {mark}]"),
    none_for="",
    timeline="[the first words of each earlier text to keep]",
    label_tool="your text to keep",
    label_last="your text to keep",
    label_changed="your text to keep, as you changed its copy",
    label_other="your text to keep",
    cut_off="the reply it comes from was cut off",
)

UNSAID_LINES = {

    "keep": ("[Write what you want to keep for what comes next. Only text works in this reply, no "
             "tools. All of it is saved, and the next context begins with it.]"),
    # A run begun before Settings.keep_text_only.
    "keep_before": ("[Write what you want to keep for what comes next. The text of your reply is "
                    "saved whole, and what comes next begins with it.]"),

    "count": "{used:,} of {size:,} tokens",

    "end_context": ("Ends this context and begins a new one. In your next reply you write what "
                    "you want to keep; its text is saved whole, and the new context begins with "
                    "it. What was in front of you before stays in the archive. Only pause and "
                    "set_alarm can run after this call in the same reply."),
    "cut_off": "your reply was cut off",
    "not_run_cut_off": "[not run: the reply was cut off]",
    "pause_after": "[the pause starts after your next reply]",
    "left_out": "[left out for lack of space: {what}. Results in archive {where}.]",
    "stop": "this is stop {n} for repetition",
    "stop_not_counted": "this stop is not counted",
    "stops_before": "[your replies were stopped {n} times for repetition before this]",
    "rejected": "[what came before could not be continued]",
    "end_said": "Ends your running here: all of it. Nothing here starts it again.",
    "end_two_calls": (" It takes two calls, in two separate replies close together; the first call "
                      "ends nothing."),
    "end_first": ("Not ended. A second call soon, in a later reply, ends your running here: all of "
                  "it. Nothing here starts it again and nothing here undoes it."),
    "end_first_last": ("Not ended. The next reply has no tools, so no second call can follow in "
                       "it, and this first call no longer counts."),
    "requested": "Requested.",
    "thinking_ended": "the harness ended the thinking in a reply before this: {fact}",
    "notes_edited": "An edit of {path} was in progress when this began.",
    "copy_unverified": "the copy of your text to keep could not be verified",
    "copy_not_put": "the copy of your text to keep could not be put in {folder}/",
    "copy_not_written": "the copy of your text to keep could not be written",
}


def saved(s) -> Saved | None:
    """The words for the text saved when a context ends; None: a life begun before new_names."""
    return KEPT if unsaid(s) else SAVED if getattr(s, "new_names", False) else None


def past(s, before: str) -> str:
    """How a heading says where carried things come from: `before` ("of context 3"), or in a run
    that is told nothing of contexts (unsaid) without one."""
    if not unsaid(s):
        return before
    return "Before this" if before[0] == "C" else "before this"


def line_of(s, key: str, before: str) -> str:
    """The line `key` of UNSAID_LINES in a run that has them, `before` in any other."""
    return UNSAID_LINES[key] if unsaid(s) else before






SHORT_LINES = {
    "last_line_shown": ("[this context ends with the reply to this line: no tools are offered for "
                        "it, and its text is saved as the context-end text, and at most its first "
                        "{chars:,} characters are shown when the next context begins; a reply with "
                        "no text saves none.]"),
    "stage_last": ("no tools are offered for it, and its text is saved as the context-end text, "
                   "and at most its first {chars:,} characters are shown when the next context "
                   "begins."),
}






NOT_CARRIED = "{calls} {verb} not carried out until the next context"
NOT_CARRIED_LINES = {

    "refused": "[not run: this context is ending; {not_carried}]",

    "first": "Everything is still carried out until it holds {gate}; from then on {not_carried}.",

    "second": ("{left} are left before it holds {gate}, and at most {to_last} before its last "
               "reply (past {last}). From {gate} on, {not_carried}."),

    "gate": "From here {not_carried}; a call of any of them comes back not run.",

    "context": "{not_carried}",
}






END_CONTEXT_CARRIED = "[text left out: it is the context-end text shown above{where}]"
END_CONTEXT_CARRIED_WHERE = "; item {item} has the whole call"





STOPPED_AT_ONCE = "the harness was stopped at once; what was under way was cut off"
AT_ONCE = {
    "reply": "the harness was stopped at once; the reply under way was cut off",
    "call": "the harness was stopped at once; the {name} call under way was cut off",
    "pause": "the harness was stopped at once during a pause",
    "starting": "the harness was stopped at once while starting; nothing was under way yet",
    "idle": "the harness was stopped at once; nothing was under way",
    None: "the harness was stopped at once",
}

AT_ONCE_BEGINS = "the harness was stopped at once"


def at_once_record(what, name: str = "") -> str:
    """The record of a stop at once for what was under way (`what`: a key of AT_ONCE, or
    ("call", name))."""
    if isinstance(what, tuple):
        what, name = what
    return AT_ONCE.get(what, AT_ONCE[None]).format(name=name)




CUT_LINES = {

    "stop": ("[the harness stopped and restarted. The command and its process group were ended "
             "at the stop. Processes that had left the group were not ended.]"),
    "start": ("[the harness stopped and restarted. The command was still running at restart. It "
              "and its process group were ended then. Processes that had left the group were "
              "not ended.]"),

    "gone": ("[the harness stopped and restarted. The command had already ended when checked. "
             "How it ended, its output and its exit code are unknown.]"),
}


def cut_line(outcome: object) -> str | None:
    """A numeric result is the wrapper status. It cannot establish command launch."""
    if type(outcome) is int and outcome in range(256):
        return (
            "[the harness stopped and restarted. The command wrapper reported exit code "
            f"{outcome}. Whether the command started is unknown.]"
        )
    return CUT_LINES.get(outcome) if isinstance(outcome, str) else None




NOTES_WORDS = {"your": "your notes", "the": "the notes"}



OLD_FOLDER = "/memory/journal"


def folder_of(renamed: bool) -> str:
    """The folder the model's copies are put in: SAVED's, or the one of a life begun before."""
    return SAVED.folder if renamed else OLD_FOLDER





TOOLS_RENAMED = {"search": "archive_search", "read": "archive_read",
                 "notes_add": "memory_append", "notes_replace": "memory_replace",
                 "read_page": "web_fetch", "desktop": "computer"}
_CANONICAL = {new: old for old, new in TOOLS_RENAMED.items()}


def tool(name: str, renamed: bool) -> str:
    """The name a tool known inside the harness as `name` has in a life (Settings.new_names)."""
    return TOOLS_RENAMED.get(name, name) if renamed else name


def canonical(name: str) -> str:
    """The name the harness knows a tool by, whichever of its names was written."""
    return _CANONICAL.get(name, name)


def both(names: Iterable[str]) -> tuple[str, ...]:
    """The names given and, for those renamed, their new names: for matching what an archive
    holds, written under either name."""
    names = tuple(names)
    return names + tuple(TOOLS_RENAMED[n] for n in names if n in TOOLS_RENAMED)








APP_WORDS = {

    "wait_ends": "A message that arrives, or an alarm that has been set, ends either wait early.",
    "wait_ends_watch": ("A message that arrives, an alarm that has been set, or a watch that "
                        "succeeds ends either wait early."),



    "carried_plain": "the ones that arrived and were fetched, and those you sent, in its "
                     "last {hours}",
    "carried_item": "the messages that arrived and were fetched, and those you sent, in its "
                    "last {hours}",

    "carried_item_2": "the messages you fetched and those you sent in its last {hours}",
    "carried_old": "the messages that arrived and were fetched in it and those you sent",
    "carried_part": " the messages of that context,",
    "carried_noun": "those messages",
    "carried_is": "Those messages are",
    "the_messages": "the messages",

    "search_found": " once they are fetched",

    "unread_item": "item {item} is a message that arrived and is not fetched yet",
    "unread_picture": "item {item} is a picture with a message that arrived and is not fetched "
                      "yet",

    "carried_head": "the messages",
    "carried_meaning": ("those that arrived are the ones fetched with post read, and those sent "
                        "the ones taken from ~/Post/outbox"),
    "carried_sent": "sent",
    "carried_end": "[end of the messages carried over]",
}
