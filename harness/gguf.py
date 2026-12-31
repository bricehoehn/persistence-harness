"""What the head of a GGUF model file says about a context: how large the model was made for, and
what each token of one takes in memory. A .basalt file has the same figures in its
description. Only looks, and reads no further than it has to."""

import json
import mmap
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_PLAIN = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_TEXT, _LIST = 8, 9
_MOST_VALUES = 100_000
_MOST_PARTS, _MOST_WORDS = 511, 64 << 20
_WORDS = "tokenizer."


@dataclass(frozen=True)
class Head:
    values: dict
    sizes: dict

    def told(self, name: str, default=0):
        """A figure that stands under the architecture's own name."""
        value = self.values.get(f"{self.values.get('general.architecture')}.{name}")
        return value if type(value) is int else default

    def token_bytes(self) -> int:
        """The memory of one token of a context, one byte for each value, as the engine is told to
        keep it. 0: it does not say."""
        layers, heads = self.told("block_count"), self.told("attention.head_count")
        if not layers or not heads:
            return 0

        layers //= max(self.told("full_attention_interval", 1), 1)
        size = self.told("embedding_length") // heads
        each = self.told("attention.key_length", size) + self.told("attention.value_length", size)
        return layers * self.told("attention.head_count_kv", heads) * each


class Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, form: str):
        (value,) = struct.unpack_from(f"<{form}", self.data, self.at)
        self.at += struct.calcsize(f"<{form}")
        return value

    def text(self) -> str:
        size, start = self.take("Q"), self.at
        if size > len(self.data) - start:
            raise ValueError
        self.at += size
        return self.data[start : self.at].decode("utf-8", "replace")

    def value(self, kind: int):
        """Lists are passed over: none of them is needed."""
        if kind == _TEXT:
            return self.text()
        if kind != _LIST:
            return self.take(_PLAIN[kind])
        inner, count = self.take("I"), self.take("Q")
        if inner in _PLAIN:
            self.at += struct.calcsize(f"<{_PLAIN[inner]}") * count
            return None
        for _ in range(count):
            self.value(inner)
        return None


def _described(data) -> Head:
    """Of a .basalt file: a table of parts, one of them its description. `sizes`: the bytes of each."""
    (count,) = struct.unpack_from("<I", data, 12)
    parts = {}
    for at in range(64, 64 + 128 * min(count, _MOST_PARTS), 128):
        name = data[at : at + 64].rstrip(b"\0").decode("ascii")
        parts[name] = struct.unpack_from("<QQ", data, at + 64)
    start, size = parts["meta"]
    if size > _MOST_WORDS:
        raise ValueError
    said = json.loads(data[start : start + size])
    said = said.get("gguf_kv") if isinstance(said, dict) else None
    if not isinstance(said, dict):
        raise ValueError
    return Head(said, {name: size for name, (_start, size) in parts.items()})


@lru_cache(maxsize=256)
def _head(path: Path, _stamp: tuple) -> Head:
    values = {}
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:8] == b"BASALTMF":
            return _described(data)
        if data[:4] != b"GGUF":
            raise ValueError
        read = Reader(data)
        read.at = 16
        count = read.take("Q")
        if count > _MOST_VALUES:
            raise ValueError
        for _ in range(count):
            name = read.text()
            if name.startswith(_WORDS) and Head(values, {}).told("context_length"):
                break
            values[name] = read.value(read.take("I"))
    return Head(values, {})


def head(path: Path) -> Head:
    """Of a file that is away or no GGUF: one that says nothing."""
    try:
        at = path.stat()
        return _head(path, (at.st_size, at.st_mtime_ns))
    except (OSError, ValueError, KeyError, struct.error):
        return Head({}, {})


def made_for(path: Path) -> int:
    """The largest context the model was made for. 0: its file does not say."""
    return head(path).told("context_length")
