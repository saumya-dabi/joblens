-- 0008: P6 per-user sync. Jobs a user brings in (Gmail job alerts, the browser extension, a pasted link) become
-- their private jobs and merge into their feed.
--
-- Ownership model:
--   * A pasted/synced job that matches an open public job (same canonical URL) links to that public row.
--   * Otherwise it becomes a private row in `jobs`. Signed-in owners: owner_user_id = their user id. Guest owners:
--     owner_user_id = 0 (the sentinel row below) and owner_session_id = their session, so the existing public
--     filters (`owner_user_id IS NULL`) keep excluding guest-private rows, and the 24 h guest purge (DELETE FROM
--     sessions) cascades to them.
--   * user_jobs records which jobs (public or private) each owner brought in, and how.

INSERT OR IGNORE INTO users(id, email, display_name) VALUES (0, NULL, '(sentinel: guest-owned private jobs)');

ALTER TABLE jobs ADD COLUMN owner_session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE;
CREATE INDEX idx_jobs_owner_session ON jobs(owner_session_id) WHERE owner_session_id IS NOT NULL;

CREATE TABLE user_jobs (
    id INTEGER PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    via TEXT NOT NULL CHECK (via IN ('gmail', 'extension', 'paste')),
    platform TEXT,                    -- linkedin | naukri | indeed | glassdoor | wellfound | instahyre | ... | web
    external_ref TEXT,                -- platform job id, or the alert message id
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)
);
CREATE UNIQUE INDEX idx_user_jobs_unique ON user_jobs(COALESCE(user_id, -1), COALESCE(session_id, ''), job_id);
CREATE INDEX idx_user_jobs_session ON user_jobs(session_id);
CREATE INDEX idx_user_jobs_user ON user_jobs(user_id);

-- Browser-extension pairing: the extension holds a bearer token; only its sha256 is stored.
CREATE TABLE pairing_tokens (
    token_sha256 TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    label TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    expires_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT,
    CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)
);

-- OAuth grants kept for Gmail sync (Google, gmail.readonly). Tokens are encrypted at rest with JOBLENS_SECRET_KEY.
CREATE TABLE oauth_grants (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    scope TEXT NOT NULL,
    refresh_token_enc TEXT,
    access_token_enc TEXT,
    access_expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    PRIMARY KEY (user_id, provider)
);

-- One row per per-user sync (a Gmail pull, an extension batch, a pasted link).
CREATE TABLE sync_runs (
    id INTEGER PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    via TEXT NOT NULL,
    platform TEXT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',   -- running | ok | error
    items_seen INTEGER NOT NULL DEFAULT 0,
    items_new INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX idx_sync_runs_owner ON sync_runs(COALESCE(user_id, -1), session_id, started_at);
