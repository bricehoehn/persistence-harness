"""Single pending tool call for a trusted local viewer and one harness.

The launcher provisions a fresh private directory outside all runs and a shared
random activation key per viewer session. Never export either to the browser,
model, or checkpoint. Only the authenticated operator route may call decide().
A new ask always has a new nonce, including after a worker restart.
"""

import hmac
import json
import os
import re
import secrets
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from .control import file_lock
from .fixture_targets import direct
from .life_folder import LIFE_FILE
from .naming import canonical

INPUT_LIMIT = 64 * 1024
_TIMEOUT = 60
_RECORD_LIMIT = 2 * INPUT_LIMIT + 2048
_KEY_BYTES = 32
_INVALID = (OSError, ValueError, TypeError, RecursionError, OverflowError)


@dataclass(frozen=True)
class Pending:
    """Display inputs_json verbatim as text, without parsing or shortening it."""

    request_id: str
    run_id: str
    context: int
    call_id: str
    tool: str
    inputs_json: str = field(repr=False)
    expires_at: float


def _regular(path: Path) -> bool:
    try:
        present = direct(path, optional=True)
    except RuntimeError as exc:
        raise ValueError from exc
    if present and not path.is_file():
        raise ValueError
    return present


def _identifier(value: str) -> bool:
    return type(value) is str and bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value))


def _json_size(value: object) -> int:
    """Bound the tree before encoding. Reject values JSON would silently coerce."""
    if type(value) is str:
        if len(value) > INPUT_LIMIT:
            raise ValueError
        return len(value.encode()) + 2
    if type(value) is dict:
        if not all(type(k) is str for k in value):
            raise ValueError
        children = (v for item in value.items() for v in item)
    elif type(value) is list:
        children = iter(value)
    elif type(value) in (bool, int, float, type(None)):
        return len(json.dumps(value, allow_nan=False))
    else:
        raise ValueError
    size = 2
    for child in children:
        size += _json_size(child)
        if size > INPUT_LIMIT:
            raise ValueError
    return size


def _inputs(inputs: dict) -> str:
    if type(inputs) is not dict:
        raise ValueError
    _json_size(inputs)
    text = json.dumps(inputs, allow_nan=False, separators=(",", ":"))
    if len(text) > INPUT_LIMIT:
        raise ValueError
    return text


class ApprovalChannel:
    """Each process binds its own instance to the same trusted registration."""

    def __init__(self, directory: Path, run_id: str, activation: bytes):
        if (
            not directory.is_absolute()
            or directory.drive.startswith("\\")
            or not directory.name
            or not _identifier(run_id)
            or type(activation) is not bytes
            or len(activation) != _KEY_BYTES
        ):
            raise ValueError("Invalid approval registration.")
        direct(directory)
        if not directory.is_dir():
            raise ValueError("Approval storage must be a directory.")
        for folder in (directory, *directory.parents):
            if (folder / LIFE_FILE).exists() or (folder / "life.db").exists():
                raise ValueError("Approval storage must be outside all runs.")
        self._folder = directory.stat()
        self._path = directory / "approval"
        self._lock = directory / "approval.lock"
        self._run = run_id
        self._key = activation

    @contextmanager
    def _locked(self):
        _regular(self._lock)
        if not os.path.samestat(self._folder, self._path.parent.stat()):
            raise ValueError
        with file_lock(self._lock, 0.08) as held:
            if not held:
                raise OSError
            yield

    def _sign(self, data: bytes) -> bytes:
        return hmac.digest(self._key, data, "sha256")

    def _publish(self, data: bytes) -> None:
        tmp = self._path.with_name(f".approval-{secrets.token_hex(16)}")
        stream = tmp.open("xb")
        try:
            with stream:
                stream.write(self._sign(data) + data)
            tmp.replace(self._path)
        finally:
            tmp.unlink(missing_ok=True)

    def _read(self) -> tuple[Pending, bytes] | None:


        if not _regular(self._path):
            return None
        with self._path.open("rb") as stream:
            tag = stream.read(_KEY_BYTES)
            data = stream.read(_RECORD_LIMIT + 1)
        if len(data) > _RECORD_LIMIT or not hmac.compare_digest(tag, self._sign(data)):
            raise ValueError
        body = data[1:]
        deadline, _, *fields = json.loads(body)
        pending = Pending(self._sign(b"?" + body).hex(), *fields)
        if pending.run_id != self._run:
            raise ValueError
        if time.monotonic() >= deadline or time.time() >= pending.expires_at:
            self._path.unlink()
            return None
        return pending, data

    def pending(self) -> Pending | None:
        with suppress(*_INVALID), self._locked():
            record = self._read()
            if record and record[1].startswith(b"?"):
                return record[0]
        return None

    def decide(self, request_id: str, allow: bool) -> bool:
        """True means this response was recorded, never that a tool ran."""
        if type(request_id) is not str or type(allow) is not bool:
            return False
        with suppress(*_INVALID), self._locked():
            record = self._read()
            if record and record[0].request_id == request_id and record[1].startswith(b"?"):
                self._publish((b"Y" if allow else b"N") + record[1][1:])
                return True
        return False

    def _wait(self, body: bytes, stopping: Callable[[], bool]) -> bool:
        try:
            while not stopping():
                with self._locked():
                    record = self._read()
                    if not record or record[1][1:] != body:
                        return False
                    if not record[1].startswith(b"?"):
                        break
                time.sleep(0.2)
            else:
                return False
        finally:
            with self._locked():
                last = self._read()
                if last and last[1][1:] == body:
                    self._path.unlink()
        return record == last and record[1].startswith(b"Y")

    def ask(
        self,
        context: int,
        call_id: str,
        tool: str,
        inputs: dict,
        stopping: Callable[[], bool],
    ) -> bool:
        """Ask for the validated handler inputs. Recheck stop at dispatch."""
        if (
            type(context) is not int
            or not 0 < context < 2**53
            or not _identifier(call_id)
            or not _identifier(tool)
            or stopping()
        ):
            return False
        try:
            text = _inputs(inputs)
            end = time.time() + _TIMEOUT
            deadline = time.monotonic() + _TIMEOUT
            body = json.dumps(
                [
                    deadline,
                    secrets.token_hex(16),
                    self._run,
                    context,
                    call_id,
                    canonical(tool),
                    text,
                    end,
                ]
            ).encode()
            with self._locked():
                if self._read():
                    return False
                self._publish(b"?" + body)
            return (
                self._wait(body, stopping)
                and _inputs(inputs) == text
                and not stopping()
                and time.monotonic() < deadline
                and time.time() < end
            )
        except _INVALID:
            return False
