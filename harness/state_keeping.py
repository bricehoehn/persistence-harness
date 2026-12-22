"""Saving the model server's computed state at the PC switch and at a gentle stop, and
loading it at the server's next start (model_state; Settings.save_model_state). Part of
`loop.Harness`, whose state it uses. Nothing here is shown to the model.

The save at the PC switch runs in a thread of its own (the keeper), never in the thread
that watches the switches, which also sees the emergency stop: that one goes on watching,
and a stop at once ends the server at once whatever the save is doing."""
from __future__ import annotations

import contextlib
import threading
import time

from .model import ModelReply
from .model_state import STATUS_KEY as MODEL_STATE_STATUS
from .server import ServerFailed

KEEPER_POLL_SECONDS = 0.1


class StateKeeping:
    """Part of `loop.Harness`: the model server's saved state.

    While the server is busy with its state (a save, a load, the polite end that follows a
    save, a gentle stop's end), `_server_busy` is set: the switches' watcher, which goes on
    looking until the server has ended, then ends the server at once on a stop at once or an
    emergency stop (`_end_busy_server`), and what was being saved or loaded is not kept."""

    @contextlib.contextmanager
    def _server_busy_with(self, what: str):
        with self._server_busy_lock:
            self._server_busy += 1
        try:
            yield
        finally:
            with self._server_busy_lock:
                self._server_busy -= 1

    def _end_busy_server(self) -> None:
        """From the switches' watcher: a stop at once (or an emergency stop) while the server
        is busy with its state or with ending politely: it is ended at once, once."""
        if self.server is None or self._server_busy <= 0 or self._busy_server_ended:
            return
        self.server.stop(at_once=True)
        self._busy_server_ended = True
        self._log("a stop at once came while the model server saved, loaded or ended: it was "
                  "ended at once, and what it was saving or loading is not kept")

    def _may_keep_state(self) -> bool:
        """Whether the server's state may be saved now: the setting is on, the server
        runs and no reply is being asked of it (a save waits for a reply), and no stop at
        once or emergency stop is under way."""
        try:
            return (self.model_state.enabled(self.server) and self.server.running()
                    and not self._cut_now and self._reply_watcher is None
                    and not self.control.emergency())
        except Exception:
            return False

    def _keep_and_stop(self, why: str) -> None:
        """Save the server's state (when it may still be), end the server, then check
        and record the file, the graphics card being free by then. The save is bounded
        by Settings.model_state_save_seconds; one not kept (an error, a timeout, nothing
        saved) has its file deleted, and the stop goes on all the same."""
        with self._server_busy_with("its state being saved"):
            self._keep_and_stop_busy(why)

    def _keep_and_stop_busy(self, why: str) -> None:
        saved = self.model_state.save(self.server, why) if self._may_keep_state() else None
        if saved is not None and saved.kept and (self._cut_now or self._emergency()):

            saved.kept = False
            self._log(f"the model's saved state was dropped ({why}): a stop at once came "
                      f"during the save")
        try:
            if saved is not None and (saved.at_once or self._cut_now):
                self.server.stop(at_once=True)
            else:
                self.server.stop()
            self._log(f"the model server was stopped ({why})")
        finally:
            keeper = self._keeper
            if keeper is threading.current_thread():
                keeper.stopped.set()
            if saved is not None and saved.kept and (self._cut_now or self._emergency()):
                saved.kept = False
            self.model_state.after_stop(
                saved, cancelled=lambda: bool(self._cut_now or self._emergency()))

    def _emergency(self) -> bool:
        try:
            return bool(self.control.emergency())
        except Exception:
            return True

    def _start_keeper(self, why: str) -> threading.Thread:
        """The thread that saves the state and ends the server at the PC switch (one at
        a time: the switches' watcher and the loop may both ask)."""
        with self._keeper_lock:
            if self._keeper is None or not self._keeper.is_alive():
                keeper = threading.Thread(target=self._keeper_run, args=(why,),
                                          name="model-state", daemon=True)
                keeper.stopped = threading.Event()
                self._keeper = keeper
                keeper.start()
            return self._keeper

    def _keeper_run(self, why: str) -> None:
        try:
            self._keep_and_stop(why)
        except Exception as e:
            self._log(f"the model server could not be stopped after its state was saved: "
                      f"{type(e).__name__}: {e}")
        finally:
            self._keeper.stopped.set()

    def _keeper_busy(self) -> bool:
        keeper = self._keeper
        return keeper is not None and keeper.is_alive() and not keeper.stopped.is_set()

    def _keeper_bound(self) -> float:
        return self.s.model_state_save_seconds + self.s.server_stop_timeout_seconds + 10

    def _stop_server_kept(self, why: str) -> None:
        """The loop's stop of the server for the PC switch: its state saved first when it
        may be (by the keeper thread, which the switches' watcher may have started)."""
        if self.server is not None and (self._keeper_busy() or self._may_keep_state()):
            self._start_keeper(why).stopped.wait(self._keeper_bound())


        with self._server_busy_with("ending"):
            self._stop_server()

    def _keep_at_shutdown(self, clean: bool) -> None:
        """Give up the PC switch's checksum on escalation. Only a clean stop may save."""
        keeper = self._keeper
        if keeper is not None:
            deadline = time.monotonic() + self._keeper_bound() + 60
            while keeper.is_alive():
                if self._cut_now or self._emergency():
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                keeper.join(min(KEEPER_POLL_SECONDS, remaining))
        if self._cut_now or self._emergency():
            return
        if clean and self.server is not None and not self.store.get("ended_by_him") \
                and self._may_keep_state():
            self._keep_and_stop("a gentle stop")

    def _load_model_state(self) -> None:
        """After the server has started and is ready, before the first request: load its
        saved state when everything about it checks out (model_state.restore). How the
        start went waits for its first reply, for the owner's status."""
        outcome = self.model_state.restore(self.server)
        if outcome.get("how") == "unverified":

            try:
                self.server.stop(at_once=True)
                if self.server.running():
                    raise RuntimeError("the model server is still running")
            except Exception as e:
                raise RuntimeError("could not retire the unverified model server") from e
            raise ServerFailed(f"slot erasure unconfirmed after failed load: {outcome['why']}")
        if outcome.get("how") == "loaded" and (self._cut_now or self._emergency()):

            self.model_state.remove("a stop at once came while it was loaded")
            outcome = {"how": "read", "why": "a stop at once came while it was loaded"}
        if outcome.get("how") == "loaded":
            self.report(f"the model's saved state was loaded ({outcome['tokens']:,} tokens)")
        self._after_start = {**outcome, "ts": self.clock()}
        self.store.set(MODEL_STATE_STATUS, self._after_start)

    def _first_reply_after_start(self, reply: ModelReply, watcher, sent: float) -> None:
        """The first whole reply after the server started: how long its first part took,
        and, after a load, whether the server reused what was loaded (model_state.confirm,
        which then deletes the file)."""
        start = self._after_start
        if start is None or reply.stopped is not None:
            return
        self._after_start = None
        first = getattr(watcher, "first_piece", None)
        waited = round(first - sent, 1) if first is not None else None
        usage = reply.usage or {}
        self.model_state.confirm(usage, waited)
        if start.get("how") == "read" and self.model_state.enabled(self.server):
            self._log(f"the first reply after the model server started ({start.get('why')}; the model's "
                      f"context read again in full) came "
                      + (f"{waited:.1f} s after it was asked for" if waited is not None
                         else "without a part to time"))
        self.store.set(MODEL_STATE_STATUS, {
            **start, "first_reply_wait_s": waited,
            "input_tokens": int(usage.get("input_tokens") or 0),
            "cached_tokens": int(usage.get("cached_tokens") or 0)})
