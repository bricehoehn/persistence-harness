"""Whether the model is stopped, for the owner, as three separate facts: the model's thinking, the model's
machine, the model's internet. Never one word "stopped" for all three: a gentle stop ends
the model's thinking and leaves the model's machine running with its way out open, by design.

    the model's thinking   running | stopping | stopped | unknown
    the model's machine    running | frozen | suspended | off | unknown   (none: no machine;
                   suspended: the guest suspended itself and can wake by itself)
    the model's internet   open | switched off | down | cut | unknown   (none: a life with no
                   machine; switched off: by the owner (internet_switch): the proxy runs and refuses
                   everything. No fault, and not "cut": a stop still has to end the proxy;
                   down: the egress proxy runs, but its ssh tunnel to the model's machine is not up,
                   so nothing passes until the proxy has started it again)

Used by `owner status`, by the result lines of `owner stop` (Stop the model.cmd), by the
emergency stop's result (from its own checks, nothing looked at again) and by the
owner's window. Owner-side only: nothing here is ever shown to the model.

Looking only. Nothing here ends, starts, pauses or lets run anything. The one thing
it sends anywhere is QMP `query-status`, on a socket that is not the harness's
(`owner status`: the scripts' control.sock, one exchange of at most STATUS_SECONDS;
the window: its own view.sock, through its screen connection), so it never holds up
the harness. What cannot be looked at is "unknown", never "stopped", "off" or "cut"."""
from __future__ import annotations

import heapq
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import power
from .config import Settings
from .control import Control
from .life_folder import harness_running

STATUS_SECONDS = 1.0

THINKING = ("running", "stopping", "stopped", "unknown")
MACHINE = ("running", "frozen", "suspended", "off", "unknown", "none")
SWITCHED_OFF = "switched off"
INTERNET = ("open", SWITCHED_OFF, "down", "cut", "unknown", "none")

_CALM = ("stopped", "frozen", "off", "cut", "none", SWITCHED_OFF)

TUNNEL_LOOK_BYTES = 4 * 2**20
TUNNEL_LOOK_CHUNK = 64 * 1024


@dataclass(frozen=True)
class Fact:
    name: str
    value: str
    detail: str = ""

    def line(self) -> str:
        return f"{self.name[0].upper()}{self.name[1:]}: {self.value}" + (
            f" ({self.detail})" if self.detail else "")

    def as_dict(self) -> dict:
        return {"value": self.value, "detail": self.detail}


@dataclass(frozen=True)
class Facts:
    thinking: Fact
    machine: Fact
    internet: Fact
    separate_shutdown: bool = False

    def lines(self) -> list[str]:
        return [f.line() for f in (self.thinking, self.machine, self.internet)]

    def as_dict(self) -> dict:
        return {"thinking": self.thinking.as_dict(), "machine": self.machine.as_dict(),
                "internet": self.internet.as_dict()}

    def shutdown_advice(self, *, status: bool) -> str:
        """Continuation of the status or stop result when the machine stays on."""
        if self.separate_shutdown:
            return ("" if status else ".") + " To shut down this machine, use its own stop script."
        lead = " To shut it down as well: " if status else "; to shut it down as well: "
        return (
            lead + "Stop the model.cmd answered Y (or stop --with-machine); "
            "to cut everything at once: Emergency stop.cmd."
        )

    @property
    def all_stopped(self) -> bool:
        """The model's thinking stopped, the model's machine frozen or off, the model's internet cut (a life with
        no machine: the model's thinking alone)."""
        return (self.thinking.value == "stopped" and self.machine.value in ("frozen", "off", "none")
                and self.internet.value in ("cut", "none"))




def _runs(record: Optional[dict], programs) -> Optional[bool]:
    """Whether the process a record names (id and creation time) runs now; None when that
    could not be looked at. Missing files are distinct from unverified records."""
    if record is None:
        return False
    if not power.identified(record):
        return None
    who, known = power._looked_at(record["pid"])
    if who is None:
        return None if not known else False
    return who[0] == record["created"] and power._is_program(who[1], programs)


def _record(path: Path, unknown: list[str]) -> dict | None:
    """Record read failures separately so evidence from the other roles survives."""
    try:
        return power.read_record(path, strict=True)
    except (OSError, ValueError, KeyError, TypeError):
        unknown.append(f"{path.name} could not be verified")
        return None


def thinking(s: Settings, *, lock: Optional[bool] = None,
             held: Optional[bool] = None) -> Fact:
    """The model's thinking: whether a harness runs the model. `lock`: whether a harness holds the life's
    lock, when the caller has just looked (else looked at here). `held`: whether the loop
    has stopped for the PC switch (owner._held), when known."""
    name = "the model's thinking"
    try:
        control = Control(s.control_dir)
        running = harness_running(s.lock_path) if lock is None else lock
        stop = control.stop_request()
        asked = {"clean": "a gentle stop", "now": "a stop at once"}.get(stop or "", "a stop")
        if running:
            if stop:
                return Fact(name, "stopping", f"{asked} was asked for; the harness still runs")
            if control.pc_in_use():
                if held:
                    return Fact(
                        name,
                        "stopped",
                        "the harness waits because the PC switch is on; whether the model server has "
                        "ended was not looked at",
                    )
                return Fact(name, "stopping", "the PC switch is on; the model stops at the loop's next "
                            "check")
            return Fact(name, "running", "a harness runs this life")
        data = s.data_dir
        unknown = []
        harness = _record(data / power.HARNESS_RECORD, unknown)
        server = _record(data / power.SERVER_RECORD, unknown)
        supervisor = _record(data / power.SUPERVISOR_RECORD, unknown)
        for what, record, programs in (
            ("its process", harness, power.PYTHON_PROGRAMS),
            ("the model server it started", server, power.server_programs(s, server)),
        ):
            runs = _runs(record, programs)
            if runs:
                return Fact(name, "stopping", f"the harness no longer works on this life, but {what} "
                            f"({record['pid']}) has not ended yet")
            if runs is None:
                unknown.append(f"whether {what} ({record['pid']}) has ended could not be looked at")
        runs = _runs(supervisor, power.PYTHON_PROGRAMS)
        emergency = control.emergency()
        if runs and not stop and not emergency:
            return Fact(name, "running", f"the harness does not run at this moment, and its "
                        f"supervisor ({supervisor['pid']}) starts it again")
        if runs:
            why = "an emergency stop" if emergency else asked
            return Fact(name, "stopping", f"the harness has ended; its supervisor "
                        f"({supervisor['pid']}) has not ended yet, but does not start the model "
                        f"again because of {why}")
        if runs is None:
            unknown.append("whether its supervisor has ended could not be looked at")
        if unknown:
            return Fact(name, "unknown", "no harness was found at work on this life, but " +
                        "; ".join(unknown))
        return Fact(name, "stopped", "no harness runs this life" + (
            ", and the model server it started has ended" if power.identified(server) else ""))
    except Exception as e:
        return Fact(name, "unknown", f"could not be looked at: {type(e).__name__}: {e}")


def ask_control_socket(vm: "power.VmPaths", seconds: float = STATUS_SECONDS
                       ) -> tuple[Optional[dict], str]:
    """QEMU's own report of its state (QMP query-status) on the scripts' control.sock only
    (never the harness's qmp.sock, which it holds, nor the window's view.sock), waited for at
    most `seconds` in all."""
    out: list = [None, "control.sock did not answer"]

    def ask() -> None:
        try:
            answer = power.qmp(vm.run / "control.sock", "query-status", timeout=seconds / 3)[0]
            out[:] = [answer if isinstance(answer, dict) else {}, "control.sock"]
        except (OSError, ValueError) as e:
            out[1] = f"control.sock: {e}"
    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    worker.join(seconds + 0.2)
    if worker.is_alive():
        return None, f"control.sock did not answer within {seconds:g} seconds"
    return out[0], out[1]


def machine(vm: Optional["power.VmPaths"],
            ask: Callable[["power.VmPaths"], tuple[Optional[dict], str]] = ask_control_socket
            ) -> Fact:
    """The model's machine: QEMU gone (off), QEMU reporting itself running or paused (frozen), or
    not known. `ask`: how QEMU's state is asked ((status, where) or (None, why))."""
    name = "the model's machine"
    if vm is None:
        return Fact(name, "none", "this life has no machine")
    try:
        marked = "; an emergency stop's mark is there" if vm.mark.exists() else ""
        try:
            pids = power.qemu_pids(vm, strict=True)
        except OSError as e:
            return Fact(name, "unknown", f"whether QEMU runs could not be looked at ({e})")
        unseen = [] if pids else power.qemu_not_looked_at(vm)
        if unseen:
            return Fact(name, "unknown", f"a QEMU process (process "
                        f"{', '.join(map(str, unseen))}) is there and could not be looked at"
                        + marked)
        if not pids:
            return Fact(name, "off", "no QEMU of the model's machine runs" + marked)
        which = f"QEMU, process {', '.join(map(str, pids))}"
        status, where = ask(vm)
        if status is None or not isinstance(status.get("running"), bool):
            return Fact(name, "unknown", f"{which} runs; whether it is paused could not be asked "
                        f"({where if status is None else 'QEMU did not say'}){marked}")
        state = status.get("status", "?")
        if status.get("running") is True:
            return Fact(name, "running", f"{which}, reports it running{marked}")
        if state == "shutdown":
            return Fact(name, "unknown", f"the guest has shut down; {which} still runs{marked}")
        if state == "suspended":
            return Fact(name, "suspended", f"{which}, reports the guest suspended: it can wake "
                        f"by itself{marked}")
        if state == "paused":
            return Fact(name, "frozen", f"{which}, reports it paused (status {state}){marked}")


        return Fact(name, "unknown", f"{which}, reports it not running but not paused (status "
                    f"{state}): whether it stays so is not known{marked}")
    except Exception as e:
        return Fact(name, "unknown", f"could not be looked at: {type(e).__name__}: {e}")


def internet(vm: Optional["power.VmPaths"], *, thorough: bool = True) -> Fact:
    """The model's internet: whether the model's machine's way out (the egress proxy the model's ssh tunnel leads
    to) is open. `thorough`: power.check_internet, as the emergency stop checks it (its
    processes listed by their command lines: a second or two); else a quick look for the
    window: the proxy recorded for the model's machine, then anything of the model's machine's own Python
    listening on a port."""
    name = "the model's internet"
    if vm is None:
        return Fact(name, "none", "this life has no machine, so no way out")
    try:
        if thorough:
            ok, text = power.check_internet(vm, power.Before([]))
            value, detail = from_check(ok, text, "cut", "NOT CUT", "open")
            return _with_tunnel(vm, Fact(name, value, detail))
        unknown = []
        for record in power.proxy_records(vm):
            runs = _runs(record, [vm.python_exe])
            if runs:
                return _with_tunnel(vm, Fact(
                    name, "open", f"the model's machine's egress proxy (process {record['pid']}) runs"))
            if runs is None:
                unknown.append(f"whether the model's machine's egress proxy (process {record['pid']}) "
                               f"still runs could not be looked at")
        try:
            table = power.tcp_listeners()
        except OSError as e:
            return Fact(name, "unknown", f"which ports are listened on could not be read ({e})")
        named = power._named_once(vm.python_exe.name)
        for port, pids in sorted(table.items()):
            for pid in sorted(pids):
                runs = power._runs_as(pid, None, vm.python_exe, named)
                if runs:
                    unknown.append(f"process {pid}, of the model's machine's Python, listens on port "
                                   f"{port} but is not the recorded proxy; owner status looks at "
                                   f"it by its command line")
                elif runs is None:
                    unknown.append(f"which program process {pid} (named {vm.python_exe.name}), "
                                   f"listening on port {port}, runs could not be looked at")
        if unknown:
            return Fact(name, "unknown", "; ".join(dict.fromkeys(unknown)))
        return Fact(name, "cut", "no egress proxy of the model's machine runs, and nothing of the model's "
                    "machine's Python listens on any port")
    except Exception as e:
        return Fact(name, "unknown", f"could not be looked at: {type(e).__name__}: {e}")


def _with_tunnel(vm: "power.VmPaths", fact: Fact,
                 look: Optional[Callable[[int], tuple]] = None) -> Fact:
    """An "open" internet that the owner has switched off told as SWITCHED_OFF, and one whose
    proxy's ssh tunnel to the model's machine is down (`tunnel_down`) as "down": nothing passes
    then, whatever the proxy on the PC does. Anything else as it is. Never raises."""
    if fact.value != "open":
        return fact
    try:
        from .internet_switch import switched_off

        if switched_off(vm):
            return Fact(fact.name, SWITCHED_OFF,
                        f"by you: its proxy runs and refuses everything; {fact.detail}")
        why = tunnel_down(vm.root / "logs" / "egress", look)
    except Exception:
        return Fact(fact.name, "unknown", f"{fact.detail}, tunnel status not known")
    if why is None:
        return fact
    return Fact(fact.name, "down", f"{fact.detail}; but {why}: nothing passes until the proxy "
                f"has started its tunnel again, which it does by itself within a minute")


def _last_tunnel_record(folder: Path) -> Optional[dict]:
    """The egress proxy's last record of its tunnel ("tunnel-start", "tunnel-end") or of its own
    start ("listening"), from the end of its newest log (egress-<date>.jsonl; the one before it
    when the newest holds none), at most TUNNEL_LOOK_BYTES of each read; None when none is
    found there. An incomplete scan raises rather than crossing a gap."""
    try:
        with os.scandir(folder) as entries:
            logs = heapq.nlargest(
                2, (folder / e.name for e in entries if Path(e.name).match("egress-*.jsonl"))
            )
    except FileNotFoundError:
        return None
    for path in logs:
        with open(path, "rb") as f:
            f.seek(0, 2)
            end = f.tell()
            rest = b""
            read = 0
            while end > 0 and read < TUNNEL_LOOK_BYTES:
                size = min(TUNNEL_LOOK_CHUNK, end, TUNNEL_LOOK_BYTES - read)
                end -= size
                f.seek(end)
                chunk = f.read(size)
                if len(chunk) != size:
                    raise OSError("incomplete tunnel log read")
                block = chunk + rest
                read += size
                lines = block.split(b"\n")
                rest = lines[0] if end > 0 else b""
                for line in reversed(lines[1:] if end > 0 else lines):
                    if b'"event": "tunnel-' not in line and b'"event": "listening"' not in line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(record, dict) and record.get("event") in (
                            "tunnel-start", "tunnel-end", "listening"):
                        return record
            if end:
                raise OSError("tunnel history exceeds the scan limit")
    return None


def tunnel_down(folder: Path, look: Optional[Callable[[int], tuple]] = None) -> Optional[str]:
    """Why the egress proxy's ssh tunnel to the model's machine is not up, from the proxy's own log
    in `folder` (vm\\egress_proxy.py keep_tunnel): its last record of the tunnel says it ended,
    or names a tunnel process that is gone; None when it is up as far as can be told (its process
    runs, or it could not be looked at), when the proxy has not started one yet, or when the log
    has no such record. `look`: power._looked_at (tests)."""
    record = _last_tunnel_record(folder)
    if record is None or record.get("event") == "listening":
        return None
    at = record.get("time")
    when = f" at {at[11:19]}" if isinstance(at, str) and len(at) >= 19 else ""
    if record["event"] == "tunnel-end":
        code = record.get("code")
        return (f"its ssh tunnel to the model's machine ended{when}"
                + (f" (exit code {code})" if isinstance(code, int) else ""))
    pid = record.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        return None
    who, known = (look or power._looked_at)(pid)
    if who is None and known:
        return f"the process of its ssh tunnel to the model's machine (process {pid}, started{when}) is gone"
    if who is not None and not power._is_program(who[1], [power.WINDOWS_SSH]):
        return (f"the process of its ssh tunnel to the model's machine (process {pid}, started{when}) "
                f"is gone (that process id now runs another program)")
    return None


def from_check(ok: bool, text: str, passed: str, failed_prefix: str, failed: str
               ) -> tuple[str, str]:
    """(value, detail) from one of the emergency stop's checks (power.run_checks): passed,
    failed for sure (its text begins with `failed_prefix`), or not known."""
    head, _, rest = text.partition(": ")
    if ok:
        return passed, rest or text
    if head == failed_prefix:
        return failed, rest
    return "unknown", text


def gather(s: Settings, *, thorough: bool = True, lock: Optional[bool] = None,
           held: Optional[bool] = None,
           ask: Callable[["power.VmPaths"], tuple[Optional[dict], str]] = ask_control_socket,
           unread: str = "") -> Facts:
    """`unread`: why the life's settings could not be read (`s` then stands in with defaults):
    which machine is the model's is then not known, so the model's machine and internet are "unknown"."""
    if unread:
        why = "which machine is the model's could not be read: the life's settings could not be read"
        return Facts(thinking(s, lock=lock, held=held), Fact("the model's machine", "unknown", why),
                     Fact("the model's internet", "unknown", why))
    try:
        vm = power.VmPaths.for_life(s)
    except Exception:
        vm = None
        if s.world == "vm":
            return Facts(thinking(s, lock=lock, held=held),
                         Fact("the model's machine", "unknown", "which machine is the model's could not be read"),
                         Fact("the model's internet", "unknown", "which machine is the model's could not be read"))
    found = thinking(s, lock=lock, held=held), machine(vm, ask), internet(vm, thorough=thorough)
    if doubt := power.place_doubt(vm):

        found = (
            Fact(f.name, "unknown", f"{doubt}; {f.detail}") if f.value in _CALM else f
            for f in found
        )
    return Facts(*found, separate_shutdown=vm is not None and vm.scripts is None)


def from_emergency_checks(checks: list[tuple[str, bool, str]], has_machine: bool) -> Facts:
    """The three facts as the emergency stop's own checks found them (power.run_checks):
    nothing is looked at again. A name checked more than once (other lives stopped with it):
    the first that failed, else the first (this life's)."""
    found: dict[str, tuple[bool, str]] = {}
    for name, ok, text in checks:
        if name not in found or (found[name][0] and not ok):
            found[name] = (ok, text)

    def fact(name: str, key: str, passed: str, prefix: str, failed: str) -> Fact:
        if key not in found:
            return Fact(name, "unknown", "not checked")
        ok, text = found[key]


        mark = f": {prefix}: "
        if not ok and text.startswith("the life in ") and mark in text:
            return Fact(name, failed, text)
        value, detail = from_check(ok, text, passed, prefix, failed)
        return Fact(name, value, detail)
    machine_fact = fact("the model's machine", "the model's machine", "frozen", "NOT FROZEN", "running")
    if machine_fact.value == "running" and "(status suspended" in found["the model's machine"][1]:

        machine_fact = Fact("the model's machine", "suspended", machine_fact.detail)
    if machine_fact.value == "frozen":
        text = found["the model's machine"][1]
        if "(status suspended" in text:
            machine_fact = Fact("the model's machine", "suspended", machine_fact.detail + "; a suspended "
                                "guest can wake by itself")
        elif text.startswith("stopped"):
            machine_fact = Fact("the model's machine", "off", machine_fact.detail)
        elif text.startswith("none"):
            machine_fact = Fact("the model's machine", "none", machine_fact.detail)
    internet_fact = fact("the model's internet", "the model's internet", "cut", "NOT CUT", "open")
    if not has_machine and internet_fact.value == "cut":
        internet_fact = Fact("the model's internet", "none", internet_fact.detail)
    return Facts(fact("the model's thinking", "the model", "stopped", "STILL RUNNING", "running"),
                 machine_fact, internet_fact)


THREE = ("the model", "the model's machine", "the model's internet")


def emergency_lines(checks: list[tuple[str, bool, str]], has_machine: bool) -> list[str]:
    """The emergency stop's block, from its own checks: the three facts, and never "As this
    emergency stop promises" while any of its checks failed (the life, the marks, the count,
    another life's)."""
    failed = [name for name, ok, _ in checks if not ok]
    others = list(dict.fromkeys(n for n in failed if n not in THREE))
    return after_control("emergency", from_emergency_checks(checks, has_machine),
                         failed=failed, others=others)




MACHINE_PROMISE = (
    "the model's thinking stopped, the model's machine shut down and the model's internet cut"
)
CONTROLS = {

    "gentle": ("this gentle stop", "the model's thinking stopped",
               "a gentle stop leaves the model's machine running, with its way out to the internet open"),
    "now": ("this stop at once", "the model's thinking stopped",
            "a stop at once leaves the model's machine running, with its way out to the internet open"),
    "gentle_machine": ("this stop with the model's machine", MACHINE_PROMISE, ""),
    "now_machine": ("this stop at once with the model's machine", MACHINE_PROMISE, ""),
    "emergency": ("this emergency stop", "the model's thinking stopped, the model's machine frozen or off and "
                  "the model's internet cut", ""),
}


_WITH_INTERNET = {"open": "with its way out to the internet open",
                  SWITCHED_OFF: "with its internet switched off"}
LEFT_ON = tuple(_WITH_INTERNET)


def left_on(kind: str, internet_now: str) -> str:
    """What this stop leaves on by design, with the internet as it is."""
    return CONTROLS[kind][2].replace(_WITH_INTERNET["open"], _WITH_INTERNET[internet_now])


def kept(kind: str, f: Facts) -> bool:
    """Whether the facts are what the control promises."""
    if f.thinking.value != "stopped":
        return False
    if kind in ("gentle", "now"):
        return True
    if kind != "emergency":
        return (f.machine.value, f.internet.value) in (("off", "cut"), ("none", "none"))
    return f.all_stopped


def after_control(kind: str, f: Facts, *, failed: Sequence[str] = (),
                  others: Sequence[str] = ()) -> list[str]:
    """The lines said after a stop: the three facts as found, whether they are what the
    control promises, and exactly what stays active. `failed`: names of the stop's own checks
    that failed (the emergency stop's), `others` those of them that are not one of the three
    facts: then it is never said to be what the stop promises."""
    what, promise, by_design = CONTROLS[kind]
    out = [f"After {what}, as found:"] + ["  " + line for line in f.lines()]
    active = []
    if f.thinking.value in ("running", "stopping"):
        active.append(f"the model's thinking ({f.thinking.value})")
    if f.machine.value == "running":
        active.append("the model's machine (running)")
    if f.machine.value == "suspended":
        active.append("the model's machine (suspended: it can wake by itself)")
    if f.internet.value == "open":
        active.append("the model's way out to the internet (open)")
    if f.internet.value == SWITCHED_OFF:
        active.append("the proxy of the model's internet (switched off: it lets nothing out)")
    if f.internet.value == "down":
        active.append("the model's way out to the internet (down for now: its proxy runs and starts "
                      "its tunnel again by itself)")
    unknown = [x.name for x in (f.thinking, f.machine, f.internet) if x.value == "unknown"]
    if kept(kind, f) and not failed:
        line = f"As {what} promises: {promise}."
    else:
        line = f"NOT what {what} promises ({promise})."
    if others:
        line += " Its checks that failed: " + ", ".join(others) + " (see above)."
    if active:
        line += " Still active: " + "; ".join(active) + "."
    elif not unknown:
        line += " Nothing of the model's is active."
    if unknown:
        line += " Not known: " + ", ".join(unknown) + "."
    if (
        by_design
        and f.thinking.value == "stopped"
        and f.machine.value == "running"
        and f.internet.value in LEFT_ON
    ):
        line += f" By design, {left_on(kind, f.internet.value)}" + f.shutdown_advice(status=False)
    return out + [line]
