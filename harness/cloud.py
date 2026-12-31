"""A connection to a model of a provider, or to a server on another PC. What is known of one stands
in one file that never changes,

    <data>\\storage\\cloud\\<sha256 of its content>.json
        asks    the provider, the address, the form of its requests, the model's id, the context
                size, whether pictures are sent, the longest reply
        prices  as agreed when it was set up (cloud_prices.py), null where none is known
        found   what the test of it found. The client reads only this, no names.

A run names it by cloud_connection. Beside it lies its key, <the same name>.key, readable by this
Windows account on this PC alone. It is in no run, so in no backup, checkpoint or copy either. What
was spent and the daily limit of each key are in money.db beside them (cloud_money.py)."""

import contextlib
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from functools import cached_property
from ipaddress import IPv6Address, ip_address, ip_network
from pathlib import Path
from urllib.parse import urlsplit

from . import cloud_prices, context_limits, place
from .config import Settings
from .windows_secret import protect, unprotect

FOLDER = Path("storage") / "cloud"
SALT = "accounts.salt"
FORMS = ("chat", "messages", "responses")
PLAN = "chatgpt"
CLAUDE_CODE = "claude-code"
LARGEST = 64 * 1024
LAST_PORT = 65535
LONGEST_KEY = 4096



LONGEST_REPLY = 16_000

SILENCE_SECONDS = 600.0

TAKES = ("temperature", "top_p", "presence_penalty")
THINKING = ("reasoning", "tags", "closing")
FOUND = {
    "takes": list,
    "thinking": str,
    "back": str,
    "effort": str,
    "adaptive": bool,
    "program": str,
    "most_output": int,
}
_ASKS = {
    "provider": str,
    "url": str,
    "form": str,
    "model": str,
    "context": int,
    "vision": bool,
    "longest_reply": int,
}


_AT_HOME = [
    ip_network(net)
    for net in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1", "fc00::/7")
]
_NAME = re.compile(
    r"(?=.{1,253}\Z)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
)
_URL = re.compile(
    r"(https?)://(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::([0-9]{1,5}))?((?:/[\w.~-]+)*)/?", re.A
)


class ConnectionProblem(ValueError):
    """The connection cannot be used. The text is for the owner."""


def _number(host: str):
    try:
        return ip_address(host.strip("[]"))
    except ValueError:
        return None


def address(url: object) -> str:
    """The address as it is used: https to anywhere, plain http only to a private number."""
    match = _URL.fullmatch(url[:1].lower() + url[1:]) if type(url) is str else None
    if match is None:
        raise ConnectionProblem(
            "Give the whole address, for example https://api.example.com/v1, in small letters and"
            " without a name, a password, a question mark or a # in it."
        )
    scheme, host, port, path = match.groups()
    number = _number(host)
    if port and not 1 <= int(port) <= LAST_PORT:
        raise ConnectionProblem(f"The port goes from 1 to {LAST_PORT}.")
    if any(part in (".", "..") for part in path.split("/")):
        raise ConnectionProblem('The address may not hold "." or ".." as a part of its path.')
    if isinstance(number, IPv6Address) != host.startswith("["):
        raise ConnectionProblem("This is not an address.")
    if scheme == "http" and not any(number in net for net in _AT_HOME if number):
        raise ConnectionProblem(
            "Without encryption (http) only an address in your own network can be used, given as a"
            " number such as http://192.168.1.20:8080/v1. For any other use https."
        )
    if number is None and (not _NAME.fullmatch(host) or host.rpartition(".")[2].isdigit()):
        raise ConnectionProblem("This is not an address.")
    return f"{scheme}://{host}{f':{int(port)}' if port else ''}{path}"


def encrypted(url: str) -> bool:
    return urlsplit(address(url)).scheme == "https"


@dataclass(frozen=True)
class Connection:
    asks: dict
    prices: dict | None = None
    found: dict = field(default_factory=dict)

    def text(self) -> str:
        data = {"version": 1, "asks": self.asks, "prices": self.prices, "found": self.found}
        return json.dumps(data, sort_keys=True, indent=1) + "\n"

    @cached_property
    def digest(self) -> str:
        return hashlib.sha256(self.text().encode()).hexdigest()


def is_plan(connection: Connection) -> bool:
    """Used by a plan, not paid by the reply. In the place of its key is the name of an account, or
    nothing where the user signed in inside Claude Code."""
    return connection.asks["provider"] in (PLAN, CLAUDE_CODE)


def make(asks: dict, prices: dict | None = None, found: dict | None = None) -> Connection:
    """Everything checked that can be without asking anyone. ConnectionProblem in plain words."""
    asks = {"vision": False, "longest_reply": LONGEST_REPLY} | asks
    asks["url"] = address(asks.get("url"))
    try:
        return _checked({"version": 1, "asks": asks, "prices": prices, "found": found or {}})
    except (ValueError, TypeError, AttributeError):
        raise ConnectionProblem(
            "Something in this connection is missing or not possible."
        ) from None


def _checked(data: object) -> Connection:
    """A file as it was written here. ValueError for anything else."""
    if not isinstance(data, dict) or set(data) != {"version", "asks", "prices", "found"}:
        raise ValueError
    asks, prices, found = data["asks"], data["prices"], data["found"]
    if data["version"] != 1 or {name: type(value) for name, value in asks.items()} != _ASKS:
        raise ValueError
    if address(asks["url"]) != asks["url"] or asks["form"] not in FORMS:
        raise ValueError
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", asks["provider"]):
        raise ValueError
    if not asks["model"].strip() or not asks["model"].isprintable():
        raise ValueError
    if not context_limits.MIN_WINDOW <= asks["context"] <= context_limits.MAX_WINDOW:
        raise ValueError
    if not 1 <= asks["longest_reply"] <= asks["context"]:
        raise ValueError
    if prices is not None and prices != cloud_prices.checked(prices):
        raise ValueError
    if any(type(value) is not FOUND.get(name) for name, value in found.items()):
        raise ValueError
    if not set(found.get("takes", [])) <= set(TAKES):
        raise ValueError
    if found.get("thinking", THINKING[0]) not in THINKING:
        raise ValueError
    if found.get("back", "") not in ("", "reasoning_content") or found.get("most_output", 1) < 1:
        raise ValueError
    if not re.fullmatch("[a-z]{0,16}", found.get("effort", "")):
        raise ValueError
    return Connection(asks, prices, found)





def home() -> Path:
    """This PC's folder for them: beside the place file, never inside a run."""
    return (place.HERE.folder or place.NOWHERE) / FOLDER


def read(folder: Path, digest: str) -> Connection:
    """The file whose content has this hash. ConnectionProblem otherwise."""
    try:
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError
        with (folder / f"{digest}.json").open("rb") as file:
            raw = file.read(LARGEST + 1)
        if len(raw) > LARGEST or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError
        return _checked(json.loads(raw))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        raise ConnectionProblem(
            "The connection to this run's model was not set up on this PC, or its description was"
            " changed. Add the model here again, then make a new run with it."
        ) from None


def of(s: Settings) -> Connection:
    """The run's connection, only from this PC's own folder. The run may have a smaller context than
    the model was added with."""
    connection = read(home(), s.cloud_connection)
    asks = connection.asks
    told = (s.server_url, s.model, s.supports_images)
    if told != (asks["url"], asks["model"], asks["vision"]) or s.context_tokens > asks["context"]:
        raise ConnectionProblem("The run's settings are not those its connection was set up with.")
    return connection


def _replace(path: Path, data: bytes) -> None:
    new = path.with_name(f"{path.name}.{os.urandom(8).hex()}.new")
    try:
        new.write_bytes(data)
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


def write(folder: Path, connection: Connection, key: str) -> Path:
    """The connection's file and its key ("" for a server that asks for none). For one that is there
    already only the key is new: its runs take it up with their next request."""
    if key and (len(key) > LONGEST_KEY or not re.fullmatch(r"[!-~]+", key)):
        raise ConnectionProblem("This is not a key: it has spaces or special letters in it.")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{connection.digest}.json"
    raw = connection.text().encode()
    if not path.is_file() or path.read_bytes() != raw:
        _replace(path, raw)
    kept = json.dumps({"connection": connection.digest, "key": key}).encode()
    _replace(path.with_suffix(".key"), protect(kept))
    return path


def key_of(connection: Connection, folder: Path | None = None) -> str | None:
    """None when there is none that this account can read here."""
    try:
        path = (folder or home()) / f"{connection.digest}.key"
        kept = json.loads(unprotect(path.read_bytes()))
        return kept["key"] if kept["connection"] == connection.digest else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def key_mark(connection: Connection) -> str:
    """Another one each time a key is typed. It says nothing of the key."""
    try:
        return hashlib.sha256((home() / f"{connection.digest}.key").read_bytes()).hexdigest()
    except OSError:
        return ""


def _salt(folder: Path) -> bytes:
    """Made once. What another process put there meanwhile stays."""
    path = folder / SALT
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        new = path.with_name(f"{SALT}.{os.urandom(8).hex()}.new")
        try:
            new.write_bytes(protect(os.urandom(32)))
            with contextlib.suppress(FileExistsError):
                os.link(new, path)
        finally:
            new.unlink(missing_ok=True)
    return unprotect(path.read_bytes())


def account(connection: Connection, folder: Path, key: str | None = None) -> str | None:
    """A name for the key, the same for every connection that has it, for the record of money. A
    server without a key is one account by its address. None where the key cannot be read here."""
    key = key_of(connection, folder) if key is None else key
    if key is None:
        return None
    whose = key or f"at {urlsplit(connection.asks['url']).netloc}"
    try:
        return hmac.new(_salt(folder), whose.encode(), hashlib.sha256).hexdigest()
    except OSError:
        return None





def profile(connection: Connection) -> dict:
    """The settings of a run with it, as endpoint.profile gives them for a server on this PC."""
    asks = connection.asks
    return {
        "inference": "cloud-vision" if asks["vision"] else "cloud",
        "cloud_connection": connection.digest,
        "server_url": asks["url"],
        "model": asks["model"],
        "model_maker": "unspecified",
        "line_role": "events",
        **context_limits.limits(asks["context"], external=True),
        "auto_context": True,
        "max_output_tokens": asks["longest_reply"],
        "chunk_timeout_seconds": SILENCE_SECONDS,
        "history_as_sent": True,
        "contexts_unsaid": True,
    }


def sampling(s: Settings) -> set[str]:
    """Which of the values that a run can choose this model takes."""
    try:
        takes = read(home(), s.cloud_connection).found.get("takes", [])
    except ConnectionProblem:
        return set()
    return {"temperature", "top_p"} & set(takes)


def validate(s: Settings) -> None:
    """At a start only. A key that is missing is no reason to refuse it: the run then waits."""
    check(s)
    if not s.history_as_sent or not s.contexts_unsaid:
        raise ValueError("A run with a cloud model needs history_as_sent and contexts_unsaid.")


def check(s: Settings) -> None:
    """What an entry of the list of models needs already."""
    of(s)
    context_limits.check(s, external=True)
