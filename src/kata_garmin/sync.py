"""Keeping the store current from the Personal API.

`ensure()` is what makes the store refresh itself on read: a query names the
data sets and the last date it needs; a data set is fetched only when that
date is past what is stored, or when "today" is asked for and the last sync
is older than `stale_minutes`. Each fetch starts three days before
`synced_through` (sleep and HRV are revised after the fact), runs in date
windows, and is guarded by a cooldown, a daily call budget and backoff.
"""

import json
from datetime import date, datetime, timedelta, timezone

from . import api, config, importer, monitor, store

OVERLAP_DAYS = 3
FIRST_SYNC_DAYS = 30
WINDOW_DAYS = 28
ACTIVITY_PAGE = 100


class Budget:
    """Calls made today, across data sets, against the daily budget."""

    def __init__(self, conn, cfg):
        self.conn, self.cfg = conn, cfg
        self.day = config.today(cfg).isoformat()

    def used(self) -> int:
        row = self.conn.execute("SELECT COALESCE(SUM(calls_today), 0) FROM sync_state WHERE calls_date = ?",
                                (self.day,)).fetchone()
        return row[0]

    def remaining(self) -> int:
        return self.cfg.daily_budget - self.used()

    def count(self, dataset: str) -> None:
        state = store.sync_get(self.conn, dataset)
        calls = (state.get("calls_today") or 0) if state.get("calls_date") == self.day else 0
        store.sync_set(self.conn, dataset, calls_date=self.day, calls_today=calls + 1)
        self.conn.commit()


def client(cfg, conn, dataset_for_budget: str):
    key = config.api_key(cfg)
    if not key:
        return None
    budget = Budget(conn, cfg)
    return api.Client(cfg.api_base, key, cfg.token_cache, on_call=lambda: budget.count(dataset_for_budget))


def windows(start: date, end: date, days: int):
    current = start
    while current <= end:
        last = min(end, current + timedelta(days=days - 1))
        yield current, last
        current = last + timedelta(days=1)


def _iso(d: date) -> str:
    return d.isoformat()


def _list(payload, *keys):
    """The record list inside a response, wherever Garmin put it."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in keys:
            if isinstance(payload.get(k), list):
                return payload[k]
        for v in payload.values():
            if isinstance(v, list) and (not v or isinstance(v[0], dict)):
                return v
        return [payload]
    return []


# --- API record -> row --------------------------------------------------------


def _api(row: dict, record: dict, fetched: str) -> dict:
    row.update(source="api", fetched_at=fetched, raw=importer.raw(record))
    return row


def _type_key(a: dict):
    t = a.get("activityType")
    return t.get("typeKey") if isinstance(t, dict) else t


def activity_row(a: dict, fetched: str) -> dict:
    """An activity from the search endpoint: meters, seconds, m/s, kcal."""
    type_key = _type_key(a)
    family = importer.sport_family(type_key)
    start_local = (a.get("startTimeLocal") or "").replace(" ", "T")[:19] or None
    start_gmt = (a.get("startTimeGMT") or "").replace(" ", "T")[:19]
    pool = a.get("poolLength")
    factor = (a.get("unitOfPoolLength") or {}).get("factor") if isinstance(a.get("unitOfPoolLength"), dict) else None
    row = {
        "activity_id": a.get("activityId"),
        "date": start_local[:10] if start_local else None,
        "start_local": start_local,
        "start_gmt": start_gmt + "Z" if start_gmt else None,
        "type": type_key,
        "sport": family,
        "name": a.get("activityName"),
        "is_parent": 1 if (a.get("isParent") or a.get("parent")) else 0,
        "parent_id": a.get("parentId"),
        "duration_s": a.get("duration"),
        "moving_s": a.get("movingDuration"),
        "elapsed_s": a.get("elapsedDuration"),
        "distance_m": a.get("distance"),
        "avg_speed_mps": a.get("averageSpeed"),
        "max_speed_mps": a.get("maxSpeed"),
        "elevation_gain_m": a.get("elevationGain"),
        "elevation_loss_m": a.get("elevationLoss"),
        "avg_hr": a.get("averageHR"),
        "max_hr": a.get("maxHR"),
        "min_hr": a.get("minHR"),
        "calories_kcal": a.get("calories"),
        "aerobic_te": a.get("aerobicTrainingEffect"),
        "anaerobic_te": a.get("anaerobicTrainingEffect"),
        "te_label": a.get("trainingEffectLabel"),
        "training_load": a.get("activityTrainingLoad"),
        "avg_run_cadence_spm": a.get("averageRunningCadenceInStepsPerMinute") if family == "run" else None,
        "avg_bike_cadence_rpm": a.get("averageBikingCadenceInRevPerMinute"),
        "avg_power_w": a.get("avgPower"),
        "norm_power_w": a.get("normPower"),
        "pool_length_m": pool / factor if isinstance(pool, (int, float)) and factor else pool,
        "strokes": a.get("strokes"),
        "avg_swolf": a.get("averageSwolf"),
        "moderate_min": a.get("moderateIntensityMinutes"),
        "vigorous_min": a.get("vigorousIntensityMinutes"),
        "vo2max": a.get("vO2MaxValue"),
        "lap_count": a.get("lapCount"),
        "device_id": a.get("deviceId"),
        "location": a.get("locationName"),
    }
    for i in range(6):
        row[f"hr_z{i}_s"] = a.get(f"hrTimeInZone_{i}")
    return _api(row, a, fetched)


def _get(d, *path):
    for key in path:
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


def _seconds(ms):
    return ms / 1000 if isinstance(ms, (int, float)) else None


def daily_row(u: dict, fetched: str) -> dict:
    """The v2 daily summary: each topic in its own object; durations in ms."""
    stress = u.get("stress") or {}
    return _api({
        "date": importer.day(u.get("calendarDate")),
        "steps": _get(u, "movement", "steps", "value"),
        "step_goal": _get(u, "movement", "steps", "goal"),
        "distance_m": _get(u, "movement", "steps", "distanceInMeters"),
        "total_kcal": _get(u, "calories", "burnedTotal"),
        "active_kcal": _get(u, "calories", "burnedActive"),
        "bmr_kcal": _get(u, "calories", "burnedResting"),
        "resting_hr": _get(u, "heartRate", "restingValue"),
        "min_hr": _get(u, "heartRate", "minValue"),
        "max_hr": _get(u, "heartRate", "maxValue"),
        "moderate_min": _get(u, "intensityMinutes", "moderate"),
        "vigorous_min": _get(u, "intensityMinutes", "vigorous"),
        "floors_up_m": _get(u, "movement", "floorsAscended", "distanceInMeters"),
        "stress_avg": stress.get("avgLevel"),
        "stress_max": stress.get("maxLevel"),
        "stress_rest_s": _seconds(stress.get("restDurationInMillis")),
        "stress_low_s": _seconds(stress.get("lowStressDurationInMillis")),
        "stress_medium_s": _seconds(stress.get("mediumStressDurationInMillis")),
        "stress_high_s": _seconds(stress.get("highStressDurationInMillis")),
        "bb_high": _get(u, "bodyBattery", "maxValue"),
        "bb_low": _get(u, "bodyBattery", "minValue"),
        "bb_end": _get(u, "bodyBattery", "latestValue"),
        "bb_charged": _get(u, "bodyBattery", "chargedValue"),
        "bb_drained": _get(u, "bodyBattery", "drainedValue"),
        "resp_waking_avg": _get(u, "respiration", "avgValue"),
    }, u, fetched)


def sleep_row(s: dict, fetched: str) -> dict:
    """A night from the sleep summaries: seconds; timestamps in epoch ms."""
    return _api({
        "date": importer.day(s.get("calendarDate")),
        "start_gmt": importer.iso_utc(s.get("sleepStartTimestampGMT")),
        "end_gmt": importer.iso_utc(s.get("sleepEndTimestampGMT")),
        "sleep_s": s.get("sleepTimeSeconds"),
        "deep_s": s.get("deepSleepSeconds"),
        "light_s": s.get("lightSleepSeconds"),
        "rem_s": s.get("remSleepSeconds"),
        "awake_s": s.get("awakeSleepSeconds"),
        "score": _get(s, "sleepScores", "overall", "value"),
        "feedback": s.get("sleepScoreFeedback"),
        "avg_respiration": s.get("averageRespirationValue"),
        "avg_sleep_stress": s.get("avgSleepStress"),
        "awake_count": s.get("awakeCount"),
        "avg_hr": s.get("avgHeartRate"),
        "nap_s": s.get("napTimeSeconds") or None,
    }, s, fetched)


def hrv_row(h: dict, fetched: str) -> dict:
    baseline = h.get("baseline") or {}
    return _api({
        "date": importer.day(h.get("calendarDate")),
        "last_night_avg": h.get("lastNightAvg"),
        "last_night_high": h.get("lastNight5MinHigh"),
        "weekly_avg": h.get("weeklyAvg"),
        "baseline_low": baseline.get("balancedLow"),
        "baseline_high": baseline.get("balancedUpper"),
        "status": h.get("status"),
    }, h, fetched)


def vo2max_rows(v: dict, fetched: str) -> list[dict]:
    out = []
    for sport, key in (("RUNNING", "generic"), ("CYCLING", "cycling")):
        part = v.get(key)
        if isinstance(part, dict) and (part.get("vo2MaxPreciseValue") or part.get("vo2MaxValue")):
            out.append(_api({
                "date": importer.day(part.get("calendarDate")),
                "sport": sport,
                "value": part.get("vo2MaxPreciseValue") or part.get("vo2MaxValue"),
                "max_met": part.get("maxMet"),
                "category": part.get("maxMetCategory"),
            }, v, fetched))
    return out


def weight_rows(payload, fetched: str) -> list[dict]:
    out = []
    summaries = _list(payload, "dailyWeightSummaries", "dateWeightList")
    for s in summaries:
        metrics = s.get("allWeightMetrics") if isinstance(s.get("allWeightMetrics"), list) else [s]
        for m in metrics:
            grams = m.get("weight")
            ts = m.get("timestampGMT") or m.get("date") or m.get("samplePk")
            if grams is None or ts is None:
                continue
            out.append(_api({
                "timestamp": importer.iso_utc(ts) if isinstance(ts, (int, float)) else str(ts),
                "date": importer.day(m.get("calendarDate") or s.get("summaryDate")),
                "weight_kg": grams / 1000 if grams > 1000 else grams,
                "bmi": m.get("bmi"),
                "body_fat_pct": m.get("bodyFat"),
                "muscle_mass_kg": (m.get("muscleMass") or 0) / 1000 or None,
            }, m, fetched))
    return out


BODY_BATTERY_CHUNKS = 96  # 15-minute intervals: the lowest and highest reading of each


def _stamp_ms(text):
    """Garmin's 'YYYY-MM-DDTHH:MM:SS.0' text as epoch milliseconds (read as UTC)."""
    try:
        return datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1000
    except (TypeError, ValueError):
        return None


def _local(ms, offset_ms) -> str:
    return datetime.fromtimestamp((ms + offset_ms) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def body_battery_row(b: dict, fetched: str) -> dict:
    """A day's report: samples in GMT ms, moved to local time with the day's own offset."""
    gmt, local = _stamp_ms(b.get("startTimestampGMT")), _stamp_ms(b.get("startTimestampLocal"))
    offset = (local - gmt) if gmt is not None and local is not None else 0
    levels: dict[int, list] = {}
    for point in b.get("bodyBatteryValuesArray") or []:
        if isinstance(point, list) and len(point) >= 2 and point[1] is not None:
            levels.setdefault(point[0], []).append(point[1])
    samples = [[_local(ts, offset), round(sum(v) / len(v), 1)] for ts, v in sorted(levels.items())]
    events = []
    for e in b.get("bodyBatteryActivityEvent") or []:
        start = _stamp_ms(e.get("eventStartTimeGmt"))
        if start is None:
            continue
        tz = e.get("timezoneOffset") if isinstance(e.get("timezoneOffset"), (int, float)) else offset
        events.append({"type": e.get("eventType"), "start": _local(start, tz),
                       "end": _local(start + (e.get("durationInMilliseconds") or 0), tz),
                       "impact": e.get("bodyBatteryImpact")})
    return _api({
        "date": importer.day(b.get("date")),
        "charged": b.get("charged"),
        "drained": b.get("drained"),
        "samples": json.dumps(samples, separators=(",", ":")),
        "events": json.dumps(events, separators=(",", ":")),
    }, b, fetched)


# --- fetchers: one data set, one date window --------------------------------------


def fetch_activities(c, start, end, fetched):
    out, offset = [], 0
    while True:
        page = _list(c.get("/activitylist-service/activities/search/activities",
                           {"start": offset, "limit": ACTIVITY_PAGE,
                            "startDate": _iso(start), "endDate": _iso(end)}))
        out += [activity_row(a, fetched) for a in page if isinstance(a, dict) and a.get("activityId")]
        if len(page) < ACTIVITY_PAGE:
            return out
        offset += ACTIVITY_PAGE


def fetch_daily(c, start, end, fetched):
    payload = c.get("/usersummary-service/v2/dailysummaries",
                    {"startDate": _iso(start), "endDate": _iso(end)})
    return [daily_row(u, fetched) for u in _list(payload, "data") if isinstance(u, dict) and u.get("calendarDate")]


def fetch_sleep(c, start, end, fetched):
    payload = c.get("/sleep-service/sleep/dailySleepSummariesByDate",
                    {"startDate": _iso(start), "endDate": _iso(end)})
    rows = [sleep_row(s, fetched) for s in _list(payload) if isinstance(s, dict)]
    return [r for r in rows if r.get("date")]


def fetch_hrv(c, start, end, fetched):
    payload = c.get(f"/hrv-service/hrv/daily/{_iso(start)}/{_iso(end)}")
    return [hrv_row(h, fetched) for h in _list(payload, "hrvSummaries") if isinstance(h, dict) and h.get("calendarDate")]


def fetch_vo2max(c, start, end, fetched):
    payload = c.get(f"/metrics-service/metrics/maxmet/daily/{_iso(start)}/{_iso(end)}")
    return [r for v in _list(payload) if isinstance(v, dict) for r in vo2max_rows(v, fetched)]


def fetch_weight(c, start, end, fetched):
    return weight_rows(c.get(f"/weight-service/weight/range/{_iso(start)}/{_iso(end)}",
                             {"includeAll": "true"}), fetched)


def fetch_body_battery(c, start, end, fetched):
    payload = c.get("/wellness-service/wellness/bodyBattery/reports/daily",
                    {"startDate": _iso(start), "endDate": _iso(end), "chunks": BODY_BATTERY_CHUNKS})
    return [body_battery_row(b, fetched) for b in _list(payload) if isinstance(b, dict) and b.get("date")]


def _days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def fetch_intraday(c, start, end, fetched):
    """Heart rate through the day: one call per day."""
    rows = []
    for d in _days(start, end):
        payload = c.get("/wellness-service/wellness/dailyHeartRate", {"date": _iso(d)})
        row = monitor.heart_rate_row(payload, fetched) if isinstance(payload, dict) else None
        if row:
            rows.append(row)
    return rows


def fetch_night(c, start, end, fetched):
    """The night's HRV readings: one call per night."""
    rows = []
    for d in _days(start, end):
        payload = c.get(f"/hrv-service/hrv/{_iso(d)}")
        row = monitor.hrv_row(payload, _iso(d), fetched) if isinstance(payload, dict) else None
        if row:
            rows.append(row)
    return rows


def _is_last_window(end: date) -> bool:
    # One call per sync for data that is only "as of now": the window ending today.
    return end >= date.today() - timedelta(days=1)


def fitness_age_row(f: dict, day: str, fetched: str) -> dict | None:
    if not isinstance(f, dict) or f.get("fitnessAge") is None:
        return None
    parts = f.get("components") if isinstance(f.get("components"), dict) else {}

    def value(x):
        return x.get("value") if isinstance(x, dict) else x

    return _api({"date": importer.day(f.get("lastUpdated")) or day, "fitness_age": value(f.get("fitnessAge")),
                 "chronological_age": value(f.get("chronologicalAge")), "rhr": value(parts.get("rhr")),
                 "bmi": value(parts.get("bmi")), "vigorous_days": value(parts.get("vigorousDaysAvg")),
                 "vigorous_minutes": value(parts.get("vigorousMinutesAvg"))}, f, fetched)


def fetch_fitness_age(c, start, end, fetched):
    if not _is_last_window(end):
        return []
    row = fitness_age_row(c.get(f"/fitnessage-service/fitnessage/v2/{_iso(end)}"), _iso(end), fetched)
    return [row] if row else []


def fetch_zones(c, start, end, fetched):
    if not _is_last_window(end):
        return []
    payload = c.get("/biometric-service/heartRateZones/v2")
    return [{**importer.hr_zones_row(z, fetched), "source": "api"} for z in payload or [] if isinstance(z, dict)]


def activity_workout_rows(activity_id: int, payload, fetched: str) -> list[dict]:
    rows = []
    for i, w in enumerate(payload if isinstance(payload, list) else []):
        if not isinstance(w, dict):
            continue
        created = w.get("timeCreated")
        rows.append(_api({"activity_id": activity_id, "idx": w.get("index", i), "name": w.get("workoutName"),
                          "sport": w.get("sport"), "phrase": w.get("workoutPhrase"),
                          "steps": json.dumps(w.get("steps") or [], separators=(",", ":")),
                          "created": importer.iso_utc(created) if isinstance(created, (int, float)) else created},
                         w, fetched))
    return rows


def fetch_hydration(c, start, end, fetched):
    rows = []
    for h in c.get(f"/usersummary-service/stats/hydration/daily/{_iso(start)}/{_iso(end)}") or []:
        fields = importer.hydration_fields(h) if isinstance(h, dict) else None
        if fields:
            rows.append(_api({"date": importer.day(h.get("calendarDate")), **fields}, h, fetched))
    return rows


def nutrition_row(n: dict, day: str, fetched: str) -> dict | None:
    """A day's food log; None when nothing was logged."""
    if not isinstance(n, dict):
        return None
    content = n.get("dailyNutritionContent") or {}
    goals = n.get("dailyNutritionGoals") or {}
    meals = []
    for m in n.get("mealDetails") or []:
        if not isinstance(m, dict):
            continue
        part, meal = m.get("mealNutritionContent") or {}, m.get("meal") or {}
        foods = m.get("loggedFoods") or []
        if foods or part.get("calories"):
            meals.append({"meal": meal.get("mealName") or meal.get("defaultMealName"), "kcal": part.get("calories"),
                          "carbs_g": part.get("carbs"), "protein_g": part.get("protein"), "fat_g": part.get("fat"),
                          "foods": len(foods)})
    if not meals and not content.get("calories"):
        return None
    return _api({"date": importer.day(n.get("mealDate")) or day, "kcal": content.get("calories"),
                 "carbs_g": content.get("carbs"), "protein_g": content.get("protein"), "fat_g": content.get("fat"),
                 "goal_kcal": goals.get("adjustedCalories") or goals.get("calories"),
                 "goal_carbs_g": goals.get("adjustedCarbs") or goals.get("carbs"),
                 "goal_protein_g": goals.get("adjustedProtein") or goals.get("protein"),
                 "goal_fat_g": goals.get("adjustedFat") or goals.get("fat"),
                 "meals": json.dumps(meals, separators=(",", ":"))}, n, fetched)


def fetch_nutrition(c, start, end, fetched):
    rows, day = [], start
    while day <= end:
        row = nutrition_row(c.get(f"/nutrition-service/food/logs/{_iso(day)}"), _iso(day), fetched)
        if row:
            rows.append(row)
        day += timedelta(days=1)
    return rows


FETCHERS = {
    "activities": fetch_activities,
    "daily": fetch_daily,
    "sleep": fetch_sleep,
    "hrv": fetch_hrv,
    "vo2max": fetch_vo2max,
    "weight": fetch_weight,
    "body_battery": fetch_body_battery,
    "intraday": fetch_intraday,
    "night": fetch_night,
    "fitness_age": fetch_fitness_age,
    "zones": fetch_zones,
    "hydration": fetch_hydration,
    "nutrition": fetch_nutrition,
}
# A call per day: the first sync of these goes back less far.
FIRST_SYNC = {"nutrition": 14}


# --- syncing ----------------------------------------------------------------------


def sync(cfg, conn, dataset: str, since: date | None = None, force: bool = False) -> dict:
    """Fetch one data set from `since` (or its resume point) through today."""
    today = config.today(cfg)
    state = store.sync_get(conn, dataset)
    now = datetime.now(timezone.utc)
    if not force and state.get("last_attempt"):
        last = datetime.strptime(state["last_attempt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if now - last < timedelta(minutes=cfg.cooldown_minutes):
            return {"dataset": dataset, "result": "skipped: cooldown", "synced_through": state.get("synced_through")}
    c = client(cfg, conn, dataset)
    if c is None:
        return {"dataset": dataset, "result": "skipped: no API key"}
    budget = Budget(conn, cfg)
    if budget.remaining() <= 0:
        return {"dataset": dataset, "result": f"skipped: daily budget of {cfg.daily_budget} calls used"}

    if since is None:
        through = state.get("synced_through")
        since = (date.fromisoformat(through) - timedelta(days=OVERLAP_DAYS) if through
                 else today - timedelta(days=FIRST_SYNC.get(dataset, FIRST_SYNC_DAYS)))
    store.sync_set(conn, dataset, last_attempt=store.utcnow())
    conn.commit()
    fetched = store.utcnow()
    written = 0
    # A call per day for these: short windows, so the budget is checked often.
    window_days = 7 if dataset in ("sleep", "intraday", "night", "nutrition") else WINDOW_DAYS
    try:
        for start, end in windows(since, today, window_days):
            if budget.remaining() <= 0:
                raise api.ApiError(0, f"daily budget of {cfg.daily_budget} calls reached mid-sync")
            rows = FETCHERS[dataset](c, start, end, fetched)
            written += store.upsert(conn, dataset, rows)
            # Complete through the window's end, except today, which is still going.
            done = min(end, today - timedelta(days=1)).isoformat()
            previous = store.sync_get(conn, dataset).get("synced_through")
            store.sync_set(conn, dataset, synced_through=max(done, previous) if previous else done)
            conn.commit()
    except api.ApiError as e:
        store.sync_set(conn, dataset, last_error=f"{store.utcnow()} {e}"[:300])
        conn.commit()
        return {"dataset": dataset, "result": f"error: {e}", "written": written,
                "synced_through": store.sync_get(conn, dataset).get("synced_through")}
    store.sync_set(conn, dataset, last_ok=store.utcnow(), last_error=None)
    conn.commit()
    if dataset == "activities":
        _fetch_detail(cfg, conn, c)
        _fetch_workouts(cfg, conn, c)
    if dataset == "night":
        # Older nights without Garmin's summary get one computed from their readings.
        monitor.backfill_hrv(conn)
        conn.commit()
    return {"dataset": dataset, "result": "ok", "written": written,
            "synced_through": store.sync_get(conn, dataset).get("synced_through")}


WORKOUT_CHECKS_PER_SYNC = 30


def _fetch_workouts(cfg, conn, c) -> None:
    """The structured workout each activity followed, if any: one call per activity not yet checked, newest
    first, back one year, a few per sync within the budget."""
    limit = max(0, min(WORKOUT_CHECKS_PER_SYNC, Budget(conn, cfg).remaining() - 5))
    since = (config.today(cfg) - timedelta(days=365)).isoformat()
    pending = conn.execute(
        "SELECT a.activity_id FROM activities a LEFT JOIN workout_checks w USING (activity_id) "
        "WHERE w.activity_id IS NULL AND COALESCE(a.is_parent, 0) = 0 AND a.date >= ? "
        "ORDER BY a.start_local DESC LIMIT ?", (since, limit)).fetchall()
    fetched = store.utcnow()
    for (activity_id,) in pending:
        try:
            payload = c.get(f"/activity-service/activity/{activity_id}/workouts")
        except api.ApiError as e:
            if e.status != 404:
                return  # tried again on the next sync
            payload = []
        rows = activity_workout_rows(activity_id, payload, fetched)
        store.upsert(conn, "activity_workouts", rows)
        conn.execute("INSERT OR REPLACE INTO workout_checks (activity_id, checked_at, found) VALUES (?, ?, ?)",
                     (activity_id, fetched, len(rows)))
        conn.commit()


def _fetch_detail(cfg, conn, c) -> None:
    """New activities get their workout detail too: one download each, when the FIT SDK is installed."""
    from . import detail, fit
    try:
        fit.sdk()
    except fit.SdkMissing:
        return
    try:
        detail.fetch_new(cfg, conn, c, limit=max(0, min(20, Budget(conn, cfg).remaining() - 5)))
    except (api.ApiError, ValueError, OSError):
        pass  # the summary is in; the detail is tried again on the next sync


def ensure(cfg, conn, datasets, until: date) -> dict:
    """Refresh what a query needs before it reads; returns what happened per data set."""
    report = {}
    today = config.today(cfg)
    now = datetime.now(timezone.utc)
    for dataset in datasets:
        if dataset not in FETCHERS:
            continue
        state = store.sync_get(conn, dataset)
        through = state.get("synced_through")
        if until < today:
            # A past day: complete once synced through it.
            needs = through is None or until.isoformat() > through
        else:
            # Today is never complete: refresh when yesterday is missing, or
            # when the last sync is older than the staleness window.
            yesterday = (today - timedelta(days=1)).isoformat()
            last_ok = state.get("last_ok")
            stale = last_ok is None or now - datetime.strptime(last_ok, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc) > timedelta(minutes=cfg.stale_minutes)
            needs = through is None or through < yesterday or stale
        if not needs:
            report[dataset] = "fresh"
            continue
        result = sync(cfg, conn, dataset)
        report[dataset] = result["result"]
    return report


def auth_check(cfg) -> dict:
    key = config.api_key(cfg)
    if not key:
        return {"ok": False, "error": "no API key", "key_source": None}
    c = api.Client(cfg.api_base, key, cfg.token_cache)
    try:
        c.token(force=True)
        settings = c.get("/userprofile-service/userprofile/settings")
    except api.ApiError as e:
        return {"ok": False, "error": str(e), "key_source": config.key_source(cfg)}
    return {"ok": True, "key_source": config.key_source(cfg),
            "profile_fields": sorted(settings.keys())[:20] if isinstance(settings, dict) else None}
