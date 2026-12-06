"""Chart presets: Vega-Lite specs built from the store, in a dashboard style.

Each preset returns a complete Vega-Lite spec (data, encodings and theme
inline), so any Vega-Lite renderer draws it the same way. `render()` hands
it to vl-convert for a PNG, an SVG or a self-contained interactive HTML.
"""

import json
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

from . import analysis, monitor, store

SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
FONT = "Liberation Sans"  # bundled with vl-convert, so it renders without system fonts

PALETTE = {
    "ctl": "#38bdf8", "atl": "#c084fc", "tsb": "#4ade80", "load": "#1d4ed8",
    "deep": "#1d4ed8", "rem": "#818cf8", "light": "#38bdf8", "score": "#2dd4bf",
    "bb_high": "#14b8a6", "bb_low": "#1e4a6e", "stress": "#f59e0b",
    "hrv": "#a78bfa", "rhr": "#f87171", "good": "#2dd4bf", "warn": "#f59e0b", "bad": "#f43f5e",
    "awake": "#f472b6", "rest": "#38bdf8", "low": "#fcd34d", "medium": "#f59e0b", "high": "#ea580c",
    "respiration": "#818cf8",
    "run": "#fb923c", "bike": "#38bdf8", "swim": "#2dd4bf", "strength": "#a78bfa", "multisport": "#f472b6",
    "other": "#94a3b8",
}

THEMES = {
    "dark": {"background": "#0b1426", "card": "#101b31", "stroke": "#1e2a44", "grid": "#1a2742",
             "text": "#e2e8f0", "muted": "#94a3b8", "ring": "#1e293b"},
    "light": {"background": "#f8fafc", "card": "#ffffff", "stroke": "#e2e8f0", "grid": "#eef2f7",
              "text": "#0f172a", "muted": "#64748b", "ring": "#e2e8f0"},
}

PRESETS = {
    "kpis": ("Today's load, form and recovery as gauges", 90),
    "pmc": ("Performance Management Chart: daily load, fitness (CTL), fatigue (ATL), form (TSB)", 28),
    "sleep": ("Sleep stages per night and the sleep score", 14),
    "body-battery": ("Daily Body Battery range and average stress", 14),
    "hrv": ("Overnight HRV with its baseline, and resting heart rate", 28),
    "body-battery-curve": ("Body Battery through the day, with sleep, naps and workouts marked (--hours, default 30)", 30),
    "activity": ("One workout over time: heart rate with pace or power, laps shaded, elevation (--id)", 0),
    "power-curve": ("Best power for each duration in the window, against the year before (--compare-days)", 90),
    "run-curve": ("Best running pace for each distance in the window, against the year before", 90),
    "day": ("One day through the hours: heart rate, stress, Body Battery and respiration, sleep shaded (--to)", 1),
    "night": ("One night: sleep stages, HRV readings and heart rate (--to: the morning it ended)", 1),
    "weekly-volume": ("Hours per sport per week, with sessions; --compare-days adds the earlier period's average",
                      84),
    "fitness-trend": ("VO2max (running, cycling) as recorded, gaps left visible, and race predictions", 365),
    "week-report": ("The week as a report: a PNG card for a chat, a PDF for a phone, an HTML page for a laptop", 7),
    "season-report": ("The season so far as a report (from the A goal's plan start, else 26 weeks): card, PDF and "
                      "HTML", 0),
}

# Which data sets each preset reads (for refresh-on-read).
NEEDS = {"kpis": ("activities", "daily", "sleep"), "pmc": ("activities",), "sleep": ("sleep",),
         "body-battery": ("daily",), "hrv": ("hrv", "daily"), "body-battery-curve": ("body_battery",),
         "activity": (), "power-curve": ("activities",), "run-curve": ("activities",),
         "day": ("intraday", "body_battery", "night"), "night": ("night", "sleep", "hrv", "intraday"),
         "weekly-volume": ("activities",), "fitness-trend": ("vo2max",),
         "week-report": ("activities", "daily", "sleep", "hrv"),
         "season-report": ("activities", "daily", "sleep", "hrv", "vo2max")}


def config(theme: str) -> dict:
    t = THEMES[theme]
    return {
        "background": t["background"],
        "padding": 20,
        "font": FONT,
        "view": {"fill": t["card"], "stroke": t["stroke"], "cornerRadius": 12, "strokeWidth": 1},
        "title": {"color": t["text"], "fontSize": 17, "fontWeight": 700, "anchor": "start",
                  "subtitleColor": t["muted"], "subtitleFontSize": 12, "offset": 14},
        "axis": {"gridColor": t["grid"], "domain": False, "ticks": False, "labelColor": t["muted"],
                 "titleColor": t["muted"], "labelFontSize": 11, "titleFontSize": 11, "titleFontWeight": 400,
                 "labelPadding": 6},
        "legend": {"orient": "top", "direction": "horizontal", "labelColor": t["text"], "labelFontSize": 12,
                   "title": None, "symbolType": "square", "symbolSize": 140, "columnPadding": 18},
        "concat": {"spacing": 14},
        # Custom charts get the house colors without naming them.
        "range": {"category": ["#38bdf8", "#c084fc", "#4ade80", "#f59e0b", "#2dd4bf", "#f43f5e", "#818cf8", "#1d4ed8"]},
        "mark": {"color": "#38bdf8"},
        "text": {"color": t["text"], "font": FONT},
    }


def _label(d: str) -> str:
    return date.fromisoformat(d).strftime("%b %d")


def _window(days: int, end: date) -> tuple[str, str]:
    return (end - timedelta(days=days - 1)).isoformat(), end.isoformat()


def _x(axis_extra=None) -> dict:
    axis = {"labelAngle": -40, "labelOverlap": True}
    axis.update(axis_extra or {})
    # Sorted by date explicitly: an ordinal axis otherwise takes the order of the first layer drawn.
    return {"field": "label", "type": "ordinal", "sort": {"field": "date", "op": "min"}, "title": None, "axis": axis}


def _legend(domain, colors) -> dict:
    return {"domain": list(domain), "range": list(colors)}


def _base(title: str, subtitle: str, theme: str, width: int = 860, height: int = 320) -> dict:
    return {"$schema": SCHEMA, "title": {"text": title, "subtitle": subtitle},
            "width": width, "height": height, "config": config(theme)}


# --- presets -----------------------------------------------------------------------


def pmc(conn, days: int, end: date, theme: str) -> dict:
    start = end - timedelta(days=days - 1)
    series, _ = analysis.load_series(conn, start, end)
    rows = [{"date": p["date"], "label": _label(p["date"]), "load": p["load"], "ctl": p["chronic"],
             "atl": p["acute"], "tsb": round((p["chronic"] - p["acute"]) / 7, 1)} for p in series]
    names = ("CTL (Fitness)", "ATL (Fatigue)", "TSB (Form)", "Daily Load")
    scale = _legend(names, (PALETTE["ctl"], PALETTE["atl"], PALETTE["tsb"], PALETTE["load"]))
    tooltip = [{"field": "date", "title": "Date"}, {"field": "load", "title": "Load"},
               {"field": "ctl", "title": "CTL"}, {"field": "atl", "title": "ATL"}, {"field": "tsb", "title": "TSB"}]
    left = {"title": "Load / CTL / ATL"}
    spec = _base("Performance Management Chart (PMC)",
                 f"{days}-day load · CTL (fitness) · ATL (fatigue) · TSB (form) · through {end:%b %d, %Y}", theme)
    spec.update({
        "data": {"values": rows},
        "encoding": {"x": _x()},
        "layer": [
            {"layer": [
                {"mark": {"type": "bar", "opacity": 0.75, "cornerRadiusEnd": 2, "width": {"band": 0.6}},
                 "encoding": {"y": {"field": "load", "type": "quantitative", **left},
                              "color": {"datum": names[3], "scale": scale}, "tooltip": tooltip}},
                {"mark": {"type": "area", "opacity": 0.12, "interpolate": "monotone", "color": PALETTE["ctl"]},
                 "encoding": {"y": {"field": "ctl", "type": "quantitative", **left}}},
                {"mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                          "point": {"filled": True, "size": 28}},
                 "encoding": {"y": {"field": "ctl", "type": "quantitative", **left},
                              "color": {"datum": names[0], "scale": scale}, "tooltip": tooltip}},
                {"mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                          "point": {"filled": True, "size": 28}},
                 "encoding": {"y": {"field": "atl", "type": "quantitative", **left},
                              "color": {"datum": names[1], "scale": scale}, "tooltip": tooltip}},
            ]},
            {"mark": {"type": "line", "strokeWidth": 2, "strokeDash": [5, 4], "interpolate": "monotone"},
             "encoding": {"y": {"field": "tsb", "type": "quantitative", "title": "TSB (Form)",
                                "axis": {"orient": "right", "grid": False}},
                          "color": {"datum": names[2], "scale": scale}, "tooltip": tooltip}},
        ],
        "resolve": {"scale": {"y": "independent"}},
    })
    return spec


def sleep(conn, days: int, end: date, theme: str) -> dict:
    start, stop = _window(days, end)
    rows = []
    for r in conn.execute("SELECT date, deep_s, rem_s, light_s, sleep_s, score FROM sleep "
                          "WHERE date BETWEEN ? AND ? ORDER BY date", (start, stop)):
        base = {"date": r["date"], "label": _label(r["date"]), "score": r["score"],
                "hours": round((r["sleep_s"] or 0) / 3600, 2)}
        for stage, key in (("Deep (h)", "deep_s"), ("REM (h)", "rem_s"), ("Light (h)", "light_s")):
            rows.append({**base, "stage": stage, "h": round((r[key] or 0) / 3600, 2)})
    names = ("Sleep Score", "Deep (h)", "REM (h)", "Light (h)")
    scale = _legend(names, (PALETTE["score"], PALETTE["deep"], PALETTE["rem"], PALETTE["light"]))
    spec = _base("Sleep Architecture & Overnight Score",
                 f"{days}-day stages (deep · REM · light) and score · through {end:%b %d, %Y}", theme, 640, 300)
    spec.update({
        "data": {"values": rows},
        "encoding": {"x": _x()},
        "layer": [
            {"mark": {"type": "bar", "cornerRadiusEnd": 2, "width": {"band": 0.72}},
             "encoding": {"y": {"field": "h", "type": "quantitative", "stack": "zero", "title": "Hours"},
                          "color": {"field": "stage", "type": "nominal", "scale": scale},
                          "order": {"field": "stage_order", "type": "quantitative"},
                          "tooltip": [{"field": "date"}, {"field": "stage"}, {"field": "h", "title": "hours"}]},
             "transform": [{"calculate": "indexof(['Deep (h)', 'REM (h)', 'Light (h)'], datum.stage)",
                            "as": "stage_order"}]},
            {"transform": [{"filter": "datum.stage === 'Deep (h)' && datum.score != null"}],
             "mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                      "point": {"filled": True, "size": 34}},
             "encoding": {"y": {"field": "score", "type": "quantitative", "title": "Score",
                                "scale": {"domain": [40, 100]}, "axis": {"orient": "right", "grid": False}},
                          "color": {"datum": names[0], "scale": scale},
                          "tooltip": [{"field": "date"}, {"field": "score"}, {"field": "hours", "title": "hours slept"}]}},
        ],
        "resolve": {"scale": {"y": "independent"}},
    })
    return spec


def body_battery(conn, days: int, end: date, theme: str) -> dict:
    start, stop = _window(days, end)
    rows = []
    for r in conn.execute("SELECT date, bb_high, bb_low, stress_avg FROM daily "
                          "WHERE date BETWEEN ? AND ? ORDER BY date", (start, stop)):
        base = {"date": r["date"], "label": _label(r["date"]), "stress": r["stress_avg"]}
        rows.append({**base, "series": "BB High", "v": r["bb_high"]})
        rows.append({**base, "series": "BB Low", "v": r["bb_low"]})
    names = ("Stress %", "BB High", "BB Low")
    scale = _legend(names, (PALETTE["stress"], PALETTE["bb_high"], PALETTE["bb_low"]))
    y = {"type": "quantitative", "title": "0–100 scale", "scale": {"domain": [0, 100]}}
    spec = _base("Daily Body Battery Range & Stress",
                 f"{days}-day peak and low, and average stress · through {end:%b %d, %Y}", theme, 640, 300)
    spec.update({
        "data": {"values": rows},
        "encoding": {"x": _x()},
        "layer": [
            {"mark": {"type": "bar", "cornerRadiusEnd": 2},
             "encoding": {"y": {"field": "v", **y}, "xOffset": {"field": "series", "sort": ["BB High", "BB Low"]},
                          "color": {"field": "series", "type": "nominal", "scale": scale},
                          "tooltip": [{"field": "date"}, {"field": "series"}, {"field": "v", "title": "value"}]}},
            {"transform": [{"filter": "datum.series === 'BB High' && datum.stress != null"}],
             "mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                      "point": {"filled": True, "size": 34}},
             "encoding": {"y": {"field": "stress", **y}, "color": {"datum": names[0], "scale": scale},
                          "tooltip": [{"field": "date"}, {"field": "stress", "title": "stress"}]}},
        ],
    })
    return spec


def _rolling_baseline(conn, start: str, stop: str, days: int = 60) -> dict:
    """Per date: mean and SD of overnight HRV over the previous `days` nights (inclusive)."""
    first = (date.fromisoformat(start) - timedelta(days=days)).isoformat()
    points = [(r[0], r[1]) for r in conn.execute(
        "SELECT date, last_night_avg FROM hrv WHERE date BETWEEN ? AND ? AND last_night_avg > 0 ORDER BY date",
        (first, stop))]
    out = {}
    for d, _ in points:
        if d < start:
            continue
        lower = (date.fromisoformat(d) - timedelta(days=days - 1)).isoformat()
        values = [v for dd, v in points if lower <= dd <= d]
        if len(values) >= 14:
            mean = sum(values) / len(values)
            sd = (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5
            out[d] = (round(mean - sd, 1), round(mean + sd, 1))
    return out


def hrv(conn, days: int, end: date, theme: str) -> dict:
    start, stop = _window(days, end)
    band = _rolling_baseline(conn, start, stop)
    rows = []
    for r in conn.execute(
            "SELECT d.date, h.last_night_avg AS hrv, h.weekly_avg, d.resting_hr AS rhr "
            "FROM daily d LEFT JOIN hrv h ON h.date = d.date WHERE d.date BETWEEN ? AND ? ORDER BY d.date",
            (start, stop)):
        low, high = band.get(r["date"], (None, None))
        rows.append(dict(r) | {"label": _label(r["date"]), "baseline_low": low, "baseline_high": high})
    names = ("HRV (ms)", "HRV 7-day avg", "Resting HR (bpm)")
    scale = _legend(names, (PALETTE["hrv"], PALETTE["hrv"], PALETTE["rhr"]))
    left = {"type": "quantitative", "title": "HRV (ms)", "scale": {"zero": False}}
    tooltip = [{"field": "date"}, {"field": "hrv", "title": "HRV"}, {"field": "weekly_avg", "title": "7-day avg"},
               {"field": "baseline_low", "title": "baseline low"}, {"field": "baseline_high", "title": "baseline high"},
               {"field": "rhr", "title": "resting HR"}]
    spec = _base("Overnight HRV & Resting Heart Rate",
                 f"{days} days · band: your 60-day HRV baseline (mean ± 1 SD) · through {end:%b %d, %Y}",
                 theme, 640, 300)
    spec.update({
        "data": {"values": rows},
        "encoding": {"x": _x()},
        "layer": [
            {"layer": [
                {"transform": [{"filter": "datum.baseline_low != null"}],
                 "mark": {"type": "area", "opacity": 0.14, "color": PALETTE["hrv"], "interpolate": "monotone"},
                 "encoding": {"y": {"field": "baseline_low", **left}, "y2": {"field": "baseline_high"}}},
                {"transform": [{"filter": "datum.weekly_avg != null"}],
                 "mark": {"type": "line", "strokeWidth": 1.5, "strokeDash": [4, 3], "interpolate": "monotone"},
                 "encoding": {"y": {"field": "weekly_avg", **left}, "color": {"datum": names[1], "scale": scale}}},
                {"transform": [{"filter": "datum.hrv != null"}],
                 "mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                          "point": {"filled": True, "size": 30}},
                 "encoding": {"y": {"field": "hrv", **left}, "color": {"datum": names[0], "scale": scale},
                              "tooltip": tooltip}},
            ]},
            {"transform": [{"filter": "datum.rhr != null"}],
             "mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                      "point": {"filled": True, "size": 30}},
             "encoding": {"y": {"field": "rhr", "type": "quantitative", "title": "Resting HR (bpm)",
                                "scale": {"zero": False}, "axis": {"orient": "right", "grid": False}},
                          "color": {"datum": names[2], "scale": scale}, "tooltip": tooltip}},
        ],
        "resolve": {"scale": {"y": "independent"}},
    })
    return spec


def _clock(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60}:{rem % 60:02d}"


def activity(act: dict, series: list[dict], laps: list[dict], theme: str) -> dict:
    """One workout over time. `series` holds 10-second averages; laps come from the FIT file."""
    t = THEMES[theme]
    sport = act.get("sport")
    has_power = any(p.get("power") for p in series)
    second, second_title, second_color = (
        ("pace_min_km", "Pace (min/km)", PALETTE["ctl"]) if sport == "run" and any(p.get("pace_min_km") for p in series)
        else ("power", "Power (W)", PALETTE["atl"]) if has_power
        else ("speed_kmh", "Speed (km/h)", PALETTE["ctl"]))
    rows = []
    for p in series:
        row = {"min": p["min"], "hr": p.get("hr"), "altitude": p.get("altitude"), "power": p.get("power"),
               "pace_min_km": p.get("pace_min_km") if p.get("pace_min_km") and p["pace_min_km"] < 15 else None,
               "speed_kmh": round(p["speed"] * 3.6, 1) if p.get("speed") else None}
        rows.append(row)
    starts, bands, offset = [], [], 0.0
    for lap in laps:
        duration = (lap.get("elapsed_s") or lap.get("duration_s") or 0) / 60
        bands.append({"from": round(offset, 2), "to": round(offset + duration, 2), "n": f"L{lap['idx'] + 1}",
                      "odd": lap["idx"] % 2})
        offset += duration
    if len(bands) > 40:
        bands = []
    names = ("Heart rate (bpm)", second_title)
    scale = _legend(names, (PALETTE["rhr"], second_color))
    x = {"field": "min", "type": "quantitative", "title": "Minutes", "scale": {"nice": False}}
    summary = " · ".join(v for v in (
        act.get("date"), act.get("type"),
        _clock(act["duration_s"]) if act.get("duration_s") else None,
        f"{act['distance_m'] / 1000:.2f} km" if act.get("distance_m") else None,
        f"avg HR {act['avg_hr']:.0f}" if act.get("avg_hr") else None) if v)
    main = {
        "width": 860, "height": 280,
        "layer": [
            {"data": {"values": bands}, "mark": {"type": "rect", "opacity": 0.08, "color": t["muted"]},
             "transform": [{"filter": "datum.odd == 1"}],
             "encoding": {"x": {"field": "from", **{k: v for k, v in x.items() if k != "field"}}, "x2": {"field": "to"}}},
            {"data": {"values": rows}, "layer": [
                {"mark": {"type": "line", "strokeWidth": 2, "invalid": "break-paths-show-domains"},
                 "encoding": {"x": x, "y": {"field": "hr", "type": "quantitative", "title": names[0],
                                            "scale": {"zero": False}},
                              "color": {"datum": names[0], "scale": scale},
                              "tooltip": [{"field": "min", "title": "minute"}, {"field": "hr", "title": "HR"},
                                          {"field": second, "title": second_title}]}},
                {"mark": {"type": "line", "strokeWidth": 2, "invalid": "break-paths-show-domains"},
                 "encoding": {"x": x, "y": {"field": second, "type": "quantitative", "title": second_title,
                                            "scale": {"zero": False, "reverse": second == "pace_min_km"},
                                            "axis": {"orient": "right", "grid": False}},
                              "color": {"datum": names[1], "scale": scale}}},
            ], "resolve": {"scale": {"y": "independent"}}},
        ],
    }
    heights = [r["altitude"] for r in rows if r.get("altitude") is not None]
    low, high = (min(heights), max(heights)) if heights else (0, 1)
    pad = max(5.0, (high - low) * 0.1)
    elevation = {
        "width": 860, "height": 70, "data": {"values": rows},
        "transform": [{"filter": "datum.altitude != null"}],
        "mark": {"type": "area", "opacity": 0.45, "color": t["muted"]},
        "encoding": {"x": x, "y": {"field": "altitude", "type": "quantitative", "title": "m",
                                   "scale": {"domain": [round(low - pad), round(high + pad)]},
                                   "axis": {"tickCount": 2}},
                     "y2": {"datum": round(low - pad)}},
    }
    panels = [main] + ([elevation] if any(r.get("altitude") is not None for r in rows) else [])
    return {"$schema": SCHEMA, "config": config(theme),
            "title": {"text": act.get("name") or "Workout", "subtitle": summary + (" · laps shaded" if bands else "")},
            "vconcat": panels}


DURATION_LABELS = {5: "5s", 15: "15s", 30: "30s", 60: "1m", 120: "2m", 300: "5m", 600: "10m", 1200: "20m",
                   1800: "30m", 3600: "60m"}
DISTANCE_LABELS = {400: "400m", 1000: "1k", 1609: "1mi", 5000: "5k", 10000: "10k", 21097: "Half", 42195: "Marathon"}


def curve(data: dict, theme: str) -> dict:
    """Best efforts in a window against an earlier one: power by duration, or pace by distance."""
    power = data["kind"] == "power"
    labels = DURATION_LABELS if power else DISTANCE_LABELS
    rows = []
    for key, part in (("window", data["window"]), ("compare", data.get("compare"))):
        if not part:
            continue
        name = f"{part['from']} → {part['to']}"
        for b in part["best"]:
            x = int(b["x"])
            value = b["value"] if power else round(b["value"] / 60 / (b["x"] / 1000), 2)
            rows.append({"x": labels.get(x, str(x)), "order": x, "value": value, "series": name,
                         "date": b.get("date"), "label": f"{value:.0f} W" if power else f"{_clock(value * 60)}/km"})
    names = [f"{data['window']['from']} → {data['window']['to']}"]
    if data.get("compare"):
        names.append(f"{data['compare']['from']} → {data['compare']['to']}")
    scale = _legend(names, (PALETTE["ctl"], PALETTE["muted"] if "muted" in PALETTE else "#64748b"))
    spec = _base("Power Curve" if power else "Running Pace Curve",
                 ("Best average power for each duration" if power else "Best pace for each distance (faster is higher)")
                 + " · this window against the one before", theme, 760, 300)
    spec.update({
        "data": {"values": rows},
        "mark": {"type": "line", "strokeWidth": 2.5, "point": {"filled": True, "size": 50}},
        "encoding": {
            "x": {"field": "x", "type": "ordinal", "sort": {"field": "order", "op": "min"}, "title": None,
                  "axis": {"labelAngle": 0}},
            "y": {"field": "value", "type": "quantitative", "title": "Watts" if power else "Pace (min/km)",
                  "scale": {"zero": False, "reverse": not power}},
            "color": {"field": "series", "type": "nominal", "scale": scale},
            "strokeDash": {"field": "series", "type": "nominal", "scale": {"domain": names, "range": [[1, 0], [5, 4]]}},
            "tooltip": [{"field": "series", "title": "window"}, {"field": "x", "title": "effort"},
                        {"field": "label", "title": "best"}, {"field": "date", "title": "on"}],
        },
    })
    return spec


EVENT_LABELS = {"SLEEP": "Sleep", "NAP": "Nap", "ACTIVITY": "Activity"}


def body_battery_curve(conn, hours: int, end: date, theme: str) -> dict:
    """The last `hours` of Body Battery, ending at the latest reading (or the end of `end`)."""
    t = THEMES[theme]
    rows = conn.execute("SELECT date, samples, events FROM body_battery WHERE date BETWEEN ? AND ? ORDER BY date",
                        ((end - timedelta(days=hours // 24 + 2)).isoformat(), end.isoformat())).fetchall()
    samples = sorted({s[0]: s[1] for r in rows for s in json.loads(r["samples"] or "[]")}.items())
    day_end = f"{end.isoformat()}T23:59:59"
    samples = [(ts, v) for ts, v in samples if ts <= day_end]
    stop = samples[-1][0] if samples else day_end
    start = (datetime.fromisoformat(stop) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S")
    points = [{"t": ts, "level": v} for ts, v in samples if start <= ts <= stop]
    events = []
    for r in rows:
        for e in json.loads(r["events"] or "[]"):
            label = EVENT_LABELS.get(e.get("type"))
            if not label or e["end"] < start or e["start"] > stop:
                continue
            impact = e.get("impact")
            events.append({"start": max(e["start"], start), "end": min(e["end"], stop), "kind": label,
                           "label": f"{label} {impact:+d}" if isinstance(impact, int) else label})
    events = list({(e["start"], e["kind"]): e for e in events}.values())
    names = ("Body Battery", "Sleep", "Nap", "Activity")
    scale = _legend(names, (PALETTE["bb_high"], PALETTE["rem"], "#a5b4fc", PALETTE["stress"]))
    x = {"type": "temporal", "title": None,
         # A plain count: an {"interval", "step"} object crashes Vega's time scale here.
         "axis": {"tickCount": 10, "labelAngle": 0, "labelOverlap": True,
                  "labelExpr": "hours(datum.value) == 0 ? timeFormat(datum.value, '%b %d') : timeFormat(datum.value, '%H:%M')"}}
    y = {"type": "quantitative", "title": "Body Battery", "scale": {"domain": [0, 100]}}
    last = points[-1] if points else None
    latest = datetime.fromisoformat(stop)
    spec = _base("Intraday Body Battery Curve",
                 f"Continuous {hours}h energy trajectory · shaded: sleep, naps, workouts · "
                 f"latest reading {latest:%b %d %H:%M}", theme, 860, 300)
    spec["layer"] = [
        {"data": {"values": events}, "mark": {"type": "rect", "opacity": 0.16},
         "encoding": {"x": {"field": "start", **x}, "x2": {"field": "end"},
                      "color": {"field": "kind", "type": "nominal", "scale": scale,
                                "legend": {"symbolOpacity": 1}}}},
        {"data": {"values": events}, "mark": {"type": "text", "align": "left", "dx": 4, "dy": 2, "fontSize": 11,
                                             "color": t["muted"], "baseline": "top"},
         "encoding": {"x": {"field": "start", **x}, "y": {"datum": 100, **y}, "text": {"field": "label"}}},
        {"data": {"values": points},
         "mark": {"type": "area", "interpolate": "monotone", "opacity": 0.5,
                  "color": {"gradient": "linear", "x1": 1, "y1": 1, "x2": 1, "y2": 0,
                            "stops": [{"offset": 0, "color": t["card"]}, {"offset": 1, "color": PALETTE["bb_high"]}]}},
         "encoding": {"x": {"field": "t", **x}, "y": {"field": "level", **y}}},
        {"data": {"values": points}, "mark": {"type": "line", "interpolate": "monotone", "strokeWidth": 2.5},
         "encoding": {"x": {"field": "t", **x}, "y": {"field": "level", **y},
                      "color": {"datum": names[0], "scale": scale},
                      "tooltip": [{"field": "t", "type": "temporal", "format": "%b %d %H:%M", "title": "time"},
                                  {"field": "level", "title": "Body Battery"}]}},
        {"data": {"values": [last] if last else []}, "mark": {"type": "point", "filled": True, "size": 70,
                                                              "color": PALETTE["bb_high"]},
         "encoding": {"x": {"field": "t", **x}, "y": {"field": "level", **y}}},
        {"data": {"values": [last] if last else []},
         "mark": {"type": "text", "dx": -8, "dy": -12, "align": "right", "fontSize": 12, "fontWeight": 700,
                  "color": t["text"]},
         "encoding": {"x": {"field": "t", **x}, "y": {"field": "level", **y},
                      "text": {"value": f"{last['level']:.0f} at {last['t'][11:16]}" if last else ""}}},
    ]
    return spec


def _time_axis(start: str, stop: str, ticks: int = 12) -> dict:
    return {"type": "temporal", "title": None, "scale": {"domain": [start, stop]},
            "axis": {"tickCount": ticks, "labelAngle": 0, "labelOverlap": True, "format": "%H:%M"}}


def _sleep_spans(conn, first: date, last: date, start: str, stop: str) -> list[dict]:
    """Sleep stage segments of the nights ending between two days, clipped to a window (not awake ones)."""
    spans = []
    for d in range((last - first).days + 1):
        night = monitor.night(conn, first + timedelta(days=d))
        for s in night.get("stages", []):
            if s["stage"] != "awake" and s["end"] > start and s["start"] < stop:
                spans.append({"start": max(s["start"], start), "end": min(s["end"], stop)})
    return spans


STRESS_COLORS = (("Rest", "rest"), ("Low", "low"), ("Medium", "medium"), ("High", "high"))


def day(conn, d: date, theme: str) -> dict:
    """One day on a 5-minute grid: heart rate; stress bars with Body Battery; respiration; sleep shaded."""
    t = THEMES[theme]
    data = monitor.day(conn, d, 5)
    start, stop = f"{d.isoformat()}T00:00", f"{(d + timedelta(days=1)).isoformat()}T00:00"
    points = []
    for r in data["rows"]:
        at = datetime.fromisoformat(f"{d.isoformat()}T{r['time']}")
        band = None
        if r.get("stress") is not None:
            band = next(name for name, (_, lo, hi) in zip(("Rest", "Low", "Medium", "High"), monitor.STRESS_BANDS)
                        if r["stress"] <= hi)
        points.append({"t": at.strftime("%Y-%m-%dT%H:%M"), "t2": (at + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M"),
                       "hr": r.get("hr"), "stress": r.get("stress"), "band": band,
                       "bb": r.get("body_battery"), "resp": r.get("respiration")})
    sleep = _sleep_spans(conn, d, d + timedelta(days=1), start, stop)
    x = _time_axis(start, stop)
    shade = {"data": {"values": sleep}, "mark": {"type": "rect", "opacity": 0.10, "color": PALETTE["rem"]},
             "encoding": {"x": {"field": "start", **x}, "x2": {"field": "end"}}}
    has_stress = any(p["band"] for p in points)
    names = ("Rest", "Low", "Medium", "High", "Body Battery") if has_stress else ("Body Battery",)
    scale = _legend(names, (tuple(PALETTE[k] for _, k in STRESS_COLORS) if has_stress else ()) + (PALETTE["bb_high"],))
    hr_panel = {"width": 860, "height": 150, "layer": [shade, {
        "data": {"values": points}, "mark": {"type": "line", "strokeWidth": 1.6, "invalid": "break-paths-show-domains",
                                             "color": PALETTE["rhr"]},
        "encoding": {"x": {"field": "t", **x}, "y": {"field": "hr", "type": "quantitative", "title": "Heart rate (bpm)",
                                                     "scale": {"zero": False}},
                     "tooltip": [{"field": "t", "type": "temporal", "format": "%H:%M", "title": "time"},
                                 {"field": "hr", "title": "bpm"}]}}]}
    y100 = {"type": "quantitative", "scale": {"domain": [0, 100]}}
    stress_panel = {"width": 860, "height": 190, "layer": [shade, {
        "data": {"values": [p for p in points if p["band"]]}, "mark": {"type": "rect", "opacity": 0.85},
        "encoding": {"x": {"field": "t", **x}, "x2": {"field": "t2"},
                     "y": {"field": "stress", **y100, "title": "Stress · Body Battery" if has_stress else "Body Battery"},
                     "y2": {"datum": 0},
                     "color": {"field": "band", "type": "nominal", "scale": scale},
                     "tooltip": [{"field": "t", "type": "temporal", "format": "%H:%M", "title": "time"},
                                 {"field": "stress", "title": "stress"}]}}, {
        "data": {"values": points}, "mark": {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone",
                                             "invalid": "break-paths-show-domains"},
        "encoding": {"x": {"field": "t", **x}, "y": {"field": "bb", **y100},
                     "color": {"datum": "Body Battery", "scale": scale},
                     "tooltip": [{"field": "t", "type": "temporal", "format": "%H:%M", "title": "time"},
                                 {"field": "bb", "title": "Body Battery"}]}}]}
    panels = [hr_panel, stress_panel]
    if any(p["resp"] is not None for p in points):
        panels.append({"width": 860, "height": 80, "data": {"values": points},
                       "mark": {"type": "line", "strokeWidth": 1.4, "invalid": "break-paths-show-domains",
                                "color": PALETTE["respiration"]},
                       "encoding": {"x": {"field": "t", **x},
                                    "y": {"field": "resp", "type": "quantitative", "title": "Breaths/min",
                                          "scale": {"zero": False}, "axis": {"tickCount": 3}}}})
    s = data["summary"]
    parts = []
    if s.get("hr"):
        parts.append(f"HR avg {s['hr']['avg']} (5-min low {s['hr']['min_5min']}, high {s['hr']['max_5min']})")
    if s.get("stress"):
        parts.append(f"stress avg {s['stress']['avg']}")
    if s.get("body_battery"):
        bb = s["body_battery"]
        parts.append(f"Body Battery {bb['first']}→{bb['last']} (high {bb['high']}, low {bb['low']})")
    if sleep:
        parts.append("sleep shaded")
    if not s.get("stress") and s.get("hr"):
        parts.append("stress comes with the next export")
    return {"$schema": SCHEMA, "config": config(theme),
            "title": {"text": d.strftime("%A, %b %d %Y"), "subtitle": " · ".join(parts) or "no readings for this day"},
            "vconcat": panels}


STAGE_ORDER = ("awake", "rem", "light", "deep")
STAGE_NAMES = {"awake": "Awake", "rem": "REM", "light": "Light", "deep": "Deep"}


def night(conn, d: date, theme: str) -> dict:
    """One night: the stages as a hypnogram, then HRV readings and heart rate."""
    data = monitor.night(conn, d)
    stages = [{"start": s["start"], "end": s["end"], "stage": STAGE_NAMES[s["stage"]]}
              for s in data.get("stages", []) if s["stage"] in STAGE_NAMES]
    readings = [{"t": r["time"], "ms": r["ms"]} for r in (data.get("hrv_readings") or {}).get("readings", [])]
    times = [s["start"] for s in stages] + [s["end"] for s in stages] + [r["t"] for r in readings]
    if not times:
        return {"$schema": SCHEMA, "config": config(theme),
                "title": {"text": f"Night ending {d:%a %b %d}", "subtitle": "no sleep stages or HRV readings"},
                "width": 860, "height": 60, "mark": "text", "data": {"values": [{}]}}
    start = (datetime.fromisoformat(min(times)) - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M")
    stop = (datetime.fromisoformat(max(times)) + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M")
    hr = []
    for offset in (1, 0):
        when = d - timedelta(days=offset)
        for r in monitor.day(conn, when, 5)["rows"]:
            at = f"{when.isoformat()}T{r['time']}"
            if start <= at <= stop and r.get("hr") is not None:
                hr.append({"t": at, "hr": r["hr"]})
    x = _time_axis(start, stop, 10)
    names = [STAGE_NAMES[k] for k in STAGE_ORDER]
    hypnogram = {"width": 860, "height": 170, "data": {"values": stages}, "mark": {"type": "rect", "cornerRadius": 2},
                 "encoding": {"x": {"field": "start", **x}, "x2": {"field": "end"},
                              "y": {"field": "stage", "type": "ordinal", "sort": names, "title": None},
                              "color": {"field": "stage", "type": "nominal", "legend": None,
                                        "scale": _legend(names, [PALETTE[k] for k in STAGE_ORDER])},
                              "tooltip": [{"field": "stage"}, {"field": "start", "title": "from"},
                                          {"field": "end", "title": "to"}]}}
    # Fixed colors, each axis title in its line's color: a color scale here
    # would merge with the hypnogram's.
    lower = {"width": 860, "height": 150, "layer": [
        {"data": {"values": readings}, "mark": {"type": "line", "strokeWidth": 2, "color": PALETTE["hrv"],
                                                "point": {"size": 14, "color": PALETTE["hrv"]}},
         "encoding": {"x": {"field": "t", **x}, "y": {"field": "ms", "type": "quantitative", "title": "HRV (ms)",
                                                      "scale": {"zero": False}, "axis": {"titleColor": PALETTE["hrv"]}}}},
        {"data": {"values": hr}, "mark": {"type": "line", "strokeWidth": 1.4, "invalid": "break-paths-show-domains",
                                          "color": PALETTE["rhr"]},
         "encoding": {"x": {"field": "t", **x}, "y": {"field": "hr", "type": "quantitative", "title": "Heart rate (bpm)",
                                                      "scale": {"zero": False},
                                                      "axis": {"orient": "right", "grid": False,
                                                               "titleColor": PALETTE["rhr"]}}}},
    ], "resolve": {"scale": {"y": "independent"}}}
    parts = []
    minutes = data.get("stage_minutes") or {}
    asleep = sum(minutes.get(k, 0) for k in ("deep", "light", "rem"))
    if asleep:
        parts.append(f"slept {asleep // 60}h{asleep % 60:02d}")
        parts.append(" · ".join(f"{STAGE_NAMES[k].lower() if k != 'rem' else 'REM'} {minutes[k]} min"
                                for k in ("deep", "light", "rem", "awake") if k in minutes))
    if (data.get("sleep") or {}).get("score") is not None:
        parts.append(f"score {data['sleep']['score']:.0f}")
    if readings:
        h = data["hrv_readings"]
        parts.append(f"HRV avg {h['avg']} ms ({h['min']}–{h['max']})")
    if not stages:
        parts.append("stages come with the next export")
    return {"$schema": SCHEMA, "config": config(theme),
            "title": {"text": f"Night ending {d:%a %b %d %Y}", "subtitle": " · ".join(parts)},
            "vconcat": ([hypnogram] if stages else []) + ([lower] if readings or hr else [])}


def _gauge(title: str, value: str, caption: str, fraction: float, color: str, theme: str) -> dict:
    """One card: the title at the top, a ring filled to `fraction`, the value inside, a caption below."""
    t = THEMES[theme]
    fraction = max(0.0, min(1.0, fraction))
    ring = {"innerRadius": 40, "outerRadius": 50, "cornerRadius": 6}
    return {
        "width": 160, "height": 190,
        "view": {"fill": t["card"], "stroke": t["stroke"], "cornerRadius": 12},
        "layer": [
            {"data": {"values": [{"v": 1}]}, "mark": {"type": "arc", "color": t["ring"], **ring},
             "encoding": {"theta": {"field": "v", "type": "quantitative"}}},
            {"data": {"values": [{"k": "on", "v": fraction}, {"k": "off", "v": 1 - fraction}]},
             "mark": {"type": "arc", **ring},
             "encoding": {"theta": {"field": "v", "type": "quantitative", "stack": True},
                          "order": {"field": "k", "sort": "descending"},
                          "color": {"field": "k", "type": "nominal", "legend": None,
                                    "scale": {"domain": ["on", "off"], "range": [color, "transparent"]}}}},
            {"data": {"values": [{}]}, "mark": {"type": "text", "text": title.upper(), "fontSize": 11,
                                                "fontWeight": 700, "color": t["muted"], "dy": -76}},
            {"data": {"values": [{}]}, "mark": {"type": "text", "text": value, "fontSize": 24, "fontWeight": 700,
                                                "color": t["text"], "dy": 1}},
            {"data": {"values": [{}]}, "mark": {"type": "text", "text": caption, "fontSize": 10.5,
                                                "color": t["muted"], "dy": 72}},
        ],
    }


def kpis(conn, days: int, end: date, theme: str) -> dict:
    series, _ = analysis.load_series(conn, end - timedelta(days=days), end)
    today = series[-1] if series else {"chronic": 0, "acute": 0, "ratio": None}
    ctl, atl, ratio = today["chronic"], today["acute"], today["ratio"]
    tsb = round((ctl - atl) / 7)
    peak = max((p["chronic"] for p in series), default=1) or 1
    daily = conn.execute("SELECT date, bb_high, bb_end FROM daily WHERE date <= ? AND bb_high IS NOT NULL "
                         "ORDER BY date DESC LIMIT 1", (end.isoformat(),)).fetchone()
    night = conn.execute("SELECT date, score, sleep_s, deep_s, rem_s FROM sleep WHERE date <= ? AND score IS NOT NULL "
                         "ORDER BY date DESC LIMIT 1", (end.isoformat(),)).fetchone()
    bb = (daily["bb_end"] if daily and daily["bb_end"] is not None else daily["bb_high"]) if daily else None
    if daily:  # which value the gauge shows, and its day
        bb_day = date.fromisoformat(daily["date"])
        bb_what = ("Latest" if bb_day == end else "End of day") if daily["bb_end"] is not None else "Day's high"
        bb_caption = f"{bb_what} · {bb_day:%b %d}"
    else:
        bb_caption = "no data"
    restorative = (100 * ((night["deep_s"] or 0) + (night["rem_s"] or 0)) / night["sleep_s"]
                   if night and night["sleep_s"] else None)
    ratio_color = PALETTE["good"] if ratio and 0.8 <= ratio <= 1.3 else PALETTE["warn"] if ratio and ratio <= 1.5 else PALETTE["bad"]
    tsb_color = PALETTE["good"] if tsb >= 5 else PALETTE["warn"] if tsb >= -10 else PALETTE["bad"]
    gauges = [
        _gauge("Chronic load", f"{ctl:.0f}", "28d Fitness (CTL)", ctl / peak, PALETTE["ctl"], theme),
        _gauge("Acute load", f"{atl:.0f}", "7d Fatigue (ATL)", min(1.0, atl / (peak * 1.5)), PALETTE["atl"], theme),
        _gauge("Form (TSB)", f"{tsb:+d}", "Fitness minus fatigue", abs(tsb) / 50, tsb_color, theme),
        _gauge("Workload ratio", f"{ratio:.2f}" if ratio else "–", "0.8–1.3 typical", (ratio or 0) / 2, ratio_color, theme),
        _gauge("Body Battery", f"{bb:.0f}" if bb is not None else "–", bb_caption, (bb or 0) / 100,
               PALETTE["bb_high"], theme),
        _gauge("Sleep score", f"{night['score']:.0f}" if night else "–",
               f"{night['sleep_s'] / 3600:.1f}h · {restorative:.0f}% deep+REM · "
               f"{date.fromisoformat(night['date']):%b %d}" if night and restorative is not None else "",
               (night["score"] or 0) / 100 if night else 0, PALETTE["light"], theme),
    ]
    return {"$schema": SCHEMA, "config": config(theme),
            "title": {"text": "Performance & Recovery",
                      "subtitle": f"Load as of {end:%b %d, %Y}, scaled over the last {days} days; "
                                  "Body Battery and sleep from their own day"},
            "hconcat": gauges, "resolve": {"scale": {"color": "independent", "theta": "independent"}}}


def weekly_volume(conn, days: int, end: date, theme: str, compare_days: int | None = None) -> dict:
    start = end - timedelta(days=days - 1)
    first = start - timedelta(days=start.weekday())
    cells: dict[tuple[str, str], list] = {}
    for r in conn.execute("SELECT date, sport, duration_s FROM activities WHERE COALESCE(is_parent, 0) = 0 "
                          "AND date BETWEEN ? AND ? AND duration_s > 0", (first.isoformat(), end.isoformat())):
        d = date.fromisoformat(r["date"])
        week = (d - timedelta(days=d.weekday())).isoformat()
        cell = cells.setdefault((week, r["sport"] or "other"), [0.0, 0])
        cell[0] += r["duration_s"] / 3600
        cell[1] += 1
    rows = [{"date": w, "label": _label(w), "sport": s, "hours": round(h, 2), "sessions": n}
            for (w, s), (h, n) in sorted(cells.items())]
    weeks = (end - first).days // 7 + 1
    totals: dict[str, list] = {(first + timedelta(weeks=i)).isoformat(): [0.0, 0] for i in range(weeks)}
    for r in rows:  # every week shows, an empty one at zero
        totals[r["date"]][0] += r["hours"]
        totals[r["date"]][1] += r["sessions"]
    average = sum(t[0] for t in totals.values()) / weeks
    sports = sorted({r["sport"] for r in rows}, key=lambda s: list(PALETTE).index(s) if s in PALETTE else 99)
    scale = _legend(sports, [PALETTE.get(s, PALETTE["other"]) for s in sports])
    subtitle = f"{weeks} weeks through {end:%b %d, %Y} · {average:.1f} h/week"
    layers = [  # x on each layer, not the whole chart: the comparison rule has no week
        {"mark": {"type": "bar", "cornerRadiusEnd": 2, "width": {"band": 0.7}},
         "encoding": {"x": _x(), "y": {"field": "hours", "type": "quantitative", "stack": True, "title": "Hours"},
                      "color": {"field": "sport", "type": "nominal", "scale": scale, "title": None},
                      "tooltip": [{"field": "date", "title": "Week of"}, {"field": "sport"},
                                  {"field": "hours"}, {"field": "sessions"}]}},
        {"data": {"values": [{"date": w, "label": _label(w), "hours": round(h, 2), "sessions": n}
                             for w, (h, n) in sorted(totals.items())]},
         "mark": {"type": "text", "dy": -8, "fontSize": 11, "color": THEMES[theme]["muted"]},
         "encoding": {"x": _x(), "y": {"field": "hours", "type": "quantitative"}, "text": {"field": "sessions"}}},
    ]
    if compare_days:
        before = conn.execute("SELECT COALESCE(SUM(duration_s), 0) FROM activities WHERE COALESCE(is_parent, 0) = 0 "
                              "AND date BETWEEN ? AND ?", ((start - timedelta(days=compare_days)).isoformat(),
                                                           (start - timedelta(days=1)).isoformat())).fetchone()[0]
        earlier = before / 3600 / (compare_days / 7)
        subtitle += f" · the {compare_days} days before: {earlier:.1f} h/week (dashed)"
        layers.append({"data": {"values": [{"hours": round(earlier, 2)}]},
                       "mark": {"type": "rule", "strokeDash": [6, 4], "strokeWidth": 2,
                                "color": THEMES[theme]["muted"]},
                       "encoding": {"y": {"field": "hours", "type": "quantitative"}}})
    spec = _base("Weekly Training Volume", subtitle + " · number = sessions", theme)
    spec.update({"data": {"values": rows}, "layer": layers})
    return spec


def _segments(points: list[dict], gap_days: int = 21) -> list[dict]:
    """Breaks a series where readings are more than `gap_days` apart, so a line never bridges a gap."""
    out, segment, last = [], 0, None
    for p in points:
        d = date.fromisoformat(p["date"])
        if last is not None and (d - last).days > gap_days:
            segment += 1
        out.append({**p, "segment": f"{p['series']}-{segment}"})
        last = d
    return out


def fitness_trend(conn, days: int, end: date, theme: str) -> dict:
    start, stop = _window(days, end)
    vo2 = []
    for sport, name in (("RUNNING", "Running"), ("CYCLING", "Cycling")):
        points = [{"date": r[0], "value": r[1], "series": name} for r in conn.execute(
            "SELECT date, value FROM vo2max WHERE sport = ? AND value > 0 AND date BETWEEN ? AND ? ORDER BY date",
            (sport, start, stop))]
        vo2 += _segments(points)
    races = []
    for column, name in (("t5k_s", "5K"), ("t10k_s", "10K"), ("half_s", "Half"), ("marathon_s", "Marathon")):
        points = [{"date": r[0], "value": round(r[1] / 60, 1), "series": name} for r in conn.execute(
            f"SELECT date, MIN({column}) FROM race_predictions WHERE {column} > 0 AND date BETWEEN ? AND ? "
            "GROUP BY date ORDER BY date", (start, stop))]
        races += _segments(points)
    ticks = max(4, min(12, days // 60))
    x = {"field": "date", "type": "temporal", "title": None,
         "axis": {"format": "%b %y", "labelOverlap": True, "tickCount": ticks}}
    tooltip = [{"field": "date", "type": "temporal"}, {"field": "series"}, {"field": "value"}]
    present = [name for name in ("Running", "Cycling") if any(p["series"] == name for p in vo2)]
    distances = [name for name in ("5K", "10K", "Half", "Marathon") if any(p["series"] == name for p in races)]
    panels = [{
        "width": 860, "height": 220, "data": {"values": vo2},
        "mark": {"type": "line", "strokeWidth": 2, "point": {"filled": True, "size": 22}},
        "encoding": {"x": x, "y": {"field": "value", "type": "quantitative", "title": "VO2max", "scale": {"zero": False}},
                     "color": {"field": "series", "type": "nominal", "title": None,
                               "scale": _legend(present, [PALETTE["run"] if n == "Running" else PALETTE["bike"]
                                                          for n in present])},
                     "detail": {"field": "segment"}, "tooltip": tooltip}}]
    if distances:
        colors = dict(zip(("5K", "10K", "Half", "Marathon"),
                          (PALETTE["ctl"], PALETTE["atl"], PALETTE["tsb"], PALETTE["stress"])))
        panels.append({
            "data": {"values": races},
            "facet": {"row": {"field": "series", "title": None, "sort": distances,
                              "header": {"labelAngle": 0, "labelAlign": "left", "labelFontSize": 12,
                                         "labelColor": THEMES[theme]["text"]}}},
            "spec": {"width": 860, "height": 60,
                     "mark": {"type": "line", "strokeWidth": 2},
                     "encoding": {"x": x, "y": {"field": "value", "type": "quantitative", "title": "min",
                                                "scale": {"zero": False}, "axis": {"tickCount": 3}},
                                  "color": {"field": "series", "type": "nominal", "legend": None,
                                            "scale": _legend(distances, [colors[d] for d in distances])},
                                  "detail": {"field": "segment"}, "tooltip": tooltip}},
            "resolve": {"scale": {"y": "independent"}}})
    spec = {"$schema": SCHEMA, "config": config(theme),
            "title": {"text": "Fitness Trend",
                      "subtitle": f"{days} days through {end:%b %d, %Y} · VO2max as recorded, and Garmin's race "
                                  "predictions in minutes; a break in a line is a gap of 3 weeks or more"},
            "vconcat": panels, "resolve": {"scale": {"color": "independent"}}}
    return spec


BUILDERS = {"kpis": kpis, "pmc": pmc, "sleep": sleep, "body-battery": body_battery, "hrv": hrv,
            "fitness-trend": fitness_trend}


def build(conn, preset: str, days: int | None, end: date, theme: str, hours: int | None = None,
          compare_days: int | None = None) -> dict:
    if preset == "weekly-volume":
        return weekly_volume(conn, days or PRESETS[preset][1], end, theme, compare_days)
    if preset == "body-battery-curve":
        return body_battery_curve(conn, hours or PRESETS[preset][1], end, theme)
    if preset in ("day", "night"):
        return (day if preset == "day" else night)(conn, end, theme)
    if preset in ("power-curve", "run-curve"):
        from . import detail
        kind = "power" if preset == "power-curve" else "run_time"
        return curve(detail.curves(conn, kind, days or PRESETS[preset][1], end, compare_days or 365), theme)
    return BUILDERS[preset](conn, days or PRESETS[preset][1], end, theme)


def render(spec: dict, out: Path, fmt: str, renderer: str | None, font_dir: str | None = None,
           scale: float = 2) -> Path:
    """Writes the spec beside the output, then renders it (unless fmt is 'spec')."""
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    spec_path = out.with_suffix(".vl.json")
    spec_path.write_text(json.dumps(spec, ensure_ascii=False))
    store.private(spec_path)  # a chart's spec holds its data
    if fmt == "spec":
        return spec_path
    if not renderer or not Path(renderer).exists():
        raise FileNotFoundError("no chart renderer: the owner runs `garmin setup --renderer` once")
    command = {"png": "vl2png", "svg": "vl2svg", "html": "vl2html", "pdf": "vl2pdf"}[fmt]
    args = [renderer, command, "--input", str(spec_path), "--output", str(out)]
    if fmt == "png":
        args += ["--scale", f"{scale:g}"]
    if fmt == "html":
        args += ["--bundle"]
    if font_dir and fmt in ("png", "svg"):
        args += ["--font-dir", font_dir]
    result = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if result.returncode != 0 or not out.exists():
        raise ValueError(f"the renderer failed: {(result.stderr or result.stdout).strip()[-400:]}")
    store.private(out)
    return out
