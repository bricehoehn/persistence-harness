"""Usage of the model: every request is recorded in the life's `calls` table,
first as begun, then with the server's token counts, the time it took and the
stamp of what answered (model file, build, settings). A local model costs
nothing. For a cloud model cost_usd is what the reply cost; what counts is the PC's own record
(cloud_money), which also has the requests that were cut off. The cache-write columns are always 0.
Read by `stats` and the trial lives."""
from __future__ import annotations

from typing import Optional

from .store import Store
from .text import utc_day


class UsageLog:
    def __init__(self, store: Store):
        self.store = store
        self.db = store.db

    def begin(self, model: str, context_no: Optional[int] = None) -> int:
        """Record a request about to be sent. A crash before it is finished leaves
        it recorded as begun: a request that may have reached the model."""
        now = self.store.clock()
        day = utc_day(now)
        with self.store.tx():
            cur = self.db.execute(
                "INSERT INTO calls(ts, day, model, context_no, status, reserved_usd) "
                "VALUES(?,?,?,?, 'reserved', 0)", (now, day, model, context_no))
        return int(cur.lastrowid)

    def finish(self, call_id: int, usage: dict, *, seconds: Optional[float] = None,
               stamp_id: Optional[int] = None) -> None:
        """The reply came back: keep the server's numbers (`LocalModel` gives
        input_tokens, output_tokens, cached_tokens and tokens_per_second)."""
        self.db.execute(
            "UPDATE calls SET status='settled', cost_usd=?, input_tokens=?, cache_write_5m=0, "
            "cache_write_1h=0, cache_read=?, output_tokens=?, seconds=?, stamp_id=?, "
            "tokens_per_second=? WHERE id=?",
            (usage.get("cost_usd") or 0,
             int(usage.get("input_tokens") or 0), int(usage.get("cached_tokens") or 0),
             int(usage.get("output_tokens") or 0), seconds, stamp_id,
             usage.get("tokens_per_second"), call_id))

    def drop(self, call_id: int) -> None:
        """The request never reached the model (for example the server was down),
        or its reply was cut off and asked for again."""
        self.db.execute("DELETE FROM calls WHERE id=? AND status='reserved'", (call_id,))

    def recorded(self) -> int:
        """How many requests are recorded, finished or not."""
        return int(self.db.execute("SELECT COUNT(*) FROM calls").fetchone()[0])
