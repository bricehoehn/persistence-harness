"""The application's one downloader: the parts named in parts.json, checked before use.

Nothing is loaded without a call that names the part. A file gets its final name only after
its size and hash (or, for the one part whose maker replaces it, Microsoft's signature) are
right. Unfinished files are "<name>.part" and go on where they stopped. Nothing here runs a
file, and only checked archives are unpacked. No setup code is needed by a run or a stop.

    fetch_part("llama-cpu", folder)      the files of one part, checked
    needed_bytes(ids, folder)            what is still to be loaded, for the space check
    verified("7zip", folder)             check again, right before a file is used
    unpack_zip("llama-cpu", folder, to)  checked archive to a folder
    adopt("model-q4", name, have, folder) take a file the user already has, if it is the same
"""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import json
import os
import shutil
import stat
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

import httpx

PARTS = Path(__file__).with_name("parts.json")

USER_AGENT = "PersistenceHarness/0.1 (application setup)"
CHUNK = 1 << 20
MARGIN = 512 * CHUNK
UNPINNED_LIMIT = 100 * CHUNK
TRIES_WITHOUT_PROGRESS = 4
REDIRECTS = 8


class Progress(NamedTuple):
    part: str
    file: str
    done: int
    total: int | None
    stage: str


class FetchError(Exception):
    """A plain reason. `kind` is one of: unknown-part, space, network, gone, redirect, size,
    hash, signature, path, busy, other-file, disk, cancelled."""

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
    target.parent.mkdir(parents=True, exist_ok=True)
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


def _check(path: Path, spec: dict, tick: Callable[[int], None] = _unwatched) -> None:
    """Raise unless the file at `path` is the file `spec` names."""
    if spec.get("signer"):
        from app import system

        signed = system.signature(path)
        if not signed.ok or signed.signer != spec["signer"]:
            raise FetchError(
                "signature",
                f"{spec['name']} does not carry a valid signature "
                f"of {spec['signer']}: {signed.reason}",
            )
        return
    kind, want = _pin(spec)
    if kind is None or not spec.get("size"):
        raise FetchError(
            "hash",
            f"{spec['name']} has no confirmed hash and size in the list "
            f"of parts, so it is not used.",
        )
    if path.stat().st_size != spec["size"]:
        raise FetchError(
            "size",
            f"{spec['name']} has {path.stat().st_size} bytes, not the expected {spec['size']}.",
        )
    with open(path, "rb") as f:
        if _digest(f, kind, tick) != want:
            raise FetchError(
                "hash", f"{spec['name']} is not the maker's file: its {kind} does not match."
            )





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
    if final.is_file():
        return 0
    size = spec.get("size") or UNPINNED_LIMIT
    part = final.with_name(final.name + ".part")
    have = part.stat().st_size if spec.get("size") and part.is_file() else 0
    return max(size - have, 0)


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


@dataclass
class Hooks:
    """What a caller may watch or decide while files are loaded or unpacked."""

    progress: Callable[[Progress], None] = _quiet
    cancel: Callable[[], bool] = _never
    usage: Callable = shutil.disk_usage
    sleep: Callable[[float], None] = time.sleep
    local_http: bool = False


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
        for block in r.iter_raw(CHUNK):
            have += len(block)
            if have > limit:
                break
            f.write(block)
            tick(have)
    if have > limit:
        part.unlink()
        raise FetchError("size", "The server sends more than the expected size; stopped.")
    return have


def _stream(ask, part: Path, size: int | None, tick) -> None:
    """Bring `part` to the whole file, going on from what it holds when the server can."""
    have = part.stat().st_size if part.is_file() else 0
    if size is None or have > size:
        have = 0
        part.unlink(missing_ok=True)
    if have == size:
        return
    with ask(have) as r:
        start = _start_at(r, part, have, size)
        have = _write(r, part, start, size or UNPINNED_LIMIT, tick)
        length = r.headers.get("content-length")
        if (size is not None and have < size) or (
            size is None and length is not None and have < int(length)
        ):
            raise _Again("the connection ended before the file was complete")


def _size(path: Path) -> int:
    return path.stat().st_size if path.is_file() else 0


def _download(client, spec: dict, part: Path, tick, hooks: Hooks) -> None:
    """Fill `part` and check it, over broken connections and further addresses."""
    urls, at, stalls, wrong = list(spec["urls"]), 0, 0, 0
    while True:
        url, before = urls[at % len(urls)], _size(part)
        try:
            ask = partial(_answer, client, url, local_http=hooks.local_http)
            _stream(ask, part, spec.get("size"), tick("download"))
            _check(part, spec, tick("check"))
            return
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


def _fetch_file(client, part_id: str, spec: dict, folder: Path, hooks: Hooks) -> Path:
    final = _inside(folder, spec["name"])
    size = spec.get("size")

    def tick(stage):
        def inner(done):
            if hooks.cancel():
                raise FetchError(
                    "cancelled",
                    "Stopped on request. The unfinished file is kept "
                    "and the download goes on from there.",
                )
            hooks.progress(Progress(part_id, spec["name"], done, size, stage))

        return inner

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
            _download(client, spec, part, tick, hooks)
            os.replace(part, final)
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
    try:
        folder.mkdir(parents=True, exist_ok=True)

        with httpx.Client(
            follow_redirects=False,
            timeout=httpx.Timeout(60.0, connect=20.0),
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        ) as client:
            return [_fetch_file(client, part_id, spec, folder, hooks) for spec in part["files"]]
    except OSError as e:
        raise FetchError("disk", f"The file could not be written: {e.strerror or e}.") from None


def verified(part_id: str, folder: Path, parts: dict | None = None) -> list[Path]:
    """The files of a part, checked again now. Call this right before one is run or read."""
    paths = []
    for spec in _part(part_id, parts)["files"]:
        path = Path(folder).joinpath(*safe_name(spec["name"]))
        if not path.is_file():
            raise FetchError("other-file", f"{spec['name']} is not there.")
        _check(path, spec)
        paths.append(path)
    return paths


def adopt(part_id: str, name: str, source: Path, folder: Path, parts: dict | None = None) -> Path:
    """Copy a file the user already has into `folder`, only if it is exactly the listed one."""
    spec = next((s for s in _part(part_id, parts)["files"] if s["name"] == name), None)
    if spec is None:
        raise FetchError("unknown-part", f"{part_id} has no file called {name}.")
    final = _inside(Path(folder), name)
    if final.exists():
        _check(final, spec)
        return final
    check_space(folder, Path(source).stat().st_size)
    part = final.with_name(final.name + ".part")
    with _locked(final.with_name(final.name + ".lock")):
        shutil.copyfile(source, part)
        try:
            _check(part, spec)
        except FetchError:
            part.unlink()
            raise
        os.replace(part, final)
    return final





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
    written, hooks = [], hooks or Hooks()
    for spec in _part(part_id, parts)["files"]:
        source = Path(folder).joinpath(*safe_name(spec["name"]))
        if not source.is_file():
            raise FetchError("other-file", f"{spec['name']} is not there.")
        _check(source, spec)
        try:
            with zipfile.ZipFile(source) as archive:
                files = _entries(archive)
                total = sum(i.file_size for i in files)
                check_space(dest, total, hooks.usage)
                Path(dest).mkdir(parents=True, exist_ok=True)
                done = 0
                for info in files:
                    target = _inside(Path(dest), info.filename)
                    half = target.with_name(target.name + ".unpacking")
                    half.unlink(missing_ok=True)
                    with archive.open(info) as src, open(half, "xb") as out:
                        shutil.copyfileobj(src, out, CHUNK)
                    os.replace(half, target)
                    written.append(target)
                    done += info.file_size
                    hooks.progress(Progress(part_id, info.filename, done, total, "unpack"))
        except zipfile.BadZipFile as e:
            raise FetchError("hash", f"{spec['name']} is damaged: {e}.") from None
        except OSError as e:
            raise FetchError("disk", f"Unpacking failed: {e.strerror or e}.") from None
    return written
