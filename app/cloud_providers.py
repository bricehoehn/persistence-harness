"""The providers that "Add a cloud model" offers, and what each says of its models in its own list.
Written from their public pages of December 2026. The list is read field by field: what a provider
does not say stays unknown, and the page then asks the user or the test."""

import re
from dataclasses import dataclass, field

from harness import chatgpt_account, cloud, cloud_prices

OWN = "own"

FIRST = (cloud.PLAN, cloud.CLAUDE_CODE, "claude", "openai")
SUMMARY = "You see a summary of its thinking, not all of it."






_ASTRA, _GEMINI = (922_000, 128_000, True), (1_048_576, 65_536, True)
SIZES = {
    "openai": dict.fromkeys(
        (
            *("gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra"),
            *("gpt-6-astra", "gpt-6-sol", "gpt-6-luna"),
        ),
        _ASTRA,
    ),
    "google": dict.fromkeys(
        (
            *("gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen", "gemini-3.8-flash"),
            *("gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"),
        ),
        _GEMINI,
    ),
    "deepseek": {
        "deepseek-flash": (1_000_000, 384_000, True),
        "deepseek-v4-pro": (1_000_000, 384_000, False),
    },
}

SIZES[cloud.PLAN] = {name: (None, None, sees) for name, (_, _, sees) in SIZES["openai"].items()}
_XAI_UNIT = 10_000
_MILLION = 1_000_000


@dataclass(frozen=True)
class Provider:
    title: str
    url: str
    form: str = "chat"
    keys: str = ""
    thinking: str = ""
    note: str = ""
    models: str = "/models"
    headers: dict = field(default_factory=dict)
    bounded: bool = True


PROVIDERS = {
    cloud.PLAN: Provider(
        "ChatGPT plan",
        chatgpt_account.SITE.api,
        "responses",
        thinking=SUMMARY,
        note="Nothing is paid by the reply. Your plan at ChatGPT is used, within its limits.",
        bounded=False,
    ),
    cloud.CLAUDE_CODE: Provider(
        "Claude Code",
        "https://api.anthropic.com/v1",
        "messages",
        thinking=SUMMARY,
        note="Your own Claude Code does the asking, signed in by you. Nothing is paid by the reply."
        " It uses the limits of your Claude plan, as everything else that you do with Claude. If"
        " you allowed extra usage at Anthropic, that can cost money.",
    ),
    "claude": Provider(
        "Claude (Anthropic)",
        "https://api.anthropic.com/v1",
        "messages",
        "https://platform.claude.com/settings/keys",
        SUMMARY,
        "Claude Max and Ultra include a monthly API credit. You claim it on claude.ai and use it"
        " with an ordinary key.",
        "/models?limit=1000",
        {"anthropic-version": "2023-06-01"},
    ),
    "openai": Provider(
        "OpenAI",
        "https://api.openai.com/v1",
        "responses",
        "https://platform.openai.com/api-keys",
        SUMMARY,
    ),
    "google": Provider(
        "Google (Gemini)",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        keys="https://aistudio.google.com/apikey",
        thinking=SUMMARY,
        note="With a free key Google may use what is sent to improve its products.",
    ),
    "xai": Provider(
        "xAI (Grok)",
        "https://api.grok.com/v1",
        keys="https://console.x.ai",
        thinking="Its thinking is not given.",
        bounded=False,
    ),
    "deepseek": Provider(
        "DeepSeek",
        "https://api.deepseek.com",
        keys="https://platform.deepseek.com/api_keys",
        thinking="You see all of its thinking.",
        note="Its prices double at peak hours. The higher ones are used here.",
    ),
    "mistral": Provider(
        "Mistral",
        "https://api.mistral.ai/v1",
        keys="https://console.mistral.ai/api-keys",
        thinking="You see all of its thinking.",
    ),
    "openrouter": Provider(
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        keys="https://openrouter.ai/settings/keys",
        thinking="How much of its thinking you see depends on the model.",
        note="OpenRouter passes everything on to the company that runs the model.",
    ),
    OWN: Provider(
        "Another address",
        "",
        thinking="The test shows whether its thinking is given.",
    ),
}


def offered(plan: bool = False, claude_code: bool = False) -> dict[str, Provider]:
    """Those whose form of request the program has, the ones of FIRST at the head. `plan`: also a
    ChatGPT plan. `claude_code`: also the user's Claude Code."""
    switched = {cloud.PLAN: plan, cloud.CLAUDE_CODE: claude_code}
    there = [name for name in FIRST if name in PROVIDERS]
    return {
        name: PROVIDERS[name]
        for name in dict.fromkeys([*there, *PROVIDERS])
        if PROVIDERS[name].form in cloud.FORMS and switched.get(name, True)
    }





def _at(row: dict, path: str):
    for name in path.split("."):
        row = row.get(name) if isinstance(row, dict) else None
    return row


def _first(row: dict, *paths: str) -> int | None:
    """The first of these that is a number above 0."""
    found = (_at(row, path) for path in paths)
    return next((one for one in found if type(one) is int and one > 0), None)


def _can(row: dict, *paths: str) -> bool | None:
    return next((one for path in paths if isinstance(one := _at(row, path), bool)), None)


def _listed(row: dict, path: str) -> list:
    found = _at(row, path)
    return found if isinstance(found, list) else []


def _dollars(row: dict, names: tuple[str, ...], each: float) -> list[float | None]:
    found = []
    for name in names:
        try:
            found.append(round(float(_at(row, name)) * each, 6))
        except (TypeError, ValueError):
            found.append(None)
    return found


def _rates(new, cached, write, output) -> dict | None:
    """Without a price for reading again or keeping, that of what is new stands for it."""
    if new is None or output is None or min(new, output) < 0:
        return None
    some = [new if one is None or one < 0 else one for one in (cached, write)]
    return dict(zip(cloud_prices.NAMES, (new, *some, output), strict=True))


def _prices(row: dict, today: str) -> dict | None:
    names = ("prompt", "input_cache_read", "input_cache_write", "completion")
    if isinstance(_at(row, "pricing"), dict):
        found = _rates(*_dollars(row, tuple(f"pricing.{name}" for name in names), _MILLION))
        long = None
    else:
        text = ("prompt_text", "cached_prompt_text", "", "completion_text")
        each = 1 / _XAI_UNIT
        found = _rates(*_dollars(row, tuple(f"{name}_token_price" for name in text), each))
        above = _dollars(row, tuple(f"{name}_token_price_long_context" for name in text), each)
        long = _rates(*above) if above[0] else None
    if found is None:
        return None
    try:
        prices = {"dated": today, **found}
        if long and (over := _first(row, "long_context_threshold")):
            prices["long"] = {"over": over - 1, **long}
        return cloud_prices.checked(prices)
    except ValueError:
        return None


def about(provider: str, row: dict, today: str) -> dict | None:
    """What the list says of one model, None for one that writes no text. None in a field: the
    list does not say it."""
    writes = _listed(row, "architecture.output_modalities") or _listed(row, "output_modalities")
    if (writes and "text" not in writes) or _can(row, "capabilities.completion_chat") is False:
        return None
    key = row["id"].removeprefix("models/") if provider == "google" else row["id"]
    sees = _listed(row, "architecture.input_modalities") or _listed(row, "input_modalities")
    takes = _listed(row, "supported_parameters")
    pictures = "image" in sees if sees else None
    if pictures is None:
        pictures = _can(row, "capabilities.vision", "capabilities.image_input.supported")
    tools = "tools" in takes if takes else _can(row, "capabilities.function_calling")
    name = next((one for one in (row.get("display_name"), row.get("name")) if _said(one)), key)
    context = ("context_length", "max_context_length", "max_input_tokens", "context_window")
    longest = ("top_provider.max_completion_tokens", "max_tokens", "max_output_tokens")
    size, reply, seen = _known_size(provider, key)
    return {
        "id": key,
        "name": name.strip()[:100],
        "context": _first(row, *context, "loaded_context_length", "meta.n_ctx") or size,
        "longest_reply": _first(row, *longest) or reply,
        "pictures": seen if pictures is None else pictures,
        "tools": tools,
        "adaptive": _can(row, "capabilities.thinking.types.adaptive.supported"),
        "takes": [one for one in cloud.TAKES if one in takes],
        "prices": _prices(row, today) or cloud_prices.listed(provider, key),
    }


def _known_size(provider: str, model: str) -> tuple:
    """Also under its name with a day at the end."""
    known = SIZES.get(provider, {})
    plain = re.sub(r"-(\d{8}|\d{4}-\d\d-\d\d)$", "", model)
    return known.get(plain, (None, None, None))


def _said(text) -> bool:
    return isinstance(text, str) and bool(re.search(r"\w", text)) and text.isprintable()


def models(provider: str, rows: list[dict], today: str) -> list[dict]:
    """The newest first where the list says how old each is, else in its own order."""
    if all(type(row.get("created")) is int for row in rows):
        rows = sorted(rows, key=lambda row: -row["created"])
    found = {}
    for row in rows:
        if one := about(provider, row, today):
            found.setdefault(one["id"], one)
    return list(found.values())
