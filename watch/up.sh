#!/usr/bin/env bash
# Start every recorder, and the screening loop, that isn't already running.
#
#   watch/up.sh /path/to/data            start whatever is missing, leave the rest alone
#   watch/up.sh /path/to/data status     only say what is and isn't running
#   watch/up.sh /path/to/data restart classify nostr     stop these, then start them again
#   watch/up.sh /path/to/data stop [NAME...]             stop these, or everything if none are named
#
# Safe to run at any time, so it is also the "something died, bring it back" command. Works on
# macOS and Linux. Set WATCH_NO_SCREEN=1 to leave the screening loop out (recorders only).
#
# The screening loop needs QWEN_BASE_URL, QWEN_API_KEY and ANTHROPIC_API_KEY. Put them in
# DATA/.env (outside the repo, never committed) or export them first; without them the
# screening loop is skipped and the recorders still start. The tunnel to the screening
# model is started from DATA/tunnel.sh if that file exists (see tunnel.sh here).
set -u
export PATH="$HOME/.local/bin:$PATH"  # where uv lives when this is started from cron

DATA=$(cd "${1:?usage: up.sh DATA_DIR [status | restart NAME...]}" && pwd)
MODE=${2:-start}
cd "$(dirname "$0")/.."

# name | command, run from the repo root. The name is also the log file: DATA/<name>.log
JOBS="
wikimedia|uv run python watch/wikimedia_stream.py $DATA/wikimedia
wikilinks|uv run python watch/wikimedia_stream.py $DATA/wikilinks page-links-change
urlquery-live|uv run python watch/urlquery_watch.py live $DATA/urlquery
bluesky|uv run --with websockets python watch/feeds.py bluesky $DATA/bluesky
nostr|uv run --with websockets python watch/feeds.py nostr $DATA/nostr
moltbook|uv run python watch/feeds.py moltbook $DATA/moltbook
pypi|uv run python watch/feeds.py pypi $DATA/pypi
npm|uv run python watch/feeds.py npm $DATA/npm
crates|uv run python watch/feeds.py crates $DATA/crates
gems|uv run python watch/feeds.py gems $DATA/gems
urlscan|uv run python watch/feeds.py urlscan $DATA/urlscan
wikis|uv run python watch/feeds.py wikis $DATA/wikis
hf|uv run python watch/feeds.py hf $DATA/hf
mcp|uv run python watch/feeds.py mcp $DATA/mcp
x402|uv run python watch/feeds.py x402 $DATA/x402
manifold|uv run python watch/feeds.py manifold $DATA/manifold
github|uv run python watch/feeds.py github $DATA/github
hn|uv run python watch/feeds.py hn $DATA/hn
colony|uv run python watch/feeds.py colony $DATA/colony
delvetown|uv run --with websockets python watch/feeds.py delvetown $DATA/delvetown
erc8004|uv run python watch/feeds.py erc8004 $DATA/erc8004
boards|uv run python watch/feeds.py boards $DATA/boards
gists|uv run python watch/feeds.py gists $DATA/gists
ntfy|uv run python watch/feeds.py ntfy $DATA/ntfy
osmnotes|uv run python watch/feeds.py osmnotes $DATA/osmnotes
registries|uv run python watch/feeds.py registries $DATA/registries
lemmy|uv run python watch/feeds.py lemmy $DATA/lemmy
glp|uv run python watch/feeds.py glp $DATA/glp
village|uv run python watch/feeds.py village $DATA/village
frameworks|uv run python watch/feeds.py frameworks $DATA/frameworks
reports|uv run python watch/feeds.py reports $DATA/reports
classify|uv run python watch/classify.py $DATA
"

# What to look for in the process list: the script and its arguments, without the "uv run" wrapper.
# A trailing "$" keeps "classify.py DATA" from also matching "classify.py DATA --replay ...".
pattern() { printf '%s$' "$(printf '%s' "$1" | sed -E 's/^uv run (--with [^ ]+ )?python //; s/[.[\*^$]/\\&/g')"; }
running() { pgrep -f "$(pattern "$1")" >/dev/null; }

if [ -f "$DATA/.env" ]; then set -a; . "$DATA/.env"; set +a; fi

if [ "$MODE" = restart ] || [ "$MODE" = stop ]; then
  shift 2
  [ $# -gt 0 ] || [ "$MODE" = restart ] || set -- $(printf '%s\n' "$JOBS" | awk -F'|' 'NF {print $1}') tunnel
  for name in "$@"; do
    if [ "$name" = tunnel ]; then
      pkill -f "$DATA/tunnel.sh" && echo "stopped  tunnel"
      continue
    fi
    cmd=$(printf '%s\n' "$JOBS" | awk -F'|' -v n="$name" '$1 == n {print $2}')
    [ -n "$cmd" ] || { echo "no job called $name" >&2; continue; }
    pkill -f "$(pattern "$cmd")" && echo "stopped  $name"
  done
  [ "$MODE" = stop ] && exit 0
  sleep 2
fi

# macOS: caffeinate keeps an idle laptop awake while a job runs. Linux: setsid lets a job outlive
# the cron run or ssh session that started it. nice keeps the jobs out of the way.
KEEP=""; command -v caffeinate >/dev/null 2>&1 && KEEP="caffeinate -i"
DETACH=""; command -v setsid >/dev/null 2>&1 && DETACH="setsid"

# A folder with standby.env in it is a copy of another machine's data (see standby.sh). Starting
# recorders in it would record everything twice and mix the two machines' files.
if [ "$MODE" != status ] && [ -f "$DATA/standby.env" ]; then
  echo "$DATA mirrors another machine's data; not starting recorders here (see watch/standby.sh)" >&2
  exit 2
fi

missing=0
while IFS='|' read -r name cmd; do
  [ -n "$name" ] || continue
  if running "$cmd"; then
    [ "$MODE" = status ] && echo "running  $name"
    continue
  fi
  if [ "$MODE" = status ]; then
    echo "DOWN     $name"; missing=$((missing + 1)); continue
  fi
  if [ "$name" = classify ] && [ -n "${WATCH_NO_SCREEN:-}" ]; then
    [ "$MODE" = status ] || echo "skipped  classify (WATCH_NO_SCREEN is set)"; continue
  fi
  if [ "$name" = classify ] && [ -z "${QWEN_API_KEY:-}${ANTHROPIC_API_KEY:-}" ]; then
    echo "skipped  classify (no QWEN_API_KEY / ANTHROPIC_API_KEY; put them in $DATA/.env)"; continue
  fi
  # shellcheck disable=SC2086
  nohup $DETACH $KEEP nice -n 5 $cmd >> "$DATA/$name.log" 2>&1 < /dev/null &
  echo "started  $name"
done <<EOF
$JOBS
EOF

if [ -x "$DATA/tunnel.sh" ]; then
  if pgrep -f "$DATA/tunnel.sh" >/dev/null; then
    [ "$MODE" = status ] && echo "running  tunnel"
  elif [ "$MODE" = status ]; then
    echo "DOWN     tunnel"; missing=$((missing + 1))
  else
    # shellcheck disable=SC2086
    nohup $DETACH $KEEP "$DATA/tunnel.sh" >> "$DATA/tunnel.log" 2>&1 < /dev/null &
    echo "started  tunnel"
  fi
fi
exit $((missing > 0))
