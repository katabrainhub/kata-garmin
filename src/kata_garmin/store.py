"""The SQLite store: schema, connections and writes.

Every data table keeps typed columns for what agents query, plus `raw` (the
record as Garmin sent it), `source` (`export` or `api`) and `fetched_at`. An
export row never replaces an API row: the API is the fresher source for the
dates it covers.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import __version__

SCHEMA_VERSION = 9

_COMMON = "source TEXT NOT NULL, fetched_at TEXT NOT NULL, raw TEXT NOT NULL"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS activities (
  activity_id INTEGER PRIMARY KEY,
  date TEXT,                 -- local calendar date of the start
  start_local TEXT,          -- local wall time, ISO 8601
  start_gmt TEXT,            -- UTC, ISO 8601
  type TEXT,                 -- Garmin's type key: running, lap_swimming, ...
  sport TEXT,                -- family: run, bike, swim, strength, multisport, other
  name TEXT,
  is_parent INTEGER,         -- a multisport parent; its legs are separate activities
  parent_id INTEGER,
  duration_s REAL, moving_s REAL, elapsed_s REAL,
  distance_m REAL, avg_speed_mps REAL, max_speed_mps REAL,
  elevation_gain_m REAL, elevation_loss_m REAL,
  avg_hr REAL, max_hr REAL, min_hr REAL,
  calories_kcal REAL,
  aerobic_te REAL, anaerobic_te REAL, te_label TEXT,
  training_load REAL,        -- Garmin's per-activity load (EPOC based)
  avg_run_cadence_spm REAL, avg_bike_cadence_rpm REAL,
  avg_power_w REAL, norm_power_w REAL,
  pool_length_m REAL, strokes REAL, avg_swolf REAL,
  hr_z0_s REAL, hr_z1_s REAL, hr_z2_s REAL, hr_z3_s REAL, hr_z4_s REAL, hr_z5_s REAL,
  moderate_min REAL, vigorous_min REAL,
  vo2max REAL,
  lap_count INTEGER,
  device_id INTEGER,
  location TEXT,
  {_COMMON}
);
CREATE INDEX IF NOT EXISTS activities_date ON activities(date);
CREATE INDEX IF NOT EXISTS activities_sport ON activities(sport, date);

CREATE TABLE IF NOT EXISTS daily (
  date TEXT PRIMARY KEY,
  steps INTEGER, step_goal INTEGER, distance_m REAL,
  total_kcal REAL, active_kcal REAL, bmr_kcal REAL,
  resting_hr REAL, min_hr REAL, max_hr REAL,
  moderate_min REAL, vigorous_min REAL, floors_up_m REAL,
  stress_avg REAL, stress_max REAL,
  stress_rest_s REAL, stress_low_s REAL, stress_medium_s REAL, stress_high_s REAL,
  bb_high REAL, bb_low REAL, bb_start REAL, bb_end REAL, bb_charged REAL, bb_drained REAL,
  spo2_avg REAL, spo2_low REAL, resp_waking_avg REAL,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS sleep (
  date TEXT PRIMARY KEY,     -- the day the sleep ends
  start_gmt TEXT, end_gmt TEXT,
  sleep_s REAL, deep_s REAL, light_s REAL, rem_s REAL, awake_s REAL,
  score REAL, quality_score REAL, duration_score REAL, recovery_score REAL, feedback TEXT,
  avg_respiration REAL, avg_sleep_stress REAL, awake_count INTEGER, restless_count INTEGER,
  avg_spo2 REAL, avg_hr REAL, nap_s REAL,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS hrv (
  date TEXT PRIMARY KEY,
  last_night_avg REAL, last_night_high REAL, weekly_avg REAL,
  baseline_low REAL, baseline_high REAL, status TEXT,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS health_status (
  date TEXT NOT NULL, metric TEXT NOT NULL,   -- HRV, HR, SPO2, SKIN_TEMP_C, RESPIRATION
  value REAL, baseline_low REAL, baseline_high REAL, status TEXT,
  {_COMMON},
  PRIMARY KEY (date, metric)
);

CREATE TABLE IF NOT EXISTS readiness (
  timestamp TEXT PRIMARY KEY, date TEXT,
  context TEXT,              -- AFTER_WAKEUP_RESET is the morning score
  score REAL, level TEXT, feedback TEXT,
  sleep_score REAL, recovery_time_min REAL, acute_load REAL, hrv_weekly_avg REAL,
  sleep_factor_pct REAL, recovery_factor_pct REAL, acwr_factor_pct REAL,
  hrv_factor_pct REAL, stress_history_factor_pct REAL, sleep_history_factor_pct REAL,
  {_COMMON}
);
CREATE INDEX IF NOT EXISTS readiness_date ON readiness(date);

CREATE TABLE IF NOT EXISTS training_status (
  timestamp TEXT NOT NULL, sport TEXT NOT NULL, date TEXT,
  status TEXT, fitness_trend TEXT, feedback TEXT,
  {_COMMON},
  PRIMARY KEY (timestamp, sport)
);
CREATE INDEX IF NOT EXISTS training_status_date ON training_status(date);

CREATE TABLE IF NOT EXISTS garmin_load (
  timestamp TEXT PRIMARY KEY, date TEXT,
  acute REAL, chronic REAL, ratio REAL, acwr_percent REAL, acwr_status TEXT,
  {_COMMON}
);
CREATE INDEX IF NOT EXISTS garmin_load_date ON garmin_load(date);

CREATE TABLE IF NOT EXISTS vo2max (
  date TEXT NOT NULL, sport TEXT NOT NULL,
  value REAL, max_met REAL, category TEXT,
  {_COMMON},
  PRIMARY KEY (date, sport)
);

CREATE TABLE IF NOT EXISTS race_predictions (
  timestamp TEXT PRIMARY KEY, date TEXT,
  t5k_s REAL, t10k_s REAL, half_s REAL, marathon_s REAL,
  {_COMMON}
);
CREATE INDEX IF NOT EXISTS race_predictions_date ON race_predictions(date);

CREATE TABLE IF NOT EXISTS endurance_score (
  timestamp TEXT PRIMARY KEY, date TEXT, score REAL, classification INTEGER,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS hill_score (
  timestamp TEXT PRIMARY KEY, date TEXT, overall REAL, strength REAL, endurance REAL,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS biometrics (
  date TEXT PRIMARY KEY,
  vo2max_running REAL, vo2max_cycling REAL,
  lactate_threshold_hr REAL, lactate_threshold_speed REAL,
  weight_kg REAL, height_cm REAL,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS weight (
  timestamp TEXT PRIMARY KEY, date TEXT,
  weight_kg REAL, bmi REAL, body_fat_pct REAL, muscle_mass_kg REAL,
  {_COMMON}
);

-- Body Battery through the day (API only): samples are [local time, level]
-- pairs, the lowest and highest reading of each 15-minute interval; events
-- are sleep, naps, activities, recovery and stress periods with their impact.
CREATE TABLE IF NOT EXISTS body_battery (
  date TEXT PRIMARY KEY,
  charged REAL, drained REAL,
  samples TEXT,              -- JSON [["YYYY-MM-DDTHH:MM:SS", level], ...]
  events TEXT,               -- JSON [{"type", "start", "end", "impact"}, ...]
  {_COMMON}
);

-- All-day monitoring on a 5-minute grid from local midnight: 288 slots per
-- column, a JSON array with null where the watch recorded nothing. From the
-- export's monitoring files, and the API's heart rate for later days. Derived
-- data, so no raw column.
CREATE TABLE IF NOT EXISTS intraday (
  date TEXT PRIMARY KEY,
  hr TEXT,                   -- beats per minute, the slot's average
  stress TEXT,               -- 0-100, the slot's average (rest up to 25, then low, medium, high)
  body_battery TEXT,         -- 0-100
  respiration TEXT,          -- breaths per minute
  source TEXT NOT NULL, fetched_at TEXT NOT NULL
);

-- A night's detail, dated like sleep and hrv (the day the night ends):
-- sleep stages from the export's sleep files, HRV readings from its HRV files
-- or the API.
CREATE TABLE IF NOT EXISTS night (
  date TEXT PRIMARY KEY,
  stages TEXT,               -- JSON [["start", "end", "deep|light|rem|awake|unmeasurable"], ...], local time
  hrv_readings TEXT,         -- JSON [["time", ms], ...], local time, every 5 minutes
  source TEXT NOT NULL, fetched_at TEXT NOT NULL
);

-- From exports only (schema 5).
CREATE TABLE IF NOT EXISTS acclimation (
  date TEXT PRIMARY KEY,
  heat_pct REAL,             -- heat acclimation, 0-100%
  altitude_acclimation_m REAL,  -- the altitude the body is acclimated to, meters
  current_altitude_m REAL,
  {_COMMON}
);

-- Training zones per sport: kind hr (floors in bpm; threshold = lactate
-- threshold heart rate) or power (floors in watts; threshold = FTP).
CREATE TABLE IF NOT EXISTS zones (
  kind TEXT NOT NULL, sport TEXT NOT NULL,
  method TEXT, threshold REAL, max_hr REAL, resting_hr REAL,
  zone_floors TEXT,          -- JSON [zone 1 floor, zone 2 floor, ...]
  {_COMMON},
  PRIMARY KEY (kind, sport)
);

-- Workouts in the owner's Garmin library, when they are scheduled, and
-- calendar events such as races.
CREATE TABLE IF NOT EXISTS workouts (
  workout_id INTEGER PRIMARY KEY,
  name TEXT, sport TEXT, estimated_distance_m REAL, updated TEXT,
  steps TEXT,                -- JSON, the workout's steps as Garmin sent them
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS scheduled_workouts (
  schedule_id INTEGER PRIMARY KEY,
  date TEXT, workout_id INTEGER, name TEXT,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS events (
  event_id INTEGER PRIMARY KEY,
  date TEXT, name TEXT, type TEXT, race INTEGER, primary_event INTEGER, training_event INTEGER,
  location TEXT, start_time TEXT,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS fitness_age (
  date TEXT PRIMARY KEY,
  fitness_age REAL, chronological_age REAL,
  healthy_bmi_fat_age REAL, healthy_active_age REAL, healthy_all_age REAL,
  vo2max REAL, rhr REAL, bmi REAL, vigorous_days REAL, vigorous_minutes REAL,
  {_COMMON}
);

-- Drink logged in Garmin Connect, and Garmin's sweat-loss estimate, per day
-- (schema 7). intake_ml is empty on days nothing was logged.
CREATE TABLE IF NOT EXISTS hydration (
  date TEXT PRIMARY KEY,
  intake_ml REAL, goal_ml REAL, activity_intake_ml REAL, sweat_loss_ml REAL,
  {_COMMON}
);

-- Food logged in Garmin Connect (or an app linked to it), per day, from the
-- API; a day with nothing logged is not stored (schema 7).
CREATE TABLE IF NOT EXISTS nutrition (
  date TEXT PRIMARY KEY,
  kcal REAL, carbs_g REAL, protein_g REAL, fat_g REAL,
  goal_kcal REAL, goal_carbs_g REAL, goal_protein_g REAL, goal_fat_g REAL,
  meals TEXT,                -- JSON [{"meal", "kcal", "carbs_g", "protein_g", "fat_g", "foods"}]
  {_COMMON}
);

-- The owner's goals: races and targets they train for (schema 8). Set by
-- the owner, directly or through an agent; no import touches them. notes may
-- point to a page in the owner's memory ("brain: training/marathon-2027").
CREATE TABLE IF NOT EXISTS goals (
  goal_id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  date TEXT,                 -- the race or target date
  sport TEXT,                -- run, bike, swim, triathlon, other
  priority TEXT,             -- A (the season's main goal), B, C
  target TEXT,               -- e.g. "sub 3:30", "VO2max 58", "3 runs a week"
  notes TEXT,
  status TEXT NOT NULL DEFAULT 'active',  -- active, done, dropped
  event_id INTEGER,          -- the Garmin calendar event it came from
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  start TEXT                 -- when the plan for it starts (schema 9)
);

-- Thresholds the owner tested or chose (schema 9): each from its date on,
-- ahead of Garmin's zones, so sessions are rated against the threshold of
-- their time. Garmin's power zones and FTP come only with exports.
CREATE TABLE IF NOT EXISTS thresholds (
  threshold_id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,        -- ftp (W), lthr (bpm), css (seconds per 100 m)
  sport TEXT NOT NULL,       -- run, bike, swim
  value REAL NOT NULL,
  date TEXT NOT NULL,        -- from when it applies
  note TEXT,
  created_at TEXT NOT NULL
);

-- The structured workout an activity followed (the API knows it; few
-- original files record it), and which activities were checked (schema 6).
CREATE TABLE IF NOT EXISTS activity_workouts (
  activity_id INTEGER NOT NULL, idx INTEGER NOT NULL,
  name TEXT, sport TEXT,
  phrase TEXT,               -- Garmin's label for a suggested workout, e.g. BASE
  steps TEXT,                -- JSON, the steps and their targets as Garmin sent them
  created TEXT,
  {_COMMON},
  PRIMARY KEY (activity_id, idx)
);

CREATE TABLE IF NOT EXISTS workout_checks (
  activity_id INTEGER PRIMARY KEY, checked_at TEXT, found INTEGER
);

-- Workout detail, computed from the original activity files (FIT). Derived
-- data: rebuilt from the files at any time, so no raw column.
CREATE TABLE IF NOT EXISTS activity_detail (
  activity_id INTEGER PRIMARY KEY,
  file TEXT,                 -- the original: export:<zip>!<member>, or a path
  file_source TEXT,          -- export or api
  records INTEGER, has_power INTEGER, has_hr INTEGER,
  norm_power_w REAL,
  decoupling_pct REAL,       -- output per heartbeat, first half vs second half (steady 20 min+)
  efficiency_factor REAL,    -- output per heartbeat: m/s per bpm (run, swim) or W per bpm (bike)
  parsed_at TEXT
);

CREATE TABLE IF NOT EXISTS laps (
  activity_id INTEGER NOT NULL, idx INTEGER NOT NULL,
  start_gmt TEXT, duration_s REAL, elapsed_s REAL, distance_m REAL,
  avg_hr REAL, max_hr REAL, avg_speed_mps REAL, avg_power_w REAL, norm_power_w REAL,
  avg_cadence REAL, ascent_m REAL, intensity TEXT, lengths INTEGER, swim_stroke TEXT,
  PRIMARY KEY (activity_id, idx)
);

CREATE TABLE IF NOT EXISTS swim_lengths (
  activity_id INTEGER NOT NULL, idx INTEGER NOT NULL,
  start_gmt TEXT, duration_s REAL, strokes INTEGER, swim_stroke TEXT, kind TEXT,
  PRIMARY KEY (activity_id, idx)
);

-- Best efforts per activity: kind 'power' (x = seconds, value = best average
-- watts) and 'run_time' (x = meters, value = fastest seconds).
CREATE TABLE IF NOT EXISTS curves (
  activity_id INTEGER NOT NULL, kind TEXT NOT NULL, x REAL NOT NULL, value REAL,
  PRIMARY KEY (activity_id, kind, x)
);

CREATE TABLE IF NOT EXISTS personal_records (
  record_id INTEGER PRIMARY KEY,
  type TEXT, value REAL, activity_id INTEGER, start_gmt TEXT, is_current INTEGER,
  {_COMMON}
);

CREATE TABLE IF NOT EXISTS sync_state (
  dataset TEXT PRIMARY KEY,
  synced_through TEXT,       -- data is complete up to this date (inclusive)
  last_attempt TEXT, last_ok TEXT, last_error TEXT,
  calls_date TEXT, calls_today INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT, imported_at TEXT, summary TEXT
);

-- The morning readiness score of each day.
CREATE VIEW IF NOT EXISTS v_readiness_daily AS
SELECT r.* FROM readiness r
WHERE r.timestamp = (
  SELECT r2.timestamp FROM readiness r2 WHERE r2.date = r.date
  ORDER BY (r2.context = 'AFTER_WAKEUP_RESET') DESC, r2.timestamp ASC LIMIT 1
);

-- One row per day: activity, sleep, HRV and readiness side by side.
CREATE VIEW IF NOT EXISTS v_daily_health AS
SELECT d.date, d.steps, d.resting_hr, d.stress_avg, d.bb_high, d.bb_low, d.bb_start,
       d.moderate_min, d.vigorous_min,
       s.sleep_s, s.score AS sleep_score, s.deep_s, s.rem_s,
       h.last_night_avg AS hrv, h.weekly_avg AS hrv_weekly, h.status AS hrv_status,
       r.score AS readiness, r.level AS readiness_level
FROM daily d
LEFT JOIN sleep s ON s.date = d.date
LEFT JOIN hrv h ON h.date = d.date
LEFT JOIN v_readiness_daily r ON r.date = d.date;

-- Weekly volume per sport family (weeks start on Monday). Multisport parents
-- are left out: their legs are counted in their own sports.
CREATE VIEW IF NOT EXISTS v_weekly_volume AS
SELECT date(date, '-' || ((CAST(strftime('%w', date) AS INTEGER) + 6) % 7) || ' days') AS week,
       sport,
       COUNT(*) AS sessions,
       ROUND(SUM(duration_s) / 3600.0, 2) AS hours,
       ROUND(SUM(distance_m) / 1000.0, 1) AS km,
       ROUND(SUM(training_load), 0) AS garmin_load
FROM activities
WHERE COALESCE(is_parent, 0) = 0
GROUP BY week, sport;
"""

# Data sets the API can refresh, and those only an export brings.
API_DATASETS = ("activities", "daily", "sleep", "hrv", "vo2max", "weight", "body_battery", "intraday", "night",
                "fitness_age", "zones", "hydration", "nutrition")
EXPORT_ONLY = ("acclimation", "workouts", "scheduled_workouts", "events",
               "readiness", "training_status", "garmin_load", "race_predictions",
               "endurance_score", "hill_score", "health_status", "biometrics", "personal_records")

# Each table's key and the column that dates it.
TABLES = {
    "activities": (("activity_id",), "date"),
    "daily": (("date",), "date"),
    "sleep": (("date",), "date"),
    "hrv": (("date",), "date"),
    "health_status": (("date", "metric"), "date"),
    "readiness": (("timestamp",), "date"),
    "training_status": (("timestamp", "sport"), "date"),
    "garmin_load": (("timestamp",), "date"),
    "vo2max": (("date", "sport"), "date"),
    "race_predictions": (("timestamp",), "date"),
    "endurance_score": (("timestamp",), "date"),
    "hill_score": (("timestamp",), "date"),
    "biometrics": (("date",), "date"),
    "weight": (("timestamp",), "date"),
    "body_battery": (("date",), "date"),
    "intraday": (("date",), "date"),
    "night": (("date",), "date"),
    "personal_records": (("record_id",), "start_gmt"),
    "acclimation": (("date",), "date"),
    "zones": (("kind", "sport"), "fetched_at"),
    "workouts": (("workout_id",), "updated"),
    "scheduled_workouts": (("schedule_id",), "date"),
    "events": (("event_id",), "date"),
    "fitness_age": (("date",), "date"),
    "activity_workouts": (("activity_id", "idx"), "fetched_at"),
    "hydration": (("date",), "date"),
    "nutrition": (("date",), "date"),
}


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def private(*paths: Path) -> None:
    """Owner-only access to what holds the owner's health data: files 0600, folders 0700. A file system
    without permissions (an exFAT drive) is left as it is."""
    for p in paths:
        try:
            if p.exists() and p.stat().st_mode & 0o077:
                os.chmod(p, 0o700 if p.is_dir() else 0o600)
        except OSError:
            pass


class StoreUnreachable(ValueError):
    pass


def _unreachable(path: Path, error: Exception) -> StoreUnreachable:
    """Why the store cannot be opened, in words: a missing drive, or an app macOS has not let in yet."""
    try:
        os.listdir(path.parent)
        why = str(error)
    except FileNotFoundError:
        why = "its folder does not exist (an external drive that is not connected?)"
    except PermissionError:
        why = ("this app may not read its folder; on macOS, allow it in System Settings, Privacy & Security, "
               "Files and Folders")
    except OSError as e:
        why = str(e)
    return StoreUnreachable(f"cannot open the store at {path}: {why}")


def connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    try:
        if readonly:
            if not path.exists():
                try:
                    os.listdir(path.parent)  # a folder that cannot be read is not a missing store
                except OSError as e:
                    raise _unreachable(path, e) from e
                raise FileNotFoundError(str(path))
            conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)  # a folder it makes is private
            conn = sqlite3.connect(path)
    except (sqlite3.OperationalError, PermissionError) as e:
        raise _unreachable(path, e) from e
    if readonly:
        _check_version(conn, path)
        conn.execute("PRAGMA query_only = ON")
    else:
        _check_version(conn, path)
        # Private before SQLite makes its WAL files, which take the store's mode; older ones too.
        private(path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm"))
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        _migrate(conn)
    conn.row_factory = sqlite3.Row
    return conn


class NewerStore(ValueError):
    pass


def _check_version(conn: sqlite3.Connection, path: Path) -> int:
    """The store's schema; a newer one than this copy knows is refused, before anything reads or writes it."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        conn.close()
        raise NewerStore(f"{path} was upgraded by a newer kata-garmin (schema {version}; this copy, "
                         f"{__version__}, knows up to {SCHEMA_VERSION}): update this copy, or, if it is up to date, "
                         "restart the app or gateway running it (an MCP server keeps the code it started with)")
    return version


# Changes to existing tables, by the schema version that brings them:
# (table, column, declaration). New tables need no entry: SCHEMA creates
# what is missing. A store already created at that version has the column,
# so each step checks first.
MIGRATIONS: dict[int, list[tuple[str, str, str]]] = {
    9: [("goals", "start", "TEXT")],
}

# Tables a schema version brings that an export fills. A store upgraded to
# that version, which has imported an export before, loads them from the
# export it imported last, on its first use (importer.catch_up).
IMPORT_ON_UPGRADE: dict[int, tuple[str, ...]] = {
    5: ("acclimation", "zones", "workouts", "scheduled_workouts", "events", "fitness_age"),
    7: ("hydration",),
}


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < SCHEMA_VERSION:
        conn.executescript(SCHEMA)
        with conn:
            for target in range(version + 1, SCHEMA_VERSION + 1):
                for table, column, declaration in MIGRATIONS.get(target, []):
                    if column not in columns(conn, table):
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
            pending = [t for v in range(version + 1, SCHEMA_VERSION + 1) for t in IMPORT_ON_UPGRADE.get(v, ())]
            if version and pending and conn.execute("SELECT 1 FROM imports LIMIT 1").fetchone():
                row = conn.execute("SELECT value FROM meta WHERE key = 'catch_up'").fetchone()
                tables = sorted(set(pending) | set(json.loads(row[0]) if row else []))
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('catch_up', ?)", (json.dumps(tables),))
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def upsert(conn: sqlite3.Connection, table: str, rows: list[dict]) -> int:
    """Insert or update rows; an export row never overwrites an API row."""
    if not rows:
        return 0
    keys, _ = TABLES[table]
    cols = [c for c in columns(conn, table) if any(c in r for r in rows)]
    updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c not in keys)
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
        f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates} "
        f"WHERE {table}.source <> 'api' OR excluded.source = 'api'"
    )
    conn.executemany(sql, [[r.get(c) for c in cols] for r in rows])
    return len(rows)


def date_range(conn: sqlite3.Connection, table: str) -> tuple[str | None, str | None, int]:
    _, date_col = TABLES[table]
    row = conn.execute(f"SELECT MIN({date_col}), MAX({date_col}), COUNT(*) FROM {table}").fetchone()
    first, last = row[0], row[1]
    return (first[:10] if first else None, last[:10] if last else None, row[2])


def sync_get(conn: sqlite3.Connection, dataset: str) -> dict:
    row = conn.execute("SELECT * FROM sync_state WHERE dataset = ?", (dataset,)).fetchone()
    return dict(row) if row else {"dataset": dataset, "synced_through": None, "calls_today": 0}


def sync_set(conn: sqlite3.Connection, dataset: str, **fields) -> None:
    conn.execute("INSERT OR IGNORE INTO sync_state (dataset) VALUES (?)", (dataset,))
    if fields:
        conn.execute(
            f"UPDATE sync_state SET {', '.join(f'{k} = ?' for k in fields)} WHERE dataset = ?",
            [*fields.values(), dataset],
        )


def write_detail(conn: sqlite3.Connection, activity_id: int, file_ref: str, file_source: str, result: dict) -> None:
    """Replaces one activity's computed detail: summary, laps, lengths and curves."""
    for table in ("laps", "swim_lengths", "curves"):
        conn.execute(f"DELETE FROM {table} WHERE activity_id = ?", (activity_id,))
    conn.execute(
        "INSERT OR REPLACE INTO activity_detail (activity_id, file, file_source, records, has_power, has_hr, "
        "norm_power_w, decoupling_pct, efficiency_factor, parsed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (activity_id, file_ref, file_source, result.get("records"), result.get("has_power"), result.get("has_hr"),
         result.get("norm_power_w"), result.get("decoupling_pct"), result.get("efficiency_factor"), utcnow()))
    for table, rows in (("laps", result.get("laps") or []), ("swim_lengths", result.get("lengths") or [])):
        for row in rows:
            cols = ["activity_id", *row.keys()]
            conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                         [activity_id, *row.values()])
    conn.executemany("INSERT INTO curves (activity_id, kind, x, value) VALUES (?, ?, ?, ?)",
                     [(activity_id, kind, x, value) for kind, x, value in result.get("curves") or []])

