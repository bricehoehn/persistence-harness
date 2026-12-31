"""Advisory metadata for a host-approved choice. Never run an engine or request a completion."""

import json
from contextlib import contextmanager
from pathlib import Path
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


def _document(client, path):

    headers = {"Accept-Encoding": "identity"}
    with client.http.stream(
        "GET", client.url + path, headers=headers, timeout=_TIMEOUT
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
    return json.loads(body, object_pairs_hook=_unique)


def _records(client):
    rows = _document(client, "/v1/models")["data"]
    if not isinstance(rows, list) or any(type(row["id"]) is not str for row in rows):
        raise ValueError
    return rows


def context(values: dict) -> dict:
    """Read only the registered local server. Never disclose its paths, template or raw replies."""
    s = Settings(Path("data"), Path("world"))
    s.inference, s.server_url, s.model = "openai", values["server_url"], values["model"]
    unavailable = {"loaded": None, "trained": None}
    try:
        with _probe(s) as client:
            records = _records(client)
            found = [row for row in records if row["id"] == s.model]
            if len(found) != 1:
                return {**unavailable, "unconfirmed": True}
            props = {}
            if len(records) == 1:
                try:
                    data = _document(client, "/props")
                    if isinstance(data, dict):
                        props = data
                except (httpx.HTTPError, ValueError, TypeError, RuntimeError):
                    pass
            report = endpoint.context_report(found[0], props)
            return {key: size if size and size <= _MAX_SAFE_INTEGER else None
                    for key, size in report.items()}
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, httpx.HTTPError, ModelUnavailable):
        return unavailable


@contextmanager
def _probe(s: Settings):
    expired = Event()
    client = endpoint.EndpointModel(s, held=expired.is_set)

    def expire():

        expired.set()
        client.cancel()

    with client.http:
        deadline = Timer(_TIMEOUT, expire)
        deadline.start()
        try:
            yield client
        finally:
            deadline.cancel()
            deadline.join()
    if expired.is_set():
        raise TimeoutError


def _metadata(s: Settings):
    with _probe(s) as client:
        rows = _records(client)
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
