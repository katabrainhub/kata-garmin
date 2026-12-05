"""The answers: each function reads the store and returns plain data."""

import json
import sqlite3
import time
from datetime import date, timedelta

from . import __version__, analysis, build, config, goals, store, thresholds


def as_of(conn, datasets) -> dict:
    """Per data set: the newest date stored, and the last successful API sync."""
    out = {}
    for name in datasets:
        _, last, count = store.date_range(conn, name)
        state = store.sync_get(conn, name)
        out[name] = {"data_through": last, "records": count, "last_sync": state.get("last_ok")}
    return out


def rows(cursor) -> list[dict]:
    return [dict(r) for r in cursor.fetchall()]


STALE_EXPORT_DAYS = 60


def status(conn, cfg, key_source) -> dict:
    tables = {}
    for name in store.TABLES:
        first, last, count = store.date_range(conn, name)
        tables[name] = {"records": count, "from": first, "to": last,
                        "refresh": "api" if name in store.API_DATASETS else "export only"}
    sync = {r["dataset"]: {k: r[k] for k in ("synced_through", "last_ok", "last_error", "calls_today")}
            for r in conn.execute("SELECT * FROM sync_state")}
    imports = rows(conn.execute("SELECT path, imported_at FROM imports ORDER BY id DESC LIMIT 3"))
    # What only exports bring stops at the last export: how old that is, from
    # measured data only (plans, events and settings carry future or no dates).
    measured = [t for t in store.EXPORT_ONLY if t not in ("zones", "workouts", "scheduled_workouts", "events")]
    through = max((tables[t]["to"] for t in measured if tables.get(t, {}).get("to")), default=None)
    if through:
        through = min(through, config.today(cfg).isoformat())
    export = None
    if through:
        age = (config.today(cfg) - date.fromisoformat(through)).days
        export = {"data_through": through, "days_old": age, "fresh_export_suggested": age > STALE_EXPORT_DAYS}
        if age > STALE_EXPORT_DAYS:
            export["why"] = (f"the last export ends {age} days ago: stress, breathing rate, sleep stages, readiness, "
                             "training status and race predictions stop there; a fresh export brings them up to "
                             "date (garmin import <path>)")
    empty = tables["activities"]["records"] == 0 and tables["daily"]["records"] == 0
    if empty:
        step = "the store is empty: ask the owner for their Garmin export (folder or zip), then run `import <path>`"
    elif not key_source:
        step = "no API key: answers stop at the export's last day; the owner can add one (see the skill)"
    else:
        step = "ready"
    from . import importer
    try:
        waiting = importer.waiting_exports(conn, cfg)
    except OSError as e:
        waiting = []
        export = {**(export or {}), "exports_dir_unreadable": f"{cfg.exports_dir}: {e.strerror}; on macOS, allow "
                  "this app in System Settings, Privacy & Security, Files and Folders"}
    if waiting:
        export = {**(export or {}), "waiting": [str(p) for p in waiting],
                  "waiting_why": f"a new export is waiting in {cfg.exports_dir}: `garmin import` loads it"}
    catch_up = conn.execute("SELECT value FROM meta WHERE key = 'catch_up'").fetchone()
    if catch_up:
        export = {**(export or {}), "pending_upgrade_data": json.loads(catch_up[0]),
                  "pending_why": "this version added data the export imported last could not supply here; "
                                 "the next `garmin import <export>` loads it"}
    return {"kata_garmin": {"version": __version__, "build": build(),
                            "schema": conn.execute("PRAGMA user_version").fetchone()[0]},
            "store": str(cfg.store), "conf": str(cfg.conf_file) if cfg.conf_file else None,
            "api_key": key_source or "not configured", "tables": tables, "sync": sync,
            "imports": imports, "export": export, "next": step}


def date_window(args_from, args_to, days, today: date) -> tuple[str, str]:
    end = date.fromisoformat(args_to) if args_to else today
    start = date.fromisoformat(args_from) if args_from else end - timedelta(days=days - 1)
    return start.isoformat(), end.isoformat()


ACTIVITY_COLUMNS = (
    "activity_id, date, start_local, type, sport, name, round(duration_s/60.0, 1) AS minutes, "
    "round(distance_m/1000.0, 2) AS km, avg_hr, max_hr, training_load, aerobic_te, anaerobic_te, "
    "te_label, avg_power_w, elevation_gain_m, is_parent, parent_id"
)


def activities(conn, start, end, sport=None, type_key=None, limit=50) -> list[dict]:
    sql = f"SELECT {ACTIVITY_COLUMNS} FROM activities WHERE date BETWEEN ? AND ?"
    params: list = [start, end]
    if sport:
        sql += " AND sport = ?"
        params.append(sport)
    if type_key:
        sql += " AND type = ?"
        params.append(type_key)
    sql += " ORDER BY start_local DESC LIMIT ?"
    params.append(limit)
    out = rows(conn.execute(sql, params))
    for r in out:
        if r.get("km") and r.get("minutes") and r["sport"] == "run":
            r["pace_min_km"] = round(r["minutes"] / r["km"], 2)
    return out


def activity(conn, activity_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM activities WHERE activity_id = ?", (activity_id,)).fetchone()
    if not row:
        return None
    out = {k: row[k] for k in row.keys() if k not in ("raw",) and row[k] is not None}
    sweat = json.loads(row["raw"] or "{}").get("waterEstimated")
    if sweat:
        out["sweat_loss_ml"] = round(sweat)  # Garmin's estimate
    legs = rows(conn.execute(f"SELECT {ACTIVITY_COLUMNS} FROM activities WHERE parent_id = ? "
                             "ORDER BY start_local", (activity_id,)))
    if legs:
        out["legs"] = legs
    return out


def nutrition(conn, start, end) -> dict:
    """Food and drink logged in Garmin Connect per day, and Garmin's sweat-loss estimate per session."""
    food = {r["date"]: r for r in rows(conn.execute(
        "SELECT date, kcal, carbs_g, protein_g, fat_g, goal_kcal, goal_carbs_g, goal_protein_g, goal_fat_g, meals "
        "FROM nutrition WHERE date BETWEEN ? AND ?", (start, end)))}
    drink = {r["date"]: r for r in rows(conn.execute(
        "SELECT date, intake_ml, goal_ml, activity_intake_ml, sweat_loss_ml FROM hydration "
        "WHERE date BETWEEN ? AND ?", (start, end)))}
    days = []
    for d in sorted(set(food) | set(drink)):
        day = {"date": d}
        if d in food:
            f = {**food[d], "meals": json.loads(food[d]["meals"] or "[]")}
            day["food"] = {k: v for k, v in f.items() if k != "date" and v not in (None, [])}
        if d in drink:
            day["drink"] = {k: v for k, v in drink[d].items() if k != "date" and v is not None}
        days.append(day)
    sessions = rows(conn.execute(
        "SELECT date, activity_id, type, round(duration_s / 60.0) AS minutes, "
        "round(json_extract(raw, '$.waterEstimated')) AS sweat_loss_ml FROM activities "
        "WHERE date BETWEEN ? AND ? AND COALESCE(is_parent, 0) = 0 AND json_extract(raw, '$.waterEstimated') > 0 "
        "ORDER BY start_local", (start, end)))
    return {"days": days, "sweat_loss_by_session": sessions,
            "note": "food and drink appear only when logged in Garmin Connect or an app linked to it; "
                    "sweat loss is Garmin's estimate"}


def daily(conn, start, end) -> list[dict]:
    # The night's detail, the HRV baseline band, and Garmin's readiness feedback ride along.
    return rows(conn.execute(
        "SELECT v.*, round(s.awake_s / 60.0) AS awake_min, s.feedback AS sleep_feedback, s.avg_respiration, "
        "s.avg_sleep_stress, s.avg_spo2, h.baseline_low AS hrv_baseline_low, h.baseline_high AS hrv_baseline_high, "
        "r.feedback AS readiness_feedback, r.recovery_time_min FROM v_daily_health v "
        "LEFT JOIN sleep s USING (date) LEFT JOIN hrv h USING (date) LEFT JOIN v_readiness_daily r USING (date) "
        "WHERE v.date BETWEEN ? AND ? ORDER BY v.date", (start, end)))


def sleep(conn, start, end) -> list[dict]:
    return rows(conn.execute(
        "SELECT date, round(sleep_s/3600.0, 2) AS hours, round(deep_s/3600.0, 2) AS deep_h, "
        "round(rem_s/3600.0, 2) AS rem_h, round(awake_s/60.0) AS awake_min, score, feedback, "
        "avg_respiration, avg_sleep_stress, avg_hr, avg_spo2 "
        "FROM sleep WHERE date BETWEEN ? AND ? ORDER BY date", (start, end)))


def hrv(conn, start, end) -> list[dict]:
    return rows(conn.execute(
        "SELECT date, last_night_avg, weekly_avg, baseline_low, baseline_high, status "
        "FROM hrv WHERE date BETWEEN ? AND ? ORDER BY date", (start, end)))


def readiness(conn, start, end) -> list[dict]:
    return rows(conn.execute(
        "SELECT date, score, level, feedback, sleep_score, recovery_time_min, acute_load, hrv_weekly_avg "
        "FROM v_readiness_daily WHERE date BETWEEN ? AND ? ORDER BY date", (start, end)))


def load(conn, weeks: int, today: date) -> dict:
    start = today - timedelta(weeks=weeks)
    monday = start - timedelta(days=start.weekday())
    volume = rows(conn.execute("SELECT * FROM v_weekly_volume WHERE week >= ? ORDER BY week, sport",
                               (monday.isoformat(),)))
    series, calibration = analysis.load_series(conn, monday, today)
    weekly = {}
    for point in series:
        d = date.fromisoformat(point["date"])
        week = (d - timedelta(days=d.weekday())).isoformat()
        w = weekly.setdefault(week, {"week": week, "load": 0.0})
        w["load"] = round(w["load"] + point["load"], 1)
        w.update(acute=point["acute"], chronic=point["chronic"], ratio=point["ratio"])
    garmin = conn.execute("SELECT date, acute, chronic, ratio, acwr_status FROM garmin_load "
                          "ORDER BY timestamp DESC LIMIT 1").fetchone()
    return {
        "today": series[-1] if series else None,
        "weekly_load": list(weekly.values()),
        "weekly_volume": volume,
        "garmin_latest": dict(garmin) if garmin else None,
        "method": "acute/chronic = exponentially weighted daily load over 7 and 28 days, as weekly "
                  "equivalents; load = Garmin's per-activity load, or heart-rate TRIMP scaled to it. "
                  "Tracks Garmin's own values (garmin_latest) closely but not exactly",
        "calibration": calibration,
    }


SESSIONS_SHOWN = 60


def intensity(conn, weeks: int, today: date) -> dict:
    """Per week and sport: time per heart-rate zone (low = zones 0-2, moderate = 3, high = 4-5), time per
    power zone where the watch measured power, and training stress; per session, how hard it was."""
    start = today - timedelta(weeks=weeks)
    monday = (start - timedelta(days=start.weekday())).isoformat()
    limits = analysis.Thresholds(conn)
    hr_zones = ", ".join(f"a.hr_z{i}_s AS z{i}" for i in range(6))
    power_zones = ", ".join(f"json_extract(a.raw, '$.powerTimeInZone_{i}') AS p{i}" for i in range(6))
    groups: dict[tuple[str, str], dict] = {}
    sessions = []
    for r in conn.execute(
            f"SELECT a.activity_id, a.date, a.sport, a.type, a.duration_s, a.avg_hr, a.source, "
            f"COALESCE(a.norm_power_w, d.norm_power_w) AS np, {hr_zones}, {power_zones} FROM activities a "
            "LEFT JOIN activity_detail d USING (activity_id) "
            "WHERE COALESCE(a.is_parent, 0) = 0 AND a.date >= ? ORDER BY a.start_local", (monday,)):
        day = date.fromisoformat(r["date"])
        week = (day - timedelta(days=day.weekday())).isoformat()
        g = groups.setdefault((week, r["sport"]), {"sessions": 0, "with_zones": 0, "with_power": 0, "tss": 0,
                                                   "with_tss": 0, "hr": [0.0] * 6, "power": [0.0] * 6})
        g["sessions"] += 1
        g["with_zones"] += r["z1"] is not None
        g["hr"] = [a + (r[f"z{i}"] or 0) for i, a in enumerate(g["hr"])]
        power = [r[f"p{i}"] for i in range(6)]
        if any(power):
            scale = 0.001 if r["source"] == "export" else 1  # the export counts milliseconds
            g["with_power"] += 1
            g["power"] = [a + (p or 0) * scale for a, p in zip(g["power"], power)]
        stress = analysis.session_stress(r["duration_s"], r["avg_hr"], r["np"], limits.at(r["sport"], r["date"]))
        if stress:
            g["tss"] += stress["tss"]
            g["with_tss"] += 1
        sessions.append({"date": r["date"], "activity_id": r["activity_id"], "type": r["type"],
                         "minutes": round((r["duration_s"] or 0) / 60), **(stress or {})})
    out = []
    for (week, sport), g in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        z = g["hr"]
        total = sum(z)
        row = {"week": week, "sport": sport, "sessions": g["sessions"], "sessions_with_zones": g["with_zones"],
               "zone_minutes": [round(x / 60) for x in z]}
        if total:
            row.update(low_pct=round(100 * sum(z[:3]) / total), moderate_pct=round(100 * z[3] / total),
                       high_pct=round(100 * sum(z[4:]) / total))
        if g["with_power"]:
            row.update(power_zone_minutes=[round(x / 60) for x in g["power"]], sessions_with_power=g["with_power"])
        if g["with_tss"]:
            row.update(tss=g["tss"], sessions_with_tss=g["with_tss"])
        out.append(row)
    return {"weeks": out, "sessions": sessions[-SESSIONS_SHOWN:],
            "thresholds": {s: {k: v for k, v in t.items() if k in ("ftp_w", "lthr", "hr_zones", "owner_set")}
                           for s in limits.sports if (t := limits.at(s))},
            "zones": "zone_minutes and power_zone_minutes = minutes in Garmin's zones 0..5 (0 is below zone 1); "
                     "low = 0-2, moderate = 3, high = 4-5",
            "stress": "tss: an hour at threshold scores 100. From normalized power against FTP "
                      "(intensity_factor) where both exist, else heart rate against lactate-threshold heart rate "
                      "(threshold_hr_pct, average heart rate as a share of it). Each session is rated against the "
                    "threshold in force on its day: the owner's latest set from then (owner_set dates them), else "
                    "Garmin's zones as they are now"}


def fitness(conn) -> dict:
    def latest(sql):
        row = conn.execute(sql).fetchone()
        return dict(row) if row else None

    vo2 = rows(conn.execute(
        "SELECT v.sport, v.date, v.value, v.category FROM vo2max v "
        "WHERE v.date = (SELECT MAX(date) FROM vo2max WHERE sport = v.sport) ORDER BY v.sport"))
    return {
        "vo2max": vo2,
        "race_predictions": latest(
            "SELECT date, t5k_s, t10k_s, half_s, marathon_s FROM race_predictions ORDER BY timestamp DESC LIMIT 1"),
        "training_status": latest(
            "SELECT date, sport, status, fitness_trend, feedback FROM training_status ORDER BY timestamp DESC LIMIT 1"),
        "endurance_score": latest("SELECT date, score FROM endurance_score ORDER BY timestamp DESC LIMIT 1"),
        "hill_score": latest("SELECT date, overall, strength, endurance FROM hill_score ORDER BY timestamp DESC LIMIT 1"),
        "lactate_threshold": latest(
            "SELECT date, lactate_threshold_hr, lactate_threshold_speed FROM biometrics "
            "WHERE lactate_threshold_hr IS NOT NULL ORDER BY date DESC LIMIT 1"),
        "readiness": latest("SELECT date, score, level, feedback FROM v_readiness_daily ORDER BY date DESC LIMIT 1"),
        "zones": [{**z, "zone_floors": json.loads(z["zone_floors"] or "[]")} for z in rows(conn.execute(
            "SELECT kind, sport, method, threshold, max_hr, resting_hr, zone_floors FROM zones ORDER BY kind, sport"))],
        "fitness_age": latest("SELECT date, fitness_age, chronological_age, healthy_active_age, healthy_all_age "
                              "FROM fitness_age ORDER BY date DESC LIMIT 1"),
        "heat_acclimation": latest("SELECT date, heat_pct, altitude_acclimation_m, current_altitude_m FROM acclimation "
                                   "ORDER BY date DESC LIMIT 1"),
        "upcoming_events": rows(conn.execute("SELECT date, name, type, race, primary_event FROM events "
                                             "WHERE date >= date('now') ORDER BY date LIMIT 5")),
        # What intensity and training stress rate against today: the owner's own, else Garmin's zones.
        "thresholds_in_force": thresholds.listing(conn)["in_force"],
        "records": records(conn),
    }


def plan(conn, back: int, ahead: int, today: date) -> dict:
    """Scheduled workouts in a window around today, each past one beside what was done that day, and events."""
    start, end = (today - timedelta(days=back)).isoformat(), (today + timedelta(days=ahead)).isoformat()
    scheduled = rows(conn.execute(
        "SELECT s.date, s.name, w.sport, w.estimated_distance_m, s.workout_id FROM scheduled_workouts s "
        "LEFT JOIN workouts w USING (workout_id) WHERE s.date BETWEEN ? AND ? ORDER BY s.date", (start, end)))
    for item in scheduled:
        if item["date"] <= today.isoformat():
            item["done"] = rows(conn.execute(
                "SELECT activity_id, type, sport, round(duration_s / 60.0, 1) AS minutes, "
                "round(distance_m / 1000.0, 2) AS km, training_load FROM activities "
                "WHERE date = ? AND COALESCE(is_parent, 0) = 0", (item["date"],)))
    followed = rows(conn.execute(
        "SELECT a.date, a.activity_id, a.type, round(a.duration_s / 60.0, 1) AS minutes, "
        "round(a.distance_m / 1000.0, 2) AS km, w.name AS workout, w.phrase FROM activity_workouts w "
        "JOIN activities a USING (activity_id) WHERE a.date BETWEEN ? AND ? ORDER BY a.date",
        (start, min(end, today.isoformat()))))
    checked = conn.execute("SELECT COUNT(*) FROM workout_checks w JOIN activities a USING (activity_id) "
                           "WHERE a.date BETWEEN ? AND ?", (start, today.isoformat())).fetchone()[0]
    _, plan_through, _ = store.date_range(conn, "scheduled_workouts")
    return {"from": start, "to": end, "scheduled": scheduled,
            "workouts_followed": followed, "activities_checked_for_a_workout": checked,
            "events": rows(conn.execute("SELECT event_id, date, name, type, race, primary_event, training_event, "
                                        "location FROM events WHERE date >= ? ORDER BY date LIMIT 10", (start,))),
            **goals.listing(conn, today),
            "plan_known_through": plan_through,
            "note": "scheduled workouts and events come from exports; workouts followed (the structured "
                    "workout each activity ran, if any) come from the API as activities sync"}


def records(conn) -> list[dict]:
    out = rows(conn.execute(
        "SELECT p.type, p.value, p.start_gmt, p.is_current, p.activity_id, a.name AS activity_name, a.date "
        "FROM personal_records p LEFT JOIN activities a ON a.activity_id = p.activity_id "
        "ORDER BY p.type"))
    return out


def schema(conn) -> dict:
    out = {}
    for (name, kind) in conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type, name"):
        cols = [c[1] for c in conn.execute(f"PRAGMA table_info({name})")]
        out[name] = {"kind": kind, "columns": cols}
    return out


SQL_ROW_CAP = 500
SQL_SECONDS = 10


def sql(path, statement: str, limit: int = SQL_ROW_CAP) -> dict:
    """A read-only query: the store opened read-only, one SELECT, a time and row cap."""
    text = statement.strip().rstrip(";").strip()
    first = text.split(None, 1)[0].lower() if text else ""
    if first not in ("select", "with"):
        raise ValueError("only SELECT (or WITH ... SELECT) queries are allowed")
    conn = store.connect(path, readonly=True)
    deadline = time.monotonic() + SQL_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
    try:
        cursor = conn.execute(text)
        names = [d[0] for d in cursor.description or []]
        fetched = cursor.fetchmany(min(limit, SQL_ROW_CAP) + 1)
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e):
            raise ValueError(f"the query ran longer than {SQL_SECONDS} seconds") from None
        raise ValueError(str(e)) from None
    except (sqlite3.ProgrammingError, sqlite3.DatabaseError) as e:
        raise ValueError(str(e)) from None
    finally:
        conn.close()
    truncated = len(fetched) > min(limit, SQL_ROW_CAP)
    data = [dict(zip(names, r)) for r in fetched[: min(limit, SQL_ROW_CAP)]]
    return {"columns": names, "rows": data, "truncated": truncated}


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
