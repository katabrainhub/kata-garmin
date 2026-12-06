# Commands

The CLI is `garmin` (`bin/garmin` in a checkout or a plugin's folder). The
MCP tools are the same commands under the same names, with a few folded
together to keep the tool list short: `daily` covers `sleep`, `hrv` and
`readiness`; `fitness` covers `records` and the thresholds in force; `plan`
covers `goals`; `sql` without a statement covers `schema`.

| Command | Answers |
|---|---|
| `status` | What the store holds per data set, the last sync, the next step |
| `activities [--days N] [--sport run\|bike\|swim\|strength] [--type KEY]` | Activities in a window |
| `activity ID` | One activity in full, with a multisport race's legs and its computed detail |
| `laps ID`, `samples ID [--every N]` | Laps and pool lengths; the workout over time from its original file |
| `curves power\|run [--days N] [--compare-days N]` | Best efforts: power by duration, run time by distance |
| `daily`, `sleep`, `hrv`, `readiness [--days N \| --from --to]` | Daily health; `daily` carries readiness, its feedback and recovery time |
| `day [DATE] [--every N]`, `night [DATE]` | A day through the hours (heart rate, stress, Body Battery, respiration); a night's sleep stages and HRV readings |
| `load [--weeks N]` | Weekly volume per sport, acute and chronic load and their ratio |
| `plan [--back N] [--ahead N]` | Your goals, scheduled workouts against what was done, workouts followed, and calendar events |
| `goals [--all]` | Your goals, with weeks to go, and calendar events that could become one |
| `goal add NAME\|--event ID [--date D] [--sport S] [--priority A\|B\|C] [--target T] [--notes N] [--start D]`, `goal set ID ...`, `goal done\|drop\|delete ID` | Set the goals the coach judges against. Notes are free text; `brain: <page>` in them points an agent with a memory skill (KataBrain's, for example) to the page with the plan behind the goal. Each store keeps its own goals |
| `thresholds` | The thresholds in force per sport (yours first, from their date on, else Garmin's zones), every one you set, and Garmin's own |
| `threshold set ftp\|lthr\|css run\|bike\|swim VALUE [--date D] [--note N]`, `threshold delete ID` | Record a threshold you tested or chose (FTP in W, threshold heart rate in bpm, CSS in seconds per 100 m). Sessions from its date on are rated against it |
| `signals [--days N]` | Each morning's recovery signals (resting HR, HRV, breathing, overnight stress, sleep score) against their baselines: watch when two kinds are off, alert when three line up |
| `patterns KIND [--weeks N]` | `sleep_timing`, `stress_by_hour`, `recovery` (the nights after hard days) or `heat_drift` (drift against heat acclimation) |
| `nutrition [--days N]` | Food and drink logged in Garmin Connect against goals, and Garmin's sweat-loss estimate per session |
| `intensity [--weeks N]` | Per week and sport: minutes per heart-rate zone and the low/moderate/high split, minutes per power zone, training stress. Per session: intensity factor (power against FTP) or share of threshold heart rate, and training stress; an hour at threshold scores 100, against today's thresholds |
| `trends METRIC [--weeks N]` | One metric per week against its 60-day baseline |
| `chart PRESET [--days N] [--theme dark\|light] [--format png\|svg\|html\|spec]` | A dashboard-style chart: `kpis`, `pmc`, `sleep`, `body-battery`, `hrv`, `body-battery-curve` (`--hours N`), `day` and `night` (`--to DATE`), `activity` (`--id N`), `power-curve` and `run-curve` (`--compare-days N`), `weekly-volume` (`--compare-days N`), `fitness-trend`, and two reports, `week-report` and `season-report`, each written as a PNG card, a PDF and an HTML page |
| `fitness` | VO2max, race predictions, training status, heart-rate and power zones with FTP, the thresholds in force, fitness age, heat and altitude acclimation, upcoming events, personal records |
| `records` | Personal records |
| `sql "SELECT ..."` | Any read-only query (`schema` lists the tables) |
| `dashboard [--port N] [--no-open]` | A live dashboard in your browser, served on this machine only (see below) |
| `mcp` | The commands as an MCP server over stdio (see below) |
| `import PATH`, `import-fit [PATH]`, `import-monitoring [PATH]`, `sync [--dataset X]`, `auth` | Loading and refreshing: `import` does all of it (snapshot, summaries, workout detail, all-day data); `import-fit` and `import-monitoring` rerun one part |

Output is compact JSON, or `--format md`. `--offline` never calls the API.

The `trends` metrics are listed in `skills/garmin-data/SKILL.md`; a wrong
name comes back with the full list.

## Charts

The `chart` presets build a Vega-Lite spec from the store and draw it with
[vl-convert](https://github.com/vega/vl-convert). It is one static binary,
and it bundles its font, so it needs no system fonts:
`garmin setup --renderer-download` installs it. Charts are written to
`charts_dir`, by default `charts/` beside the store.

The `charts` skill gives agents the same house style for any other data,
with no drawing code: they hand a Vega-Lite spec to the `render` tool, which
returns the image. `garmin chart-theme dark|light` prints the theme.

## The dashboard

`garmin dashboard` serves a dashboard to your browser and opens it. Ctrl-C
stops it.

- **Views:** an overview (the week's card, the load and recovery gauges,
  the load chart), training, recovery, fitness, workouts and a single day.
  You choose the window and the end date.
- **Workouts:** a table of the window's workouts, filtered by sport. Choose
  one to see it over time: heart rate with pace or power, laps and
  elevation.
- **Live:** each view refreshes its data from the API first, as the
  commands do (`--offline` never calls it), and the page redraws every ten
  minutes while it is in view.
- **On this machine only:**
  - it listens on 127.0.0.1, by default port 8787;
  - it answers only the browser that opened its link, which carries a
    token made at start;
  - the page runs only its own scripts and loads nothing from elsewhere.
  To see it from another machine, use an SSH tunnel rather than exposing
  the port.

## The MCP server

`garmin mcp` serves the reading commands to an MCP client over stdio:

- **Tools:** each tool answers as its command does, refreshed from the API
  first, with `as_of`.
- **Charts** come back as images.
- **Prompts:** `review` and `readiness` come with the coach's guidance.
- **Goals:** `plan` lists them; the `goal` tool changes them, only on the
  owner's word. The server's instructions tell every client how a goal's
  `brain: <page>` note links it to a plan kept in a memory.
