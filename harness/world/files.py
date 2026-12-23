"""Reading and writing the few files of the model's that the harness looks at: the model's
always-loaded file and the copies of the model's journal entries.

With the model's machine (world "vm") those files are on its disk, and the harness
reaches them through the same shell channel as everything else (`ShellFiles`),
so there is no folder shared between the model's machine and the host. In a
memory-only life (world "none", and the trial lives) they are a plain folder on
the host (`FolderFiles`), which only the harness writes to.

Paths are always written the way the model sees them, for example
`/memory/always-loaded.md`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shlex
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional, Protocol

from .shell import MachineUnreachable, Shell, ShellResult

MAX_READ_BYTES = 1_000_000



MAX_FILE_BYTES = 16_000_000
MAX_LIST_BYTES = 1_000_000
TIMEOUT = 30.0


READ_SECONDS = 10


_KERNEL_FS = ("proc|sysfs|debugfs|tracefs|securityfs|configfs|pstore|efivarfs|bpf_fs|bpf|"
              "cgroupfs|cgroup2fs|fusectl|fuse|fuseblk|devtmpfs|devpts|mqueue|hugetlbfs|"
              "binfmt_misc|autofs|rpc_pipefs|nsfs|selinux")



WRITE_CHUNK = 6_000
_CHECKED_COMMAND_LIMIT = 7_800


class FilesUnavailable(Exception):
    """The model's machine could not be reached, so nothing is known about the file."""


class FilesUnreadable(FilesUnavailable):
    """The machine answered, but what is at the path is not an ordinary file (or
    folder) the harness reads: a link leading outside the model's folder or to something
    that is not a file, a pipe, a device, a folder where a file should be, a file
    past MAX_FILE_BYTES, a folder too large to list. Nothing of it is read; to the
    loop it is a file that could not be read."""


class FilesError(Exception):
    """The machine answered, but the file could not be written."""


class FileChanged(FilesError):
    """The edit was refused because its original contents no longer match."""


class UnverifiedSource(FilesError):
    """The original could not be verified, so the replacement was not attempted."""


class WriteUnconfirmed(FilesUnavailable):
    """The final replacement may have happened without an acknowledgement."""


@dataclass(frozen=True)
class FileHead:
    """The start of a file, with the size and hash of all of it."""

    text: str
    size: int
    digest: str
    whole: bool
    chars: int = 0


@dataclass(frozen=True)
class FileInfo:
    name: str
    mtime: float
    size: int


class Files(Protocol):
    def read(self, path: str) -> Optional[str]:
        """The file's text (at most MAX_READ_BYTES of it), or None when there
        is no ordinary, readable file at that path inside the model's folder."""
        ...

    def head(self, path: str, max_bytes: int) -> Optional[FileHead]:
        """The first `max_bytes` of the file, its size and its hash; None as read()."""
        ...

    def write(self, path: str, text: str) -> None:
        """Replace the file in one step, making its folder if needed."""
        ...

    def listing(self, directory: str, suffix: str = "") -> list[FileInfo]:
        """The ordinary files directly in a folder. Empty if there is no such folder."""
        ...

    def swap_empty_folder(self, old: str, new: str) -> None:
        """Before a life begins: `old` removed if it is an empty folder (not a link; a folder
        with anything in it stays), and `new` made (with its parents), inside the model's folder."""
        ...


def read_complete(files: Files, path: str) -> str | None:
    """A snapshot for editing or versioning. A prefix alone cannot serve either purpose."""
    head = files.head(path, MAX_READ_BYTES)
    if head is None:
        return None
    if not head.whole:
        raise FilesUnreadable(f"{path} exceeds the {MAX_READ_BYTES:,} byte read limit")
    return head.text


def write_copy(files: Files, path: str, text: str) -> None:
    """Request a separate unconfirmed outcome for a journal copy over the bridge."""
    write = files.write
    if getattr(write, "__func__", None) is ShellFiles.write:
        write(path, text, journal=True)
    else:
        write(path, text)


def write_if_unchanged(files: Files, path: str, text: str, original: str) -> None:
    """Compare the source at replacement. A missing note reads as empty.

    The two storage implementations can check after writing their temporary file.
    For other writers the last check possible here is just before calling write.
    """
    write = files.write
    if getattr(write, "__func__", None) in (FolderFiles.write, ShellFiles.write):
        write(path, text, original=original)
    else:
        _check_original(files, path, original)
        write(path, text)


def _check_original(files: Files, path: str, original: str) -> None:
    try:
        current = read_complete(files, path) or ""
    except FilesUnavailable as e:
        raise UnverifiedSource(path) from e
    if current != original:
        raise FileChanged(path)


def _decode(data: bytes) -> str:
    return data[:MAX_READ_BYTES].decode("utf-8", errors="replace")


class _FilePrefix(str):
    """Keep the original byte count with a capped host read, even if the path changes."""

    size: int


def _head_of(text: Optional[str], max_bytes: int) -> Optional[FileHead]:
    """A FileHead made from a file already read (as far as MAX_READ_BYTES)."""
    if text is None:
        return None
    data = text.encode("utf-8")
    prefix = data[:max_bytes].decode("utf-8", errors="replace")
    if isinstance(text, _FilePrefix):
        return FileHead(prefix, text.size, "", False)
    return FileHead(
        prefix, len(data), hashlib.sha256(data).hexdigest(), len(data) <= max_bytes, len(text)
    )


class FolderFiles:
    """The model's files as a plain folder on the host, for a memory-only life:
    `/memory/x` is `root/memory/x`.

    A path that leaves the folder through a link is treated as not there, so a
    link the model makes can never bring a file from outside into what the model is shown."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _inside(self, path: str) -> Optional[Path]:
        local = self.root / PurePosixPath(path).relative_to("/")
        real, root = Path(os.path.realpath(local)), Path(os.path.realpath(self.root))
        return real if real == root or root in real.parents else None

    def read(self, path: str) -> Optional[str]:
        """None only when the file is really not there. A file that is there but
        cannot be read just now (held by another program, as a virus scanner
        may) is FilesUnavailable: never taken for an empty file."""
        local = self._inside(path)
        if local is None or not local.is_file():
            return None
        try:
            with open(local, "rb") as f:
                before = os.fstat(f.fileno())
                data = f.read(MAX_READ_BYTES)
                after = os.fstat(f.fileno())
            if (
                before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or len(data) != min(before.st_size, MAX_READ_BYTES)
            ):
                raise FilesUnavailable(f"{path} changed during the read")
            if before.st_size > MAX_READ_BYTES:
                prefix = _FilePrefix(_decode(data))
                prefix.size = before.st_size
                return prefix
            return _decode(data)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise FilesUnavailable(f"{path} could not be read: {e}") from e

    def head(self, path: str, max_bytes: int) -> Optional[FileHead]:
        """Preserve read failures and never report a capped host read as the whole file."""
        return _head_of(self.read(path), max_bytes)

    def write(self, path: str, text: str, *, original: str | None = None) -> None:
        local = self._inside(path)
        if local is None:
            raise FilesError(f"{path} leads outside the model's folder")
        tmp = local.with_name(local.name + ".tmp" if original is None else _stage_name())
        try:
            local.parent.mkdir(parents=True, exist_ok=True)
            if original is None:
                tmp.unlink(missing_ok=True)

            with open(tmp, "xb") as f:
                f.write(text.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            if original is not None:
                _check_original(self, path, original)
            os.replace(tmp, local)
        except OSError as e:
            raise FilesError(f"{path}: {e}") from e

    def listing(self, directory: str, suffix: str = "") -> list[FileInfo]:
        local = self._inside(directory)
        if local is None or not local.is_dir():
            return []
        out = []
        try:
            for entry in os.scandir(local):
                if entry.name.endswith(suffix) and entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    out.append(FileInfo(entry.name, stat.st_mtime, stat.st_size))
        except FileNotFoundError:
            return []
        except OSError as e:
            raise FilesUnavailable(f"{directory} could not be listed: {e}") from e
        return sorted(out, key=lambda f: f.name)

    def swap_empty_folder(self, old: str, new: str) -> None:
        made = self._inside(new)
        if made is None:
            raise FilesError(f"{new} leads outside the model's folder")
        local = self.root / PurePosixPath(old).relative_to("/")
        try:
            if local.is_dir() and not local.is_symlink() and self._inside(old) is not None:
                try:
                    local.rmdir()
                except OSError:
                    pass
            made.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise FilesError(f"{new}: {e}") from e





_OK = "harness-files-ok"
_CHANGED = "harness-files-changed"
_UNVERIFIED = "harness-files-unverified"
_FAILED = "harness-files-failed"
_MISSING = "harness-files-none"
_ODD = "harness-files-odd"
_END = "harness-files-end"







_EXCHANGE_NOTE = """
import ctypes, fcntl, hashlib, os, signal, stat, sys

dest, stage, source, edit, limit = sys.argv[1:]
directory, name = os.path.split(os.fsencode(dest))
flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
parent = os.open(directory, flags)
private = os.open(stage, flags, dir_fd=parent)
part = b"part"
signal.signal(signal.SIGIO, signal.SIG_IGN)
exchange = ctypes.CDLL(None).renameat2
RENAME_EXCHANGE = 2

def pin(at, path):
    ref = os.open(path, os.O_PATH | os.O_NOFOLLOW, dir_fd=at)
    if not stat.S_ISREG(os.fstat(ref).st_mode):
        sys.exit(3)
    fd = os.open("/proc/self/fd/%d" % ref, os.O_RDONLY | os.O_NONBLOCK)
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_RDLCK)
    return fd

def matches(fd, at, path, digest):
    info = os.fstat(fd)
    if info.st_size > int(limit):
        return False
    data = os.pread(fd, info.st_size + 1, 0)
    return (len(data) == info.st_size and hashlib.sha256(data).hexdigest() == digest
            and fcntl.fcntl(fd, fcntl.F_GETLEASE) == fcntl.F_RDLCK
            and os.path.samestat(info, os.stat(path, dir_fd=at, follow_symlinks=False)))

def swap():
    return exchange(private, part, parent, name, RENAME_EXCHANGE) == 0

try:
    old = pin(parent, name)
    new = pin(private, part)
    if (os.fstat(new).st_nlink != 1 or not matches(new, private, part, edit)
            or not matches(old, parent, name, source)):
        sys.exit(3)
except OSError:
    sys.exit(3)
if not swap():
    sys.exit(3)
if not matches(new, parent, name, edit):
    sys.exit(2)
if not matches(old, private, part, source):
    if matches(new, parent, name, edit):
        swap()
    sys.exit(2)
os.unlink(part, dir_fd=private)
"""


def _stage_name() -> str:
    """A checked edit must never clear or reuse a name the source may point to."""
    return f".{secrets.token_hex(12)}.tmp"


def _lines(output: str) -> list[str]:
    return [line.rstrip("\r") for line in output.split("\n")]


def _tail(output: str) -> str:
    """The last 300 characters of what the model's machine printed, for an error's text (the
    host log, ALERT.txt, the owner's commands): in quotation marks, every character outside
    printable ASCII escaped (as post.said_output), so nothing of it can break a line, act on
    a terminal, or begin a line that passes for one of the harness's own."""
    text = output.strip()
    return json.dumps(text[-300:], ensure_ascii=True).replace("\x7f", "\\u007f") if text \
        else "no output"


class ShellFiles:
    """The model's files on the model's own machine, reached by running small commands there.
    Contents travel as base64, so nothing in a file can be read as a command
    and no byte is changed on the way. The commands are the harness's own (`login=False`):
    with the harness's own account on the model's machine (Settings.vm_harness_user) they log
    in as it and act as the model's account through sudo, in a bash that reads no startup
    file, so nothing the model puts in its startup files can print into, or change, what the
    harness reads (they act on the model's own files, as the model's account: what they read
    is what that account's files hold); without it (a life begun before) the model's login
    shell reads its ~/.bashrc first. An answer that does not read as expected is
    FilesUnavailable, never a crash.

    `root` is put in front of every path: empty on the model's machine, where the model's
    paths are the real ones; a folder in tests. A file whose real place is
    outside `root` is treated as not there."""

    def __init__(self, shell: Shell, root: str = "", timeout: float = TIMEOUT):
        self.shell = shell
        self.root = root.rstrip("/")
        self.timeout = timeout


        self._looked: dict[tuple, object] = {}


        self.rider = None

    def _where(self, path: str) -> str:
        return shlex.quote(self.root + path)

    def _run(self, command: str, ride=None) -> ShellResult:
        """Run one of the harness's own commands. A machine that cannot be reached
        (a reboot of the model's, a broken ssh connection) is FilesUnavailable, which the
        loop waits out and tells the model of; never an error that ends the harness.
        `ride` (look_both): the rider may send a due round of the owner's record in
        the same login; the answer is the same as without it."""
        try:
            if ride is not None and self.rider is not None:
                return self.rider.run(self.shell, command, self.timeout, ride)
            return self.shell.run(command, self.timeout, login=False)
        except MachineUnreachable as e:
            raise FilesUnavailable(str(e)) from e

    def hold_disk(self, look=lambda: None):
        """The machine's file system held still for a copy of its disk (disk_hold.DiskHold). Where
        that cannot be done (`held` False), what was written so far is at least on the disk.
        `look()` is asked while the machine is waited for, and may raise."""
        from .disk_hold import DiskHold

        hold = DiskHold(self.shell, look)
        if not hold.held:
            hold.end()
            self._answer(f"sync && printf '%s\n' {_OK} {_END}")
        return hold

    def _answer(self, command: str) -> tuple[str, str]:
        """Run a command that answers between a marker line and the end line.
        Returns the first marker and everything between it and the end line."""
        return self._answers(command, 1)[0]

    def _answers(self, command: str, n: int, ride=None) -> list[tuple[str, str]]:
        """Run a command made of `n` parts, each answering between a marker line and the
        end line, in order: each part's marker and what is between it and its end line.
        Any part that does not answer so makes all of it FilesUnavailable."""
        result = self._run(command, ride)
        lines = _lines(result.output)
        if result.timed_out or result.exit_code != 0:
            raise FilesUnavailable(f"exit code {result.exit_code}: {_tail(result.output)}")
        out, at = [], 0
        for _ in range(n):
            start = next((k for k in range(at, len(lines))
                          if lines[k] in (_OK, _MISSING, _ODD)), None)


            if start is None or _END not in lines[start:] \
                    or (n > 1 and _END in lines[at:start]):
                raise FilesUnavailable(f"exit code {result.exit_code}: {_tail(result.output)}")
            end = lines.index(_END, start)
            out.append((lines[start], "\n".join(lines[start + 1:end])))
            at = end + 1
        return out

    def _found(self, path: str, then: str) -> Optional[str]:
        return self._found_answer(path, *self._answer(self._found_command(path, then)))

    def _found_answer(self, path: str, kind: str, body: str) -> Optional[str]:
        if kind == _ODD:
            raise FilesUnreadable(f"{path} is not an ordinary file of at most "
                                  f"{MAX_FILE_BYTES:,} bytes inside the model's folder")
        return None if kind == _MISSING else body

    def _found_command(self, path: str, then: str) -> str:
        """Run `then` on the real file (as "$1") if it is an ordinary, readable
        file inside root of at most MAX_FILE_BYTES; its answer. None when nothing
        at all is at the path; FilesUnreadable when something else is there (a link
        leading outside root or to what is not a file, a pipe, a device, a folder,
        a file too large, a file of the kernel's own file systems such as /proc,
        whose size says nothing and whose reading may never end). Type, file
        system and size are checked there, before anything is read; the reading
        itself is given READ_SECONDS, and one that takes longer (a file swapped
        for a pipe after the check, say) is "could not be read" too, never a
        machine that does not answer."""
        base = shlex.quote(self.root or "/")
        p = self._where(path)
        return (
            f"base=$(realpath -e -- {base}) && base=${{base%/}} && "
            f"if [ ! -e {p} ] && [ ! -L {p} ]; then echo {_MISSING}; "
            f"elif real=$(realpath -e -- {p} 2>/dev/null) "
            f"&& case $real in \"$base\"/*) true;; *) false;; esac "
            f"&& [ -f \"$real\" ] && [ -r \"$real\" ] "
            f"&& fs=$(stat -f -c %T -- \"$real\" 2>/dev/null || echo unknown) "
            f"&& case $fs in {_KERNEL_FS}) false;; *) true;; esac "
            f"&& size=$(stat -c %s -- \"$real\") && [ \"$size\" -le {MAX_FILE_BYTES} ] "
            f"&& out=$(timeout -s KILL {READ_SECONDS} sh -c {shlex.quote(then)} sh \"$real\"); "
            f"then echo {_OK}; printf '%s\\n' \"$out\"; "
            f"else echo {_ODD}; fi; echo {_END}")

    def read(self, path: str) -> Optional[str]:
        body = self._found(path, f"head -c {MAX_READ_BYTES} -- \"$1\" | base64 -w 0; echo")
        if body is None:
            return None
        try:
            return _decode(base64.b64decode(body.strip(), validate=True))
        except ValueError as e:
            raise FilesUnavailable(f"the file did not come back whole: {e}") from e

    def head(self, path: str, max_bytes: int) -> Optional[FileHead]:
        """Only the first `max_bytes` travel; the size and hash are worked out on
        the model's machine."""
        looked = self._take(("head", path, int(max_bytes)))
        if looked is not _NOT_LOOKED:
            return looked
        return self._head_answer(path, max_bytes,
                                 self._found(path, self._head_then(max_bytes)))

    @staticmethod
    def _head_then(max_bytes: int) -> str:
        return (f"wc -c < \"$1\"; wc -m < \"$1\"; sha256sum < \"$1\"; "
                f"head -c {int(max_bytes)} -- \"$1\" | base64 -w 0; echo")

    @staticmethod
    def _head_answer(path: str, max_bytes: int, body: Optional[str]) -> Optional[FileHead]:
        if body is None:
            return None
        try:
            size, chars, digest, encoded = (body.split("\n") + ["", "", ""])[:4]
            data = base64.b64decode(encoded.strip(), validate=True)
            size_n, chars_n, digest = int(size.strip()), int(chars.strip()), digest.split()[0]
        except (ValueError, IndexError) as e:
            raise FilesUnavailable(f"the file did not come back whole: {e}") from e
        if len(digest) != 64 or len(data) != min(size_n, max_bytes):
            raise FilesUnavailable("the file did not come back whole")
        if size_n <= max_bytes and hashlib.sha256(data).hexdigest() != digest:
            raise FilesUnavailable("the file did not come back whole")
        return FileHead(data.decode("utf-8", errors="replace"), size_n, digest,
                        size_n <= max_bytes, chars_n)

    def _publish_command(self, path: str, original: str, stage: str, text: str) -> str:
        """Check the source across the bounded hash read, then publish the edit."""
        p = self._where(path)
        digest = hashlib.sha256(original.encode("utf-8")).hexdigest()


        version = "stat -Lc %d:%i:%s:%y:%z --"
        check = self._found_command(
            path,
            f'v=$({version} "$1") && hash=$(sha256sum < "$1") && '
            f'if [ "${{hash%% *}}" = {digest} ]; then echo "$v"; else echo changed; fi',
        )
        changed = shlex.quote(f"{_OK}\nchanged\n{_END}")
        missing = shlex.quote(f"{_MISSING}\n{_END}")
        refuse = f"echo {_UNVERIFIED}; exit 1"
        create = ""
        if original:
            changed += "|" + missing
        else:


            create = (
                f"{missing}) part={self._where(stage + '/part')} && dest={p} && "
                '[ ! -L "${part%/*}" ] && [ -f "$part" ] && [ ! -L "$part" ] && '
                f'ln -T -- "$part" "$dest" || {{ {refuse}; }}; '
                '[ ! -L "${part%/*}" ] && [ ! -L "$part" ] && '
                '[ "$part" -ef "$dest" ] && rm -- "$part" || :;; '
            )

        mismatch = _UNVERIFIED if "\ufffd" in original else _CHANGED
        private = shlex.quote(PurePosixPath(stage).name)
        edit = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return (
            f'answer=$({check}) && case "$answer" in {create}'
            f"{changed}) echo {mismatch}; exit 1;; "
            f'{_OK}*) now=$({version} {p}) && [ -n "$now" ] || {{ {refuse}; }}; '
            f'[ "$answer" = "{_OK}\n$now\n{_END}" ] || {{ echo {_CHANGED}; exit 1; }}; '
            f"timeout -s KILL {READ_SECONDS} /usr/bin/python3 -I -S -c "
            f"{shlex.quote(_EXCHANGE_NOTE)} {p} {private} {digest} {edit} {MAX_READ_BYTES} "
            f"|| {{ [ $? = 3 ] && {{ {refuse}; }}; exit 2; }};; *) {refuse};; esac"
        )

    def write(
        self, path: str, text: str, *, original: str | None = None, journal: bool = False
    ) -> None:
        """Sent in pieces into a file beside it, which then replaces it."""
        self._looked = {}
        p = self._where(path)
        if original is None:
            tmp = self._where(path + ".tmp")
        else:
            stage = str(PurePosixPath(path).with_name(_stage_name()))
            private = self._where(stage)
            tmp = self._where(stage + "/part")
        folder = shlex.quote(str(PurePosixPath(self.root + path).parent))
        base = shlex.quote(self.root or "/")




        inside = (
            f"base=$(realpath -e -- {base}) && base=${{base%/}} && real=$(realpath -m -- {folder}) "
            f'&& {{ case $real/ in "$base"/*) true;; *) echo \'leads outside '
            f"the folder'; false;; esac; }}"
        )
        data = base64.b64encode(text.encode("utf-8")).decode("ascii")
        chunks = [data[n : n + WRITE_CHUNK] for n in range(0, len(data), WRITE_CHUNK)] or [""]
        for n, chunk in enumerate(chunks):
            steps = [inside, f"mkdir -p -- {folder}"] if n == 0 else []
            send = f"printf %s {shlex.quote(chunk)} | base64 -d"
            if original is None:
                if n == 0:
                    steps.append(f"rm -f -- {tmp}")
                steps.append(f"{send} {'>' if n == 0 else '>>'} {tmp}")
            elif n == 0:


                steps.append(f"mkdir -m 700 -- {private}")
                steps.append(f"[ ! -e {tmp} ] && [ ! -L {tmp} ] && (set -C && {send} > {tmp})")
            else:
                steps.append(
                    f"[ -d {private} ] && [ ! -L {private} ] && "
                    f"[ -f {tmp} ] && [ ! -L {tmp} ] && [ ! {tmp} -ef {p} ] && "
                    f'[ "$(stat -c %h -- {tmp})" = 1 ] && {send} >> {tmp}'
                )
            final = n == len(chunks) - 1
            if final:
                if original is None:
                    steps.append(f"mv -f -T -- {tmp} {p}")
                else:
                    publish = self._publish_command(path, original, stage, text)


                    if len(" && ".join(steps)) + len(publish) > _CHECKED_COMMAND_LIMIT:
                        self._write_chunk(path, " && ".join(steps), False, False)
                        steps = []
                    steps.append(publish)

                    steps.append(f"{{ rmdir -- {private} || :; }}")
            command = " && ".join(steps)
            self._write_chunk(path, command, final and original is not None, final and journal)

    def _write_chunk(
        self, path: str, command: str, checked_final: bool, journal_final: bool
    ) -> None:
        """Only the last chunk can publish a file. Its failure needs a marker too."""
        if journal_final:
            command = f"if {command}; then :; else echo {_FAILED}; exit 1; fi"
        result = self._run(
            f"if {command}; then echo {_OK}; else echo {_FAILED}; exit 1; fi"
            if checked_final
            else f"{command} && echo {_OK}"
        )
        if result.timed_out or result.exit_code in (None, 255):
            raise FilesUnavailable(_tail(result.output))
        lines = _lines(result.output)
        if journal_final:
            self._confirm_copy(path, result, lines)
            return
        if result.exit_code == 0 and _OK in lines:
            return
        if checked_final:
            if result.exit_code == 1 and _CHANGED in lines:
                raise FileChanged(path)
            if result.exit_code == 1 and _UNVERIFIED in lines:
                raise UnverifiedSource(path)
            if result.exit_code != 1 or _FAILED not in lines:
                raise WriteUnconfirmed(_tail(result.output))
        raise FilesError(f"{path}: {_tail(result.output)}")

    @staticmethod
    def _confirm_copy(path: str, result: ShellResult, lines: list[str]) -> None:
        if result.dropped_bytes or result.held_open:
            raise WriteUnconfirmed(f"{path}: incomplete output")
        if result.exit_code == 0 and _OK in lines and _FAILED not in lines:
            return
        if result.exit_code == 1 and _FAILED in lines and _OK not in lines:
            raise FilesError(f"{path}: {_tail(result.output)}")
        raise WriteUnconfirmed(f"{path}: {_tail(result.output)}")

    def swap_empty_folder(self, old: str, new: str) -> None:
        """One command: `rmdir` takes `old` away only when it is an empty folder and not a
        link (anything else there stays as it is); `new` is made only once its place,
        links followed, is checked to be inside root."""
        self._looked = {}
        o = self._where(old)
        n = shlex.quote(self.root + new)
        base = shlex.quote(self.root or "/")
        inside = (f"base=$(realpath -e -- {base}) && base=${{base%/}} && real=$(realpath -m -- {n}) "
                  f"&& {{ case $real/ in \"$base\"/*) true;; *) echo 'leads outside "
                  f"the folder'; false;; esac; }}")
        steps = [inside, f"{{ if [ -d {o} ] && [ ! -L {o} ]; then rmdir -- {o} 2>/dev/null "
                         f"|| true; fi; }}", f"mkdir -p -- {n}"]
        result = self._run(" && ".join(steps) + f" && echo {_OK}")
        if result.timed_out or result.exit_code in (None, 255):
            raise FilesUnavailable(_tail(result.output))
        if result.exit_code != 0 or _OK not in _lines(result.output):
            raise FilesError(f"{new}: {_tail(result.output)}")

    def listing(self, directory: str, suffix: str = "") -> list[FileInfo]:
        looked = self._take(("listing", directory, suffix))
        if looked is not _NOT_LOOKED:
            return looked
        return self._listing_answer(directory,
                                    *self._answer(self._listing_command(directory, suffix)))

    def _listing_command(self, directory: str, suffix: str) -> str:
        d = self._where(directory)
        base = shlex.quote(self.root or "/")





        return (
            f"base=$(realpath -e -- {base}) && base=${{base%/}} && "
            f"if [ ! -e {d} ] && [ ! -L {d} ]; then echo {_OK}; echo; "
            f"elif [ -d {d} ] && [ ! -L {d} ] && real=$(realpath -e -- {d} 2>/dev/null) "
            f'&& case $real/ in "$base"/*) true;; *) false;; esac '


            f"&& out=$(set -o pipefail; find {d} -maxdepth 1 -type f "
            f"-name {shlex.quote('*' + suffix)} -printf '%T@ %s %f\\0' 2>/dev/null "
            f"| head -c {MAX_LIST_BYTES + 1} | base64 -w 0); "
            f"then echo {_OK}; printf '%s\\n' \"$out\"; "
            f"else echo {_ODD}; fi; echo {_END}"
        )

    @staticmethod
    def _listing_answer(directory: str, kind: str, body: str) -> list[FileInfo]:
        if kind == _ODD:
            raise FilesUnreadable(f"{directory} could not be listed inside the model's folder")
        try:
            records = base64.b64decode(body.strip(), validate=True)
        except ValueError as e:
            raise FilesUnavailable(f"the listing did not come back whole: {e}") from e
        if len(records) > MAX_LIST_BYTES:
            raise FilesUnreadable(f"{directory} holds too many files to list")
        out = []
        for record in records.split(b"\0"):
            if record:
                try:
                    mtime, size, name = record.split(b" ", 2)
                    out.append(FileInfo(name.decode("utf-8", errors="replace"),
                                        float(mtime), int(size)))
                except ValueError as e:
                    raise FilesUnavailable(f"the listing did not read as expected: "
                                           f"{_tail(record.decode('utf-8', 'replace'))}") from e
        return sorted(out, key=lambda f: f.name)



    def look_both(self, path: str, max_bytes: int, directory: str, suffix: str = "",
                  ride=None) -> None:
        """head(path, max_bytes) and listing(directory, suffix), worked out in one command on
        the model's machine (one ssh login instead of two), each kept for the one call of it that
        follows (`_take`), with the same answer, or the same FilesUnreadable, it would have
        given alone. A machine that does not answer is FilesUnavailable here, as either
        call alone would have been. `ride`: see `_run`."""
        (k1, b1), (k2, b2) = self._answers(
            "{ " + self._found_command(path, self._head_then(max_bytes)) + "; }; { "
            + self._listing_command(directory, suffix) + "; }", 2, ride)
        looked: dict[tuple, object] = {}
        for key, work in ((("head", path, int(max_bytes)),
                           lambda: self._head_answer(path, max_bytes,
                                                     self._found_answer(path, k1, b1))),
                          (("listing", directory, suffix),
                           lambda: self._listing_answer(directory, k2, b2))):
            try:
                looked[key] = work()
            except FilesUnavailable as e:
                looked[key] = e
        self._looked = looked

    def forget_look(self) -> None:
        """Whatever `look_both` kept and was not taken is dropped (the end of a step)."""
        self._looked = {}

    def _take(self, key: tuple):
        found = self._looked.pop(key, _NOT_LOOKED)
        if isinstance(found, Exception):
            raise found
        return found


_NOT_LOOKED = object()
