"""Copy one approved revision to private draft storage. No run or launch access."""

import hashlib
import sqlite3

from .prompt_library import TEXT_BYTES, Prompt, PromptConflict, PromptError, PromptLibrary
from .run_draft import (
    DraftConflict,
    DraftStore,
    DraftUnavailable,
    RunDraft,
    _check_revision,
    _current,
    _put_opening,
)


def _matches(prompt: Prompt, sha256: str) -> bool:
    return type(sha256) is str and hashlib.sha256(prompt.text.encode("utf-8")).hexdigest() == sha256


def saved_opening(drafts: DraftStore, draft_id: str, version: int) -> Prompt | None:
    """Read a single approved draft. None means default, distinct from empty text."""
    _check_revision(draft_id, version)
    with drafts._connect(read=True) as db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * TEXT_BYTES)
        row = db.execute(
            """SELECT o.draft_id, o.prompt_id, o.prompt_version, o.name, o.text,
                      d.opening_sha256
               FROM drafts d LEFT JOIN draft_openings o USING (draft_id)
               WHERE d.draft_id=? AND d.draft_version=?""",
            (draft_id, version),
        ).fetchone()
    if row is None:
        raise DraftConflict("The draft has changed or is missing.")
    if row[0] is None and row[5] is None:
        return None
    try:
        prompt = Prompt(*row[1:5])
    except PromptError:
        raise DraftUnavailable("The saved opening is invalid.") from None
    if not _matches(prompt, row[5]):
        raise DraftUnavailable("The saved opening is invalid.")
    return prompt


class DraftOpenings:
    """A binding owns its text, independent of later library changes or removal."""

    def __init__(self, drafts: DraftStore, library: PromptLibrary):
        self._drafts = drafts
        self._library = library

    def get(self, draft_id: str, version: int) -> Prompt | None:
        return saved_opening(self._drafts, draft_id, version)

    def bind(
        self, draft_id: str, version: int, prompt_id: str, prompt_version: int, sha256: str
    ) -> RunDraft:
        """Require the digest of the exact UTF-8 text approved by the caller."""
        _check_revision(draft_id, version)
        prompt = self._library.revision(prompt_id, prompt_version)
        if prompt is None or not _matches(prompt, sha256):
            raise PromptConflict("The approved opening is missing or does not match.")
        return self._save(draft_id, version, prompt, sha256)

    def clear(self, draft_id: str, version: int) -> RunDraft:
        """Restore the default opening without changing the library."""
        _check_revision(draft_id, version)
        return self._save(draft_id, version, None, None)

    def _save(
        self, draft_id: str, version: int, prompt: Prompt | None, sha256: str | None
    ) -> RunDraft:
        with self._drafts._connect() as db:
            changed = db.execute(
                """UPDATE drafts SET opening_sha256=?, draft_version=draft_version+1
                   WHERE draft_id=? AND draft_version=?""",
                (sha256, draft_id, version),
            )
            if not changed.rowcount:
                raise DraftConflict("The draft has changed or is missing.")
            if prompt is None:
                db.execute("DELETE FROM draft_openings WHERE draft_id=?", (draft_id,))
            else:
                _put_opening(db, draft_id, prompt)
            return _current(db, draft_id)
