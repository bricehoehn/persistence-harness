"""The local model, through llama.cpp's `llama-server` (OpenAI-compatible API).

Checked against llama.cpp build b13171 on this PC (first against b1-151cff0).
Deliberate choices:
- The harness adds no text of its own to a request. The chat template the server
  renders it with does: a first system turn, "Reasoning effort is set to high."
  followed by "# Tools", the tool definitions as JSON between <tools> tags and
  the format of a tool call; then the harness's system text as a second system
  turn. Which template that is is a setting (`chat_template_file`; ours rewords
  the maker's two lines that address the model as an assistant), checked against the
  server's own report at start, and its hash is in the stamp of every reply.
- Every string sent has the model's special tokens, where written as text, made
  harmless (`clean.defuse_special_tokens`), so no text of the model's or from outside can
  become a turn of its own. The archive keeps the text as it was.
- The reply is read as a stream, so the loop guard can watch it while it is
  written. Thinking that circles is ended in place by the server (the reply
  then goes on to its answer); anything else is stopped by closing the stream.
- A request that does not fit the window is an error for the loop to handle.
  The server must run with context shift off, so nothing is dropped silently.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import socket
import threading
import time
import uuid
from collections import Counter
from itertools import chain
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

import httpx

from . import wake
from .config import Settings
from .control import host_log
from .guard import Limits, shown_thought
from .model import (FOR_MESSAGE, TEXT, THINKING, ModelFatal, ModelReply, ModelUnavailable, Verdict,
                    Watch)
from .stops import StopRequested
from .toolcheck import MAX_DEPTH, as_openai, depth, read_arguments, written
from .toolcheck import closed as all_closed
from .world.clean import SPECIAL_TOKENS, defuse_special_tokens

_STOP_REASONS = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens"}
DONE = "[DONE]"
SCAN_BEFORE = 64
SCAN_AFTER = 512


TOKENIZE_SECONDS = 5.0

BUDGET_SLACK = 8

MAX_STORED_INTEGER = (1 << 63) - 1


class Defused(Counter):
    """How many special tokens were made harmless, by the role of the message."""


def to_openai_messages(system: list[dict], messages: list[dict], *, keep_thinking: bool = True,
                       defused: Optional[Defused] = None, line_role: str = "user",
                       circling: Optional[Limits] = None,
                       as_recorded: bool = False) -> list[dict]:
    """Turn the harness's own record of a context into chat messages.

    Thinking is passed back as `reasoning_content` (with `circling`, the
    repetition stop's limits, one that circled only in part: guard.shown_thought). Tool results become `tool`
    messages. The harness's own lines (every text block of a turn not the model's, the
    time lines with any mail in them included) go in `line_role`:
      "user"    a `user` message (after the results, when the turn has some);
      "system"  a `system` message, in the same place;
      "tool"    lines that follow results go into the last result's message; in a
                turn with no results, a `user` message;
      "events"  only the fixed fields of the clock go in a `system` message.
                Mail and pictures are separated as in "program".
      "program" a `system` message, in the same place, except a message that arrived:
                its heading and text, and the pictures with it (each with its line),
                are cut out of the time line they came in and follow it as a `user`
                message of their own (after the results, when a pause's ended with it);
                where read_mail shows it (mail_delivery "notice"), its result keeps the
                heading, and the text and the pictures follow it as one `user` message.
    The result of a call that went on after its reply (background.DELAYED) is what a tool gave
    back, never a line of the harness: it joins the last result of the turn, or is a `user`
    message where that result ends with a message that arrived, or there is none.
    A picture, with the line just before it that says what it is, always goes in a
    `user` message, in its place. (A pause's time line is the pause's result, in
    every arm.) Every string has its special tokens made harmless; `defused` counts
    them. `as_recorded`: no string is changed, for a provider (cloud_forms) that keeps the marks
    of its model apart from text by itself."""
    tally = defused if defused is not None else Defused()
    program = line_role in ("program", "events")

    def safe(text: str, role: str) -> str:
        if as_recorded:
            return text
        text, n = defuse_special_tokens(text)
        if n:
            tally[role] += n
        return text

    out: list[dict] = [{"role": "system",
                        "content": safe("\n\n".join(b["text"] for b in system), "system")}]
    pauses: set[str] = set()
    reads: set[str] = set()
    for message in messages:
        blocks = message["content"]
        if message["role"] == "assistant":
            out.append(_assistant(blocks, keep_thinking, safe, circling))
            pauses |= {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == "pause"}
            reads |= {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == READ_MAIL}
            continue
        results: list[dict] = []


        runs: list[tuple[str, list[dict]]] = []

        def add(key: str, part: dict) -> None:
            if runs and runs[-1][0] == key:
                runs[-1][1].append(part)
            else:
                runs.append((key, [part]))

        joinable = False
        right_after = False
        mail_picture = False
        for n, b in enumerate(blocks):
            if b["type"] == "tool_result":
                content, mail = b["content"], ""
                if program and b["tool_use_id"] in pauses:
                    content, mail = wake.split_mail(content)
                elif program and b["tool_use_id"] in reads and _READ_HEADING.match(content):




                    lines = content.split("\n")
                    head = max(1, int(b.get("harness_lines") or 1))
                    content, mail = "\n".join(lines[:head]), "\n".join(lines[head:])
                results.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": safe(content, "tool")})
                if mail:
                    add(MAIL, {"type": "text", "text": safe(mail, "user")})


                right_after = b["tool_use_id"] not in reads
                joinable = right_after and not wake.split_mail(b["content"])[1]
                continue
            picture = b["type"] == "image" or (
                b["type"] == "text" and n + 1 < len(blocks) and blocks[n + 1]["type"] == "image")
            if picture:
                right_after = False
                if b["type"] == "text":
                    mail_picture = program and bool(MAIL_PICTURE.fullmatch(b["text"]))
                key = MAIL if mail_picture else "user"
                part = _image(b) if b["type"] == "image" else {
                    "type": "text", "text": safe(b["text"], "user")}
                add(key, part)
                continue
            if b["type"] != "text":
                continue
            if b.get("delayed"):
                if joinable:
                    results[-1]["content"] += "\n\n" + safe(b["text"], "tool")
                else:
                    add("user", {"type": "text", "text": safe(b["text"], "user")})
                continue
            text, mail = wake.split_mail(b["text"]) if program else (b["text"], "")
            if line_role == "events":
                before, clock, after = wake.clock_parts(text)
                for role, value in (("user", before), ("system", clock), ("user", after)):
                    if value:
                        add(role, {"type": "text", "text": safe(value, role)})
            else:
                role = _line_role(line_role, right_after)
                add(role, {"type": "text", "text": safe(text, role)})
            if mail:
                add(MAIL, {"type": "text", "text": safe(mail, "user")})
        out += results
        for key, parts in runs:
            role = "user" if key == MAIL else key
            texts = "\n\n".join(p["text"] for p in parts if p["type"] == "text")
            if role == "tool":


                out[-1]["content"] += "\n\n" + texts
            elif all(p["type"] == "text" for p in parts):
                out.append({"role": role, "content": texts})
            else:
                out.append({"role": role, "content": _joined(parts)})
    return out


def _joined(parts: list[dict]) -> list[dict]:
    """Text parts next to each other made one, with an empty line between them as in a
    message of text only: the chat template puts parts end to end, so a message's last
    line and the line naming a picture would otherwise run together."""
    out: list[dict] = []
    for p in parts:
        if p["type"] == "text" and out and out[-1]["type"] == "text":
            out[-1] = {"type": "text", "text": out[-1]["text"] + "\n\n" + p["text"]}
        else:
            out.append(p)
    return out




MAIL = "mail"
MAIL_PICTURE = re.compile(r"\[picture \d+ of \d+ with (this message|the message in item \d+)\]")

_READ_HEADING = re.compile(r"\[message, item \d+, [^\]\n]*\]\n")
READ_MAIL = "read_mail"


def _line_role(line_role: str, right_after_results: bool) -> str:
    """The role of a line of the harness (see to_openai_messages)."""
    if line_role == "tool":
        return "tool" if right_after_results else "user"
    if line_role == "program":
        return "system"
    return line_role


def _assistant(blocks: list[dict], keep_thinking: bool, safe: Callable[[str, str], str],
               circling: Optional[Limits] = None) -> dict:
    """`circling`: the limits by which a thought that circled is shown in part; None: whole."""
    message: dict[str, Any] = {"role": "assistant", "content": safe("\n\n".join(
        b["text"] for b in blocks if b["type"] == TEXT), "assistant")}
    thought = "\n\n".join(b["thinking"] for b in blocks if b["type"] == THINKING)
    if thought and keep_thinking:
        if circling is not None:
            thought = shown_thought(thought, circling)
        message["reasoning_content"] = safe(thought, "assistant")
    calls = [
        {
            "id": b["id"],
            "type": "function",
            "function": {
                "name": _sent_name(b["name"], safe),
                "arguments": safe(_history_arguments(b["input"], safe), "assistant"),
            },
        }
        for b in blocks
        if b["type"] == "tool_use"
    ]
    if calls:
        message["tool_calls"] = calls
    return message


def _sent_name(name: str, safe: Callable[[str, str], str]) -> str:
    """The template supplies the last > of a function or parameter name."""
    return safe(name + ">", "assistant")[:-1]


def _sent_keys(value: Any, safe: Callable[[str, str], str], *, parameters: bool = False) -> Any:
    """Keep distinct keys distinct even when one already contains the added space."""
    if isinstance(value, list):
        return [_sent_keys(item, safe) for item in value]
    if not isinstance(value, dict):
        return value
    sent = {}
    for key, item in value.items():
        shown = _sent_name(key, safe) if parameters else safe(key, "assistant")
        if shown != key and (shown in value or shown in sent):



            shown = key.replace("<", "< ")
            while shown in value or shown in sent:
                shown = shown.replace("< ", "<  ", 1)
        sent[shown] = _sent_keys(item, safe)
    return sent


def _history_arguments(inputs: dict, safe: Callable[[str, str], str]) -> str:
    """Older records can hold nonfinite floats. Only their stored values are known."""
    try:
        encoded = json.dumps(inputs, ensure_ascii=False, allow_nan=False)
    except ValueError:
        recorded = json.dumps(inputs, ensure_ascii=False)
        return json.dumps({"arguments_as_recorded": recorded}, ensure_ascii=False)
    if "<" not in encoded:
        return encoded
    return json.dumps(_sent_keys(inputs, safe, parameters=True), ensure_ascii=False)


def _image(block: dict) -> dict:
    path = Path(block["path"])
    if not path.exists():
        return {"type": "text", "text": "[the picture is no longer on file]"}
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image_url",
            "image_url": {"url": f"data:{block.get('media_type', 'image/png')};base64,{data}"}}


def _shape(messages: list[dict], tools: list[dict]) -> tuple:
    """A cheap mark of a request's lists, so a list changed in place between a count and
    the request is never taken for the one counted."""
    last = messages[-1] if messages else None
    return (len(messages), len(tools),
            len(last["content"]) if isinstance(last, dict) and "content" in last else None)


def _same_request(kept: tuple, system: list[dict], messages: list[dict], tools: list[dict]) -> bool:
    k_system, k_messages, k_tools, shape = kept
    return (k_system is system and k_messages is messages and k_tools is tools
            and shape == _shape(messages, tools))


def same_template(a: object, b: str) -> bool:
    """The same template, whatever line ends or trailing blank the server keeps
    (build b13171 drops the file's last new line in /props)."""
    return (
        isinstance(a, str) and a.replace("\r\n", "\n").rstrip() == b.replace("\r\n", "\n").rstrip()
    )


class LocalModel:
    chat_path = "/v1/chat/completions"

    def __init__(self, settings: Settings, *, http: Optional[httpx.Client] = None,
                 api_key: Optional[Callable[[], Optional[str]]] = None,
                 lora_facts: Optional[Callable[[], Optional[dict]]] = None):
        self.s = settings


        self.lora_facts = lora_facts or (lambda: None)
        self.url = settings.server_url.rstrip("/")
        self.http = http or httpx.Client(timeout=httpx.Timeout(
            settings.request_timeout_seconds, connect=10.0))
        self.api_key = api_key or (lambda: None)
        self._props: Optional[dict] = None
        self._template_sha256: str | None = None
        self._lora: Optional[dict] = None
        self._defused_logged = 0




        self._counted: Optional[tuple] = None

    def _headers(self) -> dict:
        key = self.api_key()
        return {"Authorization": f"Bearer {key}"} if key else {}



    def check(self, *, require_addon_path: bool = False) -> dict:
        """Read the server's own account of itself and refuse a setup that would
        break the life: a window smaller than the settings assume, a thinking
        level the model's template rejects, a template other than the one the
        settings name, or a special token of the model the harness does not know."""
        try:
            r = self.http.get(f"{self.url}/props", timeout=30.0, headers=self._headers())
        except httpx.HTTPError as e:
            raise ModelUnavailable(f"no model server at {self.url}: {e}") from e
        if r.status_code >= 500:
            raise ModelUnavailable(f"the model server answered {r.status_code}")
        if r.status_code != 200:
            raise ModelFatal(f"the model server answered {r.status_code} to /props")
        props = r.json()
        n_ctx = int((props.get("default_generation_settings") or {}).get("n_ctx") or 0)
        if n_ctx and n_ctx < self.s.context_tokens:
            raise ModelFatal(f"the server's context is {n_ctx} tokens; the settings need "
                             f"{self.s.context_tokens}")
        caps = props.get("chat_template_caps") or {}
        level = self.s.thinking_level
        if level and level in (caps.get("reasoning_effort_rejected") or []):
            raise ModelFatal(f"the model's template rejects thinking level {level!r}")
        template = props.get("chat_template")
        if self.s.chat_template_file is not None:
            try:
                wanted = self.s.chat_template_file.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as e:
                raise ModelFatal(f"chat_template_file could not be read: {e}") from e
            if not same_template(template, wanted):
                raise ModelFatal(
                    f"the server's chat template is not the one in "
                    f"{self.s.chat_template_file} (chat_template_file); start the "
                    f"server with --chat-template-file set to it"
                )
            template = wanted
        elif template is not None and not isinstance(template, str):
            raise ModelUnavailable("the server reported an invalid chat template")
        try:
            self._check_special_tokens()
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
            raise ModelUnavailable(f"the special tokens could not be checked: {e}") from e
        self._lora = self._check_lora(require_addon_path=require_addon_path)
        self._props = props
        self._template_sha256 = hashlib.sha256(template.encode()).hexdigest() if template else None
        return self.stamp()

    def _check_lora(self, *, require_addon_path: bool = False) -> dict | None:
        """(Settings.lora_file) The server must hold exactly the add-on the settings name, at
        their scale, as it reports them (/lora-adapters); then the add-on as each reply's stamp
        names it: its path, sha256 and scale. An optional full path check is for replay."""
        if self.s.lora_file is None:
            if require_addon_path:
                raise ModelFatal("no add-on path was configured")
            return None
        try:
            r = self.http.get(f"{self.url}/lora-adapters", timeout=30.0, headers=self._headers())
        except httpx.HTTPError as e:
            raise ModelUnavailable(f"the server's LoRA add-ons could not be read: {e}") from e
        if r.status_code >= 500:
            raise ModelUnavailable(f"the model server answered {r.status_code} to /lora-adapters")
        if r.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            raise ModelFatal(f"access denied to /lora-adapters (HTTP {r.status_code})")
        try:
            adapters = r.json() if r.status_code == httpx.codes.OK else None
            held = [
                (Path(str(a["path"]).replace("\\", "/")).name, float(a["scale"])) for a in adapters
            ]
        except (ValueError, TypeError, KeyError):
            raise ModelFatal(
                f"the server did not say which LoRA add-ons it holds "
                f"(/lora-adapters answered {r.status_code}); lora_file names "
                f"{self.s.lora_file}"
            ) from None
        wanted = (self.s.lora_file.name, float(self.s.lora_scale))
        tolerance = 1e-6
        if (
            len(held) != 1
            or held[0][0] != wanted[0]
            or not math.isfinite(wanted[1])
            or not math.isfinite(held[0][1])
            or abs(held[0][1] - wanted[1]) > tolerance
        ):
            said = ", ".join(f"{name} at scale {scale}" for name, scale in held) or "none"
            raise ModelFatal(
                f"the server holds LoRA add-ons: {said}; the settings name "
                f"{wanted[0]} at scale {wanted[1]} (lora_file, lora_scale): start "
                f"the server with --lora set to it"
            )
        if require_addon_path:

            reported = Path(str(adapters[0]["path"]))
            if (
                not reported.is_absolute()
                or reported != self.s.lora_file
                or held[0][1] != wanted[1]
            ):
                raise ModelFatal("the server did not report the configured add-on path and scale")
        return self._addon_stamp(wanted[1], str(adapters[0]["path"]))

    def _addon_stamp(self, scale: float, reported_path: str) -> dict:
        facts = self.lora_facts()
        if facts is not None:
            digest = facts["lora_sha256"]
        else:
            from .model_state import checksum

            try:
                digest = checksum(self.s.lora_file)
            except OSError as e:
                raise ModelFatal(f"lora_file could not be read: {e}") from e
        stamp = {"file": str(self.s.lora_file), "sha256": digest, "scale": scale}
        if facts is None:

            stamp["sha256_source"] = "local file"
            stamp["reported_path"] = reported_path
        return stamp

    def _tokenize(self, text: str, special: bool, timeout: float = 30.0,
                  pieces: bool = False) -> list:
        body = {"content": text, "add_special": False, "parse_special": special}
        if pieces:
            body["with_pieces"] = True
        r = self.http.post(f"{self.url}/tokenize", timeout=timeout, headers=self._headers(),
                           json=body)
        r.raise_for_status()
        tokens = r.json()["tokens"]
        if not isinstance(tokens, list):
            raise ValueError("invalid token list")
        if pieces:
            return tokens
        ids = [t["id"] if isinstance(t, dict) else t for t in tokens]
        if any(type(t) is not int or t < 0 for t in ids):
            raise ValueError("invalid token id")
        return ids

    def _piece(self, token: int) -> str:
        r = self.http.post(f"{self.url}/detokenize", timeout=30.0, headers=self._headers(),
                           json={"tokens": [token]})
        r.raise_for_status()
        return str(r.json().get("content") or "")

    def _check_special_tokens(self) -> None:
        """Every marker in SPECIAL_TOKENS must be one token of the loaded model, and
        the model must have no special token besides them: the ids around them are
        each looked at (a special token is one that is read as itself only when
        special tokens are parsed). Made harmless, none may still be read as one."""
        if self.s.strata_config is not None:
            r = self.http.post(f"{self.url}/specials", headers=self._headers(), json={})
            r.raise_for_status()
            if set(r.json()["tokens"]) != set(SPECIAL_TOKENS):
                raise ModelFatal("Strata's special token list differs from the harness")
            return
        ids: dict[int, str] = {}
        for marker in SPECIAL_TOKENS:
            got = self._tokenize(marker, True)
            if len(got) != 1:
                raise ModelFatal(f"{marker} is not a special token of the loaded model, so the "
                                 f"harness's list of them (world/clean.py) does not fit it")
            ids[got[0]] = marker
        for marker in SPECIAL_TOKENS:
            if set(self._tokenize(defuse_special_tokens(marker)[0], True)) & set(ids):
                raise ModelFatal(f"{marker}, made harmless, is still read as a special token")
        low, high = min(ids), max(ids)
        top = min(self._vocab_size() or high + SCAN_BEFORE + 1, high + SCAN_AFTER + 1)
        for token in chain(range(0, min(SCAN_BEFORE, low)),
                           range(max(SCAN_BEFORE, low - SCAN_BEFORE), top)):
            if token in ids:
                continue
            piece = self._piece(token)
            if piece and self._tokenize(piece, True) == [token] \
                    and self._tokenize(piece, False) != [token]:
                raise ModelFatal(f"the loaded model has a special token the harness does not "
                                 f"make harmless: {piece!r} (id {token}); add it to "
                                 f"SPECIAL_TOKENS in world/clean.py")

    def _vocab_size(self) -> Optional[int]:
        try:
            r = self.http.get(f"{self.url}/v1/models", timeout=30.0, headers=self._headers())
            return int(r.json()["data"][0]["meta"]["n_vocab"]) if r.status_code == 200 else None
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
            return None

    def stamp(self) -> dict:
        p = self._props or {}
        return {
            "model": self.s.model,
            "model_file": p.get("model_path"),
            "quant": p.get("model_ftype"),
            "engine": (p.get("build_info") or "Strata")
            if self.s.strata_config
            else (f"llama.cpp {p.get('build_info')}" if p.get("build_info") else None),
            "context_tokens": (p.get("default_generation_settings") or {}).get("n_ctx"),
            "chat_template_sha256": self._template_sha256,

            **({"lora": self._lora} if self._lora is not None else {}),


            "settings": self._sampler()
            | {
                "thinking_level": self.s.thinking_level,
                "keep_thinking": self.s.keep_thinking,
                "line_role": self.s.line_role,
                "mail_delivery": self.s.mail_delivery,
            }
            | ({"thought_repeats_left_out": True} if self.s.thought_repeats_left_out else {}),
        }

    def _sampler(self) -> dict:
        sampler = {"temperature": self.s.temperature, "top_p": self.s.top_p,
                   "top_k": self.s.top_k, "min_p": self.s.min_p,
                   "presence_penalty": self.s.presence_penalty}
        if self.s.repeat_penalty is not None:
            sampler["repeat_penalty"] = self.s.repeat_penalty
        if self.s.seed is not None:
            sampler["seed"] = self.s.seed
        return sampler



    def _chat_fields(self, system: list[dict], messages: list[dict], tools: list[dict],
                     defused: Optional[Defused] = None, keep: bool = False) -> dict:
        """The request's chat part. `keep` (counting): kept for the request that follows it
        with the same objects, which then takes it instead of building it again."""
        kept, self._counted = self._counted, None
        if kept is not None and not keep and _same_request(kept[0], system, messages, tools):
            if defused is not None:
                defused.update(kept[2])
            return dict(kept[1])
        counted = Defused()
        body = self._build_chat_fields(system, messages, tools, counted)
        if defused is not None:
            defused.update(counted)
        if keep:
            self._counted = ((system, messages, tools, _shape(messages, tools)), body, counted)
        return dict(body)

    def _build_chat_fields(self, system: list[dict], messages: list[dict], tools: list[dict],
                           defused: Optional[Defused] = None) -> dict:
        body: dict[str, Any] = {
            "messages": to_openai_messages(system, messages, keep_thinking=self.s.keep_thinking,
                                           defused=defused, line_role=self.s.line_role,
                                           circling=(Limits.of(self.s) if
                                                     self.s.thought_repeats_left_out else None)),
            "tools": [as_openai(t) for t in tools],
        }
        if self.s.thinking_level:
            body["reasoning_effort"] = self.s.thinking_level
        if self.s.template_kwargs:
            body["chat_template_kwargs"] = dict(self.s.template_kwargs)
        return body

    def count_tokens(self, *, model: str, system: list[dict], messages: list[dict],
                     tools: list[dict]) -> Optional[int]:
        """Exact size of a request: the server renders it, then counts it. Pictures
        are not in that count; each is added at its settings value."""
        try:
            fields = self._chat_fields(system, messages, tools, keep=True)
            if self.s.strata_config:
                fields = {**fields, "count_only": True}
            r = self.http.post(
                f"{self.url}/apply-template", headers=self._headers(), json=fields, timeout=120.0
            )
            r.raise_for_status()
            if self.s.strata_config:
                count = r.json()["count"]
                if type(count) is not int or count < 0:
                    return None
                return count + self.s.screenshot_tokens * sum(
                    b["type"] == "image" for m in messages for b in m["content"]
                )
            r = self.http.post(
                f"{self.url}/tokenize",
                timeout=120.0,
                headers=self._headers(),
                json={"content": r.json()["prompt"], "add_special": False, "parse_special": True},
            )
            r.raise_for_status()
            count = len(r.json()["tokens"])
        except (httpx.HTTPError, KeyError, ValueError):
            return None
        pictures = sum(1 for m in messages for b in m["content"] if b["type"] == "image")
        return count + pictures * self.s.screenshot_tokens

    def rendered_prompt(self, *, system: list[dict], messages: list[dict],
                        tools: list[dict]) -> Optional[str]:
        """The request as the server's chat template renders it, as text (pictures
        are not in it), or None if the server cannot give it now. /apply-template
        does not touch the context (see config)."""
        try:
            r = self.http.post(f"{self.url}/apply-template", headers=self._headers(),
                               json=self._chat_fields(system, messages, tools), timeout=120.0)
            r.raise_for_status()
            return str(r.json()["prompt"])
        except (httpx.HTTPError, KeyError, ValueError):
            return None

    def count_text(self, text: str) -> Optional[int]:
        """The tokens of one text as the server's tokenizer reads it (the text as it
        is sent: special tokens made harmless, none parsed), or None if it cannot be
        counted now (within TOKENIZE_SECONDS). /tokenize does not touch the life's
        context (see config)."""
        try:
            return len(self._tokenize(defuse_special_tokens(text)[0], False,
                                      timeout=TOKENIZE_SECONDS))
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return None

    def text_pieces(self, text: str) -> Optional[list[bytes]]:
        """The tokens of one text as count_text reads it, each as its bytes (so a cut
        can be made where they say), in one question with a short wait; None if the
        server cannot give them now."""
        try:
            tokens = self._tokenize(defuse_special_tokens(text)[0], False,
                                    timeout=TOKENIZE_SECONDS, pieces=True)
            out = []
            for t in tokens:
                piece = t["piece"]
                out.append(piece.encode("utf-8") if isinstance(piece, str) else bytes(piece))
            return out
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return None

    def request_body(self, *, model: str, system: list[dict], messages: list[dict],
                     tools: list[dict], max_tokens: int, thinking_tokens: Optional[int] = None,
                     defused: Optional[Defused] = None) -> dict:
        """The body of one reply's request, exactly as `create` sends it (the trials'
        `moment` command keeps it for a reader)."""
        body = self._chat_fields(system, messages, tools, defused) | self._sampler() | {
            "model": model, "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True}, "cache_prompt": True,


            "reasoning_control": True,
            "reasoning_budget_message": f"\n{self.s.thinking_stop_line}\n",
        }
        if thinking_tokens is not None:
            body["reasoning_budget_tokens"] = thinking_tokens
        return body

    def create(self, *, model: str, system: list[dict], messages: list[dict],
               tools: list[dict], max_tokens: int, thinking_tokens: Optional[int] = None,
               watch: Optional[Watch] = None) -> ModelReply:
        defused = Defused()
        body = self.request_body(model=model, system=system, messages=messages, tools=tools,
                                 max_tokens=max_tokens, thinking_tokens=thinking_tokens,
                                 defused=defused)
        self._log_defused(defused)


        may_begin = getattr(watch, "may_begin", None)
        if may_begin is not None and not may_begin():
            raise StopRequested()
        started = time.monotonic()
        silence = _Silence(self.s.chunk_timeout_seconds)
        try:
            reply = self._stream(body, watch, silence)
        except (httpx.TransportError, httpx.StreamError, httpx.DecodingError) as e:
            if silence.fired:
                raise ModelUnavailable(f"the reply stream was silent for "
                                       f"{self.s.chunk_timeout_seconds:g} seconds") from e
            if isinstance(e, httpx.ReadTimeout) and not silence.heard:
                raise ModelUnavailable(f"no part of the reply came within "
                                       f"{self.s.first_chunk_timeout_seconds:g} seconds") from e
            raise ModelUnavailable(self._broke_off(e)) from e
        finally:
            silence.end()
        reply.seconds = round(time.monotonic() - started, 2)
        return reply

    @staticmethod
    def _broke_off(error: Exception) -> str:
        return f"{type(error).__name__}: {error}"

    def _log_defused(self, defused: Defused) -> None:
        """A context only grows, so the count changes only when a new special token
        written as text came in (or a new context began): logged then."""
        total = sum(defused.values())
        if total != self._defused_logged:
            self._defused_logged = total
            parts = ", ".join(f"{role} {n}" for role, n in sorted(defused.items()))
            host_log(self.s.host_log_path, f"special tokens written as text were made harmless "
                                           f"in the request: {total}" + (f" ({parts})" if parts else ""),
                     self.s.log_max_bytes)

    def _reply_events(self, response, heard):
        return _events(response, heard)

    def _stream(self, body: dict, watch: Optional[Watch],
                silence: Optional["_Silence"] = None) -> ModelReply:
        thought: list[str] = []
        text: list[str] = []
        calls: dict[int, dict] = {}
        finish, usage, timings, done = None, {}, {}, False
        closed: Optional[Verdict] = None
        asked_at = 0
        stopped: Optional[Verdict] = None

        silence = silence or _Silence(self.s.chunk_timeout_seconds)



        timeout = httpx.Timeout(self.s.first_chunk_timeout_seconds, connect=10.0)
        with self.http.stream("POST", f"{self.url}{self.chat_path}", json=body,
                              headers=self._headers(), timeout=timeout) as r:
            if r.status_code != 200:
                self._refused(r)
            for chunk in self._reply_events(r, silence.heard_now):
                silence.watch(r)
                if chunk.get(DONE):
                    done, stopped = True, chunk.get("interruption")
                    break

                if chunk.get("timings"):
                    timings = chunk["timings"]
                if chunk.get("usage"):
                    usage = chunk["usage"]
                came = False
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    finish = choice.get("finish_reason") or finish
                    came = came or bool(delta.get("tool_calls"))
                    for call in delta.get("tool_calls") or []:
                        _add_call(calls, call)
                        told = getattr(watch, "call_piece", None)
                        if told is not None:
                            told(call.get("function") or {})
                    for stream, piece, store in ((THINKING, delta.get("reasoning_content"), thought),
                                                 (TEXT, delta.get("content"), text)):
                        if not piece:
                            continue
                        came = True
                        store.append(piece)
                        if watch is None:
                            continue


                        verdict = watch(stream, piece)
                        if verdict is None:
                            continue
                        if stream == THINKING and verdict.kind == "circling" and not closed \
                                and self._end_thinking(chunk.get("id")):
                            closed, asked_at = verdict, sum(map(len, thought))
                            restart = getattr(watch, "restart", None)
                            if restart is not None:
                                restart(THINKING)
                        else:
                            stopped = verdict
                each = getattr(watch, "each", None)
                if came and each is not None and finish is None and not stopped:
                    stopped = each()
                if stopped:
                    break
        if not stopped and finish is None and not done:
            raise ModelUnavailable("the reply stream ended before the reply did "
                                   "(no finish reason and no end mark)")

        thinking_text = "".join(thought)


        if closed is not None and stopped is None and self.s.thinking_end_checked \
                and self.s.thinking_stop_line not in thinking_text[asked_at:]:




            host_log(self.s.host_log_path, f"the guard saw circling ({closed.fact}) at the "
                                           f"end of a thinking that had ended by itself before "
                                           f"it could be ended; nothing was ended or told",
                     self.s.log_max_bytes)
            closed = None
        backstop = closed is None and stopped is None \
            and self._ended_at_budget(thinking_text, body.get("reasoning_budget_tokens"), usage)
        said = "".join(text)
        thinking_text, said = self._storable(thinking_text, said)
        content: list[dict] = []
        if thinking_text:
            content.append({"type": THINKING, "thinking": thinking_text})
        if text:
            content.append({"type": TEXT, "text": said})


        kept = [c for _, c in sorted(calls.items()) if not stopped or _whole(c)]
        unrun = []
        if stopped and stopped.kind == FOR_MESSAGE:
            kept, unrun = [], [
                written(f"{c['name']} {c['arguments']}") for _, c in sorted(calls.items())
            ]
        if any(_unwritable(c["name"]) or _unwritable(c["arguments"]) for c in kept):


            host_log(self.s.host_log_path, "a tool call's name or arguments held a lone half of "
                                           "a surrogate pair; it was stored as its escape (\\uXXXX)",
                     self.s.log_max_bytes)
        content += [_tool_use(c, getattr(self.s, "arguments_read_strictly", False)) for c in kept]
        return ModelReply(
            content=content,
            stop_reason="stopped"
            if stopped
            else _STOP_REASONS.get(finish or "", finish or "unknown"),
            usage={
                "input_tokens": int(usage.get("prompt_tokens") or 0),
                "output_tokens": int(usage.get("completion_tokens") or 0),
                "cached_tokens": int(
                    (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
                ),
                "tokens_per_second": timings.get("predicted_per_second"),
                "prompt_per_second": timings.get("prompt_per_second"),
            },
            thinking_closed=closed,
            stopped=stopped,
            backstop=backstop,
            unrun=unrun,
            finished_at_hold=stopped is not None and finish is not None,
        )

    def _storable(self, thinking: str, said: str) -> tuple[str, str]:
        """Only a server that misbehaves sends a lone half of a surrogate pair in a reply's
        text: it cannot be stored (the archive would refuse the reply), so it becomes "?"
        as tools.safe_text makes it, and the host log says so."""
        if not (_unwritable(thinking) or _unwritable(said)):
            return thinking, said
        words = "a reply's text or thinking held a lone half of a surrogate pair; "
        words += 'it was stored as "?"'
        host_log(self.s.host_log_path, words, self.s.log_max_bytes)
        return _writable(thinking), _writable(said)

    def _ended_at_budget(self, thinking: str, budget: Optional[int], usage: dict) -> bool:
        """Whether the server ended this thinking because it had reached the size the request
        set (`budget`, reasoning_budget_tokens). Then it ends with the harness's line; but the
        model, with such lines in its context, also writes the line itself (8 of 28 replies),
        so the line alone proves nothing: the thinking before it must have that size, as the
        server counts it. Not known (no count to be had): False, and nothing is said."""
        line = self.s.thinking_stop_line
        if budget is None or not thinking.rstrip().endswith(line):
            return False
        written = usage.get("completion_tokens")
        if written is not None and written + BUDGET_SLACK < budget:
            detail = f"the reply had {written:,} tokens"
        else:
            try:
                before = thinking[: thinking.rindex(line)].removesuffix("\n")
                count = len(self._tokenize(before, False, timeout=TOKENIZE_SECONDS))
            except (httpx.HTTPError, KeyError, ValueError, TypeError, RecursionError):
                detail = "the thinking could not be counted"
            else:

                if count >= budget:
                    return True
                detail = f"counted {count:,} tokens before the line"
        host_log(
            self.s.host_log_path,
            f"a thinking ended with the harness's line but a stop at {budget:,} tokens "
            f"was not confirmed ({detail}); nothing told",
            self.s.log_max_bytes,
        )
        return False

    def _end_thinking(self, completion_id: Optional[str]) -> bool:
        """Ask the server to end the thinking of the reply now being written."""
        if not completion_id or self.s.strata_config is not None:
            return False
        try:
            r = self.http.post(f"{self.url}/v1/chat/completions/control", timeout=30.0,
                               headers=self._headers(),
                               json={"id": completion_id, "action": "reasoning_end"})
            result = r.json() if r.status_code == httpx.codes.OK else None
            return isinstance(result, dict) and result.get("success") is True
        except (httpx.HTTPError, ValueError, RecursionError):
            return False

    def _refused(self, response: httpx.Response) -> None:
        """An answer other than a reply."""
        self._raise_for(response.status_code, response.read().decode("utf-8", "replace"))

    @staticmethod
    def _raise_for(status: int, body: str) -> None:
        detail = body[:500]
        if status >= 500 or status in (408, 409, 429):
            raise ModelUnavailable(f"{status}: {detail}")
        raise ModelFatal(f"{status}: {detail}")


class _Silence:
    """Cuts a reply stream that stays silent too long once it has begun: a
    server that hangs mid-reply would otherwise hold the loop until the read
    timeout meant for the first part. A thread looks once a second; when the
    stream has been silent `seconds`, it shuts the connection's socket, which
    ends the blocked read with an error (`fired` then says why)."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.heard = False
        self.fired = False
        self._last = time.monotonic()
        self._response: Optional[httpx.Response] = None
        self._done = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def heard_now(self) -> None:
        self.heard = True
        self._last = time.monotonic()

    def watch(self, response: httpx.Response) -> None:
        if self._thread is None:
            self._response = response
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def end(self) -> None:
        self._done.set()

    def _run(self) -> None:
        while not self._done.wait(min(1.0, self.seconds / 4)):
            if time.monotonic() - self._last >= self.seconds:
                self.fired = True
                _cut(self._response)
                return


def _cut(response: Optional[httpx.Response]) -> None:
    """Shut the socket under a streamed response, so a read blocked on it ends."""
    if response is None:
        return
    stream = response.extensions.get("network_stream")
    sock = stream.get_extra_info("socket") if stream is not None else None
    if sock is None:
        response.close()
        return
    for end in (lambda: sock.shutdown(socket.SHUT_RDWR),
                sock.close):
        try:
            end()
        except OSError:
            pass


def _events(response: httpx.Response,
            heard: Callable[[], None] = lambda: None,
            adapt: Callable[[dict], dict] = lambda chunk: chunk) -> Iterator[dict]:
    """The streamed chunks, then {DONE: True} if the stream's end mark came.
    Anything that is not a JSON object is a broken stream. `heard` is told of
    every line that arrives. `adapt` makes a provider's own way of writing a chunk the plain one."""
    for line in response.iter_lines():
        heard()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            yield {DONE: True}
            return
        try:
            chunk = json.loads(data)
        except (ValueError, RecursionError) as e:
            raise ModelUnavailable(f"the reply stream could not be read: {e}") from e
        if not isinstance(chunk, dict):
            raise ModelUnavailable("the reply stream could not be read: a chunk was not an object")
        chunk = adapt(chunk)
        if "error" in chunk:
            raise ModelUnavailable(f"the server reported an error mid-reply: {chunk['error']}")
        _check_chunk(chunk)
        yield chunk


def _field(obj: dict, name: str, kind: type):
    """Only validate fields the client reads. Optional stream fields may be null."""
    value = obj.get(name)
    if value is not None and (
        type(value) is not kind or (kind is int and not 0 <= value <= MAX_STORED_INTEGER)
    ):
        raise ModelUnavailable(f"invalid reply field: {name}")
    return value


def _objects(obj: dict, name: str) -> Iterator[dict]:
    for item in _field(obj, name, list) or ():
        if not isinstance(item, dict):
            raise ModelUnavailable(f"invalid reply item in {name}")
        yield item


def _check_chunk(chunk: dict) -> None:
    """Reject malformed data before any part of it reaches a watcher."""
    if DONE in chunk:
        raise ModelUnavailable("invalid reply end mark")
    _field(chunk, "id", str)
    for choice in _objects(chunk, "choices"):
        _field(choice, "finish_reason", str)
        delta = _field(choice, "delta", dict) or {}
        _field(delta, "reasoning_content", str)
        _field(delta, "content", str)
        for call in _objects(delta, "tool_calls"):
            _field(call, "index", int)
            function = _field(call, "function", dict) or {}
            _field(function, "name", str)
            _field(function, "arguments", str)
    usage = _field(chunk, "usage", dict) or {}
    _field(usage, "prompt_tokens", int)
    _field(usage, "completion_tokens", int)
    details = _field(usage, "prompt_tokens_details", dict) or {}
    _field(details, "cached_tokens", int)
    timings = _field(chunk, "timings", dict) or {}
    for key in ("predicted_per_second", "prompt_per_second"):
        speed = timings.get(key)
        if speed is not None and not (
            (type(speed) is int and 0 <= speed <= MAX_STORED_INTEGER)
            or (isinstance(speed, float) and math.isfinite(speed))
        ):
            raise ModelUnavailable(f"invalid reply field: {key}")


def _unwritable(text: str) -> bool:
    """Whether `text` holds a lone half of a surrogate pair (it cannot be written as UTF-8)."""
    try:
        text.encode("utf-8")
        return False
    except UnicodeEncodeError:
        return True


def _writable(text: str) -> str:
    """`text` with each lone half of a surrogate pair made "?" (as tools.safe_text does)."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _add_call(calls: dict[int, dict], piece: dict) -> None:
    call = calls.setdefault(int(piece.get("index") or 0), {"name": "", "arguments": ""})
    fn = piece.get("function") or {}
    call["name"] += fn.get("name") or ""
    call["arguments"] += fn.get("arguments") or ""


def _whole(call: dict) -> bool:
    """A call that had arrived in full: a name, and arguments that read as an object (or
    that are kept as written only for what they hold: nested too deep, or a lone half of a
    surrogate pair; both are complete)."""
    raw = call["arguments"]
    if not call["name"] or not all_closed(raw):
        return False
    if depth(raw) > MAX_DEPTH:
        return raw.lstrip().startswith("{")
    try:
        return isinstance(json.loads(raw), dict)
    except (ValueError, RecursionError):
        return False


def _tool_use(call: dict, strictly: bool = False) -> dict:
    """One finished tool call. Arguments that are not a JSON object (cut off, or
    not JSON at all) are not repaired: they are kept word for word under one
    name, so the strict check can say what was wrong, and so the record can be
    sent back to the server, which refuses a past call it cannot parse. `strictly`
    (Settings.arguments_read_strictly): so are arguments that name one argument twice
    (toolcheck.read_arguments).

    The id is the harness's own: it must never repeat within a life."""




    return {"type": "tool_use", "id": f"call_{uuid.uuid4().hex}",
            "name": written(call["name"]), "input": read_arguments(call["arguments"], strictly)}
