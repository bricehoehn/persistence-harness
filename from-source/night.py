"""Night mode: start the run at night when the graphics card is idle, stop it for a game.

    python night.py check   show what it sees now; starts and stops nothing
    python night.py try     run it in this window, at any hour (Ctrl+C ends it)
    python night.py on      turn night mode on (and again at every sign-in)
    python night.py off     turn it off
    python night.py watch   what "on" runs, with no window

It is off until you run "on". It starts only a run that you have started by hand before,
that was stopped normally and whose internet switch is off. It never changes the internet
switch, and it stops only what it started. See NIGHT.md. Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import quote, urlsplit

# The program's own Python does not look beside the script for imports.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness_window as hw  # noqa: E402

ROOT = hw.ROOT
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "PersistenceHarnessNight"

TICK = 15              # seconds between two looks
START_GRACE = 90       # seconds a start may take to show itself
STOP_AGAIN = 120       # seconds before a stop that has not ended is asked again
OFF_GIVE_UP = 600      # seconds "off" waits for a stop before it gives up

# Changed in night.json in the data folder, not here (see NIGHT.md).
DEFAULTS = {
    "start": "01:00",
    "stop": "06:00",
    "idle_minutes": 10,
    "gpu_idle": 10,    # percent: under this, nobody is using the card
    "gpu_game": 30,    # percent: one other program over this, twice in a row, is a game
    "games": [],       # more program names or folder parts that mean a game
    "not_games": [],   # program names or folder parts that never mean one
}
GAME_FOLDERS = (
    "\\steamapps\\common\\", "\\epic games\\", "\\xboxgames\\", "\\riot games\\",
    "\\gog galaxy\\games\\", "\\gog games\\", "\\ubisoft game launcher\\games\\",
    "\\ea games\\", "\\roblox\\versions\\", "\\microsoft.minecraft",
    "\\java-runtime-", "\\jre-legacy\\",          # the Java that Minecraft brings
)
NOT_GAMES = (
    "\\steamapps\\common\\wallpaper_engine\\", "\\steamapps\\common\\steamvr\\",
    "\\steamworks shared\\", "\\epic games\\launcher\\", "\\epic games\\epic online services\\",
    "\\riot games\\riot client\\", "crashhandler", "crashpad",
)
MACHINES = {"qemu-system-x86_64.exe", "qemu-system-x86_64w.exe"}     # the model's computer
# Model servers. One that the harness started is its own by its parents. Another one is not,
# except while the run has none of its own on the card: then it may be the server it talks to.
MODEL_SERVERS = {
    "llama-server.exe", "llama-fit-params.exe", "koboldcpp.exe", "strata.exe",
    "strata-vision.exe", "strata-nemochonk.exe",
}
DESKTOP = {"dwm.exe", "csrss.exe", "system"}


# ---- What the PC is doing -------------------------------------------------------------

@dataclass
class Process:
    pid: int
    name: str
    path: str = ""
    parent: int = 0
    born: int = 0          # when it was started; 0 where Windows does not tell it


def processes() -> list[Process]:
    """Every running program. The path is empty where Windows does not tell it."""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD),
                    ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                    ("pcPriClassBase", w.LONG), ("dwFlags", w.DWORD),
                    ("szExeFile", w.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR,
                                                  ctypes.POINTER(w.DWORD)]
    kernel.GetProcessTimes.argtypes = [w.HANDLE, *[ctypes.POINTER(w.FILETIME)] * 4]
    kernel.CloseHandle.argtypes = [w.HANDLE]

    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)
    if snapshot == w.HANDLE(-1).value:
        raise OSError("the running programs could not be listed")
    found = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            one = Process(entry.th32ProcessID, entry.szExeFile,
                          parent=entry.th32ParentProcessID)
            handle = kernel.OpenProcess(0x1000, False, one.pid)
            if handle:
                text = ctypes.create_unicode_buffer(1024)
                size = w.DWORD(1024)
                if kernel.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(size)):
                    one.path = text.value
                times = [w.FILETIME() for _ in range(4)]
                if kernel.GetProcessTimes(handle, *map(ctypes.byref, times)):
                    one.born = times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
                kernel.CloseHandle(handle)
            found.append(one)
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found


class Card:
    """How much of the graphics card each program uses, from the counters that Task Manager
    reads. The English names are asked for, so a Windows in any language answers."""

    COUNTER = "\\GPU Engine(*)\\Utilization Percentage"

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.ctypes, self.w = ctypes, w

        class Value(ctypes.Structure):
            _fields_ = [("status", w.DWORD), ("number", ctypes.c_double)]

        class Item(ctypes.Structure):
            _fields_ = [("name", w.LPWSTR), ("value", Value)]

        self.item = Item
        pdh = self.pdh = ctypes.WinDLL("pdh")
        handle = ctypes.c_void_p
        pdh.PdhOpenQueryW.argtypes = [w.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(handle)]
        pdh.PdhAddEnglishCounterW.argtypes = [handle, w.LPCWSTR, ctypes.c_size_t,
                                              ctypes.POINTER(handle)]
        pdh.PdhCollectQueryData.argtypes = [handle]
        pdh.PdhGetFormattedCounterArrayW.argtypes = [
            handle, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD), ctypes.c_void_p]
        for name in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
                     "PdhGetFormattedCounterArrayW"):
            getattr(pdh, name).restype = w.DWORD
        self.query, self.counter = handle(), handle()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) or pdh.PdhAddEnglishCounterW(
                self.query, self.COUNTER, 0, ctypes.byref(self.counter)):
            raise OSError("Windows has no graphics card counters here")
        pdh.PdhCollectQueryData(self.query)

    def read(self) -> dict[int, float] | None:
        """{pid: percent} since the last read, or None where it cannot be told."""
        ctypes, w = self.ctypes, self.w
        if self.pdh.PdhCollectQueryData(self.query):
            return None
        size, count = w.DWORD(0), w.DWORD(0)
        answer = self.pdh.PdhGetFormattedCounterArrayW(
            self.counter, 0x200, ctypes.byref(size), ctypes.byref(count), None)
        if answer != 0x800007D2 or not size.value:          # PDH_MORE_DATA
            return None
        room = ctypes.create_string_buffer(size.value)
        if self.pdh.PdhGetFormattedCounterArrayW(
                self.counter, 0x200, ctypes.byref(size), ctypes.byref(count), room):
            return None
        items = ctypes.cast(room, ctypes.POINTER(self.item))
        return per_program((items[i].name, items[i].value.number) for i in range(count.value)
                           if items[i].value.status in (0, 1))


def per_program(counters) -> dict[int, float]:
    """The counters are one for each program and part of the card. Only the parts that draw
    and compute count: not video playback or copying."""
    found: dict[int, float] = {}
    for name, number in counters:
        match = re.match(r"pid_(\d+)_.*_engtype_(.*)$", name or "")
        if match and re.search("3d|compute", match[2], re.IGNORECASE):
            pid = int(match[1])
            found[pid] = found.get(pid, 0.0) + number
    return found


def in_folders(process: Process, folders) -> bool:
    path = process.path.lower()
    return any(path.startswith(str(folder).lower().rstrip("\\/") + os.sep) for folder in folders)


def ours_already(process: Process, names: dict[int, Process], folders) -> bool:
    """Whether the harness runs it: from its own folders, or started by a program that does. An
    engine can lie elsewhere: NemoChonk's is the one that Strata installed."""
    if process.name.lower() in MACHINES:
        return True
    passed = set()
    while process.pid not in passed:
        if in_folders(process, folders):
            return True
        passed.add(process.pid)
        parent = names.get(process.parent)
        # Windows gives the number of an ended program to a new one: that is no parent.
        if parent is None or process.born and parent.born > process.born:
            return False
        process = parent
    return False


def game_program(running: list[Process], settings: dict) -> str:
    """The name of a running game, told by the folder it runs from; "" if none shows."""
    more = [word.lower() for word in settings["games"]]
    never = [word.lower() for word in (*NOT_GAMES, *settings["not_games"])]
    for process in running:
        name, path = process.name.lower(), process.path.lower()
        if any(word in path or word == name for word in never):
            continue
        if any(word in path for word in GAME_FOLDERS) or any(
                word == name or word in path for word in more):
            return process.name
    return ""


def card_use(use: dict[int, float] | None, running: list[Process], settings: dict, folders,
             going: bool = False):
    """(percent used by everything but the harness, name and percent of the busiest program
    that could be a game), or None where the card cannot be read. `going`: night mode's run is."""
    if use is None:
        return None
    names = {process.pid: process for process in running}
    never = [word.lower() for word in (*NOT_GAMES, *settings["not_games"])]
    ours = {pid for pid in use if pid in names and ours_already(names[pid], names, folders)}
    attached = going and not ours        # it may use a model server that somebody else started
    total, top = 0.0, ("", 0.0)
    for pid, percent in use.items():
        process = names.get(pid, Process(pid, f"program {pid}"))
        name, path = process.name.lower(), process.path.lower()
        if pid in ours or any(word == name or word in path for word in never):
            continue          # the harness, and what is known never to be a game
        if attached and name in MODEL_SERVERS:
            continue
        total += percent
        if name not in DESKTOP and percent > top[1]:
            top = (process.name, percent)
    return min(total, 100.0), top


# ---- The harness ------------------------------------------------------------------------

class Refused(Exception):
    pass


class Program:
    """The harness, asked the way its own page asks, over 127.0.0.1 only."""

    def __init__(self, data: Path):
        self.data = data
        self._entry = None          # (port, cookie, page key)

    def up(self) -> bool:
        return hw.answers(self.data)

    def ensure(self) -> None:
        hw.ensure_host(self.data)

    def attention(self) -> bool:
        return bool(hw.ask(self.data, "GET", "/host/state").get("attention"))

    def stop_all(self) -> None:
        if not hw.ask(self.data, "POST", "/host/stop-run", 120).get("accepted"):
            raise Refused("the stop was not taken for every run")

    def _request(self, port, method, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            connection.request(method, path, body, headers or {})
            answer = connection.getresponse()
            return answer.status, answer.headers, answer.read()
        finally:
            connection.close()

    def _enter(self):
        ticket = hw.ask(self.data, "POST", "/host/ticket")["ticket"]
        address = urlsplit(hw.said(self.data)["address"])
        port = address.port
        status, headers, _ = self._request(port, "GET", f"/host/enter?ticket={quote(ticket)}")
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        if status != 303 or not cookie:
            raise Refused("the program did not let night mode in")
        status, _, page = self._request(port, "GET", "/", headers={"Cookie": cookie})
        key = re.search(rb'name="window-token" content="([^"]+)"', page)
        if status != 200 or not key:
            raise Refused("the run's page is not ready yet")
        self._entry = (port, cookie, key[1].decode("ascii"))

    def _page(self, method: str, path: str, body: dict | None = None):
        for attempt in (1, 2):
            if self._entry is None:
                self._enter()
            port, cookie, key = self._entry
            headers, data = {"Cookie": cookie}, None
            if body is not None:
                headers |= {"Origin": f"http://127.0.0.1:{port}", "X-Window-Token": key,
                            "Content-Type": "application/json"}
                data = json.dumps(body).encode("utf-8")
            try:
                status, answered, text = self._request(port, method, path, data, headers)
            except (OSError, HTTPException):
                self._entry = None
                raise
            if status == 403 and attempt == 1:      # the program was started again
                self._entry = None
                continue
            try:
                value = json.loads(text)
            except ValueError:
                value = {}
            if status != 200:
                raise Refused(value.get("error") or f"the program answered {status}")
            return answered, value

    def look(self) -> dict:
        headers, internet = self._page("GET", "/api/internet")
        run = headers.get("X-Window-Run") or ""
        _, poll = self._page("GET", f"/api/poll?run={quote(run)}&after=2147483647")
        status = poll["status"]
        return {"run": run, "state": status["state"], "words": status["state_words"],
                "running": status["running"], "pc": status["pc"]["on"],
                "internet": internet.get("state") if internet.get("has") else None}

    def start(self, run: str) -> None:
        self._page("POST", "/api/power/start", {"for_run": run})

    def unload(self, run: str) -> None:
        """The page's "stop the model": frees the card in seconds, before the run is saved."""
        self._page("POST", "/api/power/stop-model", {"for_run": run})

    def release(self, run: str) -> None:
        """Take back what unload did, so that the next start loads the model."""
        self._page("POST", "/api/pc", {"on": False, "for_run": run})


# ---- When to start and stop -------------------------------------------------------------

def clock_time(text: str) -> dt.time:
    hour, minute = text.split(":")
    return dt.time(int(hour), int(minute))


def in_night(now: dt.datetime, settings: dict) -> bool:
    start, stop = clock_time(settings["start"]), clock_time(settings["stop"])
    if start <= stop:
        return start <= now.time() < stop
    return now.time() >= start or now.time() < stop


def night_of(now: dt.datetime, settings: dict) -> str:
    """One name for one night, also when it goes over midnight."""
    start = clock_time(settings["start"])
    return (now - dt.timedelta(hours=start.hour, minutes=start.minute)).date().isoformat()


def why_not(seen: dict) -> str:
    """Why this run is not to be started by night mode; "" if it may be."""
    if seen["running"] or seen["state"] == "starting":
        return "a run is already going"
    if seen["state"] == "never_started":
        return "this run has never been started: start it by hand once"
    stopped_normally = seen["state"] == "stopped_by_hand" or (
        seen["state"] == "stopped" and seen["words"] in ("stopped", "stopped at once"))
    if not stopped_normally:
        return f"the run says \"{seen['words']}\": start it by hand"
    if seen["pc"]:
        return "the PC switch is on"
    if seen["internet"] is None:
        return "this run has no internet switch to check"
    if seen["internet"] != "off":
        return "the run's internet switch is not off"
    return ""


class Night:
    """What night mode remembers (`memory`, kept on disk) and what it does on each look."""

    def __init__(self, program, settings: dict, memory: dict, save, any_hour: bool = False):
        self.program, self.settings, self.memory, self.save = program, settings, memory, save
        self.any_hour = any_hour
        self.idle_since = self.last = None
        self.busy = 0
        self.started = self.asked = float("-inf")

    def tick(self, clock: float, now: dt.datetime, game: str, use, off: bool = False) -> str:
        """One look. `clock` counts seconds; `use` is card_use's answer. Returns what it did
        or why it does nothing."""
        settings = self.settings
        if self.last is not None and clock - self.last > 3 * TICK:    # the PC slept
            self.idle_since, self.busy = None, 0
        self.last = clock
        self.busy = self.busy + 1 if use and use[1][1] >= settings["gpu_game"] else 0
        if not game and self.busy >= 2:
            game = f"{use[1][0]} is using the graphics card"
        quiet = not game and use is not None and use[0] < settings["gpu_idle"]
        if not quiet:
            self.idle_since = None
        elif self.idle_since is None:
            self.idle_since = clock
        night = not off and (self.any_hour or in_night(now, settings))

        if self.memory.get("ours"):
            return self._ours(clock, now, game, night, off)
        if self.memory.get("held"):
            self._release()
        if not night:
            return "not night"
        if self.memory.get("blocked") == night_of(now, settings):
            return "not again tonight"
        if game:
            return f"waiting: {game}"
        if use is None:
            return "waiting: the graphics card cannot be read, so nothing is started"
        if self.idle_since is None or clock - self.idle_since < settings["idle_minutes"] * 60:
            return f"waiting for the card to be idle for {settings['idle_minutes']} minutes"
        return self._start(clock, now)

    def _start(self, clock: float, now: dt.datetime) -> str:
        self.program.ensure()
        if self.program.attention():
            return "not started: the program shows a warning"
        seen = self.program.look()
        if why := why_not(seen):
            return f"not started: {why}"
        # Written before the request: whatever happens next, this start is ours to stop.
        self.memory.update(ours=True, run=seen["run"], stopping="")
        self.save()
        self.started = clock
        try:
            self.program.start(seen["run"])
        except Refused as refused:
            self.memory.update(ours=False, blocked=night_of(now, self.settings))
            self.save()
            return f"not started tonight, the program refused: {refused}"
        return "STARTED the run"

    def _ours(self, clock, now, game, night, off) -> str:
        self.program.ensure()
        why = (f"a game ({game})" if game else
               "night mode was turned off" if off else
               "the night is over" if not night else "")
        try:
            seen = self.program.look()
        except (Refused, OSError, HTTPException, KeyError, ValueError):
            if why and clock - self.asked >= STOP_AGAIN:      # a stop must not wait for the page
                self.memory["stopping"], self.asked = why, clock
                self.save()
                self.program.stop_all()
            raise
        same = seen["run"] == self.memory.get("run")
        active = same and (seen["running"] or seen["state"] in ("starting", "ending"))
        stopping = self.memory.get("stopping")
        if not active:
            if not stopping:
                if clock - self.started < START_GRACE:
                    return "starting"
                # Somebody stopped it, changed to another run, or it did not stay up.
                self.memory["blocked"] = night_of(now, self.settings)
            self.memory["ours"] = False
            self.save()
            self._release()
            return ("STOPPED the run" if stopping else
                    "the run is no longer going and night mode did not stop it: "
                    "not again tonight")
        if not stopping:
            if not why:
                return "the run is going"
            self.memory["stopping"] = why
            if game and not seen["pc"]:
                self.memory["held"] = True
                self.save()
                try:
                    self.program.unload(seen["run"])
                except (Refused, OSError, HTTPException):
                    pass                                    # the full stop follows
            self.save()
        elif clock - self.asked < STOP_AGAIN:
            return f"stopping: {stopping}"
        self.asked = clock
        self.program.stop_all()
        return f"stopping: {self.memory['stopping']}"

    def _release(self) -> None:
        if not self.memory.get("held"):
            return
        self.program.ensure()
        seen = self.program.look()
        if seen["run"] != self.memory.get("run"):     # another run is shown: leave it alone
            self.memory["held"] = False
            self.save()
            return
        if seen["running"] or seen["state"] == "starting":
            return
        self.program.release(seen["run"])
        self.memory["held"] = False
        self.save()


# ---- Running it -------------------------------------------------------------------------

def night_folder() -> Path:
    folder = hw.data_folder() / "night"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{path} does not hold settings")
    return value


def read_settings() -> dict:
    settings = DEFAULTS | read_json(hw.data_folder() / "night.json")
    clock_time(settings["start"]), clock_time(settings["stop"])      # fail at once if wrong
    return settings


def log(text: str) -> None:
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {text}"
    print(line)                                      # nowhere when there is no window
    path = night_folder() / "night.log"
    if path.is_file() and path.stat().st_size > 1_000_000:
        path.replace(path.with_suffix(".old"))
    with open(path, "a", encoding="utf-8") as out:
        out.write(line + "\n")


def own_folders() -> list:
    return [ROOT, hw.data_folder()]


def sample(card: Card | None, settings: dict, going: bool = False):
    """(game found by its folder, card use)"""
    running = processes()
    use = card.read() if card else None
    return game_program(running, settings), card_use(use, running, settings, own_folders(), going)


def open_card(say: bool = True) -> Card | None:
    try:
        return Card()
    except OSError as error:
        if say:
            log(f"the graphics card cannot be read: {error}")
        return None


def only_one():
    """A lock that Windows drops when the process ends. None: night mode already runs."""
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    held = kernel.CreateMutexW(None, False, "Local\\PersistenceHarnessNight")
    if ctypes.get_last_error() == 183:               # ERROR_ALREADY_EXISTS
        kernel.CloseHandle(ctypes.c_void_p(held))
        return None
    return held


def watch(any_hour: bool = False, wanted=None, pause=time.sleep, program=None) -> int:
    """Look every few seconds until night mode is turned off (or, in "try", Ctrl+C). The installed
    program calls it too (app/night_mode.py): it says itself whether night mode is `wanted`."""
    held = only_one()
    if held is None:
        print("Night mode is already running. To try it here, run night-off.cmd first.")
        return 1
    try:
        return _watch(any_hour, wanted or (night_folder() / "on").exists, pause,
                      program or Program(hw.data_folder()))
    finally:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(held))


def _watch(any_hour: bool, wanted, pause, program) -> int:
    kept = night_folder() / "memory.json"
    try:
        settings = read_settings()
    except (ValueError, KeyError, AttributeError) as error:
        log(f"night.json is wrong, so nothing is watched: {error}")
        return 1
    if any_hour:
        settings["idle_minutes"] = min(settings["idle_minutes"], 1)
    try:
        memory = read_json(kept)
    except ValueError:
        memory = {}

    def save() -> None:
        kept.with_suffix(".new").write_text(json.dumps(memory), "utf-8")
        kept.with_suffix(".new").replace(kept)

    night = Night(program, settings, memory, save, any_hour)
    card = open_card()
    log("night mode is watching" + (" (trying it: any hour, Ctrl+C ends)" if any_hour else
                                    f" ({settings['start']} to {settings['stop']})"))
    said, ending, off_since = "", False, None
    while True:
        try:
            pause(TICK)
            off = ending or not (any_hour or wanted())
            if not off:
                off_since = None
            else:
                off_since = off_since or time.monotonic()
                if not (memory.get("ours") or memory.get("held")):
                    break
                if time.monotonic() - off_since > OFF_GIVE_UP:
                    log("COULD NOT stop the run. Stop it by hand.")
                    return 1
            card = card or open_card(say=False)
            game, use = sample(card, settings, bool(memory.get("ours")))
            now = night.tick(time.monotonic(), dt.datetime.now(), game, use, off)
            if now != said:
                log(now)
                said = now
        except KeyboardInterrupt:
            if ending:
                log("ended without waiting for the stop")
                return 1
            ending = True
            log("ending: stopping what was started")
        except (Exception, SystemExit) as error:      # one bad look must not end the watch
            now = f"problem: {type(error).__name__}: {error}"
            if now != said:
                log(now)
                said = now
    log("night mode ended")
    return 0


def check() -> int:
    """Show what night mode sees. Starts nothing, not even the program."""
    settings = read_settings()
    card = open_card()
    print("Looking in 30 seconds. To test a game, go back into it now ...")
    time.sleep(20)
    if card:
        card.read()                  # so the next read covers only the last 10 seconds
    time.sleep(10)
    running = processes()
    use = card.read() if card else None
    game = game_program(running, settings)
    used = card_use(use, running, settings, own_folders())
    print(f"Night: {settings['start']} to {settings['stop']}"
          f" ({'it is night now' if in_night(dt.datetime.now(), settings) else 'not now'})")
    print(f"Game found by its folder: {game or 'none'}")
    if used is None:
        print("Graphics card: cannot be read, so night mode would start nothing")
    else:
        total, (name, percent) = used
        print(f"Graphics card used by other programs: {total:.0f} %"
              f" (idle means under {settings['gpu_idle']} %)")
        if name:
            print(f"Busiest: {name} at {percent:.0f} %"
                  f" (a game means {settings['gpu_game']} % or more)")
    program = Program(hw.data_folder())
    if not program.up():
        print("The program is not open, so the run was not looked at.")
        return 0
    try:
        seen = program.look()
        print(f"Run: {seen['words']}. Internet switch: {seen['internet'] or 'none'}.")
        why = why_not(seen) or ("the program shows a warning" if program.attention() else "")
        print(f"Night mode would not start it: {why}" if why else
              "Night mode may start this run when it is night and the card is idle.")
    except (Refused, OSError, HTTPException) as error:
        print(f"The run could not be looked at: {error}")
    return 0


def sign_in_command() -> str:
    python = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    return f'"{python}" -B "{Path(__file__).resolve()}" watch'


def turn_on() -> int:
    import winreg
    program = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not program.is_file():
        print("Run get-python.cmd first.")
        return 1
    settings = read_settings()
    (night_folder() / "on").write_text("", "utf-8")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, sign_in_command())
    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: no window, goes on when this one closes
    subprocess.Popen([str(program), "-B", str(Path(__file__).resolve()), "watch"], cwd=ROOT,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=0x00000008 | 0x00000200)
    print(f"Night mode is ON: {settings['start']} to {settings['stop']}.")
    print("The PC must be on, awake and signed in to your account at that time.")
    print(f"What it does is written in {night_folder() / 'night.log'}")
    return 0


def turn_off() -> int:
    import winreg
    (night_folder() / "on").unlink(missing_ok=True)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_NAME)
    except FileNotFoundError:
        pass
    print("Night mode is OFF.")
    memory = night_folder() / "memory.json"
    if not (read_json(memory).get("ours") or read_json(memory).get("held")):
        return 0
    print("Stopping the run that night mode started. This can take a few minutes ...")
    until = time.monotonic() + OFF_GIVE_UP
    while time.monotonic() < until:
        if (held := only_one()) is not None:
            # Nothing is watching: do the stop here.
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(held))
            return watch()
        time.sleep(5)
        if not (read_json(memory).get("ours") or read_json(memory).get("held")):
            print("Stopped.")
            return 0
    print("NOT stopped yet. Use stop-for-gaming.cmd.")
    return 1


def main(argv: list) -> int:
    commands = {"check": check, "try": lambda: watch(any_hour=True), "watch": watch,
                "on": turn_on, "off": turn_off}
    if len(argv) != 1 or argv[0] not in commands:
        print(__doc__)
        return 2
    if argv == ["watch"] and not (night_folder() / "on").exists():
        memory = read_json(night_folder() / "memory.json")
        if not (memory.get("ours") or memory.get("held")):
            return 0
    return commands[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
