-- 0007: P4 stage 3 (DR-013). The extracted resume text (never the file) is kept on the profile row so the JD Fit
-- rerank can cite resume lines after upload. It lives exactly as long as the profile: the 24 h guest purge and
-- delete-my-data remove it with the row, together with the profile's rerank cache rows and status.

-- resume_text: extracted plain text; NULL when the user opted out of the LLM at upload (the rerank then never
-- runs with the LLM, so the text isn't needed).
ALTER TABLE profiles ADD COLUMN resume_text TEXT;
-- resume_text_sha256: jdfit.lines.resume_sha256(text) (whitespace-normalised), the match_cache key of the reranks.
ALTER TABLE profiles ADD COLUMN resume_text_sha256 TEXT;
-- use_llm: 0 when the user opted out at upload (DR-008); the rerank then serves Stage 2 fallbacks only.
ALTER TABLE profiles ADD COLUMN use_llm INTEGER NOT NULL DEFAULT 1;

CREATE INDEX idx_profiles_text_sha ON profiles(resume_text_sha256);

-- One background rerank job per profile (the latest one). Holds no resume text: LLM results live in match_cache
-- (stage 'rerank', keyed by resume_text_sha256 and job id) and are rehydrated with evidence lines on read.
CREATE TABLE rerank_jobs (
    profile_id INTEGER PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    resume_text_sha256 TEXT,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'partial', 'fallback', 'error')),
    top_n INTEGER NOT NULL,
    job_ids_json TEXT NOT NULL DEFAULT '[]',    -- the top-N job ids, Stage 2 order
    stage2_json TEXT NOT NULL DEFAULT '{}',     -- job id -> Stage 2 score
    results_json TEXT NOT NULL DEFAULT '{}',    -- job id -> {source, score, band, note} (no requirements, no text)
    llm_keys_json TEXT NOT NULL DEFAULT '[]',   -- llm_cache keys (kind 'profile') this profile's reranks wrote
    n_done INTEGER NOT NULL DEFAULT 0,
    n_total INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    started_at TEXT,
    finished_at TEXT
);

CREATE INDEX idx_match_cache_stage_created ON match_cache(stage, created_at);
