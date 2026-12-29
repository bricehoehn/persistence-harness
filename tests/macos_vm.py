"""Offline checks for the Mac adapter. Never launch a run or VM."""
from pathlib import Path
import sys, unittest
from unittest.mock import patch
from macos.guest import command
from harness import power
from vm import stopcount
from ui.life import start_command

class MacTests(unittest.TestCase):
    def setUp(self):
        root = Path('/private/tmp/Persistence Harness/machine')
        self.args = command(root, root/'disk/machine.qcow2', root/'run', 47622, 2, 2048)

    def test_checkpoint_folder(self):
        from tempfile import TemporaryDirectory
        from macos.desktop import private_scratch
        from scripts.checkpoint import CheckpointError
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            scratch = Path(private_scratch(root))
            self.assertEqual(scratch.parent, root)
            self.assertEqual(scratch.stat().st_mode & 0o777, 0o700)
            self.assertEqual(private_scratch(root), str(scratch))
            scratch.chmod(0o750)
            with self.assertRaises(RuntimeError):
                private_scratch(root)
            scratch.rmdir()
            scratch.symlink_to(root, target_is_directory=True)
            with self.assertRaises(CheckpointError):
                private_scratch(root)

    def test_gentle_stop_report(self):
        from harness import owner, stopfacts
        def facts(state, machine="none"):
            return stopfacts.Facts(stopfacts.Fact("thinking", state), stopfacts.Fact("machine", machine),
                                   stopfacts.Fact("internet", "none"))
        def report(states, platform="darwin", result="stopped", kind="gentle"):
            with patch.object(sys, "platform", platform), patch.object(owner.time, "sleep"), \
                    patch.object(stopfacts, "gather", side_effect=states) as check:
                ok = owner._say_after_stop(kind, None, lambda _: None, "", result)
                return ok, check.call_count
        waiting, ended = facts("stopping"), facts("stopped")
        self.assertEqual(report([waiting, ended]), (True, 2))
        self.assertEqual(report([waiting] * 6), (False, 6))
        self.assertEqual(report([waiting, facts("unknown")]), (False, 2))
        self.assertEqual(report([waiting, facts("stopped", "running")], kind="gentle_machine"), (False, 2))
        self.assertEqual(report([waiting], result=owner.OwnerError("failed")), (False, 1))
        self.assertEqual(report([ended], result=owner._UnconfirmedExit("uncertain")), (False, 1))
        self.assertEqual(report([waiting], platform="win32"), (False, 1))
        self.assertEqual(report([waiting], kind="now"), (False, 1))

    def test_shared_python_listener_is_not_a_proxy(self):
        from types import SimpleNamespace
        from harness import stopfacts
        from ui.life import Life

        vm = power.VmPaths(Path("/test machine"), Path("/test python"), Path("/test qemu"))
        viewer = SimpleNamespace(s=object(), screen=None)
        stopped = stopfacts.Fact("thinking", "stopped")
        off = stopfacts.Fact("machine", "off")
        with (patch.object(power.VmPaths, "for_life", return_value=vm),
              patch.object(stopfacts, "thinking", return_value=stopped),
              patch.object(stopfacts, "machine", return_value=off),
              patch.object(power, "place_doubt", return_value=None),
              patch.object(power, "proxy_records", return_value=[]) as records,
              patch.object(power, "_runs_as", return_value=True),
              patch.object(power, "_named_once", return_value=[]),
              patch.object(power, "tcp_listeners", return_value={8771: {42}}),
              patch.object(power, "_process_rows", return_value=[]),
              patch.object(power, "_command_line", return_value="'/test python' mac_window.py serve") as line,
              patch.object(stopfacts, "tunnel_down", return_value=None),
              patch("harness.internet_switch.switched_off", return_value=False),
              patch.object(sys, "platform", "darwin")):
            def check(expected, confirmed):
                facts = Life.facts_now(viewer, False, False)
                self.assertEqual(facts["internet"]["value"], expected)
                self.assertIs(facts["all_stopped"], confirmed)

            check("cut", True)
            line.assert_called_once_with(42)
            line.return_value = None
            check("unknown", False)
            records.return_value = [{"pid": 42, "port": 8771, "created": 123}]
            check("open", False)
            records.return_value = []
            with patch.object(sys, "platform", "win32"):
                line.reset_mock()
                check("unknown", False)
                line.assert_not_called()

    def test_only_guest_ssh(self):
        net = self.args[self.args.index('-netdev')+1]
        self.assertEqual(net, 'user,id=net0,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:47622-:22')
        self.assertEqual(self.args.count('-netdev'), 1)
        self.assertTrue({'-virtfs','-fsdev','-vnc','-spice','-nic'}.isdisjoint(self.args))

    def test_qmp(self):
        sockets = [self.args[i+1] for i,arg in enumerate(self.args) if arg=='-qmp']
        self.assertEqual(len(sockets),3)
        self.assertTrue(all(name.startswith('unix:/') for name in sockets))

    def test_limits(self):
        self.assertEqual(self.args[self.args.index('-smp')+1], '2')
        self.assertEqual(self.args[self.args.index('-m')+1], '2048')
        self.assertIn('virt,accel=hvf',self.args)
        with self.assertRaises(ValueError):
            command(Path('/tmp'),Path('/tmp/test'),Path('/tmp')/('o'*105),47622,2,2048)

    def test_authorization(self):
        self.assertFalse(stopcount.resources_match({'machine_cpus':2,'machine_memory_mb':2048},['3','2048']))
        with patch.object(sys, 'platform','darwin'):
            cmd = start_command(Path('unused'),Path('/tmp/run'),'0+0')
        self.assertIn('harness.startwindow',cmd)
        self.assertIn('--began-generation',cmd)
        self.assertNotIn('harness.supervise',cmd)

    def test_windows_path(self):
        with patch.object(sys,'platform','win32'):
            cmd=start_command(Path('Start the model.cmd'),Path('folder'),'0+0')
        self.assertIn('Start the model.cmd',cmd)
        self.assertIn('--window-generation',cmd)

if __name__=='__main__':
    unittest.main()
