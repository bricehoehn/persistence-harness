"""Files with messages, for the owner's page (harness/mail_files.py keeps them).

What the model sent is never opened, run, unpacked or shown as a page here: it goes out as a download
of plain bytes, with a policy that lets a browser run nothing of it in this page's name. Only small
pictures are given to the browser as pictures, by their first bytes, never by their name."""

import re
from pathlib import Path
from urllib.parse import quote

from harness import archive as A
from harness import mail_files, mailbox
from harness.file_carrier import UNREADABLE
from harness.mail_files import FilesRefused, FromModel, Uploads

GET, SHOW = "/api/files/get/", "/api/files/show/"
LOCKED = {"Content-Security-Policy": "default-src 'none'; sandbox"}
PIECE = 256 * 1024
_IN = re.compile(r"in/([0-9]{8}T[0-9]{12}Z\.md)/([0-9]{1,4})")
_OUT = re.compile(r"([0-9]{1,18})/([0-9]{1,2})")

NO_COMPUTER = "This run has no computer of its own, so only text and pictures can be sent."
NO_MESSAGES = "This run takes no messages."
OLD_COMPUTER = (
    "The computer of this run was made by an earlier version and cannot take files. Text and "
    "pictures can be sent."
)
NOT_AT_WORK = "They go into its computer when the run works again."
NEEDS = "Its computer does not have what this package needs: {names}."


def facts(life) -> dict:
    """What can go with a message in this run."""
    s, taken = life.s, life.mode.live and not life.messages_off()
    why = ""
    if not taken:
        why = NO_MESSAGES
    elif not s.takes_files:
        why = NO_COMPUTER if s.world != "vm" else OLD_COMPUTER
    return {
        "in": not why,
        "out": not why and s.sends_files,
        "why": why,
        "max_bytes": mail_files.MAX_FILE,
        "piece_bytes": mail_files.PIECE,
        "max_files": mail_files.MAX_FILES,
        "max_entries": mail_files.MAX_ENTRIES,
        "kept_bytes": FromModel(s).kept(),
        "kept_limit_bytes": mail_files.OUT_QUOTA,
    }


def uploads(life) -> Uploads:
    if why := facts(life)["why"]:
        raise FilesRefused(why, "no_computer")
    return Uploads(life.s)


def begun(life) -> list[dict]:
    """The files that were begun to be sent and have gone with no message yet."""
    return [] if facts(life)["why"] else Uploads(life.s).open()





def of_item(life, kind: str, meta: dict) -> list[dict]:
    """The files of a message in the archive."""
    rows = meta.get("files")
    if type(rows) is not list:
        return []
    if kind == A.MAIL_OUT:
        return [_from_model(life, meta, row) for row in rows]
    name = str(meta.get("file"))
    batch = mail_files.of_message(_message(life.s, name))
    return [_sent(batch, row) for row in rows]


def _from_model(life, meta: dict, row: dict) -> dict:
    path = FromModel(life.s).path(meta.get("files_in"), row["n"])
    program = bool(row.get("program"))
    return {
        **{key: row.get(key) for key in ("n", "name", "kind", "size", "sha256")},

        "path": "".join(c if c.isprintable() else "_" for c in str(row.get("path"))),
        "there": path is not None,
        "show": path is not None and mail_files.media_type(path) is not None,
        "program": program,
        "words": mail_files.PROGRAM_WORDS if program else "",
    }


def _sent(batch, row: dict) -> dict:
    needs = row.get("needs", [])
    shown = batch and "file" in row and mail_files.media_type(batch.data(row["file"]))
    return {
        **{key: row[key] for key in ("n", "name", "kind", "size", "folder", "count")},
        "path": row.get("path"),
        "sha256": row.get("sha256"),
        "show": bool(shown),
        "needs": needs,
        "words": NEEDS.format(names=", ".join(needs)) if needs else "",
    }


def waiting(life, message: Path, works: bool) -> dict:
    """The files of a message that waits, and how far they are."""
    batch = mail_files.of_message(message)
    if batch is None:
        return {"files": [], "files_state": None}
    if batch.spoiled():
        state = {"state": "problem", "bytes": 0, "done": 0, "words": UNREADABLE}
        return {"files": [], "files_state": state}
    landed, staged = batch.landed(), batch.staged() or {}
    rows = landed or batch.entries()
    needs = staged.get("needs", {})
    rows = [{"needs": needs.get(str(row.get("file")), []), **row} for row in rows]
    size = sum(row["size"] for row in rows)
    said = mail_files.read_json(mailbox.files_state(life.s)) or {}
    going = said.get("going") or {}
    state, done, words = "waiting", 0, ""
    if landed:
        state, done = "there", size
    elif words := said.get("problems", {}).get(message.name, ""):
        state = "problem"
    elif staged:
        state, done = "there", size
    elif not works:
        words = NOT_AT_WORK
    elif going.get("name") == message.name:
        state, done = "going", min(size, going["done"])
    return {
        "files": [_sent(batch, row) for row in rows],
        "files_state": {"state": state, "bytes": size, "done": done, "words": words},
    }





def _message(s, name: str) -> Path:
    """The place of a message of the owner's, by its name of the inbox (checked by the caller, or
    from the archive)."""
    name = Path(name).name
    here = s.mail_in_dir / name
    return here if here.exists() else s.mail_in_dir / "delivered" / name


def _out(life, item: str, n: str) -> tuple[Path, dict]:
    meta = life.meta_of(int(item), A.MAIL_OUT)
    row = next((row for row in meta.get("files", ()) if row["n"] == int(n)), None)
    path = row and FromModel(life.s).path(meta.get("files_in"), row["n"])
    if not path:
        raise FilesRefused("This file is not here any more.", "gone")
    return path, row


def to_save(life, tail: str) -> tuple[Path, dict[str, str]]:
    """A file of the model's, and the head of its download."""
    if not (asked := _OUT.fullmatch(tail)):
        raise FilesRefused("Name the message and the file.")
    path, row = _out(life, *asked.groups())
    name = mail_files.windows_name(row["name"])
    plain = re.sub(r'[^A-Za-z0-9._ ()+-]', "_", name)
    head = {
        "Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}",
        **LOCKED,
    }
    return path, head


def to_show(life, tail: str) -> tuple[Path, str]:
    """A small picture, sent by either side, and its type."""
    if asked := _IN.fullmatch(tail):
        batch = mail_files.of_message(_message(life.s, asked[1]))
        rows = batch.entries() if batch else []
        found = [row["file"] for row in rows if row["n"] == int(asked[2]) and "file" in row]
        path = batch.data(found[0]) if found else None
    elif asked := _OUT.fullmatch(tail):
        path, _ = _out(life, *asked.groups())
    else:
        raise FilesRefused("Name the message and the file.")
    kind = path and mail_files.media_type(path)
    if not kind:
        raise FilesRefused("There is no picture to show.", "gone")
    return path, kind


def forget(life, body: dict) -> dict:
    """The bytes of a file of the model's go. What the archive says of it stays."""
    item, n = body.get("item"), body.get("n")
    if type(item) is not int or type(n) is not int:
        raise FilesRefused("Name the message and the file.")
    path, _ = _out(life, str(item), str(n))
    try:
        path.unlink()
    except OSError:
        raise FilesRefused("The file could not be deleted now. Try again.", "busy") from None
    return {"there": False}
