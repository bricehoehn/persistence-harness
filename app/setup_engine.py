"""The engine step's two ways with an engine of the user's own: a program that setup and the runs
start and end, and a server that runs already. Both are tried by harness.engine_test in a process
of its own. Only setup writes what was found and the yes to it (harness/own_engine.py), and setup
answers only at this PC (app/entry.py)."""

import json
import subprocess
import sys
import threading
from pathlib import Path

from harness import context_limits, own_engine
from harness.server import LlamaServer

ROOT = Path(__file__).resolve().parents[1]
LINES = json.loads(Path(__file__).with_name("engines.json").read_text("utf-8"))["engines"]
ASKS = {"url": str, "model": str, "context": int, "vision": bool}
START = {"program": str, "args": list, "folder": str, "model_file": str, "seconds": int}
TEST_SECONDS = 3600
_trying: set = set()
_lock = threading.Lock()


def _try(given: dict, seconds: int) -> dict:
    """What harness.engine_test found. It and all it started end with this program, or at stop()."""
    from harness.world.shell import _kill, start_tied

    python = str(Path(sys.executable).with_name("python.exe"))
    try:
        proc = start_tied(
            [python, "-B", "-m", "harness.engine_test"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        return {"good": False, "text": f"The test could not be started ({error.strerror})."}
    with _lock:
        _trying.add(proc)
    try:
        said, _ = proc.communicate(json.dumps(given).encode(), timeout=seconds)
        return json.loads(said)
    except subprocess.TimeoutExpired:
        return {"good": False, "text": "It did not finish the test in time."}
    except ValueError:
        return {"good": False, "text": "The test was broken off."}
    finally:
        with _lock:
            _trying.discard(proc)
        _kill(proc)
        proc.wait()


def stop() -> None:
    """Breaks off a test, and ends the program it started."""
    from harness.world.shell import _kill

    with _lock:
        going = list(_trying)
    for proc in going:
        _kill(proc)


def ask_server(url: str, model: str, context: int | None, vision: bool, secret: str = ""):
    """(good, words, all that was found) of a server that runs. Without a model: its models."""
    asks = {"url": url, "model": model, "vision": vision}
    asks["context"] = context or context_limits.MIN_WINDOW
    given = {"asks": asks, "start": None, "key": secret, "list": not model}
    answer = _try(given, TEST_SECONDS if model else 90)
    listed = answer["good"] and not model
    return answer["good"], "\n".join(answer["models"]) if listed else answer["text"], answer


def ask_program(shown: dict, model: str, context: int, vision: bool, secret: str = ""):
    """The same of a program, started for it once. `shown`: from `shown_start`, as agreed to."""
    asks = {"url": shown["url"], "model": model, "context": context, "vision": vision}
    given = {"asks": asks, "start": shown["start"], "agreed": shown["seen"], "key": secret}
    answer = _try(given, TEST_SECONDS + shown["start"]["seconds"])
    return answer["good"], answer["text"], answer


def is_program(values: dict | None) -> bool:
    return bool(values) and "program" in values


def taken(values: dict, typed) -> dict:
    """The page's values, each of its type. `typed`: Setup._typed."""
    if "program" not in values:
        return typed(values, **ASKS)
    kept = typed(values, **ASKS, **START)
    if not all(type(arg) is str for arg in kept["args"]):
        raise ValueError
    texts = ("program", "folder", "model_file", "url", "model")
    return kept | {name: kept[name].strip() for name in texts}


def engine_of(values: dict, found: dict | None = None) -> own_engine.Engine:
    asks = {name: values[name] for name in ASKS}
    start = {name: values[name] for name in START} if is_program(values) else None
    return own_engine.make(asks, start, found)


def shown_start(values: dict, data: Path) -> dict:
    """All that is agreed to, as it is shown. EngineFileError in plain words when it cannot be."""
    engine = engine_of(values)
    program = Path(engine.start["program"])
    if any(program.is_relative_to(data / name) for name in ("storage", "first-run", "host")):
        raise own_engine.EngineFileError(
            "Program file: it lies among the runs. Put the engine into a folder of its own."
        )
    try:
        files = own_engine.seen(engine, fresh=False)
    except OSError as error:
        raise own_engine.EngineFileError(f"Program file: {error.strerror}.") from None
    return {
        "line": engine.line(),
        "folder": engine.folder,
        "program": str(program),
        "sha256": files["program"],
        "url": values["url"],
        "start": engine.start,
        "seen": files,
        "key": own_engine.key_for(engine, files),
    }


def of_model(settings, name: str) -> dict:
    """A model file of the user's own with this application's engine, as the same values: started
    and asked like every engine that is not known here, with exactly this line."""
    program, *args = LlamaServer(settings).command()
    values = {"program": program, "args": args, "folder": "", "model_file": ""}
    values |= {"url": f"{settings.server_url}/v1", "model": name}
    return values | {
        "vision": bool(settings.vision_file),
        "context": settings.context_tokens,
        "seconds": int(settings.server_start_timeout_seconds),
    }


def kept(folder: Path, values: dict, shown: dict, answer: dict) -> dict:
    """The file of an engine that passed, and the yes. EngineFileError when a file of it changed."""
    engine = engine_of({**values, **answer.get("asks", {})}, answer.get("found"))
    if own_engine.seen(engine) != shown["seen"]:
        raise own_engine.EngineFileError("A file changed during the test.")
    path = own_engine.write(folder, engine, shown["seen"])
    return {"engine_file": str(path), "engine_sha256": engine.digest, "asks": engine.asks}


def mine(folder: Path, ours: Path) -> list[dict]:
    """The programs set up here before, as the page's values. `ours`: where our own engine lies."""
    return [
        one.asks | one.start
        for one in own_engine.known(folder)
        if one.start and not Path(one.start["program"]).is_relative_to(ours)
    ]
