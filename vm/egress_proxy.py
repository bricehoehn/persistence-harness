"""The only way from the model's virtual machine to the internet, and the wall around it.

The model's machine runs with QEMU's user network in restricted mode: no packet from it
goes anywhere. Its one road out is this proxy on the host, reached through an
ssh remote forward that this program holds open: inside the machine,
127.0.0.1:3128 leads here. It speaks HTTP (CONNECT and plain requests) and
SOCKS5 (CONNECT only), resolves names itself on public DNS, and connects only to
public unicast IPv4 addresses, through the PC's main network adapter. It refuses:
  - loopback, private, link-local, shared (CGNAT, Tailscale), multicast, reserved
    and other non-global IPv4 ranges, 25.0.0.0/8 (Hamachi on this PC), and any
    range given with --block;
  - this home's own public address (asked of two independent services every
    60 seconds; while it has been unknown for over 3 minutes, everything);
  - every address of this PC's own adapters (learned every 60 seconds), even one that
    is a public internet address: a second wall beside the ranges above, which already
    refuse loopback and the private addresses this PC has today (the firewall's
    127.0.0.0/8 entry does not filter this proxy's own loopback, so these checks are
    what closes it);
  - the relays through which the harness speaks with AIs in other harnesses, by name and by
    address (relay_wall.py); everything, while it is not known which they are;
  - the server of the run's own model, by name and by address, when it is on the internet
    (relay_wall.py too);
  - every IPv6 address, port 25, and any destination whose route would leave
    through another adapter (such as a VPN's route to it);
  - everything, while the way out to the internet leaves through any adapter but the main
    one it started with (a VPN's full-tunnel default route, another network taking over, the
    main adapter gone): it is never adopted (Uplink.check_way_out);
  - everything, when its connection log cannot be written, is full for the day (which
    the caps keep it from being), or the disk is nearly full (the reason goes to the
    host log);
  - everything, while the owner has the internet of this machine switched off, or the
    switch cannot be read (Switch, below): what is open is cut at once, and a new proxy
    begins closed until it has read "on". Where nothing gets out for any of these reasons,
    the machine is told the same two words (NO_CONNECTION), as when there is no connection;
  - more than its rate caps (Caps, below): new connections a minute and an hour,
    different addresses an hour, connections to the mail-submission ports an hour
    and a day, bytes sent out in 24 hours, and names looked up a minute. They are
    counted over sliding windows of what it carried (never of what it refused),
    checked before a connection is opened (or a name looked up), and counted again
    from its own log when it starts, so a reboot of the model's machine (which starts a new
    proxy) does not reset them. A refusal says which cap and from when connections
    are carried again; past the byte cap, a connection sending more is closed.
Every connection gets an "open" record before a byte is passed (and before it is
dialled), a "connected" record once it has connected (or a "failed" one), and a "close"
record with its sizes; bytes are recorded before they are sent ("sent" records, each
taking SENT_RESERVE ahead). Refusals (requests it cannot read or will not carry, names
and addresses it refuses, SOCKS commands other than CONNECT, connections closed because
every slot was taken), and connections dropped before anything was carried, go to a file
of their own, grouped by category with every distinct destination named (Refusals), with
a budget of their own, so no flood of them can fill the connection log (past that budget
they are counted, the count written at least every minute, and each destination still
named the first time it is met that day: RefusedFile). Each destination is written at its
first refusal, so ending the proxy loses at most counts. The program ends itself when
the QEMU process it serves (--qemu-pid) is gone, and the ssh tunnel it holds is
in a Job Object, so the tunnel dies with it. Listens on 127.0.0.1 only, and says on which
port, and which process it is, in proxy-port.json in its log folder (PORT_FILE). Run with -I.

    python -I egress_proxy.py --log-dir <machine>\\logs\\egress --cafile <CA file> \\
        --qemu-pid <pid> --tunnel --ssh-key <machine>\\keys\\harness_ed25519 \\
        --known-hosts <machine>\\keys\\known_hosts --ssh-port <port>
    (supervise.py runs it like this when the machine is started with -Internet)
    python -I egress_proxy.py --selftest
"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import http.client
import ipaddress
import itertools
import json
import math
import os
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from collections import OrderedDict, deque
from contextlib import AbstractContextManager, contextmanager, nullcontext, suppress
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional
from urllib.parse import urlsplit








@dataclass(frozen=True)
class Caps:
    connections_per_minute: int = 300
    connections_per_hour: int = 6000
    addresses_per_hour: int = 1000
    mail_connections_per_hour: int = 30
    mail_connections_per_day: int = 200
    gb_out_per_day: float = 5
    lookups_per_minute: int = 300

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            whole = f.name != "gb_out_per_day"
            if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) \
                    or not value > 0 or not math.isfinite(value):
                raise ValueError(f"{f.name} must be a {'whole ' if whole else ''}number above 0, "
                                 f"not {value!r}")

    @property
    def bytes_out_per_day(self) -> int:
        return int(self.gb_out_per_day * 10**9)

    def flags(self) -> list[str]:
        """The command-line flags that give the proxy these caps."""
        return [part for name, value in asdict(self).items()
                for part in (f"--{name.replace('_', '-')}", format(value, ".15g")
                             if isinstance(value, float) else str(value))]


MAIL_PORTS = (465, 587, 2525)
_CAP_LINE = re.compile(r"\$cap(\w+)\s*=\s*([0-9][0-9_.]*)\s*(#.*)?", re.IGNORECASE)


def caps_in_force(config: Path) -> Caps:
    """Caps(), with each value that config.ps1 sets in its place: a line such as
    `$CapConnectionsPerMinute = 250` (the field's name in capitals, without
    underscores, after $Cap; in any case, as PowerShell reads a name). A cap is only
    ever lowered there: ValueError for a value above its default, and for a $Cap line
    that cannot be read."""
    names = {"".join(w.capitalize() for w in f.name.split("_")).lower(): f for f in fields(Caps)}
    given: dict = {}
    for line in Path(config).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line.lower().startswith("$cap"):
            continue
        m = _CAP_LINE.fullmatch(line)
        if not m or m.group(1).lower() not in names:
            raise ValueError(f"{config}: the line {line[:80]!r} is not one of the caps "
                             f"({', '.join('$Cap' + n for n in names)}) set to a number")
        f = names[m.group(1).lower()]
        try:
            given[f.name] = (float if f.name == "gb_out_per_day" else int)(m.group(2))
        except ValueError:
            raise ValueError(f"{config}: {line[:80]!r}: {m.group(2)!r} is not a "
                             f"{'number' if f.name == 'gb_out_per_day' else 'whole number'}") from None
        if given[f.name] > f.default:
            raise ValueError(f"{config}: {line[:80]!r}: a cap is only ever lowered there, and "
                             f"{f.name} is {f.default:g} at most")
    return Caps(**given)


GUEST_PORT = 3128
PUBLIC_DNS = ("1.1.1.1", "9.9.9.9")
ADDRESS_SOURCES = (("1.1.1.1", "/cdn-cgi/trace"),
                   ("checkip.amazonaws.com", "/"))
BLOCKED_PORTS = {25}
ALWAYS_BLOCKED = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "224.0.0.0/4", "240.0.0.0/4",
    "25.0.0.0/8",
)]
VPN_RANGES = [ipaddress.ip_network(n) for n in ("25.0.0.0/8", "100.64.0.0/10")]
METHODS = {"CONNECT", "GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"}
NEGOTIATE_TIMEOUT = 20
CONNECT_TIMEOUT = 15
IDLE_TIMEOUT = 3600
LET_GO_SECONDS = 60
MAX_HEAD = 16384
MAX_CLIENTS = 256
REFRESH_EVERY = 60
ADDRESS_STALE = 180
FIELD_MAX = 255







LOG_DAY_CAP = 200 * 2**20
FREE_FLOOR = 5 * 2**30



REFUSED_DAY_CAP = 20 * 2**20
REFUSED_TOTAL_CAP = 300 * 2**20


class Refused(Exception):
    """The destination is not allowed; the message says why, in plain words, for
    the host's log. `shown` is what the machine is answered: it is read inside the model's
    machine (curl, the model's browser), so it never names the host's side or the log."""

    def __init__(self, reason: str, shown: Optional[str] = None, category: str = "address"):
        super().__init__(reason)
        self.shown = shown or f"not allowed: {reason}"
        self.category = category






NO_CONNECTION = "no connection"
NO_CONNECTION_STATUS, NETWORK_UNREACHABLE = 500, 3
STATUS_WORDS = {403: "Forbidden", NO_CONNECTION_STATUS: "No connection"}


def failure_words(e: BaseException) -> str:
    """A failed connection in words that hold nothing of the host's own error text."""
    if isinstance(e, ConnectionRefusedError):
        return "could not connect: the connection was refused"
    if isinstance(e, (TimeoutError, asyncio.TimeoutError, socket.timeout)):
        return "could not connect: timed out"
    if isinstance(e, socket.gaierror) or getattr(e, "errno", None) in (
            51, 65, 101, 113, 10051, 10065) or getattr(e, "winerror", None) in (10051, 10065):
        return "could not connect: the address could not be reached"
    return "could not connect: failed"






SWITCH_FILE = "internet.json"
START_FILE = Path("run") / "start-authorized.json"

SWITCH_ANSWER = "internet-state.json"
SWITCH_BYTES = 4096
SWITCH_SECONDS = 0.25
UNREAD_SECONDS = 1.0
CUT_SECONDS = 5.0
OFF = "internet off"
SWITCHED_OFF = "the internet of this machine is switched off"
_SWITCH_ID = re.compile("[0-9a-f]{32}")


def read_switch(raw: bytes) -> dict:
    """SWITCH_FILE's content: "on", "id" (the number of this switching) and "run" (the id of the
    run it is for, "" on a machine with one run). ValueError for anything else."""
    said = json.loads(raw.decode("ascii")) if len(raw) <= SWITCH_BYTES else None
    if not isinstance(said, dict) or said.keys() != {"on", "id", "run"} \
            or type(said["on"]) is not bool or not isinstance(said["id"], str) \
            or not _SWITCH_ID.fullmatch(said["id"]) or not isinstance(said["run"], str) \
            or not _SWITCH_ID.fullmatch(said["run"] or "0" * 32):
        raise ValueError("not a switch")
    return said


class Switch:
    """Whether anything is let out. Closed until "on" has been read, and closed again when the
    file goes, cannot be read for UNREAD_SECONDS, or says anything but "on"."""

    def __init__(self, path: Path | None, clock: Callable[[], float] = time.monotonic):
        self.path, self.clock = path, clock
        self.on, self.id, self.run = False, "", ""
        self.why, self.category = "the switch of the internet was not read yet", "for now"
        self._read_at = float("-inf")

        self._sending = threading.Lock()

    def look(self) -> bool:
        """Read it. Whether what it says is another switching than before."""
        before = self.on, self.id
        try:
            with open(self.path, "rb") as f:
                said = read_switch(f.read(SWITCH_BYTES + 1))
        except (OSError, ValueError) as e:
            held = isinstance(e, OSError) and not isinstance(e, FileNotFoundError)
            if not (held and self.clock() - self._read_at < UNREAD_SECONDS):
                self._set(False, "", f"the switch of the internet could not be read "
                                     f"({type(e).__name__}), so nothing is let out", "for now")
        else:
            self._read_at = self.clock()
            self.run = said["run"]
            self._set(said["on"], said["id"], SWITCHED_OFF, OFF)
        return (self.on, self.id) != before

    def _set(self, on: bool, number: str, why: str, category: str) -> None:
        with self._sending:
            self.on, self.id, self.why, self.category = on, number, why, category

    def check(self) -> None:
        if not self.on:
            raise Refused(self.why, shown=NO_CONNECTION, category=self.category)

    @contextmanager
    def sending(self) -> Iterator[None]:
        """Around the sending of one lookup, in its thread: Refused when it is off."""
        with self._sending:
            self.check()
            yield


def cut_off(writer: asyncio.StreamWriter) -> None:
    """End a connection hard: what it still held, here or in Windows, is thrown away. The socket
    itself is closed here: asyncio would first say that nothing more follows (shutdown), and Windows
    then delivers all it holds, however long that takes."""
    held = getattr(writer.get_extra_info("socket"), "_sock", None)
    writer.transport.abort()
    if held is not None:
        with suppress(OSError):
            held.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii" if sys.platform == "darwin" else "hh", 1, 0))
            held.close()


_TCP_INFO = 0xD8000027


def confirmed(writer: asyncio.StreamWriter) -> Optional[int]:
    """How many bytes sent on this connection the far side has confirmed. What Windows still holds
    is not among them, nor what is under way. None: the connection is over, or cannot be asked."""
    if sys.platform == "darwin":
        try:
            sock = writer.get_extra_info("socket")
            return 0 if sock.getsockopt(socket.SOL_SOCKET, 0x1024) else sys.maxsize
        except OSError:
            return None
    info, got = ctypes.create_string_buffer(88), ctypes.c_ulong(0)
    failed = ctypes.windll.ws2_32.WSAIoctl(
        ctypes.c_size_t(writer.get_extra_info("socket").fileno() & (2**64 - 1)),
        ctypes.c_ulong(_TCP_INFO),
        ctypes.byref(ctypes.c_ulong(0)), 4, info, len(info), ctypes.byref(got), None, None)
    if failed or not any(info[:4]):
        return None
    under_way, = struct.unpack_from("<I", info, 28)
    out, = struct.unpack_from("<Q", info, 48)
    again, = struct.unpack_from("<I", info, 68)
    return out - again - under_way


async def send_end(writer: asyncio.StreamWriter, sent: int, other: asyncio.Task) -> None:
    """Say that nothing more follows the `sent` bytes, once the far side has confirmed them all: after
    that word Windows could not be kept from delivering what it holds. Until then `cut` can
    throw it away. A far side that confirms nothing more is cut off: after IDLE_TIMEOUT, or after
    LET_GO_SECONDS once the `other` way, from it to the model, has ended."""
    last, since, pause = None, time.monotonic(), 0.005
    while (taken := confirmed(writer)) is not None and taken < sent:
        if taken != last:
            last, since = taken, time.monotonic()
        if time.monotonic() - since > (LET_GO_SECONDS if other.done() else IDLE_TIMEOUT):
            cut_off(writer)
            return
        await asyncio.sleep(pause)
        pause = min(2 * pause, SWITCH_SECONDS)
    if taken is None:
        cut_off(writer)
    elif writer.can_write_eof():
        writer.write_eof()




MINUTE, HOUR, DAY = 60, 3600, 86400




SENT_RESERVE = 4 * 2**20


BYTE_ROOM = 64 * 2**10
REFUSAL_LOG_SECONDS = 10
CUT_BYTES = "closed: the cap on bytes sent out in 24 hours was reached"


class Capped(Refused):
    """A rate cap is reached. The message is what the machine is answered too: which
    cap, and from when connections are carried again (no host name, nothing of the log)."""

    def __init__(self, cap: str, text: str):
        super().__init__(text, shown=f"not carried: {text}")
        self.cap = cap


class _Window:
    """The times of carried connections within a sliding window. Never holds more than
    `cap` times: once it is full, nothing more is carried until the oldest has left."""

    def __init__(self, cap: int, seconds: int):
        self.cap, self.seconds = cap, seconds
        self.times: deque[float] = deque(maxlen=cap)

    def full_until(self, now: float) -> Optional[float]:
        """When it has room again, if it is full now; else None."""
        while self.times and self.times[0] <= now - self.seconds:
            self.times.popleft()
        return self.times[0] + self.seconds if len(self.times) >= self.cap else None

    def add(self, t: float) -> None:
        self.times.append(t)


def _coverage(record: dict) -> int:
    """Seconds after the stamp for which a new reservation can still be used."""
    seconds = record.get("coverage")
    return seconds if type(seconds) is int and 0 <= seconds <= MINUTE else 0


class Limiter:
    """The rate caps (Caps), counted in memory over sliding windows. Only what is carried
    is counted, never a refused attempt, so no cap holds for longer than its own window
    after the last thing it counted. Every structure is bounded: each window holds at
    most its cap, the addresses at most their cap, and the bytes are kept per minute for
    24 hours (at most 1,442 entries), however many attempts are made.

    `clock` measures the windows (monotonic); `wall` is the time of day the machine is
    told; `record` writes a "sent" record (it raises OSError when it cannot)."""

    def __init__(self, caps: Caps, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time,
                 record: Callable[[dict], None] = lambda r: None, zone: str = "UTC"):
        self.caps, self.clock, self.wall, self.record = caps, clock, wall, record
        self.zone = shown_zone(zone)
        self.minute = _Window(caps.connections_per_minute, MINUTE)
        self.hour = _Window(caps.connections_per_hour, HOUR)
        self.mail_hour = _Window(caps.mail_connections_per_hour, HOUR)
        self.mail_day = _Window(caps.mail_connections_per_day, DAY)
        self.addresses: OrderedDict[str, float] = OrderedDict()
        self.sent: deque[list[int]] = deque()
        self.sent_total = 0
        self.reserved = 0
        self._booking = ""
        self._settlement: dict = {}
        self.lookups = _Window(caps.lookups_per_minute, MINUTE)
        self.zone_file: Optional[Path] = None
        self._zone_seen: tuple = (None, self.zone)



    def check(self, ip: Optional[str], port: int) -> None:
        """Capped if a connection to ip:port may not be carried now. With no ip (before
        the name is looked up), every cap but the one on different addresses."""
        now, c = self.clock(), self.caps
        ports = _listed(MAIL_PORTS)
        reached: list[tuple[float, str, str]] = []
        for window, cap, what in (
                (self.minute, "connections a minute",
                 f"{c.connections_per_minute:,} connections have been opened in the last minute"),
                (self.hour, "connections an hour",
                 f"{c.connections_per_hour:,} connections have been opened in the last hour"),
                *(((self.mail_hour, "mail connections an hour",
                    f"{c.mail_connections_per_hour:,} connections to the mail ports {ports} have "
                    f"been opened in the last hour"),
                   (self.mail_day, "mail connections a day",
                    f"{c.mail_connections_per_day:,} connections to the mail ports {ports} have "
                    f"been opened in the last 24 hours")) if port in MAIL_PORTS else ())):
            until = window.full_until(now)
            if until is not None:
                reached.append((until, cap, what))
        self._forget_addresses(now)
        if ip is not None and ip not in self.addresses \
                and len(self.addresses) >= c.addresses_per_hour:
            reached.append((next(iter(self.addresses.values())) + HOUR, "addresses an hour",
                            f"connections have gone to {c.addresses_per_hour:,} different "
                            f"addresses in the last hour"))
        until = self._sent_full_until(now)
        if until is not None:
            what = (
                "the remaining 24-hour allowance for outgoing data is too low for a new "
                f"connection (limit {c.gb_out_per_day:g} GB)"
            )
            reached.append((until, "bytes out a day", what))
        if not reached:
            return
        until, cap, what = max(reached)
        whom = ("connections to these ports" if cap.startswith("mail") else
                "connections to other addresses" if cap == "addresses an hour" else "connections")
        raise Capped(cap, f"{what}; {whom} are carried again from {self._when(until, now)}")

    def check_lookup(self) -> None:
        """Capped if a name may not be looked up on public DNS now (one not in the cache)."""
        now = self.clock()
        until = self.lookups.full_until(now)
        if until is not None:
            raise Capped("names looked up a minute",
                         f"{self.caps.lookups_per_minute:,} names have been looked up in the last "
                         f"minute; names are looked up again from {self._when(until, now)}")

    def take_lookup(self) -> None:
        """Count a name about to be looked up (whatever the answer). Right after
        check_lookup, with no await between them. Recorded in the log first ("lookup"),
        so a new start counts it again (`replay`); raises OSError when that record cannot
        be written (nothing is counted then, and the name is not looked up)."""
        self.record({"event": "lookup"})
        self.lookups.add(self.clock())

    def take(self, ip: str, port: int) -> None:
        """Count a connection that is being carried. Call right after check, with no
        await between them, so nothing else can slip in."""
        self._take(self.clock(), ip, port)

    def _take(self, t: float, ip: str, port: int) -> None:
        self.minute.add(t)
        self.hour.add(t)
        if port in MAIL_PORTS:
            self.mail_hour.add(t)
            self.mail_day.add(t)
        self.addresses[ip] = t
        self.addresses.move_to_end(ip)
        while len(self.addresses) > self.caps.addresses_per_hour:
            self.addresses.popitem(last=False)

    def _forget_addresses(self, now: float) -> None:
        while self.addresses and next(iter(self.addresses.values())) <= now - HOUR:
            self.addresses.popitem(last=False)



    def send(self, n: int) -> bool:
        """Count n bytes about to be sent out. False, with nothing counted, when they
        would take the last 24 hours past the cap: the connection is then closed.
        They are recorded before they go: from what a "sent" record took ahead, or a new
        one (SENT_RESERVE, or n when larger, never past the cap) written first. Raises
        OSError when that record cannot be written (nothing is counted then)."""
        now = self.clock()
        self._forget_sent(now)
        if n <= self.reserved:
            self.reserved -= n
            return True
        need = n - self.reserved
        room = self.caps.bytes_out_per_day - self.sent_total
        if need > room:
            return False
        ahead = min(max(SENT_RESERVE, need), room)
        booking = secrets.token_hex(12)
        self.record(
            {
                "event": "sent",
                "bytes": ahead,
                "booking": booking,
                "coverage": math.ceil(MINUTE - now % MINUTE),
                **self._settlement,
            }
        )
        self._settlement = {}
        self._booking = booking
        self._add_sent(now, ahead)
        self.reserved += ahead - n
        return True

    def _add_sent(self, t: float, n: int) -> None:
        minute = int(t // MINUTE)
        if self.sent and self.sent[-1][0] >= minute:
            self.sent[-1][1] += n
        else:
            self.sent.append([minute, n])
        self.sent_total += n

    def _forget_sent(self, now: float) -> None:


        if self.reserved and self.sent[-1][0] < now // MINUTE:
            self._settlement = {"settles": self._booking, "unused": self.reserved}
            self.sent[-1][1] -= self.reserved
            self.sent_total -= self.reserved
            self.reserved = 0

        while self.sent and (self.sent[0][0] + 1) * MINUTE + DAY <= now:
            self.sent_total -= self.sent.popleft()[1]

    def _sent_full_until(self, now: float) -> Optional[float]:
        """When at least BYTE_ROOM is left under the byte cap again, if it is not now."""
        self._forget_sent(now)
        ceiling = self.caps.bytes_out_per_day - min(BYTE_ROOM, self.caps.bytes_out_per_day // 2)
        left = self.sent_total - self.reserved
        if left <= ceiling:
            return None
        for minute, n in self.sent:
            left -= n
            if left <= ceiling:
                break
        return (minute + 1) * MINUTE + DAY



    def replay(self, records: Iterable[dict]) -> int:
        """Count again what the log says was carried in the last 24 hours: its "open"
        records (connections), "sent" records (bytes) and "lookup" records (names looked
        up on public DNS, of the last minute), oldest first, each with its
        time of day as "at" (seconds since the epoch). A log time is a whole second, so
        each is taken as the end of its second: a window never ends early. How many
        records were counted."""
        now, wall, counted = self.clock(), self.wall(), 0
        previous = None
        for r in records:
            try:
                end = float(r["at"]) + 1
                if r["event"] == "sent":
                    end += _coverage(r)
                t = min(now, now - (wall - end))
                if t <= now - DAY:
                    continue
                if r["event"] == "open":
                    self._take(t, str(r["ip"]), int(r["port"]))
                elif r["event"] == "sent":
                    previous = self._replay_booking(t, r, previous)
                elif r["event"] == "lookup":
                    if t > now - MINUTE:
                        self.lookups.add(t)
                else:
                    continue
            except (KeyError, ValueError, TypeError):
                continue
            counted += 1
        return counted

    def _replay_booking(self, t: float, record: dict, previous: tuple | None) -> tuple:
        """Only an explicit settlement of the preceding booking releases credit."""
        amount = int(record["bytes"])
        unused = record.get("unused")
        if (
            previous
            and previous[0]
            and previous[0] == record.get("settles")
            and type(unused) is int
            and 0 < unused < previous[1]
        ):
            self.sent[-1][1] -= unused
            self.sent_total -= unused
        self._add_sent(t, amount)
        return record.get("booking"), amount

    def _when(self, until: float, now: float) -> str:
        """The time of day of `until`, rounded up to the second, in the zone the harness
        shows times in, with its offset marked as the harness marks it ("14:03:07 UTC-6";
        with the date when it is not today's there)."""
        today, at = self.wall(), math.ceil(self.wall() + (until - now))
        zone = self._zone()
        moment, day = shown_moment(at, zone), shown_moment(today, zone)
        mark = zone_mark(moment)
        if moment.date() == day.date():
            return f"{moment:%H:%M:%S} {mark}"
        return f"{moment:%Y-%m-%d %H:%M:%S} {mark}"

    def _zone(self) -> Optional[tzinfo]:
        """The zone the life now running shows times in, as `zone_file` says (written
        by Start the model.cmd and start.ps1, so a machine already running follows the life
        started on it); the zone given at start when there is no such file or it cannot
        be read."""
        if self.zone_file is None:
            return self.zone
        try:
            stamp = self.zone_file.stat().st_mtime_ns
            if stamp != self._zone_seen[0]:
                name = self.zone_file.read_text(encoding="utf-8-sig").strip()
                self._zone_seen = (stamp, shown_zone(name))
            return self._zone_seen[1]
        except (OSError, ValueError):
            return self.zone







LOCAL_ZONE = "local"
_PROJECT_ZONES = (Path(__file__).resolve().parent.parent / ".venv" / "Lib" / "site-packages"
                  / "tzdata" / "zoneinfo")


def shown_zone(name: str) -> Optional[tzinfo]:
    """The zone for a shown_timezone value: None for "local"; ValueError if unknown."""
    if name == LOCAL_ZONE:
        return None
    if name == "UTC":
        return timezone.utc
    import zoneinfo
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        pass
    try:
        with open(_PROJECT_ZONES.joinpath(*name.split("/")), "rb") as f:
            return zoneinfo.ZoneInfo.from_file(f, key=name)
    except (OSError, ValueError) as e:
        raise ValueError(f"unknown time zone {name!r}: {e}") from None


def shown_moment(ts: float, zone: Optional[tzinfo]) -> datetime:
    if zone is None:
        return datetime.fromtimestamp(ts, timezone.utc).astimezone()
    return datetime.fromtimestamp(ts, zone)


def zone_mark(moment: datetime) -> str:
    minutes = round(moment.utcoffset().total_seconds() / 60)
    if not minutes:
        return "UTC"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{'+' if minutes > 0 else '-'}{hours}" + (f":{rest:02d}" if rest else "")


def _listed(items: Iterable) -> str:
    """465, 587 and 2525"""
    words = [str(i) for i in items]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


GROUP_DESTINATIONS = 32
REASON_KEPT = 160


class Refusals:
    """Every refusal, and every connection dropped before anything was carried, in a
    file of its own (RefusedFile), grouped by category (a small fixed set: "port",
    "address", "ipv6", "name", "localhost", "for now", "lookup failed", a cap's name,
    "unreadable request", "request form", "socks command", "all slots taken",
    "dropped: …", among them "dropped: closed without a request": no byte came). Within a category's group (REFUSAL_LOG_SECONDS from its first
    refusal), the first refusal to each distinct destination (host and port) is written at
    once, with its details, as is the first of the group; the others are only counted, each
    destination's count kept, and written in one "repeated" record ("repeats", and
    "destinations" with how many MORE times each was refused) when the group ends (`flush`,
    every REFUSAL_LOG_SECONDS on a timer, when the next comes, and when the proxy ends:
    `close`). When a group already names GROUP_DESTINATIONS destinations and another one
    comes, the group is written at once and that one starts the next. So every destination
    is on disk from its first refusal: no destination is ever left out between others of
    its category, nor lost when the proxy is ended by force (then only counts of repeats
    since the last flush are lost). Memory: one group per category, each naming at most
    GROUP_DESTINATIONS. A refusal never stops anything when it cannot be written."""

    def __init__(self, out: "RefusedFile", clock: Callable[[], float] = time.monotonic):
        self.out, self.clock = out, clock

        self.open: dict[str, list] = {}

    def refused(self, record: dict, category: str) -> None:
        now = self.clock()
        group = self.open.get(category)
        where = (record.get("host"), record.get("port"))
        if group is not None and now - group[0] < REFUSAL_LOG_SECONDS:
            named = group[3]
            if where[0] is None or where in named:
                group[1] += 1
                group[2] = record
                if where[0] is not None:
                    named[where][0] += 1
                return
            if len(named) < GROUP_DESTINATIONS:
                named[where] = [0, str(record.get("reason", ""))[:REASON_KEPT]]
                self.out.note({**record, "category": category})
                return
        if group is not None:
            self._repeats(category, group)
        named = {} if where[0] is None else {where: [0, str(record.get("reason", ""))[:REASON_KEPT]]}
        self.open[category] = [now, 0, record, named]
        self.out.note({**record, "category": category})

    def flush(self, everything: bool = False) -> None:
        """The groups whose time is over (every group, with `everything`) written; then the
        refusals' file's own count past its limit, when due."""
        now = self.clock()
        for category, group in list(self.open.items()):
            if everything or now - group[0] >= REFUSAL_LOG_SECONDS:
                self._repeats(category, group)
                del self.open[category]
        self.out.tick()

    def close(self) -> None:
        """Everything still held written: the proxy is ending. Never raises."""
        try:
            self.flush(everything=True)
            self.out.close()
        except Exception:
            pass

    def _repeats(self, category: str, group: list) -> None:
        if group[1]:
            record = {**group[2], "event": "repeated", "category": category, "repeats": group[1],
                      "destinations": [
                          {"host": str(host)[:FIELD_MAX], "port": port, "times": times,
                           "reason": reason}
                          for (host, port), (times, reason) in group[3].items() if times]}
            self.out.note(record)


PAST_LIMIT_EVERY = 60
PAST_LIMIT_NAMED = 1000
PLACES = ("this PC", "local networks", "elsewhere")


def place_of(record: dict, own: Iterable = ()) -> str:
    """Where a refused attempt was going, in one of PLACES: this PC (loopback, 0.0.0.0,
    localhost, one of `own`, this PC's own addresses), local networks (any other address that
    is not a public internet one, IPv6 included), or elsewhere (public addresses, names)."""
    if record.get("category") == "localhost":
        return PLACES[0]
    for value in (record.get("refused_ip"), record.get("host")):
        try:
            ip = ipaddress.ip_address(str(value))
        except ValueError:
            continue
        if ip.is_loopback or ip.is_unspecified or ip in own:
            return PLACES[0]
        if ip.version != 4 or not ip.is_global or any(ip in n for n in ALWAYS_BLOCKED):
            return PLACES[1]
        return PLACES[2]
    return PLACES[2]


class RefusedFile:
    """The refusals' own file per day (refused-<date>.jsonl), at most REFUSED_DAY_CAP a
    day, and the oldest files deleted to keep them all under REFUSED_TOTAL_CAP. Never in the
    way of the connection log.
    Past the day's limit a refusal is counted, and its destination named the first time it
    is met that day: a "not written" record (outside the limit) is written at once for the
    first refusal past it and for every destination not named yet past it (at most
    PAST_LIMIT_NAMED a day for each place, PLACES, so a flood of decoys elsewhere or on the
    local networks cannot use up the room of this PC's own; past that the place's count of
    those not named), and otherwise with the count at most every PAST_LIMIT_EVERY seconds
    (`tick`, from the timer) and when the proxy ends (`close`). Each such record holds the
    refusals since the one before ("refusals"), the day's count past the limit, and the
    destinations it names for the first time. So at most PAST_LIMIT_EVERY seconds of counts
    can be lost if the proxy is ended by force; no destination named. Bounded: about 1,440
    count records and 3 x PAST_LIMIT_NAMED destinations a day. `place` gives a record's place."""

    def __init__(self, folder: Path, place: Callable[[dict], str] = place_of,
                 clock: Callable[[], float] = time.monotonic):
        self.folder, self.place, self.clock = folder, place, clock
        self.mark: dict = {}
        self.on_limit: Callable[[dict], None] = lambda _event: None
        folder.mkdir(parents=True, exist_ok=True)
        self.day = ""
        self._past_reset()

    def _past_reset(self) -> None:
        self.unwritten = 0
        self.dropped = 0
        self.notified = False
        self.pc_ports: set[int] = set()
        self.past_total = 0
        self.past_named: dict[str, set] = {p: set() for p in PLACES}
        self.past_unnamed: dict[str, int] = {p: 0 for p in PLACES}
        self.past_written_at: Optional[float] = None

    def note(self, record: dict) -> None:
        try:
            day = time.strftime("%Y-%m-%d")
            path = self.folder / f"refused-{day}.jsonl"
            if day != self.day:
                if self.day and (self.unwritten or self.dropped):
                    self._past(self.folder / f"refused-{self.day}.jsonl", [])
                self.day = day
                self._past_reset()
                self._prune()
            full = path.exists() and path.stat().st_size >= REFUSED_DAY_CAP
            if not full:
                self._write(path, record)
            self._notify(path, full)
            if not full:
                return
            n = record.get("repeats", 1) if record.get("event") == "repeated" else 1
            n = n if isinstance(n, int) and n > 0 else 1
            category = record.get("category", "")
            if record.get("event") == "dropped" or category.startswith("dropped:"):
                self.dropped += n
            else:
                self.unwritten += n
                self.past_total += n
            new = []
            if record.get("host") and record.get("event") != "repeated":
                place = self.place(record)
                place = place if place in PLACES else PLACES[2]
                key = (str(record["host"])[:FIELD_MAX], record.get("port"))
                if key not in self.past_named[place]:
                    if self._name_destination(place, key[1]):
                        self.past_named[place].add(key)
                        new.append({"host": key[0], "port": key[1], "place": place,
                                    "category": str(record.get("category", ""))[:FIELD_MAX]})
                    else:
                        self.past_unnamed[place] += 1
            if new or self.past_written_at is None \
                    or self.clock() - self.past_written_at >= PAST_LIMIT_EVERY:
                self._past(path, new)
        except OSError:
            pass

    def _notify(self, path: Path, full: bool) -> None:
        if self.notified or not (full or path.stat().st_size >= REFUSED_DAY_CAP):
            return
        try:
            self.on_limit({"event": "refusals-full"})
        except OSError:
            return
        self.notified = True

    def _name_destination(self, place: str, port: int | None) -> bool:
        """Reserve the last quarter of this PC's slots for previously unseen ports."""
        count = len(self.past_named[place])
        if count >= PAST_LIMIT_NAMED:
            return False
        if place == PLACES[0]:
            if type(port) is int and port in range(1, 65536) and port not in self.pc_ports:
                self.pc_ports.add(port)
            elif count >= PAST_LIMIT_NAMED - PAST_LIMIT_NAMED // 4:
                return False
        return True

    def _past(self, path: Path, new: list) -> None:
        """A "not written" record, outside the day's limit."""
        self._write(
            path,
            {
                "event": "not written",
                "refusals": self.unwritten,
                "past_limit_today": self.past_total,
                "dropped": self.dropped,
                "why": "the day's refusals had reached their limit",
                "destinations": new,
                "not_named": {p: n for p, n in self.past_unnamed.items() if n},
            },
        )
        self.unwritten = 0
        self.dropped = 0
        self.past_written_at = self.clock()

    def tick(self) -> None:
        """The count past the limit, when it is due (from the refusals' timer)."""
        try:
            if (
                (self.unwritten or self.dropped)
                and self.day
                and (
                    self.past_written_at is None
                    or self.clock() - self.past_written_at >= PAST_LIMIT_EVERY
                )
            ):
                self._past(self.folder / f"refused-{self.day}.jsonl", [])
        except OSError:
            pass

    def close(self) -> None:
        """The count past the limit not written yet, written now (the proxy is ending)."""
        try:
            if (self.unwritten or self.dropped) and self.day:
                self._past(self.folder / f"refused-{self.day}.jsonl", [])
        except OSError:
            pass

    def _write(self, path: Path, record: dict) -> None:
        clean = {k: (v[:FIELD_MAX] if isinstance(v, str) else v) for k, v in record.items()}
        with open(path, "a", encoding="ascii") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **clean, **self.mark},
                               ensure_ascii=True) + "\n")

    def _prune(self) -> None:
        files = sorted(self.folder.glob("refused-*.jsonl"))
        sizes = [p.stat().st_size for p in files]
        while files and sum(sizes) > REFUSED_TOTAL_CAP:
            files.pop(0).unlink(missing_ok=True)
            sizes.pop(0)




class Log:
    """One JSON line per record, flushed at once. full() says why no more may be written.
    Lines come from the loop and from the address refresh's thread (Uplink's on_change):
    one lock, so two lines are never written at once into the same file."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.mark: dict = {}
        self.lock = threading.Lock()
        folder.mkdir(parents=True, exist_ok=True)

    def _today(self) -> Path:
        return self.folder / f"egress-{time.strftime('%Y-%m-%d')}.jsonl"

    def full(self) -> Optional[str]:
        today = self._today()
        if today.exists() and today.stat().st_size >= LOG_DAY_CAP:
            return f"today's connection log has reached its limit of {LOG_DAY_CAP // 2**20} MB"
        if shutil.disk_usage(self.folder).free < FREE_FLOOR:
            return "the host's disk is nearly full"
        return None

    def write(self, record: dict) -> None:
        """Raises OSError if the line could not be written."""
        clean = {k: (v[:FIELD_MAX] if isinstance(v, str) else v) for k, v in record.items()}
        line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **clean, **self.mark},
                          ensure_ascii=True) + "\n"
        with self.lock, open(self._today(), "a", encoding="ascii") as f:
            f.write(line)
            f.flush()

    def write_carried(self, record: dict) -> None:
        """write, for what lets bytes through (a "sent" record): OSError, so nothing goes
        through, when the log may take no more."""
        full = self.full()
        if full:
            raise OSError(full)
        self.write(record)

    def note(self, record: dict) -> None:
        """Write if possible; for records whose loss must not stop anything."""
        try:
            if not self.full():
                self.write(record)
        except OSError:
            pass

    def carried(self, seconds: float) -> Iterator[dict]:
        """The "open", "sent" and "lookup" records of the last `seconds`, oldest first, each with
        its time as "at" (seconds since the epoch), for Limiter.replay. A line that
        cannot be read (one cut short when the proxy was ended) is passed over; a file
        that cannot be read raises OSError."""
        since = time.time() - seconds
        first = f"egress-{time.strftime('%Y-%m-%d', time.localtime(since - DAY))}.jsonl"
        for path in sorted(self.folder.glob("egress-*.jsonl")):
            if path.name < first:
                continue
            with open(path, encoding="ascii", errors="replace") as f:
                for line in f:
                    if '"event": "open"' not in line and '"event": "sent"' not in line \
                            and '"event": "lookup"' not in line:
                        continue
                    try:
                        r = json.loads(line)
                        at = datetime.strptime(r["time"], "%Y-%m-%dT%H:%M:%S%z").timestamp()
                    except (ValueError, KeyError, TypeError):
                        continue
                    end = at + 1 + (_coverage(r) if r.get("event") == "sent" else 0)
                    if end > since and r.get("event") in ("open", "sent", "lookup"):
                        yield {**r, "at": at}




def source_for(ip: str) -> str:
    """The local address Windows would send from to reach ip (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((ip, 53))
        return s.getsockname()[0]


def own_addresses(local: Optional[str]) -> set:
    """The IPv4 addresses of this PC's own adapters (as Windows gives them for its own
    name), with the main adapter's. Whatever cannot be learned is left out."""
    found: set = set()
    if local:
        found.add(ipaddress.ip_address(local))
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            try:
                found.add(ipaddress.ip_address(info[4][0]))
            except (ValueError, IndexError, TypeError):
                continue
    except OSError:
        pass
    return found


def interface_for(ip: str) -> Optional[int]:
    """The index of the network adapter Windows would send through to reach ip (its best
    route; no packet is sent), or None where that cannot be learned."""
    try:
        import ctypes
        index = ctypes.c_ulong(0)
        dest = int.from_bytes(socket.inet_aton(ip), "little")
        if ctypes.windll.iphlpapi.GetBestInterface(ctypes.c_ulong(dest), ctypes.byref(index)):
            return None
        return int(index.value)
    except (AttributeError, OSError, ValueError):
        return None





NOT_PHYSICAL_TYPES = {23: "a PPP connection", 24: "the software loopback",
                      53: "a virtual adapter", 131: "a tunnel"}


def adapter_facts(index: int) -> Optional[dict]:
    """What Windows says of the adapter with this index (GetIfEntry2): "guid" (its identity,
    which stays when the adapter reconnects with another index), "alias", "description",
    "type" (IF_TYPE_*), "tunnel" (TUNNEL_TYPE_*, 0 for none), "hardware" and "connector"
    (the interface flags HardwareInterface and ConnectorPresent). None when it cannot be
    learned."""
    try:
        import ctypes

        class Guid(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                        ("d", ctypes.c_ubyte * 8)]

        class Row(ctypes.Structure):
            _fields_ = [("luid", ctypes.c_uint64), ("index", ctypes.c_ulong), ("guid", Guid),
                        ("alias", ctypes.c_wchar * 257), ("description", ctypes.c_wchar * 257),
                        ("physical_length", ctypes.c_ulong), ("physical", ctypes.c_ubyte * 32),
                        ("permanent", ctypes.c_ubyte * 32), ("mtu", ctypes.c_ulong),
                        ("type", ctypes.c_ulong), ("tunnel", ctypes.c_int),
                        ("media", ctypes.c_int), ("medium", ctypes.c_int), ("access", ctypes.c_int),
                        ("direction", ctypes.c_int), ("flags", ctypes.c_ubyte),
                        ("rest", ctypes.c_ubyte * 1024)]
        row = Row()
        row.index = index
        if ctypes.windll.iphlpapi.GetIfEntry2(ctypes.byref(row)):
            return None
        g = row.guid
        return {"guid": f"{g.a:08x}-{g.b:04x}-{g.c:04x}-{bytes(g.d).hex()}",
                "alias": row.alias[:100], "description": row.description[:100],
                "type": int(row.type), "tunnel": int(row.tunnel),
                "hardware": bool(row.flags & 1), "connector": bool(row.flags & 4)}
    except (AttributeError, OSError, ValueError):
        return None


def not_physical(facts: dict) -> Optional[str]:
    """Why an adapter is not a physical network adapter (a VPN's, a tunnel's, a virtual
    one), or None when it is one: a type that never is (NOT_PHYSICAL_TYPES), a tunnel, or not
    both a hardware interface and one with a connector (TAP adapters such as Hamachi's and
    OpenVPN's say they are Ethernet, but not hardware)."""
    if facts["type"] in NOT_PHYSICAL_TYPES:
        return NOT_PHYSICAL_TYPES[facts["type"]]
    if facts["tunnel"]:
        return "a tunnel"
    if not (facts["hardware"] and facts["connector"]):
        return "not a hardware adapter"
    return None


WAY_OUT = "another way out"


class WayOutMoved(OSError):
    """The way out to the internet does not leave through the main adapter (Uplink)."""


class Uplink:
    """The main adapter's address, this PC's own addresses, and this home's public
    address(es).

    The main adapter is the PHYSICAL network adapter that carries the route to
    PUBLIC_DNS[0] when the proxy starts (Windows' best route for it, GetBestInterface; the
    adapter's facts from GetIfEntry2, adapter_facts). It is pinned by its identity (the
    interface GUID), with its address and index. From then on, for every lookup and every
    connection (check_way_out, looked at live) and at every refresh, the adapter carrying
    that route must be the pinned one; otherwise everything is refused (category WAY_OUT,
    the reason naming both adapters) and nothing is adopted: a VPN's full-tunnel default
    route, another network taking over, or the main adapter gone. Nothing ever falls back.
    The same adapter (same GUID) back with another index or address is followed at once.
    A VPN already connected when the proxy starts: the adapter carrying the route is not a
    physical one (not_physical: a PPP, tunnel or virtual type, or not a hardware interface
    with a connector), so nothing is pinned and everything is refused until the route
    leaves through a physical adapter, which is then pinned (at the next refresh). An
    adapter that cannot be identified is refused too. Each change is told to `on_change`
    ("way-out-moved" with the reason; "way-out-back" with the adapter and how long it was
    refused), for the owner."""

    def __init__(self, cafile: Optional[str], on_change: Callable[[dict], None] = lambda r: None):
        self.cafile = cafile
        self.on_change = on_change
        self.local: Optional[str] = None
        self.pinned: Optional[dict] = None
        self.started = False
        self.cut: Optional[tuple[float, str]] = None
        self.own: set[ipaddress.IPv4Address] = set()
        self.public: set[ipaddress.IPv4Address] = set()
        self.known_at = float("-inf")

    def problem(self, local: str, index: Optional[int]) -> tuple[Optional[str], Optional[dict]]:
        """(why the way out, to `local` through adapter `index`, may not be used, or None;
        the adapter's facts)."""
        facts = adapter_facts(index) if index is not None else None
        if facts is None:
            return (f"the network adapter that carries the way out to the internet ({local}) "
                    f"could not be identified, so nothing is sent through it"), None
        name = f"{facts['alias']}, {local}"
        if self.pinned is None:
            why = not_physical(facts)
            if why:
                return (f"the way out to the internet leaves through {name}, which is not a "
                        f"physical network adapter ({why}), as when a VPN is connected: "
                        f"nothing is sent through it"), facts
            return None, facts
        if facts["guid"] == self.pinned["guid"]:
            return None, facts
        return (f"the way out to the internet now leaves through another network adapter "
                f"({name}), not the main one ({self.pinned['alias']}, "
                f"{self.pinned['address']}), as it does when a VPN is connected: nothing is "
                f"sent through it"), facts

    def _moved(self, why: str) -> None:
        if self.cut is None:
            self.cut = (time.monotonic(), why)
            self.on_change({"event": "way-out-moved", "reason": why})

    def _back(self, local: str, index: Optional[int], facts: dict) -> None:
        """The way out leaves through the main adapter (pinned now if it was not): follow its
        index and address; tell when it was refused before."""
        if self.pinned is None or self.pinned["guid"] != facts["guid"]:
            self.pinned = {"guid": facts["guid"], "alias": facts["alias"], "address": local,
                           "index": index}
        self.pinned.update(address=local, index=index)
        self.local = local
        if self.cut is not None:
            since = self.cut[0]
            self.cut = None
            self.on_change({"event": "way-out-back", "adapter": facts["alias"], "address": local,
                            "refused_seconds": round(time.monotonic() - since)})

    def check_way_out(self) -> None:
        """Refused while the way out to the internet does not leave through the main adapter
        (looked at now, for every connection and every lookup). Nothing before the first
        refresh was tried."""
        if not self.started:
            return
        if self.pinned is None:
            raise Refused(self.cut[1] if self.cut else "no main network adapter is known yet",
                          shown=NO_CONNECTION, category=WAY_OUT)
        try:
            local, index = source_for(PUBLIC_DNS[0]), interface_for(PUBLIC_DNS[0])
        except OSError:
            why = (f"there is no way out to the internet through the main adapter now "
                   f"({self.pinned['alias']}, {self.pinned['address']}): it may be gone")
            self._moved(why)
            raise Refused(why, shown=NO_CONNECTION, category=WAY_OUT) from None
        why, facts = self.problem(local, index)
        if why:
            self._moved(why)
            raise Refused(why, shown=NO_CONNECTION, category=WAY_OUT)
        self._back(local, index, facts)

    def refresh(self) -> None:
        """Find the main adapter (pinned the first time it is a physical one) and this PC's
        own addresses, then ask the two services for the public address. Raises when
        neither answers, and WayOutMoved when the way out does not leave through the main
        adapter (nothing is learned then, nothing is adopted)."""
        self.started = True
        try:
            local = source_for(PUBLIC_DNS[0])
        except OSError as e:
            why = f"there is no way out to the internet now ({e})"
            self._moved(why)
            raise WayOutMoved(why) from None
        index = interface_for(PUBLIC_DNS[0])
        ip = ipaddress.ip_address(local)
        why, facts = self.problem(local, index)
        if not why and (ip.is_loopback or ip.is_link_local or any(ip in n for n in VPN_RANGES)):
            why = f"the way to the internet goes through {local}, which is not the main adapter"
        if why:
            self._moved(why)
            raise WayOutMoved(why)
        self._back(local, index, facts)


        now = own_addresses(local)
        self.own = self.own | now if len(self.own) < 256 else now
        context = ssl.create_default_context(cafile=self.cafile)
        found, problems = set(), []
        for host, path in ADDRESS_SOURCES:
            try:
                c = http.client.HTTPSConnection(host, timeout=10, context=context,
                                                source_address=(local, 0))
                c.request("GET", path)
                text = c.getresponse().read(4096).decode("ascii", "replace")
                c.close()
                for line in text.splitlines():
                    value = line[3:] if line.startswith("ip=") else line
                    try:
                        address = ipaddress.ip_address(value.strip())
                    except ValueError:
                        continue
                    if address.version == 4:
                        found.add(address)
            except (OSError, http.client.HTTPException) as e:
                problems.append(f"{host}: {e}")
        if not found:
            raise OSError("this home's address could not be learned: " + "; ".join(problems))
        self.public, self.known_at = found, time.monotonic()

    def check_known(self) -> None:
        if time.monotonic() - self.known_at > ADDRESS_STALE:
            raise Refused("this home's own address could not be checked recently, "
                          "so nothing is let out until it can", shown=NO_CONNECTION,
                          category="for now")




def check_port(port: int) -> None:
    """Refused for a port that is closed or does not exist, whatever the address."""
    if port in BLOCKED_PORTS:
        raise Refused(f"port {port} (outbound mail) is closed", category="port")
    if not 0 < port < 65536:
        raise Refused(f"port {port} does not exist", category="port")


class Rule:
    def __init__(self, extra: list[str], uplink: Uplink, relays=None):
        self.blocked = ALWAYS_BLOCKED + [ipaddress.ip_network(n) for n in extra]
        self.uplink = uplink
        self.relays = relays

    def check_name(self, host: str) -> None:
        """Refused for a name that is, whatever its addresses, not for this machine."""
        if self.relays is None:
            return
        if self.relays.problem:
            raise Refused(self.relays.problem, shown=NO_CONNECTION, category="for now")
        if self.relays.is_name(host):
            raise Refused(f"{host} is {self.relays.whose(host)}",
                          shown=f"not allowed: {host} cannot be reached from here")

    def check(self, ip_text: str, port: int) -> str:
        """The address to connect to, or Refused."""
        check_port(port)
        ip = ipaddress.ip_address(ip_text)
        if ip.version != 4:
            raise Refused("there is no IPv6 way out of this machine", category="ipv6")
        if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified
                or any(ip in net for net in self.blocked)):
            raise Refused(f"{ip} is not a public internet address")
        if ip in self.uplink.own:
            raise Refused(f"{ip} is an address of this PC itself",
                          shown=f"not allowed: {ip} cannot be reached from here")
        if self.relays is not None and self.relays.is_address(str(ip)):
            raise Refused(f"{ip} is {self.relays.whose(str(ip))}",
                          shown=f"not allowed: {ip} cannot be reached from here")
        self.uplink.check_way_out()
        self.uplink.check_known()
        if ip in self.uplink.public:
            raise Refused(f"{ip} is this home's own address",
                          shown=f"not allowed: {ip} is the internet address of the network "
                                f"around this computer")
        if source_for(str(ip)) != self.uplink.local:
            raise Refused(f"the way to {ip} would leave through another network adapter",
                          shown=f"not allowed: {ip} cannot be reached from here")
        return str(ip)




def _encode_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("ascii")
        if not 0 < len(raw) < 64:
            raise Refused("that is not a usable name", category="name")
        out += bytes([len(raw)]) + raw
    return out + b"\0"


def _skip_name(data: bytes, at: int) -> int:
    while True:
        length = data[at]
        if length & 0xC0 == 0xC0:
            return at + 2
        if length == 0:
            return at + 1
        at += 1 + length


_FREELY = nullcontext()


def dns_a(name: str, server: str, local: str | None, timeout: float = 3.0,
          sending: AbstractContextManager = _FREELY) -> tuple[list[str], int]:
    """IPv4 addresses for a name, asked directly of a public resolver, and the TTL. `sending`:
    entered around the one moment the question leaves (Switch.sending)."""
    qid = secrets.randbits(16)
    question = _encode_name(name) + struct.pack(">HH", 1, 1)
    query = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + question
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        if local:
            s.bind((local, 0))
        s.connect((server, 53))
        with sending:
            s.send(query)
        deadline = time.monotonic() + timeout
        while True:
            s.settimeout(max(0.1, deadline - time.monotonic()))
            data = s.recv(4096)
            if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == qid:
                break
    _, flags, _, an, _, _ = struct.unpack(">HHHHHH", data[:12])
    if not flags & 0x8000 or data[12:12 + len(question)].lower() != question.lower():
        raise OSError("a malformed answer came back")
    rcode = flags & 0xF
    if rcode == 3:
        raise Refused(f"the name {name} does not exist", category="name")
    if rcode:
        raise OSError(f"the resolver answered with error {rcode}")
    at = 12 + len(question)
    found, ttl = [], 300
    try:
        for _ in range(an):
            at = _skip_name(data, at)
            kind, klass, rttl, length = struct.unpack(">HHIH", data[at:at + 10])
            at += 10
            if kind == 1 and klass == 1 and length == 4:
                found.append(socket.inet_ntoa(data[at:at + 4]))
                ttl = min(ttl, rttl)
            at += length
    except (IndexError, struct.error):
        raise OSError("a malformed answer came back") from None
    return found, max(5, ttl)


def check_name(host: str) -> str:
    """The host as it will be logged and looked up, or Refused. Nothing unchecked is logged."""
    host = host.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
        if getattr(ip, "scope_id", None) is not None:
            ip = ipaddress.IPv6Address(ip.packed)
        return str(ip)
    except ValueError:
        pass
    if not host or len(host) > 253 or not host.isascii() \
            or not all(c.isalnum() or c in "-_." for c in host):
        raise Refused("that is not a usable name", category="name")
    if host == "localhost" or host.endswith(".localhost"):
        raise Refused("localhost is this machine itself", category="localhost")
    return host


def logged_host(raw: object) -> str:
    """A host the machine asked for, as its refusal record keeps it: as check_name gives
    it, or as it would have but for being localhost, when it is made only of the
    characters of a name or an address; otherwise labelled ascii() of its first 100 characters (in
    quotation marks, every other character escaped). Never anything that could end,
    start or reorder a line."""
    text = str(raw)
    plain = text.lower().rstrip(".")
    if plain and len(plain) <= 253 and plain.isascii() \
            and all(c.isalnum() or c in "-_.:" for c in plain):
        try:
            return check_name(plain)
        except Refused as error:
            if error.category == "localhost":
                return plain
    return "an unusable name: " + ascii(text[:100])


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class LookupNotCounted(Exception):
    """A name was not looked up: its lookup was not checked against the cap and counted
    (`cause`: Capped, Refused for a name refused before any lookup, or what went wrong
    in the counting)."""

    def __init__(self, cause: BaseException):
        super().__init__(str(cause))
        self.cause = cause


class Resolver:
    def __init__(self, uplink: Uplink, sending: Callable[[], AbstractContextManager] = nullcontext):
        self.uplink, self.sending = uplink, sending
        self.cache: dict[str, tuple[float, list[str]]] = {}

    async def addresses(self, host: str, count_lookup: Callable[[], None]) -> list[str]:
        """host must have passed check_name. A name not in the cache is looked up on
        public DNS only after `count_lookup()` (the cap checked, the lookup counted and
        recorded) has returned, called right after the cache was looked at, with nothing
        between them: so no lookup is ever made uncounted. LookupNotCounted, with
        nothing looked up, when it raises."""
        try:
            ipaddress.ip_address(host)
            return [host]
        except ValueError:
            pass
        hit = self.cache.get(host)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        try:
            count_lookup()
        except Exception as e:
            raise LookupNotCounted(e) from e
        problem: Exception = OSError("no resolver answered")
        for server in PUBLIC_DNS:
            try:
                found, ttl = await asyncio.to_thread(dns_a, host, server, self.uplink.local,
                                                     sending=self.sending())
                break
            except Refused:
                raise
            except OSError as e:
                problem = e
        else:
            raise OSError(f"could not look up {host}: {problem}")
        if not found:
            raise Refused(f"the name {host} has no IPv4 address", category="name")
        if len(self.cache) > 4096:
            self.cache.clear()
        self.cache[host] = (time.monotonic() + min(ttl, 300), found)
        return found




def _count_reads(reader, counted: list) -> None:
    """Adds the length of every read of `reader` that completed to counted[0]."""
    for method in ("readexactly", "readuntil"):
        original = getattr(reader, method)

        async def counting(*args, _original=original):
            data = await _original(*args)
            counted[0] += len(data)
            return data
        setattr(reader, method, counting)


def _bytes_read(e: BaseException, counted: int) -> Optional[int]:
    """How many bytes the client had sent when a read ended short: the reads that completed and
    what the last one got. Known only when the read ended at the client's end of the stream; after a
    time-out or an over-long request bytes sit unread in the buffer, so none is said."""
    if isinstance(e, asyncio.IncompleteReadError):
        return counted + len(e.partial)
    return None


def _dropped_kind(e: BaseException, got: Optional[int] = None) -> str:
    """The category of a connection dropped before anything was carried (a fixed few)."""
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return "silent"
    if got == 0 and isinstance(e, asyncio.IncompleteReadError):
        return "closed without a request"
    if isinstance(e, (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError)):
        return "unreadable request"
    if isinstance(e, (ConnectionError, OSError)):
        return "connection lost"
    return "other"


def answer_no(kind: str, status: int, socks_code: int, text: str) -> bytes:
    """What a client is answered in place of a connection."""
    if kind == "socks5":
        return bytes([5, socks_code, 0, 1, 0, 0, 0, 0, 0, 0])
    body = (text + "\n").encode()
    return (f"HTTP/1.1 {status} {STATUS_WORDS.get(status, 'Unavailable')}\r\n"
            f"Content-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n".encode() + body)


class Proxy:
    def __init__(self, rule: Rule, uplink: Uplink, log: Log, limiter: Limiter | None = None, *,
                 switch: Switch):
        self.rule, self.uplink, self.log, self.switch = rule, uplink, log, switch
        self.limiter = limiter or Limiter(Caps(), record=log.write_carried)
        refused_file = RefusedFile(
            log.folder, lambda r: place_of(r, uplink.own), self.limiter.clock
        )
        refused_file.on_limit = log.write_carried
        refused_file.mark = log.mark
        self.refusals = Refusals(refused_file, self.limiter.clock)
        self.resolver = Resolver(uplink, switch.sending)


        self.out: dict[asyncio.Task, list[asyncio.StreamWriter]] = {}
        self.active = 0
        self.ids = itertools.count(1)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.active >= MAX_CLIENTS:
            self.refusals.refused({"event": "refused", "id": next(self.ids),
                                   "reason": f"all {MAX_CLIENTS} connection slots were in use"},
                                  "all slots taken")
            writer.close()
            return
        self.active += 1
        record = {"event": "open", "id": next(self.ids)}
        started = time.monotonic()
        counted = [0]
        _count_reads(reader, counted)
        try:
            first = await asyncio.wait_for(reader.readexactly(1), NEGOTIATE_TIMEOUT)
            if first == b"\x05":
                record["kind"] = "socks5"
                target = await asyncio.wait_for(self.socks_target(reader, writer, record),
                                                NEGOTIATE_TIMEOUT)
            else:
                record["kind"] = "http"
                target = await asyncio.wait_for(self.http_target(first, reader, writer, record),
                                                NEGOTIATE_TIMEOUT)
            if target is None:
                return
            method, host, port, rest, body = target
            record.update(method=method, host=host, port=port)
            upstream = await self.open(record, writer)
            if upstream is None:
                return
            up_reader, up_writer = upstream
            if record["kind"] == "socks5":
                writer.write(bytes([5, 0, 0, 1, 0, 0, 0, 0, 0, 0]))
            elif method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                failure = self.send_failure(len(rest))
                if failure:
                    up_writer.close()
                    self.log.note({"event": "close", "id": record["id"], **failure})
                    return
                up_writer.write(rest)



            sizes = await self.pipe(reader, writer, up_reader, up_writer, len(rest), body)
            if not self.switch.on:
                sizes["off"] = True
            self.log.note({"event": "close", "id": record["id"], **sizes,
                           "seconds": round(time.monotonic() - started, 3)})
        except asyncio.CancelledError:
            if self.switch.on:
                raise
            self.called_off(record, writer)
        except Exception as e:
            if record.get("carried"):
                self.log.note({"event": "dropped", "id": record["id"], "why": type(e).__name__})
            else:
                got = _bytes_read(e, counted[0])
                self.refusals.refused({"event": "dropped", "id": record["id"],
                                       "why": type(e).__name__,
                                       **({"bytes": got} if got is not None else {})},
                                      f"dropped: {_dropped_kind(e, got)}")
        finally:
            self.out.pop(asyncio.current_task(), None)
            self.active -= 1
            writer.close()

    def called_off(self, record: dict, writer) -> None:
        """A lookup or a dial that `cut` ended: answered and written down as what is tried while
        it is off."""
        entry = {**record, "reason": self.switch.why}
        if record.get("carried"):
            self.log.note({**entry, "event": "failed"})
        else:
            self.refusals.refused({**entry, "event": "refused"}, self.switch.category)
        writer.write(answer_no(record["kind"], NO_CONNECTION_STATUS, NETWORK_UNREACHABLE,
                               NO_CONNECTION))

    async def cut(self) -> bool:
        """The switch is off: everything past it ended now, both sides. Whether all of it has. A
        connection is in `out` until the site has confirmed all it was sent (`send_end`)."""
        for task, sides in self.out.items():
            if len(sides) == 1:
                task.cancel()
            for side in sides if len(sides) > 1 else ():
                cut_off(side)
        if self.out:
            await asyncio.wait(list(self.out), timeout=CUT_SECONDS)
        return not self.out

    async def open(self, record: dict, writer) -> Optional[tuple]:
        """Check, log, then connect. Refuses (and answers) when any step fails."""
        async def refuse(status: int, socks_code: int, text: str, event: str,
                         logged: Optional[str] = None, category: str = "") -> None:
            """Answer `text`; the log keeps the precise reason (`logged`, or the text):
            the refusals' own log, grouped by `category`, before anything was carried;
            the connection log once it was ("failed" after its "open" record). A client
            that has gone meanwhile changes nothing."""
            entry = {**record, "event": event, "reason": logged or text}
            self.out.pop(asyncio.current_task(), None)
            if text == NO_CONNECTION:
                status, socks_code = NO_CONNECTION_STATUS, NETWORK_UNREACHABLE
            if category:
                self.refusals.refused(entry, category)
            else:
                self.log.note(entry)
            try:
                writer.write(answer_no(record["kind"], status, socks_code, text))
                await writer.drain()
            except (ConnectionError, OSError):
                pass

        async def refuse_capped(e: Exception) -> None:
            """Answer and log a rate cap's refusal; caps that cannot be checked carry
            nothing (fails closed)."""
            if isinstance(e, Capped):
                await refuse(403, 2, e.shown, "refused", category=e.cap)
            else:
                await refuse(503, 2, NO_CONNECTION, "refused",
                             logged=f"refused: the rate caps could not be checked "
                                    f"({type(e).__name__}: {e})", category="for now")

        async def capped(check: Callable[[], None]) -> bool:
            """Whether a rate cap refuses it (then answered and logged); fails closed."""
            try:
                check()
                return False
            except Exception as e:
                await refuse_capped(e)
            return True

        if not self.switch.on:
            await refuse(503, 2, NO_CONNECTION, "refused", logged=self.switch.why,
                         category=self.switch.category)
            return None
        self.out[asyncio.current_task()] = [writer]
        full = self.log.full()
        if full:
            await refuse(503, 2, NO_CONNECTION, "refused", logged=f"refused: {full}",
                         category="for now")
            return None
        port, host = record["port"], record["host"]

        def refuse_without_lookup() -> None:
            """Refused for what refuses a name whatever its addresses, in the order the
            lookup and then the rule refuse it: a name that cannot be asked for, a closed
            or impossible port, this home's address unknown. Called before a name is
            looked up, so no such request is ever a lookup on public DNS."""
            _encode_name(host)
            check_port(port)
            self.uplink.check_way_out()
            self.uplink.check_known()

        def count_lookup() -> None:



            self.limiter.check_lookup()
            refuse_without_lookup()
            self.limiter.take_lookup()



        try:
            if self.rule.relays is not None:
                await asyncio.to_thread(self.rule.relays.ready)
            self.rule.check_name(host)
        except Refused as e:
            await refuse(403, 2, e.shown, "refused", logged=f"not allowed: {e}",
                         category=e.category)
            return None
        if not _is_address(host):
            if port in BLOCKED_PORTS:
                try:
                    refuse_without_lookup()
                except Refused as e:
                    await refuse(403, 2, e.shown, "refused", logged=f"not allowed: {e}",
                                 category=e.category)
                    return None
            if await capped(lambda: self.limiter.check(None, port)):
                return None
        try:
            addresses = await self.resolver.addresses(host, count_lookup)
            checked = []
            for a in addresses:
                try:
                    checked.append(self.rule.check(a, port))
                except Refused:
                    if a != host:
                        record["refused_ip"] = a
                    raise
        except LookupNotCounted as e:
            if isinstance(e.cause, Refused) and not isinstance(e.cause, Capped):
                await refuse(403, 2, e.cause.shown, "refused", logged=f"not allowed: {e.cause}",
                             category=e.cause.category)
            else:
                await refuse_capped(e.cause)
            return None
        except Refused as e:
            await refuse(403, 2, e.shown, "refused", logged=f"not allowed: {e}",
                         category=e.category)
            return None
        except OSError as e:
            await refuse(502, 4, failure_words(e), "failed", logged=f"could not connect: {e}",
                         category="lookup failed")
            return None
        record["ip"] = checked[0]


        if await capped(lambda: self.limiter.check(record["ip"], port)):
            return None
        try:
            self.log.write(record)
        except OSError as e:
            await refuse(503, 2, NO_CONNECTION, "refused",
                         logged=f"refused: the connection log could not be written ({e.strerror})",
                         category="for now")
            return None
        record["carried"] = True
        self.limiter.take(record["ip"], port)
        try:
            upstream = await asyncio.wait_for(self.dial(checked[0], port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError) as e:
            await refuse(502, 5, failure_words(e), "failed",
                         logged=f"could not connect: {e or type(e).__name__}")
            return None

        self.out[asyncio.current_task()].append(upstream[1])





        try:
            self.log.write({"event": "connected", "id": record["id"]})
        except OSError as e:
            upstream[1].close()
            await refuse(503, 2, NO_CONNECTION, "refused",
                         logged=f"refused: the connection log could not be written "
                                f"({e.strerror or e})", category="for now")
            return None
        return upstream

    def refused_early(self, record: dict, category: str, reason: str,
                      host: Optional[object] = None, port: Optional[object] = None,
                      method: Optional[str] = None) -> None:
        """A request refused before any destination was checked (one it cannot read, or
        will not carry, or a name check_name refuses): to the refusals' file like the
        others. The host is kept only as logged_host gives it; the port only as a number."""
        entry = {"event": "refused", "id": record.get("id"), "kind": record.get("kind")}
        if method in METHODS:
            entry["method"] = method
        if host:
            entry["host"] = logged_host(host)
        if isinstance(port, int) and not isinstance(port, bool):
            entry["port"] = port
        entry["reason"] = reason
        self.refusals.refused(entry, category)

    async def http_target(self, first: bytes, reader, writer,
                          record: Optional[dict] = None) -> Optional[tuple]:
        """(method, host, port, request to forward, length of its body: None after a
        CONNECT) from an HTTP request head, or None (answered, and recorded as refused)."""
        record = {} if record is None else record
        head = first + await reader.readuntil(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        method, target, version = (lines[0].split(" ") + ["", "", ""])[:3]
        host: Optional[str] = None
        port: Optional[int] = None

        def bad(text: str, category: str, reason: Optional[str] = None) -> None:
            self.refused_early(record, category, reason or text, host, port, method)
            body = (text + "\n").encode()
            writer.write(f"HTTP/1.1 400 Bad Request\r\nContent-Length: {len(body)}\r\n"
                         f"Connection: close\r\n\r\n".encode() + body)
        if method not in METHODS or not version.startswith("HTTP/"):
            bad("not an HTTP proxy request", "unreadable request")
            return None
        try:
            body: Optional[int] = None
            if method == "CONNECT":
                host, _, port_text = target.rpartition(":")
                host = host.strip("[]")
                port, rest = int(port_text), b""
            else:
                parts = urlsplit(target)
                if parts.scheme != "http":
                    bad("only absolute http:// addresses or CONNECT are understood", "request form")
                    return None
                host = parts.hostname or ""
                port = 80 if parts.port is None else parts.port
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                kept = [l for l in lines[1:] if l and not l.lower().startswith(
                    ("proxy-", "connection:", "keep-alive:"))]
                fields_ = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip()
                           for l in kept if ":" in l}
                if "transfer-encoding" in fields_:
                    bad("a request body sent in pieces (Transfer-Encoding) is not carried; "
                        "one with a Content-Length is", "request form")
                    return None


                if sum(1 for l in kept if l.split(":", 1)[0].strip().lower()
                       == "content-length") > 1:
                    bad("a request with more than one Content-Length is not carried",
                        "request form")
                    return None
                body = int(fields_.get("content-length", "0"))
                if body < 0:
                    raise ValueError("a negative Content-Length")
                rest = "\r\n".join([f"{method} {path} {version}", *kept,
                                    "Connection: close", "", ""]).encode("latin-1")
            host = check_name(host)
        except Refused as e:
            bad(f"the address is not usable: {e}", e.category)
            return None
        except ValueError as e:

            bad(f"the address is not usable: {e}", "unreadable request",
                "the address is not usable: its port or Content-Length could not be read"
                if host is not None else "the address is not usable: it could not be read")
            return None
        return method, host, port, rest, body

    async def socks_target(self, reader, writer,
                           record: Optional[dict] = None) -> Optional[tuple]:
        """(method, host, port, b'') from a SOCKS5 handshake, or None (answered as before,
        and recorded as refused)."""
        record = {} if record is None else record
        count = (await reader.readexactly(1))[0]
        if 0 not in await reader.readexactly(count):
            self.refused_early(record, "request form",
                               "the SOCKS client offered no way in without a password")
            writer.write(b"\x05\xff")
            return None
        writer.write(b"\x05\x00")
        version, command, _, kind = await reader.readexactly(4)
        if kind == 1:
            host = socket.inet_ntoa(await reader.readexactly(4))
        elif kind == 3:
            host = (await reader.readexactly((await reader.readexactly(1))[0])).decode("latin-1")
        elif kind == 4:
            host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
        else:
            self.refused_early(record, "unreadable request",
                               f"a SOCKS request with an unknown address type ({kind})")
            return None
        port = struct.unpack(">H", await reader.readexactly(2))[0]
        if version != 5 or command != 1:
            words = {2: "BIND", 3: "UDP ASSOCIATE"}.get(command, "unknown")
            self.refused_early(record, "socks command",
                               f"SOCKS command {command} ({words}) in version {version}: only "
                               f"CONNECT in version 5 is carried", host, port)
            writer.write(bytes([5, 7, 0, 1, 0, 0, 0, 0, 0, 0]))
            return None
        try:
            return "CONNECT", check_name(host), port, b"", None
        except Refused as e:
            self.refused_early(record, e.category, f"not allowed: {e}", host, port)
            writer.write(bytes([5, 2, 0, 1, 0, 0, 0, 0, 0, 0]))
            return None

    async def dial(self, ip: str, port: int) -> tuple:
        """The connection out, from the main adapter."""
        return await asyncio.open_connection(ip, port, local_addr=(self.uplink.local, 0))

    def send_failure(self, n: int) -> dict | None:
        """Book the write or return the reason to close the connection."""
        try:
            return None if self.limiter.send(n) else {"cut": CUT_BYTES}
        except Exception as e:
            self.log.note({"event": "cap-error", "error": f"{type(e).__name__}: {e}"})
            return {"error": "byte accounting failed"}

    async def pipe(self, reader, writer, up_reader, up_writer, before: int = 0,
                   out_limit: Optional[int] = None) -> dict:
        """Both ways until each ends, and until the far side has confirmed all that was sent to it.
        `before`: bytes sent to it already (a plain request). `out_limit`: the most bytes taken
        from the model's side (that request's body); then nothing more is read from it."""
        sizes = {}

        async def copy(src, dst, key):
            total = 0
            limit = out_limit if key == "bytes_out" else None
            if limit == 0:
                sizes[key] = 0
                return
            try:
                while chunk := await asyncio.wait_for(
                        src.read(65536 if limit is None else min(65536, limit - total)),
                        IDLE_TIMEOUT):
                    if key == "bytes_out" and (failure := self.send_failure(len(chunk))):
                        sizes.update(failure)
                        writer.close()
                        back.cancel()
                        return
                    dst.write(chunk)
                    total += len(chunk)

                    await asyncio.wait_for(dst.drain(), IDLE_TIMEOUT)
                    if limit is not None and total >= limit:
                        break
            except (ConnectionError, OSError, asyncio.TimeoutError):
                pass
            finally:
                sizes[key] = total
            with suppress(OSError, RuntimeError):
                if dst is up_writer:
                    await send_end(up_writer, before + total, back)
                elif dst.can_write_eof():
                    dst.write_eof()
        back = asyncio.create_task(copy(up_reader, writer, "bytes_in"))
        try:
            ends = await asyncio.gather(copy(reader, up_writer, "bytes_out"), back,
                                        return_exceptions=True)
            for end in ends:
                if isinstance(end, Exception):
                    raise end
            sizes["bytes_out"] += before
            await send_end(up_writer, sizes["bytes_out"], back)
        except BaseException:
            cut_off(up_writer)
            raise
        up_writer.close()
        return sizes




def tunnel_command(args, local_port: int) -> list[str]:
    return [args.ssh, "-F", "none", "-i", str(args.ssh_key), "-p", str(args.ssh_port),
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "PreferredAuthentications=publickey", "-o", "PasswordAuthentication=no",
            "-o", "KbdInteractiveAuthentication=no", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
            "-o", "RequestTTY=no", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
            "-o", "StrictHostKeyChecking=yes", "-o", f'UserKnownHostsFile="{args.known_hosts}"',
            "-o", "GlobalKnownHostsFile=none", "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-N", "-R", f"127.0.0.1:{GUEST_PORT}:127.0.0.1:{local_port}",
            "--", f"{args.ssh_user}@{args.ssh_host}"]


SAID_KEPT = FIELD_MAX


def _plain(data: bytes) -> str:
    """Bytes ssh printed, as text whose every character is printable ASCII: anything else
    (a line end included) written as an escape. Nothing in it can end or start a line,
    whatever reads it."""
    text = data.decode("utf-8", "replace").strip()
    return ascii(text)[1:-1]


async def read_said(stream: asyncio.StreamReader) -> tuple[bytes, bytes, int]:
    """Everything a stream gives until it ends, read as it comes, with only its first and
    its last SAID_KEPT bytes kept: (first, last, how many bytes in all). `last` holds only
    what came after `first`. Memory stays bounded however much is written."""
    first, last, total = bytearray(), bytearray(), 0
    while chunk := await stream.read(65536):
        total += len(chunk)
        room = SAID_KEPT - len(first)
        if room > 0:
            first += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            last = (last + chunk)[-SAID_KEPT:]
    return bytes(first), bytes(last), total


def tunnel_end_record(code: Optional[int], first: bytes, last: bytes, total: int) -> dict:
    """The "tunnel-end" record: ssh's exit code and what it printed as errors, bounded: its
    start ("said") and, when there was more, its end ("said_last") and how many bytes in
    between were not kept ("said_left_out"), with the number of bytes in all. Each part is
    escaped (_plain) and at most FIELD_MAX characters: the start's end and the end's start
    can lose a few characters to escapes."""
    record = {"event": "tunnel-end", "code": code, "said": _plain(first)[:FIELD_MAX],
              "said_bytes": total}
    if last:
        record["said_last"] = _plain(last)[-FIELD_MAX:]
        record["said_left_out"] = total - len(first) - len(last)
    return record


async def keep_tunnel(args, local_port: int, log: Log, job: int) -> None:
    """Hold the remote forward open; start it again whenever it ends. Each ssh is put
    in this program's kill-on-close job, so it can never outlive this program. What ssh
    prints as errors is read as it comes and only its start and end are kept (read_said):
    a server that makes it print without end cannot fill this program's memory."""
    if sys.platform == "darwin":
        import macproc as winproc
    else:
        import winproc
    wait = 2
    while True:
        if sys.platform == "darwin" and os.getppid() == 1:
            raise RuntimeError("The proxy supervisor is gone.")
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(*tunnel_command(args, local_port),
                                                    stdin=subprocess.DEVNULL,
                                                    stdout=subprocess.DEVNULL,
                                                    stderr=subprocess.PIPE)
        winproc.add_to_job(job, proc.pid)
        log.note({"event": "tunnel-start", "pid": proc.pid})
        first, last, total = await read_said(proc.stderr)
        await proc.wait()
        log.note(tunnel_end_record(proc.returncode, first, last, total))
        wait = 2 if time.monotonic() - started > 60 else min(wait * 2, 60)
        await asyncio.sleep(wait)


async def keep_switch(proxy: Proxy, answer: Callable[[bool], None]) -> None:
    """Follow the switch: off is answered only once everything has ended, and an answer that
    could not be written is written at the next look."""
    given = None
    while True:
        changed = proxy.switch.look()
        now = proxy.switch.on, proxy.switch.id
        ended = proxy.switch.on or await proxy.cut()
        if changed:
            proxy.log.note({"event": "switched", "on": now[0],
                            **({} if now[0] else {"reason": proxy.switch.why})})
        if ended and given != now:
            try:
                answer(now[0])
                given = now
            except OSError as e:
                if changed:
                    proxy.log.note({"event": "switch-not-answered", "error": str(e)})
        await asyncio.sleep(SWITCH_SECONDS)


async def keep_uplink(uplink: Uplink, log: Log, relays=None) -> None:
    while True:
        await asyncio.sleep(REFRESH_EVERY)
        try:
            await asyncio.to_thread(uplink.refresh)
        except Exception as e:
            log.note({"event": "uplink-check-failed", "error": str(e)})
        if relays is not None:
            await asyncio.to_thread(relays.ready, True)


def relay_wall(uplink: Uplink, start: Path | None = None):
    """The relays of the harness and the server of the run's model (relay_wall.py), looked up as the
    names of this machine are. `start`: the record of the machine's start, which names that server."""
    from relay_wall import RelayWall, store

    def lookup(name: str) -> list[str]:
        uplink.check_way_out()
        for server in PUBLIC_DNS:
            try:
                return dns_a(name, server, uplink.local)[0]
            except Refused:
                return []
            except OSError:
                continue
        return []

    return RelayWall(store(), lookup, start=start)


async def end_with(qemu, log: Log, proxy: Optional["Proxy"] = None) -> None:
    """End this program as soon as the QEMU process it serves is gone, with the refusals
    still held in memory written first (Refusals.close: a few lines; it never raises)."""
    while qemu.alive():
        await asyncio.sleep(1)
    log.note({"event": "qemu-gone", "pid": qemu.pid})
    if proxy is not None:
        proxy.refusals.close()
    os._exit(0)


async def serve(args) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if sys.platform == "darwin":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "macos"))
        import macproc as winproc
    else:
        import winproc
    qemu = winproc.open_process(args.qemu_pid)
    log = Log(args.log_dir)
    forget_port(args.log_dir, log)
    switch = Switch(args.log_dir.parent.parent / SWITCH_FILE)
    switch.look()
    if switch.run:
        log.mark = {"run": switch.run}


    import tempfile
    tempfile.tempdir = str(args.log_dir)
    if sys.platform == "darwin":
        global adapter_facts, interface_for
        adapter_facts, interface_for = winproc.adapter_facts, winproc.interface_for
    uplink = Uplink(args.cafile, on_change=log.note)
    try:
        uplink.refresh()
    except WayOutMoved as e:


        log.note({"event": "uplink-check-failed", "error": str(e)})
    except OSError as e:
        if switch.on:
            raise

        log.note({"event": "uplink-check-failed", "error": str(e)})


    limiter = Limiter(args.caps, record=log.write_carried, zone=args.shown_timezone)
    limiter.zone_file = args.zone_file
    counted = limiter.replay(log.carried(DAY))
    relays = relay_wall(uplink, args.log_dir.parent.parent / START_FILE)
    proxy = Proxy(Rule(args.block, uplink, relays), uplink, log, limiter, switch=switch)
    server = await asyncio.start_server(proxy.handle, "127.0.0.1", args.port, limit=MAX_HEAD)
    port = server.sockets[0].getsockname()[1]
    created = winproc.created(winproc.k32.GetCurrentProcess())
    log.write({"event": "listening", "address": f"127.0.0.1:{port}", "adapter": uplink.local,
               "on": switch.on, "qemu_pid": args.qemu_pid, "caps": asdict(args.caps),
               "counted_from_log": counted})
    try:
        record_port(args.log_dir, port, args.qemu_pid, created)
    except OSError as e:
        log.note({"event": "port-not-recorded", "error": str(e)})
    jobs =[keep_switch(proxy, lambda on: record_answer(args.log_dir, created, switch.id, on)),
            keep_uplink(uplink, log, relays), end_with(qemu, log, proxy),
            keep_listening(server, proxy, port, log),
            flush_refusals(proxy)]
    if args.tunnel:
        jobs.append(keep_tunnel(args, port, log, winproc.kill_job()))
    try:
        await asyncio.gather(*jobs)
    except Exception as e:
        log.note({"event": "fatal", "error": f"{type(e).__name__}: {e}"})
        proxy.refusals.close()
        os._exit(1)


LISTEN_CHECK_SECONDS = 1.0



PORT_FILE = "proxy-port.json"


def record_port(folder: Path, port: int, qemu_pid: int, created: Optional[int]) -> None:
    """Write PORT_FILE whole (a temporary file, then replaced). Raises OSError."""
    _publish(folder / PORT_FILE, {"pid": os.getpid(), "created": created, "port": port,
                                  "qemu_pid": qemu_pid})


def record_answer(folder: Path, created: int | None, number: str, on: bool) -> None:
    """Write SWITCH_ANSWER whole: this proxy, the switching it follows and what it does now.
    Raises OSError."""
    _publish(folder / SWITCH_ANSWER, {"pid": os.getpid(), "created": created, "id": number,
                                      "on": on})


def _publish(path: Path, record: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(record), encoding="ascii")
    os.replace(tmp, path)


def forget_port(folder: Path, log: Log) -> None:
    """Delete an earlier proxy's PORT_FILE at the start, so none outlives its proxy here
    (a start that then fails leaves none). A file that cannot be deleted is noted."""
    try:
        (folder / PORT_FILE).unlink(missing_ok=True)
    except OSError as e:
        log.note({"event": "port-not-forgotten", "error": str(e)})


def listening(server) -> bool:
    """Whether the server still has a listening socket that is open."""
    return bool(server.sockets) and all(s.fileno() != -1 for s in server.sockets)


async def keep_listening(server, proxy: "Proxy", port: int, log: Log) -> None:
    """On Windows, asyncio closes a listening socket for good when one accept fails (a
    client that resets at that moment), and serves nothing more while the program goes
    on. Its socket is looked at every second; when it is gone, the same port is
    listened on again (the tunnel leads to it). Raises (the program then ends, failing
    closed) when that cannot be done."""
    while True:
        await asyncio.sleep(LISTEN_CHECK_SECONDS)
        if listening(server):
            continue
        server.close()
        server = await asyncio.start_server(proxy.handle, "127.0.0.1", port, limit=MAX_HEAD)
        log.note({"event": "listening again", "address": f"127.0.0.1:{port}",
                  "why": "the listening socket had been closed (a failed accept)"})


async def flush_refusals(proxy: "Proxy") -> None:
    """The counts of grouped refusals written when their stretch ends (Refusals)."""
    while True:
        await asyncio.sleep(REFUSAL_LOG_SECONDS)
        proxy.refusals.flush()




def selftest() -> None:
    uplink = Uplink(None)
    uplink.public, uplink.known_at = {ipaddress.ip_address("203.0.113.7")}, time.monotonic()
    uplink.local = source_for("1.1.1.1")
    rule = Rule([], uplink)
    refused = ["127.0.0.1", "10.0.2.2", "10.0.2.3", "192.168.0.1", "192.168.7.20", "172.20.0.1",
               "169.254.169.254", "100.100.100.100", "100.64.0.1", "25.0.0.9", "224.0.0.251",
               "239.255.255.250", "255.255.255.255", "0.0.0.0", "240.0.0.1", "198.18.0.1",
               "203.0.113.7", "::1", "2606:4700:4700::1111", "fe80::1", "::ffff:127.0.0.1"]
    for ip in refused:
        try:
            rule.check(ip, 443)
        except Refused:
            continue
        raise SystemExit(f"FAIL: {ip} was allowed")
    for ip in ["1.1.1.1", "151.101.1.69"]:
        rule.check(ip, 443)
    uplink.own = {ipaddress.ip_address("151.101.1.69")}
    try:
        rule.check("151.101.1.69", 443)
        raise SystemExit("FAIL: an address of this PC itself was allowed")
    except Refused:
        uplink.own = set()
    for bad_port in (25, 0, 70000):
        try:
            rule.check("1.1.1.1", bad_port)
            raise SystemExit(f"FAIL: port {bad_port} was allowed")
        except Refused:
            pass
    uplink.known_at -= ADDRESS_STALE + 1
    try:
        rule.check("1.1.1.1", 443)
        raise SystemExit("FAIL: allowed while the home's address was unknown")
    except Refused:
        pass
    for name in ["localhost", "a" * 300, "bad name", "ex\u00e4mple.com", ""]:
        try:
            check_name(name)
            raise SystemExit(f"FAIL: name {name[:20]!r} was accepted")
        except Refused:
            pass
    print(f"selftest ok: {len(refused)} addresses refused, this PC's own address refused, "
          f"ports 25/0/70000 refused, stale home address refuses all, bad names refused")


def windows_ssh() -> str:
    """Windows' own ssh, wherever Windows is, as harness/config.py and config.ps1 write it."""
    if sys.platform == "darwin":
        return "/usr/bin/ssh"
    usual = r"C:\Windows\System32"
    found = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(found, len(found))
    folder = found.value if size and found.value.casefold() != usual.casefold() else usual
    return folder + r"\OpenSSH\ssh.exe"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=0, help="host port on 127.0.0.1 (0: any free one)")
    p.add_argument("--log-dir", type=Path)
    p.add_argument("--qemu-pid", type=int, help="end when this process ends")
    p.add_argument("--block", action="append", default=[], help="another CIDR range to refuse")
    p.add_argument("--tunnel", action="store_true", help="hold the ssh remote forward into the model's machine")
    p.add_argument("--ssh", default=windows_ssh())
    p.add_argument("--ssh-user", default="user",
                   help="the account of the model's machine the tunnel logs in as: \"user\", or the "
                        "harness's own account there, with its own key (--ssh-key)")
    p.add_argument("--ssh-key", type=Path)
    p.add_argument("--known-hosts", type=Path)
    p.add_argument("--ssh-host", default="127.0.0.1")
    p.add_argument("--ssh-port", type=int, help="the port on this PC of the machine's ssh")
    p.add_argument("--cafile", help="CA bundle for the public-address checks")
    for f in fields(Caps):
        p.add_argument(f"--{f.name.replace('_', '-')}", default=f.default,
                       type=float if f.name == "gb_out_per_day" else int,
                       help=f"rate cap (default {f.default:g}; only ever lower)")
    p.add_argument("--shown-timezone", default="UTC",
                   help='the zone of the times the model\'s machine is told, as the life\'s '
                        'shown_timezone: "local", "UTC" or a zone name')
    p.add_argument("--zone-file", type=Path,
                   help="a file that, when present, names the zone in place of --shown-timezone "
                        "(Start the model.cmd writes the zone of the life it starts there)")
    p.add_argument("--selftest", action="store_true")
    args = p.parse_args()
    try:
        shown_zone(args.shown_timezone)
    except ValueError as e:
        p.error(str(e))
    try:
        args.caps = Caps(**{f.name: getattr(args, f.name) for f in fields(Caps)})
    except ValueError as e:
        p.error(str(e))
    if args.selftest:
        selftest()
        return
    if not (args.log_dir and args.qemu_pid):
        p.error("--log-dir and --qemu-pid are required")
    if args.tunnel and not (args.ssh_key and args.known_hosts and args.ssh_port):
        p.error("--tunnel needs --ssh-key, --known-hosts and --ssh-port")
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
