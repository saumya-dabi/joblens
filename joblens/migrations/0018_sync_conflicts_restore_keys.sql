-- 0018: Plan A fix batch AF3. Two new small tables; nothing existing is rebuilt or rewritten.
--
-- sync_conflicts (audit SA-9): an identity push that finds the remote binding the identity to ANOTHER user is left
-- alone on the remote (never moved by the worker) and recorded here for the operator, instead of only logged.
-- /healthz reports count(*) as supa.conflicts. The row keeps uids and the identity key only, never data.

CREATE TABLE IF NOT EXISTS sync_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tbl TEXT NOT NULL,
    key TEXT NOT NULL,
    local_user_uid TEXT,
    remote_user_uid TEXT,
    seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- restored_job_keys (audit SA-11): restore links a saved job whose public job is not local to a private placeholder
-- job (fingerprint restored:<user uid>:<saved uid>), which has no job_sources. Its original source keys are kept here
-- (JSON [[source_id, external_id], ...]) so the saved_jobs snapshot re-sends them and a later restore re-links the
-- save. The row goes with its placeholder job.

CREATE TABLE IF NOT EXISTS restored_job_keys (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    source_keys TEXT NOT NULL
);
