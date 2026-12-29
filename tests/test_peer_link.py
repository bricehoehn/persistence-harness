"""The connection between two sides and what goes wrong with it: a relay that is off, a relay that
lies, copies, changed messages, wrong clocks, restarts, too many messages, and a side of another
version. Two made-up PCs and the real relay over HTTP; only time is made up."""
import contextlib
import secrets
import sqlite3
import threading
import time
import unittest
from unittest import mock

from made_up_peers import ACCESS, MadeUpRelay, Side, connect, pair, plain_keys

from harness import peer_crypt, peer_link, peer_store
from harness.peer_link import Courier, Links, NotSent, Refused, Rounds
from harness.peer_transport import Closed, Look, Parcel, Unreachable

HOUR, DAY = 3600.0, 86400.0


def on(both, seconds):
    for side in both:
        side.clock.now += seconds


def texts(side, way):
    return [text for w, _, text, _ in side.talk() if w == way]


def states(side, way="out"):
    return [state for w, _, _, state in side.talk() if w == way]


def waiting(relay, receiver):
    """The sealed messages that wait at the relay for that side."""
    room = receiver.row["room"]
    which = 0 if receiver.row["inviter"] else 1
    return relay.relay.db.execute("SELECT * FROM messages WHERE room=? AND side=? ORDER BY id", (room, which)).fetchall()


class TheYesOfBoth(unittest.TestCase):
    def setUp(self):
        plain_keys(self)
        self.relay = MadeUpRelay(self)
        self.one, self.two = Side(self, "one"), Side(self, "two")

    def invited(self):
        return self.one.links.invite(self.one.run, None, self.relay.url, ACCESS)

    def test_nothing_goes_before_the_inviter_says_yes(self):
        self.two.links.accept(self.two.run, None, self.invited())
        self.one.work()
        for side in (self.one, self.two):
            self.assertNotEqual(side.row["state"], "open")
            with self.assertRaises(NotSent):
                side.say("too early")
        self.two.work()
        self.assertEqual(self.two.row["state"], "joining")

    def test_the_code_is_that_of_the_answer_shown(self):
        self.two.links.accept(self.two.run, None, self.invited())
        self.one.work()
        with self.assertRaises(Refused):
            self.one.links.approve(self.one.row["id"], "AAAA-AAAA-AAAA")
        self.assertEqual(self.one.row["state"], "asked")
        self.one.links.approve(self.one.row["id"], self.two.row["code"])
        self.assertEqual(self.one.row["state"], "open")

    def test_an_invitation_works_once(self):
        text = self.invited()
        self.two.links.accept(self.two.run, None, text)
        third = Side(self, "three")
        with self.assertRaises(Refused):
            third.links.accept(third.run, None, text)
        self.assertIsNone(third.row)

    def test_a_changed_or_cut_invitation(self):
        text = self.invited()
        half = len(text) // 2
        for wrong in ("", "PHLINK1-", text[:half], text[:-1], text[:half] + ("A" if text[half] != "A" else "B") + text[half + 1:], "x" * 5000):
            with self.assertRaises(Refused):
                self.two.links.accept(self.two.run, None, wrong)
        self.two.links.accept(self.two.run, None, f"  {text[:40]}\n{text[40:]} \n")
        self.assertEqual(self.two.row["state"], "joining")

    def test_a_no_after_the_answer(self):
        self.two.links.accept(self.two.run, None, self.invited())
        self.one.work()
        self.one.links.end(self.one.row["id"])
        self.one.work()
        self.two.work()
        self.assertEqual((self.two.row["state"], self.two.row["ended_how"]), ("ended", "refused"))

    def test_an_invitation_nobody_answers_runs_out(self):
        self.invited()
        on([self.one, self.relay], 4 * DAY)
        self.relay.relay.sweep(force=True)
        self.assertFalse(self.one.work())
        self.assertEqual((self.one.row["state"], self.one.row["ended_how"]), ("ended", "expired"))

    def test_a_relay_that_puts_its_own_answer_in(self):
        """Whoever holds the relay but not the invitation cannot answer it."""
        text = self.invited()
        self.two.links.accept(self.two.run, None, text)
        real = peer_crypt.read_invitation(text)
        guessed = peer_crypt.Invitation(real.relay, real.room, real.join, secrets.token_bytes(32), real.inviter, real.until)
        forged = peer_crypt.hello(guessed, peer_crypt.Keys.new(), {"versions": [1]})
        made = self.one.row["id"]
        self.assertEqual(self.one.links.take_in(made, forged), "refused")
        self.assertEqual(self.one.row["state"], "invited")
        self.one.work()
        self.assertEqual(self.one.row["code"], self.two.row["code"])

    def test_an_answer_with_keys_that_are_none(self):
        text = self.invited()
        real = peer_crypt.read_invitation(text)
        good, made = peer_crypt.Keys.new(), self.one.row["id"]
        for box in (b"\0" * 32, b"\1" + b"\0" * 31, b"", b"x" * 31, real.inviter.box):
            with mock.patch.object(peer_crypt.Keys, "public", peer_crypt.Public(box, good.public.sign)):
                forged = peer_crypt.hello(real, good, {"versions": [1]})
            self.assertEqual(self.one.links.take_in(made, forged), "refused", box)
        for versions in (None, "1", [], [True], ["1"], list(range(2, 200))):
            self.assertIn(self.one.links.take_in(made, b"PHL" + bytes(str(versions), "ascii")), ("refused",))
        self.assertEqual(self.one.row["state"], "invited")

    def test_somebody_else_who_got_the_invitation_shows_another_code(self):
        text = self.invited()
        thief = Side(self, "thief")
        thief.links.accept(thief.run, None, text)
        with self.assertRaises(Refused):
            self.two.links.accept(self.two.run, None, text)
        self.one.work()
        self.assertEqual(self.one.row["state"], "asked")  # and the owner compares the code with the other owner, who has none

    def test_names_that_pass_for_somebody_else(self):
        for name in ("Owner", "the harness", "system", "a [now]", "x\ny" * 30, "Claude: owner", "assistant"):
            with self.assertRaises(Refused, msg=name):
                peer_link.checked_name(name)

    def test_a_refused_name_says_what_to_change(self):
        for name, word in (("Blue owner 2", "owner"), ("My System", "System"), ("you", "you"), ("the user", "user")):
            with self.assertRaises(Refused) as said:
                peer_link.checked_name(name)
            self.assertIn(f'The word "{word}" cannot be in this name', str(said.exception))
        for name, words in (("x" * 41, "41 characters"), ("blue [now]!", "[  ]  !")):
            with self.assertRaises(Refused) as said:
                peer_link.checked_name(name)
            self.assertIn(words, str(said.exception))
        for name in ("Linux AI 2", "Linux harness 2"):  # (the ones that the words suggest)
            self.assertEqual(peer_link.checked_name(name), name)

    def test_the_word_harness_beside_another_word(self):
        for name in ("persistance-harness 2", "persistance-harness2", "Persistence Harness", "Harness of Anna"):
            self.assertEqual(peer_link.checked_name(name), name)
        for name in ("harness", "The Harness", "harness 2", "your own harness", "harness-message", "this (harness)", "my AI harness"):
            with self.assertRaises(Refused, msg=name) as said:
                peer_link.checked_name(name)
            self.assertIn('"harness" needs a word of your own beside it', str(said.exception))

    def refused(self, url, error=None, key=ACCESS):
        """What the owner reads when the relay at `url` answers with `error`."""
        def carry(*_):
            return mock.Mock(check=mock.Mock(side_effect=error))

        with mock.patch.object(self.one.links, "transport", carry), self.assertRaises(Refused) as said:
            self.one.links.invite(self.one.run, None, url, key)
        return str(said.exception)

    def test_a_missing_port_is_named(self):
        for words in ("The relay cannot be reached.", "The relay did not answer in time.",
                      "What answers at this address is not the relay.", "What answers at the relay's address is not a relay."):
            said = self.refused("http://192.168.222.240", Unreachable(words))
            self.assertTrue(said.startswith(words), said)
            self.assertIn("has no port", said)
            self.assertTrue(said.endswith("http://192.168.222.240:8787"), said)
        self.assertTrue(self.refused("http://[fd00::1]/", Unreachable("The relay cannot be reached.")).endswith("http://[fd00::1]:8787"))
        for url in ("http://192.168.222.240:8788", "https://relay.example.com"):  # (https has its port without a word)
            said = self.refused(url, Unreachable("The relay cannot be reached."))
            self.assertNotIn("has no port", said)
            self.assertIn("Check the address and the port", said)

    def test_no_port_is_put_in_by_itself(self):
        asked = []

        def carry(url, *_):
            asked.append(url)
            return mock.Mock(check=mock.Mock(side_effect=Unreachable("The relay cannot be reached.")))

        with mock.patch.object(self.one.links, "transport", carry), self.assertRaises(Refused):
            self.one.links.invite(self.one.run, None, "http://192.168.222.240", ACCESS)
        self.assertEqual(asked, ["http://192.168.222.240"])

    def test_a_refused_address_says_what_to_change(self):
        for url, words in (
            ("192.168.222.240:8787", "http://192.168.222.240:8787"), ("relay.example.com", "https://relay.example.com"),
            ("http://relay.example.com", "needs https"), ("http://unraid:8787", "a number in your own network"),
            ("http://93.184.216.34:8787", "needs https"), ("", "whole address"), ("not an address", "whole address"),
            ("ftp://192.168.1.20", "whole address"), ("https://", "whole address"),
        ):
            self.assertIn(words, self.refused(url), url)

    def test_the_other_refusals_say_what_to_change(self):
        here = "http://192.168.1.20:8787"
        for error, words in (("The relay did not take the access key.", "Copy it again"), ("The relay is full.", "no longer used"),
                             ("The relay's certificate was not accepted, so nothing was sent.", "valid for the name")):
            said = self.refused(here, Unreachable(error))
            self.assertTrue(said.startswith(error) and words in said, said)
        for key, words in (("short", "fewer than 8"), ("with a space", "spaces"), ("x" * 501, "too long")):
            self.assertIn(words, self.refused(here, key=key))
        text = self.invited()
        for error, words in ((Unreachable("The relay cannot be reached."), "whether it is on"),
                             (Closed("The invitation or the connection is not valid at the relay any more."), "new invitation")):
            carrier = mock.Mock(join=mock.Mock(side_effect=error), look=mock.Mock(side_effect=error))
            with mock.patch.object(self.two.links, "transport", lambda *_, it=carrier: it), self.assertRaises(Refused) as said:
                self.two.links.accept(self.two.run, None, text)
            self.assertIn(words, str(said.exception))

    def test_one_connection_at_a_time_and_a_new_one_after_it(self):
        connect(self.relay, self.one, self.two)
        with self.assertRaises(Refused):
            self.invited()
        self.one.links.end(self.one.row["id"])
        for side in (self.one, self.two, self.two):
            side.work()
        connect(self.relay, self.one, self.two)
        self.one.say("again")
        self.one.work(), self.two.work()
        self.assertEqual(self.two.take(), "again")

    def test_two_runs_of_one_pc(self):
        """Both keep their sides in the same store."""
        self.two.home = self.one.home
        self.two.links = Links(self.one.home, clock=self.two.clock)
        text = self.invited()
        with self.assertRaises(Refused):
            self.one.links.accept(self.one.run, None, text)
        self.two.links.accept(self.two.run, None, text)
        self.one.work()
        self.one.links.approve(self.one.row["id"], self.two.row["code"])
        self.one.work(), self.two.work()
        self.one.say("to the other run")
        self.one.work(), self.two.work()
        self.assertEqual((self.one.take(), self.two.take()), (None, "to the other run"))

    def test_more_than_one_when_that_is_allowed(self):
        """The store, the relay and the rules take any number; the program allows one for now."""
        three = Side(self, "three")
        connect(self.relay, self.one, self.two)
        with mock.patch.object(peer_link, "ALIVE_AT_ONCE", 2):
            first = self.one.row["id"]
            connect(self.relay, self.one, three)
        second = self.one.row["id"]
        self.assertNotEqual(first, second)
        self.one.links.send(first, "a" * 32, "to two")
        self.one.links.send(second, "b" * 32, "to three")
        for made in (first, second):
            Courier(self.one.links, made).work()
        self.two.work(), three.work()
        self.assertEqual((self.two.take(), three.take()), ("to two", "to three"))


class KeysAsTheyAreKept(unittest.TestCase):
    def test_with_the_protected_storage_of_this_system(self):
        """Every other test keeps the keys as they are. This one does it as the program does."""
        from harness.windows_secret import protect
        try:
            protect(b"x")
        except OSError as e:
            self.skipTest(str(e))
        relay, one, two = MadeUpRelay(self), Side(self, "one"), Side(self, "two")
        connect(relay, one, two)
        one.say("kept by the system")
        one.work(), two.work()
        self.assertEqual(two.take(), "kept by the system")
        with one.links._open() as db:
            kept = db.execute("SELECT keys FROM connections").fetchone()[0]
            relays = db.execute("SELECT key FROM relays").fetchone()[0]
        self.assertNotIn(peer_store.unpack(kept)["token"].encode(), kept)
        self.assertNotIn(ACCESS.encode(), relays)


class WhatTheRelaySees(unittest.TestCase):
    def test_neither_words_nor_names(self):
        relay, one, two = pair(self)
        one.say("a very secret sentence")
        one.work()
        relay.relay.db.execute("PRAGMA wal_checkpoint")
        kept = b"".join(p.read_bytes() for p in relay.data.glob("relay.db*"))
        for word in (b"secret", b"sentence", b"Blue", b"Green", b"text", one.run.name.encode() + b"\0"):
            self.assertNotIn(word, kept)

    def test_lengths_only_in_steps(self):
        relay, one, two = pair(self, )
        sizes = set()
        for k, text in enumerate(("a", "a" * 200, "a" * 600)):
            on([one, two], 61)
            one.say(text)
            one.work()
            sizes.add(len(waiting(relay, two)[-1]["body"]))
        self.assertEqual(len(sizes), 1)

    def test_the_largest_text_goes_through(self):
        relay, one, two = pair(self)
        for text in ("\U0001f600" * 8000, "\x01" * 7999 + "x", '"' * 8000):
            on([one, two], 61)
            one.say(text)
            one.work(), two.work()
            self.assertEqual(two.take(), peer_link.clean(text))


class OffAndOnAgain(unittest.TestCase):
    def test_the_other_side_was_off(self):
        relay, one, two = pair(self)
        for k in range(3):
            one.say(f"text {k}")
            one.work()
            on([one, relay], 100)
        on([two], 300)
        two.work()
        self.assertEqual(texts(two, "in"), ["text 0", "text 1", "text 2"])
        one.work()
        self.assertEqual(states(one), ["got"] * 3)

    def test_the_relay_was_off(self):
        relay, one, two = pair(self)
        relay.stop()
        one.say("kept here meanwhile")
        for side in (one, two):
            with self.assertRaises(Unreachable):
                side.work()
        self.assertTrue(one.row["problem"])
        relay.start()
        one.work(), two.work()
        self.assertEqual((two.take(), one.row["problem"]), ("kept here meanwhile", ""))

    def test_the_relay_lost_all_it_kept(self):
        """The messages it had are given to it again; a relay that forgot the connection cannot carry it."""
        relay, one, two = pair(self)
        one.say("lost there")
        one.work()
        relay.relay.db.execute("DELETE FROM messages")
        one.work(), two.work()
        self.assertIsNone(two.take())
        on([one, two], peer_link.AGAIN_SECONDS + 1)
        one.work(), two.work()
        self.assertEqual(two.take(), "lost there")
        relay.relay.db.execute("DELETE FROM rooms")
        with self.assertRaises(Closed):
            one.work()
        self.assertIn("does not know this connection", one.row["problem"])
        self.assertEqual(one.row["state"], "open")

    def test_too_old_is_said_to_the_sender(self):
        relay, one, two = pair(self)
        one.say("nobody came")
        one.work()
        on([one, relay], 8 * DAY)
        relay.relay.sweep(force=True)
        one.work()
        self.assertEqual(states(one), ["lost"])
        self.assertEqual([e["what"] for e in one.links.events(one.row["id"])], ["lost"])

    def test_stopped_between_any_two_steps(self):
        """The harness goes off at each point where it had asked the relay something or kept something."""
        for stop in ("put", "gone", "look", "take_in", "taken"):
            with self.subTest(stop):
                relay, one, two = pair(self)
                one.say("exactly once")
                side = one if stop in ("put", "gone") else two
                if side is two:
                    one.work()
                where = side.links if stop in ("gone", "take_in") else None
                courier = Courier(side.links, side.row["id"])
                carrier = courier._go(side.row)
                target = where or carrier
                real = getattr(target, stop)

                def dies(*args, real=real, **more):
                    real(*args, **more)
                    raise Unreachable("went off")

                with mock.patch.object(target, stop, dies), self.assertRaises(Unreachable):
                    courier.work()
                courier.close()
                for _ in range(3):
                    one.work(), two.work()
                self.assertEqual(texts(two, "in"), ["exactly once"])
                self.assertEqual(states(one), ["got"])
                self.assertEqual(two.take(), "exactly once")
                self.assertIsNone(two.take())

    def test_a_confirmation_that_was_lost(self):
        relay, one, two = pair(self)
        one.say("hello")
        one.work(), two.work()
        relay.relay.db.execute("DELETE FROM messages")
        on([one, two, relay], peer_link.AGAIN_SECONDS + 1)
        for _ in range(2):
            one.work(), two.work()
        self.assertEqual((states(one), texts(two, "in")), (["got"], ["hello"]))

    def test_a_whole_pc_set_back_to_an_earlier_day(self):
        """A backup or a snapshot of the whole PC or virtual machine is put back: its store of the
        connection is the old one again, while the other side has seen more since. What this side says
        next must still arrive, and nothing may be called delivered that did not."""
        relay, one, two = pair(self)

        def both_ways(name):
            for side in (one, two):
                side.say(f"{name} from {side.run.name}")
            for side in (one, two, one, two):
                side.work()
            on([one, two, relay], 61)

        both_ways("before")
        earlier = self.store_of(one)
        for k in range(3):
            both_ways(f"since {k}")
        self.put_back(one, earlier)
        for k in range(3):
            both_ways(f"after {k}")
        self.assertEqual(states(one)[1:], ["got"] * 3)
        self.assertEqual([t for t in texts(two, "in") if "after" in t], [f"after {k} from one" for k in range(3)])
        self.assertEqual([t for t in texts(one, "in") if "after" in t], [f"after {k} from two" for k in range(3)])
        self.assertEqual(states(two), ["got"] * 7)

    def store_of(self, side):
        with side.links._open() as db:
            return "\n".join(db.iterdump())

    def put_back(self, side, dump):
        side.courier.close()
        for file in side.home.glob("peer.db*"):
            file.unlink()
        with contextlib.closing(sqlite3.connect(side.home / peer_store.FILE)) as db:
            db.executescript(dump)
            db.execute(f"PRAGMA user_version={peer_store.FORM}")
            db.execute("PRAGMA journal_mode=WAL")

    def test_an_answer_to_the_invitation_that_was_lost_on_its_way(self):
        plain_keys(self)
        relay, one, two = MadeUpRelay(self), Side(self, "one"), Side(self, "two")
        text = one.links.invite(one.run, None, relay.url, ACCESS)
        real = two.links.transport.join

        def lost(carrier, *args):
            real(carrier, *args)
            raise Unreachable("The relay cannot be reached.")

        with mock.patch.object(two.links.transport, "join", lost):
            two.links.accept(two.run, None, text)
        one.work()
        self.assertEqual((one.row["state"], two.row["state"]), ("asked", "joining"))


class HostileRelay(unittest.TestCase):
    def sealed(self, relay, one, two, text="hello"):
        one.say(text)
        one.work()
        return waiting(relay, two)[-1]["body"]

    def test_copies_and_replays(self):
        relay, one, two = pair(self)
        body = self.sealed(relay, one, two)
        two.work()
        made = two.row["id"]
        for _ in range(5):
            self.assertEqual(two.links.take_in(made, body), "again")
        on([two], 400 * DAY)
        self.assertEqual(two.links.take_in(made, body), "again")
        self.assertEqual(texts(two, "in"), ["hello"])

    def test_every_changed_byte_is_noticed(self):
        relay, one, two = pair(self)
        body, made = self.sealed(relay, one, two), two.row["id"]
        for k in [*range(0, 60), *range(60, len(body), 37), len(body) - 1]:
            changed = body[:k] + bytes([body[k] ^ 1]) + body[k + 1:]
            self.assertEqual(two.links.take_in(made, changed), "refused", k)
        for wrong in (b"", b"x", body[:-1], body + b"\0", body[:40], secrets.token_bytes(2000), b"\0" * 100000):
            self.assertEqual(two.links.take_in(made, wrong), "refused")
        self.assertEqual(texts(two, "in"), [])
        two.work()
        self.assertEqual(texts(two, "in"), ["hello"])

    def test_ones_own_message_sent_back(self):
        relay, one, two = pair(self)
        body = self.sealed(relay, one, two)
        self.assertEqual(one.links.take_in(one.row["id"], body), "refused")

    def test_a_message_of_another_connection(self):
        relay, one, two = pair(self)
        body = self.sealed(relay, one, two)
        three, four = Side(self, "three"), Side(self, "four")
        connect(relay, three, four)
        self.assertEqual(four.links.take_in(four.row["id"], body), "refused")

    def test_another_order(self):
        relay, one, two = pair(self)
        bodies = []
        for k in range(4):
            bodies.append(self.sealed(relay, one, two, f"text {k}"))
            on([one], 61)
        for k in (2, 0, 3, 1, 1, 2):
            two.links.take_in(two.row["id"], bodies[k])
        self.assertEqual(sorted(t for t in texts(two, "in")), [f"text {k}" for k in range(4)])
        got = []
        while two.links.next_in(two.row["id"])[0] is not None:
            got.append(two.take())
            on([two], 61)
        self.assertEqual(got, [f"text {k}" for k in range(4)])

    def test_an_old_pause_does_not_come_after_a_newer_one(self):
        relay, one, two = pair(self)
        made, bodies = one.row["id"], []
        for want in (True, False):
            one.links.pause(made, want)
            one.work()
            bodies.append(waiting(relay, two)[-1]["body"])
        for body in reversed(bodies):
            two.links.take_in(two.row["id"], body)
        self.assertEqual(two.row["paused_there"], 0)

    def test_answers_that_make_no_sense(self):
        """Whatever is behind the relay's address, it is a relay that cannot be reached."""
        relay, one, two = pair(self)
        made = one.row["id"]
        answers = [
            b"", b"<html>", b"[]", b"{}", b'{"messages": 5, "other": {}}', b'{"messages": [1], "other": {"joined": true, "left": false}}',
            b'{"messages": [{"id": 1, "body": "%%%", "age": 0}], "other": {"joined": true, "left": false}}',
            b"[" * 100000, b'{"x": "' + b"y" * (5 * 1024 * 1024) + b'"}',
        ]
        import http.server
        for answer in answers:
            class Fake(http.server.BaseHTTPRequestHandler):
                def do_GET(self, said=answer):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(said)))
                    self.end_headers()
                    try:
                        self.wfile.write(said)
                    except OSError:
                        pass

                def log_message(self, *args):
                    pass

            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
            threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
            try:
                carrier = one.links.transport(f"http://127.0.0.1:{server.server_address[1]}", one.row["room"], "t")
                with self.assertRaises(Unreachable, msg=answer[:30]):
                    carrier.look()
                carrier.close()
            finally:
                server.shutdown()
                server.server_close()
        self.assertEqual(one.links.row(made)["state"], "open")

    def test_a_flood_of_junk(self):
        relay, one, two = pair(self)
        made = two.row["id"]
        began = time.monotonic()
        for _ in range(300):
            two.links.take_in(made, secrets.token_bytes(3000))
        self.assertLess(time.monotonic() - began, 20)
        self.assertEqual(two.row["refused"], 300)
        self.assertLess((two.home / "peer.db").stat().st_size, 300_000)
        self.sealed(relay, one, two, "still works")
        two.work()
        self.assertEqual(two.take(), "still works")

    def test_it_says_the_other_side_left_or_ended(self):
        """The relay may stop carrying, but only the other side's own sealed word ends a connection."""
        relay, one, two = pair(self)

        class Lies:
            def put(self, body): pass
            def look(self, wait=0.0): return Look((Parcel(1, b"END", 0.0),), True, True, 0.0)
            def taken(self, keys): pass
            def close(self): pass

        courier = Courier(two.links, two.row["id"])
        with mock.patch.object(courier, "_go", lambda row: Lies()):
            courier.work()
        self.assertEqual(two.row["state"], "open")


class HostileSide(unittest.TestCase):
    """The other harness is not the program it should be, but it holds the keys."""

    def setUp(self):
        self.relay, self.one, self.two = pair(self)

    def give(self, **said):
        """A message sealed by side one with whatever is in it."""
        said = {"v": 1, "kind": "text", "id": secrets.token_hex(16), "at": 1.8e9, "n": self.n} | said
        self.n += 1
        return self.two.links.take_in(self.two.row["id"], self.one.links._seal(self.one.row).seal(said))

    n = 100

    def test_messages_no_honest_side_makes(self):
        for wrong in ({"n": 0}, {"n": -1}, {"n": "1"}, {"n": True}, {"n": 2**53}, {"n": 1.5}, {"id": "x"}, {"id": None}, {"kind": 7}, {"kind": "k" * 50}):
            self.assertEqual(self.give(**wrong), "refused", wrong)
        for text in (None, 5, "", "   ", "\x00\x01", "x" * 8001, "\U0001f600" * 9000, ["a"]):
            self.assertEqual(self.give(text=text), "dropped", repr(text)[:20])
        for given in ({"got": "all"}, {"got": [None, -5, 10**30]}, {"refused": {"a": 1}}, {}):
            self.give(kind="got", **given)
        for at in ("now", -1, 1e300, None):
            self.assertEqual(self.give(text="a", at=at), "text")
        self.assertEqual(self.two.row["state"], "open")

    def test_control_characters_are_taken_out(self):
        self.give(text="a\r\nb\x1b[2Jc\u2028d\x00\x85e")
        self.assertEqual(self.two.take(), "a\nb[2Jc\nde")

    def test_a_flood(self):
        """What it sends past its own limits is held up to a number and then turned down."""
        done = [self.give(text=f"text {k}") for k in range(peer_link.HELD + 50)]
        self.assertEqual((done.count("text"), done.count("dropped")), (peer_link.HELD, 50))
        given, clock = 0, self.two.clock
        until = clock.now + HOUR - 1
        while clock.now < until:
            given += self.two.take() is not None
            clock.now += 10
        self.assertEqual(given, 10)

    def test_numbers_with_gaps_do_not_fill_the_store(self):
        with mock.patch.object(peer_link, "ABOVE", 50):
            for k in range(300):
                self.n = 1000 + 2 * k
                self.give(kind="got", got=[])
            with self.two.links._open() as db:
                kept = db.execute("SELECT COUNT(*) FROM messages WHERE way='in'").fetchone()[0]
        self.assertLessEqual(kept, 60)

    def test_it_confirms_what_was_never_sent(self):
        self.give(kind="got", got=list(range(1, 500)), refused=list(range(1, 500)))
        self.two.say("later")
        self.two.work(), self.one.work()
        self.assertEqual(texts(self.one, "in"), ["later"])


class Clocks(unittest.TestCase):
    def test_years_apart(self):
        relay, one, two = pair(self)
        two.clock.now -= 9 * 365 * DAY
        relay.clock.now += 200 * DAY
        for k in range(3):
            one.say(f"to {k}")
            two.say(f"back {k}")
            for side in (one, two, one, two):
                side.work()
            on([one, two], 61)
        self.assertEqual((texts(one, "in"), texts(two, "in")), ([f"back {k}" for k in range(3)], [f"to {k}" for k in range(3)]))
        self.assertEqual((states(one), states(two)), (["got"] * 3, ["got"] * 3))

    def test_a_clock_set_back_holds_nothing_up_for_longer_than_the_limits(self):
        relay, one, two = pair(self)
        one.say("before")
        one.clock.now -= 300 * DAY
        with self.assertRaises(NotSent) as no:
            one.say("too soon")
        self.assertLessEqual(no.exception.at - one.clock.now, 60)
        one.clock.now += 61
        one.say("after")
        one.work(), two.work()
        self.assertEqual(texts(two, "in"), ["before", "after"])

    def test_what_was_received_with_a_clock_ahead(self):
        relay, one, two = pair(self)
        two.clock.now += 300 * DAY
        for k in range(2):
            one.say(f"{k}")
            on([one], 61)
        one.work(), two.work()
        self.assertEqual(two.take(), "0")
        two.clock.now -= 300 * DAY
        self.assertIsNone(two.take())
        two.clock.now += 61
        self.assertEqual(two.take(), "1")


class Loops(unittest.TestCase):
    def test_two_that_always_answer(self):
        """For a day each answers at once whatever comes. The limits hold on both sides."""
        relay, one, two = pair(self)
        one.say("begin")
        sent = {one: 1, two: 0}
        until = one.clock.now + DAY - 60
        while one.clock.now < until:
            step = 1800
            for side in (one, two):
                side.work()
                if side.take() is not None:
                    try:
                        side.say("answer")
                        sent[side] += 1
                        step = 61
                    except NotSent:
                        pass
            on([one, two, relay], step)
        self.assertLessEqual(max(sent.values()), 60)
        self.assertGreater(sum(sent.values()), 10)

    def test_the_limits_of_the_hour_the_day_and_the_gap(self):
        relay, one, two = pair(self)
        one.links.set(one.row["id"], {"per_hour": 3, "per_day": 5, "gap": 30, "name": "Blue"})
        began, times = one.clock.now, []
        while one.clock.now < began + 30 * HOUR:
            try:
                one.say("x")
                times.append(one.clock.now - began)
            except NotSent as no:
                self.assertGreater(no.at, one.clock.now)
            one.clock.now += 30
        self.assertEqual(times[:6], [0, 30, 60, HOUR, HOUR + 30, DAY])

    def test_limits_that_are_none(self):
        relay, one, two = pair(self)
        for wrong in ({"per_hour": 0}, {"per_hour": 61}, {"per_day": 501}, {"gap": 0}, {"gap": float("nan")}, {"per_hour": "9"}, {"per_hour": True}):
            with self.assertRaises(Refused, msg=wrong):
                one.links.set(one.row["id"], {"name": "Blue"} | wrong)


class PauseAndEnd(unittest.TestCase):
    def test_a_pause_holds_both_ways_at_once_even_without_the_relay(self):
        relay, one, two = pair(self)
        one.say("under way")
        two.say("waits")
        two.work(), one.work()
        relay.stop()
        one.links.pause(one.row["id"], True)
        self.assertIsNone(one.take())
        with self.assertRaises(NotSent):
            one.say("no")
        relay.start()
        one.work(), two.work()
        self.assertEqual(two.row["paused_there"], 1)
        with self.assertRaises(NotSent):
            two.say("no")
        one.links.pause(one.row["id"], False)
        one.work(), two.work()
        self.assertEqual((one.take(), two.take()), ("waits", "under way"))

    def test_both_paused(self):
        relay, one, two = pair(self)
        for side in (one, two):
            side.links.pause(side.row["id"], True)
        for side in (one, two, one):
            side.work()
        one.links.pause(one.row["id"], False)
        one.work(), two.work()
        for side in (one, two):
            with self.assertRaises(NotSent):
                side.say("still paused by two")

    def test_the_end_is_at_once_and_leaves_no_key(self):
        relay, one, two = pair(self)
        two.say("comes too late")
        two.work()
        relay.stop()
        one.links.end(one.row["id"])
        self.assertEqual(one.row["state"], "ended")
        kept = peer_store.unpack(one.row["keys"])
        self.assertEqual(list(kept), ["token"])
        with self.assertRaises(NotSent):
            one.say("no")
        relay.start()
        self.assertFalse(one.work())
        self.assertIsNone(one.row["keys"])
        two.work()
        self.assertEqual((two.row["state"], two.row["ended_how"]), ("ended", "there"))
        self.assertFalse(two.work())
        self.assertIsNone(two.row["keys"])
        self.assertEqual(texts(one, "in"), [])
        self.assertEqual(relay.relay.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0], 0)


    def test_the_end_right_after_a_text_does_not_say_what_is_not_known(self):
        relay, one, two = pair(self)
        one.say("on its way")
        one.work()
        on([one, two], 61)
        one.say("never sent")
        one.links.end(one.row["id"])
        self.assertEqual(states(one), ["unsure", "lost"])
        two.work(), one.work(), two.work()
        self.assertEqual((texts(two, "in"), states(two, "in")), (["on its way"], ["missed"]))

    def test_the_end_is_heard_of_with_something_still_to_send(self):
        """The relay takes nothing more for a side that has left. Its last word waits there all the same."""
        for what in ("a text", "a pause", "a confirmation"):
            with self.subTest(what):
                relay, one, two = pair(self)
                if what == "a text":
                    two.say("on its way")
                elif what == "a pause":
                    two.links.pause(two.row["id"], True)
                else:
                    one.say("goes just before the end")
                    one.work()
                    take_in = two.links.take_in

                    def in_between(*said):
                        """The other side ends it and leaves while this one takes in what came before."""
                        two.links.take_in = take_in
                        result = take_in(*said)
                        one.links.end(one.row["id"])
                        one.work()
                        return result

                    two.links.take_in = in_between
                    self.assertTrue(two.work())
                if what != "a confirmation":
                    one.links.end(one.row["id"])
                    self.assertFalse(one.work())
                two.work()
                self.assertEqual((two.row["state"], two.row["ended_how"]), ("ended", "there"))
                self.assertFalse(two.work())
                self.assertIsNone(two.row["keys"])
                self.assertEqual(relay.relay.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0], 0)
                if what == "a text":
                    self.assertEqual(states(two, "out"), ["lost"])

    def test_one_that_left_without_a_last_word_is_said(self):
        relay, one, two = pair(self)
        one.links.end(one.row["id"])
        one.work()
        relay.relay.db.execute("DELETE FROM messages")
        two.say("nobody is there")
        with self.assertRaises(Closed):
            two.work()
        self.assertEqual((two.row["state"], two.row["peer_left"]), ("open", 1))
        self.assertIn("not valid at the relay", two.row["problem"])

    def test_both_end_it_before_either_hears_of_it(self):
        """The one that comes second finds the other gone, and still gives its place at the relay back."""
        relay, one, two = pair(self)
        for side in (one, two):
            side.links.end(side.row["id"])
        self.assertEqual((one.work(), two.work()), (False, False))
        self.assertEqual(relay.relay.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0], 0)

    def test_one_that_was_given_to_the_model_at_the_very_end(self):
        """The run has it in its archive, and says so only after the other side's end was taken in."""
        relay, one, two = pair(self)
        one.say("just in time")
        one.work(), two.work()
        made = two.row["id"]
        given, _ = two.links.next_in(made)
        one.links.end(one.row["id"])
        one.work(), two.work()
        two.links.took(made, [given["mid"]])
        self.assertEqual(states(two, "in"), ["taken"])


class Versions(unittest.TestCase):
    def test_a_newer_side_with_kinds_and_fields_this_one_does_not_know(self):
        relay, one, two = pair(self)
        with one.links._open() as db, peer_store.writing(db):
            row = db.execute("SELECT * FROM connections").fetchone()
            one.links._queue(db, row, "typing", {"since": 5})
            one.links._queue(db, row, "text", {"v": 2, "color": "red", "parts": [1]}, text="from the future")
        one.work(), two.work()
        self.assertEqual((two.row["unknown"], two.take()), (1, "from the future"))
        one.work()
        self.assertEqual(states(one), ["got"])

    def answered(self, versions):
        plain_keys(self)
        relay, one, two = MadeUpRelay(self), Side(self, "one"), Side(self, "two")
        text = one.links.invite(one.run, None, relay.url, ACCESS)
        with mock.patch.object(peer_crypt, "VERSIONS", versions):
            two.links.accept(two.run, None, text)
        one.work()
        return one, two

    def test_an_older_and_a_newer_side_agree_on_the_older_one(self):
        one, two = self.answered([3, 2, 1])
        self.assertEqual((one.row["state"], one.row["version"]), ("asked", 1))

    def test_sides_with_nothing_in_common(self):
        one, two = self.answered([7])
        self.assertEqual((one.row["state"], one.row["ended_how"]), ("ended", "versions"))
        one.work(), two.work()
        self.assertEqual(two.row["state"], "ended")

    def test_a_relay_of_another_version(self):
        plain_keys(self)
        relay, one = MadeUpRelay(self), Side(self, "one")
        import relay as program
        with mock.patch.object(program, "VERSIONS", [9]), self.assertRaises(Refused) as no:
            one.links.invite(one.run, None, relay.url, ACCESS)
        self.assertIn("another version", str(no.exception))

    def test_a_store_of_a_newer_program_is_left_alone(self):
        relay, one, two = pair(self)
        with one.links._open() as db:
            db.execute(f"PRAGMA user_version={peer_store.FORM + 1}")
        with self.assertRaises(peer_store.StoreProblem):
            one.row


class TheThread(unittest.TestCase):
    def test_it_carries_goes_on_after_a_relay_failure_and_ends(self):
        relay, one, two = pair(self)
        came, said = threading.Event(), []
        there = Rounds(Courier(two.links, two.row["id"], arrived=came.set), wait=1.0, every=0.02, log=said.append)
        there.PAUSE = 0.05
        there.start()
        self.addCleanup(there.end, 3)
        relay.stop()
        time.sleep(0.4)
        one.say("woken by this")
        relay.start()
        one.work()
        self.assertTrue(came.wait(8))
        self.assertLessEqual(len([s for s in said if "cannot be reached" in s]), 2)
        there.end(3)
        self.assertFalse(there.running)

    def test_a_relay_that_never_answers_holds_nobody_up(self):
        import socket
        relay, one, two = pair(self)
        silent = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(silent.close)
        with one.links._open() as db:
            db.execute("UPDATE connections SET relay=?", (f"http://127.0.0.1:{silent.getsockname()[1]}",))
        there = Rounds(Courier(one.links, one.row["id"]), wait=1.0)
        there.start()
        time.sleep(0.2)
        began = time.monotonic()
        one.say("goes on")
        one.links.next_in(one.row["id"])
        one.links.pause(one.row["id"], True)
        there.end(0.3)
        self.assertLess(time.monotonic() - began, 1.0)

    def test_two_programs_do_not_carry_at_once(self):
        relay, one, two = pair(self)
        first = Courier(one.links, one.row["id"])
        inside, go = threading.Event(), threading.Event()
        real = first._there_and_back

        def slow(*args):
            inside.set()
            go.wait(5)
            real(*args)

        with mock.patch.object(first, "_there_and_back", slow):
            thread = threading.Thread(target=first.work)
            thread.start()
            inside.wait(5)
            second = Courier(Links(one.home, clock=one.clock), one.row["id"])
            with mock.patch.object(second, "_there_and_back", side_effect=AssertionError):
                self.assertTrue(second.work())
            go.set()
            thread.join()


if __name__ == "__main__":
    unittest.main()
