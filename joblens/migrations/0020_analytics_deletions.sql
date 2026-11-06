-- 0020: the PostHog deletion queue (spec 2026-11-05 section 5.1, DR-026).
--
-- A signed-in user's "Delete my data" queues their analytics id (u_<users.uid>) here, before the users row goes.
-- The hourly `joblens purge` sends PostHog's persons/bulk_delete for it (person and events), confirms it, sends once
-- more an hour later for stragglers, then deletes the row; an id PostHog never knew is dropped after 24 h. A row is
-- never dropped while PostHog keeps failing, so a deletion survives PostHog being down. Local only: never synced.

CREATE TABLE analytics_deletions(
    distinct_id TEXT PRIMARY KEY,
    requested_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    found_at TEXT,
    last_status INTEGER
);
