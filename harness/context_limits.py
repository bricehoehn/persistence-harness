"""Resolve a fresh profile once. Existing runs retain their recorded limits.

The window is the server's loaded capacity, not the training maximum. Token
limits include section labels. Character limits bound construction work and
are independent overrides, never proof that a rendered request will fit.
"""

from math import sqrt

REFERENCE = 262_144
MIN_WINDOW = 32_768
MAX_WINDOW = 2**31 - 1


HISTORY = {
    "entry": 4100,
    "thinking": 2600,
    "mail": 4600,
    "actions": 5000,
    "reads": 1000,
}
CHARACTERS = {
    "handover_entry_chars": 12000,
    "carry_thinking_chars": 12000,
    "carry_mail_chars": 12000,
    "carry_actions_chars": 11500,
    "carry_reads_chars": 2000,
}
MESSAGES = 12

BOUNDS = {
    "handover_entry_chars": "entry",
    "carry_thinking_chars": "thinking",
    "carry_mail_chars": "mail",
    "carry_mail_messages": "mail",
    "carry_actions_chars": "actions",
    "carry_reads_chars": "reads",
}


def limits(window: int, *, external: bool = False, overrides=None) -> dict:
    """One policy for setup, launch and the viewer. Override individual fields in life.toml."""
    values = overrides or {}

    ratio = min(MAX_WINDOW, max(window, 1)) / REFERENCE
    scale = min(ratio, sqrt(ratio))

    def scaled(amount):
        return max(100, round(amount * scale / 100) * 100)

    budgets = {f"history_{name}_tokens": scaled(n) for name, n in HISTORY.items()}

    extra = max(0, 2000 - budgets["history_entry_tokens"])
    budgets["history_entry_tokens"] += extra
    chars = {k: scaled(n) for k, n in CHARACTERS.items()}
    chars["handover_entry_chars"] = max(5700, chars["handover_entry_chars"])
    chars["carry_mail_messages"] = max(3, round(MESSAGES * scale))

    for bound, part in BOUNDS.items():
        share = (values.get(f"history_{part}_tokens") or 0) / HISTORY[part]
        chars[bound] = max(chars[bound], round(CHARACTERS.get(bound, MESSAGES) * share))
    notes = max(1000, scaled(22000) - extra)

    held = max(100, values.get("notes_max_tokens", notes))
    entry = values.get("history_entry_tokens") or budgets["history_entry_tokens"]
    reserve = values.get("handover_reserve_tokens", max(6000, 2 * entry))

    safety = values.get("context_safety_tokens", max(512, window // (20 if external else 512)))
    minimum = values.get("min_reply_tokens", 2000)
    gap = min(7000, window // 12)
    hold = max(min(16000, window // 4), reserve + safety + 2 * minimum)
    ceiling = values.get("reply_ceiling_tokens", window - hold)
    gate = values.get("handover_gate_tokens", ceiling - gap)
    second = values.get("handover_second_tokens", gate - gap)
    result = {
        **budgets,
        **chars,
        "context_tokens": window,
        "notes_max_tokens": notes,
        "notes_cap_chars": round(held * 48 / 22 / 100) * 100,
        "carry_action_line_chars": 450,
        "compact_repeats": True,
        "context_safety_tokens": safety,
        "min_reply_tokens": minimum,
        "handover_reserve_tokens": reserve,
        "turnover_tokens": second - min(8000, window // 10),
        "handover_second_tokens": second,
        "handover_gate_tokens": gate,
        "reply_ceiling_tokens": ceiling,
    }
    return {key: values.get(key, default) for key, default in result.items()}


def resolve(values: dict, began: dict, default_window: int) -> dict:
    """No network or startup checks on the loader shared with stop commands."""
    saved = began.get("context_plan")
    if not values.get("auto_context", bool(saved) or not began):
        return values
    plan = limits(
        values.get("context_tokens", default_window),
        external=values.get("inference", "managed") != "managed",
        overrides=values,
    )
    if isinstance(saved, dict):

        plan.update({key: saved[key] for key in plan if key in saved})
    return {**plan, "auto_context": True, **values}


def snapshot(s) -> dict:
    """Pin the resolved defaults so a later build cannot resize an existing run."""
    return {key: getattr(s, key) for key in limits(s.context_tokens)}


def check(s, *, external=False) -> None:
    """Validate on start only. Manual legacy profiles retain their original behavior."""
    if not (s.auto_context or external):
        return
    if s.auto_context and not MIN_WINDOW <= s.context_tokens <= MAX_WINDOW:
        raise ValueError(f"Automatic sizing supports {MIN_WINDOW} to {MAX_WINDOW} tokens")

    ceiling = s.handover_gate_tokens if s.contexts_unsaid else s.reply_ceiling_tokens
    if not (
        0
        < s.turnover_tokens
        < s.handover_second_tokens
        < s.handover_gate_tokens
        <= ceiling
        <= s.last_reply_at()
    ):
        raise ValueError("Context stages overlap or leave insufficient final reply space")
    if not s.auto_context:
        return
    if min(s.context_safety_tokens, s.min_reply_tokens, s.handover_reserve_tokens) <= 0:
        raise ValueError("Context safety and reply reserves must be positive")
    if s.max_output_tokens is not None and s.max_output_tokens <= 0:
        raise ValueError("max_output_tokens must be positive")
    budgets = [getattr(s, f"history_{key}_tokens") for key in HISTORY]
    if any(value is None or value < 0 for value in budgets) or s.notes_max_tokens < 0:
        raise ValueError("History and notes need non-negative token limits")
    if s.history_entry_tokens > s.handover_reserve_tokens:
        raise ValueError("The handover reserve is smaller than the written handover budget")
    if sum(budgets) + s.notes_max_tokens + s.min_reply_tokens >= s.handover_gate_tokens:
        raise ValueError("History and notes leave too little room for a new context")
