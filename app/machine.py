"""Setup's steps for the model's machine: its programs, a trial start, and the first real start of
the finished disk. The build itself is vm/build/install.py. Every program started here ends with
this one (a job object), and none of them reaches the internet."""

import importlib.util
import re
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import closing, suppress
from pathlib import Path

from app import system
from vm import whpx

if sys.platform == "win32":
    from vm import winproc

QEMU = "qemu-11.1.0"
PROGRAM = "qemu-system-x86_64.exe"
PYTHON = "egress-python"
CLEAN = "clean.qcow2"
PORTS = range(47622, 47630)
TRIAL_SECONDS, START_SECONDS, OFF_SECONDS = 5.0, 300.0, 90.0
SSH = system.SYSTEM32 / "OpenSSH" / "ssh.exe"
_BUILD = Path(__file__).resolve().parents[1] / "vm" / "build" / "install.py"
_SSH_OPTIONS = (
    "-F none -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none"
    " -o PreferredAuthentications=publickey -o PasswordAuthentication=no"
    " -o ForwardAgent=no -o ForwardX11=no -o ClearAllForwardings=yes -o RequestTTY=no"
    " -o ConnectTimeout=5 -o LogLevel=ERROR -o StrictHostKeyChecking=yes"
    " -o GlobalKnownHostsFile=none"
)


class MachineError(Exception):
    """The machine cannot be had so. The text is for the user."""


def builder():
    """vm/build/install.py. It lies in no package, as it also runs by itself."""
    spec = importlib.util.spec_from_file_location("machine_build", _BUILD)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def free_port(ports=PORTS) -> int:
    for port in ports:
        with closing(socket.socket()) as probe, suppress(OSError):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))
            return port
    raise MachineError(f"None of the ports {ports[0]} to {ports[-1]} is free on this PC.")


def give_python(machine: Path, source: Path | None = None, roots: Path | None = None) -> Path:
    """The machine's own copy of our Python, for its proxy: only the standard library, and the
    list of certificate authorities. Whole, or not there."""
    source = source or Path(sys.executable).parent
    target, part = machine / PYTHON, machine / (PYTHON + ".part")
    if (target / "python.exe").is_file():
        return target
    if target.exists():
        raise MachineError("The machine's own Python is not whole.")
    paths = [file for file in source.glob("python*._pth") if re.fullmatch(r"python\d+", file.stem)]
    if len(paths) != 1:
        raise MachineError("The program's own Python is not complete. Please install it again.")
    if roots is None:
        import certifi

        roots = Path(certifi.where())
    shutil.rmtree(part, ignore_errors=True)
    shutil.copytree(source, part, ignore=shutil.ignore_patterns("__pycache__"))
    (part / paths[0].name).write_bytes(f"{paths[0].stem}.zip\r\n.\r\n".encode("ascii"))
    shutil.copyfile(roots, part / "cacert.pem")
    part.rename(target)
    return target


class _Started:
    """A program in a job object of its own, its output in a file."""

    def __init__(self, line: list[str], log: Path):
        log.parent.mkdir(parents=True, exist_ok=True)
        log.unlink(missing_ok=True)
        self.log, self._job = log, winproc.kill_job()
        try:
            self.process = winproc.spawn(line, str(log), job=self._job)
        except BaseException:
            winproc.k32.CloseHandle(self._job)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        try:
            if self.process.alive():
                self.process.abort()
            self.process.close()
        finally:
            winproc.k32.CloseHandle(self._job)

    def words(self) -> str:
        with suppress(OSError):
            lines = self.log.read_text("utf-8", "replace").split("\n")
            return " ".join(x.strip() for x in lines[-6:] if x.strip())[-400:]
        return ""


def trial(machine: Path, seconds: float = TRIAL_SECONDS) -> str:
    """Whether Windows' hypervisor runs a machine here, by trying: an empty one, a few seconds.
    Return a setup prerequisite error or an empty string. A processor fault
    is a machine failure, so do not ask to enable the hypervisor again."""
    line = [
        str(machine / QEMU / PROGRAM),
        *("-name", "trial", "-nodefaults", "-no-user-config", "-machine", "q35"),
        *("-accel", "whpx", "-cpu", whpx.CPU, "-m", "256", "-nic", "none", "-display", "none"),
    ]
    try:
        with _Started(line, machine / "logs" / "trial.log") as started:
            code = started.process.wait(seconds)
            if reason := whpx.pause_reason(started.log):
                raise MachineError(reason)
            return "" if code is None else started.words() or f"it ended with {code}"
    except OSError as error:
        return f"it could not be started ({error.strerror})"


def _command(machine: Path, disk: Path, port: int) -> list[str]:
    """As vm/start.ps1 starts it, with no way out and no display."""
    return [
        str(machine / QEMU / PROGRAM),
        *("-name", "first-start", "-nodefaults", "-no-user-config"),
        *("-machine", "q35,sata=off,smbus=off,vmport=off,hpet=off", "-accel", "whpx"),
        *("-cpu", whpx.CPU, "-smp", "4", "-m", "4096", "-rtc", "base=utc", "-no-reboot"),
        *("-drive", f"file={disk.as_posix()},if=virtio,format=qcow2,cache=writeback"),
        "-netdev",
        f"user,id=net0,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:{port}-:22",
        *("-device", "virtio-net-pci,netdev=net0", "-device", "bochs-display"),
        *("-display", "none", "-serial", "none", "-monitor", "none"),
    ]


def _guest(machine: Path, port: int, command: str) -> tuple[int, str]:
    keys = machine / "keys"
    line = [str(SSH), *_SSH_OPTIONS.split(), "-i", str(keys / "harness_ed25519"), "-p", str(port)]
    line += ["-o", f'UserKnownHostsFile="{keys / "known_hosts"}"', "--", "user@127.0.0.1", command]
    try:
        done = subprocess.run(
            line,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 255, str(error)
    return done.returncode, (done.stdout + done.stderr).strip()


def first_start(
    machine: Path, port: int, cancelled: Callable[[], bool] = lambda: False, guest=_guest
) -> None:
    """One real start of the finished disk, until it can be spoken to. What the machine writes
    goes into a layer that is thrown away: the clean disk stays as it was built."""
    layer = machine / "run" / "first-start.qcow2"
    layer.parent.mkdir(exist_ok=True)
    layer.unlink(missing_ok=True)
    clean = (machine / "disks" / CLEAN).as_posix()
    made = subprocess.run(
        [str(machine / QEMU / "qemu-img.exe"), "create", "-q", "-f", "qcow2", "-F", "qcow2"]
        + ["-b", clean, str(layer)],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if made.returncode:
        raise MachineError(f"The machine's disk could not be used: {made.stderr.strip()[-300:]}")
    said, until = "it did not answer", time.monotonic() + START_SECONDS
    try:
        with _Started(_command(machine, layer, port), machine / "logs/first-start.log") as started:
            while True:
                if cancelled():
                    raise MachineError("Stopped on request.")
                exited = started.process.wait(1)
                if reason := whpx.pause_reason(started.log):
                    raise MachineError(reason)
                if exited is not None:
                    raise MachineError(f"The machine ended by itself: {started.words()}")
                code, said = guest(machine, port, "echo ready")
                if reason := whpx.pause_reason(started.log):  # (paused while it was asked)
                    raise MachineError(reason)
                if code == 0 and said == "ready":
                    break
                if time.monotonic() > until:
                    raise MachineError(f"The machine started but did not answer: {said[-300:]}")
            guest(machine, port, "sudo poweroff")
            started.process.wait(OFF_SECONDS)
    except OSError as error:
        raise MachineError(f"The machine could not be started: {error}") from None
    finally:
        with suppress(OSError):
            layer.unlink(missing_ok=True)


def _missing(machine: Path) -> Path | None:
    keys = ("harness_ed25519", "harness-account_ed25519", "known_hosts")
    needed = [machine / "disks" / CLEAN, *(machine / "keys" / name for name in keys)]
    return next((file for file in needed if not file.is_file()), None)


def built(machine: Path) -> bool:
    return _missing(machine) is None


def lost(machine: Path) -> Path | None:
    """What is missing of a machine that is not built again, as disks of runs are there (the build
    refuses beside any disk)."""
    disks = (file for name in ("disk", "disks") for file in (machine / name).glob("*.qcow2"))
    return _missing(machine) if any(file.name != CLEAN for file in disks) else None


def group(name: str) -> str:
    """The firewall rules' group: the product's name, as the uninstaller looks for it."""
    return re.sub(r"[^A-Za-z0-9 ._-]", "", name) or "Application"
