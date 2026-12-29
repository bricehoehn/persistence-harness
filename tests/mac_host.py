"""Host checks that never run a model, start a VM or signal a live process."""
import os
import socket
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from harness import power, place, run_prepare, health, cloud_day
from macos import launch, observations


@unittest.skipUnless(sys.platform == "darwin", "macOS only")
class Host(unittest.TestCase):
    def test_own_process(self):
        pid = os.getpid()
        current = power.identity(pid)
        self.assertIsNotNone(current)
        self.assertEqual(current[1], os.path.realpath(sys.executable))
        self.assertEqual(power._looked_at(pid), (current, True))
        self.assertTrue(power._command_line(pid))
        self.assertIn(pid, power.processes_named(current[1]))
        self.assertGreater(health.PcSampler().installed_ram_mib(), 0)
        self.assertGreater(health.PcSampler().process_memory(pid)["working_set_mib"], 0)
        self.assertGreater(cloud_day.since_start()[1], 0)

    def test_identify_only_one_loopback_listener(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            self.assertEqual(observations.model_server(port), os.getpid())
        with patch.object(observations, "sockets", return_value=[("::", port, 5), ("0.0.0.0", port, 6)]):
            self.assertIsNone(observations.model_server(port))
        with patch.object(observations, "sockets", side_effect=OSError):
            self.assertIsNone(observations.model_server(port))

    def test_no_false_absence(self):
        with patch.object(observations.psutil, "Process", side_effect=observations.psutil.AccessDenied()):
            self.assertEqual(power._looked_at(98765), (None, False))
        with patch.object(observations.psutil, "Process", side_effect=observations.psutil.NoSuchProcess(98765)):
            self.assertEqual(power._looked_at(98765), (None, True))

    def test_changed_identity_blocks_signal(self):
        task = Mock()
        with patch.object(observations.psutil, "Process", return_value=task), \
             patch.object(observations, "fingerprint", side_effect=[(49, "/app"), (50, "/app"), (49, "/other")]):
            self.assertEqual(power.end_process(123456, 49, ["/app"]), power._EXIT_UNCONFIRMED)
            self.assertEqual(power.end_process(123456, 49, ["/app"]), "not ours")
        task.kill.assert_not_called()

    def test_launch_inputs(self):
        for path in ("", "relative", "/", "/a/../b", "/a//b", "/a\nb", "/test/.", "//server/share"):
            self.assertFalse(launch.valid_location(path))
        self.assertTrue(launch.valid_location("/private/a b/é"))
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp).resolve()
            (parent / place.POINTER).write_text("./place.txt\n")
            self.assertEqual(place._pointed(parent), parent / "place.txt")
            (parent / place.POINTER).write_text("../place.txt\n")
            with self.assertRaises(place.PlaceError):
                place._pointed(parent)
            source, target = parent / "new", parent / "existing"
            source.mkdir()
            target.mkdir()
            with self.assertRaises(run_prepare.DraftConflict):
                run_prepare._publish(source, target)
            self.assertTrue(source.is_dir())
            self.assertTrue(target.is_dir())

    def test_emergency_arguments(self):
        path = Path("/private/Example & folder")
        self.assertEqual(launch.emergency(path), [sys.executable, "-m", "harness.power",
                                                  "--life", str(path), "emergency"])
        self.assertNotIn("--life", launch.emergency(None))


if __name__ == "__main__":
    unittest.main()
