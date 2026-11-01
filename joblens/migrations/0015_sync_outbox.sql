-- 0015: sync_outbox and sync_state for durable Supabase copy (Plan A Task A7)

CREATE TABLE IF NOT EXISTS sync_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tbl TEXT NOT NULL,
    key TEXT NOT NULL,
    op TEXT NOT NULL CHECK (op IN ('upsert', 'delete')),
    queued_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_sync_outbox_order ON sync_outbox(id);

CREATE TABLE IF NOT EXISTS sync_state (
    k TEXT PRIMARY KEY,
    v TEXT
);

-- Users triggers
CREATE TRIGGER IF NOT EXISTS sync_users_insert AFTER INSERT ON users WHEN NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_users_update AFTER UPDATE ON users WHEN NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_users_delete AFTER DELETE ON users WHEN OLD.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', OLD.uid, 'delete');
END;

-- Identities triggers
CREATE TRIGGER IF NOT EXISTS sync_identities_insert AFTER INSERT ON identities
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('identities', NEW.provider || '|' || NEW.subject, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_identities_update AFTER UPDATE ON identities
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('identities', NEW.provider || '|' || NEW.subject, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_identities_delete AFTER DELETE ON identities
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('identities', OLD.provider || '|' || OLD.subject, 'delete');
END;

-- Identity unlinks triggers
CREATE TRIGGER IF NOT EXISTS sync_identity_unlinks_insert AFTER INSERT ON identity_unlinks
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('identity_unlinks', NEW.provider || '|' || NEW.subject, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_identity_unlinks_update AFTER UPDATE ON identity_unlinks
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('identity_unlinks', NEW.provider || '|' || NEW.subject, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_identity_unlinks_delete AFTER DELETE ON identity_unlinks
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('identity_unlinks', OLD.provider || '|' || OLD.subject, 'delete');
END;

-- Profiles triggers (signed-in users only)
CREATE TRIGGER IF NOT EXISTS sync_profiles_insert AFTER INSERT ON profiles WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('profiles', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_profiles_update AFTER UPDATE ON profiles WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('profiles', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_profiles_delete AFTER DELETE ON profiles WHEN OLD.user_id IS NOT NULL AND OLD.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('profiles', OLD.uid, 'delete');
END;

-- Saved jobs triggers (signed-in users only)
CREATE TRIGGER IF NOT EXISTS sync_saved_jobs_insert AFTER INSERT ON saved_jobs WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('saved_jobs', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_saved_jobs_update AFTER UPDATE ON saved_jobs WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('saved_jobs', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_saved_jobs_delete AFTER DELETE ON saved_jobs WHEN OLD.user_id IS NOT NULL AND OLD.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('saved_jobs', OLD.uid, 'delete');
END;

-- User jobs triggers (signed-in users only)
CREATE TRIGGER IF NOT EXISTS sync_user_jobs_insert AFTER INSERT ON user_jobs WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('user_jobs', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_user_jobs_update AFTER UPDATE ON user_jobs WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('user_jobs', NEW.uid, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_user_jobs_delete AFTER DELETE ON user_jobs WHEN OLD.user_id IS NOT NULL AND OLD.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('user_jobs', OLD.uid, 'delete');
END;

-- Private job updates linked to user_jobs (only owner_user_id > 0)
CREATE TRIGGER IF NOT EXISTS sync_jobs_update AFTER UPDATE ON jobs WHEN NEW.owner_user_id > 0
BEGIN
    INSERT INTO sync_outbox (tbl, key, op)
    SELECT 'user_jobs', uj.uid, 'upsert'
    FROM user_jobs uj
    WHERE uj.job_id = NEW.id AND uj.user_id IS NOT NULL AND uj.uid IS NOT NULL;
END;

-- Fit reports triggers (signed-in users only)
CREATE TRIGGER IF NOT EXISTS sync_fit_reports_insert AFTER INSERT ON fit_reports WHEN NEW.user_id IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('fit_reports', NEW.id, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_fit_reports_update AFTER UPDATE ON fit_reports WHEN NEW.user_id IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('fit_reports', NEW.id, 'upsert');
END;

CREATE TRIGGER IF NOT EXISTS sync_fit_reports_delete AFTER DELETE ON fit_reports WHEN OLD.user_id IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('fit_reports', OLD.id, 'delete');
END;
