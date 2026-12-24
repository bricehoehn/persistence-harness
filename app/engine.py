"""The model engine on this PC: how much of the model goes on the card, confirmed by one real load.

fit() asks the engine's own tool (llama-fit-params), load() starts the engine once exactly as a run
will, lets it answer and ends it again. Refused, settle() tries one smaller proposal, and then the
engine's own words are the answer. Nothing here downloads, and no run is made."""

import os
import re
import subprocess
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from app import hardware
from harness import context_limits, power
from harness.config import Settings
from harness.model_choices import _tuning
from harness.server import LlamaServer, ServerFailed, SlotFailed

PROGRAM, TOOL = "llama-server.exe", "llama-fit-params.exe"
CONTEXTS = (32_768, 65_536, 98_304, 128_000)
SIZES = (*CONTEXTS, 262_144, 524_288, 1_048_576)
MARGIN_MB = 1536
SMALLER_MB = 2048
FIT_SECONDS, LOAD_SECONDS, ANSWER_SECONDS = 300, 900.0, 300.0
WORDS = 64
_CACHES = ("-ctk", "q8_0", "-ctv", "q8_0", "-b", "2048", "-ub", "2048")
_FITTED = re.compile(r'(-c|-ngl|-ts|-ot) (?:"([^"]*)"|([^\s"]+))(?: |$)')

_NEEDED = {
    TOOL: ("-m", "-c", "-fitt", "-ctk", "-ctv", "-b", "-ub"),
    PROGRAM: (
        *("-m", "-c", "-t", "-ngl", "-ts", "-ot", "-fit", "-ctk", "-ctv", "-b", "-ub", "-np"),
        *("--mmproj", "-ncmoe", "--cache-ram", "--ctx-checkpoints", "--jinja", "--port", "--host"),
        *("--no-context-shift", "--chat-template-file", "--image-max-tokens", "--slot-save-path"),
    ),
}

ENGINES = (PROGRAM, "strata.exe")



CACHE_MB, CACHE_FREE_GB = 3000, 1.0
SPARE = 2 << 30
_ALL = 999
WAY = 2


class EngineError(Exception):
    """The engine cannot run so on this PC. The text holds its own words."""


class EngineBusy(EngineError):
    """There is no room now. Another program has it."""


@dataclass(frozen=True)
class Tuning:
    """What the engine is told about this PC."""

    context: int
    threads: int
    layers: int = 0
    split: str = ""
    placed: str = ""
    moe: int = 0
    cache: int = 0

    def args(self) -> list[str]:
        given = ["-t", str(self.threads), "-ngl", str(self.layers)]
        cache = str(self.cache) if self.cache else ""
        for name, value in (
            ("-ts", self.split),
            ("-ot", self.placed),
            ("--moe-cache-mib", cache),
        ):
            given += [name, value] if value else []
        return [*given, "-fit", "off", *_CACHES, "--cache-ram", "0", "--ctx-checkpoints", "8"]

    def words(self) -> str:
        """For the page."""
        if self.layers == 0:
            return "The model runs on the processor alone."
        kept = len({one.split("\\.")[1] for one in self.placed.split(",") if one})
        some = f" Parts of {kept} of them stay in memory." if kept else ""
        if self.cache:
            some = " Parts of them stay in memory, and the card keeps what is used most."
        many = "All layers" if self.layers >= _ALL else f"{self.layers} layers"
        return f"{many} of the model go on the graphics card.{some}"


@dataclass(frozen=True)
class Model:
    """Which files, with which engine."""

    folder: Path
    file: Path
    vision: Path | None
    port: int
    card: bool
    nvidia: bool = False
    own: bool = False

    def settings(self, tuning: Tuning, data: Path, world: Path) -> Settings:
        made = Settings(
            data,
            world,
            server_program=self.folder / PROGRAM,
            model_file=self.file,
            vision_file=self.vision,
            lora_file=None,
            server_url=f"http://127.0.0.1:{self.port}",
            save_model_state=False,
            cpu_moe_layers=tuning.moe,
            server_args=tuning.args(),
            server_start_timeout_seconds=LOAD_SECONDS,
            **({"chat_template_file": None} if self.own else {}),
        )
        return replace(made, **context_limits.limits(tuning.context))


def _run(line: list[str]) -> tuple[int, str, str]:
    try:
        done = subprocess.run(
            line,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=FIT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise EngineError("The engine's tool did not answer in time.") from None
    except OSError as error:
        raise EngineError(f"The engine's tool could not be started: {error.strerror}.") from None
    return done.returncode, done.stdout, done.stderr


def check(folder: Path, card: bool) -> None:
    """All that can be found out without a model: both programs start here, know every option they
    will get, and see a card. EngineError before anything large is loaded."""
    for program, options in _NEEDED.items():
        code, said, heard = _run([str(folder / program), "--help"])
        known = set(re.findall(r"(?<![\w-])--?[a-z][a-z-]*", said + heard))
        lacking = [name for name in options if name not in known]
        if code or lacking:
            why = f"it does not know {', '.join(lacking)}" if not code else _last(heard or said)
            raise EngineError(f"{program}: {why}")
    if card:
        code, said, heard = _run([str(folder / PROGRAM), "--list-devices"])
        if code or not re.search(r"^\s*\w+\d+: ", said + "\n" + heard, re.MULTILINE):
            raise EngineError(f"The engine sees no graphics card: {_last(said + heard)}")


def _free_now() -> tuple[float | None, float]:
    """Free memory of the PC and of the card, in GB."""
    card = hardware.best_card(hardware.graphics()) or {}
    return hardware.memory()["free_gb"], card.get("free_gb") or 0


def room(files: list[Path], look=_free_now, running=power.processes_named) -> None:
    """EngineBusy when a model could only be loaded beside another one, or not at all now."""
    for name in ENGINES:
        if running(name):
            raise EngineBusy(f"{name} is running.")
    free, card = look() if files else (None, 0)
    if free is None:
        return
    have = (free + card) * hardware.GB
    need = sum(file.stat().st_size for file in files) + SPARE
    if have < need:
        raise EngineBusy(
            f"{need / hardware.GB:.0f} GB are needed, {have / hardware.GB:.0f} GB are free."
        )


def fit(model: Model, context: int, threads: int, *, more_mb: int = 0) -> Tuning:
    """The engine's own proposal for this model on the cards that are there now."""
    if not model.card:
        return Tuning(context, threads)
    vision = model.vision.stat().st_size >> 20 if model.vision else 0
    line = [str(model.folder / TOOL), "-m", str(model.file), "-c", str(context), *_CACHES]
    code, said, heard = _run([*line, "-fitt", str(MARGIN_MB + vision + more_mb)])
    try:
        if code:
            raise ValueError
        return _understood(said, context, threads)
    except (ValueError, KeyError, IndexError):
        raise EngineError(
            f"The engine found no way to fit the model: {_last(heard or said)}"
        ) from None


def _understood(said: str, context: int, threads: int) -> Tuning:
    """The tool's last line, in any order. Checked with the list that every run is made from, so
    that nothing is loaded and tried which could not be written down in the end."""
    line = said.strip().splitlines()[-1].strip()
    found = {match[1]: match[2] or match[3] for match in _FITTED.finditer(line)}
    if _FITTED.sub("", line) or int(found["-c"]) != context:
        raise ValueError
    layers = int(found["-ngl"])
    layers = _ALL if layers < 0 else layers
    tuning = Tuning(context, threads, layers, found.get("-ts", ""), found.get("-ot", ""))
    _tuning({"server_args": tuning.args()})
    return tuning


def smaller(model: Model, tuning: Tuning) -> Tuning:
    """The one other proposal: about half the context, and more of the card left free."""
    context = max([size for size in SIZES if size * 5 <= tuning.context * 3] or CONTEXTS[:1])
    return fit(model, context, tuning.threads, more_mb=SMALLER_MB)


def _last(text: str, most: int = 600) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[-4:])[-most:] or "it said nothing"


class Load:
    """One real load. stop() ends it from another thread."""

    def __init__(self, model: Model, tuning: Tuning, data: Path):
        self.card_gb = 0.0
        self._server = LlamaServer(model.settings(tuning, data, data / "world"))

    def run(self) -> float:
        """Tokens a second of one short answer, and in card_gb what the card had free beside it.
        EngineError with the engine's words."""
        server = self._server
        try:
            server.start()
            if server.build_info(10.0) is None:
                raise EngineError("The engine started but did not say which version it is.")
            speed = self._answer()
            self.card_gb = _free_now()[1]
            return speed
        except (ServerFailed, SlotFailed) as error:
            raise EngineError(str(error)) from None
        except httpx.HTTPError as error:
            raise EngineError(f"The engine started but did not answer: {error}") from None
        finally:
            server.stop()

    def _answer(self) -> float:
        server, began = self._server, time.monotonic()
        said = httpx.post(
            f"{server.base_url}/completion",
            json={"prompt": "One, two, three,", "n_predict": WORDS, "temperature": 0.0},
            headers={"Authorization": f"Bearer {server.api_key}"},
            timeout=httpx.Timeout(ANSWER_SECONDS, connect=5.0),
        )
        answer = said.json() if said.status_code == httpx.codes.OK else {}
        count = answer.get("tokens_predicted")
        if type(count) is not int or count < 1:
            raise EngineError(f"The engine answered with {said.status_code} and no words.")

        own = answer.get("timings", {}).get("predicted_per_second")
        return own or count / max(time.monotonic() - began, 0.001)

    def stop(self) -> None:
        self._server.stop(at_once=True)


def settle(
    model: Model,
    wanted: Tuning,
    data: Path,
    *,
    stopped: Callable[[], bool] = lambda: False,
    hold: Callable[[Load | None], None] = lambda _load: None,
) -> tuple[Tuning, float, str]:
    """(what holds, tokens a second, a note). The proposal, or at most one smaller one; on an
    NVIDIA card also the way with a cache, if it is faster there. hold() is given the load that
    goes on, so that it can be stopped."""

    def tried(tuning: Tuning) -> tuple[float, float]:
        load = Load(model, tuning, data)
        hold(load)
        try:
            return load.run(), load.card_gb
        finally:
            hold(None)

    note, tuning = "", None
    for smaller_now in (False, True):
        try:
            tuning = (
                smaller(model, wanted)
                if smaller_now
                else fit(model, wanted.context, wanted.threads)
            )
            speed, _ = tried(tuning)
            break
        except EngineError as error:
            if smaller_now or stopped():
                raise EngineError(f"{note}{error}") from None
            note = f"The first try was refused, so a smaller one was made. ({error}) "
    if model.nvidia and tuning.placed and not tuning.split and not stopped():
        other = replace(tuning, placed="", moe=tuning.layers, cache=CACHE_MB)
        with suppress(EngineError):
            faster, left = tried(other)
            if faster > speed and left >= CACHE_FREE_GB:
                return other, faster, note
    return tuning, speed, note


def threads_proposed(cores: int | None) -> int:
    """One for each real core. Those that share a core slow the engine down."""
    return max(1, cores or (os.cpu_count() or 2) // 2)
