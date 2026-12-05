-- 0023: interview prep (DR-035). For a job a signed-in user is applying to: a short company brief with its web
-- sources and the questions an interviewer is likely to ask, generated with the Claude API.
-- company_profiles: one brief per company (ingest.normalize.norm_key), shared by every user and refreshed when
--   older than prep.store.BRIEF_MAX_AGE_DAYS. Company facts and source links only: no data about a person.
-- interview_preps: one pack per (user, job). A signed-in user only (no session_id): the row goes with the user
--   (delete-my-data) and with the job row. result_json holds the questions; it may quote resume line ids, never
--   resume text. lease_until / attempts / partial_json: the step lease (joblens.jobsteps, DR-034).
CREATE TABLE company_profiles (
    norm_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    brief_json TEXT NOT NULL DEFAULT '[]',     -- [{heading, text}]
    sources_json TEXT NOT NULL DEFAULT '[]',   -- [{url, title}] from the web search results
    model TEXT,
    fetched_at TEXT NOT NULL
);

CREATE TABLE interview_preps (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'fallback', 'error')),
    note TEXT,
    title TEXT,
    company TEXT,
    result_json TEXT,
    usage_json TEXT,                            -- token and search counts per step (no text)
    model TEXT,
    lease_until TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    partial_json TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (user_id, job_id)
);
CREATE INDEX idx_interview_preps_user ON interview_preps(user_id, created_at);
