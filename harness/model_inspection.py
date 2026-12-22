"""Advisory metadata for a host-approved choice. Never run an engine or request a completion."""

import json
from threading import Event, Timer

import httpx

from . import endpoint
from .config import OUR_TEMPLATE, Settings
from .model import ModelFatal, ModelUnavailable
from .run_library import _identity

_MAX_BYTES = 256 * 1024
_TIMEOUT = 3
_MAX_SAFE_INTEGER = 2**53 - 1


def result(status: str, caps: endpoint._Capabilities | None = None) -> dict:
    """Only endpoint reports can populate the three observations. Missing means unknown."""
    loaded = caps.loaded_context_tokens if caps else None
    return {
        "status": status,
        "loaded_context_tokens": loaded if loaded and loaded <= _MAX_SAFE_INTEGER else None,
        "tool_streaming": caps.tool_streaming if caps else None,
        "vision": caps.vision if caps else None,
    }


def files(s: Settings) -> dict:
    """Presence alone cannot establish compatibility or executable identity."""
    if s.chat_template_file != OUR_TEMPLATE:
        raise ValueError
    for path in (s.server_program, s.model_file, s.vision_file, s.lora_file, s.chat_template_file):
        if path is not None:
            _identity(path)
            if not path.stat().st_size:
                raise ValueError
    return result("files_present")


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _records(client):

    headers = {"Accept-Encoding": "identity"}
    with client.http.stream(
        "GET", client.url + "/v1/models", headers=headers, timeout=_TIMEOUT
    ) as response:
        if (
            response.status_code != httpx.codes.OK
            or response.headers.get("content-encoding", "identity") != "identity"
        ):
            raise ValueError
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > _MAX_BYTES:
                raise ValueError
            body.extend(chunk)
    rows = json.loads(body, object_pairs_hook=_unique)["data"]
    if not isinstance(rows, list) or any(type(row["id"]) is not str for row in rows):
        raise ValueError
    return rows


def _metadata(s: Settings):
    expired = Event()
    client = endpoint.EndpointModel(s, held=expired.is_set)

    def expire():

        expired.set()
        client.cancel()

    with client.http:
        deadline = Timer(_TIMEOUT, expire)
        deadline.start()
        try:
            rows = _records(client)
        finally:
            deadline.cancel()
            deadline.join()
    if expired.is_set():
        raise TimeoutError
    matches = [row for row in rows if row["id"] == s.model]
    return endpoint._Capabilities.from_model(matches[0]) if len(matches) == 1 else None


def external(s: Settings) -> dict:
    try:
        caps = _metadata(s)
    except (
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        KeyError,
        httpx.HTTPError,
        ModelUnavailable,
    ):
        return result("unavailable")
    if caps is None:
        return result("model_unconfirmed")
    try:
        caps.validate(s)
    except ModelFatal:
        return result("incompatible", caps)
    return result("reported", caps)
