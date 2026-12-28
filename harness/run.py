"""The main program: runs one life until it is stopped.

    python -m harness.run --life <folder>                 run the life in that folder
    python -m harness.run --life <folder> --new           make the folder of a new life
    python -m harness.run --life <folder> --clear-alert   run a life the harness had
                                                          stopped, once the cause is fixed

Ctrl+C stops it gently: a reply being written, or a tool call running, is let
finish (for at most two minutes; then it stops at once), a wait ends at once.
Ctrl+C a second time stops it at once. `python -m harness.owner --life <folder>
stop` (and `stop --now`) does the same from another window, through a file the
loop looks at every second. While it holds the life's lock, which process it is
is recorded in data/harness-process.json (for the emergency stop, harness/power.py).
What it is doing is written to this console; none of that is shown to the model.

The exit code says how it ended, for `harness.supervise`: 0 stopped by hand,
1 stopped by the harness (the owner must look; then --clear-alert), 2 the life
cannot be started as it is set up (a missing file, a wrong setting, another
model server already on its port; never the model's machine still starting, which is
waited for), 3 an error nobody planned for (the life is
left marked as stopped uncleanly; starting it again is safe), 4 the model ended it
itself with the model's `terminate_execution_permanently` tool (final: nothing
starts it again until `owner … start-again`; a start is refused with that line until then), 130
stopped at once by hand."""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, Optional

from . import (
    approval_session,
    checkpoint_load,
    cloud,
    describe,
    internet_switch,
    machine_start,
    memory_return,
    own_engine,
    peer,
    startwindow,
)
from .build import build
from .config import Settings
from .control import (
    AlertSnapshot,
    Control,
    alert_snapshot,
    for_terminal,
    host_log,
    log_time,
    owner_log,
    write_alert,
)
from .embed import EmbedderMissing, FastEmbedder
from .journal import JOURNAL_DIR
from .naming import SAVED
from .world.files import FilesError, FilesUnavailable, FilesUnreadable
from .life_folder import (
    LifeError,
    LifeLock,
    make_new_life,
    next_context_values,
    record_begun_with,
    refused_because_ended,
    report_unreported_end,
)
from .life_folder import target_settings as life_settings
from .live import LIVE_FILE, Live
from .local_client import LocalModel
from .loop import EndedByHim, Harness, HarnessStopped, StopRequested
from .power import clear_harness_record, refused_after_emergency, write_harness_record
from .server import LlamaServer, ServerBusy, ServerFailed
from .startguard import HALF_LOADED, GuardError, build_refusal, record_build, start_refused
from .world_tools import AccountRefused, World, account_check, for_life, wait_for_way_out

SLEEP_PIECE = 0.5
EXIT_BY_HAND, EXIT_STOPPED, EXIT_SETUP, EXIT_CRASH, EXIT_AT_ONCE = 0, 1, 2, 3, 130
EXIT_ENDED = 4


def console(text: str) -> None:
    """A line on the owner's console. Text from the model's machine can be in it, so
    control characters are shown, never acted on."""

    background = os.environ.get(startwindow.START_LOG)
    try:
        if not background or os.fstat(1).st_size < 256 * 1024:
            print(f"{log_time()}  {for_terminal(text)}", flush=True)
    except OSError:
        if not background:
            raise


def interruptible_sleep(stopping: threading.Event,
                        switched: Optional[threading.Event] = None) -> Callable[[float], None]:
    """time.sleep in short pieces that ends early once stopping is asked for, or once
    `switched` is set (the PC switch turned on: loop.Harness.switched). (On Windows
    Ctrl+C does not break into a wait on an event, but it does into time.sleep.)"""
    def sleep(seconds: float) -> None:
        end = time.monotonic() + seconds
        while not stopping.is_set() and not (switched is not None and switched.is_set()):
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, SLEEP_PIECE))
    return sleep


def stoppable_sleep(control: Control) -> Callable[[float], None]:
    """time.sleep in short pieces that raises StopRequested once the owner's stop
    command has asked for a stop (for the wait before the loop exists)."""
    def sleep(seconds: float) -> None:
        end = time.monotonic() + seconds
        while True:
            if control.stop_request():
                raise StopRequested()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, SLEEP_PIECE))
    return sleep


def describe_life(h: Harness, world: World | None, *, source: bytes | None = None) -> str:
    """The model's description, from the settings as the model's tool list is made from them (the toolbox's:
    with Settings.post_setup "first_message", those of a life with no door until the door is
    set up, post.as_shown) and the tools registered. This is the one place that calls
    describe.render."""
    said = describe.render(
        describe.TEMPLATE if source is None else source,
        h.toolbox.s,
        h.toolbox,
        world.search.site if world else None,
        online=internet_switch.stands(h.s.data_dir.parent),
    )
    return peer.described(h, said)


def _prepare_description(h, world) -> str | None:
    """Keep the same source even when first contact changes the door."""
    if not h.s.lock_settings:
        h.redescribe = lambda: describe_life(h, world)
        h.description = h.redescribe()
        return None
    import hashlib

    template = describe.template_of(h.s)
    try:
        raw = template.read_bytes()
        h.redescribe = lambda: describe_life(h, world, source=raw)
        h.description = h.redescribe()
    except (OSError, UnicodeError):
        raise LifeError("Cannot read the locked description template.") from None
    return hashlib.sha256(raw).hexdigest()


def _pin_sources(server, digest, locked):
    if locked is None:
        if digest is not None:
            raise LifeError("The recorded settings lock is missing.")
        return
    if digest != locked["description_template"]:
        raise LifeError("The description template changed during startup.")
    if server is not None:
        server.locked_profile_digest = locked["strata_config"]


NOT_FRESH = ("the model's machine's disk is not fresh: {found}. A new life with the model's machine needs its "
             "disk put back to the clean snapshot first, so that what the model's description says is "
             "true (the model's notes file starts empty; the model's past is only the archive, the journal and "
             "the files on the model's machine). That restore is the real guarantee: this check looks "
             "only at the notes file and the journal folder, not at the rest of the disk. Stop "
             "the machine (vm\\stop.ps1), put its disk back to the clean snapshot "
             "(vm\\restore.ps1), start it again (vm\\start.ps1 -Internet), then start the life.")


def machine_not_fresh(h: Harness) -> str:
    """Why a life with the model's machine that has no context yet must not start on this
    disk, as a plain line for the person at the console; "" when it may. Its notes
    file must be absent or empty and its journal folder hold no file: anything
    there is another life's, or nobody's, and would be shown to the model as the model's own."""
    if not h.notes.his_edits or h.db.execute("SELECT 1 FROM contexts LIMIT 1").fetchone():
        return ""
    found = []
    try:
        head = h.notes.files.head(h.notes.path, 1)
        if head is not None and head.size:
            found.append(f"{h.notes.path} is not empty ({head.size:,} bytes)")
    except FilesUnreadable:
        found.append(f"{h.notes.path} is not an ordinary file")

    for folder in (JOURNAL_DIR, SAVED.folder):
        try:
            copies = h.journal.files.listing(folder)
            if copies:
                found.append(f"{folder}/ holds {len(copies)} file"
                             f"{'' if len(copies) == 1 else 's'}")
        except FilesUnreadable:
            found.append(f"{folder}/ is not an ordinary folder")
    return NOT_FRESH.format(found="; ".join(found)) if found else ""


def ready_copies_folder(h: Harness) -> None:
    """A new life with the model's machine, before its first context: the copies folder of its own
    name made (naming.SAVED.folder, or /memory/journal with Settings.new_names False), and the
    folder of the other name, which a clean disk may have (empty: an early disk
    has /memory/journal, one built since vm\\build\\setup.sh has /memory/context-ends), taken
    away if it is still empty, so no folder on the model's machine bears a name the model's description does
    not use. Only on a disk machine_not_fresh has passed; nothing is done in a life begun
    (one with a context), so a begun life's machine is never changed here."""
    if not h.notes.his_edits or h.db.execute("SELECT 1 FROM contexts LIMIT 1").fetchone():
        return
    if h.s.new_names:
        h.journal.files.swap_empty_folder(JOURNAL_DIR, SAVED.folder)
    else:
        h.journal.files.swap_empty_folder(SAVED.folder, JOURNAL_DIR)


def _prepare_copies(h: Harness) -> None:
    try:
        ready_copies_folder(h)
    except (FilesUnavailable, FilesError) as e:
        raise GuardError(
            f"the model's machine's folder {h.journal.dir}/ could not be made ready ({e}); "
            "start the life again once it answers"
        ) from None


def run_life(h: Harness, *, clear_alert: bool = False, alerts: AlertSnapshot | None = None) -> int:
    """Run a built harness until it stops. Only alerts verified before startup can be cleared."""
    stopped = h.store.get("stopped")
    if stopped:
        if not clear_alert:
            console(f"This life was stopped by the harness: {stopped}\nDeal with the cause, "
                    f"then start it again with --clear-alert.")
            return EXIT_STOPPED
        h.clear_stop(alerts)
        owner_log(h.s.owner_log_path, "stop_cleared", reason=stopped)
    previous = signal.signal(signal.SIGINT, _on_ctrl_c(h))
    try:
        h.run()
    except EndedByHim as e:
        console(f"The model itself ended it at {e} (the model's terminate_execution_permanently tool). "
                f"It is not started again until you run: python -m harness.owner --life <life folder> start-again")
        return EXIT_ENDED
    except HarnessStopped as e:
        console(f"The harness stopped the life: {e}\n(written to {h.s.data_dir / 'ALERT.txt'})")
        return EXIT_STOPPED
    except Exception as e:



        host_log(h.s.host_log_path, "the harness ended on an unexpected error:",
                 h.s.log_max_bytes, detail=traceback.format_exc())
        write_alert(h.s.data_dir, f"the harness ended on an unexpected error: "
                                  f"{type(e).__name__}: {e} (the whole story is in "
                                  f"{h.s.host_log_path}); starting it again is safe")
        console(f"The harness ended on an unexpected error: {type(e).__name__}: {e}\n"
                f"(the details are in {h.s.host_log_path})")
        return EXIT_CRASH
    finally:
        signal.signal(signal.SIGINT, previous)
    console("stopped")
    return EXIT_BY_HAND


def relative_life(folder: Path, program: str) -> str:
    """Why a harness is not started with this life folder ("" when it may be): a folder given
    relatively (or with a drive and no root, C:lives) is refused, before anything else, so
    that every harness running on this PC names its life by its full path on its command line
    (the emergency stop finds every life that runs that way, to stop it through its own
    marks)."""
    if Path(folder).is_absolute():
        return ""
    try:
        full = Path(folder).resolve()
    except (OSError, ValueError):
        full = folder
    return (f"The life's folder must be given by its full path, so the model was not started. Type: "
            f"python -m {program} --life \"{full}\"")


def _began_generation(folder: Path, given: str) -> Optional[str]:
    """The stop generation this start began at: the one a start before it read (given by
    harness.supervise), or, run by hand, the one now (read before anything else is done)."""
    from .power import VmPaths, generation_token
    if given:
        return given if "+" in given else None
    try:
        s = life_settings(folder)
        return generation_token(s, VmPaths.for_life(s))
    except (LifeError, ValueError, OSError):
        return None


def _on_ctrl_c(h: Harness) -> Callable[[int, object], None]:
    def handler(signum: int, frame: object) -> None:


        at_once = h._stop_seen is not None or h.stopping.is_set()
        if at_once:
            h._cut_now = True
        else:
            h.request_stop()


        try:
            h.control.request_stop(at_once=at_once)
        except OSError:
            pass
        if at_once:
            raise KeyboardInterrupt
        console("stopping once what is under way has finished (a reply being written or a "
                "tool call running; at most 2 minutes); Ctrl+C again stops at once")
    return handler


def _check_start_settings(s: Settings) -> None:
    """Validate startup without making these checks a condition of stopping."""
    if s.cloud:
        cloud.validate(s)
    elif s.history_as_sent or s.cloud_connection:
        raise ValueError("history_as_sent and cloud_connection are for cloud models only.")
    elif s.inference == "managed":
        from .context_limits import check

        check(s)
    else:
        from .endpoint import validate

        validate(s)
    next_context_values(s)


def _locked_start_refusal(s: Settings, folder: Path) -> str:
    """A competing start may have recorded a newer build or pinned different settings
    while we waited for the lock. Recheck before taking back any stop request."""
    try:
        refused = build_refusal(folder, locked=True)
        if refused:
            return refused
        if checkpoint_load.pending(folder):
            return "The model was not started: " + HALF_LOADED
        if life_settings(folder, for_start=True) != s:
            return "The model was not started because the life settings changed during startup."
    except (LifeError, OSError, ValueError, TypeError) as e:
        return f"The model was not started because startup could not be rechecked ({e})."
    return ""


def _claim_life(s, began, window_id):
    from contextlib import ExitStack

    with ExitStack() as locks:
        locks.enter_context(
            startwindow.claim(s, began, window_id, child_lock=LifeLock(s.lock_path))
        )
        return locks.pop_all()


def _managed_server(s):
    if not s.external_inference:
        return LlamaServer(s)
    engine = own_engine.of(s)
    return own_engine.OwnEngine(s, engine) if engine and engine.start else None


def _check_port(server):
    if server is not None:
        server.check_port()


def _connect_model(s, server, control, lock):
    if s.cloud:
        from .claude_code import kind
        from .cloud_money import Money

        connection = cloud.of(s)
        model = kind(connection)(
            s,
            connection,
            Money(cloud.home()),
            key=lambda: cloud.key_of(connection),
            held=control.pc_in_use,
        )
        lock.callback(model.http.close)
        return model
    if s.external_inference:
        from .endpoint import EndpointModel

        engine = own_engine.of(s)
        key = own_engine.key_of(engine) if engine else ""
        model = EndpointModel(
            s,
            held=control.pc_in_use,
            found=engine.found if engine else None,
            api_key=(lambda: server.api_key) if server else (lambda: key) if key else None,
        )
        lock.callback(model.http.close)
        return model
    return LocalModel(s, api_key=lambda: server.api_key, lora_facts=lambda: server.lora_facts)


def _connector(control, lock):
    """How the loop gets the engine and the client of the model that a run had before (model_takeup)."""

    def connect(s):
        server = _managed_server(s)
        if server is not None and s.strata_sha256:
            server.locked_profile_digest = s.strata_sha256
        return server, _connect_model(s, server, control, lock)

    return connect


def _start_arguments(parser, argv):


    locator = os.environ.pop(approval_session.LOCATOR, None)
    startwindow.add_start_arguments(parser)
    return parser.parse_args(argv), locator


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m harness.run",
        allow_abbrev=False,
        description="Run one life until it is stopped (Ctrl+C).",
    )
    p.add_argument("--life", type=Path, required=True, help="the life's folder")
    p.add_argument("--new", action="store_true", help="make the folder of a new life")
    p.add_argument(
        "--clear-alert",
        action="store_true",
        help="run a life the harness had stopped, once the cause is dealt with",
    )
    args, locator = _start_arguments(p, argv)
    if not args.new:
        refused = relative_life(args.life, "harness.run")
        if refused:
            print(refused, file=sys.stderr)
            return EXIT_SETUP

    began = _began_generation(args.life, args.began_generation)
    try:
        if args.new:
            make_new_life(args.life)
            print(f"A new life is in {args.life.resolve()}. Its settings are in life.toml "
                  f"there.\nTo start it: python -m harness.run --life \"{args.life.resolve()}\"")
            return 0
        s = life_settings(args.life, for_start=True)


        refused = start_refused(args.life, rights=s.world == "vm")
        if refused:
            print(refused, file=sys.stderr)
            return EXIT_SETUP
        refused = refused_because_ended(s, args.life)
        if refused:
            report_unreported_end(s)
            print(refused, file=sys.stderr)
            return EXIT_ENDED
        refused = refused_after_emergency(s, args.life)
        if refused:
            print(refused, file=sys.stderr)
            return EXIT_SETUP
        _check_start_settings(s)
        s.make_dirs()
        world = for_life(s)
        if world is not None:
            from .describe import running_caps_problem
            problem = running_caps_problem(s)
            if problem:
                print(problem, file=sys.stderr)
                return EXIT_SETUP
        server = _managed_server(s)
        lock = _claim_life(s, began, args.window_id)
        alerts = alert_snapshot(s.data_dir) if args.clear_alert else None
    except (LifeError, ValueError) as e:
        print(e, file=sys.stderr)
        return EXIT_SETUP


    from .power import HARNESS_RECORD, identified, read_record
    try:
        write_harness_record(s)
        why = "" if identified(read_record(s.data_dir / HARNESS_RECORD)) else \
            "its creation time could not be read"
    except OSError as e:
        why = str(e)
    if why:
        try:
            clear_harness_record(s)
        except OSError:
            pass
        lock.close()
        print(f"Which process this harness is could not be recorded in "
              f"{s.data_dir / HARNESS_RECORD} ({why}), so the model was not started: the emergency "
              f"stop could not end it by force. Deal with that (a full disk, a file held "
              f"open), then start again.", file=sys.stderr)
        return EXIT_SETUP
    try:


        refused = refused_after_emergency(s, args.life) or _locked_start_refusal(s, args.life)
        if refused:
            print(refused, file=sys.stderr)
            return EXIT_SETUP



        control = Control(s.control_dir)
        from .power import VmPaths, life_part, stopped_since
        if control.take_back_why(life_part(began)) == "held":
            console(f"the model was not started: the stop request ({control.dir / 'stop'}) is held open "
                    f"by another program, so it could not be taken back and the stop stands. "
                    f"Close what holds it (an editor, a scan), then Start the model.cmd again.")
            return EXIT_BY_HAND
        if control.stop_uncounted():
            console(f"the model was not started: a stop that could not be counted is in force "
                    f"({control.dir / 'stop'}), and no start takes it back. Run Start the model.cmd: "
                    f"it counts that stop and says what to do next.")
            return EXIT_BY_HAND


        if control.stop_request() or control.emergency() or \
                stopped_since(s, VmPaths.for_life(s), began):
            console("stopped (a stop was asked for after this start began), before the first "
                    "step; the model was not started")
            return EXIT_BY_HAND
        console(f"life: {args.life.resolve()}; world: {s.world}; model: {s.model}")
        try:
            embedder = FastEmbedder(s.embedding_model, cache_dir=s.embed_cache_dir)
        except EmbedderMissing as e:
            print(e, file=sys.stderr)
            return EXIT_SETUP
        if world is not None:



            live = Live(s.data_dir / LIVE_FILE, time.time)
            try:
                wait_for_way_out(world, s, report=console, sleep=stoppable_sleep(control),
                                 on_wait=lambda: live.state("machine_down", first_step=True))
            except StopRequested:
                live.state("stopped")
                console("stopped (before the first step)")
                return EXIT_BY_HAND
            except AccountRefused as e:


                live.state("stopped")
                print(e, file=sys.stderr)
                return EXIT_SETUP
            account_check(world, s, report=console)
            live.state("starting")
        try:
            _check_port(server)
        except ServerBusy as e:
            print(e, file=sys.stderr)
            return EXIT_SETUP
        except ServerFailed:
            pass
        stopping = threading.Event()
        switched = threading.Event()
        model = _connect_model(s, server, control, lock)
        try:
            h = build(
                s,
                model,
                "",
                embedder=embedder,
                world=world,
                server=server,
                sleeper=interruptible_sleep(stopping, switched),
                stopping=stopping,
                switched=switched,
                progress=console,
            )
            h.connect = _connector(control, lock)
            try:
                h.approvals = approval_session.attach(locator, args.life, s)
                digest = _prepare_description(h, world)

                h.machine_started_at = machine_start.reader_for(s)
                try:
                    problem = machine_not_fresh(h)
                except FilesUnavailable as e:
                    problem = (
                        "the model's machine could not be reached to check that its disk is fresh "
                        f"({e}); start the life again once it answers"
                    )
                if problem:
                    sys.stderr.write(f"{problem}\n")
                    return EXIT_SETUP
                _prepare_copies(h)
                if not memory_return.put_back(
                    h, lambda: stopping.is_set() or control.stop_request() or control.emergency()
                ):
                    console("stopped (before the first step); the model was not started")
                    return EXIT_BY_HAND
                with h.store.tx():
                    _pin_sources(server, digest, record_begun_with(s, h.store))
                record_build(args.life, h.store)
                return run_life(h, clear_alert=args.clear_alert, alerts=alerts)
            finally:
                h.store.close()
        except (GuardError, LifeError) as e:
            sys.stderr.write(f"{e}\n")
            return EXIT_SETUP
    except KeyboardInterrupt:
        console("stopped at once")
        return EXIT_AT_ONCE
    finally:
        clear_harness_record(s)
        lock.close()

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
