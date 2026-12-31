"""The runs of the installed application for its owner: one list, the settings of each with what can
be changed when, templates, the trash. Every answer about a run is made from what lies on the disk.

A run that was not started is a draft (harness/run_draft.py), or it is prepared in its folder
already, as the first run is after setup. The settings chosen anew for a prepared one are a draft
that stands for it: made into a run in its place when it is started (ui/run_start.py), so nothing
is ever half changed. After the first start a run's own settings file is the only place.

Nothing here starts, stops or shows a run, and nothing depends on which device asks."""

import hashlib
import json
import math
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import tomllib
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from harness import (
    backup,
    context_limits,
    context_resize,
    context_size,
    describe,
    health,
    internet_switch,
    model_inspection,
    model_swap,
    model_takeup,
    power,
    run_disks,
    startwindow,
)
from harness.config import Settings
from harness.context_size import SizeError
from harness.control import Control, held_retry
from harness.life_folder import LIFE_FILE, LifeError, end_mark, harness_running, life_settings
from harness.live import LIVE_FILE
from harness.machine_profile import MIN_CPUS, MIN_MEMORY_MB, MachineProfile
from harness.machine_settings import MachineSettingsError, change_all
from harness.model_choices import ModelChoiceError
from harness.pressure import DISK_PAUSE_BYTES
from harness.prompt_library import Prompt, PromptError, PromptLibrary, free_name
from harness.run_draft import (
    CONTEXTS_UNSAID,
    MAX_PAUSE,
    MINUTE,
    PORTABLE_COMMUNICATION,
    TEMPLATE,
    DraftConflict,
    DraftError,
    DraftStore,
    DraftValues,
    Kept,
    RunDraft,
    Two,
    _portable_tools,
    usual_communication,
)
from harness.run_machine import RunMachine
from harness.run_options import OptionError, RunOptions, option_schema
from harness.run_prepare import LimitsRefused, _prepared_id, untouched
from harness.run_removal import Removal, RemovalError
from harness.run_selection import (
    Listed,
    Pair,
    SelectionConflict,
    SelectionError,
    SelectionUnavailable,
    model_of,
)
from harness.tool_policy import ToolPolicy
from harness.trash import TRASH_SECONDS
from harness.world.clean import defuse_special_tokens

from . import run_drafts, together
from .db import connect_read_only
from .life import NONE_OPEN, WindowError

ROUTE = "/api/runs"
ONE, SIZE, START = ROUTE + "/one", ROUTE + "/size", ROUTE + "/start"
MODEL = ROUTE + "/model"
CONTEXT = ROUTE + "/context"
SAVE, TRASH, RESTORE = ROUTE + "/save", ROUTE + "/trash", ROUTE + "/restore"
PAIR, SECOND = "/api/pair/save", ROUTE + "/second"
DELETE = ROUTE + "/delete"
TEMPLATES = "/api/templates"
TEMPLATE_WRITES = tuple(f"{TEMPLATES}/{what}" for what in ("save", "rename", "delete"))
READS = (ROUTE, ONE, MODEL, CONTEXT, SIZE, START, SECOND, TEMPLATES)
WRITES = (SAVE, START, TRASH, RESTORE, DELETE, PAIR, SECOND, *TEMPLATE_WRITES)
BODY_LIMIT = 512 * 1024
TIDY_SECONDS = 3600.0
MOVE_SECONDS = 12.0

ALWAYS, STOPPED, BEFORE = "always", "stopped", "before start"
WHEN = {
    "name": ALWAYS,
    "note": ALWAYS,
    "longest_pause": ALWAYS,
    "internet": ALWAYS,
    "processors": STOPPED,
    "memory_mb": STOPPED,
    "context": STOPPED,
    "models": BEFORE,
    "prompt": BEFORE,
    "model": BEFORE,
    "own_computer": BEFORE,
    "communication": BEFORE,
    "context_hidden": BEFORE,
    "end_early": BEFORE,
    "options": BEFORE,
    "tools": BEFORE,
}
OF_TWO = {"first_name": ALWAYS, "second_name": ALWAYS, "together": STOPPED}
_SIZE = ("processors", "memory_mb")
_NAMES = ("first_name", "second_name")

CHANGED = "This run was changed meanwhile. Look at it again."
GONE = "This run is not in the list any more."
FIXED = "Fixed since the first start. Copy makes a new run with the same settings."
WHILE_STOPPED = "Only while this run and its computer are stopped."
NOT_SWITCHED = "The internet of this run could not be switched. Nothing was changed. Try again."
NO_COMPUTER = "Only a run with its own computer has these."
NEXT_CONTEXT = "Counts from the next context of this run on."
OPEN_RUN = "This is the open run. Move it to Trash first."
OPEN_ALREADY = "This run is open already."
WORKING = "This run is working. Stop it first."
WORKS_ALREADY = "This run is working already."
BUSY = "Another run is being started or moved. Try again when that is done."
STILL_GOING = "Something of this run is still being taken away. Try again in a moment."
IN_TRASH = "This run is in the trash. Take it out first."
DELETING = "This run is being deleted."
NO_MODEL = "No model is chosen. Choose one."
MODEL_GONE = "The model of this run is not in the list any more. Choose another one."
MODELS_UNREAD = "The list of models on this PC could not be read."
LIST_CHANGED = "The list of models was changed. Choose the model again."
ONE_BY_ONE = "Choose the model first, then the context size."
NO_PROMPT = "No prompt is chosen. Choose one."
FILE_GONE = "A file of the model or of its engine is missing on this PC."
FEW_CPUS = "The computer of this run asks for {:,} processors, and this PC has {:,}. Choose fewer."
LITTLE_MEMORY = (
    "The computer of this run asks for more memory ({:,} MB) than this PC has ({:,} MB). Choose less."
)
LITTLE_FOR_TWO = (
    "The computers of the two models ask for more memory together ({:,} MB) than this PC has "
    "({:,} MB). Choose less for each."
)
ONE_OR_TWO = "Choose 1 or 2 models."
ONE_ONLY = "Only a run with two models has these."
NOT_FOR_TWO = "The engine of this model works for one run only, so it cannot serve two."
FOR_TWO = (
    "The engine of this model works for one run only. Two are possible with "
    + ("" if sys.platform == "darwin" else "an engine program of your own, ")
    + "a server of your own that takes two requests, or a cloud model."
)
NO_SECOND = "The computer for the second model is not set up yet."
SIZE_LEAST = (
    f"Choose whole numbers, at least {MIN_CPUS} processor and {MIN_MEMORY_MB:,} MB of memory."
)
NO_ROOM = "There is not enough free space for the computer of another run."
NO_ROOM_FOR_TWO = "There is not enough free space for the computers of the two models."
MARKERS = "These words contain a control marker of a model. Take it out."
UNREAD = "The settings of this run could not be read."
UNREAD_CHOICES = (
    "What was chosen for this run last could not be read. Look at its settings and choose again "
    "what you had changed, then start it."
)
UNREAD_ROWS = (
    "At least one that is saved here could not be read, so it is not in this list. "
    "Nothing of it was changed."
)
STAY = "Its backups in the folder for backups on {drive} stay."
_NOTES = {
    "pc_in_use": "Thinking is stopped.",
    "model_down": "Waiting for the model.",
    "machine_down": "Waiting for its computer.",
    "unknown": "What it does is not confirmed.",
    "crashed": "Stopped without a proper end.",
    "emergency_stopped": "Stopped by Emergency stop.",
}
HALTED = "The program stopped this run itself. Alerts says why, and there it can be allowed again."
ENDED = "The model ended this run itself. It cannot be started again."
ELSEWHERE = "It works beside the open run."
_DOES = {
    "not started": "is not started yet",
    "stopped": "is stopped",
    "running": "works",
    "starting": "is starting",
    "stopping": "is stopping",
    "needs attention": "needs attention",
}

CALM = {OPEN_RUN, OPEN_ALREADY, WORKING, WORKS_ALREADY, BUSY, STILL_GOING, IN_TRASH, DELETING}


class Refused(Exception):
    """An answer that changes nothing: its status, the words for the owner, and what else the page
    can use of it. `calm`: nothing is wrong, so the page does not say it in red."""

    def __init__(self, status: int, words: str, *, calm: bool = False, **more):
        super().__init__(words)
        self.calm = calm or words in CALM
        self.status = status
        self.answer = {"error": words, **({"calm": True} if self.calm else {}), **more}


@dataclass(frozen=True)
class Plan:
    """All that a run is made of."""

    values: DraftValues
    opening: Prompt | None
    model: tuple[str | None, str | None]
    options: RunOptions = RunOptions()
    policy: ToolPolicy = ToolPolicy()

    def choices(self) -> dict:
        key, revision = self.model
        return {
            "model_id": key,
            "model_revision": revision,
            "options": self.options,
            "tool_policy": self.policy,
        }

    def draft(self) -> RunDraft:
        """As a draft that is not saved, to ask what it comes to."""
        return RunDraft("0" * 32, 1, self.values, self.opening is not None, **self.choices())


@dataclass(frozen=True)
class Entry:
    """One run of the list. `listed`: as the registry knows it. `kept`: its draft, or the one that
    stands for it. `before`: the prepared runs it was made in place of, the last one first. They were
    never started, and one of them can still be the one that is open, until the change is done."""

    listed: Listed | None
    kept: Kept | None
    started: bool
    before: tuple[Listed, ...] = ()
    unread: bool = False
    second: Listed | None = None

    @property
    def pair(self) -> Pair | None:
        """Two runs that belong together are one entry, by the id of the first."""
        return self.listed.pair if self.listed else None

    @property
    def members(self) -> tuple[Listed, ...]:
        """The runs in it: none while it is only a draft, else one or two."""
        return tuple(one for one in (self.listed, self.second) if one)

    @property
    def id(self) -> str:
        return self.listed.run.run_id if self.listed else self.kept.draft.draft_id

    @property
    def name(self) -> str:
        return self.listed.run.name if self.listed else self.kept.draft.values.name

    @property
    def trashed_at(self) -> float | None:
        return self.listed.trashed_at if self.listed else self.kept.trashed_at

    @property
    def trashed(self) -> bool:
        return self.listed.run.trashed if self.listed else self.kept.trashed_at is not None

    @property
    def deleting(self) -> bool:
        return self.listed is not None and self.listed.deleting

    @property
    def revision(self) -> str:
        """Changes with everything the owner can change of it."""
        stamps = []
        for one in self.members:
            with suppress(OSError):
                info = (one.folder / LIFE_FILE).stat()
                stamps.append((info.st_mtime_ns, info.st_size))
        said = repr((self.members, self.kept, stamps))
        return hashlib.sha256(said.encode()).hexdigest()[:32]


def own_words() -> str:
    """The opening of a run that has none of its own: the first words of its description, as they
    are put together there (describe.render)."""
    text = describe.TEMPLATE_2.read_text("utf-8").split("\n\n# How this runs\n")[0]
    paragraphs = []
    for block in text.split("\n\n"):
        lines = (line.removeprefix("[not short_opening] ") for line in block.splitlines())
        paragraphs.append(" ".join(x for x in lines if not x.startswith("[short_opening] ")))
    return "\n\n".join(paragraphs)


def those(entries: list[Entry]) -> dict | None:
    """Several runs in one, as the page names them and sends them back."""
    if not entries:
        return None
    names = [one.name for one in entries]
    said = " and ".join((", ".join(names[:-1]), names[-1])) if names[1:] else names[0]
    many = {"many": True} if names[1:] else {}
    return {"id": "+".join(one.id for one in entries), "name": said, **many}


def member_names(pair: Pair) -> tuple[str, str]:
    """The two as the owner reads of them."""
    return tuple(name or f"Model {at}" for at, name in enumerate((pair.first_name, pair.second_name), 1))


def _ids(runs) -> set[str]:
    return {one.run.run_id for one in runs}


def _no_start(state: str, note: str) -> str:
    """Why one run that is in this state is not started now, or nothing."""
    if state in ("running", "starting", "stopping"):
        return WORKS_ALREADY
    return note if note in (ENDED, HALTED) else ""


def _profile(folder: Path) -> dict:
    try:
        return tomllib.loads((folder / LIFE_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _live(folder: Path) -> dict:
    try:
        found = json.loads((folder / "data" / LIVE_FILE).read_text("utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _whole(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _halted(folder: Path) -> bool:
    """Whether the program ended this run and waits for its owner's word. One small row is read."""
    try:
        with closing(connect_read_only(folder / "data" / "life.db", busy_ms=0)) as db:
            row = db.execute("SELECT value FROM state WHERE key='stopped'").fetchone()
        return bool(row and json.loads(row[0]))
    except (OSError, ValueError, sqlite3.Error):
        return False


def _stored(folder: Path, key: str) -> dict:
    """One small thing that the archive of a run keeps for its owner."""
    try:
        with closing(connect_read_only(folder / "data" / "life.db", busy_ms=0)) as db:
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        found = json.loads(row[0]) if row else {}
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError, sqlite3.Error):
        return {}


def _differences(before: Settings, after: Settings) -> dict[str, list]:
    """What the owner knows from "New run" and is another value now: [was, is], each None where
    that model does not take one."""
    names = ("context_tokens", "temperature", "top_p", "top_k", "thinking_level", "keep_thinking")
    taken = [option_schema(s).keys() | {"context_tokens"} for s in (before, after)]
    out = {}
    for name in names:
        both = [
            getattr(s, name) if name in known else None
            for s, known in zip((before, after), taken, strict=True)
        ]
        if both[0] != both[1]:
            out[name] = both
    return out


def _ended(folder: Path) -> bool:
    return end_mark(Settings(data_dir=folder / "data", world_dir=folder / "world")) is not None


class Runs:
    """One for the application's viewer, whichever run it shows. `host`: ui/run_host.RunHost, for
    the run that is open now. `starting`: the start that is under way, if one is."""

    def __init__(self, storage: Path, registry, catalog, application, host: Callable):
        self.application, self.registry, self._catalog = application, registry, catalog
        self.prepared = storage / "prepared"
        self.drafts = DraftStore(storage / "drafts")
        self.library = PromptLibrary(storage / "prompts")
        self.removal = Removal(registry, self.drafts, storage, application.machine)
        self._host = host
        self._turn = threading.RLock()
        self._tidied, self._tidying = -TIDY_SECONDS, threading.Lock()
        self.starting = None
        self._begun: set[str] = set()
        if application.opening:
            self.library.seed(application.opening["name"], application.opening["text"])



    @property
    def page(self):
        return self._host().active

    def computer(self, *, second: bool = False) -> RunMachine:
        """This PC's computer for runs, or its second one (app/second_machine.py sets that up)."""
        first = self.application.machine
        return first.second if second else first

    def on_second(self, entry: Entry) -> bool:
        """Whether this run, begun or only made, has the second computer. It keeps it."""
        first = self.application.machine
        return entry.listed is not None and first.of(_profile(entry.listed.folder)) is not first

    def preparer(self, *, second: bool = False):
        """What makes runs. `second`: a run with a computer gets the second one, for good."""
        machine = self.computer(second=second)
        return run_drafts.preparer(self.prepared, self.drafts, self._catalog, machine)

    def models(self) -> dict[str, dict]:
        with suppress(DraftError):
            return {row["id"]: row for row in self._catalog.current().choices()}
        return {}

    def _has_begun(self, one: Listed) -> bool:
        key = one.run.run_id
        if key not in self._begun and (one.run.kind == "branch" or not untouched(one.folder)):
            self._begun.add(key)
        return key in self._begun

    def entries(self) -> list[Entry]:
        """The newest first."""
        listed, kept = self.registry.listed(), self.drafts.kept()
        seconds = {one.pair.first: one for one in listed if one.pair and one.pair.second == one.run.run_id}
        listed = [one for one in listed if one not in seconds.values()]
        keys = {one.run.run_id for one in listed}

        def begun(one):
            second = seconds.get(one.run.run_id)
            return self._has_begun(one) or second is not None and self._has_begun(second)

        unread = self.drafts.unread_for()
        plans = [one for one in kept if _prepared_id(one.draft) not in keys]
        after = {one.stands_for: _prepared_id(one.draft) for one in kept if one.stands_for}
        standing = {one.stands_for: one for one in plans if one.stands_for}

        before = {}
        for one in listed:
            made = after.get(one.run.run_id)
            if made in keys and not begun(one):
                before[made] = one
        replaced = {one.run.run_id for one in before.values()}
        found = []
        for one in listed:
            if one.run.run_id in replaced:
                continue
            started, earlier, key = begun(one), [], one.run.run_id
            while key in before:
                earlier.append(before.pop(key))
                key = earlier[-1].run.run_id
            stands = None if started else standing.get(one.run.run_id)
            lost = stands is None and not started and one.run.run_id in unread
            second = seconds.get(one.run.run_id)
            found.append(Entry(one, stands, started, tuple(earlier), lost, second))

        own = [one for one in plans if not one.stands_for and _prepared_id(one.draft) not in after]
        return [Entry(None, one, False) for one in own] + found

    def find(self, key) -> Entry:
        """Also by the id a run had before its first start, and one of two by any of theirs."""
        entries = self.entries()
        for pair in self.registry.pairs():
            if key in (pair.pair_id, pair.second):
                key = pair.first
        for _ in range(8):
            for entry in entries:
                if entry.id == key:
                    return entry
            later = [
                _prepared_id(one.draft)
                for one in self.drafts.kept()
                if key in (one.draft.draft_id, one.stands_for)
            ]
            if not later or later[0] == key:
                break
            key = later[0]
        raise Refused(404, GONE)

    def current(self, entries: list[Entry] | None = None) -> str:
        """The run of the list that is open: also while its page is still that of the one it was made
        in place of."""
        key = self.registry.current().run_id
        for entry in self.entries() if entries is None else entries:
            if key in _ids(entry.before) or entry.pair and key == entry.pair.second:
                return entry.id
        return key

    def settle(self, entry: Entry) -> None:
        """The page has changed over to a run that was made in place of others: those go. They never
        did anything, but until now one of them could be switched on its own page."""
        self.same_internet(entry)
        with suppress(RemovalError, SelectionError):
            for one in reversed(entry.before):
                if not one.deleting:
                    self.discard(one)
                self._finish(one.run.run_id)

    def same_internet(self, entry: Entry) -> None:
        """The newest switching of all of them is this run's."""
        if entry.before and not entry.started and self._has_computer(entry):
            before = [one.folder for one in entry.before[::-1]]
            for one in entry.members:
                internet_switch.take_over(one.folder, before, self._machine(one.folder))

    @staticmethod
    def _machine(folder: Path) -> Path:
        """The folder of the computer that a run's own settings name."""
        return power.VmPaths.for_life(life_settings(folder, reach=False)).root

    def goes_on(self, key: str, entry: Entry) -> None:
        """The run just made in place of this entry's goes on with the switchings of its internet."""
        folders, pair = self.registry.folders(), self.registry.pair_of(key)
        for one in pair.runs if pair else (key,):
            folder = folders[one][1]
            if self._has_computer(entry) and _profile(folder).get("world") == "vm":
                internet_switch.follow(folder, entry.listed.folder)

    def _internet(self, entry: Entry) -> bool:
        """Of a run whose folder has a computer."""
        before = () if entry.started else entry.before
        return any(
            internet_switch.stands_of([one.folder for one in (*before[::-1], member)])
            for member in entry.members
        )

    def replaced(self) -> None:
        """What a change that was broken off has left."""
        current = self.registry.current().run_id
        for entry in self.entries():
            if entry.before and current not in _ids(entry.before):
                self.settle(entry)

    def read(self, path: str, given: dict) -> dict | None:
        if path == ONE:
            return self.one(given)
        if path == SIZE:
            return self.size(given)
        if path == MODEL:
            return self.model_change(given)
        if path == CONTEXT:
            values = self.context_profile(given)
            report = model_inspection.context(values)
            inspect = getattr(self.application, "local_context", None)
            if inspect and not report.get("unconfirmed"):
                report.update(inspect(values))
            return report
        if given:
            raise Refused(400, "Unexpected parameters.")
        if path == START:
            return self.starting.progress()
        if path == SECOND:
            return self._second_tells()
        return self.templates() if path == TEMPLATES else self.listing()

    def write(self, path: str, body: dict) -> dict:
        if path == RESTORE:
            return self.trash(body, back=True)
        if path in TEMPLATE_WRITES:
            return self.change_template(path, body)
        done = {
            SAVE: self.save,
            START: self.starting.begin,
            TRASH: self.trash,
            DELETE: self.delete,
            PAIR: self.name_pair,
            SECOND: self.set_up_second,
        }
        return done[path](body)

    def _second_tells(self) -> dict:
        """How far the computer for the second model is (app/second_machine.py)."""
        there = self.application.second_computer
        return there.tell() if there else {"state": "cannot", "text": NO_SECOND}

    def set_up_second(self, body: dict) -> dict:
        """Sets it up, once for this PC: {"agreed": the ids of the parts that may be loaded}, or an
        answer to what that asks: {"key", "yes"}. {"stop": true} breaks it off."""
        there = self.application.second_computer
        if there is None:
            raise Refused(409, NO_SECOND, calm=True)
        if body == {"stop": True}:
            there.stop()
        elif body.keys() == {"key", "yes"} and type(body["key"]) is str and type(body["yes"]) is bool:
            there.answer(body["key"], body["yes"])
        elif body.keys() == {"agreed"} and type(body["agreed"]) is list:
            if not all(type(one) is str for one in body["agreed"]):
                raise Refused(400, "Unexpected fields.")
            try:
                there.begin(body["agreed"])
            except ValueError as error:
                raise Refused(409, str(error), calm=True) from None
        else:
            raise Refused(400, "Unexpected fields.")
        return there.tell()



    def listing(self) -> dict:
        now, entries = time.time(), self.entries()
        current = self.current(entries)
        models = self.models()
        held = self._held()
        rows = [self.row(entry, current, models, held) for entry in entries]
        rows.sort(key=lambda row: not row["open"])
        return {
            "now": now,
            "runs": [row for row in rows if row["trash"] is None],
            "trash": [row for row in rows if row["trash"] is not None],
            "trash_days": int(TRASH_SECONDS // 86400),
            "unread": UNREAD_ROWS if self.drafts.unread() else "",
            "start": self.starting.progress() if self.starting else None,
            "may_change": True,
        }

    def _held(self) -> dict[str, str]:
        return self.starting.held() if self.starting else {}

    def row(
        self,
        entry: Entry,
        current: str | None = None,
        models: dict | None = None,
        held: dict | None = None,
    ) -> dict:
        current = current or self.current()
        held = self._held() if held is None else held
        models = self.models() if models is None else models
        shown = entry.id == current
        out = {
            "id": entry.id,
            "name": entry.name,
            "open": shown,
            "started": entry.started,
            "revision": entry.revision,
            "trash": None,
        }
        out |= self._facts(entry, models)
        states = self._states(entry, shown)
        out["state"], out["note"], changed = self._as_one(entry, states)
        if entry.pair:
            out["pair"] = told = entry.pair.told()
            for one, (state, note, _) in zip(told["members"], states, strict=True):
                one |= {"state": state, "note": note}
        if entry.trashed:
            since = entry.trashed_at
            out["trash"] = {
                "since": since,
                "until": None if since is None else since + TRASH_SECONDS,
                "deleting": entry.deleting,
                "problem": entry.listed.problem if entry.listed else "",
            }
        out["cannot"] = self._cannot(entry, out, states, changed, held)
        return out

    def _facts(self, entry: Entry, models: dict) -> dict:
        folder = entry.listed.folder if entry.listed else None
        live = _live(folder) if entry.started else {}
        if entry.kept:
            draft = entry.kept.draft
            row = models.get(draft.model_id)
            given = draft.options.context_tokens or (row and row["context_tokens"])
            name, machine = row and row["name"], draft.values.machine
            key = draft.model_id if row else None
        else:
            profile = _profile(folder)
            key = model_of(folder)
            row = models.get(key)
            given, machine = profile.get("context_tokens"), profile.get("world") == "vm"
            name, key = row["name"] if row else profile.get("model"), key if row else None
        used = None
        for one in entry.members if entry.started else ():
            with suppress(OSError):
                used = max(used or 0, (one.folder / "data" / "life.db").stat().st_mtime)
            updated = _live(one.folder).get("updated")
            if type(updated) in (int, float):
                used = max(used or 0, updated)
        return {
            "model": {"id": key, "name": name} if name else None,
            "context_tokens": _whole(given),
            "context_used": None if entry.pair else _whole(live.get("context_tokens")),
            "last_used": used,
            "own_computer": machine,
            "models": 2 if entry.pair or (entry.kept and entry.kept.draft.values.two) else 1,
        }

    def _states(self, entry: Entry, shown: bool) -> list[tuple[str, str, str]]:
        """Of each run in it: (its state, the sentence that belongs under it, why it cannot be used
        at all). `shown`: the open run is in it."""
        if entry.pair is None:
            return [self._state(entry, entry.listed, shown)]
        life = self.page.life.folder
        return [self._state(entry, one, shown and one.folder == life) for one in entry.members]

    def _as_one(self, entry: Entry, states: list[tuple[str, str, str]]) -> tuple[str, str, str]:
        """The same of a whole entry. Two that do different things are both said, by name."""
        if len(set(states)) == 1:
            return states[0]
        order = ("starting", "stopping", "running", "needs attention", "stopped", "not started")
        state = min((one[0] for one in states), key=order.index)
        words = " ".join(
            f"{name}: {note}" if note else f"{name} {_DOES[does]}."
            for name, (does, note, _) in zip(member_names(entry.pair), states, strict=True)
        )
        return state, words, next((one[2] for one in states if one[2]), "")

    def _state(self, entry: Entry, one: Listed | None, shown: bool) -> tuple[str, str, str]:
        if shown:
            return (*self._open_state(entry), "")
        if one is None:
            return "not started", "", ""
        folder = one.folder
        if harness_running(folder / "data" / "harness.lock"):
            return "running", "" if entry.pair else ELSEWHERE, ""
        if not entry.trashed and (why := self.registry.changed(one.run.run_id)):
            return "needs attention", why, why
        if not (self._has_begun(one) if entry.pair else entry.started):
            return "not started", "", ""
        if _ended(folder):
            return "stopped", ENDED, ""
        if _halted(folder):
            return "needs attention", HALTED, ""
        return "stopped", "", ""

    def _open_state(self, entry: Entry) -> tuple[str, str]:
        said = self.page.life.status()
        state = said["state"]
        if state == "starting":
            return "starting", ""
        if state == "ending" or said["running"] and (said["power"] or {}).get("stop"):
            return "stopping", ""
        if said["running"]:
            return "running", _NOTES.get(state, "")
        if state == "stopped_by_harness":
            return "needs attention", HALTED
        if state == "ended_by_him":
            return "stopped", ENDED
        return "stopped" if entry.started else "not started", _NOTES.get(state, "")

    def _cannot(self, entry: Entry, row: dict, states: list, changed: str, held: dict) -> dict:
        """Why each of these cannot be done now. A run that works, or is open, can go into the trash
        all the same: it is stopped and closed first (trash). Of two, one can still be started as
        long as anything can be started."""
        out, works = {}, row["state"] in ("running", "starting", "stopping")
        if entry.trashed:
            out |= dict.fromkeys(("start", "copy", "trash"), IN_TRASH)
            if entry.deleting:
                out["restore"] = DELETING
            return out
        out["restore"] = "This run is not in the trash."
        if changed:
            out |= {"start": changed, "copy": changed}
        elif entry.unread:
            out["start"] = UNREAD_CHOICES
        elif all(why := [_no_start(*one[:2]) for one in states]):
            out["start"] = next((one for one in why if one != WORKS_ALREADY), why[0])
        if row["open"]:
            out["delete"] = OPEN_RUN
        elif works:
            out["delete"] = WORKING
        if entry.id in held:
            out |= dict.fromkeys(("start", "trash", "delete"), held[entry.id])
        elif held:
            out.setdefault("start", self.starting.under_way())
        return out



    def plan(self, entry: Entry) -> Plan:
        """What this run is made of, or is to be made of."""
        if entry.kept:
            plan = self._kept(entry.kept)
            if entry.listed is None:
                return plan

            run, values = entry.listed.run, plan.values
            values = replace(values, name=run.name, description=run.description)
            return self._as_switched(entry, replace(plan, values=values))
        try:
            values, raw, model, options, policy = self.registry.described(entry.id)
        except (SelectionError, LifeError) as error:
            why = self.registry.changed(entry.id) or str(error) or UNREAD
            raise Refused(422, why) from None
        text = own_words() if raw is None else raw.decode()
        return self._as_switched(entry, Plan(values, self._named(text), model, options, policy))

    def _as_switched(self, entry: Entry, plan: Plan) -> Plan:
        """The internet of a computer that lies in a folder already is switched there."""
        if not self._has_computer(entry):
            return plan
        return replace(plan, values=replace(plan.values, internet=self._internet(entry)))

    @staticmethod
    def _has_computer(entry: Entry) -> bool:
        """Whether the run as it lies in its folder has one, whatever was chosen for it since. What
        cannot be read now is not taken for no."""
        if entry.listed is None:
            return False
        file = entry.listed.folder / LIFE_FILE
        try:
            return tomllib.loads(held_retry(lambda: file.read_text("utf-8"))).get("world") == "vm"
        except (OSError, ValueError):
            raise Refused(409, UNREAD) from None

    def _named(self, text: str) -> Prompt:
        """These words with the name they have in the library, if they are there."""
        with suppress(PromptError):
            if found := self.library.matching(text.encode()):
                return found
        return Prompt(secrets.token_hex(16), 1, "Prompt of this run", text)

    def _kept(self, kept: Kept) -> Plan:
        draft = kept.draft
        with self.drafts._connect(read=True) as db:
            row = db.execute(
                "SELECT prompt_id, prompt_version, name, text FROM draft_openings WHERE draft_id=?",
                (draft.draft_id,),
            ).fetchone()
        model = (draft.model_id, draft.model_revision)
        return Plan(
            draft.values, Prompt(*row) if row else None, model, draft.options, draft.tool_policy
        )

    def fresh(self, plan: Plan) -> Plan:
        """With the model as the list has it now, and the default prompt where none was chosen."""
        key, revision = plan.model
        row = self.models().get(key)
        opening = plan.opening or self.library.default()
        return replace(plan, opening=opening, model=(key, row["revision"] if row else revision))

    def standard(self) -> Plan:
        """What a new run begins with. Its model is the default one, or that of the open run."""
        machine = self.application.machine
        with_machine = not machine.problem()
        values = DraftValues(
            self.application.new_name,
            communication=usual_communication(with_machine),
            machine=with_machine,
            context_hidden=True,
        )
        model = (None, None)
        with suppress(DraftError):
            shown = model_of(self.page.life.folder)
            chosen = self._catalog.for_new(self.drafts, shown)
            model = (chosen["model_id"], chosen["model_revision"])
        return Plan(values, self.library.default(), model)

    def _start_of(self, given: dict) -> Plan:
        """What a new run is made from: the standards, a template, or another run."""
        if "template" in given:
            plan = self.fresh(self._kept(self._template(given["template"])))
            return self._fitting(_unnamed(plan))
        if "like" in given:
            entry = self.find(given["like"])
            if entry.trashed:
                raise Refused(409, IN_TRASH)
            return self._fitting(_unnamed(self.fresh(self.plan(entry))))
        return self.standard()

    def _fitting(self, plan: Plan) -> Plan:
        """Without the chosen numbers that a new run cannot have. (A begun run can have others: its
        context was changed.) The size of its context stays when it can."""
        size = RunOptions(context_tokens=plan.options.context_tokens)
        for options in (plan.options, size, RunOptions()):
            with suppress(DraftError, ValueError):
                self.preparer().check(replace(plan, options=options).draft())
                return replace(plan, options=options)
        return plan

    def _size_of(self, plan: Plan) -> MachineProfile | None:
        given = self.application.machine._more.get("machine_profile")
        standard = MachineProfile.from_table(given) if given else None
        return plan.values.size or standard

    def problems(self, plan: Plan, *, second: bool = False) -> list[str]:
        """Why a run made of this could not be started, as far as looking tells."""
        found = [self.application.not_ready()]
        models = self.models()
        if not models:
            found.append(MODELS_UNREAD)
        elif plan.model[0] is None:
            found.append(NO_MODEL)
        elif plan.model[0] not in models:
            found.append(MODEL_GONE)
        else:
            found.append(self._unfit(plan))
        if plan.opening is None:
            found.append(NO_PROMPT)
        if plan.values.machine:
            found.append(self.computer(second=second).problem())
            if size := self._size_of(plan):
                found += [_too_much(size, name, bool(plan.values.two)) for name in _SIZE]
        if plan.values.two:
            if plan.model[0] in models and not self._for_two(plan):
                both = plan.values.two.together
                found.append(together.unclear(self._model_settings(plan), both) or NOT_FOR_TWO)
            elif plan.values.machine and not self.computer().problem():
                found.append(self._no_second())
        return [words for words in dict.fromkeys(found) if words]

    def _no_second(self) -> str:
        there = self.computer(second=True)
        return NO_SECOND if there.root is None and not there.lost else there.problem()

    def _for_two(self, plan: Plan) -> bool:
        """Whether two runs of this can use the model at the same time (together.go)."""
        needs = together.engine_of_draft(self._catalog, plan.draft())
        return together.go(needs, needs)

    def _unfit(self, plan: Plan) -> str:
        if plan.values.machine and self.application.machine.problem():
            return ""
        preparer = self.preparer()
        try:
            preparer.check(plan.draft())
            there = all(path.is_file() for path in preparer.files(plan.draft()))
        except (DraftError, ValueError) as error:
            return str(error)
        return "" if there else FILE_GONE

    def no_room(self, *, second: bool = False, two: bool = False) -> str:
        """For the disk of one more run, or of the two runs of a pair."""
        root = self.computer(second=second).root
        if two:
            with suppress(OSError):
                roots = [root, self.computer(second=True).root]
                clean = [(one / "disks" / run_disks.CLEAN).stat().st_size for one in roots]
                if len({one.anchor.lower() for one in roots}) == 1:
                    clean = [sum(clean)] * 2
                for one, needs in zip(roots, clean, strict=True):
                    if shutil.disk_usage(one).free < needs + DISK_PAUSE_BYTES:
                        return NO_ROOM_FOR_TWO
            return ""
        with suppress(OSError):
            clean = (root / "disks" / run_disks.CLEAN).stat().st_size
            if shutil.disk_usage(root).free < clean + DISK_PAUSE_BYTES:
                return NO_ROOM
        return ""

    def one(self, given: dict) -> dict:
        """The settings of a run, or of a new one."""
        if given.keys() == {"id"}:
            entry = self.find(given["id"])
            row = self.row(entry)
            if entry.trashed:
                return {
                    "run": row,
                    "revision": row["revision"],
                    "settings": {},
                    "problems": [IN_TRASH],
                }
            try:
                plan = self.plan(entry)
            except Refused as error:
                words = str(error)
                return {
                    "run": row,
                    "revision": row["revision"],
                    "settings": self._names(entry),
                    "problems": [words],
                    "stops": None,
                }
            if not entry.started:
                plan = self.fresh(plan)
        elif given == {"new": "1"} or given.keys() in ({"template"}, {"like"}):
            entry, row, plan = None, None, self._start_of(given)
            plan = replace(plan, values=replace(plan.values, name=self._free(plan.values.name)))
        else:
            raise Refused(400, "Choose one run.")
        started = entry is not None and entry.started
        against, along = self.beside(entry) if entry else ([], [])
        problems = [] if started else self.problems(plan)
        return {
            "run": row,
            "revision": row and row["revision"],
            "settings": self._settings(entry, row, plan, problems),
            "problems": problems,
            "stops": self.stopped_first(against),
            "beside": those(self.asked_about(along)),
        }

    def _names(self, entry: Entry) -> dict:
        given = {"name": entry.name, "note": entry.listed.run.description}
        if pair := entry.pair:
            given |= {"first_name": pair.first_name, "second_name": pair.second_name}
        return {
            k: {"value": v, "when": ALWAYS, "editable": True, "why": ""} for k, v in given.items()
        }

    def _settings(
        self, entry: Entry | None, row: dict | None, plan: Plan, problems: list[str]
    ) -> dict:
        started = entry is not None and entry.started
        values, size = plan.values, self._size_of(plan)
        note = entry.listed.run.description if entry and entry.listed else values.description
        given = {
            "name": {"value": entry.name if entry else values.name},
            "note": {"value": note},
            "longest_pause": {
                "value": values.max_sleep_seconds,
                "least": MINUTE,
                "most": MAX_PAUSE,
            },
            "prompt": {"value": self._prompt(plan.opening)},
            "model": self._model(plan, choices=not started),
            "models": {
                "value": 2 if values.two else 1,
                "why_not": FOR_TWO if NOT_FOR_TWO in problems else "",
            },
            "own_computer": {
                "value": values.machine,
                "why_not": self.application.machine.problem(),
            },
            "communication": {"value": values.communication, "choices": PORTABLE_COMMUNICATION},
            "context_hidden": {"value": values.context_hidden},
            "end_early": {"value": values.end_early},
            "options": {"value": plan.options.as_dict(), "schema": {}, "preview": {}},
            "tools": {"value": dict(plan.policy.rules), "choices": self._modes(values)},
        }
        if two := values.two:
            given["first_name"] = {"value": two.first_name}
            given["second_name"] = {"value": two.second_name}
            given["together"] = {"value": two.together, "engine": self._engine(entry, plan, two.together)}
        if started and not _profile(entry.listed.folder).get(CONTEXTS_UNSAID):


            given["context_hidden"]["value"] = False
            del given["end_early"]
        if started and (size_now := self._context(entry, plan)):
            given["context"] = size_now
            given["model"] |= self._other_models(entry, plan)
        if values.machine:
            given["internet"] = {"value": values.internet}
        if values.machine and size:

            here, free = startwindow.this_pc(), health.PcSampler().available_ram_mib()
            given["processors"] = {
                "value": size.cpus,
                "least": MIN_CPUS,
                "most": max(MIN_CPUS, here["cpus"] or size.cpus),
            }
            memory = here["memory_mb"] and here["memory_mb"] // (2 if values.two else 1)
            given["memory_mb"] = {
                "value": size.memory_mb,
                "least": MIN_MEMORY_MB,
                "most": max(MIN_MEMORY_MB, memory or size.memory_mb),
                "kept": startwindow.SYSTEM_RESERVE_MIB,
                "free": int(free) if type(free) in (int, float) and math.isfinite(free) else None,
            }
        if not started and plan.model[0]:
            with suppress(DraftError, ValueError):
                seen = self.preparer().check(plan.draft())
                given["options"] |= {"schema": seen["schema"], "preview": seen["preview"]}
                profile = self._model_settings(plan)
                given["options"]["memory"] = self.application.context(profile)
                if context_size.external(profile):
                    given["options"]["external"] = True
                rules = dict(plan.policy.rules)
                given["tools"]["value"] = {k: rules.get(k, "allow") for k in seen["tools"]}
        stopped = row is None or row["state"] in ("stopped", "not started", "needs attention")
        for name, setting in given.items():
            when, why = (WHEN | OF_TWO)[name], ""
            if started and name == "model" and "choices" in setting:
                when = STOPPED
            if started and when == BEFORE:
                why = FIXED
            elif when != ALWAYS and not stopped:
                why = WHILE_STOPPED
            hint = NEXT_CONTEXT if started and name == "longest_pause" else ""
            setting |= {"when": when, "editable": not why, "why": why or hint}
        return given

    @staticmethod
    def _modes(values: DraftValues) -> tuple[str, ...]:
        return ("allow", "disabled") if values.machine else ("allow", "ask", "disabled")

    def _prompt(self, opening: Prompt | None) -> dict | None:
        """With its id only where the library has exactly these words under it."""
        if opening is None:
            return None
        there = None
        with suppress(PromptError):
            there = self.library.get(opening.prompt_id)
        known = there is not None and there.text == opening.text
        return {
            "prompt_id": there.prompt_id if known else None,
            "version": there.version if known else None,
            "name": there.name if known else opening.name,
            "text": opening.text,
        }

    def context_profile(self, given: dict) -> dict:
        """Only server settings from the saved run or the exact catalog revision."""
        if given.keys() == {"id", "revision"}:
            entry = self._asked(given)
            if entry.trashed or not entry.started:
                raise Refused(409, CHANGED)
            values = _profile(entry.listed.folder)
        elif given.keys() == {"model", "revision"}:
            try:
                values = tomllib.loads(self._catalog.current().resolve(given["model"], given["revision"]))
            except (ValueError, ModelChoiceError):
                raise Refused(409, CHANGED) from None
        else:
            raise Refused(400, "Choose one run or model.")
        if not context_size.external(values) or not values.get("server_url") or not values.get("model"):
            raise Refused(409, "This model has no independent local server.")
        return values

    def _engine(self, entry: Entry | None, plan: Plan, both: bool) -> str:
        """How the engine of its model serves two (together.kind)."""
        begun = entry is not None and entry.started
        values = _profile(entry.listed.folder) if begun else self._model_settings(plan)
        return together.kind(values, both)

    def _context(self, entry: Entry, plan: Plan) -> dict | None:
        """The size of its context, of a run that has begun: between which sizes it can be changed,
        how much the open context holds, and from which size on that one goes on (with a smaller
        one a new context begins). None: its settings cannot be read, or name their limits alone."""
        folder = entry.listed.folder
        try:
            s = life_settings(folder, reach=False)
            seen = [context_resize.goes_on_from(one.folder) for one in entry.members]
            held, goes_on = (max(one[at] for one in seen) for at in (0, 1))
        except (LifeError, OSError, ValueError, sqlite3.Error):
            return None
        if not s.auto_context:
            return None
        listed = self._model_settings(plan)
        return {
            "value": s.context_tokens,
            "least": context_limits.MIN_WINDOW,
            "most": context_resize.largest(s, listed),
            **({"external": True} if context_size.external(vars(s)) else {}),
            "used": held,
            "goes_on_from": goes_on,
            "memory": self.application.context(_profile(folder)),
        }



    def _other_models(self, entry: Entry, plan: Plan) -> dict:
        """The models it can go on with, and the one it had before. `newer`: the list has its own
        model with other settings now, with a file for pictures for example."""
        folder, (key, revision) = entry.listed.folder, plan.model
        found, row = self._model(plan, choices=True), self.models().get(key)
        return {
            "choices": found["choices"],
            "newer": row is not None and row["revision"] != revision,
            "before": _stored(folder, model_swap.BEFORE).get("name", ""),
        }

    def _wanted(self, entry: Entry, given) -> model_swap.Wanted:
        """What the page asked for: {"id", "revision"} of a model of the list, or {"back": true}."""
        was = (self._facts(entry, self.models())["model"] or {}).get("name") or ""
        if given == {"back": True}:
            return model_swap.Wanted(was)
        row = None
        if type(given) is dict and given.keys() == {"id", "revision"} and type(given["id"]) is str:
            row = self.models().get(given["id"])
        if row is None or row["revision"] != given["revision"]:
            raise Refused(409, LIST_CHANGED, field="model")
        try:
            template = self._catalog.current().resolve(row["id"], row["revision"])
        except ModelChoiceError as error:
            raise Refused(409, str(error), field="model") from None
        mark = f"{row['id']} {row['revision']}"
        return model_swap.Wanted(was, row["name"], mark, template)

    def model_change(self, given: dict) -> dict:
        """What another model changes of a run that has begun, for its owner to look at first.
        Nothing is changed or loaded."""
        if given.keys() not in ({"id", "model", "revision"}, {"id", "back"}):
            raise Refused(400, "Choose one model.")
        entry = self.find(given["id"])
        if not entry.started or entry.trashed:
            raise Refused(409, CHANGED)
        back = "back" in given
        asked = {"back": True} if back else {"id": given["model"], "revision": given["revision"]}
        wanted, folder = self._wanted(entry, asked), entry.listed.folder
        try:
            raw = (folder / LIFE_FILE).read_bytes()
            swap = model_swap.prepared(folder, raw, wanted)
        except SizeError as error:
            raise Refused(409, str(error), field="model") from None
        except (LifeError, OSError, ValueError):
            raise Refused(409, UNREAD, field="model") from None
        values = tomllib.loads(swap.raw.decode())
        try:
            leaves = self.application.leaves(values)
        except ValueError as error:
            raise Refused(409, str(error), field="model") from None
        return {
            "name": swap.name,
            "was": swap.was,
            "pictures": [swap.before.supports_images, swap.after.supports_images],
            "clock_change": swap.after.line_role if swap.before.line_role != swap.after.line_role else None,
            "values": _differences(swap.before, swap.after),
            "not_taken": [
                name
                for name in context_resize.chosen_options(raw.decode())
                if name not in context_resize.chosen_options(swap.raw.decode())
            ],
            "last_reply": model_takeup.replied(folder),
            "paid": swap.before.cloud,
            "leaves": leaves,
            "memory": self.application.context(values),
        }

    def _model_settings(self, plan: Plan) -> dict:
        """Those of its model as the list has them now, for the program itself and never for the
        page. Empty: it is not in the list any more."""
        key, _ = plan.model
        row = self.models().get(key)
        try:
            return tomllib.loads(self._catalog.current().resolve(key, row and row["revision"]))
        except (ModelChoiceError, ValueError):
            return {}

    def _model(self, plan: Plan, *, choices: bool) -> dict:
        models, (key, _) = self.models(), plan.model
        row = models.get(key)
        value = {"id": key, "revision": row["revision"], "name": row["name"]} if row else None
        out = {"value": value}
        if choices:
            hidden = set(self.drafts.preferences().hidden)
            out["choices"] = [
                one for one in models.values() if one["id"] not in hidden or one is row
            ]
        return out



    def beside(
        self, entry: Entry, *, start: bool = True, second: bool = False
    ) -> tuple[list[Entry], list[Entry]]:
        """The other runs that work, or whose computer is still on: (those that have to be stopped
        before this one is started, those that can go on). With `start` False it is only opened.
        `second`: a run that is still to be made gets the second computer."""
        second = second or self.on_second(entry)
        entries = [one for one in self.entries() if one.listed and one.id != entry.id]
        at_work = [
            one
            for one in entries
            if self._harness_of(one)
        ]
        on = self._with_computer_on(entries)
        at_work += [one for one in on if one.id not in {other.id for other in at_work}]
        against, along = [], []
        machine, engine = self._needs(entry, second=second) if at_work else ((), "")
        makes = entry.kept and any(
            not self._apart(machine, self._needs(one, as_it_is=True)[0]) for one in on
        )
        for one in at_work:
            its_machine, its_engine = self._needs(one, as_it_is=True)
            if start:
                good = self._apart(machine, its_machine) and (
                    any(one is other for other in on)
                    and not self._harness_of(one)
                    or together.go(engine, its_engine)
                )
            else:

                good = not makes
            (along if good else against).append(one)
        return against, along

    def asked_about(self, entries: list[Entry]) -> list[Entry]:
        """Those of these runs (beside) that work. One that an emergency stop has ended does not,
        also while its computer is still there, frozen."""
        return [
            one
            for one in entries
            if self._harness_of(one)
            or not all(Control(x.folder / "data" / "control").emergency() for x in one.members)
        ]

    def stopped_first(self, entries: list[Entry]) -> dict | None:
        """What has to end before a start, as the page names it. Where nothing is left of a run but
        its computer, `words` say that."""
        all_work = len(self.asked_about(entries)) == len(entries)
        return those(entries) if all_work else those(entries) | {"words": self.first_words(entries)}

    def first_words(self, entries: list[Entry]) -> str:
        """What happens to these runs before another one starts."""
        works, said = self.asked_about(entries), []
        ended = [one for one in entries if one not in works]
        if works:
            are = "are" if works[1:] else "is"
            said.append(f"{those(works)['name']} {are} stopped and saved first.")
        if ended:
            many = sum(len(one.members) for one in ended) > 1
            what = "computers of {} are" if many else "computer of {} is"
            said.append(f"The {what.format(those(ended)['name'])} shut down first.")
        return " ".join(said)

    @staticmethod
    def _apart(some: tuple[RunMachine, ...], others: tuple[RunMachine, ...]) -> bool:
        """They do not need the same computer. Not known counts as the same."""
        return all(one.apart(other) for one in some for other in others)

    @staticmethod
    def _harness_of(entry: Entry) -> bool:
        return any(harness_running(one.folder / "data" / "harness.lock") for one in entry.members)

    def _needs(
        self, entry: Entry, *, as_it_is: bool = False, second: bool = False
    ) -> tuple[tuple[RunMachine, ...], str]:
        """(the computers it has, if it has any, and which engine it needs)."""
        if entry.kept and not as_it_is:
            draft = entry.kept.draft
            which = (False, True) if draft.values.two else (second,)
            machines = tuple(self.computer(second=one) for one in which if draft.values.machine)
            return machines, together.engine_of_draft(self._catalog, draft)
        profiles = [_profile(one.folder) for one in entry.members]
        machines = (self.application.machine.of(x) for x in profiles if x.get("world") == "vm")
        return tuple(machines), together.engine_of(profiles[0])

    def at_work(self, entry: Entry) -> bool:
        """Whether this run has to be stopped before it is left or moved. Also one that its page's
        own Start has just begun to start."""
        return any(self.folder_at_work(one.folder) for one in entry.members)

    def folder_at_work(self, folder: Path) -> bool:
        life = self.page.life
        return (
            harness_running(folder / "data" / "harness.lock")
            or (life.folder == folder and life._start_under_way())
            or folder in self._folders_with_computer_on([folder])
        )

    def _with_computer_on(self, entries: list[Entry]) -> list[Entry]:
        folders = {one.folder: entry for entry in entries for one in entry.members}
        on = self._folders_with_computer_on(list(folders))
        return [entry for entry in entries if any(folders[folder] is entry for folder in on)]

    def _folders_with_computer_on(self, folders: list[Path]) -> list[Path]:
        """Those of them whose disk is in a computer that is on: at most one for each computer."""
        found = []
        for machine in self.application.machine.all:
            owner = None
            if run_disks.separate(machine.root):
                with suppress(run_disks.DiskError):
                    owner = run_disks.owner(machine.root)
            for folder in folders if owner else ():
                if startwindow._same_folder(str(owner), folder):
                    if run_disks.in_use(power.VmPaths.at(machine.root), folder):
                        found.append(folder)
                    break
        return found



    def _asked(self, body: dict, *fields: str) -> Entry:
        if body.keys() != {"id", "revision", *fields}:
            raise Refused(400, "Unexpected fields.")
        entry = self.find(body["id"])
        if body["revision"] != entry.revision:
            raise Refused(409, CHANGED)
        return entry

    def _quiet(self) -> None:
        if self.starting and self.starting.working:
            raise Refused(409, BUSY)

    def _free(self, name: str, but: str | None = None) -> str:
        """No two runs of the list read the same."""
        others = [(one.name,) for one in self.entries() if one.id != but and not one.trashed]
        return free_name(name, others)

    def save(self, body: dict) -> dict:
        settings = body.get("settings")
        if type(settings) is not dict or settings.keys() - WHEN.keys() - OF_TWO.keys():
            raise Refused(400, "Unexpected settings.")
        with self._turn:
            self._quiet()
            if "id" not in body:
                if body.keys() - {"settings", "template", "like"} or len(body) > 2:
                    raise Refused(400, "Unexpected fields.")
                plan = self._changed(self._start_of(body), settings)
                plan = replace(plan, values=replace(plan.values, name=self._free(plan.values.name)))
                return self.one({"id": self._put(plan).draft_id})
            entry = self._asked(body, "settings")
            if entry.trashed:
                raise Refused(409, DELETING if entry.deleting else IN_TRASH)
            self._save(entry, settings)
            return self.one({"id": entry.id})

    def _save(self, entry: Entry, settings: dict) -> None:
        rest = {k: v for k, v in settings.items() if k not in ("name", "note", *_NAMES)}
        for key, value in settings.items():
            _single(key, value)
        fixed = [key for key in rest if WHEN.get(key) == BEFORE and key != "model"]
        if entry.started and fixed:
            raise Refused(409, FIXED, field=fixed[0])
        if not entry.pair and entry.started and (only := settings.keys() & {*_NAMES, "together"}):
            raise Refused(409, ONE_ONLY, field=min(only))
        names = settings.keys() & set(_NAMES)
        internet = None
        if "internet" in rest and (entry.started or self._has_computer(entry)):
            internet = rest.pop("internet")
            settings = {k: v for k, v in settings.items() if k != "internet"}
        if internet is False:
            self._switch(entry, False)
        name = settings.get("name", entry.name)
        if name != entry.name:
            name = self._free(name, entry.id)
        if entry.started:
            self._change_begun(entry, rest)
        elif rest or entry.listed is None or names and (entry.kept or not entry.pair):
            plan = self._changed(self.fresh(self.plan(entry)), settings)
            plan = replace(plan, values=replace(plan.values, name=name))
            kept = entry.kept and entry.kept.draft
            place = {"draft_id": kept.draft_id, "version": kept.version} if kept else {}
            if entry.listed and not kept:
                place["stands_for"] = entry.id
            self._put(plan, **place)
        if entry.pair and settings.keys() & {"name", "note", "together", *_NAMES}:
            self._save_pair(entry, name, settings)
        elif entry.listed and settings.keys() & {"name", "note"}:
            run = entry.listed.run
            note = settings.get("note", run.description)
            try:
                self.registry.edit(run.run_id, run.revision, name, note)
            except SelectionConflict:
                raise Refused(409, CHANGED) from None
        if internet:
            self._switch(entry, True)

    def _save_pair(self, entry: Entry, name: str, settings: dict) -> None:
        pair = entry.pair
        names = tuple(
            settings.get(key, was).strip()
            for key, was in zip(_NAMES, (pair.first_name, pair.second_name), strict=True)
        )
        self.registry.edit_pair(
            pair.pair_id,
            pair.revision,
            name=name,
            description=settings.get("note"),
            names=names,
            together=settings.get("together"),
        )

    def name_pair(self, body: dict) -> dict:
        """The names alone, from the page of the open run: also while the two work."""
        if body.keys() != {"id", "revision", "name", *_NAMES}:
            raise Refused(400, "Unexpected fields.")
        settings = {key: body[key] for key in ("name", *_NAMES)}
        for key, value in settings.items():
            _single(key, value)
        with self._turn:
            pair = next((one for one in self.registry.pairs() if one.pair_id == body["id"]), None)
            if pair is None:
                raise Refused(404, GONE)
            if body["revision"] != pair.revision:
                raise Refused(409, CHANGED)
            entry = self.find(pair.first)
            name = body["name"]
            name = name if name == entry.name else self._free(name, entry.id)
            self._save_pair(entry, name, settings)
            return {"pair": self.registry.pair_of(pair.first).told()}

    def _put(self, plan: Plan, **place) -> RunDraft:
        """Saved as a whole, or refused as a whole."""

        def check(draft):
            if draft.model_id is not None:
                self.preparer().check(draft)

        try:
            return self.drafts.put(
                plan.values, plan.opening, check=check, **plan.choices(), **place
            )
        except LimitsRefused as error:
            raise Refused(400, str(error), field="options", fits=error.fits) from None
        except DraftConflict as error:
            raise Refused(409, str(error)) from None
        except DraftError as error:
            raise Refused(400, str(error)) from None

    def _change_begun(self, entry: Entry, settings: dict) -> None:
        if not settings:
            return
        size, context = None, settings.get("context")
        folders = [one.folder for one in entry.members]
        if context is not None and "model" in settings:
            raise Refused(400, ONE_BY_ONE, field="context")
        model = self._wanted(entry, settings["model"]) if "model" in settings else None
        listed = self._model_settings(self.plan(entry)) if context is not None else None
        if settings.keys() & set(_SIZE):
            plan = self.plan(entry)
            if not plan.values.machine or self._size_of(plan) is None:
                raise Refused(409, FIXED, field="processors")
            size = self._size(self._size_of(plan), settings, two=entry.pair is not None)
        machine = self.application.machine
        lives = [
            (folder, partial(self.saving, folder), machine.of_run(folder).root) for folder in folders
        ]
        try:
            change_all(
                lives,
                pause=settings.get("longest_pause"),
                size=size,
                together=settings.get("together"),
                context=context,
                listed=listed or None,
                model=model,
            )
        except SizeError as error:
            field = "model" if model else "context"
            raise Refused(400, str(error), field=field) from None
        except MachineSettingsError as error:
            raise Refused(409, str(error)) from None
        if context is not None or model:
            for page in filter(None, map(self.page.showing, folders)):
                page.life.settings_changed()

    def _switch(self, entry: Entry, on: bool) -> None:
        """At once, whatever the run does now, as the switch on its own page (ui/internet.py): on the
        computer that its own settings name, wherever this program's place file says one is. Off is
        taken only when it is certain."""
        if not self._has_computer(entry):
            raise Refused(409, NO_COMPUTER, field="internet")
        refused, on_now = [], []
        for one in entry.members:
            try:
                self._switch_one(entry, one.folder, on)
                on_now.append(one)
            except Refused as error:
                refused.append(error)
        if refused:
            # (of two, both are off or both are on)
            for one in on_now if on else ():
                with suppress(Refused):
                    self._switch_one(entry, one.folder, False)
            raise refused[0]

    def _switch_one(self, entry: Entry, folder: Path, on: bool) -> None:
        try:

            before = [] if entry.started else [one.folder for one in entry.before]
            machine = self._machine(folder)
            state = internet_switch.switch(folder, machine, on, before=before).state
        except internet_switch.SwitchError as error:
            raise Refused(409, str(error), field="internet") from None
        except (LifeError, OSError, ValueError):
            if on:
                raise Refused(409, NOT_SWITCHED, field="internet") from None
            state = "not confirmed"
            with suppress(OSError):
                internet_switch.remember(folder, False)
        if not on and state != "off":
            raise Refused(409, internet_switch.UNCONFIRMED_OFF, field="internet")

    def saving(self, folder: Path, raw: bytes):
        """Around the program's own write of a run's settings: the registry follows it, and the page
        too if it shows this run."""
        if page := self.page.showing(folder):
            return self.saving_shown(page, raw)
        return self.registry.saving_settings(folder, raw)

    saving_shown: Callable

    @staticmethod
    def _size(size: MachineProfile, settings: dict, *, two: bool = False) -> MachineProfile:
        cpus = settings.get("processors", size.cpus)
        memory = settings.get("memory_mb", size.memory_mb)
        field = "processors" if "processors" in settings else "memory_mb"
        try:
            made = MachineProfile(cpus, memory)
        except ValueError:
            raise Refused(400, SIZE_LEAST, field=field) from None

        for name in (name for name in _SIZE if name in settings):
            if problem := _too_much(made, name, two):
                raise Refused(400, problem, field=name)
        return made

    def _changed(self, plan: Plan, settings: dict) -> Plan:
        """The plan with these settings. What a choice makes impossible goes with it."""
        for key, value in settings.items():
            _single(key, value)
        if "context" in settings:
            raise Refused(400, "Unexpected settings.", field="context")
        values, size, two = plan.values, plan.values.size, self._two(plan.values.two, settings)
        machine = settings.get("own_computer", values.machine)
        if machine and not values.machine and (why := self.application.machine.problem()):
            raise Refused(409, why, field="own_computer")
        if settings.keys() & set(_SIZE):
            standard = self._size_of(plan)
            if not machine or standard is None:
                raise Refused(400, NO_COMPUTER, field="processors")
            size = self._size(standard, settings, two=two is not None)
        how = settings.get("communication", values.communication)
        if how == "first_message" and not machine and "communication" not in settings:
            how = usual_communication(machine)
        try:
            values = DraftValues(
                settings.get("name", values.name),
                settings.get("note", values.description),
                settings.get("longest_pause", values.max_sleep_seconds),
                how,
                machine,
                size if machine else None,
                settings.get("context_hidden", values.context_hidden),
                settings.get("internet", values.internet),
                settings.get("end_early", values.end_early),
                two,
            )
        except DraftError as error:
            raise Refused(400, str(error), field="communication") from None
        plan = replace(plan, values=values)
        if "prompt" in settings:
            plan = replace(plan, opening=self._chosen_prompt(settings["prompt"]))
        if "model" in settings:
            plan = self._with_model(plan, settings["model"], keep="options" not in settings)
        if "options" in settings:
            try:
                plan = replace(plan, options=RunOptions.from_dict(settings["options"]))
            except (OptionError, TypeError) as error:
                raise Refused(400, str(error), field="options") from None
        return replace(plan, policy=self._policy(plan, settings))

    @staticmethod
    def _two(two: Two | None, settings: dict) -> Two | None:
        """The choice of two models, and what belongs to it."""
        if "models" in settings:
            two = (two or Two()) if settings["models"] == 2 else None
        given = {key: settings[key] for key in (*_NAMES, "together") if key in settings}
        if given and two is None:
            raise Refused(400, ONE_ONLY, field=next(iter(given)))
        given |= {key: given[key].strip() for key in _NAMES if key in given}
        return replace(two, **given) if given else two

    def _policy(self, plan: Plan, settings: dict) -> ToolPolicy:
        there = _portable_tools(plan.values.communication)
        if "tools" not in settings:
            modes = self._modes(plan.values)
            rules = {k: v for k, v in plan.policy.rules if k in there and v in modes}
            return ToolPolicy.from_table(rules)
        try:
            policy = ToolPolicy.from_table(settings["tools"])
            replace(plan, policy=policy).draft()
        except (ValueError, DraftError) as error:
            raise Refused(400, str(error), field="tools") from None
        return policy

    def _with_model(self, plan: Plan, given, *, keep: bool) -> Plan:
        if given is None:
            return replace(plan, model=(None, None), options=RunOptions())
        if type(given) is not dict or given.keys() != {"id", "revision"}:
            raise Refused(400, NO_MODEL, field="model")
        row = self.models().get(given["id"]) if type(given["id"]) is str else None
        if row is None or row["revision"] != given["revision"]:
            raise Refused(409, LIST_CHANGED, field="model")
        plan = replace(plan, model=(row["id"], row["revision"]))
        if keep:
            try:
                self.preparer().check(plan.draft())
            except (DraftError, ValueError):
                return replace(plan, options=RunOptions())
        return plan

    def _chosen_prompt(self, given) -> Prompt | None:
        if given is None:
            return None
        try:
            if type(given) is dict and given.keys() == {"prompt_id", "version"}:
                found = self.library.get(given["prompt_id"])
                if found is None or found.version != given["version"]:
                    raise Refused(409, "This prompt was changed. Choose it again.", field="prompt")
            elif type(given) is dict and given.keys() == {"text", "name"}:
                found = Prompt(secrets.token_hex(16), 1, given["name"], given["text"])
            else:
                raise Refused(400, NO_PROMPT, field="prompt")
        except PromptError as error:
            raise Refused(400, str(error), field="prompt") from None
        if not found.text.strip():
            raise Refused(400, "This prompt is empty.", field="prompt")
        if defuse_special_tokens(found.text)[1]:
            raise Refused(400, MARKERS, field="prompt")
        return found



    def size(self, given: dict) -> dict:
        if given.keys() != {"id"}:
            raise Refused(400, "Choose one run.")
        entry = self.find(given["id"])
        if entry.listed is None:
            return {"id": entry.id, "bytes": 0, "parts": {}, "stays": []}
        parts = {"run": 0, "computer": 0, "checkpoints": 0}
        for one in entry.members:
            found = self.removal.size(one)
            parts = {key: had + getattr(found, key) for key, had in parts.items()}
        return {
            "id": entry.id,
            "bytes": sum(parts.values()),
            "parts": parts,
            "stays": list(dict.fromkeys(x for one in entry.members for x in self._stays(one.folder))),
        }

    @staticmethod
    def _stays(folder: Path) -> list[str]:
        with suppress(LifeError, OSError, ValueError):
            placed, _ = backup.given(life_settings(folder, reach=False))
            if placed is not None and placed.folder.is_dir():
                return [STAY.format(drive=placed.folder.drive)]
        return []

    def _movable(self, entry: Entry, what: str) -> None:
        if why := self.row(entry)["cannot"].get(what):
            raise Refused(409, why, calm=True)

    def trash(self, body: dict, *, back: bool = False) -> dict:
        """At any time, whatever another run does. One that works is stopped first, once its owner has
        said so (`stop`: its id), and the open one is closed first. That goes on by itself
        (run_start), and the list says how far it is."""
        stop = None if back else body.get("stop")
        with self._turn, self.starting.still():
            entry = self._asked({k: v for k, v in body.items() if back or k != "stop"})
            self._movable(entry, "restore" if back else "trash")
            works = not back and self.at_work(entry)
            if works and stop != entry.id:
                raise Refused(
                    409, self.first_words([entry]), stops=self.stopped_first([entry])
                )
            if works or not back and entry.id == self.current():
                self.starting.begin_trash(entry, stop=works)
            else:
                self._move(entry, back)
                self.starting.forget(entry)
        return self.listing()

    def into_trash(self, key: str) -> None:
        """A run that was stopped and closed for it, by the name and the note it has now."""
        with self._turn:
            if not (entry := self.find(key)).trashed:
                self._move(entry, False)

    def _move(self, entry: Entry, back: bool) -> None:
        if entry.listed is None:
            draft = entry.kept.draft
            self.drafts.trash(draft.draft_id, draft.version, None if back else time.time())
            return
        run, pair, sure = entry.listed.run, entry.pair, lambda: True
        if pair:
            move = partial(self.registry.move_pair, pair.pair_id, pair.revision)
        else:
            move = partial(self.registry.move, run.run_id, run.revision)
        self._soon(lambda: move(not back, authorize=sure))

    def _soon(self, change: Callable[[], None]) -> None:
        """While the page changes over to another run, the saving of the one it leaves holds the list."""
        until = time.monotonic() + MOVE_SECONDS
        while True:
            try:
                return change()
            except SelectionUnavailable:
                if not self.starting.working or time.monotonic() > until:
                    raise
                time.sleep(0.2)

    def delete(self, body: dict) -> dict:
        """For good. What is under way with another run goes on: its files go when that is over."""
        with self._turn, self.starting.still():
            entry = self._asked(body, "name")
            if body["name"] != entry.name:
                raise Refused(409, CHANGED)
            self._movable(entry, "delete")
            if entry.listed is None:
                self.drafts.remove(entry.kept.draft.draft_id, entry.kept.draft.version)
                return self.listing()
            if entry.before:
                self._quiet()
                self.settle(entry)
                entry = self.find(entry.id)
                if entry.before:
                    raise Refused(409, STILL_GOING)
            for one in entry.members:
                if why := self.removal.refusal(one):
                    raise Refused(409, why)
            if not entry.deleting:
                self._soon(lambda: self.discard(entry.listed))

        def later():

            self.starting.wait()
            self._finish(entry.id)

        threading.Thread(target=later, daemon=True).start()
        return self.listing()

    def discard(self, one: Listed) -> None:
        """Both, of two that belong together."""
        self.removal.begin(one)

    def _finish(self, *keys: str) -> None:
        """Also what belongs to one of these as the other of two."""
        with self._tidying:
            for one in self.registry.listed():
                if one.deleting and (_ids([one]) | set(one.pair.runs if one.pair else ())) & set(keys):
                    with suppress(RemovalError, SelectionError):
                        self.removal.go_on(one)

    def tidy(self, say: Callable[[str], None]) -> None:
        """Now and then, out of the way of every request: what was broken off goes on, and what lay
        in the trash for a week goes."""
        now = time.monotonic()
        if now - self._tidied < TIDY_SECONDS or (self.starting and self.starting.working):
            return
        self._tidied = now

        def work():
            with suppress(Exception):
                self.replaced()
            with self._tidying, suppress(Exception):
                self.removal.tidy(time.time(), say)
                self.library.tidy(time.time())

        threading.Thread(target=work, daemon=True).start()



    def _template(self, key) -> Kept:
        for one in self.drafts.kept(TEMPLATE):
            if one.draft.draft_id == key:
                return one
        raise Refused(404, "This template is not there any more.")

    def templates(self) -> dict:
        models, rows = self.models(), []
        for one in self.drafts.kept(TEMPLATE):
            draft = one.draft
            row = models.get(draft.model_id)
            rows.append(
                {
                    "id": draft.draft_id,
                    "name": draft.values.name,
                    "revision": f"{draft.version}-{_digest(draft.values.name)}",
                    "model": row and {"id": row["id"], "name": row["name"]},
                    "own_computer": draft.values.machine,
                    "models": 2 if draft.values.two else 1,
                }
            )
        return {"templates": rows, "unread": UNREAD_ROWS if self.drafts.unread(TEMPLATE) else ""}

    def change_template(self, path: str, body: dict) -> dict:
        with self._turn:
            what = path.rpartition("/")[2]
            if what == "save":
                self._save_template(body)
                return self.templates()
            fields = {"id", "revision"} | ({"name"} if what == "rename" else set())
            if body.keys() != fields:
                raise Refused(400, "Unexpected fields.")
            draft = self._template(body["id"]).draft
            if body["revision"] != f"{draft.version}-{_digest(draft.values.name)}":
                raise Refused(409, "This template was changed meanwhile. Look at it again.")
            if what == "delete":
                self.drafts.remove(draft.draft_id, draft.version)
            else:
                _single("name", body["name"])
                name = self._free_template(body["name"], draft.draft_id)
                self.drafts.rename(draft.draft_id, draft.version, name)
            return self.templates()

    def _free_template(self, name: str, but: str = "") -> str:
        kept = self.drafts.kept(TEMPLATE)
        return free_name(name, [(x.draft.values.name,) for x in kept if x.draft.draft_id != but])

    def _save_template(self, body: dict) -> None:
        if body.keys() != {"name", "like"}:
            raise Refused(400, "Unexpected fields.")
        _single("name", body["name"])
        plan = _unnamed(self.fresh(self.plan(self.find(body["like"]))))
        values = replace(plan.values, name=self._free_template(body["name"]), description="")
        self.drafts.put(values, plan.opening, role=TEMPLATE, **plan.choices())


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _unnamed(plan: Plan) -> Plan:
    """For a copy or a template: that there are two stays, their names do not."""
    two = plan.values.two
    return replace(plan, values=replace(plan.values, two=two and Two(together=two.together)))


def _one_or_two(value) -> None:
    if type(value) is not int or value not in (1, 2):
        raise DraftError(ONE_OR_TWO)


def _name_or_none(value) -> None:
    Two(value.strip() if type(value) is str else value)


_CHECKS = {
    "models": _one_or_two,
    "first_name": _name_or_none,
    "second_name": _name_or_none,
    "together": lambda x: Two(together=x),
    "name": lambda x: DraftValues(x),
    "note": lambda x: DraftValues("x", x),
    "longest_pause": lambda x: DraftValues("x", "", x),
    "own_computer": lambda x: DraftValues("x", machine=x),
    "communication": lambda x: DraftValues("x", communication=x, machine=True),
    "context_hidden": lambda x: DraftValues("x", context_hidden=x),
    "end_early": lambda x: DraftValues("x", end_early=x),
    "internet": lambda x: DraftValues("x", internet=x),
}


def _too_much(size: MachineProfile, name: str, two: bool = False) -> str:
    """Why this PC cannot give a run's own computer that much, or the computers of two models
    (processors can be shared, memory cannot). Empty: it can, or cannot be read."""
    here = startwindow.this_pc()
    if two and name == "memory_mb":
        wanted, most = 2 * size.memory_mb, here["memory_mb"]
        return LITTLE_FOR_TWO.format(wanted, most) if most is not None and wanted > most else ""
    if name == "processors":
        words, wanted, most = FEW_CPUS, size.cpus, here["cpus"]
    else:
        words, wanted, most = LITTLE_MEMORY, size.memory_mb, here["memory_mb"]
    return words.format(wanted, most) if most is not None and wanted > most else ""


def _single(key: str, value) -> None:
    """What can be said of one setting alone, so that the page can say it beside the field."""
    try:
        if check := _CHECKS.get(key):
            check(value)
    except DraftError as error:
        raise Refused(400, str(error), field=key) from None


def startable(server) -> None:
    """Before the open run is started by its own Start, from any page. WindowError: it has to go
    another way, because its settings were chosen anew, or a start is under way."""
    runs = server.runs
    if runs is None:
        return
    if server.life.no_run:
        raise WindowError(NONE_OPEN, calm=True)
    if runs.starting.working:
        raise WindowError(BUSY, calm=True)
    entries = runs.entries()
    (entry,) = (one for one in entries if one.id == runs.current(entries))
    if entry.kept or entry.unread or entry.before and not entry.started:
        raise WindowError(
            "The settings of this run were changed. Start it from the list of runs.", calm=True
        )
