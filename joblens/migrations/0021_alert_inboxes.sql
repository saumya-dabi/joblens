-- 0021: the alerts inbox (spec docs/superpowers/specs/2026-11-06-alert-forwarding-inbox-design.md, sections 5-6).
--   * alert_inboxes: a signed-in user's forwarding address <local_part>@<JOBLENS_ALERTS_DOMAIN>. At most one LIVE
--     row per user (disabled_at IS NULL, partial unique index); "Turn off" stamps disabled_at and keeps the row, so a
--     later "Turn on" inserts a new row with a new local_part and the old address is never handed out again
--     (local_part is UNIQUE across every row). The address is a secret: alert_inboxes has NO sync_outbox trigger and
--     is not in joblens.supa.push.TABLE_ORDER, so it never leaves this database.
--   * user_jobs.via gains 'email' (jobs from forwarded alert mail).
-- Cheap on the live DB: only alert_inboxes (new) and user_jobs (small) are touched; no large table is rewritten.

CREATE TABLE alert_inboxes (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_part TEXT NOT NULL UNIQUE,     -- 10 chars of [a-km-np-z2-9] from `secrets` (about 50 bits)
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    disabled_at TEXT,                    -- NULL = live
    confirmed_from TEXT,                 -- the Gmail address whose forwarding request the user confirmed
    confirmed_at TEXT,
    pending_code TEXT,                   -- Gmail's forwarding confirmation code, until confirmed
    pending_url_enc TEXT,                -- its confirmation link, Fernet (joblens.auth.crypto); NULL without a key
    pending_from TEXT,                   -- the Gmail address that asked
    pending_at TEXT,
    last_mail_at TEXT,
    last_platform TEXT,
    last_seen INTEGER NOT NULL DEFAULT 0,
    last_new INTEGER NOT NULL DEFAULT 0,
    day TEXT,                            -- 'YYYY-MM-DD' of day_count (daily message quota)
    day_count INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX idx_alert_inboxes_live ON alert_inboxes(user_id) WHERE disabled_at IS NULL;
CREATE INDEX idx_alert_inboxes_user ON alert_inboxes(user_id);

-- user_jobs: the via CHECK can't be altered in place, so rebuild (new table, copy, drop, rename), as 0013 rebuilt
-- fit_reports. Foreign keys are on inside the migration transaction (PRAGMA foreign_keys is a no-op there): that is
-- safe because no table references user_jobs, and the implicit DELETE of DROP TABLE fires no triggers, so the drop
-- queues no sync_outbox rows. Every column keeps its position, type and default (uid stays last, where 0013's ALTER
-- put it); ids and uids are copied unchanged, so the Supabase copy still matches row for row.
--
-- sync_jobs_update (0015, a trigger ON jobs) reads user_jobs: the rename below refuses to run while a trigger names
-- a missing user_jobs, so it is dropped first and re-created after the rename. The triggers ON user_jobs go with
-- the old table. All of them are re-created below with the SQL of the latest migration that defines each one
-- (0013 user_jobs_uid; 0015 sync_user_jobs_insert/update/delete and sync_jobs_update; 0017 did not change them).
DROP TRIGGER IF EXISTS sync_jobs_update;

CREATE TABLE user_jobs_new (
    id INTEGER PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    via TEXT NOT NULL CHECK (via IN ('gmail', 'extension', 'paste', 'email')),
    platform TEXT,                    -- linkedin | naukri | indeed | glassdoor | wellfound | instahyre | ... | web
    external_ref TEXT,                -- platform job id, or the alert message id
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    uid TEXT,
    CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)
);

INSERT INTO user_jobs_new(id, session_id, user_id, job_id, via, platform, external_ref, added_at, uid)
SELECT id, session_id, user_id, job_id, via, platform, external_ref, added_at, uid FROM user_jobs;

DROP TABLE user_jobs;
ALTER TABLE user_jobs_new RENAME TO user_jobs;

-- 0008
CREATE UNIQUE INDEX idx_user_jobs_unique ON user_jobs(COALESCE(user_id, -1), COALESCE(session_id, ''), job_id);
CREATE INDEX idx_user_jobs_session ON user_jobs(session_id);
CREATE INDEX idx_user_jobs_user ON user_jobs(user_id);
-- 0013
CREATE UNIQUE INDEX idx_user_jobs_uid ON user_jobs(uid);

CREATE TRIGGER user_jobs_uid AFTER INSERT ON user_jobs WHEN NEW.uid IS NULL
BEGIN
    UPDATE user_jobs SET uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
END;

-- 0015
CREATE TRIGGER sync_user_jobs_insert AFTER INSERT ON user_jobs WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('user_jobs', NEW.uid, 'upsert');
END;

CREATE TRIGGER sync_user_jobs_update AFTER UPDATE ON user_jobs WHEN NEW.user_id IS NOT NULL AND NEW.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('user_jobs', NEW.uid, 'upsert');
END;

CREATE TRIGGER sync_user_jobs_delete AFTER DELETE ON user_jobs WHEN OLD.user_id IS NOT NULL AND OLD.uid IS NOT NULL
BEGIN
    INSERT INTO sync_outbox (tbl, key, op) VALUES ('user_jobs', OLD.uid, 'delete');
END;

CREATE TRIGGER sync_jobs_update AFTER UPDATE ON jobs WHEN NEW.owner_user_id > 0
BEGIN
    INSERT INTO sync_outbox (tbl, key, op)
    SELECT 'user_jobs', uj.uid, 'upsert'
    FROM user_jobs uj
    WHERE uj.job_id = NEW.id AND uj.user_id IS NOT NULL AND uj.uid IS NOT NULL;
END;
