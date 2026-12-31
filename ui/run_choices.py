"""Authenticated local run selection, only on direct owner listeners without a proxy."""

import hashlib
import hmac
import re
import secrets
import threading
from contextlib import suppress
from pathlib import Path
from time import monotonic

from harness.life_folder import LIFE_FILE
from harness.owner_checkpoints import (
    CheckpointConflict,
    CheckpointError,
    CheckpointIncompatible,
    CheckpointNotHere,
    CheckpointUnavailable,
)
from harness.run_draft import NAME_LIMIT
from harness.run_selection import (
    DiscardTo,
    RunChanged,
    SelectionConflict,
    SelectionError,
    SelectionIncompatible,
    SelectionUnavailable,
)

from . import application

ROUTE = "/api/run-choices"
METADATA = "/api/run-metadata"
COPY = "/api/run-copy"
TRASH = "/api/run-trash"
PAGE_SIZE = 25
ENTRY_SECONDS = 30
_FORWARDED = ("forwarded", "x-forwarded-", "via", "x-real-ip", "tailscale-")


class SwitchRefused(SelectionConflict):
    """Its words are fixed sentences for the page: what the switch was doing when it was refused."""


def _direct(request, site: str) -> bool:
    headers = request.headers
    return (
        request.client_address[0] == "127.0.0.1"
        and headers.get_all("Sec-Fetch-Site") == [site]
        and len(headers.get_all("Host", [])) == 1
        and len(headers.get_all("Origin", [])) <= 1
        and not any(key.lower().startswith(_FORWARDED) for key in headers)
    )


def _switch_target(body: dict) -> str | DiscardTo:
    fields = {"current_id", "version", "target_id", "confirm"}
    if (
        body.keys() not in (fields, fields | {"discard", "source_revision", "target_revision"})
        or body["confirm"] is not True
        or type(body["version"]) is not int
        or not 1 <= body["version"] < 2**53
        or not all(
            type(body[key]) is str and re.fullmatch("[0-9a-f]{32}", body[key])
            for key in ("current_id", "target_id")
        )
        or body["current_id"] == body["target_id"]
    ):
        raise SelectionError("Invalid selection.")
    if "discard" not in body:
        return body["target_id"]
    if body["discard"] is not True or not all(
        type(body[key]) is int and 1 <= body[key] < 2**53
        for key in ("source_revision", "target_revision")
    ):
        raise SelectionError("Invalid discard confirmation.")
    return DiscardTo(body["target_id"], body["source_revision"], body["target_revision"])


def _publish_copy(view, selection, approved):
    try:
        return view.submit(selection, branch=True, authorize=approved)
    except CheckpointConflict:
        raise SelectionConflict from None
    except CheckpointNotHere as error:
        raise SelectionIncompatible(str(error)) from None
    except CheckpointIncompatible:
        raise SelectionIncompatible("This checkpoint cannot be restored separately.") from None
    except CheckpointUnavailable:
        raise SelectionUnavailable from None
    except CheckpointError:
        raise SelectionError from None


def _approval(server, directory: Path, key: str) -> dict:
    """A run of the application names a model of the list, so it is taken in only with the very
    settings that were just made for it, in a folder that no other user of this PC can change."""
    if application.of(server.life) is None:
        return {}
    settings = (directory / f"branch-{key}" / LIFE_FILE).read_bytes()
    return {"approved_first": hashlib.sha256(settings).hexdigest()}


RUN_CHANGED = (
    "The settings of the run shown here were changed outside this program. No run can be prepared "
    "or switched to until they are as they were."
)
RUNS_UNREAD = "The runs of this program could not be checked now. Reopen the draft to try again."


class RunChoices:
    def __init__(self, host, direct_owner):

        from .run_host import RunHost

        if type(host) is not RunHost or not callable(direct_owner):
            raise ValueError("Expected a managed owner listener.")
        self.host = host
        self._direct_owner = direct_owner
        self._entry = None
        self._lock = threading.Lock()
        self._switching = threading.Lock()

    def allowed(self, request, *, site="same-origin") -> bool:
        try:
            return (
                _direct(request, site)
                and self._direct_owner(request) is True
                and request.server.checkpoint_view(request) is not None
            )
        except Exception:
            return False

    def _issue(self, selection) -> str:
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            self._entry = ticket, selection, monotonic() + ENTRY_SECONDS
        return ticket

    def redeem(self, request, ticket: str) -> bool:
        """Consume one managed navigation. The viewer session key is never a ticket."""
        with self._lock:
            if self._entry is None or not hmac.compare_digest(self._entry[0], ticket):
                return False
            _, approved, expires = self._entry
            self._entry = None
        try:
            server = request.server
            return (
                monotonic() < expires
                and self.allowed(request, site="same-site")
                and self._current(server)[1] == approved
                and server._choices is self
                and monotonic() < expires
            )
        except Exception:
            return False

    def refusal(self, server) -> str:
        """Why the run shown now cannot be confirmed, in fixed words for its owner, or nothing."""
        try:
            self._current(server)
        except RunChanged:
            return RUN_CHANGED
        except SelectionError:
            return RUNS_UNREAD
        return ""

    def _current(self, server):
        registry = self.host.registry_for(server)
        if registry is None:
            raise SelectionConflict("The owner viewer is unavailable.")
        current, name = registry.current_run(server.life.folder)
        return registry, current, name

    def pair_of(self, server) -> dict | None:
        """What the page says of the two, if the open run is one of them."""
        with suppress(SelectionError):
            registry, current, _ = self._current(server)
            pair = registry.pair_of(current.run_id)
            return pair and {**pair.told(), "here": current.run_id}
        return None

    def page(self, server, query: dict[str, list[str]], *, trashed: bool = False) -> dict:
        if query and (query.keys() != {"before"} or len(query["before"]) != 1):
            raise SelectionError("Invalid run page.")
        registry, current, _ = self._current(server)
        source = registry.metadata(current.run_id)
        rows = registry.list_runs(
            before=query["before"][0] if query else None, limit=PAGE_SIZE + 1, trashed=trashed
        )
        beside = {pair.second for pair in registry.pairs()}  # (the first stands for both)
        return {
            "current": {
                "run_id": current.run_id,
                "name": source.name,
                "version": current.version,
                "kind": source.kind,
                "revision": source.revision,
            },
            "targets": [
                {
                    "run_id": r.run_id,
                    "name": r.name,
                    "kind": r.kind,
                    "archived": r.archived,
                    "revision": r.revision,
                }
                for r in rows[:PAGE_SIZE]
                if r.run_id != current.run_id and r.run_id not in beside
            ],
            "next_before": rows[PAGE_SIZE - 1].run_id if len(rows) > PAGE_SIZE else None,
        }

    def trash(self, request, body: dict) -> dict:
        if request.command == "GET":
            return self.page(request.server, body, trashed=True)
        if (
            body.keys() != {"current_id", "version", "run_id", "revision", "confirm", "trashed"}
            or body["confirm"] is not True
            or type(body["trashed"]) is not bool
        ):
            raise SelectionError("Invalid Trash confirmation.")
        server = request.server
        registry, _, _ = self._current(server)
        action = registry.trash if body["trashed"] else registry.restore
        row = action(
            body["run_id"],
            body["revision"],
            current_id=body["current_id"],
            version=body["version"],
            authorize=lambda: (
                server.run_choices(request) is self and self.host.registry_for(server) is registry
            ),
        )
        return {"run_id": row.run_id, "revision": row.revision, "trashed": row.trashed}

    def needs(self, server, checkpoint_id: str) -> bool:
        """Whether a run in the registry, in Trash too, has this checkpoint as its recovery.
        Refused while a switch is under way: it makes and records one."""
        if self._switching.locked():
            raise SelectionConflict("A switch is in progress.")
        registry, _, _ = self._current(server)
        for trashed in (False, True):
            before = None
            while rows := registry.list_runs(before=before, limit=PAGE_SIZE, trashed=trashed):
                if any(row.checkpoint_id == checkpoint_id for row in rows):
                    return True
                before = rows[-1].run_id
        return False

    def metadata(self, server, payload: dict, *, write: bool) -> dict:
        registry, _, _ = self._current(server)
        if write:
            if payload.keys() != {"run_id", "revision", "name", "description"}:
                raise SelectionError("Invalid metadata fields.")
            row = registry.edit(**payload)
        else:
            if payload.keys() != {"run_id"} or len(payload["run_id"]) != 1:
                raise SelectionError("Expected one run identifier.")
            row = registry.metadata(payload["run_id"][0])
        return {
            "run_id": row.run_id,
            "revision": row.revision,
            "name": row.name,
            "description": row.description,
        }

    def copy_settings(self, request, body: dict, drafts, library):
        if body.keys() != {"run_id", "revision"}:
            raise SelectionError("Invalid run copy fields.")
        server = request.server
        registry, current, _ = self._current(server)
        catalog = server._catalog
        models = catalog.current() if catalog else None
        preparer = server.run_preparer(drafts)

        def authorize():
            return (
                server.run_choices(request) is self
                and server.draft_store(request) is drafts
                and server.run_preparer(drafts) is preparer
                and server.prompt_library(request) is library
                and server._catalog is catalog
                and (not catalog or catalog.current() is models)
                and self.host.registry_for(server) is registry
                and registry.current_run(server.life.folder)[0] == current
            )

        return registry.copy_settings(
            **body,
            drafts=drafts,
            library=library,
            authorize=authorize,
            models=models,
            preparer=preparer,
        )

    def _restore_source(self, server, view):
        registry, current, _ = self._current(server)
        if not registry.matches_parent(view.branch_directory, kind="branch"):
            raise SelectionConflict("The branch destination changed.")
        return registry, current, registry.metadata(current.run_id)

    def offer_restore(self, server, view, page: dict) -> None:
        try:
            _, current, source = self._restore_source(server, view)
        except SelectionError:
            return
        page["restore_source"] = {
            "current_id": current.run_id,
            "version": current.version,
            "source_revision": source.revision,
            "name": source.name,
        }
        page["restore_available"] = page["branch_available"] and not self._switching.locked()

    def switch(self, request, body: dict, *, restore: bool):
        if not self._switching.acquire(blocking=False):
            raise SwitchRefused("A switch is already in progress.")
        try:
            if not restore:
                return 200, self._activate(request, body)
            view = request.server.checkpoint_view(request)
            if view is None or view.branch_directory is None:
                return 403, {"error": "Checkpoint restore is unavailable for this window."}
            return self._restore(request, view, body)
        finally:
            self._switching.release()

    def _restore(self, request, view, body):
        selection = {"run_id", "checkpoint_id", "confirm"}
        if (
            body.keys() != selection | {"current_id", "version", "source_revision"}
            or type(body["version"]) is not int
            or type(body["source_revision"]) is not int
            or body["confirm"] is not True
        ):
            raise SelectionError("Invalid checkpoint restore confirmation.")
        server = request.server
        registry, current, source = self._restore_source(server, view)
        if (body["current_id"], body["version"], body["source_revision"]) != (
            current.run_id,
            current.version,
            source.revision,
        ):
            raise SelectionConflict("The selected run changed.")

        def approved():
            return (
                server.run_choices(request) is self
                and server.checkpoint_view(request) is view
                and self._restore_source(server, view) == (registry, current, source)
            )

        result = _publish_copy(view, {key: body[key] for key in selection}, approved)
        key = result["branch_id"]
        result["registered"] = False
        try:
            if not approved():
                raise SelectionConflict
            target = registry.register_published(
                view.branch_directory,
                key,
                ("Restored " + source.name)[:NAME_LIMIT],
                kind="branch",
                description=source.description,
                **_approval(server, view.branch_directory, key),
            )
        except Exception:
            result["warning"] = "Copy created. Registration unconfirmed. No switch attempted."
            return 201, result
        result["registered"] = True
        if "warning" in result:
            result["warning"] = "Copy registered. Finalization failed. No switch attempted."
            return 201, result

        def unchanged():
            return (
                server.checkpoint_view(request) is view
                and registry.metadata(source.run_id).revision == source.revision
                and registry.metadata(key) == target
            )

        request._restore_check = unchanged
        try:
            try:
                return 200, self._activate(
                    request,
                    {
                        "current_id": current.run_id,
                        "version": current.version,
                        "target_id": key,
                        "confirm": True,
                    },
                )
            except SelectionConflict:
                if server.transition.state == "open" and registry.current() == current:
                    result["warning"] = "Copy registered. The viewer did not switch."
                    return 201, result
                raise
        except Exception:
            result["error"] = "Copy registered. The active run could not be confirmed."
            return 503, result
        finally:
            request._restore_check = None

    def _activate(self, request, body: dict) -> dict:
        from .run_host import ActivationError, ActivationUncertain

        selection = _switch_target(body)
        server = request.server
        try:
            target = self.host.activate(
                server, body["current_id"], body["version"], selection, owner=request
            )
        except ActivationUncertain:
            raise SelectionUnavailable from None
        except ActivationError as error:
            raise SwitchRefused(str(error)) from None
        try:
            _, current, _ = self._current(target)
        except SelectionError:
            raise SelectionUnavailable from None
        choices = target._choices
        if (
            current.run_id != body["target_id"]
            or current.version != body["version"] + 1
            or server.transition.state != "retired"
            or not request.approves_switch(self.host, target)
            or target._choices is not choices
            or target.origin != f"http://127.0.0.1:{target.port}"
        ):
            raise SelectionUnavailable
        if app := getattr(target.life, "application", None):
            return {"start_url": f"{app.address}/"}
        return {"start_url": f"{target.origin}/?t={choices._issue(current)}"}

    def register(self, server, result: dict, directory, draft=None, **approval) -> None:
        """Only the ID from this completed publication may enter the registry."""
        try:
            registry, _, _ = self._current(server)
            if draft is None:
                key = result["branch_id"]
                name = f"Branch {key[:8]}"
                given = _approval(server, directory, key)
                registry.register_published(directory, key, name, kind="branch", **given)
            else:
                key = result["run_id"]
                values = draft.values
                name = values.name
                registry.register_published(
                    directory,
                    key,
                    name,
                    kind="prepared",
                    description=values.description,
                    models=server._catalog.current() if draft.model_id else None,
                    approved_draft=draft,
                    **approval,
                )
        except Exception:
            result["registered"] = False
            result["warning"] = "The run was created, but registration could not be confirmed."
        else:
            result["registered"] = True
