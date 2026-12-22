"""Search over the archive: keyword, similarity, or both."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable, Optional

import numpy as np

from . import archive as A
from . import mailbox
from .archive import Archive, Item
from .embed import Embedder

CHUNK_CHARS = 1200
EXCERPT_CHARS = 300


SCORE_BLOCK = 8192
GROW_ROWS = 16384
CHECKED_ROWS = 3
LOAD_BATCH = 4096

_HEADS = ", ".join(f"i.{c.strip()}" for c in A.HEAD_COLUMNS.split(","))
CHUNK_OVERLAP = 150
CANDIDATES = 50
RRF_K = 60



RARE_SHARE = 0.02
RARE_FLOOR = 3







CALL_ROWS = 16
CALL_CHARS = 2 * CHUNK_CHARS
WRITE_ROWS = 64
PENDING_PAGE = 256



CACHE_ROWS = 4_096



TOKEN_MAX = 512


@dataclass
class Filters:
    kinds: Optional[Iterable[str]] = None
    sources: Optional[Iterable[str]] = None
    exclude_context: Optional[int] = None
    exclude_ids: Iterable[int] = ()
    before_item: Optional[int] = None
    since_ts: Optional[float] = None
    until_ts: Optional[float] = None
    exclude_calls: Iterable[str] = ()



    keep: Optional[Callable[[Item], bool]] = None
    before_context: int | None = None

    def narrows(self) -> bool:
        """Whether these filters leave out anything beyond what is not searchable."""
        return bool(
            self.kinds
            or self.sources
            or self.exclude_context is not None
            or self.before_context is not None
            or list(self.exclude_ids)
            or self.before_item is not None
            or self.since_ts is not None
            or self.until_ts is not None
            or list(self.exclude_calls)
        )

    def sql(self) -> tuple[str, list]:
        parts, args = ["i.searchable = 1"], []
        if self.kinds:
            kinds = list(self.kinds)
            parts.append(f"i.kind IN ({','.join('?' * len(kinds))})")
            args += kinds
        if self.sources:
            sources = list(self.sources)
            parts.append(f"i.source IN ({','.join('?' * len(sources))})")
            args += sources
        if self.exclude_context is not None:
            parts.append("(i.context_no IS NULL OR i.context_no != ?)")
            args.append(self.exclude_context)
        if self.before_context is not None:


            parts.append("i.context_no >= 0 AND i.context_no < ?")
            args.append(self.before_context)
        ids = list(self.exclude_ids)
        if ids:
            parts.append(f"i.id NOT IN ({','.join('?' * len(ids))})")
            args += ids
        if self.before_item is not None:
            parts.append("i.id < ?")
            args.append(self.before_item)
        if self.since_ts is not None:
            parts.append("i.ts >= ?")
            args.append(self.since_ts)
        if self.until_ts is not None:
            parts.append("i.ts < ?")
            args.append(self.until_ts)
        for name in self.exclude_calls:
            parts.append("NOT (i.kind = ? AND i.text LIKE ?)")
            args += [A.ACTION, f"{name} %"]
        return " AND ".join(parts), args


@dataclass
class Hit:
    item: Item
    score: float
    snippet: str
    keyword_rank: Optional[int] = None
    similar_rank: Optional[int] = None
    similarity: Optional[float] = None


def _chunks(text: str) -> list[tuple[int, int]]:
    if len(text) <= CHUNK_CHARS:
        return [(0, len(text))]
    spans, start = [], 0
    while start < len(text):
        stop = min(len(text), start + CHUNK_CHARS)
        spans.append((start, stop))
        if stop == len(text):
            break
        start = stop - CHUNK_OVERLAP
    return spans


def _words(query: str, max_terms: int = 48) -> list[str]:
    seen, words = set(), []
    for word in re.findall(r"\w+", query.lower()):
        if len(word) < 2 or word in seen:
            continue
        seen.add(word)
        words.append(word)
        if len(words) >= max_terms:
            break
    return words


def _fts_query(words: list[str]) -> str:
    return " OR ".join(f'"{w}"' for w in words)




class VectorCache:
    """The vectors of the passages lately embedded, by their text, at most `rows` (the least
    lately used go first), as float16. A passage met again takes its vector from here and is
    never given to the model again: the same text, the same vector (in one long run's night 58
    of an idle hour's 65 passages were the one text 'pause {"minutes": 1}'). Nothing is left
    out of the index for it: every passage still has its row. Shared by the loop and the
    indexing worker, so what one has made the other never makes again. Thread-safe."""

    def __init__(self, rows: int = CACHE_ROWS):
        self.rows = rows
        self._d: OrderedDict[bytes, np.ndarray] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _key(text: str) -> bytes:
        return hashlib.sha1(text.encode("utf-8", "surrogatepass")).digest()

    def get(self, text: str) -> Optional[np.ndarray]:
        k = self._key(text)
        with self._lock:
            v = self._d.get(k)
            if v is not None:
                self._d.move_to_end(k)
            return v

    def missing(self, texts: Iterable[str], ready: dict[str, np.ndarray]) -> list[str]:
        """Keep references to hits for this batch, even if the other thread evicts them."""
        missing = []
        for text in dict.fromkeys(texts):
            if text not in ready:
                vector = self.get(text)
                if vector is None:
                    missing.append(text)
                else:
                    ready[text] = vector
        return missing

    def put(self, text: str, vec: np.ndarray) -> None:
        k = self._key(text)
        with self._lock:
            self._d[k] = np.asarray(vec, dtype=np.float16)
            self._d.move_to_end(k)
            while len(self._d) > self.rows:
                self._d.popitem(last=False)


def calls_of(texts: list[str], rows: int = CALL_ROWS, chars: int = CALL_CHARS,
             sizes: Optional[list[int]] = None) -> list[list[int]]:
    """How `texts` are given to the model: shortest first, each call at most `rows` texts and
    at most `chars` characters with every text counted at the length of the call's longest
    (a single text longer than that is a call of its own). With `sizes` (each text's tokens,
    `token_sizes`), the same by tokens, `chars` then counting tokens. Indexes into `texts`."""
    size = sizes if sizes is not None else [len(t) for t in texts]
    calls: list[list[int]] = []
    cur: list[int] = []
    for i in sorted(range(len(texts)), key=lambda i: size[i]):
        if cur and (len(cur) >= rows or (len(cur) + 1) * size[i] > chars):
            calls.append(cur)
            cur = []
        cur.append(i)
    if cur:
        calls.append(cur)
    return calls


def token_sizes(embedder, texts: list[str]) -> list[int]:
    """The tokens the model is given of each text (its own tokenizer, through
    `embedder.token_counts`), at most TOKEN_MAX; where they cannot be counted, the most they
    can be: one a character and the two the model adds."""
    counts = None
    count = getattr(embedder, "token_counts", None)
    if count is not None and texts:
        try:
            counts = count(list(texts))
        except Exception:
            counts = None
    if counts is None or len(counts) != len(texts):
        counts = [len(t) + 2 for t in texts]
    return [max(1, min(TOKEN_MAX, int(n))) for n in counts]


def padded_tokens(sizes: list[int]) -> int:
    """What the calls `calls_of` makes of texts of these tokens (at most TOKEN_MAX padded
    tokens a call) cost in all: each call's rows times its longest."""
    return sum(len(c) * max(sizes[i] for i in c)
               for c in calls_of([""] * len(sizes), chars=TOKEN_MAX, sizes=sizes))


def item_pieces(item_id: int, text: str, source: str,
                cap_chars: Optional[int]) -> list[tuple[int, int, int, str]]:
    """The passages of one item that are embedded: (item, start, stop, text). Of the model's machine's
    output and of web pages only the first `cap_chars` (what stays in the context)."""
    if cap_chars is not None and source in (A.MACHINE, A.WEB):
        text = text[:cap_chars]
    return [(item_id, start, stop, text[start:stop]) for start, stop in _chunks(text)
            if text[start:stop].strip()]


def _last_indexed(db, model: str) -> int:
    return db.execute(
        "SELECT COALESCE(MAX(item_id), 0) FROM chunks WHERE model = ?", (model,)
    ).fetchone()[0]


@dataclass
class BlankTail:
    """Searchable rows with no passages after the last item with chunks."""

    db: sqlite3.Connection
    cap: int | None
    base: int
    after: int
    count: int = 0

    @classmethod
    def resume(cls, db, model, cap, previous):


        last = _last_indexed(db, model)
        if previous and previous.db is db and previous.cap == cap and previous.base == last:

            return replace(previous)
        return cls(db, cap, last, last)

    def advance(self, item_id: int, has_pieces: bool) -> None:
        if has_pieces:
            self.base = item_id
            self.count = 0
        else:
            self.count += 1
        self.after = item_id


def pending_rows(db, model: str, after: int | None, limit: int) -> sqlite3.Cursor:
    """Read one pending row at a time. Defer large bodies until we know the cap."""
    if after is None:
        after = _last_indexed(db, model)
    return db.execute(
        "SELECT id, source, CASE WHEN octet_length(text) <= ? THEN text END AS text "
        "FROM items WHERE searchable = 1 AND id > ? ORDER BY id LIMIT ?",
        (CHUNK_CHARS, after, limit),
    )


def pending_pieces(db, row, cap_chars: int | None) -> list[tuple[int, int, int, str]]:
    """Load at most the indexed prefix of long machine and web outputs."""
    item_id, source, text = row["id"], row["source"], row["text"]
    if text is None:
        if cap_chars is not None and source in (A.MACHINE, A.WEB):
            utf8 = db.execute("PRAGMA encoding").fetchone()[0].upper() == "UTF-8"
            text, _ = A.text_prefix(db, item_id, cap_chars, utf8)
        else:
            text = db.execute("SELECT text FROM items WHERE id=?", (item_id,)).fetchone()[0]
    return item_pieces(item_id, text, source, cap_chars)


def vectors_for(embedder: Embedder, cache: VectorCache, texts: list[str],
                gate: Optional[Callable[[], None]] = None,
                call: Optional[Callable[[list[str]], np.ndarray]] = None,
                chars: int = CALL_CHARS,
                tokens: Optional[dict[str, int]] = None) -> list[np.ndarray]:
    """One float16 vector per text: from `cache`, else made by the model, each distinct text
    once, in the calls `calls_of` makes, of at most `chars` (each put in the cache as it comes
    back); with `tokens` (each text's tokens), of at most TOKEN_MAX padded tokens. `gate` is
    called before each call (it may raise: what was made stays in the cache); `call` makes
    one (by default `embedder.embed`)."""
    call = call or embedder.embed
    ready: dict[str, np.ndarray] = {}
    pending = cache.missing(texts, ready)
    if tokens is None:
        groups = calls_of(pending, chars=chars)
    else:


        pending = list(dict.fromkeys(texts))
        sizes = [tokens.get(t, TOKEN_MAX) for t in pending]
        groups = calls_of(pending, chars=TOKEN_MAX, sizes=sizes)
    for group in groups:
        batch = cache.missing((pending[i] for i in group), ready)
        if not batch:
            continue
        if gate is not None:
            gate()
        vecs = np.asarray(call(batch)).astype(np.float16)
        for t, v in zip(batch, vecs, strict=True):
            ready[t] = v
            cache.put(t, v)
    return [ready[t] for t in texts]


def write_chunks(db, model: str, pieces: list[tuple[int, int, int, str]],
                 vecs: list[np.ndarray]) -> int:
    """Inside a transaction: the rows of the items in `pieces` that are past the last item
    with vectors (one written meanwhile by the other side is left as it is, so an item never
    has its rows twice and rows stay in item order). Returns how many were written."""
    last = _last_indexed(db, model)
    rows = [(item_id, start, stop, model, vec.tobytes())
            for (item_id, start, stop, _), vec in zip(pieces, vecs) if item_id > last]
    db.executemany("INSERT INTO chunks(item_id, start, stop, model, vec, dtype) "
                   "VALUES(?,?,?,?,?, 'f16')", rows)
    return len(rows)


class Vectors:
    """The similarity vectors of one embedding model, one row per chunk (in the
    order of the chunks' ids), as float16.

    With `path`, they are kept in a memory-mapped file in the life's data
    folder, grown in blocks, so they take no private memory of the harness
    however long the life. The database stays the truth: the file says how many
    of its rows are good (a small header beside it, written only after those
    rows are on disk), and is rebuilt from the database whenever it is missing
    or does not agree with it. If the file cannot grow, searches read the rows
    directly from the database. Without `path` they are kept in memory (tests)."""

    def __init__(self, path: Optional[Path] = None, model: str = ""):
        self.path = Path(path) if path is not None else None
        self.model = model
        self.n = 0
        self.dim = 0
        self.last_id = 0
        self._rows: Optional[np.ndarray] = None
        self._identity = None
        self.stream = False

    @property
    def header(self) -> Optional[Path]:
        return self.path.with_suffix(".json") if self.path is not None else None

    def matrix(self) -> np.ndarray:
        return self._rows[: self.n] if self._rows is not None else np.zeros((0, 0), np.float16)



    def open(self, db, model: str, ids: list[int]) -> None:
        """Take up the file, if it agrees with the database (`ids`: every chunk id
        of the model, in order). Rows the file lacks are added by `append`."""
        if self.path is None:
            return
        try:
            head = json.loads(self.header.read_text(encoding="utf-8"))
            rows, dim, last = int(head["rows"]), int(head["dim"]), int(head["last_id"])
            if head.get("model") != model or not 0 < rows <= len(ids) or dim <= 0 \
                    or (rows and ids[rows - 1] != last) \
                    or self.path.stat().st_size < rows * dim * 2:
                raise ValueError("does not agree with the database")
            self.dim = dim
            self._map(max(rows, self.path.stat().st_size // (dim * 2)))
            self.n, self.last_id = rows, last
            for row in sorted({0, rows // 2, rows - 1})[:CHECKED_ROWS]:
                blob = db.execute("SELECT vec, dtype FROM chunks WHERE id=?",
                                  (ids[row],)).fetchone()
                if not np.array_equal(self._rows[row], _vector(blob)):
                    raise ValueError("a row differs from the database")
        except (OSError, ValueError, KeyError, TypeError):
            self._drop()

    def _drop(self) -> None:
        self._close()
        self.n = self.dim = self.last_id = 0
        if self.path is not None:
            for p in (self.header, self.path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass



    def append(self, vecs: np.ndarray, last_id: int) -> None:
        """Add rows (float16) and make them good, the file's header last."""
        if not len(vecs):
            return
        if not self.dim:
            self.dim = vecs.shape[1]
        need = self.n + len(vecs)
        if not self.stream and (self._rows is None or need > len(self._rows)):
            self._grow(max(need, 2 * self.n, GROW_ROWS))
        if not self.stream:
            self._rows[self.n : need] = vecs
        if self.path is not None and not self.stream:
            self._rows.flush()
            tmp = self.header.with_suffix(".json.tmp")
            head = {"model": self.model, "rows": need, "dim": self.dim, "last_id": last_id}
            tmp.write_text(json.dumps(head), encoding="utf-8")
            os.replace(tmp, self.header)
        self.n, self.last_id = need, last_id

    def _grow(self, rows: int) -> None:
        if self.path is None:
            grown = np.empty((rows, self.dim), dtype=np.float16)
            if self._rows is not None:
                grown[: self.n] = self._rows[: self.n]
            self._rows = grown
            return
        self._close()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._map(rows, grow=True)
        except OSError:


            self.stream = True

    def _map(self, rows: int, *, grow: bool = False) -> None:
        self._close()
        with self.path.open("a+b" if grow and not self.n else "r+b") as f:
            info = os.fstat(f.fileno())
            if grow:
                if self.n and (
                    not os.path.samestat(self._identity, info)
                    or info.st_size < self.n * self.dim * 2
                ):
                    raise OSError("vector file changed during growth")
                f.truncate(rows * self.dim * 2)
            self._rows = np.memmap(f, dtype=np.float16, mode="r+", shape=(rows, self.dim))
            self._identity = info

    def _close(self) -> None:
        if isinstance(self._rows, np.memmap):
            self._rows.flush()
            self._rows._mmap.close()
        self._rows = None


def _vector(row) -> np.ndarray:
    return np.frombuffer(row["vec"], dtype=np.float16 if row["dtype"] == "f16"
                         else np.float32).astype(np.float16)


def best_passages(items: np.ndarray, scores: np.ndarray, *, rounded: bool = False) -> np.ndarray:
    """Rank distinct items by best passage, breaking ties in item order."""
    rows = np.flatnonzero(scores > -np.inf)
    if not len(rows):
        return rows

    rows = rows[np.lexsort((-scores[rows], items[rows]))]
    best = rows[np.r_[True, items[rows[1:]] != items[rows[:-1]]]]
    values = scores[best]
    if rounded:
        values = np.round(values.astype(np.float64), 4)
    return best[np.argsort(-values, kind="stable")]


class Searcher:
    """`embed_cap_chars`: of the output of the model's machine and of web pages, only the
    part that stays in the context is turned into vectors (the keyword channel
    still covers all of it), so a 3 MB page costs no more than its first part.
    `vectors_path`: the file the vectors are kept in (`Vectors`); none keeps
    them in memory."""

    def __init__(self, archive: Archive, embedder: Embedder,
                 embed_cap_chars: Optional[int] = None, vectors_path: Optional[Path] = None):
        self.archive = archive
        self.db = archive.db
        self.embedder = embedder
        self.embed_cap_chars = embed_cap_chars
        self._vectors = Vectors(vectors_path, embedder.name)

        self._items = np.zeros(0, dtype=np.int64)
        self._starts = np.zeros(0, dtype=np.int32)
        self._stops = np.zeros(0, dtype=np.int32)
        self._opened = False
        self._items_sorted = True
        self.cache = VectorCache()
        self._blank_tail: BlankTail | None = None

    @property
    def _n(self) -> int:
        return self._vectors.n



    bounded_search: bool = False

    def index_pending(self, batch: int = WRITE_ROWS, budget: Optional[int] = None) -> int:
        """Embed searchable items that have no vectors yet, oldest first, whole items per
        transaction (so a crash never leaves an item half indexed). Safe to call any time.
        `budget`: stop at the first item whose passages not yet embedded would take what is
        embedded here past that many tokens, counted as the model is given them (each call's
        rows times its longest, `padded_tokens`; the items after it are left for the indexing
        worker), or once about `batch` passages are to be written. None: every item.
        Returns how many passages were written."""
        done = 0
        model = self.embedder.name
        tail = BlankTail.resume(self.db, model, self.embed_cap_chars, self._blank_tail)
        if not self.db.in_transaction:
            self._blank_tail = tail
        tokens: dict[str, int] = {}
        ready: dict[str, np.ndarray] = {}
        group: list[tuple[int, int, int, str]] = []
        while True:
            count = 0
            full = False


            with closing(pending_rows(self.db, model, tail.after, PENDING_PAGE)) as rows:
                for row in rows:
                    count += 1
                    pieces = pending_pieces(self.db, row, tail.cap)
                    if budget is not None:
                        new = self.cache.missing(
                            (p[3] for p in pieces if p[3] not in tokens), ready
                        )
                        if len(new) > budget:
                            full = True
                            break
                        if new:
                            sizes = token_sizes(self.embedder, new)
                            if padded_tokens(list(tokens.values()) + sizes) > budget:
                                full = True
                                break
                            tokens.update(zip(new, sizes, strict=True))
                    group += pieces
                    tail.advance(row["id"], bool(pieces))
                    if len(group) >= batch:
                        full = True
                        break
            if full or count < PENDING_PAGE:
                if group:
                    done += self._write(group, tokens if budget is not None else None, ready)
                    group = []
                if budget is not None or not full:
                    return done

    def _write(
        self,
        pieces: list[tuple[int, int, int, str]],
        tokens: dict[str, int] | None = None,
        ready: dict[str, np.ndarray] | None = None,
    ) -> int:
        texts = [p[3] for p in pieces]
        if ready is not None and tokens is not None:
            new = vectors_for(self.embedder, self.cache, list(tokens), tokens=tokens)
            ready.update(zip(tokens, new, strict=True))
            vecs = [ready[t] for t in texts]
        else:
            vecs = vectors_for(self.embedder, self.cache, texts)
        with self.archive.store.tx():
            return write_chunks(self.db, self.embedder.name, pieces, vecs)

    def _load(self) -> None:
        """Bring the vectors up to date with the database: at the first call, the
        file is taken up (or rebuilt); then rows it lacks are read and added."""
        model = self.embedder.name
        if not self._opened:
            meta = self.db.execute("SELECT id, item_id, start, stop FROM chunks WHERE model = ? "
                                   "ORDER BY id", (model,)).fetchall()
            self._vectors.open(self.db, model, [r["id"] for r in meta])
            kept = meta[: self._vectors.n]
            self._items = np.array([r["item_id"] for r in kept], dtype=np.int64)
            self._starts = np.array([r["start"] for r in kept], dtype=np.int32)
            self._stops = np.array([r["stop"] for r in kept], dtype=np.int32)
            self._items_sorted = bool(np.all(np.diff(self._items) >= 0))
            self._opened = True
        while True:
            rows = self.db.execute(
                "SELECT id, item_id, start, stop, vec, dtype FROM chunks WHERE model = ? AND id > ? "
                "ORDER BY id LIMIT ?", (model, self._vectors.last_id, LOAD_BATCH)).fetchall()
            if not rows:
                return
            new = np.stack([_vector(r) for r in rows])
            items = np.array([r["item_id"] for r in rows], dtype=np.int64)
            if len(self._items) and items[0] < self._items[-1] or np.any(np.diff(items) < 0):
                self._items_sorted = False


            items = np.concatenate([self._items, items])
            starts = np.concatenate([self._starts, [r["start"] for r in rows]]).astype(np.int32)
            stops = np.concatenate([self._stops, [r["stop"] for r in rows]]).astype(np.int32)
            self._vectors.append(new, rows[-1]["id"])
            self._items, self._starts, self._stops = items, starts, stops

    def _blocks(self):
        """Score identical blocks in either mode, up to the last loaded chunk."""
        if self._vectors.stream:
            for i, block in enumerate(self._stored_blocks()):
                yield i * SCORE_BLOCK, block
            return
        matrix = self._vectors.matrix()
        for start in range(0, self._n, SCORE_BLOCK):
            yield start, matrix[start : start + SCORE_BLOCK]

    def _stored_blocks(self, item_id: int | None = None):
        sql = "SELECT vec, dtype FROM chunks WHERE model = ? AND id <= ?"
        args = [self.embedder.name, self._vectors.last_id]
        if item_id is not None:
            sql += " AND item_id = ?"
            args.append(item_id)
        cursor = self.db.execute(sql + " ORDER BY id", args)
        try:
            while rows := cursor.fetchmany(SCORE_BLOCK):
                yield np.stack([_vector(r) for r in rows])
        finally:
            cursor.close()

    def _scores(self, qv: np.ndarray) -> np.ndarray:
        """Closeness of every vector to the question, a bounded block at a time,
        so no float32 copy of all of them is ever made."""
        out = np.empty(self._n, dtype=np.float32)
        for start, block in self._blocks():
            out[start : start + len(block)] = block.astype(np.float32) @ qv
        return out

    def _rows_of(self, item_id: int) -> np.ndarray:
        """The rows of one item's vectors."""
        if self._items_sorted:
            lo, hi = np.searchsorted(self._items[: self._n], [item_id, item_id + 1])
            return np.arange(lo, hi)
        return np.flatnonzero(self._items[: self._n] == item_id)



    def _rare(self, words: list[str]) -> list[str]:
        """The words that few items contain."""
        total = self.db.execute("SELECT COUNT(*) FROM items WHERE searchable = 1").fetchone()[0]
        limit = max(RARE_FLOOR, RARE_SHARE * total)
        rare = []
        for w in words:
            n = self.db.execute(
                "SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH ?", (f'"{w}"',)).fetchone()[0]
            if 0 < n <= limit:
                rare.append(w)
        return rare







    def _kept(self, row, keep: Optional[Callable[[Item], bool]]) -> Optional[Item]:
        """The item of a candidate row (its head), or None when `keep` leaves it out."""
        if keep is not None and not keep(self.archive.get(row["id"])):
            return None
        return Item.head_from_row(row)

    def _whole(self, hits: list[Hit]) -> list[Hit]:
        """`hits` with each item whole (its text read), in place."""
        for h in hits:
            if h.item.text is None:
                h.item = self.archive.get(h.item.id)
        return hits

    def keyword(self, query: str, k: int = 10, filters: Optional[Filters] = None,
                rare_only: bool = False) -> list[Hit]:
        return self._whole(self._keyword(query, k, filters, rare_only))

    def _keyword(
        self,
        query: str,
        k: int = 10,
        filters: Filters | None = None,
        rare_only: bool = False,
    ) -> list[Hit]:
        words = _words(query)
        match = _fts_query(self._rare(words) if rare_only else words)
        return self._passages(self._rank_keywords(match, k, filters), match)

    def _rank_keywords(self, match: str, k: int, filters: Filters | None) -> list[Hit]:
        if not match or k <= 0:
            return []
        filters = filters or Filters()
        where, args = filters.sql()
        limit = k if filters.keep is None else (-1 if self.bounded_search else 4 * k)
        rows = self.db.execute(
            f"SELECT {_HEADS}, bm25(items_fts) AS bm "
            "FROM items_fts JOIN items i ON i.id = items_fts.rowid "
            f"WHERE items_fts MATCH ? AND {where} ORDER BY bm LIMIT ?",
            [match, *args, limit],
        )
        kept = []
        with closing(rows):
            for r in rows:
                item = self._kept(r, filters.keep)
                if item is not None:
                    kept.append(Hit(item, -float(r["bm"]), "", keyword_rank=len(kept) + 1))
                    if len(kept) >= k:
                        break
        return kept

    def _passages(self, hits: list[Hit], match: str) -> list[Hit]:
        """Rank before excerpting. Whole-item snippet() can take quadratic
        time for common terms. Keep it only for earlier tool results."""
        for hit in hits:
            if hit.keyword_rank is None:
                continue
            if self.bounded_search:
                hit.snippet = self._excerpt(hit.item.id, match)
            else:
                hit.snippet = self.db.execute(
                    "SELECT snippet(items_fts, 0, '', '', ' … ', 40) FROM items_fts "
                    "WHERE items_fts MATCH ? AND rowid = ?",
                    (match, hit.item.id),
                ).fetchone()[0]
        return hits

    def _excerpt(self, item_id: int, match: str) -> str:
        """A character-bounded excerpt from the original, with the archive's own
        stemming and accent handling. Only the small scratch index sees markers.
        An artificial block edge must not turn a partial word into a match."""
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE part USING fts5(text, tokenize='porter unicode61')")
            previous = ""
            blocks = self.archive.text_pieces(item_id, 4096)
            block = next(blocks, "")
            first = block[:EXCERPT_CHARS]
            while block:
                following = next(blocks, "")
                text = previous + block

                db.rollback()
                db.execute("INSERT INTO part VALUES (?)", (text.replace("\x00", " "),))
                marker = "\x1f"
                while marker in text:
                    marker += "\x1e"
                row = db.execute(
                    "SELECT highlight(part, 0, ?, ?) FROM part WHERE part MATCH ?",
                    (marker, marker, match),
                ).fetchone()
                if row:
                    spans = row[0].split(marker)
                    start = len(spans[0])
                    for word, gap in zip(spans[1::2], spans[2::2], strict=True):
                        end = start + len(word)
                        if (not previous or start) and (not following or end < len(text)):
                            at = max(0, start - max(0, EXCERPT_CHARS - len(word)) // 2)
                            return text[at : at + EXCERPT_CHARS]
                        start = end + len(gap)


                previous = block[-(CHUNK_CHARS + 1) :]
                block = following

            return first

    def similar(self, query: str, k: int = 10, filters: Optional[Filters] = None,
                qv: Optional[np.ndarray] = None, index_budget: Optional[int] = None) -> list[Hit]:
        """`index_budget`: see `index_pending` (the model's own search takes
        in every item first)."""
        return self._whole(self._similar(query, k, filters, qv, index_budget))

    def _rank_similar(self, scores: np.ndarray, k: int) -> np.ndarray:
        items = self._items[: self._n]
        if self.bounded_search:
            return best_passages(items, scores)


        take = min(self._n, max(k * 8, 200))
        top = np.argpartition(-scores, take - 1)[:take]
        order = top[np.argsort(-scores[top])]
        return order[best_passages(items[order], scores[order])]

    def _similar(self, query: str, k: int = 10, filters: Optional[Filters] = None,
                 qv: Optional[np.ndarray] = None, index_budget: Optional[int] = None) -> list[Hit]:
        if k <= 0 or (self.bounded_search and not query.strip()):
            return []
        self.index_pending(budget=index_budget)
        self._load()
        if not self._n or not query.strip():
            return []
        if qv is None:
            qv = self.embedder.embed_query(query)
        scores = self._scores(qv)
        filters = filters or Filters()
        where, args = filters.sql()
        if filters.narrows():


            allowed = np.fromiter((r[0] for r in self.db.execute(
                f"SELECT i.id FROM items i WHERE {where}", args)), dtype=np.int64)
            scores[~np.isin(self._items[:self._n], allowed)] = -np.inf
        order = self._rank_similar(scores, k)
        hits = []
        for at in range(0, len(order), WRITE_ROWS):
            page = order[at : at + WRITE_ROWS]
            ids = self._items[page].tolist()
            rows = {
                r["id"]: r
                for r in self.db.execute(
                    f"SELECT {_HEADS} FROM items i "
                    f"WHERE i.id IN ({','.join('?' * len(ids))}) AND {where}",
                    [*ids, *args],
                )
            }
            for idx, item_id in zip(page, ids, strict=True):
                if len(hits) >= k:
                    return hits
                if item_id not in rows:
                    continue
                item = self._kept(rows[item_id], filters.keep)
                if item is None:
                    continue
                start = int(self._starts[idx])
                stop = min(int(self._stops[idx]), start + 300)
                snippet = self.archive.text_part(item_id, start, stop)
                score = float(scores[idx])
                hits.append(Hit(item, score, snippet, similar_rank=len(hits) + 1, similarity=score))
        return hits

    def both(self, query: str, k: int = 10, filters: Optional[Filters] = None,
             index_budget: Optional[int] = None) -> list[Hit]:
        """Merge the two channels by rank, so neither scale dominates."""
        return self._whole(self._both(query, k, filters, index_budget))

    def _both(
        self,
        query: str,
        k: int = 10,
        filters: Filters | None = None,
        index_budget: int | None = None,
    ) -> list[Hit]:
        match = _fts_query(self._rare(_words(query)))
        kw = self._rank_keywords(match, CANDIDATES, filters)
        qv = self.embedder.embed_query(query) if query.strip() else None
        sim = self._similar(query, CANDIDATES, filters, qv=qv, index_budget=index_budget)
        merged: dict[int, Hit] = {}
        for h in kw:
            merged[h.item.id] = Hit(h.item, 1.0 / (RRF_K + h.keyword_rank), h.snippet,
                                    keyword_rank=h.keyword_rank,
                                    similarity=self._similarity(h.item.id, qv))
        for h in sim:
            if h.item.id in merged:
                m = merged[h.item.id]
                m.score += 1.0 / (RRF_K + h.similar_rank)
                m.similar_rank = h.similar_rank
            else:
                merged[h.item.id] = Hit(h.item, 1.0 / (RRF_K + h.similar_rank), h.snippet,
                                        similar_rank=h.similar_rank, similarity=h.similarity)
        hits = sorted(merged.values(), key=lambda h: -h.score)[:k]
        return self._passages(hits, match)

    def _similarity(self, item_id: int, qv: Optional[np.ndarray]) -> Optional[float]:
        """How close one item is to the question in meaning: its best passage."""
        if qv is None or not self._n:
            return None
        rows = self._rows_of(item_id)
        if not len(rows):
            return None
        if self._vectors.stream:
            return max(
                float(np.max(v.astype(np.float32) @ qv)) for v in self._stored_blocks(item_id)
            )
        return float(np.max(self._vectors.matrix()[rows].astype(np.float32) @ qv))

    def search(self, query: str, k: int = 10, mode: str = "both",
               filters: Optional[Filters] = None, time_order: bool = True,
               heads: bool = False) -> list[Hit]:
        """Results come back oldest first. A message
        the model has not read yet (mail_delivery "notice") is never among them. With
        `heads`, each hit's item comes without its text (None): for a reader that reads what
        it needs of it from the archive (ToolBox._search)."""
        hidden = mailbox.hidden_items(self.archive.store)
        if hidden:
            filters = replace(
                filters or Filters(),
                exclude_ids=[*(filters.exclude_ids if filters else ()), *hidden],
            )
        fn = {"both": self._both, "keyword": self._keyword, "similar": self._similar}[mode]
        hits = fn(query, k, filters)
        if time_order:
            hits.sort(key=lambda h: h.item.ts)
        return hits if heads else self._whole(hits)
