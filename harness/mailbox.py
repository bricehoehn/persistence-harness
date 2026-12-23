"""The mailbox between the model and the owner. All of it is on the host, under
data_dir/mailbox, out of the model's reach:

  in/          the owner's messages to the model. Only the owner's command puts files here
               (`send_mail`); the loop takes them in at a wake (`take_mail`),
               records each as a message from the owner, then files it in
               in/delivered/ (`file_delivered`). While one waits there, the owner can
               change it, take it back (in/withdrawn/) or ask for it to be delivered now.
  out/         the model's messages to the owner, put there by the model's send_mail tool
               (`post_from_him`) and read by the owner's command (`his_mail`).

Nothing on the model's disk is ever read as mail, and the folders can never meet the model's
disk (`Settings.make_dirs`), so nothing the model writes, anywhere, can arrive tagged
as a message from the owner."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import struct
import time
from contextlib import closing, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import archive as A
from . import mail_files
from .archive import Archive, Item
from .config import Settings
from .store import Store
from .text import UTC_STAMP, utc_stamp

RENAME_TRIES, RENAME_PAUSE = 10, 0.1
MAX_PICTURES = 4
MAX_PICTURE_BYTES = 10 * 1024 * 1024
PICTURES_SUFFIX = ".pictures"
PICTURE_KINDS = {b"\x89PNG\r\n\x1a\n": (".png", "image/png"), b"\xff\xd8\xff": (".jpg", "image/jpeg")}


class MailError(Exception):
    """A message from the owner that cannot be sent as asked; the message says why."""


class PublicationUnconfirmed(Exception):
    """A message may already be in the inbox. Never report this as a refusal."""


class NotWaiting(Exception):
    """A message that can no longer be changed or taken back. `reason`: "delivered",
    "taken_back", "changed" (since it was looked at) or "busy" (nothing was tried)."""

    def __init__(self, reason: str, raw: bytes | None = None):
        super().__init__(reason)
        self.reason = reason
        self.raw = raw


_WARNINGS: ContextVar[list[str] | None] = ContextVar("mail_warnings", default=None)


@contextmanager
def send_warnings():
    """Collect warnings for one send without sharing them across window requests."""
    warnings = []
    token = _WARNINGS.set(warnings)
    try:
        yield warnings
    finally:
        _WARNINGS.reset(token)


def send_warning(message: str) -> None:
    warnings = _WARNINGS.get()
    if warnings is not None:
        warnings.append(message)


@dataclass(frozen=True)
class Letter:
    name: str
    ts: float
    text: str


def _hidden_name(name: str) -> str:
    """A hidden name of its own for a file being written: two writers never share one."""
    return f".{name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"


def _replace(source: Path, path: Path, move=None) -> None:
    """Tried again for a moment while something else holds the file."""
    for attempt in range(RENAME_TRIES):
        try:
            return (move or os.replace)(source, path)
        except PermissionError:
            if attempt == RENAME_TRIES - 1:
                raise
            time.sleep(RENAME_PAUSE)


def _put(folder: Path, name: str, text: str, exclusive: bool = False) -> Path:
    """Write a message under a hidden name, then rename it into place, so no
    reader ever sees half of one. If the rename fails, nothing is left behind.
    `exclusive`: never over a file already there (FileExistsError)."""
    hidden = folder / _hidden_name(name)
    hidden.write_bytes(text.encode("utf-8"))
    path = folder / name
    try:
        _replace(hidden, path, os.rename if exclusive else None)
    except OSError:
        hidden.unlink(missing_ok=True)
        raise
    return path




def picture_kind(data: bytes) -> Optional[tuple[str, str]]:
    """(file ending, media type) of a PNG or JPEG picture, from its first bytes."""
    return next((kind for magic, kind in PICTURE_KINDS.items() if data.startswith(magic)), None)


def picture_size(data: bytes) -> Optional[tuple[int, int]]:
    """Width and height of a PNG or JPEG picture, or None if they cannot be read."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if data.startswith(b"\xff\xd8"):
            n = 2
            while n + 9 < len(data):
                if data[n] != 0xFF:
                    n += 1
                    continue
                marker = data[n + 1]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    height, width = struct.unpack(">HH", data[n + 5:n + 9])
                    return width, height
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    n += 2
                    continue
                n += 2 + struct.unpack(">H", data[n + 2:n + 4])[0]
    except struct.error:
        return None
    return None


def _decodable(data: bytes) -> bool:
    """Check the frame the model would receive, without rewriting the original."""
    from PIL import Image

    size = picture_size(data)
    if not size or min(size) < 1 or size[0] * size[1] > Image.MAX_IMAGE_PIXELS:
        return False
    try:
        if data.startswith(b"\x89PNG"):

            if b"\0\0\0\0IEND\xaeB\x60\x82" not in data:
                return False
            with Image.open(io.BytesIO(data), formats=["PNG"]) as png:
                png.verify()
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as picture:
            if picture.size != size:
                return False
            picture.load()
    except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError):
        return False
    return True


def check_pictures(s: Settings, pictures: Sequence[Path]) -> list[tuple[bytes, str]]:
    """Read and check the pictures for a message: (bytes, file ending) of each, or
    MailError with a plain line for the person."""
    if not pictures:
        return []
    if not s.supports_images:
        if s.external_inference:
            raise MailError("This endpoint is configured for text only. Nothing was sent.")
        raise MailError("This life's model server runs without the vision file (vision_file), "
                        "so the model cannot be shown pictures. Nothing was sent.")
    if len(pictures) > MAX_PICTURES:
        raise MailError(f"A message can carry at most {MAX_PICTURES} pictures; {len(pictures)} "
                        f"were given. Nothing was sent.")
    out = []
    for p in map(Path, pictures):
        try:
            with p.open("rb") as source:
                size = os.fstat(source.fileno()).st_size
                if size <= MAX_PICTURE_BYTES:
                    data = source.read(MAX_PICTURE_BYTES + 1)
                    size = len(data)
            if size > MAX_PICTURE_BYTES:
                raise MailError(f"{p.name} is {size / 2**20:.1f} MB; a picture may be at most "
                                f"{MAX_PICTURE_BYTES // 2**20} MB. Nothing was sent.")
        except OSError:
            raise MailError(f"Could not read {p}. Check the file name. Nothing was sent.") from None
        kind = picture_kind(data)
        if kind is None:
            raise MailError(f"{p.name} is not a PNG or JPEG picture. Nothing was sent.")
        if not _decodable(data):
            raise MailError(f"{p.name} could not be decoded safely. Nothing was sent.")
        out.append((data, kind[0]))
    return out


LIMIT_FROM_SETTINGS = -1


def _check_text(s: Settings, text: str, pictures: bool, max_chars: Optional[int]) -> None:
    if not text.strip() and not pictures:
        raise MailError("The message is empty. Nothing was sent.")
    limit = s.read_cap_chars if max_chars == LIMIT_FROM_SETTINGS else max_chars
    if limit is not None and len(text) > limit:
        raise MailError(f"The message is {len(text):,} characters; at most {limit:,} "
                        f"can be sent at once. Nothing was sent.")


def send_mail(s: Settings, text: str, now: Optional[float] = None,
              pictures: Sequence[Path] = (), max_chars: Optional[int] = LIMIT_FROM_SETTINGS,
              at_once: bool = False, named: Callable[[str], None] = lambda name: None,
              files: Optional[mail_files.Batch] = None) -> Path:
    """Put a message from the owner in the model's inbox (the owner's command).
    Delivery depends on the door and its settings. Pictures: up to
    MAX_PICTURES PNG or JPEG files, copied into the inbox with it, in a folder
    beside it (`<name>.pictures/1.png`, ...), which is put in place before the
    message itself, so the loop never sees a message without its pictures. A
    message with pictures may have no text. `max_chars`: the longest text taken,
    by default `read_cap_chars` (what the model's read tool shows at once; the window
    holds to the same); None takes any length (a trial's own long test mail). `at_once`:
    asked for with "Send now" (`asked_now`). `named` is told its name before it is there.
    `files`: any others that go with it (mail_files.Batch.settle done), put on the model's machine
    before it is delivered. The model is shown the pictures among them as well, where it can."""
    checked = check_pictures(s, pictures)
    if files is not None:
        checked = checked or _shown_too(s, files)
        limit = s.read_cap_chars if max_chars == LIMIT_FROM_SETTINGS else max_chars
        max_chars = limit and max(1, limit - mail_files.longest(files.entries()))
    _check_text(s, text, bool(checked) or files is not None, max_chars)
    now = time.time() if now is None else now
    s.mail_in_dir.mkdir(parents=True, exist_ok=True)
    name, claim = _claim_name(s.mail_in_dir, now)
    try:
        named(name)
        if at_once:
            _now_mark(s, name).touch()
        if checked:
            hidden = s.mail_in_dir / _hidden_name(name + PICTURES_SUFFIX)
            hidden.mkdir()
            try:
                for n, (data, ending) in enumerate(checked, 1):
                    (hidden / f"{n}{ending}").write_bytes(data)
                os.rename(hidden, s.mail_in_dir / f"{name}{PICTURES_SUFFIX}")
            except OSError:
                shutil.rmtree(hidden, ignore_errors=True)
                raise
        if files is not None:
            os.rename(files.folder, beside := _files_of(s, name))
        try:
            return _put(s.mail_in_dir, name, text, exclusive=True)
        except OSError as exc:
            if files is not None and not (s.mail_in_dir / name).exists():
                with suppress(OSError):
                    os.rename(beside, files.folder)
            raise PublicationUnconfirmed(
                f"Publication of {name} was not confirmed. It may already be in the inbox."
            ) from exc
    finally:
        try:
            claim.unlink(missing_ok=True)
        except OSError:
            send_warning("The inbox claim could not be cleared.")


def _shown_too(s: Settings, files: mail_files.Batch) -> list[tuple[bytes, str]]:
    """The pictures among the files that the model can be shown with the message."""
    shown = []
    for path in files.pictures() if s.supports_images else ():
        with suppress(MailError):
            shown += check_pictures(s, [path])
    return shown[:MAX_PICTURES]


def _files_of(s: Settings, name: str) -> Path:
    return s.mail_in_dir / f"{name}{mail_files.SUFFIX}"


def _claim_name(inbox: Path, now: float) -> tuple[str, Path]:
    """A name for a new message in the inbox, from its time, claimed so that no other
    sender can take it (an empty claim file made only if none exists): the first free
    one from `now` on, a microsecond later at each try, never the name of a message
    still in the inbox or filed as delivered. Returns the name and its claim file."""
    micros = round(now * 1_000_000)
    refused = 0
    for n in range(100_000):
        seconds, us = divmod(micros + n, 1_000_000)
        moment = datetime.fromtimestamp(seconds, timezone.utc)
        name = f"{moment.strftime('%Y%m%dT%H%M%S')}{us:06d}Z.md"
        claim = inbox / f".{name}.claim"
        try:
            os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            continue
        except PermissionError:


            refused += 1
            if refused >= 1000 and refused == n + 1:
                raise
            continue
        if (inbox / name).exists() or (inbox / "delivered" / name).exists() \
                or (inbox / WITHDRAWN / name).exists() \
                or (inbox / f"{name}{PICTURES_SUFFIX}").exists() \
                or (inbox / f"{name}{mail_files.SUFFIX}").exists():
            claim.unlink(missing_ok=True)
            continue
        return name, claim
    raise MailError("No free name for the message could be found in the inbox. Nothing was sent.")








WITHDRAWN = "withdrawn"
NOW_SUFFIX = ".now"
LOCK_SECONDS = 5.0
_WAITING_NAME = re.compile(r"[0-9]{8}T[0-9]{12}Z\.md")


def revision(raw: bytes) -> str:
    """The mark of a waiting message as it stands: another text, another mark."""
    return hashlib.sha256(raw).hexdigest()[:16]


def sent_at(name: str) -> float:
    """When a message was sent, from its name."""
    stamp = datetime.strptime(name, "%Y%m%dT%H%M%S%fZ.md")
    return stamp.replace(tzinfo=timezone.utc).timestamp()


def _now_mark(s: Settings, name: str) -> Path:
    return s.mail_in_dir / f".{name}{NOW_SUFFIX}"


@contextmanager
def _not_taken_in(s: Settings):
    """While the block runs no message is taken in. Gives the names already taken in."""
    try:
        db = sqlite3.connect(f"{s.db_path.resolve().as_uri()}?mode=rw", uri=True,
                             timeout=LOCK_SECONDS, isolation_level=None)
    except sqlite3.Error:
        raise NotWaiting("busy") from None
    with closing(db):
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM state WHERE key='mail_seen'").fetchone()
        except sqlite3.Error:
            raise NotWaiting("busy") from None
        try:
            yield set(json.loads(row[0])) if row else set()
        finally:
            db.execute("ROLLBACK")


@contextmanager
def _waiting(s: Settings, name: str, mark: str):
    """The bytes of a message that waits and still is as `mark` (its `revision`) says."""
    if not _WAITING_NAME.fullmatch(name):
        raise MailError("That is not a message in the inbox.")
    path = s.mail_in_dir / name
    with _not_taken_in(s) as seen:
        if name in seen or not path.is_file():
            known = name in seen or (s.mail_in_dir / "delivered" / name).exists()
            if not known and not (s.mail_in_dir / WITHDRAWN / name).exists():
                raise MailError("That message is not in the inbox.")
            raise NotWaiting("delivered" if known else "taken_back")
        raw = path.read_bytes()
        if revision(raw) != mark:
            raise NotWaiting("changed", raw)
        yield raw


def change_mail(s: Settings, name: str, mark: str, text: str) -> str:
    """Another text for a message that waits. Returns its new revision."""
    with _waiting(s, name, mark):
        folder = s.mail_in_dir / f"{name}{PICTURES_SUFFIX}"
        files = mail_files.of_message(s.mail_in_dir / name)
        limit = LIMIT_FROM_SETTINGS
        if files is not None:
            rows = [] if files.spoiled() else files.entries()
            limit = max(1, s.read_cap_chars - mail_files.longest(rows))
        _check_text(s, text, folder.is_dir() or files is not None, limit)
        _put(s.mail_in_dir, name, text)
    return revision(text.encode("utf-8"))


def landing_mark(s: Settings, name: str) -> Path:
    """There while the files of a message are put in their place on the model's machine
    (file_carrier.landing)."""
    return s.mail_in_dir / f".{name}.landing"


def withdraw_mail(s: Settings, name: str, mark: str) -> tuple[str, int, Optional[str]]:
    """Take a message that waits back out of the inbox, with its pictures: (its text, how many, the
    batch its files are now in again). Not once its files are on the model's machine, or may be:
    from the plan on, a break can have come before the answer."""
    with _waiting(s, name, mark) as raw:
        kept = s.mail_in_dir / WITHDRAWN
        kept.mkdir(exist_ok=True)
        pictures = len(mail_pictures(s, s.mail_in_dir / name))
        files = mail_files.of_message(s.mail_in_dir / name)
        _replace(s.mail_in_dir / name, kept / name)
        landed = files is not None and not files.spoiled() and any(
            (files.folder / said).exists() for said in (mail_files.LANDED, mail_files.PLAN)
        )
        if landed or landing_mark(s, name).exists():
            _replace(kept / name, s.mail_in_dir / name)
            raise NotWaiting("landed")
        with suppress(OSError):
            os.replace(s.mail_in_dir / f"{name}{PICTURES_SUFFIX}", kept / f"{name}{PICTURES_SUFFIX}")
        with suppress(OSError):
            _now_mark(s, name).unlink(missing_ok=True)
    batch = None if files is None else _files_back(s, files)
    return raw.decode("utf-8", "replace"), pictures, batch


def _files_back(s: Settings, files: mail_files.Batch) -> Optional[str]:
    """The files of a message taken back, ready for another one. The thread that was sending them
    to the machine lets go of them within a moment. None: they could not be kept, or nobody can say
    any more what they were."""
    if files.spoiled():
        shutil.rmtree(files.folder, ignore_errors=True)
        return None
    batch = secrets.token_hex(16)
    place = mail_files.Uploads(s).root / batch
    place.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(50):
        with suppress(OSError):
            os.rename(files.folder, place)
            mail_files.Batch(place).unsettle()
            return batch
        time.sleep(RENAME_PAUSE)
    shutil.rmtree(files.folder, ignore_errors=True)
    return None


def deliver_now(s: Settings, name: str, mark: str) -> None:
    """"Send now" for a message that waits: the loop looks for this mark (`asked_now`)."""
    with _waiting(s, name, mark):
        _now_mark(s, name).touch()


def is_asked_now(s: Settings, name: str) -> bool:
    return _now_mark(s, name).exists()


def asked_now(s: Settings, store: Store) -> bool:
    """Whether a message that can be delivered is to be delivered now."""
    if next(s.mail_in_dir.glob(f".*.md{NOW_SUFFIX}"), None) is None:
        return False
    return any(is_asked_now(s, p.name) for p in new_mail(s, store))






_MESSAGE_ID = re.compile(r"[0-9a-f]{32}")


def _ids_path(s: Settings) -> Path:
    return s.mail_in_dir.parent / "message-ids.jsonl"


def message_ids(s: Settings) -> dict[str, str]:
    """The file in the inbox of each message that a page named: {file: message_id}."""
    try:
        lines = _ids_path(s).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {}
    found = {}
    for line in lines:
        with suppress(ValueError, KeyError, TypeError):
            row = json.loads(line)
            found[row["file"]] = row["message_id"]
    return found


def name_message(s: Settings, name: str, message_id: str) -> None:
    path = _ids_path(s)
    with open(path, "a+b") as f:

        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write(json.dumps({"message_id": message_id, "file": name}).encode() + b"\n")


def place_of(s: Settings, name: str) -> str | None:
    """Where a message is now: "waiting" (or just taken in), "delivered", "taken_back" or
    nowhere (None: it never got there)."""
    if (s.mail_in_dir / name).is_file():
        return "waiting"
    if (s.mail_in_dir / "delivered" / name).exists():
        return "delivered"
    return "taken_back" if (s.mail_in_dir / WITHDRAWN / name).exists() else None


def sent_as(s: Settings, message_id: str) -> tuple[str, str] | None:
    """(its file, `place_of` it) of the message that a page named so, if it was sent."""
    if type(message_id) is not str or not _MESSAGE_ID.fullmatch(message_id):
        raise MailError("Invalid message identifier. Nothing was sent.")
    for name, known in reversed(message_ids(s).items()):
        if known == message_id and (place := place_of(s, name)) is not None:
            return name, place
    return None


@dataclass(frozen=True)
class Picture:
    """A picture that came with a message, as kept in the life's files."""
    item_id: int
    path: str
    media_type: str
    n: int
    of: int
    mail_item: int


def mail_pictures(s: Settings, message: Path) -> list[Path]:
    """The pictures that came with a message in the inbox, in order. Only files in
    the message's own folder in the inbox (host side) are ever taken: a folder or
    a link leading anywhere else gives nothing."""
    folder = message.with_name(message.name + PICTURES_SUFFIX)
    inbox = s.mail_in_dir.resolve()
    if not folder.is_dir() or folder.is_symlink() or folder.resolve().parent != inbox:
        return []
    found = []
    for p in sorted(folder.iterdir(), key=lambda q: (len(q.stem), q.name)):
        if p.is_file() and not p.is_symlink() and p.resolve().parent == folder.resolve() \
                and p.suffix in (".png", ".jpg"):
            found.append(p)
    return found[:MAX_PICTURES]


def _keep_pictures(s: Settings, archive: Archive, message: Path, mail_item: int,
                   ctx: int) -> list[Picture]:
    """Copy a message's pictures into the life's files and record each as its own
    archive item: one line, from the owner, linked to the file."""
    found = mail_pictures(s, message)
    kept = []
    s.mail_pictures_dir.mkdir(parents=True, exist_ok=True)
    for n, p in enumerate(found, 1):
        data = p.read_bytes()
        kind = picture_kind(data)
        size = picture_size(data)
        if kind is None or size is None or len(data) > MAX_PICTURE_BYTES:
            continue
        path = s.mail_pictures_dir / f"{message.stem}_{n}{kind[0]}"
        path.write_bytes(data)
        line = PICTURE_LINE.format(n=n, of=len(found), item=mail_item, w=size[0], h=size[1])
        item_id = archive.append(A.PICTURE, A.OWNER, line, context_no=ctx, searchable=False,
                                 meta={"file": str(path), "images": [str(path)],
                                       "mail_item": mail_item, "n": n, "of": len(found)})
        kept.append(Picture(item_id, str(path), kind[1], n, len(found), mail_item))
    return kept


PICTURE_LINE = "picture {n} of {of} with the message in item {item}, {w} x {h} pixels"


def inbox_files(s: Settings) -> list[Path]:
    """The messages in the model's inbox on the host side. Only the owner's command puts
    files here; nothing on the model's disk is ever read as mail."""
    return sorted(p for p in s.mail_in_dir.iterdir()
                  if p.is_file() and p.suffix == ".md" and not p.name.startswith("."))


def waiting_mail(s: Settings, store: Store) -> list[Path]:
    """The messages in the model's inbox not yet taken in."""
    seen = set(store.get("mail_seen", []))
    return [p for p in inbox_files(s) if p.name not in seen]


def new_mail(s: Settings, store: Store) -> list[Path]:
    """Of these, the ones that can be delivered now. A message with files comes once they are on
    the model's machine, and those sent after it wait for it, unless its files cannot go in."""
    found, stuck = [], None
    for p in waiting_mail(s, store):
        files = mail_files.of_message(p)
        if files is None or files.landed() is not None:
            found.append(p)
            continue
        if stuck is None:
            stuck = (mail_files.read_json(files_state(s)) or {}).get("problems", {})
        if p.name in stuck:
            continue

        if s.post_program and files.staged() is not None:
            found.append(p)
        else:
            break
    return found


def files_state(s: Settings) -> Path:
    """What the thread that brings files to the model's machine says of its work (file_carrier)."""
    return s.mail_in_dir.parent / "carrying.json"


def with_files(p: Path, text: str) -> tuple[str, dict]:
    """The text of a message as the model reads it, with a line for each file that came with it, and
    for its record: these files, and how much of the text is the owner's own."""
    files = mail_files.of_message(p)
    landed = files and files.landed()
    if not landed:
        return text, {}
    whole, typed = mail_files.with_lines(text, mail_files.lines(landed))
    return whole, {"files": landed, "typed": typed}


REST_WAITS = "mail_rest_waits"


def take_mail(s: Settings, store: Store, archive: Archive, ctx: int,
              pictures: Optional[list] = None) -> list[Item]:
    """Take in the new messages: each becomes an archive item from the owner, and each
    picture with it an item of its own (added to `pictures`, if given, to be
    shown after the text). Call inside the transaction that shows them to the model.
    After "Send now" for one of several, those sent before it come with it, and those sent
    after it wait until the model has begun a reply (REST_WAITS)."""
    files = waiting = new_mail(s, store)
    if asked := [n for n, p in enumerate(files, 1) if is_asked_now(s, p.name)]:
        files = files[: asked[-1]]
    if (rest := len(files) < len(waiting)) or store.get(REST_WAITS):
        store.set(REST_WAITS, rest)
    items = []
    for p in files:
        text, came_with = with_files(p, p.read_text(encoding="utf-8", errors="replace"))
        item_id = archive.append(A.MAIL_IN, A.OWNER, text, context_no=ctx,
                                 meta={"file": p.name, **came_with})
        items.append(archive.get(item_id))
        kept = _keep_pictures(s, archive, p, item_id, ctx)
        if pictures is not None:
            pictures.extend(kept)
    if files:
        store.set("mail_seen", store.get("mail_seen", []) + [p.name for p in files])
    return items




UNREAD = "mail_unread"


def unread(store: Store) -> list[dict]:
    """The messages that arrived and that read_mail has not shown the model yet."""
    return store.get(UNREAD, [])


def add_unread(store: Store, items: Sequence[Item], pictures: Sequence["Picture"]) -> None:
    """Note messages just taken in as not read yet, with their pictures. Call inside
    the transaction that takes them in."""
    if items:
        store.set(UNREAD, unread(store) + [
            {"item": m.id, "pictures": [p.item_id for p in pictures if p.mail_item == m.id]}
            for m in items])


def mark_opened(store: Store, item_id: int) -> None:
    """read_mail has shown the model this message. Call inside the transaction that records it."""
    store.set(UNREAD, [u for u in unread(store) if u["item"] != item_id])


def hidden_items(store: Store) -> set[int]:
    """The archive items of messages the model has not read yet, and of their pictures: no
    search, recall or read shows any of them until read_mail has shown the message."""
    return {i for u in unread(store) for i in [u["item"], *u["pictures"]]}


def unread_ids(db: sqlite3.Connection) -> set[int]:
    """The items of the messages the model has not opened, read through any connection to the
    life's database (a read-only one will do): for the owner's side."""
    row = db.execute("SELECT value FROM state WHERE key=?", (UNREAD,)).fetchone()
    return {u["item"] for u in json.loads(row[0])} if row else set()




TOLD = "mail_told"



def note_arrived(store: Store, items: Sequence[int], told: bool) -> None:
    """Messages just taken in. Call inside that transaction."""
    if items:
        store.set(TOLD, store.get(TOLD, {}) | {str(i): told for i in items})


def note_told(store: Store) -> None:
    """The model is given a line that counts every message. Inside the transaction that makes it."""
    waiting = store.get(TOLD, {})
    if not all(waiting.values()):
        store.set(TOLD, dict.fromkeys(waiting, True))


def note_reply_begun(store: Store) -> None:
    """The model has begun a reply to a request with what it was given."""
    waiting = store.get(TOLD, {})
    if any(waiting.values()):
        store.set(TOLD, {i: told for i, told in waiting.items() if not told})
    if store.get(REST_WAITS):
        store.set(REST_WAITS, False)


FETCHED = "mail_fetched"

FETCHED_CHARS = 200


def _words(text: str) -> str:
    """A text without the marks of shown output (one in front of each line) and its line breaks."""
    lines = (line[2:] if line[:2] in ("> ", "| ") else line for line in text.splitlines())
    return " ".join(" ".join(lines).split())


def note_fetched(store: Store, item: int, text: str) -> None:
    """The harness is about to hand a message the model has not read to its machine."""
    if text.strip() and item in {u["item"] for u in unread(store)}:
        with store.tx():
            store.set(FETCHED, {**store.get(FETCHED, {}), str(item): _words(text)[:FETCHED_CHARS]})


def note_shown(store: Store, text: str) -> None:
    """A result put before the model. Call inside the transaction that puts it there."""
    if not (fetched := store.get(FETCHED, {})):
        return
    text = _words(text)
    left = {item: beginning for item, beginning in fetched.items() if beginning not in text}
    if left != fetched:
        store.set(FETCHED, left)


def not_read(store) -> set[int]:
    """The messages whose text the model has not had before it, for the owner."""
    return {u["item"] for u in unread(store)} | {int(i) for i in store.get(FETCHED, {})}


def state_of(item: int, *, shown: bool, unread: set[int], not_begun: dict) -> str:
    """"sent", "seen" or "read" (for the owner). `shown`: the text itself is put before the model;
    `unread`: `not_read`; `not_begun`: what TOLD holds."""
    if str(item) in not_begun and (shown or item in unread):
        return "sent"
    return "seen" if item in unread else "read"


def file_delivered(s: Settings, store: Store) -> None:
    """Move delivered messages (their delivery committed) into the inbox's
    `delivered` folder, so the list of names kept to tell them apart stays
    short however long the life runs. A file that cannot be moved now (held
    open) stays on the list and is moved later."""
    seen = store.get("mail_seen", [])
    if not seen:
        return
    done = s.mail_in_dir / "delivered"
    done.mkdir(exist_ok=True)
    left = []
    for name in seen:
        folders = [f for ending in (PICTURES_SUFFIX, mail_files.SUFFIX)
                   if (f := s.mail_in_dir / f"{name}{ending}").is_dir()]
        with suppress(OSError):
            _now_mark(s, name).unlink(missing_ok=True)
        try:
            try:
                os.replace(s.mail_in_dir / name, done / name)
            except FileNotFoundError:

                if not folders:
                    continue
                if not (done / name).is_file():
                    raise
            for folder in folders:
                os.replace(folder, done / folder.name)
        except OSError:
            left.append(name)
    store.set("mail_seen", left)


def waiting_for_him(s: Settings, store: Store) -> int:
    """Messages to the model that the loop has not delivered yet."""
    if not s.mail_in_dir.is_dir():
        return 0
    seen = set(store.get("mail_seen", []))
    return sum(1 for p in s.mail_in_dir.glob("*.md")
               if not p.name.startswith(".") and p.name not in seen)




UNPOSTED = "mail_unposted"


def post_from_him(s: Settings, text: str, item_id: int, now: float) -> None:
    """Put one message of the model's in the outbox, named by its time and the archive
    item that records it. OSError if it cannot be put there."""
    s.mail_out_dir.mkdir(parents=True, exist_ok=True)
    _put(s.mail_out_dir, f"{utc_stamp(now)}_{item_id}.md", text)


def mark_unposted(store: Store, item_id: int, now: float) -> None:
    """Note, with the record of a message of the model's, that its file is still to be put
    in the outbox. Call inside the transaction that records it."""
    store.set(UNPOSTED, store.get(UNPOSTED, []) + [{"item": item_id, "ts": now}])


def mark_posted(store: Store, item_id: int) -> None:
    store.set(UNPOSTED, [m for m in store.get(UNPOSTED, []) if m["item"] != item_id])


def post_unposted(s: Settings, store: Store, archive: Archive) -> list[int]:
    """At start: put in the outbox every message of the model's that was recorded as sent
    while the harness ended before its file was there. Returns their items. A
    file that cannot be put there now stays marked for the next start."""
    done = []
    for m in store.get(UNPOSTED, []):
        item = archive.get(m["item"])
        try:
            if item is not None and not (s.mail_out_dir /
                                         f"{utc_stamp(m['ts'])}_{m['item']}.md").exists():
                post_from_him(s, item.text[:item.meta.get("typed")], m["item"], m["ts"])
        except OSError:
            continue
        mark_posted(store, m["item"])
        done.append(m["item"])
    return done


def _his_files(s: Settings) -> list[tuple[float, Path]]:
    """The files of the model's messages in the outbox, oldest first, with their times
    (from the names: no file is read). A file not named <stamp>_<item>.md is not one of
    them and is passed over."""
    if not s.mail_out_dir.is_dir():
        return []
    files = []
    for p in s.mail_out_dir.glob("*.md"):
        stamp, _, item = p.stem.partition("_")
        try:
            ts = datetime.strptime(stamp, UTC_STAMP).replace(tzinfo=timezone.utc).timestamp()
            files.append((ts, int(item), p))
        except ValueError:
            continue
    return [(ts, p) for ts, _, p in sorted(files)]


def his_mail(s: Settings) -> list[Letter]:
    """Every message the model has sent, oldest first."""
    return [Letter(p.name, ts, p.read_text(encoding="utf-8")) for ts, p in _his_files(s)]


def unread_names(s: Settings) -> list[str]:
    """The names of the model's messages the owner has not read, oldest first; no message
    is read (the owner's status and the window count them at every look)."""
    seen = _read_names(s)
    return [p.name for _, p in _his_files(s) if p.name not in seen]


def unread_mail(s: Settings) -> list[Letter]:
    """The model's messages the owner has not read, oldest first. Only those are read: the
    names are filtered first, so a long history of read ones costs no reading."""
    seen = _read_names(s)
    return [Letter(p.name, ts, p.read_text(encoding="utf-8"))
            for ts, p in _his_files(s) if p.name not in seen]


def mark_read(s: Settings, letters: list) -> None:
    """Note the messages as read by the owner: Letters, or their names."""
    if not letters:
        return
    path = _read_list(s)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.writelines(f"{x if isinstance(x, str) else x.name}\n" for x in letters)


def _read_list(s: Settings) -> Path:
    return s.mail_out_dir.parent / "read-by-owner.txt"


def _read_names(s: Settings) -> set[str]:
    path = _read_list(s)
    return set(path.read_text(encoding="utf-8").split()) if path.exists() else set()
