#!/usr/bin/env bash
# The safeguard against the recording machine failing. Run this every 10 minutes on a second
# machine (launchd or cron):
#
#   watch/standby.sh /path/to/mirror
#
# Each run it reads the recording machine's status.json over ssh.
#   Healthy:  copies its new data into the mirror folder (never replacing a file that is newer here), so losing that machine loses at most
#             the minutes since the last run. If this machine was standing in, it stops.
#   Not healthy (unreachable, status not updated for 20 minutes, or more than 3 feeds or jobs
#             down) for FAIL_AFTER runs in a row: starts the recorders here, from the positions
#             in the mirror, writing to a separate folder (MIRROR-failover) until the other
#             machine is back. Screening is not started here; those hours can be screened later
#             with classify.py --replay.
#
# The connection lives in MIRROR/standby.env, outside the repo and never committed:
#   BOX="user@host"   BOX_DATA=/path/to/data   [FAILOVER=/path]   [FAIL_AFTER=2]
set -u
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:$PATH"
DATA=$(cd "${1:?usage: standby.sh MIRROR_DIR}" && pwd)
cd "$(dirname "$0")/.." || exit 1
# shellcheck disable=SC1091
. "$DATA/standby.env"
FAILOVER=${FAILOVER:-$DATA-failover}
FAIL_AFTER=${FAIL_AFTER:-2}
SSH="ssh -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
log() { echo "$(date -u '+%Y-%m-%d %H:%M') $*" >> "$DATA/standby.log"; }
notify() { command -v osascript > /dev/null 2>&1 && osascript -e "display notification \"$1\" with title \"Swarm Watch\"" > /dev/null 2>&1; }

lock="$DATA/.standby.lock"  # one run at a time; a lock left by a killed run is cleared after two hours
if ! mkdir "$lock" 2> /dev/null; then
  [ -n "$(find "$lock" -maxdepth 0 -mmin +120 2> /dev/null)" ] && rmdir "$lock"
  exit 0
fi
trap 'rmdir "$lock"' EXIT

# shellcheck disable=SC2086
status=$($SSH $BOX "cat $BOX_DATA/status.json" 2> /dev/null)
problem=$(printf '%s' "$status" | python3 -c '
import json, sys
from datetime import datetime, timezone
try:
    s = json.load(sys.stdin)
except ValueError:
    print("unreachable or no status"); sys.exit()
age = (datetime.now(timezone.utc) - datetime.fromisoformat(s["generated"].replace("Z", "+00:00"))).total_seconds() / 60
stale = [n for n, f in s["feeds"].items() if not f["ok"]]
if age > 20: print(f"status is {age:.0f} minutes old")
elif len(stale) > 3: print("feeds not writing: " + ", ".join(stale))
elif len(s["jobs_down"]) > 3: print("jobs down: " + ", ".join(s["jobs_down"]))
')
fails_file="$DATA/.standby-fails"
active="$FAILOVER/.active"

if [ -z "$problem" ]; then
  [ -s "$fails_file" ] && log "recording machine is healthy again"
  : > "$fails_file"
  if [ -e "$active" ]; then
    WATCH_NO_SCREEN=1 watch/up.sh "$FAILOVER" stop > /dev/null
    rm -f "$active"
    log "stood down: recorders here stopped, data from the outage is in $FAILOVER"
    notify "The recording machine is back. This machine has stopped standing in."
  fi
  # shellcheck disable=SC2086
  rsync -au --timeout=300 --exclude '.*' --exclude '*.tmp' -e "$SSH" "$BOX:$BOX_DATA/" "$DATA/" 2>> "$DATA/standby.log" || log "mirror copy failed"
  exit 0
fi

echo x >> "$fails_file"
fails=$(wc -l < "$fails_file" | tr -d ' ')
log "check $fails failed: $problem"
[ "$fails" -ge "$FAIL_AFTER" ] || exit 0

if [ ! -e "$active" ]; then
  mkdir -p "$FAILOVER"
  for st in "$DATA"/*/state.json; do  # carry on from the last mirrored position of each feed
    feed=$(basename "$(dirname "$st")")
    mkdir -p "$FAILOVER/$feed"
    [ "$st" -nt "$FAILOVER/$feed/state.json" ] && cp -p "$st" "$FAILOVER/$feed/state.json"
  done
  touch "$active"
  log "standing in: starting recorders here, writing to $FAILOVER ($problem)"
  notify "The recording machine is not healthy ($problem). This machine is recording instead."
fi
WATCH_NO_SCREEN=1 watch/up.sh "$FAILOVER" | awk '$1 == "started" {printf "%s ", $2} END {print ""}' | sed 's/ $//' | while read -r started; do
  [ -n "$started" ] && log "started here: $started"
done
