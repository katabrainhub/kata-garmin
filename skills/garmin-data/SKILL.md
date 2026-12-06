---
name: garmin-data
description: Read the owner's Garmin training and health data (activities, sleep, HRV, resting heart rate, stress, Body Battery, training load, readiness, VO2max, race predictions, records) from their local store. Use when the owner asks anything about their workouts, training history, fitness, recovery or health metrics, and for the data behind training reviews.
---

# Garmin data

All answers come from a local store of the owner's Garmin data: years of
history from Garmin's export, kept current from Garmin's official API. Read
it with the **garmin** tools, served by kata-garmin's MCP server. Some
clients show them with a prefix, such as `garmin__daily`.

## Start with `status`

It tells you what the store holds per data set (dates and counts), when it
last synced, and the next step:

- **"the store is empty":** ask the owner for their Garmin export (the folder
  or zip from Garmin Connect → Account → *Export Your Data*). They load it in
  a terminal with `garmin import <path>`. The tools only read; loading is
  the owner's step.
- **"no API key":** answers stop at the export's last day. Say so, and tell
  the owner to create a Personal API key (Garmin Connect → Settings →
  Personal API Token) and store it with `garmin auth set` in a terminal.
  Never ask them to paste it into the conversation.
- **"ready":** go ahead.

If `export.pending_upgrade_data` is there, tell the owner that a newer
kata-garmin added data their next `garmin import` will load. If
`export.waiting` lists an export, tell the owner it is ready to load
with `garmin import` (no path needed). Otherwise, if
`export.fresh_export_suggested` is true, mention once, briefly, that a fresh
export would bring stress, breathing rate, sleep stages, readiness and
training status up to date (`export.why` says how old the last one is).

## Tools

| Tool | Use it for |
|---|---|
| `activities` (`days` 30, or `from`/`to`; `sport`, `type`, `limit`) | Recent workouts, or any window |
| `activity` (`activity_id`) | One workout in full: its training stress (`stress`), legs of a multisport race, the structured workout it followed (`workout_followed`, with its steps), and from its original file the computed detail (normalized power, decoupling, efficiency) and best efforts |
| `laps` (`activity_id`) | Its laps, and for pool swims every length (time, strokes, stroke type) |
| `samples` (`activity_id`, `every` 30) | The workout over time, averaged per 30 s: heart rate, speed and pace, power, cadence, altitude |
| `curves` (`kind` power or run; `days` 90, `compare_days`) | Best efforts in a window: power for 5 s to 60 min, or fastest times from 400 m to the marathon, with the activity and date of each |
| `daily` (`days` 14, or `from`/`to`) | Per day: steps, resting HR, stress, Body Battery; the night before it (sleep time, score, stages, awake minutes, feedback, breathing, overnight stress, SpO2); overnight HRV with its baseline band and status; from exports Garmin's readiness score with its feedback and recovery time |
| `day` (`date`, `every` 15) | One day through the hours: heart rate, stress, Body Battery and respiration per 15 minutes (5 to 240), with the day's summary (heart-rate range, minutes per stress level, Body Battery high and low) |
| `night` (`date`) | One night, dated by the morning it ended: its sleep stages minute by minute, minutes per stage, and HRV readings every 5 minutes, beside the sleep and HRV summary |
| `plan` (`back` 14, `ahead` 14) | The owner's goals (`goals`: name, date, sport, priority A/B/C, target, notes, days and weeks to go, and `brain_page` when the notes name one), Garmin calendar events that are not goals yet (`calendar_suggestions`, with `event_id`), scheduled workouts around today with each past one beside what was done, the sessions that followed a structured workout (`workouts_followed`), and calendar events |
| `goal` (`action`, ...) | Changes the goals, only on the owner's word: `add` (a `name`, or an `event_id` from `plan`, with `date`, `sport`, `priority`, `target`, `notes`), `set` (`goal_id` and the fields to change), `done`, `drop`, `delete` `start` is when the plan for it begins, so `plan` gives `plan_week` of `plan_weeks` |
| `load` (`weeks` 8) | Weekly volume per sport, and acute/chronic load and their ratio |
| `intensity` (`weeks` 4) | Per week and sport: minutes per heart-rate zone and the low/moderate/high split, minutes per power zone (runs with power), training stress (`tss`). Per session (the last 60): `intensity_factor` (power against FTP) or `threshold_hr_pct` (average heart rate against threshold heart rate), and `tss`. `thresholds` names the FTP and threshold heart rate used per sport |
| `trends` (`metric`, `weeks` 26) | One metric per week, its latest value and 60-day baseline |
| `signals` (`days` 3) | Per morning: resting HR, HRV, breathing rate, overnight stress and sleep score against their 60-day baselines, which are `off`, and a `level`: `clear`, `watch` (two kinds off) or `alert` (three or more, with breathing among them or the day before already off). HRV and overnight stress count as one kind. `context` gives training load; `reading` says whether load explains it |
| `patterns` (`kind`, `weeks`) | Patterns over weeks. `sleep_timing` (8): bedtime and wake time with their spread in minutes, weekdays against weekends (`social_jetlag_min`), per week, and the sleep score with a regular bedtime against an irregular one. `stress_by_hour` (8): all-day stress per hour, weekdays and weekends, and per weekday. `recovery` (26): the nights after hard, easy and rest days (HRV, resting HR, sleep score, morning Body Battery) against the 28 days before, one and two nights on. `heat_drift` (104): heart-rate drift in runs and rides of 40 minutes or more by heat acclimation band and by month, with their correlation |
| `threshold` (`action`, ...) | Records a threshold the owner tested or chose, only on their word: `set` (`kind` ftp in W, lthr in bpm or css in seconds per 100 m; `sport`; `value`; `date` it applies from, default today; `note`) or `delete` (`threshold_id`). From its date on it rates sessions ahead of Garmin's zones |
| `nutrition` (`days` 7) | Per day, food logged in Garmin Connect or an app linked to it (calories, carbs, protein, fat, each meal, against goals) and drink (intake, goal, Garmin's sweat-loss estimate); per session, Garmin's sweat-loss estimate. Only what was logged |
| `report` (`period` week or season, `to`) | A report: a summary card as the image, and the paths of a PDF (for a phone) and an HTML page (for a laptop) with every section. See the charts skill |
| `chart` (`preset`, ...) and `render` (`spec`) | A chart image: a ready-made preset, or any Vega-Lite spec. See the charts skill |
| `fitness` | VO2max, race predictions, training status, heart-rate and power zones with FTP, the thresholds in force per sport (`thresholds_in_force`: the owner's own with the date they set it, `owner_set`, else Garmin's), fitness age, heat and altitude acclimation, upcoming events, personal records |
| `sql` (`statement`) | Anything else: read-only, one statement, up to 500 rows. Without a statement: the tables and their columns |

`trends` metrics (the tool takes one of these names): `resting_hr`, `hrv`, `sleep_hours`, `sleep_score`,
`sleep_respiration`, `stress`, `body_battery_high`, `steps`, `readiness`, `vo2max_running`,
`vo2max_cycling`, `weight`, `run_pace_min_km`, `run_hr`, `weekly_hours`, and
from the original files `decoupling_run`, `decoupling_bike`, `ef_run`,
`ef_bike`, `norm_power`, from exports `heat_acclimation`, `fitness_age`, and
when logged `hydration_ml`, `calories_in`.

**Gaps after the export.** For days after the last export, `day` has
heart rate and Body Battery but no stress or respiration, and `night` has
HRV readings but no stages: only an export brings those. Say so when it
matters, and suggest a fresh export every few months.

## A new export

When the owner has downloaded a newer export, they put it in the exports
folder (`exports/` beside the store, or the conf's `exports_dir`) and run, in
a terminal:

```
garmin import
```

With no path it loads the newest export waiting there; a path loads that
one.

- **It takes a snapshot of the store first,** then merges the export's
  summaries, workout detail and all-day data, and lists what changed. Years
  of data take a few minutes.
- **Nothing is lost.** Data the API brought since the last export is kept.
  The export adds what only exports carry: stress, breathing rate, sleep
  stages, readiness, training status, race predictions, and new workouts'
  detail.
- **Afterwards, `status`** shows that data running to the new export's date,
  and the older export can be deleted.

If the owner asks you to run it and you can use a terminal, run that one
command for them.

**Missing pieces.** Workout and all-day detail need Garmin's FIT SDK, and
charts need the renderer. When a tool says one is missing, tell the owner to
run `garmin setup --fit-sdk --accept-fit-license` or
`garmin setup --renderer-download` once, in a terminal.

## Freshness: it is automatic

Each tool first fetches from the API whatever its question needs
that the store doesn't have yet, then answers. A question about the past
never calls the API. The reply carries:

- `as_of`: per data set, `data_through` (the newest date stored) and
  `last_sync`;
- `refreshed`, when anything was fetched (`ok`, `fresh`, or why it was
  skipped).

Always say how current the data is when it matters ("as of this morning",
"through Nov 26").

## The store, for `sql`

Units are normalized: meters, seconds, m/s, kcal, bpm. Dates are local
calendar dates (`YYYY-MM-DD`).

| Table or view | What it holds |
|---|---|
| `activities` | One row per workout. Key columns:<br>• `date`, `start_local`, `type` (Garmin key, e.g. `trail_running`), `sport` (`run`, `bike`, `swim`, `strength`, `multisport`, `other`);<br>• `duration_s`, `distance_m`, `avg_speed_mps`, `elevation_gain_m`, `avg_hr`, `max_hr`, `calories_kcal`, `avg_power_w`, `norm_power_w`, `avg_run_cadence_spm`, `avg_swolf`;<br>• `training_load`, `aerobic_te`, `anaerobic_te`, `te_label`;<br>• `hr_z0_s` … `hr_z5_s` (time in heart-rate zones);<br>• `is_parent` (a multisport parent; its legs have `parent_id`). |
| `daily` | Per day: `steps`, `resting_hr`, `stress_avg`, `stress_*_s`, `bb_high`, `bb_low`, `bb_charged`, `bb_drained`, `moderate_min`, `vigorous_min`, `total_kcal` |
| `sleep` | Per night (dated by the morning): `sleep_s`, `deep_s`, `rem_s`, `light_s`, `awake_s`, `score`, `avg_respiration`, `avg_hr`, `avg_sleep_stress` |
| `hrv` | Per night: `last_night_avg`, `last_night_high`, `weekly_avg`, `baseline_low`, `baseline_high`, `status`. Nights before Garmin's own summaries have `source` `computed`: averages of the night's readings, without baseline or status |
| `readiness`, `v_readiness_daily` | Readiness score and its factors; the view keeps the morning score |
| `garmin_load` | Garmin's own acute and chronic load and ratio (exports only) |
| `training_status` | Garmin's training status, e.g. PRODUCTIVE, MAINTAINING (exports only) |
| `vo2max` | Per `date` and `sport` (`RUNNING`, `CYCLING`) |
| `race_predictions` | `t5k_s`, `t10k_s`, `half_s`, `marathon_s` |
| `health_status` | Per day and `metric` (HRV, HR, SPO2, SKIN_TEMP_C, RESPIRATION), with Garmin's Health Status baseline |
| `biometrics` | `lactate_threshold_hr`, `lactate_threshold_speed`, `vo2max_running` |
| `body_battery` | Per day: `charged`, `drained`, `samples` (JSON array of `[local time, level]`, every 15 minutes) and `events` (JSON array of sleep, nap, activity, recovery and stress periods with `start`, `end` and `impact`). From the API only, since the first sync |
| `intraday` | Per day: `hr`, `stress`, `body_battery`, `respiration`, each a JSON array of 288 values, one per 5 minutes from local midnight (null: no reading). From the export's monitoring files; after the export, `hr` from the API. Prefer the `day` command to reading these |
| `night` | Per night (dated by the morning): `stages` (JSON `[start, end, stage]`, local time) and `hrv_readings` (JSON `[time, ms]`). Stages come from exports only. Prefer the `night` command |
| `activity_detail` | Per activity with an original file: `records`, `has_power`, `has_hr`, `norm_power_w`, `decoupling_pct`, `efficiency_factor` (m/s per bpm for runs, W per bpm for rides) |
| `laps`, `swim_lengths` | Per activity, by `idx`: durations, distance, HR, speed, power, cadence; lengths with `strokes` and `swim_stroke` |
| `curves` | Best efforts per activity: `kind` `power` (x = seconds, value = watts) or `run_time` (x = meters, value = seconds) |
| `weight`, `personal_records`, `endurance_score`, `hill_score` | As named |
| `acclimation` | Per day: `heat_pct` (heat acclimation), `altitude_acclimation_m`, `current_altitude_m`. Exports only |
| `zones` | Per `kind` (`hr`, `power`) and `sport`: `method`, `threshold` (lactate threshold HR, or FTP in watts), `zone_floors` (JSON). Heart-rate zones stay current from the API; power zones come from exports |
| `activity_workouts` | The structured workout an activity followed: `name`, `sport`, `phrase` (Garmin's label for a suggested workout), `steps` (JSON). From the API, as activities sync, back one year |
| `workouts`, `scheduled_workouts` | The owner's workout library (`name`, `sport`, `steps`) and when each is scheduled (`date`). Exports only, so as of the last export |
| `events` | Calendar events: `date`, `name`, `type`, `race`, `primary_event` (the owner's main goal), `training_event` |
| `thresholds` | The owner's own: `kind` (ftp, lthr, css), `sport`, `value`, `date` from which it applies, `note` |
| `goals` | The owner's goals: `goal_id`, `name`, `date`, `sport`, `priority`, `target`, `notes`, `status` (active, done, dropped), `event_id`. Set by the owner only; no import touches them `start` (when its plan begins) |
| `hydration` | Per day: `intake_ml` (empty when nothing was logged), `goal_ml`, `activity_intake_ml`, `sweat_loss_ml` (Garmin's estimate). From exports and the API |
| `nutrition` | Per day logged: `kcal`, `carbs_g`, `protein_g`, `fat_g`, their goals (`goal_*`, adjusted for activity), `meals` (JSON). From the API, fetched when `nutrition` asks |
| `fitness_age` | Per date: `fitness_age`, `chronological_age`, and from exports the ages reachable by healthy weight or activity. Kept current from the API |
| `v_daily_health` | One row per day joining daily, sleep, HRV and readiness |
| `v_weekly_volume` | Per week (Monday) and sport: `sessions`, `hours`, `km`, `garmin_load` |

**Rules for `sql`:**

- Leave multisport parents out of totals: `WHERE COALESCE(is_parent, 0) = 0`.
- Every table also has `source` (`export` or `api`) and `raw`, the record as
  Garmin sent it. Select `raw` only for a field the columns lack, and only
  for a few rows.

## Handling the data

- **Quote dates and numbers from the output.** Never estimate a value you can
  read.
- **Summarize; don't paste large dumps** into the conversation.
- **This is the owner's health data.** Share it only with the owner. Save it
  elsewhere (a memory system, a file) only when they ask, and then save
  summaries, not raw records.
