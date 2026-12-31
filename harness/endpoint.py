"""Attach to a trusted local Chat Completions server without owning its process."""

import argparse
import json
import os
import re
import socket
import sys
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import httpx

from . import context_limits
from .config import Settings
from .local_client import DONE, LocalModel, to_openai_messages
from .model import ModelFatal, ModelUnavailable, Verdict
from .naming import second
from .toolcheck import as_openai

LAST_PORT = 65535


def origin(url: str) -> str:
    """Accept loopback only, with an optional API version. Do not forward private data via DNS."""
    match = re.fullmatch(r"http://(127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})(?:/v1)?/?", url)
    if not match or not 1 <= int(match[2]) <= LAST_PORT:
        raise ValueError("Use a local HTTP server URL such as http://127.0.0.1:1234/v1")
    host = "127.0.0.1" if match[1] == "localhost" else match[1]
    return f"http://{host}:{int(match[2])}"


def validate(s: Settings) -> None:
    if not s.external_inference:
        raise ValueError('inference must be "managed", "openai" or "openai-vision"')
    origin(s.server_url)
    if not s.model.strip() or not s.model.isprintable():
        raise ValueError("Set model to the exact ID served by the endpoint")
    if s.max_output_tokens is not None and _positive_int(s.max_output_tokens) is None:
        raise ValueError("max_output_tokens must be a positive integer")
    if getattr(s, "strata_config", None):
        raise ValueError("Use a fresh endpoint profile without strata_config")
    if s.world == "vm" and not s.supports_images and not second(s):
        raise ValueError(
            "Text-only VM profiles need the current description without screenshot controls"
        )
    context_limits.check(s, external=True)
    key = os.getenv("HARNESS_MODEL_API_KEY", "")
    if key and not re.fullmatch(r"[!-~]+", key):
        raise ValueError("HARNESS_MODEL_API_KEY must contain only printable non-space ASCII")


def _positive_int(value: object) -> int | None:
    return value if type(value) is int and 0 < value <= sys.maxsize else None


def _listed_window(row: dict) -> int | None:
    """What an entry of /v1/models says a request may hold. vLLM and oMLX call it max_model_len."""
    told = (row.get("loaded_context_length"), row.get("max_model_len"))
    return min(filter(None, map(_positive_int, told)), default=None)


def context_report(row: dict, props: dict) -> dict:
    """Report a per-request window, never the total cache or the training size as loaded."""
    meta = row.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    settings = props.get("default_generation_settings")
    settings = settings if isinstance(settings, dict) else {}
    loaded = (
        _listed_window(row),
        _positive_int(settings.get("n_ctx")),
        _positive_int(row.get("n_ctx_per_seq")),
    )
    trained = _positive_int(meta.get("n_ctx_train")) or _positive_int(row.get("n_ctx_train"))
    return {"loaded": min(filter(None, loaded), default=None), "trained": trained}


def _reported_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


@dataclass(frozen=True)
class _Capabilities:
    """Optional deployment metadata on a /v1/models entry. None means unknown."""

    loaded_context_tokens: int | None = None
    max_output_tokens: int | None = None
    tool_streaming: bool | None = None
    vision: bool | None = None
    reasoning_preservation: bool | None = None
    token_counting: bool | None = None

    @classmethod
    def from_model(cls, model: dict) -> "_Capabilities":
        flags = model.get("capabilities")
        if not isinstance(flags, dict):
            flags = {}

        return cls(
            loaded_context_tokens=_listed_window(model),
            max_output_tokens=_positive_int(model.get("max_output_tokens")),
            tool_streaming=_reported_bool(flags.get("tool_streaming")),
            vision=_reported_bool(flags.get("vision")),
            reasoning_preservation=_reported_bool(flags.get("reasoning_preservation")),
            token_counting=_reported_bool(flags.get("token_counting")),
        )

    def validate(self, s: Settings) -> None:
        if self.loaded_context_tokens is not None and s.context_tokens > self.loaded_context_tokens:
            raise ModelFatal(
                f"The endpoint reports a loaded context of {self.loaded_context_tokens} tokens, "
                f"below the configured {s.context_tokens} tokens. Reload the server with a larger "
                "context per request or choose a smaller size in Run Management."
            )
        if (
            self.max_output_tokens is not None
            and s.max_output_tokens is not None
            and s.max_output_tokens > self.max_output_tokens
        ):
            raise ModelFatal(
                f"The endpoint reports a maximum output of {self.max_output_tokens} tokens, "
                f"below the configured {s.max_output_tokens} tokens"
            )
        if self.tool_streaming is False:
            raise ModelFatal("The endpoint reports no streaming tool support for this model")
        if self.vision is False and s.supports_images:
            raise ModelFatal("The endpoint reports no image support for this model")


def _check_calls(delta, ids):
    for call in delta.get("tool_calls") or []:
        index = call.get("index")
        if type(index) is not int or index < 0:
            raise ModelUnavailable("Missing tool call index")
        key = call.get("id")
        if key is None:
            continue
        if not isinstance(key, str) or not key:
            raise ModelUnavailable("Invalid tool call ID")
        if (index not in ids and key in ids.values()) or ids.setdefault(index, key) != key:
            raise ModelUnavailable("Conflicting tool call IDs")


class _Tags:
    """Takes the thinking out of a reply's text, for an engine that leaves it there between
    <think> and </think>. Marks may be cut anywhere between two pieces."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self, opened: bool = False):
        """opened: the engine's template wrote the opening mark, only the closing one comes."""
        self._kept, self._mark = "", self.CLOSE if opened else self.OPEN

    def split(self, piece: str, *, last: bool = False) -> tuple[str, str]:
        """(thinking, text) of what is certain now."""
        thinking, said, self._kept = "", "", self._kept + piece
        if self._mark == self.OPEN:
            start = self._kept.lstrip()
            if len(start) < len(self.OPEN) and self.OPEN.startswith(start):
                return ("", self._take()) if last else ("", "")
            opened = start.startswith(self.OPEN)
            self._mark = self.CLOSE if opened else None
            self._kept = start[len(self.OPEN) :] if opened else self._kept
        if self._mark == self.CLOSE:
            thinking, closed, after = self._kept.partition(self.CLOSE)
            if closed:
                self._mark, self._kept = None, after.lstrip("\n")
            else:
                sure = len(self._kept) if last else self._sure()
                thinking, self._kept = self._kept[:sure], self._kept[sure:]
        if self._mark is None:
            said = self._take()
        return thinking, said

    def _take(self) -> str:
        text, self._kept = self._kept, ""
        return text

    def _sure(self) -> int:
        """Up to where no closing mark can have begun."""
        for size in range(min(len(self.CLOSE) - 1, len(self._kept)), 0, -1):
            if self._kept.endswith(self.CLOSE[:size]):
                return len(self._kept) - size
        return len(self._kept)


class EndpointModel(LocalModel):
    """Reuse the guarded streaming client. Nothing here starts or stops an engine. `found`: what the
    test of this engine found (own_engine.FOUND). Without it nothing but plain Chat Completions is
    used."""

    models_path = "/v1/models"
    broken_stream = "The local inference stream failed"

    def __init__(self, settings, *, held=lambda: False, transport=None, found=None, api_key=None):
        url = self._address(settings)
        self.found = found or {}
        self._answers = self.found.get("answers", False)
        self.keeps_thinking = self._answers and settings.keep_thinking
        self.reports_size = self.found.get("usage", False)
        self._held = held
        self._socket = None
        self._cancel_reason = None
        self._capabilities = _Capabilities()
        key = api_key or (lambda: os.getenv("HARNESS_MODEL_API_KEY"))
        super().__init__(settings, http=self._client(transport), api_key=key)
        self.url = url

    def _address(self, settings):
        validate(settings)
        return origin(settings.server_url)

    def _client(self, transport, **more):
        return httpx.Client(
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            limits=httpx.Limits(max_keepalive_connections=0),
            event_hooks={"request": [self._track_request]},
            **more,
        )

    def _track_request(self, request):


        if self._held():
            raise ModelUnavailable("PC mode is active")
        request.extensions["trace"] = self._connected

    def _connected(self, event, info):
        if event == "connection.connect_tcp.complete":
            self._socket = info["return_value"].get_extra_info("socket")
            if self._held():
                self.cancel()
                raise ModelUnavailable("PC mode is active")

    def cancel(self, reason=None):
        sock = self._socket
        if sock is not None:
            self._cancel_reason = reason
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                sock.close()

    def _model_records(self) -> list[dict]:
        try:
            url = self.url + self.models_path
            response = self.http.get(url, headers=self._headers(), timeout=10)
            if response.status_code != httpx.codes.OK:
                self._refused(response)
            data = self._rows(response.json())
            if not isinstance(data, list):
                raise ValueError("Invalid model list")
            return [row for row in data if isinstance(row["id"], str) and row["id"].isprintable()]
        except httpx.HTTPError as e:
            raise ModelUnavailable(f"Cannot reach {self.url} ({type(e).__name__})") from None
        except (ValueError, TypeError, KeyError):
            raise ModelFatal("Expected a list of model IDs at /v1/models") from None
        finally:
            self._socket = None
            self._cancel_reason = None

    def _rows(self, told: dict) -> list[dict]:
        return told["data"]

    def models(self):
        return [row["id"] for row in self._model_records()]

    def _discover(self) -> _Capabilities:
        records = self._model_records()
        matches = [row for row in records if row["id"] == self.s.model]
        if not matches:
            raise ModelFatal(f"{self.s.model!r} was not listed by {self.url}/v1/models")
        if len(matches) > 1:
            raise ModelFatal("The configured model ID appears more than once at /v1/models")
        caps = _Capabilities.from_model(matches[0])
        if self.s.inference in ("openai", "openai-vision") and not self.s.engine_file:
            # A server-wide /props cannot identify a particular model on a router.
            report = context_report(matches[0], self.props() if len(records) == 1 else {})
            caps = replace(caps, loaded_context_tokens=report["loaded"])
        return caps

    def check(self, **_):
        capabilities = self._discover()
        capabilities.validate(self.s)
        self._capabilities = capabilities
        if self._answers:
            self._check_window()
        return self.stamp()

    def props(self) -> dict:
        """What llama-server's /props tells of itself; nothing from another engine."""
        try:
            answer = self.http.get(self.url + "/props", headers=self._headers(), timeout=10)
            told = answer.json() if answer.status_code == httpx.codes.OK else None
            return told if isinstance(told, dict) else {}
        except (httpx.HTTPError, ValueError):
            return {}
        finally:
            self._socket = None

    def window(self) -> int | None:
        """The loaded window as /props tells it, or None."""
        settings = self.props().get("default_generation_settings")
        return _positive_int(settings.get("n_ctx")) if isinstance(settings, dict) else None

    def listed_window(self) -> int | None:
        """The same as the list of its models tells it, or None."""
        rows = [row for row in self._model_records() if row["id"] == self.s.model]
        return _listed_window(rows[0]) if len(rows) == 1 else None

    def _build_chat_fields(self, *given):
        body = super()._build_chat_fields(*given)
        if self.found.get("effort") is False:
            body.pop("reasoning_effort", None)
        return body

    def _check_window(self) -> None:
        loaded = self.window()
        if loaded is not None and loaded < self.s.context_tokens:
            raise ModelFatal(
                f"The engine was started with a window of {loaded} tokens. This run needs"
                f" {self.s.context_tokens}."
            )

    @property
    def max_output_tokens(self) -> int | None:
        return self.s.max_output_tokens or self._capabilities.max_output_tokens

    def stamp(self):
        return {
            "engine": "External Chat Completions",
            "model": self.s.model,
            "reported_capabilities": asdict(self._capabilities),
            "settings": {
                "server_url": self.url,
                "configured_context": self.s.context_tokens,
                "max_output_tokens": self.max_output_tokens,
                "images": self.s.supports_images,
                "line_role": self.s.line_role,
                "keep_thinking": self.keeps_thinking,
                **self._sampler(),
                **({"found": self.found} if self.found else {}),
            },
        }

    def _sampler(self):
        if self._answers:
            return super()._sampler()
        return {
            "temperature": self.s.temperature,
            "top_p": self.s.top_p,
            "presence_penalty": self.s.presence_penalty,
        }

    def request_body(self, *, model, system, messages, tools, max_tokens, **options):
        if not self.s.supports_images and any(
            b["type"] == "image" for m in messages for b in m["content"]
        ):
            raise ModelFatal("This endpoint profile is text-only")
        output_limit = self.max_output_tokens
        if self._answers:
            body = super().request_body(
                model=model,
                system=system,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                **options,
            )
            if output_limit is not None:
                body["max_tokens"] = min(max_tokens, output_limit)
            return body
        body = {
            "model": model,
            "max_tokens": min(max_tokens, output_limit) if output_limit is not None else max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": to_openai_messages(
                system,
                messages,
                keep_thinking=False,
                line_role=self.s.line_role,
                defused=options.get("defused"),
            ),
            **self._sampler(),
        }
        if tools:
            body["tools"] = [as_openai(t) for t in tools]
        return body

    def create(self, **kwargs):
        try:
            return super().create(**kwargs)
        finally:
            self._socket = None
            self._cancel_reason = None

    def _own_fields(self, events):
        """The thinking put where the client reads it, wherever this engine writes it."""
        where = self.found.get("thinking")
        tags = _Tags(opened=where == "closing")
        for event in events:
            for choice in event.get("choices") or []:
                delta = choice.get("delta") or {}
                if where == "reasoning" and isinstance(delta.get("reasoning"), str):
                    delta.setdefault("reasoning_content", delta["reasoning"])
                elif where in ("tags", "closing") and (
                    delta.get("content") or choice.get("finish_reason")
                ):
                    last = bool(choice.get("finish_reason"))
                    thinking, said = tags.split(delta.get("content") or "", last=last)
                    choice["delta"] = delta | {"reasoning_content": thinking, "content": said}
            yield event

    def _chunks(self, response, heard):
        return super()._reply_events(response, heard)

    def _reply_events(self, response, heard):
        finish = None
        ids = {}
        try:
            for event in self._own_fields(self._chunks(response, heard)):
                if self._cancel_reason:
                    break
                choices = event.get("choices") or []
                if choices:
                    if len(choices) != 1 or choices[0].get("index", 0) != 0 or finish:
                        raise ModelUnavailable("Ambiguous streaming response")
                    _check_calls(choices[0].get("delta") or {}, ids)
                    finish = choices[0].get("finish_reason")
                yield event
        except (httpx.HTTPError, httpx.StreamError, ModelUnavailable):
            if not self._cancel_reason:
                raise ModelUnavailable(self.broken_stream) from None
        if self._cancel_reason:
            yield {DONE: True, "interruption": Verdict("hold", self._cancel_reason)}

    def _stream(self, body, watch, silence=None):
        reply = super()._stream(body, watch, silence)
        if not reply.stopped and reply.stop_reason != "max_tokens":
            has_calls = any(b["type"] == "tool_use" for b in reply.content)
            if has_calls != (reply.stop_reason == "tool_use"):
                raise ModelUnavailable("The local server did not finish a structured tool call")
        return reply



    def _asked(self, ask, *given, **named):
        if not self._answers:
            return None
        replying = self._socket
        try:
            return ask(*given, **named)
        except ModelUnavailable:
            return None
        finally:
            self._socket = replying

    def count_tokens(self, **given):
        return self._asked(super().count_tokens, **given)

    def count_text(self, text):
        return self._asked(super().count_text, text)

    def text_pieces(self, text):
        return self._asked(super().text_pieces, text)

    def rendered_prompt(self, **given):
        return self._asked(super().rendered_prompt, **given)

    def _end_thinking(self, completion_id):
        return bool(self._asked(super()._end_thinking, completion_id))

    @staticmethod
    def _raise_for(status, _body):

        detail = (
            "Check HARNESS_MODEL_API_KEY."
            if status in (401, 403)
            else "Check endpoint and model settings."
        )
        LocalModel._raise_for(status, detail)


def profile(
    url: str, model: str, context: int, vision: bool, *, max_output_tokens: int | None = None
) -> dict:
    """A minimal portable profile. Keep explicit reserves for results and the handover."""
    if context > context_limits.MAX_WINDOW:
        raise ValueError("Unsupported context size")
    if context < context_limits.MIN_WINDOW:
        raise ValueError(f"The generated profile needs at least {context_limits.MIN_WINDOW} tokens")
    return {
        "inference": "openai-vision" if vision else "openai",
        "server_url": origin(url) + "/v1",
        "model": model,
        "model_maker": "unspecified",
        "line_role": "events",
        **context_limits.limits(context, external=True),
        "auto_context": True,
        **({"max_output_tokens": max_output_tokens} if max_output_tokens is not None else {}),
    }


def probe(client: EndpointModel) -> None:
    """Only synthetic input. Never dispatch the answer."""
    reply = client.create(
        model=client.s.model,
        system=[{"type": "text", "text": "This is a connectivity check."}],
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Call connection_check once with value set to ready."}
                ],
            }
        ],
        tools=[
            {
                "name": "connection_check",
                "description": "Report readiness.",
                "input_schema": {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                },
            }
        ],
        max_tokens=1024,
    )
    calls = [part for part in reply.content if part["type"] == "tool_use"]
    if (
        len(calls) != 1
        or calls[0]["name"] != "connection_check"
        or calls[0]["input"] != {"value": "ready"}
        or reply.stop_reason != "tool_use"
    ):
        raise ModelFatal("The server responded but the structured tool call was not confirmed.")


def _write_profile(client: EndpointModel, args: argparse.Namespace) -> None:
    capabilities = client._discover()
    context = args.context if args.context is not None else capabilities.loaded_context_tokens
    if context is None:
        raise ValueError("Specify --context using the server's loaded window size")
    output_limit = args.max_output_tokens
    if output_limit is None:
        output_limit = capabilities.max_output_tokens
    values = profile(args.url, args.model, context, args.vision, max_output_tokens=output_limit)
    settings = replace(client.s, **values)
    validate(settings)
    capabilities.validate(settings)
    if args.probe:

        client.s = settings
        probe(client)
        sys.stdout.write("# Streaming tool check passed\n")
    sys.stdout.write(
        "# Endpoint metadata from /v1/models " + json.dumps(asdict(capabilities)) + "\n"
    )


    automatic = context_limits.limits(context, external=True)
    for key, value in values.items():
        if key in automatic and key != "context_tokens":
            continue
        sys.stdout.write(f"{key} = {json.dumps(value, ensure_ascii=False)}\n")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "When present, the selected /v1/models entry can report loaded_context_length or "
            "max_model_len, max_output_tokens and a capabilities object with boolean "
            "tool_streaming, vision, reasoning_preservation and token_counting flags. The "
            "generic client reports reasoning preservation and token counting without using "
            "those extensions."
        ),
    )
    parser.add_argument("--url", required=True, help="Example: http://127.0.0.1:1234/v1")
    parser.add_argument("--model", help="Exact model ID. Omit to list available models.")
    parser.add_argument(
        "--context", type=int, help="Required if the server omits its loaded context"
    )
    parser.add_argument("--max-output-tokens", type=int, help="Limit the tokens in one reply")
    parser.add_argument(
        "--vision", action="store_true", help="Allow sending screenshots to a vision model"
    )
    parser.add_argument("--probe", action="store_true", help="Send a synthetic streaming tool test")
    args = parser.parse_args(argv)
    if not args.model and (
        args.probe or args.context is not None or args.max_output_tokens is not None or args.vision
    ):
        parser.error("Specify --model or use --url alone to list models")
    try:
        client = EndpointModel(
            Settings(
                Path("."),
                Path("."),
                inference="openai",
                server_url=args.url,
                model=args.model or "list",
            )
        )
        with client.http:
            if not args.model:
                sys.stdout.write("\n".join(client.models()) + "\n")
                return
            _write_profile(client, args)
    except (ValueError, ModelFatal, ModelUnavailable) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
