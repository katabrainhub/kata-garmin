#!/usr/bin/env bash
#
# Installs kata-garmin where a plugin install does not reach. Claude Code and
# OpenClaw install it as a plugin instead (see README.md).
#
#   ./install.sh cli FILE [--store PATH] [--env-file PATH] [--timezone TZ]
#                [--renderer PATH] [--charts-dir PATH] [--font-dir PATH]
#       The CLI alone at FILE (e.g. ~/.local/bin/garmin). Given settings go in
#       FILE.conf beside it, replacing an earlier one; without any, a FILE.conf
#       already there stays, else it reads the per-user conf `garmin setup`
#       writes.
#   ./install.sh desktop FILE [the same settings] [--name NAME]
#       The CLI at FILE, served to Claude Desktop (and Cowork through it) as
#       an MCP server named NAME (default garmin), entered in Desktop's
#       config beside any other server. Quit Claude Desktop first: it reads
#       the config when it starts.
#   ./install.sh desktop --remove [--name NAME]
#       Takes that entry out again (Desktop quit first too); the CLI stays.
#   ./install.sh skills DIR
#       The skills alone into DIR (e.g. ~/.agents/skills), for an agent
#       without plugin support; it also needs the MCP server (`garmin mcp`).
#
# --renderer is vl-convert (https://github.com/vega/vl-convert), which draws
# the charts; `garmin setup --renderer-download` installs it otherwise. A
# skill folder is replaced only when an earlier install made it (it holds a
# .kata-garmin marker), unless --force.
#
# Workout detail needs Garmin's FIT SDK. Its license allows using it but not
# redistributing it, so it is not in this repository: the installer downloads
# it from PyPI beside each CLI copy (<cli>.d/), at the version and hash pinned
# below, and by installing it you accept Garmin's FIT Protocol License.
# --no-fit-sdk skips it (workout detail is then unavailable).
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
die() { printf 'install: %s\n' "$*" >&2; exit 1; }
SKILLS=(garmin-data garmin-coach charts)
FIT_SDK_VERSION=21.223.0
FIT_SDK_SHA256=b954fe9fd535aeed13097e0a6e1a719caadd8d897fd4b175e4f84b45869f9c71

mode="${1:-}"
[[ -n "$mode" ]] || die "usage: see the header of $0"
shift
target="" store="" env_file="" timezone="" renderer="" charts_dir="" font_dir="" force=0 fit_sdk=1
name=garmin remove=0
while (( $# )); do
  case "$1" in
    --store) store="${2:?}"; shift 2 ;;
    --env-file) env_file="${2:?}"; shift 2 ;;
    --timezone) timezone="${2:?}"; shift 2 ;;
    --renderer) renderer="${2:?}"; shift 2 ;;
    --charts-dir) charts_dir="${2:?}"; shift 2 ;;
    --font-dir) font_dir="${2:?}"; shift 2 ;;
    --force) force=1; shift ;;
    --no-fit-sdk) fit_sdk=0; shift ;;
    --name) name="${2:?}"; shift 2 ;;
    --remove) remove=1; shift ;;
    -*) die "unknown option: $1" ;;
    *) [[ -z "$target" ]] || die "one FILE or DIR only: $1"; target="$1"; shift ;;
  esac
done
if (( remove )); then
  [[ "$mode" == desktop ]] || die "--remove is for desktop only"
elif [[ -z "$target" ]]; then
  die "usage: see the header of $0"
fi

write_conf() {  # write_conf <cli path>: the settings given replace its conf; none given, a conf there stays
  [[ -n "$store$env_file$timezone$renderer$charts_dir$font_dir" ]] || return 0
  {
    printf '# kata-garmin settings for this copy of the CLI. No secrets here.\n'
    [[ -z "$store" ]] || printf 'store=%s\n' "$store"
    [[ -z "$env_file" ]] || printf 'env_file=%s\n' "$env_file"
    [[ -z "$timezone" ]] || printf 'timezone=%s\n' "$timezone"
    [[ -z "$renderer" ]] || printf 'renderer=%s\n' "$renderer"
    [[ -z "$charts_dir" ]] || printf 'charts_dir=%s\n' "$charts_dir"
    [[ -z "$font_dir" ]] || printf 'font_dir=%s\n' "$font_dir"
  } > "$1.conf"
  chmod 0644 "$1.conf"
}

install_cli() {  # install_cli <file>
  mkdir -p "$(dirname "$1")"
  "$here/build.sh" "$1" >/dev/null
  write_conf "$1"
  (( ! fit_sdk )) || install_fit_sdk "$1"
}

install_fit_sdk() {  # install_fit_sdk <cli>: Garmin's FIT SDK into <cli>.d/, verified
  local dest="$1.d" tmp url got
  if [[ "$(cat "$dest/.fit-sdk-version" 2>/dev/null)" == "$FIT_SDK_VERSION" ]]; then return 0; fi
  tmp="$(mktemp -d)"
  url="$(curl -fsSL "https://pypi.org/pypi/garmin-fit-sdk/$FIT_SDK_VERSION/json" |
    python3 -c 'import json, sys; print(next(u["url"] for u in json.load(sys.stdin)["urls"] if u["packagetype"] == "bdist_wheel"))')" ||
    die "could not find garmin-fit-sdk $FIT_SDK_VERSION on PyPI"
  curl -fsSL -o "$tmp/sdk.whl" "$url" || die "could not download the FIT SDK"
  got="$( (command -v sha256sum >/dev/null && sha256sum "$tmp/sdk.whl" || shasum -a 256 "$tmp/sdk.whl") | cut -d' ' -f1)"
  [[ "$got" == "$FIT_SDK_SHA256" ]] || { rm -rf "$tmp"; die "the FIT SDK download does not match its pinned hash"; }
  python3 -m zipfile -e "$tmp/sdk.whl" "$tmp/unpacked"
  rm -rf "$dest" && mkdir -p "$dest"
  cp -R "$tmp/unpacked/garmin_fit_sdk" "$tmp/unpacked/"garmin_fit_sdk-*.dist-info "$dest/"
  printf '%s\n' "$FIT_SDK_VERSION" > "$dest/.fit-sdk-version"
  rm -rf "$tmp"
}

find_python() {  # an absolute python3, 3.11 or later: Claude Desktop starts servers without your PATH
  local p
  for p in "$(command -v python3 || true)" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    [[ -n "$p" && -x "$p" ]] || continue
    if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      printf '%s' "$p"
      return 0
    fi
  done
  return 1
}

desktop_entry() {  # desktop_entry <python> <cli>, or with --remove: the server's entry in Desktop's config
  local config="${CLAUDE_DESKTOP_CONFIG:-$HOME/Library/Application Support/Claude/claude_desktop_config.json}"
  # An entry that already reads this way needs no write, so Desktop may stay open.
  if (( ! remove )) && [[ -f "$config" ]] && "$1" -c 'import json, sys
c = json.load(open(sys.argv[1])).get("mcpServers", {}).get(sys.argv[2])
sys.exit(c != {"command": sys.argv[3], "args": [sys.argv[4], "mcp"]})' "$config" "$name" "$1" "$2" 2>/dev/null; then
    echo "$config"
    return 0
  fi
  if [[ -z "${CLAUDE_DESKTOP_CONFIG:-}" ]] && pgrep -x Claude >/dev/null 2>&1; then
    die "quit Claude Desktop first (it reads its config when it starts), then run this again"
  fi
  mkdir -p "$(dirname "$config")"
  KG_REMOVE="$remove" "$1" - "$config" "$name" "$1" "$2" <<'PY'
import json, os, sys, tempfile
path, name, python, cli = sys.argv[1:5]
config = {}
if os.path.exists(path) and os.path.getsize(path):
    try:
        with open(path) as f:
            config = json.load(f)
    except ValueError:
        sys.exit(f"install: {path} is not valid JSON; fix it first")
servers = config.setdefault("mcpServers", {})
if os.environ["KG_REMOVE"] == "1":
    servers.pop(name, None)
else:
    servers[name] = {"command": python, "args": [cli, "mcp"]}
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".claude_desktop_config.")
with os.fdopen(fd, "w") as f:
    json.dump(config, f, indent=2)
    f.write("\n")
os.chmod(tmp, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600)
os.replace(tmp, path)
PY
  echo "$config"
}

install_skill() {  # install_skill <name> <dir>
  local name="$1" dest="$2/$1"
  if [[ -e "$dest" && ! -f "$dest/.kata-garmin" ]] && (( ! force )); then
    die "$dest exists and was not installed by kata-garmin; move it away or use --force"
  fi
  rm -rf "$dest" && mkdir -p "$dest"
  cp -R "$here/skills/$name/." "$dest/"
  printf 'kata-garmin skill %s\n' "$name" > "$dest/.kata-garmin"
}

case "$mode" in
  skills)
    for s in "${SKILLS[@]}"; do install_skill "$s" "$target"; done
    echo "installed ${SKILLS[*]} in $target; the agent also needs the MCP server (garmin mcp)"
    ;;
  cli)
    install_cli "$target"
    "$target" --version >/dev/null || die "the installed CLI does not run"
    echo "installed the CLI at $target"
    ;;
  desktop)
    py="$(find_python)" || die "Claude Desktop needs Python 3.11 or later; install it (e.g. brew install python)"
    if (( remove )); then
      config="$(desktop_entry "$py" "")"
      echo "removed the $name server from $config; the CLI it ran stays where it is"
    else
      install_cli "$target"
      "$py" "$target" --version >/dev/null || die "the installed CLI does not run"
      config="$(desktop_entry "$py" "$target")"
      echo "installed the CLI at $target; Claude Desktop runs it as \"$name\" ($config)"
    fi
    ;;
  *) die "unknown mode: $mode" ;;
esac
