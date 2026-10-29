-- 0001: core schema. Jobs are deduplicated records; job_sources keeps every source badge (P2).

CREATE TABLE sources (
    id TEXT PRIMARY KEY,              -- e.g. 'greenhouse', 'himalayas', 'linkedin_guest'
    kind TEXT NOT NULL,               -- 'ats' | 'aggregator' | 'search' | 'user'
    enabled INTEGER NOT NULL DEFAULT 1,
    rate_limit_per_min REAL,
    daily_cap INTEGER,
    paused_until TEXT,                -- set on 429/999 back-off
    last_success_at TEXT,
    last_error TEXT,
    notes TEXT
);

CREATE TABLE source_runs (
    id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id),
    target TEXT,                      -- board slug / query
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',  -- running | ok | error | skipped
    http_requests INTEGER NOT NULL DEFAULT 0,
    jobs_seen INTEGER NOT NULL DEFAULT 0,
    jobs_new INTEGER NOT NULL DEFAULT 0,
    jobs_closed INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX idx_source_runs_source ON source_runs(source_id, started_at);

CREATE TABLE companies (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    website TEXT,
    ats TEXT,                         -- greenhouse | lever | ashby | workable | ...
    ats_slug TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE UNIQUE INDEX idx_companies_ats ON companies(ats, ats_slug) WHERE ats IS NOT NULL;

CREATE TABLE jobs (
    id INTEGER PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,  -- company/title/location fingerprint (dedupe key)
    canonical_url TEXT,
    title TEXT NOT NULL,
    company_id INTEGER REFERENCES companies(id),
    company_name TEXT NOT NULL,
    location_raw TEXT,
    city TEXT,
    region TEXT,
    country_code TEXT,                 -- ISO 3166-1 alpha-2
    workplace TEXT,                    -- onsite | hybrid | remote | unknown
    employment_type TEXT,              -- full_time | part_time | contract | internship | temporary | unknown
    seniority TEXT,                    -- intern | junior | mid | senior | lead | executive | unknown
    salary_min REAL,
    salary_max REAL,
    salary_currency TEXT,
    salary_period TEXT,                -- year | month | hour
    description_text TEXT,
    apply_url TEXT,
    posted_at TEXT,
    first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    closed_at TEXT,
    applicant_count INTEGER,
    owner_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE  -- NULL = public; set = private (alerts/extension)
);
CREATE INDEX idx_jobs_open_posted ON jobs(closed_at, posted_at);
CREATE INDEX idx_jobs_country ON jobs(country_code);
CREATE INDEX idx_jobs_canonical ON jobs(canonical_url);
CREATE INDEX idx_jobs_owner ON jobs(owner_user_id);

CREATE TABLE job_sources (
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id),
    external_id TEXT NOT NULL,
    source_url TEXT,
    first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    gone_at TEXT,
    raw_json TEXT,
    PRIMARY KEY (source_id, external_id)
);
CREATE INDEX idx_job_sources_job ON job_sources(job_id);

-- Full-text index over jobs (external content, kept in sync by triggers).
CREATE VIRTUAL TABLE jobs_fts USING fts5(
    title, company_name, location_raw, description_text,
    content='jobs', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TRIGGER jobs_ai AFTER INSERT ON jobs BEGIN
    INSERT INTO jobs_fts(rowid, title, company_name, location_raw, description_text)
    VALUES (new.id, new.title, new.company_name, new.location_raw, new.description_text);
END;

CREATE TRIGGER jobs_ad AFTER DELETE ON jobs BEGIN
    INSERT INTO jobs_fts(jobs_fts, rowid, title, company_name, location_raw, description_text)
    VALUES ('delete', old.id, old.title, old.company_name, old.location_raw, old.description_text);
END;

CREATE TRIGGER jobs_au AFTER UPDATE OF title, company_name, location_raw, description_text ON jobs BEGIN
    INSERT INTO jobs_fts(jobs_fts, rowid, title, company_name, location_raw, description_text)
    VALUES ('delete', old.id, old.title, old.company_name, old.location_raw, old.description_text);
    INSERT INTO jobs_fts(rowid, title, company_name, location_raw, description_text)
    VALUES (new.id, new.title, new.company_name, new.location_raw, new.description_text);
END;

CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE,
    display_name TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE identities (
    provider TEXT NOT NULL,           -- google | github | linkedin
    subject TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (provider, subject)
);

CREATE TABLE sessions (
    id TEXT PRIMARY KEY,              -- random token hash
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,  -- NULL = guest
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    expires_at TEXT NOT NULL          -- guests: +24 h (DR-008)
);
CREATE INDEX idx_sessions_expires ON sessions(expires_at);

CREATE TABLE profiles (
    id INTEGER PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    resume_sha256 TEXT NOT NULL,      -- hash only; the raw file is never stored (DR-008)
    profile_json TEXT NOT NULL,
    preferences_json TEXT NOT NULL DEFAULT '{}',
    parser TEXT NOT NULL,             -- rules | llm | hybrid
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)
);

CREATE TABLE saved_jobs (
    id INTEGER PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'saved',  -- saved | applied | interview | offer | rejected
    note TEXT,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)
);
CREATE UNIQUE INDEX idx_saved_unique ON saved_jobs(COALESCE(user_id, -1), COALESCE(session_id, ''), job_id);

CREATE TABLE match_cache (
    resume_sha256 TEXT NOT NULL,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,              -- score | rerank
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    PRIMARY KEY (resume_sha256, job_id, stage)
);

CREATE TABLE llm_cache (
    key TEXT PRIMARY KEY,             -- sha256(model + prompt)
    model TEXT NOT NULL,
    response TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
