from datetime import datetime, timedelta, timezone

import feedparser
import pytest

from curated_news.catalog import Catalog, load_catalog
from curated_news.compose.telegram_html import compose_digest
from curated_news.db.connection import connect
from curated_news.deliver.telegram import MAX_LEN, TelegramError
from curated_news.delivery_service import send_digest
from curated_news.ingest.normalize import canonical_url, normalize_entry, url_hash
from curated_news.ingest.runner import sync_sources
from curated_news.ranking.select import (
    NO_TIER, Digest, build_digest, cluster_stories, load_candidates, match_signals, select_digest,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>  Critical &amp; urgent   RCE </title><link>https://x.com/a/?utm_source=z&amp;id=1#frag</link>
<description>&lt;p&gt;Hello &lt;b&gt;world&lt;/b&gt;&lt;/p&gt;</description>
<pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title></title><link>https://x.com/empty</link></item>
<item><title>No link</title></item>
</channel></rss>"""


def make_catalog(**digest_over) -> Catalog:
    return Catalog.model_validate({
        "categories": {
            "a": {"label": "A", "weight": 10, "cap": 4, "min_score": 1, "emoji": "A"},
            "b": {"label": "B", "weight": 5, "cap": 3, "min_score": 1, "emoji": "B"},
        },
        "signals": [
            {"label": "Exploited", "emoji": "X", "tier": 1, "boost": 8, "terms": ["actively exploited"]},
            {"label": "Launch", "tier": 3, "boost": 3, "terms": ["launch"], "only_in": ["b"]},
        ],
        "digest": digest_over,
        "sources": [{"id": "s1", "name": "S1", "url": "http://x/1", "category": "a"},
                    {"id": "s2", "name": "S2", "url": "http://x/2", "category": "a"},
                    {"id": "s3", "name": "S3", "url": "http://x/3", "category": "b"}],
    })


def make_db(catalog):
    conn = connect(":memory:")  # type: ignore[arg-type]
    sync_sources(conn, catalog)
    return conn


def add(conn, i, source, title, hours_old=1, summary=""):
    pub = (NOW - timedelta(hours=hours_old)).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO articles (source_id,url,url_hash,title,summary,published_at,fetched_at) VALUES (?,?,?,?,?,?,?)",
        (source, f"https://x/{i}", f"h{i}", title, summary, pub, pub),
    )
    conn.commit()


@pytest.fixture(autouse=True)
def _site_tmp(tmp_path, monkeypatch):
    """Sending writes the Mini App JSON; never touch the real site/ during tests."""
    monkeypatch.setattr("curated_news.export.SITE_DIR", tmp_path / "site")
    return tmp_path / "site"


class FakeClient:
    def __init__(self, fail_first=False):
        self.sent, self.photos, self.fail_first, self.markups = [], 0, fail_first, []

    def send_message(self, chat_id, text, parse_mode="HTML", reply_markup=None):
        if self.fail_first:
            self.fail_first = False
            raise TelegramError("boom")
        self.sent.append(text)
        self.markups.append(reply_markup)
        return {"message_id": len(self.sent)}

    def send_photo(self, chat_id, png, caption="", parse_mode="HTML", reply_markup=None):
        self.photos += 1
        self.markups.append(reply_markup)
        return {"message_id": 0}


# ---------------------------------------------------------------- config & ingest
def test_real_catalog_is_valid():
    cat = load_catalog()
    assert len(cat.sources) >= 50 and {"cve", "ransomware", "ai_news", "ai_sec"} <= set(cat.categories)
    assert all(s.category in cat.categories for s in cat.sources)


def test_canonical_url_strips_tracking():
    assert canonical_url("https://X.com/a/?utm_source=z&id=1#f") == "https://x.com/a?id=1"
    assert url_hash("https://x.com/a/?utm_x=1") == url_hash("https://x.com/a")


def test_normalize_skips_junk_and_cleans():
    arts = [a for a in (normalize_entry(e, NOW) for e in feedparser.parse(RSS).entries) if a]
    assert len(arts) == 1
    a = arts[0]
    assert (a.title, a.summary, a.url) == ("Critical & urgent RCE", "Hello world", "https://x.com/a?id=1")
    assert a.published_at == datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- signals
def test_signal_word_boundary_and_scope():
    cat = make_catalog()
    points, hits = match_signals("Bug is actively exploited", cat, "a")
    assert points == 8 and hits[0].label == "Exploited"
    assert match_signals("preactively exploitedx", cat, "a")[0] == 0           # word boundary
    assert match_signals("Rocket launch today", cat, "a")[0] == 0               # scoped to b only
    assert match_signals("Rocket launch today", cat, "b")[0] == 3


# ---------------------------------------------------------------- clustering & selection
def test_cluster_merges_same_story_and_boosts_coverage():
    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "Apache fixes critical flaw in Tomcat server")
    add(conn, 2, "s2", "Apache patches critical Tomcat server flaw")
    add(conn, 3, "s1", "Totally unrelated story about routers")
    stories = cluster_stories(load_candidates(conn, cat, NOW, 36), cat)
    assert len(stories) == 2
    merged = next(s for s in stories if len(s.source_ids) == 2)
    assert merged.score > merged.lead.score  # multi-source coverage ranks higher


def test_cve_ids_decide_merging():
    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "CVE-2026-0001 - Foo router command injection flaw")
    add(conn, 2, "s2", "CVE-2026-0002 - Foo router command injection flaw")  # same template, other CVE
    add(conn, 3, "s1", "CVE-2026-0003 - Bar widget overflow", summary="")
    add(conn, 4, "s2", "Attackers hit Bar widget through CVE-2026-0003 overflow")
    stories = cluster_stories(load_candidates(conn, cat, NOW, 36), cat)
    assert len(stories) == 3  # 0001 and 0002 stay apart; the two 0003 reports merge


def test_must_read_is_diverse_and_signal_driven():
    cat = make_catalog(must_read=5, must_read_per_category=2)
    conn = make_db(cat)
    add(conn, 1, "s1", "Alpha vendor bug actively exploited")      # boosted
    add(conn, 2, "s2", "Bravo quarterly security report released")
    add(conn, 3, "s1", "Charlie firmware update notes published")
    add(conn, 4, "s3", "Delta rocket launch window announced")
    d = build_digest(conn, cat, NOW, 36)
    assert d.must_read[0].lead.title.startswith("Alpha")
    assert sum(s.lead.category == "a" for s in d.must_read) <= 2
    assert any(s.lead.category == "b" for s in d.must_read)


def test_urgent_stories_claim_must_read_slots_before_higher_scores():
    cat = make_catalog(must_read=2, must_read_urgent=1)
    conn = make_db(cat)
    add(conn, 1, "s1", "Alpha quarterly security report released")
    add(conn, 2, "s2", "Bravo vendor firmware notes published")
    add(conn, 3, "s3", "Charlie bug actively exploited", hours_old=30)
    stories = cluster_stories(load_candidates(conn, cat, NOW, 36), cat)
    urgent = next(s for s in stories if s.tier == 1)
    assert urgent.score < min(s.score for s in stories if s.tier != 1)
    d = select_digest(stories, cat)
    assert [s.lead.article_id for s in d.must_read] == [3, 1]  # urgent leads, the best of the rest fills


def test_title_only_signals_ignore_the_summary():
    cat = make_catalog()
    cat.signals.append(cat.signals[0].model_copy(update={"label": "Breach", "tier": 2, "boost": 3, "terms": ["breach"], "title_only": True}))
    conn = make_db(cat)
    add(conn, 1, "s1", "Court orders treatment for activist", summary="The ruling follows a breach of probation.")
    add(conn, 2, "s2", "Retailer discloses breach of loyalty database")
    reasons = {c.article_id: c.reasons for c in load_candidates(conn, cat, NOW, 36)}
    assert reasons == {1: (), 2: ("Breach",)}


def test_same_event_in_different_words_merges_but_shared_jargon_does_not():
    from curated_news.ranking.select import merge_same_events

    cat = make_catalog()
    conn = make_db(cat)
    titles = [
        "Tata Sons board backs listing; Noel opposes resolution in marathon meeting",
        "Tata Chemicals, Tata Motors, Tata Power shares in focus after Tata Sons board approves listing plans",
        "Chip startup Nuvacore raises more than $200 million at $2.2 billion valuation to build new CPU",
        "Next-gen CPU startup Nuvacore hits $2.2B valuation",
        "Critical RabbitMQ OAuth2 Flaw Could Grant Admin Access Without Credentials",
        "Critical RubyGems Flaw Could Have Let Any Gem Publisher Run Code on the Registry",
        "Texas blue wave threatens Elon Musk's SpaceX expansion",
        "Elon Musk confirms Google interest in more SpaceX AI computing",
        "easyDNS data breach exposes customer personal info, AWS keys",
        "Boston Scientific data breach exposes 177,000 people",
        "TMC Transformers' Rs 550 crore IPO to open on December 4. Check all details",
        "Encube Ethicals to open Rs 2,830-crore IPO on December 3. Check price band",
    ]
    # a normal day: jargon and market words turn up in many headlines, names in very few
    common = ["critical", "flaw", "could", "data", "breach", "exposes", "ipo", "crore", "december", "open", "check",
              "shares", "focus", "power", "motors", "board", "startup", "raises", "build"]
    titles_all = titles + [f"Item{k}a item{k}b item{k}c item{k}d " + " ".join(common[(3 * k + j) % len(common)] for j in range(3))
                           for k in range(32)]
    for k, t in enumerate(titles_all):
        add(conn, k, "s1" if k % 2 else "s2", t)
    stories = cluster_stories(load_candidates(conn, cat, NOW, 36), cat)
    merged = merge_same_events(stories)
    leads = {s.lead.title: s for s in merged}
    kept = lambda *ts: sum(t in leads for t in ts)
    assert kept(titles[0], titles[1]) == 1 and kept(titles[2], titles[3]) == 1  # one event each
    assert kept(*titles[4:12]) == 8  # same jargon or the same famous names, different stories
    assert len(next(leads[t] for t in titles[:2] if t in leads).source_ids) == 2  # both outlets are credited


def test_min_score_filters_low_quality():
    cat = make_catalog()
    cat.categories["b"].min_score = 100
    conn = make_db(cat)
    add(conn, 1, "s3", "Nothing special happened here today")
    d = build_digest(conn, cat, NOW, 36)
    assert not list(d.shown())


def test_selection_is_deterministic_and_capped():
    cat = make_catalog(must_read=1, radar_total=3, also_noted=1)
    conn = make_db(cat)
    for i in range(10):
        add(conn, i, "s1" if i % 2 else "s2", f"Distinct headline number{i} about subject{i} topic{i} item{i}", hours_old=i + 1)
    d1, d2 = build_digest(conn, cat, NOW, 36), build_digest(conn, cat, NOW, 36)
    ids = lambda d: [(s.lead.article_id, sec) for s, sec, _ in d.shown()]
    assert ids(d1) == ids(d2)
    assert len(d1.must_read) == 1 and sum(len(v) for v in d1.radar.values()) <= 3 and len(d1.also) <= 1


def test_category_window_overrides_global():
    cat = make_catalog()
    cat.categories["a"].window_hours = 100
    conn = make_db(cat)
    add(conn, 1, "s1", "Three days old but slow publisher", hours_old=72)
    assert len(load_candidates(conn, cat, NOW, 36)) == 1


# ---------------------------------------------------------------- compose
def _digest_with(cat, n):
    conn = make_db(cat)
    for i in range(n):
        add(conn, i, "s1" if i % 2 else "s2",
            f"<script>x</script> & headline{i} word{i} thing{i} " + "w" * 140 + " actively exploited", hours_old=1)
    return build_digest(conn, cat, NOW, 36)


def test_compose_escapes_and_splits():
    cat = make_catalog(must_read=5, radar_total=40, also_noted=40)
    for c in cat.categories.values():
        c.cap = 40
    msgs = compose_digest(_digest_with(cat, 60), cat, NOW, NOW)
    assert len(msgs) >= 2 and all(len(m) <= MAX_LEN for m in msgs)
    joined = "".join(msgs)
    assert "<script>" not in joined and "&amp;" in joined
    assert "MUST READ" in joined and "<blockquote expandable>" in joined


def test_compose_empty_day():
    cat = make_catalog()
    out = compose_digest(Digest([], {}, [], scanned_articles=12), cat, NOW, NOW)
    assert len(out) == 1 and "Nothing met the quality bar" in out[0]


def test_card_renders_png():
    from curated_news.compose.card import render_card

    cat = make_catalog()
    png = render_card(_digest_with(cat, 4), NOW)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------- exactly-once delivery
def _seeded():
    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "Alpha vendor bug actively exploited")
    add(conn, 2, "s3", "Delta rocket launch window announced")
    return cat, conn


def test_digest_is_sent_exactly_once_per_day():
    cat, conn = _seeded()
    client = FakeClient()
    r1 = send_digest(conn, cat, NOW, 36, client, "1", with_card=False)
    n = len(client.sent)
    r2 = send_digest(conn, cat, NOW, 36, client, "1", with_card=False)
    assert r1.status == "sent" and r2.status == "already_sent"
    assert len(client.sent) == n  # nothing re-sent
    assert conn.execute("SELECT COUNT(*) FROM deliveries WHERE status='sent'").fetchone()[0] == 1


def test_sent_articles_never_repeat_next_day():
    cat, conn = _seeded()
    send_digest(conn, cat, NOW, 36, FakeClient(), "1", with_card=False)
    tomorrow = NOW + timedelta(days=1)
    assert conn.execute("SELECT COUNT(*) FROM digest_items").fetchone()[0] == 2  # both were shown
    assert load_candidates(conn, cat, tomorrow, 72) == []  # ...so neither is offered again


def test_failed_send_is_retryable_and_reoffers_items():
    cat, conn = _seeded()
    with pytest.raises(TelegramError):
        send_digest(conn, cat, NOW, 36, FakeClient(fail_first=True), "1", with_card=False)
    assert conn.execute("SELECT status FROM digests").fetchone()[0] == "failed"
    good = FakeClient()
    assert send_digest(conn, cat, NOW, 36, good, "1", with_card=False).status == "sent"
    assert good.sent and conn.execute("SELECT COUNT(*) FROM digests").fetchone()[0] == 1


def test_prepare_sends_nothing_and_deliver_sends_once(tmp_path):
    from curated_news.delivery_service import deliver_digest, prepare_digest

    cat, conn = _seeded()
    client = FakeClient()
    assert prepare_digest(conn, cat, NOW, 36, tmp_path, webapp_url="https://example.com/app/").status == "prepared"
    assert (client.photos, client.sent) == (0, []) and (tmp_path / "card.png").exists()
    assert conn.execute("SELECT status FROM digests").fetchone()[0] == "building"
    r = deliver_digest(conn, client, "1", tmp_path, webapp_url="https://example.com/app/")
    assert (r.status, client.photos) == ("sent", 1)
    assert deliver_digest(conn, client, "1", tmp_path).status == "already_sent" and client.photos == 1
    assert prepare_digest(conn, cat, NOW, 36, tmp_path).status == "already_sent"


def test_force_rebuilds_and_resends():
    cat, conn = _seeded()
    client = FakeClient()
    send_digest(conn, cat, NOW, 36, client, "1", with_card=False)
    before = len(client.sent)
    assert send_digest(conn, cat, NOW, 36, client, "1", force=True, with_card=False).status == "sent"
    assert len(client.sent) > before


# ---------------------------------------------------------------- look & Mini App
def test_compose_is_sectioned_and_quiet():
    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "Alpha vendor bug actively exploited")
    add(conn, 2, "s3", "Delta rocket launch window announced")
    text = "\n".join(compose_digest(build_digest(conn, cat, NOW, 36), cat, NOW, NOW))
    assert "\u258c MUST READ" in text
    non_ascii = {ch for ch in text if ord(ch) > 0x2500 and ch not in "\u258c\u00b7\u2192\u2026\u2022\u00d7"}
    assert non_ascii <= {"\U0001F534", "\U0001F7E0"}  # only urgency dots; no decorative emoji


def test_export_and_webapp_button(_site_tmp):
    import json

    cat, conn = _seeded()
    client = FakeClient()
    send_digest(conn, cat, NOW, 36, client, "1", with_card=False, webapp_url="https://example.com/app/")
    btn = client.markups[0]["inline_keyboard"][0][0]
    assert btn["web_app"]["url"] == "https://example.com/app/?v=2026-11-30" and all(m is None for m in client.markups[1:])
    latest = json.loads((_site_tmp / "data" / "latest.json").read_text())
    assert latest["version"] == 1 and latest["must_read"] and latest["stats"]["scanned"] >= 2
    assert json.loads((_site_tmp / "data" / "index.json").read_text()) == [latest["date"]]
    assert all(set(i) >= {"title", "url", "source", "tier", "chips", "summary"} for i in latest["must_read"])


def test_image_only_mode_sends_one_photo_with_button():
    cat, conn = _seeded()
    client = FakeClient()
    r = send_digest(conn, cat, NOW, 36, client, "1", webapp_url="https://example.com/app/")
    assert (r.status, r.messages, client.photos, client.sent) == ("sent", 1, 1, [])
    assert client.markups[0]["inline_keyboard"][0][0]["web_app"]["url"] == "https://example.com/app/?v=2026-11-30"


def test_prune_keeps_shown_articles(monkeypatch):
    import argparse

    from curated_news import main as cli

    cat, conn = _seeded()
    add(conn, 9, "s1", "Old never shown thing", hours_old=24 * 40)
    send_digest(conn, cat, NOW, 36, FakeClient(), "1", with_card=False)  # shows articles 1 and 2
    monkeypatch.setattr(cli, "connect", lambda: conn)
    cli.cmd_prune(argparse.Namespace(days=21))
    left = {r[0] for r in conn.execute("SELECT title FROM articles")}
    assert "Old never shown thing" not in left and "Alpha vendor bug actively exploited" in left


# ---------------------------------------------------------------- trust, budget, front-page image
GN_RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Rocket test succeeds - Reuters</title><link>https://n/1</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>SHOCKING rocket news - Random Blog</title><link>https://n/2</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>No publisher suffix here</title><link>https://n/3</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_aggregator_results_only_from_trusted_publishers():
    from curated_news.catalog import Source
    from curated_news.ingest.runner import fetch_source

    class Resp:
        content = GN_RSS

        def raise_for_status(self):
            pass

    class Client:
        def get(self, url, headers=None):
            return Resp()

    src = Source(id="g", name="G", url="https://news.google.com/rss/search?q=x", category="a", trusted_only=True)
    res = fetch_source(src, Client(), NOW, trusted=("reuters",))
    assert [a.title for a in res.articles] == ["Rocket test succeeds"]  # unknown outlet and suffix-less items dropped
    open_src = Source(id="g", name="G", url="https://news.google.com/rss/search?q=x", category="a")
    assert len(fetch_source(open_src, Client(), NOW).articles) == 3  # filter is opt-in per source


def test_clickbait_and_changelog_titles_are_penalised():
    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "Vendor bug actively exploited")
    add(conn, 2, "s1", "Vendor bug actively exploited!!!")
    add(conn, 3, "s1", "sqlite-utils 4.2.2")
    add(conn, 4, "s1", "Plain headline about things")
    scores = {c.title: c.score for c in load_candidates(conn, cat, NOW, 36)}
    assert scores["Vendor bug actively exploited"] > scores["Vendor bug actively exploited!!!"]
    assert scores["sqlite-utils 4.2.2"] < scores["Plain headline about things"]


def test_section_budget_caps_the_briefing():
    cat = make_catalog(must_read=1, must_read_per_category=1)
    cat.group_caps = {"other": 3}
    conn = make_db(cat)
    for i in range(10):
        add(conn, i, "s1" if i % 2 else "s2", f"Unique{i} Topic{i} bug actively exploited", hours_old=1)
    digest = build_digest(conn, cat, NOW, 36)
    assert sum(len(v) for v in digest.radar.values()) == 3  # budget, not just per-category caps
    assert digest.more  # the rest is still reachable, just not in the briefing


def test_front_page_card_is_portrait_and_fixed_width():
    import io

    from PIL import Image

    from curated_news.compose.card import render_card

    cat = make_catalog()
    img = Image.open(io.BytesIO(render_card(_digest_with(cat, 12), NOW, cat)))
    assert img.width == 1080 and 1.2 <= img.height / img.width <= 1.5  # ~4:5: phone-friendly, not a sliver


def _cyber_catalog() -> Catalog:
    return Catalog.model_validate({
        "groups": {"cyber": "CYBER"},
        "sub_order": ["Threats", "Exploits & zero-days", "Vulnerabilities"],
        "categories": {
            "cyber": {"label": "Cyber", "weight": 10, "cap": 6, "min_score": 1, "emoji": "C", "group": "cyber", "sub": "Threats"},
            "cve": {"label": "CVE", "weight": 10, "cap": 6, "min_score": 1, "emoji": "V", "group": "cyber", "sub": "Vulnerabilities"},
        },
        "signals": [{"label": "Exploited", "emoji": "X", "tier": 1, "boost": 8, "terms": ["actively exploited"], "sub": "Exploits & zero-days", "sub_groups": ["cyber"]}],
        "sources": [{"id": "c1", "name": "C1", "url": "http://x/c1", "category": "cyber"},
                    {"id": "c2", "name": "C2", "url": "http://x/c2", "category": "cve"}],
    })


def test_cyber_sub_tabs_are_ordered_and_signals_refile():
    from curated_news.export import digest_payload

    cat = _cyber_catalog()
    conn = make_db(cat)
    add(conn, 1, "c1", "Gang breaches a bank")
    add(conn, 2, "c1", "Zero-day actively exploited in the wild")  # strong signal -> Exploits & zero-days, not Threats
    add(conn, 3, "c2", "Parser bug lets attackers crash servers")
    for k, (src, name) in enumerate([("c1", "Bank"), ("c2", "Router"), ("c1", "Hospital"), ("c2", "Browser"), ("c1", "Airline"), ("c2", "Kernel")]):
        add(conn, 10 + k, src, f"{name} incident reported by researchers", hours_old=2 + k)  # push the story count past the must-read slots
    payload = digest_payload(build_digest(conn, cat, NOW, 24), cat, NOW, NOW, "Chaithu")
    sec = payload["sections"][0]
    subs_by_title = {i["title"]: i["sub"] for i in sec["items"] + sec["more"] + payload["must_read"]}
    assert subs_by_title["Zero-day actively exploited in the wild"] == "Exploits & zero-days"
    assert subs_by_title["Gang breaches a bank"] == "Threats"
    present = {i["sub"] for i in sec["items"] + sec["more"]}
    assert sec["subs"] == [s for s in cat.sub_order if s in present]  # only sub-headings that have stories, in the configured order
    from curated_news.export import _sub_rank
    assert sorted(["Vulnerabilities", "Threats", "Exploits & zero-days"], key=lambda s: _sub_rank(s, cat)) == cat.sub_order
    assert payload["owner"] == "Chaithu"


def test_blocked_domains_are_dropped_from_aggregator_feeds():
    from curated_news.catalog import Source
    from curated_news.ingest.runner import fetch_source

    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>Kernel bug found in the wild</title><link>https://lwn.net/a</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
    <item><title>Someone posted this to Reddit</title><link>https://www.reddit.com/r/x/comments/1</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
    <item><title>Look at this thread</title><link>https://x.com/someone/status/1</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
    <item><title>Notreddit is a real blog</title><link>https://notreddit.com/post</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
    </channel></rss>""".encode()

    class Resp:
        content = rss

        def raise_for_status(self):
            pass

    class Client:
        def get(self, url, headers=None):
            return Resp()

    src = Source(id="h", name="H", url="http://hn/rss", category="a", block_domains=["reddit.com", "x.com"])
    titles = [a.title for a in fetch_source(src, Client(), NOW).articles]
    assert titles == ["Kernel bug found in the wild", "Notreddit is a real blog"]  # exact host or subdomain only


def test_feed_text_repairs_mojibake_and_double_escaping():
    from curated_news.ingest.normalize import clean_text

    assert clean_text("Challenge&#xe2;&#x201e;&#xa2;: The Pyramid") == "Challenge\u2122: The Pyramid"
    assert clean_text("It\u00e2\u20ac\u2122s \u00e2\u20ac\u0153quoted\u00e2\u20ac\x9d") == "It\u2019s \u201cquoted\u201d"
    assert clean_text("&amp;#xa;YARA-X&#;x26;#;39;s release") == "YARA-X's release"
    for genuine in ("Caf\u00e9 M\u00fcller, na\u00efve", "S\u00e3o Paulo \u2014 Z\u00fcrich", "\u20b9130 Cr \u2013 \u092e\u0941\u0902\u092c\u0908", "\u00dc\u20ac price"):
        assert clean_text(genuine) == genuine  # real accents, rupees and Devanagari are left alone


def test_title_rewrite_and_exclude_per_source():
    from curated_news.catalog import Source
    from curated_news.ingest.runner import fetch_source

    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>\U0001F3F4 Akira has just published a new victim : Acme Pvt Ltd</title><link>https://r.live/1</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
    <item><title>Notice of Demand under Recovery Certificate 12</title><link>https://r.live/2</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate></item>
    </channel></rss>""".encode()

    class Resp:
        content = rss

        def raise_for_status(self):
            pass

    class Client:
        def get(self, url, headers=None):
            return Resp()

    src = Source(id="r", name="R", url="http://r/rss", category="a", exclude=["recovery certificate"],
                 title_rewrite=[r"^\W*(.+?) has just published a new victim\s*:\s*(.+)$", r"\1 ransomware gang claims \2"])
    assert [a.title for a in fetch_source(src, Client(), NOW).articles] == ["Akira ransomware gang claims Acme Pvt Ltd"]


def test_cisa_kev_catalog_becomes_exploited_stories():
    from curated_news.ingest.normalize import normalize_entry as norm
    from curated_news.ingest.runner import kev_entries

    entries = kev_entries({"vulnerabilities": [
        {"cveID": "CVE-2026-1", "vendorProject": "Microsoft", "product": "Windows", "dateAdded": "2026-11-20", "dueDate": "2026-12-11",
         "shortDescription": "Windows contains a flaw.", "knownRansomwareCampaignUse": "Known"},
        {"cveID": "CVE-2026-2", "vendorProject": "Fortinet", "product": "FortiOS", "dateAdded": "2026-11-27", "dueDate": "2026-12-18",
         "shortDescription": "FortiOS contains a flaw.", "knownRansomwareCampaignUse": "Unknown"},
    ]})
    first = norm(entries[0], NOW)
    assert first.title == "Actively exploited: Fortinet FortiOS (CVE-2026-2)"  # newest first
    assert first.url == "https://nvd.nist.gov/vuln/detail/CVE-2026-2" and "fix-by date is 2026-12-18" in first.summary
    assert "ransomware" in norm(entries[1], NOW).summary


def test_briefing_never_exceeds_fifty_stories():
    cfg = load_catalog()
    assert 5 + sum(cfg.group_caps.values()) <= 50 and cfg.digest.radar_total + cfg.digest.must_read <= 50


def test_personal_headline_on_image_and_caption():
    cat, conn = _seeded()
    client = FakeClient()
    captions = []
    client.send_photo = lambda chat_id, png, caption="", parse_mode="HTML", reply_markup=None: captions.append(caption) or {"message_id": 1}
    send_digest(conn, cat, NOW, 36, client, "1", webapp_url="https://example.com/app/", owner="Chaithu")
    assert captions and captions[0].startswith("<b>Chaithu, your news for today</b>")


def test_missing_summary_detection_treats_headline_echo_as_missing(monkeypatch):
    from curated_news.ingest import enrich

    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "Rocket test succeeds", summary="Rocket test succeeds Reuters")  # Google News style: title + publisher
    add(conn, 2, "s1", "Chip maker unveils new GPU", summary="The company announced a new accelerator aimed at training large models, with shipping due next quarter.")
    stories = [s for s in cluster_stories(load_candidates(conn, cat, NOW, 24), cat)]
    monkeypatch.setattr(enrich, "_lookup", lambda url, title="": "A fuller description fetched from the real article page, long enough to be useful.")
    assert enrich.enrich_summaries(conn, stories) == 1  # only the headline-echo story needed a lookup
    got = conn.execute("SELECT summary FROM articles WHERE id = 1").fetchone()[0]
    assert got.startswith("A fuller description")


# ---------------------------------------------------------------- voice briefing
def _voiced_site(site, owner="Chaithu"):
    cat, conn = _seeded()
    send_digest(conn, cat, NOW, 36, FakeClient(), "1", with_card=False, webapp_url="https://example.com/app/", owner=owner)
    return site


def test_script_is_short_clean_and_personal(_site_tmp):
    import json

    from curated_news.audio import MAX_WORDS

    _voiced_site(_site_tmp)
    script = json.loads((_site_tmp / "data" / "latest.json").read_text())["script"]
    assert "boss" in script.splitlines()[0]  # the voice talks to you, not at you
    assert 0 < len(script.split()) <= MAX_WORDS
    assert "http" not in script and "www." not in script and "\n\n\n" not in script


def test_speakable_cleans_money_urls_and_markup():
    from curated_news.audio import speakable

    assert speakable("Raises Rs 700 crore https://x.com/a <b>now</b> &amp; more") == "Raises 700 crore rupees now & more"
    assert speakable("Firm A vs Firm B") == "Firm A versus Firm B"


def test_brief_returns_whole_sentences_only():
    from curated_news.audio import _brief

    clipped = "The U.S. Treasury sanctioned the group. It also froze assets across three countries and warned that further action is comi\u2026"
    assert _brief(clipped, 40) == "The U.S. Treasury sanctioned the group."  # abbreviation kept, cut-off tail dropped
    assert _brief("One very long opening sentence " + "word " * 40 + "ends here.", 10) == ""  # never truncated mid-sentence
    assert _brief("Cut off before it ends and nothing complete\u2026", 40) == ""


def test_make_audio_writes_mp3_once_and_records_it(_site_tmp):
    import json

    from curated_news.audio import make_audio

    _voiced_site(_site_tmp)
    calls = []

    def fake(text, voice, out):
        calls.append(voice)
        out.write_bytes(b"ID3")
        return 241.6

    info = make_audio(_site_tmp, synth=fake)
    assert info["file"].startswith("audio/") and info["seconds"] == 242 and (_site_tmp / info["file"]).exists()
    latest = json.loads((_site_tmp / "data" / "latest.json").read_text())
    dated = json.loads((_site_tmp / "data" / f"{latest['date']}.json").read_text())
    assert latest["audio"] == dated["audio"] == info
    assert make_audio(_site_tmp, synth=fake) == info and len(calls) == 1  # same script and file: nothing re-synthesised
    (_site_tmp / info["file"]).unlink()  # a redeploy from the state branch has no MP3: regenerate it
    make_audio(_site_tmp, synth=fake)
    assert len(calls) == 2


def test_make_audio_failure_raises_after_retries_and_nothing_is_recorded(_site_tmp):
    import json

    from curated_news.audio import make_audio

    _voiced_site(_site_tmp)

    def boom(text, voice, out):
        raise ConnectionError("tts down")

    with pytest.raises(ConnectionError):
        make_audio(_site_tmp, synth=boom)
    assert "audio" not in json.loads((_site_tmp / "data" / "latest.json").read_text())


def test_make_audio_without_a_digest_does_nothing(_site_tmp):
    from curated_news.audio import make_audio

    assert make_audio(_site_tmp, synth=lambda *a: 1) is None


def test_new_interest_sub_tabs_exist_in_real_catalog():
    cfg = load_catalog()
    subs = {c.sub for c in cfg.categories.values() if c.sub}
    assert {"Bug bounty & research", "Privacy & law", "Chips & hardware", "Startups & funding", "Defence"} <= subs
    assert subs <= set(cfg.sub_order) | {"Exploits & zero-days"}


# ---------------------------------------------------------------- past briefings
def _day(date, stories=40):
    return {"date": date, "label": f"Day {date}", "stats": {"stories": stories, "minutes": 20, "must_read": 1},
            "must_read": [{"title": f"Top story {date}", "source": "S"}], "sections": []}


def test_archive_keeps_fifteen_days_and_drops_older_ones(tmp_path):
    import json
    from datetime import date, timedelta

    from curated_news.export import KEEP_DAYS, write_site

    site = tmp_path / "site"
    start = date(2026, 11, 1)
    (site / "audio").mkdir(parents=True)
    for k in range(20):
        d = (start + timedelta(days=k)).isoformat()
        (site / "audio" / f"{d}.mp3").write_bytes(b"x")
        write_site(_day(d), site)
    index = json.loads((site / "data" / "index.json").read_text())
    archive = json.loads((site / "data" / "archive.json").read_text())
    assert KEEP_DAYS == 15 and len(index) == 15 and index[0] == "2026-11-20" and index[-1] == "2026-11-06"
    assert [a["date"] for a in archive] == index  # newest first, same days
    assert archive[0]["top"][0]["title"] == "Top story 2026-11-20" and archive[0]["stories"] == 40
    assert not (site / "data" / "2026-11-05.json").exists() and not (site / "audio" / "2026-11-05.mp3").exists()
    assert (site / "data" / "2026-11-06.json").exists() and (site / "audio" / "2026-11-06.mp3").exists()


def test_archive_survives_a_damaged_day_file(tmp_path):
    import json

    from curated_news.export import write_site

    site = tmp_path / "site"
    write_site(_day("2026-11-01"), site)
    (site / "data" / "2026-11-01.json").write_text("{not json")
    write_site(_day("2026-11-02"), site)
    assert [a["date"] for a in json.loads((site / "data" / "archive.json").read_text())] == ["2026-11-02"]


def test_voice_lines_carry_a_delivery_style_and_a_human_opening(_site_tmp):
    import json

    from curated_news.audio import STYLES, build_segments

    _voiced_site(_site_tmp)
    payload = json.loads((_site_tmp / "data" / "latest.json").read_text())
    segs = payload["script_segments"]
    assert segs[0][0] == "warm" and "boss" in segs[0][1] and segs[-1][0] == "close"
    assert {s for s, _ in segs} <= set(STYLES) and {"warm", "head", "label"} <= {s for s, _ in segs}
    assert payload["script"] == "\n".join(t for _, t in segs)
    assert build_segments(payload) == build_segments(payload)  # deterministic for the same day


def test_changing_the_voice_or_delivery_re_voices(_site_tmp):
    from curated_news.audio import make_audio

    _voiced_site(_site_tmp)
    calls = []

    def fake(text, voice, out):
        calls.append(voice)
        out.write_bytes(b"ID3")
        return 60.0

    make_audio(_site_tmp, voice="en-US-AvaMultilingualNeural", synth=fake)
    make_audio(_site_tmp, voice="en-US-AvaMultilingualNeural", synth=fake)
    make_audio(_site_tmp, voice="en-GB-SoniaNeural", synth=fake)
    assert calls == ["en-US-AvaMultilingualNeural", "en-GB-SoniaNeural"]


# ---------------------------------------------------------------- page layout guards
def test_page_columns_can_shrink_and_past_lives_inside_saved():
    from pathlib import Path
    import re

    html = (Path(__file__).resolve().parents[1] / "site" / "index.html").read_text()
    # flex children default to min-width:auto, which let the content column grow wider than the window on laptops
    assert re.search(r"\.main \{[^}]*min-width: 0", html) and re.search(r"#pager \{[^}]*min-width: 0", html)
    assert 'id: "past"' not in html and "chip-past" in html and "Past briefings" in html  # a chip in Saved, not its own tab


def test_page_accessibility_guards():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[1] / "site" / "index.html").read_text()
    assert "user-scalable=no" not in html and "maximum-scale" not in html  # pinch zoom stays available
    assert ":focus-visible" in html
    # cards are an <article> with a stretched title link; the bookmark button must never sit inside the link
    assert 'el("article", "card' in html and "title-link" in html and 'el("a", "card' not in html


def test_page_makes_no_third_party_requests_outside_telegram():
    from pathlib import Path
    import re

    site = Path(__file__).resolve().parents[1] / "site"
    html = (site / "index.html").read_text()
    hosts = set(re.findall(r"https?://([a-z0-9.-]+)", html)) - {"www.w3.org"}   # the SVG namespace is not a request
    assert hosts == {"telegram.org"}  # loaded only inside Telegram
    for font in ("inter-latin", "inter-latin-ext", "newsreader-latin", "newsreader-latin-ext"):
        assert (site / "fonts" / f"{font}.woff2").exists() and f"fonts/{font}.woff2" in html
    assert (site / "fonts" / "OFL.txt").exists()


# ---------------------------------------------------------------- urgency, threat line, why it matters, follow-along
def test_newsletters_and_roundups_are_never_urgent():
    cat = make_catalog()
    conn = make_db(cat)
    add(conn, 1, "s1", "Bug Bytes #242: a critical bug actively exploited in the wild")
    add(conn, 2, "s1", "[tl;dr sec] #301 - Actively exploited Exchange bug and more")
    add(conn, 3, "s1", "Digest authentication bug actively exploited")  # a real bug that happens to contain "digest"
    tiers = {c.title: (c.tier, c.reasons) for c in load_candidates(conn, cat, NOW, 36)}
    assert tiers["Bug Bytes #242: a critical bug actively exploited in the wild"] == (NO_TIER, ())
    assert tiers["[tl;dr sec] #301 - Actively exploited Exchange bug and more"] == (NO_TIER, ())
    assert tiers["Digest authentication bug actively exploited"] == (1, ("Exploited",))


def test_threat_line_and_why_it_matters():
    from types import SimpleNamespace

    from curated_news.export import digest_payload, why_it_matters

    cat = _cyber_catalog()
    conn = make_db(cat)
    add(conn, 1, "c1", "Zero-day actively exploited in the wild")
    add(conn, 2, "c2", "Parser bug lets attackers crash servers")
    payload = digest_payload(build_digest(conn, cat, NOW, 24), cat, NOW, NOW, "Chaithu")
    assert payload["threat"]["level"] == "Elevated" and payload["threat"]["text"] == "1 actively exploited flaw"
    lead = next(m for m in payload["must_read"] if "exploited" in m["title"])
    assert lead["why"].startswith("Attackers are using this right now. If you run the affected product,")

    kev = SimpleNamespace(reasons=("Exploited",), lead=SimpleNamespace(title="Actively exploited: Cisco IOS XE (CVE-2026-1234)", category="cve"))
    used: set[str] = set()
    first, second, third = (why_it_matters(kev, used) for _ in range(3))
    assert "If you run Cisco IOS XE," in first and second != first and "Cisco IOS XE" in second
    assert third == ""  # nothing honest left to say: no line beats a repeated one
    quiet = SimpleNamespace(reasons=(), lead=SimpleNamespace(title="Something happened", category="space"))
    assert why_it_matters(quiet) == ""


def test_voice_marks_point_at_the_story_being_read(_site_tmp):
    import json

    from curated_news.audio import make_audio

    _voiced_site(_site_tmp)
    latest = json.loads((_site_tmp / "data" / "latest.json").read_text())
    urls, segs = latest["script_urls"], latest["script_segments"]
    shown = {i["url"] for i in latest["must_read"]} | {i["url"] for s in latest["sections"] for i in s["items"]}
    assert len(urls) == len(segs) and urls[0] is None and {u for u in urls if u} <= shown

    def fake(text, voice, out):
        out.write_bytes(b"ID3")
        return float(len(segs)), [1.0] * len(segs)  # every line lasts one second

    marks = make_audio(_site_tmp, synth=fake)["marks"]
    assert marks[0] == [0.0, None]
    assert [m[0] for m in marks] == sorted(m[0] for m in marks)
    first_story = next(k for k, u in enumerate(urls) if u)
    assert [float(first_story), urls[first_story]] in marks  # starts exactly when its first line does
    assert all(a[1] != b[1] for a, b in zip(marks, marks[1:]))  # one mark per change of story, not per line


def test_each_section_is_read_out_in_full_numbered_and_brief(_site_tmp):
    import json

    from curated_news.audio import MAX_SECTION_WORDS, build_section_voice, make_section_audio

    summary = "This is the subject of a short summary. It has two sentences."
    sections = [
        {"id": "cyber", "label": "Cybersecurity", "items": [
            {"title": "Alpha bug actively exploited", "summary": summary, "url": "u1", "sub": "Threats"},
            {"title": "Bravo router flaw patched", "summary": summary, "url": "u2", "sub": "Threats"},
            {"title": "Charlie ransomware hits retailer", "summary": summary, "url": "u3", "sub": "Ransomware"}]},
        {"id": "space", "label": "Space", "items": [{"title": "Echo rocket launch window announced", "summary": "", "url": "u4"}]},
        {"id": "world", "label": "World", "items": []},
    ]
    from curated_news.export import write_site
    write_site({"date": "2026-11-30", "label": "Monday", "must_read": [], "sections": sections,
                "section_voice": {s["id"]: [list(x) for x in build_section_voice(s)] for s in sections if s["items"]}}, _site_tmp)
    latest = json.loads((_site_tmp / "data" / "latest.json").read_text())
    voices = latest["section_voice"]
    assert [t for _, t, _ in voices["cyber"] if not t.startswith(("Number", "Here", "That"))][:1] == ["Starting with threats."]
    assert "Now, ransomware." in [t for _, t, _ in voices["cyber"]]
    assert not any(t.startswith(("Starting", "Now,")) for _, t, _ in voices["space"])  # one sub-heading: nothing to announce
    assert set(voices) == {s["id"] for s in latest["sections"] if s["items"]}
    for sec in latest["sections"]:
        lines = voices.get(sec["id"], [])
        if not sec["items"]:
            continue
        assert sum(len(t.split()) for _, t, _ in lines) <= MAX_SECTION_WORDS
        assert [t for _, t, _ in lines if t.startswith("Number ")] == [f"Number {n}." for n in
                                                                      ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", *map(str, range(11, 60)))[:len(sec["items"])]]
        assert {u for _, _, u in lines if u} == {i["url"] for i in sec["items"]}  # every story, nothing else

    many = {"id": "cyber", "items": [{"title": f"Story {k} headline", "summary": "Word " * 29 + "end.", "url": f"u{k}"} for k in range(40)]}
    assert sum(len(t.split()) for _, t, _ in build_section_voice(many)) <= MAX_SECTION_WORDS  # a busy day gets tighter, not longer

    calls = []

    def fake(text, voice, out):
        calls.append(out.name)
        out.write_bytes(b"ID3")
        return 30.0

    done = make_section_audio(_site_tmp, synth=fake)
    assert set(done) == set(voices) and all((_site_tmp / v["file"]).exists() for v in done.values())
    assert json.loads((_site_tmp / "data" / "latest.json").read_text())["section_audio"] == done
    make_section_audio(_site_tmp, synth=fake)
    assert len(calls) == len(voices)  # unchanged scripts are not voiced twice


def test_evening_refresh_adds_new_stories_without_touching_the_briefing(_site_tmp):
    import json

    from curated_news.refresh import carry_since, refresh_site

    cat = make_catalog(must_read=2)
    conn = make_db(cat)
    morning = NOW - timedelta(hours=9)  # 08:30 IST; NOW is 17:30 IST the same day
    assert refresh_site(conn, cat, NOW, 36, _site_tmp) is None  # nothing was sent today: nothing to add to
    add(conn, 1, "s1", "Alpha vendor bug actively exploited", hours_old=12)
    add(conn, 2, "s3", "Delta rocket launch window announced", hours_old=11)
    send_digest(conn, cat, morning, 36, FakeClient(), "1", with_card=False, webapp_url="https://example.com/app/")
    day = _site_tmp / "data" / "2026-11-30.json"
    before = json.loads(day.read_text())

    add(conn, 3, "s2", "Bravo gateway zero-day actively exploited in the wild", hours_old=2)  # new and urgent
    add(conn, 4, "s3", "Echo rocket launch window announced", hours_old=1)                    # same story as one already shown
    add(conn, 5, "s1", "Charlie quarterly report released to members", hours_old=10)           # older than the briefing
    added = refresh_site(conn, cat, NOW, 36, _site_tmp)
    assert added == ["Bravo gateway zero-day actively exploited in the wild"]
    after = json.loads(day.read_text())
    assert after["must_read"] == before["must_read"]  # what was sent stays exactly as sent
    assert [i["title"] for i in after["since"]["items"]] == added and after["updated"] == "17:30 IST"
    assert {i["added"] for i in after["since"]["items"]} == {"17:30"}  # the app groups additions by the refresh that brought them
    assert after["section_voice"]["since"] and json.loads((_site_tmp / "data" / "latest.json").read_text())["since"] == after["since"]
    assert refresh_site(conn, cat, NOW + timedelta(minutes=30), 36, _site_tmp) == []  # recorded: never added twice

    rebuilt = carry_since({"date": after["date"], "generated": "08:30 IST", "sections": [],
                           "must_read": after["must_read"] + after["since"]["items"]}, after)  # a redeploy re-ranks the day
    assert rebuilt["must_read"] == before["must_read"] and rebuilt["since"] == after["since"]
    assert all(c.title != added[0] for c in load_candidates(conn, cat, NOW + timedelta(hours=14), 36))  # not offered tomorrow


def test_csp_allows_exactly_the_pages_own_scripts(tmp_path):
    import base64
    import hashlib
    import re
    from pathlib import Path

    from curated_news.csp import harden

    page = tmp_path / "index.html"
    page.write_text((Path(__file__).parents[1] / "site" / "index.html").read_text())
    csp = harden(page)
    harden(page)  # running it twice changes nothing
    html = page.read_text()
    assert html.count("Content-Security-Policy") == 1 and html.index("Content-Security-Policy") < html.index("<script>")
    bodies = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(bodies) == 2
    for body in bodies:
        assert "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'" in csp
    assert "default-src 'none'" in csp and "unsafe-eval" not in csp and "script-src 'unsafe-inline'" not in csp
