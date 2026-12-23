"""What restarts by itself today, its limits, and what holds it back now. Facts only.

Every number comes from the code that uses it. There is nothing to choose or to press here:
a run the owner or an emergency stop ended is started again only by the owner's own start.
"""

from pathlib import Path

from . import outages, own_engine, supervise
from .config import Settings
from .control import Control
from .life_folder import end_mark, refused_because_ended
from .owner_automation import archive_answers

FIRST_MODEL_WAIT, LONGEST_MODEL_WAIT = 60, 900

NEVER_AFTER = {
    "stopped": "a stop by the owner",
    "emergency": "an emergency stop",
    "stop_unconfirmed": "a stop that could not be confirmed",
    "ended": "the end of the run by the model itself",
    "halted": "a stop by the harness itself, until the owner has looked",
    "setup": "a start refused because of its setup",
}
UNREADABLE = "unreadable"


def automatic(s: Settings) -> list[dict]:
    model = {
        "what": "model",
        "when": "The model does not answer or does not start.",
        "first_wait_seconds": FIRST_MODEL_WAIT,
        "longest_wait_seconds": LONGEST_MODEL_WAIT,
        "alert_after_failures": s.model_alert_after_failures,
        "then": "It keeps trying. The endpoint is not the harness's own and is never restarted.",
    }
    if not s.external_inference or own_engine.starts(s):
        model["restarted_after_failures"] = outages.HUNG_AFTER_FAILURES
        model["then"] = (
            "It keeps trying. A server that runs but fails this often in a row is restarted at "
            "once, without a wait. If the same request then fails as often again, its context is "
            "ended. Several contexts in a row ended this way stop the run."
        )
    return [
        {
            "what": "harness",
            "when": "The harness ends unexpectedly.",
            "first_wait_seconds": supervise.FIRST_WAIT,
            "longest_wait_seconds": supervise.LONGEST_WAIT,
            "first_wait_again_after_seconds": supervise.STEADY_SECONDS,
            "most_per_hour": s.restarts_per_hour,
            "then": "It gives up and alerts the owner.",
        },
        model,
        {
            "what": "machine",
            "when": "The model's machine or files do not answer.",
            "wait_seconds": s.poll_seconds,
            "alert_after_seconds": s.unreachable_alert_seconds,
            "then": "It keeps waiting. The machine is not restarted.",
        },
    ]


def held_back(s: Settings, life: Path) -> list[str]:
    """Which of NEVER_AFTER, by its records, applies to this run now. A control record that cannot
    be read counts as a stop, as it does for the harness. An archive that cannot be read is told
    as UNREADABLE: the harness's own look takes it for one with no mark, so it holds nothing."""
    control = Control(s.control_dir)
    looks = {
        "stopped": control.stop_request,
        "emergency": control.emergency,
        "stop_unconfirmed": lambda: control.stop_uncounted() or control.generation() is None,
    }
    if not s.db_path.exists() or archive_answers(s.db_path):
        looks["ended"] = lambda: refused_because_ended(s, life)
        looks["halted"] = lambda: supervise.stopped_by_harness(s)
    else:
        looks[UNREADABLE] = lambda: True
        looks["ended"] = lambda: end_mark(s)
    return [key for key, look in looks.items() if _says(look)]


def _says(look) -> bool:
    try:
        return bool(look())
    except Exception:
        return True


def facts(s: Settings, life: Path) -> dict:
    return {
        "automatic": automatic(s),
        "never_after": list(NEVER_AFTER.values()),
        "held_back_by": held_back(s, life),
    }
