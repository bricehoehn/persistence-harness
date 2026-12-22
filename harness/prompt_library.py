"""Private opening text for future run setup. No template evaluation or file imports.

Removing an item hides it from the library. All saved versions remain on disk and
can be read by ID and version. Callers must make that retention clear before removal.
For a run, copy the chosen revision into its own locked configuration before first start.
"""

import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from itertools import count
from pathlib import Path

from .fixture_targets import direct
from .life_folder import LIFE_FILE

TEXT_BYTES = 64 * 1024
NAME_LIMIT = 120
PAGE_LIMIT = 50
_CURRENT = """FROM prompts p JOIN revisions r
              ON r.prompt_id=p.prompt_id AND r.version=p.version WHERE p.removed=0"""


class PromptError(Exception):
    """Invalid input or unavailable private storage."""


class PromptConflict(PromptError):
    """The selected prompt changed or was removed."""


class PromptUnavailable(PromptError):
    """Private prompt storage cannot safely serve this request."""


def _check_text(text: str) -> None:
    if (
        type(text) is not str
        or len(text) > TEXT_BYTES
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]", text)
        or len(text.encode("utf-8")) > TEXT_BYTES
    ):
        raise PromptError("Expected plain text of at most 64 KiB.")


def import_text(data: bytes) -> str:
    """Decode bounded UTF-8 bytes as supplied, including whitespace and line endings."""
    if type(data) is not bytes or len(data) > TEXT_BYTES:
        raise PromptError("Expected up to 64 KiB of UTF-8 text.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise PromptError("Expected UTF-8 text.") from None
    _check_text(text)
    return text


def _check_id(prompt_id: str) -> None:
    if type(prompt_id) is not str or not re.fullmatch("[0-9a-f]{32}", prompt_id):
        raise PromptError("Invalid prompt identifier.")


def _check_version(version: int) -> None:
    if type(version) is not int or not 1 <= version < 2**53:
        raise PromptError("Invalid prompt version.")


@dataclass(frozen=True)
class PromptRef:
    prompt_id: str
    version: int
    name: str

    def __post_init__(self) -> None:
        _check_id(self.prompt_id)
        _check_version(self.version)
        if (
            type(self.name) is not str
            or len(self.name) > NAME_LIMIT
            or not self.name.strip()
            or not self.name.isprintable()
        ):
            raise PromptError("Expected a single-line name of up to 120 characters.")


@dataclass(frozen=True)
class Prompt(PromptRef):
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        _check_text(self.text)


def free_name(name: str, others) -> str:
    """The name, or with the first free number: no two rows of one list read the same."""
    taken = {other.strip() for (other,) in others}
    if name.strip() not in taken:
        return name
    base = re.sub(r" \(\d{1,3}\)$", "", name.strip())
    ends = (f" ({n})" for n in count(2))
    numbered = (base[: NAME_LIMIT - len(end)].rstrip() + end for end in ends)
    return next(free for free in numbered if free not in taken)


def _append(db: sqlite3.Connection, prompt: Prompt) -> None:
    db.execute(
        "INSERT INTO revisions(prompt_id, version, name, text) VALUES (?,?,?,?)",
        (prompt.prompt_id, prompt.version, prompt.name, prompt.text),
    )


class PromptLibrary:
    """Bind a dedicated, pre-existing, private local directory chosen by the host."""

    def __init__(self, directory: Path):
        if not directory.is_absolute() or directory.drive.startswith("\\") or not directory.name:
            raise PromptUnavailable("A local private directory is required.")
        self._path = directory / "prompts.db"
        with self._connect(create=True) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS prompts (
                       prompt_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                       removed INTEGER NOT NULL DEFAULT 0)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS revisions (
                       prompt_id TEXT NOT NULL, version INTEGER NOT NULL,
                       name TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY(prompt_id, version))"""
            )

    @contextmanager
    def _connect(self, *, create: bool = False):
        try:
            direct(self._path.parent)
            for folder in self._path.parents:
                if (folder / LIFE_FILE).exists() or (folder / "life.db").exists():
                    raise PromptUnavailable("Prompts need private storage outside all runs.")
            for suffix in ("", "-journal", "-wal", "-shm"):
                path = self._path.with_name(self._path.name + suffix)
                if direct(path, optional=True) and not path.is_file():
                    raise PromptUnavailable("Unexpected prompt storage entry.")
            uri = self._path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
            with closing(sqlite3.connect(uri, uri=True)) as db, db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * TEXT_BYTES)
                yield db
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            raise PromptUnavailable("Prompt storage is unavailable.") from None

    def list_prompts(
        self, *, before: str | None = None, limit: int = PAGE_LIMIT
    ) -> list[PromptRef]:
        """Newest created first. Continue with the last ID, even after its removal."""
        if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
            raise PromptError("Invalid prompt page size.")
        query = "SELECT p.prompt_id, p.version, r.name " + _CURRENT
        args = []
        if before is not None:
            _check_id(before)
            query += " AND p.rowid < (SELECT rowid FROM prompts WHERE prompt_id=?)"
            args.append(before)
        with self._connect() as db:
            rows = db.execute(query + " ORDER BY p.rowid DESC LIMIT ?", (*args, limit))
            return [PromptRef(*row) for row in rows]

    def get(self, prompt_id: str) -> Prompt | None:
        """Read the current editable version, excluding removed items."""
        _check_id(prompt_id)
        with self._connect() as db:
            row = db.execute(
                "SELECT r.prompt_id,r.version,r.name,r.text " + _CURRENT + " AND p.prompt_id=?",
                (prompt_id,),
            ).fetchone()
            return Prompt(*row) if row else None

    def revision(self, prompt_id: str, version: int) -> Prompt | None:
        """Return only the exact saved version, including after removal."""
        _check_id(prompt_id)
        _check_version(version)
        with self._connect() as db:
            row = db.execute(
                "SELECT name,text FROM revisions WHERE prompt_id=? AND version=?",
                (prompt_id, version),
            ).fetchone()
            return Prompt(prompt_id, version, *row) if row else None

    def matching(self, raw: bytes, *, only: PromptRef | None = None) -> Prompt | None:
        """Match exact UTF-8 content in visible prompts, including earlier versions."""
        query = """SELECT r.prompt_id,r.version,r.name,r.text FROM revisions r
                   JOIN prompts p USING(prompt_id)
                   WHERE p.removed=0 AND r.version<=p.version AND r.text=? COLLATE BINARY"""
        args = [import_text(raw)]
        if only is not None:
            query += " AND r.prompt_id=? AND r.version=?"
            args.extend((only.prompt_id, only.version))
        with self._connect() as db:
            row = db.execute(query + " ORDER BY r.rowid DESC LIMIT 1", args).fetchone()
            return Prompt(*row) if row else None

    def create(self, name: str, text: str) -> Prompt:
        """A name that another visible prompt has gets a number."""
        prompt = Prompt(secrets.token_hex(16), 1, name, text)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prompt = replace(prompt, name=free_name(name, db.execute("SELECT r.name " + _CURRENT)))
            db.execute("INSERT INTO prompts(prompt_id,version) VALUES (?,1)", (prompt.prompt_id,))
            _append(db, prompt)
        return prompt

    def update(self, prompt_id: str, version: int, name: str, text: str) -> Prompt:
        _check_version(version)
        prompt = Prompt(prompt_id, version + 1, name, text)
        with self._connect() as db:
            changed = db.execute(
                "UPDATE prompts SET version=? WHERE prompt_id=? AND version=? AND removed=0",
                (prompt.version, prompt_id, version),
            )
            if not changed.rowcount:
                raise PromptConflict("The prompt changed or was removed.")
            before = "SELECT name FROM revisions WHERE prompt_id=? AND version=?"
            if db.execute(before, (prompt_id, version)).fetchone()[0] != name:
                others = "SELECT r.name " + _CURRENT + " AND p.prompt_id<>?"
                prompt = replace(prompt, name=free_name(name, db.execute(others, (prompt_id,))))
            _append(db, prompt)
        return prompt

    def remove(self, prompt_id: str, version: int) -> None:
        """Hide this item from the library. All revisions remain stored and readable."""
        _check_id(prompt_id)
        _check_version(version)
        with self._connect() as db:
            changed = db.execute(
                "UPDATE prompts SET removed=1 WHERE prompt_id=? AND version=? AND removed=0",
                (prompt_id, version),
            )
            if not changed.rowcount:
                raise PromptConflict("The prompt changed or was removed.")
