"""Tests on synthetic data only: a miniature export in Garmin's formats, and a
local fake of the Personal API answering with its response shapes.

    python3 -m unittest discover -s tests
"""

import contextlib
import io
import json
import http.client
import re
import os
import sqlite3
import stat
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kata_garmin import (analysis, cli, config, detail, fit, importer, insights, keys, monitor, queries, store,  # noqa: E402
                         sync)

# The tests never read or write this machine's keychain, settings or data folder.
os.environ["GARMIN_KEYCHAIN"] = "off"
_HOME = tempfile.mkdtemp(prefix="kata-garmin-tests-")
os.environ.update(XDG_CONFIG_HOME=f"{_HOME}/config", XDG_DATA_HOME=f"{_HOME}/data")
for _name in ("GARMIN_CONF", "GARMIN_DATA", "GARMIN_STORE"):
    os.environ.pop(_name, None)

MS_DAY = 86_400_000
T0 = 1_763_600_000_000  # 2025-11-20T00:53:20Z


def write(root: Path, rel: str, obj) -> None:
    path = root / "DI_CONNECT" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


def make_export(root: Path) -> None:
    run = {"activityId": 101, "name": "Easy run", "activityType": "running", "startTimeLocal": T0,
           "startTimeGmt": T0 + 3 * 3_600_000, "duration": 3_000_000, "movingDuration": 2_990_000,
           "distance": 1_000_000, "avgSpeed": 0.3333, "maxSpeed": 0.4, "elevationGain": 5_000,
           "avgHr": 140, "maxHr": 160, "calories": 2_510.4, "avgDoubleCadence": 170, "avgRunCadence": 85,
           "activityTrainingLoad": 60, "hrTimeInZone_2": 1_200_000, "deviceId": 1}
    parent = {"activityId": 200, "name": "Race", "activityType": "multi_sport", "startTimeLocal": T0 + MS_DAY,
              "startTimeGmt": T0 + MS_DAY, "duration": 7_200_000, "distance": 4_000_000, "parent": True}
    leg = {"activityId": 201, "name": "Race bike", "activityType": "cycling", "startTimeLocal": T0 + MS_DAY,
           "startTimeGmt": T0 + MS_DAY, "duration": 3_600_000, "distance": 3_000_000, "parentId": 200,
           "avgHr": 150, "maxHr": 170}
    write(root, "DI-Connect-Fitness/user_0_summarizedActivities.json",
          [{"summarizedActivitiesExport": [run, parent, leg]}])
    uds = [{"calendarDate": "2025-11-20", "totalSteps": 9000, "restingHeartRate": 50,
            "currentDayRestingHeartRate": 48, "allDayStress": {"aggregatorList": [
                {"type": "TOTAL", "averageStressLevel": 30, "maxStressLevel": 90, "restDuration": 30000}]},
            "bodyBattery": {"chargedValue": 60, "drainedValue": 55, "bodyBatteryStatList": [
                {"bodyBatteryStatType": "HIGHEST", "statsValue": 95},
                {"bodyBatteryStatType": "LOWEST", "statsValue": 20}]}},
           {"calendarDate": "2025-11-21", "totalSteps": 12000, "currentDayRestingHeartRate": 47,
            "hydration": {"valueInML": 2100, "goalInML": 2500, "sweatLossInML": 650, "activityIntakeInML": 400,
                          "lastEntryTimestampLocal": "2025-11-21T20:00:00.0"}}]
    write(root, "DI-Connect-Aggregator/UDSFile_2025-11-01_2025-12-01.json", uds)
    write(root, "DI-Connect-Wellness/2025-11-01_2025-12-01_1_sleepData.json", [{
        "calendarDate": "2025-11-21", "sleepStartTimestampGMT": "2025-11-21T02:00:00.0",
        "sleepEndTimestampGMT": "2025-11-21T09:30:00.0", "deepSleepSeconds": 5400,
        "lightSleepSeconds": 14400, "remSleepSeconds": 7200, "awakeSleepSeconds": 600,
        "sleepScores": {"overallScore": 84}}])
    write(root, "DI-Connect-Wellness/2025-11-01_2025-12-01_1_healthStatusData.json", [{
        "calendarDate": "2025-11-21", "metrics": [
            {"type": "HRV", "value": 60, "baselineLowerLimit": 50, "baselineUpperLimit": 70, "status": "IN_RANGE"},
            {"type": "HR", "value": 48, "status": "IN_RANGE"}]}])
    write(root, "DI-Connect-Metrics/TrainingReadinessDTO_1_2_3.json", [
        {"calendarDate": "2025-11-21", "timestamp": "2025-11-21T12:00:00.0", "score": 55,
         "inputContext": "UPDATE_REALTIME_VARIABLES", "hrvWeeklyAverage": 59},
        {"calendarDate": "2025-11-21", "timestamp": "2025-11-21T10:00:00.0", "score": 80,
         "inputContext": "AFTER_WAKEUP_RESET", "recoveryTime": 600, "hrvWeeklyAverage": 58}])
    write(root, "DI-Connect-Metrics/MetricsAcuteTrainingLoad_1_2_3.json", [
        {"calendarDate": T0, "timestamp": T0, "dailyTrainingLoadAcute": 300,
         "dailyTrainingLoadChronic": 280, "dailyAcuteChronicWorkloadRatio": 1.1, "acwrStatus": "OPTIMAL"}])
    write(root, "DI-Connect-Metrics/RunRacePredictions_1_2_3.json", [
        {"calendarDate": "2025-11-21", "timestamp": "2025-11-21T10:00:00.0", "raceTime5K": 1400}])
    write(root, "DI-Connect-Fitness/user_personalRecord.json", [{"personalRecords": [
        {"personalRecordId": 9, "activityId": 101, "value": 1500.0, "personalRecordType": "Farthest Run",
         "prStartTimeGMT": "Thu Nov 20 03:53:20 GMT 2025", "current": True}]}])
    write(root, "DI-Connect-Wellness/1_userBioMetrics.json", [
        {"metaData": {"calendarDate": "2025-11-19T00:00:00.0"}, "lactateThresholdHearRate": 165,
         "weight": {"weight": 72000.0}}])
    # Read since schema 5.
    write(root, "DI-Connect-Metrics/MetricsHeatAltitudeAcclimation_20251101_20251201_1.json", [
        {"calendarDate": "2025-11-20", "timestamp": "2025-11-20T08:00:00.0", "heatAcclimationPercentage": 10,
         "altitudeAcclimation": 0, "currentAltitude": 760},
        {"calendarDate": "2025-11-20", "timestamp": "2025-11-20T20:00:00.0", "heatAcclimationPercentage": 15,
         "altitudeAcclimation": 0, "currentAltitude": 760}])
    write(root, "DI-Connect-Wellness/1_heartRateZones.json", [
        {"trainingMethod": "LACTATE_THRESHOLD", "restingHeartRateUsed": 48, "lactateThresholdHeartRateUsed": 165,
         "zone1Floor": 100, "zone2Floor": 120, "zone3Floor": 140, "zone4Floor": 155, "zone5Floor": 165,
         "maxHeartRateUsed": 185, "sport": "DEFAULT"}])
    write(root, "DI-Connect-Wellness/1_powerZones.json", [
        {"sport": "CYCLING", "functionalThresholdPower": 250.0, "zone1Floor": 0.0, "zone2Floor": 138.0,
         "zone3Floor": 188.0, "zone4Floor": 225.0, "zone5Floor": 263.0, "zone6Floor": 300.0, "zone7Floor": 375.0}])
    write(root, "DI-Connect-Fitness/user_workout.json", [{
        "workoutList": [{"workoutId": 5, "workoutName": "Tempo 3x10", "sportType": {"sportTypeKey": "running"},
                         "estimatedDistanceInMeters": 12000.0, "updatedDate": "2025-11-10T10:00:00.0",
                         "workoutSteps": [{"type": "interval"}]}],
        "workoutScheduleList": [
            {"workoutScheduleId": 7, "calendarDate": "2025-11-20", "workoutId": 5, "workoutName": "Tempo 3x10"},
            {"workoutScheduleId": 8, "calendarDate": "2099-01-01", "workoutId": 5, "workoutName": "Tempo 3x10"}]}])
    write(root, "DI-Connect-User/CalendarItems.json", [{
        "calendarEvents": [{"eventId": 3, "date": "2099-03-01", "name": "City Triathlon", "eventType": "multi_sport",
                            "race": True, "location": "Somewhere", "startTimeHhMm": "07:00"}],
        "calendarEventsParticipation": [{"eventId": 3, "primary": True, "trainingEvent": True}]}])
    write(root, "DI-Connect-Wellness/1_fitnessAgeData.json", [
        {"asOfDateGmt": "2025-11-20T00:00:00.0", "currentBioAge": 38.5, "chronologicalAge": 45,
         "healthyActiveBioAge": 36.0, "rhr": 48, "bmi": 22.5}])


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "store" / "store.db"
        self.export = self.root / "export"
        make_export(self.export)
        self.conn = store.connect(self.db)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def one(self, sql, *params):
        return self.conn.execute(sql, params).fetchone()


class ImportTests(StoreCase):
    def test_units_and_flags(self):
        importer.run(self.conn, self.export)
        a = self.one("SELECT * FROM activities WHERE activity_id = 101")
        self.assertAlmostEqual(a["distance_m"], 10_000)
        self.assertAlmostEqual(a["duration_s"], 3_000)
        self.assertAlmostEqual(a["avg_speed_mps"], 3.333, places=3)
        self.assertAlmostEqual(a["calories_kcal"], 600, places=0)
        self.assertAlmostEqual(a["elevation_gain_m"], 50)
        self.assertEqual(a["avg_run_cadence_spm"], 170)
        self.assertAlmostEqual(a["hr_z2_s"], 1_200)
        self.assertEqual((a["sport"], a["date"]), ("run", "2025-11-20"))
        self.assertEqual(self.one("SELECT is_parent FROM activities WHERE activity_id = 200")[0], 1)
        self.assertEqual(self.one("SELECT parent_id FROM activities WHERE activity_id = 201")[0], 200)

    def test_daily_sleep_hrv_and_readiness(self):
        importer.run(self.conn, self.export)
        d = self.one("SELECT * FROM daily WHERE date = '2025-11-20'")
        self.assertEqual((d["resting_hr"], d["stress_avg"], d["bb_high"], d["bb_low"]), (48, 30, 95, 20))
        s = self.one("SELECT * FROM sleep WHERE date = '2025-11-21'")
        self.assertEqual((s["sleep_s"], s["score"], s["start_gmt"]), (27_000, 84, "2025-11-21T02:00:00Z"))
        h = self.one("SELECT * FROM hrv WHERE date = '2025-11-21'")
        self.assertEqual(h["last_night_avg"], 60)
        self.assertIsNone(h["baseline_low"], "Health Status baselines are not HRV Status baselines")
        self.assertEqual(h["weekly_avg"], 58, "the weekly average comes from the morning readiness")
        r = self.one("SELECT score, context FROM v_readiness_daily WHERE date = '2025-11-21'")
        self.assertEqual((r[0], r[1]), (80, "AFTER_WAKEUP_RESET"))
        self.assertEqual(self.one("SELECT date FROM garmin_load")[0], "2025-11-20")
        self.assertEqual(self.one("SELECT start_gmt FROM personal_records")[0], "2025-11-20T03:53:20")
        self.assertEqual(self.one("SELECT weight_kg FROM biometrics")[0], 72)

    def test_reimport_merges_and_seeds_sync(self):
        importer.run(self.conn, self.export)
        before = self.one("SELECT COUNT(*) FROM activities")[0]
        importer.run(self.conn, self.export)
        self.assertEqual(self.one("SELECT COUNT(*) FROM activities")[0], before)
        self.assertEqual(store.sync_get(self.conn, "daily")["synced_through"], "2025-11-20")

    def test_export_never_overwrites_api(self):
        store.upsert(self.conn, "daily", [{"date": "2025-11-20", "steps": 1, "source": "api",
                                           "fetched_at": "x", "raw": "{}"}])
        importer.run(self.conn, self.export)
        self.assertEqual(self.one("SELECT steps FROM daily WHERE date = '2025-11-20'")[0], 1)
        self.assertEqual(self.one("SELECT steps FROM daily WHERE date = '2025-11-21'")[0], 12000)

    def test_zip_export(self):
        import shutil
        archive = shutil.make_archive(str(self.root / "export-zip"), "zip", self.export)
        summary = importer.run(self.conn, Path(archive))
        self.assertEqual(summary["activities"]["records"], 3)


class QueryTests(StoreCase):
    def setUp(self):
        super().setUp()
        importer.run(self.conn, self.export)

    def test_weekly_volume_skips_multisport_parents(self):
        rows = {r["sport"]: r for r in queries.rows(self.conn.execute("SELECT * FROM v_weekly_volume"))}
        self.assertNotIn("multisport", rows)
        self.assertEqual(rows["bike"]["km"], 30.0)
        self.assertEqual(rows["run"]["km"], 10.0)

    def test_load_uses_garmin_load_or_scaled_trimp(self):
        loads, calibration = analysis.activity_loads(self.conn)
        bases = sorted(b for _, _, b in loads)
        self.assertEqual(bases, ["estimated", "garmin"])
        self.assertEqual(calibration["calibrated_on"], 1)
        series, _ = analysis.load_series(self.conn, date(2025, 11, 20), date(2025, 11, 25))
        self.assertEqual(series[0]["load"], 60)
        self.assertGreater(series[-1]["acute"], 0)

    def test_intensity_split(self):
        out = queries.intensity(self.conn, 1, date(2025, 11, 22))
        run = [w for w in out["weeks"] if w["sport"] == "run"][0]
        self.assertEqual(run["zone_minutes"][2], 20)
        self.assertEqual(run["low_pct"], 100)

    def test_activity_shows_legs(self):
        out = queries.activity(self.conn, 200)
        self.assertEqual([leg["activity_id"] for leg in out["legs"]], [201])

    def test_trend(self):
        out = analysis.trend(self.conn, "resting_hr", 4, date(2025, 11, 22))
        self.assertEqual(out["latest"]["value"], 47)

    def test_sql_is_read_only(self):
        self.conn.commit()
        out = queries.sql(self.db, "SELECT COUNT(*) AS n FROM activities")
        self.assertEqual(out["rows"], [{"n": 3}])
        for bad in ("DELETE FROM activities", "SELECT 1; DROP TABLE daily", "PRAGMA writable_schema = 1"):
            with self.assertRaises(ValueError):
                queries.sql(self.db, bad)
        with self.assertRaises(ValueError):
            queries.sql(self.db, "WITH x AS (SELECT 1) DELETE FROM activities")
        self.assertEqual(self.one("SELECT COUNT(*) FROM activities")[0], 3)


class ThresholdTests(StoreCase):
    def setUp(self):
        super().setUp()
        zones = [("hr", "DEFAULT", "LACTATE_THRESHOLD", 165, 185, 45), ("hr", "RUNNING", "HR_MAX", 158, 185, 45),
                 ("power", "RUNNING", "FTP", 300, None, None)]
        for kind, sport, method, threshold, max_hr, resting in zones:
            self.conn.execute("INSERT INTO zones (kind, sport, method, threshold, max_hr, resting_hr, source, "
                              "fetched_at, raw) VALUES (?, ?, ?, ?, ?, ?, 'export', 'x', '{}')",
                              (kind, sport, method, threshold, max_hr, resting))
        sessions = [  # id, date, sport, seconds, avg hr, normalized power, source, power zone 2 (raw units)
            (1, "2025-11-17", "run", 3600, 150, 300, "export", 600_000),
            (2, "2025-11-18", "run", 1800, 150, 300, "api", 600),
            (3, "2025-11-19", "bike", 3600, 165, None, "api", None),
            (4, "2025-11-20", "bike", 1800, 165, None, "api", None)]
        for aid, day, sport, seconds, hr, np, source, pz2 in sessions:
            raw = json.dumps({"powerTimeInZone_2": pz2} if pz2 else {})
            self.conn.execute("INSERT INTO activities (activity_id, date, start_local, sport, type, duration_s, "
                              "avg_hr, norm_power_w, hr_z3_s, source, fetched_at, raw) VALUES "
                              "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'x', ?)",
                              (aid, day, f"{day}T07:00:00", sport, sport, seconds, hr, np, seconds, source, raw))
        self.conn.commit()

    def test_thresholds_prefer_the_zones_trained_by_threshold(self):
        limits = analysis.thresholds(self.conn)
        self.assertEqual((limits["run"]["ftp_w"], limits["run"]["lthr"]), (300, 165), "not HR_MAX's 158")
        self.assertEqual(limits["bike"]["lthr"], 165)
        self.assertNotIn("ftp_w", limits["bike"])

    def test_an_hour_at_threshold_scores_100(self):
        out = queries.intensity(self.conn, 1, date(2025, 11, 21))
        by_id = {x["activity_id"]: x for x in out["sessions"]}
        self.assertEqual((by_id[1]["intensity_factor"], by_id[1]["tss"], by_id[1]["basis"]), (1.0, 100, "power"))
        self.assertEqual((by_id[3]["threshold_hr_pct"], by_id[3]["tss"], by_id[3]["basis"]), (100, 100, "heart rate"))
        self.assertEqual(by_id[4]["tss"], 50)
        weeks = {w["sport"]: w for w in out["weeks"]}
        self.assertEqual((weeks["run"]["tss"], weeks["bike"]["tss"]), (150, 150))
        self.assertEqual(weeks["run"]["power_zone_minutes"][2], 20, "export milliseconds and API seconds")
        self.assertNotIn("power_zone_minutes", weeks["bike"])
        self.assertEqual(analysis.activity_stress(self.conn, 2)["against"], {"ftp_w": 300, "lthr": 165})


class OwnerThresholdTests(ThresholdTests):
    """Thresholds the owner sets: from their date on, ahead of Garmin's zones."""

    def test_a_threshold_applies_from_its_date(self):
        from kata_garmin import thresholds
        thresholds.add(self.conn, "ftp", "run", 330, "2025-11-18", "20-minute test", date(2025, 11, 21))
        out = queries.intensity(self.conn, 1, date(2025, 11, 21))
        by_id = {x["activity_id"]: x for x in out["sessions"]}
        self.assertEqual(by_id[1]["intensity_factor"], 1.0, "the day before: Garmin's 300 W")
        self.assertEqual(by_id[2]["intensity_factor"], round(300 / 330, 2), "from the test on: 330 W")
        self.assertEqual(out["thresholds"]["run"]["owner_set"], {"ftp_w": "2025-11-18"})
        self.assertEqual(analysis.activity_stress(self.conn, 1)["against"]["ftp_w"], 300)

    def test_an_owner_threshold_heart_rate_where_garmin_has_none(self):
        from kata_garmin import thresholds
        self.conn.execute("DELETE FROM zones WHERE kind = 'hr'")
        thresholds.add(self.conn, "lthr", "bike", 160, "2025-11-01", None, date(2025, 11, 21))
        t = analysis.Thresholds(self.conn).at("bike", "2025-11-19")
        self.assertEqual(t["lthr"], 160)
        self.assertIn("resting_hr", t, "resting and max come from the owner's own data")

    def test_values_are_checked_and_listed(self):
        from kata_garmin import thresholds
        today = date(2025, 11, 21)
        for args in (("ftp", "swim", 200), ("css", "run", 90), ("ftp", "bike", 5000), ("vo2", "run", 50)):
            with self.assertRaises(ValueError, msg=args):
                thresholds.add(self.conn, *args, None, None, today)
        with self.assertRaises(ValueError):
            thresholds.add(self.conn, "ftp", "bike", 250, "2025-12-31", None, today)
        row = thresholds.add(self.conn, "css", "swim", 95, None, "CSS test", today)
        listed = thresholds.listing(self.conn)
        self.assertEqual(listed["in_force"]["swim"]["css_s_per_100m"], 95)
        self.assertEqual(listed["set_by_owner"][0]["note"], "CSS test")
        self.assertEqual(thresholds.delete(self.conn, row["threshold_id"])["kind"], "css")
        self.assertIn("thresholds_in_force", queries.fitness(self.conn))
        self.assertIn("records", queries.fitness(self.conn))

    def test_the_tool_records_one(self):
        from kata_garmin import mcp
        args = cli.parser().parse_args(mcp._threshold_argv(
            {"action": "set", "kind": "lthr", "sport": "run", "value": 170, "note": "-chosen by the owner"}))
        self.assertEqual((args.kind, args.sport, args.value, args.note), ("lthr", "run", 170.0, "-chosen by the owner"))
        self.assertEqual(mcp._threshold_argv({"action": "delete", "threshold_id": 4}), ["threshold", "delete", "4"])


class InsightsTests(StoreCase):
    """Signals that line up, and patterns over weeks, on synthetic days."""

    END = date(2025, 6, 30)

    def put(self, table, **row):
        row.setdefault("source", "api")
        row.update(fetched_at="x", raw="{}") if table != "intraday" else row.update(fetched_at="x")
        cols = ", ".join(row)
        self.conn.execute(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({', '.join('?' * len(row))})",
                          tuple(row.values()))

    def baseline(self, days=70):
        for i in range(days, 0, -1):
            d = (self.END - timedelta(days=i)).isoformat()
            wobble = (i % 3) - 1  # -1, 0, 1: a little spread
            self.put("daily", date=d, resting_hr=45 + wobble)
            self.put("hrv", date=d, last_night_avg=55 + 2 * wobble)
            self.put("sleep", date=d, avg_respiration=13 + 0.2 * wobble, avg_sleep_stress=15 + wobble,
                     score=80 + 2 * wobble)

    def night(self, d, rhr=45, hrv=55, resp=13.0, stress=15, score=80):
        self.put("daily", date=d.isoformat(), resting_hr=rhr)
        self.put("hrv", date=d.isoformat(), last_night_avg=hrv)
        self.put("sleep", date=d.isoformat(), avg_respiration=resp, avg_sleep_stress=stress, score=score)

    def test_one_family_off_is_clear_two_watch_three_with_breathing_alert(self):
        self.baseline()
        self.night(self.END - timedelta(days=2), hrv=40, stress=25)  # HRV and its stress: one family
        self.night(self.END - timedelta(days=1), rhr=52, hrv=40)
        self.night(self.END, rhr=53, hrv=40, resp=15.0, score=60)
        self.conn.commit()
        days = insights.signals(self.conn, self.END, 3)["days"]
        self.assertEqual([d["level"] for d in days], ["clear", "watch", "alert"])
        self.assertEqual(days[2]["days_in_a_row"], 2)
        self.assertIn("respiration", days[2]["off"])
        self.assertIn("training", days[2]["reading"], "no load here, so not training")

    def test_three_without_breathing_need_the_day_before(self):
        self.baseline()
        self.night(self.END, rhr=53, hrv=40, score=60)
        self.conn.commit()
        self.assertEqual(insights.signals(self.conn, self.END, 1)["days"][0]["level"], "watch")

    def test_sleep_timing_in_local_time(self):
        for i in range(14):
            d = self.END - timedelta(days=i)
            weekend = d.weekday() >= 5
            start = f"{(d - timedelta(days=1)).isoformat()}T02:00:00Z"  # 23:00 at UTC-3
            end = f"{d.isoformat()}T{'11' if weekend else '09'}:00:00Z"  # 08:00 or 06:00 there
            self.put("sleep", date=d.isoformat(), start_gmt=start, end_gmt=end, sleep_s=7 * 3600, score=80)
        self.conn.commit()
        out = insights.patterns(self.conn, "sleep_timing", 2, self.END, "Etc/GMT+3")  # UTC-3, POSIX sign
        self.assertEqual((out["weekdays"]["bedtime"], out["weekdays"]["wake"], out["weekends"]["wake"]),
                         ("23:00", "06:00", "08:00"))
        self.assertEqual((out["overall"]["bedtime_sd_min"], out["social_jetlag_min"]), (0, 60))

    def test_stress_by_hour(self):
        for i in range(5):
            d = self.END - timedelta(days=i)
            slots = [10] * 288
            slots[14 * 12:15 * 12] = [70] * 12  # 14:00-15:00
            self.put("intraday", date=d.isoformat(), stress=json.dumps(slots))
        self.conn.commit()
        out = insights.patterns(self.conn, "stress_by_hour", 1, self.END, None)
        self.assertEqual(out["days"], 5)
        self.assertEqual(out["hours"][14]["weekdays"] or out["hours"][14]["weekends"], 70)
        self.assertEqual(out["highest_weekday_hours"][0] if out["highest_weekday_hours"] else 14, 14)

    def test_recovery_after_hard_days(self):
        self.baseline(120)
        for i in range(1, 100, 2):  # a session every other day; every eighth day hard
            d = self.END - timedelta(days=i)
            hard = i % 8 == 1
            self.conn.execute("INSERT INTO activities (activity_id, date, start_local, sport, type, duration_s, "
                              "training_load, source, fetched_at, raw) VALUES (?, ?, ?, 'run', 'running', 3600, ?, "
                              "'api', 'x', '{}')", (i, d.isoformat(), f"{d.isoformat()}T07:00:00", 200 if hard else 50))
            if hard:  # the morning after: HRV down
                self.put("hrv", date=(d + timedelta(days=1)).isoformat(), last_night_avg=45)
        self.conn.commit()
        groups = insights.patterns(self.conn, "recovery", 12, self.END, None)["groups"]
        self.assertLess(groups["hard"]["hrv_night1"], -5)
        self.assertGreater(groups["easy"]["hrv_night1"], -3)

    def test_heat_drift_bands(self):
        for i in range(12):
            d = (self.END - timedelta(days=7 * i)).isoformat()
            self.conn.execute("INSERT INTO activities (activity_id, date, start_local, sport, type, duration_s, "
                              "source, fetched_at, raw) VALUES (?, ?, ?, 'run', 'running', 3600, 'api', 'x', '{}')",
                              (500 + i, d, f"{d}T07:00:00"))
            self.conn.execute("INSERT INTO activity_detail (activity_id, decoupling_pct) VALUES (?, ?)",
                              (500 + i, 9.0 if i % 2 else 3.0))
            self.put("acclimation", date=d, heat_pct=0 if i % 2 else 80)
        self.conn.commit()
        run = insights.patterns(self.conn, "heat_drift", 20, self.END, None)["sports"]["run"]
        bands = {b["heat_acclimation"]: b["drift_pct"] for b in run["by_heat_acclimation"]}
        self.assertEqual(bands, {"none": 9.0, "high": 3.0})
        self.assertEqual(run["correlation"], -1.0)


class GoalTests(StoreCase):
    TODAY = date(2025, 11, 22)

    def setUp(self):
        super().setUp()
        from kata_garmin import goals
        self.goals = goals
        self.conn.execute("INSERT INTO events (event_id, date, name, race, primary_event, source, fetched_at, raw) "
                          "VALUES (7, '2026-05-03', 'City Marathon', 1, 1, 'export', 'x', '{}')")
        self.conn.commit()

    def test_add_list_change_and_close(self):
        g = self.goals.add(self.conn, {"name": "Sub 3:30", "date": "2026-05-03", "priority": "a", "sport": "run",
                                       "target": "3:29:59", "notes": "plan in brain: training/marathon-2027; long runs"},
                           self.TODAY)
        self.assertEqual((g["priority"], g["days_to_go"], g["brain_page"]), ("A", 162, "training/marathon-2027"))
        self.goals.update(self.conn, g["goal_id"], {"target": "3:25"}, self.TODAY)
        listed = self.goals.listing(self.conn, self.TODAY)
        self.assertEqual([x["target"] for x in listed["goals"]], ["3:25"])
        self.goals.set_status(self.conn, g["goal_id"], "done", self.TODAY)
        self.assertEqual(self.goals.listing(self.conn, self.TODAY)["goals"], [])
        self.assertEqual(len(self.goals.listing(self.conn, self.TODAY, closed=True)["goals"]), 1)
        self.assertEqual(self.goals.delete(self.conn, g["goal_id"])["name"], "Sub 3:30")

    def test_from_a_calendar_event_and_suggestions(self):
        self.assertEqual([e["event_id"] for e in self.goals.listing(self.conn, self.TODAY)["calendar_suggestions"]], [7])
        g = self.goals.add(self.conn, {"priority": "A"}, self.TODAY, event_id=7)
        self.assertEqual((g["name"], g["date"]), ("City Marathon", "2026-05-03"))
        self.assertEqual(self.goals.listing(self.conn, self.TODAY)["calendar_suggestions"], [], "now a goal")
        plan = queries.plan(self.conn, 14, 14, self.TODAY)
        self.assertEqual(plan["goals"][0]["name"], "City Marathon")

    def test_the_plan_week(self):
        g = self.goals.add(self.conn, {"name": "70.3", "date": "2026-05-09", "start": "2025-12-08"}, self.TODAY)
        self.assertEqual((g["plan_weeks"], "plan_week" in g), (22, False), "before the plan starts, no week yet")
        g = self.goals.listing(self.conn, date(2025, 12, 17))["goals"][0]
        self.assertEqual((g["plan_week"], g["plan_weeks"]), (2, 22))

    def test_bad_values_are_refused(self):
        for fields in ({"name": ""}, {"name": "x", "date": "05/03/2026"}, {"name": "x", "priority": "D"},
                       {"name": "x", "sport": "ski"}, {"name": "x" * 200}):
            with self.assertRaises(ValueError, msg=fields):
                self.goals.add(self.conn, fields, self.TODAY)
        with self.assertRaises(ValueError):
            self.goals.update(self.conn, 99, {"target": "x"}, self.TODAY)

    def test_an_export_leaves_goals_alone(self):
        self.goals.add(self.conn, {"name": "Keep me"}, self.TODAY)
        importer.run(self.conn, self.export)
        self.assertEqual(self.one("SELECT name FROM goals")[0], "Keep me")

    def test_every_client_learns_the_brain_link(self):
        from kata_garmin import mcp
        # Claude Desktop gets no skills, only the tools and these instructions.
        for phrase in ("brain_page", "brain: <page>", "search the memory"):
            self.assertIn(phrase, mcp.INSTRUCTIONS)

    def test_the_tool_keeps_text_as_text(self):
        from kata_garmin import mcp
        argv = mcp._goal_argv({"action": "add", "name": "-5 kg", "notes": "--date is not a flag here"})
        args = cli.parser().parse_args(argv)
        self.assertEqual((args.name, args.notes, args.date), ("-5 kg", "--date is not a flag here", None))
        args = cli.parser().parse_args(mcp._goal_argv({"action": "set", "goal_id": 3, "target": "-2 min"}))
        self.assertEqual((args.goal_id, args.target), (3, "-2 min"))


class ChartTests(StoreCase):
    def setUp(self):
        super().setUp()
        importer.run(self.conn, self.export)

    def test_body_battery_curve_window_and_events(self):
        from kata_garmin import charts
        samples = [[f"2025-11-24T{h:02d}:00:00", 20 + h] for h in range(24)]
        events = [{"type": "SLEEP", "start": "2025-11-23T23:00:00", "end": "2025-11-24T06:00:00", "impact": 50},
                  {"type": "STRESS", "start": "2025-11-24T10:00:00", "end": "2025-11-24T10:30:00", "impact": -3}]
        store.upsert(self.conn, "body_battery", [{"date": "2025-11-24", "samples": json.dumps(samples),
                                                  "events": json.dumps(events), "source": "api",
                                                  "fetched_at": "x", "raw": "{}"}])
        spec = charts.build(self.conn, "body-battery-curve", None, date(2025, 11, 24), "dark", hours=6)
        points = spec["layer"][3]["data"]["values"]
        self.assertEqual((points[0]["t"], points[-1]["t"]), ("2025-11-24T17:00:00", "2025-11-24T23:00:00"))
        self.assertEqual(spec["layer"][0]["data"]["values"], [], "sleep ended before the window; stress is not drawn")
        spec = charts.build(self.conn, "body-battery-curve", None, date(2025, 11, 24), "dark", hours=24)
        self.assertEqual([e["label"] for e in spec["layer"][0]["data"]["values"]], ["Sleep +50"])

    def test_every_preset_builds_a_vega_lite_spec(self):
        from kata_garmin import charts
        for preset in [*charts.BUILDERS, "body-battery-curve", "weekly-volume"]:
            for theme in charts.THEMES:
                spec = charts.build(self.conn, preset, None, date(2025, 11, 22), theme)
                self.assertTrue(spec["$schema"].endswith("vega-lite/v5.json"), preset)
        for preset in ("day", "night"):  # with no readings for the day, too
            for theme in charts.THEMES:
                spec = charts.build(self.conn, preset, None, date(2025, 11, 22), theme)
                self.assertTrue(spec["$schema"].endswith("vega-lite/v5.json"), preset)
                self.assertEqual(spec["config"]["background"], charts.THEMES[theme]["background"])
                json.dumps(spec)  # serializable

    def test_weekly_volume_shows_every_week_and_the_earlier_average(self):
        from kata_garmin import charts
        spec = charts.build(self.conn, "weekly-volume", 21, date(2025, 11, 30), "dark", compare_days=28)
        totals = spec["layer"][1]["data"]["values"]
        self.assertEqual(len(totals), 3, "three calendar weeks, empty ones too")
        self.assertEqual(spec["layer"][-1]["mark"]["type"], "rule")
        self.assertNotIn("encoding", spec, "x per layer: the rule has no week")

    def test_fitness_trend_breaks_lines_at_gaps(self):
        from kata_garmin import charts
        points = [{"date": d, "series": "Running", "value": 50} for d in ("2025-01-01", "2025-01-10", "2025-03-01")]
        self.assertEqual([p["segment"] for p in charts._segments(points)], ["Running-0", "Running-0", "Running-1"])

    def test_kpi_captions_name_what_they_show(self):
        from kata_garmin import charts
        text = json.dumps(charts.build(self.conn, "kpis", None, date(2025, 11, 22), "dark"))
        self.assertNotIn("readiness", text.lower(), "form is not Garmin's readiness")
        self.assertNotIn("optimal", text)

    def test_docs_list_every_preset(self):
        from kata_garmin import charts
        skill = (ROOT / "skills" / "charts" / "SKILL.md").read_text()
        readme = next(line for line in (ROOT / "docs" / "commands.md").read_text().splitlines()
                      if line.startswith("| `chart "))
        for preset in charts.PRESETS:
            self.assertIn(f"| `{preset}` |", skill, f"the charts skill lacks {preset}")
            self.assertIn(f"`{preset}`", readme, f"docs/commands.md's chart line lacks {preset}")

    def test_activity_and_curve_specs(self):
        from kata_garmin import charts
        act = {"name": "Run", "date": "2025-11-20", "type": "running", "sport": "run", "duration_s": 3000,
               "distance_m": 10000, "avg_hr": 140}
        series = [{"min": m, "hr": 140, "speed": 3.3, "pace_min_km": 5.05, "altitude": 900 + m} for m in range(50)]
        spec = charts.activity(act, series, [{"idx": 0, "elapsed_s": 1500}, {"idx": 1, "elapsed_s": 1500}], "dark")
        self.assertEqual(len(spec["vconcat"]), 2, "the elevation strip is there when altitude is")
        json.dumps(spec)
        data = {"kind": "power", "window": {"from": "a", "to": "b", "best": [{"x": 300.0, "value": 250, "date": "d"}]},
                "compare": {"from": "c", "to": "d", "best": [{"x": 300.0, "value": 240, "date": "e"}]}}
        spec = charts.curve(data, "light")
        self.assertEqual([r["x"] for r in spec["data"]["values"]], ["5m", "5m"])

    def test_dates_are_sorted_and_form_is_daily_scale(self):
        from kata_garmin import charts
        spec = charts.build(self.conn, "pmc", 5, date(2025, 11, 22), "dark")
        self.assertEqual(spec["encoding"]["x"]["sort"], {"field": "date", "op": "min"})
        rows = spec["data"]["values"]
        self.assertEqual([r["date"] for r in rows], sorted(r["date"] for r in rows))
        last = rows[-1]
        self.assertAlmostEqual(last["tsb"], round((last["ctl"] - last["atl"]) / 7, 1))

    def test_render_calls_the_renderer_and_keeps_the_spec(self):
        from kata_garmin import charts
        fake = self.root / "fake-vl-convert"
        fake.write_text("#!/bin/sh\n# args: <command> --input SPEC --output OUT ...\ncp \"$3\" \"$5\"\n")
        fake.chmod(0o755)
        out = self.root / "charts" / "pmc.png"
        spec = charts.build(self.conn, "pmc", 5, date(2025, 11, 22), "dark")
        written = charts.render(spec, out, "png", str(fake))
        self.assertEqual(written, out)
        self.assertTrue(out.with_suffix(".vl.json").exists())
        with self.assertRaises(FileNotFoundError):
            charts.render(spec, out, "png", None)
        self.assertTrue(charts.render(spec, out, "spec", None).name.endswith(".vl.json"))


class ReportTests(StoreCase):
    """The week and season reports, drawn by a stand-in for the renderer."""

    def setUp(self):
        super().setUp()
        importer.run(self.conn, self.export)
        self.conn.commit()
        fake = self.root / "fake-vl-convert"
        fake.write_text("""#!/bin/sh
# args: <command> --input SPEC --output OUT ...
case "$1" in
  vl2svg) printf '<?xml version="1.0"?><svg width="860" height="300"><defs><clipPath id="clip1"><rect/></clipPath>'\\
'</defs><g clip-path="url(#clip1)"><rect/></g></svg>' > "$5" ;;
  vl2html) printf '<html><head><script type="text/javascript">window.vegaEmbed = 1;</script></head>'\\
'<body><script type="text/javascript">vegaEmbed();</script></body></html>' > "$5" ;;
  *) cp "$3" "$5" ;;
esac
""")
        fake.chmod(0o755)
        from types import SimpleNamespace
        self.cfg = SimpleNamespace(renderer=str(fake), font_dir=None, charts_dir=self.root / "charts")

    def test_a_week_report_makes_a_card_a_pdf_and_a_page(self):
        from kata_garmin import reports
        files = reports.make(self.conn, self.cfg, "week-report", None, date(2025, 11, 22), "dark")
        self.assertEqual([p.suffix for p in (files["png"], files["pdf"], files["html"])], [".png", ".pdf", ".html"])
        self.assertEqual(files["summary"]["sessions"], {"run": 1, "bike": 1})
        card = json.loads(files["png"].with_suffix(".vl.json").read_text())
        self.assertNotEqual(files["png"].with_suffix(".vl.json"), files["pdf"].with_suffix(".vl.json"))
        self.assertEqual(sum(len(row["hconcat"]) for row in card["vconcat"]), 6)
        page = json.loads(files["pdf"].with_suffix(".vl.json").read_text())
        self.assertEqual(page["resolve"]["scale"]["color"], "independent", "each section keeps its colours")
        self.assertFalse([s for s in page["vconcat"] if "$schema" in s or "config" in s])
        html = files["html"].read_text()
        self.assertEqual(html.count("<section>"), 7)
        self.assertIn('viewBox="0 0 860 300"', html, "pre-drawn, sized by the page")
        self.assertIn("window.vegaEmbed", html, "redrawn interactive where scripts run")
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)), "one page, so every chart's ids are its own")
        self.assertIn('clip-path="url(#s1-clip1)"', html)
        self.assertEqual(files["html"].stat().st_mode & 0o777, 0o600)

    def test_a_season_report_starts_at_the_goal_plan(self):
        from kata_garmin import goals, reports
        goals.add(self.conn, {"name": "Race", "date": "2026-03-01", "priority": "A", "start": "2025-11-10"},
                  date(2025, 11, 22))
        report = reports.season(self.conn, None, date(2025, 11, 22), "dark")
        self.assertEqual(report["summary"]["from"], "2025-10-26", "at least four weeks")
        self.assertIn("plan week 2 of 16", report["subtitle"][0])
        report = reports.season(self.conn, 70, date(2025, 11, 22), "light")
        self.assertEqual(report["summary"]["weeks"], 10)


class DashboardTests(StoreCase):
    """The live dashboard: on this machine only, for the browser holding its link."""

    def setUp(self):
        super().setUp()
        importer.run(self.conn, self.export)
        self.conn.commit()
        fake = self.root / "fake-vl-convert"
        fake.write_text("""#!/bin/sh
case "$1" in
  vl2html) printf '<script type="text/javascript">window.vegaEmbed = 1;</script>'\\
'<script type="text/javascript">vegaEmbed();</script>' > "$5" ;;
  *) printf 'PNGDATA' > "$5" ;;
esac
""")
        fake.chmod(0o755)
        env = {"GARMIN_STORE": str(self.db), "GARMIN_TIMEZONE": "UTC", "GARMIN_RENDERER": str(fake),
               "GARMIN_CHARTS_DIR": str(self.root / "charts"), "GARMIN_ENV_FILE": ""}
        self.saved = {k: os.environ.get(k) for k in [*env, *config.KEY_VARS]}
        os.environ.update(env)
        for k in config.KEY_VARS:
            os.environ.pop(k, None)
        from kata_garmin import dashboard
        self.app = dashboard.Dashboard(config.load(), offline=True)
        self.server = self.app.bind(0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.host = f"127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def get(self, path, cookie=None, host=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        c.request(method, path, headers={"Host": host or self.host, **({"Cookie": cookie} if cookie else {})})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, r, body

    def signed_in(self):
        return self.get(f"/?token={self.app.token}")[1].getheader("Set-Cookie").split(";")[0]

    def test_only_this_machine_and_the_browser_with_the_link(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.get("/")[0], 403, "no link, no page")
        self.assertEqual(self.get("/api/chart?preset=pmc")[0], 403)
        self.assertEqual(self.get("/?token=nope")[0], 403)
        self.assertEqual(self.get(f"/?token={self.app.token}", host="rebound.example")[0], 403, "DNS rebinding")
        status, r, _ = self.get(f"/?token={self.app.token}")
        self.assertEqual((status, r.getheader("Location")), (303, "/"), "the token leaves the address bar")
        self.assertIn("HttpOnly", r.getheader("Set-Cookie"))
        self.assertIn("SameSite=Strict", r.getheader("Set-Cookie"))
        cookie = r.getheader("Set-Cookie").split(";")[0]
        status, r, body = self.get("/", cookie)
        self.assertEqual(status, 200)
        policy = r.getheader("Content-Security-Policy")
        self.assertIn("script-src 'self';", policy)
        self.assertNotIn("unsafe-eval", policy, "the library draws with its interpreter")
        self.assertNotRegex(body.decode(), r'(src|href)="(https?:)?//', "nothing loaded from elsewhere")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertEqual(self.get("/", cookie, host="rebound.example")[0], 403)

    def test_charts_and_workouts_come_from_the_store(self):
        cookie = self.signed_in()
        status, _, body = self.get("/api/chart?preset=pmc&days=28&to=2025-11-22&theme=light", cookie)
        self.assertEqual(status, 200, body)
        out = json.loads(body)
        self.assertTrue(out["spec"])
        self.assertIn("activities", out["as_of"])
        week = json.loads(self.get("/api/week?to=2025-11-22", cookie)[2])
        self.assertEqual(week["summary"]["sessions"], {"run": 1, "bike": 1})
        rows = json.loads(self.get("/api/activities?days=30&to=2025-11-30", cookie)[2])["activities"]
        self.assertLessEqual({"run", "bike"}, {r["sport"] for r in rows})
        runs = json.loads(self.get("/api/activities?days=30&to=2025-11-30&sport=run", cookie)[2])["activities"]
        self.assertEqual({r["sport"] for r in runs}, {"run"})
        status, _, body = self.get("/vega.js", cookie)
        self.assertEqual(status, 200)
        self.assertIn(b"vegaEmbed", body, "the renderer's own library, served from here")

    def test_it_refuses_what_it_does_not_offer(self):
        cookie = self.signed_in()
        for path in ("/api/chart?preset=week-report", "/api/chart?preset=pmc&days=0", "/api/chart?preset=pmc&days=x",
                     "/api/chart?preset=pmc&to=soon", "/api/chart?preset=pmc&theme=neon",
                     "/api/activities?sport=chess", "/api/activity"):
            status, _, body = self.get(path, cookie)
            self.assertEqual(status, 400, path)
            self.assertIn("error", json.loads(body))
        self.assertEqual(self.get("/api/activity?id=999", cookie)[0], 404)
        self.assertEqual(self.get("/../store.db", cookie)[0], 404)
        self.assertEqual(self.get("/api/chart?preset=pmc", cookie, method="POST")[0], 501, "read-only")


class WorkoutDetailTests(StoreCase):
    """The computations behind workout detail, on synthetic samples (no FIT SDK needed)."""

    def test_best_average_and_normalized_power(self):
        from kata_garmin import fit
        power = [100.0] * 600 + [300.0] * 60 + [100.0] * 600
        self.assertEqual(fit.best_average(power, 60), 300)
        self.assertEqual(fit.best_average(power, 5), 300)
        self.assertIsNone(fit.best_average(power[:10], 60))
        steady = [200.0] * 600
        self.assertAlmostEqual(fit.normalized_power(steady), 200)
        self.assertGreater(fit.normalized_power(power), sum(power) / len(power), "surges raise NP above the average")

    def test_per_second_fills_short_gaps_only(self):
        from kata_garmin import fit
        points = [{"t": 0, "power": 100}, {"t": 3, "power": 200}, {"t": 40, "power": 300}]
        series = fit.per_second(points, "power")
        self.assertEqual(series[:4], [100, 100, 100, 200])
        self.assertEqual(series[13:40], [0.0] * 27, "a long gap is a dropout, not carried forward")
        self.assertEqual(len(series), 41)

    def test_fastest_distance(self):
        from kata_garmin import fit
        # 1 km at 5:00/km, then 1 km at 4:00/km.
        points = [{"t": t, "distance": t * (1000 / 300)} for t in range(0, 301)]
        points += [{"t": 300 + t, "distance": 1000 + t * (1000 / 240)} for t in range(1, 241)]
        self.assertAlmostEqual(fit.fastest_distance(points, 1000), 240, delta=1)
        self.assertIsNone(fit.fastest_distance(points, 5000))

    def test_decoupling(self):
        from kata_garmin import fit
        steady = [{"t": t, "speed": 3.0, "hr": 140} for t in range(0, 3601, 5)]
        self.assertEqual(fit.decoupling(steady, "speed")["decoupling_pct"], 0.0)
        drifting = [{"t": t, "speed": 3.0, "hr": 140 if t < 1950 else 154} for t in range(0, 3601, 5)]
        self.assertGreater(fit.decoupling(drifting, "speed")["decoupling_pct"], 5)
        self.assertIsNone(fit.decoupling(steady[:200], "speed"), "too short to judge")

    def test_series_breaks_at_pauses(self):
        points = [{"t": t, "hr": 140, "speed": 3.0} for t in range(0, 120)]
        points += [{"t": t, "hr": 120, "speed": 2.0} for t in range(300, 400)]
        rows = detail.series(points, 10, "run")
        gaps = [r for r in rows if r.get("gap")]
        self.assertEqual(len(gaps), 1)
        self.assertEqual(rows[0]["pace_min_km"], round(1000 / 3.0 / 60, 2))

    def test_detail_written_and_best_of_window(self):
        importer.run(self.conn, self.export)
        result = {"records": 10, "has_power": 1, "has_hr": 1, "norm_power_w": 210.0, "decoupling_pct": 3.2,
                  "efficiency_factor": 1.5, "curves": [("power", 300, 250.0), ("power", 1200, 230.0)],
                  "laps": [{"idx": 0, "duration_s": 600.0, "distance_m": 5000.0}], "lengths": []}
        store.write_detail(self.conn, 101, "test", "export", result)
        store.write_detail(self.conn, 201, "test", "export", {**result, "curves": [("power", 300, 270.0)]})
        store.write_detail(self.conn, 101, "test", "export", result)  # rewriting replaces, never duplicates
        self.assertEqual(self.one("SELECT COUNT(*) FROM laps WHERE activity_id = 101")[0], 1)
        out = detail.curves(self.conn, "power", 30, date(2025, 11, 22))
        best = {b["x"]: (b["value"], b["activity_id"]) for b in out["window"]["best"]}
        self.assertEqual(best[300], (270.0, 201))
        self.assertEqual(best[1200], (230.0, 101))


class NewExportTests(StoreCase):
    """A newer export into a store the API has kept current."""

    def setUp(self):
        super().setUp()
        self.saved = {k: os.environ.get(k) for k in ("GARMIN_STORE", "GARMIN_ENV_FILE", "GARMIN_TIMEZONE",
                                                     "GARMIN_EXPORTS_DIR")}
        os.environ.update(GARMIN_STORE=str(self.db), GARMIN_ENV_FILE="", GARMIN_TIMEZONE="UTC",
                          GARMIN_EXPORTS_DIR=str(self.root / "exports"))

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(list(args))
        return code, json.loads(out.getvalue())

    def test_import_runs_every_step_and_says_what_changed(self):
        code, first = self.cli("import", str(self.export))
        self.assertEqual(code, 0, first)
        self.assertNotIn("snapshot", first, "an empty store needs none")
        self.assertIn("activities", first["changed"])
        self.assertEqual(first["workout_detail"]["files"], 0, "this export holds no original files")
        self.assertIn("all_day", first)
        code, again = self.cli("import", str(self.export))
        self.assertTrue(Path(again["snapshot"]).exists(), "a snapshot first, once there is data")
        self.assertEqual(again["changed"], {}, "the same export changes nothing")
        code, summaries = self.cli("import", str(self.export), "--summaries-only", "--no-snapshot")
        self.assertNotIn("workout_detail", summaries)
        self.assertNotIn("snapshot", summaries)

    def test_existing_detail_points_at_the_newest_export(self):
        from unittest import mock
        importer.run(self.conn, self.export)
        start = self.one("SELECT start_gmt FROM activities WHERE activity_id = 101")[0]
        result = {"records": 1, "has_power": 0, "has_hr": 1, "curves": [], "laps": [], "lengths": []}
        store.write_detail(self.conn, 101, "export:old.zip!a.fit", "export", result)
        self.conn.commit()
        files = {"a.fit": {"file_id_mesgs": [{"type": "activity"}], "session_mesgs": [{"start_time": fts(start[:19])}]}}
        with mock.patch.object(detail, "_uploaded_zips", lambda export: iter([("new.zip", FakeZip(files))])), \
                mock.patch.object(fit, "decode", lambda data: files[data.decode()]):
            counts = detail.import_fit(self.conn, self.export)
            self.assertEqual((counts["repointed"], counts["written"]), (1, 0), "kept, not recomputed")
            self.assertEqual(self.one("SELECT file FROM activity_detail WHERE activity_id = 101")[0], "export:new.zip!a.fit")
            self.assertEqual(detail.import_fit(self.conn, self.export)["repointed"], 0)

    def test_a_waiting_export_is_listed_and_imported_without_a_path(self):
        import shutil
        drop = self.root / "exports"
        shutil.copytree(self.export, drop / "garmin-export-new")
        drop.joinpath("notes.txt").write_text("not an export")
        waiting = queries.status(self.conn, config.load(), None)["export"]["waiting"]
        self.assertEqual(waiting, [str(drop / "garmin-export-new")])
        code, out = self.cli("import")
        self.assertEqual((code, out["export"]), (0, str(drop / "garmin-export-new")), out)
        self.assertNotIn("waiting", queries.status(self.conn, config.load(), None)["export"] or {})
        code, out = self.cli("import")
        self.assertEqual(code, 1)
        self.assertIn("no export waiting", out["error"])

    def test_status_suggests_a_fresh_export_when_the_last_is_old(self):
        importer.run(self.conn, self.export)
        cfg = config.load()
        export = queries.status(self.conn, cfg, None)["export"]
        self.assertTrue(export["fresh_export_suggested"], export)
        self.assertIn("garmin import", export["why"])
        today = config.today(cfg).isoformat()
        self.conn.execute("INSERT INTO readiness (timestamp, date, source, fetched_at, raw) VALUES (?, ?, 'export', 'x', '{}')",
                          (f"{today}T07:00:00", today))
        export = queries.status(self.conn, cfg, None)["export"]
        self.assertEqual((export["days_old"], export["fresh_export_suggested"]), (0, False))


class HrvBackfillTests(StoreCase):
    def night(self, day, values):
        readings = [[f"{day}T0{i // 12}:{(i % 12) * 5:02d}", v] for i, v in enumerate(values)]
        self.conn.execute("INSERT INTO night (date, hrv_readings, source, fetched_at) VALUES (?, ?, 'export', 'x')",
                          (day, json.dumps(readings)))

    def test_computed_only_where_garmin_has_none(self):
        self.night("2023-12-01", [20, 50, 52, 54, 56, 58, 60, 62, 64, 66])
        self.night("2025-10-01", [40, 41, 42])
        self.conn.execute("INSERT INTO hrv (date, last_night_avg, source, fetched_at, raw) "
                          "VALUES ('2025-10-01', 70, 'export', 'x', '{}')")
        self.assertEqual(monitor.backfill_hrv(self.conn), 1)
        row = self.one("SELECT last_night_avg, last_night_high, weekly_avg, source FROM hrv WHERE date = '2023-12-01'")
        self.assertEqual(tuple(row), (58, 66, 58, "computed"), "the lowest tenth left out")
        self.assertEqual(tuple(self.one("SELECT last_night_avg, source FROM hrv WHERE date = '2025-10-01'")),
                         (70, "export"), "Garmin's own summary is never replaced")
        store.upsert(self.conn, "hrv", [{"date": "2023-12-01", "last_night_avg": 61, "source": "export",
                                         "fetched_at": "y", "raw": "{}"}])
        self.assertEqual(self.one("SELECT source FROM hrv WHERE date = '2023-12-01'")[0], "export")
        self.assertEqual(monitor.backfill_hrv(self.conn), 0, "a summary from Garmin replaces a computed one")


class MigrationTests(StoreCase):
    def test_a_step_adds_its_column_once(self):
        from unittest import mock
        self.conn.close()
        with mock.patch.dict(store.MIGRATIONS, {store.SCHEMA_VERSION: [("hrv", "probe_col", "TEXT")]}):
            for _ in range(2):  # the second run finds the column there
                raw = sqlite3.connect(self.db)
                raw.execute(f"PRAGMA user_version = {store.SCHEMA_VERSION - 1}")
                raw.commit()
                raw.close()
                conn = store.connect(self.db)
                self.assertIn("probe_col", store.columns(conn, "hrv"))
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION)
                conn.close()
        self.conn = store.connect(self.db)

    def test_a_schema_8_store_gains_the_goal_start(self):
        self.conn.close()
        raw = sqlite3.connect(self.db)
        raw.execute("ALTER TABLE goals DROP COLUMN start")
        raw.execute("DROP TABLE thresholds")
        raw.execute("PRAGMA user_version = 8")
        raw.commit()
        raw.close()
        self.conn = store.connect(self.db)
        self.assertIn("start", store.columns(self.conn, "goals"))
        self.assertIn("kind", store.columns(self.conn, "thresholds"))


class ExportExtrasTests(StoreCase):
    """Schema 5: acclimation, zones, workouts and their schedule, events, fitness age."""

    def test_a_new_import_loads_them(self):
        importer.run(self.conn, self.export)
        self.conn.commit()
        self.assertEqual(self.one("SELECT heat_pct FROM acclimation WHERE date = '2025-11-20'")[0], 15,
                         "the day's last record")
        zones = {(r["kind"], r["sport"]): r for r in self.conn.execute("SELECT * FROM zones")}
        self.assertEqual((zones[("hr", "DEFAULT")]["threshold"], json.loads(zones[("hr", "DEFAULT")]["zone_floors"])),
                         (165, [100, 120, 140, 155, 165]))
        self.assertEqual((zones[("power", "CYCLING")]["threshold"], len(json.loads(zones[("power", "CYCLING")]["zone_floors"]))),
                         (250, 7))
        self.assertEqual(tuple(self.one("SELECT name, sport, estimated_distance_m FROM workouts")), ("Tempo 3x10", "running", 12000))
        self.assertEqual(self.one("SELECT COUNT(*) FROM scheduled_workouts")[0], 2)
        self.assertEqual(tuple(self.one("SELECT name, race, primary_event FROM events")), ("City Triathlon", 1, 1))
        self.assertEqual(self.one("SELECT fitness_age FROM fitness_age")[0], 38.5)
        self.assertEqual(tuple(self.one("SELECT date, intake_ml, sweat_loss_ml, source FROM hydration")),
                         ("2025-11-21", 2100, 650, "export"), "only the day with hydration data")
        plan = queries.plan(self.conn, 14, 14, date(2025, 11, 21))
        self.assertEqual([d["activity_id"] for d in plan["scheduled"][0]["done"]], [101], "the plan beside what was done")
        self.assertEqual(plan["events"][0]["name"], "City Triathlon")
        fitness = queries.fitness(self.conn)
        self.assertEqual((len(fitness["zones"]), fitness["fitness_age"]["fitness_age"], fitness["upcoming_events"][0]["name"]),
                         (2, 38.5, "City Triathlon"))
        self.assertEqual(analysis.trend(self.conn, "heat_acclimation", 520, date(2025, 11, 22))["latest"]["value"], 15)

    def test_an_upgraded_store_loads_them_on_first_use(self):
        saved = {k: os.environ.get(k) for k in ("GARMIN_STORE", "GARMIN_ENV_FILE", "GARMIN_TIMEZONE")}
        os.environ.update(GARMIN_STORE=str(self.db), GARMIN_ENV_FILE="", GARMIN_TIMEZONE="UTC")
        try:
            importer.run(self.conn, self.export)
            self.conn.commit()

            def as_if_before_schema_5(export_path):
                for table in {t for tables in store.IMPORT_ON_UPGRADE.values() for t in tables}:
                    self.conn.execute(f"DELETE FROM {table}")
                self.conn.execute("UPDATE imports SET path = ?", (export_path,))
                self.conn.execute("PRAGMA user_version = 4")
                self.conn.commit()

            def status():
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), contextlib.redirect_stderr(err):
                    cli.main(["--offline", "status"])
                return json.loads(out.getvalue()), err.getvalue()

            as_if_before_schema_5(str(self.export))
            out, err = status()
            self.assertIn("loaded", err)
            for table in store.IMPORT_ON_UPGRADE[5]:
                self.assertGreater(self.one(f"SELECT COUNT(*) FROM {table}")[0], 0, table)
            self.assertNotIn("pending_upgrade_data", out["export"] or {})
            self.assertNotIn("loaded", status()[1], "once")

            as_if_before_schema_5(str(self.root / "gone"))
            out, _ = status()
            since_4 = [t for v, tables in store.IMPORT_ON_UPGRADE.items() if v > 4 for t in tables]
            from_stored = set(importer.FROM_STORED)
            self.assertEqual(out["export"]["pending_upgrade_data"], sorted(set(since_4) - from_stored))
            self.assertEqual(self.one("SELECT COUNT(*) FROM hydration")[0], 1, "rebuilt from the stored daily records")
            self.assertIn("garmin import", out["export"]["pending_why"])
            importer.import_all(config.load(), self.conn, self.export, details=False, snapshot=False)
            self.assertIsNone(self.one("SELECT value FROM meta WHERE key = 'catch_up'"), "a full import clears it")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class VersionTests(StoreCase):
    def test_a_newer_store_is_refused(self):
        self.conn.execute(f"PRAGMA user_version = {store.SCHEMA_VERSION + 1}")
        self.conn.commit()
        self.conn.close()
        for readonly in (False, True):
            with self.assertRaises(store.NewerStore) as e:
                store.connect(self.db, readonly=readonly)
            self.assertIn("update this copy", str(e.exception))
            self.assertIn("restart", str(e.exception), "a running server may only need a restart")
        self.conn = sqlite3.connect(self.db)  # for tearDown

    def test_status_names_the_copy_and_the_schema(self):
        from kata_garmin import __version__
        out = queries.status(self.conn, config.load(), None)["kata_garmin"]
        self.assertEqual((out["version"], out["schema"]), (__version__, store.SCHEMA_VERSION))
        self.assertTrue(out["build"])


class KeyTests(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.key_file = self.root / "config" / "garmin" / "key"
        self.patches = [mock.patch.object(config, "DEFAULT_KEY_FILE", self.key_file)]
        for p in self.patches:
            p.start()
        self.saved = {k: os.environ.get(k) for k in [*config.KEY_VARS, "GARMIN_KEYCHAIN", "PATH", "FAKE_KEYCHAIN",
                                                     "GARMIN_STORE", "GARMIN_ENV_FILE"]}
        for k in config.KEY_VARS:
            os.environ.pop(k, None)
        os.environ.update({"GARMIN_STORE": str(self.root / "store.db"), "GARMIN_ENV_FILE": ""})

    def tearDown(self):
        for p in self.patches:
            p.stop()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_without_a_keychain_the_key_goes_to_a_private_file(self):
        where = keys.store("  abc.DEF-123=  \n", self.key_file)
        self.assertEqual(where, str(self.key_file))
        self.assertEqual(stat.S_IMODE(self.key_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.key_file.parent.stat().st_mode), 0o700)
        self.assertEqual(config._resolve(config.load()), ("abc.DEF-123=", str(self.key_file)))
        with self.assertRaises(ValueError):
            keys.store("has space", self.key_file)
        self.assertEqual(keys.remove(self.key_file), [str(self.key_file)])
        self.assertEqual(config._resolve(config.load()), (None, None))

    def test_keychain_store_reads_back_and_never_shows_the_key_in_arguments(self):
        from unittest import mock
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "security").write_text("""#!/bin/sh
echo "$@" >> "$FAKE_KEYCHAIN.argv"
case "$1" in
  -i) read -r line; printf '%s' "$line" | sed -E 's/.* -w "([^"]*)".*/\\1/' > "$FAKE_KEYCHAIN" ;;
  find-generic-password) [ -s "$FAKE_KEYCHAIN" ] || exit 44; cat "$FAKE_KEYCHAIN"; echo ;;
  delete-generic-password) [ -f "$FAKE_KEYCHAIN" ] || exit 44; rm "$FAKE_KEYCHAIN" ;;
esac
""")
        (bin_dir / "security").chmod(0o755)
        os.environ.update({"PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_KEYCHAIN": str(self.root / "kc")})
        with mock.patch.object(keys, "keychain", lambda: "macos"):
            self.assertEqual(keys.store("secret-KEY.1", self.key_file), "macOS Keychain")
            self.assertFalse(self.key_file.exists(), "the keychain, not the file")
            self.assertEqual(config._resolve(config.load()), ("secret-KEY.1", "macOS Keychain"))
            self.assertNotIn("secret-KEY.1", (self.root / "kc.argv").read_text())
            os.environ["GARMIN_TOKEN"] = "from-env"
            self.assertEqual(config._resolve(config.load())[1], "environment (GARMIN_TOKEN)", "the environment wins")
            del os.environ["GARMIN_TOKEN"]
            self.assertEqual(keys.remove(self.key_file), ["macOS Keychain"])
            self.assertIsNone(keys.keychain_get())


ROOT = Path(__file__).resolve().parents[1]


class PluginTests(unittest.TestCase):
    """The package as Claude Code and OpenClaw install it."""

    def test_manifests_agree(self):
        from kata_garmin import __version__
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        self.assertEqual(plugin["mcpServers"], "./mcp.json", "not .mcp.json, which Claude Code also reads as a project's")
        self.assertFalse((ROOT / ".mcp.json").exists())
        mcp_conf = json.loads((ROOT / "mcp.json").read_text())
        self.assertEqual(plugin["version"], __version__)
        self.assertEqual([(e["name"], e["source"]) for e in market["plugins"]], [(plugin["name"], "./")])
        self.assertNotIn("version", market["plugins"][0], "one version, in plugin.json")
        server = mcp_conf["mcpServers"]["garmin"]
        self.assertEqual((server["command"], server["args"]), ("python3", ["${CLAUDE_PLUGIN_ROOT}/bin/kata-garmin.py", "mcp"]))
        self.assertNotIn("PYTHONPATH", server.get("env", {}), "OpenClaw drops it from a plugin server")
        for key in plugin["userConfig"]:
            self.assertIn(f"${{user_config.{key}}}", json.dumps(server))

    def test_skills_and_jobs_carry_no_placeholders(self):
        for path in [*ROOT.glob("skills/*/SKILL.md"), *ROOT.glob("openclaw/jobs/*.md")]:
            self.assertNotIn("{{", path.read_text(), path)
        for skill in ROOT.glob("skills/*/SKILL.md"):
            self.assertIn(f"name: {skill.parent.name}\n", skill.read_text(), "the frontmatter names its folder")

    def test_server_starts_as_mcp_json_says(self):
        import subprocess
        server = json.loads((ROOT / "mcp.json").read_text())["mcpServers"]["garmin"]
        with tempfile.TemporaryDirectory() as home:
            # OpenClaw expands the plugin root, leaves user_config as is, passes only a few
            # variables, and never PYTHONPATH; the server starts in some other folder.
            env = dict(server["env"])
            env.update(HOME=home, PATH=os.environ["PATH"], GARMIN_KEYCHAIN="off")
            args = [a.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)) for a in server["args"]]
            messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "status", "arguments": {}}}]
            run = subprocess.run([sys.executable, *args], input="".join(json.dumps(m) + "\n" for m in messages),
                                 capture_output=True, text=True, env=env, cwd=home, timeout=60)
            replies = [json.loads(line) for line in run.stdout.splitlines()]
            self.assertEqual([r["id"] for r in replies], [1, 2], run.stderr[-400:])
            status = json.loads(replies[1]["result"]["content"][0]["text"])
            self.assertEqual(status["api_key"], "not configured", "an unexpanded placeholder is no key")
            self.assertEqual(status["store"], str(Path(home) / ".local/share/kata-garmin/store.db"))


    def test_docs_links_resolve(self):
        import re
        for page in [ROOT / "README.md", *ROOT.glob("docs/*.md")]:
            for target in re.findall(r"\]\(((?!https?:)[^)#]+)\)", page.read_text()):
                self.assertTrue((page.parent / target).exists(), f"{page.name} links to a missing {target}")

    def test_codex_plugin_matches(self):
        from kata_garmin import __version__
        codex = json.loads((ROOT / ".codex-plugin" / "plugin.json").read_text())
        market = json.loads((ROOT / ".agents" / "plugins" / "marketplace.json").read_text())
        self.assertEqual((codex["name"], codex["version"], codex["skills"]), ("kata-garmin", __version__, "./skills/"))
        self.assertEqual([(e["name"], e["source"]) for e in market["plugins"]],
                         [("kata-garmin", {"source": "local", "path": "./"})])
        server = json.loads((ROOT / codex["mcpServers"]).read_text())["mcpServers"]["garmin"]
        self.assertEqual((server["command"], server["args"], server["cwd"]),
                         ("python3", ["./bin/kata-garmin.py", "mcp"], "."), "Codex starts it in the plugin's folder")

    def test_desktop_extension_builds(self):
        import subprocess
        import zipfile
        from kata_garmin import __version__, mcp
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dist" / "x.mcpb"
            # A relative path, as the release workflow passes it, from the folder it is relative to.
            run = subprocess.run([str(ROOT / "build-mcpb.sh"), "dist/x.mcpb"], capture_output=True, text=True,
                                 timeout=120, cwd=tmp)
            self.assertEqual(run.returncode, 0, run.stderr[-400:])
            with zipfile.ZipFile(out) as zf:
                names = set(zf.namelist())
                manifest = json.loads(zf.read("manifest.json"))
                pyproject = zf.read("pyproject.toml").decode()
        self.assertTrue({"bin/kata-garmin.py", "src/kata_garmin/mcp.py", "src/kata_garmin/coach.md", "LICENSE"} <= names)
        self.assertFalse([n for n in names if "__pycache__" in n or n.endswith(".db")])
        self.assertEqual((manifest["version"], manifest["server"]["type"]), (__version__, "uv"))
        self.assertEqual([t["name"] for t in manifest["tools"]], list(mcp.TOOLS))
        self.assertIn('requires-python = ">=3.11"', pyproject)
        self.assertNotIn("build-system", pyproject, "nothing to install but Python")
        self.assertIn("${user_config.api_key}", json.dumps(manifest["server"]))


class UnreachableTests(StoreCase):
    """A folder the app may not read, as macOS keeps an external drive until the owner allows the app."""

    def setUp(self):
        super().setUp()
        if os.geteuid() == 0:
            self.skipTest("root reads any folder")
        self.locked = self.root / "locked"
        self.locked.mkdir()

    def tearDown(self):
        self.locked.chmod(0o755)
        super().tearDown()

    def test_status_reports_an_unreadable_exports_folder(self):
        cfg = config.load()
        cfg = cfg.__class__(**{**cfg.__dict__, "exports_dir": self.locked})
        self.locked.chmod(0)
        out = queries.status(self.conn, cfg, None)
        self.assertIn("exports_dir_unreadable", out["export"])

    def test_an_unreachable_store_says_why(self):
        (self.locked / "store.db").write_bytes(b"")
        self.locked.chmod(0)
        for readonly in (False, True):
            with self.assertRaisesRegex(store.StoreUnreachable, "may not read its folder"):
                store.connect(self.locked / "store.db", readonly=readonly)
        with self.assertRaisesRegex(store.StoreUnreachable, "does not exist"):
            store.connect(self.root / "gone" / "deeper" / "store.db", readonly=True)


class InstallTests(unittest.TestCase):
    """install.sh against a stand-in for Claude Desktop's config."""

    def run_install(self, *args):
        import subprocess
        env = {**os.environ, "CLAUDE_DESKTOP_CONFIG": str(self.config)}
        return subprocess.run([str(ROOT / "install.sh"), *args], capture_output=True, text=True, env=env,
                              cwd=self.root, timeout=300)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "claude_desktop_config.json"
        self.config.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))

    def servers(self):
        return json.loads(self.config.read_text())["mcpServers"]

    def test_desktop_entry_in_and_out(self):
        cli = self.root / "bin" / "garmin"
        run = self.run_install("desktop", str(cli), "--no-fit-sdk")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.servers()["garmin"]["args"], [str(cli), "mcp"])
        run = self.run_install("desktop", "--remove")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(list(self.servers()), ["other"], "only its own entry goes")
        self.assertTrue(cli.exists(), "the CLI stays")

    def test_a_reinstall_without_settings_keeps_the_conf(self):
        cli = self.root / "bin" / "garmin"
        run = self.run_install("cli", str(cli), "--no-fit-sdk", "--store", str(self.root / "s.db"))
        self.assertEqual(run.returncode, 0, run.stderr)
        conf = cli.with_name("garmin.conf")
        self.assertIn("store=", conf.read_text())
        run = self.run_install("cli", str(cli), "--no-fit-sdk")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("store=", conf.read_text(), "the earlier settings stay")
        run = self.run_install("cli", str(cli), "--no-fit-sdk", "--timezone", "UTC")
        self.assertEqual(conf.read_text().count("="), 1, "new settings replace the conf")

    def test_bad_arguments_change_nothing(self):
        for args in (["desktop"], ["cli", "--remove"], ["cli", "-x"], ["cli", "a", "b"]):
            run = self.run_install(*args)
            self.assertNotEqual(run.returncode, 0, args)
            self.assertIn("install:", run.stderr, args)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [self.config.name], "nothing written")


class HardeningTests(StoreCase):
    """Private files, charts kept to their folder and their own data, and the key kept to Garmin."""

    def mode(self, path):
        return path.stat().st_mode & 0o777

    def test_store_and_its_files_are_private(self):
        self.conn.close()
        for p in (self.db, self.db.with_name("store.db-wal")):
            p.touch()
            p.chmod(0o644)
        self.conn = store.connect(self.db)
        self.assertEqual(self.mode(self.db), 0o600)
        self.assertEqual(self.mode(self.db.with_name("store.db-wal")), 0o600)
        fresh = self.root / "new" / "store.db"
        store.connect(fresh).close()
        self.assertEqual((self.mode(fresh), self.mode(fresh.parent)), (0o600, 0o700))

    def test_token_cache_is_tightened_when_rewritten(self):
        from kata_garmin import api
        cache = self.root / ".token.json"
        cache.write_text("{}")
        cache.chmod(0o644)
        client = api.Client("http://127.0.0.1:9", "key", cache)
        client._send = lambda request: b"a.b.c"
        client.token(force=True)
        self.assertEqual(self.mode(cache), 0o600)

    def test_the_key_goes_only_to_garmin(self):
        from kata_garmin import api
        for ok in ("https://personal.connectapi.garmin.com", "https://connectapi.garmin.cn/", "http://127.0.0.1:8080"):
            self.assertTrue(api.checked_base(ok).startswith(("https://", "http://127")))
        for bad in ("http://personal.connectapi.garmin.com", "https://garmin.com.evil.example",
                    "https://example.com", "ftp://127.0.0.1"):
            with self.assertRaises(ValueError, msg=bad):
                api.checked_base(bad)

    def test_render_refuses_paths_and_outside_data(self):
        from kata_garmin import mcp
        inline = {"data": {"values": [{"a": 1}]}, "mark": "bar", "encoding": {"x": {"field": "a"}}}
        cases = {
            "../escape": (inline, "name"),
            "ok": ({"data": {"url": "file:///etc/passwd"}, "mark": "bar"}, "outside"),
            "ok2": ({**inline, "layer": [{"mark": "image", "encoding": {"url": {"value": "https://x/y.png"}}}]},
                    "outside"),
        }
        for name, (spec, problem) in cases.items():
            code, text = mcp.render_spec({"spec": spec, "name": name})
            self.assertEqual(code, 1, name)
            self.assertIn(problem, json.loads(text)["error"], name)
        self.assertFalse((self.root.parent / "escape.png").exists())

    def test_folded_tools(self):
        from kata_garmin import mcp
        names = set(mcp.TOOLS)
        self.assertTrue({"threshold", "goal", "daily", "fitness", "sql"} <= names)
        self.assertFalse({"sleep", "hrv", "readiness", "records", "schema"} & names, "folded into others")
        self.assertEqual(mcp.TOOLS["sql"][3]({}), ["schema"], "sql without a statement lists the tables")

    def test_tools_say_what_they_write(self):
        from kata_garmin import mcp
        notes = {t["name"]: t["annotations"] for t in mcp.tool_list()}
        self.assertFalse(notes["chart"]["readOnlyHint"])
        self.assertFalse(notes["report"]["readOnlyHint"])
        self.assertFalse(notes["render"]["destructiveHint"])
        self.assertTrue(notes["daily"]["readOnlyHint"])
        self.assertFalse(notes["sql"]["openWorldHint"])


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        names = ["GARMIN_STORE", "GARMIN_CONF", "GARMIN_DATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "GARMIN_TIMEZONE"]
        self.saved = {k: os.environ.get(k) for k in names}
        for k in names:
            os.environ.pop(k, None)
        os.environ.update(XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data"))

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_order_placeholders_and_user_conf(self):
        from unittest import mock
        from kata_garmin import setup
        with mock.patch.object(config, "LEGACY_STORE", self.root / "no-legacy" / "store.db"):
            self.assertEqual(config.load().store, self.root / "data" / "kata-garmin" / "store.db")
            os.environ["GARMIN_STORE"] = "${user_config.store}"
            self.assertEqual(config.load().store, self.root / "data" / "kata-garmin" / "store.db",
                             "a placeholder is unset")
            setup.write_conf({"store": str(self.root / "ssd" / "store.db"), "timezone": "Etc/GMT+3"})
            cfg = config.load()
            self.assertEqual((cfg.store, cfg.timezone, cfg.conf_file),
                             (self.root / "ssd" / "store.db", "Etc/GMT+3", config.user_conf()))
            setup.write_conf({"timezone": ""})
            self.assertEqual(config.load().timezone, "", "an empty value removes the key")
            os.environ["GARMIN_STORE"] = str(self.root / "env.db")
            self.assertEqual(config.load().store, self.root / "env.db", "the environment wins")
            other = self.root / "other.conf"
            other.write_text("store=/elsewhere/store.db\n")
            os.environ.update(GARMIN_CONF=str(other))
            del os.environ["GARMIN_STORE"]
            self.assertEqual(config.load().store, Path("/elsewhere/store.db"))

    def test_downloads_are_checked(self):
        from unittest import mock
        from kata_garmin import setup
        import io as _io
        import platform as _platform
        import zipfile as _zipfile
        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("vl-convert", "#!/bin/sh\necho fake\n")
            zf.writestr("LICENSE", "license")
        archive = buf.getvalue()
        key = (_platform.system(), _platform.machine().lower().replace("amd64", "x86_64"))
        good = {key: ("asset.zip", __import__("hashlib").sha256(archive).hexdigest())}
        with mock.patch.object(setup, "_get", lambda url: archive), mock.patch.object(setup, "RENDERERS", good):
            out = setup.install_renderer(self.root / "data")
            self.assertEqual(out["result"], "installed")
            self.assertTrue(os.access(self.root / "data" / "vl-convert", os.X_OK))
            self.assertTrue((self.root / "data" / "vl-convert-licenses" / "LICENSE").exists())
            self.assertEqual(setup.install_renderer(self.root / "data")["result"], "already installed")
        bad = {key: ("asset.zip", "0" * 64)}
        with mock.patch.object(setup, "_get", lambda url: archive), mock.patch.object(setup, "RENDERERS", bad):
            with self.assertRaises(ValueError):
                setup.install_renderer(self.root / "data2")
        with self.assertRaises(ValueError) as e:
            setup.run({}, fit_sdk=True, accept_fit_license=False, renderer=False)
        self.assertIn("--accept-fit-license", str(e.exception))


class BackupTests(StoreCase):
    def setUp(self):
        super().setUp()
        importer.run(self.conn, self.export)
        self.conn.commit()
        os.environ["GARMIN_STORE"] = str(self.db)
        self.cfg = config.load()

    def tearDown(self):
        os.environ.pop("GARMIN_STORE", None)
        super().tearDown()

    def test_take_prune_and_restore(self):
        from kata_garmin import backup
        import time as _time
        first = backup.take(self.cfg, keep=2)
        self.assertTrue(first["backup"].endswith(".db.gz"))
        self.assertEqual(stat.S_IMODE(Path(first["backup"]).stat().st_mode), 0o600)
        for _ in range(2):
            _time.sleep(1.1)  # names have one-second resolution
            last = backup.take(self.cfg, keep=2)
        self.assertEqual(len(backup.snapshots(backup.backups_dir(self.cfg))), 2)
        self.assertIn(Path(first["backup"]).name, last["removed"])
        self.conn.execute("DELETE FROM activities")
        self.conn.commit()
        self.conn.close()
        out = backup.restore(self.cfg, Path(last["backup"]))
        self.assertTrue(Path(out["previous_store_kept_as"]).exists())
        self.conn = store.connect(self.db)
        self.assertEqual(self.one("SELECT COUNT(*) FROM activities")[0], 3, "the snapshot's data is back")

    def test_restore_refuses_a_bad_file(self):
        from kata_garmin import backup
        bad = self.root / "kata-garmin-store-20250101T000000Z.db.gz"
        import gzip as _gzip
        with _gzip.open(bad, "wb") as f:
            f.write(b"not a database at all")
        with self.assertRaises(Exception):
            backup.restore(self.cfg, bad)
        self.assertTrue(self.db.exists(), "a failed restore leaves the store in place")


def fts(iso_utc: str) -> int:
    """A FIT timestamp: seconds since 1989-12-31 UTC."""
    return int(datetime.fromisoformat(iso_utc + "+00:00").timestamp()) - fit.FIT_EPOCH


class FakeZip:
    """Members whose bytes name the decoded messages they stand for."""

    def __init__(self, members):
        self.members = members

    def namelist(self):
        return list(self.members)

    def read(self, member):
        return member.encode()


class MonitoringTests(StoreCase):
    MIDNIGHT = fts("2025-11-20T03:00:00")  # local midnight, UTC-3
    SLEEP = fts("2025-11-21T02:00:00")     # 23:00 local on Nov 20

    def files(self):
        m = self.MIDNIGHT
        wrap = (m + 7200) | 0xFFFF  # a full timestamp just before the low 16 bits wrap
        return {
            "monitoring.fit": {
                "file_id_mesgs": [{"type": "monitoring_b"}],
                "monitoring_info_mesgs": [{"timestamp": m, "local_timestamp": m - 10800}],
                "monitoring_mesgs": [
                    {"timestamp": m + 60, "heart_rate": 50},
                    {"timestamp_16": (m + 120) & 0xFFFF, "heart_rate": 60},
                    {"timestamp_16": (m + 400) & 0xFFFF, "heart_rate": 0},  # no reading
                    {"timestamp": wrap - 15, "heart_rate": 70},
                    {"timestamp_16": (wrap + 600) & 0xFFFF, "heart_rate": 80},  # after the wrap
                ],
                "stress_level_mesgs": [{"stress_level_time": m + 60, "stress_level_value": 20, 3: 80},
                                       {"stress_level_time": m + 240, "stress_level_value": -2, 3: 82}],
                "respiration_rate_mesgs": [{"timestamp": m + 60, "respiration_rate": 14.0},
                                           {"timestamp": m + 180, "respiration_rate": -2.0}],
            },
            "sleep.fit": {
                "file_id_mesgs": [{"type": 49}],
                "event_mesgs": [{"event": 74, "event_type": "start", "timestamp": self.SLEEP},
                                {"event": 74, "event_type": "stop", "timestamp": self.SLEEP + 3 * 3600}],
                # Each level names the minutes up to it.
                "sleep_level_mesgs": [{"timestamp": self.SLEEP + 600, "sleep_level": "light"},
                                      {"timestamp": self.SLEEP + 3600, "sleep_level": "deep"},
                                      {"timestamp": self.SLEEP + 3 * 3600, "sleep_level": "rem"}],
            },
            "hrv.fit": {
                "file_id_mesgs": [{"type": 68}],
                "timestamp_correlation_mesgs": [{"timestamp": self.SLEEP, "local_timestamp": self.SLEEP - 10800}],
                "hrv_value_mesgs": [{"timestamp": self.SLEEP + 3 * 3600, "value": 60.0},
                                    {"timestamp": self.SLEEP + 3 * 3600 - 300, "value": 50.4}],
            },
            "activity.fit": {"file_id_mesgs": [{"type": "activity"}]},
        }

    def run_import(self):
        from unittest import mock
        files = self.files()
        with mock.patch.object(detail, "_uploaded_zips", lambda export: iter([("export", FakeZip(files))])), \
                mock.patch.object(fit, "decode", lambda data: files[data.decode()]):
            return monitor.import_monitoring(self.conn, self.export, "Etc/GMT+3")

    def test_day_grid_from_monitoring_files(self):
        out = self.run_import()
        self.assertEqual((out["monitoring_files"], out["sleep_files"], out["hrv_files"], out["days"], out["nights"]),
                         (1, 1, 1, 1, 1))
        row = self.one("SELECT * FROM intraday WHERE date = '2025-11-20'")
        hr, stress, bb, resp = (json.loads(row[k]) for k in ("hr", "stress", "body_battery", "respiration"))
        wrap_slot = ((self.MIDNIGHT + 7200) | 0xFFFF) - self.MIDNIGHT
        self.assertEqual(hr[0], 55, "the slot's average; a zero is no reading")
        self.assertEqual((hr[(wrap_slot - 15) // 300], hr[(wrap_slot + 600) // 300]), (70, 80),
                         "16-bit timestamps count on past the wrap")
        self.assertEqual((stress[0], bb[0], resp[0]), (20, 81, 14.0), "negative stress and respiration are no reading")
        self.assertEqual(row["source"], "export")
        self.assertEqual(store.sync_get(self.conn, "intraday")["synced_through"], "2025-11-19",
                         "the API resumes a day before the export's last day")

    def test_night_stages_end_at_each_message(self):
        self.run_import()
        n = monitor.night(self.conn, date(2025, 11, 21))
        self.assertEqual([(s["start"][11:], s["end"][11:], s["stage"]) for s in n["stages"]],
                         [("23:00", "23:10", "light"), ("23:10", "00:00", "deep"), ("00:00", "02:00", "rem")])
        self.assertEqual(n["stage_minutes"], {"light": 10, "deep": 50, "rem": 120})
        self.assertEqual([(r["time"], r["ms"]) for r in n["hrv_readings"]["readings"]],
                         [("2025-11-21T01:55", 50), ("2025-11-21T02:00", 60)])

    def test_export_fills_an_api_row_without_replacing_it(self):
        api_hr = json.dumps([90] + [None] * 287)
        self.conn.execute("INSERT INTO intraday (date, hr, source, fetched_at) VALUES ('2025-11-20', ?, 'api', 'x')",
                          (api_hr,))
        self.run_import()
        row = self.one("SELECT * FROM intraday WHERE date = '2025-11-20'")
        self.assertEqual((row["hr"], json.loads(row["stress"])[0], row["source"]), (api_hr, 20, "api"))

    def test_day_query_downsamples_and_fills_body_battery_from_reports(self):
        self.run_import()
        d = monitor.day(self.conn, date(2025, 11, 20), 15)
        self.assertEqual((len(d["rows"]), d["rows"][0]["hr"], d["summary"]["stress"]["avg"]), (96, 55, 20))
        # A day the export does not cover: Body Battery from the API's 15-minute reports, short gaps filled.
        self.conn.execute("INSERT INTO body_battery (date, samples, events, source, fetched_at, raw) "
                          "VALUES ('2025-11-25', ?, '[]', 'api', 'x', '{}')",
                          (json.dumps([["2025-11-25T00:00:00", 40], ["2025-11-25T00:15:00", 46],
                                       ["2025-11-25T02:00:00", 60]]),))
        rows = monitor.day(self.conn, date(2025, 11, 25), 5)["rows"]
        self.assertEqual([r["body_battery"] for r in rows[:4]], [40, 42, 44, 46])
        self.assertIsNone(rows[10]["body_battery"], "a longer gap stays a gap")
        with self.assertRaises(ValueError):
            monitor.day(self.conn, date(2025, 11, 20), 7)

    def test_presets_draw_the_imported_day_and_night(self):
        from kata_garmin import charts
        self.run_import()
        day = charts.build(self.conn, "day", None, date(2025, 11, 20), "dark")
        self.assertEqual(len(day["vconcat"]), 3)
        self.assertIn("sleep shaded", day["title"]["subtitle"])
        night = charts.build(self.conn, "night", None, date(2025, 11, 21), "light")
        self.assertEqual(len(night["vconcat"]), 2)
        self.assertIn("deep 50 min", night["title"]["subtitle"])
        json.dumps(day), json.dumps(night)


class McpTests(StoreCase):
    """The MCP server: the protocol, tools answered by the CLI, charts as images, prompts."""

    def setUp(self):
        super().setUp()
        importer.run(self.conn, self.export)
        self.conn.commit()
        fake = self.root / "fake-vl-convert"
        fake.write_text("#!/bin/sh\nprintf 'PNGDATA' > \"$5\"\n")
        fake.chmod(0o755)
        self.env = {"GARMIN_STORE": str(self.db), "GARMIN_TIMEZONE": "UTC", "GARMIN_RENDERER": str(fake),
                    "GARMIN_CHARTS_DIR": str(self.root / "charts"), "GARMIN_ENV_FILE": ""}
        self.saved = {k: os.environ.get(k) for k in [*self.env, *config.KEY_VARS]}
        os.environ.update(self.env)
        for k in config.KEY_VARS:
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def rpc(self, method, params=None, id_=1):
        from kata_garmin import mcp
        return mcp.handle({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})

    def test_initialize_and_lists(self):
        from kata_garmin import mcp
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "test", "version": "1"}})["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertIn("as_of", init["instructions"])
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"],
                         mcp.PROTOCOL_VERSIONS[0], "an unknown version gets the newest")
        tools = self.rpc("tools/list")["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), len(set(names)))
        for want in ("status", "daily", "day", "night", "chart", "sql"):
            self.assertIn(want, names)
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertTrue(set(t["inputSchema"].get("required", [])) <= set(t["inputSchema"]["properties"]), t["name"])
        self.assertLess(len(json.dumps({"tools": tools})), 9000, "every description goes to the model, every time")
        prompts = self.rpc("prompts/list")["result"]["prompts"]
        self.assertEqual({p["name"] for p in prompts}, {"review", "readiness"})
        text = self.rpc("prompts/get", {"name": "review", "arguments": {"period": "month"}})["result"]
        body = text["messages"][0]["content"]["text"]
        self.assertIn("the last month", body)
        self.assertIn("Principles", body, "the coach's guidance comes with it")
        self.assertNotIn("{{GARMIN}}", body)

    def test_tools_answer_like_the_cli(self):
        result = self.rpc("tools/call", {"name": "status", "arguments": {}})["result"]
        self.assertFalse(result["isError"])
        self.assertIn("activities", json.loads(result["content"][0]["text"])["tables"])
        result = self.rpc("tools/call", {"name": "activities", "arguments": {"from": "2025-11-01", "to": "2025-11-30"}})["result"]
        out = json.loads(result["content"][0]["text"])
        self.assertIn("as_of", out)
        self.assertTrue(out["data"], "the export's activities")
        bad = self.rpc("tools/call", {"name": "activity", "arguments": {"bogus": 1}})["result"]
        self.assertTrue(bad["isError"])
        self.assertIn("missing activity_id", bad["content"][0]["text"])
        failed = self.rpc("tools/call", {"name": "sql", "arguments": {"statement": "DELETE FROM activities"}})["result"]
        self.assertTrue(failed["isError"], "the CLI's own refusal comes back as an error")

    def test_chart_comes_back_as_an_image(self):
        import base64
        result = self.rpc("tools/call", {"name": "chart", "arguments": {"preset": "sleep", "to": "2025-11-22"}})["result"]
        self.assertFalse(result["isError"], result)
        image = result["content"][1]
        self.assertEqual((image["type"], image["mimeType"]), ("image", "image/png"))
        self.assertEqual(base64.b64decode(image["data"]), b"PNGDATA")

    def test_a_report_has_its_own_tool(self):
        import base64
        from kata_garmin import mcp
        self.assertIn("`report`", mcp.INSTRUCTIONS, "named where every client reads it, skills or not")
        presets = mcp.TOOLS["chart"][1]["preset"]["enum"]
        self.assertFalse({"week-report", "season-report"} & set(presets), "one way to a report")
        self.assertEqual(mcp.TOOLS["report"][3]({"period": "season", "to": "2026-03-01"}),
                         ["chart", "season-report", "--to", "2026-03-01"])
        fake = self.root / "fake-report-renderer"
        fake.write_text("""#!/bin/sh
case "$1" in
  vl2svg) printf '<svg width="860" height="300"><rect/></svg>' > "$5" ;;
  vl2html) printf '<script type="text/javascript">window.vegaEmbed = 1;</script>' > "$5" ;;
  *) printf 'PNGDATA' > "$5" ;;
esac
""")
        fake.chmod(0o755)
        os.environ["GARMIN_RENDERER"] = str(fake)
        result = self.rpc("tools/call", {"name": "report", "arguments": {"period": "week", "to": "2025-11-22"}})["result"]
        self.assertFalse(result["isError"], result)
        out = json.loads(result["content"][0]["text"])
        self.assertTrue(out["chart"].endswith("week-report-2025-11-22-card.png"))
        self.assertTrue(out["pdf"].endswith(".pdf") and out["html"].endswith(".html"))
        self.assertEqual(base64.b64decode(result["content"][1]["data"]), b"PNGDATA", "the card, as the image")

    def test_render_draws_a_spec_in_the_house_style(self):
        import base64
        spec = {"mark": "bar", "data": {"values": [{"a": "x", "b": 1}]},
                "encoding": {"x": {"field": "a"}, "y": {"field": "b", "type": "quantitative"}}}
        result = self.rpc("tools/call", {"name": "render", "arguments": {"spec": spec, "name": "test-bars"}})["result"]
        self.assertFalse(result["isError"], result)
        self.assertEqual(base64.b64decode(result["content"][1]["data"]), b"PNGDATA")
        written = json.loads((self.root / "charts" / "test-bars.vl.json").read_text())
        self.assertIn("background", written["config"], "the house theme")
        bad = self.rpc("tools/call", {"name": "render", "arguments": {"spec": "not a spec"}})["result"]
        self.assertTrue(bad["isError"])

    def test_protocol_errors(self):
        from kata_garmin import mcp
        self.assertEqual(self.rpc("tools/call", {"name": "nope"})["error"]["code"], -32602)
        self.assertEqual(self.rpc("resources/read")["error"]["code"], -32601)
        self.assertIsNone(mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(mcp.handle({"jsonrpc": "2.0", "id": 9, "result": {}}))
        self.assertEqual(mcp.handle(["not", "an", "object"])["error"]["code"], -32600)
        out = io.StringIO()
        mcp.serve(io.StringIO('not json\n\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n'), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r.get("error", {}).get("code") for r in replies], [-32700, None])
        self.assertEqual(replies[1], {"jsonrpc": "2.0", "id": 2, "result": {}})

    def test_stdout_carries_only_the_protocol(self):
        import subprocess
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "status", "arguments": {}}},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "chart", "arguments": {"preset": "pmc", "to": "2025-11-22"}}}]
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        run = subprocess.run([sys.executable, "-m", "kata_garmin.cli", "mcp"], input="".join(
            json.dumps(m) + "\n" for m in messages), capture_output=True, text=True, env=env, timeout=60)
        replies = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3], run.stderr[-500:])
        self.assertFalse(replies[2]["result"]["isError"])


# --- the API -------------------------------------------------------------------

TOKEN = "eyJhbGciOiJub25lIn0.eyJleHAiOjQxMDI0NDQ4MDB9.sig"  # exp 2100-01-01


class FakeGarmin(BaseHTTPRequestHandler):
    calls: list = []
    fail_once: set = set()

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        FakeGarmin.calls.append(("POST", self.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "ApiKey test-key":
            return self._send(401, {"error": "bad key"})
        self._send(200, TOKEN, "text/plain")

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        FakeGarmin.calls.append(("GET", url.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"error": "bad token"})
        if url.path in FakeGarmin.fail_once:
            FakeGarmin.fail_once.discard(url.path)
            return self._send(503, {"error": "busy"})
        if url.path.endswith("/activities/search/activities"):
            return self._send(200, [] if int(q.get("start", 0)) else [{
                "activityId": 301, "activityName": "API run", "startTimeLocal": "2025-11-24 07:00:00",
                "startTimeGMT": "2025-11-24 10:00:00", "activityType": {"typeKey": "running"},
                "distance": 8000.0, "duration": 2400.0, "averageSpeed": 3.33, "averageHR": 145.0,
                "calories": 500.0, "activityTrainingLoad": 70.0, "isParent": False}])
        if url.path.endswith("/v2/dailysummaries"):
            return self._send(200, {"data": [{
                "calendarDate": q["startDate"], "movement": {"steps": {"value": 7777, "goal": 8000}},
                "heartRate": {"restingValue": 46}, "stress": {"avgLevel": 25, "restDurationInMillis": 3_600_000},
                "bodyBattery": {"maxValue": 90, "minValue": 15}}]})
        if url.path.endswith("/dailySleepSummariesByDate"):
            return self._send(200, [{"calendarDate": q["startDate"], "sleepTimeSeconds": 25200,
                                     "sleepStartTimestampGMT": 1_763_690_000_000,
                                     "sleepScores": {"overall": {"value": 77}}}])
        if "/hrv-service/hrv/daily/" in url.path:
            first = url.path.rsplit("/", 2)[-2]
            return self._send(200, {"hrvSummaries": [{"calendarDate": first, "lastNightAvg": 61, "weeklyAvg": 60,
                                                      "baseline": {"balancedLow": 52, "balancedUpper": 68},
                                                      "status": "BALANCED"}]})
        if "/maxmet/daily/" in url.path:
            return self._send(200, [{"generic": {"calendarDate": "2025-11-24", "vo2MaxPreciseValue": 52.4}, "cycling": None}])
        if url.path.endswith("/bodyBattery/reports/daily"):
            assert q.get("chunks") == "96", q
            day = q["startDate"]
            return self._send(200, [{
                "date": day, "charged": 60, "drained": 50,
                "startTimestampGMT": f"{day}T03:00:00.0", "startTimestampLocal": f"{day}T00:00:00.0",
                "bodyBatteryValuesArray": [[1_764_000_000_000, 40], [1_764_000_000_000, 44], [1_764_000_900_000, None],
                                           [1_764_001_800_000, 50]],
                "bodyBatteryActivityEvent": [{"eventType": "SLEEP", "eventStartTimeGmt": "2025-11-24T04:00:00.0",
                                              "timezoneOffset": -10_800_000, "durationInMilliseconds": 25_200_000,
                                              "bodyBatteryImpact": 55}]}])
        if url.path.endswith("/wellness/dailyHeartRate"):
            day = q["date"]
            start = int(datetime.fromisoformat(f"{day}T03:00:00+00:00").timestamp() * 1000)  # local midnight, UTC-3
            return self._send(200, {"calendarDate": day, "startTimestampGMT": f"{day}T03:00:00.0",
                                    "startTimestampLocal": f"{day}T00:00:00.0",
                                    "heartRateValues": [[start + 60_000, 50], [start + 180_000, 54],
                                                        [start + 600_000, None], [start + 3_600_000, 61]]})
        if url.path.startswith("/hrv-service/hrv/"):
            day = url.path.rsplit("/", 1)[-1]
            return self._send(200, {"hrvReadings": [
                {"hrvValue": 64, "readingTimeGMT": f"{day}T04:05:00.0", "readingTimeLocal": f"{day}T01:05:00.0"},
                {"hrvValue": 58, "readingTimeGMT": f"{day}T04:00:00.0", "readingTimeLocal": f"{day}T01:00:00.0"}]})
        if url.path.startswith("/usersummary-service/stats/hydration/daily/"):
            first = url.path.split("/")[-2]
            return self._send(200, [{"calendarDate": first, "valueInML": 1800, "goalInML": 2500,
                                     "sweatLossInML": 700, "activityIntakeInML": 500},
                                    {"calendarDate": first[:8] + "01", "sweatLossInML": 300}])  # nothing logged
        if url.path.startswith("/nutrition-service/food/logs/"):
            day = url.path.rsplit("/", 1)[-1]
            if not day.endswith("-15"):
                return self._send(200, {"mealDate": day, "dailyNutritionGoals": {"calories": 2400},
                                        "mealDetails": [], "loggedFoodsWithServingSizes": []})
            return self._send(200, {
                "mealDate": day, "dailyNutritionContent": {"calories": 2300, "carbs": 280, "protein": 120, "fat": 70},
                "dailyNutritionGoals": {"calories": 2400, "adjustedCalories": 2900, "carbs": 300},
                "mealDetails": [{"meal": {"mealName": "Breakfast"}, "loggedFoods": [{"logId": "a"}, {"logId": "b"}],
                                 "mealNutritionContent": {"calories": 600, "carbs": 90, "protein": 25, "fat": 15}},
                                {"meal": {"mealName": "Snacks"}, "loggedFoods": [],
                                 "mealNutritionContent": {"calories": 0}}]})
        if url.path.startswith("/fitnessage-service/fitnessage/v2/"):
            day = url.path.rsplit("/", 1)[-1]
            return self._send(200, {"chronologicalAge": 45, "fitnessAge": 38.2, "lastUpdated": f"{day}T06:00:00.0",
                                    "components": {"rhr": {"value": 48}, "bmi": {"value": 22.5},
                                                   "vigorousDaysAvg": {"value": 3.1}, "vigorousMinutesAvg": 160}})
        if url.path == "/biometric-service/heartRateZones/v2":
            return self._send(200, [{"trainingMethod": "HR_RESERVE", "lactateThresholdHeartRateUsed": 166,
                                     "maxHeartRateUsed": 186, "restingHeartRateUsed": 47, "zone1Floor": 101,
                                     "zone2Floor": 121, "zone3Floor": 141, "zone4Floor": 156, "zone5Floor": 166,
                                     "sport": "DEFAULT"}])
        if url.path.startswith("/activity-service/activity/") and url.path.endswith("/workouts"):
            if "/302/" in url.path:
                return self._send(404, {"error": "no workout"})
            return self._send(200, [{"index": 0, "workoutName": "Base", "sport": "RUNNING", "workoutPhrase": "BASE",
                                     "steps": [{"stepOrder": 1, "targetType": "heart.rate.zone"}],
                                     "timeCreated": 1_764_000_000_000}])
        if "/weight/range/" in url.path:
            return self._send(200, {"dailyWeightSummaries": [{"summaryDate": "2025-11-24", "allWeightMetrics": [
                {"samplePk": 1, "date": 1_763_970_000_000, "calendarDate": "2025-11-24", "weight": 71500.0}]}]})
        self._send(404, {"error": "unknown"})


class ApiCase(StoreCase):
    def setUp(self):
        super().setUp()
        FakeGarmin.calls = []
        FakeGarmin.fail_once = set()
        self.server = HTTPServer(("127.0.0.1", 0), FakeGarmin)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        env = self.root / ".env"
        env.write_text('GARMIN_TOKEN="test-key"\n')
        self.env = {"GARMIN_STORE": str(self.db), "GARMIN_ENV_FILE": str(env),
                    "GARMIN_API_BASE": f"http://127.0.0.1:{self.server.server_port}",
                    "GARMIN_TIMEZONE": "UTC", "GARMIN_COOLDOWN_MINUTES": "15"}
        self.saved = {k: os.environ.get(k) for k in list(self.env) + list(config.KEY_VARS)}
        os.environ.update(self.env)
        for k in config.KEY_VARS:
            os.environ.pop(k, None)
        self.cfg = config.load()

    def tearDown(self):
        self.server.shutdown()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def gets(self):
        return [c for c in FakeGarmin.calls if c[0] == "GET"]


class ApiTests(ApiCase):
    def test_sync_maps_every_dataset(self):
        since = config.today(self.cfg) - timedelta(days=2)
        for dataset in sync.FETCHERS:
            result = sync.sync(self.cfg, self.conn, dataset, since=since, force=True)
            self.assertEqual(result["result"], "ok", (dataset, result))
        a = self.one("SELECT * FROM activities WHERE activity_id = 301")
        self.assertEqual((a["distance_m"], a["duration_s"], a["source"], a["date"]), (8000, 2400, "api", "2025-11-24"))
        d = self.one("SELECT * FROM daily WHERE date = ?", since.isoformat())
        self.assertEqual((d["steps"], d["resting_hr"], d["stress_rest_s"], d["bb_high"]), (7777, 46, 3600, 90))
        self.assertEqual(self.one("SELECT score FROM sleep WHERE date = ?", since.isoformat())[0], 77)
        h = self.one("SELECT * FROM hrv WHERE date = ?", since.isoformat())
        self.assertEqual((h["last_night_avg"], h["baseline_low"], h["status"]), (61, 52, "BALANCED"))
        self.assertEqual(self.one("SELECT value FROM vo2max WHERE sport = 'RUNNING'")[0], 52.4)
        self.assertEqual(self.one("SELECT weight_kg FROM weight")[0], 71.5)
        bb = self.one("SELECT * FROM body_battery WHERE date = ?", since.isoformat())
        samples, events = json.loads(bb["samples"]), json.loads(bb["events"])
        # Same-timestamp readings are averaged, empty ones dropped, times moved to local (UTC-3).
        self.assertEqual(samples, [["2025-11-24T13:00:00", 42.0], ["2025-11-24T13:30:00", 50]])
        self.assertEqual(events, [{"type": "SLEEP", "start": "2025-11-24T01:00:00", "end": "2025-11-24T08:00:00",
                                   "impact": 55}])
        yesterday = (config.today(self.cfg) - timedelta(days=1)).isoformat()
        self.assertEqual(store.sync_get(self.conn, "daily")["synced_through"], yesterday)
        # Heart rate on the 5-minute grid from local midnight; an empty reading is no reading.
        hr = json.loads(self.one("SELECT hr FROM intraday WHERE date = ?", since.isoformat())[0])
        self.assertEqual((len(hr), hr[0], hr[1], hr[2], hr[12]), (288, 52, None, None, 61))
        age = self.one("SELECT date, fitness_age, rhr, vigorous_minutes, source FROM fitness_age")
        self.assertEqual(tuple(age), (config.today(self.cfg).isoformat(), 38.2, 48, 160, "api"))
        zone = self.one("SELECT threshold, method, zone_floors, source FROM zones WHERE kind = 'hr' AND sport = 'DEFAULT'")
        self.assertEqual(tuple(zone), (166, "HR_RESERVE", "[101, 121, 141, 156, 166]", "api"))
        night = json.loads(self.one("SELECT hrv_readings FROM night WHERE date = ?", since.isoformat())[0])
        self.assertEqual(night, [[f"{since.isoformat()}T01:00", 58], [f"{since.isoformat()}T01:05", 64]])

    def test_followed_workouts_are_fetched_once_per_activity(self):
        today = config.today(self.cfg).isoformat()
        for activity_id in (302, 303):
            self.conn.execute("INSERT INTO activities (activity_id, date, start_local, sport, type, duration_s, "
                              "distance_m, source, fetched_at, raw) VALUES (?, ?, ?, 'run', 'running', 1800, 5000, "
                              "'api', 'x', '{}')", (activity_id, today, f"{today}T0{activity_id - 300}:00:00"))
        self.conn.commit()
        client = sync.client(self.cfg, self.conn, "activities")
        sync._fetch_workouts(self.cfg, self.conn, client)
        self.assertEqual(dict(self.conn.execute("SELECT activity_id, found FROM workout_checks").fetchall()),
                         {302: 0, 303: 1}, "a 404 is checked too, with nothing found")
        self.assertEqual(tuple(self.one("SELECT name, phrase FROM activity_workouts WHERE activity_id = 303")),
                         ("Base", "BASE"))
        calls = len(self.gets())
        sync._fetch_workouts(self.cfg, self.conn, client)
        self.assertEqual(len(self.gets()), calls, "nothing asked twice")
        plan = queries.plan(self.conn, 7, 7, config.today(self.cfg))
        self.assertEqual([(w["activity_id"], w["workout"]) for w in plan["workouts_followed"]], [(303, "Base")])
        out = io.StringIO()
        with redirect_stdout(out):
            cli.main(["--offline", "activity", "303"])
        self.assertEqual(json.loads(out.getvalue())["data"]["workout_followed"][0]["steps"][0]["stepOrder"], 1)

    def test_food_and_drink(self):
        client = sync.client(self.cfg, self.conn, "nutrition")
        rows = sync.fetch_nutrition(client, date(2025, 11, 14), date(2025, 11, 16), "x")
        self.assertEqual([r["date"] for r in rows], ["2025-11-15"], "a day with nothing logged is not stored")
        self.assertEqual((rows[0]["kcal"], rows[0]["goal_kcal"], rows[0]["goal_carbs_g"]), (2300, 2900, 300))
        self.assertEqual(json.loads(rows[0]["meals"]), [{"meal": "Breakfast", "kcal": 600, "carbs_g": 90,
                                                          "protein_g": 25, "fat_g": 15, "foods": 2}])
        store.upsert(self.conn, "nutrition", rows)
        drink = sync.fetch_hydration(client, date(2025, 11, 15), date(2025, 11, 16), "x")
        self.assertEqual([(r["date"], r["intake_ml"], r["sweat_loss_ml"]) for r in drink],
                         [("2025-11-15", 1800, 700), ("2025-11-01", None, 300)], "nothing logged: no intake")
        store.upsert(self.conn, "hydration", drink)
        self.conn.execute("INSERT INTO activities (activity_id, date, start_local, sport, type, duration_s, source, "
                          "fetched_at, raw) VALUES (9, '2025-11-15', '2025-11-15T07:00:00', 'run', 'running', 3600, "
                          "'api', 'x', ?)", (json.dumps({"waterEstimated": 812.4}),))
        self.conn.commit()
        out = queries.nutrition(self.conn, "2025-11-14", "2025-11-16")
        self.assertEqual(out["days"][0]["food"]["kcal"], 2300)
        self.assertEqual(out["days"][0]["drink"]["intake_ml"], 1800)
        self.assertEqual(out["sweat_loss_by_session"][0]["sweat_loss_ml"], 812)
        self.assertEqual(queries.activity(self.conn, 9)["sweat_loss_ml"], 812)

    def test_token_cache_is_private_and_holds_no_key(self):
        sync.sync(self.cfg, self.conn, "daily", since=config.today(self.cfg), force=True)
        cache = self.cfg.token_cache
        self.assertEqual(stat.S_IMODE(cache.stat().st_mode), 0o600)
        self.assertNotIn("test-key", cache.read_text())
        posts = [c for c in FakeGarmin.calls if c[0] == "POST"]
        sync.sync(self.cfg, self.conn, "sleep", since=config.today(self.cfg), force=True)
        self.assertEqual(len([c for c in FakeGarmin.calls if c[0] == "POST"]), len(posts), "the token is reused")

    def test_refresh_on_read(self):
        today = config.today(self.cfg)
        store.sync_set(self.conn, "daily", synced_through=(today - timedelta(days=30)).isoformat())
        self.conn.commit()
        old = sync.ensure(self.cfg, self.conn, ["daily"], today - timedelta(days=40))
        self.assertEqual(old, {"daily": "fresh"})
        self.assertEqual(self.gets(), [], "an old question never calls the API")
        new = sync.ensure(self.cfg, self.conn, ["daily"], today)
        self.assertEqual(new, {"daily": "ok"})
        self.assertTrue(self.gets())
        again = sync.ensure(self.cfg, self.conn, ["daily"], today)
        self.assertEqual(again, {"daily": "fresh"}, "just synced, so today is fresh")

    def test_cooldown_and_budget(self):
        today = config.today(self.cfg)
        sync.sync(self.cfg, self.conn, "daily", since=today, force=True)
        self.assertEqual(sync.sync(self.cfg, self.conn, "daily")["result"], "skipped: cooldown")
        os.environ["GARMIN_DAILY_BUDGET"] = "1"
        try:
            cfg = config.load()
            result = sync.sync(cfg, self.conn, "sleep", since=today, force=True)
            self.assertTrue(result["result"].startswith("skipped: daily budget"), result)
        finally:
            os.environ.pop("GARMIN_DAILY_BUDGET")

    def test_retries_a_busy_server(self):
        FakeGarmin.fail_once = {"/usersummary-service/v2/dailysummaries"}
        from kata_garmin import api
        api_sleep = api.time.sleep
        api.time.sleep = lambda s: None
        try:
            result = sync.sync(self.cfg, self.conn, "daily", since=config.today(self.cfg), force=True)
        finally:
            api.time.sleep = api_sleep
        self.assertEqual(result["result"], "ok")

    def test_cli_reads_with_refresh_and_never_prints_the_key(self):
        importer.run(self.conn, self.export)
        recent = (config.today(self.cfg) - timedelta(days=2)).isoformat()
        for dataset in ("daily", "sleep", "hrv"):
            store.sync_set(self.conn, dataset, synced_through=recent)
        self.conn.commit()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["daily", "--days", "3"])
        self.assertEqual(code, 0, out.getvalue())
        payload = json.loads(out.getvalue())
        self.assertIn("as_of", payload)
        self.assertIn("refreshed", payload)
        out = io.StringIO()
        with redirect_stdout(out):
            cli.main(["status"])
        self.assertNotIn("test-key", out.getvalue())
        self.assertIn("GARMIN_TOKEN", json.loads(out.getvalue())["api_key"])

    def test_offline_never_calls(self):
        out = io.StringIO()
        with redirect_stdout(out):
            cli.main(["--offline", "daily", "--days", "3"])
        self.assertEqual(FakeGarmin.calls, [])


if __name__ == "__main__":
    unittest.main()
