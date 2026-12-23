"""What a run takes on the disk, its daily backups, and a check of the newest one.

Sizes come from the measurements the harness keeps anyway (harness/growth.py) and from the
checkpoints' own records: no folder is walked for the page. No answer holds a path.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

from harness import backup, growth
from harness.life_folder import LifeBusy, LifeLock

from . import application, copies
from .life import Life

ROUTE = "/api/storage"
BACKUPS_ROUTE = "/api/backups"
READS = (ROUTE, BACKUPS_ROUTE)
VERIFY_ROUTE = BACKUPS_ROUTE + "/verify"
CHECK_SECONDS = 900


CHECKS_FILE = "backup-checks.json"
FOLDER_ENTRIES = 2000
_OUTCOMES = ("passed", "failed", "unchecked")


def _measured(data_dir: Path, now: float) -> dict | None:
    points = [p for p in growth.history(data_dir) if type(p.get("ts")) in (int, float)]
    if not points:
        return None
    last, found = points[-1], growth.projection(points)
    rates = found["rate"] if found else {}
    return {
        "ts": last["ts"],
        "old": not 0 <= now - last["ts"] <= growth.FRESH_SECONDS,
        "rate_seconds": found["span"] if found else None,
        "parts": [
            {
                "name": name,
                "bytes": size,
                "partial": name in last.get("partial", ()),
                "per_day": rates.get(name),
            }
            for name, size in last["bytes"].items()
        ],
        "days": found["days"] if found else {},
        "volumes": sorted(set(last.get("volumes", {}).values())),
    }


def _disks(data_dir: Path, measured: dict | None) -> list[dict]:
    """Free space now, for the run's disk and any other drive its parts are on."""
    own = growth.volume_of(data_dir)
    places = {own: data_dir}
    for volume in measured["volumes"] if measured else ():
        if re.fullmatch("[A-Z]:", volume):
            places.setdefault(volume, Path(volume + "/"))
    out = []
    for volume, place in places.items():
        try:
            usage = shutil.disk_usage(place)
        except OSError:
            continue
        drive = volume if re.fullmatch("[A-Z]:", volume) else None
        days = measured["days"].get(volume) if measured else None
        out.append(
            {
                "drive": drive,
                "own": volume == own,
                "free": usage.free,
                "total": usage.total,
                "days": days,
            }
        )
    return out


def overview(life: Life, checkpoints) -> dict:
    """`checkpoints`: the owner's checkpoint service, or None where this window has none."""
    data = life.s.data_dir
    measured = _measured(data, time.time())
    out = {"disks": _disks(data, measured), "checkpoints": None, "measured": None}
    if measured:
        out["measured"] = {k: v for k, v in measured.items() if k not in ("days", "volumes")}
    if checkpoints is not None:
        out["checkpoints"] = checkpoints.total()
    return out


def _places(s) -> tuple[Path, Path]:
    """Where the last check is kept, and where it was kept before."""
    return s.mail_in_dir.parent / CHECKS_FILE, s.data_dir / CHECKS_FILE


def _saved_check(path: Path) -> dict | None:
    try:
        with path.open("rb") as source:
            found = json.loads(source.read(64 * 1024))
        if found["outcome"] in _OUTCOMES and type(found["ts"]) is float:
            return found
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


def _copies(s, check: dict | None) -> dict:
    """The kept copies, and the last check when it was of the newest one as it is now."""
    copies, partial = backup.kept_copies(s.backups_path, FOLDER_ENTRIES)
    out = {"kept": len(copies), "partial": partial, "newest": None}
    if copies and not partial:
        key, db = copies[0]
        info = db.stat()
        out["oldest_day"] = copies[-1][0][:10]
        out["newest"] = {"key": key, "ts": info.st_mtime, "bytes": info.st_size}
        if check:
            out["check"] = {
                "ts": check["ts"],
                "outcome": check["outcome"],
                "problems": [str(name) for name in check.get("problems", ())][:20],
                "of_newest": check.get("copy") == (backup.files_seen(db) or "not known"),
            }
    return out


def last_check(life: Life, check: "BackupCheck") -> dict | None:
    """The newest of what this window and the run's data folder know."""
    found = filter(None, (check.last, *map(_saved_check, _places(life.s))))
    return max(found, key=lambda c: c["ts"], default=None)


def backups(life: Life, check: "BackupCheck", *, can_check: bool) -> dict:
    s, now = life.s, time.time()
    state = backup.read_state(s)
    try:
        found = _copies(s, last_check(life, check))
    except FileNotFoundError:
        found = {"kept": 0, "partial": False, "newest": None}
    except (OSError, ValueError):
        found = {"kept": None, "partial": True, "newest": None}
    good = state.get("last_good") or {}
    if application.of(life):
        found["where"] = copies.where(s)
    return {
        **found,
        "made_ts": good.get("ts"),
        "memory": "memory" in good if good else None,
        "bookmarks": good.get("marks"),
        "failing_ts": (state.get("failing") or {}).get("ts"),
        "memory_failing": bool(state.get("memory_failing")),
        "bookmarks_failing": bool(state.get("marks_failing")),
        "overdue": backup.overdue(s, state, now),
        "every_hours": s.backup_every_hours,
        "rule": {
            "daily": backup.KEEP_DAILY,
            "weekly": backup.KEEP_WEEKLY,
            "monthly": backup.KEEP_MONTHLY,
        },
        "can_check": can_check,
        "before_start": life.db.waiting,
        "checking_since": check.since,
    }


class BackupCheck:
    """One check at a time, asked for by the owner, on a private copy in the PC's temporary
    folder. The backup and the run's archive are only read."""

    def __init__(self, life: Life):
        self._life = life
        self._guard = threading.Lock()
        self.since = None
        self.last = None

    def carry_over(self) -> None:
        """Move a check from where it was kept before. The newer of two stays."""
        path, before = _places(self._life.s)
        if self._life.db.waiting:
            return
        with suppress(OSError, LifeBusy):
            before.with_suffix(".tmp").unlink(missing_ok=True)
            if not before.is_file():
                return
            self._move(path, before)

    def _move(self, path: Path, before: Path) -> None:
        with self._writing(self._life.s):
            kept, old = _saved_check(path), _saved_check(before)
            if kept and not (old and old["ts"] > kept["ts"]):
                before.unlink()
            else:
                path.parent.mkdir(exist_ok=True)
                os.replace(before, path)

    def start(self) -> bool:
        """False when one is under way already, also one asked for on another device, and before
        the run's first start: there is no backup yet, and its file would block that start."""
        if self._life.db.waiting:
            return False
        with self._guard:
            if self.since is not None:
                return False
            self.since = time.time()
        threading.Thread(target=self._run, name="backup-check", daemon=True).start()
        return True

    def _run(self) -> None:
        s, copy = self._life.s, None
        try:
            checked = self._examine(s)
            outcome, problems, copy = checked.outcome, checked.problems, checked.seen
        except LifeBusy:
            outcome, problems = "unchecked", ("another check was under way",)
        except Exception:
            outcome, problems = "unchecked", ()
        try:
            self._record(s, outcome, problems, copy)
        finally:
            self.since = None

    @staticmethod
    def _room(s) -> Path:
        """This run's own folder in the PC's temporary folder."""
        key = hashlib.sha256(os.fsencode(os.path.normcase(s.data_dir.resolve()))).hexdigest()
        root = Path(tempfile.gettempdir()).resolve() / f"backup-checks-{key[:16]}"
        root.mkdir(exist_ok=True)
        return root

    def _writing(self, s) -> LifeLock:
        """One viewer at a time, so that a check just made is never replaced by an older one."""
        return LifeLock(self._room(s) / "record.lock", wait=1)

    def _examine(self, s) -> backup.Checked:
        root = self._room(s)
        until = time.monotonic() + CHECK_SECONDS
        with LifeLock(root / "check.lock", wait=0):

            for left in root.glob("backup-check-*"):
                if not (left.is_symlink() or left.is_junction()):
                    shutil.rmtree(left, ignore_errors=True)
            return backup.examine(s, root, late=lambda: time.monotonic() > until)

    def _record(self, s, outcome: str, problems: tuple, copy: str | None) -> None:
        self.last = value = {
            "ts": time.time(),
            "outcome": outcome,
            "problems": problems,
            "copy": copy,
        }
        if self._life.db.waiting:
            return
        path = _places(s)[0]
        new = path.with_suffix(".tmp")
        with suppress(OSError, LifeBusy), self._writing(s):
            path.parent.mkdir(exist_ok=True)
            new.write_text(json.dumps(value), encoding="utf-8")
            os.replace(new, path)
