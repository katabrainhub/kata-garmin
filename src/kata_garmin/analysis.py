"""Derived numbers: training load over time, and trends against a baseline.

Load per activity is Garmin's own `training_load` where the watch recorded it.
For older activities it is estimated from heart rate (Banister's TRIMP),
scaled to Garmin's numbers by the median ratio over activities that have both,
so the series is continuous across the years.

Acute and chronic load are exponentially weighted averages of daily load with
time constants of 7 and 28 days, reported as weekly equivalents (x7) so they
read on Garmin's scale; their ratio is the acute:chronic workload ratio.
Against Garmin's own values (2023 on) they correlate at about 0.9, but
Garmin's formula is not published, so they are not identical.

Training stress rates a session against the owner's thresholds as Garmin
has them now: normalized power against FTP where both exist (an hour at FTP
scores 100), else heart rate as TRIMP, scaled so an hour at lactate-threshold
heart rate scores 100 too. Older sessions are rated against today's
thresholds, which may not be the ones they were trained at.
"""

import math
import statistics
from datetime import date, timedelta

ACUTE_DAYS = 7
CHRONIC_DAYS = 28


def _hr_bounds(conn) -> tuple[float, float]:
    """Resting HR (median of daily values) and max HR (99th percentile of activities)."""
    rest = [r[0] for r in conn.execute("SELECT resting_hr FROM daily WHERE resting_hr > 0")]
    peaks = sorted(r[0] for r in conn.execute("SELECT max_hr FROM activities WHERE max_hr > 0"))
    resting = statistics.median(rest) if rest else 50.0
    maximum = peaks[min(len(peaks) - 1, int(len(peaks) * 0.99))] if peaks else 190.0
    return resting, maximum


def trimp(duration_s, avg_hr, resting, maximum, k=1.92) -> float | None:
    if not duration_s or not avg_hr or maximum <= resting:
        return None
    reserve = max(0.0, min(1.0, (avg_hr - resting) / (maximum - resting)))
    return duration_s / 60 * reserve * 0.64 * math.exp(k * reserve)


def activity_loads(conn) -> tuple[list[tuple[str, float, str]], dict]:
    """(date, load, basis) per activity, and how the estimate was calibrated."""
    resting, maximum = _hr_bounds(conn)
    rows = conn.execute(
        "SELECT date, duration_s, avg_hr, training_load FROM activities "
        "WHERE COALESCE(is_parent, 0) = 0 AND date IS NOT NULL"
    ).fetchall()
    ratios = []
    for r in rows:
        t = trimp(r["duration_s"], r["avg_hr"], resting, maximum)
        if t and r["training_load"]:
            ratios.append(r["training_load"] / t)
    factor = statistics.median(ratios) if ratios else 1.0
    out = []
    for r in rows:
        if r["training_load"] is not None:
            out.append((r["date"], float(r["training_load"]), "garmin"))
            continue
        t = trimp(r["duration_s"], r["avg_hr"], resting, maximum)
        if t is not None:
            out.append((r["date"], t * factor, "estimated"))
    calibration = {"resting_hr": resting, "max_hr": maximum,
                   "trimp_to_garmin": round(factor, 3), "calibrated_on": len(ratios)}
    return out, calibration


def load_series(conn, start: date, end: date) -> tuple[list[dict], dict]:
    """Daily load, acute, chronic and ratio from the first activity through `end`."""
    loads, calibration = activity_loads(conn)
    if not loads:
        return [], calibration
    per_day: dict[str, float] = {}
    for d, value, _ in loads:
        per_day[d] = per_day.get(d, 0.0) + value
    first = date.fromisoformat(min(per_day))
    acute_k = 1 - math.exp(-1 / ACUTE_DAYS)
    chronic_k = 1 - math.exp(-1 / CHRONIC_DAYS)
    acute = chronic = 0.0
    series = []
    current = first
    while current <= end:
        value = per_day.get(current.isoformat(), 0.0)
        acute += (value - acute) * acute_k
        chronic += (value - chronic) * chronic_k
        if current >= start:
            series.append({
                "date": current.isoformat(),
                "load": round(value, 1),
                "acute": round(acute * 7, 1),
                "chronic": round(chronic * 7, 1),
                "ratio": round(acute / chronic, 2) if chronic > 1 else None,
            })
        current += timedelta(days=1)
    calibration["estimated_activities"] = sum(1 for _, _, basis in loads if basis == "estimated")
    return series, calibration


# Garmin's zone settings name sports their own way; other sports use its default zones.
ZONE_SPORTS = {"run": "RUNNING", "bike": "CYCLING"}


def garmin_thresholds(conn) -> dict[str, dict]:
    """Per sport: FTP from Garmin's power zones, and lactate-threshold heart rate from its heart-rate
    zones (the sport's own when they train by threshold, else the default zones')."""
    zones = {(r["kind"], r["sport"]): r for r in conn.execute(
        "SELECT kind, sport, method, threshold, max_hr, resting_hr FROM zones WHERE threshold > 0")}
    resting, maximum = _hr_bounds(conn)
    out = {}
    for (sport,) in conn.execute("SELECT DISTINCT sport FROM activities WHERE sport IS NOT NULL"):
        own = ZONE_SPORTS.get(sport)
        hr = [z for z in (zones.get(("hr", own)), zones.get(("hr", "DEFAULT"))) if z]
        lt = next((z for z in hr if z["method"] == "LACTATE_THRESHOLD"), hr[0] if hr else None)
        power = zones.get(("power", own))
        t = {}
        if power:
            t["ftp_w"] = power["threshold"]
        if lt:
            t.update(lthr=lt["threshold"], resting_hr=lt["resting_hr"] or resting, max_hr=lt["max_hr"] or maximum,
                     hr_zones=f"{lt['sport']} ({lt['method']})")
        if t:
            out[sport] = t
    return out


OWNER_KEYS = {"ftp": "ftp_w", "lthr": "lthr", "css": "css_s_per_100m"}


class Thresholds:
    """The thresholds in force per sport on a day: the owner's latest from that day back, else Garmin's."""

    def __init__(self, conn):
        self._conn = conn
        self.garmin = garmin_thresholds(conn)
        self.owner: dict[tuple[str, str], list] = {}
        for r in conn.execute("SELECT kind, sport, value, date FROM thresholds ORDER BY date, threshold_id"):
            self.owner.setdefault((r["sport"], OWNER_KEYS[r["kind"]]), []).append((r["date"], r["value"]))
        self.sports = sorted(set(self.garmin) | {s for s, _ in self.owner})
        self._bounds = None

    def at(self, sport: str, day: str | None = None) -> dict | None:
        t = dict(self.garmin.get(sport) or {})
        for (s, key), rows in self.owner.items():
            past = [r for r in rows if s == sport and (day is None or r[0] <= day)]
            if past:
                t[key] = past[-1][1]
                t.setdefault("owner_set", {})[key] = past[-1][0]
        if "lthr" in t and "resting_hr" not in t:  # an owner's threshold where Garmin's zones had none
            if self._bounds is None:
                self._bounds = _hr_bounds(self._conn)
            t["resting_hr"], t["max_hr"] = self._bounds
        return t or None


def thresholds(conn) -> dict[str, dict]:
    """The thresholds in force today, per sport (see Thresholds)."""
    limits = Thresholds(conn)
    return {s: t for s in limits.sports if (t := limits.at(s))}


def session_stress(duration_s, avg_hr, norm_power_w, t: dict | None) -> dict | None:
    """One session's training stress, from power where there is FTP and normalized power, else heart rate."""
    if not duration_s or not t:
        return None
    hours = duration_s / 3600
    if norm_power_w and t.get("ftp_w"):
        factor = norm_power_w / t["ftp_w"]
        return {"intensity_factor": round(factor, 2), "tss": round(hours * factor * factor * 100), "basis": "power"}
    if avg_hr and t.get("lthr"):
        hour = trimp(3600, t["lthr"], t["resting_hr"], t["max_hr"])
        value = trimp(duration_s, avg_hr, t["resting_hr"], t["max_hr"])
        if hour and value is not None:
            return {"threshold_hr_pct": round(100 * avg_hr / t["lthr"]), "tss": round(100 * value / hour),
                    "basis": "heart rate"}
    return None


def activity_stress(conn, activity_id: int) -> dict | None:
    r = conn.execute(
        "SELECT a.date, a.sport, a.duration_s, a.avg_hr, COALESCE(a.norm_power_w, d.norm_power_w) AS np FROM activities a "
        "LEFT JOIN activity_detail d USING (activity_id) WHERE a.activity_id = ?", (activity_id,)).fetchone()
    if not r:
        return None
    t = Thresholds(conn).at(r["sport"], r["date"])  # the threshold in force that day
    stress = session_stress(r["duration_s"], r["avg_hr"], r["np"], t)
    return {**stress, "against": {k: v for k, v in t.items() if k in ("ftp_w", "lthr")}} if stress else None


# Daily metrics trends() can follow: name -> SQL returning (date, value).
METRICS = {
    "resting_hr": "SELECT date, resting_hr FROM daily WHERE resting_hr > 0",
    "hrv": "SELECT date, last_night_avg FROM hrv WHERE last_night_avg > 0",
    "heat_acclimation": "SELECT date, heat_pct FROM acclimation WHERE heat_pct IS NOT NULL",
    "fitness_age": "SELECT date, fitness_age FROM fitness_age WHERE fitness_age > 0",
    "sleep_hours": "SELECT date, sleep_s / 3600.0 FROM sleep WHERE sleep_s > 0",
    "sleep_score": "SELECT date, score FROM sleep WHERE score > 0",
    "sleep_respiration": "SELECT date, avg_respiration FROM sleep WHERE avg_respiration > 0",
    "hydration_ml": "SELECT date, intake_ml FROM hydration WHERE intake_ml > 0",
    "calories_in": "SELECT date, kcal FROM nutrition WHERE kcal > 0",
    "stress": "SELECT date, stress_avg FROM daily WHERE stress_avg >= 0",
    "body_battery_high": "SELECT date, bb_high FROM daily WHERE bb_high > 0",
    "steps": "SELECT date, steps FROM daily WHERE steps > 0",
    "readiness": "SELECT date, score FROM v_readiness_daily WHERE score IS NOT NULL",
    "vo2max_running": "SELECT date, value FROM vo2max WHERE sport = 'RUNNING' AND value > 0",
    "vo2max_cycling": "SELECT date, value FROM vo2max WHERE sport = 'CYCLING' AND value > 0",
    "weight": "SELECT date, weight_kg FROM weight WHERE weight_kg > 0",
    "run_pace_min_km": ("SELECT date, (duration_s / 60.0) / (distance_m / 1000.0) FROM activities "
                        "WHERE sport = 'run' AND distance_m > 1000 AND duration_s > 0"),
    "run_hr": "SELECT date, avg_hr FROM activities WHERE sport = 'run' AND avg_hr > 0",
    "weekly_hours": ("SELECT date, duration_s / 3600.0 FROM activities WHERE COALESCE(is_parent, 0) = 0"),
    # From the original files (import-fit, or new activities as they sync).
    "decoupling_run": ("SELECT a.date, d.decoupling_pct FROM activity_detail d JOIN activities a USING (activity_id) "
                       "WHERE a.sport = 'run' AND d.decoupling_pct IS NOT NULL"),
    "decoupling_bike": ("SELECT a.date, d.decoupling_pct FROM activity_detail d JOIN activities a USING (activity_id) "
                        "WHERE a.sport = 'bike' AND d.decoupling_pct IS NOT NULL"),
    "ef_run": ("SELECT a.date, d.efficiency_factor FROM activity_detail d JOIN activities a USING (activity_id) "
               "WHERE a.sport = 'run' AND d.efficiency_factor IS NOT NULL"),
    "ef_bike": ("SELECT a.date, d.efficiency_factor FROM activity_detail d JOIN activities a USING (activity_id) "
                "WHERE a.sport = 'bike' AND d.efficiency_factor IS NOT NULL"),
    "norm_power": ("SELECT a.date, d.norm_power_w FROM activity_detail d JOIN activities a USING (activity_id) "
                   "WHERE d.norm_power_w > 0"),
}


def trend(conn, metric: str, weeks: int, end: date) -> dict:
    sql = METRICS[metric]
    start = end - timedelta(weeks=weeks)
    baseline_start = end - timedelta(days=60)
    points = [(r[0], r[1]) for r in conn.execute(sql) if r[0] and r[1] is not None]
    window = [(d, v) for d, v in points if start.isoformat() <= d <= end.isoformat()]
    by_week: dict[str, list[float]] = {}
    for d, v in window:
        dd = date.fromisoformat(d[:10])
        week = (dd - timedelta(days=dd.weekday())).isoformat()
        by_week.setdefault(week, []).append(v)
    summed = metric == "weekly_hours"
    weekly = [{"week": w, "value": round(sum(vs) if summed else statistics.mean(vs), 2), "n": len(vs)}
              for w, vs in sorted(by_week.items())]
    baseline = [v for d, v in points if baseline_start.isoformat() <= d <= end.isoformat()]
    latest = max(window) if window else (max(points) if points else None)
    return {
        "metric": metric,
        "weeks": weekly,
        "latest": {"date": latest[0], "value": round(latest[1], 2)} if latest else None,
        "baseline_60d": round(statistics.mean(baseline), 2) if baseline and not summed else None,
        "first_date": min(points)[0] if points else None,
    }
