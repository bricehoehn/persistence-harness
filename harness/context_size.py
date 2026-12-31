"""The size of a model's context: how large it can be, and what has to follow when it is another one
than the model was tried with. For every kind of model of the list, from the settings that a run
has of it. Nothing is loaded here and nothing made ready anew, only settings change.

    most(values)                    the largest that the model was made for, 0 if that is not known
    resized(values, tried, size)    what else changes in the settings, beside the size itself"""

from pathlib import Path

from . import context_limits, gguf, own_engine
from .model_choices import STRATA_MOST, strata_sized


_FREE_MB = 1536

_PLACES = {"-ngl", "-ts", "-ot", "--moe-cache-mib", "-fit", "-fitt"}
_CONTEXT, _MODEL, _PICTURES, _EXPERTS = "-c", "-m", "--mmproj", "-ncmoe"


class SizeError(ValueError):
    """This size cannot be given. The words are the owner's."""


def external(values: dict) -> bool:
    """A local endpoint without a launcher profile. Its loaded size can change independently."""
    return (
        values.get("inference") in ("openai", "openai-vision")
        and not values.get("engine_file")
        and not values.get("strata_config")
        and not values.get("cloud_connection")
    )


def _after(args: list[str], flag: str) -> str:
    """The value behind this option, if it stands there once."""
    at = [n for n, arg in enumerate(args[:-1]) if arg == flag]
    return args[at[0] + 1] if len(at) == 1 else ""


def _engine(values: dict) -> own_engine.Engine | None:
    """An engine that the harness starts, if its line has a place for the size."""
    if not values.get("engine_file"):
        return None
    try:
        engine = own_engine.read(Path(values["engine_file"]), values.get("engine_sha256", ""))
    except own_engine.EngineFileError:
        return None
    args = engine.start["args"] if engine.start else []
    sized = any("{context}" in arg for arg in args)
    return engine if sized or _after(args, _CONTEXT) == str(engine.asks["context"]) else None


def files(values: dict) -> tuple[Path, Path | None] | None:
    """(the model's file, that for pictures), as far as the harness starts it. None: not known."""
    if values.get("inference", "managed") == "managed":
        model, vision = values.get("model_file"), values.get("vision_file")
    elif engine := _engine(values):
        args = engine.start["args"]
        model, vision = engine.start["model_file"] or _after(args, _MODEL), _after(args, _PICTURES)
    else:
        return None
    return (Path(model), Path(vision) if vision else None) if model else None


def most(values: dict) -> int:
    """As the model's own file says. For Strata that is the one made of the pack, which its engine
    goes by as well."""
    found = files(values)
    said = gguf.made_for(found[0]) if found else 0
    return said or (STRATA_MOST if values.get("strata_config") else 0)


def bytes_each(values: dict) -> float:
    """The bytes in which a .basalt model's engine keeps each value of a context, by its line, with
    what it keeps beside them: measured, 1.5 GiB for 131,072 tokens of Qwen4-35B-A3B in int8."""
    engine = _engine(values)
    kept = _after(engine.start["args"], "--kv") if engine else ""
    return {"int8": 1.2, "nvfp4": 0.6, "k8v4": 0.9}.get(kept, 2.4)


def choosable(values: dict) -> bool:
    """Whether a new run can be given another size. An engine that takes the size in its line can,
    also when its model's file does not say how large it can be: up to the size it was tried with."""
    return external(values) or _engine(values) is not None or most(values) > 0


def _placed_anew(args: list[str], pictures: Path | None) -> list[str]:
    """Without the places of the layers: the engine finds them itself when it starts, and leaves as
    much of the card free as was left free at the test."""
    kept, passed = [], False
    for arg in args:
        if not passed and arg not in _PLACES:
            kept.append(arg)
        passed = not passed and arg in _PLACES
    more = pictures.stat().st_size >> 20 if pictures else 0
    return [*kept, "-fitt", str(_FREE_MB + more)]


def _fixed(args: list[str]) -> bool:
    """Whether layers were placed on a card for one size."""
    return _after(args, "-fit") == "off" and _after(args, "-ngl") not in ("", "0")


def resized(values: dict, tried: int, size: int) -> dict:
    """How the layers were placed for the size that was tried also holds a smaller one. For a larger
    one the engine places them anew. SizeError, or an OSError: a file of the model is away."""
    if values.get("strata_config"):
        path, digest = strata_sized(
            Path(values["strata_config"]), size, max(STRATA_MOST, most(values))
        )
        return {"strata_config": str(path), "strata_sha256": digest}
    if values.get("inference", "managed") != "managed":
        return _own(values, size)
    args = values.get("server_args") or []
    if size <= tried or not _fixed(args):
        return {}
    vision = values.get("vision_file")
    return {
        "server_args": _placed_anew(args, Path(vision) if vision else None),
        "cpu_moe_layers": 0,
    }


def _own(values: dict, size: int) -> dict:
    """The same engine with another size in its line, under the yes that was given for it: the
    program and every file it names are the same ones, and only numbers of the line change."""
    if (engine := _engine(values)) is None or size == engine.asks["context"]:
        return {}
    try:
        path, digest = own_engine.changed(
            Path(values["engine_file"]).parent, engine, *_sized(values, engine, size)
        )
    except own_engine.EngineFileError as error:
        raise SizeError(str(error)) from None
    return {"engine_file": str(path), "engine_sha256": digest}


def engine_sized(values: dict, size: int) -> str:
    """The hash of the engine that `resized` would write for this size. Writes nothing."""
    engine = _engine(values)
    if engine is None or size == engine.asks["context"]:
        return values.get("engine_sha256") or ""
    return own_engine.sized(engine, *_sized(values, engine, size)).digest


def _sized(values: dict, engine: own_engine.Engine, size: int) -> tuple[dict, dict]:
    before, args = engine.asks["context"], list(engine.start["args"])
    if size > before and _fixed(args):
        args = _placed_anew(args, (files(values) or (None, None))[1])
        if _after(args, _EXPERTS):
            args[args.index(_EXPERTS) + 1] = "0"
    if _after(args, _CONTEXT) == str(before):
        args[args.index(_CONTEXT) + 1] = str(size)
    return {**engine.asks, "context": size}, {**engine.start, "args": args}


def check(size: object, most_: int) -> int:
    """This size as it was asked for. SizeError says which can be chosen."""
    if type(size) is not int or not context_limits.MIN_WINDOW <= size <= most_:
        raise SizeError(
            f"Choose a whole number from {context_limits.MIN_WINDOW:,} to {most_:,} tokens."
        )
    return size
