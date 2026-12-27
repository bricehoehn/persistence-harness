"""A made-up run for the tests: a life folder with an archive, written as the harness writes one.
Every word in it is invented. No model, machine or graphics card is needed."""
import json
import tempfile
from pathlib import Path

from harness import archive as A
from harness import wake
from harness.store import Store

NOW, OTHER = "made-up-model", "older-model"
MESSAGE = "Hello there, please look at the blue lighthouse report before the ferry leaves on Tuesday"


def output(code, text=""):
    """What the shell tool gives back."""
    return f"[output on your machine; exit code {code}{'' if text else '; no output'}]" + (f"\n{text}" if text else "")


class Run:
    def __init__(self, case, settings=""):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve() / "run"
        (self.folder / "data").mkdir(parents=True)
        (self.folder / "world").mkdir()
        (self.folder / "life.toml").write_text('lock_settings = true\ndoor = "none"\n' + settings, "utf-8")
        self.path = self.folder / "data" / "life.db"
        self.ts = 1_800_000_000.0
        self.store = Store(self.path, clock=self.clock)
        case.addCleanup(self.store.close)
        self.archive, self.db = A.Archive(self.store), self.store.db
        self.no = self.uses = self.pending = 0
        self.tools = {}

    def clock(self):
        self.ts += 1
        return self.ts

    def context(self, system="You are in a made-up test."):
        self.no += 1
        blocks = json.dumps([{"type": "text", "text": system}])
        self.db.execute("INSERT INTO contexts(no, started_ts, system_json) VALUES(?,?,?)", (self.no, self.clock(), blocks))
        self.shown("[now]\ntime: 2027-01-15 08:00 UTC\nmail: none")
        return self.no

    def row(self, role, content):
        self.db.execute(
            "INSERT INTO messages(context_no, seq, role, content) SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ? "
            "FROM messages WHERE context_no=?", (self.no, role, content if type(content) is str else json.dumps(content), self.no))

    def shown(self, text):
        self.row("user", [{"type": "text", "text": text}])

    def stamp(self, model):
        text = json.dumps({"model": model, "settings": {"line_role": "user"}})
        self.db.execute("INSERT OR IGNORE INTO stamps(ts, json) VALUES(?,?)", (self.clock(), text))
        return self.db.execute("SELECT id FROM stamps WHERE json=?", (text,)).fetchone()[0]

    def reply(self, *calls, think="", say="", model=NOW):
        """One reply. `calls`: (tool, input). Gives the ids of its calls."""
        stamp = self.stamp(model)
        self.db.execute("INSERT INTO calls(ts, day, model, context_no, status, reserved_usd, stamp_id) "
                        "VALUES(?, '2027-01-15', ?, ?, 'settled', 0, ?)", (self.clock(), model, self.no, stamp))
        blocks, ids = [], []
        if think:
            blocks.append({"type": "thinking", "thinking": think})
            self.item(A.THOUGHT, A.SELF, think, thinking=True, stamp=stamp)
        if say:
            blocks.append({"type": "text", "text": say})
            self.item(A.THOUGHT, A.SELF, say, stamp=stamp)
        for name, given in calls:
            self.uses += 1
            ids.append(use := f"call_{self.uses}")
            self.tools[use] = name
            blocks.append({"type": "tool_use", "id": use, "name": name, "input": given})
            self.item(A.ACTION, A.SELF, f"{name} {json.dumps(given)}", tool_use_id=use, tool=name, stamp=stamp)
        self.row("assistant", blocks)
        return ids

    def item(self, kind, source, text, **meta):
        return self.archive.append(kind, source, text, context_no=self.no, meta=meta)

    def results(self, *given):
        """The results of one reply: (call, text), (call, text, is_error) or (call, None) for one that is not there yet."""
        blocks = []
        for use, text, *error in given:
            error, tool = bool(error and error[0]), self.tool(use)
            if text is None:
                self.pending += 1
                text, link, source = f"[call {self.pending} pending]", "pending_use_id", A.HARNESS
            else:
                link, source = "tool_use_id", A.MACHINE if text.startswith("[output on") else A.HARNESS
            self.item(A.OBSERVATION, source, text, **{link: use}, tool=tool, is_error=error)
            blocks.append({"type": "tool_result", "tool_use_id": use, "content": text} | ({"is_error": True} if error else {}))
        self.row("user", blocks)

    def tool(self, use):
        return self.tools[use]

    def late(self, use, number, text):
        """A result that came after its reply: it joins the newest message (background.report)."""
        item = self.item(A.OBSERVATION, A.MACHINE, text, tool_use_id=use, tool=self.tool(use), is_error=False)
        row = self.db.execute("SELECT id, content FROM messages WHERE context_no=? ORDER BY seq DESC LIMIT 1", (self.no,)).fetchone()
        more = {"type": "text", "text": f"[call {number}, result in item {item}, from your machine]\n{text}", "delayed": True}
        self.db.execute("UPDATE messages SET content=? WHERE id=?", (json.dumps(json.loads(row["content"]) + [more]), row["id"]))

    def step(self, command, code, text="", **reply):
        """One shell call and its result."""
        (use,) = self.reply(("shell", {"command": command}), **reply)
        self.results((use, output(code, text)))
        return use

    def message(self, text):
        """The owner's message, shown with the time line."""
        item = self.archive.get(self.item(A.MAIL_IN, A.OWNER, text))
        self.shown(wake.now_block(self.ts, None, [item], [], [], "UTC"))
        return item.id
