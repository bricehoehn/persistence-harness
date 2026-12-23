"""What a command of the model's is told when the web proxy refused it for one of its limits. A
program gives only the number 403 of a refused https connection, so the words come from the proxy's
own records (vm/egress_proxy.py): which limit, and from when it goes on. web_fetch and web_search
ask the proxy itself (world/web.py, _refusal). Only in runs whose description has no list of these
limits (naming.unsaid)."""

from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Iterator
from pathlib import Path

from vm.egress_proxy import CUT_BYTES, REFUSAL_LOG_SECONDS

from .contacts import CAPS, _at, _host_day, egress_dir, of_run, run_tag
from .naming import unsaid

READ = 64 * 2**10

EARLIER = REFUSAL_LOG_SECONDS + 5
REFUSED = "the proxy refused a connection: {why}"
CLOSED = "the proxy closed a connection: the limit on data sent out in 24 hours was reached"


def _latest(path: Path) -> Iterator[dict]:
    """The records at the end of a file, the newest first."""
    try:
        with path.open("rb") as f:
            whole = f.seek(0, os.SEEK_END) <= READ
            f.seek(0 if whole else -READ, os.SEEK_SET if whole else os.SEEK_END)
            lines = f.read().split(b"\n")
    except OSError:
        return
    for line in reversed(lines if whole else lines[1:]):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def met(s, since: float, output: str) -> str | None:
    """The limit that a command begun at `since` (the PC's clock) came to, in one phrase."""
    folder = egress_dir(s) if unsaid(s) else None
    if folder is None:
        return None
    tag, begun = run_tag(s), math.floor(since)
    earliest = begun - EARLIER if "403" in output else begun
    days = sorted({_host_day(since), _host_day(time.time())}, reverse=True)

    def records(prefix: str, first: float) -> Iterator[dict]:
        for day in days:
            for r in _latest(folder / f"{prefix}-{day}.jsonl"):
                if (at := _at(r)) is not None and at < first:
                    return
                if at is not None and of_run(r, tag):
                    yield r

    for r in records("refused", earliest):
        if r.get("event") == "refused" and r.get("category") in CAPS:
            why = str(r.get("reason", "")).removeprefix("not carried: ")
            return REFUSED.format(why=why.replace("; ", ", and ", 1))
    if any(r.get("cut") == CUT_BYTES for r in records("egress", begun)):
        return CLOSED
    return None
