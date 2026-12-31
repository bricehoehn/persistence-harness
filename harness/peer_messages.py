"""The messages between two connected runs, on the side of one of them. peers.py holds what is
under way between the two; here is how one run sends, takes in and records them.

A run looks once, when it starts, whether it has a connection (`find`). Without one it has no tool
for this and never looks again. With more than one, no receiver is guessed: it is as without one,
and the host's log says so.

The archive has kinds of its own for them (PEER_IN, PEER_OUT) and a source of its own for what
arrives (PEER), so nothing that counts or lists the owner's messages finds one of these.

A run that is copied, or goes on as a run of its own from a checkpoint, may bring marks and ids
from before. It has no connection, so what is marked is recorded as not sent, and the ids say
nothing to it (`at_start`)."""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path

from . import archive as A
from . import peers
from .archive import Archive, Item
from .peers import PeerError, Peers
from .store import Store
from .text import fmt_ts, marked

# Every word of this that a model can come to see. None says who or what is on the other side.
TOOL = "send_message"
TOOL_SAID = "Puts a message in the channel."
SENT = "sent"
FAILED = f"{TOOL} failed: the message was not sent"
HEADING = "[message on the channel, item {item}, {time}]"
CARRIED_IN = "[arrived on the channel: item {item}, {time}]"
CARRIED_OUT = f"[sent with {TOOL}: item {{item}}, {{time}}]"
ARRIVED_LABEL = "a message that arrived on the channel"
SENT_LABEL = "you sent on the channel"
CARRIED_ONES = f"the ones that arrived on the channel and those {TOOL} sent"
CARRIED_END = "[end of the messages on the channel carried over]"
NOT_SENT = "the message in item {item} could not be put in the channel; it was not sent"


# What the owner's page says of them (ui/life.py).
OWNER_SEES_IN, OWNER_SEES_OUT = "From the other model", "To the other model"

NOT_SENT_RECORD = re.compile(NOT_SENT.replace("{item}", r"(\d+)"))
UNSENT = "peer_unsent"
TAKEN = "peer_taken"
NOT_BEGUN = "peer_not_begun"
LOOK_SECONDS = 0.25

FAULTS = (sqlite3.Error, OSError)


def definition() -> dict:
    return {
        "name": TOOL,
        "description": TOOL_SAID,
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "not_empty": True, "example": "the message"}
            },
            "required": ["text"],
        },
    }


def body(text: str) -> str:
    """A message as it is shown. When a line of it begins with a bracket, as the harness's own
    lines do, every line has the mark of quoted text in front, so none passes for a heading."""
    if any(line.lstrip().startswith("[") for line in text.splitlines()):
        return marked(text)
    return text


def shown(item: Item, tz: str) -> str:
    return HEADING.format(item=item.id, time=fmt_ts(item.ts, tz)) + "\n" + body(item.text)


class Link:
    """The one connection of a run that works. Only the loop takes messages in. A call is sent
    by whichever thread runs it, with the archive of that thread."""

    def __init__(self, folder: Path, connection: str, log: Callable[[str], None]):
        self.folder, self.connection, self.log = folder, connection, log
        self.peers, self.quick = Peers(), Peers(wait=LOOK_SECONDS)
        self._down = False
        self.watched, self._file, self._newest = Peers(wait=0), None, 0

    def arrived(self) -> bool:
        """For the switches' watcher: whether a message was put there since its last look. The file
        is read only when it has changed, and again at the next look if it could not be."""
        try:
            now = os.stat(self.watched.file)
            now = (now.st_mtime_ns, now.st_size)
            if now == self._file:
                return False
            newest = self.watched.newest(self.folder, self.connection)
        except FAULTS:
            return False
        before, self._file, self._newest = self._newest, now, max(newest, self._newest)
        return newest > before

    def send(self, archive: Archive, text: str, ctx: int | None, call: str | None) -> bool:
        """Recorded first, with a mark that it is still to go out. A crash before the mark is
        cleared leaves it, and the next start puts the message there (`at_start`)."""
        store, now = archive.store, archive.store.clock()
        message = {"connection": self.connection, "message": peers.new_id()}
        with store.tx():
            item = archive.append(
                A.PEER_OUT,
                A.SELF,
                text,
                context_no=ctx,
                searchable=False,
                meta={**({"tool_use_id": call} if call else {}), **message},
            )
            store.set(UNSENT, [*store.get(UNSENT, []), {"item": item, "ts": now, **message}])
        try:
            self.peers.put(self.connection, self.folder, message["message"], text, now)
        except (PeerError, *FAULTS) as e:
            self.log(f"the message in item {item} could not be sent to the connected run: {e}")
            _not_sent(archive, item, ctx)
            return False
        _cleared(store, item)
        return True

    def waits(self, store: Store) -> bool:
        """Whether a message is there that this run has not taken in."""
        return not store.get(NOT_BEGUN) and bool(self._new(store))

    def take(self, archive: Archive, ctx: int, chars: int) -> list[Item]:
        """The messages that wait, as items of the archive, oldest first. Call inside the
        transaction that shows them. At most `chars` characters, but always one whole message.
        More comes only once the model has begun a reply to these, so that they cannot pile up
        in one request while it cannot be asked."""
        store = archive.store
        if store.get(NOT_BEGUN):
            return []
        new, items = self._new(store), []
        for one in new:
            if items and len(one.text) > chars:
                break
            chars -= len(one.text)
            meta = {"connection": one.connection, "message": one.id, "sent": one.sent}
            items.append(
                archive.get(archive.append(A.PEER_IN, A.PEER, one.text, context_no=ctx, meta=meta))
            )
        if items:
            store.set(
                TAKEN, store.get(TAKEN, []) + [[m.connection, m.id] for m in new[: len(items)]]
            )
            store.set(NOT_BEGUN, True)
        return items

    def taken(self, store: Store) -> None:
        """Say in the store what a transaction of before has taken in. What cannot be said now
        is said later: until then the ids keep it from being taken twice."""
        if not store.get(TAKEN):
            return
        try:
            _say_taken(store, self.quick, self.folder)
        except FAULTS as e:
            self._could_not(e)

    def _new(self, store: Store) -> list[peers.Message]:
        have = {tuple(one) for one in store.get(TAKEN, [])}
        try:
            there = self.quick.waiting(self.folder, peers.AT_ONCE + len(have), self.connection)
        except FAULTS as e:
            self._could_not(e)
            return []
        if self._down:
            self._down = False
            self.log("the messages of the connected run can be read again")
        return [m for m in there if (m.connection, m.id) not in have][: peers.AT_ONCE]

    def _could_not(self, why: Exception) -> None:
        """One line until it works again: the loop tries at every step."""
        if not self._down:
            self._down = True
            self.log(f"the messages of the connected run could not be reached and are tried again at each step: {why}")


def find(folder: Path, log: Callable[[str], None]) -> Link | None:
    """The connection of the run in `folder` now, for as long as it works."""
    try:
        there = Peers().of(folder)
    except FAULTS as e:
        log(f"whether this run is connected to another could not be read, so it starts without: {e}")
        return None
    if len(there) > 1:
        log(f"this run has {len(there)} connections; with more than one it cannot send or get any")
        return None
    return Link(folder, there[0].id, log) if there else None


def reply_begun(store: Store) -> None:
    """The model has begun a reply to a request with what it was given."""
    if store.get(NOT_BEGUN):
        store.set(NOT_BEGUN, False)


def at_start(folder: Path, archive: Archive, log: Callable[[str], None]) -> None:
    """What a crash left half done, whether the run still has its connection or not."""
    store = archive.store
    try:
        for one in store.get(UNSENT, []):
            item = archive.get(one["item"])
            try:
                Peers().put(one["connection"], folder, one["message"], item.text, one["ts"])
            except PeerError as e:
                log(f"the message in item {item.id} was not sent before the stop: {e}")
                _not_sent(archive, item.id, item.context_no)
            else:
                log(f"the message in item {item.id}, recorded before the stop, was sent")
                _cleared(store, item.id)
        if store.get(TAKEN):
            _say_taken(store, Peers(), folder)
    except FAULTS as e:
        log(f"the messages of before the stop could not be settled; the next start tries: {e}")


def _say_taken(store: Store, there: Peers, folder: Path) -> None:
    ids = store.get(TAKEN, [])
    there.taken(folder, [peers.Message(connection, one, "", 0.0) for connection, one in ids])
    store.set(TAKEN, [])


def _cleared(store: Store, item: int) -> None:
    with store.tx():
        store.set(UNSENT, [one for one in store.get(UNSENT, []) if one["item"] != item])


def _not_sent(archive: Archive, item: int, ctx: int | None) -> None:
    with archive.store.tx():
        _cleared(archive.store, item)
        archive.append(
            A.SYSTEM, A.HARNESS, NOT_SENT.format(item=item), context_no=ctx, searchable=False
        )
