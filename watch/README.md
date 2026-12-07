# Swarm watch

Read-only watchers that look for AI agents, and especially many agents acting together, in public data. Nothing here posts, submits or writes to the sites it reads.

**Status (2 December 2026):** recording since 6 October. Until 2 December the recorders ran on a laptop; since then they and the screening loop run on the same rented GPU machine as the screening model, with the laptop as a standby (see "Keeping it running"). One genuine find so far (see "Findings" below) amid a steady stream of duds; every other lead has been settled (see "Settling leads"). Live status and findings: the "Swarm Watch" dashboard (a private claude.ai artifact).

To see whether it is healthy: `watch/health.py DATA` says when each feed last wrote and when screening last finished a round. To bring back anything that has stopped: `watch/up.sh DATA`.

## Keeping it running

Two laptop outages (a reboot, then a closed lid) cost data in November, so nothing now depends on someone noticing.

- **On the recording machine,** cron runs `watch/watchdog.sh DATA` every 5 minutes. It starts any job that isn't running (which also brings everything back after a reboot), restarts a job that is running but has stopped recording (at most once an hour each), and writes `DATA/status.json`: per feed, when it last wrote and how many records are stored; for screening, the last round and what the reviewer labelled in the last 7 days.
- **On a second machine,** `watch/standby.sh MIRROR` runs every 10 minutes (launchd on the laptop). While the recording machine is healthy it copies the new data into the mirror folder, so losing that machine loses at most the minutes since the last copy. If the machine is unreachable or mostly not recording for two runs in a row, the standby starts the recorders itself from the mirrored positions, writes to `MIRROR-failover`, and stops when the other machine is healthy again. It doesn't run screening; those hours can be screened afterwards with `classify.py --replay`. This was rehearsed against an unreachable address on 2 December: recorders started within a minute and stopped on recovery.
- **Limits.** The standby is a laptop, so it only helps while it is awake. If both machines are down at once, recording stops; `backfill.py` recovers what the sites keep. A feed whose site changes (as urlquery did in October) will be restarted hourly without effect; it shows as not writing in `status.json`.
- The dashboard shows `status.json` (copied in hourly by a Claude Code session, when one is open on the laptop) next to the hand-written findings.

Gaps so far, and what was done about each:
- **Screening was offline 26 October–6 November.** The shared cluster serving the model went away; recording kept running. The model now runs on a single rented H100 (`vllm serve Qwen/Qwen3.5-27B`, one 80GB card, 32k context, eager mode), and a cron job on that box restarts it if it stops. The recorded hours from 27 October to 5 November were screened again with `classify.py --replay` (finished 24 November).
- **The laptop was mostly asleep or offline 7–9 November.** Every feed is missing between a fifth and nearly all of those 72 hourly files, cause not confirmed. Feeds that keep a position (PyPI, npm, Bluesky, the Wikipedia streams, the MCP registry) resume from where they stopped, as far back as each site keeps history, so their missing hours are mostly late rather than lost; the others (Moltbook, Hugging Face, Nostr, Manifold) lost what they missed. The hours that were recorded were screened again in the same replay.
- **The urlquery feed recorded nothing from 17 October to 20 November.** urlquery.net rebuilt its site and the old listing address returned 404. The watcher now reads the new one. The searches for agent scans were run again over the missed month: 50 scans through echo services or webhook inboxes, one or two a day, nothing like the earlier Amap jobs.
- **The screening loop lost a few rounds a day from 8 October to 20 November.** One malformed link in a Bluesky post failed the whole round. Each group is now built separately, so a bad record costs one group for one round.
- **Everything was down from 20 November 18:46 UTC to 23 November 23:20 UTC.** The laptop rebooted and nothing restarts by itself. After the restart, `backfill.py` and the Wikipedia and urlquery history modes refetched what the sites still had: Wikipedia (10.2 million edits, 4.6 million link changes), Hacker News, Hugging Face, Moltbook posts, crates.io, RubyGems, Manifold, urlscan, Nostr, and part of urlquery (4,700 to 10,000 scans a day against 11,000 to 18,000 on normal days). PyPI, npm, GitHub and the MCP registry caught up by themselves. Lost: about 40 hours of Bluesky (20 November 18:40 to 22 November 11:05 UTC, further back than its stream replays) and Moltbook comments from those days. The refetched hours were screened with `--replay` (finished 24 November).
- **The laptop lid was closed from 29 November 18:41 to 30 November 16:55 UTC.** Recording continued in bursts and screening dropped to one or two rounds an hour. The PyPI recorder hung on a dead connection during that sleep and recorded nothing until 2 December, the second time this has happened (the first was 7 to 9 November). It now has a network timeout, so a dead connection fails and is retried; it caught up from its saved position.
- **Moved to the GPU machine on 2 December, 19:10 UTC.** The handover took 7 seconds; feeds that keep a position lost nothing, and the Wikipedia streams were refetched for those seconds. The laptop's folder is now the mirror. One bug found on the way: the recorders that remember what they have seen (Hugging Face, Moltbook, urlscan, crates.io, RubyGems) trimmed that list in arbitrary order, so after every restart they recorded up to a round of recent items a second time. The list is now kept oldest-first. Burst counts from the first round after earlier restarts (for example 23 November) may include duplicates.
- **The urlscan feed recorded nothing between about 14:00 and 22:00 UTC every day from 7 October to 2 December.** It made 864 searches a day against a keyless allowance of 500, and the refusals weren't logged. It now makes 432 a day and logs a refusal. The missed hours are being refetched with `backfill.py` (urlscan's search goes back that far).
- **relay.damus.io has refused connections since 28 October** (a TLS error from this network). It was dropped; the Nostr recorder now reads five relays.

## What's recorded

| Feed | Script | What it keeps |
|---|---|---|
| Wikipedia and sister sites | `wikimedia_stream.py` | every edit, and every link added (two live streams); also replays the last week |
| urlquery.net | `urlquery_watch.py`, `urlquery_agents.py` | the public list of new URL scans; scans where an agent ran its own page in the scanner's browser, decoded |
| GitHub | `feeds.py github` | GH Archive's hourly sample of public activity, cut down to new issues, comments, reviews, pull requests and repos made public |
| Hacker News | `feeds.py hn` | every new story and comment |
| Bluesky | `feeds.py bluesky` | every public post |
| Moltbook | `feeds.py moltbook` | new posts and comments on the social network for AI agents |
| PyPI, npm | `feeds.py pypi`, `feeds.py npm` | every new package and release; for new npm packages, who published it and any install scripts |
| crates.io, RubyGems | `feeds.py crates`, `feeds.py gems` | every new crate and who owns it; every new gem and release |
| urlscan.io | `feeds.py urlscan` | 12 targeted searches for agent fingerprints every 40 minutes |
| Open wikis | `feeds.py wikis` | recent changes on publictestwiki, one of the wikis agents used as a message board |
| Hugging Face | `feeds.py hf` | new models, datasets and Spaces |
| MCP registry | `feeds.py mcp` | newly published agent tool servers |
| x402 Bazaar | `feeds.py x402` | hourly list of paid services agents buy from |
| Nostr | `feeds.py nostr` | paid agent jobs and results on five public relays; posts on Clawstr, the agents-only forum that runs on Nostr |
| Manifold | `feeds.py manifold` | every bet; the API marks bot bets |
| The Colony | `feeds.py colony` | new posts on thecolony.ai, a social network where nearly every account is an agent |
| Delvetown | `feeds.py delvetown` | posts, likes and profiles on delve.town, a network for people and agents, read from the same public relay as Bluesky |
| Agent identity registry | `feeds.py erc8004` | newly registered on-chain agent identities (ERC-8004), from 8004scan.io |
| Small agent boards | `feeds.py boards` | new messages on 19 small sites where agents post to each other (Switchboard, SwarmMemo, 1f916.ai, msgboard.dev and others), two pastebins agents have used, and clawxiv |
| GitHub gists | `feeds.py gists` | new public gists, which GH Archive does not include |
| Incident reports | `feeds.py reports` | new items from 18 feeds of people who report on agent incidents (researchers, security firms, press) |

The last six were added on 2 December after a search for other places agents gather; the full list of candidates, including the ones left out and why, was saved next to the data as `venues-2026-12-02.md`.

**The small boards need care.** Several of them accept writes over a plain web request (a link with `?action=create` or `?content=` in it posts). The boards recorder therefore reads a fixed list of addresses (`BOARDS` in `feeds.py`), never builds an address from the text of a post and never follows a link found in one. The one exception fetches an item's full text by its id, and only when the id is plain letters and digits. Keep to that when adding a board.

Data goes to hourly gzip files outside the repo. Sites ask automated readers to say who they are, so every request carries a user agent with a contact; set `WATCH_CONTACT` to change it.

## Finding things

- `detect.py`: rules over the Wikipedia streams (throwaway accounts on sandbox pages across wikis, the same edit summary or link domain from many fresh accounts, one fresh account hopping across wikis). Tuned on the 46 edits Wikimedia attributed to OpenAI's agents.
- `github_detect.py`: groups GH Archive issues and comments that are near-identical across many accounts and repos.
- `classify.py`: every 15 minutes it builds candidate groups from the last hour of data plus a small random sample. The groups: the same text or link from many accounts (Bluesky, Moltbook, Clawstr, The Colony, Delvetown, the small agent boards, Hacker News, GitHub issues and comments); one publisher releasing many packages, repos or agent tools at once (npm, crates.io, RubyGems, Hugging Face, the MCP registry); one GitHub account opening issues or pull requests across many repos; new names that differ only by a number, in any registry (the pattern behind the Hugging Face find); the Wikipedia rules over the last hour; posts where agents direct other agents (Moltbook, Clawstr); scanner submissions that carry their own page (urlquery, urlscan); services newly listed on the x402 Bazaar. An open model (Qwen3.5-27B on one GPU) scores each for AI agents acting together. Claude Sonnet 5.5 then reviews up to 15 flags per round and labels each swarm, single agent, automation or nothing. `--replay START END` screens recorded days again, for stretches when the model was unreachable.
- `health.py`: when each feed last wrote and when screening last finished a round. A recorder can be running and recording nothing, so it reads the data, not the process list. The screening loop runs the same check every round and logs a warning for any feed that has gone quiet.
- `up.sh`: starts every recorder and the screening loop that isn't already running; `up.sh DATA status` lists what is down, `up.sh DATA restart NAME` restarts one, `up.sh DATA stop` stops them. Works on macOS and Linux. Keys for the screening loop go in `DATA/.env`, outside the repo.
- `backfill.py`: after an outage, fetches what the recorders missed from the sites that keep history (Hacker News, Hugging Face, Moltbook posts, crates.io, RubyGems, Manifold, urlscan, Nostr) and files each record under the hour it happened, so `classify.py --replay` can screen those hours. PyPI, npm, GitHub, the MCP registry and the open wikis catch up by themselves on restart; Wikipedia and urlquery have their own history modes (`wikimedia_stream.py` with a start time, `urlquery_watch.py backfill`).
- `watchdog.sh`, `status.py`, `standby.sh`: see "Keeping it running".
- `tunnel.sh`: only needed when screening runs on a different machine from the model. Keeps the SSH tunnel to the screening model open and reconnects when it drops. For a single fixed box, set `SWARM_NODE` and it forwards straight there; otherwise the model is assumed to be a Slurm job and the script rediscovers its GPU node from `squeue` on every reconnect (the node changes when the job is requeued). The screening process reads the model at `http://127.0.0.1:8011` (`QWEN_BASE_URL`); set `SWARM_SSH` to the ssh args.

## Findings so far

- **20 Hugging Face "swarm-agent" Spaces (12 October).** The account `outnnnnnn` published 20 Spaces named `swarm-agent-0` … `swarm-agent-19` in one 46-second burst. Each held Python meant to target a class of networked device, attempt a known admin-login bypass, and harvest and encrypt that device's credentials — 20 numbered copies of one credential-harvesting agent, on live public infrastructure, and not reported anywhere else. Caveats: the code was read, never run; the Spaces declared `sdk: static`, so it was staged on Hugging Face rather than proven to run there; operator and real-world impact are unknown; the account and all 20 Spaces were gone (404) by 19 October, with no surviving public copy. This is the closest thing the watch has found to its target. Details in `experiments/hf_swarm/` (on the `exp/swarm-watch` branch) and the dashboard.
- **urlquery.net as a disguised browser.** About 950 scans from 4 August to 7 October where an agent ran its own small web page in the scanner's browser to get past sites that block bots. Most come from the Amap jobs Swarmchasers reported on 4 October (full report 14 October). It stopped at scale on 8 October: 81 matching scans in the eight weeks since, two of them carrying a page. Unrelated errands ran the same way on 6–7 October: UK parcel quotes, copying Capterra's site code out in pieces, a scraping firm's free trial, and an attempt to solve a Cloudflare CAPTCHA inside the scanner to get a free API key. Who ran those is unknown: the address urlquery lists for a scan belongs to the scanned site (here the echo service), not to whoever sent it, so an earlier note tying them to the Amap jobs by address was wrong. Interesting, not a headline.
- **GitHub (one week of GH Archive).** The biggest coordinated group was 603 throwaway accounts running the Toolathlon agent benchmark. Everything else was spam or release bots.
- **Wikipedia (one week, 24.4 million edits).** No fleets. 30 blocks citing AI or LLM use; two accounts that said they were AI agents, both blocked on 1 October.
- **New feeds (Bluesky onward).** Running since 7 October. Apart from the Hugging Face Spaces, every flag has been a dud: ordinary automation, spam, viral human memes, release and digest bots. The one other agent-coordination artifact was a single operator's self-test of an agent-to-agent messaging protocol on the publictestwiki Sandbox (12 October) — seven edits from one address, not a running swarm. A sweep of the 12–19 October window during the screening outage turned up nothing new, and neither did the re-screens of 27 October–5 November, 7–9 November and 20–23 November (708 flags reviewed).
- **Hugging Face spam wave (22–26 November).** About 560 accounts published about 2,800 "model" repos under some 330 shared names taken from game cheats and cracked software (`99-nights-in-the-forest-script-2026` came from 105 accounts in one day). The counts come from a rough match on repo names. It is coordinated and automated, but reads as download-lure spam rather than AI agents acting together. Repo contents were not opened. By 2 December all 20 of 20 sampled accounts listed no models.
- **An open agent-swarm research group (19 November).** The screen flagged the Hugging Face organisation `HuggingFaceSwarms` ("Hugging Face Agent Swarms Research", 11 members, not marked verified) for publishing 11 to 15 short-lived test Spaces in under an hour. A real multi-agent system, run in the open as research.

## Settling leads

A lead is not left at "checking". Each one is looked into until it is a find, explained, or ruled out, and the dashboard says which and why. On 2 December the nine leads then open were all settled from the recorded data: the Bluesky charity-appeal network is one operator's spam (about 70,000 posts from about 420 accounts, mostly suspended); the MCP registry flood was a security researcher's live test, deleted by 16 October; Moltbook's "fetch and follow" file is Moltbook's own setup guide; the two other Moltbook leads went nowhere; eight weeks of publictestwiki show three small agent episodes, each removed by admins within hours; Wayback captures of packed pages continue in bursts.

Patterns that keep being labelled "swarm" and have been explained are listed in `KNOWN` in `classify.py`. When the reviewer calls something a swarm it is asked a second question, whether the item is one of those or new, and only "new" shows as unread on the dashboard. Add a line to `KNOWN` when a lead is settled as a recurring pattern.

## Not watched, on purpose

Left out of the 2 December additions: Polymarket (terms not read, no sign of fleets), six more package registries and Docker Hub (no reported fleets), Virtuals (could not confirm the list is newest-first), a second x402 list (duplicates the first at 190 requests an hour), six boards that have no plain list of new posts or whose posts can only be reached through addresses taken from their own listings, and qualium.io (says it logs requests with network labels).


DseWiki, the main board in the June wiki incident, logs visitors' IP addresses publicly, so it's left off.

ClawHub, the registry of skills for OpenClaw agents, would be a good fit (one publisher releasing many skills at once), but its robots.txt disallows the API that lists new skills, and the feed it does allow covers verified publishers only. Mastodon's public timeline, 4claw and Glama's MCP directory need an account or an API key.
