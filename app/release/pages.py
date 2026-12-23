"""The how-to as a page that any browser opens from the disk: no script, nothing from outside.

Only the forms app/docs/HOW-TO.md uses: headings, paragraphs, lists (in lists), tables, pictures,
links, bold, `code`. Pictures keep their place beside the page.
"""

from __future__ import annotations

import html as signs
import re
from collections.abc import Iterator

import icons

HEADING = re.compile(r"(#{1,4}) +(.+)")
ITEM = re.compile(r"((\d+)\.|-) +")
CODE = re.compile(r"`([^`]+)`")
INLINE = re.compile(
    r"!\[(?P<alt>[^\]]*)\]\((?P<picture>[^)\s\"]+)\)"
    r"|\[(?P<words>[^\]]+)\]\((?P<link>[^)\s\"]+)\)"
    r"|(?P<address>https://[^\s<>()\"]*[^\s<>()\".,;:])"
    r"|\*\*(?P<bold>.+?)\*\*"
)
STYLE = """
:root { color-scheme: light dark; }
body { font: 17px/1.6 "Segoe UI", sans-serif; max-width: 46em; margin: 2em auto; padding: 0 1em; }
img { display: block; max-width: 100%; border: 1px solid #8886; border-radius: 6px; }
table { border-collapse: collapse; }
th, td { border: 1px solid #8886; padding: .4em .6em; text-align: left; vertical-align: top; }
code { font-family: Consolas, monospace; }
"""


def _place(heading: str) -> str:
    """The name a link to this heading uses, as GitHub makes it."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def _inline(text: str) -> str:
    kept: list[str] = []

    def keep(found: re.Match) -> str:
        kept.append(f"<code>{signs.escape(found[1])}</code>")
        return f"\0{len(kept) - 1}\0"

    def put(found: re.Match) -> str:
        if (picture := found["picture"]) is not None:
            return f'<img src="{picture}" alt="{found["alt"].replace(chr(34), "&quot;")}">'
        if (link := found["link"]) is not None:
            return f'<a href="{link}">{found["words"]}</a>'
        if (address := found["address"]) is not None:
            return f'<a href="{address}">{address}</a>'
        return f"<strong>{INLINE.sub(put, found['bold'])}</strong>"

    text = signs.escape(CODE.sub(keep, text), quote=False)
    text = INLINE.sub(put, text).replace(" You see:", "<br>You see:")
    return re.sub("\0(\\d+)\0", lambda found: kept[int(found[1])], text)


def _cells(line: str, kind: str) -> str:
    cells = (f"<{kind}>{_inline(cell.strip())}</{kind}>" for cell in line.strip("| ").split("|"))
    return f"<tr>{''.join(cells)}</tr>"


def _list(lines: list[str]) -> str:
    """The items at the front of `lines`, taken out of it."""
    first = ITEM.match(lines[0])
    numbered, items = first[2] is not None, []
    while lines and (mark := ITEM.match(lines[0])) and (mark[2] is not None) == numbered:
        width = mark.end()
        inside = [lines.pop(0)[width:]]
        while lines and (not lines[0].strip() or lines[0].startswith(" " * width)):
            inside.append(lines.pop(0)[width:])
        items.append(f"<li>{''.join(_blocks(inside))}</li>")
    start = f' start="{first[2]}"' if numbered and first[2] != "1" else ""
    kind = "ol" if numbered else "ul"
    return f"<{kind}{start}>{''.join(items)}</{kind}>"


def _blocks(lines: list[str]) -> Iterator[str]:
    while lines:
        if not lines[0].strip():
            lines.pop(0)
        elif heading := HEADING.fullmatch(lines[0]):
            lines.pop(0)
            size = len(heading[1])
            yield f'<h{size} id="{_place(heading[2])}">{_inline(heading[2])}</h{size}>'
        elif lines[0].startswith("|"):
            rows = []
            while lines and lines[0].startswith("|"):
                rows.append(lines.pop(0))
            body = "".join(_cells(row, "td") for row in rows[2:])
            yield f"<table>{_cells(rows[0], 'th')}{body}</table>"
        elif ITEM.match(lines[0]):
            yield _list(lines)
        else:
            words = [lines.pop(0).strip()]
            while lines and lines[0].strip() and not re.match(r"- |1\. |#+ |\|", lines[0]):
                words.append(lines.pop(0).strip())
            yield f"<p>{_inline(' '.join(words))}</p>"


def html(text: str) -> str:
    title = next((line[2:] for line in text.splitlines() if line.startswith("# ")), "")
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width">\n'
        f"<title>{signs.escape(title)}</title>\n{icons.tab_icon()}\n<style>{STYLE}</style>\n</head>\n<body>\n"
        + "\n".join(_blocks(text.splitlines()))
        + "\n</body>\n</html>\n"
    )
