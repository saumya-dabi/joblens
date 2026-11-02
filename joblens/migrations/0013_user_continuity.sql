-- 0013: continuity for signed-in users (Plan A, task A1; design doc 2026-10-31 section 6).
--   * users.uid, profiles.uid, saved_jobs.uid, user_jobs.uid, fit_reports.uid: a stable random id (32 lowercase
--     hex chars) that names the row outside this database (the Supabase copy, a restore on another server).
--   * users.last_seen_at / users.prev_seen_at: the latest visit and the one before ("new since your last visit").
--   * fit_reports gets user_id: a signed-in user's reports belong to the user and survive sign-out and session
--     expiry (session_id becomes nullable, ON DELETE SET NULL). Guest reports keep session ownership.
-- Cheap on the live DB: these tables are small; no large table is rewritten.

-- ALTER TABLE ADD COLUMN cannot take a non-constant default, NOT NULL without a constant default, or UNIQUE, so:
-- add uid nullable, backfill it, enforce uniqueness with an index, and let an AFTER INSERT trigger fill the uid of
-- any new row that arrives without one (a row inserted with a uid keeps it). users itself can't be rebuilt here:
-- foreign keys are on inside the migration transaction, so dropping it would cascade-delete every child row.
ALTER TABLE users ADD COLUMN uid TEXT;
ALTER TABLE users ADD COLUMN last_seen_at TEXT;
ALTER TABLE users ADD COLUMN prev_seen_at TEXT;
ALTER TABLE profiles ADD COLUMN uid TEXT;
ALTER TABLE saved_jobs ADD COLUMN uid TEXT;
ALTER TABLE user_jobs ADD COLUMN uid TEXT;

UPDATE users SET uid = lower(hex(randomblob(16)));
UPDATE profiles SET uid = lower(hex(randomblob(16)));
UPDATE saved_jobs SET uid = lower(hex(randomblob(16)));
UPDATE user_jobs SET uid = lower(hex(randomblob(16)));

CREATE UNIQUE INDEX idx_users_uid ON users(uid);
CREATE UNIQUE INDEX idx_profiles_uid ON profiles(uid);
CREATE UNIQUE INDEX idx_saved_jobs_uid ON saved_jobs(uid);
CREATE UNIQUE INDEX idx_user_jobs_uid ON user_jobs(uid);

CREATE TRIGGER users_uid AFTER INSERT ON users WHEN NEW.uid IS NULL
BEGIN
    UPDATE users SET uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
END;

CREATE TRIGGER profiles_uid AFTER INSERT ON profiles WHEN NEW.uid IS NULL
BEGIN
    UPDATE profiles SET uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
END;

CREATE TRIGGER saved_jobs_uid AFTER INSERT ON saved_jobs WHEN NEW.uid IS NULL
BEGIN
    UPDATE saved_jobs SET uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
END;

CREATE TRIGGER user_jobs_uid AFTER INSERT ON user_jobs WHEN NEW.uid IS NULL
BEGIN
    UPDATE user_jobs SET uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
END;

-- fit_reports: session_id NOT NULL can't be relaxed in place, so rebuild (new table, copy, drop, rename) and
-- recreate 0012's indexes and trigger. Nothing references fit_reports, and the implicit DELETE of DROP TABLE fires
-- no triggers, so the old rows' llm_cache keys survive the drop. Every column of 0012 is kept, values unchanged; a
-- report made in a signed-in session becomes that user's (user_id from its session).
CREATE TABLE fit_reports_new (
    id TEXT PRIMARY KEY,                 -- random URL-safe token: the report URL is unguessable
    uid TEXT NOT NULL DEFAULT (lower(hex(randomblob(16)))),
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,   -- NULL: a signed-in user's report, signed out
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,       -- NULL: a guest report (owned by its session)
    profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,  -- NULL: the fictional sample resume
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,          -- NULL: a pasted JD (/check)
    resume_source TEXT NOT NULL,         -- 'profile' | 'sample'
    title TEXT NOT NULL DEFAULT '',
    company TEXT,
    source_url TEXT,
    jd_text TEXT NOT NULL,
    status TEXT NOT NULL,                -- queued | running | done | partial | fallback | error
    note TEXT,                           -- why a fallback happened (guest limit reached, daily budget reached, ...)
    stage2_json TEXT NOT NULL DEFAULT '{}',   -- deterministic match (Stage 2 score + rules evidence)
    result_json TEXT,                    -- AI result: fit (requirements, verdicts, cited line ids) + tailoring
    llm_keys_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    started_at TEXT,
    finished_at TEXT,
    CHECK (session_id IS NOT NULL OR user_id IS NOT NULL)
);

INSERT INTO fit_reports_new(id, session_id, user_id, profile_id, job_id, resume_source, title, company, source_url,
                            jd_text, status, note, stage2_json, result_json, llm_keys_json, created_at, started_at,
                            finished_at)
SELECT f.id, f.session_id, (SELECT s.user_id FROM sessions s WHERE s.id = f.session_id), f.profile_id, f.job_id,
       f.resume_source, f.title, f.company, f.source_url, f.jd_text, f.status, f.note, f.stage2_json, f.result_json,
       f.llm_keys_json, f.created_at, f.started_at, f.finished_at
FROM fit_reports f;

DROP TABLE fit_reports;
ALTER TABLE fit_reports_new RENAME TO fit_reports;

CREATE UNIQUE INDEX idx_fit_reports_uid ON fit_reports(uid);
CREATE INDEX idx_fit_reports_session ON fit_reports(session_id, created_at);
CREATE INDEX idx_fit_reports_profile ON fit_reports(profile_id);
CREATE INDEX idx_fit_reports_job ON fit_reports(job_id);
CREATE INDEX idx_fit_reports_user_job ON fit_reports(user_id, job_id);

CREATE TRIGGER fit_reports_drop_llm_cache AFTER DELETE ON fit_reports
BEGIN
    DELETE FROM llm_cache WHERE kind = 'profile' AND key IN (SELECT value FROM json_each(OLD.llm_keys_json));
END;

-- A report without a user still goes with its session (24 h guest purge, delete-my-data, the old guest session
-- deleted at sign-in), as under 0012's ON DELETE CASCADE. It must go BEFORE the session row: the SET NULL action
-- would otherwise leave it with neither owner and fail the CHECK, aborting the session delete.
CREATE TRIGGER sessions_drop_guest_fit_reports BEFORE DELETE ON sessions
BEGIN
    DELETE FROM fit_reports WHERE session_id = OLD.id AND user_id IS NULL;
END;
