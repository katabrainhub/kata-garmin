#!/usr/bin/env bash
#
# Builds the Claude Desktop extension: one .mcpb file that installs with a
# double-click. It runs on Desktop's uv runtime, which provides Python 3.11+
# itself, so the machine needs no Python of its own.
#
#   ./build-mcpb.sh [output]     # default: dist/kata-garmin-<version>.mcpb
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
version="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/src/kata_garmin/__init__.py")"
out="${1:-$here/dist/kata-garmin-$version.mcpb}"
staging="$(mktemp -d)"
trap 'rm -rf "$staging"' EXIT
mkdir -p "$staging/src" "$staging/bin"
cp -R "$here/src/kata_garmin" "$staging/src/"
cp "$here/bin/kata-garmin.py" "$staging/bin/"
cp "$here/LICENSE" "$staging/"
cp "$here/assets/icon.png" "$staging/icon.png"
# The coach's guidance, for the MCP server's prompts, and which commit this is.
cp "$here/skills/garmin-coach/SKILL.md" "$staging/src/kata_garmin/coach.md"
commit="$(git -C "$here" rev-parse --short HEAD 2>/dev/null || echo unknown)"
[[ -z "$(git -C "$here" status --porcelain -- src skills bin 2>/dev/null)" ]] || commit="$commit+changes"
printf 'COMMIT = "%s"\nBUILT = "%s"\n' "$commit" "$(date -u +%Y-%m-%d)" > "$staging/src/kata_garmin/_build.py"
find "$staging" -name '__pycache__' -prune -exec rm -rf {} +
PYTHONPATH="$here/src" python3 - "$staging" "$version" <<'EOF'
import json
import sys
from pathlib import Path

from kata_garmin import mcp

staging, version = Path(sys.argv[1]), sys.argv[2]
manifest = {
    "manifest_version": "0.4",
    "name": "kata-garmin",
    "display_name": "Garmin (kata-garmin)",
    "version": version,
    "description": "Your Garmin training and health history in a local store: workouts, sleep, HRV, Body "
                   "Battery, stress, training load and intensity, trends and charts.",
    "long_description": "Answers from a store of your Garmin data on this computer. Load your Garmin export "
                        "once (ask Claude to import it); a Garmin Personal API key keeps the store current. "
                        "Shares its store and settings with kata-garmin's other installs on this computer "
                        "(`~/.config/kata-garmin`). Nothing leaves the computer except calls to Garmin.",
    "author": {"name": "kata-garmin contributors"},
    "icon": "icon.png",
    "repository": {"type": "git", "url": "https://github.com/katabrainhub/kata-garmin.git"},
    "homepage": "https://github.com/katabrainhub/kata-garmin",
    "documentation": "https://github.com/katabrainhub/kata-garmin#readme",
    "support": "https://github.com/katabrainhub/kata-garmin/issues",
    "license": "MIT",
    "keywords": ["garmin", "training", "health", "sleep", "hrv", "endurance", "charts"],
    "privacy_policies": ["https://www.garmin.com/en-US/privacy/connect/policy/"],
    "server": {
        "type": "uv",
        "entry_point": "bin/kata-garmin.py",
        "mcp_config": {
            "command": "uv",
            "args": ["run", "--directory", "${__dirname}", "bin/kata-garmin.py", "mcp"],
            "env": {"GARMIN_TOKEN": "${user_config.api_key}"},
        },
    },
    "tools": [{"name": name, "description": spec[0]} for name, spec in mcp.TOOLS.items()],
    "prompts_generated": True,
    "user_config": {
        "api_key": {
            "type": "string",
            "title": "Garmin Personal API key",
            "description": "From Garmin Connect, Settings, Personal API Token. Optional: without a key, answers "
                           "stop at your export's last day; `garmin auth set` in a terminal stores one too.",
            "sensitive": True,
            "required": False,
        },
    },
    "compatibility": {"platforms": ["darwin"], "runtimes": {"python": ">=3.11"}},
}
(staging / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
# uv's project file: no dependencies, and no build system, so nothing is installed but Python.
(staging / "pyproject.toml").write_text(
    f'[project]\nname = "kata-garmin"\nversion = "{version}"\nrequires-python = ">=3.11"\ndependencies = []\n')
EOF
mkdir -p "$(dirname "$out")"
out="$(cd "$(dirname "$out")" && pwd)/$(basename "$out")"  # the zip runs from the staging folder
rm -f "$out"
(cd "$staging" && COPYFILE_DISABLE=1 zip -qrX "$out" manifest.json pyproject.toml LICENSE icon.png bin src)
echo "$out"
