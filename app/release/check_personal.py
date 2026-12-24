"""Look for personal information in a finished release folder; one hit fails the build.

    python -B app/release/check_personal.py --terms <private list> <folder> [<folder> ...]
    python -B app/release/check_personal.py --terms <private list> --repository <public clone>

The names, addresses and other words looked for stand in a private file outside the repository,
so this file tells nothing. A line of it is `<scope> <kind> <term>`:

    scope  all   every file
           ours  only files of our own making (THIRD_PARTY below names the others)
    kind   word  not inside a longer word; `case` the same, with the capitals as written
           text  anywhere
           regex a regular expression

or `accept <SHA-256> <reason>` for one exact third-party file that was looked at. Besides, our
own files may hold no path of a user's folder, no mail address, no private network name, no
dated note about the work and no credit to a machine as a maker, and no file at all a private key
or a sign-in token.

A file `release-publisher.txt` beside the list holds the full name of the publisher. It may stand
once in each place that _publisher_places names (product.json, the copyright line of our texts,
one sentence of the terms and one of the privacy text, the publisher and copyright fields of our
programs and the installer); elsewhere it is a hit.

--repository looks through every file of every commit, all commit messages, tags and names of
branches of the public repository, and allows only its own account as author. What was committed
once stays public when it is taken out again. Run it before every push.

Looked through: names of files, their bytes as text and as UTF-16 (Windows' file properties, the
strings of .NET), the files inside zips and gzip, text parts of pictures, base64 inside texts.
Texts are read a second time with line ends and spaces made one and with %20, &nbsp; and
\\u00e4 undone.

NOT seen: words on a picture, what is inside fonts, 7z and cab files, long base64 in the files of
others, and any name that nobody put on the list.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import html
import io
import re
import subprocess
import sys
import unicodedata
import urllib.parse
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from fnmatch import fnmatch
from pathlib import Path
from typing import NamedTuple



THIRD_PARTY = (
    ".venv/*",
    "app/docs/licences/*",
    "Microsoft.Web.WebView2.*.dll",
    "WebView2Loader.dll",
    "WebView2-LICENSE.txt",
    "licences/other-components.txt",
    "licences/onnxruntime-third-party.txt",
    "licences/python*.txt",
    "licences/rust-crates.txt",
)
MONTHS = (
    "Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    "|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
OURS = {
    "a path in a user's folder": r"[a-z]:[\\/]+users[\\/]+(?!public\b)[a-z0-9]",
    "a mail address": r"[a-z0-9][a-z0-9._%+-]*@(?!example\.)(?:[a-z0-9-]+\.)+"
    r"(?!example\b|invalid\b|test\b|dll\b)[a-z]{2,}\b",
    "a private network name": r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net",
    "a dated note": rf"\b[0-3]?[0-9](?:st|nd|rd|th|\.)? (?:{MONTHS})\b"

    rf"|(?-i:\b(?:{MONTHS})\.? [0-3]?[0-9](?:st|nd|rd|th)?\b(?![.:/%]?[0-9]))"
    r"|(?<![.0-9])[0-3]?[0-9]\.(?:0?[1-9]|1[0-2])\.202[5-9]\b(?!\.[0-9])|\b[01]?[0-9]/[0-3]?[0-9]/202[5-9]\b"
    r"|(?<!\"checked\": \")(?<!DATED = \")(?<!anthropic-version\": \")\b202[5-9]-[01][0-9]-[0-3][0-9]\b",

    "a credit to a machine": r"\bco-?authored[- ]by\b|\bgenerated with\b|\U0001f916"
    r"|\bai[- ](?:generated|written|assisted|authored|made|built)\b"
    r"|\b(?:generated|written|made|created|built|authored|coded|drafted|designed)"
    r" (?:by|with|using) (?:the help of )?(?:an? )?"
    r"(?:ai|llm|(?:large )?language model|artificial intelligence)\b",
}
EVERYWHERE = {
    "a private key": r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----\s+[A-Za-z0-9+/]{16}",
    "a sign-in token": r"\b(?:tskey-[a-z]+-|gh[pousr]_|github_pat_|xox[abp]-|AKIA)[A-Za-z0-9]{12}"
    r"|\bhf_[A-Za-z0-9]{30}|\bsk-(?:ant-|proj-)?[A-Za-z0-9]{24}",
}


ADDRESS = "https://github.com/bricehoehn/persistence-harness"
PUBLIC = re.compile(
    rf"(?<![A-Za-z0-9]){re.escape(ADDRESS)}(?![\w-]|\.[\w-]|[%@])"
    r"(?![/?#][^\s\"'<>()\[\]]*(?:\.\.|%))"
)


ACCOUNT = ADDRESS.split("/")[3]
ACCOUNT_MAIL = re.compile(rf"(?:[0-9]+\+)?{ACCOUNT}@users\.noreply\.github\.com")
GITHUB = ("GitHub", "noreply@" + "github.com")



PUBLISHER_FILE = "release-publisher.txt"
LICENCE_LINE = rb"(?i:copyright) 20[0-9]{2} ({})(?=\.|\r?\n|$)"
DIRECTIONS = "its directions"
_SENTENCES = {
    "TERMS.md": rb"(?<=\n)Persistence Harness is free and open source software by ({})\.(?=\r?\n)",
    "PRIVACY.md": rb"(?<=\n)Given by ({}), the author\.(?=\r?\n)",
}
_LICENCE_TEXTS = ("LICENSE.txt", "NOTICE", "READ-ME.md", "THIRD-PARTY.md")
PUBLISHER_IN_TEXT = {
    "app/product.json": rb'"publisher": "({})"(?=,?\r?\n)',
    **{f"licences/{name}": LICENCE_LINE for name in _LICENCE_TEXTS},
    **{f"app/docs/{name}": LICENCE_LINE for name in (*_LICENCE_TEXTS, "README-GITHUB.md")},
    **{
        f"{at}/{name}": told for at in ("licences", "app/docs") for name, told in _SENTENCES.items()
    },
    **dict.fromkeys(("LICENSE", "NOTICE", "README.md", "THIRD-PARTY.md"), LICENCE_LINE),
    DIRECTIONS: LICENCE_LINE,
}


_MADE = b"Open" + b"AI"
_LISTED = rb"(?<=\n)\| Whisper large-v3-turbo, (" + _MADE + rb"), converted by handy-computer \|"
MODEL_MAKER = {
    "app/parts.json": rb'"title": "Whisper large-v3-turbo",\r?\n +"maker": "('
    + _MADE
    + rb'), converted by handy-computer",(?=\r?\n)',
    **dict.fromkeys(
        ("licences/THIRD-PARTY.md", "app/docs/THIRD-PARTY.md", "THIRD-PARTY.md"), _LISTED
    ),
}
KINDS = {
    "word": lambda term: rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])",
    "case": lambda term: rf"(?-i:(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9]))",
    "text": re.escape,
    "regex": lambda term: term,
}

WIDE = (
    re.compile(rb"(?:[\x09\x0a\x0d\x20-\x7e]\x00){4,}"),
    re.compile(rb"(?:\x00[\x09\x0a\x0d\x20-\x7e]){4,}"),
)
BASE64 = re.compile(rb"base64,\s*([A-Za-z0-9+/\s]{16,}={0,2})")
PNG = b"\x89PNG\r\n\x1a\n"
BARE_BASE64 = re.compile(rb"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])")
GZIP = b"\x1f\x8b\x08"
WRITTEN = re.compile(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")
DEEPEST = 4
AROUND = 40


class Hit(NamedTuple):
    file: str
    line: int
    what: str
    text: str


class Rules:
    def __init__(self, lines: Iterable[str], publisher: str = ""):
        self.publisher = publisher
        named = {"ours": dict(OURS), "all": dict(EVERYWHERE)}
        self.foreign: dict[str, list] = {"ours": [], "all": []}
        self.accepted = set()
        self.terms = 0
        for number, line in enumerate(lines, 1):
            if not line.strip() or line.startswith("#"):
                continue
            scope, kind, term = [*line.rstrip("\r\n").split(" ", 2), "", ""][:3]
            if scope == "accept" and re.fullmatch("[0-9a-f]{64}", kind) and term:
                self.accepted.add(kind)
            elif scope in named and kind in KINDS and term.strip():
                named[scope][f"line {number} of the private list"] = KINDS[kind](term)
                self.terms += 1
                if kind != "regex" and not term.isascii():
                    self._spell(scope, f"line {number} of the private list", term)
            else:
                raise ValueError(f"line {number} of the private list cannot be read")
        if not self.terms:
            raise ValueError("the private list names nothing")
        named["ours"].update(named["all"])
        self._look = {
            scope: [(what, re.compile(pattern, re.IGNORECASE)) for what, pattern in rules.items()]
            for scope, rules in named.items()
        }

    def without_allowed(self, name: str, data: bytes) -> bytes:
        """The file without the names that may stand in it, each in its place; nothing else moves."""

        def hide(found: re.Match) -> bytes:
            start, end = (at - found.start() for at in found.span(1))

            return found[0][:start] + b"~" * (end - start) + found[0][end:]

        places = list(_publisher_places(name, self.publisher)) if self.publisher else []
        if maker := MODEL_MAKER.get(re.sub(r"^app-[0-9.]+/", "", name)):
            places.append(maker)
        for pattern in places:
            data = re.sub(pattern, hide, data, count=1)
        return data

    def _spell(self, scope: str, what: str, term: str) -> None:
        """A name with other letters than a to z as bytes, for files that are no plain text."""
        forms = {f(term) for f in (str, str.lower, str.upper, str.title)}
        spelled = {
            form.encode(code) for form in forms for code in ("utf-8", "utf-16-le", "utf-16-be")
        }
        for scopes in {scope, "ours"}:
            self.foreign[scopes].append((what, sorted(spelled)))

    def look_bytes(self, data: bytes, ours: bool) -> Iterator[str]:
        for what, spelled in self.foreign["ours" if ours else "all"]:
            if any(form in data for form in spelled):
                yield what

    def look(self, text: str, ours: bool) -> Iterator[tuple[str, int, str]]:
        text = PUBLIC.sub(lambda found: "~" * len(found[0]), text)
        for what, pattern in self._look["ours" if ours else "all"]:
            for found in pattern.finditer(text):
                start, end = found.span()
                part = text[max(0, start - AROUND) : end + AROUND]
                yield what, text.count("\n", 0, start) + 1, " ".join(ascii(part)[1:-1].split())

    def look_name(self, name: str, ours: bool) -> list[Hit]:
        found = self.look(name, ours)
        return [Hit(name, 0, f"{what}, in the name", part) for what, _, part in found]


def _publisher_places(name: str, publisher: str) -> Iterator[bytes]:
    """Patterns for the one place, or the few, in this file. The first group is the name."""
    top, name = "/" not in name, re.sub(r"^app-[0-9.]+/", "", name)
    plain, wide = (re.escape(publisher.encode(code)) for code in ("utf-8", "utf-16-le"))
    if text := PUBLISHER_IN_TEXT.get(name):
        yield text.replace(b"{}", plain)
    if name == DIRECTIONS:
        length = 2 * len(publisher)
        yield re.escape(length.to_bytes(4, "little")) + b"(" + wide + b")"
    if name == "Host.exe" or (top and name.endswith(".exe")):

        for field, before in (("CompanyName", ""), ("LegalCopyright", "Copyright 2026 ")):
            key, first = (re.escape(text.encode("utf-16-le")) for text in (field, before))
            yield key + rb"\0\0(?:\0\0)?" + first + b"(" + wide + rb")(?: \0)*\0\0"

            value = f"{before}{publisher}".encode()
            size = re.escape(bytes([1, 0, len(value)]))
            yield size + re.escape(before.encode()) + b"(" + plain + rb")\0\0"


def _pictures(data: bytes) -> Iterator[bytes]:
    """The parts of every PNG in `data` (an icon holds several) that hold words, unpacked."""
    at = data.find(PNG)
    while at >= 0:
        here = at + len(PNG)
        while here + 8 <= len(data):
            size, kind = int.from_bytes(data[here : here + 4], "big"), data[here + 4 : here + 8]
            body = data[here + 8 : here + 8 + size]
            here += 12 + size
            if kind == b"IEND":
                break
            if kind in (b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"iCCP"):
                yield body
                for start in range(min(len(body), 200)):
                    if body[start : start + 1] == b"\x78":
                        try:
                            yield zlib.decompress(body[start:])
                            break
                        except zlib.error:
                            continue
        at = data.find(PNG, at + 1)


def _wide(data: bytes, run: re.Match) -> bytes:
    """The letters of a run. Read the wrong way round, a text lacks its first letter: our own
    address gets it back, or it would not be known."""
    letters, before = run.group().replace(b"\x00", b""), data[max(0, run.start() - 1) : run.start()]
    return before + letters if (before + letters).startswith(ADDRESS.encode()) else letters


def _views(data: bytes) -> Iterator[str]:
    """What there is to read in `data`."""
    yield data.decode("utf-8", errors="replace") if b"\x00" not in data else data.decode("latin-1")
    for wide in WIDE:
        found = [_wide(data, run) for run in wide.finditer(data)]
        if found:
            yield b"\n".join(found).decode("ascii")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        yield data.decode("utf-16", errors="replace")


def _again(text: str) -> str:
    """The same text as a reader sees it: signs written out, accents joined, single spaces."""
    for _ in range(2):
        text = html.unescape(urllib.parse.unquote(text))
        text = WRITTEN.sub(lambda found: chr(int(found[1] or found[2], 16)), text)
    return " ".join(unicodedata.normalize("NFC", text).split())


def _unpacked(name: str, data: bytes, ours: bool) -> Iterator[tuple[str, bytes]]:
    """What is packed in a file: pictures' texts, base64, gzip, zip."""
    yield from ((f"{name}: picture text", part) for part in _pictures(data))
    found = [run.group(1) for run in BASE64.finditer(data)]
    if ours and b"\x00" not in data:
        found += [run.group() for run in BARE_BASE64.finditer(data)]
    for run in found:
        run = re.sub(rb"[\s=]", b"", run)
        run = run[: len(run) - (len(run) % 4 == 1)]
        yield f"{name}: base64", base64.b64decode(run + b"=" * (-len(run) % 4))
    if data.startswith(GZIP):
        yield f"{name}: gzip", gzip.decompress(data)
    if data.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            yield from ((f"{name}: {n}", packed.read(n)) for n in packed.namelist())


def scan(name: str, data: bytes, rules: Rules, ours: bool, depth: int = 0) -> list[Hit]:
    """Every hit in one file, a zip's files and other packed parts included."""
    if not ours and hashlib.sha256(data).hexdigest() in rules.accepted:
        return []
    data = rules.without_allowed(name, data)
    found = {
        Hit(name, line, what, part)
        for text in _views(data)
        for what, line, part in rules.look(text, ours)
    }
    seen = {hit.what for hit in found}
    if b"\x00" not in data:
        again = _again(data.decode("utf-8", errors="replace"))
        more = [(what, part) for what, _, part in rules.look(again, ours)]
    else:
        more = [(what, "") for what in rules.look_bytes(data, ours)]
    found.update(Hit(name, 0, what, part) for what, part in more if what not in seen)
    inside = list(_unpacked(name, data, ours))
    if inside and depth >= DEEPEST:
        raise ValueError(f"{name}: packed too deeply to look through")
    for part, content in inside:
        found.update(rules.look_name(part, ours))
        found.update(scan(part, content, rules, ours, depth + 1))
    return sorted(found)


def scan_properties(name: str, data: bytes, rules: Rules) -> list[Hit]:
    """The texts of an installer that take two bytes a letter, its properties among them, held to
    the rules for our own files. (Its packed rest would give hits by chance.)"""
    data = rules.without_allowed(name, data)
    texts = [_wide(data, run) for wide in WIDE for run in wide.finditer(data)]
    found = rules.look(b"\n".join(texts).decode("ascii"), ours=True)
    return sorted({Hit(name, 0, f"{what}, in the properties", part) for what, _, part in found})


def is_ours(path: str) -> bool:
    inner = re.sub(r"^app-[0-9.]+/", "", path)
    return not any(fnmatch(inner, pattern) for pattern in THIRD_PARTY)


def scan_folder(folder: Path, rules: Rules) -> tuple[int, list[Hit]]:
    """How many files were looked through, and every hit."""
    folder, hits, count = Path(folder), [], 0
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        ours = is_ours(name)
        hits += rules.look_name(name, ours)
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"{name} is a link; a release holds none")
        if path.is_file():
            count += 1
            hits += scan(name, path.read_bytes(), rules, ours)
    if not count:
        raise ValueError(f"{folder} holds no file")
    return count, hits


def _git(folder: Path, *words: str, said: bytes = b"") -> bytes:
    line = ["git", "--no-replace-objects", "-C", folder, *words]
    done = subprocess.run(line, input=said, capture_output=True)
    if done.returncode:
        raise ValueError(f"git {words[0]}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def _committed(folder: Path) -> Iterator[tuple[str, str, bytes]]:
    """Every file of every commit from git's own store, each content once for each path: the
    first commit that has it, the path, the bytes."""
    first = {}
    for commit in _git(folder, "rev-list", "--reverse", "--all", "HEAD").decode().split():
        listed = _git(folder, "ls-tree", "-r", "-z", "--full-tree", commit)
        for entry in listed.decode("utf-8", errors="replace").split("\0")[:-1]:
            about, _, path = entry.partition("\t")
            mode, _, number = about.split()
            if mode in ("120000", "160000"):
                raise ValueError(f"commit {commit[:7]}: {path} is a link; a release holds none")
            first.setdefault((number, path), commit[:7])
    asked = "".join(f"{number}\n" for number, _ in first).encode()
    given = io.BytesIO(_git(folder, "cat-file", "--batch", said=asked))
    for (number, path), commit in first.items():
        found, kind, size = given.readline().decode().split()
        if (found, kind) != (number, "blob"):
            raise ValueError(f"commit {commit}: {path} cannot be read")
        yield commit, path, given.read(int(size))
        given.read(1)


def _told(folder: Path) -> Iterator[tuple[str, str, list[tuple[str, str]]]]:
    """Every commit and every tag with a text: what it is, the text, and who made it."""
    form = "%x00".join(("%h", "%an", "%ae", "%cn", "%ce", "%B"))
    said = _git(folder, "log", "--all", "-z", "--encoding=UTF-8", f"--format={form}")
    fields = said.decode("utf-8", errors="replace").split("\0")
    for number, *people, text in zip(*[iter(fields)] * 6, strict=False):
        author, committer = tuple(people[:2]), tuple(people[2:])
        yield f"commit {number}", text, [author] + [committer] * (committer != GITHUB)
    for ref in _git(folder, "for-each-ref", "--format=%(refname)", "refs/tags").decode().split():
        if _git(folder, "cat-file", "-t", ref).strip() == b"tag":
            tag = _git(folder, "cat-file", "tag", ref).decode("utf-8", errors="replace")
            head, _, text = tag.partition("\n\n")
            yield f"tag {ref}", text, re.findall(r"(?m)^tagger (.*) <(.*)> ", head)


def scan_repository(folder: Path, rules: Rules) -> tuple[int, list[Hit]]:
    """What a push makes public. How many files, commits and tags were looked through, and
    every hit."""
    folder, hits, count = Path(folder).resolve(), [], 0
    if not (folder / ".git").exists():
        raise ValueError(f"{folder} is not the top folder of a repository")
    if _git(folder, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError(f"{folder} holds a part of the commits only")
    for ref in _git(folder, "for-each-ref", "--format=%(refname)").decode().split():
        hits += rules.look_name(ref, ours=True)
    for commit, name, data in _committed(folder):
        count += 1
        ours = is_ours(name)
        found = rules.look_name(name, ours) + scan(name, data, rules, ours)
        hits += [hit._replace(file=f"commit {commit}: {hit.file}") for hit in found]
    for what, text, people in _told(folder):
        count += 1
        hits += scan(what, text.encode(), rules, ours=True)
        for name, mail in people:
            if name not in {ACCOUNT, rules.publisher} or not ACCOUNT_MAIL.fullmatch(mail):
                hits.append(Hit(what, 0, "another author", ascii(f"{name} <{mail}>")[1:-1]))
    return count, hits


def read_rules(path: Path) -> Rules:
    path = Path(path).resolve()
    if any((above / ".git").exists() for above in path.parents):
        raise ValueError("the private list lies in a repository; keep it outside")
    beside, publisher = path.with_name(PUBLISHER_FILE), ""
    if beside.is_file():
        publisher = beside.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[^\W\d_]+(?:[ .'-]+[^\W\d_]+)+\.?", publisher):
            raise ValueError(f"{PUBLISHER_FILE} has to hold one full name and nothing else")
    return Rules(path.read_text(encoding="utf-8").splitlines(), publisher)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--terms", type=Path, required=True)
    parser.add_argument("folders", type=Path, nargs="*")
    parser.add_argument("--repository", type=Path)
    args = parser.parse_args(argv)
    if not args.folders and not args.repository:
        parser.error("name a folder or a repository")
    rules = read_rules(args.terms)
    failed = False
    looks = [(scan_folder, folder) for folder in args.folders]
    looks += [(scan_repository, args.repository)] if args.repository else []
    for look, folder in looks:
        count, hits = look(folder, rules)
        for hit in hits:
            sys.stdout.write(f"{hit.file}:{hit.line}: {hit.what}: {hit.text}\n")
        sys.stdout.write(f"{folder}: {count} files, {rules.terms} terms, {len(hits)} hits\n")
        failed = failed or bool(hits)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
