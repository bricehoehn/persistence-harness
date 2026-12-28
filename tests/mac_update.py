"""Use mock jobs exclusively. No launchctl, AI, network or real user files."""
import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import tempfile

import mac_window
from harness import power
from macos.setup_local import model


class Upgrade(unittest.TestCase):
    def test_active_or_unknown_run_prevents_handoff(self):
        page = Mock()
        server = Mock()
        server.managed_host.page.return_value = page
        page.runs.starting.working = False
        with patch.object(power, "running_lives") as living, tempfile.TemporaryDirectory() as folder, \
                patch.object(mac_window, "ROOT", Path(folder)):
            page.life.harness_alive.return_value = True
            self.assertFalse(mac_window.idle(server))
            page.life.harness_alive.return_value = False
            for value in (None, [Path("busy")]):
                living.return_value = value
                self.assertFalse(mac_window.idle(server))
            living.return_value = []
            self.assertTrue(mac_window.idle(server))
            page.runs.starting.working = True
            self.assertFalse(mac_window.idle(server))
            page.runs.starting.working = False
            (Path(folder) / "machine").mkdir()
            with patch.object(power.VmPaths, "at"), patch.object(power, "_machine_processes",
                  return_value=SimpleNamespace(absent=True)), patch.object(power, "supervisor_absent",
                  return_value=True), patch.object(power, "way_out_absent", return_value=False):
                self.assertFalse(mac_window.idle(server))

    def test_service_exchange(self):
        with patch.object(mac_window, "CONFIG", {"commit": "b"*40}), \
             patch.object(mac_window, "SOCKET") as path, patch.object(mac_window.socket, "socket") as socket, \
             patch.object(mac_window.subprocess, "run") as run:
            path.exists.return_value = True
            conn = socket.return_value.__enter__.return_value
            for old, reply, update in [(b'b'*40, None, False), (b'a'*40, b'N', False), (b'a'*40, b'Y', True)]:
                conn.makefile.return_value = io.BytesIO(old)
                conn.recv.return_value = reply
                run.return_value = SimpleNamespace(returncode=0, stdout=b"state = exited")
                self.assertEqual(mac_window.handover(), update)
                self.assertEqual(run.call_count, 2 if update else 0)
            conn.makefile.return_value = io.BytesIO(b"unexpected")
            with self.assertRaises(RuntimeError):
                mac_window.handover()

    def test_local_setup(self):
        for url in ("https://example.invalid/v1", "http://127.0.0.1:65536/v1", "http://127.0.0.1:80/v1?q=1"):
            with self.assertRaises(ValueError):
                model(dict(url=url, model="test", context=32768))


if __name__ == "__main__":
    unittest.main()
