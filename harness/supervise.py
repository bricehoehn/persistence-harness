"""Keeps one life running: runs `harness.run` for it as a child process and
starts it again when it ends unexpectedly.

    python -m harness.supervise --life <folder>

Every step of the loop is safe to repeat after a crash, so starting the harness
again is always safe. It is not started again when it ended because someone
asked (Ctrl+C, or `owner … stop`; an emergency stop too, which also keeps it from
starting at all until `power … resume`), because the model itself ended it (the model's
`terminate_execution_permanently` tool: then it is not even started, until `owner … start-again`), because the harness stopped the life itself (the owner must
look, then run it once with --clear-alert), or because the life cannot be
started as it is set up. Restarts wait longer each time; past `restarts_per_hour`
restarts within an hour the supervisor gives up. Whenever it ends for any reason
but a stop by hand, ALERT.txt gets a line. Each start and how each run ended go
to the host log. Beside it, a thread makes the life's daily backup (`backup.py`),
so a harness that is stuck or crashing does not stop the backups.

Ctrl+C here reaches the harness too (they share the console): it stops
cleanly, and the supervisor ends with it; the model's machine keeps running. Closing this
window (a life with the model's machine) also shuts the model's machine down (startwindow.py)."""
from __future__ import annotations

import argparse
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import startwindow
from .backup import Backups
from .config import Settings
from .control import Control, host_log, write_alert
from .life_folder import LifeError, refused_because_ended, report_unreported_end
from .life_folder import target_settings as life_settings
from .power import SUPERVISOR_RECORD, read_record, refused_after_emergency, write_record
from .run import EXIT_AT_ONCE, EXIT_BY_HAND, EXIT_ENDED, EXIT_SETUP, EXIT_STOPPED, console
from .startguard import start_refused

FIRST_WAIT = 10
LONGEST_WAIT = 600
STEADY_SECONDS = 600
HOUR = 3600
BY_HAND = "the harness was stopped by hand"
BY_HIM = ("the model itself ended it (the model's terminate_execution_permanently tool); ALERT.txt has "
          "the line about it")
BY_EMERGENCY = "an emergency stop was made (ALERT.txt has its line); Start the model.cmd continues"


def _token(s: Settings) -> Optional[str]:
    """The stop counts now, the life's and the model's machine's (power.generation_token)."""
    from .power import VmPaths, generation_token
    return generation_token(s, VmPaths.for_life(s))


def _moved(s: Settings, began: Optional[str]) -> bool:
    """A stop of this life, or of the model's machine, made since the start began."""
    from .power import VmPaths, stopped_since
    return stopped_since(s, VmPaths.for_life(s), began)


def harness_command(folder: Path, began: Optional[str] = None) -> list[str]:
    """`began`: the stop generation the start this run belongs to read as its first act:
    the harness takes back only a stop asked for before then (Control.take_back_stop_request)."""
    return [sys.executable, "-m", "harness.run", "--life", str(folder)] + (
        ["--began-generation", began] if began else [])


def stopped_by_harness(s: Settings) -> bool:
    """Whether the life is marked as stopped by the harness itself (read only)."""
    if not s.db_path.is_file():
        return False
    try:
        db = sqlite3.connect(f"{s.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            row = db.execute("SELECT value FROM state WHERE key='stopped'").fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return False
    return row is not None and row[0] not in ("null", "")


def why_not_again(code: int, s: Settings) -> Optional[str]:
    """Why a run that ended with `code` must not be started again, or None."""
    if Control(s.control_dir).emergency():
        return BY_EMERGENCY
    if code in (EXIT_BY_HAND, EXIT_AT_ONCE):
        return BY_HAND
    if code == EXIT_ENDED:
        return BY_HIM
    if code == EXIT_SETUP:
        return "the life cannot be started as it is set up (see the harness's own message)"
    if code == EXIT_STOPPED and stopped_by_harness(s):
        return "the harness stopped the life; deal with ALERT.txt, then run it once with --clear-alert"
    if Control(s.control_dir).stop_request():
        return BY_HAND
    return None


def supervise(folder: Path, s: Settings, *,
              run: Callable[[list[str]], int] = lambda cmd: subprocess.call(cmd),
              sleep: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.monotonic,
              backups: Optional[Backups] = None,
              began: Optional[str] = None) -> int:
    """Run the life's harness until it ends for a reason that needs no restart.
    Returns the exit code of the last run, or 1 when the supervisor gave up.
    Meanwhile the life's daily backup (`backups`, by default made from the
    settings) runs in a thread of its own, whatever the harness is doing.
    `began`: the stop generation the start read as its first act (Start the model.cmd gives it;
    by default the one now): a stop of any kind made since then is never taken back, and
    after one the harness is not started (again)."""
    began = began or _token(s)
    log = lambda text: host_log(s.host_log_path, f"supervisor: {text}", s.log_max_bytes)
    refused = refused_because_ended(s, folder)
    if refused:
        report_unreported_end(s)
        log(f"not started: {refused}")
        console(refused)
        return EXIT_ENDED
    refused = refused_after_emergency(s, folder)
    if refused:
        log(f"not started: {refused}")
        console(refused)
        return EXIT_SETUP
    backups = backups or Backups(s)
    backups.start()
    try:
        code = _keep_running(folder, s, run, sleep, clock, log, began)
    finally:
        backups.stop()
    if code == EXIT_ENDED and (not s.db_path.is_file() or backups.check(force=True) is None):
        with suppress(OSError):
            console("The final backup was not confirmed.")
    return code


def _keep_running(folder: Path, s: Settings, run: Callable[[list[str]], int],
                  sleep: Callable[[float], None], clock: Callable[[], float],
                  log: Callable[[str], None], began: Optional[str]) -> int:
    def interrupted() -> bool:
        return isinstance(run, _ConsoleRun) and run.interrupted

    restarts: deque[float] = deque()
    wait = FIRST_WAIT
    while True:
        log("starting the harness")
        run_began = clock()


        command = harness_command(folder, began)
        if _moved(s, began) or interrupted():
            log("a stop was asked for since this start began; the harness is not started")
            console("a stop was asked for; the harness is not started")
            return EXIT_BY_HAND
        code = run(command)
        lasted = clock() - run_began
        reason = why_not_again(code, s)
        if reason is None and interrupted():
            reason = BY_HAND
        if reason:
            log(f"the harness ended with code {code}: {reason}; the supervisor ends too")
            console(f"the harness ended (code {code}): {reason}")
            if reason not in (BY_HAND, BY_HIM, BY_EMERGENCY):

                write_alert(
                    s.data_dir,
                    f"the supervisor ended after its harness ended with code {code}: {reason}",
                )
            return code
        now = clock()
        while restarts and now - restarts[0] > HOUR:
            restarts.popleft()
        if len(restarts) >= s.restarts_per_hour:
            text = (f"the harness ended unexpectedly {len(restarts) + 1} times within an hour "
                    f"(last exit code {code}); the supervisor gave up. Start it again by hand "
                    f"once the cause is found (the host log has each run).")
            log(text)
            write_alert(s.data_dir, text)
            console(text)
            return 1
        wait = FIRST_WAIT if lasted >= STEADY_SECONDS else wait
        log(f"the harness ended unexpectedly with code {code} after {lasted:.0f} seconds; "
            f"starting it again in {wait} seconds")
        console(f"the harness ended unexpectedly (code {code}); starting it again in {wait} seconds")
        sleep(wait)
        if Control(s.control_dir).emergency():
            log("an emergency stop was made while waiting to start the harness again; the "
                "supervisor ends")
            console("an emergency stop was made; the harness is not started again")
            return EXIT_BY_HAND
        if Control(s.control_dir).stop_request() or _moved(s, began) or interrupted():
            log("a stop was asked for while waiting to restart; the supervisor ends")
            console("a stop was asked for; the harness is not started again")
            return EXIT_BY_HAND
        restarts.append(clock())
        wait = min(wait * 2, LONGEST_WAIT)


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m harness.supervise", allow_abbrev=False,
                                description="Keep one life running; start it again after a crash.")
    p.add_argument("--life", type=Path, required=True, help="the life's folder")
    p.add_argument("--check-ended", action="store_true",
                   help="only say whether the model itself ended this life (exit code 4 if so), or "
                        "whether an emergency stop is in force (exit code 2 if so)")


    startwindow.add_start_arguments(p)
    args = p.parse_args(argv)
    from .run import relative_life
    refused = relative_life(args.life, "harness.supervise")
    if refused:
        print(refused, file=sys.stderr)
        return EXIT_SETUP
    try:
        s = life_settings(args.life)
    except LifeError as e:
        print(e, file=sys.stderr)
        return EXIT_SETUP
    if args.check_ended:
        refused = refused_because_ended(s, args.life)
        if refused:
            report_unreported_end(s)
            print(refused)
            return EXIT_ENDED
        refused = refused_after_emergency(s, args.life)
        if refused:
            print(refused)
            return EXIT_SETUP



        refused = start_refused(args.life, rights=s.world == "vm")
        if refused:
            print(refused)
            return EXIT_SETUP
        return 0
    began = args.began_generation if "+" in args.began_generation else _token(s)




    refused = start_refused(args.life, rights=s.world == "vm")
    if refused:
        print(refused, file=sys.stderr)
        return EXIT_SETUP
    return _supervise_window(args, s, began)


def _supervise_window(args, s, began):
    try:
        if reason := refused_because_ended(s, args.life):
            report_unreported_end(s)
            console(reason)
            return EXIT_ENDED
        with startwindow.claim(s, began, args.window_id) as window:
            return _run_claimed(args.life.resolve(), s, began, window)
    except (LifeError, OSError) as error:
        console(str(error))
        return EXIT_SETUP


def _run_claimed(life, s, began, window):
    run = _ConsoleRun()
    signal.signal(signal.SIGINT, _ctrl_c(Control(s.control_dir), run))
    if s.world == "vm":
        run.window = window
        os.environ[startwindow.WINDOW_ID] = window
        startwindow.arm(lambda: startwindow.window_closed(life, s, after_stop=False, began=began))
    record = s.data_dir / SUPERVISOR_RECORD
    with suppress(OSError):
        write_record(record, window=window)
    try:
        return supervise(life, s, began=began, run=run)
    finally:
        with suppress(OSError):
            if (read_record(record) or {}).get("pid") == os.getpid():
                record.unlink(missing_ok=True)


class _ConsoleRun:
    """Remember Ctrl+C for this supervisor even if the stop request cannot be written."""

    def __init__(self):
        self.interrupted = False
        self.window = None

    def __call__(self, command: list[str]) -> int:
        if self.window:
            command = [*command, "--window-id", self.window]
        return subprocess.call(command)


def _ctrl_c(control: Control, run: _ConsoleRun | None = None) -> Callable[[int, object], None]:
    if run is None:
        run = _ConsoleRun()

    def handler(_signum: int, _frame: object) -> None:
        at_once = run.interrupted
        run.interrupted = True
        with suppress(OSError):
            control.request_stop(at_once=at_once)

    return handler


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
