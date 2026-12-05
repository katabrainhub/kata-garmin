"""The owner's goals: races and targets they train for, kept in the store.

Only the owner sets them, directly or by asking an agent; no import touches
them, so a new export never overwrites them. Garmin's calendar events can
seed one (`event_id`), and the events not yet a goal are offered as
suggestions. `notes` is free text; a `brain: <page>` in it points an agent
with a memory skill to the page that holds the plan behind the goal.

Each store has its own goals: an agent's copy of the store and the one on a
laptop do not share them.
"""

import re
from datetime import date

from . import store

SPORTS = ("run", "bike", "swim", "triathlon", "other")
PRIORITIES = ("A", "B", "C")  # A: the season's main goal
STATUSES = ("active", "done", "dropped")
FIELDS = ("name", "date", "sport", "priority", "target", "notes", "start")  # start: when its plan begins
LIMITS = {"name": 120, "target": 200, "notes": 2000}
BRAIN = re.compile(r"\bbrain:\s*([^\s;,]+)", re.IGNORECASE)


def _clean(fields: dict) -> dict:
    out = {}
    for key in FIELDS:
        if key not in fields or fields[key] is None:
            continue
        value = str(fields[key]).strip()
        if key in LIMITS and len(value) > LIMITS[key]:
            raise ValueError(f"{key} is longer than {LIMITS[key]} characters")
        if key in ("date", "start") and value:
            date.fromisoformat(value)  # YYYY-MM-DD, or ValueError
        if key == "sport" and value and value not in SPORTS:
            raise ValueError(f"sport is one of {', '.join(SPORTS)}")
        if key == "priority" and value:
            value = value.upper()
            if value not in PRIORITIES:
                raise ValueError("priority is A (the season's main goal), B or C")
        out[key] = value or None
    return out


def _row(conn, goal_id: int) -> dict:
    row = conn.execute("SELECT * FROM goals WHERE goal_id = ?", (goal_id,)).fetchone()
    if row is None:
        raise ValueError(f"no goal {goal_id}; `garmin goals` lists them")
    return dict(row)


def _shown(goal: dict, today: date) -> dict:
    out = {k: v for k, v in goal.items() if v is not None and k not in ("created_at",)}
    if goal.get("date"):
        days = (date.fromisoformat(goal["date"]) - today).days
        out["days_to_go"] = days
        out["weeks_to_go"] = round(days / 7, 1)
        if goal.get("start"):  # which week of its plan this is, to read against the plan's own table
            start = date.fromisoformat(goal["start"])
            out["plan_weeks"] = -(-(date.fromisoformat(goal["date"]) - start).days // 7)
            if start <= today:
                out["plan_week"] = (today - start).days // 7 + 1
    ref = BRAIN.search(goal.get("notes") or "")
    if ref:
        out["brain_page"] = ref.group(1)
    return out


def listing(conn, today: date, closed: bool = False) -> dict:
    """Active goals (and with `closed`, done and dropped ones), soonest first, and calendar suggestions."""
    statuses = STATUSES if closed else ("active",)
    goals = [_shown(dict(r), today) for r in conn.execute(
        f"SELECT * FROM goals WHERE status IN ({','.join('?' * len(statuses))}) "
        "ORDER BY date IS NULL, date, priority", statuses)]
    suggestions = [dict(r) for r in conn.execute(
        "SELECT event_id, date, name, race, primary_event FROM events WHERE date >= ? AND event_id NOT IN "
        "(SELECT event_id FROM goals WHERE event_id IS NOT NULL) ORDER BY date LIMIT 10", (today.isoformat(),))]
    return {"goals": goals, "calendar_suggestions": suggestions}


def add(conn, fields: dict, today: date, event_id: int | None = None) -> dict:
    values = _clean(fields)
    if event_id is not None:
        event = conn.execute("SELECT name, date FROM events WHERE event_id = ?", (event_id,)).fetchone()
        if event is None:
            raise ValueError(f"no calendar event {event_id}; `garmin plan` lists them")
        values.setdefault("name", event["name"])
        values.setdefault("date", event["date"])
    if not values.get("name"):
        raise ValueError("a goal needs a name")
    now = store.utcnow()
    cur = conn.execute(
        "INSERT INTO goals (name, date, sport, priority, target, notes, start, status, event_id, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
        (*(values.get(k) for k in FIELDS), event_id, now, now))
    conn.commit()
    return _shown(_row(conn, cur.lastrowid), today)


def update(conn, goal_id: int, fields: dict, today: date) -> dict:
    _row(conn, goal_id)
    values = _clean(fields)
    if "name" in values and not values["name"]:
        raise ValueError("a goal needs a name")
    if values:
        conn.execute(f"UPDATE goals SET {', '.join(f'{k} = ?' for k in values)}, updated_at = ? WHERE goal_id = ?",
                     (*values.values(), store.utcnow(), goal_id))
        conn.commit()
    return _shown(_row(conn, goal_id), today)


def set_status(conn, goal_id: int, status: str, today: date) -> dict:
    if status not in STATUSES:
        raise ValueError(f"status is one of {', '.join(STATUSES)}")
    _row(conn, goal_id)
    conn.execute("UPDATE goals SET status = ?, updated_at = ? WHERE goal_id = ?", (status, store.utcnow(), goal_id))
    conn.commit()
    return _shown(_row(conn, goal_id), today)


def delete(conn, goal_id: int) -> dict:
    goal = _row(conn, goal_id)
    conn.execute("DELETE FROM goals WHERE goal_id = ?", (goal_id,))
    conn.commit()
    return {"deleted": goal_id, "name": goal["name"]}
