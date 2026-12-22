"""The model's machine's own time zone, the same as the zone the harness shows times in
(Settings.shown_timezone). Its clock, `date`, the logs and the browser all read the
machine's /etc/localtime; without this the image's zone (UTC, from the installer) stood beside
harness lines in the owner's local time.

Set once, when a new life's machine is prepared (scripts/add_harness_account.py, which runs as
root through the harness's own account), before the desktop starts again, so nothing on the
machine runs with the old zone afterwards. A life begun before keeps its machine as it is
(Settings.machine_zone, EARLIER_DEFAULTS)."""
from __future__ import annotations

import re
import sys
import time
from typing import Optional
from zoneinfo import available_timezones

from ..post import posix_zone
from ..text import shown_moment




WINDOWS_ZONES = {
    "Dateline Standard Time": "Etc/GMT+12", "UTC-11": "Etc/GMT+11",
    "Hawaiian Standard Time": "Pacific/Honolulu", "Alaskan Standard Time": "America/Anchorage",
    "Pacific Standard Time": "America/Los_Angeles", "US Mountain Standard Time": "America/Phoenix",
    "Mountain Standard Time": "America/Denver", "Central Standard Time": "America/Chicago",
    "Central America Standard Time": "America/Guatemala",
    "Central Standard Time (Mexico)": "America/Mexico_City",
    "Canada Central Standard Time": "America/Regina",
    "Eastern Standard Time": "America/New_York", "US Eastern Standard Time": "America/Indianapolis",
    "SA Pacific Standard Time": "America/Bogota", "Atlantic Standard Time": "America/Halifax",
    "Newfoundland Standard Time": "America/St_Johns",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Argentina Standard Time": "America/Buenos_Aires", "UTC": "Etc/UTC",
    "GMT Standard Time": "Europe/London", "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin", "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "E. Europe Standard Time": "Europe/Chisinau", "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Kiev", "South Africa Standard Time": "Africa/Johannesburg",
    "Israel Standard Time": "Asia/Jerusalem", "Russian Standard Time": "Europe/Moscow",
    "Turkey Standard Time": "Europe/Istanbul", "Arabian Standard Time": "Asia/Dubai",
    "India Standard Time": "Asia/Calcutta", "SE Asia Standard Time": "Asia/Bangkok",
    "China Standard Time": "Asia/Shanghai", "Singapore Standard Time": "Asia/Singapore",
    "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "W. Australia Standard Time": "Australia/Perth",
    "New Zealand Standard Time": "Pacific/Auckland",
}
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$")


class ZoneUnknown(ValueError):
    """No zone name the machine can be given for the zone times are shown in."""


def windows_zone() -> Optional[str]:
    """The PC's own zone as Windows names it, or None (not Windows, or unreadable)."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as key:
            return str(winreg.QueryValueEx(key, "TimeZoneKeyName")[0]).rstrip("\0") or None
    except OSError:
        return None


def zone_name(shown: str, now: Optional[float] = None,
              pc_zone: Optional[str] = None) -> str:
    """The IANA name the machine is given for `shown` (Settings.shown_timezone): a name as it
    is; "UTC" as Etc/UTC; "local" as the PC's own zone (`pc_zone`, else Windows' own name read
    from the registry, through WINDOWS_ZONES), checked to give the same offsets and the same
    changes of offset through this year as the PC does (post.posix_zone). Raises ZoneUnknown."""
    now = time.time() if now is None else now
    if shown == "UTC":
        return "Etc/UTC"
    if shown != "local":
        if not _NAME.match(shown) or shown not in available_timezones():
            raise ZoneUnknown(f"{shown!r} is not a zone name the machine has")
        return shown
    windows = pc_zone if pc_zone is not None else windows_zone()
    name = WINDOWS_ZONES.get(windows or "")
    if name is None:
        raise ZoneUnknown(f"this PC's zone ({windows or 'not readable'}) has no zone name known to "
                          f"the harness; name one in shown_timezone, such as \"Europe/Berlin\"")
    if posix_zone(name, now) != posix_zone("local", now):
        raise ZoneUnknown(f"{name} (for this PC's {windows}) does not keep the PC's offsets this "
                          f"year ({posix_zone(name, now)} against {posix_zone('local', now)})")
    return name


def offset_text(shown: str, now: Optional[float] = None) -> str:
    """The offset `date +%z` must print on the machine now: "-0600"."""
    moment = shown_moment(time.time() if now is None else now, shown)
    minutes = round(moment.utcoffset().total_seconds() / 60)
    h, m = divmod(abs(minutes), 60)
    return f"{'-' if minutes < 0 else '+'}{h:02d}{m:02d}"


def set_command(name: str) -> str:
    """Run as root on the model's machine (shell.ROOT): /etc/localtime made a link to the zone's
    file and /etc/timezone written with its name (as Debian's own tools leave them), then the
    zone and the offset now said for the check (`check_answer`). Fails, changing nothing, when
    the machine has no such zone file."""
    if not _NAME.match(name):
        raise ZoneUnknown(f"{name!r} is not a zone name")
    f = f"/usr/share/zoneinfo/{name}"
    return (f"/usr/bin/test -f {f} || {{ /bin/echo 'no zone file {f}'; exit 3; }}; "
            f"/bin/ln -sfn {f} /etc/localtime && /bin/echo {name} > /etc/timezone && "
            f"/bin/echo \"@@zone $(/usr/bin/readlink /etc/localtime)\" && "
            f"/bin/echo \"@@offset $(/bin/date +%z)\"")


def check_answer(output: str, name: str, offset: str) -> list[str]:
    """What is wrong with the machine's answer to `set_command` (none: it holds `name` and the
    offset now is `offset`)."""
    wrong = []
    zone = re.search(r"^@@zone (.*)$", output, re.M)
    said = re.search(r"^@@offset (.*)$", output, re.M)
    if zone is None or zone.group(1).strip() != f"/usr/share/zoneinfo/{name}":
        wrong.append(f"/etc/localtime is {zone.group(1).strip() if zone else 'not said'}, "
                     f"not {name}'s file")
    if said is None or said.group(1).strip() != offset:
        wrong.append(f"the machine's offset now is {said.group(1).strip() if said else 'not said'}, "
                     f"not {offset}")
    return wrong
