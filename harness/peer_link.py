"""The rules of a connection between two runs in two harnesses: how it is made with the yes of both
owners, what is sent and taken, how much of it, and how it is paused and ended.

Nothing here knows the loop or the page; both call it (peer.py, ui/peer.py). Nothing here waits for
the network either, but `Courier.work`, which has a thread of its own.

    the inviter                                    the invited
    invite()    -> invitation, state invited
                                                   accept()  -> its answer (hello), state joining
    the hello comes: state asked, and the code
    approve()   -> welcome, state open
                                                   the welcome comes: state open

Every message has a number, going up for each direction, and an id. A number that was seen
once is refused for ever (`seen_to` and the rows above it), whatever the clocks say. A number is never
below the time in milliseconds: when a backup or a snapshot of the whole PC or virtual machine is put
back, this side has forgotten which numbers it used since, and must not use one of them again. What was taken in
is confirmed to its sender (kind "got"); what is not confirmed is given to the relay again every
AGAIN_SECONDS, sealed as it was, until LIFE_SECONDS are over.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from . import peer_crypt as crypt
from . import peer_store as store
from .cloud import ConnectionProblem, address
from .control import file_lock
from .peer_store import ASKED, ENDED, INVITED, JOINING, OPEN
from .peer_transport import (
    FULL,
    NO_ANSWER,
    NO_KEY,
    NO_RELAY,
    NOT_TRUSTED,
    TOO_LATE,
    Closed,
    RelayTransport,
    Unreachable,
)

TEXT_CHARS = 8000
TEXT_BYTES = 32 * 1024
ALIVE_AT_ONCE = 1  # connections one run may have; the store and the protocol take any number
HELD = 200
LIFE_SECONDS = 7 * 86400
AGAIN_SECONDS = 6 * 3600
INVITATION_SECONDS = 3 * 86400
CLOCK_SLACK = 5.0
NOTED_SECONDS = 15.0
ABOVE = 2000
HIGHEST = 2**53
NAME_CHARS = 40
LIMITS = {"per_hour": (1, 60, 10), "per_day": (1, 500, 60), "gap": (30.0, 86400.0, 60.0)}
DEFAULT_NAME = "other AI"

TEXT, GOT, PAUSE, RESUME, END, WELCOME = "text", "got", "pause", "resume", "end", "welcome"

_NAME = re.compile(r"[\w .'()-]+")
_NOT_NAMES = re.compile(
    r"\b(owner|system|user|assistant|tool|you|me|admin|administrator|anthropic|openai)\b", re.I
)
# (In a longer name, such as "Linux harness 2", the harness is told from the AI's own. With only such words it is not.)
_HARNESS = re.compile(r"\bharness\b", re.I)
_ADDS_NOTHING = re.compile(r"\b(the|this|that|my|your|our|own|main|real|a|an|ai|message|notice|note)\b|[\W\d_]+", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
_ID = re.compile(r"[0-9a-f]{32}")

RELAY_PORT = 8787  # the one that relay/relay.py listens on unless it is told another
NO_ADDRESS = (
    "Give the whole address of the relay, in small letters: with https for one on the internet, such as"
    " https://relay.example.com, or with http and a number in your own network, such as"
    " http://192.168.1.20:8787."
)
STATE_CHANGED = "The connection changed meanwhile. Look at it again."


class Refused(ValueError):
    """Nothing was done. The words are for the owner."""


class NotSent(Exception):
    """A message of the model's was not taken. `why` names a sentence of peer.py."""

    def __init__(self, why: str, at: float | None = None):
        super().__init__(why)
        self.why, self.at = why, at


def clean(text: str) -> str:
    """Text from the other side as it is kept: no control characters but new lines and tabs."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n")
    text = _CONTROL.sub("", text.replace("\u2029", "\n"))
    return text.encode("utf-8", "replace").decode("utf-8")


def fits(text: str) -> bool:
    return len(text) <= TEXT_CHARS and len(text.encode("utf-8", "replace")) <= TEXT_BYTES


def checked_name(name: object) -> str:
    """The owner's own word for the other AI. It stands in the harness's lines, so it can hold nothing
    that ends a line or passes for somebody else."""
    said = " ".join(name.split()) if type(name) is str else ""
    if not said:
        return DEFAULT_NAME
    if len(said) > NAME_CHARS:
        raise Refused(f"The name has {len(said)} characters. It can have {NAME_CHARS} at most.")
    if not _NAME.fullmatch(said):
        odd = "  ".join(dict.fromkeys(c for c in said if not _NAME.fullmatch(c)))
        raise Refused(
            f"The name cannot have this in it: {odd}  It can have letters, numbers, spaces and . ' - ( )"
        )
    if found := _NOT_NAMES.search(said):
        raise Refused(
            f'The word "{found[0]}" cannot be in this name, because your AI could take the other one for'
            ' somebody else. Leave that word out. A name such as "Linux AI 2" works.'
        )
    if _HARNESS.search(said) and not _ADDS_NOTHING.sub("", _HARNESS.sub("", said)):
        raise Refused(
            'The word "harness" needs a word of your own beside it in this name, because your AI could'
            ' take the other one for its own harness. A name such as "Linux harness 2" works.'
        )
    return said


def relay_address(said: str) -> str:
    """As cloud.address gives it. Refused, with what to change."""
    try:
        return address(said)
    except ConnectionProblem:
        pass
    begun, _, rest = said.rpartition("://")
    if not begun and rest:
        with contextlib.suppress(ConnectionProblem):
            address("http://" + rest)
            raise Refused(f"The address has to begin with http:// here: http://{rest}")
        with contextlib.suppress(ConnectionProblem):
            address("https://" + rest)
            raise Refused(f"The address has to begin with https:// here: https://{rest}")
    if begun.lower() == "http":
        with contextlib.suppress(ConnectionProblem):
            address("https://" + rest)
            raise Refused(
                "With http, the address has to be a number in your own network, such as"
                f" http://192.168.1.20:{RELAY_PORT}. A name, or a number on the internet, needs https."
            )
    raise Refused(NO_ADDRESS)


def _to_change(url: str, words: str) -> str:
    """What the relay's carrier says, with what the owner can do about it where he typed the address."""
    at = urlsplit(url)
    if words in (NO_ANSWER, TOO_LATE, *NO_RELAY):
        if at.scheme == "http" and at.port is None:
            return (
                f"{words} The address has no port, so port 80 was tried. A relay usually has port"
                f" {RELAY_PORT}: try http://{at.netloc}:{RELAY_PORT}{at.path}"
            )
        if words in NO_RELAY:
            return f"{words} Check the address and the port."
        return f"{words} Check the address and the port, and whether the relay is on."
    return words + {
        NO_KEY: " Copy it again, from the settings or the log of the relay.",
        NOT_TRUSTED: " It has to be one that is valid for the name in the address. One made by yourself does not work.",
        FULL: " End connections there that are no longer used, then try again.",
    }.get(words, "")


def checked_limits(said: dict) -> dict:
    out = {}
    for key, (least, most, usual) in LIMITS.items():
        value = said.get(key, usual)
        if type(value) not in (int, float) or not least <= value <= most:
            raise Refused(
                "The limits go from 1 to 60 messages an hour, from 1 to 500 a day and from half a"
                " minute to a day between two."
            )
        out[key] = float(value) if key == "gap" else int(value)
    return out


class Links:
    """`folder`: this PC's own (peer_store.home). `transport`(url, room, token) carries."""

    def __init__(self, folder: Path | None = None, *, clock: Callable[[], float] = time.time,
                 transport=RelayTransport):
        self._folder, self.clock, self.transport = folder, clock, transport

    @property
    def folder(self) -> Path:
        return self._folder or store.home()

    def _open(self, make: bool = False):
        return store.opened(self.folder, make=make)

    # The owner's side

    def _may_begin(self, db, run: Path, mark: str | None) -> None:
        if missing := crypt.missing():
            raise Refused(missing)
        if len(store.alive(store.of_run(db, run, mark))) >= ALIVE_AT_ONCE:
            raise Refused("This run is connected already. End that connection first.")

    def _keep(self, db, run, mark, **values) -> str:
        """A new connection. Call in a transaction."""
        self._may_begin(db, run, mark)
        limits = checked_limits({})
        row = {
            "id": secrets.token_hex(16), "run": store.run_name(run), "begun": mark,
            "made": self.clock(), **limits, **values,
        }
        names = ",".join(row)
        db.execute(
            f"INSERT INTO connections({names}) VALUES({','.join('?' * len(row))})",
            tuple(row.values()),
        )
        return row["id"]

    def relay_known(self) -> list[str]:
        with self._open() as db:
            return [r[0] for r in db.execute("SELECT url FROM relays ORDER BY url")] if db else []

    def invite(self, run: Path, mark: str | None, url: str, key: str, name: str = "") -> str:
        """Make a room on the relay and the invitation to it. `key` "": the one kept for it."""
        name = checked_name(name)
        url = relay_address(url)
        with self._open(make=True) as db:
            self._may_begin(db, run, mark)
            if not key:
                kept = db.execute("SELECT key FROM relays WHERE url=?", (url,)).fetchone()
                if kept is None:
                    raise Refused("Give the access key of the relay.")
                key = store.unpack(kept[0])["key"]
        if not re.fullmatch(r"[!-~]{8,500}", key):
            wrong = (
                "it has fewer than 8 characters" if len(key) < 8
                else "it is too long" if len(key) > 500
                else "it has spaces or special letters in it"
            )
            raise Refused(
                f"This is not an access key: {wrong}. Copy it again, from the settings or the log of the relay."
            )
        mine, token, join = crypt.Keys.new(), crypt.new_token(), crypt.new_token()
        secret = secrets.token_bytes(crypt.KEY_BYTES)
        until = self.clock() + INVITATION_SECONDS
        carrier = self.transport(url, "", "")
        try:
            carrier.check()
            made = carrier.make_room(
                key, crypt.token_hash(token), crypt.token_hash(join), INVITATION_SECONDS
            )
        except (Unreachable, Closed) as e:
            raise Refused(_to_change(url, str(e))) from None
        finally:
            carrier.close()
        room = made.get("room")
        if type(room) is not str or not _ID.fullmatch(room):
            raise Refused("The relay's answer could not be used.")
        text = crypt.Invitation(url, room, join, secret, mine.public, until).text()
        keys = {"box": mine.box.hex(), "sign": mine.sign.hex(), "token": token,
                "secret": secret.hex(), "invitation": text}
        with self._open(make=True) as db, store.writing(db):
            self._keep(db, run, mark, state=INVITED, inviter=1, name=name, relay=url, room=room,
                       until=until, keys=store.pack(keys))
            db.execute("INSERT OR REPLACE INTO relays VALUES(?,?)", (url, store.pack({"key": key})))
        return text

    def accept(self, run: Path, mark: str | None, text: str, name: str = "") -> None:
        """The invited owner's yes: this side's keys go to the inviter, sealed."""
        name = checked_name(name)
        with self._open(make=True) as db:
            self._may_begin(db, run, mark)
            try:
                invitation = crypt.read_invitation(text)
            except crypt.NotUsable as e:
                raise Refused(str(e)) from None
            own = db.execute(
                "SELECT 1 FROM connections WHERE room=? AND inviter=1", (invitation.room,)
            ).fetchone()
        mine, token = crypt.Keys.new(), crypt.new_token()
        if own and store.run_name(run) in self._runs_of(invitation.room):
            raise Refused("This invitation was made here. Send it to the other owner.")
        hello = crypt.hello(invitation, mine, {"versions": list(crypt.VERSIONS)})
        keys = {"box": mine.box.hex(), "sign": mine.sign.hex(), "token": token}
        code = crypt.code(invitation.room, invitation.inviter, mine.public)
        # Kept before the relay is asked: the invitation is used up by the asking, and a PC that goes
        # off right then must still hold the keys it answered with.
        with self._open(make=True) as db, store.writing(db):
            made = self._keep(
                db, run, mark, state=JOINING, inviter=0, name=name, relay=invitation.relay,
                room=invitation.room, until=invitation.until, keys=store.pack(keys),
                peer_box=invitation.inviter.box, peer_sign=invitation.inviter.sign, code=code,
            )
        carrier = self.transport(invitation.relay, invitation.room, token)
        try:
            carrier.join(invitation.join, crypt.token_hash(token), hello)
        except (Unreachable, Closed) as e:
            if not self._answered(carrier):
                with self._open() as db, store.writing(db):
                    db.execute("DELETE FROM connections WHERE id=?", (made,))
                if isinstance(e, Closed):
                    more = " Ask the other owner for a new invitation."
                elif str(e) in (NO_ANSWER, TOO_LATE):
                    more = " Ask the other owner whether it is on, and whether this PC can get to it."
                else:
                    more = ""
                raise Refused(str(e) + more) from None
        finally:
            carrier.close()

    @staticmethod
    def _answered(carrier) -> bool:
        """After an answer that was lost on its way: whether the relay did let this side in."""
        try:
            carrier.look()
        except (Unreachable, Closed):
            return False
        return True

    def _runs_of(self, room: str) -> list[str]:
        with self._open() as db:
            return [r[0] for r in db.execute("SELECT run FROM connections WHERE room=?", (room,))]

    def _row(self, db, made: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM connections WHERE id=?", (made,)).fetchone()
        if row is None:
            raise Refused(STATE_CHANGED)
        return row

    def approve(self, made: str, code: str) -> None:
        """The inviter's yes to the very answer whose code the page showed."""
        with self._open(make=True) as db, store.writing(db):
            row = self._row(db, made)
            if row["state"] != ASKED or not secrets.compare_digest(row["code"], code):
                raise Refused(STATE_CHANGED)
            keys = store.unpack(row["keys"])
            keys = {k: keys[k] for k in ("box", "sign", "token")}
            db.execute(
                "UPDATE connections SET state=?, opened=?, keys=?, until=NULL WHERE id=?",
                (OPEN, self.clock(), store.pack(keys), made),
            )
            self._queue(db, self._row(db, made), WELCOME, {"version": row["version"]})

    def pause(self, made: str, on: bool) -> None:
        """At once here, whether or not the relay can be reached; the other side is told."""
        with self._open(make=True) as db, store.writing(db):
            row = self._row(db, made)
            if row["state"] != OPEN:
                raise Refused(STATE_CHANGED)
            if bool(row["paused_here"]) == on:
                return
            db.execute("UPDATE connections SET paused_here=? WHERE id=?", (int(on), made))
            self._queue(db, row, PAUSE if on else RESUME)
            self._pause_event(db, made)

    def _pause_event(self, db, made: str) -> None:
        """The model is told only what it finds when it is told: the newest of these counts."""
        row = self._row(db, made)
        what = "paused" if row["paused_here"] or row["paused_there"] else "resumed"
        last = db.execute(
            "SELECT what FROM events WHERE connection=? AND what IN ('paused', 'resumed') "
            "ORDER BY n DESC LIMIT 1", (made,)
        ).fetchone()
        if (last[0] if last else "resumed") != what:
            db.execute(
                "DELETE FROM events WHERE connection=? AND told=0 AND what IN ('paused','resumed')",
                (made,),
            )
            db.execute(
                "INSERT INTO events(connection, ts, what) VALUES(?,?,?)", (made, self.clock(), what)
            )

    def end(self, made: str) -> None:
        """At once here: nothing more is sent, taken or shown to the model, and the keys are gone. The
        last thing for the other side is sealed before that and goes as soon as it can."""
        with self._open(make=True) as db, store.writing(db):
            row = self._row(db, made)
            if row["state"] == ENDED:
                return
            how = "here" if row["state"] == OPEN else "not made"
            if row["state"] == OPEN:
                self._queue(db, row, END)
            self._over(db, row, how)

    def over(self, made: str, state: str, how: str) -> None:
        """It came to nothing before it was open."""
        with self._open(make=True) as db, store.writing(db):
            row = self._row(db, made)
            if row["state"] == state:
                self._over(db, row, how)

    def _over(self, db, row, how: str) -> None:
        """Call in a transaction."""
        now, made = self.clock(), row["id"]
        token = None
        with contextlib.suppress(OSError, ValueError, KeyError):
            token = store.pack({"token": store.unpack(row["keys"])["token"]})
        db.execute(
            "UPDATE connections SET state=?, ended=?, ended_how=?, keys=?, until=NULL, problem=''"
            " WHERE id=?", (ENDED, now, how, token, made),
        )
        # One that the relay had may have come there: only one that never went is surely lost.
        db.execute(
            "UPDATE messages SET state=CASE state WHEN 'sent' THEN 'unsure' ELSE 'lost' END, moved=?,"
            " sealed=NULL WHERE connection=? AND way='out' AND state IN ('queued','sent') AND kind=?",
            (now, made, TEXT),
        )
        db.execute(
            "UPDATE messages SET state='missed', moved=? WHERE connection=? AND way='in' AND"
            " state='held'", (now, made),
        )
        db.execute(
            "UPDATE messages SET state='done', sealed=NULL WHERE connection=? AND way='out'"
            " AND state IN ('queued','sent') AND kind NOT IN (?,?)", (made, TEXT, END),
        )
        if row["state"] == OPEN:
            db.execute("DELETE FROM events WHERE connection=? AND told=0", (made,))
            db.execute(
                "INSERT INTO events(connection, ts, what) VALUES(?,?,'ended')", (made, now)
            )

    def set(self, made: str, said: dict) -> None:
        """The limits and the name."""
        limits = checked_limits(said)
        name = checked_name(said.get("name"))
        with self._open(make=True) as db, store.writing(db):
            self._row(db, made)
            db.execute(
                "UPDATE connections SET per_hour=?, per_day=?, gap=?, name=? WHERE id=?",
                (*limits.values(), name, made),
            )

    # The messages

    def _seal(self, row) -> crypt.Seal:
        keys = store.unpack(row["keys"])
        mine = crypt.Keys(bytes.fromhex(keys["box"]), bytes.fromhex(keys["sign"]))
        return crypt.Seal(row["room"], mine, crypt.Public(row["peer_box"], row["peer_sign"]))

    def _queue(self, db, row, kind: str, more: dict | None = None, *, mid: str = "",
               text: str | None = None) -> int:
        """Number it, seal it and keep it to be sent. Call in a transaction."""
        made, now = row["id"], self.clock()
        seq = db.execute("SELECT next_seq FROM connections WHERE id=?", (made,)).fetchone()[0]
        seq = max(seq, min(int(now * 1000), HIGHEST // 2))
        mid = mid or secrets.token_hex(16)
        said = {"v": 1, "kind": kind, "n": seq, "id": mid, "at": round(now, 3), **(more or {})}
        if text is not None:
            said["text"] = text
        sealed = self._seal(row).seal(said)
        db.execute("UPDATE connections SET next_seq=? WHERE id=?", (seq + 1, made))
        db.execute(
            "INSERT INTO messages(connection, way, seq, mid, kind, text, made, state, moved, sealed)"
            " VALUES(?,'out',?,?,?,?,?,'queued',?,?)",
            (made, seq, mid, kind, text, now, now, sealed),
        )
        return seq

    def _within(self, db, row, way: str, now: float) -> float | None:
        """None: one more may go this way now. Otherwise when the next may. A moment in the future,
        left by a clock that was wrong, counts as now, so it holds back no longer than its limit."""
        state = "" if way == "out" else " AND state='taken'"
        column = "made" if way == "out" else "moved"
        which = f"connection=? AND way=? AND kind='{TEXT}'{state}"
        made = row["id"]
        db.execute(
            f"UPDATE messages SET {column}=? WHERE {which} AND {column}>?",
            (now, made, way, now + CLOCK_SLACK),
        )
        times = [
            r[0] for r in db.execute(
                f"SELECT {column} FROM messages WHERE {which} AND {column}>? ORDER BY {column} DESC"
                f" LIMIT ?", (made, way, now - max(86400.0, row["gap"]), row["per_day"]),
            )
        ]
        waits = []
        if times:
            waits.append(times[0] + row["gap"])
        for most, span in ((row["per_hour"], 3600.0), (row["per_day"], 86400.0)):
            if len(times) >= most:
                waits.append(times[most - 1] + span)
        at = max(waits, default=now)
        return at if at > now else None

    def send(self, made: str, mid: str, text: str, *, check: bool = False) -> int | None:
        """A message of the model's. `check`: only whether it would be taken. The same id twice is
        kept once. NotSent when it is not taken."""
        now, at = self.clock(), None
        with self._open(make=True) as db, store.writing(db):
            row = db.execute("SELECT * FROM connections WHERE id=?", (made,)).fetchone()
            if row is not None and not check:
                known = db.execute(
                    "SELECT seq FROM messages WHERE connection=? AND way='out' AND mid=?", (made, mid)
                ).fetchone()
                if known:
                    return known[0]
            if row is None or row["state"] != OPEN:
                raise NotSent("ended")
            if row["paused_here"] or row["paused_there"]:
                raise NotSent("paused")
            if not check:
                return self._queue(db, row, TEXT, mid=mid, text=text)
            at = self._within(db, row, "out", now)
        # Said after the transaction: what it set right of a wrong clock's times is to stay.
        if at is not None:
            raise NotSent("limit", at)
        return None

    def next_in(self, made: str) -> tuple[sqlite3.Row | None, float | None]:
        """The message the model gets next, if one may be given now; else when the next may."""
        with self._open() as db:
            if db is None:
                return None, None
            row = db.execute("SELECT * FROM connections WHERE id=?", (made,)).fetchone()
            if row is None or row["state"] != OPEN or row["paused_here"] or row["paused_there"]:
                return None, None
            first = db.execute(
                "SELECT * FROM messages WHERE connection=? AND way='in' AND state='held' "
                "ORDER BY seq LIMIT 1", (made,)
            ).fetchone()
            if first is None:
                return None, None
            at = self._within(db, row, "in", self.clock())
            return (first, None) if at is None else (None, at)

    def took(self, made: str, mids: list[str]) -> None:
        """They are in the run's archive now."""
        now = self.clock()
        with self._open(make=True) as db, store.writing(db):
            db.executemany(
                "UPDATE messages SET state='taken', moved=? WHERE connection=? AND way='in' AND mid=? "
                "AND state IN ('held','missed')", [(now, made, mid) for mid in mids],
            )

    def events(self, made: str) -> list[sqlite3.Row]:
        with self._open() as db:
            return [] if db is None else db.execute(
                "SELECT * FROM events WHERE connection=? AND told=0 ORDER BY n", (made,)
            ).fetchall()

    def told(self, made: str, last: int) -> None:
        with self._open(make=True) as db:
            db.execute("UPDATE events SET told=1 WHERE connection=? AND n<=?", (made, last))

    def of_run(self, run: Path, mark: str | None) -> list[sqlite3.Row]:
        with self._open() as db:
            return [] if db is None else store.of_run(db, run, mark)

    def row(self, made: str) -> sqlite3.Row | None:
        with self._open() as db:
            if db is None:
                return None
            return db.execute("SELECT * FROM connections WHERE id=?", (made,)).fetchone()

    def invitation(self, row) -> str:
        """While nobody has answered it: to copy it again."""
        if row["state"] != INVITED:
            return ""
        with contextlib.suppress(OSError, ValueError):
            return store.unpack(row["keys"]).get("invitation", "")
        return ""

    def conversation(self, made: str, before: int = 0, most: int = 50) -> list[sqlite3.Row]:
        with self._open() as db:
            if db is None:
                return []
            return db.execute(
                "SELECT n, way, seq, text, made, said, state, moved FROM messages WHERE connection=? "
                "AND kind=? AND (?=0 OR n<?) ORDER BY n DESC LIMIT ?",
                (made, TEXT, before, before, most),
            ).fetchall()[::-1]

    # What comes

    def take_in(self, made: str, body: bytes) -> str:
        """One sealed message from the carrier, whoever made it. What became of it, in a word."""
        with self._open(make=True) as db, store.writing(db):
            row = db.execute("SELECT * FROM connections WHERE id=?", (made,)).fetchone()
            if row is None or row["state"] == ENDED:
                return "over"
            if body.startswith(crypt.HELLO):
                return self._hello(db, row, body)
            if row["state"] in (INVITED, ASKED):
                return self._count(db, made, "refused")
            try:
                said = self._seal(row).open(body)
            except crypt.NotGenuine:
                return self._count(db, made, "refused")
            return self._genuine(db, row, said)

    def _count(self, db, made: str, what: str) -> str:
        db.execute(f"UPDATE connections SET {what}={what}+1 WHERE id=?", (made,))
        return what

    def _hello(self, db, row, body: bytes) -> str:
        """The first answer to the invitation that was made with it. No other one counts after it."""
        made = row["id"]
        if row["state"] != INVITED:
            return self._count(db, made, "refused")
        keys = store.unpack(row["keys"])
        mine = crypt.Keys(bytes.fromhex(keys["box"]), bytes.fromhex(keys["sign"]))
        try:
            theirs, said = crypt.open_hello(body, row["room"], bytes.fromhex(keys["secret"]), mine)
        except crypt.NotGenuine:
            return self._count(db, made, "refused")
        given = said.get("versions")
        common = set(crypt.VERSIONS) & {v for v in given if type(v) is int} if (
            type(given) is list and len(given) < 100) else set()
        if not common:
            self._over(db, row, "versions")
            return "versions"
        code = crypt.code(row["room"], mine.public, theirs)
        db.execute(
            "UPDATE connections SET state=?, peer_box=?, peer_sign=?, code=?, version=?, keys=? "
            "WHERE id=?",
            (ASKED, theirs.box, theirs.sign, code, max(common),
             store.pack({k: v for k, v in keys.items() if k not in ("invitation", "secret")}), made),
        )
        return "asked"

    def _genuine(self, db, row, said: dict) -> str:
        made, now = row["id"], self.clock()
        seq, mid, kind = said.get("n"), said.get("id"), said.get("kind")
        good = type(seq) is int and 0 < seq < HIGHEST and type(mid) is str and type(kind) is str
        if not good or not _ID.fullmatch(mid) or len(kind) > 40:
            return self._count(db, made, "refused")
        if row["state"] == JOINING:
            # Only the inviter can have made this, and it seals nothing for us before its yes.
            db.execute(
                "UPDATE connections SET state=?, opened=?, until=NULL WHERE id=?", (OPEN, now, made)
            )
        known = seq <= row["seen_to"] or db.execute(
            "SELECT 1 FROM messages WHERE connection=? AND way='in' AND (seq=? OR mid=?)",
            (made, seq, mid),
        ).fetchone()
        if known:
            # A text that was taken in has its row for ever; one without a row was turned down.
            down = kind == TEXT and db.execute(
                "SELECT 1 FROM messages WHERE connection=? AND way='in' AND seq=? AND kind=?",
                (made, seq, TEXT),
            ).fetchone() is None
            if kind != GOT:
                self._confirm(db, row, [] if down else [seq], [seq] if down else [])
            return "again"
        at = said.get("at")
        at = float(at) if type(at) in (int, float) and 0 <= at < 1e11 else None
        text, state, result = None, "done", kind
        refused = []
        if kind == TEXT:
            text = said.get("text")
            text = clean(text) if type(text) is str and fits(text) else ""
            held = db.execute(
                "SELECT COUNT(*) FROM messages WHERE connection=? AND way='in' AND state='held'",
                (made,),
            ).fetchone()[0]
            state = "held" if text.strip() and held < HELD else "dropped"
            if state == "dropped":
                text, refused, result = None, [seq], "dropped"
        elif kind == GOT:
            self._got(db, made, said, now)
        elif kind in (PAUSE, RESUME):
            newest = db.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM messages WHERE connection=? AND way='in' "
                "AND kind IN (?,?)", (made, PAUSE, RESUME)
            ).fetchone()[0]
            if seq > newest:
                db.execute(
                    "UPDATE connections SET paused_there=? WHERE id=?", (int(kind == PAUSE), made)
                )
                self._pause_event(db, made)
        elif kind == END:
            self._over(db, self._row(db, made), "there")
            return END
        elif kind != WELCOME:
            self._count(db, made, "unknown")
            result = "unknown"
        db.execute(
            "INSERT INTO messages(connection, way, seq, mid, kind, text, made, said, state, moved)"
            " VALUES(?,'in',?,?,?,?,?,?,?,?)",
            (made, seq, mid, kind, text, now, at, state, now),
        )
        self._forget(db, made)
        if kind != GOT:
            self._confirm(db, row, [] if refused else [seq], refused)
        return result

    def _confirm(self, db, row, got: list[int], refused: list[int]) -> None:
        """One confirmation that has not gone yet takes up the next ones."""
        made = row["id"]
        last = db.execute(
            "SELECT n, seq, mid, text FROM messages WHERE connection=? AND way='out' AND kind=? AND "
            "state='queued' AND tried IS NULL ORDER BY n DESC LIMIT 1", (made, GOT)
        ).fetchone()
        if last is None:
            said = {"got": got, "refused": refused}
            seq = self._queue(db, row, GOT, said)
            db.execute(
                "UPDATE messages SET text=? WHERE connection=? AND way='out' AND seq=?",
                (json.dumps(said), made, seq),
            )
            return
        said = json.loads(last["text"])
        said = {"got": sorted({*said["got"], *got}), "refused": sorted({*said["refused"], *refused})}
        sealed = self._seal(row).seal(
            {"v": 1, "kind": GOT, "n": last["seq"], "id": last["mid"], "at": self.clock(), **said}
        )
        db.execute(
            "UPDATE messages SET text=?, sealed=? WHERE n=?", (json.dumps(said), sealed, last["n"])
        )

    def _got(self, db, made: str, said: dict, now: float) -> None:
        for key, state in (("got", "got"), ("refused", "refused")):
            given = said.get(key)
            numbers = [n for n in given if type(n) is int and 0 < n < HIGHEST][:1000] if (
                type(given) is list) else []
            for seq in numbers:
                done = db.execute(
                    "UPDATE messages SET state=?, moved=?, sealed=NULL WHERE connection=? AND "
                    "way='out' AND seq=? AND state IN ('queued','sent') RETURNING kind",
                    (state, now, made, seq),
                ).fetchone()
                if done and state == "refused" and done[0] == TEXT:
                    self._lost(db, made, seq, now)

    def _lost(self, db, made: str, seq: int, now: float) -> None:
        db.execute(
            "INSERT INTO events(connection, ts, what, seq) VALUES(?,?,'lost',?)", (made, now, seq)
        )

    def _forget(self, db, made: str) -> None:
        """The numbers up to `seen_to` are all used up; of what is below it only texts are kept. A side
        that leaves gaps cannot make this grow: ABOVE rows are the most it holds above."""
        seen = db.execute("SELECT seen_to FROM connections WHERE id=?", (made,)).fetchone()[0]
        above = [
            r[0] for r in db.execute(
                "SELECT seq FROM messages WHERE connection=? AND way='in' AND seq>? ORDER BY seq",
                (made, seen),
            )
        ]
        if len(above) > ABOVE:
            seen = above[len(above) - ABOVE]
        for seq in above:
            if seq == seen + 1:
                seen = seq
        db.execute("UPDATE connections SET seen_to=? WHERE id=?", (seen, made))
        newest = db.execute(
            "SELECT MAX(seq) FROM messages WHERE connection=? AND way='in' AND kind IN (?,?)",
            (made, PAUSE, RESUME),
        ).fetchone()[0]
        db.execute(
            "DELETE FROM messages WHERE connection=? AND way='in' AND seq<=? AND "
            "state NOT IN ('held','taken') AND seq IS NOT ?", (made, seen, newest),
        )

    # What goes

    def outgoing(self, made: str) -> list[sqlite3.Row]:
        """What is to be given to the carrier now, in order."""
        now = self.clock()
        with self._open(make=True) as db, store.writing(db):
            row = self._row(db, made)
            db.execute(
                "UPDATE messages SET tried=? WHERE connection=? AND way='out' AND tried>?",
                (now, made, now + CLOCK_SLACK),
            )
            db.execute(
                "UPDATE messages SET made=? WHERE connection=? AND way='out' AND made>?",
                (now, made, now + CLOCK_SLACK),
            )
            old = db.execute(
                "UPDATE messages SET state='lost', moved=?, sealed=NULL WHERE connection=? AND "
                "way='out' AND state IN ('queued','sent') AND made<? RETURNING seq, kind",
                (now, made, now - LIFE_SECONDS),
            ).fetchall()
            for lost in old:
                if lost["kind"] == TEXT:
                    self._lost(db, made, lost["seq"], now)
            db.execute(
                "DELETE FROM messages WHERE connection=? AND way='out' AND kind!=? AND "
                "state NOT IN ('queued','sent')", (made, TEXT),
            )
            paused = row["paused_here"] or row["paused_there"]
            return db.execute(
                "SELECT n, seq, kind, sealed FROM messages WHERE connection=? AND way='out' AND "
                "sealed IS NOT NULL AND (state='queued' OR state='sent' AND tried<?) "
                "AND (kind!=? OR NOT ?) ORDER BY seq LIMIT 50",
                (made, now - AGAIN_SECONDS, TEXT, int(bool(paused))),
            ).fetchall()

    def gone(self, n: int, kind: str) -> None:
        """The carrier has it. A confirmation is itself never confirmed."""
        state = "done" if kind == GOT else "sent"
        now = self.clock()
        with self._open(make=True) as db:
            db.execute(
                "UPDATE messages SET state=CASE WHEN state='queued' THEN ? ELSE state END, tried=?, "
                "moved=CASE WHEN state='queued' THEN ? ELSE moved END WHERE n=?", (state, now, now, n),
            )

    def met(self, made: str, problem: str = "", look=None) -> None:
        """How the last try to reach the relay went."""
        now = self.clock()
        with self._open(make=True) as db:
            if problem:
                db.execute("UPDATE connections SET problem=? WHERE id=?", (problem, made))
                return
            was = db.execute(
                "SELECT problem, reached, peer_left FROM connections WHERE id=?", (made,)
            ).fetchone()
            seen = now - look.seen if look is not None and look.seen is not None else None
            left = int(bool(look and look.left))
            if was is None or (
                (was["problem"], was["peer_left"]) == ("", left)
                and 0 <= now - (was["reached"] or 0) < NOTED_SECONDS
            ):
                return
            db.execute(
                "UPDATE connections SET problem='', reached=?, peer_seen=COALESCE(?, peer_seen), "
                "peer_left=? WHERE id=?", (now, seen, left, made),
            )

    def left(self, made: str) -> None:
        with self._open(make=True) as db:
            db.execute("UPDATE connections SET keys=NULL, problem='' WHERE id=?", (made,))
            db.execute(
                "UPDATE messages SET sealed=NULL WHERE connection=? AND sealed IS NOT NULL", (made,)
            )


class Courier:
    """Goes to the relay and back for one connection. One at a time on this PC: whoever holds the
    connection's lock file, the harness while the run runs, else the page."""

    def __init__(self, links: Links, made: str, *, arrived: Callable[[], None] = lambda: None):
        self.links, self.made, self.arrived = links, made, arrived
        self._carrier, self._for = None, None

    def close(self) -> None:
        if self._carrier is not None:
            self._carrier.close()
            self._carrier = None

    def _go(self, row):
        token = store.unpack(row["keys"])["token"]
        if self._carrier is None or self._for != token:
            self.close()
            self._carrier = self.links.transport(row["relay"], row["room"], token)
            self._for = token
        return self._carrier

    def work(self, wait: float = 0.0) -> bool:
        """Once there and back. False when there is nothing more to do for this connection, ever.
        Unreachable or Closed: it did not work, and the connection says so."""
        links = self.links
        row = links.row(self.made)
        if row is None or row["keys"] is None:
            return False
        with file_lock(links.folder / f"{self.made}.lock", 0.0) as mine:
            if not mine:
                return True
            try:
                if row["state"] == ENDED:
                    return self._goodbye(row)
                self._there_and_back(row, wait)
            except (Unreachable, Closed) as e:
                if isinstance(e, Closed) and row["state"] == INVITED:
                    links.over(self.made, INVITED, "expired")
                    return False
                links.met(self.made, str(e))
                raise
            except (OSError, ValueError, KeyError) as e:
                links.met(self.made, "The keys of this connection cannot be read on this PC.")
                raise Unreachable(type(e).__name__) from None
        return True

    def _there_and_back(self, row, wait: float) -> None:
        links, carrier = self.links, self._go(row)
        sent, gone = False, None
        try:
            sent = self._put_all(carrier)
        except Closed as e:  # the other side has left: its last word may still wait here
            gone = e
        look = carrier.look(0.0 if sent or gone else wait)
        links.met(self.made, look=look)
        came = False
        for parcel in look.parcels:
            if links.take_in(self.made, parcel.body) not in ("refused", "again"):
                came = True
        if look.parcels:
            carrier.taken([p.key for p in look.parcels])
        if came:
            self.arrived()
        now = links.row(self.made)
        if look.left and not look.parcels and now is not None and now["state"] == JOINING:
            links.over(self.made, JOINING, "refused")
            return
        if gone and not look.parcels:
            raise gone
        if look.parcels and now is not None and now["state"] != ENDED:
            with contextlib.suppress(Closed):  # left meanwhile: the next look finds its last word
                self._put_all(carrier)

    def _put_all(self, carrier) -> bool:
        sent = False
        for message in self.links.outgoing(self.made):
            carrier.put(message["sealed"])
            self.links.gone(message["n"], message["kind"])
            sent = True
        return sent

    def _goodbye(self, row) -> bool:
        """The last word to the other side, then this side leaves the relay for good."""
        links = self.links
        if links.clock() - (row["ended"] or 0) < LIFE_SECONDS:
            carrier = self._go(row)
            with contextlib.suppress(Closed):  # the other side has left before: nobody to tell it
                self._put_all(carrier)
            with contextlib.suppress(Closed):
                carrier.leave()
        links.left(self.made)
        return False


class Rounds:
    """The courier's own thread: again and again until `end`, never faster than it should be, and
    slower while the relay cannot be reached."""

    PAUSE, LONGEST = 2.0, 300.0

    def __init__(self, courier: Courier, *, wait: float = 8.0, every: float = 0.5,
                 allowed: Callable[[], bool] = lambda: True,
                 log: Callable[[str], None] = lambda text: None):
        self.courier, self.wait, self.every, self.allowed, self.log = courier, wait, every, allowed, log
        self._done, self._now = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="peer", daemon=True)
            self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def kick(self) -> None:
        self._now.set()

    def end(self, wait: float = 0.3) -> None:
        self._done.set()
        self._now.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(wait)

    def _rest(self, seconds: float) -> None:
        self._now.wait(seconds)
        self._now.clear()

    def _run(self) -> None:
        fails, said = 0, ""
        try:
            while not self._done.is_set():
                if not self.allowed():
                    self._done.wait(1.0)
                    continue
                try:
                    if not self.courier.work(self.wait):
                        return
                    if said:
                        self.log("the connection to the other AI's relay works again")
                    fails, said = 0, ""
                    self._rest(self.every)
                except Exception as e:  # nothing of this may ever end or hold up a run
                    words = str(e) if isinstance(e, (Unreachable, Closed)) else type(e).__name__
                    if words != said:
                        said = words
                        self.log(f"the connection to the other AI's relay: {words}")
                    fails += 1
                    self._rest(min(self.LONGEST, self.PAUSE * 2 ** min(fails, 10)))
        finally:
            self.courier.close()
