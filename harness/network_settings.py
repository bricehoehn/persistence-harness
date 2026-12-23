"""The owner's network choices for one prepared run, before its first start.

What can be chosen: the seven rate caps of the way out (egress_proxy.Caps), each at or
below the value the host's config.ps1 allows. The internet as a whole is switched off and on at
any time by internet_switch.py. Nothing else is enforceable for one run today:
  - more blocked ranges (--block): supervise.py passes none, and the stop's exact recognition
    of the proxy (power._serving_proxy) would no longer match;
  - allowed or blocked sites and ports: the proxy has no such rule.
The isolation (restrict=on, one loopback forward, refused private ranges and this PC's own
addresses) is no choice at all. No key here can name it.

The record is a small file in the run's own folder, outside what the machine can reach. It holds
every cap, so a start has nothing to fill in. `for_start` is the one reader for the first start.
Every later start and a resume read what that start locked, through `from_entry`.
"""

import hashlib
import json
import secrets
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .describe import _unique_fields, proxy_caps
from .fixture_targets import direct
from .machine_assignment import AssignmentUnavailable, _local
from .machine_settings import (
    MachineSettings,
    MachineSettingsConflict,
    MachineSettingsError,
    MachineSettingsPublished,
    _check,
    _fresh,
    _locked,
    _read,
    _stage,
)
from .run_library import _identity

NETWORK_FILE = "network.json"
ENTRY = "network_caps"


START_READS_THIS = False
_VERSION = 1
_MAX_RECORD = 4096
_MIN_GB = 0.001


@dataclass(frozen=True)
class NetworkView:
    """`chosen` None means the host's own caps. `host` holds those, also the highest allowed."""

    revision: str
    chosen: dict | None
    host: dict
    record: str
    reason: str | None
    used_by_start: bool = START_READS_THIS

    @property
    def editable(self):
        return self.reason is None


def _allowed(values, host):
    """The host's caps with a complete set of choices in their place, never above them."""
    limits = asdict(host)
    _check(type(values) is dict and values.keys() == limits.keys())
    caps = replace(host, **values)
    _check(all(values[name] <= limits[name] for name in limits))

    gb = caps.gb_out_per_day
    _check(gb >= _MIN_GB and gb == round(gb, 3))
    return caps


def _bound(life: Path, machine: Path) -> str:
    """These two exact folders. A copied or replaced one is another run or machine."""
    route = [(str(p), _identity(p, directory=True)) for p in (life, machine)]
    return hashlib.sha256(repr(route).encode()).hexdigest()


def _parse(raw, bound, host):
    _check(len(raw) <= _MAX_RECORD)
    record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    _check(type(record) is dict and record.keys() == {"version", "bound", "nonce", "caps"})
    _check(type(record["version"]) is int and record["version"] == _VERSION)
    _check(record["bound"] == bound)
    return None if record["caps"] is None else _allowed(record["caps"], host)


def _raw(life):
    path = life / NETWORK_FILE
    return _read(path)[1] if direct(path, optional=True) else None


def _revision(assignment_id, raw):
    return hashlib.sha256(repr((assignment_id, raw)).encode()).hexdigest()


def for_start(life: Path, machine: Path, host, *, assignment_id: str, revision: str):
    """The caps chosen for this run's first proxy, or None: the host's own, config.ps1.

    `host` is what config.ps1 allows, `revision` the view the owner started from. A record
    changed or deleted since then, damaged, foreign or no longer allowed refuses the start.
    """
    try:
        raw = _raw(life)
        _check(type(revision) is str and revision == _revision(assignment_id, raw))
        return None if raw is None else _parse(raw, _bound(life, machine), host)
    except Exception:
        raise MachineSettingsError("The saved network settings could not be verified.") from None


def entry(caps) -> dict:
    """What the start record and the settings lock add. Nothing without a choice.

    The lock compares exact key sets: a key for every run would refuse each run locked before.
    """
    return {} if caps is None else {ENTRY: asdict(caps)}


def from_entry(values: dict, host):
    """The locked choice, for a later start and a resume. None when none was locked."""
    try:
        return _allowed(values[ENTRY], host) if ENTRY in values else None
    except Exception:
        raise MachineSettingsError("The locked network settings could not be verified.") from None


class NetworkSettings:
    """Uses the registered run, its stop proof and its publication guard. No power operation.

    The revision comes from the saved record, so it holds across devices and restarts.
    """

    def __init__(self, run: MachineSettings):
        self._run = run
        self._target = run.target
        self._path = run.target.life / NETWORK_FILE

    def _verified(self, authorize):
        _check(authorize())
        _check(self._run.registry.verify(self._run.assignment_id, self._target))

    def _current(self):
        _local(self._target.life)
        raw = _raw(self._target.life)
        return _revision(self._run.assignment_id, raw), raw

    def _host(self):
        return proxy_caps(self._target.scripts)[0]

    def _saved(self, raw, host):
        if raw is None:
            return "none", None
        try:
            caps = _parse(raw, _bound(self._target.life, self._target.machine), host)
        except (ValueError, TypeError, OverflowError, RecursionError):
            return "unusable", None
        return "saved", caps and asdict(caps)

    def _reason(self):
        if reason := _locked(self._target.life):
            return reason
        try:
            with self._run._reserve():
                _fresh(self._target.life)
        except AssignmentUnavailable:
            return "stop_unverified"
        except Exception:
            return "incompatible_setup"
        return None

    def view(self, *, authorize) -> NetworkView:
        try:
            self._verified(authorize)
            revision, raw = self._current()
            host = self._host()
            record, chosen = self._saved(raw, host)
            view = NetworkView(revision, chosen, asdict(host), record, self._reason())
            self._verified(authorize)
            _check(self._current()[0] == revision)
            return view
        except Exception:
            raise MachineSettingsError("Network settings unavailable.") from None

    def apply(self, revision: str, caps: dict | None, *, authorize) -> NetworkView:
        """Save a complete set of caps, or None for the host's own. Replaces an unusable record."""
        published = False
        try:
            _check(authorize())
            if _locked(self._target.life):
                raise MachineSettingsConflict
            with self._run._reserve() as confirmed:
                current, _ = self._current()
                if type(revision) is not str or revision != current or _locked(self._target.life):
                    raise MachineSettingsConflict
                host = self._host()
                chosen = None if caps is None else asdict(_allowed(caps, host))
                settings = _fresh(self._target.life)
                raw = self._encode(chosen)
                with _stage(self._path, raw) as (temp, identity):
                    with self._run.publication():
                        _check(_fresh(self._target.life) == settings)
                        _check(_read(temp) == (identity, raw))
                        _check(self._current()[0] == current)
                        _check(confirmed())
                        _check(authorize())
                        temp.replace(self._path)
                        published = True
                    _check(published)
                    _check(_read(self._path) == (identity, raw))
                    result, _ = self._current()
            return NetworkView(result, chosen, asdict(host), "saved", None)
        except Exception as error:
            if published:
                raise MachineSettingsPublished(
                    "Network settings were written. Verification failed."
                ) from None
            if isinstance(error, MachineSettingsConflict):
                raise MachineSettingsConflict("Network settings are locked or changed.") from None
            raise MachineSettingsError("Network settings could not be changed.") from None

    def _encode(self, chosen):
        record = {
            "version": _VERSION,
            "bound": _bound(self._target.life, self._target.machine),
            "nonce": secrets.token_hex(16),
            "caps": chosen,
        }
        return json.dumps(record, allow_nan=False).encode()
