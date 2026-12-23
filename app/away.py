"""A stop from the owner while the page server is away: it is being opened, it cannot be opened, or
it died, perhaps because a run is damaged. The run at work goes on without it, and so the host asks
for the stop itself, with the same commands as the page server."""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ui.life import EMERGENCY_OUTPUT, Life, start_runner

STOP, EMERGENCY = "/api/power/stop", "/api/power/emergency"
FOLLOWED = {f"{path}-progress": path for path in (STOP, EMERGENCY)}
KEPT_SECONDS = 120.0
NOTHING = "No run of this program was found at work."
FAILED = (
    "The run in the folder {} could not be asked to stop. Use Emergency stop if it still works."
)
NOT_ASKED = "The emergency stop could not be started from here. Use Emergency stop at the PC."


class Away:
    """to_stop(machine): the folders of the runs an ordinary stop has to ask. any_run(): folders for
    an emergency stop, which goes to all runs of the PC whichever it is started for."""

    def __init__(
        self,
        to_stop: Callable[[bool], list[Path]],
        any_run: Callable[[], list[Path]],
        life: Callable[[Path], Life],
    ):
        self._stop = _Stop(to_stop, life)
        self._emergency = _Emergency(any_run)

    def ask(self, path: str, machine: bool) -> dict | None:
        """The answer to a stop, or to a question how it goes on. None: not one of ours."""
        if path in FOLLOWED:
            return self.said(path)
        if path == EMERGENCY:
            return self._emergency.ask()
        return self._stop.ask(machine) if path == STOP else None

    def said(self, path: str) -> dict | None:
        """How a stop asked here goes on: the page server, once it is back, knows of none."""
        if (stop := FOLLOWED.get(path)) is None:
            return None
        return self._emergency.said() if stop == EMERGENCY else self._stop.said()

    def forget(self, path: str) -> None:
        """A later stop of this kind was asked for elsewhere."""
        if path == STOP:
            self._stop.forget()
        elif path == EMERGENCY:
            self._emergency.forget()

    def close(self) -> None:
        self._stop.forget()


class _Stop:
    def __init__(self, to_stop, life):
        self._to_stop, self._life = to_stop, life
        self._guard = threading.Lock()
        self._lives: list[Life] = []
        self._failed: list[str] = []
        self._machine = False
        self._over: tuple[float, dict] | None = None

    def ask(self, machine: bool) -> dict:
        with self._guard:
            now = self._now()

            if now is None or now["done"] or (machine and not self._machine):
                self._let_go()
                self._machine = machine
                for folder in self._to_stop(machine):
                    self._ask_one(folder, machine)
            return self._now() or {"done": True, "ok": False, "lines": [NOTHING]}

    def _ask_one(self, folder: Path, machine: bool) -> None:
        """One run that cannot be opened never keeps the others from being asked."""
        life = None
        try:
            life = self._life(folder)
            life.power_stop(machine, 0)
            self._lives.append(life)
        except Exception:
            self._failed.append(FAILED.format(folder.name))
            if life is not None:
                life.close()

    def said(self) -> dict | None:
        with self._guard:
            return self._now()

    def _now(self) -> dict | None:
        if self._over is not None:
            then, said = self._over
            return said if time.monotonic() - then < KEPT_SECONDS else None
        if not self._lives and not self._failed:
            return None
        each = [life.power_stop_progress() for life in self._lives]
        now = {
            "done": all(said["done"] for said in each),
            "ok": not self._failed and all(said["ok"] for said in each),
            "lines": [*self._failed, *(line for said in each for line in said["lines"])],
        }
        if self._lives:
            now["run"] = self._lives[0].name
        if now["done"]:
            self._let_go()
            self._over = time.monotonic(), now
        return now

    def forget(self) -> None:
        with self._guard:
            self._let_go()

    def _let_go(self) -> None:
        for life in self._lives:
            life.close()
        self._lives, self._failed, self._over = [], [], None


class _Emergency:
    """Looks at no run and waits for no other stop; every press starts one. No archive or setting
    is opened: the folder's name is all that the emergency stop is given."""

    def __init__(self, any_run):
        self._any_run = any_run
        self._going: list[tuple] = []
        self._pressed = 0.0
        self._guard = threading.Lock()

    def ask(self) -> dict:
        self._pressed = time.monotonic()
        for folder in self._any_run():
            output = folder / "data" / f"{secrets.token_hex(12)}-{EMERGENCY_OUTPUT}"
            try:
                running = start_runner(folder, output)
            except Exception:
                continue
            with self._guard:
                self._going = [*self._going, running]
            try:
                threading.Thread(target=running[0].watch, daemon=True).start()
            except RuntimeError:
                running[0].watch()
            break
        return self.said() or {"done": True, "ok": False, "lines": [NOT_ASKED]}

    def said(self) -> dict | None:
        if not (going := self._going):
            return None
        each = [Life._show_progress(running, "emergency stop") for running in going]
        done = all(said["done"] for said in each)
        if done and time.monotonic() - self._pressed > KEPT_SECONDS * 5:
            self._going = []
            return None
        return {
            "done": done,
            "ok": all(said["ok"] for said in each),
            "lines": [line for said in each for line in said["lines"]],
        }

    def forget(self) -> None:
        self._going = []
