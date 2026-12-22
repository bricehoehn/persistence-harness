"""Turning text into vectors for similarity search."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional, Protocol

import numpy as np




os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["ORT_DISABLE_TELEMETRY"] = "1"


def _no_reports() -> None:
    """Switch off onnxruntime's usage reports (on Windows, events that Windows' diagnostics
    service may send on), before a model is made. One first event may be written by the
    import itself."""
    import onnxruntime

    onnxruntime.disable_telemetry_events()


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray:
        """Stored text: return one unit-length row per text."""
        ...

    def embed_query(self, text: str) -> np.ndarray:
        """A search question. Some models prepare questions differently from stored text."""
        ...


class EmbedderMissing(Exception):
    """The embedding model is not on this PC where the settings say. A life never
    downloads it; the message says how to put it there."""


def _unit(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)





OLD_CACHE = Path(tempfile.gettempdir()) / "fastembed_cache"


def _model_folder(model: str) -> Optional[str]:
    """The folder name fastembed keeps a model's files under (Hugging Face's own)."""
    from fastembed import TextEmbedding
    from huggingface_hub.file_download import repo_folder_name
    for description in TextEmbedding._list_supported_models():
        if description.model == model and description.sources.hf:
            return repo_folder_name(repo_id=description.sources.hf, repo_type="model")
    return None


def bring_over(model: str, cache_dir: Path, old: Path = OLD_CACHE) -> bool:
    """Copy the model's files from fastembed's old default place into `cache_dir`,
    once: only when they are there and not yet here. The old copy is left as it
    is. Copied under a temporary name first, so a copy cut short is never taken
    for the model. Returns whether anything was copied."""
    folder = _model_folder(model)
    if folder is None or (cache_dir / folder).exists() or not (old / folder).is_dir():
        return False
    cache_dir.mkdir(parents=True, exist_ok=True)
    partial = cache_dir / f"{folder}.copying"
    shutil.rmtree(partial, ignore_errors=True)
    shutil.copytree(old / folder, partial, symlinks=True)
    partial.rename(cache_dir / folder)
    return True







BATCH = 16


def _by_length(texts: list[str]) -> list[int]:
    """The order of `texts` from shortest to longest (equal lengths keep their order)."""
    return sorted(range(len(texts)), key=lambda i: len(texts[i]))


class FastEmbedder:
    """A small local embedding model (runs on CPU, no outside service).

    With `cache_dir`, the model is read from that folder only and never
    downloaded (a life must not depend on the network to start, nor fetch 670 MB
    in the middle of one): if it is not there, but still in fastembed's old
    temporary folder, it is copied across once; if it is in neither,
    EmbedderMissing says how to put it there.

    onnxruntime's CPU memory arena is off: with it on, the working memory of the
    largest batch ever run was kept for the rest of the life (measured: the harness
    went from 1.85 to 5.07 GB and never gave it back); off, it is given back after each
    batch, for about 10 to 15 % more time a batch (measured on the same archive). Texts
    are embedded shortest first, BATCH at a time, and the rows come back in the order
    given."""

    def __init__(self, model: str = "mixedbread-ai/mxbai-embed-large-v1",
                 cache_dir: Optional[Path] = None, arena: bool = False, batch: int = BATCH):
        _no_reports()
        from fastembed import TextEmbedding
        self.name = model
        self.batch = batch

        options = {} if arena else {"enable_cpu_mem_arena": False}
        if cache_dir is None:
            self._model = TextEmbedding(model, **options)
            return
        cache_dir = Path(cache_dir)
        bring_over(model, cache_dir)
        try:
            self._model = TextEmbedding(model, cache_dir=str(cache_dir), local_files_only=True,
                                        **options)
        except (ValueError, OSError) as e:
            raise EmbedderMissing(
                f"The embedding model {model} is not in {cache_dir} (embed_cache_dir), and a "
                f"life never downloads it. To put it there once, with the network on, type:\n"
                f"  .venv\\Scripts\\python -c \"from fastembed import TextEmbedding; "
                f"TextEmbedding('{model}', cache_dir=r'{cache_dir}')\"\n"
                f"then start the life again. ({type(e).__name__}: {e})") from None

    def _sorted(self, fn, texts: list[str]) -> np.ndarray:
        """`fn` over `texts` shortest first, `self.batch` at a time; rows in the order given."""
        order = _by_length(texts)
        rows = np.array(list(fn([texts[i] for i in order], batch_size=self.batch)),
                        dtype=np.float32)
        out = np.empty_like(rows)
        out[order] = rows
        return out

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        return _unit(self._sorted(self._model.embed, list(texts)))

    def embed_query(self, text: str) -> np.ndarray:
        return _unit(np.array(list(self._model.query_embed([text])), dtype=np.float32))[0]

    def embed_queries(self, texts: list[str]) -> np.ndarray:
        """Several questions at once (the same vectors as embed_query, one per text)."""
        return _unit(self._sorted(self._model.query_embed, list(texts)))

    def token_counts(self, texts: list[str]) -> Optional[list[int]]:
        """How many tokens the model is given for each text (its own tokenizer, which cuts a
        text at the model's limit, 512), or None when that cannot be read. The tokenizer is
        not the model: a count never waits for a call to the model, from any thread."""
        try:
            inner = self._model.model
            tokenizer = getattr(inner, "tokenizer", None)
            if tokenizer is None:
                inner._ensure_tokenizer()
                tokenizer = inner.tokenizer
            return [int(sum(e.attention_mask)) for e in tokenizer.encode_batch(list(texts))]
        except Exception:
            return None


class HashEmbedder:
    """Word-overlap vectors with no model at all. For tests and offline use."""

    def __init__(self, dim: int = 512):
        self.name = f"hash-{dim}"
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                h = int.from_bytes(hashlib.md5(word.encode()).digest()[:4], "little")
                m[row, h % self.dim] += 1.0
        return _unit(m)

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed([text])[0]
