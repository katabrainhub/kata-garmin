"""Workout detail from original activity files (FIT).

Decoding uses Garmin's official FIT SDK (garmin-fit-sdk). Its license allows
use but not redistribution, so it is never part of this repository: the
installer downloads it beside the CLI (`<cli>.d/`), at a pinned version and
hash.

What a FIT file yields here:
- laps and, for pool swims, lengths;
- per-activity results: normalized power, best average power for standard
  durations, fastest times for standard distances, aerobic decoupling and
  efficiency factor;
- the second-by-second samples, decoded on demand and never stored.
"""

import io
import json
import math
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

FIT_EPOCH = 631065600  # 1989-12-31T00:00:00Z
POWER_DURATIONS = (5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600)
# Readings above this are power-meter spikes, not efforts; they count as dropouts.
MAX_POWER_W = 1600
RUN_DISTANCES = (400, 1000, 1609, 5000, 10000, 21097, 42195)


class SdkMissing(RuntimeError):
    pass


def sdk():
    """Garmin's FIT SDK: on the Python path, in <cli>.d/ beside the executable, or in the data folder."""
    try:
        from garmin_fit_sdk import Decoder, Stream  # noqa: F401
        return sys.modules["garmin_fit_sdk"]
    except ImportError:
        pass
    from . import config
    exe = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
    places = [exe.with_name(exe.name + ".d")] if exe is not None else []
    places.append(config.data_dir() / "fit-sdk")
    for vendor in places:
        if vendor.is_dir() and str(vendor) not in sys.path:
            sys.path.insert(0, str(vendor))
    try:
        import garmin_fit_sdk
        return garmin_fit_sdk
    except ImportError:
        raise SdkMissing("Garmin's FIT SDK is not installed: the owner runs `garmin setup --fit-sdk "
                         "--accept-fit-license` once") from None


def fit_bytes(data: bytes) -> bytes:
    """A FIT file's bytes, from the file itself or the zip the API sends."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            name = next((n for n in zf.namelist() if n.lower().endswith(".fit")), None)
            if name is None:
                raise ValueError("the archive holds no FIT file")
            return zf.read(name)
    return data


def decode(data: bytes) -> dict:
    s = sdk()
    messages, errors = s.Decoder(s.Stream.from_byte_array(bytearray(fit_bytes(data)))).read(
        convert_datetimes_to_dates=False, apply_scale_and_offset=True, expand_components=True,
        merge_heart_rates=True)
    return messages


def epoch(fit_ts) -> float | None:
    return fit_ts + FIT_EPOCH if isinstance(fit_ts, (int, float)) else None


def iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def file_type(messages: dict) -> str | None:
    fid = (messages.get("file_id_mesgs") or [{}])[0]
    return str(fid.get("type")) if fid.get("type") is not None else None


def start_time(messages: dict) -> float | None:
    sessions = messages.get("session_mesgs") or []
    return epoch(sessions[0].get("start_time")) if sessions else None


# --- samples ----------------------------------------------------------------------


def samples(messages: dict) -> list[dict]:
    """Per-record values: t (seconds from the start), hr, speed, power, cadence, altitude, distance."""
    records = messages.get("record_mesgs") or []
    first = next((epoch(r.get("timestamp")) for r in records if r.get("timestamp") is not None), None)
    out = []
    for r in records:
        ts = epoch(r.get("timestamp"))
        if ts is None or first is None:
            continue
        speed = r.get("enhanced_speed", r.get("speed"))
        altitude = r.get("enhanced_altitude", r.get("altitude"))
        out.append({"t": round(ts - first, 1), "hr": r.get("heart_rate"), "speed": speed,
                    "power": r.get("power"), "cadence": r.get("cadence"), "altitude": altitude,
                    "distance": r.get("distance")})
    return out


def per_second(points: list[dict], field: str) -> list[float]:
    """One value per second, carried forward across gaps up to 10 s (smart recording); 0 after longer gaps."""
    timeline = [(int(p["t"]), p[field]) for p in points if p.get(field) is not None]
    if not timeline:
        return []
    out, (last_t, last_v) = [], timeline[0]
    for t, v in timeline[1:]:
        gap = t - last_t
        out.extend([last_v] * min(gap, 10) + [0.0] * max(0, gap - 10))
        last_t, last_v = t, v
    out.append(last_v)
    return out


# --- results ----------------------------------------------------------------------


def best_average(values: list[float], seconds: int) -> float | None:
    """The highest average over any window of `seconds` consecutive seconds."""
    if len(values) < seconds or seconds <= 0:
        return None
    window = sum(values[:seconds])
    best = window
    for i in range(seconds, len(values)):
        window += values[i] - values[i - seconds]
        best = max(best, window)
    return best / seconds


def normalized_power(power: list[float]) -> float | None:
    """30-second rolling average, raised to the 4th power, averaged, 4th root."""
    if len(power) < 30:
        return None
    window = sum(power[:30])
    rolled = [window / 30]
    for i in range(30, len(power)):
        window += power[i] - power[i - 30]
        rolled.append(window / 30)
    return (sum(x ** 4 for x in rolled) / len(rolled)) ** 0.25


def fastest_distance(points: list[dict], meters: float) -> float | None:
    """The shortest time, in seconds, to cover `meters` anywhere in the activity."""
    track = [(p["t"], p["distance"]) for p in points if p.get("distance") is not None]
    if not track or track[-1][1] - track[0][1] < meters:
        return None
    best, j = math.inf, 0
    for i in range(len(track)):
        while j < len(track) and track[j][1] - track[i][1] < meters:
            j += 1
        if j == len(track):
            break
        # Interpolate inside the last step for a fair time.
        (t0, d0), (t1, d1) = track[j - 1], track[j]
        need = track[i][1] + meters
        t_hit = t0 + (t1 - t0) * ((need - d0) / (d1 - d0)) if d1 > d0 else t1
        best = min(best, t_hit - track[i][0])
    return None if best is math.inf else round(best, 1)


def decoupling(points: list[dict], output: str) -> dict | None:
    """Aerobic decoupling: output (speed or power) per heartbeat, first half against second half.

    Positive means heart rate drifted up for the same output. Only for steady
    efforts of at least 20 minutes, after a 5-minute warm-up is dropped."""
    rows = [(p["t"], p[output], p["hr"]) for p in points
            if p.get(output) and p.get("hr") and p["t"] >= 300]
    if len(rows) < 2 or rows[-1][0] - rows[0][0] < 1200:
        return None
    mid = rows[0][0] + (rows[-1][0] - rows[0][0]) / 2
    halves = ([r for r in rows if r[0] < mid], [r for r in rows if r[0] >= mid])
    ratios = []
    for half in halves:
        out_avg = sum(r[1] for r in half) / len(half)
        hr_avg = sum(r[2] for r in half) / len(half)
        ratios.append(out_avg / hr_avg)
    if not ratios[0]:
        return None
    return {"decoupling_pct": round(100 * (ratios[0] - ratios[1]) / ratios[0], 1),
            "efficiency_factor": round(sum(r[1] for r in rows) / sum(r[2] for r in rows), 4)}


def results(messages: dict, sport: str | None) -> dict:
    """Everything computed from the samples, plus the laps and lengths."""
    points = samples(messages)
    for p in points:
        if p.get("power") is not None and p["power"] > MAX_POWER_W:
            p["power"] = None
    power = per_second(points, "power")
    has_power = any(power)
    out = {"records": len(points), "has_power": int(has_power),
           "has_hr": int(any(p.get("hr") for p in points)), "curves": []}
    if has_power:
        out["norm_power_w"] = round(normalized_power(power) or 0, 1) or None
        for s in POWER_DURATIONS:
            value = best_average(power, s)
            if value:
                out["curves"].append(("power", s, round(value, 1)))
    if sport == "run":
        for meters in RUN_DISTANCES:
            seconds = fastest_distance(points, meters)
            if seconds:
                out["curves"].append(("run_time", meters, seconds))
    steady = decoupling(points, "power" if has_power and sport == "bike" else "speed")
    if steady:
        out.update(steady)
    out["laps"] = laps(messages)
    out["lengths"] = lengths(messages)
    return out


def laps(messages: dict) -> list[dict]:
    out = []
    for i, lap in enumerate(messages.get("lap_mesgs") or []):
        out.append({
            "idx": i,
            "start_gmt": iso(epoch(lap.get("start_time"))),
            "duration_s": lap.get("total_timer_time"),
            "elapsed_s": lap.get("total_elapsed_time"),
            "distance_m": lap.get("total_distance"),
            "avg_hr": lap.get("avg_heart_rate"),
            "max_hr": lap.get("max_heart_rate"),
            "avg_speed_mps": lap.get("enhanced_avg_speed", lap.get("avg_speed")),
            "avg_power_w": lap.get("avg_power"),
            "norm_power_w": lap.get("normalized_power"),
            "avg_cadence": lap.get("avg_cadence"),
            "ascent_m": lap.get("total_ascent"),
            "intensity": str(lap["intensity"]) if lap.get("intensity") is not None else None,
            "lengths": lap.get("num_active_lengths"),
            "swim_stroke": str(lap["swim_stroke"]) if lap.get("swim_stroke") is not None else None,
        })
    return out


def lengths(messages: dict) -> list[dict]:
    out = []
    for i, length in enumerate(messages.get("length_mesgs") or []):
        out.append({
            "idx": i,
            "start_gmt": iso(epoch(length.get("start_time"))),
            "duration_s": length.get("total_timer_time"),
            "strokes": length.get("total_strokes"),
            "swim_stroke": str(length["swim_stroke"]) if length.get("swim_stroke") is not None else None,
            "kind": str(length["length_type"]) if length.get("length_type") is not None else None,
        })
    return out


def to_json(value) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)
