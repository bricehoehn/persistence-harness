"""Make the application's own Python as a plain folder, from the locked files only.

    python -B app/release/runtime.py <application folder> <downloads folder>

In <application folder> it writes `.venv\\Scripts` (python.org's embeddable Python) and
`.venv\\Lib\\site-packages` (the locked wheels, unpacked). The name `.venv` is kept because every
start and stop file names `.venv\\Scripts\\python.exe`; it is no virtual environment. The
`._pth` file there names everything Python may import from, so another Python on the PC, the
user's site folder and the PYTHON* variables have no effect, and neither the current folder nor
a script's own folder is searched.

A file missing from <downloads folder> is fetched from the address in lock.txt. Nothing is used
whose SHA-256 is not the one written there. An existing `.venv` is never touched.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import NamedTuple

LOCK = Path(__file__).with_name("lock.txt")
SHA256_DIGITS = 64
ARGUMENTS = 2



LEFT_OUT_FOLDERS = ("tests",)
LEFT_OUT_SUFFIXES = (".pyi", ".h", ".hpp", ".c", ".cpp", ".lib", ".pyx", ".pxd")


_COMPILE = """
import compileall, py_compile, sys
root = sys.argv[1]
ok = all([compileall.compile_dir(folder, quiet=1, stripdir=root,
          invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
          for folder in sys.argv[2:]])
sys.exit(0 if ok else 1)
"""


class Locked(NamedTuple):
    name: str
    version: str
    sha256: str
    url: str

    @property
    def file(self) -> str:
        return self.url.rsplit("/", 1)[1]


def read_lock(path: Path = LOCK) -> list[Locked]:
    """The lock's lines; the first is Python itself, the rest are wheels."""
    found = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        pin, sha256, url = line.split()
        name, version = pin.split("==")
        if len(sha256) != SHA256_DIGITS or not url.startswith("https://"):
            raise ValueError(f"lock line of {name}: a full SHA-256 and an https address are needed")
        found.append(Locked(name, version, sha256, url))
    if not found or found[0].name != "python":
        raise ValueError("the lock's first entry must be python")
    return found


def obtain(item: Locked, downloads: Path) -> Path:
    """The locked file in `downloads`, fetched if it is not there; its hash checked either way."""
    target = Path(downloads) / item.file
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        with urllib.request.urlopen(item.url, timeout=120) as answer, open(partial, "wb") as out:
            shutil.copyfileobj(answer, out)
        partial.replace(target)
    with open(target, "rb") as f:
        got = hashlib.file_digest(f, "sha256").hexdigest()
    if got != item.sha256:
        raise ValueError(f"{item.file}: SHA-256 is {got}, the lock says {item.sha256}")
    return target


def compile_tree(python: Path, root: Path, folders: list[Path]) -> None:
    """Write .pyc files under `folders` with the Python that will read them."""
    subprocess.run([str(python), "-B", "-c", _COMPILE, str(root), *map(str, folders)], check=True)


def _unwanted(name: str) -> bool:
    parts = name.split("/")
    return any(p in LEFT_OUT_FOLDERS for p in parts[:-1]) or name.endswith(LEFT_OUT_SUFFIXES)


def build(folder: Path, downloads: Path, lock: Path = LOCK) -> Path:
    """Make `<folder>/.venv` and return its python.exe."""
    folder = Path(folder).resolve()
    home = folder / ".venv"
    if home.exists():
        raise FileExistsError(f"{home} is there already; give a folder without one")
    python, *wheels = read_lock(lock)

    files = [obtain(item, downloads) for item in (python, *wheels)]
    scripts, site = home / "Scripts", home / "Lib" / "site-packages"
    scripts.mkdir(parents=True)
    site.mkdir(parents=True)
    with zipfile.ZipFile(files[0]) as z:

        z.extractall(scripts, [n for n in z.namelist() if n != "__install__.json"])
    tag = "python" + "".join(python.version.split(".")[:2])
    (scripts / f"{tag}._pth").write_bytes(
        f"{tag}.zip\r\n.\r\n..\\Lib\\site-packages\r\n..\\..\r\n".encode("ascii")
    )
    for item, wheel in zip(wheels, files[1:], strict=True):
        with zipfile.ZipFile(wheel) as z:
            names = z.namelist()
            if any(n.split("/")[0].endswith(".data") or n.endswith(".pth") for n in names):
                raise ValueError(f"{item.file} needs an installer (.data or .pth), not unpacking")
            z.extractall(site, [n for n in names if not _unwanted(n)])
    compile_tree(scripts / "python.exe", folder, [site])
    return scripts / "python.exe"


def sizes(folder: Path) -> dict[str, int]:
    """Bytes on disk of Python and of each package of a built folder, compiled files included."""
    home = Path(folder) / ".venv"
    site = home / "Lib" / "site-packages"

    def size(path: Path) -> int:
        if path.is_file():
            return path.stat().st_size
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())

    result = {"python": size(home / "Scripts")}
    for info in sorted(site.glob("*.dist-info")):
        tops = set()
        for line in (info / "RECORD").read_text(encoding="utf-8").splitlines():
            top = line.split(",")[0].split("/")[0]
            if top and top != "..":
                tops.add(top)
        total = sum(size(site / top) for top in tops if (site / top).exists())
        total += sum(
            size(p)
            for top in tops
            if top.endswith(".py")
            for p in (site / "__pycache__").glob(top[:-3] + ".*.pyc")
        )
        result[info.name.removesuffix(".dist-info")] = total
    return result


def main(argv: list[str]) -> int:
    if len(argv) != ARGUMENTS:
        sys.stderr.write(__doc__.split("\n\n")[1].strip() + "\n")
        return 2
    build(Path(argv[0]), Path(argv[1]))
    found = sizes(Path(argv[0]))
    for name, size in sorted(found.items(), key=lambda item: -item[1]):
        sys.stdout.write(f"{size / 1e6:8.2f} MB  {name}\n")
    sys.stdout.write(f"{sum(found.values()) / 1e9:8.3f} GB  in all\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
