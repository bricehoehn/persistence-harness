"""Owner-only prompt library requests. No run edits or revision history reads. Deleting for good
goes by way of the trash or at once; a run keeps its own copy of the words either way."""

import hashlib
from dataclasses import asdict
from functools import partial

from harness.prompt_library import (
    NAME_LIMIT,
    TEXT_BYTES,
    PromptError,
    PromptLibrary,
    Trashed,
)

ROUTE = "/api/prompts"
HIDE_ROUTE = ROUTE + "/hide"
TRASH_ROUTE, RESTORE_ROUTE = ROUTE + "/trash", ROUTE + "/restore"
DELETE_ROUTE, DEFAULT_ROUTE = ROUTE + "/delete", ROUTE + "/default"

BODY_LIMIT = 6 * TEXT_BYTES + 12 * NAME_LIMIT + 1024
PAGE_SIZE = 25
_REF = {"prompt_id", "version"}
_FIELDS = {"name", "text"}


def reviewed(prompt: dict) -> dict:
    """Identify the exact text sent for selection, including its original line endings."""
    return {**prompt, "sha256": hashlib.sha256(prompt["text"].encode("utf-8")).hexdigest()}


def read(library: PromptLibrary, query: dict[str, list[str]]) -> dict | None:
    if query.keys() == {"prompt_id"} and len(query["prompt_id"]) == 1:
        prompt = library.get(query["prompt_id"][0])
        return asdict(prompt) if prompt else None
    first = not query
    if query and (query.keys() != {"before"} or len(query["before"]) != 1):
        raise PromptError("Invalid prompt page.")
    rows = library.list_prompts(before=query["before"][0] if query else None, limit=PAGE_SIZE + 1)
    default = library.default()
    return {
        "prompts": [
            {**asdict(row), "default": default is not None and row.prompt_id == default.prompt_id}
            for row in rows[:PAGE_SIZE]
        ],
        "next_before": rows[PAGE_SIZE - 1].prompt_id if len(rows) > PAGE_SIZE else None,
        **({"trash": [_trashed(row) for row in library.trashed()]} if first else {}),
    }


def _trashed(row: Trashed) -> dict:
    return {**asdict(row), "until": row.until}


def save(library: PromptLibrary, body: dict) -> dict:
    if body.keys() == _FIELDS:
        return asdict(library.create(**body))
    if body.keys() == _FIELDS | _REF:
        return asdict(library.update(**body))
    raise PromptError("Invalid prompt fields.")


def _change(what: str, library: PromptLibrary, body: dict) -> dict:
    if body.keys() != _REF:
        raise PromptError("Invalid prompt selection.")
    getattr(library, what)(**body)
    return {"hidden": True} if what == "remove" else {"done": True}


def _default(library: PromptLibrary, body: dict) -> dict:
    if body.keys() != {"prompt_id"}:
        raise PromptError("Invalid prompt selection.")
    library.make_default(body["prompt_id"])
    return {"done": True}


CHANGES = {
    HIDE_ROUTE: partial(_change, "remove"),
    TRASH_ROUTE: partial(_change, "remove"),
    RESTORE_ROUTE: partial(_change, "restore"),
    DELETE_ROUTE: partial(_change, "delete"),
    DEFAULT_ROUTE: _default,
}
