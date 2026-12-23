"""The application's one downloader: the parts named in parts.json, checked before use.

Nothing is loaded without a call that names the part. Files are only put into, and used from,
folders no other user of the PC can change. A file gets its final name only after
its size and hash (or, for the one part whose maker replaces it, Microsoft's signature) are
right. Unfinished files are "<name>.part" and go on where they stopped. Nothing here runs a
file, and only checked archives are unpacked. No setup code is needed by a run or a stop.

    fetch_part("llama-cpu", folder)      the files of one part, checked
    needed_bytes(ids, folder)            what is still to be loaded, for the space check
    with verified("7zip", folder) as paths:  checked again and unchangeable while in use
    unpack_zip("llama-cpu", folder, to)  checked archive to a folder
    adopt("model-q4", where, folder)     use a file the user already has where it lies
    forget("model-q4", folder)           stop using it; it can then be loaded
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import ipaddress
import json
import os
import re
import shutil
import stat
import tarfile
import threading
import time
import zipfile
import zlib
from collections import deque
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

import httpx

from app import ours, system
from harness.control import held_retry

PARTS = Path(__file__).with_name("parts.json")
IN_PLACE = "in-place.json"
OTHER = "other"

_VERSION = json.loads(PARTS.with_name("product.json").read_text("utf-8"))["version"]
USER_AGENT = f"PersistenceHarness/{_VERSION} (application setup)"
CHUNK = 1 << 20
MARGIN = 512 * CHUNK
UNPINNED_LIMIT = 100 * CHUNK
TRIES_WITHOUT_PROGRESS = 4
PIECE = CHUNK // 4
SILENT_SECONDS = 30.0

SPEED_SECONDS = 10.0
FIRST_LOOK, LAST_LOOK = 15.0, 600.0
ENOUGH = 25 * CHUNK
SLOW = 3 * CHUNK
MUCH, BETTER = 3, 1.5
NEARLY = 20.0
REDIRECTS = 8
SHARING_VIOLATION = 32


class Progress(NamedTuple):
    part: str
    file: str
    done: int
    total: int | None
    stage: str
    speed: float | None = None
    slow: bool = False


class FetchError(Exception):
    """A plain reason. `kind` is one of: unknown-part, space, network, gone, redirect, size,
    hash, signature, path, folder, busy, missing, other-file, disk, cancelled."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def load_parts(path: Path = PARTS) -> dict:
    """id -> part, from parts.json."""
    return {p["id"]: p for p in json.loads(Path(path).read_text(encoding="utf-8"))["parts"]}


def _part(part_id: str, parts: dict | None) -> dict:
    parts = load_parts() if parts is None else parts
    if part_id not in parts:
        raise FetchError("unknown-part", f"There is no part called {part_id}.")
    return parts[part_id]




_DEVICES = {
    "con",
    "prn",
    "aux",
    "nul",
    "conin$",
    "conout$",
    *(f"{n}{i}" for n in ("com", "lpt") for i in "0123456789¹²³"),
}


def safe_name(name: str) -> tuple[str, ...]:
    """The pieces of a relative file name that stays inside its folder on Windows."""
    pieces = name.split("/")
    for piece in pieces:
        if (
            piece in ("", ".", "..")
            or piece[-1] in ". "
            or any(c in '\\:<>"|?*' or c < " " for c in piece)
            or piece.split(".")[0].rstrip().lower() in _DEVICES
        ):
            raise FetchError("path", f"The name {name!r} is not a safe file name; refused.")
    return tuple(pieces)


def _inside(folder: Path, name: str) -> Path:
    """folder/name, also proven through links and junctions that already exist."""
    target = folder.joinpath(*safe_name(name))
    if not target.parent.resolve().is_relative_to(folder.resolve()):
        raise FetchError("path", f"{name!r} would leave its folder through a link; refused.")
    _private(target.parent)
    return target





def _pin(spec: dict) -> tuple[str | None, str] | None:
    for kind in ("sha256", "sha512"):
        if spec.get(kind):
            return kind, spec[kind].lower()
    return None, None


def _unwatched(_done: int) -> None:
    pass


def _digest(f, kind: str, tick: Callable[[int], None] = _unwatched) -> str:
    h, done = hashlib.new(kind), 0
    while block := f.read(CHUNK):
        h.update(block)
        done += len(block)
        tick(done)
    return h.hexdigest()


@contextlib.contextmanager
def _held(path: Path):
    """The file open for reading, and nobody can change, replace or delete it meanwhile."""
    if os.name != "nt":
        with open(path, "rb") as f:
            yield f
        return
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE

    handle = kernel.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error == SHARING_VIOLATION:
            raise FetchError("busy", f"{Path(path).name} is being written by another program.")
        raise ctypes.WinError(error)
    with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb") as f:
        yield f


def _check_size(size: int, spec: dict) -> None:
    if size != spec["size"]:
        raise FetchError(
            "size", f"{spec['name']} has {size} bytes, not the expected {spec['size']}."
        )


def _check_open(f, path: Path, spec: dict, tick: Callable[[int], None] = _unwatched) -> None:
    """Raise unless the open file `f` (at `path`) is the file `spec` names."""
    if spec.get("signer"):
        signed = system.signature(path)
        if not signed.ok or signed.signer != spec["signer"]:
            raise FetchError(
                "signature",
                f"{spec['name']} does not carry a valid signature of "
                f"{spec['signer']}: {signed.reason}",
            )
        name, version = system.file_version(path)
        lowest = tuple(int(n) for n in spec["min_version"].split("."))
        if not re.match(spec["product"], name or "") or version < lowest:
            raise FetchError(
                "signature",
                f"{spec['name']} is signed by {spec['signer']} but is not the expected program, "
                f"version {spec['min_version']} or newer (it says: {name or 'nothing'}).",
            )
        return
    kind, want = _pin(spec)
    if kind is None or not spec.get("size"):
        raise FetchError(
            "hash",
            f"{spec['name']} has no confirmed hash and size in the list of parts, "
            f"so it is not used.",
        )
    _check_size(os.fstat(f.fileno()).st_size, spec)
    f.seek(0)
    if _digest(f, kind, tick) != want:
        raise FetchError(
            "hash", f"{spec['name']} is not the maker's file: its {kind} does not match."
        )


def _check(path: Path, spec: dict, tick: Callable[[int], None] = _unwatched) -> None:
    with _held(path) as f:
        _check_open(f, path, spec, tick)


def _private(folder: Path) -> Path:
    try:
        return system.private_folder(folder)
    except system.PrivateError as e:
        raise FetchError("folder", str(e)) from None






_RECORD = threading.Lock()


def _record(folder: Path) -> dict:
    try:
        with _RECORD:
            text = held_retry(lambda: (Path(folder) / IN_PLACE).read_text(encoding="utf-8"))
        return json.loads(text)
    except FileNotFoundError:
        return {}
    except ValueError:
        raise FetchError("other-file", f"{IN_PLACE} in {folder} is damaged.") from None


def noted(folder: Path) -> dict:
    """Those of the record whose file can be used now. A drive may have been taken away, or the user
    has deleted or changed his file: then the maker's is loaded, if he says yes to that."""
    return {name: one for name, one in _record(folder).items() if _good(one)}


def _good(entry: dict) -> bool:
    if entry.get(OTHER):
        return False
    try:
        return Path(entry["path"]).stat().st_size == entry["size"]
    except OSError:
        return False


def is_other(spec: dict, path: Path, folder: Path) -> bool:
    """Whether this very file of the user's was found to be another one than the maker's. It is not
    taken a second time, until it changes again."""
    one = _record(folder).get(spec["name"], {})
    if not one.get(OTHER) or one["path"] != str(path):
        return False
    with contextlib.suppress(OSError):
        at = path.stat()
        return [at.st_size, at.st_mtime_ns] == [one["size"], one["mtime_ns"]]
    return False


@contextlib.contextmanager
def _of_the_users(f, path: Path, spec: dict, folder: Path):
    """Around the check of a file of the user's own. What is wrong with it is said as that, for it
    is neither changed nor deleted, and it is written down."""
    try:
        yield
    except FetchError as e:
        if e.kind in ("hash", "size", "signature"):
            _remember(folder, {spec["name"]: {**_entry(f, path, spec), OTHER: True}})
        raise


def _remember(folder: Path, changes: dict) -> None:
    """Add entries to the record; an entry of None is taken out."""
    path = Path(folder) / IN_PLACE
    with _locked(path.with_name(IN_PLACE + ".lock")):
        entries = {k: v for k, v in {**_record(folder), **changes}.items() if v is not None}
        half = path.with_name(IN_PLACE + ".part")
        half.write_text(json.dumps(entries, indent=1), encoding="utf-8")
        with _RECORD:
            held_retry(lambda: os.replace(half, path))


def _entry(f, path: Path, spec: dict) -> dict:
    now = os.fstat(f.fileno())
    return {
        "path": str(path),
        "size": now.st_size,
        "mtime_ns": now.st_mtime_ns,
        "pin": _pin(spec)[1],
    }


@contextlib.contextmanager
def _ready(folder: Path, spec: dict, tick: Callable[[int], None] = _unwatched):
    """Yields the path of a checked file, held unchangeable while the block runs. A file in
    `folder` is hashed each time; one used where it lies only when its size or time changed."""
    name = spec["name"]
    local = Path(folder).joinpath(*safe_name(name))
    used = None if local.is_file() else _record(folder).get(name)
    path = Path(used["path"]) if used else local
    if not path.is_file():
        raise FetchError(
            "missing",
            f"The file you chose is no longer there: {path}. Put it back, or choose it again."
            if used
            else f"{name} is not there.",
        )
    with _held(path) as f:
        if not used:
            _check_open(f, path, spec, tick)
        elif _entry(f, path, spec) != used:
            try:
                with _of_the_users(f, path, spec, folder):
                    _check_open(f, path, spec, tick)
            except FetchError as e:
                if e.kind == "cancelled":
                    raise
                raise FetchError(
                    e.kind, f"The file you chose has changed since it was checked: {path}. {e}"
                ) from None
            _remember(folder, {name: _entry(f, path, spec)})
        yield path





def _nearest(folder: Path) -> Path:
    folder = Path(folder).absolute()
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    return folder


def check_space(folder: Path, need: int, usage=shutil.disk_usage) -> None:
    """Raise when the drive of `folder` has not `need` bytes and a margin free."""
    free = usage(_nearest(folder)).free
    if free < need + MARGIN:
        raise FetchError(
            "space",
            f"Not enough free space: {(need + MARGIN) / 2**30:.1f} GB "
            f"are needed, {free / 2**30:.1f} GB are free.",
        )


def _missing(spec: dict, folder: Path) -> int:
    final = Path(folder).joinpath(*safe_name(spec["name"]))

    have = _size(final.with_name(final.name + ".part"))
    if final.is_file() or spec["name"] in noted(folder):
        return 0
    return max(spec["size"] - have, 0) if spec.get("size") else UNPINNED_LIMIT


def needed_bytes(part_ids, folder: Path, parts: dict | None = None) -> int:
    """Bytes still to be loaded for these parts into `folder` (a shared file counts once)."""
    specs = {s["name"]: s for i in part_ids for s in _part(i, parts)["files"]}
    return sum(_missing(s, folder) for s in specs.values())





@contextlib.contextmanager
def _locked(path: Path):
    """Held by the system, so it is free again when a process dies."""
    held = False
    try:
        with open(path, "a+b") as f:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise FetchError(
                    "busy", f"{path.stem} is already being loaded by another window or process."
                ) from None
            held = True
            yield
    finally:
        if held:
            with contextlib.suppress(OSError):
                path.unlink()





def _quiet(_progress: Progress) -> None:
    pass


def _never() -> bool:
    return False


class Line:
    """How fast the files come, over every connection of one work. A slow one is given up for a new
    one, which goes on at the same byte: when it is far below what there was before, or when no
    other was compared with it. One that is no better is left alone longer each time."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock, self._seen = clock, deque()
        self.speed: float | None = None
        self._best = self._before = 0.0
        self._began, self._wait, self._goes_on = clock(), FIRST_LOOK, False

    def opened(self, goes_on: bool) -> None:
        """`goes_on`: the server was seen to go on in the middle, or says that it can."""
        self._seen.clear()
        self._began, self._goes_on, self.speed = self._clock(), goes_on, None

    def got(self, done: int) -> None:
        now = self._clock()
        self._seen.append((now, done))
        while now - self._seen[0][0] > SPEED_SECONDS and len(self._seen) > 1:
            self._seen.popleft()
        since, had = self._seen[0]
        if now - since >= 1:
            self.speed = (done - had) / (now - since)

    @property
    def slow(self) -> bool:
        return self.speed is not None and (self.speed < SLOW or self.speed < self._best / MUCH)

    def another(self, left: int) -> bool:
        """Whether a new connection is worth it now. `left`: bytes of the file still to come."""
        speed = self.speed
        young = self._clock() - self._began < self._wait
        if speed is None or young or not self._goes_on:
            return False
        self._best = max(self._best, speed)
        if speed >= ENOUGH and speed >= self._best / MUCH or left < speed * NEARLY:
            return False
        better = not self._before or speed >= self._before * BETTER
        self._wait = FIRST_LOOK if better else min(self._wait * 2, LAST_LOOK)
        self._before = speed
        return True


@dataclass
class Hooks:
    """What a caller may watch or decide while files are loaded or unpacked."""

    progress: Callable[[Progress], None] = _quiet
    cancel: Callable[[], bool] = _never
    usage: Callable = shutil.disk_usage
    sleep: Callable[[float], None] = time.sleep
    local_http: bool = False
    line: Line = field(default_factory=Line)


def _allowed(url: str, local_http: bool) -> str:
    """HTTPS to a public host name, without a name or password in the address. `local_http`
    is for the tests only: it also allows plain HTTP to 127.0.0.1."""
    u = urlsplit(url)
    host = (u.hostname or "").rstrip(".")
    if local_http and u.scheme == "http" and host == "127.0.0.1":
        return url
    try:
        ipaddress.ip_address(host)
        numbered = True
    except ValueError:
        numbered = False
    if (
        u.scheme != "https"
        or u.username
        or u.password
        or numbered
        or "." not in host
        or host.endswith((".localhost", ".local"))
    ):
        raise FetchError(
            "redirect",
            f"The address leads to {u.scheme or 'nothing'}://{host}, "
            f"which is not a public HTTPS address; refused.",
        )
    return url


class _Again(Exception):
    """This try failed but another one may succeed."""


class _TooSlow(Exception):
    """Nothing failed: another connection goes on from here."""


@contextlib.contextmanager
def _answer(client, url: str, have: int, *, local_http: bool):
    """The server's answer for the file from byte `have`, every redirect looked at first."""
    headers = {"Range": f"bytes={have}-"} if have else {}
    for _ in range(REDIRECTS + 1):
        with client.stream("GET", _allowed(url, local_http), headers=headers) as r:
            if not r.has_redirect_location:
                yield r
                return
            url = urljoin(url, r.headers["location"])
    raise FetchError("redirect", "The server redirects too often; stopped.")


def _start_at(r, part: Path, have: int, size: int | None) -> int:
    """Where the body of this answer begins in the file, if the answer fits what we asked."""
    code = r.status_code
    if code == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE:
        part.unlink(missing_ok=True)
        raise _Again("the server could not go on from the unfinished file")
    if code in (408, 425, 429) or code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        raise _Again(f"the server answered {code}")
    if code not in (HTTPStatus.OK, HTTPStatus.PARTIAL_CONTENT):
        raise FetchError(
            "gone", f"The maker no longer offers this file (the server answered {code})."
        )
    if r.headers.get("content-encoding", "identity") != "identity":
        raise FetchError("size", "The server sent the file repacked; refused.")
    if code == HTTPStatus.PARTIAL_CONTENT:
        span, _, claimed = r.headers.get("content-range", "").partition("/")
        if not span.startswith(f"bytes {have}-"):
            part.unlink(missing_ok=True)
            raise _Again("the server went on from the wrong place")
        claimed = None if claimed == "*" else claimed
    else:
        have, claimed = 0, r.headers.get("content-length")
    if size is not None and claimed is not None and claimed != str(size):
        raise FetchError(
            "size", f"The server says the file has {claimed} bytes, not the expected {size}."
        )
    return have


def _write(r, part: Path, have: int, limit: int, tick: Callable[[int], None]) -> int:
    with open(part, "ab" if have else "wb") as f:
        for block in r.iter_raw(PIECE):
            have += len(block)
            if have > limit:
                break
            f.write(block)
            tick(have)
    if have > limit:
        part.unlink()
        raise FetchError("size", "The server sends more than the expected size; stopped.")
    return have


def _stream(ask, part: Path, size: int | None, tick, line: Line) -> None:
    """Bring `part` to the whole file, going on from what it holds when the server can."""
    have = part.stat().st_size if part.is_file() else 0
    if size is None or have > size:
        have = 0
        part.unlink(missing_ok=True)
    if have == size:
        return
    with ask(have) as r:
        start = _start_at(r, part, have, size)
        says = r.headers.get("accept-ranges", "").lower() == "bytes"

        line.opened(r.status_code == HTTPStatus.PARTIAL_CONTENT or (says and not have))
        have = _write(r, part, start, size or UNPINNED_LIMIT, tick)
        length = r.headers.get("content-length")
        if (size is not None and have < size) or (
            size is None and length is not None and have < int(length)
        ):
            raise _Again("the connection ended before the file was complete")


def _size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except FileNotFoundError:
        return 0


def _download(client, spec: dict, part: Path, tick, hooks: Hooks) -> None:
    """Fill `part` and check it, over broken connections and further addresses."""
    urls, at, stalls, wrong = list(spec["urls"]), 0, 0, 0
    while True:
        url, before = urls[at % len(urls)], _size(part)
        try:
            ask = partial(_answer, client, url, local_http=hooks.local_http)
            _stream(ask, part, spec.get("size"), tick("download"), hooks.line)
            _check(part, spec, tick("check"))
            return
        except _TooSlow:
            stalls = 0
        except (_Again, httpx.HTTPError) as e:
            stalls = 0 if _size(part) > before else stalls + 1
            if stalls >= TRIES_WITHOUT_PROGRESS * len(urls):
                raise FetchError(
                    "network",
                    f"{spec['name']} could not be loaded: {str(e) or type(e).__name__}. "
                    f"It goes on later from where it stopped.",
                ) from None
            if stalls:
                at += 1
                hooks.sleep(min(2**stalls, 15))
        except FetchError as e:
            if e.kind in ("hash", "signature"):
                part.unlink(missing_ok=True)
                wrong += 1
                if wrong > 1:
                    raise FetchError(
                        e.kind, f"Loaded twice and wrong both times, then deleted. {e}"
                    ) from None
            elif e.kind in ("gone", "redirect", "size") and len(urls) > 1:
                urls.remove(url)
            else:
                raise


def _ticker(part_id: str, spec: dict, hooks: Hooks, stage: str):
    def tick(done):
        if hooks.cancel():
            raise FetchError(
                "cancelled",
                "Stopped on request. An unfinished download is kept and goes on from there.",
            )
        line, size = hooks.line, spec.get("size")
        if stage != "download":
            return hooks.progress(Progress(part_id, spec["name"], done, size, stage))
        line.got(done)
        hooks.progress(Progress(part_id, spec["name"], done, size, stage, line.speed, line.slow))
        if line.another((size or done) - done):
            raise _TooSlow
        return None

    return tick


def _fetch_file(client, part_id: str, spec: dict, folder: Path, hooks: Hooks) -> Path:
    final = _inside(folder, spec["name"])
    size = spec.get("size")

    def tick(stage):
        return _ticker(part_id, spec, hooks, stage)

    if not final.exists() and spec["name"] in noted(folder):
        with _ready(folder, spec, tick("check")) as path:
            hooks.progress(Progress(part_id, spec["name"], path.stat().st_size, size, "done"))
            return path

    with _locked(final.with_name(final.name + ".lock")):
        if final.exists():
            try:
                _check(final, spec, tick("check"))
            except FetchError as e:
                if e.kind == "cancelled":
                    raise
                raise FetchError(
                    "other-file",
                    f"A different file called {spec['name']} is already in "
                    f"{folder}. Move it away first. ({e})",
                ) from None
        else:
            part = final.with_name(final.name + ".part")
            if not part.exists():
                ours.comes(folder, part)
            try:
                _download(client, spec, part, tick, hooks)
            finally:
                if not part.exists():
                    ours.delete(folder, ())
            held_retry(lambda: os.replace(part, final))
            ours.came(folder, final, part)
    hooks.progress(Progress(part_id, spec["name"], final.stat().st_size, size, "done"))
    return final


def fetch_part(
    part_id: str, folder: Path, parts: dict | None = None, hooks: Hooks | None = None
) -> list[Path]:
    """Load the files of one part into `folder` and return them, all checked. Space for all
    of them is looked at before the first byte."""
    part, hooks = _part(part_id, parts), hooks or Hooks()
    folder = Path(folder)
    check_space(folder, sum(_missing(s, folder) for s in part["files"]), hooks.usage)
    _private(folder)
    try:

        with httpx.Client(
            follow_redirects=False,
            timeout=httpx.Timeout(SILENT_SECONDS, connect=20.0),
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        ) as client:
            return [_fetch_file(client, part_id, spec, folder, hooks) for spec in part["files"]]
    except OSError as e:
        raise FetchError("disk", f"The file could not be written: {e.strerror or e}.") from None


@contextlib.contextmanager
def verified(part_id: str, folder: Path, parts: dict | None = None, hooks: Hooks | None = None):
    """`with verified(...) as paths:` the files of a part, checked now and kept unchangeable
    until the block ends. Run or read them inside it."""
    specs, hooks = _part(part_id, parts)["files"], hooks or Hooks()
    if not Path(folder).is_dir():
        raise FetchError("missing", f"{folder} is not there.")
    _private(folder)
    with contextlib.ExitStack() as held:
        paths = []
        for spec in specs:
            tick = _ticker(part_id, spec, hooks, "check")
            try:
                paths.append(held.enter_context(_ready(folder, spec, tick)))
            except OSError as e:
                raise FetchError("disk", f"{spec['name']}: {e.strerror or e}.") from None
        yield paths


def lying(spec: dict, folder: Path) -> Path | None:
    """The user's own copy of this file in the folder or right below it: under its own name, or
    under another one with exactly its size. Whether it is the maker's, its hash says later."""
    names = safe_name(spec["name"])
    own, size = Path(folder).joinpath(*names), spec.get("size")
    if own.is_file() and (not size or own.stat().st_size == size):
        return own
    if not size:
        return None
    same = [path for path, size in _around(Path(folder)) if size == spec["size"]]
    named = [path for path in same if path.name.lower() == names[-1].lower()]
    return next(iter(named or (same if spec["size"] > CHUNK else [])), None)


def _around(folder: Path) -> list[tuple[Path, int]]:
    """The files in it and in the folders right below, with their sizes. Links are left out."""
    found, places = [], [folder]
    for one in places:
        with contextlib.suppress(OSError), os.scandir(one) as entries:
            for entry in entries:
                if entry.is_symlink() or entry.is_junction():
                    continue
                if entry.is_dir():
                    if one == folder:
                        places.append(Path(entry.path))
                else:
                    found.append((Path(entry.path), entry.stat().st_size))
    return found


def _sources(specs: list, source: Path) -> dict:
    """name -> the user's file. `source` is one file, or a folder with the files of a part."""
    names = [s["name"] for s in specs]
    if source.is_file() and len(names) == 1:
        return {names[0]: source}
    base = source
    if source.is_file():
        if source.name not in names:
            raise FetchError("other-file", f"Choose the files named {', '.join(names)}.")
        base = source.parent
    found: dict[str, Path | None] = {}
    for spec in specs:
        path = lying(spec, base)
        found[spec["name"]] = None if path in found.values() else path
    lacking = [name for name, path in found.items() if path is None]
    if lacking:
        raise FetchError("missing", f"Not found in {base}: {', '.join(lacking)}.")
    return found


def adopt(
    part_id: str,
    source: Path,
    folder: Path,
    parts: dict | None = None,
    hooks: Hooks | None = None,
) -> list[Path]:
    """Use files the user already has where they lie: checked, then noted in `folder`,
    nothing copied. Only exactly the listed files are taken."""
    specs, hooks = _part(part_id, parts)["files"], hooks or Hooks()
    folder = _private(folder)
    found = _sources(specs, Path(source).absolute())
    entries, paths = {}, []
    try:
        for spec in specs:
            path = found[spec["name"]]
            local = folder.joinpath(*safe_name(spec["name"]))
            path = local if local.is_file() else path
            with _held(path) as f, _of_the_users(f, path, spec, folder):
                _check_open(f, path, spec, _ticker(part_id, spec, hooks, "check"))
                entries[spec["name"]] = None if path == local else _entry(f, path, spec)
            paths.append(path)
        _remember(folder, entries)
    except OSError as e:
        raise FetchError("disk", f"The file could not be read: {e.strerror or e}.") from None
    return paths


def copy_in(
    part_id: str,
    source: Path,
    folder: Path,
    parts: dict | None = None,
    hooks: Hooks | None = None,
) -> None:
    """Copy files the user already has into `folder`. Each lies there under a side name until it is
    checked, so what bears a name of the list is whole and right. The user's own are only read."""
    specs, hooks = _part(part_id, parts)["files"], hooks or Hooks()
    folder = _private(Path(folder))
    theirs = _sources(specs, Path(source).absolute())
    for spec in specs:
        final, own = _inside(folder, spec["name"]), theirs[spec["name"]]
        if final.is_file():
            continue
        side = final.with_name(final.name + ".own")
        with _locked(final.with_name(final.name + ".lock")):
            side.unlink(missing_ok=True)
            if spec.get("size"):
                _check_size(own.stat().st_size, spec)
            check_space(folder, spec.get("size") or 0, hooks.usage)
            try:
                shutil.copyfile(own, side)
                _check(side, spec, _ticker(part_id, spec, hooks, "check"))
                held_retry(partial(os.replace, side, final))
                ours.came(folder, final)
            finally:
                with contextlib.suppress(OSError):
                    side.unlink(missing_ok=True)


def forget(part_id: str, folder: Path, parts: dict | None = None) -> None:
    """No longer use the user's own files of this part. They are not touched."""
    _remember(_private(folder), {s["name"]: None for s in _part(part_id, parts)["files"]})





def _entries(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """The files of an archive, after every entry has been found harmless."""
    files, seen, folders = [], set(), set()
    for info in archive.infolist():

        if "\\" in info.orig_filename or "\0" in info.orig_filename:
            raise FetchError("path", f"The archive holds the name {info.orig_filename!r}; refused.")
        pieces = safe_name(info.filename[:-1] if info.is_dir() else info.filename)
        kind = stat.S_IFMT(info.external_attr >> 16)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise FetchError("path", f"The archive holds a link ({info.filename!r}); refused.")
        key = "/".join(pieces).casefold()
        folders.update("/".join(pieces[:n]).casefold() for n in range(1, len(pieces)))
        if info.is_dir():
            folders.add(key)
            continue
        if key in seen:
            raise FetchError("path", f"The archive holds {info.filename!r} twice; refused.")
        seen.add(key)
        files.append(info)
    if seen & folders:
        raise FetchError("path", "The archive holds a name as file and as folder; refused.")
    return files


def unpack_zip(
    part_id: str, folder: Path, dest: Path, parts: dict | None = None, hooks: Hooks | None = None
) -> list[Path]:
    """Unpack the checked archives of a part into `dest`. Nothing is written unless every
    entry of an archive is harmless and there is room for all of it."""
    specs, hooks = _part(part_id, parts)["files"], hooks or Hooks()
    _private(folder)
    written = []
    for spec in specs:
        source = Path(folder).joinpath(*safe_name(spec["name"]))
        if not source.is_file():
            raise FetchError("missing", f"{spec['name']} is not there.")
        try:

            with _held(source) as f:
                _check_open(f, source, spec)
                f.seek(0)
                if spec["name"].endswith(".tar.gz"):
                    written += _extract_tar(f, part_id, Path(dest), hooks)
                    continue
                with zipfile.ZipFile(f) as archive:
                    written += _extract(archive, part_id, Path(dest), hooks)
        except (zipfile.BadZipFile, tarfile.TarError, EOFError, zlib.error) as e:
            raise FetchError("hash", f"{spec['name']} is damaged: {e}.") from None
        except OSError as e:
            raise FetchError("disk", f"Unpacking failed: {e.strerror or e}.") from None
    return written


def _extract_tar(f, part_id: str, dest: Path, hooks: Hooks) -> list[Path]:
    """The same for an archive that only tells what it holds as it is read: once to look at every
    entry, and once to write."""
    files, seen, folders = {}, set(), set()
    with tarfile.open(fileobj=f, mode="r:gz") as archive:
        for info in archive:
            if "\\" in info.name or not (info.isreg() or info.isdir()):
                raise FetchError(
                    "path", f"The archive holds {info.name!r}, no plain file; refused."
                )
            pieces = safe_name(info.name)
            key = "/".join(pieces).casefold()
            folders.update("/".join(pieces[:n]).casefold() for n in range(1, len(pieces)))
            if info.isdir():
                folders.add(key)
            elif key in seen:
                raise FetchError("path", f"The archive holds {info.name!r} twice; refused.")
            else:
                seen.add(key)
                files[info.name] = info.size
    if seen & folders:
        raise FetchError("path", "The archive holds a name as file and as folder; refused.")
    total, done, written = sum(files.values()), 0, []
    check_space(dest, total, hooks.usage)
    _private(dest)
    f.seek(0)
    with tarfile.open(fileobj=f, mode="r:gz") as archive:
        for info in archive:
            if info.isdir():
                continue
            target = _inside(dest, info.name)
            half = target.with_name(target.name + ".unpacking")
            half.unlink(missing_ok=True)
            with archive.extractfile(info) as src, open(half, "xb") as out:
                shutil.copyfileobj(src, out, CHUNK)
            os.replace(half, target)
            written.append(target)
            done += info.size
            hooks.progress(Progress(part_id, info.name, done, total, "unpack"))
            if hooks.cancel():
                raise FetchError("cancelled", "Stopped.")
    return written


def _extract(archive: zipfile.ZipFile, part_id: str, dest: Path, hooks: Hooks) -> list[Path]:
    files = _entries(archive)
    total, done, written = sum(i.file_size for i in files), 0, []
    check_space(dest, total, hooks.usage)
    _private(dest)
    for info in files:
        target = _inside(dest, info.filename)
        half = target.with_name(target.name + ".unpacking")
        half.unlink(missing_ok=True)
        with archive.open(info) as src, open(half, "xb") as out:
            shutil.copyfileobj(src, out, CHUNK)
        os.replace(half, target)
        written.append(target)
        done += info.file_size
        hooks.progress(Progress(part_id, info.filename, done, total, "unpack"))
    return written
