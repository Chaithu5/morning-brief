-- Postgres-compatible in spirit; timestamps are ISO-8601 UTC strings.

CREATE TABLE IF NOT EXISTS sources (
    id                   TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    url                  TEXT NOT NULL,
    category             TEXT NOT NULL,
    weight               REAL NOT NULL DEFAULT 1.0,
    enabled              INTEGER NOT NULL DEFAULT 1,
    last_success_at      TEXT,
    last_error           TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS articles (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id    TEXT NOT NULL REFERENCES sources(id),
    url          TEXT NOT NULL,
    url_hash     TEXT NOT NULL UNIQUE,
    title        TEXT NOT NULL,
    summary      TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    fetched_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_articles_published ON articles(published_at);

CREATE TABLE IF NOT EXISTS digests (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    digest_date  TEXT NOT NULL UNIQUE,   -- Asia/Kolkata calendar date
    status       TEXT NOT NULL,          -- building | sent | failed
    message_body TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);

-- What was actually shown. Articles in a *sent* digest are never offered again.
CREATE TABLE IF NOT EXISTS digest_items (
    digest_id  INTEGER NOT NULL REFERENCES digests(id),
    article_id INTEGER NOT NULL REFERENCES articles(id),
    section    TEXT NOT NULL,            -- must_read | radar | also
    category   TEXT NOT NULL,
    rank       INTEGER NOT NULL,
    PRIMARY KEY (digest_id, article_id)
);
CREATE INDEX IF NOT EXISTS idx_digest_items_article ON digest_items(article_id);

CREATE TABLE IF NOT EXISTS deliveries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    digest_id   INTEGER NOT NULL REFERENCES digests(id),
    channel     TEXT NOT NULL,
    external_id TEXT,
    status      TEXT NOT NULL,
    sent_at     TEXT NOT NULL
);
-- At most one successful delivery per digest per channel (exactly-once guard).
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_success
    ON deliveries(digest_id, channel) WHERE status = 'sent';
