-- 0006: retention (joblens/ingest/retention.py) deletes long-closed jobs. Both tables reference jobs(id) ON DELETE
-- CASCADE and are keyed by something else, so without these indexes every deleted job scans them.
CREATE INDEX IF NOT EXISTS idx_saved_jobs_job ON saved_jobs(job_id);
CREATE INDEX IF NOT EXISTS idx_match_cache_job ON match_cache(job_id);
