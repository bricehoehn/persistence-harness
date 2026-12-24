"""What the application's viewer shows while no run is open: an empty folder in the place of a run.

The viewer, the registry's one choice and every page of the program need something that is open.
This is it, so nothing of them has to know another state. It has no model, takes no message and is
never started (ui/life.py), it stands in no list (run_selection), and it is made anew each time
before it is shown: nothing in it is anybody's work."""

import shutil
from pathlib import Path

from .fixture_targets import direct
from .life_folder import LIFE_FILE

KEY = "0" * 32
FOLDER = f"run-{KEY}"
NAME = "No run open"
_SETTINGS = b"""# No run is open: this folder only stands in the place of one. It is never started.
lock_settings = true
door = "none"
"""


def is_it(folder: Path) -> bool:
    return folder.name == FOLDER


def make(folder: Path) -> None:
    """Empty again, too: a stop that was pressed with no run open has left its mark there. The
    caller knows that nothing shows it now."""
    if direct(folder, optional=True):
        for each in ("data", "world"):
            if direct(folder / each, optional=True):
                shutil.rmtree(folder / each)
    for each in (folder, folder / "data", folder / "world"):
        each.mkdir(exist_ok=True)
    file = folder / LIFE_FILE
    if not direct(file, optional=True) or file.read_bytes() != _SETTINGS:
        file.write_bytes(_SETTINGS)
