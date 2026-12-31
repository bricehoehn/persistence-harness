"""Where the copies of the application's runs go, on the owner's page at this PC: seen for every
run, chosen for new ones, changed for a stopped one, and a lost run brought back from a copy.
Every other window learns only which drive it is (ui/storage.py), never a path."""

import re
from pathlib import Path

from harness import backup, backup_places, backup_return
from harness.life_folder import LifeError, end_mark, life_settings
from harness.owner_checkpoints import NAME_LIMIT, _held
from harness.run_draft import DraftError
from harness.run_selection import SelectionError
from vm import private

from .runs import member_names

ROUTE = "/api/app/backups"
RUN_ROUTE = ROUTE + "/run"
RETURN_ROUTE = ROUTE + "/return"
WRITES = (ROUTE, RUN_ROUTE, RETURN_ROUTE)
READS = (ROUTE,)
BODY_LIMIT = 4096
_ENTRIES = 2000
_LOCKS = ("harness.lock", "control/supervising.lock", "control/window.lock")



_QUOTES = re.compile("['\u2018\u2019\u201a\u201b]")


class CopiesRefused(ValueError):
    """Nothing was changed. The words are the owner's."""


def works(folder: Path) -> bool:
    return any(_held(folder / "data" / name) for name in _LOCKS)


def where(s) -> dict:
    """For every window: the drive the copies of this run go to, and what is wrong with it."""
    own = {"drive": s.backups_path.drive, "same_drive": None, "problem": "", "open": False}
    try:
        placed, problem = backup.given(s)
    except backup_places.PlaceUnknown as error:
        return own | {"problem": str(error)}
    if placed is None:
        return own | {"same_drive": backup_places.same_drive(s.backups_path, s.data_dir)}
    return {
        "drive": placed.folder.drive,
        "same_drive": backup_places.same_drive(placed.folder, s.data_dir),
        "problem": problem,
        "open": backup_places.can_close(placed.folder) is False,
    }


def _locked(folder: Path) -> dict:
    """The line that opens this one folder to the account that looks at the page now. For
    PowerShell as administrator."""
    path = _QUOTES.sub(r"\g<0>\g<0>", str(folder))
    return {
        "folder": str(folder),
        "line": f"icacls '{path}' /grant '*{private.current_user()}:(OI)(CI)F' /T",
    }


class Copies:
    """`folders`: every registered run by its id, with its name and its folder. `branches`: where a
    run made from a copy goes. `apart`: the application's own folders. `profiles`: the settings of
    each model in the list, as it is now."""

    def __init__(self, registry, branches: Path, apart: tuple[Path, ...], profiles, machine=None):
        self._registry = registry
        self._branches = branches
        self._apart = apart
        self._profiles = profiles
        self._machine = machine

    def look(self) -> dict:
        new = backup_places.for_new()
        folders = self._registry.folders()
        models = {}
        for pair in self._registry.pairs():
            models |= zip((pair.first, pair.second), member_names(pair), strict=True)
        return {
            "new_runs": str(new or ""),
            "problems": backup_places.problems(str(new), apart=self._apart) if new else [],
            "same_drive": bool(new and backup_places.same_drive(new, self._branches)),
            "open": bool(new and backup_places.can_close(new) is False),
            "runs": [
                self._run(key, name, folder) | ({"model": models[key]} if key in models else {})
                for key, (name, folder) in folders.items()
            ],
            "locked": [_locked(one) for one in backup_return.locked(backup_return.parents())],
            "lost": [
                {"key": one.key, "name": one.name, "newest": one.newest, "machine": one.machine}
                for one in backup_return.lost(backup_return.parents())
            ],
        }

    @staticmethod
    def _run(key: str, name: str, folder: Path) -> dict:
        row = {"run_id": key, "name": name}
        try:
            s = life_settings(folder, reach=False)
        except (LifeError, OSError, ValueError):
            return row | {"unread": True}
        placed, _ = backup.given(s)
        state = backup.read_state(s)
        return row | {
            **where(s),
            "folder": str(s.backups_path),
            "given": placed is not None,
            "made_ts": (state.get("last_good") or {}).get("ts"),
            "failing": str((state.get("failing") or {}).get("why") or ""),
            "earlier": list(placed.earlier) if placed else [],
            "working": works(folder),
            "fixed": s.backup_dir is not None,
            "machine": s.world == "vm",
            "ended": end_mark(s) is not None,
        }

    def choose(self, body: dict) -> dict:
        """The folder for runs made from now on. Empty: each in its own folder. On a drive that
        cannot close it to others nothing is saved without the owner's yes to exactly that."""
        folder, yes = body.get("folder"), body.get("open") is True
        if body.keys() - {"open"} != {"folder"} or type(folder) is not str:
            raise CopiesRefused("Unexpected fields.")
        folder = folder.strip().rstrip("\\")
        if folder and (wrong := backup_places.problems(folder, apart=self._apart)):
            raise CopiesRefused(" ".join(wrong))
        if folder and not yes and backup_places.can_close(Path(folder)) is False:
            return {**self.look(), "ask": f"{backup_places.OPEN} Use this folder anyway?"}
        backup_places.set_for_new(Path(folder) if folder else None)
        return self.look()

    def move(self, body: dict) -> dict:
        """The next copies of this stopped run go where new runs' go. Those made stay."""
        folders = self._registry.folders()
        key = body.get("run_id")
        if body.keys() != {"run_id"} or type(key) is not str or key not in folders:
            raise CopiesRefused("This run is not one of the runs here.")
        name, folder = folders[key]
        new = backup_places.for_new()
        if new is None:
            raise CopiesRefused("Choose a folder for new runs first.")
        if wrong := backup_places.problems(str(new), apart=self._apart):
            raise CopiesRefused(" ".join(wrong))
        if works(folder):
            raise CopiesRefused("This run is working. Stop it first.")
        s = life_settings(folder, reach=False)
        if s.backup_dir is not None:
            raise CopiesRefused("The settings of this run say where its copies go.")
        placed, problem = backup.given(s)
        if placed and placed.folder.parent == new and not problem:
            raise CopiesRefused("The copies of this run go there already.")
        backup_places.give(folder, name, moving=True)
        return self.look()

    def bring_back(self, body: dict, authorize) -> dict:
        """A new run in the list from the copies of one whose folder is lost. Not started."""
        rows = {one.key: one for one in backup_return.lost(backup_return.parents())}
        if body.keys() != {"key"} or type(body["key"]) is not str or body["key"] not in rows:
            raise CopiesRefused("These copies are not there any more.")
        run = rows[body["key"]]
        try:
            profiles = self._profiles()
        except DraftError:
            raise CopiesRefused(
                "The list of models on this PC could not be read, so it is not known what this run "
                "may work with. Nothing was made."
            ) from None
        made = backup_return.bring_back(
            run, self._branches, profiles=profiles, authorize=authorize, machine=self._machine
        )
        name = f"{run.name} from {made.day}"[:NAME_LIMIT]
        try:
            self._registry.register_published(
                self._branches, made.run_id, name, kind="branch", approved_first=made.approved
            )
        except SelectionError:
            raise CopiesRefused(
                "The run was made, but it could not be put into the list of runs."
            ) from None
        said = {
            "run_id": made.run_id,
            "name": name,
            "day": made.day,
            "left_out": made.left_out,
            "internet": made.internet,
        }
        return {**self.look(), "made": said}
