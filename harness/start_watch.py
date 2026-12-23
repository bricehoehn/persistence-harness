"""The start of a machine whose runs have a disk of their own (the application's), watched while
vm/start.ps1 waits for it. That script waits up to 5 minutes for a machine that can never come up:
one whose internet guard has ended, or that does not respond at all. Here such a start ends as soon
as that is seen, what it had started is shut down again, and the reason is said in plain words.
Only a machine that is on and still starting up after that time is left on.

This only looks. What is ended is ended by the caller's `clear`, which is bound to this very start,
and nothing is done once a stop was made: then that stop has the machine."""

import contextlib
import re
import subprocess
import time
from pathlib import Path

from . import power

PROJECT = Path(__file__).resolve().parent.parent

FAILED = "This start failed: "
ON = "The machine is on and is still starting up. That can take up to 5 minutes."
CLEARING = "What this start had started is being shut down. That can take up to 2 minutes."
OFF_AGAIN = "Nothing of what this start had started is left on."
LEFT_ON = "It is not certain that everything this start had started is off."

UNKNOWN = "It is not known why. Often a virus scanner holds it back, or too little memory is free. "
GUARD = "the program that guards the machine's internet has ended. " + UNKNOWN
SILENT = "the model's machine was started but does not respond. " + UNKNOWN


SLOW = (
    "the model's machine is on, but is still starting up. "
    "Press Start again in a few minutes: it goes on from there. "
)
ENDED = "the model's machine ended by itself while it was starting. "

REASONS = (
    (r"host forwarding rule", "Another program uses the port that it needs. Restart the PC. "),
    (
        r"set up guest memory|allocate memory|paging file",
        "Too little memory is free. Close some programs. ",
    ),
    (r"whpx|accelerator", "Windows could not run a virtual machine. Restart the PC. "),
)
SILENT_SECONDS = 60.0
LOOK_SECONDS = 1.0
ENDS_SECONDS = 30.0


def _guard_gone(vm) -> bool:
    """The machine runs, and the internet guard that was started for it does not any more."""
    known, supervisor = power.ready_supervisor(vm)
    if not known or not supervisor or supervisor.get("internet") is not True or vm.mark.exists():
        return False
    if not power._machine_processes(vm).verified:
        return False
    guard = power.read_record(vm.run / "proxy.pid", strict=True)
    if guard is None:
        return True
    who, seen = power._looked_at(guard["pid"])
    return power.identified(guard) and seen and (who is None or who[0] != guard["created"])


def _responds(vm) -> bool:
    try:
        return bool(power.qmp(vm.run / "qmp.sock", "query-status", timeout=2))
    except (OSError, ValueError, TypeError, RecursionError):
        return False


def _why_ended(vm) -> str:
    said = ""
    with contextlib.suppress(OSError):
        said = (vm.root / "logs" / "qemu-stderr.log").read_text("utf-8", "replace")[-4000:]
    known = (words for pattern, words in REASONS if re.search(pattern, said, re.I))
    return ENDED + next(known, UNKNOWN)


class _Watch:
    def __init__(self, vm, say):
        self.vm, self.say = vm, say
        self.since = None
        self.on = False
        self.gone = 0

    def look(self) -> str:
        """Why this start cannot succeed any more, or nothing."""
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            self.gone = self.gone + 1 if _guard_gone(self.vm) else 0
            if self.gone > 1:
                return GUARD
            if self.on or not power.ready_supervisor(self.vm)[1]:
                return ""
            self.since = time.monotonic() if self.since is None else self.since
            if _responds(self.vm):
                self.on = True
                self.say(ON)
            elif time.monotonic() - self.since > SILENT_SECONDS:
                return SILENT
        return ""

    def after(self, code: int, began: float) -> str:
        """The same once start.ps1 has ended with `code`."""
        if code == 0:
            for _ in range(2):
                if not (why := self.look()) and not self.gone:
                    return ""
                if why == GUARD:
                    return why
                time.sleep(LOOK_SECONDS)
            return ""
        if power._machine_processes(self.vm).verified:
            return SLOW
        with contextlib.suppress(OSError):
            if (self.vm.run / "last-exit.json").stat().st_mtime >= began:
                return _why_ended(self.vm)
        return ""


def run(command, vm, say, *, stopped, clear):
    """Run start.ps1. Its exit code, or None when this start failed and that was said.
    `stopped`: whether a stop was made since this start began. `clear(responds)` shuts down what
    this start started, and gives whether nothing of it is left."""
    watch, began = _Watch(vm, say), time.time()
    process = subprocess.Popen(command, cwd=PROJECT)
    while (code := process.poll()) is None:
        if (why := watch.look()) and not stopped():
            break
        time.sleep(LOOK_SECONDS)
    else:

        why = watch.after(code, began) if code in (0, 1) else ""
        if not why or stopped():
            return code
    say(FAILED + why)
    if why == SLOW:
        return None
    say(CLEARING)
    cleared = clear(watch.on)
    try:
        process.wait(ENDS_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    say(OFF_AGAIN if cleared else LEFT_ON)
    say(FAILED + why)
    return None
