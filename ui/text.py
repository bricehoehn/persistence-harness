"""Text of the model's (and of pages the model read) made harmless for the page: control
characters and the characters that reorder text are shown as visible codes,
never acted on. The page itself shows every text as text, never as HTML."""
from __future__ import annotations

import json
from typing import Any

from harness.control import BIDI as _BIDI, for_terminal


def harmless(text: str) -> str:
    """Control characters other than new line and tab shown as \\xNN, U+2028, U+2029 and
    direction marks as \\uXXXX (the same rule as the owner's terminal, plus the marks)."""
    return _BIDI.sub(lambda m: f"\\u{ord(m.group()):04x}", for_terminal(text))


def clip(text: str, limit: int) -> tuple[str, bool]:
    """At most `limit` characters, and whether anything was cut."""
    return (text, False) if len(text) <= limit else (text[:limit], True)


def to_json(value: Any) -> bytes:
    """JSON for the page. <, > and & are written as \\u escapes, so nothing in
    a reply can ever be read as markup, whatever reads it. Half of a surrogate pair, which no
    text for the page can hold, becomes "?"."""
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (raw.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .encode("utf-8", "replace"))
