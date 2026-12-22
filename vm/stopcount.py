"""The stop counts, as the machine's side reads them (vm\\start.ps1, vm\\supervise.py), with
nothing from the harness: only the standard library, so the machine's own Python runs it.

Every stop counts up the life's stop count (data\\control\\stop-generation) as its first act,
and a stop of the machine (an emergency stop, a gentle stop with the machine, the fallback)
also the model's machine's (run\\stop-generation). A start reads both as its first act (Start
the model.cmd: `python -m harness.power --life <folder> generation`), and, once its resume is done,
records them here as the start the machine may run for (run\\start-authorized.json,
`harness.power ... authorize`). Whatever on the machine's side would un-stop the model first looks
whether both counts are still the ones recorded: when either has moved on, a stop was made
after that start began, and nothing is started.

The machine's un-stopping acts and their guards (harness\\power.py lists the harness's):
  - start.ps1 starting QEMU and its supervisor (Start the model.cmd passes -Authorized): `check`
    immediately before Start-Process, and an emergency mark refuses it too;
  - supervise.py starting QEMU (its first start, and again after a guest reboot): `authorized`
    before every start, and the emergency mark;
  - supervise.py starting the first proxy of a QEMU run: `authorized`, and the mark;
  - supervise.py's proxy keeper starting a proxy again after an emergency stop was resumed:
    `authorized`, the mark away at two looks in a row, and the mark looked at again right
    after the start (a proxy started into a stop is ended at once);
  - Start the model.cmd, after start.ps1 has returned: `harness.power ... still`; if a count moved
    meanwhile, the machine is stopped again (vm\\stop.ps1), unless a later start has taken it
    over since (`taken-over`): that one's record is then here, written before it let the machine
    run, and the machine is no longer the earlier start's to stop.
A machine started by hand (start.ps1 without -Authorized) is a deliberate start: only the
emergency mark guards it, as before.

    python -I stopcount.py check <run folder> [cpus memory_mb]    exit 0 for a matching launch
    python -I stopcount.py window <run folder> <counts> <life> <id> <current machine count>
        exit 0 only for a positively verified conditional stop, 3 for takeover, 2 if unknown
    python -I stopcount.py taken-over <run folder> <counts> <life>
                                                  exit 3: the record is a later start's than
                                                  the one that began at <counts> ("<life's>+
                                                  <machine's>") for that life folder; 0: not
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional

AUTH_FILE = "start-authorized.json"


def read(path: Optional[str]) -> Optional[str]:
    """A stop count's value: "0" when its file is not there, None when it cannot be read."""
    if not path:
        return None
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return "0"
    except (OSError, ValueError):
        return None
    return text or None


def valid_count(value) -> bool:
    """Both the initial zero and a complete generation written by a stop are valid."""
    return isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]*-[a-f0-9]{8}", value) is not None


def valid_window(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


WINDOW_COUNT = "window-generation"


def effective_count(raw, receipt=None):
    """A close counts only against its exact base. An independent stop always wins."""
    if not valid_count(raw):
        return None
    if receipt is None:
        return raw
    base, _, closed = receipt.partition("+")
    if not valid_count(base) or not valid_count(closed) or closed in ("0", base):
        return None
    return closed if base == raw else raw


def machine_count(run_dir: Path):
    path = run_dir / "stop-generation"
    raw = read(path)
    try:
        receipt = (run_dir / WINDOW_COUNT).read_text(encoding="ascii")
    except FileNotFoundError:
        receipt = None
    except (OSError, ValueError):
        return None
    return effective_count(raw, receipt) if read(path) == raw else None


def _path(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("missing path")
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("relative path")
    return path


def read_start(run_dir: Path, *, resources: list[str] | None = None) -> dict:
    """Check both counters before using a record as evidence for any operation."""
    record = json.loads((run_dir / AUTH_FILE).read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not all(
        valid_count(record.get(k)) for k in ("life", "machine")
    ):
        raise ValueError("invalid counts")
    if _path(record.get("machine_count")) != run_dir / "stop-generation":
        raise ValueError("wrong machine counter")
    path = _path(record.get("life_count"))
    if "life_folder" in record:
        folder = _path(record["life_folder"])
        if path != folder / "data" / "control" / "stop-generation":
            raise ValueError("wrong life counter")
    if "window" in record and ("life_folder" not in record or not valid_window(record["window"])):
        raise ValueError("invalid window")
    if resources is not None and not resources_match(record, resources):
        raise ValueError("the resource profile does not match the recorded start")
    return record


def resources_match(record: dict, arguments: list[str]) -> bool:
    """An absent pair selects the original defaults. A partial pair never matches."""
    if "machine_cpus" not in record and "machine_memory_mb" not in record:
        return not arguments
    cpus, memory = record.get("machine_cpus"), record.get("machine_memory_mb")
    return type(cpus) is int and type(memory) is int and arguments == [str(cpus), str(memory)]


def authorized(run_dir: Path, *, resources: list[str] | None = None) -> tuple[bool, str]:
    """Whether both counts are still the ones the start recorded (True), with why not."""
    try:
        record = read_start(Path(run_dir), resources=resources)
        life_file, life = record["life_count"], record["life"]
        machine = record["machine"]
    except FileNotFoundError:
        return False, "no start has recorded the counts it began at"
    except (OSError, ValueError, KeyError, TypeError) as e:
        return False, f"the start's record of the counts cannot be read ({type(e).__name__})"
    now_life = read(life_file)
    now_machine = machine_count(Path(run_dir))
    if now_life is None or now_machine is None:
        return False, "a stop count cannot be read"
    if now_life != life:
        return False, (f"the life's stop count moved on ({life} -> {now_life}): a stop was made "
                       f"after the start began")
    if now_machine != machine:
        return False, (f"the model's machine's stop count moved on ({machine} -> {now_machine}): a stop of "
                       f"the model's machine was made after the start began")
    return True, "both stop counts are the ones the start began at"


TAKEN_OVER = 3


def taken_over(run_dir: Path, counts: str, life: str) -> bool:
    """Whether the machine is now a later start's than the one that began at `counts` for the
    life folder `life`: the record names other counts, or another life. True only when that is
    read for sure (a record held for a moment is read again); a record that is missing or
    cannot be read shows no later start. The conditional script needs positive proof."""
    for _ in range(20):
        try:
            record = read_start(Path(run_dir))
            recorded, folder = f"{record['life']}+{record['machine']}", record.get("life_folder")
            break
        except FileNotFoundError:
            return False
        except OSError:
            time.sleep(0.05)
        except (ValueError, KeyError, TypeError, AttributeError):
            return False
    else:
        return False
    if recorded != counts:
        return True
    try:
        return bool(folder) and not os.path.samefile(folder, life)
    except (OSError, TypeError, ValueError):
        return False


def _absent(path):
    try:
        path.stat()
    except FileNotFoundError:
        return True
    return False


def window_status(run_dir: Path, counts: str, life: str, window: str, machine: str) -> int:
    """A conditional shutdown needs the same start and no intervening machine stop."""
    try:
        record = read_start(run_dir)
        control = _path(life) / "data" / "control"
        if not window or not record.get("window") or not valid_count(machine):
            return 2
        if (
            record["window"] != window
            or counts != f"{record['life']}+{record['machine']}"
            or not os.path.samefile(record["life_folder"], life)
        ):
            return TAKEN_OVER
        if (
            (control / "window-id").read_text(encoding="ascii") != window
            or not _absent(control / "emergency")
            or not _absent(run_dir.parent / "emergency-stop.txt")
            or machine_count(run_dir) != machine
        ):
            return 2
    except (OSError, ValueError, KeyError, TypeError):
        return 2
    return 0


def main(argv: list[str]) -> int:
    window_arguments = 6
    if len(argv) == window_arguments and argv[0] == "window":
        return window_status(Path(argv[1]), *argv[2:])
    if len(argv) == 4 and argv[0] == "taken-over":
        return TAKEN_OVER if taken_over(Path(argv[1]), argv[2], argv[3]) else 0
    if len(argv) not in (2, 4) or argv[0] != "check":
        print(__doc__)
        return 2
    ok, why = authorized(Path(argv[1]), resources=argv[2:])
    print(why)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
