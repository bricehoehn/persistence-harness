"""Build the model's machine from scratch: keys, a fresh 64 GB disk and an unattended
Debian 13 install from the DVD image. The installer has no network device at all; it
powers off when done.

    python -I install.py --machine <folder> --qemu <folder> --dvd <file> --sha512 <hash>
                         --port <ssh port on 127.0.0.1>

Needs no administrator, no Git and no openssl: only this Python and Windows' own tar,
ssh-keygen, icacls and whoami. Gives, in the machine folder:

    keys\\               three new key pairs and known_hosts, for this Windows account only
    disks\\clean.qcow2   the finished disk, there only when this build's guest setup
                        reported its end on the serial line and the disk was checked
    logs\\install-serial.log, logs\\install-qemu.log

Everything unfinished lies in guest-build\\, which goes away at the end of every build and
at the start of the next one, so an interrupted build starts over. A finished disk is
never replaced. "install finished" says nothing of whether the machine starts.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent

sys.path[:0] = [str(HERE), str(HERE.parent)]
private = importlib.import_module("private")
winproc = importlib.import_module("winproc")
whpx = importlib.import_module("whpx")
write_initrd = importlib.import_module("make_initrd").write_initrd

SYSTEM32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
PAIRS = {
    "harness_ed25519": "harness",
    "harness-account_ed25519": "harness-account",
    "vm_host_ed25519": "vm-host",
}
KEY_FILES = {name + end for name in PAIRS for end in ("", ".pub")} | {"known_hosts"}
MEMORY_MB, CPUS = 4096, 4
NEEDED_BYTES = 10 * 2**30
MAX_PATH = 80
LAST_PORT = 65535


STALL_SECONDS = 1800


class BuildError(Exception):
    """The machine was not built. The text says why."""


@dataclass(frozen=True)
class Build:
    """What to build from, and where."""

    machine: Path
    qemu: Path
    dvd: Path
    sha512: str
    port: int
    zone: str = "Etc/UTC"

    @property
    def work(self) -> Path:
        return self.machine / "guest-build"

    @property
    def clean(self) -> Path:
        return self.machine / "disks" / "clean.qcow2"


def _tool(*argv, output: Path | None = None) -> str:
    """Run one short program to its end. Its output goes to a file or comes back as text."""
    with open(output, "xb") if output else contextlib.nullcontext(subprocess.PIPE) as out:
        done = subprocess.run(
            [str(a) for a in argv],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
    if done.returncode:
        said = (done.stderr or done.stdout or b"").decode(errors="replace").strip()
        raise BuildError(f"{Path(argv[0]).name} ended with {done.returncode}: {said[-400:]}")
    return "" if output else done.stdout.decode(errors="replace")





def _check(build: Build) -> None:
    for path in (build.machine, build.qemu, build.dvd):

        if (
            not path.is_absolute()
            or not re.fullmatch(r"[ -~]+", str(path))
            or re.search('[,"]', str(path))
        ):
            raise BuildError(
                f"Not usable as a path here (full path, plain English letters): {path}"
            )
    if len(str(build.machine)) > MAX_PATH:
        raise BuildError(f"The machine folder's path is longer than {MAX_PATH} characters.")
    if not 0 < build.port <= LAST_PORT:
        raise BuildError(f"Not a port: {build.port}")
    if not re.fullmatch(r"[A-Za-z0-9_+/-]+", build.zone):
        raise BuildError(f"Not the name of a time zone: {build.zone}")
    disks = [d for name in ("disk", "disks") for d in (build.machine / name).glob("*.qcow2")]
    if disks:
        raise BuildError(f"A disk is already there and stays as it is: {disks[0]}")


def _check_dvd(build: Build, cancelled: Callable[[], bool]) -> None:
    digest = hashlib.sha512()
    with open(build.dvd, "rb") as source:
        while block := source.read(2**22):
            if cancelled():
                raise BuildError("Cancelled.")
            digest.update(block)
    if digest.hexdigest() != build.sha512.lower():
        raise BuildError("The Debian disc image is not the expected one (its SHA-512 differs).")


def _private(folder: Path) -> None:
    """The machine folder holds programs that run: nobody else may be able to change them."""
    try:
        private.private_folder(folder)
    except private.PrivateError as error:
        raise BuildError(str(error)) from None





def only_mine(folder: Path) -> None:
    """Give a folder and what will be made in it to this Windows account alone."""
    sid = re.search(r"S-1-[0-9-]+", _tool(SYSTEM32 / "whoami.exe", "/user", "/fo", "csv", "/nh"))
    if not sid:
        raise BuildError("Windows did not name this account.")
    _tool(
        SYSTEM32 / "icacls.exe", folder, "/inheritance:r", "/grant:r", f"*{sid[0]}:(OI)(CI)F", "/Q"
    )


def write_known_hosts(keys: Path, port: int) -> None:
    """Pin the machine's own key for this port (again after a change of the port)."""
    kind, key = (keys / "vm_host_ed25519.pub").read_text(encoding="ascii").split()[:2]
    line = f"[127.0.0.1]:{port} {kind} {key}\n"
    (keys / "known_hosts").write_text(line, encoding="ascii", newline="\n")


def make_keys(keys: Path, port: int) -> None:
    keys.mkdir()
    only_mine(keys)
    for name, comment in PAIRS.items():
        keygen = SYSTEM32 / "OpenSSH" / "ssh-keygen.exe"
        _tool(keygen, "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", keys / name)
    write_known_hosts(keys, port)

    _tool(SYSTEM32 / "icacls.exe", keys / "*", "/reset", "/Q")


def _forget_keys(keys: Path) -> None:
    """Keys without any disk: left by a build that ended between its last two steps."""
    if not keys.exists():
        return
    other = {p.name for p in keys.iterdir()} - KEY_FILES
    if other:
        raise BuildError(f"{keys} holds other files; nothing was changed.")
    shutil.rmtree(keys)





def installer_command(build: Build) -> list[str]:
    work, logs = build.work.as_posix(), (build.machine / "logs").as_posix()
    disk = f"file={work}/clean.qcow2,if=virtio,format=qcow2,cache=writeback,discard=unmap"
    say = "auto=true priority=critical language=en country=US locale=en_US.UTF-8 keymap=us"
    machine = (
        f"-name guest-build -nodefaults -no-user-config -machine q35 -accel whpx -cpu {whpx.CPU}"
        f" -smp {CPUS} -m {MEMORY_MB} -rtc base=utc -no-reboot"
        " -nic none -device VGA,xres=1280,yres=800 -display none"
    )
    return [
        str(build.qemu / "qemu-system-x86_64.exe"),
        *machine.split(),
        *("-drive", disk),
        *("-drive", f"file={build.dvd.as_posix()},media=cdrom,readonly=on"),
        *("-kernel", f"{work}/vmlinuz", "-initrd", f"{work}/initrd-preseed.gz"),
        *("-append", f"{say} console=ttyS0,115200n8"),
        *("-serial", f"file:{logs}/install-serial.log"),
    ]


def _run_installer(build: Build, cancelled: Callable[[], bool]) -> None:
    """Run it to its end. It cannot outlive this program (Job Object)."""
    log = build.machine / "logs" / "install-qemu.log"
    job = winproc.kill_job()
    try:
        process = winproc.spawn(installer_command(build), str(log), job=job)
        try:
            seen, moved = None, time.monotonic()
            while True:
                code = process.wait(1)
                if code is not None:
                    if reason := whpx.pause_reason(log):
                        raise BuildError(reason)
                    break
                size = (build.work / "clean.qcow2").stat().st_size
                if size != seen:
                    seen, moved = size, time.monotonic()
                why = "Cancelled." if cancelled() else whpx.pause_reason(log)
                if not why and time.monotonic() - moved > STALL_SECONDS:
                    why = "The installer stood still; see logs\\install-serial.log"
                if why:
                    process.abort()
                    raise BuildError(why)
        finally:
            process.close()
    finally:
        winproc.k32.CloseHandle(job)
    if code:
        raise BuildError(f"QEMU ended with {code}; see {log}")


def _confirm(build: Build, stamp: str) -> None:
    """A clean end of QEMU says nothing of the guest's setup: this build's own line does."""
    marker = f"setup-done-{stamp}".encode()
    serial = (build.machine / "logs" / "install-serial.log").read_bytes()
    if not {marker, marker + b"\r"} & set(serial.split(b"\n")):
        raise BuildError("The guest's setup did not report its end; see logs\\install-serial.log")
    _tool(build.qemu / "qemu-img.exe", "check", build.work / "clean.qcow2")





@contextlib.contextmanager
def _alone(machine: Path):
    """One build at a time in a machine folder; Windows frees the lock with its owner."""
    with open(machine / "guest-build.lock", "wb") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise BuildError("Another build works in this folder.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _clear(work: Path) -> None:
    """Remove the unfinished build with its private keys, or say that they are still there."""
    if not os.path.lexists(work):
        return
    try:
        shutil.rmtree(work)
    except OSError as error:
        raise BuildError(f"Private files may remain in {work}: {error}") from error


def _build(build: Build, step: Callable[[str], None], cancelled: Callable[[], bool]) -> None:
    work, keys = build.work, build.machine / "keys"
    step("checking the disc image")
    _check_dvd(build, cancelled)
    work.mkdir()
    only_mine(work)
    make_keys(work / "keys", build.port)
    for name in ("vmlinuz", "initrd.gz"):
        _tool(SYSTEM32 / "tar.exe", "-xOf", build.dvd, f"install.amd/{name}", output=work / name)
    stamp = write_initrd(work / "initrd.gz", work / "initrd-preseed.gz", work / "keys", build.zone)
    _tool(build.qemu / "qemu-img.exe", "create", "-q", "-f", "qcow2", work / "clean.qcow2", "64G")
    step("installing")
    _run_installer(build, cancelled)
    step("checking the disk")
    _confirm(build, stamp)
    build.clean.parent.mkdir(exist_ok=True)
    (work / "keys").rename(keys)
    (work / "clean.qcow2").rename(build.clean)


def install(
    build: Build,
    step: Callable[[str], None] = lambda _text: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Build the machine and return its clean disk. BuildError: nothing usable was made.
    step is told what goes on; cancelled is asked about once a second."""
    _check(build)
    _private(build.machine)
    with _alone(build.machine):
        _check(build)
        _clear(build.work)
        _forget_keys(build.machine / "keys")
        if shutil.disk_usage(build.machine).free < NEEDED_BYTES:
            raise BuildError("Less than 10 GB is free on the machine folder's drive.")
        logs = build.machine / "logs"
        logs.mkdir(exist_ok=True)
        for name in ("install-serial.log", "install-qemu.log"):
            (logs / name).unlink(missing_ok=True)
        try:
            _build(build, step, cancelled)
        finally:
            _clear(build.work)
    return build.clean


def unpack_qemu(seven_zip_msi: Path, installer: Path, target: Path) -> None:
    """QEMU without its installer (that one asks for an administrator): Windows unpacks the
    7-Zip package without installing it, 7-Zip unpacks QEMU. The caller has checked both files.
    target appears only when complete."""
    _private(target.parent)
    part = target.with_name(target.name + ".part")
    _clear(part)
    part.mkdir(parents=True)
    try:

        command = f'"{SYSTEM32 / "msiexec.exe"}" /a "{seven_zip_msi}" /qn TARGETDIR="{part}\\7z"'
        code = subprocess.run(command, check=False).returncode
        if code:
            raise BuildError(f"Windows did not unpack 7-Zip (msiexec {code}).")
        _tool(part / "7z/Files/7-Zip/7z.exe", "x", "-y", f"-o{part / 'qemu'}", installer)
        if not (part / "qemu" / "qemu-system-x86_64.exe").is_file():
            raise BuildError("The QEMU package did not hold QEMU.")
        (part / "qemu").rename(target)
    finally:
        _clear(part)


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    kinds = {"machine": Path, "qemu": Path, "dvd": Path, "sha512": str, "port": int}
    for name, kind in kinds.items():
        parser.add_argument(f"--{name}", type=kind, required=True)
    try:
        clean = install(Build(**vars(parser.parse_args())), _say)
    except (BuildError, OSError) as error:
        sys.stderr.write(f"not built: {error}\n")
        return 1
    _say(f"install finished: {clean}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
