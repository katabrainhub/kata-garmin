#!/usr/bin/env python3
"""Runs kata-garmin from this folder (a checkout, or an installed plugin)
without installing it: `python3 bin/kata-garmin.py mcp`, `... setup`, ...

The plugin's MCP server starts this way: OpenClaw drops PYTHONPATH from a
plugin server's environment, so the package's folder is found from here.

kata-garmin needs Python 3.11 or later, and an app's `python3` may be older
(macOS's own is 3.9), so an older Python hands over to a newer one it finds:
on the PATH, or where Homebrew, python.org and uv install it. This file
itself stays readable by old versions.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

NEEDS = (3, 11)
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin"),
          "/Library/Frameworks/Python.framework/Versions/Current/bin")


def newer_python():
    names = ["python3.%d" % minor for minor in range(20, NEEDS[1] - 1, -1)] + ["python3"]
    seen = set()
    for name in names:
        for path in [shutil.which(name)] + [os.path.join(d, name) for d in PLACES]:
            if not path or path in seen or not os.access(path, os.X_OK):
                continue
            seen.add(path)
            try:
                check = subprocess.run([path, "-c", "import sys; print(sys.version_info >= %r)" % (NEEDS,)],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
            except (OSError, subprocess.SubprocessError):
                continue
            if check.stdout.strip() == b"True":
                return path
    return None


if sys.version_info < NEEDS:
    better = None if os.environ.get("KATA_GARMIN_HANDOVER") else newer_python()
    if better is None:
        sys.exit("kata-garmin needs Python %d.%d or later; %s is %s and no newer one was found "
                 "(install one, e.g. `brew install python`)" % (NEEDS + (sys.executable, sys.version.split()[0])))
    os.environ["KATA_GARMIN_HANDOVER"] = "1"
    os.execv(better, [better, os.path.abspath(__file__)] + sys.argv[1:])

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from kata_garmin.cli import main  # noqa: E402

sys.exit(main())
