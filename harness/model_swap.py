"""Another model for a run that has begun, chosen by its owner while it is stopped.

In the run's folder (here): its settings get what a new run with that model has, by the same code
(run_prepare), and nothing that is the run's own changes. What the owner chose for the run himself
stays where the new model takes it. The settings lock follows on the way of the context size
(context_resize), and what the run had is kept in its archive, so that one step leads back to it.

In the run itself (model_takeup): the model it had writes its last reply, and the new one begins the
next context. A checkpoint holds the settings and the archive of one moment, so also their model."""

import re
import tomllib
import typing
from dataclasses import MISSING, dataclass, fields, replace
from pathlib import Path

from . import cloud, context_limits
from .config import EARLIER_DEFAULTS, Settings
from .context_resize import Change, chosen_options
from .context_size import SizeError
from .life_folder import LIFE_FILE, LifeError, _load_opening, _toml, _value, target_settings
from .run_draft import DraftError
from .run_options import OptionError, RunOptions
from .run_prepare import _MODEL_MARK, _OPTIONS_MARK, _project, _sized
from .settings_in_use import as_written
from .store import Store


BEFORE = "model_before"

OF_A_MODEL = (
    *("inference", "model", "model_maker", "server_url", "server_program", "server_args"),
    *("model_file", "vision_file", "lora_file", "lora_scale", "cpu_moe_layers"),
    *("strata_config", "strata_sha256", "engine_file", "engine_sha256", "cloud_connection"),
    *("chat_template_file", "template_kwargs", "line_role", "history_as_sent"),
    *("image_max_tokens", "max_output_tokens", "chunk_timeout_seconds"),
    *("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repeat_penalty", "seed"),
    *("thinking_level", "keep_thinking"),
)
_FILES = ("server_program", "model_file", "vision_file", "lora_file", "strata_config")
_THRESHOLDS = ("turnover_tokens", "handover_reserve_tokens")
_HINTS = typing.get_type_hints(Settings)
_LINE = re.compile(r"([A-Za-z0-9_-]+)\s*=")
_DEFAULTS = {
    f.name: f.default if f.default is not MISSING else f.default_factory
    for f in fields(Settings)
    if f.name in OF_A_MODEL
}

BY_HAND = "The limits of this run were set by hand, so its model is changed there too."
FROM_BEFORE = (
    "This run was made before version 1.1.0 and tells its model how large its context is. A cloud"
    " model cannot go on with it. Copy makes a new run with the same settings, and there you can"
    " choose it."
)
UNFIT = (
    "This model does not fit what the run began with. Its context is most likely too small for the"
    " prompt and the notes."
)
NOTHING_BEFORE = "It is not known any more which model this run had before."
GONE = "{} is not there any more. Put it back, or choose another model."


class SwapError(SizeError):
    """The run cannot have this model. The words are the owner's."""


@dataclass(frozen=True)
class Wanted:
    """`template`: the settings of an entry of the list of models (ModelChoices.resolve), `mark`:
    its id and revision, `name`: as the list calls it. Without them: the model the run had before.
    `was`: the name of the one it has."""

    was: str
    name: str = ""
    mark: str = ""
    template: str | None = None


@dataclass(frozen=True)
class _Part:
    """What of a settings file belongs to its model: the mark, the options that were chosen for the
    run, and the values."""

    mark: str
    options: tuple[str, ...]
    values: dict


@dataclass(frozen=True)
class Swap(Change):
    name: str = ""
    was: str = ""
    part: _Part | None = None

    names = OF_A_MODEL
    noted = (*Change.noted, BEFORE)

    def more(self, store: Store, pending: dict | None) -> dict:
        store.set(BEFORE, {"name": self.was, **vars(self.part)})
        first = pending["names"][0] if pending and pending.get("swap") else self.was
        again = {name: getattr(self.after, name) for name in OF_A_MODEL if name in EARLIER_DEFAULTS}
        written = as_written(self.after, again)
        return {"swap": True, "names": [first, self.name], "begun": written}


def before(store: Store) -> str:
    """The name of the model that this run had before the one it has. Empty: none."""
    kept = store.get(BEFORE)
    return kept["name"] if isinstance(kept, dict) else ""


def _part(text: str) -> _Part:
    values, options = tomllib.loads(text), tuple(chosen_options(text))
    first = text.partition("\n")[0].rstrip("\r")
    mark = first.removeprefix(_MODEL_MARK) if first.startswith(_MODEL_MARK) else ""
    names = {*OF_A_MODEL, *context_limits.limits(context_limits.REFERENCE), *options, "auto_context"}
    return _Part(mark, options, {name: values[name] for name in values if name in names})


def _with_part(text: str, now: _Part, new: _Part) -> str:
    """The settings file with the part of another model in the place of the one it has."""
    kept = [
        line
        for line in text.split("\n")
        if not line.startswith((_MODEL_MARK, _OPTIONS_MARK))
        and not ((m := _LINE.match(line)) and m[1] in now.values)
    ]
    lines = [f"{_MODEL_MARK}{new.mark}"] if new.mark else []
    lines += [_OPTIONS_MARK + " ".join(new.options)] if new.options else []
    lines += [f"{name} = {_written(value)}" for name, value in new.values.items()]
    made = "\n".join([*lines, *kept])
    own = {name: value for name, value in tomllib.loads(text).items() if name not in now.values}
    if tomllib.loads(made) != own | new.values:
        raise ValueError
    return made


def _written(value) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key} = {_toml(one)}" for key, one in value.items()) + "}"
    return _toml(value)


def _settings(s: Settings, part: _Part) -> Settings:
    """The run's settings with this part, as they are read from the file."""
    folder = s.data_dir.parent
    given = {
        name: _value(folder / LIFE_FILE, name, value, _HINTS[name], folder)
        for name, value in part.values.items()
    }
    values = {name: v() if callable(v) else v for name, v in _DEFAULTS.items()} | given
    plan = context_limits.limits(
        values["context_tokens"], external=values["inference"] != "managed", overrides=values
    )
    return replace(s, **{**plan, **values})


def _with(s: Settings, part: _Part) -> Settings:
    """The same, looked at as a start does. SwapError: it could not be started. Nothing is loaded."""
    from .run import _check_start_settings

    try:
        after = _settings(s, part)
        _check_start_settings(after)
        _load_opening(after)
    except cloud.ConnectionProblem as problem:
        raise SwapError(str(problem)) from None
    except (ValueError, LifeError):
        raise SwapError(UNFIT) from None
    return after


def _of_list(s: Settings, now: _Part, text: str, wanted: Wanted) -> tuple[Settings, _Part]:
    """What a new run with this model has. Of the options chosen for this run each stays that the
    new model takes."""
    said = tomllib.loads(text)
    chosen = {name: said[name] for name in now.options}
    schema, _, _ = _project(wanted.template, RunOptions(), catalog=True)
    chosen = {name: value for name, value in chosen.items() if _takes(schema.get(name), value)}
    if "context_tokens" in chosen and chosen["context_tokens"] > schema["context_tokens"]["maximum"]:
        del chosen["context_tokens"]
    why = SwapError(UNFIT)
    for left_out in ((), _THRESHOLDS[:1], _THRESHOLDS, context_limits.snapshot(s).keys()):
        options = RunOptions(**{k: v for k, v in chosen.items() if k not in left_out})
        try:
            part = _new_part(said, options, wanted)
            return _with(s, part), part
        except (DraftError, OptionError):
            continue
        except SwapError as error:
            why = error
    raise why


def _takes(spec: dict | None, value) -> bool:
    """(a limit in tokens is looked at with all the others)"""
    if spec is None:
        return False
    return "enum" not in spec or value in spec["enum"]


def _new_part(said: dict, options: RunOptions, wanted: Wanted) -> _Part:
    template, own = wanted.template, options.as_dict()
    if own:
        tried = tomllib.loads(template)["context_tokens"]
        _, _, template = _project(template, options, catalog=True)
        template = _sized(template, tried, options.context_tokens)
    values = own | tomllib.loads(template)
    if "line_role" not in values:
        if said.get("inference", "managed") == "managed" and "line_role" in said:
            values["line_role"] = said["line_role"]
        elif "mail_delivery" in said:
            values["line_role"] = "program"
    return _Part(wanted.mark, tuple(own), values)


def _back(folder: Path) -> tuple[str, _Part]:
    s = target_settings(folder, reach=False)
    kept = None
    if s.db_path.is_file():
        store = Store(s.db_path, read_only=True)
        try:
            kept = store.get(BEFORE)
        finally:
            store.close()
    if not isinstance(kept, dict):
        raise SwapError(NOTHING_BEFORE)
    return kept["name"], _Part(kept["mark"], tuple(kept["options"]), kept["values"])


def prepared(folder: Path, raw: bytes, wanted: Wanted) -> Swap:
    """SwapError, or another SizeError: the words are the owner's."""
    s = target_settings(folder, for_start=True)
    if not s.auto_context:
        raise SwapError(BY_HAND)
    text = raw.decode("utf-8")
    now, name = _part(text), wanted.name
    if wanted.template is None:
        name, new = _back(folder)
        after = _with(s, new)
    elif "cloud_connection" in tomllib.loads(wanted.template) and not s.contexts_unsaid:
        raise SwapError(FROM_BEFORE)
    else:
        try:
            after, new = _of_list(s, now, text, wanted)
        except DraftError as error:
            raise SwapError(str(error)) from None
    if not after.external_inference:
        for file in filter(None, (getattr(after, one) for one in _FILES)):
            if not file.is_file():
                raise SwapError(GONE.format(file.name))
    made = text if new == now else _with_part(text, now, new)
    return Swap(s, after, made.encode("utf-8"), name, wanted.was, now)
