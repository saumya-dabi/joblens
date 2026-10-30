-- 0012: JD Fit reports (INBOX 2026-10-30 item A): one report per (session, job or pasted JD, resume source).
-- Numbered 0012 (not 0010) to stay clear of migrations other work in flight may add; the runner applies by number.
-- Rows hold the pasted job text and derived resume text (tailored bullets), so they go with the session
-- (guest purge after 24 h, delete-my-data) and with the profile. A deleted job only unlinks its reports.
-- The trigger drops the llm_cache rows (kind 'profile': prompts with resume text) the report's run wrote.

CREATE TABLE IF NOT EXISTS fit_reports (
    id TEXT PRIMARY KEY,                 -- random URL-safe token: the report URL is unguessable
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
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
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_fit_reports_session ON fit_reports(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_fit_reports_profile ON fit_reports(profile_id);
CREATE INDEX IF NOT EXISTS idx_fit_reports_job ON fit_reports(job_id);

CREATE TRIGGER IF NOT EXISTS fit_reports_drop_llm_cache AFTER DELETE ON fit_reports
BEGIN
    DELETE FROM llm_cache WHERE kind = 'profile' AND key IN (SELECT value FROM json_each(OLD.llm_keys_json));
END;
