"""Share the embedding model between archive search and the background indexer."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np

from .embed import Embedder

MIN_WAIT = 0.001
SEARCH_WAIT = 10.0


class IndexerHeld(Exception):
    """The indexer must yield to the loop or stop."""


class SharedEmbedder:
    """Serialize embedding calls, with a bounded search wait for an indexing call.

    If the indexer is still embedding after its deadline, search can use the model
    concurrently. One late call is reported only once, even across several searches.
    """

    def __init__(self, inner: Embedder):
        self.inner = inner
        self.name = inner.name
        self.dim = getattr(inner, "dim", None)
        self._lock = threading.Lock()
        self.log: Callable[[str], None] = lambda _text: None
        self._since: tuple[float, float] | None = None
        self._told: float | None = None
        self.waited = 0.0
        self.waits = 0

    def token_counts(self, texts: list[str]) -> list[int] | None:
        """Tokenization does not need to wait for the embedding model."""
        count = getattr(self.inner, "token_counts", None)
        return count(texts) if count is not None else None

    def embed(self, texts: list[str]) -> np.ndarray:
        return self._call(self.inner.embed, texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._call(self.inner.embed_query, text)

    def _call(self, fn: Callable, *args) -> np.ndarray:
        start = time.monotonic()
        while True:

            current = self._since
            since, limit = current or (start, SEARCH_WAIT)
            left = limit - (time.monotonic() - since)
            if left <= 0:
                acquired = self._lock.acquire(blocking=False)
                break
            if self._lock.acquire(timeout=min(left, 0.05)):
                acquired = True
                break
        try:
            waited = time.monotonic() - start
            if waited > MIN_WAIT:
                self.waited += waited
                self.waits += 1
            if not acquired and current and since != self._told:
                self._told = since
                try:
                    self.log(
                        "Search continued alongside the indexing of new archive items "
                        f"after the indexing call exceeded {limit:g} s."
                    )
                except Exception:
                    pass
            return fn(*args)
        finally:
            if acquired:
                self._lock.release()

    def background(
        self, fn: Callable, texts: list[str], wait: float, stop: Callable[[], bool]
    ) -> np.ndarray:
        """Recheck the stop gate while waiting and after acquiring the model."""
        while not self._lock.acquire(timeout=0.1):
            if stop():
                raise IndexerHeld()
        try:
            if stop():
                raise IndexerHeld()
            self._since = (time.monotonic(), wait)
            return fn(texts)
        finally:
            self._since = None
            self._lock.release()
