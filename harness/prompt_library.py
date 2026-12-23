"""Private opening text for future run setup. No template evaluation or file imports.

A prompt goes to the trash first and is deleted from there: after a week by itself (trash.py), or
at once. One that an older program hid is in the trash too, and stays until it is deleted by
hand, because that program said it would be kept. One prompt can be the default of new runs.
For a run, copy the chosen revision into its own locked configuration before first start: nothing
done here ever reaches a run.
"""

import re
import secrets
import sqlite3
import time
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from itertools import count
from pathlib import Path

from .fixture_targets import direct
from .life_folder import LIFE_FILE
from .run_library import check_store
from .trash import TRASH_SECONDS, overdue, stamped

TEXT_BYTES = 64 * 1024
NAME_LIMIT = 120
PAGE_LIMIT = 50
_CURRENT = """FROM prompts p JOIN revisions r
              ON r.prompt_id=p.prompt_id AND r.version=p.version WHERE p.removed=0"""


def name_ok(name) -> bool:
    """What a prompt or a run can be called: one line with something to see in it. Joined emoji and
    every other letter are fine; control characters and line breaks are not."""
    if type(name) is not str or len(name) > NAME_LIMIT:
        return False
    kinds = {unicodedata.category(c) for c in name}

    return not kinds & {"Cc", "Cs", "Zl", "Zp"} and bool(kinds - {"Zs", "Cf", "Mn", "Me"})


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
        if not name_ok(self.name):
            raise PromptError("Expected a single-line name of up to 120 characters.")


@dataclass(frozen=True)
class Trashed(PromptRef):
    since: float | None = None

    @property
    def until(self) -> float | None:
        return None if self.since is None else self.since + TRASH_SECONDS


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
            there = {row[1] for row in db.execute("PRAGMA table_info(prompts)")}
            for column in ("trashed_at", "found_due"):
                if column not in there:
                    db.execute(f"ALTER TABLE prompts ADD COLUMN {column} REAL")

            db.execute(
                """CREATE TABLE IF NOT EXISTS standard (
                       id INTEGER PRIMARY KEY CHECK(id=1), prompt_id TEXT)"""
            )

    @contextmanager
    def _connect(self, *, create: bool = False):
        try:
            direct(self._path.parent)
            for folder in self._path.parents:
                if (folder / LIFE_FILE).exists() or (folder / "life.db").exists():
                    raise PromptUnavailable("Prompts need private storage outside all runs.")
            check_store(self._path)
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
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._add(db, name, text)

    @staticmethod
    def _add(db: sqlite3.Connection, name: str, text: str) -> Prompt:
        prompt = Prompt(secrets.token_hex(16), 1, name, text)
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

    def seed(self, name: str, text: str) -> None:
        """The application's own opening, once for each library: an ordinary prompt from then on,
        and the default for as long as the owner leaves it so."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM standard").fetchone():
                return
            row = db.execute(
                "SELECT p.prompt_id " + _CURRENT + " AND r.text=? COLLATE BINARY", (text,)
            ).fetchone()
            key = row[0] if row else self._add(db, name, text).prompt_id
            db.execute("INSERT INTO standard VALUES (1, ?)", (key,))

    def default(self) -> Prompt | None:
        """What a new run gets when nobody chose. None: the owner has to choose."""
        with self._connect() as db:
            row = db.execute(
                "SELECT r.prompt_id,r.version,r.name,r.text "
                + _CURRENT
                + " AND p.prompt_id=(SELECT prompt_id FROM standard)"
            ).fetchone()
            return Prompt(*row) if row else None

    def make_default(self, prompt_id: str | None) -> None:
        if prompt_id is not None:
            _check_id(prompt_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                prompt_id is not None
                and not db.execute(
                    "SELECT 1 FROM prompts WHERE prompt_id=? AND removed=0", (prompt_id,)
                ).fetchone()
            ):
                raise PromptConflict("The prompt changed or was removed.")
            db.execute("INSERT OR REPLACE INTO standard VALUES (1, ?)", (prompt_id,))

    def trashed(self) -> list[Trashed]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT p.prompt_id, p.version, r.name, p.trashed_at FROM prompts p
                   JOIN revisions r ON r.prompt_id=p.prompt_id AND r.version=p.version
                   WHERE p.removed=1 ORDER BY p.trashed_at DESC, p.rowid DESC"""
            )
            return [Trashed(*row) for row in rows]

    def _switch(self, prompt_id: str, version: int, change: str, *args) -> None:
        _check_id(prompt_id)
        _check_version(version)
        with self._connect() as db:
            if not db.execute(
                f"{change} AND prompt_id=? AND version=?", (*args, prompt_id, version)
            ).rowcount:
                raise PromptConflict("The prompt changed or was removed.")

    def remove(self, prompt_id: str, version: int) -> None:
        """Into the trash."""
        with self._connect() as db:
            now = stamped(db, time.time())
        change = "UPDATE prompts SET removed=1, trashed_at=? WHERE removed=0"
        self._switch(prompt_id, version, change, now)

    def restore(self, prompt_id: str, version: int) -> None:
        """Out of the trash. The name may be another prompt's by now, then it gets a number."""
        change = "UPDATE prompts SET removed=0, trashed_at=NULL, found_due=NULL WHERE removed=1"
        self._switch(prompt_id, version, change)
        prompt = self.get(prompt_id)
        with self._connect() as db:
            others = "SELECT r.name " + _CURRENT + " AND p.prompt_id<>?"
            name = free_name(prompt.name, db.execute(others, (prompt_id,)))
            db.execute(
                "UPDATE revisions SET name=? WHERE prompt_id=? AND version=?",
                (name, prompt_id, version),
            )

    def delete(self, prompt_id: str, version: int) -> None:
        """For good, with every version of it."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _check_id(prompt_id)
            _check_version(version)
            if not db.execute(
                "DELETE FROM prompts WHERE prompt_id=? AND version=?", (prompt_id, version)
            ).rowcount:
                raise PromptConflict("The prompt changed or was removed.")
            db.execute("DELETE FROM revisions WHERE prompt_id=?", (prompt_id,))

    def tidy(self, now: float) -> None:
        """What has been in the trash long enough is deleted."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for key in overdue(db, "prompts", "prompt_id", now):
                db.execute("DELETE FROM prompts WHERE prompt_id=?", (key,))
            db.execute(
                "DELETE FROM revisions WHERE prompt_id NOT IN (SELECT prompt_id FROM prompts)"
            )
