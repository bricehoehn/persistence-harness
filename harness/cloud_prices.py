"""What the providers ask for, in dollars for a million tokens, as their own pages said on DATED.
The owner can correct each of them (cloud_money.Money.correct). A model that is not here has no
known price.

Where a price depends on the hour, or goes up on a day already announced, the higher one stands
here, so that a daily limit is never passed by it. The price of keeping the beginning of a request
is the one for the time that is asked for: an hour at Claude, OpenAI's own thirty minutes."""

import math
import re
from datetime import date

DATED = "2026-12-23"
NAMES = ("input", "cached", "write", "output")
_LONG = 272_000
_XAI = 199_999
_G31 = 200_000


def _long(over, *prices):
    return {"over": over, **dict(zip(NAMES, prices, strict=True))}



_LIST = {

    "claude": {
        "claude-fable-5-2": (8, 0.2, 16, 40),
        "claude-fable-5-1": (10, 0.25, 20, 50),
        "claude-fable-5": (10, 1, 20, 50),
        "claude-opus-5-6": (4, 0.2, 8, 20),
        "claude-opus-5-5": (4, 0.2, 8, 20),
        "claude-opus-5": (5, 0.5, 10, 25),
        "claude-opus-4-8": (5, 0.5, 10, 25),
        "claude-opus-4-7": (5, 0.5, 10, 25),
        "claude-opus-4-6": (5, 0.5, 10, 25),
        "claude-opus-4-5": (5, 0.5, 10, 25),
        "claude-sonnet-5-6": (2, 0.1, 4, 10),
        "claude-sonnet-5-5": (2, 0.1, 4, 10),
        "claude-sonnet-5": (2, 0.2, 4, 10),
        "claude-sonnet-4-6": (3, 0.3, 6, 15),
        "claude-haiku-5-5": (0.1, 0.01, 0.2, 0.5, _long(100_000, 0.5, 0.05, 1, 2.5)),
        "claude-haiku-4-5": (1, 0.1, 2, 5),
    },

    "openai": {
        "gpt-6.3-astra": (8, 0.4, 10, 40, _long(_LONG, 16, 0.8, 20, 60)),
        "gpt-6.2-astra": (8, 0.4, 10, 40, _long(_LONG, 16, 0.8, 20, 60)),
        "gpt-6.2-sol": (2, 0.1, 2.5, 10, _long(_LONG, 4, 0.2, 5, 15)),
        "gpt-6.1-sol": (2, 0.1, 2.5, 10, _long(_LONG, 4, 0.2, 5, 15)),
        "gpt-6.1-terra": (1, 0.05, 1.25, 5, _long(_LONG, 2, 0.1, 2.5, 7.5)),
        "gpt-6-astra": (10, 1, 12.5, 50, _long(_LONG, 20, 2, 25, 75)),
        "gpt-6-sol": (2, 0.2, 2.5, 10, _long(_LONG, 4, 0.4, 5, 15)),
        "gpt-6-luna": (0.1, 0.01, 0.125, 0.5, _long(_LONG, 0.2, 0.02, 0.25, 0.75)),
    },


    "google": {
        "gemini-4-carbon": (4, 0.2, 5, 20),
        "gemini-4-neon": (3, 0.15, 3.75, 15),
        "gemini-4-hydrogen": (1.5, 0.075, 1.875, 7.5),
        "gemini-3.8-flash": (1.5, 0.15, 1.5, 7.5),
        "gemini-3.6-flash": (1.5, 0.15, 1.5, 7.5),
        "gemini-3.1-pro-preview": (2, 0.2, 2, 12, _long(_G31, 4, 0.4, 4, 18)),
    },

    "xai": {
        "grok-4.7": (2, 0.5, 2, 6, _long(_XAI, 4, 1, 4, 12)),
        "grok-4.6": (2, 0.5, 2, 6, _long(_XAI, 4, 1, 4, 12)),
        "grok-4.5": (2, 0.3, 2, 6, _long(_XAI, 4, 0.6, 4, 12)),
        "grok-4.3": (1.25, 0.2, 1.25, 2.5, _long(_XAI, 2.5, 0.4, 2.5, 5)),
    },

    "deepseek": {
        "deepseek-flash": (0.3, 0.006, 0.3, 1.2),
        "deepseek-v4-pro": (1.32, 0.044, 1.32, 3.96),
    },
}


def listed(provider: str, model: str) -> dict | None:
    """This model's prices, also under its name with a day at the end."""
    models = _LIST.get(provider, {})
    row = models.get(model) or models.get(re.sub(r"-(\d{8}|\d{4}-\d\d-\d\d)$", "", model))
    if row is None:
        return None
    prices = {"dated": DATED, **dict(zip(NAMES, row[:4], strict=True))}
    return prices | ({"long": row[4]} if len(row) > len(NAMES) else {})


def checked(prices: object) -> dict:
    """Prices as this module gives them. ValueError for anything else."""
    if not isinstance(prices, dict) or set(prices) - {"long"} != {"dated", *NAMES}:
        raise ValueError
    date.fromisoformat(prices["dated"])
    rates = [prices]
    if "long" in prices:
        rates.append(prices["long"])
        if set(prices["long"]) != {"over", *NAMES} or type(prices["long"]["over"]) is not int:
            raise ValueError
    for rate in rates:
        for name in NAMES:
            value = rate[name]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError
    return prices


FREE = {"dated": DATED, **dict.fromkeys(NAMES, 0)}
