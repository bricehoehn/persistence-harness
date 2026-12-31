"""The models of the installed application, as the page shows them: the list, one more in it, and
one taken off. Answered by the background host, so a download outlasts a change of run and of its
page.

A model is added by setup's own work (setup_work.py) for this model alone. The user says yes to
exactly what is loaded (the key of the review), several can stand in line, and one works at a time.
What was asked for is kept in <data>\\host\\models.json, so the work goes on after a new start.

What a device may see of this PC's files: names, sizes and folders of model files, in folders that
were opened for it, and nothing of what is in them. Network paths are never opened, links never
followed. Deleted is only what the program itself put into its folders, by its own record of that
(ours.py), and what no run and no other model needs. As long as that is not known for sure, nothing
is. A file of the user's own is never deleted, wherever it lies."""

import hashlib
import json
import os
import re
import threading
import time
import tomllib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from pathlib import Path

from app import (
    cloud_models,
    engine,
    fetch,
    first_run,
    folder_dialog,
    hardware,
    model_files,
    ours,
    setup,
    strata,
    system,
)
from app.model_files import NotAModel
from app.setup_work import Plan, Tools, Work, engine_files, items, leftovers
from harness import context_limits, context_size, gguf, place
from harness.model_choices import ModelChoices, label
from harness.run_selection import model_of

ROUTE = "/api/models"
LOOKS = frozenset({f"{ROUTE}/list", f"{ROUTE}/files"})
ACTS = ("look", "add", "pause", "go-on", "cancel", "remove", "folders", "choose")
ROUTES = LOOKS | {f"{ROUTE}/{act}" for act in ACTS}
NAMED = ("for_run", "from_page")
OWN = "own"
MOST_FILES, MOST_JOBS = 300, 20
LOOK_SECONDS, ROWS_SECONDS = 60.0, 3.0
STOP_SECONDS = 15.0
ENGINE_BYTES = 2 << 30
SMALL_CONTEXT = 65_536
ASKS = {"path": str, "offer": str, "name": str, "context": int, "copy": bool, "with": dict}
GOING, NEXT, PAUSED, FAILED = "going", "next", "paused", "failed"
HOMES = ("Downloads", r".lmstudio\models", r".cache\lm-studio\models", r".cache\huggingface\hub")
BUTTONS = {"engine": "Test now", "admin": "Ask Windows now", "restart": "Go on"}
NOT_UNDERSTOOD = "That request was not understood."
GONE = "This is not there any more. Look at the list again."
ENDING = "It is still ending. Try again in a moment."
CHOOSE = "Choose the folder with your models"
AT_THE_PC = "The window to choose a folder opens only at the PC. Type the full path of the folder."
CHOOSING = "The window to choose a folder is open already. Look behind your other windows."
NO_DIALOG = "Windows did not show its window to choose a folder. Type the full path of the folder."
CHANGED = "Something has changed. Look at it once more."
WHOLE = {"id", "ask", "kept", "name", "state"}


class Refused(Exception):
    """The words are for the user. `more`: what else the page gets."""

    def __init__(self, words: str, status: int = HTTPStatus.CONFLICT, **more):
        super().__init__(words)
        self.status, self.more = status, more


@dataclass
class Outside:
    """What this reaches beside its own files. The checks put stand-ins here."""

    at_work: Callable[[], str] = str
    looks: Callable = hardware.look
    volume: Callable = hardware._volume
    place: Callable = lambda: place.HERE
    home: Callable = Path.home
    tools: Tools = field(default_factory=Tools)
    dialog: folder_dialog.Dialog = field(default_factory=folder_dialog.Dialog)


@dataclass
class _Review:
    plan: Plan
    shown: dict
    agreed: dict
    ask: dict


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:32]


def _size(files) -> int:
    return sum(stamp[0] for file in files if (stamp := model_files.stamp(file)))


class Models:
    """`page`: the page server of the run that is open, or None. begin() lets what was at work when
    the program ended go on."""

    def __init__(self, data: Path, page: Callable = lambda: None, outside: Outside | None = None):
        self.data, self._page, self.out = data, page, outside or Outside()
        self._tools = replace(self.out.tools, room=self._room)
        self.product = json.loads((setup.ROOT / "app" / "product.json").read_text("utf-8"))
        self._file = data / "host" / "models.json"
        self._turn = threading.RLock()
        self._work: Work | None = None
        self._at = ""
        self._takes = False
        self._ends = False
        self._looked = self._rowed = (-LOOK_SECONDS, None)
        self.kept = self._read()



    def _read(self) -> dict:
        kept = {}
        with suppress(OSError, ValueError):
            kept = json.loads(self._file.read_text("utf-8"))
        kept = {"folders": [], "jobs": [], "facts": {}} | (kept if isinstance(kept, dict) else {})
        kept["jobs"] = [
            job for job in kept["jobs"] if isinstance(job, dict) and job.keys() >= WHOLE
        ]
        return kept

    def _save(self) -> None:
        system.private_folder(self._file.parent)
        first_run.write(self._file, json.dumps(self.kept, indent=1))



    def begin(self) -> None:
        with self._turn:
            self._ends = False
            if self._work is not None and self._work.alive():
                return
            self._work = None
            self._tidy()
            for job in self.kept["jobs"]:
                job["state"] = NEXT if job["state"] == GOING else job["state"]
            self._go_next()

    def working(self) -> list[str]:
        """What would be broken off. One that only waits for the user is not at work."""
        work = self._work
        busy = work is not None and work.alive() and work.state == "working"
        return ["a model that is being added"] if busy else []

    def stop(self) -> None:
        """For the end of the program. What was at work goes on at the next opening."""
        self._ends = True
        self.out.dialog.close()
        if (work := self._work) is not None:
            work.stop()

    def testing(self) -> str:
        """Why no run can be started now, or nothing: a test has the graphics card for itself."""
        work = self._work
        if not self._takes or work is None or not work.alive() or work.state != "working":
            return ""
        return f"The model {work.plan.named} is being tested. Wait until that is done, or pause it."

    def loading(self) -> dict | None:
        """For the icon and the notifications of the host."""
        with self._turn:
            jobs = [self._job(job) for job in self.kept["jobs"]]
            percent = self._work.percent() if self._work else None
        for job in jobs:
            if job["state"] in ("working", "waiting"):
                said = {"what": job["name"], "percent": percent}
                return said | ({"waits": job["text"]} if job["wait"] else {})
        failed = next((job for job in jobs if job["state"] == FAILED), None)
        if failed is None:
            return None
        return {"what": failed["name"], "percent": None, "failed": failed["problem"]["text"]}



    def answer(self, method: str, path: str, body=None, asker=None) -> tuple[int, dict]:
        """Whoever calls this has made sure that the user asks, at the PC or on an added device.
        `asker`: None at the PC."""
        try:
            if method == "GET":
                if path not in LOOKS:
                    raise Refused("This has to be sent.", HTTPStatus.METHOD_NOT_ALLOWED)
                if path.endswith("/files"):
                    return HTTPStatus.OK, self.files()
                return HTTPStatus.OK, self.shown() | {"can_choose": asker is None}
            act = path.rpartition("/")[2]
            if act not in ACTS:
                raise Refused("There is nothing to send here.", HTTPStatus.METHOD_NOT_ALLOWED)
            given = {name: value for name, value in (body or {}).items() if name not in NAMED}
            if act == "choose":
                return HTTPStatus.OK, self._choose(given, here=asker is None)
            return HTTPStatus.OK, getattr(self, f"_do_{act.replace('-', '_')}")(given)
        except Refused as why:
            return why.status, {"error": str(why), **why.more}
        except NotAModel as why:
            return HTTPStatus.CONFLICT, {"error": str(why)}
        except (ValueError, TypeError, KeyError):
            return HTTPStatus.BAD_REQUEST, {"error": NOT_UNDERSTOOD}
        except (OSError, system.PrivateError, fetch.FetchError) as error:
            return HTTPStatus.CONFLICT, {"error": f"That did not work just now. ({error})"}

    def shown(self) -> dict:
        with self._turn:
            return {
                "models": [row for row in self._rows() if not self._left(row)],
                "adding": [self._job(job) for job in self.kept["jobs"]],
                "offers": self._offers(),
                "folders": {"opened": self._opened(), "suggested": self._suggested()},
                "engine_free": self._engine_free(),
            }

    def _looks(self) -> dict:
        when, looks = self._looked
        if looks is None or time.monotonic() - when > LOOK_SECONDS:
            looks = self.out.looks()
            self._looked = time.monotonic(), looks
        return looks

    @property
    def _big(self) -> Path:
        return setup.big_folder(self.out.place()) or self.data

    @property
    def _models(self) -> Path:
        return self._big / "models"

    def _room(self, files: list[Path]) -> None:
        """For the work, before a test. EngineBusy also when a run has the card, or will have it in
        a moment. A start says so first and then asks testing(), and this takes the card first and
        then asks for a start: so one of them always sees the other."""
        self._takes = True
        try:
            self._look_for_room(files)
        except engine.EngineBusy:
            self._takes = False
            raise

    def _look_for_room(self, files: list[Path]) -> None:
        if run := self.out.at_work():
            raise engine.EngineBusy(f"{run} is working.")
        self.out.tools.room(files)

    def context(self, values: dict) -> dict:
        """What a context takes with the model of these settings (model_files.rooms), for the page
        on which a run chooses its size. Nothing where that cannot be told."""
        with suppress(OSError, ValueError, LookupError, TypeError):
            model, vision = context_size.files(values)
            if values.get("strata_config"):
                made = json.loads((model.parent / strata.DONE).read_text("utf-8"))
                need = model_files._pack_need(Path(made["from"][0]))
                each = gguf.head(model).token_bytes() or model_files.LISTED_TOKEN
            elif model.suffix.lower() == ".basalt":
                head = gguf.head(model)
                each = int(head.token_bytes() * context_size.bytes_each(values))
                return model_files.card_rooms(head.sizes, each, self._looks())
            else:
                need = model_files._gguf_need(model, vision)
                each = gguf.head(model).token_bytes()
            return model_files.rooms(need, each, self._looks())
        return {}

    def _engine_free(self) -> str:
        try:
            self._look_for_room([])
        except engine.EngineBusy as error:
            return str(error)
        return ""



    def _entries(self) -> list[dict]:
        """The rows of models.toml as they stand there."""
        file = self.data / "storage" / first_run.CATALOG
        with suppress(OSError, ValueError, KeyError):
            return tomllib.loads(file.read_text("utf-8-sig"))["profiles"]
        return []

    def _choices(self) -> tuple[dict, dict]:
        """(what can be chosen, by id, and which file each of the others lacks)."""
        with suppress(OSError, ValueError):
            file = self.data / "storage" / first_run.CATALOG
            found = ModelChoices(file.read_text("utf-8-sig"))
            return {one["id"]: one for one in found.choices()}, found.problems()
        return {}, {}

    def _rows(self) -> list[dict]:
        when, rows = self._rowed
        if rows is None or time.monotonic() - when > ROWS_SECONDS:
            choices, lost = self._choices()
            runs = self._runs()
            rows = [self._row(entry, choices, lost, runs) for entry in self._entries()]
            self._rowed = time.monotonic(), rows
        return rows

    @staticmethod
    def _left(row: dict) -> bool:
        """The user's own files, and one of them is not where it was: the list shows it again when
        the file is back. What this program loaded for it stays to be deleted."""
        return row["own_away"] and not row["bytes"]

    def _row(self, entry: dict, choices: dict, lost: dict, runs: dict) -> dict:
        key = entry.get("id") or hashlib.sha256(entry["name"].encode()).hexdigest()[:32]
        choice, facts = choices.get(key, {}), self.kept["facts"].get(key, {})
        files = [file for file in self._files_of(entry) if not file.is_relative_to(self._engines)]
        away = next((file for file in self._files_of(entry) if not file.is_file()), None)
        made = self._made(files)
        own = [file for file in files if file.suffix.lower() in model_files.ENDINGS]
        own = [file for file in own if file not in made]
        folders = {file.parent for file in own}
        return {
            "id": key,
            "revision": choice.get("revision", ""),
            "name": entry["name"],
            "engine": self._engine_of(entry),
            "context_tokens": entry["context_tokens"],
            "vision": choice.get("capabilities", {}).get("vision", "vision_file" in entry),
            "bytes": _size(self._without(made, first_run.needed(self.data, besides=key))),
            "own_bytes": _size(own),
            "own": sorted(str(one) for one in folders if folders.isdisjoint(one.parents)),
            "own_away": any(not file.is_file() for file in own),
            "runs": sorted(runs.get(key, ())),
            "problem": self._problem(lost.get(key) or away),
            "speed": facts.get("speed"),
            "limits": facts.get("limits", []),
            **cloud_models.row(entry),
        }

    def _problem(self, away: Path | None) -> str:
        if away is None:
            return ""
        if Path(away).is_relative_to(self._engines):
            return (
                f"A file of its engine is gone: {away}. A virus scanner may have taken it. Add this"
                " model once more, then the engine is loaded again."
            )
        return f"This file is gone: {away}. Put it back there."

    @property
    def _engines(self) -> Path:
        return self._big / "engine"

    def _engine_of(self, entry: dict) -> str:
        if "strata_config" in entry:
            return "Strata"
        started = first_run._started(entry)
        program = Path(started[0]) if started else None
        if entry["inference"] == "managed" or (program and program.name == engine.PROGRAM):
            return "llama.cpp"
        return "Your own program" if program else "Your own server"

    def _files_of(self, entry: dict) -> list[Path]:
        """All that this entry is made of, also what its Strata pack was made ready from."""
        return sorted(first_run.files_of([entry]))

    def _runs(self) -> dict[str, set[str]]:
        """The names of the runs by their model's id, those that never started included."""
        found: dict[str, set[str]] = {}
        page = self._page()
        host = getattr(getattr(page, "_choices", None), "host", None)
        with suppress(Exception):
            for name, folder in host.folders().values() if host else ():
                found.setdefault(model_of(folder), set()).add(name)
            drafts = page._drafts[0] if page is not None and page._drafts else None
            some = drafts.list_drafts() if drafts else []
            while some:
                for draft in some:
                    found.setdefault(draft.model_id, set()).add(draft.values.name)
                some = drafts.list_drafts(before=some[-1].draft_id)
        return found



    def _offers(self) -> list[dict]:
        parts, listed = self.out.tools.parts, set()
        for entry in self._entries():
            listed.update(self._files_of(entry))
        offers = [self._offer(name, listed) for name in parts if name.startswith("model-")]
        good = [one for one in offers if one["fits"]["level"] == "fits" and not one["cannot"]]
        fast = [one for one in good if parts[one["id"]].get("engine") == "strata"]
        for one in (fast or good)[:1]:
            one["recommended"] = True
        return offers

    def _offer(self, name: str, listed: set[Path]) -> dict:
        part, tools, looks = self.out.tools.parts[name], self.out.tools, self._looks()
        kind, why = self._engine_for("strata" if part.get("engine") else "gguf")
        parts = [name, *part["needs"]]
        left = fetch.needed_bytes(parts, self._models, tools.parts)
        if kind:
            plan = self._bare(engine=kind, model=name)
            left = sum(item["bytes_left"] for item in items(plan, tools, {}))
        main = part["files"][0]["name"]
        used = fetch.noted(self._models).get(main, {}).get("path")
        file = self._models / main
        fits = model_files.fits(model_files.need_of(name, tools.parts), looks)
        return {
            "id": name,
            "title": part["title"].removeprefix("Model "),

            "remark": part["remark"] if fits["level"] == "unknown" else "",
            "bytes": sum(spec["size"] for one in parts for spec in tools.parts[one]["files"]),
            "bytes_left": left,
            "fits": fits,
            "recommended": False,
            "listed": (Path(used) if used and not file.is_file() else file) in listed,
            "cannot": why,
        }

    def _engine_for(self, kind: str) -> tuple[str | None, str]:
        looks = self._looks()
        if kind == "strata":
            name, why = strata.runs_on(looks, self.out.tools.parts)
            helps = " A .gguf of the same model runs here with llama.cpp."
            return name, "" if name else why + helps
        return looks["engine_parts"][-1], ""



    def _opened(self) -> list[dict]:
        return [{"id": _digest(path)[:12], "path": path} for path in self.kept["folders"]]

    def _suggested(self) -> list[str]:
        homes = [self.out.home() / name for name in HOMES]
        homes += [Path(folder) for row in self._rows() for folder in row["own"]]
        good = (home for home in dict.fromkeys(homes) if home.is_dir() and not self._is_open(home))
        return [str(home) for home in good]

    def _is_open(self, path: Path) -> bool:
        folders = [Path(folder) for folder in self.kept["folders"]] + [self._models]
        return any(path.is_relative_to(folder) for folder in folders)

    def _local(self, text: str) -> Path:
        """Where this really lies. Refused when that is no drive of this PC."""
        path = model_files.local(text)
        if self.out.volume(path.anchor)[0] not in (hardware.REMOVABLE, hardware.FIXED):
            raise NotAModel("This is not a drive of this PC. Copy the model to one first.")
        real = Path(os.path.realpath(path))
        if real.drive != path.drive:
            model_files.local(str(real))
            if self.out.volume(real.anchor)[0] not in (hardware.REMOVABLE, hardware.FIXED):
                raise NotAModel("This leads to another place than a drive of this PC.")
        return real

    def files(self) -> dict:
        with self._turn:
            folders = [Path(folder) for folder in self.kept["folders"]]
            listed = {file for entry in self._entries() for file in self._files_of(entry)}
        found: dict[Path, dict] = {}
        for folder in folders:
            for file in model_files.lists(folder):
                kind = "strata" if file.suffix.lower() == ".strata" else "gguf"
                found[file] = {
                    "path": str(file),
                    "name": model_files.name_of(file),
                    "bytes": _size(model_files.pieces(file)),
                    "kind": kind,
                    "folder": str(file.parent),
                    "listed": file in listed,
                }
        return {"files": [*found.values()][:MOST_FILES], "more": len(found) > MOST_FILES}

    def _do_folders(self, given: dict) -> dict:
        ((act, value),) = given.items()
        if type(value) is not str:
            raise ValueError
        with self._turn:
            if act == "close":
                kept = [one["path"] for one in self._opened() if one["id"] != value]
                self.kept["folders"] = kept
            elif act == "open":
                self._open(self._local(value))
            else:
                raise ValueError
            self._save()
        return self.shown()

    def _choose(self, given: dict, *, here: bool) -> dict:
        """The user names a folder in Windows' dialog, on the screen of this PC. The page opens it
        then like one that was typed. Nothing else waits for this."""
        if given:
            raise ValueError
        if not here:
            raise Refused(AT_THE_PC)
        try:
            return {"folder": self.out.dialog.choose(CHOOSE)}
        except folder_dialog.Busy:
            raise Refused(CHOOSING) from None
        except folder_dialog.Trouble:
            raise Refused(NO_DIALOG) from None

    def _open(self, folder: Path) -> None:
        windows = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        if not folder.is_dir():
            raise Refused(f"There is no such folder: {folder}")
        if folder == Path(folder.anchor) or folder.is_relative_to(windows):
            raise Refused("Choose the folder in which the models lie, not the whole drive.")
        if not self._is_open(folder):
            self.kept["folders"].append(str(folder))



    def _do_look(self, given: dict) -> dict:
        opens = given.pop("open", False)
        if type(opens) is not bool:
            raise ValueError
        with self._turn:
            ask = self._asked(given, opens)
            return {"review": self._review(ask).shown}

    def _asked(self, given: dict, opens: bool = False) -> dict:
        """What the page sent, each of its type, with the paths as they really are."""
        if given.keys() - ASKS.keys() or bool(given.get("path")) == bool(given.get("offer")):
            raise ValueError
        for name, value in given.items():
            if type(value) is not ASKS[name]:
                raise ValueError
        ask = dict(given)
        if offer := ask.get("offer"):
            part = self.out.tools.parts.get(offer)
            if part is None or not offer.startswith("model-"):
                raise ValueError
            return ask
        others = {
            role: str(self._own(path, False)) if path else "" for role, path in self._with(ask)
        }
        return ask | {"path": str(self._own(ask["path"], opens)), "with": others}

    @staticmethod
    def _with(ask: dict) -> list[tuple[str, str]]:
        others = ask.get("with", {})
        if others.keys() - model_files.BESIDE.keys() or any(
            type(p) is not str for p in others.values()
        ):
            raise ValueError
        return list(others.items())

    def _own(self, text: str, opens: bool) -> Path:
        path = self._local(text)
        folder = path if path.is_dir() else path.parent
        if not self._is_open(folder):
            if not opens:
                words = f"The folder {folder} is not opened for models yet."
                raise Refused(words, open=str(folder))
            self._open(folder)
            self._save()
        return path

    def _bare(self, **chosen) -> Plan:
        """What every plan of this kind has in common."""
        looks = self._looks()
        most = looks["processor"]["threads"] or 1
        given = {
            "data": self.data,
            "folder": self._big,
            "product": self.product,
            "engine": None,
            "server": None,
            "model": None,
            "file": None,
            "vision": None,
            "machine": False,
            "firewall": False,
            "threads": min(most, engine.threads_proposed(looks["processor"]["cores"])),
            "context": SMALL_CONTEXT,
            "more": True,
            "alone": True,
        }
        return Plan(**given | chosen)

    def _review(self, ask: dict) -> _Review:
        parts, looks = self.out.tools.parts, self._looks()
        found = self._found(ask)
        kind, cannot = self._engine_for(
            "strata"
            if found.kind == "strata" or parts.get(found.part, {}).get("engine")
            else "gguf"
        )
        fits = model_files.fits(found.need, looks)
        least, (most, each) = context_limits.MIN_WINDOW, model_files.context_of(found)
        if most < least:
            cannot = (
                f"This model holds {most:,} tokens at once, and the program needs at least"
                f" {least:,}. Take one that was made for more."
            )

        large = fits["level"] == "fits" or (fits["level"] == "slower" and strata.is_one(kind))
        proposed = engine.CONTEXTS[-1] if large else SMALL_CONTEXT
        proposed = max((size for size in engine.CONTEXTS if size <= min(proposed, most)), default=least)
        context = ask.get("context", proposed)
        if most >= least and not least <= context <= most:
            raise ValueError
        fits = model_files.fits(model_files.with_context(found.need, each, context), looks)
        name = label(ask["name"] if ask.get("name", "").strip() else found.name)
        plan = self._bare(engine=kind, context=context, named=name)
        plan, files = self._with_files(plan, found, ask)
        listed = items(plan, self.out.tools, plan.own) if kind else []
        shown = {
            "name": name,
            "engine": {"title": parts[kind]["title"] if kind else "", "why": self._why(kind)},
            "fits": fits,
            "files": files,
            "items": listed,
            "bytes_left": sum(item["bytes_left"] for item in listed),
            "space": self._space(plan, listed),
            "context": {
                "value": context,
                "proposed": proposed,
                "choices": [size for size in engine.SIZES if size <= most],
                "least": least,
                "most": most,
                "memory": model_files.rooms(found.need, each, looks),
            },
            "copy": {
                "possible": bool(found.files),
                "on": bool(plan.copies),
                "bytes": _size(old for old, _ in plan.copies or self._copied(found, plan)[1]),
            },
            "words": self._words(plan, found),
            "cannot": cannot,
        }

        fixed = [[item[one] for one in ("id", "version", "from", "to")] for item in listed]
        whole = [one for role, path in found.files.items() for one in self._all_of(role, path)]
        agreed = {
            "loads": {item["id"]: item["version"] for item in listed if item["bytes_left"]},
            "files": sorted([str(file), *model_files.stamp(file)] for file in whole),
        }

        fixed = _digest([ask, name, context, fixed, agreed["files"]])
        shown["key"] = f"{fixed}.{' '.join(agreed['loads'])}"
        ask = ask | {"name": name, "context": context}
        return _Review(replace(plan, agreed=frozenset(agreed["loads"])), shown, agreed, ask)

    def _found(self, ask: dict) -> model_files.Found:
        """The model asked for, with the files the user chose instead of those beside it."""
        parts = self.out.tools.parts
        if offer := ask.get("offer"):
            if offer not in parts:
                raise NotAModel("This version of the program does not offer this model any more.")
            title = parts[offer]["title"].removeprefix("Model ")
            need = model_files.need_of(offer, parts)
            return model_files.Found(
                "offered", title, need, offer, self._lying(self._all_parts(offer))
            )
        found = model_files.look(Path(ask["path"]), parts)
        if found.kind == "offered" and not self._makers(found.part, Path(found.own[found.part])):
            found = model_files.look(Path(ask["path"]), {})
        if found.kind == "offered":
            own = {part: lies for part, lies in found.own.items() if self._makers(part, Path(lies))}
            return replace(found, own=self._lying(self._all_parts(found.part)) | own)
        files = dict(found.files)
        for role, text in ask["with"].items():
            files.pop(role, None)
            if not text:
                continue
            path = Path(text)
            if role == "tokenizer":
                path = path if path.is_dir() else path.parent
                if not all((path / name).is_file() for name in model_files.TOKENIZER):
                    raise NotAModel(f"There is no whole tokenizer in {path}.")
            elif model_files.role(path) != role:
                raise NotAModel(f"{path.name} is something else than was asked for here.")
            files[role] = path
        return replace(found, files=files)

    def _all_parts(self, name: str) -> tuple[str, ...]:
        return name, *self.out.tools.parts[name]["needs"]

    def _makers(self, part: str, folder: Path) -> bool:
        """Whether all files of this part lie there, as far as is known."""
        specs = self.out.tools.parts[part]["files"]
        files = [(spec, fetch.lying(spec, folder)) for spec in specs]
        return all(file and not fetch.is_other(spec, file, self._models) for spec, file in files)

    def _lying(self, names: tuple[str, ...]) -> dict[str, str]:
        """Those of these parts that lie whole in a folder known here: they are used, and nothing
        is loaded twice."""
        parts, found = self.out.tools.parts, {}
        folders = [Path(folder) for folder in self.kept["folders"]]
        folders += [Path(folder) for row in self._rows() for folder in row["own"]]
        for one in names:
            if not fetch.needed_bytes([one], self._models, parts):
                continue
            for folder in dict.fromkeys(folders):
                if self._makers(one, folder):
                    found[one] = str(folder)
                    break
        return found

    def _with_files(self, plan: Plan, found: model_files.Found, ask: dict) -> tuple[Plan, list]:
        """(the plan with the files, and each of them for the page)."""
        if found.kind == "offered":
            roles = {part: role for role, part in model_files.BESIDE.items()}
            rows = [
                self._part_row(
                    one, roles.get(one, "pictures" if one == "vision" else "model"), found.own
                )
                for one in (found.part, *self.out.tools.parts[found.part]["needs"])
            ]
            return replace(plan, model=found.part, own=found.own), rows
        pack, files = found.kind == "strata", found.files
        roles = ("model", *model_files.BESIDE) if pack else ("model", "pictures")

        named = [file for role, file in files.items() if role != "tokenizer"]
        copies = ()
        if ask.get("copy") or (pack and not all(map(model_files.plain, named))):
            files, copies = self._copied(found, plan)
        beside = {role: path for role, path in files.items() if role != "model"}
        plan = replace(plan, file=files["model"], copies=copies)
        if pack:
            plan = replace(plan, beside=beside)
            plan = replace(plan, own=self._lying(plan.of_model(self.out.tools.parts)))
        else:
            plan = replace(plan, vision=beside.get("pictures"))
        mine = plan if pack else None
        return plan, [self._file_row(role, found.files.get(role), found, mine) for role in roles]

    def _file_row(
        self, role: str, path: Path | None, found: model_files.Found, plan: Plan | None
    ) -> dict:
        """`plan`: of a Strata model. What it lacks is the maker's then."""
        if path is None and plan:
            row = self._part_row(model_files.BESIDE[role], role, plan.own)
        else:
            row = {
                "role": role,
                "title": model_files.TITLES[role],
                "path": str(path or ""),
                "bytes": _size(self._all_of(role, path)) if path else 0,
                "state": "here" if path else "lacks",
            }
        others = [str(other) for other in found.others.get(role, [])]
        return row | {"may_lack": role != "model" and plan is None, "others": others}

    def _part_row(self, part: str, role: str, own: dict) -> dict:
        """A file of the program's list: here already, or to be loaded."""
        parts = self.out.tools.parts
        loads = part not in own and fetch.needed_bytes([part], self._models, parts)
        return {
            "role": role,
            "title": parts[part]["title"],
            "path": own.get(part, "" if loads else str(self._models)),
            "bytes": sum(spec["size"] for spec in parts[part]["files"]),
            "state": "load" if loads else "here",
            "may_lack": False,
        }

    @staticmethod
    def _all_of(role: str, path: Path) -> list[Path]:
        if role == "tokenizer":
            return [path / name for name in model_files.TOKENIZER]
        return model_files.pieces(path)

    def _copied(self, found: model_files.Found, plan: Plan) -> tuple[dict, tuple]:
        """(the files as they lie once copied, and what is copied where)."""
        if not found.files:
            return {}, ()
        mark = _digest([[str(file), model_files.stamp(file)] for file in found.files.values()])
        slug = re.sub("[^a-z0-9]+", "-", plan.named.lower()).strip("-")[:40] or "model"
        home = self._models / OWN / f"{slug}-{mark[:8]}"
        files, copies = {}, []
        for role, path in found.files.items():
            folder = home if role == "model" else home / role
            files[role] = folder if role == "tokenizer" else folder / path.name
            copies += [(one, folder / one.name) for one in self._all_of(role, path)]
        return files, tuple(copies)

    def _space(self, plan: Plan, listed: list[dict]) -> dict:
        need = sum(item["bytes_left"] for item in listed)
        if plan.strata:
            need += strata.MADE_BYTES + strata.BESIDE_BYTES
        if any(item["id"] == plan.engine and item["bytes_left"] for item in listed):
            need += ENGINE_BYTES
        need += _size(old for old, new in plan.copies if not new.is_file())
        free = self.out.tools.usage(fetch._nearest(self._big)).free
        drive = self._big.drive
        return {"need": need, "free": free, "drive": drive, "enough": free >= need + fetch.MARGIN}

    @staticmethod
    def _why(kind: str | None) -> str:
        if not kind:
            return ""
        if strata.is_one(kind):
            return "The engine for .strata models."
        return "The engine for .gguf models, in the kind that fits this PC's graphics card."

    @staticmethod
    def _words(plan: Plan, found: model_files.Found) -> list[str]:
        words = []
        if found.files and not plan.copies:
            words.append("Your files stay where they are and are used there. Do not move them.")
        if plan.copies:
            words.append("Your files are copied. The ones you have stay as they are.")
        if plan.strata:
            words.append("The model is made ready for this PC once. The result needs about 6.4 GB.")
        words.append(
            "Then it is tested once. That needs the graphics card for itself, so no run may work"
            " in that time; the program waits for you."
        )
        return words



    def _do_add(self, given: dict) -> dict:
        key = given.pop("key", None)
        with self._turn:
            ask = self._asked(given)
            review = self._review(ask)
            self._covered(key, review)
            if why := review.shown["cannot"]:
                raise Refused(why)
            busy = [job for job in self.kept["jobs"] if self._goes(job)]
            if any(review.ask in (job["ask"], job.get("first")) for job in busy):
                return self.shown()
            job = next((job for job in self._of_model(ask) if job not in busy), None)
            if job is None:
                if len(self.kept["jobs"]) >= MOST_JOBS:
                    raise Refused("Too many models stand in line already.")
                job = {"id": _digest([key, time.time_ns()])[:12], "kept": {}, "state": PAUSED}
                self.kept["jobs"].append(job)
            self._agree(job, review)
        return self.shown()

    def _goes(self, job: dict) -> bool:
        return job["state"] == NEXT or (job["state"] == GOING and self._work is not None)

    def _of_model(self, ask: dict) -> list[dict]:
        """The jobs for the same model, also one that has copied it by now."""
        model = ask.get("offer"), ask.get("path")
        named = [(job, (job["ask"], job.get("first", {}))) for job in self.kept["jobs"]]
        return [
            job
            for job, asks in named
            if any((one.get("offer"), one.get("path")) == model for one in asks)
        ]

    def _covered(self, key, review: _Review) -> None:
        """Refused when the yes with this key was to something else, or when more would be loaded by
        now than was shown. Less is no matter: another job may have loaded it meanwhile."""
        fixed, _, loads = str(key).partition(".")
        now, _, more = review.shown["key"].partition(".")
        if fixed != now or set(more.split()) - set(loads.split()):
            raise Refused(CHANGED, review=review.shown)

    def _agree(self, job: dict, review: _Review) -> None:
        """The user's yes to this. What the job has loaded and tried already is used."""
        if self._work is not None and self._at == job["id"]:
            raise Refused(ENDING)
        job |= {"ask": dict(review.ask), "first": dict(review.ask), "name": review.plan.named}
        job |= {"agreed": review.agreed, "state": NEXT}
        self._save()
        self._ends = False
        self._go_next()

    def _go_next(self) -> None:
        """One at a time. One that waits for the user holds up nobody but itself: the others are
        loaded meanwhile only when it is paused."""
        if self._work is not None or self._ends:
            return None
        job = next((one for one in self.kept["jobs"] if one["state"] == NEXT), None)
        if job is None:
            return None
        job["state"] = GOING
        job.pop("error", None)
        try:
            review = self._review(job["ask"])
            self._still_agreed(job, review)
        except (NotAModel, Refused, OSError, ValueError, LookupError, fetch.FetchError) as error:
            more = error.more if isinstance(error, Refused) else {}
            job["state"] = FAILED
            job["error"] = {"text": str(error), "next": "Then press Try again.", "details": ""}
            job["error"] |= more
            self._save()
            return self._go_next()
        self._save()
        self._at, self._takes = job["id"], False
        self._work = Work(
            review.plan,
            job["kept"],
            self._tools,
            lambda **values: self._note(job, values),
            lambda: self._changed(job),
        )
        return self._work.start()

    @staticmethod
    def _still_agreed(job: dict, review: _Review) -> None:
        """Refused when more would be loaded than the user said yes to, or other files of his be
        used, or when it cannot work any more."""
        if why := review.shown["cannot"]:
            raise Refused(why)
        agreed, now = job.get("agreed", {"loads": {}, "files": []}), review.agreed
        if now["loads"].items() <= agreed["loads"].items() and now["files"] == agreed["files"]:
            return
        next_ = "Look at what is needed now, then say yes to it or cancel."
        raise Refused(CHANGED, next=next_, review=review.shown)

    def _note(self, job: dict, values: dict) -> None:
        with self._turn:
            if values.pop("copied", None):
                self._takes_copies(job)
            for name, value in values.items():
                if value is None:
                    job["kept"].pop(name, None)
                else:
                    job["kept"][name] = value
            self._save()

    def _takes_copies(self, job: dict) -> None:
        """The copies are whole. From now on they are what was asked for, and the user may do with
        his own files what he likes."""
        plan = self._work.plan
        beside = plan.beside if plan.strata else {"pictures": plan.vision or ""}
        others = {role: str(file) for role, file in beside.items()}
        job["ask"] |= {"path": str(plan.file), "with": others, "copy": False}
        job["agreed"]["files"] = self._review(job["ask"]).agreed["files"]

    def _changed(self, job: dict) -> None:
        """Called by the work, in the end from its last line."""
        with self._turn:
            work = self._work
            if work is None or work.state in ("working", "waiting"):
                return
            self._work, self._takes = None, False
            if work.state == "done":
                self._done(job, work.plan)
            elif work.state == "failed":
                job["state"], job["error"] = FAILED, work.error
            self._save()
            self._go_next()

    def _done(self, job: dict, plan: Plan) -> None:
        kept = job["kept"]
        tuning = kept.get("tuning", {})
        loaded = leftovers(plan, self.out.tools)
        for folder in {file.parent for file in loaded}:
            ours.delete(folder, loaded)
        limits = [row for row in tuning.get("rows", []) if row["state"] != "works"]
        self.kept["facts"][kept["listed"]] = {"speed": tuning.get("speed"), "limits": limits}
        self.kept["jobs"].remove(job)
        self._rowed = -ROWS_SECONDS, None

    def _job(self, job: dict) -> dict:
        """One of them for the page."""
        work = self._work if job["state"] == GOING else None
        if job["state"] == GOING and work is None:
            job = job | {"state": PAUSED}
        now, wait = (work.now or {}, work.wait) if work else ({}, None)
        steps = [
            {"title": task.title, "state": {"working": "now"}.get(at, at)}
            for task in (work.tasks if work else ())
            for at in [work.marks.get(task.id, "open")]
        ]
        state = {GOING: "waiting" if wait else "working"}.get(job["state"], job["state"])
        title = next((step["title"] for step in steps if step["state"] == "now"), "")
        text = now.get("text") or title
        if wait:
            asks = "Windows asks for your yes, at the PC's own screen."
            text = wait.get("text") or asks
            wait = {"for": wait["for"], "key": wait.get("key", ""), "text": text}
            wait["button"] = BUTTONS[wait["for"]]
        error = job.get("error") if state == FAILED else None
        problem = error and {name: error.get(name, "") for name in ("text", "next", "details")}
        if problem and "review" in error:
            problem["review"] = error["review"]
        said = {"id": job["id"], "name": job["name"], "state": state, "text": text, "steps": steps}
        return said | {"load": now.get("load"), "wait": wait, "problem": problem}

    def _of(self, given: dict) -> dict:
        found = next((job for job in self.kept["jobs"] if job["id"] == given.get("job")), None)
        if found is None:
            raise Refused(GONE)
        return found

    def _do_pause(self, given: dict) -> dict:
        self._end(self._of(given), PAUSED)
        return self.shown()

    def _end(self, job: dict, state: str) -> None:
        """Ends its work, if it has one, and waits for that outside the lock."""
        with self._turn:
            work = self._work if job["id"] == self._at else None
            job["state"] = state
            self._save()
        until = time.monotonic() + STOP_SECONDS
        while work is not None and work.alive() and time.monotonic() < until:
            work.stop()
            time.sleep(0.05)
        if work is not None and work.alive():
            raise Refused(ENDING)

    def _do_go_on(self, given: dict) -> dict:
        with self._turn:
            job, work, self._ends = self._of(given), self._work, False
            if job["state"] == GOING and work is not None and not work.alive():
                work = self._work = None
            if job["state"] in (PAUSED, FAILED) or (job["state"] == GOING and work is None):
                if self._at == job["id"] and work is not None:
                    raise Refused(ENDING)
                if key := given.get("key"):
                    review = self._review(job["ask"])
                    self._covered(key, review)
                    job["agreed"] = review.agreed
                job["state"] = NEXT
                self._save()
                self._go_next()
            elif job["state"] == GOING and (wait := work.wait):
                if wait["for"] == "admin" and given.get("yes") != wait["key"]:
                    raise Refused("What was asked has changed. Look at it once more.")
                if wait["for"] == "engine" and (busy := self._engine_free()):
                    raise Refused(f"{busy} Stop it first, then press Test now.")
                work.approve(wait.get("key", ""), True)
        return self.shown()

    def _do_cancel(self, given: dict) -> dict:
        job = self._of(given)
        self._end(job, PAUSED)
        with self._turn:
            if job not in self.kept["jobs"]:
                return self.shown()
            left = self._left_by(job, ready=False)
            self.kept["jobs"].remove(job)
            self._save()
            with suppress(Refused):
                self._clean(left)
            self._go_next()
        return self.shown()



    def _left_by(self, job: dict, *, ready: bool = True) -> set[Path]:
        """What lies in the program's folder because of a model that did not come into the list.
        `ready`: with its engine, also when that is complete and another model could use it."""
        try:
            plan = self._review(job["ask"]).plan
        except (NotAModel, Refused, OSError, ValueError, LookupError, fetch.FetchError):
            return set()
        found = {new for _, new in plan.copies}
        if plan.file:
            named = [*plan.files().values()] if plan.strata else [plan.file, plan.vision]
            found |= {piece for one in named if one for piece in model_files.pieces(one)}
        for name, folder in plan.wanted(self.out.tools):
            for spec in self.out.tools.parts[name]["files"]:
                found.add(folder.joinpath(*fetch.safe_name(spec["name"])))
        found |= {file.with_name(file.name + ".part") for file in found}
        if plan.engine:
            home = plan.engine_folder(self.out.tools.parts)
            if ready or not ours.made(home):
                found.add(home / engine_files(plan)[0])
        if plan.strata:
            with suppress(OSError, IndexError):
                pack = Work(plan, {}, self.out.tools, lambda **_: None, lambda: None)._pack()
                found.add(pack.made / strata.DONE)
        return found

    def _do_remove(self, given: dict) -> dict:
        key, keep = given["id"], given.get("keep") is True
        with self._turn, first_run.LIST:
            row = next((one for one in self._fresh() if one["id"] == key), None)
            if row is None or row["revision"] != given.get("revision"):
                raise Refused(GONE)
            file = self.data / "storage" / first_run.CATALOG
            entries, names = self._entries(), row["name"]
            entry = next(one for one in entries if one["name"] == names)
            files = set(self._files_of(entry))
            if not keep:
                self._sure(besides=key)
            first_run.write(file, first_run.list_text([one for one in entries if one is not entry]))
            self.kept["facts"].pop(key, None)
            self._save()
            self._rowed = -ROWS_SECONDS, None
            stays, kept = [self._stays(Path(folder)) for folder in row["own"]], 0
            try:
                kept = 0 if keep else self._clean(files)
            except Refused:
                keep = True
            if keep:
                for home in {self._home(file) for file in files} - {None}:
                    ours.later(home, False)
                stays = ["Only its entry was taken off the list. All its files stay."]
        if kept:
            who = " or ".join([*row["runs"], "another model"])
            stays.append(f"{kept / 1e9:.1f} GB of it stay: {who} still needs them.")
        return self.shown() | {"stays": stays}

    def _stays(self, folder: Path) -> str:
        if folder.is_relative_to(self._big):
            return f"Files in {folder} stay: the program has no record that it put them there."
        return f"Your own files stay where they are: {folder}."

    def _sure(self, besides: str = "") -> set[Path]:
        """What is needed by a run, by the list or by another job. Refused when that cannot be
        told: then nothing is taken off or deleted."""
        try:
            return first_run.needed(self.data, besides=besides, sure=True)
        except first_run.NotKnown as error:
            raise Refused(
                f"What still needs its files is not known, because {error} cannot be read just now."
                " So nothing was changed or deleted. Try again in a moment, or take only the entry"
                " off the list and keep the files.",
                keep=True,
            ) from None

    def _fresh(self) -> list[dict]:
        self._rowed = -ROWS_SECONDS, None
        return self._rows()

    def _clean(self, files: set[Path]) -> int:
        """Deletes what this program itself loaded or made for these and nobody needs any more. The
        bytes that stay because somebody needs them."""
        needed = self._sure() | {self.out.place().engine}
        needed = {file for file in needed if file}
        needed |= {Path(os.path.realpath(file)) for file in needed}
        for job in self.kept["jobs"]:
            needed |= self._left_by(job)
        made = self._made(files)
        goes = self._without(made, needed)
        for home in {self._home(file) for file in goes}:
            if home in self._shared:
                ours.delete(home, goes)
            else:
                if not ours.held(home):
                    ours.delete(home)
                ours.later(home)
        for file in files - needed:
            if self._settings(file):
                with suppress(OSError):
                    file.unlink()
        records = fetch._record(self._models)
        gone = {name: None for name, one in records.items() if Path(one["path"]) in files - needed}
        if gone:
            fetch._remember(self._models, gone)
        return _size(file for file in made - goes if file.is_relative_to(self._models))

    def _tidy(self) -> None:
        """Again what was in use when it was to be deleted. What somebody needs by now stays."""
        homes = (self._engines, self._models, self._models / OWN)
        waiting = [folder for home in homes for folder in ours.waiting(home)]
        with suppress(OSError, Refused), first_run.LIST:
            for folder in waiting:
                if self._without(files := ours.of(folder), self._sure()):
                    self._clean(files)
                else:
                    ours.later(folder, False)

    @property
    def _shared(self) -> tuple[Path, ...]:
        """The folders in which files of several models lie side by side."""
        return self._models, self._engines / "parts"

    def _home(self, file: Path) -> Path | None:
        """The folder in whose record this file stands: that of one pack made ready, of one copied
        model or of one engine, or a shared one. None: outside of all of them, also when a link
        leads there."""
        for home in (self._models / OWN, *self._shared, self._engines):
            if file.is_relative_to(home):
                if not Path(os.path.realpath(file)).is_relative_to(os.path.realpath(home)):
                    return None
                folder = home / file.relative_to(home).parts[0]
                return folder if ours.known(folder) or home not in self._shared else home
        return None

    def _made(self, files) -> set[Path]:
        """Of these the program's own, with all that it made in the same folder."""
        homes = {home for file in files if (home := self._home(file))}
        found = set()
        for home in homes:
            found |= ours.of(home).intersection(files) if home in self._shared else ours.of(home)
        return found

    def _without(self, made: set[Path], needed: set[Path]) -> set[Path]:
        """Those that nobody needs. A folder made for one model or engine is needed as a whole."""
        homes, goes = {file: self._home(file) for file in made - needed}, set()
        for home in {*homes.values()}:
            mine = {file for file, at in homes.items() if at == home}
            real = Path(os.path.realpath(home))
            if home in self._shared:
                goes |= {file for file in mine if Path(os.path.realpath(file)) not in needed}
            elif not any(file.is_relative_to(home) or file.is_relative_to(real) for file in needed):
                goes |= mine
        return goes

    def _settings(self, file: Path) -> bool:
        """Whether this is a file of settings that the program wrote: its name says its content."""
        if file.parent != self._models / strata.SETTINGS or not file.is_file():
            return False
        return file.stem == f"run-{hashlib.sha256(file.read_bytes()).hexdigest()[:16]}"
