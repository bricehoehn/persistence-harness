"""What another AI wrote (archive kind peer_in), in the training data of a run. It is never given as
this model's own words: a part of a reply that repeats it is left out, whatever is chosen. Without the
owner's choice it is also left out wherever the model was shown it."""

from __future__ import annotations

import sqlite3
from typing import Any

from .. import archive as A
from .training import OwnMessages

NO_TEXT = "[a text from another AI was left out]"
READ = "link_read"


class OtherAI(OwnMessages):
    MARK = NO_TEXT
    PREFIXES = ("> ", "| ")

    def of_result(self, name: str | None, given: dict | None, text: str) -> str:
        if name == READ and text.startswith("[text from the other AI"):
            return f"{text.partition(chr(10))[0]}\n{NO_TEXT}"
        return self.left_out(text)

    def of_line(self, text: str) -> str:
        return self.left_out(text)

    def repeated_in(self, block: dict) -> bool:
        """Whether a part of the model's own reply holds a row of the other AI's words."""
        kind = block["type"]
        if kind in ("text", "thinking"):
            return self.left_out(block[kind]) != block[kind]
        return kind == "tool_use" and any(self.left_out(t) != t for t in _texts(block["input"]))

    def repeated_in_fix(self, fix: dict) -> bool:
        """Whether what the model itself wrote in it does: its thinking and its calls."""
        calls = [fix["failed_call"], fix["working_call"], *fix.get("calls_between", ())]
        own = [fix["thinking_between"], *(t for call in calls for t in _texts(call["arguments"]))]
        return any(self.left_out(text) != text for text in own)


def _texts(value: Any) -> list[str]:
    if type(value) is str:
        return [value]
    inner = value.values() if type(value) is dict else value if type(value) is list else ()
    return [text for one in inner for text in _texts(one)]


class Both:
    """The owner's messages and the other AI's texts left out, one after the other."""

    def __init__(self, *parts: OwnMessages):
        self.parts = parts

    def left_out(self, text: str) -> str:
        for part in self.parts:
            text = part.left_out(text)
        return text

    def of_result(self, name: str | None, given: dict | None, text: str) -> str:
        for part in self.parts:
            text = part.of_result(name, given, text)
        return text

    def of_line(self, text: str) -> str:
        for part in self.parts:
            text = part.of_line(text)
        return text


def of(db: sqlite3.Connection) -> OtherAI | None:
    """None for a run without any: nothing of it is changed then."""
    rows = db.execute("SELECT id, text FROM items WHERE kind=?", (A.PEER_IN,)).fetchall()
    texts = [(row[0], row[1]) for row in rows if type(row[1]) is str]
    return OtherAI(texts) if texts else None
