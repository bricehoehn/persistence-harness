"""Brings the files of the owner's messages onto the model's machine, and the model's own to the owner.

`Carrier` is a thread of the harness's: the model never waits for it. For each message in the inbox
that has files (mail_files.py), oldest first, it sends the bytes to a place of their own on that
machine (guest_files.py), piece by piece, goes on after a break where it was, and puts them into
FOLDER of the model's account. Only then is the message one that can be delivered
(mailbox.new_mail). With the post program the last step waits for the delivery itself
(`Posting._post_deliver`), so nothing is there before the message is listed.

The owner can take a message back until its files are being put in place: `landing`, the mark for
it, and the message's own file are looked at in the opposite order by the two sides, so at
least one of them sees the other."""

from __future__ import annotations

import errno
import hashlib
import shutil
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path

from . import archive as A
from . import mail_files, mailbox
from .config import Settings
from .guest_files import (
    GROUP,
    GROUP_FILES,
    ROOM,
    GuestCalledOff,
    GuestFiles,
    GuestRefused,
    GuestUnavailable,
)
from .mail_files import (
    LANDED,
    PLAN,
    STAGED,
    Batch,
    FilesRefused,
    One,
    read_json,
    size_words,
    write_json,
)

FOLDER = "Downloads"
LOOK_SECONDS = 1.0
AGAIN_SECONDS = 60.0
REST_SECONDS = 5.0
SAY_EVERY = 0.5
TRIES, PATIENCE = 3, 10.0
ROUNDS = 5
_BLOCK = 1024 * 1024

NO_ROOM = "Its computer has {free} free, and these files need {need}."
CANNOT = "The files could not be put into its computer ({why}). It is tried again every minute."
SILENT = "it does not answer"
HERE = "a file could not be read on this PC"
UNREADABLE = (
    "The list of its files cannot be read on this PC. Take the message back and send it again with "
    "the files."
)
_WHY = {
    "place": "there is no folder for them",
    "full": "its disk is full",
    "damaged": "they arrived damaged",
    "lost": "they were gone from it again",
}


class Carrier:
    """`note`: takes the notes of what is about to be written there, for the owner's record of the
    model's files. `landed`: called when a message can be delivered."""

    def __init__(
        self,
        s: Settings,
        guest: GuestFiles,
        *,
        allowed: Callable[[], bool],
        log: Callable[[str], None] = lambda text: None,
        note: Callable[[list[dict]], None] = lambda entries: None,
        landed: Callable[[], None] = lambda: None,
    ):
        self.s, self.guest, self.allowed = s, guest, allowed
        self.log, self.note, self.landed = log, note, landed
        self.into = f"{guest.home}/{FOLDER}"
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self._again: dict[str, float] = {}
        self._problems: dict[str, str] = {}
        self._going: dict | None = None
        self._faults: dict[str, tuple[int, float]] = {}
        self._moving = False
        self._least: dict[str, int] = {}
        self._left: set[str] | None = None
        self._staged: set[str] = set()
        self._cleared = False


        self.placing = threading.RLock()
        self._said = 0.0
        self._failing = False

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="files", daemon=True)
            self._thread.start()

    def end(self) -> None:
        """Nothing is begun from now on, and what is under way is ended. Never waits."""
        self._done.set()

    def _off(self) -> bool:
        return self._done.is_set() or not self.allowed()

    def _run(self) -> None:
        while not self._done.is_set():
            rest = LOOK_SECONDS
            try:
                if not self._off():
                    self.look()
                self._failing = False
            except GuestCalledOff:
                pass
            except Exception as error:
                rest = REST_SECONDS
                if not self._failing:
                    self._failing = True
                    self.log(f"files of a message did not go through (tried again): {error}")
            self._done.wait(rest)



    def look(self) -> None:
        waiting = {}
        with self.placing:
            for message in mailbox.inbox_files(self.s):
                batch = mail_files.of_message(message)
                if batch and not batch.landed() and not self._told_again(batch):
                    waiting[message.name] = message, batch
            self._clear_here()
        for kept in (self._problems, self._again, self._faults, self._least):
            for name in kept.keys() - waiting.keys():
                kept.pop(name, None)
        if not self._cleared:
            self._cleared = True
            with suppress(GuestUnavailable, GuestRefused):
                self.guest.clear(map(key_of, waiting))
        for name in self._staged - waiting.keys():
            self._staged.discard(name)
            self._drop(name)
        fault = None
        for name, (message, batch) in waiting.items():
            staged = self.s.post_program and batch.staged() is not None
            if staged:
                self._staged.add(name)
            if time.monotonic() < self._again.get(name, 0.0):
                continue
            if staged:
                self._problems.pop(name, None)
                continue
            if batch.spoiled():
                if message.is_file():
                    self._problem(name, UNREADABLE, again=float("inf"))
                continue
            begun = time.monotonic()
            try:
                self._carry(message, batch, [key_of(other) for other in waiting])
            except GuestCalledOff:
                if self._off():
                    raise
                self._drop(name)
            except (GuestRefused, _DoesNotFit) as error:
                self._refused(name, error)
            except Exception as error:
                if not message.is_file():
                    self._drop(name)
                    continue
                silent = isinstance(error, GuestUnavailable)
                if not self._too_long(name, begun):
                    fault = error
                elif silent:
                    for other in waiting:
                        self._problem(other, CANNOT.format(why=SILENT))
                else:
                    self._problem(name, CANNOT.format(why=HERE))
                if silent:
                    break
            else:
                self._faults.pop(name, None)
        if fault is not None:
            self._write_state()
            raise fault
        self._say(None, 0, 0)

    def _too_long(self, name: str, begun: float) -> bool:
        """Whether a fault with the files of a message holds up those behind it no longer. One
        that comes further each time is not at fault."""
        count, since = (0, begun) if self._moving else self._faults.get(name, (0, begun))
        self._moving = False
        self._faults[name] = count + 1, since
        return count + 1 >= TRIES or time.monotonic() - since >= PATIENCE

    def _refused(self, name: str, error: Exception) -> None:
        if isinstance(error, _DoesNotFit):
            return self._problem(name, str(error))
        if error.why == "full":
            self._drop(name)
        self._problem(name, CANNOT.format(why=_WHY.get(error.why, "it refused")))

    def _drop(self, name: str) -> None:
        with suppress(GuestUnavailable, GuestRefused):
            self.guest.drop(key_of(name))

    def _problem(self, name: str, words: str, again: float = AGAIN_SECONDS) -> None:
        """Said to the owner once, and to the page; tried again later. It holds up no other message
        (mailbox.new_mail)."""
        if self._problems.get(name) != words:
            self.log(f"the files of the message {name}: {words}")
        self._problems[name] = words
        self._again[name] = time.monotonic() + again

    def _told_again(self, batch: Batch) -> bool:
        """Where its files are was written and cannot be read (a drive's fault): written again from
        what was meant to be."""
        if not (batch.folder / LANDED).exists() or batch.spoiled():
            return False
        try:
            self._placed(batch)
        except OSError:
            return False
        return True

    def _placed(self, batch: Batch) -> list[dict]:
        moves, staged = dict(batch.plan()["moves"]), batch.staged()
        placed = _placed(batch, batch.entries(), moves, self.into, staged)
        write_json(batch.folder / LANDED, {"entries": placed})
        return placed

    def _clear_here(self) -> None:
        """The bytes of files that are there by now, where another program held them at the time."""
        folder = self.s.mail_in_dir
        if self._left is None:
            found = [*folder.glob(f"*{mail_files.SUFFIX}"), *folder.glob(f"delivered/*{mail_files.SUFFIX}")]
            self._left = {p.name.removesuffix(mail_files.SUFFIX) for p in found}
        for name in list(self._left):
            for message in (folder / name, folder / "delivered" / name):
                batch = mail_files.of_message(message)
                if batch is None:
                    continue
                with suppress(FilesRefused, OSError):
                    if batch.landed() and not batch.drop_bytes():
                        break
            else:
                self._left.discard(name)

    def _say(self, name: str | None, done: int, size: int) -> None:
        """For the page: how far it is (ui/life.py). Only what is new is written."""
        now = time.monotonic()
        if name and done < size and now - self._said < SAY_EVERY:
            return
        self._going = {"name": name, "done": done, "bytes": size} if name else None
        self._write_state()
        self._said = now

    def _write_state(self) -> None:
        path = mailbox.files_state(self.s)
        said = {"going": self._going, "problems": self._problems}
        if read_json(path) != said and (self._going or self._problems or path.exists()):
            with suppress(OSError):
                write_json(path, said, through=False)



    def _carry(self, message: Path, batch: Batch, keep: list[str]) -> None:
        key, files = key_of(message.name), batch.files()
        size = sum(one.size for one in files)

        def gone() -> bool:
            return self._off() or not message.is_file()

        if batch.staged() is None:
            for _ in range(2):
                self._send(key, message.name, batch, files, keep, size, gone)
                rows = self._counted(batch, files, gone)
                bad, needs = self.guest.check(key, rows, size, stop=gone)
                if not bad:
                    break
            else:
                raise GuestRefused("damaged")
            sums = {str(row["n"]): row["sha256"] for row in rows}
            with self.placing:
                write_json(batch.folder / STAGED, {"sha256": sums, "needs": needs})
        self._problems.pop(message.name, None)
        if self.s.post_program:
            self._staged.add(message.name)
        else:
            self.land(message)
        self.landed()

    def _send(self, key, name, batch: Batch, files: list[One], keep, size: int, gone) -> None:
        free, have, whole = self.guest.begin(key, keep, stop=gone)
        at = {}
        for one in files:
            there = one.size if one.path in whole else have.get(one.n, -1)
            at[one.n] = there if there <= one.size else 0
        left = sum(one.size - max(0, at[one.n]) for one in files)
        if free < left + ROOM:
            need = size_words(left + ROOM)
            raise _DoesNotFit(NO_ROOM.format(free=size_words(free), need=need))
        done = size - left
        self._moving = left < self._least.get(name, left)
        self._least[name] = min(left, self._least.get(name, left))

        def moved(count: int) -> None:
            nonlocal done
            done += count
            self._say(name, done, size)

        self._say(name, done, size)
        for group in _groups(files, at):
            pieces = [
                (one.n, start, length, _blocks(batch.data(one.n), start, length, moved))
                for one, start, length in group
            ]
            self.guest.put(key, pieces, sum(piece[2] for piece in pieces), stop=gone)

    def _counted(self, batch: Batch, files: list[One], gone) -> list[dict]:
        return [
            {
                "n": one.n,
                "path": one.path,
                "sha256": _digest(batch.data(one.n), gone),
                "modified": one.modified,
            }
            for one in files
        ]

    def land(self, message: Path) -> list[dict]:
        """Put the files of a message in their place and say where. They are whole on the machine
        by now. Asked again after a break, it finds what is done already."""
        batch = mail_files.of_message(message)
        entries, key = batch.entries(), key_of(message.name)
        with self.placing, landing(self.s, message):
            plan = batch.folder / PLAN
            for _ in range(ROUNDS):
                names = [row["name"] for row in entries]
                moves = (batch.plan() or {}).get("moves")
                if moves is None:
                    free = self.guest.plan(key, self.into, names)
                    moves = [list(pair) for pair in zip(names, free, strict=True)]
                    write_json(plan, {"moves": moves})
                self._note(batch, moves)
                try:
                    if self.guest.land(key, self.into, moves):
                        break
                except GuestRefused as error:
                    if error.why == "lost":
                        plan.unlink()
                        (batch.folder / STAGED).unlink()
                    raise
                self._withdraw(moves)
                plan.unlink()
            else:
                raise GuestRefused("place")
            placed = self._placed(batch)
            if not batch.drop_bytes() and self._left is not None:
                self._left.add(message.name)
        self._drop(message.name)
        return placed

    def deliver(self, message: Path) -> None:
        """`land` as the loop asks for it (Posting._post_deliver): what goes wrong is told as here."""
        try:
            self.land(message)
        except GuestCalledOff:
            raise
        except GuestRefused as error:
            self._refused(message.name, error)
            raise
        except Exception as error:
            why = SILENT if isinstance(error, GuestUnavailable) else HERE
            self._problem(message.name, CANNOT.format(why=why))
            raise
        finally:
            self._say(None, 0, 0)

    def _note(self, batch: Batch, moves) -> None:
        sums = (batch.staged() or {}).get("sha256", {})
        to, notes = dict(moves), []
        folders = set()
        for one in batch.files():
            path = f"{self.into}/{to[one.top]}{one.path[len(one.top):]}"
            notes.append(
                {"path": path, "type": "f", "sha256": sums.get(str(one.n)), "k": "message-file"}
            )
            above = path.rpartition("/")[0]
            while above != self.into:
                folders.add(above)
                above = above.rpartition("/")[0]
        notes += [
            {"path": path, "type": "d", "k": "message-file", "events": ["appeared"]}
            for path in sorted(folders)
        ]
        self._told(notes)

    def _withdraw(self, moves) -> None:
        self._told([{"path": f"{self.into}/{name}", "cancel": True} for _, name in moves])

    def _told(self, notes: list[dict]) -> None:
        try:
            self.note(notes)
        except Exception as error:
            self.log(f"the files with a message could not be noted for the files record: {error}")


class _DoesNotFit(Exception):
    """The words are the owner's."""


def _placed(batch: Batch, entries, to: dict, into: str, staged: dict) -> list[dict]:
    sums, needs = staged.get("sha256", {}), staged.get("needs", {})
    files: dict[str, list[One]] = {}
    for one in batch.files():
        files.setdefault(one.top, []).append(one)
    placed = []
    for row in entries:
        ones = files[row["name"]]
        if row["folder"]:
            rows = sorted(f"{sums.get(str(one.n))}  {one.path}\n" for one in ones)
            digest = hashlib.sha256("".join(rows).encode()).hexdigest()
        else:
            digest = sums.get(str(ones[0].n))
        row = {**row, "path": f"{into}/{to[row['name']]}", "sha256": digest}
        if wanted := needs.get(str(row.get("file"))):
            row["needs"] = wanted
        placed.append(row)
    return placed


def _groups(files: list[One], at: dict[int, int]):
    """What is left to send, as (file, where, how much), at most GROUP bytes at once."""
    group, room = [], GROUP
    for one in files:
        start = at[one.n]
        while start < one.size or start < 0:
            length = min(room, one.size - max(0, start))
            group.append((one, max(0, start), length))
            start, room = max(0, start) + length, room - length
            if room <= 0 or len(group) >= GROUP_FILES:
                yield group
                group, room = [], GROUP
    if group:
        yield group


def _blocks(path: Path, start: int, length: int, moved):
    with path.open("rb") as file:
        file.seek(start)
        while length:
            block = file.read(min(length, _BLOCK))
            if not block:
                raise ValueError(f"{path.name} is shorter than it was")
            length -= len(block)
            yield block
            moved(len(block))


def _digest(path: Path, gone: Callable[[], bool]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(partial(file.read, _BLOCK), b""):
            if gone():
                raise GuestCalledOff("called off")
            digest.update(block)
    return digest.hexdigest()


def key_of(name: str) -> str:
    """The folder on the machine where the files of this message are gathered."""
    return hashlib.sha256(name.encode()).hexdigest()[:16]


@contextmanager
def landing(s: Settings, message: Path):
    """While the files of a message are put in their place, it cannot be taken back."""
    mark = mailbox.landing_mark(s, message.name)
    mark.touch()
    try:
        if not message.is_file():
            raise GuestCalledOff("the message was taken back")
        yield
    finally:
        mark.unlink(missing_ok=True)




WHY_NOT = {
    "missing": "there is no such file",
    "denied": "permission denied",
    "folder": "it is a folder",
    "kind": "it is not a plain file",
    "large": "it is larger than 2 GB",
    "room": "there is no room for it",
    "changed": "it changed while it was read",
}
NOT_READ = "it could not be read"


class NotTaken(Exception):
    """A file of the model's could not be sent: `path` as it gave it, `why` in plain words.
    `called_off`: by a stop, the PC switch or an emergency stop."""

    def __init__(self, path: str, why: str, called_off: bool = False):
        super().__init__(f"{path}: {why}")
        self.path, self.why, self.called_off = path, why, called_off


@contextmanager
def taken_out(s: Settings, guest: GuestFiles, paths: list[str]):
    """The files at `paths` on the model's machine, copied here: what is known of each, and the
    folder they are in, for the record of the message. All of them, or none and NotTaken."""
    box, folder, rows = mail_files.FromModel(s), None, []
    try:
        try:
            folder = box.new()
        except OSError:
            raise NotTaken(paths[0], NOT_READ) from None
        for n, path in enumerate(paths, 1):
            room = box.room()
            try:
                with (folder / str(n)).open("xb") as file:
                    size, digest = guest.fetch(path, file, min(mail_files.MAX_FILE, room))
            except GuestRefused as error:
                large = error.why == "large" and error.size <= mail_files.MAX_FILE
                raise NotTaken(path, WHY_NOT.get("room" if large else error.why, NOT_READ)) from None
            except GuestUnavailable as error:
                raise NotTaken(path, NOT_READ, isinstance(error, GuestCalledOff)) from None
            except OSError as error:
                full = error.errno == errno.ENOSPC
                raise NotTaken(path, WHY_NOT["room"] if full else NOT_READ) from None
            head = mail_files.head_of(folder / str(n))
            name = mail_files.safe_name(path.rpartition("/")[2])
            rows.append(
                {
                    "n": n,
                    "name": name,
                    "kind": mail_files.kind_of(name, head),
                    "size": size,
                    "sha256": digest,
                    "path": path,
                    "program": mail_files.is_program(name, head),
                }
            )
        try:
            kept = box.keep(folder)
        except OSError:
            raise NotTaken(paths[0], NOT_READ) from None
        yield {"files": rows, "files_in": kept}
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def clear_unnamed(s: Settings, db) -> None:
    """At a start: files that came out for a message that was then not recorded."""
    rows = db.execute(
        "SELECT json_extract(meta, '$.files_in') FROM items WHERE kind=? AND meta LIKE ?",
        (A.MAIL_OUT, '%"files_in"%'),
    )
    mail_files.FromModel(s).clear({row[0] for row in rows})
