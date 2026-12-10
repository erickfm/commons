"""Print one JSON summary of the watch: is each feed writing, how much is stored, what screening found lately.

    uv run python watch/status.py /path/to/data > /path/to/data/status.json

The watchdog writes this every few minutes; the dashboard is refreshed from it. Record counts are
kept in DATA/counts.json so each hourly file is only counted once, after its hour is over. If the
data folder doesn't hold the whole history (the recorders moved machines), put what was stored
before in counts.json as {"base": {"bluesky": 123, ...}, "from": "20261202-19"}: files named for
that hour or later are counted on top of the base.
"""

import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import health  # noqa: E402
from detect import read_lines  # noqa: E402


def count_feed(dir_: Path, known: dict, start: str) -> int:
    """Records in the folder's hourly (or, for urlquery, daily) files from `start` on. Finished files are counted once."""
    now_hour, total = f"{datetime.now(timezone.utc):%Y%m%d-%H}", 0
    daily = dir_.name == "urlquery"
    paths = sorted(dir_.glob("*.jsonl")) if daily else sorted(dir_.glob("*.jsonl.gz"))
    for p in paths:
        stamp = p.name[:10].replace("-", "") + "-00" if daily else p.name[:11]
        if stamp < (start[:8] + "-00" if daily else start):
            continue
        done = stamp[:8] < now_hour[:8] if daily else stamp < now_hour
        if done and p.name in known and known[p.name][0] == p.stat().st_size:
            total += known[p.name][1]
            continue
        n = sum(1 for _ in open(p, "rb")) if daily else sum(1 for _ in read_lines(p))
        if done:
            known[p.name] = [p.stat().st_size, n]
        total += n
    return total


def reviews(data: Path, days: int = 7) -> dict:
    """What the reviewer labelled over the last few days, and the items it called a swarm."""
    by_day, swarms, alone, total = {}, [], [], 0
    for p in sorted((data / "flags").glob("reviewed-*.jsonl")):
        day = p.name[9:17]
        recent = day >= f"{datetime.now(timezone.utc) - timedelta(days=days):%Y%m%d}"
        labels = Counter()
        for line in open(p, errors="replace"):
            total += 1
            if not recent:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            labels[str(r.get("review"))] += 1
            if r.get("review") == "swarm" or r.get("overstep") == "overstepped":
                try:
                    item = json.loads(r.get("item") or "")
                    said = (item.get("excerpts") or [{}])[0]  # a conversation: who opened it and how
                    text = item.get("text") or item.get("publisher") or item.get("link") or (
                        f"{item.get('accounts_in_it')} accounts, starting with {said.get('account')}: {said.get('text')}" if item.get("excerpts") else r["item"])
                except (ValueError, AttributeError):
                    text = r.get("item") or ""
                row = {"t": (r.get("t") or "")[:16], "source": (r.get("source") or "").split(":")[0][:40],
                       "text": re.sub(r"\s+", " ", str(text))[:280], "why": (r.get("why") or "")[:240]}
                if r.get("review") == "swarm":
                    swarms.append(row | {"pattern": r.get("pattern")})
                else:
                    alone.append(row)
        if recent:
            by_day[day] = dict(labels)
    # Every swarm label that matched no explained pattern is kept, so a busy day of explained ones can't push it out.
    unread = [s for s in swarms if s["pattern"] in (None, "new")]
    explained = [s for s in swarms if s["pattern"] not in (None, "new")][-40:]
    return {"reviews_here": total, "labels_by_day": by_day, "swarm_labelled": sorted(unread + explained, key=lambda s: s["t"]), "overstepped": alone[-30:]}


REPORT_WORDS = re.compile(r"swarm|fleets? of (ai )?agents|agent fleet|\bai agents?\b|agentic|autonomous agents?|multi-agent|rogue ai|llm agents?", re.I)


def reported_elsewhere(data: Path, days: int = 14) -> list[dict]:
    """Recent items from the feeds of people who report on agent swarms (the `reports` recorder) that mention AI agents."""
    from email.utils import parsedate_to_datetime

    def date(text: str | None) -> datetime | None:
        for parse in (parsedate_to_datetime, lambda t: datetime.fromisoformat(t.replace("Z", "+00:00"))):
            try:
                d = parse(text or "")
                return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pass
        return None

    since, out = datetime.now(timezone.utc) - timedelta(days=days), {}
    for p in sorted((data / "reports").glob("*.jsonl.gz")):
        for r in read_lines(p):
            d = date(r.get("published"))
            if d and d >= since and REPORT_WORDS.search(f"{r.get('title')} {r.get('summary')}") and str(r.get("link") or "").startswith("https://"):
                out[r["link"]] = {"t": f"{d.astimezone(timezone.utc):%Y-%m-%dT%H:%MZ}", "feed": r.get("feed"), "title": (r.get("title") or "")[:200], "link": r["link"]}
    return sorted(out.values(), key=lambda x: x["t"])[-15:]


def framework_counts(data: Path) -> list[dict]:
    """Latest fork and star counts of the watched attack-agent frameworks, with the change in forks over a day and a week."""
    by: dict[str, dict] = {}
    for p in sorted((data / "frameworks").glob("*.jsonl.gz")):
        for r in read_lines(p):
            if r.get("repo") and r.get("day") and isinstance(r.get("forks"), int):
                by.setdefault(r["repo"], {})[r["day"]] = r
    out = []
    for repo, days in by.items():
        last = max(days)

        def since(n: int) -> int | None:
            d = f"{datetime.strptime(last, '%Y-%m-%d') - timedelta(days=n):%Y-%m-%d}"
            return days[last]["forks"] - days[d]["forks"] if d in days else None

        out.append({"repo": repo, "day": last, "forks": days[last]["forks"], "stars": days[last].get("stars"), "forks_1d": since(1), "forks_7d": since(7)})
    return sorted(out, key=lambda x: -x["forks"])


def main(data: Path) -> dict:
    counts_path = data / "counts.json"
    counts = json.loads(counts_path.read_text()) if counts_path.exists() else {}
    base, start, known = counts.get("base", {}), counts.get("from", "00000000-00"), counts.setdefault("files", {})
    feeds = {}
    for name, seen, ok in health.check(data):
        if name == "screening":
            screening = {"ok": ok, "seen": seen}
            continue
        q = health.quiet_minutes(data / name)
        feeds[name] = {"ok": ok, "quiet_min": None if q is None else round(q),
                       "records": base.get(name, 0) + count_feed(data / name, known.setdefault(name, {}), start)}
    counts_path.write_text(json.dumps(counts))
    rv = reviews(data)
    rv["reviews"] = base.get("reviews", 0) + rv.pop("reviews_here")
    up = subprocess.run([str(Path(__file__).parent / "up.sh"), str(data), "status"], capture_output=True, text=True).stdout
    log = data / "watchdog.log"
    day_ago = f"{datetime.now(timezone.utc) - timedelta(days=1):%Y-%m-%d %H:%M}"
    restarts = [line.strip() for line in (log.read_text(errors="replace").splitlines() if log.exists() else []) if line[:16] >= day_ago][-20:]
    try:
        uptime_h = round((time.time() - os.stat("/proc/1").st_ctime) / 3600) if Path("/proc/1").exists() else None
    except OSError:
        uptime_h = None
    return {"generated": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}", "host": os.uname().nodename, "uptime_hours": uptime_h,
            "jobs_down": re.findall(r"^DOWN\s+(\S+)", up, re.M), "jobs_running": len(re.findall(r"^running", up, re.M)),
            "feeds": feeds, "screening": screening | rv, "reported_elsewhere": reported_elsewhere(data), "frameworks": framework_counts(data),
            "watchdog_last_day": restarts}


if __name__ == "__main__":
    print(json.dumps(main(Path(sys.argv[1])), ensure_ascii=False))
