"""The page of the connection, through the page's own server as a browser asks it: two owners connect
their runs, talk, pause and end; and what the page never gives away or lets anybody else do."""
import http.client
import json
import time
import unittest

from made_up_peers import ACCESS, MadeUpRelay, plain_keys, folder
from made_up_run import Run
from unittest import mock

from harness import peer_store
from harness.peer_link import Links
from ui import access, peer
from ui.life import Life
from ui.server import start_in_thread


class Owner:
    """One owner at the page of one PC. The two PCs of the test share this process, so the folder of
    a PC is set around each request; the page's own thread is not run but called."""

    def __init__(self, case):
        self.home, self.made = folder(case), Run(case)
        self.made.context()
        self.made.step("ls", 0, "a.txt")
        self.life = Life(life_folder=self.made.folder)
        case.addCleanup(self.life.close)
        with mock.patch.object(peer.Keeper, "start"):
            self.server, _ = start_in_thread(self.life)
        case.addCleanup(self.server.server_close)
        case.addCleanup(self.server.shutdown)
        self.server.peer.links = Links(self.home)

    def ask(self, path, body=None, *, key=True, **more):
        headers = {"Cookie": f"{self.server.cookie_name}={self.server.token}"} if key else {}
        headers |= {"Sec-Fetch-Site": "same-origin"} | more
        run = self.server.identity.value()
        line = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=20)
        try:
            with mock.patch.object(peer_store, "home", lambda: self.home):
                if body is None:
                    line.request("GET", f"{path}{'&' if '?' in path else '?'}run={run}", headers=headers)
                else:
                    headers |= {"Origin": self.server.origin, "Content-Type": "application/json"}
                    if key:
                        headers["X-Window-Token"] = self.server.token
                    line.request("POST", path, json.dumps(body | {"for_run": run}), headers)
                answer = line.getresponse()
                return answer.status, json.loads(answer.read() or b"null")
        finally:
            line.close()

    def does(self, path, **body):
        status, said = self.ask(path, body)
        if status != 200:
            raise AssertionError((status, said))
        return said["connection"] if "connection" in said else said

    def carry(self):
        self.server.peer._next.clear()
        self.server.peer.round()

    @property
    def now(self):
        return self.ask(peer.ROUTE)[1]["connection"]


class Page(unittest.TestCase):
    def setUp(self):
        plain_keys(self)
        self.relay = MadeUpRelay(self)
        self.one, self.two = Owner(self), Owner(self)

    def connect(self):
        text = self.one.does(peer.INVITE, relay=self.relay.url, key=ACCESS, name="Blue")["invitation"]
        there = self.two.does(peer.ACCEPT, invitation=text, name="Green")
        self.one.carry()
        here = self.one.now
        self.assertEqual((here["state"], here["code"]), ("asked", there["code"]))
        self.one.does(peer.APPROVE, id=here["id"], code=here["code"])
        self.one.carry(), self.two.carry()
        self.assertEqual((self.one.now["state"], self.two.now["state"]), ("open", "open"))
        return text


class TwoOwners(Page):
    def test_from_nothing_to_the_end(self):
        self.assertIsNone(self.one.now)
        self.connect()
        made = self.one.now["id"]
        Links(self.one.home).send(made, "a" * 32, "<b>hello</b>")
        self.one.carry(), self.two.carry()
        (got,) = self.two.ask(f"{peer.TALK}?id={self.two.now['id']}")[1]["messages"]
        self.assertEqual((got["text"], got["out"], got["state"]), ("<b>hello</b>", False, "held"))
        self.assertTrue(self.one.does(peer.PAUSE, id=made, on=True)["paused_here"])
        self.one.carry(), self.two.carry()
        self.assertTrue(self.two.now["paused_there"])
        self.one.does(peer.PAUSE, id=made, on=False)
        said = self.one.does(peer.SET, id=made, name="Blue two", per_hour=3, per_day=9, gap_minutes=2)
        self.assertEqual((said["name"], said["per_hour"], said["per_day"], said["gap_minutes"]), ("Blue two", 3, 9, 2))
        self.assertIsNone(self.one.does(peer.END, id=made))
        self.one.carry(), self.two.carry(), self.two.carry()
        status, after = self.two.ask(peer.ROUTE)
        self.assertEqual((after["connection"], after["past"][0]["ended_how"]), (None, "there"))
        self.assertEqual(len(self.two.ask(f"{peer.TALK}?id={after['past'][0]['id']}")[1]["messages"]), 1)
        self.assertEqual(self.relay.relay.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0], 0)

    def test_the_relays_key_is_asked_for_once(self):
        self.connect()
        self.one.does(peer.END, id=self.one.now["id"])
        self.assertEqual(self.one.ask(peer.ROUTE)[1]["relays"], [self.relay.url])
        self.assertTrue(self.one.does(peer.INVITE, relay=self.relay.url, key="", name="")["invitation"])

    def test_what_is_refused_is_said_in_words(self):
        for path, body, words in (
            (peer.INVITE, {"relay": self.relay.url, "key": "not-the-right-key"}, "did not take the access key"),
            (peer.INVITE, {"relay": "http://relay.example.com", "key": ACCESS}, "https"),
            (peer.INVITE, {"relay": self.relay.url, "key": ACCESS, "name": "the owner"}, "somebody else"),
            (peer.ACCEPT, {"invitation": "PHLINK1-abc"}, "invitation"),
        ):
            status, said = self.one.ask(path, body)
            self.assertIn(status, (400, 409), said)
            self.assertIn(words, json.dumps(said))
        self.assertIsNone(self.one.now)

    def test_a_stopped_run_hears_and_an_emergency_stop_holds(self):
        self.connect()
        Links(self.one.home).send(self.one.now["id"], "b" * 32, "while you are off")
        self.one.carry()
        self.two.life.s.control_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch("ui.peer.Control") as control:
            control.return_value.emergency.return_value = {"at": 1}
            self.assertTrue(self.two.server.peer._held())
        self.two.carry()
        self.assertEqual(self.two.now["held"], 1)

    def test_two_carriers_leave_each_other_alone(self):
        """While the run's own courier reaches the relay, the page does not."""
        self.connect()
        links = Links(self.one.home)
        with links._open() as db:
            db.execute("UPDATE connections SET reached=?", (time.time() - 1,))
        with mock.patch("ui.peer.Courier", side_effect=AssertionError):
            self.one.carry()


class WhatItKeepsToItself(Page):
    def test_no_key_is_in_any_answer(self):
        text = self.connect()
        with Links(self.one.home)._open() as db:
            row = db.execute("SELECT * FROM connections").fetchone()
        keys = peer_store.unpack(row["keys"])
        said = json.dumps(self.one.ask(peer.ROUTE)[1])
        for secret in (*keys.values(), ACCESS, text, row["room"]):
            self.assertNotIn(secret, said)

    def test_only_the_owner(self):
        for path in (peer.ROUTE, peer.TALK, *peer.ACTS):
            self.assertEqual(access.ROUTES[path], access.OWNER, path)
        body = {"relay": self.relay.url, "key": ACCESS}
        self.assertIn(self.one.ask(peer.INVITE, body, key=False)[0], (401, 403))
        self.assertIn(self.one.ask(peer.ROUTE, key=False)[0], (401, 403))
        self.assertEqual(self.one.ask(peer.INVITE, body, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertIsNone(self.one.now)

    def test_a_connection_of_another_run_of_this_pc(self):
        self.connect()
        made, other = self.one.now["id"], Owner(self)
        other.home = self.one.home
        self.assertIsNone(other.now)
        for path, body in ((peer.PAUSE, {"on": True}), (peer.END, {}), (peer.SET, {"name": "x"}), (peer.APPROVE, {"code": "x"})):
            self.assertEqual(other.ask(path, {"id": made} | body)[0], 400, path)
        self.assertEqual(other.ask(f"{peer.TALK}?id={made}")[0], 400)
        self.assertEqual(self.one.now["state"], "open")

    def test_bodies_that_make_no_sense(self):
        self.connect()
        made = self.one.now["id"]
        for path, body in (
            (peer.PAUSE, {"id": made, "on": "yes"}), (peer.PAUSE, {"id": [made], "on": True}),
            (peer.SET, {"id": made, "name": "x", "per_hour": "5", "per_day": 5, "gap_minutes": 1}),
            (peer.SET, {"id": made, "name": 5}), (peer.INVITE, {"relay": 5}), (peer.ACCEPT, {"invitation": "x" * 9000}),
        ):
            self.assertIn(self.one.ask(path, body)[0], (400, 409, 413), (path, str(body)[:60]))


if __name__ == "__main__":
    unittest.main()
