"""The owner's switch "Internet" of a run with a computer of its own. Owner side only: the model is
never told of it. With it off, its computer has no connection, and that is all it sees.

    <run>\\data\\control\\internet.json   the run's own choice and when it was switched. None: on
    <machine>\\internet.json             what the proxy obeys (vm\\egress_proxy.py Switch)
    <machine>\\logs\\egress\\internet-state.json   what the proxy that runs does, by which switching

The run's choice is written first, the machine's switch after it, both under one lock. The machine
has one switch for all its runs: it is set from the run's choice at each start (`carry`), and
switching a run that the machine is not working for changes only that run's choice. Where that is
not known, off is written and on is not. A look (`state`) can carry out an off that was left
undone, and never opens. A choice that cannot be read is carried as off.

"Off" is said only when the proxy that runs has answered with this very switching, or when none
runs. Anything else is "switching" for SETTLE_SECONDS and then "not confirmed", which counts as on.
"""

import json
import os
import secrets
import time
from collections.abc import Callable, Iterable
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from vm.egress_proxy import SWITCH_ANSWER, SWITCH_FILE, read_switch
from vm.stopcount import read_start

from . import power, run_disks
from .control import file_lock, held_retry


RECORD = "internet.json"
LOCK = "internet.lock"
LOCK_SECONDS = 5.0
SETTLE_SECONDS = 10.0
ANSWER_SECONDS = 3.0
KEPT = 200
_NEVER = "0" * 32
_MAX_BYTES = 64 * 1024

_NOT_SAVED = "The internet of this run could not be switched ({}). Nothing was changed. Try again."
_UNREADABLE = (
    "Whether the internet of this run is on or off could not be read. Its computer gets no "
    "connection at its next start until you choose again."
)
_FROM_NEXT = "The internet is off. It stays off when the run starts."
_STARTED_OFF = "The internet of this run is switched off."
_OFF = "The internet is off. Its computer has no connection until you switch it on."
_ON_WITHOUT = (
    "The internet is switched on, but the computer of this run has no connection now. If it stays "
    "so, stop the run with its computer and start it again."
)
_WAITS = "Switching the internet {}."
_BACK_ON = "Its internet is on, as it was in the backup."
_BACK_OFF = "Its internet is switched off, as it was in the backup."
_BACK_NOT_KNOWN = (
    "Its internet is switched off, because the backup does not say how it was. Switch it on when "
    "you want it."
)
UNCONFIRMED_OFF = (
    "It is not confirmed that the internet is off, so take it as still on. To be sure, stop the "
    "run with its computer. After the next start the switch holds."
)
_UNCONFIRMED_ON = (
    "It is not confirmed that the internet is on again. If it stays so, stop the run with its "
    "computer and start it again."
)


class SwitchError(Exception):
    """Nothing was changed. The words are for the owner."""


@dataclass(frozen=True)
class Choice:
    """What the owner chose for a run. `changes`: [moment, on], the oldest first."""

    on: bool = True
    id: str = _NEVER
    changes: tuple = ()


@dataclass(frozen=True)
class State:
    state: str
    on: bool
    since: float | None
    carried: bool
    words: str

    def as_dict(self) -> dict:
        return asdict(self)





def choice_file(run: Path) -> Path:
    return run / "data" / "control" / RECORD


def unfinished(path: Path) -> Path:
    """What a write that was broken off leaves beside the file."""
    return path.with_name(path.name + ".new")


def wanted(run: Path) -> Choice:
    """ValueError when there is a choice that cannot be read."""
    try:
        with choice_file(run).open("rb") as file:
            raw = file.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return Choice()
    except OSError as error:
        raise ValueError from error
    return _read(raw)


def stands(run: Path) -> bool:
    """Where the switch stands, as the run's next start takes it: a choice that cannot be read is
    off."""
    try:
        return wanted(run).on
    except ValueError:
        return False


def stands_of(runs: Iterable[Path]) -> bool:
    """Where the switch stands for a run and for those it was made in place of, the oldest first.
    One that cannot be read is off."""
    try:
        return _newest(runs).on
    except ValueError:
        return False


def _newest(runs: Iterable[Path]) -> Choice:
    """The newest choice of these runs. Not by the time that stands beside each switching, which is
    that of a clock that can be wrong: a run that was made in place of another one begins with its
    switchings (`follow`), so whoever knows the last one of the other is the newer. Where neither
    does, both were switched since, and off counts."""
    newest = Choice()
    for choice in map(wanted, runs):
        knows = not newest.changes or newest.changes[-1] in choice.changes
        known = not choice.changes or choice.changes[-1] in newest.changes
        if knows or not known and newest.on:
            newest = choice
    return newest


def take_over(run: Path, before: Iterable[Path], machine: Path) -> None:
    """The newest choice of `run` and of those it was made in place of becomes its own, and from
    then on it knows all of theirs, so only what is switched after this counts beside it. No
    switching comes in between. SwitchError: nothing was changed."""
    with _locked(machine):
        _take_over(run, tuple(before))


def _take_over(run: Path, before: tuple[Path, ...]) -> None:
    try:
        newest = _newest((*before, run))
        lasts = [choice.changes[-1] for choice in map(wanted, before) if choice.changes]
    except ValueError:
        if stands(run):
            remember(run, False)
        return
    unknown = tuple(dict.fromkeys(last for last in lasts if last not in newest.changes))

    whole = replace(newest, changes=(*unknown, *newest.changes)[-KEPT:])
    if whole != wanted(run):
        _write(choice_file(run), asdict(whole))


def follow(run: Path, old: Path) -> None:
    """A run just made in place of `old`, which has a computer too, goes on with its switchings. A
    choice of `old` that cannot be read leaves the new one as it was made."""
    with suppress(ValueError):
        choice = wanted(old)
        if choice.changes:
            _write(choice_file(run), asdict(choice))


def _read(raw: bytes) -> Choice:
    said = json.loads(raw) if len(raw) <= _MAX_BYTES else None
    if not isinstance(said, dict) or said.keys() != {"on", "id", "changes"}:
        raise ValueError
    changes = said["changes"]
    if not isinstance(changes, list) or not all(map(_change, changes)):
        raise ValueError
    read_switch(json.dumps({"on": said["on"], "id": said["id"], "run": ""}).encode())
    return Choice(said["on"], said["id"], tuple(map(tuple, changes)))


def _change(row) -> bool:
    return isinstance(row, list) and [type(x) for x in row] == [float, bool]


def remember(run: Path, on: bool, now: Callable[[], float] = time.time) -> Choice:
    """The choice into the run's folder. For a new run whose folder is just being made; a run that
    may have started is switched by `switch`."""
    try:
        changes = wanted(run).changes
    except ValueError:
        changes = ()
    choice = Choice(on, secrets.token_hex(16), (*changes, (float(now()), on))[-KEPT:])
    _write(choice_file(run), asdict(choice))
    return choice


def kept(run: Path) -> bytes | None:
    """The choice as a backup holds it. None: it cannot be read."""
    try:
        return json.dumps(asdict(wanted(run))).encode()
    except ValueError:
        return None


def brought_back(run: Path, raw: bytes | None) -> str:
    """For a run just made from a backup, whose copy of the choice is `raw`: off unless that says
    on. What the owner is told."""
    try:
        choice = _read(raw) if raw is not None else None
    except ValueError:
        choice = None
    if choice and choice.on:
        return _BACK_ON
    remember(run, False)
    return _BACK_OFF if choice else _BACK_NOT_KNOWN


def _write(path: Path, said: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = unfinished(path)
    with new.open("w", encoding="ascii") as file:
        json.dump(said, file)
        file.flush()
        os.fsync(file.fileno())
    held_retry(lambda: os.replace(new, path))





@contextmanager
def _locked(machine: Path):
    with file_lock(machine / LOCK, LOCK_SECONDS) as held:
        if not held:
            raise SwitchError(_NOT_SAVED.format("another change is under way"))
        yield


def _machine_switch(machine: Path) -> dict | None:
    """None: there is none that can be read, and the proxy is closed."""
    try:
        return read_switch((machine / SWITCH_FILE).read_bytes())
    except (OSError, ValueError):
        return None


def _carry(machine: Path, run: Path, *, looking: bool = False) -> Choice | None:
    """`looking`: only a look, which writes off and never on."""
    try:
        choice = wanted(run)
    except ValueError:
        choice = None
    record = {
        "on": choice is not None and choice.on,
        "id": choice.id if choice else secrets.token_hex(16),
        "run": run_disks.id_of(run) or "",
    }
    if _machine_switch(machine) != record and not (looking and record["on"]):
        _write(machine / SWITCH_FILE, record)
    return choice


def carry(machine: Path, run: Path) -> str:
    """Before the machine starts for this run: its choice becomes the machine's switch. What the
    owner is to be told, or "". SwitchError: the machine must not start."""
    try:
        with _locked(machine):
            choice = _carry(machine, run)
    except (OSError, run_disks.DiskError) as error:
        raise SwitchError(
            f"The switch of the internet could not be set for this run ({error}), so nothing was "
            "started."
        ) from None
    if choice is None:
        return _UNREADABLE
    return "" if choice.on else _STARTED_OFF


def _is_this_runs(machine: Path, run: Path) -> bool | None:
    """Whether the machine works for this run: by the disk in it, or, where all runs have one disk, by
    the record of its last start. None: that is not known."""
    try:
        if run_disks.separate(machine):
            own = run_disks.owner(machine)
            return own is not None and os.path.samefile(own, run)
        own = read_start(machine / "run").get("life_folder")
        return os.path.samefile(own, run) if own else None
    except (OSError, ValueError, run_disks.DiskError):
        return None


def _remember_all(run: Path, before: tuple[Path, ...], on: bool) -> None:
    """One and the same switching for a run and for those it was made in place of. On is written for
    the run last, and nowhere if it cannot be written everywhere. Off needs only the run itself: it
    counts beside an older one that says on."""
    now, was = time.time(), []
    if not on:
        remember(run, False, now=lambda: now)
        for one in before:
            with suppress(OSError):
                remember(one, False, now=lambda: now)
        return
    try:
        for one in (*before, run):
            was.append((one, kept(one)))
            remember(one, True, now=lambda: now)
    except OSError:
        try:
            for one, raw in was[:-1]:
                _write(choice_file(one), json.loads(raw)) if raw else remember(one, False)
        except OSError:
            remember(run, False)
        raise


def switch(
    run: Path,
    machine: Path,
    on: bool,
    *,
    before: Iterable[Path] = (),
    wait: float = ANSWER_SECONDS,
) -> State:
    """Switch it, whatever the run does now, and say how it stands. `before`: those it was made in
    place of, which are switched with it."""
    carried = False
    with _locked(machine):
        try:
            _remember_all(run, tuple(before), on)
        except OSError as error:
            raise SwitchError(_NOT_SAVED.format(type(error).__name__)) from None
        with suppress(OSError, run_disks.DiskError):
            ours = _is_this_runs(machine, run)
            if ours or (ours is None and not on):
                _carry(machine, run)
            carried = True
    end = time.monotonic() + wait
    while (found := state(run, machine)).state == "switching" and time.monotonic() < end:
        time.sleep(0.1)
    if not carried and found.state == "switching":
        return replace(found, state="not confirmed", words=_unconfirmed(on))
    return found





def _answer(machine: Path, proxy: dict) -> dict | None:
    """What this very proxy says it does now."""
    said = power.read_record(machine / "logs" / "egress" / SWITCH_ANSWER)
    if not said or (said["pid"], said.get("created")) != (proxy["pid"], proxy.get("created")):
        return None
    return said


def _proxy(vm: power.VmPaths) -> dict | None:
    """The recorded proxy, while it runs."""
    record = power.read_record(vm.run / "proxy.pid")
    ours = power.identified(record) and power.is_ours(
        record["pid"], record["created"], [vm.python_exe]
    )
    return record if ours else None


def _no_way_out(vm: power.VmPaths) -> bool:
    """Whether it is certain that no proxy of this machine runs, recorded or not."""
    from . import stopfacts

    return stopfacts.internet(vm, thorough=False).value == "cut"


def switched_off(vm: power.VmPaths) -> bool:
    """Whether the proxy that runs has answered that it refuses everything because the owner
    switched the internet off. False whenever that is not certain."""
    chosen, proxy = _machine_switch(vm.root), _proxy(vm)
    said = _answer(vm.root, proxy) if proxy else None
    return bool(
        chosen
        and said
        and not chosen["on"]
        and said.get("on") is False
        and said.get("id") == chosen["id"]
    )


def state(run: Path, machine: Path, now: Callable[[], float] = time.time) -> State:
    """How the internet of this run stands. An off that did not reach the machine is mended here."""
    try:
        choice = wanted(run)
    except ValueError:
        return State("not confirmed", True, None, False, _UNREADABLE)
    since = choice.changes[-1][0] if choice.changes else None
    vm = power.VmPaths.at(machine)
    ours, proxy = _is_this_runs(machine, run), _proxy(vm)
    if ours is False or (proxy is None and _no_way_out(vm)):


        runs = ours is not False and not vm.mark.exists() and power.qemu_pid(vm) is not None
        if choice.on:
            state, words = ("not confirmed", _ON_WITHOUT) if runs else ("on", "")
            return State(state, True, since, False, words)
        return State("off", False, since, False, _OFF if runs else _FROM_NEXT)
    said = _answer(machine, proxy) if proxy else None
    if said and (said.get("on"), said.get("id")) == (choice.on, choice.id):
        return State(_said(choice.on), choice.on, since, True, "" if choice.on else _OFF)
    carried = _machine_switch(machine)
    if ours and (carried is None or carried["id"] != choice.id):
        with suppress(OSError, SwitchError, run_disks.DiskError), _locked(machine):
            if _is_this_runs(machine, run):
                _carry(machine, run, looking=True)
    if since is not None and 0 <= now() - since < SETTLE_SECONDS:
        return State("switching", choice.on, since, True, _WAITS.format(_said(choice.on)))
    if choice.on and choice.id == _NEVER and said is None:

        return State("on", True, None, True, "")
    return State("not confirmed", choice.on, since, True, _unconfirmed(choice.on))


def _unconfirmed(on: bool) -> str:
    return _UNCONFIRMED_ON if on else UNCONFIRMED_OFF


def _said(on: bool) -> str:
    return "on" if on else "off"
