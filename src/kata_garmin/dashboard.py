"""A live dashboard on this machine: `garmin dashboard` serves the store's charts to a browser.

Only this machine reaches it, and on it only the browser that opened its link:
- it listens on the loopback address;
- it answers only to its own host name, so a web page cannot reach it by
  pointing a name of its own at this machine (DNS rebinding);
- every request carries a token made at start, which the printed link turns
  into a cookie, so other users of the machine cannot read the page;
- the page runs only its own scripts and loads nothing from elsewhere: the
  charting library is the renderer's own, served from here.

Each request refreshes what it reads, as the commands do, so the page stays
current while it runs; the store's data never leaves the machine.
"""

import hmac
import json
import secrets
import threading
import webbrowser
from datetime import date, timedelta
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import __version__, charts, config, detail, importer, queries, reports, store, sync

DEFAULT_PORT = 8787
PRESETS = tuple(p for p in charts.PRESETS if p not in reports.REPORTS and p != "activity")
SPORTS = ("run", "bike", "swim", "strength", "multisport", "other")
MOST_DAYS = 3660
HEADERS = {
    # The library draws with its expression interpreter (`ast`), so no script is evaluated from text.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _day(q: dict, today: date) -> date:
    try:
        return date.fromisoformat(q["to"]) if q.get("to") else today
    except ValueError:
        raise ValueError("to: a date, YYYY-MM-DD") from None


def _count(q: dict, key: str, default: int | None = None, most: int = MOST_DAYS) -> int | None:
    if not q.get(key):
        return default
    try:
        n = int(q[key])
    except ValueError:
        raise ValueError(f"{key}: a whole number") from None
    if not 1 <= n <= most:
        raise ValueError(f"{key}: 1 to {most}")
    return n


def _theme(q: dict) -> str:
    theme = q.get("theme") or "dark"
    if theme not in charts.THEMES:
        raise ValueError(f"theme: {' or '.join(charts.THEMES)}")
    return theme


class Dashboard:
    def __init__(self, cfg, offline: bool = False):
        self.cfg, self.offline = cfg, offline
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()  # one refresh at a time: the page asks for several charts at once
        self.hosts: set[str] = set()
        self.cookie = ""
        self._library: bytes | None = None

    def bind(self, port: int | None = None) -> ThreadingHTTPServer:
        handler = type("Handler", (_Handler,), {"app": self})
        for p in [port] if port is not None else [DEFAULT_PORT, 0]:  # 0: any free port
            try:
                server = ThreadingHTTPServer(("127.0.0.1", p), handler)
                break
            except OSError:
                if port is not None or p == 0:
                    raise
        server.daemon_threads = True
        port = server.server_port
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.cookie = f"kata_garmin_{port}"  # cookies ignore ports: one name per dashboard
        return server

    # --- answers -------------------------------------------------------------------

    def _open(self, needs, end: date):
        conn = store.connect(self.cfg.store)
        if self.offline or not needs:
            return conn, {}
        with self.lock:
            try:
                return conn, sync.ensure(self.cfg, conn, needs, end)
            except Exception as e:  # noqa: BLE001 - the stored data still answers; the page says so
                return conn, {"error": f"{type(e).__name__}: {e}"}

    def _answer(self, conn, needs, refreshed: dict, **fields) -> dict:
        return {**fields, "as_of": queries.as_of(conn, needs), **({"refreshed": refreshed} if refreshed else {})}

    def chart(self, q: dict) -> dict:
        preset = q.get("preset", "")
        if preset not in PRESETS:
            raise ValueError(f"preset: one of {', '.join(PRESETS)}")
        end, theme = _day(q, config.today(self.cfg)), _theme(q)
        days, hours, compare = _count(q, "days"), _count(q, "hours", most=24 * 14), _count(q, "compare_days")
        conn, refreshed = self._open(charts.NEEDS[preset], end)
        try:
            spec = charts.build(conn, preset, days, end, theme, hours, compare)
            return self._answer(conn, charts.NEEDS[preset], refreshed, spec=spec)
        finally:
            conn.close()

    def week(self, q: dict) -> dict:
        end, theme = _day(q, config.today(self.cfg)), _theme(q)
        needs = charts.NEEDS["week-report"]
        conn, refreshed = self._open(needs, end)
        try:
            report = reports.week(conn, end, theme)
            return self._answer(conn, needs, refreshed, spec=report["card"], summary=report["summary"])
        finally:
            conn.close()

    def activities(self, q: dict) -> dict:
        end, days = _day(q, config.today(self.cfg)), _count(q, "days", 84)
        sport = q.get("sport") or None
        if sport and sport not in SPORTS:
            raise ValueError(f"sport: one of {', '.join(SPORTS)}")
        conn, refreshed = self._open(("activities",), end)
        try:
            rows = queries.activities(conn, (end - timedelta(days=days - 1)).isoformat(), end.isoformat(), sport,
                                      None, 500)
            return self._answer(conn, ("activities",), refreshed, activities=rows)
        finally:
            conn.close()

    def activity(self, q: dict) -> dict:
        activity_id, theme = _count(q, "id", most=2 ** 62), _theme(q)
        if activity_id is None:
            raise ValueError("id: the workout's activity_id")
        conn = store.connect(self.cfg.store)
        try:
            act = conn.execute("SELECT * FROM activities WHERE activity_id = ?", (activity_id,)).fetchone()
            if not act:
                raise FileNotFoundError(f"no workout {activity_id} in the store")
            fetch = (lambda: None) if self.offline else (lambda: sync.client(self.cfg, conn, "activities"))
            return {"spec": detail.chart(self.cfg, conn, dict(act), fetch, theme)}
        finally:
            conn.close()

    def library(self) -> bytes | None:
        if self._library is None:
            text = reports._library(self.cfg)
            self._library = text.encode() if text else b""
        return self._library or None

    # --- the server ----------------------------------------------------------------

    def _signed_in(self, h) -> bool:
        try:
            morsel = SimpleCookie(h.headers.get("Cookie", "")).get(self.cookie)
        except CookieError:
            return False
        return bool(morsel) and hmac.compare_digest(morsel.value, self.token)

    def get(self, h) -> None:
        if h.headers.get("Host") not in self.hosts:
            return self.send(h, 403, b"Not this server's name.", "text/plain")
        url = urlsplit(h.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if url.path == "/" and "token" in q:
            if not hmac.compare_digest(q["token"], self.token):
                return self.send(h, 403, b"This link is from another run of `garmin dashboard`.", "text/plain")
            # The token moves to a cookie, and off the address bar and the history.
            return self.send(h, 303, b"", "text/plain", {
                "Location": "/", "Set-Cookie": f"{self.cookie}={self.token}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._signed_in(h):
            return self.send(h, 403, b"Open the link `garmin dashboard` printed, in this browser.", "text/plain")
        if url.path == "/":
            return self.send(h, 200, page().encode(), "text/html; charset=utf-8")
        if url.path == "/app.js":
            return self.send(h, 200, APP.encode(), "text/javascript; charset=utf-8")
        if url.path == "/vega.js":
            library = self.library()
            return self.send(h, 200 if library else 404, library or b"", "text/javascript; charset=utf-8")
        answer = {"/api/chart": self.chart, "/api/week": self.week, "/api/activities": self.activities,
                  "/api/activity": self.activity}.get(url.path)
        if answer is None:
            return self.send(h, 404, b"Not found.", "text/plain")
        try:
            status, body = 200, answer(q)
        except FileNotFoundError as e:
            status, body = 404, {"error": str(e)}
        except ValueError as e:  # a bad parameter, or a store this copy cannot read
            status, body = 400, {"error": str(e)}
        except Exception as e:  # noqa: BLE001 - the page shows it in place of the chart
            status, body = 500, {"error": f"{type(e).__name__}: {e}"}
        self.send(h, status, json.dumps(body, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")

    def send(self, h, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        h.send_response(status)
        for key, value in {**HEADERS, "Content-Type": ctype, "Content-Length": str(len(body)), **(extra or {})}.items():
            h.send_header(key, value)
        h.end_headers()
        h.wfile.write(body)


class _Handler(BaseHTTPRequestHandler):
    app: Dashboard
    server_version = "kata-garmin"
    sys_version = ""

    def do_GET(self):  # noqa: N802 - the name http.server calls; other methods get its 501
        self.app.get(self)

    def log_message(self, *args):  # the first request carries the token: no request log
        pass


def serve(cfg, port: int | None = None, open_browser: bool = True, offline: bool = False) -> int:
    conn = store.connect(cfg.store)
    try:
        importer.catch_up(conn)
    finally:
        conn.close()
    app = Dashboard(cfg, offline)
    server = app.bind(port)
    url = f"http://127.0.0.1:{server.server_port}/?token={app.token}"
    print(f"Garmin dashboard: {url}\n(this machine only; Ctrl-C stops it)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# --- the page ---------------------------------------------------------------------

ACCENT = "#38bdf8"

CSS = """
*{box-sizing:border-box}
body{margin:0;background:var(--background);color:var(--text);
  font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
header,nav,main,footer{max-width:1180px;margin:0 auto;padding-left:16px;padding-right:16px}
header{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-end;justify-content:space-between;padding-top:24px}
h1{margin:0;font-size:22px;letter-spacing:-.01em}
.muted{color:var(--muted);font-size:13px}
#asof{margin:2px 0 0}
.controls{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end}
.controls[hidden]{display:none}
label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)}
select,input,button{font:inherit;color:var(--text);background:var(--card);border:1px solid var(--stroke);
  border-radius:8px;padding:6px 10px}
button{cursor:pointer}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
nav{display:flex;gap:4px;overflow-x:auto;padding-top:16px;padding-bottom:8px;border-bottom:1px solid var(--stroke)}
nav button{border:0;background:none;color:var(--muted);padding:8px 12px;white-space:nowrap}
nav button[aria-current=page]{color:var(--text);background:var(--card);box-shadow:inset 0 -2px 0 var(--accent)}
main{display:grid;gap:16px;padding-top:16px;padding-bottom:16px}
.card{background:var(--background);border:1px solid var(--stroke);border-radius:12px;padding:12px;overflow-x:auto}
/* The library makes each chart an inline block: centred by its card. */
.card{text-align:center}
.note,table,.table-head{text-align:left}
/* The charts name the renderer's font, which browsers rarely have: a near match rather than a serif. */
.chart svg text{font-family:"Liberation Sans",Arimo,Helvetica,Arial,sans-serif}
.note{margin:8px 4px;color:var(--muted);font-size:13px}
.note:empty{display:none}
.note.error{color:#f43f5e}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:8px;border-bottom:1px solid var(--stroke);white-space:nowrap}
th{color:var(--muted);font-weight:600;font-size:12px}
.num{text-align:right;font-variant-numeric:tabular-nums}
button.link{border:0;background:none;padding:0;color:var(--accent);text-align:left;white-space:normal}
.table-head{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;margin:4px 4px 12px}
.table-head h2{margin:0;font-size:16px}
footer{padding-bottom:32px;font-size:12px}
"""


def _tokens(theme: str) -> str:
    return ";".join(f"--{k}:{v}" for k, v in {**charts.THEMES[theme], "accent": ACCENT}.items())


def page() -> str:
    css = (f":root{{color-scheme:dark;{_tokens('dark')}}}"
           f"@media (prefers-color-scheme: light){{:root{{color-scheme:light;{_tokens('light')}}}}}" + CSS)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Garmin dashboard</title>
<style>{css}</style>
<script src="vega.js" defer></script>
<script src="app.js" defer></script>
</head>
<body>
<header>
  <div><h1>Garmin</h1><p class="muted" id="asof">Loading…</p></div>
  <div class="controls">
    <label id="window-field">Window
      <select id="days">
        <option value="28">4 weeks</option><option value="84" selected>12 weeks</option>
        <option value="182">26 weeks</option><option value="365">1 year</option>
      </select>
    </label>
    <label>Ending <input type="date" id="to"></label>
    <button type="button" id="refresh">Refresh</button>
  </div>
</header>
<nav aria-label="Views">
  <button type="button" data-tab="overview">Overview</button>
  <button type="button" data-tab="training">Training</button>
  <button type="button" data-tab="recovery">Recovery</button>
  <button type="button" data-tab="fitness">Fitness</button>
  <button type="button" data-tab="workouts">Workouts</button>
  <button type="button" data-tab="day">Day</button>
</nav>
<main id="main" aria-live="polite"></main>
<footer class="muted">kata-garmin {__version__} · served from this machine only · Ctrl-C in its terminal stops it</footer>
</body>
</html>
"""


APP = r"""
"use strict";
(() => {
  const TABS = {
    overview: [{kind: "week"}, {preset: "kpis"}, {preset: "pmc", days: 28}],
    training: [{preset: "weekly-volume", window: true}, {preset: "pmc", window: true},
               {preset: "power-curve", window: true}, {preset: "run-curve", window: true}],
    recovery: [{preset: "hrv", window: true}, {preset: "sleep", window: true},
               {preset: "body-battery", window: true}],
    fitness: [{preset: "fitness-trend", window: true, least: 365}],
    workouts: "workouts",
    day: [{preset: "day"}, {preset: "night"}, {preset: "body-battery-curve"}],
  };
  const SPORTS = ["run", "bike", "swim", "strength", "multisport", "other"];
  const $ = (id) => document.getElementById(id);
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const theme = () => (dark.matches ? "dark" : "light");
  const state = {tab: "overview", days: 84, to: "", sport: "", workout: null, drawn: 0, run: 0};
  const asOf = {};
  const refreshFailed = new Set();

  function remember() {
    try { localStorage.setItem("kata-garmin-dashboard", JSON.stringify({days: state.days, sport: state.sport})); }
    catch (e) { /* private window: defaults next time */ }
  }
  try {
    const saved = JSON.parse(localStorage.getItem("kata-garmin-dashboard") || "{}");
    if ([28, 84, 182, 365].includes(saved.days)) state.days = saved.days;
    if (SPORTS.includes(saved.sport)) state.sport = saved.sport;
  } catch (e) { /* defaults */ }

  async function getJSON(path, params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) if (value !== "" && value != null) query.set(key, value);
    const response = await fetch(`${path}?${query}`, {credentials: "same-origin", cache: "no-store"});
    const body = await response.json().catch(() => ({error: `${response.status} ${response.statusText}`}));
    if (!response.ok || body.error) throw new Error(body.error || response.statusText);
    return body;
  }

  function when(stamp) {
    if (!stamp) return "never";
    const d = new Date(stamp);
    return isNaN(d) ? stamp : d.toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
  }

  function note(body) {
    Object.assign(asOf, body.as_of || {});
    if (body.refreshed && body.refreshed.error) refreshFailed.add(body.refreshed.error);
    const values = Object.values(asOf);
    const through = values.map((a) => a.data_through).filter(Boolean).sort().at(-1);
    const synced = values.map((a) => a.last_sync).filter(Boolean).sort().at(-1);
    let text = `Data through ${through || "–"} · last sync ${when(synced)}`;
    if (refreshFailed.size) text += ` · refresh failed: ${[...refreshFailed][0]}`;
    $("asof").textContent = text;
  }

  function card(parent, label) {
    const el = document.createElement("section");
    el.className = "card";
    el.setAttribute("aria-label", label);
    const chart = document.createElement("div");
    chart.className = "chart";
    const message = document.createElement("p");
    message.className = "note";
    message.textContent = "Loading…";
    el.append(chart, message);
    parent.append(el);
    return {el, chart, message};
  }

  async function draw(target, spec, run) {
    if (run !== state.run) return;  // a newer render took over
    target.chart.replaceChildren();
    await vegaEmbed(target.chart, spec, {renderer: "svg", actions: false, ast: true});
    target.message.textContent = "";
  }

  function fail(target, error) {
    target.chart.replaceChildren();
    target.message.textContent = error.message;
    target.message.classList.add("error");
  }

  async function chart(target, item, run) {
    try {
      const params = {theme: theme(), to: state.to};
      let body;
      if (item.kind === "week") {
        body = await getJSON("api/week", params);
      } else {
        params.preset = item.preset;
        if (item.window) params.days = Math.max(state.days, item.least || 0);
        else if (item.days) params.days = item.days;
        body = await getJSON("api/chart", params);
      }
      note(body);
      await draw(target, body.spec, run);
    } catch (e) {
      fail(target, e);
    }
  }

  function cell(row, text, numeric) {
    const td = document.createElement("td");
    if (numeric) td.className = "num";
    td.textContent = text == null || text === "" ? "–" : String(text);
    row.append(td);
    return td;
  }

  async function openWorkout(target, workout, run) {
    state.workout = workout;
    target.message.classList.remove("error");
    target.message.textContent = `Loading ${workout.name || "the workout"}…`;
    try {
      const body = await getJSON("api/activity", {id: workout.activity_id, theme: theme()});
      await draw(target, body.spec, run);
    } catch (e) {
      fail(target, e);
    }
  }

  async function workouts(main, run) {
    const detail = card(main, "Workout");
    detail.message.textContent = "Choose a workout below to see it over time.";
    const box = document.createElement("section");
    box.className = "card";
    box.setAttribute("aria-label", "Workouts");
    const head = document.createElement("div");
    head.className = "table-head";
    const title = document.createElement("h2");
    title.textContent = "Workouts";
    const label = document.createElement("label");
    label.textContent = "Sport";
    const select = document.createElement("select");
    for (const value of ["", ...SPORTS]) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value || "All sports";
      option.selected = value === state.sport;
      select.append(option);
    }
    select.addEventListener("change", () => { state.sport = select.value; remember(); render(); });
    label.append(select);
    head.append(title, label);
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    for (const [name, numeric] of [["Date"], ["Workout"], ["Sport"], ["Minutes", 1], ["km", 1], ["Avg HR", 1],
                                   ["Load", 1]]) {
      const th = document.createElement("th");
      th.textContent = name;
      if (numeric) th.className = "num";
      header.append(th);
    }
    const tbody = table.createTBody();
    box.append(head, table);
    main.append(box);
    try {
      const body = await getJSON("api/activities", {days: state.days, to: state.to, sport: state.sport});
      note(body);
      if (!body.activities.length) {
        const empty = tbody.insertRow();
        const td = cell(empty, "No workouts in this window.");
        td.colSpan = 7;
      }
      for (const workout of body.activities) {
        const row = tbody.insertRow();
        cell(row, workout.date);
        const name = document.createElement("button");
        name.type = "button";
        name.className = "link";
        name.textContent = workout.name || workout.type || "Workout";
        name.addEventListener("click", () => {
          detail.el.scrollIntoView({behavior: "smooth", block: "start"});
          openWorkout(detail, workout, state.run);
        });
        cell(row, "").replaceChildren(name);
        cell(row, workout.sport);
        cell(row, workout.minutes, true);
        cell(row, workout.km || null, true);  // no distance: strength, indoor rides
        cell(row, workout.avg_hr, true);
        cell(row, workout.training_load == null ? null : Math.round(workout.training_load), true);
      }
      if (state.workout && body.activities.some((w) => w.activity_id === state.workout.activity_id)) {
        openWorkout(detail, state.workout, run);
      }
    } catch (e) {
      fail(detail, e);
    }
  }

  async function render() {
    state.run += 1;
    state.drawn = Date.now();
    const run = state.run;
    const main = $("main");
    main.replaceChildren();
    for (const button of document.querySelectorAll("nav button")) {
      button.setAttribute("aria-current", button.dataset.tab === state.tab ? "page" : "false");
    }
    const view = TABS[state.tab];
    $("window-field").hidden = !(view === "workouts" || view.some((item) => item.window));
    if (typeof vegaEmbed === "undefined") {
      const target = card(main, "Missing renderer");
      fail(target, new Error("No chart renderer: run `garmin setup --renderer`, then start `garmin dashboard` again."));
      return;
    }
    if (view === "workouts") return workouts(main, run);
    await Promise.all(view.map((item) => chart(card(main, item.preset || "This week"), item, run)));
  }

  function show(tab) {
    if (!(tab in TABS)) tab = "overview";
    if (tab !== state.tab) state.workout = null;
    state.tab = tab;
    if (location.hash.slice(1) !== tab) history.replaceState(null, "", `#${tab}`);
    render();
  }

  $("days").value = String(state.days);
  $("days").addEventListener("change", () => { state.days = Number($("days").value); remember(); render(); });
  $("to").addEventListener("change", () => { state.to = $("to").value; render(); });
  $("refresh").addEventListener("click", () => { refreshFailed.clear(); render(); });
  for (const button of document.querySelectorAll("nav button")) {
    button.addEventListener("click", () => show(button.dataset.tab));
  }
  window.addEventListener("hashchange", () => show(location.hash.slice(1)));
  dark.addEventListener("change", render);
  // Live while open: redraw every ten minutes the page is in view (each request refreshes the store first).
  const STALE = 10 * 60 * 1000;
  setInterval(() => { if (document.visibilityState === "visible" && Date.now() - state.drawn > STALE) render(); },
              60 * 1000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && Date.now() - state.drawn > STALE) render();
  });
  show(location.hash.slice(1));
})();
"""
