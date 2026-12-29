"""Make the installer of the Windows application from one commit.

    python -B app/release/build.py --terms <private list> --out <new folder>
        --downloads <folder with Python and the wheels>
        --webview2 <unpacked package> --inno <Inno Setup's folder>
        [--commit <commit>] [--product <product.json>] [--public]
        [--sign <command with $f> | --unsigned]

The product is this fork's own, fork-product.json; app/product.json stays the original's, because a copy that
runs from its folder finds its data by the name there. Only files of the commit are used, chosen by tree.txt. Without --public the result is marked as a
test build in its name, its windows and Windows' list of programs; where the product file has the
word "shown" ("1.1.0 preview 1"), people see that in place of the number and of the mark. The number
still sets the order of versions. --public refuses previews, incomplete notices and
unverified downloads. Use --unsigned for a release without an Authenticode certificate,
or --sign to sign the programs and installer. Both paths check personal information.

<out>/tree is what gets installed, <out>/release the installer, its checksum and the list of all
files with theirs. Where installed programs look for updates (app/windows/Update.cs), sign.ps1
makes the text for it from the finished installer.
The same commit and the same tools give the same files, byte for byte, as long
as nothing is signed (a signature carries its time).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import lzma
import os
import re
import struct
import subprocess
import sys
import tarfile
import time
import tokenize
import uuid
import zlib
from collections.abc import Iterable, Iterator
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

import check_personal
import fork_texts
import notices
import pages
import runtime

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
POWERSHELL = Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
PRODUCT = "app/release/fork-product.json"
LOCAL = ("harness", "ui", "vm", "scripts", "app")
HOST = "Host.exe"
PE64 = 0x20B
GUID = 16
BESIDE = re.compile(r'__file__\)(?:\.resolve\(\))?\.with_name\("([^"]+)"\)')


class BuildError(Exception):
    pass


class Product(NamedTuple):
    name: str
    id: str
    version: str
    publisher: str
    address: str
    shown: str = ""
    copyright: str = ""


class Plan(NamedTuple):
    """What one build is made of and where."""

    out: Path
    commit: str
    stamp: int
    product: Product
    product_file: Path
    version: Path
    webview2: Path
    inno: Path
    downloads: Path
    sign: str | None
    unsigned: bool
    public: bool

    @property
    def work(self) -> Path:
        return self.out / "work"

    @property
    def source(self) -> Path:
        return self.work / "source"

    @property
    def stage(self) -> Path:
        return self.out / "tree"

    @property
    def release(self) -> Path:
        return self.out / "release"


def run(line: list, **more) -> bytes:
    done = subprocess.run([str(part) for part in line], capture_output=True, **more)
    if done.returncode:
        said = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
        raise BuildError(f"{Path(str(line[0])).name} ended with {done.returncode}:\n{said[-4000:]}")
    return done.stdout


def git(*words: str) -> bytes:

    fixed = ["-c", "core.autocrlf=true", "-c", "core.eol=crlf"]
    return run(["git", *fixed, "-C", REPO, *words])


def sha256(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()





def chosen(names: Iterable[str], patterns: Iterable[str]) -> list[str]:
    names, found = list(names), set()
    for line in patterns:
        if not line.strip() or line.startswith("#"):
            continue
        sign, pattern = (line[0], line[1:]) if line[0] in "-?" else ("", line)
        fits = {name for name in names if fnmatchcase(name, pattern.strip())}
        if not fits and not sign:
            raise BuildError(f"tree.txt: nothing in the commit fits {pattern!r}")
        found = found - fits if sign == "-" else found | fits
    return sorted(found)


def without_comments(source: str, name: str) -> str:
    """The same program without its comments, every line at its number. They are the builders'
    notes and belong into the repository."""
    lines = source.split("\n")
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            row, column = token.start
            lines[row - 1] = lines[row - 1][:column].rstrip()
    result = "\n".join(lines)
    if ast.dump(ast.parse(source), include_attributes=True) != ast.dump(
        ast.parse(result), include_attributes=True
    ):
        raise BuildError(f"{name}: taking its comments away changed the program")
    return result


def take_files(commit: str, folder: Path) -> list[str]:
    """Write the chosen files of the commit into `folder`."""
    data = git("archive", "--format=tar", commit)
    with tarfile.open(fileobj=io.BytesIO(data)) as packed:
        members = {m.name: m for m in packed.getmembers() if m.isfile()}
        if odd := [
            m.name for m in packed.getmembers() if not (m.isfile() or m.isdir() or m.name == "")
        ]:
            raise BuildError(f"not a plain file: {odd[0]}")
        names = chosen(members, (HERE / "tree.txt").read_text(encoding="utf-8").splitlines())
        for name in names:
            content = packed.extractfile(members[name]).read()
            if name.endswith(".py"):
                text = without_comments(content.decode("utf-8").replace("\r\n", "\n"), name)
                content = text.replace("\n", "\r\n").encode("utf-8")
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    return names


def _imports(tree: ast.AST, package: tuple[str, ...]) -> Iterator[list[str]]:
    """Every module a file names; for `from a import b` both a and a.b, as b may be either."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".") for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            above = list(package[: len(package) - node.level + 1]) if node.level else []
            base = above + (node.module.split(".") if node.module else [])
            yield base
            yield from ([*base, alias.name] for alias in node.names)


def missing_modules(folder: Path) -> list[str]:
    """What a shipped file needs and the tree does not hold: modules of our own that it imports,
    and files that it reads from beside itself."""

    def there(parts: list[str]) -> bool:
        here = folder.joinpath(*parts)
        if here.is_dir() or here.with_suffix(".py").is_file():
            return True

        for file in (here.parent.with_suffix(".py"), here.parent / "__init__.py"):
            if file.is_file():
                return (
                    re.search(rf"\b{re.escape(parts[-1])}\b", file.read_text("utf-8")) is not None
                )
        return False

    missing = set()
    for path in folder.rglob("*.py"):
        name = path.relative_to(folder)
        if name.parts[0] in LOCAL:
            text = path.read_text(encoding="utf-8")
            for beside in BESIDE.findall(text):
                if not path.with_name(beside).is_file():
                    missing.add(f"{name.as_posix()} reads {beside}")
            for parts in _imports(ast.parse(text), name.parts[:-1]):
                if parts and parts[0] in LOCAL and parts[-1] != "*" and not there(parts):
                    missing.add(f"{name.as_posix()} imports {'.'.join(parts)}")
    return sorted(missing)





def settle(path: Path, stamp: int) -> None:
    """Take out what the C# compiler makes anew each time: its time stamp and the module's
    random number. The number becomes one made from the content."""
    data = bytearray(path.read_bytes())
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[:2] != b"MZ" or data[pe : pe + 4] != b"PE\0\0":
        raise BuildError(f"{path.name} is not a program")
    sections, optional = struct.unpack_from("<H12xH", data, pe + 6)
    head = pe + 24
    if struct.unpack_from("<H", data, head)[0] != PE64:
        raise BuildError(f"{path.name} is not a 64-bit program")
    struct.pack_into("<I", data, pe + 8, stamp)
    struct.pack_into("<I", data, head + 64, 0)

    def place(address: int) -> int:
        for index in range(sections):
            size, start, _, raw = struct.unpack_from(
                "<IIII", data, head + optional + 40 * index + 8
            )
            if start <= address < start + size:
                return address - start + raw
        raise BuildError(f"{path.name}: an address leads nowhere")

    clr = place(struct.unpack_from("<I", data, head + 112 + 8 * 14)[0])
    root = place(struct.unpack_from("<I", data, clr + 8)[0])
    at = root + 16 + struct.unpack_from("<I", data, root + 12)[0]
    count, at = struct.unpack_from("<H", data, at + 2)[0], at + 4
    for _ in range(count):
        offset, size = struct.unpack_from("<II", data, at)
        name = bytes(data[at + 8 : data.index(0, at + 8)])
        at += 8 + (len(name) // 4 + 1) * 4
        if name == b"#GUID":
            break
    else:
        raise BuildError(f"{path.name}: no module number found")
    if size != GUID:
        raise BuildError(f"{path.name}: more than one number to settle")
    old = bytes(data[root + offset : root + offset + 16])

    def text(number: bytes) -> bytes:
        return str(uuid.UUID(bytes_le=number)).upper().encode()

    empty = bytes(data).replace(old, bytes(16)).replace(text(old), b"-" * 36)
    new = hashlib.sha256(empty).digest()[:16]
    path.write_bytes(bytes(data).replace(old, new).replace(text(old), text(new)))


def make_programs(plan: Plan) -> None:
    out = plan.work / "windows"
    source = plan.source / "app/windows/build.ps1"
    line = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", source]
    run([*line, "-Out", out, "-WebView2", plan.webview2, "-Product", plan.product_file])
    settle(out / f"{plan.product.name}.exe", plan.stamp)
    settle(out / "version" / HOST, plan.stamp)
    for folder, target in ((out, plan.stage), (out / "version", plan.version)):
        for path in sorted(folder.iterdir()):
            if path.is_file():
                path.rename(target / path.name)


def signed(path: Path) -> bool:
    said = run(
        [
            POWERSHELL,
            "-NoProfile",
            "-Command",
            "(Get-AuthenticodeSignature -LiteralPath $env:LOOK_AT).Status",
        ],
        env={**os.environ, "LOOK_AT": str(path)},
    )
    return said.strip() == b"Valid"





def open_points(
    version: Path, product: Product, sign: str | None, unsigned: bool = False
) -> list[str]:
    """Why this may not go to the public yet."""
    found = notices.unfinished(version)
    parts = json.loads((version / "app/parts.json").read_text(encoding="utf-8"))["parts"]
    for part in parts:
        for file in part["files"]:


            if not any(file.get(kind) for kind in ("sha256", "sha512", "signer")):
                found.append(f"parts.json: no hash and no signer for {file['name']}")
    if not product.publisher:
        found.append("product.json: no publisher")
    if product.name.startswith("ZZ-"):
        found.append("product.json: a test name")
    if product.shown:
        found.append("product.json: a preview")
    if not sign and not unsigned:
        found.append("choose --unsigned or --sign for the installer")
    return found


def list_files(folder: Path) -> str:
    return "".join(
        f"{sha256(path)}  {path.stat().st_size:>10}  {path.relative_to(folder).as_posix()}\n"
        for path in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix())
        if path.is_file()
    )


def read_product(path: Path) -> Product:
    data = json.loads(path.read_text(encoding="utf-8"))
    product = Product(*(str(data.get(key, "")) for key in Product._fields))
    if not re.fullmatch(r"\w[\w .-]{0,38}\w", product.name) or not product.id:
        raise BuildError("product.json: 'name' or 'id' cannot be used")
    if not re.fullmatch(r"\d+\.\d+\.\d+", product.version):
        raise BuildError("product.json: 'version' must be like 1.0.0")
    if product.shown and not re.fullmatch(r"\d+\.\d+\.\d+ preview \d+", product.shown):
        raise BuildError("product.json: 'shown' must be like 1.1.0 preview 1")
    if any('"' in value or "{" in value for value in product):
        raise BuildError("product.json: no quotes and no braces, please")
    return product


def unpack(setup: Path, folder: Path, log: Path) -> None:
    """The installer unpacks itself; with /UNPACK it makes no entry and no shortcut."""
    line = [
        setup,
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/UNPACK",
        f"/DIR={folder}",
        f"/LOG={log}",
    ]
    run(line, timeout=900, env={**os.environ, "__COMPAT_LAYER": "RunAsInvoker"})


def installer_words(setup: Path) -> bytes:
    """The installer's own directions, unpacked: names, addresses, messages, shortcuts, script.
    They stand compressed behind this mark, in pieces that each carry their check sum."""
    data, mark, found = setup.read_bytes(), b"Inno Setup Setup Data (", b""
    at = data.rfind(mark)
    for start in range(at + 64, at + 256) if at >= 0 else ():
        head = data[start + 4 : start + 13]
        if data[start : start + 4] != zlib.crc32(head).to_bytes(4, "little") or head[8] != 1:
            continue
        here, left, raw = start + 13, int.from_bytes(head[:8], "little"), b""
        while left > 0:
            size = min(4096, left - 4)
            piece = data[here + 4 : here + 4 + size]
            if data[here : here + 4] != zlib.crc32(piece).to_bytes(4, "little"):
                raise BuildError("the installer's directions cannot be read")
            raw, here, left = raw + piece, here + 4 + size, left - 4 - size
        rest, lc = divmod(raw[0], 9)
        how = {"id": lzma.FILTER_LZMA1, "dict_size": int.from_bytes(raw[1:5], "little")}
        how.update(lc=lc, lp=rest % 5, pb=rest // 5)
        found = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[how]).decompress(raw[5:])
        break
    if not found:
        raise BuildError("the installer's directions were not found")
    return found


def without_address(words: bytes) -> bytes:
    """The directions without our own public address. Each text stands there behind its length, and
    is taken out whole, with it: read on, the next text's length could look like its last letter."""
    own = check_personal.ADDRESS.encode("utf-16-le")
    own = len(own).to_bytes(4, "little") + own
    return words.replace(own, bytes(len(own)))


def prepare(args: argparse.Namespace) -> Plan:
    """The new folders, the commit's own app folder and what is to be made."""
    out = args.out.resolve()
    if out.exists():
        raise BuildError(f"{out} is there already; give a new folder")
    if args.public and args.product:
        raise BuildError("--product is for test builds; a public build takes the commit's")
    if args.public and git("status", "--porcelain", "--", "app/release"):
        raise BuildError("app/release differs from the commit; a public build needs it clean")
    if args.sign and args.unsigned:
        raise BuildError("--sign and --unsigned: one of the two")
    commit = git("rev-parse", "--verify", f"{args.commit}^{{commit}}").decode().strip()
    for name in ("work/source", "tree", "release"):
        (out / name).mkdir(parents=True)
    source = out / "work/source"
    with tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", commit, "app"))) as packed:
        packed.extractall(source, filter="data")
    product_file = (args.product or source / PRODUCT).resolve()
    if not product_file.is_file():
        raise BuildError(f"the commit has no {PRODUCT}; name one with --product")
    product = read_product(product_file)
    version = out / "tree" / f"app-{product.version}"
    version.mkdir()
    return Plan(
        out=out,
        commit=commit,
        stamp=int(git("show", "-s", "--format=%ct", commit)),
        product=product,
        product_file=product_file,
        version=version,
        webview2=args.webview2.resolve(),
        inno=args.inno.resolve(),
        downloads=args.downloads.resolve(),
        sign=args.sign,
        unsigned=args.unsigned,
        public=args.public,
    )


def fill(plan: Plan) -> None:
    """Everything that gets installed, in <out>/tree."""
    version, product = plan.version, plan.product
    take_files(plan.commit, version)
    (version / "app/product.json").write_bytes(plan.product_file.read_bytes())
    if product.publisher != fork_texts.ORIGINAL:
        fork_texts.change(plan.source / "app/docs", product.name, product.address)
        fork_texts.change(version / "app/docs", product.name, product.address, all_there=False)
    how_to = version / "app/docs/HOW-TO.md"
    page = pages.html(how_to.read_text(encoding="utf-8"))
    how_to.with_suffix(".html").write_text(page, encoding="utf-8", newline="\r\n")
    if missing := missing_modules(version):
        raise BuildError("the tree is not whole:\n" + "\n".join(missing))
    make_programs(plan)
    python = runtime.build(version, plan.downloads)
    runtime.compile_tree(python, version, [version / name for name in ("harness", "ui", "app")])

    locked, *wheels = [
        notices.Shipped(item.name, item.version, plan.downloads / item.file)
        for item in runtime.read_lock()
    ]
    tools = {
        "Microsoft Edge WebView2 SDK": plan.webview2.name.removeprefix("webview2-"),
        "Inno Setup": plan.inno.name.removeprefix("innosetup-"),
    }
    notices.write(plan.source / "app/docs", version / "licences", locked, wheels, tools)

    pointer = f"%LOCALAPPDATA%\\{product.name}\\place.txt\r\n"
    (version / "place-pointer.txt").write_bytes(pointer.encode())


    mark = hashlib.sha1(list_files(plan.stage).encode()).hexdigest()
    kind = "" if plan.public or product.shown else "TEST BUILD - not for release\r\n"
    title = f"{product.name} {product.shown or product.version}"
    text = f"{title}\r\n{kind}commit {mark}\r\ntime {plan.stamp}\r\nsource {plan.commit}\r\n"
    (version / "BUILD.txt").write_bytes(text.encode())


def model_names(source: Path) -> dict[str, str]:
    """What setup puts into its folder "models": the uninstaller deletes only that there. The files
    with their sizes, the folders of files, and the names of the folders made of a model."""
    parts = json.loads((source / "app/parts.json").read_text("utf-8"))["parts"]
    files, folders, made = [], [], []
    for part in parts:
        if part["kind"] != "files" or part["id"] == "embed":
            continue
        for file in part["files"]:
            folder, inside, _ = file["name"].partition("/")
            if inside:
                folders.append(folder)
            else:
                files.append(f"{file['name']}={file['size']}")
        if "made_bytes" in part:
            made.append(part["id"].replace("model-", "strata-"))
    if any(not re.fullmatch(r"[\w.=-]+", name) for name in files + folders + made):
        raise BuildError("a model file's name has a sign the uninstaller cannot read")
    lists = {"Models": files, "ModelFolders": folders, "MadeFolders": made}
    return {name: ",".join(dict.fromkeys(found)) for name, found in lists.items()}


def pack(plan: Plan) -> Path:
    """The installer of <out>/tree."""
    product, when = plan.product, time.gmtime(plan.stamp)
    test = not plan.public and not product.shown
    name = f"{product.name} {product.shown or product.version}{' TEST' if test else ''} setup"
    values = {
        "Name": product.name,
        "Id": product.id,
        "Version": product.version,
        "Label": product.shown,
        "Publisher": product.publisher or "(no publisher)",
        "Address": product.address,
        "Copyright": product.copyright or f"Copyright 2026 {product.publisher}",
        "Tree": plan.stage,
        "Icon": plan.source / "app/windows/icons/app.ico",
        "Out": plan.release,
        "SetupName": name,
        "Date": time.strftime("%Y-%m-%d", when),
        "Time": time.strftime("%H:%M:%S", when),
        "Licence": sha256(plan.version / "licences/LICENSE.txt"),
        **model_names(plan.source),
        "Test": "1" if test else "0",
    }
    line = [plan.inno / "ISCC.exe", "/Qp"]
    line += [f"/D{key}={value}" for key, value in values.items() if value]
    if plan.sign:
        line += ["/DSign=1", "/Srelease=" + plan.sign.replace('"', "$q")]
    run([*line, HERE / "installer.iss"])
    return plan.release / f"{name}.exe"


def verify(plan: Plan, setup: Path, files: str, rules: check_personal.Rules) -> None:
    """What is really in the installer: unpacked by itself, compared, and looked through."""
    unpack(setup, plan.out / "unpacked", plan.work / "unpack.log")
    if list_files(plan.out / "unpacked") != files:
        raise BuildError("what the installer unpacks is not the tree")
    look(plan.out / "unpacked", rules, plan.out)
    data = setup.read_bytes()
    hits = check_personal.scan(setup.name, data, rules, ours=False)
    hits += check_personal.scan_properties(setup.name, data, rules)
    words = without_address(installer_words(setup))
    hits += check_personal.scan(check_personal.DIRECTIONS, words, rules, ours=False)
    if hits:
        raise BuildError(f"{len(hits)} personal hits in the installer itself: {hits[0]}")


def build(args: argparse.Namespace) -> Path:
    rules = check_personal.read_rules(args.terms)
    plan = prepare(args)
    fill(plan)
    points = open_points(plan.version, plan.product, plan.sign, plan.unsigned)
    if plan.public and points:
        raise BuildError("not ready for the public:\n" + "\n".join(points))
    (plan.work / "open-points.txt").write_text("\n".join(points) + "\n", encoding="utf-8")
    programs = [plan.stage / f"{plan.product.name}.exe", plan.version / HOST]
    if plan.sign:
        for path in programs:
            subprocess.run(plan.sign.replace("$f", f'"{path}"'), check=True)
    look(plan.stage, rules, plan.out)
    files = list_files(plan.stage)
    setup = pack(plan)
    verify(plan, setup, files, rules)
    if plan.public and plan.sign and (bad := [p.name for p in [*programs, setup] if not signed(p)]):
        raise BuildError(f"not signed: {', '.join(bad)}")

    listed = plan.release / "files.txt"
    listed.write_text(files, encoding="utf-8", newline="\n")
    sums = "".join(f"{sha256(path)} *{path.name}\n" for path in (setup, listed))
    (plan.release / "SHA256SUMS.txt").write_text(sums, encoding="utf-8", newline="\n")
    return setup


def look(folder: Path, rules: check_personal.Rules, out: Path) -> None:
    count, hits = check_personal.scan_folder(folder, rules)
    for path in folder.rglob("*"):

        if path.is_file() and str(out).lower().encode() in path.read_bytes().lower():
            hits.append(check_personal.Hit(path.name, 0, "this build's folder", ""))
    if hits:
        found = "\n".join(f"{h.file}:{h.line}: {h.what}: {h.text}" for h in hits)
        (out / "work/personal.txt").write_text(found + "\n", encoding="utf-8")
        raise BuildError(f"{len(hits)} personal hits in {count} files, see work/personal.txt")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for name in ("terms", "out", "downloads", "webview2", "inno"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--product", type=Path)
    parser.add_argument("--sign")
    parser.add_argument("--unsigned", action="store_true")
    parser.add_argument("--public", action="store_true")
    args = parser.parse_args(argv)
    try:
        setup = build(args)
    except (BuildError, ValueError) as fault:
        sys.stderr.write(f"NO RELEASE: {fault}\n")
        return 1
    points = (setup.parents[1] / "work/open-points.txt").read_text(encoding="utf-8").strip()
    sys.stdout.write(f"{setup}\n{setup.stat().st_size / 1e6:.1f} MB, SHA-256 {sha256(setup)}\n")
    if points:
        sys.stdout.write(f"open before a public build:\n{points}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
