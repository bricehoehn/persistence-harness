"""One request starts a run: a new one, one that was never started, or one that was stopped.

What has to be done is done in order by itself: the choices are checked, the run is made and put
into the list, the run that works is stopped with its computer, the page changes over and saves the
old one, the new one starts. Each step first looks on the disk whether it is done already, so after
a break the same request goes on from there and nothing is done twice. Whatever fails, the old run
can go on and the new one stands in the list.

The page of a run ends when the page changes over, so this lives beside the pages (ui/managed.py),
in a thread of its own. A stop of any kind that was asked for since the request, here or outside
this program, ends it before the next step, and at the last one the start itself sees it.

The same way a run that works, or is the open one, goes into the trash: it is stopped, the page lets
go of it and shows no run (harness/no_run.py), and then the registry puts it there.

One of these is under way at a time, and it holds the runs it is about (`held`): the one that is
made and started, the one that is stopped for it, and the one the page is leaving. What would move
or delete one of them waits until it is over, because its folder, its draft or its archive is in use
until then. Every other run is free meanwhile. Whoever moves a run does it under `still`, where
nothing new can begin."""

import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from hashlib import sha256
from pathlib import Path

from harness import no_run, power
from harness.control import Control
from harness.life_folder import harness_running
from harness.peers import PeerError, Peers
from harness.run_disks import DiskError
from harness.run_draft import DraftError, RunDraft
from harness.run_prepare import PublishedRunError, _prepared_id, _prepared_ids
from harness.run_removal import RemovalError
from harness.run_selection import SelectionError

from .life import WAS_STOPPED, YOU_STOPPED, Life, WindowError, stops_asked
from .run_host import ActivationError
from .runs import (
    BUSY,
    CHANGED,
    IN_TRASH,
    OPEN_ALREADY,
    Entry,
    Plan,
    Refused,
    Runs,
    member_names,
    those,
)

STOP_SECONDS = 900.0
END_SECONDS = 60.0
LOOK_SECONDS = 0.5
CHANGE_TRIES = 3
CHECK, MAKE, STOP, CHANGE, START = "check", "make", "stop", "change", "start"
TRASH = "trash"
STARTS = "This run is being started."
MOVES = "This run is being moved to Trash."
_STARTS, _MOVES = "{} is being started.", "{} is being moved to Trash."
_FOR = "This run is stopped and saved, because {} is being started."
_TRY = "Press Start again. What is done already is not done again."
_ENGINE = "To change something, press Stop first."


class Failed(Exception):
    """`calm`: nothing broke, there is only something to do first. `do`: what to press, where the
    words do not say it. `details`: what the start, or an engine that did not start, wrote."""

    def __init__(self, words: str, do: str = _TRY, *, calm: bool = False, details: str = ""):
        super().__init__(words)
        self.do, self.calm, self.details = do, calm, details


class CalledOff(Exception):
    """A stop was asked for. No fault, and never shown as one."""


@dataclass
class _Job:
    """One start as the page is told of it. Written by its own thread only."""

    id: str
    name: str
    steps: dict[str, str]
    at: str = CHECK
    state: str = "working"
    problem: dict | None = None
    changed: bool = False
    since: float = field(default_factory=time.time)
    what: str = START
    holds: dict[str, str] = field(default_factory=dict)

    def told(self) -> dict:
        names = list(self.steps)
        now = names.index(self.at)
        done = self.state == "done"
        states = [
            "done" if done or i < now else "now" if i == now else "waits" for i in range(len(names))
        ]
        return {
            "id": self.id,
            "name": self.name,
            "state": self.state,
            "steps": [
                {"step": step, "words": self.steps[step], "state": state}
                for step, state in zip(names, states, strict=True)
            ],
            "problem": self.problem,
            "what": self.what,
            "switched": self.changed,
            "since": self.since,
        }


def _marks(runs: Runs) -> set:
    """The emergency stops in force, each as it was written: also one from outside this program."""
    found = []
    folders = [one.folder for one in runs.registry.listed()]
    for folder in (*folders, runs.prepared / no_run.FOLDER):
        if (mark := Control(folder / "data" / "control").emergency_mark()) is not None:
            found.append((folder.name, mark))
    for machine in runs.application.machine.all:
        with suppress(OSError):
            info = power.VmPaths.at(machine.root).mark.stat()
            found.append((machine.root.name, info.st_mtime_ns, info.st_size))
    return set(found)


class Starting:
    """One for the application's viewer. `life`(folder): a run that is not shown, to stop it.
    `retire`(page): ends the page of a run that was left, with the files it has open."""

    def __init__(self, runs: Runs, life: Callable[..., Life], retire: Callable):
        self._runs, self._life, self._retire = runs, life, retire
        self._turn = threading.Lock()
        self._job: _Job | None = None
        self._thread: threading.Thread | None = None
        self._called_off = False
        self._seen: tuple[int, set] | None = None

    @property
    def working(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def progress(self) -> dict | None:
        return self._job.told() if self._job else None

    def held(self) -> dict[str, str]:
        """The runs that what is under way is about, by the id each has now, and why it waits."""
        job, found = self._job, {}
        if job is not None and self.working:
            for key, words in job.holds.items():
                with suppress(Refused, SelectionError, DraftError):
                    found[self._runs.find(key).id] = words
        return found

    def under_way(self) -> str:
        """In one sentence, for the runs it is not about."""
        return (_STARTS if self._job.what == START else _MOVES).format(self._job.name)

    @contextmanager
    def still(self):
        """Nothing begins while this is held."""
        with self._turn:
            yield

    def wait(self) -> None:
        """Until nothing is under way."""
        if thread := self._thread:
            thread.join()

    def forget(self, entry: Entry) -> None:
        """What came of an earlier try with this run is no news any more. The caller is `still`."""
        if not self.working and self._job and self._job.id == entry.id:
            self._job = None

    def call_off(self) -> None:
        """Before the next step. The program is being closed, or everything is to be stopped."""
        self._called_off = True

    def close(self, seconds: float) -> None:
        self.call_off()
        if self._thread:
            self._thread.join(seconds)



    def begin(self, body: dict) -> dict:
        fields = body.keys() - {"start"}
        fields -= {"beside"}
        if fields != {"id", "revision", "stop"} or type(body.get("start", True)) is not bool:
            raise Refused(400, "Unexpected fields.")
        runs, start = self._runs, body.get("start", True)
        with self._turn:
            if self.working:
                raise Refused(409, BUSY)
            entry = runs.find(body["id"])
            if entry.trashed:
                raise Refused(409, IN_TRASH)
            if body["revision"] != entry.revision:
                raise Refused(409, CHANGED)
            shown = entry.id == runs.registry.current().run_id
            if start and (why := runs.row(entry)["cannot"].get("start")):
                raise Refused(409, why)
            if not start and shown:
                raise Refused(409, OPEN_ALREADY)
            works, along = self._agreed(entry, body, start)
            job = _Job(entry.id, entry.name, self._steps(entry, works, along, start))

            going_on = {one.id for one in along}
            left = [runs.current()] if CHANGE in job.steps else []
            left = [key for key in left if key not in going_on] + [one.id for one in works]
            job.holds = dict.fromkeys(left, _FOR.format(entry.name)) | {entry.id: STARTS}

            self._seen = stops_asked(), _marks(runs)
            return self._begin(
                job,
                {
                    CHECK: lambda: self._check(entry),
                    MAKE: lambda: self._make(job, entry),
                    STOP: lambda: self._stop_all(works),
                    CHANGE: lambda: self._change(job, entry),
                    START: lambda: self._start(job, entry),
                },
            )

    def _agreed(self, entry: Entry, body: dict, start: bool) -> tuple[list[Entry], list[Entry]]:
        """(the runs that are stopped first, those that go on beside it), as the owner said it
        knowing which they are. One that can go on is stopped only when the owner wants it."""
        against, along = self._runs.beside(entry, start=start)
        asked = self._runs.asked_about(along)
        need, can = self._runs.stopped_first(against), those(asked)
        if asked and body["stop"] == those([*against, *asked])["id"]:
            return [*against, *asked], [one for one in along if one not in asked]
        agreed = not start or body.get("beside") == (can and can["id"])
        if body["stop"] == (need and need["id"]) and agreed or not (against or along):
            return against, along
        if not need and not start:
            return [], along
        if need:
            words = self._runs.first_words(against)
        else:
            words = f"{can['name']} {'work' if can.get('many') else 'works'} already."
        raise Refused(409, words, stops=need, beside=can)

    def begin_trash(self, entry: Entry, *, stop: bool) -> dict:
        """The caller is `still`, and has looked that the run may go. `stop`: it works, and its
        owner said that it may be stopped."""
        runs = self._runs
        if self.working:
            raise Refused(409, BUSY)
        steps = {STOP: f"Stopping {entry.name}"} if stop else {}
        if entry.id == runs.current():
            steps[CHANGE] = f"Saving and closing {entry.name}"
        job = _Job(entry.id, entry.name, steps | {TRASH: f"Moving {entry.name} to Trash"})
        job.at, job.what, job.holds = next(iter(job.steps)), TRASH, {entry.id: MOVES}
        self._seen = None
        do = {
            STOP: lambda: self._stop(entry),
            CHANGE: lambda: self._close(job),
            TRASH: lambda: runs.into_trash(entry.id),
        }
        return self._begin(job, do)

    def _begin(self, job: _Job, do: dict[str, Callable]) -> dict:
        self._called_off, self._job = False, job
        self._thread = threading.Thread(target=self._work, args=(job, do), daemon=True)
        self._thread.start()
        return job.told()

    def _steps(
        self, entry: Entry, works: list[Entry], along: list[Entry], start: bool
    ) -> dict[str, str]:
        """In their order. The disk for a new run's computer can only be made while no computer is
        on, so there the run that works is stopped first."""
        steps = {CHECK: "Checking the settings"}
        make = {MAKE: f"Making {entry.name}"} if entry.kept else {}
        at_work = self._runs.asked_about(works)
        does = "Stopping" if at_work else "Shutting down the computer of"
        stop = {STOP: f"{does} {those(at_work or works)['name']}"} if works else {}
        first = stop and make and entry.kept.draft.values.machine
        steps |= stop | make if first else make | stop
        current = self._runs.registry.current().run_id
        if current == no_run.KEY:
            steps[CHANGE] = f"Opening {entry.name}"
        elif entry.id != current and current in {one.id for one in along}:
            steps[CHANGE] = f"Changing to {entry.name}"
        elif entry.id != current or entry.kept or entry.before:
            steps[CHANGE] = f"Saving the open run and changing to {entry.name}"
        if start:
            steps[START] = f"Starting {entry.name}"
        return steps



    def _work(self, job: _Job, do: dict[str, Callable]) -> None:
        try:
            for step in job.steps:
                self._still()
                job.at = step
                do[step]()
            job.state = "done"
        except CalledOff:
            job.problem = {"words": self._by_whom(), "do": "", "calm": True}
            job.state = "stopped"
        except Failed as error:
            job.problem = {"words": str(error), "do": error.do, "calm": error.calm}
            if error.details:
                job.problem["details"] = error.details
            job.state = "failed"
        except Refused as error:
            again = "Change it, then press Start again." if job.what == START else ""
            job.problem = {"words": str(error), "do": again, "calm": error.calm}
            job.state = "failed"
        except Exception as error:
            self._runs.page.note_fault(error)
            again = _TRY if job.what == START else "Try again."
            job.problem = {"words": "This step could not be finished.", "do": again, "calm": False}
            job.state = "failed"

    def _wanted(self) -> bool:
        if self._called_off or self._seen is None:
            return not self._called_off
        asked, marks = self._seen

        return stops_asked() == asked and _marks(self._runs) <= marks

    def _still(self) -> None:
        if not self._wanted():
            raise CalledOff

    def _by_whom(self) -> str:
        here = self._called_off or self._seen and stops_asked() != self._seen[0]
        return YOU_STOPPED if here else WAS_STOPPED

    def _check(self, entry: Entry) -> None:
        runs = self._runs
        if entry.kept is None:
            changed = [runs.registry.changed(one.run.run_id) for one in entry.members]
            if why := next(filter(None, changed), ""):
                raise Failed(why, "Nothing was changed.")
            if why := runs.application.not_ready():
                raise Failed(why, "Try again when that is done.", calm=True)
            return
        plan = runs.fresh(runs.plan(entry))
        second = runs.on_second(entry)
        found = runs.problems(plan, second=second)
        two = plan.values.two is not None
        if plan.values.machine and not found and (why := runs.no_room(second=second, two=two)):
            found = [why]
        if found:
            raise Failed(" ".join(found), "Change it, then press Start again.", calm=True)

    def _make(self, job: _Job, entry: Entry) -> None:
        """The run in its folder and in the list. Looks first what an earlier try has left."""
        runs, draft = self._runs, entry.kept.draft
        plan = runs.fresh(runs.plan(entry))
        if plan != runs.plan(entry) or plan.values != draft.values:
            draft = runs._put(plan, draft_id=draft.draft_id, version=draft.version)
        left = any((runs.prepared / f"run-{key}").exists() for key in _prepared_ids(draft))
        second = runs.on_second(entry)
        with runs.removal.making:
            if not left:
                self._nothing_of(draft)
            try:
                job.id = self.made(entry.name, plan, draft, second=second)
            except Failed:
                if not left:
                    raise

                draft = runs._put(plan, draft_id=draft.draft_id, version=draft.version)
                job.id = self.made(entry.name, plan, draft, second=second)
            runs.goes_on(job.id, entry)

    def made(self, name: str, plan: Plan, draft: RunDraft, *, second: bool = False) -> str:
        """The id of the run made of this draft: in its folder, with its disk, and in the list, not
        started. `second`: its computer is this PC's second one. A run that does not come into the
        list leaves no folder and no disk. Of a draft for two models both runs are made, or none.
        The caller holds `Runs.removal.making`."""
        try:
            if draft.values.two:
                return self._made_two(name, plan, draft)
            return self._made(name, plan, draft, second)
        except Exception:
            self._nothing_of(draft)
            raise

    def _nothing_of(self, draft: RunDraft) -> None:

        for key in _prepared_ids(draft):
            with suppress(OSError, DiskError, RemovalError, RuntimeError, SelectionError, ValueError):
                self._runs.removal.unmade(key)

    def _made(self, name: str, plan: Plan, draft: RunDraft, second: bool) -> str:
        runs, key = self._runs, _prepared_id(draft)
        try:
            approval = self._prepared(plan, draft, key, runs.preparer(second=second))
            runs.registry.register_published(
                runs.prepared,
                key,
                name,
                kind="prepared",
                description=plan.values.description,
                approved_draft=draft,
                **approval,
            )
        except (DraftError, SelectionError) as error:
            raise Failed(str(error) or "The run could not be made.") from None
        return key

    def _made_two(self, name: str, plan: Plan, draft: RunDraft) -> str:
        """The second one has the second computer. The two are connected before they are in the list,
        so neither can start without the other being there."""
        runs, keys, approvals = self._runs, _prepared_ids(draft), []
        if keys[0] in runs.registry.folders():
            return keys[0]
        try:
            for second, key in enumerate(keys):
                self._still()
                preparer = runs.preparer(second=bool(second))
                preparer.second = bool(second)
                approvals.append(self._prepared(plan, draft, key, preparer))
            Peers().connect(*(runs.prepared / f"run-{key}" for key in keys))
            runs.registry.register_two(runs.prepared, name, draft, approvals)
        except (OSError, sqlite3.Error, PeerError):
            raise Failed("The two models could not be connected, so nothing was made.") from None
        except (DraftError, SelectionError) as error:
            raise Failed(str(error) or "The run could not be made.") from None
        return keys[0]

    def _prepared(self, plan: Plan, draft: RunDraft, key: str, preparer) -> dict:
        """The run in its folder, and what the registry is given to compare it with."""
        digest, runs = sha256(plan.opening.text.encode()).hexdigest(), self._runs
        if not (runs.prepared / f"run-{key}").exists():
            with suppress(PublishedRunError):
                preparer.prepare(
                    draft.draft_id, draft.version, opening_sha256=digest, **plan.choices()
                )
        return {
            "models": runs._catalog.current(),
            "approved_opening_sha256": digest,
            "approved_preparer": preparer,
        }

    def _stop_all(self, works: list[Entry]) -> None:
        for one in works:
            self._still()
            self._stop(one)

    def _stop(self, works: Entry) -> None:
        """The run's own stop, as its Stop button makes it, with its computer. Two are stopped at the
        same time, and what one of them says does not end the stop of the other."""
        names = member_names(works.pair) if works.pair else (works.name,)
        done = [
            partial(self._stop_one, one.folder, name)
            for one, name in zip(works.members, names, strict=True)
            if self._runs.folder_at_work(one.folder)
        ]
        self._side_by_side(done)

    @staticmethod
    def _side_by_side(work: list[Callable[[], None]]) -> None:
        """All of it, each in its own thread. The first fault is said once all have ended."""
        faults = [None] * len(work)

        def do(at):
            try:
                work[at]()
            except Exception as error:
                faults[at] = error

        threads = [threading.Thread(target=do, args=(at,), daemon=True) for at in range(len(work))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if fault := next(filter(None, faults), None):
            raise fault

    def _stop_one(self, folder: Path, name: str) -> None:
        page = self._runs.page.showing(folder)
        other = None if page else self._life(folder)
        life = page.life if other is None else other
        try:
            life.power_stop(machine=True, wait=0, for_start=True)
            until = time.monotonic() + STOP_SECONDS
            while not (said := life.power_stop_progress())["done"]:
                self._still()
                if time.monotonic() > until:
                    raise Failed(
                        f"{name} has not stopped yet.",
                        "Wait until it has, then try again.",
                    )
                time.sleep(LOOK_SECONDS)
        except WindowError as error:
            raise Failed(str(error), self._again()) from None
        finally:
            if other is not None:
                other.close()
        if not said["ok"] or harness_running(folder / "data" / "harness.lock"):
            raise Failed(
                f"{name} could not be stopped completely.",
                "Press Stop there, then try again.",
            )

        launch = (getattr(life, "_start", None) or (None,))[0] if other is None else None
        until = time.monotonic() + END_SECONDS
        while launch is not None and launch.poll() is None and time.monotonic() < until:
            self._still()
            time.sleep(LOOK_SECONDS)

    def _change(self, job: _Job, entry: Entry) -> None:
        """The page changes over to the run, which saves the one that was open. What stood for a
        prepared run takes its place, and that one goes: it never did anything."""
        runs = self._runs

        self._show(job.id, lambda: runs.same_internet(runs.find(job.id)))
        job.changed = True
        runs.settle(runs.find(job.id))

    def _close(self, job: _Job) -> None:
        """The page lets go of the open run, which is saved as at every change, and shows none."""
        self._show(self._runs.registry.no_run())
        job.changed = True
        self._runs.replaced()

    def _show(self, key: str, then: Callable[[], None] = lambda: None) -> None:
        runs = self._runs
        for left in reversed(range(CHANGE_TRIES)):
            current = runs.registry.current()
            if current.run_id == key:
                return
            host = runs._host()
            left_page = host.active
            try:
                host.activate(left_page, current.run_id, current.version, key)
            except ActivationError as error:
                self._still()
                if left == 0:
                    raise Failed(str(error), self._again()) from None
                time.sleep(LOOK_SECONDS)
            else:
                try:
                    then()
                finally:
                    with suppress(RuntimeError):
                        self._retire(left_page)

    def _again(self) -> str:
        return _TRY if self._job.what == START else "Move it to Trash again."

    def _start(self, job: _Job, entry: Entry) -> None:

        runs = self._runs
        entry = runs.find(job.id)
        job.holds = {entry.id: STARTS}
        # (another one can have been started since it was looked at)
        if new := those(runs.beside(entry)[0]):
            verb = "work" if new.get("many") else "works"
            raise Failed(f"{new['name']} {verb} now and cannot go on beside it.", calm=True)
        if entry.pair:
            return self._start_two(entry)
        life = runs.page.life
        return None if harness_running(life.s.lock_path) else self._launch(life)

    def _start_two(self, entry: Entry) -> None:
        """Each that does not work yet. One that starts is left alone, whatever the other does, and
        another Start then starts that one."""
        folders, names = [one.folder for one in entry.members], member_names(entry.pair)
        try:
            Peers().connect(*folders)
        except (OSError, sqlite3.Error, PeerError):
            raise Failed("The two models could not be connected, so neither was started.") from None
        why = [""] * 2

        def start(at):
            try:
                self._start_one(folders[at])
            except Failed as error:
                why[at] = error

        self._side_by_side([partial(start, at) for at in range(2)])
        if not any(why):
            return
        calm = all(error.calm for error in why if error)
        said = [error.details for error in why if error and error.details]
        details = "\n\n".join(dict.fromkeys(said))
        if all(why):
            same = str(why[0]) == str(why[1])
            words = str(why[0]) if same else f"{names[0]}: {why[0]} {names[1]}: {why[1]}"
            do = why[0].do if why[0].do == why[1].do else _TRY
            raise Failed(f"Neither of the two started. {words}", do, calm=calm, details=details)
        at = 0 if why[0] else 1
        again = f"Press Start again to start {names[at]}. " if why[at].do == _TRY else ""
        raise Failed(
            f"{names[1 - at]} works. {names[at]} did not start: {why[at]}",
            _ENGINE if why[at].do == _ENGINE else f"{again}{names[1 - at]} goes on.",
            calm=calm,
            details=details,
        )

    def _start_one(self, folder: Path) -> None:
        if harness_running(folder / "data" / "harness.lock"):
            return
        if page := self._runs.page.showing(folder):
            return self._launch(page.life)
        life = self._life(folder)
        try:
            self._launch(life)
        finally:
            life.close()

    def _launch(self, life: Life) -> None:
        try:
            life.power_start(wait=0, wanted=self._wanted)
        except WindowError as error:
            self._still()
            raise Failed(str(error), calm=bool(error.more.get("calm"))) from None
        while not (said := life.power_start_progress())["done"]:
            if self._called_off:
                raise CalledOff
            time.sleep(LOOK_SECONDS)
        if not said["ok"]:
            if said.get("called_off"):
                raise CalledOff
            words = said.get("plain") or "It is not confirmed that the run started."
            if said.get("engine"):
                raise Failed(words, _ENGINE, details="\n".join(said["lines"]))
            raise Failed(words, "" if said.get("says_do") else _TRY, details="\n".join(said["lines"]))
