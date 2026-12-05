#!/usr/bin/env bash
#
# Builds the CLI into one executable file: a Python zip application with the
# package inside. It needs only Python 3.11+ to run.
#
#   ./build.sh [output]     # default: dist/garmin
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/dist/garmin}"
staging="$(mktemp -d)"
trap 'rm -rf "$staging"' EXIT
cp -R "$here/src/kata_garmin" "$staging/"
# The coach's guidance, for the MCP server's prompts.
cp "$here/skills/garmin-coach/SKILL.md" "$staging/kata_garmin/coach.md"
# Which commit this copy was built from, for --version and status.
commit="$(git -C "$here" rev-parse --short HEAD 2>/dev/null || echo unknown)"
[[ -z "$(git -C "$here" status --porcelain -- src skills 2>/dev/null)" ]] || commit="$commit+changes"
printf 'COMMIT = "%s"\nBUILT = "%s"\n' "$commit" "$(date -u +%Y-%m-%d)" > "$staging/kata_garmin/_build.py"
find "$staging" -name '__pycache__' -prune -exec rm -rf {} +
mkdir -p "$(dirname "$out")"
python3 -m zipapp "$staging" -m "kata_garmin.cli:main" -p "/usr/bin/env python3" -o "$out"
chmod 0755 "$out"
echo "$out"
