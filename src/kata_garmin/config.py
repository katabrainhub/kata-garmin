"""Where this copy's store and API key are.

Settings come from, in order: environment variables, then one conf file
(GARMIN_CONF, else a `<executable>.conf` beside the executable, which the
installer writes, else the per-user ~/.config/kata-garmin/garmin.conf, which
`garmin setup` writes), then defaults under the data folder
(~/.local/share/kata-garmin). A value still reading `${...}` is unset: a
plugin client left its placeholder unexpanded. The
API key comes from an environment variable, the env file the settings name,
the OS keychain, or a private file (keys.py); it is never printed or passed
on a command line.
"""

import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

# Where the store lived by default before the data folder; still used when present.
LEGACY_STORE = Path.home() / ".kata-garmin" / "store.db"
DEFAULT_API_BASE = "https://personal.connectapi.garmin.com"
# Garmin's own client reads the first; GARMIN_TOKEN is accepted as well.
KEY_VARS = ("GARMIN_PERSONAL_API_KEY", "GARMIN_TOKEN")
DEFAULT_KEY_FILE = Path.home() / ".config" / "garmin" / "connect-personal-api-key"


@dataclass
class Config:
    store: Path
    env_file: Path | None
    timezone: str
    api_base: str
    daily_budget: int
    cooldown_minutes: int
    stale_minutes: int
    conf_file: Path | None
    renderer: str | None = None
    font_dir: str | None = None
    charts_dir: Path | None = None
    backups_dir: Path | None = None
    exports_dir: Path | None = None

    @property
    def token_cache(self) -> Path:
        return self.store.parent / ".token.json"


def read_kv_file(path: Path) -> dict:
    """KEY=VALUE lines; blank lines and # comments ignored; quotes stripped."""
    values = {}
    try:
        text = path.read_text()
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def env(name: str) -> str | None:
    """An environment variable, or None when unset, empty or a placeholder left as `${...}`."""
    value = os.environ.get(name)
    if not value or re.fullmatch(r"\$\{[^}]*\}", value.strip()):
        return None
    return value


def data_dir() -> Path:
    """Where the store, the FIT SDK and the renderer go when nothing else is set."""
    if env("GARMIN_DATA"):
        return Path(env("GARMIN_DATA")).expanduser()
    base = env("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "kata-garmin"


def user_conf() -> Path:
    base = env("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "kata-garmin" / "garmin.conf"


def conf_path() -> Path | None:
    if env("GARMIN_CONF"):
        return Path(env("GARMIN_CONF")).expanduser()
    exe = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
    if exe is not None and exe.with_name(exe.name + ".conf").is_file():
        return exe.with_name(exe.name + ".conf")
    return user_conf() if user_conf().is_file() else None


def default_renderer() -> str:
    bundled = data_dir() / "vl-convert"
    return str(bundled) if bundled.is_file() else (shutil.which("vl-convert") or "")


def load() -> Config:
    path = conf_path()
    conf = read_kv_file(path) if path else {}

    def setting(name, key, default):
        return env(name) or conf.get(key) or default

    env_file = setting("GARMIN_ENV_FILE", "env_file", "")
    fallback = LEGACY_STORE if LEGACY_STORE.exists() else data_dir() / "store.db"
    store = Path(setting("GARMIN_STORE", "store", str(fallback))).expanduser()
    charts_dir = setting("GARMIN_CHARTS_DIR", "charts_dir", "")
    backups_dir = setting("GARMIN_BACKUPS_DIR", "backups_dir", "")
    exports_dir = setting("GARMIN_EXPORTS_DIR", "exports_dir", "")
    return Config(
        store=store,
        env_file=Path(env_file).expanduser() if env_file else None,
        timezone=setting("GARMIN_TIMEZONE", "timezone", ""),
        api_base=setting("GARMIN_API_BASE", "api_base", DEFAULT_API_BASE).rstrip("/"),
        daily_budget=int(setting("GARMIN_DAILY_BUDGET", "daily_budget", "300")),
        cooldown_minutes=int(setting("GARMIN_COOLDOWN_MINUTES", "cooldown_minutes", "15")),
        stale_minutes=int(setting("GARMIN_STALE_MINUTES", "stale_minutes", "60")),
        conf_file=path,
        renderer=setting("GARMIN_RENDERER", "renderer", "") or default_renderer() or None,
        font_dir=setting("GARMIN_FONT_DIR", "font_dir", "") or None,
        charts_dir=Path(charts_dir).expanduser() if charts_dir else store.parent / "charts",
        backups_dir=Path(backups_dir).expanduser() if backups_dir else store.parent / "backups",
        exports_dir=Path(exports_dir).expanduser() if exports_dir else store.parent / "exports",
    )


def _resolve(cfg: Config) -> tuple[str | None, str | None]:
    """The key and where it came from, the first place that has one."""
    from . import keys
    for var in KEY_VARS:
        if env(var):
            return env(var).strip(), f"environment ({var})"
    if cfg.env_file:
        values = read_kv_file(cfg.env_file)
        for var in KEY_VARS:
            if values.get(var):
                return values[var].strip(), f"{cfg.env_file} ({var})"
    key = keys.keychain_get()
    if key:
        return key, keys.NAMES[keys.keychain()]
    try:
        key = DEFAULT_KEY_FILE.read_text().strip()
    except OSError:
        key = ""
    return (key, str(DEFAULT_KEY_FILE)) if key else (None, None)


def api_key(cfg: Config) -> str | None:
    return _resolve(cfg)[0]


def key_source(cfg: Config) -> str | None:
    """Where the key comes from, for status; never the key itself."""
    return _resolve(cfg)[1]


def now(cfg: Config) -> datetime:
    """The current time in the owner's timezone (the system's when unset)."""
    if cfg.timezone:
        try:
            from zoneinfo import ZoneInfo

            return datetime.now(ZoneInfo(cfg.timezone))
        except Exception:
            pass
    return datetime.now().astimezone()


def today(cfg: Config) -> date:
    return now(cfg).date()
