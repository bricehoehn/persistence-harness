"""What the texts of app/docs say otherwise in this fork's installer: who gives it, where its page is and
where its files lie. The texts themselves stay the original's, so that its changes merge without trouble.

Each line below has to fit. One that does not stops the build: then the original has changed that text, and
somebody has to read it.
"""

from __future__ import annotations

from pathlib import Path

ORIGINAL = "Brice Hoehn"
PAGE = "https://github.com/bricehoehn/persistence-harness"

# {name}, {page}: the fork's. In every file that has them.
EVERYWHERE = (
    (PAGE, "{page}"),
    ("%LOCALAPPDATA%\\Persistence Harness", "%LOCALAPPDATA%\\{name}"),
    ("%LOCALAPPDATA%\\Programs\\Persistence Harness", "%LOCALAPPDATA%\\Programs\\{name}"),
    ('"Persistence Harness - Emergency stop"', '"{name} - Emergency stop"'),
)
MADE_BY = """\
{name} is a changed version of Persistence Harness by Brice Hoehn
(""" + PAGE + """).
The changes are by ludahomelab and kajjeb. What was changed, and when, stands in the
history of {page}.
Brice Hoehn did not make this version and does not support it.
"""
ONCE = {
    "NOTICE": (("Persistence Harness\nCopyright 2026 Brice Hoehn\n", "Persistence Harness\nCopyright 2026 Brice Hoehn\n\n" + MADE_BY),),
    "READ-ME.md": (("# Persistence Harness\n", "# {name}\n\n" + MADE_BY),),
    "TERMS.md": (
        ("# Terms of use for Persistence Harness\n", "# Terms of use for {name}\n"),
        ("Persistence Harness is free and open source software by Brice Hoehn.\n", "Persistence Harness is free and open source software by Brice Hoehn.\n\n" + MADE_BY + "\nThese terms are given by ludahomelab.\n"),
    ),
    "PRIVACY.md": (
        ("# Privacy statement for Persistence Harness\n", "# Privacy statement for {name}\n"),
        ("Given by Brice Hoehn, the author.\n", "Given by ludahomelab, who makes this version. \"The author\" below means both\nludahomelab and Brice Hoehn, who made the original.\n"),
        ("The author does not hold your data, so he cannot look it up,", "The author does not hold your data and cannot look it up,"),
    ),
    "THIRD-PARTY.md": (("version 2.0 (LICENSE.txt). Copyright 2026 Brice Hoehn.\n", "version 2.0 (LICENSE.txt). Copyright 2026 Brice Hoehn.\nThis is a changed version, see NOTICE.\n"),),
    "HOW-TO.md": (),
    "FOR-AN-AI-HELPER.md": (),
}


def changed(file: str, text: str, name: str, page: str) -> str:
    def fork(words: str) -> str:
        return words.replace("{name}", name).replace("{page}", page)

    for old, new in EVERYWHERE:
        text = text.replace(old, fork(new))
    for old, new in ONCE[file]:
        if text.count(old) != 1:
            raise ValueError(f"fork_texts.py: {file} has {text.count(old)} times {old[:60]!r}, not once")
        text = text.replace(old, fork(new))
    return text


def change(folder: Path, name: str, page: str, all_there: bool = True) -> None:
    for file in ONCE:
        path = folder / file
        if path.is_file():
            text = changed(file, path.read_text(encoding="utf-8"), name, page)
            path.write_text(text, encoding="utf-8", newline="\r\n")
        elif all_there:
            raise ValueError(f"fork_texts.py: {file} is not there")
