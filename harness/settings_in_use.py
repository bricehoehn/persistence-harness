"""The settings that a run goes by while it works, for what its owner changed while it was stopped and
that only counts once its open context has ended (context_takeup, model_takeup)."""

import typing
from dataclasses import fields
from pathlib import Path

from .config import Settings
from .store import Store

_HINTS = typing.get_type_hints(Settings)
PATHS = frozenset(
    f.name
    for f in fields(Settings)
    if Path in (typing.get_args(_HINTS[f.name]) or (_HINTS[f.name],))
)


def as_written(s: Settings, names) -> dict:
    """These settings as the archive and the settings file hold them."""
    found = {name: getattr(s, name) for name in names}
    return {k: str(v) if isinstance(v, Path) else v for k, v in found.items()}


def open_context(store: Store) -> tuple[int | None, int]:
    """(the context that is open, how much it held after the last reply)."""
    ctx, size = store.get("context_no"), store.get("context_size")
    held = isinstance(size, dict) and ctx is not None and size.get("ctx") == ctx
    return ctx, int(size["tokens"]) if held else 0


def put(h, values: dict) -> dict:
    """These settings in every object that the run goes by. What was there."""
    was = as_written(h.s, values)
    held: list = []
    for obj in (h, h.toolbox, h.server, h.model):
        held += [getattr(obj, "s", None), *getattr(obj, "held_settings", [])]
    for s in {id(one): one for one in held if isinstance(one, Settings)}.values():
        for name, value in values.items():
            setattr(s, name, Path(value) if name in PATHS and value else value)
    return was
