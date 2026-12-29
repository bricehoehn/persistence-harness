"""Offline Windows VM checks. No real child, guest, model or network is used."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from app import machine
from vm import whpx

FAULT = b"warning: Ignoring request for interrupt vector 0\r\nWHPX: Unexpected VP exit code 4\r\n"


class WindowsVM(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.api = Mock()
        self.child = self.api.spawn.return_value
        self.child.wait.return_value = None
        self.child.alive.return_value = True
        self.output = FAULT

        def spawn(line, log, job):
            with open(log, "ab") as stream:
                stream.write(self.output)
            return self.child

        self.api.spawn.side_effect = spawn
        mask = patch.object(machine, "winproc", self.api, create=True)
        mask.start()
        self.addCleanup(mask.stop)
        # Stand-alone installer normally loads these Windows-only libraries.
        with patch.dict(sys.modules, winproc=self.api, msvcrt=Mock()), patch.object(sys, "path", sys.path[:]):
            self.builder = machine.builder()
        self.plan = self.builder.Build(self.root, self.root / "qemu", self.root / "test.iso", "", 47622)

    def test_all_windows_boot_paths(self):
        self.output = b""
        self.assertEqual(machine.trial(self.root), "")
        for args in (self.api.spawn.call_args.args[0], self.builder.installer_command(self.plan),
                     machine._command(self.root, self.root / "first.qcow2", 47622)):
            self.assertEqual(args[args.index("-accel") + 1], "whpx")
            self.assertEqual(args.count("-cpu"), 1)
            self.assertEqual(args[args.index("-cpu") + 1], "max,-vmx")
        ps = (Path(__file__).resolve().parents[1] / "vm/start.ps1").read_text(encoding="utf-8-sig")
        self.assertIn(f"@('-accel', 'whpx', '-cpu', '{whpx.CPU}')", ps)
        self.assertIn("@('-accel', 'tcg,thread=multi', '-cpu', 'max')", ps)

    def test_paused_trial_is_not_a_missing_windows_feature(self):
        with self.assertRaisesRegex(machine.MachineError, "VP exit code 4.*trial.log"):
            machine.trial(self.root)
        self.child.abort.assert_called_once()
        self.child.close.assert_called_once()
        self.api.k32.CloseHandle.assert_called_once()

    def test_previous_trial_does_not_poison_a_retry(self):
        (self.logs / "trial.log").write_bytes(FAULT)
        self.output = b"WHPX: accelerator is operational\r\n"
        self.assertEqual(machine.trial(self.root), "")

    def test_missing_accelerator_still_reports_a_prerequisite(self):
        self.output = b"failed to initialize whpx"
        self.child.wait.return_value = 1
        self.child.alive.return_value = False
        self.assertEqual(machine.trial(self.root), self.output.decode())
        self.child.abort.assert_not_called()

    def test_installer_does_not_wait_for_disk_stall(self):
        self.plan.work.mkdir()
        (self.plan.work / "clean.qcow2").touch()
        self.child.wait.side_effect = [None, AssertionError("waited after QEMU paused")]
        with self.assertRaisesRegex(self.builder.BuildError, "VP exit code 4.*install-qemu.log"):
            self.builder._run_installer(self.plan, lambda: False)
        self.child.abort.assert_called_once()
        self.child.close.assert_called_once()
        self.api.k32.CloseHandle.assert_called_once()

    def test_cancel_takes_precedence(self):
        self.plan.work.mkdir()
        (self.plan.work / "clean.qcow2").touch()
        with self.assertRaisesRegex(self.builder.BuildError, "Cancelled"):
            self.builder._run_installer(self.plan, lambda: True)
        self.child.abort.assert_called_once()

    def test_first_boot_checks_before_contacting_guest(self):
        guest = Mock(side_effect=AssertionError("tried SSH on paused guest"))
        with patch.object(machine.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
             patch.object(machine.subprocess, "run", return_value=Mock(returncode=0)), \
             self.assertRaisesRegex(machine.MachineError, "VP exit code 4.*first-start.log"):
            machine.first_start(self.root, 47622, guest=guest)
        self.child.abort.assert_called_once()
        self.child.close.assert_called_once()

    def test_clean_install_exit(self):
        self.output = b""
        self.child.wait.return_value = 0
        self.builder._run_installer(self.plan, lambda: False)
        self.child.abort.assert_not_called()
        self.child.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
