"""Read-only reports for the owner's Details pages, made from what a run already recorded.
Nothing here writes, contacts an engine or machine, or is shown to the model."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

LARGEST_PAGE = 200


def checked_page(before: int | None, limit: int) -> None:
    """A cursor or size a caller made up must not become an unlimited read (SQL LIMIT -1)."""
    if type(limit) is not int or not 1 <= limit <= LARGEST_PAGE:
        raise ValueError(f"A page holds 1 to {LARGEST_PAGE} rows.")
    if before is not None:
        checked_position(before)


def checked_position(number: int, unknown: str = "Unknown position.") -> None:
    """A row number a caller gave, one the database can hold and count on from."""
    if type(number) is not int or not 0 < number < 2**63 - 1:
        raise ValueError(unknown)


def missing_tables(db: sqlite3.Connection, wanted: Iterable[str]) -> list[str]:
    """Which of these tables an older or damaged archive does not have."""
    rows = db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    return sorted(set(wanted) - {row[0] for row in rows})


@contextmanager
def snapshot(db: sqlite3.Connection) -> Iterator[None]:
    """One consistent view for a report made of several queries, released at its end. A caller's
    own open transaction is one already, and stays open and as it was."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN")
    try:
        yield
    finally:
        db.rollback()
