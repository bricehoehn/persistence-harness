"""Sparse owner choices for fresh drafts. Validate against the host profile again at preparation.

Ranges are editor limits. The server can still refuse an effort at startup. History retention
controls whether previous thinking is sent back, independently of the reply token budget.
"""

from dataclasses import dataclass
from pathlib import PureWindowsPath

from . import cloud, context_limits, context_size
from .config import OUR_TEMPLATE, Settings

_HISTORY = tuple(f"history_{key}_tokens" for key in context_limits.HISTORY)
_TOKENS = (
    "turnover_tokens",
    "handover_reserve_tokens",
    "notes_max_tokens",
    *_HISTORY,
)
CONTEXT_OPTIONS = (*_TOKENS, "compact_repeats", "context_tokens")


def _tokens(minimum):
    return {
        "type": "integer",
        "minimum": minimum,
        "maximum": context_limits.MAX_WINDOW,
        "unit": "tokens",
    }



_SCHEMA = {
    "temperature": {"type": "number", "minimum": 0, "maximum": 2, "unit": "scale"},
    "top_p": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "unit": "probability"},
    "top_k": {"type": "integer", "minimum": 1, "maximum": 1000, "unit": "tokens"},
    "thinking_level": {"type": "string", "enum": ("off", "low", "high", "xhigh")},
    "keep_thinking": {"type": "boolean", "description": "Include earlier thinking in requests."},
    "context_tokens": _tokens(context_limits.MIN_WINDOW),
    **{
        key: _tokens(0 if key.startswith("history_") or key == "notes_max_tokens" else 1)
        for key in _TOKENS
    },
    "compact_repeats": {"type": "boolean"},
}


class OptionError(ValueError):
    """An invalid or unavailable draft override."""


def _value(key, value):
    spec = _SCHEMA[key]
    if spec["type"] == "boolean":
        if type(value) is bool:
            return value
    elif spec["type"] == "string":
        if type(value) is str and value in spec["enum"]:
            return value
    elif spec["type"] == "integer":
        if type(value) is int and spec["minimum"] <= value <= spec["maximum"]:
            return value
    elif type(value) in (int, float) and value <= spec["maximum"]:
        if "minimum" in spec and value >= spec["minimum"]:
            return float(value)
        if "exclusiveMinimum" in spec and value > spec["exclusiveMinimum"]:
            return float(value)
    raise OptionError(f"Invalid value for {key}.")


def _context_fields(s: Settings):
    if not s.auto_context or s.handover != "staged":
        return set()
    context = set(CONTEXT_OPTIONS)
    llama = PureWindowsPath(s.server_program).name in ("llama-server", "llama-server.exe")
    if s.inference != "managed":
        told = {"inference": s.inference, "engine_file": s.engine_file}
        if not context_size.most({**told, "engine_sha256": s.engine_sha256}):
            context.remove("context_tokens")
    elif not (llama or getattr(s, "strata_config", None)):
        context.remove("context_tokens")
    if s.external_inference:
        context.remove("notes_max_tokens")
    if not s.review_fixes or s.carry_pool:
        context.difference_update(_HISTORY)
    if s.carry == "none":
        context.discard("history_thinking_tokens")
    if not s.carry_mail:
        context.discard("history_mail_tokens")
    if not s.carry_reads:
        context.discard("history_reads_tokens")
    if not s.carry_last_actions or s.carry == "exchanges" or not s.carry_actions_chars:
        context.difference_update(("history_actions_tokens", "compact_repeats"))
    return context


def _supported(s: Settings):
    strata = getattr(s, "strata_config", None) is not None
    if s.cloud:
        return _context_fields(s) | cloud.sampling(s)
    if s.external_inference:
        return set() if strata else _context_fields(s) | {"temperature", "top_p"}
    if s.inference != "managed":
        return set()


    supported = set() if strata else {"temperature", "top_p", "top_k"}
    if s.chat_template_file == OUR_TEMPLATE and not s.template_kwargs:
        supported.add("keep_thinking")
        if not strata:
            supported.add("thinking_level")
    return supported | _context_fields(s)


def option_schema(s: Settings) -> dict:
    """Public fields and defaults from a trusted base profile before any draft edits."""
    schema = {}
    supported = _supported(s)
    for key in _SCHEMA:
        if key not in supported:
            continue
        try:
            default = _value(key, getattr(s, key))
        except OptionError:

            continue
        schema[key] = {**_SCHEMA[key], "default": default}
        if key in _TOKENS or key == "context_tokens":
            schema[key]["maximum"] = s.context_tokens
    return schema


@dataclass(frozen=True, slots=True)
class RunOptions:
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    thinking_level: str | None = None
    keep_thinking: bool | None = None
    context_tokens: int | None = None
    turnover_tokens: int | None = None
    handover_reserve_tokens: int | None = None
    notes_max_tokens: int | None = None
    history_entry_tokens: int | None = None
    history_thinking_tokens: int | None = None
    history_mail_tokens: int | None = None
    history_actions_tokens: int | None = None
    history_reads_tokens: int | None = None
    compact_repeats: bool | None = None

    def __post_init__(self):
        for key, value in self.as_dict().items():
            object.__setattr__(self, key, _value(key, value))

    @classmethod
    def from_dict(cls, values: dict) -> "RunOptions":
        if type(values) is not dict or values.keys() - _SCHEMA.keys() or None in values.values():
            raise OptionError("Invalid draft options.")
        return cls(**values)

    def as_dict(self) -> dict:
        """Omission inherits the profile. An explicit value equal to its default stays explicit."""
        return {key: value for key in _SCHEMA if (value := getattr(self, key)) is not None}

    def settings_overrides(self, s: Settings) -> dict:
        """Only a checked projection may enter the first-start settings."""
        values = self.as_dict()
        if values.keys() - option_schema(s).keys():
            raise OptionError("An option is unavailable for this model profile.")
        if self.context_tokens is not None and self.context_tokens != s.context_tokens:
            raise OptionError("The context window must be resolved before applying options.")
        return values
