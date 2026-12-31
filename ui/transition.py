"""Admission and handover for separate, explicitly managed viewer instances."""

import math
import threading
from contextlib import contextmanager

from harness.life_folder import harness_running

from . import application

MAX_DRAIN = 30.0
STOP_MODEL = "/api/power/stop-model"
_FOLLOWED = ("/api/power/stop", "/api/power/emergency")
STOPS = frozenset((*_FOLLOWED, STOP_MODEL))
PROGRESS = frozenset(path + "-progress" for path in _FOLLOWED)
EMERGENCY = frozenset((_FOLLOWED[1], _FOLLOWED[1] + "-progress"))

_changed = threading.Condition()


def _launched(life):
    """The launch of a run that has started since and works. It lasts as long as the run."""
    started = getattr(life, "_start", None)
    if not started or not harness_running(life.s.lock_path):
        return None
    return started[0] if life.taken_up() else None


def _idle(life, launched=None):
    """A returned HTTP response alone does not mean its command has finished. A run that works goes
    on without its page, once its harness has taken it up (`launched`)."""

    if not life.mode.live:
        return False


    if life.s.world != "none" and application.of(life) is None:
        return False
    if not life._power_lock.acquire(blocking=False):
        return False
    try:
        pending = list(life._emergencies.values())
        for key in ("_start", "_stop"):
            if operation := getattr(life, key, None):
                pending.append(operation)
    finally:
        life._power_lock.release()
    return all(
        task and task[0] is launched is not None or task and task[0].poll() is not None and not getattr(task[0], "uncertain", False)
        for task in pending
    )


class Transition:
    def __init__(self, staged):
        self.state = "staged" if staged else "open"
        self._ordinary = {}
        self._stops = 0
        self._epoch = 0
        self._commands = []
        self._tracking = threading.Lock()
        self._unresolved = None
        self.why = ""

    def track(self, process=None, *but):
        """Retain each launch, even if another tab replaces its progress report. Whether none is
        under way, `but` these."""
        with self._tracking:
            if process is not None:
                self._commands.append(process)
            self._commands = [p for p in self._commands if p.poll() is None]
            return not [p for p in self._commands if not any(p is one for one in but)]

    @contextmanager
    def request(self, handler, post_path=None):
        stop = post_path in STOPS
        ordinary = not stop and post_path not in PROGRESS
        with _changed:
            admitted = self.state == "open" or (
                self.state in {"draining", "uncertain"} and not ordinary
            )
            if admitted and ordinary:
                self._ordinary[handler] = threading.get_ident() if post_path else None
            if admitted and stop:
                self._stops += 1
                self._epoch += 1
                _changed.notify_all()
        try:
            yield admitted
        finally:
            if admitted:
                with _changed:
                    if ordinary:
                        del self._ordinary[handler]
                    if stop:
                        self._stops -= 1
                    _changed.notify_all()

    def _finish(self, other, result):
        if result is None:
            self.state = "uncertain"
            self._unresolved = other
        else:
            self.state, other.state = ("retired", "open") if result else ("open", "staged")
            self._unresolved = None

    def resolve(self, other, committed):
        with _changed:
            if (
                self.state != "uncertain"
                or other is not self._unresolved
                or type(committed) is not bool
            ):
                return False
            self._finish(other, committed)
            return True

    def _drain(self, owner, epoch, timeout):
        with _changed:
            return (
                _changed.wait_for(
                    lambda: len(self._ordinary) == int(owner is not None) or epoch != self._epoch,
                    timeout,
                )
                and epoch == self._epoch
            )

    def _held_back(self, old, new, owner, epoch, timeout) -> str:
        """What keeps the handover from being tried, or nothing."""
        if not self._drain(owner, epoch, timeout):
            return "requests" if epoch == self._epoch else "stop"
        lives = [server.life for server in (old, getattr(old, "beside", None)) if server]
        launched = [_launched(life) for life in lives]
        if any(process and life.hangs() for life, process in zip(lives, launched, strict=True)):
            return "hangs"
        ready = self.track(None, *launched) and new.transition.track()
        if not (ready and all(map(_idle, lives, launched)) and _idle(new.life)):
            return "commands"
        return "stop" if old.closing or new.closing else ""

    def handover(self, old, new, commit, owner, timeout):
        other = new.transition
        self.why = ""
        if not other or not math.isfinite(timeout) or not 0 <= timeout <= MAX_DRAIN:
            return False
        with _changed:
            if self._stops:
                self.why = "stop"
                return False
            if self.state != "open" or other.state != "staged":
                return False
            if owner is not None and self._ordinary.get(owner) != threading.get_ident():
                return False
            self.state, other.state = "draining", "reserved"
            self._epoch += 1
            epoch = self._epoch
        committed = False

        def before_commit():
            nonlocal committed
            with _changed:
                if (
                    self.state == "draining"
                    and epoch == self._epoch
                    and not old.closing
                    and not new.closing
                ):
                    committed = None
                    return True
                return False

        try:
            self.why = self._held_back(old, new, owner, epoch, timeout)
            if not self.why:
                result = commit(old.life, new.life, before_commit)
                if committed is None and type(result) is bool:
                    committed = result
        finally:
            with _changed:
                self._finish(other, committed)
        return committed
