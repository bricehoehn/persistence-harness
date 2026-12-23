"""How long something lies in the trash, for the stores of runs, drafts and prompts alike.

The PC's clock can be wrong, and what is deleted is gone. So each store keeps the latest time it
has seen, and nothing goes into its trash with an earlier one. And what is due is deleted only when
two looks, at least a day apart by the clock, both found it so: a clock that is far ahead for a
moment deletes nothing."""

import sqlite3

DAY = 86400.0
TRASH_SECONDS = 7 * DAY


def stamped(db: sqlite3.Connection, now: float) -> float:
    """`now`, or the latest time this store has seen if that is later."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY CHECK(id=1), seen REAL NOT NULL)"
    )
    db.execute(
        "INSERT INTO clock VALUES (1,?) ON CONFLICT(id) DO UPDATE SET seen=max(seen,excluded.seen)",
        (now,),
    )
    return db.execute("SELECT seen FROM clock").fetchone()[0]


def looked(now: float, since: float | None, found: float | None) -> tuple[bool, float | None]:
    """(whether to delete it now, the time of the first look that found it due, to be kept)."""
    if since is None or now <= since + TRASH_SECONDS:
        return False, None
    if found is None or found > now:
        return False, now
    return now >= found + DAY, found


def overdue(db: sqlite3.Connection, table: str, key: str, now: float) -> list[str]:
    """One look at a store whose `table` has the columns trashed_at and found_due: the `key` of
    each row that is to be deleted now."""
    stamped(db, now)
    query = f"SELECT {key}, trashed_at, found_due FROM {table} WHERE trashed_at IS NOT NULL"
    gone = []
    for one, since, found in db.execute(query).fetchall():
        delete, found = looked(now, since, found)
        db.execute(f"UPDATE {table} SET found_due=? WHERE {key}=?", (found, one))
        gone += [one] * delete
    return gone
