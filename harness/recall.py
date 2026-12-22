"""Shared page references and quoting for archived calls and handovers."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import NamedTuple, Optional

from . import archive as A
from .archive import Item
from .naming import both, canonical
from .text import clip, one_line

TITLE_CHARS = 60



TITLE_LINES = 40
_ADDRESS = "> address: "
_TITLE = "> title: "


def _clean_title(title: str) -> str:
    """No control or format characters, on one line."""
    return one_line("".join(" " if unicodedata.category(c).startswith("C") else c
                            for c in title))


class PageLine(NamedTuple):
    """What a read_page call's line adds from its result: the address the page had where
    it differs from the one asked for (`led_to`; with `fixed`, its site only), and the
    page's own title (`title`, at most TITLE_CHARS characters, cut at a word end; `cut`:
    whether it was). `fixed` (Settings.review_fixes): said as `title_words` says it then."""
    led_to: Optional[str]
    title: Optional[str]
    cut: bool
    fixed: bool = False


_HOST = re.compile(r"[\w.:-]+")


def quoted(text: str) -> str:
    """Text from outside (a page's title, a search result, a message) inside a line of the
    harness's, in quotation marks as JSON writes them (Settings.review_fixes): a quotation
    mark or a backslash in it is written with a backslash before it, so it can never close
    the quotation early, and nothing of it can begin a line."""
    return json.dumps(text, ensure_ascii=False)


def page_title(db: sqlite3.Connection, item: Item, fixed: bool = False) -> Optional[PageLine]:
    """For a read_page call, from its result (kind observation, source web, linked by
    tool_use_id): the address line, and the title on the line after it; None for any
    other call, a result with neither, or one that is not a page (a failure). `fixed`
    (Settings.review_fixes): the address it led to only where it differs from the one asked
    for once both are made alike (address_key; a short path read against the page it was
    shown in), and then only its site."""
    if item.kind != A.ACTION or canonical(item.text.partition(" ")[0]) != "read_page":
        return None
    use = item.meta.get("tool_use_id")
    if not use:
        return None
    row = db.execute("SELECT text FROM items WHERE kind = ? AND source = ? AND "
                     "json_extract(meta, '$.tool_use_id') = ? ORDER BY id LIMIT 1",
                     (A.OBSERVATION, A.WEB, use)).fetchone()
    if row is None:
        return None
    try:
        asked = json.loads(item.text.partition(" ")[2]).get("url")
    except (ValueError, AttributeError):
        asked = None
    lines = row[0].split("\n", TITLE_LINES)[:TITLE_LINES]
    for k, line in enumerate(lines):
        if not line.startswith(_ADDRESS):
            continue
        address = _clean_title(line[len(_ADDRESS):])
        if fixed:
            wanted = _asked_url(db, item)
            led_to = None
            if address and address_key(address) != address_key(wanted or ""):
                led_to = _host_of(address)
        else:
            led_to = address if address and address != _clean_title(str(asked or "")) else None
        title, cut = None, False
        if k + 1 < len(lines) and lines[k + 1].startswith(_TITLE):
            title = _clean_title(lines[k + 1][len(_TITLE):]) or None
            if title:
                title, cut = clip(title, TITLE_CHARS)
        return PageLine(led_to, title, cut, fixed) if (led_to or title) else None
    return None


def _host_of(address: str) -> Optional[str]:
    """The site of an address, when its name is plain enough to show (as world_tools'
    "you read this at" says it); None otherwise."""
    from urllib.parse import urlsplit
    try:
        host = urlsplit(address).hostname
    except ValueError:
        return None
    return host if host and _HOST.fullmatch(host) else None


def title_words(page: PageLine) -> str:
    """How it is said on the call's line: the address it led to, as a fact, and the title,
    labelled as the page's own. With `page.fixed`: the site of where it led only, and the
    title quoted as JSON quotes it (`quoted`)."""
    if page.fixed:
        parts = [f"it led to another address, at {page.led_to}"] if page.led_to else []
        title = quoted(page.title) if page.title else None
    else:
        parts = [f"it led to {page.led_to}"] if page.led_to else []
        title = f'"{page.title}"' if page.title else None
    if title:
        parts.append(f"the start of the page's title: {title}" if page.cut
                     else f"the page's title: {title}")
    return f" ({'; '.join(parts)})" if parts else ""

WEB_LOOKUPS = both(("web_search", "read_page"))
_TRACKING = re.compile(r"^(utm_\w*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|yclid|ref|"
                       r"ref_src|_hsenc|_hsmi)$", re.IGNORECASE)
def _url_letters(text: str) -> str:
    """Decode only unreserved escapes. Keep delimiters distinct from encoded data."""
    from .world.web import decoded_address

    def letter(match: re.Match) -> str:
        char = chr(int(match[1], 16))
        if char.isascii() and (char.isalnum() or char in "-._~"):
            return char
        return match[0].upper()

    return re.sub(r"%([0-9A-Fa-f]{2})", letter, decoded_address(text))


def address_key(url: str) -> str | None:
    """Compare normalized host, path and non-tracking query, preserving reserved escapes."""
    from urllib.parse import urlsplit

    url = (url or "").strip()
    if not url:
        return None
    try:
        parts = urlsplit(url if "//" in url else "//" + url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None
    query = "&".join(
        pair
        for pair in _url_letters(parts.query).split("&")
        if pair and not _TRACKING.match(pair.partition("=")[0])
    )
    path = _url_letters(parts.path).rstrip("/")
    return f"{host}{path}" + (f"?{query}" if query else "")


def _inputs(item: Item) -> dict:
    try:
        found = json.loads(item.text.partition(" ")[2] or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _result_of(db: sqlite3.Connection, item: Item) -> Optional[sqlite3.Row]:
    """A call's result in the archive (id, source, its start), linked by the call's id."""
    use = item.meta.get("tool_use_id")
    if not use:
        return None
    return db.execute("SELECT id, source, substr(text, 1, 6000) AS text FROM items WHERE "
                      "context_no IS ? AND kind = ? AND id > ? AND "
                      "json_extract(meta, '$.tool_use_id') = ? ORDER BY id LIMIT 1",
                      (item.context_no, A.OBSERVATION, item.id, use)).fetchone()


def _address_in(text: str) -> Optional[str]:
    for line in text.split("\n", TITLE_LINES)[:TITLE_LINES]:
        if line.startswith(_ADDRESS):
            return line[len(_ADDRESS):].strip()
    return None


def _asked_url(db: sqlite3.Connection, item: Item) -> Optional[str]:
    """The address a read_page call asked for, a short path read against the page of its
    from_item as read_page reads it; None when it cannot be read so."""
    url = str(_inputs(item).get("url", ""))
    if url.startswith("/") and not url.startswith("//"):
        frm = _inputs(item).get("from_item")
        row = db.execute("SELECT text FROM items WHERE id = ?", (frm,)).fetchone() \
            if isinstance(frm, int) or (isinstance(frm, str) and frm.isdigit()) else None
        base = _address_in(row[0]) if row is not None else None
        if not base:
            return None
        from urllib.parse import urlsplit
        p = urlsplit(base)
        return f"{p.scheme}://{p.netloc}{url}"
    return url
