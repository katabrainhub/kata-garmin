---
name: charts
description: Draw clear, good-looking charts from any data (training and health, stocks and markets, anything tabular) as a PNG for chat or an interactive HTML page, in one consistent house style, without writing drawing code. Use whenever the owner asks for a chart, graph, plot or visual, or when a review would read better with one.
---

# Charts

## 1. A preset, when one fits

Garmin data has ready-made charts in a dashboard style. The garmin `chart`
tool builds one from the store and returns the image, with `preset` and the
options below.

| Preset | Shows | Default window |
|---|---|---|
| `kpis` | Gauges: chronic and acute load, form (fitness minus fatigue), workload ratio, Body Battery and sleep score, each with its own date | today (load gauges scaled over the last 90 days) |
| `pmc` | Performance Management Chart: daily load, CTL (fitness), ATL (fatigue), TSB (form) | 28 days |
| `sleep` | Sleep stages per night, and the sleep score | 14 days |
| `body-battery` | Body Battery high and low per day, and average stress | 14 days |
| `hrv` | Overnight HRV against its 60-day baseline, and resting HR | 28 days |
| `body-battery-curve` | Body Battery through the day, with sleep, naps and workouts shaded and their impact | 30 hours (`hours`) |
| `day` | One day through the hours: heart rate; stress by level with Body Battery; respiration; sleep shaded | the day (`to`) |
| `night` | One night (dated by the morning): sleep stages as a hypnogram, then HRV readings and heart rate | the night (`to`) |
| `activity` | One workout over time: heart rate with pace (runs) or power (rides), laps shaded, elevation | `activity_id` |
| `power-curve` | Best power for each duration, against the year before (`compare_days`) | 90 days |
| `run-curve` | Best pace for each distance, against the year before | 90 days |
| `weekly-volume` | Hours per sport per week, sessions above each bar; `compare_days` adds the earlier period's weekly average as a dashed line | 84 days |
| `fitness-trend` | VO2max (running, cycling) as recorded, gaps left visible, and Garmin's race predictions per distance | 365 days |
| `week-report` | Through the garmin `report` tool (`period` week). The week as a report, in three files: a PNG card (hours, sessions, training stress, sleep, HRV, signals; returned as the image), a PDF of every section, and an HTML page (charts pre-drawn, interactive where scripts run) | the 7 days to `to` |
| `season-report` | Through the `report` tool (`period` season). The season so far, the same three files: volume, load and form, intensity, fitness, weekly recovery, thresholds set | from the A goal's plan start, else 26 weeks |

**Options:** `days`, and `to` (YYYY-MM-DD) for a different window;
`compare_days` for the curves and `weekly-volume`; `theme` light.

## 2. Anything else: a Vega-Lite spec, rendered

No code to write: describe the chart in JSON, and the garmin `render` tool
draws it in the house style and returns the image.

- **The spec:** Vega-Lite v5, with the data inline
  (`"data": {"values": [...]}`). Add no `config`: the theme supplies it.
  Width 640–860, height 260–340.
- **Options:** `name`, a short file name; `theme` light.
- **Look at the image once,** fix only real problems, then send it.

## Sending reports and charts

- **In a chat, send the PNG** the tool returns; for a report, attach its PDF
  too (the result gives `pdf`), which phones open as it is. Keep the HTML
  page for a laptop: chat apps may refuse or not run HTML files.
- **Never save a chart, a report or any health data into a folder that is
  synced or committed,** such as an agent's workspace or a memory: the tools
  already keep their files in kata-garmin's private charts folder.

## Rules

- **Title:** say what the chart shows, and put the date range and how
  current the data is in the subtitle. Units go in the axis titles. Name the
  source when it isn't obvious.
- **No raw personal data** anywhere but in the chart itself.

## Patterns

- **Two measures with two axes:** a `layer`, plus
  `"resolve": {"scale": {"y": "independent"}}`. Put the second axis on the
  right: `"axis": {"orient": "right", "grid": false}`.
- **Days on the x-axis in order:** use a text label (e.g. `"Nov 04"`) as an
  ordinal field with `"sort": {"field": "date", "op": "min"}`, or a
  temporal field.
- **One legend across layers:** put
  `"color": {"datum": "Series name", "scale": {"domain": [...], "range": [...]}}`
  on each layer, with the same domain and range everywhere.
- **Stacked bars:** a `fold` transform into key and value, then
  `"color": {"field": "key"}`.
- **Grouped bars:** `"xOffset": {"field": "key"}`.
- **A range or baseline band:** an `area` mark with `y` and `y2`, at opacity
  around 0.15.
- **Stocks:**
  - **Candlesticks:** a `rule` from low to high plus a `bar` from open to
    close, colored by `close >= open`.
  - **Moving averages:** a `window` transform with `"op": "mean"` and
    `"frame": [-19, 0]` (20 days) or `[-49, 0]` (50 days).
  - **Volume:** a short second chart in a `vconcat`.
- **Comparing several stocks:** index each one to 100 at the start, using
  `joinaggregate` (first close) and `calculate`.
- **A 52-week range:** a `bar` from low to high, and a `tick` at the
  current price.

**Colors:** blue `#38bdf8`, purple `#c084fc`, green `#4ade80`, teal
`#2dd4bf`, orange `#f59e0b`, red `#f43f5e`, indigo `#818cf8`, deep blue
`#1d4ed8`. Stocks: up `#22c55e`, down `#ef4444`.
