"""The first-time setup: its steps, what was chosen in them, and what its page is told.

The background host makes one Setup while no run exists and gives it to the front, which serves
only the routes below. Every choice and every finished piece of work is written to
<data>\\host\\setup.json
at once, so a restart goes on where it was. The long work is setup_work.py's; it begins only with
the consent of the review step, given for the very list that was shown.

    GET  /                          the page (ui/static/setup.html)
    GET  /api/setup?after=N         the whole state, at once when its number is not N
    GET  /api/setup/text?name=...   a text: terms, privacy, licence, components
    POST /api/setup/<action>        step look test file install pause admin tidy begin back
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
from functools import cached_property
from http import HTTPStatus
from pathlib import Path

from app import engine, first_run, hardware, machine, setup_engine, strata, system
from app.setup_work import (
    MARK,
    OURS,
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
from harness import backup_places, endpoint, own_engine, place
from harness.run_draft import MINUTE, DraftError, DraftValues, usual_communication

ROOT = Path(__file__).resolve().parents[1]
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
ACTIONS = ("step", "look", "test", "file", "install", "pause", "admin", "tidy", "begin", "back")
ENGINES = ("llama-", strata.KIND)
JSON, HTML = "application/json; charset=utf-8", "text/html; charset=utf-8"
STEPS = (
    *("welcome", "pc", "places", "engine", "model", "machine", "resources", "review"),
    *("preferences", "remote", "first_run"),
)
HOLD_SECONDS, ANSWER_SECONDS = 20.0, 0.7
GB = hardware.GB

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
    copies: Callable = backup_places.problems
    closes: Callable = backup_places.can_close
    system: Callable = system.look
    hardware: Callable = hardware.look
    server: Callable = setup_engine.ask_server
    own_engine: Callable = setup_engine.ask_program
    sign_in: Callable = _sign_in
    signs_in: Callable = _signs_in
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
        self._testing = self._trying = False
        self.work: Work | None = None
        self.kept = self._read()
        self.add, self.steps = add, STEPS
        if add:
            self._open_again()
        if self.kept.get("first") and not add:
            self._open_first()
        elif self.kept.get("going"):
            self._go_on()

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
            return {
                "seq": self._seq,
                "product": {name: self.product[name] for name in ("name", "version")},
                "step": next((step["id"] for step in steps if not step["done"]), None),
                "steps": steps,
                "review": self._review(steps),
                "work": self._work(),
                "adding": self.add,
                "missing": self._missing() if self.add else [],
                "opening": self._opening,
                "opening_error": self.kept.get("first_error", ""),
            }

    def looks(self) -> dict:
        """The look at this PC, made once and again on request."""
        if self._looks is None:
            made = {"system": self.out.system(), "hardware": self.out.hardware()}
            made["sign_in"] = self.out.signs_in(self.product["name"])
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
                "the model engine (llama.cpp), which is not signed by its maker",
                "QEMU, which runs the model's machine",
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
        if guard is None:
            notes.append("It is not known whether Smart App Control is on.")
        if not seen["vc_runtime"]["installed"]:
            notes.append("Microsoft's Visual C++ runtime is missing. It is loaded and offered.")
        texts = _digest([_text(name) for name in ("terms", "licence", "privacy")])
        agreed = bool(values) and values.get("texts") == texts
        shown = {
            "values": {"agreed": agreed},
            "windows": seen["windows"],
            "smart_app_control": guard,
            "runtime": seen["vc_runtime"],
            "blocked": blocked,
            "texts": list(TEXTS),
            "notes": notes,
        }
        return shown, problems, agreed

    def _see_pc(self, values, looks):
        seen = looks["hardware"]
        part = self.out.tools.parts[self._model_part(looks)]
        return (
            {
                "values": {"seen": bool(values)},
                **{name: seen[name] for name in ("processor", "memory", "graphics", "drives")},
                "sum": self._sum(part, looks),
            },
            [],
            bool(values),
        )

    def _sum(self, part: dict, looks: dict) -> dict:
        seen, parts = looks["hardware"], self.out.tools.parts
        if part.get("engine") == "strata":
            vision = sum(f["size"] for f in parts["strata-pictures"]["files"]) / GB
            given = (part["held_gb"], vision, part["beside_gb"])
            found = hardware.memory_sum(seen["memory"]["usable_gb"], seen["graphics"], *given)
            items = [
                ("context and Strata itself" if n == "context" else n, gb)
                for n, gb in found["items"]
            ]
            return found | {"items": items}
        sizes = [sum(f["size"] for f in p["files"]) / GB for p in (part, parts["vision"])]
        return hardware.memory_sum(seen["memory"]["usable_gb"], seen["graphics"], *sizes)

    def _see_places(self, values, looks):
        folder = (values or {}).get("folder", "")
        shown = {"values": {"folder": folder}, "proposed": self._proposed_folder()}
        shown["need_gb"] = need = self._need_gb(folder or shown["proposed"])
        drive = (folder or shown["proposed"])[:2].upper()
        free = (d["free_gb"] for d in looks["hardware"]["drives"] if d["drive"] == drive)
        shown["free_gb"] = next(free, None)
        if not folder:
            return shown, [], False
        problems = [_problem("folder", text) for text in self._folder_problems(folder, need)]
        return shown, problems, True

    def _proposed_folder(self) -> str:
        if not self._path_problems(str(self.data)):
            return str(self.data)
        name = "".join(c for c in self.product["name"] if c.isascii() and c.isalnum())
        return f"C:\\{name}-data"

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
        if path.is_relative_to(ROOT.parent) or path.is_relative_to(self.data):
            return ["This folder belongs to the program itself. Choose another one."]
        try:
            marked = (path / MARK).read_text("utf-8").split("\n")[0].strip()
        except (OSError, ValueError):
            marked = ""
        if marked != self.product["id"]:
            there = [name for name in OURS if (path / name).exists()]
            if there or marked:
                what = f"a folder {there[0]!r}" if there else "the files of another program"
                problems.append(f"There is already {what} in it. Choose or make an empty folder.")
        return problems

    def _need_gb(self, folder: str) -> int:
        """What this drive has to have free now: what is left to load, and the room beside it."""
        plan = self._plan(Path(folder))
        built = self.kept.get("ended") == "done" or (self.add and "machine" not in self.steps)
        left = 0 if built else self._left_bytes(plan) / GB
        if plan.strata and not built:
            made = self.out.tools.parts[plan.model]["made_bytes"] if plan.model else 0
            left += (made + strata.BESIDE_BYTES) / GB
        if plan.machine:
            return math.ceil(left + (0 if built else BUILT_GB) + GROWTH_GB)
        return math.ceil(left + (0 if built else WITHOUT_BUILT_GB) + WITHOUT_GROWTH_GB)

    def _left_bytes(self, plan: Plan) -> int:
        return sum(item["bytes_left"] for item in items(plan, self.out.tools, self._own()))

    def _own(self) -> dict:
        own = dict(self.kept.get("own", {}))
        if folder := self._value("model", "folder"):
            part = self._value("model", "part")
            own.setdefault(part, folder)
        return own

    def _engine_part(self, looks: dict) -> str:
        return self._value("engine", "part") or self._proposed_engine(looks)

    def _proposed_engine(self, looks: dict) -> str:
        """Strata where this PC's card and memory suit it, else llama.cpp for its card. A repair
        proposes nothing new."""
        parts, seen = self.out.tools.parts, looks["hardware"]
        found, _why = strata.fitting(seen, parts)
        packs = [name for name, part in parts.items() if part.get("engine") == "strata"]
        fits = found and any(self._fits(name, looks) for name in packs)
        return found if fits and not self.add else seen["engine_parts"][-1]

    @staticmethod
    def _engine_note(name: str) -> str:
        if strata.is_one(name):
            return (
                "For an NVIDIA card with 12 GB or more. Not tried yet with every card: it is"
                " started once here, and how fast it is on this PC is said then."
            )
        return "" if "cuda" in name else "not measured: may be slow or not fit"

    def _see_engine(self, values, looks):
        parts, best = self.out.tools.parts, self._proposed_engine(looks)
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

        shown["otherwise"] = looks["hardware"]["engine_parts"][-1]
        shown["why"] = strata.fitting(looks["hardware"], parts)[1]
        shown |= {"lines": setup_engine.LINES, "mine": self._mine()}
        if not values:
            return shown, [], False
        if "part" in values:
            return shown, [], True
        problems = self._server_problems(values)
        good = bool(test) and test["state"] == "good" and test["for"] == values
        if setup_engine.is_program(values):
            try:
                shown["start"] = setup_engine.shown_start(values, self.data)
                good = good and test.get("key") == shown["start"]["key"]
            except own_engine.EngineFileError as error:
                field_name = PROGRAM_FIELDS.get(str(error).partition(":")[0], "program")
                problems.append(_problem(field_name, str(error)))
        if not problems and not good:
            shown["notes"] = ["The server has to pass the test first."]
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

    def _model_part(self, looks: dict) -> str:
        kept = self._value("model", "part")
        return kept if kept in self._models(looks) else self._proposed_model(looks)

    def _models(self, looks: dict) -> list[str]:
        """The models of the list that the chosen engine can use."""
        kind = "strata" if strata.is_one(self._engine_part(looks)) else None
        parts = self.out.tools.parts
        return [n for n in parts if n.startswith("model-") and parts[n].get("engine") == kind]

    def _proposed_model(self, looks: dict) -> str:
        models = self._models(looks)
        fitting = [name for name in models if self._fits(name, looks) is not False]
        return (fitting or models)[0]

    def _fits(self, name: str, looks: dict) -> bool | None:
        part = self.out.tools.parts[name]
        found, card = self._sum(part, looks), hardware.best_card(looks["hardware"]["graphics"])
        if card and card["memory_gb"] < part.get("card_gb", 0):
            return False
        return None if found["have_gb"] is None else found["need_gb"] <= found["have_gb"]

    def _lacking(self, part: dict, looks: dict) -> str:
        """What this PC has too little of for this model, by the figures _fits decides with."""
        found, card = self._sum(part, looks), hardware.best_card(looks["hardware"]["graphics"])
        least, need, have = part.get("card_gb", 0), found["need_gb"], found["have_gb"]
        words, small = [], bool(card) and card["memory_gb"] < least
        if small:
            has = round(card["memory_gb"])
            words = [f"It needs a graphics card with {round(least)} GB; yours has {has} GB."]
        if not small or (have is not None and need > have):
            here = "an unknown amount" if have is None else f"{have:g} GB"
            words.append(
                f"It needs about {need:g} GB of memory and free card memory together; here is {here}."
            )
        return " ".join(words)

    def _see_model(self, values, looks):
        options = []
        ours = self._models(looks)
        for name, part in self.out.tools.parts.items():
            if name in ours:
                options.append(
                    {
                        "id": name,
                        "title": part["title"],
                        "bytes": sum(file["size"] for file in part["files"]),
                        "note": part["remark"],
                        "fits": self._fits(name, looks),
                        "why": self._lacking(part, looks),
                    }
                )
        shown = {
            "values": values or {},
            "proposed": self._proposed_model(looks),
            "options": options,
            "own": not strata.is_one(self._engine_part(looks)),
        }
        if self._value("engine", "url"):
            shown["notes"] = ["Your own model server brings its model."]
            return shown, [], True
        if not shown["own"]:
            shown["notes"] = [
                "Once loaded, it is made ready for Strata on this PC. That needs about 6.5 GB more."
            ]
        if not values or ("file" not in values and values["part"] not in ours):
            return shown | {"values": {}}, [], False
        if "file" in values and not shown["own"]:
            words = "Strata cannot use a .gguf file. Choose a model of the list, or llama.cpp."
            return shown, [_problem("file", words)], True
        if "file" in values:
            shown["notes"] = [
                "Your own file is tried while it is installed. What it cannot do is said then."
            ]
        return shown, self._model_problems(values), True

    def _model_problems(self, values: dict) -> list[dict]:
        if "file" in values:
            found = []
            for name in ("file", "vision"):
                if values[name] or name == "file":
                    found += [_problem(name, text) for text in _not_a_model(values[name])]
            return found
        if folder := values["folder"]:
            specs = self.out.tools.parts[values["part"]]["files"]
            lacking = [s["name"] for s in specs if not (Path(folder) / s["name"]).is_file()]
            if lacking:
                return [_problem("folder", f"Not found there: {', '.join(lacking)}.")]
        return []

    @cached_property
    def _zone(self) -> tuple[str, str]:
        """This PC's time zone for a machine, and what is to be known of its clock. Asked once."""
        return self.out.tools.zone()

    def _clock(self) -> str:
        """What is to be known of the clock of the machine, whether it is built yet or not."""
        if "clock" in self.kept:
            return self.kept["clock"]
        zone, words = self._zone
        if not machine.built(self._plan().vm):
            return words

        return "" if zone == "Etc/UTC" and not words else "The machine's clock shows UTC."

    def _see_machine(self, values, looks):
        state = looks["system"]["virtualisation"]["processor"]
        reason = ""
        if state == "off":
            reason = (
                "The processor's virtualisation is off. It is switched on in the PC's firmware"
                " (BIOS or UEFI), under a name like Intel VT-x, Intel Virtualization Technology,"
                " AMD-V or SVM Mode. You can also go on without a machine."
            )
        values = values or {}
        shown = {"values": values, "reason": reason, "processor": state}
        wanted = values.get("wanted")
        if wanted is False:
            shown["notes"] = [
                "The run then has its memory, notes and messages, but no web and no desktop. You"
                " can add a machine for later runs: Settings, Application, Add or repair."
            ]
        elif wanted:
            shown["notes"] = [clock] if (clock := self._clock()) else []
            if self.kept.get("no_firewall"):
                shown["notes"].append(
                    "The firewall rules were not made. The machine is closed off without them; they"
                    " would be a second wall."
                )
        return shown, [_problem("wanted", reason)] if wanted and reason else [], bool(values)

    def _see_resources(self, values, looks):
        seen, tuning = looks["hardware"], self.kept.get("tuning", {})
        roomy = self._sum(self.out.tools.parts[self._model_part(looks)], looks)
        good = roomy["verdict"] == "as recommended"
        most = seen["processor"]["threads"] or 1
        proposed = {
            "threads": min(most, engine.threads_proposed(seen["processor"]["cores"])),
            "context": engine.CONTEXTS[-1] if good else SMALL_CONTEXT,
        }
        size = hardware.machine_size(seen["processor"]["threads"], seen["memory"]["usable_gb"])
        shown = {
            "values": values or {},
            "proposed": proposed,
            "threads_most": most,
            "contexts": list(engine.CONTEXTS),
            "card": "" if "row" in tuning else tuning.get("words", ""),
            "own_threads": strata.is_one(self._engine_part(looks)),
            "machine": {"cpus": size["cpus"], "memory_gb": size["memory_mb"] // 1024},
        }
        if tuning:
            tried = f"Tried once: {tuning['speed']} tokens a second."
            shown["notes"] = [tuning["words"] if "row" in tuning else tried, tuning["note"]]
            shown["notes"] += [f"{row['what']}: {row['text']}" for row in self._limits()]
            shown["notes"] = [note for note in shown["notes"] if note]
        if self._value("engine", "url"):
            shown["notes"] = ["Your own model server decides this itself."]
            return shown, [], True
        if not values:
            return shown, [], False
        problems = []
        if not 1 <= values["threads"] <= most:
            problems.append(_problem("threads", f"1 to {most} on this PC."))
        if values["context"] not in engine.CONTEXTS:
            problems.append(_problem("context", "Choose one of the sizes offered."))
        return shown, problems, True

    def _limits(self) -> list[dict]:
        """What the test of the user's own model file found that it cannot do."""
        rows = self.kept.get("tuning", {}).get("rows", []) if self._value("model", "file") else []
        return [row for row in rows if row["state"] != "works"]

    def _see_review(self, _values, _looks):
        return {"values": {}}, [], self._work()["state"] == "done"

    def _see_preferences(self, values, looks):
        settings = self._settings()
        shown = {
            "start_with_windows": looks["sign_in"],
            "keep_awake": settings.get("keep_awake", True),
            "theme": settings.get("theme", "auto"),
            "backups": self._value("preferences", "backups", ""),
        }
        notes = []
        if looks["sign_in"] == OTHER:
            shown["start_with_windows"] = False
            notes = ["Another copy of this program starts with Windows. That stays as it is."]
        problems = []
        if shown["backups"]:
            home = Path(self._value("places", "folder") or self._proposed_folder())
            found = self.out.copies(shown["backups"], apart=(self.data, ROOT.parent), home=home)
            if self.add and shown["backups"] == str(self.out.placed().backups):
                notes, found = notes + found, []
            problems = [_problem("backups", text) for text in found]
            if self.out.closes(Path(shown["backups"])) is False:
                notes = [*notes, backup_places.OPEN]
        return {"values": shown, "notes": notes}, problems, bool(values)

    def _settings(self) -> dict:
        try:
            found = json.loads((self.data / "settings.json").read_text("utf-8"))
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError):
            return {}

    def _see_remote(self, values, _looks):
        return {"values": {"later": bool(values)}}, [], bool(values)

    def _see_first_run(self, values, _looks):
        new = first_run.NEW_RUN
        with_machine = bool(self._value("machine", "wanted"))
        shown = {
            "values": values or {},
            "proposed": {
                "name": new["draft"]["name"],
                "opening": None,
                "pause_minutes": new["draft"]["max_sleep_seconds"] // MINUTE,
                "machine": with_machine,
                "communication": usual_communication(with_machine),
            },
            "suggested": new["opening"]["text"].strip("\n"),
            "words": new["words"],
        }
        if not values:
            return shown, [], False
        problems = []
        try:
            DraftValues(values["name"], "", values["pause_minutes"] * MINUTE)
        except DraftError as error:
            problems.append(_problem("name" if "name" in str(error) else "pause", str(error)))
        try:
            how = values.get("communication", "start")
            DraftValues("A run", communication=how, machine=values["machine"])
        except DraftError as error:
            problems.append(_problem("communication", str(error)))
        if values["opening"] is not None:
            try:
                first_run.check_opening(values["opening"])
            except ValueError as error:
                problems.append(_problem("opening", str(error)))
        if values["machine"] and not with_machine:
            problems.append(_problem("machine", "No machine is set up."))
        return shown, problems, True



    def _plan(self, folder: Path | None = None) -> Plan:
        looks, value = self.looks(), self._value
        server = self.kept["values"].get("engine") if value("engine", "url") else None
        test = self.kept.get("test", {})
        if server and test.get("for") == server and "engine" in test:
            server = {**server, **test["engine"]}
        file = value("model", "file")
        fitting = self._see_resources(None, looks)[0]["proposed"]
        return Plan(
            data=self.data,
            folder=folder or Path(value("places", "folder") or self._proposed_folder()),
            product=self.product,
            engine=None if server else self._engine_part(looks),
            server=server,
            model=None if server or file else self._model_part(looks),
            file=Path(file) if file and not server else None,
            vision=Path(value("model", "vision")) if value("model", "vision") else None,
            machine=value("machine", "wanted", True),
            firewall=value("machine", "firewall", True),
            threads=value("resources", "threads", fitting["threads"]),
            context=value("resources", "context", fitting["context"]),
            backups=value("preferences", "backups", ""),
            more=self.add,
        )

    def _review(self, steps: list[dict]) -> dict:
        plan, tools = self._plan(), self.out.tools
        listed = items(plan, tools, self._own())
        changes = [f"Files are put into {plan.folder}."]
        if plan.machine:
            changes.append(
                "An empty machine is started for a few seconds, to see whether this PC can do it."
                + (
                    " Then the real one is built and started once, with no way to the internet."
                    if plan.builds
                    else ""
                )
            )
        if listed:
            changes.append(
                "The files come from their makers' servers, and from others these pass on to."
            )
        if plan.strata:
            changes.append(
                "The model is made ready once with Strata's own tools from the archive in the list,"
                " as you, without an administrator. The result needs about 6.5 GB."
            )
        if plan.engine:
            changes.append("The engine is started once with the model and ended again.")
        if plan.file:
            changes.append(
                "Your own model file is then tried as a run will use it, with made-up text: tools,"
                " thinking, pictures and context."
            )
        if plan.server:
            changes.append(self._received(plan.server))
        asked = ["Microsoft's runtime"] if not tools.runtime()["installed"] else []
        asked += ["parts of Windows the machine needs"] if plan.machine else []
        asked += ["firewall rules"] if plan.machine and plan.firewall else []
        if asked:
            words = ", ".join(asked)
            changes.append(f"Windows may ask once for an administrator, for {words}.")
        before = steps[: self.steps.index("review")]
        unready = [step["id"] for step in before if not step["done"]]
        problems = [f"Not ready yet: {', '.join(unready)}."] if unready else []
        there = self.out.place().machine if self.add else None
        if there is not None and there != plan.vm:
            problems.append(f"The AI's own computer lies in {there}, where setup did not put it.")
        agreed = self._agreed(listed, changes)
        for item in listed:
            item["agreed"] = self._agreed([item], changes[:1])
        spare = leftovers(plan, tools) if self._work()["state"] == "done" else []
        return {
            "items": listed,
            "spare_bytes": sum(file.stat().st_size for file in spare),
            "bytes_left": sum(item["bytes_left"] for item in listed),
            "limits": self._limits() if self._work()["state"] == "done" else [],
            "space_needed": self._need_gb(str(plan.folder)) * GB,
            "changes": changes,
            "key": _digest([self._agreement(listed), changes]),
            "agreed": agreed,
            "problems": problems,
        }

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

    def _missing(self) -> list[str]:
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
        if plan.engine:
            programs = strata.PROGRAMS if plan.strata else (engine.PROGRAM,)
            coming |= {plan.engine_folder(tools.parts) / program for program in programs}
        needed = first_run.needed(self.data)
        if plan.strata and plan.model:
            made = plan.model.replace("model-", "strata-")
            results = ("dense.gguf", "pictures.gguf", "ranks.bin")
            folders = {file for file in needed if file.parent.name.startswith(f"{made}-")}
            coming |= {f for f in folders if f.parent.parent == plan.models and f.name in results}
        for file in sorted(needed - coming):
            if not file.is_file():
                said.append(
                    f"The file {file} is missing. To load it again, choose “{known[file]}” under"
                    " “Add or change something”."
                    if file in known
                    else f"The file {file} is missing, and a run or a model of yours needs it."
                    " Put it back there."
                )
        return said

    @staticmethod
    def _agreement(listed: list[dict]) -> list:
        """What the user says yes to. How much of it is loaded already makes no difference."""
        fixed = ("id", "maker", "version", "licence", "from", "to", "note")
        return [[item[name] for name in fixed] for item in listed]

    def _agreed(self, listed: list[dict], changes: list[str]) -> bool:
        """Also when less is wanted now than was agreed to."""
        given = self.kept.get("consent", {"items": [], "changes": []})
        now = json.loads(json.dumps(self._agreement(listed)))
        return bool(given["changes"]) and all(
            one in before
            for wanted, before in ((now, given["items"]), (changes[1:], given["changes"]))
            for one in wanted
        )



    def _do_step(self, given: dict) -> None:
        name, values = given.get("step"), given.get("values")
        if name not in self.steps or name == "review" or not isinstance(values, dict):
            raise ValueError
        late = name in STEPS[STEPS.index("review") :]
        if not late and self.working():
            raise Refused(SETUP_WORKS)
        looks = self.looks()
        try:
            kept = getattr(self, "_take_" + name)(values, looks)
        except (KeyError, TypeError):
            raise ValueError from None
        with self._changed:
            chosen = {k: v for k, v in self.kept["values"].items() if k != name}
            self._note(values=chosen if kept is None else {**chosen, name: kept})
            if name == "resources":
                self._note(tuning=None)
            if not late and self.work is not None and self.work.state != "done":
                self.work = None
            if not late and self.kept.get("ended") == "done":
                self._note(ended=None)
                self.work = None
        self._new()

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

    def _take_welcome(self, values, _looks):
        agreed = self._typed(values, agreed=bool)["agreed"]
        texts = _digest([_text(name) for name in ("terms", "licence", "privacy")])
        return {"texts": texts} if agreed else None

    def _take_pc(self, values, _looks):
        return {"seen": True} if self._typed(values, seen=bool)["seen"] else None

    def _take_places(self, values, _looks):
        folder = self._typed(values, folder=str)["folder"].strip()
        return {"folder": str(Path(folder))} if folder else None

    def _take_engine(self, values, _looks):
        if "part" in values:
            part = self._typed(values, part=str)["part"]
            if part not in self.out.tools.parts or not part.startswith(ENGINES):
                raise ValueError
            return {"part": part}
        return setup_engine.taken(values, self._typed)

    def _take_model(self, values, _looks):
        if "part" in values:
            kept = self._typed(values, part=str, folder=str)
            if kept["part"] not in self.out.tools.parts or not kept["part"].startswith("model-"):
                raise ValueError
            return kept
        return self._typed(values, file=str, vision=str)

    def _take_machine(self, values, _looks):
        return self._typed(values, wanted=bool, firewall=bool)

    def _take_resources(self, values, _looks):
        return self._typed(values, threads=int, context=int)

    def _take_preferences(self, values, looks):
        kept = self._typed(values, start_with_windows=bool, keep_awake=bool, theme=str, backups=str)
        if kept["theme"] not in ("auto", "light", "dark"):
            raise ValueError
        kept["backups"] = kept["backups"].strip().rstrip("\\")
        try:
            self.out.sign_in(self.product["name"], kept["start_with_windows"])
            chosen = {name: kept[name] for name in ("keep_awake", "theme")}
            text = json.dumps(self._settings() | chosen, indent=1)
            first_run.write(self.data / "settings.json", text)
        except OSError as error:
            raise Refused(f"This could not be saved: {error.strerror}.") from None
        looks["sign_in"] = self.out.signs_in(self.product["name"])
        return kept

    def _take_remote(self, values, _looks):
        return {"later": True} if self._typed(values, later=bool)["later"] else None

    def _take_first_run(self, values, _looks):
        kinds = {"name": str, "opening": (str, type(None)), "pause_minutes": int, "machine": bool}
        if "communication" in values:
            kinds["communication"] = str
        kept = self._typed(values, **kinds)
        kept["name"] = kept["name"].strip()
        if kept["opening"] is not None and kept["opening"].strip() == (
            first_run.NEW_RUN["opening"]["text"].strip()
        ):
            kept["opening"] = None
        self._note(first_error=None)
        return kept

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
            if not kept["path"] and self._value("model", "part") == kept["part"]:
                model = {**self.kept["values"]["model"], "folder": ""}
                self._note(values={**self.kept["values"], "model": model})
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
        with self._changed:
            if self.working():
                raise Refused("Setup is at work already.")
            review = self.state()["review"]
            if review["problems"]:
                raise Refused(" ".join(review["problems"]))
            if given.get("key") != review["key"]:
                raise Refused("The list has changed. Please look at it once more.")
            agreed = {"items": self._agreement(review["items"]), "changes": review["changes"]}
            self._note(consent=agreed)
            self._start_work()

    def _go_on(self) -> None:
        """After a restart, what was agreed to goes on by itself."""
        self._busy = True
        threading.Thread(target=self._go_on_now, daemon=True).start()

    def _go_on_now(self) -> None:
        try:
            review = self.state()["review"]
            with self._changed:
                if review["agreed"] and not review["problems"]:
                    self._start_work()
        finally:
            self._busy = False
            self._new()

    def _start_work(self) -> None:
        self._note(going=True, ended=None)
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
        self._new()

    def _do_pause(self, _given: dict) -> None:
        self._note(going=False)
        until = time.monotonic() + ANSWER_SECONDS * 10
        while self.work is not None and self.work.alive() and time.monotonic() < until:
            self.work.stop()
            time.sleep(0.1)

    def _do_tidy(self, _given: dict) -> None:
        """Deletes the loaded archives once all is installed."""
        with self._changed:
            if self.working() or self._work()["state"] != "done":
                raise Refused("This can be done when everything is installed.")
            for file in leftovers(self._plan(), self.out.tools):
                file.unlink()
        self._new()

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
            open_steps = [step["id"] for step in self.state()["steps"] if not step["done"]]
            if open_steps:
                raise Refused(f"Not ready yet: {', '.join(open_steps)}.")
            self._note(first=True, first_error=None, again_for=None)
            self._open_first()

    def _open_first(self) -> None:
        self._opening, self._busy = "Your first run is being made.", True
        self._new()
        threading.Thread(target=self._first, daemon=True).start()

    def _first(self) -> None:
        name, why = "", ""
        try:
            values = self.kept["values"]["first_run"]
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
            why = f"The first run could not be made: {error}"
            why = " ".join(SAY["space"]) if full(error) else why
        self._busy = False
        if why:
            self._opening = ""
            with suppress(OSError):
                self._note(first=False, first_error=why)
            self._new()
            return
        self._begin(name, approved)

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
                "The model's file has changed since it was checked. Go back to Download and"
                " install and press Go on: it is checked again."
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


def _not_a_model(file: str) -> list[str]:
    """Only a first look: the engine itself has the last word."""
    path = Path(file)
    try:
        if not path.is_absolute() or path.suffix.lower() != ".gguf":
            return ["Give the full path of a GGUF file."]
        with path.open("rb") as opened:
            if opened.read(4) != b"GGUF":
                return ["This is not a GGUF file."]
    except OSError:
        return ["This file cannot be read."]
    return []
