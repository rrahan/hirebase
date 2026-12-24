-- Hirebase Global Multi-ATS Schema (Turso / libSQL / SQLite FTS5)
-- Designed for ~1.0-1.3 GB steady state: no JD blobs, no redirect_url duplication,
-- and NO last_seen_at heartbeat column on jobs (saves ~33M writes/mo).

CREATE TABLE IF NOT EXISTS companies (
    id              TEXT PRIMARY KEY,
    canonical_name  TEXT NOT NULL,
    domain          TEXT,
    slug            TEXT NOT NULL UNIQUE,
    logo_url        TEXT,
    open_job_count  INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS boards (
    id               TEXT PRIMARY KEY,
    company_id       TEXT NOT NULL REFERENCES companies(id),
    ats_type         TEXT NOT NULL,
    cluster_bucket   TEXT NOT NULL,
    host             TEXT NOT NULL,
    tenant           TEXT NOT NULL,
    site_id          TEXT NOT NULL,
    base_url         TEXT NOT NULL,
    config_json      TEXT NOT NULL,
    last_job_count   INTEGER NOT NULL DEFAULT 0,
    last_polled_at   TEXT,
    last_full_gc_at  TEXT,
    status           TEXT NOT NULL DEFAULT 'active'
);

CREATE INDEX IF NOT EXISTS idx_boards_company ON boards(company_id);
CREATE INDEX IF NOT EXISTS idx_boards_ats ON boards(ats_type);

CREATE TABLE IF NOT EXISTS jobs (
    id               TEXT PRIMARY KEY,
    board_id         TEXT NOT NULL REFERENCES boards(id),
    company_id       TEXT NOT NULL REFERENCES companies(id),
    ats_type         TEXT NOT NULL,
    external_path    TEXT NOT NULL,
    external_req_id  TEXT,
    dedup_key        TEXT,
    title            TEXT NOT NULL,
    company_name     TEXT NOT NULL,
    locations_text   TEXT,
    additional_locs  TEXT,
    country_code     TEXT,
    remote_type      TEXT NOT NULL DEFAULT 'unknown',
    time_type        TEXT,
    tags_text        TEXT NOT NULL DEFAULT '',
    posted_label     TEXT,
    posted_approx_at TEXT,
    is_bootstrap     INTEGER NOT NULL DEFAULT 0,
    sort_at          TEXT NOT NULL,
    is_active        INTEGER NOT NULL DEFAULT 1,
    first_seen_at    TEXT NOT NULL,
    closed_at        TEXT,
    UNIQUE(board_id, external_path)
);

CREATE INDEX IF NOT EXISTS idx_jobs_active_sort ON jobs(is_active, sort_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_company_active ON jobs(company_id, is_active, sort_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_country_active ON jobs(country_code, is_active, sort_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_remote_active ON jobs(remote_type, is_active, sort_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_dedup_key ON jobs(dedup_key);
CREATE INDEX IF NOT EXISTS idx_jobs_closed_at ON jobs(is_active, closed_at);

CREATE TABLE IF NOT EXISTS stats_cache (
    metric_key TEXT PRIMARY KEY,
    value_int  INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS jobs_fts USING fts5(
    title,
    company_name,
    locations_text,
    tags_text,
    content='jobs',
    content_rowid='rowid',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS jobs_ai AFTER INSERT ON jobs BEGIN
    INSERT INTO jobs_fts(rowid, title, company_name, locations_text, tags_text)
    VALUES (new.rowid, new.title, new.company_name, COALESCE(new.locations_text, ''), COALESCE(new.tags_text, ''));
END;

CREATE TRIGGER IF NOT EXISTS jobs_ad AFTER DELETE ON jobs BEGIN
    INSERT INTO jobs_fts(jobs_fts, rowid, title, company_name, locations_text, tags_text)
    VALUES ('delete', old.rowid, old.title, old.company_name, COALESCE(old.locations_text, ''), COALESCE(old.tags_text, ''));
END;

CREATE TRIGGER IF NOT EXISTS jobs_au AFTER UPDATE OF title, company_name, locations_text, tags_text ON jobs BEGIN
    INSERT INTO jobs_fts(jobs_fts, rowid, title, company_name, locations_text, tags_text)
    VALUES ('delete', old.rowid, old.title, old.company_name, COALESCE(old.locations_text, ''), COALESCE(old.tags_text, ''));
    INSERT INTO jobs_fts(rowid, title, company_name, locations_text, tags_text)
    VALUES (new.rowid, new.title, new.company_name, COALESCE(new.locations_text, ''), COALESCE(new.tags_text, ''));
END;
