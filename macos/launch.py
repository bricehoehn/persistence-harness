"""Local Mac launcher commands. No shell expansion or separate storage format."""
import os
from pathlib import Path
import sys


def valid_location(text):
    return (text.startswith("/") and not text.startswith("//") and
            all(character.isprintable() for character in text) and
            not {"", ".", ".."}.intersection(text[1:].split("/")))


def pointer(directory, name):
    if name.startswith("./"):
        name = os.path.join(directory, name[2:])
    return Path(name) if valid_location(name) else None


def start(folder, generation):
    from harness.place import HERE
    args = [sys.executable, "-m", "harness.startwindow", "--life", os.fspath(folder), "run"]
    if generation:
        args.extend(("--began-generation", generation))
    args.extend(("--machine-folder-read", str(HERE.machine or "")))
    return args


def emergency(folder):
    scope = ["--life", os.fspath(folder)] if folder else []
    return [sys.executable, "-m", "harness.power", *scope, "emergency"]


def prepare_directory(source, destination):
    # Darwin's exclusive rename never overwrites a concurrent run, even an empty folder.
    import ctypes as c
    libc = c.CDLL(None, use_errno=True)
    move = libc.renamex_np
    move.argtypes = [c.c_char_p, c.c_char_p, c.c_uint]
    move.restype = c.c_int
    rename_excl = 4
    if move(os.fsencode(source), os.fsencode(destination), rename_excl) != 0:
        reason = c.get_errno()
        raise OSError(reason, os.strerror(reason), destination)
