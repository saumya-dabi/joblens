-- 0009: Daily AI trial attempts for guests and site-wide daily AI budget.
-- Guests get 3 deep checks and 3 resume reads per UTC day, tracked by session and IP.
-- Global LLM calls tracked against JOBLENS_LLM_DAILY_CALLS.

CREATE TABLE IF NOT EXISTS ai_usage (
    utc_date TEXT NOT NULL,
    kind TEXT NOT NULL,          -- 'deep_check' | 'resume_read' | 'llm_call'
    entity_type TEXT NOT NULL,   -- 'session' | 'ip' | 'global'
    entity_id TEXT NOT NULL,     -- session_id | ip | 'global'
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (utc_date, kind, entity_type, entity_id)
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_date ON ai_usage(utc_date);
