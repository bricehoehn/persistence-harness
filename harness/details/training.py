"""The owner's training data: what a run recorded, as files for training a LoRA of the same model
outside the harness. Read-only: one consistent snapshot of the archive, one context at a time.
Nothing here is shown to the model, and nothing is sent anywhere.

The zip holds conversations.jsonl (each context as chat messages), fixes.jsonl (each failed step
that a later step fixed, see `_Steps`) and README.txt. What cannot be read is left out and counted,
never guessed."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, BinaryIO

from .. import archive as A
from .. import wake
from ..actions import ENDED_UNSEEN, INTERRUPTED
from ..local_client import to_openai_messages
from ..naming import canonical
from ..stats import json_fields
from . import missing_tables, snapshot

CONVERSATIONS, FIXES, README = "conversations.jsonl", "fixes.jsonl", "README.txt"
NO_MESSAGE = "[a message was left out]"
NO_PICTURE = "[a picture was left out]"
RAN = "ran successfully"
_NEEDED = ("contexts", "items", "messages")
_ROLES = ("user", "system", "tool", "program")
_DAMAGED = (sqlite3.Error, ValueError, TypeError, LookupError, AttributeError, RecursionError)

IN_MEMORY = 8 * 1024 * 1024
LEAST_FREE = 1024 * 1024 * 1024


class Cancelled(Exception):
    """The owner, or the end of the page server, called it off."""


class NoSpace(Exception):
    """The drive would be left too full."""


@dataclass(frozen=True)
class Options:
    """`first`, `last`: a range of contexts, None for no limit. `every_model`: also replies of
    another model than the one that wrote the newest reply. `messages`: with the owner's own.
    `peer`: with the texts another AI sent, as what a tool gave back (peer_words.py)."""

    first: int | None = None
    last: int | None = None
    every_model: bool = False
    messages: bool = False
    peer: bool = False


# ---- which model answered


def _identity(stamp: dict) -> tuple:
    """What makes it the same model: its name, its file and its add-on. Another setting or a
    newer engine does not make it another one."""
    file = stamp.get("model_file")
    lora = stamp.get("lora")
    lora = (lora.get("sha256"), lora.get("scale")) if isinstance(lora, dict) else None
    return stamp.get("model"), PureWindowsPath(file).name if type(file) is str else None, lora


def _name(stamp: dict) -> str:
    name, file, lora = _identity(stamp)
    parts = [name if type(name) is str and name else "a model without a name"]
    if file and file != name:
        parts.append(f"({file})")
    if lora:
        parts.append("with an add-on")
    return " ".join(parts)


class Models:
    def __init__(self, db: sqlite3.Connection, missing: Iterable[str]):
        self.stamps: dict[int, dict] = {}
        self.now: tuple | None = None
        newest = None
        if "stamps" not in missing:
            self.stamps = {r[0]: json_fields(r[1]) for r in db.execute("SELECT id, json FROM stamps")}
        if "calls" not in missing:
            newest = db.execute(
                "SELECT stamp_id FROM calls WHERE status='settled' AND stamp_id IS NOT NULL "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if newest and self.stamps.get(newest[0]):
            self.now = _identity(self.stamps[newest[0]])
            self.now_name = _name(self.stamps[newest[0]])
        else:
            self.now_name = None

    def name(self, stamp: Any) -> str | None:
        return _name(self.stamps[stamp]) if self.stamps.get(stamp) else None

    def is_now(self, stamp: Any) -> bool:
        found = self.stamps.get(stamp)
        return bool(found) and self.now is not None and _identity(found) == self.now


def overview(db: sqlite3.Connection) -> dict[str, Any]:
    """What the page needs before anything is chosen."""
    with snapshot(db):
        missing = missing_tables(db, (*_NEEDED, "stamps", "calls"))
        if "contexts" in missing:
            return {"contexts": 0, "first": None, "last": None, "model": None, "models": [], "peer": False}
        count, first, last = db.execute("SELECT COUNT(*), MIN(no), MAX(no) FROM contexts").fetchone()
        models = Models(db, missing)
        peer = db.execute("SELECT 1 FROM items WHERE kind=? LIMIT 1", (A.PEER_IN,)).fetchone()
    names = sorted({_name(stamp) for stamp in models.stamps.values() if stamp})
    return {"contexts": count, "first": first, "last": last, "model": models.now_name, "models": names,
            "peer": peer is not None}


# ---- the owner's messages, wherever the model was shown them

_ESCAPE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|[nrtbf\"\\/])")
_WORD = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]|[^\W_\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
_ITEM = re.compile(r"\bitems? (\d+)")
_QUOTED = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_HEADING = re.compile(r"^\[message, item \d+, [^\]\n]*\]$", re.MULTILINE)
_POST = re.compile(r"\bpost\s+read\b|Post/(?:read|inbox)\b")
ROW = 8  # this many words in a row, as in a message, are taken to be from it
FEW = 3  # a message of fewer words is known only beside its item number
GAP = 3


def _words(text: str) -> list[tuple[str, int, int]]:
    plain = _ESCAPE.sub(lambda m: " " * len(m.group()), text)
    return [(m.group().lower(), m.start(), m.end()) for m in _WORD.finditer(plain)]


class OwnMessages:
    """Finds the owner's messages in what the model was shown: whole, cut, quoted on one line, or
    with a mark in front of each line. Never looks at the model's own replies."""

    MARK = NO_MESSAGE
    PREFIXES = ("| ",)

    def __init__(self, messages: Iterable[tuple[int, str]]):
        self._rows: set[int] = set()
        self._short: dict[int, set[tuple]] = defaultdict(set)
        self._beside: dict[int, set] = {}
        for item, text in messages:
            words = tuple(word for word, _, _ in _words(text))
            for at in range(len(words) - ROW + 1):
                self._rows.add(hash(words[at : at + ROW]))
            if FEW <= len(words) < ROW:
                self._short[len(words)].add(words)
            if len(words) < ROW:
                lines = {self._line(line) for line in text.splitlines() if line.strip()}
                self._beside[item] = lines | {self._line(" ".join(text.split()))}

    @staticmethod
    def _line(text: str) -> Any:
        return tuple(word for word, _, _ in _words(text)) or text.strip()

    def left_out(self, text: str) -> str:
        items = {int(n) for n in _ITEM.findall(text)} & self._beside.keys()
        if items:
            text = self._beside_item(text, set().union(*(self._beside[n] for n in items)))
        words = _words(text)
        found = [False] * len(words)
        plain = tuple(word for word, _, _ in words)
        for size, known in ((ROW, None), *self._short.items()):
            for at in range(len(plain) - size + 1):
                row = plain[at : at + size]
                if (hash(row) in self._rows) if known is None else (row in known):
                    found[at : at + size] = [True] * size
        spans: list[list[int]] = []
        for at, mine in enumerate(found):
            if mine and spans and at - spans[-1][1] <= GAP:
                spans[-1][1] = at
            elif mine:
                spans.append([at, at])
        out, done = [], 0
        for first, last in spans:
            out += [text[done : words[first][1]], self.MARK]
            done = words[last][2]
        return "".join(out) + text[done:]

    def _beside_item(self, text: str, known: set) -> str:
        out = []
        for line in text.split("\n"):
            bare = next((line.removeprefix(p) for p in self.PREFIXES if line.startswith(p)), line)
            if bare.strip() and self._line(bare) in known:
                line = line[: len(line) - len(bare)] + self.MARK
            else:
                line = _QUOTED.sub(
                    lambda m: f'"{self.MARK}"' if self._line(m.group(1)) in known else m.group(), line
                )
            out.append(line)
        return "\n".join(out)

    def of_result(self, name: str | None, given: dict | None, text: str) -> str:
        """What a tool gave back. Those that show a message are cut by their form first, as a very
        short message could not be told apart by its words."""
        tool = canonical(name) if name else None
        if tool == "read_mail" and (found := _HEADING.search(text)):
            text = f"{text[: found.end()]}\n{NO_MESSAGE}"
        elif tool == "pause":
            text = self.of_line(text)
        elif tool == "shell" and _POST.search(str((given or {}).get("command", ""))):
            head, more, _ = text.partition("\n")
            text = f"{head}\n{NO_MESSAGE}" if more else head
        return self.left_out(text)

    def of_line(self, text: str) -> str:
        """A line of the harness's own, with the messages that came with it."""
        shown, mail = wake.split_mail(text)
        return self.left_out(shown) + (f"\n\n{NO_MESSAGE}" if mail else "")


# ---- one context, as it was recorded


@dataclass
class _Call:
    item: int
    id: str
    name: str
    input: dict
    stamp: Any


@dataclass
class _Result:
    item: int
    text: str
    is_error: bool
    source: str


@dataclass
class _Context:
    """What the items of one context say. A result belongs to the call whose id it carries,
    however much later it came."""

    calls: list[_Call] = field(default_factory=list)
    results: dict[str, _Result] = field(default_factory=dict)
    by_item: dict[int, tuple[str, str]] = field(default_factory=dict)
    thoughts: list[tuple[int, str, Any]] = field(default_factory=list)
    said: dict[str, deque] = field(default_factory=lambda: defaultdict(deque))
    damaged: int = 0

    def call(self, use_id: Any) -> _Call | None:
        return next((call for call in self.calls if call.id == use_id), None)


def _context(db: sqlite3.Connection, no: int) -> _Context:
    out, known = _Context(), set()
    rows = db.execute(
        "SELECT id, kind, source, text, meta FROM items WHERE context_no=? AND kind IN (?,?,?) "
        "ORDER BY id",
        (no, A.THOUGHT, A.ACTION, A.OBSERVATION),
    )
    for item, kind, source, text, raw in rows:
        try:
            meta = json.loads(raw) if raw else {}
            if type(text) is not str or type(meta) is not dict:
                raise ValueError(item)
            if kind == A.THOUGHT:
                if source == A.SELF:
                    out.said[text].append(meta.get("stamp"))
                    if meta.get("thinking"):
                        out.thoughts.append((item, text, meta.get("stamp")))
            elif kind == A.ACTION:
                name, _, given = text.partition(" ")
                use, given = meta["tool_use_id"], json.loads(given)
                if type(given) is not dict or type(use) is not str:
                    raise ValueError(item)
                if use not in known:
                    known.add(use)
                    out.calls.append(_Call(item, use, name, given, meta.get("stamp")))
            elif type(use := meta.get("tool_use_id")) is str:
                # (one still awaited has `pending_use_id` instead: it is no result)
                out.results.setdefault(use, _Result(item, text, bool(meta.get("is_error")), source))
                out.by_item[item] = use, str(meta.get("tool") or "")
        except _DAMAGED:
            out.damaged += 1
    return out


# ---- a failed step that a later one fixed

WITHIN = 30  # calls after the failure: what comes later is not clearly about it
LONGEST = 20_000
_HEAD = re.compile(r"^\[output on your machine; (?:exit code (-?\d+)|stopped after ([\d,]+) seconds)")
_UNSURE = ("some output may be missing", "the output was still open", "time limit", "unknown")
_NOT_ITS_OWN = ("[not run", "[the harness stopped", INTERRUPTED, ENDED_UNSEEN)
_OUTAGE = "could not be reached"
_KILLED = {124: "timed out", 137: "killed"}
_WRAPPERS = {"sudo", "env", "nohup", "time", "nice", "stdbuf", "timeout", "exec", "command"}
_TRIVIAL = {"cd", "echo", "export", "set", "true", "false", "sleep", "printf", "pwd", "exit", "source", ".", ":"}
_ANSWERS = {"grep", "egrep", "fgrep", "rg", "diff", "cmp", "test", "[", "[[", "pgrep"}
_PARTED = {"git", "apt", "apt-get", "pip", "npm", "npx", "yarn", "pnpm", "docker", "podman", "systemctl"}
_PARTED |= {"cargo", "go", "uv", "conda", "kubectl", "make", "poetry", "dotnet", "gh"}
_CHANGES = re.compile(
    r"(?<![0-9&])>{1,2}(?!&|\s*/dev/null)|\bsed\s+(?:-\w+\s+)*-\w*i|\b(?:tee|patch|mv|cp|rm|ln|chmod|chown|mkdir|"
    r"touch|unzip|tar|wget|install|add|apply|checkout|write|truncate|kill|pkill|systemctl)\b"
    r"|\.write(?:_text|_bytes|lines)?\(|\bopen\([^()\n]*,\s*['\"][wax]"
)
_INTERPRETERS = {"python", "node", "bash", "sh", "perl", "ruby", "php", "deno", "bun", "Rscript"}
# (a command that shows an exit code itself ends with 0)
_SAYS_CODE = re.compile(r"""\becho\s+(?:-\w+\s+)?["']?([^"'\n;|&$]*)\$(?:\?|\{PIPESTATUS\[\d+\]\})""")
_HARNESS = "not saved: "
_NO_MISTAKE = ("the token count was unavailable", "the file changed before the edit", "could not be read. the file",
               "stopped answering", "could not be reached", "could not be written")
_TROUBLE = re.compile(
    r"Traceback \(most|\bError\b|\berror:|\bfatal:|\bFAILED\b|No such file|not found|[Pp]ermission denied|"
    r"[Cc]annot |Segmentation fault|panicked"
)
_MISSING = re.compile(r"no such|not (?:be )?found|cannot find|could not find|does ?n[o']t exist|unable to locate|no matching", re.I)
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(.*?)(?:\n[ \t]*\2(?=\n|$)|\Z)", re.DOTALL)
_TOKEN = re.compile(r"""&&|\|\||[;|\n&](?!>)|(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^\s;|&'"\\]|(?<=>)&|&(?=>))+""", re.DOTALL)
_BEFORE = re.compile(r"\w+=.*|-\S+|\d+[smh]?", re.DOTALL)  # what may stand before the program
_JOINS = {"&&", "||", ";", "|", "\n", "&"}


@dataclass
class _Command:
    """What a shell command runs, read roughly: enough to tell that two are about the same."""

    programs: set[tuple[str, str]] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    scripts: set[str] = field(default_factory=set)  # those it runs
    operands: list[str] = field(default_factory=list)
    last: str = ""
    masked: bool = False
    behind: bool = False
    help: bool = False


def _looks_like_a_file(word: str) -> bool:
    if "://" in word or word.startswith("/dev/") or len(word) > 300 or "\n" in word:
        return False
    return bool(re.fullmatch(r"[\w./~+@\-]*(?:/[\w.+@\-]+|\w\.[A-Za-z]\w{0,9})", word))


def _read_command(text: str) -> _Command:
    out, bodies = _Command(), []

    def body(match):
        bodies.append(match[4])
        return f" {match[3]}"

    parts: list[list[str]] = [[]]
    joins = [""]
    for token in _TOKEN.findall(_HEREDOC.sub(body, text)):
        if token in _JOINS:
            joins.append(token)
            parts.append([])
        else:
            parts[-1].append(token)
    shown = [(join, words) for join, words in zip(joins, parts, strict=True) if words]
    out.behind = text.rstrip().endswith("&") and not text.rstrip().endswith("&&")
    main = -1
    for at, (join, words) in enumerate(shown):
        while words and (words[0] in _WRAPPERS or _BEFORE.fullmatch(words[0])):
            words = words[1:]
        if not words:
            continue
        program = PurePosixPath(words[0].strip("'\"")).name or words[0]
        program = re.sub(r"^(python|pip)[\d.]+$", r"\1", program)
        out.last = program
        if program in _TRIVIAL or join == "|":
            continue
        main = at
        rest = [w.strip("'\"") for w in words[1:]]
        if program == "cat" and any(w.startswith(">") for w in rest):
            continue  # (it writes a file: what runs that file says what the command is about)
        part = ""
        if program == "python" and "-m" in rest[:3] and len(rest) > rest.index("-m") + 1:
            part = rest[rest.index("-m") + 1]
        elif program in _PARTED:
            part = next((w for w in rest if re.fullmatch(r"[a-z][\w:\-]*", w)), "")
        out.programs.add((program, part))
        if program in _INTERPRETERS and not part:
            first = next((w for w in rest if w == "-c" or not w.startswith("-") or w == "-"), "")
            if _looks_like_a_file(first):
                out.scripts.add(first)
        elif "/" in words[0] and _looks_like_a_file(words[0]) and "." in program:
            out.scripts.add(words[0])
        for word in rest:
            word = re.sub(r"^[0-9&]*[<>]+&?", "", word)
            out.help |= word in ("--help", "-h", "--version")
            if not word or word == part or word.startswith("-") or word.isdigit():
                continue
            out.operands.append(word)
            if _looks_like_a_file(word):
                out.files.add(word)
    out.operands += [text for text in bodies if text.strip()]
    # (what runs after it, or takes its output, gives the exit code in its place)
    out.masked = 0 <= main < len(shown) - 1 and any(join != "&&" for join, _ in shown[main + 1 :])
    return out


def _alike(a: str, b: str, missing: bool = False) -> bool:
    """One operand as a corrected form of the other: the same name in another folder, an edited
    script, or, only where the error said that something was `missing`, a slip in a name. Names that
    differ in their numbers alone are two things."""
    if a == b:
        return True
    if a.count("\n") >= 4 and b.count("\n") >= 4:  # (scripts, by their lines)
        if SequenceMatcher(None, a.splitlines(), b.splitlines(), autojunk=False).ratio() >= 0.6:
            return True
    if missing:
        a, b = a.casefold(), b.casefold()
    least = 0.6
    if min(len(a), len(b)) <= 40 or (_looks_like_a_file(a) and _looks_like_a_file(b)):
        if _looks_like_a_file(a) and _looks_like_a_file(b):
            a, b = PurePosixPath(a).name, PurePosixPath(b).name
            if a == b:
                return True
        if not missing or re.sub(r"\d", "", a) == re.sub(r"\d", "", b):
            return False
        least = 0.75
    match = SequenceMatcher(None, a[:1500], b[:1500])
    return match.real_quick_ratio() >= least and match.quick_ratio() >= least and match.ratio() >= least


def _why_failed(call: _Call, result: _Result) -> str | None:
    """Why this step counts as failed, or None. What the harness or an outage caused is no
    mistake of the model's, and a search that found nothing is an answer."""
    text = result.text
    if text.startswith(_NOT_ITS_OWN) or (result.is_error and _OUTAGE in text):
        return None
    if text.startswith(_HARNESS) and any(words in text for words in _NO_MISTAKE):
        return None
    if canonical(call.name) == "shell" and result.source == A.MACHINE and (head := _HEAD.match(text)):
        if head[2]:
            return f"stopped after {head[2]} seconds"
        code = int(head[1])
        if code == 0:
            if result.is_error:
                return "error"
            code = _shown_code(call, text)
            programs = {name for name, _ in _read_command(_command_of(call)).programs}
            if code == 0 or (code == 1 and programs & _ANSWERS):
                return None
            return f"exit code {code}" + (f" ({_KILLED[code]})" if code in _KILLED else "")
        if code == 1 and _read_command(str(call.input.get("command", ""))).last in _ANSWERS:
            return None
        return f"exit code {code}" + (f" ({_KILLED[code]})" if code in _KILLED else "")
    return "error" if result.is_error else None


def _shown_code(call: _Call, text: str) -> int:
    """The exit code other than 0 that the command wrote into its own output, or 0."""
    for before in _SAYS_CODE.findall(_command_of(call)):
        for code in re.findall(rf"(?:^|(?<=\n)|(?<=\s)){re.escape(before)}(\d{{1,3}})\b" if before else r"(?m)^(\d{1,3})$", text):
            if int(code):
                return int(code)
    return 0


def _ran(call: _Call, result: _Result) -> bool:
    """Whether it clearly ran to its end. That its answer was right is not known."""
    if result.is_error:
        return False
    if canonical(call.name) in ("notes_add", "notes_replace"):
        return result.text.startswith("saved: ")
    head = result.text.partition("\n")[0]
    found = _HEAD.match(head) if result.source == A.MACHINE else None
    if not found or found[1] != "0" or any(words in head for words in _UNSURE):
        return False
    if _shown_code(call, result.text):
        return False
    command = _read_command(_command_of(call))
    return not command.behind and not (command.masked and _TROUBLE.search(result.text))


def _same_work(failed: _Call, error: str, later: _Call, between: list[tuple[_Call, bool]]) -> bool:
    """Whether the later call clearly works on the same file or command. Not sure is no."""
    tool = canonical(failed.name)
    if tool != canonical(later.name):
        return False
    if failed.input == later.input:
        # The same call again: only what was changed in between can have fixed it.
        return tool == "shell" and any(ran and _changes(c) for c, ran in between)
    if tool in ("notes_add", "notes_replace"):
        # (each works on the one notes file: the same passage, or the same words for it)
        return any(
            type(old) is str and type(new := later.input.get(field)) is str and old and _alike(old, new, True)
            for field, old in failed.input.items()
        )
    if tool != "shell":
        return False
    a, b = (_read_command(_command_of(c)) for c in (failed, later))
    if b.help and not a.help:
        return False
    if any(_same_script(x, y) for x in a.scripts for y in b.scripts):
        return True
    if not a.programs or not a.programs <= b.programs:
        return False
    # (two scripts that read the same file are not the same work)
    if a.files & b.files and not a.programs & {(name, "") for name in _INTERPRETERS}:
        return True
    missing = bool(_MISSING.search(error))
    return all(any(_alike(x, y, missing) for y in b.operands) for x in a.operands) and all(
        any(_alike(x, y, missing) for x in a.operands) for y in b.operands
    )


def _command_of(call: _Call) -> str:
    return str(call.input.get("command", ""))


def _changes(call: _Call) -> bool:
    return canonical(call.name) == "shell" and bool(_CHANGES.search(_command_of(call)))


def _same_script(a: str, b: str) -> bool:
    """By name, unless both say where they are."""
    a, b = PurePosixPath(a), PurePosixPath(b)
    return a == b or (a.name == b.name and not (a.is_absolute() and b.is_absolute()))


def _repairs(failed: _Call, between: list[tuple[_Call, bool]]) -> list[_Call]:
    """The calls in between that changed what the failed one works on."""
    command = _read_command(_command_of(failed))
    names = {PurePosixPath(file).name for file in command.files | command.scripts}
    return [c for c, ran in between if ran and _changes(c) and any(n in _command_of(c) for n in names)]


def _fitted(text: str, most: int = LONGEST) -> str:
    if len(text) <= most:
        return text
    half = most // 2
    return f"{text[:half]}\n[{len(text) - 2 * half:,} characters left out here]\n{text[-half:]}"


def _shown_call(call: _Call) -> dict:
    return {"name": call.name, "arguments": call.input}


# ---- the whole


class _Export:
    def __init__(self, db: sqlite3.Connection, options: Options, missing: list[str]):
        self.db, self.options = db, options
        self.models = Models(db, missing)
        self.own = None
        if not options.messages:
            self.own = OwnMessages(
                (row[0], row[1])
                for row in db.execute("SELECT id, text FROM items WHERE kind=?", (A.MAIL_IN,))
                if type(row[1]) is str
            )
        from . import peer_words

        self.theirs = peer_words.of(db)
        if self.theirs and not options.peer:
            self.own = peer_words.Both(*filter(None, (self.own, self.theirs)))
        self.counts = dict.fromkeys(("contexts", "replies", "calls", "fixes"), 0)
        self.left_out = dict.fromkeys(("other_model", "unknown_model", "damaged", "other_ai"), 0)
        self.answered: set[str] = set()

    def keeps(self, stamp: Any) -> bool:
        return self.options.every_model or self.models.is_now(stamp)

    def numbers(self) -> list[int]:
        first, last = self.options.first, self.options.last
        rows = self.db.execute(
            "SELECT no FROM (SELECT no FROM contexts UNION SELECT context_no FROM messages) "
            "WHERE (? IS NULL OR no >= ?) AND (? IS NULL OR no <= ?) ORDER BY no",
            (first, first, last, last),
        )
        return [row[0] for row in rows if type(row[0]) is int]

    def one(self, no: int) -> tuple[dict | None, list[dict]]:
        """A context as chat messages, or None without a reply to give, and its fixes."""
        found = _context(self.db, no)
        self.left_out["damaged"] += found.damaged
        conversation = self._conversation(no, found)
        fixes = list(self._fixes(no, found))
        self.counts["fixes"] += len(fixes)
        return conversation, fixes

    # -- conversations

    def _conversation(self, no: int, found: _Context) -> dict | None:
        kept: list[dict] = []
        uses: dict[str, tuple[str, dict]] = {}
        replies = calls = 0
        role = None
        for spoke, raw in self.db.execute(
            "SELECT role, content FROM messages WHERE context_no=? ORDER BY seq", (no,)
        ):
            blocks = self._blocks(raw)
            if spoke == "assistant":
                if not (blocks := [b for b in blocks if b["type"] != "tool_result"]):
                    continue
                stamp = self._stamp(blocks, found)
                if not self.keeps(stamp):
                    known = self.models.name(stamp) is not None
                    self.left_out["other_model" if known else "unknown_model"] += 1
                    continue
                if self.theirs:
                    whole = len(blocks)
                    blocks = [b for b in blocks if not self.theirs.repeated_in(b)]
                    self.left_out["other_ai"] += whole - len(blocks)
                    if not blocks:
                        continue
                if name := self.models.name(stamp):
                    self.answered.add(name)
                settings = self.models.stamps.get(stamp, {}).get("settings")
                given = settings.get("line_role") if isinstance(settings, dict) else None
                role = role or (given if given in _ROLES else None)
                made = {b["id"]: (b["name"], b["input"]) for b in blocks if b["type"] == "tool_use"}
                uses |= made
                replies += 1
                calls += len(made)
            elif spoke == "user":
                blocks = self._shown(blocks, uses, found, no)
            else:
                self.left_out["damaged"] += 1
                continue
            if blocks:
                kept.append({"role": spoke, "content": blocks})
        if not replies:
            return None
        system = self._system(no)
        out = to_openai_messages(system, kept, line_role=role or "user")
        self.counts["contexts"] += 1
        self.counts["replies"] += replies
        self.counts["calls"] += calls
        return {"messages": out if system else out[1:]}

    def _system(self, no: int) -> list[dict]:
        row = self.db.execute("SELECT system_json FROM contexts WHERE no=?", (no,)).fetchone()
        if row is None or row[0] is None:
            return []
        texts = [b["text"] for b in self._blocks(row[0]) if b["type"] == "text"]
        return [{"type": "text", "text": self.own.left_out(t) if self.own else t} for t in texts]

    def _blocks(self, raw: Any) -> list[dict]:
        """The blocks of a row that have their form. The others are left out and counted."""
        try:
            blocks = json.loads(raw)
            if type(blocks) is not list:
                raise ValueError
        except _DAMAGED:
            self.left_out["damaged"] += 1
            return []
        good = [b for b in blocks if _whole(b)]
        self.left_out["damaged"] += len(blocks) - len(good)
        return good

    def _stamp(self, blocks: list[dict], found: _Context) -> Any:
        """The setup that wrote this reply, as the archive items of its parts name it."""
        stamps = []
        for b in blocks:
            if b["type"] == "tool_use":
                call = found.call(b["id"])
                stamps.append(call.stamp if call else None)
            elif b["type"] in ("text", "thinking") and found.said.get(b[b["type"]]):
                stamps.append(found.said[b[b["type"]]].popleft())
        return next((stamp for stamp in stamps if stamp is not None), None)

    def _shown(self, blocks: list[dict], uses: dict, found: _Context, no: int) -> list[dict]:
        """What the model was shown, without the results of calls that are not given."""
        out: list[dict] = []
        for n, b in enumerate(blocks):
            if b["type"] == "tool_result":
                if (use := uses.get(b["tool_use_id"])) is None:
                    continue
                if self.own:
                    b = {**b, "content": self.own.of_result(*use, b["content"])}
            elif b["type"] == "image":
                of_mail = n and str(blocks[n - 1].get("text", "")).startswith("[picture ")
                if self.own and of_mail and "message" in blocks[n - 1]["text"]:
                    out.pop()
                    b = {"type": "text", "text": NO_MESSAGE}
                else:
                    b = {"type": "text", "text": NO_PICTURE}
            elif b["type"] == "text" and b.get("delayed"):
                if (b := self._delayed(b, uses, found, no)) is None:
                    continue
            elif b["type"] == "text":
                if self.own:
                    b = {**b, "text": self.own.of_line(b["text"])}
            else:
                continue
            out.append(b)
        return out

    def _delayed(self, block: dict, uses: dict, found: _Context, no: int) -> dict | None:
        """A result that came after its reply: it goes with the call that began it."""
        named = re.match(r"\[call [\d,]+, (?:result|error) in item (\d+)", block["text"])
        use, tool = found.by_item.get(int(named[1]), (None, "")) if named else (None, "")
        name, given = uses.get(use) or (tool, None)
        if use not in uses and not self.options.every_model:
            began = found.call(use)
            if not self.keeps(began.stamp if began else self._began_before(use, no)):
                return None
        if self.own:
            return {**block, "text": self.own.of_result(name, given, block["text"])}
        return block

    def _began_before(self, use: str | None, no: int) -> Any:
        """The setup of a call made in one of the contexts just before."""
        if use is None:
            return None
        row = self.db.execute(
            "SELECT json_extract(meta, '$.stamp') FROM items WHERE context_no BETWEEN ? AND ? AND "
            "kind=? AND json_valid(meta) AND json_extract(meta, '$.tool_use_id')=?",
            (no - 3, no - 1, A.ACTION, use),
        ).fetchone()
        return row[0] if row else None

    # -- fixes

    def _fixes(self, no: int, found: _Context) -> Iterator[dict]:
        ran = {
            call.id: _ran(call, found.results[call.id])
            for call in found.calls
            if call.id in found.results
        }
        for n, failed in enumerate(found.calls):
            result = found.results.get(failed.id)
            if result is None or not self.keeps(failed.stamp):
                continue
            if (why := _why_failed(failed, result)) is None:
                continue
            # (only calls made once the model had been shown the failure)
            after = [call for call in found.calls[n + 1 :] if call.item > result.item][:WITHIN]
            between: list[tuple[_Call, bool]] = []
            for later in after:
                works = ran.get(later.id, False)
                if works and self.keeps(later.stamp) and _same_work(failed, result.text, later, between):
                    fix = self._fix(no, why, (failed, result), later, found, between)
                    if not (self.theirs and self.theirs.repeated_in_fix(fix)):
                        yield fix
                    break
                if works and later.input == failed.input:
                    break  # (it went well again by itself: nothing later fixed it)
                # Another try that failed: it may have fixed this error and met the next one, and
                # what works in the end is the answer to that last failure.
                tried = None if works else found.results.get(later.id)
                if tried and _why_failed(later, tried) and (
                    later.input == failed.input or _same_work(failed, result.text, later, between)
                ):
                    break
                between.append((later, works))

    def _fix(self, no, why, failure, later, found, between) -> dict:
        failed, error = failure
        result = found.results[later.id]
        thinking = [
            text
            for item, text, stamp in found.thoughts
            if error.item < item < later.item and self.keeps(stamp)
        ]
        before = _repairs(failed, between)
        if failed.input == later.input:
            before = before or [c for c, _ in between]
        return {
            "context": no,
            "items": {
                "failed_call": failed.item,
                "error": error.item,
                "working_call": later.item,
                "result": result.item,
            },
            "model": self.models.name(later.stamp),
            "why_failed": why,
            "failed_call": _shown_call(failed),
            "error": self._result(failed, error),
            "thinking_between": "\n\n".join(thinking),
            **({"calls_between": [_shown_call(c) for c in before]} if before else {}),
            "working_call": _shown_call(later),
            "result": self._result(later, result),
            "outcome": RAN,
        }

    def _result(self, call: _Call, result: _Result) -> str:
        text = _fitted(result.text, 4 * LONGEST)
        if self.own:
            text = self.own.of_result(call.name, call.input, text)
        return _fitted(text)


def _whole(block: Any) -> bool:
    if type(block) is not dict:
        return False
    fields = {
        "text": {"text": str},
        "thinking": {"thinking": str},
        "tool_use": {"id": str, "name": str, "input": dict},
        "tool_result": {"tool_use_id": str, "content": str},
        "image": {},
    }.get(block.get("type"))
    return fields is not None and all(type(block.get(k)) is kind for k, kind in fields.items())


def write(
    db: sqlite3.Connection,
    out: BinaryIO,
    options: Options,
    *,
    now: float,
    step: Callable[[int, int, dict], None] = lambda _done, _of, _counts: None,
    room: Callable[[], int] = lambda: shutil.disk_usage(tempfile.gettempdir()).free,
) -> dict[str, Any]:
    """Write the zip to `out` and return its counts. `step` is told after each context, and may
    raise Cancelled. `room`: the free bytes of the drive written to."""

    def check_room() -> None:
        if room() < LEAST_FREE:
            raise NoSpace

    check_room()
    with tempfile.SpooledTemporaryFile(max_size=IN_MEMORY) as fixes, snapshot(db):
        missing = missing_tables(db, (*_NEEDED, "stamps", "calls"))
        if {*_NEEDED} & {*missing}:
            raise LookupError(missing)
        export = _Export(db, options, missing)
        numbers = export.numbers()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as made:
            with made.open(CONVERSATIONS, "w", force_zip64=True) as file:
                for done, no in enumerate(numbers, 1):
                    before = dict(export.counts)
                    try:
                        conversation, found = export.one(no)
                    except _DAMAGED:
                        export.counts = before
                        export.left_out["damaged"] += 1
                        conversation, found = None, []
                    if conversation:
                        file.write(_line(conversation))
                    for fix in found:
                        fixes.write(_line(fix))
                    if done % 10 == 0:
                        check_room()
                    step(done, len(numbers), export.counts)
            fixes.seek(0)
            with made.open(FIXES, "w", force_zip64=True) as file:
                shutil.copyfileobj(fixes, file, 1024 * 1024)
            made.writestr(README, _readme(export, now))
    return {**export.counts, "left_out": export.left_out}


def fixes(
    db: sqlite3.Connection,
    options: Options,
    *,
    step: Callable[[int, int], None] = lambda _done, _of: None,
) -> Iterator[dict]:
    """Only the fixes, as `write` gives them, from one snapshot. `step` as there."""
    with snapshot(db):
        missing = missing_tables(db, (*_NEEDED, "stamps", "calls"))
        if {*_NEEDED} & {*missing}:
            raise LookupError(missing)
        export = _Export(db, options, missing)
        numbers = export.numbers()
        for done, no in enumerate(numbers, 1):
            step(done, len(numbers))
            try:
                found = list(export._fixes(no, _context(db, no)))
            except _DAMAGED:
                continue
            yield from found


def _line(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8", "replace") + b"\n"


def _readme_peer(export: _Export) -> str:
    """Only for a run that another AI wrote to."""
    if export.theirs is None:
        return ""
    shown = "included, only as what a tool gave back" if export.options.peer else "left out"
    return (
        f"  Texts from another AI: {shown}\n"
        "  Parts of replies that repeat another AI's words, always left out: "
        f"{export.left_out['other_ai']:,}\n"
    )


def _readme(export: _Export, now: float) -> str:
    options, counts, left = export.options, export.counts, export.left_out
    contexts = "all"
    if options.first is not None or options.last is not None:
        contexts = f"{options.first or 'the first'} to {options.last or 'the last'}"
    which = "all models" if options.every_model else f"only {export.models.now_name or 'not known'}"
    mine = "included" if options.messages else "left out, also where tools or carried-over text showed them"
    return f"""Training data of one run
Private: this is the text of the run. Nothing was uploaded.

Made: {time.strftime("%Y-%m-%d %H:%M", time.localtime(now))}
Models that wrote these replies: {", ".join(sorted(export.answered)) or "none"}

Options
  Contexts: {contexts}
  Replies: {which}
  Your messages to the model: {mine}
{_readme_peer(export)}
Counts
  Contexts: {counts["contexts"]:,}
  Replies: {counts["replies"]:,}
  Tool calls: {counts["calls"]:,}
  Mistakes that were later fixed: {counts["fixes"]:,}
  Replies of another model, left out: {left["other_model"]:,}
  Replies whose model is not recorded, left out: {left["unknown_model"]:,}
  Damaged records, left out: {left["damaged"]:,}

{CONVERSATIONS}
  One context on each line: {{"messages": [...]}}, with thinking (reasoning_content), tool calls and
  results. Pictures are replaced by a short text. A context that was still open is given as far as it
  had come. These are far too long to train on directly. They are for review.

{FIXES}
  One failed step on each line that a later step of the same context fixed: the numbers of the
  context and the archive items, the failed call, its error, the thinking in between, the working
  call and its result. "calls_between" has what was changed in between, where the working call
  needed that. Of several failures in a row on the same thing only the last one is given. A result of more than {LONGEST:,} characters has its middle left out.
  A step counts as failed when its result was an error, its command ended with an exit code other than
  0 or wrote such a code into its output, or it was stopped after its time. It counts as fixed only if one of the next {WITHIN} calls clearly
  works on the same file or command. Where that was not sure, it was left out.
  "{RAN}" means only that: the program ended without an error. It does not say that the answer was right.

The model's own replies may still quote your messages.
"""
