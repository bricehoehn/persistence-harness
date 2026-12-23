"""Files that go with messages between the owner and the model: what the PC keeps of them.

  mailbox/uploads/<batch>/      what the owner's page has sent so far for a message not sent yet
  mailbox/in/<message>.files/   the same folder, renamed, once the message is in the inbox
  mailbox/files/<folder>/       files that came with a message of the model's

In each, `list.json` says what the files are, and the bytes lie beside it under plain numbers: no
name that came from a page or from the model's machine is ever a name on this PC. Nothing here
opens, runs or unpacks a file. Its first bytes are looked at to say what kind it is.

The archive keeps name, kind, size, sha256 and place of each file. The bytes the owner sent go once
they are on the model's machine, except small pictures. Those the model sent stay until the owner
deletes them."""

from __future__ import annotations

import codecs
import ctypes
import json
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .backup import _DEVICES
from .config import Settings

MAX_FILE = 2 * 2**30
MAX_FILES = 5_000
MAX_ENTRIES = 200
MAX_LISTED = 20
MAX_OUT = 20
PIECE = 3 * 2**20
ROOM = 5 * 2**30
OUT_QUOTA = 20 * 2**30
PICTURE = 10 * 2**20
KEEP_DAYS = 7
RENAME_TRIES, RENAME_PAUSE = 25, 0.04
READ_TRIES = 6
SUFFIX = ".files"
LIST = "list.json"
LANDED = "there.json"
PLAN = "plan.json"
STAGED = "staged.json"
_BATCH = re.compile("[0-9a-f]{32}")
_FOLDER = re.compile("[0-9a-f]{16}")
_NAME_BYTES = 200
_PATH_BYTES = 1_000
_DEEP = 30
_lock = threading.RLock()


class FilesRefused(ValueError):
    """Nothing was changed. The words are the owner's; `reason` is for the page."""

    def __init__(self, words: str, reason: str = "", **more):
        super().__init__(words)
        self.reason, self.more = reason, more





def safe_name(name: str) -> str:
    """One name in a folder of a Linux machine, as near to the given one as it can be: no path,
    nothing that breaks a line or turns the writing round, and no option of a command."""
    name = unicodedata.normalize("NFC", name)
    name = "".join(
        "_" if c in "/\\" or unicodedata.category(c) in _UNSEEN else c for c in name
    ).strip()
    if name in ("", ".", ".."):
        return "_"
    if name[0] in "-~":
        name = "_" + name
    if len(name.encode()) > _NAME_BYTES:
        stem, dot, ending = name.rpartition(".")
        if not stem or len(ending.encode()) > 20:
            stem, dot, ending = name, "", ""
        room = _NAME_BYTES - len((dot + ending).encode())
        name = stem.encode()[:room].decode("utf-8", "ignore") + dot + ending
    return name


_UNSEEN = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


def windows_name(name: str) -> str:
    """The name offered for saving a file on Windows."""
    name = re.sub(r'[<>:"|?*]', "_", safe_name(name)).rstrip(". ")
    return "_" + name if not name or name.partition(".")[0].upper() in _DEVICES else name


def safe_path(path: str) -> str:
    parts = [safe_name(part) for part in re.split(r"[/\\]", path) if part]
    if not parts or len(parts) > _DEEP or len("/".join(parts).encode()) > _PATH_BYTES:
        raise FilesRefused("A file lies too deep in its folders. Nothing was added.", "names")
    return "/".join(parts)



_SIGNS = (
    (b"\x89PNG\r\n\x1a\n", "PNG picture"),
    (b"\xff\xd8\xff", "JPEG picture"),
    (b"GIF8", "GIF picture"),
    (b"%PDF-", "PDF document"),
    (b"!<arch>\ndebian-binary", "Debian package"),
    (b"\x7fELF", "Linux program"),
    (b"SQLite format 3\0", "SQLite database"),
    (b"OggS", "Ogg audio or video"),
    (b"fLaC", "FLAC audio"),
    (b"ID3", "MP3 audio"),
)

_ENDINGS = {
    "deb": "Debian package",
    "py": "Python script",
    "ipynb": "Jupyter notebook",
    "whl": "Python package",
    "sh": "shell script",
    "js": "JavaScript file",
    "html": "HTML page",
    "htm": "HTML page",
    "css": "CSS file",
    "json": "JSON file",
    "csv": "CSV table",
    "md": "Markdown text",
    "txt": "text",
    "svg": "SVG picture",
    "tar": "tar archive",
    "gz": "gzip archive",
    "tgz": "gzip archive",
    "xz": "xz archive",
    "bz2": "bzip2 archive",
    "zst": "zstd archive",
    "zip": "zip archive",
    "7z": "7z archive",
    "rar": "RAR archive",
    "jar": "Java archive",
    "iso": "disk image",
    "img": "disk image",
    "docx": "Word document",
    "xlsx": "Excel table",
    "pptx": "PowerPoint slides",
    "odt": "OpenDocument text",
    "epub": "EPUB book",
    "mp3": "MP3 audio",
    "wav": "WAV audio",
    "m4a": "AAC audio",
    "mp4": "MP4 video",
    "mkv": "Matroska video",
    "webm": "WebM video",
    "mov": "QuickTime video",
    "gguf": "GGUF model",
    "safetensors": "safetensors model",
}

_WRAPS = (
    (b"PK\x03\x04", "zip archive"),
    (b"\x1f\x8b", "gzip archive"),
    (b"\xfd7zXZ\0", "xz archive"),
    (b"(\xb5/\xfd", "zstd archive"),
    (b"BZh", "bzip2 archive"),
    (b"7z\xbc\xaf\x27\x1c", "7z archive"),
    (b"Rar!", "RAR archive"),
    (b"MZ", "Windows program"),
    (b"#!", "script"),
)
HEAD = 4096


def kind_of(name: str, head: bytes) -> str:
    """What a file seems to be, in two or three words. A guess, for a person and for the model."""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WebP picture"
    ending = _ENDINGS.get(name.rpartition(".")[2].lower())
    for signs in (_SIGNS, ((b"", ending),) if ending else (), _WRAPS):
        for sign, words in signs:
            if head.startswith(sign):
                return words
    if not head:
        return "empty file"
    with suppress(UnicodeDecodeError):
        if "\0" not in codecs.getincrementaldecoder("utf-8")().decode(head):
            return "text"
    return "file"


_SHOWN = {
    "PNG picture": "image/png",
    "JPEG picture": "image/jpeg",
    "GIF picture": "image/gif",
    "WebP picture": "image/webp",
}


def media_type(path: Path) -> str | None:
    """The type a small picture is shown as; None for anything else."""
    try:
        with path.open("rb") as file:
            if os.fstat(file.fileno()).st_size > PICTURE:
                return None
            return _SHOWN.get(kind_of("", file.read(HEAD)))
    except OSError:
        return None



_PROGRAMS = set(
    "exe com scr msi msix msp appx bat cmd ps1 psm1 vbs vbe js jse wsf wsh hta cpl dll sys reg lnk "
    "url jar pif gadget application chm iso img vhd vhdx docm xlsm pptm xll html htm mht mhtml "
    "svg xhtml py pyw rdp settingcontent-ms library-ms scf inf".split()
)
PROGRAM_WORDS = (
    "This file can act as a program on your PC. It was made in the model's computer and nobody "
    "has checked it. Open it only if you know what it does."
)


def head_of(path: Path) -> bytes:
    """How a file begins, for its kind."""
    try:
        with path.open("rb") as file:
            return file.read(HEAD)
    except OSError:
        return b""


def is_program(name: str, head: bytes) -> bool:
    ending = name.rstrip(". ").rpartition(".")[2].lower()
    return head.startswith(b"MZ") or ending in _PROGRAMS or _dangerous(ending)


def _dangerous(ending: str) -> bool:
    """What Windows itself calls so on this PC, by the programs that are on it."""
    if os.name != "nt" or not ending:
        return False
    try:
        return bool(ctypes.windll.shlwapi.AssocIsDangerous(ctypes.c_wchar_p(f".{ending}")))
    except (OSError, AttributeError):
        return False


def size_words(size: int) -> str:
    for unit, words in ((2**30, "GB"), (2**20, "MB"), (2**10, "KB")):
        if size >= unit:
            return f"{size / unit:.1f} {words}"
    return "1 byte" if size == 1 else f"{size} bytes"





def write_json(path: Path, value, *, through: bool = True) -> None:
    """Whole under its name, or as it was. `through`: on the drive itself before it has its name,
    so a power cut leaves no list that cannot be read."""
    hidden = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        with hidden.open("w", encoding="utf-8") as file:
            file.write(json.dumps(value, ensure_ascii=False))
            if through:
                file.flush()
                os.fsync(file.fileno())
        renamed(hidden, path)
    except OSError:
        with suppress(OSError):
            hidden.unlink(missing_ok=True)
        raise


def renamed(source: Path, path: Path) -> None:
    """Tried again for a moment while another program (a virus scanner, the page) looks at it."""
    for left in reversed(range(RENAME_TRIES)):
        try:
            return os.replace(source, path)
        except PermissionError:
            if not left:
                raise
            time.sleep(RENAME_PAUSE)


def read_json(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


@dataclass(frozen=True)
class One:
    """One file of a message of the owner's. `path`: from its topmost folder down, `asked`: as the
    page named it (another file of that name can have been there before)."""

    n: int
    path: str
    asked: str
    size: int
    modified: float | None = None

    @property
    def top(self) -> str:
        return self.path.partition("/")[0]

    @property
    def folder(self) -> bool:
        return "/" in self.path


class Batch:
    """The files of one message of the owner's, in `folder`."""

    def __init__(self, folder: Path):
        self.folder = folder

    def files(self) -> list[One]:
        rows = (read_json(self.folder / LIST) or {}).get("files")
        if type(rows) is not list:
            raise FilesRefused("These files are not here any more.", "files_missing")
        return [One(**row) for row in rows]

    def landed(self) -> list[dict] | None:
        """What was put on the model's machine, and where."""
        rows = (read_json(self.folder / LANDED) or {}).get("entries")
        return rows if type(rows) is list else None

    def staged(self) -> dict | None:
        """The sum of each file, and what the packages among them need: whole there by now."""
        found = read_json(self.folder / STAGED)
        return found if found and type(found.get("sha256")) is dict else None

    def plan(self) -> dict | None:
        found = read_json(self.folder / PLAN)
        return found if found and type(found.get("moves")) is list else None

    def spoiled(self) -> bool:
        """A list of it that is needed cannot be read (a drive's fault, say), also a moment later:
        another program can hold it just now."""
        for left in reversed(range(READ_TRIES)):
            if not self._unreadable():
                return False
            if left:
                time.sleep(RENAME_PAUSE)
        return True

    def _unreadable(self) -> bool:
        try:
            self.files()
        except (FilesRefused, TypeError):
            return True
        there = (self.folder / LANDED).exists() and self.landed() is None
        return there and not (self.plan() and self.staged())

    def data(self, n: int) -> Path:
        return self.folder / str(int(n))

    def have(self, one: One) -> int:
        try:
            return self.data(one.n).stat().st_size
        except FileNotFoundError:
            return 0

    def entries(self) -> list[dict]:
        """What was sent, a folder as one entry. Kept in list.json once the message is sent."""
        found = read_json(self.folder / LIST) or {}
        if "entries" in found:
            return found["entries"]
        rows: dict[str, dict] = {}
        for one in self.files():
            row = rows.setdefault(
                one.top,
                {"n": len(rows) + 1, "name": one.top, "size": 0, "folder": one.folder, "count": 0},
            )
            row["size"] += one.size
            row["count"] += 1
            if not one.folder:
                row |= {"file": one.n, "kind": kind_of(one.path, head_of(self.data(one.n)))}
            else:
                row["kind"] = "folder"
        return list(rows.values())

    def settle(self) -> list[dict]:
        """The list as it goes with the message: all is here, and what it is."""
        files = self.files()
        if not files:
            raise FilesRefused("No file was added.", "files_missing")
        for one in files:
            if self.have(one) < one.size:
                raise FilesRefused("Not all files are here yet. Nothing was sent.", "files_missing")
            self.data(one.n).touch()
        entries = self.entries()
        found = read_json(self.folder / LIST)
        write_json(self.folder / LIST, {**found, "entries": entries})
        return entries

    def unsettle(self) -> None:
        found = read_json(self.folder / LIST) or {}
        found.pop("entries", None)
        write_json(self.folder / LIST, found)
        for name in (STAGED, PLAN):
            (self.folder / name).unlink(missing_ok=True)

    def pictures(self) -> list[Path]:
        """Those that the model can be shown as well, beside having them as files."""
        return [
            self.data(row["file"])
            for row in self.entries()
            if row.get("kind") in ("PNG picture", "JPEG picture") and row["size"] <= PICTURE
        ]

    def drop_bytes(self) -> bool:
        """They are on the model's machine. Small pictures stay, for the page. False: another
        program holds one of them just now."""
        keep = {
            str(row["file"])
            for row in self.entries()
            if "file" in row and media_type(self.data(row["file"]))
        }
        gone = True
        for one in self.files():
            if str(one.n) not in keep:
                try:
                    self.data(one.n).unlink(missing_ok=True)
                except OSError:
                    gone = False
        return gone


def of_message(message: Path) -> Batch | None:
    """The files that came with a message in the inbox (or delivered). Only a folder of its own
    beside it: a link leads nowhere."""
    folder = message.with_name(message.name + SUFFIX)
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
        return None
    return Batch(folder)





def free_here(s: Settings) -> int:
    return shutil.disk_usage(s.data_dir).free


class Uploads:
    """What the owner's page sends, piece by piece, before the message is sent."""

    def __init__(self, s: Settings):
        self.s = s
        self.root = s.mail_in_dir.parent / "uploads"

    def _batch(self, batch, *, there: bool = True) -> Batch:
        if type(batch) is not str or not _BATCH.fullmatch(batch):
            raise FilesRefused("Name the files' batch.")
        found = Batch(self.root / batch)
        if there and not (found.folder / LIST).is_file():
            raise FilesRefused("These files are not here any more.", "files_missing")
        return found

    def begin(self, batch, given) -> dict:
        """Take `given` files into the batch. One named before keeps its number and what has come
        of it, so a page can go on after a break."""
        if type(given) is not list or not given or len(given) > 500:
            raise FilesRefused("Name the files, at most 500 at once.")
        with _lock:
            self._clear_old(batch)
            place = self._batch(batch, there=False)
            if place.folder.exists() and place.spoiled():
                shutil.rmtree(place.folder)
            files = place.files() if (place.folder / LIST).is_file() else []
            known = {(one.asked, one.size, one.modified): one for one in files}
            taken = {one.path for one in files}
            next_n = max((one.n for one in files), default=0) + 1
            answer = []
            for row in given:
                asked, size, modified = _asked(row)
                one = known.get((asked, size, modified))
                if one is None:
                    one = One(next_n, _free(asked, taken), asked, size, modified)
                    next_n += 1
                    known[(asked, size, modified)] = one
                    taken.add(one.path)
                    files.append(one)
                answer.append(one)
            _check(files)
            left = sum(one.size - place.have(one) for one in files)
            whole = sum(one.size for one in files)

            if free_here(self.s) < left + whole + ROOM:
                raise FilesRefused(
                    f"These files need {size_words(left + whole)} on this PC (once on the way and "
                    f"once in the run's computer), and {size_words(ROOM)} must stay free. There "
                    f"are {size_words(free_here(self.s))} free. Nothing was added.",
                    "no_room",
                )
            place.folder.mkdir(parents=True, exist_ok=True)
            write_json(
                place.folder / LIST,
                {"made": self._made(place), "files": [vars(one) for one in files]},
            )
            return self._told(place, answer)

    def _made(self, place: Batch) -> float:
        return (read_json(place.folder / LIST) or {}).get("made") or time.time()

    def _told(self, place: Batch, some: list[One] | None = None) -> dict:
        files = place.files()
        rows = files if some is None else some
        return {
            "batch": place.folder.name,
            "made": self._made(place),
            "files": [
                {"n": one.n, "path": one.path, "size": one.size, "have": place.have(one)}
                for one in rows
            ],
            "bytes": sum(one.size for one in files),
            "have": sum(place.have(one) for one in files),
        }

    def piece(self, batch, n, at, data: bytes) -> dict:
        with _lock:
            place = self._batch(batch)
            one = next((one for one in place.files() if one.n == n), None)
            if one is None or type(at) is not int or at < 0:
                raise FilesRefused("Name the file and where the piece begins.")
            have = place.have(one)
            if at != have:
                raise FilesRefused("The piece does not follow the last one.", "at", have=have)
            if not data or len(data) > PIECE or have + len(data) > one.size:
                raise FilesRefused("The piece does not fit the file as it was named.", "size")
            if free_here(self.s) < len(data) + ROOM:
                raise FilesRefused("This PC's disk is too full to go on.", "no_room")
            try:
                with place.data(n).open("ab") as file:
                    file.write(data)
                    if have + len(data) == one.size:
                        file.flush()
                        os.fsync(file.fileno())
            except OSError:
                words = "This PC could not write the file. Is its disk full?"
                raise FilesRefused(words, "no_room") from None
            return {"n": n, "have": have + len(data), "size": one.size}

    def drop(self, batch, numbers=None) -> dict:
        with _lock:
            place = self._batch(batch)
            files = place.files()
            gone = [one for one in files if numbers is None or one.n in numbers]
            left = [one for one in files if one not in gone]
            if not left:
                shutil.rmtree(place.folder, ignore_errors=True)
                return {"batch": batch, "files": [], "bytes": 0, "have": 0}
            write_json(
                place.folder / LIST,
                {"made": self._made(place), "files": [vars(one) for one in left]},
            )
            for one in gone:
                place.data(one.n).unlink(missing_ok=True)
            return self._told(place)

    def open(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        with _lock:
            self._clear_old()
            found = [Batch(folder) for folder in self.root.iterdir() if _BATCH.fullmatch(folder.name)]
            return [self._told(place) for place in found if not place.spoiled()]

    @contextmanager
    def going(self, batch):
        """The batch as it goes with a message. Nothing is added to it or taken out meanwhile."""
        with _lock:
            place = self._batch(batch)
            place.settle()
            yield place

    def _clear_old(self, batch=None) -> None:
        if not self.root.is_dir():
            return
        for folder in self.root.iterdir():
            if folder.name != batch and time.time() - folder.stat().st_mtime > KEEP_DAYS * 86400:
                shutil.rmtree(folder, ignore_errors=True)


def _asked(row) -> tuple[str, int, float | None]:
    path = row.get("path") if type(row) is dict else None
    size = row.get("size") if type(row) is dict else None
    if type(path) is not str or type(size) is not int or size < 0:
        raise FilesRefused("Name each file with its path and size.")
    path = safe_path(path)
    if size > MAX_FILE:
        raise FilesRefused(
            f"{path} is {size_words(size)}. One file can be {size_words(MAX_FILE)} at most. "
            "Nothing was added.",
            "too_large",
        )
    modified = row.get("modified")
    if type(modified) not in (int, float) or not 315_532_800_000 <= modified <= time.time() * 1000:
        modified = None
    return path, size, None if modified is None else modified / 1000


def _check(files: list[One]) -> None:
    if len(files) > MAX_FILES or len({one.top for one in files}) > MAX_ENTRIES:
        raise FilesRefused(
            f"At most {MAX_FILES:,} files go with one message, and {MAX_ENTRIES} files and folders "
            "side by side. Pack them, or send some with the next one. Nothing was added.",
            "too_many",
        )
    folders = {str(up) for one in files for up in PurePosixPath(one.path).parents}
    if folders & {one.path for one in files}:
        raise FilesRefused("A file and a folder have the same name. Nothing was added.", "names")


def _free(path: str, taken: set[str]) -> str:
    """`path`, or with a number where another file of the batch has it."""
    folder, slash, name = path.rpartition("/")
    stem, dot, ending = name.rpartition(".") if "." in name[1:] else (name, "", "")
    k = 1
    while path in taken:
        k += 1
        path = f"{folder}{slash}{stem}-{k}{dot}{ending}"
    return path




FILE_LINE = "[file with this message: {path}, {kind}, {size}]"
FOLDER_LINE = "[folder with this message: {path}, {count} files, {size}]"
SENT_LINE = "[file sent with this message: {path}, {kind}, {size}]"
REST_LINE = "[{n} more files and folders with this message in {folder}, {size}]"


def lines(entries: list[dict]) -> str:
    """Name, kind, size and place of the files that came with a message, and nothing else."""
    said = [
        (FOLDER_LINE if row["folder"] else FILE_LINE).format(
            path=row["path"], kind=row["kind"], count=row["count"], size=size_words(row["size"])
        )
        for row in entries[:MAX_LISTED]
    ]
    if rest := entries[MAX_LISTED:]:
        folder = rest[0]["path"].rpartition("/")[0]
        size = size_words(sum(row["size"] for row in rest))
        said.append(REST_LINE.format(n=len(rest), folder=folder, size=size))
    return "\n".join(said)


def with_lines(text: str, said: str) -> tuple[str, int]:
    """A message with its lines on files, and how much of it is the message itself."""
    return (f"{text}\n\n{said}", len(text)) if text.strip() else (said, 0)


def sent(text: str, taken: dict) -> tuple[str, dict]:
    """A message of the model's as its archive keeps it, with a line for each file, and what its
    record says of them (`taken`: file_carrier.taken_out)."""
    if not taken:
        return text, {}

    files = [{**row, "path": row["path"].encode("utf-8", "replace").decode()} for row in taken["files"]]
    taken = {**taken, "files": files}
    rows = [{**row, "size": size_words(row["size"])} for row in files]
    kept, typed = with_lines(text, "\n".join(SENT_LINE.format(**row) for row in rows))
    return kept, {**taken, "typed": typed}


def longest(entries: list[dict]) -> int:
    """The most characters `lines` can take for these, wherever they come to lie."""
    return sum(len(row["name"]) + 150 for row in entries[:MAX_LISTED]) + 150





class FromModel:
    """The files of the model's messages, kept on this PC as bytes only."""

    def __init__(self, s: Settings):
        self.s = s
        self.root = s.mail_in_dir.parent / "files"

    def kept(self) -> int:
        total = 0
        for folder, _, names in os.walk(self.root):
            for name in names:
                with suppress(OSError):
                    total += os.path.getsize(os.path.join(folder, name))
        return total

    def room(self) -> int:
        """How many bytes may still come."""
        return max(0, min(free_here(self.s) - ROOM, OUT_QUOTA - self.kept()))

    def new(self) -> Path:
        folder = self.root / f".{secrets.token_hex(8)}.part"
        folder.mkdir(parents=True)
        return folder

    @staticmethod
    def keep(folder: Path) -> str:
        """All of a message's files are there."""
        name = folder.name.strip(".").removesuffix(".part")
        renamed(folder, folder.with_name(name))
        return name

    def path(self, folder, n) -> Path | None:
        if type(folder) is not str or not _FOLDER.fullmatch(folder):
            return None
        place = self.root / folder
        path = place / str(int(n))
        if place.is_symlink() or place.is_junction() or path.is_symlink() or not path.is_file():
            return None
        return path

    def clear(self, used: set[str]) -> None:
        """At a start: what a break left, and what no message in the archive names."""
        if self.root.is_dir():
            for folder in self.root.iterdir():
                if folder.name not in used:
                    shutil.rmtree(folder, ignore_errors=True)
