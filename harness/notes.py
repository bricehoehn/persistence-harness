"""The always-loaded file: self-written, size-capped, every version kept.
The file itself is on the model's disk, reached through a `Files` bridge."""
from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass
from typing import Callable, Optional

from . import archive as A
from .archive import Archive
from .config import NOTES_PATH
from .world.clean import defuse_special_tokens
from .world.files import (
    MAX_FILE_BYTES,
    MAX_READ_BYTES,
    FileHead,
    Files,
    FilesError,
    FilesUnavailable,
    read_complete,
    write_if_unchanged,
)

LARGE_DELETION_MIN_CHARS = 200
LARGE_DELETION_SHARE = 0.5


DIFF_MAX_LINES = 2_000
DIFF_MAX_CHARS = 2_000
VIA_OUTSIDE = "outside"


WRITING_KEY = "notes_writing"
RESTORE_KEY = "notes_restore"
OUTSIDE_KEY = "notes_outside_recorded"
RESTORE_STALE_SECONDS = 600


BYTES_PER_CHAR = 4
OUTSIDE_RECORD = ("{path} is {size:,} bytes (sha256 {digest}); its first {cap:,} characters, "
                  "which hold all of it that is shown, are unchanged since item {item}")


UNREADABLE_NOTES = ("{path} could not be read: it is not an ordinary, readable file of at most "
                    f"{MAX_FILE_BYTES // 1_000_000} MB")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class NoTokenCount(Exception):
    """The tool requires a verified count before saving."""


class NotesTooLarge(Exception):
    """A save refused at a cap: `unit` is "characters" or "tokens"."""
    def __init__(self, size: int, cap: int, unit: str = "characters"):
        super().__init__(f"{size} {unit}; the limit is {cap}")
        self.size, self.cap, self.unit = size, cap, unit


@dataclass(frozen=True)
class NotesShown:
    """The model's notes file as shown at the start of a context: the text (cut at the
    first of the two caps when the file grew past one another way), whether it
    was cut, the whole file's length in characters, and the shown text's tokens
    as the model's server counted them (None when no count could be had: then
    the cap in characters alone decides, and nothing is said of tokens)."""
    text: str
    truncated: bool
    total_chars: int
    tokens: Optional[int]
    version_id: int | None = None


@dataclass(frozen=True)
class NotesVersion:
    id: int
    ts: float
    context_no: Optional[int]
    via: str
    text: str
    chars: int
    added: int
    removed: int
    large_deletion: bool
    item_id: Optional[int] = None


def _delta(old: str, new: str) -> tuple[int, int]:
    """Characters added and removed between two texts, counted by whole lines.
    The part both share at the start and the end is set aside first (linear);
    what is left is compared line by line, or, when that is very long, counted
    as replaced. So the cost stays bounded for a file of any size."""
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) - start and a[-1 - end] == b[-1 - end]:
        end += 1
    a, b = a[start:len(a) - end], b[start:len(b) - end]
    if len(a) > DIFF_MAX_LINES or len(b) > DIFF_MAX_LINES:
        return sum(map(len, b)), sum(map(len, a))
    added = removed = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        gone, new = "".join(a[i1:i2]), "".join(b[j1:j2])
        if op == "replace" and len(gone) <= DIFF_MAX_CHARS and len(new) <= DIFF_MAX_CHARS:

            for op2, k1, k2, l1, l2 in difflib.SequenceMatcher(
                    None, gone, new, autojunk=False).get_opcodes():
                removed += (k2 - k1) if op2 in ("replace", "delete") else 0
                added += (l2 - l1) if op2 in ("replace", "insert") else 0
        elif op != "equal":
            removed, added = removed + len(gone), added + len(new)
    return added, removed


class NotesFile:
    def __init__(self, files: Files, archive: Archive, cap_chars: int, his_edits: bool = True,
                 path: str = NOTES_PATH, outside_record_seconds: int = 300,
                 max_tokens: Optional[int] = None,
                 count_tokens: Optional[Callable[[str], Optional[int]]] = None,
                 token_pieces: Optional[Callable[[str], Optional[list[bytes]]]] = None):
        self.files = files
        self.outside_record_seconds = outside_record_seconds
        self.path = path
        self.archive = archive
        self.db = archive.db
        self.cap = cap_chars






        self.max_tokens = max_tokens
        self._count = count_tokens
        self._pieces = token_pieces



        self.his_edits = his_edits

    def read(self) -> str:
        """The file as it is now. A missing file reads as empty."""
        return read_complete(self.files, self.path) or ""

    def latest(self) -> Optional[NotesVersion]:
        row = self.db.execute(
            "SELECT * FROM notes_versions ORDER BY id DESC LIMIT 1").fetchone()
        return self._version(row) if row else None

    def history(self) -> list[NotesVersion]:
        return [self._version(r) for r in
                self.db.execute("SELECT * FROM notes_versions ORDER BY id")]

    def version(self, version_id: int) -> Optional[NotesVersion]:
        row = self.db.execute(
            "SELECT * FROM notes_versions WHERE id=?", (version_id,)).fetchone()
        return self._version(row) if row else None

    def tokens(self, text: str) -> Optional[int]:
        """The tokens in a text as the model's server counts them: the count kept for
        that very text if there is one, else one question to the server (kept for
        next time). None when no count can be had."""
        known = self.known_tokens(text)
        if known is not None:
            return known
        count = None
        try:
            if self._count is not None:
                count = self._count(text)
            elif self._pieces is not None:
                pieces = self._pieces(text)
                count = None if pieces is None else len(pieces)
        except Exception:
            count = None
        if count is not None:
            self._keep(text, count)
        return count

    def count_with(self, model) -> None:
        """Another model counts from here on, and what the one before it counted is forgotten."""
        self._pieces = getattr(model, "text_pieces", None)
        self._count = None if self._pieces else getattr(model, "count_text", None)
        self.db.execute("DELETE FROM notes_tokens")

    def known_tokens(self, text: str) -> int | None:
        row = self.db.execute(
            "SELECT tokens FROM notes_tokens WHERE sha256=?", (_sha(text),)
        ).fetchone()
        return int(row[0]) if row else None

    def _keep(self, text: str, count: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO notes_tokens(sha256, tokens, ts) VALUES(?,?,?)",
                        (_sha(text), int(count), self.archive.store.clock()))

    def passages(self, text: str, version: NotesVersion | None) -> list[tuple[int, int]]:
        """Ranges from a saved append that remain intact at the same position."""
        if not version or not version.item_id:
            return []
        item = self.archive.get(version.item_id)
        if not item:
            return []
        return [
            (start, end)
            for start, end in item.meta.get("passages", ())
            if text[start:end] == version.text[start:end]
        ]

    def write(
        self,
        text: str,
        context_no: int | None = None,
        *,
        original: str | None = None,
        require_count: bool = False,
        passages: list[tuple[int, int]] | None = None,
    ) -> NotesVersion:
        """Refuse edits over either cap, or without a count if the tool requires one.
        The change is marked in the store before the file is written and recorded
        once it is there; a crash in between is then never taken for an edit made
        outside notes_add and notes_replace (`_pick_up` finishes or drops it). If
        the machine stops answering mid-write the mark stays for the same reason;
        if the machine answers that the file could not be written, nothing is kept."""
        if len(text) > self.cap:
            raise NotesTooLarge(len(text), self.cap)
        if self.max_tokens is not None:
            count = self.tokens(text)
            if count is None and require_count:
                raise NoTokenCount
            if count is not None and count > self.max_tokens:
                raise NotesTooLarge(count, self.max_tokens, "tokens")
        store = self.archive.store
        meta = {"passages": passages} if passages else {}
        store.set(WRITING_KEY, {"text": text, "context_no": context_no, **meta})
        try:
            if original is None:
                self.files.write(self.path, text)
            else:
                write_if_unchanged(self.files, self.path, text, original)
        except FilesError:
            store.set(WRITING_KEY, None)
            raise
        with store.tx():
            version = self._record(text, context_no, via="tool", source=A.SELF, meta=meta)
            store.set(WRITING_KEY, None)
        return version

    def sync(self, context_no: Optional[int] = None) -> Optional[NotesVersion]:
        """Pick up an edit made to the file in any other way (for example from
        the model's shell). Deleting the file counts as emptying it."""
        changed = self._pick_up_file(self._look(), context_no)



        if (
            context_no is not None
            and changed is not None
            and changed.via == "direct"
            and self.max_tokens is not None
            and changed.chars <= self.cap
            and not self.db.in_transaction
        ):
            self.tokens(changed.text)
        return changed

    def record_outside_change(self, text: str, via: str, source: str) -> NotesVersion:
        """Record, as a version made by `source` (not by the model), a change already made
        to the file from outside the loop, so it is never taken for the model's own edit."""
        return self._record(text, None, via=via, source=source)

    def restore(self, version_id: int) -> NotesVersion:
        """Owner-side: put an earlier version back, recorded as the owner's act (the model
        is not told of it; the version is in the model's archive, labelled as what it is,
        if the model ever reads it: the owner's decision). The slow write to the model's disk is done outside
        any transaction, so the loop's database is never held over it; the loop
        still never takes the file for the model's own edit: the restore is marked first,
        and while it is marked the loop records the file as the owner's restore
        once it holds that version, and as nothing before (`_pick_up`). If the
        machine answers that the file could not be written, nothing is recorded."""
        old = self.version(version_id)
        if old is None:
            raise KeyError(version_id)
        try:
            self._check_restore(old)
        except FilesUnavailable as error:
            raise FilesError(
                f"The current file could not be checked before restore ({error})."
            ) from error
        store = self.archive.store
        pending = {"version": version_id, "ts": store.clock()}
        store.set(RESTORE_KEY, pending)
        try:
            self.files.write(self.path, old.text)
        except FilesError:
            store.set(RESTORE_KEY, None)
            raise
        with store.tx():
            if store.get(RESTORE_KEY) != pending:
                return self.latest()
            return self._finish_restore(pending, old)

    def _verified(self, old: NotesVersion) -> bool:
        """A legacy direct edit can stop at either the full read limit or a shorter
        look during recovery. A copy of an unverified edit is still unverified."""
        if old.via == "tool":
            return True
        item = self.archive.get(old.item_id) if old.item_id else None
        return bool(item and item.meta.get("complete"))

    def _check_restore(self, old: NotesVersion) -> None:
        if not old.text or self._verified(old):
            return


        size = len(old.text.encode("utf-8"))
        if size < MAX_READ_BYTES and size % BYTES_PER_CHAR and "\ufffd" not in old.text:
            return
        current = self.files.head(self.path, MAX_READ_BYTES)
        if current is None or (current.whole and current.text == old.text):
            return

        if not current.whole:
            raise FilesError(
                f"Version {old.id} may be incomplete. The current file exceeds the read limit."
            )
        if current.text.startswith(old.text.removesuffix("\ufffd")):
            raise FilesError(f"Version {old.id} may be only the beginning of the current file.")

    def for_wake(self, first_context: bool = False) -> NotesShown:
        """What is shown of the file at the start of a context (NotesShown).
        At the first context of a life a missing file is made, empty, since the model
        is told the file starts empty. Only the part that can be shown is read
        from the model's disk (`Files.head`). A file grown past a cap another way is cut
        at whichever comes first: `cap` characters or `max_tokens` tokens.
        FilesUnreadable when what is there is no ordinary, readable file."""
        found = self._look()
        if found is None and first_context:
            self.files.write(self.path, "")
        self._pick_up_file(found, None)
        version_id = self._shown_version(found)
        text = found.text if found else ""
        total = max(found.chars, len(text)) if found and found.digest else 0
        truncated = len(text) > self.cap or (found is not None and not found.whole)
        text = text[: self.cap]
        if self.max_tokens is None:
            return NotesShown(text, truncated, total, self.tokens(text), version_id)



        known = self.known_tokens(text)
        pieces = None
        if (known is None or known > self.max_tokens) and self._pieces is not None:
            try:
                pieces = self._pieces(text)
            except Exception:
                pieces = None
            if pieces is not None:
                known = len(pieces)
                self._keep(text, known)
        tokens = known if known is not None or self._pieces is not None else self.tokens(text)
        if tokens is not None and tokens > self.max_tokens:
            text, tokens = self._within_tokens(text, tokens, pieces)
            truncated = True
        return NotesShown(text, truncated, total, tokens, version_id)

    def _shown_version(self, found: FileHead | None) -> int | None:
        last = self.latest()
        if last is None:
            return None
        if found is None or found.whole:
            return last.id if last.text == (found.text if found else "") else None
        return last.id if self._matches_head(found, last.text) else None

    def _matches_head(self, found: FileHead, text: str) -> bool:
        """Size, digest and prefix can be observed at different instants on the machine."""
        data = text.encode("utf-8")
        return (
            len(data) == found.size
            and hashlib.sha256(data).hexdigest() == found.digest
            and data[: self.look_bytes].decode("utf-8", errors="replace") == found.text
        )

    def _within_tokens(self, text: str, tokens: int,
                       pieces: Optional[list[bytes]]) -> tuple[str, Optional[int]]:
        """The start of `text` that holds at most `max_tokens` of its tokens, and how
        many it holds. With the server's pieces it is cut exactly where they say (on
        the text as sent, where each special token written as text has a space put
        in: never more than they hold). With a count only, it is cut in proportion,
        and its own count is not known (None)."""
        sent, inserted = defuse_special_tokens(text)
        if pieces is not None and b"".join(pieces) == sent.encode("utf-8"):
            raw = b"".join(pieces[: self.max_tokens])
            head = raw.decode("utf-8", errors="ignore")
            end = len(head)
            if inserted:


                end = 0
                for char in head:
                    if char == text[end]:
                        end += 1
            prefix = text[:end]


            exact = defuse_special_tokens(prefix)[0].encode() == raw
            return prefix, self.max_tokens if exact else None
        return text[: len(text) * self.max_tokens // tokens], None



    @property
    def look_bytes(self) -> int:
        """How much of the file's start one look reads (`_look`; the loop's one-login look,
        loop._advance_looked, asks for exactly this)."""
        return min(MAX_READ_BYTES, (self.cap + 1) * BYTES_PER_CHAR)

    def _look(self) -> Optional[FileHead]:
        return self.files.head(self.path, self.look_bytes)

    def _pick_up_file(self, found: Optional[FileHead],
                      context_no: Optional[int]) -> Optional[NotesVersion]:
        """Store only complete versions. A change past the shown prefix still needs
        just the periodic size and hash unless a pending write needs reconciliation."""
        store = self.archive.store
        if found is None or found.whole:
            return self._pick_up(found.text if found else "", context_no)
        with store.tx():
            pending = store.get(RESTORE_KEY)
            writing = store.get(WRITING_KEY)
            if not writing and not pending:
                last = self.latest()
                if last is not None and last.text[: self.cap] == found.text[: self.cap]:
                    if found.digest:
                        self._note_size(found, last)
                    return None
            if found.size > MAX_READ_BYTES:

                if pending:
                    old = self.version(pending["version"])
                    if old is not None and self._matches_head(found, old.text):
                        return self._finish_restore(pending, old)
                    if store.clock() - pending["ts"] >= RESTORE_STALE_SECONDS:
                        store.set(RESTORE_KEY, None)
                if writing:
                    store.set(WRITING_KEY, None)
                return None
        return self._pick_up(self.read(), context_no)

    def _note_size(self, found: FileHead, last: NotesVersion) -> None:
        """Call inside a transaction."""
        store = self.archive.store
        before = store.get(OUTSIDE_KEY)
        now = store.clock()
        if before is not None and ((before["size"], before["digest"]) == (found.size, found.digest)
                                   or now - before["ts"] < self.outside_record_seconds):
            return
        self.archive.append(
            A.SYSTEM, A.HARNESS, OUTSIDE_RECORD.format(path=self.path, size=found.size,
                                                       digest=found.digest, cap=self.cap,
                                                       item=last.item_id),
            searchable=False, meta={"notes_size": found.size, "sha256": found.digest})
        store.set(OUTSIDE_KEY, {"ts": now, "size": found.size, "digest": found.digest})

    def _pick_up(self, current: str, context_no: Optional[int]) -> Optional[NotesVersion]:


        store = self.archive.store
        with store.tx():
            last = self.latest()
            last_text = last.text if last else ""
            pending = store.get(RESTORE_KEY)
            if pending:
                old = self.version(pending["version"])
                if old is not None and current == old.text:


                    return self._finish_restore(pending, old)
                if store.clock() - pending["ts"] < RESTORE_STALE_SECONDS:
                    return None
                store.set(RESTORE_KEY, None)
            writing = store.get(WRITING_KEY)
            if writing is not None:


                store.set(WRITING_KEY, None)
                if current == writing["text"] and current != last_text:
                    meta = {"passages": writing["passages"]} if writing.get("passages") else {}
                    return self._record(
                        current, writing["context_no"], via="tool", source=A.SELF, meta=meta
                    )
            if current == last_text:
                return None
            via, source = ("direct", A.SELF) if self.his_edits else (VIA_OUTSIDE, A.HARNESS)
            meta = {"complete": True}
            if passages := self.passages(current, last):
                meta["passages"] = passages
            return self._record(current, context_no, via=via, source=source, meta=meta)

    def _finish_restore(self, pending: dict, old: NotesVersion) -> NotesVersion:
        """Call inside a transaction."""
        store = self.archive.store
        meta = {"restored_item": old.item_id}
        if passages := self.passages(old.text, old):
            meta["passages"] = passages
        if self._verified(old):
            meta["complete"] = True
        new = self._record(old.text, None, via=f"owner-restore:{old.id}", source=A.OWNER, meta=meta)
        store.set(RESTORE_KEY, None)
        return new

    def _record(self, text: str, context_no: Optional[int], via: str, source: str,
                meta: Optional[dict] = None) -> NotesVersion:
        with self.archive.store.tx():
            last = self.latest()
            old = last.text if last else ""
            added, removed = _delta(old, text)
            large = removed >= LARGE_DELETION_MIN_CHARS and removed >= LARGE_DELETION_SHARE * len(old)
            item_id = self.archive.append(
                A.NOTE_EDIT, source, text, context_no=context_no, searchable=False,
                meta={"via": via, "added": added, "removed": removed, "large_deletion": large,
                      **(meta or {})})
            cur = self.db.execute(
                "INSERT INTO notes_versions(ts, context_no, via, text, chars, added, removed, "
                "large_deletion, item_id) VALUES(?,?,?,?,?,?,?,?,?)",
                (self.archive.store.clock(), context_no, via, text, len(text), added, removed,
                 1 if large else 0, item_id))
        return self.version(int(cur.lastrowid))

    @staticmethod
    def _version(row) -> NotesVersion:
        return NotesVersion(row["id"], row["ts"], row["context_no"], row["via"], row["text"],
                            row["chars"], row["added"], row["removed"],
                            bool(row["large_deletion"]), row["item_id"])
