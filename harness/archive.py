"""The archive: every observation, thought and action, verbatim, never edited."""
from __future__ import annotations

import codecs
import json
from dataclasses import dataclass
from typing import Any, Iterator, Optional

from .store import Store
from .text import day_bounds


SELF = "self"
OWNER = "owner"
WEB = "web"
MACHINE = "machine"
HARNESS = "harness"
PEER = "peer"  # an AI in another harness (peer.py): never the owner, never this model
SOURCES = {SELF, OWNER, WEB, MACHINE, HARNESS, PEER}

THOUGHT = "thought"
ACTION = "action"
OBSERVATION = "observation"
MAIL_IN = "mail_in"
MAIL_OUT = "mail_out"
PEER_IN = "peer_in"
PEER_OUT = "peer_out"
JOURNAL = "journal"
NOTE_EDIT = "note_edit"
WAKE = "wake"
CUT_REPLY = "cut_reply"
PICTURE = "picture"
RECALL = "recall"
SYSTEM = "system"


@dataclass(frozen=True)
class Item:
    id: int
    ts: float
    context_no: Optional[int]
    kind: str
    source: str
    origin: Optional[str]
    text: str
    searchable: bool
    meta: dict

    @staticmethod
    def from_row(row) -> "Item":
        return Item(row["id"], row["ts"], row["context_no"], row["kind"], row["source"],
                    row["origin"], row["text"], bool(row["searchable"]),
                    json.loads(row["meta"]) if row["meta"] else {})

    @staticmethod
    def head_from_row(row, text=None) -> "Item":
        """An item from a row of HEAD_COLUMNS, its text not read (`text`: None, or what the
        reader put there); only for a reader that reads the text it needs by itself."""
        return Item(row["id"], row["ts"], row["context_no"], row["kind"], row["source"],
                    row["origin"], text, bool(row["searchable"]),
                    json.loads(row["meta"]) if row["meta"] else {})



HEAD_COLUMNS = "id, ts, context_no, kind, source, origin, searchable, meta"


class Archive:
    def __init__(self, store: Store):
        self.store = store
        self.db = store.db
        self._encoding: Optional[str] = None

    def append(self, kind: str, source: str, text: str, *, origin: Optional[str] = None,
               context_no: Optional[int] = None, searchable: bool = True,
               meta: Optional[dict[str, Any]] = None) -> int:
        if source not in SOURCES:
            raise ValueError(f"unknown source {source!r}")
        cur = self.db.execute(
            "INSERT INTO items(ts, context_no, kind, source, origin, text, searchable, meta) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (self.store.clock(), context_no, kind, source, origin, text,
             1 if searchable else 0, json.dumps(meta) if meta else None),
        )
        return int(cur.lastrowid)

    def get(self, item_id: int) -> Optional[Item]:
        row = self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return Item.from_row(row) if row else None

    def head(self, item_id: int) -> Item | None:
        """One item's metadata, without reading its text."""
        row = self.db.execute(f"SELECT {HEAD_COLUMNS} FROM items WHERE id=?", (item_id,)).fetchone()
        return Item.head_from_row(row) if row else None

    def last_id(self) -> int:
        row = self.db.execute("SELECT COALESCE(MAX(id), 0) AS m FROM items").fetchone()
        return int(row["m"])

    def count(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"])

    def between(self, first_id: int, last_id: int) -> list[Item]:
        rows = self.db.execute(
            "SELECT * FROM items WHERE id BETWEEN ? AND ? ORDER BY id", (first_id, last_id))
        return [Item.from_row(r) for r in rows]

    def in_context(self, context_no: int) -> list[Item]:
        rows = self.db.execute(
            "SELECT * FROM items WHERE context_no=? ORDER BY id", (context_no,))
        return [Item.from_row(r) for r in rows]








    def heads_on_day(self, day: str, tz: str = "UTC", after: int = 0) -> Iterator[Item]:
        """The items of one calendar day in the zone `tz` (shown_timezone), e.g. '2030-01-31',
        after item `after`, in order, each without its text (`text` is None): read one at a
        time, so a reader that stops early reads no further."""
        start, end = day_bounds(day, tz)
        cur = self.db.execute(
            f"SELECT {HEAD_COLUMNS} FROM items WHERE ts >= ? AND ts < ? AND id > ? ORDER BY id",
            (start, end, after))
        for row in cur:
            yield Item.head_from_row(row)

    def text_head(self, item_id: int, chars: int) -> tuple[str, bool]:
        """The first `chars` characters of an item's text, and whether that is all of it:
        (text, True) when the whole text is at most `chars` long, else (text[:chars], False).
        At most 4 x `chars` bytes of it are read (a character is at most 4 bytes in UTF-8, so
        that many bytes hold at least `chars` characters of a longer text)."""
        return text_prefix(self.db, item_id, chars, self._utf8())

    def text_part(self, item_id: int, start: int, stop: int) -> str:
        """text[start:stop] without reading past the block containing the end."""
        result = []
        at = 0
        for part in self.text_pieces(item_id):
            if at + len(part) > start:
                result.append(part[max(0, start - at) : stop - at])
            at += len(part)
            if at >= stop:
                break
        return "".join(result)

    def text_length(self, item_id: int) -> int:
        """Character count including embedded NULs."""
        return sum(map(len, self.text_pieces(item_id)))

    def text_pieces(self, item_id: int, size: int = 65536) -> Iterator[str]:
        """Read consecutive character blocks without reloading the item for each one."""
        if size <= 0:
            raise ValueError("nonpositive piece size")
        if not self._utf8():
            text = self.get(item_id).text
            for at in range(0, len(text), size):
                yield text[at : at + size]
            return
        decoder = codecs.getincrementaldecoder("utf-8")()
        with self.db.blobopen("items", "text", item_id, readonly=True) as blob:
            tail = ""
            while data := blob.read(size):
                block = tail + decoder.decode(data)
                if len(block) >= size:
                    yield block[:size]
                    tail = block[size:]
                else:
                    tail = block
            tail += decoder.decode(b"", final=True)
            if tail:
                yield tail

    def _utf8(self) -> bool:
        """Whether the database keeps text as UTF-8 (every archive the harness makes does:
        SQLite's default); the byte reads above assume it."""
        if self._encoding is None:
            self._encoding = str(self.db.execute("PRAGMA encoding").fetchone()[0])
        return self._encoding.upper() == "UTF-8"


def text_prefix(db, item_id: int, chars: int, utf8: bool) -> tuple[str, bool]:
    """A prefix on either the archive connection or the indexing worker's."""
    if not utf8:
        text = db.execute("SELECT text FROM items WHERE id=?", (item_id,)).fetchone()[0]
        return text[:chars], len(text) <= chars
    with db.blobopen("items", "text", item_id, readonly=True) as blob:
        data = blob.read(4 * max(0, chars))
        complete = len(data) == len(blob)
    text = codecs.getincrementaldecoder("utf-8")().decode(data, final=complete)
    return text[:chars], complete and len(text) <= chars
