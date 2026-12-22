"""The mailbox between the model and the owner. All of it is on the host, under
data_dir/mailbox, out of the model's reach:

  in/          the owner's messages to the model. Only the owner's command puts files here
               (`send_mail`); the loop takes them in at a wake (`take_mail`),
               records each as a message from the owner, then files it in
               in/delivered/ (`file_delivered`).
  out/         the model's messages to the owner, put there by the model's send_mail tool
               (`post_from_him`) and read by the owner's command (`his_mail`).

Nothing on the model's disk is ever read as mail, and the folders can never meet the model's
disk (`Settings.make_dirs`), so nothing the model writes, anywhere, can arrive tagged
as a message from the owner."""
from __future__ import annotations

import io
import json
import os
import secrets
import shutil
import sqlite3
import struct
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

from . import archive as A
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


def _put(folder: Path, name: str, text: str, exclusive: bool = False) -> Path:
    """Write a message under a hidden name, then rename it into place, so no
    reader ever sees half of one. The rename is tried again for a moment while
    something else holds the file; if it still fails, nothing is left behind.
    `exclusive`: never over a file already there (FileExistsError)."""
    hidden = folder / _hidden_name(name)
    hidden.write_bytes(text.encode("utf-8"))
    path = folder / name
    for attempt in range(RENAME_TRIES):
        try:
            if exclusive:
                os.rename(hidden, path)
            else:
                os.replace(hidden, path)
            return path
        except PermissionError:
            if attempt == RENAME_TRIES - 1:
                hidden.unlink(missing_ok=True)
                raise
            time.sleep(RENAME_PAUSE)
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


def send_mail(s: Settings, text: str, now: Optional[float] = None,
              pictures: Sequence[Path] = (), max_chars: Optional[int] = LIMIT_FROM_SETTINGS) -> Path:
    """Put a message from the owner in the model's inbox (the owner's command).
    Delivery depends on the door and its settings. Pictures: up to
    MAX_PICTURES PNG or JPEG files, copied into the inbox with it, in a folder
    beside it (`<name>.pictures/1.png`, ...), which is put in place before the
    message itself, so the loop never sees a message without its pictures. A
    message with pictures may have no text. `max_chars`: the longest text taken,
    by default `read_cap_chars` (what the model's read tool shows at once; the window
    holds to the same); None takes any length (a trial's own long test mail)."""
    checked = check_pictures(s, pictures)
    if not text.strip() and not checked:
        raise MailError("The message is empty. Nothing was sent.")
    limit = s.read_cap_chars if max_chars == LIMIT_FROM_SETTINGS else max_chars
    if limit is not None and len(text) > limit:
        raise MailError(f"The message is {len(text):,} characters; at most {limit:,} "
                        f"can be sent at once. Nothing was sent.")
    now = time.time() if now is None else now
    s.mail_in_dir.mkdir(parents=True, exist_ok=True)
    name, claim = _claim_name(s.mail_in_dir, now)
    try:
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
        try:
            return _put(s.mail_in_dir, name, text, exclusive=True)
        except OSError as exc:
            raise PublicationUnconfirmed(
                f"Publication of {name} was not confirmed. It may already be in the inbox."
            ) from exc
    finally:
        try:
            claim.unlink(missing_ok=True)
        except OSError:
            send_warning("The inbox claim could not be cleared.")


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
                or (inbox / f"{name}{PICTURES_SUFFIX}").exists():
            claim.unlink(missing_ok=True)
            continue
        return name, claim
    raise MailError("No free name for the message could be found in the inbox. Nothing was sent.")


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


def new_mail(s: Settings, store: Store) -> list[Path]:
    """The messages in the model's inbox not yet taken in."""
    seen = set(store.get("mail_seen", []))
    return [p for p in inbox_files(s) if p.name not in seen]


def take_mail(s: Settings, store: Store, archive: Archive, ctx: int,
              pictures: Optional[list] = None) -> list[Item]:
    """Take in the new messages: each becomes an archive item from the owner, and each
    picture with it an item of its own (added to `pictures`, if given, to be
    shown after the text). Call inside the transaction that shows them to the model."""
    files = new_mail(s, store)
    items = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        item_id = archive.append(A.MAIL_IN, A.OWNER, text, context_no=ctx, meta={"file": p.name})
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
        folder = s.mail_in_dir / f"{name}{PICTURES_SUFFIX}"
        try:
            try:
                os.replace(s.mail_in_dir / name, done / name)
            except FileNotFoundError:

                if not folder.is_dir():
                    continue
                if not (done / name).is_file():
                    raise
            if folder.is_dir():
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
                post_from_him(s, item.text, m["item"], m["ts"])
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
