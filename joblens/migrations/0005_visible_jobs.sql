-- 0005: the default job visibility rule (P2): open, and posted within the last 45 days. Jobs without a posting
-- date use first_seen_at. Keep in sync with joblens.ingest.freshness (VISIBLE_DAYS, FRESH_AT).
CREATE VIEW visible_jobs AS
SELECT j.*, COALESCE(j.posted_at, j.first_seen_at) AS fresh_at
FROM jobs j
WHERE j.closed_at IS NULL
  AND COALESCE(j.posted_at, j.first_seen_at) >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-45 days');

CREATE INDEX idx_job_sources_seen ON job_sources(source_id, last_seen_at) WHERE gone_at IS NULL;
