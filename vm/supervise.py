"""Run the model's machine: QEMU, and (with internet) the egress proxy, for exactly as long
as QEMU runs.

  - QEMU runs with -action reboot=shutdown: with the Windows hypervisor (WHPX),
    QEMU 11.1.0 cannot reset a running guest on this PC (a reboot inside ends in
    "WHPX: Unexpected VP exit code 4" and a paused or dead VM), so a guest reboot
    makes QEMU exit and this program starts it again. Why QEMU stopped is read from
    QEMU's own SHUTDOWN event on a QMP socket of its own (events.sock); only reason
    "guest-reset" leads to a new start. A power-off, a quit, a crash, or more than
    5 reboots within 10 minutes end it.
  - With internet, the proxy is started for each QEMU run, told that QEMU's pid
    (it ends itself when that process is gone), and ended here the moment QEMU
    ends, for any reason. It runs in a kill-on-close Job Object held only by this
    program, so if this program dies, the proxy and its ssh tunnel die with it.
  - The proxy always runs at low integrity; QEMU too when asked (low = 1).
  - The proxy's rate caps are its own values (egress_proxy.Caps) with any that
    config.ps1 sets ($CapConnectionsPerMinute = 250, ...) in their place, read once
    before anything starts and passed to every proxy as flags. The ssh port its tunnel uses
    is the one QEMU is told to forward to the machine (start.ps1, from the place file).
  - Whether a proxy lets anything out is the owner's switch (<vm folder>\\internet.json), which
    each proxy reads by itself before it listens and follows while it runs. A proxy with the
    internet switched off runs, is recorded and is ended like any other.
  - Each process is recorded for the emergency stop (harness\\power.py) by id and
    creation time: run\\supervisor.pid (this program, with whether it runs a proxy)
    and run\\proxy.pid (the proxy now running); QEMU stays in run\\qemu.pid.
  - An emergency stop leaves emergency-stop.txt in the vm folder and ends the proxy.
    While that file is there nothing is started again: not QEMU after a guest
    reboot, and not a proxy. A proxy ended while the file was there is started
    again once the file is gone (`python -m harness.power … resume` waits for
    this supervisor to acknowledge the stop in supervisor.pid and takes the mark away
    after unfreezing QEMU) and has stayed gone for two looks in a row, and is ended
    at once if the file is back right after it started; a proxy that ended by itself
    is not started again (as before).

    python -I supervise.py <vm folder> <internet 0|1> <low 0|1> [--shown-timezone=<zone>]
                           [--tunnel-user=<account>] [--guarded] <qemu arguments...>

  - --guarded (start.ps1 -Authorized, from Start the model.cmd): before every start of QEMU or of a
    proxy, the stop counts are looked at too (stopcount.py): a stop made after the start
    began starts nothing.

  - --shown-timezone: the life's shown_timezone ("local", "UTC" or a zone name), passed
    to every proxy, so that the times its refusals tell the model's machine are in the zone the
    harness shows the model times in (start.ps1 -ShownTimezone; "local" if not given).
  - --tunnel-user (start.ps1 -TunnelUser): the account of the model's machine every proxy's
    ssh tunnel logs in as, with that account's key (tunnel_key); "user" if not given. With
    the harness's own account, the port the web comes through there (127.0.0.1:3128) is, while
    the tunnel is up, held by a process the model's account cannot end without root (it has sudo).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from contextlib import ExitStack, suppress
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stopcount
if sys.platform == "darwin":
    sys.path.insert(0, str(HERE.parent / "macos"))
    import macproc as winproc
else:
    import winproc
from egress_proxy import Caps, caps_in_force
from qmp import Qmp

MAX_RESTARTS, WINDOW = 5, 600
RECORD_TRIES = 3
CLEAR_LOOKS = 2
EMERGENCY_MARK = "emergency-stop.txt"
KEEPER_SECONDS = 1.0
ZONE_FLAG = "--shown-timezone="
TUNNEL_FLAG = "--tunnel-user="
MODEL_ACCOUNT = "user"
LAST_PORT = 65535


ZONE_FILE = "shown-timezone.txt"
EXIT_FILE = "last-exit.json"


def log(logs: Path, text: str) -> None:
    with suppress(OSError), open(logs / "supervisor.log", "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


def record(path: Path, pid: int, handle: int, **extra) -> None:
    """A process by id and creation time (for harness\\power.py), written whole."""
    tmp = path.with_name(path.name + ".tmp")
    created = winproc.created(handle)
    if not created:
        raise OSError(f"Cannot record process {pid} without its creation time")
    tmp.write_text(json.dumps({"pid": pid, "created": created, **extra}))
    for attempt in range(RECORD_TRIES):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == RECORD_TRIES - 1:
                raise
            time.sleep(0.05)


def emergency(vm: Path) -> bool:
    try:
        (vm / EMERGENCY_MARK).stat()
    except FileNotFoundError:
        return False
    return True


GUARD_FLAG = "--guarded"


def held_back(vm: Path, guarded: bool) -> str:
    """Why nothing may be started now ("" when it may): an emergency stop's mark, or (for
    a machine Start the model.cmd started) a stop count that moved on since that start began
    (stopcount.py lists every act this guards)."""
    if emergency(vm):
        return f"an emergency stop is in force ({EMERGENCY_MARK})"
    if guarded:
        ok, why = stopcount.authorized(vm / "run")
        if not ok:
            return why
    return ""


class LaunchRefused(Exception):
    """A stop or an unreadable guard during child creation."""


def _guard(vm, guarded):
    try:
        why = held_back(vm, guarded)
    except (OSError, ValueError, TypeError) as error:
        raise LaunchRefused("the stop checks could not be read") from error
    if why:
        raise LaunchRefused(why)


def _forget(path):
    for attempt in range(RECORD_TRIES):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            if attempt < RECORD_TRIES - 1:
                time.sleep(0.05)
    log(path.parent.parent / "logs", f"could not remove {path.name}")


class ProxyKeeper(threading.Thread):
    """With internet, beside one QEMU run: records the proxy now running, notices
    when it ends while QEMU still runs, and starts a fresh one only when it was
    ended during an emergency stop and that stop has been cleared."""

    def __init__(self, vm: Path, qemu, start, first, guarded: bool = False):
        super().__init__(daemon=True)
        self.vm, self.qemu, self.start_proxy = vm, qemu, start
        self.guarded = guarded
        self.proxy = None
        self.done = threading.Event()
        self.failure = None
        self.publish = None
        self.publication = threading.Lock()
        self.proxy_stop = ""
        self.after_emergency = False
        self.clear_looks = 0
        if first is not None:
            record(self.vm / "run" / "proxy.pid", first.pid, first.handle)
            self.proxy = first

    def ready(self):
        if self.done.is_set() or not self.qemu.alive():
            raise LaunchRefused("QEMU is no longer running")
        _guard(self.vm, self.guarded)

    def launch(self):
        """Both first launch and replacement obey the same guard and recording rules."""
        self.after_emergency = False
        try:
            self.ready()
            proxy = self.start_proxy()
            try:
                self.ready()
                record(self.vm / "run" / "proxy.pid", proxy.pid, proxy.handle)
                self.ready()
            except BaseException:
                self._end(proxy)
                raise
        except LaunchRefused as error:
            self.after_emergency = True
            log(self.vm / "logs", f"egress proxy launch refused: {error}")
            return False
        self.proxy = proxy
        return True

    @staticmethod
    def _close(proxy):

        if close := getattr(proxy, "close", None):
            close()

    def _end(self, proxy):
        try:
            proxy.kill()
            if proxy.wait(10) is None:
                raise winproc.ExitUnconfirmed(f"Exit of proxy {proxy.pid} was not confirmed")
        finally:
            self._close(proxy)

    def advertise(self, proxy_stop=None):
        if self.publish is not None:
            with self.publication:
                value = self.proxy_stop if proxy_stop is None else proxy_stop
                self.publish(self.failure is None, value)
                self.proxy_stop = value

    def _acknowledge(self):
        """Only a keeper already waiting to replace its proxy may acknowledge a stop."""
        if self.publish is None:
            return
        try:
            mark = (self.vm / EMERGENCY_MARK).read_text(encoding="utf-8")
        except (FileNotFoundError, UnicodeError):
            return
        if mark:
            digest = hashlib.sha256(mark.encode()).hexdigest()
            if digest != self.proxy_stop:
                self.advertise(digest)

    def run(self) -> None:
        while not self.done.wait(KEEPER_SECONDS):
            try:
                self.look()
            except winproc.ExitUnconfirmed as error:
                self.failure = error
                log(self.vm / "logs", f"proxy check failed: {error}")
                with suppress(OSError):
                    self.advertise()
                return
            except OSError as error:
                self.clear_looks = 0
                log(self.vm / "logs", f"proxy check failed: {error}")

    def look(self) -> None:
        logs = self.vm / "logs"
        if self.proxy is not None:
            if self.proxy.alive() or not self.qemu.alive():
                return
            self.after_emergency = emergency(self.vm)

            self._close(self.proxy)
            self.proxy = None
            _forget(self.vm / "run" / "proxy.pid")
            if self.after_emergency:
                self._acknowledge()
            log(
                logs,
                "egress proxy ended while QEMU runs"
                + (
                    " (an emergency stop): it is started again once the stop is cleared"
                    if self.after_emergency
                    else "; it is not started again"
                ),
            )
        elif self.after_emergency and self.qemu.alive():



            try:
                self.ready()
            except LaunchRefused:
                self.clear_looks = 0
                self._acknowledge()
                return
            self.clear_looks += 1
            if self.clear_looks < CLEAR_LOOKS:
                return
            self.clear_looks = 0


            if self.proxy_stop:
                self.advertise("")
            if self.launch():
                log(
                    logs,
                    f"the emergency stop was cleared: egress proxy started again, pid "
                    f"{self.proxy.pid}, low integrity",
                )

    def finish(self):
        self.done.set()
        if self.ident is not None:
            self.join(5)
            if self.is_alive():
                raise winproc.ExitUnconfirmed("The proxy keeper has not finished")
        if self.failure is not None:
            raise self.failure
        if self.proxy is not None:
            self._end(self.proxy)
            self.proxy = None
            _forget(self.vm / "run" / "proxy.pid")
            log(self.vm / "logs", "egress proxy ended")


def tunnel_key(vm: Path, account: str) -> Path:
    """The key the tunnel logs in with: the model's account's, or the harness's own account's."""
    return vm / "keys" / ("harness_ed25519" if account == MODEL_ACCOUNT else "harness-account_ed25519")


def ssh_port(qemu_args: list[str]) -> int:
    """The port of this PC that QEMU is told to forward to the machine's ssh, on 127.0.0.1 only
    and nothing else beside it. ValueError for anything else."""
    forwards = re.findall(r"hostfwd=([^,\s]*)", " ".join(qemu_args))
    form = re.fullmatch(r"tcp:127\.0\.0\.1:([1-9][0-9]{0,4})-:22", " ".join(forwards))
    if not form or int(form[1]) > LAST_PORT:
        raise ValueError("QEMU is not told to forward one ssh port of this PC")
    return int(form[1])


def proxy_command(
    vm: Path, qemu_pid: int, caps: Caps, tunnel: tuple[str, int], zone: str = "local"
) -> list[str]:
    """The proxy's command line, with every rate cap as a flag (from config.ps1), the zone
    of the times it tells the model's machine, and of its tunnel the account it logs in as
    and the port of this machine (ssh_port)."""
    account, port = tunnel
    return [
        sys.executable,
        "-I",
        str(HERE / "egress_proxy.py"),
        "--shown-timezone",
        zone,
        "--zone-file",
        str(vm / "run" / ZONE_FILE),
        "--log-dir",
        str(vm / "logs" / "egress"),
        "--qemu-pid",
        str(qemu_pid),
        "--cafile",
        str(vm / "egress-python" / "cacert.pem"),
        "--tunnel",
        "--ssh-user",
        account,
        "--ssh-key",
        str(tunnel_key(vm, account)),
        "--known-hosts",
        str(vm / "keys" / "known_hosts"),
        "--ssh-port",
        str(port),
        *caps.flags(),
    ]


def _shutdown_reason(qemu, events_socket):
    reason = "unknown"
    for _ in range(100):
        if not qemu.alive():
            break
        try:
            q = Qmp(str(events_socket))
        except OSError:
            time.sleep(0.1)
            continue
        try:
            for event in q.events():
                if event["event"] == "SHUTDOWN":
                    reason = event.get("data", {}).get("reason", "unknown")
        finally:
            q.close()
        break
    return reason


def _watch(vm, qemu):
    logs = vm / "logs"
    try:
        reason = _shutdown_reason(qemu, vm / "run" / "events.sock")
    except Exception as error:
        log(logs, f"QEMU events unavailable: {error}")
        reason = "unknown"
    code = qemu.wait()
    if code is None:
        raise winproc.ExitUnconfirmed(f"Exit of QEMU {qemu.pid} was not confirmed")
    log(logs, f"QEMU exited, code {code}, reason {reason}")
    try:
        record(vm / "run" / EXIT_FILE, qemu.pid, qemu.handle, reason=reason)
    except OSError as error:
        log(logs, f"the exit reason was not recorded: {error}")
    return reason


def _authorization(run):
    try:
        return (run / stopcount.AUTH_FILE).read_bytes()
    except FileNotFoundError:
        return b""
    except OSError:
        return None


def _rollback(vm, qemu, initial, guarded):


    try:
        _guard(vm, guarded)
        ours = initial is not None and initial == _authorization(vm / "run")
    except LaunchRefused:
        ours = False
    if ours:
        qemu.abort()
    else:
        log(vm / "logs", "setup failed and shutdown authority is uncertain, waiting for QEMU")
        _watch(vm, qemu)


def run_once(vm: Path, internet: bool, low: bool, job: int, qemu_args: list[str],
             caps: Caps, zone: str = "local", guarded: bool = False,
             account: str = MODEL_ACCOUNT) -> str:
    """Keep the original handles until exit. Only a confirmed exit allows a reboot."""
    run, logs = vm / "run", vm / "logs"

    def publish(ready, proxy_stop=""):

        record(
            run / "supervisor.pid",
            os.getpid(),
            winproc.k32.GetCurrentProcess(),
            internet=internet,
            caps=asdict(caps),
            ready=ready,
            proxy_stop=proxy_stop,
        )

    publish(False)
    events_socket = run / "events.sock"
    events_socket.unlink(missing_ok=True)
    initial = _authorization(run)

    def check():
        _guard(vm, guarded)

    try:
        qemu = winproc.spawn(
            [
                str(vm / "qemu/bin/qemu-system-aarch64" if sys.platform == "darwin"
                    else vm / "qemu-11.1.0" / "qemu-system-x86_64.exe"),
                *qemu_args,
                "-qmp",
                f"unix:{events_socket},server=on,wait=off",
            ],
            str(logs / "qemu-stderr.log"),
            low=low,
            guard=check,
        )
    except LaunchRefused as error:
        log(logs, f"QEMU launch refused: {error}")
        return "stopped"

    def start_proxy():
        return winproc.spawn(
            proxy_command(vm, qemu.pid, caps, (account, ssh_port(qemu_args)), zone),
            str(logs / "egress-stderr.log"),
            low=True,
            job=job,
            guard=keeper.ready,
        )

    keeper = None

    def release():


        if keeper is None or not keeper.is_alive():
            qemu.close()

    with ExitStack() as cleanup:
        cleanup.callback(release)
        try:
            (run / "qemu.pid").write_text(str(qemu.pid))
            log(logs, f"QEMU started, pid {qemu.pid}{', low integrity' if low else ''}")
            if internet:
                keeper = ProxyKeeper(vm, qemu, start_proxy, None, guarded)
                keeper.publish = publish
                if keeper.launch():
                    log(logs, f"egress proxy started, pid {keeper.proxy.pid}, low integrity")
                keeper.start()
                keeper.advertise()
            else:
                publish(True)
        except BaseException as error:
            log(logs, f"machine setup failed: {error}")
            try:
                if keeper is not None:
                    keeper.finish()
            finally:
                _rollback(vm, qemu, initial, guarded)
            raise
        if keeper is not None:
            cleanup.callback(keeper.finish)
        return _watch(vm, qemu)


def main() -> None:
    vm, internet, low, qemu_args = Path(sys.argv[1]), sys.argv[2] == "1", sys.argv[3] == "1", sys.argv[4:]
    zone = "local"
    if qemu_args and qemu_args[0].startswith(ZONE_FLAG):
        zone, qemu_args = qemu_args[0][len(ZONE_FLAG):], qemu_args[1:]
    account = MODEL_ACCOUNT
    if qemu_args and qemu_args[0].startswith(TUNNEL_FLAG):
        account, qemu_args = qemu_args[0][len(TUNNEL_FLAG):], qemu_args[1:]
    guarded = bool(qemu_args) and qemu_args[0] == GUARD_FLAG
    if guarded:
        qemu_args = qemu_args[1:]

    try:
        caps = caps_in_force(HERE / "config.ps1")
        ssh_port(qemu_args)
    except (OSError, ValueError) as e:
        log(vm / "logs", f"the proxy's settings could not be read, so nothing was started: {e}")
        raise SystemExit(2)
    job = winproc.kill_job()
    me = vm / "run" / "supervisor.pid"
    starts: list[float] = []
    try:
        while True:
            why = held_back(vm, guarded)
            if why:
                log(vm / "logs", f"QEMU is not started: {why}")
                break
            reason = run_once(vm, internet, low, job, qemu_args, caps, zone, guarded, account)
            if reason != "guest-reset":
                break
            now = time.monotonic()
            starts = [t for t in starts if now - t < WINDOW] + [now]
            if len(starts) > MAX_RESTARTS:
                log(vm / "logs", f"more than {MAX_RESTARTS} reboots in {WINDOW // 60} minutes: not starting again")
                break
            log(vm / "logs", "the guest rebooted: starting QEMU again")
    except winproc.ExitUnconfirmed as error:
        log(vm / "logs", f"{error}, retaining process records")
        raise
    else:
        _forget(me)
        _forget(vm / "run" / "qemu.pid")
    finally:
        winproc.k32.CloseHandle(job)
    log(vm / "logs", "supervisor ends")


if __name__ == "__main__":
    main()
