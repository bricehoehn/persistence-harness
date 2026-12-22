"""python -m ui --life <folder> [--open] [--owner-drafts [--owner-prepare]]
                   [--owner-library] [--owner-prompts] [--owner-access]
python -m ui --data <data folder of a finished test life> [--port 8770] [--open]

Prints the address to open (it holds the window's token); --open also opens it
in the default browser, so the address is never written to a file. Ctrl+C ends it."""
from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from harness.life_folder import LifeError

from .life import Life
from .server import DEFAULT_PORT, HOST, WindowServer, serve


def _enable_storage(server: WindowServer, owner, args: argparse.Namespace) -> None:
    try:
        home = Path.home()
    except RuntimeError:
        sys.stderr.write("Private storage is unavailable in this window.\n")
        return
    if args.owner_prompts and not server.enable_prompt_library(
        home / ".persistent-agent-prompts", authorized=owner
    ):
        sys.stderr.write("Prompt library is unavailable in this window.\n")
    if not args.owner_drafts:
        return
    if not server.enable_run_drafts(home / ".persistent-agent-drafts", authorized=owner):
        sys.stderr.write("Run drafts are unavailable in this window.\n")
    elif args.owner_prepare and not server.enable_run_prepare(home / ".persistent-agent-prepared"):
        sys.stderr.write("Run preparation is unavailable in this window.\n")


def _enable_access(server: WindowServer, args: argparse.Namespace) -> None:
    if not args.owner_access:
        return
    try:
        enabled = server.enable_access(Path.home() / ".persistent-agent-access")
    except RuntimeError:
        enabled = False
    if not enabled:
        sys.stderr.write("The access list is kept only until this window closes.\n")


def _owner_error(args: argparse.Namespace, checkpoint_backend) -> str | None:
    if args.owner_branches and not args.owner_checkpoints:
        return "--owner-branches requires --owner-checkpoints."
    if args.owner_checkpoints and (not args.life or checkpoint_backend is None):
        return "--owner-checkpoints requires --life and a trusted checkpoint host."
    if args.owner_prompts and not args.life:
        return "--owner-prompts requires --life."
    if args.owner_prepare and not (args.owner_drafts and args.life):
        return "--owner-prepare requires --life and --owner-drafts."
    return None


def main(argv: list[str] | None = None, *, checkpoint_backend=None) -> int:
    """A trusted embedding host can provide the stopped checkpoint service backend."""
    p = argparse.ArgumentParser(
        prog="python -m ui", description="The window onto one life.", allow_abbrev=False
    )
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--life", type=Path, help="the life's folder")
    where.add_argument("--data", type=Path,
                       help="the data folder of a finished test life (only for looking)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--host", default=HOST, help=f"always {HOST}; anything else is refused")
    p.add_argument("--open", action="store_true", help="open the address in the default browser")
    p.add_argument(
        "--owner-checkpoints",
        type=Path,
        metavar="PRIVATE_DIRECTORY",
        help=(
            "Every window key holder may list and save checkpoints of this stopped non-VM "
            "run. Use an existing private folder dedicated to this --life."
            if checkpoint_backend is not None
            else argparse.SUPPRESS
        ),
    )
    p.add_argument(
        "--owner-branches",
        type=Path,
        metavar="PRIVATE_DIRECTORY",
        help=(
            "With --owner-checkpoints, allow key holders to create detached branches in "
            "a separate private directory. No branch is started."
            if checkpoint_backend is not None
            else argparse.SUPPRESS
        ),
    )
    p.add_argument(
        "--owner-library",
        action="store_true",
        help="Show the current run in a read-only library in a trusted owner-only --life window. "
        "Every holder of the window key can read the library.",
    )
    p.add_argument(
        "--owner-prompts",
        action="store_true",
        help="For a trusted owner-only --life window. Every holder of the window key can "
        "read, edit and hide saved prompts. First create a private .persistent-agent-prompts "
        "directory in your home folder outside all runs.",
    )
    p.add_argument(
        "--owner-drafts",
        action="store_true",
        help="For a trusted owner-only --life window. Every holder of the window key can "
        "read and edit private drafts. First create a private .persistent-agent-drafts "
        "directory in your home folder outside all runs.",
    )
    p.add_argument(
        "--owner-prepare",
        action="store_true",
        help="With --life and --owner-drafts, let window key holders prepare detached runs "
        "in an existing private .persistent-agent-prepared folder under your home directory. "
        "This does not start a run or assign a machine.",
    )
    p.add_argument(
        "--owner-access",
        action="store_true",
        help="Keep view-only access and the access history after this window closes. First "
        "create a private .persistent-agent-access directory in your home folder outside "
        "all runs.",
    )
    args = p.parse_args(argv)
    error = _owner_error(args, checkpoint_backend)
    if error:
        sys.stderr.write(error + "\n")
        return 2
    if args.host != HOST:
        print(f"The window listens on {HOST} only, never on {args.host}. Nothing was started.",
              file=sys.stderr)
        return 2
    try:
        life = (
            Life(life_folder=args.life, allow_first_start=True)
            if args.life
            else Life(data_dir=args.data)
        )
    except (LifeError, ValueError, OSError) as e:
        print(f"{e}\nNothing was started.", file=sys.stderr)
        return 1

    def ready(server: WindowServer) -> None:
        def owner(request):

            return request.server.life is life

        if args.owner_library and not server.enable_run_library(authorized=owner):
            sys.stderr.write("Run library is unavailable in this window.\n")
        _enable_access(server, args)
        if args.owner_drafts or args.owner_prompts:
            _enable_storage(server, owner, args)
        if args.owner_checkpoints and not server.enable_checkpoints(
            args.owner_checkpoints,
            authorized=owner,
            backend=checkpoint_backend,
            branch_directory=args.owner_branches,
        ):
            sys.stderr.write("Checkpoints are unavailable in this window.\n")
        kind = "the life" if life.mode.live else "a finished test life (only for looking)"
        print(f"The window onto {kind} {life.name} ({life.folder}) is open.\n"
              f"Open this address in your browser (it holds the window's key; keep it to yourself):\n\n"
              f"    {server.start_url}\n\n"
              f"Press Ctrl+C here to close the window. Closing it changes nothing in the life.",
              flush=True)
        if args.open and not webbrowser.open(server.start_url):
            print("The browser could not be opened; open the address above yourself.", flush=True)

    try:
        serve(life, args.port, args.host, ready)
    except OSError as e:
        print(f"The window could not listen on {HOST}:{args.port} ({e}). Is another window "
              f"already open? Try --port {args.port + 1}.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("The window is closed.")
    finally:
        life.close()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
