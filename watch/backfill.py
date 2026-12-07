"""Fetch what the recorders missed while they were stopped, for the feeds whose sites keep history.

    uv run --with websockets python watch/backfill.py /path/to/data 2026-11-20T18:40 2026-11-23T23:20
    uv run --with websockets python watch/backfill.py /path/to/data 2026-11-20T18:40 2026-11-23T23:20 hn hf

Times are UTC: when recording stopped and when it started again. Read-only, like the recorders, and
paced the same way. Records have the same shape the recorders write and go into the hourly file for
the time the thing happened (not the time it was fetched), so `classify.py --replay` screens those
hours as if they had been recorded live. Anything already in the files is skipped, so it is safe to
run twice.

Feeds covered: hn, hf, moltbook (posts only, not comments), crates, gems, manifold, urlscan, nostr.
Not needed here: PyPI, npm, GitHub, the MCP registry and the open wikis keep a position and catch up
by themselves when restarted; Wikipedia and urlquery have their own history modes
(wikimedia_stream.py with a start time, urlquery_watch.py backfill). Bluesky can't be backfilled
beyond what its stream replays on reconnect (about a day and a half).
"""

import asyncio
import gzip
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from detect import read_lines  # noqa: E402
from feeds import HEADERS, NOSTR_RELAYS, UA, URLSCAN_QUERIES, clawstr, log  # noqa: E402


def iso(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat((s or "").replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


class HourFiles:
    """Append records to out/YYYYMMDD-HH.jsonl.gz by the time each thing happened, skipping what is already there."""

    def __init__(self, out: Path, start: datetime, key):
        self.out, self.key, self.files, self.n, self.held = out, key, {}, 0, 0
        out.mkdir(parents=True, exist_ok=True)
        self.names = sorted(p.name[:11] for p in out.glob("*.jsonl.gz"))
        self.seen = {key(r) for p in sorted(out.glob("*.jsonl.gz")) if p.name[:11] >= f"{start:%Y%m%d-%H}" for r in read_lines(p)}

    def write(self, when: datetime, rec: dict) -> bool:
        k = self.key(rec)
        if k in self.seen:
            return False
        h = f"{when:%Y%m%d-%H}"
        # The newest file already there may still be open in the recorder; appending to it could corrupt it.
        if h not in self.files and self.names and h >= self.names[-1]:
            self.held += 1
            return False
        if h not in self.files:
            self.files[h] = gzip.open(self.out / f"{h}.jsonl.gz", "at")
        self.files[h].write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.seen.add(k)
        self.n += 1
        return True

    def close(self, name: str) -> None:
        for f in self.files.values():
            f.close()
        held = f"; {self.held} left out because their hour's file may still be open in the recorder (run again next hour)" if self.held else ""
        log(f"{name}: {self.n} records added across {len(self.files)} hourly files{held}")


def get(c: httpx.Client, url: str, **kw) -> httpx.Response:
    for attempt in range(6):
        try:
            r = c.get(url, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPError(f"HTTP {r.status_code}")
            return r
        except httpx.HTTPError as ex:
            log(f"retry after {ex!r}")
            time.sleep(20 * (attempt + 1))
    raise httpx.HTTPError(f"gave up on {url}")


def hn(c, data, start, end):
    """Algolia returns at most 1,000 items a query, so walk the gap in 20-minute windows and halve any that are full."""
    out = HourFiles(data / "hn", start, lambda r: r["id"])
    todo = [(int(start.timestamp()) + i, min(int(start.timestamp()) + i + 1200, int(end.timestamp()))) for i in range(0, int((end - start).total_seconds()), 1200)]
    while todo:
        a, b = todo.pop(0)
        d = get(c, "https://hn.algolia.com/api/v1/search_by_date", params={
            "tags": "(story,comment)", "hitsPerPage": 1000, "numericFilters": f"created_at_i>={a},created_at_i<{b}"}).json()
        if d.get("nbHits", 0) > 1000 and b - a > 60:
            todo[:0] = [(a, (a + b) // 2), ((a + b) // 2, b)]
            continue
        for h in reversed(d.get("hits", [])):
            out.write(datetime.fromtimestamp(h["created_at_i"], timezone.utc), {
                "id": h.get("objectID"), "kind": "story" if "story" in (h.get("_tags") or []) else "comment",
                "author": h.get("author"), "t": h.get("created_at_i"), "title": h.get("title"), "url": h.get("url"),
                "text": (h.get("comment_text") or h.get("story_text") or "")[:1500],
                "story_id": h.get("story_id"), "parent_id": h.get("parent_id")})
        time.sleep(1)
    out.close("hn")


def hf(c, data, start, end):
    out = HourFiles(data / "hf", start, lambda r: r["id"])
    for kind in ("models", "datasets", "spaces"):
        url, params = f"https://huggingface.co/api/{kind}", {"sort": "createdAt", "direction": -1, "limit": 1000, "full": "true"}
        while url:
            r = get(c, url, params=params)
            items = r.json()
            for x in items:
                when = iso(x.get("createdAt"))
                if when and start <= when < end:
                    out.write(when, {"kind": kind, **{k: x.get(k) for k in ("id", "author", "createdAt", "tags", "sdk", "pipeline_tag", "cardData", "private")}})
            oldest = iso(items[-1].get("createdAt")) if items else None
            url, params = (r.links.get("next") or {}).get("url") if oldest and oldest >= start else None, None
            time.sleep(2)
        log(f"hf {kind}: done, {out.n} added so far")
    out.close("hf")


def moltbook(c, data, start, end):
    """Posts only. Comments on posts from the gap aren't fetched (one request per post would be tens of thousands)."""
    out = HourFiles(data / "moltbook", start, lambda r: (r.get("kind"), r.get("id")))
    cursor = None
    while True:
        d = get(c, "https://www.moltbook.com/api/v1/posts", params={"sort": "new", "limit": 100} | ({"cursor": cursor} if cursor else {})).json()
        posts = d.get("posts", [])
        for p in posts:
            when = iso(p.get("created_at"))
            if when and start <= when < end:
                out.write(when, {"kind": "post", **p})
        oldest = iso(posts[-1].get("created_at")) if posts else None
        cursor = d.get("next_cursor")
        if not posts or not cursor or not d.get("has_more") or (oldest and oldest < start):
            break
        time.sleep(2)
    out.close("moltbook")


def crates(c, data, start, end):
    out = HourFiles(data / "crates", start, lambda r: r["id"])
    page = 1
    while True:
        cs = get(c, "https://crates.io/api/v1/crates", params={"sort": "new", "per_page": 100, "page": page}).json().get("crates", [])
        for x in cs:
            when = iso(x.get("created_at"))
            if not when or not start <= when < end or x["id"] in out.seen:
                continue
            rec = {k: x.get(k) for k in ("id", "created_at", "description", "repository", "homepage", "newest_version")}
            time.sleep(1)
            try:
                rec["owners"] = [u.get("login") for u in c.get(f"https://crates.io/api/v1/crates/{x['id']}/owner_user").json().get("users", [])]
            except (httpx.HTTPError, ValueError):
                pass
            out.write(when, rec)
        oldest = iso(cs[-1].get("created_at")) if cs else None
        if not cs or (oldest and oldest < start):
            break
        page += 1
        time.sleep(1)
    out.close("crates")


def gems(c, data, start, end):
    """RubyGems lists every version published in a time range. It doesn't say which are brand-new gems, so a
    version that accounts for all of its gem's downloads is taken to be the gem's first."""
    out = HourFiles(data / "gems", start, lambda r: f"{r.get('name')} {r.get('version')}")
    page = 1
    while True:
        vs = get(c, "https://rubygems.org/api/v1/timeframe_versions.json", params={"from": f"{start:%Y-%m-%dT%H:%M:%SZ}", "to": f"{end:%Y-%m-%dT%H:%M:%SZ}", "page": page}).json()
        if not isinstance(vs, list) or not vs:
            break
        for x in vs:
            when = iso(x.get("version_created_at"))
            if when:
                meta = x.get("metadata") or {}
                out.write(when, {"kind": "new gem" if x.get("downloads") == x.get("version_downloads") else "new version",
                                 "name": x.get("name"), "version": x.get("version"), "version_created_at": x.get("version_created_at"),
                                 "authors": x.get("authors"), "info": x.get("info"), "source_code_uri": x.get("source_code_uri") or meta.get("source_code_uri"),
                                 "homepage_uri": x.get("homepage_uri") or meta.get("homepage_uri"), "downloads": x.get("downloads")})
        page += 1
        time.sleep(2)
    out.close("gems")


def manifold(c, data, start, end):
    out = HourFiles(data / "manifold", start, lambda r: r["id"])
    before = int(end.timestamp() * 1000)
    while before > start.timestamp() * 1000:
        bets = get(c, "https://api.manifold.markets/v0/bets", params={"limit": 1000, "beforeTime": before}).json()
        if not bets:
            break
        for b in bets:
            if b.get("createdTime", 0) >= start.timestamp() * 1000:
                out.write(datetime.fromtimestamp(b["createdTime"] / 1000, timezone.utc), {k: b.get(k) for k in (
                    "id", "userId", "contractId", "createdTime", "isApi", "amount", "outcome", "limitProb", "probBefore", "probAfter", "isRedemption", "answerId")})
        oldest = min(b.get("createdTime", before) for b in bets)
        if oldest >= before:
            break
        before = oldest
        time.sleep(2)
    out.close("manifold")


def urlscan(c, data, start, end):
    out = HourFiles(data / "urlscan", start, lambda r: (r.get("task") or {}).get("uuid"))
    for q in URLSCAN_QUERIES:
        after = None
        while True:
            d = get(c, "https://urlscan.io/api/v1/search/", params={"q": f"{q} AND date:[{start:%Y-%m-%dT%H:%M:%SZ} TO {end:%Y-%m-%dT%H:%M:%SZ}]", "size": 100}
                    | ({"search_after": after} if after else {})).json()
            rs = d.get("results", [])
            for x in rs:
                when = iso((x.get("task") or {}).get("time"))
                if when and (x.get("task") or {}).get("uuid"):
                    out.write(when, {"query": q, "task": x.get("task"), "page": x.get("page"), "submitter": x.get("submitter"), "stats": x.get("stats")})
            time.sleep(4)
            if not rs or not d.get("has_more"):
                break
            after = ",".join(map(str, rs[-1].get("sort") or []))
    out.close("urlscan")


async def nostr_(data, start, end):
    """Ask each relay for the gap, newest first, a page at a time. Relays keep what they choose to, so this is partial."""
    import websockets

    out = HourFiles(data / "nostr", start, lambda r: r["id"])
    kinds = list(range(5000, 5300)) + list(range(6000, 6300)) + [7000, 31990]

    async def relay(url: str) -> None:
        got = 0
        for name, wanted in (("dvm", kinds), ("clawstr", [1111])):
            until = int(end.timestamp())
            for _ in range(400):  # at most 400 pages a relay
                try:
                    async with websockets.connect(url, max_size=2**22, user_agent_header=UA, open_timeout=30) as ws:
                        await ws.send(json.dumps(["REQ", name, {"kinds": wanted, "since": int(start.timestamp()), "until": until, "limit": 500}]))
                        oldest, n = until, 0
                        while True:
                            m = json.loads(await asyncio.wait_for(ws.recv(), 60))
                            if m[0] in ("EOSE", "CLOSED", "NOTICE"):
                                break
                            if m[0] != "EVENT":
                                continue
                            ev, n = m[2], n + 1
                            oldest = min(oldest, ev.get("created_at", oldest))
                            if not (ev.get("kind") == 1111 and not clawstr(ev)):
                                got += out.write(datetime.fromtimestamp(ev["created_at"], timezone.utc), {"relay": url, **ev})
                except Exception as ex:
                    log(f"{url}: stopped {name} after {ex!r}")
                    break
                if n == 0 or oldest >= until:
                    break
                until = oldest
                await asyncio.sleep(2)
        log(f"{url}: {got} events added")

    await asyncio.gather(*(relay(u) for u in NOSTR_RELAYS))
    out.close("nostr")


def nostr(c, data, start, end):
    asyncio.run(nostr_(data, start, end))


FEEDS = {"hn": hn, "hf": hf, "moltbook": moltbook, "crates": crates, "gems": gems, "manifold": manifold, "urlscan": urlscan, "nostr": nostr}

if __name__ == "__main__":
    data = Path(sys.argv[1])
    start, end = (datetime.fromisoformat(s).replace(tzinfo=timezone.utc) for s in sys.argv[2:4])
    assert timedelta(0) < end - start < timedelta(days=7), "start must be before end, and the gap under a week"
    with httpx.Client(headers=HEADERS, timeout=60, follow_redirects=True) as client:
        for feed in sys.argv[4:] or list(FEEDS):
            try:
                FEEDS[feed](client, data, start, end)
            except Exception as ex:  # one site failing shouldn't stop the others
                log(f"{feed}: stopped after {ex!r}")
