"""The journal: the agent's own account of a context, written before it ends.
The harness attaches where each entry came from; the words are only the agent's.
A copy of each entry is put on the model's disk, reached through a `Files` bridge."""
from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Literal, Optional

from . import archive as A
from .archive import Archive
from .naming import OLD_FOLDER, SAVED_LINES, UNSAID_LINES, folder_of
from .text import shown_day
from .world.files import (
    MAX_READ_BYTES,
    Files,
    FilesError,
    FilesUnreadable,
    WriteUnconfirmed,
    read_complete,
    write_copy,
)

JOURNAL_DIR = OLD_FOLDER
COPY_NOT_WRITTEN = "the copy of journal entry {entry} could not be put in {folder}/"


COPY_NOT_WRITTEN_ITEM = "the copy of journal entry {entry} could not be written"

BY_TOOL, BY_LAST_REPLY = "end_context", "last_reply"
PENDING_COPY = "journal_pending_copy"
UNVERIFIED = "journal_unverified_copies"
CopyOutcome = Literal["written", "failed", "unverified"]
RETRY_SECONDS = 5
SEEN_KEY = "journal_copies_seen"


@dataclass(frozen=True)
class JournalCopy:
    """A reserved file name and the result of copying this context's text."""

    id: int
    ts: float
    path: str
    context_no: int | None
    how: str | None
    digest: str
    outcome: CopyOutcome | None = None


@dataclass(frozen=True)
class JournalEntry:
    id: int
    ts: float
    context_no: Optional[int]
    first_item: Optional[int]
    last_item: Optional[int]
    item_id: Optional[int]
    path: Optional[str]
    text: str
    edit_of: Optional[int] = None



_CURRENT = ("SELECT * FROM journal j WHERE id = (SELECT MAX(id) FROM journal "
            "WHERE COALESCE(edit_of, id) = COALESCE(j.edit_of, j.id))")


class Journal:
    def __init__(self, files: Files, archive: Archive,
                 log: Callable[[str], None] = lambda text: None, his_edits: bool = True,
                 tz: str = "UTC", renamed: bool = False):
        self.files = files

        self.renamed = renamed

        self.tz = tz


        self.his_edits = his_edits
        self.dir = folder_of(renamed)
        self.unsaid = False
        self.archive = archive
        self.db = archive.db
        self.log = log




        self.noter: Optional[Callable[[list[dict]], None]] = None

        self._seen: Optional[dict[str, tuple[float, int]]] = None
        self._failed: dict[str, tuple[tuple[float, int], float]] = {}

    def write(self, text: str, *, context_no: Optional[int], first_item: Optional[int],
              last_item: Optional[int], how: Optional[str] = None) -> JournalEntry:
        """Record an entry and put its copy on the model's disk. If the model's machine cannot
        be reached, FilesUnavailable leaves the entry pending for retry. `how` (BY_TOOL or
        BY_LAST_REPLY): kept in its item's meta in a new life (Settings.new_names), where its
        label says it."""
        copy = self.prepare(text, context_no, how)
        return self.record(copy, text, first_item, last_item)

    def _next_id(self) -> int:


        pending = self.archive.store.get(PENDING_COPY)
        seq = self.db.execute("SELECT seq FROM sqlite_sequence WHERE name='journal'").fetchone()
        return max(seq[0] if seq else 0, pending["id"] if pending else 0) + 1

    def prepare(self, text: str, context_no: int | None, how: str | None) -> JournalCopy:
        """Reserve the copy across restarts. Only the main loop writes journal entries."""
        store = self.archive.store
        digest = hashlib.sha256(text.encode()).hexdigest()
        with store.tx():
            pending = store.get(PENDING_COPY)
            if pending:
                copy = JournalCopy(**pending)
                if (copy.context_no, copy.how, copy.digest) != (context_no, how, digest):
                    raise RuntimeError("another journal copy is pending")
                if copy.outcome is not None:
                    return copy
            else:
                ts = store.clock()
                entry_id = self._next_id()
                path = f"{self.dir}/{entry_id:05d}_{shown_day(ts, self.tz)}.md"
                copy = JournalCopy(entry_id, ts, path, context_no, how, digest)
                store.set(PENDING_COPY, asdict(copy))



        outcome = self._put_copy(copy, text, retry=bool(pending))
        with store.tx():
            if store.get(PENDING_COPY) != asdict(copy):
                raise RuntimeError("journal copy reservation changed")
            copy = replace(copy, outcome=outcome)
            store.set(PENDING_COPY, asdict(copy))
        return copy

    def _matches_copy(self, path: str, text: str) -> bool | None:
        """None for an absent file, False when the original bytes cannot be verified."""
        try:
            head = self.files.head(path, MAX_READ_BYTES)
        except FilesUnreadable:
            return False
        if head is None:
            return None
        data = text.encode()
        return (
            head.whole
            and head.size == len(data)
            and head.text == text
            and (not head.digest or head.digest == hashlib.sha256(data).hexdigest())
        )

    def _put_copy(self, copy: JournalCopy, text: str, *, retry: bool) -> CopyOutcome:
        path = copy.path
        if retry:
            matches = self._matches_copy(path, text)
            if matches is not None:
                return "written" if matches else "unverified"
        try:
            self._note_copy(path, text)
            write_copy(self.files, path, text)
        except WriteUnconfirmed:

            return "unverified"
        except FilesError as e:
            self._note([{"path": path, "cancel": True}, {"path": path + ".tmp", "cancel": True}])
            self.log(f"the copy of journal entry {copy.id} could not be written: {e}")
            return "failed"
        return "written"

    def record(
        self, copy: JournalCopy, text: str, first_item: int | None, last_item: int | None
    ) -> JournalEntry:
        """Publish the version and consume its reservation in the closure transaction."""
        store = self.archive.store
        meta = {"first_item": first_item, "last_item": last_item}
        if self.renamed and copy.how:
            meta["how"] = copy.how
        with store.tx():
            if (
                copy.outcome is None
                or store.get(PENDING_COPY) != asdict(copy)
                or copy.digest != hashlib.sha256(text.encode()).hexdigest()
            ):
                raise RuntimeError("journal copy does not match the pending entry")
            item_id = self.archive.append(
                A.JOURNAL, A.SELF, text, context_no=copy.context_no, meta=meta
            )
            self.db.execute(
                "INSERT INTO journal(id, ts, context_no, first_item, last_item, item_id, "
                "path, text) VALUES(?,?,?,?,?,?,?,?)",
                (
                    copy.id,
                    copy.ts,
                    copy.context_no,
                    first_item,
                    last_item,
                    item_id,
                    copy.path if copy.outcome == "written" else None,
                    text,
                ),
            )
            if copy.outcome != "written":
                self._copy_notice(copy)
            store.set(PENDING_COPY, None)
        return self.get(copy.id)

    def _copy_notice(self, copy: JournalCopy) -> None:
        n = copy.context_no if copy.context_no is not None else "?"
        store = self.archive.store
        if copy.outcome == "unverified":
            store.set(UNVERIFIED, {**store.get(UNVERIFIED, {}), copy.path: copy.id})
            what = (
                f"the context-end text of context {n}"
                if self.renamed
                else f"journal entry {copy.id}"
            )
            said = notice = f"the copy of {what} could not be verified at context end"
            if self.unsaid:
                notice = UNSAID_LINES["copy_unverified"]
        else:
            said = (
                SAVED_LINES["copy_not_written"].format(n=n)
                if self.renamed
                else COPY_NOT_WRITTEN_ITEM.format(entry=copy.id)
            )
            notice = (
                SAVED_LINES["copy_not_put"].format(n=n, folder=self.dir)
                if self.renamed
                else COPY_NOT_WRITTEN.format(entry=copy.id, folder=self.dir)
            )
            if self.unsaid:
                said = UNSAID_LINES["copy_not_written"]
                notice = UNSAID_LINES["copy_not_put"].format(folder=self.dir)
        self.archive.append(A.SYSTEM, A.HARNESS, said, context_no=copy.context_no, searchable=False)

        store.set("notices", store.get("notices", []) + [notice])

    def _note_copy(self, path: str, text: str) -> None:
        """For the owner's record of the model's files: the copy about to be written at `path`, by its
        exact contents, and each state of the file beside it that it is written through
        (path + ".tmp", world.files.ShellFiles.write: WRITE_CHUNK characters of base64 at a
        time), so the record marks only those exact files as the harness's (ownerview). Never
        raises: without a note the file is shown as the model's."""
        if self.noter is None:
            return
        from .world.files import WRITE_CHUNK
        data = text.encode("utf-8")
        b64 = base64.b64encode(data)
        parts = [{"path": path + ".tmp", "type": "f", "of": path, "k": "part",
                  "sha256": hashlib.sha256(base64.b64decode(b64[:end])).hexdigest(),
                  "events": ["appeared", "changed", "deleted"]}
                 for end in range(WRITE_CHUNK, len(b64) + WRITE_CHUNK, WRITE_CHUNK)] \
            if b64 else [{"path": path + ".tmp", "type": "f", "of": path, "k": "part",
                          "sha256": hashlib.sha256(b"").hexdigest(),
                          "events": ["appeared", "changed", "deleted"]}]
        self._note(parts + [{"path": path, "type": "f", "k": "context-end",
                             "sha256": hashlib.sha256(data).hexdigest()}])

    def _note(self, entries: list[dict]) -> None:
        try:
            if self.noter is not None:
                self.noter(entries)
        except Exception as e:
            self.log(f"the note of a context-end copy for the record of the model's files could not be "
                     f"kept: {type(e).__name__}: {e}")

    def _verify_later(self, path: str, unverified: dict[str, int]) -> bool:
        """Only an exact match can link an interrupted copy to its archived entry."""
        entry = self.get(unverified[path])
        if not self._matches_copy(path, entry.text):
            return False
        store = self.archive.store
        with store.tx():
            self.db.execute("UPDATE journal SET path=? WHERE id=?", (path, entry.id))
            del unverified[path]
            store.set(UNVERIFIED, unverified)
        return True

    def _check_edit(self, name: str, mark: tuple[float, int], unverified: dict[str, int]) -> bool:
        if self._seen.get(name) == mark:
            return False
        if name in self._seen:


            self._seen.pop(name)
            self.archive.store.set(SEEN_KEY, self._seen)
        failed = self._failed.get(name)
        if (
            failed
            and failed[0] == mark
            and 0 <= self.archive.store.clock() - failed[1] < RETRY_SECONDS
        ):
            return False
        path = f"{self.dir}/{name}"
        if path in unverified:
            if self._verify_later(path, unverified):
                self._failed.pop(name, None)
            else:
                self._failed[name] = (mark, self.archive.store.clock())
            return False
        return self.his_edits

    def sync(self, _current_context: int | None = None) -> list[int]:
        """Pick up edits the model made to the copies of the model's entries. An edited copy
        counts as a new version: it is added to the archive, linked to the
        original, and is what the model is shown from then on. The original stays.
        Returns the archive items of the new versions."""
        found: list[int] = []
        store = self.archive.store
        unverified = store.get(UNVERIFIED, {})
        if not self.his_edits and not unverified:
            return found
        if self._seen is None:

            self._seen = {name: tuple(mark) for name, mark in store.get(SEEN_KEY, {}).items()}
        try:
            copies = self.files.listing(self.dir, ".md")
        except FilesUnreadable as e:


            self.log(f"the journal copies were not looked at: {e}")
            return found
        for f in copies:
            mark = (f.mtime, f.size)
            if not self._check_edit(f.name, mark, unverified):
                continue
            path = f"{self.dir}/{f.name}"
            row = self.db.execute(f"{_CURRENT} AND path=?", (path,)).fetchone()
            if row is None:
                continue
            try:
                text = read_complete(self.files, path)
            except FilesUnreadable as e:
                self.log(f"the journal copy {path} was not read: {e}")
                text = None
            if text is None:

                self._failed[f.name] = (mark, store.clock())
                continue
            self._failed.pop(f.name, None)
            seen = {**self._seen, f.name: mark}
            if text == row["text"]:
                store.set(SEEN_KEY, seen)
                self._seen = seen
                continue
            root = row["edit_of"] or row["id"]
            with store.tx():


                store.set(SEEN_KEY, seen)
                item_id = self.archive.append(
                    A.JOURNAL, A.SELF, text, context_no=row["context_no"],
                    meta={"first_item": row["first_item"], "last_item": row["last_item"],
                          "edit_of_item": row["item_id"]})
                self.db.execute(
                    "INSERT INTO journal(id, ts, context_no, first_item, last_item, item_id, "
                    "path, text, edit_of) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        self._next_id(),
                        store.clock(),
                        row["context_no"],
                        row["first_item"],
                        row["last_item"],
                        item_id,
                        row["path"],
                        text,
                        root,
                    ),
                )
            self._seen = seen
            found.append(item_id)
        return found

    def get(self, entry_id: int) -> Optional[JournalEntry]:
        row = self.db.execute("SELECT * FROM journal WHERE id=?", (entry_id,)).fetchone()
        return self._entry(row) if row else None

    def latest(self) -> Optional[JournalEntry]:
        """The most recent entry, as it now reads."""
        row = self.db.execute(
            f"{_CURRENT} ORDER BY COALESCE(edit_of, id) DESC LIMIT 1").fetchone()
        return self._entry(row) if row else None

    def entries(self) -> list[JournalEntry]:
        """Every entry as it now reads, oldest first."""
        return [self._entry(r) for r in
                self.db.execute(f"{_CURRENT} ORDER BY COALESCE(edit_of, id)")]

    @staticmethod
    def _entry(row) -> JournalEntry:
        return JournalEntry(row["id"], row["ts"], row["context_no"], row["first_item"],
                            row["last_item"], row["item_id"], row["path"], row["text"],
                            row["edit_of"])
