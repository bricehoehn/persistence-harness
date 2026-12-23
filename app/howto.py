"""The how-to shown under "Help": the only files the front gives out under /help/, each named here.
The address is looked up in this table and never turned into a path."""

from __future__ import annotations

from http import HTTPStatus
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "ui" / "static"
DOCS = ROOT / "app" / "docs"
PICTURES = tuple(
    f"how-to/pictures/{name}.png"
    for name in (
        "new-run",
        "live-view",
        "files",
        "stop",
        "load-checkpoint",
        "add-a-model",
        "devices",
    )
)
FILES = {
    "/help/help.js": (PAGE / "help.js", "text/javascript; charset=utf-8"),
    "/help/help.css": (PAGE / "help.css", "text/css; charset=utf-8"),
    "/help/HOW-TO.md": (DOCS / "HOW-TO.md", "text/plain; charset=utf-8"),
    **{f"/help/{name}": (DOCS / name, "image/png") for name in PICTURES},
}

for _name in ("TERMS.md", "PRIVACY.md", "LICENSE.txt", "THIRD-PARTY.md"):
    _file = next((f for d in ("licences", "app/docs") if (f := ROOT / d / _name).is_file()), None)
    if _file:
        FILES[f"/help/{_name}"] = (_file, "text/plain; charset=utf-8")


def answer(path: str) -> tuple[HTTPStatus, bytes, str]:
    """For a GET of the owner's page: status, body, type."""
    try:
        file, kind = FILES[path]
        return HTTPStatus.OK, file.read_bytes(), kind
    except (KeyError, OSError):
        return HTTPStatus.NOT_FOUND, b"there is nothing here", "text/plain; charset=utf-8"
