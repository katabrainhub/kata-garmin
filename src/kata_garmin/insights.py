"""Reading several numbers together: signals that line up, and patterns over weeks.

Signals: resting heart rate, overnight HRV, breathing rate, overnight stress
and the sleep score, each against its own 60-day baseline. One of them off
is ordinary noise; two on the same day is worth watching, three is worth
attention. It flags that recovery looks unusual, not why: training load is
given as context, and the person decides what it means. It predicts and
diagnoses nothing.

Patterns, over weeks:
- sleep_timing: bedtime and wake time, how regular they are, weekdays
  against weekends, and how the sleep score goes with a regular bedtime;
- stress_by_hour: all-day stress per hour of the day and per weekday;
- recovery: the nights after hard, easy and rest days, against baseline;
- heat_drift: heart-rate drift in runs and rides against heat acclimation
  and the time of year.
"""

import bisect
import math
import statistics
from datetime import date, datetime, timedelta, timezone

from . import analysis

BASELINE_DAYS = 60
MIN_BASELINE = 20

# name, SQL returning (date, value), direction (+1: a rise is the warning), smallest change that counts, unit
SIGNALS = (
    ("resting_hr", "SELECT date, resting_hr FROM daily WHERE resting_hr > 0", 1, 3.0, "bpm"),
    ("hrv", "SELECT date, last_night_avg FROM hrv WHERE last_night_avg > 0", -1, 3.0, "ms"),
    ("respiration", "SELECT date, avg_respiration FROM sleep WHERE avg_respiration > 0", 1, 0.5, "breaths/min"),
    ("sleep_stress", "SELECT date, avg_sleep_stress FROM sleep WHERE avg_sleep_stress > 0", 1, 3.0, "0-100"),
    ("sleep_score", "SELECT date, score FROM sleep WHERE score > 0", -1, 5.0, "0-100"),
)


# HRV and overnight stress are one signal (Garmin derives the stress from HRV), so they count once.
FAMILY = {"resting_hr": "heart", "hrv": "hrv", "sleep_stress": "hrv", "respiration": "breathing",
          "sleep_score": "sleep"}


def _series(conn, sql: str) -> dict[str, float]:
    return {r[0]: float(r[1]) for r in conn.execute(sql) if r[0] and r[1] is not None}


def signals(conn, end: date, days: int = 3) -> dict:
    first = end - timedelta(days=days - 1)
    base_from, base_to = (first - timedelta(days=BASELINE_DAYS)).isoformat(), (first - timedelta(days=1)).isoformat()
    baselines, values = {}, {}
    for name, sql, direction, least, unit in SIGNALS:
        series = _series(conn, sql)
        past = [v for d, v in series.items() if base_from <= d <= base_to]
        if len(past) >= MIN_BASELINE:
            baselines[name] = (statistics.mean(past), statistics.pstdev(past))
        values[name] = series
    out, streak, before = [], 0, set()
    for i in range(-1, days):  # the day before the window decides "two days running" on its first day
        d = (first + timedelta(days=i)).isoformat()
        checked = []
        for name, _, direction, least, unit in SIGNALS:
            value = values[name].get(d)
            if value is None or name not in baselines:
                continue
            mean, sd = baselines[name]
            change = value - mean
            checked.append({"signal": name, "value": round(value, 1), "baseline": round(mean, 1),
                            "change": round(change, 1), "unit": unit,
                            "off": direction * change >= max(least, 1.5 * sd)})
        off = [c["signal"] for c in checked if c["off"]]
        families = {FAMILY[name] for name in off}
        alert = len(families) >= 3 and ("breathing" in families or len(before) >= 2)
        streak = streak + 1 if len(families) >= 2 else 0
        before = families
        if i < 0:
            continue
        out.append({"date": d, "level": "alert" if alert else "watch" if len(families) >= 2 else "clear",
                    "off": off, "checked": len(checked), "days_in_a_row": streak, "signals": checked})
    latest = out[-1] if out else None
    context = _load_context(conn, end)
    if latest:
        latest["reading"] = _reading(latest, context)
    return {"days": out, "context": context,
            "rule": f"each signal against its mean over the {BASELINE_DAYS} days before; off when it moves the "
                    "wrong way by 1.5 standard deviations or more (and at least a small fixed amount); "
                    "HRV and overnight stress count as one; 2 off = watch; 3 or more = alert when breathing is among them "
                    "or the day before had 2 or more"}


def _load_context(conn, end: date) -> dict:
    series, _ = analysis.load_series(conn, end - timedelta(days=2), end)
    if not series:
        return {}
    return {"load_ratio": series[-1]["ratio"], "load_last_3_days": round(sum(p["load"] for p in series)),
            "chronic_weekly_load": series[-1]["chronic"]}


def _reading(day: dict, context: dict) -> str:
    if day["level"] == "clear":
        return "nothing lines up"
    ratio = context.get("load_ratio")
    if ratio is not None and ratio >= 1.3:
        return ("recovery signals are off while training load runs well above usual (ratio %.2f): "
                "overreaching is the likelier reading" % ratio)
    return ("recovery signals are off and training load does not explain it; common reasons include "
            "illness, life stress, alcohol, short sleep and travel: ask how the person feels")


# --- patterns -----------------------------------------------------------------------

KINDS = ("sleep_timing", "stress_by_hour", "recovery", "heat_drift")
DEFAULT_WEEKS = {"sleep_timing": 8, "stress_by_hour": 8, "recovery": 26, "heat_drift": 104}
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def patterns(conn, kind: str, weeks: int | None, end: date, tz: str | None) -> dict:
    weeks = weeks or DEFAULT_WEEKS[kind]
    start = end - timedelta(weeks=weeks)
    data = {"sleep_timing": lambda: sleep_timing(conn, start, end, tz),
            "stress_by_hour": lambda: stress_by_hour(conn, start, end),
            "recovery": lambda: recovery(conn, start, end),
            "heat_drift": lambda: heat_drift(conn, start, end)}[kind]()
    return {"kind": kind, "from": start.isoformat(), "to": end.isoformat(), **data}


def _zone(tz: str | None):
    if tz:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(tz)
        except (ImportError, KeyError, ValueError):
            pass
    return None


def _noon_minutes(t: datetime) -> int:
    """Minutes since the previous noon, so a night's times average without wrapping at midnight."""
    return (t.hour * 60 + t.minute - 720) % 1440


def _clock(minutes: float) -> str:
    m = int(round(minutes + 720)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _timing(nights: list[dict]) -> dict | None:
    if not nights:
        return None
    bed = [n["bed"] for n in nights]
    wake = [n["wake"] for n in nights]
    return {"bedtime": _clock(statistics.mean(bed)), "wake": _clock(statistics.mean(wake)),
            "bedtime_sd_min": round(statistics.pstdev(bed)), "wake_sd_min": round(statistics.pstdev(wake)),
            "hours": round(statistics.mean(n["hours"] for n in nights), 2), "nights": len(nights)}


def sleep_timing(conn, start: date, end: date, tz: str | None) -> dict:
    zone = _zone(tz)
    nights = []
    for r in conn.execute("SELECT date, start_gmt, end_gmt, sleep_s, score FROM sleep WHERE date BETWEEN ? AND ? "
                          "AND start_gmt IS NOT NULL AND end_gmt IS NOT NULL ORDER BY date",
                          (start.isoformat(), end.isoformat())):
        times = []
        for text in (r["start_gmt"], r["end_gmt"]):
            t = datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            times.append(t.astimezone(zone) if zone else t.astimezone())  # else this computer's zone
        nights.append({"date": r["date"], "bed": _noon_minutes(times[0]), "wake": _noon_minutes(times[1]),
                       "hours": (r["sleep_s"] or 0) / 3600, "score": r["score"]})
    if not nights:
        return {"nights": 0}
    weekend = [n for n in nights if date.fromisoformat(n["date"]).weekday() >= 5]  # mornings of Sat, Sun
    weekday = [n for n in nights if date.fromisoformat(n["date"]).weekday() < 5]
    mean_bed = statistics.mean(n["bed"] for n in nights)
    regular = [n["score"] for n in nights if n["score"] and abs(n["bed"] - mean_bed) <= 30]
    irregular = [n["score"] for n in nights if n["score"] and abs(n["bed"] - mean_bed) > 30]
    by_week: dict[str, list] = {}
    for n in nights:
        d = date.fromisoformat(n["date"])
        by_week.setdefault((d - timedelta(days=d.weekday())).isoformat(), []).append(n)
    out = {"overall": _timing(nights), "weekdays": _timing(weekday), "weekends": _timing(weekend),
           "weeks": [{"week": w, **_timing(ns)} for w, ns in sorted(by_week.items())],
           "score_bedtime_within_30_min": round(statistics.mean(regular), 1) if regular else None,
           "score_bedtime_off_by_more": round(statistics.mean(irregular), 1) if irregular else None,
           "timezone": tz or "this computer's"}
    if weekday and weekend:
        mid = lambda ns: statistics.mean((n["bed"] + n["wake"]) / 2 for n in ns)  # noqa: E731
        out["social_jetlag_min"] = round(mid(weekend) - mid(weekday))
    return out


def stress_by_hour(conn, start: date, end: date) -> dict:
    import json
    hours = [[] for _ in range(24)]
    hours_weekend = [[] for _ in range(24)]
    days = 0
    for r in conn.execute("SELECT date, stress FROM intraday WHERE date BETWEEN ? AND ? AND stress IS NOT NULL",
                          (start.isoformat(), end.isoformat())):
        slots = json.loads(r["stress"])
        if not slots:
            continue
        days += 1
        per_hour = len(slots) // 24
        target = hours_weekend if date.fromisoformat(r["date"]).weekday() >= 5 else hours
        for h in range(24):
            values = [v for v in slots[h * per_hour:(h + 1) * per_hour] if v is not None]
            if values:
                target[h].append(sum(values) / len(values))
    profile = [{"hour": h, "weekdays": round(statistics.mean(hours[h])) if hours[h] else None,
                "weekends": round(statistics.mean(hours_weekend[h])) if hours_weekend[h] else None}
               for h in range(24)]
    waking = [p for p in profile if p["weekdays"] is not None]
    by_day = {}
    for r in conn.execute("SELECT date, stress_avg FROM daily WHERE date BETWEEN ? AND ? AND stress_avg >= 0",
                          (start.isoformat(), end.isoformat())):
        by_day.setdefault(date.fromisoformat(r["date"]).weekday(), []).append(r["stress_avg"])
    return {"days": days, "hours": profile,
            "highest_weekday_hours": [p["hour"] for p in sorted(waking, key=lambda p: -p["weekdays"])[:3]],
            "lowest_weekday_hours": [p["hour"] for p in sorted(waking, key=lambda p: p["weekdays"])[:3]],
            "weekdays": [{"day": WEEKDAYS[d], "avg": round(statistics.mean(v)), "days": len(v)}
                         for d, v in sorted(by_day.items())],
            "scale": "0-25 rest, 26-50 low, 51-75 medium, 76-100 high; hours in local time"}


RECOVERY_METRICS = (  # sleep and HRV carry the date of the morning they end
    ("hrv", "SELECT date, last_night_avg FROM hrv WHERE last_night_avg > 0"),
    ("resting_hr", "SELECT date, resting_hr FROM daily WHERE resting_hr > 0"),
    ("sleep_score", "SELECT date, score FROM sleep WHERE score > 0"),
    ("body_battery_high", "SELECT date, bb_high FROM daily WHERE bb_high > 0"),
)


class _Baseline:
    """A series' mean over the `days` before any date, when it has at least a week of values there."""

    def __init__(self, series: dict[str, float], days: int = 28):
        self.dates = sorted(series)
        self.sums = [0.0]
        for d in self.dates:
            self.sums.append(self.sums[-1] + series[d])
        self.days = days

    def before(self, d: str) -> float | None:
        lo = bisect.bisect_left(self.dates, (date.fromisoformat(d) - timedelta(days=self.days)).isoformat())
        hi = bisect.bisect_left(self.dates, d)
        return (self.sums[hi] - self.sums[lo]) / (hi - lo) if hi - lo >= 7 else None


def recovery(conn, start: date, end: date) -> dict:
    loads, _ = analysis.activity_loads(conn)
    per_day: dict[str, float] = {}
    for d, value, _ in loads:
        per_day[d] = per_day.get(d, 0.0) + value
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days)]
    training = sorted(per_day[d] for d in days if per_day.get(d))
    if len(training) < 8:
        return {"groups": {}, "note": "too few training days in the window"}
    hard_from = training[int(len(training) * 0.75)]
    median = statistics.median(training)
    groups = {"hard": [], "easy": [], "rest": []}
    for d in days:
        load = per_day.get(d, 0.0)
        if load >= hard_from and load > median:  # the top quarter, never the typical day
            groups["hard"].append(d)
        elif 0 < load <= median:
            groups["easy"].append(d)
        elif load == 0:
            groups["rest"].append(d)
    metrics = {name: _series(conn, sql) for name, sql in RECOVERY_METRICS}
    baselines = {name: _Baseline(series) for name, series in metrics.items()}
    out = {}
    for group, dates in groups.items():
        row = {"days": len(dates)}
        for name in metrics:
            for after in (1, 2):
                deltas = []
                for d in dates:
                    nd = (date.fromisoformat(d) + timedelta(days=after)).isoformat()
                    base = baselines[name].before(d)  # the baseline before the training day itself
                    if nd in metrics[name] and base is not None:
                        deltas.append(metrics[name][nd] - base)
                if deltas:
                    row[f"{name}_night{after}"] = round(statistics.mean(deltas), 1)
        out[group] = row
    return {"groups": out, "hard_day_load_from": round(hard_from), "median_training_day_load": round(median),
            "reading": "change against the 28-day mean before the training day; night1 = the morning after, "
                       "night2 = the one after that. Recovery is quick when the hard days' night1 is close to "
                       "the rest days', and complete when night2 is"}


def heat_drift(conn, start: date, end: date) -> dict:
    heat = _series(conn, "SELECT date, heat_pct FROM acclimation WHERE heat_pct IS NOT NULL")
    sessions = conn.execute(
        "SELECT a.date, a.sport, a.duration_s, d.decoupling_pct FROM activity_detail d JOIN activities a "
        "USING (activity_id) WHERE d.decoupling_pct IS NOT NULL AND a.sport IN ('run', 'bike') "
        "AND a.duration_s >= 2400 AND a.date BETWEEN ? AND ?", (start.isoformat(), end.isoformat())).fetchall()
    bands = (("none", 0, 0), ("low", 1, 39), ("mid", 40, 69), ("high", 70, 100))
    out = {}
    for sport in ("run", "bike"):
        rows = [(r["date"], r["decoupling_pct"], heat.get(r["date"])) for r in sessions if r["sport"] == sport]
        if not rows:
            continue
        with_heat = [(d, drift, h) for d, drift, h in rows if h is not None]
        by_band = []
        for name, low, high in bands:
            drifts = [drift for _, drift, h in with_heat if low <= h <= high]
            if drifts:
                by_band.append({"heat_acclimation": name, "pct": f"{low}-{high}" if high else "0", "sessions": len(drifts),
                                "drift_pct": round(statistics.mean(drifts), 1)})
        by_month: dict[int, list] = {}
        for d, drift, h in rows:
            by_month.setdefault(int(d[5:7]), []).append(drift)
        out[sport] = {"sessions": len(rows), "by_heat_acclimation": by_band,
                      "by_month": [{"month": m, "sessions": len(v), "drift_pct": round(statistics.mean(v), 1)}
                                   for m, v in sorted(by_month.items())],
                      "correlation": _pearson([h for _, _, h in with_heat], [drift for _, drift, _ in with_heat])}
    return {"sports": out,
            "reading": "drift = heart rate rising against pace or power from the first half to the second "
                       "(sessions of 40 minutes or more; intervals inflate it). Heat acclimation rises with "
                       "recent training in heat: drift should be higher on hot days and fall as acclimation "
                       "builds. Not a temperature reading"}


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 10:
        return None
    mx, my = statistics.mean(xs), statistics.mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if not sx or not sy:
        return None
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy), 2)
