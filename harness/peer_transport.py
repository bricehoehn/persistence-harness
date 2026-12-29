"""How sealed messages get from one harness to the other: a small set of calls, so that another
carrier can take the place of the relay later. Whatever carries them only ever gets sealed bytes.

`Transport` says what a carrier must do. `RelayTransport` does it with the relay of relay/relay.py.
Every call may raise `Unreachable` (try again later) or `Closed` (this connection is over there).
Neither ever holds the address or a token in its words.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

LARGEST_ANSWER = 4 * 1024 * 1024
ANSWER_SECONDS = 60.0
SECONDS = 15.0

# (peer_link.py says beside some of these what the owner can change)
NO_ANSWER = "The relay cannot be reached."
TOO_LATE = "The relay did not answer in time."
NOT_TRUSTED = "The relay's certificate was not accepted, so nothing was sent."
NO_KEY = "The relay did not take the access key."
FULL = "The relay is full."
NO_RELAY = (
    "What answers at the relay's address is not a relay.",
    "What answers at this address is not the relay.",
)


class Unreachable(Exception):
    """Not now. The words are for the owner."""


class Closed(Exception):
    """Not any more. The words are for the owner."""


@dataclass(frozen=True)
class Parcel:
    """One sealed message as the carrier gives it. `key`: what `taken` wants back."""

    key: int
    body: bytes
    age: float


@dataclass(frozen=True)
class Look:
    parcels: tuple[Parcel, ...]
    joined: bool = True
    left: bool = False
    seen: float | None = None


class Transport(Protocol):
    def put(self, body: bytes) -> None:
        """Keep it for the other side. The same bytes again are kept once."""

    def look(self, wait: float = 0.0) -> Look:
        """What waits for this side; it stays there until `taken`."""

    def taken(self, keys: Sequence[int]) -> None: ...

    def leave(self) -> None:
        """This side never comes back."""

    def close(self) -> None: ...


class RelayTransport:
    """`url` as cloud.address gives it: https to anywhere, plain http only to a private number."""

    def __init__(self, url: str, room: str = "", token: str = "", *, client=None):
        import httpx

        from .cloud import address

        self._httpx = httpx
        self._at, self._room, self._token = address(url), room, token
        self.http = client or httpx.Client(
            trust_env=False,
            follow_redirects=False,
            timeout=SECONDS,
            verify=httpx.create_ssl_context(trust_env=False),
            limits=httpx.Limits(max_connections=2),
        )

    def close(self) -> None:
        self.http.close()

    def _ask(
        self, method: str, path: str, *, token: str = "", said=None, body=None, wait=0.0
    ) -> dict:
        """One request. The whole answer is bounded in size and time, whatever the relay sends."""
        given = {"content": body} if body is not None else {} if said is None else {"json": said}
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        end = time.monotonic() + ANSWER_SECONDS + wait
        try:
            with self.http.stream(
                method, self._at + path, headers=headers, timeout=SECONDS + wait, **given
            ) as answer:
                raw = b""
                for part in answer.iter_bytes(64 * 1024):
                    raw += part
                    if len(raw) > LARGEST_ANSWER or time.monotonic() > end:
                        raise Unreachable("The relay's answer could not be used.")
                status = answer.status_code
        except (self._httpx.HTTPError, self._httpx.InvalidURL, OSError, RuntimeError) as e:
            raise Unreachable(_why(e)) from None
        try:
            got = json.loads(raw)
        except (ValueError, RecursionError):
            got = None
        if type(got) is not dict:
            raise Unreachable(NO_RELAY[0])
        if status == 200:
            return got
        words = _WORDS.get(status, f"The relay answered with an error ({status}).")
        raise (Closed if status in (403, 410) else Unreachable)(words)

    def check(self) -> None:
        said = self._ask("GET", "/health")
        if said.get("relay") != "persistence-harness-relay":
            raise Unreachable(NO_RELAY[1])
        if 1 not in (said.get("versions") or []):
            raise Unreachable("The relay is of another version. Update it or this program.")

    def make_room(self, key: str, side: str, join: str, life: float) -> dict:
        got = self._ask(
            "POST", "/v1/rooms", token=key, said={"side": side, "join": join, "expires_in": life}
        )
        return got

    def join(self, join: str, side: str, hello: bytes) -> dict:
        body = base64.b64encode(hello).decode()
        return self._ask(
            "POST", f"/v1/rooms/{self._room}/join", said={"join": join, "side": side, "hello": body}
        )

    def put(self, body: bytes) -> None:
        self._ask("POST", f"/v1/rooms/{self._room}/messages", token=self._token, body=body)

    def look(self, wait: float = 0.0) -> Look:
        path = f"/v1/rooms/{self._room}/messages?wait={int(wait)}"
        got = self._ask("GET", path, token=self._token, wait=wait)
        try:
            parcels = tuple(
                Parcel(int(m["id"]), base64.b64decode(m["body"], validate=True), float(m["age"]))
                for m in got["messages"]
            )
            other = got["other"]
            seen = other.get("seen")
            return Look(
                parcels,
                other["joined"] is True,
                other["left"] is True,
                float(seen) if type(seen) in (int, float) else None,
            )
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            raise Unreachable("The relay's answer could not be used.") from None

    def taken(self, keys: Sequence[int]) -> None:
        self._ask(
            "POST", f"/v1/rooms/{self._room}/ack", token=self._token, said={"ids": list(keys)}
        )

    def leave(self) -> None:
        self._ask("POST", f"/v1/rooms/{self._room}/leave", token=self._token, said={})


_WORDS = {
    401: NO_KEY,
    403: "The relay does not know this connection any more.",
    404: NO_RELAY[0],
    409: "The other side has not joined yet.",
    410: "The invitation or the connection is not valid at the relay any more.",
    413: "The message is too large for the relay.",
    429: "The relay asks to wait a minute after too many wrong tries.",
    507: FULL,
}


def _why(error: Exception) -> str:
    text = str(error).lower()
    if "certificate" in text or "ssl" in text or "tls" in text:
        return NOT_TRUSTED
    if "timed out" in text or "timeout" in type(error).__name__.lower():
        return TOO_LATE
    return NO_ANSWER
