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
        "install-1-welcome",
        "install-2-licence",
        "install-3-icons",
        "install-4-ready",
        "setup-01-welcome",
        "setup-02-your-pc",
        "setup-03-folder",
        "setup-04-engine",
        "setup-05-model",
        "setup-06-computer",
        "setup-07-speed",
        "setup-08-download",
        "setup-09-choices",
        "setup-10-phone",
        "setup-11-first-run",
        "main-ready",
        "messages",
        "stop",
        "add-or-repair",
        "run-list",
    )
)
FILES = {
    "/help/help.js": (PAGE / "help.js", "text/javascript; charset=utf-8"),
    "/help/help.css": (PAGE / "help.css", "text/css; charset=utf-8"),
    "/help/HOW-TO.md": (DOCS / "HOW-TO.md", "text/plain; charset=utf-8"),
    **{f"/help/{name}": (DOCS / name, "image/png") for name in PICTURES},
}


def answer(path: str) -> tuple[HTTPStatus, bytes, str]:
    """For a GET of the owner's page: status, body, type."""
    try:
        file, kind = FILES[path]
        return HTTPStatus.OK, file.read_bytes(), kind
    except (KeyError, OSError):
        return HTTPStatus.NOT_FOUND, b"there is nothing here", "text/plain; charset=utf-8"
