"""What the cloud models cost on this PC: one record for all runs, in storage\\cloud\\money.db. It
is outside the runs, so going back, copying or restoring one never gives a day's money back.

Every request is entered at its highest possible cost before it is sent, and settled with what the
provider reported. One that was cut off or never answered stays at that highest cost, marked as
estimated: it may be billed, and nobody tells how much. A day is the calendar day of this PC, also
when its clock was wrong for a while (cloud_day.py).

The daily limit counts for one key: all its connections, models, context sizes and runs together. It
is in dollars. Models without a known price have one in tokens beside it, for all of them together.
A model that is used by a plan (cloud.is_plan) has no price, and a limit in tokens only if the owner
wants one.
How long a reply of a connection may be is the owner's to set here too."""

import json
import math
import sqlite3
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import cloud, cloud_day, cloud_prices
from .cloud import Connection, ConnectionProblem
from .model import NeedsOwner

FILE = "money.db"

DAILY_DOLLARS = 5.0
GO_ON_AFTER_MIDNIGHT = True
LIMIT, PRICE = "limit", "price"
_NANO = 1_000_000_000
_PER_TOKEN = _NANO // 1_000_000
_WAIT_SECONDS = 10.0
_LARGEST = (1 << 63) - 1
_TABLES = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, day TEXT NOT NULL,
    account TEXT NOT NULL,      -- the key's name (cloud.account)
    connection TEXT NOT NULL, run TEXT NOT NULL,
    status TEXT NOT NULL,       -- entered (its outcome is not known) | settled | not billed
    estimated INTEGER NOT NULL, -- 1: at its highest possible cost
    unpriced INTEGER NOT NULL,  -- 1: no price was known, so its tokens count against their limit
    cost INTEGER NOT NULL, tokens INTEGER NOT NULL,
    input INTEGER, cached INTEGER, output INTEGER);
CREATE INDEX IF NOT EXISTS requests_day ON requests(account, day);
CREATE TABLE IF NOT EXISTS accounts (  -- the key that each connection had last
    connection TEXT PRIMARY KEY, account TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replies (connection TEXT PRIMARY KEY, longest INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS limits (
    account TEXT PRIMARY KEY, dollars REAL NOT NULL, tokens INTEGER,
    after_midnight INTEGER NOT NULL, changed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS prices (
    url TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, prices TEXT,
    changed INTEGER NOT NULL, PRIMARY KEY (url, provider, model));
""" + cloud_day.TABLES


@dataclass(frozen=True)
class Limits:
    dollars: float = DAILY_DOLLARS
    tokens: int | None = None
    after_midnight: bool = GO_ON_AFTER_MIDNIGHT


@dataclass(frozen=True)
class Entry:
    id: int
    longest_reply: int
    prices: dict | None
    dollars: float | None = None


def _rate(prices: dict, size: int) -> dict:
    long = prices.get("long")
    return long if long and size > long["over"] else prices


def cost(prices: dict, given: int, output: int, cached: int = 0, written: int | None = None) -> int:
    """In billionths of a dollar. Where the provider does not say how much was kept for reading
    again (`written`), all that was new is taken at the higher of the two prices."""
    rate = _rate(prices, given)
    new = max(0, given - cached)
    kept = new if written is None else min(written, new)
    dear = max(rate["input"], rate["write"]) if written is None else rate["write"]
    dollars = (new - kept) * rate["input"] + kept * dear
    dollars += min(cached, given) * rate["cached"] + output * rate["output"]

    return min(_LARGEST, math.ceil(round(dollars * _PER_TOKEN, 3)))


def _model(connection: Connection) -> tuple[str, str, str]:
    asks = connection.asks
    return asks["url"], asks["provider"], asks["model"]


def _money(nano: float) -> str:
    return f"${nano / _NANO:,.2f}"


class Money:
    def __init__(
        self,
        folder: Path,
        clock: Callable[[], float] = time.time,
        *,
        ran: Callable[[], tuple[int, float] | None] | None = None,
        trial: Limits | None = None,
    ):
        """`trial`: for a test of a model before it is added, with the limits typed for it. The key
        that it sends is held to its own limits too, and nothing but its requests is kept."""
        self.path, self.clock, self.trial = Path(folder) / FILE, clock, trial
        self.ran = ran or (cloud_day.since_start if clock is time.time else lambda: None)

    @contextmanager
    def _open(self):
        """One change, whole or not at all, with every other run held off meanwhile."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=_WAIT_SECONDS, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='clock'").fetchone():
                for statement in _TABLES.split(";"):
                    db.execute(statement)
            try:
                yield db
            except NeedsOwner:
                db.execute("COMMIT")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    def _account(self, db, connection, key: str | None = None) -> str:
        """The key that the connection has now, `key` where the caller has it at hand. A new one
        begins with the limits of the one before, unless it has its own. Where none can be read, the
        last one that could."""
        if self.trial is not None:
            return cloud.account(connection, self.path.parent, key) or connection.digest
        row = db.execute(
            "SELECT account FROM accounts WHERE connection=?", (connection.digest,)
        ).fetchone()
        before = row[0] if row else connection.digest
        now = cloud.account(connection, self.path.parent, key) or before
        if not row or now != before:
            db.execute(
                "INSERT INTO accounts VALUES(?,?) ON CONFLICT DO UPDATE SET "
                "account=excluded.account",
                (connection.digest, now),
            )
            db.execute(
                "INSERT OR IGNORE INTO limits "
                "SELECT ?, dollars, tokens, after_midnight, changed FROM limits WHERE account=?",
                (now, before),
            )
            if before == connection.digest:
                db.execute("UPDATE requests SET account=? WHERE account=?", (now, before))
        return now



    def limits(self, connection: Connection) -> Limits:
        with self._open() as db:
            return self._limits(db, self._account(db, connection))

    @staticmethod
    def _limits(db, account) -> Limits:
        row = db.execute(
            "SELECT dollars, tokens, after_midnight FROM limits WHERE account=?", (account,)
        ).fetchone()
        return Limits(row[0], row[1], bool(row[2])) if row else Limits()

    def _held_to(self, db, account) -> Limits:
        """Those that a request is held to. For a test: the lower of the key's and the typed."""
        kept, typed = self._limits(db, account), self.trial
        if typed is None:
            return kept
        if not db.execute("SELECT 1 FROM limits WHERE account=?", (account,)).fetchone():
            return typed
        tokens = [one for one in (kept.tokens, typed.tokens) if one is not None]
        return Limits(min(kept.dollars, typed.dollars), min(tokens, default=None))

    def set_limits(self, connection: Connection, limits: Limits) -> None:
        """For the key that this connection has now, and no other. There is always a limit in
        dollars. ConnectionProblem when it had a key that is not here any more."""
        dollars, tokens = limits.dollars, limits.tokens
        if type(dollars) not in (int, float) or not 0 < dollars <= _LARGEST // _NANO:
            raise ValueError("The daily limit has to be more than 0 dollars.")
        if tokens is not None and (type(tokens) is not int or not 0 < tokens <= _LARGEST):
            raise ValueError("The daily limit in tokens has to be a whole number above 0.")
        with self._open() as db:
            account = self._account(db, connection)
            now = cloud.account(connection, self.path.parent)
            if now is None and account != connection.digest:
                raise ConnectionProblem("Type the key of this model first. The limit is for a key.")
            db.execute(
                "INSERT INTO limits VALUES(?,?,?,?,1) ON CONFLICT DO UPDATE SET "
                "dollars=excluded.dollars, tokens=excluded.tokens, "
                "after_midnight=excluded.after_midnight, changed=changed+1",
                (account, dollars, tokens, int(limits.after_midnight)),
            )

    def longest_reply(self, connection: Connection) -> int:
        """In tokens, thinking included: as the owner set it, else as it was proposed to him."""
        with self._open() as db:
            row = db.execute(
                "SELECT longest FROM replies WHERE connection=?", (connection.digest,)
            ).fetchone()
        return row[0] if row else connection.asks["longest_reply"]

    def set_longest_reply(self, connection: Connection, tokens: int) -> None:
        """Counts from the next request on, also for runs that go on now."""
        if type(tokens) is not int or not 1 <= tokens <= connection.asks["context"]:
            raise ValueError("The longest reply goes from 1 token to the size of the context.")
        with self._open() as db:
            db.execute(
                "INSERT INTO replies VALUES(?,?) ON CONFLICT DO UPDATE SET "
                "longest=excluded.longest",
                (connection.digest, tokens),
            )

    def prices(self, connection: Connection) -> dict | None:
        """The owner's correction, else the newer of what was agreed and the program's list."""
        with self._open() as db:
            return self._prices(db, connection)

    @staticmethod
    def _prices(db, connection) -> dict | None:
        which = _model(connection)
        row = db.execute(
            "SELECT prices FROM prices WHERE url=? AND provider=? AND model=?", which
        ).fetchone()
        if row and row[0]:
            return cloud_prices.checked(json.loads(row[0]))
        known = [one for one in (connection.prices, cloud_prices.listed(*which[1:])) if one]
        return max(known, key=lambda one: one["dated"]) if known else None

    def correct(self, connection: Connection, prices: dict | None) -> None:
        """The owner's own prices for this model at this address. None: those of the list again."""
        text = json.dumps(cloud_prices.checked(prices)) if prices is not None else None
        with self._open() as db:
            db.execute(
                "INSERT INTO prices VALUES(?,?,?,?,1) ON CONFLICT DO UPDATE SET "
                "prices=excluded.prices, changed=changed+1",
                (*_model(connection), text),
            )

    @staticmethod
    def _changes(db, connection, account) -> list[int]:
        found = []
        for query, given in (
            ("SELECT changed FROM limits WHERE account=?", (account,)),
            (
                "SELECT changed FROM prices WHERE url=? AND provider=? AND model=?",
                _model(connection),
            ),
        ):
            row = db.execute(query, given).fetchone()
            found.append(row[0] if row else 0)
        return found



    def enter(
        self,
        connection: Connection,
        run: str,
        given: int,
        wanted: int,
        least: int,
        *,
        key: str | None = None,
    ) -> Entry:
        """Before a request of at most `given` tokens is sent, with `key`. Its reply may have
        `wanted` tokens, or as many as the limit has room for. Fewer than `least`: NeedsOwner,
        nothing is sent."""
        now = self.clock()
        with self._open() as db:
            account, day = self._account(db, connection, key), self._today(db)
            limits, prices = self._held_to(db, account), self._prices(db, connection)
            spent, tokens = self._spent(db, account, day)
            facts = {"day": day, "changes": self._changes(db, connection, account)}
            if prices is None and limits.tokens is None and not cloud.is_plan(connection):
                raise NeedsOwner(
                    PRICE,
                    f"The price of {connection.asks['model']} is not known, so it needs a daily"
                    " limit in tokens, or its price.",
                    facts,
                )
            longest = wanted
            if prices is None and limits.tokens is not None:
                longest = min(longest, limits.tokens - tokens - given)
            elif prices is not None:
                left = int(limits.dollars * _NANO) - spent - cost(prices, given, 0)
                each = _rate(prices, given)["output"] * _PER_TOKEN
                longest = min(longest, int(left // each) if each else wanted if left >= 0 else 0)
            if longest < least:
                words = self._reached(connection, limits, spent, tokens, prices)
                raise NeedsOwner(LIMIT, words, facts)
            most = cost(prices, given, longest) if prices is not None else 0
            row = db.execute(
                "INSERT INTO requests(at, day, account, connection, run, status, estimated, "
                "unpriced, cost, tokens) VALUES(?,?,?,?,?,'entered',1,?,?,?)",
                (
                    *(now, day, account, connection.digest, run),
                    *(int(prices is None), most, given + longest),
                ),
            )
            known = most / _NANO if prices is not None else None
            return Entry(int(row.lastrowid), longest, prices, known)

    def _today(self, db) -> str:
        return cloud_day.today(db, self.clock(), self.ran())

    @staticmethod
    def _reached(connection, limits, spent, tokens, prices) -> str:
        plan = cloud.is_plan(connection)
        name = {cloud.PLAN: "ChatGPT", cloud.CLAUDE_CODE: "Claude"}.get(connection.asks["provider"])
        whose = f"you set for your {name} plan" if plan else "of this key"
        of = (
            f"{_money(limits.dollars * _NANO)} a day, {_money(spent)} used today"
            if prices is not None
            else f"{limits.tokens:,} tokens a day{'' if plan else ' without a known price'},"
            f" {tokens:,} used today"
        )
        when = (
            "It goes on by itself after midnight, or as soon as you raise the limit."
            if limits.after_midnight
            else "It goes on when you say so or raise the limit."
        )
        return (
            f"The daily limit {whose} has no"
            f" room for the next request of {connection.asks['model']} ({of}). {when}"
        )

    def settle(self, entry: Entry, usage: dict) -> float | None:
        """The provider's own numbers, `told_cost` in dollars where it names that too. Returns the
        cost in dollars, None without a known price. Without numbers the request stays as it was
        entered."""
        given, output = usage.get("input_tokens") or 0, usage.get("output_tokens") or 0
        cached, told = usage.get("cached_tokens") or 0, usage.get("told_cost")
        if not given:
            return None
        spent = 0
        if told is not None:
            spent = min(_LARGEST, math.ceil(round(told * _NANO, 3)))
        elif entry.prices is not None:
            spent = cost(entry.prices, given, output, cached, usage.get("written_tokens"))
        with self._open() as db:
            db.execute(
                "UPDATE requests SET status='settled', estimated=0, cost=?, tokens=?, input=?, "
                "cached=?, output=? WHERE id=?",
                (spent, given + output, given, cached, output, entry.id),
            )
        return spent / _NANO if told is not None or entry.prices is not None else None

    def cut_off(self, entry: Entry, usage: dict) -> float | None:
        """A reply that did not come to its end, but the provider had said what it read. Only the
        length of the reply is still at its highest. Returns the cost in dollars, if known."""
        given, cached = usage.get("input_tokens") or 0, usage.get("cached_tokens") or 0
        if not given:
            return entry.dollars
        spent, longest = 0, entry.longest_reply
        if entry.prices is not None:
            spent = cost(entry.prices, given, longest, cached, usage.get("written_tokens"))
        with self._open() as db:
            db.execute(
                "UPDATE requests SET cost=?, tokens=?, input=?, cached=? WHERE id=?",
                (spent, given + longest, given, cached, entry.id),
            )
        return spent / _NANO if entry.prices is not None else None

    def not_billed(self, entry: Entry) -> None:
        """It never left this PC, or the provider answered with an error in place of a reply."""
        with self._open() as db:
            db.execute(
                "UPDATE requests SET status='not billed', estimated=0, cost=0, tokens=0 WHERE id=?",
                (entry.id,),
            )



    @staticmethod
    def _spent(db, account, day) -> tuple[int, int]:
        """In billionths of a dollar, and the tokens of requests without a known price."""
        row = db.execute(
            "SELECT COALESCE(SUM(cost), 0), COALESCE(SUM(tokens * unpriced), 0) FROM requests "
            "WHERE account=? AND day=?",
            (account, day),
        ).fetchone()
        return int(row[0]), int(row[1])

    def today(self, connection: Connection) -> dict:
        """For the page. Of the whole key: dollars (None where nothing had a price), tokens, how
        many requests, how many of them stand at their highest cost, the limits, and
        `tokens_unpriced`, which the limit in tokens is for. Of this connection alone:
        `cached_share`, which part of what was sent the provider read again at the lower price."""
        with self._open() as db:
            day, account = self._today(db), self._account(db, connection)
            spent, unpriced = self._spent(db, account, day)
            row = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(estimated), 0), COALESCE(SUM(tokens), 0) "
                "FROM requests WHERE account=? AND day=? AND status!='not billed'",
                (account, day),
            ).fetchone()
            read = db.execute(
                "SELECT SUM(cached), SUM(input) FROM requests WHERE connection=? AND day=?",
                (connection.digest, day),
            ).fetchone()
            limits = self._limits(db, account)
            known = spent or self._prices(db, connection) is not None
        return {
            "dollars": spent / _NANO if known else None,
            "tokens": row[2],
            "tokens_unpriced": unpriced,
            "requests": row[0],
            "estimated": row[1],
            "cached_share": read[0] / read[1] if read[1] else None,
            "limits": limits,
        }

    def of_run(self, run: str) -> float | None:
        """What this run used since it was made, in dollars. None: nothing of it had a price."""
        with self._open() as db:
            query = "SELECT SUM(cost), MIN(unpriced) FROM requests WHERE run=?"
            spent, unpriced = db.execute(query, (run,)).fetchone()
        return None if unpriced and not spent else (spent or 0) / _NANO

    def may_go_on(self, connection: Connection, facts: dict) -> bool:
        """Whether a run that waits since `facts` (of the NeedsOwner) asks again: the owner changed
        a limit or a price, or it is another day and he let it go on by itself."""
        with self._open() as db:
            account = self._account(db, connection)
            if self._changes(db, connection, account) != facts.get("changes"):
                return True
            another = self._today(db) != facts.get("day")
            return another and self._limits(db, account).after_midnight
