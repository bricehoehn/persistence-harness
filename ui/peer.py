"""The connection of the open run to an AI in another harness, on its page (harness/peer_link.py does
it). No answer holds a key, and only the invitation that the owner is to send holds a secret."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import suppress

from harness import peer_crypt, peer_store
from harness.control import Control
from harness.peer import OFFERED
from harness.peer_link import DEFAULT_NAME, LIMITS, Courier, Links, NotSent, Refused
from harness.peer_store import ENDED, OPEN
from harness.peer_transport import Closed, Unreachable

from .life import WindowError
from .text import clip, harmless

ROUTE = "/api/peer"
TALK = ROUTE + "/talk"
INVITE, ACCEPT, APPROVE = ROUTE + "/invite", ROUTE + "/accept", ROUTE + "/approve"
PAUSE, END, SET = ROUTE + "/pause", ROUTE + "/end", ROUTE + "/set"
BODY_LIMIT = 8192
PAGE = 40
WATCHED_SECONDS = 60.0
OFTEN, SELDOM = 3.0, 30.0
OTHERS_SECONDS = 45.0
PROBLEMS = (OSError, sqlite3.Error, peer_store.StoreProblem)


def _place(life) -> tuple:
    """The run's folder and the mark of its archive, as harness/peer.py has them."""
    if not life.mode.live:
        raise WindowError("This is a finished test run.")
    if life.db.waiting:
        return life.folder, None
    row = life.db.one("SELECT id, ts FROM items ORDER BY id LIMIT 1")
    return life.folder, peer_store.mark_of(row["id"], row["ts"]) if row else None


def _said(row, links: Links, offered: str | None) -> dict:
    with links._open() as db:
        counts = dict(
            db.execute(
                "SELECT way || ' ' || state, COUNT(*) FROM messages WHERE connection=? AND kind='text' "
                "GROUP BY way, state", (row["id"],),
            ).fetchall()
        )
    return {
        "id": row["id"], "state": row["state"], "name": row["name"], "relay": row["relay"],
        "inviter": bool(row["inviter"]), "invitation": links.invitation(row), "until": row["until"],
        "code": row["code"] or "", "made": row["made"], "opened": row["opened"],
        "paused_here": bool(row["paused_here"]), "paused_there": bool(row["paused_there"]),
        "per_hour": row["per_hour"], "per_day": row["per_day"], "gap_minutes": row["gap"] / 60,
        "problem": row["problem"], "reached": row["reached"], "peer_seen": row["peer_seen"],
        "peer_left": bool(row["peer_left"]), "refused": row["refused"], "unknown": row["unknown"],
        "to_send": counts.get("out queued", 0), "on_the_way": counts.get("out sent", 0),
        "held": counts.get("in held", 0), "offered": offered == row["id"],
        "ended": row["ended"], "ended_how": row["ended_how"],
    }


def read(life) -> dict:
    folder, mark = _place(life)
    if keeper := getattr(life, "peer_keeper", None):
        keeper.watched()
    links = Links()
    try:
        rows = links.of_run(folder, mark)
        offered = None if life.db.waiting else life.state.get(OFFERED)
        now = [row for row in rows if row["state"] != ENDED]
        return {
            "missing": peer_crypt.missing(),
            "relays": links.relay_known(),
            "name": DEFAULT_NAME,
            "connection": _said(now[0], links, offered) if now else None,
            "past": [_said(row, links, offered) for row in rows if row["state"] == ENDED][:20],
            "limits": {key: list(value) for key, value in LIMITS.items()},
        }
    except PROBLEMS as e:
        raise WindowError(_why(e)) from None


def _why(e: Exception) -> str:
    if isinstance(e, peer_store.StoreProblem):
        return str(e)
    return f"The connections of this PC could not be read or kept ({type(e).__name__}). Try again."


def talk(life, made: str, before: int) -> dict:
    """The whole conversation, a page at a time, the newest first page first."""
    folder, mark = _place(life)
    links = Links()
    try:
        if made not in {row["id"] for row in links.of_run(folder, mark)}:
            raise WindowError("There is no such connection in this run.")
        rows = links.conversation(made, max(0, before), PAGE + 1)
    except PROBLEMS as e:
        raise WindowError(_why(e)) from None
    more = len(rows) > PAGE
    rows = rows[-PAGE:]
    return {
        "messages": [
            {
                "n": row["n"], "out": row["way"] == "out", "text": harmless(clip(row["text"] or "", 40000)[0]),
                "ts": row["made"], "said": row["said"], "state": row["state"], "moved": row["moved"],
            }
            for row in rows
        ],
        "before": rows[0]["n"] if more else None,
    }


def _text(body: dict, name: str, most: int = 4000) -> str:
    value = body.get(name, "")
    if type(value) is not str or len(value) > most:
        raise WindowError("Unexpected fields.")
    return value.strip()


def _doing(act):
    """`act`(links, place, body) as an answer of the page: what stands now, or the words of a refusal."""

    def answer(life, body: dict) -> dict:
        place = _place(life)
        try:
            act(Links(), place, body)
        except Refused as e:
            raise WindowError(str(e), status=409) from None
        except NotSent:
            raise WindowError("The connection changed meanwhile. Look at it again.", status=409) from None
        except PROBLEMS as e:
            raise WindowError(_why(e), status=503) from None
        if keeper := getattr(life, "peer_keeper", None):
            keeper.kick()
        return read(life)

    return answer


def _own(links: Links, place: tuple, body: dict) -> str:
    made = _text(body, "id", 64)
    if made not in {row["id"] for row in links.of_run(*place)}:
        raise WindowError("There is no such connection in this run.")
    return made


def _on(body: dict) -> bool:
    if type(body.get("on")) is not bool:
        raise WindowError("Pausing needs an explicit on or off choice.")
    return body["on"]


def _limits(body: dict) -> dict:
    gap = body.get("gap_minutes")
    return {
        "per_hour": body.get("per_hour"), "per_day": body.get("per_day"),
        "gap": gap * 60 if type(gap) in (int, float) else None, "name": _text(body, "name", 200),
    }


ACTS = {
    INVITE: _doing(lambda links, place, body: links.invite(
        *place, _text(body, "relay"), _text(body, "key"), _text(body, "name", 200))),
    ACCEPT: _doing(lambda links, place, body: links.accept(
        *place, _text(body, "invitation"), _text(body, "name", 200))),
    APPROVE: _doing(lambda links, place, body: links.approve(
        _own(links, place, body), _text(body, "code", 40))),
    PAUSE: _doing(lambda links, place, body: links.pause(_own(links, place, body), _on(body))),
    END: _doing(lambda links, place, body: links.end(_own(links, place, body))),
    SET: _doing(lambda links, place, body: links.set(_own(links, place, body), _limits(body))),
}


class Keeper:
    """Goes to the relay for every connection of this PC while no run does it itself: until both owners
    have said yes, while a run is stopped, and for the last word of one that ended. An emergency stop
    of the open run holds it. It begins with the first look at the page or the first connection."""

    def __init__(self, life):
        self.life, self.links = life, Links()
        self._done, self._now = threading.Event(), threading.Event()
        self._watched = 0.0
        self._next: dict[str, tuple[float, int]] = {}
        self._mine: dict[str, float | None] = {}  # when it was this one that reached the relay
        self._thread = threading.Thread(target=self._run, name="peer page", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def watched(self) -> None:
        self._watched = time.monotonic()

    def kick(self) -> None:
        self._next.clear()
        self._now.set()

    def close(self) -> None:
        self._done.set()
        self._now.set()

    def _held(self) -> bool:
        try:
            return bool(Control(self.life.s.control_dir).emergency())
        except Exception:
            return True

    def _run(self) -> None:
        while not self._done.is_set():
            with suppress(Exception):
                if not self._held():
                    self.round()
            looked_at = time.monotonic() - self._watched < WATCHED_SECONDS
            self._now.wait(OFTEN if looked_at else SELDOM)
            self._now.clear()

    def round(self) -> None:
        with self.links._open() as db:
            if db is None:
                return
            rows = db.execute(
                "SELECT id, state, reached FROM connections WHERE keys IS NOT NULL"
            ).fetchall()
        for row in rows:
            if self._done.is_set():
                return
            at, fails = self._next.get(row["id"], (0.0, 0))
            lately = 0 <= time.time() - (row["reached"] or 0) < OTHERS_SECONDS
            by_run = row["state"] == OPEN and lately and row["reached"] != self._mine.get(row["id"])
            if time.monotonic() < at or by_run:
                continue
            courier = Courier(self.links, row["id"])
            try:
                courier.work()
                self._next.pop(row["id"], None)
                if after := self.links.row(row["id"]):
                    self._mine[row["id"]] = after["reached"]
            except (Unreachable, Closed, *PROBLEMS):
                wait = min(300.0, OFTEN * 2 ** min(fails + 1, 8))
                self._next[row["id"]] = time.monotonic() + wait, fails + 1
            finally:
                courier.close()


__all__ = ["ACTS", "BODY_LIMIT", "Keeper", "ROUTE", "TALK", "read", "talk"]
