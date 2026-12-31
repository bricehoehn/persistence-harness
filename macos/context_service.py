"""Observe the local llama-server. Only a verified Harness launch job can be restarted."""

import os
import plistlib
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from harness import context_size, context_limits, gguf, model_inspection, power
from ui.runs import Refused
from . import observations

LABEL = "local.persistence-harness.engine"
CONTROL = "/bin/launchctl"
CONTEXT = ("-c", "--ctx-size")
CACHE = {"f16": 2, "bf16": 2, "f32": 4, "q8_0": 34 / 32, "q4_0": 18 / 32}
ERRORS = (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, psutil.Error)


def argument(args, *names):
    """One unambiguous option value, either separate or --option=value."""
    found = []
    for i, token in enumerate(args):
        key, sep, value = token.partition("=")
        if key in names:
            found.append(value if sep else args[i + 1] if i + 1 < len(args) else "")
    if len(found) > 1 or found == [""]:
        raise ValueError
    return found[0] if found else None


def estimate(args):
    # Use only the local process's model argument, never a path supplied by HTTP.
    path = Path(argument(args, "-m", "--model") or "")
    if not path.is_absolute() or path.suffix.lower() != ".gguf" or not path.is_file():
        return {}
    head = gguf.head(path)
    count = head.token_bytes()
    if count <= 0:
        return {}
    key = CACHE.get((argument(args, "-ctk", "--cache-type-k") or "f16").lower())
    value = CACHE.get((argument(args, "-ctv", "--cache-type-v") or "f16").lower())
    if not key or not value:
        return {}
    width = head.told("embedding_length") // head.told("attention.head_count")
    k, v = head.told("attention.key_length", width), head.told("attention.value_length", width)
    if k <= 0 or v <= 0:
        return {}
    each = round(count * (k * key + v * value) / (k + v))
    return {"each": each, "free": psutil.virtual_memory().available} if 0 < each < 2**31 else {}


def listener(values):
    port = urlsplit(values["server_url"]).port
    pid = observations.model_server(port)
    if not pid:
        raise ValueError
    task = psutil.Process(pid)
    birth, exe = observations.fingerprint(task)
    args = task.cmdline()
    if (
        Path(exe).name != "llama-server"
        or not args
        or os.path.realpath(args[0]) != exe
        or observations.fingerprint(task) != (birth, exe)
    ):
        raise ValueError
    return pid, birth, args


def launch(*args):
    return subprocess.run([CONTROL, *args], capture_output=True, check=True, timeout=7).stdout


def managed(home, state):
    """Match service, path, live arguments, exact PID and single-slot configuration."""
    pid, _, args = state
    path = home / "engine.plist"
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
        or info.st_size > 256 * 1024
    ):
        raise ValueError
    data = path.read_bytes()
    job = plistlib.loads(data)
    if (
        not isinstance(job, dict)
        or job.get("Label") != LABEL
        or job.get("ProgramArguments") != args
        or not (job.get("RunAtLoad") is True or job.get("KeepAlive") is True)
        or job.get("Program", args[0]) != args[0]
        or not Path(args[0]).is_absolute()
        or argument(args, "-np", "--parallel") != "1"
        or not (argument(args, *CONTEXT) or "").isdecimal()
    ):
        raise ValueError
    target = f"gui/{os.getuid()}/{LABEL}"
    live = launch("print", target).decode()
    fields = {line.strip() for line in live.splitlines()}
    if not {f"pid = {pid}", f"path = {path}", f"program = {args[0]}"}.issubset(fields):
        raise ValueError
    return path, data, job, target


def inspect(home, values):
    try:
        state = listener(values)
    except ERRORS:
        return {}
    report = {}
    try:
        report.update(estimate(state[2]))
    except ERRORS:
        pass
    try:
        managed(home, state)
        report["managed"] = True
    except (*ERRORS, plistlib.InvalidFileException):
        pass
    return report


def replace(path, expected, new):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        staged.write(new)
    try:
        if path.is_symlink() or path.read_bytes() != expected:
            raise ValueError
        os.replace(staged.name, path)
    finally:
        Path(staged.name).unlink(missing_ok=True)


def _bootstrap(path, target):
    """bootout can return while the old service is still being removed."""
    deadline = time.monotonic() + 5
    while True:
        try:
            launch("print", target)
        except subprocess.CalledProcessError as error:
            if error.returncode != 113 and b"Could not find service" not in (error.stderr or b""):
                raise
            launch("bootstrap", target.rsplit("/", 1)[0], str(path))
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("The previous service is still registered")
        time.sleep(0.15)


def restart(home, values, size):
    state = listener(values)
    path, old, job, target = managed(home, state)
    args = job["ProgramArguments"]
    index = next(i for i, arg in enumerate(args) if arg.partition("=")[0] in CONTEXT)
    if "=" in args[index]:
        args[index] = args[index].partition("=")[0] + "=" + str(size)
    else:
        args[index + 1] = str(size)
    new = plistlib.dumps(job)
    if listener(values) != state:
        raise ValueError
    replace(path, old, new)
    removed = False
    try:
        launch("bootout", target)
        removed = True
        _bootstrap(path, target)
    except (OSError, subprocess.SubprocessError):
        replace(path, new, old)
        if removed:
            _bootstrap(path, target)
        raise


def request(host, method, body, asker):
    if method != "POST" or asker is not None or not isinstance(body, dict):
        return 403, {"error": "Use the Mac desktop app to change its own server."}
    try:
        size = context_size.check(body.get("size"), context_limits.MAX_WINDOW)
        ref = {k: v for k, v in body.items() if k != "size"}
        if not all(isinstance(v, str) for v in ref.values()):
            raise ValueError
        page = host.page()
        if page is None or page.runs is None:
            raise ValueError
        runs = page.runs
        with runs._turn, runs.starting.still():
            if runs.starting.working or host._run_with_card() or power.running_lives() != []:
                return 409, {"error": "Stop all runs before resizing the local server."}
            values = runs.context_profile(ref)
            limits = model_inspection.context(values)
            if not limits.get("loaded") or limits.get("unconfirmed"):
                raise ValueError
            restart(host.data, values, size)
        return 200, {"reloading": True}
    except (Refused, *ERRORS, plistlib.InvalidFileException):
        return 409, {
            "error": "Could not verify or restart the Harness server. Check the server before starting."
        }
