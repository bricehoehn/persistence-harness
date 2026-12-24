"""The pictures of a cloud run's open context, kept as they were sent. Every request sends the whole
context again, and a provider that finds an earlier picture gone reads all of it at the full price
or refuses it (Settings.history_as_sent). So a picture's file has a second name here, in

    <data>\\sent-pictures\\<number of the context>\\

which stays when the first one is deleted. It takes no room of its own on the same drive. The folder
of an earlier context goes when the next one sends its first picture."""

import contextlib
import hashlib
import os
import shutil
from pathlib import Path

from .config import Settings

FOLDER = "sent-pictures"


def kept(s: Settings, context: int, messages: list[dict]) -> list[dict]:
    """The same messages, with the kept name of each picture that is there."""
    if not any(block["type"] == "image" for message in messages for block in message["content"]):
        return messages
    folder = s.data_dir / FOLDER / str(context)
    try:
        if not folder.is_dir():
            shutil.rmtree(folder.parent, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return messages
    return [
        message | {"content": [_kept(folder, block) for block in message["content"]]}
        for message in messages
    ]


def _kept(folder: Path, block: dict) -> dict:
    if block["type"] != "image":
        return block
    path = Path(block["path"])
    here = folder / f"{hashlib.sha256(str(path).encode()).hexdigest()[:32]}{path.suffix}"
    gone = here.with_suffix(".gone")
    if not here.exists() and not gone.exists():
        with contextlib.suppress(OSError):
            if not path.exists():
                gone.touch()
            else:
                _second_name(path, here)
    return block | {"path": str(here)} if here.exists() or gone.exists() else block


def _second_name(path: Path, here: Path) -> None:
    try:
        os.link(path, here)
    except OSError:
        new = here.with_suffix(".new")
        shutil.copyfile(path, new)
        os.replace(new, here)
