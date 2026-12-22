"""The model server's computed state (its one slot), saved to disk when the owner
borrows the graphics card (the PC switch) or stops the harness gently, and loaded
at the next start of the server instead of reading the model's whole context again.
Host side only: nothing here is shown to the model, and what the model is told about a stop is
the same with it or without it (Settings.save_model_state).

What llama-server (build 13171, `--slot-save-path`) offers, and what it does not
check (measured): a restore compares the
tokens and pictures of the next request with what it holds and computes again from
the first difference, so a file that is merely out of date only costs time; but the
saved numbers themselves are trusted (a file cut by 4 KB restored with success, a
changed byte or a file from another model with the same tokenizer would be used),
and saving an empty slot "succeeds". So:

- A save is kept only when the server saved more than 0 tokens and the file on disk
  has exactly the bytes it reported. Its side record is deleted before the save
  begins, so a save cut off by anything (a crash, an emergency stop, a full disk)
  leaves a file with no record, which is never loaded.
- Only after the server has ended (the graphics card is free by then) is the file
  checksummed and the side record written: the model's files (a LoRA add-on, when one is
  set, with its sha256 and scale, as the server read it at its start), the build, the server's arguments, the chat template,
  the tokens saved, the archive's last item then, the checksum, the time.
- At a start, the file is loaded only when that record matches the server now
  running, names an archive item that is still in the archive as it was (a life.db
  put back from an older backup does not), and the checksum matches. Anything else:
  the slot is erased, both files are deleted and the model's context is read again.
  After an attempted load with no confirmed erase, the marked files stay until the
  next start and the server must be retired before another request.
- With a LoRA add-on (Settings.lora_file), one request of one token is made just before the
  load, so that the server's slot is marked with its add-on: without it the server threw the
  loaded state away at the first request (LlamaServer.slot_takes_lora). The
  identity checks above are made before it, so a state is still loaded only into the same
  model, add-on and scale.
- After a load, the first reply's count of reused tokens is logged, and both files
  are deleted. There is never more than one file per life (`data\\model-state\\`).

Loaded again after a start whose first reply never came (Settings.model_state_reload): the
record then also names the request it was saved from (`request_prefix`: the context, how
many of its messages, and a hash of its system part, its tools and those messages). The
record is marked before a load (`loading_since`), marked again once the server has loaded
it with the counts saved (`loaded_at`, the first mark taken off), and once more just before
the first request after it is sent (`asked_at`). At a later start, a state whose load
finished and after which no request was sent (the harness crashed or was ended during a
pause, say) is loaded again, with every check above made again and one more: the context
the next request is built from must still begin with exactly the messages, system part and
tools it was saved from. A load that never finished (a kill mid-load, or a load that took
the server down), a request sent after the load with no reply back, or a prefix that does
not match: the file is deleted and the model's context is read again, as before. Without the
setting (a life begun before), a state is loaded at most once."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from .config import Settings

STATE_DIR = "model-state"
SLOT_FILE = "slot.bin"
RECORD_FILE = "slot.json"
RECORD_VERSION = 2
LEGACY_VERSION = 1
SAMPLE_BYTES = 1024**2
RESTORE_SECONDS = 60.0
ERASE_SECONDS = 10.0
PROPS_SECONDS = 2.0




MIN_FREE_BYTES = 5 * 2**30
BYTES_PER_TOKEN = 24_000
CHUNK = 8 * 2**20

STATUS_KEY = "model_state_start"


IDENTITY = {
    "model_file": "model file",
    "model_bytes": "model file size",
    "model_mtime_ns": "model file modification time",
    "vision_file": "vision file",
    "vision_bytes": "vision file size",
    "vision_mtime_ns": "vision file modification time",
    "model_sample_sha256": "model file sample",
    "vision_sample_sha256": "vision file sample",


    "lora_file": "LoRA add-on",
    "lora_bytes": "LoRA add-on size",
    "lora_mtime_ns": "LoRA add-on modification time",
    "lora_sha256": "LoRA add-on content",
    "lora_scale": "LoRA add-on scale",
    "build": "llama.cpp build",
    "args": "set of server arguments",
    "template_sha256": "chat template",
}
_PART = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)






FILE_ARGS = ("-m", "--model", "--mmproj", "--chat-template-file", "--lora", "--lora-scaled")


def files_by_name(args: Any) -> Any:
    """The server's arguments (`state_args`) with the folder taken off each FILE_ARGS value;
    anything else as it is."""
    if not isinstance(args, list):
        return args
    out = list(args)
    for i in range(1, len(out)):
        if out[i - 1] in FILE_ARGS and isinstance(out[i], str):
            out[i] = out[i].replace("\\", "/").rsplit("/", 1)[-1]
    return out


class NotKept(Exception):
    """Why a save or a load was not used; said in the host log."""


@dataclass
class Saved:
    """A save made just before the server is ended: what `after_stop` needs."""
    kept: bool
    why: str
    tokens: int = 0
    size: int = 0
    seconds: float = 0.0
    identity: dict = field(default_factory=dict)
    item: Optional[dict] = None
    ts: float = 0.0
    at_once: bool = False
    prefix: Optional[dict] = None


def state_dir(s: Settings) -> Path:
    return s.data_dir / STATE_DIR


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise NotKept("a stop at once came while it was checked")


def checksum(path: Path, cancelled: Callable[[], bool] | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            _check_cancelled(cancelled)
            block = f.read(CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _parts(path: Path) -> list[Path]:
    """Use the configured path itself at its position, even on case-sensitive disks."""
    match = _PART.fullmatch(path.name)
    if not match:
        return [path]
    ordinal, count = int(match.group(2)), int(match.group(3))
    if not 1 <= ordinal <= count:
        raise NotKept("invalid model or vision file part number")
    return [
        path if n == ordinal else path.parent / f"{match.group(1)}-{n:05d}-of-{match.group(3)}.gguf"
        for n in range(1, count + 1)
    ]


def _file_facts(path: Path, deadline: float | None) -> tuple[int, int, str]:
    """Size, latest mtime and SHA-256 of each part's size and nonoverlapping edges."""
    digest = hashlib.sha256()
    stats = []
    for part in _parts(path):
        if deadline is not None:
            _left(deadline)
        with part.open("rb") as f:
            st = os.fstat(f.fileno())
            size = st.st_size
            digest.update(size.to_bytes(8, "big"))
            first = f.read(min(size, SAMPLE_BYTES))
            f.seek(max(len(first), size - SAMPLE_BYTES))
            last = f.read(SAMPLE_BYTES)
            if len(first) + len(last) != min(size, 2 * SAMPLE_BYTES):
                raise NotKept("the model file sample was incomplete")
            digest.update(first)
            digest.update(last)
        after = part.stat()
        if not os.path.samestat(st, after) or (size, st.st_mtime_ns) != (
            after.st_size,
            after.st_mtime_ns,
        ):
            raise NotKept("a file changed while its sample was read")
        stats.append(st)
    return sum(st.st_size for st in stats), max(st.st_mtime_ns for st in stats), digest.hexdigest()


def model_facts(s: Settings, deadline: float | None = None) -> dict:
    facts = {}
    for name, path in (("model", s.model_file), ("vision", s.vision_file)):
        size, mtime, sample = _file_facts(path, deadline) if path else (None, None, None)
        facts[f"{name}_file"] = path.name if path else None
        facts[f"{name}_bytes"] = size
        facts[f"{name}_mtime_ns"] = mtime
        facts[f"{name}_sample_sha256"] = sample
    return facts


def _left(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise NotKept("the time allowed for saving ran out")
    return remaining


def _reader(db_path: Path, deadline: float | None = None) -> sqlite3.Connection:
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    timeout = 5 if deadline is None else min(5, _left(deadline))
    return sqlite3.connect(uri, uri=True, timeout=timeout)


def _refresh_lock_wait(db: sqlite3.Connection, deadline: float) -> None:
    """Opening can consume the original timeout before SQLite takes its read lock."""
    milliseconds = int(min(5, _left(deadline)) * 1000)
    db.execute(f"PRAGMA busy_timeout={milliseconds}")
    _left(deadline)


def last_item(db_path: Path, *, deadline: float | None = None) -> dict | None:
    """The archive's last item (its id, time and a hash of its text), read on a
    connection of its own (a save may run in another thread than the loop's)."""
    db = _reader(db_path, deadline)
    try:
        if deadline is not None:
            _refresh_lock_wait(db, deadline)
        row = db.execute("SELECT id, ts, text FROM items ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        db.close()
    if row is None:
        return None
    return {"id": int(row[0]), "ts": float(row[1]),
            "text_sha256": hashlib.sha256(row[2].encode("utf-8")).hexdigest()}


def item_still_there(db_path: Path, item: Optional[dict]) -> bool:
    """Whether the archive still holds `item` as it was when the state was saved."""
    if item is None:
        return last_item(db_path) is None
    db = _reader(db_path)
    try:
        row = db.execute("SELECT ts, text FROM items WHERE id=?", (int(item["id"]),)).fetchone()
    finally:
        db.close()
    return (row is not None and float(row[0]) == float(item["ts"])
            and hashlib.sha256(row[1].encode("utf-8")).hexdigest() == item["text_sha256"])


def _prefix_parts(
    db: sqlite3.Connection, settings: Settings | None, ctx: int, tools: list
) -> tuple[str, list, list] | None:
    """Use stored bytes as before, or the quiet request view if enabled."""
    system = db.execute("SELECT system_json FROM contexts WHERE no=?", (ctx,)).fetchone()
    if system is None:
        return None
    rows = db.execute(
        "SELECT role, content FROM messages WHERE context_no=? ORDER BY seq", (ctx,)
    ).fetchall()
    if settings is None or not settings.quiet_rollover:
        return system[0] or "", tools, rows

    from .describe import request_system
    from .pause_history import present
    from .tools import request_tools
    from .turnover import HANDOVER

    db.row_factory = sqlite3.Row
    state = {
        key: json.loads(value)
        for key, value in db.execute(
            "SELECT key, value FROM state WHERE key IN (?, 'turnover_asked')", (HANDOVER,)
        )
    }
    offered = request_tools(
        settings, ctx, tools, state.get(HANDOVER) or {}, state.get("turnover_asked") == ctx
    )
    view = request_system(settings, json.loads(system[0]))
    messages = [{"role": role, "content": json.loads(body)} for role, body in rows]
    shown = present(db, ctx, messages, settings.shown_timezone)
    return (
        "quiet\n" + json.dumps(view),
        offered,
        [(m["role"], json.dumps(m["content"])) for m in shown],
    )


def request_prefix(
    db_path: Path | Settings,
    tools: list,
    ctx: int | None = None,
    n: int | None = None,
    *,
    deadline: float | None = None,
) -> dict | None:
    """What a request of context `ctx` (by default the life's current one) begins with: its
    system part, its tools and its first `n` messages (by default all it holds now), as a
    hash over the exact stored text (the request view with quiet_rollover), with the
    context's number and `n`. None when there is
    no such context or it holds fewer than `n` messages. Read on a connection of its own
    (a save may run in another thread than the loop's)."""
    settings = db_path if isinstance(db_path, Settings) else None
    db = _reader(settings.db_path if settings else db_path, deadline)
    try:
        db.execute("BEGIN")
        if deadline is not None:

            _left(deadline)
            db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
            _refresh_lock_wait(db, deadline)
        if ctx is None:
            row = db.execute("SELECT value FROM state WHERE key='context_no'").fetchone()
            ctx = json.loads(row[0]) if row is not None else None
            if not isinstance(ctx, int):
                return None
        parts = _prefix_parts(db, settings, ctx, tools)
        if parts is None:
            return None
        system_text, tools, rows = parts
    finally:
        db.close()
    if n is None:
        n = len(rows)
    if len(rows) < n:
        return None
    if deadline is not None:
        _left(deadline)
    h = hashlib.sha256()
    data_parts = [system_text, json.dumps(tools, sort_keys=True, ensure_ascii=False)]
    data_parts.extend(f"{role}\n{content}" for role, content in rows[:n])
    for part in data_parts:
        if deadline is not None:
            _left(deadline)
        data = part.encode("utf-8")
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return {"context": int(ctx), "messages": int(n), "sha256": h.hexdigest()}


def _reason(e: BaseException) -> str:
    from .server import SlotFailed
    if isinstance(e, (NotKept, SlotFailed)):
        return str(e)
    if isinstance(e, httpx.TimeoutException):
        return f"the server did not answer in time ({type(e).__name__})"
    return f"{type(e).__name__}: {e}"


class ModelState:
    """The saved state of one life's model server. `server` is the harness's
    `server.LlamaServer` (anything with `slot`, `build_info`, `state_args` and
    `running`); with any other server, or with the setting off, nothing is done."""

    def __init__(self, s: Settings, log: Callable[[str], None],
                 tools: Optional[Callable[[], list]] = None):
        """`tools`: the tool definitions the model's requests are sent with now, for the request a
        state was saved from (Settings.model_state_reload; none: an empty list)."""
        self.s = s
        self.log = log
        self.tools = tools or (lambda: [])
        self.dir = state_dir(s)
        self.file = self.dir / SLOT_FILE
        self.record = self.dir / RECORD_FILE
        self._lock = threading.Lock()
        self.loaded: Optional[dict] = None

    def enabled(self, server: Any) -> bool:
        return bool(self.s.save_model_state) and server is not None \
            and callable(getattr(server, "slot", None))



    def save(self, server: Any, why: str) -> Optional[Saved]:
        """Save the slot now, within Settings.model_state_save_seconds. Never raises;
        None when nothing was tried. Call `after_stop` with what it returns once the
        server has been ended."""
        if not self.enabled(server):
            return None
        try:
            if not server.running():
                return None
        except Exception:
            return None
        with self._lock:
            self.loaded = None
            began = time.monotonic()
            deadline = began + self.s.model_state_save_seconds
            saved = Saved(kept=False, why=why)
            try:


                self._unlink(self.record)
                self._unlink(self.record.with_name(RECORD_FILE + ".tmp"))
                self.dir.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(self.dir).free
                largest = BYTES_PER_TOKEN * self.s.context_tokens
                if free < MIN_FREE_BYTES + largest:
                    raise NotKept(f"only {free / 2**30:.1f} GB is free on its disk; a save needs "
                                  f"{(MIN_FREE_BYTES + largest) / 2**30:.1f} GB, so that "
                                  f"{MIN_FREE_BYTES / 2**30:.0f} GB stays free after it")
                saved.identity = self._identity(server, deadline)
                saved.item = last_item(self.s.db_path, deadline=deadline)
                if self.s.model_state_reload:
                    _left(deadline)
                    saved.prefix = request_prefix(self.s, self.tools(), deadline=deadline)
                timeout = _left(deadline)
                saved.at_once = True
                answer = server.slot("save", timeout, SLOT_FILE)
                saved.at_once = False
                _left(deadline)
                saved.tokens = int(answer.get("n_saved") or 0)
                written = int(answer.get("n_written") or -1)
                if saved.tokens <= 0:
                    raise NotKept("the server saved 0 tokens (its slot was empty)")
                saved.size = self.file.stat().st_size
                if saved.size != written:
                    raise NotKept(f"the file holds {saved.size:,} bytes and the server reported "
                                  f"{written:,}")
                free = shutil.disk_usage(self.dir).free
                if free < MIN_FREE_BYTES:
                    raise NotKept(f"it left only {free / 2**30:.1f} GB free on its disk")
                _left(deadline)
            except Exception as e:
                self._unlink(self.file)
                self.log(f"the model's state was not saved at {why}: {_reason(e)}; the next "
                         f"start reads the model's context again")
                return saved
            saved.kept = True
            saved.ts = time.time()
            saved.seconds = time.monotonic() - began
            self.log(f"the model's state was saved at {why}: {saved.tokens:,} tokens, "
                     f"{saved.size / 2**30:.2f} GB, in {saved.seconds:.1f} s; it is checked "
                     f"once the server has ended")
            return saved

    def after_stop(self, saved: Optional[Saved],
                   cancelled: Callable[[], bool] = lambda: False) -> None:
        """The server has ended (the graphics card is free): checksum the file and write
        its side record; a save not kept has its file deleted now (the server may have
        held it open before). `cancelled`: a stop at once that came meanwhile (looked at
        again after the checksum, before the record is written): nothing is kept. Never
        raises."""
        if saved is None:
            return
        with self._lock:
            if not saved.kept:
                self._unlink(self.file)
                return
            began = time.monotonic()
            try:
                size = self.file.stat().st_size
                if size != saved.size:
                    raise NotKept(f"the file changed after the save ({size:,} bytes, "
                                  f"{saved.size:,} saved)")
                digest = checksum(self.file, cancelled)
                _check_cancelled(cancelled)
                record = {"version": RECORD_VERSION, "file": SLOT_FILE,
                          "identity": saved.identity, "tokens": saved.tokens,
                          "bytes": saved.size, "item": saved.item,
                          "sha256": digest, "saved_at": saved.ts,
                          "why": saved.why}
                if self.s.model_state_reload:
                    record["prefix"] = saved.prefix
                self._write_record(record, cancelled)
                _check_cancelled(cancelled)
            except Exception as e:
                self._delete_both()
                self.log(f"the model's saved state could not be recorded: {_reason(e)}; it was "
                         f"deleted, and the next start reads the model's context again")
                return
            self.log(f"the model's saved state was checked and recorded in "
                     f"{time.monotonic() - began:.1f} s ({record['sha256'][:12]}…)")



    def tidy(self) -> None:
        """Delete what can never be loaded, before anything else at a harness start
        (whether or not the server then starts): a state file with no side record (a save
        cut off, a kill between the save and the record), a record with no file, a record
        of a load whose first reply never came, and everything when the setting is off.
        Never raises."""
        with self._lock:
            self._unlink(self.record.with_name(RECORD_FILE + ".tmp"))
            if not self._present():
                return
            why = None
            if not self.s.save_model_state:
                why = "saving the model's state is off for this life"
            elif not self.record.is_file():
                why = "a state file with no side record (its save did not finish)"
            elif not self.file.is_file():
                why = "a side record with no state file"
            else:
                try:
                    record = json.loads(self.record.read_text(encoding="utf-8"))
                    if not isinstance(record, dict):
                        raise ValueError("not a record")
                except (OSError, ValueError) as e:
                    why = f"its side record cannot be read ({type(e).__name__})"
                else:
                    why = self._never_again(record)
            if why:
                self._delete_both()
                self.log(f"the model's saved state was deleted at the start: {why}")



    def _check_identity(self, server: Any, saved_identity: dict, *, legacy: bool = False) -> None:
        now = self._identity(server)
        for key in ("model_sample_sha256", "vision_sample_sha256"):
            if legacy:

                saved_identity.setdefault(key, now[key])
            elif key not in saved_identity:
                raise NotKept(f"the {IDENTITY[key]} is missing")
        for key, what in IDENTITY.items():
            was, is_ = saved_identity.get(key), now.get(key)
            if key == "args" and self.s.model_state_reload:
                was, is_ = files_by_name(was), files_by_name(is_)
            if was != is_:
                raise NotKept(
                    f"it was saved with another {what} "
                    f"({saved_identity.get(key)!r}, now {now.get(key)!r})"
                )

    def _validated_record(self, server: Any) -> tuple[dict, int, int]:
        if not self.record.is_file():
            raise NotKept("its side record is missing (the save did not finish)")
        if not self.file.is_file():
            raise NotKept("the state file is missing")
        try:
            record = json.loads(self.record.read_text(encoding="utf-8"))
            tokens, size = int(record["tokens"]), int(record["bytes"])
            saved_identity, digest = dict(record["identity"]), str(record["sha256"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise NotKept(f"its side record cannot be read ({type(e).__name__})") from None
        never = self._never_again(record)
        if never:
            raise NotKept(never)
        version = record.get("version")
        if type(version) is not int or version not in (LEGACY_VERSION, RECORD_VERSION):
            raise NotKept(f"its side record is of another version ({record.get('version')!r})")
        self._check_identity(server, saved_identity, legacy=version == LEGACY_VERSION)
        record.update(version=RECORD_VERSION, identity=saved_identity)
        if not item_still_there(self.s.db_path, record.get("item")):
            item = (record.get("item") or {}).get("id")
            raise NotKept(
                f"the archive no longer holds item {item} as it was when the "
                f"state was saved (a life.db put back from a backup?)"
            )
        if self.s.model_state_reload:
            self._check_prefix(record.get("prefix"))
        actual = self.file.stat().st_size
        if actual != size:
            raise NotKept(f"the state file holds {actual:,} bytes, {size:,} were saved")
        if checksum(self.file) != digest:
            raise NotKept("the state file's checksum does not match its record")
        return record, tokens, size

    def restore(self, server: Any) -> dict:
        """Load the saved state into the server just started, when everything about it
        checks out. Returns how the start went, for the owner's status: {"how":
        "loaded", "tokens": N} or {"how": "read", "why": …}. An "unverified"
        result requires a fresh server before any request."""
        if not self.enabled(server):
            why = ("saving the model's state is off for this life" if not self.s.save_model_state
                   else "this server cannot save its state")
            if self._present():
                self.remove(why)
            return {"how": "read", "why": why}
        with self._lock:
            self.loaded = None
            if not self._present():
                return {"how": "read", "why": "no saved state"}
            began = time.monotonic()
            attempted = False
            try:
                record, tokens, size = self._validated_record(server)



                self._write_record({**record, "loading_since": time.time()})
                attempted = True
                if self.s.lora_file is not None:


                    self._slot_takes_lora(server)
                answer = server.slot("restore", RESTORE_SECONDS, SLOT_FILE)
                restored, read = answer.get("n_restored"), answer.get("n_read")
                if "error" in answer or type(restored) is not int or type(read) is not int:
                    raise NotKept("the server did not confirm the load counts")
                if restored != tokens or read != size:
                    raise NotKept(f"the server loaded {restored:,} tokens from {read:,} bytes; "
                                  f"{tokens:,} tokens in {size:,} bytes were saved")
                loads = int(record.get("loads") or 0) + 1
            except Exception as e:
                why = _reason(e)
                if not self._erase(server) and attempted:
                    return {"how": "unverified", "why": why}
                self._delete_both()
                self.log(f"the model's saved state was not loaded: {why}; its files were "
                         f"deleted, and the model's context is read again in full")
                return {"how": "read", "why": why}
            seconds = time.monotonic() - began
            self.loaded = {"tokens": tokens, "seconds": round(seconds, 1),
                           "saved_at": record.get("saved_at"), "why": record.get("why")}
            again = f"; loaded {loads} times so far" if loads > 1 else ""
            self.log(f"the model's saved state was loaded: {tokens:,} tokens in {seconds:.1f} s "
                     f"(checks included; saved at {record.get('why') or 'a stop'}{again})")
            if self.s.model_state_reload:


                done = {k: v for k, v in record.items() if k != "loading_since"}
                try:
                    self._write_record({**done, "loaded_at": time.time(), "loads": loads})
                except OSError as e:
                    self.log(f"the model's saved state could not be marked as loaded ({e}); a "
                             f"later start will not load it again")
            return {"how": "loaded", "tokens": tokens}

    def confirm(self, usage: dict, waited: Optional[float]) -> Optional[dict]:
        """The first reply after a load has come: log how much of its request the server
        reused, then delete the file and its record. None when no load was waiting."""
        with self._lock:
            loaded, self.loaded = self.loaded, None
            if loaded is None:
                return None
            cached = int((usage or {}).get("cached_tokens") or 0)
            prompt = int((usage or {}).get("input_tokens") or 0)
            self._delete_both()
            wait = f"; its first part came {waited:.1f} s after it was asked for" \
                if waited is not None else ""
            if cached > 0:
                self.log(f"the first reply after the load reused {cached:,} of the {prompt:,} "
                         f"tokens of its request ({loaded['tokens']:,} were loaded){wait}; the "
                         f"state file was deleted")
            else:
                self.log(f"the first reply after the load reused none of the {prompt:,} tokens "
                         f"of its request ({loaded['tokens']:,} were loaded): the server read it "
                         f"again in full{wait}; the state file was deleted")
            return {"cached": cached, "prompt": prompt, "reused": cached > 0}

    def asking(self) -> None:
        """Just before the first request after a load is sent (Settings.model_state_reload):
        the record is marked, so a later start never loads again a state after which a
        request was sent and no reply came (the state may be why). Where the mark cannot be
        written, both files are deleted. Never raises."""
        if not self.s.model_state_reload or self.loaded is None:
            return
        with self._lock:
            if self.loaded is None or self.loaded.get("asked"):
                return
            self.loaded["asked"] = True
            try:
                record = json.loads(self.record.read_text(encoding="utf-8"))
                if not isinstance(record, dict):
                    raise ValueError("not a record")
                self._write_record({**record, "asked_at": time.time()})
            except (OSError, ValueError) as e:
                self._delete_both()
                self.log(f"the model's saved state was deleted: it could not be marked before "
                         f"the first request after its load ({type(e).__name__})")

    def remove(self, why: str) -> None:
        """Delete the file and its record, with a line in the host log."""
        with self._lock:
            self.loaded = None
            if self._present():
                self._delete_both()
                self.log(f"the model's saved state was deleted: {why}")



    def _never_again(self, record: dict) -> Optional[str]:
        """Why a state that was loaded before may not be loaded now, or None."""
        if not self.s.model_state_reload:
            if record.get("loading_since") or record.get("loaded_at"):
                return "it was loaded at an earlier start whose first reply never came"
            return None
        if record.get("loading_since"):
            return "its load at an earlier start did not finish"
        if record.get("asked_at"):
            return ("a request was sent after it was loaded at an earlier start, and no reply "
                    "came")
        return None

    def _check_prefix(self, saved: Any) -> None:
        """The request to come must begin exactly as the one the state was saved from
        (Settings.model_state_reload): the same context, its system part and tools, and its
        first messages as they were. Raises NotKept."""
        if not isinstance(saved, dict) or not isinstance(saved.get("context"), int) \
                or not isinstance(saved.get("messages"), int) or not saved.get("sha256"):
            raise NotKept("its side record does not name the request it was saved from")
        now = request_prefix(self.s, self.tools(), n=saved["messages"])
        if now is None or now["context"] != saved["context"] or now["sha256"] != saved["sha256"]:
            raise NotKept(f"the next request does not begin as the one it was saved from "
                          f"(context {saved['context']}, its first {saved['messages']} messages, "
                          f"the system part and the tools)")

    def _identity(self, server: Any, deadline: float | None = None) -> dict:
        s = self.s
        template = None
        if s.chat_template_file is not None:
            loaded = getattr(server, "template_bytes", None)
            if loaded is None or loaded != s.chat_template_file.read_bytes():
                raise NotKept("the chat template at server start is unknown or has changed")
            template = hashlib.sha256(loaded).hexdigest()
        identity = model_facts(s, deadline)
        started = getattr(server, "model_facts", None)
        if isinstance(started, dict) and identity != started:
            raise NotKept("model or vision sample changed or unknown at server start")
        if s.lora_file is not None:


            facts = getattr(server, "lora_facts", None)
            if not isinstance(facts, dict):
                raise NotKept("the LoRA add-on the server loaded is not known")
            identity.update({k: facts[k] for k in ("lora_file", "lora_bytes", "lora_mtime_ns",
                                                   "lora_sha256")},
                            lora_scale=float(s.lora_scale))
        timeout = PROPS_SECONDS if deadline is None else min(PROPS_SECONDS, _left(deadline))
        build = server.build_info(timeout)
        if not build:
            raise NotKept("the server did not say its build")
        return {
            **identity,
            "build": build,
            "args": list(server.state_args()),
            "template_sha256": template,
        }

    @staticmethod
    def _slot_takes_lora(server: Any) -> None:
        """(Settings.lora_file) LlamaServer.slot_takes_lora; raises NotKept when it fails or
        the server has no such request (a state loaded without it is never reused)."""
        takes = getattr(server, "slot_takes_lora", None)
        if not callable(takes):
            raise NotKept("this server cannot mark its slot with the LoRA add-on before a load")
        try:
            takes(RESTORE_SECONDS)
        except Exception as e:
            raise NotKept(f"the slot could not be marked with the LoRA add-on before the load "
                          f"({_reason(e)})") from None

    def _write_record(self, record: dict, cancelled: Callable[[], bool] | None = None) -> None:
        """The side record, written whole (a temporary file, then replaced)."""
        tmp = self.record.with_name(RECORD_FILE + ".tmp")
        tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
        _check_cancelled(cancelled)
        os.replace(tmp, self.record)

    def _erase(self, server: Any) -> bool:
        try:
            if server.running():
                answer = server.slot("erase", ERASE_SECONDS)
                slot, erased = answer.get("id_slot"), answer.get("n_erased")
                if (
                    "error" not in answer
                    and type(slot) is int
                    and slot == 0
                    and type(erased) is int
                    and erased >= 0
                ):
                    return True
                raise NotKept("the server did not confirm erasing slot 0")
        except Exception as e:
            self.log(f"the model server's slot could not be erased: {_reason(e)}")
        return False

    def _present(self) -> bool:
        return self.file.exists() or self.record.exists()

    def _delete_both(self) -> None:
        self._unlink(self.record)
        self._unlink(self.record.with_name(RECORD_FILE + ".tmp"))
        self._unlink(self.file)

    @staticmethod
    def _unlink(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
