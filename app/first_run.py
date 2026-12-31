"""What setup writes for the runs: the place file, the list of models, and the first run itself.

The first run is prepared as every later one (harness/run_prepare.py) and never started here. The
place file is read by every program at its start only, so the background host starts once more
between place() and prepare()."""

import hashlib
import itertools
import json
import os
import re
import shutil
import sqlite3
import threading
import tomllib
from contextlib import closing, nullcontext
from pathlib import Path

from app import strata, system
from app.model_files import pieces
from harness import own_engine, place, power
from harness.control import held_retry
from harness.draft_opening import DraftOpenings
from harness.life_folder import LIFE_FILE
from harness.model_choices import ModelChoices, label
from harness.prompt_library import PromptError, PromptLibrary, import_text
from harness.run_draft import MINUTE, DraftStore, DraftValues
from harness.run_library import check_store
from harness.run_prepare import RunPreparer, as_made, untouched
from harness.run_selection import _PREFIX, _binding

FOLDER = "first-run"
NEW_RUN = tomllib.loads(Path(__file__).with_name("new_run.toml").read_text("utf-8"))
CATALOG = "models.toml"
MODEL = "Qwen4-35B-A3B"
_FILES = ("server_program", "model_file", "vision_file", "engine_file", "strata_config")
ENGINE = ("engine_file", "engine_sha256")
LIST = threading.RLock()
_PROFILE = hashlib.sha256(b"the model of the setup").hexdigest()[:32]


def write(path: Path, text: str) -> None:
    """Whole, or as it was."""
    new = path.with_name(path.name + ".new")
    with new.open("w", encoding="utf-8", newline="\n") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    held_retry(lambda: new.replace(path))


def place_text(values: dict) -> str:
    """The place file. PlaceError when a value cannot stand in it."""
    lines = {name: str(values.get(name) or "") for name in place.NEEDED}
    lines |= {name: str(values[name]) for name in place.OPTIONAL if values.get(name)}
    return "".join(f"{name}={place._checked(name, value)}\n" for name, value in lines.items())


def still_on(folder: Path) -> str:
    """Why the place of the machine, and of the second one beside it, may not change now, or
    nothing."""
    here = place.found(folder)
    if here.problem or here.machine is None:
        return ""
    if is_off(here.machine) and is_off(place.beside(here.machine)):
        return ""
    return "The model's machine is on, or it is not known whether it is. Stop it first."


def is_off(machine: Path) -> bool:
    """Whether it is known that nothing of the machine in this folder runs."""
    vm = power.VmPaths.at(machine)
    return not machine.is_dir() or (
        power._machine_processes(vm).absent and power.supervisor_absent(vm)
    )


def catalog_text(name: str, row: dict, before: str | None = None) -> str:
    """The list of models with this entry, checked as the page will check it. With `before`, the
    list there is: the entry is added to it, or takes the place of the one for the same model."""
    return listed(name, row, before)[0]


def listed(name: str, row: dict, before: str | None = None) -> tuple[str, str]:
    """(that list, the id the entry has in it)."""
    name = label(name)
    values, at = {"id": _PROFILE, "name": name, **row}, 0
    rows = [values]
    if before is not None:
        rows, at = _added(tomllib.loads(before)["profiles"], values)
    text = list_text(rows)
    choices = ModelChoices(text).choices()
    return text, next(one["id"] for one in choices if one["name"] == rows[at]["name"])


def list_text(rows: list[dict]) -> str:
    text = "version = 1\n" if rows else "version = 1\nprofiles = []\n"
    for one in rows:

        said = {key: json.dumps(value, ensure_ascii=False) for key, value in one.items()}
        lines = "".join(f"{key} = {value}\n" for key, value in said.items())
        text += f"[[profiles]]\n{lines}"
    ModelChoices(text)
    return text


def _started(row: dict, sure: bool = False) -> list[str]:
    """The program behind this entry that the harness starts by the user's yes, and the model files
    its line names; nothing for another entry."""
    try:
        engine = own_engine.read(Path(row["engine_file"]), row["engine_sha256"])
    except (KeyError, ValueError):
        if sure and row.get("engine_file") and Path(row["engine_file"]).exists():
            raise
        return []
    if engine.start is None:
        return []
    program, *args = engine.line()
    return [program, *(arg for arg in args if re.fullmatch(r"[A-Za-z]:.+\.gguf", arg, re.I))]


def _added(rows: list[dict], new: dict) -> tuple[list[dict], int]:
    """(the list, where in it the new entry stands)."""

    def model(row):
        given = row.get("model_file") or f"{row['server_url']} {row['model']}"
        return "strata_config" in row, given.casefold(), "|".join(_started(row)).casefold()

    for at, row in enumerate(rows):
        if model(row) == model(new):
            keys = {name: row[name] for name in ("id", "name") if name in row}
            if "id" not in keys:
                del new["id"]
            return [*rows[:at], new | keys, *rows[at + 1 :]], at
    names = {row["name"].casefold() for row in rows}
    more = (f"{new['name']} {number}" for number in itertools.count(2))
    free = (name for name in itertools.chain([new["name"]], more) if name.casefold() not in names)
    new["name"] = next(free)
    _strata, given, program = model(new)
    new["id"] = hashlib.sha256((given + program).encode()).hexdigest()[:32]
    return [*rows, new], len(rows)


class NotKnown(Exception):
    """What this file says cannot be read, so nobody may say what is not needed any more."""


def needed(data: Path, *, besides: str = "", sure: bool = False) -> set[Path]:
    """Every engine and model file that the list of models or a run here names. `besides`: the id
    of an entry that does not count. `sure`, before anything is deleted: NotKnown when a run or the
    list is there and cannot be read. Only one that is not there needs nothing."""
    return {path for path, _ in _references(data, besides=besides, sure=sure)}


def _run_names(data: Path) -> dict[Path, str | None]:
    """Read names without opening a run or changing the registry. None means in Trash."""
    storage = data / "storage"
    registry = storage / "registry" / "run-selection.db"
    parents = {"prepared": storage / "prepared", "branch": storage / "branches"}
    names = {}
    try:
        check_store(registry)
        with closing(sqlite3.connect(registry.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            for key, name, kind, trashed in db.execute("SELECT run_key, name, kind, trashed FROM runs"):
                if kind == "initial":
                    folder = data / FOLDER
                elif kind in parents and isinstance(key, str) and re.fullmatch("[0-9a-f]{32}", key):
                    folder = parents[kind] / (_PREFIX[kind] + key)
                else:
                    continue
                names[folder] = None if trashed == 1 else name or folder.name
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        # Older or unavailable registry: keep checking every folder.
        return {}
    return names


def repair_files(data: Path) -> dict[Path, set[str]]:
    """Only routine repair may omit Trash. Removal still protects every reference."""
    found = {}
    for path, source in _references(data, names=_run_names(data)):
        found.setdefault(path, set()).add(source)
    return found


def _references(data: Path, *, besides: str = "", sure: bool = False, names=None):
    names = names or {}
    files = {data / "storage" / CATALOG: "profiles"}
    files |= {run / LIFE_FILE: "" for run in _runs(data, sure)}
    for file, rows in files.items():
        run = names.get(file.parent, file.parent.name)
        if not rows and run is None:
            continue
        try:
            values = tomllib.loads(held_retry(lambda file=file: file.read_text("utf-8-sig")))
            named = values[rows] if rows else [values]
            for one in named:
                if one.get("id", "") == (besides or None):
                    continue
                source = f'model “{one.get("name") or "unnamed"}”' if rows else f"run “{run}”"
                for path in files_of([one], sure):
                    yield path, source
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
            if sure:
                raise NotKnown(str(file)) from error


def _runs(data: Path, sure: bool) -> list[Path]:
    """The folders in which a run can be, also one that was put aside or lies in the trash."""
    found, storage = [data / FOLDER], data / "storage"
    for home in (storage / "prepared", storage / "branches", data / "host" / "put-aside"):
        try:
            found += home.iterdir()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as error:
            if sure:
                raise NotKnown(str(home)) from error
    return found


def files_of(named: list[dict], sure: bool = False) -> set[Path]:
    """The same of these entries or settings alone. `sure`: an error when one of them names a file
    with more names in it that is there and cannot be read."""
    files = [one.get(name) for one in named for name in _FILES]
    files += [file for one in named for file in _started(one, sure)]
    for one in named:
        files += strata.named(one, sure=sure) if one.get("strata_config") else []
    return {piece for file in files if file for piece in pieces(Path(file))}


def ready(data: Path) -> bool:
    return (data / FOLDER / LIFE_FILE).is_file()


def prepare(data: Path, values: dict, machine=None) -> Path:
    """The first run in its folder, not started. `machine`: harness.run_machine.RunMachine for a run
    with one. Broken off anywhere, the run is there with its disk or not at all."""
    target = data / FOLDER
    work = data / "host" / "first"
    preparer, draft, model, digest, _ = _draft(data, values, machine)
    key = preparer.prepare(draft.draft_id, draft.version, opening_sha256=digest, **model)
    staged = work / "prepared" / f"run-{key}"
    if machine:
        from harness import run_disks

        with run_disks.allotted(power.VmPaths.at(machine.root), target, key):
            staged.rename(target)
    else:
        staged.rename(target)
    shutil.rmtree(work, ignore_errors=True)
    return target


def approved(data: Path, values: dict, machine=None) -> str:
    """The sha256 of the settings that setup prepares from these choices and the list of models
    there is. The first run is taken in only with exactly these."""
    preparer, draft, model, _, opening = _draft(data, values, machine)
    text = preparer._approved_text(draft, opening, **model)
    shutil.rmtree(data / "host" / "first", ignore_errors=True)
    return hashlib.sha256(text).hexdigest()


def registered_text(data: Path, machine, raw: bytes) -> bytes | None:
    """The settings with which setup made the first run, which has `raw` now: made again from the
    choices setup keeps, with the machine's size as it would be today. None: they are not known."""
    kept = json.loads((data / "host" / "setup.json").read_text("utf-8"))["values"]["first_run"]
    key, revision = _binding(raw)
    if not kept["machine"] or key != _PROFILE:
        return None
    given = {"model_id": key, "model_revision": revision}
    made = tomllib.loads(raw.decode())
    kept = {**kept, "context_hidden": made.get("context_size_hidden", False)}
    kept["end_early"] = made.get("voluntary_handover", False)
    if kept["opening"] is None and "opening_sha256" not in made:
        kept["opening"] = ""
    try:
        preparer, draft, model, _, opening = _draft(data, kept, machine, given)
        return as_made(preparer._approved_text(draft, opening, **model), raw)
    finally:
        shutil.rmtree(data / "host" / "first", ignore_errors=True)


def settings(data: Path) -> tuple[str, bool]:
    """(the sha256 of the settings of the first run that is there, whether it has a machine)."""
    text = (data / FOLDER / LIFE_FILE).read_bytes()
    return hashlib.sha256(text).hexdigest(), tomllib.loads(text.decode()).get("world") == "vm"


def put_aside(data: Path) -> bool:
    """Makes room for a first run made anew. The one there is keeps all it has, under
    host\\put-aside. False, and nothing is moved: it has a trace of a start."""
    folder = data / FOLDER
    if not untouched(folder):
        return False
    kept = system.private_folder(data / "host" / "put-aside")
    names = (kept / f"{FOLDER}-{number}" for number in itertools.count(1))
    folder.rename(next(name for name in names if not name.exists()))
    return True


def _draft(data: Path, values: dict, machine, model: dict | None = None):
    """(what prepares it, the draft, its model, the opening's sha256, the opening). `model`: when
    the list has got others since."""
    work = data / "host" / "first"
    shutil.rmtree(work, ignore_errors=True)
    for name in ("drafts", "prompts", "prepared"):
        system.private_folder(work / name)
    catalog = ModelChoices((data / "storage" / CATALOG).read_text("utf-8"))
    if model is None:
        (choice,) = catalog.choices()
        model = {"model_id": choice["id"], "model_revision": choice["revision"]}
    drafts = DraftStore(work / "drafts")

    more = {"communication": values.get("communication", "start"), "machine": bool(machine)}
    more["context_hidden"] = values.get("context_hidden", True)
    more["end_early"] = values.get("end_early", False)
    draft = drafts.create(
        DraftValues(values["name"], "", values["pause_minutes"] * MINUTE, **more),
        **model,
        models=lambda: catalog,
    )
    digest = opening = None

    words = NEW_RUN["opening"]["text"] if values["opening"] is None else values["opening"]
    if words:
        library = PromptLibrary(work / "prompts")
        prompt = library.create(NEW_RUN["opening"]["name"], words)
        opening = prompt.text.encode()
        digest = hashlib.sha256(opening).hexdigest()
        draft = DraftOpenings(drafts, library).bind(
            draft.draft_id, draft.version, prompt.prompt_id, prompt.version, digest
        )
    options = {"machine": _Later(machine)} if machine else {}
    preparer = RunPreparer(work / "prepared", drafts, 'world = "none"\n', models=catalog, **options)
    return preparer, draft, model, digest, opening


class _Later:
    """The machine while the run is not in its folder yet: its disk is made for that folder, in
    the moment the run is moved there."""

    def __init__(self, machine):
        self._machine = machine

    def __getattr__(self, name):
        return getattr(self._machine, name)

    def disk_for(self, _life, _key):
        return nullcontext()


def check_opening(text: str) -> None:
    """ValueError when these words cannot be a run's opening."""
    if not text.strip():
        raise ValueError("Write the first words, or take the suggested ones.")
    try:
        import_text(text.encode("utf-8", "surrogatepass"))
    except PromptError as error:
        raise ValueError(str(error)) from None
