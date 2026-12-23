"""The runs of the installed application for its owner: one list, the settings of each with what can
be changed when, templates, the trash. Every answer about a run is made from what lies on the disk.

A run that was not started is a draft (harness/run_draft.py), or it is prepared in its folder
already, as the first run is after setup. The settings chosen anew for a prepared one are a draft
that stands for it: made into a run in its place when it is started (ui/run_start.py), so nothing
is ever half changed. After the first start a run's own settings file is the only place.

Nothing here starts, stops or shows a run, and nothing depends on which device asks."""

import hashlib
import json
import secrets
import shutil
import sqlite3
import threading
import time
import tomllib
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass, replace
from pathlib import Path

from harness import backup, describe, internet_switch, power, run_disks, startwindow
from harness.config import Settings
from harness.control import held_retry
from harness.life_folder import LIFE_FILE, LifeError, end_mark, harness_running, life_settings
from harness.live import LIVE_FILE
from harness.machine_profile import MAX_CPUS, MAX_MEMORY_MB, MIN_CPUS, MIN_MEMORY_MB, MachineProfile
from harness.machine_settings import MachineSettingsError, change_begun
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
    _portable_tools,
    usual_communication,
)
from harness.run_options import OptionError, RunOptions
from harness.run_prepare import LimitsRefused, _prepared_id, untouched
from harness.run_removal import Removal, RemovalError
from harness.run_selection import Listed, SelectionConflict, SelectionError, model_of
from harness.tool_policy import ToolPolicy
from harness.trash import TRASH_SECONDS
from harness.world.clean import defuse_special_tokens

from . import run_drafts
from .db import connect_read_only
from .life import WindowError

ROUTE = "/api/runs"
ONE, SIZE, START = ROUTE + "/one", ROUTE + "/size", ROUTE + "/start"
SAVE, TRASH, RESTORE = ROUTE + "/save", ROUTE + "/trash", ROUTE + "/restore"
DELETE = ROUTE + "/delete"
TEMPLATES = "/api/templates"
TEMPLATE_WRITES = tuple(f"{TEMPLATES}/{what}" for what in ("save", "rename", "delete"))
READS = (ROUTE, ONE, SIZE, START, TEMPLATES)
WRITES = (SAVE, START, TRASH, RESTORE, DELETE, *TEMPLATE_WRITES)
BODY_LIMIT = 512 * 1024
TIDY_SECONDS = 3600.0

ALWAYS, STOPPED, BEFORE = "always", "stopped", "before start"
WHEN = {
    "name": ALWAYS,
    "note": ALWAYS,
    "longest_pause": ALWAYS,
    "internet": ALWAYS,
    "processors": STOPPED,
    "memory_mb": STOPPED,
    "prompt": BEFORE,
    "model": BEFORE,
    "own_computer": BEFORE,
    "communication": BEFORE,
    "context_hidden": BEFORE,
    "end_early": BEFORE,
    "options": BEFORE,
    "tools": BEFORE,
}
_SIZE = ("processors", "memory_mb")

CHANGED = "This run was changed meanwhile. Look at it again."
GONE = "This run is not in the list any more."
FIXED = "Fixed since the first start. Copy makes a new run with the same settings."
WHILE_STOPPED = "Only while this run and its computer are stopped."
NOT_SWITCHED = "The internet of this run could not be switched. Nothing was changed. Try again."
NO_COMPUTER = "Only a run with its own computer has these."
NEXT_CONTEXT = "Counts from the next context of this run on."
OPEN_RUN = "This is the open run. Open another one first."
WORKING = "This run is working. Stop it first."
WORKS_ALREADY = "This run is working already."
BUSY = "A run is being started. Try again when that is done."
STILL_GOING = "Something of this run is still being taken away. Try again in a moment."
IN_TRASH = "This run is in the trash. Take it out first."
DELETING = "This run is being deleted."
NO_MODEL = "No model is chosen. Choose one."
MODEL_GONE = "The model of this run is not in the list any more. Choose another one."
MODELS_UNREAD = "The list of models on this PC could not be read."
NO_PROMPT = "No prompt is chosen. Choose one."
FILE_GONE = "A file of the model or of its engine is missing on this PC."
FEW_CPUS = "This PC has too few processors for this choice. One is always kept free."
SIZE_RANGE = (
    f"Choose {MIN_CPUS} to {MAX_CPUS} processors and {MIN_MEMORY_MB:,} to {MAX_MEMORY_MB:,} MB."
)
NO_ROOM = "There is not enough free space for the computer of another run."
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
    "pc_in_use": "The PC switch is on: it does not think now.",
    "model_down": "It waits for the model.",
    "machine_down": "It waits for its computer.",
    "unknown": "What it does is not confirmed.",
    "crashed": "It ended without stopping cleanly.",
    "emergency_stopped": "It was ended by the emergency stop.",
}
HALTED = "The program stopped this run itself. Alerts says why, and there it can be allowed again."
ENDED = "The model ended this run itself. It cannot be started again."
ELSEWHERE = "It works, although another run is open."


class Refused(Exception):
    """An answer that changes nothing: its status, the words for the owner, and what else the page
    can use of it."""

    def __init__(self, status: int, words: str, **more):
        super().__init__(words)
        self.status, self.answer = status, {"error": words, **more}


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
        stamp = None
        if self.listed:
            with suppress(OSError):
                info = (self.listed.folder / LIFE_FILE).stat()
                stamp = info.st_mtime_ns, info.st_size
        said = repr((self.listed, self.kept, stamp))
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

    def preparer(self):
        machine = self.application.machine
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
        keys = {one.run.run_id for one in listed}
        unread = self.drafts.unread_for()
        plans = [one for one in kept if _prepared_id(one.draft) not in keys]
        after = {one.stands_for: _prepared_id(one.draft) for one in kept if one.stands_for}
        standing = {one.stands_for: one for one in plans if one.stands_for}

        before = {}
        for one in listed:
            made = after.get(one.run.run_id)
            if made in keys and not self._has_begun(one):
                before[made] = one
        replaced = {one.run.run_id for one in before.values()}
        found = []
        for one in listed:
            if one.run.run_id in replaced:
                continue
            started, earlier, key = self._has_begun(one), [], one.run.run_id
            while key in before:
                earlier.append(before.pop(key))
                key = earlier[-1].run.run_id
            stands = None if started else standing.get(one.run.run_id)
            lost = stands is None and not started and one.run.run_id in unread
            found.append(Entry(one, stands, started, tuple(earlier), lost))

        own = [one for one in plans if not one.stands_for and _prepared_id(one.draft) not in after]
        return [Entry(None, one, False) for one in own] + found

    def find(self, key) -> Entry:
        """Also by the id a run had before its first start."""
        entries = self.entries()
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
            if key in {one.run.run_id for one in entry.before}:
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
            folder, before = entry.listed.folder, [one.folder for one in entry.before[::-1]]
            internet_switch.take_over(folder, before, self._machine(folder))

    @staticmethod
    def _machine(folder: Path) -> Path:
        """The folder of the computer that a run's own settings name."""
        return power.VmPaths.for_life(life_settings(folder, reach=False)).root

    def goes_on(self, key: str, entry: Entry) -> None:
        """The run just made in place of this entry's goes on with the switchings of its internet."""
        folder = self.registry.folders()[key][1]
        if self._has_computer(entry) and _profile(folder).get("world") == "vm":
            internet_switch.follow(folder, entry.listed.folder)

    def _internet(self, entry: Entry) -> bool:
        """Of a run whose folder has a computer."""
        before = () if entry.started else entry.before
        return internet_switch.stands_of([one.folder for one in (*before[::-1], entry.listed)])

    def _replaced(self) -> None:
        """What a change that was broken off has left."""
        current = self.registry.current().run_id
        for entry in self.entries():
            if entry.before and current not in {one.run.run_id for one in entry.before}:
                self.settle(entry)

    def read(self, path: str, given: dict) -> dict | None:
        if path == ONE:
            return self.one(given)
        if path == SIZE:
            return self.size(given)
        if given:
            raise Refused(400, "Unexpected parameters.")
        if path == START:
            return self.starting.progress()
        return self.templates() if path == TEMPLATES else self.listing()

    def write(self, path: str, body: dict) -> dict:
        if path == RESTORE:
            return self.trash(body, back=True)
        if path in TEMPLATE_WRITES:
            return self.change_template(path, body)
        done = {SAVE: self.save, START: self.starting.begin, TRASH: self.trash, DELETE: self.delete}
        return done[path](body)



    def listing(self) -> dict:
        now, entries = time.time(), self.entries()
        current = self.current(entries)
        models = self.models()
        rows = [self.row(entry, current, models) for entry in entries]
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

    def row(self, entry: Entry, current: str | None = None, models: dict | None = None) -> dict:
        current = current or self.current()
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
        out["state"], out["note"], changed = self._state(entry, shown)
        if entry.trashed:
            since = entry.trashed_at
            out["trash"] = {
                "since": since,
                "until": None if since is None else since + TRASH_SECONDS,
                "deleting": entry.deleting,
                "problem": entry.listed.problem if entry.listed else "",
            }
        out["cannot"] = self._cannot(entry, out, changed)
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
        if entry.started:
            with suppress(OSError):
                used = (folder / "data" / "life.db").stat().st_mtime
        updated = live.get("updated")
        if type(updated) in (int, float):
            used = max(used or 0, updated)
        return {
            "model": {"id": key, "name": name} if name else None,
            "context_tokens": _whole(given),
            "context_used": _whole(live.get("context_tokens")),
            "last_used": used,
            "own_computer": machine,
        }

    def _state(self, entry: Entry, shown: bool) -> tuple[str, str, str]:
        """(the state, the sentence that belongs under it, why the run cannot be used at all)."""
        if shown:
            return (*self._open_state(entry), "")
        if entry.listed is None:
            return "not started", "", ""
        folder = entry.listed.folder
        if harness_running(folder / "data" / "harness.lock"):
            return "running", ELSEWHERE, ""
        if not entry.trashed and (why := self.registry.changed(entry.id)):
            return "needs attention", why, why
        if not entry.started:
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

    def _cannot(self, entry: Entry, row: dict, changed: str) -> dict:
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
        elif works:
            out["start"] = WORKS_ALREADY
        elif row["note"] in (ENDED, HALTED):
            out["start"] = row["note"]
        if row["open"]:
            out |= dict.fromkeys(("trash", "delete"), OPEN_RUN)
        elif works:
            out |= dict.fromkeys(("trash", "delete"), WORKING)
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
            return self.fresh(self._kept(self._template(given["template"])))
        if "like" in given:
            entry = self.find(given["like"])
            if entry.trashed:
                raise Refused(409, IN_TRASH)
            return self.fresh(self.plan(entry))
        return self.standard()

    def _size_of(self, plan: Plan) -> MachineProfile | None:
        given = self.application.machine._more.get("machine_profile")
        standard = MachineProfile.from_table(given) if given else None
        return plan.values.size or standard

    def problems(self, plan: Plan) -> list[str]:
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
            found.append(self.application.machine.problem())
            size, cpus = self._size_of(plan), startwindow._available_cpus()
            if size and type(cpus) is int and cpus <= size.cpus:
                found.append(FEW_CPUS)
        return [words for words in dict.fromkeys(found) if words]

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

    def no_room(self) -> str:
        """For the disk of one more run."""
        root = self.application.machine.root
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
        works = self.works(but=entry.id if entry else None)
        return {
            "run": row,
            "revision": row and row["revision"],
            "settings": self._settings(entry, row, plan),
            "problems": [] if started else self.problems(plan),
            "stops": {"id": works.id, "name": works.name} if works else None,
        }

    def _names(self, entry: Entry) -> dict:
        given = {"name": entry.name, "note": entry.listed.run.description}
        return {
            k: {"value": v, "when": ALWAYS, "editable": True, "why": ""} for k, v in given.items()
        }

    def _settings(self, entry: Entry | None, row: dict | None, plan: Plan) -> dict:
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
        if started and not _profile(entry.listed.folder).get(CONTEXTS_UNSAID):


            given["context_hidden"]["value"] = False
            del given["end_early"]
        if values.machine:
            given["internet"] = {"value": values.internet}
        if values.machine and size:
            cpus = startwindow._available_cpus()
            most = max(MIN_CPUS, min(MAX_CPUS, cpus - 1)) if type(cpus) is int else MAX_CPUS
            given["processors"] = {"value": size.cpus, "least": MIN_CPUS, "most": most}
            memory = {"value": size.memory_mb, "least": MIN_MEMORY_MB, "most": MAX_MEMORY_MB}
            given["memory_mb"] = memory
        if not started and plan.model[0]:
            with suppress(DraftError, ValueError):
                seen = self.preparer().check(plan.draft())
                given["options"] |= {"schema": seen["schema"], "preview": seen["preview"]}
                rules = dict(plan.policy.rules)
                given["tools"]["value"] = {k: rules.get(k, "allow") for k in seen["tools"]}
        stopped = row is None or row["state"] in ("stopped", "not started", "needs attention")
        for name, setting in given.items():
            when, why = WHEN[name], ""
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



    def works(self, but: str | None = None) -> Entry | None:
        """The run other than `but` that has to be stopped before one is started: it works, or its
        computer is still on."""
        entries = [one for one in self.entries() if one.listed and one.id != but]
        for entry in entries:
            if harness_running(entry.listed.folder / "data" / "harness.lock"):
                return entry
        machine = self.application.machine
        if machine.root is None or not run_disks.separate(machine.root):
            return None
        owner = None
        with suppress(run_disks.DiskError):
            owner = run_disks.owner(machine.root)
        for entry in entries:
            if owner and startwindow._same_folder(str(owner), entry.listed.folder):
                vm = power.VmPaths.at(machine.root)
                return entry if run_disks.in_use(vm, entry.listed.folder) else None
        return None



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
        if type(settings) is not dict or settings.keys() - WHEN.keys():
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
        rest = {k: v for k, v in settings.items() if k not in ("name", "note")}
        for key, value in settings.items():
            _single(key, value)
        if entry.started and (fixed := [key for key in rest if WHEN[key] == BEFORE]):
            raise Refused(409, FIXED, field=fixed[0])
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
        elif rest or entry.listed is None:
            plan = self._changed(self.fresh(self.plan(entry)), settings)
            plan = replace(plan, values=replace(plan.values, name=name))
            kept = entry.kept and entry.kept.draft
            place = {"draft_id": kept.draft_id, "version": kept.version} if kept else {}
            if entry.listed and not kept:
                place["stands_for"] = entry.id
            self._put(plan, **place)
        if entry.listed and settings.keys() & {"name", "note"}:
            run = entry.listed.run
            note = settings.get("note", run.description)
            try:
                self.registry.edit(run.run_id, run.revision, name, note)
            except SelectionConflict:
                raise Refused(409, CHANGED) from None
        if internet:
            self._switch(entry, True)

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
        folder, size = entry.listed.folder, None
        if settings.keys() & set(_SIZE):
            plan = self.plan(entry)
            if not plan.values.machine or self._size_of(plan) is None:
                raise Refused(409, FIXED, field="processors")
            size = self._size(self._size_of(plan), settings)
        try:
            change_begun(
                folder,
                record=lambda raw: self.saving(folder, raw),
                pause=settings.get("longest_pause"),
                size=size,
                machine=self.application.machine.root,
            )
        except MachineSettingsError as error:
            raise Refused(409, str(error)) from None

    def _switch(self, entry: Entry, on: bool) -> None:
        """At once, whatever the run does now, as the switch on its own page (ui/internet.py): on the
        computer that its own settings name, wherever this program's place file says one is. Off is
        taken only when it is certain."""
        if not self._has_computer(entry):
            raise Refused(409, NO_COMPUTER, field="internet")
        folder = entry.listed.folder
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
        page = self.page
        if page.life.folder == folder:
            return self.saving_shown(page, raw)
        return self.registry.saving_settings(folder, raw)

    saving_shown: Callable

    @staticmethod
    def _size(size: MachineProfile, settings: dict) -> MachineProfile:
        cpus = settings.get("processors", size.cpus)
        memory = settings.get("memory_mb", size.memory_mb)
        field = "processors" if "processors" in settings else "memory_mb"
        try:
            made = MachineProfile(cpus, memory)
        except ValueError:
            raise Refused(400, SIZE_RANGE, field=field) from None
        there = startwindow._available_cpus()
        if "processors" in settings and type(there) is int and there <= made.cpus:
            raise Refused(400, FEW_CPUS, field="processors")
        return made

    def _changed(self, plan: Plan, settings: dict) -> Plan:
        """The plan with these settings. What a choice makes impossible goes with it."""
        for key, value in settings.items():
            _single(key, value)
        values, size = plan.values, plan.values.size
        machine = settings.get("own_computer", values.machine)
        if machine and not values.machine and (why := self.application.machine.problem()):
            raise Refused(409, why, field="own_computer")
        if settings.keys() & set(_SIZE):
            standard = self._size_of(plan)
            if not machine or standard is None:
                raise Refused(400, NO_COMPUTER, field="processors")
            size = self._size(standard, settings)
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
            raise Refused(
                409, "The list of models was changed. Choose the model again.", field="model"
            )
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
        found = self.removal.size(entry.listed)
        parts = {"run": found.run, "computer": found.computer, "checkpoints": found.checkpoints}
        return {
            "id": entry.id,
            "bytes": sum(parts.values()),
            "parts": parts,
            "stays": self._stays(entry.listed.folder),
        }

    @staticmethod
    def _stays(folder: Path) -> list[str]:
        with suppress(LifeError, OSError, ValueError):
            placed, _ = backup.given(life_settings(folder, reach=False))
            if placed is not None and placed.folder.is_dir():
                return [STAY.format(drive=placed.folder.drive)]
        return []

    def _movable(self, entry: Entry, what: str) -> None:
        self._quiet()
        if why := self.row(entry)["cannot"].get(what):
            raise Refused(409, why)

    def trash(self, body: dict, *, back: bool = False) -> dict:
        with self._turn:
            entry = self._asked(body)
            self._movable(entry, "restore" if back else "trash")
            if entry.listed:
                run = entry.listed.run
                self.registry.move(run.run_id, run.revision, not back, authorize=lambda: True)
            else:
                draft = entry.kept.draft
                when = None if back else time.time()
                self.drafts.trash(draft.draft_id, draft.version, when)
        return self.listing()

    def delete(self, body: dict) -> dict:
        with self._turn:
            entry = self._asked(body, "name")
            if body["name"] != entry.name:
                raise Refused(409, CHANGED)
            self._movable(entry, "delete")
            if entry.listed is None:
                self.drafts.remove(entry.kept.draft.draft_id, entry.kept.draft.version)
                return self.listing()
            if entry.before:
                self.settle(entry)
                entry = self.find(entry.id)
                if entry.before:
                    raise Refused(409, STILL_GOING)
            if why := self.removal.refusal(entry.listed):
                raise Refused(409, why)
            if not entry.deleting:
                self.discard(entry.listed)
        threading.Thread(target=self._finish, args=(entry.id,), daemon=True).start()
        return self.listing()

    def discard(self, one: Listed) -> None:
        run = one.run
        self.registry.begin_deletion(run.run_id, run.revision, authorize=lambda: True)

    def _finish(self, key: str) -> None:
        with self._tidying, suppress(RemovalError, SelectionError):
            for one in self.registry.listed():
                if one.run.run_id == key and one.deleting:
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
                self._replaced()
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
        plan = self.fresh(self.plan(self.find(body["like"])))
        values = replace(plan.values, name=self._free_template(body["name"]), description="")
        self.drafts.put(values, plan.opening, role=TEMPLATE, **plan.choices())


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


_CHECKS = {
    "name": lambda x: DraftValues(x),
    "note": lambda x: DraftValues("x", x),
    "longest_pause": lambda x: DraftValues("x", "", x),
    "own_computer": lambda x: DraftValues("x", machine=x),
    "communication": lambda x: DraftValues("x", communication=x, machine=True),
    "context_hidden": lambda x: DraftValues("x", context_hidden=x),
    "end_early": lambda x: DraftValues("x", end_early=x),
    "internet": lambda x: DraftValues("x", internet=x),
}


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
    if runs.starting.working:
        raise WindowError(BUSY)
    entries = runs.entries()
    (entry,) = (one for one in entries if one.id == runs.current(entries))
    if entry.kept or entry.unread or entry.before and not entry.started:
        raise WindowError("The settings of this run were changed. Start it from the list of runs.")
