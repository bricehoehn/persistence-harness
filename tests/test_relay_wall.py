"""The wall between the AI's computer and the relays of the harness's connections to other AIs (vm/relay_wall.py).

The names, relays and keys are made up. TheRealFilter starts the web filter itself as the program does, with the
machine's own Python and Windows' low integrity, and asks two real public sites through it: no virtual machine and no
model is needed, but the internet is."""
import asyncio
import contextlib
import http.client
import ipaddress
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness import peer_store
from harness.peer_transport import RelayTransport, Unreachable
from vm import egress_proxy
from vm.relay_wall import RelayWall

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
PAGE, RELAY = "example.com", "checkip.amazonaws.com"  # an ordinary page, and what takes a relay's place


def keep(folder, url, state="open"):
    """A connection to another AI through the relay `url`, as the harness keeps it."""
    with peer_store.opened(folder, make=True) as db:
        db.execute(
            "INSERT INTO connections(id, run, made, state, inviter, name, relay, room, per_hour, per_day, gap)"
            " VALUES(?, 'r', 1, ?, 1, 'n', ?, 'room', 1, 1, 60)", (f"{url} {state}", state, url))


def temporary(case):
    made = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    case.addCleanup(made.cleanup)
    return Path(made.name).resolve()


class TheWall(unittest.TestCase):
    def setUp(self):
        self.folder = temporary(self)
        self.file = self.folder / peer_store.FILE
        self.now, self.asked = 1000.0, []
        self.names = {"relay.example.com": ["93.184.216.34"]}
        self.wall = RelayWall(self.file, self.look_up, clock=lambda: self.now)

    def look_up(self, name):
        self.asked.append(name)
        if name not in self.names:
            raise OSError("no answer")
        return self.names[name]

    def keep(self, url, state="open"):
        keep(self.folder, url, state)

    def test_nobody_is_connected(self):
        self.wall.ready()
        self.assertEqual((self.wall.hosts, self.wall.problem, self.asked), (frozenset(), "", []))

    def test_a_relay_on_the_internet_is_shut_by_name_and_address_as_soon_as_it_is_known(self):
        self.wall.ready()
        self.keep("https://relay.example.com")
        self.wall.ready()
        for name in ("relay.example.com", "Relay.Example.COM", "relay.example.com."):
            self.assertTrue(self.wall.is_name(name), name)
        self.assertFalse(self.wall.is_name("example.com"))
        self.assertTrue(self.wall.is_address("93.184.216.34"))
        self.assertFalse(self.wall.is_address("93.184.216.35"))

    def test_one_given_as_a_number_and_one_whose_key_is_kept(self):
        self.keep("https://203.0.114.7:8443/relay")
        with peer_store.opened(self.folder, make=True) as db:
            db.execute("INSERT INTO relays VALUES('https://relay.example.com', x'00')")
        self.wall.ready()
        self.assertTrue(self.wall.is_address("203.0.114.7"))
        self.assertTrue(self.wall.is_name("relay.example.com"))
        self.assertEqual(self.asked, ["relay.example.com"])

    def test_it_is_open_again_after_the_end(self):
        self.keep("https://relay.example.com")
        self.wall.ready()
        with peer_store.opened(self.folder) as db:
            db.execute("UPDATE connections SET state='ended'")
        self.wall.ready()
        self.assertFalse(self.wall.is_name("relay.example.com") or self.wall.is_address("93.184.216.34"))

    def test_a_name_that_moves_is_followed_and_its_old_place_kept_shut_for_a_while(self):
        self.keep("https://relay.example.com")
        self.wall.ready()
        self.names["relay.example.com"] = ["93.184.216.99"]
        self.now += 61
        self.wall.ready()  # (a connection of the AI's never waits for a name that is known)
        self.assertFalse(self.wall.is_address("93.184.216.99"))
        self.wall.ready(again=True)
        self.assertTrue(self.wall.is_address("93.184.216.99") and self.wall.is_address("93.184.216.34"))
        self.now += 3601
        self.wall.ready(again=True)
        self.assertFalse(self.wall.is_address("93.184.216.34"))

    def test_without_an_answer_the_name_stays_shut_and_is_asked_again(self):
        self.names.clear()
        self.keep("https://relay.example.com")
        for _ in range(3):
            self.wall.ready()
        self.assertEqual(self.asked, ["relay.example.com"])
        self.assertTrue(self.wall.is_name("relay.example.com"))
        self.now += 61
        self.wall.ready(again=True)
        self.assertEqual(len(self.asked), 2)

    def test_a_store_that_cannot_be_read_shuts_everything(self):
        self.file.write_bytes(b"not a store" * 100)
        self.wall.ready()
        self.assertTrue(self.wall.problem)
        with self.assertRaises(egress_proxy.Refused) as no:
            egress_proxy.Rule([], None, self.wall).check_name("example.org")
        self.assertEqual(no.exception.shown, egress_proxy.NO_CONNECTION)

    def test_a_store_that_cannot_even_be_looked_for_shuts_everything(self):
        self.keep("https://relay.example.com")
        with patch.object(Path, "stat", side_effect=PermissionError(13, "made up")):
            self.wall.ready()
        self.assertIn("PermissionError", self.wall.problem)
        self.wall.ready()
        self.assertEqual(self.wall.problem, "")

    def side_files_refused(self, then=lambda: None):
        """As at low integrity while nobody has the store open: SQLite cannot make its side files."""
        real, asked = self.wall._read, []

        def read(how):
            asked.append(how)
            if how == "mode=ro":
                raise sqlite3.OperationalError("unable to open database file")
            got = real(how)
            then()
            return got

        self.wall._read = read
        return asked

    def test_without_the_right_to_write_beside_it_a_closed_store_is_read(self):
        self.keep("https://relay.example.com")
        asked = self.side_files_refused()
        self.wall.ready()
        self.assertEqual(asked, ["mode=ro", "mode=ro&immutable=1"])
        self.assertTrue(self.wall.is_name("relay.example.com"))

    def test_a_store_that_changes_in_that_moment_is_read_again(self):
        self.keep("https://relay.example.com")
        more = [f"https://relay{n}.example.com" for n in range(2)]
        self.side_files_refused(then=lambda: more and self.keep(more.pop()))
        self.wall.ready()
        self.assertEqual((self.wall.problem, len(self.wall.hosts), more), ("", 3, []))

    def test_the_filter_answers_no_and_does_not_say_what_it_is(self):
        self.keep("https://relay.example.com")
        self.wall.ready()
        rule = egress_proxy.Rule([], self.uplink(), self.wall)
        for ask in (lambda: rule.check_name("relay.example.com"), lambda: rule.check("93.184.216.34", 443)):
            with self.assertRaises(egress_proxy.Refused) as no:
                ask()
            self.assertIn("relay of the harness", str(no.exception))
            self.assertNotIn("harness", no.exception.shown)
        rule.check_name("example.org")
        self.assertTrue(ipaddress.ip_address("93.184.216.34").is_global)

    @staticmethod
    def uplink():
        return SimpleNamespace(own=set(), public=set(), local=None, check_way_out=lambda: None, check_known=lambda: None)

    def test_a_request_through_the_filter(self):
        """The filter itself, asked as the AI's browser asks it."""
        self.keep("https://relay.example.com")
        refused = []

        class Log:
            folder, mark, write_carried = self.folder, {}, None
            full = staticmethod(lambda: "")
            note = write = staticmethod(lambda entry: None)

        limiter = SimpleNamespace(clock=lambda: 0.0, check=lambda *a: None)
        proxy = egress_proxy.Proxy(egress_proxy.Rule([], self.uplink(), self.wall), self.uplink(), Log(), limiter,
                                   switch=SimpleNamespace(on=True, sending=None))
        proxy.refusals = SimpleNamespace(refused=lambda entry, category: refused.append(entry))
        told = []
        writer = SimpleNamespace(write=told.append, drain=lambda: asyncio.sleep(0))
        for host in ("relay.example.com", "93.184.216.34"):
            self.assertIsNone(asyncio.run(proxy.open({"kind": "connect", "host": host, "port": 443}, writer)))
        self.assertEqual([b"403" in answer for answer in told], [True, True])
        self.assertTrue(all("relay of the harness" in entry["reason"] for entry in refused))

    def test_a_relay_is_not_looked_up_through_another_way_out(self):
        """As with a VPN that takes over: nothing leaves, not even that question."""
        moved = self.uplink()
        moved.check_way_out = unittest.mock.Mock(side_effect=egress_proxy.Refused("another way out"))
        with patch.dict(sys.modules, relay_wall=SimpleNamespace(RelayWall=lambda _file, lookup: lookup, store=lambda: None)), \
                patch.object(egress_proxy, "dns_a") as asked:
            lookup = egress_proxy.relay_wall(moved)
            self.assertRaises(egress_proxy.Refused, lookup, "relay.example.com")
        asked.assert_not_called()


class Copy:
    """A copy of the program's parts that the filter is made of, with a place file of its own."""

    def __init__(self, folder):
        self.program, self.data, self.machine = folder / "program", folder / "data", folder / "machine"
        for name in ("vm/egress_proxy.py", "vm/relay_wall.py", "vm/winproc.py", "harness/place.py"):
            (self.program / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.program / name)
        self.peers = self.data / peer_store.FOLDER

    def place(self):
        self.data.mkdir()
        file = self.data / "place.txt"
        file.write_text(f"machine={self.machine}\nssh port=47629\nengine=\nmodel=\nembedding=\n", "utf-8")
        (self.program / "place-pointer.txt").write_text(f"{file}\n", "ascii")


@unittest.skipUnless(WINDOWS, "the paths and the low integrity are Windows'")
class AtLowIntegrity(unittest.TestCase):
    """What the filter may do there: read the harness's store, and write nothing beside it."""

    def setUp(self):
        self.folder = temporary(self)
        self.copy = Copy(self.folder)

    def low(self, code):
        """The words of a program at low integrity that begins as the filter does."""
        from vm import winproc

        said = self.folder / "said.txt"
        begin = f"import sys; sys.path.insert(0, {str(self.copy.program / 'vm')!r}); import relay_wall as r\n"
        process = winproc.spawn([sys.executable, "-I", "-c", begin + code], str(said), low=True)
        try:
            self.assertEqual(process.wait(60), 0, said.read_text("utf-8", "replace"))
        finally:
            process.close()
        words = said.read_text("utf-8").strip()
        said.unlink()
        return words

    def hosts(self):
        return self.low("w = r.RelayWall(r.store(), lambda name: []); w.ready(); print(sorted(w.hosts), w.problem)")

    def test_it_looks_where_the_harness_keeps_them(self):
        self.assertEqual(self.low("print(r.store())"), "None")
        self.copy.place()
        self.assertEqual(self.low("print(r.store())"), str(self.copy.peers / peer_store.FILE))

    def test_the_store_is_read_in_every_state_and_left_alone(self):
        self.copy.place()
        self.assertEqual(self.hosts(), "[]")
        keep(self.copy.peers, "https://one.example")
        self.assertEqual([p.name for p in self.copy.peers.iterdir()], [peer_store.FILE])  # nobody has it open
        before = (self.copy.peers / peer_store.FILE).read_bytes()
        self.assertEqual(self.hosts(), "['one.example']")
        self.assertEqual((self.copy.peers / peer_store.FILE).read_bytes(), before)
        with peer_store.opened(self.copy.peers):  # the harness has it open
            keep(self.copy.peers, "https://two.example")
            self.assertEqual(self.hosts(), "['one.example', 'two.example']")
        self.assertEqual(self.hosts(), "['one.example', 'two.example']")
        subprocess.run([sys.executable, "-c", (  # the harness was ended by force
            f"import os, sys; sys.path.insert(0, {str(ROOT)!r})\nfrom pathlib import Path\nfrom harness import peer_store\n"
            f"held = peer_store.opened(Path({str(self.copy.peers)!r}))\n"
            "held.__enter__().execute(\"INSERT INTO relays VALUES('https://three.example', x'00')\")\nos._exit(0)")], check=True)
        self.assertTrue((self.copy.peers / f"{peer_store.FILE}-wal").exists())
        self.assertEqual(self.hosts(), "['one.example', 'three.example', 'two.example']")

    def test_it_may_not_write_there(self):
        self.copy.place()
        keep(self.copy.peers, "https://one.example")
        self.assertEqual(self.low(
            "import sqlite3\ntry: sqlite3.connect(r.store()).execute('DELETE FROM connections'); print('written')\n"
            "except sqlite3.OperationalError: print('refused')"), "refused")


@unittest.skipUnless(WINDOWS, "the filter of the Windows version")
class TheRealFilter(unittest.TestCase):
    """The filter as vm/supervise.py starts it. In place of QEMU, a program that waits."""

    def setUp(self):
        from app import machine
        from vm import supervise, winproc

        try:
            egress_proxy.Uplink(None).refresh()
        except OSError as error:
            if os.environ.get("GITHUB_ACTIONS"):
                raise
            self.skipTest(f"this PC has no plain way to the internet now: {error}")
        folder = temporary(self)
        self.copy = Copy(folder)
        self.copy.place()
        vm = self.copy.machine
        self.logs = vm / "logs" / "egress"
        for made in (self.logs, vm / "run"):
            made.mkdir(parents=True)
        python = machine.give_python(vm) / "python.exe"
        icacls = Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"  # as vm/start.ps1 does
        subprocess.run([icacls, self.logs, "/setintegritylevel", "(OI)(CI)low", "/T", "/Q"], check=True, capture_output=True)
        (vm / egress_proxy.SWITCH_FILE).write_text(json.dumps({"on": True, "id": "0" * 32, "run": ""}), "ascii")
        job = winproc.kill_job()
        self.addCleanup(winproc.k32.CloseHandle, job)
        machine_ = winproc.spawn([sys.executable, "-c", "import time; time.sleep(600)"], job=job)
        self.addCleanup(machine_.close)
        self.addCleanup(machine_.kill)
        line = supervise.proxy_command(vm, machine_.pid, egress_proxy.Caps(), ("user", 47629), "UTC")
        line[0], line[2] = str(python), str(self.copy.program / "vm" / "egress_proxy.py")
        self.errors = folder / "errors.txt"
        self.filter = winproc.spawn(line, str(self.errors), low=True, job=job)
        self.addCleanup(self.filter.close)
        self.addCleanup(self.filter.wait, 10)
        self.addCleanup(self.filter.kill)
        port = self.logs / egress_proxy.PORT_FILE
        until = time.monotonic() + 60
        while not port.is_file():
            self.assertTrue(self.filter.alive() and time.monotonic() < until, self.errors.read_text("utf-8", "replace"))
            time.sleep(0.1)
        self.port = json.loads(port.read_text("ascii"))["port"]

    def page(self, host):
        """The status of the https page at `host`, asked for through the filter, or the filter's own no."""
        c = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=40)
        c.set_tunnel(host, 443)
        with contextlib.closing(c):
            try:
                c.request("GET", "/", headers={"User-Agent": "test"})
                return c.getresponse().status
            except OSError as error:
                return str(error)

    def test_pages_open_and_the_relay_does_not(self):
        import socket

        self.assertEqual((self.page(PAGE), self.page(RELAY)), (200, 200))  # nobody is connected yet
        keep(self.copy.peers, f"https://{RELAY}")
        for harness in (contextlib.nullcontext(), peer_store.opened(self.copy.peers)):
            with harness:  # the store closed, then open
                self.assertIn("403", str(self.page(RELAY)))
                for address in {a[4][0] for a in socket.getaddrinfo(RELAY, 443, socket.AF_INET)}:
                    self.assertNotEqual(self.page(address), 200)
                self.assertEqual(self.page(PAGE), 200)
        with contextlib.closing(RelayTransport(f"https://{RELAY}")) as harness, self.assertRaises(Unreachable) as said:
            harness.check()  # the harness itself gets there: a site answers, though it is no relay
        self.assertIn("is not a relay", str(said.exception))
        with peer_store.opened(self.copy.peers) as db:
            db.execute("UPDATE connections SET state='ended'")
        self.assertEqual((self.page(RELAY), self.page(PAGE)), (200, 200))
        refused = "".join(p.read_text("utf-8") for p in self.logs.glob("refused-*.jsonl"))
        self.assertIn("relay of the harness", refused)


@unittest.skipUnless(WINDOWS, "the stops of the Windows version")
class TheStops(unittest.TestCase):
    def test_they_still_know_the_filter_by_its_command_line(self):
        from harness import power
        from vm import supervise

        root = Path("C:\\Made up\\machine")
        line = supervise.proxy_command(root, 4321, egress_proxy.Caps(), ("user", 47622), "UTC")
        self.assertIs(power._proxy_target(line[1:], str(root / "logs" / "egress"), 47622), True)


if __name__ == "__main__":
    unittest.main()
