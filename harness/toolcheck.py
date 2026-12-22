"""Strict checking of a tool call before it runs.

Every tool takes a flat set of named arguments. A call that does not fit is not
run and not repaired: the reply says exactly what was wrong and what a correct
call looks like, so the next try can be right.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Optional



UNREADABLE = "arguments_as_written"




MAX_DEPTH = 32


_SIGNS = re.compile(r'["\\\[\]{}]')
_SURROGATE = re.compile("[\ud800-\udfff]")

_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*(\\u[0-9a-fA-F]{4})")

_PIECE = re.compile(r"\\u[0-9a-fA-F]{4}|\\.|.", re.S)


def _shape(raw: str) -> tuple[int, bool]:
    """How deeply the JSON text `raw` nests, and whether it is closed (every bracket opened
    outside a string closed again, none closed before it was opened, no string left open),
    without parsing it: one pass over its quotes, backslashes and brackets, so the time grows
    with the length alone, whatever the text (a string left open by a cut, many escaped
    quotes). Brackets inside strings do not count; neither do those of a string left open."""
    deepest = depth = 0
    in_string = below = False
    escaped = -1
    for m in _SIGNS.finditer(raw):
        at = m.start()
        if at == escaped:
            continue
        sign = m.group()
        if in_string:
            if sign == "\\":
                escaped = at + 1
            elif sign == '"':
                in_string = False
        elif sign == '"':
            in_string = True
        elif sign in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif sign in "]}":
            depth -= 1
            below = below or depth < 0
    return deepest, not in_string and not below and depth == 0


def depth(raw: str) -> int:
    """How deeply the JSON text `raw` nests, counted without parsing it (_shape)."""
    return _shape(raw)[0]


def closed(raw: str) -> bool:
    """Whether every bracket the JSON text `raw` opens (outside strings) is closed again, and
    no string is left open: text that arrived in full, however deep (_shape)."""
    return _shape(raw)[1]


def _lone_half(value: Any) -> Optional[str]:
    """The first lone half of a surrogate pair (U+D800 to U+DFFF) in a parsed value's keys
    and strings, or None. A JSON reader gives one for an escape such as "\\ud800" with no
    other half; it cannot be written as UTF-8 (the archive refuses it)."""
    todo = [value]
    while todo:
        v = todo.pop()
        if isinstance(v, str):
            found = _SURROGATE.search(v)
            if found:
                return found.group()
        elif isinstance(v, dict):
            todo.extend(v.keys())
            todo.extend(v.values())
        elif isinstance(v, list):
            todo.extend(v)
    return None


def written(raw: str) -> str:
    """`raw` with any lone half of a surrogate pair in the text itself (only a server that
    misbehaves sends one unescaped) written as its JSON escape, so it can be stored; text
    without one is returned unchanged."""
    return _SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", raw)


def _finite_number(text: str) -> float:
    """Reject non-JSON constants and exponents that overflow during parsing."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number outside the finite range")
    return value


def _parsed(raw: str) -> Any:
    """`raw` read as JSON, or None when it cannot be (too deep included)."""
    if depth(raw) > MAX_DEPTH:
        return None
    try:
        return json.loads(raw, parse_constant=_finite_number, parse_float=_finite_number)
    except (ValueError, RecursionError):
        return None


def _repeated(raw: str) -> Optional[str]:
    """The first name the JSON object `raw` gives more than once at its own level (not inside
    a value), or None: also for text that is not such an object or cannot be read (_parsed)."""
    if depth(raw) > MAX_DEPTH:
        return None
    outer: list = []

    def pairs(found: list) -> dict:
        outer[:] = [found]
        return dict(found)
    try:
        if not isinstance(json.loads(raw, object_pairs_hook=pairs), dict):
            return None
    except (ValueError, RecursionError):
        return None
    seen: set = set()
    for name, _ in outer[0]:
        if name in seen:
            return name
        seen.add(name)
    return None


def read_arguments(raw: str, strictly: bool = False) -> Any:
    """A call's arguments as the model wrote them (the JSON text): the named values, or,
    when they are not a JSON object, nest deeper than MAX_DEPTH, contain nonfinite numbers
    or hold a lone half of a surrogate pair, {UNREADABLE: the text as written}. Never raises.
    With Settings.arguments_read_strictly, also kept as written when they name an argument more
    than once, or name UNREADABLE alone (so the record cannot be taken for one kept as
    written: check tells them apart)."""
    if not raw.strip():
        return {}
    inputs = _parsed(raw)
    if not isinstance(inputs, dict) or _lone_half(inputs) is not None \
            or strictly and (list(inputs) == [UNREADABLE] or _repeated(raw) is not None):
        return {UNREADABLE: written(raw)}
    return inputs


def _half_as_written(raw: str) -> Optional[str]:
    """For arguments kept as written because they hold a lone half of a surrogate pair: that
    half's escape as the model wrote it ("\\ud800"); else None."""
    inputs = _parsed(raw)
    half = _lone_half(inputs) if isinstance(inputs, dict) else None
    if half is None:
        return None
    for m in _ESCAPE.finditer(raw):
        if int(m.group(1)[2:], 16) == ord(half):
            return m.group(1)
    return f"\\u{ord(half):04x}"





NO_NUL = frozenset({("shell", "command"), ("set_watch", "command")})

_TYPE_WORDS = {"string": "text", "integer": "a whole number", "number": "a number",
               "boolean": "true or false"}


def _fits(value: Any, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    if kind == "integer":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if kind == "number":
        return isinstance(value, (int, float))
    return False


def _describe(spec: dict) -> str:
    if "enum" in spec:


        return "one of " + ", ".join(echo(v) if " " in str(v) else str(v)
                                     for v in spec["enum"])
    words = _TYPE_WORDS[spec["type"]]
    if spec["type"] == "string" and spec.get("max_length") is not None:
        return f"{words} of at most {spec['max_length']:,} characters"
    lo, hi = spec.get("minimum"), spec.get("maximum")
    if lo is not None and hi is not None:
        return f"{words} from {lo} to {hi}"
    if lo is not None:
        return f"{words}, at least {lo}"
    if hi is not None:
        return f"{words}, at most {hi}"
    return words


def echo(value: Any, limit: int = 200, strict: bool = False) -> str:
    """Something the model supplied (a value, an argument's name, a tool's name), as a refusal
    shows it: written as JSON, so a line break in it stays "\\n" and nothing of it can
    start a line of its own; at most `limit` characters. `strict` (Settings.quoted_in_lines):
    U+2028, U+2029, U+0085 and the other characters JSON leaves raw that break a line by some
    count, or are controls, escaped too (text.escaped, the one rule of text.held); and one cut
    short is cut between escapes, never inside one, with a text's closing quotation mark kept
    and "..." after it."""
    shown = json.dumps(value, ensure_ascii=False)
    if not strict:
        return shown if len(shown) <= limit else shown[:limit - 3] + "..."
    from .text import escaped
    shown = escaped(shown)
    if len(shown) <= limit:
        return shown
    closing = '"' if isinstance(value, str) else ""
    room, kept = limit - 3 - len(closing), 0
    for piece in _PIECE.finditer(shown, 0, len(shown) - len(closing)):
        if piece.end() > room:
            break
        kept = piece.end()
    return shown[:kept] + closing + "..."


def example(definition: dict, *, complete_only: bool = True) -> str | None:
    """Example arguments from the definition. Only earlier runs show partial examples."""
    schema = definition["input_schema"]
    required = schema.get("required", [])
    props = schema["properties"]
    shown = {
        name: spec["example"]
        for name, spec in props.items()
        if name in required and "example" in spec
    }
    if complete_only and any(name not in shown for name in required):
        return None
    if props and not shown:
        return None
    return json.dumps(shown, ensure_ascii=False)


def check(definition: dict, inputs: Any, strict: bool = False,
          strictly: bool = False) -> Optional[str]:
    """None if the call fits the tool's definition, else what to fix. `strict`: values echoed
    as echo's `strict` writes them (Settings.quoted_in_lines). `strictly`: arguments kept as
    written by read_arguments' `strictly` (Settings.arguments_read_strictly) that read as named
    values are checked as read, a name given more than once said."""
    name = definition["name"]
    schema = definition["input_schema"]
    props: dict[str, dict] = schema["properties"]
    problems: list[str] = []

    readable = isinstance(inputs, dict) and list(inputs) != [UNREADABLE]
    if isinstance(inputs, dict) and not readable:


        raw = str(inputs[UNREADABLE])
        half = _half_as_written(raw)
        whole = _parsed(raw) if strictly and half is None else None
        if half is not None:
            detail = (
                "but part of one character is missing"
                if strictly
                else "half of a character pair without its other half"
            )
            problems.append(
                f"the arguments hold {half}, {detail}; what arrived was: {echo(raw, strict=strict)}"
            )
            inputs = {}
        elif isinstance(whole, dict):



            repeated = _repeated(raw)
            if repeated is not None:
                problems.append(f"the argument {echo(repeated, strict=strict)} is given "
                                f"more than once")
            inputs, readable = whole, True
        else:
            problems.append(f"the arguments could not be read as a set of named values; "
                            f"what arrived was: {echo(raw, strict=strict)}")
            inputs = {}
    elif not isinstance(inputs, dict):
        problems.append("the arguments must be a set of named values")
        inputs = {}
    for key in inputs:
        if key not in props:

            problems.append(f'there is no argument {echo(str(key), strict=strict)} (the arguments are: '
                            f'{", ".join(props) or "none"})')
    for key in schema.get("required", []):
        if readable and key not in inputs:
            problems.append(f'"{key}" is missing ({_describe(props[key])})')
    for key, value in inputs.items():
        spec = props.get(key)
        if spec is None:
            continue
        shown = echo(value, 60, strict)
        if "enum" in spec:
            if value not in spec["enum"]:
                problems.append(f'"{key}" must be {_describe(spec)}; you gave {shown}')
            continue
        if not _fits(value, spec["type"]):
            problems.append(f'"{key}" must be {_describe(spec)}; you gave {shown}')
            continue
        lo, hi = spec.get("minimum"), spec.get("maximum")
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            problems.append(f'"{key}" must be {_describe(spec)}; you gave {shown}')
        longest = spec.get("max_length") if spec["type"] == "string" else None
        if longest is not None and len(value) > longest:
            problems.append(f'"{key}" must be at most {longest:,} characters; '
                            f'you gave {len(value):,}')
        if spec["type"] == "string" and spec.get("not_empty") and not value.strip():
            problems.append(f'"{key}" must not be empty')
        if spec["type"] == "string" and (name, key) in NO_NUL and "\0" in value:
            problems.append(f'"{key}" must not hold the character NUL (\\u0000)')

    if not problems:
        return None
    text = f"{name} was not run: " + "; ".join(problems) + "."
    if shown := example(definition, complete_only=strictly):
        text += f" a correct call looks like: {name} {shown}"
    return text


def as_openai(definition: dict) -> dict:
    """The same definition in the shape an OpenAI-compatible server expects.
    Our own keys (`example`, `not_empty`) are left out; `max_length` becomes
    JSON Schema's `maxLength`."""
    schema = definition["input_schema"]
    props = {name: {("maxLength" if k == "max_length" else k): v for k, v in spec.items()
                    if k not in ("example", "not_empty")}
             for name, spec in schema["properties"].items()}
    return {"type": "function", "function": {
        "name": definition["name"], "description": definition["description"],
        "parameters": {"type": "object", "properties": props,
                       "required": list(schema.get("required", [])),
                       "additionalProperties": False}}}
