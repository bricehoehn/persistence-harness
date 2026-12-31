"""What a model file on this PC is, what belongs to it, and how well it suits this PC. Only looks.

    look(path, parts)       a file or a folder: a model of the program's own list that lies there,
                            or one of the user's own with the files that belong to it
    need_of(part, parts)    what a model of the list needs of a PC
    fits(need, looks)       "fits", "slower" or "too big", with the figures behind it. Advice only:
                            nothing is refused because of it
    lists(folder)           the models in a folder, for choosing one

Only the heads of files are read: a GGUF says there what it holds, and a .strata where its sections
lie. So a half file is found before anything is done with it."""

import mmap
import os
import re
import struct
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from app import fetch, hardware
from harness import context_limits, gguf
from harness.fixture_targets import direct
from harness.model_choices import label

ENDINGS = (".gguf", ".strata")

BESIDE = {
    "tokenizer": "strata-tokenizer",
    "draft": "strata-draft",
    "pictures": "strata-pictures",
    "words": "strata-ple",
}
TITLES = {
    "model": "The model",
    "draft": "Draft layer: writes faster with it",
    "words": "Word table",
    "pictures": "For seeing pictures",
    "tokenizer": "Tokenizer",
}
TOKENIZER = ("tokenizer.json", "tokenizer_config.json", "chat_template.jinja")
TOKENIZER += ("generation_config.json",)
DEEP, MOST_ENTRIES = 5, 20_000
CARD_GB, LARGE_CARD_GB = 11.5, 23.5
SMALL_PACK_GB, PACK_GB = 20, 15.3
PACK_BESIDE_GB, BESIDE_FOR_EACH_GB = 7.6, 0.26
SPARE_GB, CACHE_GB = 1.5, 3.0
CONTEXT = 128_000


LISTED_MOST, LISTED_TOKEN = 1_048_576, 10_240
_PIECE = re.compile(r"(.+)-(\d{5})(-of-(\d{5}))\.gguf", re.I)
_MOST_VALUES, _MOST_TENSORS, _MOST_DIMENSIONS = 100_000, 1_000_000, 8

_FORMS = {0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20), 6: (32, 22), 7: (32, 24), 8: (32, 34)}
_FORMS |= {10: (256, 84), 11: (256, 110), 12: (256, 144), 13: (256, 176), 14: (256, 210)}
_FORMS |= {20: (32, 18), 23: (256, 136), 30: (1, 2)}
STRATA, SECTIONS, SECTION = b"STRATA\0\1", 0x20, 64
_PICTURES, _LAYER, _DRAFT_LAYERS = 3, 256 * 32, 8
HALF = "is not whole: it ends too early. Load it once more, or copy it again."


class NotAModel(ValueError):
    """This cannot be used, and why, in words for the user."""


class Need(NamedTuple):
    """What a model takes of a PC, in GB. `card`: what the graphics card needs for good speed."""

    model: float
    pictures: float
    beside: float | None
    card: float
    split: bool = False


@dataclass(frozen=True)
class Found:
    kind: str
    name: str
    need: Need
    part: str = ""
    own: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    others: dict = field(default_factory=dict)





@lru_cache(maxsize=256)
def _gguf(path: Path, _stamp: tuple) -> gguf.Head:
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:4] != b"GGUF":
            raise NotAModel(f"{path.name} is no model. It only has the name of one.")
        read = gguf.Reader(data)
        read.at = 8
        try:
            return _head(read, len(data))
        except (struct.error, ValueError, KeyError):
            raise NotAModel(f"{path.name} {HALF}") from None


def _head(read: gguf.Reader, whole: int) -> gguf.Head:
    tensors, count = read.take("Q"), read.take("Q")
    if tensors > _MOST_TENSORS or count > _MOST_VALUES:
        raise ValueError
    values = {}
    for _ in range(count):
        name = read.text()
        values[name] = read.value(read.take("I"))
    places = []
    for _ in range(tensors):
        name, dimensions = read.text(), read.take("I")
        if dimensions > _MOST_DIMENSIONS:
            raise ValueError
        held = 1
        for _ in range(dimensions):
            held *= read.take("Q")
        form = read.take("I")
        places.append((read.take("Q"), name, held, form))
    step = values.get("general.alignment") or 32
    start = -(-read.at // step) * step
    places.sort()
    ends = [place[0] for place in places[1:]] + [whole - start]
    sizes = {}

    for (at, name, held, form), end in zip(places, ends[: len(places)], strict=True):
        block, size = _FORMS.get(form, (1, 0))
        if start + at + held // block * size > whole:
            raise ValueError
        sizes[name] = end - at
    return gguf.Head(values, sizes)





def _strata_role(path: Path) -> str:
    whole = path.stat().st_size
    with path.open("rb") as file:
        head = file.read(4096)
    try:
        if not head.startswith(STRATA):
            raise NotAModel(f"{path.name} is not a Strata file.")
        _flags, profile, count = struct.unpack_from("<IHH", head, 8)
        places = [
            struct.unpack_from("<QQ", head, SECTIONS + number * SECTION) for number in range(count)
        ]
        if not places or max(at + size for at, size in places) > whole:
            raise ValueError
        if profile == _PICTURES:
            return "pictures"
        return "model" if places[3][1] >= _LAYER * _DRAFT_LAYERS else "draft"
    except (struct.error, IndexError, ValueError) as error:
        if isinstance(error, NotAModel):
            raise
        raise NotAModel(f"{path.name} {HALF}") from None





def pieces(file: Path) -> list[Path]:
    """This file, and the others of a model that comes in several."""
    first = _PIECE.fullmatch(file.name)
    if first is None:
        return [file]
    count = range(1, int(first[4]) + 1)
    return [file.with_name(f"{first[1]}-{number:05}{first[3]}.gguf") for number in count]


def stamp(file: Path) -> tuple:
    """Its size and time; nothing when it is not there."""
    try:
        at = file.stat()
    except OSError:
        return ()
    return at.st_size, at.st_mtime_ns


def role(path: Path) -> str:
    """What this file is: "model" or one of BESIDE. NotAModel for anything else."""
    try:
        if path.suffix.lower() == ".strata":
            return _strata_role(path)
        head = _gguf(path, stamp(path))
    except (OSError, ValueError) as error:
        if isinstance(error, NotAModel):
            raise
        raise NotAModel(f"{path.name} cannot be read.") from None
    kind = head.values.get("general.architecture")
    if head.values.get("general.type") == "adapter":
        raise NotAModel(f"{path.name} only changes another model (a LoRA). It is no model itself.")
    if kind is None and _PIECE.fullmatch(path.name):
        raise NotAModel(f"This is a later piece. Choose the first: {pieces(path)[0].name}.")
    if kind is None:
        raise NotAModel(f"{path.name} does not say which model it holds.")
    return {"clip": "pictures", "strata-ple": "words"}.get(kind, "model")


def name_of(file: Path) -> str:
    """A name for the list, from the file's own."""
    first = _PIECE.fullmatch(file.name)
    return label((first[1] if first else file.stem).strip(" .-_"))


def local(text: str) -> Path:
    """A full path on a drive of this PC. NotAModel otherwise."""
    path = Path(text.strip().strip('"')) if text.isprintable() else None
    if path is None or not re.fullmatch("[A-Za-z]:", path.drive) or not path.root:
        raise NotAModel("Give the full path, beginning with its drive, like D:\\Models.")
    if ".." in path.parts:
        raise NotAModel('The path may not hold "..".')
    return path


def _walk(folder: Path, deep: int) -> Iterator[Path]:
    """The files in it and below, nearest first. Links are not followed."""
    level, left = [folder], MOST_ENTRIES
    for _ in range(deep + 1):
        below = []
        for one in level:
            with suppress(OSError), os.scandir(one) as entries:
                for entry in sorted(entries, key=lambda entry: entry.name.lower()):
                    left -= 1
                    if left < 0:
                        return
                    if entry.is_symlink() or entry.is_junction():
                        continue
                    if entry.is_dir():
                        below.append(Path(entry.path))
                    else:
                        yield Path(entry.path)
        level = below


def lists(folder: Path) -> list[Path]:
    """The models in this folder and below: no pieces but the first, and nothing that only belongs
    to one. A file that is not whole is among them: choosing it says so."""
    found = []
    for path in _walk(folder, DEEP):
        piece = _PIECE.fullmatch(path.name)
        if path.suffix.lower() not in ENDINGS or (piece and int(piece[2]) != 1):
            continue
        try:
            if role(path) == "model":
                found.append(path)
        except NotAModel as error:
            if HALF in str(error):
                found.append(path)
    return found





def look(path: Path, parts: dict) -> Found:
    """`path`: a file, or a folder with one model in it. NotAModel says why nothing comes of it."""
    if path.is_dir():
        if found := _offered_in(path, parts):
            return found
        models = lists(path)
        if len(models) != 1:
            names = ", ".join(file.name for file in models[:6])
            raise NotAModel(
                f"There are several models in this folder: {names}. Choose one of them."
                if models
                else "There is no model in this folder (a file ending in .gguf or .strata)."
            )
        path = models[0]
    elif not path.is_file():
        raise NotAModel(f"There is no such file: {path}")
    if path.suffix.lower() not in ENDINGS:
        raise NotAModel("A model file ends in .gguf or .strata. This one does not.")
    if found := _offered_in(path.parent, parts, path):
        return found
    if (kind := role(path)) != "model":
        raise NotAModel(
            f"{path.name} is not a model but belongs to one: {TITLES[kind].lower()}. Choose the"
            " model itself; this one is then found beside it."
        )
    return _strata(path) if path.suffix.lower() == ".strata" else _llama(path)


def _offered_in(folder: Path, parts: dict, file: Path | None = None) -> Found | None:
    """A model of the program's list whose own files all lie here; of several the largest."""
    good = []
    for name, part in parts.items():
        if not name.startswith("model-"):
            continue
        there = [fetch.lying(spec, folder) for spec in part["files"]]
        if all(there) and (file is None or file in there):
            good.append((sum(spec["size"] for spec in part["files"]), name))
    if not good:
        return None
    name = max(good)[1]
    title = parts[name]["title"].removeprefix("Model ")
    own = {
        one: str(folder)
        for one in (name, *parts[name]["needs"])
        if all(fetch.lying(spec, folder) for spec in parts[one]["files"])
    }
    return Found("offered", title, need_of(name, parts), name, own)


def _nearest(model: Path, files: list[Path]) -> list[Path]:
    """Those first whose name begins most like the model's, then those that lie nearest."""

    def alike(file: Path) -> tuple:
        shared = len(os.path.commonprefix([file.name.lower(), model.name.lower()]))
        return -shared, len(file.parts), file.name.lower()

    return sorted(files, key=alike)


def _strata(model: Path) -> Found:
    there: dict[str, list[Path]] = {name: [] for name in BESIDE}
    for path in _walk(model.parent, 1):
        if path.name == TOKENIZER[0]:
            if all((path.parent / name).is_file() for name in TOKENIZER):
                there["tokenizer"].append(path.parent)
        elif path != model and path.suffix.lower() in ENDINGS:
            with suppress(NotAModel):
                if (kind := role(path)) != "model":
                    there[kind].append(path)

    there["pictures"] = [one for one in there["pictures"] if one.suffix.lower() == ".strata"]
    return _with(Found("strata", name_of(model), _pack_need(model)), model, there)


def _llama(model: Path) -> Found:
    if lacking := [piece.name for piece in pieces(model) if not piece.is_file()]:
        raise NotAModel(f"The model comes in several files. Not found: {', '.join(lacking)}.")
    pictures = []
    for path in _walk(model.parent, 0):
        if path != model and path.suffix.lower() == ".gguf":
            with suppress(NotAModel):
                pictures += [path] if role(path) == "pictures" else []
    vision = _nearest(model, pictures)[:1]
    found = Found("gguf", name_of(model), _gguf_need(model, *vision))
    return _with(found, model, {"pictures": pictures})


def _with(found: Found, model: Path, there: dict) -> Found:
    ordered = {kind: _nearest(model, files) for kind, files in there.items() if files}
    files = {"model": model} | {kind: files[0] for kind, files in ordered.items()}
    others = {kind: files[1:] for kind, files in ordered.items() if len(files) > 1}
    return Found(found.kind, found.name, found.need, files=files, others=others)


def plain(file: Path) -> bool:
    """Whether the very file lies there: Strata takes none through a link, nor one that has a
    second name somewhere."""
    try:
        return direct(file)
    except (OSError, ValueError):
        return False





def _gb(size: float) -> float:
    return size / hardware.GB


def _pack_need(model: Path, pictures_gb: float = 0.9) -> Need:
    held = model.stat().st_size / 1e9
    beside = max(PACK_BESIDE_GB, PACK_BESIDE_GB + (held - PACK_GB) * BESIDE_FOR_EACH_GB)
    card = CARD_GB if held <= SMALL_PACK_GB else LARGE_CARD_GB
    return Need(held, pictures_gb, round(beside, 1), card, split=True)


def _gguf_need(model: Path, vision: Path | None = None) -> Need:
    """By what the file itself says. What the engine may leave in memory without much loss are the
    experts, of which only a few work at a time, and a table of words."""
    heads = [_gguf(piece, stamp(piece)) for piece in pieces(model)]
    whole, aside = sum(piece.stat().st_size for piece in pieces(model)), 0
    for name, size in (item for head in heads for item in head.sizes.items()):
        aside += size if "_exps" in name or name.startswith("per_layer_token") else 0
    context, pictures = _context_gb(heads[0]), _gb(vision.stat().st_size) if vision else 0.0
    split = aside > whole / 4
    card = _gb(whole - (aside if split else 0)) + pictures + (context or 0) + SPARE_GB
    return Need(_gb(whole), pictures, context, round(card + CACHE_GB * split, 1), split)


def _context_gb(head: gguf.Head, tokens: int = CONTEXT) -> float | None:
    """The memory of a full context of this size, no larger than the model was made for."""
    each = head.token_bytes()
    return round(_gb(each * min(tokens, head.told("context_length", tokens))), 1) if each else None


def context_of(found: Found) -> tuple[int, int]:
    """(the largest context this model was made for, the bytes of each token of one). A file that
    does not say how much it holds is taken for one of the usual size."""
    if found.kind != "gguf":
        return LISTED_MOST, LISTED_TOKEN
    head = _gguf(found.files["model"], stamp(found.files["model"]))
    return head.told("context_length") or context_limits.REFERENCE, head.token_bytes()


def with_context(need: Need, each: int, tokens: int) -> Need:
    """The same model with a context of this size, where that is larger than the figures are for."""
    if tokens <= CONTEXT or not each:
        return need
    more = _gb(each * (tokens - CONTEXT))
    beside = _gb(each * CONTEXT) if need.beside is None else need.beside
    return need._replace(beside=round(beside + more, 1), card=round(need.card + more, 1))


def rooms(need: Need, each: int, looks: dict) -> dict:
    """What a context takes on this PC, for whoever chooses its size: `each` token in bytes, with
    how many the memory is full (`room`), and with how many the graphics card (`card_room`). Advice
    only, and nothing where it is not known."""
    if not each:
        return {}
    found, card = fits(need, looks), hardware.best_card(looks["graphics"])
    counted = 0 if need.beside is None else CONTEXT

    def tokens(left: float, before: int) -> int:
        return max(0, before + int(left * hardware.GB / each))

    out = {"each": each}
    if found["have_gb"] is not None and looks["graphics"] is not None:
        out["room"] = tokens(found["have_gb"] - found["need_gb"], counted)
        if card and card["memory_gb"] >= need.card:
            out["card_room"] = tokens(card["memory_gb"] - need.card, CONTEXT)
    return out


def card_rooms(parts: dict, each: int, looks: dict) -> dict:
    """`rooms` for a .basalt model. Its engine keeps the contexts on the graphics card, beside every
    part of the model that has to be there; the experts take what is left."""
    if not each:
        return {}
    out, card = {"each": each}, hardware.best_card(looks["graphics"])
    if card:
        aside = ("experts", "gguf", "meta", "tokenizer", "vision")
        kept = (n for name, n in parts.items() if re.split(r"[/.]", name)[0] not in aside)
        left = card["memory_gb"] - _gb(sum(kept)) - SPARE_GB
        out["room"] = max(0, int(left * hardware.GB / each))
    return out


def need_of(name: str, parts: dict) -> Need:
    part, vision = parts[name], "strata-pictures"
    if part.get("engine") != "strata":
        vision = "vision"
    pictures = _gb(sum(spec["size"] for spec in parts[vision]["files"]))
    held = part.get("held_gb") or _gb(sum(spec["size"] for spec in part["files"]))
    return Need(held, pictures, part.get("beside_gb"), part.get("card_gb", CARD_GB), split=True)


def fits(need: Need, looks: dict) -> dict:
    """`looks`: hardware.look(). Counted with all of the card: what holds it now, a run maybe, is
    not there when this model works."""
    cards, memory = looks["graphics"], looks["memory"]["usable_gb"]
    whole = None if cards is None else [{**card, "free_gb": None} for card in cards]
    found = hardware.memory_sum(memory, whole, need.model, need.pictures, need.beside)
    card, have, wanted = hardware.best_card(cards), found["have_gb"], found["need_gb"]
    level, text = "fits", "Fits your graphics card."
    if have is None or cards is None:
        level, text = "unknown", "Whether it suits this PC is not known: the look at it failed."
    elif wanted > have:
        level = "too big"
        text = (
            f"Very slow or too big for this PC: it needs about {wanted:.0f} GB of memory and"
            f" graphics memory together, and here are {have:.0f} GB."
        )
    elif card is None:
        level, text = "slower", "Slower: without a graphics card the processor does all of it."
    elif card["memory_gb"] < need.card:
        level = "slower"
        text = (
            f"Slower: it wants a graphics card with {need.card:.0f} GB, yours has"
            f" {card['memory_gb']:.0f} GB. The rest of it stays in the PC's memory."
        )
    elif need.split:
        text = "Fits your graphics card: it holds what is used most, the memory the rest."
    numbers = [{"what": what, "gb": gb} for what, gb in found["items"]]
    return {
        "level": level,
        "text": text,
        "numbers": numbers,
        "need_gb": wanted,
        "have_gb": have,
        "card_gb": card["memory_gb"] if card else 0,
    }
