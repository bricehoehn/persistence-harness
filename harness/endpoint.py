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
            loaded_context_tokens=_positive_int(model.get("loaded_context_length")),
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
                f"below the configured {s.context_tokens} tokens"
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


class EndpointModel(LocalModel):
    """Reuse the guarded streaming client. Nothing here starts or stops an engine."""

    def __init__(self, settings, *, held=lambda: False, transport=None):
        validate(settings)
        self._held = held
        self._socket = None
        self._cancel_reason = None
        self._capabilities = _Capabilities()
        client = httpx.Client(
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            limits=httpx.Limits(max_keepalive_connections=0),
            event_hooks={"request": [self._track_request]},
        )
        super().__init__(settings, http=client, api_key=lambda: os.getenv("HARNESS_MODEL_API_KEY"))
        self.url = origin(settings.server_url)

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
            response = self.http.get(self.url + "/v1/models", headers=self._headers(), timeout=10)
            if response.status_code != httpx.codes.OK:
                self._raise_for(response.status_code, "")
            data = response.json()["data"]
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

    def models(self):
        return [row["id"] for row in self._model_records()]

    def _discover(self) -> _Capabilities:
        matches = [row for row in self._model_records() if row["id"] == self.s.model]
        if not matches:
            raise ModelFatal(f"{self.s.model!r} was not listed by {self.url}/v1/models")
        if len(matches) > 1:
            raise ModelFatal("The configured model ID appears more than once at /v1/models")
        return _Capabilities.from_model(matches[0])

    def check(self, **_):
        capabilities = self._discover()
        capabilities.validate(self.s)
        self._capabilities = capabilities
        return self.stamp()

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
                "keep_thinking": False,
                **self._sampler(),
            },
        }

    def _sampler(self):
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

    def _reply_events(self, response, heard):
        finish = None
        ids = {}
        try:
            for event in super()._reply_events(response, heard):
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
                raise ModelUnavailable("The local inference stream failed") from None
        if self._cancel_reason:
            yield {DONE: True, "interruption": Verdict("hold", self._cancel_reason)}

    def _stream(self, body, watch, silence=None):
        reply = super()._stream(body, watch, silence)
        if not reply.stopped and reply.stop_reason != "max_tokens":
            has_calls = any(b["type"] == "tool_use" for b in reply.content)
            if has_calls != (reply.stop_reason == "tool_use"):
                raise ModelUnavailable("The local server did not finish a structured tool call")
        return reply



    def count_tokens(self, **_):
        return None

    def count_text(self, _text):
        return None

    def text_pieces(self, _text):
        return None

    def rendered_prompt(self, **_):
        return None

    def _end_thinking(self, _completion_id):
        return False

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
        "line_role": "user",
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
            "When present, the selected /v1/models entry can report loaded_context_length, "
            "max_output_tokens and a capabilities object with boolean tool_streaming, vision, "
            "reasoning_preservation and token_counting flags. The generic client reports "
            "reasoning preservation and token counting without using those extensions."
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
