"""Owner-only plans: runs that were never started, the templates, and the settings chosen anew for a
prepared run before its first start (`stands_for`). A draft never identifies a life or a machine.

For the owner a draft is a run that was not started. What was prepared from it (run_prepare) is
that run from then on, and the draft is only what it was made of."""

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path

from .approval_session import NO_ASK
from .config import Settings
from .fixture_targets import direct
from .life_folder import LIFE_FILE
from .machine_profile import MachineProfile
from .model_choices import _MAX_PROFILES, ModelChoiceError, ModelChoices
from .prompt_library import NAME_LIMIT, Prompt, free_name, name_ok
from .run_library import check_store
from .run_options import OptionError, RunOptions
from .tool_policy import ToolPolicy
from .trash import overdue, stamped

DESCRIPTION_LIMIT = 4096
PAGE_LIMIT = 50
MINUTE = 60


MAX_PAUSE = 87_599 * 60 * MINUTE
PAUSE_RANGE = "The longest pause is from 00:01:00 to 87599:00:00."
RUN, TEMPLATE = "run", "template"


COMMUNICATION = {
    "first_message": {
        "door": "app",
        "post_setup": "first_message",
        "post_notice": True,
        "post_first_message_help": True,
        "post_arrival_once": True,
    },

    "start": {"door": "mailbox", "mail_delivery": "shown"},
    "none": {"door": "none"},
}

CONTEXTS_UNSAID = "contexts_unsaid"
PORTABLE_COMMUNICATION = tuple(COMMUNICATION)
_SCHEMA = 6
_DEFAULTS = RunOptions()
_NO_POLICY = ToolPolicy()
_OPTIONS_LIMIT = 512
_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
_SELECT = """SELECT draft_id, draft_version, name, description, pause_seconds, communication,
                    opening_sha256 IS NOT NULL OR
                    EXISTS(SELECT 1 FROM draft_openings WHERE draft_id=drafts.draft_id),
                    model_id, model_revision, model_options, tool_policy, machine,
                    machine_cpus, machine_memory_mb, context_hidden, internet,
                    role, stands_for, trashed_at, end_early,
                    together, first_name, second_name
             FROM drafts"""



_LATER_COLUMNS = {
    "machine": "INTEGER NOT NULL DEFAULT 0",
    "machine_cpus": "INTEGER",
    "machine_memory_mb": "INTEGER",
    "context_hidden": "INTEGER NOT NULL DEFAULT 0",
    "end_early": "INTEGER NOT NULL DEFAULT 0",
    "internet": "INTEGER NOT NULL DEFAULT 1",
    "role": "TEXT NOT NULL DEFAULT 'run'",
    "stands_for": "TEXT",
    "trashed_at": "REAL",
    "found_due": "REAL",
    "together": "INTEGER",
    "first_name": "TEXT NOT NULL DEFAULT ''",
    "second_name": "TEXT NOT NULL DEFAULT ''",
}


class DraftError(Exception):
    """A draft was invalid or its storage was unavailable."""


class DraftConflict(DraftError):
    """The saved version no longer matches the editor's copy."""


class DraftUnavailable(DraftError):
    """The configured owner store cannot safely serve this request."""


@dataclass(frozen=True)
class Two:
    """The choice of two models: two runs are made of the one draft (run_selection.Pair). The names
    are the owner's alone and go into no file of a run. `together`: both answer at the same time."""

    first_name: str = ""
    second_name: str = ""
    together: bool = True

    def __post_init__(self) -> None:
        if any(name != "" and not name_ok(name) for name in (self.first_name, self.second_name)):
            raise DraftError(f"A name is one line of up to {NAME_LIMIT} characters, or empty.")
        if type(self.together) is not bool:
            raise DraftError("The two answer at the same time or take turns.")

    @property
    def names(self) -> tuple[str, str]:
        return self.first_name, self.second_name


@dataclass(frozen=True)
class DraftValues:
    """A complete edit. Only the settings projection belongs in a fresh run."""

    name: str
    description: str = ""
    max_sleep_seconds: int = Settings.max_sleep_seconds
    communication: str = "start"
    machine: bool = False
    size: MachineProfile | None = None
    context_hidden: bool = False
    internet: bool = True
    end_early: bool = False
    two: Two | None = None

    def __post_init__(self) -> None:
        if self.two is not None and type(self.two) is not Two:
            raise DraftError("A run has one model or two.")
        if not name_ok(self.name):
            raise DraftError(
                f"A name is one line of up to {NAME_LIMIT} characters, not only blanks."
            )
        if (
            type(self.description) is not str
            or len(self.description) > DESCRIPTION_LIMIT
            or _BAD_TEXT.search(self.description)
        ):
            raise DraftError(f"A description can contain up to {DESCRIPTION_LIMIT} characters.")
        seconds = self.max_sleep_seconds
        if type(seconds) is not int or not MINUTE <= seconds <= MAX_PAUSE:
            raise DraftError(PAUSE_RANGE)
        if type(self.communication) is not str or self.communication not in PORTABLE_COMMUNICATION:
            raise DraftError("This run cannot have that kind of communication.")
        if type(self.machine) is not bool:
            raise DraftError("Invalid choice of a machine.")
        if self.size is not None and (type(self.size) is not MachineProfile or not self.machine):
            raise DraftError("Processors and memory belong to a run with its own machine.")
        if type(self.context_hidden) is not bool:
            raise DraftError("Invalid choice whether the context size is hidden.")
        if type(self.end_early) is not bool:
            raise DraftError("Invalid choice whether a context can be ended early.")
        if type(self.internet) is not bool:
            raise DraftError("The internet is on or off.")
        if self.communication == "first_message" and not self.machine:
            raise DraftError(
                'Communication "After the first message" needs a run with its own machine. '
                'Choose "From the start" for a run without one.'
            )

    def settings_overrides(self) -> dict[str, int | bool | str]:
        """Only these typed choices go to the first-start settings loader."""
        return {
            "lock_settings": True,
            "max_sleep_seconds": self.max_sleep_seconds,
            **COMMUNICATION[self.communication],
            CONTEXTS_UNSAID: True,
            **({"context_size_hidden": True} if self.context_hidden else {}),
            **({"voluntary_handover": True} if self.end_early else {}),
            **({"together": self.two.together} if self.two else {}),
        }


def usual_communication(machine: bool) -> str:
    """What a new run gets when nobody chose."""
    return "first_message" if machine else "start"


def _check_id(draft_id: str) -> None:
    if type(draft_id) is not str or not re.fullmatch("[0-9a-f]{32}", draft_id):
        raise DraftError("Invalid draft identifier.")


def _check_version(version: int) -> None:
    if type(version) is not int or not 1 <= version < 2**53:
        raise DraftError("Invalid draft version.")


def _check_revision(draft_id: str, version: int) -> None:
    _check_id(draft_id)
    _check_version(version)


def _check_model(model_id: str | None, model_revision: str | None) -> None:
    if model_id is None and model_revision is None:
        return
    if (
        type(model_id) is not str
        or not re.fullmatch("[0-9a-f]{32}", model_id)
        or type(model_revision) is not str
        or not re.fullmatch("[0-9a-f]{64}", model_revision)
    ):
        raise DraftError("Invalid model selection.")


@dataclass(frozen=True)
class ModelPreferences:
    """The owner's editor choices. Visibility never revokes a saved model selection."""

    version: int
    model_id: str | None
    model_revision: str | None
    hidden: tuple[str, ...]

    def stale(self, catalog: ModelChoices | None, *, check_hidden: bool = True) -> bool:
        hidden = self.hidden if check_hidden else ()
        if catalog is None:
            return self.model_id is not None or bool(hidden)
        if self.model_id is not None:
            try:
                catalog.resolve(self.model_id, self.model_revision)
            except ModelChoiceError:
                return True
        return bool(hidden) and not set(hidden).issubset(item["id"] for item in catalog.choices())


def _preferences(db) -> ModelPreferences:
    row = db.execute(
        "SELECT version, model_id, model_revision, hidden FROM preferences WHERE id=1"
    ).fetchone()
    if row:
        try:
            return _checked_preferences(*row[:3], json.loads(row[3]))
        except (DraftError, TypeError, ValueError, RecursionError):
            pass
    raise DraftUnavailable("Model preferences are unavailable.")


def _checked_preferences(version, model_id, model_revision, hidden):
    _check_version(version)
    _check_model(model_id, model_revision)
    if (
        type(hidden) is not list
        or len(hidden) > _MAX_PROFILES
        or any(type(key) is not str or not re.fullmatch("[0-9a-f]{32}", key) for key in hidden)
        or len(set(hidden)) != len(hidden)
        or model_id in hidden
    ):
        raise DraftError("Invalid hidden models or hidden default.")
    return ModelPreferences(version, model_id, model_revision, tuple(hidden))


def _verify_preferences(models, prefs, *, check_hidden=False):
    if prefs.model_id is None and not (check_hidden and prefs.hidden):
        return
    catalog = models() if models else None
    if prefs.stale(catalog, check_hidden=check_hidden):
        raise DraftConflict("A preferred model is missing or has changed.")


def _portable_tools(communication, delivery="notice"):
    """Canonical direct memory tools. Machine tools and fixed controls are never editable."""
    names = ("search", "read", "notes_add", "notes_replace")
    if communication == "start":
        names += ("read_mail", "send_mail") if delivery == "notice" else ("send_mail",)
    return names


@dataclass(frozen=True)
class RunDraft:
    draft_id: str
    version: int
    values: DraftValues
    has_opening: bool = False
    model_id: str | None = None
    model_revision: str | None = None
    options: RunOptions = _DEFAULTS
    tool_policy: ToolPolicy = _NO_POLICY

    def __post_init__(self) -> None:
        _check_revision(self.draft_id, self.version)
        _check_model(self.model_id, self.model_revision)
        if (
            type(self.values) is not DraftValues
            or type(self.has_opening) is not bool
            or type(self.options) is not RunOptions
            or type(self.tool_policy) is not ToolPolicy
        ):
            raise DraftError("Invalid draft contents.")
        if dict(self.tool_policy.rules).keys() - _portable_tools(self.values.communication):
            raise DraftConflict("The saved tool restrictions conflict with the draft.")
        if self.values.machine and any(mode == "ask" for _, mode in self.tool_policy.rules):
            raise DraftConflict(NO_ASK)


@dataclass(frozen=True)
class Kept:
    """A draft as the owner's list needs it. `stands_for`: the prepared, never started run that is
    to have these settings. The draft is made into a run in its place when that is started."""

    draft: RunDraft
    role: str = RUN
    stands_for: str | None = None
    trashed_at: float | None = None


def _encode(options: RunOptions | ToolPolicy) -> str:
    values = dict(options.rules) if type(options) is ToolPolicy else options.as_dict()
    return json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _decode(raw: str, parse=RunOptions.from_dict):

    if type(raw) is str and len(raw) <= _OPTIONS_LIMIT:
        try:
            options = parse(json.loads(raw))
            if _encode(options) == raw:
                return options
        except (TypeError, ValueError, OverflowError):
            pass
    raise DraftUnavailable("Invalid saved draft settings.")


def _flag(value) -> bool:
    if value not in (0, 1):
        raise DraftUnavailable("Invalid saved draft settings.")
    return bool(value)


def _size(cpus, memory_mb) -> MachineProfile | None:
    if cpus is None and memory_mb is None:
        return None
    try:
        return MachineProfile(cpus, memory_mb)
    except ValueError:
        raise DraftUnavailable("Invalid saved draft settings.") from None


def _two(together, *names) -> Two | None:
    return None if together is None else Two(*names, _flag(together))


def _two_columns(two: Two | None) -> tuple:
    return (None, "", "") if two is None else (two.together, *two.names)


def _read(row: tuple) -> RunDraft:
    return RunDraft(
        row[0],
        row[1],
        DraftValues(*row[2:6], _flag(row[11]), _size(*row[12:14]), _flag(row[14]), _flag(row[15]),
                    _flag(row[19]), _two(*row[20:23])),
        bool(row[6]),
        row[7],
        row[8],
        _decode(row[9]),
        _decode(row[10], ToolPolicy.from_table),
    )


def _current(db: sqlite3.Connection, draft_id: str, version: int | None = None) -> RunDraft:
    row = db.execute(_SELECT + " WHERE draft_id=?", (draft_id,)).fetchone()
    if row is None or version is not None and row[1] != version:
        raise DraftConflict("The draft has changed or is missing.")
    return _read(row)


def _put_opening(db, draft_id: str, prompt: Prompt) -> None:
    db.execute(
        """INSERT OR REPLACE INTO draft_openings
           (draft_id, prompt_id, prompt_version, name, text)
           VALUES (?, ?, ?, ?, ?)""",
        (draft_id, prompt.prompt_id, prompt.version, prompt.name, prompt.text),
    )


def _columns(size: MachineProfile | None) -> tuple:
    return (None, None) if size is None else (size.cpus, size.memory_mb)


def _names(db, role: str, but: str = ""):
    return db.execute(
        "SELECT name FROM drafts WHERE role=? AND stands_for IS NULL AND draft_id<>?", (role, but)
    )


def _insert(
    db,
    values: DraftValues,
    opening: Prompt | None = None,
    *,
    options: RunOptions = _DEFAULTS,
    tool_policy: ToolPolicy = _NO_POLICY,
    role: str = RUN,
    stands_for: str | None = None,
    **model,
) -> RunDraft:
    """A name that another draft has gets a number."""
    if model.keys() - {"model_id", "model_revision"}:
        raise DraftError("Invalid model selection.")
    if stands_for is None:
        values = replace(values, name=free_name(values.name, _names(db, role)))
    draft = RunDraft(
        secrets.token_hex(16),
        1,
        values,
        opening is not None,
        options=options,
        tool_policy=tool_policy,
        **model,
    )
    digest = hashlib.sha256(opening.text.encode()).hexdigest() if opening is not None else None
    db.execute(
        """INSERT INTO drafts
           (draft_id, draft_version, name, description, pause_seconds, communication,
            opening_sha256, model_id, model_revision, model_options, tool_policy, machine,
            machine_cpus, machine_memory_mb, context_hidden, internet, role,
            stands_for, end_early, together, first_name, second_name)
           VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            draft.draft_id,
            values.name,
            values.description,
            values.max_sleep_seconds,
            values.communication,
            digest,
            draft.model_id,
            draft.model_revision,
            _encode(options),
            _encode(tool_policy),
            values.machine,
            *_columns(values.size),
            values.context_hidden,
            values.internet,
            role,
            stands_for,
            values.end_early,
            *_two_columns(values.two),
        ),
    )
    if opening is not None:
        _put_opening(db, draft.draft_id, opening)
    return draft


def _erase(db, draft_id: str) -> None:
    db.execute("DELETE FROM draft_openings WHERE draft_id=?", (draft_id,))
    db.execute("DELETE FROM drafts WHERE draft_id=?", (draft_id,))


def _add_columns(db) -> None:
    there = {row[1] for row in db.execute("PRAGMA table_info(drafts)")}
    for name in _LATER_COLUMNS.keys() - there:
        db.execute(f"ALTER TABLE drafts ADD COLUMN {name} {_LATER_COLUMNS[name]}")


def _replace(
    db,
    draft_id: str,
    version: int,
    values: DraftValues,
    opening: Prompt | None,
    *,
    options: RunOptions = _DEFAULTS,
    tool_policy: ToolPolicy = _NO_POLICY,
    model_id: str | None = None,
    model_revision: str | None = None,
) -> RunDraft:
    draft = RunDraft(
        draft_id,
        version + 1,
        values,
        opening is not None,
        model_id,
        model_revision,
        options,
        tool_policy,
    )
    digest = hashlib.sha256(opening.text.encode()).hexdigest() if opening is not None else None
    db.execute(
        """UPDATE drafts SET draft_version=?, name=?, description=?, pause_seconds=?,
                  communication=?, opening_sha256=?, model_id=?, model_revision=?,
                  model_options=?, tool_policy=?, machine=?, machine_cpus=?, machine_memory_mb=?,
                  context_hidden=?, internet=?, end_early=?, together=?, first_name=?,
                  second_name=?
           WHERE draft_id=?""",
        (
            draft.version,
            values.name,
            values.description,
            values.max_sleep_seconds,
            values.communication,
            digest,
            model_id,
            model_revision,
            _encode(options),
            _encode(tool_policy),
            values.machine,
            *_columns(values.size),
            values.context_hidden,
            values.internet,
            values.end_early,
            *_two_columns(values.two),
            draft_id,
        ),
    )
    db.execute("DELETE FROM draft_openings WHERE draft_id=?", (draft_id,))
    if opening is not None:
        _put_opening(db, draft_id, opening)
    return draft


class DraftStore:
    """Bind a trusted, dedicated owner directory, never a path from an editor."""

    def __init__(self, directory: Path):
        self._path = directory / "run-drafts.db"
        with self._connect(create=True) as db:
            schema = db.execute("PRAGMA user_version").fetchone()[0]
            if schema == _SCHEMA:
                _add_columns(db)
                return
            if schema not in (0, 1, 2, 3, 4, 5):
                raise DraftUnavailable("Unsupported draft storage version.")
            if schema == 0:
                db.execute(
                    """CREATE TABLE IF NOT EXISTS drafts (
                           draft_id TEXT PRIMARY KEY, version INTEGER NOT NULL, name TEXT NOT NULL,
                           description TEXT NOT NULL, max_sleep_seconds INTEGER NOT NULL
                       )"""
                )
                db.execute("ALTER TABLE drafts ADD COLUMN opening_sha256 TEXT")

                db.execute(
                    """CREATE TABLE draft_openings (
                           draft_id TEXT PRIMARY KEY, prompt_id TEXT NOT NULL,
                           prompt_version INTEGER NOT NULL, name TEXT NOT NULL,
                           text TEXT NOT NULL
                       )"""
                )
            if schema in (0, 1):
                old = "max_sleep_seconds" if schema == 0 else "pause_limit_seconds"
                db.execute(f"ALTER TABLE drafts RENAME COLUMN {old} TO pause_seconds")
                db.execute(
                    "ALTER TABLE drafts ADD COLUMN communication TEXT NOT NULL DEFAULT 'start'"
                )


            if schema in (0, 1, 2):
                db.execute("ALTER TABLE drafts RENAME COLUMN version TO draft_version")
                db.execute("ALTER TABLE drafts ADD COLUMN model_id TEXT")
                db.execute(
                    """ALTER TABLE drafts ADD COLUMN model_revision TEXT
                       CHECK ((model_id IS NULL) = (model_revision IS NULL))"""
                )
            if schema in (0, 1, 2, 3):
                db.execute("ALTER TABLE drafts ADD COLUMN model_options TEXT NOT NULL DEFAULT '{}'")
            if schema in (0, 1, 2, 3, 4):
                db.execute("""CREATE TABLE preferences (
                    id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL,
                    model_id TEXT, model_revision TEXT, hidden TEXT NOT NULL)""")
                db.execute("INSERT INTO preferences VALUES (1, 1, NULL, NULL, '[]')")
            db.execute("ALTER TABLE drafts ADD COLUMN tool_policy TEXT NOT NULL DEFAULT '{}'")
            _add_columns(db)
            db.execute(_SELECT + " LIMIT 0")
            db.execute(f"PRAGMA user_version={_SCHEMA}")

    @contextmanager
    def _connect(self, *, create: bool = False, read: bool = False):
        directory = self._path.parent
        try:
            direct(directory)
            if (
                (directory / LIFE_FILE).exists()
                or (directory.parent / LIFE_FILE).exists()
                or (directory / "life.db").exists()
            ):
                raise DraftUnavailable("Drafts need separate storage outside the run.")
            check_store(self._path)
            mode = "rwc" if create else "rw"
            with closing(sqlite3.connect(f"{self._path.as_uri()}?mode={mode}", uri=True)) as db, db:
                db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
                if not create and db.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA:
                    raise DraftUnavailable("Unsupported draft storage version.")
                yield db
        except (sqlite3.Error, OSError, ValueError, RuntimeError):
            raise DraftUnavailable("Draft storage is unavailable.") from None

    def list_drafts(self, *, before: str | None = None, limit: int = PAGE_LIMIT) -> list[RunDraft]:
        """Newest first, without the templates and what is in the trash. Continue with the last
        draft ID even if new drafts have arrived."""
        if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
            raise DraftError("Invalid draft page size.")
        query = _SELECT + " WHERE role='run' AND trashed_at IS NULL AND stands_for IS NULL"
        args = []
        if before is not None:
            _check_id(before)
            query += " AND rowid < (SELECT rowid FROM drafts WHERE draft_id = ?)"
            args.append(before)
        with self._connect(read=True) as db:
            rows = db.execute(query + " ORDER BY rowid DESC LIMIT ?", (*args, limit))
            return [_read(row) for row in rows]

    def kept(self, role: str = RUN) -> list[Kept]:
        """Every one of this kind, newest first, also in the trash. One that cannot be read is left
        out, and does not hide the others: `unread` counts them."""
        return self._kept(role)[0]

    def unread(self, role: str = RUN) -> int:
        return self._kept(role)[1]

    def unread_for(self) -> set[str]:
        """The prepared runs for which settings were chosen anew that cannot be read."""
        read = {one.draft.draft_id for one in self.kept()}
        with self._connect(read=True) as db:
            rows = db.execute("SELECT draft_id, stands_for FROM drafts WHERE stands_for NOT NULL")
            return {stands_for for draft_id, stands_for in rows if draft_id not in read}

    def _kept(self, role: str) -> tuple[list[Kept], int]:
        with self._connect(read=True) as db:
            rows = db.execute(_SELECT + " WHERE role=? ORDER BY rowid DESC", (role,)).fetchall()
        found = []
        for row in rows:
            with suppress(DraftError, OptionError, TypeError, ValueError):
                found.append(Kept(_read(row), *row[16:19]))
        return found, len(rows) - len(found)

    def put(
        self,
        values: DraftValues,
        opening: Prompt | None,
        *,
        draft_id: str | None = None,
        version: int | None = None,
        role: str = RUN,
        stands_for: str | None = None,
        check: Callable[[RunDraft], None] = lambda _draft: None,
        **choices,
    ) -> RunDraft:
        """A whole draft at once: a new one, or this version of one replaced. `choices`: as for
        _insert. `check`(draft) refuses the draft as it would be, and then nothing is written."""
        with self._connect() as db:
            if draft_id is None:
                draft = _insert(db, values, opening, role=role, stands_for=stands_for, **choices)
            else:
                _check_revision(draft_id, version)
                _current(db, draft_id, version)
                draft = _replace(db, draft_id, version, values, opening, **choices)
            check(draft)
            return draft

    def _mark(self, draft_id: str, version: int, change: str, *args) -> None:
        _check_revision(draft_id, version)
        with self._connect() as db:
            if not db.execute(
                f"UPDATE drafts SET {change} WHERE draft_id=? AND draft_version=?",
                (*args, draft_id, version),
            ).rowcount:
                raise DraftConflict("The draft has changed or is missing.")

    def trash(self, draft_id: str, version: int, when: float | None) -> None:
        """Into the trash at this time, or with None out of it."""
        if when is not None:
            with self._connect() as db:
                when = stamped(db, when)
        self._mark(draft_id, version, "trashed_at=?, found_due=NULL", when)

    def tidy(self, now: float) -> None:
        """What has been in the trash long enough is deleted. The look and the deletion are one
        step, so one that is taken out meanwhile stays."""
        with self._connect() as db:
            for key in overdue(db, "drafts", "draft_id", now):
                _erase(db, key)

    def rename(self, draft_id: str, version: int, name: str) -> RunDraft:
        """The name alone is no other version: what was prepared from this one stays its run."""
        DraftValues(name)
        self._mark(draft_id, version, "name=?", name)
        return self.get(draft_id)

    def remove(self, draft_id: str, version: int) -> None:
        """For good."""
        _check_revision(draft_id, version)
        with self._connect() as db:
            _current(db, draft_id, version)
            _erase(db, draft_id)

    def get(self, draft_id: str) -> RunDraft | None:
        _check_id(draft_id)
        with self._connect(read=True) as db:
            row = db.execute(_SELECT + " WHERE draft_id = ?", (draft_id,)).fetchone()
            return _read(row) if row else None

    @contextmanager
    def reserve(
        self,
        approved: RunDraft,
        *,
        model_id: str | None = None,
        model_revision: str | None = None,
        options: RunOptions = _DEFAULTS,
        tool_policy: ToolPolicy = _NO_POLICY,
    ):
        """Require the exact resolved model selection before publication."""
        _check_model(model_id, model_revision)
        if (approved.model_id, approved.model_revision) != (model_id, model_revision):
            raise DraftConflict("The model selection does not match the approved draft.")
        if type(options) is not RunOptions or approved.options != options:
            raise DraftConflict("The model options do not match the approved draft.")
        if type(tool_policy) is not ToolPolicy or approved.tool_policy != tool_policy:
            raise DraftConflict("The tool policy does not match the approved draft.")
        with self._connect() as db:
            if _current(db, approved.draft_id) != approved:
                raise DraftConflict("The draft has changed or is missing.")
            yield

    def preferences(self) -> ModelPreferences:
        with self._connect(read=True) as db:
            return _preferences(db)

    def set_preferences(
        self,
        version: int,
        *,
        model_id: str | None,
        model_revision: str | None,
        hidden: list[str],
        models: Callable[[], ModelChoices] | None = None,
    ) -> ModelPreferences:
        """Replace owner preferences. Clear both fields and the hidden list to reset."""
        prefs = _checked_preferences(version, model_id, model_revision, hidden)
        with self._connect() as db:
            _verify_preferences(models, prefs, check_hidden=True)
            if not db.execute(
                """UPDATE preferences SET version=version+1, model_id=?, model_revision=?, hidden=?
                   WHERE id=1 AND version=?""",
                (model_id, model_revision, json.dumps(prefs.hidden), version),
            ).rowcount:
                raise DraftConflict("Model preferences have changed.")
            return _preferences(db)

    def create(
        self,
        values: DraftValues,
        *,
        model_id: str | None = None,
        model_revision: str | None = None,
        options: RunOptions = _DEFAULTS,
        models: Callable[[], ModelChoices] | None = None,
    ) -> RunDraft:
        with self._connect() as db:

            if model_id is None and model_revision is None and options == _DEFAULTS:
                prefs = _preferences(db)
                _verify_preferences(models, prefs)
                model_id, model_revision = prefs.model_id, prefs.model_revision
            return _insert(
                db, values, model_id=model_id, model_revision=model_revision, options=options
            )

    def set_options(self, draft_id: str, version: int, options: RunOptions) -> RunDraft:
        """Replace the approved options. An empty RunOptions restores the model defaults."""
        _check_revision(draft_id, version)
        if type(options) is not RunOptions:
            raise DraftError("Invalid model options.")
        with self._connect() as db:
            _current(db, draft_id, version)
            db.execute(
                "UPDATE drafts SET model_options=?, draft_version=draft_version+1 WHERE draft_id=?",
                (_encode(options), draft_id),
            )
            return _current(db, draft_id, version + 1)

    def _set_policy(self, draft: RunDraft, policy: ToolPolicy, authorize) -> RunDraft:
        with self._connect() as db:
            if _current(db, draft.draft_id) != draft:
                raise DraftConflict("The draft has changed.")
            db.execute(
                "UPDATE drafts SET tool_policy=?, draft_version=draft_version+1 WHERE draft_id=?",
                (_encode(policy), draft.draft_id),
            )
            saved = _current(db, draft.draft_id, draft.version + 1)
            if authorize is not None and authorize() is not True:
                raise DraftConflict("The policy authorization has changed.")
            return saved

    def select_model(
        self, draft_id: str, version: int, model_id: str | None, model_revision: str | None
    ) -> RunDraft:
        """Store the host-approved pair, or explicitly clear it with two None values."""
        _check_revision(draft_id, version)
        _check_model(model_id, model_revision)
        with self._connect() as db:
            draft = _current(db, draft_id, version)
            previous = (draft.model_id, draft.model_revision)
            if draft.options != _DEFAULTS and previous != (model_id, model_revision):
                raise DraftConflict("Reset model options before changing the selected model.")
            db.execute(
                """UPDATE drafts SET model_id=?, model_revision=?, draft_version=draft_version+1
                   WHERE draft_id=?""",
                (model_id, model_revision, draft_id),
            )
            return _current(db, draft_id, version + 1)

    def update(self, draft_id: str, version: int, values: DraftValues) -> RunDraft:
        """Update draft values without changing the selected opening or model."""
        RunDraft(draft_id, version, values)
        with self._connect() as db:
            if _current(db, draft_id, version).values.name != values.name:
                others = _names(db, RUN, draft_id)
                values = replace(values, name=free_name(values.name, others))
            changed = db.execute(
                """UPDATE drafts SET name=?, description=?, pause_seconds=?, communication=?,
                          machine=?, machine_cpus=?, machine_memory_mb=?,
                          context_hidden=?, internet=?, end_early=?, together=?, first_name=?,
                          second_name=?, draft_version=draft_version+1
                   WHERE draft_id=? AND draft_version=?""",
                (
                    values.name,
                    values.description,
                    values.max_sleep_seconds,
                    values.communication,
                    values.machine,
                    *_columns(values.size),
                    values.context_hidden,
                    values.internet,
                    values.end_early,
                    *_two_columns(values.two),
                    draft_id,
                    version,
                ),
            )
            if not changed.rowcount:
                raise DraftConflict("The draft has changed or is missing.")
            return _current(db, draft_id)
