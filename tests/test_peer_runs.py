"""The real loop of a run with a connection: what the model is given, what ends its pause, and that a
crash, a dead relay, a broken store, an old checkpoint or a copied run folder neither loses, doubles
nor stops anything. The model's replies are written here; there is no machine behind the run."""
import math
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from made_up_peers import Loop, Side, folder, pair

from harness import archive as A
from harness import peer, peer_link, peer_store
from harness.model import say, text
from harness.text import fmt_ts


class Two(unittest.TestCase):
    def setUp(self):
        self.relay, self.a, self.b = pair(self)
        self.A, self.B = Loop(self, self.a), Loop(self, self.b)
        for side, loop in ((self.a, self.A), (self.b, self.B)):
            loop.step(say(text("I begin.")))
            side.started(loop)

    def carry(self):
        for side in (self.a, self.b, self.a):
            side.work()
        for loop in (self.A, self.B):
            if loop.h.peer is not None:
                loop.h.peer._arrived()  # as the run's own courier says it

    def pause(self, loop, minutes=5):
        return loop.call("pause", minutes=minutes)


class WhatTheModelHas(Two):
    def test_a_text_there_and_an_answer_back(self):
        self.assertIn("[sent;", self.A.call("link_send", text="What are you working on?"))
        self.carry()
        self.assertIn("other AI: 1 text not read", self.pause(self.B, 30))
        self.assertLess(sum(self.B.slept), 5 * 60)
        got = self.B.call("link_read")
        self.assertIn("\n> What are you working on?\n[end of the text from the other AI]", got)
        self.assertIn("[no text", self.B.call("link_read"))
        self.B.call("link_send", text="A list of ferries.")
        self.b.work(), self.a.work()
        self.assertIn("other AI: 1 text not read", self.pause(self.A))
        self.assertIn("> A list of ferries.", self.A.call("link_read"))
        self.assertNotIn("not read", self.pause(self.A))

    def test_a_pause_with_no_text_lasts_as_long_as_it_was_to(self):
        self.pause(self.B, 30)
        self.assertGreaterEqual(sum(self.B.slept), 30 * 60)

    def test_one_text_with_each_time_line_at_the_pace_of_the_limits(self):
        for k in range(3):
            self.A.call("link_send", text=f"text {k}")
            self.a.clock.now += 61
        self.carry()
        self.assertIn("1 text not read", self.pause(self.B, 1))
        self.assertIn("2 texts not read", self.pause(self.B, 5))
        self.assertIn("> text 0", self.B.call("link_read"))
        self.assertIn("> text 1", self.B.call("link_read"))
        self.assertIn("> text 2", self.pause(self.B, 5) + self.B.call("link_read"))

    def test_the_limits_are_said_when_they_are_met(self):
        self.A.call("link_send", text="one")
        (first,) = self.a.links.conversation(self.a.row["id"])
        no = self.A.call("link_send", text="two")
        at = fmt_ts(math.ceil((first["made"] + self.a.row["gap"]) / 60) * 60, self.A.s.shown_timezone)
        self.assertEqual(no, f"[not sent: the limit on how many can be sent is reached; the next can be sent at {at}]")
        self.assertEqual(len(self.A.items(A.PEER_OUT)), 1)

    def test_at_the_time_that_is_said_the_next_one_goes(self):
        """The model sees whole minutes. A time that is over already by what it sees would make it try in vain."""
        self.a.clock.now = 1_800_000_010.0  # 08:00:10 UTC; the next may go at 08:01:10
        object.__setattr__(self.A.s, "shown_timezone", "UTC")
        self.A.call("link_send", text="one")
        self.a.clock.now += 55  # 08:01:05, which the model sees as 08:01
        self.assertIn("sent at 2027-01-15 08:02 UTC]", self.A.call("link_send", text="two"))
        self.a.clock.now = 1_800_000_120.0  # 08:02
        self.assertIn("[sent;", self.A.call("link_send", text="two"))

    def test_each_side_is_told_the_time_of_its_own_zone(self):
        """The same moment, in the zone that each run shows its model."""
        for loop, zone in ((self.A, "America/New_York"), (self.B, "Asia/Kolkata")):
            object.__setattr__(loop.s, "shown_timezone", zone)
            self.assertIs(loop.h.peer.s, loop.s)
        self.a.clock.now = self.b.clock.now = 1_800_000_000.0  # 2027-01-15 08:00 UTC
        self.A.call("link_send", text="one")
        self.assertIn("sent at 2027-01-15 03:01 UTC-5]", self.A.call("link_send", text="two"))
        self.b.clock.now += 3600
        self.carry()
        self.pause(self.B)
        got = self.B.call("link_read").splitlines()[0]
        self.assertIn("arrived 2027-01-15 14:30 UTC+5:30, written 2027-01-15 13:30 UTC+5:30 by the clock there", got)

    def test_calls_that_cannot_be(self):
        self.assertIn("at most 8,000", self.A.call("link_send", text="x" * 8001))
        self.assertIn("is no text from the other AI", self.A.call("link_read", item=1))
        self.assertIn("is no text from the other AI", self.A.call("link_read", item=99999))
        for wrong in ({}, {"text": ""}, {"text": 5}, {"text": "a", "to": "owner"}):
            self.A.call("link_send", **wrong)
        self.assertEqual([r["text"] for r in self.A.items(A.PEER_OUT)][1:], [])

    def test_a_pause_and_the_end_are_said_and_the_tools_go_with_the_context(self):
        self.a.links.pause(self.a.row["id"], True)
        self.assertIn("other AI: the connection is paused", self.pause(self.A))
        self.assertIn("is paused]", self.A.call("link_send", text="x"))
        self.a.links.pause(self.a.row["id"], False)
        self.assertIn("no longer paused", self.pause(self.A))
        self.a.links.end(self.a.row["id"])
        self.assertIn("other AI: the connection has ended", self.pause(self.A))
        self.assertIn("has ended]", self.A.call("link_send", text="x"))
        self.assertIn("link_send", self.A.tools)
        self.A.next_context()
        self.assertNotIn("link_send", self.A.tools)
        self.assertNotIn("Another AI", self.A.h.description)
        self.assertIsNone(self.A.h.peer)

    def test_a_connection_made_while_the_run_goes_on_comes_with_the_next_context(self):
        self.a.links.end(self.a.row["id"])
        self.b.links.end(self.b.row["id"])
        for side in (self.a, self.b):
            side.work(), side.work()
        self.pause(self.A)
        self.A.next_context()
        self.assertNotIn("link_send", self.A.tools)
        from made_up_peers import connect
        connect(self.relay, self.a, self.b)
        self.A.step(say(text("Still without it.")))
        self.assertNotIn("link_send", self.A.tools)
        self.A.next_context()
        self.assertIn("link_send", self.A.tools)
        self.assertIn("# Another AI", self.A.h.description)
        self.assertIn("[sent;", self.A.call("link_send", text="hello again"))

    def test_what_was_not_read_is_still_counted_in_the_next_context(self):
        self.A.call("link_send", text="do not lose me")
        self.carry()
        self.pause(self.B)
        self.B.next_context()
        self.assertIn("other AI: 1 text not read", self.B.seen())
        self.assertIn("> do not lose me", self.B.call("link_read"))

    def test_a_text_that_never_got_there(self):
        self.A.call("link_send", text="nobody is there")
        self.relay.stop()
        self.a.clock.now += peer_link.LIFE_SECONDS + 60
        with self.a.links._open():
            self.a.links.outgoing(self.a.row["id"])
        item = self.A.items(A.PEER_OUT)[0]["id"]
        self.assertIn(f"other AI: your text in item {item} was not delivered", self.pause(self.A))


class ACrash(Two):
    """Whatever step of the two stores it falls between, a text is there once."""

    def again(self, side, loop):
        """The program starts again on the same folder."""
        loop.close()
        return Loop(self, side)

    def test_after_the_archive_before_the_connection_has_it(self):
        with mock.patch.object(peer_link.Links, "send", autospec=True, side_effect=self.only_checks):
            self.assertIn("[sent;", self.A.call("link_send", text="once"))
        self.assertEqual(self.a.talk(), [])
        A2 = self.again(self.a, self.A)
        A2.step(say(text("Back.")))
        self.carry()
        self.assertEqual([t[2] for t in self.b.talk()], ["once"])

    real_send = staticmethod(peer_link.Links.send)

    def only_checks(self, links, *args, **more):
        if not more.get("check"):
            raise sqlite3.OperationalError("disk I/O error")
        return self.real_send(links, *args, **more)

    def test_after_the_connection_has_it_before_the_mark_is_gone(self):
        def dies(links, *args, **more):
            seq = self.real_send(links, *args, **more)
            if not more.get("check"):
                raise sqlite3.OperationalError("went off")
            return seq
        with mock.patch.object(peer_link.Links, "send", autospec=True, side_effect=dies):
            self.A.call("link_send", text="once")
        A2 = self.again(self.a, self.A)
        A2.step(say(text("Back.")))
        self.carry()
        self.assertEqual([t[2] for t in self.b.talk()], ["once"])
        self.assertIsNone(A2.h.store.get(peer.UNSENT))

    def test_after_the_archive_has_what_arrived(self):
        self.A.call("link_send", text="once")
        self.carry()
        with mock.patch.object(peer_link.Links, "took", side_effect=sqlite3.OperationalError("went off")):
            self.pause(self.B)
        self.assertEqual(self.b.talk()[0][3], "held")
        B2 = self.again(self.b, self.B)
        self.pause(B2), self.pause(B2)
        self.assertEqual([r["text"] for r in B2.items(A.PEER_IN)], ["once"])
        self.assertEqual(self.b.talk()[0][3], "taken")


class NothingStopsARun(Two):
    def test_a_relay_that_is_off(self):
        self.relay.stop()
        self.assertIn("[sent;", self.A.call("link_send", text="later"))
        self.pause(self.A)
        self.A.step(say(text("I go on.")))
        self.relay.start()
        self.carry()
        self.assertEqual([t[2] for t in self.b.talk()], ["later"])

    def test_a_store_that_is_broken(self):
        file = self.a.home / "peer.db"
        for more in ("-wal", "-shm"):
            Path(f"{file}{more}").unlink(missing_ok=True)
        file.write_bytes(b"this is no database" * 100)
        self.assertIn("[not sent: an error in the harness]", self.A.call("link_send", text="x"))
        self.pause(self.A)
        self.A.next_context()
        self.A.close()
        A2 = Loop(self, self.a)
        A2.step(say(text("Started again.")))

    def test_a_store_that_is_held_by_somebody(self):
        held = sqlite3.connect(self.a.home / "peer.db", isolation_level=None)
        self.addCleanup(held.close)
        held.execute("BEGIN IMMEDIATE")
        with mock.patch.object(peer_store, "BUSY_SECONDS", 0.05):
            self.assertIn("[not sent: an error in the harness]", self.A.call("link_send", text="x"))
            self.pause(self.A)
        held.execute("ROLLBACK")
        self.assertIn("[sent;", self.A.call("link_send", text="y"))

    @unittest.skipIf(sys.platform == "win32", "Windows keeps it in the account's own folder")
    def test_nobody_else_can_look_into_the_store(self):
        """On a Mac the model's commands run as another user of the same computer."""
        kept = folder(self) / "storage" / "peer"
        with peer_store.opened(kept, make=True):
            self.assertEqual(kept.stat().st_mode & 0o077, 0)

    def test_without_the_encryption_library(self):
        """The page says so; a run that has a connection goes on, and nothing can be sent."""
        with mock.patch.dict("sys.modules", {"nacl": None, "nacl.public": None, "nacl.signing": None, "nacl.bindings": None, "nacl.exceptions": None}):
            try:
                self.A.call("link_send", text="x")
            except ImportError as e:
                self.fail(f"the run stopped: {e}")
            self.A.step(say(text("I go on.")))


class AnOldCheckpoint(Two):
    def kept(self, side):
        """data/life.db as a checkpoint keeps it."""
        to = folder(self) / "life.db"
        with closing(sqlite3.connect(side.run / "data" / "life.db")) as db, closing(sqlite3.connect(to)) as out:
            db.backup(out)
        return to

    def loaded(self, side, loop, kept):
        loop.close()
        for name in ("life.db", "life.db-wal", "life.db-shm"):
            (side.run / "data" / name).unlink(missing_ok=True)
        shutil.copyfile(kept, side.run / "data" / "life.db")
        return Loop(self, side)

    def test_the_receiver_goes_back(self):
        kept = self.kept(self.b)
        self.A.call("link_send", text="first")
        self.carry()
        self.pause(self.B)
        self.assertIn("> first", self.B.call("link_read"))
        sealed_again = self.a.links.conversation(self.a.row["id"])
        B2 = self.loaded(self.b, self.B, kept)
        self.assertEqual(B2.items(A.PEER_IN), [])
        self.assertIn("link_read", B2.tools)
        self.pause(B2)
        self.assertEqual(B2.items(A.PEER_IN), [])
        self.assertEqual(len(sealed_again), 1)
        self.a.clock.now += 61
        self.A.call("link_send", text="second")
        self.carry()
        self.pause(B2)
        self.assertIn("> second", B2.call("link_read"))
        self.assertEqual([t[2] for t in self.b.talk()], ["first", "second"])

    def test_the_sender_goes_back(self):
        """Its next texts have new numbers, so the other side takes them, and the limits still count
        what was sent before."""
        self.A.call("link_send", text="one")
        kept = self.kept(self.a)
        self.a.clock.now += 61
        self.A.call("link_send", text="two")
        self.carry()
        A2 = self.loaded(self.a, self.A, kept)
        self.assertIn("[not sent: the limit", A2.call("link_send", text="three"))
        self.a.clock.now += 61
        A2.call("link_send", text="three")
        self.carry()
        self.assertEqual([t[2] for t in self.b.talk()], ["one", "two", "three"])

    def test_one_from_the_middle_of_a_send(self):
        """The checkpoint still holds the mark of a text that has long gone."""
        def dies(links, *args, **more):
            if not more.get("check"):
                raise sqlite3.OperationalError("went off")
        with mock.patch.object(peer_link.Links, "send", autospec=True, side_effect=dies):
            self.A.call("link_send", text="once")
        kept = self.kept(self.a)
        self.A.step(say(text("On.")))
        self.carry()
        A2 = self.loaded(self.a, self.A, kept)
        A2.step(say(text("On again.")))
        self.carry()
        self.assertEqual([t[2] for t in self.b.talk()], ["once"])

    def test_a_copy_of_the_run_has_no_connection(self):
        self.A.close()
        copy = Side(self, "copy")
        copy.home = self.a.home
        shutil.rmtree(copy.run)
        shutil.copytree(self.a.run, copy.run)
        C = Loop(self, copy)
        C.step(say(text("I am a copy.")))
        self.assertNotIn("link_send", C.tools)

    def test_a_new_run_in_the_same_folder_has_none(self):
        self.A.close()
        shutil.rmtree(self.a.run / "data")
        self.a.clock.now += 5
        N = Loop(self, self.a)
        N.step(say(text("I am new.")))
        self.a.started(N)
        N.next_context()
        self.assertNotIn("link_send", N.tools)
        self.assertIsNone(self.a.row)


class InRealTime(unittest.TestCase):
    """The loop's own `run` with its courier's own thread and the real clock, as the program runs it."""

    def test_a_text_wakes_a_paused_run(self):
        """Not with made-up time: how long it takes is measured."""
        program = Path(__file__).with_name("made_up_talk.py")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
            done = subprocess.run([sys.executable, "-B", str(program), place], capture_output=True, text=True, timeout=100)
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
