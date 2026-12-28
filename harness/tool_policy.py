"""Per-run restrictions on direct tool calls, independent of tool registration.

Shell and desktop access overlap, including web access and the separate Post
outbox. A rule here does not isolate a machine or disable background services.
"""

from dataclasses import dataclass, field
from typing import Literal, get_args

from .naming import canonical

Mode = Literal["allow", "ask", "disabled"]
MODES = get_args(Mode)
TOOLS = (
    "shell",
    "set_watch",
    "desktop",
    "web_search",
    "read_page",
    "search",
    "read",
    "notes_add",
    "notes_replace",
    "read_mail",
    "send_mail",
    "link_send",
    "link_read",
)
_FIXED = ("pause", "set_alarm", "end_context", "terminate_execution_permanently")


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    """Only restrictions are stored. An empty policy preserves the original behavior."""

    rules: tuple[tuple[str, Mode], ...] = field(default=(), init=False)

    @classmethod
    def from_table(cls, table: object) -> "ToolPolicy":
        """Accept canonical keys only. Alias pairs must never carry conflicting rules."""
        if type(table) is not dict or len(table) > len(TOOLS):
            raise ValueError("tool_policy must be a table of supported tools.")
        for key, mode in table.items():
            if type(key) is not str or key not in TOOLS:
                raise ValueError("Unsupported tool_policy key.")
            if type(mode) is not str or mode not in MODES:
                raise ValueError(f"tool_policy.{key} must be allow, ask or disabled.")
        rules = tuple((key, table[key]) for key in TOOLS if table.get(key, "allow") != "allow")
        policy = cls()
        object.__setattr__(policy, "rules", rules)
        return policy

    def mode(self, name: str, inputs: dict) -> Mode:
        """Resolve a validated call. A new watch authorizes a recurring shell command."""
        if not self.rules:
            return "allow"
        name = canonical(name)
        if name not in TOOLS:
            return "allow" if name in _FIXED else "disabled"
        watch = name == "set_watch"
        if watch and inputs.get("action") in ("list", "remove"):
            return "allow"
        result: Mode = "allow"
        for key, mode in self.rules:
            if key == name or (watch and key == "shell"):
                if mode == "disabled":
                    return mode
                result = mode
        return result
