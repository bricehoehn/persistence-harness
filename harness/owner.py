"""The owner's commands, for one life, from outside the loop (see USAGE).

The owner command (and the window, through it) is the only way a message that
arrived is made: it writes to the mailbox on the host, which nothing of the model's can
reach. The model is shown it headed only "message", with nothing about who sent it.
Everything here that changes the life is written to the private owner log."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable, NoReturn, Optional, Sequence

from . import archive as A
from . import backup, checkpoint_load, contacts, health, mailbox, own_engine, pressure, stopfacts
from .archive import Archive
from .config import Settings, StopDefaults
from .control import (ALERT_FILE, GENTLE_STOP_SECONDS, Control, for_terminal, owner_log,
                      remove_held)
from .mailbox import his_mail, mark_read, unread_mail, unread_names
from .life_folder import (
    LIFE_FILE,
    NOT_STARTED,
    SETTINGS_LOCK,
    LifeError,
    begun_with,
    end_file,
    end_mark,
    harness_running,
    target_path,
)
from .life_folder import target_settings as life_settings
from .live import waiting_before_first_step
from .model_state import STATUS_KEY as MODEL_STATE_STATUS
from .stop_records import is_pc_hold
from .notes import NotesFile, NotesVersion
from .post import door_problem
from .store import Store
from .text import READ_MARK, one_line, shown_day
from .wake import fmt_span, fmt_ts
from .watches import owner_lines as watch_lines
from .world.files import Files, FilesError, FilesUnavailable, FolderFiles
from .world_tools import for_life

COMMAND = "python -m harness.owner --life <life folder>"
USAGE = f"""\
  {COMMAND} status
  {COMMAND} health          (speed, memory and file growth over the life; calls not run, by kind
                            and day; the last good backup)
  {COMMAND} send "the message"
  {COMMAND} send --file letter.txt
  {COMMAND} send "the message" --picture photo.png   (up to 4 pictures)
  {COMMAND} read            (read --all shows every message)
  {COMMAND} pc on           (pc off when you are done)
  {COMMAND} stop            (gently, as Ctrl+C in the model's window)
  {COMMAND} stop --with-machine  (also requests shutdown for a matching machine only)
  {COMMAND} stop --now      (at once: a reply being written is cut off, and kept if there is time)
  {COMMAND} stop --emergency  (cuts the model's way out, ends the model at once, freezes the model's machine)
  {COMMAND} notes           (notes 12 shows version 12)
  {COMMAND} restore 12
  {COMMAND} start-again     (after the model itself ended it; asks you to type yes)
  {COMMAND} backup-check    (puts the newest backup back in a temporary folder and checks it)
  {COMMAND} contacts        (names the model's machine reached for the first time today; --day 2030-01-31
                             for another day, --all for every name reached that day)
  {COMMAND} files record    (the record of the model's machine's files kept beside the model's archive:
                             --day 2030-01-31, --path <path>, --last 40; it first says how far
                             the record has got and whether it is behind; --copy <ref> shows a
                             kept copy by the reference an event gives)
(--data <data folder> may stand in for --life except for a life's restore.
 Restoring from a standalone data folder needs --world <the model's disk folder>.)"""


class OwnerError(Exception):
    """Something the owner asked for that cannot be done; says what to do instead."""




MESSAGES_DISABLED = "Messages are disabled for this run. Nothing was sent."



NOT_DELIVERED = ("Kept, but not delivered: this life has no door for messages (door = \"none\" "
                 "in its settings), so the model will never see this message. It stays in the inbox "
                 "folder.")




POST_SENT = ("Sent. It is listed in ~/Post/inbox on the model's machine at the model's next step, or within "
             "about a minute while the model waits{notice}. Its text is put on the model's machine only when "
             "the model asks for it with post read.")
POST_HELD = ("Sent, and held outside the model's machine: the model's context is in its last stage (from "
             "{gate:,} tokens the model's shell commands are not carried out). It is listed in ~/Post/inbox "
             "at the first step of the model's next context, which begins after the model's last reply or when "
             "the model ends this one{notice}. Its text is put on the model's machine only when the model asks for it "
             "with post read.")
POST_NOTICE = {True: '; then the model\'s time line says "post: 1 unread message" (or how many), and a pause ends '
                     'early',
               False: '; then the model\'s time line says "post: 1 unread message" (or how many); nothing ends a '
                      'pause early'}


def post_sent(s: Settings) -> str:
    """What `send` says with the app: where the message goes, and whether it is held now."""
    from .post import held_now
    notice = POST_NOTICE[bool(s.post_notice)]
    try:
        try:
            s.db_path.stat()
        except FileNotFoundError:
            return POST_SENT.format(notice=notice)
        with contextlib.closing(_open(s)) as store:
            held = held_now(s, store)
    except Exception:
        mailbox.send_warning("The current post delivery status could not be checked.")
        return "Sent to the inbox."
    return (POST_HELD.format(gate=s.handover_gate_tokens, notice=notice) if held
            else POST_SENT.format(notice=notice))


def mailbox_status(s: Settings) -> str:
    """What a sent message shows at the next wake in mailbox mode."""
    if s.mail_delivery == "notice":
        return (
            "Sent. At the next wake the model sees the unread count. "
            "The message is shown through read_mail. Mail ends a pause early."
        )
    return "Sent. The model sees it at the model's next wake (mail ends a pause early)."


def messages_disabled(s: Settings, began: dict) -> bool:
    """A locked no-message profile applies before first start and survives settings edits."""
    if getattr(s, "lock_settings", False) and not s.mailbox and not s.post_program:
        return True
    return SETTINGS_LOCK in began and began.get("door") == "none"


def send_mail(s: Settings, text: str, now: Optional[float] = None, *,
              pictures: Sequence[Path] = (),
              max_chars: Optional[int] = mailbox.LIMIT_FROM_SETTINGS, **how) -> Path:
    """Put a message from the owner in the model's inbox, and write it to the owner log. `how`:
    `at_once` and `named` of mailbox.send_mail.
    `pictures`: up to 4 PNG or JPEG files of at most 10 MB each, shown to the model
    after the message (refused, with a plain line, when the life's server runs
    without the vision file)."""
    try:
        began = begun_with(s.db_path) if isinstance(s, Settings) else {}
    except (LifeError, OSError, ValueError) as error:
        raise OwnerError("Message settings could not be checked. Nothing was sent.") from error
    if messages_disabled(s, began):
        raise OwnerError(MESSAGES_DISABLED)
    if checkpoint_load.pending(s.data_dir.parent):
        raise OwnerError("A checkpoint is being loaded. Send the message after it.")
    try:
        path = mailbox.send_mail(s, text, now, pictures=pictures, max_chars=max_chars, **how)
    except mailbox.MailError as e:
        raise OwnerError(str(e)) from None
    except OSError as e:
        raise OwnerError(f"The message could not be put in the model's inbox ({e}). Nothing was "
                         f"sent.") from None
    try:
        owner_log(
            s.owner_log_path,
            "mail_sent",
            file=path.name,
            text=text,
            pictures=[str(p) for p in pictures],
        )
    except Exception:
        mailbox.send_warning("The owner log entry could not be confirmed.")
    return path


def log_message(s: Settings, action: str, name: str, **detail) -> None:
    """What the owner did to a message that waited, in the owner's log. Never undone for it."""
    with contextlib.suppress(Exception):
        owner_log(s.owner_log_path, action, file=name, **detail)


def waiting_for_him(s: Settings) -> int:
    """Messages to the model that the loop has not delivered yet."""
    if not s.mail_in_dir.is_dir():
        return 0
    store = _open(s)
    try:
        return mailbox.waiting_for_him(s, store)
    finally:
        store.close()





def set_pc(s: Settings, on: bool) -> None:
    Control(s.control_dir).set_pc_in_use(on)
    owner_log(s.owner_log_path, "pc_on" if on else "pc_off")









STOP_WAIT_SECONDS = GENTLE_STOP_SECONDS + 30 + 15
STOP_NOW_WAIT_SECONDS = 30
STOP_POLL_SECONDS = 0.5



GONE_WAIT_SECONDS = 10.0
GONE_POLL_SECONDS = 0.1


def _minutes_and_seconds(seconds: float) -> str:
    """A wait as the line says it: "2 minutes 45 seconds", "1 minute", "30 seconds"."""
    m, sec = divmod(int(round(seconds)), 60)
    parts = ([f"{m} minute" + ("" if m == 1 else "s")] if m else []) + \
        ([f"{sec} second" + ("" if sec == 1 else "s")] if sec or not m else [])
    return " ".join(parts)


def _stop_error(text: str) -> None:
    """Last reporting channel for a stop. Both streams can be closed or on a full disk."""
    with contextlib.suppress(Exception):
        sys.stderr.write(for_terminal(text) + "\n")
        sys.stderr.flush()


def _stop_output(say: Callable[[str], None]) -> Callable[[str], None]:
    """A failed progress report must never interrupt the next stop step."""

    def report(text: str) -> None:
        try:
            say(text)
        except Exception:
            _stop_error(text)

    return report


def _stop_log(s: Settings, say, action: str, **detail) -> None:
    try:
        owner_log(s.owner_log_path, action, **detail)
    except Exception as error:
        say(f"The owner log entry for {action} could not be written ({type(error).__name__}).")


def _stop_failure_detail(error: Exception) -> str:
    """Keep ordinary file errors readable even if damaged data cannot be formatted."""
    if isinstance(error, (OSError, LifeError)):
        with contextlib.suppress(Exception):
            return str(error).strip() or type(error).__name__
    return type(error).__name__


def _escalate_stop(s: Settings, control: Control, say) -> None:
    """A failed second write still leads to the usual wait and ownership checks."""
    try:
        control.request_stop(True)
    except Exception as error:
        say(
            f"The request to stop at once could not be written ({_stop_failure_detail(error)}). "
            "The wait before ending the harness by force still applies."
        )
        _stop_log(s, say, "stop_escalation_failed")
    else:
        _stop_log(s, say, "stop_escalated")


class _UnconfirmedExit(str):
    """A stop report whose text must not be taken for evidence that the process exited."""


class _ExitNotVerified(OwnerError):
    """An unsuccessful stop with no proof of harness exit."""


class _AfterHarnessExit(OwnerError):
    """Only an independent server or recording failure remains."""


def _machine_failure(result: str | OwnerError, message: str) -> OwnerError:
    """Keep the harness evidence when adding a failure of the machine step."""
    uncertain = isinstance(result, (_UnconfirmedExit, _ExitNotVerified))
    error = _ExitNotVerified if uncertain else OwnerError
    return error(f"{result}\n{message}")


def _finish_with_machine(s: Settings, vm, stop_harness, say, window=None) -> str:
    try:
        result = stop_harness(True)
    except _AfterHarnessExit as failure:
        result = str(failure)
        if harness_running(s.lock_path):
            raise OwnerError(
                f"{result}\nThe life is locked again. The machine shutdown was not attempted."
            ) from failure
        machine = _machine_after_stop(s, True, say, expected=(vm, window), result=result)
        raise OwnerError(result + machine) from failure
    machine = _machine_after_stop(s, True, say, expected=(vm, window), result=result)
    if isinstance(result, _UnconfirmedExit):
        return _UnconfirmedExit(result + machine)
    return result + machine


def stop_life(s: Settings, at_once: bool = False, *, with_machine: bool = False, say=print,
              wait_seconds: Optional[float] = None, sleep=time.sleep,
              clock=time.monotonic, counted: Optional[bool] = None) -> str:
    """Stop the running harness gently, as one Ctrl+C in its window does: what is
    under way (a reply being written, a tool call running) finishes, for at most
    GENTLE_STOP_SECONDS; then it stops at once, as `at_once` (two Ctrl+C) does from
    the start: a reply being written is cut off and kept. A harness that has not
    ended STOP_NOW_WAIT_SECONDS after that is ended by force (and its model server).
    Waits until it has let go of the life's lock. The supervisor takes it as a stop
    by hand: no restart, no alert. Starting it again takes the request back.
    `with_machine`: then the model's machine is shut down cleanly (vm\\stop.ps1).
    `wait_seconds`: how long to wait before stopping at once (gentle) or before
    ending it by force (at once). `counted`: the stop request has already been written
    (`stop_from_folder`), and whether it was counted; None: it is written here.
    With the machine, from before the machine's stop is counted until this stop has ended, a
    record says that the machine is being shut down (startwindow.mark_stopping): a start, the
    model's window and the page read it."""
    say = _stop_output(say)

    def stop_harness(machine):
        return _stop_life(
            s,
            at_once,
            with_machine=machine,
            say=say,
            wait_seconds=wait_seconds,
            sleep=sleep,
            clock=clock,
            counted=counted,
        )

    if not with_machine:
        return stop_harness(False)
    from . import power

    try:
        vm = power.VmPaths.for_life(s)
    except Exception as error:
        missing = (
            f"The machine folder could not be determined ({_stop_failure_detail(error)}). "
            "The model's machine shutdown was not attempted."
        )
        if counted is None:
            raise OwnerError(missing) from error
        try:
            result = stop_harness(False)
        except OwnerError as failure:
            raise _machine_failure(failure, missing) from failure
        raise _machine_failure(result, missing) from error

    return _stop_with_machine(s, vm, stop_harness, say)


def _stop_with_machine(s, vm, stop_harness, say, window=None):
    from . import power, startwindow

    marked = startwindow.mark_stopping(vm, s.data_dir.parent)
    try:

        try:
            if window:
                window.verify(s, vm)
                window.count = power.count_window_close(vm, window.count)
            else:
                power.bump_machine(vm)
        except Exception as error:
            if window:
                raise OwnerError(
                    f"{stop_harness(False)} The machine stop was not verified."
                ) from error
            say(
                "The model's machine's stop count could not be raised "
                f"({_stop_failure_detail(error)}). A start begun before this stop could still "
                "start the model's machine. Check it by hand afterwards."
            )
        return _finish_with_machine(s, vm, stop_harness, say, window)
    finally:
        if marked:
            startwindow.unmark_stopping(vm)


class _HarnessHistory:
    """Candidates still to check and those actually seen running during the wait."""

    def __init__(self, s: Settings):
        self.settings = s
        self.seen: list[dict] = []
        self.running: list[dict] = []

    def look(self) -> None:
        _note_running(self.settings, self.seen, self.running)


def _stop_life(s: Settings, at_once: bool, *, with_machine: bool, say, wait_seconds: Optional[float],
               sleep, clock, counted: Optional[bool]) -> str:
    control = Control(s.control_dir)
    if counted is None:
        counted = control.request_stop(at_once)
    if not counted:
        say(f"The stop could not be counted (another program holds {control.dir / 'stop-generation'}, "
            f"or it is read-only), so it is written as uncounted: no start takes it back. The "
            f"next Start the model.cmd counts it and starts nothing; the one after that goes on.")
    _stop_log(s, say, "stop_now" if at_once else "stop", with_machine=with_machine)
    if not harness_running(s.lock_path):
        return (
            "The harness is not running under the life's lock. (If its "
            "supervisor was waiting to start it again, it will not now.)"
        )




    history = _HarnessHistory(s)
    look = history.look
    look()
    say(
        "Asked the harness to stop at once; waiting for it to end (a reply the model is writing is "
        "cut off, and kept if there is time; the model is told later)."
        if at_once
        else "Asked the harness to stop gently; waiting for it to end. "
        "The reply the model is writing, or "
        f"the tool call running, finishes first (at most {fmt_span(GENTLE_STOP_SECONDS)}; then "
        f"the model is stopped at once)"
        + (
            ". The external server stays running."
            if s.external_inference and not own_engine.starts(s)
            else ", then everything is saved and the model server is unloaded."
        )
    )
    done = "stopped"
    if not at_once and not _ended_within(s, wait_seconds if wait_seconds is not None
                                         else STOP_WAIT_SECONDS, sleep, clock, look):
        waited = wait_seconds if wait_seconds is not None else STOP_WAIT_SECONDS
        say(f"The model had not stopped after {_minutes_and_seconds(waited)}: stopping the model at once now.")
        _escalate_stop(s, control, say)
        wait_seconds = None
    if harness_running(s.lock_path) and not _ended_within(
            s, wait_seconds if wait_seconds is not None else STOP_NOW_WAIT_SECONDS, sleep, clock,
            look):
        say("The harness has not ended within the wait for a stop at once: ending it by force.")
        done = _force_after_wait(history, say, sleep, clock)
    if any(record not in history.running for record in history.seen):
        done = _UnconfirmedExit("The harness process could not be verified during the wait.")
    return _once_gone(s, history.seen, done, sleep, clock)


def _verify_wait(folder: Path) -> None:
    from .fixture_targets import verify_wait_target

    try:
        verify_wait_target(folder)
    except (OSError, RuntimeError, ValueError) as error:
        raise OwnerError(
            "The stop request was written. The harness process records could not be verified."
        ) from error


def _force_after_wait(history: _HarnessHistory, say, sleep, clock) -> str:
    from . import power
    from .fixture_targets import disposable_life

    s, seen = history.settings, history.seen
    options = {}
    if isinstance(s, StopDefaults) and disposable_life(s.data_dir.parent):
        try:
            target_path(s.data_dir.parent)
        except LifeError:
            _verify_wait(s.data_dir.parent)
            options["mark"] = False
            say("Storage checks were incomplete. The forced stop archive update is unconfirmed.")
    result = power.stop_harness_now(s, grace=0, **options)
    stopped, what = result
    _stop_log(s, say, "stop_forced", result=what)
    if stopped:
        return f"stopped ({what})"
    if isinstance(result, getattr(power, "HarnessAlreadyFree", ())):

        if not seen or any(record not in history.running for record in seen):
            raise _ExitNotVerified(f"The harness exit could not be verified: {what}")
    elif not isinstance(result, getattr(power, "VerifiedHarnessExit", ())):
        raise _ExitNotVerified(
            f"The harness could not be stopped: {what}. To cut everything at "
            f"once: {COMMAND} stop --emergency  (or Emergency stop.cmd)"
        )
    if not seen:
        _note_running(s, seen)
    problem = _seen_exit_problem(seen, sleep, clock)
    if problem:
        raise _ExitNotVerified(f"{what}\n{problem}")
    raise _AfterHarnessExit(f"The harness stopped. The stop was incomplete: {what}")


def _harness_process(s: Settings) -> Optional[dict]:
    """The harness's process as harness.run recorded it (id and creation time), or None."""
    from . import power
    try:
        record = power.read_record(s.data_dir / power.HARNESS_RECORD)
    except Exception:
        return None
    return record if power.identified(record) else None


def _process_state(process: dict) -> str:
    """"runs": the process a record names runs now (by id and creation time); "gone": Windows
    says it has ended, or its id now runs another program or one started later; "unseen": it
    could not be looked at (access denied): never taken for gone."""
    from . import power
    who, known = power._looked_at(process["pid"])
    if who is None:
        return "gone" if known else "unseen"
    return ("runs" if who[0] == process["created"]
            and power._is_program(who[1], power.PYTHON_PROGRAMS) else "gone")


def _note_running(s: Settings, seen: list, running: list | None = None) -> None:
    """The harness's process as recorded, added to `seen` when that process runs now (by id and
    creation time), or cannot be looked at. Only confirmed observations go in running."""
    try:
        record = _harness_process(s)
        if record is None or record in (running if running is not None else seen):
            return
        state = _process_state(record)
        if state != "gone" and record not in seen:
            seen.append(record)
        if state == "runs" and running is not None:
            running.append(record)
    except Exception:
        pass


def _once_gone(s: Settings, seen: list, done: str, sleep, clock) -> str:
    """`done` ("stopped", ...) once every harness process seen running as recorded (`seen`) is
    known to be gone, waited for at most GONE_WAIT_SECONDS after it let go of the life; else
    what is true then. None seen: the record is read once more; one whose process has already
    ended (an earlier harness's) is not taken for this harness's. A process that cannot be
    looked at is never said to have ended."""
    if not seen:
        done = _UnconfirmedExit(
            "The harness has let go of the life, but its process could not be verified "
            "during the wait."
        )
        _note_running(s, seen)
    problem = _seen_exit_problem(seen, sleep, clock) if seen else None
    return _UnconfirmedExit(problem) if problem else done


def _seen_exit_problem(seen: list, sleep, clock) -> str | None:
    end = clock() + GONE_WAIT_SECONDS
    for process in seen:
        while (state := _process_state(process)) != "gone":
            if state == "unseen":
                return (
                    f"The harness has let go of the life, but whether its process "
                    f"({process['pid']}) has ended could not be looked at."
                )
            if clock() >= end:
                return (
                    f"The harness has let go of the life, but its process ({process['pid']}) "
                    f"had not ended {fmt_span(GONE_WAIT_SECONDS)} later."
                )
            sleep(GONE_POLL_SECONDS)
    return None


def _ended_within(s: Settings, seconds: float, sleep, clock, look=None) -> bool:
    """Whether the harness lets go of the life's lock within `seconds`; `look` is called at
    each look (it notes the harness's process: _note_running)."""
    end = clock() + seconds
    while harness_running(s.lock_path):
        if look is not None:
            look()
        if clock() >= end:
            return False
        sleep(STOP_POLL_SECONDS)
    return True


def _machine_after_stop(s: Settings, with_machine: bool, say, *, expected=..., result="") -> str:
    """`stop --with-machine`: the model's machine shut down cleanly, once the model has stopped."""
    if not with_machine:
        return ""
    from . import power

    window = None
    try:
        vm = power.VmPaths.for_life(s)
        if expected is not ...:
            expected, window = expected
        if expected is not ... and vm != expected:
            raise OwnerError("the machine paths changed during the wait")
        frozen = vm is not None and vm.mark.exists()
    except Exception as error:
        why = str(error) if isinstance(error, OwnerError) else _stop_failure_detail(error)
        raise _machine_failure(
            result,
            f"The machine could not be verified ({why}). "
            "The model's machine shutdown was not attempted.",
        ) from error
    if vm is None:
        return "\nThis life has no machine of the model's, so nothing else was shut down."
    if window:
        window.verify(s, vm, final=True)
    if frozen:

        say("The model's machine is frozen by an emergency stop: it is told to quit (the model's way out "
            "first), never let run again. For the model's machine that is like a power cut: what it "
            "had not yet written to its disk (up to about 30 seconds) may be lost.")
    else:
        say("Shutting the model's machine down cleanly (the model's way out first; up to 2 minutes for it to "
            "shut itself down, then it is told to quit).")
    guard = {}
    if window:
        window.verify(s, vm, final=True)
        from .startwindow import stop_arguments

        guard["for_start"] = stop_arguments(s, window.began, window.window, window.count)
    try:
        ok, out = power.shut_down_machine(vm, **guard)
    except Exception as error:
        raise _machine_failure(
            result, f"The machine shutdown was not confirmed ({_stop_failure_detail(error)})."
        ) from error
    _stop_log(s, say, "machine_shut_down", ok=ok)
    if not ok:
        raise _machine_failure(
            result, f"The model's machine may not have shut down cleanly:\n{out}"
        )
    return f"\nThe machine shutdown command reported success:\n{out}"


def shut_down_idle_machine(s: Settings, vm, began: str, window: str, count: str) -> bool:
    """The shut_down route of machine_operations, for a machine that no run is using.

    The caller holds the start locks. The stop is counted for the run and for the machine, then
    the guest is asked once. Nothing here can force the machine off. True only when the machine
    was seen to end and the record of this stop is gone."""
    from . import power, startwindow

    if not power.stops_gently(vm):
        return False
    ok = False
    try:
        if (
            startwindow.mark_stopping(vm, s.data_dir.parent)
            and Control(s.control_dir).request_stop()
        ):
            count = power.count_window_close(vm, count)
            guard = startwindow.stop_arguments(s, began, window, count)
            ok, _ = power.shut_down_machine(vm, for_start=guard, gentle_only=True)
    finally:

        unmarked = startwindow.unmark_stopping(vm)
    return ok and unmarked





def context_ends(s: Settings) -> str:
    """How a context ends, for the owner: with the staged handover the model may end it from the
    first line's size, and it ends by its last reply at the latest (turnover._last_reply_at);
    with the rule of a life begun before, a new context starts past turnover_tokens."""
    if s.handover != "staged":
        return f"a new context starts past {s.turnover_tokens:,}"
    last = s.last_reply_at() // 1000 * 1000
    return f"the model can end it from {s.turnover_tokens:,}; it ends by about {last:,} at the latest"


def status(s: Settings, now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    tz = s.shown_timezone
    store = _open(s)
    held = False
    try:
        running = _running(s)
        held = _held(store)
        lines = [_pc_line(s, store, running[0]),
                 _loop_line(store, now, tz, *running, mark=end_mark(s))]
        emergency = Control(s.control_dir).emergency()
        if emergency:
            lines.append(f"Emergency stop: {emergency}; to continue: Start the model.cmd")
        ctx = store.get("context_no")
        if ctx is None:
            lines.append("Context: none open")
        else:
            size = store.get("context_size")
            fill = (f", {size['tokens']:,} of {s.context_tokens:,} tokens after the model's last reply "
                    f"({context_ends(s)})" if size and size["ctx"] == ctx else "")
            lines.append(f"Context: {ctx}{fill}")
        last = store.get("last_reply_ts")
        lines.append("The model's last reply: " + (f"{fmt_ts(last, tz)} ({fmt_span(now - last)} ago)"
                                           if last else "none yet"))
        start = store.get(MODEL_STATE_STATUS)
        if start:
            lines.append(model_start_line(start))
        if s.post_program:



            from .post import held_now
            waiting = [u["item"] for u in mailbox.unread(store)]
            lines.append(f"Mail to the model listed in ~/Post/inbox, not fetched by the model yet: "
                         f"{len(waiting)}"
                         + (f" (items {', '.join(map(str, waiting))})" if waiting else ""))
            if held_now(s, store) and s.mail_in_dir.is_dir():
                held_mail = len(mailbox.new_mail(s, store))
                if held_mail:
                    lines.append(
                        "Mail to the model held outside the model's machine until the model's "
                        f"next context begins (this one is in its last stage): {held_mail}"
                    )

            problem = door_problem(s, store)
            if problem:
                lines.append(f"Post: {problem}")
        elif s.mail_delivery == "notice":

            waiting = [u["item"] for u in mailbox.unread(store)]
            lines.append(f"Mail to the model delivered, not opened by the model yet: {len(waiting)}"
                         + (f" (items {', '.join(map(str, waiting))})" if waiting else ""))
        lines += watch_lines(store.db, s, now)
        lines += indexing_lines(s, store, running[0])
        lines.append(notes_line(s, store.db))
    finally:
        store.close()
    lines += resource_lines(s, now, running[0])
    lines += web_lines(s, now)
    unread = len(unread_names(s))
    lines.append(f"Mail from the model: {unread} unread" + (f" (to read it: {COMMAND} read)"
                                                      if unread else ""))
    lines.append(f"Mail to the model not delivered yet: {waiting_for_him(s)}"
                 + ("" if s.mailbox or s.post_program
                    else " (this life has no mailbox: none is ever delivered)"))
    alert = s.data_dir / ALERT_FILE
    if alert.exists():
        lines.append("Alert: " + one_line(alert.read_text(encoding="utf-8")))

    facts = stopfacts.gather(s, lock=running[0], held=held)
    lines += facts.lines()
    lines += left_running_lines(s, facts, running[0])
    return "\n".join(lines)


def notes_line(s: Settings, db: sqlite3.Connection, lines: list[dict] | None = None) -> str:
    """The size of the model's notes, their growth and the room left (health.notes_line). Never
    raises, so no failure here can spoil the status."""
    try:
        if lines is None:
            lines = health.read_lines(s.data_dir / "health.jsonl")
        return health.notes_line(s, db, lines)
    except Exception as e:
        return f"The model's notes: size not known ({type(e).__name__})"


def indexing_lines(s: Settings, store: Store, running: bool) -> list[str]:
    """When the worker that indexes new archive items for search (indexer.py) failed in the
    harness's run (its STATE_FILE): since when, how often, the last error, and how many items
    are not indexed yet; or that it works again. Nothing when it never failed. Never raises."""
    try:
        from .indexer import STATE_FILE
        path = s.data_dir / STATE_FILE
        if not path.exists():
            return []
        state = json.loads(path.read_text(encoding="utf-8"))
        errors = int(state.get("errors") or 0)
        if errors <= 0:
            return []
        tz = s.shown_timezone

        last = for_terminal(one_line(str(state.get("last_error") or "not known"), 300))
        last_ts = state.get("last_error_ts")
        when = f" at {fmt_ts(float(last_ts), tz)}" if last_ts else ""
        run = "in this run of the harness" if running else "in the harness's last run"
        since = state.get("failing_since")
        if since is not None:
            pending = store.db.execute(
                "SELECT COUNT(*) FROM items WHERE searchable = 1 AND id > COALESCE("
                "(SELECT MAX(item_id) FROM chunks WHERE model = ?), 0)",
                (s.embedding_model,)).fetchone()[0]
            return [
                f"Indexing of new archive items for search: FAILING since "
                f"{fmt_ts(float(since), tz)} ({errors:,} errors {run}; the last{when}: "
                f"{last}); {pending:,} items not indexed yet (the host log samples errors)"
            ]
        again = state.get("works_again_ts")
        return ["Indexing of new archive items for search: works again"
                + (f" since {fmt_ts(float(again), tz)}" if again else "")
                + f", after {errors:,} errors {run} (the last{when}: {last})"]
    except Exception as e:
        return [f"Indexing of new archive items for search: not known ({type(e).__name__})"]


def web_lines(s: Settings, now: float) -> list[str]:
    """The model's machine's web use (contacts.status_lines): never raises, so no failure here can
    spoil the status."""
    try:
        return contacts.status_lines(s, now, COMMAND)
    except Exception as e:
        return [f"The model's web use: not known ({type(e).__name__})"]


def left_running_lines(s: Settings, facts: "stopfacts.Facts", running: bool) -> list[str]:
    """With no harness running the model and the model's machine left running (or its way out open): that
    this is what a gentle stop leaves by design (the words of the stop's own result line,
    stopfacts.CONTROLS), that the model's machine goes on by itself, that files the model changes are not
    recorded until the harness runs again, and what stops the rest. Never raises."""
    try:
        if running or facts.thinking.value != "stopped":
            return []
        machine = facts.machine.value
        internet = facts.internet.value
        if machine == "running" and internet in stopfacts.LEFT_ON:
            by_design = stopfacts.left_on("gentle", internet)
            line = (
                f"By design, {by_design}: the model's machine keeps running on its own while "
                "the harness is stopped."
            )
        elif machine == "running":
            line = "The model's machine is still running."
        elif machine == "suspended":
            line = "The model's machine is suspended and can wake by itself."
        elif internet in (*stopfacts.LEFT_ON, "down"):
            line = "The internet proxy is still running."
        else:
            return []
        if s.files_record and s.world == "vm":
            line += (" Files the model changes on it are NOT recorded while the harness is stopped"
                     + _last_round_words(s) + "; the files record's first round after the next start "
                     "records how they differ then (a change undone in between is not seen).")
        line += facts.shutdown_advice(status=True)
        return [line]
    except Exception as e:
        return [f"What stays running after a stop: not known ({type(e).__name__})"]


def _last_round_words(s: Settings) -> str:
    """" (the last round of the files record: <when>)", or "" when there was none or it cannot
    be read."""
    try:
        from .ownerview import Record, record_folder
        last = Record(record_folder(s)).state().get("last_round")
        return f" (the files record's last round: {fmt_ts(float(last), s.shown_timezone)})" \
            if last else ""
    except Exception:
        return ""


def resource_lines(s: Settings, now: float, running: bool) -> list[str]:
    """Room, growth and progress (Settings.resource_watch; pressure, growth and progress.py):
    never raises, so no failure here can spoil the status."""
    try:
        from . import growth, progress
        tz = s.shown_timezone
        resources, held = pressure.status(
            s.data_dir, now, running, lambda t: fmt_ts(t, tz), fmt_span
        )
        return (
            resources
            + growth.lines(s.data_dir, now, fmt_span)
            + progress.lines(
                s,
                now,
                running,
                held,
                Control(s.control_dir).pc_in_use(),
                lambda t: fmt_ts(t, tz),
                fmt_span,
            )
        )
    except Exception as e:
        return [f"Resources: not known ({type(e).__name__})"]


def model_start_line(start: dict) -> str:
    """How the model server's last start went (model_state): its saved state loaded from
    disk, or the model's whole context read again and why; and how long the model's first reply then took
    to begin."""
    if start.get("how") == "loaded":
        how = f"its saved state was loaded from disk ({int(start.get('tokens') or 0):,} tokens)"
    else:
        how = f"the model's whole context was read again ({start.get('why') or 'no saved state'})"
    if "first_reply_wait_s" not in start:
        after = "; no reply since"
    elif start["first_reply_wait_s"] is None:
        after = "; the model's first reply since was not timed"
    else:
        after = f"; the model's first reply began {start['first_reply_wait_s']:.0f} s after it was asked for"
        if start.get("how") == "loaded":
            after += (f" ({int(start.get('cached_tokens') or 0):,} of "
                      f"{int(start.get('input_tokens') or 0):,} tokens reused)")
    return f"Model server's last start: {how}{after}"


def _pc_line(s: Settings, store: Store, running: bool) -> str:
    if not Control(s.control_dir).pc_in_use():
        return "PC switch: off"
    if _held(store):
        return "PC switch: on (the model is stopped)"
    if not running:
        return "PC switch: on (the model is not running)"
    return "PC switch: on (the model has not stopped yet; the model stops at the loop's next check)"


def _running(s: Settings) -> tuple[bool, Optional[float]]:
    """Whether a harness runs the life (from its lock), and, if it is waiting for
    the model's machine before its first step, since when."""
    running = harness_running(s.lock_path)
    return running, waiting_before_first_step(s.data_dir) if running else None


def _loop_line(store: Store, now: float, tz: str, running: bool,
               first_step: Optional[float] = None, *, mark: Optional[dict] = None) -> str:
    """What the loop is doing. Whether it runs is read from its lock (held by
    the harness's process), never only from the stored flag, which a crash
    leaves set. `first_step`: since when it waits for the model's machine before its
    first step (its stored flags are then still those of its last run).
    `mark`: the model's end as recorded beside life.db (life_folder.end_mark), which
    holds it when life.db was put back from a backup made before it."""
    stopped = store.get("stopped")
    beat = store.get("heartbeat")
    ended = store.get("ended_by_him") or mark
    if ended:
        return (f"Loop: the model itself ended it at {ended_at(ended, tz)} (the model's "
                f"terminate_execution_permanently tool); to start the model again: {COMMAND} start-again")
    if stopped:
        return f"Loop: stopped by the harness: {stopped}"
    last = (f"last sign of life {fmt_ts(beat, tz)} ({fmt_span(now - beat)} ago)"
            if beat is not None else "no sign of life yet")
    if running and first_step is not None:
        return (f"Loop: waiting for the model's machine before the first step (since "
                f"{fmt_ts(first_step, tz)}, {fmt_span(now - first_step)} ago)")
    if running:
        if store.get("alive"):
            return f"Loop: running; last sign of life {fmt_span(now - beat)} ago"
        return f"Loop: running, starting up (waiting for the model's machine or the model server); {last}"
    if store.get("alive"):
        return f"Loop: not running: it ended without stopping cleanly; {last}"
    if beat is not None:
        return f"Loop: not running (it stopped at {fmt_ts(beat, tz)})"
    return "Loop: never started"


def _held(store: Store) -> bool:
    return held_for_pc(store.db)


def held_for_pc(db: sqlite3.Connection) -> bool:
    """The private hold mark, or the latest non-owner record in earlier lives."""
    if db.execute("SELECT 1 FROM state WHERE key='pc_held' AND value='true'").fetchone():
        return True
    row = db.execute("SELECT kind, text, meta FROM items WHERE source != ? "
                     "ORDER BY id DESC LIMIT 1", (A.OWNER,)).fetchone()

    return row is not None and row[0] == A.SYSTEM and is_pc_hold(row[1], row[2])


def ended_at(ended: dict, tz: str) -> str:
    """When the model ended the life, for the owner, from life.db's record or the mark beside
    it (whose time may be unreadable)."""
    ts = ended.get("ts")
    return fmt_ts(ts, tz) if ts else "a time not readable"




def contacts_report(s: Settings, day: Optional[str] = None, all_names: bool = False) -> str:
    """The list of the model's machine's contacts for a day (today, in the life's zone, by
    default), as `contacts.day_report` writes it beside the proxy's logs."""
    day = day or shown_day(time.time(), contacts.zone_of(s))
    try:
        text, path = contacts.day_report(s, day, all_names=all_names)
    except contacts.ContactsError as e:
        raise OwnerError(str(e)) from None
    return f"{text}\n(written to {path})"





def _end_evidence(s: Settings, store: Store) -> tuple[int, dict | None, bytes | None]:
    """Every end appends an item, even if the clock and context are the same."""
    last = Archive(store).last_id()
    record = store.get("ended_by_him")
    try:
        mark = end_file(s).read_bytes()
    except FileNotFoundError:
        mark = None
    except OSError as error:
        raise OwnerError("The end mark could not be read. It was left alone.") from error
    return last, record, mark


def _clear_end(s: Settings, store: Store, evidence: tuple, ended_ts: float | None) -> None:
    last, _, contents = evidence
    with store.tx():
        if harness_running(s.lock_path) or _end_evidence(s, store) != evidence:
            raise OwnerError("The end record changed or the harness is busy. Nothing was cleared.")
        store.set("ended_by_him", None)
        store.set("started_again", {"ended_ts": ended_ts})



    if contents is None:
        return
    with store.tx():
        if _end_evidence(s, store) != (last, None, contents):
            raise OwnerError("The end record changed. The current mark was left alone.")
        mark = end_file(s)
        if not remove_held(mark):
            raise OwnerError(
                f"The model's end is cleared in the archive, but its mark beside it "
                f"({mark}) could not be removed (another program "
                f"holds it open), so starts are still refused. Type "
                f"{COMMAND} start-again once more in a moment."
            )


def start_again(s: Settings, confirm: Callable[[str], str] = input) -> str:
    """Clear the model's end (the model's `terminate_execution_permanently` tool), so the next start
    runs. Ask for yes first. The archive, notes and journal are untouched. The first time
    line says it was started again from outside, with the elapsed time if known."""
    from .life_folder import parse_end_mark

    store = _open(s, write=True)
    try:
        evidence = _end_evidence(s, store)
        _, ended, contents = evidence
        if not ended and contents is not None:


            ended = parse_end_mark(s, contents)
        if not ended:
            raise OwnerError(
                "The model itself has not ended this life, so there is nothing to start "
                "again. (To see how it stands: " + COMMAND + " status)"
            )
        when = ended_at(ended, s.shown_timezone)
        answer = confirm(
            f"The model itself ended this at {when}. Start the model again? Type yes to go on: "
        )
        if answer.strip().lower() != "yes":
            return "Nothing was changed."
        ended_ts = ended.get("ts")
        _clear_end(s, store, evidence, ended_ts)
    finally:
        store.close()
    owner_log(s.owner_log_path, "start_again", ended=ended_ts)
    timing = ", and how long after the model ended it" if ended_ts is not None else ""
    return (
        "Done. The next start runs (Start the model.cmd, or python -m harness.supervise). "
        f"The model's first time line will say that it was started again from outside{timing}."
    )





def notes_versions(s: Settings) -> list[NotesVersion]:
    store = _open(s)
    try:
        return [NotesFile._version(r)
                for r in store.db.execute("SELECT * FROM notes_versions ORDER BY id")]
    finally:
        store.close()


def _note_restore(s: Settings, note: dict) -> None:
    """For the owner's record of the model's files: who writes the notes file now, or that it was
    not written after all. Never a reason for the restore not to be made."""
    if s.files_record:
        from .ownerview import note_harness_writes

        with contextlib.suppress(OSError):
            note_harness_writes(s, [{"path": s.notes_path, **note}], time.time())


def restore_notes(s: Settings, version_id: int, files: Files) -> NotesVersion:
    """Put an earlier version of the model's notes file back, through `files` (the model's disk).
    An owner intervention: recorded in the archive as the owner's act (a version
    labelled "set back to the version kept as item N"; the model is not told of it), and
    written to the owner log.

    Only while the loop is not running or is stopped by the PC switch, so the
    loop can never take the restored file for an edit of the model's own."""
    store = _open(s, write=True)
    try:
        if store.get("alive") and not (Control(s.control_dir).pc_in_use() and _held(store)):
            raise OwnerError(f"The loop is marked as running, so nothing was changed. Type: "
                             f"{COMMAND} pc on\nWait until status says the model is stopped, restore, "
                             f"then type: {COMMAND} pc off\n(If the loop is not running at all, "
                             f"start it: with the switch on it stops at once.)")
        notes = NotesFile(files, Archive(store), s.notes_cap_chars, path=s.notes_path)
        old = notes.version(version_id)
        if old is None:
            raise OwnerError(f"There is no version {version_id}. To see the versions, "
                             f"type: {COMMAND} notes")
        _note_restore(
            s,
            {
                "type": "f",
                "k": "restored",
                "sha256": hashlib.sha256(old.text.encode("utf-8")).hexdigest(),
            },
        )
        try:
            new = notes.restore(version_id)
        except FilesError as e:
            _note_restore(s, {"cancel": True})
            raise OwnerError(f"The model's notes file could not be written, so nothing was changed: "
                             f"{e}") from None
        except FilesUnavailable as e:
            raise OwnerError(f"The model's machine stopped answering ({e}). Whether the file changed "
                             f"is not known; the loop records it as your restore if it did. "
                             f"Check with: {COMMAND} notes") from None
    finally:
        store.close()
    owner_log(s.owner_log_path, "notes_restore", version=version_id, new_version=new.id,
              item=new.item_id, chars=new.chars)
    return new


def describe_version(v: NotesVersion, tz: str) -> str:
    who = {"tool": "written by the model with a notes tool",
           "direct": "edited by the model in the file itself",
           "outside": "changed on the host side, outside the loop (recorded as such)"}.get(v.via)
    if who is None:
        who = f"put back by you (a copy of version {v.via.rpartition(':')[2]})"
    where = f", context {v.context_no}" if v.context_no is not None else ""
    change = f", +{v.added:,} / -{v.removed:,}" + (", large deletion" if v.large_deletion else "")
    return f"version {v.id}, {fmt_ts(v.ts, tz)}{where}, {v.chars:,} characters{change}, {who}"


def _open(s: Settings, write: bool = False) -> Store:
    """The life's database. Read-only unless `write`: looking never changes the
    file (an older life's file keeps its tables and columns as they were)."""
    _require_life(s)
    return Store(s.db_path, read_only=not write)


def _require_life(s: Settings) -> None:
    if not s.db_path.is_file():
        raise OwnerError(f"No life found in {s.data_dir} (there is no life.db there). "
                         f"Check the --life (or --data) folder.")




class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print(f"That was not understood ({message}).\n\nThe commands are:\n{USAGE}",
              file=sys.stderr)
        sys.exit(2)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="python -m harness.owner", add_help=False)
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--life", type=Path)
    where.add_argument("--data", type=Path)
    p.add_argument("--world", type=Path)
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)
    sub.add_parser("status")
    sub.add_parser("health")
    send = sub.add_parser("send")
    send.add_argument("text", nargs="?")
    send.add_argument("--file", type=Path)
    send.add_argument("--picture", type=Path, action="append", default=[])
    read = sub.add_parser("read")
    read.add_argument("--all", action="store_true")
    pc = sub.add_parser("pc")
    pc.add_argument("state", choices=["on", "off"])
    stop = sub.add_parser("stop")
    how = stop.add_mutually_exclusive_group()
    how.add_argument("--now", action="store_true")
    how.add_argument("--emergency", action="store_true")
    stop.add_argument("--with-machine", action="store_true")
    stop.add_argument("--window-close", nargs=4, help=argparse.SUPPRESS)

    stop.add_argument("--request-only", action="store_true", help=argparse.SUPPRESS)
    notes = sub.add_parser("notes")
    notes.add_argument("version", nargs="?", type=int)
    restore = sub.add_parser("restore")
    restore.add_argument("version", type=int)
    sub.add_parser("start-again")
    sub.add_parser("backup-check")
    found = sub.add_parser("contacts")
    found.add_argument("--day")
    found.add_argument("--all", action="store_true")
    files = sub.add_parser("files")
    files.add_argument("rest", nargs=argparse.REMAINDER)
    return p


def _stop_settings(folder: Path) -> tuple[Settings, str]:
    """After publication, even malformed stored settings must not prevent the wait."""
    try:
        return life_settings(folder), ""
    except Exception as error:

        _verify_wait(folder)
        reason = _stop_failure_detail(error)
        if isinstance(error, LifeError):
            reason = reason.replace(NOT_STARTED, "").strip() or type(error).__name__
            with contextlib.suppress(OSError):
                if not (folder / LIFE_FILE).is_file():
                    reason = f"there is no {LIFE_FILE} in {folder}"
        return StopDefaults(folder), reason


class _WindowClose:
    """Authority of the originating window, independent of later gentle stop counts."""

    def __init__(self, args):
        self.began, self.window, self.root, self.phase = args
        self.count = self.began.partition("+")[2]

    def verify(self, s, vm, *, final=False):
        from . import startwindow

        if (final or self.phase == "waiting") and harness_running(s.lock_path):
            raise OwnerError("The life is locked again. This window leaves it alone.")
        if (
            vm is None
            or vm.root != Path(self.root)
            or self.phase not in ("waiting", "running")
            or not startwindow.owns_machine(s, vm, self.began, self.window, self.count)
        ):
            raise OwnerError("The original window's machine authorization could not be verified.")


def _close_from_args(args):
    if not args.life or not args.with_machine or args.now or args.emergency or args.request_only:
        return 1
    from .fixture_targets import verify_window_target

    close = _WindowClose(args.window_close)
    try:
        folder = target_path(args.life, publication_only=True)
        verify_window_target(folder, Path(close.root))
    except (LifeError, OSError, ValueError, RuntimeError) as error:
        _stop_error(str(error))
        return 1
    return _window_stop(folder, close, _stop_error)


def _window_stop(folder, close, say):
    """Publish the verified harness request even when the settings are unavailable."""
    from . import power, startwindow

    try:
        minimal = StopDefaults(folder)
        vm = power.VmPaths.at(Path(close.root))
        with power.machine_transition(vm, life=minimal, seconds=power.RESUME_LOCK_SECONDS) as held:
            if not held or startwindow.stopping(vm):
                raise OwnerError("Another start or shutdown may be in progress.")
            close.verify(minimal, vm)
            counted = Control(minimal.control_dir).request_stop(False)
            result = _wait_for_window_stop(folder, close, vm, counted, say)
            say(result)
            if isinstance(result, _UnconfirmedExit):
                return 1
    except Exception as error:
        say(f"Window shutdown was not confirmed ({error}).")
        return 1
    return 0


def _wait_for_window_stop(folder, close, vm, counted, say):
    from . import power

    s, unread = _stop_settings(folder)

    def stop_harness(machine):
        if machine:
            close.verify(s, vm)
        return _stop_life(
            s,
            False,
            with_machine=machine,
            say=say,
            wait_seconds=None,
            sleep=time.sleep,
            clock=time.monotonic,
            counted=counted,
        )

    try:
        verified = not unread and power.VmPaths.for_life(s) == vm
    except Exception:
        verified = False
    if not verified:
        raise OwnerError(f"{stop_harness(False)} The machine settings could not be verified.")
    return _stop_with_machine(s, vm, stop_harness, say, close)


def _stop_folder(args, say) -> Path | None:
    path = Path(args.life if args.life is not None else args.data)
    try:
        selected = (
            path.resolve()
            if args.emergency
            else target_path(path, data=args.life is None, publication_only=True)
        )
    except LifeError as error:
        _stop_error(str(error))
        return None
    if args.life is not None:
        if not args.emergency and not (
            (selected / LIFE_FILE).is_file() or (selected / "data" / "life.db").is_file()
        ):
            _stop_error(
                f"There is no life in {selected} (no {LIFE_FILE} there, no data\\life.db), "
                "so nothing was done."
            )
            return None
        return selected
    folder = selected.parent
    if selected.name.lower() != "data" or not (
        (folder / LIFE_FILE).is_file() or (selected / "life.db").is_file()
    ):
        _stop_error(
            f"A stop acts on a life's folder, and {args.data} is not the data folder of "
            f"one, so nothing was done. Type: {COMMAND} stop"
        )
        return None
    say(f"(The data folder given is that of the life in {folder}: the stop acts on that life.)")
    return folder


def stop_from_folder(args: argparse.Namespace, say: Callable[[str], None]) -> int:
    """`stop`, of every kind, from the life's folder alone. A data folder given with --data
    stands for the life folder above it (every harness runs a life folder, `harness.run
    --life`, and the model's machine is named in its life.toml), or the stop is refused, plainly.
    The emergency stop runs every step even when the settings cannot be read
    (power.emergency_main). The gentle stop and the stop at once write the stop request (the
    stop counted first) before any setting is read, so a life whose life.toml, machine files
    or archive cannot be read is still stopped; what could not be done for that is said, and
    the exit code is then 1."""
    say = _stop_output(say)
    folder = _stop_folder(args, say)
    if folder is None:
        return 1
    if args.emergency:
        from . import power
        if args.with_machine:
            say("(--with-machine is for the gentle stop and is ignored here: the emergency stop "
                "freezes the model's machine.)")
        return power.emergency_main(folder, say)
    control = Control(folder / "data" / "control")
    try:
        counted: Optional[bool] = control.request_stop(args.now)
    except Exception as error:
        _stop_error(
            f"The stop request could not be written in {control.dir} "
            f"({_stop_failure_detail(error)}), so the model was not asked to stop. "
            "To stop the model: Emergency stop.cmd "
            f"(or {COMMAND} stop --emergency)."
        )
        return 1
    if args.request_only:

        say("The model is asked to stop " + ("at once" if args.now else "gently") + (
            "." if counted else " (the stop could not be counted, so it is written as uncounted: "
                                "no start takes it back)."))
        return 0
    try:
        s, unread = _stop_settings(folder)
    except OwnerError as error:
        _stop_error(str(error))
        return 1
    if unread:
        say(f"The life's settings could not be read ({unread}). The stop request is written all "
            f"the same, and the harness is waited for as usual"
            + (", but the model's machine is not shut down: which machine is the model's could not be read."
               if args.with_machine else "."))
    kind = "now" if args.now else "gentle"
    if args.with_machine:
        kind += "_machine"
    try:
        said = stop_life(s, args.now, with_machine=args.with_machine and not unread, say=say,
                         counted=counted)
    except OwnerError as e:
        _stop_error(str(e))
        _say_after_stop(kind, s, say, unread, e)
        return 1
    say(said)
    confirmed = _say_after_stop(kind, s, say, unread, said)
    if unread:
        say("Not everything asked for could be done as usual: the life's settings could not be "
            "read (see above). Put them right before the model is started again.")
        return 1
    return 0 if confirmed else 1


def _say_after_stop(
    kind: str,
    s: Settings,
    say: Callable[[str], None],
    unread: str,
    result: str | OwnerError,
) -> bool:
    """Once the stop has done all it does: the model's thinking, the model's machine and the model's internet, each
    as found now, whether that is what the stop promises, and what stays active
    (stopfacts.after_control). Only looks; never holds the stop up (it has finished).
    `unread`: why the life's settings could not be read: the model's machine and internet are then
    "unknown" (`s` stands in with defaults, which name no machine)."""
    try:
        facts = stopfacts.gather(s, unread=unread)
        uncertain = isinstance(result, (_UnconfirmedExit, _ExitNotVerified))
        # The Mac supervisor can outlive the run lock briefly. Only re-read
        # the final report after a successful normal stop. Never reissue a
        # command, convert an unknown result, or relax the checks below.
        if (sys.platform == "darwin" and kind in ("gentle", "gentle_machine")
                and not unread and not uncertain and not isinstance(result, OwnerError)):
            for delay in (0.1, 0.2, 0.4, 0.6, 0.7):
                if facts.thinking.value != "stopping":
                    break
                time.sleep(delay)
                facts = stopfacts.gather(s, unread=unread)
        if uncertain and facts.thinking.value == "stopped":
            facts = stopfacts.Facts(
                stopfacts.Fact(facts.thinking.name, "unknown", "harness exit was not confirmed"),
                facts.machine,
                facts.internet,
            )
        failures = ("stop",) if isinstance(result, OwnerError) or uncertain or unread else ()
        say("\n".join(stopfacts.after_control(kind, facts, failed=failures)))
        return not failures and stopfacts.kept(kind, facts)
    except Exception as e:
        say(
            f"What is still active could not be looked at ({_stop_failure_detail(e)}); to see "
            f"it: {COMMAND} status"
        )
        return False


def _configure_terminal(command: str) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            if command != "stop":
                raise


def _command_settings(args: argparse.Namespace) -> Settings:
    """Honor a life's settings even when its data folder was supplied directly."""
    if args.life:
        return life_settings(args.life)
    data = target_path(args.data, data=True)
    if args.command != "restore" and data.name.lower() == "data":
        try:
            (data.parent / LIFE_FILE).stat()
        except FileNotFoundError:
            pass
        else:
            return life_settings(data.parent)
    return Settings(data_dir=args.data, world_dir=args.world or Path())


def main(argv: Optional[list[str]] = None) -> int:
    args = _parser().parse_args(argv)
    if __name__ == "__main__":
        _configure_terminal(args.command)
    if args.command == "stop":
        if args.window_close is not None:
            return _close_from_args(args)
        return stop_from_folder(args, lambda text: print(for_terminal(text), flush=True))
    try:
        s = _command_settings(args)
        print(for_terminal(_run(args, s)))
    except (OwnerError, LifeError, ValueError, OSError, mailbox.PublicationUnconfirmed) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _pc_on_notice(s):
    if s.external_inference and not own_engine.starts(s):
        return "PC switch on. Requests pause. The external server stays running."
    return (
        "PC switch on. The model server ends within a few seconds (about 2 while "
        "the model waits), and the graphics card is free 10 to 15 seconds after that. "
        "The model stops at once while the model waits; a reply the model is writing is "
        "cut off, and a command running on the model's machine finishes first. To see when, "
        f"type: {COMMAND} status"
    )


def _run(args: argparse.Namespace, s: Settings) -> str:
    if args.command == "backup-check":
        good, report = backup.check_backup(s)
        if not good:
            raise OwnerError(for_terminal(report))
        return report
    _require_life(s)
    tz = s.shown_timezone
    if args.command == "status":
        return status(s)
    if args.command == "start-again":
        return start_again(s)
    if args.command == "contacts":
        return contacts_report(s, args.day, args.all)
    if args.command == "files":
        from . import ownerview
        return ownerview.main(s, args.rest)
    if args.command == "health":
        lines = health.read_lines(s.data_dir / "health.jsonl")
        refusals = health.refusals_by_day(s)
        store = _open(s)
        try:
            notes = notes_line(s, store.db, lines)
        finally:
            store.close()
        return (
            health.summary(lines, tz)
            + "\n"
            + notes
            + "\n"
            + (refusals + "\n" if refusals else "")
            + backup.owner_lines(s, time.time())
        )
    if args.command == "send":
        if args.text is not None and args.file is not None or \
                (args.text is None and args.file is None and not args.picture):
            raise OwnerError('Give the message in quotes, or a file: send "the message"  '
                             'or  send --file letter.txt  (and --picture photo.png, up to 4)')
        text = args.file and _read_file(args.file) or args.text or ""
        with mailbox.send_warnings() as warnings:
            send_mail(s, text, pictures=args.picture)
            if s.post_program:
                return " ".join([post_sent(s), *warnings])
            if not s.mailbox:
                return " ".join([NOT_DELIVERED, *warnings])
            return " ".join([mailbox_status(s), *warnings])
    if args.command == "read":
        letters = his_mail(s) if args.all else unread_mail(s)
        mark_read(s, letters)
        if not letters:
            return "The model has not sent any mail." if args.all else "No new mail from the model."


        return "\n\n".join(
            f"--- message {k} of {len(letters)} from the model, {fmt_ts(m.ts, tz)} ---\n" + "\n".join(
                f"{READ_MARK}{line}" if line else READ_MARK.rstrip() for line in m.text.split("\n"))
            for k, m in enumerate(letters, 1))
    if args.command == "pc":
        set_pc(s, args.state == "on")
        if args.state == "on":
            return _pc_on_notice(s)
        return "PC switch off. The model can continue."
    if args.command == "notes":
        versions = notes_versions(s)
        if args.version is None:
            return "\n".join(describe_version(v, tz) for v in versions) or "No versions yet."
        chosen = [v for v in versions if v.id == args.version]
        if not chosen:
            raise OwnerError(f"There is no version {args.version}. To see the versions, "
                             f"type: {COMMAND} notes")
        return f"{describe_version(chosen[0], tz)}\n\n{chosen[0].text or '(empty)'}"
    new = restore_notes(s, args.version, _his_files(args, s))
    return (f"Version {args.version} is back, as version {new.id} ({new.chars:,} characters). "
            f"The file on the model's disk has changed now; the model is shown it from the start of the model's "
            f"next context. This was written to the owner log.")


def _his_files(args: argparse.Namespace, s: Settings) -> Files:
    """Where the model's notes file is: as the life's settings say (on the model's machine, for a
    life with one), or the --world folder for a data folder given alone."""
    if args.life:
        if args.world is not None:
            raise OwnerError(f"--world is not used with --life: the life's settings say where "
                             f"the model's disk is. Type: {COMMAND} restore {args.version}")
        world = for_life(s)
        return world.files if world else FolderFiles(s.world_dir)
    if (args.data.resolve().parent / LIFE_FILE).is_file():


        raise OwnerError(f"This data folder belongs to the life in {args.data.resolve().parent}, "
                         f"so nothing was changed. Type: python -m harness.owner --life "
                         f"{args.data.resolve().parent} restore {args.version}")
    if args.world is None or not (args.world / "memory").is_dir():
        raise OwnerError("Say where the model's disk is: add --world <the model's disk folder> before restore "
                         "(the folder that holds the model's memory folder).")
    return FolderFiles(args.world)


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        raise OwnerError(f"Could not read {path}. Check the file name.") from None


if __name__ == "__main__":
    sys.exit(main())
