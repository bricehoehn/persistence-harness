"""Strata as the engine that setup loads and sets for this PC: which one fits, its packs made ready
once, and one real load. The runs start it as every managed Strata (harness/strata_host.py).

Nothing here downloads. Of the maker's archives, bound by version and hash (parts.json), only the
steps of STEPS, the engine and its server part are run, with fixed arguments and by its own Python.
Not used: its installer and its updater."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from app import hardware, model_files, ours
from app.engine import CONTEXTS, EngineError
from harness import context_limits
from harness.config import Settings
from harness.control import held_retry
from harness.endpoint import probe
from harness.engine_test import LIMIT
from harness.local_client import LocalModel
from harness.model import ModelFatal, ModelUnavailable
from harness.model_choices import _REWRITES, _managed
from harness.model_state import SLOT_FILE, state_dir
from harness.server import LlamaServer, ServerFailed, SlotFailed

KIND = "strata-cuda"
PYTHON = Path("terminal") / "python" / "python.exe"
TOOLS = Path("terminal") / "tools"
RANKS = Path("terminal") / "data" / "qwen4_strp_ranks.bin"
ENGINE, READER = "strata.exe", "strata-vision.exe"

STEPS = (
    ("qwen4_strata_to_gguf.py", "--strata {pack} --hf-dir {words} --ple-gguf {ple} --out {dense}"),
    ("iq_pack.py", "--gguf {dense} --out {index} --compat-bf16"),
    ("qwen4_strata_pack_fix.py", "{index} --q4s --strata {pack}"),
    ("qwen4_mtp_strata_rt.py", "--strata {draft} --out {drafting}"),
    ("qwen4_vision_strata_to_gguf.py", "--strata {vision} --out {pictures}"),
)
FILES = (
    *(ENGINE, READER, str(PYTHON), str(RANKS), r"terminal\serve\server.py"),
    *(str(TOOLS / name) for name, _ in STEPS),
)

WORDS = {
    "tokenizer.json": "tokenizer-compat",
    "tokenizer_config.json": "tokenizer-compat",
    "chat_template.jinja": "tokenizer-compat",
    "generation_config.json": "",
}
RUN = ("--ple-io", "direct", "--expert-cache", "auto", "--kv-grow", "--prefill", "4096")
DONE = "made.json"
SETTINGS = "strata-settings"
PROGRAMS = (PYTHON, ENGINE, READER)

BESIDE_BYTES = 5_000_000_000
MADE_BYTES = 6_400_000_000
SIZES = (*CONTEXTS, context_limits.REFERENCE)
STEP_SECONDS, LOAD_SECONDS, SAVE_SECONDS = 1800, 900.0, 120.0
READER_ON_CARD_GB = 23.5
IMAGE_TOKENS = 1000
WAY = 1
_NOT_OURS = ("STRATA_", "Q4S_", "PYTHON", "HARNESS_", "LLAMA_")
_LONG_LINES, _LONG_TOKENS = 600, 256


class NotReady(EngineError):
    """The pack could not be made ready, or does not run. The text holds the engine's words."""


def is_one(part: str | None) -> bool:
    return bool(part) and part.startswith(KIND)


def fitting(looks: dict, parts: dict) -> tuple[str | None, str]:
    """(the engine that is proposed for this PC's card, or none, and why not)."""
    card = hardware.best_card(looks["graphics"])
    needs = (part["card"]["memory_gb"] for name, part in parts.items() if is_one(name))
    name, why = runs_on(looks, parts)
    if name and (card.get("memory_gb") or 0) < (least := min(needs)):
        return None, f"Strata is set up here only for a card with {round(least)} GB or more."
    return name, why


def runs_on(looks: dict, parts: dict) -> tuple[str | None, str]:
    """The same for a user who chose it: a small card is no obstacle, only slow."""
    card = hardware.best_card(looks["graphics"])
    if card is None or card["vendor"] != "NVIDIA":
        return None, "Strata is set up here only for an NVIDIA graphics card."
    engines = {name: part["card"] for name, part in parts.items() if is_one(name)}
    for name, needs in engines.items():
        driver = hardware._version(card.get("driver")) >= hardware._version(needs["driver"])
        if driver and (card.get("compute") or 0) >= needs["compute"]:
            return name, ""
    newest = ", ".join(needs["driver"] for needs in engines.values())
    return None, f"Strata needs a newer NVIDIA driver ({newest} or newer, by the card's age)."


@dataclass(frozen=True)
class Pack:
    """The files of one pack as its maker gives them, and where it is made ready."""

    pack: Path
    ple: Path
    draft: Path
    vision: Path
    words: tuple[Path, ...]
    home: Path
    made: Path

    def places(self) -> dict[str, Path]:
        made = self.made
        return {
            **{name: getattr(self, name) for name in ("pack", "ple", "draft", "vision")},
            "words": made / "words",
            "dense": made / "dense.gguf",
            "index": made / "pack",
            "drafting": made / "draft",
            "pictures": made / "pictures.gguf",
            "ranks": made / "ranks.bin",
        }

    def results(self) -> list[Path]:
        at = self.places()
        index = [at["index"] / name for name in ("native_experts.txt", "dense.bin")]
        index += [at["index"] / "tokenizer" / "vocab.json"]
        draft = [at["drafting"] / name for name in ("dense.bin", "dense.txt", "experts.txt")]
        return [at["dense"], *index, *draft, at["pictures"], at["ranks"]]

    def told(self) -> dict:
        """What was made, and from what. OSError when something is missing."""
        given = [self.pack, self.ple, self.draft, self.vision, *self.words]
        made = {str(file): file.stat().st_size for file in self.results()}
        return {"from": [str(file) for file in given], "made": made}

    def ready(self) -> bool:
        """Whether all of it was made, from these very files, and is still there."""
        try:
            return json.loads((self.made / DONE).read_text("utf-8")) == self.told()
        except (OSError, ValueError):
            return False


def made_in(folder: Path, name: str, home: Path, files: list[Path], *, own: bool = False) -> Path:
    """The folder for what is made of these files with this engine: what is made names them.
    `own`: the user's, which nobody compared with a hash. Another file under the same name is
    another model then."""
    marks = [list(model_files.stamp(file)) for file in files] if own else []
    told = json.dumps([WAY, home.name, *map(str, files), *marks])
    return folder / f"{name}-{hashlib.sha256(told.encode()).hexdigest()[:8]}"


def _environment() -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if not k.upper().startswith(_NOT_OURS)}
    return kept | {"Q4S_ROT": "0", "STRATA_OFFLINE": "1", "HF_HUB_OFFLINE": "1"}


def _run(line: list[str], folder: Path, stopped: Callable[[], bool]) -> str:
    """What it said. NotReady when it fails. It and all it starts end with this program."""
    from harness.world.shell import _kill, start_tied

    said, end = folder / "said.txt", time.monotonic() + STEP_SECONDS
    with said.open("wb") as log:
        try:
            proc = start_tied(
                line,
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=_environment(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            raise NotReady(f"Strata's Python could not be started: {error}.") from None
        try:
            while proc.poll() is None:
                if stopped() or time.monotonic() > end:
                    raise NotReady("It was broken off.")
                time.sleep(0.2)
        finally:
            _kill(proc)
            proc.wait()
    words = said.read_text("utf-8", "replace")
    if proc.returncode:
        last = " ".join(line.strip() for line in words.splitlines()[-4:] if line.strip())
        what = Path(line[4]).name if line[4].endswith(".py") else "Strata's Python"
        raise NotReady(f"{what}: {last[-600:] or 'it said nothing'}")
    return words


def _python(home: Path) -> list[str]:

    return [str(home / PYTHON), "-E", "-s", "-B"]


def check(home: Path, stopped: Callable[[], bool] = lambda: False) -> None:
    """Whether its own Python starts here with all it needs, before anything large is loaded."""
    needs = "import jinja2, numpy, psutil, regex, zstandard"
    _run([*_python(home), "-c", needs], home, stopped)


def prepare(pack: Pack, stopped: Callable[[], bool], tell: Callable[[str], None]) -> None:
    """Once for a pack: what the engine reads beside it. Broken off, it begins anew."""
    if pack.ready():
        return
    at = pack.places()
    ours.delete(pack.made)
    if pack.made.exists():
        pack.made.rename(ours.aside(pack.made))
    at["words"].mkdir(parents=True)
    ours.begin(pack.made)
    for file in pack.words:
        (at["words"] / WORDS[file.name]).mkdir(exist_ok=True)
        shutil.copyfile(file, at["words"] / WORDS[file.name] / file.name)
    shutil.copyfile(pack.home / RANKS, at["ranks"])
    for number, (tool, given) in enumerate(STEPS, 1):
        tell(f"Making the model ready, step {number} of {len(STEPS)}")
        args = [arg.format(**at) for arg in given.split()]
        _run([*_python(pack.home), str(pack.home / TOOLS / tool), *args], pack.made, stopped)
    lost = [file.name for file in pack.results() if not file.is_file()]
    if lost:
        raise NotReady(f"Not made: {', '.join(lost)}.")
    (pack.made / DONE).write_text(json.dumps(pack.told(), indent=1), "utf-8")
    ours.whole(pack.made)


def profile(pack: Pack, name: str, context: int, card_gb: float) -> Path:
    """The engine's settings in a file that never changes: a run is bound to its content."""
    at = pack.places()
    files = {
        "--pack": at["index"],
        "--native": at["dense"],
        "--native-dense-gguf": at["dense"],
        "--ple-gguf": pack.ple,
        "--expert-profile": at["ranks"],
        "--mtp": at["drafting"],
    }
    args = [text for flag, file in files.items() for text in (flag, str(file))]
    args += [*RUN, "--spec", "2", "--kv", "int8", "--vision", "--max-context", str(context)]
    values = {
        "model_name": name,
        "arch": "qwen4exp_q4_lite",
        "cwd": str(pack.home),
        "exe": str(pack.home / ENGINE),
        "tokenizer": str(at["index"] / "tokenizer"),
        "args": args,
        "vision": {
            "exe": str(pack.home / READER),
            "mmproj": str(at["pictures"]),
            "model": str(at["dense"]),
            "gpu": card_gb >= READER_ON_CARD_GB,
            "max_tokens": IMAGE_TOKENS,
        },
        **dict.fromkeys(sorted(_REWRITES), False),
        "repeat_stop_tokens": 0,
    }
    text = json.dumps(values, indent=1, sort_keys=True) + "\n"
    folder = pack.made.with_name(SETTINGS)
    path = folder / f"run-{hashlib.sha256(text.encode()).hexdigest()[:16]}.json"
    if not path.is_file() or path.read_bytes() != text.encode():
        folder.mkdir(exist_ok=True)
        new = path.with_name(path.name + ".new")
        new.write_bytes(text.encode())
        os.replace(new, path)
    return path


def named(row: dict, *, sure: bool = False) -> list[str]:
    """What an entry or a run of ours needs beside the files it names itself: they stand in its
    profile and in what was written down when its pack was made ready. `sure`: an error when one of
    these is there and does not tell it."""
    found, unread = [], (OSError, ValueError, KeyError, TypeError, IndexError)
    try:
        values = json.loads(held_retry(lambda: Path(row["strata_config"]).read_text("utf-8")))
        args = values["args"]
        found += [values["exe"], values["vision"]["exe"]]
        found += [args[args.index(flag) + 1] for flag in ("--ple-gguf", "--expert-profile")]
    except FileNotFoundError:
        pass
    except unread:
        if sure:
            raise
    try:
        done = Path(row["model_file"]).parent / DONE
        found += json.loads(held_retry(lambda: done.read_text("utf-8")))["from"]
    except FileNotFoundError:
        pass
    except unread:
        if sure:
            raise
    return list(dict.fromkeys(found))


def row(pack: Pack, name: str, context: int, port: int, card_gb: float) -> dict:
    """The entry of the list of models: the same managed Strata that is there already."""
    at = pack.places()
    return {
        "inference": "managed",
        "model": name,
        "server_url": f"http://127.0.0.1:{port}",
        "context_tokens": context,
        "server_program": str(pack.home / PYTHON),
        "model_file": str(at["dense"]),
        "vision_file": str(at["pictures"]),
        "strata_config": str(profile(pack, name, context, card_gb)),
    }


@dataclass(frozen=True)
class Found:
    """What one real load showed."""

    row: dict
    reads: float
    writes: float
    rows: tuple = ()

    def words(self) -> str:
        return (
            f"Strata ran on this PC once. Measured: it read about {self.reads:,.0f} and wrote about"
            f" {self.writes:,.0f} tokens a second. A long context is slower."
        )


class Load:
    """One real load, exactly as a run starts it. stop() ends it from another thread."""

    def __init__(self, given: dict, data: Path):
        values = _managed(given)
        s = Settings(data, data / "world", **values)
        s = replace(s, server_start_timeout_seconds=LOAD_SECONDS)
        self._s, self._row, self._server = s, given, LlamaServer(s)

    def run(self) -> Found:
        server = self._server
        try:
            server.start()
            client = LocalModel(self._s, api_key=lambda: server.api_key)
            with client.http:
                client.check()
                probe(client)
                lines = "".join(f"Line {n} says nothing new.\n" for n in range(_LONG_LINES))
                read = self._ask(client, f"{lines}Say yes.", 16)
                rows = self._saved()
                wrote = self._ask(client, "Count from 1 to 500, one number in each line.")
        except (ServerFailed, SlotFailed, ModelFatal, ModelUnavailable) as error:
            raise NotReady(str(error)) from None
        except httpx.HTTPError as error:
            raise NotReady(f"Strata started but did not answer: {error}") from None
        finally:
            server.stop()
        return Found(
            self._row,
            _speed(read, "prompt_per_second", "input_tokens"),
            _speed(wrote, "tokens_per_second", "output_tokens"),
            rows,
        )

    def _saved(self) -> tuple:
        """Whether it can keep what it has read over a stop. A run works without that, too."""
        try:
            self._server.slot("save", SAVE_SECONDS, SLOT_FILE)
        except (SlotFailed, httpx.TimeoutException) as error:
            words = (
                "It could not be saved now, so after each start the whole context is read again."
                f" Strata wants 8 GB of memory left over: close other programs. ({error})"
            )
            return ({"what": "Saved state", "state": LIMIT, "text": words},)
        finally:
            (state_dir(self._s) / SLOT_FILE).unlink(missing_ok=True)
        return ()

    def _ask(self, client: LocalModel, text: str, most: int = _LONG_TOKENS):
        return client.create(
            model=self._s.model,
            system=[{"type": "text", "text": "This is a check."}],
            messages=[{"role": "user", "content": [{"type": "text", "text": text}]}],
            tools=[],
            max_tokens=most,
        )

    def stop(self) -> None:
        self._server.stop(at_once=True)


def _speed(reply, told: str, count: str) -> float:
    """The engine's own measure, as it stands beside every reply of a run; else with the whole time
    of the request."""
    return reply.usage[told] or reply.usage[count] / max(reply.seconds, 0.001)


def settle(
    rows: Callable[[int], dict],
    context: int,
    data: Path,
    *,
    stopped: Callable[[], bool] = lambda: False,
    hold: Callable[[Load | None], None] = lambda _load: None,
) -> tuple[Found, str]:
    """(what holds, a note): the context asked for, or once about half of it."""
    sizes = [size for size in CONTEXTS if size * 5 <= context * 3] or [context_limits.MIN_WINDOW]
    note = ""
    for size in (context, max(sizes)):
        load = Load(rows(size), data)
        hold(load)
        try:
            return load.run(), note
        except NotReady as error:
            if stopped() or note or size <= context_limits.MIN_WINDOW:
                raise NotReady(f"{note}{error}") from None
            note = f"The first try was refused, so a smaller one was made. ({error}) "
        finally:
            hold(None)
    raise NotReady(note)
