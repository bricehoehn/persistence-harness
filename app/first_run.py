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
import tomllib
from contextlib import nullcontext, suppress
from pathlib import Path

from app import strata, system
from harness import own_engine, place, power
from harness.control import held_retry
from harness.draft_opening import DraftOpenings
from harness.life_folder import LIFE_FILE
from harness.model_choices import ModelChoices
from harness.prompt_library import PromptError, PromptLibrary, import_text
from harness.run_draft import MINUTE, DraftStore, DraftValues
from harness.run_prepare import RunPreparer, untouched
from harness.run_selection import _binding

FOLDER = "first-run"
NEW_RUN = tomllib.loads(Path(__file__).with_name("new_run.toml").read_text("utf-8"))
CATALOG = "models.toml"
MODEL = "Qwen4-35B-A3B"
_FILES = ("server_program", "model_file", "vision_file", "engine_file", "strata_config")
ENGINE = ("engine_file", "engine_sha256")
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
    """Why the place of the machine may not change now, or nothing."""
    here = place.found(folder)
    if here.problem or here.machine is None or not here.machine.is_dir():
        return ""
    vm = power.VmPaths.at(here.machine)
    if power._machine_processes(vm).absent and power.supervisor_absent(vm):
        return ""
    return "The model's machine is on, or it is not known whether it is. Stop it first."


def catalog_text(name: str, row: dict, before: str | None = None) -> str:
    """The list of models with this entry, checked as the page will check it. With `before`, the
    list there is: the entry is added to it, or takes the place of the one for the same model."""
    name = re.sub(r"[^\w .()+-]", " ", name).strip()[:100] or "Model"
    values = {"id": _PROFILE, "name": name, **row}
    rows = [values] if before is None else _added(tomllib.loads(before)["profiles"], values)
    text = "version = 1\n"
    for one in rows:

        lines = "".join(f"{key} = {json.dumps(value)}\n" for key, value in one.items())
        text += f"[[profiles]]\n{lines}"
    ModelChoices(text)
    return text


def _started(row: dict) -> list[str]:
    """The program behind this entry that the harness starts by the user's yes, and the model files
    its line names; nothing for another entry."""
    try:
        engine = own_engine.read(Path(row["engine_file"]), row["engine_sha256"])
    except (KeyError, ValueError):
        return []
    if engine.start is None:
        return []
    program, *args = engine.line()
    return [program, *(arg for arg in args if re.fullmatch(r"[A-Za-z]:.+\.gguf", arg, re.I))]


def _added(rows: list[dict], new: dict) -> list[dict]:
    def model(row):
        given = row.get("model_file") or f"{row['server_url']} {row['model']}"
        return "strata_config" in row, given.casefold(), "|".join(_started(row)).casefold()

    for at, row in enumerate(rows):
        if model(row) == model(new):
            keys = {name: row[name] for name in ("id", "name") if name in row}
            if "id" not in keys:
                del new["id"]
            return [*rows[:at], new | keys, *rows[at + 1 :]]
    names = {row["name"].casefold() for row in rows}
    more = (f"{new['name']} {number}" for number in itertools.count(2))
    free = (name for name in itertools.chain([new["name"]], more) if name.casefold() not in names)
    new["name"] = next(free)
    _strata, given, program = model(new)
    new["id"] = hashlib.sha256((given + program).encode()).hexdigest()[:32]
    return [*rows, new]


def needed(data: Path) -> set[Path]:
    """Every engine and model file that the list of models or a run here names."""
    storage, named = data / "storage", []
    with suppress(OSError, ValueError, KeyError):
        named += tomllib.loads((storage / CATALOG).read_text("utf-8-sig"))["profiles"]
    for run in (data / FOLDER, *storage.glob("prepared/*"), *storage.glob("branches/*")):
        with suppress(OSError, ValueError):
            named.append(tomllib.loads((run / LIFE_FILE).read_text("utf-8-sig")))
    files = [one.get(name) for one in named for name in _FILES]
    files += [file for one in named for file in _started(one)]
    files += [file for one in named if one.get("strata_config") for file in strata.named(one)]
    return {piece for file in files if file for piece in _pieces(Path(file))}


def _pieces(file: Path) -> list[Path]:
    """This file, and the others of a model that comes in several."""
    first = re.fullmatch(r"(.+-)00001(-of-(\d{5})\.gguf)", file.name)
    if first is None:
        return [file]
    count = range(1, int(first[3]) + 1)
    return [file.with_name(f"{first[1]}{number:05}{first[2]}") for number in count]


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
    try:
        preparer, draft, model, _, opening = _draft(data, kept, machine, given)
        return preparer._approved_text(draft, opening, **model)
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
    draft = drafts.create(
        DraftValues(values["name"], "", values["pause_minutes"] * MINUTE, **more),
        **model,
        models=lambda: catalog,
    )
    digest = opening = None
    if values["opening"] is not None:
        library = PromptLibrary(work / "prompts")
        prompt = library.create("Opening", values["opening"])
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
