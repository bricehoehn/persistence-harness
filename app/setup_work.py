"""What setup does after the one consent: loads, checks, unpacks, builds, tries, writes down.

A row of tasks, always gone through from the first one. Each looks whether it is done already, does
what is missing and checks it, so that broken off anywhere it goes on from there. One thread does
the work. It asks nobody: where a person has to decide it waits (`wait`) or ends with a plain
reason (`error`)."""

import ctypes
import errno
import shutil
import threading
import time
import winreg
from collections.abc import Callable
from contextlib import nullcontext, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from app import engine, fetch, first_run, hardware, machine, setup_engine, strata, system
from harness import own_engine, place
from harness.model_choices import ModelChoices
from harness.world.machine_zone import zone_to_build

ROOT = Path(__file__).resolve().parents[1]

EMBEDDING_FOLDER = "models--mixedbread-ai--mxbai-embed-large-v1"
MARK = "made-by-app.txt"
OURS = ("engine", "models", "machine")
RULES = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
MODEL_PORTS = range(47680, 47690)
TOLD_SECONDS = 0.3
SAME_START_SECONDS = 120
FULL = {errno.ENOSPC, errno.EDQUOT}
FULL_WINDOWS = {39, 112}
NEARLY_FULL = 1 << 30
BUILD_BYTES = 12 << 30


SAY = {
    "space": (
        "The drive is full.",
        "Make some room on it, then press Try again. What is loaded already stays.",
    ),
    "network": (
        "The internet connection broke off, or the maker's server does not answer.",
        "Look whether the internet works, then press Try again. What is loaded already stays.",
    ),
    "gone": (
        "The maker no longer offers this file.",
        "Look for a newer version of this program. If you have the file yourself, you can use it.",
    ),
    "own-file": (
        "The file you gave is not exactly the maker's, or is not there. It was not changed.",
        "Choose another one below, or empty the box to have it downloaded. The button says which.",
    ),
    "damaged": (
        "A file did not arrive as its maker made it, twice. It was deleted.",
        "Press Try again to load it once more.",
    ),
    "scanner": (
        "A part of the program disappears after unpacking. A virus scanner may be removing it.",
        "Ask the person who looks after this PC to look into the virus scanner. Then press Try again.",
    ),
    "machine": (
        "The model's own machine could not be made on this PC.",
        "Press Try again, or choose to go on without a machine.",
    ),
    "keys": (
        "The machine's keys are missing, so nobody can get into it any more.",
        "Press Try again to build a new one. The old one is put aside, not deleted.",
    ),
    "engine": (
        "The model could not be started on this PC.",
        "Choose a smaller context or a smaller model, then press Try again.",
    ),
    "strata": (
        "Strata does not run on this PC as it should. What it said stands below.",
        "Choose llama.cpp instead: it runs on more PCs. What is loaded already stays.",
    ),
    "own-model": (
        "Your model file does not work with this program. What was found stands below.",
        "Choose another file, or a model of the list, then press Try again.",
    ),
    "engine-card": (
        "The model engine does not run on this PC as it is.",
        "Choose another engine, then press Try again. Nothing large was loaded yet.",
    ),
    "busy": (
        "Another program uses the memory or the graphics card now, maybe for a model of its own.",
        "Close that program, then press Try again.",
    ),
    "runtime": (
        "A part from Microsoft is missing, and nothing can start without it.",
        "Press Try again and say yes when Windows asks. It may need a grown-up's password.",
    ),
    "admin": ("Windows' question could not be asked.", "Press Try again."),
    "machine-on": ("The model's machine is on.", "Stop it first, then press Try again."),
    "copy": (
        "This copy of the program was not installed properly.",
        "Install the program again with its installer.",
    ),
    "unknown": ("Something went wrong.", "Press Try again."),
}

OWN_FILE = {"hash", "size", "signature", "other-file", "missing"}
KINDS = {"hash": "damaged", "size": "damaged", "signature": "damaged", "redirect": "network"}
RESTART = "Restart the PC, sign in and open this program again. It then goes on by itself."


def full(error: BaseException) -> bool:
    return isinstance(error, OSError) and (
        error.errno in FULL or getattr(error, "winerror", None) in FULL_WINDOWS
    )


def told(kind: str, details: str) -> dict:
    kind = KINDS.get(kind, kind)
    text, then = SAY.get(kind, SAY["unknown"])
    return {"kind": kind, "text": text, "next": then, "details": details}


class WorkError(Exception):
    def __init__(self, kind: str, text: str, part: str = ""):
        """part: the one whose file it is about, if it is about one."""
        super().__init__(text)
        self.kind, self.part = kind, part


class Stopped(Exception):
    """Stopped on request."""


@dataclass
class Tools:
    """What reaches outside this program. The checks put stand-ins here."""

    parts: dict = field(default_factory=fetch.load_parts)
    hooks: dict = field(default_factory=dict)
    runtime: Callable = system.vc_runtime
    ssh: Callable = system.openssh_client
    plan: Callable = system.admin_plan
    ask: Callable = system.admin_step
    trial: Callable = machine.trial
    python: Callable = machine.give_python
    port: Callable = machine.free_port
    builder: Callable = machine.builder
    zone: Callable = zone_to_build
    first_start: Callable = machine.first_start
    settle: Callable = engine.settle
    check: Callable = engine.check
    room: Callable = engine.room
    own_model: Callable = setup_engine.ask_program
    strata_check: Callable = strata.check
    strata_prepare: Callable = strata.prepare
    strata_settle: Callable = strata.settle
    pointed: Callable = lambda: place._pointed(ROOT)
    walls: Callable = lambda name: _rules_there(machine.group(name))
    usage: Callable = shutil.disk_usage
    graphics: Callable = hardware.graphics


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    done: Callable[[], bool]
    do: Callable[[], None]


@dataclass(frozen=True)
class Plan:
    """What was chosen, as far as the work needs it."""

    data: Path
    folder: Path
    product: dict
    engine: str | None
    server: dict | None
    model: str | None
    file: Path | None
    vision: Path | None
    machine: bool
    firewall: bool
    threads: int
    context: int
    backups: str = ""
    own: dict = field(default_factory=dict)
    more: bool = False

    @property
    def strata(self) -> bool:
        return strata.is_one(self.engine)

    @property
    def vm(self) -> Path:
        return self.folder / "machine"

    @property
    def models(self) -> Path:
        return self.folder / "models"

    @property
    def builds(self) -> bool:
        return self.machine and machine.lost(self.vm) is None

    def engine_folder(self, parts: dict) -> Path:
        return self.folder / "engine" / f"{parts[self.engine]['version']}-{self.engine}"

    def embedding(self, parts: dict) -> Path:
        """As the harness's embedding library expects its files."""
        return self.models / "search" / EMBEDDING_FOLDER / "snapshots" / parts["embed"]["version"]

    def wanted(self, tools: Tools) -> list[tuple[str, Path]]:
        """Every part that is needed, and its folder: first the small ones, which show early whether
        this PC can do it at all."""
        found, parts = [], tools.parts
        loaded = self.folder / "engine" / "parts"
        if not tools.runtime()["installed"]:
            found.append(("vc-runtime", loaded))
        if self.engine:
            found += [
                (name, loaded) for name in (*parts[self.engine].get("needs", ()), self.engine)
            ]
        if self.machine:
            found += [(name, self.vm / "parts") for name in ("7zip", "qemu")]
        found.append(("embed", self.embedding(parts)))
        if self.model:
            found += [(name, self.models) for name in (self.model, *parts[self.model]["needs"])]
        if self.builds:
            found.append(("debian-dvd", self.vm / "parts"))
        return found


def items(plan: Plan, tools: Tools, own: dict) -> list[dict]:
    """The whole list of the review step."""
    listed = []
    for name, folder in plan.wanted(tools):
        part = tools.parts[name]
        sizes = [file.get("size") for file in part["files"]]
        ready = _unpacked(name, plan, tools)
        left = 0 if ready else fetch.needed_bytes([name], folder, tools.parts)
        listed.append(
            {
                "id": name,
                "title": part["title"],
                "maker": part["maker"],
                "version": part["version"],
                "bytes": None if None in sizes else sum(sizes),
                "bytes_left": 0 if own.get(name) else left,
                "licence": part["licence"],
                "from": urlsplit(part["files"][0]["urls"][0]).hostname,
                "to": str(folder),
                "files": [file["name"] for file in part["files"]],
                "own": own.get(name, ""),
                "note": f"Your own file is used: {own[name]}" if own.get(name) else "",
            }
        )
    return listed


ENGINE_FILES = (engine.PROGRAM, engine.TOOL)


def engine_files(plan: Plan) -> tuple[str, ...]:
    return strata.FILES if plan.strata else ENGINE_FILES


QEMU_FILES = (machine.PROGRAM, "qemu-img.exe")
PYTHON_FILES = ("python.exe", "cacert.pem")


def _whole(folder: Path, names: tuple[str, ...]) -> bool:
    return all((folder / name).is_file() for name in names)


def leftovers(plan: Plan, tools: Tools) -> list[Path]:
    """Loaded archives that nothing needs any more once all is installed."""
    found = []
    for name, folder in plan.wanted(tools):
        if folder.name == "parts":
            found += [folder / spec["name"] for spec in tools.parts[name]["files"]]
    return [file for file in found if file.is_file()]


def _unpacked(name: str, plan: Plan, tools: Tools) -> bool:
    if name in ("7zip", "qemu"):
        return _whole(plan.vm / machine.QEMU, QEMU_FILES)
    if name == "debian-dvd":
        return machine.built(plan.vm)
    if plan.engine and name in (plan.engine, *tools.parts[plan.engine].get("needs", ())):
        return _whole(plan.engine_folder(tools.parts), engine_files(plan))
    return False


def _stamp(file: Path) -> tuple:
    """Its size and time; nothing when it is not there."""
    try:
        at = file.stat()
    except OSError:
        return ()
    return at.st_size, at.st_mtime_ns


def _rules_there(group: str) -> bool:
    """Whether Windows still has firewall rules of this group. Only looks."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RULES) as key:
            rows = (winreg.EnumValue(key, at)[1] for at in range(winreg.QueryInfoKey(key)[1]))
            return any(f"|EmbedCtxt={group}|" in str(row) for row in rows)
    except OSError:
        return False


def started_at() -> float:
    """When this Windows was started."""
    tick = ctypes.windll.kernel32.GetTickCount64
    tick.restype = ctypes.c_ulonglong
    return time.time() - tick() / 1000


class Work:
    """`kept`: what is written down between two starts of the program; note(name=value) changes and
    saves it. changed(): something is new for the page."""

    def __init__(self, plan: Plan, kept: dict, tools: Tools, note: Callable, changed: Callable):
        self.plan, self.kept, self.tools = plan, kept, tools
        self._note, self._changed = note, changed
        self.state, self.now, self.wait, self.error = "working", None, None, None
        self.marks: dict[str, str] = {}
        self._cancel = threading.Event()
        self._answer: bool | None = None
        self._answered = threading.Condition()
        self._load, self._told = None, 0.0
        self.tasks = self._tasks()
        self._thread = threading.Thread(target=self._run, daemon=True)



    def start(self) -> None:
        self._thread.start()

    def alive(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        """Asks it to end, once or more. What is loaded stays."""
        self._cancel.set()
        if load := self._load:
            load.stop()
        with self._answered:
            self._answered.notify_all()

    def approve(self, key: str, yes: bool) -> bool:
        with self._answered:
            if self.wait is None or self.wait.get("key") != key or self._answer is not None:
                return False
            self._answer = yes
            self._answered.notify_all()
            return True



    def _run(self) -> None:
        try:
            for task in self.tasks:
                self._check()
                self.marks[task.id] = "working"
                self._tell("work", task.title, now=True)
                if not task.done():
                    task.do()
                self.marks[task.id] = "done"
            self.state = "done"
        except Stopped:
            self.state = "stopped"
        except Exception as error:
            self._fail(error)
        finally:
            self.now = None

            going = self.state == "stopped" and self.kept.get("going", False)
            with suppress(OSError):
                self._note(going=self.state == "waiting" or going)
            self._changed()

    def _fail(self, error: Exception) -> None:
        kinds = ((engine.EngineBusy, "busy"), (strata.NotReady, "strata"))
        kinds += ((engine.EngineError, "engine"),)
        kinds += ((machine.MachineError, "machine"),)
        kind = next((name for sort, name in kinds if isinstance(error, sort)), "unknown")
        kind = getattr(error, "kind", kind)
        if self._cancel.is_set() or kind == "cancelled":
            self.state = "stopped"
            return
        if kind == "restart":
            self.state, self.wait = "waiting", {"for": "restart", "text": RESTART}
            return
        if full(error) or self._nearly_full():
            kind = "space"
        words = str(error) if kind != "unknown" else f"{type(error).__name__}: {error}"
        self.state, self.error = "failed", told(kind, words) | {"part": getattr(error, "part", "")}

    def _nearly_full(self) -> bool:
        """Programs we start say it in words of their own, or not at all."""
        with suppress(OSError):
            return self.tools.usage(fetch._nearest(self.plan.folder)).free < NEARLY_FULL
        return False

    def _check(self) -> None:
        if self._cancel.is_set():
            raise Stopped

    def _tell(self, stage: str, text: str = "", *, now: bool = False, **more) -> None:
        task = next((t.id for t in self.tasks if self.marks.get(t.id) == "working"), "")
        self.now = {"task": task, "file": "", "done": 0, "total": None, "stage": stage}
        self.now |= {"text": text, **more}
        if now or time.monotonic() - self._told > TOLD_SECONDS:
            self._told = time.monotonic()
            self._changed()

    def _progress(self, at: fetch.Progress) -> None:
        self._tell(at.stage, file=at.file, done=at.done, total=at.total)

    def _hooks(self) -> fetch.Hooks:
        return fetch.Hooks(progress=self._progress, cancel=self._cancel.is_set, **self.tools.hooks)

    def _tasks(self) -> list[Task]:
        plan, parts = self.plan, self.tools.parts
        rows = [Task("folder", "Making the folders", lambda: False, self._folders)]
        loading = [self._loading(name, folder) for name, folder in plan.wanted(self.tools)]
        late = [task for task in loading if task.id == "embed" or task.id in self._large()]
        rows += [task for task in loading if task not in late]
        if plan.engine:
            home = plan.engine_folder(parts)
            rows.append(
                Task(
                    "unpack-engine",
                    "Unpacking the engine",
                    lambda: _whole(home, engine_files(plan)),
                    self._unpack_engine,
                )
            )
        if plan.machine:
            rows += [
                Task(
                    "unpack-machine",
                    "Unpacking the machine's programs",
                    lambda: _whole(plan.vm / machine.QEMU, QEMU_FILES)
                    and _whole(plan.vm / machine.PYTHON, PYTHON_FILES),
                    self._unpack_machine,
                )
            ]
        rows.append(Task("admin", "Looking at what Windows lacks", lambda: False, self._admin))
        if plan.engine:
            title = "Looking whether the engine runs here"
            rows.append(Task("engine-check", title, self._checked, self._check_engine))
        rows += late
        if plan.builds:
            rows += [
                Task("build", "Building the machine", lambda: machine.built(plan.vm), self._build),
                Task(
                    "first-start",
                    "Starting the machine once",
                    lambda: self.kept.get("started") == self._disk(),
                    self._start_once,
                ),
            ]
        if plan.strata:
            title = "Making the model ready for Strata, once"
            rows.append(Task("prepare", title, lambda: False, self._prepare))
        if plan.engine:
            rows.append(
                Task(
                    "engine",
                    "Starting the engine once with the model",
                    lambda: self.kept.get("tuning", {}).get("for") == self._asked(),
                    self._engine,
                )
            )
        rows.append(Task("place", "Writing down where everything is", lambda: False, self._place))
        return rows

    def _large(self) -> set[str]:
        needs = self.tools.parts[self.plan.model]["needs"] if self.plan.model else ()
        return {self.plan.model, *needs, "debian-dvd"}



    def _loading(self, name: str, folder: Path) -> Task:
        def do():
            self._fetch(name, folder)
            if name == "embed":
                refs = folder.parents[1] / "refs"
                system.private_folder(refs)
                (refs / "main").write_text(folder.name, "ascii")
            loaded = {**self.kept.get("loaded", {}), name: self._stamps(name, folder)}
            self._note(loaded=loaded)

        def done():
            before = self.kept.get("loaded", {}).get(name)
            there = before is not None and before == self._stamps(name, folder)
            return there or _unpacked(name, self.plan, self.tools)

        return Task(name, self.tools.parts[name]["title"], done, do)

    def _where(self, name: str, folder: Path) -> list[Path]:
        """The files of a part that was loaded, or the user's own that were checked."""
        own = fetch._record(folder)
        found = [folder / spec["name"] for spec in self.tools.parts[name]["files"]]
        names = [spec["name"] for spec in self.tools.parts[name]["files"]]
        pairs = zip(names, found, strict=True)
        return [Path(own[n]["path"]) if n in own and not f.is_file() else f for n, f in pairs]

    def _stamps(self, name: str, folder: Path) -> list | None:
        """Whether files that were checked once are still the same, without reading 36 GB again."""
        try:
            files = [(file, file.stat()) for file in self._where(name, folder)]
        except OSError:
            return None
        return [[str(file), at.st_size, at.st_mtime_ns] for file, at in files]

    def _fetch(self, name: str, folder: Path) -> None:
        own, parts, hooks = self.plan.own.get(name), self.tools.parts, self._hooks()

        stays = parts[name]["kind"] == "files" and name != "embed"
        try:
            if own:
                (fetch.adopt if stays else fetch.copy_in)(name, Path(own), folder, parts, hooks)
        except fetch.FetchError as error:
            kind = "own-file" if error.kind in OWN_FILE else error.kind
            raise WorkError(kind, str(error), name) from None
        try:
            if not (own and stays):
                fetch.fetch_part(name, folder, parts, hooks)
        except fetch.FetchError as error:
            raise WorkError(error.kind, str(error), name) from None



    def _folders(self) -> None:
        plan = self.plan
        system.private_folder(plan.data / "host")
        for name in OURS:
            if name != "machine" or plan.machine:
                system.private_folder(plan.folder / name)
        if plan.folder != plan.data:
            first_run.write(plan.folder / MARK, "\n".join((plan.product["id"], *OURS)) + "\n")

    def _aside(self, folder: Path) -> None:
        """What was unpacked here has lost files. It goes away, to be unpacked again; when that did
        not help before, somebody has to look into it."""
        if not folder.exists():
            return
        lost = self.kept.get("lost", {})
        if lost.get(folder.name):
            self._note(lost={**lost, folder.name: False})
            raise WorkError("scanner", f"Files are missing in {folder}.")
        self._note(lost={**lost, folder.name: True})
        aside = folder.with_name(folder.name + ".incomplete")
        shutil.rmtree(aside, ignore_errors=True)
        folder.rename(aside)
        shutil.rmtree(aside, ignore_errors=True)

    def _unpack_engine(self) -> None:
        plan, parts = self.plan, self.tools.parts
        home = plan.engine_folder(parts)
        self._aside(home)
        part = home.with_name(home.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        for name in (plan.engine, *parts[plan.engine].get("needs", ())):
            to = part / parts[name].get("into", "")
            fetch.unpack_zip(name, plan.folder / "engine" / "parts", to, parts, self._hooks())
            self._check()
        if not _whole(part, engine_files(plan)):
            self._note(lost={**self.kept.get("lost", {}), home.name: False})
            raise WorkError("scanner", f"Files are missing in {part}.")
        part.rename(home)

    def _checked(self) -> bool:
        return self.kept.get("engine_checked") == str(self.plan.engine_folder(self.tools.parts))

    def _check_engine(self) -> None:
        home = self.plan.engine_folder(self.tools.parts)
        self._still_whole()
        try:
            if self.plan.strata:
                self.tools.strata_check(home, self._cancel.is_set)
            else:
                self.tools.check(home, self.plan.engine != "llama-cpu")
        except engine.EngineError as error:
            kind = "strata" if self.plan.strata else "engine-card"
            raise WorkError(kind, str(error)) from None
        self._note(engine_checked=str(home))

    def _still_whole(self) -> None:
        """A scanner may take its time: look again right before the engine is used."""
        home = self.plan.engine_folder(self.tools.parts)
        if not _whole(home, engine_files(self.plan)):
            self._unpack_engine()

    def _unpack_machine(self) -> None:
        plan, loaded = self.plan, self.plan.vm / "parts"
        if not _whole(plan.vm / machine.QEMU, QEMU_FILES):
            self._aside(plan.vm / machine.QEMU)
            build = self.tools.builder()
            with (
                fetch.verified("7zip", loaded, self.tools.parts, self._hooks()) as seven,
                fetch.verified("qemu", loaded, self.tools.parts, self._hooks()) as qemu,
            ):
                self._tell("unpack", now=True)
                try:
                    build.unpack_qemu(seven[0], qemu[0], plan.vm / machine.QEMU)
                except build.BuildError as error:
                    raise WorkError("machine", str(error)) from None
        if not _whole(plan.vm / machine.PYTHON, PYTHON_FILES):
            self._aside(plan.vm / machine.PYTHON)
            self.tools.python(plan.vm)



    def _admin(self) -> None:
        needs, why = self._needs()
        if not needs:
            return
        self._restart_first(needs)
        self._approved(needs, why)
        needs, why = self._needs()
        self._restart_first(needs)
        if set(needs) - {"firewall"}:
            raise self._without(needs, why)

    def _restart_first(self, needs: list[str]) -> None:
        if set(needs) - {"firewall"} and self.kept.get("changed_at") and self._same_start():
            raise WorkError("restart", "Windows needs a restart before setup can go on.")

    def _needs(self) -> tuple[list[str], str]:
        plan, needs, why = self.plan, [], ""
        if not self.tools.runtime()["installed"]:
            needs.append("runtime")
        if plan.machine:
            self._tell("work", "Trying whether a machine can run on this PC", now=True)
            if not _whole(plan.vm / machine.QEMU, QEMU_FILES):
                self._unpack_machine()
            if why := self.tools.trial(plan.vm):
                needs.append("hypervisor")
            if not self.tools.ssh()["installed"]:
                needs.append("openssh")
            if plan.firewall and self.kept.get("firewall") != str(plan.vm):
                needs.append("firewall")
        return needs, why

    def _same_start(self) -> bool:
        return started_at() - self.kept["changed_at"] < SAME_START_SECONDS

    def _without(self, needs: list[str], why: str) -> WorkError:
        if "runtime" in needs:
            return WorkError("runtime", "Microsoft's Visual C++ runtime is still missing.")
        if "hypervisor" in needs:
            return WorkError("machine", f"Windows cannot run a machine on this PC yet: {why}")
        return WorkError("machine", "Windows' OpenSSH client is missing, which the machine needs.")

    def _approved(self, needs: list[str], why: str) -> None:
        walls, optional = "firewall" in needs, set(needs) == {"firewall"}
        given = {"hypervisor": "hypervisor" in needs, "openssh": "openssh" in needs}
        if walls:
            given |= {
                "machine": self.plan.vm,
                "group": machine.group(self.plan.product["name"]),
                "qemu": machine.QEMU,
            }
        hold = nullcontext([None])
        if "runtime" in needs:
            loaded = self.plan.folder / "engine" / "parts"
            hold = fetch.verified("vc-runtime", loaded, self.tools.parts, self._hooks())
        with hold as files:
            result = self._asked_for(system.AdminStep(runtime=files[0], **given), optional)
        ran = result is not None and result.status in ("done", "failed")
        if walls and (ran or optional):
            failed = not ran or "firewall" in result.failed
            self._note(firewall=str(self.plan.vm), no_firewall=failed)
        if not ran and not optional:
            raise self._without(needs, why)

    def _asked_for(self, step: system.AdminStep, optional: bool) -> system.AdminResult | None:
        try:
            words = self.tools.plan(step)
        except ValueError as error:
            raise WorkError("admin", str(error)) from None
        if not self._answered_yes({"for": "admin", "plan": words, "optional": optional}):
            return None
        self._tell("work", "Windows asks for an administrator now", now=True)
        result = self.tools.ask(step)
        if result.restart:
            self._note(changed_at=started_at())
        return result

    def _answered_yes(self, wait: dict) -> bool:
        with self._answered:
            self._answer = None
            self.wait = wait | {"key": str(time.time_ns())}
            self.state = "waiting"
            self._changed()
            while self._answer is None and not self._cancel.is_set():
                self._answered.wait(1)
            yes, self.wait, self.state = self._answer, None, "working"
        self._check()
        self._changed()
        return bool(yes)



    def _ssh_port(self) -> int:
        """The machine's port. Fixed once the place file names it; before that another free one is
        taken when somebody else has it meanwhile."""
        kept = self.kept.get("ssh_port")
        if kept and (self.plan.data / "place.txt").is_file():
            return kept
        port = self.tools.port((*([kept] if kept else []), *machine.PORTS))
        if port != kept:
            self._note(ssh_port=port)
            if machine.built(self.plan.vm):
                self.tools.builder().write_known_hosts(self.plan.vm / "keys", port)
        return port

    def _old_disk(self) -> None:
        """A finished disk whose keys are gone is of no use: put aside, on the user's Go on."""
        disks = self.plan.vm / "disks"
        if not (disks / machine.CLEAN).is_file():
            return
        if not self.kept.get("build_anew"):
            self._note(build_anew=True)
            raise WorkError("keys", f"No keys for {disks / 'clean.qcow2'}.")
        disks.rename(disks.with_name(f"disks-old-{int(time.time())}"))
        keys = self.plan.vm / "keys"
        if keys.exists():
            keys.rename(keys.with_name(f"keys-old-{int(time.time())}"))
        self._note(build_anew=None)

    def _build(self) -> None:
        plan, build = self.plan, self.tools.builder()
        self._old_disk()
        port = self._ssh_port()
        fetch.check_space(plan.vm, BUILD_BYTES, self.tools.usage)
        (dvd,) = self._where("debian-dvd", plan.vm / "parts")
        sha512 = self.tools.parts["debian-dvd"]["files"][0]["sha512"]
        zone, clock = self.tools.zone()
        self._note(clock=clock)
        try:
            build.install(
                build.Build(plan.vm, plan.vm / machine.QEMU, dvd, sha512, port, zone),
                step=lambda text: self._tell("work", text, now=True),
                cancelled=self._cancel.is_set,
            )
        except build.BuildError as error:
            self._check()
            raise WorkError("machine", str(error)) from None
        for name in ("disk", "run", "logs"):
            (plan.vm / name).mkdir(exist_ok=True)

    def _disk(self) -> list | None:
        clean = self.plan.vm / "disks" / machine.CLEAN
        return [str(clean), clean.stat().st_mtime_ns] if clean.is_file() else None

    def _start_once(self) -> None:
        self.tools.first_start(self.plan.vm, self._ssh_port(), self._cancel.is_set)
        self._note(started=self._disk())



    def _model(self) -> tuple[Path, Path | None]:
        plan = self.plan
        if plan.file:
            return plan.file, plan.vision
        first, *_ = self._where(plan.model, plan.models)
        return first, self._where("vision", plan.models)[0]

    def _files(self) -> list[Path]:
        plan = self.plan
        return [plan.file] if plan.file else self._where(plan.model, plan.models)

    def model_changed(self) -> bool:
        """Whether a file of the list is another one than was compared with its hash. A file of the
        user's own never was."""
        plan, loaded = self.plan, self.kept.get("loaded", {})
        names = (plan.model, *self.tools.parts[plan.model]["needs"]) if plan.model else ()
        return any(loaded.get(name) != self._stamps(name, plan.models) for name in names)

    def _asked(self) -> list:
        """What the last real load was for: another choice needs another load, and so does another
        way of looking for the best settings (engine.WAY)."""
        plan = self.plan
        own = [plan.file, *([plan.vision] if plan.vision else [])] if plan.file else []

        file = [[str(one), *_stamp(one)] for one in own] or [plan.model]
        return [
            str(plan.engine_folder(self.tools.parts)),
            *file,
            plan.threads,
            plan.context,
            strata.WAY if plan.strata else engine.WAY,
        ]

    def _pack(self) -> strata.Pack:
        """The chosen pack, where its files lie, and where it is made ready."""
        plan, needs = self.plan, self.tools.parts[self.plan.model]["needs"]
        ((pack,), words, (draft,), (vision,), (ple,)) = (
            self._where(name, plan.models) for name in (plan.model, *needs)
        )
        home = plan.engine_folder(self.tools.parts)
        name = plan.model.replace("model-", "strata-")
        made = strata.made_in(plan.models, name, home, [pack, ple, draft, vision, *words])
        return strata.Pack(pack, ple, draft, vision, tuple(words), home, made)

    def _prepare(self) -> None:
        pack = self._pack()
        if not pack.ready():
            need = self.tools.parts[self.plan.model]["made_bytes"] + strata.BESIDE_BYTES
            fetch.check_space(self.plan.models, need, self.tools.usage)
            self._still_whole()
        self.tools.strata_prepare(
            pack, self._cancel.is_set, lambda text: self._tell("work", text, now=True)
        )
        self._check()

    def _port(self) -> int:
        kept = self.kept.get("model_port")
        return self.tools.port((*([kept] if kept else []), *MODEL_PORTS))

    def _hold(self, load) -> None:
        self._load = load
        if load is not None:
            self._check()

    def _strata(self) -> None:
        plan, pack = self.plan, self._pack()
        at = pack.places()
        self._still_whole()
        self.tools.room([pack.pack, at["dense"], at["pictures"]])
        port = self._port()
        card = (hardware.best_card(self.tools.graphics()) or {}).get("memory_gb") or 0
        name = f"qwen4-35b-a3b-{plan.model.removeprefix('model-')}"
        self._tell("work", "Starting Strata once with the model. This can take minutes", now=True)
        found, note = self.tools.strata_settle(
            lambda context: strata.row(pack, name, context, port, card),
            plan.context,
            plan.data / "host" / "engine",
            stopped=self._cancel.is_set,
            hold=self._hold,
        )
        self._check()
        self._note(
            model_port=port,
            tuning={
                "for": self._asked(),
                "file": found.row["model_file"],
                "vision": found.row["vision_file"],
                "context": found.row["context_tokens"],
                "words": found.words(),
                "speed": round(found.writes, 1),
                "note": note.strip(),
                "row": found.row,
            },
        )

    def _engine(self) -> None:
        plan = self.plan
        if plan.strata:
            self._strata()
            return
        file, vision = self._model()
        self._check()
        self._still_whole()
        self.tools.room([*self._files(), *([vision] if vision else [])])
        port = self._port()
        home = plan.engine_folder(self.tools.parts)
        card, nvidia = plan.engine != "llama-cpu", plan.engine.startswith("llama-cuda")
        model = engine.Model(home, file, vision, port, card, nvidia, own=bool(plan.file))
        self._tell(
            "work", "Starting the engine once with the model. This can take minutes", now=True
        )
        tuning, speed, note = self.tools.settle(
            model,
            engine.Tuning(plan.context, plan.threads),
            plan.data / "host" / "engine",
            stopped=self._cancel.is_set,
            hold=self._hold,
        )
        self._check()
        own = self._own_model(model, tuning) if plan.file else {}
        self._note(
            model_port=port,
            tuning={
                **own,
                "for": self._asked(),
                "file": str(file),
                "vision": str(vision or ""),
                "context": tuning.context,
                "args": tuning.args(),
                "words": tuning.words(),
                "speed": round(speed, 1),
                "note": note.strip(),
                "values": asdict(tuning),
            },
        )

    def _own_model(self, model: engine.Model, tuning: engine.Tuning) -> dict:
        """The user's own file is started once more exactly as a run will start it, and asked for
        all a run needs. What it cannot do is said; without tool calls it is refused."""
        plan = self.plan
        self._tell("work", "Trying your model: tools, thinking, pictures, context", now=True)
        self._load = SimpleNamespace(stop=setup_engine.stop)
        try:
            self._check()
            settings = model.settings(tuning, plan.data / "host" / "engine", plan.data / "world")
            values = setup_engine.of_model(settings, model.file.stem)
            shown = setup_engine.shown_start(values, plan.data)
            asked = ("", values["context"], values["vision"])
            good, words, *more = self.tools.own_model(shown, *asked)
            self._check()
            answer = more[0] if more else {}
            if not good:
                raise WorkError("own-model", words)
            system.private_folder(plan.data / "storage")
            named = setup_engine.kept(plan.data / own_engine.FOLDER, values, shown, answer)
        except own_engine.EngineFileError as error:
            raise WorkError("own-model", str(error)) from None
        finally:
            self._load = None
        return {"engine": named, "rows": answer.get("rows", []), "said": words}



    def place(self) -> dict:
        """The values of the place file."""
        plan, tuning = self.plan, self.kept.get("tuning", {})
        values = {"embedding": plan.models / "search", "backups": plan.backups}

        values["machine name"] = place.NEUTRAL_NAME
        if plan.engine:
            home = plan.engine_folder(self.tools.parts)
            program = strata.PYTHON if plan.strata else engine.PROGRAM
            values |= {"engine": home / program, "model": tuning["file"]}
            values["vision"] = tuning["vision"]
        if plan.machine:
            values |= {"machine": plan.vm, "ssh port": self.kept["ssh_port"]}
        return values

    def catalog(self, before: str | None = None) -> str:
        plan = self.plan
        given = plan.server
        if plan.file and not given:
            found = self.kept["tuning"]["engine"]
            given = found["asks"] | {name: found[name] for name in first_run.ENGINE}
        if given:
            name = plan.file.stem if plan.file and not plan.server else given["model"]
            kind = "openai-vision" if given["vision"] else "openai"
            row = {"inference": kind, "model": given["model"], "server_url": given["url"]}
            row["context_tokens"] = given["context"]
            row |= {name: given[name] for name in first_run.ENGINE if name in given}
            return first_run.catalog_text(name, row, before)
        tuning = self.kept["tuning"]
        title = self.tools.parts[plan.model]["title"].removeprefix("Model ")
        if plan.strata:
            return first_run.catalog_text(title, dict(tuning["row"]), before)
        row = {
            "inference": "managed",
            "model": first_run.MODEL,
            "server_url": f"http://127.0.0.1:{self.kept['model_port']}",
            "context_tokens": tuning["context"],
            "server_program": str(plan.engine_folder(self.tools.parts) / engine.PROGRAM),
            "model_file": tuning["file"],
            "cpu_moe_layers": tuning["values"].get("moe", 0),
            "server_args": tuning["args"],
        }
        if tuning["vision"]:
            row["vision_file"] = tuning["vision"]
        return first_run.catalog_text(title, row, before)

    def _place(self) -> None:
        write_place(self.plan.data, self.place(), self.tools)
        system.private_folder(self.plan.data / "storage")
        file = self.plan.data / "storage" / first_run.CATALOG
        first_run.write(file, self.catalog(self._models_before(file)))

    def _models_before(self, file: Path) -> str | None:
        """The models of the runs there are. The list as it was is kept beside setup's own file; one
        that cannot be read is no list any more, and a new one takes its place."""
        if not self.plan.more or not file.is_file():
            return None
        shutil.copyfile(file, self.plan.data / "host" / "models-before.toml")
        try:
            before = file.read_text("utf-8-sig")
            ModelChoices(before)
        except ValueError:
            return None
        return before


def write_place(data: Path, values: dict, tools: Tools) -> None:
    """Only the file this very copy reads, only when it changes, never while a machine is on."""
    try:
        good = tools.pointed() == data / "place.txt"
    except place.PlaceError:
        good = False
    if not good:
        raise WorkError("copy", "Its place-pointer.txt does not lead to its own data folder.")
    text, file = first_run.place_text(values), data / "place.txt"
    if file.is_file() and file.read_text("utf-8") == text:
        return
    if why := first_run.still_on(ROOT):
        raise WorkError("machine-on", why)
    first_run.write(file, text)
