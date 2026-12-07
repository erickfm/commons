"""Record urlquery.net's public list of recent URL scans.

    uv run python watch/urlquery_watch.py live /path/to/data/urlquery            # poll every 5 minutes, forever
    uv run python watch/urlquery_watch.py backfill /path/to/data/urlquery 2026-09-28 2026-10-06

urlquery.net is a public URL scanner: anyone (or any agent) can submit a link, and the results are
public. Agent fleets have shown up here because agents use scanners to fetch pages they can't reach
directly. This reads only the public search listing, one request at a time with pauses, and stores
date, URL, report id, IP, country and detection counts. It never submits anything.

The site was rebuilt in October 2026: the listing moved to /api/htmx/search/reports/results, pages
are a fixed 24 rows, and the network (ASN) column is gone, so newer records have no "asn".
"""

import html
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

SEARCH = "https://urlquery.net/api/htmx/search/reports/results"
PAGE = 24  # rows per page; the site no longer takes a page-size parameter
HEADERS = {
    "User-Agent": f"swarm-watch-research/0.1 (read-only research; {os.environ.get('WATCH_CONTACT', 'https://github.com/erickfm/commons')})",
    "HX-Request": "true",
    "HX-Current-URL": "https://urlquery.net/search/reports",
}
ROW = re.compile(r"<tr.*?</tr>", re.S)
SIGNALS = {"URLQuery": "UQ", "IDS": "IDS", "TDS": "TDS"}


def parse(page: str) -> list[dict]:
    rows = []
    for r in ROW.findall(page):
        link = re.search(r'href="/report/([0-9a-f-]{36})"[^>]*>([^<]*)</a>', r)
        if not link:
            continue
        when = re.search(r'datetime="(\d{4}-\d\d-\d\d)T(\d\d:\d\d)(:\d\d)?Z?"', r)
        ip = re.search(r'ip-literal">([^<]+)<', r)
        country = re.search(r"flags/(\w+)\.", r)
        det = {SIGNALS[k]: int(v) for k, v in re.findall(r">(URLQuery|IDS|TDS) <strong>(\d+)</strong>", r)}
        rows.append({
            "id": link.group(1), "dt": f"{when.group(1)} {when.group(2)}" if when else None,
            "url": html.unescape(link.group(2)).strip() or None, "ip": ip.group(1).strip() if ip else None,
            "country": country.group(1) if country else None, "det": det,
        })
    return rows


def fetch(client: httpx.Client, q: str, offset: int) -> list[dict]:
    """One page (up to PAGE rows) of the listing, newest first."""
    for attempt in range(5):
        try:
            r = client.get(SEARCH, params={"q": q} | ({"offset": offset} if offset else {}))
            if r.status_code == 204 or (r.status_code == 400 and offset):  # past the last page
                return []
            r.raise_for_status()
            return parse(r.text)
        except httpx.HTTPError as ex:
            print(f"retry after {ex!r}", flush=True)
            time.sleep(30 * (attempt + 1))
    return []


def save(out: Path, rows: list[dict], seen: set[str]) -> int:
    new = [r for r in rows if r["id"] not in seen]
    by_day: dict[str, list[dict]] = {}
    for r in new:
        seen.add(r["id"])
        by_day.setdefault((r["dt"] or "unknown")[:10], []).append(r)
    for day, rs in by_day.items():
        with open(out / f"{day}.jsonl", "a") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rs)
    return len(new)


def load_seen(out: Path) -> set[str]:
    seen = set()
    for p in out.glob("*.jsonl"):
        for line in open(p):
            try:
                seen.add(json.loads(line)["id"])
            except (ValueError, KeyError):
                pass
    return seen


def live(out: Path) -> None:
    seen = load_seen(out)
    with httpx.Client(headers=HEADERS, timeout=60) as client:
        while True:
            today = datetime.now(timezone.utc).date()
            q = f"date:[{today - timedelta(days=1)} TO {today + timedelta(days=1)}]"
            got, empty = 0, 0
            # Keep paging until a page has nothing new, so a slow poll or a busy spell loses nothing.
            # A round that finds no rows at all is logged loudly: that is how a site change shows up.
            for off in range(0, PAGE * 40, PAGE):
                rows = fetch(client, q, off)
                new = save(out, rows, seen)
                got += new
                empty += not rows
                time.sleep(3)
                if not new:
                    break
            note = "  WARNING: listing came back empty, has the site changed?" if empty and not got and off == 0 else ""
            print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} +{got}{note}", flush=True)
            time.sleep(300)


def backfill(out: Path, start: str, end: str) -> None:
    seen = load_seen(out)
    d, last = date.fromisoformat(start), date.fromisoformat(end)
    with httpx.Client(headers=HEADERS, timeout=60) as client:
        while d <= last:
            off, total = 0, 0
            while True:
                rows = fetch(client, f"date:[{d} TO {d}]", off)
                if not rows:
                    break
                total += save(out, rows, seen)
                off += len(rows)
                time.sleep(3)
            print(f"{d}: {total} new scans ({off} listed)", flush=True)
            d += timedelta(days=1)


if __name__ == "__main__":
    mode, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    live(out) if mode == "live" else backfill(out, sys.argv[3], sys.argv[4])
