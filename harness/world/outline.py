"""The archive item of a page read with read_page, with an outline at its top when the
page is longer than what stays in the context (Settings.page_outline): the page's own
headings, each after the offset in the item where its line begins, and one line for
the main part the page marks itself (a single <main> or role="main"). Nothing of the
page is removed or reordered; nothing says where "the article" starts. Every offset
shown is checked against the item's exact text first, and a line whose offset does
not check out is left out. A page with no headings and no main part, or one that fits
in the context, gets nothing: its item is exactly as without an outline.

The positions come from `web._PageBuilder.marks()`, as (line, column) of the page's
text lines; the item is the harness's lines, then the outline, then the page's lines
(address, title, an empty line, the text), cleaned of control markers and quoted."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from .clean import quote_web, strip_control_markers

MAX_CHARS = 900
MAX_LINES = 22
LABEL_CHARS = 60
FEW = 6
NEAR_DUPLICATE = 300
_LINK = re.compile(r" ?\((?:https?://|/)\S*?\)(?= |$)")
_HEADING_LINE = re.compile(r"(\d+) h(\d) ")

HEAD_LINE = ("[the page's own headings, each after the offset in this archive item where "
             "its line begins ({read} takes that offset): {listed}]")
MAIN_LINE = ("[the page marks its main part with {how}: offsets {a} to {b} of this item's "
             "{n} characters{inner}]")
INNER = "; it begins with parts the page marks as {kinds}, up to offset {c}"

SKIPPED_LINE = "[not shown here: offsets {t} to {c} of this item, {what}; read takes them from offset {t}]"


@dataclass
class Item:
    """A page's archive item, and what its outline holds."""
    text: str
    outline: list[str] = field(default_factory=list)
    main: Optional[tuple[int, int]] = None
    inner: Optional[tuple[int, int, str]] = None
    body_at: int = 0
    text_at: int = 0


def plain_item(head: list[str], prefix: list[str], text: str) -> str:
    """The item with no outline: the harness's lines, then the page's, quoted."""
    body = quote_web(strip_control_markers("\n".join(prefix + ["", text]))[0])
    return "\n".join(head + [body])


def page_item(head: list[str], prefix: list[str], text: str, marks: Optional[dict],
              cap: Optional[int], fixed: bool = False, read: str = "read") -> Item:
    """The item, with its outline when the page is longer than `cap` and has headings or
    a single main part that check out (see the module's docstring). `fixed`
    (Settings.review_fixes): count heading marks before filtering and name actual levels.
    `read`: the name the life gives the tool read (naming.tool)."""
    plain = plain_item(head, prefix, text)
    pre = sum(len(h) + 1 for h in head)
    body = plain[pre:]
    lines = text.split("\n")
    body_lines = body.split("\n")
    if (
        marks is None
        or (cap is not None and len(plain) <= cap)
        or len(body_lines) != len(prefix) + 1 + len(lines)
    ):
        return Item(plain, body_at=pre)
    first = len(prefix) + 1
    starts, at = [], 0
    for line in body_lines:
        starts.append(at)
        at += len(line) + 1

    def line_at(pos: list[int]) -> Optional[int]:
        """The body line where a recorded (line, column) begins: the first line with
        words at or after it, which must begin there (column 0)."""
        n, column = pos
        if column:
            return None
        while n < len(lines) and not lines[n]:
            n += 1
        return first + n

    def body_off(pos: list[int], end: bool = False) -> Optional[int]:
        n = line_at(pos)
        if n is None:
            return None
        return len(body) if n >= len(body_lines) and end else \
            starts[n] if n < len(body_lines) else None

    cands = _headings(marks, line_at, starts, body_lines)
    main = _main_part(marks, lines, body_off)
    heading_marks = len(marks["headings"])
    plans = _plans(cands, heading_marks)
    chosen: list[dict] = []
    for _ in range(len(cands) + 2):
        fitting = []
        for plan in plans:
            block, shift, listed = _block(plan, cands, main, pre, len(body), fixed, read)
            if len(block) <= MAX_CHARS:
                fitting.append((plan, block, shift, listed))
        plan, block, shift, chosen = fitting[0]
        if len(chosen) < FEW:
            more = [f for f in fitting if f[0] and len(f[3]) > len(chosen)]
            if more:
                plan, block, shift, chosen = max(more, key=lambda f: len(f[3]))
        if not block:
            return Item(plain, body_at=pre)
        item = "\n".join(head + [block, body])
        wrong = _unchecked(item, block, chosen, main, shift, body)
        if not wrong:
            return Item(item, block.split("\n"),
                        None if main is None else (main["a"] + shift, main["b"] + shift),
                        None if main is None or main["c"] is None else
                        (main["a"] + shift, main["c"] + shift, main["kinds"]),
                        body_at=shift, text_at=starts[first] + shift)

        if "main" in wrong:
            main = None
        cands = [c for c in cands if id(c) not in wrong]
        plans = _plans(cands, heading_marks)
    return Item(plain, body_at=pre)


def _label(text: str) -> str:
    """A heading as listed: in quotation marks, as JSON writes it (so nothing of it can
    begin a line), at most LABEL_CHARS characters of it, "..." after the marks when cut."""
    text = strip_control_markers(text)[0]
    if len(text) <= LABEL_CHARS:
        return json.dumps(text, ensure_ascii=False)
    cut = text[:LABEL_CHARS].rsplit(" ", 1)[0] or text[:LABEL_CHARS]
    return json.dumps(cut, ensure_ascii=False) + "..."


def _wanted(text: str) -> str:
    """The part of a heading's text that its line must begin with."""
    text = strip_control_markers(text)[0]
    if len(text) <= LABEL_CHARS:
        return text
    return text[:LABEL_CHARS].rsplit(" ", 1)[0] or text[:LABEL_CHARS]


def _headings(marks: dict, line_at, starts: list[int], body_lines: list[str]) -> list[dict]:
    """The page's headings that have words, in order, each once where it repeats close by,
    with the part it is in where that says something (nav and aside wherever they are;
    header and footer outside a main part or an article, inside which they are its own)."""
    cands, last = [], {}
    for h in marks["headings"]:
        if not h["text"]:
            continue
        n = line_at(h["start"])
        if n is None or n >= len(body_lines):
            continue
        off = starts[n]
        key = (h["level"], h["text"])
        if key in last and off - last[key] < NEAR_DUPLICATE:
            continue
        last[key] = off
        own = "main" in h["inside"] or "article" in h["inside"]
        part = next((f"<{k}>" for k in ("nav", "aside", "header", "footer") if k in h["inside"]
                     and (k in ("nav", "aside") or not own)), "")
        cands.append({"level": h["level"], "text": h["text"], "off": off, "part": part})
    return cands


def _main_part(marks: dict, lines: list[str], body_off) -> Optional[dict]:
    """The page's single main part (<main> or role="main"), where it begins and ends,
    and the run of parts marked header or nav it begins with, if any."""
    mains = [p for p in marks["parts"] if p["kind"] == "main"]
    if len(mains) != 1:
        return None
    main = mains[0]
    a, b = body_off(main["start"]), body_off(main["end"], end=True)
    if a is None or b is None or b <= a:
        return None
    text = "\n".join(lines)
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1

    def text_off(pos: list[int]) -> int:
        n, column = pos
        return (starts[n] if n < len(lines) else len(text)) + column

    inner = [p for p in marks["parts"] if p is not main and p["kind"] in ("header", "nav")
             and text_off(p["start"]) >= text_off(main["start"])
             and text_off(p["end"]) <= text_off(main["end"])
             and text_off(p["end"]) > text_off(p["start"])]
    cur, kinds, moved = main["start"], [], True
    while moved:
        moved = False
        for p in inner:
            if text_off(p["start"]) >= text_off(cur) and text_off(p["end"]) > text_off(cur) \
                    and not text[text_off(cur):text_off(p["start"])].strip():
                cur, moved = p["end"], True
                if f"<{p['kind']}>" not in kinds:
                    kinds.append(f"<{p['kind']}>")
    c = body_off(cur) if cur is not main["start"] and text_off(cur) < text_off(main["end"]) \
        else None
    if c is not None and not a < c < b:
        c = None
    return {"how": main["how"], "a": a, "b": b, "c": c, "kinds": " and ".join(kinds)}


def _plans(cands: list[dict], heading_marks: int) -> list:
    """The selections to try, in order of preference: every level, then without the
    deepest level, and so on; then the first n at the two shallowest levels, then at the
    shallowest; last, no headings."""
    levels = sorted({c["level"] for c in cands})
    plans = []
    for lv in reversed(levels):
        n = sum(1 for c in cands if c["level"] <= lv)
        if n <= MAX_LINES:
            plans.append((lv, n, heading_marks))
    for top in levels[:2][::-1]:
        count = sum(1 for c in cands if c["level"] <= top)
        plans.extend((top, n, heading_marks) for n in range(min(MAX_LINES, count), 0, -1))
    plans.append(None)
    return plans


def _levels(lo: int, hi: int) -> str:
    return f"level h{lo}" if lo == hi else f"levels h{lo} to h{hi}"


def _block(plan, cands: list[dict], main: Optional[dict], pre: int,
           body_len: int, fixed: bool = False, read: str = "read") -> tuple[str, int, list[dict]]:
    """The outline block for a plan, with its offsets made exact: the block comes before
    the page's lines, so they move by its length (a fixed point, found in a few rounds).
    Returns the block, where the page's lines begin, and the headings listed."""
    levels = sorted({c["level"] for c in cands})
    shift, block, chosen = pre, None, []
    for _ in range(12):
        out = []
        chosen = []
        if plan:
            lv, first_n, heading_marks = plan
            chosen = [c for c in cands if c["level"] <= lv][:first_n]
            rest = len(cands) - len(chosen)
            n_level = sum(1 for c in cands if c["level"] <= lv)
            if fixed and heading_marks != len(cands):
                listed = f"{len(chosen)} listed out of {heading_marks} heading marks"
            elif not rest:
                listed = f"all {len(cands)}"
            elif len(chosen) == n_level:


                deeper = min(x for x in levels if x > lv) if fixed else lv + 1
                listed = (f"the {len(chosen)} at {_levels(levels[0], lv)}; {rest} more at "
                          f"{_levels(deeper, levels[-1])} are not listed")
            elif fixed:
                listed = (
                    f"the first {len(chosen)} at {_levels(levels[0], lv)}; "
                    f"{rest} more are not listed"
                )
            else:
                after = cands[cands.index(chosen[-1]) + 1:]
                listed = (f"the first {len(chosen)} at {_levels(levels[0], lv)}; {rest} more, "
                          f"from offset {after[0]['off'] + shift}, are not listed")
            out.append(HEAD_LINE.format(listed=listed, read=read))
            for c in chosen:
                part = f" (in {c['part']})" if c["part"] else ""
                out.append(f"{c['off'] + shift} h{c['level']} {_label(c['text'])}{part}")
        if main is not None:
            inner = "" if main["c"] is None else INNER.format(kinds=main["kinds"],
                                                              c=main["c"] + shift)
            out.append(MAIN_LINE.format(how=main["how"], a=main["a"] + shift,
                                        b=main["b"] + shift, n=body_len + shift, inner=inner))
        new = "\n".join(out)
        new_shift = pre + (len(new) + 1 if new else 0)
        if new == block and new_shift == shift:
            return new, shift, chosen
        block, shift = new, new_shift
    raise RuntimeError("the outline's offsets did not settle")


def _unchecked(item: str, block: str, chosen: list[dict], main: Optional[dict], shift: int,
               body: str) -> set:
    """What of the outline does not check out against the item's exact text: the ids of
    the headings whose line is not there, and "main" when the main part's line is not."""
    wrong: set = set()
    for c in chosen:
        off = c["off"] + shift
        line = item[off:item.find("\n", off) if item.find("\n", off) >= 0 else len(item)]
        want = _wanted(c["text"])
        if off < 1 or item[off - 1] != "\n" or not line.startswith("> ") \
                or not (_LINK.sub("", line[2:]).startswith(want) or line[2:].startswith(want)):
            wrong.add(id(c))
    if main is not None:
        ok = True
        for rel in (main["a"], main["c"]):
            if rel is None:
                continue
            off = rel + shift
            ok = ok and item[off - 1] == "\n" and item[off:off + 80] == body[rel:rel + 80]
        b = main["b"] + shift
        ok = ok and (b == len(item) or (item[b - 1] == "\n" and item[b:b + 80] == body[main["b"]:main["b"] + 80]))
        ok = ok and len(item) == len(body) + shift and f"of this item's {len(item)} characters" in block
        if not ok:
            wrong.add("main")
    return wrong


def skip_of(item: Item) -> Optional[list]:
    """Settings.page_skip_header: [where the page's text begins, where the parts the page
    marks as header or nav at the start of its main part end, which kinds they are], or
    None when the item has no such parts."""
    if item.inner is None:
        return None
    return [item.text_at, item.inner[1], item.inner[2]]


def skipped_line(skip: list, main_at: Optional[int] = None) -> str:
    t, c, kinds = skip
    what = (f"the parts the page marks as {kinds} at the start of its main part"
            if main_at is None or main_at == t else
            f"the page's text before its main part, and the parts the page marks as {kinds} "
            f"at the start of it")
    return SKIPPED_LINE.format(t=t, c=c, what=what)


def shown_skipping(text: str, skip: list, cap: Optional[int], item_id: int,
                   main_at: Optional[int] = None) -> str:
    """What stays in the context of a page's item `text` (archive item `item_id`) with
    `skip` (skip_of): the item up to where the page's text begins, one line saying what
    is not shown and from which offset read takes it, then the item from where those
    parts end; cut to `cap` characters as every result is (text.clip), with the exact
    offset of the item where the rest begins."""
    from ..text import clip
    t, c, _ = skip
    line = skipped_line(skip, main_at)
    shown = f"{text[:t]}{line}\n{text[c:]}"
    if cap is None or len(shown) <= cap:
        return shown
    kept, _ = clip(shown, cap)
    rest = (len(kept) if len(kept) <= t else c if len(kept) <= t + len(line) + 1
            else c + len(kept) - (t + len(line) + 1))
    return (f"{kept}\n[shows {len(kept):,} characters, ending at offset {rest} of item "
            f"{item_id}, which has the rest from there; it has {len(text):,} characters]")
