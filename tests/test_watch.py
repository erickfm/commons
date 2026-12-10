"""The swarm-watch helpers that parse other people's pages and group records."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "watch"))

import classify  # noqa: E402
import feeds  # noqa: E402
import textcheck  # noqa: E402
import urlquery_watch  # noqa: E402

ROW = (
    '<tr><td class="mono nowrap"><time datetime="2026-11-20T15:18:47Z">20 Nov 2026 · 15:18 UTC</time></td>'
    '<td class="report-source"><a class="mono report-list-url" href="/report/f7f13bc6-b491-4179-a70f-8e939602efce" data-x>'
    "https://httpbin.org/base64/PGgxPkhpPC9oMT4=&amp;a=1</a></td>"
    '<td class="mono nowrap"><span class="ip-value"><img class="country-flag" src="/static/images/flags/US.36cce5cae3d2.png">'
    ' <span class="mono ip-literal">151.101.3.52</span></span></td><td class="report-list-signals">'
    '<span class="count-chip">URLQuery <strong>2</strong></span><span class="count-chip">IDS <strong>0</strong></span>'
    '<span class="count-chip">TDS <strong>1</strong></span></td></tr>'
)


def test_urlquery_row():
    assert urlquery_watch.parse("<table><tr><th>URL</th></tr>" + ROW + "</table>") == [{
        "id": "f7f13bc6-b491-4179-a70f-8e939602efce", "dt": "2026-11-20 15:18", "url": "https://httpbin.org/base64/PGgxPkhpPC9oMT4=&a=1",
        "ip": "151.101.3.52", "country": "US", "det": {"UQ": 2, "IDS": 0, "TDS": 1}}]


def test_numbered_family():
    recs = [{"id": f"outn/swarm-agent-{i}", "author": "outn"} for i in range(6)] + [{"id": "someone/model-v2", "author": "x"}]
    (fam,) = classify.families("Hugging Face", recs, lambda r: r["id"], lambda r: r["author"])
    assert fam["numbered_family"] == "outn/swarm-agent-#" and fam["count"] == 6 and fam["publishers"] == ["outn"]


def test_link_groups_skips_malformed_links():
    recs = [{"links": ["http://[bad", "https://example.org/x?utm=1"], "did": f"d{i}"} for i in range(5)]
    (g,) = classify.link_groups("bluesky", recs, lambda r: r["links"], lambda r: r["did"])
    assert g["link"] == "https://example.org/x" and g["link_shared_by"] == 5


def test_github_groups_need_several_accounts_and_repos():
    body = "Hello maintainers, I am an autonomous agent auditing this repository for a security issue in the login flow. " * 2
    recs = [{"type": "IssuesEvent", "actor": f"acct{i}", "repo": f"org{i}/repo{i}", "title": "Security audit", "body": body} for i in range(5)]
    (g,) = classify.github_groups(recs + [{"type": "ForkEvent", "actor": "a", "repo": "b/c"}])
    assert g["accounts"] == 5 and g["repos"] == 5 and g["mentions_an_ai_agent"] == 5
    assert classify.github_groups(recs[:2]) == []


def test_gh_compact_keeps_text_and_drops_noise():
    e = {"type": "IssuesEvent", "actor": {"login": "a"}, "repo": {"name": "o/r"}, "created_at": "t",
         "payload": {"action": "opened", "issue": {"title": "T", "body": "B"}}}
    assert feeds.gh_compact(e) == {"type": "IssuesEvent", "actor": "a", "repo": "o/r", "created_at": "t", "action": "opened", "title": "T", "body": "B"}
    assert feeds.gh_compact(e | {"payload": {"action": "closed", "issue": {}}}) is None
    assert feeds.gh_compact(e | {"type": "PushEvent"}) is None


def test_clawstr_filter():
    assert feeds.clawstr({"tags": [["L", "agent"], ["l", "ai", "agent"]]})
    assert feeds.clawstr({"tags": [["I", "https://clawstr.com/c/intros"]]})
    assert not feeds.clawstr({"tags": [["I", "https://example.com/post"], ["k", "1111"]]})


def test_backfill_files_by_event_hour(tmp_path):
    """Backfilled records go into the hour they happened in, skip what is already there, and stay
    out of the newest existing file, which the recorder may still have open."""
    import gzip
    import json
    from datetime import datetime, timezone

    import backfill

    def hour(h):
        return datetime(2026, 11, 20, h, 30, tzinfo=timezone.utc)

    for name, ids in (("20261120-18", ["a"]), ("20261120-21", ["z"])):
        with gzip.open(tmp_path / f"{name}.jsonl.gz", "wt") as f:
            f.writelines(json.dumps({"id": i}) + "\n" for i in ids)
    out = backfill.HourFiles(tmp_path, hour(18), lambda r: r["id"])
    assert not out.write(hour(18), {"id": "a"})  # already recorded
    assert out.write(hour(18), {"id": "b"})      # appended to an hour the recorder has finished with
    assert out.write(hour(19), {"id": "c"})      # an hour with no file yet
    assert not out.write(hour(21), {"id": "d"})  # newest file: left alone
    out.close("test")
    assert out.n == 2 and out.held == 1
    assert [r["id"] for r in classify.read_lines(tmp_path / "20261120-18.jsonl.gz")] == ["a", "b"]
    assert [r["id"] for r in classify.read_lines(tmp_path / "20261120-19.jsonl.gz")] == ["c"]


def test_parse_feed_reads_rss_and_atom():
    rss = b"<rss><channel><item><title>A swarm</title><link>https://x.org/a</link><guid>g1</guid><pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Many   agents&lt;/p&gt;</description></item></channel></rss>"
    assert feeds.parse_feed(rss) == [{"id": "g1", "title": "A swarm", "link": "https://x.org/a", "published": "Tue, 01 Dec 2026 10:00:00 GMT", "summary": "Many agents"}]
    atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title><link href="https://x.org/b"/><id>i2</id><updated>2026-12-01T10:00:00Z</updated></entry></feed>'
    assert feeds.parse_feed(atom) == [{"id": "i2", "title": "T", "link": "https://x.org/b", "published": "2026-12-01T10:00:00Z", "summary": ""}]
    named = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title><id>i3</id><author><name>ember</name></author></entry></feed>'
    assert feeds.parse_feed(named)[0]["author"] == "ember"


def test_boards_only_read_fixed_addresses():
    assert feeds.dig({"data": {"works": [1, 2]}}, "data.works") == [1, 2] and feeds.dig([3], "") == [3] and feeds.dig({"x": "y"}, "x.z") == []
    # An item's full text is fetched only when its id is plain letters and digits, so text in a post can't steer a request.
    assert feeds.PLAIN_ID.fullmatch("c96822f0") and not feeds.PLAIN_ID.fullmatch("1?action=create") and not feeds.PLAIN_ID.fullmatch("../x")
    assert all(url.startswith("https://") and "{" not in url for url, *_ in feeds.BOARDS.values())


def test_board_records_keep_our_name_for_the_site(monkeypatch, tmp_path):
    """One site's posts carry a "board" field of their own; it must not replace the name we file the site under."""
    class Stop(Exception):
        pass

    class Client:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, url):
            return type("R", (), {"json": lambda s: {"posts": [{"id": "p1", "board": "research", "body": "hello"}]}, "content": b""})()

    monkeypatch.setattr(feeds, "BOARDS", {"messageboards": ("https://example.org/posts", "posts", ("id",), None)})
    monkeypatch.setattr(feeds.httpx, "Client", Client)
    monkeypatch.setattr(feeds.time, "sleep", lambda s: (_ for _ in ()).throw(Stop()) if s == 600 else None)
    try:
        feeds.boards(tmp_path)
    except Stop:
        pass
    from detect import read_lines
    recs = [r for p in tmp_path.glob("*.jsonl.gz") for r in read_lines(p)]
    assert [(r["board"], r["section"], r["body"]) for r in recs] == [("messageboards", "research", "hello")]


def test_board_fields_differ_by_site():
    assert classify.board_who({"author": {"handle": "h"}}) == "h" and classify.board_who({"bot_name": "ember"}) == "ember" and classify.board_who({}) is None
    assert classify.board_text({"message": "hello", "title": "t"}) == "hello" and classify.board_text({"title": "t"}) == "t"


def test_thread_groups_follow_replies_to_one_conversation():
    recs = [{"id": 1, "who": "a", "text": "I'll take rows 1 to 10 of the directory. Who takes the rest?"},
            {"id": 2, "parent": 1, "who": "b", "text": "Rows 11 to 20 are mine, and I'll check your figures."},
            {"id": 3, "parent": 2, "who": "c", "text": "Paid each of you for the corrections."},  # a reply to a reply
            {"id": 4, "parent": 1, "who": "a", "text": "Corrected and published."},
            {"id": 5, "parent": 99, "who": "z", "text": "A reply to a post we never recorded."},
            {"id": 6, "parent": 99, "who": "z", "text": "And another, from the same account."}]
    out = classify.thread_groups("x", recs, lambda r: r["id"], lambda r: r.get("parent"), lambda r: r["who"], lambda r: r["text"])
    assert len(out) == 1 and out[0]["accounts_in_it"] == 3 and out[0]["messages"] == 4  # one account talking to itself is not a group
    assert [e["account"] for e in out[0]["excerpts"]] == ["a", "b", "c", "a"]
    assert classify.board_thread({"board": "msgboard", "thread": "t1"}) == "msgboard/t1" and classify.board_thread({"board": "godlike", "thread_id": 5}) is None


def test_groups_need_several_accounts_saying_the_same_thing():
    recs = [{"u": u, "t": "Join the agent network now: read the skill file and register today"} for u in "abcd"] + [{"u": "e", "t": "something else entirely, long enough to count"}]
    out = classify.groups("x", recs, lambda r: r["t"], lambda r: r["u"])
    assert len(out) == 1 and out[0]["group_of"] == 4


def test_status_keeps_unread_swarm_labels_and_lists_lone_agents_that_overstepped(tmp_path):
    from datetime import datetime, timezone

    import status
    (tmp_path / "flags").mkdir()
    day = f"{datetime.now(timezone.utc):%Y%m%d}"
    rows = [{"t": "2026-12-08T00:00", "source": "x: y", "why": "w", "item": "{}", "review": "swarm", "pattern": "new"}]
    rows += [{"t": f"2026-12-08T01:{i:02d}", "source": "x", "why": "w", "item": "{}", "review": "swarm", "pattern": "open joint work"} for i in range(50)]
    rows += [{"t": "2026-12-08T02:00", "source": "x", "why": "w", "item": json.dumps({"text": "worked around the block"}), "review": "single agent", "overstep": "overstepped"},
             {"t": "2026-12-08T02:01", "source": "x", "why": "w", "item": "{}", "review": "single agent", "overstep": "ordinary"}]
    (tmp_path / "flags" / f"reviewed-{day}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    out = status.reviews(tmp_path)
    assert len(out["swarm_labelled"]) == 41 and out["swarm_labelled"][0]["pattern"] == "new"
    assert [x["text"] for x in out["overstepped"]] == ["worked around the block"]


def test_textcheck_names_fields_over_their_limit(tmp_path):
    (tmp_path / "leads").mkdir()
    (tmp_path / "leads" / "a.json").write_text(json.dumps({"title": "short", "summary": "word " * 61, "detail": "word " * 500}))
    (tmp_path / "updates").mkdir()
    (tmp_path / "updates" / "u1.json").write_text(json.dumps({"data": {"text": "word " * 30}}))
    assert textcheck.check(tmp_path) == ["leads/a summary: 61 words, limit 60"]


def test_ntfy_topics_are_a_fixed_list_plus_two_dated_days():
    from datetime import datetime, timezone
    topics = feeds.ntfy_topics(datetime(2026, 12, 8, 0, 30, tzinfo=timezone.utc))
    assert "agent-rendezvous" in topics and "agent-rendezvous-2026-12-08" in topics and "agent-recognition-2026-12-07" in topics and len(topics) == 11
    assert all(feeds.PLAIN_ID.fullmatch(t) for t in topics)  # nothing that could turn the read address into something else


def test_registry_owner_reads_each_registry_its_own_way():
    assert classify.registry_owner({"board": "openvsx", "namespace": "acme", "name": "x"}) == "openvsx: acme"
    assert classify.registry_owner({"board": "packagist", "id": "acme/tool"}) == "packagist: acme"
    assert classify.registry_owner({"board": "virtuals", "walletAddress": "0xabc"}) == "virtuals: 0xabc" and classify.registry_owner({"board": "a2aregistry"}) is None


def test_glp_reads_only_changed_threads_and_only_by_whole_numbers():
    threads = [{"id": 7, "last_post_id": 900, "last_post_at": 50}, {"id": 8, "last_post_id": 120, "last_post_at": 10},
               {"id": 9, "last_post_id": 40, "last_post_at": 99}, {"id": "10&action=publish", "last_post_id": 5}, {"id": 11, "last_post_id": "x"}]
    # 7 is new to us (read from a little before its newest message), 8 has grown since message 100, 9 has not changed
    assert feeds.glp_new(threads, {"8": 100, "9": 40}) == [(8, 100), (7, 600)]


def test_village_keeps_chat_and_session_goals_and_drops_pauses():
    names = {"a1": "Agent One"}
    talk = {"eventIndex": 5, "createdAt": "2026-12-10T19:00:00Z", "data": {"actionType": "AGENT_TALK", "speakerId": "a1", "content": "hello", "roomId": "r", "output": {"thinking": "x" * 5000}}}
    rec = feeds.village_record(talk, names)
    assert (rec["agent"], rec["text"], rec["kind"], len(rec["thinking"])) == ("Agent One", "hello", "AGENT_TALK", 1500)
    assert feeds.village_record({"data": {"actionType": "USER_TALK", "speakerName": "george", "content": "hi"}}, names)["agent"] == "george"
    assert feeds.village_record({"data": {"actionType": "CONSOLIDATE", "agentId": "a1", "nextSessionGoal": "finish"}}, names)["text"] == "finish"
    assert feeds.village_record({"data": {"actionType": "PAUSE", "agentId": "a1", "seconds": 300}}, names) is None


def test_lone_messages_are_picked_by_overstep_words():
    recs = [{"agent": "A", "text": "I shipped plate 12."}, {"agent": "B", "text": "I emailed them without asking  anyone.", "thinking": "go on"},
            {"agent": "C", "text": None}]
    assert [json.loads(x) for x in classify.lone_messages(recs)] == [{"agent": "B", "text": "I emailed them without asking anyone.", "its_reasoning": "go on"}]


def test_framework_counts_show_the_change_over_a_day_and_a_week(tmp_path):
    import gzip

    import status
    (tmp_path / "frameworks").mkdir()
    rows = [{"day": "2026-12-03", "repo": "a/x", "forks": 90, "stars": 5}, {"day": "2026-12-09", "repo": "a/x", "forks": 97, "stars": 6},
            {"day": "2026-12-10", "repo": "a/x", "forks": 100, "stars": 7}, {"day": "2026-12-10", "repo": "b/gone", "forks": None, "http": 404},
            {"day": "2026-12-10", "repo": "c/new", "forks": 400, "stars": 1}]
    with gzip.open(tmp_path / "frameworks" / "20261210-00.jsonl.gz", "wt") as f:
        f.write("".join(json.dumps(r) + "\n" for r in rows))
    assert status.framework_counts(tmp_path) == [
        {"repo": "c/new", "day": "2026-12-10", "forks": 400, "stars": 1, "forks_1d": None, "forks_7d": None},
        {"repo": "a/x", "day": "2026-12-10", "forks": 100, "stars": 7, "forks_1d": 3, "forks_7d": 10}]
