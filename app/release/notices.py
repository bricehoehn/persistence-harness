"""The texts that go with the application: licence, privacy, terms, read-me and the notices of
everything made by others.

The texts are written by hand in app/docs. Here they are checked against what is really shipped,
and copied: a package of the lock without its row, its licence text or with another version stops
the build, and what is not shipped is left out of the lists.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

DRAFT = "DRAFT-NOT-APPROVED"
TEXTS = ("LICENSE.txt", "NOTICE", "PRIVACY.md", "TERMS.md", "READ-ME.md", "THIRD-PARTY.md")

BESIDE = {"HOW-TO.md": "HOW-TO.html", "FOR-AN-AI-HELPER.md": "FOR-AN-AI-HELPER.md"}
DRAFT_MARKS = ("first draft", "to be checked", "still missing")
RULE = "=" * 78
LICENCE_FILE = re.compile(
    r"(^|/)(licen[cs]e|copying|notice|thirdpartynotices)[^/]*$", re.IGNORECASE
)
FEWEST_WORDS = 20


class Shipped(NamedTuple):
    name: str
    version: str
    file: Path


class NoticeError(ValueError):
    pass


def plain(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _words(text: str) -> str:
    return " ".join(text.split())


def package_table(text: str, shipped: Iterable[Shipped]) -> str:
    """THIRD-PARTY.md with a row for each shipped package and no others."""
    wanted = {plain(item.name): item for item in shipped}
    lines, inside, seen = [], False, set()
    for line in text.splitlines():
        if line.startswith("| Package |"):
            inside = True
        elif inside and not line.startswith("|"):
            inside = False
        elif inside and not line.startswith("|---"):
            name, version = (cell.strip() for cell in line.strip("|").split("|")[:2])
            item = wanted.get(plain(name))
            if item is None:
                continue
            if item.version != version:
                raise NoticeError(
                    f"THIRD-PARTY.md names {name} {version}, shipped is {item.version}"
                )
            seen.add(plain(name))
        lines.append(line)
    if missing := wanted.keys() - seen:
        raise NoticeError(f"THIRD-PARTY.md has no row for {', '.join(sorted(missing))}")
    return "\n".join(lines) + "\n"


def package_texts(text: str, shipped: Iterable[Shipped]) -> str:
    """python-packages.txt with the section of each shipped package and no others; every licence
    file in the package's wheel must stand in its section word for word."""
    head, *parts = text.split(f"{RULE}\n")
    sections = {}
    for title, body in zip(parts[::2], parts[1::2], strict=True):
        if title.startswith("("):
            last = next(reversed(sections))
            sections[last] += f"{RULE}\n{title}{RULE}\n{body}"
        else:
            sections[title] = body
    kept = [head]
    for item in sorted(shipped, key=lambda item: plain(item.name)):
        title = next(
            (t for t in sections if plain(t.split(" ")[0]) == plain(item.name)),
            None,
        )
        if title is None or title.split()[1] != item.version:
            raise NoticeError(f"python-packages.txt has no section for {item.name} {item.version}")
        body = _words(sections[title])
        if len(body.split()) < FEWEST_WORDS:
            raise NoticeError(f"python-packages.txt has no licence text for {item.name}")
        with zipfile.ZipFile(item.file) as wheel:
            named = [n for n in wheel.namelist() if ".dist-info/" in n and LICENCE_FILE.search(n)]
            for name in named:
                if _words(wheel.read(name).decode("utf-8", "replace")) not in body:
                    raise NoticeError(f"python-packages.txt lacks {name}")
        kept += [f"{RULE}\n", title, f"{RULE}\n", sections[title]]
    return "".join(kept)


def _named(text: str, words: str, where: str) -> None:
    if words not in text:
        raise NoticeError(f"{where} does not name {words}")


def _rust(text: str, wheel: Shipped) -> None:
    """Every library the wheel's own bill of materials names must stand in the list."""
    with zipfile.ZipFile(wheel.file) as packed:
        for name in packed.namelist():
            if name.endswith(".cyclonedx.json"):
                for part in json.loads(packed.read(name))["components"]:
                    if "?download_url=file:" not in part.get("purl", ""):
                        _named(text, f"\n{part['name']} {part['version']}: ", "rust-crates.txt")


def linked(text: str) -> str:
    """The text with its links to those pages leading there from the `licences` folder."""
    for page, there in BESIDE.items():
        text = text.replace(f"]({page})", f"](../app/docs/{there})")
    return text


def write(docs: Path, target: Path, python: Shipped, wheels: list[Shipped], tools: dict) -> None:
    """Fill `target` (the version's `licences` folder) from `docs`. `tools`: name in
    THIRD-PARTY.md to version, for the parts that are not Python packages."""
    third = (docs / "THIRD-PARTY.md").read_text(encoding="utf-8")
    for name, version in {"Python": python.version, **tools}.items():
        row = next((r for r in third.splitlines() if r.startswith(f"| {name}")), "")
        if f"| {version} |" not in row:
            raise NoticeError(f"THIRD-PARTY.md does not name {name} {version}")
    target.mkdir(parents=True)
    for name in TEXTS:
        text = (docs / name).read_text(encoding="utf-8")
        if name == "THIRD-PARTY.md":
            text = package_table(text, wheels)
        (target / name).write_text(linked(text), encoding="utf-8", newline="\r\n")
    for path in sorted((docs / "licences").iterdir()):
        text = path.read_text(encoding="utf-8")
        if path.name == "python-packages.txt":
            text = package_texts(text, wheels)
        elif path.name == "python.txt":
            _named(text, f"Python {python.version} ", path.name)
        elif path.name == "onnxruntime-third-party.txt":
            used = next((w for w in wheels if w.name == "onnxruntime"), None)
            if used is None:
                continue
            _named(text, f"ONNX Runtime {used.version}:", path.name)
        elif path.name == "rust-crates.txt":
            for wheel in wheels:
                _rust(text, wheel)
        (target / path.name).write_text(text, encoding="utf-8", newline="\r\n")


def unfinished(folder: Path) -> list[str]:
    """What the owner still has to approve or fill in, one line each."""
    found = []
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.suffix in (".txt", ".md", ".json", ".html", ".toml"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if DRAFT in text:
                found.append(f"{path.name}: not approved ({DRAFT})")
            if path.name in BESIDE:
                words = _words(text).lower()
                counts = ((mark, words.count(mark)) for mark in DRAFT_MARKS)
                found += [f"{path.name}: {n} times {mark!r}" for mark, n in counts if n]
            for place in sorted(set(re.findall(r"\[\[FILL:[^\]]*\]?\]?", text))):
                found.append(f"{path.name}: to be filled in: {place}")
    return found
