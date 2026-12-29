"""Translate the existing guarded start and shutdown into macOS operations."""
import os
import subprocess
import sys
import time
from pathlib import Path

from harness import place, power, run_disks, startwindow
from harness.life_folder import life_settings
from harness.world_tools import vm_world, check_way_out
from vm import stopcount
from .guest import command, ssh


def start(folder, began):
    os.umask(0o077)
    settings = life_settings(folder, for_start=True)
    vm = power.VmPaths.for_life(settings)
    if not vm or not vm.scripts or power.place_doubt(vm) or os.geteuid() == 0:
        raise ValueError('The local machine could not be verified.')
    profile = settings.machine_profile
    resources = [str(profile.cpus),str(profile.memory_mb)] if profile else []
    window = os.environ.get(startwindow.WINDOW_ID)
    def allowed():
        if (not window or power.stopped_since(settings,vm,began)
                or power.stop_marks(settings,vm) != (None,None)
                or not stopcount.authorized(vm.run,resources=resources)[0]
                or not startwindow.owns_machine(settings,vm,began,window,power.machine_generation(vm))):
            raise ValueError('Start authorization has changed.')
    allowed()
    if (run_disks.owner(vm.root) != folder or not power._machine_processes(vm).absent
            or not power.supervisor_absent(vm) or not power.way_out_absent(vm)
            or place.read(power.PROJECT).machine != vm.root):
        raise ValueError('The machine is busy or its disk cannot be confirmed.')
    if settings.vm_harness_user != 'harness':
        raise ValueError('The separate harness account is required.')
    args = command(vm.root,run_disks.slot(vm.root),vm.run,vm.ssh_port,*(resources or [2,2048]))
    (vm.run/'shown-timezone.txt').write_text(settings.shown_timezone,encoding='ascii')
    allowed()
    with (vm.root/'logs/launch.log').open('ab') as log:
        child = subprocess.Popen([sys.executable,'-I',str(vm.scripts/'supervise.py'),
                         str(vm.root),'1','1','--shown-timezone='+settings.shown_timezone,
                         '--tunnel-user=harness','--guarded',*args[1:]],
                         stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                         start_new_session=True)
    deadline = time.monotonic()+150
    while time.monotonic() < deadline:
        allowed()
        if child.poll() is not None:
            raise RuntimeError('The machine supervisor stopped during startup.')
        supervisor = power.ready_supervisor(vm)[1]
        if supervisor and supervisor['pid']==child.pid and power.qemu_pid(vm):
            try:
                result = ssh(vm.root,vm.ssh_port,'harness','id -un; ss -Hntl | grep -F 127.0.0.1:3128')
                if result.returncode==0 and result.stdout.startswith('harness\n'):
                    check_way_out(vm_world(settings))
                    allowed()
                    print('The machine and its internet controls are ready.',flush=True)
                    return
            except (subprocess.TimeoutExpired,OSError):
                pass
        time.sleep(1)
    raise TimeoutError('SSH or the internet guard did not answer in time.')


def shutdown(vm, resumed_first=False, for_start=(), gentle_only=False):
    """Refuse uncertain ownership. Never thaw a guest to shut it down."""
    if for_start:
        flags=dict(zip(for_start[::2],for_start[1::2],strict=True))
    else:
        flags={}
    def guard():
        if flags and stopcount.window_status(vm.run,flags['-ForStart'],flags['-ForLife'],
                                    flags['-ForWindow'],flags['-MachineCount']) != 0:
            raise ValueError('Another start or stop took over.')
    try:
        guard()
        state = power._machine_processes(vm)
        if not state.complete or len(state.verified)>1:
            return False,'The machine process could not be verified.'
        if state.verified:
            if gentle_only and (not flags or vm.mark.exists()):
                return False,'The original start cannot be confirmed.'
            if not gentle_only:
                ok,why=power.cut_way_out(vm)
                if not ok:
                    return False,why
            guard()
            if power._machine_processes(vm).verified != state.verified:
                return False,'The machine changed while it was being stopped.'
            status=power.qmp(vm.sockets[0],'query-status')[0]
            frozen=vm.mark.exists() or not status.get('running')
            if frozen and gentle_only:
                return False,'The machine is paused.'
            power.qmp(vm.sockets[0],'quit' if frozen else 'system_powerdown')
        deadline=time.monotonic()+int(flags.get('-WaitSeconds',120))
        while time.monotonic()<deadline:
            guard()
            now=power._machine_processes(vm)
            if now.absent and power.supervisor_absent(vm) and power.way_out_absent(vm):
                return True,'The machine is off.'
            if not now.complete or (now.verified and now.verified != state.verified):
                return False,'The machine changed during shutdown.'
            time.sleep(.4)
        return False,'Shutdown has not been confirmed. Check the machine before switching runs.'
    except (OSError,ValueError,KeyError,TypeError) as e:
        return False,f'The machine shutdown could not be confirmed ({e}).'

if __name__=='__main__':
    start(Path(sys.argv[1]).resolve(),sys.argv[2])
