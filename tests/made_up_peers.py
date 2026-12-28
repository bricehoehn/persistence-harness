"""Two made-up harnesses, each with its own PC folder, and the real relay between them over HTTP on
this PC. Names, runs and keys are invented. The keys are kept as they are (no protected storage)."""
import contextlib
import json
import socket
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

from harness import peer_link, peer_store
from harness.model import say, text, tool_use
from harness.peer_link import Courier, Links

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "relay"))
import relay as relay_program  # noqa: E402

ACCESS = "made-up-access-key-for-the-tests"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def folder(case):
    made = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    case.addCleanup(made.cleanup)
    return Path(made.name).resolve()


def plain_keys(case):
    """The protected storage of Windows is only there on Windows, and is not what is tested here."""
    for name in ("protect", "unprotect"):
        patch = mock.patch.object(peer_store, name, lambda raw: raw)
        patch.start()
        case.addCleanup(patch.stop)


class Server(relay_program.Server):
    """Its open connections break off when it stops, as those of a program that ends do."""

    def process_request(self, request, client_address):
        self.open = [*getattr(self, "open", []), request]
        super().process_request(request, client_address)

    def server_close(self):
        super().server_close()
        for request in getattr(self, "open", []):
            with contextlib.suppress(OSError):
                request.shutdown(socket.SHUT_RDWR)


class MadeUpRelay:
    """relay/relay.py as it is, on a free port of this PC. `stop` and `start` again: the same store."""

    def __init__(self, case, **settings):
        self.data = folder(case)
        self.settings = {"RELAY_DATA": str(self.data), "RELAY_KEY": ACCESS, **settings}
        self.clock = Clock()
        self.port = 0
        self.server = None
        self.start()
        case.addCleanup(self.stop)

    def start(self):
        self.relay = relay_program.Relay(relay_program.Settings(self.settings), clock=self.clock)
        self.server = Server(self.relay, ("127.0.0.1", self.port))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def stop(self):
        if self.server is not None:
            self.relay.close()
            self.server.shutdown()
            self.server.server_close()
            self.relay.db.close()
            self.server = None

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"


class Side:
    """One owner's PC with one run."""

    def __init__(self, case, name, transport=None):
        self.home, self.run = folder(case), folder(case) / name
        self.run.mkdir()
        self.clock = Clock()
        self.links = Links(self.home, clock=self.clock, **({"transport": transport} if transport else {}))
        self.case, self.courier, self.mark = case, None, None
        self.sent = self.calls = 0

    @contextlib.contextmanager
    def here(self):
        """This PC's folder is this side's while the block runs."""
        with mock.patch.object(peer_store, "home", lambda: self.home):
            yield

    def started(self, loop):
        """The run has an archive now, and that is the mark of its connection."""
        self.mark = peer_store.begun(loop.h.db)

    @property
    def row(self):
        rows = self.links.of_run(self.run, self.mark)
        return rows[0] if rows else None

    def work(self):
        made = self.row["id"]
        if self.courier is None or self.courier.made != made:
            self.courier = Courier(self.links, made)
            self.case.addCleanup(self.courier.close)
        return self.courier.work()

    def say(self, text, mid=""):
        """As the model's own tool does it: first whether it may, then the text."""
        self.links.send(self.row["id"], "", text, check=True)
        self.sent += 1
        return self.links.send(self.row["id"], mid or f"{self.sent:032x}", text)

    def take(self):
        """What the model would be given now, as if it were given."""
        row, _ = self.links.next_in(self.row["id"])
        if row is None:
            return None
        self.links.took(self.row["id"], [row["mid"]])
        return row["text"]

    def talk(self):
        return [(m["way"], m["seq"], m["text"], m["state"]) for m in self.links.conversation(self.row["id"])]


def connect(relay, one, two):
    """As the two owners do it: invite, accept, compare the code, approve."""
    text = one.links.invite(one.run, one.mark, relay.url, ACCESS, "Blue")
    two.links.accept(two.run, two.mark, text, "Green")
    one.work()
    assert one.row["state"] == "asked" and one.row["code"] == two.row["code"]
    one.links.approve(one.row["id"], one.row["code"])
    one.work()
    two.work()
    one.work()
    assert one.row["state"] == two.row["state"] == "open"
    return text


def pair(case, **settings):
    plain_keys(case)
    relay = MadeUpRelay(case, **settings)
    one, two = Side(case, "one"), Side(case, "two")
    connect(relay, one, two)
    return relay, one, two


__all__ = ["ACCESS", "Clock", "Loop", "MadeUpRelay", "Side", "connect", "folder", "pair", "peer_link", "plain_keys"]


class Loop:
    """The real loop of a run (harness.build) without a computer of its own, with a made-up model whose
    replies are written in the test, one after another. `side`: whose run it is."""

    def __init__(self, case, side, **settings):
        from harness import run as program
        from harness.build import build
        from harness.config import Settings
        from harness.embed import HashEmbedder
        from harness.model import ScriptedModel

        self.side, self.model = side, ScriptedModel([])
        self.slept = []
        settings = {"door": "none", "world": "", "poll_seconds": 1.0, "turnover_tokens": 1000} | settings
        if not settings["world"]:
            del settings["world"]
        self.s = Settings(data_dir=side.run / "data", world_dir=side.run / "world", **settings)
        with side.here():
            self.h = build(self.s, self.model, "", embedder=HashEmbedder(), clock=side.clock,
                           sleeper=self._sleep)
            self.h.redescribe = lambda: program.describe_life(self.h, None)
            self.h.description = self.h.redescribe()
        case.addCleanup(self.close)

    def next_context(self):
        """The model ends its context, and the next one opens."""
        before = self.h.store.get("context_no")
        self.side.calls += 1
        end = tool_use(f"call_{self.side.calls}", "end_context", text="I go on with the list.")
        self.step(say(end), say(text("A new context.")))
        assert self.h.store.get("context_no") == before + 1

    def _sleep(self, seconds):
        self.slept.append(seconds)
        self.side.clock.now += seconds

    def close(self):
        if self.h.peer is not None:
            self.h.peer.end()
        self.h.store.close()

    def step(self, *replies):
        """These replies of the model, and what the loop does with each."""
        self.model.script += replies
        with self.side.here():
            while self.model.script or self._last()[0] == "assistant":
                self.h.step()

    def _last(self):
        row = self.h.db.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT 1").fetchone()
        return tuple(row) if row else ("", "[]")

    def call(self, name, **given):
        """The model calls one tool; what it got back."""
        self.side.calls += 1
        use = f"call_{self.side.calls}"
        self.step(say(tool_use(use, name, **given)))
        (found,) = [b for b in json.loads(self._last()[1]) if b.get("tool_use_id") == use]
        return found["content"]

    def seen(self):
        """All that is in the model's view now, as it would be sent."""
        ctx = self.h.store.get("context_no")
        return "\n".join(str(r[0]) for r in self.h.db.execute(
            "SELECT content FROM messages WHERE context_no=? AND role='user' ORDER BY seq", (ctx,)))

    def items(self, kind):
        return self.h.db.execute("SELECT * FROM items WHERE kind=? ORDER BY id", (kind,)).fetchall()

    @property
    def tools(self):
        return [t["name"] for t in self.h.toolbox.definitions()]
