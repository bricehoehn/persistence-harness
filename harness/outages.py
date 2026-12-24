"""When something the loop needs does not answer: the model server (waited out
with growing pauses, then an alert), the model's machine (waited for), or a failure
that stops the life. The model is told afterwards, plainly, how long it lasted. Part of
`loop.Harness`, whose state it uses."""
from __future__ import annotations

import re
import time
from typing import Optional

from . import model_takeup, wake
from .control import write_alert
from .server import ServerFailed
from .world.files import FilesUnavailable
from .stops import HarnessStopped
from .waiting import STOPPED_FOR
from . import stop_records as SR

OUTAGE = "you were stopped for {gap} because you could not be run"
OUTAGE_NOTE = re.compile(r"you were stopped for .+ because you could not be run$")





CANNOT_RUN = SR.CANNOT_RUN
CAN_RUN_AGAIN = SR.CAN_RUN_AGAIN
UNREACHABLE_MACHINE = "you were stopped for {gap} because your machine could not be reached"
UNREADABLE_FILES = "you were stopped for {gap} because your files could not be read"


MACHINE_NOT_REACHED = "your machine could not be reached for {gap}"

HUNG_AFTER_FAILURES = 2


class Outages:
    """Part of `loop.Harness`: what the loop does when something does not answer."""

    _server_starting = False

    def _outage_note(self, gap: str) -> str:
        """What the model is told of a time the model could not be run: how long; with the reason in a
        life begun before this setting (Settings.stop_reasons)."""
        return (OUTAGE if self.s.stop_reasons else STOPPED_FOR).format(gap=gap)

    def _fatal(self, fact: str, detail: str = "", told: Optional[str] = None) -> str:
        """`told`: the fact as the model is shown and can read it, when it differs from the
        owner's (`fact`)."""
        if model_takeup.given_up(self, at_once=True):
            return "unavailable"
        with self.store.tx():
            reason = self._record_stop(fact, detail, told)
        self._finish_stop(reason)
        raise HarnessStopped(reason)

    def _unavailable(self, fact: str, detail: str = "", ctx: Optional[int] = None,
                     request: Optional[list] = None, least: float = 0) -> str:
        """The model could not be reached (or its server not started). Tried again
        after a wait that grows; the server is started again if it is not running
        (`_call_model`). The start of the outage is recorded and logged, and after
        enough failures in a row the owner gets an alert. The life never ends here.

        A server whose process runs but that fails twice in a row (hung, or
        answering every request with an error) is stopped, so the next request
        starts a fresh one. `request` names the request that failed (its context
        and length) when it was the reply itself: if a freshly restarted server
        fails that same request twice again, the server cannot process it, and
        the context is ended as for a rejected request (`_rejected`). `least`: the shortest
        wait, where the server named one."""
        if model_takeup.given_up(self, at_once=least > model_takeup.LONGEST_WAIT):
            return "unavailable"
        n = int(self.store.get("unavailable_streak", 0)) + 1
        self._model_checked = False
        self.live.state("model_down")
        with self.store.tx():
            self.store.set("unavailable_streak", n)
            self._outage_begins()
        self._log(f"{fact} (try {n}){': ' + detail if detail else ''}")
        if n == self.s.model_alert_after_failures:
            write_alert(self.s.data_dir, f"{fact}, {n} times in a row; the loop keeps trying"
                                         f"{' (' + detail + ')' if detail else ''}")
        if self.server is not None and self.server.running():
            failed, reject = self._running_failure(request)
            if reject:
                return self._rejected(
                    ctx,
                    f"the model server failed the same request "
                    f"{HUNG_AFTER_FAILURES} times in a row after it "
                    f"was restarted ({detail})",
                )
            if failed >= HUNG_AFTER_FAILURES:
                self._log(f"the model server runs but failed {failed} times in a row; it is "
                          f"ended at once, and started afresh for the next try")
                self.report("the model server runs but does not answer; it is ended and "
                            "started afresh at once")




                self._stop_server(at_once=True)
                return "unavailable"
        else:

            self.store.set("failed_request", None)
        wait = max(min(60 * 2 ** (n - 1), 900), least)
        self.report(f"{fact}; trying again in {wait} seconds")

        end = self.clock() + wait
        while self.clock() < end and not self.control.pc_in_use() and self._waits_on():
            self._sleep(min(self.s.poll_seconds, end - self.clock()))
        return "unavailable"

    def _waits_on(self) -> bool:
        """Whether a wait goes on to its end (CloudHold)."""
        return True

    def _outage_begins(self) -> None:
        """Recorded once, with the first failure. Call inside a transaction."""
        if self.store.get("outage_since") is None:
            self.store.set("outage_since", self.clock())
            self._system_item(*SR.record(SR.OUTAGE, SR.BEGAN, reasons=self.s.stop_reasons,
                                         with_reason=CANNOT_RUN, plain=SR.STOPPED))

    def _running_failure(self, request: list | None) -> tuple[int, bool]:
        """Every failure counts toward restarting a hung server. Only a full run
        of matching generation failures on both sides of a restart can end a context."""
        with self.store.tx():
            failed = int(self.store.get("running_failures", 0)) + 1
            same = request if failed == 1 or self.store.get("failed_request") == request else None
            if failed < HUNG_AFTER_FAILURES:
                self.store.set("running_failures", failed)
                self.store.set("failed_request", same)
                return failed, False


            pair = {"request": same, "failures": failed} if same is not None else None
            reject = pair is not None and self.store.get("restarted_for") == pair
            self.store.set("running_failures", 0)
            self.store.set("failed_request", None)
            self.store.set("restarted_for", None if reject else pair)
            return failed, reject

    def _outage_seconds(self, since: float, at: float) -> float:
        excluded = self.store.get("outage_excluded", 0)
        return max(0.0, at - since - excluded)

    def _pause_outage(self, at: float | None) -> None:
        """Freeze elapsed time across a separately reported stop. Keep outage_since
        non-null until a successful request, since it also holds automatic checks."""
        since = self.store.get("outage_since")
        if since is not None and self.store.get("outage_paused_at") is None:
            self.store.set("outage_paused_at", max(since, at) if at is not None else since)

    def _resume_outage(self, at: float) -> None:
        """Exclude this interval once. Keep the true start, retries and provisional note."""
        paused = self.store.get("outage_paused_at")
        if paused is not None:
            with self.store.tx():
                excluded = self.store.get("outage_excluded", 0) + max(0.0, at - paused)
                self.store.set("outage_excluded", excluded)
                self.store.set("outage_paused_at", None)

    def _available_again(self, at: float) -> None:
        """A request went through after an outage: the model is told, once, how long it
        lasted (until the request that went through was sent)."""
        since = self.store.get("outage_since")
        with self.store.tx():
            self.store.set("running_failures", 0)
            self.store.set("failed_request", None)
            self.store.set("restarted_for", None)
            self.store.set("unavailable_streak", 0)
            if since is None:
                return
            gap = wake.fmt_span(self._outage_seconds(since, at))
            self.store.set("outage_since", None)
            self.store.set("outage_excluded", 0)
            self._system_item(*SR.record(SR.OUTAGE, SR.ENDED, reasons=self.s.stop_reasons,
                                         with_reason=CAN_RUN_AGAIN.format(gap=gap),
                                         plain=SR.CONTINUED.format(gap=gap)))
            if not self.store.get("outage_told"):
                self._notice(self._outage_note(gap))
            self.store.set("outage_told", None)
        self._log(f"the model server answered again after {gap}")
        self.report(f"the model server answers again after {gap}")

    def _start_server(self) -> Optional[str]:
        """Start the model server; returns why it could not be started, or None.
        A failure is logged and the loop goes on; it is tried again, with growing
        waits, when the model is next needed."""
        began = time.monotonic()
        try:
            with self._server_busy_lock:
                if self._keeper_busy():
                    raise ServerFailed("the previous model server is still stopping")
                self._server_starting = True
            self._stop_if_requested()
            self.server.start()
            self._model_checked = False
            self.report(f"model server ready after {time.monotonic() - began:.0f} seconds")



            with self._server_busy_with("its saved state being loaded"):
                ready = not self._keeper_busy() and self.server.running()
                self._stop_if_requested()
                if not ready:
                    raise ServerFailed("the model server was stopped while it was starting")
                self._load_model_state()
                self._server_starting = False
        except ServerFailed as e:
            self._log(f"the model server could not be started: {e}")
            self.report(f"the model server could not be started: {e}")
            return str(e)
        return None

    def _stop_server(self, at_once: bool = False) -> None:
        """`at_once`: ended by force, without the polite request and its wait."""
        if self.server:
            if at_once:
                self.server.stop(at_once=True)
                self.report("model server ended at once")
            else:
                self.server.stop()
                self.report("model server stopped")

    def _unreachable(self, began: float, e: FilesUnavailable) -> str:
        """The model's machine did not answer the harness. Nothing goes on until it does;
        the step is tried again after a short wait. Past a set time the owner
        gets an alert."""
        since = self.store.get("unreachable_since")
        self.live.state("machine_down")


        kind = SR.MACHINE if self.notes.his_edits else SR.FILES
        what = SR.MACHINE_DOWN if kind == SR.MACHINE else SR.FILES_DOWN
        if since is None:
            with self.store.tx():
                self.store.set("unreachable_since", began)
                self._system_item(*SR.record(kind, SR.BEGAN, reasons=self.s.stop_reasons,
                                             with_reason=what, plain=SR.STOPPED))
            self._log(f"{what}: {e}")
            self.report(f"{what} ({e}); trying again every {self.s.poll_seconds} seconds")
        elif began - since >= self.s.unreachable_alert_seconds \
                and not self.store.get("unreachable_alerted"):
            self.store.set("unreachable_alerted", True)
            write_alert(self.s.data_dir, f"{what} for {wake.fmt_span(began - since)}; the loop "
                                         f"keeps waiting ({e})")
        self._sleep(self.s.poll_seconds)
        return "unreachable"

    def _reachable_again(self, began: float) -> None:
        """A whole step went through after the model's machine had not answered. The model is
        told, at the next thing the model is shown, for how long it did not."""
        since = self.store.get("unreachable_since")
        if since is None:
            return
        gap = wake.fmt_span(began - since)
        machine = self.notes.his_edits
        with self.store.tx():
            self.store.set("unreachable_since", None)
            self.store.set("unreachable_alerted", None)
            self._system_item(*SR.record(
                SR.MACHINE if machine else SR.FILES, SR.ENDED, reasons=self.s.stop_reasons,
                with_reason=(SR.MACHINE_BACK if machine else SR.FILES_BACK).format(gap=gap),
                plain=SR.CONTINUED.format(gap=gap)))
            self._notice(self._unreachable_note(gap))
        self.report(f"the model's machine can be reached again after {gap}")

    def _unreachable_note(self, gap: str) -> str:
        machine = self.notes.his_edits
        if self.s.stop_reasons:
            return (UNREACHABLE_MACHINE if machine else UNREADABLE_FILES).format(gap=gap)
        if machine and self.s.machine_unreachable_line:


            return MACHINE_NOT_REACHED.format(gap=gap)
        return STOPPED_FOR.format(gap=gap)

    def _close_unreachable(self, at: Optional[float], why: str) -> None:
        """A stretch in which the model's machine did not answer is cut short by a stop of another
        kind (the harness's own start after it had ended, or the PC switch): the model is told
        that stretch now, up to `at` (the last moment the loop was running), and the stop
        that follows is told on its own from `at`, so the two never cover the same time
        (before, the stretch went on through the stop and was told again with it). If the
        machine still does not answer afterwards, that is a new stretch, told on its own.
        No record says that the machine answered again (it may not have); the stop that
        follows has its own record."""
        since = self.store.get("unreachable_since")
        if since is None:
            return
        gap = wake.fmt_span(max(0.0, (at if at is not None else since) - since))
        with self.store.tx():
            self.store.set("unreachable_since", None)
            self.store.set("unreachable_alerted", None)
            self._notice(self._unreachable_note(gap))
        self._log(f"the model's machine had not answered for {gap} when {why}; that stretch is told on "
                  f"its own, and what follows as a stop of its own")
