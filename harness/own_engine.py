"""An engine the owner brings: their own program, started and ended by the harness, or a server that
runs already. What is known of one stands in one file that never changes,

    <data>\\storage\\engines\\<sha256 of its content>.json
        asks    the address, the served model's name, the window, whether pictures are sent
        start   the program, its arguments one by one, its folder, how long a start may take;
                null for a server that runs already
        found   what the test of it found (engine_test.py). The client reads only this, no names.

A run names it by engine_file and engine_sha256. Beside it lies the owner's yes,
<the same name>.yes: the engine's hash, the hashes of the program's files as they were seen, and a
key if the server wants one, readable by this Windows account on this PC alone. Only setup writes
these files, and setup answers only at this PC. So a run that was copied or restored brings no
program, and a program that has changed is not started before the owner has said yes again.

The program runs without a shell. What a pair needs of Basalt or llama-server affects only its
launch (pair_line)."""

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import cached_property
from ipaddress import ip_address
from pathlib import Path

import httpx

from . import endpoint, place, power, shared_engine
from .config import Settings
from .control import host_log
from .server import HEALTH_TIMEOUT, HOST, LlamaServer, ServerBusy, ServerFailed
from .windows_secret import protect, unprotect

FOLDER = Path("storage") / "engines"
PROGRAMS = "programs.txt"
LARGEST = 64 * 1024
LOADING = httpx.codes.SERVICE_UNAVAILABLE
HASHED_WHOLE = 64 * 1024 * 1024
MOST_ARGS, MOST_SECONDS = 200, 3600
GONE_SECONDS = 10.0
TURN_SECONDS = 60.0
AT_ONCE_SECONDS = 2.0
LONGEST_PATH = 1000

SHELLS = {
    *("cmd.exe", "powershell.exe", "pwsh.exe", "wsl.exe", "bash.exe", "sh.exe", "wscript.exe"),
    *("cscript.exe", "mshta.exe", "rundll32.exe", "regsvr32.exe", "msiexec.exe", "conhost.exe"),
    *("wt.exe", "explorer.exe", "schtasks.exe", "sc.exe", "runas.exe", "docker.exe"),
}
_OURS = ("HARNESS_", "APP_", "EMERGENCY_", "STRATA_", "LLAMA_")

LLAMA_SERVER = "llama-server.exe"
_SLOTS, _SIZE, _SLOT_MOST = ("-np", "--parallel"), ("-c", "--ctx-size"), ("--kv-unified-per-slot",)
_SHARED = ("-kvu", "--kv-unified")

_KEY_NAMES = ("LLAMA_API_KEY", "VLLM_API_KEY", "STRATA_API_KEY")
FOUND = {
    "answers": bool,
    "usage": bool,
    "thinking": str,
    "sampler": dict,
    "effort": bool,
    "events": bool,
}
THINKING = ("reasoning", "tags", "closing")

SAMPLER = {
    "temperature": (False, 0, 2),
    "top_p": (False, 0.001, 1),
    "top_k": (True, 1, 1000),
    "min_p": (False, 0, 1),
}
AGAIN = (
    'Open Settings, Application, "Repair". For an engine program of your own click "Advanced",'
    ' look at the line and press "Start it once and test". A model file of your own is added again'
    " under Run Management, Models. The run and all it holds stay as they are."
)


class EngineFileError(ValueError):
    """The engine's file cannot be used. The text is for the owner."""


class NotAgreed(ServerFailed):
    """There is no yes for the program as it is now."""


@dataclass(frozen=True)
class Engine:
    asks: dict
    start: dict | None
    found: dict = field(default_factory=dict)

    def text(self) -> str:
        data = {"version": 1, "asks": self.asks, "start": self.start, "found": self.found}
        return json.dumps(data, sort_keys=True, indent=1) + "\n"

    @cached_property
    def digest(self) -> str:
        return hashlib.sha256(self.text().encode()).hexdigest()

    @property
    def port(self) -> int:
        return int(endpoint.origin(self.asks["url"]).rpartition(":")[2])

    def line(self) -> list[str]:
        """The program and its arguments as Windows gets them."""
        values = {
            "port": str(self.port),
            "model": self.start["model_file"],
            "context": str(self.asks["context"]),
        }

        filled = [
            re.sub(r"\{(port|model|context)\}", lambda found: values[found[1]], arg)
            for arg in self.start["args"]
        ]
        return [self.start["program"], *filled]

    @property
    def folder(self) -> str:
        return self.start["folder"] or str(Path(self.start["program"]).parent)


def pair_line(engine: Engine, together: bool | None) -> list[str]:
    """The line with what a pair needs of Basalt or llama-server, so that each of the two has the
    whole context size. Never edit the approved single-run profile."""
    line = engine.line()
    if together and Path(line[0]).name.lower() == LLAMA_SERVER:
        return _two_slots(line, engine.asks["context"])
    if together is None or Path(line[0]).name.lower() != "basalt.exe" or line[1:2] != ["serve"]:
        return line
    flag = "--max-running"
    count = "2" if together else "1"
    found = [i for i, arg in enumerate(line) if arg.partition("=")[0] == flag]
    if len(found) > 1 or "--" in line:
        raise EngineFileError("The Basalt start line is ambiguous. Check --max-running.")
    if not found:
        return [*line, flag, count]
    i = found[0]
    joined = line[i] != flag
    if not joined and i + 1 == len(line):
        raise EngineFileError("The Basalt --max-running option needs a number.")
    value = line[i].partition("=")[2] if joined else line[i + 1]
    if not re.fullmatch("[0-9]+", value):
        raise EngineFileError("The Basalt --max-running option needs a number.")
    if joined:
        line[i] = f"{flag}={count}"
    else:
        line[i + 1] = count
    return line


def _option(arg: str) -> str:
    """The name of this option as llama-server reads it: with - for _ after a leading --."""
    name = arg.partition("=")[0]
    return name.replace("_", "-") if name.startswith("--") else name


def _number(line: list[str], names: tuple[str, ...]) -> tuple[int, int] | None:
    """(where the number of this llama-server option stands, the number). None: not in the line."""
    found = [i for i, arg in enumerate(line) if _option(arg) in names]
    if not found:
        return None
    if len(found) > 1:
        raise EngineFileError(f"The llama-server start line is ambiguous. Check {names[0]}.")
    at = found[0] if "=" in line[found[0]] else found[0] + 1
    value = line[at].rpartition("=")[2] if at < len(line) else ""
    if not re.fullmatch("-?[0-9]+", value):
        raise EngineFileError(f"The llama-server {names[0]} option needs a number.")
    return at, int(value)


def slots(line: list[str]) -> int | None:
    """How many requests at once this llama-server line names."""
    found = _number(line, _SLOTS)
    return found and found[1]


def _two_slots(line: list[str], context: int) -> list[str]:
    """Room for two requests, each with the whole context: llama-server divides -c by -np, unless
    the requests share it. A line that has this room stays. The option for sharing is left out, not
    denied: builds from before --no-kv-unified would not start with that."""
    many, size, most = (_number(line, names) for names in (_SLOTS, _SIZE, _SLOT_MOST))
    apart = not any(_option(arg) in _SHARED for arg in line)
    whole = many and size and many[1] > 1 and size[1] >= many[1] * context
    if whole and apart and (most is None or most[1] >= context):
        return line
    for found, name, value in (
        (many, _SLOTS[0], 2),
        (size, _SIZE[0], max(2 * context, size[1] if size else 0)),
        (most, "", context),
    ):
        if found:
            before, joined, _ = line[found[0]].rpartition("=")
            line[found[0]] = f"{before}{joined}{value}"
        elif name:
            line += [name, str(value)]
    return [arg for arg in line if _option(arg) not in _SHARED]


def sharing_digest(digest: str, together: bool | None) -> str:
    """Do not join a single run or a pair started with a different concurrency setting."""
    if together is None:
        return digest
    data = json.dumps([digest, together])
    return hashlib.sha256(data.encode()).hexdigest()


def _local(value: object, what: str, *, folder: bool = False) -> str:
    path = Path(value) if type(value) is str and value.isprintable() else None
    if path is None or not re.fullmatch(r"[A-Za-z]:", path.drive) or not path.root:
        raise EngineFileError(f"{what}: give the full path, beginning with its drive.")
    if ".." in path.parts:
        raise EngineFileError(f'{what}: the path may not hold "..".')
    if not (path.is_dir() if folder else path.is_file()):
        raise EngineFileError(f"{what}: there is no such {'folder' if folder else 'file'}.")
    return str(path)


def program(value: object) -> str:
    path = Path(_local(value, "Program file"))
    if path.suffix.lower() != ".exe":
        raise EngineFileError(
            "Program file: it has to be the engine's own .exe. A .bat, .cmd or .ps1 file or a"
            " shortcut only starts something else: look inside it for the program."
        )
    if path.name.lower() in SHELLS:
        raise EngineFileError(
            f"Program file: {path.name} only starts something else. Name the engine's own .exe, or"
            ' start the engine yourself and choose "It already runs".'
        )
    return str(path)


def make(asks: dict, start: dict | None, found: dict | None = None) -> Engine:
    """Everything checked that can be without starting anything. EngineFileError in plain words."""
    try:
        origin = endpoint.origin(asks["url"])
    except ValueError as error:
        raise EngineFileError(f"Address: {error}.") from None
    asks = {name: asks[name] for name in ("url", "model", "context", "vision")}
    if start is None:
        return Engine(asks, None, dict(found or {}))
    if not origin.startswith(f"http://{HOST}:"):
        raise EngineFileError(f"Address: a program of your own has to answer at {HOST}.")
    args, seconds = start["args"], start["seconds"]
    if len(args) > MOST_ARGS or not all(type(arg) is str and arg.isprintable() for arg in args):
        raise EngineFileError("Start line: one argument in each line, without special characters.")
    if type(seconds) is not int or not 1 <= seconds <= MOST_SECONDS:
        raise EngineFileError(f"Longest start: from 1 to {MOST_SECONDS} seconds.")
    model = start["model_file"]
    if not model and any("{model}" in arg for arg in args):
        raise EngineFileError("Model file: the start line has a place for it, so choose one.")
    return Engine(
        asks,
        {
            "program": program(start["program"]),
            "args": list(args),
            "folder": _local(start["folder"], "Working folder", folder=True)
            if start["folder"]
            else "",
            "model_file": _local(model, "Model file") if model else "",
            "seconds": seconds,
        },
        dict(found or {}),
    )


def sampler(values: object) -> dict:
    """These of the engine's own values that a run can take; none if one of them cannot stand."""
    found = {}
    for name, (whole, least, most) in SAMPLER.items():
        value = values.get(name) if isinstance(values, dict) else None
        if type(value) is not int and (whole or type(value) is not float):
            return {}
        if not least <= value <= most:
            return {}
        found[name] = value if whole else round(float(value), 4)
    return found


def _checked(data: object) -> Engine:
    """A file as it was written here. ValueError for anything else."""
    if not isinstance(data, dict) or set(data) != {"version", "asks", "start", "found"}:
        raise ValueError
    asks, start, found = data["asks"], data["start"], data["found"]
    kinds = {"url": str, "model": str, "context": int, "vision": bool}
    if data["version"] != 1 or {name: type(value) for name, value in asks.items()} != kinds:
        raise ValueError
    endpoint.origin(asks["url"])
    if start is not None:
        kinds = {"program": str, "args": list, "folder": str, "model_file": str, "seconds": int}
        if {name: type(value) for name, value in start.items()} != kinds:
            raise ValueError
        if not all(type(arg) is str for arg in start["args"]):
            raise ValueError
    if any(type(value) is not FOUND.get(name) for name, value in found.items()):
        raise ValueError
    if found.get("thinking", "tags") not in THINKING:
        raise ValueError
    if "sampler" in found and found["sampler"] != sampler(found["sampler"]):
        raise ValueError
    return Engine(asks, start, found)





def home() -> Path:
    """This PC's folder for them: beside the place file, never inside a run."""
    return (place.HERE.folder or place.NOWHERE) / FOLDER


def read(path: Path, digest: str) -> Engine:
    """The file whose content has this hash. EngineFileError otherwise."""
    try:
        with Path(path).open("rb") as file:
            raw = file.read(LARGEST + 1)
        if len(raw) > LARGEST or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError
        return _checked(json.loads(raw))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        raise EngineFileError("The engine's description is missing or was changed.") from None


def of(s: Settings) -> Engine | None:
    """The run's engine, only from this PC's own folder. None for a run that names none."""
    if s.engine_file is None and not s.engine_sha256:
        return None
    folder, name = home(), f"{s.engine_sha256}.json"
    if s.engine_file is None or s.engine_file != folder / name:
        raise EngineFileError(
            "This run names an engine that was not set up on this PC. Set the engine up here"
            " (Settings, Application, Repair) and make a new run with it."
        )
    engine = read(s.engine_file, s.engine_sha256)
    if endpoint.origin(engine.asks["url"]) != endpoint.origin(s.server_url):
        raise EngineFileError("The run's address is not the one its engine was set up with.")
    return engine


def starts(s: Settings) -> bool:
    """Whether the harness starts and ends this run's external engine. For words, never for a stop:
    what a stop ends stands in the server's record."""
    try:
        engine = of(s) if s.external_inference else None
    except EngineFileError:
        return False
    return engine is not None and engine.start is not None


def _replace(path: Path, data: bytes) -> None:
    new = path.with_name(path.name + ".new")
    new.write_bytes(data)
    os.replace(new, path)


def known(folder: Path) -> list[Engine]:
    """Every engine that was set up here, in a fixed order."""
    found = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append(read(path, path.stem))
        except EngineFileError:
            continue
    return found


def write(folder: Path, engine: Engine, seen: dict, key: str = "") -> Path:
    """The engine's file and the yes to it. A yes to a program counts for every engine with the same
    start line, so that runs made earlier go on after an update of the program."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{engine.digest}.json"
    if not path.is_file() or path.read_bytes() != engine.text().encode():
        _replace(path, engine.text().encode())
    same = [one for one in known(folder) if one.start == engine.start and one.start]
    for one in [*same, engine]:
        kept = key or _yes(folder, one.digest).get("key", "")
        yes = {"engine": one.digest, "seen": seen, **({"key": kept} if kept else {})}
        _replace(folder / f"{one.digest}.yes", protect(json.dumps(yes).encode()))

    programs = sorted({one.start["program"] for one in known(folder) if one.start})
    _replace(folder / PROGRAMS, "".join(f"{one}\n" for one in programs).encode("utf-8-sig"))
    return path


def changed(folder: Path, engine: Engine, asks: dict, start: dict) -> tuple[Path, str]:
    """(the file of the same engine with another size of its context, the hash of it). The yes that
    was given for the one goes for the other: the same program with the same files. Whoever calls
    this changes nothing but the size and what depends on it. EngineFileError: there is no yes."""
    if start["program"] != engine.start["program"] or start["folder"] != engine.start["folder"]:
        raise EngineFileError("Another program needs a yes of its own.")
    yes = _yes(folder, engine.digest)
    if "seen" not in yes:
        raise EngineFileError(f"There is no yes for this engine on this PC. {AGAIN}")
    new = sized(engine, asks, start)
    path = folder / f"{new.digest}.json"
    if not (path.is_file() and _yes(folder, new.digest)):
        path = write(folder, new, yes["seen"], yes.get("key", ""))
    return path, new.digest


def sized(engine: Engine, asks: dict, start: dict) -> Engine:
    return _checked({"version": 1, "asks": asks, "start": start, "found": engine.found})


def _yes(folder: Path, digest: str) -> dict:
    try:
        yes = json.loads(unprotect((folder / f"{digest}.yes").read_bytes()))
        return yes if yes["engine"] == digest else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def key_of(engine: Engine, folder: Path | None = None) -> str:
    return _yes(folder or home(), engine.digest).get("key", "")




_HASHES: dict[tuple, str] = {}


def _hash(path: Path, stamp: tuple, fresh: bool) -> str:
    known_as = (str(path), *stamp)
    if fresh or known_as not in _HASHES:
        with path.open("rb") as file:
            _HASHES[known_as] = hashlib.file_digest(file, "sha256").hexdigest()
    return _HASHES[known_as]


def seen(engine: Engine, *, fresh: bool = True) -> dict:
    """What the yes is given for beside the line itself: the program, and every file its arguments
    name. What the program loads by itself is not in it. `fresh` False: for showing only."""
    line = engine.line()
    files = {"program": Path(line[0])}
    for arg in line[1:]:
        for text in {arg, arg.partition("=")[2]}:
            path = Path(engine.folder, text) if text and len(text) < LONGEST_PATH else None
            if path is not None and "\0" not in text and path.is_file():
                files[str(path)] = path
    found = {}
    for name, path in files.items():
        info = path.stat()
        stamp = (info.st_size, info.st_mtime_ns)
        whole = name == "program" or info.st_size <= HASHED_WHOLE
        found[name] = _hash(path, stamp, fresh) if whole else list(stamp)
    return found


def key_for(engine: Engine, files: dict) -> str:
    """Names exactly what is shown: another line, folder or file is another key."""
    shown = json.dumps([engine.line(), engine.folder, files], sort_keys=True)
    return hashlib.sha256(shown.encode()).hexdigest()[:32]





def _own_environment(key: str) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if not name.upper().startswith(_OURS)}
    return kept | dict.fromkeys(_KEY_NAMES, key)


def _away(sockets: list, pids: set[int]) -> list[str]:
    """Where these processes listen for more than this PC."""
    return sorted(
        {
            f"{address} port {port}"
            for address, port, pid in sockets
            if pid in pids and not ip_address(address).is_loopback
        }
    )


class OwnEngine(LlamaServer):
    """The owner's program in place of llama-server: the same start, record, job and stop. `agreed`:
    the files as just agreed to, for the test; else the yes that is kept for them."""

    slot = None
    label = "The engine program"
    whole_job = True

    def __init__(self, settings: Settings, engine: Engine, agreed: dict | None = None):
        super().__init__(settings)
        self.engine, self._agreed = engine, agreed
        self._job, self._record = "", None
        self.left = ""
        self._shared: shared_engine.Shared | None = None
        self._mine, self._waits, self._launching = "", 0, False
        self._joined, self._began = False, 0.0

    def command(self) -> list[str]:
        try:
            return pair_line(self.engine, self.s.together)
        except EngineFileError as error:
            raise ServerFailed(str(error)) from None

    def lora(self):
        return [], self.engine.folder

    def take_lora_facts(self) -> None:
        """None of this belongs to an engine the harness knows nothing of."""

    take_template_facts = take_model_facts = take_lora_facts

    def start_seconds(self) -> float:
        return self.engine.start["seconds"]

    @property
    def log_path(self) -> Path:
        shared = self._sharing()
        return shared.log if shared else super().log_path

    def _sharing(self) -> shared_engine.Shared | None:
        """Where runs that work at the same time meet over this engine. Not in the test of an
        engine nobody has agreed to yet, and only where Windows' jobs hold it."""
        if sys.platform != "win32" or self._agreed is not None:
            return None
        digest = sharing_digest(self.engine.digest, self.s.together)
        if self._shared is None or self._shared.digest != digest and not self._proc:
            self._shared = shared_engine.Shared(home(), digest)
        return self._shared

    def new_key(self) -> str:
        self._mine = key_of(self.engine) or super().new_key()
        return self._mine

    def _launch_environment(self, key: str) -> dict[str, str]:
        return _own_environment(key)

    def _tied(self) -> dict:
        self._job = f"Local\\harness-engine-{os.urandom(16).hex()}"
        return {"job_name": self._job}

    def _write_record(self, pid: int) -> None:
        extra = {"program": self.engine.start["program"], "port": self.port, "job": self._job}
        if self._shared:
            extra |= {"shared": self._shared.digest, "by": os.getpid()}
        power.write_record(self.record_path, pid, **extra)
        self._record = power.read_record(self.record_path)

    def _programs(self) -> list:
        return [self.engine.start["program"]]

    def _confirm(self) -> None:
        agreed = self._agreed
        if agreed is None:
            agreed = _yes(home(), self.engine.digest).get("seen")
        if agreed is None:
            raise NotAgreed(f"The engine program has no yes on this PC. {AGAIN}")
        try:
            program(self.engine.start["program"])
            now = seen(self.engine)
        except (OSError, EngineFileError) as error:
            raise ServerFailed(f"The engine program cannot be used: {error}") from None
        if now != agreed:
            changed = [
                name for name in now.keys() | agreed.keys() if now.get(name) != agreed.get(name)
            ]
            what = (
                "The engine program"
                if "program" in changed
                else "A file of the engine's start line"
            )
            raise NotAgreed(
                f"{what} has changed since you agreed to it, for example by an update of its own,"
                f" so it was not started. {AGAIN}"
            )

    def start(self) -> None:
        if self.running():
            return
        self._confirm()
        if not self._sharing():
            super().start()
        else:
            self._start_or_join()
        try:
            self._only_here()
            program_name = Path(self.engine.start["program"]).name.lower()
            if self.s.together is not None and program_name == LLAMA_SERVER:
                self._check_slots()
        except ServerFailed:
            self.stop()
            raise

    def _check_slots(self) -> None:
        """Only plain chat requests use these slots. No per-run slot save or restore."""
        try:
            response = httpx.get(
                f"{self.base_url}/props", timeout=HEALTH_TIMEOUT, headers=self._key_header(),
                trust_env=False,
            )
            response.raise_for_status()
            props = response.json()
            slots = props["total_slots"]
            size = props["default_generation_settings"]["n_ctx"]
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            raise ServerFailed("Cannot verify llama-server's slots and context per slot.") from None
        need = 2 if self.s.together else 1
        if type(slots) is not int or slots < need or type(size) is not int or size < self.s.context_tokens:
            raise ServerFailed(
                f"This pair needs {need} llama-server slot(s) with at least "
                f"{self.s.context_tokens} tokens per slot. Check the server settings."
            )

    def check_port(self) -> None:
        """An engine that this run may join answers there for a good reason."""
        shared = self._sharing()
        if shared and not self._launching:
            with shared.turn(TURN_SECONDS) as held:
                with contextlib.suppress(shared_engine.Unclear):
                    if held and shared.running():
                        return
        super().check_port()

    def _start_or_join(self) -> None:
        """The engine that another run works with, or a program of its own. The whole engine file
        has to be the same: its line, its address, its size and what was found about it."""
        shared = self._sharing()
        with shared.turn(TURN_SECONDS) as held:
            if not held:
                raise ServerFailed("Another run is starting or ending this engine just now.")
            try:
                found = shared.running()
            except shared_engine.Unclear as error:
                if shared.others():
                    raise ServerBusy(f"{error} Another run uses it. Nothing was ended.") from None
                found = None
            proc = self._join(shared, found) if found else None
            self._joined = proc is not None
            if proc is None:
                proc = self._launch_shared(shared)
        self._waits = threading.get_ident()
        try:
            self._until_ready(proc)
            shared.answered()
        except (OSError, ServerFailed) as error:
            if not isinstance(error, ServerFailed):
                self.stop()
                raise ServerFailed(f"The engine could not be recorded: {error}") from None
            with shared.turn(AT_ONCE_SECONDS):
                shared.leave()
            raise
        finally:
            self._waits = 0

    def _join(self, shared, found: dict):
        if found["port"] != self.port or found["program"] != self.engine.start["program"]:
            raise ServerBusy("The engine that runs could not be verified. Nothing was ended.")
        proc = shared_engine.join(found)
        if proc is None:
            return None
        try:
            if self._another_answers(proc):
                raise ServerBusy(
                    f"Another program answers at port {self.port}, not the engine. Nothing was ended."
                )
            shared.use()
            with self._process_lock:
                self._proc = proc
            self._job, self._began = found["job"], found["began"]
            with self._record_lock:
                self._write_record(proc.pid)
        except BaseException as error:
            shared_engine.let_go(proc)
            with contextlib.suppress(OSError):
                self._forget(proc)
            with self._process_lock:
                self._proc = None
            shared.leave()
            if isinstance(error, OSError):
                raise ServerFailed(f"The engine could not be recorded: {error}") from None
            raise
        self.api_key, self.started_at = found["key"], time.time()
        return proc

    def _another_answers(self, proc) -> bool:
        """Whether something that is not the engine has its port. None at all: it still loads."""
        from .world.shell import job_processes

        here = {pid for _address, port, pid in power.tcp_sockets() if port == self.port}
        return bool(here) and not here & set(job_processes(proc) or ())

    def _launch_shared(self, shared):
        """Whoever else used the last one has lost it, and joins this one."""
        self._launching, self._began = True, time.monotonic()
        try:
            shared.use()
            proc = self._launch()
            shared.write(
                pid=proc.pid,
                created=self._record["created"],
                began=self._began,
                program=self.engine.start["program"],
                port=self.port,
                job=self._job,
                key=self._mine,
            )
        except BaseException as error:
            if self._proc is not None:
                super().stop(at_once=True)
            shared.leave()
            if isinstance(error, (OSError, KeyError, TypeError)):
                raise ServerFailed(f"The engine could not be recorded: {error}") from None
            raise
        finally:
            self._launching = False
        return proc

    def _only_here(self) -> None:
        """The address is really this program's, and nobody but this PC reaches it."""
        from .world.shell import job_processes

        try:
            pids, sockets = set(job_processes(self._proc) or ()), power.tcp_sockets()
        except OSError as error:
            raise ServerFailed(
                f"Where the engine listens could not be looked at ({error})."
            ) from None
        if away := _away(sockets, pids):
            raise ServerFailed(
                f"The engine listens at {', '.join(away)}, so other devices could use it and read"
                f" along. It was ended. Set its host to {HOST} in the start line."
            )
        if not any(port == self.port and pid in pids for _address, port, pid in sockets):
            raise ServerFailed(
                f"Port {self.port} answers, but it is not this program that answers there. Choose"
                " another port. A program that only hands its work to another one cannot be started"
                ' from here: start it yourself and choose "It already runs".'
            )

    def _health(self) -> int | None:
        """Ready when it lists its models. llama-server says at /health that it still loads."""
        proc = self._proc
        try:
            if self._joined and self._waits and proc is not None and self._another_answers(proc):
                return None
            if httpx.get(self.health_url, timeout=HEALTH_TIMEOUT).status_code == LOADING:
                return LOADING
            answer = httpx.get(
                f"{self.base_url}/v1/models", timeout=HEALTH_TIMEOUT, headers=self._key_header()
            )
            return answer.status_code
        except (OSError, httpx.HTTPError):
            return None

    def stop(self, at_once: bool = False) -> None:
        proc, shared = self._proc or self._winding, self._shared
        if proc is None or shared is None:
            super().stop(at_once)
        elif self._let_go(proc, shared, at_once):
            return
        if proc is not None:
            self._see_gone(proc)

    def _let_go(self, proc, shared, at_once: bool) -> bool:
        """Whether the engine goes on for another run. This one's hold on it ends either way. Not
        known counts as another run: with nobody left, Windows ends the engine itself. One that
        has had its whole time to get ready and has answered nobody who still uses it is ended for
        all who wait."""
        waited = time.monotonic() - self._began >= self.start_seconds()
        silent = waited and self._waits == threading.get_ident()
        with shared.turn(AT_ONCE_SECONDS if at_once else TURN_SECONDS) as held:
            try:
                goes_on = not held or shared.others(answered=silent)
            except OSError:
                goes_on = True
            if not goes_on:
                super().stop(at_once)
                with contextlib.suppress(OSError):
                    shared.record.unlink()
            else:
                with self._process_lock:
                    self._winding, self._proc = proc, None
                shared_engine.let_go(proc)
                self._forget(proc)
            shared.leave()
        return goes_on

    def _see_gone(self, proc: subprocess.Popen) -> None:
        """Counted, not believed: nothing left of all it started, and its port silent."""
        from .world.shell import job_processes

        if sys.platform != "win32":
            return
        end = time.monotonic() + GONE_SECONDS
        while True:
            try:
                left = job_processes(proc)
                answers = any(port == self.port for _address, port, _pid in power.tcp_sockets())
                self.left = (
                    "what the engine program started could not be counted"
                    if left is None
                    else f"{len(left)} of its programs still run"
                    if left
                    else f"something still answers at port {self.port}: the program has handed its"
                    " work to another one, which the harness cannot end"
                    if answers
                    else ""
                )
            except OSError as error:
                self.left = f"it could not be looked at ({error})"
            if not self.left or time.monotonic() > end:
                break
            time.sleep(0.2)
        if self.left:
            host_log(self.s.host_log_path, f"the engine is not surely stopped: {self.left}")
            if self._record:
                record = {**self._record, "left": self.left}
                _replace(self.record_path, json.dumps(record).encode())
