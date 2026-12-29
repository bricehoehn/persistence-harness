"""The first-time setup: what is chosen on its one page, and what that page is told.

The background host makes one Setup while no run exists and gives it to the front, which serves
only the routes below. Everything has a good value for this PC, so nothing has to be chosen; what
was chosen, and every finished piece of work, is written to <data>\\host\\setup.json at once, so a
restart goes on where it was. The long work is setup_work.py's; it begins only with the yes to the
terms and to the very list that was shown. When it is done the first run is made and handed over.

    GET  /                          the page (ui/static/setup.html)
    GET  /api/setup?after=N         the whole state, at once when its number is not N
    GET  /api/setup/text?name=...   a text: terms, privacy, licence, components
    POST /api/setup/<action>        step look test file install pause admin begin back
Every POST answers with the whole state, or with {"error": plain words}."""

import hashlib
import json
import math
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from http import HTTPStatus
from pathlib import Path

from app import (
    engine,
    fetch,
    first_run,
    hardware,
    machine,
    model_files,
    nemochonk,
    ours,
    setup_engine,
    strata,
    system,
)
from app.setup_work import (
    EMBEDDING_FOLDER,
    MARK,
    OURS,
    PYTHON_FILES,
    QEMU_FILES,
    SAY,
    Plan,
    Tools,
    Work,
    WorkError,
    full,
    items,
    leftovers,
    told,
    write_place,
)
from harness import context_limits, endpoint, own_engine, place
from harness.run_draft import MINUTE, usual_communication

ROOT = Path(__file__).resolve().parents[1]
# The program's own folder. Installed, ROOT is one version inside it. Run from a folder of its own,
# the folder above is the person's, often their whole user folder.
PROGRAM = ROOT.parent if place.INSTALLED else ROOT
STATIC = ROOT / "ui" / "static"
PAGE_FILES = {
    "setup.js": "text/javascript; charset=utf-8",
    "theme.js": "text/javascript; charset=utf-8",
    "setup.css": "text/css; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
}
TEXTS = {
    "terms": "TERMS.md",
    "privacy": "PRIVACY.md",
    "licence": "LICENSE.txt",
    "components": "THIRD-PARTY.md",
}
API = "/api/setup"
ACTIONS = ("step", "look", "test", "file", "install", "pause", "admin", "begin", "back")
ENGINES = ("llama-", strata.KIND)
JSON, HTML = "application/json; charset=utf-8", "text/html; charset=utf-8"
STEPS = ("welcome", "places", "engine", "model", "machine", "resources", "review")
HOLD_SECONDS, ANSWER_SECONDS = 20.0, 0.7
GB = hardware.GB
LEVELS = ("fits", "slower", "unknown", "too big")

BUILT_GB, GROWTH_GB = 10, 27
WITHOUT_BUILT_GB, WITHOUT_GROWTH_GB = 2, 5
SMALL_CONTEXT = 65_536
PATH_MOST = 80 - len("\\machine")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"




AFRESH = ("ended", "engine_checked", "lost", "again_for", "going", "first_error")
ADDED = ("engine", "model", "machine", "resources", "review")


def adding(data: Path) -> bool:
    """Whether setup was opened again and not left since."""
    try:
        return json.loads((data / "host" / "setup.json").read_text("utf-8")).get("adding") is True
    except (OSError, ValueError, AttributeError):
        return False


def big_folder(here: place.Place) -> Path | None:
    """The folder for the big files, as the place file tells it."""
    search = here.embedding
    good = search and (search.name, search.parent.name) == ("search", "models")
    return search.parents[1] if good else None


def lacking(data: Path, here: place.Place, parts: dict, *, files=None) -> list[str]:
    """What is missing of all that was installed, in plain words. A quick look at whether the files
    are there; empty when nothing has to be repaired."""
    if files is None:
        files = first_run.repair_files(data)
    found = [
        f"{file.name} for {', '.join(sorted(sources))}"
        for file, sources in files.items() if not file.is_file()
    ]
    if here.embedding is not None:
        home = here.embedding / EMBEDDING_FOLDER / "snapshots" / parts["embed"]["version"]
        if not all((home / file["name"]).is_file() for file in parts["embed"]["files"]):
            found.append("Memory search")
    if vm := here.machine:
        programs = [vm / machine.QEMU / name for name in QEMU_FILES]
        programs += [vm / machine.PYTHON / name for name in PYTHON_FILES]
        if not all(file.is_file() for file in programs) or not machine.built(vm):
            found.append("The AI's own computer")
    return sorted(found)


class Refused(Exception):
    """A request that cannot be done now. The text is for the user."""


OTHER = "other"
SETUP_WORKS = "Setup is at work. Stop it first, then change this."
PROGRAM_FIELDS = {
    "Address": "url",
    "Program file": "program",
    "Start line": "args",
    "Working folder": "folder",
    "Model file": "model_file",
    "Longest start": "seconds",
}


def _signs_in(name: str, program: Path | None = None, key: str = RUN_KEY) -> bool | str:
    """Whether this copy starts with Windows; OTHER when the entry of this name is another one's."""
    entry = system.read_value(key, name, user=True)
    if entry is None:
        return False
    own = str(program or ROOT.parent / f"{name}.exe")
    found = entry.split('"')[1] if entry.count('"') > 1 else entry.split(" --")[0]
    return True if os.path.normcase(found) == os.path.normcase(own) else OTHER


def _sign_in(name: str, wanted: bool, program: Path | None = None, key: str = RUN_KEY) -> None:
    """The entry the installer makes too, in the same words. Another copy's stays as it is."""
    import winreg

    program = program or ROOT.parent / f"{name}.exe"
    now = _signs_in(name, program, key)
    if now in {OTHER, wanted} or (wanted and not program.is_file()):
        return
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as opened:
        if wanted:
            winreg.SetValueEx(opened, name, 0, winreg.REG_SZ, f'"{program}" --hidden')
        else:
            winreg.DeleteValue(opened, name)


@dataclass
class Outside:
    """What setup looks at and changes outside its own files. The checks put stand-ins here."""

    problems: Callable = hardware.folder_problems
    writable: Callable = hardware.writable
    system: Callable = system.look
    hardware: Callable = hardware.look
    server: Callable = setup_engine.ask_server
    own_engine: Callable = setup_engine.ask_program
    look_at: Callable = model_files.look
    place: Callable = lambda: place.found(ROOT)
    placed: Callable = lambda: place.HERE
    prepare: Callable = first_run.prepare
    approved: Callable = first_run.approved
    tools: Tools = field(default_factory=Tools)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:32]


def _text(name: str) -> str:
    """As the release carries it, else as it is written here."""
    for folder in (ROOT / "licences", ROOT / "app" / "docs"):
        if (folder / TEXTS[name]).is_file():
            return (folder / TEXTS[name]).read_text("utf-8")
    raise Refused("This text is not there.")


def _problem(field_name: str, text: str) -> dict:
    return {"field": field_name, "text": text}


class Setup:
    """routes, answer(), working() and stop() are the front's and the host's. begin(name): the run
    in first-run is ready. again(): ends the host so that it is started anew, or names what still
    works."""


    WORDED = {
        "Files are put into ": "files",
        "An empty machine is started ": "trial",
        " Then the real one is built ": "build",
        "The files come from their makers' ": "makers",
        "The model is made ready once ": "strata",
        "The engine is started once ": "engine",
        "Your own model file is then tried ": "own-model",
        "Windows may ask once for an administrator": "admin",
    }

    routes = frozenset(
        ["/", API, f"{API}/text"]
        + [f"/static/{name}" for name in PAGE_FILES]
        + [f"{API}/{name}" for name in ACTIONS]
    )

    def __init__(
        self,
        data: Path,
        *,
        begin: Callable[..., None],
        again: Callable[[], list[str]],
        outside: Outside | None = None,
        add: bool = False,
    ):
        """add: runs are there, and setup is opened again."""
        self.data, self._begin, self._again = data, begin, again
        self.out = outside or Outside()
        self.product = json.loads((ROOT / "app" / "product.json").read_text("utf-8"))
        self._file = data / "host" / "setup.json"
        self._changed = threading.Condition(threading.RLock())
        self._seq, self._opening, self._busy = 1, "", False
        self._looks: dict | None = None
        self._seen_files: dict = {}
        self._testing = self._trying = False
        self.work: Work | None = None
        self.kept = self._read()
        self.add, self.steps = add, STEPS
        self._keep_model = None
        if add:
            self._open_again()
        self._files_of_before()
        if self.kept.get("first") and not add:
            self._open_first()
        elif self.kept.get("going"):
            self._go_on()
        elif self.kept.get("ended") == "done":
            self._ready()

    def _files_of_before(self) -> None:
        """1.0.0 kept a folder that holds the chosen model, and took its largest file alone."""
        if not (folder := self._value("model", "folder")):
            return
        own = {self._value("model", "part"): folder}
        with suppress(Refused):
            own |= self._found(folder).own
        model = {"part": self._value("model", "part")}
        values = {**self.kept["values"], "model": model}
        self._note(values=values, own=own | self.kept.get("own", {}))

    def _open_again(self) -> None:
        """What is there now comes from the place file, whatever was chosen since or got lost."""
        here = self.out.place()
        values = dict(self.kept["values"])
        if folder := big_folder(here):
            values["places"] = {"folder": str(folder)}
        self.steps = ADDED
        if here.machine is not None:
            self.steps = tuple(name for name in ADDED if name != "machine")
            firewall = values.get("machine", {}).get("firewall", True)
            values["machine"] = {"wanted": True, "firewall": firewall}
        # A bundled model saved during setup may since have been removed. Repair
        # shared components without downloading that model or adding it back.
        tuning = self.kept.get("tuning", {})
        chosen = self._value("model", "part")
        if (
            chosen and not self._server() and not here.problem
            and tuning.get("for", [])[1:2] == [chosen]
            and tuning.get("file") and Path(tuning["file"]) not in first_run.repair_files(self.data)
        ):
            self._keep_model = here
            self.steps = tuple(name for name in self.steps if name not in ("model", "resources"))
        new = {} if self.kept.get("adding") else dict.fromkeys(AFRESH)
        if new and not self.out.tools.walls(self.product["name"]):
            new["firewall"] = None
        port = {"ssh_port": here.ssh_port} if here.ssh_port else {}
        self._note(**new, **port, values=values, adding=True)



    def _read(self) -> dict:
        try:
            kept = json.loads(self._file.read_text("utf-8"))
            if isinstance(kept, dict) and isinstance(kept.get("values"), dict):
                return kept
        except FileNotFoundError:
            pass
        except (OSError, ValueError):

            self._file.replace(self._file.with_suffix(".damaged"))
        return {"values": {}}

    def _note(self, **values) -> None:
        """Changes what is kept and writes it down. None takes a value away. The page and the work
        both come through here, one at a time."""
        with self._changed:
            for name, value in values.items():
                if value is None:
                    self.kept.pop(name, None)
                else:
                    self.kept[name] = value
            self._file.parent.mkdir(parents=True, exist_ok=True)
            first_run.write(self._file, json.dumps(self.kept, indent=1))

    def _new(self) -> None:
        with self._changed:
            self._seq += 1
            self._changed.notify_all()



    def working(self) -> list[str]:
        """What goes on after its request was answered."""
        going = self._busy or self._trying or (self.work is not None and self.work.alive())
        return ["the setup's work"] if going else []

    def loading(self) -> dict | None:
        """For the icon beside the clock and the notifications: what goes on now, or nothing."""
        now, said = self._work(), {"what": self.product["name"], "percent": None}
        ends = now["state"] == "done" and self.work is not None and self.work.alive()
        if self._opening or ends:
            return said | {"percent": 100}
        if (why := self.kept.get("first_error")) and not self.add:
            return said | {"percent": 100, "failed": why}
        if now["state"] not in ("working", "waiting", "stopped", "failed"):
            return None
        said["percent"] = self.work.percent() if self.work else None
        if now["state"] == "waiting":
            restart = now["wait"]["for"] == "restart"
            said["waits"] = now["wait"]["text"] if restart else "Windows has a question for you."
        if now["state"] == "failed":
            said["failed"] = now["error"]["text"]
        return said | ({"paused": True} if now["state"] == "stopped" else {})

    def stop(self) -> None:
        setup_engine.stop()
        if self.work is not None:
            self.work.stop()

    def answer(self, method: str, path: str, query: dict, body: bytes | None, key: str):
        try:
            if method == "GET":
                return self._get(path, query, key)
            if not path.startswith(f"{API}/") or path == f"{API}/text":
                raise Refused("There is nothing to send here.")
            given = json.loads(body or b"{}")
            if not isinstance(given, dict):
                raise ValueError
            getattr(self, "_do_" + path.rpartition("/")[2])(given)
            return self._json(self.state())
        except Refused as why:
            return self._json({"error": str(why)}, HTTPStatus.CONFLICT)
        except (ValueError, RecursionError):
            words = "That request was not understood."
            return self._json({"error": words}, HTTPStatus.BAD_REQUEST)
        except OSError as error:
            words = SAY["space"][0] if full(error) else "That did not work just now."
            words = f"{words} {SAY['space'][1]}" if full(error) else f"{words} Try again. ({error})"
            return self._json({"error": words}, HTTPStatus.CONFLICT)

    def _get(self, path: str, query: dict, key: str):
        if path == API:
            after = (query.get("after") or ["0"])[-1]
            return self._json(self.state(int(after) if after.isascii() and after.isdigit() else 0))
        if path == f"{API}/text":
            name = (query.get("name") or [""])[-1]
            if name not in TEXTS:
                raise Refused("There is no such text.")
            return self._json({"name": name, "text": _text(name)})
        if path in {f"{API}/{name}" for name in ACTIONS}:
            raise Refused("This has to be sent.")
        try:
            if path == "/":
                page = (STATIC / "setup.html").read_text("utf-8").replace("{{TOKEN}}", key)
                return HTTPStatus.OK, page.encode(), HTML
            name = path.rpartition("/")[2]
            return HTTPStatus.OK, (STATIC / name).read_bytes(), PAGE_FILES[name]
        except OSError:
            raise Refused("This file is missing. Please install the program again.") from None

    @staticmethod
    def _json(value, status: int = HTTPStatus.OK):
        return status, json.dumps(value).encode(), JSON



    def state(self, after: int = 0) -> dict:
        with self._changed:
            self._changed.wait_for(lambda: self._seq != after, HOLD_SECONDS)
        looks = self.looks()
        with self._changed:
            steps = [self._step(name, looks) for name in self.steps]
            files = first_run.repair_files(self.data) if self.add else None
            return {
                "seq": self._seq,
                "product": {name: self.product[name] for name in ("name", "version")},
                "pc": {n: looks["hardware"][n] for n in ("processor", "memory", "graphics")},
                "steps": steps,
                "review": self._review(steps),
                "work": self._work(),
                "adding": self.add,
                "known": self._chosen(),
                "missing": self._missing(files) if self.add else [],
                "lacks": (
                    lacking(self.data, self.out.place(), self.out.tools.parts, files=files)
                    if self.add else []
                ),
                "opening": self._opening,
                "opening_error": self.kept.get("first_error", ""),
            }

    def _chosen(self) -> bool:
        """Whether the model is known that this PC was set up with. A repair then asks nothing."""
        return bool(self._value("model", "part") or self._value("model", "file") or self._server())

    def looks(self) -> dict:
        """The look at this PC, made once and again on request."""
        if self._looks is None:
            made = {"system": self.out.system(), "hardware": self.out.hardware()}
            with self._changed:
                self._looks = self._looks or made
        return self._looks

    def _step(self, name: str, looks: dict) -> dict:
        values = self.kept["values"].get(name)
        shown, problems, good = getattr(self, "_see_" + name)(values, looks)
        shown = {"notes": [], **shown}
        done = good and not problems
        return {"id": name, "done": done, "problems": problems, **shown}

    def _value(self, step: str, name: str, default=None):
        return self.kept["values"].get(step, {}).get(name, default)

    def _server(self) -> dict | None:
        """The user's own engine, if one was chosen."""
        chosen = self.kept["values"].get("engine", {})
        return chosen if "url" in chosen else None

    def _work(self) -> dict:
        work = self.work
        if work is None:
            coming = self._busy and self.kept.get("going")
            state = "working" if coming else self.kept.get("ended", "idle")
            return {"state": state, "tasks": [], "now": None, "wait": None, "error": None}
        tasks = [
            {"id": task.id, "title": task.title, "state": work.marks.get(task.id, "open")}
            for task in work.tasks
        ]
        if work.error:
            for task in tasks:
                task["state"] = "open" if task["state"] == "working" else task["state"]
        return {
            "state": work.state,
            "tasks": tasks,
            "now": work.now,
            "wait": work.wait,
            "error": work.error,
        }




    def _see_welcome(self, values, looks):
        seen, blocked, problems = looks["system"], [], []
        if seen["windows"]["windows_11"] is False or seen["windows"]["64_bit"] is False:
            found = seen["windows"]["name"] or "another Windows"
            problems.append(
                _problem("", f"This program needs Windows 11, 64 bit. Here is {found}.")
            )
        guard = seen["smart_app_control"]
        if guard == "on":
            blocked = [
                "the model's engine, which is not signed by its maker",
                "QEMU, which runs the AI's own computer",
                "the memory's search (onnxruntime)",
            ]
            problems.append(
                _problem(
                    "",
                    "Windows' Smart App Control is on. It blocks the parts named here, so nothing"
                    " is loaded. It protects this PC: whether to change it is your decision alone,"
                    " and Windows may not let you turn it on again without a reset.",
                )
            )
        notes = []
        if guard == "evaluation":
            notes.append(
                "Windows' Smart App Control is still deciding. It may block parts of this later."
            )
        texts = _digest([_text(name) for name in ("terms", "licence", "privacy")])
        agreed = bool(values) and values.get("texts") == texts
        shown = {
            "values": {"agreed": agreed},
            "blocked": blocked,
            "texts": list(TEXTS),
            "notes": notes,
        }
        return shown, problems, agreed

    def _see_places(self, values, looks):
        folder = (values or {}).get("folder", "")
        shown = {"values": {"folder": folder}, "proposed": self._proposed_folder()}
        taken = folder or shown["proposed"]
        shown["need_gb"] = need = self._need_gb(taken)
        free = (
            d["free_gb"] for d in looks["hardware"]["drives"] if d["drive"] == taken[:2].upper()
        )
        shown["free_gb"] = next(free, None)
        problems = [_problem("folder", text) for text in self._folder_problems(taken, need)]
        return shown, problems, True

    def _proposed_folder(self) -> str:
        """Beside the rest of the data, or on the built-in drive with the most room when there is
        too little of it there."""
        name = "".join(c for c in self.product["name"] if c.isascii() and c.isalnum())
        good = not self._path_problems(str(self.data))
        beside = str(self.data) if good else f"C:\\{name}-data"
        drives = self.looks()["hardware"]["drives"]
        best = hardware.roomiest(drives, beside[:2], partial(self._need_gb, beside))
        return beside if best == beside[:2].upper() else f"{best}\\{name}-data"

    def _path_problems(self, folder: str, need: float = 0) -> list[str]:
        problems = self.out.problems(folder, need, PATH_MOST)
        if set("%,") & set(folder):
            problems.append("The path may not hold a comma or a percent sign.")
        return problems

    def _folder_problems(self, folder: str, need: float) -> list[str]:
        problems = self._path_problems(folder, need)
        path = Path(folder)
        if problems or path == self.data:
            return problems
        if path.is_relative_to(PROGRAM) or path.is_relative_to(self.data):
            return ["This folder belongs to the program itself. Choose another one."]
        try:
            marked = (path / MARK).read_text("utf-8").split("\n")[0].strip()
        except (OSError, ValueError):
            marked = ""
        if marked != self.product["id"]:
            there = [name for name in OURS if (path / name).exists()]
            if there or marked:
                what = f"a folder “{there[0]}”" if there else "the files of another program"
                problems.append(f"There is already {what} in it. Choose or make an empty folder.")
        return problems

    def _need_gb(self, folder: str) -> int:
        """What this drive has to have free now: what is left to load, and the room beside it. Once
        the work has begun there, that room is in use: each step looks for its own."""
        plan = self._plan(Path(folder))
        if self._begun(plan):
            return math.ceil(self._left_bytes(plan) / GB)
        built = self.kept.get("ended") == "done" or (self.add and "machine" not in self.steps)
        left = 0 if built else self._left_bytes(plan) / GB
        if plan.strata and not built:
            part = self.out.tools.parts.get(plan.model, {})
            made = part.get("made_bytes", strata.MADE_BYTES)
            left += (made + strata.BESIDE_BYTES) / GB
        if plan.machine:
            there = built or machine.built(plan.vm)
            return math.ceil(left + (0 if there else BUILT_GB) + GROWTH_GB)
        return math.ceil(left + (0 if built else WITHOUT_BUILT_GB) + WITHOUT_GROWTH_GB)

    def _begun(self, plan: Plan) -> bool:
        """Whether the room for all of this was looked at in this folder: before each yes it is,
        and the yes names every part with its folder (also one that was given to 1.0.0)."""
        listed = items(plan, self.out.tools, self._own())
        there = f"Files are put into {plan.folder}."
        return there in self.kept.get("consent", {}).get("changes", ()) and self._agreed(
            listed, self._changes(plan, listed)
        )

    def _left_bytes(self, plan: Plan) -> int:
        return sum(item["bytes_left"] for item in items(plan, self.out.tools, self._own()))

    def _own(self) -> dict:
        """part -> the user's own file or folder that has it."""
        return dict(self.kept.get("own", {}))

    def _found(self, given: str) -> model_files.Found:
        """What a file or folder of the user's is. Looked at once, as long as it stays the same."""
        try:
            path = model_files.local(given)
            stamp, seen = model_files.stamp(path), self._seen_files.get(path)
            if seen is None or seen[0] != stamp:
                seen = stamp, self.out.look_at(path, self.out.tools.parts)
                self._seen_files[path] = seen
            return seen[1]
        except model_files.NotAModel as why:
            raise Refused(str(why)) from None

    def _nemo(self, model: dict) -> bool:
        # Keep the page usable when a previously chosen file disappears.
        # _see_model reports the error and blocks installation.
        if model.get("file", "").lower().endswith(".strata"):
            with suppress(Refused):
                return self._found(model["file"]).kind == "nemochonk"
        return False

    def _kind(self, model: dict) -> str | None:
        """Which engine this model needs: Strata's kind, or None for llama.cpp."""
        if "part" in model:
            return self.out.tools.parts[model["part"]].get("engine")
        return "strata" if model["file"].lower().endswith(".strata") else None

    def _model(self, looks: dict) -> dict:
        """The model as chosen, else the one for this PC."""
        kept = self.kept["values"].get("model") or {}
        good = "file" in kept or kept.get("part") in self.out.tools.parts
        return kept if good else {"part": self._proposed_model(looks)}

    def _models(self, looks: dict) -> list[str]:
        """The models of the list for which this PC has an engine."""
        parts = self.out.tools.parts
        strata_runs = strata.runs_on(looks["hardware"], parts)[0]
        strata_runs = strata_runs or strata.is_one(self._value("engine", "part"))
        found = [name for name in parts if name.startswith("model-")]
        theirs = [name for name in found if parts[name].get("engine") == "strata"]
        others = [name for name in found if name not in theirs]
        return [*theirs, *others] if strata_runs else others

    def _proposed_model(self, looks: dict) -> str:
        """The first that fits, Strata's before the others as it is the faster engine; when none
        does, the one that needs least. An engine that was chosen has a say."""
        parts, chosen = self.out.tools.parts, self._value("engine", "part")
        ours = self._models(looks)
        if chosen:
            of = "strata" if strata.is_one(chosen) else None
            ours = [name for name in ours if parts[name].get("engine") == of]

        def order(name):
            fits = self._fits(name, looks)
            least = fits["need_gb"] if fits["level"] == "too big" else 0
            return LEVELS.index(fits["level"]), least

        return min(ours, key=order)

    def _fits(self, name: str, looks: dict) -> dict:
        """How well this PC suits a model of the list: advice, never a refusal."""
        need = model_files.need_of(name, self.out.tools.parts)
        return model_files.fits(need, looks["hardware"])

    def _suits(self, looks: dict) -> dict:
        """The same for the model that is chosen."""
        if part := (model := self._model(looks)).get("part"):
            return self._fits(part, looks)
        try:
            return model_files.fits(self._found(model["file"]).need, looks["hardware"])
        except Refused as why:
            return {"level": "unknown", "text": str(why)}

    def _engine_part(self, looks: dict) -> str:
        """Picked for the model by the program. One that was chosen stays if it can run it."""
        kind, chosen = self._kind(self._model(looks)), self._value("engine", "part")
        if chosen and strata.is_one(chosen) == (kind == "strata"):
            return chosen
        return self._proposed_engine(kind, looks)

    def _proposed_engine(self, kind: str | None, looks: dict) -> str:
        seen, parts = looks["hardware"], self.out.tools.parts
        if kind == "strata":
            engines = [name for name in parts if strata.is_one(name)]
            return strata.runs_on(seen, parts)[0] or engines[0]
        return seen["engine_parts"][-1]

    @staticmethod
    def _engine_note(name: str) -> str:
        if strata.is_one(name):
            return (
                "For an NVIDIA card with 12 GB or more. Not tried yet with every card: it is"
                " started once here, and how fast it is on this PC is said then."
            )
        return "" if "cuda" in name else "not measured: may be slow or not fit"

    def _see_engine(self, values, looks):
        if self._keep_model:
            return {"values": {}, "keep": True, "lines": setup_engine.LINES, "mine": self._mine()}, [], True
        parts = self.out.tools.parts
        best = self._proposed_engine(self._kind(self._model(looks)), looks)
        options = [
            {
                "id": name,
                "title": part["title"],
                "note": self._engine_note(name),
            }
            for name, part in parts.items()
            if name.startswith(ENGINES)
        ]
        test = self.kept.get("test")
        shown = {"values": values or {}, "proposed": best, "options": options, "test": test}
        shown["taken"] = None if self._server() else self._engine_part(looks)

        shown["otherwise"] = looks["hardware"]["engine_parts"][-1]
        shown["why"] = strata.runs_on(looks["hardware"], parts)[1]
        shown |= {"lines": setup_engine.LINES, "mine": self._mine()}
        if not values or "part" in values:
            return shown, [], True
        problems = self._server_problems(values)
        if test and test["state"] == "failed" and any(one["field"] == "url" for one in problems):
            shown["test"] = None  # an earlier test, of another address
        good = bool(test) and test["state"] == "good" and test["for"] == values
        if setup_engine.is_program(values):
            try:
                shown["start"] = setup_engine.shown_start(values, self.data)
                good = good and test.get("key") == shown["start"]["key"]
            except own_engine.EngineFileError as error:
                field_name = PROGRAM_FIELDS.get(str(error).partition(":")[0], "program")
                problems.append(_problem(field_name, str(error)))
        if not problems and not good:
            shown["notes"] = ["Your own engine has to pass its test first."]
            return shown, [], False
        return shown, problems, True

    def _mine(self) -> list[dict]:
        ours = Path(self._value("places", "folder") or self._proposed_folder()) / "engine"
        return setup_engine.mine(self._engines, ours)

    @property
    def _engines(self) -> Path:
        return self.data / own_engine.FOLDER

    @staticmethod
    def _server_problems(values: dict) -> list[dict]:
        problems = []
        try:
            endpoint.origin(values["url"])
        except ValueError as error:
            problems.append(_problem("url", str(error)))
        try:
            endpoint.profile("http://127.0.0.1:1", "x", values["context"], values["vision"])
        except ValueError as error:
            problems.append(_problem("context", str(error)))

        if not values["model"].strip() and not setup_engine.is_program(values):
            problems.append(_problem("model", "Name the model exactly as the server does."))
        return problems

    def _see_model(self, _values, looks):
        parts, proposed = self.out.tools.parts, self._proposed_model(looks)
        taken, folder = self._model(looks), self._plan().models
        options = []
        for name in self._models(looks):
            pieces = (name, *parts[name]["needs"])
            left = [one for one in pieces if one not in self._own()]
            options.append(
                {
                    "id": name,
                    "title": parts[name]["title"],
                    "note": parts[name]["remark"],
                    "bytes": sum(file["size"] for one in pieces for file in parts[one]["files"]),
                    "bytes_left": fetch.needed_bytes(left, folder, parts),
                    "fits": self._fits(name, looks),
                }
            )
        shown = {
            "values": taken,
            "proposed": proposed,
            "options": options,
            "own": {p: at for p, at in self._own().items() if p in (taken.get("part"), "file")},
        }
        if self._server():
            shown["notes"] = ["Your own engine brings its model."]
            return shown, [], True
        shown["fits"], problems = self._suits(looks), []
        if taken.get("file", "").lower().endswith(".strata"):
            try:
                if self._found(taken["file"]).kind == "nemochonk":
                    nemochonk.runtime(folder.parent / "engine")
                    vision = Path(taken["vision"]) if taken.get("vision") else None
                    nemochonk.check(Path(taken["file"]), vision)
                    shown["notes"] = ["NemoChonk uses a copy of the installed Strata, about 1 GB."]
            except (Refused, model_files.NotAModel) as error:
                problems.append(_problem("file", str(error)))
        for name in ("file", "vision"):
            if (file := taken.get(name)) and not Path(file).is_file():
                problems.append(_problem(name, f"This file is not there any more: {file}"))
        return shown, problems, True

    @cached_property
    def _zone(self) -> tuple[str, str]:
        """This PC's time zone for the AI's computer, and what is to be known of its clock. Asked
        once."""
        return self.out.tools.zone()

    def _clock(self) -> str:
        """What is to be known of the clock of the machine, whether it is built yet or not."""
        if "clock" in self.kept:
            return self.kept["clock"]
        zone, words = self._zone
        if not machine.built(self._plan().vm):
            return words

        return "" if zone == "Etc/UTC" and not words else "Its computer's clock shows UTC."

    def _computer(self, looks: dict) -> tuple[dict, str]:
        """Whether the AI gets a computer of its own, and why this PC cannot have one now."""
        reason = ""
        if looks["system"]["virtualisation"]["processor"] == "off":
            reason = (
                "This PC cannot run a second computer yet: the processor's virtualisation is off."
                " It is switched on in the PC's firmware (BIOS or UEFI), under a name like Intel"
                " VT-x, Intel Virtualization Technology, AMD-V or SVM Mode."
            )
        chosen = self.kept["values"].get("machine", {})
        return {"wanted": not reason, "firewall": True} | chosen, reason

    def _see_machine(self, _values, looks):
        computer, reason = self._computer(looks)
        wanted = computer["wanted"]
        shown = {"values": computer, "reason": reason, "notes": []}
        if wanted:
            shown["notes"] = [clock] if (clock := self._clock()) else []
            if self.kept.get("no_firewall"):
                shown["notes"].append(
                    "The firewall rules were not made. The computer is closed off without them;"
                    " they would be a second wall."
                )
        return shown, [_problem("wanted", reason)] if wanted and reason else [], True

    def _see_resources(self, values, looks):
        seen, tuning = looks["hardware"], self.kept.get("tuning", {})
        good = self._suits(looks)["level"] == "fits"
        most = seen["processor"]["threads"] or 1
        most_context, memory = self._contexts(looks)
        proposed = {
            "threads": min(most, engine.threads_proposed(seen["processor"]["cores"])),
            "context": max(
                (
                    size
                    for size in engine.CONTEXTS
                    if size <= min(most_context, engine.CONTEXTS[-1] if good else SMALL_CONTEXT)
                ),
                default=context_limits.MIN_WINDOW,
            ),
        }
        if self._nemo(self._model(looks)):
            proposed["context"] = context_limits.MIN_WINDOW
        size = hardware.machine_size(seen["processor"]["threads"], seen["memory"]["usable_gb"])
        shown = {
            "values": values or {},
            "proposed": proposed,
            "threads_most": most,
            "contexts": [size for size in engine.SIZES if size <= most_context],
            "context_least": context_limits.MIN_WINDOW,
            "context_most": most_context,
            "context_memory": memory,
            "card": "" if "row" in tuning else tuning.get("words", ""),
            "own_threads": strata.is_one(self._engine_part(looks)),
            "machine": {"cpus": size["cpus"], "memory_gb": size["memory_mb"] // 1024},
        }
        if tuning:
            tried = tuning["words"]
            if "speed" in tuning and "row" not in tuning:
                tried = f"Tried once: {tuning['speed']} tokens a second."
            shown["notes"] = [tried, tuning["note"]]
            shown["notes"] += [f"{row['what']}: {row['text']}" for row in self._limits()]
            shown["notes"] = [note for note in shown["notes"] if note]
        if self._server():
            shown["notes"] = ["Your own engine decides this itself."]
            return shown, [], True
        if not values:
            return shown, [], True
        problems = []
        if not 1 <= values["threads"] <= most:
            problems.append(_problem("threads", f"1 to {most} on this PC."))
        if not context_limits.MIN_WINDOW <= values["context"] <= most_context:
            words = f"{context_limits.MIN_WINDOW:,} to {most_context:,} tokens with this model."
            problems.append(_problem("context", words))
        return shown, problems, True

    def _contexts(self, looks: dict) -> tuple[int, dict]:
        """(the largest context of the chosen model, what one takes on this PC)."""
        listed = model_files.LISTED_MOST, model_files.LISTED_TOKEN
        if part := (model := self._model(looks)).get("part"):
            (most, each), need = listed, model_files.need_of(part, self.out.tools.parts)
        else:
            try:
                found = self._found(model["file"])
                (most, each), need = model_files.context_of(found), found.need
            except (Refused, model_files.NotAModel):
                return listed[0], {}
        return most, model_files.rooms(need, each, looks["hardware"])

    def _limits(self) -> list[dict]:
        """What the test of the user's own model file found that it cannot do."""
        rows = self.kept.get("tuning", {}).get("rows", []) if self._value("model", "file") else []
        return [row for row in rows if row["state"] != "works"]

    def _see_review(self, _values, _looks):
        return {"values": {}}, [], self._work()["state"] == "done"



    def _plan(self, folder: Path | None = None) -> Plan:
        looks, value, server = self.looks(), self._value, self._server()
        test = self.kept.get("test", {})
        if server and test.get("for") == server and "engine" in test:
            server = {**server, **test["engine"]}
        model = {} if server or self._keep_model else self._model(looks)
        fitting = ({"threads": 0, "context": 0} if self._keep_model
                   else self._see_resources(None, looks)[0]["proposed"])
        computer, _why = self._computer(looks)
        return Plan(
            data=self.data,
            folder=folder or Path(value("places", "folder") or self._proposed_folder()),
            product=self.product,
            engine=None if server or self._keep_model else self._engine_part(looks),
            keep_model=self._keep_model,
            server=server,
            model=model.get("part"),
            nemo=self._nemo(model),
            file=Path(model["file"]) if "file" in model else None,
            vision=Path(model["vision"]) if model.get("vision") else None,
            machine=computer["wanted"],
            firewall=computer["firewall"],
            threads=value("resources", "threads", fitting["threads"]),
            context=value("resources", "context", fitting["context"]),
            backups=value("preferences", "backups", ""),
            more=self.add,
        )

    def _review(self, steps: list[dict]) -> dict:
        plan, tools = self._plan(), self.out.tools
        listed = items(plan, tools, self._own())
        changes = self._changes(plan, listed)
        problems = [problem["text"] for step in steps for problem in step["problems"]]
        own = next((step for step in steps if step["id"] == "engine"), None)
        if own and not own["done"] and not own["problems"]:
            problems += own["notes"]
        there = self.out.place().machine if self.add else None
        if there is not None and there != plan.vm:
            problems.append(f"The AI's own computer lies in {there}, where setup did not put it.")
        for item in listed:
            item["agreed"] = self._agreed([item], {})
        left = sum(item["bytes_left"] for item in listed)
        return {
            "items": listed,
            "bytes_left": left,
            "bytes_spare": sum(
                item["bytes_left"] for item in listed if Path(item["to"]).name == "parts"
            ),
            "limits": self._limits() if self._work()["state"] == "done" else [],
            "space_needed": self._need_gb(str(plan.folder)) * GB,
            "changes": list(changes.values()),
            "key": _digest([self._agreement(listed), list(changes.values())]),
            "agreed": self._agreed(listed, changes),
            "problems": problems,
        }

    def _changes(self, plan: Plan, listed: list[dict]) -> dict[str, str]:
        """What is done besides loading: what it is -> how it is said."""
        changes = {"files": f"Files are put into {plan.folder}."}
        if plan.machine:
            changes["trial"] = (
                "An empty computer is started inside this PC for a few seconds, to see whether it"
                " can do that."
            )
        if plan.builds:
            changes["build"] = (
                "The AI's own computer is built and started once, with no way to the internet."
            )
        if listed:
            changes["makers"] = (
                "The files come from their makers' servers, and from others these pass on to."
            )
        if plan.nemo:
            changes["strata"] = "The installed Strata Terminal starts NemoChonk on this PC."
        if plan.strata:
            changes["strata"] = (
                "The model is made ready once with Strata's own tools from the archive in the list,"
                " as you, without an administrator. The result needs about 6.5 GB."
            )
        if plan.engine:
            changes["engine"] = "The engine is started once with the model and ended again."
        if plan.file:
            changes["own-model"] = (
                "Your own model file is then tried as a run will use it, with made-up text: tools,"
                " thinking, pictures and context."
            )
        if plan.server:
            words = self._received(plan.server)
            changes[words] = words
        asked = ["Microsoft's runtime"] if not self.out.tools.runtime()["installed"] else []
        asked += ["parts of Windows that its computer needs"] if plan.machine else []
        asked += ["firewall rules"] if plan.machine and plan.firewall else []
        if asked:
            changes["admin"] = (
                f"Windows may ask once for an administrator, for {', '.join(asked)}. You are told"
                " before it does."
            )
        return changes

    @staticmethod
    def _received(server: dict) -> str:
        if not setup_engine.is_program(server):
            return (
                f"The server at {server['url']} receives everything the model reads and writes."
                " This application never starts or ends it."
            )
        try:
            line = subprocess.list2cmdline(setup_engine.engine_of(server).line())
        except own_engine.EngineFileError as error:
            return f"Your own program cannot be started yet. {error}"
        return (
            f"Your own program is started and ended with each run: {line}. It receives everything"
            " the model reads and writes."
        )

    def _missing(self, references: dict[Path, set[str]]) -> list[str]:
        """What runs or models still need and this repair does not put back, and what helps."""
        plan, tools, said = self._plan(), self.out.tools, []
        if plan.machine and (file := machine.lost(plan.vm)):
            what, then = "A key to the AI's own computer", "use"
            again = "while runs use it"
            if file.name == machine.CLEAN:
                what, then = "The clean disk for new runs", "make new"
                again = "while older runs have a computer"
            said.append(
                f"{what} is missing and cannot be made again {again}: put {file} back from a copy"
                f" of yours, or {then} runs without a computer."
            )
        known, coming = {}, set()
        for name, part in tools.parts.items():
            if name.startswith(ENGINES):
                home = replace(plan, engine=name).engine_folder(tools.parts)
                programs = strata.PROGRAMS if strata.is_one(name) else (engine.PROGRAM,)
                known |= {home / program: part["title"] for program in programs}
            elif name.startswith("model-"):
                for one in (name, *part["needs"]):
                    files = tools.parts[one]["files"]
                    titles = {plan.models / file["name"]: part["title"] for file in files}
                    known = titles | known
        for name, folder in plan.wanted(tools):
            coming |= {folder / file["name"] for file in tools.parts[name]["files"]}
        if plan.engine and not plan.nemo:
            programs = strata.PROGRAMS if plan.strata else (engine.PROGRAM,)
            coming |= {plan.engine_folder(tools.parts) / program for program in programs}
        needed = set(references)
        if plan.strata and plan.model:
            made = plan.model.replace("model-", "strata-")
            results = ("dense.gguf", "pictures.gguf", "ranks.bin")
            folders = {file for file in needed if file.parent.name.startswith(f"{made}-")}
            coming |= {f for f in folders if f.parent.parent == plan.models and f.name in results}
        for file in sorted(needed - coming):
            if not file.is_file():
                source = ", ".join(sorted(references[file]))
                action = (
                    f"Add “{known[file]}” again with “Add a model”."
                    if file in known
                    else "Restore the file at that location."
                )
                said.append(f"The file {file} is missing for {source}. {action}")
        return said

    @staticmethod
    def _agreement(listed: list[dict]) -> list:
        """What the user says yes to. How much of it is loaded already makes no difference."""
        fixed = ("id", "maker", "version", "licence", "from", "to", "note")
        return [[item[name] for name in fixed] for item in listed]

    def _agreed(self, listed: list[dict], changes: dict[str, str]) -> bool:
        """Also when less is wanted now than was agreed to, or when only the words are others. What
        the user has himself is not loaded, so it needs no yes; where files are put stands in the
        list."""
        given = self.kept.get("consent")
        if not given:
            return False
        before = {name for words in given["changes"] for name in self._meant(words)}
        loads = [item for item in listed if not item["own"]]
        now = json.loads(json.dumps(self._agreement(loads)))
        return all(one in given["items"] for one in now) and changes.keys() - {"files"} <= before

    @classmethod
    def _meant(cls, words: str) -> list[str]:
        """What a yes was given to: its name, or the words of 1.0.0."""
        return [words, *(name for start, name in cls.WORDED.items() if start in words)]



    def _do_step(self, given: dict) -> None:
        name, values = given.get("step"), given.get("values")
        if name not in self.steps or name == "review" or not isinstance(values, dict):
            raise ValueError
        if self.working():
            raise Refused(SETUP_WORKS)
        try:
            kept = getattr(self, "_take_" + name)(values)
        except (KeyError, TypeError):
            raise ValueError from None
        with self._changed:
            chosen = {k: v for k, v in self.kept["values"].items() if k != name}
            self._note(
                values=self._fitting(name, chosen if kept is None else {**chosen, name: kept})
            )
            if name == "engine" and self._keep_model:
                self._keep_model = None
                self.steps = tuple(s for s in ADDED if s != "machine" or s in self.steps)
            if name == "resources":
                self._note(tuning=None)
            self._note(ended=None)
            self.work = None
        self._new()

    def _fitting(self, name: str, values: dict) -> dict:
        """What was chosen last takes the place of an engine or a model that does not go with it."""
        engine, model = values.get("engine"), values.get("model")
        if name not in ("engine", "model") or not engine or not model:
            return values
        same = "part" in engine and strata.is_one(engine["part"]) == (self._kind(model) == "strata")
        other = "model" if name == "engine" else "engine"
        return values if same else {k: v for k, v in values.items() if k != other}

    @staticmethod
    def _typed(values: dict, **kinds) -> dict:
        """Exactly these fields, each of its type."""
        if values.keys() != kinds.keys():
            raise ValueError
        for name, kind in kinds.items():
            if type(values[name]) is not kind and not (
                isinstance(kind, tuple) and type(values[name]) in kind
            ):
                raise ValueError
        return dict(values)

    def _take_welcome(self, values):
        agreed = self._typed(values, agreed=bool)["agreed"]
        texts = _digest([_text(name) for name in ("terms", "licence", "privacy")])
        return {"texts": texts} if agreed else None

    def _take_places(self, values):
        folder = self._typed(values, folder=str)["folder"].strip()
        if folder and not self._path_problems(folder) and not self.out.writable(folder):
            raise Refused("Nothing can be written into this folder. Choose another one.")
        return {"folder": str(Path(folder))} if folder else None

    def _take_engine(self, values):
        if "part" in values:
            part = self._typed(values, part=str)["part"]
            if part not in self.out.tools.parts or not part.startswith(ENGINES):
                raise ValueError
            return {"part": part}
        return setup_engine.taken(values, self._typed)

    def _take_model(self, values):
        """One of the list, or where the user's own is: a file, or a folder that has one."""
        parts = self.out.tools.parts
        if "part" in values:
            kept = self._typed(values, part=str)
            if kept["part"] not in parts or not kept["part"].startswith("model-"):
                raise ValueError
            pieces = (kept["part"], *parts[kept["part"]]["needs"])
            self._note(own={k: v for k, v in self._own().items() if k not in pieces})
            return kept
        given = {"vision": None, **values}
        given = self._typed(given, path=str, vision=(str, type(None)))
        found = self._found(given["path"])
        self._note(own=self._own() | {part: str(at) for part, at in found.own.items()})
        if found.kind == "offered":
            return {"part": found.part}
        vision = found.files.get("pictures", "") if given["vision"] is None else given["vision"]
        return {"file": str(found.files["model"]), "vision": str(vision).strip().strip('"')}

    def _take_machine(self, values):
        return self._typed(values, wanted=bool, firewall=bool)

    def _take_resources(self, values):
        return self._typed(values, threads=int, context=int)

    def _do_look(self, _given: dict) -> None:
        with self._changed:
            self._looks = None
        self.looks()
        self._new()

    def _do_file(self, given: dict) -> None:
        """A file of the user's own for a part, with the same hash: used instead of a download."""
        kept = self._typed(given, part=str, path=str)
        if self.working():
            raise Refused(SETUP_WORKS)
        part = self.out.tools.parts.get(kept["part"])
        if part is None:
            raise ValueError
        if kept["path"] and not Path(kept["path"]).exists():
            raise Refused("There is no such file.")
        if part["kind"] != "files" and len(part["files"]) != 1:
            raise ValueError
        with self._changed:
            own = {k: v for k, v in self.kept.get("own", {}).items() if k != kept["part"]}
            self._note(own={**own, kept["part"]: kept["path"]} if kept["path"] else own)
        self._new()

    def _do_test(self, given: dict) -> None:
        """Of the user's own engine. `start`: the yes to a program, for exactly what was shown.
        `secret`: what the server asks for; it goes into Windows' protected storage only."""
        values, secret = self.kept["values"].get("engine") or {}, given.get("secret", "")
        if type(secret) is not str or not re.fullmatch("[!-~]{0,500}", secret):
            raise Refused("The key may hold only letters, digits and signs, without spaces.")
        if "start" in given:
            if not setup_engine.is_program(values):
                raise ValueError
            try:
                start = setup_engine.shown_start(values, self.data)
            except own_engine.EngineFileError as error:
                raise Refused(str(error)) from None
            if given["start"] != start["key"]:
                raise Refused("What was shown has changed. Please look at it once more.")
            if problems := self._server_problems(values):
                raise Refused(problems[0]["text"])
            self._tests(values, values, start, secret)
            return
        model, url = given.get("model", ""), given.get("url")
        if type(url) is not str or type(model) is not str:
            raise ValueError
        try:
            endpoint.origin(url)
        except ValueError as error:
            raise Refused(str(error)) from None
        same = values if (values.get("url"), values.get("model")) == (url, model) else {}
        same = {} if setup_engine.is_program(same) else same
        self._tests({"url": url, "model": model}, same, None, secret)

    def _tests(self, asked: dict, same: dict, start: dict | None, secret: str) -> None:
        with self._changed:
            if self._testing or (start and self.working()):
                raise Refused("A test is still going on." if self._testing else SETUP_WORKS)
            self._testing, self._trying = True, start is not None
        kept = {"for": same, **({"key": start["key"]} if start else {})}
        self._note(test={"state": "working", "models": [], "text": "", **kept})
        self._new()
        threading.Thread(target=self._test, args=(asked, kept, start, secret), daemon=True).start()

    def _test(self, asked: dict, kept: dict, start: dict | None, secret: str) -> None:
        try:
            result = self._asked_engine(asked, kept["for"], start, secret)
        except Exception as error:
            result = {"state": "failed", "models": [], "text": f"{type(error).__name__}: {error}"}
        with self._changed:
            self._testing = self._trying = False
            values = result.pop("values", None)
            if values is not None and self.kept["values"].get("engine") == kept["for"]:

                self._note(values={**self.kept["values"], "engine": values})
                kept = kept | {"for": values}
                if start:
                    kept["key"] = setup_engine.shown_start(values, self.data)["key"]
            self._note(test={**kept, **result})
        self._new()

    def _asked_engine(self, asked: dict, same: dict, start: dict | None, secret: str) -> dict:
        secret = secret or self._kept_key(asked["url"], start)
        model, extra = asked["model"], (secret,) if secret else ()
        if start:
            given = (start, model, same["context"], same["vision"], *extra)
            good, words, *more = self.out.own_engine(*given)
            models = more[0]["models"] if more else []
            if good and more and not more[0]["asks"]["model"]:
                return {"state": "listed", "models": models, "text": words}
        else:
            good, said, *_ = self.out.server(asked["url"], "", None, False, *extra)
            models = said.splitlines() if good else []
            if not good or not model:
                words = "The server answers. Now choose its model." if good else said
                return {"state": "listed" if good else "failed", "models": models, "text": words}
            given = (asked["url"], model, same.get("context"), same.get("vision", False), *extra)
            good, words, *more = self.out.server(*given)
        answer = more[0] if more else {}
        rows = {"found": answer["rows"]} if answer.get("rows") else {}
        if not good:
            return {"state": "failed", "models": models, "text": words, **rows}
        words = words if answer else "The model answered and used a tool."
        told = {"state": "good", "models": models, "text": words, **rows}
        return told | (self._keep_engine(same, start, secret, answer) if same else {})

    def _kept_key(self, url: str, start: dict | None) -> str:
        """The key given earlier for this very engine. It never goes to the page."""
        wanted = start["start"] if start else None
        same = (
            one
            for one in own_engine.known(self._engines)
            if (one.asks["url"], one.start) == (url, wanted)
        )
        return next(filter(None, (own_engine.key_of(one, self._engines) for one in same)), "")

    def _keep_engine(self, same: dict, start: dict | None, secret: str, answer: dict) -> dict:
        """The engine's file and the yes, once it passed. A server that needs neither has none."""
        values = {**same, **answer.get("asks", {})}
        engine = setup_engine.engine_of(values, answer.get("found"))
        said = {"values": values}
        if start or engine.found or secret:
            system.private_folder(self.data / "storage")
            seen = own_engine.seen(engine) if start else {}
            if start and seen != start["seen"]:
                raise Refused("The program's file changed during the test. Please test it again.")
            path = own_engine.write(self._engines, engine, seen, secret)
            said["engine"] = {"engine_file": str(path), "engine_sha256": engine.digest}
            said["secret"] = bool(own_engine.key_of(engine, self._engines))
        return said

    def _do_install(self, given: dict) -> None:
        """The one yes: to the terms, if `agreed`, and to exactly the list that has this key."""
        if self.working():
            raise Refused("Setup is at work already.")
        with self._changed:
            looks = self.looks()
            if given.get("agreed") is True and "welcome" in self.steps:
                values = self.kept["values"] | {"welcome": self._take_welcome({"agreed": True})}
                self._note(values=values)
            steps = {name: self._step(name, looks) for name in self.steps}
            review = self._review(list(steps.values()))
            if review["problems"]:
                raise Refused(" ".join(review["problems"]))
            if "welcome" in steps and not steps["welcome"]["done"]:
                raise Refused("Read the terms and tick the box first.")
            if given.get("key") != review["key"]:
                raise Refused("The list has changed. Please look at it once more.")
            changes = self._changes(self._plan(), review["items"])
            changes = [changes["files"], *changes]
            agreed = {"items": self._agreement(review["items"]), "changes": changes}
            self._note(consent=agreed, values=self._as_proposed(looks))
            self._start_work()

    def _as_proposed(self, looks: dict) -> dict:
        """The choices with all that was left as proposed: a drive that fills up meanwhile, or a
        card that is busy, changes none of it any more."""
        plan, kept = self._plan(), self.kept["values"]
        taken = {"places": {"folder": str(plan.folder)}, "machine": self._computer(looks)[0]}
        if not self._server() and not self._keep_model:
            taken |= {"engine": {"part": plan.engine}, "model": self._model(looks)}
            taken["resources"] = {"threads": plan.threads, "context": plan.context}
        return taken | kept

    def _go_on(self) -> None:
        """After a restart, what was agreed to goes on by itself."""
        self._busy = True
        threading.Thread(target=self._go_on_now, daemon=True).start()

    def _go_on_now(self) -> None:
        try:
            state = self.state()
            review, terms = state["review"], state["steps"][0]
            with self._changed:
                good = terms["done"] or terms["id"] != "welcome"
                if good and review["agreed"] and not review["problems"]:
                    self._start_work()
        finally:
            self._busy = False
            self._new()

    def _start_work(self) -> None:
        self._note(going=True, ended=None, first_error=None)
        self.work = self._make_work(self._work_changed)
        self.work.start()
        self._new()

    def _make_work(self, changed: Callable) -> Work:
        plan = replace(self._plan(), own=self._own())
        return Work(plan, self.kept, self.out.tools, self._note, changed)

    def _work_changed(self) -> None:
        work = self.work
        if work is not None and work.state == "done" and self.kept.get("ended") != "done":
            self._note(ended="done")
            self._ready()
        self._new()

    def _ready(self) -> None:
        """All is installed. What the program loaded only to be unpacked goes, by its own record of
        that (ours.py), and the application opens, unless there is something to be read first."""
        loaded = leftovers(self._plan(), self.out.tools)
        for folder in {file.parent for file in loaded}:
            ours.delete(folder, loaded)
        agreed = self._step("welcome", self.looks())["done"]
        if agreed and not self.add and not self._limits():
            self._note(again_for=None)
            self._open_first()

    def _do_pause(self, _given: dict) -> None:
        self._note(going=False)
        until = time.monotonic() + ANSWER_SECONDS * 10
        while self.work is not None and self.work.alive() and time.monotonic() < until:
            self.work.stop()
            time.sleep(0.1)

    def _do_admin(self, given: dict) -> None:
        kept = self._typed(given, key=str, approve=bool)
        if self.work is None or not self.work.approve(kept["key"], kept["approve"]):
            raise Refused("This question is no longer open.")



    def _do_back(self, _given: dict) -> None:
        """Out of a setup that was opened again, to the runs."""
        with self._changed:
            if not self.add:
                raise Refused("There are no runs yet.")
            if self.working():
                raise Refused("Setup is at work. Stop it first.")
            self._opening, self._busy = "Your runs are being opened.", True
            self._note(first_error=None)
        self._new()
        threading.Thread(target=self._back, daemon=True).start()

    def _back(self) -> None:
        why = ""
        try:
            self._note(adding=None, going=None, again_for=None)
            if not self.out.place().problem and self._starts_again():
                return None
        except (Refused, OSError) as error:
            why = str(error)
        self._busy = False
        if why:
            self._opening = ""
            with suppress(OSError):
                self._note(adding=True, first_error=why)
            return self._new()
        self._begin("")
        return None

    def _do_begin(self, _given: dict) -> None:
        if self.add:
            raise Refused("The first run is there already.")
        with self._changed:
            if self.working():
                raise Refused("Setup is still at work.")
            if self._work()["state"] != "done":
                raise Refused("Not everything is installed yet.")
            self._note(again_for=None)
            self._open_first()

    def _open_first(self) -> None:
        self._note(first=True, first_error=None)
        self._opening, self._busy = "Everything is installed. The application opens now.", True
        self._new()
        threading.Thread(target=self._first, daemon=True).start()

    def _first(self) -> None:
        name, why = "", ""
        while self.work is not None and self.work.alive():
            time.sleep(0.05)
        try:
            values = self._first_values()
            name, approved = values["name"], self._made_as_chosen(values)
            if approved is None:
                self._write_place()
                if self._starts_again():
                    return
                self._same_model()
                machine = self._machine_of(values)
                self.out.prepare(self.data, values, machine)
                approved = self.out.approved(self.data, values, machine)
        except WorkError as error:
            said = told(error.kind, str(error))
            why = f"{said['text']} {said['next']}"
        except Refused as error:
            why = str(error)
        except Exception as error:
            why = f"The first run could not be made: {getattr(error, 'strerror', None) or error}"
            why = " ".join(SAY["space"]) if full(error) else why
        self._busy = False
        if why:
            self._opening = ""
            with suppress(OSError):
                self._note(first=False, first_error=why)
            self._new()
            return
        self._begin(name, approved)

    def _first_values(self) -> dict:
        """What the first run is made with: what 1.0.0 asked for, or what every new run has. All of
        it can be changed on its page before it is started."""
        new, with_machine = first_run.NEW_RUN["draft"], self._computer(self.looks())[0]["wanted"]
        values = self.kept["values"].get("first_run")
        if values is None:
            values = {"name": new["name"], "opening": None, "machine": with_machine}
            values["pause_minutes"] = new["max_sleep_seconds"] // MINUTE
            values["communication"] = usual_communication(with_machine)
        elif values["machine"] and not with_machine:
            values = {**values, "machine": False}
            values["communication"] = usual_communication(False)
        self._note(values={**self.kept["values"], "first_run": values})
        return values

    def _write_place(self) -> None:
        write_place(self.data, self._make_work(lambda: None).place(), self.out.tools)

    def _starts_again(self) -> bool:
        """This program read the place file when it started. Has it changed since, the host has to
        start once more, but never twice for the same file."""
        now = self.out.place()
        if now.problem:
            raise Refused(f"It could not be written down where everything is: {now.problem}.")
        if now == self.out.placed():
            return False
        text = _digest((self.data / "place.txt").read_text("utf-8"))
        if self.kept.get("again_for") == text:
            raise Refused(
                "The program started again and still does not know where everything is. Close it"
                " with Quit in the icon's menu and open it once more."
            )
        self._note(again_for=text)
        time.sleep(ANSWER_SECONDS)
        self._busy = False
        if left := self._again():
            self._note(again_for=None)
            raise Refused(f"The program has to start again, but still at work is: {left[0]}.")
        return True

    def _made_as_chosen(self, values: dict) -> str | None:
        """The sha256 of the first run's settings if it is there as the choices are now. One that
        was made and never opened makes room when they have changed since: with other settings
        than the chosen ones it could never be opened."""
        if not first_run.ready(self.data):
            return None
        made, with_machine = first_run.settings(self.data)
        if with_machine == values["machine"]:
            self._same_model()
            if made == self.out.approved(self.data, values, self._machine_of(values)):
                return made
        if not first_run.put_aside(self.data):
            raise Refused(
                "The first run was made with other choices and holds something already, so it stays"
                " as it is. Choose again what you had chosen, then it opens."
            )
        return None

    def _same_model(self) -> None:
        """The run gets the very file that was compared with its hash, or none."""
        if self._make_work(lambda: None).model_changed():
            self.work = None
            self._note(ended=None)
            raise Refused(
                "The model's file has changed since it was checked. Press “Continue”: it is checked"
                " again."
            )

    @staticmethod
    def _machine_of(values: dict):
        if not values["machine"]:
            return None
        from harness.run_machine import RunMachine

        with_machine = RunMachine(first_run.NEW_RUN["settings"] | hardware.new_machine())
        if why := with_machine.problem():
            raise Refused(why)
        return with_machine
