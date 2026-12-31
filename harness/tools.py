"""The tool list and the memory tools. The tools for the model's machine (shell, web,
desktop) are added by `world_tools.register`; the loop treats them all alike.

Every tool takes flat, named arguments. A call is checked strictly before it
runs, and a call that does not fit comes back with the exact fix."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field, replace
import re
from typing import Callable, Iterator, Optional

from . import archive as A
from . import file_carrier, mail_files, mailbox, peer_messages, toolcheck
from .archive import Archive, Item
from .config import LONGEST_PAUSE, Settings, has_messages, message_ends_waits
from .naming import (
    APP_WORDS,
    SAVED,
    SAVED_LINES,
    Saved,
    canonical,
    line_of,
    saved,
    second,
    shorter,
    tool,
    unsaid,
)
from .control import host_log
from .notes import NOTES_PATH, WRITING_KEY, NotesFile, NotesTooLarge, NotesVersion, NoTokenCount
from .search import Searcher
from .text import READ_MARK, held, marked, one_line, one_line_is, shown_day, unmarked
from .world.files import (
    FileChanged,
    FilesError,
    FilesUnavailable,
    FilesUnreadable,
    UnverifiedSource,
    WriteUnconfirmed,
)
from .wake import MAIL_HEADING, describe_source, fmt_ts, plain_span
from .wake import MAIL_STATE_PREFIX as wake_MAIL_STATE_PREFIX

NOTE_SOURCES = ["told", "saw", "read", "guess", "mixed"]

SOURCES_SAID = ("told (someone told you), saw (you saw it yourself), read (you read it), guess "
                "(your own guess), mixed")

SEARCH_LIMIT = 10


PASSAGE_LABEL = re.compile(
    r"\[(?P<source>"
    + "|".join(NOTE_SOURCES)
    + r"), (?P<date>\d{4}-\d{2}-\d{2}), near item (?P<item>\d+)"
    r"(?:; edited \d{4}-\d{2}-\d{2})?\]"
)
NOTE_LABEL = re.compile(r"(?:\A|(?<=\n\n)|(?<=\n\r\n))" + PASSAGE_LABEL.pattern)
UNREACHABLE = "{tool} was not run: your machine could not be reached. the file is unchanged."
UNREACHABLE_SAVING = ("not saved: your machine stopped answering while the file was being "
                      "saved, so whether it changed is not known.")
NOT_WRITTEN = "not saved: the file could not be written on your machine. the file is unchanged."

UNREACHABLE_FILES = "{tool} was not run: your files could not be reached. the file is unchanged."


UNREADABLE = "{tool} was not run: the file could not be read. the file is unchanged."
UNREADABLE_SAVING = "not saved: the file could not be read. the file is unchanged."
NOTE_LIMIT = "this call did not change the file. the edit would exceed its size limit."
UNREACHABLE_SAVING_FILES = ("not saved: your files could not be reached while the file was being "
                            "saved, so whether it changed is not known.")
NOT_WRITTEN_FILES = "not saved: the file could not be written. the file is unchanged."
SEARCH_HEAD = "{n} matches, oldest first, each a short passage on one line"
SEARCH_PART = "[a part; item {item} has {chars:,} characters]"


LABEL_CHARS = 256
SEND_FILES = "Files of your machine that go with it: their paths, one on each line."
FILE_FAILED = "send_mail failed: {path}: {why}. Nothing was sent."
TOO_MANY_FILES = "send_mail failed: at most {most} files go with one message. Nothing was sent."
MAIL_FAILED = "send_mail failed: the message could not be put in the mailbox, so it was not sent"
MAIL_NOT_POSTED = "the message in item {item} could not be put in the mailbox; it was not sent"
MAX_ALARM_MINUTES = 5_256_000
MAX_ITEM_NUMBER = 10 ** 12

_DAY_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")



END = "terminate_execution_permanently"
END_CONFIRM = "terminate execution permanently"
END_SAID = "Ends your running here: all of it, not only this context. Nothing here starts it again."

END_TWO_CALLS = (" It takes two calls, in two separate replies in the same context; the first "
                 "call ends nothing.")
END_CONFIRM_TEXT = f"the words {END_CONFIRM}"
END_DESCRIPTION = f"{END_SAID} confirm must be {END_CONFIRM_TEXT}."
END_DESCRIPTION_TWO_CALLS = f"{END_SAID}{END_TWO_CALLS} confirm must be {END_CONFIRM_TEXT}."


def end_description(s: Settings) -> str:
    """The model's end tool's description; in the second description (naming.second) what confirm
    must be is said with confirm (END_CONFIRM_TEXT)."""
    two = line_of(s, "end_two_calls", END_TWO_CALLS) if s.end_tool_calls == 2 else ""
    if second(s):
        return line_of(s, "end_said", END_SAID) + two
    return END_DESCRIPTION_TWO_CALLS if s.end_tool_calls == 2 else END_DESCRIPTION



END_NAMES = (END, "end_all", "end")


END_CONTEXT = "end_context"


def request_tools(s: Settings, ctx: int, tools: list, handover: dict, recap: bool) -> list:
    """The offered definitions for a request or the corresponding saved state."""
    if recap and s.handover == "staged":
        return []
    if (
        s.quiet_rollover
        and not s.voluntary_handover
        and not (handover.get("ctx") == ctx and handover.get("notice") is True)
    ):
        return [entry for entry in tools if entry["name"] != END_CONTEXT]
    return tools


def with_texts(properties: dict, texts: dict[str, str]) -> dict:
    """A tool's parameters with the second description's own text for each (naming.second):
    the one `texts` gives it, or none where it gives none. Everything else of each parameter
    (its type, its bounds, its example) stays as it is."""
    out = {}
    for name, schema in properties.items():
        schema = {k: v for k, v in schema.items() if k != "description"}
        if texts.get(name):
            schema["description"] = texts[name]
        out[name] = schema
    return out


def own_texts(properties: dict) -> dict[str, str]:
    """The texts the parameters have now, for with_texts to keep."""
    return {k: v["description"] for k, v in properties.items() if "description" in v}


def end_context_description(s: Settings) -> str:
    if s.quiet_rollover:
        return (
            "Ends this context and begins a new one. The text is saved in full. "
            "The next context shows as much of it as fits and says if it was cut short. "
            "A pause or an alarm in the same reply is carried out afterwards. "
            "Other calls after it are not run."
        )
    if second(s):


        return (f"Ends this context and begins a new one, once this one holds "
                f"{s.turnover_tokens:,} tokens. text is saved as {SAVED.the}. A pause or an alarm "
                f"in the same reply is carried out afterwards; other calls after it are not run.")
    if shorter(s):

        return (f"Ends this context and begins a new one, once this one holds "
                f"{s.turnover_tokens:,} tokens. text (at most {s.handover_entry_chars:,} "
                f"characters, not empty) is saved and shown at the start of your next context. "
                f"Apart from what is carried over, the rest of this context is no longer in front "
                f"of you, though it stays in the archive. A pause or an alarm in the same reply is "
                f"carried out afterwards; other calls after it are not run.")
    if s.new_names:



        return (f"Ends this context and begins a new one, once this one holds more than about "
                f"{s.turnover_tokens:,} tokens. text (at most {s.handover_entry_chars:,} "
                f"characters, not empty) is saved and shown at the start of your next context. "
                f"Apart from what is carried over, the rest of this context is no longer in front "
                f"of you, though it stays in the archive. A pause or an alarm in the same reply is "
                f"carried out afterwards; other calls after it are not run.")
    if s.wording_fixes:

        return (f"Ends this context: text is saved as the next journal entry, and a new context "
                f"begins, which shows that entry. It is carried out once the context holds more "
                f"than about {s.turnover_tokens:,} tokens; before that it is refused. text holds "
                f"at most {s.handover_entry_chars:,} characters; a longer one, or an empty one, "
                f"is refused. A pause or an alarm in the same reply is carried out once the "
                f"context has ended; other calls after it in the reply are not run.")
    return (f"Ends this context: text is saved as the next journal entry, and a new context "
            f"begins. It is carried out once the context holds more than about "
            f"{s.turnover_tokens:,} tokens; before that it is refused. text holds at most "
            f"{s.handover_entry_chars:,} characters; a longer one is refused. A pause or an "
            f"alarm in "
            f"the same reply is carried out once the context has ended; other calls after it "
            f"in the reply are not run.")

READ_MAIL = "read_mail"
READ_MAIL_DESCRIPTION = ("Shows a message from the mailbox: the oldest unread one, or the one "
                         "with the item number given.")
NO_UNREAD = "no message is unread"
NOT_A_MESSAGE = "read_mail was not run: item {item} is not a message that arrived"

PAST_END = "[{length:,} characters in all; nothing from offset {offset} on]"
UNREAD_ITEM = "item {item} is a message that read_mail has not shown yet"
UNREAD_PICTURE = "item {item} is a picture with a message that read_mail has not shown yet"
MAIL_PICTURE_LINE = "[picture {n} of {of} with this message]"


UNREAD_ITEM_APP = APP_WORDS["unread_item"]
UNREAD_PICTURE_APP = APP_WORDS["unread_picture"]



MAIL_STATE_PREFIX = wake_MAIL_STATE_PREFIX
MAIL_STATE_MODES = ("off", "counts", "last_sent")
_NOT_POSTED = re.compile(r"^the message in item (\d+) could not be put in the mailbox")


def mail_state_line(db, tz: str, mode: str = "counts", upto: Optional[int] = None) -> str:
    """The mailbox's state, from the archive up to item `upto` (all of it when None).
    "counts": how many messages arrived (the one being shown among them), and how many the model
    sent with send_mail, the last with its time and item; "last_sent": only the last the model
    sent. Sent: a message of the model's that the archive records and that was put in the mailbox:
    not recorded as failed to be put there, and not still marked as waiting to be put
    there (mailbox.UNPOSTED; put there at the next start), whatever the model was told of the
    call (a call stopped while it ran is told as of unknown outcome; its message, once
    recorded, is put in the mailbox all the same). Those still waiting are said apart.
    Lives recorded before the calls were noted with their messages read the same way."""
    bound = upto if upto is not None else 2 ** 62
    row = db.execute("SELECT value FROM state WHERE key=?", (mailbox.UNPOSTED,)).fetchone()
    waiting = {m["item"] for m in json.loads(row[0])} if row and row[0] else set()
    failed = set()
    for (text,) in db.execute("SELECT text FROM items WHERE kind=? AND source=? AND id<=? AND "
                              "text LIKE 'the message in item % could not be put in the mailbox%'",
                              (A.SYSTEM, A.HARNESS, bound)):
        found = _NOT_POSTED.match(text)
        if found:
            failed.add(int(found.group(1)))
    recorded = [(r[0], r[1]) for r in db.execute(
        "SELECT id, ts FROM items WHERE kind=? AND id<=? ORDER BY id", (A.MAIL_OUT, bound))
        if r[0] not in failed]
    sent = [r for r in recorded if r[0] not in waiting]
    held = len(recorded) - len(sent)
    unknown = (f"; {held} more recorded and not yet put in the mailbox" if held else "")
    if mode == "last_sent":
        if not sent:
            return f"{MAIL_STATE_PREFIX}none sent with send_mail{unknown}]"
        last, ts = sent[-1]
        return (f"{MAIL_STATE_PREFIX}the last sent with send_mail was at {fmt_ts(ts, tz)} "
                f"(item {last}){unknown}]")
    arrived = db.execute("SELECT COUNT(*) FROM items WHERE kind=? AND id<=?",
                         (A.MAIL_IN, bound)).fetchone()[0]
    if not sent:
        what = "none sent with send_mail"
    else:
        last, ts = sent[-1]
        what = (f"1 sent with send_mail, at {fmt_ts(ts, tz)} (item {last})" if len(sent) == 1
                else f"{len(sent)} sent with send_mail, the last at {fmt_ts(ts, tz)} "
                     f"(item {last})")
    return f"{MAIL_STATE_PREFIX}{arrived} arrived; {what}{unknown}]"


def read_mail_definition() -> dict:
    return {"name": READ_MAIL, "description": READ_MAIL_DESCRIPTION,
            "input_schema": {"type": "object", "properties": {
                "item": {"type": "integer", "minimum": 1, "maximum": MAX_ITEM_NUMBER}},
                "required": []}}


def search_description(outside: str = "", notes_path: str = NOTES_PATH,
                       notice: bool = False, renamed: Saved | None = None,
                       read: str = "read", mailbox: bool = True, app: bool = False,
                       second: bool = False) -> str:
    """What the archive search finds and does not (see search.Filters and the
    `searchable` flag of each item), with `outside`, the results of the model's
    machine's tools, when it has them. `notice`: mail_delivery "notice", where a
    message is found once read_mail has shown it. `mailbox` False (no door, Settings.door
    "none"): no messages to speak of. `app` (Settings.door "app"): a message is found once it
    is fetched with post read (post.Posting). `second`: the second description's wording
    (naming.second)."""


    entries = renamed.plural if renamed else "the journal entries"
    found = f"what you wrote, thought and did, {entries}, messages that arrived"
    if app:
        found += APP_WORDS["search_found"]
    elif notice:
        found += " once read_mail has shown them"
    if not mailbox:
        found = f"what you wrote, thought and did, {entries}"
    if second:


        return (f"Searches the archive: {found}{', ' + outside if outside else ''}. The closest "
                f"matches come back oldest first, one item to a line, in quotation marks.")
    if renamed:


        return (f"Searches the archive: {found}{', ' + outside if outside else ''}. Up to 10 "
                f"of the closest matches come back, or as many as limit says (at most 50), "
                f"listed oldest first.")
    return (f"Searches the archive. It finds {found}{', ' + outside if outside else ''}. It "
            f"does not find the harness's own lines, replies of yours that were cut off, or the "
            f"versions of {notes_path}; {read} shows those, by item number or by date. Results "
            f"are listed oldest first.")


def safe_text(text: str) -> str:
    """Text that can be written as UTF-8: a lone half of a surrogate pair (from a
    page's odd encoding, a site's JSON, an argument) becomes '?'."""
    return text.encode("utf-8", "replace").decode("utf-8")


@dataclass
class ToolResult:
    text: str
    source: str = A.HARNESS
    origin: Optional[str] = None
    is_error: bool = False


    searchable: bool = False


    cap: Optional[int] = None

    images: list[str] = field(default_factory=list)


    refused: bool = False

    image_lines: list[str] = field(default_factory=list)


    opens: Optional[int] = None


    end_call: Optional[str] = None



    head_lines: Optional[int] = None


Handler = Callable[[dict, Optional[int]], ToolResult]


def _noted(said: str, note: str) -> str:
    """A result or refusal with a tool's note on how it read the call (ToolBox.readers) at its
    end, inside its last full stop."""
    if not note:
        return said
    return f"{said[:-1]} ({note})." if said.endswith(".") else f"{said} ({note})"


class ToolBox:
    before_handler: Callable[[], None] | None = None

    def __init__(self, settings: Settings, archive: Archive, searcher: Searcher,
                 notes: NotesFile):
        self.s = settings
        self.archive = archive
        self.searcher = searcher
        self.notes = notes
        self._defs: dict[str, dict] = {}
        self.calling: Optional[str] = None
        self._handlers: dict[str, Handler] = {}


        self.readers: dict[str, Callable[[object], tuple[object, str]]] = {}
        self._search_outside = ""




        self.remakers: dict[str, Callable[[], None]] = {LONGEST_PAUSE: self._say_longest_pause}
        self.held_settings: list[Settings] = []
        self._register_memory_tools()

    def register(self, definition: dict, handler: Handler) -> None:
        self._defs[definition["name"]] = definition
        self._handlers[definition["name"]] = handler

    peer = None

    def connect(self, peer: peer_messages.Link) -> None:
        """The tool of a run that is connected to another."""
        self.peer = peer
        self.register(peer_messages.definition(), self._send_message)
        self._say_what_ends_waits()

    def message_ends_waits(self) -> bool:
        """Whether any message does: one of the owner's or one of the connected run."""
        return bool(self.peer) or message_ends_waits(self.s)

    def _send_message(self, i: dict, ctx: Optional[int]) -> ToolResult:
        if self.peer.send(self.archive, safe_text(i["text"]), ctx, self.calling):
            return ToolResult(peer_messages.SENT)
        return ToolResult(peer_messages.FAILED, is_error=True)

    def name(self, known_as: str) -> str:
        """The name the model is shown for the tool the harness knows as `known_as` (naming.tool,
        Settings.new_names)."""
        return tool(known_as, self.s.new_names)

    def describe(self, name: str, description: str) -> None:
        """Change what a registered tool's description says: before the life starts, or at a
        context's opening (turnover._apply_next_context; Settings.post_setup "first_message":
        the door's set-up); never otherwise while a context is open. Its place in the list
        stays. `name`: as registered, or as the harness knows it."""
        name = name if name in self._defs else self.name(name)
        self._defs[name] = {**self._defs[name], "description": description}

    def remake(self, keys) -> None:
        """The texts of the tools made from the settings `keys` (config.CONTEXT_BOUND), made
        again from the settings as they are now; only at a context's opening, before anything
        of it is rendered (turnover._apply_next_context)."""
        for key in keys:
            remaker = self.remakers.get(key)
            if remaker is not None:
                remaker()

    def remove(self, name: str) -> None:
        """Take a tool out before the life starts (a trial's comparison without it)."""
        name = name if name in self._defs else self.name(name)
        del self._defs[name], self._handlers[name]

    def _pause_text(self) -> str:
        text = self._pause_ends()
        if self.s.background_tools:
            text += " A call that finishes in the background can also end a pause."
        return text

    def _pause_ends(self) -> str:
        new = self.s.new_names
        if second(self.s):


            return (
                f"Waits until the time has passed, or until "
                f"{'a message arrives or ' if self.message_ends_waits() else ''}an alarm "
                f"comes due."
            )
        return (
            f"Waits until the time has passed, a message arrives or an alarm "
            f"is due{', whichever is first' if new else ''}. The longest pause "
            f"is {plain_span(self.s.max_sleep_seconds)}."
            if self.message_ends_waits()
            else f"Waits until the time has passed or an alarm is due"
            f"{', whichever is first' if new else ''}. The longest pause is "
            f"{plain_span(self.s.max_sleep_seconds)}."
        )

    def _alarm_text(self) -> str:
        d2, new = second(self.s), self.s.new_names
        pause_limit = plain_span(self.s.max_sleep_seconds, exact=d2)
        alarm_display = "its note"
        if self.s.alarm_item_fallback and self.s.handover == "staged":
            alarm_display += " or, if space is short, the number of the archive item containing it"
        return (
            f"Sets an alarm. When it comes due, a pause under way ends, and the "
            f"time line shows {alarm_display}. It can be set for more than "
            f"{pause_limit} ahead; that does not make a "
            f"pause longer than {pause_limit}."
            if d2
            else f"Sets an alarm. When it comes due, a pause then under way ends, and "
            f"the time line shows {alarm_display}. It can be set for more than "
            f"{pause_limit} ahead; setting one does not "
            f"make a pause longer than its limit of "
            f"{pause_limit}."
            if new
            else "Sets an alarm. It ends a pause when it comes due. An alarm can be "
            f"set for more than {pause_limit} ahead. "
            f"Setting one does not make a pause longer than its limit of "
            f"{pause_limit}."
            if self.s.wording_fixes
            else "Sets an alarm. It ends a pause when it comes due."
        )

    def _say_longest_pause(self) -> None:
        """The two tools that name the longest pause, made again (`remake`)."""
        self.redescribe()
        self.describe("set_alarm", self._alarm_text())
        pause = self._defs["pause"]
        schema = pause["input_schema"]
        minutes = {**schema["properties"]["minutes"], "maximum": self._most_minutes()}
        schema = {**schema, "properties": {**schema["properties"], "minutes": minutes}}
        self._defs["pause"] = {**pause, "input_schema": schema}

    def _most_minutes(self) -> float:
        """Never more than the limit, and without an endless fraction."""
        return _whole(self.s.max_sleep_seconds * 1000 // 60 / 1000)

    def redescribe(self) -> None:
        """Make pause's and archive_search's descriptions again from `s` as it is now, as they
        are made when the life is built (Settings.post_setup "first_message": at the set-up of
        the door, when messages begin to pass; post.Posting)."""
        self.describe("search", search_description(self._search_outside, self.s.notes_path,
                                                   notice=self.s.mail_delivery == "notice",
                                                   renamed=saved(self.s),
                                                   read=self.name("read"),
                                                   mailbox=has_messages(self.s),
                                                   app=self.s.post_program,
                                                   second=second(self.s)))
        self._say_what_ends_waits()

    def _say_what_ends_waits(self) -> None:
        pause = self._pause_text()
        if "set_watch" in self._defs:
            from .watches import description, pause_description
            pause = pause_description(pause)
            self.describe("set_watch", description(self.s, self.message_ends_waits()))
        self.describe("pause", pause)

    def definitions(self) -> list[dict]:
        return list(self._defs.values())

    def problem(self, name: str, inputs: object) -> Optional[str]:
        """None if the call can be run as written, else what to fix."""

        strict = bool(getattr(self.s, "quoted_in_lines", False))
        if name not in self._defs:

            message = f"there is no tool named {toolcheck.echo(str(name), strict=strict)}."
            if not self.s.quiet_rollover:
                message += f" the tools are: {', '.join(self._defs)}"
            return safe_text(message)
        problem = toolcheck.check(self._defs[name], inputs, strict,
                                  bool(getattr(self.s, "arguments_read_strictly", False)))
        return safe_text(problem) if problem else None

    def run(
        self,
        name: str,
        inputs: object,
        context_no: int | None,
        *,
        ask: Callable[[dict], bool] | None = None,
    ) -> ToolResult:
        """Run a call. Whatever happens, the result's text can be written as UTF-8."""
        note = ""
        if name in self.readers:
            inputs, note = self.readers[name](inputs)
        problem = self.problem(name, inputs)
        if problem:
            return ToolResult(_noted(problem, note), is_error=True, refused=True)
        handler = self._handlers[name]
        policy = self.s.tool_policy
        mode = policy.mode(name, inputs)
        allowed = mode == "allow"
        if mode == "ask" and ask is not None and self.before_handler is not None:
            problem = self._action_problem(name, inputs)
            if problem:
                return ToolResult(_noted(problem, note), is_error=True, refused=True)


            inputs = inputs.copy()
            allowed = (
                ask(inputs) is True
                and policy == self.s.tool_policy
                and handler is self._handlers.get(name)
            )


        if self.before_handler is not None:
            self.before_handler()
            self.before_handler = None
        if not allowed:
            return ToolResult("[not run: permission not granted]", is_error=True, refused=True)
        try:
            result = handler(inputs, context_no)
        except Exception as e:

            host_log(self.s.host_log_path, safe_text(f"{name} failed: {type(e).__name__}: {e}"))
            return ToolResult(f"{name} failed: an error in the harness", is_error=True)
        result.text = safe_text(_noted(result.text, note))
        return result

    @staticmethod
    def _action_problem(name: str, inputs: dict) -> str | None:
        """Check action-specific arguments before asking about a multi-action tool."""
        if canonical(name) == "desktop":
            from .world_tools import _desktop_problem

            return _desktop_problem(inputs, name)
        if name == "set_watch":
            from .watches import _problem

            return _problem(inputs)
        return None



    def _register_memory_tools(self) -> None:
        cap = (f"{self.s.notes_cap_chars:,} characters or about {self.s.notes_max_tokens:,} "
               f"tokens, whichever comes first")
        d2 = second(self.s)

        def params(properties: dict, texts: dict[str, str]) -> dict:

            return with_texts(properties, texts) if d2 else properties

        self.register({
            "name": self.name("search"),
            "description": search_description(notes_path=self.s.notes_path,
                                              notice=self.s.mail_delivery == "notice",
                                              renamed=saved(self.s),
                                              read=self.name("read"),
                                              mailbox=has_messages(self.s),
                                              app=self.s.post_program, second=d2),
            "input_schema": {"type": "object", "properties": params({
                "query": {"type": "string", "not_empty": True, "example": "words to look for"},
                "mode": {"type": "string", "enum": ["both", "keyword", "similar"],
                         "description": "keyword matches words; similar matches meaning; "
                                        "both is the default"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, {
                "mode": "keyword matches words; similar matches meaning; both if not given",
                "limit": f"{SEARCH_LIMIT} if not given"}),
                "required": ["query"]},
        }, self._search)
        new = self.s.new_names
        self.register({
            "name": self.name("read"),




            "description": (f"Shows one item by its number, or the items of one day in order, up "
                            f"to {self.s.read_cap_chars:,} characters at a time. It takes item or "
                            f"date, not both."
                            if d2 else
                            f"Shows the archive itself: one item by its number, up to "
                            f"{self.s.read_cap_chars:,} characters at a time (offset goes "
                            f"further), or the items of one day in order, up to "
                            f"{self.s.read_cap_chars:,} characters at a time (after_item goes "
                            f"further). Each line of an item's text is shown with "
                            f"{READ_MARK.strip()} in front. It takes item or date, not both."
                            if new else
                            f"Reads the archive: one item by its number, up to "
                            f"{self.s.read_cap_chars:,} characters at a time (offset goes "
                            f"further), or everything from one day in order. Each line of an "
                            f"item's text is shown with {READ_MARK.strip()} in front. It takes "
                            f"item or date, not both."),
            "input_schema": {"type": "object", "properties": params(read_properties := {
                "item": {"type": "integer", "minimum": 1, "maximum": MAX_ITEM_NUMBER},
                "date": {"type": "string",
                         "description": "YYYY-MM-DD: a day in the same zone as the times shown"},
                "offset": {"type": "integer", "minimum": 0, "maximum": MAX_ITEM_NUMBER,
                           "description": "with item: start this many characters in"},
                "after_item": {"type": "integer", "minimum": 0, "maximum": MAX_ITEM_NUMBER,
                               "description": "with date: only the items after this item number"}},
                {**own_texts(read_properties), "item": "the item's number"}),
                "required": []},
        }, self._read)
        short = shorter(self.s)

        shown_from = "" if unsaid(self.s) else " It is shown from the next context on."
        change_from = "" if unsaid(self.s) else " The change is shown from the next context on."
        self.register({
            "name": self.name("notes_add"),







            "description": (f"Adds a passage to the end of {self.s.notes_path}, with a label "
                            f"[source, date, near item N] in front of it.{shown_from}"
                            if d2 else
                            f"Adds a passage to the end of {self.s.notes_path}, the file shown "
                            f"at the start of every context; it is shown from the next context "
                            f"on. A label [source, date, near item N] is put in front of it. "
                            f"source says where it comes from: {SOURCES_SAID}."
                            if short else
                            f"Adds a passage to the end of {self.s.notes_path}, the file shown "
                            f"at the start of every context; the passage is part of what is "
                            f"shown from the next context on. A passage that would take the file "
                            f"past {cap}, is refused; the label [source, date, near item N] put "
                            f"in front of each passage (N: the newest item) counts toward that. "
                            f"Every version it saves is kept in the archive. source says where it "
                            f"comes from: {SOURCES_SAID}."
                            if new else
                            f"Adds a passage to the end of {self.s.notes_path} (the file's "
                            f"limit is {cap}). source says where it comes from: {SOURCES_SAID}. "
                            "A label, [source, date, near "
                            "item N] with N the newest item number, is put in front of the "
                            "passage and counts toward the limit."),
            "input_schema": {"type": "object", "properties": params({
                "text": {"type": "string", "not_empty": True, "example": "the passage to add"},
                "source": {"type": "string", "enum": NOTE_SOURCES}}, {"source": SOURCES_SAID}),
                "required": ["text", "source"]},
        }, self._notes_add)
        self.register({
            "name": self.name("notes_replace"),


            "description": (f"Replaces old with new in {self.s.notes_path}. old must occur there "
                            f"once; an empty new removes it.{change_from} A passage's label "
                            f"is part of the file's text: a change to the passage puts \"; edited\" and the date in its label, and a "
                            f"passage left empty loses its label. The | shown in front of each "
                            f"line is not part of the text."
                            if d2 else
                            f"Replaces old, text that occurs once in {self.s.notes_path}, with "
                            f"new; an empty new removes it. The change is shown from the next "
                            f"context on. A passage's label is part of the file's text: a change "
                            f"to the passage after it puts \"; edited\" and the date in the label, "
                            f"and a passage left empty loses its label. The | shown in front of "
                            f"each line is not part of the text."
                            if short else
                            f"Replaces one passage of {self.s.notes_path}. old must be text "
                            f"that occurs exactly once in the file; an empty new removes it. The "
                            f"change is part of what is shown from the next context on. A change "
                            f"that would take the file past {cap}, is refused. The label in front "
                            f"of a passage is part of the file's text, and a change to the "
                            f"passage after it puts the date of the change in the label, as "
                            f"[source, date, near item N; edited date]; the | shown in front of "
                            f"each line of the file is not part of its text. Every version it "
                            f"saves is kept in the archive."
                            if new else
                            f"Replaces one passage of {self.s.notes_path}. old must be "
                            "text that occurs exactly once in the file. An empty new "
                            "removes the passage. The label in front of a passage is part of "
                            "the file's text, and a change to the passage after it puts the "
                            "date of the change in the label, as [source, date, near item N; "
                            "edited date]; the | shown in front of each line of the file is not "
                            "part of its text."),
            "input_schema": {"type": "object", "properties": {
                "old": {"type": "string", "not_empty": True, "example": "the passage as it stands"},
                "new": {"type": "string", "example": "the new passage"}},
                "required": ["old", "new"]},
        }, self._notes_replace)
        self.register({
            "name": "pause",


            "description": self._pause_text(),


            "input_schema": {"type": "object", "properties": {
                "minutes": {"type": "number", "minimum": 0,
                            "maximum": self._most_minutes()}},
                "required": ["minutes"]},
        }, lambda i, c: ToolResult("pause is carried out by the harness"))
        self.register(
            {
                "name": "set_alarm",



                "description": self._alarm_text(),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "in_minutes": {
                            "type": "number",
                            "minimum": 0,
                            "maximum": MAX_ALARM_MINUTES,
                        },

                        "note": (
                            {"type": "string", "max_length": self.s.alarm_note_chars}
                            if self.s.alarm_note_chars is not None
                            else {"type": "string"}
                        ),
                    },
                    "required": ["in_minutes", "note"],
                },
            },
            self._set_alarm,
        )
        if self.s.mailbox:
            self.register({
                "name": "send_mail",
                "description": "Puts a message in the mailbox.",
                "input_schema": {"type": "object", "properties": {
                    "text": {"type": "string", "not_empty": True, "example": "the message"},
                    **({"files": {"type": "string", "description": SEND_FILES}}
                       if self.s.sends_files else {})},
                    "required": ["text"]},
            }, self._send_mail)
        if self.s.mailbox and self.s.mail_delivery == "notice":
            self.register(read_mail_definition(), self._read_mail)
        if self.s.voluntary_handover:
            self.register(
                {
                    "name": END_CONTEXT,
                    "description": line_of(
                        self.s,
                        "end_context",
                        "Requests a new context. Your next reply has no tools. Its text is saved "
                        "as your account for the next context, which then begins automatically. "
                        "Only pause and set_alarm can run after this call in the same reply.",
                    ),
                    "input_schema": {"type": "object", "properties": {}},
                },
                lambda _i, _c: ToolResult(f"{END_CONTEXT} is carried out by the harness"),
            )
        elif self.s.handover == "staged" and not unsaid(self.s):
            limit = (
                "not empty"
                if self.s.quiet_rollover
                else f"not empty, at most {self.s.handover_entry_chars:,} characters"
            )
            self.register(
                {
                    "name": END_CONTEXT,
                    "description": end_context_description(self.s),
                    "input_schema": {
                        "type": "object",
                        "properties": params(
                            {
                                "text": {
                                    "type": "string",
                                    "not_empty": True,
                                    "example": (
                                        SAVED_LINES["example"]
                                        if self.s.new_names
                                        else "the journal entry"
                                    ),
                                }
                            },
                            {"text": limit},
                        ),
                        "required": ["text"],
                    },
                },
                lambda _i, _c: ToolResult(f"{END_CONTEXT} is carried out by the harness"),
            )
        self.register({
            "name": END,
            "description": end_description(self.s),
            "input_schema": {"type": "object", "properties": params({
                "confirm": {"type": "string", "enum": [END_CONFIRM], "example": END_CONFIRM}},
                {"confirm": END_CONFIRM_TEXT}),
                "required": ["confirm"]},
        }, lambda i, c: ToolResult(f"{END} is carried out by the harness"))



    def _line(self, item: Item) -> str:
        return (f"item {item.id}, {fmt_ts(item.ts, self.s.shown_timezone)}, "
                f"{describe_source(item, self.s.notes_path, self.s.review_fixes, saved(self.s))}")

    def _search(self, i: dict, ctx: Optional[int]) -> ToolResult:


        hits = self.searcher.search(
            i["query"],
            k=int(i.get("limit") or SEARCH_LIMIT),
            mode=i.get("mode") or "both",
            heads=True,
        )
        if not hits:
            return ToolResult("no matches")
        out = [SEARCH_HEAD.format(n=len(hits))]
        for h in hits:
            snippet = one_line(h.snippet)



            said = held(snippet) if getattr(self.s, "quoted_in_lines", False) \
                else json.dumps(snippet, ensure_ascii=False) if self.s.review_fixes \
                else f'"{snippet}"'

            item = replace(h.item, text=self.archive.text_head(h.item.id, LABEL_CHARS)[0])
            line = f"- {self._line(item)}: {said}"
            if not one_line_is(self.archive.text_pieces(item.id), snippet):

                line += " " + SEARCH_PART.format(item=item.id,
                                                 chars=self.archive.text_length(item.id))
            out.append(line)
        return ToolResult("\n".join(out))

    def _read(self, i: dict, ctx: Optional[int]) -> ToolResult:
        if ("item" in i) == ("date" in i):
            return ToolResult(f'{self.name("read")} was not run: give either "item" (an item '
                              f'number) or "date" (YYYY-MM-DD), one of them.', is_error=True)
        if ("item" in i and "after_item" in i) or ("date" in i and "offset" in i):
            return ToolResult(
                f'{self.name("read")} was not run: "offset" applies only to "item" '
                'and "after_item" only to "date".',
                is_error=True,
            )
        return self._read_item(i) if "item" in i else self._read_day(i)

    def _read_item(self, i: dict) -> ToolResult:
        item = self.archive.head(int(i["item"]))
        if item is None:
            return ToolResult(f"there is no item {i['item']}; the newest is item "
                              f"{self.archive.last_id()}", is_error=True)
        if item.id in mailbox.hidden_items(self.archive.store):
            return ToolResult(self._unread_line(item))
        limit = self.s.read_cap_chars
        offset = int(i.get("offset") or 0)
        item = replace(item, text=self.archive.text_head(item.id, LABEL_CHARS)[0])
        length = self.archive.text_length(item.id)
        body = self.archive.text_part(item.id, offset, offset + limit) if offset < length else ""
        tail = ""
        if offset and offset >= length:
            return ToolResult(f"[{self._line(item)}]\n"
                              + PAST_END.format(length=length, offset=offset))
        if offset + limit < length:
            tail = f"\n[{length:,} characters in all; the rest starts at offset {offset + limit}]"
        start = f"; from character {offset:,}" if offset else ""
        return ToolResult(f"[{self._line(item)}{start}]\n{marked(body)}{tail}")

    def _read_day(self, i: dict) -> ToolResult:
        after = int(i.get("after_item") or 0)
        try:



            heads = self.archive.heads_on_day(i["date"], self.s.shown_timezone, after)
            first = next(heads, None)
        except ValueError:
            strict = getattr(self.s, "quoted_in_lines", False)
            if strict and _DAY_FORM.fullmatch(i["date"]):

                return ToolResult(f'{self.name("read")} was not run: there is no such day; '
                                  f'you gave {held(i["date"])}', is_error=True)


            return ToolResult(f'{self.name("read")} was not run: "date" must be written '
                              f'YYYY-MM-DD; you gave {held(i["date"]) if strict else json.dumps(i["date"], ensure_ascii=False)}',
                              is_error=True)
        if first is None:
            return ToolResult("nothing in the archive for that day" if not after
                              else "nothing further that day")
        try:
            return self._read_day_from(itertools.chain([first], heads), after)
        finally:
            heads.close()

    def _read_day_from(self, heads: Iterator[Item], after: int) -> ToolResult:
        limit = self.s.read_cap_chars
        out: list[str] = []
        used, last_shown = 0, after
        hidden = mailbox.hidden_items(self.archive.store)



        reach = limit + 8
        for head in heads:
            if head.id in hidden:
                entry, it = f"[{self._unread_line(head)}]\n", head
            else:
                text, whole = self.archive.text_head(head.id, reach)
                it = replace(head, text=text)


                entry = f"[{self._line(it)}]\n{marked(text)}\n"
            if used and used + len(entry) > limit:
                out.append(f"[there is more that day, after item {last_shown}]")
                break

            if len(entry) == limit + 1:
                entry = entry[:-1]
            if len(entry) > limit and it.text is not None:



                cut = (f"[cut; item {it.id} has the rest]" if self.s.new_names
                       else f"[cut; read item {it.id} has the rest]")
                if shorter(self.s):

                    head = len(entry) - len(marked(it.text)) - 1
                    at = shown_of_marked(it.text, max(0, limit - head))
                    cut = f"[cut; item {it.id} has the rest, from offset {at}]"
                entry = entry[:limit] + f"\n{cut}\n"
            out.append(entry)
            used += len(entry)
            last_shown = it.id
        return ToolResult("\n".join(out))

    def _unread_line(self, item: Item) -> str:
        """What read says of an item of a message not read yet: only that it is one (with
        Settings.door "app": not yet fetched)."""
        if self.s.post_program:
            return (UNREAD_PICTURE_APP if item.kind == A.PICTURE else UNREAD_ITEM_APP).format(
                item=item.id)
        return (UNREAD_PICTURE if item.kind == A.PICTURE else UNREAD_ITEM).format(item=item.id)

    def _read_mail(self, i: dict, ctx: Optional[int]) -> ToolResult:
        """A message that arrived, with its heading and pictures, as a message shown
        with the time is shown in the other mode. The loop marks it read with the
        record of this result (actions._run_one)."""
        if "item" in i:
            item = self.archive.get(int(i["item"]))
            if item is None or item.kind != A.MAIL_IN:
                return ToolResult(NOT_A_MESSAGE.format(item=i["item"]), is_error=True)
        else:
            waiting = mailbox.unread(self.archive.store)
            if not waiting:
                return ToolResult(NO_UNREAD)
            item = self.archive.get(waiting[0]["item"])
        rows = self.archive.db.execute(
            "SELECT meta FROM items WHERE kind=? AND json_extract(meta, '$.mail_item')=? "
            "ORDER BY id", (A.PICTURE, item.id)).fetchall()
        pictures = [json.loads(r["meta"]) for r in rows]
        heading = MAIL_HEADING.format(item=item.id, time=fmt_ts(item.ts, self.s.shown_timezone))
        if self.s.mail_state_line != "off":


            heading += "\n" + mail_state_line(self.archive.db, self.s.shown_timezone,
                                               self.s.mail_state_line)
        return ToolResult(f"{heading}\n{item.text}", images=[p["file"] for p in pictures],
                          image_lines=[MAIL_PICTURE_LINE.format(n=p["n"], of=p["of"])
                                       for p in pictures], opens=item.id,
                          head_lines=heading.count("\n") + 1)



    def _notes_add(self, i: dict, ctx: Optional[int]) -> ToolResult:

        day = shown_day(self.archive.store.clock(), self.s.shown_timezone)
        passage = f"[{i['source']}, {day}, near item {self.archive.last_id()}] {i['text']}"
        try:
            current = self.notes.read()
        except FilesUnreadable:
            return ToolResult(UNREADABLE.format(tool=self.name("notes_add")), is_error=True)
        except FilesUnavailable:
            return ToolResult(self._said(UNREACHABLE, UNREACHABLE_FILES).format(
                tool=self.name("notes_add")), is_error=True)
        return self._save_notes(ctx, current, passage)

    def _notes_replace(self, i: dict, ctx: Optional[int]) -> ToolResult:
        try:
            current = self.notes.read()
        except FilesUnreadable:
            return ToolResult(UNREADABLE.format(tool=self.name("notes_replace")), is_error=True)
        except FilesUnavailable:
            return ToolResult(self._said(UNREACHABLE, UNREACHABLE_FILES).format(
                tool=self.name("notes_replace")), is_error=True)
        found = _occurrences(current, i["old"])
        if found != 1:
            problem = (
                "that text is not in the file"
                if found == 0
                else f"that text occurs {found} times in the file"
            )
            bare = unmarked(i["old"])
            if found == 0 and bare != i["old"] and bare in current:

                problem += (f" (it is there without the {READ_MARK.strip()} in front of each "
                            f"line: that mark is not part of the file)")
            return ToolResult(f"{self.name('notes_replace')} was not run: {problem}. the file is "
                              f"unchanged.",
                              is_error=True)
        return self._save_notes(ctx, current, i["new"], old=i["old"])

    def _said(self, with_machine: str, memory_only: str) -> str:
        """The wording for the model's kind of life: a memory-only life has no machine to name."""
        return with_machine if self.notes.his_edits else memory_only

    def _notes_too_large(self, e: NotesTooLarge) -> str:
        if self.s.quiet_rollover:
            if e.unit == "tokens":
                return NOTE_LIMIT
            return f"{NOTE_LIMIT} {e.size:,} characters, limit {e.cap:,}."
        about = "about " if e.unit == "tokens" and not shorter(self.s) else ""
        return (
            f"not saved: the file would be {about}{e.size:,} {e.unit} and the "
            f"limit is {about}{e.cap:,}. the file is unchanged."
        )

    def _save_notes(
        self, ctx: int | None, original: str, new: str, *, old: str | None = None
    ) -> ToolResult:
        try:
            if self.notes.his_edits or self.archive.store.get(WRITING_KEY):


                observed = self.notes.sync(ctx)
                if observed is not None and observed.text != original:
                    raise FileChanged(self.notes.path)
            previous = self.notes.latest()
            passages = self.notes.passages(original, previous)
            if old is None:
                text = _append_passage(original, new, passages)
            else:
                day = shown_day(self.archive.store.clock(), self.s.shown_timezone)
                text = replaced_with_label(original, old, new, day, passages)


            bounded = (
                self.s.external_inference and len(text.encode("utf-8")) <= self.s.notes_max_tokens
            )
            v = self.notes.write(
                text,
                ctx,
                original=original,

                require_count=second(self.s) and not bounded and not self.s.cloud,
                passages=passages,
            )
        except NoTokenCount:
            problem = "not saved: the token count was unavailable."
        except FileChanged:
            problem = "not saved: the file changed before the edit could be saved."
        except (UnverifiedSource, WriteUnconfirmed):
            problem = "the save was not confirmed. whether the file changed is not known."
        except NotesTooLarge as e:
            problem = self._notes_too_large(e)
        except FilesUnreadable:
            problem = UNREADABLE_SAVING
        except FilesUnavailable:
            problem = self._said(UNREACHABLE_SAVING, UNREACHABLE_SAVING_FILES)
        except FilesError as e:
            host_log(self.s.host_log_path, f"{self.notes.path} could not be written: {e}")
            problem = self._said(NOT_WRITTEN, NOT_WRITTEN_FILES)
        else:
            return self._notes_saved(text, v, previous)
        return ToolResult(problem, is_error=True)

    def _notes_saved(self, text: str, v: NotesVersion, previous: NotesVersion | None) -> ToolResult:
        replaced = (
            f" the version it replaced is item {previous.item_id} in the archive."
            if previous is not None and previous.item_id
            else ""
        )

        tokens = (
            self.notes.known_tokens(text)
            if self.notes.max_tokens is not None and not self.s.quiet_rollover
            else None
        )
        shown_from = "" if unsaid(self.s) else " it is shown from the start of the next context."
        about = "" if shorter(self.s) else "about "
        size = (
            f" and {about}{tokens:,} of {self.s.notes_max_tokens:,} tokens"
            if tokens is not None
            else ""
        )
        return ToolResult(
            f"saved: the file is now {v.chars:,} of {self.s.notes_cap_chars:,} "
            f"characters{size}.{shown_from}{replaced}"
        )



    def _set_alarm(self, i: dict, ctx: Optional[int]) -> ToolResult:
        now = self.archive.store.clock()
        due = now + float(i["in_minutes"]) * 60
        self.archive.db.execute(
            "INSERT INTO alarms(due_ts, note, set_ts) VALUES(?,?,?)", (due, i["note"], now))
        return ToolResult(f"alarm set for {fmt_ts(due, self.s.shown_timezone)}")

    def _send_mail(self, i: dict, ctx: Optional[int]) -> ToolResult:
        """Recorded first, with a mark that it is still to be put in the outbox;
        then the file is put there, which is the last step. A crash in between
        leaves the mark, and the next start puts the file in place
        (`mailbox.post_unposted`), so a message is never in the outbox without
        its record, nor recorded as sent and never posted. If the file cannot be
        put there now, that is recorded and the model is told it was not sent."""
        text = safe_text(i["text"])
        paths = list(dict.fromkeys(filter(None, map(str.strip, i.get("files", "").splitlines()))))
        if not paths:
            return self._mail_out(text, ctx, {})
        if len(paths) > mail_files.MAX_OUT:
            return ToolResult(TOO_MANY_FILES.format(most=mail_files.MAX_OUT), is_error=True)
        try:

            with file_carrier.taken_out(self.s, self.guest_files, paths) as files:
                return self._mail_out(text, ctx, files)
        except file_carrier.NotTaken as e:
            why = FILE_FAILED.format(path=e.path, why=e.why)
            return ToolResult(safe_text(why), is_error=True)

    guest_files = None

    def _mail_out(self, text: str, ctx: Optional[int], files: dict) -> ToolResult:
        now = self.archive.store.clock()
        store = self.archive.store
        kept, came_with = mail_files.sent(text, files)
        meta = {**({"tool_use_id": self.calling} if self.calling else {}), **came_with}
        with store.tx():


            item_id = self.archive.append(A.MAIL_OUT, A.SELF, kept, context_no=ctx,
                                          searchable=False, meta=meta or None)
            mailbox.mark_unposted(store, item_id, now)
        try:
            mailbox.post_from_him(self.s, text, item_id, now)
        except OSError as e:
            host_log(self.s.host_log_path, f"the message in item {item_id} could not be put in "
                                           f"the outbox: {e}")
            with store.tx():
                mailbox.mark_posted(store, item_id)
                self.archive.append(A.SYSTEM, A.HARNESS, MAIL_NOT_POSTED.format(item=item_id),
                                    context_no=ctx, searchable=False)
            return ToolResult(MAIL_FAILED, is_error=True)
        mailbox.mark_posted(store, item_id)
        return ToolResult("sent")


def shown_of_marked(text: str, chars: int) -> int:
    """How much of `text` the first `chars` characters of text.marked(text) show: the offset in
    `text` where what they leave out begins (line breaks counted as marked counts them)."""
    off = 0
    for line in text.splitlines(keepends=True):
        body = (line.splitlines() or [""])[0]
        shown = f"{READ_MARK}{body}" if body else READ_MARK.rstrip()
        if chars >= len(shown) + 1:
            chars -= len(shown) + 1
            off += len(line)
            continue
        lead = len(READ_MARK) if body else len(READ_MARK.rstrip())
        return off + max(0, min(len(body), chars - lead))
    return len(text)


def _whole(n: float) -> float:
    """A limit as the model reads it: 60, not 60.0."""
    return int(n) if float(n).is_integer() else n


def _occurrences(text: str, old: str) -> int:
    """Count all starts of a nonempty passage, including overlaps."""
    first = text.find(old)
    if first < 0:
        return 0
    if text.find(old, first + 1) < 0:
        return 1


    prefix = [0] * len(old)
    length = 0
    for pos in range(1, len(old)):
        while length and old[pos] != old[length]:
            length = prefix[length - 1]
        if old[pos] == old[length]:
            length += 1
        prefix[pos] = length
    length = count = 0
    for char in text:
        while length and char != old[length]:
            length = prefix[length - 1]
        if char == old[length]:
            length += 1
            if length == len(old):
                count += 1
                length = prefix[length - 1]
    return count


def _append_passage(current: str, passage: str, passages: list[tuple[int, int]]) -> str:
    separator = ""
    if current and not current.endswith(("\n\n", "\n\r\n")):
        separator = "\n" if current.endswith("\n") else "\n\n"
    joined = current + separator + passage
    if not joined.endswith("\n"):
        joined += "\n"
    passages.append((len(current) + len(separator), len(joined)))
    return joined


def replaced_with_label(
    current: str, old: str, new: str, day: str, passages: list[tuple[int, int]] | None = None
) -> str:
    """Update the saved append ranges along with the text. A blank line within
    one append belongs to the same passage, even if another label follows it."""
    if old == new:
        return current
    if not passages:
        return _edit_untracked(current, old, new, day)
    at = current.index(old)
    until = at + len(old)
    before = 0
    for start, end in passages:
        if start <= at < end:
            label = PASSAGE_LABEL.match(current, start, end)
            if label and label.end() <= at and until <= end:
                body = current[label.end() : at] + new + current[until:end]
                if body.strip():
                    changed = current[:start] + _dated(label, day) + body + current[end:]
                else:
                    suffix = current[end:]
                    if suffix.startswith("\n") and any(s == end + 1 for s, _ in passages):
                        suffix = suffix[1:]
                    changed = current[:start] + suffix
            else:
                changed = current[:at] + new + current[until:]
            break
        if end <= at:
            before = end
    else:

        changed = _edit_untracked(current, old, new, day, before)
    passages[:] = _shifted(passages, changed, at, until, len(changed) - len(current))
    return changed


def _shifted(
    passages: list[tuple[int, int]], changed: str, at: int, until: int, shift: int
) -> list[tuple[int, int]]:
    kept = []
    for start, end in passages:
        if end <= at:
            kept.append((start, end))
        elif start >= until:
            kept.append((start + shift, end + shift))
        elif start <= at and until <= end and PASSAGE_LABEL.match(changed, start, end + shift):
            kept.append((start, end + shift))
    return kept


def _dated(label: re.Match, day: str) -> str:
    return f"[{label['source']}, {label['date']}, near item {label['item']}; edited {day}]"


def _edit_untracked(current: str, old: str, new: str, day: str, before: int = 0) -> str:
    """`current` with its one `old` replaced by `new`. When the change is in the text of
    a labelled passage after its label, the label keeps its source, date and item and
    gains the date of this edit ("; edited 2030-01-31", in place of an earlier one); a
    passage left with nothing after its label loses the label too. A change that takes
    in a label itself, or text with no label in front, is made exactly as given."""
    at = current.index(old)
    result = current.replace(old, new)
    label = None


    for m in NOTE_LABEL.finditer(current, before):
        if m.start() > at:
            break
        label = m
    if label is None or at < label.end() or re.search(r"\n\r?\n", current[label.end() : at]):
        return result
    head = current[: label.start()]
    tail = current[label.end() : at] + new + current[at + len(old) :]
    end = re.search(r"\n\r?\n", tail)
    if not (tail if end is None else tail[: end.start()]).strip():
        rest = "" if end is None else tail[end.end() :].lstrip("\r\n")
        if rest:
            return head + rest
        loose = head[before:]
        return head[:before] + (loose.rstrip("\n") + "\n" if loose.strip() else "")
    return head + _dated(label, day) + tail
