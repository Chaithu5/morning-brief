# Curated News — Project Plan

Exhaustive project plan for a personal, auto-curated daily news briefing.

| | |
|---|---|
| **Owner intent** | Learning project with full ownership (no fork-as-product) |
| **Horizon** | 2 weeks maximum |
| **Delivery** | Telegram only |
| **Cost target** | ₹0 / $0 for the core pipeline |

---

## 1. What we are building

A **professional, robust, automated curation pipeline** that:

1. Pulls news from handpicked RSS/Atom (and later light scrapers) sources
2. Normalizes, deduplicates, scores, and selects the best items per category
3. Composes one daily briefing
4. Delivers it to **Telegram** every morning (Asia/Kolkata)
5. Never double-sends the same day's digest

This is **not** another Feedly clone. It is a **personal intelligence briefing** for a cybersecurity engineer working in corporate India, with strong side interests in markets, tech, geopolitics, and space.

### Product shape

| Piece | Decision |
|-------|----------|
| Primary output | One daily curated Telegram message (or short message thread) |
| Channels | **Telegram only** (no email, no WhatsApp in v1) |
| Curation | Rules-first (weights, keywords, freshness); LLM optional later |
| Ownership | Custom Python codebase — steal *ideas*, not a whole product fork |
| Runtime | Local Mac + cron first; optional cheap VPS later |

---

## 2. Who this is for / taste profile

- Cybersecurity engineer in a **corporate** environment
- Based in **India**
- Cares about: security, CVEs, tech, Indian + global stocks, war/politics, space/rockets
- Wants signal over noise — capped geopolitics, high weight on cyber/CVE

---

## 3. Goals and non-goals

### Goals

- Full ownership of every pipeline stage
- Idempotent daily delivery (replay-safe)
- Config-driven sources (`sources.yaml`)
- Partial failure tolerance (one dead feed ≠ failed run)
- Structured logs and a clear CLI
- Portfolio-grade README + architecture by day 14
- Zero-cost core path

### Non-goals (v1 / first 2 weeks)

- Email digests
- WhatsApp Business API
- Full web reader UI (optional tiny archive later if time)
- Heavy LLM clustering / embeddings as a blocker
- 80+ feeds on day one
- Paid news APIs / Bloomberg terminals

---

## 4. Category map

Purpose-fit categories for the briefing:

| Category ID | Category | Why it exists | Rank weight (v1) | Daily cap (suggested) |
|-------------|----------|---------------|------------------|------------------------|
| `cyber` | Cybersecurity news | Day-job situational awareness | Highest | 5–7 |
| `cve` | CVE / vulnerability intel | Actionable patch & exploit signal | Highest | 5–8 |
| `india_cyber` | India cyber / digital policy | CERT-In, DPDP, local threat + policy | High | 3–5 |
| `cloud_sec` | Cloud / vendor security | What corporate stacks actually run | High | 3–5 |
| `tech` | Tech (India + worldwide) | Broader engineering & product shifts | Medium | 4–6 |
| `markets_in` | Stocks — India | NSE/BSE, Sensex/Nifty, domestic investing | Medium | 3–5 |
| `markets_us` | Stocks — US / global | Outside-India equities & macros | Medium | 2–4 |
| `geopolitics` | War / politics / conflict | Geopolitical risk — **noisy, hard-capped** | Low | 3–5 |
| `space` | Space / rockets | Passion lane (NASA, SpaceX, ISRO) | Medium | 2–4 |
| `ai_sec` | AI + security | Fast-moving crossover with cyber jobs | Medium-High | 2–4 |
| `privacy` | Privacy / compliance | DPDP / corporate compliance awareness | Medium | 1–3 |

Optional later (not required for week 1):

- Infra / cloud outage highlights

Explicitly out of v1: sports, entertainment, crypto-only noise.

---

## 5. Source list (starter ~28–35 feeds)

Prefer native RSS/Atom. Sites without feeds (CERT-In, ISRO) are week-2 optional scrapers / RSSHub.

Feel free to add more high-signal sources during build; keep total manageable.

### 5.1 Cybersecurity news

| Source | URL / feed | Category |
|--------|------------|----------|
| Krebs on Security | `https://krebsonsecurity.com/feed/` | `cyber` |
| BleepingComputer | `https://www.bleepingcomputer.com/feed/` | `cyber` |
| The Hacker News | `https://feeds.feedburner.com/TheHackersNews` | `cyber` |
| Dark Reading | `https://www.darkreading.com/rss.xml` | `cyber` |
| The Record | Recorded Future news RSS (verify at scaffold) | `cyber` |

### 5.2 CVE / vulnerability intel

| Source | URL / feed | Category |
|--------|------------|----------|
| CISA Alerts (KEV + urgent) | `https://www.cisa.gov/cybersecurity-advisories/alerts.xml` | `cve` |
| CISA all advisories | `https://www.cisa.gov/cybersecurity-advisories/all.xml` | `cve` |
| CISA weekly bulletins | `https://www.cisa.gov/cybersecurity-advisories/bulletins.xml` | `cve` |
| cvefeed.io high/critical | `https://cvefeed.io/rssfeed/severity/high.xml` | `cve` |
| Zero Day Initiative (published) | `https://www.zerodayinitiative.com/rss/published/` | `cve` |
| Google Project Zero | `https://projectzero.google/feed.xml` | `cve` |
| Exploit-DB | `https://www.exploit-db.com/rss.xml` | `cve` |

Note: NVD legacy RSS is dead — do not rely on it.

### 5.3 India cyber / policy / tech context

| Source | Notes | Category |
|--------|-------|----------|
| CERT-In advisories | Often no clean RSS → scraper/RSSHub later | `india_cyber` |
| LiveMint Technology | `https://www.livemint.com/rss/technology` | `tech` / `india_cyber` |
| Medianama | India digital policy (add feed URL at scaffold) | `india_cyber` / `privacy` |
| The Hindu / Indian Express | Nation + tech RSS for India signal | `india_cyber` / `geopolitics` |

### 5.4 Cloud / vendor security

| Source | Notes | Category |
|--------|-------|----------|
| Microsoft MSRC | Patch Tuesday / enterprise | `cloud_sec` |
| AWS Security Blog | Corporate cloud reality | `cloud_sec` |
| Google Cloud Security / Mandiant | Threat + cloud | `cloud_sec` |
| Cisco Talos or Unit 42 | Campaign-quality research | `cloud_sec` / `cyber` |

### 5.5 Tech — global + India

| Source | URL / feed | Category |
|--------|------------|----------|
| Ars Technica | `https://feeds.arstechnica.com/arstechnica/index` | `tech` |
| The Verge | site RSS | `tech` |
| Hacker News front page | `https://hnrss.org/frontpage` | `tech` |
| MIT Technology Review | deep tech | `tech` |
| Inc42 / YourStory | India startup/tech — **low weight** (noisy) | `tech` |

### 5.6 Markets — India

| Source | URL / feed | Category |
|--------|------------|----------|
| Economic Times Stocks | `https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms` | `markets_in` |
| LiveMint Markets | `https://www.livemint.com/rss/markets` | `markets_in` |
| NSE RSS hub | [nseindia.in RSS](https://www.nseindia.in/static/rss-feed) — announcements/circulars | `markets_in` |

Moneycontrol: many legacy `*.xml` feeds are dead — prefer ET/LiveMint for v1.

### 5.7 Markets — US / global

| Source | Notes | Category |
|--------|-------|----------|
| BBC Business | `https://feeds.bbci.co.uk/news/business/rss.xml` | `markets_us` |
| CNBC or MarketWatch RSS | Broad US markets | `markets_us` |
| LiveMint US markets | India lens on US moves | `markets_us` |

### 5.8 Geopolitics / conflict

| Source | URL / feed | Category |
|--------|------------|----------|
| BBC World | `https://feeds.bbci.co.uk/news/world/rss.xml` | `geopolitics` |
| BBC Middle East | `https://feeds.bbci.co.uk/news/world/middle_east/rss.xml` | `geopolitics` |
| Al Jazeera | `https://www.aljazeera.com/xml/rss/all.xml` | `geopolitics` |
| The Guardian World | `https://www.theguardian.com/world/rss` | `geopolitics` |
| Reuters (no official RSS) | Google News search RSS: `site:reuters.com/world` | `geopolitics` |

**Hard cap** this category in ranking or the digest becomes a war newspaper.

### 5.9 Space / rockets

| Source | URL / feed | Category |
|--------|------------|----------|
| SpaceNews | `https://spacenews.com/feed/` | `space` |
| SpaceX updates | `https://www.spacex.com/rss/updates` | `space` |
| NASA news releases | From [nasa.gov/rss-feeds](https://www.nasa.gov/rss-feeds/) | `space` |
| NASASpaceflight / Ars space | Launch + engineering flavor | `space` |
| ISRO | No reliable official RSS — week-2 optional | `space` |

### 5.10 AI security + privacy (added gaps)

| Source | Notes | Category |
|--------|-------|----------|
| AI security blogs / vendor posts | Prompt injection, model abuse, AI tooling security | `ai_sec` |
| Privacy / DPDP coverage | Via Medianama + select India/legal tech feeds | `privacy` |

---

## 6. Architecture

### 6.1 High-level pipeline

```mermaid
flowchart TB
  subgraph config [Config as Data]
    YAML[sources.yaml]
    ENV[.env secrets]
  end

  subgraph ingest [Ingest]
    FETCH[Feed Fetcher]
    NORM[Normalize]
    DEDUPE[URL Hash Dedupe]
  end

  subgraph store [Store]
    DB[(SQLite — Postgres-ready schema)]
  end

  subgraph process [Process]
    SCORE[Score + Tag]
    SELECT[Select Top-N per Category]
    COMPOSE[Compose Telegram Message]
  end

  subgraph deliver [Deliver]
    TG[Telegram Bot API]
    LEDGER[Delivery Ledger]
  end

  subgraph ops [Ops]
    CRON[Scheduler IST]
    LOGS[Structured Logs]
    HEALTH[CLI status / health]
  end

  YAML --> FETCH
  ENV --> TG
  FETCH --> NORM --> DEDUPE --> DB
  DB --> SCORE --> SELECT --> COMPOSE
  COMPOSE --> TG
  TG --> LEDGER
  CRON --> FETCH
  CRON --> SELECT
  FETCH --> LOGS
  SELECT --> LOGS
  TG --> LOGS
  DB --> HEALTH
```

### 6.2 Runtime sequence

```mermaid
sequenceDiagram
  participant Cron as Scheduler IST
  participant Ingest as Ingest Job
  participant DB as Database
  participant Curate as Curate Job
  participant TG as Telegram

  Cron->>Ingest: every 30–60 min
  Ingest->>DB: upsert articles
  Note over Ingest,DB: per-feed try/except + timeout

  Cron->>Curate: ~07:30 Asia/Kolkata daily
  Curate->>DB: load candidates for digest window
  Curate->>Curate: score → select → compose
  Curate->>DB: create digest if date not exists
  Curate->>TG: sendMessage (split if needed)
  TG-->>Curate: message_id
  Curate->>DB: delivery success in ledger
```

### 6.3 Jobs (only two)

| Job | Cadence | Responsibility |
|-----|---------|----------------|
| `ingest` | Every 30–60 minutes | Fetch → normalize → dedupe → store |
| `curate_and_deliver` | Once daily ~07:30 IST | Score → select → compose → Telegram → ledger |

### 6.4 Idempotency rules (non-negotiable)

- Same article URL → one DB row (`url_hash` unique)
- Same calendar date in `Asia/Kolkata` → one digest
- Same digest → at most one successful Telegram delivery (ledger blocks doubles)
- Re-running today's job is safe

---

## 7. Data model

```mermaid
erDiagram
  sources ||--o{ articles : produces
  digests ||--o{ digest_items : contains
  articles ||--o{ digest_items : selected_into
  digests ||--o{ deliveries : sent_as

  sources {
    string id PK
    string url
    string category
    int weight
    bool enabled
  }
  articles {
    string id PK
    string source_id FK
    string url
    string url_hash UK
    string title
    string summary
    datetime published_at
    datetime fetched_at
    float score
    string tags
  }
  digests {
    string id PK
    date digest_date UK
    string status
    text message_body
    datetime created_at
  }
  digest_items {
    string digest_id FK
    string article_id FK
    string category
    int rank
  }
  deliveries {
    string id PK
    string digest_id FK
    string channel
    string external_id
    string status
    datetime sent_at
  }
```

---

## 8. Proposed repo layout

```text
Curated-News/
├── PLAN.md                      # this document
├── README.md                    # filled as we build
├── pyproject.toml / requirements.txt
├── .env.example
├── config/
│   └── sources.yaml
├── src/curated_news/
│   ├── __init__.py
│   ├── main.py                  # CLI: ingest | curate | status
│   ├── config.py
│   ├── db/                      # models, migrations/schema
│   ├── ingest/                  # fetch, normalize, dedupe
│   ├── ranking/                 # score, select
│   ├── compose/                 # Telegram message builder
│   ├── deliver/
│   │   └── telegram.py
│   ├── jobs/                    # scheduler entrypoints
│   └── observability.py
├── tests/
│   ├── fixtures/feeds/
│   └── ...
└── docker-compose.yml           # week-2 polish
```

---

## 9. Tech stack

| Layer | Choice | Why |
|-------|--------|-----|
| Language | Python 3.12+ | Best fit for RSS + jobs + learning velocity |
| DB | SQLite first (Postgres-compatible schema) | Zero cost, upgrade path later |
| RSS | `feedparser` | Battle-tested |
| HTTP | `httpx` | Timeouts, retries |
| Config | YAML + pydantic-settings | Config as data |
| Telegram | Bot API via `httpx` (thin client) | Full ownership |
| Scheduler | APScheduler or system cron → CLI | Debuggable |
| Tests | pytest + RSS fixtures | Protect critical path |
| LLM | **Out of critical path for 2 weeks** | Optional later (Ollama = free) |

Ideas stolen (not forked wholesale):

- **goeland** — pipe/filter mindset, clean digest composition
- **RSSBrew** — aggregate + digest as stages
- **open-aggregator** — sectioned daily snapshot idea
- **RSSHub** — sidecar only for sources without RSS

---

## 10. Delivery: Telegram only

### Why Telegram alone

- One channel = simpler architecture and faster 2-week delivery
- Free Bot API, excellent for personal briefings
- Links open cleanly on phone; good for morning skim

### Message UX (target)

- Header: date + short "today's focus" line
- Sections by category (only sections with items)
- Each item: title + source + link (+ optional one-line why)
- Respect Telegram length limits — split into 2–3 messages if needed
- No spam: ledger guarantees one successful send per day

### Secrets

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- Stored in `.env`, never committed

---

## 11. Cost model

| Component | Cost |
|-----------|------|
| RSS/Atom sources | Free |
| Python + SQLite pipeline | Free |
| Telegram Bot API | Free |
| Run on local Mac (cron) | Free |
| LLM summaries | Optional — skip = ₹0; local Ollama = ₹0 |
| VPS (optional always-on) | ~$4–6/mo later, not required for learning |
| WhatsApp / email APIs | Not used |

**Verdict:** Core automated pipeline is a **zero-cost** project. Pay only if you choose always-on hosting or cloud LLMs later.

Caveat: some publishers paywall full articles; RSS still gives headlines + links, which is enough for Telegram curation.

---

## 12. Robustness checklist (definition of "professional")

- [ ] Config-driven feeds (add source without code change)
- [ ] Per-feed timeout + try/except (ingest isolation)
- [ ] URL-hash dedupe
- [ ] Deterministic scoring for v1
- [ ] Category caps
- [ ] Idempotent digest + delivery ledger
- [ ] Structured logs per stage (`ingested`, `selected`, `sent`, `failed`)
- [ ] CLI: `ingest`, `curate`, `status`, optional `deliver --date`
- [ ] Tests for parse / score / compose / idempotency
- [ ] `.env.example` + no secrets in git
- [ ] README explaining architecture

---

## 13. Two-week plan

**Constraint:** 2 weeks maximum. Less is fine if quality holds. Steady daily progress over heroics.

### Week 1 — Spine

| Day | Focus | Done when |
|-----|--------|-----------|
| **1 (today)** | Repo scaffold, `PLAN.md` ✓, `sources.yaml` starter, DB schema, CLI skeleton | `python -m curated_news status` works; empty ingest command exists |
| **2** | Feed fetcher + normalize + store | Articles from ≥5 feeds land in SQLite |
| **3** | Full starter source set wired + dedupe | ~25–30 feeds ingesting; dead feeds isolated |
| **4** | Scoring + top-N selection | Dry-run prints sectioned digest in terminal |
| **5** | Telegram compose + send + delivery ledger | Real briefing arrives in your Telegram |
| **6** | Failure isolation, retries, logging | Kill one feed / re-run curate → no duplicate send |
| **7** | Buffer / polish day | Fix gaps; tune weights from first real runs |

### Week 2 — Harden + perfect

| Day | Focus | Done when |
|-----|--------|-----------|
| **8** | Message UX (sections, links, split long digests) | Readable morning briefing |
| **9** | Source health (last success, error counts) | Bad feeds visible via CLI |
| **10** | pytest for parse / score / compose / idempotency | Critical path covered |
| **11** | IST scheduler + optional Docker Compose | Unattended morning run |
| **12** | Tune sources/weights from real days | Signal > noise |
| **13** | Optional: CERT-In/ISRO scraper or RSSHub sidecar | Only if spine is stable |
| **14** | README + architecture notes + sample digest | Portfolio-ready |

### Explicitly deferred past day 14

- Email / WhatsApp
- Full web UI
- Embeddings / heavy LLM clustering
- Multi-user SaaS features

---

## 14. Where we begin today (Day 1)

Order of work:

1. Keep this `PLAN.md` as the source of truth
2. Scaffold repo layout (`src/curated_news`, `config`, `tests`)
3. Create `config/sources.yaml` from the category map + source tables above
4. Define SQLite schema (sources, articles, digests, digest_items, deliveries)
5. Wire a minimal CLI: `ingest` (stub OK), `curate` (stub OK), `status`
6. Add `.env.example`, `.gitignore`, bare `README.md`

**Do not** start with Telegram or LLM today. Start with **config + DB + ingest spine**.

---

## 15. Success criteria (end of week 2)

You have a system that:

- Ingests curated feeds on a schedule
- Produces one high-signal daily Telegram briefing
- Survives bad feeds and safe re-runs
- Is fully understood and owned by you
- Costs ₹0 to run locally
- Is documented well enough to show as a professional learning project

---

## 16. Open decisions (small, can settle during week 1)

| Topic | Default |
|-------|---------|
| DB | SQLite now |
| Scheduler | System cron calling CLI (simplest) vs APScheduler in-process |
| Telegram parse mode | MarkdownV2 or HTML — pick during compose day |
| Digest time | 07:30 Asia/Kolkata (adjust to preference) |
| Chat target | Personal private chat first (not a public channel) |

---

## 17. Reference links (inspiration, not bases to fork)

- [goeland](https://github.com/slurdge/goeland) — RSS → digest ideas
- [RSSBrew](https://github.com/yinan-c/RSSBrew) — aggregate + AI digest stages
- [Miniflux](https://github.com/miniflux/miniflux) — solid reader patterns
- [RSSHub](https://github.com/DIYgod/RSSHub) — missing-feed sidecar
- [FreshRSS](https://github.com/FreshRSS/FreshRSS) — classic aggregator (too heavy as a base)

---

## 18. Changelog

| Date | Note |
|------|------|
| 2026-11-26 | Initial plan locked: Telegram-only, 2-week horizon, category map + sources, zero-cost core, Day-1 start = scaffold + sources.yaml + schema |

---

*This file is the project north star. Update it when decisions change; do not let code and plan drift silently.*
