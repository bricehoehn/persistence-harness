"""Owner-only prompt library requests. No run edits or revision history reads."""

import hashlib
from dataclasses import asdict

from harness.prompt_library import NAME_LIMIT, TEXT_BYTES, PromptError, PromptLibrary

ROUTE = "/api/prompts"
HIDE_ROUTE = ROUTE + "/hide"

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
    if query and (query.keys() != {"before"} or len(query["before"]) != 1):
        raise PromptError("Invalid prompt page.")
    rows = library.list_prompts(before=query["before"][0] if query else None, limit=PAGE_SIZE + 1)
    return {
        "prompts": [asdict(row) for row in rows[:PAGE_SIZE]],
        "next_before": rows[PAGE_SIZE - 1].prompt_id if len(rows) > PAGE_SIZE else None,
    }


def save(library: PromptLibrary, body: dict) -> dict:
    if body.keys() == _FIELDS:
        return asdict(library.create(**body))
    if body.keys() == _FIELDS | _REF:
        return asdict(library.update(**body))
    raise PromptError("Invalid prompt fields.")


def hide(library: PromptLibrary, body: dict) -> dict:
    if body.keys() != _REF:
        raise PromptError("Invalid prompt selection.")
    library.remove(**body)
    return {"hidden": True}
