#!/usr/bin/env bash
#
# Releases kata-garmin:
#
#   ./release.sh VERSION [--dry-run] [--no-rollout] [--trailer TEXT]
#
# 1. Checks: on main, nothing uncommitted, level with origin, VERSION (X.Y.Z)
#    newer than the package's.
# 2. Sets VERSION in the package, both plugin manifests (and a README install
#    line that pins one), and runs the tests. With a denylist (one extended regex
#    per line), refuses a match in the files changed since the last release,
#    naming the file and line but not the text.
# 3. Commits "Release VERSION" (--trailer adds a last paragraph) on a branch
#    release/vVERSION, opens a pull request, waits for the required checks,
#    and merges it: main takes only what passed CI, from everyone.
# 4. Tags the merge vVERSION, the commits since the last tag as its message,
#    and pushes the tag: the release workflow tests again, builds the Claude
#    Desktop extension and publishes it with the GitHub release. Waits too.
# 5. Runs the local rollout hook, if there is one, with VERSION: what this
#    machine updates (plugins, CLI copies, an agent) is its own business.
#
# --dry-run stops before the commit and puts the files back.
#
# Settings, from the environment or else ~/.config/kata-garmin/release.env
# (KEY=VALUE lines): KATA_GARMIN_DENYLIST (a file), KATA_GARMIN_ROLLOUT (an
# executable; default ~/.config/kata-garmin/rollout). Needs git, gh, python3.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cd "$here"
die() { printf 'release: %s\n' "$*" >&2; exit 1; }
say() { printf '\n== %s\n' "$*"; }

version="" dry=0 rollout=1 trailer=""
while (( $# )); do
  case "$1" in
    --dry-run) dry=1; shift ;;
    --no-rollout) rollout=0; shift ;;
    --trailer) trailer="${2:?}"; shift 2 ;;
    -*) die "unknown option: $1" ;;
    *) [[ -z "$version" ]] || die "one VERSION only"; version="$1"; shift ;;
  esac
done
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "usage: ./release.sh X.Y.Z [--dry-run] [--no-rollout] [--trailer TEXT]"

conf="${XDG_CONFIG_HOME:-$HOME/.config}/kata-garmin"
if [[ -f "$conf/release.env" ]]; then
  while IFS='=' read -r key value; do
    [[ "$key" =~ ^KATA_GARMIN_(DENYLIST|ROLLOUT)$ ]] || continue
    [[ -n "${!key:-}" ]] || export "$key=${value/#\~/$HOME}"
  done < <(grep -Ev '^[[:space:]]*(#|$)' "$conf/release.env")
fi
denylist="${KATA_GARMIN_DENYLIST:-}"
hook="${KATA_GARMIN_ROLLOUT:-$conf/rollout}"

say "checks"
[[ "$(git rev-parse --abbrev-ref HEAD)" == main ]] || die "not on main"
[[ -z "$(git status --porcelain)" ]] || die "uncommitted changes; commit them first"
git fetch -q origin main --tags
[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] || die "main is not level with origin/main"
current="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/kata_garmin/__init__.py)"
python3 -c 'import sys; a, b = (tuple(map(int, v.split("."))) for v in sys.argv[1:]); sys.exit(a <= b)' \
  "$version" "$current" || die "$version is not newer than $current"
git rev-parse -q --verify "refs/tags/v$version" >/dev/null && die "v$version is already tagged"
last="$(git describe --tags --abbrev=0 2>/dev/null || true)"
echo "$current -> $version (changes since ${last:-the first commit})"

say "version"
python3 - "$current" "$version" <<'EOF'
import json, sys
old, new = sys.argv[1:]
def swap(path, a, b):
    text = open(path).read()
    if a not in text:
        sys.exit(f"release: {path} lacks {a!r}")
    open(path, "w").write(text.replace(a, b))
swap("src/kata_garmin/__init__.py", f'__version__ = "{old}"', f'__version__ = "{new}"')
if f"kata-garmin@v{old}" in open("README.md").read():  # a version pinned in an install line, if any
    swap("README.md", f"kata-garmin@v{old}", f"kata-garmin@v{new}")
for path in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
    data = json.load(open(path))
    data["version"] = new
    open(path, "w").write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
EOF
restore() { git checkout -q -- src/kata_garmin/__init__.py README.md .claude-plugin/plugin.json .codex-plugin/plugin.json; }

say "tests"
out="$(python3 -m unittest discover -s tests 2>&1)" || { printf '%s\n' "$out" | tail -25; restore; die "tests fail"; }
printf '%s\n' "$out" | tail -1

if [[ -n "$denylist" ]]; then
  say "denylist"
  [[ -f "$denylist" ]] || { restore; die "no denylist at $denylist"; }
  hits=0
  changed="$( { git diff --name-only ${last:+"$last"} HEAD; git diff --name-only; } | sort -u)"
  while IFS= read -r pattern; do
    while IFS= read -r file; do
      [[ -f "$file" ]] || continue
      lines="$(grep -n -i -E -e "$pattern" "$file" 2>/dev/null | cut -d: -f1 | tr '\n' ' ' || true)"
      [[ -z "$lines" ]] || { echo "  $file, line(s) $lines"; hits=$((hits + 1)); }
    done <<<"$changed"
  done < <(grep -Ev '^[[:space:]]*(#|$)' "$denylist")
  (( hits == 0 )) || { restore; die "denylisted text in the changes above"; }
  echo "clean"
fi

if (( dry )); then
  restore
  say "dry run: all checks pass; nothing committed"
  exit 0
fi

say "pull request"
notes="$(git log --no-merges --format='- %s' ${last:+"$last.."}HEAD)"
branch="release/v$version"
git switch -q -c "$branch"
git commit -q -am "Release $version" ${trailer:+-m "$trailer"}
git push -q -u origin "$branch"
gh pr create --base main --head "$branch" --title "Release $version" \
  --body "$(printf 'kata-garmin %s\n\n%s\n' "$version" "${notes:-- maintenance}")"
for _ in $(seq 1 30); do  # the checks take a moment to register
  [[ "$(gh pr view "$branch" --json statusCheckRollup --jq '.statusCheckRollup | length')" != 0 ]] && break
  sleep 5
done
gh pr checks "$branch" --required --watch --fail-fast --interval 20 >/dev/null || die "checks failed: gh pr checks $branch"
gh pr merge "$branch" --merge --delete-branch >/dev/null || die "could not merge: gh pr view $branch"
git switch -q main
git pull -q --ff-only origin main
git branch -q -D "$branch" 2>/dev/null || true
echo "merged into main"

say "tag and publish"
git tag -a "v$version" -m "kata-garmin $version" -m "${notes:-- maintenance}"
git push -q origin "refs/tags/v$version"
run=""
for _ in $(seq 1 30); do
  run="$(gh run list --workflow release.yml --branch "v$version" --json databaseId --jq '.[0].databaseId // empty')"
  [[ -n "$run" ]] && break
  sleep 5
done
[[ -n "$run" ]] || die "the release workflow did not start for v$version"
gh run watch "$run" --exit-status --interval 20 >/dev/null || die "the release workflow failed: gh run view $run"
gh release view "v$version" --json url,assets --jq '"published: " + .url, (.assets[] | "  " + .name)'

if (( rollout )) && [[ -x "$hook" ]]; then
  say "rollout ($hook)"
  "$hook" "$version"
fi
