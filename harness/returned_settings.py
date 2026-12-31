"""What of the settings kept with a run's backups may be used on this PC.

A backup can lie on a drive that others reach, or that was carried away. So nothing that a run is
started with is taken from it: the program, the model's files, the address and what the engine is
given are those of the same model in this PC's list of models or place file, as they are now. A
newer engine is no obstacle then. Beside these only plain values that the application itself writes
into a run are taken, and any other name is refused. Nothing here opens or looks for a file that
the backup names."""

import os
import re
import tomllib
from dataclasses import fields
from pathlib import Path, PureWindowsPath

from . import context_limits, context_size, place
from .config import Settings
from .life_folder import _toml
from .model_choices import ModelChoiceError, _tuning
from .run_draft import COMMUNICATION
from .run_options import RunOptions

_FILES = ("model_file", "vision_file", "lora_file")
_PATHS = (*_FILES, "strata_config", "server_program")
_ENGINE = ("server_args", "cpu_moe_layers")
STARTED_WITH = (
    *(*_PATHS, *_ENGINE, "strata_sha256", "inference", "server_url", "model"),
    "cloud_connection",
)
_LINE = re.compile(r"\s*([A-Za-z0-9_-]+)\s*=")
_PLAIN = {
    "lock_settings",
    "max_sleep_seconds",
    "context_size_hidden",
    "contexts_unsaid",
    "history_as_sent",
    "voluntary_handover",
    *(name for way in COMMUNICATION.values() for name in way),
    "auto_context",
    "opening_sha256",
    "tool_policy",
    "machine_profile",
    "search_sites",
    "web_user_agent",
    *(field.name for field in fields(RunOptions)),
    *context_limits.limits(context_limits.REFERENCE),
}


class NotUsed(ValueError):
    """The run is not made. The words are the owner's."""


def _of_place() -> dict:
    """What a run without a model of the list works with."""
    here = place.HERE
    files = {"model_file": here.model, "vision_file": here.vision, "lora_file": here.lora}
    return {
        name: str(path or "") for name, path in (("server_program", here.engine), *files.items())
    }


def _get(values: dict, name: str):
    value = values.get(name, getattr(Settings, name, None))
    if value is None or value == "":
        return ""
    return os.path.normcase(str(value)) if name in _PATHS else value


def _model(values: dict) -> tuple:
    """The same model has the same name and files of the same names, wherever they lie."""
    files = (PureWindowsPath(_get(values, name)).name for name in _FILES)
    kind = bool(_get(values, "strata_config"))
    return (*files, kind, _get(values, "inference"), _get(values, "model"))


def _has_room(entry: dict, values: dict) -> bool:
    """A model of a provider has no larger context than its connection was set up with."""
    most, size = _get(entry, "context_tokens"), _get(values, "context_tokens")
    return not _get(entry, "cloud_connection") or size <= most


def _engine_of(values: dict) -> str:
    return _get(values, "engine_sha256")


def _differing(values: dict, entry: dict) -> set[str]:
    more = ("max_output_tokens",) if _get(entry, "cloud_connection") else ()
    return {name for name in (*STARTED_WITH, *more) if _get(values, name) != _get(entry, name)}


def taken(text: str, profiles: list[dict], own: dict | None = None) -> tuple[str, dict, set[str]]:
    """(the settings with everything that the run is started with as it is set up here, this PC's
    entry for its model, the names whose values are other ones now). `profiles`: the settings of
    each model in the list. `own`: other settings that the application gives such a run, taken only
    as they are there. NotUsed says why no run is made."""
    text = _alone(text)
    values = tomllib.loads(text)
    fits = [one for one in (*profiles, _of_place()) if _model(one) == _model(values)]
    fits = [one for one in fits if _has_room(one, values)]
    if not fits:
        name = PureWindowsPath(str(values.get("model_file") or _get(values, "model"))).name
        raise NotUsed(
            f'This run works with the model "{name}", which is not set up on this PC. Add it '
            "under Run Management, Models, then try again. Nothing was made."
        )

    entry = min(
        fits, key=lambda one: (_engine_of(one) != _engine_of(values), len(_differing(values, one)))
    )
    entry = _as_large(entry, values.get("context_tokens"))
    changed = _differing(values, entry)
    if changed and _get(entry, "strata_config"):
        raise NotUsed(
            "The engine's profile that this run works with has changed on this PC, so it cannot go "
            "on here. Nothing was made."
        )
    plain = entry | (own or {"world": "none"})
    for name, value in values.items():
        as_here = name in plain and plain[name] == value
        # Restore the original message format of a run saved before 1.3.0.
        roles = ("user", "program", "events")
        if name == "line_role" and plain.get(name) in roles and value in roles:
            as_here = True
        if name == "line_role" and name not in plain:
            as_here = value == "program" and values.get("mail_delivery") == "shown"
        if not (as_here or name in changed or name in STARTED_WITH or name in _PLAIN):
            raise _odd(name)
    return _with(text, values, entry, changed), entry, changed


def _alone(text: str) -> str:
    """A run made of an older state of one of two is a run with one model: nothing says how it
    shares the engine with another one."""
    return "\n".join(x for x in text.split("\n") if not ((m := _LINE.match(x)) and m[1] == "together"))


def _as_large(entry: dict, context) -> dict:
    """A run may have chosen another size than its model was tried with. What its engine is told
    went with that."""
    tried = entry.get("context_tokens")
    if type(context) is not int or type(tried) is not int or context == tried:
        return entry
    try:
        return entry | context_size.resized(entry, tried, context)
    except (ModelChoiceError, context_size.SizeError, OSError):
        return entry


def _with(text: str, values: dict, entry: dict, changed: set[str]) -> str:
    if not changed:
        return text
    kept = [x for x in text.split("\n") if not (m := _LINE.match(x)) or m[1] not in changed]
    lines = [f"{name} = {_toml(entry[name])}" for name in sorted(changed & entry.keys())]
    at = next((i for i, line in enumerate(kept) if not line.startswith("#")), len(kept))
    text = "\n".join([*kept[:at], *lines, *kept[at:]])
    rest = {name: value for name, value in values.items() if name not in changed}
    if tomllib.loads(text) != rest | {n: entry[n] for n in changed & entry.keys()}:
        raise ValueError
    return text


def loaded(values: dict, entry: dict) -> None:
    """The archive says some settings too, where the file is silent: these count as the file's."""
    for name in sorted(_differing(values, entry)):
        if name not in _ENGINE or name in entry:
            raise _odd(name)
        try:
            _tuning({} if values[name] is None else {name: values[name]})
        except (ValueError, KeyError, TypeError):
            raise _odd(name) from None


def _odd(name: str) -> NotUsed:
    return NotUsed(
        f'The settings in this backup have a value for "{name}" that was not set up on this PC, so '
        "they are not used. Nothing was made."
    )
