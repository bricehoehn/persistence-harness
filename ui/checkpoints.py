"""Private, named checkpoint requests for one explicitly bound owner window."""

import re
import secrets
import threading
import time
from dataclasses import asdict
from pathlib import Path

from harness.machine_checkpoint import MachineCheckpoint
from harness.owner_checkpoints import (
    CheckpointConflict,
    CheckpointError,
    CheckpointUnavailable,
    OwnerCheckpoints,
    PublishedBranchError,
    PublishedCheckpointError,
    RemovalUnfinished,
    SavedCheckpoint,
)

from . import application
from .life import Life

ROUTE = "/api/checkpoints"
BRANCH_ROUTE = ROUTE + "/branch"
RESTORE_ROUTE = ROUTE + "/restore"
RENAME_ROUTE = ROUTE + "/rename"
DELETE_ROUTE = ROUTE + "/delete"
SCHEDULE_ROUTE = ROUTE + "/schedule"
CHANGES = (RENAME_ROUTE, DELETE_ROUTE, SCHEDULE_ROUTE)
BODY_LIMIT = 2048
PAGE_SIZE = 25
LOOK_SECONDS = 600
RETRY_SECONDS = 6 * 3600


class Schedule:
    """Saves by the owner's schedule while this viewer is open and the run is stopped anyway.
    There is no thread until a schedule is on."""

    def __init__(self, service: OwnerCheckpoints):
        self._service = service
        self._serving = None
        self._closing = threading.Event()
        self._thread = None
        self._not_before = 0.0
        self.last = None

    def serve(self, serving) -> None:
        """`serving()`: whether the window is open and its run is still the one shown."""
        self._serving = serving
        self.start()

    def start(self) -> None:
        if self._serving and self._thread is None and self._service.plan().every_days:
            self._thread = threading.Thread(target=self._run, name="checkpoints", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._closing.wait(LOOK_SECONDS):
            self.look(time.time())

    def look(self, now: float) -> None:
        if now < self._not_before or not self._serving or self._serving() is not True:
            return
        try:
            saved = self._service.save_due(now) is not None
        except CheckpointConflict:
            return
        except Exception:
            self._not_before = now + RETRY_SECONDS
            self.last = {"ts": now, "saved": False}
        else:
            if saved:
                self.last = {"ts": now, "saved": True}

    def close(self) -> None:
        """A save under way is finished first, like the last answers of a closing viewer."""
        self._closing.set()
        if self._thread is not None:
            self._thread.join()


class CheckpointView:
    """Rebinding the window, even to the same run, invalidates old submissions."""

    def __init__(
        self,
        life: Life,
        directory: Path,
        backend,
        branch_directory: Path | None,
        *,
        snapshot: MachineCheckpoint | None,
    ):
        folder, world = life.folder, life.s.world
        if world == "vm":


            missing = snapshot is None and application.of(life) is not None
            if branch_directory is not None or not (
                missing
                or type(snapshot) is MachineCheckpoint
                and snapshot.is_bound_to(folder) is True
            ):
                raise CheckpointUnavailable("A matching machine registration is required.")
        elif world != "none" or snapshot is not None:
            raise CheckpointUnavailable("Unsupported checkpoint configuration.")
        self.folder = folder
        self.branch_directory = branch_directory
        self._service = OwnerCheckpoints(
            folder, directory, backend=backend, branch_directory=branch_directory, snapshot=snapshot
        )
        if self._service.world != world:
            raise CheckpointUnavailable("The run profile changed.")
        self.world = world
        self._run_id = secrets.token_hex(16)
        self.schedule = Schedule(self._service)

    def of_application(self, profiles) -> None:
        self._service.of_application(profiles)

    def settings_saved(self, raw: bytes) -> None:
        self._service.settings_saved(raw)

    def enable_siblings(self, directory: Path) -> None:
        self._service.enable_siblings(directory)
        self.branch_directory = directory

    def page(self, query: dict[str, list[str]]) -> dict:
        if query and (query.keys() != {"before"} or len(query["before"]) != 1):
            raise CheckpointError("Invalid checkpoint page.")
        rows = self._service.list_checkpoints(
            before=query["before"][0] if query else None, limit=PAGE_SIZE + 1
        )
        status = self._service.status()
        page = {
            "checkpoints": [asdict(row) for row in rows[:PAGE_SIZE]],
            "next_before": rows[PAGE_SIZE - 1].checkpoint_id if len(rows) > PAGE_SIZE else None,
            "run_id": self._run_id,
            "status": status,
            "save_available": status == "ready",
        }
        if self.branch_directory is not None:
            page["branch_enabled"] = True
            page["branch_available"] = status == "ready" and self._service.branch_available()
        page["details"] = {
            row["checkpoint_id"]: self._service.about(row["checkpoint_id"])
            for row in page["checkpoints"]
        }
        if not query:
            page["unfinished"] = self._service.unfinished()[:PAGE_SIZE]
            page["schedule"] = self._schedule()
        return page

    def _schedule(self) -> dict:
        over = self._service.over(PAGE_SIZE)
        return {
            **asdict(self._service.plan()),
            "last": self.schedule.last,
            "over": [
                {
                    "checkpoint_id": row.checkpoint_id,
                    "name": row.name,
                    "bytes": self._service.about(row.checkpoint_id).get("bytes"),
                }
                for row in over
            ],
        }

    def change(self, route: str, body: dict, *, needed) -> dict:
        """`needed(id)`: whether another run needs that checkpoint. Only False lets it go."""
        fields = {
            RENAME_ROUTE: {"checkpoint_id", "name", "new_name"},
            DELETE_ROUTE: {"checkpoint_id", "name", "bytes", "confirm"},
            SCHEDULE_ROUTE: {"every_days", "keep", "revision"},
        }[route]
        if body.keys() != fields | {"run_id"}:
            raise CheckpointError("Invalid checkpoint fields.")
        if body["run_id"] != self._run_id:
            raise CheckpointConflict("The checkpoint selection changed.")
        if route == RENAME_ROUTE:
            row = self._service.rename(body["checkpoint_id"], body["name"], body["new_name"])
            return asdict(row)
        if route == SCHEDULE_ROUTE:
            self._service.set_plan(body["every_days"], body["keep"], body["revision"])
            self.schedule.start()
            return self._schedule()
        if body["confirm"] is not True:
            raise CheckpointError("Invalid checkpoint fields.")
        key, unfinished = body["checkpoint_id"], False
        try:
            self._service.remove(key, body["name"], body["bytes"], needed=needed)
        except RemovalUnfinished:
            unfinished = True
        return {"deleted": key, "unfinished": unfinished}

    def submit(self, body: dict, *, branch: bool, authorize=None) -> dict:
        fields = {"run_id", "checkpoint_id", "confirm"} if branch else {"name", "run_id"}
        if body.keys() != fields or (branch and body["confirm"] is not True):
            raise CheckpointError("Invalid checkpoint fields.")
        if body["run_id"] != self._run_id:
            raise CheckpointConflict("The checkpoint selection changed.")
        if not branch:
            try:
                return asdict(self._service.save(body["name"]))
            except PublishedCheckpointError as error:
                if type(error.checkpoint) is not SavedCheckpoint:
                    raise
                return {
                    **asdict(error.checkpoint),
                    "warning": "The checkpoint was saved, but finalization failed.",
                }
        result = {}
        try:
            if authorize is None:
                key = self._service.branch(body["checkpoint_id"])
            else:
                key = self._service.branch(body["checkpoint_id"], authorize=authorize)
        except PublishedBranchError as error:
            key = error.branch_id
            result["warning"] = "The branch was created, but finalization failed."
        if authorize is not None:

            self._run_id = secrets.token_hex(16)
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise CheckpointUnavailable("Branch creation could not be confirmed.")
        return {"branch_id": key, **result}
