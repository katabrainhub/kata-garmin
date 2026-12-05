# Data

## Where it comes from

- **History:** Garmin's bulk export (Garmin Connect → Account → *Export
  Your Data*): activities and their original files, daily summaries, sleep,
  HRV, readiness, training status and load, VO2max, race predictions,
  records, heat and altitude acclimation, zones and FTP, scheduled workouts
  and calendar events, fitness age, hydration, and what the watch records
  all day.
- **New data:** the official [Garmin Connect Personal
  API](https://developer.garmin.com/gc-developer-program/personal/swagger-docs/).
  The store refreshes itself when a question needs newer data than it holds;
  a question about the past never calls the API. Food logs come from the API
  only, a call per day, when `nutrition` asks (two weeks back at first).
- **Not read:** Garmin's weekly training report file holds only the report's
  layout, not its numbers; about 7,000 of an export's files are of types
  Garmin does not document.

## A new export

Exports bring what the API does not: stress, breathing rate and sleep stages
through the day, readiness, training status, race predictions. Download a
fresh one every few months (`garmin status` suggests it after 60 days), put
it in the exports folder, and load it:

```sh
garmin import            # the newest export waiting in the exports folder
garmin import <path>     # or one elsewhere
```

`status` lists an export that is waiting, and OpenClaw's daily review mentions it.

- **A snapshot of the store comes first** (`--no-snapshot` skips it).
- **Then the summaries, workout detail and all-day data are merged,** and
  the command lists what changed per table. `--summaries-only` stops after
  the summaries; `import-fit` and `import-monitoring` rerun one part.
- **Nothing is deleted:**
  - data the API brought since the last export stays, since an export row
    never replaces an API row;
  - the export adds the data only it carries, and fills in the stress,
    breathing rate and sleep stages the API left empty on recent days.
- **Workout detail already in the store** is kept, and points at the new
  export's files from then on, so the older export can be deleted.
- **Followed workouts:** as activities sync, each one (back a year) is
  checked once for the structured workout it ran on the watch, which `plan`
  and `activity` show. Fitness age and heart-rate zones stay current from the
  API between exports.
- **After an upgrade that adds export data,** the first command loads it
  from the export imported last, once. If that export has moved, `status`
  says so, and the next `garmin import` loads it.
- **Nights before Garmin's own HRV summaries** get a nightly HRV computed
  from their readings (the average without the lowest tenth, which matches
  Garmin's own figure), marked `computed`, so `trends hrv` covers the whole
  history. A summary from Garmin always replaces a computed one.

## How the data is kept

- **Rows and their sources.** Every row keeps typed columns, the raw record
  as Garmin sent it, its source (`export` or `api`) and when it was fetched.
  An API row always wins over an export row.
- **Units are normalized:** the export's centimeters, milliseconds and
  kilojoules become meters, seconds and kcal.
- **Load** is Garmin's per-activity training load where the watch recorded
  it. Earlier activities use a heart-rate estimate (TRIMP) scaled to
  Garmin's numbers. Acute and chronic load are 7- and 28-day exponentially
  weighted averages, reported as weekly equivalents.
- **Refreshing.** A sync resumes three days early (sleep and HRV are revised
  after the fact). It runs in date windows, and respects a cooldown, a daily
  call budget and the server's retry signals.
- **Export-only metrics.** Readiness, training status, Garmin's own load
  ratio, race predictions and endurance and hill scores are not in the API.
  They come from re-importing a newer export.

## Workout detail

`import-fit` reads the original workout files (FIT) in the export. New
activities get theirs as they sync, one download each. Per workout, the
stores keep:

- laps and pool lengths;
- normalized power;
- best average power for 5 s to 60 min, and fastest times from 400 m to the
  marathon;
- aerobic decoupling and efficiency factor.

Second-by-second data is decoded from the original file when asked for (on a
machine that lacks the file, it is downloaded once), and never stored. Power
readings above 1,600 W are treated as meter spikes.

Decoding uses Garmin's official FIT SDK. Its license allows use but not
redistribution, so it is not in this repository: `garmin setup --fit-sdk
--accept-fit-license` downloads it from PyPI at a pinned version and hash,
into the data folder (`install.sh` also puts one beside each copy it
installs; `--no-fit-sdk` skips it). By installing it you accept Garmin's FIT
Protocol License.

## All-day monitoring

`import-monitoring` reads the rest of the export's original files: what the
watch records all day, and each night. It takes about two minutes for a
large export.

- **A day** goes on a 5-minute grid from local midnight (`intraday`): heart
  rate, stress, Body Battery and respiration.
- **A night** keeps its sleep stages and its HRV readings, every 5 minutes
  (`night`). It is dated like `sleep` and `hrv`: the morning it ended.
- **After the export,** the API adds heart rate and HRV readings as they
  are asked for, and the daily Body Battery reports fill that line. Stress,
  respiration and sleep stages come only from exports, so a fresh export
  every few months brings them up to date.
- **Checked against Garmin's own figures:**
  - the imported stages add up to each night's summary;
  - Body Battery highs and lows match the daily figures;
  - stress averages are within a few points.
- **Steps through the day are left out:** the watch's step counters did not
  add up to the daily totals. The daily totals are in `daily`.
- **Some files are not read:** about 7,000 of an export's files are of types
  Garmin does not document, and they are skipped.

## Backups

```sh
garmin backup                    # a snapshot now, into backups/ beside the store (the newest 14 are kept)
garmin backup schedule 03:45     # every night (macOS: a launchd job)
garmin backup unschedule
garmin restore FILE --yes        # replace the store with a snapshot; the current one is kept beside it
```

- **A snapshot** is SQLite's `VACUUM INTO`, so it is consistent while the
  store is in use. It is checked with `integrity_check` and gzip-compressed,
  as `kata-garmin-store-<UTC time>.db.gz`, readable only by you.
- **Snapshots are not encrypted,** like the store itself: keep them where the
  store is trusted.
- **On macOS,** programs that launchd starts cannot reach an external drive,
  so the nightly job runs the CLI inside Docker (a pinned `python:3.11-slim`),
  which already has that access.

## Settings

The CLI reads, in order: environment variables, then one conf file
(`GARMIN_CONF`, else a `<executable>.conf` beside the executable, else the
per-user `~/.config/kata-garmin/garmin.conf`), then defaults. A value that
still reads `${...}` counts as unset: a plugin client left its placeholder
unexpanded.

| Setting | Environment | Conf key | Default |
|---|---|---|---|
| Store file | `GARMIN_STORE` | `store` | `~/.local/share/kata-garmin/store.db` (or `~/.kata-garmin/store.db` where one exists) |
| Your time zone | `GARMIN_TIMEZONE` | `timezone` | the system's |
| Chart renderer | `GARMIN_RENDERER` | `renderer` | the one `garmin setup` downloaded, else `vl-convert` on the PATH |
| Charts folder | `GARMIN_CHARTS_DIR` | `charts_dir` | `charts/` beside the store |
| Exports folder (drop new exports here) | `GARMIN_EXPORTS_DIR` | `exports_dir` | `exports/` beside the store |
| API calls per day | `GARMIN_DAILY_BUDGET` | `daily_budget` | 300 |
| Minutes between syncs of one data set | `GARMIN_COOLDOWN_MINUTES` | `cooldown_minutes` | 15 |
| Minutes before "today" is stale | `GARMIN_STALE_MINUTES` | `stale_minutes` | 60 |

**The API key** is read from `GARMIN_TOKEN` (or `GARMIN_PERSONAL_API_KEY`),
then the file `env_file` names, then the system keychain (macOS Keychain,
or the Secret Service on Linux), then
`~/.config/garmin/connect-personal-api-key`. `garmin status` says which.
`GARMIN_DATA` moves the data folder (`~/.local/share/kata-garmin`), where
`garmin setup` puts the FIT SDK and the renderer.

**Private by default:** the store and its working files, the token cache,
downloaded workout files and charts are readable by their owner only
(0600), and so are the folders kata-garmin creates and its data folder.
Folders you choose keep their own permissions.

**`GARMIN_API_BASE`** (`api_base`) is for testing only: the API key goes to
that address, so only Garmin's own hosts over HTTPS, or a local address for
a test server, are accepted.
