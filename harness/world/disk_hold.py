"""The file system of the model's machine, held still while its disk is copied (a checkpoint of a run
at work, harness/save_hold.py).

Writing out what is in memory (`sync`) is not enough: a file that is being written at that very
moment comes back torn. So Linux itself is asked to hold the file system (`fsfreeze`): what is under
way is finished, everything is on the disk, and whoever writes waits. Nobody can tell it from a
slow disk.

It can never stay held. The machine lets go by itself after HELD_FOR, counted there, and at once
when the connection ends, whatever ended it: this PC, the network, this program. Should the one that
holds it be killed there or fail, another one started beforehand lets go: it tries for two minutes,
because a slow disk can come to rest long after it was asked. Whether the copy fell into the
held time is said by the machine: only if it held until it was told that the copy is made.

The programs travel on standard input, so no log of the machine holds more than the name of a shell,
and its list of processes a shell, a `sleep` and, while the disk comes to rest, `fsfreeze`."""

import queue
import secrets
import subprocess
import sys
import threading
import time
from contextlib import suppress

from .files import FilesUnavailable
from .shell import SSH_FAILURE, WAIT_SLICE, _kill, start_tied

HELD_FOR = 4
LIMIT = 30
TRIES = 15
FREEZE = "/usr/sbin/fsfreeze"


_ROOT = (
    '[ "$(/usr/bin/id -u)" = 0 ] && exec /bin/bash --noprofile --norc -s; '
    "exec /usr/bin/sudo -n /bin/bash --noprofile --norc -s"
)

_PROGRAM = """{{
trap '' HUP PIPE INT TERM
echo begun
if [ ! -x {freeze} ]; then echo cannot; exit; fi
sync
setsid bash --noprofile --norc -s <<'other' >/dev/null 2>&1 &
{{ for n in {{1..{tries}}}; do sleep {later}; {freeze} -u / && exit; done; exit; }}
other
other=$!
if {freeze} -f / 2>/dev/null; then
  echo held
  said=
  read -r -t {seconds} said
  if {freeze} -u / 2>/dev/null; then
    kill -9 -- -$other 2>/dev/null
    if [ "$said" = copied ]; then echo whole; else echo late; fi
  else
    echo late
  fi
else
  kill -9 -- -$other 2>/dev/null
  echo cannot
fi
exit
}}
"""


class DiskHold:
    """From its making until `release` or `end`. `held` False: this machine cannot do it. A machine
    that does not answer is FilesUnavailable."""

    def __init__(self, shell, look=lambda: None):
        token = secrets.token_hex(8)
        group = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        self.held = False
        self._look = look
        self._lines = queue.SimpleQueue()
        try:
            self._proc = start_tied(
                shell.launch(shell.own_command(_ROOT, LIMIT + 2 * HELD_FOR, token, root=True)),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                **group,
            )
        except OSError as error:
            raise FilesUnavailable(f"ssh could not be started: {error}") from None
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        try:
            times = {"seconds": HELD_FOR, "later": 2 * HELD_FOR, "tries": TRIES}
            self._tell(_PROGRAM.format(freeze=FREEZE, **times))
            if self._until({token}, LIMIT) is None:
                raise FilesUnavailable("the machine was not reached")
            if self._until({"begun"}, LIMIT) is None:
                if self._code() in (None, SSH_FAILURE):
                    raise FilesUnavailable("the connection to the machine was lost")
                return
            said = self._until({"held", "cannot"}, LIMIT)
            if said is None:
                raise FilesUnavailable("the machine was lost, or did not come to rest in time")
            self.held = said == "held"
            self._look = lambda: None
        except BaseException:
            self.end()
            raise

    def release(self) -> bool:
        """The copy is made: let go. Whether nothing could be written until now."""
        try:
            if not self.held:
                return False
            with suppress(FilesUnavailable):
                self._tell("copied\n")
            said = self._until({"whole", "late"}, LIMIT)
            if said is None:
                raise FilesUnavailable("the connection to the machine was lost")
            return said == "whole"
        finally:
            self.end()

    def end(self) -> None:
        """Let go, whatever was answered: with its input the machine loses its reason to hold."""
        self.held = False
        with suppress(OSError):
            self._proc.stdin.close()
        if self._code() is None:
            _kill(self._proc)
            self._code()
        self._reader.join(2)
        if not self._reader.is_alive():
            self._proc.stdout.close()

    def _read(self) -> None:
        with suppress(OSError, ValueError):
            for line in iter(self._proc.stdout.readline, b""):
                self._lines.put(line.decode(errors="replace").strip())
        self._lines.put(None)

    def _tell(self, words: str) -> None:
        try:
            self._proc.stdin.write(words.encode())
            self._proc.stdin.flush()
        except OSError:
            raise FilesUnavailable("the connection to the machine was lost") from None

    def _until(self, wanted: set[str], limit: float) -> str | None:
        """The first of these lines. None: the machine ended before one of them. In short waits,
        because on Windows an interrupt (a stop at once) is seen only between them."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            self._look()
            with suppress(queue.Empty):
                line = self._lines.get(timeout=WAIT_SLICE)
                if line is None or line in wanted:
                    return line
        raise FilesUnavailable("no answer from the machine")

    def _code(self) -> int | None:
        with suppress(subprocess.TimeoutExpired):
            return self._proc.wait(2)
        return None
