"""The harness's record, on this PC, of its runs on the model's machine that a stop may cut off, and
the act that ends such a run there (Settings.stop_cut_runs: on for a new life; a life begun
before has neither).

WHY. A run on the model's machine is a `timeout -k 5 N ... bash -c` started through ssh. Ending the ssh
here (a stop at once, an emergency stop, the PC switch calling off a watch's run, a files round
called off) does not end the command there: it went on to its own time limit (seen on the real
machine: the model's 5.5-minute job ran on after an emergency stop, its output lost). The
owner: commands stop too.

HOW A RUN IS KNOWN THERE. With the setting on, every command a SshShell sends carries the run's
token in the environment of the `timeout` process alone (shell.remote_command: `HARNESS_RUN=<token>
timeout ... env -u HARNESS_RUN bash -lc ...`; the harness's own commands empty their
environment with `env -i` and take it out with `env -u` too: shell.harness_command), so nothing
the model runs sees it in its environment. GNU timeout
puts itself at the head of a process group of its own (setpgid(0, 0)), and everything the command
starts stays in that group unless it leaves it (setsid, or a shell with job control). So a run is
found there as: the one process whose environment holds exactly HARNESS_RUN=<token> and which
heads its own process group; ending that group ends the command and what it started in the
group, nothing else. A job the model put in the background in an earlier call is in that earlier call's
group (headed by a timeout long gone, with another token), so it is never reached; neither is
anything that left the cut call's group.

THE RECORD (`data/cut-runs/<token>.json`, never on the model's machine). A run that may be cut is
written here before it is sent, and taken out when it ends by itself (its result came back, or
its own time limit passed). Which runs: the model's shell calls (with the call's id, so the line the model is
shown for the cut call can be true), the watches' runs and the files record's rounds. What is
left in it was cut. Only records bound to this ledger's location and directory identity
are acted on. Copies, older records without that evidence and unreadable records stay
on disk for inspection. Checks take place:
- at a gentle stop, a stop at once or the PC switch (the model's machine keeps running): the run's group
  is ended there, best effort and bounded (loop.Harness shutdown, after the model server is
  stopped; a watch's run or a files round called off by the PC switch, in its own thread);
- at the next start, before the model does anything: whatever is still recorded (the only moment after
  an emergency stop, which freezes the model's machine at once).
Each act says, per run: ended (`STOPPED`: the group was ended and nothing of it is left alive),
not found (`GONE`: no matching group observed, not evidence of launch), or some of
it left alive (`LEFT`: a process of the group could not be ended, one of root's after sudo, say).
No answer: nothing is known, and the run stays recorded for the next act."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Optional


MARK = "HARNESS_RUN"
FOLDER = "cut-runs"


STOP_ACT_SECONDS = 2.0

START_ACT_SECONDS = 15.0

STOPPED, GONE, LEFT = "stopped", "gone", "left"
_TOKEN = re.compile(r"[0-9a-f]{8,64}")


def end_script(tokens: list[str]) -> str:
    """The command that ends the runs with these tokens on the model's machine (bash, as the harness's
    own commands run there: no startup file, an emptied environment; as root, through sudo,
    where the harness has its own account there (Settings.vm_harness_user, SshShell.end_runs):
    then no process of the model's account can signal, trace or outlive it, and it reads
    the environment of every process; without that account, as the model's account, after its
    ~/.bashrc, as before). For each process whose
    environment holds exactly MARK=<token> and which heads its own process group, the whole
    group is sent SIGKILL; then, for at most about 0.3 s, it looks whether any process of those
    groups is still alive (not a zombie). Prints `S <token> <group>` for each group ended,
    `L <token>` for each with a process still alive after that, and `E` last (so an answer cut
    short is never read as "nothing found"). An incomplete scan prints I instead of E."""
    for t in tokens:
        if not _TOKEN.fullmatch(t):
            raise ValueError(f"not a token: {t!r}")


    return (
        "g=' '; final=E\n"
        "stat_fields() {\n"
        "  p=${s#/proc/}; p=${p%/stat}\n"
        '  { IFS= read -r l < "$s"; } 2>/dev/null || return 1\n'
        "  [[ $l =~ ^([0-9]+)\\ \\((.*)\\)\\ ([a-zA-Z])\\ [0-9]+\\ ([0-9]+)\\  ]] || return 1\n"
        "  name=${BASH_REMATCH[2]} state=${BASH_REMATCH[3]} group=${BASH_REMATCH[4]}\n"
        '  [ "${BASH_REMATCH[1]}" = "$p" ]\n'
        "}\n"
        "is_leader() {\n"
        '  [ "$name" = timeout ] && [ "$group" = "$p" ] && [ "$p" -gt 1 ]\n'
        "}\n"


        "leaders=()\n"
        "for s in /proc/[0-9]*/stat; do\n"
        "  stat_fields || { final=I; continue; }\n"
        "  is_leader || continue\n"
        '  leaders+=("$s")\n'
        "done\n"

        'for s in "${leaders[@]}"; do\n'
        "  stat_fields && is_leader || { final=I; continue; }\n"
        "  k=''; seen=''\n"

        "  { while IFS= read -r -d '' e; do\n"
        "    seen=1\n"
        f"    case $e in {MARK}=*) t=${{e#{MARK}=}};; *) continue;; esac\n"
        "    case $t in ''|*[!0-9a-f]*) continue;; esac\n"
        f"    case ' {' '.join(tokens)} ' in *\" $t \"*) k=$t;; esac\n"
        '  done < "/proc/$p/environ"; } 2>/dev/null || { final=I; continue; }\n'
        '  [ -n "$seen" ] && [ -z "$e" ] || { final=I; continue; }\n'
        '  [ -n "$k" ] || continue\n'
        '  kill -KILL -- "-$p" 2>/dev/null || { final=I; continue; }\n'
        '  echo "S $k $p"; g="$g$p:$k "\n'
        "done\n"
        "left=''\n"


        "if [ \"$g\" != ' ' ]; then\n"
        "  for i in 1 2 3 4; do\n"
        "    left=''; torn=''\n"
        "    for s in /proc/[0-9]*/stat; do\n"
        "      stat_fields || { torn=1; break; }\n"
        '      [ "$state" != Z ] || continue\n'
        '      case $g in *" $group:"*) x=${g#*" $group:"}; left="$left ${x%% *}";; esac\n'
        "    done\n"
        '    [ -z "$torn" ] && [ -z "$left" ] && break\n'
        '    [ "$i" = 4 ] || sleep 0.1\n'
        "  done\n"
        "  if [ -n \"$torn\" ]; then final=I; left=''; fi\n"
        "fi\n"
        'if [ -n "$left" ]; then\n'
        "  { left=$(printf '%s\\n' $left | sort -u); } 2>/dev/null || { final=I; left=''; }\n"
        '  for t in $left; do echo "L $t"; done\n'
        "fi\n"
        'echo "$final"\n'
    )


def read_ended(output: str, tokens: list[str]) -> dict[str, str] | None:
    """Return outcomes, {} for an incomplete scan, or None for a malformed reply.

    An incomplete scan leaves this batch pending without blocking independent batches.
    """
    lines = output.splitlines()
    if not lines or lines[-1] not in ("E", "I"):
        return None
    outcomes = dict.fromkeys(tokens, GONE)
    for line in lines[:-1]:
        match line.split():
            case ["S", token, group] if (
                outcomes.get(token) == GONE and re.fullmatch("[1-9][0-9]*", group) and group != "1"
            ):
                outcomes[token] = STOPPED
            case ["L", token] if outcomes.get(token) == STOPPED:
                outcomes[token] = LEFT
            case _:
                return None
    return outcomes if lines[-1] == "E" else {}


class Ledger:
    """The record of runs that may be cut (one file a run, in `folder`). Never raises into a
    run: a record that cannot be written leaves the run unrecorded (as before this record),
    and says so in the host log."""

    def __init__(self, folder: Path, log: Callable[[str], None] = lambda text: None):
        self.folder = Path(folder)
        self.log = log
        self._local = threading.local()
        self._lock = threading.Lock()
        self._acting: set[str] = set()



        self.ender: Optional[Callable[[list[str], float], Optional[dict]]] = None
        self.inline_ok: Callable[[], bool] = lambda: False



    @contextmanager
    def labelled(self, what: str, call: Optional[str] = None) -> Iterator[None]:
        """Runs of this thread inside the block are recorded as `what` (for a shell call:
        `call`, the tool call's id)."""
        before = getattr(self._local, "label", None)
        self._local.label = {"what": what, "call": call}
        try:
            yield
        finally:
            self._local.label = before

    def begin_labelled(self, token: str) -> bool:
        """Record a run about to be sent, if this thread is inside `labelled`. Whether it was."""
        label = getattr(self._local, "label", None)
        if label is None:
            return False
        return self.begin(token, label["what"], label.get("call"))

    def begin(self, token: str, what: str, call: Optional[str] = None) -> bool:
        """Record a run about to be sent. A run cut here may never have started there."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._write(
                self._path(token),
                {
                    "token": token,
                    "what": what,
                    "call": call,
                    "began": time.time(),
                    "pid": os.getpid(),
                    "answered": False,
                    "ledger": self._identity(),
                },
            )
            return True
        except OSError as e:
            self._say(
                f"a run on the model's machine could not be recorded ({e}); if a stop cuts it "
                f"off, it is not ended there"
            )
            return False

    def answered(self, token: str, relay_code: int | None = None) -> None:
        """A greeting and an optional wrapper status. Neither confirms launch."""
        try:
            path = self._path(token)
            r = json.loads(path.read_text(encoding="utf-8"))
            r["answered"] = True
            if relay_code is not None:
                r["relay_code"] = relay_code
            self._write(path, r)
        except (OSError, ValueError):
            pass

    @staticmethod
    def _write(path: Path, record: dict) -> None:
        """Written whole or not at all (a temporary file, then replaced): a harness ended by
        force mid-write never leaves a record that cannot be read."""
        temp = path.with_name(f"{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(temp, "w", encoding="utf-8") as f:
                f.write(json.dumps(record))
            os.replace(temp, path)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    def end(self, token: str) -> None:
        """The run ended by itself (or was dealt with): taken out of the record."""
        try:
            self._path(token).unlink(missing_ok=True)
        except OSError:
            pass

    def _identity(self) -> str:
        """Bind records to the directory across restarts, without storing host paths."""
        info = self.folder.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or not info.st_ino
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError("cut-run directory identity unavailable")
        created = getattr(info, "st_birthtime_ns", None)
        location = f"{info.st_dev}:{info.st_ino}:{created}:{self.folder.absolute()}"
        return hashlib.sha256(os.fsencode(location)).hexdigest()

    def entries(self) -> list[dict]:
        """Readable records of this ledger, oldest first."""
        out = []
        unverified = 0
        try:
            identity = self._identity()
            paths = list(self.folder.glob("*.json"))
        except FileNotFoundError:
            return out
        except OSError:
            self._say("the cut-run folder could not be read or its ownership verified")
            return out
        for path in paths:
            try:
                r = json.loads(path.read_text(encoding="utf-8"))
                if (
                    isinstance(r, dict)
                    and isinstance(r.get("token"), str)
                    and _TOKEN.fullmatch(r["token"])
                    and path.stem == r["token"]
                    and type(r.get("began")) in (int, float)
                    and math.isfinite(r["began"])
                ):
                    if r.get("ledger") == identity:
                        out.append(r)
                    else:
                        unverified += 1
            except (OSError, ValueError, OverflowError, RecursionError):
                continue
        if unverified:
            self._say(f"{unverified} run record(s) with unverified ownership, left unchecked")
        if skipped := len(paths) - len(out) - unverified:
            self._say(f"{skipped} run record(s) unreadable or invalid, left unchecked")
        return sorted(out, key=lambda r: r["began"])



    def claim(self, tokens: list[str]) -> list[str]:
        """The tokens no other act is on, now claimed by the caller (`release` after)."""
        with self._lock:
            mine = [t for t in tokens if t not in self._acting]
            self._acting.update(mine)
            return mine

    def release(self, tokens: list[str]) -> None:
        with self._lock:
            self._acting.difference_update(tokens)

    def cut(self, token: str) -> None:
        """A run of this thread was cut off here (called off: Cancelled). Ended there at once,
        in this thread, when `inline_ok()` (the PC switch, or a round ended for its own
        reasons); otherwise (a stop under way, an emergency stop, the loop's own thread) it
        stays recorded, for the act at the stop or at the next start. Never raises."""
        try:
            if threading.current_thread() is threading.main_thread() or \
                    self.ender is None or not self.inline_ok():
                return
            mine = self.claim([token])
            if not mine:
                return
            try:
                found = self.ender(mine, STOP_ACT_SECONDS)
            finally:
                self.release(mine)
            if found is not None and found.get(token) == GONE:
                self._say(f"no group found for cut run ({token}), left for the next stop or start")
            elif found is not None:
                self._say(f"a run cut off on the model's machine ({token}) was {said(found[token])} at "
                          f"once")
                self.end(token)
            else:
                self._say(f"a run cut off on the model's machine ({token}) could not be ended at once; "
                          f"it is tried again at the next stop or start")
        except Exception as e:
            self._say(f"a run cut off could not be ended at once: {type(e).__name__}: {e}")

    def _path(self, token: str) -> Path:
        if not _TOKEN.fullmatch(token):
            raise ValueError(f"not a token: {token!r}")
        return self.folder / f"{token}.json"

    def _say(self, text: str) -> None:
        try:
            self.log(text)
        except Exception:
            pass


def relay_status(entry: dict) -> int | None:
    """Only a saved relay report with its greeting can supply a wrapper status."""
    code = entry.get("relay_code")
    if entry.get("answered") is True and type(code) is int and code in range(256):
        return code
    return None


def call_results(entries: list[dict], found: dict[str, str], at: str) -> dict[str, str | int]:
    """Retain verified group outcomes or the reported wrapper status on a clean miss."""
    calls = {}
    for entry in entries:
        call = entry.get("call")
        if entry.get("what") != "shell" or not isinstance(call, str):
            continue
        outcome = found.get(entry["token"])
        if outcome == STOPPED:
            calls[call] = at
        elif outcome == GONE and (code := relay_status(entry)) is not None:
            calls[call] = code
    return calls


def finish(
    entries: list[dict],
    found: dict[str, str],
    at: str,
    end: Callable[[str], None],
    log: Callable[[str], None],
) -> None:
    """Retire confirmed records after saving call outcomes. A launch may lag its greeting."""
    for entry in entries:
        token = entry["token"]
        outcome = found.get(token)
        if outcome not in (STOPPED, GONE, LEFT):
            continue
        if at == "stop" and outcome == GONE and relay_status(entry) is None:
            log(f"no group found for cut run ({token}), left for the next start")
            continue
        end(token)
        log(
            f"a {entry.get('what')} run on the model's machine cut off by a stop ({token}) was "
            f"{said(outcome)} at the {at}"
        )


def said(outcome: str) -> str:
    """An outcome in the words of the host log."""
    return {
        STOPPED: "ended",
        GONE: "not found",
        LEFT: "ended in part (a process of its group was still alive)",
    }.get(outcome, outcome)
