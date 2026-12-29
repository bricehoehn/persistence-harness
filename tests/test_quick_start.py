"""The servers of the pages begin without asking for this computer's name: where nobody answers that, HTTPServer waits
for many seconds (socketserver's own way does not ask)."""
import os
import socket
import unittest
from unittest.mock import patch

from app import front
from harness import claude_code_check
from ui import server


class TheyDoNotAsk(unittest.TestCase):
    def bound(self, kind):
        """The server as its own beginning binds it, without what it would answer with."""
        made = kind.__new__(kind)
        made.socket, made.server_address = socket.socket(), ("127.0.0.1", 0)
        self.addCleanup(made.socket.close)
        with patch("socket.getfqdn", side_effect=AssertionError("asked for the name")):
            made.server_bind()
        self.assertEqual((made.server_name, made.server_port), made.socket.getsockname())
        self.assertGreater(made.server_port, 0)
        return made

    def test_the_page_of_a_run(self):
        self.bound(server.WindowServer)

    def test_the_check_of_claude_code(self):
        self.bound(claude_code_check._StandIn)

    @unittest.skipUnless(os.name == "nt", "Windows' own setting")
    def test_the_page_of_the_app_keeps_its_address_to_itself(self):
        made = self.bound(front.Front)
        made.server_activate()
        self.assertEqual(made.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE), 1)
        with socket.socket() as other:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.assertRaises(OSError, other.bind, made.server_address)


if __name__ == "__main__":
    unittest.main()
