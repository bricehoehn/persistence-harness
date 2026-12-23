"""The owner's record of the model's machine's files, kept on the host beside the model's archive (never
in it): what appeared, changed and was deleted on the model's machine, with the text of small
text files, sizes, times and hashes for everything else, the model's browser's history and
downloads.

    python -m harness.owner --life <folder> files record     what the record holds

HOW IT LOOKS. A round makes no login of its own. Each step of the loop already logs in
once to read the model's notes file and the journal copies (world.files.ShellFiles.look_both).
When a round is due (Settings.files_record_minutes) and the step's next act is a model
call, that same command is sent with the round's part after it, in the same login:
same key, same user, same `timeout -k 5 30 env -i ... bash --noprofile --norc -c` shape. The
round's part on the command line is only `exec /usr/bin/python3 -I -S - 2>/dev/null`: the model's
machine's own python3 runs the round's program (ROUND), which comes, with the paths it looks at, on the
connection's standard input; so no process's command line or environment holds the program or
a path of the model's, and nothing is written on the model's machine.
WHO RUNS IT (Settings.vm_harness_user, 1.31a). With the harness's own account on the model's
machine, the login is that account's (dash, no startup file), the step's look runs as the
model's account through sudo, and the round is started by sudo as root and takes the model's
account's rights for everything it reads (world.shell.ride_command, ROUND's `AS`): it lists and
reads what it did before. Without root, no process of the model's account can signal, trace or
change the round's own process, read its program, or write into its answer after the split (the
split line comes on standard input, never on a command line). What that account still can: see
both command lines in the process list, and slow the round by up to the look's limit plus 5 s (by
holding the look's output pipe, as the look runs as that account). Root on the model's machine
can do anything: the record is then as true as the machine. Without that account (a life begun before), everything runs as the model's account
after its login shell has read its ~/.bashrc, and the model can change what a round reports
without root.
The step takes its answer the moment the notes part has answered (a line after it marks the
place) and goes on; the rest of the output is read by a thread of its own here while the model is
being answered by the model.

ACCESS TIMES (after a real session in which `find` stamped the access time
of every folder it listed, /etc, /opt and /srv included, to one millisecond). Reading a
folder's entries sets its access time unless the folder is opened with O_NOATIME, which
Linux allows only to the folder's owner (anyone else gets EPERM, never a silent read), and
no tool on the model's machine opens folders so; hence the program (ROUND) opens every folder with
O_NOATIME and reads only those it can open so: the model's own (the model's home, /memory, folders the model made
in /tmp). A folder it cannot (/etc, /tmp itself: root's) is listed by its own entry only,
its entries not read; what the record knew under it is kept, and the paths named in the model's shell
commands (`paths_named`) and the entries the record knew there are looked at one by one (a path
looked up sets no access time). Links are listed, never read (reading a link sets its access
time): their target is not recorded. The model's files are read with O_NOATIME and O_NOFOLLOW, so
their access times stay as they were and no link is followed; one that cannot be opened so
(not the model's login's own) is listed, not read. Nothing enters the kernel's own file systems
(/proc and the like).

WHAT IT CAN NEVER DO TO A STEP OR A STOP. The step waits only for its own part, with the
same time limits and the same answers (MachineUnreachable, timed out, an exit code) as
the plain command; anything wrong before the command is sent makes the step send the plain
command instead. A round is never started while an emergency stop is in force, the PC
switch is on, a stop is asked for or under way, or a round is still running; the one exception
is the last round of a gentle stop (Ride.final, loop.Harness._final_round), which that gentle
stop's own request does not block and which a stop at once or an emergency stop ends. The thread
ends the round's ssh (the program here; the machine ends the rest at its next write, or at
the command's own 30-second limit; in a new life, Settings.stop_cut_runs, the round is also
ended there by its process group, at once where nothing is stopping, else after the model
server at the stop or at the next start: world/runs.py) the moment any of those begins, or
the model starts a tool call; its errors go to the host log only. The ssh program is tied to the harness's process
(world.shell.start_tied), so it ends with it however it ends; nothing in a stop waits for
the thread. Nothing of this is in the model's archive or in anything the model is shown.

The record (`data/machine-files/`, beside life.db; never inside the model's reach):
    record/YYYY-MM-DD.jsonl   one line per event, in order, each numbered (`n`):
                              round, appeared, changed, deleted, visit, download,
                              history-cleared, note (UTC days); an event of a file the
                              harness itself wrote or moved there (the program post's
                              folders, files and messages: harness-writes.jsonl) says so
                              in `by_harness`, so it is never taken for the model's
    harness-writes.jsonl      each file the harness wrote or moved on the model's machine: its
                              path, its sha256 (none for a folder) and what it was
    record.db                 (SQLite) the newest listing, which the next round is compared
                              with, each entry with the round it was last seen in; the bytes of
                              each text file as it was (each content once; an event's "copy" is
                              "record.db#<sha256>"); the record's state; the round still being
                              taken in, if any, and where it has got (Record.work)
    spool/                    a round's answer as it arrived, until it is taken in
    browser/                  the latest copy of each browser history database
    listings/YYYY-MM-DD.json.gz  the first complete listing of each day
    state.json                a copy of the state for reading (record.db holds it)
    log.txt                   one plain line per round
    known-structures.json     browser history structures the owner added for this life
                              (files record --learn-structure; the browsers' own are in
                              harness/browser_structures.json: Record._hold_unknown)
An early record also has copies/ab/<sha256> (one file per copy; its events name
them so, and they stay readable) and latest-before-record-db.json.gz (its last listing, taken
over into record.db once: Record._migrate). The owner reads it all with `files record`, which
first says how far the record has got (Record.status), and `files record --copy <ref>`; and
`files record --learn-structure <path> [--confirm <code>]` (learn_structure)."""
from __future__ import annotations

import argparse
import base64
import collections
import contextlib
import fnmatch
import gzip
import hashlib
import json
import math
import os
import re
import secrets
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zlib
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from typing import NamedTuple, Optional
from urllib.parse import quote_from_bytes, unquote_to_bytes

from .config import CONTEXT_SETTINGS, Settings, _apart
from .control import Control, file_lock, host_log
from .live import LIVE_FILE
from .text import fmt_ts, one_line, shown_moment, utc_day, zone_mark
from .world.shell import (CONNECT_TIMEOUT, KILL_AFTER, RELAY_DIR, SUDO, TIMEOUT_CODES,
                          WAIT_SLICE, MachineUnreachable, ShellResult, _kill, remote_command,
                          ride_command, start_tied)

FOLDER = "machine-files"


ROOTS = ("/home", "/memory", "/tmp", "/var/tmp", "/dev/shm", "/etc", "/usr/local", "/opt", "/srv")




BROWSER_FILES = ("*/places.sqlite", "*/places.sqlite-wal",
                 "*/.config/chromium/*/History", "*/.config/google-chrome/*/History")





HISTORY_SIGNS = ((b"moz_historyvisits", b""), (b"visits", b"url"), (b"history", b"url"))
HISTORY_NAMES = ("History", "history.db", "history.sqlite", "ephy-history.db", "browsedata.db")

KERNEL_FS = ("proc", "sysfs", "devtmpfs", "devpts", "securityfs", "cgroup", "cgroup2", "pstore",
             "bpf", "debugfs", "tracefs", "configfs", "fusectl", "mqueue", "hugetlbfs",
             "binfmt_misc", "efivarfs", "autofs", "rpc_pipefs", "nsfs")
READ_FLAGS = "noatime,nofollow,nonblock"






PYTHON = "/usr/bin/python3"
NAMED_MAX = 200
LOOK_AT_BYTES = 6_000

_NAMED = re.compile(r"(?<![\w.~$/-])(/(?:tmp|var/tmp|dev/shm|etc|usr/local|opt|srv|home)"
                    r"(?:/[^\s'\"`<>|;&(){}*?\[\]$\\]*)?)")
LIST_SECONDS = 8
READ_UNTIL = 18
READ_HARD = 24
LIST_BYTES = 64_000_000
HASH_CAP = 64_000_000
HASH_BUDGET = 256_000_000
COPY_CAP = 1_000_000
COPY_BUDGET = 8_000_000
BROWSER_CAP = 64_000_000
COPIES_MAX = 4_000_000_000
PACK_MIN = 512
HOST_FREE_MIN = 5_000_000_000
OUTPUT_BYTES = 400_000_000
LOOK_BYTES = 2_000_000


ENDS_A_ROUND = ("tool", "stopped", "pc_in_use", "model_down", "machine_down", "starting")


STOPPING = ("the harness is stopping", "an emergency stop is in force", "the PC switch is on",
            "a stop was asked for", "a stop at once was asked for", "the loop is now stopped",
            "the loop is now pc_in_use", "the loop is now starting")


class ViewError(ValueError):
    """What the owner asked for cannot be done; says why, in plain words."""


class _EventSizeError(OSError):
    """The daily event file has no safe append point yet. Keep the pending batch."""


class RecordIncomplete(sqlite3.DatabaseError):
    """A record.db with content and without some of its tables. No kill leaves one."""


class AmbiguousRef(FileNotFoundError):
    """More than one copy's reference begins with the start of one given (Record.copy_bytes):
    `refs`, the whole references of the first AMBIGUOUS_SAID of them."""

    def __init__(self, ref: str, refs: list):
        super().__init__(ref)
        self.refs = refs




_TIME = re.compile(r"[0-9]{1,12}(\.[0-9]{1,10})?")
















































ROUND = r"""
import os,sys,stat as S,time,binascii
o=sys.stdout.buffer
t0=time.monotonic()
def el():return time.monotonic()-t0
N=getattr(os,"O_NOATIME",None)
PA=getattr(os,"O_PATH",0)
F=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_CLOEXEC",0)|getattr(os,"O_BINARY",0)|(N or 0)
E=os.fsencode
if AS:
 try:
  for l in open("/etc/passwd","rb"):
   f=l.rstrip(b"\n").split(b":")
   if len(f)>=7 and f[0]==E(AS):break
  else:raise OSError
  u,g=int(f[2]),int(f[3])
  os.initgroups(AS,g);os.setresgid(0,g,0);os.setresuid(0,u,0)
  if u==0 or os.geteuid()!=u or os.getegid()!=g:raise OSError
 except BaseException:raise SystemExit(3)
K=set();RR={E(x) for x in R}
def U(b):
 x=b"";i=0
 while i<len(b):
  if b[i:i+1]==b"\\" and b[i+1:i+4].isdigit():x+=bytes([int(b[i+1:i+4],8)]);i+=4
  else:x+=b[i:i+1];i+=1
 return x
try:
 for l in open("/proc/self/mountinfo","rb"):
  f=l.split(b" ")
  if f[f.index(b"-")+1].decode() in KFS:K.add(U(f[4]))
except Exception:pass
def T(n):return (b"-" if n<0 else b"")+b"%d.%09d0"%divmod(abs(n),10**9)
C=(lambda s:max(s.st_ctime_ns,s.st_mtime_ns)) if N is None else (lambda s:s.st_ctime_ns)
Y={S.S_IFREG:b"f",S.S_IFDIR:b"d",S.S_IFLNK:b"l",S.S_IFIFO:b"p",S.S_IFSOCK:b"s",S.S_IFCHR:b"c",S.S_IFBLK:b"b"}
Q=None
if "select" in sys.builtin_module_names:
 try:
  import select;Q=select.poll();Q.register(1,0)
 except Exception:Q=None
class Late(Exception):pass
class Full(Exception):pass
class Cut(Exception):pass
def gone():
 try:return bool(Q is not None and Q.poll(0))
 except Exception:return False
def W(s,x):
 q=x.split("*")
 if len(q)==1:return s==x
 a,z=len(q[0]),len(s)-len(q[-1])
 if z<a or not s.startswith(q[0]) or not s.endswith(q[-1]):return False
 for m in q[1:-1]:
  a=s.find(m,a,z)
  if a<0:return False
  a+=len(m)
 return True
def O(p,fl):
 if N is None:return os.open(p,fl)
 c=[x for x in p.split(b"/") if x]
 d=os.open(b"/",os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|PA)
 try:
  for x in c[:-1]:
   e=os.open(x,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC|PA,dir_fd=d);os.close(d);d=e
  return os.open(c[-1] if c else b".",fl,dir_fd=d)
 finally:os.close(d)
def L(p):
 if N is None:return os.lstat(p)
 h,_,t=p.rstrip(b"/").rpartition(b"/")
 if not t:return os.lstat(b"/")
 d=O(h or b"/",os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC|PA)
 try:return os.stat(t,dir_fd=d,follow_symlinks=False)
 finally:os.close(d)
def G(p,end):
 if N is None:return [(n,None) for n in os.listdir(p)]
 fl=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC|N
 try:f=O(p,fl)
 except PermissionError:
  if not AS or p not in RR:raise
  os.seteuid(0)
  try:f=O(p,fl)
  finally:
   # Nothing more is done unless the root rights are given up again.
   try:os.seteuid(u)
   except OSError:pass
   if os.geteuid()!=u:raise SystemExit(3)
 try:
  r=[]
  for n in os.listdir(f):
   if len(r)&255==255:
    if gone():raise Cut
    if el()>end:raise Late
   n=E(n)
   try:r.append((n,os.stat(n,dir_fd=f,follow_symlinks=False)))
   except OSError:r.append((n,None))
  return r
 finally:os.close(f)
def walk(m,w,em=None,unavailable=None):
 out=[];D=set();end=el()+LS;ok=True
 def failed(p):
  nonlocal ok
  if unavailable is None:return
  if m=="list":unavailable.add(p)
  elif p in unavailable:unavailable.remove(p)
  else:ok=False
 def P(y,p,s=None,reason=b""):
  if s is None:em(b"\0".join([y]+[b""]*8+[p,reason])+b"\0");return
  em(b"\0".join([y,b"%o"%S.S_IMODE(s.st_mode),b"%d"%s.st_uid,b"%d"%s.st_gid,b"%d"%s.st_size,T(s.st_mtime_ns),T(C(s)),b"%d"%s.st_ino,b"%d"%s.st_nlink,p,b""])+b"\0")
 def V(p,u):
  j=[(p,None)];k=0
  while j:
   k+=1
   if el()>end:raise Late
   if k&63==0 and gone():raise Cut
   p,s=j.pop()
   if p in D or p in K:continue
   D.add(p)
   if s is None:
    try:s=L(p)
    except FileNotFoundError:
     failed(p)
     if u and m=="list":P(b"X",p)
     continue
    except OSError:
     failed(p)
     if m=="list":
      P(b"U",p.rpartition(b"/")[0] or b"/")
      if k==1:P(b"U",p,reason=b"path")
     continue
   u=False
   y=Y.get(S.S_IFMT(s.st_mode),b"?")
   if m=="list":P(y,p,s)
   elif y==b"f" and (C(s)>w or p in RETRY):out.append((C(s),T(C(s)),s.st_size,p))
   if y==b"d":
    try:n=G(p,end)
    except OSError:
     failed(p)
     if m=="list":P(b"U",p)
     continue
    j.extend((p.rstrip(b"/")+b"/"+x,t) for x,t in sorted(n,key=lambda z:z[0],reverse=True))
 try:
  for p in R:V(E(p),False)
  if HOME:
   try:
    import pwd;h=E(pwd.getpwuid(os.geteuid()).pw_dir)
   except Exception:h=None
   if h:V(h,False)
  for p in VV:V(E(p),True)
  # A path missed by the first walk alone has no listing to take its bytes.
  return out,ok and (m=="list" or not unavailable)
 except (Late,Full):return out,False
def B(d):return binascii.b2a_base64(d,newline=False)
def HS():
 if "_sha2" in sys.builtin_module_names:
  import _sha2;return _sha2.sha256()
 import hashlib;return hashlib.sha256()
def Z(b):
 b=b.lower().replace(b'"',b"")
 for n,u in HT:
  t=b"create table "+n;i=b.find(t)
  while i>=0:
   i+=len(t)
   if b[i:i+1] in (b"(",b" ",b"\n",b"\t",b"\r") and u in b[i:i+400]:return True
   i=b.find(t,i)
 return False
def rd(p,n,x=None,z=None):
 try:
  f=O(p,F)
 except OSError:return b"",1
 try:
  d=[];k=0;q=z is not None
  while k<n:
   b=os.read(f,min(1048576,n-k))
   if not b:break
   if k==0:q=q and (b[:16]==b"SQLite format 3\0" or b[:4] in (b"7\x7f\x06\x82",b"7\x7f\x06\x83"))
   if q and Z(b):z.append(1);q=False
   k+=len(b)
   if x is None:d.append(b)
   else:x.update(b)
  return b"".join(d),0
 except OSError:return b"",1
 finally:os.close(f)
def main():
 o.write(b"@@now %d.%09d\n@@list\n"%divmod(time.time_ns(),10**9));o.flush()
 q=bytearray();a=[0]
 def fl(z):
  k=len(q) if z else len(q)//3*3
  if k:o.write(B(bytes(q[:k])));o.flush();del q[:k];a[0]+=k
 def em(e):
  r=LB+1-a[0]-len(q)
  if r<=0:raise Full
  q.extend(e[:r])
  if len(q)>=49152:fl(0)
  if len(e)>r:raise Full
 unavailable=set()
 _,ok=walk("list",-1,em,unavailable)
 fl(1)
 fs,read_ok=walk("files",SN,unavailable=unavailable)
 # Neither a resume time nor the end time is safe for an incomplete walk.
 o.write(b"\n@@listed %d\n@@files\n"%(0 if ok and read_ok else 137));o.flush()
 def finish(mark):
  if read_ok:o.write(mark+b"\n")
 # Choose whole browser groups before sending any bytes. Retry order never
 # applies to ordinary files, whose resume time depends on chronological order.
 units={};ordinary=[]
 for x in fs:
  p=x[3]
  if any(W(os.fsdecode(p),y) for y in BRW):
   base=p[:-4] if p.endswith(b"-wal") else p
   units.setdefault(base,[]).append(x)
  elif x[0]>SN:ordinary.append(x)
 del fs
 ordinary.sort(key=lambda x:x[0])
 def ordered():
  v=count=0
  def rank(base):return RETRY.get(base,len(RETRY)),min(x[0] for x in units[base])
  for base in sorted(units,key=rank):
   group=units[base]
   size=sum(x[2] for x in group)
   copy=all(x[2]<=REPLACE.get(x[3],BC) for x in group)
   defer=copy and (v+size>BB or count+len(group)>BM)
   if copy and not defer:v+=size;count+=len(group)
   for x in group:yield x+(True,copy,defer)
  for x in ordinary:yield x+(False,x[2]<=CC,False)
 u=h=0;g=b"";pg=b"";J={}
 def halves(b):
  # A browser's database and its -wal as they are now (None: not there). The browser moves rows
  # from one to the other: only copies made while neither changed belong together.
  r=[]
  for q in (b,b+b"-wal"):
   try:t=L(q)
   except FileNotFoundError:r.append(None);continue
   if C(t)>SN and q not in [x[3] for x in units[b]]:raise OSError
   r.append((t.st_dev,t.st_ino,t.st_size,t.st_mtime_ns,C(t)))
  return r
 def still(b):
  try:
   if b not in J:J[b]=None;J[b]=halves(b)
   return J[b] is not None and halves(b)==J[b]
  except OSError:return False
 for n,c,s,p,w,copy,defer in ordered():
  if gone():raise Cut
  if w:
   if el()>=RH:finish(b"@@resume ");return
  else:
   if c!=g:
    if el()>=RU or u>=CB or h>=HB:finish(b"@@resume "+g);return
    pg=g;g=c
   if el()>=RH:finish(b"@@resume "+pg);return
  o.write(b"@@f %d\n"%s+B(p)+b"\n")
  if defer:o.write(b"@@deferred\n");continue
  try:st=L(p)
  except OSError:st=None
  if st is None or not S.S_ISREG(st.st_mode):o.write(b"@@moved\n");continue
  z=[]
  if copy:
   b=p[:-4] if p.endswith(b"-wal") else p
   if w and not still(b):o.write(b"@@moved\n");continue
   d,r=rd(p,(s//65536+1)*65536,None,None if w else z)
   if w and not still(b):o.write(b"@@moved\n");continue
   o.write(b"@@c\n"+B(d)+b"\n"+b"@@db\n"*len(z)+b"@@rc %d\n"%r);u+=0 if w else s
  elif s<=HC:
   if w and h+s>HB-(HC if ordinary else 0):o.write(b"@@deferred\n");continue
   x=HS();r=rd(p,(s//1048576+1)*1048576,x,None if w else z)[1]
   o.write(b"@@h\n"+(HS() if r else x).hexdigest().encode()+b"  -\n"+b"@@db\n"*len(z)+b"@@rc %d\n"%r);h+=s
  else:o.write(b"@@big\n")
 finish(b"@@done")
try:main()
except BaseException:pass
try:o.flush()
except BaseException:pass
"""


class BrowserRequests(NamedTuple):
    copying: bool
    retry: dict[bytes, int]
    replace: dict[bytes, int]


def round_program(
    since: str | None, roots=None, copying=True, look_at=(), as_user: str | None = None
) -> bytes:
    """The round's program (ROUND), with its data before it: the roots, the single paths
    `look_at`, the change time after which files are read (`since`), the limits. Sent on the
    connection's standard input; never in a command line.
    `as_user` (the harness's own account, Settings.vm_harness_user: the round is started as
    root, world.shell.ride_command): the model's account, whose rights the program takes before
    it does anything else (its groups, then effective group and user; real and saved stay
    root's), so it lists and reads exactly what a round run as that account did, opening
    folders with O_NOATIME only where that account owns them, while no process of that account
    can signal, trace or read it (the kernel lets a process do so only to processes whose real,
    effective and saved user are all its own). If that cannot be done, or the account is root,
    it ends at once with nothing written (a round with no listing: nothing is taken as deleted)."""
    if since is not None and not _TIME.fullmatch(since):
        raise ValueError(f"not a time: {since!r}")
    if as_user is not None and not re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", as_user):
        raise ValueError(f"not a usable user name: {as_user!r}")
    if any(c in g for g in BROWSER_FILES for c in "?[]"):
        raise ValueError("the round matches browser patterns with \"*\" only")
    if since is None:
        since_ns = -1
    else:
        whole, _, frac = since.partition(".")
        since_ns = int(whole) * 10 ** 9 + int((frac + "000000000")[:9])
    requests = copying if isinstance(copying, BrowserRequests) else BrowserRequests(copying, {}, {})
    cc, bc = (COPY_CAP, BROWSER_CAP) if requests.copying else (-1, -1)
    if roots is not None:
        roots = list(roots)
        look_at = [
            p
            for p in look_at
            if ".." not in Path(p).parts and any(Path(p).is_relative_to(root) for root in roots)
        ]
    data = (
        f"R={list(ROOTS if roots is None else roots)!r}\nHOME={roots is None}\n"
        f"VV={list(look_at)!r}\nSN={since_ns}\n"
        f"RETRY={requests.retry!r}\nREPLACE={requests.replace!r}\n"
        f"BB={BROWSER_BUDGET}\nBM={BROWSER_MAX}\n"
        f"KFS={list(KERNEL_FS)!r}\nBRW={list(BROWSER_FILES)!r}\nHT={HISTORY_SIGNS!r}\n"
        f"LS={LIST_SECONDS}\n"
        f"LB={LIST_BYTES}\nRU={READ_UNTIL}\nRH={READ_HARD}\nCB={COPY_BUDGET}\n"
        f"HB={HASH_BUDGET}\nCC={cc}\nBC={bc}\nHC={HASH_CAP}\nAS={as_user!r}\n"
    )
    return (data + ROUND).encode("utf-8")


def round_command(python: str = PYTHON) -> str:
    """The round's part of the command line, after the step's own: the program comes on
    standard input. `exec`: the shell that ran the step's look becomes the program, so no
    process of the round shows more than this."""
    return f"exec {shlex.quote(python)} -I -S - 2>/dev/null"


def named(key: str, raw: bytes) -> dict:
    try:
        return {key: raw.decode("utf-8")}
    except UnicodeDecodeError:
        return {key + "b": base64.b64encode(raw).decode("ascii")}


def path_of(r: dict, key: str = "p") -> str:
    if key in r:
        return r[key]
    return base64.b64decode(r.get(key + "b", "")).decode("utf-8", errors="backslashreplace")


def key_of(r: dict) -> str:
    return r["p"] if "p" in r else "b64:" + r["pb"]


def parse_round(text: str, since: Optional[str]) -> dict:
    """The round's answer: the listing as records, each file read with its hash and (for a
    copy) its bytes in "c" (base64), whether the listing is whole, and where the next round
    begins ("next": a change time, or None while nothing is read yet; absent: unchanged).
    Whole in memory: for a small answer (tests, Record.take); a round's answer is taken in as a
    stream, by Record.work."""
    lines = [line.rstrip("\r") for line in text.split("\n")]
    out: dict = {"e": [], "complete": False, "now": 0.0, "read": 0, "unread": [], "gone": []}
    at = 0
    listed_whole = False
    records: dict[str, dict] = {}
    while at < len(lines):
        line = lines[at]
        if line.startswith("@@now "):
            out["now"] = float(line.split()[1])
        elif line == "@@list" and at + 1 < len(lines):
            raw = base64.b64decode(lines[at + 1].strip() or b"", validate=True)
            fields = raw.split(b"\0")
            for n in range(0, len(fields) - 10, 11):
                y, m, u, g, s, mt, ct, i, nl, p, link = fields[n:n + 11]
                if y in (b"U", b"X"):
                    out["unread" if y == b"U" else "gone"].append(path_of(named("p", p)))
                    continue
                r = named("p", p)
                kind = y.decode("ascii", "replace")
                r.update(t=kind if kind in "fdlpscb" and kind else "?", m=int(m or b"0", 8),
                         u=int(u or 0), g=int(g or 0), s=int(s or 0), mt=float(mt or 0),
                         ct=float(ct or 0), i=int(i or 0), n=int(nl or 0))
                if r["t"] == "l":
                    r.update(named("l", link))
                records[key_of(r)] = r
            listed_whole = len(raw) <= LIST_BYTES
            at += 1
        elif line.startswith("@@listed "):
            out["complete"] = line.split()[1] == "0" and listed_whole
        elif line == "@@files":
            at = _parse_files(lines, at + 1, records, out, since)
            break
        at += 1
    out["e"] = list(records.values())
    return out


def _parse_files(lines: list[str], at: int, records: dict, out: dict,
                 since: Optional[str]) -> int:
    cur: Optional[dict] = None
    how = ""
    while at < len(lines):
        line = lines[at]
        if line.startswith("@@f ") and at + 1 < len(lines):
            path = base64.b64decode(lines[at + 1].strip() or b"")
            cur = records.get(key_of(named("p", path)))
            size = int(line.split()[1])
            how = ""
            body = ""
            out["read"] += int(at + 2 >= len(lines) or lines[at + 2] != "@@deferred")
            at += 1
        elif line in ("@@c", "@@h"):
            if how and cur is not None:
                cur["w"] = "noread"
                cur = None
            how = line
            body = lines[at + 1] if at + 1 < len(lines) else ""
            at += 1
        elif line == "@@db" and cur is not None:
            cur["db"] = True
        elif line in ("@@moved", "@@big", "@@deferred") and cur is not None:
            cur["w"] = line[2:]
        elif line.startswith("@@rc ") and cur is not None:
            ok = line.split()[1] == "0"
            if how == "@@c":
                data = base64.b64decode(body.strip() or b"")
                if not ok:
                    cur["w"] = "noread"
                elif len(data) != size or cur.get("s") != size:
                    cur["w"] = "moved"
                else:
                    cur["h"] = hashlib.sha256(data).hexdigest()
                    if b"\0" not in data or any(fnmatch.fnmatchcase(path_of(cur), g)
                                                for g in BROWSER_FILES):
                        cur["c"] = base64.b64encode(data).decode("ascii")
            elif how == "@@h":
                digest = body.split()[0] if body.split() else ""
                if ok and HEX64.fullmatch(digest):
                    cur["hc"] = digest
                else:
                    cur["w"] = "noread"
            cur = None
        elif line.startswith("@@resume"):
            mark = line[len("@@resume"):].strip()
            out["next"] = mark if _TIME.fullmatch(mark) else since
            out["more"] = True
            return at
        elif line == "@@done":

            out["next"] = f"{out['now'] - 2:.6f}" if out["now"] else since
            return at
        at += 1


    out["complete"] = False
    return at




WHY = {
    "moved": "it changed while it was being read",
    "deferred": "past the round's browser file or byte limit",
    "big": "larger than the limit for hashing: listed only",
    "noread": "not read: it could not be opened without following a link or changing its "
    "access time (not the model's login's own), or it is not readable",
}


def why(code: str) -> str:
    return WHY.get(code, code)




def blocked(s: Settings, final: bool = False) -> Optional[str]:
    """Why no round may run now (an emergency stop, the PC switch, a stop asked for), or
    None. Read from the host's own flags only; never waits. `final`: the last round of a
    gentle stop (Ride.final), which that gentle stop's own request does not block; a stop at
    once still does."""
    control = Control(s.control_dir)
    if control.emergency():
        return "an emergency stop is in force"
    from .power import VmPaths
    vm = VmPaths.for_life(s)
    if vm is not None and vm.mark.exists():
        return "an emergency stop is in force"
    if control.pc_in_use():
        return "the PC switch is on"
    asked = control.stop_request()
    if asked and not (final and asked == "clean"):
        return "a stop at once was asked for" if final else "a stop was asked for"
    return None


class Ride:
    """A ride the loop offers a look (loop.Harness): called, whether a round may begin or go
    on. `force`: a round is due whatever the time since the last one (the first look after a
    start: a round runs before the model does anything). `final`: the last round of a gentle stop,
    before the model's machine is shut down or frozen (loop.Harness._final_round); its own stop
    request does not end it, a stop at once or an emergency stop does."""

    def __init__(self, check: Callable[[], bool], force: bool = False, final: bool = False):
        self.check = check
        self.force = force or final
        self.final = final
        self.launched = False

    def __call__(self) -> bool:
        return bool(self.check())


def live_state(s: Settings) -> tuple[Optional[str], float]:
    """The loop's state from live.json (live.py) and since when; (None, 0) when unknown.
    Read again a few times if the file is being replaced at that instant."""
    for _ in range(4):
        try:
            live = json.loads((s.data_dir / LIVE_FILE).read_text(encoding="utf-8"))
            if not isinstance(live, dict):
                return None, 0.0
            return live.get("state"), float(live.get("since") or 0)
        except FileNotFoundError:
            return None, 0.0
        except (OSError, ValueError, TypeError):
            time.sleep(0.02)
    return None, 0.0




class Rider:
    """Sends a due round inside the command of a step's own look (ShellFiles.look_both),
    when the loop says the step's next act is a model call (`ride`). Made by
    world_tools.vm_world for a life with Settings.files_record."""

    def __init__(self, s: Settings, launch: Callable[[str], list[str]], *,
                 clock: Callable[[], float] = time.time, flags: str = READ_FLAGS,
                 roots=None, log: Optional[Callable[[str], None]] = None,
                 python: str = PYTHON, runs=None,
                 machine_started: Optional[Callable[[], Optional[float]]] = None,
                 as_user: Optional[str] = None, sudo: str = SUDO):
        self.s = s




        self.as_user = as_user
        self.sudo = sudo


        self.machine_started = machine_started
        self.launch = launch



        self.runs = runs
        self.mark = bool(getattr(s, "stop_cut_runs", False)) and runs is not None
        self.clock = clock
        self.flags = flags
        self.roots = roots
        self.python = python
        self.log = log or (lambda text: host_log(s.host_log_path, f"files record: {text}",
                                                 s.log_max_bytes))
        self.record = Record(s.data_dir / FOLDER, self._say)
        self._busy = threading.Lock()
        self.thread: Optional[threading.Thread] = None
        self._final = False
        self._pending: Optional[bool] = None
        self._unconfirmed: Path | None = None




        self._owed: collections.Counter = collections.Counter()
        self._owed_lock = threading.Lock()
        self._count_lock = threading.Lock()
        self._relay_seen = False

    def due(self, ride: Callable[[], bool]) -> bool:
        final = bool(getattr(ride, "final", False))
        if self._busy.locked() or not ride() or blocked(self.s, final):
            return False
        if getattr(ride, "force", False) or self._behind():
            return True
        state = self.record.state()
        every = self.s.files_record_minutes * 60
        last = float(state.get("last_round") or 0)
        tried = float(state.get("last_tried") or 0)

        aside = _as_time(self.record.aside().get("last_tried"))
        if aside == aside:
            tried = max(tried, aside)
        now = self.clock()
        return not 0 <= now - last < every and not 0 <= now - tried < min(RETRY_SECONDS, every)

    def run(self, shell, command: str, timeout: float, ride: Callable[[], bool]) -> ShellResult:
        """What `shell.run(command, timeout, login=False)` would give, with a due round
        riding in the same login. Raises only what that would (MachineUnreachable, or an
        interrupt of the step, which ends the ssh as it would)."""
        try:
            ready = self.due(ride) and self._busy.acquire(blocking=False)
        except Exception as e:
            self._lost(f"not made: {type(e).__name__}: {_esc(e)}", None)
            ready = False
        if not ready:
            return shell.run(command, timeout, login=False)
        if self._catching_up(ride):
            return shell.run(command, timeout, login=False)
        self._owe("due")
        self._final = bool(getattr(ride, "final", False))
        try:
            state = self.record.state()
            free = shutil.disk_usage(self.record.ensure()).free
            if free < HOST_FREE_MIN:
                raise OSError(f"only {free:,} bytes are free on this PC")
            since = state.get("since")
            copying = self.record.held(state) < COPIES_MAX
            requests = self.record.browser_requests(state, copying)
            look_at = self._look_at(state)
            split, token = secrets.token_hex(8), secrets.token_hex(8)
            if self.as_user:
                program = f"{split}\n".encode("ascii") + round_program(
                    since, self.roots, requests, look_at, self.as_user
                )
                argv = self.launch(ride_command(command, timeout, token, self.as_user,
                                                self.python, self.mark, self.sudo))
            else:
                program = round_program(since, self.roots, requests, look_at)
                whole = f"{command}; echo {split} $?; {round_command(self.python)}"
                argv = self.launch(remote_command(whole, timeout, token, login=False,
                                                  mark=self.mark))
        except Exception as e:
            self._busy.release()
            self._lost(f"not made: {type(e).__name__}: {_esc(e)}", "not_made")
            return shell.run(command, timeout, login=False)
        if self.runs is not None:
            self.runs.begin(token, "files")
        return self._ride(argv, timeout, token, split, since, copying, ride, program)

    def _ran(self, token: str, cut: bool) -> None:
        """The round's run is over here: ended by itself (taken out of the record of runs) or
        cut off (`cut`: ended there now where nothing is stopping, else at the stop's act or
        the next start; world/runs.py). Never raises."""
        if self.runs is None:
            return
        try:
            if cut:
                self.runs.cut(token)
            else:
                self.runs.end(token)
        except Exception as e:
            self._say(f"the record of runs: {type(e).__name__}: {e}")

    def _look_at(self, state: dict) -> list[str]:
        """The single paths this round looks at in the folders it does not read whole: those
        the model's shell commands named since the record began (newest first, at most NAMED_MAX; the
        ones named since the last round read from the model's archive now), then the entries the
        record knew there; at most LOOK_AT_BYTES of them. Saves what it read in state.json."""
        if self.roots is not None:
            return []
        self._relay_seen |= bool(getattr(self.s, "shell_relay", False))
        names = [p for p in state.get("named", []) if isinstance(p, str)]
        last = int(state.get("named_item") or 0)
        try:
            db = sqlite3.connect(Path(self.s.db_path).as_uri() + "?mode=ro", uri=True,
                                 timeout=0.2)
            try:
                if not self._relay_seen:


                    with contextlib.suppress(sqlite3.Error):
                        self._relay_seen = (
                            db.execute(
                                "SELECT 1 FROM state WHERE key GLOB ? "
                                "AND substr(key, ?) NOT GLOB '*[^0-9]*' "
                                "AND CASE WHEN json_valid(value) THEN "
                                "json_type(value, '$.shell_relay') = 'true' END LIMIT 1",
                                (CONTEXT_SETTINGS + "[0-9]*", len(CONTEXT_SETTINGS) + 1),
                            ).fetchone()
                            is not None
                        )


                rows = db.execute("SELECT id, substr(text, 1, ?), length(text) FROM items "
                                  "WHERE id > ? AND kind = 'action' AND source = 'self' "
                                  "ORDER BY id", (ACTION_CHARS, last)).fetchall()
            finally:
                db.close()
        except (sqlite3.Error, OSError, ValueError):
            rows = []
        for item, text, length in rows:
            last = item
            name, _, args = str(text).partition(" ")
            command = _command_of(args, whole=(length or 0) <= ACTION_CHARS) \
                if name == "shell" else ""
            fresh = paths_named(command)
            if fresh:
                kept = set(fresh)
                names = (fresh + [p for p in names if p not in kept])[:NAMED_MAX]
        names = names[:NAMED_MAX]
        if rows:
            state["named"], state["named_item"] = names, last
            self.record._save_state(state, ("named", "named_item"))
        out: list[str] = []
        size = 0




        relay = [RELAY_DIR] if self._relay_seen else []
        for p in relay + names + [p for p in state.get("known", []) if isinstance(p, str)]:
            if p in out or "\x00" in p:
                continue
            try:
                cost = len(p.encode("utf-8")) + 3
            except UnicodeEncodeError:
                continue
            if size + cost <= LOOK_AT_BYTES:
                size += cost
                out.append(p)
        return out

    def _ride(self, argv, timeout, token, split, since, copying, ride,
              program: bytes = b"") -> ShellResult:
        started = time.monotonic()


        asked = self.clock()
        try:
            proc = start_tied(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,
                              **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                                 if sys.platform == "win32" else {"start_new_session": True}))
        except BaseException as e:
            self._ran(token, cut=False)
            if isinstance(e, Exception):
                self._owe("not_started")
            self._busy.release()
            raise

        reader, seen, head, split_at, rest = self._exchange(proc, program, split, token)
        deadline = started + timeout + KILL_AFTER + CONNECT_TIMEOUT + 5
        try:
            while not seen.is_set() and reader.is_alive() and time.monotonic() < deadline:
                seen.wait(WAIT_SLICE)
        except BaseException:
            _kill(proc)

            self._busy.release()
            raise
        if not seen.is_set():
            reader.join(0.5)
        result = self._step_result(proc, reader, head, split_at, token, timeout, started, deadline)
        if not isinstance(result, ShellResult) or not seen.is_set():


            over = not reader.is_alive() or time.monotonic() >= deadline
            _kill(proc)
            self._ran(token, cut=not over)
            self._say("a round received no complete step reply")
            self._owe("unanswered")
            self._busy.release()
            if isinstance(result, ShellResult):
                return result
            raise result
        launched = self.clock()
        self.thread = threading.Thread(
            target=self._finish, args=(proc, reader, rest, since, copying, ride, launched,
                                       deadline, token, asked), daemon=True, name="files-record")
        self._start_collection(ride)
        return result

    def _exchange(self, proc, program, split, token):
        """Send the listing program and drain its reply independently of the step."""
        threading.Thread(
            target=self._send_program,
            args=(proc.stdin, program),
            daemon=True,
            name="files-record-give",
        ).start()
        mark = f"{split} ".encode("ascii")
        head = bytearray()
        rest = Spool(
            self.record.dir / "spool",
            f"live.{os.getpid()}.{token}.raw",
        )
        split_at: list[int] = []
        seen = threading.Event()

        def drain() -> None:
            try:
                while chunk := proc.stdout.read1(65536):
                    if seen.is_set():
                        rest.extend(chunk[: max(0, OUTPUT_BYTES - len(rest))])
                        continue
                    head.extend(chunk)
                    at = head.find(mark)
                    end = head.find(b"\n", at) if at >= 0 else -1
                    if end >= 0:
                        rest.extend(head[end + 1 :])
                        del head[end + 1 :]
                        split_at.append(at)
                        seen.set()
                    elif len(head) > LOOK_BYTES:
                        del head[LOOK_BYTES:]
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=drain, daemon=True, name="files-record-read")
        reader.start()
        return reader, seen, head, split_at, rest

    def _send_program(self, pipe, program: bytes) -> None:
        """The existing sender also counts the round while the step may be waiting."""
        try:
            pipe.write(program)
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError, ValueError):
                pipe.close()
        self._count()

    def _start_collection(self, ride) -> None:
        self.thread.start()
        if isinstance(ride, Ride):
            ride.launched = True

    @staticmethod
    def _step_result(proc, reader, head, split_at, token, timeout, started, deadline):
        """The step's answer, exactly as SshShell.run would give it (or the
        MachineUnreachable it would raise, returned here to be raised)."""
        text = bytes(head[:split_at[0]] if split_at else head).decode("utf-8", errors="replace")
        said, reached, output = text.partition(f"{token}\n")
        timed_out = not split_at and reader.is_alive() and time.monotonic() >= deadline
        if not reached:
            said = one_line(said, 300)
            if timed_out:
                return MachineUnreachable(f"no answer from the machine within "
                                          f"{time.monotonic() - started:.0f} seconds"
                                          + (f" ({said})" if said else ""))
            code = proc.poll()
            return MachineUnreachable(said or f"ssh ended with code {code}, saying nothing")
        if split_at:
            line = bytes(head[split_at[0]:]).decode("ascii", "replace").split()
            try:
                return ShellResult(output, int(line[1]), False)
            except (IndexError, ValueError):
                return ShellResult(output, None, False)
        if timed_out:
            return ShellResult(output, None, False, held_open=True)
        try:
            code = proc.wait(KILL_AFTER)
        except subprocess.TimeoutExpired:
            code = None
        if code in TIMEOUT_CODES and time.monotonic() - started >= timeout:
            return ShellResult(output, None, True)
        return ShellResult(output, code, False)

    def _finish(self, proc, reader, rest, since, copying, ride, launched, deadline,
                token: Optional[str] = None, asked: Optional[float] = None) -> None:
        """The round's thread: wait for the rest of the answer, end it at once when a round
        may no longer run, then write it into the record. Never raises."""
        why_not = None
        cut = False
        self._count()
        try:
            while reader.is_alive():
                reader.join(0.25)
                why_not = self._ended(ride, launched, deadline)
                if why_not and reader.is_alive():
                    _kill(proc)

                    cut = time.monotonic() < deadline
                    break
            try:
                proc.wait(KILL_AFTER)
            except subprocess.TimeoutExpired:
                _kill(proc)
            if token is not None:
                self._ran(token, cut)
                token = None
            if why_not:
                if why_not in STOPPING:


                    self._say(f"a round was ended part way ({why_not}); nothing of it was kept")
                    self._count("stopped")
                else:
                    self._lost(f"ended part way ({why_not}); nothing of it was kept", "not_kept")
                return
            self._take_in(rest, since, copying, ride, asked)
        except Exception as e:
            self._intake_failed(e)
        finally:
            if token is not None:
                self._ran(token, cut)
            for pipe in (proc.stdout,):
                try:
                    pipe.close()
                except Exception:
                    pass
            self._busy.release()

    def _ended(self, ride, launched: float, deadline: float) -> Optional[str]:
        try:
            if time.monotonic() >= deadline:
                return "its time was up"
            if not ride():
                return "the harness is stopping"
            why_not = blocked(self.s, self._final)
            if why_not:
                return why_not
            if self._final:
                return None
            state, since = live_state(self.s)
            if state in ENDS_A_ROUND and since > launched:
                return f"the loop is now {state}"
        except Exception as e:
            return f"{type(e).__name__}: {e}"
        return None

    def _say(self, text: str) -> None:
        try:
            self.log(_esc(text, 2000))
        except Exception:
            pass

    def _lost(self, reason: str, kind: Optional[str]) -> None:
        """A round not made or not kept: said in the host log and counted in the record's state
        (Record.note_lost; `kind` among the rounds' counts, None for one that may not have
        fallen due), so the owner is told and the next is tried only RETRY_SECONDS later.
        Never raises."""
        self._say(f"a round {reason}")
        kinds = self._take_owed()
        if kind is not None:
            kinds[kind] = kinds.get(kind, 0) + 1
        self.record.note_lost(reason, self.clock(), kinds)

    def _owe(self, kind: str) -> None:
        with self._owed_lock:
            self._owed[kind] += 1

    def _take_owed(self) -> dict:
        with self._owed_lock:
            kinds = dict(self._owed)
            self._owed.clear()
        return kinds

    def _count(self, kind: Optional[str] = None) -> None:
        """The counts owed, and `kind`, written into the record's state in one transaction (the
        round's own thread). One that cannot be written is said in the host log and kept to be
        written with the next. Never raises."""

        with self._count_lock:
            kinds = self._take_owed()
            if kind is not None:
                kinds[kind] = kinds.get(kind, 0) + 1
            if not kinds:
                return
            error = self.record.count(kinds, self.clock())
            if error is not None:
                with self._owed_lock:
                    self._owed.update(kinds)
                self._say(
                    f"the rounds' counts could not be written into record.db ({error}); kept "
                    f"to be written with the next"
                )

    def _started_at(self) -> Optional[float]:
        """When the model's machine now running was started (`machine_started`), or None. Never
        raises."""
        try:
            started = self.machine_started() if self.machine_started is not None else None
            return float(started) if started is not None else None
        except Exception:
            return None

    def _behind(self) -> bool:
        """Whether a round's answer is still being taken in (asked of record.db once, then
        known from the passes). Never raises."""
        if self._unconfirmed is not None:
            return True
        if self._pending is None:
            try:
                self._pending = self.record.pending()
            except Exception:

                return True
        return bool(self._pending)

    def _catching_up(self, ride) -> bool:
        """The PC is behind (a round's answer not yet taken in whole): no round is made on the model's
        machine; a pass of at most PASS_SECONDS takes in more of the pending one, in the round's
        thread, while the step goes on with its plain look. Whether so (the lock `_busy` is
        then the pass's to let go of)."""
        if not self._behind():
            return False
        self._final = bool(getattr(ride, "final", False))
        try:
            self.thread = threading.Thread(target=self._catch_up, args=(ride,), daemon=True,
                                           name="files-record")
            self.thread.start()
        except Exception as e:
            self._busy.release()
            self._say(f"not taken in further: {type(e).__name__}: {e}")
        return True

    @contextlib.contextmanager
    def _record_lock(self, seconds: float):
        """A close error after the protected work returned cannot change its outcome."""
        finished = False
        try:
            with file_lock(self.record.dir / "record.lock", seconds) as held:
                yield held
                finished = True
        except OSError as e:
            if not finished:
                raise
            self._say(f"closing the record lock failed: {type(e).__name__}: {_esc(e)}")

    def _catch_up(self, ride) -> None:
        self._count()
        try:
            with self._record_lock(0.5) as had:
                if had:
                    self._pass(ride)
        except Exception as e:
            self._say(f"a round failed: {type(e).__name__}: {e}")
        finally:
            self._busy.release()

    def _pass(self, ride) -> str:
        """One pass (Record.work): at most PASS_SECONDS, ended at its next slice by a stop of
        any kind, the PC switch, an emergency stop or the ride's end (what was done is kept)."""
        final = self._final

        def go_on() -> bool:
            try:
                return bool(ride()) and blocked(self.s, final) is None
            except Exception:
                return False
        until = time.monotonic() + PASS_SECONDS
        if self._unconfirmed is not None and not self._confirm_begin():
            self._lost("its answer was not entered in the record", "not_kept")
        what = self.record.work(until, go_on, say=self._say)
        self._pending = what != "done"
        return what

    def _intake_failed(self, error: Exception) -> None:
        reason = f"{type(error).__name__}: {_esc(error)}"
        if self._unconfirmed is not None:
            self._say(f"a round's outcome is not yet known ({reason})")
        else:
            self._lost(f"failed: {reason}; nothing of it was kept", "not_kept")

    def _confirm_begin(self) -> bool:
        """Check under record.lock before deciding whether to count a failed begin as lost."""
        job = self.record.job()
        if job is None:

            db = self.record._connect()
            try:
                job = self.record._read_job(db)
            finally:
                db.close()
        confirmed = job is not None and job["spool"] == self._unconfirmed.name
        if not confirmed:
            with self._owed_lock:
                self._owed.update(self.record.begin_counts)
        self.record.begin_counts = {}
        self._unconfirmed = None
        return confirmed

    def _take_in(self, rest: "Spool", since, copying, ride,
                 asked: Optional[float] = None) -> None:
        """The round's answer, whole in its spool file: entered as the round to be taken in,
        then a first pass; the rest at the next looks (`_catching_up`). `asked`: this PC's time
        before the round ran on the model's machine."""
        path = rest.close()
        if path is None:
            self._lost(f"its answer could not be kept on this PC ({_esc(rest.error)}); nothing "
                       f"of it was kept", "not_kept")
            return
        started = self._started_at()
        with self._record_lock(5) as had:
            if not had:
                _unlink(path)
                self._lost("the record was busy; this round was not kept", "not_kept")
                return


            self.record.begin_counts = self._take_owed()
            try:
                self.record.begin(path, self.clock(), self.s.shown_timezone, since, copying,
                                  machine_started=started, began=asked)
            except Exception:
                self._pending = None
                self._unconfirmed = path
                if not self._confirm_begin():
                    raise
            self._pending = True
            try:
                self._pass(ride)
            except Exception as e:

                self._say(f"a round's first pass failed ({type(e).__name__}: {_esc(e)})")
















PASS_SECONDS = 3.0
SLICE_SECONDS = 0.2
SLICE_REST = 0.05
STOP_LOOK = 0.05
SCAN_LINES = 1_000
RETRY_SECONDS = 120

END_RESERVE = 0.3
FAILS_MAX = 3
CHUNK = 1 << 20
BATCH = 400
LINE_MAX = 4 << 20
MIGRATE_BYTES = 2_000_000
MIGRATE_DECODED = 8_000_000
KNOWN_MAX = 1_000
HISTORY_BATCH = 2_000
DB = "record.db"






HEX64 = re.compile(r"[0-9a-f]{64}")
_INT = re.compile(rb"-?[0-9]{1,20}")
_OCT = re.compile(rb"[0-7]{1,7}")
_STAMP = re.compile(rb"-?[0-9]{1,12}(\.[0-9]{1,10})?")
ENTRY_MAX = 16_384

BATCH_BYTES = 512_000
FETCH_BYTES = 1_000_000
READS_BYTES = 4_000_000
UNREAD_MAX = 1_000
BROWSER_MAX = 8
BROWSER_BUDGET = 2 * BROWSER_CAP
NOT_KEPT_SAID = 20



DUE_MAX = 4 * BROWSER_MAX
KEPT_DUE_MAX = 4 * BROWSER_MAX
WAITING_MAX = 256
HELD_SAID = 5
HISTORY_KEPT = 4 * BROWSER_MAX
REFUSED_SAID = 20
COPY_REF = "record.db#"
B64 = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS entries(k TEXT PRIMARY KEY, sig TEXT, rec TEXT, t TEXT, parent TEXT,
                                   ct REAL, seen INTEGER);
CREATE INDEX IF NOT EXISTS entries_parent ON entries(parent);
CREATE TABLE IF NOT EXISTS copies(id INTEGER PRIMARY KEY, key INTEGER, sha TEXT, data BLOB);
CREATE INDEX IF NOT EXISTS copies_key ON copies(key);
CREATE TABLE IF NOT EXISTS job(id INTEGER PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS job_read(k TEXT PRIMARY KEY, v TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS job_events(seq INTEGER PRIMARY KEY, e TEXT);
CREATE TABLE IF NOT EXISTS job_marks(kind TEXT, p TEXT, PRIMARY KEY(kind, p));
CREATE TABLE IF NOT EXISTS missed_halves(p TEXT PRIMARY KEY, kept INTEGER);
-- The round each entry was last listed in, by the entry's rowid: apart from the entries, so a round
-- in which nothing changed does not write every entry's whole record again.
CREATE TABLE IF NOT EXISTS seen(id INTEGER PRIMARY KEY, round INTEGER);
INSERT OR IGNORE INTO seen SELECT rowid, seen FROM entries;
COMMIT;
"""
MADE = frozenset(re.findall(r"IF NOT EXISTS (\w+)", SCHEMA))
ADDED = {"missed_halves", "seen", "entries_parent", "copies_key"}
PHASE_WORDS = {"index": "its answer is being checked",
               "files": "the files it read are being taken in",
               "list": "its listing is being compared with the record",
               "gone": "what was deleted is being worked out",
               "history": "the browser history is being read",
               "listing": "the day's full listing is being written",
               "finish": "its events are being written",
               "publish": "its events are being written"}
FAILED_IN = {"list": "comparing its listing", "gone": "working out what was deleted",
             "history": "reading the browser history", "listing": "writing the day's listing"}


def _spool_name(stored: str, pattern: str = r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.raw") -> str:
    """Only the leaf belongs to a job. Never probe the parent saved by an older build."""
    if not isinstance(stored, str):
        raise ValueError("invalid spool name")
    path = PureWindowsPath(stored)
    if (
        (stored != path.name and path.parent.name != "spool")
        or ".." in path.parts
        or not re.fullmatch(pattern, path.name)
        or PureWindowsPath(path.name).is_reserved()
    ):
        raise ValueError("invalid spool name")
    return path.name


def _check_spool(path: Path, *, directory: bool = False) -> None:
    """Reject redirection, including links to another record's scratch files."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("redirected spool path")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("invalid spool directory")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("invalid spool file")


class Spool:
    """A round's answer as it arrives (Rider._ride's reader), written to a file of the record's
    spool folder; never held whole in memory. Opened at the first bytes; a file that cannot be
    written keeps nothing (the round is then not kept). Never raises."""

    def __init__(self, folder: Path, name: str):
        self.path = Path(folder) / name
        self.n = 0
        self.f = None
        self.error: Optional[str] = None
        if self.path.parent != Path(folder):
            self.error = "invalid spool path"

    def _open(self):
        """Create a fresh answer, held across chunks until close."""
        _spool_name(self.path.name)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _check_spool(self.path.parent, directory=True)
        return self.path.open("xb", buffering=CHUNK)

    def extend(self, data) -> None:
        if not data or self.error:
            return
        try:
            if self.f is None:
                self.f = self._open()
            self.f.write(data)
            self.n += len(data)
        except (OSError, ValueError) as e:
            self.error = f"{type(e).__name__}: {e}"

    def __len__(self) -> int:
        return self.n

    def close(self) -> Optional[Path]:
        """Flushed to the disk and closed (once); its path, or None when nothing was kept."""
        try:
            if self.f is None:
                if self.error:
                    return None
                self.f = self._open()
            with self.f:
                self.f.flush()
                os.fsync(self.f.fileno())
        except (OSError, ValueError) as e:
            self.error = self.error or f"{type(e).__name__}: {e}"
        return None if self.error else self.path


class Record:
    def __init__(self, folder: Path, say: Callable[[str], None] | None = None):
        self.dir = Path(folder)
        self._say_fn = say
        self.begin_counts: dict = {}

    def ensure(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        return self.dir


    def _takeover_due(self, db=None) -> bool:
        """Whether a record of the earlier form is still to be taken over (Record._migrate)."""
        if db is None and (self.dir / DB).exists():
            return False
        if db is not None and db.execute(
                "SELECT 1 FROM meta WHERE k = 'state'").fetchone() is not None:
            return False
        return (self.dir / "state.json").exists() or (self.dir / "latest.json.gz").exists()

    def _connect(self, readonly: bool = False,
                 takeover: bool = True) -> Optional[sqlite3.Connection]:
        """record.db, made if need be. `takeover` False (a write from the step's own thread):
        None while a record of the earlier form is still to be taken over, which only a round's
        thread does (begin, work)."""
        path = self.dir / DB
        if not readonly and not takeover and self._takeover_due():
            return None
        if readonly:
            if not path.exists():
                return None
            db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2.0,
                                 isolation_level=None)
            try:
                db.execute("PRAGMA query_only=1")
                if self._lacks(db) - ADDED:
                    db.close()
                    return None
            except BaseException:
                db.close()
                raise
            return db
        fresh = not path.exists()
        self.ensure()
        db = sqlite3.connect(path, timeout=2.0, isolation_level=None)
        try:
            lacks = self._lacks(db)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("PRAGMA cache_size=-8000")




            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("PRAGMA journal_size_limit=4194304")
            if lacks:
                db.executescript(SCHEMA)
            if fresh or db.execute("SELECT 1 FROM meta WHERE k = 'state'").fetchone() is None:
                if not takeover and self._takeover_due(db):
                    db.close()
                    return None
                self._migrate(db)
            elif takeover and (self.dir / "latest.json.gz").exists():
                try:
                    os.replace(self.dir / "latest.json.gz",
                               self.dir / "latest-before-record-db.json.gz")
                except OSError:
                    pass
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _lacks(db) -> frozenset:
        """What of SCHEMA is not there. A database that holds something and lacks a table every
        record has is refused: it is left as it is."""
        kinds = dict(db.execute("SELECT name, type FROM sqlite_master"))
        lacks = MADE - kinds.keys()
        if lost := sorted(lacks - ADDED):
            for name in (name for name, kind in kinds.items() if kind == "table"):
                if db.execute(
                    'SELECT 1 FROM "{}" LIMIT 1'.format(name.replace('"', '""'))
                ).fetchone():
                    raise RecordIncomplete(
                        f"{DB} holds data but lacks {', '.join(lost)}. It is kept as it is and "
                        "nothing is added to it. To begin a new record, move it to another folder"
                    )
        return lacks

    def _initial_state(self) -> dict:
        """Only a missing state file is empty before takeover. Never replace unreadable data."""
        try:
            state = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(state, dict):
            raise ValueError("state.json does not contain a files record state")
        return state

    def _migrate(self, db: sqlite3.Connection) -> None:
        """Once per record: what a record kept in the earlier form (state.json, latest.json.gz,
        copies/ab/<sha256>) taken over. The listing is taken over only up to MIGRATE_BYTES (it is
        decoded whole); a larger one is left as it was, and the next round lists afresh (nothing
        is called new in it), with a note saying so. The earlier copies stay where they are."""
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT 1 FROM meta WHERE k = 'state'").fetchone() is not None:
                db.execute("ROLLBACK")
                return
            state = self._initial_state()
            latest = self.dir / "latest.json.gz"
            moved = False
            if latest.exists():
                size = latest.stat().st_size
                raw = b""
                if size <= MIGRATE_BYTES:
                    with gzip.open(latest, "rb") as f:
                        raw = f.read(MIGRATE_DECODED + 1)
                if size <= MIGRATE_BYTES and len(raw) <= MIGRATE_DECODED:
                    old = json.loads(raw).get("entries", {})
                    del raw
                    _write_entries(
                        db,
                        [
                            _row(k, r)
                            for k, r in old.items()
                            if isinstance(r, dict) and isinstance(k, str)
                        ],
                    )
                    del old
                else:
                    state["baseline"] = False
                    state.setdefault("notes", []).append(
                        f"the record's earlier listing (latest.json.gz, {size:,} bytes "
                        f"compressed) was too "
                        f"large to take over at once; this round lists afresh: nothing in it is "
                        f"called new")
                moved = True
            db.execute("INSERT OR REPLACE INTO meta VALUES ('state', ?)", (json.dumps(state),))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        if moved:
            try:
                os.replace(latest, self.dir / "latest-before-record-db.json.gz")
            except OSError:
                pass

    def state(self) -> dict:
        try:
            db = self._connect(readonly=True)
        except sqlite3.Error:
            db = None
        if db is None:
            try:
                return self._initial_state()
            except (OSError, ValueError):
                return {}
        try:
            row = db.execute("SELECT v FROM meta WHERE k = 'state'").fetchone()
            return json.loads(row[0]) if row else self._initial_state()
        except (sqlite3.Error, OSError, ValueError):
            return {}
        finally:
            db.close()

    @staticmethod
    def _get_state(db) -> dict:
        row = db.execute("SELECT v FROM meta WHERE k = 'state'").fetchone()
        return json.loads(row[0]) if row else {}

    @staticmethod
    def _put_state(db, state: dict) -> None:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('state', ?)", (json.dumps(state),))

    def _storage_error(self, what: str, error: Exception) -> None:
        if self._say_fn:
            with contextlib.suppress(Exception):
                self._say_fn(f"{what}: {type(error).__name__}: {_esc(error)}")

    def _mirror(self, state: dict, *, primary: bool = False) -> None:
        """Save state.json. Before takeover a failed primary write needs fallback accounting."""
        try:
            _write_atomic(self.dir / "state.json", json.dumps(state, indent=1).encode("utf-8"))
        except OSError as error:
            self._storage_error("writing state.json failed", error)
            if primary:
                raise

    def _save_state(self, state: dict, keys=None) -> None:
        """Values of `state` saved (only `keys` of it, when given, into the state as it is in the
        record now: nothing else is overwritten). While a record of the earlier form is still to
        be taken over, into its state.json, which the takeover reads."""
        db = self._connect(takeover=False)
        if db is None:
            self._merge_old(state, keys)
            return
        try:
            db.execute("BEGIN IMMEDIATE")
            now = self._get_state(db) if keys is not None else {}
            now.update({k: state[k] for k in keys if k in state} if keys is not None else state)
            self._put_state(db, now)
            db.execute("COMMIT")
        finally:
            db.close()
        self._mirror(now)

    def _merge_old(self, values: dict, keys=None) -> None:
        old = self._initial_state()
        old.update({k: values[k] for k in keys if k in values} if keys is not None else values)
        self._mirror(old)

    def held(self, state: dict) -> int:
        """What the record holds that grows with what the model does, in bytes: its text copies (as
        counted when kept), the latest copies of the model's browser histories, its events and its
        listings. An unreadable size cannot establish room for more copies."""
        total = int(state.get("copied_bytes", 0) or 0)
        for folder, pattern in (("browser", "*"), ("record", "*.jsonl"), ("listings", "*.json.gz")):
            try:
                files = os.scandir(self.dir / folder)
            except FileNotFoundError:
                continue
            with files:
                for entry in files:
                    if fnmatch.fnmatch(entry.name, pattern):
                        total += Path(entry.path).stat().st_size
        return total

    def job(self) -> dict | None:
        """None only for a missing database or row. Cleanup needs a definite answer."""
        db = self._connect(readonly=True)
        if db is None:
            return None
        try:
            return self._read_job(db)
        finally:
            db.close()

    @staticmethod
    def _read_job(db) -> dict | None:
        rows = db.execute("SELECT id, v FROM job LIMIT 2").fetchall()
        if not rows:
            return None
        (jid, raw), *others = rows
        job = json.loads(raw)
        if (
            others
            or not isinstance(job, dict)
            or not _is_whole(job.get("id"))
            or job["id"] != jid
            or jid <= 0
        ):
            raise ValueError("incomplete files record job")
        job["spool"] = _spool_name(job.get("spool"))
        return job

    def pending(self) -> bool:
        return self.job() is not None

    def entries(self) -> dict:
        """Every entry the record holds now, by key (tests and the owner; whole in memory)."""
        db = self._connect(readonly=True)
        if db is None:
            return {}
        try:
            return {k: json.loads(rec) for k, rec in db.execute("SELECT k, rec FROM entries")}
        finally:
            db.close()

    def copy_bytes(self, ref: str) -> bytes:
        """The bytes of a kept copy, by the reference an event gives ("copy")."""
        old = re.fullmatch(r"copies/([0-9a-f]{2})/([0-9a-f]{64})", ref)

        short = ref.startswith(COPY_REF) and re.fullmatch(
            "[0-9a-f]{%d,63}" % REF_SHOWN, ref[len(COPY_REF):]) is not None
        if not (ref.startswith(COPY_REF) and HEX64.fullmatch(ref[len(COPY_REF):])) and not (
                old and old.group(2).startswith(old.group(1))) and not short:
            raise FileNotFoundError(f"not a copy's reference: {_esc(ref, 100)}")
        if ref.startswith(COPY_REF):
            db = self._connect(readonly=True)
            if db is None:
                raise FileNotFoundError(ref)
            sha = ref[len(COPY_REF):]
            try:

                shas = sorted({s for (s,) in db.execute(
                    "SELECT sha FROM copies WHERE key = ? AND substr(sha, 1, ?) = ? LIMIT ?",
                    (_copy_key(sha), len(sha), sha, AMBIGUOUS_SAID + 1))})
                if len(shas) > 1:
                    raise AmbiguousRef(ref, [COPY_REF + s for s in shas])
                row = db.execute("SELECT data FROM copies WHERE key = ? AND sha = ?",
                                 (_copy_key(sha), shas[0])).fetchone() if shas else None
            finally:
                db.close()
            if row is None:
                raise FileNotFoundError(ref)
            data = _unpacked(bytes(row[0]), shas[0])
            if data is None:
                raise OSError("the kept copy is damaged")
            return data
        return (self.dir / "copies" / old.group(1) / old.group(2)).read_bytes()

    def _last_written(self, folder: Path) -> int:
        """The highest event number already in the record's files (the newest day's file,
        read from its end)."""
        days = sorted(folder.glob("*.jsonl"))
        return _last_n(days[-1]) if days else 0

    def clean_leftovers(self, db) -> int:
        """Half-written files (`_write_atomic`'s .tmp) left by a round that was ended by a
        kill, of any process but this one, removed (once per record and process, at its first
        round); and, every time, a spool or temporary file of the record that belongs to no
        round being taken in. How many."""
        removed = 0
        job = self._read_job(db)
        spool = self.dir / "spool"
        _check_spool(spool, directory=True)
        files = list(spool.glob("*"))
        for path in files:
            _check_spool(path)
        if self.dir not in _CLEANED:
            _CLEANED.add(self.dir)
            mine = f".{os.getpid()}."
            for pattern in ("*.tmp", "*/*.tmp", "copies/*/*.tmp"):
                for path in self.dir.glob(pattern):
                    if mine not in path.name:
                        removed += _unlink(path)
        keep = set()
        if job is not None:
            keep.add(job["spool"])
        for path in files + list((self.dir / "listings").glob("*.part-*")):
            name = path.name
            if name in keep or (job is not None and (name.startswith(f"{job['id']}-")
                                                     or name.endswith(f".part-{job['id']}"))):
                continue
            removed += _unlink(path)
        return removed


    def begin(self, spool: Path, now: float, tz: str = "UTC", since: Optional[str] = None,
              copying: bool = True, machine_started: Optional[float] = None, *,
              began: Optional[float] = None) -> int:
        """Enter a round's answer (its spool file, whole) as the round to be taken in. Its
        number. `machine_started`: when the model's machine now running was started, by this PC's clock
        (Rider.machine_started), for the round's note (_p_finish). `began`: this PC's time
        before the round ran on the model's machine (default `now`: an answer already whole, as in
        tests)."""
        spool = Path(spool)
        if spool.parent != self.dir / "spool":
            raise ValueError("answer outside the record spool")
        name = _spool_name(spool.name)
        _check_spool(spool.parent, directory=True)
        _check_spool(spool)
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM job").fetchone() is not None:
                db.execute("ROLLBACK")
                raise RuntimeError("a round is still being taken in")
            state = self._get_state(db)
            jid = int(state.get("rounds", 0)) + 1
            had_old = db.execute("SELECT 1 FROM entries LIMIT 1").fetchone() is not None
            start_held = self.held(state)
            j = {
                "id": jid,
                "spool": name,
                "at": float(now),
                "tz": tz,
                "began": float(now if began is None else min(float(began), float(now))),
                "since": state.get("since") if since is None else since,
                "copying": bool(copying) and start_held < COPIES_MAX,
                "start_held": start_held,
                "prev_round": state.get("last_round"),
                "prev_began": state.get("last_began", state.get("last_round")),
                "baseline": bool(state.get("baseline")),
                "had_old": had_old,
                "phase": "index",
                "passes": 0,
                "size": spool.stat().st_size,
                "c": dict.fromkeys(
                    (
                        "entries",
                        "appeared",
                        "changed",
                        "deleted",
                        "read",
                        "kept",
                        "carried",
                        "visit",
                        "download",
                    ),
                    0,
                ),
                "older_n": 0,
                "older": [],
                "browser": [],
                "waiting": _waiting_of(state.get("browser_waiting")),
                "old_copies": (self.dir / "copies").is_dir(),
                "machine_started": machine_started,
            }
            db.execute("INSERT INTO job VALUES (?, ?)", (jid, json.dumps(j)))
            if self.begin_counts:
                self._count_round(state, self.begin_counts, now)
                self._put_state(db, state)
            db.execute("DELETE FROM job_read")
            db.execute("DELETE FROM job_events")
            db.execute("DELETE FROM job_marks")
            db.execute("COMMIT")
            self.begin_counts = {}
            return jid
        finally:
            db.close()

    def work(self, until: float, go_on: Callable[[], bool] = lambda: True,
             rest: float = SLICE_REST, say: Optional[Callable[[str], None]] = None) -> str:
        """Take in the pending round, slice by slice, until it is done ("done"; "done" too when
        none was pending), `until` (time.monotonic) has come ("more"), or `go_on()` is false
        ("stopped"; looked at before every slice). Each slice is one transaction."""
        self.ensure()
        db = self._connect()
        mirror = None
        flush = 0.0
        try:
            self.clean_leftovers(db)
            reserve = min(END_RESERVE, max(0.0, until - time.monotonic()) / 4)
            first = True
            while True:
                j = self._read_job(db)
                if j is None:
                    return "done"
                if not go_on():
                    return "stopped"
                now = time.monotonic()
                if not first and now >= until - reserve:
                    return "more"
                if not first and rest:
                    time.sleep(rest)
                    if not go_on():
                        return "stopped"
                if first:
                    j["passes"] = int(j.get("passes", 0)) + 1
                first = False
                end = min(max(until - reserve, now + 0.01), time.monotonic() + SLICE_SECONDS)



                began = time.monotonic()
                db.execute("PRAGMA wal_checkpoint(PASSIVE)")
                flush = max(flush, time.monotonic() - began)
                if not go_on():
                    return "stopped"
                try:
                    mirror = self._slice(db, j, max(end, time.monotonic() + 0.01), say, go_on)
                except (sqlite3.Error, OSError, MemoryError) as e:
                    self._failed(db, e, say)
                    raise
        finally:




            try:
                if go_on() and until - time.monotonic() > 2 * flush:
                    db.execute("PRAGMA wal_checkpoint(PASSIVE)")
                elif hasattr(sqlite3, "SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE"):
                    db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
            except Exception:
                pass
            db.close()
            if mirror is not None:
                self._mirror(mirror)

    def take(self, body: dict, now: float, tz: str = "UTC", copying: bool = True) -> str:
        """Take one round's answer as parse_round gives it (tests, and an answer already in
        memory) into the record, whole; its summary line."""
        self.ensure()
        folder = self.dir / "spool"
        folder.mkdir(parents=True, exist_ok=True)
        _check_spool(folder, directory=True)
        spool = folder / f"take.{os.getpid()}.{secrets.token_hex(8)}.raw"
        with spool.open("xb") as out:
            out.write(wire(body))
        self.begin(spool, now, tz, copying=copying)
        self.work(float("inf"), rest=0)
        return (self.dir / "log.txt").read_text(encoding="utf-8").splitlines()[-1]

    def _on(self, end: float) -> bool:
        """Whether a slice goes on: before `end`, and (looked at every STOP_LOOK seconds) the
        pass's go_on still true."""
        now = time.monotonic()
        if now >= end:
            return False
        if now >= self._look:
            self._look = now + STOP_LOOK
            try:
                if not self._go():
                    return False
            except Exception:
                return False
        return True

    def _slice(self, db, j: dict, end: float, say, go_on=lambda: True) -> Optional[dict]:
        """One slice of the pending round: its phase's work until `end` (or go_on false), with
        its place, in one transaction. The state written (to be mirrored) when the round was
        finished."""
        self._go, self._look = go_on, time.monotonic() + STOP_LOOK
        self._say_fn = say
        after: list[Callable[[], None]] = []
        db.execute("BEGIN IMMEDIATE")
        try:
            state = self._get_state(db)
            phase = j["phase"]
            try:
                getattr(self, "_p_" + phase)(db, j, state, end, after)
            except (sqlite3.Error, OSError, MemoryError):
                raise
            except Exception as e:
                if phase in ("index", "files"):

                    db.execute("ROLLBACK")
                    self._discard(db, j, f"a round failed: {type(e).__name__}: {_esc(e)}; "
                                         f"nothing of it was kept", say)
                    return None
                if phase in ("finish", "publish"):
                    raise

                j["failed"] = f"{type(e).__name__}: {_esc(e)}"
                j["failed_in"] = FAILED_IN.get(phase, phase)
                j["phase"] = "finish"
                if say:
                    say(f"a round failed part way ({phase}): {type(e).__name__}: {_esc(e)}; "
                        f"what was taken in before it is kept")
            if j["phase"] == "done":
                db.execute("DELETE FROM job")
                db.execute("DELETE FROM job_read")
                db.execute("DELETE FROM job_marks")
                self._put_state(db, state)
                db.execute("COMMIT")
                for act in after:
                    act()
                return state
            db.execute("UPDATE job SET v = ?", (json.dumps(j),))
            self._put_state(db, state)
            db.execute("COMMIT")
        except _GivenUp:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            return None
        except BaseException:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        for act in after:
            act()
        return None

    def _failed(self, db, error: Exception, say) -> None:
        """A slice failed on the disk or the database (it was not kept): counted with the
        round. After FAILS_MAX such passes, discard before comparing or end comparisons
        as cut short. Finishing and publishing must keep retrying since comparisons have
        already changed the listing and there is no way to recreate lost events. Never raises."""
        if isinstance(error, _EventSizeError):
            return
        try:
            db.execute("BEGIN IMMEDIATE")
            j = self._read_job(db)
            if j is None:
                db.execute("ROLLBACK")
                return
            if j["phase"] in ("finish", "publish"):
                db.execute("ROLLBACK")
                return
            j["errors"] = int(j.get("errors", 0)) + 1
            why = f"{type(error).__name__}: {error}"
            if j["errors"] < FAILS_MAX:
                db.execute("UPDATE job SET v = ?", (json.dumps(j),))
                db.execute("COMMIT")
                return
            if j["phase"] in ("list", "gone", "history", "listing"):
                j.update(failed=f"{FAILS_MAX} times, {_esc(why)}",
                         failed_in=FAILED_IN.get(j["phase"], j["phase"]), phase="finish")
                db.execute("UPDATE job SET v = ?", (json.dumps(j),))
                db.execute("COMMIT")
                if say:
                    say(f"a round failed part way ({FAILS_MAX} times): {why}; what was taken in "
                        f"before it is kept")
                return
            db.execute("ROLLBACK")
            self._discard(db, j, f"a round failed {FAILS_MAX} times ({j['phase']}): {why}; "
                                 f"nothing more of it is kept", say)
        except Exception:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass

    def _refuse(self, j: dict, what: str, raw) -> None:
        """Something of the round's answer not of the form the model's machine's program writes:
        refused (left out), counted with the round, the first REFUSED_SAID said in the host log,
        escaped."""
        j["refused"] = int(j.get("refused", 0)) + 1
        if j["refused"] <= REFUSED_SAID and self._say_fn:
            self._say_fn(f"refused from the round's answer: {what}: {_esc(raw)}")

    def note_lost(self, reason: str, now: float, kind=None) -> None:
        """A round not made or not kept (Rider._lost), counted in the state (`kind`, one of
        COUNTED, also among the rounds' counts: Record.count). When record.db cannot be written
        (once it went to the host log only), kept beside it in LOST_ASIDE,
        which the owner's view reads and the next write of the state takes in. Never raises."""
        committed = False
        try:
            db = self._connect(takeover=False)
            if db is None:
                state = self._initial_state()
                _take_aside(state, self.aside())
                _lost_in(state, reason, now)
                _counted(state, kind, now)
                self._mirror(state, primary=True)
                return
            try:
                db.execute("BEGIN IMMEDIATE")
                state = self._get_state(db)
                _take_aside(state, self.aside())
                _lost_in(state, reason, now)
                _counted(state, kind, now)
                self._put_state(db, state)
                db.execute("COMMIT")
                committed = True
            finally:
                db.close()
            self._mirror(state)
        except Exception as e:
            if committed:
                self._storage_error("error after recording a lost round in record.db", e)
            else:
                self._put_aside(reason, now, kind, e)

    def _read_aside(self) -> dict:
        """Only a missing file allows the writer to start fresh cumulative counts."""
        try:
            stream = (self.dir / LOST_ASIDE).open("rb")
        except FileNotFoundError:
            return {}
        with stream:
            size = os.fstat(stream.fileno()).st_size
            if size > ASIDE_BYTES:
                raise ValueError("fallback exceeds its size limit")
            data = stream.read(ASIDE_BYTES)
            if len(data) != size:
                raise OSError("fallback size changed while reading")
        aside = json.loads(data.decode("utf-8"))
        if (
            not isinstance(aside, dict)
            or not isinstance(aside.get("lost"), dict)
            or not _int(aside["lost"].get("count"))
            or not isinstance(aside.get("kinds", {}), dict)
        ):
            raise ValueError("incomplete fallback record")
        return aside

    def aside(self, *, warnings: list[str] | None = None) -> dict:
        """The rounds lost while record.db could not be written (LOST_ASIDE): {"lost": as in
        the state, "kinds": counts by kind, "first_due": first count time when known,
        "why": the last error}. Empty when none. Never raises."""
        try:
            return self._read_aside()
        except (OSError, ValueError, RecursionError) as error:
            if warnings is not None:
                warnings.append(
                    f"{LOST_ASIDE} could not be read ({_esc(error)}). "
                    "Round counts may be incomplete."
                )
            else:
                self._storage_error(f"reading {LOST_ASIDE} failed", error)
            return {}

    def _put_aside(self, reason: str, now: float, kind, error: Exception) -> None:
        try:
            with _ASIDE_LOCK:
                aside = self._read_aside()
                kinds = aside.setdefault("kinds", {})
                incoming = _kinds(kind)
                if _int(kinds.get("due")):

                    previous = _as_time((aside.get("lost") or {}).get("last"))
                    if math.isfinite(previous):
                        aside.setdefault("first_due", previous)
                elif "due" in incoming:
                    aside["first_due"] = now
                _lost_in(aside, reason, now)
                for k, n in incoming.items():
                    kinds[k] = _int(kinds.get(k)) + n
                aside["why"] = _plain(f"{type(error).__name__}: {_esc(error)}", 300)
                self.ensure()
                data = json.dumps(aside).encode("utf-8")
                if len(data) > ASIDE_BYTES:
                    raise ValueError("updated fallback exceeds its size limit")
                _write_atomic(self.dir / LOST_ASIDE, data)
        except Exception as problem:
            self._storage_error(f"round loss was not saved in {LOST_ASIDE}", problem)

    def _count_round(self, state: dict, kind, now: float) -> None:

        if not isinstance(state.get("counts"), dict):
            _take_aside(state, self.aside())
        _counted(state, kind, now)

    def count(self, kind, now: float) -> Optional[str]:
        """Rounds' outcomes (or their falling due) counted in the state's "counts", so the
        owner's view can give every round that fell due with what became of it
        (rounds that fell due were once not logged): `kind` a kind of COUNTED, or kinds
        with their numbers, in one transaction. Never raises: None, or why it could not be
        written (Rider._count says it in the host log and keeps them to be written)."""
        committed = False
        try:
            db = self._connect()
            try:
                db.execute("BEGIN IMMEDIATE")
                state = self._get_state(db)
                self._count_round(state, kind, now)
                self._put_state(db, state)
                db.execute("COMMIT")
                committed = True
            finally:
                db.close()
            return None
        except Exception as e:
            if committed:
                self._storage_error("closing record.db after recording the counts failed", e)
                return None
            return f"{type(e).__name__}: {_esc(e)}"

    def _discard(self, db, j: dict, why: str, say) -> None:
        db.execute("BEGIN IMMEDIATE")
        state = self._get_state(db)
        _lost_in(state, f"thrown away: {why}", time.time())
        _counted(state, "not_kept")
        self._put_state(db, state)
        db.execute("DELETE FROM job")
        db.execute("DELETE FROM job_read")
        db.execute("DELETE FROM job_events")
        db.execute("DELETE FROM job_marks")
        db.execute("COMMIT")
        _unlink(self.dir / "spool" / j["spool"])
        if say:
            say(why)


    def _p_index(self, db, j, state, end, after) -> None:
        """Where the listing line begins and ends (checked to be base64 on the way), the
        machine's time, whether the listing is whole, where the files part begins. Lines are
        read with the clock looked at every SCAN_LINES of them and the place kept."""
        with open(self.dir / "spool" / j["spool"], "rb") as f:
            if "ix" not in j:
                j.update(now=0.0, list_at=None, listed=None, files_at=None, ix="head", hdr=0)
            if j["ix"] == "head":
                f.seek(j["hdr"])
                n = 0
                while True:
                    n += 1
                    if n % SCAN_LINES == 0 and not self._on(end):
                        j["hdr"] = f.tell()
                        return
                    line = f.readline(4096)
                    if not line:
                        j["ix"] = "done"
                        break
                    text = line.rstrip(b"\r\n")
                    if text.startswith(b"@@now "):
                        mark = text[6:].strip()
                        if _STAMP.fullmatch(mark) and not mark.startswith(b"-"):
                            j["now"] = float(mark)
                        else:
                            self._refuse(j, "its time", mark)
                    elif text == b"@@list":
                        j["list_at"] = j["scan"] = f.tell()
                        j["ix"] = "line"
                        break
                    elif text == b"@@files":
                        j["files_at"] = f.tell()
                        j["ix"] = "done"
                        break
            if j["ix"] == "line":
                f.seek(j["scan"])
                while self._on(end):
                    at = f.tell()
                    piece = f.read(CHUNK)
                    stop = piece.find(b"\n")
                    if stop >= 0:
                        piece = piece[:stop]
                    if piece.translate(None, B64 + b"\r"):
                        raise ValueError("the listing is not base64")
                    if stop >= 0 or not piece:
                        j["list_end"] = at + (stop if stop >= 0 else len(piece))
                        j["tpos"] = j["list_end"] + (1 if stop >= 0 else 0)
                        j["ix"] = "tail"
                        break
                if j["ix"] == "line":
                    j["scan"] = f.tell()
                    return
            if j["ix"] == "tail":
                f.seek(j["tpos"])
                n = 0
                while True:
                    n += 1
                    if n % SCAN_LINES == 0 and not self._on(end):
                        j["tpos"] = f.tell()
                        return
                    line = f.readline(4096)
                    if not line:
                        break
                    text = line.rstrip(b"\r\n")
                    if text.startswith(b"@@listed "):
                        j["listed"] = text[9:].strip().decode("ascii", "replace")[:20]
                    elif text == b"@@files":
                        j["files_at"] = f.tell()
                        break
                j["ix"] = "done"
            if j["list_at"] is not None:
                length = j["list_end"] - j["list_at"]
                if length:
                    f.seek(j["list_end"] - 1)
                    if f.read(1) == b"\r":
                        length -= 1
                f.seek(j["list_at"] + max(0, length - 2))
                tail = f.read(min(2, length))
                if length % 4:
                    raise ValueError("the listing is cut")
                decoded = length // 4 * 3 - (len(tail) - len(tail.rstrip(b"=")))
                j["list_len"] = length
                j["complete"] = j["listed"] == "0" and decoded <= LIST_BYTES
            else:
                j["list_len"] = 0
                j["complete"] = False
        j["pos"] = j["files_at"]
        j["phase"] = "files"

    def _p_files(self, db, j, state, end, after) -> None:
        """The files the round read (its part after @@files), each kept for the listing's
        phase: its hash, and the bytes of a copy (a long one, a browser's history, in a file of
        the spool folder). Each file is taken whole within a slice."""
        if j.get("pos") is None:

            j["complete"] = False
            j["no_end"] = True
            j["phase"] = "list"
            j.update(off=0, carry="", skip=0)
            return
        if not self._due_browsers(j, end):
            return
        reads: list[tuple] = []
        try:
            self._files_from(db, j, end, reads)
        finally:
            if reads:
                db.executemany("INSERT OR REPLACE INTO job_read VALUES (?, ?, ?)", reads)

    def _due_browsers(self, j: dict, end: float) -> bool:
        """Before any copy is taken in: the browser databases and -wal files the answer's
        files part names (each with the size it claims, at most BROWSER_CAP), at most DUE_MAX,
        in j["due"], so the round can keep first those kept in earlier rounds and a database
        with its -wal (`_may_copy`). Lines are passed over, a long one in pieces, the clock
        looked at every SCAN_LINES lines and between pieces (the place kept). False when the
        slice ended first."""
        if j.get("due_done"):
            return True
        due = j.setdefault("due", {})
        with open(self.dir / "spool" / j["spool"], "rb") as f:
            f.seek(j.get("dpos", j["pos"]))
            n = 0
            while True:
                n += 1
                if n % SCAN_LINES == 0 and not self._on(end):
                    j["dpos"] = f.tell()
                    return False
                line = f.readline(LINE_MAX)
                if not line:
                    break
                if line.startswith(b"@@f ") and line.endswith(b"\n"):
                    size = line[4:].strip()
                    raw = f.readline(LINE_MAX)
                    if not raw.endswith(b"\n"):
                        continue
                    try:
                        path = base64.b64decode(raw.strip(), validate=True)
                    except ValueError:
                        continue
                    if not path or len(path) > ENTRY_MAX or not _INT.fullmatch(size):
                        continue
                    p = _browser_name(named("p", path))
                    waiting = j.get("waiting") or {}
                    if _is_browser(p):



                        seen_b = j.setdefault("named_b", [])
                        if p not in seen_b and (len(seen_b) < WAITING_MAX or p in waiting):
                            seen_b.append(p)



                    if _is_browser(p) and p not in due and (
                            len(due) < DUE_MAX or (len(due) < DUE_MAX + KEPT_DUE_MAX
                                                   and (p in waiting
                                                        or self._browser_copy(p).exists()))):
                        due[p] = _offered_size(f, size)
                    continue
                while not line.endswith(b"\n"):

                    if not self._on(end):
                        j["dpos"] = f.tell()
                        return False
                    line = f.readline(LINE_MAX)
                    if not line:
                        break
        j["due_done"] = True
        j["plan"] = self._plan(j)
        return True

    def browser_requests(self, state, copying=True):
        """Retry both halves during the normal walk. Never open a path from saved state."""
        waiting = _waiting_of(state.get("browser_waiting"))
        bases = dict.fromkeys(p.removesuffix("-wal") for p in waiting)
        retry = {
            _browser_bytes(p): rank
            for rank, base in enumerate(bases)
            for p in (base, base + "-wal")
            if _is_browser(p)
        }
        replace = {}
        if not copying:
            tracked = set(bases).union(state.get("history", {}), _held(state))
            for p in tracked:
                for name in (p, p + "-wal"):
                    if not _is_browser(name):
                        continue
                    try:
                        size = self._browser_copy(name).stat().st_size
                    except OSError:
                        continue
                    replace[_browser_bytes(name)] = min(size, BROWSER_CAP)
        return BrowserRequests(copying, retry, replace)

    def _plan(self, j: dict) -> list:
        """The browser files of this answer (j["due"]) kept first, within the round's
        BROWSER_MAX files and BROWSER_BUDGET bytes (by the sizes the answer claims): a database
        and its -wal together, chosen in turn from those kept in an earlier round (the one kept
        longest ago first, so each is kept in its turn however many others change every round)
        and those never kept (the one waiting longest first, j["waiting"], then in the answer's
        order: a new one is kept in its first round whatever the number of files kept before,
        and one named every round cannot be kept waiting for good by new names each round). One
        that does not fit is passed over."""
        due = {p: size for p, size in (j.get("due") or {}).items() if size >= 0}
        units: dict = {}
        for p in due:
            units.setdefault(p[:-4] if p.endswith("-wal") else p, []).append(p)
        before, new = [], []
        for n, (base, members) in enumerate(units.items()):
            kept = [self._browser_copy(p) for p in members]
            times = []
            for c in kept:
                try:
                    times.append(c.stat().st_mtime_ns)
                except OSError:
                    pass
            if times:
                before.append((max(times), n, base))
            elif j.get("copying", True):
                new.append(base)
        waiting = j.get("waiting") or {}
        order = {b: n for n, b in enumerate(units)}
        new.sort(key=lambda b: (min((waiting[p] for p in units[b] if p in waiting),
                                    default=float("inf")), order[b]))
        queues = [[b for _, _, b in sorted(before)], new]
        plan: list = []
        size = 0
        turn = 0
        while queues[0] or queues[1]:
            queue = queues[turn] if queues[turn] else queues[1 - turn]
            base = queue.pop(0)
            members = units[base]
            more = sum(int(due[p]) for p in members)
            if len(plan) + len(members) <= BROWSER_MAX and size + more <= BROWSER_BUDGET:
                plan += members
                size += more
                turn = 1 - turn
        return plan

    @staticmethod
    def _pair(path: str) -> str:
        """The -wal beside a browser database, or the database beside a -wal."""
        return path[:-4] if path.endswith("-wal") else path + "-wal"

    def _first(self, j: dict) -> set:
        """The browser files of this round's answer kept first: those kept in an earlier round
        (a copy of them is held), and the -wal or database beside one taken in this round."""
        due = j.get("due") or {}
        taken = j.get("browser_in") or []
        return {p for p in due if self._browser_copy(p).exists()} \
            | {self._pair(p) for p in taken if self._pair(p) in due}

    def _files_from(self, db, j, end, reads: list) -> None:
        taken: set = {k for k, _, _ in reads}
        held = 0
        with open(self.dir / "spool" / j["spool"], "rb") as f:
            f.seek(j["pos"])
            if j.get("skip_line") and not self._skip_line(f, j, end):
                return
            cur = None
            while True:
                if cur is None:
                    j["pos"] = f.tell()
                    if not self._on(end):
                        return
                    if held > READS_BYTES:
                        db.executemany("INSERT OR REPLACE INTO job_read VALUES (?, ?, ?)", reads)
                        reads.clear()
                        held = 0
                line = f.readline(LINE_MAX)
                if not line:



                    j["complete"] = False
                    j["no_end"] = True
                    break
                text = line.rstrip(b"\r\n")
                if text.startswith(b"@@f "):
                    raw = f.readline(LINE_MAX).strip()
                    try:
                        path = base64.b64decode(raw or b"")
                    except ValueError:
                        path = b""
                    size = text[4:].strip()
                    j["c"]["read"] += int(_next_marker(f) != b"@@deferred")
                    if not _INT.fullmatch(size) or not path or len(path) > ENTRY_MAX:
                        self._refuse(j, "a file read", text[:64] + b" " + (path or raw)[:200])
                        cur = None
                        continue
                    r = named("p", path)
                    k = key_of(r)
                    if k in taken or db.execute("SELECT 1 FROM job_read WHERE k = ?",
                                                (k,)).fetchone() is not None:

                        self._refuse(j, "a second read of one path", path)
                        cur = None
                        continue
                    taken.add(k)
                    cur = {"k": k, "p": _browser_name(r), "size": int(size), "how": ""}
                elif cur is None:
                    if text.startswith(b"@@resume"):
                        mark = text[len(b"@@resume"):].strip().decode("ascii", "replace")
                        j["next"] = mark if _TIME.fullmatch(mark) else j["since"]
                        j["more"] = True
                        break
                    if text == b"@@done":
                        j["next"] = f"{j['now'] - 2:.6f}" if j["now"] else j["since"]
                        break

                elif text in (b"@@c", b"@@h"):
                    if cur["how"]:


                        self._refuse(j, "a second answer for one file read", cur["p"])
                        cur = None
                        continue
                    cur["how"] = text[2:].decode()
                    if text == b"@@h":
                        body = f.readline(4096).rstrip(b"\r\n")
                        claimed = body[:-3] if body.endswith(b"  -") else body
                        if HEX64.fullmatch(claimed.decode("ascii", "replace")):
                            cur["hc"] = claimed.decode("ascii")
                        else:
                            self._refuse(j, "a reported hash", body[:200])
                            cur["w"] = "noread"
                    elif not self._body(f, j, cur, end):
                        cur = None
                        if j.get("skip_line"):
                            j["pos"] = f.tell()
                            return
                elif text in (b"@@moved", b"@@big", b"@@deferred"):
                    cur["w"] = text[2:].decode()
                    reads.append(self._read_kept(cur))
                    cur = None
                elif text == b"@@db":
                    cur["db"] = True
                elif text.startswith(b"@@rc "):
                    cur["ok"] = text[5:].strip() == b"0"
                    reads.append(self._read_kept(cur))
                    held += len(reads[-1][2] or b"")
                    cur = None
                else:

                    self._refuse(j, "a line not of a file read", text[:100])
                    cur = None
        j["pos"] = None
        j.pop("skip_line", None)
        j["phase"] = "list"
        j.update(off=0, carry="", skip=0)

    def _skip_line(self, f, j: dict, end: float) -> bool:
        """The rest of a refused copy's line passed over, the clock looked at between pieces
        (its place kept). Whether its end was reached."""
        while True:
            piece = f.readline(LINE_MAX)
            if not piece or piece.endswith(b"\n"):
                j.pop("skip_line", None)
                return True
            if not self._on(end):
                j["pos"] = f.tell()
                j["skip_line"] = True
                return False

    def _body(self, f, j: dict, cur: dict, end: float) -> bool:
        """The bytes of a copy: one line of base64 (a long one decoded in pieces into a file of
        the spool folder, hashed on the way), checked on this PC against what the model's machine's
        program sends: at most COPY_CAP (a browser's history: BROWSER_CAP), none while the
        record holds its limit (Settings: copying), at most COPY_BUDGET (and one file) of copies
        a round. A copy over its cap is refused (False; the rest of its line passed over)."""
        browser = _is_browser(cur["p"])
        cap = BROWSER_CAP if browser else COPY_CAP
        line = f.readline(LINE_MAX)
        where = self.dir / "spool" / f"{j['id']}-{j['c']['read']}.bin"
        if line.endswith(b"\n") or len(line) < LINE_MAX:
            text = line.strip()
            if len(text) > (cap // 3 + 1) * 4:
                self._refuse(j, f"a copy longer than {cap:,} bytes", cur["p"])
                return False
            try:


                data = base64.b64decode(text or b"", validate=True)
            except ValueError:
                self._refuse(j, "a copy that is not base64", cur["p"])
                return False
            cur.update(dlen=len(data), sha=hashlib.sha256(data).hexdigest(),
                       keep=self._may_copy(j, cur, len(data), browser, b"\0" in data))
            if cur["keep"] and browser:


                with open(where, "wb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                cur["file"] = where.name
                data = None
            cur["data"] = data if cur["keep"] else None
            return True
        if not browser:
            self._refuse(j, f"a copy longer than {cap:,} bytes", cur["p"])
            j["skip_line"] = True
            return self._skip_line(f, j, end) and False


        keep = self._may_copy(j, cur, 0, True, False)
        digest, n, carry = hashlib.sha256(), 0, b""
        with open(where, "wb") as out:
            while True:
                piece = carry + line.rstrip(b"\r\n")
                cut = len(piece) - len(piece) % 4
                try:
                    data = base64.b64decode(piece[:cut], validate=True)
                except ValueError:
                    carry = b"?"
                    break
                carry = piece[cut:]
                digest.update(data)
                n += len(data)
                if n > cap:
                    break
                if keep and n > cur["room"]:
                    keep = False
                    if cur["p"] in j.get("browser_in", []):
                        j["browser_in"].remove(cur["p"])
                    self._browser_limit(j, cur)
                if keep:
                    out.write(data)
                if line.endswith(b"\n") or not line:
                    break
                if not self._on(float("inf")):


                    raise _GivenUp
                line = f.readline(LINE_MAX)
        if n > cap or carry:
            _unlink(where)
            self._refuse(j, f"a copy longer than {cap:,} bytes" if n > cap
                         else "a copy that is not base64", cur["p"])
            if line.endswith(b"\n") or not line:
                return False
            j["skip_line"] = True
            return self._skip_line(f, j, end) and False
        if keep:
            with open(where, "rb+") as out:
                os.fsync(out.fileno())
            self._charge_browser(j, cur, n)
            cur["file"] = where.name
        else:
            _unlink(where)
        cur.update(dlen=n, sha=digest.hexdigest(), keep=keep)
        cur["data"] = None
        return True

    @staticmethod
    def _browser_growth(j):

        return j.get("browser_growth", j.get("browser_bytes", 0))

    def _charge_browser(self, j, cur, size):

        j["browser_growth"] = self._browser_growth(j) + max(0, size - cur["earlier"])
        j["browser_bytes"] = j.get("browser_bytes", 0) + size

    def _browser_limit(self, j, cur):
        why = f"past the round's {BROWSER_BUDGET:,} bytes of browser histories"
        if cur["room"] == cur["earlier"] + self._growth_room(j):
            why = "past the remaining space for copies"
        self._not_kept(j, cur["p"], why)

    def _growth_room(self, j):
        if not j.get("copying", True):
            return 0
        used = j.get("start_held", 0) + j.get("copy_bytes", 0) + self._browser_growth(j)
        return max(0, COPIES_MAX - used)

    def _browser_room(self, j, cur, waiting):
        reserved = sum(j.get("due", {}).get(p, 0) for p in waiting)
        used = int(j.get("browser_bytes", 0))
        try:
            cur["earlier"] = self._browser_copy(cur["p"]).stat().st_size
        except OSError:
            cur["earlier"] = 0
        return min(BROWSER_BUDGET - used - reserved, cur["earlier"] + self._growth_room(j))

    def _may_copy(self, j: dict, cur: dict, size: int, browser: bool, nul: bool) -> bool:
        """Whether a copy is kept (else its hash only). While the record holds COPIES_MAX
        (j["copying"] false): no text copy, and a browser history only over its own earlier
        copy (so its visits are still read and the record does not grow by it). A browser's
        history is kept only within the round's BROWSER_MAX copies and BROWSER_BUDGET bytes,
        counted here as they are taken in, before any is held: one past them is kept as its hash
        only and named in the round's note (`_not_kept`)."""
        if browser:
            if not (j.get("copying", True) or self._browser_copy(cur["p"]).exists()):
                self._not_kept(j, cur["p"], f"the record holds its limit of {COPIES_MAX:,} bytes "
                                            f"of copies")
                return False
            taken = j.setdefault("browser_in", [])





            plan = j.get("plan")
            first = set(plan) if isinstance(plan, list) else self._first(j)
            due = j.get("due") or {}
            seen = j.setdefault("browser_seen", [])
            pair = self._pair(cur["p"])
            if cur["p"] not in seen:
                seen.append(cur["p"])
            if pair in due and pair in seen and pair not in taken:
                self._not_kept(j, cur["p"], "a database and its -wal are kept together, and "
                                            "the other was not kept this round")
                return False
            waiting = [p for p in first if p not in taken and p != cur["p"]] \
                if cur["p"] not in first else []
            cur["room"] = self._browser_room(j, cur, waiting)
            if cur["p"] not in taken and len(taken) + len(waiting) >= BROWSER_MAX:
                self._not_kept(j, cur["p"], f"past the limit of {BROWSER_MAX} browser histories "
                                            f"a round" + (" (room kept for others, chosen in "
                                                          "turn: one kept in an earlier round, "
                                                          "longest ago first, then one never "
                                                          "kept)" if waiting else ""))
                return False
            if size > cur["room"]:
                self._browser_limit(j, cur)
                return False
            if cur["p"] not in taken:
                taken.append(cur["p"])
            self._charge_browser(j, cur, size)
            return True
        if nul or not j.get("copying", True):
            return False
        if j.get("copy_bytes", 0) + size > COPY_BUDGET + COPY_CAP or size > self._growth_room(j):
            self._refuse(j, "a text copy past the transfer or storage limit", cur["p"])
            return False
        j["copy_bytes"] = int(j.get("copy_bytes", 0)) + size
        return True

    def _not_kept(self, j: dict, path: str, why: str) -> None:
        """A browser's history (or a file that looks like one: HISTORY_SIGNS, HISTORY_NAMES) on the
        model's machine of which this round kept no copy, so none of its visits is read: counted
        with the round, the first NOT_KEPT_SAID named, said in the round's note; one kept in an
        earlier round is always named, ahead of the others."""
        nk = j.setdefault("not_kept", {"n": 0, "paths": [], "why": []})
        nk["n"] += 1


        since = (j.get("waiting") or {}).get(path)
        key = [0, 0.0, nk["n"]] if self._browser_copy(path).exists() else \
            [1, since if since is not None else float("inf"), nk["n"]]
        keys = nk.setdefault("keys", [None] * len(nk["paths"]))
        at = len(keys)
        while at > 0 and keys[at - 1] is not None and keys[at - 1] > key:
            at -= 1
        keys.insert(at, key)
        nk["paths"].insert(at, path)
        keep = max(NOT_KEPT_SAID, sum(1 for k in keys if k is not None and k[0] == 0))
        del keys[keep:], nk["paths"][keep:]
        if why not in nk["why"]:
            nk["why"].append(why)

    @staticmethod
    def _read_kept(cur: dict) -> tuple:
        data = cur.pop("data", None)
        k = cur.pop("k")
        cur.pop("room", None)
        cur.pop("earlier", None)
        return (k, json.dumps(cur), data)

    def _p_list(self, db, j, state, end, after) -> None:
        """The listing, compared with what the record knew, BATCH entries at a time, from where
        the last slice left off (`off` in the base64 line, `carry` the bytes of an entry cut at
        a chunk's end, `skip` the entries of the chunk already taken)."""
        marks = _harness_marks(self.dir)
        with open(self.dir / "spool" / j["spool"], "rb") as f:
            while j["off"] < j["list_len"]:
                if not self._on(end):
                    return
                f.seek(j["list_at"] + j["off"])
                piece = f.read(min(CHUNK, j["list_len"] - j["off"]))
                data = base64.b64decode(j["carry"]) + base64.b64decode(piece)
                fields = data.split(b"\0")
                whole = (len(fields) - 1) // 11
                rest = b"\0".join(fields[whole * 11:])
                at = j["skip"]
                while at < whole:
                    if not self._on(end):
                        j["skip"] = at
                        return

                    upto, size = at, 0
                    while upto < whole and upto - at < BATCH and (upto == at or size < BATCH_BYTES):
                        size += sum(map(len, fields[upto * 11:upto * 11 + 11]))
                        upto += 1
                    self._compare(db, j, state, [fields[n * 11:n * 11 + 11]
                                                 for n in range(at, upto)], marks)
                    at = upto
                if len(rest) > ENTRY_MAX:
                    raise ValueError(f"a listing entry is longer than {ENTRY_MAX:,} bytes")
                j["off"] += len(piece)
                j["carry"] = base64.b64encode(rest).decode("ascii")
                j["skip"] = 0
        if j["carry"]:
            j["complete"] = False
            self._refuse(j, "an unfinished listing entry", j["carry"][:200])
        j["phase"] = "gone" if j["complete"] and j["had_old"] and not j.get("failed") \
            else "history"
        j["after"] = ""

    def _bad_entry(self, j, why, raw):
        j["complete"] = False
        self._refuse(j, why, raw[:300])

    @staticmethod
    def _mark_path(db, job, kind, path, reason):
        """Keep unknown paths distinct from confirmed absences."""
        if kind == b"U" and reason == b"path":
            job["unresolved"] = True
        db.execute(
            "INSERT OR IGNORE INTO job_marks VALUES (?, ?)",
            ("unread" if kind == b"U" else "gone", path_of(named("p", path))),
        )

    def _compare(self, db, j: dict, state: dict, batch: list, marks) -> None:
        jid = j["id"]
        records = []
        for y, m, u, g, s, mt, ct, i, nl, p, link in batch:
            if len(p) + len(link) + len(m) + len(u) + len(g) + len(s) + len(mt) + len(ct) \
                    + len(i) + len(nl) + len(y) > ENTRY_MAX:
                self._bad_entry(j, f"a listing entry longer than {ENTRY_MAX:,} bytes", p[:200])
                continue
            if y in (b"U", b"X"):
                self._mark_path(db, j, y, p, link)
                continue
            if not (len(y) == 1 and _OCT.fullmatch(m or b"0")
                    and all(_INT.fullmatch(x or b"0") for x in (u, g, s, i, nl))
                    and all(_STAMP.fullmatch(x or b"0") for x in (mt, ct)) and p):
                self._bad_entry(j, "a listing entry", b"|".join([y, m, u, g, s, mt, ct, i, nl, p]))
                continue
            r = named("p", p)
            kind = y.decode("ascii", "replace")
            r.update(t=kind if kind in ("f", "d", "l", "p", "s", "c", "b") else "?",
                     m=int(m or b"0", 8), u=int(u or 0), g=int(g or 0), s=int(s or 0),
                     mt=float(mt or 0), ct=float(ct or 0), i=int(i or 0), n=int(nl or 0))
            if r["t"] == "l":
                r.update(named("l", link))
            records.append((key_of(r), r))
        if not records:
            return
        keys = [k for k, _ in records]
        marks_q = ",".join("?" * len(keys))
        known = {
            k: (sig, rec, row)
            for k, sig, rec, row in db.execute(
                f"SELECT k, sig, rec, rowid FROM entries WHERE k IN ({marks_q})", keys
            )
        }
        reads = {k: (json.loads(v), data) for k, v, data in db.execute(
            f"SELECT k, v, data FROM job_read WHERE k IN ({marks_q})", keys)}
        seen, write, events = [], [], []
        copies: dict[str, bytes] = {}
        since = j["since"]
        c = j["c"]
        for k, r in records:
            c["entries"] += 1
            sig = _sig(r)
            was_row = known.get(k)
            read = reads.get(k)
            if read is None and r["t"] == "f" and _is_browser(k) and not k.endswith("-wal") \
                    and not self._browser_copy(k).exists():


                self._not_kept(j, k, "no copy of it is held yet")
            if read is None and was_row is not None and was_row[0] == sig:
                seen.append((was_row[2], jid))
                continue
            if read is not None:
                info, data = read
                self._apply_read(r, info)
                p = _browser_name(r)
                if info.get("how") == "c" and "h" in r and info.get("keep") \
                        and r["h"] == info.get("sha") and HEX64.fullmatch(r["h"]):
                    if _is_browser(p):
                        if p not in j["browser"] and len(j["browser"]) >= BROWSER_MAX:
                            self._refuse(j, "a browser database past the limit of "
                                         f"{BROWSER_MAX} a round", path_of(r))
                        else:
                            self._keep_browser(p, data, self._browser_source(info, jid))
                            if p not in j["browser"]:
                                j["browser"].append(p)
                    elif data is not None:
                        if hashlib.sha256(data).hexdigest() != r["h"]:
                            raise ValueError("a copy's bytes do not hash to its sha256")
                        r["copy"] = self._copy_ref(j, r["h"])
                        if r["copy"].startswith(COPY_REF):
                            copies[r["h"]] = data
                        c["kept"] += 1
                if _is_browser(p) and p not in j["browser"]:
                    self._missed(db, p)


                    if info.get("keep") is not False and not self._browser_copy(
                            p.removesuffix("-wal")).exists():
                        self._not_kept(j, p, WHY.get(r.get("w")) or (
                            f"the record holds its limit of {COPIES_MAX:,} bytes of copies"
                            if info.get("how") == "h" else
                            f"past the limit of {BROWSER_MAX} browser histories a round"))
                elif info.get("db") and not _is_browser(p):
                    self._not_kept(j, p, "a database with the table of visits a browser's history "
                                         "has, in a place or under a name this record does not read")
                elif r.get("w") in ("big", "noread") and p.rsplit("/", 1)[-1] in HISTORY_NAMES:
                    self._not_kept(j, p, f"by its name perhaps a browser's history; {why(r['w'])}")
            was = json.loads(was_row[1]) if was_row is not None else None
            if was is not None and "h" not in r and "hc" not in r and _same(was, r):
                for fld in ("h", "hc", "copy"):
                    if fld in was:
                        r[fld] = was[fld]
            if was is None:
                if j["baseline"]:
                    events.append(_event("appeared", r))
            elif not _same(was, r) or (was.get("h"), was.get("hc")) != (r.get("h"), r.get("hc")) \
                    and ("h" in r or "hc" in r):
                if not (r.get("t") == "d" and _same(was, r, DIR_FIELDS)):
                    e = _event("changed", r, was)
                    if r.get("t") == "f" and "h" not in r and "hc" not in r and not r.get("w"):
                        if since is not None and r.get("ct", 0) <= float(since):
                            j["older_n"] += 1
                            if len(j["older"]) < 50:
                                j["older"].append(path_of(r))
                        else:
                            e["read_later"] = True
                    events.append(e)
            write.append(_row(k, r, jid))
        if copies:
            self._keep_copies(db, copies, state)
        if seen:
            db.executemany("INSERT OR REPLACE INTO seen VALUES (?, ?)", seen)
        if write:
            _write_entries(db, write)
        if reads:
            db.execute(f"DELETE FROM job_read WHERE k IN ({marks_q})", keys)
        self._stage(db, events, j, marks)

    @staticmethod
    def _apply_read(r: dict, info: dict) -> None:
        how = info.get("how")
        if info.get("w"):
            r["w"] = info["w"]
        elif how == "c":
            if not info.get("ok"):
                r["w"] = "noread"
            elif info.get("dlen") != info.get("size") or r.get("s") != info.get("size"):
                r["w"] = "moved"
            else:
                r["h"] = info["sha"]
        elif how == "h":
            if info.get("ok") and HEX64.fullmatch(str(info.get("hc", ""))):
                r["hc"] = info["hc"]
            else:
                r["w"] = "noread"

    def _stage(self, db, events: list[dict], j: dict, marks) -> None:
        """Events kept with the round until it is taken in whole (then numbered and written,
        `_p_publish`); those of a file the harness wrote are marked so."""
        if not events:
            return


        _mark_with(events, marks, j["at"], j.get("prev_began", j.get("prev_round")))
        for e in events:
            if e["event"] in j["c"]:
                j["c"][e["event"]] += 1
                if e.get("by_harness"):
                    key = "h_" + e["event"]
                    j["c"][key] = _int(j["c"].get(key)) + 1
        db.executemany("INSERT INTO job_events (e) VALUES (?)",
                       ((json.dumps(e, ensure_ascii=False),) for e in events))

    def _copy_ref(self, j: dict, digest: str) -> str:
        """How an event names the copy of a content: the file the record's earlier form kept,
        if there is one, else its place in record.db."""
        if not HEX64.fullmatch(digest):
            raise ValueError("not a sha256")
        if j.get("old_copies"):
            old = f"copies/{digest[:2]}/{digest}"
            if (self.dir / old).exists():
                return old
        return COPY_REF + digest

    @staticmethod
    def _keep_copies(db, copies: dict, state: dict) -> None:
        """Copies kept, each content once. (In the order kept, found by a short number from
        the hash: a copy written is a page at the end and a small index entry, not a page
        anywhere in a large table, so a slice leaves little to move into the database.)"""
        keys = {sha: _copy_key(sha) for sha in copies}
        q = ",".join("?" * len(keys))
        have = {sha for (sha,) in db.execute(f"SELECT sha FROM copies WHERE key IN ({q})",
                                             list(keys.values())) if sha in copies}
        new = [(keys[sha], sha, _packed(data)) for sha, data in copies.items() if sha not in have]
        if new:
            db.executemany("INSERT INTO copies (key, sha, data) VALUES (?, ?, ?)", new)
            state["copied_bytes"] = int(state.get("copied_bytes", 0)) + sum(
                len(d) for _, _, d in new)

    def _p_gone(self, db, j, state, end, after) -> None:
        """Of what the record knew and this listing does not hold (entries not seen in this
        round), in key order (a folder before what is in it): what is deleted (a path looked at
        and not there, one whose folder was read, one under a folder deleted), and what is kept
        as it was last seen (under a folder not read: its `seen` says the round)."""
        jid = j["id"]
        marks = _harness_marks(self.dir)
        while self._on(end):
            rows = _fetch(
                db,
                "SELECT k, round, rec FROM entries LEFT JOIN seen "
                "ON id = entries.rowid WHERE k > ? ORDER BY k",
                (j["after"],),
                2,
            )
            if not rows:
                j["phase"] = "history"
                return
            events, gone = [], []
            for k, seen, rec in rows:
                if seen == jid:
                    continue
                r = json.loads(rec)
                p = path_of(r)
                parent = p.rsplit("/", 1)[0] or "/"
                if (
                    self._mark(db, "gone", p)
                    or self._mark(db, "dead", parent)
                    or self._parent_accounted_for(db, parent, jid)
                ):
                    events.append({"event": "deleted", "path": p, **_raw_path(r),
                                   "type": r.get("t"), "size": r.get("s"), "sha256": r.get("h"),
                                   **({"sha256_reported": r["hc"]} if r.get("hc") else {}),
                                   "copy": r.get("copy")})
                    gone.append((k, _browser_name(r)))
                    db.execute("INSERT OR IGNORE INTO job_marks VALUES ('dead', ?)", (p,))
                else:
                    j["c"]["carried"] += 1
            if gone:
                db.executemany(
                    "DELETE FROM seen WHERE id = (SELECT rowid FROM entries WHERE k = ?)",
                    ((k,) for k, _ in gone),
                )
                db.executemany("DELETE FROM entries WHERE k = ?", ((k,) for k, _ in gone))


                for _, path in gone:
                    self._forget_browser(db, state, path)
            self._stage(db, events, j, marks)
            j["after"] = rows[-1][0]

    @staticmethod
    def _mark(db, kind: str, p: str) -> bool:
        return db.execute("SELECT 1 FROM job_marks WHERE kind = ? AND p = ?",
                          (kind, p)).fetchone() is not None

    def _parent_accounted_for(self, db, folder: str, jid: int) -> bool:
        """The parent was read, or was definitely replaced by a non-directory."""
        row = db.execute(
            "SELECT t, round FROM entries LEFT JOIN seen ON id = entries.rowid WHERE k = ?",
            (folder,),
        ).fetchone()
        return (
            row is not None
            and row[0] != "?"
            and row[1] == jid
            and not self._mark(db, "unread", folder)
        )

    def _forget_browser(self, db, state, path):
        if not _is_browser(path):
            return
        if path.endswith("-wal"):
            base = path[:-4]
            if _listed_browser(db, base):
                if not self._browser_copy(base).exists():
                    db.execute("DELETE FROM missed_halves WHERE p = ?", (path,))
                return

            path = base
        _held(state).pop(path, None)
        history = state.get("history", {}).get(path, {})
        for kind in ("visit", "download"):
            history.pop(kind + "_pending", None)
        state.get("deferred_structures", {}).pop(path, None)
        db.execute("DELETE FROM missed_halves WHERE p = ?", (path,))

        wal = path + "-wal"
        if not _listed_browser(db, wal):
            db.execute("DELETE FROM missed_halves WHERE p = ?", (wal,))

    def _pending_histories(self, db, state):
        pending = set(_held(state))
        deferred = state.get("deferred_structures") or {}
        if deferred:
            known = _known(self.dir)
            marks = {k: _known_mark(known, k) for k in ("chromium", "firefox")}
            for p, previous in deferred.items():
                kind = "chromium" if p.endswith("/History") else "firefox"
                if previous is not None and previous != marks[kind]:
                    pending.add(p)
                if len(pending) >= HISTORY_KEPT + BROWSER_MAX:
                    break
        for (p,) in db.execute(
            "SELECT p FROM missed_halves WHERE kept > 0 ORDER BY p LIMIT ?", (HISTORY_KEPT,)
        ):
            pending.add(p.removesuffix("-wal"))
        pending.update(
            path
            for path, place in state.get("history", {}).items()
            if place.get("visit_pending") or place.get("download_pending")
        )
        return sorted(pending)

    @staticmethod
    def _history_paths(j):
        h = j["hist"]
        dbs = {p.removesuffix("-wal") for p in j["browser"]} | set(h.get("held") or [])

        h["time_slots"] = max(1, len(dbs))
        return sorted(dbs)

    def _p_history(self, db, j, state, end, after) -> None:
        """New visits and downloads in every browser database the round copied (with its
        write-ahead file, as last copied), HISTORY_BATCH rows at a time, from a temporary copy
        on the host."""
        if "hist" not in j:




            j["hist"] = {
                "i": 0,
                "kind": None,
                "after": 0,


                "seen": json.loads(json.dumps(state.get("history", {}))),
                "held": self._pending_histories(db, state),
            }
        if not j.get("missed_in"):

            for m in self._announced(db, j):
                if m not in j["browser"] and self._known_half(db, j, m):
                    self._missed(db, m)
            if j.get("more") or j.get("no_end"):





                for p in list(j["browser"]):
                    other = self._pair(p)
                    if other not in j["browser"] and other not in (j.get("due") or {}):
                        db.execute("INSERT OR IGNORE INTO missed_halves VALUES (?, 1)", (other,))
            j["missed_in"] = True
        h = j["hist"]
        dbs = self._history_paths(j)
        while h["i"] < len(dbs):
            if not self._on(end):
                return
            db_path = dbs[h["i"]]
            if db_path in state.get("deferred_structures", {}):
                state["deferred_structures"].pop(db_path)
            base = self._browser_copy(db_path)
            kind = "chromium" if Path(db_path).name == "History" else "firefox"
            why = self._unpaired(db, j, db_path) if h["kind"] is None and base.exists() \
                else None
            if why is not None:


                self._stage(db, [{"event": "note", "text": (
                    f"the browser history {_show(db_path)} was not read this round: {why}, and "
                    f"its database and -wal are read only together, once the copies of both are "
                    f"up to date (or the database alone, once there is no -wal)")}], j, None)
                h.update(i=h["i"] + 1, kind=None, after=0)
                continue
            if h["kind"] is None and self._still_held(db, j, state, db_path, kind):
                h.update(i=h["i"] + 1, kind=None, after=0)
                continue
            last = h["seen"].pop(db_path, {})
            h["seen"][db_path] = last
            last.pop("structure", None)
            if h["kind"] is None:
                h["from"] = db.execute("SELECT coalesce(max(seq), 0) FROM job_events").fetchone()[0]
                h["c0"] = [j["c"]["visit"], j["c"]["download"]]
                h["skipped"] = 0
                h.pop("skip_ids", None)
                h.pop("bt", None)
                h.pop("skip_t", None)
                h.pop("dropped", None)
            try:
                if not base.exists():
                    _held(state).pop(db_path, None)
                    raise _Next
                copy = self.dir / "spool" / f"{j['id']}-h{h['i']}.sqlite"
                if h["kind"] is None:
                    for n in (copy, Path(str(copy) + "-wal")):
                        _unlink(n)
                    shutil.copyfile(base, copy)
                    wal = self._browser_copy(db_path + "-wal")
                    if wal.exists():
                        shutil.copyfile(wal, str(copy) + "-wal")


                    self._hold_unknown(db, j, state, copy, db_path, kind)
                    if not last and db_path in (state.get("history_dropped") or []):



                        state["history_dropped"] = [p for p in state["history_dropped"]
                                                    if p != db_path]
                        h["dropped"] = True
                        self._stage(db, [{"event": "note", "text": (
                            f"where this record stopped in the browser history {_show(db_path)} "
                            f"was let go of (it keeps that for the {HISTORY_KEPT} read most "
                            f"recently): its visits and downloads are read again from the first, "
                            f"so those recorded before are recorded again")}], j, None)
                    h.update(kind="visit", after=None)
                con = _history_open(copy, kind, time.monotonic() + SLICE_SECONDS + 1.0)


                deadline = time.monotonic() + SLICE_SECONDS + 1.0
                con.set_progress_handler(lambda: time.monotonic() > deadline, PROGRESS_STEPS)
                step = True
                try:
                    while h["kind"] is not None and (step or self._on(end)):
                        step = False
                        what = h["kind"]
                        if h["after"] is None:
                            before = last.get(what, 0)
                            before = before if _is_whole(before) else 0
                            top, reset, before = _history_cursor(con, kind, what, last, before)
                            if reset:
                                reset["browser_file"] = db_path
                                self._stage(db, [reset], j, None)
                            if top is None or top <= ID_HIGH:
                                last.pop(what + "_below", None)
                                last.pop(what + "_band", None)
                            h.update(after=before, top=top, high=before, below=before,
                                     by_time=False, mark0=last.get(what + "_t"),
                                     counted=_history_counted_up(con, kind, what,
                                                                 deadline))
                        cap = self._time_cap(j, kind)
                        if h.get("by_time"):


                            if self._read_by_time(db, j, con, kind, what, db_path, last, h,
                                                  cap, deadline, end):
                                self._unjoined(db, j, con, kind, what, db_path, deadline)
                                h.update(kind="download" if what == "visit" else None,
                                         after=None, by_time=False)
                            continue
                        rows, info = _history_rows(con, kind, what, h["after"], HISTORY_BATCH)
                        self._stage(db, [{"event": what, "browser_file": db_path, **r}
                                         for r in rows], j, None)
                        _time_mark(last, what, info["times"], cap, h)
                        h["skipped"] = int(h.get("skipped", 0)) + info["skipped"]
                        if info.get("skip_ids"):
                            h.setdefault("skip_ids", info["skip_ids"])[1] = info["skip_ids"][1]
                        if info.get("skip_t"):
                            tl = h.setdefault("skip_t", info["skip_t"])
                            tl[0] = min(tl[0], info["skip_t"][0])
                            tl[1] = max(tl[1], info["skip_t"][1])
                        if info["next"] is not None:
                            h["after"] = info["next"]
                        if info["high"] is not None:
                            h["high"] = max(int(h.get("high") or 0), info["high"])
                        if info["end"]:


                            if h["top"] is not None:
                                last[what] = max(h["top"], int(h.get("high") or 0))
                            if h["top"] is not None and h["top"] > ID_HIGH:
                                h["by_time"] = True
                                continue
                            counted = h.get("counted")
                            if _is_whole(counted) and counted > ID_HIGH:



                                self._stage(db, [{"event": "note", "text": _counted_up_text(
                                    db_path, what, counted)}], j, None)
                            self._unjoined(db, j, con, kind, what, db_path, deadline)
                            h.update(kind="download" if what == "visit" else None, after=None)
                    if h["kind"] is None and h.get("skipped"):
                        ids, tl = h.get("skip_ids"), h.get("skip_t")
                        parts = [f"ids from {ids[0]} to {ids[1]}"] if ids else []
                        if tl:
                            parts.append("of those whose time is a number, " + (
                                f"the time {_raw_when(tl[0], kind, j['tz'])}" if tl[0] == tl[1]
                                else f"times from {_raw_when(tl[0], kind, j['tz'])} to "
                                     f"{_raw_when(tl[1], kind, j['tz'])}"))
                        self._stage(db, [{"event": "note", "text": (
                            f"{int(h['skipped']):,} rows of the browser history {_show(db_path)} "
                            f"have an id that is not a whole number: left out"
                            + (f" ({'; '.join(parts)})" if parts else ""))}], j, None)
                finally:
                    con.close()
                if h["kind"] is not None:
                    return
                _held(state).pop(db_path, None)
            except _Next:
                if not h["seen"].get(db_path):


                    h["seen"].pop(db_path, None)
            except Exception as e:




                db.execute("DELETE FROM job_events WHERE seq > ?", (h["from"],))
                j["c"]["visit"], j["c"]["download"] = h["c0"]
                self._hold(db, j, state, db_path, kind, f"the browser history {_show(db_path)} "
                           f"could not be read ({type(e).__name__}: {_esc(e)})", passing=True)
                h["seen"][db_path] = dict(state.get("history", {}).get(db_path, {}))
                if not h["seen"][db_path]:
                    h["seen"].pop(db_path)
                if h.pop("dropped", None):

                    state["history_dropped"] = [*(state.get("history_dropped") or []), db_path]
                h.pop("bt", None)
            h.update(i=h["i"] + 1, kind=None, after=0)
        held = _held(state)
        for p in list(held)[:-HISTORY_KEPT]:


            retry = self._defer(state, p, held.pop(p))
            self._stage(
                db,
                [
                    {
                        "event": "note",
                        "text": (
                            f"the browser history {_show(p)} was let go of while held back (this "
                            f"record keeps the {HISTORY_KEPT} held back most recently): "
                            f"whatever was said before, {retry}"
                        ),
                    }
                ],
                j,
                None,
            )
        full = not j["had_old"] or utc_day(j["at"]) != state.get("full_day")
        j["phase"] = "listing" if j["complete"] and full and not j.get("failed") else "finish"
        j.update(after="", part=0)

    @staticmethod
    def _defer(state, path, hold):
        deferred = state.setdefault("deferred_structures", {})
        deferred[path] = None if hold.get("again") is not None else hold.get("known")
        while len(deferred) > WAITING_MAX:
            deferred.pop(next(iter(deferred)))
        if deferred[path] is None:
            return "it is not tried again until its kept copy changes"
        return "it is tried again after a change to the known structures or its kept copy"

    def _announced(self, db, j):
        """Check companions even when the bounded list of announced names filled first."""
        paths = set(j.get("due") or {})
        for kept in j["browser"]:
            other = self._pair(kept)
            if not _is_browser(other) or other in paths:
                continue
            if db.execute("SELECT 1 FROM job_read WHERE k = ?", (_browser_key(other),)).fetchone():
                paths.add(other)
                j.setdefault("due", {})[other] = -1
                j.setdefault("named_b", []).append(other)
        return paths

    def _known_half(self, db, j, path):
        pair = self._pair(path)
        return _listed_browser(db, path) or pair in j["browser"] or _listed_browser(db, pair)

    def _missed(self, db, path: str) -> None:
        """A browser database or -wal (`path`) that changed and was not kept: remembered (across
        rounds and restarts) until `_unpaired` finds the copies of both halves up to date."""
        db.execute("INSERT OR REPLACE INTO missed_halves VALUES (?, 0)", (path,))

    def _check_companion(self, db, j, path, missed):
        """A saved companion needs a current listing with its previously computed hash."""
        if missed.get(path) in (0, WAL_PENDING):
            return f"{_show(path)} changed and was not kept"
        row = db.execute(
            "SELECT round, rec FROM entries LEFT JOIN seen ON id = entries.rowid "
            "WHERE k = ? AND t = 'f'",
            (_browser_key(path),),
        ).fetchone()
        if row is None or row[0] != j["id"]:
            reason = f"{_show(path)} was not listed, so whether it changed is not known"
        elif "h" not in json.loads(row[1]):
            reason = f"{_show(path)} changed and is not copied yet"
        else:
            return None
        if not missed:
            db.execute("INSERT INTO missed_halves VALUES (?, ?)", (path, UNVERIFIED_HALF))
        j.setdefault("named_b", []).append(path)
        return reason

    def _unpaired(self, db, j, db_path: str) -> Optional[str]:
        """Why the kept database and -wal of a browser history do not go together, one of them
        having been missed (`_missed`); None when they do: every half missed was copied since,
        and the other was copied this round too or is listed as it was when it was copied. A
        browser deletes its -wal as it closes, all of it in the database by then: the database
        is then read alone, the old copy of the -wal deleted, never read again."""
        wal = db_path + "-wal"
        old = self._browser_copy(wal)

        gone = (
            wal not in (j.get("due") or {})
            and (j["complete"] or not old.exists())
            and _listed_browser(db, db_path)
            and not _listed_browser(db, wal)
        )
        if gone:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                db.execute("INSERT OR REPLACE INTO missed_halves VALUES (?, ?)", (wal, WAL_PENDING))
                return "the previous -wal could not be removed"
        db.executemany("UPDATE missed_halves SET kept = 1 WHERE p = ?", (
            (p,) for p in (db_path, wal) if p in j["browser"]))
        missed = dict(db.execute("SELECT p, kept FROM missed_halves WHERE p IN (?, ?)",
                                 (db_path, wal)))

        place = j.get("hist", {}).get("seen", {}).get(db_path, {})
        checking = (
            missed
            or wal in j["browser"]
            or db_path in j["browser"]
            and _is_browser(wal)
            or place.get("visit_pending")
            or place.get("download_pending")
        )
        for p in (db_path, wal) if checking else ():
            if p == wal and gone or p in j["browser"]:
                continue
            reason = self._check_companion(db, j, p, missed)
            if reason:
                return reason
        db.execute("DELETE FROM missed_halves WHERE p IN (?, ?)", (db_path, wal))
        return None

    def _life_folder(self) -> Path | None:
        """The command target for a record under <life>/data/machine-files."""
        folder = self.dir.resolve().parent
        return folder.parent if folder.name == "data" else None

    def _hold_unknown(self, db, j, state, copy: Path, db_path: str, kind: str) -> None:
        """The known-structure rule, once a round for each browser history, on this round's copy
        of it (`copy`, with its -wal) before anything else of it is read: when its structure is
        not one this record knows (`_structure_verdict`) or cannot be read within its bounds
        (`_structure_read`), it is said, kept as held back (with what its kept copy and the
        known structures were, so a later round says it again without reading it again while
        neither changed), and nothing more of it is read (_Next). Otherwise any hold is let go
        once it is read to its end (_p_history)."""
        known = _known(self.dir)
        passing = False
        try:
            read = _structure_read(copy, go=lambda: self._on(float("inf")))
            why = _structure_verdict(read, kind, known)
            unread = read["rows"] is None
        except _Unread as e:
            why, unread, passing = str(e), True, isinstance(e, _Passing)
        if why is None:
            return
        life = self._life_folder()
        self._hold(db, j, state, db_path, kind, _structure_note(db_path, why, unread, life),
                   passing)
        raise _Next

    def _hold(self, db, j, state, db_path: str, kind: str, text: str, passing: bool) -> None:
        """A browser history held back, and said (`text`): until its kept copy or the known
        structures change when that is the file's own answer; when its reading failed in
        `passing`, read again in the next round too, and each time in a row it fails so, in
        twice as many rounds as before, at most PASSING_ROUNDS (a file made to fail so costs
        its reading that seldom while its copy is as it was; a changed copy is read at once)."""
        was = _held(state).pop(db_path, None)
        gap = None
        if passing:
            before = was.get("gap") if isinstance(was, dict) else None
            gap = min(2 * before, PASSING_ROUNDS) if _is_whole(before) and before > 0 else 1
        self._stage(db, [{"event": "note", "text": text + _again_said(gap)}], j, None)
        _held(state)[db_path] = {"text": text, "copy": self._copy_ident(db_path),
                                 "known": _known_mark(_known(self.dir), kind), "gap": gap,
                                 "again": None if gap is None else j["id"] + gap}

    def _still_held(self, db, j, state, db_path: str, kind: str) -> bool:
        """A browser history held back (_hold) whose kept copy and known structures are as they
        were when it was: its note said again, nothing read (True). Not one whose reading failed
        in passing and is due again this round, nor one held before that was told apart (no
        "again"): read once more."""
        was = _held(state).get(db_path)
        if not isinstance(was, dict) or not isinstance(was.get("text"), str):
            return False
        if _OLD_LEARN in was["text"]:
            return False
        if was.get("copy") != self._copy_ident(db_path) or was.get("copy") is None \
                or was.get("known") != _known_mark(_known(self.dir), kind) or "again" not in was:
            return False
        left = None
        if was["again"] is not None:
            left = was["again"] - j["id"] if _is_whole(was["again"]) else 0
            if not 0 < left <= PASSING_ROUNDS:
                return False
        note = _local_note(was["text"], self) + _again_said(left)
        self._stage(db, [{"event": "note", "text": note}], j, None)
        return True

    def _copy_ident(self, db_path: str) -> Optional[list]:
        """What the kept copy of a browser history (and of its -wal) is: sizes and times of last
        change; None when it is not there."""
        out = []
        for p in (self._browser_copy(db_path), self._browser_copy(db_path + "-wal")):
            try:
                st = p.stat()
                out.append([st.st_size, st.st_mtime_ns])
            except OSError:
                out.append(None)
        return out if out[0] is not None else None

    def _unjoined(self, db, j, con, kind: str, what: str, db_path: str, deadline: float) -> None:
        """At the end of reading a kind: the rows of its own table that the reading's join
        could not take (they name no row of the table they are joined to), counted and said
        (`_unjoined_notes`); the counts given up at a stop, the slice then ends."""
        self._stage(db, [{"event": "note", "text": t} for t in _unjoined_notes(
            con, kind, what, db_path, j["tz"], deadline, go=lambda: self._on(float("inf")))],
            j, None)

    @staticmethod
    def _time_cap(j: dict, kind: str):
        """The latest time (as the browser stores it) a row may have to be read by its time this
        round, and the furthest the mark of reading by time (`_time_mark`) moves: HELD_BACK
        before the earlier of this PC's time before the round ran on the model's machine and the model's
        machine's own time when its program began (its browser's clock). Every visit written
        before then is in the copies this round made, so a row planted at a later time (up to
        what the model's machine says its time is) can no longer move the mark past real visits that
        come after it: those are read in a later round, in their (time, id) order."""
        try:
            at = float(j.get("began", j["at"]))
        except (TypeError, ValueError):
            at = float(j["at"])
        at = min(at, float(j["at"]))
        now = j.get("now")
        if isinstance(now, (int, float)) and not isinstance(now, bool) and 0 < now < at:
            at = float(now)
        return int((at - HELD_BACK + (11_644_473_600.0 if kind == "chromium" else 0.0)) * 1e6)

    def _read_by_time(self, db, j, con, kind: str, what: str, db_path: str, last: dict,
                      h: dict, cap, deadline: float = float("inf"),
                      until: float = float("inf")) -> bool:
        """A browser history whose highest id is past ID_HIGH: its browser gives new rows
        lower ids at random, which reading by id (past where the last round ended) never
        reaches. Here the rows at or below where this round's ids began are read in (time, id)
        order, strictly after the (time, id) where the last round's reading ended and up to
        `cap`, HISTORY_BATCH at a time, each marked as found so, until none is left or the
        kind has spent its share of BY_TIME_SECONDS (at least one batch); slice by slice
        (its place kept in h["bt"]: False while not done). The mark then moves to the last row
        looked at, so each row is read once, and also takes in the rows the ids of this round
        read, unless the reading was cut by its time. Then the rows are counted (`_history_bands`)
        and the note of this said (every round, `_high_id`). True when done."""
        bt = h.get("bt")
        if not isinstance(bt, dict):
            mark = _mark_of(h.get("mark0"))
            if mark is None:


                try:
                    began = float(j.get("since"))
                except (TypeError, ValueError, OverflowError):
                    began = float("nan")
                if not 0 < began < float(j["at"]) + TIME_AHEAD:
                    now = j.get("now")
                    began = (float(now) if isinstance(now, (int, float))
                             and not isinstance(now, bool)
                             and 0 < now < float(j["at"]) + TIME_AHEAD else float(j["at"])) - 3600
                mark = (int((began + (11_644_473_600.0 if kind == "chromium" else 0.0)) * 1e6),
                        -(2 ** 63))


                mark = min(mark, (cap, -(2 ** 63)))
            bt = h["bt"] = {"m0": list(mark), "cur": list(mark), "n": 0, "spent": 0.0,
                            "more": True}
        mark = tuple(bt["m0"])
        window = _time_window(db, db_path, h, last, what)
        below = window["below"]
        skip = {i for i in _ahead_ids(last.get(what + "_ahead")) if i <= below}
        budget = BY_TIME_SECONDS / h.get("time_slots", 1)
        while bt["more"] and (bt["spent"] < budget or not bt.get("one")):
            if not self._on(until):
                return False
            bt["one"] = True
            began = time.monotonic()
            rows, info, end = _history_by_time(
                con, kind, what, below, tuple(bt["cur"]), cap, skip, HISTORY_BATCH
            )
            bt["spent"] += time.monotonic() - began
            self._stage(db, [{"event": what, "browser_file": db_path, **r} for r in rows], j,
                        None)
            bt["n"] += len(rows)
            if end is not None:
                bt["cur"] = list(end)
            bt["more"] = bool(info.get("more"))
        now = _mark_of(window["latest"])
        end = tuple(bt["cur"])
        cut = bt["more"]
        if cut:
            last[what + "_pending"] = window
        else:
            last.pop(what + "_pending", None)
        last[what + "_t"] = list(end if cut or now is None else max(end, now))
        moved = tuple(last[what + "_t"])




        counts = _history_bands(
            con,
            kind,
            what,
            below,
            mark,
            h["top"],
            moved,
            skip,
            deadline,
            go=lambda: self._on(float("inf")),
        )
        _prune_ahead(last, what)
        self._stage(
            db,
            [
                {
                    "event": "note",
                    "text": self._high_id(
                        db_path,
                        what,
                        h["top"],
                        below,
                        mark,
                        last,
                        bt["n"],
                        counts,
                        h.get("counted"),
                        cut,
                        j,
                    ),
                }
            ],
            j,
            None,
        )
        h.pop("bt", None)
        return True

    @staticmethod
    def _high_id(db_path: str, what: str, top: int, below: int, mark: tuple, last: dict,
                 read: int, counts: Optional[dict], counted=None, cut: bool = False,
                 j: Optional[dict] = None) -> str:
        """The note of a browser history whose highest id is past ID_HIGH (every round): its
        browser then gives new rows lower ids at random (a table whose ids only count up:
        none, SQLite refusing new rows once the count reaches the top), which reading by id
        never reaches, so they are read by their time (`_read_by_time`). Said with it: how many
        were read by their time (and whether the round's time for it ran out); how many with a
        later time are not read yet and the oldest of their times; what changed since the last
        round among the rows never read by their time (those at or before the last one read,
        counted where the last round's reading ended, against what was counted there then:
        more, fewer, or as many but not the same ones), or since when that is not known (a count
        given up: from that round on, every round says so until one is made); and the rows there
        whose id or time reading by time cannot take, with the lowest and highest of their ids
        and times."""
        j = j or {}
        tz = j.get("tz", "UTC")
        kind = "chromium" if db_path.endswith("/History") else "firefox"
        allowance = (
            f"{BY_TIME_SECONDS:g} seconds for {what}s shared across histories, "
            "checked between batches"
            if j.get("hist", {}).get("time_slots", 1) > 1
            else f"as many a round as {BY_TIME_SECONDS:g} seconds of reading allow"
        )
        if _is_whole(counted):
            head = (
                f"the browser history {_show(db_path)} has a {what} with id {top}, near the "
                f"top of the range, in a table whose ids only count up (AUTOINCREMENT, "
                f"counted to {max(counted, top)}): its browser gives no new row a lower id "
                f"there, and once that count reaches the top of the range ({2**63 - 1}) "
                f"SQLite refuses any new row there, so later {what}s may not be in this file "
                f"at all; rows given lower ids there otherwise are read by their time "
                f"(each marked so, {allowance}): one whose time is before the last one "
                f"read is not read, so some "
                f"may still be missing"
            )
        else:
            head = (
                f"the browser history {_show(db_path)} has a {what} with id {top}, near the "
                f"top of the range: its browser then gives new rows lower ids at random, "
                f"which this record reads by their time instead (each marked so, "
                f"{allowance}): one whose time is "
                f"before the last one read is not read (the model's machine's clock set back, or a "
                f"row planted), so later {what}s may still be missing"
            )
        text = f"{head}; {read:,} read by their time this round"
        if cut:
            text += " (its time for this ran out: the rest in the next round)"
        if counts is not None and counts["later"]:
            text += (f"; {counts['later']:,} with a later time than the last one read are not "
                     f"read yet (each in a later round, once this PC's time has passed it)"
                     f"{_time_span(counts['later_low'], counts['later_low'], kind, tz, 'the oldest')}")
        was = last.get(what + "_band")
        this = j.get("at")
        if counts is None:
            since = was.get("failed") if isinstance(was, dict) else None
            last[what + "_band"] = {"failed": since if since is not None else this}
            text += f"; the {what}s at or below that id could not be counted this round"
            if since is not None and since != this:
                text += f", nor in any round since {_when_said(since, tz)}"
            return text
        if isinstance(was, dict) and was.get("failed") is not None:
            text += (f"; what changed among the {what}s at or before the last one read since "
                     f"{_when_said(was['failed'], tz)} is not known: they could not be counted "
                     f"then")
        elif isinstance(was, list) and len(was) == 4 and was[0] == below \
                and _mark_of(was[1]) == mark and _is_whole(was[2]) and _is_whole(was[3]):
            n = counts["behind"] - was[2]
            if n > 0:
                text += (f"; {n:,} more {what}s than at the last round have a time at or before "
                         f"the last one read: added there since, and not read (one deleted there "
                         f"meanwhile is counted only in this difference)")
            elif n < 0:
                text += (f"; {-n:,} fewer {what}s than at the last round have a time at or before "
                         f"the last one read: deleted since (one added there meanwhile, which is "
                         f"not read, is counted only in this difference)")
            elif counts["sum"] != was[3]:
                text += (f"; as many {what}s with a time at or before the last one read were "
                         f"deleted since the last round as were added there (the added ones are "
                         f"not read)")
        last[what + "_band"] = [top, list(last[what + "_t"]), counts["behind_now"],
                                counts["sum_now"]]
        def span(ids) -> str:
            return (f"id {_num(ids[0])}" if ids[0] == ids[1] else
                    f"ids from {_num(ids[0])} to {_num(ids[1])}")
        n_t = counts.get("odd_t") or 0
        n_id = counts["odd"] - n_t
        if n_id > 0:
            ids = counts["odd_ids"]
            parts = [span(ids)] if ids[0] is not None else []
            low, high = counts["odd_low"], counts["odd_high"]
            if low is not None:
                parts.append("of those whose time is a number, " + (
                    f"the time {_raw_when(low, kind, tz)}" if low == high else
                    f"times from {_raw_when(low, kind, tz)} to {_raw_when(high, kind, tz)}"))
            text += (f"; {n_id:,} at or below that id {'has' if n_id == 1 else 'have'} an id "
                     f"that is not a whole number, and {'is' if n_id == 1 else 'are'} not read"
                     + (f" ({'; '.join(parts)})" if parts else ""))
        if n_t > 0:
            ids = counts["odd_t_ids"]
            text += (f"; {n_t:,} at or below that id {'has' if n_t == 1 else 'have'} a time that "
                     f"is not a number, which reading by time cannot take: one given its id after "
                     f"the ids up to it were read is not read"
                     + (f" ({span(ids)})" if ids[0] is not None else ""))
        return text

    def _p_listing(self, db, j, state, end, after) -> None:
        """The first complete listing of each day (listings/YYYY-MM-DD.json.gz, a JSON array
        of its entries): written as gzip members appended to a part file (cut back to its last
        slice's end first), put in place at its end."""
        folder = self.dir / "listings"
        folder.mkdir(parents=True, exist_ok=True)
        day = utc_day(j["at"])
        part = folder / f"{day}.json.gz.part-{j['id']}"
        if j.get("part_made") and not part.exists() and (folder / f"{day}.json.gz").exists():

            j["full_day"] = day
            j["phase"] = "finish"
            return
        j["part_made"] = True
        with open(part, "ab") as f:
            f.truncate(j["part"])
            while self._on(end):
                rows = _fetch(
                    db,
                    "SELECT k, rec FROM entries CROSS JOIN seen "
                    "ON id = entries.rowid WHERE round = ? AND k > ? ORDER BY k",
                    (j["id"], j["after"]),
                    1,
                )
                lead = "[" if j["after"] == "" else ", "
                if not rows:
                    f.write(gzip.compress(("[]" if j["after"] == "" else "]").encode()))
                    f.flush()
                    os.fsync(f.fileno())
                    break
                f.write(gzip.compress((lead + ", ".join(rec for _, rec in rows)).encode("utf-8")))
                j["after"] = rows[-1][0]
            else:
                f.flush()
                os.fsync(f.fileno())
                j["part"] = f.tell()
                return
        os.replace(part, folder / f"{day}.json.gz")
        j["full_day"] = day
        j["phase"] = "finish"

    def _p_finish(self, db, j, state, _end, _after) -> None:
        """Stage the round header and the position from which publication can be replayed."""
        complete = bool(j["complete"]) and not j.get("failed")
        _take_aside(state, self.aside())
        events = []
        started, prev = _as_time(j.get("machine_started")), _as_time(j.get("prev_round"))
        if prev < started <= float(j["at"]):


            events.append({"event": "note", "text": (
                f"the model's machine was started at {fmt_ts(started, j['tz'])} (by this PC's clock), "
                f"after the round before this one ({fmt_ts(prev, j['tz'])}): this round's "
                f"changes may include what its start wrote, which need not be the model's doing")})
        if j["older_n"]:
            events.append({"event": "note", "text": f"{j['older_n']} files changed with a change "
                           f"time no later than the last round's (the machine's clock may have "
                           f"been set back): listed, not read", "paths": j["older"]})
        nk = j.get("not_kept")
        if nk and nk.get("n"):
            n = int(nk["n"])
            waiting = j.get("waiting") or {}
            named_ = ", ".join(_show(p, 200) + (f" (not kept since {_when_said(waiting[p], j['tz'])})"
                                                if p in waiting else "") for p in nk["paths"])
            more = f" and {n - len(nk['paths']):,} more" if n > len(nk["paths"]) else ""
            events.append({"event": "note", "text": (
                f"{n:,} browser history {'copy was' if n == 1 else 'copies were'} not kept this "
                f"round ({'; '.join(nk['why'])}), so no visit or download was read from "
                f"{'it' if n == 1 else 'them'}; a later round reads one only when it is copied "
                f"again: {named_}{more}"), "paths": nk["paths"]})
        for text in state.pop("notes", []):
            events.append({"event": "note", "text": text})
        self._stage(db, events, j, None)
        c = j["c"]
        copies = _copies_summary(j)
        if j.get("failed"):
            cut = f" (failed part way, {j['failed']}: the next round starts from the same point)"
        elif j.get("no_end"):
            cut = (" (cut short: the answer ended before its end mark, so not every file it "
                   "named was read; the next round starts from the same point)")
        else:
            cut = "" if complete else " (cut short: the next round starts from the same point)"
        first = "" if j["baseline"] else " (a first listing: nothing is called new before it)"

        def ours(kind: str) -> str:

            n = _int(c.get("h_" + kind))
            return f" ({n:,} of them the harness's own)" if n else ""

        summary = (
            f"{c['entries']:,} files and folders{cut}{first}; "
            f"{c['appeared']:,} appeared{ours('appeared')}, "
            f"{c['changed']:,} changed{ours('changed')}, "
            f"{c['deleted']:,} deleted{ours('deleted')}; {c['read']:,} files read, "
            + copies
            + (
                f"; {c['visit']:,} pages visited, {c['download']:,} downloads"
                if c["visit"] or c["download"]
                else ""
            )
            + (
                f"; {int(nk['n']):,} browser histories not kept (see the round's note)"
                if nk and nk.get("n")
                else ""
            )
            + ("; more to read next round" if j.get("more") else "")
            + (
                f"; {c['carried']:,} kept as last seen (in folders not read)"
                if c["carried"]
                else ""
            )
            + (
                f"; {int(j['refused']):,} parts of the answer refused (not of the form "
                f"the model's machine's program writes; the host log says the first)"
                if j.get("refused")
                else ""
            )
        )
        db.execute("INSERT INTO job_events VALUES (0, ?)", (json.dumps(
            {"event": "round", "complete": complete, "entries": c["entries"],
             "since": j["since"], "machine_time": j["now"], "summary": summary},
            ensure_ascii=False),))
        j["base"] = max(int(state.get("events", 0)), self._last_written(self.dir / "record"))
        j["done"] = -1
        try:
            j["pub_size"] = (self.dir / "record" / f"{utc_day(j['at'])}.jsonl").stat().st_size
        except OSError as error:
            j["pub_size"] = _missing_event_size(error)
        j["line"] = f"{fmt_ts(j['at'], j['tz'])}: {summary}"
        j["phase"] = "publish"

    @staticmethod
    def _complete_listing(db, j, state) -> None:
        unread = [
            p
            for (p,) in db.execute(
                "SELECT p FROM job_marks WHERE kind = 'unread' ORDER BY p LIMIT ?", (UNREAD_MAX,)
            )
        ]
        state["unread"] = unread
        state["unresolved"] = bool(j.get("unresolved"))
        state["unread_n"] = db.execute(
            "SELECT count(*) FROM job_marks WHERE kind = 'unread'"
        ).fetchone()[0]




        known: list = []
        for folder in unread:
            rows, size = [], 0
            for k, ct in db.execute(
                "SELECT k, ct FROM entries WHERE parent = ? AND "
                "length(k) <= ? ORDER BY ct DESC LIMIT ?",
                (folder, LOOK_AT_BYTES, KNOWN_MAX),
            ):
                rows.append((float(ct or 0), k))
                size += len(k.encode("utf-8", "replace")) + 3
                if size > LOOK_AT_BYTES:
                    break
            known = _newest(known + rows)
        state["known"] = [k for _, k in known]
        state["complete_at"] = j["at"]
        state["complete_entries"] = j["c"]["entries"]
        if isinstance(state.get("lost"), dict):
            state["lost"]["since"] = 0
        if "next" in j:
            state["since"] = j["next"]
            state["baseline"] = True

    def _published(self, db, j, state) -> None:
        """Commit the cursor and outcome with removal of the job, once all events are on disk."""
        if int(state.get("rounds", 0)) == j["id"]:

            return
        if j["complete"] and not j.get("failed"):
            self._complete_listing(db, j, state)
            _counted(state, "complete")
        elif j.get("failed"):


            _lost_in(
                state,
                f"failed part way ({j.get('failed_in') or 'taking it in'}): "
                f"{j['failed']}; what was taken in before it is kept, and the next "
                f"round starts from the same point",
                time.time(),
            )
        state["more"] = bool(j.get("more"))
        state["copies_off"] = not j["copying"]
        if "named_b" in j or j.get("waiting"):
            waiting = j.get("waiting") or {}
            taken = set(j["browser"])
            now = [
                (waiting.get(p, j["at"]), p)
                for p in waiting.keys() | set(j.get("named_b") or [])
                if p not in taken and _waiting_browser(db, p)
            ]
            state["browser_waiting"] = _retry_order(now, j)
        if "hist" in j:
            seen = j["hist"]["seen"]

            items = list(seen.items())
            state["history"] = dict(items[-HISTORY_KEPT:])
            gone = [p for p, _ in items[:-HISTORY_KEPT]]


            state.pop("structures", None)
            if gone:
                dropped = [
                    p
                    for p in state.get("history_dropped") or []
                    if isinstance(p, str) and p not in gone
                ]
                state["history_dropped"] = (dropped + gone)[-WAITING_MAX:]
        if j.get("full_day"):
            state["full_day"] = j["full_day"]
        state["events"] = j["base"] + 1 + j["done"]
        state["rounds"] = j["id"]
        _counted(state, "taken")
        state["last_round"] = j["at"]
        state["last_began"] = j.get("began", j["at"])
        state["held"] = j.get("start_held", 0)
        state["taken_at"] = time.time()
        state["passes"] = j["passes"]

    def _p_publish(self, db, j, state, end, after) -> None:
        """The round's events written into record/<day>.jsonl, a batch at a time, each batch
        flushed to the disk before its place is kept. The file's size is kept with that place:
        what a slice ended by a kill wrote past it is cut off before the slice is done again,
        so no event is ever written twice."""
        folder = self.dir / "record"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{utc_day(j['at'])}.jsonl"
        ts = json.dumps(j["at"])
        with open(path, "ab") as f:
            size = f.tell()
            if size < j["pub_size"]:
                raise _EventSizeError("the daily file is shorter than its saved position")
            if size > j["pub_size"]:
                f.truncate(j["pub_size"])
                f.seek(j["pub_size"])
            if j["pub_size"] and not _ends_with_newline(path):
                f.write(b"\n")
            while self._on(end):
                rows = _fetch(db, "SELECT seq, e FROM job_events WHERE seq > ? ORDER BY seq",
                              (j["done"],), 1)
                if not rows:
                    break
                f.write(("\n".join(f'{{"n": {j["base"] + 1 + seq}, "ts": {ts}, ' + e[1:]
                                   for seq, e in rows) + "\n").encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
                db.execute("DELETE FROM job_events WHERE seq <= ?", (rows[-1][0],))
                j["done"] = rows[-1][0]
            else:
                j["pub_size"] = f.tell()
                return
            j["pub_size"] = f.tell()
        _append_once(self.dir / "log.txt", j["line"])
        self._published(db, j, state)
        j["phase"] = "done"
        spool = self.dir / "spool" / j["spool"]
        jid = j["id"]

        def tidy() -> None:
            _unlink(spool)
            for extra in spool.parent.glob(f"{jid}-*"):
                _unlink(extra)
        after.append(tidy)


    def _browser_copy(self, path: str) -> Path:
        """Where the latest copy of a browser database (or of its -wal beside it) is kept:
        named by the database's own path, so the two are found together."""
        db = path[:-4] if path.endswith("-wal") else path

        kind = "History" if db.endswith("/History") else "places.sqlite"
        name = hashlib.sha256(db.encode("utf-8")).hexdigest()[:16] + "-" + kind \
            + ("-wal" if path.endswith("-wal") else "")
        return self.dir / "browser" / name

    def _browser_source(self, info: dict, jid: int) -> Path | None:
        if "file" not in info:
            return None
        return self.dir / "spool" / _spool_name(info["file"], rf"{jid}-[0-9]+\.bin")

    def _keep_browser(self, path: str, data: bytes | None, src: Path | None = None) -> None:
        """The latest copy of a browser database: `data`, or (a long one) the file `src` of
        the spool folder, copied file to file (never whole in memory)."""
        where = self._browser_copy(path)
        where.parent.mkdir(parents=True, exist_ok=True)
        if data is not None or not src:
            _write_atomic(where, data or b"")
            return
        tmp = where.with_name(where.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
        shutil.copyfile(src, tmp)
        with open(tmp, "rb+") as f:
            os.fsync(f.fileno())
        os.replace(tmp, where)


    def status(self, tz: str = "UTC", now: Optional[float] = None) -> list[str]:
        """Lines saying how far the record has got: complete as of when; what is behind and by
        how much; what the model's machine has still to send; the folders not read."""
        now = time.time() if now is None else now
        state = self.state()
        job = self.job()
        out = []
        aside = self.aside(warnings=out)
        before = _int((state.get("lost") or {}).get("count")) if isinstance(
            state.get("lost"), dict) else 0
        _take_aside(state, aside)
        unwritten = _int((state.get("lost") or {}).get("count")) - before
        if state.get("complete_at"):
            out.append(f"Complete as of {_when(state['complete_at'], tz)}, as the model's machine "
                       f"reported it (its last round taken in whole: "
                       f"{int(state.get('complete_entries', 0)):,} files and folders).")
        elif state.get("rounds"):
            out.append("No round has listed everything yet.")
        lost = state.get("lost") if isinstance(state.get("lost"), dict) else {}
        if lost.get("count"):
            out.append(f"Rounds not made or not kept: {int(lost.get('since', 0)):,} since the "
                       f"last complete round, {int(lost['count']):,} in all; the last at "
                       f"{_when(lost.get('last'), tz)}: {_note_text(lost.get('reason'), 300)}. After "
                       f"one, the next is tried {RETRY_SECONDS // 60} minutes later."
                       + (f" {unwritten:,} of them could not be written into record.db "
                          f"({_note_text(aside.get('why'), 300)}) and are kept beside it in "
                          f"{LOST_ASIDE}." if unwritten > 0 else ""))
        counts = _counts_line(state, tz)
        if counts:
            out.append(counts)
        if job is not None:
            behind = max(0.0, now - float(job["at"]))
            c = job.get("c", {})
            where = PHASE_WORDS.get(job.get("phase"), job.get("phase"))
            done = ""
            if job.get("phase") == "list" and job.get("list_len"):
                done = (f" ({100 * job.get('off', 0) // max(1, job['list_len'])}% of its "
                        f"listing compared, {c.get('entries', 0):,} entries so far)")
            elif job.get("phase") in ("files", "index"):
                done = f" ({c.get('read', 0):,} files taken in so far)"
            out.append(
                f"BEHIND by {_span(behind)}: the round of {fmt_ts(job['at'], tz)} "
                f"({job.get('size', 0) / 1e6:,.1f} MB of answer) is still being taken in: "
                f"{where}{done}; {int(job.get('passes', 0))} passes so far, made at the "
                f"harness's steps. Some events may already be visible while the round "
                f"is being written. No new round is made on the model's machine until "
                f"this one is done."
            )
        warning = _copy_warning(state)
        if warning:
            out.append(warning)
        if state.get("more"):
            out.append("The model's machine has more changed files than one round reads: the next "
                       "rounds read them (oldest change first).")
        held = self._held_now(state)
        if held:
            out.append("Browser histories held back, what is new in them not in this record yet: "
                       + "; ".join(f"{_show(p, 200)} ({why})" for p, why in held[:HELD_SAID])
                       + (f"; and {len(held) - HELD_SAID:,} more" if len(held) > HELD_SAID
                          else "") + ".")
        if state.get("unread"):
            carried = self._carried(state)
            heading = (
                "Paths or folders not read: "
                if state.get("unresolved")
                else "Folders whose entries are not read (not the model's login's own, "
                "as the model's machine reported): "
            )
            shown = state["unread"][:12]
            total = max(len(state["unread"]), _int(state.get("unread_n")))
            out.append(
                heading
                + ", ".join(_show(p, 200) for p in shown)
                + (f" and {total - len(shown)} more" if total > len(shown) else "")
                + (f"; {carried:,} entries known there are as last seen" if carried else "")
                + "."
            )
        return out

    def _held_now(self, state: dict) -> list:
        """The browser histories not read now, each with why, as they stand (not only in the
        rounds that look at them): (path, why), those with a half missed first."""
        out: dict = {}
        try:
            db = self._connect(readonly=True)
            if db is not None:
                try:
                    for p, kept in db.execute(
                        "SELECT p, kept FROM missed_halves ORDER BY kept, p LIMIT ?", (WAITING_MAX,)
                    ):
                        if kept == WAL_PENDING:
                            out.setdefault(p.removesuffix("-wal"), "old -wal removal pending")
                            continue
                        if kept == UNVERIFIED_HALF:
                            out.setdefault(p.removesuffix("-wal"), "companion copy unconfirmed")
                            continue
                        out.setdefault(p.removesuffix("-wal"), (
                            f"its {'-wal' if p.endswith('-wal') else 'database'} changed and was "
                            f"not kept" + (" then; copied since, not yet checked against the "
                                           "other half" if kept else "")))
                finally:
                    db.close()
        except sqlite3.Error:
            pass
        for p in state.get("deferred_structures", {}):
            out.setdefault(p, "its place among the held histories was let go")
        for p, was in _held(dict(state)).items():
            if isinstance(p, str) and isinstance(was, dict):
                left = was["again"] - int(state.get("rounds", 0)) if _is_whole(was.get("again")) \
                    else None
                out.setdefault(p, "its structure is not one this record reads: see its note"
                               if left is None else "its last reading failed"
                               + _again_said(min(max(left, 1), PASSING_ROUNDS)))
        return list(out.items())

    def _carried(self, state: dict) -> int:
        try:
            db = self._connect(readonly=True)
        except sqlite3.Error:
            return 0
        if db is None:
            return 0
        try:
            return db.execute(
                "SELECT count(*) FROM seen WHERE round < ?", (int(state.get("rounds", 0)),)
            ).fetchone()[0]
        except sqlite3.Error:
            return 0
        finally:
            db.close()


class _GivenUp(BaseException):
    """A slice given up whole at a stop (in a long piece of work that cannot be resumed part
    way): rolled back, as a kill would leave it (Record._slice). Not an Exception, so no phase
    takes it for a fault of the answer."""


class _Next(Exception):
    pass


def _fetch(db, query: str, args: tuple, at: int, rows: int = 2_000) -> list:
    """Rows of a query read one by one, at most `rows` of them and FETCH_BYTES of the text in
    column `at` (one row at least): never a large number of large records at once."""
    out, size = [], 0
    for row in db.execute(query, args):
        out.append(row)
        size += len(row[at] or "")
        if len(out) >= rows or size >= FETCH_BYTES:
            break
    return out


def _newest(rows: list) -> list:
    """(change time, path) pairs, newest first, as many as a round can look at: at most
    KNOWN_MAX of them and LOOK_AT_BYTES of paths (the one that passes it included)."""
    out, size = [], 0
    for ct, k in sorted(rows, key=lambda x: -x[0]):
        if len(out) >= KNOWN_MAX or size > LOOK_AT_BYTES:
            break
        out.append((ct, k))
        size += len(k.encode("utf-8", "replace")) + 3
    return out









COUNTED = ("due", "not_made", "not_started", "unanswered", "stopped", "not_kept", "taken",
           "complete")
LOST_ASIDE = "lost-not-written.json"
ASIDE_BYTES = 16_384
_ASIDE_LOCK = threading.Lock()


def _int(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _kinds(kind) -> dict:
    """A kind of COUNTED, kinds with their numbers, or None, as kinds with their numbers."""
    if isinstance(kind, dict):
        return {k: _int(n) for k, n in kind.items() if k in COUNTED and _int(n)}
    return {kind: 1} if kind in COUNTED else {}


def _counted(state: dict, kind, now: Optional[float] = None) -> None:
    """More of `kind` (_kinds) in the state's counts; counting begins with a round that fell due
    ("due", at `now`), and nothing is counted before it."""
    kinds = _kinds(kind)
    if "due" in kinds and now is not None and not isinstance(state.get("counts"), dict):
        state["counts"] = {"since": now}
    counts = state.get("counts")
    if isinstance(counts, dict):
        for k, n in kinds.items():
            counts[k] = _int(counts.get(k)) + n


def _take_aside(state: dict, aside: dict) -> None:
    """What LOST_ASIDE holds that the state has not taken in yet (it only grows: "aside_taken"
    says how much of it is in), added to the rounds not kept and to their counts."""
    alost = aside.get("lost") if isinstance(aside.get("lost"), dict) else {}
    kinds = aside.get("kinds") if isinstance(aside.get("kinds"), dict) else {}
    taken = state.get("aside_taken") if isinstance(state.get("aside_taken"), dict) else {}
    extra = _int(alost.get("count")) - _int(taken.get("count"))
    if extra <= 0:
        return
    lost = state.get("lost") if isinstance(state.get("lost"), dict) else {}
    last = _as_time(alost.get("last"))
    lost["count"] = _int(lost.get("count")) + extra

    if not last <= _as_time(state.get("complete_at") or 0):
        lost["since"] = _int(lost.get("since")) + extra
    if last == last and not last <= _as_time(lost.get("last") or 0):
        lost["last"], lost["reason"] = last, str(alost.get("reason"))[:300]
    state["lost"] = lost
    if last == last and not last <= _as_time(state.get("last_tried") or 0):
        state["last_tried"] = last
    tk = taken.get("kinds") if isinstance(taken.get("kinds"), dict) else {}

    more = {k: _int(kinds.get(k)) - _int(tk.get(k)) for k in COUNTED}
    first = _as_time(aside.get("first_due"))
    if not math.isfinite(first):
        first = last
    _counted(state, more, first if math.isfinite(first) else None)

    if more["due"] > 0 and math.isfinite(first):
        counts = state["counts"]
        if first < _as_time(counts.get("since")):
            counts["since"] = first
    state["aside_taken"] = {"count": _int(alost.get("count")),
                            "kinds": {k: _int(kinds.get(k)) for k in COUNTED if k in kinds}}


def _copy_warning(state: dict) -> str | None:
    if state.get("copies_off"):
        return (
            f"The record holds its limit of {COPIES_MAX:,} bytes (text copies, "
            "browser histories, events and listings): no text file is copied any "
            "more, and a browser history only over its earlier copy; listings and "
            "events go on."
        )
    held = _int(state.get("held"))
    if held >= COPIES_MAX * 3 // 4:
        return (
            f"The record holds {held:,} of at most "
            f"{COPIES_MAX:,} bytes: at that limit no text file is copied any more."
        )
    return None


def _counts_line(state: dict, tz: str) -> Optional[str]:
    """Every round that fell due since counting began, with what became of it (COUNTED), for
    the owner's view; None before any fell due."""
    c = state.get("counts")
    if not isinstance(c, dict):
        return None
    n = {k: _int(c.get(k)) for k in COUNTED}
    ended = sum(n[k] for k in ("not_made", "not_started", "unanswered", "stopped", "not_kept",
                               "taken"))
    open_ = max(0, n["due"] - ended)
    return (
        f"Rounds that fell due since {_when(c.get('since'), tz)}: {n['due']:,}. Of them: "
        f"{n['taken']:,} taken in ({n['complete']:,} complete, "
        f"{max(0, n['taken'] - n['complete']):,} cut short or failed part way); "
        f"{n['not_kept']:,} not kept; {n['not_made']:,} not made (nothing sent to the model's "
        f"machine); {n['not_started']:,} not started (its connection to the model's machine could "
        f"not be started on this PC); {n['unanswered']:,} with no complete step reply; "
        f"{n['stopped']:,} ended by a stop (nothing kept); {open_:,} with no outcome "
        f"recorded (under way or being taken in, or its outcome could not be written, or "
        f"the harness ended while it ran)."
    )


def _lost_in(state: dict, reason: str, now: float) -> None:
    lost = state.get("lost") if isinstance(state.get("lost"), dict) else {}
    lost["count"] = int(lost.get("count", 0)) + 1
    lost["since"] = int(lost.get("since", 0)) + 1
    lost["last"] = now
    lost["reason"] = _plain(reason, 300)
    state["lost"] = lost
    state["last_tried"] = now


def _span(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:.0f} seconds"
    if seconds < 7200:
        return f"{seconds / 60:.0f} minutes"
    return f"{seconds / 3600:.1f} hours"


def _esc(raw, limit: int = 300) -> str:
    """A text or bytes from the model's machine as a plain line for the host log: every character
    that is not printable ASCII escaped (controls, bidirectional marks), cut to `limit`."""
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw[:limit * 4]).decode("utf-8", "backslashreplace")
    text = ascii(str(raw))[1:-1]
    return text if len(text) <= limit else text[:limit] + "..."


_SHOWN = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\\": "\\\\"}
_HIDDEN = ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn", "Mn", "Me")





_INVISIBLE = frozenset((0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F,
                        0x2800, 0x3164, 0xFFA0))
_INVISIBLE_RANGES = ((0xFE00, 0xFE0F), (0xE0100, 0xE01EF))


def _invisible(ch: str) -> bool:
    n = ord(ch)
    if n in _INVISIBLE or any(a <= n <= b for a, b in _INVISIBLE_RANGES):
        return True
    return ch != " " and unicodedata.category(ch) == "Zs"


def _escaped(text: str, quote: str = "") -> str:
    out = []
    for ch in text:
        if ch in _SHOWN:
            out.append(_SHOWN[ch])
        elif ch == quote:
            out.append("\\" + ch)
        elif unicodedata.category(ch) in _HIDDEN or _invisible(ch):
            n = ord(ch)
            out.append(f"\\x{n:02x}" if n < 0x100 else f"\\u{n:04x}" if n < 0x10000
                       else f"\\U{n:08x}")
        else:
            out.append(ch)
    return "".join(out)


def _show(value, limit: int = 500) -> str:
    """A value from the model's machine (a name, a link, an address, a title) as the owner is shown it:
    quoted, every character that could end a line, start one or reorder text (newline, return,
    tab, the control and format characters, line and paragraph separators, bidirectional marks)
    shown escaped, cut to `limit` characters with the rest counted."""
    if value is None:
        return "(none)"
    text = str(value)
    more = f" (and {len(text) - limit:,} characters more)" if len(text) > limit else ""
    return '"' + _escaped(text[:limit], '"') + '"' + more





NOT_UTF8 = " [its name is not UTF-8 text: each \\x{..} is a byte of it as the model's machine gave it]"


def _shown_path(e: dict, limit: int = 500) -> str:
    """An event's path as the owner is shown it (_show); a name that is not UTF-8 text, from the
    bytes the model's machine gave (`path_bytes`), each byte that is not text as \\x{..}, with NOT_UTF8
    after it. An early event has only its decoded path."""
    raw = e.get("path_bytes")
    if not isinstance(raw, str) or len(raw) > 2 * ENTRY_MAX:
        return _show(e.get("path"), limit)
    try:
        data = base64.b64decode(raw, validate=True)
    except ValueError:
        return _show(e.get("path"), limit)
    try:
        return _show(data.decode("utf-8"), limit)
    except UnicodeDecodeError:
        pass
    text = data.decode("utf-8", "surrogateescape")
    more = f" (and {len(text) - limit:,} characters more)" if len(text) > limit else ""
    shown = "".join(f"\\x{{{ord(ch) - 0xDC00:02x}}}" if 0xDC80 <= ord(ch) <= 0xDCFF
                    else _escaped(ch, '"') for ch in text[:limit])
    return '"' + shown + '"' + more + NOT_UTF8


def _as_shown(e: dict) -> str:
    """An event's path as its line shows it, between the quotes, whole (`files record --path`
    takes it so)."""
    shown = _shown_path(e, 1 << 20)
    if shown.endswith(NOT_UTF8):
        shown = shown[:-len(NOT_UTF8)]
    return shown[1:-1] if shown.startswith('"') and shown.endswith('"') else shown


def _plain(value, limit: int = 2000) -> str:
    """A line the PC made (which may hold a value of the model's, and in a record of the earlier form
    did so unescaped): every such character shown escaped, never acted on."""
    text = str(value)
    return _escaped(text[:limit]) + ("..." if len(text) > limit else "")


def _note_text(value, limit: int = 2000) -> str:
    """A note's text: made by the PC with every value of the model's already escaped once (_show,
    _esc), so its backslashes are shown as they are (escaped again, a path's \\n read \\\\n,
    unlike the same path in an event's line); every character that could end a line, start one
    or reorder text is still shown escaped, never acted on."""
    text = str(value)
    if _OLD_LEARN in text:
        text = text.partition("python -m harness.owner --life ")[0] + "[older command omitted]"
    return "".join(ch if ch == "\\" else _escaped(ch) for ch in text[:limit]) \
        + ("..." if len(text) > limit else "")


WAL_PENDING = 2
UNVERIFIED_HALF = -1
DEFERRED_SIZE = -2


def _waiting_browser(db, path):
    if _listed_browser(db, path):
        return True
    return db.execute("SELECT 1 FROM missed_halves WHERE p = ?", (path,)).fetchone() is not None


def _retry_order(waiting, job):
    """Let deferred pairs go before failed attempts, retaining first-seen times for notes."""
    attempted = {
        p.removesuffix("-wal")
        for p, size in (job.get("due") or {}).items()
        if size != DEFERRED_SIZE
    }
    previous = {p: i for i, p in enumerate(job.get("waiting") or {})}
    oldest = sorted(waiting)[:WAITING_MAX]
    oldest.sort(
        key=lambda item: (
            item[1].removesuffix("-wal") in attempted,
            previous.get(item[1], WAITING_MAX),
        )
    )
    return {p: since for since, p in oldest}


def _next_marker(stream):
    pos = stream.tell()
    try:
        return stream.readline(16).rstrip(b"\r\n")
    finally:
        stream.seek(pos)


def _offered_size(stream, size):
    """Reserve room only for a copy. A deferred file remains on the waiting list."""
    marker = _next_marker(stream)
    if marker == b"@@deferred":
        return DEFERRED_SIZE
    return max(0, min(int(size), BROWSER_CAP)) if marker == b"@@c" else -1


def _copies_summary(j):
    if j["copying"]:
        return f"{j['c']['kept']:,} text copies kept"
    kept = f"{len(j['browser'])} browser files replaced" if j["browser"] else "no copies kept"
    return f"{kept}: the record holds its limit of {COPIES_MAX:,} bytes"


def _browser_name(row):
    """Keep byte names distinct from UTF-8 names containing literal backslashes."""
    if "pb" in row:
        return "bytes:" + quote_from_bytes(base64.b64decode(row["pb"]))
    return row["p"]


def _browser_bytes(path):
    if path.startswith("bytes:"):
        return unquote_to_bytes(path[6:])
    return path.encode()


def _browser_key(path):
    return key_of(named("p", _browser_bytes(path)))


def _listed_browser(db, path):
    """Includes regular files carried from an earlier listing until confirmed gone."""
    return (
        db.execute(
            "SELECT 1 FROM entries WHERE k = ? AND t = 'f'", (_browser_key(path),)
        ).fetchone()
        is not None
    )


def _is_browser(path: str) -> bool:
    return path.endswith(("/places.sqlite", "/places.sqlite-wal", "/History")) and any(
        fnmatch.fnmatchcase(path, g) for g in BROWSER_FILES)


def _copy_key(sha: str) -> int:
    """The first 60 bits of a sha256 (hex), as copies are looked up by."""
    try:
        return int(sha[:15], 16)
    except ValueError:
        return -1


def _sig(r: dict) -> str:
    """What `_same` compares, as one string."""
    return "\0".join(str(r.get(f)) for f in SAME_FIELDS)


def _row(k: str, r: dict, seen: int = 0) -> tuple:
    p = path_of(r)
    return (k, _sig(r), json.dumps(r, ensure_ascii=False), r.get("t"),
            p.rsplit("/", 1)[0] or "/", float(r.get("ct") or 0), seen)


def _packed(data: bytes) -> bytes:
    small = zlib.compress(data) if len(data) >= PACK_MIN else data
    return small if len(small) < len(data) else data


def _unpacked(data: bytes, sha: str) -> bytes | None:
    """A kept copy's bytes: as they are when they hash to its sha256 (copies kept before they
    were compressed, and those that do not get smaller), else decompressed, never past COPY_CAP.
    None when neither hashes to it."""
    if hashlib.sha256(data).hexdigest() == sha:
        return data
    try:
        data = zlib.decompressobj().decompress(data, COPY_CAP)
    except zlib.error:
        return None
    return data if hashlib.sha256(data).hexdigest() == sha else None


def _write_entries(db, rows: list[tuple]) -> None:
    """Entries new or changed (`_row`), each kept at its rowid, with the round it was listed in."""
    db.executemany(
        "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(k) DO UPDATE SET "
        "sig = excluded.sig, rec = excluded.rec, t = excluded.t, parent = excluded.parent, "
        "ct = excluded.ct, seen = excluded.seen",
        rows,
    )
    db.executemany(
        "INSERT OR REPLACE INTO seen SELECT rowid, seen FROM entries WHERE k = ?",
        ((row[0],) for row in rows),
    )


HISTORY_TABLES = {"firefox": ("moz_historyvisits", "moz_places", "moz_annos",
                               "moz_anno_attributes"),
                  "chromium": ("visits", "urls", "downloads")}


VALUE_MAX = 4_000_000
HISTORY_LIMITS = ((sqlite3.SQLITE_LIMIT_LENGTH, VALUE_MAX),
                  (sqlite3.SQLITE_LIMIT_SQL_LENGTH, 1_000_000),
                  (sqlite3.SQLITE_LIMIT_COLUMN, 500),
                  (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 200))
PROGRESS_STEPS = 1_000

ID_HIGH = 2 ** 53
TIME_AHEAD = 300.0
HELD_BACK = 60.0

MARK_IDS = 1_000


def _mark_of(value) -> Optional[tuple]:
    """A kept mark as (time, id), both numbers; None when it is not one."""
    if isinstance(value, list) and len(value) == 2:
        t, i = value
        if isinstance(i, list):
            i = max([x for x in i if _is_whole(x)], default=-(2 ** 63))
        if isinstance(t, (int, float)) and not isinstance(t, bool) and _is_whole(i):
            return (t, i)
    return None


def _time_window(db, path, history, last, what):
    """A cut can leave many more id rows ahead than MARK_IDS. On the same
    verified pair, keep the original id ceiling until the time scan catches up.
    A changed or uncertain pair needs the current ceiling and bounded markers.
    """
    previous = last.get(what + "_pending")
    current = {"below": history["below"], "latest": last.get(what + "_t")}
    if db is None or (not previous and history["below"] == history["top"]):
        return current
    hashes = []
    for part in (path, path + "-wal"):
        row = db.execute(
            "SELECT rec FROM entries WHERE k = ? AND t = 'f'", (_browser_key(part),)
        ).fetchone()
        if not row and part != path:
            break
        digest = json.loads(row[0]).get("h") if row else None
        if not isinstance(digest, str) or not HEX64.fullmatch(digest):
            return current
        hashes.append(digest)
    if isinstance(previous, dict) and previous.get("hashes") == hashes:
        return previous
    current["hashes"] = hashes
    return current


def _time_mark(last: dict, what: str, times: list, cap, history: dict) -> None:
    """Remember rows emitted by id beyond the committed time cursor.

    For a high id the time scan can still end before the newest id batch.
    Only prune once its actual stopping point is known, including on retries.
    """
    mark = _mark_of(last.get(what + "_t"))
    by_time = (history.get("top") or 0) > ID_HIGH
    start = _mark_of(history.get("mark0"))
    ahead = last.get(what + "_ahead")
    limit = MARK_IDS + HISTORY_BATCH if by_time else MARK_IDS
    ahead = collections.deque(ahead if isinstance(ahead, list) else [], maxlen=limit)
    for t, i in times:
        if t > cap or (by_time and (start is None or (t, i) > start)):
            ahead.append([t, i])
        if t <= cap and (mark is None or (t, i) > mark):
            mark = (t, i)
    if mark is not None:
        last[what + "_t"] = list(mark)
    if by_time and len(ahead) > MARK_IDS:


        last[what + "_ahead"] = sorted(
            ahead, key=lambda row: (_is_whole(row), _mark_of(row) or ())
        )[-MARK_IDS:]
    elif ahead:
        last[what + "_ahead"] = list(ahead)
    if not by_time:
        _prune_ahead(last, what)


def _ahead_ids(ahead) -> set:
    """The ids kept of rows read past a round's bound (`what`_ahead: [time, id] each, or an id
    alone, the earlier form)."""
    out = set()
    for e in ahead if isinstance(ahead, list) else ():
        i = e[1] if isinstance(e, list) and len(e) == 2 else e
        if _is_whole(i):
            out.add(i)
    return out


def _prune_ahead(last: dict, what: str) -> None:
    """Rows kept as read past a round's bound that the mark has passed since: reading by time
    never reaches them again, so they are let go of (in a history read by id they would
    otherwise be kept to the last MARK_IDS, every round's newest among them)."""
    mark = _mark_of(last.get(what + "_t"))
    ahead = last.get(what + "_ahead")
    if mark is None or not isinstance(ahead, list):
        return
    keep = [e for e in ahead if not (isinstance(e, list) and _mark_of(e) is not None
                                     and _mark_of(e) <= mark)]
    if keep:
        last[what + "_ahead"] = keep
    else:
        last.pop(what + "_ahead", None)
























SCHEMA_MAX = 262_144

DEFINITION_MAX = 8_192

SCHEMA_SECONDS = 2.0
PASSING_ROUNDS = 32

SCHEMA_HEAP = 64 << 20
STRUCTURE_ROWS = 500
KNOWN_FILE = Path(__file__).with_name("browser_structures.json")
LEARNED_FILE = "known-structures.json"
LEARNED_MAX = 64
STRUCTURE_SAID = 3
_SPACES = re.compile(rb"[ \t\n\r]+")







_STRUCTURE_SIZE = ("SELECT coalesce(sum(coalesce(length(CAST(type AS BLOB)), 0) + "
                   "coalesce(length(CAST(name AS BLOB)), 0) + "
                   "coalesce(length(CAST(tbl_name AS BLOB)), 0) + "
                   "coalesce(length(CAST(sql AS BLOB)), 0)), 0), count(*) FROM sqlite_master")
_STRUCTURE_LIST = ("SELECT typeof(type), type, typeof(name), name, typeof(tbl_name), tbl_name, "
                   "CASE WHEN typeof(rootpage) = 'integer' THEN rootpage END, typeof(sql), sql "
                   "FROM sqlite_master ORDER BY rowid LIMIT ?")
_STRUCTURE_PROBE = r"""
import base64, json, sqlite3, sys, time
sqlite3.connect(":memory:").execute("PRAGMA hard_heap_limit=%d")
until = time.monotonic() + float(sys.argv[7])
try:
    c = sqlite3.connect(sys.argv[1], isolation_level=None)
    for limit, value in ((sqlite3.SQLITE_LIMIT_LENGTH, int(sys.argv[6])),
                         (sqlite3.SQLITE_LIMIT_SQL_LENGTH, int(sys.argv[6])),
                         (sqlite3.SQLITE_LIMIT_COLUMN, 500), (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 200)):
        c.setlimit(limit, value)
    if hasattr(sqlite3, "SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE"):
        c.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    c.set_progress_handler(lambda: time.monotonic() > until, 100)
    c.execute("PRAGMA trusted_schema=OFF")
    c.text_factory = bytes
    size, n = c.execute(sys.argv[2]).fetchone()
    out = {"size": size, "n": n}
    if size <= int(sys.argv[4]) and n <= int(sys.argv[5]):
        out["rows"] = [[["b", base64.b64encode(v).decode()] if isinstance(v, bytes) else v
                        for v in r] for r in c.execute(sys.argv[3], (int(sys.argv[5]) + 1,))]
except (sqlite3.Error, MemoryError) as e:
    out = {"error": type(e).__name__, "why": str(e)[:200]}
print(json.dumps(out))
"""


class _Unread(Exception):
    """A browser history whose structure could not be read within this record's bounds."""


class _Passing(_Unread):
    """One that says nothing sure about the file: the reading ran out of time, or its process
    gave no answer (a busy PC does that to any file). Made again in a later round."""


def _norm(sql: bytes) -> bytes:
    """A definition as it is compared: each run of space, tab, line feed and carriage return
    one space, the ends trimmed; every other byte as it is (see above)."""
    return _SPACES.sub(b" ", sql).strip(b" ")


def _structure_read(copy: Path, go=None) -> dict:
    """Every entry of the structure of a copy of the model's browser database (with its -wal), read
    as data in a process of its own (see _STRUCTURE_PROBE): {"size": bytes of its text, "n":
    entries, "rows": [(typeof type, type, typeof name, name, typeof tbl_name, tbl_name, rootpage
    or None, typeof sql, sql), ...] as bytes, at most STRUCTURE_ROWS + 1; None past SCHEMA_MAX or
    STRUCTURE_ROWS}. That process is ended at SCHEMA_SECONDS or at a stop (_GivenUp). _Unread
    when it cannot be read so: one value past DEFINITION_MAX, past its memory, or a file SQLite
    cannot read; _Passing past its time, or with no answer from that process. Whatever the file
    holds, this costs this process nothing but the answer (at most about SCHEMA_MAX in
    base64)."""
    proc = subprocess.Popen(
        [sys.executable, "-I", "-c", _STRUCTURE_PROBE % SCHEMA_HEAP, str(copy), _STRUCTURE_SIZE,
         _STRUCTURE_LIST, str(SCHEMA_MAX), str(STRUCTURE_ROWS), str(DEFINITION_MAX),
         str(SCHEMA_SECONDS - 0.5)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}))
    until = time.monotonic() + SCHEMA_SECONDS
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                stopped = go is not None and not go()
                if stopped or time.monotonic() > until:
                    proc.kill()
                    proc.communicate()
                    if stopped:
                        raise _GivenUp
                    raise _Passing(f"not within {SCHEMA_SECONDS:g} seconds")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    try:
        got = json.loads(out) if proc.returncode == 0 and len(out) < 4 * SCHEMA_MAX else None
        if isinstance(got, dict) and "error" in got:
            why = str(got.get("why"))
            if "too big" in why:
                raise _Unread(f"an entry's type, name, table or definition is longer than this "
                              f"record reads ({DEFINITION_MAX:,} bytes)")
            if got.get("error") == "MemoryError" or "out of memory" in why:
                raise _Unread(f"its structure takes more memory than this record gives it "
                              f"({SCHEMA_HEAP >> 20} MB)")
            if why == "interrupted":
                raise _Passing(f"not within {SCHEMA_SECONDS - 0.5:g} seconds")
            raise _Unread(f"{_esc(got.get('error'), 40)}: {_esc(why, 200)}")
        size, n = got["size"], got["n"]
        if not (_is_whole(size) and _is_whole(n)):
            raise ValueError
        rows = got.get("rows")
        if rows is not None:
            rows = [tuple(base64.b64decode(v[1]) if isinstance(v, list) else v for v in r)
                    for r in rows]
    except (TypeError, ValueError, KeyError, IndexError):
        last = (err.decode("utf-8", "replace").strip().splitlines() or ["no answer"])[-1]
        raise _Passing(_esc(last, 200)) from None
    return {"size": size, "n": n, "rows": rows}


def _entries_of(rows: list) -> list:
    """The model's structure's entries as they are compared: (type, name, table, definition `_norm`ed
    or None), each as bytes, with its rootpage; an entry with a value of another kind (a name
    that is not text, a definition stored as bytes) is kept with the kind in its place, so it
    matches nothing known."""
    out = []
    for tt, t, nt, n, bt, b, root, st, sql in rows:
        key = tuple(v if k == b"text" else b"\0" + bytes(str(k), "ascii", "replace")
                    for k, v in ((tt, t), (nt, n), (bt, b)))
        if st == b"text":
            key += (_norm(sql),)
        elif st == b"null":
            key += (None,)
        else:
            key += (b"\0" + bytes(str(st), "ascii", "replace"),)
        out.append((key, root))
    return out


def _load_known(path: Path) -> list:
    """The structures of a file in KNOWN_FILE's form: [{"browser", "label", "entries"
    (frozenset of compared entries)}]; [] when it is not there or not of that form."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for s in data.get("structures", []) if isinstance(data, dict) else []:
        if not isinstance(s, dict) or s.get("browser") not in HISTORY_TABLES \
                or not isinstance(s.get("entries"), list):
            continue
        entries = set()
        for e in s["entries"]:
            if not (isinstance(e, list) and len(e) == 4 and all(isinstance(x, str) for x in e[:3])
                    and (e[3] is None or isinstance(e[3], str))):
                entries = set()
                break
            entries.add(tuple(x.encode("utf-8") for x in e[:3])
                        + (None if e[3] is None else _norm(e[3].encode("utf-8")),))
        if entries:

            label = "".join(c if 32 <= ord(c) < 127 else "?" for c in str(s.get("label")))
            out.append({"browser": s["browser"], "label": label[:200],
                        "entries": frozenset(entries)})
    return out


_SHIPPED: Optional[list] = None


def _shipped() -> list:
    """The structures the browsers make, as KNOWN_FILE lists them (read once)."""
    global _SHIPPED
    if _SHIPPED is None:
        _SHIPPED = _load_known(KNOWN_FILE)
    return _SHIPPED


def _known(folder: Path) -> list:
    """Every structure known for a life: the browsers' own (KNOWN_FILE), then those the owner
    added (LEARNED_FILE in the record's folder `folder`)."""
    return _shipped() + _load_known(folder / LEARNED_FILE)


def _known_mark(known: list, kind: str) -> str:
    """What the known structures of a browser are, in short (when it changes, a history held
    back is looked at again)."""
    own = sorted(sorted(map(repr, s["entries"])) for s in known if s["browser"] == kind)
    return hashlib.sha256(repr(own).encode()).hexdigest()[:16]


def _name(value: bytes, limit: int = 80) -> str:
    """A name of the model's structure as a note shows it: quoted, every character that is not plain
    printable ASCII escaped (a letter of another alphabet that looks like a Latin one is shown
    as its code, so a look-alike is seen as one)."""
    return '"' + _esc(value, limit).replace('"', '\\"') + '"'


def _structure_verdict(read: dict, kind: str, known: list) -> Optional[str]:
    """None when every entry of the model's structure (`_structure_read`) is an entry of one known
    structure of the model's browser (`kind`), each with a place of its own in the file (its rootpage,
    for a table or index), no name twice, and it has every table of that structure that the
    record reads; else what differs from the nearest one (the fewest differences), at most
    STRUCTURE_SAID of them named, every value of the model's escaped."""
    if read["rows"] is None:
        if read["size"] > SCHEMA_MAX:
            return f"its structure text is {read['size']:,} bytes, more than this record reads " \
                   f"({SCHEMA_MAX:,})"
        return f"it has {read['n']:,} entries, more than this record reads ({STRUCTURE_ROWS:,})"
    rows = _entries_of(read["rows"])
    if len(rows) > STRUCTURE_ROWS:
        return f"it has more than {STRUCTURE_ROWS:,} entries, more than this record reads"
    own = [s for s in known if s["browser"] == kind]
    if not own:
        return "no structure of this browser's history is known to this record"
    always = []
    names: dict = {}
    roots: dict = {}
    for key, root in rows:
        names.setdefault(key[1].lower(), []).append(key)
        if key[0] in (b"table", b"index"):
            roots.setdefault(root, []).append(key)
    for keys in names.values():
        if len(keys) > 1:
            always.append(f"{_name(keys[0][1])} names {len(keys)} entries")
    for root, keys in roots.items():
        if not _is_whole(root) or root <= 0 or len(keys) > 1:
            always.append(f"{_name(keys[0][1])} ({_esc(keys[0][0], 20)}) has no place of its own "
                          f"in the file")
    have = {k[1].lower() for k, _ in rows if k[0] == b"table"}
    best = None
    for s in own:
        diffs = list(always)
        theirs = {(k[0], k[1].lower()) for k in s["entries"]}
        for key, _ in rows:
            if key in s["entries"]:
                continue
            if (key[0], key[1].lower()) in theirs:
                diffs.append(f"{_name(key[1])} ({_esc(key[0], 20)}) is defined otherwise")
            else:
                diffs.append(f"{_name(key[1])} ({_esc(key[0], 20)}) is not in it")
        for table in HISTORY_TABLES[kind]:
            t = table.encode()
            if (b"table", t) in theirs and t not in have:
                diffs.append(f'the table "{table}" is missing')
        if not diffs:
            return None
        if best is None or len(diffs) < len(best[0]):
            best = (diffs, s)
    diffs, s = best
    more = len(diffs) - STRUCTURE_SAID
    return (f"compared with the nearest known structure, {s['label']}: "
            + "; ".join(diffs[:STRUCTURE_SAID]) + (f"; and {more:,} more" if more > 0 else ""))


_OLD_LEARN = 'files record --learn-structure "'


def _history_ref(path: str) -> str:
    """An opaque selector for a kept history. The machine path is only display text."""
    return "history-" + hashlib.sha256(path.encode("utf-8")).hexdigest()


def _learn_command(life: Path | None, ref: str) -> str:
    folder = f'"{life}"' if life is not None else "<life folder>"
    return f"python -m harness.owner --life {folder} files record --learn-structure {ref}"


def _local_note(value, record: Record | None) -> str:
    """A copy may have inherited the original command in its cache or its past events."""
    text = str(value)
    detail, marker, command = text.rpartition("python -m harness.owner --life ")
    if not marker:
        return text
    _, flag, ref = command.rpartition(" files record --learn-structure ")
    if not flag or not re.fullmatch("history-[0-9a-f]{64}", ref):
        return text
    life = record._life_folder() if record is not None else None
    local = _learn_command(life, ref)
    return _note_text(detail, max(0, 2000 - len(local) - 3)) + local


def _structure_note(db_path: str, why: str, unread: bool = False, life: Path | None = None) -> str:
    """The note of a browser history held back by the known-structure rule (said every round
    while it holds); `life`: the life's folder, for the owner's command."""
    head = f"could not be read ({why})" if unread else f"is not one this record knows ({why})"
    note = (
        f"the structure of the browser history {_show(db_path)} {head}: its visits and "
        "downloads are not read; the proxy's record of the model's connections is not affected"
    )
    if unread:
        return note
    suggestion = (
        "; if this is the model's browser's own (after an update, say), the owner "
        f"can look at it and add it: {_learn_command(life, _history_ref(db_path))}"
    )
    return _note_text(note, max(0, 2000 - len(suggestion) - 3)) + suggestion


def _again_said(rounds: Optional[int]) -> str:
    """The end of that note for a reading that failed in passing: when it is made again (None:
    the file's own answer, nothing to add)."""
    if rounds is None:
        return ""
    return "; tried again " + ("next round" if rounds == 1 else
                               f"in {rounds:,} rounds, or sooner if its kept copy changes")




_SQLITE_OWN = {("table", "sqlite_sequence", "sqlite_sequence",
                "CREATE TABLE sqlite_sequence(name,seq)"),
               ("table", "sqlite_stat1", "sqlite_stat1", "CREATE TABLE sqlite_stat1(tbl,idx,stat)")}
_REFUSED_WORDS = re.compile(r"\b(VIRTUAL|AS|GENERATED|SELECT|WHERE|TRIGGER|VIEW|TEMP|TEMPORARY)\b",
                            re.I)
_COLLATE = re.compile(r"\bCOLLATE\b\s*([^\s,)]*)", re.I)
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`(?:[^`]|``)*`|\[[^\]]*\]")


def _has_row_ids(con, table: str) -> bool:
    """Only called with names from HISTORY_TABLES. History reads use bytes for text."""
    plan = con.execute(f'EXPLAIN SELECT id FROM "{table}"')
    reads = {_decoded(row[1]) for row in plan} & set(_READS_ID)
    return bool(reads) and reads <= {"Rowid", "IdxRowid"}


def _structure_statements(entries):
    """Check the plain ASCII definitions before any statement can run in memory."""
    out = []
    build = []
    for t, n, tb, sql in entries:
        what = f'"{n}" ({t})'
        if t not in ("table", "index"):
            out.append(f"{what}: only tables and indexes can be known")
            continue
        if n.lower().startswith("sqlite_"):
            if (t, n, tb, sql) in _SQLITE_OWN or (
                t == "index" and sql is None and n.startswith("sqlite_autoindex_" + tb + "_")
            ):
                continue
            out.append(f"{what}: a name SQLite keeps for itself, not as SQLite makes it")
            continue
        if sql is None or not sql.startswith(
            ("CREATE TABLE ",) if t == "table" else ("CREATE INDEX ", "CREATE UNIQUE INDEX ")
        ):
            out.append(f"{what}: its definition is not a plain CREATE {t.upper()}")
            continue
        if "--" in sql or "/*" in sql:
            out.append(f"{what}: its definition holds a comment")
        bare = _QUOTED.sub("", sql)
        if any(" " in q for q in _QUOTED.findall(sql)) or any(c in bare for c in "'\"`["):
            out.append(f"{what}: its definition has a space inside quotes, or a quote not closed")
        word = _REFUSED_WORDS.search(sql)
        if word:
            out.append(f"{what}: its definition holds the word {word.group(1).upper()}")
        for m in _COLLATE.finditer(sql):
            if m.group(1).upper() not in ("BINARY", "NOCASE", "RTRIM"):
                out.append(f"{what}: a collation other than BINARY, NOCASE and RTRIM")
        if t == "index" and (sql.count("(") != 1 or sql.count(")") != 1):
            out.append(f"{what}: an index of something other than plain columns")
        build.append((0 if t == "table" else 1, sql))
    return out, build


def _learnable(entries: list, kind: str) -> list:
    """Only rebuild checked CREATE TABLE and CREATE INDEX statements. Require exact
    reproduction, plain columns and row identifiers for every table in a history query."""
    out, build = _structure_statements(entries)
    if not any(t == "table" and n == HISTORY_TABLE[(kind, "visit")] for t, n, _, _ in entries):
        out.append(f'it has no table "{HISTORY_TABLE[(kind, "visit")]}"')
    if out:
        return out
    return _check_layout(entries, kind, build)


def _check_layout(entries, kind, build):
    """Verify the proposed layout in a fresh, bounded database."""
    out = []
    mem = sqlite3.connect(":memory:")
    try:
        for limit, value in HISTORY_LIMITS:
            mem.setlimit(limit, value)
        mem.execute("PRAGMA trusted_schema=OFF")
        until = time.monotonic() + SCHEMA_SECONDS
        mem.set_progress_handler(lambda: time.monotonic() > until, PROGRESS_STEPS)
        for _, sql in sorted(build, key=lambda x: x[0]):
            mem.execute(sql)
        made = {
            (t, n, tb, None if sql is None else _norm(sql.encode()).decode())
            for t, n, tb, sql in mem.execute("SELECT type, name, tbl_name, sql FROM sqlite_master")
        }
        listed = {e for e in entries if e[1] != "sqlite_stat1"}
        if made != listed:
            names = sorted({f'"{e[1]}" ({e[0]})' for e in made ^ listed})
            out.append(f"its entries are not what their definitions make ({', '.join(names[:5])})")
        for t, n, _, _ in entries:
            if t != "table" or n.startswith("sqlite_"):
                continue
            if mem.execute(
                "SELECT count(*) FROM pragma_table_xinfo(?) WHERE hidden IN (2, 3)", (n,)
            ).fetchone()[0]:
                out.append(f'"{n}" (table): a generated column')
            for index, partial in mem.execute(
                "SELECT name, partial FROM pragma_index_list(?)", (n,)
            ).fetchall():
                if (
                    partial
                    or mem.execute(
                        "SELECT count(*) FROM pragma_index_xinfo(?) WHERE cid = -2", (index,)
                    ).fetchone()[0]
                ):
                    out.append(f'"{index}" (index): a partial index or one of an expression')
            if n.lower() in HISTORY_TABLES[kind] and not _has_row_ids(mem, n.lower()):
                out.append(f'"{n}" (table): its ids are not the rows\' own numbers')
    except sqlite3.Error as e:
        out.append(f"it cannot be built ({type(e).__name__}: {_esc(e)})")
    finally:
        mem.close()
    return out


def _history_open(copy: Path, kind: str, deadline: float) -> sqlite3.Connection:
    """A temporary copy of the model's browser's database, opened to be read as data: no function of
    its schema trusted, every table read a table (not a view or a trigger's work), any query
    given up past `deadline`. SQLite's own limits are set low for it before anything is read
    (HISTORY_LIMITS): no value (a generated column's included, which SQLite computes here) is
    made longer than VALUE_MAX (printf gives NULL past it, said with the visit; zeroblob and the
    like fail the read, said in a note), nor a schema of absurd width, length or depth taken in.
    Its reads run in the record's own thread, which no stop waits for, each given up at
    `deadline`. A round opens only a copy whose structure is one the record knows
    (Record._hold_unknown): the looks below at a view, a virtual table or a generated column
    among the history tables are a second line, which a known structure never meets."""
    con = sqlite3.connect(copy)
    try:
        for limit, value in HISTORY_LIMITS:
            con.setlimit(limit, value)


        con.text_factory = bytes
        con.execute("PRAGMA trusted_schema=OFF")
        con.set_progress_handler(lambda: time.monotonic() > deadline, PROGRESS_STEPS)
        for name, what, root in con.execute("SELECT name, type, rootpage FROM sqlite_master"):


            table = str(_decoded(name)).lower()
            if table not in HISTORY_TABLES[kind]:
                continue
            if _decoded(what) != "table":
                raise sqlite3.DatabaseError(f"{_show(_decoded(name), 200)} is not a table")



            if root == 0 or not _is_whole(root):
                raise sqlite3.DatabaseError(f"{_show(_decoded(name), 200)} is a virtual table")
            hidden = con.execute("SELECT count(*) FROM pragma_table_xinfo(?) WHERE hidden IN "
                                 "(2, 3)", (_decoded(name),)).fetchone()[0]
            if hidden:
                raise sqlite3.DatabaseError(f"{_show(_decoded(name), 200)} has a generated "
                                            f"column")

            if table != _decoded(name) and not _has_row_ids(con, table):
                raise sqlite3.DatabaseError(f'IDs in "{table}" are not the rows\' own numbers')
    except BaseException:
        con.close()
        raise
    return con


def _decoded(value):
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


def _held(state: dict) -> dict:
    """The browser histories held back (the known-structure rule, or a reading that failed), as
    the state keeps them:
    {path: {"text": its note, "copy": what its kept copy was, "known": what was known, "gap" and
    "again": for a reading that failed in passing, the rounds until it is made again and the
    round it is made in, else None}}."""
    held = state.get("held_structures")
    if not isinstance(held, dict):
        held = state["held_structures"] = {}
    return held


_WHOLE = "typeof({0}) = 'integer'"


def _history_anchor(con, kind, what, row_id):
    """Check one bounded row at the cursor. A title or download target can change in place."""
    rows, _ = _history_rows(con, kind, what, row_id - 1, 1)
    if not rows or rows[0]["id"] != row_id:
        return None
    row = rows[0]
    identity = [row.get(key) for key in ("when", "when_raw", "url")]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _history_marks(con, kind, what, top) -> list:
    """Some rows below the cursor (id and anchor, highest first): where reading goes on when the
    newest rows were removed."""
    marks = {}
    for back in (1, 10, 100, 1000):
        row_id = _history_max(con, kind, what, top - back)
        mark = _history_anchor(con, kind, what, row_id) if row_id and row_id > 0 else None
        if mark is not None:
            marks[row_id] = mark
    return [[row_id, mark] for row_id, mark in marks.items()]


def _history_empty(con, kind, what) -> bool:
    """A missing optional table or a failed query is not evidence of an empty history."""
    source, _, _ = _history_source(kind, what, places=False)
    try:
        return con.execute(f"SELECT 1 FROM {source} LIMIT 1").fetchone() is None
    except sqlite3.Error as error:
        if what != "download" or not _no_table(error):
            raise
        return False


def _history_cursor(con, kind, what, last, before):
    """The highest row, what is said when rows read before are gone or differ, and the row to go
    on after. A confirmed reset affects only this kind of row."""
    top = _history_max(con, kind, what)
    old = last.get(what + "_anchor")
    current = _history_anchor(con, kind, what, top) if top and top > 0 else None
    reset = False
    if before and top is None:
        reset = _history_empty(con, kind, what)
    elif before and top is not None:
        reset = top < before
        if old and not reset:
            anchor = current if top == before else _history_anchor(con, kind, what, before)
            reset = anchor is not None and anchor != old
    event = None
    kept = None
    if reset and top and 0 < max(top, before) <= ID_HIGH:
        kept = next(
            (
                row_id
                for row_id, mark in last.get(what + "_marks") or []
                if row_id <= top and mark == _history_anchor(con, kind, what, row_id)
            ),
            None,
        )
    if kept is not None:
        event = {
            "event": "note",
            "text": f"The newest rows read ({what}) were removed or "
            f"replaced. Reading goes on after id {kept}, so rows after it may be recorded "
            "again.",
        }
        before = kept
    elif reset:
        if top is not None and top >= before:
            event = {
                "event": "note",
                "text": f"The last {what} read at id {before} now differs. Earlier rows "
                "may be recorded again.",
            }
        else:
            event = {"event": "history-cleared", "what": what}
        for key in list(last):
            if key == what or key.startswith(what + "_"):
                del last[key]
        before = 0
    if top is not None:
        last[what + "_anchor"] = current
        last[what + "_marks"] = _history_marks(con, kind, what, top) if current else []
    return top, event, before


def _history_max(con, kind: str, what: str, upto: int = 2**63 - 1) -> int | None:
    """The highest id of a whole number, at most `upto` (a row whose id is text, bytes or a
    fraction never sets where the next round begins)."""
    whole = (_WHOLE + " AND {0} <= :upto").format
    q = {
        ("firefox", "visit"): "SELECT id FROM moz_historyvisits WHERE {w} ORDER BY id DESC "
        "LIMIT 1".format(w=whole("id")),
        ("firefox", "download"): "SELECT a.id FROM moz_annos a JOIN moz_anno_attributes n "
        "ON n.id = a.anno_attribute_id "
        "WHERE n.name = 'downloads/destinationFileURI' AND {w} "
        "ORDER BY a.id DESC LIMIT 1".format(w=whole("a.id")),
        ("chromium", "visit"): "SELECT id FROM visits WHERE {w} ORDER BY id DESC LIMIT 1".format(
            w=whole("id")
        ),
        ("chromium", "download"): "SELECT id FROM downloads WHERE {w} ORDER BY id DESC "
        "LIMIT 1".format(w=whole("id")),
    }[(kind, what)]
    try:
        row = con.execute(q, {"upto": upto}).fetchone()
    except sqlite3.Error as e:
        if what == "download" and _no_table(e):
            return None
        raise
    return row[0] if row is not None and _is_whole(row[0]) else None


def _no_table(error: Exception) -> bool:
    """Whether a read failed only because the table is not there (a browser that keeps no
    downloads there: none, said nothing). Any other failure (an unknown collation of the model's on a
    compared column, a damaged file) makes the history "could not be read", said."""
    return isinstance(error, sqlite3.OperationalError) and str(error).startswith("no such table")


def _history_source(kind: str, what: str, places: bool = True) -> tuple[str, str, str]:
    """Where a kind's rows are read from (FROM ... WHERE <its own condition>, to which more is
    joined with AND), its id column and its time column: for reading the rows
    (`_history_query`), and, without the table of addresses (`places` false: one pass over the
    kind's own table, quick at any size), for counting them (`_history_bands`)."""
    if kind == "firefox":
        if what == "visit":
            return ("moz_historyvisits v" + (" JOIN moz_places p ON p.id = v.place_id"
                                             if places else "") + " WHERE 1",
                    "v.id", "v.visit_date")
        return ("moz_annos a JOIN moz_anno_attributes n ON n.id = a.anno_attribute_id"
                + (" JOIN moz_places p ON p.id = a.place_id" if places else "")
                + " WHERE n.name = 'downloads/destinationFileURI'", "a.id", "a.dateAdded")
    if what == "visit":
        return ("visits v" + (" JOIN urls u ON u.id = v.url" if places else "") + " WHERE 1",
                "v.id", "v.visit_time")
    return "downloads WHERE 1", "id", "start_time"


SUM_MOD = 2_147_483_647
BAND_SECONDS = 0.3
COUNT_SECONDS = 5.0
BY_TIME_SECONDS = 5.0


def _history_bands(con, kind: str, what: str, below: int, mark: tuple, top: int,
                   moved: tuple, skip: set, deadline: float, go=None) -> Optional[dict]:
    """The rows of a kind (its own table: a row with no address, which reading leaves out, is
    counted too) with an id that is a number no higher than `top`, counted in one pass:
    "behind" and "sum": those reading by time never reads (a whole id at or below `below`, a
    time that is a number, at or before `mark` (time, id)) and their ids summed modulo SUM_MOD
    (the same count of other rows gives another sum: some deleted and as many added), as the
    last round left them; "behind_now" and "sum_now": the same up to `top` and `moved`, as
    this round leaves them; "later" and "later_low": those after `moved`, not in `skip` (read
    already by their id), which reading by time reads once this PC's time passes theirs, and
    the oldest of their times; "odd": those whose id is not a whole number or whose time is not
    a number, which it never reads; "odd_ids", "odd_low", "odd_high": the lowest and highest ids
    of those whose id is not a whole number (never read, by id either), and of their times;
    "odd_t", "odd_t_ids": how many have a whole id and a time that is not a number (read by
    their id if they were there when the ids up to theirs were read), and the lowest and
    highest of their ids. Given up after COUNT_SECONDS (its own time, past
    the slice's: what follows it in the slice is given up at `deadline` as before) or at once
    when `go` says no more (a stop). None when they could not be counted."""
    src, i, t = _history_source(kind, what, places=False)
    w = f"(typeof({i}) = 'integer' AND typeof({t}) IN ('integer', 'real'))"
    num = f"typeof({t}) IN ('integer', 'real')"
    odd = f"typeof({i}) != 'integer'"
    behind = f"({i} <= :below AND NOT ({t} > :t OR ({t} = :t AND {i} > :i)))"
    now = f"NOT ({t} > :t2 OR ({t} = :t2 AND {i} > :i2))"
    names = [f":s{n}" for n in range(len(skip))]

    out = f" AND {i} <= :below"
    if names:
        out += f" AND {i} NOT IN ({', '.join(names)})"
    q = (f"SELECT coalesce(sum(CASE WHEN {w} AND {behind} THEN 1 ELSE 0 END), 0), "
         f"coalesce(sum(CASE WHEN {w} AND {behind} THEN {i} % {SUM_MOD} ELSE 0 END), 0), "
         f"coalesce(sum(CASE WHEN {w} AND {now} THEN 1 ELSE 0 END), 0), "
         f"coalesce(sum(CASE WHEN {w} AND {now} THEN {i} % {SUM_MOD} ELSE 0 END), 0), "
         f"coalesce(sum(CASE WHEN {w} AND NOT {now}{out} THEN 1 ELSE 0 END), 0), "
         f"min(CASE WHEN {w} AND NOT {now}{out} THEN {t} END), "
         f"coalesce(sum(CASE WHEN {w} THEN 0 ELSE 1 END), 0), "
         f"min(CASE WHEN {odd} THEN {i} END), max(CASE WHEN {odd} THEN {i} END), "
         f"min(CASE WHEN {odd} AND {num} THEN {t} END), "
         f"max(CASE WHEN {odd} AND {num} THEN {t} END), "
         f"coalesce(sum(CASE WHEN NOT {odd} AND NOT {num} THEN 1 ELSE 0 END), 0), "
         f"min(CASE WHEN NOT {odd} AND NOT {num} THEN {i} END), "
         f"max(CASE WHEN NOT {odd} AND NOT {num} THEN {i} END) "
         f"FROM {src} AND typeof({i}) IN ('integer', 'real') AND {i} <= :top")
    args = {"t": mark[0], "i": mark[1], "below": below, "t2": moved[0], "i2": moved[1],
            "top": top, **{f"s{n}": v for n, v in enumerate(sorted(skip))}}
    with _bounded(con, deadline, COUNT_SECONDS, go=go, beyond=True):
        try:
            row = con.execute(q, args).fetchone()
        except sqlite3.Error:
            return None
    if row is None or not all(_is_whole(v) for v in row[:5] + row[6:7] + row[11:12]):
        return None
    return {"behind": row[0], "sum": row[1], "behind_now": row[2], "sum_now": row[3],
            "later": row[4], "later_low": row[5], "odd": row[6], "odd_ids": [row[7], row[8]],
            "odd_low": row[9], "odd_high": row[10], "odd_t": row[11],
            "odd_t_ids": [row[12], row[13]]}


def _waiting_of(value) -> dict:
    """The browser files waiting to be kept, as the state keeps them: {path: since}."""
    if not isinstance(value, dict):
        return {}
    return {p: float(t) for p, t in list(value.items())[:WAITING_MAX]
            if isinstance(p, str) and isinstance(t, (int, float)) and not isinstance(t, bool)}


def _when_said(at, tz: str) -> str:
    try:
        return fmt_ts(float(at), tz)
    except (TypeError, ValueError, OverflowError):
        return "an earlier round"


_AUTOINCREMENT = re.compile(r"\bAUTOINCREMENT\b", re.I)

_NOT_SQL = re.compile(r"--[^\n]*|/\*.*?(?:\*/|\Z)|'(?:[^']|'')*'?|\"(?:[^\"]|\"\")*\"?"
                      r"|`(?:[^`]|``)*`?|\[[^\]]*\]?", re.S)
HISTORY_TABLE = {("firefox", "visit"): "moz_historyvisits", ("firefox", "download"): "moz_annos",
                 ("chromium", "visit"): "visits", ("chromium", "download"): "downloads"}


def _history_counted_up(con, kind: str, what: str,
                        deadline: float = float("inf")) -> Optional[int]:
    """For a table whose ids only count up (its definition says AUTOINCREMENT, outside its
    comments and quoted text): how far SQLite has counted them (sqlite_sequence; 0 when it holds
    none, or when it could not be read within BAND_SECONDS). SQLite never gives a new row there a
    lower id, and refuses any once the count reaches the top of the range. None for any other
    table, or when not known. The connection is left as it was for what follows."""
    with _bounded(con, deadline):
        return _counted_up(con, HISTORY_TABLE[(kind, what)])


def _counted_up(con, name: str) -> Optional[int]:
    try:
        row = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND "
                          "lower(name) = ?", (name,)).fetchone()
        sql = _decoded(row[0]) if row is not None else None
        if not isinstance(sql, str) or len(sql) > 1_000_000 \
                or not _AUTOINCREMENT.search(_NOT_SQL.sub(" ", sql)):
            return None


        real = con.execute("SELECT count(*) FROM sqlite_master WHERE lower(name) = "
                           "'sqlite_sequence'").fetchone()[0] == 1 and con.execute(
            "SELECT count(*) FROM sqlite_master WHERE lower(name) = 'sqlite_sequence' AND "
            "type = 'table' AND typeof(rootpage) = 'integer' AND rootpage > 0").fetchone()[0] == 1
        if not real:
            return 0
        try:
            seq = con.execute("SELECT seq FROM sqlite_sequence WHERE lower(name) = ? "
                              "ORDER BY seq DESC LIMIT 1", (name,)).fetchone()
        except sqlite3.Error:
            return 0
    except sqlite3.Error:
        return None
    return seq[0] if seq is not None and _is_whole(seq[0]) else 0


_READS_ID = ("Rowid", "IdxRowid", "Column", "VColumn", "Integer", "Int64", "Real", "String8",
             "Null", "Function", "PureFunc", "Variable")


UNJOINED = {("firefox", "visit"): [("visit", "moz_historyvisits v", "v.visit_date",
                                    "SELECT 1 FROM moz_places p WHERE p.id = v.place_id",
                                    "moz_places")],
            ("firefox", "download"): [
                ("annotation", "moz_annos a", "a.dateAdded",
                 "SELECT 1 FROM moz_anno_attributes n WHERE n.id = a.anno_attribute_id",
                 "moz_anno_attributes"),
                ("download", "moz_annos a JOIN moz_anno_attributes n ON n.id = "
                             "a.anno_attribute_id AND n.name = 'downloads/destinationFileURI'",
                 "a.dateAdded", "SELECT 1 FROM moz_places p WHERE p.id = a.place_id",
                 "moz_places")],
            ("chromium", "visit"): [("visit", "visits v", "v.visit_time",
                                     "SELECT 1 FROM urls u WHERE u.id = v.url", "urls")],
            ("chromium", "download"): []}


def _unjoined_notes(con, kind: str, what: str, db_path: str, tz: str, deadline: float,
                    go=None) -> list:
    """The rows of a kind's own table that name no row of the table the reading joins them to
    (no row there has that id: a row taken away, or a value that cannot be matched; its ids
    are the rows' own numbers in every structure the record knows), which no reading here
    takes: counted, with the span of their times, and said every round. Within COUNT_SECONDS
    of their own, given up at a stop (then said)."""
    out = []
    for word, src, t, exists, other in UNJOINED[(kind, what)]:
        q = (f"SELECT count(*), min(CASE WHEN typeof({t}) IN ('integer', 'real') THEN {t} END), "
             f"max(CASE WHEN typeof({t}) IN ('integer', 'real') THEN {t} END) FROM {src} "
             f"WHERE NOT EXISTS ({exists})")
        with _bounded(con, deadline, COUNT_SECONDS, go=go, beyond=True):
            try:
                n, low, high = con.execute(q).fetchone()
            except sqlite3.Error as e:
                if _no_table(e):
                    continue
                out.append(f"whether {word}s of the browser history {_show(db_path)} name no "
                           f"row of its table \"{other}\" could not be counted this round "
                           f"({type(e).__name__}: {_esc(e)})")
                continue
        if not _is_whole(n) or not n:
            continue
        rest = ("any downloads among them are not read" if word == "annotation" else
                f"{'it is' if n == 1 else 'they are'} not read")
        out.append(f"{n:,} {word}{'' if n == 1 else 's'} of the browser history "
                   f"{_show(db_path)} name{'s' if n == 1 else ''} no row of its table "
                   f"\"{other}\" (no row there has that id): "
                   f"{rest}{_time_span(low, high, kind, tz, n=n)}")
    return out


def _time_span(low, high, kind: str, tz: str, one_said: str = "", n: int = 2) -> str:
    """"; their times run from A to B" for two of a browser's raw times (as stored), each
    shown as a moment when it is one, else as its raw value (cut); "" when there is none;
    `one_said`: "; <one_said> at A" for a single time."""
    def one(raw) -> str:
        return _raw_when(raw, kind, tz)
    if low is None and high is None:
        return ""
    if one_said:
        return f"; {one_said} at {one(low)}"
    if n == 1:
        return f"; its time: {one(low)}"
    if low == high or high is None:
        return f"; their times: {one(low)}"
    return f"; their times run from {one(low)} to {one(high)}"


def _raw_when(raw, kind: str, tz: str) -> str:
    """A browser's raw time (as stored) as the owner is shown it: a moment when it is one, else
    its raw value (cut)."""
    when, bad = _history_time(raw, 11_644_473_600.0 if kind == "chromium" else 0.0)
    return fmt_ts(when, tz) if when is not None else f"the raw value {_num(bad)}"


def _num(value) -> str:
    """A number of the model's database as the owner is shown it (any other value: as `_show`)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value)[:40]
    return _show(_decoded(value), 40)


class _bounded:
    """A query on the model's database within BAND_SECONDS (and the connection's `deadline`), given up
    at once when `go` says no more (a stop); the connection then left as it was, given up only
    at `deadline`, for what follows."""

    def __init__(self, con, deadline: float, seconds: Optional[float] = None, go=None,
                 beyond: bool = False):
        self.con, self.deadline = con, deadline
        self.stop = time.monotonic() + (BAND_SECONDS if seconds is None else seconds)
        if not beyond:


            self.stop = min(deadline, self.stop)
        self.go = go

    def _over(self) -> bool:
        if time.monotonic() > self.stop:
            return True
        if self.go is not None:
            try:
                return not self.go()
            except Exception:
                return True
        return False

    def __enter__(self):
        self.con.set_progress_handler(self._over, PROGRESS_STEPS)
        return self

    def __exit__(self, *exc) -> bool:
        deadline = self.deadline
        self.con.set_progress_handler(lambda: time.monotonic() > deadline, PROGRESS_STEPS)
        return False


def _counted_up_text(db_path: str, what: str, counted: int) -> str:
    """The note of a table whose ids only count up, counted near the top of the range."""
    return (f"the browser history {_show(db_path)} counts the ids of its {what}s up "
            f"(AUTOINCREMENT) and has counted to {counted}, near the top of the range, though no "
            f"{what} there has an id that high: once that count reaches the top of the range "
            f"({2 ** 63 - 1}) SQLite refuses any new row there, so later {what}s may not be in "
            f"this file at all")


def _is_whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


TIME_FIRST, TIME_LAST = 0.0, 4_102_444_800.0
URL_MAX, TITLE_MAX = 2_000, 300
STORED = {"blob": "stored as bytes, not as text", "integer": "stored as a number, not as text",
          "real": "stored as a number, not as text",
          "bad": "text that is not valid UTF-8, shown with replacement characters"}


def _history_value(value, stored) -> tuple[Optional[str], Optional[str]]:
    """A value of the model's browser's database that should be text, as kept: (the text, cut in the
    query; how it was stored, when that was not valid text: STORED)."""
    if value is None:
        return None, None
    stored = _decoded(stored)
    if isinstance(value, (bytes, bytearray)):
        try:
            text = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            text = bytes(value).decode("utf-8", "replace")
            if stored == "text":
                return text, STORED["bad"]
        return text, STORED.get(stored)
    return str(value), STORED.get(stored, "stored as a number, not as text")


def _history_time(raw, offset: float) -> tuple[Optional[float], object]:
    """A browser's time (microseconds) as a moment, kept only if it lies between 1970 and
    2100; else None, with the raw value (cut) to be shown as it was."""
    try:
        t = float(raw) / 1e6 - offset
    except (TypeError, ValueError, OverflowError):
        t = float("nan")
    if TIME_FIRST <= t < TIME_LAST:
        return t, None
    return None, raw if isinstance(raw, (int, float)) else str(raw)[:40]


def _history_query(kind: str, what: str, by_time: bool = False) -> tuple[str, float, str]:
    """The query of a kind's rows (each value cut in the query: URL_MAX, TITLE_MAX; a time to
    40 characters unless it is a number), the offset of the browser's times, and its time
    column. By id: rows after an id, `?, ?` = (after, limit). `by_time`: rows with a whole id at
    or below an id and a time that is a number, strictly after a (time, id) and at most a
    time, in (time, id) order: `?, ?, ?, ?, ?, ?` = (upto, time, time, id, to, limit)."""
    u, t = f"substr(%s, 1, {URL_MAX})", f"substr(%s, 1, {TITLE_MAX})"
    c = ("CASE WHEN typeof(%s) IN ('integer', 'real') THEN %s ELSE substr(%s, 1, 40) END")

    def cols(when: str, url: str, other: str, cut) -> str:
        end = TITLE_MAX if what == "visit" else URL_MAX
        return (
            f"{c % (when, when, when)}, {u % url}, typeof({url}), {cut % other}, "
            f"typeof({other}), length(substr({url}, {URL_MAX + 1}, 1)), "
            f"length(substr({other}, {end + 1}, 1))"
        )

    def where(i: str, when: str) -> str:
        if not by_time:
            return f"{i} > ?", f"ORDER BY {i} LIMIT ?"
        return (f"typeof({i}) = 'integer' AND {i} <= ? AND typeof({when}) IN ('integer', 'real') "
                f"AND ({when} > ? OR ({when} = ? AND {i} > ?)) AND {when} <= ?",
                f"ORDER BY {when}, {i} LIMIT ?")
    src, i, when = _history_source(kind, what)
    url, other, cut = {("firefox", "visit"): ("p.url", "p.title", t),
                       ("firefox", "download"): ("p.url", "a.content", u),
                       ("chromium", "visit"): ("u.url", "u.title", t),
                       ("chromium", "download"): ("tab_url", "target_path", u)}[(kind, what)]
    w, o = where(i, when)
    return (f"SELECT {i}, {cols(when, url, other, cut)} FROM {src} AND {w} {o}",
            11_644_473_600.0 if kind == "chromium" else 0.0, when)


def _history_out(rows: list, what: str, offset: float) -> tuple[list[dict], dict]:
    """Rows of a kind as kept: a value that is not valid text kept as text and said so
    (_history_value), a time out of 1970 to 2100 kept as its raw value, a row whose id is not a
    whole number left out and counted. With them: {"next": the last id read, if a number,
    "high": the highest whole id read, "skipped": rows left out, "times": (time, id) of each row
    kept whose time is a number, as stored}."""
    info: dict = {"next": None, "high": None, "skipped": 0, "times": []}
    out = []
    name = "title" if what == "visit" else "to"
    for i, raw, url, url_how, other, other_how, url_cut, other_cut in rows:
        if isinstance(i, (int, float)) and not isinstance(i, bool):
            info["next"] = i
        if not _is_whole(i):
            info["skipped"] += 1

            said = _num(i)
            info.setdefault("skip_ids", [said, said])[1] = said
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                tl = info.setdefault("skip_t", [raw, raw])
                tl[0], tl[1] = min(tl[0], raw), max(tl[1], raw)
            continue
        info["high"] = i if info["high"] is None else max(info["high"], i)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            info["times"].append((raw, i))
        when, bad = _history_time(_decoded(raw), offset)
        r = {"id": i, "when": when}
        r["shortened"] = [k for k, cut in (("url", url_cut), (name, other_cut)) if cut]
        for key, value, how in (("url", url, url_how), (name, other, other_how)):
            r[key], stored = _history_value(value, how)
            if key == "url" and value is None:
                stored = (f"no address: none was stored, or one longer than this PC reads "
                          f"({VALUE_MAX:,} bytes)")
            if stored:
                r[key + "_stored"] = stored
        if bad is not None:
            r["when_raw"] = bad
        out.append(r)
    return out, info


def _history_rows(con, kind: str, what: str, after, limit: int) -> tuple[list[dict], dict]:
    """New rows of a browser's history, after `after`, at most `limit` (`_history_query`,
    `_history_out`), with: {"next": where the next batch begins (the last id read, if a
    number), "high": the highest whole id read, "end": whether no row is left after these,
    "skipped": rows left out, "times": as `_history_out`}."""
    q, offset, _ = _history_query(kind, what)
    try:
        rows = con.execute(q, (after, limit)).fetchall()
    except sqlite3.Error as e:
        if what == "download" and _no_table(e):
            return [], {"next": None, "high": None, "end": True, "skipped": 0, "times": []}
        raise
    out, info = _history_out(rows, what, offset)


    info["end"] = len(rows) < limit or info["next"] is None \
        or not isinstance(rows[-1][0], (int, float))
    return out, info


def _history_by_time(con, kind: str, what: str, upto: int, after: tuple, upto_time,
                     skip: set, limit: int) -> tuple[list[dict], dict, Optional[tuple]]:
    """Rows of a kind with a whole id at or below `upto` and a time that is a number (rows
    with any other id or time are never read here, so they can never hold it up), strictly
    after the (time, id) `after` and at most `upto_time` (as the browser stores times), in
    (time, id) order, at most `limit`, leaving out the ids in `skip` (read already, with a time
    past an earlier round's bound). With them, the (time, id) of the last row looked at: where
    the next round goes on, so each row is read once however many share a time. For a browser
    whose highest id is near the top of the range, which then gives new rows lower ids at
    random (_p_history): each is marked as found so."""
    q, offset, _ = _history_query(kind, what, by_time=True)
    try:
        rows = con.execute(q, (upto, after[0], after[0], after[1], upto_time,
                               limit + len(skip))).fetchall()
    except sqlite3.Error as e:
        if what == "download" and _no_table(e):
            return [], {"next": None, "high": None, "skipped": 0, "times": [], "more": False}, None
        raise
    kept, last = [], None
    for r in rows:
        if len(kept) >= limit:
            break
        last = (r[1], r[0])
        if r[0] not in skip:
            kept.append(r)
    out, info = _history_out(kept, what, offset)
    for r in out:
        r["found"] = "by_time"
    info["more"] = len(kept) >= limit or len(rows) >= limit + len(skip)
    return out, info, last


def wire(body: dict) -> bytes:
    """A round's answer as parse_round gives it, back in the form the model's machine writes it
    (ROUND): for Record.take."""
    out = [b"@@now %r\n@@list\n" % float(body.get("now", 0) or 0)]
    listing = bytearray()
    files = []
    for r in body.get("e", []):
        p = base64.b64decode(r["pb"]) if "pb" in r else r["p"].encode("utf-8")
        link = (base64.b64decode(r["lb"]) if "lb" in r else r.get("l", "").encode("utf-8")) \
            if r.get("t") == "l" else b""
        listing += b"\0".join([r.get("t", "f").encode(), b"%o" % int(r.get("m", 0)),
                               b"%d" % int(r.get("u", 0)), b"%d" % int(r.get("g", 0)),
                               b"%d" % int(r.get("s", 0)), repr(float(r.get("mt", 0))).encode(),
                               repr(float(r.get("ct", 0))).encode(), b"%d" % int(r.get("i", 0)),
                               b"%d" % int(r.get("n", 0)), p, link]) + b"\0"
        if "c" in r or "h" in r or "hc" in r or r.get("w"):
            files.append((p, r))
    for kind, paths in ((b"U", body.get("unread", [])), (b"X", body.get("gone", []))):
        for p in paths:
            listing += b"\0".join([kind] + [b""] * 8 + [p.encode("utf-8"), b""]) + b"\0"
    out.append(base64.b64encode(bytes(listing)) + b"\n")
    out.append(b"@@listed %d\n@@files\n" % (0 if body.get("complete") else 137))
    for p, r in files:
        out.append(b"@@f %d\n%s\n" % (int(r.get("s", 0)), base64.b64encode(p)))
        if r.get("w") in ("moved", "big", "deferred"):
            out.append(b"@@%s\n" % r["w"].encode())
        elif r.get("w") == "noread":
            out.append(b"@@c\n\n@@rc 1\n")
        elif "c" in r:
            out.append(b"@@c\n%s\n" % r["c"].encode("ascii"))
        else:
            out.append(b"@@h\n%s  -\n" % r.get("hc", r.get("h", "")).encode("ascii"))
        if not r.get("w"):
            out.append(b"@@db\n@@rc 0\n" if r.get("db") else b"@@rc 0\n")
    if "next" in body:
        out.append(b"@@resume %s\n" % body["next"].encode() if body.get("more") else
                   b"@@done\n")
    return b"".join(out)


def _missing_event_size(error: OSError) -> int:
    """Only a missing day file has a safe starting position of zero after a failed stat."""
    if isinstance(error, FileNotFoundError):
        return 0
    raise _EventSizeError(str(error)) from error


def _last_n(path: Path) -> int:
    """The highest event number in a day's file of the record, read from its end (a line cut
    by a kill is passed over)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 1_048_576))
            tail = f.read().split(b"\n")
    except OSError:
        return 0
    for line in reversed(tail):
        try:
            return int(json.loads(line)["n"])
        except (ValueError, KeyError, TypeError):
            continue
    return 0


def _ends_with_newline(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) == b"\n"
    except OSError:
        return True


def _append_once(path: Path, line: str) -> None:
    """A line appended to a small log unless its end already holds it (a slice done again)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8192))
            if line.encode("utf-8") + b"\n" in f.read():
                return
    except OSError:
        pass
    with open(path, "ab") as f:
        if f.tell() and not _ends_with_newline(path):
            f.write(b"\n")
        f.write(line.encode("utf-8") + b"\n")


def _unlink(path: Path) -> int:
    try:
        Path(path).unlink()
        return 1
    except OSError:
        return 0


NAMED_CHARS = 65_536


NAMED_PATH_MAX = 4_096
NAMED_PARTS = 64
ACTION_CHARS = 70_000


def paths_named(text: str) -> list[str]:
    """The paths a shell command of the model's names in the folders a round does not read whole
    (/tmp, /etc and the like), with the folders between (/tmp/work for /tmp/work/out.txt); at most
    NAMED_MAX. Bounded whatever the command: its first NAMED_CHARS characters, matches of at most
    NAMED_PATH_MAX, empty and "." parts left out, fewer than NAMED_PARTS candidates (unbounded,
    a command of many "/" made memory and time grow with the square of its length)."""
    out: list[str] = []
    seen: set[str] = set()
    for m in _NAMED.finditer(text[:NAMED_CHARS]):
        p = m.group(1).rstrip(".,:)/")
        if len(p) > NAMED_PATH_MAX:
            continue
        parts = [x for x in p.split("/") if x and x != "."]
        lengths = range(2, len(parts) + 1)
        if len(parts) > NAMED_PARTS:


            lengths = [len(parts), *range(3, NAMED_PARTS + 1)]
        for n in lengths:
            q = "/" + "/".join(parts[:n])
            if q not in seen and q not in ROOTS:
                seen.add(q)
                out.append(q)
                if len(out) >= NAMED_MAX:
                    return out
    return out


_COMMAND_STARTS = re.compile(r'"command"\s*:\s*"')
_JSON_STRING_BODY = re.compile(r'(?:[^"\\]|\\.)*')


def _command_of(args: str, whole: bool) -> str:
    """A shell action's command, from its arguments as the archive keeps them (JSON). `whole`:
    the text is all there; else it was cut at ACTION_CHARS, and the command's beginning is read
    as far as it goes."""
    try:
        command = json.loads(args).get("command", "")
        return command if isinstance(command, str) else ""
    except (ValueError, AttributeError, RecursionError):
        if whole:
            return ""
    start = _COMMAND_STARTS.search(args)
    if start is None:
        return ""
    body = _JSON_STRING_BODY.match(args, start.end()).group()
    for cut in range(6):
        try:
            return json.loads('"' + body[:len(body) - cut] + '"')
        except ValueError:
            continue
    return ""


SAME_FIELDS = ("t", "s", "mt", "ct", "i", "m", "u", "g", "l", "lb")
DIR_FIELDS = ("t", "i", "m", "u", "g")


def _same(a: dict, b: dict, fields=SAME_FIELDS) -> bool:
    return all(a.get(f) == b.get(f) for f in fields)


def _event(what: str, r: dict, was: Optional[dict] = None) -> dict:
    e = {"event": what, "path": path_of(r), "type": r.get("t"), "size": r.get("s"),
         "mtime": r.get("mt"), "mode": r.get("m"), "uid": r.get("u"), **_raw_path(r)}
    for src, dst in (("h", "sha256"), ("hc", "sha256_reported"), ("copy", "copy")):
        if r.get(src):
            e[dst] = r[src]
    if r.get("t") == "l":
        e["link_to"] = path_of(r, "l")
    if r.get("w"):
        e["not_read"] = why(r["w"])
    if was is not None:


        e["before"] = {"size": was.get("s"), "mtime": was.get("mt"), "sha256": was.get("h"),
                       "copy": was.get("copy"), "type": was.get("t"), "mode": was.get("m"),
                       "uid": was.get("u")}
        if was.get("hc"):
            e["before"]["sha256_reported"] = was["hc"]
        e["differs"] = [f for f in SAME_FIELDS if was.get(f) != r.get(f)]
    return e


def _raw_path(r: dict) -> dict:
    """A name that is not UTF-8 text, as the model's machine gave it (base64), for the owner's line
    (_shown_path): {"path_bytes": ...}, else nothing. Its "path" stays the decoded form, as
    before, with backslashreplace (by which a name holding a real "\\xff" reads the same)."""
    return {"path_bytes": r["pb"]} if isinstance(r.get("pb"), str) and "p" not in r else {}


_CLEANED: set = set()


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)




HARNESS_WRITES = "harness-writes.jsonl"
HARNESS_WRITES_INDEX = "harness-writes.db"
HARNESS_WRITES_DROPPED = "harness-writes-dropped.json"









NOTES_HIS_PER_HOUR = 300
NOTES_MAX_BYTES = 32 * 2**20
NOTES_TAKEN_BYTES = 2 * 2**20
NOTES_PER_PATH = 200
_SEEN_MAX = 4096


HARNESS_WHAT = {
    "restored": "an earlier version of the notes file, put back by the owner",
    "folder": "folder made by the harness (the program post)",
    "post-folder": "folder the program post makes at post read",
    "made": "put there by the harness (the program post)",
    "listing": "a file listing a message, put there by the harness",
    "answer": "the text of a message, written there by the harness at the model's request (post read)",
    "copy": "the text of a message, written by the harness at the model's request (post read) and "
            "moved here by the program post",
    "pictures": "the list of a message's pictures, written there by the harness at the model's request "
                "(post read)",
    "picture": "a picture with a message, written there by the harness at the model's request "
               "(post read)",
    "request": "a request left by the program post at post read",
    "taken": "a request left by the program post at post read, taken up by the harness",
    "lapsed": "a request left by the program post at post read, which it stopped waiting for",
    "none": "an empty answer of the harness to a request for no message listed (post read)",
    "message-file": "a file that came with a message, put there by the harness",
    "sent-file": "a copy of a file sent with a message, removed by the harness once it was sent",
    "context-end": "a copy of a context-end text of the model's (the model's own words, from the model's end_context "
                   "call or the model's last reply), written there by the harness",
}


def _what(w: dict) -> str:
    """What a note says its file is (as the owner reads it)."""
    k = w.get("k")
    if k == "part":
        return f"written by the harness while it put {w.get('of')} in place"
    if k == "moved-out":
        return f"moved by the harness to {w.get('to')}, once taken as the model's message"
    if k == "moved-in":
        return f"moved here by the harness from {w.get('from')}, once taken as the model's message"
    return HARNESS_WHAT.get(k) or w.get("what") or "written by the harness"


class _Notes:
    """What has been noted, per folder, in this process: notes written once (`seen`), how many
    of "the model's" this hour, and how many were not kept."""
    def __init__(self):
        self.seen: dict = {}
        self.hour = 0.0
        self.his = 0


        self.kept: collections.OrderedDict = collections.OrderedDict()
        self.withdrawals = 0

    def cancel(self, path) -> bool:
        for key in [k for k, (p, _) in self.seen.items() if p == path]:
            del self.seen[key]
        freed = self.kept.pop(path, None)
        if freed is None:
            return False
        self.withdrawals -= freed
        return True

    def admit(self, entry, his, now, size):
        """Whether to append this note, with a separate count for hitting the reserve."""
        path = entry.get("path")
        identity = [entry.get(k) for k in ("path", "sha256", "type", "k", "events")]
        key = json.dumps(identity, sort_keys=True, default=str)
        last = self.seen.get(key, (None, None))[1]
        if last is not None and (entry.get("sha256") is not None or now - last < PATH_ONLY_SLACK):
            return "duplicate"
        if (his and self.his >= NOTES_HIS_PER_HOUR) or size > NOTES_MAX_BYTES:
            return "limit"


        prior = self.kept.get(path, 0)
        pending = len(json.dumps(path, ensure_ascii=False).encode()) + 64 if his else prior
        if his and size + self.withdrawals + pending - prior > NOTES_MAX_BYTES * 3 // 4:
            return "reserved"
        if len(self.seen) >= _SEEN_MAX:
            self.seen.clear()
        self.seen[key] = (path, now)
        self.his += his
        self.withdrawals += pending - prior
        self.kept[path] = pending
        self.kept.move_to_end(path)
        if len(self.kept) > _SEEN_MAX:
            self.withdrawals -= self.kept.popitem(last=False)[1]
        return "keep"


_NOTES: dict[str, _Notes] = {}


def note_harness_writes(s: Settings, entries: list[dict], now: float) -> None:
    """Note files and folders the harness itself writes or moves on the model's machine
    (post.PostMachine, before each write), each with its path, its type ("f" a file, "d" a
    folder), the sha256 of its contents (a file: always; a folder: none) and what it is ("k"),
    so the record marks their events as the harness's, never as the model's (`_mark_harness_writes`).
    An entry with "cancel" withdraws the earlier notes of its path (a write that was not
    made). An entry with "_his" counts against NOTES_HIS_PER_HOUR. A note already written by
    this process is not written again (a folder: not again within PATH_ONLY_SLACK). Bounded:
    see NOTES_HIS_PER_HOUR and NOTES_MAX_BYTES; what is not kept is counted in
    HARNESS_WRITES_DROPPED, which `files record` says."""
    if not entries:
        return
    folder = record_folder(s)
    folder.mkdir(parents=True, exist_ok=True)
    with _NOTE_LOCK:
        mem = _NOTES.setdefault(str(folder), _Notes())
        if now - mem.hour >= 3600 or now < mem.hour:
            mem.hour, mem.his = now, 0
        path = folder / HARNESS_WRITES
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            size = 0
        lines, dropped, reserved = [], 0, 0
        for e in entries:
            e = dict(e)
            his = bool(e.pop("_his", False))
            line = json.dumps({"ts": now, **e}, ensure_ascii=False) + "\n"
            length = len(line.encode("utf-8")) + len(os.linesep) - 1
            if e.get("cancel"):
                if not mem.cancel(e.get("path")):
                    continue
            else:
                decision = mem.admit(e, his, now, size + length)
                if decision != "keep":
                    dropped += decision != "duplicate"
                    reserved += decision == "reserved"
                    continue
            size += length
            lines.append(line)
        if lines:
            text = "".join(lines)


            if path.exists() and not _ends_with_newline(path):
                text = "\n" + text
            with open(path, "a", encoding="utf-8") as f:
                f.write(text)
        if dropped:
            _count_dropped(folder, dropped, now, reserved)


_NOTE_LOCK = threading.Lock()


def _dropped_totals(path: Path) -> dict:
    """Both readers must reject a damaged count rather than start over."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("invalid record of notes not kept")
    total = data.get("count")
    reserved = data.get("reserved", 0)
    if not (_is_whole(total) and _is_whole(reserved) and 0 <= reserved <= total):
        raise ValueError("invalid count of notes not kept")
    return data


def _count_dropped(folder: Path, n: int, now: float, reserved: int = 0) -> None:
    where = folder / HARNESS_WRITES_DROPPED
    try:
        was = _dropped_totals(where)
    except FileNotFoundError:
        was = {"count": 0}
    was = {
        "count": was["count"] + n,
        "reserved": was.get("reserved", 0) + reserved,
        "first": was.get("first", now),
        "last": now,
    }
    _write_atomic(where, json.dumps(was).encode("utf-8"))


def notes_dropped_line(folder: Path, tz: str) -> Optional[str]:
    """The line of `files record` when notes of the harness's writes were not kept."""
    try:
        d = _dropped_totals(folder / HARNESS_WRITES_DROPPED)
        n = d["count"]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return "The count of notes of harness writes not kept could not be read."
    if n <= 0:
        return None
    reserved = d.get("reserved", 0)
    detail = (
        f" {reserved:,} of these exceeded the space for request notes. A quarter is "
        "reserved for other writes, with room also set aside for cancellations."
        if reserved
        else ""
    )
    return (
        f"Notes of files the harness wrote on the model's machine NOT KEPT: {n:,}, from "
        f"{_when(d.get('first'), tz)} to {_when(d.get('last'), tz)} (the limits: "
        f"{NOTES_HIS_PER_HOUR} an hour of those the model's own requests and messages make it "
        f"write, {NOTES_MAX_BYTES // 2**20} MB in all). The files they would have named are "
        f"shown as the model's.{detail}"
    )





PATH_ONLY_SLACK = 60


def _mark_harness_writes(events: list[dict], folder: Path, now: Optional[float] = None,
                         last_round: Optional[float] = None) -> None:
    """Mark each event of a file or folder the harness wrote or moved (its notes): the same
    path, the same type, an event the harness's act explains (its "events": by default it
    appeared or changed; a file it moved away: deleted), and for a file the same sha256 (a
    deleted file: the sha256 it had); a folder (noted with no contents) only for a note made
    since the round before this one (`last_round`; the hour before `now` when there was none),
    PATH_ONLY_SLACK seconds before it allowed. A file must have a note since the previous
    round when there is one. It says "by_harness": what it was. Anything
    else at that path is the model's: a file whose contents the record did not read, other contents,
    another type, a folder made longer ago."""
    _mark_with(events, _harness_marks(folder), time.time() if now is None else float(now),
               last_round)


class _Marks:
    """The notes by path, from HARNESS_WRITES_INDEX (`get` as a dict's): the newest
    NOTES_PER_PATH of a path, oldest first. One read-only connection, opened at the first look
    up and closed with the object."""
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._db = None

    def get(self, path, default=None):
        try:
            if self._db is None:
                self._db = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True,
                                           timeout=5.0, check_same_thread=False)
            rows = self._db.execute("SELECT data FROM notes WHERE path = ? ORDER BY seq DESC "
                                    "LIMIT ?", (str(path), NOTES_PER_PATH)).fetchall()
        except sqlite3.Error:
            return default
        out = []
        for (data,) in reversed(rows):
            try:
                out.append(json.loads(data))
            except ValueError:
                continue
        return out or default

    def close(self) -> None:
        if self._db is not None:
            try:
                self._db.close()
            except sqlite3.Error:
                pass
            self._db = None

    def __del__(self):
        self.close()

    def __bool__(self) -> bool:
        return True


def _harness_marks(folder: Path) -> Optional[_Marks]:
    """The notes by path (None: there are none). The notes written since the last look are
    taken into HARNESS_WRITES_INDEX first, at most NOTES_TAKEN_BYTES of them (the rest at the
    next look; a note not yet taken marks nothing, so its file is the model's until then): never the
    whole file at once, and only an index in memory."""
    source = folder / HARNESS_WRITES
    if not source.exists():
        return None
    db_path = folder / HARNESS_WRITES_INDEX
    try:
        db = sqlite3.connect(db_path, timeout=5.0)
    except sqlite3.Error:
        return None
    try:
        db.execute("CREATE TABLE IF NOT EXISTS notes (seq INTEGER PRIMARY KEY, path TEXT, "
                   "data TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS notes_path ON notes (path, seq)")
        db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v)")
        row = db.execute("SELECT v FROM meta WHERE k = 'offset'").fetchone()
        offset = int(row[0]) if row else 0
        size = source.stat().st_size
        if offset > size:
            db.execute("DELETE FROM notes")
            offset = 0
        if offset < size:
            with open(source, "rb") as f:
                f.seek(offset)
                data = f.read(NOTES_TAKEN_BYTES)
            whole = data[:data.rfind(b"\n") + 1]
            if not whole and len(data) == NOTES_TAKEN_BYTES:
                whole = data
            with db:
                for line in whole.split(b"\n"):
                    try:
                        w = json.loads(line.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if not isinstance(w, dict) or not isinstance(w.get("path"), str):
                        continue
                    if w.get("cancel"):
                        db.execute("DELETE FROM notes WHERE path = ?", (w["path"],))
                    else:
                        db.execute("INSERT INTO notes (path, data) VALUES (?, ?)",
                                   (w["path"], json.dumps(w, ensure_ascii=False)))
                db.execute("INSERT OR REPLACE INTO meta VALUES ('offset', ?)",
                           (offset + len(whole),))
    except (OSError, sqlite3.Error):
        return None
    finally:
        db.close()
    return _Marks(db_path)


def _mark_with(events: list[dict], by_path, now: float,
               last_round: Optional[float]) -> None:
    if not by_path:
        return
    since = (float(last_round) if last_round else now - 3600) - PATH_ONLY_SLACK
    for e in events:
        if e.get("event") not in ("appeared", "changed", "deleted"):
            continue
        sha = e.get("sha256")
        for w in reversed(by_path.get(e.get("path"), []) or []):
            if e["event"] not in w.get("events", ("appeared", "changed")):
                continue
            if w.get("sha256") is None:

                if w.get("type", "d") != "d" or e.get("type") != "d":
                    continue
                try:
                    recent = since <= float(w.get("ts")) <= now + PATH_ONLY_SLACK
                except (TypeError, ValueError):
                    recent = False
                if not recent:
                    continue
                e["by_harness"] = _what(w)
                break
            if sha is not None and w["sha256"] == sha and e.get("type", "f") == w.get("type", "f"):


                if last_round is not None and not last_round < _as_time(w.get("ts")) <= now:
                    continue
                e["by_harness"] = _what(w)
                break





def record_folder(s: Settings) -> Path:
    folder = s.data_dir / FOLDER
    _apart(folder, s.world_dir)
    return folder


def record_text(s: Settings, day: Optional[str] = None, path: Optional[str] = None,
                last: int = 40, now: Optional[float] = None, his: bool = False,
                whole_refs: bool = False) -> str:
    """How far the record has got (Record.status), then its last `last` events (of a day, of
    a path). The day files are read as a stream: only the events shown are held. `the model's`: the model's
    events only - the round lines and the events marked as the
    harness's own writes left out, and said so first; notes kept. `path`: as the record holds it,
    or as a line shows it, between its quotes or with them (_as_shown). `whole_refs`: every
    copy's reference whole."""
    rec = Record(record_folder(s))
    folder = rec.dir / "record"
    days = sorted(folder.glob("*.jsonl")) if folder.is_dir() else []
    if day:
        days = [d for d in days if d.stem == day]
    events: collections.deque = collections.deque(maxlen=max(0, last))
    total = 0
    left: collections.Counter = collections.Counter()
    asked = () if path is None else (path, path[1:-1] if len(path) > 1 and path[0] == path[-1]
                                     == '"' else path)
    for d in days:
        with open(d, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and (path is None or e.get("path") == path
                                            or _as_shown(e) in asked):
                    if his and (e.get("event") == "round" or e.get("by_harness")):
                        left["round" if e.get("event") == "round" else "harness"] += 1
                        continue
                    events.append(e)
                    total += 1
    tz = s.shown_timezone

    hidden = total - len(events)
    top = [not_shown_line(hidden, total, len(events), day, path, his)] if hidden > 0 else []
    if his:
        top.insert(0, HIS_ONLY.format(rounds=left["round"], harness=left["harness"]))
    out = []
    refs = _Refs(rec, whole_refs)
    try:
        for e in events:
            try:
                out.append(_event_line(e, tz, refs, rec))
            except Exception as x:
                out.append(f"(event {_plain(e.get('n'), 20)} could not be shown: "
                           f"{type(x).__name__})")
    finally:
        refs.close()
    try:
        head = rec.status(tz, now)
    except Exception as e:
        head = [f"How far the record has got is not known ({type(e).__name__}: {_esc(e)})."]
    dropped = notes_dropped_line(rec.dir, tz)
    if dropped:
        head.append(dropped)
    if not out and not head and not top:
        return ("The record holds nothing yet. Rounds are made by the harness while a life "
                "with the model's machine runs (setting files_record).")
    if out:
        out.insert(0, TIMES_WORDS.format(minutes=f"{float(s.files_record_minutes):g}"))
    head = top + ([""] if top and head else []) + head
    return "\n".join(head + ([""] if head and out else []) + out)



TIMES_WORDS = ("Times: each line begins with the time of the round that found the change "
               "(rounds come about every {minutes} minutes), not the time the model made it; \"its own "
               "time\" is the file's time of last change as the model's machine reported it (the model's "
               "machine's claim, not checked).")



HIS_ONLY = (
    "WITHOUT THE HARNESS'S OWN EVENTS (--model-only): left out are {rounds:,} round lines and "
    "{harness:,} events marked as the harness's own writes; notes are kept. What the machine's "
    "own programs changed is shown too. Without --model-only, everything."
)


def not_shown_line(hidden: int, total: int, shown: int, day: Optional[str],
                   path: Optional[str], his: bool = False) -> str:
    """The first line of `files record` when it leaves events out: how many, and how to see
    them (--last N, --day, --path)."""
    of = (f" of {_plain(day, 40)}" if day else "") + (f" at {_show(path, 200)}" if path else "")
    return (
        f"NOT SHOWN: {hidden:,} earlier event{'' if hidden == 1 else 's'}{of} (this view "
        f"shows only the last "
        f"{shown:,} of {total:,}). To see them: files record {'--model-only ' if his else ''}"
        f"--last {total} (every one), "
        f"or --day YYYY-MM-DD (one day), or --path P (one file or folder); the options "
        f"can be combined."
    )


def _as_time(value) -> float:
    """`value` as a number of seconds, or NaN when it is not a number (true and false are not:
    JSON's true would otherwise be 1, a moment of 1970)."""
    if isinstance(value, bool):
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return float("nan")


def _when(value, tz: str, raw=None) -> str:
    """A moment as the owner is shown it; one out of 1970 to 2100 (or not a number: true or
    false is not one, though Python counts it 1 or 0) said so, with its raw value."""
    t = _as_time(value)
    if TIME_FIRST <= t < TIME_LAST:
        return fmt_ts(t, tz)
    return f"not a valid time (raw {_plain(value if raw is None else raw, 40)})"


def _when_exact(value, tz: str) -> str:
    """A moment the model's machine reported (a file's time of last change), to the second; one out of
    1970 to 2100 (or not a number) said so, with its raw value (`_when`)."""
    t = _as_time(value)
    if TIME_FIRST <= t < TIME_LAST:
        moment = shown_moment(t, tz)
        return f"{moment:%Y-%m-%d %H:%M:%S} {zone_mark(moment)}"
    return _when(value, tz)


def _event_line(e: dict, tz: str, ref=None, record: Record | None = None) -> str:
    """One event as a line of `files record`: every value from the model's machine through _show."""
    ref = ref or _short_ref
    what = e.get("event")
    when = _when(e.get("ts"), tz)
    if what == "round":
        return f"{when} round: {_plain(e.get('summary'))}"
    if what in ("visit", "download"):
        def stored(key: str) -> str:
            note = e.get(key + "_stored")
            suffix = f" ({_plain(note, 80)})" if note else ""
            limit = TITLE_MAX if key == "title" else URL_MAX
            if key in (e.get("shortened") or []):
                return suffix + " (shortened when recorded)"
            if "shortened" not in e and len(str(e.get(key))) >= limit:
                return suffix + " (may have been shortened when recorded)"
            return suffix
        return (f"{when} {what} ({_when(e.get('when'), tz, e.get('when_raw'))}): "
                f"{_show(e.get('url'))}{stored('url')}"
                + (f"  -> {_show(e['to'])}{stored('to')}" if e.get("to") else "")
                + (f"  title {_show(e['title'], 80)}{stored('title')}" if e.get("title") else "")
                + (" [found by its time: its browser gave it an id below one near the top of "
                   "the range]" if e.get("found") == "by_time" else ""))
    if what == "note":
        return f"{when} note: {_note_text(_local_note(e.get('text'), record))}"
    if what == "history-cleared":
        return f"{when} history-cleared: {_show(e.get('browser_file'))}"

    path = e.get("path")
    relay = isinstance(path, str) and (path == RELAY_DIR or path.startswith(RELAY_DIR + "/"))
    size = _count(e.get("size"))
    own = (f", its own time {_when_exact(e['mtime'], tz)} as the model's machine reported"
           if what in ("appeared", "changed") and e.get("mtime") is not None else "")
    before = e.get("before") if what == "changed" and isinstance(e.get("before"), dict) else None
    return (
        f"{when} {_plain(what, 40)}: {_shown_path(e)} ({size} bytes){own}"
        + (f"; {_changed_words(e, before, tz)}" if before is not None else "")
        + (f", copy {ref(e['copy'])}" if e.get("copy") else "")
        + (
            f", copy before {ref(before['copy'])}"
            if before is not None and before.get("copy") and before.get("copy") != e.get("copy")
            else ""
        )
        + (f" [{_plain(e['not_read'])}]" if e.get("not_read") else "")
        + (" [shell output folder, writer unverified]" if relay else "")
        + (f" [{_plain(e['by_harness'])}]" if e.get("by_harness") else "")
    )


def _count(value) -> str:
    return f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else "?"


def _number(value) -> str:
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else "?"





REF_SHOWN = 16
AMBIGUOUS_SAID = 20
TYPE_WORDS = {"f": "file", "d": "folder", "l": "link", "p": "pipe", "s": "socket",
              "c": "character device", "b": "block device"}


def _short_ref(ref) -> str:
    """A copy's reference as a line shows it: record.db# and the first REF_SHOWN hex digits of
    its sha256 (`files record --copy` takes that); one of another form, whole, escaped."""
    if isinstance(ref, str) and ref.startswith(COPY_REF) and HEX64.fullmatch(ref[len(COPY_REF):]):
        return ref[:len(COPY_REF) + REF_SHOWN]
    return _plain(ref, 120)


class _Refs:
    """Copy references as the lines of one view show them (_short_ref), except one whose short
    form begins more than one copy kept, or every one with `whole` (files record --whole-refs),
    or when record.db cannot be read: shown whole."""

    def __init__(self, rec: "Record", whole: bool = False):
        self.whole = whole
        self.db = None
        self.many: dict = {}
        if not whole:
            try:
                self.db = rec._connect(readonly=True)
            except sqlite3.Error:
                self.db = None

    def __call__(self, ref) -> str:
        short = _short_ref(ref)
        if short == ref or not isinstance(ref, str) or not ref.startswith(COPY_REF):
            return short
        if self.whole or self.db is None:
            return ref
        start = ref[len(COPY_REF):len(COPY_REF) + REF_SHOWN]
        many = self.many.get(start)
        if many is None:
            try:
                many = self.db.execute(
                    "SELECT count(DISTINCT sha) FROM (SELECT sha FROM copies WHERE key = ? AND "
                    "substr(sha, 1, ?) = ? LIMIT 2)",
                    (_copy_key(start), REF_SHOWN, start)).fetchone()[0] > 1
            except sqlite3.Error:
                many = True
            if len(self.many) < 100_000:
                self.many[start] = many
        return ref if many else short

    def close(self) -> None:
        if self.db is not None:
            self.db.close()


def _changed_words(e: dict, before: dict, tz: str) -> str:
    """What a "changed" event's line says changed ("changed" alone
    says nothing of what): its content, from the two hashes; the facts of the listing that differ
    (`differs`), with what they were where the event holds it. An event
    written before has no `differs`: its size and own time are compared as it holds them."""
    out = []
    now_sha = e.get("sha256") or e.get("sha256_reported")
    was_sha = before.get("sha256") or before.get("sha256_reported")
    if now_sha and was_sha:
        if now_sha != was_sha:
            out.append("content")
    elif e.get("type") == "f":
        out.append("content not compared (" + (
            "not read this round: a later round reads it" if e.get("read_later") else
            "not read both times") + ")")
    differs = e.get("differs")
    old = not isinstance(differs, list)
    if old:
        differs = [f for f, k in (("s", "size"), ("mt", "mtime"))
                   if _as_time(before.get(k)) != _as_time(e.get(k))]
    for f in SAME_FIELDS:
        if f not in differs:
            continue
        if f == "s":
            out.append(f"size (was {_count(before.get('size'))} bytes)")
        elif f == "mt":
            out.append(f"own time (was {_was_time(before.get('mtime'), e.get('mtime'), tz)})")
        elif f == "t":
            out.append(f"type (was {TYPE_WORDS.get(before.get('type'), 'not known')})")
        elif f == "m":
            out.append(f"permissions ({_mode(before.get('mode'))} -> {_mode(e.get('mode'))})")
        elif f == "u":
            out.append(f"owner (user id {_number(before.get('uid'))} -> {_number(e.get('uid'))})")
        elif f != "lb" or "l" not in differs:
            out.append(FACT_WORDS[f])
    if out:
        return "what changed: " + ", ".join(out)
    if old:
        return ("what changed: not kept with this event (an early event: not its "
                "size, own time or content)")
    return "what changed: only how its content's hash was taken (the content is the same)"


def _was_time(was, now, tz: str) -> str:
    """The earlier own time of a file, to the second: its time of day alone when it is of the
    same day as the later one (_when_exact)."""
    whole = _when_exact(was, tz)
    later = _when_exact(now, tz)
    if whole[:11] == later[:11] and whole[:4].isdigit() and len(whole) > 19:
        return whole[11:19]
    return whole


FACT_WORDS = {"ct": "change time", "i": "inode number", "g": "group", "l": "link target",
              "lb": "link target"}


def _mode(value) -> str:
    return f"{value & 0o7777:o}" if isinstance(value, int) and not isinstance(value, bool) else "?"


def copy_text(s: Settings, ref: str) -> str:
    """A kept copy, by the reference its event gives ("copy"), as text."""
    try:
        data = Record(record_folder(s)).copy_bytes(ref)
    except AmbiguousRef as e:

        shown = e.refs[:AMBIGUOUS_SAID]
        raise ViewError(f"more than one copy in the record begins {_show(ref, 120)}: "
                        + ", ".join(shown)
                        + (" and more" if len(e.refs) > AMBIGUOUS_SAID else "")
                        + ". Give one of them whole: files record --copy <reference>") from None
    except (OSError, sqlite3.Error) as e:
        raise ViewError(f"no such copy in the record: {_show(ref, 120)} "
                        f"({type(e).__name__})") from None
    lines = data.decode("utf-8", errors="replace").split("\n")

    return (f"The text of {_plain(ref, 120)}, as the model's machine sent it ({len(data):,} bytes), "
            f"each line after \"| \":\n" + "\n".join("| " + _plain(line, 10_000) for line in lines))


def learn_structure(s: Settings, ref: str, confirm: Optional[str] = None,
                    now: Optional[float] = None, write_rules: bool = False) -> str:
    """`files record --learn-structure PATH [--confirm CODE] [--allow-write-rules]`: the
    structure of the kept copy of the browser history PATH (as a note names it), shown against
    the nearest one the record knows, entry by entry and every definition whole (none is longer
    than DEFINITION_MAX: _structure_read reads no longer one), with whether it can be known at all
    (`_learnable`), what in it acts on the browser's own writes (`_write_rules`), and a code;
    with that code (--confirm), added for this life (LEARNED_FILE in the record's folder), so
    the history is read from the next round on, from where its reading stopped. No code is given
    when anything shown would be cut, nor, without --allow-write-rules, for a structure with a
    rule on the browser's writes that no known structure of that browser has. Never otherwise:
    nothing in the model's file can add one."""
    rec = Record(record_folder(s))
    path = _learn_path(rec, ref)
    kind = "chromium" if Path(path).name == "History" else "firefox"
    base = rec._browser_copy(path)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "h.sqlite"
        shutil.copyfile(base, copy)
        if rec._browser_copy(path + "-wal").exists():
            shutil.copyfile(rec._browser_copy(path + "-wal"), str(copy) + "-wal")
        try:
            read = _structure_read(copy)
        except _Unread as e:
            raise ViewError(f"the structure of the kept copy of the browser history "
                            f"{_show(path)} could not be read ({e}): nothing was added") from None
    known = _known(rec.dir)
    why = _structure_verdict(read, kind, known)
    if why is None:
        return (f"The structure of the browser history {_show(path)} (its kept copy) is one this "
                f"record knows already: nothing to add.")
    if read["rows"] is None:
        raise ViewError(f"the structure of the browser history {_show(path)} cannot be added: "
                        f"{why}. Nothing was added.")
    rows = _entries_of(read["rows"])
    problems, entries = [], []
    for key, _ in rows:
        if all(v is None or all(32 <= c < 127 for c in v) for v in key):
            entries.append(tuple(None if v is None else v.decode("ascii") for v in key))
        else:
            problems.append(f"{_name(key[1])} ({_esc(key[0], 20)}): a character that is not "
                            f"plain printable ASCII, or a value that is not text")
    alone = _structure_verdict(read, kind, [{"browser": kind, "label": "itself",
                                             "entries": frozenset(k for k, _ in rows)}])
    if alone is not None:
        problems.append(alone.split(": ", 1)[1])
    if not problems:
        problems = _learnable(entries, kind)


    stored = sorted({*entries, *(e for e in _SQLITE_OWN if e[1] == "sqlite_stat1")},
                    key=lambda e: tuple(x or "" for x in e))
    code = hashlib.sha256(json.dumps(stored).encode()).hexdigest()[:12]
    lines = [f"The structure of the browser history {_show(path)} (its kept copy, "
             f"{len(rows):,} entries) is not one this record knows: {why}."]
    own = [s_ for s_ in known if s_["browser"] == kind]
    lines += _structure_diff(entries, own)
    if any(e[3] is not None and len(e[3]) > DEFINITION_MAX for e in entries):
        problems.append(f"a definition is longer than this command shows whole "
                        f"({DEFINITION_MAX:,} characters)")
    rules = _write_rules(entries, own)
    if rules:
        lines.append(
            "These act on what the model's browser itself writes, not on what this record "
            "reads: a structure with this could stop the browser from writing visits "
            "and downloads, or change what it writes:\n"
            "A NOT NULL column can reject an explicit NULL even with a DEFAULT."
        )
        lines += [f"  {_show(t, DEFINITION_MAX)}: {item}" for t, item, _ in rules]
    if any(required for _, _, required in rules) and not write_rules and not problems:
        problems.append(
            "it has a rule on the browser's own writes (CHECK, UNIQUE, ON CONFLICT, "
            "REFERENCES, a PRIMARY KEY other than INTEGER PRIMARY KEY, a DEFAULT other "
            "than a plain number or string, NOT NULL on an existing column or without a "
            "plain default, a missing or renamed column, or STRICT or WITHOUT ROWID). "
            "It is added only with --allow-write-rules as well"
        )
    if problems:
        lines.append("It cannot be added: " + "; ".join(problems[:10])
                     + (f"; and {len(problems) - 10:,} more" if len(problems) > 10 else "")
                     + ". Nothing was added.")
        return "\n".join(lines)
    if confirm is None:
        instruction = _confirm_instruction(rec, path, code, write_rules)
        lines.append(
            f"Every entry is a table or an index of a kind this record reads safely. "
            f"Nothing was added. To add this structure as one this record knows for "
            f"this life (from the next round its visits and downloads are read, from "
            f"where reading stopped): {instruction}"
        )
        return "\n".join(lines)
    if confirm != code:
        raise ViewError(f"the code {_plain(confirm, 40)} is not that of the structure of the kept "
                        f"copy of {_show(path)} now (it may have changed since it was shown): "
                        f"nothing was added; run the command again without --confirm to see it")
    target = rec.dir / LEARNED_FILE
    try:
        data = json.loads(target.read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    have = data.get("structures") if isinstance(data, dict) and isinstance(
        data.get("structures"), list) else []
    if len(have) >= LEARNED_MAX:
        raise ViewError(f"this life has {len(have)} structures added already, the most it "
                        f"keeps ({LEARNED_MAX}): nothing was added")
    when = time.time() if now is None else now
    label = f"added by the owner on {fmt_ts(when, s.shown_timezone)} from {_esc(path, 160)}"
    have.append({"browser": kind, "label": label, "source": (
        f"files record --learn-structure, from the copy of {_esc(path, 300)} kept in this "
        f"record"), "added_at": when, "code": code, "entries": [list(e) for e in stored]})
    _write_atomic(target, (json.dumps({"structures": have}, indent=1) + "\n").encode())
    return (f"Added: the structure of the browser history {_show(path)} is one this record "
            f"knows for this life ({label}). From the next round on, its visits and downloads "
            f"are read, from where reading stopped.")


def _confirm_instruction(rec: Record, path: str, code: str, write_rules: bool) -> str:
    """A kept copy may have outlasted its entry in the bounded history list."""
    ref = _history_ref(path)
    try:
        _learn_path(rec, ref)
    except ViewError:
        return f"repeat the same inspection command with --confirm {code}"
    extra = " --allow-write-rules" if write_rules else ""
    return f"{_learn_command(rec._life_folder(), ref)} --confirm {code}{extra}"


def _learn_path(rec: Record, ref: str) -> str:
    """Match a selector, or a legacy path (literal or displayed), to a kept history."""
    if _is_browser(ref) and rec._browser_copy(ref).exists():
        return ref
    state = rec.state()
    named = list(_held(dict(state))) + list(state.get("history") or {})
    named.extend(state.get("deferred_structures", {}))
    for p in named:
        if not isinstance(p, str):
            continue
        shown = _show(p, 10_000)
        if ref in (_history_ref(p), shown, shown[1:-1]) and rec._browser_copy(p).exists():
            return p
    held = [_show(p, 200) for p in _held(dict(state)) if isinstance(p, str)][:5]
    raise ViewError(f"no kept copy of a browser history at {_show(ref, 200)}"
                    + (f"; those held back now: {', '.join(held)}"
                       if held else ""))


def _structure_diff(entries: list, known: list) -> list:
    """The lines that show a structure (`entries`, as `_learnable` takes them) against the
    nearest known one of its browser: each entry added, taken away or defined otherwise, with
    its name and definition escaped and whole (neither is longer than DEFINITION_MAX)."""
    if not known:
        return ["No structure of this browser's history is known to this record yet."]
    mine = set(entries)

    def as_text(entries_) -> set:
        return {tuple(None if v is None else v.decode("utf-8", "replace") for v in e)
                for e in entries_}
    nearest = min(known, key=lambda k: len(mine ^ as_text(k["entries"])))
    theirs = as_text(nearest["entries"])
    out = [f"Entry by entry, against the nearest known structure ({nearest['label']}):"]

    def shown(text) -> str:
        return ("(no definition of its own: SQLite makes it for a UNIQUE or PRIMARY KEY of the "
                "table)") if text is None else _plain(text, DEFINITION_MAX)
    by = {(e[0], e[1].lower()): e for e in theirs}
    mine_by = {(e[0], e[1].lower()): e for e in mine}
    for k in sorted(set(by) | set(mine_by)):
        a, b = by.get(k), mine_by.get(k)
        if a == b:
            continue
        what = f"{k[0]} {_show((b if b is not None else a)[1], DEFINITION_MAX)}"
        if a is None:
            out.append(f"  only in the model's file: {what}: {shown(b[3])}")
        elif b is None:
            out.append(f"  only in the known one: {what}: {shown(a[3])}")
        else:
            out.append(f"  defined otherwise: {what}:\n    known: {shown(a[3])}"
                       f"\n    here:  {shown(b[3])}")
    return out


_WRITE_WORDS = re.compile(r"\b(CHECK|UNIQUE|CONFLICT|REFERENCES|FOREIGN|PRIMARY|DEFAULT|NOT\s+NULL)"
                          r"\b")
_WRITE_REFUSED = re.compile(r"\b(CHECK|UNIQUE|CONFLICT|REFERENCES|FOREIGN)\b")
_DEFAULT = re.compile(r"\bDEFAULT\b")
_PLAIN_DEFAULT = re.compile(
    r"\s*(?:''|[+-]?\s*(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:E[+-]?[0-9]+)?)(?:\s+NOT NULL)?"
)
_UNKNOWN_RULE = "  (no known structure of this browser has it)"


def _requires_flag(bare: str, existing: bool) -> bool:
    """Quoted strings are replaced by '' and quoted names by "" before this check."""
    if _WRITE_REFUSED.search(bare):
        return True
    if re.search(r"\bPRIMARY\s+KEY\b", bare) and not re.search(
        r"\bINTEGER\s+PRIMARY\s+KEY(\s+AUTOINCREMENT)?$", bare
    ):
        return True
    default = _DEFAULT.search(bare)
    if default and not _PLAIN_DEFAULT.fullmatch(bare, default.end()):
        return True
    return bool(re.search(r"\bNOT\s+NULL\b", bare) and (existing or not default))


def _table_parts(sql: str) -> tuple:
    """The columns and table constraints of a CREATE TABLE definition (its top-level items
    between the first "(" outside quotes and its ")"), each stripped, quoted text kept whole;
    and its table options (what follows that ")": STRICT, WITHOUT ROWID), stripped. (A "(" in
    a quoted table name, such as "a(", is not where its columns begin: taken for it, every quote
    after it would be read the other way round, and a CHECK of the model's could pass as quoted text.)"""
    out, cur, depth, close = [], [], 0, None
    rest = len(sql)
    for at, ch in enumerate(sql):
        if close:
            if ch == close:
                close = None
        elif ch in "'\"`[":
            close = "]" if ch == "[" else ch
        elif ch == "(":
            rest = at + 1
            break
    for at, ch in enumerate(sql[rest:], rest):
        if close:
            cur.append(ch)
            if ch == close:
                close = None
            continue
        if ch in "'\"`[":
            close = "]" if ch == "[" else ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                rest = at + 1
                break
            depth -= 1
        elif ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    else:
        rest = len(sql)
    out.append("".join(cur).strip())
    return [x for x in out if x], sql[rest:].strip()


def _items(sql: str) -> list:
    """The columns and table constraints of a CREATE TABLE definition (`_table_parts`)."""
    return _table_parts(sql)[0]


def _columns(items):
    """Column name to definition, excluding table constraints."""
    columns = {}
    for item in items:
        quoted = _QUOTED.match(item)
        if quoted:
            token = quoted.group()
            name = token[1:-1].replace(token[-1] * 2, token[-1])
        else:
            name = item.split()[0].partition("(")[0]
            if name.upper() in {"CONSTRAINT", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN"}:
                continue
        columns[name.lower()] = item
    return columns


def _column_changes(here, layouts):
    """Compare against one known layout. Combining several can hide a missing column."""
    if not layouts:
        return []
    known = min(layouts, key=lambda cols: len(cols.items() ^ here.items()))
    out = []
    for key, definition in known.items():
        if key not in here:
            out.append((f"missing or renamed column: {definition}", True))
        elif here[key] != definition:
            out.append((here[key], False))
    return out


def _known_rules(known):
    """Match whole clauses exactly. Compare column names as SQLite does for ASCII."""
    have: dict = {}
    layouts: dict = {}
    options: dict = {}
    unique = set()
    for k in known:
        for t, n, _, sql in k["entries"]:
            if sql is None:
                continue
            text = sql.decode("utf-8", "replace")
            if t == b"table":
                items, opts = _table_parts(text)
                name = n.decode("utf-8", "replace")
                layouts.setdefault(name.lower(), []).append(_columns(items))
                have.setdefault(name, set()).update(items)
                options.setdefault(name, set()).add(opts.upper())
            elif text.startswith("CREATE UNIQUE INDEX "):
                unique.add(text)
    return have, layouts, options, unique


def _write_rules(entries: list, known: list) -> list:
    """Return (table, displayed rule, requires --allow-write-rules) for unfamiliar write
    rules and column differences. A difference from one layout can be known in another."""
    have, layouts, options, unique = _known_rules(known)
    out = []
    for t, n, tb, sql in entries:
        if sql is None:
            continue
        if t == "index" and sql.startswith("CREATE UNIQUE INDEX ") and sql not in unique:
            out.append((tb, _plain(sql, DEFINITION_MAX) + _UNKNOWN_RULE, True))
        if t != "table" or n.startswith("sqlite_"):
            continue
        items, opts = _table_parts(sql)
        prior = layouts.get(n.lower(), [])
        here = _columns(items)
        columns = {key for layout in prior for key in layout}
        existing = {item for key, item in here.items() if key in columns}
        listed = set()
        for item in items:
            if item in have.get(n, ()):
                continue
            bare = _QUOTED.sub(lambda m: "''" if m[0].startswith("'") else '""', item).upper()
            if not _WRITE_WORDS.search(bare):
                continue
            listed.add(item)
            required = _requires_flag(bare, item in existing)
            out.append((n, _plain(item, DEFINITION_MAX) + _UNKNOWN_RULE, required))
        out.extend(
            (n, _plain(text, DEFINITION_MAX), required)
            for text, required in _column_changes(here, prior)
            if text not in listed
        )
        if opts and opts.upper() not in options.get(n, ()):
            out.append((n, f"(table options) {_plain(opts, DEFINITION_MAX)}{_UNKNOWN_RULE}", True))
    return out


def main(s: Settings, argv: list[str]) -> str:
    p = argparse.ArgumentParser(prog="python -m harness.owner --life <life> files",
                                exit_on_error=False)
    sub = p.add_subparsers(dest="what", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--learn-structure", metavar="REF_OR_PATH")
    rec.add_argument("--confirm", metavar="CODE")
    rec.add_argument("--allow-write-rules", action="store_true")
    rec.add_argument("--day")
    rec.add_argument("--path")
    rec.add_argument("--last", type=int, default=40)
    rec.add_argument("--copy")
    rec.add_argument("--model-only", dest="his", action="store_true")
    rec.add_argument("--his", action="store_true", help=argparse.SUPPRESS)
    rec.add_argument("--whole-refs", action="store_true")
    try:
        args = p.parse_args(argv)
    except (argparse.ArgumentError, SystemExit) as e:
        raise ViewError(
            f"not understood ({e}). The command: files record [--day YYYY-MM-DD] "
            "[--path P] [--last N] [--model-only] [--whole-refs] [--copy REF] "
            "[--learn-structure REF_OR_PATH [--confirm CODE] [--allow-write-rules]]"
        ) from None
    try:
        if args.learn_structure:
            return learn_structure(s, args.learn_structure, args.confirm,
                                   write_rules=args.allow_write_rules)
        if args.copy:
            return copy_text(s, args.copy)
        return record_text(s, args.day, args.path, args.last, his=args.his,
                           whole_refs=args.whole_refs)
    except ViewError:
        raise
    except Exception as e:
        raise ViewError(f"the record of the model's files could not be read: {type(e).__name__}: "
                        f"{_esc(e)}") from None
