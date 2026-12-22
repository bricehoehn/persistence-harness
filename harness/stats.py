"""A summary of one life from its archive, for judging it from outside.

    python -m harness.stats --life <folder>          plain text
    python -m harness.stats --life <folder> --json   the same as data

Read-only: the life's file is opened for reading only, nothing is written
anywhere, and nothing here is ever shown to the model."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from statistics import mean, median
from typing import Any, Optional

from . import archive as A
from . import mailbox
from . import stop_records as SR
from .actions import MAIL_OPENED, SLEEP_AFTER_TURNOVER
from .details import snapshot
from .health import is_number, refusal_kind
from .life_folder import LifeError, life_settings
from .loop import OLD_STOP_RECORDS, STOPPED_BY_HAND, is_at_once_record
from .naming import canonical
from .post import PUT_RECORD, READ_RECORD
from .replies import BY_A_STOP, FOR_PC_USE
from .wake import fmt_span, fmt_ts

STREAMS = {"thinking": "thinking", "text": "answers"}
NEAR_IDENTICAL = 0.8
_WORD = re.compile(r"\w+")

OUTCOMES = ("refused", "not_run", "failed", "interrupted", "unfinished", "unreadable_result")
OUTCOMES += ("same_as_previous", "same_after_problem")
ROOM_REACHED = "at the room left in the context"
_AT_ROOM = re.compile("(?:a reply|the last reply of context [0-9]+) reached the room left ")
EARLY_SECONDS = 1.0

_MESSAGE = re.compile(r"the message in item ([0-9]{1,18}) (.+)")
_LISTED = PUT_RECORD.partition("{item} ")[2].partition("{name}")[0]
_READ = {line.partition("{item} ")[2] for line in (READ_RECORD, MAIL_OPENED)}
_OLD_READ = "was marked read: "
_NOT_SENT = ("could not be put in the mailbox", "could not be sent on")


def message_state(text: str) -> tuple[str, int] | None:
    found = _MESSAGE.fullmatch(text)
    if not found:
        return None
    said = found[2]
    if said in _READ or said.startswith(_OLD_READ):
        return "read", int(found[1])
    if said.startswith(_LISTED):
        return "listed", int(found[1])
    return ("not_sent", int(found[1])) if said.startswith(_NOT_SENT) else None


def open_read_only(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise LifeError(f"No life found: there is no {db_path}.")
    db = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def _spread(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0}
    return {"count": len(values), "min": min(values), "median": median(values),
            "mean": round(mean(values), 1), "max": max(values)}


def json_fields(raw: Any) -> dict:
    """A stored JSON object, or {} for none, a damaged one or any other value."""
    try:
        fields = json.loads(raw) if raw else {}
    except (ValueError, TypeError, RecursionError):
        return {}
    return fields if isinstance(fields, dict) else {}


def summary(db: sqlite3.Connection) -> dict[str, Any]:
    """Everything the command reports, as plain data, from one view of the archive."""
    with snapshot(db):
        return _summary(db)


def _summary(db: sqlite3.Connection) -> dict[str, Any]:
    items = _items(db)
    runs, ticks = _messages(db)
    calls = _calls(db)
    return {
        "span": items["span"],
        "contexts": _contexts(db),
        "replies": _replies(db, items),
        "journal_entry_chars": _spread(
            [len(r["text"]) for r in db.execute("SELECT text FROM journal WHERE edit_of IS NULL")]
        ),
        "journal_edits": db.execute(
            "SELECT COUNT(*) FROM journal WHERE edit_of IS NOT NULL"
        ).fetchone()[0],
        "guard": [
            dict(r)
            for r in db.execute(
                "SELECT kind, stream, counted, COUNT(*) AS n FROM guard_log "
                "GROUP BY kind, stream, counted ORDER BY kind, stream"
            )
        ],
        "empty_replies": items["empty"],
        "runs": runs,
        "tools": calls["tools"],
        "pauses_minutes": calls["pauses"]["requested_minutes"],
        "pauses": calls["pauses"],
        "ticks": ticks,
        "mail": items["mail"],
        "messages": _message_states(db, items),
        "alarms": dict(
            db.execute("SELECT COUNT(*) AS set_, COUNT(fired_ts) AS fired FROM alarms").fetchone()
        ),
        "notes_versions": [
            dict(r)
            for r in db.execute(
                "SELECT id, ts, context_no, via, chars FROM notes_versions ORDER BY id"
            )
        ],
        "recall": _recall(db),
        "cuts": items["cuts"],
        "stops": items["stops"],
    }


def _items(db: sqlite3.Connection) -> dict:
    """Only system records and the model's own thoughts need text or metadata."""
    kinds, sizes, cuts, stops = Counter(), Counter(), Counter(), Counter()
    reasons = []
    about = {"read": set(), "listed": set(), "not_sent": set()}
    first = last = None
    empty = 0
    for row in db.execute(
        "SELECT id, ts, kind, source, CASE WHEN kind=? OR (kind=? AND source=?) THEN text END text,"
        "CASE WHEN kind=? OR (kind=? AND source=?) THEN meta END meta FROM items ORDER BY id",
        (A.SYSTEM, A.THOUGHT, A.SELF) * 2,
    ):
        if first is None:
            first = row["ts"]
        last = row["ts"]
        kinds[row["kind"]] += 1
        if row["kind"] == A.THOUGHT and row["source"] == A.SELF:
            sizes[bool(json_fields(row["meta"]).get("thinking"))] += len(row["text"])
        elif row["kind"] == A.SYSTEM:
            text, meta = row["text"], json_fields(row["meta"])
            empty += bool(meta.get("empty_reply"))
            if reason := _cut_reason(db, row):
                cuts[reason] += 1
            stop = SR.kind_of(text, meta)
            stops[stop] += 1
            stops["hand"] += text in (STOPPED_BY_HAND, OLD_STOP_RECORDS[0])
            stops["now"] += is_at_once_record(text)
            if row["source"] == A.HARNESS and (found := message_state(text)):
                about[found[0]].add(found[1])
            if stop == (SR.SELF, SR.BEGAN):
                reasons.append(SR.reason_of(text, meta).removeprefix("stopped: "))
    span = {"items": sum(kinds.values())}
    if first is not None:
        span.update(first_ts=first, last_ts=last, seconds=last - first)
    return {
        "span": span,
        "empty": empty,
        "mail": {"from_owner": kinds[A.MAIL_IN], "from_him": kinds[A.MAIL_OUT]},
        "about": about,
        "sizes": sizes,
        "cuts": dict(cuts),
        "stops": {
            "pc_use": stops[SR.PC, SR.BEGAN],
            "by_hand": stops["hand"],
            "at_once_by_hand": stops["now"],
            "unclean_restarts": stops[SR.CRASH, SR.RESTARTED],
            "machine_unreachable": stops[SR.MACHINE, SR.BEGAN],
            "harness_stops": reasons,
        },
    }


def _contexts(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """Each context: how it ended, and how full it got (its largest request)."""
    out = []
    for c in db.execute("SELECT no, started_ts, ended_ts, ending, recap FROM contexts ORDER BY no"):
        peak = db.execute(
            "SELECT MAX(input_tokens + output_tokens) FROM calls "
            "WHERE context_no=? AND status='settled'",
            (c["no"],),
        ).fetchone()[0]
        out.append({**dict(c), "ending": c["ending"] or "open", "peak_tokens": peak})
    return out


def _replies(db: sqlite3.Connection, items: dict) -> dict[str, Any]:
    prompts, speeds, seconds = [], [], []
    output = 0
    for tokens, written, elapsed, speed in db.execute(
        "SELECT input_tokens, output_tokens, seconds, tokens_per_second FROM calls "
        "WHERE status='settled'"
    ):
        prompts.append(tokens or 0)
        output += written or 0
        if speed:
            speeds.append(round(speed, 1))
        if elapsed is not None:
            seconds.append(elapsed)
    return {
        "count": len(prompts),
        "output_tokens": output,
        "prompt_tokens": _spread(prompts),
        "thinking_chars": items["sizes"][True],
        "answer_chars": items["sizes"][False],
        "tokens_per_second": _spread(speeds),
        "seconds": _spread(seconds),
    }


def _shingles(blocks: list[dict]) -> frozenset:
    """A reply as its three-word sequences (thinking, answer and calls together)."""
    text = " ".join(b.get("thinking") or b.get("text") or
                    f"{b.get('name', '')} {json.dumps(b.get('input', {}), sort_keys=True)}"
                    for b in blocks)
    words = _WORD.findall(text.lower())
    return frozenset(zip(words, words[1:], words[2:])) if len(words) >= 3 else frozenset(words)


def _alike(a: frozenset, b: frozenset) -> bool:
    if not a and not b:
        return True
    return len(a & b) / max(1, len(a | b)) >= NEAR_IDENTICAL


def _silent(blocks: list[dict]) -> bool:
    """A reply with no text and no action: empty, or thinking only."""
    return not any(b["type"] == "tool_use" or (b["type"] == "text" and b["text"].strip())
                   for b in blocks)


def _messages(db: sqlite3.Connection) -> tuple[dict, dict]:
    """Compare consecutive replies within each context and count the answers to ticks."""
    alike, silent, ticks = [], [], Counter()
    for (no,) in db.execute("SELECT no FROM contexts ORDER BY no"):
        previous = None
        same = quiet = 0
        tick = False
        rows = db.execute(
            "SELECT role, content FROM messages WHERE context_no=? ORDER BY seq", (no,)
        )
        for n, (role, content) in enumerate(rows):
            blocks = json.loads(content)
            if tick:
                action = any(b["type"] == "tool_use" for b in blocks)
                ticks["with_action" if action else "without_action"] += 1
            tick = n > 0 and role == "user" and _is_tick(blocks)
            if role == "assistant":
                current = _shingles(blocks)
                same = _extend(alike, same, previous is not None and _alike(previous, current), 1)
                quiet = _extend(silent, quiet, _silent(blocks), 0)
                previous = current
        _extend(alike, same, False, 1)
        _extend(silent, quiet, False, 0)
        if tick:
            ticks["unanswered"] += 1
    return {
        "near_identical": {"lengths": alike, **_spread(alike)},
        "no_text_no_action": {"lengths": silent, **_spread(silent)},
    }, dict(ticks)


def _is_tick(blocks: list[dict]) -> bool:
    return bool(
        blocks
        and blocks[0]["type"] == "text"
        and blocks[0].get("text", "").startswith(("[now]", "[surfaced from the archive]"))
    )


def _extend(runs: list[int], length: int, matches: bool, base: int) -> int:
    """A matching pair starts with one previous reply. A silent run starts from zero."""
    if matches:
        return (length or base) + 1
    if length > 1:
        runs.append(length)
    return 0


def _outcome(name: str, status: str, raw: Any) -> str:
    """What became of a call, one word each, so the counts of a tool never overlap."""
    if status != "done":
        return {"started": "unfinished"}.get(status, status)
    result = json_fields(raw)
    if not result and raw != "{}":
        return "unreadable_result"
    if str(result.get("text", "")).startswith("[not run"):
        return "not_run"
    if result.get("refused"):
        return "refused"
    if refusal_kind(name, result):
        return "not_run"
    return "failed" if result.get("is_error") else "done"


_RUN = "r.tool_use_id, r.name, r.context_no, r.input, r.status, r.result, r.extra, r.finished_ts"
_ACTIONS = (
    "SELECT CASE WHEN json_valid(meta) THEN json_extract(meta, '$.tool_use_id') END AS asked, id "
    f"FROM items WHERE kind='{A.ACTION}' AND source='{A.SELF}'"
)


def _requested(db: sqlite3.Connection) -> Iterator[tuple[bool, sqlite3.Row]]:
    """Each recorded run once, in the order the model asked (its archived actions): a pause is
    recorded after calls asked for later in the same reply. Runs with no such action come last,
    marked as having no known place."""
    seen = set()
    for row in db.execute(
        f"SELECT {_RUN} FROM ({_ACTIONS}) a JOIN tool_runs r ON r.tool_use_id=a.asked ORDER BY a.id"
    ):
        if row["tool_use_id"] not in seen:
            seen.add(row["tool_use_id"])
            yield True, row
    if db.execute("SELECT COUNT(*) FROM tool_runs").fetchone()[0] > len(seen):
        for row in db.execute(f"SELECT {_RUN} FROM tool_runs r ORDER BY r.rowid"):
            if row["tool_use_id"] not in seen:
                yield False, row


def _same_request(row: sqlite3.Row) -> tuple | None:
    """What makes two requests the same. Arguments that could not be read equal nothing."""
    given = json_fields(row["input"])
    if not given and row["input"].strip() != "{}":
        return None
    return row["context_no"], canonical(row["name"]), json.dumps(given, sort_keys=True)


def _calls(db: sqlite3.Connection) -> dict[str, Any]:
    """Calls per tool, under the name last written for it.

    `same_as_previous`: the request just before it in the context was the same tool with the same
    arguments and was carried out. `same_after_problem`: that one was not, or it failed. After an
    unreadable result it is neither. These are plain matches of recorded requests. What the loop
    guard acted on is counted in `guard`."""
    counts: dict[str, Counter] = {}
    shown: dict[str, str] = {}
    pauses: list[tuple] = []
    previous = outcome = None
    for placed, row in _requested(db):
        tool = canonical(row["name"])
        shown[tool] = row["name"]
        count = counts.setdefault(tool, Counter())
        count["calls"] += 1
        request = _same_request(row) if placed else None
        if request is not None and request == previous and outcome != "unreadable_result":
            count["same_as_previous" if outcome == "done" else "same_after_problem"] += 1
        previous, outcome = request, _outcome(row["name"], row["status"], row["result"])
        if outcome != "done":
            count[outcome] += 1
        if tool == "pause" and row["extra"] is not None:
            deferred = json_fields(row["result"]).get("text") == SLEEP_AFTER_TURNOVER
            asked = json_fields(row["input"]).get("minutes")
            pauses.append((asked, json_fields(row["extra"]), row["finished_ts"], deferred))
    return {
        "tools": {shown[tool]: dict(c) for tool, c in sorted(counts.items())},
        "pauses": _pauses(pauses),
    }


def _pauses(rows: list[tuple]) -> dict[str, Any]:
    """The length asked for, the length planned under the run's cap, and the time that passed by
    the clock until the pause's result, which includes any time the harness was stopped. A pause
    begun after its context ended has a plan and no recorded end."""
    asked, planned, elapsed = [], [], []
    counts = Counter()
    for minutes, plan, finished, deferred in rows:
        if is_number(minutes):
            asked.append(float(minutes))
        since, until = plan.get("from"), plan.get("until")
        length = until - since if is_number(since) and is_number(until) else None
        if length is not None and length < 0:
            length = None
        if length is not None:
            planned.append(round(length, 1))
            counts["capped"] += is_number(minutes) and length < minutes * 60 - EARLY_SECONDS
        if finished is None:
            counts["open"] += 1
        elif deferred or length is None or not is_number(finished) or finished < since:
            counts["end_not_recorded"] += 1
        else:
            elapsed.append(round(finished - since, 1))
            counts["ended_early"] += finished < until - EARLY_SECONDS
    return {
        "requested_minutes": _spread(asked),
        "planned_seconds": _spread(planned),
        "elapsed_seconds": _spread(elapsed),
        **{k: counts[k] for k in ("capped", "ended_early", "open", "end_not_recorded")},
    }


def _message_states(db: sqlite3.Connection, items: dict) -> dict[str, dict]:
    """How far each message is recorded to have come. `archived`: taken in by the harness. `listed`:
    put in the inbox on the model's machine. `read`: the harness recorded that its text was
    shown by read_mail or handed to post read, which does not prove the model saw it. A result
    cut to its heading leaves no such record. Nor does a message written straight into a time
    line, so it stays only archived.
    `unread_now` and `waiting_now` are None where the list kept of them is damaged."""
    about = items["about"]
    return {
        "to_model": {
            "archived": items["mail"]["from_owner"],
            "listed": len(about["listed"]),
            "read": len(about["read"]),
            "unread_now": _listed_now(db, mailbox.UNREAD),
        },
        "from_model": {
            "archived": items["mail"]["from_him"],
            "not_sent": len(about["not_sent"]),
            "waiting_now": _listed_now(db, mailbox.UNPOSTED),
        },
    }


def _listed_now(db: sqlite3.Connection, key: str) -> int | None:
    """How many a list in the store holds: none before it was first written, None if damaged."""
    row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    if row is None:
        return 0
    try:
        held = json.loads(row[0])
    except (ValueError, TypeError, RecursionError):
        return None
    return len(held) if isinstance(held, list) else None


def _recall(db: sqlite3.Connection) -> dict[str, Any]:
    """A successful item read returns a heading. Unopened mail and skipped calls do not."""
    row = db.execute("""
        WITH shown AS (SELECT item_id, MIN(ts) AS ts FROM recall_log GROUP BY item_id),
        reads AS (
            SELECT json_extract(input,'$.item') AS number, started_ts,
                   json_extract(result,'$.text') AS heading
            FROM tool_runs
            WHERE name IN ('read', 'archive_read') AND status='done' AND finished_ts IS NOT NULL
              AND json_valid(input) AND json_valid(result)
              AND json_type(input,'$.item') IN ('integer','real')
              AND json_type(input,'$.date') IS NULL
              AND NOT coalesce(json_extract(result,'$.refused'),0)
              AND NOT coalesce(json_extract(result,'$.is_error'),0)
        ),
        opened AS (
            SELECT CAST(number AS INTEGER) AS item_id, MAX(started_ts) AS ts
            FROM reads
            WHERE number = CAST(number AS INTEGER)
              AND instr(heading, '[item ' || CAST(number AS INTEGER) || ',') = 1
            GROUP BY item_id
        )
        SELECT COUNT(*), COUNT(opened.ts) FROM shown
        LEFT JOIN opened ON shown.item_id=opened.item_id AND opened.ts > shown.ts
    """).fetchone()
    by_trigger = dict(db.execute("SELECT trigger, COUNT(*) FROM recall_log GROUP BY trigger"))
    return {
        "surfacings": sum(by_trigger.values()),
        "items": row[0],
        "opened_later": row[1],
        "by_trigger": by_trigger,
    }


def _cut_reason(db: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    """Count system events once, even when no partial text was kept."""
    text = row["text"]
    if row["source"] != A.HARNESS:
        return None
    if text.startswith("a reply was interrupted"):
        if FOR_PC_USE in text:
            return FOR_PC_USE
        return "by a stop by hand" if "by a stop" in text else "reason unknown"
    if not text.startswith("a reply was cut off after "):
        return ROOM_REACHED if _AT_ROOM.match(text) else None
    link = re.search(r" and item ([0-9]+) keeps it$", text)
    if link:
        partial = db.execute(
            "SELECT meta FROM items WHERE id=? AND id<? AND kind=? AND source=?",
            (link[1], row["id"], A.CUT_REPLY, A.SELF),
        ).fetchone()
        if partial:
            why = json_fields(partial["meta"]).get("why")
            if why in (FOR_PC_USE, BY_A_STOP):
                return FOR_PC_USE if why == FOR_PC_USE else "by a stop by hand"
    return "reason unknown"




def _spread_text(s: dict[str, Any], unit: str = "") -> str:
    if not s.get("count"):
        return "none"
    return (f"{s['count']}: min {s['min']:,}{unit}, median {s['median']:,}{unit}, "
            f"mean {s['mean']:,}{unit}, max {s['max']:,}{unit}")


def _known(number: int | None) -> str:
    return "an unknown number" if number is None else str(number)


def render(d: dict[str, Any], tz: str = "UTC", owner: str = "Owner") -> str:
    span, r = d["span"], d["replies"]
    lines = []
    if span["items"]:
        lines.append(f"Time span: {fmt_ts(span['first_ts'], tz)} to {fmt_ts(span['last_ts'], tz)} "
                     f"({fmt_span(span['seconds'])}), {span['items']:,} archive items")
    else:
        lines.append("Time span: nothing in the archive yet")
    ends = Counter(c["ending"] for c in d["contexts"])
    lines.append(f"Contexts: {len(d['contexts'])} ({', '.join(f'{n} {k}' for k, n in ends.items())})")
    for c in d["contexts"]:
        peak = f"{c['peak_tokens']:,} tokens at most" if c["peak_tokens"] else "no reply"
        lines.append(f"  context {c['no']}: {c['ending']}, journal entry {c['recap'] or '-'}, {peak}")
    lines += [f"Replies: {r['count']:,}; {r['output_tokens']:,} tokens written; thinking "
              f"{r['thinking_chars']:,} characters, answers {r['answer_chars']:,} characters",
              f"  tokens per second (where recorded): {_spread_text(r['tokens_per_second'])}",
              f"  request size in tokens: {_spread_text(r['prompt_tokens'])}",
              f"  seconds per reply: {_spread_text(r['seconds'])}",
              f"  empty replies (recorded, not counted): {d['empty_replies']}",
              f"  runs of near-identical replies in a row: "
              f"{_spread_text(d['runs']['near_identical'])}",
              f"  runs of replies with no text and no action: "
              f"{_spread_text(d['runs']['no_text_no_action'])}",
              f"Journal entries, characters: {_spread_text(d['journal_entry_chars'])}; "
              f"edited copies: {d['journal_edits']}",
              "Loop guard: " + ("; ".join(
                  f"{g['kind']}{' in ' + STREAMS[g['stream']] if g['stream'] else ''}"
                  f"{'' if g['counted'] else ' (not counted)'}: {g['n']}"
                  for g in d["guard"]) or "never acted"),
              "Tool calls:"]
    for name, c in d["tools"].items():
        extra = ", ".join(f"{c[k]} {k.replace('_', ' ')}" for k in OUTCOMES if c.get(k))
        lines.append(f"  {name}: {c['calls']}" + (f" ({extra})" if extra else ""))
    if not d["tools"]:
        lines.append("  none")
    ticks, p, m = d["ticks"], d["pauses"], d["messages"]
    lines += [
        f"Pauses, minutes asked for: {_spread_text(d['pauses_minutes'])}",
        f"  seconds planned: {_spread_text(p['planned_seconds'])}; {p['capped']} capped",
        f"  seconds passed until the result, stops included: "
        f"{_spread_text(p['elapsed_seconds'])}; {p['ended_early']} ended early, "
        f"{p['open']} still open, {p['end_not_recorded']} with no recorded end",
        f"Ticks: {ticks.get('with_action', 0)} followed by an action, "
        f"{ticks.get('without_action', 0)} without, {ticks.get('unanswered', 0)} unanswered",
        f"Mail: {d['mail']['from_owner']} from {owner}, {d['mail']['from_him']} from the model",
        f"  to the model: {m['to_model']['listed']} put in its inbox, "
        f"{m['to_model']['read']} shown or fetched, "
        f"{_known(m['to_model']['unread_now'])} unread now; "
        f"from the model: {m['from_model']['not_sent']} not sent, "
        f"{_known(m['from_model']['waiting_now'])} waiting now",
        f"Alarms: {d['alarms']['set_']} set, {d['alarms']['fired']} came due",
        "Notes versions: "
        + (
            ", ".join(
                f"{v['id']} ({v['chars']:,} chars, {v['via']}, {fmt_ts(v['ts'], tz)})"
                for v in d["notes_versions"]
            )
            or "none"
        ),
    ]
    rc = d["recall"]
    lines.append(f"Recall: {rc['surfacings']} surfacings of {rc['items']} items "
                 f"({', '.join(f'{k} {n}' for k, n in rc['by_trigger'].items()) or 'none'}); "
                 f"{rc['opened_later']} of those items opened later with read")
    lines.append("Replies cut off by the harness: " + (", ".join(
        f"{n} {why}" for why, n in d["cuts"].items()) or "none"))
    st = d["stops"]
    lines.append(f"Stops: {st['pc_use']} for PC use, {st['by_hand']} by hand, "
                 f"{st['at_once_by_hand']} at once by hand, {st['unclean_restarts']} unclean "
                 f"restarts, {st['machine_unreachable']} times the machine could not be reached")
    lines += [f"  stopped by the harness: {why}" for why in st["harness_stops"]]
    return "\n".join(lines)





def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m harness.stats",
                                description="A read-only summary of one life.")
    p.add_argument("--life", type=Path, required=True, help="the life's folder")
    p.add_argument("--json", action="store_true", help="the same as data")
    args = p.parse_args(argv)
    try:
        s = life_settings(args.life)
        db = open_read_only(s.db_path)
    except LifeError as e:
        print(e, file=sys.stderr)
        return 1
    try:
        data = summary(db)
    finally:
        db.close()
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json
          else render(data, s.shown_timezone, s.owner_label))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
