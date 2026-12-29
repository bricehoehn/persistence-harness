"""Darwin implementation of the process calls used by the VM and proxy."""
import contextlib, os, signal, socket, subprocess, sys, time
from pathlib import Path
from types import SimpleNamespace

import psutil


def fingerprint(task):
    """One owned, live process. A changed PID or executable invalidates the observation."""
    if task.pid <= 0 or task.uids().effective != os.getuid():
        raise psutil.AccessDenied(task.pid)
    if task.status() == psutil.STATUS_ZOMBIE:
        raise psutil.ZombieProcess(task.pid)
    path = task.exe()
    if not os.path.isabs(path) or not task.is_running():
        raise psutil.NoSuchProcess(task.pid)
    return round(task.create_time() * 1_000_000), os.path.realpath(path)


def identity(pid):
    try:
        return fingerprint(psutil.Process(pid))
    except (ValueError, OSError, psutil.Error):
        return None


class ExitUnconfirmed(RuntimeError):
    pass

def created(handle):
    if isinstance(handle, Process):
        return handle.birth
    who = identity(handle)
    return who[0] if who else None

def kill_job():
    return []

def add_to_job(job, pid):
    job.append((pid,created(pid)))

def close_job(job):
    for pid, stamp in job:
        if stamp and created(pid) == stamp:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid,signal.SIGKILL)

k32 = SimpleNamespace(GetCurrentProcess=os.getpid,CloseHandle=close_job)

class Process:
    def __init__(self, pid, child=None):
        self.pid, self.child = pid, child
        self.birth = created(pid)
        self.handle = self
        if not self.birth:
            raise ProcessLookupError(pid)

    def alive(self):
        if self.child:
            return self.child.poll() is None
        return self.birth == created(self.pid)

    def wait(self, seconds=None):
        try:
            return self.child.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return None

    def kill(self):
        if self.child and self.child.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.pid,signal.SIGKILL)

    def abort(self):
        self.kill()
        if self.wait(10) is None:
            raise ExitUnconfirmed("The child process did not exit")

    def close(self):
        if self.child and self.child.poll() is None:
            self.kill()
            self.child.wait(timeout=8)

open_process = Process

def isolated(argv, root):
    # QEMU gets the single disk and runtime directory, never a host share.
    # The proxy gets only its own key, trust store, local switch and logs.
    guest = Path(argv[0]).name == 'qemu-system-aarch64'
    profile = Path(__file__).resolve().parents[1] / 'vm' / ('guest.sb' if guest else 'proxy.sb')
    source = Path(__file__).resolve().parents[1]
    base, env = Path(sys.base_prefix).resolve(), Path(sys.prefix).resolve()
    # Only the install's own interpreter directories belong in a sandbox profile.
    # A system Python prefix could accidentally grant access to all of /usr/local.
    if not guest and not (base.is_relative_to(source.parent / "python") and
                          (env == base or env == source.parent / "env")):
        raise ValueError("The proxy requires the private Python runtime.")
    if guest:
        base = env = root / "qemu"
    params = dict(SOURCE=source,ROOT=root, APP=root.parent, HOME=Path.home(), RUN=root/'run',
                  DISK=root/'disk/machine.qcow2', QEMU=root/'qemu',
                  LOG=root/'logs/egress', KEY=root/'keys/harness-account_ed25519',
                  TRUST=root/'keys/known_hosts', PYTHON=base, ENV=env, VM=source/'vm', HOSTPROC=Path(__file__).resolve(),
                  HOSTDIR=source/'macos',
                  SWITCH=root/'internet.json', CERT=root/'egress-python/cacert.pem')
    return ['/usr/bin/sandbox-exec',*[s for k,v in params.items() for s in ('-D',f'{k}={v}')],
            '-f',str(profile),*argv]

def spawn(argv, log_path, low=False, job=None, *, guard=None):
    root = Path(log_path).parents[1]
    argv = isolated(argv,root)
    env = {'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','HOME':str(Path.home()),
           'LANG':'en_US.UTF-8','TMPDIR':str(root/'run')}
    if guard:
        guard()
    with open(log_path,'ab') as log:
        p = subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                             cwd=root,env=env,start_new_session=True)
    try:
        child = Process(p.pid,p)
        if guard:
            guard()
        if job is not None:
            add_to_job(job,p.pid)
            # No Darwin Job Objects. This independent process watches the supervisor
            # and the proxy. Their launch record must match before releasing control.
            read,write = os.pipe()
            try:
                child.watcher = subprocess.Popen(
                    [sys.executable,'-I',__file__,str(p.pid),str(child.birth),
                     str(os.getpid()),str(write),str(root)],
                    pass_fds=(write,),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
            finally:
                os.close(write)
            with os.fdopen(read,'rb') as ack:
                if ack.read(1) != b'1':
                    raise OSError('The internet guard could not be supervised.')
            if guard:
                guard()
        return child
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid,signal.SIGKILL)
        p.wait(timeout=8)
        raise

def interface_for(ip):
    try:
        import psutil
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
            probe.connect((ip,53))
            source = probe.getsockname()[0]
        names = [name for name, rows in psutil.net_if_addrs().items()
                 if any(row.family == socket.AF_INET and row.address == source for row in rows)]
        return socket.if_nametoindex(names[0]) if len(names)==1 else None
    except (StopIteration,OSError,subprocess.SubprocessError):
        return None

def adapter_facts(index):
    import re
    try:
        name = socket.if_indextoname(index)
        if not re.fullmatch('en[0-9]+',name):
            return None
        data = subprocess.check_output(['/usr/sbin/networksetup','-listallhardwareports'],text=True,timeout=3)
        match = re.search(r'Hardware Port: (Wi-Fi|[^\n]*Ethernet[^\n]*)\nDevice: '+name+r'\nEthernet Address: ([a-fA-F0-9:]{17})',data)
        if match:
            return dict(alias=name,description=match[1],guid=name+'-'+match[2],type=71 if match[1]=='Wi-Fi' else 6,
                        tunnel=0,hardware=True,connector=True)
    except (OSError,subprocess.SubprocessError):
        pass
    return None

def watch_proxy(pid, birth, owner, ack, root):
    """On an unexpected parent exit, close only the verified proxy group."""
    import psutil
    if created(pid) != birth or os.getpgid(pid) != pid or os.getppid() != owner:
        return
    os.write(ack,b'1')
    os.close(ack)
    while created(pid)==birth:
        if os.getppid()!=owner:
            if created(pid)==birth and os.getpgid(pid)==pid:
                os.killpg(pid, signal.SIGKILL)
            return
        time.sleep(.1)
    # A tunnel can outlive a killed proxy. Identify it by exact key, process
    # group, path and birth time before ending it.
    for proc in psutil.process_iter():
        try:
            who=identity(proc.pid)
            if (not who or who[0]<birth or who[1]!='/usr/bin/ssh'
                    or os.getpgid(proc.pid)!=pid):
                continue
            args=proc.cmdline()
            if (str(root/'keys/harness-account_ed25519') in args
                    and '-R' in args and who==identity(proc.pid)):
                os.kill(proc.pid,signal.SIGKILL)
        except (OSError,psutil.Error):
            continue

if __name__=='__main__':
    watch_proxy(*map(int,sys.argv[1:5]),Path(sys.argv[5]))
