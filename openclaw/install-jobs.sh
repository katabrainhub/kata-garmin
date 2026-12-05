#!/usr/bin/env bash
#
# Adds the scheduled reviews to an OpenClaw gateway.
#
#   openclaw/install-jobs.sh --to CHAT_ID [--channel telegram] [--tz Area/City]
#       [--openclaw "openclaw"] [--only daily|weekly|monthly]
#
# The reviews call the garmin tools, which the kata-garmin plugin provides.
# --openclaw is how to run OpenClaw's CLI here, e.g. "openclaw" or a wrapper
# such as "./kb openclaw". Each job has a declaration key, so a second run
# updates it instead of adding a copy.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
die() { printf 'install-jobs: %s\n' "$*" >&2; exit 1; }

to="" channel="telegram" tz="" openclaw="openclaw" only=""
while (( $# )); do
  case "$1" in
    --to) to="${2:?}"; shift 2 ;;
    --channel) channel="${2:?}"; shift 2 ;;
    --tz) tz="${2:?}"; shift 2 ;;
    --openclaw) openclaw="${2:?}"; shift 2 ;;
    --only) only="${2:?}"; shift 2 ;;
    *) die "unknown option: $1" ;;
  esac
done
[[ -n "$to" ]] || die "--to is required (the chat to deliver to)"
read -r -a oc <<<"$openclaw"

# id | name | declaration key | cron (in --tz) | prompt template
jobs=(
  "daily|Garmin daily check|kata-garmin-daily|30 7 * * *|daily-check.md"
  "weekly|Garmin weekly review|kata-garmin-weekly|0 19 * * 0|weekly-review.md"
  "monthly|Garmin monthly review|kata-garmin-monthly|0 8 1 * *|monthly-review.md"
)
for job in "${jobs[@]}"; do
  IFS='|' read -r id name key cron template <<<"$job"
  [[ -z "$only" || "$only" == "$id" ]] || continue
  message="$(cat "$here/jobs/$template")"
  args=(cron add --name "$name" --declaration-key "$key" --cron "$cron" --session isolated
        --message "$message" --timeout-seconds 900 --announce --channel "$channel" --to "$to")
  [[ -z "$tz" ]] || args+=(--tz "$tz")
  "${oc[@]}" "${args[@]}" >/dev/null
  echo "added: $name ($cron${tz:+ $tz})"
done
