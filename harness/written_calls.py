"""Tool calls a model wrote out as text, in the forms models are trained on, whether or not the
harness offers them. Only a text that is nothing else counts: any other word in it, and it is the
model's text, whatever it quotes."""

from __future__ import annotations

import ast
import json
import re
import warnings
from collections.abc import Collection

_NAMES = ("name", "tool", "tool_name", "function", "action", "recipient_name")
_INPUTS = ("arguments", "parameters", "args", "input", "action_input", "tool_input", "kwargs")
_BESIDE = {"id", "type", "index", "call_id", "tool_call_id"}
_LISTS = ("tool_calls", "function_calls", "tool_uses")

_THINKING = re.compile(r"<\s?think(?:ing)?>.*?</\s?think(?:ing)?>", re.S | re.I)
# A space may stand after the first character: world/clean.py puts it into a token written as text.
_TOKEN = (
    r"<\s?[|｜][^<>\n\"'{}]{1,80}>|<\s?\w{1,40}[|｜]>"
    r"|<\s?/?\s?(?:[\w-]+:)?(?:tool|function)_(?:calls?|uses?|code|request)(?:\s[^<>]{0,200})?>"
    r"|\[/?(?:END_)?(?:TOOL_CALLS?|TOOL_REQUEST|ARGS|CALL_ID)\]"
)
_MARK = re.compile(rf"\s+|[,;]|(?P<token>{_TOKEN})|```[\w+-]*(?=\s|$)|`", re.I)
_OF_CALLS = re.compile(r"tool|function|python_tag|constrain|\bcall\b", re.I)
_CLOSES = re.compile(r"/|end", re.I)
_END_OF_CODE = re.compile(rf"{_TOKEN}|`", re.I)

_FUNCTION = re.compile(
    r"<\s?(?P<tag>function|invoke)(?:\s*=\s*[\"']?|\s+name\s*=\s*[\"']?)[\w.:-]{1,80}[\"']?\s*>", re.I
)
_PARAMETER = re.compile(r"<\s?parameter\b[^<>]{0,200}>", re.I)
_PAIR = re.compile(r"\s*<arg_key>[^<>]*</arg_key>\s*<arg_value>", re.I)
_ELEMENT = re.compile(r"<\s?(?P<tag>[\w.-]{1,80})(?:\s[^<>]{0,400})?>")
_HEAD = re.compile(
    rf"(?P<said>(?:assistant\s*)?(?:<\|channel\|>)?\s*(?:commentary|analysis)?\s*to=|call:"
    rf"|function\s*(?:{_TOKEN})\s*)?(?P<action>Action:\s*)?"
    r"(?:functions?\.)?(?P<name>[A-Za-z_][\w.-]{0,79})(?::\d+)?",
    re.I,
)
_BETWEEN = re.compile(rf"(?:\s|{_TOKEN}|```|json\b|Action Input:)*", re.I)
_JSON_HEAD = re.compile(
    r"\[?\s*\{\s*\"(?:" + "|".join(_NAMES) + r")\"\s*:\s*\"(?P<name>[\w.-]{1,80})\"\s*,"
)
_LOOSE_END = re.compile(r"\}(?=\s*(?:<|$))")
_JSON = json.JSONDecoder(strict=False)


def only_calls(text: str, names: Collection[str]) -> bool:
    """Whether `text` holds written-out calls and nothing else. `names`: the tools of this run; a
    form that other texts have too (JSON, a call as in Python) counts with one of them, or behind a
    token that begins a call."""
    text = _THINKING.sub("", text).replace("｜DSML｜", "")
    at, found, marked = 0, False, False
    while True:
        while mark := _MARK.match(text, at):
            at = mark.end()
            if mark["token"] and _OF_CALLS.search(mark["token"]):
                found, marked = True, not _CLOSES.search(mark["token"])
        if at == len(text):
            return found
        for form in (_tagged, _as_json, _named, _as_python):
            end = form(text, at, names, marked)
            if end is not None:
                break
        else:
            return False
        at, found = end, True


def _known(name: str, names: Collection[str], marked: bool) -> bool:
    return marked or name.rpartition(".")[2] in names


def _tagged(text: str, at: int, names: Collection[str], marked: bool) -> int | None:
    if head := _FUNCTION.match(text, at):
        return _parameters(text, head.end(), head["tag"])
    head = _ELEMENT.match(text, at)
    if head is None:
        return None
    tag = head["tag"]
    if marked and tag.lower() in _NAMES + _INPUTS:
        return _closed(text, head.end(), tag)
    if not _known(tag, names, marked):
        return None
    if head.group().endswith("/>"):
        return head.end()
    at = head.end()
    while child := _ELEMENT.match(text, at := _past_space(text, at)):
        at = _closed(text, child.end(), child["tag"])
        if at is None:
            return None
    if (given := _json(text, at)) and isinstance(given[0], dict):
        at = _past_space(text, given[1])
    end = f"</{tag}>"
    return at + len(end) if text.startswith(end, at) else None


def _parameters(text: str, at: int, tag: str) -> int | None:
    """Past the parameters of a call and its end. A call that was not closed goes to the next token or
    the end of the text, but never over an empty line: a text can stand there."""
    close = re.compile(rf"</\s?{tag}>", re.I)
    value = re.compile(rf"(?P<whole></\s?parameter>)|(?=</\s?{tag}>|</\s?\w*:?tool_call>)|\Z", re.I)
    some = False
    while head := _PARAMETER.match(text, at := _past_space(text, at)):
        end = value.search(text, head.end())
        if not end["whole"] and re.search(r"\n\s*\n\s*\S", text[head.end() : end.start()]):
            return None
        at, some = end.end(), True
    if not some and (given := _json(text, at)) and isinstance(given[0], dict):
        at, some = _past_space(text, given[1]), True
    if end := close.match(text, at):
        return end.end()
    mark = _MARK.match(text, at)
    return at if at == len(text) or some and mark and mark["token"] else None


def _as_json(text: str, at: int, names: Collection[str], marked: bool) -> int | None:
    if text[at] not in "[{":
        return None
    if given := _json(text, at):
        return given[1] if _is_call(given[0], names, marked) else None
    head = _JSON_HEAD.match(text, at)
    if head is None or not _known(head["name"], names, marked):
        return None
    end = _END_OF_CODE.search(text, head.end())
    end = end.start() if end else len(text)
    return None if re.search(r"\n\s*\n", text[at:end].rstrip()) else end


def _is_call(value: object, names: Collection[str], marked: bool) -> bool:
    if isinstance(value, list):
        return bool(value) and all(_is_call(one, names, marked) for one in value)
    if not isinstance(value, dict):
        return False
    for key in _LISTS:
        if isinstance(value.get(key), list) and len(value) == 1:
            return _is_call(value[key], names, True)
    if isinstance(value.get("function"), dict):
        rest = value.keys() - {"function"} - _BESIDE
        return not rest and _is_call(value["function"], names, marked)
    name = next((key for key in _NAMES if isinstance(value.get(key), str)), None)
    given = value.keys() - {name} - _BESIDE
    return (
        name is not None
        and _known(value[name], names, marked)
        and len(given) <= 1
        and given <= set(_INPUTS)
        and (bool(given) or marked)
    )


def _named(text: str, at: int, names: Collection[str], marked: bool) -> int | None:
    """A name with its input behind it."""
    head = _HEAD.match(text, at)
    if head is None or not _known(head["name"], names, marked or bool(head["said"])):
        return None
    end = head.end()
    while pair := _PAIR.match(text, end):
        end = _closed(text, pair.end(), "arg_value")
        if end is None:
            return None
    if end > head.end():
        return end
    begins = _BETWEEN.match(text, end).end()
    given = _json(text, begins)
    if given and isinstance(given[0], dict):
        return None if _is_call(given[0], names, marked) else given[1]
    if head["said"] and text.startswith("{", begins) and (loose := _LOOSE_END.search(text, begins)):
        return None if "\n\n" in text[begins : loose.end()] else loose.end()
    behind = _MARK.match(text, end)
    alone = end == len(text) or behind and behind["token"]
    return end if marked and alone and _known(head["name"], names, False) else None


def _as_python(text: str, at: int, names: Collection[str], marked: bool) -> int | None:
    end = _END_OF_CODE.search(text, at)
    end = end.start() if end else len(text)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            body = ast.parse(text[at:end].strip()).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    lines = [one.value for one in body if isinstance(one, ast.Expr)]
    calls = [each for one in lines for each in (one.elts if isinstance(one, ast.List) else [one])]
    whole = bool(calls) and len(lines) == len(body)
    return end if whole and all(_calls(one, names, marked) for one in calls) else None


def _calls(node: ast.expr, names: Collection[str], marked: bool) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name) and node.func.id == "print" and len(node.args) == 1:
        return _calls(node.args[0], names, marked)
    called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
    return bool(called) and _known(called, names, marked)


def _json(text: str, at: int) -> tuple[object, int] | None:
    try:
        return _JSON.raw_decode(text, at)
    except (ValueError, RecursionError):
        return None


def _closed(text: str, at: int, tag: str) -> int | None:
    end = text.find(f"</{tag}>", at)
    return None if end < 0 else end + len(tag) + 3


def _past_space(text: str, at: int) -> int:
    while at < len(text) and text[at].isspace():
        at += 1
    return at
