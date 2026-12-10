-- Local owner workspace. Existing government data lives in a separate database.
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS organisations (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    country TEXT NOT NULL,
    homepage TEXT NOT NULL,
    notes TEXT NOT NULL,
    UNIQUE(name_key, country)
) STRICT;
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    organisation_id INTEGER NOT NULL REFERENCES organisations,
    url TEXT NOT NULL UNIQUE,
    interval_hours INTEGER NOT NULL,
    rights_confirmed INTEGER NOT NULL CHECK(rights_confirmed IN (0, 1)),
    state TEXT NOT NULL DEFAULT 'registered',
    inspection TEXT,
    revision INTEGER
) STRICT;
CREATE TABLE IF NOT EXISTS source_configs (
    source_id INTEGER NOT NULL REFERENCES sources,
    revision INTEGER NOT NULL,
    selectors TEXT NOT NULL,
    adapter_key TEXT NOT NULL DEFAULT 'static_html' CHECK(adapter_key = 'static_html'),
    created_at TEXT NOT NULL,
    tested_at TEXT,
    approved_at TEXT,
    PRIMARY KEY(source_id, revision)
) STRICT;
CREATE TABLE IF NOT EXISTS source_runs (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources,
    revision INTEGER,
    mode TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    vacancy_count INTEGER NOT NULL,
    FOREIGN KEY(source_id, revision) REFERENCES source_configs
) STRICT;
CREATE TABLE IF NOT EXISTS vacancies (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources,
    vacancy_key TEXT NOT NULL,
    detail_url TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    status TEXT NOT NULL,
    misses INTEGER NOT NULL DEFAULT 0,
    digest TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(source_id, vacancy_key),
    UNIQUE(source_id, detail_url)
) STRICT;
CREATE TABLE IF NOT EXISTS vacancy_observations (
    id INTEGER PRIMARY KEY,
    vacancy_id INTEGER NOT NULL REFERENCES vacancies,
    run_id INTEGER NOT NULL REFERENCES source_runs,
    event TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(vacancy_id, run_id)
) STRICT;
CREATE TABLE IF NOT EXISTS watchlists (
    id INTEGER PRIMARY KEY,
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    preferences TEXT NOT NULL,
    UNIQUE(owner, name_key)
) STRICT;
CREATE TABLE IF NOT EXISTS watchlist_subscriptions (
    watchlist_id INTEGER NOT NULL REFERENCES watchlists ON DELETE CASCADE,
    organisation_id INTEGER NOT NULL REFERENCES organisations,
    PRIMARY KEY(watchlist_id, organisation_id)
) STRICT;
CREATE TABLE IF NOT EXISTS organisation_evidence (
    id INTEGER PRIMARY KEY,
    organisation_id INTEGER NOT NULL REFERENCES organisations,
    kind TEXT NOT NULL,
    source_url TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    observed_at TEXT NOT NULL
) STRICT;

-- Run statistics are additive, so existing v0.2 workspaces open without a schema rewrite.
CREATE TABLE IF NOT EXISTS source_run_metrics (
    run_id INTEGER PRIMARY KEY REFERENCES source_runs,
    listings_observed INTEGER NOT NULL,
    listing_pages INTEGER NOT NULL,
    detail_pages INTEGER NOT NULL,
    detail_reuses INTEGER NOT NULL
) STRICT;

-- Stage 23 coverage is separate so earlier run metrics stay readable.
CREATE TABLE IF NOT EXISTS source_run_coverage (
    run_id INTEGER PRIMARY KEY REFERENCES source_runs,
    payload TEXT NOT NULL
) STRICT;

-- Official snapshots and private semantic vectors have separate lifecycles.
CREATE TABLE IF NOT EXISTS official_reference_versions (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    url TEXT NOT NULL,
    updated TEXT,
    retrieved_at TEXT NOT NULL,
    digest TEXT NOT NULL,
    guidance TEXT,
    UNIQUE(kind, digest)
) STRICT;
CREATE TABLE IF NOT EXISTS official_reference_entries (
    version_id INTEGER NOT NULL REFERENCES official_reference_versions,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    PRIMARY KEY(version_id, name)
) STRICT;
CREATE TABLE IF NOT EXISTS official_reference_aliases (
    kind TEXT NOT NULL,
    name_key TEXT NOT NULL,
    alias_key TEXT NOT NULL,
    evidence_url TEXT NOT NULL,
    PRIMARY KEY(kind, name_key, alias_key)
) STRICT;
CREATE TABLE IF NOT EXISTS career_embeddings (
    kind TEXT NOT NULL CHECK(kind IN ('vacancy','watchlist')),
    subject_id INTEGER NOT NULL,
    model_digest TEXT NOT NULL,
    content_digest TEXT NOT NULL,
    vector TEXT NOT NULL,
    PRIMARY KEY(kind,subject_id)
) STRICT;

-- Disabled until an operator binds monitoring to a known adapter and revision.
CREATE TABLE IF NOT EXISTS monitor_sources (
    kind TEXT NOT NULL,
    source_key TEXT NOT NULL,
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    revision TEXT NOT NULL,
    interval_hours INTEGER NOT NULL,
    retry_hours INTEGER NOT NULL,
    max_failures INTEGER NOT NULL,
    allow_partial INTEGER NOT NULL CHECK(allow_partial IN (0,1)),
    initial_check INTEGER NOT NULL CHECK(initial_check IN (0,1)),
    PRIMARY KEY(kind,source_key)
) STRICT;
CREATE TABLE IF NOT EXISTS monitor_attempts (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    source_key TEXT NOT NULL,
    started TEXT NOT NULL,
    finished TEXT,
    status TEXT NOT NULL,
    payload TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS monitor_attempts_source ON monitor_attempts(kind,source_key,id);
CREATE TABLE IF NOT EXISTS career_monitor_preferences (
    watchlist_id INTEGER PRIMARY KEY REFERENCES watchlists ON DELETE CASCADE,
    payload TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS career_match_snapshots (
    watchlist_id INTEGER NOT NULL REFERENCES watchlists ON DELETE CASCADE,
    vacancy_id INTEGER NOT NULL REFERENCES vacancies,
    signature TEXT NOT NULL,
    observation INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(watchlist_id,vacancy_id)
) STRICT;
CREATE TABLE IF NOT EXISTS career_notifications (
    id INTEGER PRIMARY KEY,
    watchlist_id INTEGER NOT NULL REFERENCES watchlists ON DELETE CASCADE,
    event_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    vacancy_id INTEGER REFERENCES vacancies,
    created TEXT NOT NULL,
    payload TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(watchlist_id,event_key)
) STRICT;
CREATE TABLE IF NOT EXISTS career_digests (
    watchlist_id INTEGER NOT NULL REFERENCES watchlists ON DELETE CASCADE,
    local_day TEXT NOT NULL,
    generated TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(watchlist_id,local_day)
) STRICT;
CREATE TABLE IF NOT EXISTS career_detail_checks (
    vacancy_id INTEGER PRIMARY KEY REFERENCES vacancies,
    listing_digest TEXT NOT NULL,
    checked_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS career_monitor_baselines (
    watchlist_id INTEGER PRIMARY KEY REFERENCES watchlists ON DELETE CASCADE,
    initial_observation INTEGER NOT NULL
) STRICT;
