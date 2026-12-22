"""How the loop is stopped: by itself (`HarnessStopped`, with ALERT.txt), by
hand while it waits (`StopRequested`), or by the model, with the model's
`terminate_execution_permanently` tool (`EndedByHim`)."""
from __future__ import annotations


class HarnessStopped(Exception):
    pass


class EndedByHim(Exception):
    """The model called `terminate_execution_permanently`. Recorded first (store key
    `ended_by_him`); the harness then stops cleanly and for good: nothing starts it again until the owner runs
    `owner … start-again`."""


class StopRequested(Exception):
    """Stopping was asked for by hand (Ctrl+C) and the loop was waiting. Raised
    from the wait, which every step is built to survive like a crash."""
