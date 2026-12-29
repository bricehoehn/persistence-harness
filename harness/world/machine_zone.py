"""The model's machine's own time zone, the same as the zone the harness shows times in
(Settings.shown_timezone). Its clock, `date`, the logs and the browser all read the
machine's /etc/localtime; without this the image's zone (UTC, from the installer) stood beside
harness lines in the owner's local time.

Set once: when the application builds its machine (`zone_to_build`, app/setup_work.py), or when a
new life's machine is prepared (scripts/add_harness_account.py, which runs as root through the
harness's own account), before the desktop starts again, so nothing on the machine runs with the
old zone afterwards. A life begun before keeps its machine as it is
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
    "Afghanistan Standard Time": "Asia/Kabul",
    "Alaskan Standard Time": "America/Anchorage",
    "Aleutian Standard Time": "America/Adak",
    "Altai Standard Time": "Asia/Barnaul",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai",
    "Arabic Standard Time": "Asia/Baghdad",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "Astrakhan Standard Time": "Europe/Astrakhan",
    "Atlantic Standard Time": "America/Halifax",
    "AUS Central Standard Time": "Australia/Darwin",
    "Aus Central W. Standard Time": "Australia/Eucla",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "Azerbaijan Standard Time": "Asia/Baku",
    "Azores Standard Time": "Atlantic/Azores",
    "Bahia Standard Time": "America/Bahia",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Belarus Standard Time": "Europe/Minsk",
    "Bougainville Standard Time": "Pacific/Bougainville",
    "Canada Central Standard Time": "America/Regina",
    "Cape Verde Standard Time": "Atlantic/Cape_Verde",
    "Caucasus Standard Time": "Asia/Yerevan",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "Central America Standard Time": "America/Guatemala",
    "Central Asia Standard Time": "Asia/Almaty",
    "Central Brazilian Standard Time": "America/Cuiaba",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "Central Pacific Standard Time": "Pacific/Guadalcanal",
    "Central Standard Time": "America/Chicago",
    "Central Standard Time (Mexico)": "America/Mexico_City",
    "Chatham Islands Standard Time": "Pacific/Chatham",
    "China Standard Time": "Asia/Shanghai",
    "Cuba Standard Time": "America/Havana",
    "Dateline Standard Time": "Etc/GMT+12",
    "E. Africa Standard Time": "Africa/Nairobi",
    "E. Australia Standard Time": "Australia/Brisbane",
    "E. Europe Standard Time": "Europe/Chisinau",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Easter Island Standard Time": "Pacific/Easter",
    "Eastern Standard Time": "America/New_York",
    "Eastern Standard Time (Mexico)": "America/Cancun",
    "Egypt Standard Time": "Africa/Cairo",
    "Ekaterinburg Standard Time": "Asia/Yekaterinburg",
    "Fiji Standard Time": "Pacific/Fiji",
    "FLE Standard Time": "Europe/Kyiv",
    "Georgian Standard Time": "Asia/Tbilisi",
    "GMT Standard Time": "Europe/London",
    "Greenland Standard Time": "America/Nuuk",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "GTB Standard Time": "Europe/Bucharest",
    "Haiti Standard Time": "America/Port-au-Prince",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "India Standard Time": "Asia/Kolkata",
    "Iran Standard Time": "Asia/Tehran",
    "Israel Standard Time": "Asia/Jerusalem",
    "Jordan Standard Time": "Asia/Amman",
    "Kaliningrad Standard Time": "Europe/Kaliningrad",
    "Korea Standard Time": "Asia/Seoul",
    "Libya Standard Time": "Africa/Tripoli",
    "Line Islands Standard Time": "Pacific/Kiritimati",
    "Lord Howe Standard Time": "Australia/Lord_Howe",
    "Magadan Standard Time": "Asia/Magadan",
    "Magallanes Standard Time": "America/Punta_Arenas",
    "Marquesas Standard Time": "Pacific/Marquesas",
    "Mauritius Standard Time": "Indian/Mauritius",
    "Middle East Standard Time": "Asia/Beirut",
    "Montevideo Standard Time": "America/Montevideo",
    "Morocco Standard Time": "Africa/Casablanca",
    "Mountain Standard Time": "America/Denver",
    "Mountain Standard Time (Mexico)": "America/Chihuahua",
    "Myanmar Standard Time": "Asia/Yangon",
    "N. Central Asia Standard Time": "Asia/Novosibirsk",
    "Namibia Standard Time": "Africa/Windhoek",
    "Nepal Standard Time": "Asia/Kathmandu",
    "New Zealand Standard Time": "Pacific/Auckland",
    "Newfoundland Standard Time": "America/St_Johns",
    "Norfolk Standard Time": "Pacific/Norfolk",
    "North Asia East Standard Time": "Asia/Irkutsk",
    "North Asia Standard Time": "Asia/Krasnoyarsk",
    "North Korea Standard Time": "Asia/Pyongyang",
    "Omsk Standard Time": "Asia/Omsk",
    "Pacific SA Standard Time": "America/Santiago",
    "Pacific Standard Time": "America/Los_Angeles",
    "Pacific Standard Time (Mexico)": "America/Tijuana",
    "Pakistan Standard Time": "Asia/Karachi",
    "Paraguay Standard Time": "America/Asuncion",
    "Qyzylorda Standard Time": "Asia/Qyzylorda",
    "Romance Standard Time": "Europe/Paris",
    "Russia Time Zone 10": "Asia/Srednekolymsk",
    "Russia Time Zone 11": "Asia/Kamchatka",
    "Russia Time Zone 3": "Europe/Samara",
    "Russian Standard Time": "Europe/Moscow",
    "SA Eastern Standard Time": "America/Cayenne",
    "SA Pacific Standard Time": "America/Bogota",
    "SA Western Standard Time": "America/La_Paz",
    "Saint Pierre Standard Time": "America/Miquelon",
    "Sakhalin Standard Time": "Asia/Sakhalin",
    "Samoa Standard Time": "Pacific/Apia",
    "Sao Tome Standard Time": "Africa/Sao_Tome",
    "Saratov Standard Time": "Europe/Saratov",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Singapore Standard Time": "Asia/Singapore",
    "South Africa Standard Time": "Africa/Johannesburg",
    "South Sudan Standard Time": "Africa/Juba",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Sudan Standard Time": "Africa/Khartoum",
    "Syria Standard Time": "Asia/Damascus",
    "Taipei Standard Time": "Asia/Taipei",
    "Tasmania Standard Time": "Australia/Hobart",
    "Tocantins Standard Time": "America/Araguaina",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Tomsk Standard Time": "Asia/Tomsk",
    "Tonga Standard Time": "Pacific/Tongatapu",
    "Transbaikal Standard Time": "Asia/Chita",
    "Turkey Standard Time": "Europe/Istanbul",
    "Turks And Caicos Standard Time": "America/Grand_Turk",
    "Ulaanbaatar Standard Time": "Asia/Ulaanbaatar",
    "US Eastern Standard Time": "America/Indiana/Indianapolis",
    "US Mountain Standard Time": "America/Phoenix",
    "UTC": "Etc/UTC",
    "UTC+12": "Etc/GMT-12",
    "UTC+13": "Etc/GMT-13",
    "UTC-02": "Etc/GMT+2",
    "UTC-08": "Etc/GMT+8",
    "UTC-09": "Etc/GMT+9",
    "UTC-11": "Etc/GMT+11",
    "Venezuela Standard Time": "America/Caracas",
    "Vladivostok Standard Time": "Asia/Vladivostok",
    "Volgograd Standard Time": "Europe/Volgograd",
    "W. Australia Standard Time": "Australia/Perth",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "W. Europe Standard Time": "Europe/Berlin",
    "W. Mongolia Standard Time": "Asia/Hovd",
    "West Asia Standard Time": "Asia/Tashkent",
    "West Bank Standard Time": "Asia/Hebron",
    "West Pacific Standard Time": "Pacific/Port_Moresby",
    "Yakutsk Standard Time": "Asia/Yakutsk",
    "Yukon Standard Time": "America/Whitehorse",
}
ETC_HOURS = range(-12, 15)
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
    if sys.platform == "darwin" and pc_zone is None:
        from pathlib import Path
        zone = str(Path("/etc/localtime").resolve()).partition("/zoneinfo/")[2]
        if zone in available_timezones():
            name = zone
    if name is None:
        raise ZoneUnknown(f"this PC's zone ({windows or 'not readable'}) has no zone name known to "
                          f"the harness; name one in shown_timezone, such as \"Europe/Berlin\"")
    if posix_zone(name, now) != posix_zone("local", now):
        raise ZoneUnknown(f"{name} (for this PC's {windows}) does not keep the PC's offsets this "
                          f"year ({posix_zone(name, now)} against {posix_zone('local', now)})")
    return name


def zone_to_build(now: float | None = None, pc_zone: str | None = None) -> tuple[str, str]:
    """The zone a new machine is built with, and what the user is to know of it (nothing when it
    is the PC's own): never a guess. Else the PC's offset of now, where Linux has a zone of that
    offset (whole hours), or UTC."""
    now = time.time() if now is None else now
    try:
        return zone_name("local", now, pc_zone), ""
    except ZoneUnknown:
        minutes = round(shown_moment(now, "local").utcoffset().total_seconds() / 60)
    hours, rest = divmod(minutes, 60)
    known = "The machine's system has no match for this PC's time zone, so its clock "
    if rest or hours not in ETC_HOURS:
        return "Etc/UTC", known + "shows UTC, not this PC's time."
    known += (
        f"always shows UTC{hours:+d}, as this PC does now. If this PC changes between summer and"
        " winter time, the two are then an hour apart."
    )

    return (f"Etc/GMT{-hours:+d}" if hours else "Etc/UTC"), known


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
