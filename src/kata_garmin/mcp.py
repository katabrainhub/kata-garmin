"""`garmin mcp`: the CLI as an MCP server over stdio, for Claude Desktop (and
Cowork through it) or any other MCP client.

- **Tools:** the reading commands, each answered by the CLI itself, so the
  answers are the CLI's: refreshed from the API first, with `as_of`.
- **Charts** come back as PNG images, beside the file's path.
- **Prompts:** a review and a readiness check, with the coach's guidance.

Standard library only: JSON-RPC 2.0, one message per line. The protocol owns
stdout: a command's output is captured, and anything else written there goes
to stderr.
"""

import base64
import io
import json
import os
import pkgutil
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from . import __version__, analysis, charts, goals, insights, reports

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = """\
These tools read the owner's Garmin data (workouts, sleep, HRV, heart rate, \
stress, Body Battery, training load, fitness) from a local store kept current \
from Garmin's API; each call refreshes what it needs first.
- Start with `status` when unsure what the store holds.
- Every answer carries `as_of` (newest data and last sync per data set): say \
how current the data is when it matters.
- Quote dates and numbers from the output; never estimate a value you can read.
- `chart` (ready-made presets) and `render` (any Vega-Lite spec) return an \
image: show it with one or two sentences on what it shows.
- Asked for a report on the week or the season, call `report` rather than \
composing one: show its card, then give the PDF (for a phone) and the HTML \
page (for a laptop) it saved.
- For a live dashboard to explore in a browser, the owner runs \
`garmin dashboard` in a terminal on their own machine.
- Goals: `plan` lists the owner's goals. When one has a `brain_page` and you \
can read a memory (KataBrain, for example), read that page before planning \
or judging progress, and say so; when one has none, search the memory for \
the goal's name. After saving a training plan for a goal to a memory, offer \
to link them: `brain: <page>` in the goal's notes (`goal`). Change goals \
only on the owner's word.
- For judgments (load, recovery, whether to train hard, progress), follow the \
coach's guidance in the `review` and `readiness` prompts: compare with the \
owner's own baseline, look for several signals moving together, and give no \
medical advice.
- This is the owner's health data: share it only with them, and save it \
elsewhere only when they ask, as a summary."""

DATE = {"type": "string", "format": "date"}  # YYYY-MM-DD; the command rejects anything else


def _date(text: str = "") -> dict:
    text = text.removeprefix("YYYY-MM-DD").removeprefix(", ")
    return {**DATE, "description": text} if text else dict(DATE)


def _int(text: str = "", minimum: int | None = None) -> dict:
    """An integer; the commands treat a count below 1 as nothing to show, so a minimum is stated only where
    another bound matters."""
    return {"type": "integer", **({"description": text} if text else {}), **({"minimum": minimum} if minimum else {})}


def _window(days: int) -> dict:
    return {"days": _int(f"default {days}"), "from": _date(), "to": _date()}  # to: default today


def _flags(args: dict, names: dict) -> list:
    out = []
    for key, flag in names.items():
        if args.get(key) is not None:
            out += [flag, str(args[key])]
    return out


WINDOW_FLAGS = {"days": "--days", "from": "--from", "to": "--to"}


def _goal_argv(a: dict) -> list:
    """`goal` as the command takes it; text as --flag=value, so a value starting with - stays a value."""
    action = a["action"]
    names = {"date": "--date", "sport": "--sport", "priority": "--priority", "target": "--target", "notes": "--notes",
             "start": "--start"}
    names.update({"event_id": "--event"} if action == "add" else {"name": "--name"})
    flags = [f"{flag}={a[key]}" for key, flag in names.items() if a.get(key) is not None] \
        if action in ("add", "set") else []
    if action == "add":
        return ["goal", "add", *flags, *(["--", a["name"]] if a.get("name") else [])]
    return ["goal", action, *flags, str(a.get("goal_id", ""))]


def _threshold_argv(a: dict) -> list:
    if a["action"] == "delete":
        return ["threshold", "delete", str(a.get("threshold_id", ""))]
    flags = [f"--{key}={a[key]}" for key in ("date", "note") if a.get(key) is not None]
    return ["threshold", "set", *flags, "--", str(a.get("kind", "")), str(a.get("sport", "")), str(a.get("value", ""))]


ACTIVITY = {"activity_id": _int("from activities")}

# name: (description, properties, required, argv from the arguments). Kept
# short: every description goes to the model in every conversation; the
# skills say how to use them.
TOOLS = {
    "status": ("What the store holds, the last sync, and the next step. Start here.", {}, [], lambda a: ["status"]),
    "activities": ("Workouts in a window.",
                   {**_window(30), "sport": {"type": "string", "enum": ["run", "bike", "swim", "strength",
                                                                        "multisport", "other"]},
                    "type": {"type": "string", "description": "Garmin type key, e.g. trail_running"},
                    "limit": _int("default 50")}, [],
                   lambda a: ["activities", *_flags(a, {**WINDOW_FLAGS, "sport": "--sport", "type": "--type",
                                                        "limit": "--limit"})]),
    "activity": ("One workout in full, with its computed detail and best efforts.", ACTIVITY, ["activity_id"],
                 lambda a: ["activity", str(a["activity_id"])]),
    "laps": ("A workout's laps, and a pool swim's lengths.", ACTIVITY, ["activity_id"],
             lambda a: ["laps", str(a["activity_id"])]),
    "samples": ("A workout over time: heart rate, pace, power, cadence, altitude.",
                {**ACTIVITY, "every": _int("seconds per row, default 30")}, ["activity_id"],
                lambda a: ["samples", str(a["activity_id"]), *_flags(a, {"every": "--every"})]),
    "curves": ("Best efforts in a window: power by duration, or run time by distance.",
               {"kind": {"type": "string", "enum": ["power", "run"]}, "days": _int("default 90"),
                "compare_days": _int("also the window of this many days before"), "to": _date("YYYY-MM-DD")},
               ["kind"], lambda a: ["curves", a["kind"], *_flags(a, {"days": "--days", "compare_days": "--compare-days",
                                                                    "to": "--to"})]),
    "daily": ("Per day: steps, resting HR, stress, Body Battery, sleep, HRV, readiness.",
              _window(14), [], lambda a: ["daily", *_flags(a, WINDOW_FLAGS)]),
    "day": ("One day through the hours: heart rate, stress, Body Battery, respiration.",
            {"date": _date("default today"), "every": _int("minutes per row, a multiple of 5, default 15", 5)}, [],
            lambda a: ["day", *([a["date"]] if a.get("date") else []), *_flags(a, {"every": "--every"})]),
    "night": ("One night, dated by the morning: sleep stages and HRV readings.",
              {"date": _date("default today")}, [], lambda a: ["night", *([a["date"]] if a.get("date") else [])]),
    "plan": ("The owner's goals, scheduled workouts against what was done, and events such as races.",
             {"back": _int("days, default 14"), "ahead": _int("days, default 14")}, [],
             lambda a: ["plan", *_flags(a, {"back": "--back", "ahead": "--ahead"})]),
    "load": ("Weekly volume per sport, acute and chronic load.", {"weeks": _int("default 8")}, [],
             lambda a: ["load", *_flags(a, {"weeks": "--weeks"})]),
    "intensity": ("Per week and sport: minutes per HR/power zone, TSS; per session, intensity vs FTP or "
                  "threshold HR.", {"weeks": _int("default 4")}, [],
                  lambda a: ["intensity", *_flags(a, {"weeks": "--weeks"})]),
    "nutrition": ("Logged food and drink against goals; sweat loss per session.", _window(7), [],
                  lambda a: ["nutrition", *_flags(a, WINDOW_FLAGS)]),
    "goal": ("Change goals, on the owner's word only: add (name or event_id), set, done, drop, delete.",
             {"action": {"type": "string", "enum": ["add", "set", "done", "drop", "delete"]}, "goal_id": _int(),
              "name": {"type": "string"}, "date": _date(), "sport": {"type": "string", "enum": list(goals.SPORTS)},
              "priority": {"type": "string", "enum": list(goals.PRIORITIES)}, "target": {"type": "string"},
              "notes": {"type": "string"}, "start": _date(), "event_id": _int()},
             ["action"], lambda a: _goal_argv(a)),
    "signals": ("Recovery signals against baseline: watch or alert only when they line up.",
                {"days": _int("default 3"), "to": _date("YYYY-MM-DD")}, [],
                lambda a: ["signals", *_flags(a, {"days": "--days", "to": "--to"})]),
    "patterns": ("Over weeks: sleep_timing, stress_by_hour, recovery (after hard days), heat_drift.",
                 {"kind": {"type": "string", "enum": list(insights.KINDS)}, "weeks": _int("default per kind"),
                  "to": _date("YYYY-MM-DD")}, ["kind"],
                 lambda a: ["patterns", a["kind"], *_flags(a, {"weeks": "--weeks", "to": "--to"})]),
    "trends": ("One metric per week against its 60-day baseline.",
               {"metric": {"type": "string", "description": "e.g. hrv, resting_hr (the skill lists all)"},
                "weeks": _int("default 26"),
                "to": _date("YYYY-MM-DD")}, ["metric"],
               lambda a: ["trends", a["metric"], *_flags(a, {"weeks": "--weeks", "to": "--to"})]),
    "fitness": ("VO2max, race predictions, training status, zones, thresholds in force, fitness age, heat "
                "acclimation, events, records.", {}, [], lambda a: ["fitness"]),
    "threshold": ("Record a threshold the owner tested or chose, on their word: set or delete.",
                  {"action": {"type": "string", "enum": ["set", "delete"]},
                   "kind": {"type": "string", "enum": ["ftp", "lthr", "css"]},
                   "sport": {"type": "string", "enum": ["run", "bike", "swim"]}, "value": {"type": "number"},
                   "date": _date(), "note": {"type": "string"}, "threshold_id": _int()},
                  ["action"], lambda a: _threshold_argv(a)),
    "report": ("A week or season report: a summary card as the image, plus PDF and HTML versions.",
               {"period": {"type": "string", "enum": ["week", "season"]}, "to": _date()}, ["period"],
               lambda a: ["chart", f"{a['period']}-report", *_flags(a, {"to": "--to"})]),
    "chart": ("A ready-made chart, as an image.",
              {"preset": {"type": "string", "enum": sorted(set(charts.PRESETS) - set(reports.REPORTS))},
               "days": _int("window length"),
               "hours": _int("body-battery-curve"), "activity_id": _int("activity preset"),
               "compare_days": _int("curves, weekly-volume"), "to": _date("YYYY-MM-DD, default today"),
               "theme": {"type": "string", "enum": sorted(charts.THEMES)}}, ["preset"],
              lambda a: ["chart", a["preset"], *_flags(a, {"days": "--days", "hours": "--hours",
                                                           "activity_id": "--id", "compare_days": "--compare-days",
                                                           "to": "--to", "theme": "--theme"}),
                         # Half the CLI's scale: an image costs tokens by its pixels, and this reads well in a chat.
                         "--format", "png", "--scale", "1"]),
    "render": ("Any other chart: a Vega-Lite v5 spec, inline data, no config; house style, as an image.",
               {"spec": {"type": "object"}, "name": {"type": "string", "pattern": r"^[A-Za-z0-9_-]{1,60}$"},
                "theme": {"type": "string", "enum": sorted(charts.THEMES)}}, ["spec"], None),
    "sql": ("One read-only SELECT, up to 500 rows; with no statement, the tables and columns.",
            {"statement": {"type": "string"}, "limit": _int("default 500")}, [],
            lambda a: ["sql", a["statement"], *_flags(a, {"limit": "--limit"})] if a.get("statement") else ["schema"]),
}


# What each tool does beyond reading (MCP's defaults: not read-only, destructive, reaching the outside).
# The reading tools refresh the store from Garmin first: a cache of the owner's own data, so still read-only.
ANNOTATIONS = {
    "chart": {"readOnlyHint": False, "destructiveHint": False},  # writes the image into the charts folder
    "report": {"readOnlyHint": False, "destructiveHint": False},
    "render": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    "sql": {"readOnlyHint": True, "openWorldHint": False},
    "goal": {"readOnlyHint": False, "openWorldHint": False},  # delete is destructive
    "threshold": {"readOnlyHint": False, "openWorldHint": False},
}
CHART_NAME = re.compile(r"^[A-Za-z0-9_-]{1,60}$")


def tool_list() -> list[dict]:
    # Unknown arguments are refused in call_tool, so the schema need not say it.
    return [{"name": name, "description": description,
             "inputSchema": {"type": "object", "properties": props, **({"required": required} if required else {})},
             "annotations": ANNOTATIONS.get(name, {"readOnlyHint": True})}
            for name, (description, props, required, _) in TOOLS.items()]


def run_cli(argv: list[str]) -> tuple[int, str]:
    """Runs one CLI command in this process and returns its exit status and output."""
    from . import cli
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as e:  # argparse rejects the arguments
            code = e.code if isinstance(e.code, int) else 2
        except Exception as e:  # noqa: BLE001 - every failure goes back to the client
            print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
            code = 1
    text = out.getvalue().strip() or err.getvalue().strip()
    return code, text


def _loads_from_outside(spec, where: str = "spec") -> str | None:
    """Where a spec would fetch something (data, an image) by URL or from a file, if anywhere."""
    if isinstance(spec, dict):
        for key, value in spec.items():
            if key == "url" and value is not None:
                return f"{where}.url"
            found = _loads_from_outside(value, f"{where}.{key}")
            if found:
                return found
    elif isinstance(spec, list):
        for i, value in enumerate(spec):
            found = _loads_from_outside(value, f"{where}[{i}]")
            if found:
                return found
    return None


def render_spec(args: dict) -> tuple[int, str]:
    """Draws a caller's Vega-Lite spec with the house theme, into the charts folder."""
    from datetime import datetime
    from . import config
    spec = args["spec"]
    if not isinstance(spec, dict):
        return 1, json.dumps({"error": "spec must be a Vega-Lite object"})
    outside = _loads_from_outside(spec)
    if outside:
        return 1, json.dumps({"error": f"the spec loads something from outside itself ({outside}): put the "
                                       "data inline, as data.values"})
    name = args.get("name")
    if name is not None and not (isinstance(name, str) and CHART_NAME.match(name)):
        return 1, json.dumps({"error": "name: letters, digits, - and _ only, up to 60"})
    theme = args.get("theme") or "dark"
    spec = {**spec, "config": charts.config(theme)}
    spec.setdefault("$schema", charts.SCHEMA)
    cfg = config.load()
    name = name or f"custom-{datetime.now():%Y%m%d-%H%M%S}"
    out = (cfg.charts_dir / f"{name}.png").resolve()
    if out.parent != cfg.charts_dir.resolve():
        return 1, json.dumps({"error": "the chart must go in the charts folder"})
    try:
        out = charts.render(spec, out, "png", cfg.renderer, cfg.font_dir, 1)
    except (FileNotFoundError, ValueError, OSError) as e:
        return 1, json.dumps({"error": str(e)})
    return 0, json.dumps({"chart": str(out), "format": "png"})


def call_tool(name: str, args: dict) -> dict:
    description, props, required, argv = TOOLS[name]
    missing = [k for k in required if args.get(k) in (None, "")]
    unknown = [k for k in args if k not in props]
    if missing or unknown:
        problem = (f"missing {', '.join(missing)}" if missing else "") + \
                  ("; " if missing and unknown else "") + (f"unknown {', '.join(unknown)}" if unknown else "")
        return {"content": [{"type": "text", "text": json.dumps({"error": problem})}], "isError": True}
    code, text = render_spec(args) if name == "render" else run_cli(argv(args))
    content = [{"type": "text", "text": text}]
    if name in ("chart", "render", "report") and code == 0:
        try:
            path = Path(json.loads(text)["chart"])
            content.append({"type": "image", "mimeType": "image/png",
                            "data": base64.b64encode(path.read_bytes()).decode()})
        except (ValueError, KeyError, OSError) as e:
            content.append({"type": "text", "text": f"the image could not be read: {e}"})
    return {"content": content, "isError": code != 0}


# --- prompts ----------------------------------------------------------------------


def coach_guidance() -> str:
    """The garmin-coach skill's text: bundled by build.sh, or read from the repository."""
    data = None
    try:
        data = pkgutil.get_data(__package__, "coach.md")
    except OSError:
        pass
    if data is None:
        source = Path(__file__).resolve().parents[2] / "skills" / "garmin-coach" / "SKILL.md"
        data = source.read_bytes() if source.exists() else b""
    text = data.decode()
    if text.startswith("---"):
        text = text.split("---", 2)[-1]
    return text.replace("`{{GARMIN}}`", "the garmin tools").replace("{{GARMIN}}", "the garmin tools").strip()


PROMPTS = {
    "review": ("A training and recovery review for a period, the way a careful coach would",
               [{"name": "period", "description": "day, week or month (default week)", "required": False}],
               lambda a: f"Review my training and recovery for the last {a.get('period') or 'week'}. Use the "
                         "garmin tools (load, intensity, daily, sleep, hrv, trends, activities) and a chart where "
                         "it makes the point faster, then give me the answer first, the evidence, and at most two "
                         "suggestions."),
    "readiness": ("Should I train hard today? Recovery signals against my baseline",
                  [], lambda a: "Should I train hard today? Check last night (night, daily), the last days "
                                "(daily, trends resting_hr and hrv) and my recent load, against my own baseline, "
                                "and answer in a few sentences with the evidence."),
}


def prompt_list() -> list[dict]:
    return [{"name": name, "description": description, "arguments": arguments}
            for name, (description, arguments, _) in PROMPTS.items()]


def get_prompt(name: str, args: dict) -> dict:
    description, _, ask = PROMPTS[name]
    text = f"{ask(args)}\n\n<coach-guidance>\n{coach_guidance()}\n</coach-guidance>"
    return {"description": description, "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


# --- the protocol -----------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _initialize(params: dict) -> dict:
    asked = params.get("protocolVersion")
    return {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
            "serverInfo": {"name": "kata-garmin", "title": "Garmin", "version": __version__},
            "instructions": INSTRUCTIONS}


def _call(params: dict) -> dict:
    name = params.get("name")
    if name not in TOOLS:
        raise RpcError(-32602, f"unknown tool: {name}")
    return call_tool(name, params.get("arguments") or {})


def _prompt(params: dict) -> dict:
    name = params.get("name")
    if name not in PROMPTS:
        raise RpcError(-32602, f"unknown prompt: {name}")
    return get_prompt(name, params.get("arguments") or {})


METHODS = {
    "initialize": _initialize,
    "ping": lambda params: {},
    "tools/list": lambda params: {"tools": tool_list()},
    "tools/call": _call,
    "prompts/list": lambda params: {"prompts": prompt_list()},
    "prompts/get": _prompt,
}


def handle(message) -> dict | None:
    """One JSON-RPC message in, its response out (None for a notification or a response)."""
    if isinstance(message, dict) and "method" not in message and ("result" in message or "error" in message):
        return None  # a response; this server sends no requests
    if not isinstance(message, dict) or "method" not in message:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    if "id" not in message:
        return None  # notifications: initialized, cancelled, ...
    method = METHODS.get(message["method"])
    try:
        if method is None:
            raise RpcError(-32601, f"unknown method: {message['method']}")
        params = message.get("params") or {}
        return {"jsonrpc": "2.0", "id": message["id"], "result": method(params)}
    except RpcError as e:
        return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": e.code, "message": str(e)}}
    except Exception as e:  # noqa: BLE001 - the client gets the failure, the server keeps running
        return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}


def serve(stdin=None, stdout=None) -> int:
    if stdout is None:
        # The protocol keeps the real stdout; anything else writing to it,
        # a child process included, lands on stderr.
        stdout = os.fdopen(os.dup(1), "w", encoding="utf-8")
        os.dup2(2, 1)
        sys.stdout = sys.stderr
    stdin = stdin or sys.stdin
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if isinstance(message, list):  # a batch, from clients of older protocol versions
                reply = [r for r in map(handle, message) if r] or None
            else:
                reply = handle(message)
        if reply is not None:
            stdout.write(json.dumps(reply, separators=(",", ":"), ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
