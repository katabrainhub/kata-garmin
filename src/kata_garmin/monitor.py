"""All-day monitoring: heart rate, stress, Body Battery and respiration
through each day, and each night's sleep stages and HRV readings.

The export's original files hold, beside the activities, what the watch
records all day (FIT monitoring files) and each night (sleep and HRV files).
They are decoded with Garmin's FIT SDK, like workout detail. The API adds
heart rate and HRV readings for the days after the export; stress,
respiration and sleep stages come only from exports.

- A day goes on a 5-minute grid from local midnight, in `intraday`: 288 slots
  per measure, null where the watch recorded nothing.
- A night's sleep stages (segments) and HRV readings go in `night`, dated like
  `sleep` and `hrv`: the day the night ends.

What the files hold beyond FIT's published profile: Body Battery is field 3
of the stress messages (it matches the API's readings), sleep and HRV files
are file types 49 and 68, and each sleep-level message names the stage of
the minutes up to it (so they add up to the night's summary). Steps through
the day are left out: the monitoring counters did not add up to the daily
totals under any reading tried.
"""

import json
from array import array
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import detail, fit, store

GRID_S = 300
SLOTS = 86400 // GRID_S
SERIES = ("hr", "stress", "body_battery", "respiration")  # averaged per slot
DECIMALS = {"respiration": 1}
SLEEP_FILE, HRV_FILE = "49", "68"
BODY_BATTERY_FIELD = 3
SLEEP_EVENT = "74"


class Clock:
    """UTC epoch seconds to local time: by a file's own offset when it has one, else by the time zone."""

    def __init__(self, tz: str | None):
        self.zone = ZoneInfo(tz) if tz else None  # None: the system's

    def local(self, ts: float, offset: float | None = None) -> datetime:
        if offset is not None:
            return datetime.fromtimestamp(ts + offset, timezone.utc).replace(tzinfo=None)
        return datetime.fromtimestamp(ts, self.zone).replace(tzinfo=None)


def _slot(t: datetime) -> int:
    return (t.hour * 3600 + t.minute * 60 + t.second) // GRID_S


def _minute(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M")


class Day:
    """A day's readings as they arrive: sums and counts per slot."""

    __slots__ = ("sums", "counts")

    def __init__(self):
        self.sums = {s: array("d", bytes(8 * SLOTS)) for s in SERIES}
        self.counts = {s: array("H", bytes(2 * SLOTS)) for s in SERIES}

    def add(self, series: str, t: datetime, value) -> None:
        i = _slot(t)
        self.sums[series][i] += value
        self.counts[series][i] += 1

    def grid(self, series: str) -> list | None:
        sums, counts = self.sums[series], self.counts[series]
        if not any(counts):
            return None
        places = DECIMALS.get(series)
        return [None if not counts[i] else round(sums[i] / counts[i], places) if places else round(sums[i] / counts[i])
                for i in range(SLOTS)]


def _offset(messages: dict) -> float | None:
    for name in ("monitoring_info_mesgs", "timestamp_correlation_mesgs"):
        row = (messages.get(name) or [{}])[0]
        if isinstance(row.get("local_timestamp"), (int, float)) and isinstance(row.get("timestamp"), (int, float)):
            return row["local_timestamp"] - row["timestamp"]
    return None


def _monitoring(messages: dict, days: dict, clock: Clock) -> None:
    offset = _offset(messages)

    def day_of(ts):
        t = clock.local(ts, offset)
        return days.setdefault(t.date().isoformat(), Day()), t

    full = None
    for row in messages.get("monitoring_mesgs") or []:
        # Most readings carry only the low 16 bits of their time, counted from
        # the last full timestamp before them.
        if isinstance(row.get("timestamp"), (int, float)):
            full = row["timestamp"]
            ts = full
        elif isinstance(row.get("timestamp_16"), int) and full is not None:
            ts = full + ((row["timestamp_16"] - (full & 0xFFFF)) & 0xFFFF)
        else:
            continue
        epoch = ts + fit.FIT_EPOCH
        day, t = day_of(epoch)
        hr = row.get("heart_rate")
        if isinstance(hr, (int, float)) and hr > 0:
            day.add("hr", t, hr)
    for row in messages.get("stress_level_mesgs") or []:
        ts = row.get("stress_level_time")
        if not isinstance(ts, (int, float)):
            continue
        day, t = day_of(ts + fit.FIT_EPOCH)
        stress, battery = row.get("stress_level_value"), row.get(BODY_BATTERY_FIELD)
        if isinstance(stress, (int, float)) and 0 <= stress <= 100:  # negative: no reading (moving, off wrist)
            day.add("stress", t, stress)
        if isinstance(battery, (int, float)) and 0 <= battery <= 100:
            day.add("body_battery", t, battery)
    for row in messages.get("respiration_rate_mesgs") or []:
        ts, rate = row.get("timestamp"), row.get("respiration_rate")
        if isinstance(ts, (int, float)) and isinstance(rate, (int, float)) and rate > 0:
            day, t = day_of(ts + fit.FIT_EPOCH)
            day.add("respiration", t, rate)


def stages(messages: dict, clock: Clock) -> tuple[str, list] | None:
    """A sleep file's stages as segments, and the day the sleep ends."""
    levels = [(r["timestamp"], str(r.get("sleep_level"))) for r in messages.get("sleep_level_mesgs") or []
              if isinstance(r.get("timestamp"), (int, float))]
    if not levels:
        return None
    levels.sort()
    starts = [e["timestamp"] for e in messages.get("event_mesgs") or []
              if str(e.get("event")) == SLEEP_EVENT and str(e.get("event_type")) == "start"
              and isinstance(e.get("timestamp"), (int, float))]
    # Each message names the stage of the minutes up to it: the first covers
    # the time since sleep started.
    begins = [min(starts) if starts and min(starts) < levels[0][0] else None] + [ts for ts, _ in levels[:-1]]
    segments = [[_minute(clock.local(a + fit.FIT_EPOCH)), _minute(clock.local(b + fit.FIT_EPOCH)), level]
                for a, (b, level) in zip(begins, levels) if a is not None and b > a]
    if not segments:
        return None
    return clock.local(levels[-1][0] + fit.FIT_EPOCH).date().isoformat(), segments


def hrv_readings(messages: dict, clock: Clock) -> tuple[str, list] | None:
    """An HRV file's readings, and the day the night ends."""
    offset = _offset(messages)
    rows = sorted((r["timestamp"], r["value"]) for r in messages.get("hrv_value_mesgs") or []
                  if isinstance(r.get("timestamp"), (int, float)) and isinstance(r.get("value"), (int, float)))
    if not rows:
        return None
    readings = [[_minute(clock.local(ts + fit.FIT_EPOCH, offset)), round(v)] for ts, v in rows]
    return readings[-1][0][:10], readings


# --- writing ----------------------------------------------------------------------


def _write(conn, table: str, rows: list[dict]) -> int:
    """Upserts export rows. Where an API row is there already, only its empty columns are filled."""
    if not rows:
        return 0
    cols = list(rows[0])
    sets = ", ".join(
        f"{c} = CASE WHEN {table}.source = 'api' THEN COALESCE({table}.{c}, excluded.{c}) ELSE excluded.{c} END"
        for c in cols if c not in ("date", "source", "fetched_at"))
    conn.executemany(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
        f"ON CONFLICT (date) DO UPDATE SET {sets}, fetched_at = excluded.fetched_at",
        [[r[c] for c in cols] for r in rows])
    return len(rows)


def _dump(value) -> str | None:
    return json.dumps(value, separators=(",", ":")) if value is not None else None


def import_monitoring(conn, export, tz: str | None) -> dict:
    """Every day and night the export's original files cover."""
    clock = Clock(tz)
    days: dict[str, Day] = {}
    nights: dict[str, dict] = {}
    counts = {"files": 0, "monitoring_files": 0, "sleep_files": 0, "hrv_files": 0, "errors": 0}
    for _, zf in detail._uploaded_zips(export):
        for member in zf.namelist():
            if not member.lower().endswith(".fit"):
                continue
            counts["files"] += 1
            try:
                messages = fit.decode(zf.read(member))
            except fit.SdkMissing:
                raise
            except Exception:
                counts["errors"] += 1
                continue
            kind = fit.file_type(messages)
            if kind == "monitoring_b":
                counts["monitoring_files"] += 1
                _monitoring(messages, days, clock)
            elif kind == SLEEP_FILE:
                counts["sleep_files"] += 1
                found = stages(messages, clock)
                if found:
                    night = nights.setdefault(found[0], {})
                    night["stages"] = sorted({s[0]: s for s in night.get("stages", []) + found[1]}.values())
            elif kind == HRV_FILE:
                counts["hrv_files"] += 1
                found = hrv_readings(messages, clock)
                if found:
                    night = nights.setdefault(found[0], {})
                    night["hrv_readings"] = sorted({r[0]: r for r in night.get("hrv_readings", []) + found[1]}.values())
    fetched = store.utcnow()
    day_rows = []
    for d, day in sorted(days.items()):
        row = {"date": d, **{s: _dump(day.grid(s)) for s in SERIES}, "source": "export", "fetched_at": fetched}
        if any(row[s] for s in SERIES):
            day_rows.append(row)
    night_rows = [{"date": d, "stages": _dump(n.get("stages")), "hrv_readings": _dump(n.get("hrv_readings")),
                   "source": "export", "fetched_at": fetched} for d, n in sorted(nights.items())]
    counts["days"] = _write(conn, "intraday", day_rows)
    counts["nights"] = _write(conn, "night", night_rows)
    counts["hrv_computed"] = backfill_hrv(conn)
    # The API resumes where the export ends; the last day may be partial.
    for table, rows in (("intraday", day_rows), ("night", night_rows)):
        if rows:
            through = (date.fromisoformat(rows[-1]["date"]) - timedelta(days=1)).isoformat()
            current = store.sync_get(conn, table).get("synced_through")
            if not current or through > current:
                store.sync_set(conn, table, synced_through=through)
            counts[f"{table}_from"], counts[f"{table}_to"] = rows[0]["date"], rows[-1]["date"]
    conn.commit()
    return counts


# --- from the API -----------------------------------------------------------------


def _stamp(text: str) -> datetime | None:
    try:
        return datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return None


def heart_rate_row(payload: dict, fetched: str) -> dict | None:
    """The API's day of heart rate (every 2 minutes, in GMT milliseconds) on the grid."""
    day = payload.get("calendarDate")
    gmt, local = _stamp(payload.get("startTimestampGMT")), _stamp(payload.get("startTimestampLocal"))
    if not day or gmt is None or local is None:
        return None
    offset = (local - gmt).total_seconds()
    grid = Day()
    for point in payload.get("heartRateValues") or []:
        if isinstance(point, list) and len(point) >= 2 and isinstance(point[1], (int, float)) and point[1] > 0:
            t = datetime.fromtimestamp(point[0] / 1000 + offset, timezone.utc).replace(tzinfo=None)
            if t.date().isoformat() == day:
                grid.add("hr", t, point[1])
    hr = grid.grid("hr")
    return {"date": day, "hr": _dump(hr), "source": "api", "fetched_at": fetched} if hr else None


def hrv_row(payload: dict, day: str, fetched: str) -> dict | None:
    readings = [[r["readingTimeLocal"][:16], r["hrvValue"]] for r in payload.get("hrvReadings") or []
                if isinstance(r, dict) and r.get("readingTimeLocal") and isinstance(r.get("hrvValue"), (int, float))]
    if not readings:
        return None
    return {"date": day, "hrv_readings": _dump(sorted(readings)), "source": "api", "fetched_at": fetched}


# --- reading ----------------------------------------------------------------------


def _clock(i: int, every: int) -> str:
    minutes = i * every
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _bb_from_reports(conn, day: str) -> list | None:
    """Body Battery on the grid from the API's daily reports, for days the export does not cover.

    The reports come every 15 minutes: the slots between two readings up to
    20 minutes apart are filled in a straight line; longer gaps stay gaps."""
    row = conn.execute("SELECT samples FROM body_battery WHERE date = ?", (day,)).fetchone()
    if not row or not row[0]:
        return None
    grid = Day()
    for ts, level in json.loads(row[0]):
        t = _stamp(ts)
        if t is not None and t.date().isoformat() == day and level is not None:
            grid.add("body_battery", t, level)
    values = grid.grid("body_battery")
    if values is None:
        return None
    known = [i for i, v in enumerate(values) if v is not None]
    for a, b in zip(known, known[1:]):
        if 1 < b - a <= 4:
            for i in range(a + 1, b):
                values[i] = round(values[a] + (values[b] - values[a]) * (i - a) / (b - a))
    return values


STRESS_BANDS = (("rest", 0, 25), ("low", 26, 50), ("medium", 51, 75), ("high", 76, 100))

# The lowest tenth of a night's readings is left out of its average: with it
# out, the average matches Garmin's own (median difference 0 ms over 431
# nights, 93% within 4 ms); with it in, it runs 2 ms low.
HRV_LOW_TRIM = 0.1


def hrv_summary(values: list[float]) -> tuple[int, int]:
    """A night's HRV from its 5-minute readings: the average without the lowest tenth, and the highest reading."""
    ordered = sorted(values)
    kept = ordered[int(len(ordered) * HRV_LOW_TRIM):]
    return round(sum(kept) / len(kept)), round(ordered[-1])


def backfill_hrv(conn) -> int:
    """Nightly HRV for the nights Garmin's summaries miss, from their readings (source 'computed').

    Garmin's own rows are never replaced; an export or API row arriving later
    replaces a computed one. The weekly average covers the 7 nights ending at
    each date, Garmin's and computed alike."""
    rows = conn.execute("SELECT n.date, n.hrv_readings FROM night n LEFT JOIN hrv h USING (date) "
                        "WHERE n.hrv_readings IS NOT NULL AND (h.date IS NULL OR h.source = 'computed')").fetchall()
    computed = {}
    for day, readings in rows:
        values = [v for _, v in json.loads(readings) if isinstance(v, (int, float))]
        if values:
            computed[day] = hrv_summary(values)
    if not computed:
        return 0
    nightly = dict(conn.execute("SELECT date, last_night_avg FROM hrv "
                                "WHERE last_night_avg IS NOT NULL AND source <> 'computed'").fetchall())
    nightly.update({d: v[0] for d, v in computed.items()})
    fetched = store.utcnow()
    raw = json.dumps({"computed_from": "night.hrv_readings", "method": "mean without the lowest tenth"})
    out = []
    for day, (avg, high) in computed.items():
        first = date.fromisoformat(day)
        week = [nightly[k] for k in ((first - timedelta(days=i)).isoformat() for i in range(7)) if k in nightly]
        out.append((day, avg, high, round(sum(week) / len(week)), fetched, raw))
    conn.executemany(
        "INSERT INTO hrv (date, last_night_avg, last_night_high, weekly_avg, source, fetched_at, raw) "
        "VALUES (?, ?, ?, ?, 'computed', ?, ?) ON CONFLICT (date) DO UPDATE SET "
        "last_night_avg = excluded.last_night_avg, last_night_high = excluded.last_night_high, "
        "weekly_avg = excluded.weekly_avg, fetched_at = excluded.fetched_at, raw = excluded.raw "
        "WHERE hrv.source = 'computed'", out)
    return len(out)


def day(conn, d: date, every: int = 15) -> dict:
    """A day through the hours: averages per `every` minutes, and the day's summary."""
    if every % 5 or not 5 <= every <= 240:
        raise ValueError("--every must be a multiple of 5 minutes, from 5 to 240")
    key = d.isoformat()
    row = conn.execute("SELECT * FROM intraday WHERE date = ?", (key,)).fetchone()
    grids = {s: json.loads(row[s]) if row and row[s] else None for s in SERIES}
    if grids["body_battery"] is None:
        grids["body_battery"] = _bb_from_reports(conn, key)
    per = every // 5
    rows = []
    for i in range(SLOTS // per):
        part = slice(i * per, (i + 1) * per)
        out = {"time": _clock(i, every)}
        for s in SERIES:
            if grids[s]:
                v = _mean(grids[s][part])
                out[s] = None if v is None else round(v, DECIMALS[s]) if s in DECIMALS else round(v)
        rows.append(out)
    summary = {}
    if grids["hr"]:
        hr = [v for v in grids["hr"] if v is not None]
        summary["hr"] = {"min_5min": min(hr), "avg": round(sum(hr) / len(hr)), "max_5min": max(hr),
                         "coverage_pct": round(100 * len(hr) / SLOTS)}
    if grids["stress"]:
        stress = [v for v in grids["stress"] if v is not None]
        summary["stress"] = {"avg": round(sum(stress) / len(stress)),
                             **{f"{name}_min": 5 * sum(1 for v in stress if lo <= v <= hi)
                                for name, lo, hi in STRESS_BANDS}}
    if grids["body_battery"]:
        bb = [v for v in grids["body_battery"] if v is not None]
        summary["body_battery"] = {"high": max(bb), "low": min(bb), "first": bb[0], "last": bb[-1]}
    if grids["respiration"]:
        summary["respiration"] = {"avg": round(_mean(grids["respiration"]), 1)}
    sleep = conn.execute("SELECT start_gmt, end_gmt, sleep_s, score FROM sleep WHERE date = ?", (key,)).fetchone()
    return {"date": key, "every_min": every, "source": row["source"] if row else None,
            "summary": summary, "last_night": dict(sleep) if sleep else None,
            "rows": rows if any(len(r) > 1 for r in rows) else []}


def night(conn, d: date) -> dict:
    """A night: the sleep summary, its stages as segments with minutes per stage, and its HRV readings."""
    key = d.isoformat()
    row = conn.execute("SELECT * FROM night WHERE date = ?", (key,)).fetchone()
    sleep = conn.execute("SELECT start_gmt, end_gmt, sleep_s, deep_s, light_s, rem_s, awake_s, score, "
                         "avg_respiration, avg_hr, avg_sleep_stress FROM sleep WHERE date = ?", (key,)).fetchone()
    hrv = conn.execute("SELECT last_night_avg, last_night_high, baseline_low, baseline_high, status "
                       "FROM hrv WHERE date = ?", (key,)).fetchone()
    out = {"date": key, "sleep": dict(sleep) if sleep else None, "hrv": dict(hrv) if hrv else None}
    segments = json.loads(row["stages"]) if row and row["stages"] else []
    if segments:
        minutes: dict[str, float] = {}
        for start, end, level in segments:
            span = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
            minutes[level] = minutes.get(level, 0) + span
        out["stage_minutes"] = {k: round(v) for k, v in minutes.items()}
        out["stages"] = [{"start": s, "end": e, "stage": level} for s, e, level in segments]
    readings = json.loads(row["hrv_readings"]) if row and row["hrv_readings"] else []
    if readings:
        values = [v for _, v in readings]
        out["hrv_readings"] = {"count": len(values), "min": min(values), "max": max(values),
                               "avg": round(sum(values) / len(values)),
                               "readings": [{"time": t, "ms": v} for t, v in readings]}
    return out
