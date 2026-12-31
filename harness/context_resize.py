"""Another size of the context for a run that has begun, chosen by its owner while it is stopped.

In the run's folder (here): its settings get the size and all that follows from it, the limits, the
engine's own size and how its layers are placed. The settings lock follows, by a note in the archive
that is written first: a run whose settings file was not reached goes on with the size it had.

In the run itself (context_takeup): a larger size counts from the next start. A smaller one, too: but
where the open context already holds more than that, the model is asked for its last reply with the
size it had, the context ends in the usual way, and the next one begins with the new size. So what
it wants to keep is written with everything still in view. The model is told of no size.

A saved state of the engine names the size it was made with and is not loaded into another
(model_state). A checkpoint holds the settings and the archive of one moment, so also their size.

What changes with a size is one set of settings (`Change.values`). Another model for a run is another
such set (model_swap)."""

import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from . import context_limits, context_size
from .config import Settings
from .context_size import SizeError
from .context_takeup import most_held
from .life_folder import (
    BEGUN_WITH,
    CONTEXT_RESIZE,
    LIFE_FILE,
    NAMES_MODEL,
    SETTINGS_LOCK,
    LifeError,
    _load_opening,
    _locked_values,
    _toml,
    _with_change,
    change_in_force,
    model_named,
    target_settings,
)
from .run_options import RunOptions
from .run_prepare import _MODEL_MARK, _OPTIONS_MARK
from .settings_in_use import PATHS, as_written, open_context
from .store import Store


_ENGINE = (
    *("server_args", "cpu_moe_layers", "strata_sha256", "engine_sha256"),
    *("strata_config", "engine_file"),
)

_THRESHOLDS = ("turnover_tokens", "handover_reserve_tokens")
NO_ROOM = "A context of this size has no room for what this run begins one with. Choose a larger one."


def _taken(s: Settings, values: dict) -> Settings:
    """As the settings file would give them: a path or a number that is left empty there is none."""
    paths = {k: Path(v) if v else None for k, v in values.items() if k in PATHS}
    layers = {k: None if v == "" else v for k, v in values.items() if k == "cpu_moe_layers"}
    return replace(s, **values | paths | layers)


def chosen_options(raw: str) -> list[str]:
    """The names of the options that were chosen for this run (run_prepare)."""
    lines = [x for x in raw.splitlines() if x.startswith(_OPTIONS_MARK)]
    return lines[0].removeprefix(_OPTIONS_MARK).split(" ") if len(lines) == 1 else []


def _limits(s: Settings, chosen: dict, size: int) -> tuple[Settings, dict]:
    """(the settings with this size, which of the chosen limits stand in them). What was chosen
    for a larger context and has no room in this one is automatic again."""
    from .run import _check_start_settings

    tries = [(), _THRESHOLDS[:1], _THRESHOLDS, tuple(chosen)]
    for left_out in tries:
        kept = {k: v for k, v in chosen.items() if k not in left_out}
        plan = context_limits.limits(size, external=s.external_inference, overrides=kept)
        new = replace(s, **plan)
        try:
            _check_start_settings(new)
            _load_opening(new)
        except (ValueError, LifeError):
            continue
        return new, kept
    raise SizeError(NO_ROOM)


def _engine(s: Settings, listed: dict | None, size: int) -> dict:
    """What the engine is told with this size. `listed`: the settings of the same model as the list
    of models has them, with the size it was tried with. Where the run has its engine from there,
    the way its layers were placed at the test comes back with a size that was tried."""
    names = ("inference", "model_file", "vision_file", *_ENGINE)
    now, before = as_written(s, names), s.context_tokens
    if listed is not None and type(tried := listed.get("context_tokens")) is int:
        there = {**now, **{name: listed[name] for name in names if name in listed}}

        def of_list(tokens: int) -> dict:
            same = tokens == tried
            told = there | ({} if same else context_size.resized(there, tried, tokens))
            return {name: told[name] for name in _ENGINE}

        if there["model_file"] == now["model_file"]:
            told = of_list(before)
            if all((told[name] or None) == (now[name] or None) for name in _ENGINE):
                return of_list(size)
    return {name: now[name] for name in _ENGINE} | context_size.resized(now, before, size)


def _written(raw: str, values: dict, kept: list[str]) -> str:
    """The settings file with these values, each in its own line, and nothing else changed."""
    now = tomllib.loads(raw)
    given = {k: tomllib.loads(f"{k} = {_toml(v)}")[k] for k, v in values.items()}
    lines, new = raw.split("\n"), []
    for name, value in values.items():
        if name in now and now[name] == given[name]:
            continue
        line = f"{name} = {_toml(value)}"
        at = [n for n, x in enumerate(lines) if re.match(rf"{name}\s*=", x)]
        if len(at) > 1:
            raise ValueError
        if at:
            lines[at[0]] = line + ("\r" if lines[at[0]].endswith("\r") else "")
        else:
            new.append(line)
    mark = _OPTIONS_MARK + " ".join(kept)
    lines = [x for x in lines if not x.startswith(_OPTIONS_MARK)]
    first = 1 if lines[0].startswith(_MODEL_MARK) else 0
    text = "\n".join([*lines[:first], mark, *new, *lines[first:]])
    if tomllib.loads(text) != {**now, **given}:
        raise ValueError
    return text


def _another_model(was: dict) -> bool:
    """Whether settings that were other ones say more than another size."""
    of_a_size = {"server_args", "cpu_moe_layers", *context_limits.limits(context_limits.REFERENCE)}
    return bool(was.keys() - of_a_size)


@dataclass(frozen=True)
class Change:
    """One change, thought through and not made yet."""

    before: Settings
    after: Settings
    raw: bytes

    names = _ENGINE
    noted = (BEGUN_WITH, CONTEXT_RESIZE)

    @property
    def values(self) -> dict:
        """Every setting that is another one from here on, as it was before."""
        names = (*context_limits.snapshot(self.before), *self.names)
        was, now = as_written(self.before, names), as_written(self.after, names)
        return {name: was[name] for name in names if was[name] != now[name]}

    def more(self, _store: Store, pending: dict | None) -> dict:
        """What the note says beside the size. `pending`: a change that the run has not taken up."""
        return {name: pending[name] for name in ("swap", "names") if name in (pending or {})}

    def kept(self) -> dict:
        """What note() writes over, as it is now."""
        if not self.before.db_path.is_file():
            return {}
        store = Store(self.before.db_path)
        try:
            return {name: store.get(name) for name in self.noted}
        finally:
            store.close()

    def put_back(self, kept: dict) -> None:
        """For a change that was not made."""
        if not kept:
            return
        store = Store(self.before.db_path)
        try:
            with store.tx():
                for name, value in kept.items():
                    if store.get(name) != value:
                        store.set(name, value)
        finally:
            store.close()

    def note(self) -> None:
        """Into the archive, before the settings file is changed."""
        if not self.before.db_path.is_file():
            return
        store = Store(self.before.db_path)
        try:
            with store.tx():
                last, (ctx, _), before = store.get(CONTEXT_RESIZE), open_context(store), self.before
                if began := store.get(BEGUN_WITH):

                    store.set(BEGUN_WITH, _with_change(began, last, vars(before)))
                pending, values = change_in_force(last, vars(before)), self.values
                if pending and pending.get("ctx") != ctx:
                    pending = None
                if pending and pending.get("from"):

                    values = {**values, **pending["from"]}
                elif pending and pending.get("swap"):
                    values = None
                if values:
                    now = as_written(self.after, values)
                    values = {name: value for name, value in values.items() if value != now[name]}
                said = self.more(store, pending)
                if values is not None and not _another_model(values):
                    said.pop("swap", None)
                written = tomllib.loads(self.raw.decode("utf-8"))
                note = {
                    "ctx": ctx,
                    "from": values,
                    "plan": context_limits.snapshot(self.after),
                    "model": model_named(as_written(self.after, NAMES_MODEL), written),
                    "was": pending,
                    **said,
                }
                if self.after.lock_settings:
                    note[SETTINGS_LOCK] = _locked_values(self.after)
                store.set(CONTEXT_RESIZE, note)
        finally:
            store.close()


def largest(s: Settings, listed: dict | None = None) -> int:
    """The largest size this run can be given: the one its model was made for. Where that is not
    known, the largest it was tried with or has."""
    if context_size.external(vars(s)):
        return context_limits.MAX_WINDOW
    said = context_size.most(vars(s))
    return max(said, s.context_tokens, 0 if said else (listed or {}).get("context_tokens", 0))


def prepared(folder: Path, raw: bytes, size: int, listed: dict | None = None) -> Change:
    """SizeError: the words are the owner's."""
    s = target_settings(folder, for_start=True)
    if not s.auto_context:
        raise SizeError("The limits of this run were set by hand, so its size is changed there too.")
    context_size.check(size, largest(s, listed))
    text = raw.decode("utf-8")
    now, chosen = tomllib.loads(text), chosen_options(text)
    limits = context_limits.snapshot(s).keys() - {"context_tokens"}
    new, kept = _limits(s, {name: now[name] for name in chosen if name in limits}, size)
    engine = _engine(s, listed, size)
    new = _taken(new, engine)
    options = {name: now[name] for name in chosen if name not in limits}
    options |= kept | {"context_tokens": size}
    names = list(RunOptions.from_dict(options).as_dict())

    told = as_written(new, (*context_limits.snapshot(new), *_ENGINE))
    was = as_written(s, told)
    values = {k: v for k, v in told.items() if k == "context_tokens" or k in now or v != was[k]}
    return Change(s, new, _written(text, values, names).encode("utf-8"))


def goes_on_from(folder: Path) -> tuple[int, int]:
    """(what the open context holds, the smallest size with which it goes on): with a smaller one a
    new context begins. (0, 0): none is open."""
    s = target_settings(folder, reach=False)
    if not s.db_path.is_file():
        return 0, 0
    store = Store(s.db_path, read_only=True)
    try:
        ctx, held = open_context(store)
    finally:
        store.close()
    if ctx is None or not held:
        return 0, 0
    text = (folder / LIFE_FILE).read_text("utf-8")
    chosen = {k: getattr(s, k) for k in _THRESHOLDS[1:] if k in chosen_options(text)}
    low, high = context_limits.MIN_WINDOW, max(2 * held, 2 * context_limits.MIN_WINDOW)
    while low < high:
        middle = (low + high) // 2
        plan = context_limits.limits(middle, external=s.external_inference, overrides=chosen)
        low, high = (low, middle) if most_held(replace(s, **plan)) >= held else (middle + 1, high)
    return held, low
