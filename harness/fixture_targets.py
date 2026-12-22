"""Target checks for the disposable machine and folder-only stand-ins."""

import re
import stat
from pathlib import Path

from . import config



FIRST_DISPOSABLE = 15
STANDIN_PORT = 18190
LAST_PORT = 65535


def disposable_root() -> Path:
    return config.VM_RUN.parent.with_name("vm-test-1")


def disposable_life(folder: Path) -> bool:
    match = re.fullmatch(r"real-test-([1-9][0-9]{0,8})", folder.name, re.IGNORECASE)
    return bool(
        folder.parent == disposable_root().parent / "lives"
        and match
        and int(match[1]) >= FIRST_DISPOSABLE
    )


def _reserved(path: Path) -> Path | None:
    lives = disposable_root().parent / "lives"
    if path.is_relative_to(lives) and path != lives:
        folder = lives / path.relative_to(lives).parts[0]
        if disposable_life(folder):
            return folder
    return None


def storage_path(path: Path, *, data: bool, publication_only: bool = False) -> Path:
    """Check the supplied test name before it can be lost through resolution.
    No machine, server or settings file is required for stop publication."""
    path = Path(path).absolute()
    resolved = path.resolve()
    folder = _reserved(path) or _reserved(resolved)
    if folder is not None:
        if resolved != path or path != (folder / "data" if data else folder):
            raise ValueError("redirected test life folder")
        if publication_only:
            _verify_publication(folder)
        else:
            _verify_storage(folder)
    return resolved


def _verify_publication(folder: Path) -> None:
    """Only the destinations used by Control.request_stop, even if missing."""
    from .control import GENERATION_FILE, GENERATION_LOCK

    data = folder / "data"
    control = data / "control"
    pending = control / "stop-pending"
    for path in (
        folder,
        data,
        control,
        control / GENERATION_FILE,
        control / GENERATION_LOCK,
        control / "stop",
    ):
        direct(path, optional=True)
    if direct(pending, optional=True):
        for request in pending.iterdir():
            if re.fullmatch("[0-9a-f]{32}", request.name):
                direct(request, optional=True)


def verify_wait_target(folder: Path) -> None:
    """A fallback wait still needs direct process evidence."""
    if disposable_life(folder):
        _verify_publication(folder)
        data = folder / "data"
        for path in (
            data / "harness.lock",
            data / "harness-process.json",
            data / "model-server.json",
        ):
            direct(path, optional=True)


def _verify_storage(folder: Path) -> None:
    verify_wait_target(folder)
    data = folder / "data"
    control = data / "control"
    for path in (
        data / "life.db",
        data / "life.db-wal",
        data / "life.db-shm",
        data / "life.db-journal",
        data / "archive-copy",
        control / "pc-in-use",
        control / "window.lock",
        control / "supervising.lock",
        control / "power.lock",
    ):
        direct(path, optional=True)


def verify_window_target(folder: Path, machine: Path) -> None:
    if disposable_life(folder):
        if machine != disposable_root():
            raise ValueError("The machine does not match the test life.")
        direct(folder / "data" / "harness.lock", optional=True)
        direct(folder / "data" / "control" / "window.lock", optional=True)
        direct(machine / "run")
        direct(machine / "run" / "window.lock", optional=True)


def machine_channels(root: Path) -> dict:
    keys, run = root / "keys", root / "run"
    return {
        "vm_host": "127.0.0.1",
        "vm_port": 2233,
        "vm_user": "user",
        "vm_harness_user": "harness",
        "vm_proxy": "http://127.0.0.1:3128",
        "vm_key_file": keys / "harness_ed25519",
        "vm_harness_key_file": keys / "harness-account_ed25519",
        "vm_known_hosts": keys / "known_hosts",
        "vm_qmp_address": str(run / "qmp.sock"),
        "vm_screens_dir": run / "screens",
    }


def direct(path: Path, *, optional: bool = False) -> bool:
    """Require the configured location itself, even for a missing socket."""
    if path.resolve() != path:
        raise ValueError("redirected test path")
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return False
        raise
    if (
        path.is_symlink()
        or path.is_junction()
        or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)
    ):
        raise ValueError("redirected test file")
    return True


def _expected(values: dict, expected: dict) -> None:
    for key, value in expected.items():
        if values.get(key) != value:
            raise ValueError(f"missing or unexpected {key} for test target")


def _standin(base: Path, values: dict, port: int) -> None:
    queue = base / "queue"
    files = {
        "server_program": base / "bin" / "llama-server.exe",
        "model_file": base / "model.gguf",
        "vision_file": base / "mmproj.gguf",
    }
    _expected(values, {**files, "server_url": f"http://127.0.0.1:{port}"})
    args = values.get("server_args", [])
    if args[:2] != ["--queue", str(queue)] or any(
        arg.split("=", 1)[0] in ("--host", "--port", "--queue") for arg in args[2:]
    ):
        raise ValueError("missing or unexpected stand-in server arguments")
    for path in (queue, *files.values()):
        direct(path)


def verify_machine(folder: Path, values: dict) -> None:
    if values.get("inference", "managed") != "managed":
        raise ValueError("test targets require their designated managed server")
    channels = machine_channels(disposable_root())
    _expected(values, {"world": "vm", **channels})
    if values.get("ssh_program", config.WINDOWS_SSH) != config.WINDOWS_SSH:
        raise ValueError("unexpected test SSH program")
    base = folder / "standin"
    if direct(base, optional=True):
        _standin(base, values, STANDIN_PORT)
    else:


        _expected(
            values,
            {
                "server_program": config.Settings.server_program,
                "server_url": config.Settings.server_url,
            },
        )
        if any(arg.split("=", 1)[0] == "--queue" for arg in values.get("server_args", [])):
            raise ValueError("stand-in queue without a stand-in server")
    for key in ("vm_key_file", "vm_harness_key_file", "vm_known_hosts"):
        direct(channels[key])
    direct(channels["vm_screens_dir"], optional=True)
    direct(Path(channels["vm_qmp_address"]), optional=True)


def verify_folder(folder: Path, values: dict, mark: dict) -> None:
    if values.get("inference", "managed") != "managed":
        raise ValueError("test targets require their designated managed server")
    base = folder / "standin"
    keys, root = base / "machine-keys", base / "vmroot"
    machine = base / "machine"
    port = mark.get("port")
    if (
        type(port) is not int
        or not 0 < port <= LAST_PORT
        or f"http://127.0.0.1:{port}" == config.Settings.server_url
    ):
        raise ValueError("unexpected stand-in port")
    _expected(
        mark,
        {
            "world": "stand-in",
            "launcher": str(base / "bin" / "llama-server.exe"),
            "queue": str(base / "queue"),
            "machine": str(machine),
            "vmroot": str(root),
        },
    )
    channels = {
        "vm_key_file": keys / "stand-in-key",
        "vm_harness_key_file": keys / "stand-in-harness-key",
        "vm_known_hosts": keys / "known_hosts",
        "vm_screens_dir": root / "run" / "screens",
    }
    _expected(
        values,
        {
            "world": "vm",
            "vm_qmp_address": str(root / "run" / "qmp.sock"),
            **channels,
        },
    )
    _standin(base, values, port)
    for path in (machine, machine / "home" / "user", *channels.values()):
        direct(path)
