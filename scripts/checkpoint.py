"""A checkpoint of a STOPPED life that can be put back as a whole, and a check that it can.
Owner side only: nothing here is shown to the model or written into the model's archive.

    python scripts/checkpoint.py take --life <life folder> [--to <folder>] [--with-model-state]
            [--take-disk-snapshot [--vm <copy>\\vm] | --disk-snapshot <name> | --no-disk]
    python scripts/checkpoint.py check <checkpoint folder> [--scratch <folder>]
    python scripts/checkpoint.py restore <checkpoint> --life <original folder> [--with-model-state]

The archive is independent of saved inference state. Opt in at both capture and restore to
carry a local cache candidate. The server must still verify compatibility at the next start.
Without it the context is read again. Keep these files private.

`take` copies, at one moment, everything of the life that lives on this PC, and records it in
one manifest (MANIFEST.json, written last, so a checkpoint without one is not finished):

  the archive     life.db, copied as it lies and then through SQLite's own backup
                  (harness/backup.py copy_database: one file, its log folded in, its integrity
                  checked; SQLite never opens the life's own file), its highest item number,
                  its counts (items, contexts, the open context's messages, context-end texts);
  the model's notes  every saved version is in life.db (notes_versions): the count, the newest
                  version's number, length and hash. The notes FILE is on the model's machine's disk
                  in a life with the model's machine (so in the disk snapshot), in world\\ otherwise;
  pictures        every file under data\\screens, data\\mail-pictures and a message's
                  .pictures folder in data\\mailbox, with its hash;
  messages        those waiting outside to be taken in (data\\mailbox\\in, not yet taken in:
                  pending ones and ones held for the next context alike), the model's not yet read by
                  the owner, and the harness's message records (state keys mail_*, post_*);
  settings        life.toml (with its hash), the values the life began with (begun_with), and
                  the settings as they read;
  every other file of the life folder, with its size and hash, except what is listed under
  "left_out" with the reason (left_out_why: locks, the saved model state, the daily copies,
  vector files the harness rebuilds from life.db at its start, the checkpoints themselves);
  the model's machine's disk: the name of a snapshot of it taken at that moment. With
                  --take-disk-snapshot this command takes it through vm\\snapshot.ps1 (its own
                  interface: `-Name <name>` prints "snapshot <name>_<time> taken"; it refuses
                  while any process of the machine runs) and confirms the name with `-List`.
                  --disk-snapshot names one the owner took himself; --no-disk records none
                  (the checkpoint is then not whole, and every check says so).
  the first request: the request of the model's next reply as it stands in the archive (the open
                  context's system part, its messages, the tool list), as the harness builds it
                  and as the chat template renders it, with its hash.

A life that a harness holds (its lock), or that changes while the copy is made, is refused. Only the
owner's page also takes one of a run at work, while its loop holds still (harness/save_hold.py).
The life's own files are only read. A failed cleanup reports the private folder involved.

`check` puts the checkpoint into a throwaway life in a temporary folder and checks it: every
file is there with the hash the manifest gives, life.db opens and passes SQLite's integrity
check and backup.py's checks, every count matches the manifest, the settings read, and the
first request is built and rendered again and is the same, byte for byte (pictures read from
the throwaway's own copies, never the life's). The temporary folder must be outside
the original life and the checkpoint. A cleanup failure fails the check. Nothing connects
to the model's machine or a model server. No step of the harness is run.

`restore` puts the checkpoint back at the life folder it was taken from, which must be empty
or missing (move a damaged life aside first): the archive's picture items name their files by
that folder's full path, so a life put back anywhere else would not find its pictures. It
checks every file's hash. It never touches the model's machine: the line it prints says how to put the
disk back (vm\\restore.ps1 -Name <snapshot>, with the machine stopped), which the owner runs.
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, fields
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Optional

TREE = Path(__file__).resolve().parent.parent
if str(TREE) not in sys.path:
    sys.path.insert(0, str(TREE))

from harness.backup import BackupFailed, copy_database, integrity
from harness.config import Settings
from harness.life_folder import (LIFE_FILE, LifeError, life_settings,
                                 life_settings_from_copy, lock_held)
from harness.text import fmt_ts, utc_stamp

MANIFEST = "MANIFEST.json"
FORMAT = 1




DEFAULT_VM = TREE / "vm"


DATABASES = {
    Path(name)
    for name in (
        "data/life.db",
        "data/contacts.db",
        "data/recall-shadow.db",
        "data/web-in-notes.db",
        "data/machine-files/record.db",
        "data/machine-files/harness-writes.db",
    )
}
LOCKS = {
    "data/harness.lock",
    "data/control/power.lock",
    "data/control/stop-generation.lock",
    "data/machine-files/record.lock",
}
PICTURE_FOLDERS = ("data/screens", "data/mail-pictures")
PICTURES_SUFFIX = ".pictures"
MESSAGE_KEYS = ("mail_", "post_")
SNAPSHOT_TAKEN = re.compile(r"^snapshot (\S+) taken\s*$", re.M)
NAME_OK = re.compile(r"^[A-Za-z0-9_-]+$")


class CheckpointError(Exception):
    """The checkpoint could not be made, checked or put back; the message says why."""


class _CleanupError(CheckpointError):
    """A temporary copy may still be present after the operation."""




def _component(name: str) -> None:
    if (
        not name
        or name.endswith((" ", "."))
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or PureWindowsPath(name).is_reserved()
    ):
        raise CheckpointError(f"Invalid checkpoint path component {name!r}")


def _ordinary(path: Path) -> os.stat_result | None:
    """Check each component before descending, including broken Windows junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        or path.resolve(strict=True) != path
    ):
        raise CheckpointError(f"Redirected or special checkpoint path: {path}")
    return info


def _child(root: Path, rel: str) -> Path:
    """A plain relative manifest path below an already checked folder."""
    parts = rel.split("/")
    for part in parts:
        _component(part)
    for part in parts:
        root /= part
        _ordinary(root)
    if root.resolve() != root:
        raise CheckpointError(f"Redirected checkpoint path: {root}")
    return root


def _local(path: Path) -> Path:
    path = Path(path)
    if path.drive.startswith("\\") or (path.drive and not path.is_absolute()):
        raise CheckpointError(f"Local path required: {path}")
    path = path.absolute()
    if not path.name or path.drive.startswith("\\"):
        raise CheckpointError(f"Local folder required: {path}")
    return _child(Path(path.anchor), "/".join(path.parts[1:]))


def _output(life: Path, to: Path | None) -> Path:
    default = life / "data/checkpoints"
    out = _local(to or default)
    if out != default and (life.is_relative_to(out) or out.is_relative_to(life)):
        raise CheckpointError(f"Checkpoint destination overlaps the life: {out}")
    return out




WRITTEN_ONCE = "data/mailbox/files/"


def left_out_why(rel: str, is_dir: bool) -> str | None:
    """Exclude only generated paths, never suffixes shared by ordinary documents."""
    rel = os.path.normcase(rel).replace(os.sep, "/")
    if is_dir:
        return {
            "data/checkpoints": "the checkpoints themselves",
            "data/model-state": "the saved model state: after a restore the context is read afresh",
            "data/backups": "the daily copies of life.db (harness/backup.py), copies themselves",
            "data/mailbox/uploads": "files the owner has begun to send, with no message yet",
            "data/vectors": "the search vectors' file, rebuilt from life.db at the harness's start",
        }.get(rel)
    if re.fullmatch(
        r"data/recall-shadow(-[1-9][0-9]?)?\.f16", rel
    ):
        return "a vector file the harness makes afresh at its start"
    if rel in LOCKS:
        return "a lock, held only while a program runs"
    base, _, kind = rel.rpartition("-")
    if Path(base) in DATABASES and kind in {"wal", "shm", "journal"}:
        return "folded into its database by SQLite's own copy"
    return None


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _walk(life: Path, *, passing: bool = False) -> tuple[list[str], list[dict]]:
    """Walk strictly. A failed enumeration or an unsafe file aborts the capture. `passing`: of a run
    at work, whose own records come and go: one that is gone again is passed over."""
    keep, out = [], []

    def visit(folder: Path) -> None:
        for path in sorted(folder.iterdir()):
            _component(path.name)
            info = _ordinary(path)
            if info is None and passing:
                continue
            if info is None:
                raise CheckpointError(f"Disappeared during capture: {path}")
            rel = path.relative_to(life).as_posix()
            is_dir = stat.S_ISDIR(info.st_mode)
            why = left_out_why(rel, is_dir)
            if why:
                size = None if is_dir else info.st_size
                out.append({"path": rel + ("/" if is_dir else ""), "bytes": size, "why": why})
            elif is_dir:
                visit(path)
            else:
                keep.append(rel)

    visit(life)
    kept = {Path(path) for path in keep}
    for entry in out:
        base = Path(entry["path"].rpartition("-")[0])
        if base in DATABASES and base not in kept:
            raise CheckpointError(f"Missing database for {entry['path']}")
    return sorted(keep), out


def size_now(life: Path) -> int:
    """What a checkpoint of the life as it is now would copy, in bytes. Only looks."""
    files, _ = _walk(_local(life), passing=True)
    found = 0
    for rel in files:
        with contextlib.suppress(FileNotFoundError):
            found += (life / rel).stat().st_size
    return found




def _state(db: sqlite3.Connection) -> dict:
    out = {}
    for key, value in db.execute("SELECT key, value FROM state"):
        try:
            out[key] = json.loads(value)
        except ValueError:
            out[key] = value
    return out


def _one(db: sqlite3.Connection, sql: str, *args: Any) -> Any:
    try:
        return db.execute(sql, args).fetchone()[0]
    except sqlite3.OperationalError:
        return None


def counts(folder: Path, db_file: Path) -> dict:
    """The counts the manifest records and the check compares: from the database copy
    `db_file` (opened read only) and the files of the life folder (or checkpoint) `folder`."""
    db = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
    try:
        state = _state(db)
        ctx = state.get("context_no")
        newest = db.execute("SELECT id, chars, text FROM notes_versions ORDER BY id DESC "
                            "LIMIT 1").fetchone()
        archive = {"highest_item": _one(db, "SELECT COALESCE(MAX(id), 0) FROM items"),
                   "items": _one(db, "SELECT COUNT(*) FROM items"),
                   "newest_ts": _one(db, "SELECT MAX(ts) FROM items"),
                   "contexts": _one(db, "SELECT COUNT(*) FROM contexts"),
                   "open_context": ctx,
                   "open_context_messages": (_one(db, "SELECT COUNT(*) FROM messages WHERE "
                                                      "context_no=?", ctx)
                                             if ctx is not None else None),
                   "context_end_texts": _one(db, "SELECT COUNT(*) FROM journal"),
                   "tool_runs": _one(db, "SELECT COUNT(*) FROM tool_runs")}
        notes = {"versions": _one(db, "SELECT COUNT(*) FROM notes_versions"),
                 "newest_version": newest[0] if newest else None,
                 "newest_chars": newest[1] if newest else None,
                 "newest_sha256": (hashlib.sha256(newest[2].encode("utf-8")).hexdigest()
                                   if newest else None)}
        records = {k: (len(v) if isinstance(v, (list, dict)) else v)
                   for k, v in sorted(state.items()) if k.startswith(MESSAGE_KEYS)}
        seen = set(state.get("mail_seen") or [])
        begun = state.get("begun_with")
    finally:
        db.close()
    inbox = folder / "data" / "mailbox" / "in"
    waiting = sorted(p.name for p in inbox.iterdir()
                     if p.is_file() and p.suffix == ".md" and not p.name.startswith(".")
                     and p.name not in seen) if inbox.is_dir() else []
    out_box = folder / "data" / "mailbox" / "out"
    his = sorted(p.name for p in out_box.iterdir() if p.is_file() and p.suffix == ".md") \
        if out_box.is_dir() else []
    read_list = folder / "data" / "mailbox" / "read-by-owner.txt"
    read = set(read_list.read_text(encoding="utf-8").split()) if read_list.is_file() else set()
    delivered = folder / "data" / "mailbox" / "in" / "delivered"
    pictures = sorted(_pictures(folder))
    return {"archive": archive, "notes": notes,
            "messages": {"waiting_outside": waiting,
                         "delivered_files": (sum(1 for p in delivered.iterdir() if p.is_file())
                                             if delivered.is_dir() else 0),
                         "his": len(his), "his_not_read_by_owner": len([n for n in his
                                                                        if n not in read]),
                         "records": records},
            "pictures": {"files": len(pictures),
                         "bytes": sum((folder / p).stat().st_size for p in pictures),
                         "list": pictures},
            "begun_with": begun}


def _pictures(folder: Path) -> list[str]:
    found = []
    for sub in PICTURE_FOLDERS:
        d = folder / sub
        if d.is_dir():
            found += [p.relative_to(folder).as_posix() for p in d.rglob("*") if p.is_file()]
    box = folder / "data" / "mailbox"
    if box.is_dir():
        for d in box.rglob(f"*{PICTURES_SUFFIX}"):
            if d.is_dir():
                found += [p.relative_to(folder).as_posix() for p in d.rglob("*") if p.is_file()]
    return found


def life_changed(life: Path, s: Settings, seen: dict) -> Optional[str]:
    """Whether the life moved since `seen` (its life.db and log's sizes and times, and its
    lock): what moved, or None."""
    if lock_held(s.lock_path):
        return "a harness took the life up while the copy was made"
    now = _marks(s)
    moved = [k for k in seen if seen[k] != now.get(k)]
    return f"{', '.join(moved)} changed while the copy was made" if moved else None


def _marks(s: Settings) -> dict:
    out = {}
    for p in (s.db_path, s.db_path.with_name("life.db-wal"), s.mail_in_dir, s.mail_out_dir):
        try:
            st = p.stat()
            out[p.name] = [st.st_size, st.st_mtime_ns]
        except FileNotFoundError:
            out[p.name] = None
    return out




Runner = Callable[..., subprocess.CompletedProcess]


def _verify_test_scripts(s: Settings, vm: Path, disk: str) -> None:
    """Only the disposable machine's own scripts may handle its disk."""
    from harness import place
    from harness.fixture_targets import disposable_life, disposable_root

    if s.world != "vm" or disk not in ("take", "named"):
        return
    folder = s.data_dir.parent
    machine = Path(s.vm_qmp_address).parent.parent
    if machine == folder / "standin" / "vmroot":
        raise CheckpointError("A folder stand-in has no machine disk to snapshot")
    root = disposable_root()
    if not disposable_life(folder) and machine != root and vm != root / "scripts":
        return
    if vm != root / "scripts" or Path(s.vm_qmp_address) != root / "run" / "qmp.sock":
        raise CheckpointError("The test machine does not match the snapshot scripts")
    scripts = _local(vm)
    if not all(_child(scripts, n).is_file() for n in ("config.ps1", "place.ps1", "snapshot.ps1")):
        raise CheckpointError("Incomplete test machine snapshot scripts")
    try:
        found = place.of_scripts(scripts).machine
    except place.PlaceError as error:
        raise CheckpointError(f"The test machine root could not be verified: {error}") from None
    if found != root:
        raise CheckpointError("The place file of the test machine's scripts names another folder")


def snapshot_command(vm: Path, *args: str) -> list[str]:
    """vm\\snapshot.ps1 as its own help gives it, run by Windows PowerShell."""
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(vm / "snapshot.ps1"), *args]


def _whose_disk(s: Settings) -> list[str]:
    """Where each run of the machine has a disk of its own, snapshot.ps1 is told whose is meant,
    and refuses another's."""
    from harness import power, run_disks

    root = Path(s.vm_qmp_address).parent.parent
    if not run_disks.separate(root):
        return []
    return [*power.which_machine(power.VmPaths.at(root)), "-ForLife", str(Path(s.data_dir).parent)]


def take_disk_snapshot(vm: Path, name: str, run: Runner = subprocess.run, whose=()) -> str:
    """Take a snapshot of the model's machine's disk through vm\\snapshot.ps1 -Name, and confirm
    it with -List; the name it was given (snapshot.ps1 adds the time). The script itself
    refuses while any process of the machine runs."""
    if not NAME_OK.match(name):
        raise CheckpointError(f"{name!r} is not a name snapshot.ps1 takes")
    r = run(
        snapshot_command(vm, "-Name", name, *whose), capture_output=True, text=True, timeout=600
    )
    found = SNAPSHOT_TAKEN.search(r.stdout or "")
    if r.returncode != 0 or not found:
        said = " ".join(((r.stderr or "") + " " + (r.stdout or "")).split())[:400]
        raise CheckpointError(f"the snapshot of the model's machine's disk was not taken "
                              f"(snapshot.ps1 exit code {r.returncode}): {said}")
    taken = found.group(1)
    listed = run(snapshot_command(vm, "-List", *whose), capture_output=True, text=True, timeout=120)
    if listed.returncode != 0 or taken not in (listed.stdout or "").split():
        raise CheckpointError(f"snapshot.ps1 said {taken} was taken, but -List does not show it")
    return taken




def _request_view(h, ctx, legacy):
    if not legacy:
        return h._request_system(ctx), h._request_tools(ctx)

    row = h.db.execute("SELECT system_json FROM contexts WHERE no=?", (ctx,)).fetchone()
    return json.loads(row["system_json"]), h.toolbox.definitions()


def first_request(
    life: Path, original: Path | None = None, legacy: bool = False, *, state: bool = False
) -> dict:
    """The request of the model's next reply as it stands in the life in `life` (a throwaway copy):
    the open context's system part and messages and the tool list, as the harness builds
    them (harness.build with a scripted model and the hash embedder; the model's machine's backends
    are made but nothing connects, and no step is run), the body as LocalModel sends it,
    and the prompt the chat template renders from it. A picture the context shows is read
    from this folder: a path under `original` (the life folder the archive names) is read
    under `life` instead, and one outside it is a fault. Returns what was rendered, with
    the hash of the body and of the rendered prompt."""
    import httpx

    from harness import checkpoint_state
    from harness.build import build
    from harness.embed import HashEmbedder
    from harness.local_client import LocalModel
    from harness.model import ScriptedModel
    from harness.world_tools import vm_world

    s = life_settings(life)
    world = vm_world(s) if s.world == "vm" else None
    h = build(s, ScriptedModel([]), "", embedder=HashEmbedder(), world=world)
    try:
        ctx = h.store.get("context_no")
        if ctx is None:
            return {"rendered": False, "why": "no context is open (the next one is opened at "
                                              "the next start)"}
        system, tools = _request_view(h, ctx, legacy)
        messages = h._messages(ctx)
        hint = checkpoint_state.request_hint(s, tools) if state else None
        if s.handover == "staged" and h.store.get("turnover_asked") == ctx:
            tools = []
        pictures, faults = _repoint(messages, original or life, life)
        client = LocalModel(s, http=httpx.Client())
        try:
            body = client.request_body(model=s.model, system=system, messages=messages,
                                       tools=tools, max_tokens=0)
        finally:
            client.http.close()
    finally:
        if getattr(h, "activity", None) is not None:
            h.activity.close()
        h.store.close()
        del h
        gc.collect()

    for k in ("max_tokens", "reasoning_budget_tokens"):
        body.pop(k, None)
    text = json.dumps(body, ensure_ascii=False, sort_keys=True)
    out = {
        "rendered": False,
        "context": ctx,
        "messages": len(body["messages"]),
        "tools": len(body["tools"]),
        "pictures": pictures,
        "picture_faults": faults,
        "body_chars": len(text),
        "body_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    prompt, why = _template(s, body)
    if s.quiet_rollover and not legacy:
        out["quiet_view"] = True
    if hint:
        out["state_hint"] = hint
    if not prompt:
        out["template"] = why if prompt is None else "empty prompt"
    else:
        out["rendered"] = True
        out["template"] = "rendered"
        out["prompt_chars"] = len(prompt)
        out["prompt_sha256"] = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    return out


def _repoint(messages: list[dict], original: Path, life: Path) -> tuple[int, list[str]]:
    """Point the pictures of `messages` at their copies under `life` (in place, in memory
    only); how many there are and what is wrong with them."""
    n, faults = 0, []
    life = _local(life)
    for message in messages:
        for block in message["content"]:
            if block.get("type") != "image" or "path" not in block:
                continue
            n += 1
            path = str(block["path"])
            try:
                rel = Path(path).relative_to(original)
                picture = _child(life, rel.as_posix())
                if picture.exists() and not picture.is_file():
                    raise CheckpointError("Not a picture file")
            except (CheckpointError, ValueError, OSError):
                faults.append(f"{path}: outside the life folder")

                picture = _child(life, "(outside the life folder)")
                if picture.exists():
                    raise CheckpointError("Reserved picture placeholder already exists") from None
            else:
                if not picture.is_file():
                    faults.append(f"{path}: not in the checkpoint")
            block["path"] = str(picture)
    return n, faults


def _template(s: Settings, body: dict) -> tuple[Optional[str], str]:
    """The prompt the life's chat template renders from `body`, as llama-server gives it
    the request (a call's arguments as an object); (None, why) when it cannot be rendered."""
    try:
        import jinja2
        from jinja2 import nodes
        from jinja2.ext import Extension
    except ImportError:
        return None, "not rendered: jinja2 is not installed"
    path = s.chat_template_file
    if path is None or not Path(path).is_file():
        return None, f"not rendered: no chat template file ({path})"

    class Generation(Extension):
        tags = {"generation"}

        def parse(self, parser):
            lineno = next(parser.stream).lineno
            inner = parser.parse_statements(("name:endgeneration",), drop_needle=True)
            return nodes.Scope(inner).set_lineno(lineno)

    env = jinja2.Environment(extensions=[Generation, "jinja2.ext.loopcontrols"])
    env.filters["tojson"] = lambda v, **_: json.dumps(v, ensure_ascii=False)

    def fail(message: str) -> None:
        raise jinja2.TemplateError(message)
    env.globals["raise_exception"] = fail
    given = []
    for m in body["messages"]:
        if m.get("tool_calls"):
            m = {**m, "tool_calls": [{**c, "function": {**c["function"], "arguments": json.loads(
                c["function"]["arguments"])}} for c in m["tool_calls"]]}
        given.append(m)
    try:
        prompt = env.from_string(Path(path).read_text(encoding="utf-8")).render(
            messages=given, tools=body["tools"], add_generation_prompt=True,
            reasoning_effort=body.get("reasoning_effort"), **body.get("chat_template_kwargs", {}))
    except (jinja2.TemplateError, ValueError, KeyError, TypeError, OSError) as e:
        return None, f"the template failed: {type(e).__name__}: {e}"
    return prompt, "rendered"





def _state_pair(source, made, destination=None):
    from harness import checkpoint_state

    pair = _child(destination, checkpoint_state.DIRECTORY) if destination else None
    if pair is not None and pair.exists():
        raise CheckpointError("Unexpected inference state in private staging")
    try:
        source = _local(source)
        return checkpoint_state.candidate(
            _child(source, checkpoint_state.RECORD),
            _child(source, checkpoint_state.SLOT),
            made,
            pair,
        )
    except (KeyError, TypeError, ValueError, RecursionError, OSError, CheckpointError) as error:
        if pair is not None and _ordinary(pair) is not None:
            _cleanup(pair, error)
        return {"status": "omitted"}


def _capture_state(life, work, made, scratch):
    from harness import checkpoint_state

    made["first_request"] = _in_throwaway(
        work, made, lambda t: first_request(t, life, state=True), scratch
    )
    state = made["inference_state"] = _state_pair(life, made, work)
    if state["status"] == "candidate":
        for entry in made["left_out"]:
            if entry["path"].casefold() == checkpoint_state.DIRECTORY + "/":
                entry["why"] = "Only the verified inference cache pair was copied separately."


@dataclass
class _CaptureOptions:
    snapshot_name: str | None = None
    vm: Path = DEFAULT_VM
    run: Runner = subprocess.run
    clock: Callable[[], float] = time.time
    say: Callable[[str], None] = print


    still: Callable[[], bool] | None = None
    copied: Callable[[], None] = lambda: None

    disk_held: bool | None = None


def _capture_source(life: Path, vm: Path, disk: str, still=None) -> Settings:
    if not _child(life, LIFE_FILE).is_file():
        raise CheckpointError(f"there is no life in {life} (no {LIFE_FILE})")
    s0 = _paths(life)
    _verify_test_scripts(s0, vm, disk)
    if disk == "take" and s0.world == "vm" and not (Path(vm) / "snapshot.ps1").is_file():
        raise CheckpointError(
            f"there is no snapshot.ps1 in {vm}: --vm names the folder of the model's machine's "
            f"scripts, the vm folder of the copy of the harness the life runs from (by default "
            f"the one this command runs from, {DEFAULT_VM}); the model's machine's own folder "
            "holds none"
        )
    if still is None and lock_held(s0.lock_path):
        raise CheckpointError("a harness is running this life (its lock is held): stop it first")
    return s0


def take(
    life: Path,
    to: Path | None = None,
    *,
    disk: str = "none",
    with_model_state: bool = False,
    **options,
) -> Path:
    """Make a checkpoint of the stopped life in `life` into `to` (default
    <life>\\data\\checkpoints). `disk`: "take" (vm\\snapshot.ps1), "named" (snapshot_name
    is one the owner took), "none". Returns the checkpoint's folder."""
    capture = _CaptureOptions(**options)
    began_mono, began = time.monotonic(), capture.clock()
    life = _local(life)
    s0 = _capture_source(life, capture.vm, disk, capture.still)
    to = _output(life, to)
    scratch = _scratch(str(life), None)
    seen = _marks(s0)
    to.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="checkpoint-", suffix=".tmp", dir=to))
    try:
        db_copy = work / "data" / "life.db"
        db_copy.parent.mkdir(parents=True)
        if not s0.db_path.is_file():
            raise CheckpointError(f"there is no {s0.db_path} (a life never started)")
        still = capture.still
        copy_db = _copy_sqlite if still is None else _copy_open
        copy_db(s0.db_path, db_copy)
        s = life_settings_from_copy(life, db_copy)
        if s.world == "vm" and disk == "none":
            capture.say(
                "note: no snapshot of the model's machine's disk is recorded (--no-disk): this "
                "checkpoint is not whole"
            )
        files, left_out = _walk(life, passing=still is not None)
        later = [rel for rel in files if still and rel.startswith(WRITTEN_ONCE)]

        def copy(names) -> None:
            for rel in names:
                try:
                    _copy_one(life, work, rel, copy_db)
                except FileNotFoundError:
                    if still is None:
                        raise

        copy(rel for rel in files if rel != "data/life.db" and rel not in later)

        def changed() -> Optional[str]:
            return None if still else life_changed(life, s, seen)

        if why := changed():
            raise CheckpointError(f"{why}: no checkpoint published")
        if still and not still():
            raise CheckpointError("the run went on while the copy was made")
        capture.copied()
        copy(later)
        if still:
            _check_copies(work)
        listed = [
            {"path": rel, "bytes": (work / rel).stat().st_size, "sha256": _sha(work / rel)}
            for rel in files
            if (work / rel).is_file()
        ]
        counted = counts(work, db_copy)
        disk_rec = _disk(
            s, disk, capture.snapshot_name, capture.vm, capture.run, counted, capture.clock
        )
        if disk_rec["snapshot"] and capture.disk_held is not None:
            disk_rec["held"] = capture.disk_held
        if why := changed():
            raise CheckpointError(
                f"{why}: no checkpoint published"
                + (
                    f" (the disk snapshot {disk_rec['snapshot']} was taken; delete it with "
                    f"snapshot.ps1 -Delete -Name {disk_rec['snapshot']} if not wanted)"
                    if disk_rec.get("snapshot") and disk == "take"
                    else ""
                )
            )
        name = f"checkpoint-{utc_stamp(began)}-item{counted['archive']['highest_item']}"
        made = {
            "format": FORMAT,
            "made_ts": began,
            "made": fmt_ts(began, s.shown_timezone),
            "harness": _commit(),
            "life_folder": str(life),
            "world": s.world,
            "life_toml_sha256": _sha(life / LIFE_FILE),
            "settings": {f.name: str(getattr(s, f.name)) for f in fields(s)},
            **counted,
            "disk": disk_rec,
            "files": listed,
            "left_out": left_out,
        }
        made["bytes"] = sum(f["bytes"] for f in listed)

        if with_model_state:
            _capture_state(life, work, made, scratch)
            if why := changed():
                raise CheckpointError(f"{why}: no checkpoint published")
        else:
            made["first_request"] = _in_throwaway(
                work, made, lambda t: first_request(t, life), scratch
            )
        made["seconds"] = round(time.monotonic() - began_mono, 2)
        if (work / MANIFEST).exists() or (work / (MANIFEST + ".part")).exists():
            raise CheckpointError("The source contains a reserved manifest name")
        _write_json(work / MANIFEST, made)
        dest = _child(to, name)
        os.replace(work, dest)
        return dest
    except BaseException as error:
        _cleanup(work, error)
        raise


def _paths(life: Path) -> Settings:
    """The life's settings as its life.toml gives them, without reading its database (no
    database named): enough for its folders, its lock and its world, never for what it shows."""
    life = _local(life)
    for path in (
        LIFE_FILE,
        "data/harness.lock",
        "data/life.db",
        "data/life.db-wal",
        "data/mailbox/in",
        "data/mailbox/out",
    ):
        _child(life, path)
    absent = _child(life, "data/(no database read)")
    if absent.exists():
        raise CheckpointError(f"Unexpected file: {absent}")
    return life_settings_from_copy(life, absent)


def _copy_one(life: Path, work: Path, rel: str, copy_db) -> None:
    src = _child(life, rel)
    dest = _child(work, rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if Path(rel) in DATABASES:
        copy_db(src, dest)
    else:
        shutil.copy2(src, dest)


def _copy_open(src: Path, dest: Path) -> None:
    """A database that the harness has open: SQLite's own online copy, one moment of it. The run
    holds still for this, so the copy is checked only afterwards (`take`)."""
    try:
        source = sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            out = sqlite3.connect(dest)
            try:
                source.backup(out)
                out.execute("PRAGMA journal_mode=DELETE")
            finally:
                out.close()
        finally:
            source.close()
    except sqlite3.Error as e:
        raise CheckpointError(f"{src} could not be copied: {e}") from None


def _check_copies(work: Path) -> None:
    for name in DATABASES:
        if (work / name).is_file():
            db = sqlite3.connect(f"{(work / name).as_uri()}?mode=ro", uri=True)
            try:
                if integrity(db) != ["ok"]:
                    raise CheckpointError(f"the copy of {name} is damaged")
            finally:
                db.close()


def _copy_sqlite(src: Path, dest: Path) -> None:
    """A database of the life, copied as one checked file. The life's own files are never
    opened by SQLite (even a read-only connection makes a -wal and a -shm beside a database
    that had none): the database and the logs beside it are copied as they are (the life is
    stopped, and `life_changed` makes sure it stayed so), and that copy is put through
    SQLite's own backup (harness/backup.py copy_database: the log folded in, the integrity
    checked)."""
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        raw = Path(temp)
        for ending in ("", "-wal", "-journal"):
            part = _child(src.parent, src.name + ending)
            if part.is_file():
                shutil.copyfile(part, raw / part.name)
        try:
            copy_database(raw / src.name, dest)
        except BackupFailed as e:
            raise CheckpointError(f"{src} could not be copied: {e}") from None


def _disk(s: Settings, disk: str, name: Optional[str], vm: Path, run: Runner, counted: dict,
          clock: Callable[[], float]) -> dict:
    if s.world != "vm":
        return {"snapshot": None, "how": "not needed: this life has no machine of its own "
                                         "(the model's files are in world\\, copied above)"}
    _verify_test_scripts(s, vm, disk)
    where = ("the model's notes file and context-end texts are on the model's machine's disk: they come back "
             "only with this snapshot")
    if disk == "take":
        base = f"ckpt-{re.sub(r'[^A-Za-z0-9_-]', '_', Path(s.data_dir).parent.name)[:40]}" \
               f"-item{counted['archive']['highest_item']}"
        taken = take_disk_snapshot(vm, base, run, _whose_disk(s))
        return {"snapshot": taken, "how": "taken by this command", "vm": str(vm), "note": where}
    if disk == "named":
        if not name or not NAME_OK.match(name.split("_")[0]):
            raise CheckpointError(f"{name!r} is not a snapshot name")
        return {"snapshot": name, "how": "named by the owner (not taken or checked here)",
                "vm": str(vm), "note": where}
    return {"snapshot": None, "how": "none recorded (--no-disk): NOT a whole checkpoint",
            "note": where}


def _commit() -> Optional[str]:
    try:
        r = subprocess.run(["git", "-C", str(TREE), "rev-parse", "HEAD"], capture_output=True,
                           text=True, timeout=10)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _write_json(path: Path, value: Any) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)




def _plan(made: dict) -> list[dict]:
    """Validate the entire manifest before copying any file."""
    from harness import checkpoint_state

    files = made.get("files")
    if not isinstance(files, list) or not files:
        raise CheckpointError("Missing checkpoint files list")
    seen = {MANIFEST.casefold()}
    folders = set()
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise CheckpointError("Invalid checkpoint file entry")
        rel = item["path"]
        parts = rel.split("/")
        for part in parts:
            _component(part)
        key = rel.casefold()
        if key == checkpoint_state.DIRECTORY or key.startswith(checkpoint_state.DIRECTORY + "/"):
            raise CheckpointError("Saved inference state cannot be an ordinary checkpoint file")
        parents = {"/".join(parts[:i]).casefold() for i in range(1, len(parts))}
        if key in seen or key in folders or parents & seen:
            raise CheckpointError(f"Conflicting checkpoint path: {rel}")
        if (
            type(item.get("bytes")) is not int
            or item["bytes"] < 0
            or not re.fullmatch("[0-9a-f]{64}", str(item.get("sha256")))
        ):
            raise CheckpointError(f"Invalid checkpoint file details: {rel}")
        seen.add(key)
        folders.update(parents)
    if not {"data/life.db", LIFE_FILE} <= seen:
        raise CheckpointError("Missing required checkpoint files")
    if sum(item["bytes"] for item in files) != made.get("bytes"):
        raise CheckpointError("Checkpoint file sizes do not match the manifest")
    return files


def _empty(dest: Path) -> None:
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise CheckpointError(f"{dest} is not empty: nothing was put back. Move it aside first")


def put_back(ckpt: Path, dest: Path, made: dict) -> list[str]:
    """Populate private staging only. Return the first missing or changed file."""
    ckpt, dest = _local(ckpt), _local(dest)
    _empty(dest)
    files = _plan(made)
    paths = [(_child(ckpt, f["path"]), _child(dest, f["path"])) for f in files]
    for item, (src, out) in zip(files, paths, strict=True):
        if not src.is_file():
            return [f"{item['path']}: not in the checkpoint"]
        out.parent.mkdir(parents=True, exist_ok=True)

        with out.open("xb"):
            pass
        shutil.copy2(src, out)
        if out.stat().st_size != item["bytes"] or _sha(out) != item["sha256"]:
            return [f"{item['path']}: not the bytes the manifest records"]
    return []


def _scratch(original: str, requested: Path | None) -> Path:
    """Compare lexically. The recorded original may no longer exist."""
    if not isinstance(original, str):
        raise CheckpointError("Missing original life folder")
    life = Path(original)
    if not life.is_absolute() or life.drive.startswith("\\") or not life.name:
        raise CheckpointError("Invalid original life folder")
    for part in life.parts[1:]:
        _component(part)
    if requested is None:

        default = tempfile.tempdir or next(
            (os.environ[k] for k in ("TMPDIR", "TEMP", "TMP") if os.environ.get(k)), None
        )
        if not default and os.name == "nt":
            raise CheckpointError("No temporary folder configured for verification")
        requested = Path(default or "/tmp")
    if Path(requested).absolute().is_relative_to(life):
        raise CheckpointError("The scratch folder is inside the original life")
    scratch = _local(requested)
    if not scratch.is_dir():
        raise CheckpointError(f"Missing scratch folder: {scratch}")
    return scratch


def _writable(again, path, error) -> None:
    """A copy of a read-only file is read-only too: only the copy is changed, to remove it."""
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    again(path)


def _cleanup(path: Path, prior: BaseException | None = None) -> None:
    """Report the private path if removal failed, along with the initial error."""
    try:
        shutil.rmtree(path, onexc=_writable)
        try:
            path.lstat()
        except FileNotFoundError:
            return
        raise OSError("folder still present")
    except OSError as error:
        message = f"Private folder cleanup failed at {path}: {error}"
        if prior is None:
            raise _CleanupError(message) from error
        if not isinstance(prior, Exception):
            prior.add_note(message)
            return
        raise _CleanupError(f"{type(prior).__name__}: {prior}. {message}") from prior


def _in_throwaway(ckpt: Path, made: dict, then: Callable[[Path], Any],
                  scratch: Optional[Path] = None) -> Any:
    scratch = _scratch(made.get("life_folder"), scratch)
    if scratch.is_relative_to(_local(ckpt)):
        raise CheckpointError("The scratch folder is inside the checkpoint")
    temp = Path(tempfile.mkdtemp(prefix="checkpoint-check-", dir=scratch))
    try:
        life = temp / "life"
        life.mkdir()
        wrong = put_back(ckpt, life, made)
        if wrong:
            raise CheckpointError("; ".join(wrong[:5]))
        result = then(life)
    except BaseException as error:
        _cleanup(temp, error)
        raise
    _cleanup(temp)
    return result


def read_manifest(ckpt: Path) -> dict:
    try:
        made = json.loads(_child(_local(ckpt), MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CheckpointError(f"{ckpt} has no {MANIFEST}: not a finished checkpoint") from None
    except (OSError, ValueError) as e:
        raise CheckpointError(f"{ckpt / MANIFEST} cannot be read: {e}") from None
    if not isinstance(made, dict):
        raise CheckpointError("Invalid checkpoint manifest")
    if made.get("format") != FORMAT:
        raise CheckpointError(f"{ckpt} is of format {made.get('format')}, not {FORMAT}")
    return made


def _measured(request: dict) -> bool:
    return (
        request.get("rendered") is True
        and request.get("template") == "rendered"
        and type(request.get("prompt_chars")) is int
        and request["prompt_chars"] > 0
        and all(
            re.fullmatch("[0-9a-f]{64}", str(request.get(key)))
            for key in ("body_sha256", "prompt_sha256")
        )
    )


def _request_checks(life: Path, made: dict, context: int | None) -> list[tuple[str, bool, str]]:
    label = "the first request renders"
    was = made.get("first_request") or {}
    if not isinstance(was, dict):
        return [(label, False, "invalid checkpoint request details")]
    try:
        if _has_state(made):
            fr = first_request(life, Path(made["life_folder"]), state=True)
        else:
            fr = first_request(life, Path(made["life_folder"]), not was.get("quiet_view"))
    except Exception as e:
        return [(label, False, f"{type(e).__name__}: {e}")]
    if context is None:
        closed = fr.get("rendered") is False and was.get("rendered") is False
        return [(label, closed, fr.get("why", ""))]
    for source, request in (("checkpoint", was), ("copy", fr)):
        if not _measured(request):
            detail = request.get("template") or "no prompt recorded"
            return [(label, False, f"incomplete: {source}: {detail}")]
    faults = fr["picture_faults"]
    pictures = f"{fr['pictures']} picture(s)" + (": " + "; ".join(faults[:3]) if faults else "")
    same = all(fr[key] == was[key] for key in ("body_sha256", "prompt_sha256"))
    if _has_state(made):
        same = same and bool(fr.get("state_hint")) and fr["state_hint"] == was.get("state_hint")
    detail = (
        f"context {fr['context']}: {fr['messages']} messages, {fr['tools']} tools, "
        f"body {fr['body_chars']:,} characters; template {fr['template']}, "
        f"prompt {fr['prompt_chars']:,} characters"
    )
    if not same:
        detail += " (DIFFERENT from when it was taken)"
    return [
        ("the first request's pictures are the checkpoint's", not faults, pictures),
        (label + ", the same as when it was taken", same, detail),
    ]


def _report_metadata(made: dict) -> dict:
    """Validate fields shared by the verification and restore reports before either copies."""
    for field in ("made", "life_folder"):
        if not isinstance(made.get(field), str) or not made[field]:
            raise CheckpointError(f"Missing or invalid checkpoint {field}")
    archive = made.get("archive")
    if not isinstance(archive, dict) or type(archive.get("highest_item")) is not int:
        raise CheckpointError("Missing or invalid checkpoint archive.highest_item")
    disk = made.get("disk", {})
    if (
        not isinstance(disk, dict)
        or not isinstance(disk.get("vm", ""), str)
        or not isinstance(disk.get("how", ""), str)
        or not isinstance(disk.get("snapshot"), str | None)
    ):
        raise CheckpointError("Invalid checkpoint disk details")
    return disk


def _disk_check(made: dict) -> tuple[str, bool, str] | None:
    disk = _report_metadata(made)
    if made.get("world") != "vm":
        return None
    label = "the model's machine's disk"
    if not disk.get("snapshot"):
        return label, False, disk.get("how", "none recorded")
    command = snapshot_command(Path(disk.get("vm") or DEFAULT_VM), "-List")
    detail = (
        f"snapshot {disk['snapshot']} ({disk.get('how')}); whether it is still in the disk "
        "can only be seen on the real machine: " + " ".join(command)
    )
    return label, True, detail


def _has_state(made: dict) -> bool:
    state = made.get("inference_state")
    return isinstance(state, dict) and state.get("status") == "candidate"


def _state_check(ckpt, made):
    label = "saved inference state"
    if made["inference_state"] == {"status": "omitted"}:
        return label, True, "missing or ineligible, context will be read again"
    if _has_state(made) and _state_pair(ckpt, made) == made["inference_state"]:
        return label, True, "verified candidate, engine compatibility checked on load"
    return label, False, "invalid candidate, restore will read the context again"


def check(ckpt: Path, scratch: Optional[Path] = None) -> tuple[bool, list[str]]:
    """Put the checkpoint into a throwaway life and check it (module text). Returns (all
    good, the report's lines)."""
    made = read_manifest(Path(ckpt))
    disk_result = _disk_check(made)
    lines = [
        f"Checkpoint {Path(ckpt).name}: taken {made['made']} of {made['life_folder']}, "
        f"archive up to item {made['archive']['highest_item']}"
    ]
    began = time.monotonic()
    results: list[tuple[str, bool, str]] = []

    def checked(life: Path) -> None:
        results.append(("every file there, with its recorded hash", True,
                        f"{len(made['files'])} files, {made['bytes']:,} bytes"))
        db_file = life / "data" / "life.db"
        try:
            db = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
            try:
                found = integrity(db)
            finally:
                db.close()
            results.append(("life.db opens and passes SQLite's integrity check",
                            found == ["ok"], "ok" if found == ["ok"] else "; ".join(found[:3])))
        except sqlite3.Error as e:
            results.append(("life.db opens", False, str(e)))
            return
        now = counts(life, db_file)
        for part in ("archive", "notes", "messages", "pictures", "begun_with"):
            same = now[part] == made[part]
            detail = _said(part, now[part]) if same else \
                (f"the manifest says {_said(part, made[part])}; the copy has "
                 f"{_said(part, now[part])}")
            results.append((f"{part.replace('_', ' ')} as the manifest records", same, detail))
        try:
            s = life_settings(life)
            same = _sha(life / LIFE_FILE) == made["life_toml_sha256"] and s.world == made["world"]
            results.append(("the settings read", same, f"world {s.world!r}, door {s.door!r}"))
        except LifeError as e:
            results.append(("the settings read", False, str(e)))
            return
        from harness.backup import (_check_append_only, _check_keyword_index, _check_records,
                                    _tables)
        db = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            for name, fn in (("the archive's records (backup.py)",
                              lambda: _check_records(s, db, _tables(db), [])),
                             ("the archive refuses edits (backup.py)",
                              lambda: _check_append_only(db))):
                good, detail = fn()
                results.append((name, good, detail))
        finally:
            db.close()
        good, detail = _check_keyword_index(db_file)
        results.append(("the keyword index (backup.py)", good, detail))
        results.extend(_request_checks(life, made, now["archive"].get("open_context")))
        if "inference_state" in made:
            results.append(_state_check(ckpt, made))

    try:
        _in_throwaway(ckpt, {**made, "first_request": None}, checked, scratch)
    except CheckpointError as e:
        results.append(
            (
                "private copy cleanup"
                if isinstance(e, _CleanupError)
                else "every file there, with its recorded hash",
                False,
                str(e),
            )
        )
    if disk_result:
        results.append(disk_result)
    return _check_report(lines, results, began)


def _check_report(lines, results, began):
    lines += [
        f"  {'ok    ' if good else 'FAILED'}  {name}: {detail}" for name, good, detail in results
    ]
    failed = [r for r in results if not r[1]]
    lines.append(
        f"{len(results) - len(failed)} of {len(results)} checks passed"
        + (
            ": this checkpoint can be put back."
            if not failed
            else ": do not count on this checkpoint."
        )
        + f" (checked in {time.monotonic() - began:.1f} s)"
    )
    return not failed, lines


def _said(part: str, value: Any) -> str:
    if part == "archive":
        return (f"up to item {value['highest_item']} ({value['items']} items, "
                f"{value['contexts']} contexts, open {value['open_context']} with "
                f"{value['open_context_messages']} messages)")
    if part == "notes":
        return f"{value['versions']} versions, newest {value['newest_version']}"
    if part == "messages":
        return (f"{len(value['waiting_outside'])} waiting outside, {value['his']} of his "
                f"({value['his_not_read_by_owner']} not read by the owner), "
                f"{len(value['records'])} records")
    if part == "pictures":
        return f"{value['files']} files, {value['bytes']:,} bytes"
    return json.dumps(value, sort_keys=True)[:200]


def restore(
    ckpt: Path,
    say: Callable[[str], None] = print,
    *,
    life: Path | None = None,
    with_model_state: bool = False,
) -> Path:
    """Verify privately, then publish at the independently supplied original location."""
    if life is None or not Path(life).is_absolute():
        raise CheckpointError("Restore requires --life with the original absolute folder")
    ckpt = _local(ckpt)
    made = read_manifest(ckpt)
    disk = _report_metadata(made)
    dest = _local(life)
    if Path(made["life_folder"]) != dest:
        raise CheckpointError("The selected folder differs from the original life folder")
    if ckpt.is_relative_to(dest) or dest.is_relative_to(ckpt):
        raise CheckpointError("The checkpoint and restore folder overlap")
    _empty(dest)
    _plan(made)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="restore-", dir=dest.parent) as tmp:
        staged = Path(tmp) / "life"
        staged.mkdir()
        wrong = put_back(ckpt, staged, made)
        if wrong:
            raise CheckpointError("Nothing was put back: " + wrong[0])
        carried = (
            with_model_state
            and _has_state(made)
            and _state_pair(ckpt, made, staged) == made["inference_state"]
        )
        _empty(_local(dest))


        if os.name == "nt" and dest.exists():
            dest.rmdir()
        staged.rename(dest)
    say(f"Put back into {dest}: archive up to item {made['archive']['highest_item']}, "
        f"{len(made['files'])} files, every hash as recorded.")
    if with_model_state or "inference_state" in made:
        say(
            "Inference state restored as a candidate. Engine compatibility is checked on load."
            if carried
            else "No inference state restored. The context will be read again."
        )
    if made.get("world") == "vm":
        if disk.get("snapshot"):
            say(f"The model's machine's disk is NOT put back by this command. With the machine stopped "
                f"(vm\\stop.ps1), run: powershell -ExecutionPolicy Bypass -File "
                f"{Path(disk.get('vm') or DEFAULT_VM) / 'restore.ps1'} -Name {disk['snapshot']}"
                f" (it keeps the disk as it is now as a snapshot named pre-restore_<time>).")
        else:
            say("This checkpoint names no snapshot of the model's machine's disk: the model's notes file and "
                "context-end texts on it are whatever the disk holds now.")
    return dest




def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="checkpoint.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    viewer = sub.add_parser("viewer", help="open the direct local owner viewer for portable runs")
    viewer.add_argument("--life", required=True, type=Path, help="original absolute run folder")
    viewer.add_argument("--storage", required=True, type=Path, help="private absolute folder")
    viewer.add_argument("--initialize-as", help="first use only, the initial run label")
    t = sub.add_parser("take", help="make a checkpoint of a stopped life")
    t.add_argument("--life", required=True, type=Path)
    t.add_argument("--to", type=Path,
                   help="where checkpoints go (default <life>\\data\\checkpoints)")
    t.add_argument(
        "--with-model-state", action="store_true", help="include a verified cache if eligible"
    )
    g = t.add_mutually_exclusive_group()
    g.add_argument("--take-disk-snapshot", action="store_true",
                   help="take a snapshot of the model's machine's disk with vm\\snapshot.ps1")
    g.add_argument("--disk-snapshot", help="the name of a snapshot the owner took at this moment")
    g.add_argument("--no-disk", action="store_true", help="record no disk snapshot")
    t.add_argument("--vm", type=Path, default=DEFAULT_VM,
                   help="the folder of the model's machine's scripts, snapshot.ps1 among them (default: "
                        "the vm folder of the copy this command runs from)")
    c = sub.add_parser("check", help="check a checkpoint in a throwaway life")
    c.add_argument("checkpoint", type=Path)
    c.add_argument("--scratch", type=Path, help="where the throwaway life is made")
    r = sub.add_parser("restore", help="put a checkpoint back at its life folder")
    r.add_argument("checkpoint", type=Path)
    r.add_argument("--life", type=Path, required=True, help="original absolute life folder")
    r.add_argument(
        "--with-model-state", action="store_true", help="restore a verified cache candidate"
    )
    a = p.parse_args(argv)
    try:
        if a.command == "viewer":
            from ui.managed import run

            return run(a.life, a.storage, a.initialize_as, backend=sys.modules[__name__])
        if a.command == "take":
            disk = "take" if a.take_disk_snapshot else "named" if a.disk_snapshot else "none"
            s = _paths(a.life)
            if s.world == "vm" and disk == "none" and not a.no_disk:
                raise CheckpointError("this life has the model's machine: give --take-disk-snapshot, "
                                      "--disk-snapshot <name>, or --no-disk")
            dest = take(
                a.life,
                a.to,
                disk=disk,
                snapshot_name=a.disk_snapshot,
                vm=a.vm,
                with_model_state=a.with_model_state,
            )
            made = read_manifest(dest)
            print(f"Checkpoint taken: {dest}\n  archive up to item "
                  f"{made['archive']['highest_item']}, {len(made['files'])} files, "
                  f"{made['bytes']:,} bytes, in {made['seconds']} s; disk: "
                  f"{made['disk'].get('snapshot') or made['disk'].get('how')}")
            good, lines = check(dest)
            print("\n".join(lines))
            return 0 if good else 1
        if a.command == "check":
            good, lines = check(a.checkpoint, a.scratch)
            print("\n".join(lines))
            return 0 if good else 1
        restore(a.checkpoint, life=a.life, with_model_state=a.with_model_state)
        return 0
    except (CheckpointError, LifeError, BackupFailed, OSError) as e:
        print(f"checkpoint: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
