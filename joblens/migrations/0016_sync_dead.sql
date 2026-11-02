-- 0016: dead-letter for sync rows that keep failing (audit SA-6). Two new small tables; nothing is rebuilt.
--
-- A batch that fails is retried one coalesced op at a time. An op that fails while the remote is reachable gets one
-- attempt counted on each of its outbox rows (sync_attempts; the row goes when its outbox row goes). At 5 attempts
-- the outbox rows move to sync_dead (same fields + attempts, last_error = exception class name only, dead_at) and
-- leave the outbox, so one bad row can't block the rows behind it. /healthz reports count(sync_dead) as supa.dead.

CREATE TABLE IF NOT EXISTS sync_attempts (
    outbox_id INTEGER PRIMARY KEY REFERENCES sync_outbox(id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS sync_dead (
    id INTEGER PRIMARY KEY,              -- the sync_outbox id the row had
    tbl TEXT NOT NULL,
    key TEXT NOT NULL,
    op TEXT NOT NULL,
    queued_at TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    last_error TEXT,                     -- exception class name only, never a message
    dead_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
