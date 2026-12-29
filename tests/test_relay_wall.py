"""The wall between the AI's computer and what only the harness is to reach: the relays of its connections to other
AIs, and the server of its own model (vm/relay_wall.py).

The names, relays and keys are made up. TheRealFilter starts the web filter itself as the program does, with the
machine's own Python and Windows' low integrity, and asks two real public sites through it: no virtual machine and no
model is needed, but the internet is. TheStops lets each of the three stops look for a filter started like that."""
import asyncio
import contextlib
import http.client
import ipaddress
import json
import os
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import certifi

from harness import peer_store, power
from harness.peer_transport import RelayTransport, Unreachable
from vm import egress_proxy
from vm.relay_wall import RelayWall

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
# An ordinary page, and what takes the place of a relay or of a model's server.
PAGE, RELAY = "www.python.org", "checkip.amazonaws.com"


def keep(folder, url, state="open"):
    """A connection to another AI through the relay `url`, as the harness keeps it."""
    with peer_store.opened(folder, make=True) as db:
        db.execute(
            "INSERT INTO connections(id, run, made, state, inviter, name, relay, room, per_hour, per_day, gap)"
            " VALUES(?, 'r', 1, ?, 1, 'n', ?, 'room', 1, 1, 60)", (f"{url} {state}", state, url))


def begin(machine, url):
    """The record of a start for a run whose model is at `url`, as the harness writes it."""
    folder = machine.parent / "a run"
    vm = SimpleNamespace(run=machine / "run")
    s = SimpleNamespace(control_dir=folder / "data" / "control", data_dir=folder / "data", server_url=url)
    with patch.object(power, "stopped_since", return_value=False):
        said = power._publish_start(s, vm, "0+0", "")
    assert said == (True, "recorded"), said
    return machine / egress_proxy.START_FILE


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
        with patch.dict(sys.modules, relay_wall=SimpleNamespace(RelayWall=lambda _file, lookup, **_: lookup, store=lambda: None)), \
                patch.object(egress_proxy, "dns_a") as asked:
            lookup = egress_proxy.relay_wall(moved)
            self.assertRaises(egress_proxy.Refused, lookup, "relay.example.com")
        asked.assert_not_called()


class TheModelsServer(unittest.TestCase):
    """The server of the run's own model, which only the harness is to reach."""

    def setUp(self):
        self.machine = temporary(self) / "machine"
        self.asked = []
        self.wall = RelayWall(None, self.look_up, start=self.machine / egress_proxy.START_FILE)

    def look_up(self, name):
        self.asked.append(name)
        return ["93.184.216.34"]

    def test_on_the_internet_it_is_shut_by_name_and_address(self):
        begin(self.machine, "https://Models.example.com:8443/v1")
        self.wall.ready()
        self.assertTrue(self.wall.is_name("models.example.com.") and self.wall.is_address("93.184.216.34"))
        self.assertFalse(self.wall.is_name("example.com") or self.wall.is_address("93.184.216.35"))
        rule = egress_proxy.Rule([], TheWall.uplink(), self.wall)
        for ask in (lambda: rule.check_name("models.example.com"), lambda: rule.check("93.184.216.34", 80)):
            with self.assertRaises(egress_proxy.Refused) as no:
                ask()
            self.assertIn("this run's own model", str(no.exception))
            self.assertNotIn("model's server", no.exception.shown)
            self.assertIn("cannot be reached from here", no.exception.shown)
        rule.check_name("example.org")

    def test_one_given_as_a_number(self):
        begin(self.machine, "http://93.184.216.34:8000/v1")
        self.wall.ready()
        self.assertTrue(self.wall.is_address("93.184.216.34"))
        self.assertEqual(self.asked, [])

    def test_on_this_pc_and_at_home_nothing_changes(self):
        """The filter refuses these already, and nobody outside is asked for such a name."""
        for url in ("http://127.0.0.1:8080", "http://localhost:8080/v1", "http://192.168.1.20:8080/v1", "http://[::1]:80",
                    "http://100.101.102.103:8080/v1", "http://strata-pc:8080/v1", "http://strata.local:8080", "http://nas.lan"):
            begin(self.machine, url)
            self.wall.ready()
            self.assertEqual((self.wall.hosts, self.wall.problem, self.asked), (frozenset(), "", []), url)

    def test_it_follows_a_run_whose_model_was_changed(self):
        begin(self.machine, "https://one.example.com/v1")
        self.wall.ready()
        begin(self.machine, "https://two.example.com/v1")
        self.wall.ready()
        self.assertEqual(self.wall.hosts, {"two.example.com"})
        begin(self.machine, "http://127.0.0.1:8080")
        self.wall.ready()
        self.assertFalse(self.wall.hosts or self.wall.is_address("93.184.216.34"))

    def test_beside_a_relay_each_is_called_what_it_is(self):
        self.wall.file = self.machine.parent / peer_store.FILE
        keep(self.wall.file.parent, "https://relay.example.com")
        begin(self.machine, "https://models.example.com/v1")
        self.wall.lookup = lambda name: ["93.184.216.34" if name.startswith("relay") else "93.184.216.35"]
        self.wall.ready()
        self.assertEqual(self.wall.hosts, {"relay.example.com", "models.example.com"})
        for host in ("relay.example.com", "93.184.216.34"):
            self.assertIn("relay", self.wall.whose(host))
        for host in ("models.example.com", "93.184.216.35"):
            self.assertIn("model", self.wall.whose(host))

    def test_without_a_start_or_from_an_earlier_version_nothing_is_shut(self):
        self.wall.ready()
        self.assertEqual((self.wall.hosts, self.wall.problem), (frozenset(), ""))
        record = begin(self.machine, "https://models.example.com/v1")
        said = json.loads(record.read_text("utf-8"))
        del said["model_host"]
        record.write_text(json.dumps(said), "utf-8")
        self.wall.ready()
        self.assertEqual((self.wall.hosts, self.wall.problem), (frozenset(), ""))

    def test_a_record_that_cannot_be_read_shuts_everything(self):
        record = begin(self.machine, "https://models.example.com/v1")
        for broken in (b"", b"[]", b'{"model_host": 7}', b"\xff"):
            record.write_bytes(broken)
            self.wall.ready()
            self.assertTrue(self.wall.problem, broken)
            self.assertRaises(egress_proxy.Refused, egress_proxy.Rule([], None, self.wall).check_name, "example.org")
        begin(self.machine, "https://models.example.com/v1")
        self.wall.ready()
        self.assertEqual(self.wall.problem, "")

    def test_the_starts_still_read_the_record(self):
        from vm import stopcount

        begin(self.machine, "https://models.example.com/v1")
        self.assertEqual(stopcount.read_start(self.machine / "run")["life_folder"], str(self.machine.parent / "a run"))


class Copy:
    """A copy of the program's parts that the filter is made of, with a place file of its own. `whole`: with all that
    the stops are made of, too."""

    def __init__(self, folder, whole=False):
        self.program, self.data, self.machine = folder / "program", folder / "data", folder / "machine"
        for name in ("vm/egress_proxy.py", "vm/relay_wall.py", "vm/winproc.py", "harness/place.py"):
            (self.program / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.program / name)
        if whole:
            for name in ("harness", "vm", "scripts"):
                shutil.copytree(ROOT / name, self.program / name, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__"))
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


class Started(unittest.TestCase):
    """The filter as vm/supervise.py starts it. In place of QEMU, a program that waits."""

    whole = False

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
        self.copy = Copy(folder, self.whole)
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


@unittest.skipUnless(WINDOWS, "the filter of the Windows version")
class TheRealFilter(Started):
    def page(self, host):
        """The status of the https page at `host`, asked for through the filter, or the filter's own no. That it is
        the real page is proven by its certificate. For that, Windows' own list of authorities is not enough: a PC
        that has seen few pages has only some of them. So the list that the program brings along counts as well."""
        known = ssl.create_default_context()
        known.load_verify_locations(certifi.where())
        c = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=40, context=known)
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
        self.assertIn("relay of the harness", self.refused())

    def refused(self):
        return "".join(p.read_text("utf-8") for p in self.logs.glob("refused-*.jsonl"))

    def test_pages_open_and_the_models_server_does_not(self):
        machine = self.copy.machine
        begin(machine, "http://192.168.1.20:8080/v1")
        self.assertEqual((self.page(PAGE), self.page(RELAY)), (200, 200))
        begin(machine, f"https://{RELAY}/v1")
        self.assertIn("403", str(self.page(RELAY)))
        self.assertEqual(self.page(PAGE), 200)
        self.assertIn("this run's own model", self.refused())
        begin(machine, "http://127.0.0.1:8080")
        self.assertEqual((self.page(RELAY), self.page(PAGE)), (200, 200))


@unittest.skipUnless(WINDOWS, "the stops of the Windows version")
class TheStops(Started):
    """Each of them finds the filter that runs, and only by its command line: nothing here records its process."""

    whole = True

    def setUp(self):
        super().setUp()
        begin(self.copy.machine, "https://models.example.com/v1")

    def said(self, *command):
        environment = {k: v for k, v in os.environ.items() if not k.startswith("EMERGENCY_STOP")}
        done = subprocess.run(command, cwd=self.copy.program, env=environment, capture_output=True, text=True,
                              errors="replace", timeout=300)
        return done.stdout + done.stderr

    def powershell(self, *more):
        return self.said("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", *more)

    def ended(self):
        return self.filter.wait(20) is not None

    def test_the_stop_in_python(self):
        """The step of the emergency stop and of every other stop of harness/power.py that cuts the way out."""
        look = (f"import sys; sys.path.insert(0, {str(self.copy.program)!r}); from harness import power, place; "
                "vm = power.VmPaths.at(place.HERE.machine); ")
        found = self.said(sys.executable, "-c", look + "print(power._vm_processes(vm), power.way_out_absent(vm))")
        self.assertIn(f"({self.filter.pid}, ", found)
        self.assertIn("False", found)
        self.assertIn("(True, ", self.said(sys.executable, "-c", look + "print(power.cut_way_out(vm))"))
        self.assertTrue(self.ended())
        self.assertIn("True", self.said(sys.executable, "-c", look + "print(power.way_out_absent(vm))"))

    def test_the_stop_of_the_machine(self):
        """vm/stop.ps1 ends what vm/config.ps1 finds."""
        begin_ = f". '{self.copy.program / 'vm' / 'config.ps1'}'; "
        each = "Get-VmLeftovers -IncludeUnknown | Where-Object Role -eq 'proxy' | ForEach-Object { "
        found = self.powershell("-Command", begin_ + each + "\"$($_.ProcessId) by $($_.How)\" }")
        self.assertIn(f"{self.filter.pid} by program", found)
        self.assertIn("ended", self.powershell("-Command", begin_ + each + "Stop-VmProcess $_ }"))
        self.assertTrue(self.ended())

    def test_the_fallback_of_the_emergency_stop(self):
        script = ("-File", str(self.copy.program / "scripts" / "emergency_fallback.ps1"), "-VmRoot", str(self.copy.machine))
        found = self.powershell(*script, "-DryRun")
        self.assertIn(f"proxy {self.filter.pid} python.exe: would be ended", found)
        if not os.environ.get("GITHUB_ACTIONS"):
            return  # (in earnest it stops every run on the PC)
        self.assertIn(f"proxy {self.filter.pid} python.exe: ended", self.powershell(*script))
        self.assertTrue(self.ended())


if __name__ == "__main__":
    unittest.main()
