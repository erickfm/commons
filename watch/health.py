"""Say whether the watch is healthy: is every feed still writing, and is screening still finishing rounds?

    uv run python watch/health.py /path/to/data

A recorder can be running and still record nothing (urlquery.net changed its site in October and the
watcher polled a dead address for a month). So this looks at the data, not the processes: when each
feed last wrote anything, and when the screening loop last finished a round. Exit code 1 if anything
is stale. The screening loop runs the same check every round and writes warnings to its log.
"""

import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Feed folder -> minutes it may go without writing before that is worth a look. Roughly three times
# the feed's own polling interval, more for feeds that are quiet by nature.
MAX_QUIET = {
    "bluesky": 10, "wikimedia": 10, "wikilinks": 20, "nostr": 45, "npm": 20, "pypi": 20, "moltbook": 30, "hf": 30,
    "manifold": 30, "hn": 40, "crates": 30, "gems": 30, "wikis": 45, "urlscan": 130, "mcp": 100, "x402": 200,
    "github": 200, "urlquery": 360, "colony": 20, "delvetown": 10, "erc8004": 35, "boards": 45, "gists": 20, "ntfy": 45, "osmnotes": 100, "registries": 45, "lemmy": 20, "glp": 40, "village": 70, "frameworks": 130, "reports": 400,
}


def quiet_minutes(dir_: Path) -> float | None:
    """Minutes since anything in the folder was written, or None if the folder is missing or empty."""
    times = [p.stat().st_mtime for p in dir_.iterdir()] if dir_.is_dir() else []
    return (time.time() - max(times)) / 60 if times else None


def check(data: Path) -> list[tuple[str, str, bool]]:
    """(name, what was seen, ok) for every feed and for the screening loop."""
    rows = []
    for feed, limit in MAX_QUIET.items():
        q = quiet_minutes(data / feed)
        rows.append((feed, "no data" if q is None else f"last wrote {q:.0f} min ago (limit {limit})", q is not None and q <= limit))
    log = data / "classify.log"
    tail = log.read_text(errors="replace").splitlines()[-200:] if log.exists() else []
    done = [m for line in tail if (m := re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d) round done", line))]
    failed = sum("round failed" in line for line in tail)
    if done:
        last = datetime.strptime(done[-1].group(1), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - last).total_seconds() / 60
        rows.append(("screening", f"last round finished {age:.0f} min ago; {failed} of the last {len(done) + failed} rounds failed", age <= 45 and failed <= len(done) / 4))
    else:
        rows.append(("screening", "no finished round in the log", False))
    return rows


if __name__ == "__main__":
    rows = check(Path(sys.argv[1]))
    for name, seen, ok in rows:
        print(f"{'ok   ' if ok else 'STALE'}  {name:10s} {seen}")
    sys.exit(0 if all(ok for *_, ok in rows) else 1)
