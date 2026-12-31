"""Processor, memory, graphics cards and drives of this PC. It only looks, changes nothing.

GB means 2**30 bytes, as Windows shows memory and disk. What cannot be found out is None.
`python -m app.hardware` prints the look as JSON (no names of the user or the PC in it).
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

from app import system

GB = 2**30
VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel"}
RECOMMENDED_MEMORY_GB, RECOMMENDED_CARD_GB = 48, 12
WINDOWS_GB = 6
MACHINE_GB = (2, 6)
MACHINE_CPUS = (2, 6)
COMMON_GB = 32
MICROSOFT = 0x1414
SMI_FIELDS = 5
CUDA13_COMPUTE = 7.5
REMOVABLE, FIXED = 2, 3
OWN_MEMORY_GB = 2
CARD_USE = r"\GPU Adapter Memory(*)\Dedicated Usage"
PDH_WHOLE = 0x400 | 0x1000 | 0x8000
PDH_MORE_DATA = 0x800007D2


def _gb(n: int | None) -> float | None:
    return None if n is None else round(n / GB, 1)





def _cores() -> int | None:
    """Physical cores (GetLogicalProcessorInformationEx, one record per core)."""
    try:
        query = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
        size = wintypes.DWORD(0)
        query(0, None, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not size.value or not query(0, buf, ctypes.byref(size)):
            return None
        at = count = 0
        while at < size.value:
            at += int.from_bytes(buf.raw[at + 4 : at + 8], "little")
            count += 1
        return count
    except (OSError, AttributeError):
        return None


def processor() -> dict:
    name = system.read_value(
        r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString"
    )
    return {
        "name": " ".join(name.split()) if name else None,
        "cores": _cores(),
        "threads": os.cpu_count(),
    }


class _MEMORYSTATUS(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("load", wintypes.DWORD),
        *(
            (n, ctypes.c_uint64)
            for n in (
                "total",
                "free",
                "page_total",
                "page_free",
                "virtual_total",
                "virtual_free",
                "extended",
            )
        ),
    ]


def memory() -> dict:
    """installed: what is built in. usable: what Windows can use. free: right now."""
    installed = usable = free = None
    try:
        status = _MEMORYSTATUS(length=ctypes.sizeof(_MEMORYSTATUS))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            usable, free = status.total, status.free
        kb = ctypes.c_uint64(0)
        if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
            installed = kb.value * 1024
    except (OSError, AttributeError):
        pass
    return {"installed_gb": _gb(installed), "usable_gb": _gb(usable), "free_gb": _gb(free)}





class _DESC1(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_wchar * 128),
        ("vendor", wintypes.UINT),
        ("device", wintypes.UINT),
        ("subsys", wintypes.UINT),
        ("revision", wintypes.UINT),
        ("video", ctypes.c_size_t),
        ("system", ctypes.c_size_t),
        ("shared", ctypes.c_size_t),
        ("luid_low", wintypes.DWORD),
        ("luid_high", wintypes.LONG),
        ("flags", wintypes.UINT),
    ]


def _method(obj, index: int, *argtypes):
    """Method `index` of a COM object's table."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    call = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])
    return lambda *args: call(obj, *args)


def _guid(text: str):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


class _VALUE(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("number", ctypes.c_int64)]


class _COUNTED(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("value", _VALUE)]


def _pdh():
    """Windows' reader of performance counters. Each call answers 0 when it went well."""
    dll = ctypes.WinDLL(str(system.SYSTEM32 / "pdh.dll"))
    handle, size = ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)
    for name, takes in {
        "PdhOpenQueryW": (wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(handle)),
        "PdhAddEnglishCounterW": (
            handle,
            wintypes.LPCWSTR,
            ctypes.c_size_t,
            ctypes.POINTER(handle),
        ),
        "PdhCollectQueryData": (handle,),
        "PdhGetFormattedCounterArrayW": (handle, wintypes.DWORD, size, size, handle),
        "PdhCloseQuery": (handle,),
    }.items():
        call = getattr(dll, name)
        call.argtypes, call.restype = takes, wintypes.DWORD
    return dll


def _luid(high: int, low: int) -> str:
    """A card's number as the counters write it. `high` is signed in Windows' list."""
    return f"luid_0x{high & 0xFFFFFFFF:08x}_0x{low:08x}"


def _per_card(counted) -> dict:
    """Bytes held of each card, from (name, status, bytes) of all its parts. A card with a part
    that has no valid figure (status 0 or 1) is left out: the rest would say too little."""
    held, unknown = {}, set()
    for name, status, number in counted:
        card = (name or "").lower().rpartition("_phys_")[0]
        held[card] = held.get(card, 0) + number
        if status not in (0, 1) or number < 0:
            unknown.add(card)
    return {card: number for card, number in held.items() if card and card not in unknown}


def _card_use(load=_pdh) -> dict:
    """Bytes of each card's own memory that all programs hold now, by _luid(): the counter behind
    Task Manager, by its English name, which Windows takes in every language. Empty if Windows
    cannot say."""
    try:
        pdh, query, counter = load(), ctypes.c_void_p(), ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)):
            return {}
        try:
            if pdh.PdhAddEnglishCounterW(
                query, CARD_USE, 0, ctypes.byref(counter)
            ) or pdh.PdhCollectQueryData(query):
                return {}
            size, count = wintypes.DWORD(0), wintypes.DWORD(0)
            ask = counter, PDH_WHOLE, ctypes.byref(size), ctypes.byref(count)
            if pdh.PdhGetFormattedCounterArrayW(*ask, None) != PDH_MORE_DATA:
                return {}
            items = (_COUNTED * (size.value // ctypes.sizeof(_COUNTED) + 1))()
            if pdh.PdhGetFormattedCounterArrayW(*ask, items):
                return {}
            return _per_card(
                (item.name, item.value.status, item.value.number) for item in items[: count.value]
            )
        finally:
            pdh.PdhCloseQuery(query)
    except (OSError, AttributeError, ValueError):
        return {}


def _fill_free(cards: list, use=_card_use) -> None:
    """free_gb of each (card, bytes of its own memory, _luid()), where it can be told. Not for
    NVIDIA's, whose own tool says it, nor for graphics inside the processor: the little memory set
    aside for them says nothing about room for a model."""
    asked = [
        each
        for each in cards
        if each[0]["vendor"] != "NVIDIA" and each[0]["memory_gb"] >= OWN_MEMORY_GB
    ]
    held = use() if asked else {}
    for card, whole, luid in asked:
        if luid in held:
            card["free_gb"] = _gb(max(0, whole - held[luid]))


def adapters() -> list | None:
    """The graphics cards present now, from Windows' own list (DXGI), with each card's own
    memory, what is free of it and driver version. None if Windows cannot be asked."""
    try:
        dxgi = ctypes.WinDLL(str(system.SYSTEM32 / "dxgi.dll"))
        factory = ctypes.c_void_p()
        iid = _guid("770aae78-f26f-4dba-a829-253c83d1b387")
        if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
            return None
        found, index = [], 0
        device = _guid("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
        while True:
            adapter = ctypes.c_void_p()
            if (
                _method(factory, 12, wintypes.UINT, ctypes.c_void_p)(
                    index, ctypes.byref(adapter)
                )
                != 0
            ):
                break
            index += 1
            desc, version = _DESC1(), ctypes.c_int64(0)
            ok = _method(adapter, 10, ctypes.c_void_p)(ctypes.byref(desc)) == 0
            known = (
                _method(adapter, 9, ctypes.c_void_p, ctypes.c_void_p)(
                    ctypes.byref(device), ctypes.byref(version)
                )
                == 0
            )
            _method(adapter, 2)()
            if not ok or desc.flags & 2 or desc.vendor == MICROSOFT:
                continue
            v = version.value
            card = {
                "name": desc.name,
                "vendor": VENDORS.get(desc.vendor, f"0x{desc.vendor:04X}"),
                "memory_gb": _gb(desc.video),
                "free_gb": None,
                "driver": ".".join(str(v >> s & 0xFFFF) for s in (48, 32, 16, 0))
                if known
                else None,
            }
            found.append((card, desc.video, _luid(desc.luid_high, desc.luid_low)))
        _method(factory, 2)()
        _fill_free(found)
        return [card for card, _, _ in found]
    except (OSError, AttributeError, ValueError):
        return None


def nvidia(run=system._run) -> list:
    """What NVIDIA's own tool says: driver, memory, compute capability and the newest CUDA
    the driver takes. Empty without the tool."""
    tool = str(system.SYSTEM32 / "nvidia-smi.exe")
    table = run(
        [
            tool,
            "--query-gpu=name,driver_version,memory.total,memory.free,compute_cap",
            "--format=csv,noheader,nounits",
        ]
    )
    if not table:
        return []
    header = re.search(r"CUDA(?: UMD)? Version\s*:\s*([\d.]+)", run([tool]) or "")

    def number(text, scale=1.0):
        try:
            return round(float(text) * scale, 1)
        except ValueError:
            return None

    cards = []
    for line in table.splitlines():
        fields = [f.strip() for f in line.split(",")]
        if len(fields) == SMI_FIELDS:
            cards.append(
                {
                    "name": fields[0],
                    "vendor": "NVIDIA",
                    "driver": fields[1],
                    "memory_gb": number(fields[2], 1 / 1024),
                    "free_gb": number(fields[3], 1 / 1024),
                    "compute": number(fields[4]),
                    "cuda": header.group(1) if header else None,
                }
            )
    return cards


def graphics(listed=adapters, tool=nvidia) -> list | None:
    """All cards, NVIDIA's filled in by its tool. None: unknown; []: no card found."""
    cards, own = listed(), tool()
    if cards is None:
        return own or None
    others = [c for c in cards if not (own and c["vendor"] == "NVIDIA")]
    return own + others


def best_card(cards: list | None) -> dict | None:
    """The card the model would use: one with memory of its own, NVIDIA first, then the
    largest."""
    real = [c for c in cards or [] if (c.get("memory_gb") or 0) >= OWN_MEMORY_GB]
    return max(real, key=lambda c: (c["vendor"] == "NVIDIA", c["memory_gb"]), default=None)


def _version(text) -> tuple:
    return tuple(int(p) for p in str(text).split(".") if p.isdigit())


def engine_parts(cards: list | None) -> list:
    """The parts of the engine that fit the card and its driver (ids of parts.json).
    CUDA 13 needs a card of compute capability 7.5 or newer."""
    card = best_card(cards)
    if card is None:
        return ["llama-cpu"]
    if card["vendor"] == "NVIDIA":
        cuda, compute = _version(card.get("cuda")), card.get("compute") or 0

        if cuda >= (13, 0) and compute >= CUDA13_COMPUTE:
            return ["cuda13-runtime", "llama-cuda13"]
        if cuda >= (12, 4):
            return ["cuda12-runtime", "llama-cuda12"]
    return ["llama-vulkan"]





def _volume(root: str) -> tuple[int, str] | None:
    """(drive type, file system) of "C:\\": type 2 removable, 3 fixed, 4 network."""
    try:
        kind = ctypes.windll.kernel32.GetDriveTypeW(root)
        name = ctypes.create_unicode_buffer(64)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            root, None, 0, None, None, None, name, len(name)
        )
        return kind, name.value if ok else None
    except (OSError, AttributeError):
        return 0, None


def drives() -> list:
    """Fixed and removable drives with their free space."""
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except (OSError, AttributeError):
        return []
    found = []
    for i in range(26):
        root = f"{chr(65 + i)}:\\"
        if not mask >> i & 1:
            continue
        kind, filesystem = _volume(root)
        if kind not in (REMOVABLE, FIXED):
            continue
        try:
            use = shutil.disk_usage(root)
        except OSError:
            use = None
        found.append(
            {
                "drive": root[:2],
                "fixed": kind == FIXED,
                "filesystem": filesystem,
                "total_gb": _gb(use and use.total),
                "free_gb": _gb(use and use.free),
            }
        )
    return found


def folder_problems(
    folder: str,
    need_gb: float,
    max_length: int | None = None,
    volume=_volume,
    usage=shutil.disk_usage,
) -> list:
    """Why a folder cannot hold the big files or the machine; empty when it can."""
    path = Path(folder)
    if not path.is_absolute() or not re.match(r"^[A-Za-z]:\\", str(path)):
        return ["Give a full path on a drive of this PC, like D:\\Models."]
    problems = []
    if not str(path).isascii():
        problems.append("The path has letters outside plain English ones.")
    if max_length and len(str(path)) > max_length:
        problems.append(f"The path is longer than {max_length} characters.")
    kind, filesystem = volume(path.anchor)
    if kind != FIXED:
        problems.append("This is not a drive inside this PC. Choose one that is.")
    if filesystem != "NTFS":
        found = filesystem or "in an unknown way"
        problems.append(f"This drive is formatted as {found}. It has to be NTFS, Windows' own way.")
    there = path
    while not there.exists() and there.parent != there:
        there = there.parent
    if os.path.normcase(os.path.realpath(there)) != os.path.normcase(str(there)):
        problems.append("This folder only leads to another place (a link). Choose the real one.")
    try:
        free = usage(there).free / GB
        if free < need_gb:
            problems.append(f"{need_gb:g} GB free are needed; {free:.1f} GB are free.")
    except OSError:
        problems.append("The free space on this drive cannot be read.")
    return problems


def writable(folder: str) -> bool:
    """Whether this user may make something there: tried with an empty folder that goes again."""
    there = Path(folder)
    while not there.exists() and there.parent != there:
        there = there.parent
    trial = there / f"trial-{uuid.uuid4().hex}"
    try:
        trial.mkdir()
        trial.rmdir()
    except OSError:
        return False
    return True


def roomiest(drives: list[dict], first: str, need) -> str:
    """The drive for the big files: `first`, or the built-in one with the most room when that one
    has less than `need()` GB free and another one has enough."""
    free = {
        drive["drive"]: drive["free_gb"] or 0
        for drive in drives
        if drive["filesystem"] == "NTFS" and drive["fixed"]
    }
    first = first.upper()
    if first not in free or free[first] >= (least := need()):
        return first
    best = max(free, key=free.get)
    return best if free[best] >= least else first





def machine_size(threads: int | None, memory_gb: float | None) -> dict:
    """What is proposed for the model's machine on this PC (harness/machine_profile.py): a quarter
    of the processors and an eighth of the memory, within limits. One processor is always left."""
    least, most = MACHINE_CPUS
    cpus = min(max(least, min(most, (threads or 0) // 4)), max(1, (threads or least + 1) - 1))
    least, most = MACHINE_GB
    size = max(least, min(most, round((memory_gb or COMMON_GB) / 8)))
    return {"cpus": cpus, "memory_mb": size * 1024}


def new_machine() -> dict:
    """The setting of a new run with a machine, for this PC as it is now."""
    return {"machine_profile": machine_size(os.cpu_count(), memory()["usable_gb"])}


def memory_sum(
    memory_gb: float | None,
    cards: list | None,
    model_gb: float,
    vision_gb: float,
    context_gb: float | None = None,
) -> dict:
    """Model, vision file, context, machine and Windows against memory and free card memory,
    with each figure shown. The verdict is never a promise."""
    card = best_card(cards)
    card_total = card["memory_gb"] if card else (None if cards is None else 0)
    card_free = card.get("free_gb") if card else None
    card_counted = card_total if card_free is None else card_free
    items = [
        ("model", round(model_gb, 1)),
        ("vision file", round(vision_gb, 1)),
        ("context", None if context_gb is None else round(context_gb, 1)),
        ("its own computer", machine_size(None, memory_gb)["memory_mb"] // 1024),
        ("Windows", WINDOWS_GB),
    ]
    need = round(sum(v or 0 for _, v in items), 1)
    have = None if memory_gb is None else round(memory_gb + (card_counted or 0), 1)
    notes = []
    if context_gb is None:
        notes.append("The context is not counted: its size is unknown here.")
    if card and card_free is None:
        notes.append("Free card memory is unknown; all of the card's memory is counted.")
    if card_total is None:
        notes.append("The graphics card is unknown.")

    good = (
        have is not None
        and need <= have
        and memory_gb >= RECOMMENDED_MEMORY_GB - 0.5
        and (card_total or 0) >= RECOMMENDED_CARD_GB - 0.5
    )
    return {
        "items": items,
        "need_gb": need,
        "memory_gb": memory_gb,
        "card_gb": card_counted,
        "have_gb": have,
        "notes": notes,
        "verdict": "as recommended" if good else "may be slow or not fit",
    }


def look() -> dict:
    cards = graphics()
    return {
        "processor": processor(),
        "memory": memory(),
        "graphics": cards,
        "engine_parts": engine_parts(cards),
        "drives": drives(),
    }


if __name__ == "__main__":
    sys.stdout.write(json.dumps(look(), indent=1) + "\n")
