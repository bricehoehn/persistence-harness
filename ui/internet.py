"""The switch "Internet" of the open run, on its page (harness/internet_switch.py does it)."""

from __future__ import annotations

from harness import internet_switch
from harness.power import VmPaths

from .life import WindowError

ROUTE = "/api/internet"
_NONE = {"has": False, "state": "on", "on": True, "since": None, "carried": False, "words": ""}


def _places(life):
    vm = VmPaths.for_life(life.s) if life.mode.live else None
    return life.s.data_dir.parent, vm and vm.root


def read(life) -> dict:
    run, machine = _places(life)
    if machine is None:
        return _NONE
    return {"has": True, **internet_switch.state(run, machine).as_dict()}


def change(life, body: dict) -> dict:
    run, machine = _places(life)
    if machine is None:
        raise WindowError("This run has no computer of its own, so there is no internet to switch.")
    if body.keys() != {"on"} or type(body["on"]) is not bool:
        raise WindowError("The internet switch needs an explicit on or off choice.")
    try:
        found = internet_switch.switch(run, machine, body["on"])
    except internet_switch.SwitchError as error:
        raise WindowError(str(error)) from None
    return {"has": True, **found.as_dict()}
