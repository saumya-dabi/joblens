-- 0003: per-source daily request budgets (shared across processes) and the on-demand fan-out cache.
CREATE TABLE request_budget (
    source_id TEXT NOT NULL,
    day TEXT NOT NULL,                -- UTC date
    used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source_id, day)
);

CREATE TABLE fanout_cache (
    source_id TEXT NOT NULL,
    query_key TEXT NOT NULL,          -- normalized "title|location"
    fetched_at TEXT NOT NULL,
    job_ids TEXT NOT NULL,            -- JSON list of jobs.id
    PRIMARY KEY (source_id, query_key)
);
