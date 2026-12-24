"""When a cloud model may not be asked: until the time its provider named, or until the owner has
changed what only the owner can. What may also end by itself is asked again after a while (AGAIN).
Nothing is sent meanwhile, the context stays as it is, and the model is told afterwards how long it
was stopped, as after any stop. The owner ends either wait with "Try again" (Control.ask_go_on),
another key or a start by hand. `waiting` is what a page shows of it. Part of `loop.Harness`, whose
state it uses."""

from __future__ import annotations

from datetime import datetime

from . import cloud, cloud_failures, cloud_money, model_takeup
from .control import write_alert
from .model import ModelUnavailable, NeedsOwner

HOLD = "cloud_hold"
NOT_BEFORE = "cloud_not_before"
WAIT = "cloud_wait"
BROKEN = "cloud_broken"
DECLINES = "cloud_declined"
MOST_BROKEN, MOST_DECLINED = 3, 2
STEP_SECONDS = 900
ASKED_AGAIN = "cloud_asked_again"

AGAIN = {cloud_failures.PLAN: 3600, cloud_failures.CLAUDE_CODE: 900}
TELL_AFTER = 300
TOLD = "The provider asks to wait until {until}. The run waits and asks its model nothing."


def waiting(state: dict) -> dict | None:
    """What a page shows of a run that asks its model nothing, from the run's stored state: `why`
    ("wait" where the provider named a time, else as cloud_failures and cloud_money say), `words`,
    `since` and `until` (None: until something is changed). "Try again" fits each of them."""
    if hold := state.get(HOLD):
        return {name: hold[name] for name in ("why", "words", "since")} | {"until": None}
    wait, until = state.get(WAIT), state.get(NOT_BEFORE)
    if not (wait and wait.get("told") and until):
        return None
    words = TOLD.format(until=_clock(until))
    return {"why": "wait", "words": words, "since": wait["since"], "until": until}


def _clock(at: float) -> str:
    return datetime.fromtimestamp(at).strftime("%d %b, %H:%M")


class CloudHold:
    """Part of `loop.Harness`: a run whose model may not be asked now."""

    def _owner_needed(self, problem: NeedsOwner) -> str:
        """Hold the run. `_cloud_waits` keeps it held, also over a restart after a crash."""
        if model_takeup.given_up(self, at_once=True):
            return "unavailable"
        self.control.take_go_on()
        self._model_checked = False
        self.live.state("model_down")
        before = self.store.get(ASKED_AGAIN) or {}
        same = before.get("why") == problem.why and before.get("words") == str(problem)
        with self.store.tx():
            self.store.set(ASKED_AGAIN, None)
            self.store.set(BROKEN, 0)
            self.store.set(DECLINES, 0)
            self.store.set(
                HOLD,
                {
                    "why": problem.why,
                    "words": str(problem),
                    "since": before["since"] if same else self.clock(),
                    "asked": self.clock(),
                    "key": cloud.key_mark(self.model.connection),
                    "facts": problem.facts,
                },
            )
            self._outage_begins()
        self._log(f"held for the owner ({problem.why}): {problem}")
        if same:
            return "unavailable"
        write_alert(self.s.data_dir, f"The run waits and asks its model nothing. {problem}")
        self.report(f"the run waits: {problem}")
        return "unavailable"

    def _cloud_started(self) -> None:
        """A start by hand is the owner's word to try again; one after a crash is not."""
        if not self.store.get("alive"):
            self.store.set(HOLD, None)
            self._wait_ends()

    def _cloud_waits(self) -> str | None:
        """Before anything is made ready for a request: None when it may be sent."""
        if not self._held_back():
            return None
        self.live.state("model_down")
        end = self.clock() + STEP_SECONDS
        while self.clock() < end and not self.control.pc_in_use():
            self._sleep(self.s.poll_seconds)
            if not self._held_back():
                break
        return "unavailable"

    def _held_back(self) -> bool:
        hold = self.store.get(HOLD)
        if hold and not self._goes_on(hold):
            return True
        if hold:
            self.store.set(HOLD, None)
            self._log(f"no longer held for the owner ({hold['why']})")
        return self._provider_waits()

    def _provider_waits(self) -> bool:
        """Whether the time that the provider named is still to come. The owner is told once."""
        until, now = self.store.get(NOT_BEFORE) or 0, self.clock()
        wait = self.store.get(WAIT) or {"since": now, "key": None, "told": False}
        key = cloud.key_mark(self.model.connection)
        if now >= until:
            self._wait_ends()
            return False
        if self.control.take_go_on() or key != (wait["key"] or key):
            self._wait_ends()
            self._log("the owner ended the wait that the provider asked for")
            return False
        if not wait["told"] and now - wait["since"] >= TELL_AFTER:
            wait["told"] = True
            words = TOLD.format(until=_clock(until))
            write_alert(self.s.data_dir, words)
            self.report(words)
        if wait != self.store.get(WAIT):
            self.store.set(WAIT, wait)
        return True

    def _wait_ends(self) -> None:
        for name in (NOT_BEFORE, WAIT):
            if self.store.get(name):
                self.store.set(name, None)

    def _waits_forgotten(self) -> None:
        """Another model is at work now (model_takeup). Call inside a transaction."""
        for name in (HOLD, NOT_BEFORE, WAIT, BROKEN, DECLINES, ASKED_AGAIN):
            if self.store.get(name):
                self.store.set(name, None)

    def _waits_on(self) -> bool:
        """(Outages._unavailable) The provider's time counts there too, and the owner's word."""
        if not self.s.cloud:
            return True
        if self.clock() < (self.store.get(NOT_BEFORE) or 0):
            return self._provider_waits()
        return not self.control.take_go_on()

    def _goes_on(self, hold: dict) -> bool:
        connection = self.model.connection
        if self.control.take_go_on() or cloud.key_mark(connection) != hold["key"]:
            return True
        if wait := AGAIN.get(hold["why"]):
            if self.clock() < hold.get("asked", hold["since"]) + wait:
                return False
            self.store.set(ASKED_AGAIN, hold)
            return True
        if hold["why"] not in (cloud_money.LIMIT, cloud_money.PRICE):
            return False
        return self.model.may_go_on(hold["facts"])

    def _passing(self, problem: ModelUnavailable) -> NeedsOwner | None:
        """A failure that is waited out. Several replies that broke off are the owner's to see."""
        if problem.wait_seconds:
            self.control.take_go_on()
            now, key = self.clock(), cloud.key_mark(self.model.connection)
            self.store.set(NOT_BEFORE, now + problem.wait_seconds)
            self.store.set(WAIT, {"since": now, "key": key, "told": False})
        if not problem.began:
            return None
        broken = self.store.get(BROKEN, 0) + 1
        self.store.set(BROKEN, broken)
        return cloud_failures.owner(cloud_failures.BROKEN) if broken >= MOST_BROKEN else None

    def _declined(self) -> str:
        """Asked once more, then held."""
        if model_takeup.given_up(self, at_once=True):
            return "unavailable"
        declined = self.store.get(DECLINES, 0) + 1
        self.store.set(DECLINES, declined)
        self._log(f"the provider declined a reply ({declined} in a row)")
        if declined >= MOST_DECLINED:
            return self._owner_needed(cloud_failures.owner(cloud_failures.DECLINED))
        return "unavailable"

    def _cloud_answered(self) -> None:
        self.store.set(ASKED_AGAIN, None)
        self.store.set(BROKEN, 0)
        self.store.set(DECLINES, 0)
