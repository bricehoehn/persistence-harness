"""Off by default: a run that is connected to no other AI is as it was before there was such a thing."""
import unittest

from made_up_peers import Loop, MadeUpRelay, Side, connect, plain_keys

from harness import peer, peer_store
from harness.model import say, text
from ui.life import Life


class ARunWithoutAConnection(unittest.TestCase):
    def setUp(self):
        self.side = Side(self, "alone")
        (self.side.run / "data").mkdir()
        (self.side.run / "life.toml").write_text('lock_settings = true\ndoor = "none"\n', "utf-8")
        self.loop = Loop(self, self.side)

    def lived(self):
        self.loop.step(say(text("I begin.")))
        self.loop.call("pause", minutes=5)
        self.loop.next_context()

    def test_the_model_has_nothing_of_it(self):
        self.lived()
        self.assertIsNone(self.loop.h.peer)
        self.assertEqual(set(self.loop.tools) & set(peer.TOOLS), set())
        rows = self.loop.h.db.execute("SELECT content FROM messages").fetchall()
        rows += self.loop.h.db.execute("SELECT system_json FROM contexts").fetchall()
        rows += [(str(self.loop.h.toolbox.definitions()),), (self.loop.h.description,)]
        for (said,) in rows:
            for word in ("other AI", "another AI", "Another AI", "link_send", "link_read"):
                self.assertNotIn(word, said)
        self.assertIn("link_send", self.loop.call("link_send", text="x"))  # what an unknown tool answers
        self.assertEqual(self.loop.items("peer_out"), [])

    def test_nothing_is_written_on_this_pc(self):
        self.lived()
        self.assertEqual(list(self.side.home.iterdir()), [])
        for mark in (peer.UNSENT, peer.TAKEN, peer.UNREAD, peer.OFFERED):
            self.assertIsNone(self.loop.h.store.get(mark), mark)

    def test_no_thread_and_no_request(self):
        import threading
        self.lived()
        self.assertEqual([t.name for t in threading.enumerate() if t.name.startswith("peer")], [])

    def test_the_page_shows_no_sort_for_it(self):
        self.lived()
        life = Life(life_folder=self.side.run)
        self.addCleanup(life.close)
        self.assertFalse(life._has_peer())

    def test_another_run_on_this_pc_may_have_one(self):
        plain_keys(self)
        relay, other, far = MadeUpRelay(self), Side(self, "other"), Side(self, "far")
        other.home = other.links._folder = self.side.home
        connect(relay, other, far)
        self.lived()
        self.assertIsNone(self.loop.h.peer)
        self.assertEqual(set(self.loop.tools) & set(peer.TOOLS), set())
        self.assertTrue((self.side.home / peer_store.FILE).is_file())


if __name__ == "__main__":
    unittest.main()
