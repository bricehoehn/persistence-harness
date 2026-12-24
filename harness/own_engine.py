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

The program gets exactly these arguments, without a shell."""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from functools import cached_property
from ipaddress import ip_address
from pathlib import Path

import httpx

from . import endpoint, place, power
from .config import Settings
from .control import host_log
from .server import HEALTH_TIMEOUT, HOST, LlamaServer, ServerFailed
from .windows_secret import protect, unprotect

FOLDER = Path("storage") / "engines"
PROGRAMS = "programs.txt"
LARGEST = 64 * 1024
LOADING = httpx.codes.SERVICE_UNAVAILABLE
HASHED_WHOLE = 64 * 1024 * 1024
MOST_ARGS, MOST_SECONDS = 200, 3600
GONE_SECONDS = 10.0
LONGEST_PATH = 1000

SHELLS = {
    *("cmd.exe", "powershell.exe", "pwsh.exe", "wsl.exe", "bash.exe", "sh.exe", "wscript.exe"),
    *("cscript.exe", "mshta.exe", "rundll32.exe", "regsvr32.exe", "msiexec.exe", "conhost.exe"),
    *("wt.exe", "explorer.exe", "schtasks.exe", "sc.exe", "runas.exe", "docker.exe"),
}
_OURS = ("HARNESS_", "APP_", "EMERGENCY_", "STRATA_", "LLAMA_")

_KEY_NAMES = ("LLAMA_API_KEY", "VLLM_API_KEY", "STRATA_API_KEY")
FOUND = {
    "answers": bool,
    "usage": bool,
    "thinking": str,
    "sampler": dict,
    "effort": bool,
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
    new = _checked({"version": 1, "asks": asks, "start": start, "found": engine.found})
    path = folder / f"{new.digest}.json"
    if not (path.is_file() and _yes(folder, new.digest)):
        path = write(folder, new, yes["seen"], yes.get("key", ""))
    return path, new.digest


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

    def command(self) -> list[str]:
        return self.engine.line()

    def lora(self):
        return [], self.engine.folder

    def take_lora_facts(self) -> None:
        """None of this belongs to an engine the harness knows nothing of."""

    take_template_facts = take_model_facts = take_lora_facts

    def start_seconds(self) -> float:
        return self.engine.start["seconds"]

    def new_key(self) -> str:
        return key_of(self.engine) or super().new_key()

    def _launch_environment(self, key: str) -> dict[str, str]:
        return _own_environment(key)

    def _tied(self) -> dict:
        self._job = f"Local\\harness-engine-{os.urandom(16).hex()}"
        return {"job_name": self._job}

    def _write_record(self, pid: int) -> None:
        extra = {"program": self.engine.start["program"], "port": self.port, "job": self._job}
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
        super().start()
        try:
            self._only_here()
        except ServerFailed:
            self.stop()
            raise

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
        try:
            if httpx.get(self.health_url, timeout=HEALTH_TIMEOUT).status_code == LOADING:
                return LOADING
            answer = httpx.get(
                f"{self.base_url}/v1/models", timeout=HEALTH_TIMEOUT, headers=self._key_header()
            )
            return answer.status_code
        except httpx.HTTPError:
            return None

    def stop(self, at_once: bool = False) -> None:
        proc = self._proc or self._winding
        super().stop(at_once)
        if proc is not None:
            self._see_gone(proc)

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
