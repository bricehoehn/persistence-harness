"""The speech program in a process of its own: sound comes in, text goes out.

A fault of the native library ends this process and not the application, and its memory is free
again when it ends. It works on the processor alone. It reads its orders from its input and ends
with it, so nothing is left behind when the application is gone. Nothing of the sound or the text
is written to a disk or told to anybody but the one who asked.

    python dictation_worker.py <folder of the speech program>                  can it be used here?
    python dictation_worker.py <folder of the speech program> <model> <threads>"""

import ctypes
import json
import os
import re
import struct
import sys

HEAD = struct.Struct("<II")
MOST = 64 << 20
RATE = 16_000
LOOP = re.compile(r"(.{2,80}?)\1{4,}.*", re.DOTALL)
NO_REPORT, NO_HEAP = 0x8003, 1


def send(stream, said: dict, sound: bytes = b"") -> None:
    words = json.dumps(said).encode()
    stream.write(HEAD.pack(len(words), len(sound)) + words)
    stream.write(sound)
    stream.flush()


def receive(stream) -> tuple[dict, bytes] | None:
    """None: the other side is gone."""
    head = stream.read(HEAD.size)
    if len(head) < HEAD.size:
        return None
    sizes = HEAD.unpack(head)
    if max(sizes) > MOST:
        return None
    words, sound = (stream.read(size) for size in sizes)
    return (json.loads(words), sound) if (len(words), len(sound)) == sizes else None


class Engine:
    """transcribe.cpp with one model."""

    def __init__(self, folder: str, model: str | None, threads: int):
        os.environ["TRANSCRIBE_BACKENDS"] = "cpu"
        sys.path.insert(0, folder)
        import transcribe_cpp

        transcribe_cpp.backends()
        if model is None:
            return
        self._model = transcribe_cpp.Model(model, backend="cpu")
        self._session = self._model.session(n_threads=threads)
        self._broken_off = transcribe_cpp.OutputTruncated
        self._styles = self._model.supports("transcript_style")

    def hear(self, sound: bytes, language: str, every_word: bool) -> tuple[str, bool]:
        """The text, and whether that is all. `sound`: 16 bits for each of 16,000 moments a second,
        one channel."""
        import numpy

        numbers = numpy.frombuffer(sound, "<i2").astype(numpy.float32) / 32768
        style = {"transcript_style": "verbatim" if every_word else "clean"} if self._styles else {}
        try:
            return self._session.run(numbers, language=language, **style).text, True
        except self._broken_off as error:
            return LOOP.sub(r"\1", error.partial_result.text), False


def _tells_nobody() -> None:
    """A fault of the library must not leave a picture of the memory, with what was said in it, for
    Windows to keep or to send."""
    ctypes.windll.kernel32.SetErrorMode(NO_REPORT)
    ctypes.windll.kernel32.WerSetFlags(NO_HEAP)


def _fault(error: BaseException) -> dict:
    return {
        "error": f"{type(error).__name__}: {error}",
        "windows": getattr(error, "winerror", None),
        "memory": isinstance(error, MemoryError),
    }


def main(argv: list[str], open_engine=Engine) -> int:
    _tells_nobody()

    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    orders = sys.stdin.buffer
    folder, model, threads = argv[1], *(argv[2:4] or (None, 1))
    try:
        engine = open_engine(folder, model, int(threads))
    except Exception as error:
        send(answers, _fault(error))
        return 1
    send(answers, {"ready": True})
    while model is not None and (order := receive(orders)) is not None:
        said, sound = order
        try:
            text, whole = engine.hear(sound, said["language"], said["every_word"])
            send(answers, {"text": text, "whole": whole})
        except Exception as error:
            send(answers, _fault(error))
        order = sound = None
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
