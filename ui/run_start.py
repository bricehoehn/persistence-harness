"""One request starts a run: a new one, one that was never started, or one that was stopped.

What has to be done is done in order by itself: the choices are checked, the run is made and put
into the list, the run that works is stopped with its computer, the page changes over and saves the
old one, the new one starts. Each step first looks on the disk whether it is done already, so after
a break the same request goes on from there and nothing is done twice. Whatever fails, the old run
can go on and the new one stands in the list.

The page of a run ends when the page changes over, so this lives beside the pages (ui/managed.py),
in a thread of its own. A stop of any kind that was asked for since the request, here or outside
this program, ends it before the next step, and at the last one the start itself sees it."""

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from hashlib import sha256

from harness import power
from harness.control import Control
from harness.life_folder import harness_running
from harness.run_disks import DiskError
from harness.run_draft import DraftError, RunDraft
from harness.run_prepare import PublishedRunError, _prepared_id
from harness.run_removal import RemovalError
from harness.run_selection import SelectionError

from .life import Life, WindowError, stops_asked
from .run_host import ActivationError
from .runs import BUSY, CHANGED, IN_TRASH, Entry, Plan, Refused, Runs

STOP_SECONDS = 900.0
LOOK_SECONDS = 0.5
CHANGE_TRIES = 3
CHECK, MAKE, STOP, CHANGE, START = "check", "make", "stop", "change", "start"
_TRY = "Press Start again. What is done already is not done again."


class Failed(Exception):
    def __init__(self, words: str, do: str = _TRY):
        super().__init__(words)
        self.do = do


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
            "switched": self.changed,
            "since": self.since,
        }


def _marks(runs: Runs) -> tuple:
    """The emergency stops in force, each as it was written: also one from outside this program."""
    found = []
    for one in runs.registry.listed():
        control = Control(one.folder / "data" / "control")
        if (mark := control.emergency_mark()) is not None:
            found.append((one.run.run_id, mark))
    if root := runs.application.machine.root:
        with suppress(OSError):
            info = power.VmPaths.at(root).mark.stat()
            found.append((info.st_mtime_ns, info.st_size))
    return tuple(found)


class Starting:
    """One for the application's viewer. `life`(folder): a run that is not shown, to stop it.
    `retire`(page): ends the page of a run that was left, with the files it has open."""

    def __init__(self, runs: Runs, life: Callable[..., Life], retire: Callable):
        self._runs, self._life, self._retire = runs, life, retire
        self._turn = threading.Lock()
        self._job: _Job | None = None
        self._thread: threading.Thread | None = None
        self._called_off = False

    @property
    def working(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def progress(self) -> dict | None:
        return self._job.told() if self._job else None

    def call_off(self) -> None:
        """Before the next step. The program is being closed, or everything is to be stopped."""
        self._called_off = True

    def close(self, seconds: float) -> None:
        self.call_off()
        if self._thread:
            self._thread.join(seconds)



    def begin(self, body: dict) -> dict:
        fields = body.keys() - {"start"}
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
                raise Refused(409, "This run is open already.")
            works = runs.works(but=entry.id)
            if works and body["stop"] != works.id:
                stops = {"id": works.id, "name": works.name}
                raise Refused(409, f"{works.name} is stopped and saved first.", stops=stops)
            steps = self._steps(entry, works, start)
            self._called_off = False
            self._job = _Job(entry.id, entry.name, steps)

            seen = stops_asked(), _marks(runs)
            self._thread = threading.Thread(
                target=self._work, args=(self._job, entry, works, start, seen), daemon=True
            )
            self._thread.start()
            return self._job.told()

    def _steps(self, entry: Entry, works: Entry | None, start: bool) -> dict[str, str]:
        """In their order. The disk for a new run's computer can only be made while no computer is
        on, so there the run that works is stopped first."""
        steps = {CHECK: "Checking the settings"}
        make = {MAKE: f"Making {entry.name}"} if entry.kept else {}
        stop = {STOP: f"Stopping {works.name}"} if works else {}
        first = stop and make and entry.kept.draft.values.machine
        steps |= stop | make if first else make | stop
        if entry.id != self._runs.registry.current().run_id or entry.kept or entry.before:
            steps[CHANGE] = f"Saving the open run and changing to {entry.name}"
        if start:
            steps[START] = f"Starting {entry.name}"
        return steps



    def _work(self, job: _Job, entry: Entry, works, start: bool, seen: tuple) -> None:
        self._seen = seen
        try:
            do = {
                CHECK: lambda: self._check(entry),
                MAKE: lambda: self._make(job, entry),
                STOP: lambda: self._stop(works),
                CHANGE: lambda: self._change(job, entry),
                START: self._start,
            }
            for step in job.steps:
                self._still(step)
                job.at = step
                do[step]()
            job.state = "done"
        except Failed as error:
            job.problem = {"words": str(error), "do": error.do}
            job.state = "failed"
        except Refused as error:
            job.problem = {"words": str(error), "do": "Change it, then press Start again."}
            job.state = "failed"
        except Exception as error:
            self._runs.page.note_fault(error)
            job.problem = {"words": "This step could not be finished.", "do": _TRY}
            job.state = "failed"

    def _wanted(self) -> bool:
        return not self._called_off and (stops_asked(), _marks(self._runs)) == self._seen

    def _still(self, step: str) -> None:
        if not self._wanted():
            raise Failed(
                "A stop was asked for, so nothing more was started.",
                "Press Start if you still want it.",
            )

    def _check(self, entry: Entry) -> None:
        runs = self._runs
        if entry.kept is None:
            if why := runs.registry.changed(entry.id):
                raise Failed(why, "Nothing was changed.")
            if why := runs.application.not_ready():
                raise Failed(why, "Try again when that is done.")
            return
        plan = runs.fresh(runs.plan(entry))
        found = runs.problems(plan)
        if plan.values.machine and not found and (why := runs.no_room()):
            found = [why]
        if found:
            raise Failed(" ".join(found), "Change it, then press Start again.")

    def _make(self, job: _Job, entry: Entry) -> None:
        """The run in its folder and in the list. Looks first what an earlier try has left."""
        runs, draft = self._runs, entry.kept.draft
        plan = runs.fresh(runs.plan(entry))
        if plan != runs.plan(entry) or plan.values != draft.values:
            draft = runs._put(plan, draft_id=draft.draft_id, version=draft.version)
        left = (runs.prepared / f"run-{_prepared_id(draft)}").exists()
        with runs.removal.making:
            if not left:
                self._nothing_of(draft)
            try:
                job.id = self._made_or_nothing(entry, plan, draft)
            except Failed:
                if not left:
                    raise

                draft = runs._put(plan, draft_id=draft.draft_id, version=draft.version)
                job.id = self._made_or_nothing(entry, plan, draft)
            runs.goes_on(job.id, entry)

    def _made_or_nothing(self, entry: Entry, plan: Plan, draft: RunDraft) -> str:
        """A run that does not come into the list leaves no folder and no disk."""
        try:
            return self._made(entry, plan, draft)
        except Exception:
            self._nothing_of(draft)
            raise

    def _nothing_of(self, draft: RunDraft) -> None:

        with suppress(OSError, DiskError, RemovalError, RuntimeError, SelectionError, ValueError):
            self._runs.removal.unmade(_prepared_id(draft))

    def _made(self, entry: Entry, plan: Plan, draft: RunDraft) -> str:
        runs, key, preparer = self._runs, _prepared_id(draft), self._runs.preparer()
        digest = sha256(plan.opening.text.encode()).hexdigest()
        choices = plan.choices()
        try:
            if not (runs.prepared / f"run-{key}").exists():
                with suppress(PublishedRunError):
                    preparer.prepare(
                        draft.draft_id, draft.version, opening_sha256=digest, **choices
                    )
            runs.registry.register_published(
                runs.prepared,
                key,
                entry.name,
                kind="prepared",
                description=plan.values.description,
                models=runs._catalog.current(),
                approved_draft=draft,
                approved_opening_sha256=digest,
                approved_preparer=preparer,
            )
        except (DraftError, SelectionError) as error:
            raise Failed(str(error) or "The run could not be made.") from None
        return key

    def _stop(self, works: Entry) -> None:
        """The run's own stop, as its Stop button makes it, with its computer."""
        runs, page = self._runs, self._runs.page
        folder = works.listed.folder
        if runs.works(but=self._job.id) is None:
            return
        other = None if page.life.folder == folder else self._life(folder)
        life = page.life if other is None else other
        try:
            life.power_stop(machine=True, wait=0, for_start=True)
            until = time.monotonic() + STOP_SECONDS
            while not (said := life.power_stop_progress())["done"]:
                self._still(STOP)
                if time.monotonic() > until:
                    raise Failed(
                        f"{works.name} has not stopped yet.",
                        "Wait until it has, then press Start again.",
                    )
                time.sleep(LOOK_SECONDS)
        except WindowError as error:
            raise Failed(str(error)) from None
        finally:
            if other is not None:
                other.close()
        if not said["ok"] or harness_running(folder / "data" / "harness.lock"):
            raise Failed(
                f"{works.name} could not be stopped completely.",
                "Press Stop there, then Start again.",
            )

    def _change(self, job: _Job, entry: Entry) -> None:
        """The page changes over to the run, which saves the one that was open. What stood for a
        prepared run takes its place, and that one goes: it never did anything."""
        runs = self._runs
        for left in reversed(range(CHANGE_TRIES)):
            current = runs.registry.current()
            if current.run_id == job.id:
                break
            host = runs._host()
            left_page = host.active
            try:
                host.activate(left_page, current.run_id, current.version, job.id)
            except ActivationError as error:
                self._still(CHANGE)
                if left == 0:
                    raise Failed(str(error)) from None
                time.sleep(LOOK_SECONDS)
            else:

                try:
                    runs.same_internet(runs.find(job.id))
                finally:
                    with suppress(RuntimeError):
                        self._retire(left_page)
        job.changed = True
        runs.settle(runs.find(job.id))

    def _start(self) -> None:
        life = self._runs.page.life
        if harness_running(life.s.lock_path):
            return
        try:
            life.power_start(wait=0, wanted=self._wanted)
        except WindowError as error:
            raise Failed(str(error)) from None
        while not (said := life.power_start_progress())["done"]:
            if self._called_off:
                return
            time.sleep(LOOK_SECONDS)
        if not said["ok"]:
            words = said.get("plain") or "It is not confirmed that the run started."
            raise Failed(words, _TRY)
