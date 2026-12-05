"""Load a Garmin bulk export (a folder or its zip) into the store.

The export is Garmin's "Request your data" download. Its JSON files hold the
history; the units differ from the API's: distances and elevations in
centimeters, durations in milliseconds, speeds in cm/ms, activity calories in
kilojoules. Importing again, or a newer export, merges: rows are keyed by
Garmin's own identities.
"""

import fnmatch
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import store

KJ_PER_KCAL = 4.184


class ExportSource:
    """The JSON files of an export, from a folder or a zip."""

    def __init__(self, path: Path):
        self.path = path
        if path.is_dir():
            self._names = [str(p.relative_to(path)) for p in path.rglob("*.json")]
            self._zip = None
        elif zipfile.is_zipfile(path):
            self._zip = zipfile.ZipFile(path)
            self._names = [n for n in self._zip.namelist() if n.endswith(".json")]
        else:
            raise ValueError(f"{path} is neither a folder nor a zip")

    def files(self, pattern: str) -> list[str]:
        return sorted(n for n in self._names if fnmatch.fnmatch(n, "*" + pattern))

    def read(self, name: str):
        if self._zip:
            return json.loads(self._zip.read(name))
        return json.loads((self.path / name).read_text())


def records(obj) -> list:
    """Garmin wraps record lists in one-key objects: [{"x": [...]}] or {"x": [...]}."""
    if isinstance(obj, list):
        out = []
        for item in obj:
            if isinstance(item, dict) and len(item) == 1 and isinstance(next(iter(item.values())), list):
                out.extend(next(iter(item.values())))
            else:
                out.append(item)
        return out
    if isinstance(obj, dict):
        for value in obj.values():
            if isinstance(value, list):
                return value
        return [obj]
    return []


# --- value helpers -------------------------------------------------------------


def iso_utc(ms) -> str | None:
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_wall(ms) -> str | None:
    """Garmin encodes local wall time as if it were a UTC epoch."""
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def day(value) -> str | None:
    """A calendar date from 'YYYY-MM-DD...' text or an epoch in milliseconds."""
    if isinstance(value, str) and len(value) >= 10:
        return value[:10]
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%Y-%m-%d")
    if isinstance(value, list) and len(value) >= 3:  # [year, month, day]
        return f"{value[0]:04d}-{value[1]:02d}-{value[2]:02d}"
    return None


def stamp(value) -> str | None:
    """A timestamp as ISO text, from text or epoch milliseconds."""
    if isinstance(value, str):
        try:  # "Sun Mar 31 09:15:00 GMT 2014", as personal records write it
            return datetime.strptime(value, "%a %b %d %H:%M:%S GMT %Y").strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return value.replace(" ", "T")[:19]
    if isinstance(value, (int, float)):
        return iso_wall(value)
    return None


def utc(text: str | None) -> str | None:
    return text + "Z" if text and not text.endswith("Z") else text


def scale(value, factor):
    return value * factor if isinstance(value, (int, float)) else None


def raw(record) -> str:
    return json.dumps(record, separators=(",", ":"), sort_keys=True)


SPORTS = {
    "run": ("running", "treadmill_running", "trail_running", "track_running", "indoor_running",
            "street_running", "virtual_run", "ultra_run", "obstacle_run"),
    "bike": ("cycling", "road_biking", "indoor_cycling", "virtual_ride", "mountain_biking",
             "gravel_cycling", "cyclocross", "track_cycling", "e_bike_fitness", "recumbent_cycling"),
    "swim": ("lap_swimming", "open_water_swimming", "swimming"),
    "strength": ("strength_training", "indoor_rowing_strength"),
    "multisport": ("multi_sport", "triathlon", "duathlon", "transition_v2", "transition"),
}


def sport_family(type_key: str | None) -> str:
    if not type_key:
        return "other"
    for family, keys in SPORTS.items():
        if type_key in keys:
            return family
    if "run" in type_key:
        return "run"
    if "cycl" in type_key or "bik" in type_key or "ride" in type_key:
        return "bike"
    if "swim" in type_key:
        return "swim"
    if type_key.startswith("transition"):
        return "multisport"
    return "other"


# --- mappers: one export record to one row ---------------------------------------


def activity_row(a: dict, fetched: str) -> dict:
    start_local = iso_wall(a.get("startTimeLocal"))
    type_key = a.get("activityType")
    cadence = a.get("avgDoubleCadence")
    if cadence is None and isinstance(a.get("avgRunCadence"), (int, float)):
        cadence = a["avgRunCadence"] * 2
    row = {
        "activity_id": a.get("activityId"),
        "date": start_local[:10] if start_local else None,
        "start_local": start_local,
        "start_gmt": iso_utc(a.get("startTimeGmt") or a.get("beginTimestamp")),
        "type": type_key,
        "sport": sport_family(type_key),
        "name": a.get("name"),
        "is_parent": 1 if a.get("parent") else 0,
        "parent_id": a.get("parentId"),
        "duration_s": scale(a.get("duration"), 0.001),
        "moving_s": scale(a.get("movingDuration"), 0.001),
        "elapsed_s": scale(a.get("elapsedDuration"), 0.001),
        "distance_m": scale(a.get("distance"), 0.01),
        "avg_speed_mps": scale(a.get("avgSpeed"), 10),
        "max_speed_mps": scale(a.get("maxSpeed"), 10),
        "elevation_gain_m": scale(a.get("elevationGain"), 0.01),
        "elevation_loss_m": scale(a.get("elevationLoss"), 0.01),
        "avg_hr": a.get("avgHr"),
        "max_hr": a.get("maxHr"),
        "min_hr": a.get("minHr"),
        "calories_kcal": scale(a.get("calories"), 1 / KJ_PER_KCAL),
        "aerobic_te": a.get("aerobicTrainingEffect"),
        "anaerobic_te": a.get("anaerobicTrainingEffect"),
        "te_label": a.get("trainingEffectLabel"),
        "training_load": a.get("activityTrainingLoad"),
        "avg_run_cadence_spm": cadence if sport_family(type_key) == "run" else None,
        "avg_bike_cadence_rpm": a.get("avgBikeCadence"),
        "avg_power_w": a.get("avgPower"),
        "norm_power_w": a.get("normPower"),
        "pool_length_m": scale(a.get("poolLength"), 0.01),
        "strokes": a.get("strokes"),
        "avg_swolf": a.get("avgSwolf"),
        "moderate_min": a.get("moderateIntensityMinutes"),
        "vigorous_min": a.get("vigorousIntensityMinutes"),
        "lap_count": a.get("lapCount"),
        "device_id": a.get("deviceId"),
        "location": a.get("locationName"),
        "source": "export", "fetched_at": fetched, "raw": raw(a),
    }
    for i in range(6):
        row[f"hr_z{i}_s"] = scale(a.get(f"hrTimeInZone_{i}"), 0.001)
    return row


def daily_row(u: dict, fetched: str) -> dict:
    stress = {s.get("type"): s for s in (u.get("allDayStress") or {}).get("aggregatorList", []) or []}
    total = stress.get("TOTAL", {})
    bb = {s.get("bodyBatteryStatType"): s.get("statsValue")
          for s in (u.get("bodyBattery") or {}).get("bodyBatteryStatList", []) or []}
    return {
        "date": day(u.get("calendarDate")),
        "steps": u.get("totalSteps"),
        "step_goal": u.get("dailyStepGoal"),
        "distance_m": u.get("totalDistanceMeters"),
        "total_kcal": u.get("totalKilocalories"),
        "active_kcal": u.get("activeKilocalories"),
        "bmr_kcal": u.get("bmrKilocalories"),
        # That day's own resting HR, as the API reports it (restingHeartRate is a 7-day average).
        "resting_hr": u.get("currentDayRestingHeartRate") or u.get("restingHeartRate"),
        "min_hr": u.get("minHeartRate"),
        "max_hr": u.get("maxHeartRate"),
        "moderate_min": u.get("moderateIntensityMinutes"),
        "vigorous_min": u.get("vigorousIntensityMinutes"),
        "floors_up_m": u.get("floorsAscendedInMeters"),
        "stress_avg": total.get("averageStressLevel"),
        "stress_max": total.get("maxStressLevel"),
        "stress_rest_s": total.get("restDuration"),
        "stress_low_s": total.get("lowDuration"),
        "stress_medium_s": total.get("mediumDuration"),
        "stress_high_s": total.get("highDuration"),
        "bb_high": bb.get("HIGHEST"),
        "bb_low": bb.get("LOWEST"),
        "bb_start": bb.get("STARTOFDAY"),
        "bb_end": bb.get("ENDOFDAY"),
        "bb_charged": (u.get("bodyBattery") or {}).get("chargedValue"),
        "bb_drained": (u.get("bodyBattery") or {}).get("drainedValue"),
        "spo2_avg": u.get("averageSpo2Value"),
        "spo2_low": u.get("lowestSpo2Value"),
        "resp_waking_avg": (u.get("respiration") or {}).get("avgWakingRespirationValue"),
        "source": "export", "fetched_at": fetched, "raw": raw(u),
    }


def sleep_row(s: dict, fetched: str) -> dict:
    scores = s.get("sleepScores") or {}
    stages = [s.get(k) for k in ("deepSleepSeconds", "lightSleepSeconds", "remSleepSeconds")]
    naps = s.get("napList") or []
    return {
        "date": day(s.get("calendarDate")),
        "start_gmt": utc(stamp(s.get("sleepStartTimestampGMT"))),
        "end_gmt": utc(stamp(s.get("sleepEndTimestampGMT"))),
        "sleep_s": sum(x for x in stages if isinstance(x, (int, float))) or None,
        "deep_s": s.get("deepSleepSeconds"),
        "light_s": s.get("lightSleepSeconds"),
        "rem_s": s.get("remSleepSeconds"),
        "awake_s": s.get("awakeSleepSeconds"),
        "score": scores.get("overallScore"),
        "quality_score": scores.get("qualityScore"),
        "duration_score": scores.get("durationScore"),
        "recovery_score": scores.get("recoveryScore"),
        "feedback": scores.get("feedback"),
        "avg_respiration": s.get("averageRespiration"),
        "avg_sleep_stress": s.get("avgSleepStress"),
        "awake_count": s.get("awakeCount"),
        "restless_count": s.get("restlessMomentCount"),
        "avg_spo2": (s.get("spo2SleepSummary") or {}).get("averageSPO2"),
        "avg_hr": (s.get("spo2SleepSummary") or {}).get("averageHR"),
        "nap_s": sum(n.get("napTimeSec") or 0 for n in naps) or None,
        "source": "export", "fetched_at": fetched, "raw": raw(s),
    }


def hrv_row(h: dict, fetched: str) -> dict | None:
    """The export keeps overnight HRV among the health-status metrics. Their
    baseline and status are Health Status's, not HRV Status's (the API's), so
    they stay in health_status and are not copied here."""
    for m in h.get("metrics") or []:
        if m.get("type") == "HRV" and m.get("value") is not None:
            return {
                "date": day(h.get("calendarDate")),
                "last_night_avg": m.get("value"),
                "source": "export", "fetched_at": fetched, "raw": raw(m),
            }
    return None


def health_rows(h: dict, fetched: str) -> list[dict]:
    date = day(h.get("calendarDate"))
    return [{
        "date": date,
        "metric": m.get("type"),
        "value": m.get("value"),
        "baseline_low": m.get("baselineLowerLimit"),
        "baseline_high": m.get("baselineUpperLimit"),
        "status": m.get("status"),
        "source": "export", "fetched_at": fetched, "raw": raw(m),
    } for m in h.get("metrics") or [] if m.get("type")]


def readiness_row(r: dict, fetched: str) -> dict:
    return {
        "timestamp": stamp(r.get("timestamp")),
        "date": day(r.get("calendarDate")),
        "context": r.get("inputContext"),
        "score": r.get("score"),
        "level": r.get("level"),
        "feedback": r.get("feedbackShort"),
        "sleep_score": r.get("sleepScore"),
        "recovery_time_min": r.get("recoveryTime"),
        "acute_load": r.get("acuteLoad"),
        "hrv_weekly_avg": r.get("hrvWeeklyAverage"),
        "sleep_factor_pct": r.get("sleepScoreFactorPercent"),
        "recovery_factor_pct": r.get("recoveryTimeFactorPercent"),
        "acwr_factor_pct": r.get("acwrFactorPercent"),
        "hrv_factor_pct": r.get("hrvFactorPercent"),
        "stress_history_factor_pct": r.get("stressHistoryFactorPercent"),
        "sleep_history_factor_pct": r.get("sleepHistoryFactorPercent"),
        "source": "export", "fetched_at": fetched, "raw": raw(r),
    }


def training_status_row(t: dict, fetched: str) -> dict:
    return {
        "timestamp": stamp(t.get("timestamp")),
        "sport": t.get("sport") or "",
        "date": day(t.get("calendarDate")),
        "status": t.get("trainingStatus"),
        "fitness_trend": t.get("fitnessLevelTrend"),
        "feedback": t.get("trainingStatus2FeedbackPhrase"),
        "source": "export", "fetched_at": fetched, "raw": raw(t),
    }


def garmin_load_row(g: dict, fetched: str) -> dict:
    return {
        "timestamp": stamp(g.get("timestamp")),
        "date": day(g.get("calendarDate")),
        "acute": g.get("dailyTrainingLoadAcute"),
        "chronic": g.get("dailyTrainingLoadChronic"),
        "ratio": g.get("dailyAcuteChronicWorkloadRatio"),
        "acwr_percent": g.get("acwrPercent"),
        "acwr_status": g.get("acwrStatus"),
        "source": "export", "fetched_at": fetched, "raw": raw(g),
    }


def vo2max_row(v: dict, fetched: str) -> dict:
    return {
        "date": day(v.get("calendarDate")),
        "sport": v.get("sport") or "",
        "value": v.get("vo2MaxValue"),
        "max_met": v.get("maxMet"),
        "category": v.get("maxMetCategory"),
        "source": "export", "fetched_at": fetched, "raw": raw(v),
    }


def race_row(r: dict, fetched: str) -> dict:
    return {
        "timestamp": stamp(r.get("timestamp")),
        "date": day(r.get("calendarDate")),
        "t5k_s": r.get("raceTime5K"),
        "t10k_s": r.get("raceTime10K"),
        "half_s": r.get("raceTimeHalf"),
        "marathon_s": r.get("raceTimeMarathon"),
        "source": "export", "fetched_at": fetched, "raw": raw(r),
    }


def endurance_row(e: dict, fetched: str) -> dict:
    return {
        "timestamp": stamp(e.get("timestamp")),
        "date": day(e.get("calendarDate")),
        "score": e.get("overallScore"),
        "classification": e.get("classification"),
        "source": "export", "fetched_at": fetched, "raw": raw(e),
    }


def hill_row(h: dict, fetched: str) -> dict:
    return {
        "timestamp": stamp(h.get("timestamp")),
        "date": day(h.get("calendarDate")),
        "overall": h.get("overallScore"),
        "strength": h.get("strengthScore"),
        "endurance": h.get("enduranceScore"),
        "source": "export", "fetched_at": fetched, "raw": raw(h),
    }


def biometrics_row(b: dict, fetched: str) -> dict | None:
    date = day((b.get("metaData") or {}).get("calendarDate"))
    if not date:
        return None
    weight = b.get("weight") if isinstance(b.get("weight"), dict) else {}
    grams = weight.get("weight")
    height = b.get("height")
    return {
        "date": date,
        "vo2max_running": b.get("vo2MaxRunning"),
        "vo2max_cycling": b.get("vo2MaxCycling"),
        "lactate_threshold_hr": b.get("lactateThresholdHearRate"),
        "lactate_threshold_speed": b.get("lactateThresholdSpeed"),
        "weight_kg": grams / 1000 if isinstance(grams, (int, float)) and grams > 1000 else grams,
        "height_cm": height,
        "source": "export", "fetched_at": fetched, "raw": raw(b),
    }


def record_row(p: dict, fetched: str) -> dict:
    return {
        "record_id": p.get("personalRecordId"),
        "type": p.get("personalRecordType"),
        "value": p.get("value"),
        "activity_id": p.get("activityId"),
        "start_gmt": stamp(p.get("prStartTimeGMT")),
        "is_current": 1 if p.get("current") else 0,
        "source": "export", "fetched_at": fetched, "raw": raw(p),
    }


# (table, file pattern, mapper); a mapper returns a row, a list of rows or None.
def acclimation_row(a: dict, fetched: str) -> dict:
    return {
        "date": day(a.get("calendarDate")),
        "heat_pct": a.get("heatAcclimationPercentage"),
        "altitude_acclimation_m": a.get("altitudeAcclimation"),
        "current_altitude_m": a.get("currentAltitude"),
        "source": "export", "fetched_at": fetched, "raw": raw(a),
    }


def _floors(z: dict) -> str:
    floors = [z.get(f"zone{i}Floor") for i in range(1, 8)]
    return json.dumps([f for f in floors if f is not None])


def hr_zones_row(z: dict, fetched: str) -> dict:
    return {
        "kind": "hr", "sport": z.get("sport"), "method": z.get("trainingMethod"),
        "threshold": z.get("lactateThresholdHeartRateUsed"), "max_hr": z.get("maxHeartRateUsed"),
        "resting_hr": z.get("restingHeartRateUsed"), "zone_floors": _floors(z),
        "source": "export", "fetched_at": fetched, "raw": raw(z),
    }


def power_zones_row(z: dict, fetched: str) -> dict:
    return {
        "kind": "power", "sport": z.get("sport"), "method": "FTP", "threshold": z.get("functionalThresholdPower"),
        "zone_floors": _floors(z), "source": "export", "fetched_at": fetched, "raw": raw(z),
    }


def workout_rows(w: dict, fetched: str) -> list[dict]:
    """The workout library and its schedule, which share one file."""
    rows = []
    for x in w.get("workoutList") or []:
        sport = x.get("sportType")
        rows.append({
            "workout_id": x.get("workoutId"), "name": x.get("workoutName"),
            "sport": sport.get("sportTypeKey") if isinstance(sport, dict) else sport,
            "estimated_distance_m": x.get("estimatedDistanceInMeters"), "updated": day(x.get("updatedDate")),
            "steps": json.dumps(x.get("workoutSteps") or [], separators=(",", ":")),
            "source": "export", "fetched_at": fetched, "raw": raw(x),
        })
    return rows


def schedule_rows(w: dict, fetched: str) -> list[dict]:
    return [{"schedule_id": x.get("workoutScheduleId"), "date": day(x.get("calendarDate")),
             "workout_id": x.get("workoutId"), "name": x.get("workoutName"),
             "source": "export", "fetched_at": fetched, "raw": raw(x)}
            for x in w.get("workoutScheduleList") or []]


def event_rows(c: dict, fetched: str) -> list[dict]:
    """Calendar events, with how the owner marked them (primary, training event)."""
    marks = {p.get("eventId"): p for p in c.get("calendarEventsParticipation") or [] if isinstance(p, dict)}
    rows = []
    for e in c.get("calendarEvents") or []:
        mark = marks.get(e.get("eventId"), {})
        rows.append({
            "event_id": e.get("eventId"), "date": day(e.get("date")), "name": e.get("name"),
            "type": e.get("eventType"), "race": int(bool(e.get("race"))) if e.get("race") is not None else None,
            "primary_event": int(bool(mark.get("primary"))) if mark else None,
            "training_event": int(bool(mark.get("trainingEvent"))) if mark else None,
            "location": e.get("location"), "start_time": e.get("startTimeHhMm"),
            "source": "export", "fetched_at": fetched, "raw": raw(e),
        })
    return rows


def hydration_fields(h: dict) -> dict | None:
    """Garmin's daily hydration object, as both the export's daily summary and the API carry it."""
    if not isinstance(h, dict) or (h.get("valueInML") is None and h.get("sweatLossInML") is None):
        return None
    logged = bool(h.get("valueInML")) or bool(h.get("lastEntryTimestampLocal"))
    return {"intake_ml": h.get("valueInML") if logged else None, "goal_ml": h.get("goalInML"),
            "activity_intake_ml": h.get("activityIntakeInML"), "sweat_loss_ml": h.get("sweatLossInML")}


def hydration_row(u: dict, fetched: str) -> dict | None:
    fields = hydration_fields(u.get("hydration"))
    if fields is None:
        return None
    return {"date": day(u.get("calendarDate")), **fields, "source": "export", "fetched_at": fetched,
            "raw": raw(u.get("hydration"))}


def fitness_age_row(f: dict, fetched: str) -> dict:
    return {
        "date": day(f.get("asOfDateGmt")),
        "fitness_age": f.get("currentBioAge"), "chronological_age": f.get("chronologicalAge"),
        "healthy_bmi_fat_age": f.get("healthyBmiFatBioAge"), "healthy_active_age": f.get("healthyActiveBioAge"),
        "healthy_all_age": f.get("healthyAllBioAge"), "vo2max": f.get("biometricVo2Max"),
        "rhr": f.get("rhr"), "bmi": f.get("bmi"), "vigorous_days": f.get("totalVigorousDays"),
        "vigorous_minutes": f.get("totalVigorousIMs"),
        "source": "export", "fetched_at": fetched, "raw": raw(f),
    }


PLAN = (
    ("activities", "DI-Connect-Fitness/*summarizedActivities.json", activity_row),
    ("daily", "DI-Connect-Aggregator/UDSFile_*.json", daily_row),
    ("sleep", "DI-Connect-Wellness/*sleepData.json", sleep_row),
    ("health_status", "DI-Connect-Wellness/*healthStatusData.json", health_rows),
    ("hrv", "DI-Connect-Wellness/*healthStatusData.json", hrv_row),
    ("readiness", "DI-Connect-Metrics/TrainingReadinessDTO_*.json", readiness_row),
    ("training_status", "DI-Connect-Metrics/TrainingHistory_*.json", training_status_row),
    ("garmin_load", "DI-Connect-Metrics/MetricsAcuteTrainingLoad_*.json", garmin_load_row),
    ("vo2max", "DI-Connect-Metrics/MetricsMaxMetData_*.json", vo2max_row),
    ("race_predictions", "DI-Connect-Metrics/RunRacePredictions_*.json", race_row),
    ("endurance_score", "DI-Connect-Metrics/EnduranceScore_*.json", endurance_row),
    ("hill_score", "DI-Connect-Metrics/HillScore_*.json", hill_row),
    ("biometrics", "DI-Connect-Wellness/*userBioMetrics.json", biometrics_row),
    ("personal_records", "DI-Connect-Fitness/*personalRecord.json", record_row),
    ("acclimation", "DI-Connect-Metrics/MetricsHeatAltitudeAcclimation_*.json", acclimation_row),
    ("zones", "DI-Connect-Wellness/*heartRateZones.json", hr_zones_row),
    ("zones", "DI-Connect-Wellness/*powerZones.json", power_zones_row),
    ("workouts", "DI-Connect-Fitness/*_workout.json", workout_rows),
    ("scheduled_workouts", "DI-Connect-Fitness/*_workout.json", schedule_rows),
    ("events", "DI-Connect-User/CalendarItems.json", event_rows),
    ("fitness_age", "DI-Connect-Wellness/*fitnessAgeData.json", fitness_age_row),
    ("hydration", "DI-Connect-Aggregator/UDSFile_*.json", hydration_row),
)


def run(conn, path: Path, dry_run: bool = False, tables: set | None = None) -> dict:
    """The export's summaries into the store; `tables` limits it to those (a catch-up, not recorded as an import)."""
    source = ExportSource(path)
    fetched = store.utcnow()
    summary = {}
    for table, pattern, mapper in PLAN:
        if tables is not None and table not in tables:
            continue
        rows, files = [], source.files(pattern)
        for name in files:
            for rec in records(source.read(name)):
                if not isinstance(rec, dict):
                    continue
                mapped = mapper(rec, fetched)
                for row in mapped if isinstance(mapped, list) else [mapped]:
                    keys, _ = store.TABLES[table]
                    if row and all(row.get(k) not in (None, "") or k == "sport" for k in keys):
                        rows.append(row)
        if not dry_run:
            store.upsert(conn, table, rows)
        dates = sorted(r.get("date") or (r.get("start_gmt") or "")[:10] for r in rows
                       if r.get("date") or r.get("start_gmt"))
        done = summary.get(table, {"files": 0, "records": 0, "from": None, "to": None})
        summary[table] = {"files": done["files"] + len(files), "records": done["records"] + len(rows),
                          "from": min(filter(None, [done["from"], dates[0] if dates else None]), default=None),
                          "to": max(filter(None, [done["to"], dates[-1] if dates else None]), default=None)}
    if tables is not None:
        if not dry_run:
            conn.commit()
        return summary

    # Per-activity VO2max, from its own file, onto the activity.
    vo2 = {}
    for name in source.files("DI-Connect-Metrics/ActivityVo2Max_*.json"):
        for rec in records(source.read(name)):
            if isinstance(rec, dict) and rec.get("activityId") and rec.get("vo2MaxValue"):
                vo2[rec["activityId"]] = rec["vo2MaxValue"]
    if vo2 and not dry_run:
        conn.executemany("UPDATE activities SET vo2max = ? WHERE activity_id = ?",
                         [(v, k) for k, v in vo2.items()])
    # The weekly HRV average comes with the morning readiness score.
    if not dry_run:
        conn.execute(
            "UPDATE hrv SET weekly_avg = (SELECT r.hrv_weekly_avg FROM v_readiness_daily r WHERE r.date = hrv.date) "
            "WHERE source = 'export' AND weekly_avg IS NULL")

    if not dry_run:
        # The API resumes each data set where the export ends; the last day may
        # be partial, so it starts a day earlier.
        for table in store.API_DATASETS:
            last = summary.get(table, {}).get("to")
            if not last:
                continue
            through = (datetime.strptime(last, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
            current = store.sync_get(conn, table).get("synced_through")
            if not current or through > current:
                store.sync_set(conn, table, synced_through=through)
        conn.execute("INSERT INTO imports (path, imported_at, summary) VALUES (?, ?, ?)",
                     (str(path), fetched, json.dumps(summary)))
        conn.commit()
    return summary


def import_all(cfg, conn, path: Path, details: bool = True, snapshot: bool = True) -> dict:
    """A new export, merged in full: a snapshot of the store first, then the
    summaries, the workout detail and the all-day data, and what changed.

    Nothing is deleted. Rows the API brought since the last export are kept
    (an export row never replaces an API row); the export adds what only
    exports carry, and fills the stress, breathing rate and sleep stages the
    API left empty on recent days."""
    from . import backup, detail, fit, monitor
    before = {table: store.date_range(conn, table) for table in store.TABLES}
    out: dict = {"export": str(path)}
    if snapshot and (before["activities"][2] or before["daily"][2]):
        out["snapshot"] = backup.take(cfg)["backup"]
    out["summaries"] = {t: s["records"] for t, s in run(conn, path).items() if s["records"]}
    conn.execute("DELETE FROM meta WHERE key = 'catch_up'")  # a full import loads every table
    conn.commit()
    if details:
        for step, work in (("workout_detail", lambda: detail.import_fit(conn, path)),
                           ("all_day", lambda: monitor.import_monitoring(conn, path, cfg.timezone))):
            try:
                out[step] = work()
            except fit.SdkMissing as e:
                out[step] = f"skipped: {e}"
    changed = {}
    for table, (first, last, count) in ((t, store.date_range(conn, t)) for t in store.TABLES):
        old_first, old_last, old_count = before[table]
        if (last, count) != (old_last, old_count):
            changed[table] = {"records": f"{old_count} -> {count}", "through": f"{old_last} -> {last}"}
    return {"changed": changed, **out}


def looks_like_export(path: Path) -> bool:
    """A Garmin export: a folder or zip holding Garmin's DI_CONNECT tree."""
    if path.is_dir():
        return (path / "DI_CONNECT").is_dir() or any(path.glob("*/DI_CONNECT"))
    if path.suffix.lower() == ".zip" and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            return any("DI_CONNECT/" in name for name in zf.namelist()[:2000])
    return False


def waiting_exports(conn, cfg) -> list[Path]:
    """Exports in the drop folder that were never imported, newest first."""
    folder = cfg.exports_dir
    if not folder or not folder.is_dir():
        return []
    imported = {str(Path(p).resolve()) for (p,) in conn.execute("SELECT path FROM imports") if p}
    found = [p for p in folder.iterdir() if not p.name.startswith(".") and str(p.resolve()) not in imported
             and looks_like_export(p)]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


# New tables an upgrade can fill from records the store already keeps whole, export or no export.
FROM_STORED = {"hydration": ("SELECT raw FROM daily WHERE source = 'export'", hydration_row)}


def _from_stored(conn, table: str) -> int:
    sql, mapper = FROM_STORED[table]
    fetched = store.utcnow()
    rows = [r for r in (mapper(json.loads(raw), fetched) for (raw,) in conn.execute(sql) if raw) if r]
    store.upsert(conn, table, rows)
    return len(rows)


def catch_up(conn) -> dict | None:
    """After an upgrade that brought new export tables: loads them from the export imported last, once.

    Returns what was loaded, what is still pending (the export is no longer
    where it was), or None when nothing is pending."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'catch_up'").fetchone()
    if not row:
        return None
    tables = json.loads(row[0])
    # What the store's own copies of the export's records give, export or no export.
    loaded = {t: _from_stored(conn, t) for t in tables if t in FROM_STORED}
    tables = [t for t in tables if t not in FROM_STORED]
    if not tables:
        conn.execute("DELETE FROM meta WHERE key = 'catch_up'")
        conn.commit()
        return {"loaded": loaded, "from": "the export's records already in the store"}
    last = conn.execute("SELECT path FROM imports ORDER BY id DESC LIMIT 1").fetchone()
    path = Path(last[0]) if last and last[0] else None
    if path is None or not path.exists():
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('catch_up', ?)", (json.dumps(tables),))
        conn.commit()
        return {"pending": tables, "why": f"the export imported last is not at {path}; `garmin import <export>` "
                                          "loads the data this version added"}
    summary = run(conn, path, tables=set(tables))
    conn.execute("DELETE FROM meta WHERE key = 'catch_up'")
    conn.commit()
    return {"loaded": {**loaded, **{t: summary[t]["records"] for t in tables if t in summary}}, "from": str(path)}

