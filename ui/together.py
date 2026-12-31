"""Whether two runs can work at the same time on this computer.

Each needs a model that answers beside the other's: one that is reached over an address, as a cloud
model is, or the same engine as the other's, which both then use (harness/shared_engine.py). Two
engines are never started side by side, because each was fitted to the whole graphics card. Two
runs that have a computer need two different ones (Runs.beside in ui/runs.py looks at that), and
the two of a pair must agree on whether they take turns."""

import sys
import tomllib
from pathlib import Path

from harness import context_size, own_engine
from harness.life_folder import LifeError
from harness.model_choices import ModelChoiceError

SERVED, UNKNOWN = "served", ""
CLOUD, SERVER, BASALT, LLAMA, STARTED = "cloud", "server", "basalt", "llama-server", "started"


def engine_of(profile: dict) -> str:
    """What a run with these settings needs of this computer: SERVED for nothing, else its engine.
    UNKNOWN goes with none."""
    kind = profile.get("inference", "managed" if profile else None)
    if kind in ("cloud", "cloud-vision"):
        return SERVED
    if kind not in ("openai", "openai-vision"):
        return UNKNOWN
    if not (digest := profile.get("engine_sha256")):
        return SERVED
    try:
        engine = own_engine.read(Path(profile["engine_file"]), digest)
        if engine.start is None:
            return SERVED
        mode = profile.get("together")
        if sys.platform != "win32" or mode is not None and type(mode) is not bool:
            return UNKNOWN
        if mode is not None:
            own_engine.pair_line(engine, mode)
        return own_engine.sharing_digest(digest, mode)
    except (KeyError, OSError, TypeError, ValueError):
        return UNKNOWN


def engine_of_draft(models, draft) -> str:
    """As above, for a run that is still to be made. Nothing is written for this look."""
    try:
        profile = tomllib.loads(models.resolve(draft.model_id, draft.model_revision))
        pair = getattr(getattr(draft, "values", None), "two", None)
        if pair:
            profile["together"] = pair.together
        size, needs = draft.options.context_tokens, engine_of(profile)
        if needs in (SERVED, UNKNOWN) or not size or size == profile["context_tokens"]:
            return needs
        digest = context_size.engine_sized(profile, size)
        return own_engine.sharing_digest(digest, profile.get("together"))
    except (KeyError, LifeError, ModelChoiceError, OSError, TypeError, ValueError):
        return UNKNOWN


def unclear(profile: dict, together: bool) -> str:
    """What is wrong with the start line of this engine for two, in plain words, or nothing."""
    try:
        engine = own_engine.read(Path(profile["engine_file"]), profile["engine_sha256"])
        if engine.start is not None:
            own_engine.pair_line(engine, together)
    except own_engine.EngineFileError as error:
        return str(error)
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return ""


def kind(profile: dict, together: bool) -> str:
    """How the engine of these settings serves two models, for the words beside the choice: CLOUD,
    SERVER for one the person starts, and of those the harness starts BASALT or LLAMA, with which
    each model has the whole context size, or STARTED. UNKNOWN: it cannot be told."""
    if profile.get("inference") in ("cloud", "cloud-vision"):
        return CLOUD
    if profile.get("inference") not in ("openai", "openai-vision"):
        return UNKNOWN
    if not (digest := profile.get("engine_sha256")):
        return SERVER
    try:
        engine = own_engine.read(Path(profile["engine_file"]), digest)
        if engine.start is None:
            return SERVER
        name, *args = own_engine.pair_line(engine, together)
        name = Path(name).name.lower()
        if name == "basalt.exe" and args[:1] == ["serve"]:
            return BASALT
        whole = name == own_engine.LLAMA_SERVER and (together or own_engine.slots(args) == 1)
        return LLAMA if whole else STARTED
    except (KeyError, OSError, TypeError, ValueError):
        return UNKNOWN


def go(one: str, other: str) -> bool:
    return bool(one and other) and (SERVED in (one, other) or one == other)
