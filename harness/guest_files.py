"""Files into the model's machine and out of it, over the ssh the harness already has.

Nothing is opened for it: every act is one command of the harness's own account there
(SshShell, as root, with an emptied environment), started from this PC, ended by a time limit of
its own there and by this PC at a stop. The command is always the same small program (GUEST); what
it is to do comes as one line of JSON on its standard input, so no name of a file is ever part of a
command line. The bytes follow on the same input, or come back on its output.

In: the bytes are gathered in STAGE, which only root of that machine can look into, piece by piece,
so a break costs only the piece under way. Whole and with the sha256 counted here, the files are
given to the model's account (no right to run them) and put in their place in one step each, never
over anything there.

Out: `fetch` reads one file with the rights of the model's account: what that account could not
read, or is no plain file, is not sent. This PC counts the bytes itself, takes no more than it
allowed, and writes them where IT decided: the machine names no place here. What the machine says is as
true as the machine, whose root the model can be; it can spoil its own files, nothing else.

A .deb is asked, on that machine, which packages it needs (`needs`): for the owner alone."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterable
from contextlib import suppress

from .world.shell import KILL_AFTER, WAIT_SLICE, _kill, start_tied

PYTHON = "/usr/bin/python3"
STAGE = "/var/cache/incoming-files"
ROOM = 2**30
BLOCK = 1024 * 1024
GROUP = 64 * BLOCK
GROUP_FILES = 500
SECONDS = 60.0
SHORT = 20.0
IDLE = 60.0
SLOWEST = 2 * BLOCK
ANSWER = 2 * BLOCK
_TOP = re.compile(r"[0-9a-f]{16}")
_NUMBER = re.compile(r"[0-9]{1,6}")
_SHORT = ("plan", "land", "drop", "beside", "forget")
_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,60}")


GUEST = r'''
import errno,hashlib,json,os,re,shutil,stat,subprocess,sys
I,O=sys.stdin.buffer,sys.stdout.buffer
A=json.loads(I.readline())
B=1<<20
X=getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0)
D=getattr(os,"O_DIRECTORY",0)
class No(Exception):pass
def say(**k):O.write(json.dumps(k).encode()+b"\n");O.flush()
def tree():return os.path.join(A["stage"],"tree")
def part(n):return os.path.join(A["stage"],"parts",str(int(n)))
def mine(p):
    if A["user"]:
        import pwd
        u=pwd.getpwnam(A["user"]);os.chown(p,u.pw_uid,u.pw_gid,follow_symlinks=False)
def become():
    if A["user"]:
        import pwd
        u=pwd.getpwnam(A["user"]);os.initgroups(u.pw_name,u.pw_gid);os.setgid(u.pw_gid);os.setuid(u.pw_uid)
def settle(d):
    if D:
        f=os.open(d,os.O_RDONLY|D)
        try:os.fsync(f)
        finally:os.close(f)
def digest(f):
    h=hashlib.sha256()
    while b:=f.read(B):h.update(b)
    return h.hexdigest()
def rest():
    if os.path.isdir(A["root"]):
        for n in os.listdir(A["root"]):
            if n not in A["keep"]:shutil.rmtree(os.path.join(A["root"],n),ignore_errors=True)
def clear():
    rest();say(ok=1)
def begin():
    rest()
    os.makedirs(A["root"],0o700,exist_ok=True)
    os.makedirs(os.path.join(A["stage"],"parts"),0o700,exist_ok=True)
    d=os.path.join(A["stage"],"parts");t=tree()
    say(free=shutil.disk_usage(A["root"]).free,have={n:os.path.getsize(os.path.join(d,n)) for n in os.listdir(d)},
        whole=[os.path.relpath(os.path.join(u,n),t).replace(os.sep,"/") for u,_,l in os.walk(t) for n in l])
def put():
    while True:
        h=json.loads(I.readline())
        if "n" not in h:return say(ok=1)
        if shutil.disk_usage(A["stage"]).free<h["len"]:raise No("full")
        f=os.fdopen(os.open(part(h["n"]),os.O_RDWR|os.O_CREAT|X,0o600),"r+b")
        with f:
            if os.fstat(f.fileno()).st_size<h["at"]:raise No("gap")
            f.truncate(h["at"]);f.seek(h["at"]);left=h["len"]
            while left:
                b=I.read(min(left,B))
                if not b:raise No("cut")
                f.write(b);left-=len(b)
            f.flush();os.fsync(f.fileno())
def needs(p):
    def run(*a):return subprocess.run(a,capture_output=True,text=True,errors="replace",timeout=30).stdout
    have=set()
    for l in run("/usr/bin/dpkg-query","-W","-f","${db:Status-Abbrev}|${Package}|${Provides}\n").splitlines():
        s,_,r=l.partition("|")
        if s.startswith("ii"):have.update(re.findall(r"(?:^|[|,])\s*([a-z0-9][a-z0-9+.-]+)",r))
    if not have:return []
    out=[]
    for k in ("Pre-Depends","Depends"):
        for g in run("/usr/bin/dpkg-deb","-f",p,k)[:100000].split(","):
            names=re.findall(r"(?:^|\|)\s*([a-z0-9][a-z0-9+.-]+)",g)
            if names and not have&set(names) and names[0] not in out:out.append(names[0])
    return out[:50]
def check():
    bad,want=[],{}
    left=[(f,to) for f in A["files"] if not os.path.lexists(to:=os.path.join(tree(),*f["path"].split("/")))]
    for f,_ in left:
        try:
            with open(part(f["n"]),"rb") as g:good=digest(g)==f["sha256"]
        except FileNotFoundError:good=False
        if not good:
            bad.append(f["n"])
            try:os.unlink(part(f["n"]))
            except FileNotFoundError:pass
    for f,to in [] if bad else left:
        up=os.path.dirname(to);new=[]
        while not os.path.isdir(up):new.append(up);up=os.path.dirname(up)
        for d in reversed(new):
            os.mkdir(d)
            if d!=tree():os.chmod(d,0o775);mine(d)
        os.rename(part(f["n"]),to);os.chmod(to,0o664);mine(to)
        if f["modified"]:os.utime(to,(f["modified"],)*2)
    if not bad:
        for f in A["files"]:
            if "/" not in f["path"] and f["path"].lower().endswith(".deb"):
                try:want[f["n"]]=needs(os.path.join(tree(),f["path"]))
                except Exception:pass
    say(bad=bad,needs=want)
def numbered(name):
    yield name
    s,d,e=name.rpartition(".") if "." in name[1:] else (name,"","")
    for k in range(2,10000):yield s+"-"+str(k)+d+e
def plan():
    into=A["into"]
    if not os.path.isdir(into):
        if os.path.lexists(into):raise No("place")
        os.mkdir(into,0o755);mine(into)
    out=[]
    for n in A["names"]:
        for t in numbered(n):
            if t not in out and not os.path.lexists(os.path.join(into,t)):break
        else:raise No("place")
        out.append(t)
    say(names=out)
def land():
    left=any(os.path.lexists(os.path.join(tree(),n)) and os.path.lexists(os.path.join(A["into"],t)) for n,t in A["moves"])
    for n,t in [] if left else A["moves"]:
        a,b=os.path.join(tree(),n),os.path.join(A["into"],t)
        if not os.path.lexists(a):
            if os.path.lexists(b):continue
            raise No("lost")
        if os.path.lexists(b):left=True;break
        if os.path.isdir(a):os.rename(a,b)
        else:
            try:os.link(a,b)
            except FileExistsError:left=True;break
            os.unlink(a)
    settle(A["into"]);say(taken=left)
def drop():
    shutil.rmtree(A["stage"],ignore_errors=True);say(ok=1)
def send():
    become()
    p=os.path.join(A["home"],re.sub("^~(/|$)","",A["path"]))
    if A["below"] and p.startswith("/"):p=A["below"]+p
    f=os.open(p,os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_NOCTTY",0)) if not os.path.isdir(p) else None
    if f is None:raise No("folder")
    with os.fdopen(f,"rb") as f:
        a=os.fstat(f.fileno())
        if not stat.S_ISREG(a.st_mode):raise No("kind")
        if a.st_size>A["most"]:say(no="large",size=a.st_size);return
        say(size=a.st_size);left,h=a.st_size,hashlib.sha256()
        while left:
            b=f.read(min(left,B))
            if not b:sys.exit(1)
            h.update(b);O.write(b);left-=len(b)
        z=os.fstat(f.fileno())
        say(sha256=h.hexdigest(),same=(a.st_size,a.st_mtime_ns)==(z.st_size,z.st_mtime_ns))
def beside():
    become();d=A["below"]+A["path"]
    if os.path.islink(d) or not os.path.isdir(d):return say(names=[])
    say(names=sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d,n)))[:A["most"]+1])
def forget():
    become();shutil.rmtree(A["below"]+A["path"],ignore_errors=True);say(ok=1)
try:{"clear":clear,"begin":begin,"put":put,"check":check,"plan":plan,"land":land,"drop":drop,"send":send,"beside":beside,"forget":forget}[A["act"]]()
except No as e:say(no=e.args[0])
except OSError as e:say(no={errno.ENOENT:"missing",errno.ENOTDIR:"missing",errno.EACCES:"denied",errno.EPERM:"denied",errno.ENOSPC:"full"}.get(e.errno,"error"))
'''


class GuestUnavailable(Exception):
    """The machine did not answer, or not as it should. Nothing is known to be done."""


class GuestCalledOff(GuestUnavailable):
    """A stop, or the owner took the message back."""


class GuestRefused(Exception):
    """The machine answered that it cannot be done: `why` is one of its own few words (missing,
    denied, folder, kind, large, full, place, lost, changed, error)."""

    def __init__(self, why: str, size: int = 0):
        super().__init__(why)
        self.why, self.size = why, size


def command(python: str = PYTHON, program: str = GUEST) -> str:
    packed = base64.b64encode(zlib.compress(program.strip().encode(), 9)).decode("ascii")
    start = f"import base64,zlib;exec(zlib.decompress(base64.b64decode('{packed}')))"
    return f"exec {shlex.quote(python)} -I -S -c {shlex.quote(start)}"


def supported(shell) -> bool:
    """Only with the harness's own account there (every machine of the application has it)."""
    return bool(getattr(shell, "own_user", None))


def of_life(s, shell, stop: Callable[[], bool]) -> GuestFiles:
    return GuestFiles(shell, f"/home/{s.vm_user}", s.vm_user, stop=stop)


class GuestFiles:
    """`stop`: while it says True nothing is begun, and what is under way is ended at once.
    `below`: a folder that stands for the machine's root (tests)."""

    def __init__(
        self,
        shell,
        home: str,
        user: str,
        *,
        stop: Callable[[], bool] = lambda: False,
        below: str = "",
        python: str = PYTHON,
    ):
        self.shell, self.home, self.user = shell, home, user
        self.stop, self.below, self.python = stop, below, python



    def _stage(self, key: str) -> dict:
        if not _TOP.fullmatch(key):
            raise ValueError(key)
        root = self.below + STAGE
        return {"root": root, "stage": f"{root}/{key}"}

    def begin(
        self, key: str, keep: Iterable[str], stop=None
    ) -> tuple[int, dict[int, int], set[str]]:
        """(free bytes there, how much of each file is there, the paths of those found whole by
        `check`). What belongs to no message in `keep` goes: the owner took it back."""
        said = self._ask("begin", stop=stop, keep=[key, *keep], **self._stage(key))
        have, whole = said.get("have"), said.get("whole")
        if type(said.get("free")) is not int or type(have) is not dict or type(whole) is not list:
            raise GuestUnavailable("an answer of another form")
        return said["free"], {
            int(n): size for n, size in have.items() if _NUMBER.fullmatch(n) and type(size) is int
        }, {path for path in whole if type(path) is str}

    def put(self, key: str, pieces, size: int, stop=None) -> None:
        """`pieces`: (number, where it begins, length, blocks) of each piece, `size` bytes in all."""

        def feed():
            for n, at, length, blocks in pieces:
                yield json.dumps({"n": n, "at": at, "len": length}).encode() + b"\n"
                yield from blocks
            yield b"{}\n"

        self._ask("put", feed(), stop=stop, size=size, **self._stage(key))

    def check(self, key: str, files: list[dict], size: int, stop=None):
        """Give them their names and rights beside their place. (Numbers of those that came
        damaged, to be sent again; what each .deb needs.)"""
        said = self._ask("check", stop=stop, size=size, files=files, **self._stage(key))
        bad, needs = said.get("bad"), said.get("needs")
        if type(bad) is not list or type(needs) is not dict:
            raise GuestUnavailable("an answer of another form")
        return bad, {
            int(n): [p for p in names if type(p) is str and _PACKAGE.fullmatch(p)][:50]
            for n, names in needs.items()
            if _NUMBER.fullmatch(n) and type(names) is list
        }

    def plan(self, key: str, into: str, names: list[str], stop=None) -> list[str]:
        """The names that are free in the folder `into`, numbered where one is taken."""
        said = self._ask("plan", stop=stop, into=self.below + into, names=names, **self._stage(key))
        found = said.get("names")
        if (
            type(found) is not list
            or len(found) != len(names)
            or not all(_is_form_of(new, old) for new, old in zip(found, names, strict=True))
        ):
            raise GuestUnavailable("an answer of another form")
        return found

    def land(self, key: str, into: str, moves: list[tuple[str, str]], stop=None) -> bool:
        """Put them there. False: a name was taken meanwhile; those before it are there."""
        said = self._ask("land", stop=stop, into=self.below + into, moves=moves, **self._stage(key))
        return said.get("taken") is False

    def clear(self, keep: Iterable[str]) -> None:
        """What was gathered there for messages that are not in `keep` goes."""
        self._ask("clear", root=self.below + STAGE, keep=list(keep))

    def drop(self, key: str) -> None:
        self._ask("drop", **self._stage(key))



    def fetch(self, path: str, file, most: int) -> tuple[int, str]:
        """One file of the machine, whole, into the open `file` here, and on its drive: (size,
        sha256)."""
        digest, count = hashlib.sha256(), 0

        def settle() -> None:
            file.flush()
            os.fsync(file.fileno())

        def take(block: bytes) -> None:
            nonlocal count
            before = count
            count += len(block)
            if count > most:
                raise GuestRefused("large", count)
            digest.update(block)
            file.write(block)
            if count // GROUP > before // GROUP:
                settle()

        said = self._ask("send", take=take, size=most, path=path, most=most, home=self.home)
        if said.get("sha256") != digest.hexdigest():
            raise GuestUnavailable("the file did not come whole")
        if said.get("same") is not True:
            raise GuestRefused("changed")
        settle()
        return count, digest.hexdigest()

    def beside(self, folder: str, most: int) -> list[str]:
        """The names of the plain files in one folder, at most `most` and one more."""
        names = self._ask("beside", path=folder, most=most).get("names")
        if type(names) is not list or not all(type(n) is str and "/" not in n for n in names):
            raise GuestUnavailable("an answer of another form")
        return names[: most + 1]

    def forget(self, folder: str) -> None:
        self._ask("forget", path=folder)



    def _ask(self, act: str, feed=(), take=None, stop=None, size: int = 0, **more) -> dict:
        stop = stop or self.stop
        if stop():
            raise GuestCalledOff("called off")
        seconds = (SHORT if act in _SHORT else SECONDS) + size / SLOWEST
        token = secrets.token_hex(8)
        remote = self.shell.own_command(command(self.python), seconds, token, root=True)
        line = json.dumps({"act": act, "user": self.user, "below": self.below, **more})
        talk = _Talk(self.shell.launch(remote), token, line.encode() + b"\n", feed, take)

        idle = IDLE if act in ("put", "send") else seconds + KILL_AFTER
        said = talk.run(seconds + KILL_AFTER, idle, stop)
        if type(said.get("no")) is str:
            size = said.get("size")
            raise GuestRefused(said["no"][:20], size if type(size) is int else 0)
        return said


def _is_form_of(new, old: str) -> bool:
    """Whether the machine gave back the name asked for, or a numbered one of it."""
    if type(new) is not str:
        return False
    stem, dot, ending = old.rpartition(".") if "." in old[1:] else (old, "", "")
    numbered = re.escape(stem) + r"-[1-9][0-9]{0,3}" + re.escape(dot + ending)
    return new == old or re.fullmatch(numbered, new) is not None


class _Talk:
    """One run of the program there: what it is fed and what it answers, both at once."""

    def __init__(self, argv: list[str], token: str, line: bytes, feed, take):
        self.argv, self.token, self.line = argv, token, line
        self.feed, self.take = feed, take
        self.moved = time.monotonic()
        self.answer: dict | None = None
        self.error: BaseException | None = None

    def run(self, seconds: float, idle: float, stop: Callable[[], bool]) -> dict:
        apart = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        proc = start_tied(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **apart,
        )
        threads = [
            threading.Thread(target=work, args=(pipe,), daemon=True)
            for work, pipe in ((self._write, proc.stdin), (self._read, proc.stdout))
        ]
        end = time.monotonic() + seconds
        try:
            for thread in threads:
                thread.start()
            while threads[1].is_alive():
                if stop():
                    raise GuestCalledOff("called off")
                now = time.monotonic()
                if now >= end or now - self.moved >= idle:
                    raise GuestUnavailable("the machine stopped answering")
                threads[1].join(WAIT_SLICE)
        finally:
            _kill(proc)
            with suppress(subprocess.TimeoutExpired):
                proc.wait(KILL_AFTER)
            for thread in threads:
                if thread.ident:
                    thread.join(KILL_AFTER)
        if self.answer is None:
            if getattr(self.error, "errno", None) == errno.ENOSPC:
                raise GuestRefused("room")
            if self.error is not None and not isinstance(self.error, (OSError, ValueError)):
                raise self.error
            raise GuestUnavailable(str(self.error or "no answer"))
        return self.answer

    def _write(self, pipe) -> None:
        try:
            pipe.write(self.line)
            for block in self.feed:
                pipe.write(block)
                self.moved = time.monotonic()
            pipe.flush()
        except OSError as error:
            self.error = self.error or error
        except Exception as error:
            self.error = error
        finally:
            if hasattr(self.feed, "close"):
                self.feed.close()
            with suppress(OSError):
                pipe.close()

    def _read(self, pipe) -> None:
        try:
            said = b""
            while not said.endswith(self.token.encode() + b"\n"):
                line = pipe.readline(4096)
                if not line:
                    raise ValueError(said.decode("utf-8", "replace")[-300:].strip() or "no answer")
                said = (said + line)[-8192:]
            answer = self._line(pipe)
            left = answer.get("size")
            if self.take is not None and "no" not in answer:
                if type(left) is not int or left < 0:
                    raise ValueError("an answer of another form")
                while left:
                    if not (block := pipe.read1(min(left, BLOCK))):
                        raise ValueError("the file broke off")
                    self.take(block)
                    self.moved = time.monotonic()
                    left -= len(block)
                answer = self._line(pipe)
            self.answer = answer
        except Exception as error:
            self.error = error
        finally:
            with suppress(OSError):
                pipe.close()

    @staticmethod
    def _line(pipe) -> dict:
        line = pipe.readline(ANSWER)
        try:
            found = json.loads(line) if line.endswith(b"\n") else None
        except RecursionError:
            found = None
        if type(found) is not dict:
            raise ValueError("an answer of another form")
        return found
