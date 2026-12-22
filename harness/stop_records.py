"""The harness's records of a stop in the model's archive, and how the owner's side reads them.

The model can read every record with `read`. Now (the owner's rule: after a stop the model
is told only how long; Settings.stop_reasons False) a record of a stop says only that the model
was stopped, and when the model continued and after how long, in the plain words of the line the model
is shown: STOPPED, CONTINUED. Its kind and the reason are in the record's meta
(`meta_for`), which nothing the model is shown includes; the window, `owner status`, stats and
health read them from there (`kind_of`). Records written before, and those of a life begun
with the reasons, keep their own words, and `kind_of` reads those too. Records already
written are never changed."""
from __future__ import annotations

import json
import re
from typing import Any, Optional


STOPPED = "stopped"
CONTINUED = "continued after {gap}"
CLEARED = "the stop was cleared"


PC, OUTAGE, MACHINE, FILES, CRASH, SELF = "pc", "outage", "machine", "files", "crash", "self"
BEGAN, ENDED, RESTARTED, CLEARED_PHASE = "began", "ended", "restarted", "cleared"



PC_HELD = "stopped: the computer is in use"
CANNOT_RUN = "you could not be run"
CAN_RUN_AGAIN = "you could be run again after {gap}"
MACHINE_DOWN = "the machine could not be reached"
FILES_DOWN = "the memory files could not be read"
MACHINE_BACK = "the machine could be reached again after {gap}"
FILES_BACK = "the memory files could be read again after {gap}"
PC_BACK = "continued after {gap}; the computer had been in use"
UNCLEAN_RESTART = "harness restarted after an unclean stop"
SELF_STOPPED = "stopped: {fact}"
CLEARED_WITH_REASON = "the stop was cleared; the reason had been: {fact}"
_OLD_EXACT = {PC_HELD: (PC, BEGAN), CANNOT_RUN: (OUTAGE, BEGAN), MACHINE_DOWN: (MACHINE, BEGAN),
              FILES_DOWN: (FILES, BEGAN), UNCLEAN_RESTART: (CRASH, RESTARTED),

              "the model server did not answer": (OUTAGE, BEGAN),
              "the model server could not be started": (OUTAGE, BEGAN)}
_OLD_PATTERNS = ((re.compile(r"continued after .+; the computer had been in use$"), PC, ENDED),
                 (re.compile(r"you could be run again after "), OUTAGE, ENDED),
                 (re.compile(r"the machine could be reached again after "), MACHINE, ENDED),
                 (re.compile(r"the memory files could be read again after "), FILES, ENDED),
                 (re.compile(r"the stop was cleared; the reason had been: "), SELF, CLEARED_PHASE),
                 (re.compile(r"stopped: "), SELF, BEGAN))


def meta_for(kind: str, phase: str, reason: str) -> dict:
    """The meta of a record of a stop: its kind and phase, and the reason in the words the
    owner's side shows."""
    return {"stop": kind, "phase": phase, "reason": reason}


def record(kind: str, phase: str, *, reasons: bool, with_reason: str, plain: str,
           reason: Optional[str] = None) -> tuple[str, dict]:
    """The text and meta of a record of a stop: `with_reason` where the life tells the
    reasons (Settings.stop_reasons), else `plain`; the reason (by default the words with
    it) always in the meta."""
    return (with_reason if reasons else plain,
            meta_for(kind, phase, reason if reason is not None else with_reason))


def kind_of(text: str, meta: Any = None) -> Optional[tuple[str, str]]:
    """(kind, phase) of a record of a stop, from its meta, or from its words where it was
    written with the reason in them; None for any other record."""
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = None
    if isinstance(meta, dict) and meta.get("stop"):
        return meta["stop"], meta.get("phase") or BEGAN
    if text in _OLD_EXACT:
        return _OLD_EXACT[text]
    for pattern, kind, phase in _OLD_PATTERNS:
        if pattern.match(text or ""):
            return kind, phase
    return None


def reason_of(text: str, meta: Any = None) -> str:
    """What the owner's side shows of a record of a stop: the words with the reason (the
    record's own where it has them)."""
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = None
    if isinstance(meta, dict) and meta.get("reason"):
        return str(meta["reason"])
    return text


def is_pc_hold(text: str, meta: Any = None) -> bool:
    """The loop's record that it stopped for the PC switch."""
    return kind_of(text, meta) == (PC, BEGAN)
