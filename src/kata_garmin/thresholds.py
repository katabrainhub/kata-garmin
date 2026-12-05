"""Thresholds the owner tested or chose: FTP, threshold heart rate and swim CSS.

Each applies from its date on, ahead of Garmin's zones, so a session is
rated against the threshold of its day (analysis.Thresholds). Set only on
the owner's word; no import touches them. Garmin's power zones and FTP come
only with exports, so a retest reaches the store here first.
"""

from datetime import date

from . import analysis, store

# kind: (unit, lowest, highest, sports it applies to)
KINDS = {
    "ftp": ("W", 50, 700, ("run", "bike")),
    "lthr": ("bpm", 100, 220, ("run", "bike", "swim")),
    "css": ("seconds per 100 m", 50, 300, ("swim",)),
}


def listing(conn) -> dict:
    """The thresholds in force today per sport, every one the owner set, and Garmin's own."""
    limits = analysis.Thresholds(conn)
    keep = ("ftp_w", "lthr", "css_s_per_100m", "hr_zones", "owner_set")
    return {
        "in_force": {s: {k: v for k, v in t.items() if k in keep} for s in limits.sports if (t := limits.at(s))},
        "set_by_owner": [dict(r) for r in conn.execute(
            "SELECT threshold_id, kind, sport, value, date, note FROM thresholds ORDER BY date DESC, threshold_id DESC")],
        "garmin_zones": {s: {k: v for k, v in t.items() if k in ("ftp_w", "lthr", "hr_zones")}
                         for s, t in limits.garmin.items()},
        "units": {kind: unit for kind, (unit, *_) in KINDS.items()},
    }


def add(conn, kind: str, sport: str, value: float, day: str | None, note: str | None, today: date) -> dict:
    if kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}")
    unit, low, high, sports = KINDS[kind]
    if sport not in sports:
        raise ValueError(f"{kind} applies to {', '.join(sports)}")
    if not low <= float(value) <= high:
        raise ValueError(f"{kind} {value} is outside {low}-{high} {unit}")
    day = day or today.isoformat()
    if date.fromisoformat(day) > today:
        raise ValueError("a threshold applies from a day that has come: today or earlier")
    if note and len(note) > 500:
        raise ValueError("note is longer than 500 characters")
    cur = conn.execute("INSERT INTO thresholds (kind, sport, value, date, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (kind, sport, float(value), day, note or None, store.utcnow()))
    conn.commit()
    return {"threshold_id": cur.lastrowid, "kind": kind, "sport": sport, "value": float(value), "unit": unit,
            "date": day, "note": note or None, "in_force": analysis.Thresholds(conn).at(sport)}


def delete(conn, threshold_id: int) -> dict:
    row = conn.execute("SELECT kind, sport, value, date FROM thresholds WHERE threshold_id = ?",
                       (threshold_id,)).fetchone()
    if row is None:
        raise ValueError(f"no threshold {threshold_id}; `garmin thresholds` lists them")
    conn.execute("DELETE FROM thresholds WHERE threshold_id = ?", (threshold_id,))
    conn.commit()
    return {"deleted": threshold_id, **dict(row)}
