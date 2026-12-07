#!/usr/bin/env bash
# Keep the watch running without anyone looking. Run it from cron on the machine that records:
#
#   */5 * * * * /path/to/repo/watch/watchdog.sh /path/to/data
#
# Each run it (1) starts any recorder, or the screening loop, that isn't running, which also
# brings everything back after a reboot; (2) restarts a job that is running but has stopped
# recording (a hung connection), at most once an hour per job; (3) writes DATA/status.json,
# the summary the dashboard is refreshed from. What it did goes to DATA/watchdog.log.
set -u
export PATH="$HOME/.local/bin:$PATH"
DATA=$(cd "${1:?usage: watchdog.sh DATA_DIR}" && pwd)
cd "$(dirname "$0")/.." || exit 1
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
log() { echo "$(date -u '+%Y-%m-%d %H:%M') $*" >> "$DATA/watchdog.log"; }

# One run at a time (a slow run must not overlap the next).
if command -v flock >/dev/null 2>&1; then exec 9> "$DATA/.watchdog.lock"; flock -n 9 || exit 0; fi

started=$(watch/up.sh "$DATA" | awk '$1 == "started" {printf "%s ", $2}')
[ -n "$started" ] && log "started ${started% }"

if [ -z "$started" ]; then  # give jobs that were only just started a round to write something
  $PY watch/health.py "$DATA" | awk '$1 == "STALE" {print $2}' | while read -r feed; do
    job=$feed
    [ "$feed" = urlquery ] && job=urlquery-live
    [ "$feed" = screening ] && job=classify
    mark="$DATA/.restarted-$job"
    if [ -z "$(find "$mark" -mmin -60 2>/dev/null)" ]; then
      touch "$mark"
      watch/up.sh "$DATA" restart "$job" > /dev/null
      log "restarted $job (running but not recording)"
    fi
  done
fi

$PY watch/status.py "$DATA" > "$DATA/status.json.tmp" 2>> "$DATA/watchdog.log" && mv "$DATA/status.json.tmp" "$DATA/status.json"

# Optional: publish the status to a small git repo, so a dashboard can read it without a second machine
# passing it along. DATA/status-repo is a clone with push access; one commit is kept and overwritten.
if [ -d "$DATA/status-repo/.git" ] && cp "$DATA/status.json" "$DATA/status-repo/status.json"; then
  (cd "$DATA/status-repo" && git add status.json && { git diff --cached --quiet || { git commit -q --amend -m "status $(date -u +%FT%TZ)" && git push -q -f origin HEAD; }; }) >> "$DATA/watchdog.log" 2>&1
fi
