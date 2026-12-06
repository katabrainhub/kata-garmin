"""Reports: a week or a season on one page, in three forms.

- **A PNG card,** for a chat: the numbers that matter, at a glance.
- **A PDF,** for a phone: every section drawn, which Telegram and any viewer
  show as they are.
- **An HTML page,** for a laptop: the same sections, each chart pre-drawn
  (SVG) so the page reads in any viewer, and redrawn interactive (hover,
  zoom) where the page's scripts run.

A week report covers the seven days ending its date. A season report runs
from the A goal's plan start (else 26 weeks back) to its date. Both reuse the
chart presets' builders and house style; nothing here reads the network.
"""

import html
import json
import re
import statistics
import tempfile
from datetime import date, timedelta
from pathlib import Path

from . import analysis, charts, goals, insights, queries, store

REPORTS = ("week-report", "season-report")
SPORTS = ("run", "bike", "swim", "strength", "multisport", "other")


# --- numbers --------------------------------------------------------------------------


def _sessions(conn, start: date, end: date) -> list:
    return conn.execute(
        "SELECT a.date, a.sport, a.duration_s, a.avg_hr, COALESCE(a.norm_power_w, d.norm_power_w) AS np "
        "FROM activities a LEFT JOIN activity_detail d USING (activity_id) "
        "WHERE COALESCE(a.is_parent, 0) = 0 AND a.date BETWEEN ? AND ? AND a.duration_s > 0",
        (start.isoformat(), end.isoformat())).fetchall()


def _per_sport(rows) -> dict:
    out: dict[str, list] = {}
    for r in rows:
        cell = out.setdefault(r["sport"] or "other", [0.0, 0])
        cell[0] += r["duration_s"] / 3600
        cell[1] += 1
    return out


def _stress(conn, rows) -> int:
    limits = analysis.Thresholds(conn)
    total = 0
    for r in rows:
        s = analysis.session_stress(r["duration_s"], r["avg_hr"], r["np"], limits.at(r["sport"], r["date"]))
        total += s["tss"] if s else 0
    return total


def _mean(conn, sql: str, start: date, end: date) -> float | None:
    values = [r[0] for r in conn.execute(sql, (start.isoformat(), end.isoformat())) if r[0] is not None]
    return statistics.mean(values) if values else None


def _goal(conn, end: date) -> dict | None:
    active = goals.listing(conn, end)["goals"]
    return next((g for g in active if g.get("priority") == "A"), active[0] if active else None)


def _goal_line(goal: dict | None) -> str:
    if not goal:
        return "No goal set: judged on consistency, load and recovery"
    parts = [f"{goal.get('priority') or ''} goal: {goal['name']}".strip()]
    if goal.get("date"):
        parts.append(f"{date.fromisoformat(goal['date']):%b %d, %Y}")
    if goal.get("plan_week"):
        parts.append(f"plan week {goal['plan_week']} of {goal['plan_weeks']}")
    if goal.get("weeks_to_go") is not None:
        parts.append(f"{goal['weeks_to_go']:g} weeks to go")
    return " · ".join(parts)


def _fmt(value, pattern: str, empty: str = "–") -> str:
    return pattern.format(value) if value is not None else empty


# --- drawing --------------------------------------------------------------------------


def _tile(title: str, value: str, caption: str, theme: str) -> dict:
    t = charts.THEMES[theme]
    return {
        "width": 220, "height": 110,
        "view": {"fill": t["card"], "stroke": t["stroke"], "cornerRadius": 12},
        "layer": [
            {"data": {"values": [{}]}, "mark": {"type": "text", "text": title.upper(), "fontSize": 11,
                                                "fontWeight": 700, "color": t["muted"], "dy": -34}},
            {"data": {"values": [{}]}, "mark": {"type": "text", "text": value, "fontSize": 26, "fontWeight": 700,
                                                "color": t["text"], "dy": 2}},
            {"data": {"values": [{}]}, "mark": {"type": "text", "text": caption, "fontSize": 11,
                                                "color": t["muted"], "dy": 36}},
        ],
    }


def _card(title: str, subtitle: list[str], tiles: list[dict], theme: str, extra: dict | None = None) -> dict:
    rows = [{"hconcat": tiles[i:i + 3], "spacing": 12} for i in range(0, len(tiles), 3)]
    return {"$schema": charts.SCHEMA, "config": charts.config(theme),
            "title": {"text": title, "subtitle": subtitle}, "vconcat": rows + ([extra] if extra else []),
            "spacing": 12}


def _by_sport(this: dict, before: dict, weeks_before: int, theme: str) -> dict:
    """Hours per sport this week against the weekly average of the weeks before."""
    sports = [s for s in SPORTS if s in this or s in before]
    rows = []
    for s in sports:
        rows.append({"sport": s, "period": "This week", "hours": round(this.get(s, [0, 0])[0], 2)})
        rows.append({"sport": s, "period": f"Prior {weeks_before}-week avg",
                     "hours": round(before.get(s, [0, 0])[0] / weeks_before, 2)})
    periods = ["This week", f"Prior {weeks_before}-week avg"]
    return {"title": "Hours per sport", "width": 700, "height": max(80, 46 * len(sports)),
            "data": {"values": rows},
            "mark": {"type": "bar", "cornerRadiusEnd": 3},
            "encoding": {"y": {"field": "sport", "type": "nominal", "sort": sports, "title": None},
                         "yOffset": {"field": "period", "sort": periods},
                         "x": {"field": "hours", "type": "quantitative", "title": "Hours"},
                         "color": {"field": "period", "type": "nominal", "title": None,
                                   "scale": charts._legend(periods, (charts.PALETTE["ctl"],
                                                                     charts.THEMES[theme]["muted"]))},
                         "tooltip": [{"field": "sport"}, {"field": "period"}, {"field": "hours"}]}}


def _days(rows, start: date, theme: str) -> dict:
    """Hours per day of the week, by sport."""
    cells: dict[tuple[str, str], float] = {}
    for r in rows:
        key = (r["date"], r["sport"] or "other")
        cells[key] = cells.get(key, 0.0) + r["duration_s"] / 3600
    values = [{"date": d, "label": f"{date.fromisoformat(d):%a %d}", "sport": s, "hours": round(h, 2)}
              for (d, s), h in sorted(cells.items())]
    labels = [f"{start + timedelta(days=i):%a %d}" for i in range(7)]  # every day shows, a rest day empty
    sports = [s for s in SPORTS if any(v["sport"] == s for v in values)]
    spec = _section(charts._base("Sessions this week", "hours per day, by sport", theme, 700, 220))
    spec.update({"data": {"values": values},
                 "mark": {"type": "bar", "cornerRadiusEnd": 2, "width": {"band": 0.6}},
                 "encoding": {"x": {"field": "label", "type": "ordinal", "title": None, "scale": {"domain": labels},
                                    "axis": {"labelAngle": 0}},
                              "y": {"field": "hours", "type": "quantitative", "stack": True, "title": "Hours"},
                              "color": {"field": "sport", "type": "nominal", "title": None,
                                        "scale": charts._legend(sports, [charts.PALETTE.get(s, charts.PALETTE["other"])
                                                                         for s in sports])},
                              "tooltip": [{"field": "date"}, {"field": "sport"}, {"field": "hours"}]}})
    return spec


def _intensity(conn, weeks: int, end: date, theme: str) -> dict:
    """Each week's time by heart-rate zone group, as shares."""
    per_week: dict[str, list] = {}
    for w in queries.intensity(conn, weeks, end)["weeks"]:
        z = w["zone_minutes"]
        cell = per_week.setdefault(w["week"], [0, 0, 0])
        cell[0] += sum(z[:3])
        cell[1] += z[3]
        cell[2] += sum(z[4:])
    values = []
    for week, (low, moderate, high) in sorted(per_week.items()):
        total = low + moderate + high
        if total:
            for name, minutes in (("Low (zones 0-2)", low), ("Moderate (zone 3)", moderate), ("High (zones 4-5)", high)):
                values.append({"date": week, "label": charts._label(week), "group": name,
                               "pct": round(100 * minutes / total)})
    groups = ["Low (zones 0-2)", "Moderate (zone 3)", "High (zones 4-5)"]
    spec = _section(charts._base("Intensity", "share of each week's time by heart-rate zone", theme, 860, 220))
    spec.update({"data": {"values": values}, "mark": {"type": "bar", "width": {"band": 0.7}},
                 "encoding": {"x": charts._x(), "y": {"field": "pct", "type": "quantitative", "stack": True,
                                                      "title": "% of time", "scale": {"domain": [0, 100]}},
                              "color": {"field": "group", "type": "nominal", "title": None, "sort": groups,
                                        "scale": charts._legend(groups, (charts.PALETTE["good"],
                                                                         charts.PALETTE["warn"],
                                                                         charts.PALETTE["bad"]))},
                              "order": {"field": "group", "sort": "ascending"},
                              "tooltip": [{"field": "date", "title": "Week of"}, {"field": "group"},
                                          {"field": "pct", "title": "%"}]}})
    return spec


def _recovery_weeks(conn, start: date, end: date, theme: str) -> dict:
    """Weekly averages of overnight HRV and resting heart rate: a season's trend without the daily noise."""
    weeks: dict[str, dict] = {}
    for sql, key in (("SELECT date, last_night_avg FROM hrv WHERE last_night_avg > 0 AND date BETWEEN ? AND ?", "hrv"),
                     ("SELECT date, resting_hr FROM daily WHERE resting_hr > 0 AND date BETWEEN ? AND ?", "rhr")):
        for d, v in conn.execute(sql, (start.isoformat(), end.isoformat())):
            day = date.fromisoformat(d)
            week = (day - timedelta(days=day.weekday())).isoformat()
            weeks.setdefault(week, {}).setdefault(key, []).append(v)
    values = [{"date": w, "label": charts._label(w), **{k: round(statistics.mean(v), 1) for k, v in cells.items()}}
              for w, cells in sorted(weeks.items())]
    names = ("HRV (ms), weekly mean", "Resting HR (bpm), weekly mean")
    scale = charts._legend(names, (charts.PALETTE["hrv"], charts.PALETTE["rhr"]))
    line = {"type": "line", "strokeWidth": 2.5, "interpolate": "monotone", "point": {"filled": True, "size": 30}}
    spec = _section(charts._base("Recovery", "weekly means of overnight HRV and resting heart rate", theme, 860, 260))
    spec.update({"data": {"values": values}, "encoding": {"x": charts._x()},
                 "layer": [
                     {"transform": [{"filter": "datum.hrv != null"}], "mark": line,
                      "encoding": {"y": {"field": "hrv", "type": "quantitative", "title": "HRV (ms)",
                                         "scale": {"zero": False}},
                                   "color": {"datum": names[0], "scale": scale}}},
                     {"transform": [{"filter": "datum.rhr != null"}], "mark": line,
                      "encoding": {"y": {"field": "rhr", "type": "quantitative", "title": "Resting HR (bpm)",
                                         "scale": {"zero": False}, "axis": {"orient": "right", "grid": False}},
                                   "color": {"datum": names[1], "scale": scale}}}],
                 "resolve": {"scale": {"y": "independent"}}})
    return spec


def _text(title: str, lines: list[str], theme: str) -> dict:
    t = charts.THEMES[theme]
    lines = lines or ["Nothing to note."]
    return {"title": title, "width": 860, "height": 24 * len(lines),
            "data": {"values": [{"i": i, "line": line} for i, line in enumerate(lines)]},
            "mark": {"type": "text", "align": "left", "baseline": "middle", "fontSize": 13, "color": t["text"]},
            "encoding": {"y": {"field": "i", "type": "ordinal", "axis": None}, "x": {"value": 0},
                         "text": {"field": "line"}}}


def _section(spec: dict) -> dict:
    """A preset's spec as a part of a larger page: the page holds the schema and the theme."""
    return {k: v for k, v in spec.items() if k not in ("$schema", "config")}


# --- the reports ----------------------------------------------------------------------


def week(conn, end: date, theme: str) -> dict:
    start = end - timedelta(days=6)
    rows = _sessions(conn, start, end)
    before_rows = _sessions(conn, start - timedelta(weeks=4), start - timedelta(days=1))
    this, before = _per_sport(rows), _per_sport(before_rows)
    hours = sum(h for h, _ in this.values())
    hours_before = sum(h for h, _ in before.values()) / 4
    stress = _stress(conn, rows)
    series, _ = analysis.load_series(conn, end, end)
    ratio = series[-1]["ratio"] if series else None
    sleep_h = _mean(conn, "SELECT sleep_s / 3600.0 FROM sleep WHERE date BETWEEN ? AND ?", start, end)
    sleep_score = _mean(conn, "SELECT score FROM sleep WHERE date BETWEEN ? AND ?", start, end)
    hrv = _mean(conn, "SELECT last_night_avg FROM hrv WHERE date BETWEEN ? AND ?", start, end)
    band = conn.execute("SELECT baseline_low, baseline_high FROM hrv WHERE date <= ? AND baseline_low > 0 "
                        "AND baseline_high > 0 "
                        "ORDER BY date DESC LIMIT 1", (end.isoformat(),)).fetchone()
    rhr = _mean(conn, "SELECT resting_hr FROM daily WHERE date BETWEEN ? AND ? AND resting_hr > 0", start, end)
    days = insights.signals(conn, end, 7)["days"]
    flagged = [d for d in days if d["level"] != "clear"]
    alerts = sum(d["level"] == "alert" for d in days)
    goal = _goal(conn, end)
    counts = " · ".join(f"{s} {n}" for s, (_, n) in sorted(this.items(), key=lambda kv: -kv[1][0])) or "none"
    baseline = (f"baseline {band['baseline_low']:.0f}-{band['baseline_high']:.0f}"
                if band and band["baseline_high"] else "no baseline yet")
    signals = "clear" if not flagged else (f"{alerts} alert{'s' if alerts != 1 else ''}" if alerts
                                           else f"{len(flagged)} watch")
    tiles = [
        _tile("Hours", f"{hours:.1f}", f"average before: {hours_before:.1f}", theme),
        _tile("Sessions", str(sum(n for _, n in this.values())), counts[:34], theme),
        _tile("Training stress", str(stress), f"load ratio {_fmt(ratio, '{:.2f}')}", theme),
        _tile("Sleep", _fmt(sleep_h, "{:.1f} h"), f"score {_fmt(sleep_score, '{:.0f}')} on average", theme),
        _tile("HRV", _fmt(hrv, "{:.0f} ms"), baseline, theme),
        _tile("Signals", signals, f"resting HR {_fmt(rhr, '{:.0f}')} on average", theme),
    ]
    title = f"Week of {start:%b %d} – {end:%b %d, %Y}"
    subtitle = [_goal_line(goal)]
    signal_lines = [f"{d['date']}: {d['level']}, off: {', '.join(d['off'])}" for d in flagged]
    sections = [
        ("Hours per sport", _by_sport(this, before, 4, theme)),
        ("Sessions this week", _days(rows, start, theme)),
        ("Training load", _section(charts.pmc(conn, 28, end, theme))),
        ("Recovery", _section(charts.hrv(conn, 28, end, theme))),
        ("Sleep", _section(charts.sleep(conn, 14, end, theme))),
        ("Signals", _text("Signals that lined up", signal_lines, theme)),
    ]
    summary = {"from": start.isoformat(), "to": end.isoformat(), "hours": round(hours, 1),
               "hours_weekly_average_before": round(hours_before, 1),
               "sessions": {s: n for s, (_, n) in this.items()}, "training_stress": stress, "load_ratio": ratio,
               "sleep_hours": round(sleep_h, 2) if sleep_h else None, "hrv": round(hrv) if hrv else None,
               "signals": [{"date": d["date"], "level": d["level"]} for d in flagged],
               "goal": _goal_line(goal)}
    return {"title": title, "subtitle": subtitle, "card": _card(title, subtitle, tiles, theme),
            "sections": sections, "summary": summary}


def season(conn, days: int | None, end: date, theme: str) -> dict:
    goal = _goal(conn, end)
    if not days:
        start = date.fromisoformat(goal["start"]) if goal and goal.get("start") else end - timedelta(weeks=26)
        days = max(28, (end - start).days + 1) if start <= end else 182
    start = end - timedelta(days=days - 1)
    rows = _sessions(conn, start, end)
    weeks = max(1, -(-days // 7))
    hours = sum(r["duration_s"] for r in rows) / 3600
    series, _ = analysis.load_series(conn, start, end)
    ctl_start, ctl_now = (series[0]["chronic"], series[-1]["chronic"]) if series else (None, None)
    vo2 = conn.execute("SELECT date, value FROM vo2max WHERE sport = 'RUNNING' AND value > 0 AND date BETWEEN ? AND ? "
                       "ORDER BY date", (start.isoformat(), end.isoformat())).fetchall()
    run = analysis.Thresholds(conn).at("run") or {}
    bike = analysis.Thresholds(conn).at("bike") or {}
    first = _mean(conn, "SELECT last_night_avg FROM hrv WHERE date BETWEEN ? AND ?", start, start + timedelta(days=27))
    last = _mean(conn, "SELECT last_night_avg FROM hrv WHERE date BETWEEN ? AND ?", end - timedelta(days=27), end)
    tiles = [
        _tile("Season", f"{weeks} weeks", _goal_line(goal).split(" · ")[0][:34], theme),
        _tile("Hours", f"{hours:.0f}", f"{hours / weeks:.1f} per week", theme),
        _tile("Fitness (CTL)", _fmt(ctl_now, "{:.0f}"), f"at the start {_fmt(ctl_start, '{:.0f}')}", theme),
        _tile("VO2max (run)", _fmt(vo2[-1]["value"] if vo2 else None, "{:.0f}"),
              f"at the start {_fmt(vo2[0]['value'] if vo2 else None, '{:.0f}')}", theme),
        _tile("Thresholds", _fmt(run.get("lthr"), "LTHR {:.0f}"),
              f"FTP run {_fmt(run.get('ftp_w'), '{:.0f}')} · bike {_fmt(bike.get('ftp_w'), '{:.0f}')} W", theme),
        _tile("HRV", _fmt(last, "{:.0f} ms"), f"first 4 weeks {_fmt(first, '{:.0f}')} ms", theme),
    ]
    title = f"Season so far: {start:%b %d, %Y} – {end:%b %d, %Y}"
    subtitle = [_goal_line(goal)]
    owner_set = [dict(r) for r in conn.execute(
        "SELECT date, kind, sport, value, note FROM thresholds WHERE date <= ? ORDER BY date", (end.isoformat(),))]
    threshold_lines = [f"{t['date']}: {t['kind']} {t['sport']} {t['value']:g}" + (f" ({t['note']})" if t["note"] else "")
                       for t in owner_set]
    sections = [
        ("Weekly volume", _section(charts.weekly_volume(conn, days, end, theme))),
        ("Load and form", _section(charts.pmc(conn, days, end, theme))),
        ("Intensity", _intensity(conn, weeks, end, theme)),
        ("Fitness", _section(charts.fitness_trend(conn, max(days, 90), end, theme))),
        ("Recovery", _recovery_weeks(conn, start, end, theme)),
        ("Thresholds you set", _text("Thresholds you set", threshold_lines, theme)),
    ]
    summary = {"from": start.isoformat(), "to": end.isoformat(), "weeks": weeks, "hours": round(hours, 1),
               "ctl_start": ctl_start, "ctl_now": ctl_now,
               "vo2max_run": [vo2[0]["value"], vo2[-1]["value"]] if vo2 else None,
               "thresholds_in_force": {"run": {k: run.get(k) for k in ("lthr", "ftp_w")},
                                       "bike": {k: bike.get(k) for k in ("lthr", "ftp_w")}},
               "goal": _goal_line(goal)}
    return {"title": title, "subtitle": subtitle, "card": _card(title, subtitle, tiles, theme),
            "sections": sections, "summary": summary}


# --- output ---------------------------------------------------------------------------


def _card_body(report: dict) -> dict:
    """The card without its own title, under the page's."""
    return {k: v for k, v in _section(report["card"]).items() if k != "title"}


def page_spec(report: dict, theme: str) -> dict:
    """The whole report as one drawing, for the PDF. Each section keeps its own colours and legend."""
    return {"$schema": charts.SCHEMA, "config": charts.config(theme),
            "title": {"text": report["title"], "subtitle": report["subtitle"], "fontSize": 22},
            "vconcat": [_card_body(report)] + [spec for _, spec in report["sections"]], "spacing": 36,
            "resolve": {"scale": {"color": "independent"}, "legend": {"color": "independent"}}}


def _drawn(spec: dict, theme: str, cfg, prefix: str) -> str:
    """A section pre-drawn as SVG, sized by the page rather than in pixels. Its ids (clip paths, gradients) take
    the section's prefix: inline SVGs share one page, and a repeated id would clip one chart by another's area."""
    with tempfile.TemporaryDirectory() as tmp:
        full = {"$schema": charts.SCHEMA, "config": charts.config(theme), **spec}
        svg = charts.render(full, Path(tmp) / "s.svg", "svg", cfg.renderer, cfg.font_dir).read_text()
    head, body = re.sub(r"<\?xml[^>]*>\s*", "", svg).split(">", 1)
    w, h = (re.search(rf'\s{a}="([\d.]+)"', head) for a in ("width", "height"))
    head = re.sub(r'\s(width|height)="[\d.]+"', "", head)  # the page sets the size
    if w and h and "viewBox" not in head:
        head += f' viewBox="0 0 {w.group(1)} {h.group(1)}"'
    body = re.sub(r'\bid="([^"]+)"', rf'id="{prefix}-\1"', body)
    body = re.sub(r'url\(#([^)]+)\)', rf'url(#{prefix}-\1)', body)
    body = re.sub(r'href="#([^"]+)"', rf'href="#{prefix}-\1"', body)
    return head + ">" + body


def _library(cfg) -> str | None:
    """The charting library the renderer bundles in its HTML, to redraw the charts interactive."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            spec = {"$schema": charts.SCHEMA, "data": {"values": [{"x": 1}]}, "mark": "point"}
            text = charts.render(spec, Path(tmp) / "lib.html", "html", cfg.renderer, cfg.font_dir).read_text()
    except (OSError, ValueError, FileNotFoundError):
        return None
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", text, re.S)
    return scripts[0] if len(scripts) == 2 and "vegaEmbed" in scripts[0] else None


def page_html(report: dict, theme: str, cfg) -> str:
    t = charts.THEMES[theme]
    parts, specs = [], {}
    for i, (title, spec) in enumerate([("Summary", _card_body(report))] + report["sections"]):
        specs[f"s{i}"] = {"$schema": charts.SCHEMA, "config": charts.config(theme), **spec}
        parts.append(f'<section><div class="chart" id="s{i}" aria-label="{html.escape(title)}">'
                     f"{_drawn(spec, theme, cfg, f's{i}')}</div></section>")
    library = _library(cfg)
    redraw = ""
    if library:
        data = json.dumps(specs).replace("</", "<\\/")
        redraw = (f"<script>{library}</script>\n<script>const specs = {data};\n"
                  "for (const [id, spec] of Object.entries(specs)) {\n"
                  "  vegaEmbed('#' + id, spec, {renderer: 'svg', actions: false}).catch(() => {});\n}</script>")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(report['title'])}</title>
<style>
  body {{ margin: 0 auto; max-width: 940px; padding: 20px 16px; background: {t['background']}; color: {t['text']};
         font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  p.sub {{ color: {t['muted']}; margin: 0 0 20px; }}
  section {{ margin: 0 0 28px; }}
  .chart {{ overflow-x: auto; }}
  .chart svg {{ width: 100%; height: auto; display: block; }}
  /* The renderer draws in Liberation Sans, which browsers rarely have: a near match instead of a serif. */
  .chart svg text {{ font-family: "Liberation Sans", Arimo, Helvetica, Arial, sans-serif; }}
  footer {{ color: {t['muted']}; font-size: 12px; margin-top: 24px; }}
</style></head><body>
<h1>{html.escape(report['title'])}</h1>
<p class="sub">{html.escape(' · '.join(report['subtitle']))}</p>
{chr(10).join(parts)}
<footer>kata-garmin report. Charts are drawn into the page; where scripts run, they are interactive.</footer>
{redraw}
</body></html>
"""


def make(conn, cfg, preset: str, days: int | None, end: date, theme: str) -> dict:
    report = week(conn, end, theme) if preset == "week-report" else season(conn, days, end, theme)
    stem = cfg.charts_dir / f"{preset}-{end}"
    png = charts.render(report["card"], stem.with_name(stem.name + "-card.png"), "png", cfg.renderer, cfg.font_dir, 2)
    pdf = charts.render(page_spec(report, theme), stem.with_suffix(".pdf"), "pdf", cfg.renderer, cfg.font_dir)
    page = stem.with_suffix(".html")
    page.write_text(page_html(report, theme, cfg))
    store.private(page)
    return {"png": png, "pdf": pdf, "html": page, "summary": report["summary"]}
