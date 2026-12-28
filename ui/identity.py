"""Which run an open page belongs to, and which page it is.

A page left open can outlive its run: the viewer is changed to another run, or a folder is used
anew. So every answer names the run (RUN_HEADER, NAME_HEADER) and the start of the viewer
(START_HEADER: a page's key is of one start, and the mark says of which files the page was made),
and every request that changes something, is repeated all the time or fetches a picture names the
run its page was loaded with. A request for another run is refused before it does anything.

The run's name here is opaque: a digest of the folder (its path and the file system's own number for
it), then, once the archive has begun, one of its first item. It is the same after a restart of the
viewer or a resume of the run, and another one for a folder made or begun anew.
"""

import hashlib

from .transition import PROGRESS, STOPS

RUN_HEADER = "X-Window-Run"
START_HEADER = "X-Window-Start"
NAME_HEADER = "X-Window-Name"
FIELD = "for_run"
PARAMETER = "run"
READS = frozenset(
    (
        "/api/poll",
        "/api/live",
        "/api/screen",
        "/api/private-export",
        "/api/training",
        "/api/training/download",
        "/api/training/lessons",
        "/api/training/lessons/download",
        "/api/training/lessons/list",
        "/api/automation",
        "/api/automation/checks",
        "/api/machine",
        "/api/peer",
        "/api/peer/talk",
    )
)
PICTURES = "/api/picture/"
FILES = ("/api/files/get/", "/api/files/show/")
ALWAYS = STOPS | PROGRESS

FROM_BEFORE = (
    "This page is from before an update of the viewer. Load it again. Nothing was changed."
)
OTHER_RUN = "This page belongs to another run. Load it again. Nothing was changed."
UNKNOWN = "The run could not be confirmed. Nothing was changed."


def _digest(*parts) -> str:
    return hashlib.sha256("\0".join(map(str, parts)).encode("utf-8")).hexdigest()[:16]


def bound_read(path: str) -> bool:
    return path in READS or path.startswith((PICTURES, *FILES))


class RunIdentity:
    def __init__(self, life):
        self._db = life.db
        self._folder = _digest(life.folder, life.folder.stat().st_ino)
        self._begun: str | None = None

    def value(self) -> str:
        """Only the folder's part until the archive has its first item. Kept from then on."""
        if self._begun is None:
            first = self._db.one("SELECT id, ts FROM items ORDER BY id LIMIT 1")
            if first is None:
                return self._folder
            self._begun = f"{self._folder}-{_digest(first['id'], first['ts'])}"
        return self._begun

    def known(self) -> str:
        """What is in memory already, for the answer to a stop, which waits for no lookup: at least
        the folder's part, which another folder of the same name does not share."""
        return self._begun or self._folder

    def refusal(self, named) -> tuple[int, str] | None:
        """Why a request that names this run (or none) may not go on, as status and words."""
        if type(named) is not str or not named:
            return 409, FROM_BEFORE
        try:
            run = self.value()
        except Exception:
            return 503, UNKNOWN

        if named == run or run.startswith(named + "-"):
            return None
        return 409, OTHER_RUN
