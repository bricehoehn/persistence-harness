"""Per-call resources for tools that can outlive the current turn."""

from __future__ import annotations

import threading
from contextlib import ExitStack, closing, contextmanager
from copy import copy
from typing import TYPE_CHECKING

from . import guest_files
from .archive import Archive
from .background import resource
from .naming import canonical
from .search import Searcher
from .store import WorkerStore
from .tools import ToolBox
from .watches import Watches, definition
from .world.desktop import QmpDesktop
from .world.files import ShellFiles
from .world.shell import Cancelled, SshShell
from .world.web import CurlFetcher
from .world.websearch import WebSearch
from .world_tools import World, register

if TYPE_CHECKING:
    from .loop import Harness


class _WorkerTools(ToolBox):
    """Exclude the loop's file observation from the whole notes read/edit sequence."""

    def run(self, name, inputs, context_no):
        if name in (self.name("notes_add"), self.name("notes_replace")):
            with self.notes_lock:
                return super().run(name, inputs, context_no)
        return super().run(name, inputs, context_no)


def _shell(shell, runs, cancel):
    if isinstance(shell, SshShell):
        shell = copy(shell)
        shell.ledger = runs
        shell.tool_cancel = cancel
    return shell


def _world(world: World, cancel: threading.Event, stack: ExitStack) -> World:
    runs = world.runs
    if runs is not None:


        stack.enter_context(runs.labelled("tool"))
    shell = _shell(world.shell, runs, cancel)
    files = world.files
    if isinstance(files, ShellFiles):
        files = ShellFiles(shell, files.root, files.timeout)
    fetcher = world.fetcher
    if isinstance(fetcher, CurlFetcher):
        fetcher = CurlFetcher(
            _shell(fetcher.shell, runs, cancel),
            fetcher.max_bytes,
            fetcher.timeout,
            fetcher.proxy,
            fetcher.tell_owner,
        )
    search = world.search
    if isinstance(search, WebSearch):


        search = copy(search)
        search.fetcher = fetcher
        search.pause = cancel.wait
    desktop = world.desktop
    if isinstance(desktop, QmpDesktop):
        desktop = QmpDesktop(
            desktop.address, desktop.timeout, desktop.key_pause, desktop.screens_dir
        )
        desktop.cancel = cancel
        desktop._size = world.desktop._size

        def finish():

            if desktop._sock is not None:
                world.desktop._size = desktop._size
            desktop.close()

        stack.callback(finish)
    return World(shell, fetcher, search, desktop, files, runs)


def attach(h: Harness, world: World | None) -> None:
    """Capture settings on dispatch. Open and close SQLite entirely in the worker."""
    main = h.toolbox
    handlers = main._handlers.copy()
    run = main.run
    notes_lock = h.background.notes_lock


    foreground = {resource(key) or key for key, mode in main.s.tool_policy.rules if mode == "ask"}
    if "shell" in foreground:
        foreground.add("set_watch")
    path, clock = h.store.path, h.clock
    embedder, cache = h.searcher.embedder, h.searcher.cache

    def compatible(name):

        return (
            (resource(name) or canonical(name)) not in foreground
            and h.toolbox is main
            and main.run == run
            and name in handlers
            and main._handlers.get(name) is handlers[name]
        )

    def factory(cancel: threading.Event):
        return worker(copy(main.s), copy(h.notes), cancel)

    @contextmanager
    def worker(s, notes, cancel):
        if cancel.is_set():
            raise Cancelled()
        with ExitStack() as stack:
            store = stack.enter_context(closing(WorkerStore(path, clock)))
            archive = Archive(store)
            searcher = Searcher(archive, embedder, embed_cap_chars=s.result_cap_chars)
            searcher.cache = cache
            searcher.bounded_search = s.bounded_search

            searcher._vectors.stream = True
            notes.archive, notes.db = archive, store.db
            private = _world(world, cancel, stack) if world is not None else None
            if private is not None:
                notes.files = private.files
            toolbox = _WorkerTools(s, archive, searcher, notes)
            toolbox.notes_lock = notes_lock
            if main.peer:
                toolbox.connect(main.peer)
            if private is not None:
                register(toolbox, private)
                if h.carrier is not None:
                    toolbox.guest_files = guest_files.of_life(
                        s, private.shell, lambda: cancel.is_set() or not h._worker_allowed()
                    )
                if s.set_watch:
                    watches = Watches(s, store.db, clock, log=h._log)
                    toolbox.register(
                        definition(s),
                        lambda inputs, ctx: watches.handle(inputs, ctx, toolbox.calling),
                    )
            yield toolbox

    h.background.factory = factory
    h.background.compatible = compatible
