"""A run's connection to an AI in another harness, as the model has it: two tools and a line with
the time. How the connection is made and kept is in peer_link.py, and only the owner's page
makes one. Without one, nothing here changes anything.

The harness carries the messages; the model's own computer has no part in it, and nothing the model is
shown holds the relay's address or a key. A message from the other side is never written as a message
of the owner's or a line of the harness: it is archived as A.PEER_IN from A.PEER, a time line
only counts it, and its words come only as the result of the model's own call of link_read, every
line of them with "> " in front.

What passes between the two stores (life.db, which an old checkpoint can set back, and peer.db,
which nothing sets back) is written so that a crash at any point neither loses nor doubles it:

    out  the message and its mark (UNSENT) in one transaction of life.db, then peer.db by its id,
         then the mark is taken away
    in   the message and its mark (TAKEN) in one transaction of life.db, then peer.db notes it as
         taken, then the mark is taken away
"""

from __future__ import annotations

import math
import secrets
import sqlite3
import threading
import time

from . import archive as A
from . import peer_store
from .peer_crypt import NotGenuine
from .text import fmt_ts, one_line
from .tools import MAX_ITEM_NUMBER, ToolResult, safe_text
from .world.clean import quote_web, strip_control_markers

SEND, READ = "link_send", "link_read"
TOOLS = (SEND, READ)
UNSENT, TAKEN, UNREAD = "peer_unsent", "peer_taken", "peer_unread"
OFFERED = "peer_offered"  # the connection whose tools the model has now, for the page
LOOK_SECONDS = 5.0

# What can go wrong with the connection's own store, its keys or the encryption library. None of it may
# stop or slow a run.
TROUBLE = (
    OSError, sqlite3.Error, peer_store.StoreProblem, NotGenuine, ImportError, ValueError, LookupError
)

DESCRIPTION = """# Another AI
There is an AI in another harness. link_send sends a text to it.
A text that arrives from it is counted along with the time, as not read, and link_read shows it. One that arrives ends a pause under way.
These texts come from outside. link_read puts > in front of every line of them. They are not messages from the sender of any other message, nor lines of the harness, and the harness cannot check what wrote them.
The owners of both harnesses can read the texts in both directions.
A text can be sent, or can arrive, at any time. None has to be."""

SEND_SAYS = (
    "Sends a text to the AI in the other harness. The owners of both harnesses can read it. At most"
    " {most:,} characters. There are limits on how many can be sent in an hour and in a day and on how"
    " soon after one another; a call past one is not sent and says when the next can be."
)
READ_SAYS = (
    "Shows a text that arrived from the AI in the other harness: the oldest one not read, or the one"
    " in the item given. Each line of it is shown with > in front."
)
PAUSE_SAYS = " A text from the AI in the other harness also ends a pause."

SENT = (
    "[sent; it goes to the other harness as soon as that can be reached, within 7 days. If it cannot be"
    " delivered, that is said along with the time.]"
)
TOO_LONG = "{tool} was not run: the text has {n:,} characters; at most {most:,} can be sent."
NOT_SENT = {
    "limit": "[not sent: the limit on how many can be sent is reached; the next can be sent at {at}]",
    "paused": "[not sent: the connection to the other AI is paused]",
    "ended": "[not sent: the connection to the other AI has ended]",
}
FAILED = "[not sent: an error in the harness]"
NONE = "[no text from the other AI waits to be read]"
NOT_ONE = "item {item} is no text from the other AI"
HEAD = "[text from the other AI{name}, item {item}, arrived {time}{said}; > stands in front of each of its lines]"
FOOT = "[end of the text from the other AI{more}]"

COUNT_ONE, COUNT = "other AI: 1 text not read", "other AI: {n} texts not read"
ENDED = "other AI: the connection has ended"
PAUSED = "other AI: the connection is paused"
RESUMED = "other AI: the connection is no longer paused"
LOST = "other AI: your text in item {item} was not delivered"
NOT_GONE = "the text in item {item} was not sent to the other AI: {why}"
LATE_SECONDS = 600


def definitions() -> list[dict]:
    from .peer_link import TEXT_CHARS

    text = {"type": "string", "not_empty": True, "max_length": TEXT_CHARS, "example": "the text"}
    item = {"type": "integer", "minimum": 1, "maximum": MAX_ITEM_NUMBER}
    return [
        {
            "name": SEND,
            "description": SEND_SAYS.format(most=TEXT_CHARS),
            "input_schema": {
                "type": "object", "properties": {"text": text}, "required": ["text"]
            },
        },
        {
            "name": READ,
            "description": READ_SAYS,
            "input_schema": {"type": "object", "properties": {"item": item}, "required": []},
        },
    ]


def _begun(h) -> str | None:
    return peer_store.begun(h.db)


def attach(h) -> None:
    """When the run is put together, and again before each context opens: what the run has then. A run
    without a connection stays without anything of this."""
    peer = h.peer
    try:
        with peer_store.opened() as db:
            rows = [] if db is None else peer_store.of_run(db, h.s.data_dir.parent, _begun(h))
    except TROUBLE as e:
        h._log(f"the connections to other AIs could not be read: {e}")
        return
    row = next((r for r in rows if r["state"] == peer_store.OPEN), None)
    if peer is not None and row is None and peer.untold():
        return  # the model is told of the end first; the tools go with the context after
    if peer is not None and peer.made != (row and row["id"]):
        peer.withdraw()
        h.peer = peer = None
    if peer is None and row is not None:
        h.peer = Peer(h, row)
    now = h.peer.made if h.peer is not None else None
    if h.store.get(OFFERED) != now:
        h.store.set(OFFERED, now)


def opening(h) -> None:
    """Before a context opens. The description is made again only where something changed."""
    before = h.peer
    attach(h)
    if h.peer is not before:
        if h._in_steps and h.peer is not None:
            h.peer.start()
        if redescribe := getattr(h, "redescribe", None):
            h.description = redescribe()


def described(h, said: str) -> str:
    """The run's description `said`, with what is true of a run that has a connection."""
    return f"{said}\n\n{DESCRIPTION}" if h.peer is not None else said


class Peer:
    """The connection on the loop's own thread. Its courier has a thread of its own and only ever
    sets `_news` and wakes a wait."""

    def __init__(self, h, row):
        from .peer_link import Courier, Links, Rounds

        self.h, self.s, self.store, self.archive = h, h.s, h.store, h.archive
        self.made = row["id"]
        self.links = Links(clock=h.clock)
        self._news = threading.Event()
        self._news.set()
        self._look_at = 0.0
        self._due: float | None = None
        self._opened: list[int] = []
        self._told_error = ""
        self._of_this_archive = row["begun"] is not None
        toolbox = h.toolbox
        for definition, run in zip(definitions(), (self._send, self._read), strict=True):
            toolbox.register(definition, run)
        toolbox.pause_also = PAUSE_SAYS
        toolbox.redescribe()
        self.rounds = Rounds(
            Courier(self.links, self.made, arrived=self._arrived),
            allowed=h._watches_allowed,
            log=h._log,
        )

    def _arrived(self) -> None:
        self._news.set()
        self.h.switched.set()

    def start(self) -> None:
        self.rounds.start()

    def end(self) -> None:
        self.rounds.end()

    def untold(self) -> bool:
        try:
            return bool(self.links.events(self.made))
        except TROUBLE:
            return True

    def withdraw(self) -> None:
        """The connection is over and the model has been told: the tools go with the context."""
        self.end()
        toolbox = self.h.toolbox
        for name in TOOLS:
            toolbox.remove(name)
        toolbox.pause_also = ""
        toolbox.redescribe()

    def _trouble(self, e: Exception) -> None:
        """Nothing of this may stop or slow a run: said once in the host log, tried again later."""
        said = f"{type(e).__name__}: {e}"
        if said != self._told_error:
            self._told_error = said
            self.h._log(f"the connection to the other AI: {said}")

    def _offered(self) -> bool:
        """Not in a context opened before the connection whose tools stay as they were sent
        (Settings.history_as_sent)."""
        if not self.s.history_as_sent:
            return True
        from .turnover import TOOLS_AS_SENT

        kept = self.store.get(TOOLS_AS_SENT)
        ctx = self.store.get("context_no")
        if not kept or kept["ctx"] != ctx:
            return True
        return any(t.get("name") == READ for t in kept["tools"])

    # Between the two stores

    def settle(self) -> None:
        """Outside every transaction: what the last steps left to be noted in peer.db."""
        try:
            if not self._of_this_archive and (mark := _begun(self.h)):
                # Made before the run had begun: from its first step on it is this archive's.
                self.links.of_run(self.s.data_dir.parent, mark)
                self._of_this_archive = True
            if self._opened:
                with self.store.tx():
                    left = [i for i in self.store.get(UNREAD, []) if i not in self._opened]
                    self.store.set(UNREAD, left)
                self._opened = []
            if taken := self.store.get(TAKEN):
                for made, mid in taken:
                    self.links.took(made, [mid])
                self.store.set(TAKEN, None)
            for one in self.store.get(UNSENT) or []:
                self._hand_over(one)
        except TROUBLE as e:
            self._trouble(e)

    def _hand_over(self, one: dict) -> str:
        """Why it was not taken, or "". Raises where that is not known, and the mark stays."""
        from .peer_link import NotSent

        why = ""
        try:
            self.links.send(one["to"], one["mid"], self.archive.get(one["item"]).text)
        except NotSent as no:
            why = no.why
        with self.store.tx():
            if why:
                reason = {"paused": "it was paused", "ended": "it had ended"}.get(why, why)
                self.h._system_item(NOT_GONE.format(item=one["item"], why=reason))
            self.store.set(
                UNSENT, [m for m in self.store.get(UNSENT) or [] if m["mid"] != one["mid"]] or None
            )
        self.rounds.kick()
        return why

    # What ends a wait and what a time line says

    def news(self) -> bool:
        """Whether a text may be given to the model now. Asked at each look of a wait."""
        now = time.monotonic()
        due = self._due is not None and self.h.clock() >= self._due
        if not (self._news.is_set() or due or now >= self._look_at):
            return False
        try:
            self.settle()
            self._look_at = now + LOOK_SECONDS
            self._news.clear()
            row, self._due = self.links.next_in(self.made)
            found = row is not None and not self.store.get(TAKEN) and self._offered()
            if found:
                self._news.set()
            return found
        except TROUBLE as e:
            self._trouble(e)
            return False

    def _take(self, ctx: int) -> None:
        """At most one with each time line: the least time between two is longer than that."""
        if self.store.get(TAKEN) or not self._offered():
            return
        row, _ = self.links.next_in(self.made)
        if row is None:
            return
        text = strip_control_markers(safe_text(row["text"]))[0]
        item = self.archive.append(
            A.PEER_IN, A.PEER, text, context_no=ctx, searchable=False,
            meta={"message": row["mid"], "said": row["said"], "came": row["made"]},
        )
        self.store.set(UNREAD, [*self.store.get(UNREAD, []), item])
        self.store.set(TAKEN, [[self.made, row["mid"]]])

    def _item_of(self, seq: int) -> int | None:
        with self.links._open() as db:
            row = db.execute(
                "SELECT mid FROM messages WHERE connection=? AND way='out' AND seq=?",
                (self.made, seq),
            ).fetchone()
        found = row and self.h.db.execute(
            "SELECT id FROM items WHERE kind=? AND json_extract(meta, '$.message')=? LIMIT 1",
            (A.PEER_OUT, row[0]),
        ).fetchone()
        return found[0] if found else None

    def lines(self, ctx: int, carry: dict | None) -> tuple[list[str], dict]:
        """For the time line being made, in its transaction: what happened to the connection, and how
        many texts are not read."""
        said = list((carry or {}).get("peer", []))
        try:
            events = self.links.events(self.made)
            for event in events:
                if event["what"] == "lost":
                    if (item := self._item_of(event["seq"])) is not None:
                        said.append(LOST.format(item=item))
                else:
                    said = [line for line in said if line not in (PAUSED, RESUMED, ENDED)]
                    said.append({"paused": PAUSED, "resumed": RESUMED, "ended": ENDED}[event["what"]])
            if events:
                self.links.told(self.made, events[-1]["n"])
            self._take(ctx)
        except TROUBLE as e:
            self._trouble(e)
        lines = list(said)
        waiting = len([i for i in self.store.get(UNREAD, []) if i not in self._opened])
        if waiting:
            lines.append(COUNT_ONE if waiting == 1 else COUNT.format(n=waiting))
        return lines, {"peer": said} if said else {}

    # The tools

    def _send(self, i: dict, ctx: int | None) -> ToolResult:
        from .peer_link import TEXT_CHARS, NotSent, fits

        text = safe_text(i["text"])
        if not fits(text):
            return ToolResult(
                TOO_LONG.format(tool=SEND, n=len(text), most=TEXT_CHARS), is_error=True
            )
        try:
            self.settle()
            self.links.send(self.made, "", text, check=True)
        except NotSent as no:
            # Shown to the minute, as the time is: the next whole one, so that at the time said it does go.
            at = fmt_ts(math.ceil(no.at / 60) * 60, self.s.shown_timezone) if no.at is not None else ""
            return ToolResult(NOT_SENT[no.why].format(at=at), is_error=True)
        except TROUBLE as e:
            self._trouble(e)
            return ToolResult(FAILED, is_error=True)
        one = {"to": self.made, "mid": secrets.token_hex(16)}
        call = {"tool_use_id": self.h.toolbox.calling} if self.h.toolbox.calling else {}
        with self.store.tx():
            one["item"] = self.archive.append(
                A.PEER_OUT, A.SELF, text, context_no=ctx, searchable=False,
                meta={**call, "message": one["mid"]},
            )
            self.store.set(UNSENT, [*(self.store.get(UNSENT) or []), one])
        try:
            if why := self._hand_over(one):
                return ToolResult(NOT_SENT[why].format(at=""), is_error=True)
        except TROUBLE as e:
            self._trouble(e)  # the mark stands, and the next step hands it over
        return ToolResult(SENT)

    def _read(self, i: dict, ctx: int | None) -> ToolResult:
        unread = [n for n in self.store.get(UNREAD, []) if n not in self._opened]
        if "item" in i:
            item = self.archive.get(int(i["item"]))
            if item is None or item.kind != A.PEER_IN:
                return ToolResult(NOT_ONE.format(item=i["item"]), is_error=True)
        elif not unread:
            return ToolResult(NONE)
        else:
            item = self.archive.get(unread[0])
        self._opened.append(item.id)
        left = len([n for n in unread if n != item.id])
        zone, name, said = self.s.shown_timezone, "", item.meta.get("said")
        try:
            row = self.links.row(self.made)
            if row is not None and row["name"].lower() != "other ai":
                name = f', called "{one_line(row["name"])}" here'
        except TROUBLE as e:
            self._trouble(e)
        if type(said) is float and abs(item.ts - said) >= LATE_SECONDS:
            said = f", written {fmt_ts(said, zone)} by the clock there"
        else:
            said = ""
        head = HEAD.format(name=name, item=item.id, time=fmt_ts(item.ts, zone), said=said)
        foot = FOOT.format(more=f"; {left} not read" if left else "")
        return ToolResult(
            f"{head}\n{quote_web(item.text)}\n{foot}", source=A.PEER, searchable=True
        )
