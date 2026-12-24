"""One request of the Messages form (cloud_messages.py), answered by the user's own Claude Code in
place of the provider's address. For the client (claude_code.py) this is only another way to send:
the reply comes back as the same stream, a refusal as an answer with an error in it.

The program is started as it was installed, signed in by the user inside it. Its login is never
read, asked for or passed on, and what it says of itself to the provider is left as it is. It is
told by its own switches to leave out what it would add (_SWITCHES, _arguments). What it adds all
the same is measured for each version before a run uses it (claude_code_check.py).

Its loop over the calls of tools is kept in the harness's hands like this:

- Our tools are offered to it over MCP, inside its own input and output, so there is no port and no
  second program. When a reply calls some, the program asks for the first one, and its question
  stays open until the harness has carried all of them out and sends its next request. Then each
  question gets the result that the harness recorded, and the program asks the model again.
- In every other case, for results with a picture, and whenever a request does not go on exactly
  where the last one ended, the program is ended and started again with the conversation in a file
  (claude_code_session.py).
- A reply after which it would go on by itself, with words of its own, ends it at once: one that
  reached its longest length, was declined, or calls something that is not there.
- It tries nothing again, shortens nothing and takes no other model.

A stop ends the program with all it started. It never outlives the harness (shell.start_tied)."""

import hashlib
import json
import os
import queue
import secrets
import shutil
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

import httpx

from vm.private import PrivateError, private_folder

from . import claude_code_session
from .local_client import _whole
from .world.shell import _end, start_tied

SERVER = "own"
START_SECONDS = 30.0
END_SECONDS = 5.0
WRITES_SECONDS = 0.15
_GOES_ON = ("tool_use", "end_turn", "stop_sequence")
_LONGEST_RESULT = 500_000


_ITS_OWN = ("CLAUDE", "ANTHROPIC", "MCP_", "MAX_MCP_", "MAX_THINKING_", "DISABLE_", "ENABLE_")
_ITS_FOLDER = "CLAUDE_CONFIG_DIR"
QUIET = "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"
_SWITCHES = {
    **dict.fromkeys(
        (

            *("CLAUDE_CODE_DISABLE_CLAUDE_MDS", "CLAUDE_CODE_DISABLE_AUTO_MEMORY"),
            *("CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS", "CLAUDE_CODE_DISABLE_ATTACHMENTS"),
            "CLAUDE_AGENT_SDK_MCP_NO_PREFIX",

            *("DISABLE_COMPACT", "DISABLE_AUTO_COMPACT", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"),
            *("CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK", "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK"),
            "CLAUDE_CODE_DISABLE_NONSTREAMING_FALLBACK",
            "CLAUDE_CODE_DISABLE_REPLAYED_THINKING_PROBE",
            QUIET,

            "CLAUDE_CODE_RESUME_INTERRUPTED_TURN",
        ),
        "1",
    ),
    "CLAUDE_CODE_MAX_RETRIES": "0",
    "ENABLE_TOOL_SEARCH": "false",
    "CLAUDE_CODE_PROMPT_CACHE_TTL": "1h",
    "MCP_TOOL_TIMEOUT": "2147483647",
    "MAX_MCP_OUTPUT_TOKENS": "1000000",
    "CLAUDE_CODE_MAX_MCP_DESCRIPTION_LENGTH": "1000000",
}


class NotFound(Exception):
    """There is no Claude Code on this PC, or it cannot be started. The words are for the owner."""


def _of_the_desktop_app(local: Path) -> list[Path]:
    """The copies that the desktop application of Claude keeps for itself, the newest first. Their
    place changes with each update of it, so it is looked for anew each time."""

    def version(path: Path) -> tuple:
        numbers = tuple(int(n) for n in path.parts[-3].split(".") if n.isdecimal())
        return numbers, path.stat().st_mtime

    with suppress(OSError):
        found = local.glob("Claude-Data/*/claude-code/*/*/claude.exe")
        whole = [path for path in found if path.with_name(".verified").is_file()]
        return sorted(whole, key=version)[::-1]
    return []


def find(named: str = "") -> Path:
    """The one the user named, else the one of Claude Code's own installer, of WinGet, of npm, on
    the path (which a program that was already open has as it was before), or of the desktop
    application of Claude. NotFound."""
    home = Path.home()
    npm = Path(os.environ.get("APPDATA", home)) / "npm/node_modules/@anthropic-ai/claude-code"
    on_path = shutil.which("claude.exe" if os.name == "nt" else "claude")
    local = Path(os.environ.get("LOCALAPPDATA", home))
    places = [home / ".local/bin/claude.exe", local / "Microsoft/WinGet/Links/claude.exe"]
    places += [npm / "bin/claude.exe", *([on_path] * bool(on_path)), *_of_the_desktop_app(local)]
    for path in [named] if named else places:
        if Path(path).name.lower() in ("claude.exe", "claude") and Path(path).is_file():
            return Path(path)
    where = f" at {named}" if named else " on this PC"
    raise NotFound(f"Claude Code was not found{where}. Install it, or say where it is.")


def find_for_a_run(named: str) -> Path:
    """The one the user named when the model was added. When it is not there any more (some places
    have a version in their name), the one that is found without."""
    try:
        return find(named)
    except NotFound:
        if not named:
            raise
        return find()


def environment() -> dict:
    """This PC's, without what would change how the program works (_ITS_OWN)."""
    return {
        name: value
        for name, value in os.environ.items()
        if name.upper() == _ITS_FOLDER or not name.upper().startswith(_ITS_OWN)
    }


def place_of_its_own() -> Path:
    """A folder that says nothing of the user, because the program tells the model where it works.
    Only this user can change it. The program works in "desk" in it, which stays empty."""
    base = Path(os.environ.get("ProgramData") or Path.home().anchor)
    for name in ("work", *(f"work-{n}" for n in range(2, 10))):
        with suppress(PrivateError):
            folder = private_folder(base / name)
            (folder / "desk").mkdir(exist_ok=True)
            return folder
    raise NotFound(f"No folder could be made in {base} for Claude Code to work in.")


def _name_of(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _unmarked(messages: list[dict]) -> list[dict]:
    """Without the marks for the provider's cache: the program sets its own."""
    return [
        message
        | {"content": [{k: v for k, v in b.items() if k != "cache_control"} for b in blocks]}
        for message in messages
        if (blocks := message["content"])
    ]





class _Process:
    """It answers the program's questions and hands on what the model says, piece by piece: each
    event of the provider's own stream, then `None`. `failed` then has its last word, if any."""

    def __init__(self, argv: list[str], env: dict, folder: Path, tools: list[dict]):
        self.tools, self.names = tools, {tool["name"] for tool in tools}
        self.events: queue.Queue = queue.Queue()
        self.calls: dict[str, dict] = {}
        self.failed: dict | None = None
        self.limit: dict = {}
        self.about: dict = {}
        self.told = threading.Event()
        self.goes_on = False
        self.said_all = False
        self._asked: dict[str, tuple] = {}
        self._results: dict[str, dict] = {}
        self._turn = threading.RLock()
        self._ended = False
        self._over = False
        self._at: dict[int, str] = {}
        self._stop = None
        pipes = dict.fromkeys(("stdin", "stdout"), subprocess.PIPE)
        self._p = start_tied(
            argv,
            env=env,
            cwd=folder,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **pipes,
        )
        threading.Thread(target=self._listen, name="claude-code", daemon=True).start()
        self._send({"type": "control_request", "request_id": "first"}, subtype="initialize")

    def _send(self, message: dict, **request) -> None:
        line = json.dumps(message | ({"request": request} if request else {})) + "\n"
        with self._turn, suppress(OSError, ValueError):
            self._p.stdin.write(line.encode())
            self._p.stdin.flush()

    def end(self) -> None:
        """At once, with everything it started."""
        self._over = True
        with self._turn:
            if self._ended:
                return
            self._ended = True
        _end(self._p)

    def wait(self, seconds: float) -> None:
        with suppress(subprocess.TimeoutExpired):
            self._p.wait(seconds)

    @property
    def alive(self) -> bool:
        return not self._ended and self._p.poll() is None



    def _listen(self) -> None:
        try:
            for line in self._p.stdout:
                with suppress(ValueError, RecursionError, KeyError, TypeError, AttributeError):
                    self._heard(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.told.set()
            self.events.put(None)

    def _heard(self, said: dict) -> None:
        kind = said["type"]
        if kind == "control_request":
            self._question(said["request_id"], said["request"])
        elif kind == "control_response":
            self.about = said["response"].get("response") or {}
            self.told.set()
        elif kind == "stream_event" and not said.get("parent_tool_use_id"):
            self._event(said["event"])
        elif kind == "rate_limit_event":
            self.limit = said["rate_limit_info"]
        elif kind == "assistant" and said.get("error"):
            self.failed = {"error": said["error"]}
        elif kind == "result" and not self._over:
            more = {"status": said.get("api_error_status"), "reason": said.get("terminal_reason")}
            self.failed = {"error": "unknown"} | (self.failed or {}) | more
            self.events.put(None)

    def _event(self, event: dict) -> None:
        if self._over:
            return
        kind, at = event["type"], event.get("index")
        if kind == "message_start":
            self.calls, self._at, self._stop = {}, {}, None
        elif kind == "content_block_start" and event["content_block"]["type"] == "tool_use":
            block = event["content_block"]
            self._at[at] = block["id"]
            self.calls[block["id"]] = {"name": block["name"], "arguments": ""}
        elif kind == "content_block_delta" and event["delta"]["type"] == "input_json_delta":
            self.calls[self._at[at]]["arguments"] += event["delta"]["partial_json"]
        elif kind == "message_delta":
            self._stop = event["delta"].get("stop_reason") or self._stop
            if self._by_itself():
                self._over = True
                self.end()
                for last in (event, {"type": "message_stop"}):
                    self.events.put(last)
                return
        elif kind == "message_stop" and self._stop:
            self._over, self.goes_on = True, bool(self.calls)
            if not self.calls:
                self.said_all = True
                with suppress(OSError, ValueError):
                    self._p.stdin.close()
        self.events.put(event)

    def _by_itself(self) -> bool:
        """Whether it would now ask the model again without the harness, with words of its own."""
        if self._stop not in _GOES_ON or bool(self.calls) != (self._stop == "tool_use"):
            return True
        for call in self.calls.values():
            written = {**call, "arguments": call["arguments"] or "{}"}
            if call["name"] not in self.names or not _whole(written):
                return True
        return False



    def _question(self, key: str, request: dict) -> None:
        message = request.get("message") or {}
        method = message.get("method")
        if request["subtype"] != "mcp_message":
            self._respond(key, error="This is not answered here")
        elif method == "tools/call":
            call = message["params"]["_meta"]["claudecode/toolUseId"]
            with self._turn:
                self._asked[call] = (key, message["id"])
                self._answer(call)
        else:
            first = {
                "protocolVersion": (message.get("params") or {}).get("protocolVersion"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER, "version": "1"},
            }
            result = {"initialize": first, "tools/list": {"tools": self.tools}}.get(method, {})
            self._result(key, message.get("id", 0), result)

    def _respond(self, key: str, response: dict | None = None, error: str = "") -> None:
        said = {"error": error} if error else {"response": response}
        said |= {"subtype": "error" if error else "success", "request_id": key}
        self._send({"type": "control_response", "response": said})

    def _result(self, key: str, number: int, result: dict) -> None:
        said = {"jsonrpc": "2.0", "id": number, "result": result}
        self._respond(key, {"mcp_response": said})

    def _answer(self, call: str) -> None:
        if call in self._asked and call in self._results:
            self._result(*self._asked.pop(call), self._results.pop(call))

    def give(self, results: dict[str, dict]) -> None:
        """The results of all calls of the last reply. The model's next reply follows."""
        with self._turn:
            self._over, self.goes_on, self.failed = False, False, None
            self._results |= results
            for call in results:
                self._answer(call)





def _tool(tool: dict) -> dict:
    return {
        "name": tool["name"],
        "description": tool["description"],
        "inputSchema": tool["input_schema"],
        "_meta": {"anthropic/maxResultSizeChars": _LONGEST_RESULT},
    }


def _results(turn: list[dict]) -> dict[str, dict] | None:
    """What each call gave back, as MCP has it, and what else the turn says behind the last one.
    None where the program would put words of its own beside it: for a result without a word, and
    for a picture, which it keeps in a file of the user's folder whose name it tells the model."""
    found: dict[str, dict] = {}
    last: list[dict] = []
    for block in turn:
        if block["type"] == "tool_result":
            inside = block.get("content") or []
            parts = [{"type": "text", "text": inside}] if isinstance(inside, str) else inside
            last = []
            found[block["tool_use_id"]] = {"content": last, "isError": block.get("is_error", False)}
        else:
            parts = [block]
        if not found or any(part["type"] != "text" for part in parts):
            return None
        last += ({"type": "text", "text": part["text"]} for part in parts)
    said = ("".join(one["text"] for one in result["content"]) for result in found.values())
    return found if all(words.strip() for words in said) else None


class _Reply(httpx.SyncByteStream):
    def __init__(self, way: "ClaudeCode", process: _Process, first: dict):
        self._way, self._process, self._first, self._whole = way, process, first, False

    def __iter__(self):
        event = self._first
        while event is not None:
            self._whole = event["type"] == "message_stop"
            yield b"data: " + json.dumps(event).encode() + b"\n\n"
            if self._whole:
                return
            event = self._process.events.get()
        raise httpx.ReadError("Claude Code ended the reply before its end")

    def close(self) -> None:
        if not self._whole:
            self._process.end()


class ClaudeCode(httpx.BaseTransport):
    """`home`: the run's data folder. `named`: where the user says that the program is. `extra`:
    more of its environment, for the checks. `sent`: called when the first word leaves this PC."""

    def __init__(self, home: Path, named: str = "", extra: dict | None = None, sent=lambda: None):
        self.home, self.named, self.extra, self.sent = home, named, extra or {}, sent
        self._process: _Process | None = None
        self._frame, self._longest, self._shown = "", 0, ""
        self._cut = False
        self.said = ""
        self._pictures = f"tmp-{secrets.token_hex(4)}"
        self._place: Path | None = None



    def _environment(self, body: dict | None, folder: Path) -> dict:

        env = environment() | _SWITCHES | {"CLAUDE_CODE_TMPDIR": str(folder / self._pictures)}
        if body:
            env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(body["max_tokens"])
            if "tool_choice" in body:
                choice = {"tool_choice": body["tool_choice"]}
                env["CLAUDE_CODE_EXTRA_BODY"] = json.dumps(choice)
        return env | self.extra

    def _arguments(self, more: list[str]) -> list[str]:
        ours = {"mcpServers": {SERVER: {"type": "sdk", "name": SERVER}}}
        return [
            *(str(find_for_a_run(self.named)), "-p", "--verbose", "--include-partial-messages"),
            *("--input-format", "stream-json", "--output-format", "stream-json"),
            *("--tools", "", "--strict-mcp-config", "--mcp-config", json.dumps(ours)),
            *("--allowedTools", f"mcp__{SERVER}", "--permission-mode", "default"),
            *("--setting-sources", "", "--disable-slash-commands", *more),
        ]

    def _launch(self, more: list[str], tools: list[dict], body: dict | None = None) -> _Process:
        self._let_go()
        folder = self._place = place_of_its_own()
        argv, env = self._arguments(more), self._environment(body, folder)
        if body is not None:
            self.sent()
        try:
            self._process = _Process(argv, env, folder / "desk", tools)
        except OSError as error:
            raise NotFound(f"Claude Code could not be started ({type(error).__name__}).") from None
        if self._cut:
            self._process.end()
        return self._process

    def _begin(self, body: dict, messages: list[dict]) -> _Process:
        """With the whole conversation in its file."""
        self._let_go()
        frame = _name_of([body.get("system"), body.get("tools"), body["model"]])[:16]
        path = claude_code_session.prepare(self.home, frame, messages, body["model"])
        system = "\n\n".join(block["text"] for block in body.get("system", []))
        words = path.with_name("system.txt")
        words.write_bytes(system.encode())
        more = ["--model", body["model"], "--system-prompt-file", str(words)]
        more += ["--resume", str(path)]
        if "thinking" in body:
            more += ["--thinking-display", body["thinking"]["display"]]
        if effort := body.get("output_config", {}).get("effort"):
            more += ["--effort", effort]
        return self._launch(more, [_tool(tool) for tool in body.get("tools", [])], body)

    def _let_go(self) -> None:
        """After a whole reply it first gets the time to write its file."""
        process, self._process = self._process, None
        if process is None:
            return
        if process.alive and process.goes_on:
            time.sleep(WRITES_SECONDS)
        elif process.alive and process.said_all:
            process.wait(END_SECONDS)
        process.end()



    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._cut = False
        if request.method == "GET":
            return self._models()
        body = json.loads(request.content)
        messages = _unmarked(body["messages"])
        rest = {k: v for k, v in body.items() if k not in ("messages", "max_tokens")}
        rest |= {"system": [block["text"] for block in body.get("system", [])]}
        rest |= {"tools": [_tool(tool) for tool in body.get("tools", [])]}
        frame, given = _name_of(rest), self._given(messages)
        same = frame == self._frame and body["max_tokens"] >= self._longest
        process = self._process
        if same and given and process.alive:
            self.sent()
            process.give(given)
        else:
            process = self._begin(body, messages)
            self._frame, self._longest = frame, body["max_tokens"]
        self._shown = _name_of(messages)
        return self._answered(process, request.extensions.get("timeout", {}).get("read"))

    def _given(self, messages: list[dict]) -> dict | None:
        """The results for the program that waits for them, None where this request is not simply
        what follows its last reply."""
        process = self._process
        if process is None or not process.goes_on or len(messages) < 3:
            return None
        *before, reply, turn = messages
        calls = [b["id"] for b in reply["content"] if b["type"] == "tool_use"]
        if _name_of(before) != self._shown or calls != list(process.calls):
            return None
        found = _results(turn["content"])
        return found if found is not None and list(found) == calls else None

    def _answered(self, process: _Process, seconds: float | None) -> httpx.Response:
        """As soon as the reply begins, or the program has said why there is none."""
        try:
            first = process.events.get(timeout=seconds)
        except queue.Empty:
            process.end()
            raise httpx.ReadTimeout("Claude Code did not begin a reply") from None
        if first is not None:
            return httpx.Response(200, stream=_Reply(self, process, first))
        self._let_go()
        if self._cut or process.failed is None:
            raise httpx.ReadError("Claude Code ended without a reply")
        told = process.failed | {"limit": process.limit}
        return httpx.Response(told.get("status") or 500, json=told)

    def cut(self) -> None:
        """From any thread: the reply, or the program that waits, ends now."""
        self._cut = True
        if (process := self._process) is not None:
            process.end()

    def close(self) -> None:
        self._let_go()
        if self._place is not None:
            shutil.rmtree(self._place / self._pictures, ignore_errors=True)



    def about(self) -> dict:
        process = self._launch(["--no-session-persistence"], [])
        process.told.wait(START_SECONDS)
        about = process.about
        self._let_go()
        if not about:
            raise NotFound("Claude Code was started but did not answer.")
        return about

    def _models(self) -> httpx.Response:
        """Those that the program offers, as the provider's own list names them."""
        about, rows = self.about(), {}
        account = about.get("account") or {}
        if account.get("tokenSource") == "none" and not account.get("apiKeySource"):
            return httpx.Response(401, json={"error": "authentication_failed"})
        by_key = account.get("apiKeySource")
        how = "signed in with a key, so replies are paid by the token" if by_key else "signed in"
        self.said = f"Version {about.get('claude_code_version', 'not known')}, {how}"
        for one in about.get("models", []):
            thinks = one.get("supportsAdaptiveThinking")
            can = {"image_input": {"supported": True}}
            can |= {"thinking": {"types": {"adaptive": {"supported": thinks}}}}
            key = one.get("resolvedModel") or one["value"]
            row = {"id": key, "display_name": one.get("displayName"), "capabilities": can}
            if one["value"] != "default":
                rows.setdefault(key, row)
        return httpx.Response(200, json={"data": list(rows.values())})
