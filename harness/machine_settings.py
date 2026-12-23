"""Direct owner edits to the requested VM resources of one enrolled run.

The host keeps the run directory private (including inherited permissions),
excludes independent writers and supplies any known defaults. No allocation measurements,
power operations or machine access from client-provided paths.
"""

import hmac
import json
import os
import re
import secrets
import tomllib
from collections.abc import Callable
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import KW_ONLY, asdict, dataclass, field, replace

from . import startguard
from .fixture_targets import direct
from .life_folder import LIFE_FILE, _check_locked_settings, target_settings
from .machine_assignment import AssignmentUnavailable, MachineRegistry, MachineTarget
from .machine_profile import MachineProfile
from .run import _check_start_settings
from .run_library import _identity

_MAX_BYTES = 2 * 1024 * 1024


class MachineSettingsError(Exception):
    """Authorization or verification failed."""


class MachineSettingsConflict(MachineSettingsError):
    """This revision can no longer be edited."""


class MachineSettingsPublished(MachineSettingsError):
    """Publication occurred but its final state could not be confirmed."""


@dataclass(frozen=True)
class MachineSettingsView:
    """Requested values only. None means use the host default, or unknown defaults."""

    revision: str
    profile: MachineProfile | None
    defaults: MachineProfile | None
    reason: str | None

    @property
    def editable(self):
        return self.reason is None


def _check(value):
    if value is not True:
        raise ValueError


def _validate(profile):
    if profile is not None:
        _check(type(profile) is MachineProfile)
        profile.validate()


def _entry(line, value):
    """Replace an assignment, or remove only its code when resetting."""
    code, marker, _ = line.partition("#")
    if value is None:
        return line.replace(code.strip(), "", 1) if marker else ""
    prefix = code[: code.index("=") + 1]
    return prefix + line[len(prefix) :].replace(code[len(prefix) :].strip(), value, 1)


def _rewrite(raw, profile):
    """Edit only bare inline entries or an explicit, two-integer table."""
    text = raw.decode("utf8")
    expected = tomllib.loads(text)
    prior = expected.pop("machine_profile", None)
    values = asdict(profile) if profile else {}
    inline = f"{{cpus = {profile.cpus}, memory_mb = {profile.memory_mb}}}" if profile else None
    lines = text.splitlines(keepends=True)
    entries = 0
    table = False
    for index, line in enumerate(lines):
        code = line.partition("#")[0].strip()
        if not code:
            continue
        if code.startswith("["):
            table = bool(re.fullmatch(r"\[\s*machine_profile\s*\]", code))
            if table:
                entries += 1
                if not profile:
                    lines[index] = _entry(line, None)
        elif re.fullmatch(r"machine_profile\s*=\s*\{[^{}]*\}", code):
            entries += 1
            lines[index] = _entry(line, inline)
        elif table:
            match = re.fullmatch(r"(cpus|memory_mb)\s*=\s*\+?[0-9][0-9_]*", code)
            _check(match is not None)
            lines[index] = _entry(line, str(values[match[1]]) if profile else None)
    _check(entries == int(prior is not None))
    if profile:
        expected["machine_profile"] = values
        if not prior:
            newline = "\r\n" if text.partition("\n")[0].endswith("\r") else "\n"
            lines.insert(0, f"machine_profile = {inline}{newline}")
    edited = "".join(lines)

    _check(
        json.dumps(tomllib.loads(edited), sort_keys=True) == json.dumps(expected, sort_keys=True)
    )
    output = edited.encode()
    _check(len(output) <= _MAX_BYTES)
    return output


def _read(path):
    identity = _identity(path)
    with path.open("rb") as source:
        raw = source.read(_MAX_BYTES + 1)
    _check(len(raw) <= _MAX_BYTES and identity == _identity(path))
    return identity, raw


@contextmanager
def _stage(path, raw):
    temp = path.with_name(f".machine-{secrets.token_hex(16)}.tmp")
    identity = None
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            identity = _identity(temp)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        yield temp, identity
    finally:
        with suppress(OSError, ValueError, RuntimeError):
            if identity and _identity(temp, optional=True) == identity:
                temp.unlink()


def _locked(life):
    data = life / "data"
    if direct(data / "life.db", optional=True):
        return "archive_present"
    if direct(data / startguard.START_MARK, optional=True) or direct(
        data / "control/window-id", optional=True
    ):
        return "startup_recorded"
    return None


def _fresh(life):
    _check(_locked(life) is None)
    startguard._require_new(life / "data", missing=True)
    settings = target_settings(life, for_start=True)
    _check_start_settings(settings)
    _check(settings.world == "vm" and settings.lock_settings is True)
    _check(not settings.harness_account_problem())
    return settings


@dataclass(eq=False, frozen=True, repr=False)
class MachineSettings:
    """Keep one service instance per bound owner session. Reset with profile=None.

    publication() must hold the same guard used to revoke this owner's access
    until the replacement finishes. Keep this separate from emergency stops.
    record(raw) is entered inside that guard, around the replacement by exactly these bytes:
    whoever registered the run by its settings renews that there, or refuses before anything
    is written.
    """

    registry: MachineRegistry
    assignment_id: str
    target: MachineTarget
    _: KW_ONLY
    stopped: Callable
    publication: Callable
    defaults: MachineProfile | None = None
    record: Callable = lambda _raw: nullcontext()
    _nonce: bytes = field(init=False, default_factory=lambda: secrets.token_bytes(32))

    def __post_init__(self):
        try:
            _check(callable(self.publication))
            _validate(self.defaults)
            _check(self.registry.verify(self.assignment_id, self.target))
        except Exception:
            raise MachineSettingsError("Machine assignment unavailable.") from None

    @property
    def _path(self):
        return self.target.life / LIFE_FILE

    def _reserve(self):
        return self.registry.reserve(self.assignment_id, self.target, stopped=self.stopped)

    def _current(self):
        identity, raw = _read(self._path)
        stamp = repr((identity, self._path.stat().st_mtime_ns)).encode()
        revision = hmac.digest(self._nonce, stamp + raw, "sha256").hex()
        return revision, raw

    def view(self, *, authorize) -> MachineSettingsView:
        try:
            _check(authorize())
            _check(self.registry.verify(self.assignment_id, self.target))
            revision, raw = self._current()
            value = tomllib.loads(raw.decode()).get("machine_profile")
            profile = None if value is None else MachineProfile.from_table(value)
            reason = _locked(self.target.life)
            if not reason:
                reason = self._eligibility(raw)
            _check(authorize())
            _check(self.registry.verify(self.assignment_id, self.target))
            _check(self._current()[0] == revision)
            return MachineSettingsView(revision, profile, self.defaults, reason)
        except Exception:
            raise MachineSettingsError("Machine settings unavailable.") from None

    def _eligibility(self, raw):
        try:
            with self._reserve():
                _fresh(self.target.life)
                _rewrite(raw, None)
        except AssignmentUnavailable:
            return "stop_unverified"
        except Exception:
            return "incompatible_setup"
        return None

    def apply(
        self, revision: str, profile: MachineProfile | None, *, authorize
    ) -> MachineSettingsView:
        published = False
        try:
            _check(authorize())
            _validate(profile)
            with self._reserve() as confirmed:
                _check(authorize())
                current, raw = self._current()
                if type(revision) is not str or current != revision or _locked(self.target.life):
                    raise MachineSettingsConflict
                settings = _fresh(self.target.life)
                _check_locked_settings(replace(settings, machine_profile=profile))
                candidate = _rewrite(raw, profile)
                with _stage(self._path, candidate) as (temp, identity):
                    with self.publication(), self.record(candidate):
                        _check(authorize())
                        _check(_fresh(self.target.life) == settings)
                        _check(_read(temp) == (identity, candidate))
                        _check(self._current()[0] == current)
                        _check(confirmed())
                        _check(authorize())
                        temp.replace(self._path)
                        published = True
                    _check(published)
                    _check(_read(self._path) == (identity, candidate))
                    result, _ = self._current()
            return MachineSettingsView(result, profile, self.defaults, None)
        except Exception as error:
            if published:
                raise MachineSettingsPublished(
                    "Settings were written. Verification failed."
                ) from None
            if isinstance(error, MachineSettingsConflict):
                raise MachineSettingsConflict("Machine settings are locked or changed.") from None
            raise MachineSettingsError("Machine settings could not be changed.") from None
