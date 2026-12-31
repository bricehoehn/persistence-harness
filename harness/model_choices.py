"""Trusted host TOML for fresh drafts. Only choices() and inspect() return public fields.

Use version = 1 and [[profiles]] with name (public), inference, model, server_url
and context_tokens. Optional id is 32 lower-case hex digits. Managed profiles
require local server_program and model_file, optionally vision_file and lora_file.
For managed Strata also supply strata_config, the matching vision_file and
the runtime's python.exe in server_program. Only the host approves runtime
files and native engine arguments. The browser never supplies any of them.
The host must verify binaries and model compatibility with the harness template.
Managed llama.cpp profiles may set cpu_moe_layers and server_args, for the PC they were
made on. Only the options of _ENGINE_ARGS are taken there. Left out, the program's defaults hold.
Cloud profiles name by cloud_connection what was set up for them on this PC (cloud), which has all
the rest. External profiles may set max_output_tokens. engine_file and engine_sha256 name what setup found
out about an engine of the owner's own (own_engine). Only setup, at this PC, makes such a file: a
profile can choose a program that was agreed to there, never bring one.
All capabilities and windows are host declarations. A server may never report the loaded size.
Registration performs no probe. The revision pins settings and Strata profile bytes, not weights.
An entry whose files are gone, on a drive that is away maybe, is no choice until they are back. It
takes nothing from the others: problems() names it.
"""

import hashlib
import json
import os
import re
import tomllib
from pathlib import Path

from . import cloud, context_limits, endpoint, model_inspection, own_engine
from .config import Settings
from .life_folder import LifeError, _settings_lock, _strata_digest, _toml
from .run_library import _identity
from .server import HOST, OWN_FLAGS, LlamaServer

_MAX_BYTES = 256 * 1024
_MAX_PROFILES = 128
_COMMON = {"id", "name", "model", "inference", "server_url", "context_tokens"}
_FILES = {"server_program", "model_file", "vision_file", "lora_file"}
_TUNING = {"cpu_moe_layers", "server_args"}
_ENGINE = {"engine_file", "engine_sha256"}
_NOT_TEXT = {"context_tokens", "max_output_tokens"} | _TUNING
_MOST_LAYERS = 999
_NO_NAMES = ("bearer ", "basic ")
STRATA_MOST = context_limits.REFERENCE
_NUMBER = "[0-9]{1,6}"

_PLACED = r"blk\\\.[0-9]{1,4}\\\.(?:[a-z0-9_()|.*]|\\\.){1,60}=[A-Za-z]{2,12}[0-9]{0,2}(?:_Host)?"

_ENGINE_ARGS = {
    "-t": _NUMBER,
    "-ngl": _NUMBER,
    "-ts": r"[0-9.]{1,12}(?:,[0-9.]{1,12}){0,15}",
    "-ot": rf"{_PLACED}(?:,{_PLACED}){{0,511}}",
    "-fit": "off",
    "-fitt": _NUMBER,
    "-ctk": "q8_0|f16",
    "-ctv": "q8_0|f16",
    "-b": _NUMBER,
    "-ub": _NUMBER,
    "--cache-ram": "0",
    "--ctx-checkpoints": _NUMBER,
    "--moe-cache-mib": _NUMBER,
}
_REWRITES = {
    "reasoning_loop_recovery",
    "reasoning_close_retry",
    "tool_call_recovery",
    "tool_markup_retry",
    "repeat_stop_tokens",
}


class ModelChoiceError(ValueError):
    """Public error without private host details."""


def _local(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\") or ".." in path.parts:
        raise ValueError
    return path


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _engine_args(args, paths, context):
    if not isinstance(args, list) or not all(type(arg) is str and arg for arg in args):
        raise ValueError
    expected = {
        "--native": str(paths["model_file"]),
        "--max-context": str(context),
        "--native-dense-gguf": str(paths["model_file"]),
        "--vision": str(paths["vision_file"]),
    }
    if not {"--native", "--max-context"} <= set(args):
        raise ValueError
    for i, arg in enumerate(args):
        flag = arg.partition("=")[0].lower().replace("_", "-")
        if flag in OWN_FLAGS or flag in {"--config", "--engine", "--owner-fd"}:
            raise ValueError
        if flag in expected or flag in {"--pack", "--ple-gguf", "--expert-profile"}:
            alone = i + 1 == len(args) or args[i + 1].startswith("--")
            if flag == "--vision" and alone and args.count(flag) == 1:
                continue
            if arg != flag or args.count(flag) != 1 or i + 1 == len(args):
                raise ValueError
            value = args[i + 1]
            if flag == "--max-context":
                if value != expected[flag]:
                    raise ValueError
            else:
                path = _local(value)
                if flag in expected and path != Path(expected[flag]):
                    raise ValueError
                _identity(path, directory=flag == "--pack" and path.is_dir())


def strata_sized(config: Path, context: int, most: int = STRATA_MOST) -> tuple[Path, str]:
    """(the same Strata settings for a context of another size, their sha256). How a pack was made
    ready has nothing to do with the size, so this is all that a run with another one needs. They
    stand beside the given ones and never change: a run is bound to their content."""
    if type(context) is not int or not context_limits.MIN_WINDOW <= context <= most:
        raise ModelChoiceError("Strata cannot be given a context of this size.")
    try:
        raw = config.read_bytes()
        values = json.loads(raw, object_pairs_hook=_unique)
        at = values["args"].index("--max-context") + 1
        if values["args"][at] == str(context):
            return config, hashlib.sha256(raw).hexdigest()
        values["args"][at] = str(context)
        raw = (json.dumps(values, indent=1, sort_keys=True) + "\n").encode()
        digest = hashlib.sha256(raw).hexdigest()
        path = config.with_name(f"run-{digest[:16]}.json")
        if not path.is_file() or path.read_bytes() != raw:
            new = path.with_name(path.name + ".new")
            new.write_bytes(raw)
            os.replace(new, path)
        return path, digest
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        raise ModelChoiceError("The Strata settings of this model cannot be read.") from None


def _artifacts(artifacts):
    if not isinstance(artifacts, dict):
        raise ValueError
    for name, expected in artifacts.items():
        path = _local(name)
        _identity(path)
        stat = path.stat()
        if expected != [stat.st_size, stat.st_mtime_ns]:
            raise ValueError


def _runtime(cfg: dict) -> None:
    _identity(_local(cfg["cwd"]), directory=True)
    tokenizer = _local(cfg["tokenizer"])
    _identity(tokenizer, directory=tokenizer.is_dir())
    for engine, name in ((cfg, "strata.exe"), (cfg["vision"], "strata-vision.exe")):
        if engine is cfg or "exe" in engine:
            path = _local(engine["exe"])
            if path.name.lower() != name:
                raise ValueError
            _identity(path)
    _artifacts(cfg.get("harness_artifacts", {}))


def _strata(paths: dict, row: dict) -> dict:
    if "lora_file" in row or paths["server_program"].name != "python.exe":
        raise ValueError
    profile = _local(row["strata_config"])
    source = _identity(profile)
    with profile.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES or _identity(profile) != source:
        raise ValueError
    cfg = json.loads(raw, object_pairs_hook=_unique)
    if (
        not isinstance(cfg, dict)
        or cfg.keys()
        - _REWRITES
        - {"model_name", "args", "vision", "cwd", "exe", "tokenizer", "arch", "harness_artifacts"}
        or cfg["model_name"] != row["model"]
        or any(cfg.get(key) for key in _REWRITES)
    ):
        raise ValueError
    _runtime(cfg)
    _identity(paths["server_program"])
    _engine_args(cfg["args"], paths, row["context_tokens"])
    vision = cfg["vision"]
    budget = vision["max_tokens"]
    if type(budget) is not int or budget <= 0 or _local(vision["mmproj"]) != paths["vision_file"]:
        raise ValueError
    _identity(paths["vision_file"])
    return {
        "strata_config": profile,
        "strata_sha256": hashlib.sha256(raw).hexdigest(),
        "image_max_tokens": budget,
        "server_args": [],
        "cpu_moe_layers": None,
    }


def _tuning(row: dict) -> dict:
    """The engine settings of a llama.cpp profile, as far as it has any."""
    values = {key: row[key] for key in sorted(_TUNING & row.keys())}
    layers, args = values.get("cpu_moe_layers", 0), values.get("server_args", [])
    if type(layers) is not int or not 0 <= layers <= _MOST_LAYERS or not isinstance(args, list):
        raise ValueError
    names, given = args[::2], args[1::2]
    if len(names) != len(given) or len(set(names)) != len(names):
        raise ValueError
    for name, value in zip(names, given, strict=True):
        if type(value) is not str or not re.fullmatch(_ENGINE_ARGS[name], value):
            raise ValueError
    return values


def _managed(row: dict) -> dict:
    url = endpoint.origin(row["server_url"])
    known = _COMMON | _FILES | ({"strata_config"} if "strata_config" in row else _TUNING)
    if not url.startswith(f"http://{HOST}:") or row.keys() - known:
        raise ValueError
    paths = {}
    for key in _FILES:
        if key not in row and key in ("vision_file", "lora_file"):
            paths[key] = None
            continue
        paths[key] = _local(row[key])

    program = "llama-server.exe" if os.name == "nt" else "llama-server"
    if "strata_config" in row:
        paths.update(_strata(paths, row))
    elif paths["server_program"].name != program:
        raise ValueError
    return {
        "inference": "managed",
        "line_role": "events",
        "model": row["model"],
        "model_maker": "unspecified",
        "server_url": url,
        "auto_context": True,
        **context_limits.limits(row["context_tokens"]),
        **paths,
        **({} if "strata_config" in row else _tuning(row)),
    }


def _own_engine(row: dict) -> dict:
    """The engine's file as setup wrote it: its content is its name."""
    if not _ENGINE & row.keys():
        return {}
    path, digest = _local(row["engine_file"]), row["engine_sha256"]
    if path.name != f"{digest}.json" or path.parent.name != own_engine.FOLDER.name:
        raise ValueError
    engine = own_engine.read(path, digest)
    asks = engine.asks
    told = (row["server_url"], row["model"], row["context_tokens"], row["inference"])
    kind = "openai-vision" if asks["vision"] else "openai"
    if told != (asks["url"], asks["model"], asks["context"], kind):
        raise ValueError
    role = "events" if engine.found.get("events") else "user"
    given = {"engine_file": path, "engine_sha256": digest, "line_role": role}
    return given | engine.found.get("sampler", {})


def _cloud(row: dict) -> dict:
    """The connection has everything. What the entry says of it beside has to be the same."""
    if row.keys() - _COMMON - {"cloud_connection"}:
        raise ValueError
    values = cloud.profile(cloud.read(cloud.home(), row["cloud_connection"]))
    if any(values[name] != row[name] for name in _COMMON - {"id", "name"}):
        raise ValueError
    del values["contexts_unsaid"]
    return values


def _settings(row: dict) -> dict:
    if not isinstance(row, dict) or type(row["context_tokens"]) is not int:
        raise ValueError
    if not context_limits.MIN_WINDOW <= row["context_tokens"] <= context_limits.MAX_WINDOW:
        raise ValueError
    for key, value in row.items():
        if key not in _NOT_TEXT and (
            not isinstance(value, str) or not value.isprintable() or not value.strip()
        ):
            raise ValueError
    if row["inference"] == "managed":
        return _managed(row)
    if row["inference"] in ("cloud", "cloud-vision"):
        return _cloud(row)
    if (
        row["inference"] not in ("openai", "openai-vision")
        or row.keys() - _COMMON - {"max_output_tokens"} - _ENGINE
    ):
        raise ValueError
    return endpoint.profile(
        row["server_url"],
        row["model"],
        row["context_tokens"],
        row["inference"] == "openai-vision",
        max_output_tokens=row.get("max_output_tokens"),
    ) | {"line_role": "user", **_own_engine(row)}  # (many templates refuse a later system message)


def _template(values: dict) -> str:
    return "".join(f"{key} = {_toml(value)}\n" for key, value in sorted(values.items()))


def label(text: str) -> str:
    """A name for an entry, made of any text so that _label takes it."""
    name = re.sub(r"\s+", " ", re.sub(r"[^\w .()+-]", " ", text)).strip()[:100].strip()
    good = re.match(r"\w", name) and not name.casefold().startswith(_NO_NAMES)
    return name if good else f"Model {name}"[:100].strip()


def _label(row: dict) -> tuple[str, str]:
    """(id, name) of an entry."""
    name = row["name"]
    if name != name.strip() or not re.fullmatch(r"\w[\w .()+-]{0,119}", name):
        raise ValueError
    if name.casefold().startswith(_NO_NAMES):
        raise ValueError
    handle = row.get("id", hashlib.sha256(name.encode()).hexdigest()[:32])
    if not re.fullmatch("[0-9a-f]{32}", handle):
        raise ValueError
    return handle, name


def _profile(row: dict) -> tuple[dict, str]:
    values = _settings(row)
    handle, name = _label(row)
    settings = Settings(Path("data"), Path("world"), lock_settings=True, **values)
    if settings.cloud:
        cloud.check(settings)
    elif settings.external_inference:
        endpoint.validate(settings)
    else:
        context_limits.check(settings)
        if settings.strata_config:
            LlamaServer(settings).command()
    text = _template(values)

    payload = json.dumps([handle, name, text, _settings_lock(settings, None)], sort_keys=True)
    return {
        "id": handle,
        "name": name,
        "revision": hashlib.sha256(payload.encode()).hexdigest(),
        "capabilities": {
            "managed": not settings.external_inference,
            "vision": settings.supports_images,
            **({"strata": True} if settings.strata_config else {}),
            **({"cloud": True} if settings.cloud else {}),
        },
        "context_tokens": settings.context_tokens,
        "context_verified": False,
    }, text


class ModelChoices:
    """One snapshot. A saved selection always requires both its ID and exact revision."""

    def __init__(self, catalog: str | None = None):
        self._profiles, self._problems = {}, {}
        if catalog is None:
            return
        try:
            if not isinstance(catalog, str) or len(catalog.encode()) > _MAX_BYTES:
                raise ValueError
            data = tomllib.loads(catalog)
            if set(data) != {"version", "profiles"} or type(data["version"]) is not int:
                raise ValueError
            rows = data["profiles"]
            if data["version"] != 1 or not isinstance(rows, list) or len(rows) > _MAX_PROFILES:
                raise ValueError
            names = set()
            for row in rows:
                key, name = _label(row)
                if name.casefold() in names or key in self._profiles or key in self._problems:
                    raise ValueError
                names.add(name.casefold())
                try:
                    self._profiles[key] = (*_profile(row), row)
                except FileNotFoundError as error:
                    self._problems[key] = Path(error.filename)
                except cloud.ConnectionProblem:
                    self._problems[key] = cloud.home() / f"{row.get('cloud_connection')}.json"
        except (KeyError, TypeError, ValueError, OverflowError, RuntimeError, OSError, LifeError):
            raise ModelChoiceError("Invalid host model catalog.") from None

    def choices(self) -> list[dict]:
        return [
            {**summary, "capabilities": summary["capabilities"].copy()}
            for summary, _, _ in self._profiles.values()
        ]

    def problems(self) -> dict[str, Path]:
        """The entries that cannot be used now, by id: which file is gone. Host only."""
        return dict(self._problems)

    def profiles(self) -> list[dict]:
        """The settings of every entry, private as `resolve`: to compare a run's with."""
        return [tomllib.loads(text) for _, text, _ in self._profiles.values()]

    def inspect(self, model_id: str, revision: str) -> dict:
        """Explicit owner request only. Check the pinned profile without loading a model."""
        approved = self.resolve(model_id, revision)
        row = self._profiles[model_id][2]
        try:

            values = _settings(row)
            if _template(values) != approved:
                raise ValueError
            settings = Settings(Path("data"), Path("world"), **values)
            if settings.cloud:
                return model_inspection.result("model_unconfirmed")
            if settings.external_inference:
                return model_inspection.external(settings)
            return model_inspection.files(settings)
        except (OSError, RuntimeError, KeyError, TypeError, ValueError, LifeError):
            status = "files_unavailable" if row["inference"] == "managed" else "unavailable"
            return model_inspection.result(status)

    def resolve(self, model_id: str, revision: str) -> str:
        """Private TOML for a fresh locked draft. Never send this to the browser."""
        if type(model_id) is str and type(revision) is str:
            entry = self._profiles.get(model_id)
            if entry and entry[0]["revision"] == revision:
                if entry[0]["capabilities"].get("strata"):
                    profile = tomllib.loads(entry[1])
                    try:
                        _strata_digest(Path(profile["strata_config"]), profile["strata_sha256"])
                    except LifeError:
                        raise ModelChoiceError("The Strata profile has changed.") from None
                if _ENGINE & self._profiles[model_id][2].keys():
                    try:
                        _own_engine(self._profiles[model_id][2])
                    except (OSError, ValueError):
                        raise ModelChoiceError("The engine's description has changed.") from None
                if "cloud_connection" in self._profiles[model_id][2]:
                    try:
                        _cloud(self._profiles[model_id][2])
                    except ValueError:
                        raise ModelChoiceError("The model's connection is not there.") from None
                return entry[1]
        raise ModelChoiceError("The model choice is missing or has changed.")
