"""Where this copy's machine, its port and its programs are.

`place-pointer.txt`, in the folder above this one, names one text file (place.txt), and that file
says where everything is. This is the one reader for Python. The machine's scripts and the
emergency stop's fallback have their own (vm\\place.ps1), and `Start the model.cmd` reads the one
line it needs, so that no stop depends on another part. The three follow the same rules, checked
against the same examples (tests/place_cases.py):

    place-pointer.txt  one line of plain ASCII: a full path, or one that begins with
                       %LOCALAPPDATA%\\ or .\\ (the pointer's own folder)
    place.txt          name = value without spaces around the "=", UTF-8 without a byte order mark
    both               empty lines and lines that begin with # say nothing

Every name of NEEDED has its line. An empty value says that there is none. Anything else than
these rules, and the whole file counts as unread: a start is refused, and a stop goes on with what
the run's own settings and the list of processes show, and ends as NOT KNOWN.

A copy can have a second machine (app/second_machine.py makes it). SECOND, beside the place file and
with the same rules, says its folder and its port. That folder is always SECOND_MACHINE beside the
first one's, a real folder and no link, so that neither can lie in the other or be the other. The
place file itself never says anything of it."""

import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

POINTER = "place-pointer.txt"
SECOND = "place-2.txt"
SECOND_MACHINE = "machine-2"
NEEDED = ("machine", "ssh port", "engine", "model", "embedding")
OPTIONAL = ("machine name", "vision", "lora", "runs", "backups")
LARGEST = 65536
LAST_PORT = 65535

MACHINE_NAME = "his-machine"


NEUTRAL_NAME = "computer"
_PART = r'[^\\/:*?"<>|\x00-\x1f]*[^\\/:*?"<>|\x00-\x1f. ]'
_PATH = re.compile(rf"[A-Za-z]:(?:\\{_PART})+")

_MACHINE = re.compile(r"[ -~]*")
_LOCAL = "%LOCALAPPDATA%\\"

NOWHERE = Path("C:\\<not known>")


if sys.platform == "darwin":
    NOWHERE = Path("/<no configured location>")


class PlaceError(Exception):
    """The place file could not be used."""


@dataclass(frozen=True)
class Place:
    machine: Path | None = None
    ssh_port: int | None = None
    machine_name: str = MACHINE_NAME
    engine: Path | None = None
    model: Path | None = None
    vision: Path | None = None
    lora: Path | None = None
    embedding: Path | None = None
    backups: Path | None = None
    folder: Path | None = None
    problem: str = ""


def _lines(path: Path, what: str) -> list[str]:
    try:
        with path.open("rb") as file:
            raw = file.read(LARGEST + 1)
        text = raw.decode("utf-8")
    except (OSError, ValueError):
        raise PlaceError(f"{what} is missing or could not be read") from None
    if len(raw) > LARGEST:
        raise PlaceError(f"{what} is too large")
    lines = (line.removesuffix("\r") for line in text.split("\n"))
    return [line for line in lines if line and not line.startswith("#")]


def _pointed(folder: Path) -> Path:
    lines = _lines(folder / POINTER, POINTER)
    line = lines[0] if len(lines) == 1 else ""
    if sys.platform == "darwin":
        from macos.launch import pointer
        path = pointer(folder, line)
        if path is None:
            raise PlaceError(f"Invalid file path in {POINTER}")
        return path
    whole = line
    if line.startswith(_LOCAL):
        whole = os.environ.get("LOCALAPPDATA", "") + line[len(_LOCAL) - 1 :]
    elif line.startswith(".\\"):
        whole = str(folder) + line[1:]
    if not line.isascii() or not _PATH.fullmatch(whole):
        raise PlaceError(f"{POINTER} does not name one file")
    return Path(whole)


def _checked(name: str, value: str) -> str:
    good = _PATH.fullmatch(value) is not None
    if sys.platform == "darwin":
        from macos.launch import valid_location
        good = valid_location(value)
    if name == "ssh port":
        good = bool(re.fullmatch("[1-9][0-9]{0,4}", value)) and int(value) <= LAST_PORT
    elif name == "machine name":
        good = re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value) is not None
    elif name == "machine":
        good = good and _MACHINE.fullmatch(value) is not None
        good = good and not set("%,") & set(value)
    if value and not good:
        raise PlaceError(f'"{name}" in the place file could not be read')
    return value


def read(folder: Path) -> Place:
    """The place file of the copy in `folder`. PlaceError when it cannot be used."""
    return _of(_pointed(Path(folder)))


def _of(file: Path) -> Place:
    values = {}
    for line in _lines(file, "the place file"):
        name, equals, value = line.partition("=")
        if not equals or name not in NEEDED + OPTIONAL or name in values:
            raise PlaceError("the place file has a line that could not be read")
        values[name] = _checked(name, value)
    if any(name not in values for name in NEEDED):
        raise PlaceError("a line of the place file is missing")
    if bool(values["machine"]) != bool(values["ssh port"]):
        raise PlaceError("the place file names a machine without its port, or the reverse")

    def path(name: str) -> Path | None:
        return Path(values[name]) if values.get(name) else None

    return Place(
        machine=path("machine"),
        ssh_port=int(values["ssh port"]) if values["ssh port"] else None,
        machine_name=values.get("machine name") or MACHINE_NAME,
        engine=path("engine"),
        model=path("model"),
        vision=path("vision"),
        lora=path("lora"),
        embedding=path("embedding"),
        backups=path("backups"),
        folder=file.parent,
    )


def found(folder: Path) -> Place:
    """The place file, or what is wrong with it: reading it must never keep a stop from going on."""
    try:
        return read(folder)
    except PlaceError as error:
        return Place(problem=str(error))


HERE = found(Path(__file__).resolve().parents[1])

INSTALLED = (Path(__file__).resolve().parents[1] / "Host.exe").is_file()


def second(first: Place | None = None) -> Place:
    """The second machine of the copy whose place file says `first` (this one's). Empty when there
    is none. Read anew each time, for it can be made while the application runs."""
    first = first or HERE
    if first.folder is None or sys.platform == "darwin":
        return Place()
    file = first.folder / SECOND
    try:
        file.lstat()
    except FileNotFoundError:
        return Place()
    except OSError:
        return Place(folder=first.folder, problem=f"{SECOND} could not be looked for")
    try:
        found = _of(file)
        if first.machine is None or not same_folder(found.machine, beside(first.machine)):
            raise PlaceError(f"it does not name {SECOND_MACHINE} beside the first machine")
        if same_folder(found.machine, first.machine) or found.ssh_port == first.ssh_port:
            raise PlaceError("it names the folder or the port of the first machine")
        if _is_link(found.machine) or _is_link(first.machine):
            raise PlaceError("a machine's folder is a link to another one")
        return found
    except PlaceError as error:
        return Place(folder=first.folder, problem=f"{SECOND}, of the second machine: {error}")


def beside(machine: Path) -> Path:
    """Where the second machine of the copy with this first one is."""
    return machine.parent / SECOND_MACHINE


def _is_link(folder: Path) -> bool:
    try:
        return bool(folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def same_folder(a: Path | None, b: Path | None) -> bool:
    return None not in (a, b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(
        os.path.abspath(b)
    )


_SCRIPTS_TAKE = (
    '. "$PSScriptRoot\\place.ps1"',
    "$Place = Read-Place (Split-Path $PSScriptRoot -Parent)",
    "$VmRoot = Get-PlacedMachine $Place",
)
_OR_SECOND = " -Second:$Second"


def of_scripts(scripts: Path, machine: Path | None = None) -> Place:
    """The place the machine's scripts in `scripts` act on, by reading and never by running them:
    the place file's, or with -Second the second one's, when they know that and it is `machine`.
    PlaceError unless their config.ps1 begins by taking it from these files, once."""
    try:
        text = (scripts / "config.ps1").read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        raise PlaceError("the machine's scripts could not be read") from None
    code = [" ".join(line.split()) for line in text.splitlines()]
    code = [line for line in code if line and not line.startswith("#")]
    writes = re.findall(r"\$(place|vmroot)\s*[-+*/%]?=", text.casefold())
    either = code[1:2] == [_SCRIPTS_TAKE[1] + _OR_SECOND]
    if either:
        code[1] = _SCRIPTS_TAKE[1]
    if tuple(code[:3]) != _SCRIPTS_TAKE or writes != ["place", "vmroot"]:
        raise PlaceError("the machine's scripts do not take their folder from the place file")
    first = read(scripts.parent)
    other = second(first) if either else Place()
    return other if same_folder(other.machine, machine) else first
