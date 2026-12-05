"""Snapshots of the store: take, prune, restore, and a nightly schedule.

A snapshot is SQLite's VACUUM INTO (consistent while the store is in use),
checked with integrity_check, then gzip-compressed: kata-garmin-store-<UTC
time>.db.gz. Snapshots are plain like the store itself, so keep them where the
store is trusted.

On macOS a launchd job cannot reach an external drive (privacy rules refuse
programs launchd starts), so the nightly job runs this CLI inside Docker, which
already has that access.
"""

import gzip
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PREFIX = "kata-garmin-store-"
SUFFIX = ".db.gz"
LABEL = "com.kata-garmin.backup"
# The Python image the scheduled job runs in, pinned (python:3.11-slim).
IMAGE = "python:3.11-slim"


def backups_dir(cfg) -> Path:
    return cfg.backups_dir or cfg.store.parent / "backups"


def _check(path: Path) -> None:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()
    if result != "ok":
        raise ValueError(f"the snapshot failed its integrity check: {result[:200]}")


def take(cfg, to: Path | None = None, keep: int = 14) -> dict:
    if not cfg.store.exists():
        raise FileNotFoundError(str(cfg.store))
    folder = to or backups_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw = folder / f".{PREFIX}{stamp}.db.tmp"
    final = folder / f"{PREFIX}{stamp}{SUFFIX}"
    try:
        conn = sqlite3.connect(cfg.store)
        try:
            conn.execute("VACUUM INTO ?", (str(raw),))
        finally:
            conn.close()
        _check(raw)
        partial = final.with_suffix(".partial")
        with open(raw, "rb") as src, gzip.open(partial, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        os.chmod(partial, 0o600)
        partial.replace(final)
    finally:
        raw.unlink(missing_ok=True)
    removed = prune(folder, keep)
    return {"backup": str(final), "bytes": final.stat().st_size, "kept": keep, "removed": removed}


def snapshots(folder: Path) -> list[Path]:
    return sorted(folder.glob(f"{PREFIX}*{SUFFIX}"))


def prune(folder: Path, keep: int) -> list[str]:
    old = snapshots(folder)[:-keep] if keep > 0 else []
    for path in old:
        path.unlink()
    return [p.name for p in old]


def restore(cfg, file: Path) -> dict:
    """Replaces the store with a snapshot; the current store is kept beside it."""
    if not file.name.endswith(SUFFIX) or not file.is_file():
        raise ValueError(f"{file} is not a kata-garmin snapshot ({PREFIX}…{SUFFIX})")
    staged = cfg.store.with_suffix(".restore.tmp")
    with gzip.open(file, "rb") as src, open(staged, "wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    try:
        _check(staged)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    kept = None
    if cfg.store.exists():
        kept = cfg.store.with_name(cfg.store.name + ".before-restore-" +
                                   datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
        cfg.store.replace(kept)
    for extra in ("-wal", "-shm"):
        Path(str(cfg.store) + extra).unlink(missing_ok=True)
    os.chmod(staged, 0o600)
    staged.replace(cfg.store)
    return {"restored": str(file), "store": str(cfg.store), "previous_store_kept_as": str(kept) if kept else None}


# --- the nightly schedule (macOS) --------------------------------------------------


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _docker() -> str:
    for candidate in (shutil.which("docker"), "/usr/local/bin/docker",
                      "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if candidate and Path(candidate).exists():
            return candidate
    raise FileNotFoundError("docker (the nightly job runs the backup inside Docker)")


def schedule(cfg, at: str, keep: int) -> dict:
    if sys.platform != "darwin":
        raise ValueError("scheduling is macOS only here; elsewhere, run `garmin backup` from cron")
    hour, minute = (int(x) for x in at.split(":"))
    cli = Path(sys.argv[0]).resolve()
    store_dir, folder = cfg.store.parent.resolve(), backups_dir(cfg).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    docker = _docker()
    image = subprocess.run([docker, "image", "inspect", "--format", "{{index .RepoDigests 0}}", IMAGE],
                           capture_output=True, text=True)
    if image.returncode != 0:
        subprocess.run([docker, "pull", "-q", IMAGE], check=True, capture_output=True)
        image = subprocess.run([docker, "image", "inspect", "--format", "{{index .RepoDigests 0}}", IMAGE],
                               capture_output=True, text=True, check=True)
    pinned = image.stdout.strip() or IMAGE
    args = [docker, "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
            "-v", f"{store_dir}:/k", "-v", f"{cli}:/cli/garmin:ro", "-e", "HOME=/tmp",
            "-e", f"GARMIN_STORE=/k/{cfg.store.name}"]
    if folder.is_relative_to(store_dir):
        args += ["-e", f"GARMIN_BACKUPS_DIR=/k/{folder.relative_to(store_dir)}"]
    else:
        args += ["-v", f"{folder}:/b", "-e", "GARMIN_BACKUPS_DIR=/b"]
    args += [pinned, "python3", "/cli/garmin", "backup", "--keep", str(keep)]
    log = Path.home() / "Library" / "Logs" / "kata-garmin-backup.log"
    plist = {"Label": LABEL, "ProgramArguments": args,
             "StartCalendarInterval": {"Hour": hour, "Minute": minute},
             "StandardOutPath": str(log), "StandardErrorPath": str(log), "RunAtLoad": False}
    path = _plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    unschedule()
    with open(path, "wb") as f:
        plistlib.dump(plist, f)
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True, capture_output=True)
    return {"scheduled": f"{hour:02d}:{minute:02d} daily", "job": LABEL, "image": pinned, "log": str(log),
            "backups": str(folder), "keep": keep}


def unschedule() -> dict:
    path = _plist_path()
    if sys.platform == "darwin":
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return {"unscheduled": existed, "job": LABEL}
