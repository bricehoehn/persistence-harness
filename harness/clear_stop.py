"""The owner clears a stop that the harness made of itself. One function writes it (`record`), used by
`python -m harness.run --life <folder> --clear-alert` before it runs, and by the page's "Allow this run
to start again" (`clear`), which starts nothing. No stop goes through here."""
from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Callable, Optional

from . import stop_records as SR
from .config import Settings
from .control import AlertSnapshot, clear_alerts
from .store import Store


class Refused(Exception):
    """Why nothing was changed, in words for the owner."""


def record(s: Settings, store: Store, note: Callable[..., None], alerts: Optional[AlertSnapshot],
           drop: Callable[..., None] = clear_alerts) -> None:
    """Recorded in the archive (`note` appends what the harness says). Only the warnings captured
    before are candidates for removal from ALERT.txt (control.clear_alerts). The counts that led to
    the stop start again."""
    with store.tx():
        fact = store.get("stopped_fact")
        note(*SR.record(SR.SELF, SR.CLEARED_PHASE, reasons=s.stop_reasons,
                        with_reason=SR.CLEARED_WITH_REASON.format(fact=fact), plain=SR.CLEARED,
                        reason=fact))
        store.set("stopped", None)
        store.set("stopped_fact", None)
        store.set("guard_reset_streak", 0)
        store.set("rejected_streak", 0)
    drop(s.data_dir, alerts)


def _whole(path: Path) -> None:
    """A damaged archive is a reason that still holds."""
    try:
        with contextlib.closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            good = db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.Error:
        good = False
    if not good:
        raise Refused("The archive of this run is damaged or cannot be read, so the run stays "
                      "stopped. A checkpoint or a backup from before can be used instead.")


def clear(folder: Path) -> str:
    """Allow a run that the harness stopped to start again; starts nothing. The reason it was
    stopped for. Raises Refused, with nothing changed, while the run or a stop of it works, under an
    emergency stop, or while what stops it still holds."""

    from . import startwindow
    from .archive import HARNESS, SYSTEM, Archive
    from .control import Control, alert_snapshot, owner_log
    from .life_folder import LifeBusy, LifeLock, refused_because_ended, target_settings
    from .power import VmPaths
    from .startguard import start_refused
    try:
        s = target_settings(folder, for_start=True)
        refused = start_refused(folder, rights=s.world == "vm") or refused_because_ended(s, folder)
        if refused:
            raise Refused(refused[0].upper() + refused[1:])
        if not s.db_path.is_file():
            raise Refused("This run has no archive yet, so nothing stopped it.")
        _whole(s.db_path)

        with LifeLock(s.lock_path, wait=0):
            if Control(s.control_dir).emergency():
                raise Refused("An emergency stop is in force. Start ends it; nothing was changed.")
            if startwindow.stopping(VmPaths.for_life(s)) is not None:
                raise Refused("A stop of this run is still under way. Try again once it has ended.")
            store = Store(s.db_path)
            try:
                stopped = store.get("stopped")
                if not stopped:
                    raise Refused("The harness has not stopped this run.")
                archive = Archive(store)
                record(s, store, lambda text, meta=None: archive.append(
                    SYSTEM, HARNESS, text, context_no=store.get("context_no"), searchable=False, meta=meta),
                    alert_snapshot(s.data_dir))
            finally:
                store.close()
            owner_log(s.owner_log_path, "stop_cleared", reason=stopped)
    except LifeBusy:
        raise Refused("This run is working. Stop it first.") from None
    except (OSError, ValueError, sqlite3.Error) as error:
        raise Refused(f"Nothing was changed: {error}") from None
    return stopped
