"""Deletes a run of the application for good: its folder, its computer's disk and its checkpoints.

The registry says first that the run is being deleted (RunSelection.begin_deletion), and forgets it
last. In between every step can be done again, so a deletion that was broken off anywhere goes on
at the next opening (`go_on`), and until then the owner's list says that it is not finished. The
folder first leaves its place whole, under a name that nothing takes for a run.

Only what lies in the application's own storage is touched. A link is taken away, never followed.
What another run names is not deleted."""

import os
import re
import shutil
import sqlite3
import stat
import threading
import tomllib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path

from . import power, run_disks
from .control import held_retry
from .fixture_targets import direct
from .life_folder import LIFE_FILE, harness_running
from .peers import Peers
from .run_disks import DiskError
from .run_draft import DraftStore, RunDraft
from .run_machine import RunMachine
from .run_prepare import _prepared_id, untouched
from .run_selection import Listed, RunSelection

ASIDE = ".removing-"
_KEY = re.compile("[0-9a-f]{32}")
_VERSIONS = 50
_FRESH = 3600.0
_WORKS = "This run is working. Stop it first."
_OPEN = (
    "A program on this PC has a file of this run open. Close it: the rest is deleted by itself "
    "later, or choose Delete again."
)
_NEEDED = "The run {name} uses a file in this run's folder, so it cannot be deleted."
_NOWHERE = (
    "It is not known now where the computer of this run is, so nothing was deleted: its disk would "
    "stay behind. Open setup and look at the step for the computer, then delete it again."
)
_LINKED = "The folder of this run is a link to another place, so nothing of it was deleted."


class RemovalError(Exception):
    """What holds a deletion up. For the owner, without a folder."""


@dataclass(frozen=True)
class Size:
    run: int
    computer: int
    checkpoints: int


def _files(folder: Path) -> Iterator[os.stat_result]:
    """Every file below, without following a link."""
    pending = [folder]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if _link(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(Path(entry.path))
                    else:
                        yield info
        except OSError:
            continue


def _link(info: os.stat_result) -> bool:
    marks = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(marks & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _delete(folder: Path) -> None:
    def writable(again, path, _error):
        Path(path).chmod(stat.S_IWRITE)
        again(path)

    if os.path.lexists(folder):
        direct(folder)
        shutil.rmtree(folder, onexc=writable)


class Removal:
    """`machine`: whose disks these are, if the application has one."""

    def __init__(
        self,
        registry: RunSelection,
        drafts: DraftStore,
        storage: Path,
        machine: RunMachine | None,
    ):
        self._registry, self._drafts = registry, drafts
        self._storage, self._machine = storage, machine


        self.making = threading.Lock()

    def _recovery(self, one: Listed) -> Path:
        name = "initial" if one.run.kind == "initial" else one.folder.name
        return self._storage / "recovery" / name

    def _disk(self, folder: Path) -> tuple[object, str] | None:
        """(the machine, the id of this run's disk), if it has one. RemovalError: it has one, and
        where that lies is not known now."""
        key = run_disks.id_of(folder)
        if key is None or self._machine is None:
            return None
        machine = self._machine.of_run(folder)
        if machine.lost:
            raise RemovalError(_NOWHERE)
        root = machine.root
        there = root is not None and run_disks.separate(root)
        return (power.VmPaths.at(root), key) if there else None

    def size(self, one: Listed) -> Size:
        disk = 0
        with suppress(DiskError, RemovalError, OSError):
            if found := self._disk(one.folder):
                disk = run_disks.disk_of(found[0].root, one.folder).stat().st_size
        run, points = (
            sum(info.st_size for info in _files(folder))
            for folder in (one.folder, self._recovery(one))
        )
        return Size(run, disk, points)

    def refusal(self, one: Listed) -> str:
        """Why this run cannot be deleted now, or nothing."""
        if harness_running(one.folder / "data" / "harness.lock"):
            return _WORKS
        try:
            if (disk := self._disk(one.folder)) and (why := run_disks.in_use(disk[0], one.folder)):
                return why
        except RemovalError as error:
            return str(error)
        except DiskError:
            pass
        inside = (one.folder, self._recovery(one))
        for other in self._registry.listed():
            if other.run.run_id == one.run.run_id or other.deleting:
                continue
            with suppress(OSError, ValueError):
                values = tomllib.loads((other.folder / LIFE_FILE).read_text("utf-8"))
                paths = [Path(v) for v in values.values() if type(v) is str and Path(v).drive]
                if any(path.is_relative_to(folder) for path in paths for folder in inside):
                    return _NEEDED.format(name=other.run.name)
        return ""

    def go_on(self, one: Listed) -> None:
        """All that is left to do for a run that the registry says is being deleted."""
        try:
            self._steps(one)
        except (DiskError, RemovalError) as error:
            words = str(error)
        except (OSError, ValueError, RuntimeError):
            words = _OPEN
        else:
            return
        self._registry.deletion_problem(one.run.run_id, words)
        raise RemovalError(words)

    def _steps(self, one: Listed) -> None:
        if not one.deleting:
            raise RemovalError("This run is not marked for permanent deletion.")
        if why := self.refusal(one):
            raise RemovalError(why)
        aside = one.folder.with_name(ASIDE + one.run.run_id)
        if os.path.lexists(one.folder):
            try:
                direct(one.folder)
            except (OSError, RuntimeError, ValueError):
                raise RemovalError(_LINKED) from None
            if os.path.lexists(aside):
                _delete(aside)
            held_retry(lambda: one.folder.rename(aside))
        if os.path.lexists(aside) and (disk := self._disk(aside)):
            vm, key = disk
            run_disks.remove(vm, one.folder, key)
        _delete(aside)
        recovery = self._recovery(one)
        put = recovery.with_name(ASIDE + one.run.run_id)
        if os.path.lexists(recovery):
            held_retry(lambda: recovery.rename(put))
        _delete(put)
        for draft in self._drafts_of(one.run.run_id):
            self._drafts.remove(draft.draft_id, draft.version)
        self._unconnected(one.folder, deleted=True)
        self._registry.forget(one.run.run_id)

    @staticmethod
    def _unconnected(folder: Path, *, deleted: bool = False) -> None:
        """No other run is connected to one that is gone."""
        try:
            Peers().end_all(folder, deleted=deleted)
        except (OSError, sqlite3.Error):
            raise RemovalError(_OPEN) from None

    def _drafts_of(self, key: str) -> list[RunDraft]:
        """What goes with this run: the draft it was made of, and those of the runs before it, which
        keep their ids known. None of them while the run was itself made into one that is there. The
        other one of two goes by the first, and the draft of both goes with the first."""
        there = self._registry.folders().keys() - {key}
        kept_here = self._drafts.kept()
        steps = [(kept.stands_for, _prepared_id(kept.draft), kept.draft) for kept in kept_here]
        for _, first, draft in steps:
            if draft.values.two and key == _prepared_id(draft, second=True):
                key = first
                break
        after = {old: new for old, new, _ in steps if old}
        last = key
        for _ in range(len(steps)):
            last = after.get(last, last)
        if last in there:
            return []
        found, looking = [], [key]
        while looking:
            now = looking.pop()
            for old, new, draft in steps:
                if now in (old, new) and draft not in found:
                    found.append(draft)
                    if old and old not in there:
                        looking.append(old)
        return found

    def _orphans(self, now: float) -> None:
        """What a preparation left that was broken off before the run came into the list. Only a
        folder that a draft here was made into, and that never did anything."""
        for kept in self._drafts.kept():
            draft = kept.draft
            for version in range(max(1, draft.version - _VERSIONS), draft.version + 1):
                for second in (False, True):
                    self._orphan(_prepared_id(replace(draft, version=version), second=second), now)

    def _orphan(self, key: str, now: float) -> None:
        folder = self._storage / "prepared" / f"run-{key}"
        aside = folder.with_name(ASIDE + key)
        if aside.is_dir() or folder.is_dir() and now >= folder.stat().st_mtime + _FRESH:
            with self.making:
                self.unmade(key)

    def _asides(self) -> None:
        """What was set aside to be deleted and was in use then, also when its draft is gone or the
        run has been made since. The folder of a run that is being deleted is left to that."""
        runs = {one.run.run_id: one for one in self._registry.listed()}
        for aside in (self._storage / "prepared").glob(ASIDE + "*"):
            key = aside.name.removeprefix(ASIDE)
            if not _KEY.fullmatch(key):
                continue
            with self.making, suppress(OSError, DiskError, RemovalError, RuntimeError, ValueError):
                if key not in self._registry.folders():
                    self.unmade(key)
                elif key in runs and not runs[key].deleting and runs[key].folder.is_dir():
                    _delete(aside)

    def unmade(self, key: str) -> None:
        """Takes away what was made for a run that did not come into the list. The caller holds
        `making`."""
        folder = self._storage / "prepared" / f"run-{key}"
        aside = folder.with_name(ASIDE + key)
        if key in self._registry.folders():
            return
        if os.path.lexists(folder):
            if not untouched(folder):
                return
            if os.path.lexists(aside):
                _delete(aside)
            held_retry(lambda: folder.rename(aside))
        if os.path.lexists(aside):
            if disk := self._disk(aside):
                run_disks.remove(disk[0], folder, disk[1])
            _delete(aside)
            self._unconnected(folder)

    def begin(self, one: Listed) -> None:
        """From here on this run is deleted for good, and the other one of its pair with it."""
        if pair := one.pair:
            self._registry.begin_pair_deletion(pair.pair_id, pair.revision, authorize=lambda: True)
        else:
            run = one.run
            self._registry.begin_deletion(run.run_id, run.revision, authorize=lambda: True)

    @staticmethod
    @contextmanager
    def _said(say: Callable[[str], None]):
        try:
            yield
        except Exception as error:
            say(f"A run could not be deleted yet ({type(error).__name__}).")

    def tidy(self, now: float, say: Callable[[str], None]) -> None:
        """What was broken off goes on, and what lay in the trash long enough is deleted."""
        due = self._registry.overdue(now)
        listed = self._registry.listed()
        for one in listed:
            if one.deleting or not one.run.trashed or one.run.run_id not in due:
                continue
            if one.pair and one.run.run_id != one.pair.first:
                continue  # (it goes with the first)
            both = [x for x in listed if one.pair and x.pair == one.pair] or [one]
            with self._said(say):
                if not any(self.refusal(x) for x in both):
                    self.begin(one)
        for one in self._registry.listed():
            if one.deleting:
                with self._said(say):
                    self.go_on(one)
        with suppress(OSError, DiskError, RemovalError, RuntimeError, ValueError):
            self._orphans(now)
            self._asides()
        self._drafts.tidy(now)
