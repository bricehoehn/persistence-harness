"""How a crash of the model's computer or of a run is told from a normal end.

No QEMU and no machine: a stand-in takes the place of the program that would be started."""
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import machine
from ui.life import Life
from vm import supervise

VP = b"qemu-system-x86_64.exe: WHPX: Unexpected VP exit code 4\r\n"


class Started:
    """Stands in for winproc.Process: what each wait() answers, in turn; the last one stays."""

    def __init__(self, *codes):
        self.codes, self.aborted, self.closed = list(codes), False, False
        self.pid, self.handle, self.waits = 4321, 0, 0

    def wait(self, _seconds=None):
        self.waits += 1
        if self.waits > 1000:           # what should have ended it did not: fail, do not hang
            raise AssertionError("waited for without end")
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]

    def alive(self):
        return not self.aborted and self.codes[-1] is None

    def abort(self):
        self.aborted = True

    kill = abort

    def close(self):
        self.closed = True


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def starts(self, module, process, said=b""):
        """Every program `module` starts is `process`, which writes `said`. Returns the lines."""
        lines = []

        def spawn(line, log, **_more):
            Path(log).parent.mkdir(parents=True, exist_ok=True)
            Path(log).write_bytes(said)
            lines.append(line)
            return process

        patcher = patch.object(module.winproc, "spawn", spawn)
        patcher.start()
        self.addCleanup(patcher.stop)
        return lines


class Trial(Folder):
    """app.machine.trial: whether Windows runs a machine here."""

    def test_still_running_is_good(self):
        process = Started(None)
        self.starts(machine, process, b"warning: Ignoring request for interrupt vector 0\r\n")
        self.assertEqual(machine.trial(self.root), "")
        self.assertTrue(process.aborted and process.closed)

    def test_vp_exit_is_a_crash_though_qemu_still_runs(self):
        # The guest is paused then, and QEMU itself goes on: only its words tell.
        process = Started(None)
        # It is no missing part of Windows either, so setup must not ask to switch one on.
        self.starts(machine, process, VP)
        with self.assertRaisesRegex(machine.MachineError, "Unexpected VP exit code 4.*trial.log"):
            machine.trial(self.root)
        self.assertTrue(process.aborted and process.closed)

    def test_vp_exit_with_an_exit(self):
        self.starts(machine, Started(1), VP)
        with self.assertRaisesRegex(machine.MachineError, "Unexpected VP exit code"):
            machine.trial(self.root)

    def test_vp_exit_in_other_words_or_long_ago_in_the_log(self):
        for said in (b"Unexpected VP exit code\r\n", VP + b"warning: something else\r\n" * 2000):
            self.starts(machine, Started(None), said)
            with self.assertRaisesRegex(machine.MachineError, "Unexpected VP exit code"):
                machine.trial(self.root)

    def test_another_end_gives_qemus_own_words(self):
        self.starts(machine, Started(1), b"whpx: no accelerator found\r\n")
        self.assertEqual(machine.trial(self.root), "whpx: no accelerator found")

    def test_a_silent_end_gives_the_code(self):
        self.starts(machine, Started(3))
        self.assertEqual(machine.trial(self.root), "it ended with 3")

    def test_it_cannot_be_started(self):
        with patch.object(machine.winproc, "spawn", side_effect=OSError(2, "not found")):
            self.assertIn("could not be started", machine.trial(self.root))

    def test_vmx_is_hidden_everywhere(self):
        """What keeps WHPX from pausing the machine, in every place that starts QEMU."""
        lines = self.starts(machine, Started(None))
        machine.trial(self.root)
        install = machine.builder()
        build = install.Build(self.root, self.root, self.root / "dvd.iso", "", 47622)
        for line in (lines[0], machine._command(self.root, self.root / "disk", 47622),
                     install.installer_command(build)):
            self.assertEqual(line[line.index("-cpu") + 1], "max,-vmx")
        start = Path(machine.__file__).parents[1] / "vm" / "start.ps1"
        self.assertIn("max,-vmx", start.read_text("utf-8-sig"))


class FirstStart(Folder):
    def setUp(self):
        super().setUp()
        made = patch.object(machine.subprocess, "run", return_value=SimpleNamespace(returncode=0))
        made.start()
        self.addCleanup(made.stop)

    def start(self, process, said, guest):
        self.starts(machine, process, said)
        machine.first_start(self.root, 47622, guest=guest)

    def test_answers(self):
        asked = []
        self.start(Started(None), b"", lambda *a: asked.append(a[2]) or (0, "ready"))
        self.assertEqual(asked, ["echo ready", "sudo poweroff"])

    def test_vp_exit(self):
        for process in (Started(None), Started(1)):
            with self.assertRaisesRegex(machine.MachineError, "Unexpected VP exit code"):
                self.start(process, VP, lambda *_: (255, "no answer"))

    def test_vp_exit_while_the_guest_is_asked(self):
        def guest(*_):
            (self.root / "logs" / "first-start.log").write_bytes(VP)
            return 0, "ready"

        with self.assertRaisesRegex(machine.MachineError, "Unexpected VP exit code"):
            self.start(Started(None), b"", guest)

    def test_ended_by_itself(self):
        with self.assertRaisesRegex(machine.MachineError, "ended by itself: bad disk"):
            self.start(Started(1), b"bad disk\r\n", lambda *_: (255, ""))


class Installer(Folder):
    def setUp(self):
        super().setUp()
        self.install = machine.builder()
        self.build = self.install.Build(self.root, self.root, self.root / "dvd.iso", "", 47622)
        self.build.work.mkdir()
        (self.build.work / "clean.qcow2").write_bytes(b"disk")

    def run_it(self, process, said=b"", cancelled=lambda: False):
        self.starts(self.install, process, said)
        self.install._run_installer(self.build, cancelled)

    def test_normal_end(self):
        process = Started(None, 0)
        self.run_it(process)
        self.assertTrue(process.closed)
        self.assertFalse(process.aborted)

    def test_vp_exit_ends_a_paused_qemu(self):
        process = Started(None)
        with self.assertRaisesRegex(self.install.BuildError, "Unexpected VP exit code"):
            self.run_it(process, VP)
        self.assertTrue(process.aborted and process.closed)

    def test_vp_exit_with_an_exit(self):
        for code in (0, 1):
            with self.assertRaisesRegex(self.install.BuildError, "Unexpected VP exit code"):
                self.run_it(Started(code), VP)

    def test_other_ends(self):
        with self.assertRaisesRegex(self.install.BuildError, "ended with 7"):
            self.run_it(Started(7))
        with self.assertRaisesRegex(self.install.BuildError, "Cancelled"):
            self.run_it(Started(None), cancelled=lambda: True)
        with patch.object(self.install, "STALL_SECONDS", -1):
            with self.assertRaisesRegex(self.install.BuildError, "stood still"):
                self.run_it(Started(None))


class Supervisor(Folder):
    """vm/supervise.py: only a reboot of the guest starts QEMU again, a crash never does."""

    def setUp(self):
        super().setUp()
        (self.root / "run").mkdir()
        (self.root / "logs").mkdir()

    def starts_for(self, *reasons):
        """How often QEMU is started when it ends for these reasons, one after another."""
        arguments = ["supervise.py", str(self.root), "0", "1",
                     "-netdev", "user,hostfwd=tcp:127.0.0.1:47622-:22"]
        with ExitStack() as stack:
            stack.enter_context(patch.object(supervise.sys, "argv", arguments))
            stack.enter_context(patch.object(supervise, "caps_in_force"))
            run = stack.enter_context(patch.object(supervise, "run_once", side_effect=reasons))
            supervise.main()
            return run.call_count

    def test_a_reboot_starts_it_again(self):
        self.assertEqual(self.starts_for("guest-reset", "guest-shutdown"), 2)

    def test_a_crash_or_a_normal_end_does_not(self):
        for reason in ("unknown", "guest-panic", "guest-shutdown", "host-qmp-quit", "stopped"):
            self.assertEqual(self.starts_for(reason, "guest-shutdown"), 1, reason)

    def test_reboots_without_end_are_given_up(self):
        again = supervise.MAX_RESTARTS + 1
        self.assertEqual(self.starts_for(*["guest-reset"] * 50), again)
        self.assertIn("not starting again", (self.root / "logs/supervisor.log").read_text())

    def watch(self, reason):
        qemu = Started(3)
        with patch.object(supervise, "_shutdown_reason", side_effect=[reason]), \
             patch.object(supervise.winproc, "created", return_value=99):
            return supervise._watch(self.root, qemu)

    def test_the_reason_is_kept(self):
        self.assertEqual(self.watch("guest-shutdown"), "guest-shutdown")
        kept = json.loads((self.root / "run" / supervise.EXIT_FILE).read_text())
        self.assertEqual(kept, {"pid": 4321, "created": 99, "reason": "guest-shutdown"})

    def test_no_events_is_not_a_reboot(self):
        self.assertEqual(self.watch(OSError("socket gone")), "unknown")
        self.assertIn("code 3, reason unknown", (self.root / "logs/supervisor.log").read_text())

    def test_an_end_that_is_not_confirmed_is_an_error(self):
        with patch.object(supervise, "_shutdown_reason", return_value="unknown"):
            with self.assertRaises(supervise.winproc.ExitUnconfirmed):
                supervise._watch(self.root, Started(None))


class Run(Folder):
    """ui.life: a run marked as alive whose harness is gone."""

    def state(self, *lines, heartbeat=100.0):
        log = self.root / "owner-log.jsonl"
        log.write_text("".join(line + "\n" for line in lines), "utf-8")
        settings = SimpleNamespace(owner_log_path=log, shown_timezone="UTC")
        return Life._unclean_end(SimpleNamespace(s=settings), heartbeat)[0]

    def test_crashed(self):
        self.assertEqual(self.state(), "crashed")
        self.assertEqual(self.state('{"action": "pc_on", "ts": 200.0}', "not json"), "crashed")

    def test_an_emergency_stop_after_its_last_sign_is_no_crash(self):
        self.assertEqual(self.state('{"action": "emergency_stop", "ts": 200.0}'), "stopped")

    def test_an_older_emergency_stop_does_not_explain_it(self):
        self.assertEqual(self.state('{"action": "emergency_stop", "ts": 50.0}'), "crashed")
        self.assertEqual(self.state('{"action": "emergency_stop", "ts": 200.0}', heartbeat=None),
                         "crashed")


if __name__ == "__main__":
    unittest.main()
