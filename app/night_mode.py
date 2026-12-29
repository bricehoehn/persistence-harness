"""Night mode of an installed copy: a switch in Settings, Application. The rules are those of a copy
that runs from its folder (from-source/night.py). There a program of its own watches; here the
background host does, so that nothing of an old version is left when an update or the uninstaller
wants to go on, and no entry of Windows names a folder that an update takes away."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from collections.abc import Callable
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "from-source"
LOOK_SECONDS = 5.0
AGAIN_SECONDS = 600.0


def rules():
    """from-source/night.py, whose folder no import finds by itself."""
    if (found := sys.modules.get("night")) is not None:
        return found
    spec = importlib.util.spec_from_file_location("night", FOLDER / "night.py")
    made = importlib.util.module_from_spec(spec)
    sys.modules["night"] = made
    try:
        spec.loader.exec_module(made)
    except BaseException:
        del sys.modules["night"]
        raise
    return made


def hours(data: Path) -> str:
    night = rules()
    try:
        given = night.DEFAULTS | night.read_json(data / "night.json")
        return f"{night.clock_time(given['start']):%H:%M} to {night.clock_time(given['stop']):%H:%M}"
    except (OSError, ValueError, KeyError, AttributeError):
        return "off, because night.json cannot be read"


class NightMode:
    """wanted(): the switch. say(words): the host's log."""

    def __init__(self, data: Path, wanted: Callable[[], bool], say: Callable[[str], None]):
        self.data, self.wanted, self.say = data, wanted, say
        self.pause = threading.Event().wait

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _left_over(self) -> bool:
        """A run that night mode started and has not stopped yet, or a card it has to give back."""
        try:
            memory = json.loads((self.data / "night" / "memory.json").read_text("utf-8"))
            return bool(memory.get("ours") or memory.get("held"))
        except (OSError, ValueError, AttributeError):
            return False

    def _run(self) -> None:
        while True:
            self.pause(LOOK_SECONDS)
            if self.wanted() or self._left_over():
                self.once()

    def once(self) -> None:
        try:
            night = rules()
            night.hw.data_folder = lambda: self.data

            class Here(night.Program):
                def ensure(self) -> None:
                    """This very program is it. When it ends, no other one is started for the night."""

            code = night.watch(wanted=self.wanted, pause=self.pause, program=Here(self.data))
        except Exception as error:
            self.say(f"night mode: {type(error).__name__}: {error}")
            code = 1
        if code:
            self.pause(AGAIN_SECONDS)
