"""Only synthetic channel data in a temporary directory."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from harness.peers import PeerError, Peers


class ChannelRemoval(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.a, self.b, self.c = (root / name for name in "abc")
        self.store = Peers(root / "channels", wait=0)

    def bodies(self, key):
        with closing(sqlite3.connect(self.store.file)) as db:
            return [row[0] for row in db.execute(
                "SELECT text FROM messages WHERE connection=? ORDER BY n", (key,)
            )]

    def test_only_after_both_are_gone(self):
        s, a, b, c = self.store, self.a, self.b, self.c
        ab, bc = s.connect(a, b), s.connect(b, c)
        s.put(ab, a, "1", "read", 1)
        s.taken(b, s.waiting(b))
        s.put(ab, b, "2", "waiting", 2)
        s.put(bc, c, "1", "unrelated", 3)
        self.assertEqual([m.text for m in s.waiting(a)], ["waiting"])
        s.end_all(a)
        s.end_all(a, deleted=True)
        s.end_all(a, deleted=True)
        self.assertEqual(self.bodies(ab), ["read", "waiting"])
        self.assertEqual([m.text for m in s.waiting(b)], ["unrelated"])
        # Resume after a restart. Reusing a folder must not inherit a retired channel.
        new = Peers(s.file.parent)
        ac = new.connect(a, c)
        new.put(ac, a, "1", "new", 4)
        new.end_all(b, deleted=True)
        self.assertEqual(self.bodies(ab), [])
        self.assertEqual(self.bodies(bc), ["unrelated"])
        self.assertEqual(self.bodies(ac), ["new"])
        with self.assertRaises(PeerError):
            new.put(ab, a, "1", "read", 1)

    def test_locked_and_retried_in_reverse_order(self):
        s, a, b = self.store, self.a, self.b
        s.end_all(a, deleted=True)
        self.assertFalse(s.file.exists())
        key = s.connect(a, b)
        s.put(key, b, "m", "text", 1)
        s.end_all(b, deleted=True)
        with closing(sqlite3.connect(s.file)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                s.end_all(a, deleted=True)
        self.assertEqual(self.bodies(key), ["text"])
        s.end_all(a, deleted=True)
        self.assertEqual(self.bodies(key), [])


if __name__ == "__main__":
    unittest.main()
