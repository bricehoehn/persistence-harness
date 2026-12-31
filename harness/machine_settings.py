"""Direct owner edits to the settings of a run that may change: the requested VM resources of one
enrolled run before its first start, and what is free after it (change_begun).

The host keeps the run directory private (including inherited permissions),
excludes independent writers and supplies any known defaults. No allocation measurements,
power operations or machine access from client-provided paths.
"""

import contextlib
import hmac
import json
import os
import re
import secrets
import tomllib
from collections.abc import Callable
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import KW_ONLY, asdict, dataclass, field, replace

from . import context_resize, model_swap, power, run_disks, startguard
from .config import LONGEST_PAUSE
from .context_size import SizeError
from .control import held_retry
from .fixture_targets import direct
from .life_folder import (
    LIFE_FILE,
    LifeBusy,
    LifeLock,
    _check_locked_settings,
    target_settings,
)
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


def _with_pause(raw, seconds):
    """The same settings with another longest pause, where one is named at the top."""
    text = raw.decode("utf8")
    expected = {**tomllib.loads(text), LONGEST_PAUSE: seconds}
    line = re.compile(rf"(?m)^{LONGEST_PAUSE}(\s*=\s*)[0-9_]+(?=\s*(?:#|$))")
    edited, found = line.subn(rf"{LONGEST_PAUSE}\g<1>{seconds}", text)
    _check(found == 1 and tomllib.loads(edited) == expected)
    return edited.encode()


def _with_together(raw, on):
    """The same settings of one of two with the other choice how they share the engine."""
    text = raw.decode("utf8")
    line = re.compile(r"(?m)^together(\s*=\s*)(?:true|false)(?=\s*(?:#|$))")
    edited, found = line.subn(rf"together\g<1>{str(on).lower()}", text)
    _check(found == 1 and tomllib.loads(edited) == {**tomllib.loads(text), "together": on})
    return edited.encode()


def change_begun(life, *, record, machine=None, **wanted):
    """What the owner may change of a run after its first start: the longest pause at any time (a
    run that works takes it over with its next context, turnover), and the processors and memory of
    its `machine` (its folder) only while the run is stopped, as the size of its `context` too
    (`listed`: context_resize.prepared), and another `model` (model_swap.Wanted), and whether it
    answers `together` with the other one of its pair. `record`: as in MachineSettings.
    MachineSettingsConflict: it works, or is being started. SizeError: no such context. Nothing was
    changed then."""
    change_all([(life, record, machine)], **wanted)


def change_all(lives, **wanted):
    """The same for several runs, all or none: (its folder, record, machine) of each. Everything
    that can be refused is refused before the first file is replaced, and what fails after that
    puts the settings of all of them back, and what their archives say of the change with them."""
    with contextlib.ExitStack() as held:
        machines = set()
        changes = [_ready(held, machines, *one, **wanted) for one in lives]
        done = []
        try:
            for change in changes:
                done.append(change)
                change()
        except Exception:
            for change in reversed(done):
                with suppress(Exception):
                    change(back=True)
            raise MachineSettingsError("The settings of this run could not be changed.") from None


def _ready(
    held,
    machines,
    life,
    record,
    machine,
    *,
    pause=None,
    size=None,
    context=None,
    listed=None,
    model=None,
    together=None,
):
    """Thought through, with what it needs `held` (each of the `machines` once), and made when it is
    called."""
    path = life / LIFE_FILE
    stopped = (size, context, model, together) != (None, None, None, None)
    if size is not None:
        _validate(size)
    if stopped:
        try:
            held.enter_context(LifeLock(life / "data" / "harness.lock", wait=0))
        except LifeBusy:
            raise MachineSettingsConflict("This run is working. Stop it first.") from None
    if machine is not None and stopped:
        vm = power.VmPaths.at(machine)
        if machine not in machines:
            if not held.enter_context(power.machine_transition(vm, seconds=1.0)):
                raise MachineSettingsConflict("A start is under way. Try again in a moment.")
            machines.add(machine)
        if why := run_disks.in_use(vm, life):
            raise MachineSettingsConflict(why)
    try:
        identity, raw = _read(path)
        wanted = raw if pause is None else _with_pause(raw, pause)
        wanted = wanted if size is None else _rewrite(wanted, size)
        wanted = wanted if together is None else _with_together(wanted, together)
        change = context and context_resize.prepared(life, wanted, context, listed)
        change = model_swap.prepared(life, wanted, model) if model else change
        wanted = change.raw if change else wanted
    except SizeError:
        raise
    except Exception:
        raise MachineSettingsError("The settings of this run could not be changed.") from None

    kept = None

    def make(back=False):
        nonlocal kept
        if wanted == raw:
            return
        old, new = (wanted, raw) if back else (raw, wanted)
        if not back or _read(path)[1] != raw:
            with _stage(path, new) as (temp, _), record(new):
                _check(_read(path)[1] == old and (back or _read(path)[0] == identity))
                if change and not back:
                    kept = change.kept()
                    change.note()
                held_retry(lambda: temp.replace(path))
        if back and kept is not None:
            change.put_back(kept)

    return make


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
