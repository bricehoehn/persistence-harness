"""An owner-side alert when text the model was shown from a web page is in a new version of the model's
notes. Owner side only: nothing here is shown to the model or put in the model's archive, and nothing is
blocked or changed.

Each time a new version of the model's notes file appears, the text it added (the runs of
RUN_WORDS words in it that the version before did not have) is compared with what
read_page and web_search showed the model in the LOOK_BACK_SECONDS before it (their results in
the archive, source web), using only the quoted lines in the prefix recorded with the
context message. Older results without that record are skipped. Whitespace is normalised
and one "> " mark per line taken off;
and, for a life with a machine of the model's, with what a shell command showed the model in a call
during which the model's machine opened connections through the egress proxy (contacts.py links
each connection to the call running then: `contacts.calls_with_connections`). A version is
looked at once the connections up to it are linked (`contacts.linked_through`), or once it
is LINK_WAIT_SECONDS old if they are not (the contacts look failing: its own line is in the
host log). Shell text is counted apart (`counts(shell=True)`); in a life looked at before
it, from the first look with it on (`shell_from`).
Runs are matched by hashing. On a hit: one line in ALERT.txt and the host log naming the
notes version, the web item and its site, and whether the latest version still holds the
text; a count in `python -m harness.owner --life <folder> contacts`. A web item is named
in one line only (later versions with its text are only counted), and at most
ALERT_LINES_PER_DAY lines go into ALERT.txt a day (then one line says the rest are only
counted), so a looping edit cannot bury other alerts. The first look in a life begun
before it starts from the latest version, in one line. What it establishes: words the model was
shown from a web page were in a version of the model's notes. Whether the model wrote them as the model's own
view or as a quotation is not judged.

Read-only on life.db and contacts.db. Runs from the harness's health record, in the same
thread as the look at the model's machine's contacts (health.Health._contacts: that look first, so
the connections are linked up to then), never on the reply's path. Its
own record (the versions looked at, the hits) is data\\web-in-notes.db.

Bounded: at most VERSIONS_PER_PASS versions a pass; of each, at most NOTES_CHARS_MAX
characters hashed; of what the web showed the model before it, at most WEB_ITEMS_MAX results and
WEB_CHARS_MAX characters, newest first, from the LOOK_BACK_SECONDS before the version."""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from typing import Iterator, Optional

from . import archive as A
from . import contacts
from .config import Settings
from .control import host_log
from .store import Store
from .text import fmt_ts

STATE_DB = "web-in-notes.db"
RUN_WORDS = 30
LOOK_BACK_SECONDS = 7 * 86400
WEB_TOOLS = ("read_page", "web_search", "web_fetch")
WEB_ITEMS_MAX = 200
SHELL = "shell"
LINK_WAIT_SECONDS = 900
WEB_CHARS_MAX = 2_000_000
NOTES_CHARS_MAX = 200_000
VERSIONS_PER_PASS = 20
LISTED_MAX = 3
ALERT_LINES_PER_DAY = 10

COUNTED_WORDS = (f"the first to add text from each web item is named in ALERT.txt, at most "
                 f"{ALERT_LINES_PER_DAY} a day; the rest are only counted here")

_lock = threading.Lock()
_last_problem: list[str] = [""]


def _source_runs(text: str) -> Iterator[int]:
    """Strip one quote_web prefix on web and shell lines. Never match a heading
    from the harness or join passages from different search sites across it."""
    words = []
    for line in text.split("\n"):
        if line.startswith("> "):
            words.extend(line[2:].split())
        elif line != ">" and words:
            yield from runs(words)
            words = []
    yield from runs(words)


def runs(words: list[str]) -> Iterator[int]:
    """A hash of each run of RUN_WORDS words."""
    for k in range(len(words) - RUN_WORDS + 1):
        yield int.from_bytes(hashlib.blake2b(" ".join(words[k:k + RUN_WORDS]).encode(
            "utf-8", "replace"), digest_size=8).digest(), "big")


def added_runs(text: str, before: str) -> set[int]:
    """The runs of `text` that `before` did not have."""
    new = set(runs(text[:NOTES_CHARS_MAX].split()))
    return new - set(runs(before[:NOTES_CHARS_MAX].split())) if new else new


class Record(contacts.StateDb):
    """data\\web-in-notes.db: how far the versions have been looked at, and each hit."""

    TABLES = contacts.StateDb.TABLES + (
        "CREATE TABLE IF NOT EXISTS hits (version INTEGER NOT NULL, version_item INTEGER, "
        "version_ts REAL NOT NULL, web_item INTEGER NOT NULL, site TEXT, "
        "PRIMARY KEY (version, web_item));"

        "CREATE TABLE IF NOT EXISTS shell_hits (version INTEGER NOT NULL, "
        "version_item INTEGER, version_ts REAL NOT NULL, web_item INTEGER NOT NULL, "
        "site TEXT, PRIMARY KEY (version, web_item));"
    )


def _web_before(
    store: Store, version: sqlite3.Row, shell: dict | None = None
) -> Iterator[tuple[dict, str]]:
    """What read_page and web_search showed the model from the web in the LOOK_BACK_SECONDS up
    to the version (before its archive item, when it has one), and what shell
    showed the model in the calls of `shell` (tool_use_id -> {"connections", "names"}: those during
    which the model's machine opened connections through the proxy), newest first, within
    WEB_ITEMS_MAX and WEB_CHARS_MAX. (By the index on the items' times.)"""
    db = store.db
    archive = A.Archive(store)
    ts, item = version["ts"], version["item_id"]
    marks = ",".join("?" * len(WEB_TOOLS))
    window = (ts, ts - LOOK_BACK_SECONDS, item if item is not None else 2 ** 62)
    rows = [
        dict(r)
        for r in db.execute(
            f"SELECT id, ts, origin, json_extract(meta, '$.tool') AS tool, "
            f"json_extract(meta, '$.tool_use_id') AS use FROM items "
            f"WHERE ts<=? AND ts>=? AND id<? AND kind=? AND source=? AND "
            f"json_extract(meta, '$.tool') IN ({marks}) ORDER BY ts DESC, id DESC LIMIT ?",
            (*window, A.OBSERVATION, A.WEB, *WEB_TOOLS, WEB_ITEMS_MAX),
        )
    ]
    if shell:
        found = 0
        for r in db.execute(
                "SELECT id, ts, origin, json_extract(meta, '$.tool') AS tool, "
                "json_extract(meta, '$.tool_use_id') AS use FROM items WHERE ts<=? AND ts>=? "
                "AND id<? AND kind=? AND json_extract(meta, '$.tool')=? ORDER BY ts DESC, id DESC",
                (*window, A.OBSERVATION, SHELL)):
            if r["use"] in shell:
                rows.append({**dict(r), **shell[r["use"]]})
                found += 1
                if found >= WEB_ITEMS_MAX:
                    break
    rows.sort(key=lambda r: (r["ts"], r["id"]), reverse=True)
    used = 0
    for row in rows[:WEB_ITEMS_MAX]:
        if used >= WEB_CHARS_MAX:
            return


        proof = db.execute(
            "SELECT json_extract(extra, '$.shown_chars') FROM tool_runs "
            "WHERE tool_use_id=? AND json_extract(extra, '$.shown_item')=? "
            "AND json_extract(extra, '$.settled_after_version') < ?",
            (row["use"], row["id"], version["id"]),
        ).fetchone()
        if not proof or not isinstance(proof[0], int) or proof[0] <= 0:
            continue
        text, _ = archive.text_head(row["id"], min(WEB_CHARS_MAX - used, proof[0]))
        used += len(text)
        yield row, text


def alert_text(s: Settings, version: sqlite3.Row, hits: list[sqlite3.Row], named_before: int = 0,
               latest: Optional[sqlite3.Row] = None, held: str = "") -> str:
    """`hits`: the web items not named in an earlier line; `named_before`: how many more
    were; `latest`: the latest version of the model's notes when it is not this one, and `held`
    whether it still holds the text ("all", "part" or "none")."""
    tz = s.shown_timezone
    more = len(hits) - 1
    named = "; ".join(_item_words(h, tz) for h in hits[:LISTED_MAX])
    shell = [h for h in hits if h["tool"] == SHELL]

    shown = ("from a web page" if not shell else
             f"by {SHELL_WORDS}" if len(shell) == len(hits) else
             f"from a web page or by {SHELL_WORDS}")
    kind = "web item" if not shell else "item"
    rest = len(hits) - LISTED_MAX
    if latest is None:
        now = "It is the latest version of the model's notes."
    else:
        now = (f"The latest version of the model's notes (item {latest['item_id']}, recorded at "
               f"{fmt_ts(latest['ts'], tz)}) "
               + {"all": "still holds that text.", "part": "still holds part of that text."
                  }.get(held, "no longer holds that text."))
    return (f"a version of the model's notes added text the model was shown {shown}: the version of "
            f"{s.notes_path} recorded at {fmt_ts(version['ts'], tz)} (item {version['item_id']}, "
            f"made {_via_words(version['via'])}) added a run of at least {RUN_WORDS} words, "
            f"whitespace aside, that is also in "
            + (f"this {kind}: " if not more else f"{len(hits)} {kind}s: ") + named
            + (f"; and {rest} more" if rest > 0 else "")
            + (f" (and in {named_before} {kind}{'s' if named_before > 1 else ''} named in an "
               f"earlier line)" if named_before else "")
            + f". {now} This establishes only that the words the model was shown were in the model's notes; "
              "whether the model wrote them as its own view or as a quotation is not judged. A later "
              f"version with text from the same {kind} is not named again; the count is in: "
              f"python -m harness.owner --life \"{s.data_dir.resolve().parent}\" contacts")


SHELL_WORDS = ("a shell command in a call during which the model's machine opened connections through "
               "the proxy")


def _item_words(h: dict, tz: str) -> str:
    if h["tool"] != SHELL:
        return (f"item {h['id']}, what {h['tool']} showed the model from "
                f"{h['origin'] or 'a web page'} at {fmt_ts(h['ts'], tz)}")
    from .contacts import CALL_NAMES, _name_said
    n, kept = h.get("connections", 0), h.get("names", [])
    names = ", ".join(_name_said(x, 100) for x in kept)
    to = ("" if not names else f" (to {names})" if len(kept) < CALL_NAMES
          else f" (the first names it reached: {names})")
    return (f"item {h['id']}, what shell showed the model at {fmt_ts(h['ts'], tz)}, in a call during "
            f"which the model's machine opened {n:,} connection{'s' if n != 1 else ''} through the "
            f"proxy{to}")


def first_look_text(s: Settings, latest: sqlite3.Row, before: int) -> str:
    return (f"whether text the model was shown from a web page lands in the model's notes is looked at from "
            f"the latest version of {s.notes_path} on (item {latest['item_id']}, recorded at "
            f"{fmt_ts(latest['ts'], s.shown_timezone)}): the {before:,} versions before it were "
            f"recorded before this look began, and are not looked at.")


def capped_text(s: Settings) -> str:
    return (
        "more notes versions added text shown in tool results. "
        f"After {ALERT_LINES_PER_DAY} alerts in a day, further matches are only counted in "
        f'python -m harness.owner --life "{s.data_dir.resolve().parent}" contacts'
    )


def _alert_today(s: Settings, record: Record, line: str) -> None:
    """Count successful primary writes only, including the one limit notice."""
    day = time.strftime("%Y-%m-%d")
    was = record.get("lines_today") or [day, 0]
    written = was[1] if was[0] == day else 0
    if written <= ALERT_LINES_PER_DAY:
        contacts._write_notice(s, line if written < ALERT_LINES_PER_DAY else capped_text(s))
        record.set("lines_today", [day, written + 1])


def _via_words(via: str) -> str:
    if via == "tool":
        return "with a notes tool"
    if via == "direct":
        return "on the model's machine with another tool"
    if via.startswith("owner-restore"):
        return "by the owner's restore"
    return f"by a change from outside ({via})"


def check(s: Settings) -> int:
    """Look at the notes versions not looked at yet (at most VERSIONS_PER_PASS): a line in
    ALERT.txt and the host log for each that added text the web showed the model from a web
    item (or a shell item: _web_before) not named before (within ALERT_LINES_PER_DAY).
    Returns how many versions were looked at."""
    if not s.db_path.is_file():
        return 0
    s.data_dir.mkdir(parents=True, exist_ok=True)
    record = Record(s.data_dir / STATE_DB)
    store = Store(s.db_path, read_only=True, busy_seconds=30)
    db = store.db
    try:
        through = record.get("through")
        machine = contacts.egress_dir(s)
        machine = machine is not None and machine.is_dir()
        if record.get("shell_from") is None:


            record.set("shell_from", 0 if through is None else time.time())
        linked = contacts.linked_through(s) if machine else None
        if through is None:
            latest = db.execute("SELECT id, ts, item_id FROM notes_versions "
                                "ORDER BY id DESC LIMIT 1").fetchone()


            prev = db.execute("SELECT id FROM notes_versions WHERE id<? ORDER BY id DESC "
                              "LIMIT 1", (latest["id"],)).fetchone() if latest else None
            through = prev["id"] if prev else 0
            if prev:
                before = db.execute("SELECT COUNT(*) FROM notes_versions WHERE id<?",
                                    (latest["id"],)).fetchone()[0]
                contacts._write_notice(s, first_look_text(s, latest, before))
            record.set("through", through)
        versions = db.execute("SELECT id, ts, via, text, item_id FROM notes_versions WHERE id>? "
                              "ORDER BY id LIMIT ?", (through, VERSIONS_PER_PASS)).fetchall()
        latest = db.execute("SELECT id, ts, text, item_id FROM notes_versions "
                            "ORDER BY id DESC LIMIT 1").fetchone()
        latest_runs = None
        looked = 0
        for version in versions:
            if machine and (linked is None or version["ts"] > linked) and \
                    time.time() - version["ts"] < LINK_WAIT_SECONDS:
                break
            looked += 1
            shell = contacts.calls_with_connections(
                s, version["ts"] - LOOK_BACK_SECONDS, version["ts"]) if machine else {}
            prev = db.execute("SELECT text FROM notes_versions WHERE id<? ORDER BY id DESC "
                              "LIMIT 1", (version["id"],)).fetchone()
            added = added_runs(version["text"], prev["text"] if prev else "")
            hits, found = [], set()
            if added:
                for row, text in _web_before(store, version, shell):
                    matched = added.intersection(_source_runs(text))
                    if matched:
                        hits.append(row)
                        found |= matched

            new = [h for h in hits if record.db.execute(
                f"SELECT 1 FROM {_table(h)} WHERE web_item=?", (h["id"],)).fetchone() is None]
            if new:
                if latest["id"] == version["id"]:
                    line = alert_text(s, version, new, len(hits) - len(new))
                else:
                    if latest_runs is None:
                        latest_runs = set(runs(latest["text"][:NOTES_CHARS_MAX].split()))
                    still = latest_runs & found
                    held = "all" if still == found else "part" if still else "none"
                    line = alert_text(s, version, new, len(hits) - len(new), latest, held)
                _alert_today(s, record, line)
            for h in hits:
                site = h["origin"] if h["tool"] != SHELL else "\n".join(h.get("names", []))
                record.db.execute(f"INSERT OR IGNORE INTO {_table(h)} VALUES (?,?,?,?,?)",
                                  (version["id"], version["item_id"], version["ts"],
                                   h["id"], site))
            record.set("through", version["id"])
        return looked
    finally:
        store.close()
        record.close()


def _table(hit: dict) -> str:
    return "shell_hits" if hit["tool"] == SHELL else "hits"


def watch(s: Settings) -> None:
    """One pass, from the harness's health record (in a thread of its own). Never raises;
    a problem goes to the host log, once until it changes."""
    if not _lock.acquire(blocking=False):
        return
    try:
        check(s)
        _last_problem[0] = ""
    except Exception as e:
        problem = (f"whether web text is in the model's notes could not be looked at: "
                   f"{type(e).__name__}: {e}")
        if problem != _last_problem[0]:
            _last_problem[0] = problem
            try:
                host_log(s.host_log_path, problem, s.log_max_bytes)
            except OSError:
                pass
    finally:
        _lock.release()


def counts(s: Settings, start: Optional[float] = None, end: Optional[float] = None,
           shell: bool = False) -> int:
    """How many notes versions (from `start` up to `end`, when given) added text the model was
    shown from a web page (`shell`: by a shell command in a call during which the model's machine
    opened connections through the proxy), as far as they have been looked at."""
    path = s.data_dir / STATE_DB
    if not path.is_file():
        return 0
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        return db.execute(f"SELECT COUNT(DISTINCT version) FROM "
                          f"{'shell_hits' if shell else 'hits'} WHERE version_ts>=? AND "
                          "version_ts<?", (start if start is not None else float("-inf"),
                                           end if end is not None else float("inf"))
                          ).fetchone()[0]
    except sqlite3.OperationalError:
        return 0
    finally:
        db.close()


def shell_from(s: Settings) -> Optional[float]:
    """When shell output began to be looked for in a life looked at before (None: from its
    first look, or not yet)."""
    return contacts.moment_kept(s.data_dir / STATE_DB, "shell_from") or None
