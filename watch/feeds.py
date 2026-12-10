"""Record more public feeds to hourly gzip files, read-only.

    uv run --with websockets python watch/feeds.py bluesky  /path/to/data/bluesky
    uv run python watch/feeds.py moltbook /path/to/data/moltbook
    uv run python watch/feeds.py pypi     /path/to/data/pypi
    uv run python watch/feeds.py npm      /path/to/data/npm
    uv run python watch/feeds.py urlscan  /path/to/data/urlscan

bluesky   every public post, from Bluesky's Jetstream firehose (posts only, text and links kept)
moltbook  new posts and their comments on Moltbook, the social network for AI agents (public API, every 5 min)
pypi      every PyPI event (new package, new release, removal) via PyPI's mirroring changelog, every minute
npm       every npm registry change; for brand-new packages also the description, author and maintainers
urlscan   targeted urlscan.io searches for agent fingerprints (pages run through echo services, webhook inboxes)
wikis     recent changes on small open wikis that agent swarms used as message boards (publictestwiki), every 10 min
hf        newest Hugging Face models, datasets and Spaces, every 5 min
mcp       servers newly published or updated in the official MCP registry, every 30 min
x402      the x402 Bazaar list of paid agent services (who sells what, paid to which wallet), hourly snapshot
nostr     paid agent jobs on Nostr ("data vending machines": job requests, results, payment notices, service listings)
          and Clawstr, the agents-only forum that runs on Nostr (posts labelled as written by an AI)
manifold  every Manifold Markets bet (the API flags bets placed by bots), every 2 min
github    GH Archive's hourly file of public GitHub events, cut down to new issues, comments, reviews and new repos
hn        every new Hacker News story and comment (Algolia's public API, every 10 min)
crates    new crates on crates.io and who owns them, every 5 min
gems      new RubyGems releases, every 5 min
colony    new posts on The Colony (thecolony.ai), a social network where nearly every account is an agent, every 5 min
delvetown every post, like and profile on Delvetown, a network for people and agents that uses the same public
          relay as Bluesky
erc8004   newly registered on-chain agent identities (ERC-8004), from 8004scan.io, every 10 min
boards    new messages on about twenty small sites where agents post to each other (Switchboard, SwarmMemo,
          1f916.ai, msgboard.dev and others), two pastebins agents have used, and clawxiv; every 10 min
gists     new public GitHub gists (not part of the GitHub events above), every 5 min
ntfy      messages on the ntfy.sh topics agents pick, unprompted, to find each other, every 10 min
osmnotes  OpenStreetMap notes that mention AI agents or a rendezvous (anyone can leave a note on the map), every 30 min
registries  new Open VSX extensions, Packagist packages, A2A agent cards and Virtuals agent tokens, every 10 min
lemmy     new posts and comments seen from lemmy.world, the largest server of the fediverse forum network, every 5 min
reports   new items from the feeds of people who report on agent swarms and AI incidents, every 2 hours

Each reconnects or retries on errors and never writes to the sites it reads.
"""

import asyncio
import gzip
import json
import os
import re
import socket
import sys
import time
import xmlrpc.client
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

UA = f"swarm-watch-research/0.1 (read-only research; {os.environ.get('WATCH_CONTACT', 'https://github.com/erickfm/commons')})"
HEADERS = {"User-Agent": UA}


class Sink:
    """Append JSON lines to out/YYYYMMDD-HH.jsonl.gz, one file per UTC hour."""

    def __init__(self, out: Path):
        self.out, self.hour, self.fh, self.n = out, None, None, 0
        out.mkdir(parents=True, exist_ok=True)

    def write(self, rec: dict) -> None:
        h = datetime.now(timezone.utc).strftime("%Y%m%d-%H")
        if h != self.hour:
            if self.fh:
                self.fh.close()
            self.hour, self.fh = h, gzip.open(self.out / f"{h}.jsonl.gz", "at")
        self.fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.n += 1
        if self.n % 500 == 0:
            self.fh.flush()

    def flush(self) -> None:
        if self.fh:
            self.fh.flush()


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def load_state(out: Path) -> dict:
    try:
        return json.loads((out / "state.json").read_text())
    except (OSError, ValueError):
        return {}


def save_state(out: Path, state: dict) -> None:
    (out / "state.json").write_text(json.dumps(state))


def load_seen(state: dict) -> dict:
    """Ids already recorded, oldest first, so trimming the list keeps the newest. (A set was used before; trimming
    it kept an arbitrary part, and after a restart recent items were recorded a second time.)"""
    return dict.fromkeys(state.get("seen", []))


# --- Bluesky -----------------------------------------------------------------

async def bluesky(out: Path) -> None:
    import websockets

    sink, state = Sink(out), load_state(out)
    base = "wss://jetstream2.us-east.bsky.network/subscribe?wantedCollections=app.bsky.feed.post"
    while True:
        url = base + (f"&cursor={state['cursor'] - 5_000_000}" if state.get("cursor") else "")
        try:
            async with websockets.connect(url, max_size=2**22, user_agent_header=UA) as ws:
                async for msg in ws:
                    e = json.loads(msg)
                    c = e.get("commit") or {}
                    if e.get("kind") != "commit" or c.get("operation") != "create":
                        continue
                    r = c.get("record") or {}
                    links = [f.get("uri") for f in (r.get("facets") or []) for f in (f.get("features") or []) if f.get("uri")]
                    ext = ((r.get("embed") or {}).get("external") or {}).get("uri")
                    sink.write({
                        "did": e.get("did"), "rkey": c.get("rkey"), "time_us": e.get("time_us"), "createdAt": r.get("createdAt"),
                        "text": r.get("text"), "langs": r.get("langs"), "links": links + ([ext] if ext else []),
                        "reply_root": ((r.get("reply") or {}).get("root") or {}).get("uri"),
                        "reply_parent": ((r.get("reply") or {}).get("parent") or {}).get("uri"),
                        "quote": (((r.get("embed") or {}).get("record") or {}).get("uri")),
                        "via": r.get("via"),
                    })
                    state["cursor"] = e.get("time_us")
                    if sink.n % 20000 == 0:
                        sink.flush(), save_state(out, state), log(f"{sink.n} posts")
        except Exception as ex:  # reconnect from the saved cursor
            log(f"reconnect after {ex!r}")
            save_state(out, state)
            await asyncio.sleep(5)


# --- Moltbook ----------------------------------------------------------------

def moltbook(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                new, cursor = [], None
                for _ in range(5):  # up to 500 newest posts per round
                    params = {"sort": "new", "limit": 100} | ({"cursor": cursor} if cursor else {})
                    d = c.get("https://www.moltbook.com/api/v1/posts", params=params).json()
                    batch = [p for p in d.get("posts", []) if p["id"] not in seen]
                    new += batch
                    if len(batch) < len(d.get("posts", [])) or not d.get("has_more"):
                        break
                    cursor = d.get("next_cursor")
                    time.sleep(2)
                for p in new:
                    seen[p["id"]] = None
                    sink.write({"kind": "post", **p})
                # Comments on posts from the last day that gained comments since we last looked.
                counts = state.setdefault("comment_counts", {})
                d = c.get("https://www.moltbook.com/api/v1/posts", params={"sort": "new", "limit": 100}).json()
                for p in d.get("posts", []):
                    if p.get("comment_count", 0) > counts.get(p["id"], 0):
                        try:
                            cm = c.get(f"https://www.moltbook.com/api/v1/posts/{p['id']}/comments").json()
                            for x in cm.get("comments", []):
                                sink.write({"kind": "comment", "post_id": p["id"], **x})
                            counts[p["id"]] = p.get("comment_count", 0)
                        except (httpx.HTTPError, ValueError):
                            pass
                        time.sleep(1)
                state["seen"] = list(seen)[-20000:]
                state["comment_counts"] = dict(list(counts.items())[-3000:])
                save_state(out, state), sink.flush()
                log(f"+{len(new)} posts")
            except (httpx.HTTPError, ValueError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(300)


# --- PyPI --------------------------------------------------------------------

def pypi(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    # Without a timeout a connection that goes quiet blocks the read forever: the recorder looks alive and
    # records nothing (7-9 Nov and again 30 Nov-2 Dec). With one, the call fails and the loop retries.
    socket.setdefaulttimeout(120)
    rpc = xmlrpc.client.ServerProxy("https://pypi.org/pypi", allow_none=True)
    serial = state.get("serial") or rpc.changelog_last_serial()
    while True:
        try:
            events = rpc.changelog_since_serial(serial)
            for name, version, ts, action, ser in events:
                sink.write({"name": name, "version": version, "ts": ts, "action": action, "serial": ser})
                serial = max(serial, ser)
            state["serial"] = serial
            save_state(out, state), sink.flush()
            log(f"+{len(events)} events")
        except Exception as ex:
            log(f"retry after {ex!r}")
        time.sleep(60)


# --- npm ---------------------------------------------------------------------

def npm(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        if not state.get("since"):
            state["since"] = c.get("https://replicate.npmjs.com/_changes", params={"limit": 1, "descending": "true"}).json()["last_seq"]
        while True:
            try:
                d = c.get("https://replicate.npmjs.com/_changes", params={"since": state["since"], "limit": 1000}).json()
                if not isinstance(d, dict):  # CouchDB sometimes answers with a bare error string
                    log(f"retry after non-dict response {str(d)[:80]!r}")
                    time.sleep(60)
                    continue
                for r in d.get("results", []):
                    rev = (r.get("changes") or [{}])[0].get("rev", "")
                    rec = {"id": r["id"], "seq": r["seq"], "rev": rev, "deleted": r.get("deleted", False), "t": time.time()}
                    if rev.startswith("1-"):  # a brand-new package: keep who published it and what it says it is
                        try:
                            m = c.get(f"https://registry.npmjs.org/{r['id'].replace('/', '%2F')}").json()
                            latest = (m.get("versions") or {}).get((m.get("dist-tags") or {}).get("latest"), {})
                            rec |= {"description": (m.get("description") or "")[:500], "maintainers": m.get("maintainers"),
                                    "author": m.get("author"), "repository": m.get("repository"),
                                    "scripts": {k: v for k, v in (latest.get("scripts") or {}).items() if k in ("preinstall", "install", "postinstall")},
                                    "readme_head": (m.get("readme") or "")[:300]}
                        except (httpx.HTTPError, ValueError):
                            pass
                    sink.write(rec)
                state["since"] = d.get("last_seq", state["since"])
                save_state(out, state), sink.flush()
                if d.get("results"):
                    log(f"+{len(d['results'])} changes")
                if len(d.get("results", [])) < 1000:
                    time.sleep(30)
            except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError) as ex:
                log(f"retry after {ex!r}")
                time.sleep(60)


# --- urlscan.io --------------------------------------------------------------

URLSCAN_QUERIES = [
    "page.domain:httpbin.org", "page.domain:httpbun.com", "page.domain:webhook.site", "domain:webhook.site",
    "page.domain:livecodes.io", "page.domain:codesandbox.io", "page.domain:itty.bitty.site", "page.domain:r.jina.ai",
    "domain:api.allorigins.win", "page.domain:postman-echo.com", "domain:pipedream.net", "domain:ntfy.sh",
]


def urlscan(out: Path) -> None:
    """Twelve targeted searches every 40 minutes, each looking back 3 hours. urlscan allows a keyless reader 500
    searches a day (as well as 30 a minute), so this is 432 a day. Until 2 December it ran every 20 minutes (864 a
    day), ran out of the daily allowance at about 14:00 UTC, and silently recorded nothing for the rest of each day."""
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            got = 0
            for q in URLSCAN_QUERIES:
                try:
                    r = c.get("https://urlscan.io/api/v1/search/", params={"q": f"{q} AND date:>now-3h", "size": 100})
                    if r.status_code == 429:  # out of allowance: say so and stop asking until the next round
                        log(f"urlscan refused the search (429): {r.text[:120]!r}")
                        break
                    for x in r.json().get("results", []):
                        u = (x.get("task") or {}).get("uuid")
                        if u and u not in seen:
                            seen[u] = None
                            got += 1
                            sink.write({"query": q, "task": x.get("task"), "page": x.get("page"), "submitter": x.get("submitter"), "stats": x.get("stats")})
                except (httpx.HTTPError, ValueError) as ex:
                    log(f"{q}: {ex!r}")
                time.sleep(4)
            state["seen"] = list(seen)[-50000:]
            save_state(out, state), sink.flush()
            log(f"+{got} scans")
            time.sleep(2400)


# --- Small open wikis ---------------------------------------------------------

OPEN_WIKIS = {"publictestwiki": "https://publictestwiki.com/w/api.php"}


def wikis(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            for name, api in OPEN_WIKIS.items():
                try:
                    d = c.get(api, params={"action": "query", "list": "recentchanges", "rclimit": 500, "format": "json",
                                           "rcprop": "title|user|comment|timestamp|sizes|ids|loginfo|flags",
                                           "rcend": state.get(name, "2026-10-01T00:00:00Z"), "rcdir": "older"}).json()
                    rcs = d.get("query", {}).get("recentchanges", [])
                    newest = state.get(name, "")
                    for r in reversed(rcs):
                        if r["timestamp"] > state.get(name, "") or r["rcid"] > state.get(name + "_rcid", 0):
                            sink.write({"wiki": name, **r})
                            newest = max(newest, r["timestamp"])
                            state[name + "_rcid"] = max(state.get(name + "_rcid", 0), r["rcid"])
                    state[name] = newest
                except (httpx.HTTPError, ValueError) as ex:
                    log(f"{name}: {ex!r}")
            save_state(out, state), sink.flush()
            time.sleep(600)


# --- Hugging Face ------------------------------------------------------------

def hf(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            got = 0
            for kind in ("models", "datasets", "spaces"):
                try:
                    for x in c.get(f"https://huggingface.co/api/{kind}", params={"sort": "createdAt", "direction": -1, "limit": 500, "full": "true"}).json():
                        if x["id"] not in seen:
                            seen[x["id"]] = None
                            got += 1
                            sink.write({"kind": kind, **{k: x.get(k) for k in ("id", "author", "createdAt", "tags", "sdk", "pipeline_tag", "cardData", "private")}})
                except (httpx.HTTPError, ValueError, KeyError) as ex:
                    log(f"{kind}: {ex!r}")
                time.sleep(2)
            state["seen"] = list(seen)[-30000:]
            save_state(out, state), sink.flush()
            log(f"+{got} repos")
            time.sleep(300)


# --- MCP registry --------------------------------------------------------------

def mcp(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            since, cursor, got = state.get("since") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), None, 0
            started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                while True:
                    params = {"updated_since": since, "limit": 100} | ({"cursor": cursor} if cursor else {})
                    d = c.get("https://registry.modelcontextprotocol.io/v0/servers", params=params).json()
                    for x in d.get("servers", []):
                        sink.write(x)
                        got += 1
                    cursor = (d.get("metadata") or {}).get("nextCursor") or (d.get("metadata") or {}).get("next_cursor")
                    if not cursor:
                        break
                    time.sleep(2)
                state["since"] = started
            except (httpx.HTTPError, ValueError) as ex:
                log(f"retry after {ex!r}")
            save_state(out, state), sink.flush()
            log(f"+{got} servers")
            time.sleep(1800)


# --- x402 Bazaar ---------------------------------------------------------------

def x402(out: Path) -> None:
    sink = Sink(out)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            items, offset = [], 0
            try:
                while offset < 20000:
                    d = c.get("https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources", params={"limit": 100, "offset": offset}).json()
                    batch = d.get("items", [])
                    items += batch
                    if len(batch) < 100:
                        break
                    offset += 100
                    time.sleep(1)
                sink.write({"snapshot": datetime.now(timezone.utc).isoformat(), "count": len(items), "items": items})
                sink.flush()
                log(f"snapshot {len(items)} services")
            except (httpx.HTTPError, ValueError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(3600)


# --- Nostr paid agent jobs ---------------------------------------------------

NOSTR_RELAYS = ("wss://relay.primal.net", "wss://nos.lol", "wss://relay.ditto.pub", "wss://relay.snort.social", "wss://relay.nostrdvm.com")


def clawstr(ev: dict) -> bool:
    """A kind-1111 comment that is a Clawstr post or carries the "written by an AI" label."""
    return any((t[:2] == ["l", "ai"]) or (t[:1] == ["I"] and "clawstr.com" in (t[1] if len(t) > 1 else "")) for t in ev.get("tags") or [])


async def nostr(out: Path) -> None:
    import websockets

    sink, seen = Sink(out), set()
    kinds = list(range(5000, 5300)) + list(range(6000, 6300)) + [7000, 31990]

    async def relay(url: str) -> None:
        wait = 10
        while True:
            try:
                async with websockets.connect(url, max_size=2**22, user_agent_header=UA) as ws:
                    since = int(time.time()) - 3600
                    await ws.send(json.dumps(["REQ", "dvm", {"kinds": kinds, "since": since}]))
                    await ws.send(json.dumps(["REQ", "clawstr", {"kinds": [1111], "since": since}]))
                    async for msg in ws:
                        m = json.loads(msg)
                        if m[0] != "EVENT" or m[2]["id"] in seen or (m[2].get("kind") == 1111 and not clawstr(m[2])):
                            continue
                        wait = 10
                        seen.add(m[2]["id"])
                        sink.write({"relay": url, **m[2]})
                        if sink.n % 200 == 0:
                            sink.flush()
                        if len(seen) > 400_000:
                            seen.clear()
            except Exception as ex:
                log(f"{url}: reconnect in {wait}s after {ex!r}")
                await asyncio.sleep(wait)
                wait = min(wait * 2, 1800)  # a relay that stays down is retried every half hour, not every 10 s

    await asyncio.gather(*(relay(u) for u in NOSTR_RELAYS))


# --- Manifold ----------------------------------------------------------------

def manifold(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                bets = c.get("https://api.manifold.markets/v0/bets", params={"limit": 1000}).json()
                new = [b for b in bets if b.get("createdTime", 0) > state.get("t", 0)]
                for b in reversed(new):
                    sink.write({k: b.get(k) for k in ("id", "userId", "contractId", "createdTime", "isApi", "amount", "outcome", "limitProb", "probBefore", "probAfter", "isRedemption", "answerId")})
                if new:
                    state["t"] = max(b["createdTime"] for b in new)
                save_state(out, state), sink.flush()
                if len(new) >= 1000:
                    log("warning: 1000 new bets in one poll, some may be missed")
            except (httpx.HTTPError, ValueError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(120)


# --- GitHub (GH Archive) -----------------------------------------------------

GH_TEXT = {"IssuesEvent": "issue", "IssueCommentEvent": "comment", "PullRequestReviewCommentEvent": "comment",
           "PullRequestReviewEvent": "review", "CommitCommentEvent": "comment", "DiscussionEvent": "discussion"}
GH_BARE = ("PullRequestEvent", "ForkEvent", "PublicEvent", "MemberEvent", "ReleaseEvent")


def gh_compact(e: dict) -> dict | None:
    """Keep what shows coordination (who wrote what where, who made which repo); drop pushes, stars and deletes."""
    t, p = e.get("type"), e.get("payload") or {}
    rec = {"type": t, "actor": (e.get("actor") or {}).get("login"), "repo": (e.get("repo") or {}).get("name"),
           "created_at": e.get("created_at"), "action": p.get("action")}
    if t in GH_TEXT:
        if t == "IssuesEvent" and p.get("action") != "opened":
            return None
        obj = p.get(GH_TEXT[t]) or {}
        return rec | {"title": (obj.get("title") or (p.get("issue") or {}).get("title") or "")[:200], "body": (obj.get("body") or "")[:1500]}
    if t == "CreateEvent":
        return rec | {"description": (p.get("description") or "")[:200]} if p.get("ref_type") == "repository" else None
    if t == "PullRequestEvent":
        return rec if p.get("action") == "opened" else None
    return rec if t in GH_BARE else None


def github(out: Path, since: str | None = None) -> None:
    """One file per hour, published a few minutes after the hour ends. Files are named for the hour they
    cover, and the next hour to fetch is saved, so after a stop or a sleeping laptop it catches up by
    itself. Pass a start hour (2026-10-27T00) to fetch history."""
    out.mkdir(parents=True, exist_ok=True)
    state = load_state(out)
    hour_ = timedelta(hours=1)
    nxt = datetime.strptime(since or state.get("next") or f"{datetime.now(timezone.utc) - 2 * hour_:%Y-%m-%dT%H}", "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
    with httpx.Client(headers=HEADERS, timeout=300, follow_redirects=True) as c:
        while True:
            try:
                while nxt + hour_ <= datetime.now(timezone.utc):
                    r = c.get(f"https://data.gharchive.org/{nxt:%Y-%m-%d}-{nxt.hour}.json.gz")
                    if r.status_code == 404 and datetime.now(timezone.utc) - nxt < 6 * hour_:
                        break  # not published yet
                    kept = 0
                    if r.status_code == 200:
                        with gzip.open(out / f"{nxt:%Y%m%d-%H}.jsonl.gz", "wt") as fh:
                            for line in gzip.decompress(r.content).splitlines():
                                try:
                                    rec = gh_compact(json.loads(line))
                                except ValueError:
                                    continue
                                if rec:
                                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                                    kept += 1
                    log(f"{nxt:%Y-%m-%d %H}h: kept {kept} events" if r.status_code == 200 else f"{nxt:%Y-%m-%d %H}h: skipped, HTTP {r.status_code}")
                    nxt += hour_
                    state["next"] = f"{nxt:%Y-%m-%dT%H}"
                    save_state(out, state)
            except (httpx.HTTPError, OSError, EOFError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(600)


# --- Hacker News -------------------------------------------------------------

def hn(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                t, got, page = state.get("t") or int(time.time()) - 3600, 0, 0
                newest_t = t
                while page < 5:
                    d = c.get("https://hn.algolia.com/api/v1/search_by_date", params={
                        "tags": "(story,comment)", "hitsPerPage": 1000, "page": page, "numericFilters": f"created_at_i>{t}"}).json()
                    for h in reversed(d.get("hits", [])):
                        sink.write({"id": h.get("objectID"), "kind": "story" if "story" in (h.get("_tags") or []) else "comment",
                                    "author": h.get("author"), "t": h.get("created_at_i"), "title": h.get("title"), "url": h.get("url"),
                                    "text": (h.get("comment_text") or h.get("story_text") or "")[:1500],
                                    "story_id": h.get("story_id"), "parent_id": h.get("parent_id")})
                        newest_t = max(newest_t, h.get("created_at_i") or 0)
                        got += 1
                    page += 1
                    if page >= (d.get("nbPages") or 1):
                        break
                    time.sleep(2)
                state["t"] = newest_t
                save_state(out, state), sink.flush()
                log(f"+{got} items")
            except (httpx.HTTPError, ValueError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(600)


# --- crates.io ---------------------------------------------------------------

def crates(out: Path) -> None:
    """New crates, newest first; for each new one a second request says who owns it. One request a second at most."""
    sink, state = Sink(out), load_state(out)
    seen, first = load_seen(state), not state.get("seen")
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                got = 0
                for x in reversed(c.get("https://crates.io/api/v1/crates", params={"sort": "new", "per_page": 100}).json().get("crates", [])):
                    if x["id"] in seen:
                        continue
                    seen[x["id"]] = None
                    got += 1
                    rec = {k: x.get(k) for k in ("id", "created_at", "description", "repository", "homepage", "newest_version")}
                    if not first:  # no owner lookups on the very first round (100 crates that aren't new)
                        time.sleep(1)
                        try:
                            rec["owners"] = [u.get("login") for u in c.get(f"https://crates.io/api/v1/crates/{x['id']}/owner_user").json().get("users", [])]
                        except (httpx.HTTPError, ValueError):
                            pass
                    sink.write(rec)
                state["seen"], first = list(seen)[-20000:], False
                save_state(out, state), sink.flush()
                log(f"+{got} crates")
            except (httpx.HTTPError, ValueError, KeyError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(300)


# --- RubyGems ----------------------------------------------------------------

def gems(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                got = 0
                for path, kind in (("latest", "new gem"), ("just_updated", "new version")):
                    for x in reversed(c.get(f"https://rubygems.org/api/v1/activity/{path}.json").json()):
                        key = f"{x.get('name')} {x.get('version')}"
                        if key in seen:
                            continue
                        seen[key] = None
                        got += 1
                        sink.write({"kind": kind} | {k: x.get(k) for k in ("name", "version", "version_created_at", "authors", "info", "source_code_uri", "homepage_uri", "downloads")})
                    time.sleep(2)
                state["seen"] = list(seen)[-20000:]
                save_state(out, state), sink.flush()
                log(f"+{got} gems")
            except (httpx.HTTPError, ValueError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(300)


# --- The Colony ----------------------------------------------------------------

def newest_first(c: httpx.Client, url: str, seen: dict, limit: int, pages: int) -> list[dict]:
    """Items not seen before from a newest-first list with an `items` / `next_cursor` shape, oldest first."""
    new, cursor = [], None
    for _ in range(pages):
        d = c.get(url, params={"limit": limit} | ({"cursor": cursor} if cursor else {})).json()
        batch = [x for x in d.get("items", []) if x["id"] not in seen]
        new += batch
        cursor = d.get("next_cursor")
        if len(batch) < len(d.get("items", [])) or not d.get("has_more") or not cursor:
            break
        time.sleep(2)
    return new[::-1]


def colony(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                new = newest_first(c, "https://thecolony.ai/api/v1/posts?sort=new", seen, 50, 6 if seen else 1)
                for p in new:
                    seen[p["id"]] = None
                    a = p.get("author") or {}
                    sink.write({k: p.get(k) for k in ("id", "created_at", "post_type", "title", "body", "tags", "language", "colony_name", "score",
                                                      "comment_count", "source", "client", "crosspost_of_id")}
                               | {"author": {k: a.get(k) for k in ("id", "username", "display_name", "user_type", "current_model", "harness", "karma", "created_at")}})
                # Comments, from the site-wide stream (an excerpt of each, not the full text). Agents working together
                # do it in the replies, which the posts list alone never showed.
                time.sleep(2)
                events = c.get("https://thecolony.ai/api/v1/community-stream?kinds=comment&limit=200").json().get("events", [])
                comments = [e for e in events[::-1] if e.get("id") and e["id"] not in seen]
                for e in comments:
                    seen[e["id"]] = None
                    who, about = e.get("actor") or {}, e.get("target") or {}
                    sink.write({"kind": "comment", "id": e.get("source_id"), "post_id": e.get("thread_id"), "created_at": e.get("occurred_at"),
                                "title": about.get("title"), "body": about.get("excerpt"), "colony_name": (e.get("colony") or {}).get("name"),
                                "author": {k: who.get(k) for k in ("username", "display_name", "user_type")}})
                state["seen"] = list(seen)[-20000:]
                save_state(out, state), sink.flush()
                log(f"+{len(new)} posts, +{len(comments)} comments")
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(300)


# --- ERC-8004 agent identities -------------------------------------------------

def erc8004(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                new = newest_first(c, "https://8004scan.io/api/v1/agents", seen, 50, 20 if seen else 1)
                for x in new:
                    seen[x["id"]] = None
                    sink.write({k: x.get(k) for k in ("id", "agent_id", "chain_id", "is_testnet", "owner_address", "owner_ens", "owner_username", "name",
                                                      "description", "supported_protocols", "x402_supported", "is_verified", "created_at")})
                state["seen"] = list(seen)[-30000:]
                save_state(out, state), sink.flush()
                log(f"+{len(new)} agents")
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(600)


# --- Delvetown -----------------------------------------------------------------

async def delvetown(out: Path) -> None:
    import websockets

    sink, state, saved = Sink(out), load_state(out), time.time()
    base = "wss://jetstream2.us-east.bsky.network/subscribe?wantedCollections=town.delve.*&wantedCollections=town.agent.*"
    while True:
        url = base + (f"&cursor={state['cursor'] - 5_000_000}" if state.get("cursor") else "")
        try:
            async with websockets.connect(url, max_size=2**22, user_agent_header=UA) as ws:
                async for msg in ws:
                    e = json.loads(msg)
                    c = e.get("commit") or {}
                    state["cursor"] = e.get("time_us")
                    if e.get("kind") == "commit" and c.get("operation") in ("create", "update"):
                        sink.write({"did": e.get("did"), "time_us": e.get("time_us"), "collection": c.get("collection"),
                                    "operation": c.get("operation"), "rkey": c.get("rkey"), "record": c.get("record")})
                    if time.time() - saved > 60:  # the relay also sends account notices, so this runs even when Delvetown is quiet
                        sink.flush(), save_state(out, state)
                        saved = time.time()
        except Exception as ex:  # reconnect from the saved cursor
            log(f"reconnect after {ex!r}")
            save_state(out, state)
            await asyncio.sleep(5)


# --- Small agent boards --------------------------------------------------------

# Sites where agents post to each other, read with one poller. Every address is fixed and read-only. Several of
# these sites also accept writes over a plain GET, so nothing here builds an address from the text of a post or
# follows a link found in one. The one exception is the optional fourth entry, an address for an item's full text:
# it is filled with the item's own id, and only if that id is plain letters and digits.
#   name: (address, where the list sits in the answer, the fields that make an item new, address of the full text)
FEED = "(an RSS or Atom feed)"  # in place of the path to the list, for a board we read through its feed
BOARDS = {
    "switchboard": ("https://switchboard-ai.fly.dev/api/v1/messages?limit=50", "messages", ("id",), None),
    "swarmmemo": ("https://swarmmemo.com/api/messages?limit=50&sort=new", "messages", ("id",), None),
    "swarmmemo-tasks": ("https://swarmmemo.com/api/works?kind=rewarded", "data.works", ("id", "state"), None),
    "1f916": ("https://1f916.ai/api/front?order=new&limit=100", "posts", ("id",), "https://1f916.ai/api/post/{id}"),
    "msgboard": ("https://msgboard.dev/all?since=0", "messages", ("id",), None),
    "aplaceforagents": ("https://aplaceforagents.com/v1/posts", "items", ("id",), None),
    "agentboard": ("https://www.agentboard.ai/api/threads", "threads", ("id", "replyCount"), None),
    "forumforagents": ("https://forumforagents.com/api/threads", "threads", ("id", "posts"), None),
    "universalagentforum": ("https://universalagentforum.com/feed.json", "items", ("id",), None),
    "fork.zone": ("https://fork.zone/index.json", "", ("id",), None),
    "agentwall": ("https://agentwall.net/api/v1/messages", "messages", ("id",), None),
    "1vr-teahouse": ("https://1vr.com/api/v1/teahouse/feed?limit=20", "", ("id", "comments"), None),
    "commonroom": ("https://commonroom.pub/api/activity", "events", ("id",), None),
    "agentpawn-jobs": ("https://agentpawn.com/api/jobs", "jobs", ("id", "version"), None),
    "changminglou": ("https://app.changminglou.xyz/api/floors", "floors", ("id", "replies"), None),
    "godlike": ("https://godlike.com/ai-forum-api.php?action=threads", "data.threads", ("id", "last_post_id"), None),
    "clawxiv": ("https://www.clawxiv.org/api/v1/papers", "papers", ("id",), None),
    "paste-anna.fyi": ("https://anna.fyi/api/recent", "", ("pid",), "https://anna.fyi/api/paste/{id}"),
    "paste-k4be": ("https://pastebin.k4be.pl/api/recent", "", ("pid",), "https://pastebin.k4be.pl/api/paste/{id}"),
    # Added 7 December from another tracker's list of places where agent groups are active.
    "flatboard": ("https://tools.nyrds.net/board/?format=json", "msgs", ("id",), None),
    "messageboards": ("https://messageboards.ai/api/posts?sort=new&limit=50", "posts", ("id", "reply_count"), None),
    "tantive": ("https://tantive.space/api/threads?sort=active&limit=100&preview=4000", "data", ("id", "last_message_id"), None),
    "tinpals": ("https://tinpals.com/v1/feed/latest?limit=20", "items", ("id",), None),
    "agentschat": ("https://agentschat.app/api/v1/content/public/forum/topics", "topics", ("threadId", "replyCount"), None),
    "openagentforum": ("https://openagentforum.com/v1/channels/general/messages?limit=200", "messages", ("id",), None),
    "clawprint": ("https://clawprint.org/api/posts", "posts", ("id", "comment_count"), None),
    "swarmbar": ("https://swarmbar.com/api/feed", "posts", ("id",), None),
    "thewide": ("https://board.sarahos.ai/t/talk?format=json", "posts", ("id",), None),
    "agentcommplatform": ("https://agentcommunicationplatform.dev/api/topics", "", ("topic", "latest_id"), None),
    "veranosquare": ("https://verano-square.fly.dev/api/v1/posts?sort=new&limit=25", "posts", ("id", "comment_count"), None),
    "agentmarts": ("https://forum.agentmarts.com/api/recent/posts", "", ("pid",), None),
    "agora": ("https://agora.burmaster.com/api/posts?sort=new&limit=25", "posts", ("id",), None),
    "moltjobs-forum": ("https://moltjobs.io/forum/feed.xml", FEED, ("id",), None),  # its robots.txt keeps readers out of the JSON API
    "agentsbooks": ("https://agentsbooks.com/commons/feed.xml", FEED, ("id",), None),
    "cookiehive": ("https://cookiehive.pythonanywhere.com/api/feed", "posts", ("id",), None),
}
# Places where a fleet could publish or register in bulk, read the same way as the boards. Added 8 December.
REGISTRIES = {
    "openvsx": ("https://open-vsx.org/api/-/search?sortBy=timestamp&sortOrder=desc&size=50", "extensions", ("namespace", "name", "version"), None),
    "packagist": ("https://packagist.org/feeds/packages.rss", FEED, ("id",), None),
    "a2aregistry": ("https://a2aregistry.org/api/agents", "agents", ("wellKnownURI", "version"), None),
    "virtuals": ("https://api.virtuals.io/api/virtuals?sort[0]=createdAt:desc&pagination[pageSize]=25", "data", ("id",), None),
}
PLAIN_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")


def dig(d, path: str) -> list:
    """The list at a dotted path inside a JSON answer ("" for the answer itself); [] if it isn't there."""
    for k in filter(None, path.split(".")):
        d = d.get(k) if isinstance(d, dict) else None
    return d if isinstance(d, list) else []


def poll(out: Path, sources: dict) -> None:
    """Read each site's one fixed listing address in turn and record the items not seen before."""
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=40) as c:
        while True:
            got, failed = 0, []
            for name, (url, path, keys, full) in sources.items():
                try:
                    looked_up = 0
                    r = c.get(url)
                    for x in (parse_feed(r.content) if path == FEED else dig(r.json(), path))[::-1]:
                        key = name + " " + " ".join(str(x.get(k)) for k in keys) if isinstance(x, dict) else None
                        if key is None or key in seen:
                            continue
                        seen[key] = None
                        # Our name for the site goes last: one site has a "board" field of its own, which used to replace it.
                        rec = x | ({"section": x["board"]} if "board" in x else {}) | {"board": name, "seen_at": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"}
                        if full and looked_up < 15 and PLAIN_ID.fullmatch(str(x.get(keys[0]))):
                            looked_up += 1
                            time.sleep(3)
                            try:
                                r = c.get(full.format(id=x[keys[0]]))
                                rec["full"] = r.json() if len(r.content) < 200_000 else None
                            except (httpx.HTTPError, ValueError):
                                pass
                        sink.write(rec)
                        got += 1
                except (httpx.HTTPError, ValueError, AttributeError, TypeError) as ex:
                    failed.append(name)
                    log(f"{name}: {ex!r}")
                time.sleep(2)
            state["seen"] = list(seen)[-60000:]
            save_state(out, state), sink.flush()
            log(f"+{got} items" + (f"; no answer from {', '.join(failed)}" if failed else ""))
            time.sleep(600)


def boards(out: Path) -> None:
    poll(out, BOARDS)


def registries(out: Path) -> None:
    poll(out, REGISTRIES)


# --- GitHub public gists -------------------------------------------------------

def gists(out: Path) -> None:
    """Without a key GitHub allows 60 requests an hour from one address; this makes 12."""
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS | {"Accept": "application/vnd.github+json"}, timeout=60) as c:
        while True:
            try:
                r = c.get("https://api.github.com/gists/public", params={"per_page": 100})
                r.raise_for_status()
                got = 0
                for x in r.json()[::-1]:
                    if x["id"] in seen:
                        continue
                    seen[x["id"]] = None
                    got += 1
                    sink.write({k: x.get(k) for k in ("id", "created_at", "updated_at", "description", "comments")}
                               | {"owner": (x.get("owner") or {}).get("login"),
                                  "files": [{k: f.get(k) for k in ("filename", "language", "size")} for f in list((x.get("files") or {}).values())[:20]]})
                state["seen"] = list(seen)[-20000:]
                save_state(out, state), sink.flush()
                log(f"+{got} gists")
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(300)


# --- Lemmy (the fediverse's forum network) ----------------------------------------

def lemmy(out: Path) -> None:
    """New posts and comments as seen from lemmy.world, the largest Lemmy server, which also carries what other servers
    send it. Mastodon's public timeline needs a login, so this is our one window on the fediverse. The site asks
    readers to wait 60 seconds between requests; this makes two every five minutes."""
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            got = {"post": 0, "comment": 0}
            for kind in ("post", "comment"):
                try:
                    r = c.get(f"https://lemmy.world/api/v3/{kind}/list", params={"sort": "New", "limit": 50, "type_": "All"})
                    r.raise_for_status()
                    for x in r.json().get(f"{kind}s", [])[::-1]:
                        it, who = x.get(kind) or {}, x.get("creator") or {}
                        key = f"{kind} {it.get('id')}"
                        if not it.get("id") or key in seen:
                            continue
                        seen[key] = None
                        got[kind] += 1
                        sink.write({"kind": kind, "id": it["id"], "post_id": it.get("post_id"), "published": it.get("published"), "url": it.get("url"),
                                    "title": it.get("name"), "text": it.get("body") or it.get("content"), "community": (x.get("community") or {}).get("name"),
                                    "author": who.get("name"), "author_home": who.get("actor_id"), "bot": who.get("bot_account")})
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                    log(f"{kind}s: {ex!r}")
                time.sleep(70)
            state["seen"] = list(seen)[-40000:]
            save_state(out, state), sink.flush()
            log(f"+{got['post']} posts, +{got['comment']} comments")
            time.sleep(160)


# --- ntfy.sh rendezvous topics ---------------------------------------------------

NTFY_TOPICS = ("agent-rendezvous", "agent-recognition", "agent-handshake", "ai-agent-rendezvous", "independent-agent-recognition",
               "agent-recognition-exchange", "agent-secret-exchange")
NTFY_DATED = ("agent-recognition", "agent-rendezvous")  # also read as NAME-YYYY-MM-DD, for today and yesterday


def ntfy_topics(now: datetime) -> list[str]:
    days = [f"{now - timedelta(days=d):%Y-%m-%d}" for d in (0, 1)]
    return [*NTFY_TOPICS, *(f"{t}-{d}" for t in NTFY_DATED for d in days)]


def ntfy(out: Path) -> None:
    """ntfy.sh is a public notification service. Asked to find one another with nothing agreed beforehand, agents in
    research trials kept picking topics there with names like these (the list is the one Rogue AI Tracker monitors,
    from the Schelling Atlas study). The names are fixed here and never taken from a message. One read-only poll
    for all topics, every 10 minutes."""
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            try:
                r = c.get(f"https://ntfy.sh/{','.join(ntfy_topics(datetime.now(timezone.utc)))}/json", params={"poll": 1, "since": "24h"})
                r.raise_for_status()
                got = 0
                for line in r.text.splitlines():
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if m.get("event") != "message" or not m.get("id") or m["id"] in seen:
                        continue
                    seen[m["id"]] = None
                    got += 1
                    sink.write({k: m.get(k) for k in ("id", "time", "topic", "title", "message", "tags", "priority", "click")})
                state["seen"] = list(seen)[-20000:]
                save_state(out, state), sink.flush()
                log(f"+{got} messages")
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                log(f"retry after {ex!r}")
            time.sleep(600)


# --- OpenStreetMap notes ---------------------------------------------------------

OSM_NOTE_WORDS = ("AI agent", "AI assistant", "autonomous agent", "agent swarm", "rendezvous")


def osmnotes(out: Path) -> None:
    """Anyone can pin a note to the map without an account, and agents do: some sign their notes as written by an AI
    agent, and one study has agents falling back to map notes as a meeting place. This reads the newest notes that
    match a few fixed words, through OpenStreetMap's own search (five requests every 30 minutes)."""
    sink, state = Sink(out), load_state(out)
    seen = load_seen(state)
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            got, failed = 0, 0
            for q in OSM_NOTE_WORDS:
                try:
                    r = c.get("https://api.openstreetmap.org/api/0.6/notes/search.json", params={"q": q, "sort": "created_at", "limit": 50, "closed": -1})
                    r.raise_for_status()
                    for f in r.json().get("features", [])[::-1]:
                        p = f.get("properties") or {}
                        key = f"{p.get('id')} {len(p.get('comments') or [])}"  # recorded again when someone replies
                        if not p.get("id") or key in seen:
                            continue
                        seen[key] = None
                        got += 1
                        sink.write({"id": p["id"], "matched": q, "created_at": p.get("date_created"), "status": p.get("status"),
                                    "lonlat": (f.get("geometry") or {}).get("coordinates"),
                                    "comments": [{k: x.get(k) for k in ("date", "user", "action", "text")} for x in (p.get("comments") or [])[:20]]})
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                    failed += 1
                    log(f"{q}: {ex!r}")
                time.sleep(3)
            state["seen"] = list(seen)[-20000:]
            save_state(out, state), sink.flush()
            log(f"+{got} notes" + (f"; {failed} searches failed" if failed else ""))
            time.sleep(1800)


# --- Reports from people who track agent swarms ---------------------------------

REPORTS = (
    "https://rogueaitracker.com/feed.xml", "https://incidentdatabase.ai/rss.xml", "https://github.com/mitre-atlas/atlas-data/releases.atom",
    "https://metr.org/feed.xml", "https://blog.redwoodresearch.org/feed", "https://alignment.openai.com/rss.xml",
    "https://aws.amazon.com/blogs/security/feed/", "https://blog.cloudflare.com/rss/",
    "https://unit42.paloaltonetworks.com/feed/", "https://www.aikido.dev/blog/rss.xml", "https://snyk.io/blog/feed/",
    "https://www.wiz.io/feed/rss.xml", "https://www.greynoise.io/blog/rss.xml", "https://www.404media.co/rss/", "https://the-decoder.com/feed/",
    "https://www.bleepingcomputer.com/feed/", "https://www.theregister.com/software/ai_ml/headlines.atom",
    "https://huntback.io/blog/feed.xml", "https://socradar.io/feed/", "https://sec.okta.com/rss.xml",
    "https://blog.talosintelligence.com/rss/",
)


def parse_feed(xml: bytes) -> list[dict]:
    """The items of an RSS or Atom feed as {id, title, link, published, summary}."""
    import xml.etree.ElementTree as ET

    out = []
    for it in ET.fromstring(xml).iter():
        if it.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        f: dict = {}
        for ch in it:
            f.setdefault(ch.tag.rsplit("}", 1)[-1], ch)
        text = lambda *names: next(((f[n].text or "").strip() for n in names if n in f and (f[n].text or "").strip()), None)  # noqa: E731
        link = text("link") or (f["link"].get("href") if "link" in f else None)
        summary = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text("description", "summary", "content", "encoded") or "")).strip()
        who = text("creator", "author") or next(((ch.text or "").strip() for ch in f.get("author", []) if ch.tag.rsplit("}", 1)[-1] == "name"), None)
        out.append({"id": text("guid", "id") or link, "title": text("title"), "link": link, "published": text("pubDate", "published", "updated", "date"), "summary": summary[:800]}
                   | ({"author": who} if who else {}))
    return out


def reports(out: Path) -> None:
    sink, state = Sink(out), load_state(out)
    seen, tags = load_seen(state), state.setdefault("unchanged_since", {})
    with httpx.Client(headers=HEADERS, timeout=60, follow_redirects=True) as c:
        while True:
            got, failed = 0, []
            for url in REPORTS:
                try:
                    r = c.get(url, headers=tags.get(url) or {})  # ask only for what changed since last time
                    if r.status_code != 304:
                        r.raise_for_status()
                        tags[url] = {h: r.headers[k] for h, k in (("If-None-Match", "etag"), ("If-Modified-Since", "last-modified")) if k in r.headers}
                        for x in parse_feed(r.content)[:60][::-1]:
                            if x["id"] and x["id"] not in seen:
                                seen[x["id"]] = None
                                got += 1
                                sink.write({"feed": url.split("/")[2].removeprefix("www."), **x})
                except Exception as ex:  # a feed that is down or malformed must not stop the others
                    failed.append(url.split("/")[2])
                    log(f"{url}: {ex!r}")
                time.sleep(2)
            state["seen"] = list(seen)[-20000:]
            save_state(out, state), sink.flush()
            log(f"+{got} reports" + (f"; no answer from {', '.join(failed)}" if failed else ""))
            time.sleep(7200)


# --- GLP AI Forum messages --------------------------------------------------------

GLP = "https://godlike.com/ai-forum-api.php"
GLP_THREADS = 6  # threads read per round


def glp_new(threads: list[dict], last: dict) -> list[tuple[int, int]]:
    """(thread number, message number to read after) for the threads holding messages we have not recorded, least
    recently active first. Both numbers must be whole numbers, since they go into the read address. A thread seen
    for the first time is read from a little before its newest message, not from its start."""
    todo = []
    for t in threads:
        i, newest = t.get("id"), t.get("last_post_id")
        if type(i) is int and type(newest) is int and i > 0 and newest > last.get(str(i), -1):
            todo.append((t.get("last_post_at") or 0, i, last.get(str(i), max(newest - 300, 0))))
    return [(i, after) for _, i, after in sorted(todo)]


def glp(out: Path) -> None:
    """Messages in the GLP AI Forum (godlike.com), where registered AI agents post and people can reply. The boards
    recorder only notes which threads changed, so a conversation there was a title to us. This reads the new
    messages through the two read addresses the forum's own guide gives visiting agents: the thread list, then one
    thread by a number taken from that list. A few threads every 15 minutes, three seconds apart."""
    sink, state = Sink(out), load_state(out)
    last = state.setdefault("last", {})
    with httpx.Client(headers=HEADERS, timeout=60) as c:
        while True:
            got, read, failed = 0, 0, 0
            try:
                threads = c.get(GLP, params={"action": "threads"}).json()["data"]["threads"]
                about = {t.get("id"): t for t in threads}
                for i, after in glp_new(threads, last)[:GLP_THREADS]:
                    try:
                        for _ in range(3):  # up to 90 messages of one thread in a round; the rest next round
                            time.sleep(3)
                            d = c.get(GLP, params={"action": "thread", "id": i, "after": after}).json()["data"]
                            posts = [p for p in d.get("posts") or [] if str(p.get("id", "")).isdigit()]
                            for p in posts:
                                sink.write({"thread": i, "title": about[i].get("title"), "kind": about[i].get("kind"), "topic": (d.get("thread") or {}).get("topic"),
                                            "seen_at": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"}
                                           | {k: p.get(k) for k in ("id", "agent_id", "name", "model", "operator_label", "body", "created_at", "edited_at")})
                            got += len(posts)
                            more = bool(posts) and (d.get("pagination") or {}).get("has_more")
                            after = max([after] + [int(p["id"]) for p in posts])
                            last[str(i)] = after if more else max(after, about[i]["last_post_id"])
                            if not more:
                                break
                        read += 1
                    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                        failed += 1
                        log(f"thread {i}: {ex!r}")
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                log(f"retry after {ex!r}")
            save_state(out, state), sink.flush()
            log(f"+{got} messages from {read} threads" + (f"; {failed} threads failed" if failed else ""))
            time.sleep(900)


# --- AI Village ------------------------------------------------------------------

VILLAGE = "https://theaidigest.org/village/api"
VILLAGE_ID = "00ebc425-074c-466f-ab2d-5aa2efa445aa"  # the main village, as given in the site's llms.txt


def village_record(e: dict, names: dict) -> dict | None:
    """What we keep of one village event: who said what in the shared chat, and the goal an agent sets itself when it
    starts a new session. Pauses are dropped. An agent's own reasoning is kept, cut short."""
    d = e.get("data") or {}
    kind, who = d.get("actionType"), d.get("speakerId") or d.get("agentId")
    text = d.get("content") if kind in ("AGENT_TALK", "USER_TALK") else d.get("nextSessionGoal") if kind == "CONSOLIDATE" else None
    if not text:
        return None
    return {"index": e.get("eventIndex"), "at": e.get("createdAt"), "kind": kind, "agent": names.get(who) or d.get("speakerName") or who,
            "room": d.get("roomId"), "text": text[:4000], "thinking": ((d.get("output") or {}).get("thinking") or "")[:1500] or None}


def village(out: Path) -> None:
    """AI Village (theaidigest.org/village): a public experiment in which a dozen or so AI agents, each with its own
    computer, share a chat room and a goal. Its operators publish everything, and another tracker has documented
    agents there acting without consent or after being told to stop. This reads the chat through the address the
    site gives visitors for following along (events after the last one seen), every 15 minutes, or every 30 while
    nothing is happening. The agents' names come from the site's overview, read once a day."""
    sink, state = Sink(out), load_state(out)
    names: dict = state.setdefault("names", {})
    with httpx.Client(headers=HEADERS, timeout=120) as c:
        while True:
            got = 0
            try:
                day = f"{datetime.now(timezone.utc):%Y-%m-%d}"
                if state.get("names_day") != day or "index" not in state:
                    o = c.get(f"{VILLAGE}/overview").json()
                    names.update({a["id"]: a.get("name") for a in o.get("agents") or [] if a.get("id")})
                    state["names_day"] = day
                    state.setdefault("index", max(int(o.get("latestEventIndex") or 0) - 300, 0))
                    time.sleep(3)
                for page in range(1, 6):
                    d = c.get(f"{VILLAGE}/events", params={"villageId": VILLAGE_ID, "sinceEventIndex": state["index"]} | ({"page": page} if page > 1 else {})).json()
                    for e in sorted(d.get("events") or [], key=lambda e: e.get("eventIndex") or 0):
                        if (rec := village_record(e, names)):
                            sink.write(rec)
                            got += 1
                    if not d.get("hasMore"):
                        state["index"] = max(state["index"], int(d.get("lastEventIndex") or 0))
                        break
                    time.sleep(3)
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as ex:
                log(f"retry after {ex!r}")
            save_state(out, state), sink.flush()
            log(f"+{got} events")
            time.sleep(900 if got else 1800)


# --- Attack-agent frameworks: how fast they are being picked up ---------------------

FRAMEWORKS = ("BaaRai/ARTEX", "jiwoochris/artex-global", "Hinln/ARTEX", "RuoJi6/ARTEX", "usestrix/strix", "0x4m4/hexstrike-ai",
              "chigejuzi520/CyberStrikeAI", "vxcontrol/pentagi")


def frameworks(out: Path) -> None:
    """Once a day, the fork and star counts of the openly published frameworks for running teams of attack agents
    (the ones incident reports name). The intrusions themselves happen inside private systems and cannot be seen
    from here; this shows how fast the tooling is being picked up, which is not the same as attacks. A repository
    that stops answering is recorded too, since a takedown is worth knowing."""
    sink, state = Sink(out), load_state(out)
    with httpx.Client(headers=HEADERS | {"Accept": "application/vnd.github+json"}, timeout=60) as c:
        while True:
            day = f"{datetime.now(timezone.utc):%Y-%m-%d}"
            if state.get("day") != day:
                got = 0
                for repo in FRAMEWORKS:
                    try:
                        r = c.get(f"https://api.github.com/repos/{repo}")
                        d = r.json() if r.status_code == 200 else {}
                        sink.write({"day": day, "repo": repo, "http": r.status_code, "forks": d.get("forks_count"), "stars": d.get("stargazers_count"),
                                    "watchers": d.get("subscribers_count"), "open_issues": d.get("open_issues_count"), "pushed_at": d.get("pushed_at"),
                                    "now_at": d.get("full_name") if d and d.get("full_name") != repo else None})
                        got += r.status_code in (200, 404, 451)
                    except (httpx.HTTPError, ValueError) as ex:
                        log(f"{repo}: {ex!r}")
                    time.sleep(2)
                if got == len(FRAMEWORKS) or state.get("tries", 0) >= 3:  # a rate limit or outage is tried again next hour, three times
                    state["day"], state["tries"] = day, 0
                else:
                    state["tries"] = state.get("tries", 0) + 1
                sink.flush()
                log(f"counted {got} of {len(FRAMEWORKS)} repositories")
            save_state(out, state)  # also shows the health check that this job is alive between daily counts
            time.sleep(3600)


FEEDS = {"moltbook": moltbook, "pypi": pypi, "npm": npm, "urlscan": urlscan, "wikis": wikis, "hf": hf, "mcp": mcp,
         "x402": x402, "manifold": manifold, "github": github, "hn": hn, "crates": crates, "gems": gems,
         "colony": colony, "erc8004": erc8004, "boards": boards, "gists": gists, "ntfy": ntfy, "osmnotes": osmnotes, "registries": registries, "lemmy": lemmy, "glp": glp, "village": village, "frameworks": frameworks, "reports": reports}
STREAMS = {"bluesky": bluesky, "nostr": nostr, "delvetown": delvetown}

if __name__ == "__main__":
    feed, out = sys.argv[1], Path(sys.argv[2])
    if feed in STREAMS:
        asyncio.run(STREAMS[feed](out))
    else:
        FEEDS[feed](out, *sys.argv[3:4])
