"""The conversation as Claude Code finds it when it is started: its own session file, in the run's
folder,

    <data>\\claude-code\\<the prompt and the tools it was begun with>\\<session>.jsonl

`claude --resume <file>` reads it and goes on writing it there. Everything that begins with words
for the model goes in through this file and not through the program's input: a context, a message
after a reply without a call, and whatever follows a stop. What the program wrote itself stays as
it is up to the last reply that the run has kept. What came after that reply is written behind it
from the run's own record, so a reply that was cut off, or answered by the program and not by the
harness, is in nobody's context.

The program sends the last text of the file as the message to answer (CLAUDE_CODE_RESUME_
INTERRUPTED_TURN) and adds words of its own where there is none. So there always is one: where
only results came back, the words of the last result stand behind it instead of in it.

The form of the file is Claude Code's own and can change with any version. Only the few fields
below are written, and claude_code_check.py tries each version before a run uses it."""

import json
import os
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

FOLDER = "claude-code"

_AS_IT_IS = {"queueSkipSlashCommands": True, "queueSkipAttachments": True, "promptSource": "sdk"}
_THOUGHTS = ("thinking", "redacted_thinking")


def prepare(home: Path, frame: str, messages: list[dict], model: str) -> Path:
    """The file for this conversation, whose last message is the user's. `messages`: as the
    Messages form has them, pictures included. `frame`: a name for the prompt and the tools. The
    program keeps those in the file, so with others it begins a new one."""
    folder = home / FOLDER / frame
    before = max(folder.glob("*.jsonl"), key=lambda path: path.stat().st_mtime, default=None)
    kept, at = _kept(before, messages) if before else ([], 0)
    if kept:
        session, parent = before.stem, _last_id(kept)
    else:
        session, parent = str(uuid.uuid4()), None

        messages = [_without_thoughts(message) for message in messages]
        for old in (home / FOLDER).glob("*"):
            shutil.rmtree(old, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
    rows = _Rows(session, parent, model)
    for message in messages[at:-1]:
        rows.add(message["role"], message["content"])
    for content in prompted(messages[-1]["content"]):
        rows.add("user", content)
    path, new = folder / f"{session}.jsonl", folder / f"{session}.new"
    new.write_bytes(b"".join([*kept, *rows.lines]))
    os.replace(new, path)
    return path


class _Rows:
    def __init__(self, session: str, parent: str | None, model: str):
        self.session, self.parent, self.model = session, parent, model
        self.lines: list[bytes] = []

    def add(self, role: str, content: list[dict]) -> None:
        if role == "user":
            self._row(role, [_in_parts(block) for block in content])
            return
        reply = f"msg_{uuid.uuid4().hex}"
        for block in content:
            usage = {"input_tokens": 0, "output_tokens": 0}
            more = {"id": reply, "type": "message", "model": self.model, "usage": usage}
            self._row(role, [block], **more, stop_reason=None, stop_sequence=None)

    def _row(self, role: str, content: list[dict], **more) -> None:
        key = str(uuid.uuid4())
        row = {
            "parentUuid": self.parent,
            "isSidechain": False,
            "type": role,
            "message": {"role": role, "content": content, **more},
            "uuid": key,
            "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds")[:-6] + "Z",
            "sessionId": self.session,
        }
        self.parent = key
        row |= _AS_IT_IS if role == "user" else {}
        self.lines.append(json.dumps(row).encode() + b"\n")


def _in_parts(block: dict) -> dict:
    """A result as the program writes one, so that it is the same after a new start."""
    words = block.get("content")
    if block["type"] != "tool_result" or not isinstance(words, str) or not words:
        return block
    if block.get("is_error"):
        return block
    return block | {"content": [{"type": "text", "text": words}]}


def _without_thoughts(message: dict) -> dict:
    content = [block for block in message["content"] if block["type"] not in _THOUGHTS]
    return message | {"content": content}





def prompted(content: list[dict]) -> list[list[dict]]:
    """A user's turn as one or two lines: everything else, then its last text alone. (With a
    picture in that second line the program names the file it keeps it in.)"""
    texts = [n for n, block in enumerate(content) if block["type"] == "text"]
    if texts:
        rest, text = [b for n, b in enumerate(content) if n != texts[-1]], content[texts[-1]]
        return [rest, [text]] if rest else [[text]]
    for n in range(len(content) - 1, -1, -1):
        if content[n]["type"] == "tool_result" and (taken := _taken(content[n])):
            result, text = taken
            return [[*content[:n], result, *content[n + 1 :]], [{"type": "text", "text": text}]]
    return [content]


def _taken(result: dict) -> tuple[dict, str] | None:
    """A result without its last words, and those words."""
    inside = result.get("content") or ""
    if isinstance(inside, str):
        return (result | {"content": ""}, inside) if inside else None
    texts = [n for n, part in enumerate(inside) if part["type"] == "text"]
    if not texts:
        return None
    rest = [part for n, part in enumerate(inside) if n != texts[-1]]
    return result | {"content": rest}, inside[texts[-1]]["text"]





def _reply(content: object) -> list[tuple[str, str]]:
    """What tells one reply from another: its words and the names of its calls."""
    blocks = [block for block in content if isinstance(block, dict)]
    said = [(b["type"], b.get("id") or b.get("text", "").strip()) for b in blocks]
    return [one for one in said if one[0] in ("text", "tool_use") and one[1]]


def _read(line: bytes) -> dict:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return row if isinstance(row, dict) else {}


def _kept(path: Path, messages: list[dict]) -> tuple[list[bytes], int]:
    """The lines up to the last reply that both have, when all replies before it are the same too,
    and how many messages of the run they stand for. ([], 0) for another conversation."""
    lines = path.read_bytes().splitlines(keepends=True)
    theirs: list[list] = []
    for n, row in enumerate(map(_read, lines)):
        message = row.get("message")
        if row.get("type") != "assistant" or not isinstance(message, dict):
            continue
        said = _reply(message.get("content") or [])
        if theirs and theirs[-1][0] == message.get("id"):
            theirs[-1][1] += said
            theirs[-1][2] = n
        else:
            theirs.append([message.get("id"), said, n])
    theirs = [one for one in theirs if one[1]]
    ours = [(n, _reply(m["content"])) for n, m in enumerate(messages) if m["role"] == "assistant"]
    ours = [one for one in ours if one[1]]
    same = 0
    while same < min(len(ours), len(theirs)) and ours[same][1] == theirs[same][1]:
        same += 1
    if not same:
        return [], 0
    return lines[: theirs[same - 1][2] + 1], ours[same - 1][0] + 1


def _last_id(lines: list[bytes]) -> str | None:
    return next((key for line in reversed(lines) if (key := _read(line).get("uuid"))), None)
