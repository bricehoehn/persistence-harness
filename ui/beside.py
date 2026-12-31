"""The other one of two connected runs, answered for on the page of the open one.

A pair (harness/run_selection.py) is shown on one page. The open run has its listener as always. The
other one has all that a listener has for its run, but no port and no thread: a request reaches it
only through the open run's listener, after every check that listener makes, and only when it names
this run (`run`, ui/server.py). It is never the run that is open, so nothing that chooses, copies or
moves runs works on it.
"""

from . import (
    application,
    automation,
    bookmarks,
    checkpoints,
    identity,
    machine,
    statistics,
    storage,
)
from .server import (
    ALLOW_ROUTE,
    APPROVAL_ROUTE,
    EXPORT_ROUTE,
    GET_ROUTES,
    HOST,
    OBSERVATION_ROUTE,
    POST_ROUTES,
    WindowServer,
)

# What is about one run. Everything else is about the program or the list of runs and is asked
# without naming the other one.
OF_ONE_RUN = frozenset(
    (
        *GET_ROUTES,
        *POST_ROUTES,
        *identity.READS,
        *storage.READS,
        storage.VERIFY_ROUTE,
        *bookmarks.READS,
        *bookmarks.WRITES,
        *automation.READS,
        *automation.WRITES,
        checkpoints.ROUTE,
        *checkpoints.CHANGES,
        machine.ROUTE,
        statistics.ROUTE,
        application.OFF,
        application.OFF_PROGRESS,
        OBSERVATION_ROUTE,
        ALLOW_ROUTE,
        APPROVAL_ROUTE,
        EXPORT_ROUTE,
    )
)

_SHARED = (
    "port",
    "origin",
    "cookie_name",
    "token",
    "access",
    "look_key",
    "opened_ts",
    "transition",
    "finished",
    "_start",
    "_observation",
)


def about_one_run(path: str) -> bool:
    return path in OF_ONE_RUN or path.startswith((identity.PICTURES, *identity.FILES))


class Beside(WindowServer):
    """Made by the host of the open run's listener (ui/managed.py), and ended with it."""

    _ended = False

    def __init__(self, life, opened: WindowServer, run_id: str):
        super().__init__(life, port=0, handover="staged")
        self.opened, self.run_id = opened, run_id
        for name in _SHARED:
            setattr(self, name, getattr(opened, name))
        life._track_command = opened.transition.track

    @property
    def shown(self) -> WindowServer:
        return self.opened

    @property
    def closing(self) -> bool:
        return self._ended or self.opened.closing

    @closing.setter
    def closing(self, value: bool) -> None:
        self._ended = value

    def server_bind(self) -> None:
        self.server_address = (HOST, 0)

    def server_activate(self) -> None:
        pass
