"""Workout detail: from the export's original files, from the API for new
activities, and second-by-second on demand."""

import bisect
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import fit, store

MATCH_SECONDS = 120


def _starts(conn) -> tuple[list[float], dict[float, tuple[int, str]]]:
    """Activity start times (UTC epoch) -> (activity_id, sport), multisport parents excluded."""
    index = {}
    for aid, gmt, sport in conn.execute(
            "SELECT activity_id, start_gmt, sport FROM activities "
            "WHERE start_gmt IS NOT NULL AND COALESCE(is_parent, 0) = 0"):
        ts = datetime.strptime(gmt[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        index[ts] = (aid, sport)
    return sorted(index), index


def _match(keys, index, ts):
    i = bisect.bisect_left(keys, ts - MATCH_SECONDS)
    best = None
    while i < len(keys) and keys[i] <= ts + MATCH_SECONDS:
        if best is None or abs(keys[i] - ts) < abs(best - ts):
            best = keys[i]
        i += 1
    return index[best] if best is not None else None


def _uploaded_zips(export: Path):
    """The export's archives of original files: (label, zipfile) pairs, from a folder or the export zip."""
    if export.is_dir():
        for z in sorted(export.rglob("*.zip")):
            if "Uploaded" in z.name or "Uploaded" in str(z.parent):
                yield str(z), zipfile.ZipFile(z)
    elif zipfile.is_zipfile(export):
        outer = zipfile.ZipFile(export)
        for name in outer.namelist():
            if name.endswith(".zip") and "Uploaded" in name:
                yield f"{export}!{name}", zipfile.ZipFile(outer.open(name))


def import_fit(conn, export: Path, force: bool = False) -> dict:
    """Detail for every activity whose original file is in the export."""
    keys, index = _starts(conn)
    done = {r[0] for r in conn.execute("SELECT activity_id FROM activity_detail")}
    counts = {"files": 0, "activity_files": 0, "matched": 0, "written": 0, "skipped_existing": 0,
              "repointed": 0, "unmatched": 0, "errors": 0}
    for label, zf in _uploaded_zips(export):
        for member in zf.namelist():
            if not member.lower().endswith(".fit"):
                continue
            counts["files"] += 1
            try:
                messages = fit.decode(zf.read(member))
            except fit.SdkMissing:
                raise
            except Exception:
                counts["errors"] += 1
                continue
            if fit.file_type(messages) != "activity":
                continue
            counts["activity_files"] += 1
            ts = fit.start_time(messages)
            hit = _match(keys, index, ts) if ts else None
            if not hit:
                counts["unmatched"] += 1
                continue
            counts["matched"] += 1
            activity_id, sport = hit
            ref = f"export:{label}!{member}"
            if activity_id in done and not force:
                # Its detail stays; the reference moves to the export imported
                # last, so an older export can be deleted.
                counts["repointed"] += conn.execute(
                    "UPDATE activity_detail SET file = ? WHERE activity_id = ? AND file_source = 'export' "
                    "AND file IS NOT ?", (ref, activity_id, ref)).rowcount
                counts["skipped_existing"] += 1
                continue
            store.write_detail(conn, activity_id, ref, "export", fit.results(messages, sport))
            done.add(activity_id)
            counts["written"] += 1
            if counts["written"] % 100 == 0:
                conn.commit()
    conn.commit()
    return counts


def fit_dir(cfg) -> Path:
    return cfg.store.parent / "fit"


def download(cfg, client, activity_id: int) -> Path:
    """Fetches an activity's original file through the API and keeps it in the fit folder."""
    data = fit.fit_bytes(client.download(f"/download-service/files/activity/{activity_id}"))
    folder = fit_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"{activity_id}.fit"
    path.write_bytes(data)
    store.private(path)
    return path


def fetch_new(cfg, conn, client, limit: int = 20) -> dict:
    """Detail for the newest API activities that lack it, one download each."""
    rows = conn.execute(
        "SELECT a.activity_id, a.sport FROM activities a LEFT JOIN activity_detail d USING (activity_id) "
        "WHERE d.activity_id IS NULL AND a.source = 'api' AND COALESCE(a.is_parent, 0) = 0 "
        "ORDER BY a.start_local DESC LIMIT ?", (limit,)).fetchall()
    written = 0
    for activity_id, sport in rows:
        path = download(cfg, client, activity_id)
        store.write_detail(conn, activity_id, str(path), "api", fit.results(fit.decode(path.read_bytes()), sport))
        conn.commit()
        written += 1
    return {"written": written}


def original(cfg, conn, activity_id: int, client_factory) -> bytes:
    """An activity's original file: from where the store saw it, else downloaded once and kept."""
    row = conn.execute("SELECT file FROM activity_detail WHERE activity_id = ?", (activity_id,)).fetchone()
    ref = row[0] if row else None
    if ref and ref.startswith("export:"):
        location, _, member = ref[len("export:"):].rpartition("!")
        try:
            if "!" in location:  # the export itself is a zip
                outer, _, inner = location.partition("!")
                with zipfile.ZipFile(outer) as oz, zipfile.ZipFile(oz.open(inner)) as zf:
                    return zf.read(member)
            with zipfile.ZipFile(location) as zf:
                return zf.read(member)
        except (OSError, KeyError, zipfile.BadZipFile):
            pass
    elif ref and Path(ref).is_file():
        return Path(ref).read_bytes()
    cached = fit_dir(cfg) / f"{activity_id}.fit"
    if cached.is_file():
        return cached.read_bytes()
    client = client_factory()
    if client is None:
        raise FileNotFoundError("the original file is not on this machine, and there is no API key to fetch it")
    return download(cfg, client, activity_id).read_bytes()


def chart(cfg, conn, act: dict, client_factory, theme: str) -> dict:
    """A workout's chart, from its original file (downloaded once if this machine lacks it)."""
    from . import charts
    messages = fit.decode(original(cfg, conn, act["activity_id"], client_factory))
    points = fit.samples(messages)
    span = points[-1]["t"] if points else 0
    every = max(10, int(round(span / 200 / 10)) * 10)  # about 200 points across the chart
    return charts.activity(act, series(points, every, act["sport"]), fit.laps(messages), theme)


def series(points: list[dict], every: int, sport: str | None) -> list[dict]:
    """Samples averaged over `every` seconds, with pace for runs."""
    buckets: dict[int, list[dict]] = {}
    for p in points:
        buckets.setdefault(int(p["t"] // every), []).append(p)
    out, previous = [], None
    for b, ps in sorted(buckets.items()):
        if previous is not None and b - previous > 1:
            # A pause: an empty row, so charts break their lines here.
            out.append({"t": (previous + 1) * every, "min": round((previous + 1) * every / 60, 2), "gap": True})
        previous = b
        row = {"t": b * every, "min": round(b * every / 60, 2)}
        for field in ("hr", "speed", "power", "cadence", "altitude", "distance"):
            values = [p[field] for p in ps if p.get(field) is not None]
            if values:
                row[field] = round(sum(values) / len(values), 2) if field != "distance" else round(values[-1], 1)
        if sport == "run" and row.get("speed"):
            row["pace_min_km"] = round(1000 / row["speed"] / 60, 2)
        out.append(row)
    return out


def curves(conn, kind: str, days: int, end: date, compare_days: int | None = None) -> dict:
    """Best efforts in a window (and an earlier window to compare): power by duration, run time by distance."""
    better = max if kind == "power" else min

    def window(start: date, stop: date):
        best: dict[float, tuple[float, str, int]] = {}
        for x, value, day, activity_id in conn.execute(
                "SELECT c.x, c.value, a.date, c.activity_id FROM curves c JOIN activities a USING (activity_id) "
                "WHERE c.kind = ? AND a.date BETWEEN ? AND ?", (kind, start.isoformat(), stop.isoformat())):
            if x not in best or better(value, best[x][0]) == value and value != best[x][0]:
                best[x] = (value, day, activity_id)
        return [{"x": x, "value": v, "date": d, "activity_id": a} for x, (v, d, a) in sorted(best.items())]

    start = end - timedelta(days=days - 1)
    out = {"kind": kind, "unit": "watts by seconds" if kind == "power" else "seconds by meters",
           "window": {"from": start.isoformat(), "to": end.isoformat(), "best": window(start, end)}}
    if compare_days:
        c_end = start - timedelta(days=1)
        c_start = c_end - timedelta(days=compare_days - 1)
        out["compare"] = {"from": c_start.isoformat(), "to": c_end.isoformat(), "best": window(c_start, c_end)}
    return out
