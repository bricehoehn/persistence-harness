"""Make text from outside safe to show: no control markers, visibly quoted.
Cutting it to size is `text.clip`."""
from __future__ import annotations

import re

REMOVED = "[marker removed]"







SPECIAL_TOKENS = (
    "<|endoftext|>", "<|im_start|>", "<|im_end|>", "<|object_ref_start|>",
    "<|object_ref_end|>", "<|box_start|>", "<|box_end|>", "<|quad_start|>", "<|quad_end|>",
    "<|vision_start|>", "<|vision_end|>", "<|vision_pad|>", "<|image_pad|>", "<|video_pad|>",
    "<tool_call>", "</tool_call>", "<|fim_prefix|>", "<|fim_middle|>", "<|fim_suffix|>",
    "<|fim_pad|>", "<|repo_name|>", "<|file_sep|>", "<tool_response>", "</tool_response>",
    "<think>", "</think>", "<|audio_start|>", "<|audio_end|>", "<tts_pad>", "<tts_text_bos>",
    "<tts_text_eod>", "<tts_text_bos_single>", "<|audio_pad|>",
)



_MARKER = re.compile(
    r"<\|[^|<>\n]{0,80}\|>"
    r"|<\s*+/?+\s*+(?:think|tool_call|tool_response)\s*+>"
    r"|" + "|".join(re.escape(t) for t in SPECIAL_TOKENS if not t.startswith("<|")),
    re.IGNORECASE)


_SPECIAL = re.compile("|".join(re.escape(t) for t in sorted(SPECIAL_TOKENS, key=len, reverse=True)))


def strip_control_markers(text: str) -> tuple[str, int]:
    """Replace chat-template control markers with plain words.
    Returns the cleaned text and how many markers were replaced."""
    return _MARKER.subn(REMOVED, text)


def defuse_special_tokens(text: str) -> tuple[str, int]:
    """Make every special token written as text harmless, visibly and minimally:
    a space goes in after its first character ("<|im_end|>" becomes "< |im_end|>"),
    so it stays readable and can no longer be read as the token. Nothing is
    taken out. Returns the text and how many were changed."""
    return _SPECIAL.subn(lambda m: f"{m.group()[0]} {m.group()[1:]}", text)


def quote_web(text: str) -> str:
    """Put '> ' in front of every line, so no line of it can pass for a
    line written by the harness. Every kind of line break counts as one."""
    lines = text.splitlines() or [""]
    return "\n".join(f"> {line}" if line else ">" for line in lines)
