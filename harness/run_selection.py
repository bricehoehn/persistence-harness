"""Durable host route selection. This service neither starts a run nor edits its files.

Only the host registers completed preparations and branches. The host must exclude
concurrent operations through authorization, commit and viewer rebinding. Restart
from current() on an uncertain outcome, resolving only the recorded identifiers.
"""

import hashlib
import re
import secrets
import sqlite3
import time
import tomllib
from collections.abc import Callable
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from . import backup_places, internet_switch, no_run, run_disks
from .config import OLD_DOOR_KEYS, Settings, door_of_old
from .fixture_targets import direct
from .life_folder import LIFE_FILE, OPENING_FILE, LifeError, _strata_digest
from .machine_profile import MachineProfile
from .model_choices import ModelChoiceError, ModelChoices
from .owner_checkpoints import _held, _storage
from .prompt_library import TEXT_BYTES, PromptLibrary
from .run_draft import (
    COMMUNICATION,
    PAGE_LIMIT,
    PAUSE_RANGE,
    DraftError,
    DraftStore,
    DraftValues,
    RunDraft,
    Two,
    _insert,
)
from .run_library import _identity, _route, check_store
from .run_machine import RunMachine
from .run_options import RunOptions
from .run_prepare import (
    _MODEL_MARK,
    _OPTIONS_MARK,
    _POLICY_MARK,
    RunPreparer,
    _layout,
    _model_template,
    _prepared_id,
    _prepared_ids,
    _settings_text,
)
from .tool_policy import ToolPolicy
from .trash import overdue, stamped
from .world.clean import defuse_special_tokens

_KEY = re.compile("[0-9a-f]{32}")
_OPTION_LINE = re.compile(b"^" + re.escape(_OPTIONS_MARK.encode()) + b"(.*)$", re.MULTILINE)
_PREFIX = {"prepared": "run-", "branch": "branch-"}
_SCHEMA = 2
OWN_DISK = object()
GOES_ON = object()
_RUN = """SELECT r.run_key, r.name, r.kind, c.version, c.checkpoint_id, r.description,
                 r.revision, r.trashed
          FROM runs r LEFT JOIN choices c ON c.version=(
              SELECT version FROM choices WHERE previous_id=r.run_key
              ORDER BY version DESC LIMIT 1)"""


class SelectionError(Exception):
    """Invalid registration or choice."""


class SelectionConflict(SelectionError):
    """The approved choice no longer matches the registered runs."""


class RunChanged(SelectionConflict):
    """A registered run is not the one that was registered any more."""


class SelectionUnavailable(SelectionError):
    """The host could not verify storage or a stopped run."""


class SelectionIncompatible(SelectionError):
    """The registered settings cannot be represented in a fresh draft."""


@dataclass(frozen=True)
class RegisteredRun:
    run_id: str
    name: str
    kind: str
    archived: bool = False
    checkpoint_id: str | None = None
    description: str = ""
    revision: int = 1
    trashed: bool = False


@dataclass(frozen=True)
class Listed:
    """A run for the owner's list: where it lies, and how it stands with the trash. `deleting`: it
    is being deleted for good, which goes on until all of it is gone. `problem`: what holds it up.
    `pair`: what it belongs to, if it is one of two."""

    run: RegisteredRun
    folder: Path
    trashed_at: float | None = None
    deleting: bool = False
    problem: str = ""
    pair: "Pair | None" = None


@dataclass(frozen=True)
class Pair:
    """Two runs that were made together and are one thing for the owner: one name, one row, one way
    into the trash and out of it. `first_name`, `second_name`: what he calls the two, or nothing.
    Only his page says any of this. No file, message or tool of a run does. `together`: both answer
    at the same time, else in turns."""

    pair_id: str
    name: str
    first: str
    second: str
    first_name: str = ""
    second_name: str = ""
    together: bool = True
    revision: int = 1

    @property
    def runs(self) -> tuple[str, str]:
        return self.first, self.second

    def other(self, run_id: str) -> str:
        return self.second if run_id == self.first else self.first

    def told(self) -> dict:
        """For the owner's page. One without a name is shown by its place there."""
        names = zip(self.runs, (self.first_name, self.second_name), strict=True)
        return {
            "id": self.pair_id,
            "name": self.name,
            "revision": self.revision,
            "together": self.together,
            "members": [
                {"run": run, "name": name, "place": place}
                for place, (run, name) in enumerate(names, 1)
            ],
        }


@dataclass(frozen=True)
class DiscardTo:
    """Explicit confirmation to move the current managed run to Trash on switch."""

    target_id: str
    source_revision: int
    target_revision: int


@dataclass(frozen=True)
class Selection:
    run_id: str
    version: int
    previous_id: str | None
    checkpoint_id: str | None


def _key(value: str) -> str:
    if type(value) is not str or not _KEY.fullmatch(value):
        raise SelectionError("Invalid selection identifier.")
    return value


def _label(name: str, description: str = "") -> None:
    try:
        DraftValues(name, description)
    except DraftError:
        raise SelectionError("Invalid run name or description.") from None


def _upgrade(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    columns = tuple(row[1] for row in db.execute("PRAGMA table_info(runs)"))
    legacy = ("run_id", "name", "kind", "signature", "archive")
    labeled = (*legacy, "description", "revision")
    if version == _SCHEMA and columns == ("run_key", *labeled[1:], "trashed"):
        return
    if version == 0 and columns == legacy:
        db.execute("ALTER TABLE runs ADD COLUMN description TEXT NOT NULL DEFAULT ''")
        db.execute("ALTER TABLE runs ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    elif version != 1 or columns != labeled:
        raise SelectionUnavailable("Unsupported run selection storage.")

    db.execute("ALTER TABLE runs RENAME COLUMN run_id TO run_key")
    db.execute(
        "ALTER TABLE runs ADD COLUMN trashed INTEGER NOT NULL DEFAULT 0 CHECK(trashed IN (0,1))"
    )
    db.execute(f"PRAGMA user_version={_SCHEMA}")


def _digest(value) -> str:
    return hashlib.sha256(repr(value).encode()).hexdigest()


def _with_settings(folder: Path, raw: bytes) -> str:
    """This run with these settings, whatever file holds them."""
    run, _settings, data, _archive = _route(folder)
    return _digest((folder, run, data, _identity(folder / "world", directory=True), raw))


def _only_resized(text: bytes | None, raw: bytes, profile: dict) -> bool:
    """Whether these are the settings `text`, or what the program writes of them when only the
    machine's processors and memory are chosen anew (machine_settings)."""
    from .machine_settings import _rewrite

    size = MachineProfile.from_table(profile["machine_profile"])
    return text is not None and raw == _rewrite(text, size)


def _opening(folder, profile):
    path = folder / OPENING_FILE
    if _identity(path, optional=True) is None and "opening_sha256" not in profile:
        return None
    with path.open("rb") as stream:
        raw = stream.read(TEXT_BYTES + 1)
    if len(raw) > TEXT_BYTES or hashlib.sha256(raw).hexdigest() != profile.get("opening_sha256"):
        raise SelectionUnavailable("The selected opening cannot be verified.")
    return raw


@dataclass(frozen=True)
class _Registration:
    """Only registration can admit a new profile. Its signature then covers all raw bytes.
    `approved_first`: the sha256 of the settings that the application's setup prepares for the
    first run. Where setup says it, no other settings can become the initial run; and without it,
    none that name a model of the list."""

    models: ModelChoices | None = None
    approved_draft: RunDraft | None = None
    approved_opening_sha256: str | None = None
    approved_preparer: RunPreparer | None = None
    approved_first: str | None = None

    def verify(self, raw, opening, binding):
        draft = self.approved_draft
        if draft is None:
            vouched = binding[0] is not None or self.approved_first is not None
            if vouched and hashlib.sha256(raw).hexdigest() != self.approved_first:
                raise SelectionConflict("The model selection was not approved.")
            return
        digest = hashlib.sha256(opening).hexdigest() if opening is not None else None
        if draft.has_opening != (opening is not None) or digest != self.approved_opening_sha256:
            raise SelectionConflict("The prepared opening has changed.")
        if draft.model_id is not None and not draft.values.machine:
            expected = _settings_text(
                _model_template(self.models, draft), draft, opening, template_door=False
            )
        elif self.approved_preparer is not None:
            expected = self.approved_preparer._approved_text(
                draft,
                opening,
                model_id=draft.model_id,
                model_revision=draft.model_revision,
                options=draft.options,
            )
        else:
            raise SelectionConflict("The approved default template is unavailable.")
        if raw != expected:
            raise SelectionConflict("The prepared settings have changed.")


def _binding(raw: bytes):
    first = raw.partition(b"\n")[0]
    marker = _MODEL_MARK.encode()
    match = re.fullmatch(marker + rb"([0-9a-f]{32}) ([0-9a-f]{64})", first)
    if match:
        return match[1].decode(), match[2].decode()
    if marker in raw:
        raise SelectionIncompatible("The model selection is invalid.")
    return None, None


def model_of(folder: Path) -> str | None:
    """The model of the list that this run was made with, if it was."""
    try:
        return _binding((folder / LIFE_FILE).read_bytes())[0]
    except (OSError, SelectionIncompatible):
        return None


def _options(raw: bytes, profile: dict) -> RunOptions:
    """Only marked fields are editable overrides. Other profile values remain host defaults."""
    lines = _OPTION_LINE.findall(raw)
    if not lines:
        return RunOptions()
    try:
        (line,) = lines
        names = line.decode().split(" ")
        options = RunOptions.from_dict({key: profile[key] for key in names})
        if names == list(options.as_dict()):
            return options
    except (KeyError, ValueError):
        pass
    raise SelectionIncompatible("The selected model options are invalid.")


def _policy(raw, profile):
    try:
        policy = ToolPolicy.from_table(profile.get("tool_policy", {}))
    except ValueError:
        raise SelectionIncompatible("Invalid tool restrictions.") from None

    if bool(policy.rules) != (_POLICY_MARK.encode() in raw):
        raise SelectionIncompatible("The tool restrictions cannot be copied safely.")
    return policy


def _world_allowed(profile, machine, registration) -> bool:
    """A run with a machine belongs only to the application, which gives its `machine`. Which
    machine it names is compared when it is registered. From then on its signature covers it."""
    named = any(key.startswith("vm_") for key in profile)
    if profile.get("world", "none") == "none":
        return not named
    return (
        profile["world"] == "vm"
        and machine is not None
        and (registration is None or machine.of(profile).named_by(profile))
    )


def _inspect(folder: Path, *, stopped: bool, registration=None, machine=None):
    """Use file identity only. Confirm a clean layout before allowing no backup."""
    *route, archive = _route(folder)
    world = _identity(folder / "world", directory=True)
    raw = (folder / LIFE_FILE).read_bytes()
    profile = tomllib.loads(raw.decode("utf-8"))
    binding = _binding(raw)
    if (
        not _world_allowed(profile, machine, registration)
        or profile.get("lock_settings") is not True
        or (binding[0] is None and profile.get("inference", "managed") != "managed")
        or (binding[0] is None and {"strata_config", "strata_sha256"} & profile.keys())
        or any(arg.split("=", 1)[0] == "--queue" for arg in profile.get("server_args", ()))
        or direct(folder / "standin", optional=True)
    ):
        raise SelectionUnavailable("This run does not have a portable locked profile.")
    opening = _opening(folder, profile)
    if registration is not None:
        registration.verify(raw, opening, binding)
    if stopped:
        locks = ("harness.lock", "control/supervising.lock", "control/window.lock")
        if any(_held(folder / "data" / lock) for lock in locks):
            raise SelectionConflict("A selected run is active.")



        kept = profile.get("world") == "vm" or no_run.is_it(folder)
        if archive is None and (registration is not None or not kept):
            _layout(folder, opening)
    signature = _digest((folder, route, world, raw))
    if binding[0] is not None:

        signature = "model-v1:" + signature
    if _OPTION_LINE.search(raw):
        signature = "options-v1:" + signature
    if _POLICY_MARK.encode() in raw:
        signature = "policy-v1:" + signature
    return signature, _digest(archive) if archive else None, profile, opening, binding, raw


def _works(folder: Path) -> bool:
    """Its harness has it. One that is only on its way there, or to its end, is neither at work
    nor stopped."""
    return _held(folder / "data" / "harness.lock")


def _size(profile: dict) -> MachineProfile | None:
    table = profile.get("machine_profile")
    return None if table is None else MachineProfile.from_table(table)


def _communication(profile: dict) -> str:
    """Project only the supported door from the exact, verified portable profile."""
    if any(type(profile[key]) is not bool for key in OLD_DOOR_KEYS if key in profile):
        raise SelectionIncompatible("Invalid legacy communication settings.")
    try:
        door = door_of_old(profile).get("door", Settings.door)
    except ValueError:
        raise SelectionIncompatible("Conflicting communication settings.") from None
    after = COMMUNICATION["first_message"]
    if profile.get("world") == "vm" and all(profile.get(key) == after[key] for key in after):
        return "first_message"
    if (
        door not in ("", "mailbox", "none")
        or profile.get("post_setup", Settings.post_setup) != "start"
    ):
        raise SelectionIncompatible("This communication mode is unavailable in portable drafts.")
    return "none" if door == "none" else "start"


def _marks(folder: Path) -> tuple:
    """Catch state changes during the host decision without reading archive contents."""
    marks = []
    for name in (
        "life.db",
        "life.db-wal",
        "life.db-journal",
        "mailbox/in",
        "mailbox/out",
        "control/stop-generation",
        "control/stop",
        "control/emergency",
        "control/stop-pending",
    ):
        path = folder / "data" / name
        identity = _identity(
            path,
            directory=name in ("mailbox/in", "mailbox/out", "control/stop-pending"),
            optional=True,
        )
        if identity:
            info = path.stat()
            marks.append((name, identity, info.st_size, info.st_mtime_ns))
    return tuple(marks)


def _current(db) -> Selection:
    row = db.execute(
        "SELECT run_id, version, previous_id, checkpoint_id "
        "FROM choices ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise SelectionUnavailable("The current selection is missing.")
    return Selection(*row)


def _registered(row, current):
    key, name, kind, version, checkpoint, description, revision, trashed = row
    _label(name, description)
    if type(revision) is not int or not 1 <= revision < 2**53:
        raise SelectionUnavailable("Invalid run revision.")
    return RegisteredRun(
        key,
        name,
        kind,
        version is not None and key != current,
        checkpoint,
        description,
        revision,
        bool(trashed),
    )


def _metadata(db, run_id):
    row = db.execute(_RUN + " WHERE r.run_key=?", (run_id,)).fetchone()
    if row is None:
        raise SelectionConflict("Unknown registered run.")
    return _registered(row, _current(db).run_id)


def _check_choice(db, current_id, version, target_id):
    if type(version) is not int or not 1 <= version < 2**53:
        raise SelectionError("Invalid run selection.")
    current = _current(db)
    if (
        _key(current_id) == _key(target_id)
        or current.run_id != current_id
        or current.version != version
    ):
        raise SelectionConflict("The current run selection has changed.")


def _managed(db, key, revision, *, trashed=False, first=False):
    """`first`: also the first run, which only the application made itself and may take away."""
    if type(revision) is not int or not 1 <= revision < 2**53:
        raise SelectionError("Invalid run revision.")
    row = _metadata(db, key)
    movable = row.kind in _PREFIX or first
    if row.revision != revision or row.trashed != trashed or not movable:
        raise SelectionConflict("This run cannot be moved.")
    return row


def _move(db, row):
    if not db.execute(
        "UPDATE runs SET trashed=?, revision=revision+1 WHERE run_key=? AND revision=?",
        (not row.trashed, row.run_id, row.revision),
    ).rowcount:
        raise SelectionConflict("The run has changed.")
    if row.trashed:
        db.execute("DELETE FROM trash WHERE run_key=?", (row.run_id,))
    else:
        db.execute(
            "INSERT OR REPLACE INTO trash VALUES (?,?,0,'',NULL)",
            (row.run_id, stamped(db, time.time())),
        )
    return _metadata(db, row.run_id)


def _not_deleting(db, key) -> None:
    if db.execute("SELECT 1 FROM trash WHERE run_key=? AND deleting=1", (key,)).fetchone():
        raise SelectionConflict("This run is being deleted.")


def _pairs(db, where="1", *values) -> list[Pair]:
    rows = db.execute(f"SELECT * FROM pairs WHERE {where}", values).fetchall()
    return [Pair(*row[:6], bool(row[6]), row[7]) for row in rows]


def _pair_of(db, key) -> Pair | None:
    return next(iter(_pairs(db, "? IN (first, second)", key)), None)


def _alone(db, *keys) -> None:
    """What belongs to a pair is renamed, moved and deleted with the other one or not at all."""
    if any(_pair_of(db, key) for key in keys):
        raise SelectionConflict("This run is one of two and is changed only together with the other.")


def _known_pair(db, pair_id, revision) -> Pair:
    if type(revision) is not int or not 1 <= revision < 2**53:
        raise SelectionError("Invalid pair revision.")
    found = _pairs(db, "pair_id=? AND revision=?", _key(pair_id), revision)
    if not found:
        raise SelectionConflict("The two have changed or are missing.")
    return found[0]


def _put_pair(db, name, runs, names, together) -> Pair:
    """Of two registered runs that belong to no other pair and are not in the trash."""
    _names(names)
    if len(runs) != 2 or _key(runs[0]) == _key(runs[1]) or type(together) is not bool:
        raise SelectionError("A pair is made of two runs.")
    _alone(db, *runs)
    if any(_metadata(db, key).trashed or key == no_run.KEY for key in runs):
        raise SelectionConflict("One of the two cannot be used.")
    pair = Pair(secrets.token_hex(16), name, *runs, *names, together)
    db.execute(
        "INSERT INTO pairs VALUES (?,?,?,?,?,?,?,?)",
        (pair.pair_id, name, *runs, *names, together, pair.revision),
    )
    db.execute("UPDATE runs SET name=? WHERE run_key IN (?,?)", (name, *runs))
    return pair


def _names(names) -> None:
    if len(names) != 2:
        raise SelectionError("A pair has two names.")
    for name in names:
        if name != "":
            _label(name)


def _discard_source(db, current_id, discard):
    _alone(db, current_id, discard.target_id)
    source = _managed(db, current_id, discard.source_revision)
    target = _managed(db, discard.target_id, discard.target_revision)
    if target.kind != "prepared" or target.archived:
        raise SelectionConflict("Discard requires a fresh prepared target.")
    return source


def _place_for_copies(folder: Path, name: str) -> None:
    """Every new run keeps its copies where the owner chose. Where that cannot be written down it
    keeps them in its own folder, and the page says so: a run is never refused for it."""
    with suppress(OSError, ValueError):
        backup_places.give(folder, name)


class RunSelection:
    """Supply initialize_as only when naming the initial run at first provisioning."""

    _application = False
    _look_at_chosen = True
    _machine: RunMachine | None = None
    _approved_first: str | None = None
    _registered_text: Callable | None = None

    @classmethod
    def of_application(
        cls,
        machine: RunMachine | None,
        directory: Path,
        *,
        approved_first=None,
        registered_text=None,
        look_at_chosen=True,
        **runs,
    ):
        """For the installed application, whose runs may have its machine. `approved_first`: as in
        _Registration. `registered_text`(kind, run_id, raw): the settings that this run was
        registered with, made again from the choices kept for it, or None (_mend). `look_at_chosen`
        False: also when the chosen run cannot be opened, to choose another one (choose_beside)."""
        service = cls.__new__(cls)
        service._application = True
        service._machine, service._approved_first = machine, approved_first
        service._registered_text = registered_text
        service._look_at_chosen = look_at_chosen
        service.__init__(directory, **runs)
        return service

    def __init__(
        self,
        directory: Path,
        *,
        initial: Path,
        prepared: Path,
        branches: Path | None = None,
        initialize_as: str | None = None,
    ):
        if initialize_as is not None:
            _label(initialize_as)
        self._path = directory / "run-selection.db"
        self._initial = initial
        self._parents = {"prepared": prepared, "branch": branches}
        self._roots = tuple(p for p in (directory, prepared, branches) if p is not None)
        self._store_id = None
        with self._connect(create=initialize_as is not None) as db:
            if initialize_as is not None:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    raise SelectionConflict("Run selection was already initialized.")
                signature, archive, *_ = _inspect(
                    initial,
                    stopped=False,
                    registration=_Registration(approved_first=self._approved_first),
                    machine=self._machine,
                )
                db.execute("""CREATE TABLE runs (
                    run_id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                    signature TEXT NOT NULL UNIQUE, archive TEXT)""")
                db.execute("""CREATE TABLE choices (
                    version INTEGER PRIMARY KEY, run_id TEXT NOT NULL, previous_id TEXT,
                    checkpoint_id TEXT)""")
                db.execute("CREATE INDEX previous ON choices(previous_id)")
                key = secrets.token_hex(16)
                db.execute(
                    "INSERT INTO runs VALUES (?, ?, 'initial', ?, ?)",
                    (key, initialize_as, signature, archive),
                )
                db.execute("INSERT INTO choices VALUES (1, ?, NULL, NULL)", (key,))
                db.execute("CREATE TABLE binding (roots TEXT NOT NULL)")
                db.execute("INSERT INTO binding VALUES (?)", (self._binding,))
            if db.execute("SELECT roots FROM binding").fetchone() != (self._binding,):
                raise SelectionConflict("The registered storage roots have changed.")
            _upgrade(db)

            db.execute(
                "CREATE TABLE IF NOT EXISTS settings_saves "
                "(run_key TEXT PRIMARY KEY, contents TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS trash (run_key TEXT PRIMARY KEY, trashed_at REAL, "
                "deleting INTEGER NOT NULL, problem TEXT NOT NULL, found_due REAL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS pairs (pair_id TEXT PRIMARY KEY, name TEXT NOT NULL, "
                "first TEXT NOT NULL UNIQUE, second TEXT NOT NULL UNIQUE, "
                "first_name TEXT NOT NULL, second_name TEXT NOT NULL, "
                "together INTEGER NOT NULL CHECK(together IN (0,1)), revision INTEGER NOT NULL)"
            )
            if initialize_as is None and self._registered_text is not None:
                self._mend(db)
            (initial_id,) = db.execute("SELECT run_id FROM choices WHERE version=1").fetchone()
            selected = _current(db).run_id
            if selected == no_run.KEY:
                self._put_no_run(db)


            if not self._application:
                self._resolve(db, initial_id, selected, stopped=False)
            if self._look_at_chosen and (self._application or selected != initial_id):
                self._resolve(db, selected, selected, stopped=False)
        if initialize_as is not None:
            _place_for_copies(initial, initialize_as)

    def _put_no_run(self, db) -> None:
        folder = self._folder(no_run.KEY, "prepared")
        no_run.make(folder)
        signature, *_ = _inspect(folder, stopped=False)
        db.execute(
            "INSERT INTO runs (run_key,name,kind,signature) VALUES (?,?,'prepared',?) "
            "ON CONFLICT(run_key) DO UPDATE SET signature=excluded.signature",
            (no_run.KEY, no_run.NAME, signature),
        )

    def no_run(self) -> str:
        """The id of the place that stands for no run, which is there from now on. To be chosen
        like any other (ui/run_host.py). No list of the runs names it."""
        with self._connect() as db:
            self._put_no_run(db)
        return no_run.KEY

    def _place_of(self, key: str, kind: str) -> Path:
        return self._initial if kind == "initial" else self._folder(key, kind)

    def _mend(self, db) -> None:
        """Version 1.0.0 as first published wrote a machine's size without renewing the signature
        of the run. Renewed here only if the run has its disk and nothing but that size differs
        from what was registered. Every other changed run is refused as ever (_resolve)."""
        rows = db.execute("SELECT run_key, kind, signature FROM runs WHERE kind!='branch'")
        for key, kind, registered in rows.fetchall():
            with suppress(Exception):
                folder = self._place_of(key, kind)
                now, _, profile, *_, raw = _inspect(folder, stopped=False, machine=self._machine)
                if now == registered or now.rpartition(":")[0] != registered.rpartition(":")[0]:
                    continue
                run_disks.disk_of(self._machine.of(profile).root, folder)
                if _only_resized(self._registered_text(kind, key, raw), raw, profile):
                    db.execute("UPDATE runs SET signature=? WHERE run_key=?", (now, key))

    @contextmanager
    def saving_settings(self, folder: Path, raw: bytes):
        """Host only, around the replacement of a run's settings file by `raw`. First it is written
        down that these very settings may follow for this run. Broken off anywhere after that, the
        run is known by the settings it had, or by these."""
        with self._connect() as db:
            rows = db.execute("SELECT run_key, kind FROM runs").fetchall()
            (key,) = (k for k, kind in rows if self._place_of(k, kind) == folder)
            current = _current(db).run_id
            self._resolve(db, key, current, stopped=False)
            db.execute(
                "INSERT INTO settings_saves VALUES (?,?)", (key, _with_settings(folder, raw))
            )
        with self._connect() as db:
            yield
            self._resolve(db, key, current, stopped=False)

    def _root_signature(self):
        paths = (*self._roots, self._initial)
        for i, path in enumerate(paths):
            if (
                not path.is_absolute()
                or not path.name
                or path.drive.startswith("\\")
                or any(path.is_relative_to(p) or p.is_relative_to(path) for p in paths[:i])
            ):
                raise SelectionUnavailable("Separate local run storage is required.")
        return _digest([(p, _storage(p)) for p in self._roots])

    @contextmanager
    def _connect(self, *, create=False, read=False, before_commit=None):
        try:
            binding = self._root_signature()
            if self._store_id is None:
                self._binding = binding
            if self._binding != binding:
                raise SelectionConflict("The registered storage roots have changed.")
            check_store(self._path)
            mode = "rwc" if create else "rw"
            with closing(sqlite3.connect(f"{self._path.as_uri()}?mode={mode}", uri=True)) as db, db:
                if self._store_id is None:
                    self._store_id = _identity(self._path)
                if _identity(self._path) != self._store_id:
                    raise SelectionConflict("The selection store changed.")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
                yield db
                if self._root_signature() != binding or _identity(self._path) != self._store_id:
                    raise SelectionConflict("The selection store changed.")
                if before_commit is not None and before_commit() is not True:
                    raise SelectionConflict("The host canceled the selection change.")
        except SelectionError:
            raise
        except Exception:
            raise SelectionUnavailable("The run selection could not be verified.") from None

    def _folder(self, key: str, kind: str) -> Path:
        parent = self._parents.get(kind) if type(kind) is str else None
        if parent is None:
            raise SelectionError("Unsupported run registration.")
        return parent / (_PREFIX[kind] + _key(key))

    def register(
        self,
        run_id: str,
        name: str,
        *,
        kind: str,
        description: str = "",
        **approval,
    ) -> RegisteredRun:
        """Host only, immediately after a successful preparation or branch operation."""
        _label(name, description)
        draft = approval.get("approved_draft")
        if draft is not None and (
            kind != "prepared" or draft.values.two or run_id != _prepared_id(draft)
        ):
            raise SelectionConflict("The prepared draft has changed.")
        with self._connect() as db:
            folder = self._register(db, run_id, name, kind, description, approval)
        _place_for_copies(folder, name)
        return RegisteredRun(run_id, name, kind, description=description)

    def _register(self, db, run_id, name, kind, description, approval) -> Path:
        folder, registration = self._folder(run_id, kind), _Registration(**approval)
        signature, archive, *_, raw = _inspect(
            folder, stopped=True, registration=registration, machine=self._machine
        )
        approved = registration.approved_draft is not None
        if not approved and kind == "prepared" and _POLICY_MARK.encode() in raw:
            raise SelectionConflict("The tool restrictions were not approved.")
        if (archive is not None) != (kind == "branch"):
            raise SelectionUnavailable("The run does not match the registration.")
        if not db.execute(
            "INSERT OR IGNORE INTO runs (run_key,name,kind,signature,archive,description) "
            "VALUES (?,?,?,?,?,?)",
            (run_id, name, kind, signature, archive, description),
        ).rowcount:
            raise SelectionConflict("This run is already registered.")
        return folder

    def register_two(self, parent: Path, name: str, draft: RunDraft, approvals) -> Pair:
        """Both runs that were prepared of this draft and the record of the two, or nothing.
        `approvals`: for each, what `register` is given with it, but for the draft."""
        description, two, keys = draft.values.description, draft.values.two, _prepared_ids(draft)
        _label(name, description)
        if not two or not self.matches_parent(parent, kind="prepared"):
            raise SelectionConflict("The publication folder does not match.")
        with self._connect() as db:
            folders = [
                self._register(
                    db, key, name, "prepared", description, {**approval, "approved_draft": draft}
                )
                for key, approval in zip(keys, approvals, strict=True)
            ]
            pair = _put_pair(db, name, keys, two.names, two.together)
        for folder in folders:
            _place_for_copies(folder, name)
        return pair

    def current(self) -> Selection:
        with self._connect(read=True) as db:
            return _current(db)

    def current_run(self, folder: Path) -> tuple[Selection, str]:
        """Read the current label and version only for the matching viewer."""
        with self._connect(read=True) as db:
            choice = _current(db)
            key = choice.run_id
            if self._resolve(db, key, key, stopped=False, pin=False)[0] != folder:
                raise SelectionConflict("The active viewer changed.")
            (name,) = db.execute("SELECT name FROM runs WHERE run_key=?", (key,)).fetchone()
            _label(name)
            return choice, name

    def matches_parent(self, parent: Path, *, kind: str) -> bool:
        """Check the host's publication destination before creating a copy."""
        return parent is not None and self._parents.get(kind) == parent

    def register_published(
        self,
        parent: Path,
        run_id: str,
        name: str,
        *,
        kind: str,
        description: str = "",
        **approval,
    ) -> RegisteredRun:
        """Refuse a publication made in a different service's parent directory."""
        if not self.matches_parent(parent, kind=kind):
            raise SelectionConflict("The publication folder does not match.")
        return self.register(
            run_id,
            name,
            kind=kind,
            description=description,
            **approval,
        )

    def metadata(self, run_id: str) -> RegisteredRun:
        with self._connect(read=True) as db:
            return _metadata(db, _key(run_id))

    def edit(self, run_id: str, revision: int, name: str, description: str) -> RegisteredRun:
        """Change only the private label. Selection and locked settings are independent."""
        _label(name, description)
        if type(revision) is not int or not 1 <= revision < 2**53:
            raise SelectionError("Invalid run revision.")
        with self._connect() as db:
            _alone(db, _key(run_id))
            if not db.execute(
                "UPDATE runs SET name=?, description=?, revision=revision+1 "
                "WHERE run_key=? AND revision=? AND trashed=0",
                (name, description, _key(run_id), revision),
            ).rowcount:
                raise SelectionConflict("The run has changed or is missing.")
            return _metadata(db, run_id)

    def make_pair(
        self, name: str, first: str, second: str, *, names=("", ""), together: bool = True
    ) -> Pair:
        """Host only, and only for two runs that were just made for this."""
        _label(name)
        with self._connect() as db:
            return _put_pair(db, name, (first, second), names, together)

    def pair_of(self, run_id: str) -> Pair | None:
        """The pair that this run is one of, if it is."""
        with self._connect(read=True) as db:
            return _pair_of(db, _key(run_id))

    def pairs(self) -> list[Pair]:
        with self._connect(read=True) as db:
            return _pairs(db)

    def edit_pair(
        self,
        pair_id: str,
        revision: int,
        *,
        name: str | None = None,
        description: str | None = None,
        names: tuple[str, str] | None = None,
        together: bool | None = None,
    ) -> Pair:
        """What is given is changed, the rest stays. Both runs carry the name and the note."""
        with self._connect() as db:
            pair = _known_pair(db, pair_id, revision)
            runs = [_metadata(db, key) for key in pair.runs]
            if any(run.trashed for run in runs):
                raise SelectionConflict("The two are in the trash.")
            name = pair.name if name is None else name
            description = runs[0].description if description is None else description
            names = (pair.first_name, pair.second_name) if names is None else tuple(names)
            together = pair.together if together is None else together
            _label(name, description)
            _names(names)
            if type(together) is not bool:
                raise SelectionError("Invalid choice.")
            db.execute(
                "UPDATE pairs SET name=?, first_name=?, second_name=?, together=?, "
                "revision=revision+1 WHERE pair_id=?",
                (name, *names, together, pair_id),
            )
            db.execute(
                "UPDATE runs SET name=?, description=?, revision=revision+1 WHERE run_key IN (?,?)",
                (name, description, *pair.runs),
            )
            return _pair_of(db, pair.first)

    def move_pair(self, pair_id: str, revision: int, trashed: bool, *, authorize) -> None:
        """Both into the trash or out of it, as `move` does it with one run."""
        with self._connect() as db:
            for row in self._both(db, pair_id, revision, authorize, trashed=not trashed):
                _move(db, row)

    def begin_pair_deletion(self, pair_id: str, revision: int, *, authorize) -> None:
        """From here on both are deleted for good, as `begin_deletion` says it of one run."""
        with self._connect() as db:
            for row in self._both(db, pair_id, revision, authorize):
                self._to_delete(db, row)

    def _both(self, db, pair_id, revision, authorize, *, trashed=None) -> list[RegisteredRun]:
        """The two, if they may be moved now. Both are looked at before anything is written."""
        pair = _known_pair(db, pair_id, revision)
        if _current(db).run_id in pair.runs:
            raise SelectionConflict("The open run cannot be moved to the trash.")
        rows = [_metadata(db, key) for key in pair.runs]
        for row in rows:
            stands = row.trashed if trashed is None else trashed
            _managed(db, row.run_id, row.revision, trashed=stands)
            _not_deleting(db, row.run_id)
        if authorize() is not True:
            raise SelectionConflict("The run or authorization has changed.")
        db.execute("UPDATE pairs SET revision=revision+1 WHERE pair_id=?", (pair_id,))
        return rows

    def list_runs(
        self, *, before: str | None = None, limit: int = 25, trashed: bool = False
    ) -> list[RegisteredRun]:
        if type(trashed) is not bool or type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
            raise SelectionError("Invalid selection page size.")
        with self._connect(read=True) as db:
            start = "" if before is None else _key(before)
            query = (
                _RUN
                + """ WHERE r.trashed=? AND r.run_key!=?
                       AND (?='' OR r.rowid<(SELECT rowid FROM runs WHERE run_key=?))
                       ORDER BY r.rowid DESC LIMIT ?"""
            )
            current = _current(db).run_id
            rows = db.execute(query, (trashed, no_run.KEY, start, start, limit))
            return [_registered(row, current) for row in rows]

    def _resolve(self, db, key, current, *, stopped, pin=True):
        row = db.execute(
            "SELECT kind, signature, archive FROM runs WHERE run_key=? AND trashed=0", (_key(key),)
        ).fetchone()
        if row is None:
            raise SelectionConflict("Unknown registered run.")
        kind, expected, pinned = row
        folder = self._place_of(key, kind)
        signature, archive, profile, *details = _inspect(
            folder, stopped=stopped, machine=self._machine
        )
        if signature != expected:
            saved = db.execute("SELECT contents FROM settings_saves WHERE run_key=?", (key,))
            if saved.fetchone() != (_with_settings(folder, details[-1]),):
                raise RunChanged("A registered run has changed.")
        if pin:
            db.execute("UPDATE runs SET signature=? WHERE run_key=?", (signature, key))
            db.execute("DELETE FROM settings_saves WHERE run_key=?", (key,))
        if "strata_config" in profile:
            _strata_digest(Path(profile["strata_config"]), profile["strata_sha256"])
        begins = pinned is None and archive is not None
        if begins and (key == current or _pair_of(db, key)):  # (one of two begins without a look)
            if pin:
                db.execute("UPDATE runs SET archive=? WHERE run_key=?", (archive, key))
        elif archive != pinned:
            raise SelectionConflict("A registered archive has changed.")
        return folder, archive, profile, *details

    def listed(self) -> list[Listed]:
        """Every registered run, the newest first, also in the trash. No folder is looked at."""
        with self._connect(read=True) as db:
            current = _current(db).run_id
            query = _RUN + " WHERE r.run_key!=? ORDER BY r.rowid DESC"
            rows = db.execute(query, (no_run.KEY,)).fetchall()
            left = {key: rest for key, *rest in db.execute("SELECT * FROM trash")}
            pairs = {key: pair for pair in _pairs(db) for key in pair.runs}
        found = []
        for row in rows:
            run = _registered(row, current)
            since, deleting, problem, _ = left.get(run.run_id, (None, 0, "", None))
            folder = self._place_of(run.run_id, run.kind)
            pair = pairs.get(run.run_id)
            found.append(Listed(run, folder, since, bool(deleting), problem, pair))
        return found

    def changed(self, run_id: str) -> str:
        """Why this run cannot be shown or started as it lies there, or nothing."""
        try:
            with self._connect(read=True) as db:
                self._resolve(db, run_id, _current(db).run_id, stopped=False, pin=False)
        except RunChanged:
            return "Its settings were changed outside this program."
        except SelectionError:
            return "Its folder is missing, or its files are not as they were."
        except LifeError as error:
            return str(error)
        return ""

    def move(self, run_id: str, revision: int, trashed: bool, *, authorize) -> None:
        """Into the trash or out of it, also a run that is not as it was registered: no file of it
        is looked at or changed. Never the run that is open."""
        with self._connect() as db:
            if _current(db).run_id == _key(run_id):
                raise SelectionConflict("The open run cannot be moved to the trash.")
            _alone(db, run_id)
            row = _managed(db, run_id, revision, trashed=not trashed, first=self._application)
            _not_deleting(db, run_id)
            if authorize() is not True:
                raise SelectionConflict("The run or authorization has changed.")
            _move(db, row)

    def overdue(self, now: float) -> set[str]:
        """One look at the trash (trash.py): the runs that are to be deleted now. Of two that
        belong together both or none."""
        with self._connect() as db:
            due = set(overdue(db, "trash", "run_key", now))
            return due - {key for p in _pairs(db) if not due.issuperset(p.runs) for key in p.runs}

    def begin_deletion(self, run_id: str, revision: int, *, authorize) -> None:
        """From here on it is deleted for good (run_removal). Never the run that is open."""
        with self._connect() as db:
            if _current(db).run_id == _key(run_id):
                raise SelectionConflict("The open run cannot be deleted.")
            _alone(db, run_id)
            row = _metadata(db, run_id)
            _managed(db, run_id, revision, trashed=row.trashed, first=self._application)
            _not_deleting(db, run_id)
            if authorize() is not True:
                raise SelectionConflict("The run or authorization has changed.")
            self._to_delete(db, row)

    @staticmethod
    def _to_delete(db, row) -> None:
        if not row.trashed:
            _move(db, row)
        db.execute(
            "INSERT INTO trash VALUES (?,NULL,1,'',NULL) "
            "ON CONFLICT(run_key) DO UPDATE SET deleting=1, problem=''",
            (row.run_id,),
        )

    def deletion_problem(self, run_id: str, words: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE trash SET problem=? WHERE run_key=? AND deleting=1", (words, _key(run_id))
            )

    def forget(self, run_id: str) -> None:
        """The last step of a deletion: nothing of the run is left. The other one of a pair is being
        deleted as well, and goes on by itself."""
        with self._connect() as db:
            _key(run_id)
            if not db.execute(
                "SELECT 1 FROM trash WHERE run_key=? AND deleting=1", (run_id,)
            ).fetchone():
                raise SelectionConflict("This run is not being deleted.")
            for table in ("trash", "settings_saves", "runs"):
                db.execute(f"DELETE FROM {table} WHERE run_key=?", (run_id,))
            db.execute("DELETE FROM pairs WHERE ? IN (first, second)", (run_id,))

    def folders(self) -> dict[str, tuple[str, Path]]:
        """Every registered run by its ID, also one in Trash: its name, and where it lies. Host
        only, and only for looking what is at work: no folder is checked here."""
        with self._connect(read=True) as db:
            query = "SELECT run_key, name, kind FROM runs WHERE run_key!=?"
            rows = db.execute(query, (no_run.KEY,)).fetchall()
        return {key: (name, self._place_of(key, kind)) for key, name, kind in rows}

    def resolve(self, run_id: str) -> Path:
        """Return a verified folder to the host. Never expose this path to the client."""
        with self._connect() as db:
            return self._resolve(db, run_id, _current(db).run_id, stopped=False)[0]

    def described(self, run_id: str):
        """A verified run as the draft it could have been made of, also when its model is not in
        the list any more: (values, opening's bytes or None, model's id and revision, options,
        tool policy)."""
        with self._connect(read=True) as db:
            revision = _metadata(db, _key(run_id)).revision
        return self._copy_source(run_id, revision, any_model=True)

    def _copy_source(
        self,
        run_id,
        revision,
        *,
        models: ModelChoices | None = None,
        preparer: RunPreparer | None = None,
        copied: RunDraft | None = None,
        any_model: bool = False,
    ):
        with self._connect(read=True) as db:
            row = _metadata(db, _key(run_id))
            if type(revision) is not int or not 1 <= revision < 2**53:
                raise SelectionError("Invalid run revision.")
            if revision != row.revision:
                raise SelectionConflict("The run label has changed.")
            folder, _, profile, raw, binding, original = self._resolve(
                db, run_id, _current(db).run_id, stopped=False, pin=False
            )
            if binding[0] is not None and not any_model:
                if models is None:
                    raise SelectionIncompatible("The selected model catalog is unavailable.")
                try:
                    models.resolve(*binding)
                except ModelChoiceError:
                    raise SelectionIncompatible(
                        "The selected model profile is unavailable."
                    ) from None
            pair = _pair_of(db, run_id)
            if pair and not any_model:  # (a draft of the old editor is for one)
                raise SelectionIncompatible("Copy this run in Run Management.")
            pause = profile.get("max_sleep_seconds", Settings.max_sleep_seconds)
            options = _options(original, profile)
            policy = _policy(original, profile)
            if copied is not None and (options != RunOptions() or policy.rules):
                approval = _Registration(models, copied, profile.get("opening_sha256"), preparer)
                approval.verify(original, raw, binding)
            try:
                return (
                    DraftValues(
                        row.name,
                        row.description,
                        pause,
                        _communication(profile),
                        machine=profile.get("world") == "vm",
                        size=_size(profile),
                        context_hidden=profile.get("context_size_hidden", False),
                        end_early=profile.get("voluntary_handover", False),
                        internet=profile.get("world") != "vm" or internet_switch.stands(folder),
                        two=pair and Two(pair.first_name, pair.second_name, pair.together),
                    ),
                    raw,
                    binding,
                    options,
                    policy,
                )
            except DraftError:
                raise SelectionIncompatible(PAUSE_RANGE) from None

    def copy_settings(
        self,
        run_id: str,
        revision: int,
        *,
        drafts: DraftStore,
        library: PromptLibrary,
        authorize,
        **catalog,
    ) -> RunDraft:
        """Copy a verified profile into a fresh editable draft without reading the archive."""
        source = self._copy_source(run_id, revision, **catalog)
        values, raw, binding, options, policy = source
        try:
            opening = library.matching(raw) if raw is not None else None
            if raw is not None and (
                opening is None
                or opening.text.encode() != raw
                or defuse_special_tokens(opening.text)[1]
            ):
                raise SelectionIncompatible(
                    "No matching usable opening is available in the prompt library."
                )
            with drafts._connect() as db:
                draft = _insert(
                    db,
                    values,
                    opening,
                    model_id=binding[0],
                    model_revision=binding[1],
                    options=options,
                    tool_policy=policy,
                )
                if (
                    authorize() is not True
                    or opening is not None
                    and library.matching(raw, only=opening) != opening
                    or self._copy_source(run_id, revision, copied=draft, **catalog) != source
                ):
                    raise SelectionConflict("The run or approved opening has changed.")
                return draft
        except SelectionError:
            raise
        except Exception:
            raise SelectionUnavailable("The settings could not be copied.") from None

    def trash(self, run_id, revision, *, current_id, version, authorize) -> RegisteredRun:
        """Hide an inactive managed run without moving or deleting any files."""
        return self._change_trash(run_id, revision, (current_id, version), authorize, True)

    def restore(self, run_id, revision, *, current_id, version, authorize) -> RegisteredRun:
        """Return a run to the library without switching or restoring a checkpoint."""
        return self._change_trash(run_id, revision, (current_id, version), authorize, False)

    def _change_trash(self, key, revision, current, authorize, trashed):
        with self._connect() as db:
            current_id, version = current
            _check_choice(db, current_id, version, key)
            _alone(db, key)
            row = _managed(db, key, revision, trashed=not trashed, first=self._application)
            _not_deleting(db, key)

            if not trashed:
                row = _move(db, row)
            source = self._resolve(db, key, current_id, stopped=True)
            marks = _marks(source[0])
            if (
                authorize() is not True
                or source != self._resolve(db, key, current_id, stopped=True)
                or marks != _marks(source[0])
            ):
                raise SelectionConflict("The run or authorization has changed.")
            return _move(db, row) if trashed else row

    def choose_beside(self, target_id: str, *, authorize) -> None:
        """Another run instead of the chosen one, only when that one cannot be opened, so that one
        damaged run does not lock the others out. It stays in the list as it is, and nothing of it
        is saved. `authorize`: the host attests that nothing of it works."""
        with self._connect() as db:
            chosen = _current(db)
            _check_choice(db, chosen.run_id, chosen.version, target_id)
            try:
                self._resolve(db, chosen.run_id, chosen.run_id, stopped=False, pin=False)
            except (SelectionError, LifeError, OSError, ValueError, RuntimeError):
                pass
            else:
                raise SelectionConflict("The chosen run can be opened. Change over from there.")
            self._resolve(db, target_id, chosen.run_id, stopped=True)
            if authorize() is not True:
                raise SelectionConflict("The run or authorization has changed.")
            db.execute(
                "INSERT INTO choices VALUES (?,?,?,NULL)",
                (chosen.version + 1, target_id, chosen.run_id),
            )

    def archive_and_select(
        self,
        current_id: str,
        version: int,
        target_id: str | DiscardTo,
        *,
        authorize,
        before_commit=None,
    ) -> Selection:
        """Host authorization attests the exact source recovery checkpoint of a stopped run. One
        that works is only not shown any more, or shown from now on: GOES_ON for the source.

        Return the verified checkpoint ID, or True only for a clean unstarted source. A run with a
        machine keeps its own disk (run_disks): the stopped run is its own saved state, OWN_DISK.
        The host retains its operation guard until the new viewer is bound.
        Only an explicit DiscardTo moves the old run to Trash in this transaction.
        """
        discard = target_id if type(target_id) is DiscardTo else None
        if discard:
            target_id = discard.target_id
        with self._connect(before_commit=before_commit) as db:
            _check_choice(db, current_id, version, target_id)
            dropping = _discard_source(db, current_id, discard) if discard else None

            def look(key):
                found = self._resolve(db, key, current_id, stopped=False)
                works = not dropping and _works(found[0])
                if not works:
                    found = self._resolve(db, key, current_id, stopped=True)
                return found, works, None if works else _marks(found[0])

            seen = look(current_id), look(target_id)
            (source, works, _), (target, _, _) = seen
            proof = authorize(source[0], target[0])
            if works:
                if proof is not GOES_ON:
                    raise SelectionConflict("A selected run is active.")
                proof = None
            elif (source[1] is None and proof is True) or (
                source[2].get("world") == "vm" and proof is OWN_DISK
            ):
                proof = None
            elif source[1] is None or type(proof) is not str or not _KEY.fullmatch(proof):
                raise SelectionUnavailable("Stopped runs and a verified recovery are required.")
            if seen != (look(current_id), look(target_id)):
                raise SelectionConflict("A selected archive has changed.")
            db.execute(
                "INSERT INTO choices VALUES (?,?,?,?)", (version + 1, target_id, current_id, proof)
            )
            if dropping:
                _move(db, dropping)
            return Selection(target_id, version + 1, current_id, proof)
