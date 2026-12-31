"""The owner's bookmarks on the page. Written on the PC, read by the page only."""

import re

from harness.owner_marks import Mark, MarkError, OwnerMarks, check_number

from .life import Life

ROUTE = "/api/bookmarks"
ITEMS_ROUTE = ROUTE + "/items"
REMOVE_ROUTE = ROUTE + "/remove"
BODY_LIMIT = 64 * 1024
EXCERPT = 300


def _marks(life: Life) -> OwnerMarks:
    return OwnerMarks(life.s.mail_in_dir.parent)


def _times(life: Life, items: list[int]) -> dict[int, float]:
    """The time of each item the archive has. At most MARK_LIMIT are looked up, by number."""
    places = ",".join("?" * len(items))
    rows = life.db.rows(f"SELECT id, ts FROM items WHERE id IN ({places})", *items)
    return {row["id"]: row["ts"] for row in rows}


def _shown(life: Life, marks: list[Mark]) -> list[dict]:
    """Each bookmark with the beginning of its item, or with `found` false when the archive does
    not have that item (any more)."""
    places = ",".join("?" * len(marks))
    rows = life.db.rows(f"SELECT * FROM items WHERE id IN ({places})", *(m.item for m in marks))
    items = {item["id"]: item for item in life._items_out(rows, limit=EXCERPT)}
    out = []
    for mark in marks:
        item = items.get(mark.item)
        found = item is not None and item["ts"] == mark.item_ts
        entry = {
            "item": mark.item,
            "note": mark.note,
            "revision": mark.revision,
            "saved_ts": mark.saved_ts,
            "found": found,
        }
        if found:
            entry.update({key: item[key] for key in ("ts", "ctx", "kind", "label", "text", "cut")})
        out.append(entry)
    return out


def _one_number(query: dict[str, list[str]], key: str) -> int:
    given = query[key]
    if len(given) != 1 or not re.fullmatch("[0-9]{1,16}", given[0]):
        raise MarkError("Invalid bookmark number.")
    return int(given[0])


def read(life: Life, query: dict[str, list[str]]) -> dict:
    """The bookmark of one item (`item`), or a page of them, newest first."""
    if query.keys() == {"item"}:
        mark = _marks(life).get(_one_number(query, "item"))
        return {"bookmark": _shown(life, [mark])[0] if mark else None}
    if query.keys() - {"before"}:
        raise MarkError("Invalid bookmark request.")
    found, before = _marks(life).page(_one_number(query, "before") if query else None)
    return {"bookmarks": _shown(life, found), "before": before}


def items(life: Life, query: dict[str, list[str]]) -> dict:
    """The numbers of the bookmarked items this archive has."""
    if query:
        raise MarkError("Invalid bookmark request.")
    saved = _marks(life).items()
    times = _times(life, [item for item, _ in saved])
    return {"items": [item for item, ts in saved if times.get(item) == ts]}


def save(life: Life, body: dict) -> dict:
    if body.keys() != {"item", "note", "revision"}:
        raise MarkError("Invalid bookmark request.")
    item = body["item"]
    check_number(item)
    ts = _times(life, [item]).get(item)
    if ts is None:
        raise MarkError(f"There is no item {item} in this archive.")
    mark = _marks(life).save(item, ts, body["note"], body["revision"])
    return {"bookmark": _shown(life, [mark])[0]}


def remove(life: Life, body: dict) -> dict:
    if body.keys() != {"item", "revision"}:
        raise MarkError("Invalid bookmark request.")
    _marks(life).remove(**body)
    return {"removed": body["item"]}


READS = {ROUTE: read, ITEMS_ROUTE: items}
WRITES = {ROUTE: save, REMOVE_ROUTE: remove}
