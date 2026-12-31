"""A second computer for runs, so that two of them that have one can work at the same time. It is
made beside the first one, on demand, by setup's own work (setup_work.py): the same checked files, a
system installed anew with new keys, and a free port of its own. No key, disk or setting is taken
from the first one.

The harness knows it by one file, place-2.txt (harness/place.py), which is written last. Until then
no run, no start and no stop knows it, so a setup that failed or was broken off leaves everything as
it was. Inside it nothing says that it is the second.

A run gets it when it is made (`second` in ui/run_start.py, Starting.made) and keeps it."""

import json
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from harness import place
from harness.run_machine import RunMachine

from . import fetch, first_run, machine, ours, setup_work, system
from .setup_work import BUILD_BYTES, MARK, Tools, WorkError, items, leftovers

NAME = "the second computer"
WALLS = 6
LOADED = ("7zip", "qemu", "debian-dvd")
OTHER = "not the maker's"
READY, NONE, CANNOT = "ready", "none", "cannot"


class NotPossible(ValueError):
    """Why it cannot be set up now, for the user."""


class Plan(setup_work.Plan):
    @property
    def vm(self) -> Path:
        return self.folder / place.SECOND_MACHINE

    def wanted(self, tools: Tools) -> list[tuple[str, Path]]:
        return [one for one in super().wanted(tools) if one[0] != "embed"]


class Work(setup_work.Work):
    PLACED = place.SECOND

    def __init__(self, first: place.Place, rules: Callable, *given):
        self._first, self._rules = first, rules
        super().__init__(*given)

    def over(self) -> None:
        """Its state is told a moment before it has written down the last."""
        self._thread.join()

    def _folders(self) -> None:
        plan = self.plan
        system.private_folder(plan.data / "host")
        if not first_run.is_off(plan.vm):
            raise WorkError("machine-on", f"A program of {plan.vm} may still be running.")
        self._note(folder=str(plan.vm))
        system.private_folder(plan.vm)
        if (plan.folder / MARK).is_file():
            self._mark(place.SECOND_MACHINE)

    def _fetch(self, name: str, folder: Path) -> None:
        """A file of this PC that is not the maker's is not looked at again: the next begin() asks
        whether the maker's may be loaded."""
        try:
            super()._fetch(name, folder)
        except WorkError as error:
            own = self.plan.own.get(name)
            if error.kind != "own-file" or not own:
                raise
            self._note(**{OTHER: [*self.kept.get(OTHER, []), _stamp(Path(own))]})
            raise WorkError("own-changed", str(error), name) from None

    def _admin(self) -> None:
        if self._open():
            self._note(firewall=None)
        super()._admin()
        if self._open():
            raise WorkError("walls", f"Windows Firewall has no rules for {self.plan.vm}.")

    def _open(self) -> bool:
        """Whether it lacks the firewall rules that the first one has."""
        return self.plan.firewall and (self._rules(self.plan.vm) or 0) < WALLS

    def _place(self) -> None:
        plan, file = self.plan, self._first.folder / place.SECOND
        values = {"machine": plan.vm, "ssh port": self._ssh_port()}
        text = first_run.place_text(values | {"machine name": place.NEUTRAL_NAME})
        if file.is_file() and file.read_text("utf-8") == text:
            return
        if self.tools.pointed().parent != file.parent:
            raise WorkError("copy", "Its place-pointer.txt does not lead to its own data folder.")
        first_run.write(file, text)
        if why := place.second(self._first).problem:
            file.unlink()
            raise WorkError("machine", why)


def _stamp(file: Path) -> list | None:
    with suppress(OSError):
        at = file.stat()
        return [str(file), at.st_size, at.st_mtime_ns]
    return None


class SecondMachine:
    """For the page: tell(), begin(), answer(). For the host: working(), stop(), loading()."""

    def __init__(
        self,
        data: Path,
        product: dict,
        *,
        first: Callable[[], place.Place] = lambda: place.HERE,
        tools: Tools | None = None,
        rules: Callable[[Path], int | None] = setup_work.rules_of,
    ):
        self.data, self.product = data, product
        self._place, self._tools, self._rules = first, tools or Tools(), rules
        self._file = data / "host" / "second-machine.json"
        self._turn = threading.RLock()
        self._work: Work | None = None

    def tell(self) -> dict:
        """`state`: "ready"; "none", with what `needs` it to be set up; "cannot", and why; or how
        the setup goes: "working", "waiting" (`wait`: what it asks), "failed" or "stopped", these
        two with what it still `needs`."""
        with self._turn:
            work = self._work
            if work is not None and work.state != "done":
                said = {"state": work.state, "percent": work.percent(), "wait": work.wait}
                now = work.now or {}
                titles = {task.id: task.title for task in work.tasks}
                text = now.get("text") or titles.get(now.get("task"), "")
                said |= {"text": text, "load": now.get("load"), "problem": work.error}
                if work.state in ("failed", "stopped"):
                    with suppress(NotPossible):
                        said["needs"] = self._needs(self._plan())
                return said
            if not RunMachine(here=self._place).second.problem():
                return {"state": READY}
            try:
                return {"state": NONE, "needs": self._needs(self._plan())}
            except NotPossible as why:
                return {"state": CANNOT, "text": str(why)}

    def begin(self, agreed: list[str]) -> None:
        """Sets it up, or goes on with that. `agreed`: the parts that the user said may be loaded,
        by their "id" in `needs`."""
        with self._turn:
            if (work := self._work) is not None:
                if work.state in ("working", "waiting"):
                    return
                work.over()
            if not RunMachine(here=self._place).second.problem():
                return
            plan = replace(self._plan(), agreed=frozenset(agreed))
            needs = self._needs(plan)
            if needs["free"] < needs["space"]:
                gb = [round(needs[name] / 1e9) for name in ("space", "free")]
                raise NotPossible(f"It needs {gb[0]} GB on this drive, and {gb[1]} GB are free.")
            first = self._place()
            free = self._tools.port
            tools = replace(
                self._tools, port=lambda ports: free([p for p in ports if p != first.ssh_port])
            )
            kept = self._read()
            self._work = Work(
                first,
                self._rules,
                plan,
                kept,
                tools,
                lambda **values: self._note(kept, values),
                self._changed,
            )
            self._work.start()

    def answer(self, key: str, yes: bool) -> bool:
        """To what `wait` asks, by its "key"."""
        work = self._work
        return work is not None and work.approve(key, yes)

    def working(self) -> list[str]:
        work = self._work
        busy = work is not None and work.alive() and work.state == "working"
        return [f"{NAME} that is being set up"] if busy else []

    def stop(self) -> None:
        """What is loaded or built already stays, for the next begin()."""
        if (work := self._work) is not None:
            work.stop()

    def loading(self) -> dict | None:
        work = self._work
        if work is None or work.state in ("done", "stopped"):
            return None
        said = {"what": NAME.capitalize(), "percent": work.percent()}
        if work.state == "failed":
            return said | {"percent": None, "failed": work.error["text"]}
        return said | ({"waits": f"{NAME.capitalize()} asks something."} if work.wait else {})

    def _plan(self) -> Plan:
        """NotPossible when there is no sound first one, or the folder is not free."""
        first = self._place()
        if sys.platform == "darwin":
            raise NotPossible("There is one computer for runs on a Mac.")
        if why := RunMachine(here=lambda: first).problem():
            raise NotPossible(f"The first computer has to be in order. {why}")
        second, folder = place.second(first), place.beside(first.machine)
        if second.problem:
            raise NotPossible(f"The second computer cannot be used: {second.problem}.")
        if place._is_link(first.machine) or place._is_link(folder):
            raise NotPossible("A computer's folder is a link to another place.")
        if place.same_folder(first.machine, folder):
            raise NotPossible(f"The first computer is in {folder} already.")
        made = place.same_folder(second.machine, folder)
        made = made or self._read().get("folder") == str(folder)
        with suppress(FileNotFoundError):
            if not made and any(folder.iterdir()):
                raise NotPossible(f"{folder} holds something else.")
        if (rules := self._rules(first.machine)) is None:
            raise NotPossible("The rules of Windows Firewall could not be read.")
        return Plan(
            data=self.data,
            folder=first.machine.parent,
            product=self.product,
            engine=None,
            server=None,
            model=None,
            file=None,
            vision=None,
            machine=True,
            firewall=rules > 0,
            threads=0,
            context=0,
            own=self._here(first.machine / "parts"),
        )

    def _here(self, loaded: Path) -> dict:
        """part -> its file that is on this PC already: what setup loaded for the first computer, if
        it is still there, or what the user gave for that. Here only its size is looked at. Its
        checksum is, once it is copied."""
        given, found = {}, {}
        with suppress(OSError, ValueError, TypeError, AttributeError):
            kept = json.loads((self.data / "host" / "setup.json").read_text("utf-8"))
            given = dict(kept.get("own") or {})
        other = self._read().get(OTHER, [])
        for name in LOADED:
            (spec,) = self._tools.parts[name]["files"]
            for file in (loaded / spec["name"], Path(str(given.get(name) or loaded))):
                stamp = _stamp(file) if file.is_file() else None
                if stamp and stamp[1] == spec["size"] and stamp not in other:
                    found.setdefault(name, str(file))
        return found

    def _needs(self, plan: Plan) -> dict:
        listed = items(plan, self._tools, plan.own)
        parts = [one for one in listed if one["bytes_left"]]
        copied = sum(
            fetch.needed_bytes([one["id"]], Path(one["to"]), self._tools.parts)
            for one in listed
            if one["own"]
        )
        built = machine.built(plan.vm)
        return {
            "parts": parts,
            "space": sum(one["bytes_left"] for one in parts)
            + copied
            + (0 if built else BUILD_BYTES),
            "free": self._tools.usage(plan.folder).free,
            "administrator": plan.firewall and (self._rules(plan.vm) or 0) < WALLS,
        }

    def _read(self) -> dict:
        with suppress(OSError, ValueError):
            kept = json.loads(self._file.read_text("utf-8"))
            return kept if isinstance(kept, dict) else {}
        return {}

    def _note(self, kept: dict, values: dict) -> None:
        kept |= values
        system.private_folder(self._file.parent)
        first_run.write(self._file, json.dumps(kept, indent=1, ensure_ascii=False))

    def _changed(self) -> None:
        work = self._work
        if work is not None and work.state == "done":
            loaded = leftovers(work.plan, self._tools)
            for folder in {file.parent for file in loaded}:
                ours.delete(folder, loaded)
