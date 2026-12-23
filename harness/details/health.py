"""Health history for Details: the summary, bounded chart series and the newest readings."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

from .. import health as H

MIB_IN_GB = 1024 * 1024 / 1e9
INTERVALS_SHOWN = 100
SHORTEST_INTERVAL = 60.0


INTERVALS = 2.5
SERIES = (
    "tokens_per_second",
    "seconds_per_reply",
    "server_private_mib",
    "server_working_set_mib",
    "ram_available_mib",
    "gpu_used_mib",
    "qemu_private_mib",
    "db_mib",
    "logs_mib",
)

READINGS = {
    "ram_available": ("ram_available_mib", "GB", "system RAM available on the whole PC"),
    "gpu_memory_used": ("gpu_used_mib", "GB", "dedicated memory in use on the graphics cards"),
    "model_speed": ("tokens_per_second", "tokens/s", "median of the replies in the sample"),
    "harness_uptime": ("harness_uptime_s", "s", "since the harness started"),
    "server_uptime": ("server_uptime_s", "s", "since the model server started"),
    "gpu_power": ("gpu_power_w", "W", "power drawn by the graphics cards together"),
    "gpu_temperature": ("gpu_temperature_c", "°C", "temperature of the hottest graphics card"),
}
FIELDS = tuple(dict.fromkeys((*H.SUMMARY_FIELDS, *SERIES, *(r[0] for r in READINGS.values()))))


def thin(points: list[Any], limit: int) -> list[Any]:
    """At most `limit` points: the first, the latest, and each stretch's lowest and highest."""
    if len(points) <= limit:
        return points
    inner = points[1:-1]
    stretches = (limit - 2) // 2
    if not stretches:
        return [points[0], points[-1]][:limit]
    kept = [points[0]]
    for n in range(stretches):
        part = inner[n * len(inner) // stretches : (n + 1) * len(inner) // stretches]
        values = [point[1] for point in part]
        ends = {values.index(min(values)), values.index(max(values))}
        kept += [part[i] for i in sorted(ends)]
    return [*kept, points[-1]]


def _long_intervals(lines: list[dict], every: float) -> list[dict[str, Any]]:
    """Stretches with no usable sample, whatever the cause. `restarted`: whether the samples at
    both ends are of different runs of the harness, by their recorded uptime."""
    out = []
    for before, after in pairwise(lines):
        if after["ts"] - before["ts"] <= every * INTERVALS:
            continue
        starts = H.run_start(before), H.run_start(after)
        restarted = None if None in starts else abs(starts[1] - starts[0]) >= H.RUN_START_WITHIN
        out.append({"from": before["ts"], "to": after["ts"], "restarted": restarted})
    return out


def _readings(lines: list[dict], now: float, every: float) -> dict[str, dict[str, Any]]:
    out = {}
    for name, (field, unit, covers) in READINGS.items():
        found = next((x for x in reversed(lines) if H.is_number(x.get(field))), None)
        reading = {"unit": unit, "covers": covers, "value": None, "ts": None}
        if found is None:
            reading["state"] = "not recorded"
        else:
            value = found[field]
            reading["value"] = round(value * MIB_IN_GB, 2) if unit == "GB" else value
            reading["ts"] = found["ts"]
            current = 0 <= now - found["ts"] <= every * INTERVALS
            reading["state"] = "current" if current else "earlier"
        out[name] = reading
    return out


def report(path: Path, *, now: float, every: float, points: int = 400, zone: str = "UTC",
           own: bool = False) -> dict:
    """The whole recorded history once: `summary` covers every line, `series` at most `points`
    of each number. `every`: the run's sampling interval in seconds."""
    lines, faults = H.read_history(path, FIELDS)
    every = max(every, SHORTEST_INTERVAL)

    samples = [H.window_sample(x) for x in lines]
    series, thinned = {}, False
    for key in SERIES:
        full = [(x["ts"], x[key]) for x in samples if H.is_number(x.get(key))]
        thinned |= len(full) > points
        series[key] = [list(point) for point in thin(full, points)]
    longest = sorted(_long_intervals(lines, every), key=lambda g: g["from"] - g["to"])
    return {
        "summary": H.summary(lines, zone, own),
        "series": series,
        "words": {k: H.WORDS[k] for k in SERIES},
        "readings": _readings(samples, now, every),
        "long_intervals": longest[:INTERVALS_SHOWN],
        "coverage": {
            "samples": len(lines),
            **faults,
            "first_ts": lines[0]["ts"] if lines else None,
            "last_ts": lines[-1]["ts"] if lines else None,
            "long_intervals": len(longest),

            "marked_gaps": sum(bool(x.get("sample_gap")) for x in lines),
            "thinned": thinned,

            "log_rotated": path.with_name(path.name + ".1").exists(),
        },
    }
