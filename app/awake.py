"""Keeps the PC from going to sleep while something long is at work. The screen may go off.

Windows counts this for the thread that asks and forgets it when that thread ends, so nothing can
be left behind."""

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager

ON, AS_USUAL = 0x80000001, 0x80000000


def keep(on: bool) -> None:
    """For this thread, until it says otherwise or ends."""
    ctypes.windll.kernel32.SetThreadExecutionState(ON if on else AS_USUAL)


@contextmanager
def held() -> Iterator[None]:
    """Awake for as long as the block runs, in the thread that runs it."""
    keep(True)
    try:
        yield
    finally:
        keep(False)
