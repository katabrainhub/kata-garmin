"""Where the Garmin Personal API key is kept, and how it is stored.

`config.api_key` reads it, in order: an environment variable, the env file
the settings name, the OS keychain (the macOS Keychain, or the Secret Service
on Linux), then a private file. `garmin auth set` stores a key in the
keychain where there is one, else in that file.

The key is never printed and never put on a command line: `security -i` and
secret-tool read it from stdin. `security -i` reports success even when the
command inside it fails, so every store is checked by reading it back.
GARMIN_KEYCHAIN=off leaves the keychain alone (the tests set it).
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SERVICE, ACCOUNT = "kata-garmin", "personal-api-key"
LABEL = "kata-garmin Garmin Personal API key"
# Characters that need no quoting inside `security -i`.
KEY_CHARS = re.compile(r"^[A-Za-z0-9._~+/=:-]+$")
NAMES = {"macos": "macOS Keychain", "secret-service": "Secret Service keyring"}


def keychain() -> str | None:
    """The keychain this machine offers: 'macos', 'secret-service', or None."""
    if os.environ.get("GARMIN_KEYCHAIN", "").lower() in ("off", "0", "no"):
        return None
    if sys.platform == "darwin" and shutil.which("security"):
        return "macos"
    if shutil.which("secret-tool") and os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return "secret-service"
    return None


def _run(args: list[str], stdin: str | None = None):
    try:
        return subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None


def keychain_get() -> str | None:
    kind = keychain()
    if kind == "macos":
        run = _run(["security", "find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"])
    elif kind == "secret-service":
        run = _run(["secret-tool", "lookup", "service", SERVICE, "account", ACCOUNT])
    else:
        return None
    if run is None or run.returncode != 0:
        return None
    return run.stdout.strip() or None


def store(key: str, key_file: Path) -> str:
    """Stores the key in the keychain, or else in key_file (0600); returns where."""
    key = key.strip()
    if not KEY_CHARS.match(key):
        raise ValueError("that does not look like a Personal API key: it has spaces or unexpected characters")
    kind = keychain()
    if kind == "macos":
        _run(["security", "-i"], f'add-generic-password -U -s "{SERVICE}" -a "{ACCOUNT}" -l "{LABEL}" -w "{key}"\n')
    elif kind == "secret-service":
        _run(["secret-tool", "store", f"--label={LABEL}", "service", SERVICE, "account", ACCOUNT], key)
    if kind:
        if keychain_get() != key:
            raise ValueError(f"could not store the key in the {NAMES[kind]}; unlock it and try again")
        return NAMES[kind]
    key_file.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(key_file.parent, 0o700)
    tmp = key_file.with_name(f".{key_file.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key + "\n")
    tmp.replace(key_file)
    return str(key_file)


def remove(key_file: Path) -> list[str]:
    """Removes the key from the keychain and from key_file; returns where it was."""
    removed = []
    kind = keychain()
    if kind == "macos":
        run = _run(["security", "delete-generic-password", "-s", SERVICE, "-a", ACCOUNT])
    elif kind == "secret-service":
        run = _run(["secret-tool", "clear", "service", SERVICE, "account", ACCOUNT])
    else:
        run = None
    if run is not None and run.returncode == 0:
        removed.append(NAMES[kind])
    if key_file.exists():
        key_file.unlink()
        removed.append(str(key_file))
    return removed
