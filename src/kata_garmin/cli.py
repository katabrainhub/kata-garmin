"""`garmin`: the command agents run. Output is compact JSON (or --format md).

Every reading command refreshes what it needs from the API first (unless
--offline), then answers from the store, with `as_of` per data set.
"""

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from . import (__version__, analysis, build, keys, backup, charts, config, detail, fit, goals, importer, insights,
               monitor, queries, reports, store, sync, thresholds)

DAYS_DEFAULT = 14


def emit(obj, fmt: str) -> None:
    if fmt == "md":
        print(to_markdown(obj))
    else:
        print(queries.dumps(obj))


def to_markdown(obj) -> str:
    def table(rows):
        if not rows:
            return "_none_"
        cols = list(dict.fromkeys(k for r in rows for k in r))
        lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        for r in rows:
            lines.append("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
        return "\n".join(lines)

    if isinstance(obj, list) and all(isinstance(r, dict) for r in obj):
        return table(obj)
    if isinstance(obj, dict):
        parts = []
        for k, v in obj.items():
            if isinstance(v, list) and all(isinstance(r, dict) for r in v):
                parts.append(f"**{k}**\n\n{table(v)}")
            elif isinstance(v, dict) and v and all(isinstance(x, dict) for x in v.values()):
                parts.append(f"**{k}**\n\n{table([{'name': n, **x} for n, x in v.items()])}")
            else:
                parts.append(f"**{k}**: {json.dumps(v, ensure_ascii=False, default=str)}")
        return "\n\n".join(parts)
    return str(obj)


def fail(message: str, next_step: str | None = None, code: int = 1) -> int:
    print(queries.dumps({"error": message, "next": next_step}))
    return code


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="garmin", description="Your Garmin data, from a local store.")
    p.add_argument("--version", action="version", version=f"kata-garmin {__version__} ({build()})")
    p.add_argument("--format", choices=("json", "md"), default="json")
    p.add_argument("--offline", action="store_true", help="never call the API; answer from the store")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="what the store holds and what to do next")
    sub.add_parser("schema", help="tables, views and columns, for sql")
    imp = sub.add_parser("import", help="load or merge a Garmin export (folder or zip): a snapshot first, then "
                                         "summaries, workout detail and all-day data; says what changed")
    imp.add_argument("path", nargs="?", help="the export; default: the newest one waiting in the exports folder")
    imp.add_argument("--dry-run", action="store_true", help="count what the summaries would load; change nothing")
    imp.add_argument("--summaries-only", action="store_true", help="skip workout detail and all-day data")
    imp.add_argument("--no-snapshot", action="store_true", help="skip the snapshot of the store taken first")
    impf = sub.add_parser("import-fit", help="workout detail from the export's original files")
    impf.add_argument("path", nargs="?", help="the export (folder or zip); default: the last one imported")
    impf.add_argument("--force", action="store_true", help="recompute activities that already have detail")
    impm = sub.add_parser("import-monitoring",
                          help="all-day monitoring, sleep stages and HRV readings from the export's original files")
    impm.add_argument("path", nargs="?", help="the export (folder or zip); default: the last one imported")
    bk = sub.add_parser("backup", help="a compressed snapshot of the store (or: schedule HH:MM, unschedule)")
    bk.add_argument("action", nargs="?", choices=("now", "schedule", "unschedule"), default="now")
    bk.add_argument("at", nargs="?", default="03:45", help="schedule only: the daily time, HH:MM")
    bk.add_argument("--to", help="folder; default: backups/ beside the store")
    bk.add_argument("--keep", type=int, default=14, help="snapshots to keep (default 14)")
    rs = sub.add_parser("restore", help="replace the store with a snapshot (the current one is kept beside it)")
    rs.add_argument("file")
    rs.add_argument("--yes", action="store_true", help="really replace the store")
    au = sub.add_parser("auth", help="the API key: check it works (default), set it from stdin, or remove it")
    au.add_argument("action", nargs="?", choices=("check", "set", "remove"), default="check")
    sub.add_parser("mcp", help="serve these commands to an MCP client over stdio (Claude Desktop, Cowork)")
    st = sub.add_parser("setup", help="this machine's settings (per-user conf), and the FIT SDK and chart renderer")
    for flag in ("store", "timezone", "env-file", "charts-dir", "exports-dir", "renderer", "font-dir"):
        st.add_argument(f"--{flag}", dest=f"set_{flag.replace('-', '_')}", metavar="VALUE",
                        help=f"set {flag} in the per-user conf ('' removes it)")
    st.add_argument("--fit-sdk", action="store_true", help="download Garmin's FIT SDK (pinned, hash-checked)")
    st.add_argument("--accept-fit-license", action="store_true", help="accept Garmin's FIT Protocol License")
    st.add_argument("--renderer-download", dest="renderer_download", action="store_true",
                    help="download vl-convert for this platform (pinned, hash-checked)")
    syn = sub.add_parser("sync", help="refresh from the API now")
    syn.add_argument("--dataset", action="append", choices=sorted(sync.FETCHERS))
    syn.add_argument("--since", help="YYYY-MM-DD; default: where each data set left off")
    syn.add_argument("--force", action="store_true", help="ignore the cooldown")

    def window(sp, days=DAYS_DEFAULT):
        sp.add_argument("--from", dest="start")
        sp.add_argument("--to", dest="end")
        sp.add_argument("--days", type=int, default=days)

    act = sub.add_parser("activities", help="activities in a date window")
    window(act, 30)
    act.add_argument("--sport", choices=("run", "bike", "swim", "strength", "multisport", "other"))
    act.add_argument("--type", dest="type_key", help="Garmin type key, e.g. trail_running")
    act.add_argument("--limit", type=int, default=50)
    one = sub.add_parser("activity", help="one activity in full, with its laps and computed detail")
    one.add_argument("activity_id", type=int)
    lp = sub.add_parser("laps", help="an activity's laps (and pool lengths)")
    lp.add_argument("activity_id", type=int)
    sm = sub.add_parser("samples", help="an activity second by second, averaged over --every seconds")
    sm.add_argument("activity_id", type=int)
    sm.add_argument("--every", type=int, default=30)
    cv = sub.add_parser("curves", help="best efforts: power by duration, or run time by distance")
    cv.add_argument("kind", choices=("power", "run"))
    cv.add_argument("--days", type=int, default=90)
    cv.add_argument("--compare-days", type=int, help="also the window of this many days before it")
    cv.add_argument("--to", dest="end")
    for name, text in (("daily", "steps, resting HR, stress, Body Battery, sleep, HRV, readiness per day"),
                       ("sleep", "sleep per night"), ("hrv", "overnight HRV and its baseline"),
                       ("readiness", "Garmin's morning readiness score (export only)")):
        window(sub.add_parser(name, help=text))
    window(sub.add_parser("nutrition", help="food and drink logged in Garmin Connect, and sweat loss per session"), 7)
    dy = sub.add_parser("day", help="a day through the hours: heart rate, stress, Body Battery, respiration, steps")
    dy.add_argument("date", nargs="?", help="YYYY-MM-DD; default today")
    dy.add_argument("--every", type=int, default=15, help="minutes per row, a multiple of 5 (default 15)")
    nt = sub.add_parser("night", help="a night's sleep stages and HRV readings, with its sleep and HRV summary")
    nt.add_argument("date", nargs="?", help="YYYY-MM-DD, the morning the night ended; default today")
    pl = sub.add_parser("plan", help="scheduled workouts against what was done, and calendar events")
    pl.add_argument("--back", type=int, default=14, help="days before today (default 14)")
    pl.add_argument("--ahead", type=int, default=14, help="days after today (default 14)")
    ld = sub.add_parser("load", help="weekly volume per sport, and acute/chronic load")
    ld.add_argument("--weeks", type=int, default=8)
    tr = sub.add_parser("trends", help="one metric over time, against its 60-day baseline")
    tr.add_argument("metric", choices=sorted(analysis.METRICS))
    tr.add_argument("--weeks", type=int, default=26)
    tr.add_argument("--to", dest="end")
    gl = sub.add_parser("goals", help="the owner's goals, and calendar events that could become one")
    gl.add_argument("--all", action="store_true", help="done and dropped goals too")
    go = sub.add_parser("goal", help="add or change a goal (only on the owner's word)")
    gsub = go.add_subparsers(dest="action", required=True)

    def goal_fields(sp):
        sp.add_argument("--date", help="the race or target date, YYYY-MM-DD")
        sp.add_argument("--sport", choices=goals.SPORTS)
        sp.add_argument("--priority", help="A (the season's main goal), B or C")
        sp.add_argument("--target", help='e.g. "sub 3:30", "3 runs a week"')
        sp.add_argument("--notes", help='free text; "brain: <page>" points an agent to the plan behind it')
        sp.add_argument("--start", help="when the plan for it begins, YYYY-MM-DD (gives the plan's week)")

    ga = gsub.add_parser("add", help="a new goal: a name, or --event to start from a calendar event")
    ga.add_argument("name", nargs="?")
    ga.add_argument("--event", type=int, dest="event_id", help="a Garmin calendar event's id (garmin plan)")
    goal_fields(ga)
    gs = gsub.add_parser("set", help="change a goal's fields")
    gs.add_argument("goal_id", type=int)
    gs.add_argument("--name")
    goal_fields(gs)
    for action, text in (("done", "mark it reached"), ("drop", "mark it given up"), ("delete", "remove it")):
        gsub.add_parser(action, help=text).add_argument("goal_id", type=int)
    sub.add_parser("thresholds", help="the thresholds in force per sport, the owner's own and Garmin's")
    th = sub.add_parser("threshold", help="record a threshold the owner tested or chose (only on their word)")
    tsub = th.add_subparsers(dest="action", required=True)
    ts = tsub.add_parser("set", help="ftp (W), lthr (bpm) or css (s/100 m) for a sport, from a date")
    ts.add_argument("kind", choices=("ftp", "lthr", "css"))
    ts.add_argument("sport", choices=("run", "bike", "swim"))
    ts.add_argument("value", type=float)
    ts.add_argument("--date", help="from when it applies, YYYY-MM-DD; default today")
    ts.add_argument("--note", help='e.g. "20-minute test"')
    tsub.add_parser("delete", help="remove one (garmin thresholds lists them)").add_argument("threshold_id", type=int)
    sg = sub.add_parser("signals", help="recovery signals against their baselines; an alert when they line up")
    sg.add_argument("--days", type=int, default=3, help="days to check, ending --to (default 3)")
    sg.add_argument("--to", dest="end")
    pt = sub.add_parser("patterns", help="patterns over weeks: sleep timing, stress by hour, recovery, heat drift")
    pt.add_argument("kind", choices=insights.KINDS)
    pt.add_argument("--weeks", type=int, help="window; each kind has its own default")
    pt.add_argument("--to", dest="end")
    it = sub.add_parser("intensity", help="time per heart-rate and power zone, and training stress, per week")
    it.add_argument("--weeks", type=int, default=4)
    sub.add_parser("fitness", help="VO2max, race predictions, training status, thresholds")
    sub.add_parser("records", help="personal records")
    ch = sub.add_parser("chart", help="a chart preset as PNG, SVG, interactive HTML or a Vega-Lite spec")
    ch.add_argument("preset", choices=sorted(charts.PRESETS))
    ch.add_argument("--days", type=int, help="window length; each preset has its own default")
    ch.add_argument("--hours", type=int, help="body-battery-curve only: hours to show (default 30)")
    ch.add_argument("--id", dest="activity_id", type=int, help="activity preset only: which activity")
    ch.add_argument("--compare-days", type=int,
                    help="curve presets and weekly-volume: also the window of this many days before")
    ch.add_argument("--to", dest="end", help="last day, YYYY-MM-DD; default today")
    ch.add_argument("--theme", choices=sorted(charts.THEMES), default="dark")
    ch.add_argument("--format", dest="chart_format", choices=("png", "svg", "html", "pdf", "spec"), default="png",
                    help="ignored by week-report and season-report, which write a PNG card, a PDF and an HTML page")
    ch.add_argument("--out", help="output file; default <charts_dir>/<preset>-<date>.<format>")
    ch.add_argument("--scale", type=float, default=2, help="PNG pixel scale (default 2)")
    th = sub.add_parser("chart-theme", help="print the house chart style as a Vega-Lite config")
    th.add_argument("theme", choices=sorted(charts.THEMES))
    q = sub.add_parser("sql", help="a read-only SELECT against the store")
    q.add_argument("statement")
    q.add_argument("--limit", type=int, default=queries.SQL_ROW_CAP)
    return p


# Which API data sets each reading command depends on.
NEEDS = {
    "activities": ("activities",), "activity": ("activities",),
    "daily": ("daily", "sleep", "hrv"), "sleep": ("sleep",), "hrv": ("hrv",), "readiness": (),
    "load": ("activities",), "intensity": ("activities", "zones"), "fitness": ("vo2max", "fitness_age", "zones"),
    "records": (),
    "day": ("intraday", "body_battery", "sleep"), "night": ("night", "sleep", "hrv"), "plan": ("activities",),
    "signals": ("daily", "sleep", "hrv", "activities"), "nutrition": ("hydration", "nutrition", "activities"),
}
PATTERN_NEEDS = {
    "sleep_timing": ("sleep",), "stress_by_hour": ("intraday", "daily"),
    "recovery": ("activities", "daily", "sleep", "hrv"), "heat_drift": ("activities",),
}
TREND_NEEDS = {
    "resting_hr": "daily", "stress": "daily", "body_battery_high": "daily", "steps": "daily",
    "hrv": "hrv", "sleep_hours": "sleep", "sleep_score": "sleep", "sleep_respiration": "sleep",
    "hydration_ml": "hydration", "calories_in": "nutrition",
    "vo2max_running": "vo2max", "vo2max_cycling": "vo2max", "weight": "weight",
    "run_pace_min_km": "activities", "run_hr": "activities", "weekly_hours": "activities",
    "decoupling_run": "activities", "decoupling_bike": "activities", "ef_run": "activities",
    "ef_bike": "activities", "norm_power": "activities",
    "heat_acclimation": "acclimation", "fitness_age": "fitness_age",
}


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    cfg = config.load()
    fmt = args.format
    if args.command == "mcp":
        from . import mcp
        return mcp.serve()
    store.private(config.data_dir())  # kata-garmin's own folder: the store by default, its downloads
    conn = None
    if args.command == "setup":
        from . import setup
        settings = {k[len("set_"):]: v for k, v in vars(args).items() if k.startswith("set_")}
        try:
            emit(setup.run(settings, args.fit_sdk, args.accept_fit_license, args.renderer_download), fmt)
        except (ValueError, OSError) as e:
            return fail(str(e))
        return 0
    try:
        if args.command == "chart-theme":
            print(json.dumps(charts.config(args.theme), indent=1))
            return 0
        if args.command == "backup":
            if args.action == "schedule":
                emit(backup.schedule(cfg, args.at, args.keep), fmt)
            elif args.action == "unschedule":
                emit(backup.unschedule(), fmt)
            else:
                emit(backup.take(cfg, Path(args.to).expanduser() if args.to else None, args.keep), fmt)
            return 0
        if args.command == "restore":
            file = Path(args.file).expanduser()
            if not args.yes:
                return fail(f"this replaces {cfg.store} with {file.name}; the current store is kept beside it",
                            f"garmin restore {file} --yes")
            emit(backup.restore(cfg, file), fmt)
            return 0
        if args.command == "sql":
            if not cfg.store.exists():
                return fail("the store does not exist yet", "garmin import <export>")
            emit(queries.sql(cfg.store, args.statement, args.limit), fmt)
            return 0

        conn = store.connect(cfg.store)
        today = config.today(cfg)
        # After an upgrade that added export data: loaded once, from the export imported last.
        if args.command not in ("import", "backup", "restore"):
            caught = importer.catch_up(conn)
            if caught and caught.get("loaded"):
                print(f"kata-garmin {__version__}: loaded {', '.join(caught['loaded'])} from {caught['from']}",
                      file=sys.stderr)

        if args.command == "status":
            emit(queries.status(conn, cfg, config.key_source(cfg)), fmt)
            return 0
        if args.command == "schema":
            emit(queries.schema(conn), fmt)
            return 0
        if args.command == "import":
            if not args.path:
                waiting = importer.waiting_exports(conn, cfg)
                if not waiting:
                    return fail(f"no export waiting in {cfg.exports_dir}",
                                "put the export (folder or zip) there, or give its path: garmin import <path>")
                args.path = str(waiting[0])
            path = Path(args.path).expanduser()
            if not path.exists():
                return fail(f"{path} does not exist", "give the export's folder or zip")
            if args.dry_run:
                emit({"imported": importer.run(conn, path, dry_run=True), "dry_run": True}, fmt)
            else:
                emit(importer.import_all(cfg, conn, path, details=not args.summaries_only,
                                         snapshot=not args.no_snapshot), fmt)
            return 0
        if args.command in ("import-fit", "import-monitoring"):
            path = Path(args.path).expanduser() if args.path else None
            if path is None:
                row = conn.execute("SELECT path FROM imports ORDER BY id DESC LIMIT 1").fetchone()
                path = Path(row[0]) if row else None
            if path is None or not path.exists():
                return fail("no export to read", f"garmin {args.command} <export folder or zip>")
            if args.command == "import-fit":
                emit({"import_fit": detail.import_fit(conn, path, force=args.force), "export": str(path)}, fmt)
            else:
                emit({"import_monitoring": monitor.import_monitoring(conn, path, cfg.timezone),
                      "export": str(path)}, fmt)
            return 0
        if args.command in ("laps", "samples"):
            act = conn.execute("SELECT activity_id, date, name, sport, type FROM activities WHERE activity_id = ?",
                               (args.activity_id,)).fetchone()
            if not act:
                return fail(f"no activity {args.activity_id} in the store", "garmin activities --days 30")
            if args.command == "laps":
                emit({"activity": dict(act),
                      "laps": queries.rows(conn.execute("SELECT * FROM laps WHERE activity_id = ? ORDER BY idx",
                                                        (args.activity_id,))),
                      "lengths": queries.rows(conn.execute("SELECT * FROM swim_lengths WHERE activity_id = ? "
                                                           "ORDER BY idx", (args.activity_id,)))}, fmt)
                return 0
            data = detail.original(cfg, conn, args.activity_id, lambda: sync.client(cfg, conn, "activities"))
            points = fit.samples(fit.decode(data))
            emit({"activity": dict(act), "every_s": args.every,
                  "series": detail.series(points, args.every, act["sport"])}, fmt)
            return 0
        if args.command == "curves":
            end = date.fromisoformat(args.end) if args.end else today
            refreshed = {} if args.offline else sync.ensure(cfg, conn, ("activities",), end)
            data = detail.curves(conn, "power" if args.kind == "power" else "run_time", args.days, end,
                                 args.compare_days)
            emit({"as_of": queries.as_of(conn, ("activities",)), "data": data, **({"refreshed": refreshed} if refreshed else {})}, fmt)
            return 0
        if args.command == "auth":
            if args.action == "remove":
                emit({"removed_from": keys.remove(config.DEFAULT_KEY_FILE)}, fmt)
                return 0
            stored = None
            if args.action == "set":
                if sys.stdin.isatty():
                    import getpass
                    key = getpass.getpass("Garmin Personal API key (not shown): ")
                else:
                    key = sys.stdin.read()
                stored = keys.store(key, config.DEFAULT_KEY_FILE)
            result = sync.auth_check(cfg)
            if stored:
                result = {"stored_in": stored, **result}
            emit(result, fmt)
            return 0 if result["ok"] else 1
        if args.command == "thresholds":
            emit(thresholds.listing(conn), fmt)
            return 0
        if args.command == "threshold":
            if args.action == "set":
                result = thresholds.add(conn, args.kind, args.sport, args.value, args.date, args.note, today)
            else:
                result = thresholds.delete(conn, args.threshold_id)
            emit(result, fmt)
            return 0
        if args.command == "goals":
            emit(goals.listing(conn, today, closed=args.all), fmt)
            return 0
        if args.command == "goal":
            fields = {k: getattr(args, k, None) for k in goals.FIELDS}
            if args.action == "add":
                result = goals.add(conn, fields, today, args.event_id)
            elif args.action == "set":
                result = goals.update(conn, args.goal_id, fields, today)
            elif args.action == "delete":
                result = goals.delete(conn, args.goal_id)
            else:
                result = goals.set_status(conn, args.goal_id, {"done": "done", "drop": "dropped"}[args.action], today)
            emit(result, fmt)
            return 0
        if args.command == "sync":
            since = date.fromisoformat(args.since) if args.since else None
            emit([sync.sync(cfg, conn, d, since=since, force=args.force)
                  for d in (args.dataset or sorted(sync.FETCHERS))], fmt)
            return 0

        if args.command == "chart":
            end = date.fromisoformat(args.end) if args.end else today
            refreshed = {} if args.offline else sync.ensure(cfg, conn, charts.NEEDS[args.preset], end)
            if args.preset in reports.REPORTS:
                files = reports.make(conn, cfg, args.preset, args.days, end, args.theme)
                result = {"chart": str(files["png"]), "pdf": str(files["pdf"]), "html": str(files["html"]),
                          "format": "png", "preset": args.preset, "about": charts.PRESETS[args.preset][0],
                          "summary": files["summary"], "as_of": queries.as_of(conn, charts.NEEDS[args.preset])}
                if refreshed:
                    result["refreshed"] = refreshed
                emit(result, fmt)
                return 0
            if args.preset == "activity":
                if not args.activity_id:
                    return fail("the activity preset needs --id", "garmin activities --days 14")
                act = conn.execute("SELECT * FROM activities WHERE activity_id = ?", (args.activity_id,)).fetchone()
                if not act:
                    return fail(f"no activity {args.activity_id} in the store", "garmin activities --days 30")
                data = detail.original(cfg, conn, args.activity_id, lambda: sync.client(cfg, conn, "activities"))
                messages = fit.decode(data)
                points = fit.samples(messages)
                span = points[-1]["t"] if points else 0
                every = max(10, int(round(span / 200 / 10)) * 10)  # about 200 points across the chart
                spec = charts.activity(dict(act), detail.series(points, every, act["sport"]),
                                       fit.laps(messages), args.theme)
            elif args.preset in ("power-curve", "run-curve"):
                kind = "power" if args.preset == "power-curve" else "run_time"
                spec = charts.curve(detail.curves(conn, kind, args.days or charts.PRESETS[args.preset][1], end,
                                                  args.compare_days or 365), args.theme)
            else:
                spec = charts.build(conn, args.preset, args.days, end, args.theme, args.hours, args.compare_days)
            ext = {"spec": "vl.json"}.get(args.chart_format, args.chart_format)
            stem = f"{args.preset}-{args.activity_id}" if args.preset == "activity" else f"{args.preset}-{end}"
            out = Path(args.out).expanduser() if args.out else cfg.charts_dir / f"{stem}.{ext}"
            if args.chart_format == "spec":
                out = out.with_suffix("")
            written = charts.render(spec, out, args.chart_format, cfg.renderer, cfg.font_dir, args.scale)
            result = {"chart": str(written), "format": args.chart_format, "preset": args.preset,
                      "about": charts.PRESETS[args.preset][0],
                      "as_of": queries.as_of(conn, charts.NEEDS[args.preset])}
            if refreshed:
                result["refreshed"] = refreshed
            emit(result, fmt)
            return 0

        # Reading commands: refresh what is needed, then answer.
        if args.command in ("trends", "signals", "patterns"):
            end = date.fromisoformat(args.end) if args.end else today
            needs = ((TREND_NEEDS[args.metric],) if args.command == "trends" else
                     PATTERN_NEEDS[args.kind] if args.command == "patterns" else NEEDS["signals"])
        elif args.command in ("daily", "sleep", "hrv", "readiness", "activities", "nutrition"):
            start, end_s = queries.date_window(args.start, args.end, args.days, today)
            end = date.fromisoformat(end_s)
            needs = NEEDS[args.command]
        elif args.command in ("day", "night"):
            end = date.fromisoformat(args.date) if args.date else today
            needs = NEEDS[args.command]
        else:
            end = today
            needs = NEEDS[args.command]
        refreshed = {} if args.offline else sync.ensure(cfg, conn, needs, end)

        if args.command == "activities":
            data = queries.activities(conn, start, end_s, args.sport, args.type_key, args.limit)
        elif args.command == "activity":
            data = queries.activity(conn, args.activity_id)
            if data is None:
                return fail(f"no activity {args.activity_id} in the store", "garmin activities --days 30")
            followed = queries.rows(conn.execute(
                "SELECT name, sport, phrase, steps FROM activity_workouts WHERE activity_id = ? ORDER BY idx",
                (args.activity_id,)))
            if followed:
                data["workout_followed"] = [{**w, "steps": json.loads(w["steps"] or "[]")} for w in followed]
            stress = analysis.activity_stress(conn, args.activity_id)
            if stress:
                data["stress"] = stress
            extra = conn.execute("SELECT * FROM activity_detail WHERE activity_id = ?", (args.activity_id,)).fetchone()
            if extra:
                data["detail"] = {k: extra[k] for k in extra.keys() if k not in ("activity_id", "file")}
                data["lap_count_detail"] = conn.execute("SELECT COUNT(*) FROM laps WHERE activity_id = ?",
                                                        (args.activity_id,)).fetchone()[0]
                data["best_efforts"] = queries.rows(conn.execute(
                    "SELECT kind, x, value FROM curves WHERE activity_id = ? ORDER BY kind, x", (args.activity_id,)))
        elif args.command in ("daily", "sleep", "hrv", "readiness", "nutrition"):
            data = getattr(queries, args.command)(conn, start, end_s)
        elif args.command == "day":
            data = monitor.day(conn, end, args.every)
        elif args.command == "night":
            data = monitor.night(conn, end)
        elif args.command == "plan":
            data = queries.plan(conn, args.back, args.ahead, today)
        elif args.command == "load":
            data = queries.load(conn, args.weeks, today)
        elif args.command == "intensity":
            data = queries.intensity(conn, args.weeks, today)
        elif args.command == "trends":
            data = analysis.trend(conn, args.metric, args.weeks, end)
        elif args.command == "signals":
            data = insights.signals(conn, end, max(1, min(args.days, 31)))
        elif args.command == "patterns":
            data = insights.patterns(conn, args.kind, args.weeks, end, cfg.timezone or None)
        elif args.command == "fitness":
            data = queries.fitness(conn)
        else:
            data = queries.records(conn)
        out = {"as_of": queries.as_of(conn, needs or ("activities",)), "data": data}
        if refreshed:
            out["refreshed"] = refreshed
        emit(out, fmt)
        return 0
    except ValueError as e:
        return fail(str(e))
    except FileNotFoundError as e:
        return fail(f"not found: {e}", "garmin status")
    except KeyboardInterrupt:
        return 130
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
