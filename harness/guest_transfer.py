"""Files the owner sends to, or takes from, the machine assigned to one run.

Nothing here reaches a machine. The host passes in `route(target, request, stream)`, which
returns a Receipt. No route is wired. The route owes this, on the PC's side:
  - it connects to `request.port` on this PC only, the port just proven to be this machine's;
  - it returns within `request.seconds`, and once `request.idle_seconds` pass without a byte
    moved. At either limit it first ends its own ssh process, then returns. The service stops
    waiting at the same limits, but it cannot end that process;
  - the name goes in the input stream or as hex, never as text in the ssh command.
On the machine's side:
  - its command ends by a time limit of its own there, also when the connection is lost;
  - only regular files. A link is not followed, and a pipe or device is not opened;
  - one fixed folder there. The request's name is a file in it, never a path, link or command;
  - put: read `stream` to its end into a private new file without an execute permission, check
    size and SHA-256 there, then publish it in one step. "exists" (nothing changed) when the
    name is taken and `replace` is False. "refused" only when surely nothing was or will be put;
  - look: "done" with the size and SHA-256 of what is there now, or "missing";
  - get: write at most `max_bytes` to `stream`, "done" with the size and SHA-256 read there.
Anything else, an exception included, is not an answer. What the machine reports is as true as
the machine: its root account can change the file or the report.

Owner uploads wait in a private host folder outside runs, machines and scripts. Files that come
out are untrusted. They stay under the run's own folder as `<name>.untrusted`, which no program
is registered to open, and are never read as anything but bytes.
"""

import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing, contextmanager, suppress
from dataclasses import KW_ONLY, dataclass
from pathlib import Path

from . import power, startwindow
from .backup import _DEVICES
from .config import Settings
from .control import file_lock
from .fixture_targets import direct
from .machine_assignment import MachineRegistry, MachineTarget, _digest, _local, _separate
from .machine_checkpoint import _route_settings
from .owner_checkpoints import _storage
from .run_draft import DraftConflict
from .run_library import _identity
from .run_prepare import _publish

FROM_MACHINE = "from-machine"
SUFFIX = ".untrusted"
NAME_CHARS = 120
NAME_BYTES = 200
_RESERVED = _DEVICES | {"CONIN$", "CONOUT$", "CLOCK$"}
_RESERVED |= {device + digit for device in ("COM", "LPT") for digit in "0\u00b9\u00b2\u00b3"}
_BLOCK = 1024 * 1024
_DAY = 86400
_KEY = re.compile("[0-9a-f]{32}")
_SHA = re.compile("[0-9a-f]{64}")
_COLUMNS = "id, direction, name, size, sha256, state"
_calls = {}


class TransferError(Exception):
    """The transfer was refused or could not be verified. No private path is named."""


class TransferConflict(TransferError):
    """A stated limit, an existing file or another transfer stands in the way."""


@dataclass(frozen=True)
class Limits:
    """`files` counts each direction's records of one run, `total_bytes` what the PC holds.

    One call to the machine gets `seconds` in all and `idle_seconds` without a byte moved.
    """

    file_bytes: int = 100 * 2**20
    files: int = 200
    total_bytes: int = 2**30
    seconds: float = 600
    idle_seconds: float = 60


@dataclass(frozen=True)
class Transfer:
    """In: staged, sending, arrived or unknown. Out: fetching, stored or unknown."""

    transfer_id: str
    direction: str
    name: str
    size: int
    sha256: str | None
    state: str


@dataclass(frozen=True)
class Request:
    action: str
    transfer_id: str
    name: str
    port: int
    seconds: float
    idle_seconds: float
    size: int | None = None
    sha256: str | None = None
    replace: bool = False
    max_bytes: int | None = None


@dataclass(frozen=True)
class Receipt:
    status: str
    size: int | None = None
    sha256: str | None = None


def check_name(name) -> str:
    """One plain file name that means the same file on Windows and Linux."""
    if (
        type(name) is not str
        or not 0 < len(name) <= NAME_CHARS
        or not name.isprintable()
        or unicodedata.normalize("NFC", name) != name
        or len(name.encode()) > NAME_BYTES
        or re.search(r'[\\/:*?"<>|~]', name)
        or name[0] in ".- "
        or name[-1] in ". "
        or name.partition(".")[0].rstrip().upper() in _RESERVED
    ):
        raise TransferError("Use a plain file name without folders or special characters.")
    return name


def _require(value):
    if value is not True:
        raise ValueError


@contextmanager
def _private():
    try:
        yield
    except TransferError:
        raise
    except Exception:
        raise TransferError("The transfer could not be verified.") from None


def _hash(stream):
    digest, size = hashlib.sha256(), 0
    while block := stream.read(_BLOCK):
        digest.update(block)
        size += len(block)
    return size, digest.hexdigest()


class _End:
    """The PC's end of one call. Dead once the call is over, also for a route still running."""

    def __init__(self, stream):
        self._stream, self._lock = stream, threading.Lock()
        self.open, self.moved = True, time.monotonic()

    def close(self):
        with self._lock:
            self.open = False


class _Source(_End):
    """The only thing a route may read from."""

    def read(self, size=-1) -> bytes:
        with self._lock:
            if not self.open:
                raise TransferConflict("The transfer is over.")
            if data := self._stream.read(size):
                self.moved = time.monotonic()
            return data


class _Sink(_End):
    """The only thing a route may write to."""

    def __init__(self, stream, limit):
        super().__init__(stream)
        self._limit, self._digest = limit, hashlib.sha256()
        self.size, self.over = 0, False

    def write(self, data) -> int:
        data = bytes(memoryview(data))
        with self._lock:
            self.over = self.over or self.size + len(data) > self._limit
            if self.over or not self.open:
                raise TransferConflict("The file is larger than allowed, or the transfer is over.")
            self._digest.update(data)
            self._stream.write(data)
            self.size += len(data)
            if data:
                self.moved = time.monotonic()
        return len(data)

    def finish(self):
        self.close()
        self._stream.flush()
        os.fsync(self._stream.fileno())
        return self.size, self._digest.hexdigest()


def _create(path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def _same_file(path, other):
    """What the disk says. Windows and Python differ on which spellings are one name."""
    try:
        return os.path.samestat(path.lstat(), other.lstat())
    except OSError:
        return False


@dataclass(eq=False, frozen=True, repr=False)
class GuestTransfer:
    """One run's transfers, one at a time. `store` is an existing private host folder.

    Every act takes the owner's `authorize`, which must return True at the start and again
    immediately before anything reaches the machine or the run's folder.
    """

    registry: MachineRegistry
    assignment_id: str
    target: MachineTarget
    store: Path
    _: KW_ONLY
    route: object
    limits: Limits = Limits()

    def __post_init__(self):
        with _private():
            _require(callable(self.route))
            for seconds in (self.limits.seconds, self.limits.idle_seconds):
                _require(type(seconds) in (int, float) and 0 < seconds <= _DAY)
            self._assigned()
            _local(self.store)
            _storage(self.store)
            target = self.target
            for path in (target.life, target.machine, target.scripts):
                _require(_separate(self.store, path))

    def _assigned(self):
        _require(self.registry.verify(self.assignment_id, self.target))

    def _serving(self):
        """This machine runs now, for this run, and its port is its own. Else an exception.

        Returns what must be the same again after a contact: port, machine, supervisor, start.
        Copied machines can share a port and host keys, so neither ssh nor the last start's
        record tells them apart.
        """
        life, vm = self.target.life, power.VmPaths.at(self.target.machine)
        port = _route_settings(life, self.target.machine, self.target.scripts)[0]["vm_port"]
        self._assigned()
        record = startwindow.last_start(vm)
        _require(record is not None and Path(record["life_folder"]) == life)
        settings = Settings(data_dir=life / "data", world_dir=life / "world")
        _require(power.stop_marks(settings, vm) == (None, None))
        _require(startwindow.stopping(vm) is None)
        known, supervisor = power.ready_supervisor(vm)
        _require(known and supervisor is not None)
        seen = power._machine_processes(vm)
        _require(seen.complete and len(seen.verified) == 1)
        _require(power.tcp_listeners().get(port) == set(seen.verified))
        return port, seen.verified, (supervisor["pid"], supervisor["created"]), record

    def _contact(self):
        """`_serving`, and no earlier call of this run still at work after its time limit."""
        earlier = _calls.get(self.assignment_id)
        if earlier is not None and earlier.is_alive():
            raise TransferConflict("An earlier transfer with this machine has not ended yet.")
        return self._serving()

    def _still(self, seen):
        try:
            return self._serving() == seen
        except Exception:
            return False

    @property
    def _folder(self):
        return self.store / self.assignment_id

    @property
    def _arrivals(self):
        return self.target.life / FROM_MACHINE

    def _part(self, row):
        if row.direction == "in":
            return self._folder / f"{row.transfer_id}.part"
        return self._arrivals / f".{row.transfer_id}.part"

    def _stored(self, name):
        return self._arrivals / (name + SUFFIX)



    @contextmanager
    def _database(self):
        path = self._folder / "transfers.db"
        for suffix in ("", "-journal", "-wal", "-shm"):
            _identity(path.with_name(path.name + suffix), optional=True)
        owner = _digest((self.assignment_id, _identity(self.target.life, directory=True)))
        with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                db.execute("CREATE TABLE run (owner BLOB)")
                db.execute("INSERT INTO run VALUES (?)", (owner,))
                db.execute("""CREATE TABLE transfers (id TEXT PRIMARY KEY, direction TEXT,
                    name TEXT, size INTEGER, sha256 TEXT, state TEXT)""")
                db.execute("PRAGMA user_version=1")
            db.execute("COMMIT")
            _require(db.execute("SELECT owner FROM run").fetchall() == [(owner,)])
            yield db

    @contextmanager
    def _session(self, authorize):
        with _private():
            _require(authorize())
            self._assigned()
            self._folder.mkdir(mode=0o700, exist_ok=True)
            _local(self._folder)
            lock = self._folder / "transfer.lock"
            _identity(lock, optional=True)
            with file_lock(lock, 0) as held:
                if not held:
                    raise TransferConflict("Another transfer of this run is in progress.")
                with self._database() as db:
                    self._recover(db)
                    yield db

    def _rows(self, db):
        rows = [
            Transfer(*row)
            for row in db.execute(f"SELECT {_COLUMNS} FROM transfers ORDER BY rowid DESC")
        ]
        for row in rows:
            check_name(row.name)
            _require(_KEY.fullmatch(row.transfer_id) is not None)
            _require(row.direction in ("in", "out") and type(row.size) is int)
            _require(row.sha256 is None or _SHA.fullmatch(row.sha256) is not None)
        return rows

    def _row(self, db, transfer_id, *states):
        for row in self._rows(db):
            if row.transfer_id == transfer_id and row.state in states:
                return row
        raise TransferConflict("This transfer is unknown or not in a state for that.")

    @staticmethod
    def _set(db, row, state):
        db.execute("UPDATE transfers SET state=? WHERE id=?", (state, row.transfer_id))
        return Transfer(row.transfer_id, row.direction, row.name, row.size, row.sha256, state)

    @staticmethod
    def _measured(db, row, measured):
        db.execute("UPDATE transfers SET size=?, sha256=? WHERE id=?", (*measured, row.transfer_id))
        return Transfer(row.transfer_id, row.direction, row.name, *measured, row.state)

    def _drop(self, db, row):
        self._part(row).unlink(missing_ok=True)
        db.execute("DELETE FROM transfers WHERE id=?", (row.transfer_id,))

    def _recover(self, db):
        """Settle what an ended process left. The lock proves none of it still runs here."""
        for row in self._rows(db):
            if row.state == "receiving":
                self._drop(db, row)
            elif row.state == "sending":
                self._set(db, row, "unknown")
            elif row.state == "arrived":
                self._part(row).unlink(missing_ok=True)
            elif row.state == "fetching":

                if row.sha256 is None or direct(self._part(row), optional=True):
                    self._drop(db, row)
                else:
                    self._settle_stored(db, row)

    def _begin(self, db, direction, name, state):
        """Reserve one place. Returns the row and how many bytes it may hold."""
        rows = self._rows(db)
        if sum(row.direction == direction for row in rows) >= self.limits.files:
            raise TransferConflict("This run has reached its number of files.")
        room = self.limits.total_bytes - sum(row.size for row in rows if row.state != "arrived")
        if room <= 0:
            raise TransferConflict("This run has reached its total size.")
        row = Transfer(secrets.token_hex(16), direction, name, 0, None, state)
        db.execute(
            f"INSERT INTO transfers ({_COLUMNS}) VALUES (?,?,?,?,?,?)",
            (row.transfer_id, direction, name, 0, None, state),
        )
        return row, min(room, self.limits.file_bytes)

    @contextmanager
    def _verified(self, path, row):
        """The exact recorded bytes, open at their start."""
        identity = _identity(path)
        with path.open("rb") as stream:
            if _hash(stream) != (row.size, row.sha256) or _identity(path) != identity:
                raise TransferError("The kept file has changed. Nothing was used.")
            stream.seek(0)
            yield stream



    def entries(self, *, authorize) -> list[Transfer]:
        """Newest first. During a transfer this shows it as it stands, and settles nothing."""
        try:
            with self._session(authorize) as db:
                return self._rows(db)
        except TransferConflict:
            with _private(), self._database() as db:
                return self._rows(db)

    def stage(self, name, chunks, *, sha256=None, authorize) -> Transfer:
        """Keep an owner's upload on the PC. `sha256`, when given, is what the sender counted."""
        check_name(name)
        with self._session(authorize) as db:
            row, limit = self._begin(db, "in", name, "receiving")
            try:
                with _create(self._part(row)) as stream:
                    sink = _Sink(stream, limit)
                    for chunk in chunks:
                        sink.write(chunk)
                    measured = sink.finish()
                if sha256 is not None and sha256 != measured[1]:
                    raise TransferError("The upload is damaged. Nothing was kept.")
                _require(authorize())
                return self._set(db, self._measured(db, row, measured), "staged")
            except Exception:
                self._drop(db, row)
                raise

    def discard(self, transfer_id, *, authorize) -> None:
        """Remove a waiting copy from the PC, or the record of one sent. Never a file there.

        The record of a file that came out stays while the file does, so it is still counted.
        """
        with self._session(authorize) as db:
            row = self._row(db, transfer_id, "staged", "unknown", "arrived")
            if row.direction == "out" and _identity(self._stored(row.name), optional=True):
                raise TransferConflict("The file is still in the run's folder. Check it again.")
            self._drop(db, row)

    @contextmanager
    def contents(self, transfer_id, *, authorize):
        """The bytes of a file that came out, for the owner to download as an attachment only."""
        with self._session(authorize) as db:
            row = self._row(db, transfer_id, "stored")
            _local(self._arrivals)
            with self._verified(self._stored(row.name), row) as stream:
                yield stream



    def _request(self, action, row, seen, **more):
        limits = self.limits
        return Request(
            action, row.transfer_id, row.name, seen[0], limits.seconds, limits.idle_seconds, **more
        )

    def _ask(self, request, end=None):
        """The route's answer, or None when it gave none that can be read within its time."""
        answers = []

        def call():
            with suppress(Exception):
                answers.append(self.route(self.target, request, end))

        worker = threading.Thread(target=call, daemon=True)
        began = time.monotonic()
        _calls[self.assignment_id] = worker
        try:
            worker.start()
            while worker.is_alive():
                idle_end = (end.moved if end else began) + request.idle_seconds
                left = min(began + request.seconds, idle_end) - time.monotonic()
                if left <= 0:
                    return None
                worker.join(left)
        finally:
            if end:
                end.close()
        return answers[0] if answers and type(answers[0]) is Receipt else None

    def _look(self, row, seen=None):
        """Whether the machine holds exactly this file: "same", "missing" or "unknown".

        `seen` is the machine an earlier contact was with. It must be the same one.
        """
        try:
            now = self._contact()
            _require(seen in (None, now))
            answer = self._ask(self._request("look", row, now))
            _require(self._still(now))
        except Exception:
            return "unknown"
        if answer == Receipt("done", row.size, row.sha256):
            return "same"
        return "missing" if answer == Receipt("missing") else "unknown"

    def _arrived(self, db, row):
        row = self._set(db, row, "arrived")
        with suppress(OSError):
            self._part(row).unlink(missing_ok=True)
        return row

    def send(self, transfer_id, *, replace=False, authorize) -> Transfer:
        """Arrived only when a second look there finds the same bytes, else unknown."""
        with self._session(authorize) as db:
            _require(type(replace) is bool)
            prior = self._row(db, transfer_id, "staged", "unknown")
            with self._verified(self._part(prior), prior) as stream:
                row = self._set(db, prior, "sending")
                try:
                    seen = self._contact()
                    _require(authorize())
                except Exception:
                    self._set(db, row, prior.state)
                    raise
                file = {"size": row.size, "sha256": row.sha256, "replace": replace}
                answer = self._ask(self._request("put", row, seen, **file), _Source(stream))
            status = answer.status if answer and self._still(seen) else None
            if status == "refused" or (status == "exists" and not replace):
                self._set(db, row, prior.state)
                if status == "exists":
                    raise TransferConflict("The machine already has a file of this name.")
                raise TransferError("The machine refused the file.")
            if status == "done" and self._look(row, seen) == "same":
                return self._arrived(db, row)
            return self._set(db, row, "unknown")

    def check(self, transfer_id, *, authorize) -> Transfer:
        """Look again after an unknown result. "staged" means it is not there now.

        For a file that came out, look at the PC's own copy. The machine is not asked.
        """
        with self._session(authorize) as db:
            row = self._row(db, transfer_id, "unknown")
            if row.direction == "out":
                return self._settle_stored(db, row)
            found = self._look(row)
            if found == "same":
                return self._arrived(db, row)
            return self._set(db, row, "staged") if found == "missing" else row



    def _free(self, name, replace):
        """The place for an arrival. A link or folder there is refused even with `replace`."""
        path = self._stored(name)
        if _identity(path, optional=True) and not replace:
            raise TransferConflict("A file of this name was already taken from the machine.")
        return path

    def _settle_stored(self, db, row):
        """After the rename: believe only what the PC now holds."""
        try:
            with self._verified(self._stored(row.name), row):
                pass
        except (OSError, ValueError, RuntimeError, TransferError):
            return self._set(db, row, "unknown")
        for other in self._rows(db):
            if (
                other.direction == "out"
                and other.transfer_id != row.transfer_id
                and _same_file(self._stored(other.name), self._stored(row.name))
            ):
                self._drop(db, other)
        return self._set(db, row, "stored")

    def fetch(self, name, *, replace=False, authorize) -> Transfer:
        """Take one named file out. It appears whole under the run's folder, or not at all."""
        check_name(name)
        with self._session(authorize) as db:
            _require(type(replace) is bool)
            seen = self._contact()
            self._arrivals.mkdir(mode=0o700, exist_ok=True)
            _local(self._arrivals)
            place = _identity(self._arrivals, directory=True)
            self._free(name, replace)
            row, limit = self._begin(db, "out", name, "fetching")
            part = self._part(row)
            published = False
            try:
                measured = self._receive(row, seen, limit, authorize)
                row = self._measured(db, row, measured)
                _require(self._still(seen))
                _require(authorize())
                _local(self._arrivals)
                _require(_identity(self._arrivals, directory=True) == place)
                path = self._free(name, replace)
                with self._verified(part, row):
                    pass
                if replace:
                    os.replace(part, path)
                else:
                    _publish(part, path)
                published = True
            except DraftConflict:
                self._drop(db, row)
                raise TransferConflict("A file of this name has just arrived.") from None
            except Exception:
                if not published:
                    self._drop(db, row)
                raise
            return self._settle_stored(db, row)

    def _receive(self, row, seen, limit, authorize):
        with _create(self._part(row)) as stream:
            sink = _Sink(stream, limit)
            _require(authorize())
            answer = self._ask(self._request("get", row, seen, max_bytes=limit), sink)
            measured = sink.finish()
        if sink.over:
            raise TransferConflict("The file is larger than this run may still take.")
        if answer == Receipt("missing"):
            raise TransferConflict("The machine has no file of this name.")
        if answer != Receipt("done", *measured):
            raise TransferError("The file did not come out whole. Nothing was kept.")
        return measured
